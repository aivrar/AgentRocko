"""Official version authorities and the bounded HTTPS fetcher for native CLI updates.

Nothing here installs or replaces an executable, and nothing runs at start-up:
an update is requested from Runtime updates and run by ``native_cli_upgrade_worker``.
"""

from __future__ import annotations

import json
import re
import urllib.error
from http.client import IncompleteRead
import urllib.request
from collections.abc import Mapping
from typing import Any, Protocol
from urllib.parse import urlsplit

from .bounded_json import BoundedJsonError, loads_bounded_json
from .model_http_control import HTTPExecutionControl, HTTPExecutionStopped


MAX_UPDATE_RESPONSE_BYTES = 4 * 1024 * 1024
_VERSION = re.compile(r"\A[0-9]+(?:\.[0-9]+){1,3}\Z")

_SOURCES = {
    "cli.codex": (
        "https://api.github.com/repos/openai/codex/releases/latest",
        "application/vnd.github+json",
    ),
    "cli.grok": ("https://x.ai/cli/stable", "text/plain"),
    "cli.antigravity": (
        "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_amd64.json",
        "application/json",
    ),
}


class NativeCliUpdateError(RuntimeError):
    """An upstream CLI update response or cache is invalid."""


class NativeCliUpdateFetcher(Protocol):
    def fetch(self, url: str, *, accept: str, timeout_seconds: float) -> bytes: ...


class _SameHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        source = urlsplit(request.full_url)
        redirected = urlsplit(newurl)
        source_port = source.port or (443 if source.scheme == "https" else None)
        redirected_port = redirected.port or (443 if redirected.scheme == "https" else None)
        if (
            redirected.scheme != "https"
            or redirected.username is not None
            or redirected.password is not None
            or (redirected.hostname or "").lower() != (source.hostname or "").lower()
            or redirected_port != source_port
        ):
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
                    length = None if raw_length is None else int(raw_length)
                    if length is not None and length < 0:
                        raise ValueError("CLI update response has a negative Content-Length")
                    if length is not None and length > MAX_UPDATE_RESPONSE_BYTES:
                        raise NativeCliUpdateError("CLI update response exceeds its byte bound")
                    try:
                        payload = response.read(MAX_UPDATE_RESPONSE_BYTES + 1)
                    except IncompleteRead as error:
                        raise ConnectionError("CLI update response body ended early") from error
                    if not response.chunked and length is not None and len(payload) != length:
                        raise ConnectionError("CLI update response body ended early")
        except (OSError, ValueError, urllib.error.URLError, HTTPExecutionStopped) as error:
            raise NativeCliUpdateError("CLI update authority could not be read") from error
        if not payload or len(payload) > MAX_UPDATE_RESPONSE_BYTES:
            raise NativeCliUpdateError("CLI update response exceeds its byte bound")
        return payload


def _version(value: Any, label: str) -> str:
    if not isinstance(value, str) or _VERSION.fullmatch(value) is None:
        raise NativeCliUpdateError(f"{label} is not a supported numeric version")
    return value


def _version_key(value: str):
    from packaging.version import Version
    return Version(value)


def release_status(installed, latest, *, legacy=False):
    if latest is None:
        return "unavailable"
    if legacy or installed is None or _version_key(latest) > _version_key(installed):
        return "update_available"
    return "current" if _version_key(latest) == _version_key(installed) else "catalog_ahead"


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
    if component_id == "cli.antigravity":
        try:
            value = loads_bounded_json(payload, max_bytes=MAX_UPDATE_RESPONSE_BYTES)
        except (BoundedJsonError, json.JSONDecodeError) as error:
            raise NativeCliUpdateError("Antigravity manifest is invalid JSON") from error
        if not isinstance(value, Mapping):
            raise NativeCliUpdateError("Antigravity manifest must be a JSON object")
        return _version(value.get("version"), "Antigravity release version")
    raise NativeCliUpdateError("CLI update component is unsupported")


__all__ = [
    "BoundedNativeCliUpdateFetcher",
    "NativeCliUpdateError",
    "NativeCliUpdateFetcher",
]
