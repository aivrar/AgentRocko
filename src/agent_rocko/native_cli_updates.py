"""Bounded startup update discovery for app-local native CLI components.

Discovery is deliberately separate from installation.  It reads two official
version authorities, retains a small last-known-good cache for offline startup,
and never downloads or replaces an executable.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes
from .model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from .operation_debug_log import OperationDebugLog
from .optional_components import load_optional_component_catalog


NATIVE_CLI_UPDATE_SCHEMA_VERSION = 1
MAX_UPDATE_RESPONSE_BYTES = 1024 * 1024
MAX_UPDATE_CACHE_BYTES = 64 * 1024
DEFAULT_UPDATE_TIMEOUT_SECONDS = 3.0
UPDATE_FRESHNESS_NS = 12 * 60 * 60 * 1_000_000_000
UPDATE_FAILURE_RETRY_NS = 30 * 60 * 1_000_000_000
_VERSION = re.compile(r"\A[0-9]+(?:\.[0-9]+){1,3}\Z")

_SOURCES = {
    "cli.codex": (
        "https://api.github.com/repos/openai/codex/releases/latest",
        "application/vnd.github+json",
    ),
    "cli.grok": ("https://x.ai/cli/stable", "text/plain"),
}


class NativeCliUpdateError(RuntimeError):
    """An upstream CLI update response or cache is invalid."""


class NativeCliUpdateFetcher(Protocol):
    def fetch(self, url: str, *, accept: str, timeout_seconds: float) -> bytes: ...


class _SameHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        original = (urlsplit(request.full_url).hostname or "").lower()
        redirected = urlsplit(newurl)
        if redirected.scheme != "https" or (redirected.hostname or "").lower() != original:
            raise urllib.error.HTTPError(
                request.full_url,
                code,
                "CLI update redirect left its official HTTPS host",
                headers,
                fp,
            )
        return super().redirect_request(request, fp, code, msg, headers, newurl)


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    """Keep urllib's proxy/redirect behavior on one owned HTTP time budget."""

    def __init__(self, control: HTTPExecutionControl):
        super().__init__()
        self.control = control

    def https_open(self, request):
        def connection(host, timeout=None):
            return self.control.connection(host, None, secure=True)
        return self.do_open(connection, request)


class BoundedNativeCliUpdateFetcher:
    """Read a TLS version document under one deadline, including redirects.

    As with inference HTTP, synchronous OS DNS cannot be preempted; a lookup
    that returns after the deadline cannot connect or dispatch a request.
    """

    def fetch(self, url: str, *, accept: str, timeout_seconds: float) -> bytes:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise NativeCliUpdateError("CLI update authority must be HTTPS")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0.5 <= float(timeout_seconds) <= 10
        ):
            raise ValueError("CLI update timeout is outside 0.5..10 seconds")
        request = urllib.request.Request(
            url,
            headers={
                "Accept": accept,
                "Accept-Encoding": "identity",
                "User-Agent": "Agent-Rocko-native-cli-update-check/1",
            },
            method="GET",
        )
        try:
            with HTTPExecutionControl(float(timeout_seconds), None) as control:
                opener = urllib.request.build_opener(
                    _DeadlineHTTPSHandler(control), _SameHostRedirectHandler(),
                )
                with opener.open(request, timeout=control.remaining()) as response:
                    if response.status != 200:
                        raise NativeCliUpdateError("CLI update authority returned non-200")
                    raw_length = response.headers.get("Content-Length")
                    if raw_length is not None and int(raw_length) > MAX_UPDATE_RESPONSE_BYTES:
                        raise NativeCliUpdateError("CLI update response exceeds its byte bound")
                    payload = response.read(MAX_UPDATE_RESPONSE_BYTES + 1)
        except (OSError, ValueError, urllib.error.URLError, HTTPExecutionStopped) as error:
            raise NativeCliUpdateError("CLI update authority could not be read") from error
        if not payload or len(payload) > MAX_UPDATE_RESPONSE_BYTES:
            raise NativeCliUpdateError("CLI update response exceeds its byte bound")
        return payload


def _version(value: Any, label: str) -> str:
    if not isinstance(value, str) or _VERSION.fullmatch(value) is None:
        raise NativeCliUpdateError(f"{label} is not a supported numeric version")
    return value


def _version_key(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def _latest_version(component_id: str, payload: bytes) -> str:
    try:
        text = payload.decode("utf-8")
    except UnicodeError as error:
        raise NativeCliUpdateError("CLI update response is not UTF-8") from error
    if component_id == "cli.codex":
        try:
            value = loads_bounded_json(payload, max_bytes=MAX_UPDATE_RESPONSE_BYTES)
        except (BoundedJsonError, json.JSONDecodeError) as error:
            raise NativeCliUpdateError("Codex release response is invalid JSON") from error
        if (
            not isinstance(value, Mapping)
            or value.get("draft") is not False
            or value.get("prerelease") is not False
        ):
            raise NativeCliUpdateError("Codex release response is not a stable release")
        tag = value.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith("rust-v"):
            raise NativeCliUpdateError("Codex release tag is invalid")
        return _version(tag.removeprefix("rust-v"), "Codex release version")
    if component_id == "cli.grok":
        return _version(text.strip(), "Grok stable version")
    raise NativeCliUpdateError("CLI update component is unsupported")


class NativeCliUpdateAuthority:
    """Refresh and retain bounded current-release truth without installing it."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        fetcher: NativeCliUpdateFetcher | None = None,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
        timeout_seconds: float = DEFAULT_UPDATE_TIMEOUT_SECONDS,
    ) -> None:
        if fetcher is not None and not callable(getattr(fetcher, "fetch", None)):
            raise TypeError("fetcher must implement NativeCliUpdateFetcher")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0.5 <= float(timeout_seconds) <= 10
        ):
            raise ValueError("CLI update timeout is outside 0.5..10 seconds")
        self.path = Path(os.path.abspath(os.fspath(state_root))) / (
            "component-updates/native-cli-upstream.json"
        )
        self.fetcher = fetcher or BoundedNativeCliUpdateFetcher()
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self.timeout_seconds = float(timeout_seconds)
        self._lock = threading.RLock()

    @staticmethod
    def _catalog_versions() -> dict[str, str]:
        catalog = load_optional_component_catalog()
        result: dict[str, str] = {}
        for component in catalog["components"]:
            if component["id"] not in _SOURCES:
                continue
            result[component["id"]] = _version(
                component["target"]["version"],
                f"{component['id']} catalog version",
            )
        return result

    @staticmethod
    def _row(
        component_id: str,
        catalog_version: str,
        latest_version: str | None,
        *,
        source: str,
        checked_at_ns: int,
    ) -> dict[str, Any]:
        if latest_version is None:
            status = "unavailable"
        elif _version_key(latest_version) > _version_key(catalog_version):
            status = "update_available"
        elif _version_key(latest_version) < _version_key(catalog_version):
            status = "catalog_ahead"
        else:
            status = "current"
        return {
            "component_id": component_id,
            "catalog_version": catalog_version,
            "latest_version": latest_version,
            "status": status,
            "source": source,
            "source_url": _SOURCES[component_id][0],
            "checked_at_ns": checked_at_ns,
        }

    @staticmethod
    def _projection(checked_at_ns: int, rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "schema_version": NATIVE_CLI_UPDATE_SCHEMA_VERSION,
            "automatic_check_on_startup": True,
            "automatic_installation": False,
            "checked_at_ns": checked_at_ns,
            "components": sorted(rows, key=lambda item: item["component_id"]),
        }

    def _load(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        if self.path.is_symlink() or not self.path.is_file():
            raise NativeCliUpdateError("CLI update cache must be a regular file")
        try:
            value = loads_bounded_json(
                read_bounded_bytes(self.path, max_bytes=MAX_UPDATE_CACHE_BYTES),
                max_bytes=MAX_UPDATE_CACHE_BYTES,
            )
        except (BoundedJsonError, OSError, json.JSONDecodeError) as error:
            raise NativeCliUpdateError("CLI update cache is invalid") from error
        return self._validate_projection(value)

    @staticmethod
    def _validate_projection(value: Any) -> dict[str, Any]:
        fields = {
            "schema_version",
            "automatic_check_on_startup",
            "automatic_installation",
            "checked_at_ns",
            "components",
        }
        if not isinstance(value, dict) or set(value) != fields:
            raise NativeCliUpdateError("CLI update cache schema is invalid")
        if (
            value["schema_version"] != NATIVE_CLI_UPDATE_SCHEMA_VERSION
            or value["automatic_check_on_startup"] is not True
            or value["automatic_installation"] is not False
            or isinstance(value["checked_at_ns"], bool)
            or not isinstance(value["checked_at_ns"], int)
            or value["checked_at_ns"] < 1
            or not isinstance(value["components"], list)
            or len(value["components"]) != len(_SOURCES)
        ):
            raise NativeCliUpdateError("CLI update cache schema is invalid")
        rows: list[dict[str, Any]] = []
        row_fields = {
            "component_id",
            "catalog_version",
            "latest_version",
            "status",
            "source",
            "source_url",
            "checked_at_ns",
        }
        for raw in value["components"]:
            if not isinstance(raw, dict) or set(raw) != row_fields:
                raise NativeCliUpdateError("CLI update cache row is invalid")
            component_id = raw["component_id"]
            if component_id not in _SOURCES or raw["source_url"] != _SOURCES[component_id][0]:
                raise NativeCliUpdateError("CLI update cache row source is invalid")
            catalog_version = _version(raw["catalog_version"], "cached catalog version")
            latest_version = raw["latest_version"]
            if latest_version is not None:
                latest_version = _version(latest_version, "cached latest version")
            source = raw["source"]
            if source not in {"live", "cache", "unavailable"}:
                raise NativeCliUpdateError("CLI update cache row source is invalid")
            if (
                isinstance(raw["checked_at_ns"], bool)
                or not isinstance(raw["checked_at_ns"], int)
                or raw["checked_at_ns"] < 0
            ):
                raise NativeCliUpdateError("CLI update cache row clock is invalid")
            expected = NativeCliUpdateAuthority._row(
                component_id,
                catalog_version,
                latest_version,
                source=source,
                checked_at_ns=raw["checked_at_ns"],
            )
            if raw != expected:
                raise NativeCliUpdateError("CLI update cache row is inconsistent")
            rows.append(dict(raw))
        if {row["component_id"] for row in rows} != set(_SOURCES):
            raise NativeCliUpdateError("CLI update cache component set is invalid")
        return {
            **value,
            "components": sorted(rows, key=lambda item: item["component_id"]),
        }

    def _save(self, value: Mapping[str, Any]) -> None:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > MAX_UPDATE_CACHE_BYTES:
            raise NativeCliUpdateError("CLI update cache exceeds its byte bound")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.parent.is_symlink():
            raise NativeCliUpdateError("CLI update cache directory cannot be a symlink")
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".native-cli-updates-", dir=self.path.parent
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                os.chmod(temporary, 0o600)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary.exists():
                temporary.unlink()

    def refresh_if_due(self) -> Mapping[str, Any]:
        """Reuse recent checks on restart; retry degraded checks after 30 minutes.

        Wall-clock rollback, a changed catalog or an invalid cache forces a new
        check. Per-component success timestamps remain unchanged on failure.
        Explicit refresh() always checks the official authorities.
        """
        with self._lock:
            try:
                cached = self._load()
            except NativeCliUpdateError:
                cached = None
            if cached is not None:
                rows = cached["components"]
                now = max(int(self.clock_ns()), 1)
                age = now - cached["checked_at_ns"]
                healthy = all(row["source"] == "live" for row in rows)
                interval = UPDATE_FRESHNESS_NS if healthy else UPDATE_FAILURE_RETRY_NS
                versions = {row["component_id"]: row["catalog_version"] for row in rows}
                if 0 <= age < interval and versions == self._catalog_versions():
                    return cached
            return self.refresh()

    def refresh(self) -> Mapping[str, Any]:
        """Perform one concurrent bounded startup check and update the cache."""

        started = time.monotonic_ns()
        with self._lock:
            catalog_versions = self._catalog_versions()
            try:
                cached = self._load()
            except NativeCliUpdateError:
                cached = None
            cached_rows = {
                item.get("component_id"): item
                for item in (() if cached is None else cached.get("components", ()))
                if isinstance(item, Mapping)
            }
            observed_at_ns = max(int(self.clock_ns()), 1)

            def check(component_id: str) -> tuple[str, str | None, str | None]:
                url, accept = _SOURCES[component_id]
                try:
                    payload = self.fetcher.fetch(
                        url,
                        accept=accept,
                        timeout_seconds=self.timeout_seconds,
                    )
                    return component_id, _latest_version(component_id, payload), None
                except Exception as error:  # source isolation; details stay in debug log
                    return component_id, None, type(error).__name__

            with ThreadPoolExecutor(
                max_workers=len(catalog_versions),
                thread_name_prefix="ar-cli-update",
            ) as executor:
                results = list(executor.map(check, sorted(catalog_versions)))

            rows: list[dict[str, Any]] = []
            failures: dict[str, str] = {}
            for component_id, latest, error_type in results:
                source = "live"
                row_checked_at_ns = observed_at_ns
                if latest is None:
                    previous = cached_rows.get(component_id)
                    if (
                        isinstance(previous, Mapping)
                        and isinstance(previous.get("latest_version"), str)
                        and _VERSION.fullmatch(previous["latest_version"]) is not None
                        and isinstance(previous.get("checked_at_ns"), int)
                    ):
                        latest = previous["latest_version"]
                        row_checked_at_ns = previous["checked_at_ns"]
                        source = "cache"
                    else:
                        source = "unavailable"
                    failures[component_id] = error_type or "NativeCliUpdateError"
                rows.append(
                    self._row(
                        component_id,
                        catalog_versions[component_id],
                        latest,
                        source=source,
                        checked_at_ns=row_checked_at_ns,
                    )
                )
            projection = self._projection(observed_at_ns, rows)
            self._save(projection)
            if self.operation_log is not None:
                self.operation_log.emit(
                    level="WARNING" if failures else "INFO",
                    event_type="components.native_cli.upstream_checked",
                    component="native-cli-updates",
                    message="Checked official native CLI release authorities.",
                    duration_ms=(time.monotonic_ns() - started) / 1_000_000,
                    details={
                        "automatic_installation": False,
                        "statuses": {
                            row["component_id"]: row["status"] for row in rows
                        },
                        "sources": {
                            row["component_id"]: row["source"] for row in rows
                        },
                        "failure_types": failures,
                    },
                    outcome="degraded" if failures else "succeeded",
                    durable=True,
                )
            return projection

    def observe(self) -> Mapping[str, Any]:
        """Read cached startup-check truth without network activity."""

        with self._lock:
            try:
                value = self._load()
            except NativeCliUpdateError:
                value = None
            if value is not None:
                return value
            catalog_versions = self._catalog_versions()
            return self._projection(
                max(int(self.clock_ns()), 1),
                [
                    self._row(
                        component_id,
                        catalog_version,
                        None,
                        source="unavailable",
                        checked_at_ns=0,
                    )
                    for component_id, catalog_version in catalog_versions.items()
                ],
            )


__all__ = [
    "BoundedNativeCliUpdateFetcher",
    "NATIVE_CLI_UPDATE_SCHEMA_VERSION",
    "NativeCliUpdateAuthority",
    "NativeCliUpdateError",
    "NativeCliUpdateFetcher",
]
