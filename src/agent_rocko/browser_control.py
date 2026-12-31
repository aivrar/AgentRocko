"""Bounded, optional browser control behind the unified application service.

The runtime adapts the behavior-proven parts of TQ's browser tools without
copying their bridge-global registry or filesystem-returning interfaces:

* Playwright/Camoufox imports and browser launches are lazy and optional;
* every session has one owner and one thread-affine bounded work queue;
* every worker requires one exact H2 lease and bound activity before launch;
* public navigation rejects every non-global address and private navigation
  requires an exact configured origin plus explicit request confirmation;
* semantic references are generation-scoped and become stale after mutation;
* screenshots are returned as bytes only inside this module and are committed
  immediately to :class:`ProductArtifactStore`.

No browser is downloaded, launched, or probed through a subprocess at module
import time.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import ipaddress
import json
import os
import collections
import mimetypes
import queue
import re
import shutil
import socket
import stat
import subprocess
import sys
import threading
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .distro_containment import DistroShutdownIncomplete
from .global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceBrokerError,
)
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .operation_debug_log import OperationDebugLog
from . import browser_isolated_runtime
from .browser_download import MAX_DOWNLOAD_BYTES, _download_parent, download_once
from .browser_capture import MAX_CAPTURE_BYTES, export_har, har_entry, redact_trace
from .browser_recipes import BrowserRecipeStore, _owner
from .browser_connection_proxy import BrowserAddressAdmissionError, BrowserConnectionProxy
from .browser_snapshots import BrowserSnapshotStore
from .browser_startup import BrowserStartupTrace
from .browser_layout import LAYOUT_INSPECT_JS, normalize_selectors
from .typed_artifact_plans import compile_plan
from .browser_codegen import (
    CODEGEN_FORMATS,
    MAX_BROWSER_ACTION_JOURNAL_ENTRIES,
    REDACTED,
    action_record,
    build_script,
    looks_secret_field,
)
from .product_artifacts import (
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactStore,
)
from .resource_contracts import AdmissionClass, ResourceVector


BROWSER_CONTROL_SCHEMA_VERSION = 1
DEFAULT_BROWSER_SESSION_TTL_SECONDS = 300
DEFAULT_BROWSER_OPERATION_TIMEOUT_SECONDS = 20
MAX_BROWSER_OPERATION_TIMEOUT_SECONDS = 30
MAX_BROWSER_SESSION_INIT_SECONDS = 60
MAX_BROWSER_SESSION_CLOSE_SECONDS = 5
MAX_BROWSER_ADMISSION_CONTENTION_SECONDS = 5
MAX_BROWSER_SESSIONS = 8
MAX_BROWSER_SESSIONS_PER_OWNER = 2
MAX_BROWSER_SESSION_QUEUE = 16
MAX_BROWSER_SNAPSHOT_NODES = 500
MAX_BROWSER_SNAPSHOT_TEXT_BYTES = 64 * 1024
MAX_BROWSER_SCREENSHOT_BYTES = 25 * 1024 * 1024
MAX_BROWSER_VIDEO_BYTES = 256 * 1024 * 1024
BROWSER_VIDEO_FORMATS = ("mp4", "webm")
MAX_BROWSER_FULL_PAGE_PIXELS = 16_000_000
MAX_BROWSER_FULL_PAGE_DIMENSION = 16_384
MAX_BROWSER_URL_BYTES = 2_048
MAX_BROWSER_ACTION_TEXT_BYTES = 8 * 1024
MAX_BROWSER_EXTRACT_HTML_BYTES = 256 * 1024
MAX_BROWSER_EXTRACT_WAIT_MS = 10_000
MAX_BROWSER_JOURNAL_ENTRIES = 200
MAX_BROWSER_ROUTE_BLOCKS = 32
MAX_BROWSER_UPLOAD_FILES = 4
MAX_BROWSER_UPLOAD_BYTES = 32 * 1024 * 1024
_UPLOAD_FILE_NAME = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._ ()-]{0,127}\Z")
_ARTIFACT_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,191}\Z")
# Reviewed Playwright device descriptors (TQ browser_mobile transfer).
BROWSER_DEVICE_PRESETS = (
    "Desktop Chrome", "Galaxy S9+", "iPad Mini", "iPhone 13", "iPhone 13 Pro Max", "Pixel 7",
)
_ROUTE_BLOCK = re.compile(
    r"\A(?:\*\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\Z"
)
_EXTRACT_HTML_JS = r"""
() => {
  const root = document.body || document.documentElement;
  if (!root) return "";
  const clone = root.cloneNode(true);
  clone.querySelectorAll("script,style,noscript,template").forEach((node) => node.remove());
  clone.querySelectorAll("*").forEach((node) => {
    for (const attribute of [...node.attributes]) {
      if (attribute.name.startsWith("on") || attribute.name === "data-ar-browser-key") {
        node.removeAttribute(attribute.name);
      }
    }
  });
  return clone.outerHTML || "";
}
"""
# Source readers need text, structure and links, not CSS/SVG/data attributes.
# Keep the general HTML extraction unchanged; compact a detached clone only.
_EXTRACT_SOURCE_HTML_JS = r"""
() => {
  const root = document.body || document.documentElement;
  if (!root) return "";
  const clone = root.cloneNode(true);
  clone.querySelectorAll("script,style,noscript,template").forEach((node) => node.remove());
  for (const node of [clone, ...clone.querySelectorAll("*")]) {
    for (const attribute of [...node.attributes]) {
      if (attribute.name !== "href") node.removeAttribute(attribute.name);
    }
  }
  return clone.outerHTML || "";
}
"""
MAX_BROWSER_DNS_RESULTS = 32
MAX_BROWSER_DNS_WORKERS = 4
DEFAULT_BROWSER_DNS_TIMEOUT_SECONDS = 5
BROWSER_SESSION_CPU_MILLICORES = 1_000
BROWSER_SESSION_RAM_BYTES = 1_024 * 1_024 * 1_024
BROWSER_SESSION_PROCESS_SLOTS = 8
BROWSER_SESSION_IO_BYTES_PER_SECOND = 16 * 1_024 * 1_024
BROWSER_SESSION_NETWORK_RECEIVE_BYTES_PER_SECOND = 16 * 1_024 * 1_024
BROWSER_SESSION_NETWORK_SEND_BYTES_PER_SECOND = 0
BROWSER_RESOURCE_LEASE_GRACE_SECONDS = 60
CAMOUFOX_SUPPORTED_MINIMUM = (0, 5, 4)
CAMOUFOX_SUPPORTED_MAXIMUM_EXCLUSIVE = (0, 6, 0)
PLAYWRIGHT_SUPPORTED_MINIMUM = (1, 55, 0)
PLAYWRIGHT_SUPPORTED_MAXIMUM_EXCLUSIVE = (1, 61, 0)

_SESSION_ID = re.compile(r"\Abrowser-[0-9a-f]{32}\Z")
_RESOURCE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_REF_ID = re.compile(r"\As[1-9][0-9]{0,8}-n[1-9][0-9]{0,8}\Z")
_HANDLE_KEY = re.compile(r"\Ak_[0-9a-f]{16}_[1-9][0-9]{0,8}\Z")
_ALLOWED_ACTIONS = frozenset(
    {"click", "fill", "select_option", "check", "uncheck", "hover", "press"}
)
_ALLOWED_PRESS_KEYS = frozenset(
    {
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
        "ArrowUp",
        "End",
        "Enter",
        "Escape",
        "Home",
        "PageDown",
        "PageUp",
        "Space",
        "Tab",
        "Shift+Tab",
        # Explicit page editing/form/search/reload shortcuts only, not arbitrary modifiers.
        "Control+Enter",
        "Control+z",
        "Control+Shift+z",
        "Control+y",
        "Control+r",
        "/",
        "+",
        "-",
        "Shift+Equal",
        "Minus",
    }
) | frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
_ALLOWED_INTERNAL_SCHEMES = frozenset({"about", "blob", "data"})
_PUBLIC_SCHEMES = frozenset({"http", "https"})
_ROUTABLE_SCHEMES = frozenset({"http", "https", "ws", "wss"})


class BrowserControlError(RuntimeError):
    """Base error for safe browser-control rejection."""


class BrowserControlInvalidRequest(BrowserControlError):
    """The requested operation or one of its bounded fields is invalid."""


class BrowserControlForbidden(BrowserControlError):
    """The authenticated principal does not own or cannot authorize an action."""


class BrowserControlUnavailable(BrowserControlError):
    """The optional browser runtime is not currently usable."""


class BrowserControlNotFound(BrowserControlError):
    """The exact owned session or semantic reference does not exist."""


class BrowserControlStaleReference(BrowserControlNotFound):
    """The page changed after the caller observed its controls."""


class BrowserControlBusy(BrowserControlError):
    """A hard session, owner, or queue capacity bound was reached."""


class BrowserControlTimeout(BrowserControlError):
    """A bounded browser operation did not finish before its deadline."""


class BrowserControlCancelled(BrowserControlError):
    """The caller cancelled a browser operation."""


class BrowserControlDriverFailure(BrowserControlError):
    """The optional browser driver failed without exposing vendor details."""


class _BrowserDriverCleanupFailure(BrowserControlDriverFailure):
    """A browser may still be live and its H2 lease must remain fenced."""


class BrowserNavigationRejected(BrowserControlForbidden, BrowserAddressAdmissionError):
    """A navigation target violated the active public/private policy."""


@dataclass(frozen=True)
class BrowserBackendAvailability:
    backend_id: str
    available: bool
    package_version: str | None
    executable_verified: bool
    reason: str

    def __post_init__(self) -> None:
        if self.backend_id not in {"camoufox", "playwright"}:
            raise ValueError("browser backend_id is unsupported")
        if not isinstance(self.available, bool) or not isinstance(
            self.executable_verified, bool
        ):
            raise TypeError("browser availability flags must be boolean")
        if self.available and not self.executable_verified:
            raise ValueError("available requires an exactly verified executable")
        if self.package_version is not None and not self.package_version:
            raise ValueError("package_version must be nonempty or null")
        if not isinstance(self.reason, str) or not self.reason:
            raise ValueError("browser availability reason must be nonempty")

    def as_dict(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "available": self.available,
            "package_version": self.package_version,
            "executable_verified": self.executable_verified,
            "reason": self.reason,
        }


class BrowserSessionDriver(Protocol):
    backend_id: str

    def navigate(
        self, url: str, *, policy: str, timeout_ms: int
    ) -> Mapping[str, Any]: ...

    def snapshot(
        self, *, include_text: bool, max_nodes: int
    ) -> Mapping[str, Any]: ...

    def act(
        self,
        handle_key: str,
        action: str,
        arguments: Mapping[str, Any],
        *,
        timeout_ms: int,
    ) -> Mapping[str, Any]: ...

    def screenshot(self, *, full_page: bool, timeout_ms: int) -> bytes: ...

    def extract_html(self, *, max_bytes: int, wait_ms: int, source_only: bool = False) -> Mapping[str, Any]: ...

    def inspect_layout(self, *, selectors: list[str], max_matches: int) -> Mapping[str, Any]: ...

    def journal(self, *, clear: bool) -> Mapping[str, Any]: ...

    def set_route_blocks(self, patterns: tuple[str, ...]) -> Mapping[str, Any]: ...

    def upload(
        self, handle_key: str, files: Sequence[Mapping[str, Any]], *, timeout_ms: int
    ) -> Mapping[str, Any]: ...

    def capture(self, action: str) -> Any: ...

    def download(self, handle_key: str, *, max_bytes: int, timeout_ms: int) -> Mapping[str, Any]: ...

    def close(self) -> bool: ...


class BrowserDriverFactory(Protocol):
    def availability(self) -> tuple[BrowserBackendAvailability, ...]: ...

    def open_session(
        self,
        *,
        viewport: tuple[int, int],
        navigation_policy: "BrowserNavigationPolicy",
    ) -> BrowserSessionDriver: ...


class BrowserResourceBroker(Protocol):
    """Exact H2 methods required for one browser-session workload."""

    def admit(self, request: GlobalResourceRequest, *, now_ns: int) -> Any: ...

    def renew(
        self,
        *,
        lease_id: str,
        fencing_token: int,
        owner_instance_id: str,
        now_ns: int,
        lease_duration_ns: int,
    ) -> GlobalResourceLeaseReceipt: ...

    def bind_activity(
        self,
        receipt: GlobalResourceLeaseReceipt,
        *,
        activity_kind: str,
        activity_id: str,
        now_ns: int,
    ) -> Any: ...

    def confirm_activity_stopped(
        self,
        *,
        lease_id: str,
        fencing_token: int,
        owner_instance_id: str,
        operation_id: str,
        activity_kind: str,
        activity_id: str,
        now_ns: int,
        reason: str,
    ) -> Any: ...

    def release(
        self,
        *,
        lease_id: str,
        fencing_token: int,
        owner_instance_id: str,
        operation_id: str,
        now_ns: int,
        reason: str,
        forced: bool = False,
    ) -> Any: ...


def _bounded_text(value: Any, field_name: str, *, maximum_bytes: int) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise BrowserControlInvalidRequest(f"{field_name} must be nonempty text")
    encoded = value.encode("utf-8")
    if len(encoded) > maximum_bytes:
        raise BrowserControlInvalidRequest(f"{field_name} exceeds its byte limit")
    return value


def _integer(
    value: Any,
    field_name: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if value is None:
        value = default
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise BrowserControlInvalidRequest(
            f"{field_name} must be between {minimum} and {maximum}"
        )
    return value


def _strict_fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise BrowserControlInvalidRequest(
            f"browser request has unsupported field {unexpected[0]!r}; "
            f"allowed fields: {', '.join(sorted(allowed))}"
        )


def _truncate_utf8(value: str, maximum_bytes: int) -> tuple[str, bool]:
    encoded = value.encode("utf-8")
    if len(encoded) <= maximum_bytes:
        return value, False
    if maximum_bytes <= 0:
        return "", True
    return encoded[:maximum_bytes].decode("utf-8", errors="ignore"), True


class _BoundedDnsResolver:
    """Bounded daemon resolver slots; stalled libc calls never multiply forever."""

    def __init__(
        self,
        *,
        maximum_workers: int = MAX_BROWSER_DNS_WORKERS,
        timeout_seconds: int = DEFAULT_BROWSER_DNS_TIMEOUT_SECONDS,
    ) -> None:
        if not 1 <= maximum_workers <= MAX_BROWSER_DNS_WORKERS:
            raise ValueError("DNS worker count is outside its bound")
        if not 1 <= timeout_seconds <= 15:
            raise ValueError("DNS timeout is outside its bound")
        self._slots = threading.BoundedSemaphore(maximum_workers)
        self.timeout_seconds = timeout_seconds

    def __call__(self, hostname: str, port: int) -> tuple[str, ...]:
        deadline = time.monotonic() + self.timeout_seconds
        if not self._slots.acquire(timeout=self.timeout_seconds):
            raise BrowserNavigationRejected("browser DNS capacity is exhausted", reason="dns_capacity")
        if time.monotonic() >= deadline:
            self._slots.release()
            raise BrowserNavigationRejected("browser DNS resolution timed out", reason="dns_timeout")
        result_queue: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

        def resolve() -> None:
            try:
                rows = socket.getaddrinfo(
                    hostname,
                    port,
                    type=socket.SOCK_STREAM,
                    proto=socket.IPPROTO_TCP,
                )
                addresses = tuple(str(row[4][0]) for row in rows)
                result_queue.put_nowait(("ok", addresses))
            except BaseException as exc:  # vendor/OS resolver exception is isolated
                try:
                    result_queue.put_nowait(("error", exc))
                except queue.Full:
                    pass
            finally:
                self._slots.release()

        try:
            threading.Thread(
                target=resolve,
                name="ar-browser-dns",
                daemon=True,
            ).start()
        except RuntimeError as exc:
            self._slots.release()
            raise BrowserNavigationRejected("browser DNS resolution could not start", reason="dns_start_failed") from exc
        try:
            # Admission and libc resolution share one budget. A late libc result
            # still owns its slot until completion; it is never cached or reused.
            status, value = result_queue.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty as exc:
            raise BrowserNavigationRejected("browser DNS resolution timed out", reason="dns_timeout") from exc
        if status != "ok":
            raise BrowserNavigationRejected("browser DNS resolution failed", reason="dns_failed")
        addresses = tuple(dict.fromkeys(value))
        if not addresses or len(addresses) > MAX_BROWSER_DNS_RESULTS:
            raise BrowserNavigationRejected("browser DNS result count is invalid", reason="dns_result_invalid")
        return addresses


@dataclass(frozen=True)
class BrowserNavigationDecision:
    url: str
    origin: str
    policy: str
    resolved_addresses: tuple[str, ...]


def normalize_preview_origins(values):
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 4:
        raise ValueError("local preview requires 1..4 loopback origins")
    result = []
    for value in values:
        origin = BrowserNavigationPolicy._normalize_private_origin(value)
        host = urlsplit(origin).hostname
        try:
            address = ipaddress.ip_address(host)
        except ValueError as error:
            raise ValueError("local preview origins require a loopback IP address") from error
        if not address.is_loopback or origin in result:
            raise ValueError("local preview origins must be unique loopback origins")
        result.append(origin)
    return tuple(result)


DEFAULT_CONTROL_PLANE_PORTS: tuple[int, ...] = (10190,)
_CONTROL_PLANE_PORT_ENV_VARS: tuple[str, ...] = (
    "AR_PORT",
    "AR_CONTROL_PORT",
    "AR_TLS_PORT",
    "AR_SECONDARY_PORT",
)


_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_USE = ipaddress.ip_network("64:ff9b:1::/48")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


def _effective_address(address):
    """The IPv4 address an IPv6 transition form really reaches, else the address."""
    if address.version != 6:
        return address
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    if address in _NAT64_LOCAL_USE:
        # Where the IPv4 address sits depends on the local prefix length.
        raise BrowserNavigationRejected("browser target uses an unsupported IPv6 translation prefix")
    if address in _NAT64_WELL_KNOWN or (address in _IPV4_COMPATIBLE and int(address) > 1):
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address


def _configured_control_plane_ports(extra_ports: Sequence[int] = ()) -> frozenset[int]:
    ports: set[int] = set(DEFAULT_CONTROL_PLANE_PORTS)
    for env_name in _CONTROL_PLANE_PORT_ENV_VARS:
        raw = os.environ.get(env_name, "").strip()
        if not raw:
            continue
        try:
            parsed = int(raw, 10)
        except ValueError:
            continue
        if 1 <= parsed <= 65535:
            ports.add(parsed)
    for raw_port in extra_ports:
        if isinstance(raw_port, int) and not isinstance(raw_port, bool) and 1 <= raw_port <= 65535:
            ports.add(raw_port)
    return frozenset(ports)


class BrowserNavigationPolicy:
    """Exact public-only or configured private-origin navigation policy."""

    def __init__(
        self,
        private_origins: Sequence[str] = (),
        *,
        resolver: Callable[[str, int], Sequence[str]] | None = None,
        preview_origins: Sequence[str] = (),
        allow_unrestricted: bool = False,
        control_plane_ports: Sequence[int] | None = None,
    ) -> None:
        self._resolver = resolver or _BoundedDnsResolver()
        normalized = tuple(
            sorted({self._normalize_private_origin(value) for value in private_origins})
        )
        if len(normalized) > 32:
            raise ValueError("private browser origin count exceeds its bound")
        self.private_origins = normalized
        self.preview_origins = normalize_preview_origins(preview_origins) if preview_origins else ()
        if not set(self.preview_origins) <= set(self.private_origins):
            raise ValueError("preview origins must already be configured private origins")
        if allow_unrestricted and self.preview_origins:
            raise ValueError("unrestricted browser policy cannot combine with preview_origins")
        self.allow_unrestricted = bool(allow_unrestricted)
        self.control_plane_ports = _configured_control_plane_ports(control_plane_ports or ())

    def for_preview(self, origins):
        return BrowserNavigationPolicy(
            self.private_origins,
            resolver=self._resolver,
            preview_origins=origins,
            control_plane_ports=tuple(sorted(self.control_plane_ports)),
        )

    def for_unrestricted(self):
        return BrowserNavigationPolicy(
            self.private_origins,
            resolver=self._resolver,
            allow_unrestricted=True,
            control_plane_ports=tuple(sorted(self.control_plane_ports)),
        )

    def validate_request_method(self, method):
        if self.preview_origins and method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            raise BrowserNavigationRejected("local preview sessions allow read-only HTTP methods")

    @classmethod
    def from_environment(cls) -> "BrowserNavigationPolicy":
        raw = os.environ.get("AR_BROWSER_PRIVATE_ORIGINS", "")
        if len(raw.encode("utf-8")) > 8_192:
            raise ValueError("private browser origin configuration is too large")
        return cls(tuple(item.strip() for item in raw.split(",") if item.strip()))

    @staticmethod
    def _parts(url: str, *, schemes: frozenset[str]) -> Any:
        _bounded_text(url, "url", maximum_bytes=MAX_BROWSER_URL_BYTES)
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError as exc:
            raise BrowserNavigationRejected("browser URL is malformed") from exc
        if parsed.scheme.lower() not in schemes or not parsed.hostname:
            raise BrowserNavigationRejected("browser URL scheme or host is unsupported")
        if parsed.username is not None or parsed.password is not None:
            raise BrowserNavigationRejected("browser URL credentials are forbidden")
        if port is None:
            port = 443 if parsed.scheme.lower() in {"https", "wss"} else 80
        return parsed, port

    @classmethod
    def _normalize_private_origin(cls, value: str) -> str:
        parsed, port = cls._parts(value, schemes=_PUBLIC_SCHEMES)
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("private browser allowlist entries must be exact origins")
        scheme = parsed.scheme.lower()
        default_port = 443 if scheme == "https" else 80
        host = parsed.hostname.lower()
        authority = f"[{host}]" if ":" in host else host
        if port != default_port:
            authority = f"{authority}:{port}"
        return f"{scheme}://{authority}"

    @staticmethod
    def _origin(parsed: Any, port: int) -> str:
        scheme = parsed.scheme.lower()
        origin_scheme = {"ws": "http", "wss": "https"}.get(scheme, scheme)
        default_port = 443 if origin_scheme == "https" else 80
        host = parsed.hostname.lower()
        authority = f"[{host}]" if ":" in host else host
        if port != default_port:
            authority = f"{authority}:{port}"
        return f"{origin_scheme}://{authority}"

    def validate(self, url: str, *, policy: str) -> BrowserNavigationDecision:
        if policy not in {"public", "private_exact", "unrestricted"}:
            raise BrowserNavigationRejected("browser navigation policy is unsupported")
        if policy == "unrestricted" and not self.allow_unrestricted:
            raise BrowserNavigationRejected("unrestricted browser navigation requires an active unrestricted session")
        parsed, port = self._parts(url, schemes=_ROUTABLE_SCHEMES)
        origin = self._origin(parsed, port)
        if self.preview_origins and (origin not in self.preview_origins
                                    or parsed.scheme.lower() not in _PUBLIC_SCHEMES):
            raise BrowserNavigationRejected("browser target is outside this local preview session")
        if policy == "private_exact":
            if origin not in self.private_origins:
                raise BrowserNavigationRejected(
                    "browser target is not an exactly configured private origin"
                )
            return BrowserNavigationDecision(url, origin, policy, ())

        try:
            literal = ipaddress.ip_address(parsed.hostname)
            addresses = (str(literal),)
        except ValueError:
            addresses = tuple(self._resolver(parsed.hostname, port))
        if not addresses or len(addresses) > MAX_BROWSER_DNS_RESULTS:
            raise BrowserNavigationRejected("browser target did not resolve safely")
        for raw in addresses:
            try:
                address = ipaddress.ip_address(raw)
            except ValueError as exc:
                raise BrowserNavigationRejected(
                    "browser target resolved to an invalid address"
                ) from exc
            address = _effective_address(address)
            # Connecting to 0.0.0.0 or :: reaches this host, like loopback.
            if (address.is_loopback or address.is_unspecified) and port in self.control_plane_ports:
                raise BrowserNavigationRejected(
                    "browser navigation cannot target Agent Rocko's local control plane"
                )
            if policy == "public" and not address.is_global:
                raise BrowserNavigationRejected(
                    "public browser navigation resolved to a non-global address; "
                    "for an explicitly authorized, already configured private origin use "
                    "navigation_policy='private_exact' and confirm_private=true. "
                    "This does not configure or authorize another origin."
                )
        return BrowserNavigationDecision(
            url,
            origin,
            policy,
            tuple(sorted(set(addresses))),
        )

    def connection_addresses(self, host: str, port: int, policy: str) -> tuple[str, ...]:
        """Revalidate the SOCKS target and return only numeric connect addresses.

        URL/scheme authorization remains in the browser request interceptors.
        SOCKS carries a host/port, so private connections additionally require an
        exact configured endpoint. Public addresses cannot bypass this check.
        """
        if type(port) is not int or not 1 <= port <= 65535 or "%" in host:
            raise BrowserNavigationRejected("browser connection target is invalid")
        try:
            literal = ipaddress.ip_address(host)
            host = str(literal)
        except ValueError:
            literal = None
            if re.fullmatch(r"[A-Za-z0-9._-]{1,253}", host) is None:
                raise BrowserNavigationRejected("browser connection hostname is invalid")
            host = host.lower()
        authority = f"[{host}]" if ":" in host else host
        if policy == "public":
            return self.validate(f"https://{authority}:{port}/", policy="public").resolved_addresses
        if policy == "unrestricted":
            if not self.allow_unrestricted:
                raise BrowserNavigationRejected("unrestricted browser connection requires an active unrestricted session")
            addresses = (str(literal),) if literal is not None else tuple(self._resolver(host, port))
            if not addresses or len(addresses) > MAX_BROWSER_DNS_RESULTS:
                raise BrowserNavigationRejected("browser target did not resolve safely")
            resolved: list[str] = []
            for value in addresses:
                try:
                    address = ipaddress.ip_address(value)
                except ValueError as exc:
                    raise BrowserNavigationRejected("browser connection address is invalid") from exc
                effective = _effective_address(address)
                if (effective.is_loopback or effective.is_unspecified) and port in self.control_plane_ports:
                    raise BrowserNavigationRejected(
                        "browser connection cannot target Agent Rocko's local control plane"
                    )
                resolved.append(str(address))
            return tuple(dict.fromkeys(resolved))
        if policy != "private_exact":
            raise BrowserNavigationRejected("browser connection policy is unsupported")
        allowed = False
        # Redirects bypass request interception, so a preview is confined here too.
        for origin in self.preview_origins or self.private_origins:
            parsed, configured_port = self._parts(origin, schemes=_PUBLIC_SCHEMES)
            configured_host = parsed.hostname.lower()
            try:
                configured_host = str(ipaddress.ip_address(configured_host))
            except ValueError:
                pass
            if (host, port) == (configured_host, configured_port):
                allowed = True
                break
        if not allowed:
            raise BrowserNavigationRejected("browser connection is not an exactly configured private endpoint")
        addresses = (str(literal),) if literal is not None else tuple(self._resolver(host, port))
        if not addresses or len(addresses) > MAX_BROWSER_DNS_RESULTS:
            raise BrowserNavigationRejected("private browser target did not resolve safely")
        try:
            parsed_addresses = tuple(ipaddress.ip_address(value) for value in addresses)
        except ValueError as exc:
            raise BrowserNavigationRejected("private browser address is invalid") from exc
        for address in parsed_addresses:
            effective = _effective_address(address)
            if effective != address and (effective.is_loopback or effective.is_unspecified) \
                    and port in self.control_plane_ports:
                raise BrowserNavigationRejected(
                    "browser connection cannot target Agent Rocko's local control plane"
                )
        return tuple(dict.fromkeys(str(address) for address in parsed_addresses))


_SNAPSHOT_JS = r"""
({maxNodes, includeText, keyPrefix}, activeModal = null) => {
  const out = [];
  let focusedElement = document.activeElement;
  while (focusedElement && focusedElement.shadowRoot && focusedElement.shadowRoot.activeElement) {
    focusedElement = focusedElement.shadowRoot.activeElement;
  }
  const interactiveRoles = new Set([
    'button','checkbox','combobox','link','menuitem','menuitemcheckbox',
    'menuitemradio','option','radio','searchbox','slider','spinbutton',
    'switch','tab','textbox'
  ]);
  const landmarkRoles = new Set([
    'article','banner','complementary','contentinfo','form','heading','main',
    'navigation','region','search'
  ]);
  const textTags = new Set(['ARTICLE','BLOCKQUOTE','DD','DT','LI','P','PRE','TD','TH']);
  const roleFor = (el) => {
    const explicit = (el.getAttribute('role') || '').trim().toLowerCase();
    if (explicit) return explicit.split(/\s+/)[0];
    const tag = el.tagName;
    if (tag === 'A' && el.hasAttribute('href')) return 'link';
    if (tag === 'BUTTON') return 'button';
    if (tag === 'TEXTAREA') return 'textbox';
    if (tag === 'SELECT') return 'combobox';
    if (/^H[1-6]$/.test(tag)) return 'heading';
    if (tag === 'MAIN') return 'main';
    if (tag === 'NAV') return 'navigation';
    if (tag === 'FORM') return 'form';
    if (tag === 'ARTICLE') return 'article';
    if (tag === 'INPUT') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      if (type === 'range') return 'slider';
      if (type === 'number') return 'spinbutton';
      if (type === 'search') return 'searchbox';
      if (['button','submit','reset'].includes(type)) return 'button';
      return 'textbox';
    }
    return '';
  };
  const visible = (el) => {
    // Closed details and skipped content can retain positive layout rectangles.
    if (typeof el.checkVisibility === "function" && !el.checkVisibility()) return false;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const labelFor = (el) => {
    let text = el.getAttribute('aria-label') || el.getAttribute('alt') ||
      el.getAttribute('title') || '';
    if (!text && el.labels && el.labels.length) {
      text = Array.from(el.labels).map((label) => label.innerText || '').join(' ');
    }
    if (!text) text = el.innerText || el.getAttribute('placeholder') || '';
    return String(text).replace(/\s+/g, ' ').trim().slice(0, 1024);
  };
  // Follow the composed ancestry for slotted controls and open shadow roots.
  // Chromium supplies its exact active native dialog as a DOM object.
  // The legacy/non-Chromium path still reports explicit inertness only.
  const modalCache = new WeakMap();
  const insideModal = (element) => {
    const path = [];
    let current = element;
    let inside = false;
    while (current) {
      if (current === activeModal) { inside = true; break; }
      if (modalCache.has(current)) { inside = modalCache.get(current); break; }
      path.push(current);
      current = current.assignedSlot || current.parentElement || current.getRootNode().host || null;
    }
    for (const item of path) modalCache.set(item, inside);
    return inside;
  };
  const inertCache = new WeakMap();
  const explicitlyInert = (element) => {
    const path = [];
    let current = element;
    let inert = false;
    while (current) {
      if (inertCache.has(current)) { inert = inertCache.get(current); break; }
      path.push(current);
      if (current.hasAttribute('inert')) { inert = true; break; }
      // A modal dialog escapes inert ancestors, but not its own inert attribute.
      if (current.tagName === 'DIALOG' && current.matches(':modal')) break;
      current = current.assignedSlot || current.parentElement || current.getRootNode().host || null;
    }
    for (const item of path) inertCache.set(item, inert);
    return inert;
  };
  const root = document.body || document.documentElement;
  if (!root) return {nodes: [], truncated: false, url: '', title: '', viewport: {width: 0, height: 0}};
  let walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  const walkers = [];
  const maxScanned = Math.min(10000, Math.max(maxNodes, maxNodes * 20));
  let ordinal = 0;
  let scanned = 0;
  let truncated = false;
  let el;
  while (true) {
    el = walker.nextNode();
    if (!el) {
      if (!walkers.length) break;
      walker = walkers.pop();
      continue;
    }
    scanned += 1;
    if (scanned > maxScanned) { truncated = true; break; }
    if (out.length >= maxNodes) { truncated = true; break; }
    // One shared bound covers light DOM and every nested open root. Slotted
    // elements stay in the light-DOM walker and are never traversed twice.
    if (el.shadowRoot) {
      walkers.push(walker);
      walker = document.createTreeWalker(el.shadowRoot, NodeFilter.SHOW_ELEMENT);
    }
    if (!visible(el)) continue;
    const role = roleFor(el);
    const interactive = interactiveRoles.has(role) ||
      ['A','BUTTON','INPUT','SELECT','SUMMARY','TEXTAREA'].includes(el.tagName) ||
      el.hasAttribute('tabindex');
    const semantic = interactive || landmarkRoles.has(role) ||
      (includeText && textTags.has(el.tagName));
    if (!semantic) continue;
    ordinal += 1;
    const handleKey = `${keyPrefix}_${ordinal}`;
    el.setAttribute('data-ar-browser-key', handleKey);
    const node = {
      handle_key: handleKey,
      role: role || (interactive ? 'generic' : 'text'),
      name: labelFor(el),
      kind: interactive ? 'interactive' : 'semantic'
    };
    if (el === focusedElement) node.focused = true;
    if (role === 'heading') node.level = Number(el.tagName.slice(1)) || 0;
    if (el.tagName === 'A' && el.href) node.href = String(el.href).slice(0, 2048);
    if (el.disabled || el.getAttribute('aria-disabled') === 'true' || explicitlyInert(el) || (activeModal && !insideModal(el))) node.disabled = true;
    if (['checkbox','radio','switch'].includes(role)) {
      if (el.tagName === 'INPUT' && ['checkbox','radio'].includes(el.type)) {
        if (!el.indeterminate) node.checked = Boolean(el.checked);
      } else {
        const checked = el.getAttribute('aria-checked');
        if (checked === 'true' || checked === 'false') node.checked = checked === 'true';
      }
    }
    if (['INPUT','SELECT','TEXTAREA'].includes(el.tagName)) {
      const type = (el.getAttribute('type') || '').toLowerCase();
      if (type === 'password') node.value_present = Boolean(el.value);
      else if (el.value) node.value = String(el.value).slice(0, 1024);
    }
    out.push(node);
  }
  return {
    nodes: out,
    truncated,
    scanned,
    url: String(location.href || '').slice(0, 2048),
    title: String(document.title || '').slice(0, 1024),
    viewport: {
      width: Math.max(0, Number(window.innerWidth) || 0),
      height: Math.max(0, Number(window.innerHeight) || 0)
    }
  };
}
"""


class _PlaywrightSessionDriver:
    """One thread-affine page for either stock Playwright or Camoufox."""

    def __init__(
        self,
        *,
        backend_id: str,
        viewport: tuple[int, int],
        navigation_policy: BrowserNavigationPolicy,
        playwright_executable: str | None = None,
        device: str | None = None,
        headless: bool = True,
        record_video: bool = False,
        startup_trace: BrowserStartupTrace | None = None,
        isolated_runtime: browser_isolated_runtime.IsolatedBrowserRuntime | None = None,
    ) -> None:
        trace = startup_trace or BrowserStartupTrace()
        if type(headless) is not bool:
            raise BrowserControlInvalidRequest("headless must be true or false")
        if type(record_video) is not bool:
            raise BrowserControlInvalidRequest("record_video must be true or false")
        self.backend_id = backend_id
        self._viewport = viewport
        self._record_video = record_video
        self._isolated_ffmpeg: str | None = (
            isolated_runtime.ffmpeg if isolated_runtime is not None else None
        )
        self._policy = navigation_policy
        self._active_policy = "public"
        self._last_blocked: BrowserNavigationRejected | None = None
        self._journal: collections.deque[dict[str, Any]] = collections.deque(
            maxlen=MAX_BROWSER_JOURNAL_ENTRIES
        )
        self._journal_dropped = 0
        self._route_blocks: tuple[str, ...] = ()
        self._network_capture = False
        self._network_entries: collections.deque[dict[str, Any]] = collections.deque(maxlen=200)
        self._network_dropped = 0
        self._trace_started: float | None = None
        self._trace_content: bytes | None = None
        self._trace_error: str | None = None
        self._capture_directory = tempfile.TemporaryDirectory(
            prefix="ar-browser-capture-",
            dir=_download_parent(None),
        )
        self._video_dir: Path | None = None
        if record_video:
            self._video_dir = Path(self._capture_directory.name) / "video"
            self._video_dir.mkdir(parents=True, exist_ok=True)
        if device is not None and backend_id == "camoufox":
            raise BrowserControlInvalidRequest("device emulation requires the Playwright backend")
        self._playwright = None
        self._browser = None
        self._context = None
        self._camoufox_context_manager = None
        self._connection_proxy = None
        self._page = None
        self._allowing_new_page = False
        width, height = viewport
        video_context_args: dict[str, Any] = (
            {
                "record_video_dir": str(self._video_dir),
                "record_video_size": {"width": width, "height": height},
            }
            if record_video and self._video_dir is not None
            else {}
        )
        try:
            with trace.measure("proxy"):
                self._connection_proxy = BrowserConnectionProxy(self._policy.connection_addresses)
            if backend_id == "camoufox":
                from camoufox.sync_api import Camoufox  # type: ignore

                manager = Camoufox(
                    headless=headless,
                    humanize=False,
                    geoip=False,
                    block_webrtc=True,
                    proxy={"server": self._connection_proxy.server},
                    firefox_user_prefs={
                        "network.proxy.socks_remote_dns": True,
                        "network.proxy.no_proxies_on": "",
                        "network.proxy.allow_hijacking_localhost": True,
                        "network.http.http3.enable": False,
                    },
                    block_webgl=False,
                    locale=["en-US"],
                    window=(width, height),
                    i_know_what_im_doing=False,
                )
                with trace.measure("launch"):
                    browser = manager.__enter__()
                self._camoufox_context_manager = manager
                self._browser = browser
                with trace.measure("context"):
                    self._context = browser.new_context(
                        viewport={"width": width, "height": height},
                        accept_downloads=False,
                        service_workers="block",
                        **video_context_args,
                    )
                with trace.measure("page"):
                    self._page = self._context.new_page()
            else:
                with trace.measure("api_start"):
                    if isolated_runtime is None:
                        from playwright.sync_api import sync_playwright  # type: ignore

                        self._playwright = sync_playwright().start()
                    else:
                        self._playwright = browser_isolated_runtime.start_playwright(isolated_runtime)
                launch_arguments: dict[str, Any] = {
                    "headless": headless, "traces_dir": self._capture_directory.name,
                    "proxy": {"server": self._connection_proxy.server, "bypass": "<-loopback>"},
                    "args": ["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                             "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"],
                }
                if playwright_executable is not None:
                    launch_arguments["executable_path"] = playwright_executable
                from .python_environment_use import environment_without_selection
                outside_environment = environment_without_selection()
                if isolated_runtime is not None:
                    outside_environment = browser_isolated_runtime.launch_environment(
                        isolated_runtime, outside_environment)
                if outside_environment is not None:
                    launch_arguments["env"] = outside_environment  # Baby step 8 (F6): only inside an AR environment.
                with trace.measure("launch"):
                    self._browser = self._playwright.chromium.launch(**launch_arguments)
                context_arguments: dict[str, Any] = {"viewport": {"width": width, "height": height}}
                if device is not None:
                    descriptor = dict(self._playwright.devices[device])
                    descriptor.pop("default_browser_type", None)
                    context_arguments = descriptor
                with trace.measure("context"):
                    self._context = self._browser.new_context(
                        **context_arguments,
                        accept_downloads=False,
                        service_workers="block",
                        **video_context_args,
                    )
                with trace.measure("page"):
                    self._page = self._context.new_page()
            self._context.route("**/*", self._route_request)
            self._context.on("page", self._close_unowned_page)
            self._attach_page_listeners(self._page)
            route_web_socket = getattr(self._context, "route_web_socket", None)
            if callable(route_web_socket):
                route_web_socket("**/*", self._route_web_socket)
        except BaseException:
            with trace.measure("driver_close"):
                cleanup_clean = self.close()
            if not cleanup_clean:
                raise _BrowserDriverCleanupFailure(
                    "browser initialization cleanup did not complete"
                )
            raise

    def _attach_page_listeners(self, page: Any) -> None:
        page.set_default_timeout(MAX_BROWSER_OPERATION_TIMEOUT_SECONDS * 1_000)
        page.set_default_navigation_timeout(MAX_BROWSER_OPERATION_TIMEOUT_SECONDS * 1_000)
        page.on("dialog", lambda dialog: dialog.dismiss())
        page.on("console", self._record_console)
        page.on("requestfailed", self._record_request_failure)
        page.on("requestfinished", self._record_network)
        page.on("requestfailed", self._record_network)

    def _close_unowned_page(self, page: Any) -> None:
        if page is self._page or getattr(self, "_allowing_new_page", False):
            return
        try:
            page.close()
        except Exception:
            pass

    def _record(self, entry: dict[str, Any]) -> None:
        if len(self._journal) == self._journal.maxlen:
            self._journal_dropped += 1
        self._journal.append({"at_unix_ms": int(time.time() * 1000), **entry})

    @staticmethod
    def _journal_origin(url: str) -> str:
        try:
            parsed = urlsplit(url)
        except ValueError:
            return ""
        return f"{parsed.scheme}://{parsed.hostname}" if parsed.hostname else parsed.scheme

    def _record_console(self, message: Any) -> None:
        try:
            text, _ = _truncate_utf8(str(message.text), 512)
            self._record({"kind": "console", "level": str(message.type)[:16], "text": text})
        except Exception:
            pass

    def _record_request_failure(self, request: Any) -> None:
        try:
            failure = request.failure
            reason = str(
                failure if isinstance(failure, str) else getattr(failure, "error_text", failure) or ""
            )[:128]
            self._record({
                "kind": "request_failed",
                "origin": self._journal_origin(str(request.url)),
                "resource_type": str(request.resource_type)[:32],
                "reason": reason,
            })
        except Exception:
            pass

    def _route_blocked(self, url: str) -> bool:
        if not self._route_blocks:
            return False
        try:
            host = (urlsplit(url).hostname or "").lower().rstrip(".")
        except ValueError:
            return False
        for pattern in self._route_blocks:
            suffix = pattern[2:] if pattern.startswith("*.") else pattern
            if host == suffix or host.endswith("." + suffix):
                return True
        return False

    def _route_request(self, route: Any, request: Any) -> None:
        url = str(getattr(request, "url", ""))
        try:
            parsed = urlsplit(url)
            if parsed.scheme in _ALLOWED_INTERNAL_SCHEMES:
                route.continue_()
                return
            if self._route_blocked(url):
                # User-requested blocking only ever narrows the policy.
                self._record({"kind": "route_blocked", "origin": self._journal_origin(url)})
                route.abort("blockedbyclient")
                return
            self._policy.validate(url, policy=self._active_policy)
            self._policy.validate_request_method(str(getattr(request, "method", "GET")))
            route.continue_()
        except BrowserNavigationRejected as exc:
            self._record({"kind": "policy_blocked", "origin": self._journal_origin(url)})
            self._last_blocked = exc
            try:
                route.abort("blockedbyclient")
            except Exception:
                try:
                    route.abort()
                except Exception:
                    pass
        except Exception:
            self._last_blocked = BrowserNavigationRejected(
                "browser subresource policy check failed"
            )
            try:
                route.abort("failed")
            except Exception:
                pass

    def _route_web_socket(self, web_socket: Any) -> None:
        try:
            self._policy.validate(str(web_socket.url), policy=self._active_policy)
            web_socket.connect_to_server()
        except Exception:
            try:
                web_socket.close(code=1008, reason="browser navigation policy")
            except Exception:
                pass

    def _page_state(self) -> dict[str, Any]:
        url, _ = _truncate_utf8(str(self._page.url or ""), MAX_BROWSER_URL_BYTES)
        title, title_truncated = _truncate_utf8(str(self._page.title() or ""), 4_096)
        return {
            "url": url,
            "title": title,
            "title_truncated": title_truncated,
        }

    def navigate(
        self, url: str, *, policy: str, timeout_ms: int
    ) -> Mapping[str, Any]:
        decision = self._policy.validate(url, policy=policy)
        previous_policy = self._active_policy
        if (previous_policy == "public" and policy == "private_exact"
                and str(getattr(self._page, "url", None) or "about:blank") != "about:blank"):
            # Unload the public page first: its scripts must never run while the
            # private endpoint is reachable.
            try:
                self._page.goto("about:blank", timeout=min(timeout_ms, 3_000))
            except Exception as exc:
                raise BrowserControlDriverFailure("browser navigation failed") from exc
        self._active_policy = policy
        self._connection_proxy.set_policy(policy)
        self._last_blocked = None
        try:
            response = self._page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=timeout_ms,
            )
        except Exception as exc:
            self._active_policy = previous_policy
            self._connection_proxy.set_policy(previous_policy)
            if self._last_blocked is not None:
                raise self._last_blocked from exc
            raise BrowserControlDriverFailure("browser navigation failed") from exc
        final_url = str(self._page.url or "")
        try:
            final_decision = self._policy.validate(final_url, policy=policy)
        except BrowserNavigationRejected:
            self._active_policy = previous_policy
            self._connection_proxy.set_policy(previous_policy)
            try:
                self._page.goto("about:blank", timeout=min(timeout_ms, 3_000))
            except Exception:
                pass
            raise
        state = self._page_state()
        state.update(
            {
                "requested_origin": decision.origin,
                "final_origin": final_decision.origin,
                "navigation_policy": policy,
                "http_status": (
                    None if response is None else int(response.status)
                ),
            }
        )
        return state

    def snapshot(
        self, *, include_text: bool, max_nodes: int
    ) -> Mapping[str, Any]:
        prefix = "k_" + uuid.uuid4().hex[:16]
        try:
            options = {"maxNodes": max_nodes, "includeText": include_text, "keyPrefix": prefix}
            if getattr(self, "backend_id", None) == "playwright":
                from .browser_modal import chromium_snapshot
                result = chromium_snapshot(self._page, _SNAPSHOT_JS, options)
            else:
                result = self._page.evaluate(_SNAPSHOT_JS, options)
        except Exception as exc:
            raise BrowserControlDriverFailure("browser snapshot failed") from exc
        if not isinstance(result, Mapping):
            raise BrowserControlDriverFailure("browser snapshot returned invalid data")
        return result

    def inspect_layout(self, *, selectors: list[str], max_matches: int) -> Mapping[str, Any]:
        try:
            return self._page.evaluate(LAYOUT_INSPECT_JS, {"selectors": selectors, "maxMatches": max_matches})
        except Exception as exc:
            raise BrowserControlDriverFailure("browser layout inspection failed") from exc

    def act(
        self,
        handle_key: str,
        action: str,
        arguments: Mapping[str, Any],
        *,
        timeout_ms: int,
    ) -> Mapping[str, Any]:
        if _HANDLE_KEY.fullmatch(handle_key) is None:
            raise BrowserControlStaleReference("semantic browser reference is stale")
        locator = self._page.locator(
            f'[data-ar-browser-key="{handle_key}"]'
        )
        self._last_blocked = None
        temporary_page_focus = False
        action_deadline = time.monotonic() + timeout_ms / 1000
        try:
            count = min(int(locator.count()), 2)
            if count != 1:
                raise BrowserControlStaleReference("semantic browser reference is stale")
            if action in {"click", "fill", "press", "select_option", "check", "uncheck"}:
                if not locator.is_enabled(timeout=min(timeout_ms, 1000)):
                    raise BrowserControlForbidden(
                        "requested browser control is disabled; take a fresh snapshot"
                    )
                if action == "select_option" and locator.evaluate("""(el, value) => {
                    if (el.tagName !== 'SELECT') return false;
                    // Playwright's string API uses the first value-or-label match.
                    const match = [...el.options].find(option => option.value === value || option.label === value);
                    return Boolean(match && match.matches(':disabled'));
                }""", str(arguments["option"]), timeout=min(timeout_ms, 1000)):
                    raise BrowserControlForbidden(
                        "requested browser option is disabled; take a fresh snapshot"
                    )
            timeout_ms = int((action_deadline - time.monotonic()) * 1000)
            if timeout_ms <= 0:
                raise BrowserControlTimeout("browser action deadline expired during target check")
            if action == "press":
                # An explicitly selected page landmark needs programmatic focus
                # for document hotkeys. Do not redirect keys from a field or
                # button, and retain the same live modal/inert focus check below.
                temporary_page_focus = locator.evaluate(r"""(el) => {
                    const role = (el.getAttribute('role') || '').split(/\s+/)[0];
                    if (!['MAIN','BODY','HTML'].includes(el.tagName) && role !== 'main') return false;
                    const modals = [...el.ownerDocument.querySelectorAll(':modal')];
                    if (modals.length && !modals.at(-1).contains(el)) return false;
                    if (el.hasAttribute('tabindex')) return false;
                    el.setAttribute('tabindex', '-1');
                    return true;
                }""", timeout=timeout_ms)
            if action in {"fill", "press", "select_option"}:
                # Playwright may type into the already-focused control when a
                # native modal/inert target silently refuses focus. Never issue
                # text or a form change until this exact live target has focus.
                focus_deadline = action_deadline
                locator.focus(timeout=timeout_ms)
                timeout_ms = int((focus_deadline - time.monotonic()) * 1_000)
                if timeout_ms <= 0:
                    raise BrowserControlTimeout("browser action deadline expired during focus check")
                focused = locator.evaluate("""(el) => {
                    let active = el.ownerDocument.activeElement;
                    while (active && active.shadowRoot && active.shadowRoot.activeElement) {
                        active = active.shadowRoot.activeElement;
                    }
                    return el.isConnected && active === el;
                }""", timeout=timeout_ms)
                if focused is not True:
                    raise BrowserControlForbidden(
                        "requested browser control did not receive focus; take a fresh snapshot. "
                        "For page shortcuts, select the observed main landmark, not a heading or form control."
                    )
                timeout_ms = int((focus_deadline - time.monotonic()) * 1_000)
                if timeout_ms <= 0:
                    raise BrowserControlTimeout("browser action deadline expired during focus check")
            if action == "click":
                locator.click(timeout=timeout_ms)
            elif action == "fill":
                locator.fill(str(arguments["text"]), timeout=timeout_ms)
            elif action == "select_option":
                locator.select_option(str(arguments["option"]), timeout=timeout_ms)
            elif action == "check":
                locator.check(timeout=timeout_ms)
            elif action == "uncheck":
                locator.uncheck(timeout=timeout_ms)
            elif action == "hover":
                locator.hover(timeout=timeout_ms)
            elif action == "press":
                if arguments["key"] == "Control+r":
                    # Headless shell does not implement browser-chrome keyboard
                    # accelerators. Execute this explicit same-page reload using
                    # the browser API, after the normal live focus/modal checks.
                    self._page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
                else:
                    locator.press(str(arguments["key"]), timeout=timeout_ms)
            else:  # validated before dispatch; retained as a fail-closed guard
                raise BrowserControlInvalidRequest("browser action is unsupported")
        except BrowserControlError:
            raise
        except Exception as exc:
            if self._last_blocked is not None:
                raise self._last_blocked from exc
            timeout_type = getattr(sys.modules.get("playwright.sync_api"), "TimeoutError", None)
            if isinstance(exc, TimeoutError) or (isinstance(timeout_type, type) and isinstance(exc, timeout_type)):
                raise BrowserControlTimeout(
                    "browser action timed out; inspect a fresh snapshot before another action"
                ) from exc
            raise BrowserControlDriverFailure("browser action failed") from exc
        finally:
            if temporary_page_focus:
                try:
                    locator.evaluate("(el) => { if (el.getAttribute('tabindex') === '-1') el.removeAttribute('tabindex'); }", timeout=250)
                except Exception:
                    pass  # Navigation/detachment must not replay the key.
        return self._page_state()

    def extract_html(self, *, max_bytes: int, wait_ms: int, source_only: bool = False) -> Mapping[str, Any]:
        if type(source_only) is not bool:
            raise BrowserControlInvalidRequest("source_only must be a boolean")
        try:
            if wait_ms:
                self._page.wait_for_timeout(wait_ms)
            raw = self._page.evaluate(_EXTRACT_SOURCE_HTML_JS if source_only else _EXTRACT_HTML_JS)
        except Exception as exc:
            raise BrowserControlDriverFailure("browser HTML extraction failed") from exc
        html, truncated = _truncate_utf8(str(raw or ""), max_bytes)
        result = {
            **self._page_state(),
            "html": html,
            "html_truncated": truncated,
            "scripts_and_styles_removed": True,
            "untrusted_external_content": True,
        }
        if source_only:
            result["source_markup_compacted"] = True
        return result

    def journal(self, *, clear: bool) -> Mapping[str, Any]:
        proxy = getattr(self, "_connection_proxy", None)
        connections = proxy.failure_journal(clear=clear) if proxy is not None else {"entries": [], "dropped": 0}
        entries = list(self._journal)
        dropped = self._journal_dropped
        if clear:
            self._journal.clear()
            self._journal_dropped = 0
        return {
            "entries": entries,
            "dropped": dropped,
            "cleared": clear,
            "route_blocks": list(self._route_blocks),
            "connection_failures": connections,
        }

    def download(self, handle_key: str, *, max_bytes: int, timeout_ms: int) -> Mapping[str, Any]:
        if self.backend_id != "playwright":
            raise BrowserControlInvalidRequest("Downloads require the qualified Playwright browser")
        if _HANDLE_KEY.fullmatch(handle_key) is None:
            raise BrowserControlStaleReference("semantic browser reference is stale")
        locator = self._page.locator(f'[data-ar-browser-key="{handle_key}"]')
        if min(int(locator.count()), 2) != 1:
            raise BrowserControlStaleReference("semantic browser reference is stale")
        try:
            result = download_once(self._browser, self._context, self._page,
                                   lambda timeout: locator.click(timeout=timeout),
                                   max_bytes=max_bytes, timeout_ms=timeout_ms)
            return {**result, **self._page_state()}
        except TimeoutError as exc:
            raise BrowserControlTimeout(str(exc)) from exc
        except ValueError as exc:
            raise BrowserControlInvalidRequest(str(exc)) from exc
        except Exception as exc:
            raise BrowserControlDriverFailure("The browser download failed") from exc

    def _record_network(self, request: Any) -> None:
        if not self._network_capture:
            return
        try:
            entry = har_entry(request, request.response())
        except Exception:
            self._network_dropped += 1
            return
        if len(self._network_entries) == self._network_entries.maxlen:
            self._network_dropped += 1
        self._network_entries.append(entry)

    def capture_maintenance(self) -> None:
        # Sync Playwright dispatches route and network callbacks only while
        # its event loop is entered, including between caller operations.
        self._page.wait_for_timeout(1)
        if self._trace_started is None:
            return
        now = time.monotonic()
        elapsed = now - self._trace_started
        # The time limit is free to check on every tick; walking the capture
        # tree is not, so size it at most once a second.
        if elapsed < 60 and now - getattr(self, "_capture_sized_at", 0.0) < 1.0:
            return
        self._capture_sized_at = now
        size = sum(path.stat().st_size for path in Path(self._capture_directory.name).rglob("*") if path.is_file())
        if elapsed >= 60 or size >= MAX_CAPTURE_BYTES:
            self._finish_trace()

    def _finish_trace(self) -> None:
        if self._trace_started is None:
            return
        self._trace_started = None
        raw = Path(self._capture_directory.name) / "capture.zip"
        try:
            self._context.tracing.stop(path=str(raw))
            if raw.stat().st_size > MAX_CAPTURE_BYTES:
                raise ValueError("Trace exceeds the export size limit")
            self._trace_content = redact_trace(raw)
        except Exception:
            self._trace_error = "Trace could not be exported within its bounds; start a shorter recording."
        finally:
            raw.unlink(missing_ok=True)

    def capture(self, action: str) -> Any:
        if action == "har.start":
            self._network_entries.clear()
            self._network_dropped = 0
            self._network_capture = True
            return {"recording": True, "maximum_entries": 200}
        if action == "har.export":
            self._page.wait_for_timeout(1)
            self._network_capture = False
            return export_har(list(self._network_entries), self._network_dropped)
        if action == "trace.start":
            if self.backend_id != "playwright":
                raise BrowserControlInvalidRequest("Trace recording requires the qualified Playwright browser")
            if self._trace_started is not None:
                return {"recording": True, "maximum_seconds": 60}
            self._trace_content = None
            self._trace_error = None
            self._context.tracing.start(screenshots=False, snapshots=False, sources=False)
            self._trace_started = time.monotonic()
            return {"recording": True, "maximum_seconds": 60}
        if action == "trace.export":
            self._finish_trace()
            if self._trace_error or self._trace_content is None:
                raise BrowserControlInvalidRequest(self._trace_error or "Start trace recording before exporting")
            return self._trace_content
        raise BrowserControlInvalidRequest("Capture action is unsupported")

    def set_route_blocks(self, patterns: tuple[str, ...]) -> Mapping[str, Any]:
        self._route_blocks = tuple(patterns)
        return {"route_blocks": list(self._route_blocks)}

    def upload(
        self, handle_key: str, files: Sequence[Mapping[str, Any]], *, timeout_ms: int
    ) -> Mapping[str, Any]:
        if _HANDLE_KEY.fullmatch(handle_key) is None:
            raise BrowserControlStaleReference("semantic browser reference is stale")
        locator = self._page.locator(f'[data-ar-browser-key="{handle_key}"]')
        self._last_blocked = None
        try:
            if min(int(locator.count()), 2) != 1:
                raise BrowserControlStaleReference("semantic browser reference is stale")
            upload_deadline = time.monotonic() + timeout_ms / 1_000
            target = locator.evaluate(
                "el => ({file: el instanceof HTMLInputElement && el.type === 'file', multiple: !!el.multiple})",
                timeout=timeout_ms,
            )
            if not isinstance(target, Mapping) or target.get("file") is not True:
                raise BrowserControlInvalidRequest("upload target is not a file input")
            if len(files) > 1 and target.get("multiple") is not True:
                raise BrowserControlInvalidRequest("file input accepts one file")
            from .browser_modal import programmatic_target_refusal
            reason = programmatic_target_refusal(
                self._page, handle_key, chromium=self.backend_id == "playwright",
            )
            if reason:
                raise BrowserControlForbidden(
                    f"upload target could not be verified ({reason}); take a fresh snapshot"
                )
            timeout_ms = int((upload_deadline - time.monotonic()) * 1_000)
            if timeout_ms <= 0:
                raise BrowserControlTimeout("browser upload deadline expired during target check")
            locator.set_input_files(
                [
                    {"name": item["name"], "mimeType": item["media_type"], "buffer": item["content"]}
                    for item in files
                ],
                timeout=timeout_ms,
            )
        except BrowserControlError:
            raise
        except Exception as exc:
            if self._last_blocked is not None:
                raise self._last_blocked from exc
            raise BrowserControlDriverFailure("browser upload failed") from exc
        return self._page_state()

    def screenshot(self, *, full_page: bool, timeout_ms: int) -> bytes:
        try:
            if full_page:
                dimensions = self._page.evaluate(
                    """() => ({
                      width: Math.max(document.documentElement.scrollWidth,
                                      document.body ? document.body.scrollWidth : 0,
                                      window.innerWidth),
                      height: Math.max(document.documentElement.scrollHeight,
                                       document.body ? document.body.scrollHeight : 0,
                                       window.innerHeight)
                    })"""
                )
                if not isinstance(dimensions, Mapping):
                    raise BrowserControlDriverFailure(
                        "browser full-page dimensions are invalid"
                    )
                width = int(dimensions.get("width") or 0)
                height = int(dimensions.get("height") or 0)
                if (
                    not 1 <= width <= MAX_BROWSER_FULL_PAGE_DIMENSION
                    or not 1 <= height <= MAX_BROWSER_FULL_PAGE_DIMENSION
                    or width * height > MAX_BROWSER_FULL_PAGE_PIXELS
                ):
                    raise BrowserControlInvalidRequest(
                        "browser full-page screenshot exceeds its pixel bound"
                    )
            content = self._page.screenshot(
                full_page=full_page,
                type="png",
                timeout=timeout_ms,
                animations="disabled",
                caret="hide",
            )
        except BrowserControlError:
            raise
        except Exception as exc:
            raise BrowserControlDriverFailure("browser screenshot failed") from exc
        if not isinstance(content, bytes):
            raise BrowserControlDriverFailure("browser screenshot returned invalid data")
        return content

    def export_video(self, *, format: str = "mp4", timeout_ms: int = 20_000) -> dict[str, Any]:
        if format not in BROWSER_VIDEO_FORMATS:
            raise BrowserControlInvalidRequest("video format must be mp4 or webm")
        if not self._record_video or self._video_dir is None:
            raise BrowserControlInvalidRequest(
                "Open the browser session with record_video=true before exporting video"
            )
        old_page = self._page
        video = getattr(old_page, "video", None)
        if video is None:
            raise BrowserControlDriverFailure("browser page has no active video recorder")
        raw_webm = self._video_dir / f"export-{uuid.uuid4().hex}.webm"
        mp4_path = self._video_dir / f"export-{uuid.uuid4().hex}.mp4"
        try:
            # Closing the page flushes and finalizes Playwright's recorded video stream.
            old_page.close()
            # Open a fresh page on the same recording context so the session stays reusable for next take.
            self._allowing_new_page = True
            try:
                new_page = self._context.new_page()
                self._page = new_page
            finally:
                self._allowing_new_page = False
            self._attach_page_listeners(new_page)
            video.save_as(str(raw_webm))
            delete_fn = getattr(video, "delete", None)
            if callable(delete_fn):
                try:
                    delete_fn()
                except Exception:
                    pass
            if not raw_webm.is_file() or raw_webm.stat().st_size == 0:
                raise BrowserControlDriverFailure("browser video recording is empty")
            if raw_webm.stat().st_size > MAX_BROWSER_VIDEO_BYTES:
                raise BrowserControlDriverFailure("browser video exceeds its byte bound")
            actual_format = "webm"
            media_type = "video/webm"
            fallback_reason: str | None = None
            source_path = raw_webm
            if format == "mp4":
                ffmpeg_bin = getattr(self, "_isolated_ffmpeg", None) or shutil.which("ffmpeg")
                if ffmpeg_bin:
                    try:
                        proc = subprocess.run(
                            [
                                ffmpeg_bin,
                                "-y",
                                "-hide_banner",
                                "-loglevel",
                                "error",
                                "-threads",
                                "2",
                                "-i",
                                str(raw_webm),
                                "-c:v",
                                "libx264",
                                "-preset",
                                "veryfast",
                                "-crf",
                                "20",
                                "-pix_fmt",
                                "yuv420p",
                                "-movflags",
                                "+faststart",
                                str(mp4_path),
                            ],
                            check=False,
                            capture_output=True,
                            timeout=max(5, int(timeout_ms / 1_000)),
                        )
                        if (
                            proc.returncode == 0
                            and mp4_path.is_file()
                            and 0 < mp4_path.stat().st_size <= MAX_BROWSER_VIDEO_BYTES
                        ):
                            actual_format = "mp4"
                            media_type = "video/mp4"
                            source_path = mp4_path
                        else:
                            fallback_reason = "ffmpeg_transcode_failed"
                    except (OSError, subprocess.SubprocessError):
                        fallback_reason = "ffmpeg_transcode_failed"
                else:
                    fallback_reason = "ffmpeg_unavailable"
            content = source_path.read_bytes()
            if not 1 <= len(content) <= MAX_BROWSER_VIDEO_BYTES:
                raise BrowserControlDriverFailure("browser video exceeds its byte bound")
            out: dict[str, Any] = {
                "bytes": content,
                "format": actual_format,
                "media_type": media_type,
                "backend_id": self.backend_id,
                "viewport": {"width": self._viewport[0], "height": self._viewport[1]},
            }
            if fallback_reason is not None:
                out["fallback_reason"] = fallback_reason
            return out
        except BrowserControlError:
            raise
        except Exception as exc:
            raise BrowserControlDriverFailure("browser video export failed") from exc
        finally:
            raw_webm.unlink(missing_ok=True)
            mp4_path.unlink(missing_ok=True)

    def vision_capture(self, *, timeout_ms: int) -> dict[str, Any]:
        viewport = self._page.evaluate("() => ({width: innerWidth, height: innerHeight})")
        for name in ("width", "height"):
            _integer(viewport.get(name), name, default=None, minimum=1, maximum=MAX_BROWSER_FULL_PAGE_DIMENSION)
        url = self._page.url
        content = self.screenshot(full_page=False, timeout_ms=timeout_ms)
        if not content.startswith(b"\x89PNG\r\n\x1a\n") or len(content) > MAX_BROWSER_SCREENSHOT_BYTES:
            raise BrowserControlDriverFailure("browser vision capture exceeds its byte bound")
        if url != self._page.url:
            raise BrowserControlNotFound("The page navigated while capturing; take a fresh image")
        return {"png": content, **viewport, "url": url}

    def vision_click(self, *, screen_sha256: str, x: int, y: int, expires: float, timeout_ms: int) -> dict[str, Any]:
        from .browser_vision import screen_identity

        current = self.vision_capture(timeout_ms=timeout_ms)
        if time.monotonic() >= expires or screen_identity(current) != screen_sha256:
            raise BrowserControlNotFound("The screen changed or the point expired; locate it again")
        if (type(x) is not int or type(y) is not int
                or not 0 <= x < current["width"] or not 0 <= y < current["height"]):
            raise BrowserControlInvalidRequest("Located point is outside the viewport")
        self._page.mouse.click(x, y)
        return {"url": self._page.url, "refs_invalidated": True, "clicked": True, "x": x, "y": y}

    def close(self) -> bool:
        context = getattr(self, "_context", None)
        browser = getattr(self, "_browser", None)
        playwright = getattr(self, "_playwright", None)
        manager = getattr(self, "_camoufox_context_manager", None)
        self._context = None
        self._browser = None
        self._playwright = None
        self._camoufox_context_manager = None
        clean = True
        if context is not None:
            try:
                context.close()
            except Exception:
                clean = False
        if manager is not None:
            try:
                manager.__exit__(None, None, None)
            except Exception:
                clean = False
        elif browser is not None:
            try:
                browser.close()
            except Exception:
                clean = False
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                clean = False
        proxy = getattr(self, "_connection_proxy", None)
        if proxy is not None:
            if not proxy.close(timeout=MAX_BROWSER_SESSION_CLOSE_SECONDS):
                clean = False
            else:
                self._page = None
        self._allowing_new_page = False
        directory = getattr(self, "_capture_directory", None)
        if directory is not None:
            try:
                directory.cleanup()
            except OSError:
                clean = False
        self._trace_content = None
        return clean


def _package_version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def _supported_package_version(
    version: str | None,
    *,
    minimum: tuple[int, int, int],
    maximum_exclusive: tuple[int, int, int],
) -> bool:
    if version is None:
        return False
    match = re.fullmatch(r"([0-9]+)\.([0-9]+)(?:\.([0-9]+))?", version)
    if match is None:
        return False
    observed = tuple(int(item or 0) for item in match.groups())
    return minimum <= observed < maximum_exclusive


def _real_executable(path: str | Path | None) -> str | None:
    if not path:
        return None
    selected = Path(path)
    try:
        mode = selected.lstat().st_mode
    except OSError:
        return None
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        return None
    return os.fspath(selected.resolve())


def _playwright_cache_roots() -> tuple[Path, ...]:
    roots: list[Path] = [Path("/usr/local/share/agent-rocko/browsers")]
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if configured and configured != "0":
        roots.append(Path(configured))
    if sys.platform.startswith("win"):
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            roots.append(Path(local_app_data) / "ms-playwright")
    elif sys.platform == "darwin":
        roots.append(Path.home() / "Library" / "Caches" / "ms-playwright")
    else:
        roots.append(Path.home() / ".cache" / "ms-playwright")
    if configured == "0":
        spec = importlib.util.find_spec("playwright")
        if spec is not None and spec.origin:
            roots.append(Path(spec.origin).resolve().parent / "driver" / "package" / ".local-browsers")
    return tuple(dict.fromkeys(roots))


def _playwright_browser_revisions() -> dict[str, str]:
    spec = importlib.util.find_spec("playwright")
    if spec is None or not spec.origin:
        return {}
    registry = Path(spec.origin).resolve().parent / "driver" / "package" / "browsers.json"
    try:
        if registry.is_symlink() or not registry.is_file() or registry.stat().st_size > 512 * 1024:
            return {}
        entries = json.loads(registry.read_bytes()).get("browsers", [])
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(entries, list):
        return {}
    revisions: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name, revision = entry.get("name"), entry.get("revision")
        if name in {"chromium", "chromium-headless-shell"} and isinstance(revision, str) and revision.isdecimal():
            revisions[name] = revision
    return revisions


def _find_playwright_executable(*, headless: bool = True) -> str | None:
    configured = _real_executable(os.environ.get("AR_PLAYWRIGHT_EXECUTABLE"))
    if configured is not None:
        if headless or Path(configured).name.lower() not in {
            "chrome-headless-shell", "chrome-headless-shell.exe",
        }:
            return configured
    revisions = _playwright_browser_revisions()
    candidates = (
        ("chromium", ("chrome-win/chrome.exe", "chrome-linux/chrome", "chrome-linux64/chrome", "chrome-mac/Chromium.app/Contents/MacOS/Chromium")),
        ("chromium_headless_shell", ("chrome-headless-shell-win64/chrome-headless-shell.exe", "chrome-headless-shell-linux64/chrome-headless-shell")),
    )
    for root in _playwright_cache_roots():
        for kind, relative_candidates in candidates:
            if not headless and kind == "chromium_headless_shell":
                continue
            revision = revisions.get(kind.replace("_", "-"))
            if revision is None:
                continue
            directory = root / f"{kind}-{revision}"
            if not directory.is_dir() or directory.is_symlink():
                continue
            for relative in relative_candidates:
                executable = _real_executable(directory / relative)
                if executable is not None:
                    return executable
    return None


def _isolated_playwright(
    *, headless: bool,
) -> tuple[browser_isolated_runtime.IsolatedBrowserRuntime | None, str | None, str]:
    """(runtime, executable, reason) for the opt-in isolated runtime; AR_PLAYWRIGHT_EXECUTABLE still wins."""
    runtime, reason = browser_isolated_runtime.discover()
    if runtime is None:
        return None, None, "" if reason == browser_isolated_runtime.NOT_OPTED_IN else reason
    executable = _real_executable(os.environ.get("AR_PLAYWRIGHT_EXECUTABLE"))
    if executable is not None and not headless and Path(executable).name.lower() in {
        "chrome-headless-shell", "chrome-headless-shell.exe",
    }:
        executable = None
    if executable is None:
        executable = runtime.chromium or (runtime.headless_shell if headless else None)
    if executable is None:
        return None, None, "isolated browser runtime: the full Chromium executable is missing"
    return runtime, executable, ""


class DefaultBrowserDriverFactory:
    """Select one fully installed optional backend without launching it."""

    def __init__(self, backend: str | None = None, *, headless: bool = True) -> None:
        if type(headless) is not bool:
            raise BrowserControlInvalidRequest("headless must be true or false")
        self.headless = headless
        selected = (backend or os.environ.get("AR_BROWSER_BACKEND", "auto")).strip().lower()
        self.configuration_valid = selected in {"auto", "camoufox", "playwright"}
        self.backend = selected if self.configuration_valid else "invalid"

    @staticmethod
    def _camoufox_availability() -> BrowserBackendAvailability:
        version = _package_version("camoufox")
        compatible = _supported_package_version(
            version,
            minimum=CAMOUFOX_SUPPORTED_MINIMUM,
            maximum_exclusive=CAMOUFOX_SUPPORTED_MAXIMUM_EXCLUSIVE,
        )
        executable = None
        if version is not None:
            try:
                from camoufox.pkgman import LAUNCH_FILE, OS_NAME, camoufox_path  # type: ignore

                # launch_path() implicitly downloads missing/outdated browsers.
                # Availability only validates the already installed package.
                directory = camoufox_path(download_if_missing=False)
                if OS_NAME == "mac":
                    directory = directory / "Camoufox.app" / "Contents" / "Resources"
                executable = _real_executable(directory / LAUNCH_FILE[OS_NAME])
            except Exception:
                executable = None
        return BrowserBackendAvailability(
            "camoufox",
            compatible and executable is not None,
            version,
            executable is not None,
            (
                "Camoufox package range and patched Firefox executable are verified"
                if compatible and executable is not None
                else (
                    "Camoufox package version is outside the qualified 0.5 line"
                    if version is not None and not compatible
                    else "Camoufox package or patched Firefox executable is absent"
                )
            ),
        )

    @staticmethod
    def _playwright_availability(*, headless: bool = True) -> BrowserBackendAvailability:
        # A working Playwright in AR's own Python keeps priority over the isolated runtime.
        observed = DefaultBrowserDriverFactory._installed_playwright_availability(headless=headless)
        if observed.available:
            return observed
        runtime, _executable, reason = _isolated_playwright(headless=headless)
        if runtime is not None:
            return BrowserBackendAvailability(
                "playwright", True, runtime.playwright_version, True,
                "Playwright and Chromium in the isolated browser runtime are verified",
            )
        if not reason:
            return observed
        return BrowserBackendAvailability(
            "playwright", False, observed.package_version, observed.executable_verified,
            f"{observed.reason}; {reason}",
        )

    @staticmethod
    def _installed_playwright_availability(*, headless: bool = True) -> BrowserBackendAvailability:
        version = _package_version("playwright")
        if version is not None:
            spec = importlib.util.find_spec("playwright")
            if spec is not None and browser_isolated_runtime.is_loaded_from_here(spec.origin):
                version = None  # Our own appended site-packages is not an installed Playwright.
        compatible = _supported_package_version(
            version,
            minimum=PLAYWRIGHT_SUPPORTED_MINIMUM,
            maximum_exclusive=PLAYWRIGHT_SUPPORTED_MAXIMUM_EXCLUSIVE,
        )
        executable = None if version is None else (
            _find_playwright_executable() if headless
            else _find_playwright_executable(headless=False)
        )
        return BrowserBackendAvailability(
            "playwright",
            compatible and executable is not None,
            version,
            executable is not None,
            (
                "Playwright package range and Chromium executable are verified"
                if compatible and executable is not None
                else (
                    "Playwright package version is outside the qualified 1.55..1.60 line"
                    if version is not None and not compatible
                    else ("Playwright package or Chromium executable is absent"
                          if headless else "Playwright package or full Chromium executable is absent")
                )
            ),
        )

    def availability(self) -> tuple[BrowserBackendAvailability, ...]:
        if not self.configuration_valid:
            return (
                BrowserBackendAvailability(
                    "playwright",
                    False,
                    None,
                    False,
                    "AR_BROWSER_BACKEND configuration is invalid",
                ),
            )
        probes = {
            "camoufox": self._camoufox_availability,
            "playwright": (self._playwright_availability if self.headless
                          else lambda: self._playwright_availability(headless=False)),
        }
        selected = (
            ("camoufox", "playwright")
            if self.backend == "auto"
            else (self.backend,)
        )
        return tuple(probes[item]() for item in selected)

    def open_session(
        self,
        *,
        viewport: tuple[int, int],
        navigation_policy: BrowserNavigationPolicy,
        device: str | None = None,
        record_video: bool = False,
        startup_trace: BrowserStartupTrace | None = None,
    ) -> BrowserSessionDriver:
        trace = startup_trace or BrowserStartupTrace()
        with trace.measure("factory_availability"):
            observed = self.availability()
        selected = next((item for item in observed if item.available), None)
        if selected is None:
            raise BrowserControlUnavailable(
                "; ".join(item.reason for item in observed)
            )
        executable: str | None = None
        isolated: dict[str, Any] = {}
        if selected.backend_id == "playwright":
            runtime = None
            if not self._installed_playwright_availability(headless=self.headless).available:
                runtime, executable, _reason = _isolated_playwright(headless=self.headless)
            if runtime is None:
                executable = (_find_playwright_executable() if self.headless
                              else _find_playwright_executable(headless=False))
            else:
                if record_video and runtime.ffmpeg is None:
                    raise BrowserControlUnavailable(
                        "Video recording needs Playwright's ffmpeg in the isolated browser runtime's "
                        "browsers folder; open the session without record_video or add it"
                    )
                isolated["isolated_runtime"] = runtime
        return _PlaywrightSessionDriver(
            **isolated,
            backend_id=selected.backend_id,
            viewport=viewport,
            navigation_policy=navigation_policy,
            playwright_executable=executable,
            device=device,
            headless=self.headless,
            record_video=record_video,
            startup_trace=trace,
        )


@dataclass
class _WorkItem:
    operation: str
    payload: Mapping[str, Any]
    result_queue: queue.Queue[tuple[str, Any]]
    cancelled: Callable[[], bool] | None = None


@dataclass
class _WorkerState:
    driver: BrowserSessionDriver
    generation: int = 0
    references: dict[str, str] = field(default_factory=dict)
    # Role/name/nth descriptors from the snapshot that issued each ref; they
    # make recorded actions replayable without keeping page-internal keys.
    descriptors: dict[str, dict[str, Any]] = field(default_factory=dict)
    actions: collections.deque[dict[str, Any]] = field(
        default_factory=lambda: collections.deque(maxlen=MAX_BROWSER_ACTION_JOURNAL_ENTRIES)
    )
    actions_dropped: int = 0

    def invalidate_references(self) -> None:
        self.references.clear()
        self.descriptors.clear()

    def record(self, action: str, args: Mapping[str, Any], page_url: str) -> None:
        if len(self.actions) == self.actions.maxlen:
            self.actions_dropped += 1
        self.actions.append(
            action_record(action, args, page_url=page_url, at_unix_ms=int(time.time() * 1000))
        )


@dataclass
class _BrowserSession:
    session_id: str
    owner_id: str
    viewport: tuple[int, int]
    work_queue: queue.Queue[_WorkItem | None]
    stop_event: threading.Event
    created_at_ns: int
    last_used_ns: int
    thread: threading.Thread | None = None
    admission_done: threading.Event = field(default_factory=threading.Event)
    backend_id: str | None = None
    current_url: str = "about:blank"
    title: str = ""
    resource_receipt: GlobalResourceLeaseReceipt | Any | None = None
    resource_activity_bound: bool = False
    resource_status: str = "pending"
    resource_lock: threading.Lock = field(default_factory=threading.Lock)
    browser_closed_cleanly: bool | None = None
    stop_reason: str = "browser_worker_ended"
    device: str | None = None
    record_video: bool = False
    startup_trace: BrowserStartupTrace = field(default_factory=BrowserStartupTrace)
    preview_policy: BrowserNavigationPolicy | None = None
    unrestricted_policy: BrowserNavigationPolicy | None = None
    created_request_id: str | None = None
    created_operation_id: str | None = None


def _normalize_snapshot(
    state: _WorkerState,
    value: Mapping[str, Any],
    *,
    max_nodes: int,
    max_text_bytes: int,
) -> dict[str, Any]:
    raw_nodes = value.get("nodes")
    if not isinstance(raw_nodes, list):
        raise BrowserControlDriverFailure("browser snapshot nodes are invalid")
    state.generation += 1
    state.invalidate_references()
    nodes: list[dict[str, Any]] = []
    password_refs: set[str] = set()
    consumed_text_bytes = 0
    truncated = bool(value.get("truncated")) or len(raw_nodes) > max_nodes
    # Keep state flags even when a later text field exhausts the budget.
    # A fixed order also makes truncated observations independent of hash seed.
    allowed_node_fields = (
        "value_present",
        "checked",
        "disabled",
        "focused",
        "level",
        "role",
        "kind",
        "name",
        "href",
        "value",
    )
    for raw in raw_nodes[:max_nodes]:
        if not isinstance(raw, Mapping):
            raise BrowserControlDriverFailure("browser snapshot node is invalid")
        handle_key = raw.get("handle_key")
        if not isinstance(handle_key, str) or _HANDLE_KEY.fullmatch(handle_key) is None:
            raise BrowserControlDriverFailure("browser snapshot handle is invalid")
        node: dict[str, Any] = {}
        for key in allowed_node_fields:
            item = raw.get(key)
            if item is None:
                continue
            if key in {"role", "name", "kind", "href", "value"}:
                if not isinstance(item, str):
                    raise BrowserControlDriverFailure(
                        "browser snapshot text field is invalid"
                    )
                remaining = max_text_bytes - consumed_text_bytes
                normalized, was_truncated = _truncate_utf8(item, remaining)
                if normalized:
                    node[key] = normalized
                    consumed_text_bytes += len(normalized.encode("utf-8"))
                if was_truncated:
                    truncated = True
                    break
            elif key in {"value_present", "checked", "disabled", "focused"}:
                if not isinstance(item, bool):
                    raise BrowserControlDriverFailure(
                        "browser snapshot boolean field is invalid"
                    )
                node[key] = item
            elif key == "level":
                if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 6:
                    raise BrowserControlDriverFailure(
                        "browser snapshot heading level is invalid"
                    )
                node[key] = item
        if consumed_text_bytes >= max_text_bytes:
            truncated = True
        reference = f"s{state.generation}-n{len(nodes) + 1}"
        state.references[reference] = handle_key
        if "value_present" in raw:  # only password inputs report presence, never value
            password_refs.add(reference)
        node["ref"] = reference
        nodes.append(node)
        if consumed_text_bytes >= max_text_bytes:
            break
    occurrences: dict[tuple[str, str], int] = {}
    for node in nodes:
        key = (str(node.get("role") or ""), str(node.get("name") or ""))
        state.descriptors[node["ref"]] = {
            "role": key[0],
            "name": key[1],
            "semantic_index": occurrences.get(key, 0),
            "password_input": node["ref"] in password_refs,
        }
        occurrences[key] = occurrences.get(key, 0) + 1
    for descriptor in state.descriptors.values():
        descriptor["semantic_count"] = occurrences[(descriptor["role"], descriptor["name"])]
    hash_payload = json.dumps(
        [{key: item for key, item in node.items() if key != "ref"} for node in nodes],
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    viewport = value.get("viewport", {})
    if not isinstance(viewport, Mapping):
        viewport = {}
    return {
        "schema_version": BROWSER_CONTROL_SCHEMA_VERSION,
        "url": _truncate_utf8(
            str(value.get("url") or ""), MAX_BROWSER_URL_BYTES
        )[0],
        "title": _truncate_utf8(str(value.get("title") or ""), 4_096)[0],
        "refs_generation": state.generation,
        "snapshot_sha256": hashlib.sha256(hash_payload).hexdigest(),
        "nodes": nodes,
        "node_count": len(nodes),
        "text_bytes": consumed_text_bytes,
        "truncated": truncated,
        "viewport": {
            "width": int(viewport.get("width") or 0),
            "height": int(viewport.get("height") or 0),
        },
    }


def _execute_worker_item(state: _WorkerState, item: _WorkItem) -> Any:
    if item.cancelled is not None and item.cancelled():
        raise BrowserControlCancelled("browser request was cancelled before execution")
    payload = item.payload
    if item.operation == "comfy.template_export":
        from .comfy_template_export import export_on_browser_driver
        return export_on_browser_driver(state.driver, **payload)
    if item.operation == "vision.capture":
        return state.driver.vision_capture(timeout_ms=int(payload["timeout_ms"]))
    if item.operation == "vision.click":
        try:
            result = state.driver.vision_click(**payload)
            state.record("pixel_click", {"x": payload["x"], "y": payload["y"],
                         "screen_sha256": payload["screen_sha256"]}, str(result.get("url") or ""))
            return result
        finally:
            state.invalidate_references()
    if item.operation == "navigate":
        try:
            result = dict(
                state.driver.navigate(
                    str(payload["url"]),
                    policy=str(payload["policy"]),
                    timeout_ms=int(payload["timeout_ms"]),
                )
            )
        finally:
            state.invalidate_references()
        state.record("browse", {"url": str(payload["url"])}, str(result.get("url") or ""))
        result["refs_invalidated"] = True
        return result
    if item.operation == "snapshot":
        raw = state.driver.snapshot(
            include_text=bool(payload["include_text"]),
            max_nodes=int(payload["max_nodes"]),
        )
        return _normalize_snapshot(
            state,
            raw,
            max_nodes=int(payload["max_nodes"]),
            max_text_bytes=int(payload["max_text_bytes"]),
        )
    if item.operation == "action":
        reference = str(payload["ref"])
        handle_key = state.references.get(reference)
        if handle_key is None:
            raise BrowserControlStaleReference(
                "semantic browser reference is stale; take a fresh snapshot"
            )
        descriptor = dict(state.descriptors.get(reference) or {})
        try:
            result = dict(
                state.driver.act(
                    handle_key,
                    str(payload["interaction"]),
                    payload["arguments"],
                    timeout_ms=int(payload["timeout_ms"]),
                )
            )
        finally:
            # The page may have changed even if the driver failed. A successful
            # post-action snapshot below establishes its own fresh references.
            state.invalidate_references()
        interaction = str(payload["interaction"])
        recorded = {key: descriptor[key] for key in ("role", "name", "semantic_index", "semantic_count")
                    if key in descriptor}
        arguments = payload["arguments"]
        if interaction == "fill":
            secret = looks_secret_field(
                name=str(descriptor.get("name") or ""),
                password_input=bool(descriptor.get("password_input")),
            )
            recorded["value"] = REDACTED if secret else str(arguments.get("text", ""))
        elif interaction == "select_option":
            recorded["option"] = str(arguments.get("option", ""))
        elif interaction == "press":
            recorded["key"] = str(arguments.get("key", ""))
        state.record(interaction, recorded, str(result.get("url") or ""))
        result["refs_invalidated"] = True
        if payload.get("observe_after"):
            try:
                raw = state.driver.snapshot(include_text=True, max_nodes=200)
                result["observation"] = _normalize_snapshot(
                    state, raw, max_nodes=200, max_text_bytes=16 * 1024)
            except Exception as error:
                # The action has already committed. A failed observation must
                # never turn it into a retryable failed action or leave refs live.
                state.invalidate_references()
                result["observation_error"] = {
                    "code": "post_action_observation_failed",
                    "error_type": type(error).__name__,
                    "action_completed": True,
                }
        return result
    if item.operation == "screenshot":
        content = state.driver.screenshot(
            full_page=bool(payload["full_page"]),
            timeout_ms=int(payload["timeout_ms"]),
        )
        state.record("screenshot", {"path": "screenshot.png"}, "")
        return content
    if item.operation == "upload":
        reference = str(payload["ref"])
        handle_key = state.references.get(reference)
        if handle_key is None:
            raise BrowserControlStaleReference(
                "semantic browser reference is stale; take a fresh snapshot"
            )
        descriptor = dict(state.descriptors.get(reference) or {})
        files = list(payload["files"])
        try:
            result = dict(state.driver.upload(handle_key, files, timeout_ms=int(payload["timeout_ms"])))
        finally:
            # A failed upload may already have changed the page's file input.
            state.invalidate_references()
        recorded = {key: descriptor[key] for key in ("role", "name", "semantic_index", "semantic_count")
                    if key in descriptor}
        recorded["files"] = [str(item["name"]) for item in files]
        state.record("upload", recorded, str(result.get("url") or ""))
        result["refs_invalidated"] = True
        return result
    if item.operation == "download":
        reference = str(payload["ref"])
        handle_key = state.references.get(reference)
        if handle_key is None:
            raise BrowserControlStaleReference("semantic browser reference is stale; take a fresh snapshot")
        descriptor = dict(state.descriptors.get(reference) or {})
        try:
            result = dict(state.driver.download(handle_key, max_bytes=int(payload["max_bytes"]),
                                                timeout_ms=int(payload["timeout_ms"])))
            state.record("click", {key: descriptor[key] for key in ("role", "name", "semantic_index", "semantic_count") if key in descriptor}, str(result.get("url") or ""))
            return result
        finally:
            state.invalidate_references()
    if item.operation == "capture":
        return state.driver.capture(str(payload["action"]))
    if item.operation == "video_export":
        export_fn = getattr(state.driver, "export_video", None)
        if not callable(export_fn):
            raise BrowserControlInvalidRequest("browser backend does not support video export")
        result = dict(
            export_fn(
                format=str(payload.get("format") or "mp4"),
                timeout_ms=int(payload["timeout_ms"]),
            )
        )
        state.invalidate_references()
        return result
    if item.operation == "codegen":
        return {"actions": list(state.actions), "actions_dropped": state.actions_dropped}
    if item.operation == "layout":
        return dict(state.driver.inspect_layout(selectors=payload["selectors"], max_matches=payload["max_matches"]))
    if item.operation == "extract_html":
        return dict(state.driver.extract_html(
            max_bytes=int(payload["max_bytes"]), wait_ms=int(payload["wait_ms"]),
            **({"source_only": True} if payload.get("source_only") is True else {}),
        ))
    if item.operation == "journal":
        result = dict(state.driver.journal(clear=bool(payload["clear"])))
        result["actions"] = list(state.actions)
        result["actions_dropped"] = state.actions_dropped
        if payload["clear"]:
            state.actions.clear()
            state.actions_dropped = 0
        return result
    if item.operation == "route_blocks":
        return dict(state.driver.set_route_blocks(tuple(payload["patterns"])))
    raise BrowserControlInvalidRequest("browser worker operation is unsupported")


class BrowserControlRuntime:
    """Owner-scoped bounded session registry and artifact boundary."""

    def __init__(
        self,
        artifact_store: ProductArtifactStore,
        *,
        driver_factory: BrowserDriverFactory | None = None,
        navigation_policy: BrowserNavigationPolicy | None = None,
        operation_log: OperationDebugLog | None = None,
        resource_broker: GlobalResourceBroker | BrowserResourceBroker | None = None,
        owner_instance_id: str | None = None,
        session_ttl_seconds: int = DEFAULT_BROWSER_SESSION_TTL_SECONDS,
        maximum_sessions: int = MAX_BROWSER_SESSIONS,
        maximum_sessions_per_owner: int = MAX_BROWSER_SESSIONS_PER_OWNER,
        queue_size: int = MAX_BROWSER_SESSION_QUEUE,
        unrestricted_enabled_reader: Callable[[], bool] | None = None,
    ) -> None:
        if not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be a ProductArtifactStore")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        if resource_broker is not None and owner_instance_id is None:
            raise ValueError("owner_instance_id is required with resource_broker")
        if owner_instance_id is not None and _RESOURCE_ID.fullmatch(owner_instance_id) is None:
            raise ValueError("owner_instance_id is invalid")
        if not 1 <= session_ttl_seconds <= 3_600:
            raise ValueError("session_ttl_seconds is outside its bound")
        if not 1 <= maximum_sessions <= MAX_BROWSER_SESSIONS:
            raise ValueError("maximum_sessions is outside its bound")
        if not 1 <= maximum_sessions_per_owner <= maximum_sessions:
            raise ValueError("maximum_sessions_per_owner is outside its bound")
        if not 1 <= queue_size <= MAX_BROWSER_SESSION_QUEUE:
            raise ValueError("queue_size is outside its bound")
        self.artifact_store = artifact_store
        self.driver_factory = driver_factory or DefaultBrowserDriverFactory()
        self._navigation_configuration_valid = True
        if navigation_policy is not None:
            self.navigation_policy = navigation_policy
        else:
            try:
                self.navigation_policy = BrowserNavigationPolicy.from_environment()
            except (BrowserControlError, ValueError):
                self.navigation_policy = BrowserNavigationPolicy()
                self._navigation_configuration_valid = False
        self.operation_log = operation_log
        self.resource_broker = resource_broker
        self.owner_instance_id = owner_instance_id
        self.session_ttl_ns = session_ttl_seconds * 1_000_000_000
        self.resource_lease_duration_ns = (
            session_ttl_seconds + BROWSER_RESOURCE_LEASE_GRACE_SECONDS
        ) * 1_000_000_000
        self.maximum_sessions = maximum_sessions
        self.maximum_sessions_per_owner = maximum_sessions_per_owner
        self.queue_size = queue_size
        self._lock = threading.RLock()
        self._sessions: dict[str, _BrowserSession] = {}
        # Temporary read authority for exact images actually disclosed to a
        # principal. Do not attach owner metadata to content-addressed PNGs:
        # identical captures can legitimately belong to different principals.
        self._captured_images = collections.OrderedDict()
        self._reservations: dict[str, _BrowserSession] = {}
        self._orphans: dict[str, _BrowserSession] = {}
        self._draining = False
        self._unrestricted_enabled_reader = unrestricted_enabled_reader

    def _unrestricted_enabled(self) -> bool:
        reader = self._unrestricted_enabled_reader
        if not callable(reader):
            return False
        try:
            return reader() is True
        except Exception:
            return False

    def _emit(
        self,
        event_type: str,
        *,
        outcome: str,
        details: Mapping[str, Any],
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(
                level=level,
                event_type=event_type,
                component="browser-control",
                message="A bounded browser-control lifecycle event completed.",
                details=dict(details),
                outcome=outcome,
                durable=True,
            )
        except Exception:
            return

    def availability(self) -> dict[str, Any]:
        observed = tuple(self.driver_factory.availability())
        available = next((item for item in observed if item.available), None)
        with self._lock:
            draining = self._draining
            session_count = len(self._sessions)
            orphaned_worker_count = sum(
                item.thread is not None and item.thread.is_alive()
                for item in self._orphans.values()
            )
            orphaned_resource_count = sum(
                item.resource_receipt is not None
                and item.resource_status not in {"released", "expired", "revoked"}
                for item in self._orphans.values()
            )
        resource_governed = (
            self.resource_broker is not None and self.owner_instance_id is not None
        )
        configured = self._navigation_configuration_valid
        return {
            "schema_version": BROWSER_CONTROL_SCHEMA_VERSION,
            "available": (
                available is not None
                and resource_governed
                and configured
                and not draining
            ),
            "selected_backend": None if available is None else available.backend_id,
            "backends": [item.as_dict() for item in observed],
            "lifecycle_state": (
                "draining"
                if draining
                else (
                    "ready"
                    if available is not None and resource_governed and configured
                    else "blocked" if available is not None else "not_installed"
                )
            ),
            "session_count": session_count,
            "orphaned_worker_count": orphaned_worker_count,
            "orphaned_resource_count": orphaned_resource_count,
            "private_origins_configured": len(self.navigation_policy.private_origins),
            "navigation_configuration_valid": configured,
            "resource_governance": {
                "available": resource_governed,
                "lease_duration_seconds": self.resource_lease_duration_ns
                // 1_000_000_000,
                "per_session": {
                    "cpu_millicores": BROWSER_SESSION_CPU_MILLICORES,
                    "ram_bytes": BROWSER_SESSION_RAM_BYTES,
                    "process_slots": BROWSER_SESSION_PROCESS_SLOTS,
                    "io_read_bytes_per_second": BROWSER_SESSION_IO_BYTES_PER_SECOND,
                    "io_write_bytes_per_second": BROWSER_SESSION_IO_BYTES_PER_SECOND,
                    "network_receive_bytes_per_second": (
                        BROWSER_SESSION_NETWORK_RECEIVE_BYTES_PER_SECOND
                    ),
                    "network_send_bytes_per_second": (
                        BROWSER_SESSION_NETWORK_SEND_BYTES_PER_SECOND
                    ),
                },
            },
            "limits": {
                "maximum_sessions": self.maximum_sessions,
                "maximum_sessions_per_owner": self.maximum_sessions_per_owner,
                "queue_size_per_session": self.queue_size,
                "session_ttl_seconds": self.session_ttl_ns // 1_000_000_000,
                "operation_timeout_seconds": MAX_BROWSER_OPERATION_TIMEOUT_SECONDS,
                "snapshot_nodes": MAX_BROWSER_SNAPSHOT_NODES,
                "snapshot_text_bytes": MAX_BROWSER_SNAPSHOT_TEXT_BYTES,
                "screenshot_bytes": MAX_BROWSER_SCREENSHOT_BYTES,
                "full_page_screenshot_pixels": MAX_BROWSER_FULL_PAGE_PIXELS,
            },
        }

    @staticmethod
    def _owner_id(context: ApplicationServiceContext) -> str:
        return _bounded_text(
            context.principal.principal_id,
            "principal_id",
            maximum_bytes=256,
        )

    def _resource_request(
        self,
        session: _BrowserSession,
        *,
        submitted_at_ns: int,
    ) -> GlobalResourceRequest:
        if self.owner_instance_id is None:
            raise BrowserControlUnavailable(
                "global browser resource governance is unavailable"
            )
        return GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"resource/{session.session_id}",
            operation_id=f"browser/{session.session_id}",
            workload_id=f"browser/{session.session_id}",
            workload_kind="tool",
            owner_instance_id=self.owner_instance_id,
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(
                cpu_millicores=BROWSER_SESSION_CPU_MILLICORES,
                ram_bytes=BROWSER_SESSION_RAM_BYTES,
                process_slots=BROWSER_SESSION_PROCESS_SLOTS,
                io_read_bytes_per_second=BROWSER_SESSION_IO_BYTES_PER_SECOND,
                io_write_bytes_per_second=BROWSER_SESSION_IO_BYTES_PER_SECOND,
                vram_bytes_by_device={},
                network_receive_bytes_per_second=(
                    BROWSER_SESSION_NETWORK_RECEIVE_BYTES_PER_SECOND
                ),
                network_send_bytes_per_second=(
                    BROWSER_SESSION_NETWORK_SEND_BYTES_PER_SECOND
                ),
            ),
            submitted_at_ns=submitted_at_ns,
            lease_duration_ns=self.resource_lease_duration_ns,
            priority=300,
            preemptible=True,
        )

    def _admit_session_resource(
        self, session: _BrowserSession, context: ApplicationServiceContext,
    ) -> None:
        broker = self.resource_broker
        if broker is None:
            raise BrowserControlUnavailable(
                "global browser resource governance is unavailable"
            )
        now_ns = max(time.time_ns(), 1)
        request = self._resource_request(session, submitted_at_ns=now_ns)
        contention_deadline = time.monotonic() + MAX_BROWSER_ADMISSION_CONTENTION_SECONDS
        delay = 0.05
        while True:
            if self._draining or session.stop_event.is_set():
                raise BrowserControlUnavailable("browser runtime began draining")
            if context.cancelled():
                raise BrowserControlCancelled("browser session open was cancelled")
            if context.deadline_expired():
                raise BrowserControlTimeout("browser request deadline expired")
            try:
                outcome = broker.admit(request, now_ns=max(time.time_ns(), now_ns))
            except (GlobalResourceBrokerError, OSError, RuntimeError, ValueError) as exc:
                raise BrowserControlUnavailable(
                    "global browser resource admission is unavailable"
                ) from exc
            reason = getattr(outcome, "reason", None)
            if (outcome.admitted or outcome.receipt is not None
                    or type(reason) is not str
                    or reason.partition(":")[0] != "host_pressure_sampling"):
                break
            # This refusal issued no lease. Retry the identical request only for
            # sampler contention; every attempt performs a fresh full guard check.
            # Neither measured/unknown pressure nor exhausted capacity is retried.
            remaining = contention_deadline - time.monotonic()
            if remaining <= 0:
                break
            session.stop_event.wait(min(delay, remaining))
            delay = min(delay * 2, 0.25)
            if time.monotonic() >= contention_deadline:
                break
        if not outcome.admitted:
            reason = getattr(outcome, "reason", None)
            code = reason[:80].partition(":")[0] if type(reason) is str else ""
            # Keep only known categories, never another owner's ID or raw details.
            if code not in {
                "insufficient_resources", "unknown_vram_device", "unknown_provider_slot",
                "exclusive_workspace_conflict", "provider_quota_not_configured",
                "provider_token_quota_exceeded", "provider_cost_quota_exceeded",
                "host_pressure_loading", "host_pressure_stale", "host_pressure_commit",
                "host_pressure_cpu", "host_pressure_ram", "host_pressure_vram",
                "host_pressure_interrupted", "host_pressure_sampling", "host_pressure_unknown",
            }:
                code = "resource_admission_rejected"
            if code == "host_pressure_unknown":
                from .host_resource_pressure import resource_observation_reason
                observation = resource_observation_reason(reason)
                if observation is not None:
                    code += "; observation=" + observation
            raise BrowserControlBusy(
                "global browser resource admission was rejected (" + code + ")"
            )
        if outcome.receipt is None:
            raise BrowserControlUnavailable(
                "global browser resource admission is inconsistent: admitted without receipt"
            )
        session.resource_receipt = outcome.receipt
        session.resource_status = "admitted"
        try:
            broker.bind_activity(
                outcome.receipt,
                activity_kind="browser_session",
                activity_id=session.session_id,
                now_ns=max(time.time_ns(), now_ns + 1),
            )
        except (GlobalResourceBrokerError, OSError, RuntimeError, ValueError) as exc:
            session.resource_status = "cleanup_required"
            self._release_session_resource(
                session,
                reason="browser_activity_bind_failed",
            )
            raise BrowserControlUnavailable(
                "global browser activity binding is unavailable"
            ) from exc
        session.resource_activity_bound = True
        session.resource_status = "active"

    def _renew_session_resource(self, session: _BrowserSession) -> None:
        broker = self.resource_broker
        if broker is None or self.owner_instance_id is None:
            raise BrowserControlUnavailable(
                "global browser resource governance is unavailable"
            )
        with session.resource_lock:
            receipt = session.resource_receipt
            if receipt is None or session.resource_status != "active":
                raise BrowserControlUnavailable(
                    "browser resource lease is not active"
                )
            now_ns = max(time.time_ns(), 1)
            if receipt.expires_at_ns - now_ns > self.session_ttl_ns:
                return
            try:
                session.resource_receipt = broker.renew(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=self.owner_instance_id,
                    now_ns=now_ns,
                    lease_duration_ns=self.resource_lease_duration_ns,
                )
            except (GlobalResourceBrokerError, OSError, RuntimeError, ValueError) as exc:
                session.resource_status = "cleanup_required"
                raise BrowserControlUnavailable(
                    "browser resource lease could not be renewed"
                ) from exc

    def _release_session_resource(
        self,
        session: _BrowserSession,
        *,
        reason: str,
    ) -> bool:
        broker = self.resource_broker
        if broker is None or self.owner_instance_id is None:
            return session.resource_receipt is None
        with session.resource_lock:
            receipt = session.resource_receipt
            if receipt is None:
                return True
            if session.resource_status in {"released", "expired", "revoked"}:
                return True
            try:
                if session.resource_activity_bound:
                    broker.confirm_activity_stopped(
                        lease_id=receipt.lease_id,
                        fencing_token=receipt.fencing_token,
                        owner_instance_id=self.owner_instance_id,
                        operation_id=receipt.request.operation_id,
                        activity_kind="browser_session",
                        activity_id=session.session_id,
                        now_ns=max(time.time_ns(), 1),
                        reason=reason,
                    )
                    session.resource_activity_bound = False
                    session.resource_status = "activity_stopped"
                view = broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=self.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    now_ns=max(time.time_ns(), 1),
                    reason=reason,
                    forced=False,
                )
                status = str(getattr(view, "status", "released"))
                session.resource_status = (
                    status
                    if status in {"released", "expired", "revoked"}
                    else "released"
                )
                return True
            except (GlobalResourceBrokerError, OSError, RuntimeError, ValueError):
                session.resource_status = "cleanup_required"
                return False

    def _session_worker(
        self,
        session: _BrowserSession,
        ready: queue.Queue[tuple[str, Any]],
    ) -> None:
        driver: BrowserSessionDriver | None = None
        try:
            # Only the built-in factory accepts detailed tracing. Custom factories
            # retain their existing signature and get the aggregate driver interval.
            timing = ({"startup_trace": session.startup_trace}
                      if type(self.driver_factory) is DefaultBrowserDriverFactory else {})
            with session.startup_trace.measure("driver_init"):
                driver = self.driver_factory.open_session(
                    viewport=session.viewport,
                    navigation_policy=session.preview_policy or session.unrestricted_policy or self.navigation_policy,
                    **({} if session.device is None else {"device": session.device}),
                    **({} if not session.record_video else {"record_video": True}),
                    **timing,
                )
            session.backend_id = driver.backend_id
            state = _WorkerState(driver)
            ready.put_nowait(("ok", driver.backend_id))
            while not session.stop_event.is_set():
                if (
                    time.monotonic_ns() - session.last_used_ns
                    >= self.session_ttl_ns
                ):
                    session.stop_reason = "browser_session_expired"
                    session.stop_event.set()
                    break
                try:
                    item = session.work_queue.get(timeout=0.2)
                except queue.Empty:
                    maintenance = getattr(driver, "capture_maintenance", None)
                    if maintenance is not None:
                        maintenance()
                    continue
                if item is None:
                    break
                try:
                    result = _execute_worker_item(state, item)
                    response = ("ok", result)
                except BaseException as exc:
                    response = ("error", exc)
                try:
                    item.result_queue.put_nowait(response)
                except queue.Full:
                    pass
                if response[0] == "ok":
                    maintenance = getattr(driver, "capture_maintenance", None)
                    if maintenance is not None:
                        try:
                            maintenance()
                        except BaseException:
                            session.stop_reason = "browser_maintenance_failed"
                            session.stop_event.set()
                            raise
        except BaseException as exc:
            if isinstance(exc, _BrowserDriverCleanupFailure):
                session.browser_closed_cleanly = False
            try:
                ready.put_nowait(("error", exc))
            except queue.Full:
                pass
        finally:
            while True:
                try:
                    pending = session.work_queue.get_nowait()
                except queue.Empty:
                    break
                if pending is not None:
                    try:
                        pending.result_queue.put_nowait(
                            ("error", BrowserControlCancelled("browser session closed"))
                        )
                    except queue.Full:
                        pass
            if driver is None and session.browser_closed_cleanly is None:
                session.browser_closed_cleanly = True
            elif driver is not None:
                try:
                    with session.startup_trace.measure("driver_close"):
                        session.browser_closed_cleanly = bool(driver.close())
                except Exception:
                    session.browser_closed_cleanly = False
            resource_clean = False
            if session.browser_closed_cleanly:
                with session.startup_trace.measure("resource_release"):
                    resource_clean = self._release_session_resource(
                        session,
                        reason=session.stop_reason,
                    )
            with self._lock:
                if self._sessions.get(session.session_id) is session:
                    self._sessions.pop(session.session_id, None)
                if resource_clean:
                    self._orphans.pop(session.session_id, None)
                else:
                    self._orphans[session.session_id] = session
            if session.stop_reason == "browser_session_open_failed":
                self._emit(
                    "browser.session.startup_cleanup",
                    outcome="success" if resource_clean and session.browser_closed_cleanly else "degraded",
                    details={"session_id": session.session_id, "owner_id": session.owner_id,
                             "browser_clean": session.browser_closed_cleanly,
                             "resource_clean": resource_clean,
                             "startup": session.startup_trace.snapshot()},
                )
            if session.stop_reason == "browser_session_expired":
                clean = session.browser_closed_cleanly is True and resource_clean
                self._emit(
                    "browser.session.expired",
                    outcome="success" if clean else "degraded",
                    details={"session_id": session.session_id, "clean": clean},
                    level="INFO" if clean else "WARNING",
                )
            elif session.stop_reason == "browser_maintenance_failed":
                self._emit(
                    "browser.session.maintenance_failed",
                    outcome="degraded",
                    details={"session_id": session.session_id,
                             "clean": session.browser_closed_cleanly is True and resource_clean},
                    level="WARNING",
                )

    def _retire_session(self, session: _BrowserSession) -> None:
        # Keep the worker and lease visible to shutdown until cleanup finishes.
        with self._lock:
            if self._sessions.get(session.session_id) is session:
                self._orphans[session.session_id] = session
                self._sessions.pop(session.session_id)

    def _sweep_expired(self) -> None:
        now = time.monotonic_ns()
        with self._lock:
            expired = tuple(
                session
                for session in self._sessions.values()
                if now - session.last_used_ns >= self.session_ttl_ns
            )
            retryable_orphans = tuple(
                session
                for session in self._orphans.values()
                if session.thread is None or not session.thread.is_alive()
            )
            for session in expired:
                self._retire_session(session)
        for session in expired:
            self._signal_stop(
                session,
                reason="browser_session_expired",
            )
        for session in expired:
            self._stop_record(
                session,
                reason="browser_session_expired",
            )
        for session in retryable_orphans:
            clean = self._stop_record(
                session,
                reason=session.stop_reason,
            )
            if clean:
                self._emit(
                    "browser.session.cleanup_retried",
                    outcome="success",
                    details={"session_id": session.session_id, "clean": True},
                )

    def open_session(
        self, context: ApplicationServiceContext, *, viewport: tuple[int, int],
        device: str | None = None, preview_origins: Sequence[str] = (),
        policy: str | None = None, record_video: bool = False,
    ) -> dict[str, Any]:
        if type(record_video) is not bool:
            raise BrowserControlInvalidRequest("record_video must be boolean")
        if policy not in {None, "public", "private_exact", "unrestricted"}:
            raise BrowserControlInvalidRequest("browser session policy is unsupported")
        if policy == "unrestricted":
            if preview_origins:
                raise BrowserControlInvalidRequest("unrestricted browser session cannot combine with preview_origins")
            if not self._unrestricted_enabled():
                raise BrowserControlForbidden(
                    "Unrestricted browser mode is off. Enable it in Settings or Chat permissions first."
                )
            unrestricted_policy = self.navigation_policy.for_unrestricted()
            return self._open_session(
                context, viewport=viewport, device=device, preview_policy=None,
                unrestricted_policy=unrestricted_policy, record_video=record_video,
            )
        try:
            preview_policy = self.navigation_policy.for_preview(preview_origins) if preview_origins else None
        except ValueError as exc:
            raise BrowserControlInvalidRequest(str(exc)) from exc
        return self._open_session(
            context, viewport=viewport, device=device, preview_policy=preview_policy,
            record_video=record_video,
        )

    def open_managed_preview(self, context, *, origin, viewport):
        # Internal composition only: the managed static server already owns this
        # bound port. No public service accepts an origin for this bridge.
        origins = normalize_preview_origins([origin])
        policy = BrowserNavigationPolicy(origins, preview_origins=origins)
        return self._open_session(context, viewport=viewport, device=None, preview_policy=policy)

    def close_managed_preview(self, context, *, session_id):
        try:
            return self.close_session(context, session_id)
        except BrowserControlNotFound:
            # A TTL may have removed the public session, but an unclean driver
            # or lease remains an orphan. Absence alone cannot prove cleanup.
            with self._lock:
                pending = self._orphans.get(session_id) or self._reservations.get(session_id)
                if pending is not None:
                    if pending.owner_id != self._owner_id(context):
                        raise BrowserControlForbidden("Preview cleanup belongs to another principal")
                    raise BrowserControlDriverFailure("Preview browser cleanup is still pending")
            return {'session_id': session_id, 'closed': True, 'clean': True}

    def preview_frame(self, context, *, session_id):
        selected = self._owned_session(context, session_id)
        if selected.preview_policy is None:
            raise BrowserControlForbidden("Transient frames require a contained preview session")
        content = self._submit(context, session_id, 'screenshot',
            {'full_page': False, 'timeout_ms': 5000}, timeout_seconds=5)
        if (not isinstance(content, bytes) or not content.startswith(b'\x89PNG\r\n\x1a\n')
                or len(content) > 4 * 1024 * 1024):
            raise BrowserControlDriverFailure("Preview frame exceeded its image bound")
        return content

    def _open_session(self, context, *, viewport, device, preview_policy, unrestricted_policy=None, record_video=False):
        if device is not None and device not in BROWSER_DEVICE_PRESETS:
            raise BrowserControlInvalidRequest("browser device preset is not reviewed")
        owner_id = self._owner_id(context)
        self._sweep_expired()
        if context.cancelled():
            raise BrowserControlCancelled("browser session open was cancelled")
        if context.deadline_expired():
            raise BrowserControlTimeout("browser request deadline expired")
        startup_trace = BrowserStartupTrace()
        with startup_trace.measure("availability"):
            availability = self.availability()
        if not availability["available"]:
            raise BrowserControlUnavailable("optional browser runtime is unavailable")
        width, height = viewport
        if not 320 <= width <= 1_920 or not 240 <= height <= 1_080:
            raise BrowserControlInvalidRequest("browser viewport is outside its bound")
        session_id = "browser-" + uuid.uuid4().hex
        now = time.monotonic_ns()
        track_origin = preview_policy is not None or unrestricted_policy is not None
        session = _BrowserSession(
            session_id,
            owner_id,
            viewport,
            queue.Queue(maxsize=self.queue_size),
            threading.Event(),
            now,
            now,
            device=device,
            record_video=bool(record_video),
            startup_trace=startup_trace,
            preview_policy=preview_policy,
            unrestricted_policy=unrestricted_policy,
            created_request_id=context.request_id if track_origin else None,
            created_operation_id=context.operation_id if track_origin else None,
        )
        ready: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)
        thread = threading.Thread(
            target=self._session_worker,
            args=(session, ready),
            name=f"ar-browser-{session_id[-8:]}",
            daemon=True,
        )
        with self._lock:
            if self._draining:
                raise BrowserControlUnavailable("browser runtime is draining")
            total = len(self._sessions) + len(self._reservations) + len(self._orphans)
            if total >= self.maximum_sessions:
                raise BrowserControlBusy("browser session capacity is full")
            owner_total = sum(
                item.owner_id == owner_id for item in self._sessions.values()
            ) + sum(
                item.owner_id == owner_id for item in self._reservations.values()
            )
            if owner_total >= self.maximum_sessions_per_owner:
                raise BrowserControlBusy("browser owner session capacity is full")
            self._reservations[session_id] = session
        try:
            # Capacity stays reserved, but slow resource observation must not
            # serialize commands or cleanup for unrelated browser sessions.
            with startup_trace.measure("admission"):
                self._admit_session_resource(session, context)
            with self._lock:
                if self._draining or session.stop_event.is_set():
                    raise BrowserControlUnavailable("browser runtime began draining")
                if context.cancelled():
                    raise BrowserControlCancelled("browser session open was cancelled")
                if context.deadline_expired():
                    raise BrowserControlTimeout("browser request deadline expired")
                # The start decision shares stop_all's lock. Only a started
                # thread is published; shutdown never joins an unstarted one.
                thread.start()
                session.thread = thread
        except BaseException as error:
            resource_clean = self._release_session_resource(
                session, reason="browser_session_open_failed",
            )
            with self._lock:
                self._reservations.pop(session_id, None)
                if resource_clean:
                    self._orphans.pop(session_id, None)
                else:
                    self._orphans[session_id] = session
            self._emit("browser.session.startup_failed", outcome="failed",
                details={"session_id": session_id, "owner_id": owner_id,
                         "failure_type": type(error).__name__,
                         "startup": startup_trace.snapshot()})
            raise
        finally:
            session.admission_done.set()
        try:
            initialization_deadline = (
                time.monotonic() + MAX_BROWSER_SESSION_INIT_SECONDS
            )
            with startup_trace.measure("ready_wait"):
                while True:
                    if context.cancelled():
                        raise BrowserControlCancelled(
                            "browser session open was cancelled"
                        )
                    if context.deadline_expired():
                        raise BrowserControlTimeout("browser request deadline expired")
                    remaining = initialization_deadline - time.monotonic()
                    if remaining <= 0:
                        raise BrowserControlTimeout(
                            "browser session initialization timed out"
                        )
                    try:
                        status, value = ready.get(timeout=min(0.05, remaining))
                        break
                    except queue.Empty:
                        continue
            if status != "ok":
                if isinstance(value, BrowserControlError):
                    raise value
                raise BrowserControlUnavailable("browser session could not start") from value
            session.backend_id = str(value)
            with self._lock:
                if self._draining:
                    raise BrowserControlUnavailable("browser runtime began draining")
                self._sessions[session_id] = session
            self._emit(
                "browser.session.opened",
                outcome="success",
                details={
                    "session_id": session_id,
                    "owner_id": owner_id,
                    "backend_id": session.backend_id,
                    "startup": startup_trace.snapshot(),
                },
            )
            return self._session_summary(session)
        except BaseException as error:
            # Capture the unfinished stage before cleanup; a late clean shutdown
            # must not turn the original timeout/cancellation into a success.
            failed_at = startup_trace.snapshot()
            clean = self._stop_record(
                session,
                reason="browser_session_open_failed",
            )
            self._emit("browser.session.startup_failed", outcome="failed",
                details={"session_id": session_id, "owner_id": owner_id,
                         "failure_type": type(error).__name__, "clean": clean,
                         "startup_at_failure": failed_at,
                         "startup": startup_trace.snapshot()})
            raise
        finally:
            with self._lock:
                self._reservations.pop(session_id, None)

    @staticmethod
    def _session_summary(session: _BrowserSession) -> dict[str, Any]:
        summary = {
            "session_id": session.session_id,
            "backend_id": session.backend_id,
            "viewport": {
                "width": session.viewport[0],
                "height": session.viewport[1],
            },
            "current_url": session.current_url,
            "title": session.title,
            "created_at_monotonic_ns": session.created_at_ns,
            "last_used_monotonic_ns": session.last_used_ns,
        }
        if session.preview_policy is not None:
            summary["mode"] = "preview"
            summary["preview_origins"] = list(session.preview_policy.preview_origins)
            summary["created_request_id"] = session.created_request_id
            summary["created_operation_id"] = session.created_operation_id
        elif session.unrestricted_policy is not None:
            summary["mode"] = "unrestricted"
            summary["created_request_id"] = session.created_request_id
            summary["created_operation_id"] = session.created_operation_id
        else:
            summary["mode"] = "standard"
        if session.record_video:
            summary["record_video"] = True
        receipt = session.resource_receipt
        summary["resource_lease"] = (
            None
            if receipt is None
            else {
                "lease_id": receipt.lease_id,
                "status": session.resource_status,
                "expires_at_ns": receipt.expires_at_ns,
            }
        )
        return summary

    def list_sessions(self, context: ApplicationServiceContext) -> dict[str, Any]:
        owner_id = self._owner_id(context)
        self._sweep_expired()
        with self._lock:
            sessions = tuple(
                self._session_summary(item)
                for item in sorted(
                    self._sessions.values(), key=lambda value: value.session_id
                )
                if item.owner_id == owner_id
            )
        return {
            "schema_version": BROWSER_CONTROL_SCHEMA_VERSION,
            "sessions": list(sessions),
            "session_count": len(sessions),
        }

    def _owned_session(
        self, context: ApplicationServiceContext, session_id: str
    ) -> _BrowserSession:
        if _SESSION_ID.fullmatch(session_id) is None:
            raise BrowserControlInvalidRequest("browser session_id is invalid")
        owner_id = self._owner_id(context)
        self._sweep_expired()
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise BrowserControlNotFound("browser session was not found")
            if session.owner_id != owner_id:
                raise BrowserControlForbidden("browser session belongs to another principal")
            if session.unrestricted_policy is not None and not self._unrestricted_enabled():
                self._retire_session(session)
                revoked = session
            else:
                revoked = None
                session.last_used_ns = time.monotonic_ns()
        if revoked is not None:
            self._stop_record(revoked, reason="unrestricted_browser_disabled")
            raise BrowserControlForbidden("Unrestricted browser mode was disabled; session closed.")
        return session

    @staticmethod
    def _signal_stop(session: _BrowserSession, *, reason: str) -> None:
        session.stop_reason = reason
        session.stop_event.set()
        try:
            session.work_queue.put_nowait(None)
        except queue.Full:
            pass

    def _stop_record(self, session: _BrowserSession, *, reason: str) -> bool:
        self._signal_stop(session, reason=reason)
        deadline = time.monotonic() + MAX_BROWSER_SESSION_CLOSE_SECONDS
        # Admission may still return a lease. Its owner must finish the start
        # decision/cleanup before anyone can claim this record is clean.
        if not session.admission_done.wait(timeout=MAX_BROWSER_SESSION_CLOSE_SECONDS):
            with self._lock:
                # Completion may have raced the timeout. Do not resurrect a
                # fully cleaned record after its opener removed the orphan.
                if not session.admission_done.is_set():
                    self._orphans[session.session_id] = session
                    return False
        thread = session.thread
        if thread is not None:
            with session.startup_trace.measure("stop_join"):
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
        worker_clean = thread is None or not thread.is_alive()
        browser_clean = thread is None or session.browser_closed_cleanly is True
        resource_clean = (
            self._release_session_resource(session, reason=reason)
            if worker_clean and browser_clean
            else False
        )
        clean = worker_clean and browser_clean and resource_clean
        with self._lock:
            if clean:
                self._orphans.pop(session.session_id, None)
            else:
                self._orphans[session.session_id] = session
        return clean

    def close_session(
        self, context: ApplicationServiceContext, session_id: str
    ) -> dict[str, Any]:
        session = self._owned_session(context, session_id)
        self._retire_session(session)
        clean = self._stop_record(
            session,
            reason="browser_session_closed",
        )
        self._emit(
            "browser.session.closed",
            outcome="success" if clean else "degraded",
            details={"session_id": session_id, "clean": clean,
                     "startup": session.startup_trace.snapshot()},
            level="INFO" if clean else "WARNING",
        )
        if not clean:
            raise BrowserControlDriverFailure(
                "browser session cleanup did not complete cleanly"
            )
        return {
            "session_id": session_id,
            "closed": True,
            "clean": True,
            "resource_lease": {
                "lease_id": session.resource_receipt.lease_id,
                "status": session.resource_status,
            },
        }

    def _submit(
        self,
        context: ApplicationServiceContext,
        session_id: str,
        operation: str,
        payload: Mapping[str, Any],
        *,
        timeout_seconds: int,
    ) -> Any:
        if context.cancelled():
            raise BrowserControlCancelled("browser request was cancelled before submission")
        if context.deadline_expired():
            raise BrowserControlTimeout("browser request expired before submission")
        session = self._owned_session(context, session_id)
        try:
            self._renew_session_resource(session)
        except BrowserControlUnavailable:
            self._retire_session(session)
            self._stop_record(
                session,
                reason="browser_resource_renewal_failed",
            )
            raise
        result_queue: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)
        try:
            session.work_queue.put_nowait(_WorkItem(operation, dict(payload), result_queue,
                lambda: context.cancelled() or context.deadline_expired() or self._draining))
        except queue.Full as exc:
            raise BrowserControlBusy("browser session queue is full") from exc
        deadline = time.monotonic() + timeout_seconds
        while True:
            if context.cancelled():
                self._retire_session(session)
                self._stop_record(
                    session,
                    reason="browser_operation_cancelled",
                )
                raise BrowserControlCancelled("browser operation was cancelled")
            if context.deadline_expired():
                self._retire_session(session)
                self._stop_record(
                    session,
                    reason="browser_request_deadline_expired",
                )
                raise BrowserControlTimeout("browser request deadline expired")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._retire_session(session)
                self._stop_record(
                    session,
                    reason="browser_operation_timed_out",
                )
                raise BrowserControlTimeout("browser operation timed out")
            try:
                status, value = result_queue.get(timeout=min(0.05, remaining))
            except queue.Empty:
                continue
            if status != "ok":
                if isinstance(value, BrowserControlError):
                    raise value
                raise BrowserControlDriverFailure("browser driver operation failed") from value
            with self._lock:
                if session_id in self._sessions:
                    session.last_used_ns = time.monotonic_ns()
                    if isinstance(value, Mapping):
                        session.current_url = str(value.get("url") or session.current_url)
                        session.title = str(value.get("title") or session.title)
            return value

    def navigate(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        url: str,
        policy: str | None,
        confirm_private: bool,
        timeout_seconds: int,
    ) -> Mapping[str, Any]:
        session = self._owned_session(context, session_id)
        if policy is None:
            policy = "unrestricted" if session.unrestricted_policy is not None else "public"
        if session.unrestricted_policy is not None and policy != "unrestricted":
            raise BrowserControlForbidden(
                "unrestricted browser sessions must use navigation_policy='unrestricted'"
            )
        if session.unrestricted_policy is None and policy == "unrestricted":
            raise BrowserControlForbidden(
                "cannot upgrade a standard or preview browser session to unrestricted"
            )
        if policy == "private_exact" and confirm_private is not True:
            raise BrowserControlForbidden(
                "private navigation requires confirm_private=true"
            )
        (session.preview_policy or session.unrestricted_policy or self.navigation_policy).validate(url, policy=policy)
        result = self._submit(
            context,
            session_id,
            "navigate",
            {
                "url": url,
                "policy": policy,
                "timeout_ms": timeout_seconds * 1_000,
            },
            timeout_seconds=timeout_seconds,
        )
        self._emit(
            "browser.navigation.completed",
            outcome="success",
            details={
                "session_id": session_id,
                "policy": policy,
                "url_sha256": hashlib.sha256(url.encode("utf-8")).hexdigest(),
            },
        )
        return result

    def snapshot(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        include_text: bool,
        max_nodes: int,
        max_text_bytes: int,
        timeout_seconds: int,
    ) -> Mapping[str, Any]:
        return self._submit(
            context,
            session_id,
            "snapshot",
            {
                "include_text": include_text,
                "max_nodes": max_nodes,
                "max_text_bytes": max_text_bytes,
            },
            timeout_seconds=timeout_seconds,
        )

    def extract_html(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        max_bytes: int,
        wait_ms: int,
        timeout_seconds: int,
        source_only: bool = False,
    ) -> Mapping[str, Any]:
        if type(source_only) is not bool:
            raise BrowserControlInvalidRequest("source_only must be a boolean")
        payload = {"max_bytes": max_bytes, "wait_ms": wait_ms}
        if source_only:
            payload["source_only"] = True
        return self._submit(
            context, session_id, "extract_html", payload,
            timeout_seconds=timeout_seconds,
        )

    def journal(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        clear: bool,
        timeout_seconds: int,
    ) -> Mapping[str, Any]:
        return self._submit(context, session_id, "journal", {"clear": clear}, timeout_seconds=timeout_seconds)

    def set_route_blocks(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        patterns: tuple[str, ...],
        timeout_seconds: int,
    ) -> Mapping[str, Any]:
        return self._submit(
            context, session_id, "route_blocks", {"patterns": list(patterns)},
            timeout_seconds=timeout_seconds,
        )

    def action(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        reference: str,
        interaction: str,
        arguments: Mapping[str, Any],
        timeout_seconds: int,
        observe_after: bool = False,
    ) -> Mapping[str, Any]:
        if _REF_ID.fullmatch(reference) is None:
            raise BrowserControlInvalidRequest("browser semantic ref is invalid")
        if interaction == "press" and arguments.get("key") == "Control+r":
            if self._owned_session(context, session_id).preview_policy is None:
                raise BrowserControlForbidden("browser reload is limited to managed app previews")
        # Finish an ordinary Playwright action timeout before the outer watchdog
        # tears down the session. The caller's hard deadline is never increased.
        action_timeout_ms = timeout_seconds * 1000 - min(1500, timeout_seconds * 250)
        return self._submit(
            context,
            session_id,
            "action",
            {
                "ref": reference,
                "interaction": interaction,
                "arguments": dict(arguments),
                "timeout_ms": action_timeout_ms,
                **({"observe_after": True} if observe_after else {}),
            },
            timeout_seconds=timeout_seconds,
        )

    def upload(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        reference: str,
        artifact_ids: Sequence[str],
        file_names: Sequence[str] | None,
        timeout_seconds: int,
    ) -> Mapping[str, Any]:
        if _REF_ID.fullmatch(reference) is None:
            raise BrowserControlInvalidRequest("browser semantic ref is invalid")
        caller_scopes = set(context.principal.scopes)
        if not ({"artifacts:content", "artifacts:read"} & caller_scopes):
            raise BrowserControlForbidden(
                "browser upload requires artifacts:content or artifacts:read scope"
            )
        is_local_first_party_ui = (
            bool(context.principal.authenticated)
            and not context.principal.remote
            and context.principal.transport == "http"
            and context.principal.principal_id.startswith("first-party-ui:")
            and context.mediated_workload_id is None
        )
        self._owned_session(context, session_id)
        files: list[dict[str, Any]] = []
        total = 0
        for index, artifact_id in enumerate(artifact_ids):
            try:
                manifest = self.artifact_store.verify(artifact_id)
            except (KeyError, ValueError, ProductArtifactError) as exc:
                raise BrowserControlNotFound("upload artifact is unavailable") from exc
            if not is_local_first_party_ui:
                provenance = manifest.provenance if isinstance(manifest.provenance, Mapping) else {}
                owner_claim = (
                    provenance.get("principal_id")
                    or provenance.get("owner_id")
                    or provenance.get("owner_principal_id")
                )
                if (
                    isinstance(owner_claim, str)
                    and owner_claim
                    and owner_claim != context.principal.principal_id
                ):
                    raise BrowserControlForbidden(
                        "upload artifact belongs to another principal"
                    )
                with self._lock:
                    captured_owners = [
                        owner
                        for (owner, aid) in self._captured_images
                        if aid == manifest.artifact_id
                    ]
                if captured_owners and context.principal.principal_id not in captured_owners:
                    raise BrowserControlForbidden(
                        "upload artifact belongs to another principal"
                    )
            total += manifest.size_bytes
            if total > MAX_BROWSER_UPLOAD_BYTES:
                raise BrowserControlInvalidRequest("upload artifacts exceed 32 MiB")
            content = b"".join(self.artifact_store.iter_verified_range(manifest))
            name = (
                file_names[index] if file_names is not None
                else f"artifact-{manifest.sha256[:12]}"
                + (mimetypes.guess_extension(manifest.media_type.split(";")[0]) or ".bin")
            )
            files.append({
                "artifact_id": manifest.artifact_id,
                "name": name,
                "media_type": manifest.media_type,
                "content": content,
            })
        result = dict(self._submit(
            context,
            session_id,
            "upload",
            {"ref": reference, "files": files, "timeout_ms": timeout_seconds * 1_000},
            timeout_seconds=timeout_seconds,
        ))
        uploaded = [
            {"artifact_id": item["artifact_id"], "name": item["name"],
             "media_type": item["media_type"], "size_bytes": len(item["content"])}
            for item in files
        ]
        self._emit(
            "browser.upload.committed",
            outcome="success",
            details={"session_id": session_id, "files": uploaded},
        )
        result["uploaded"] = uploaded
        return result

    def _store_export(
        self, context: ApplicationServiceContext, content: bytes, *,
        media_type: str, metadata: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Save exported browser bytes, recording which principal exported them."""
        owner = _owner(self._owner_id(context))
        try:
            return self.artifact_store.put_bytes(
                content, media_type=media_type, producer="browser.control",
                provenance={"capability_id": "browser.control",
                            "principal_id": context.principal.principal_id},
                metadata={**metadata, "owner": owner},
            ).as_dict()
        except ProductArtifactConflict as conflict:
            if str(conflict) != "content already exists with different immutable metadata":
                raise
        # Equal bytes were saved before. The first manifest stays immutable, so
        # ownership does not move; never echo another exporter's identity.
        value = self.artifact_store.verify(
            "sha256:" + hashlib.sha256(content).hexdigest()
        ).as_dict()
        if (value.get("metadata") or {}).get("owner") != owner:
            value["metadata"] = {key: item for key, item in (value.get("metadata") or {}).items()
                                 if key != "owner"}
            value["provenance"] = {key: item for key, item in (value.get("provenance") or {}).items()
                                   if key != "principal_id"}
        return value

    def download(
        self, context: ApplicationServiceContext, *, session_id: str,
        reference: str, max_bytes: int, timeout_seconds: int,
    ) -> Mapping[str, Any]:
        # Finish an ordinary download timeout before the outer watchdog tears
        # down the session. The caller's hard deadline is never increased.
        download_timeout_ms = timeout_seconds * 1000 - min(1500, timeout_seconds * 250)
        result = self._submit(context, session_id, "download",
                              {"ref": reference, "max_bytes": max_bytes, "timeout_ms": download_timeout_ms},
                              timeout_seconds=timeout_seconds)
        content = result.get("content")
        if not isinstance(content, bytes) or len(content) > max_bytes:
            raise BrowserControlDriverFailure("Downloaded content exceeded its artifact bound")
        if not content:
            raise BrowserControlInvalidRequest("The download was empty; no artifact was saved")
        artifact = self._store_export(
            context, content, media_type="application/octet-stream", metadata={"format": "download"},
        )
        return {"schema_version": 1, "artifact": artifact, "filename": result["filename"],
                "refs_invalidated": True, "content_exposed_as_path": False}

    def capture_export(
        self, context: ApplicationServiceContext, *, session_id: str,
        action: str, timeout_seconds: int,
    ) -> Mapping[str, Any]:
        value = self._submit(context, session_id, "capture", {"action": action}, timeout_seconds=timeout_seconds)
        if action.endswith(".start"):
            return {"schema_version": 1, **dict(value)}
        if not isinstance(value, bytes) or len(value) > MAX_CAPTURE_BYTES:
            raise BrowserControlDriverFailure("Browser capture exceeded its export bound")
        format_name = "har" if action == "har.export" else "trace"
        media_type = "application/json" if format_name == "har" else "application/zip"
        artifact = self._store_export(
            context, value, media_type=media_type,
            metadata={"format": format_name, "redacted": True},
        )
        return {"schema_version": 1, "artifact": artifact, "format": format_name,
                "redacted": True, "content_exposed_as_path": False}

    def codegen_export(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        format: str,
        timeout_seconds: int,
    ) -> Mapping[str, Any]:
        if format not in CODEGEN_FORMATS:
            raise BrowserControlInvalidRequest("codegen format is unsupported")
        recorded = self._submit(context, session_id, "codegen", {}, timeout_seconds=timeout_seconds)
        actions = list(recorded.get("actions") or ())
        if not actions:
            raise BrowserControlInvalidRequest("no browser actions were recorded in this session")
        script = build_script(
            actions,
            format=format,
            session_id=session_id,
            recorded_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        media_type, extension = CODEGEN_FORMATS[format]
        artifact = self._store_export(
            context,
            script.encode("utf-8"),
            media_type=media_type,
            metadata={"format": format, "extension": extension, "actions": len(actions)},
        )
        self._emit(
            "browser.codegen.committed",
            outcome="success",
            details={
                "session_id": session_id,
                "artifact_id": artifact["artifact_id"],
                "format": format,
                "actions": len(actions),
            },
        )
        return {
            "schema_version": BROWSER_CONTROL_SCHEMA_VERSION,
            "artifact": artifact,
            "format": format,
            "actions": len(actions),
            "actions_dropped": int(recorded.get("actions_dropped") or 0),
            "content_exposed_as_path": False,
        }

    def _remember_captured_image(self, context, artifact_id):
        owner = self._owner_id(context)
        now = time.monotonic()
        with self._lock:
            if self._draining:
                raise BrowserControlUnavailable("Browser service is shutting down")
            self._captured_images = collections.OrderedDict(
                (key, expires) for key, expires in self._captured_images.items() if expires > now)
            key = (owner, artifact_id)
            self._captured_images.pop(key, None)
            while len(self._captured_images) >= 256:
                self._captured_images.popitem(last=False)
            # Pixels already disclosed by an authorized observation stay readable
            # for at most ten minutes, even if the browser closes in that time.
            self._captured_images[key] = now + min(600, self.session_ttl_ns / 1_000_000_000)

    def _require_captured_image(self, context, artifact_id):
        unavailable = ("Image is unavailable for this owner; use the output of your own completed media-extract-frame "
                       "job, or recapture the authorized browser or Canvas preview")  # Source215.
        if not isinstance(artifact_id, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", artifact_id) is None:
            raise BrowserControlNotFound(unavailable)
        with self._lock:
            expires = self._captured_images.get((self._owner_id(context), artifact_id), 0)
        if expires <= time.monotonic():
            raise BrowserControlNotFound(unavailable)
        try:
            manifest = self.artifact_store.require(artifact_id)
        except (KeyError, ProductArtifactError, OSError) as error:
            raise BrowserControlNotFound(unavailable) from error
        if (manifest.producer != "browser.control"
                or manifest.media_type not in {"image/png", "image/jpeg", "image/webp"}):
            raise BrowserControlNotFound(unavailable)

    def screenshot(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        full_page: bool,
        timeout_seconds: int,
        register_capture: bool = True,
    ) -> Mapping[str, Any]:
        content = self._submit(
            context,
            session_id,
            "screenshot",
            {
                "full_page": full_page,
                "timeout_ms": timeout_seconds * 1_000,
            },
            timeout_seconds=timeout_seconds,
        )
        if (
            not isinstance(content, bytes)
            or not content.startswith(b"\x89PNG\r\n\x1a\n")
            or not 1 <= len(content) <= MAX_BROWSER_SCREENSHOT_BYTES
        ):
            raise BrowserControlDriverFailure("browser screenshot exceeds its byte bound")
        manifest = self.artifact_store.put_bytes(
            content,
            media_type="image/png",
            producer="browser.control",
            provenance={
                "capability_id": "browser.control",
            },
            metadata={"format": "png"},
        )
        if register_capture:
            self._remember_captured_image(context, manifest.artifact_id)
        self._emit(
            "browser.screenshot.committed",
            outcome="success",
            details={
                "session_id": session_id,
                "artifact_id": manifest.artifact_id,
                "size_bytes": manifest.size_bytes,
                "full_page": full_page,
            },
        )
        return {
            "schema_version": BROWSER_CONTROL_SCHEMA_VERSION,
            "artifact": manifest.as_dict(),
            "content_exposed_as_path": False,
        }

    def video_export(
        self,
        context: ApplicationServiceContext,
        *,
        session_id: str,
        format: str = "mp4",
        timeout_seconds: int = MAX_BROWSER_OPERATION_TIMEOUT_SECONDS,
    ) -> Mapping[str, Any]:
        if format not in BROWSER_VIDEO_FORMATS:
            raise BrowserControlInvalidRequest("format must be mp4 or webm")
        session = self._owned_session(context, session_id)
        if not session.record_video:
            raise BrowserControlInvalidRequest(
                "Open the browser session with record_video=true before exporting video"
            )
        exported = self._submit(
            context,
            session_id,
            "video_export",
            {"format": format, "timeout_ms": timeout_seconds * 1_000},
            timeout_seconds=timeout_seconds,
        )
        content = exported.get("bytes") if isinstance(exported, Mapping) else None
        actual_format = str(exported.get("format") or "webm") if isinstance(exported, Mapping) else "webm"
        media_type = str(exported.get("media_type") or "video/webm") if isinstance(exported, Mapping) else "video/webm"
        if (
            not isinstance(content, bytes)
            or not 1 <= len(content) <= MAX_BROWSER_VIDEO_BYTES
            or actual_format not in BROWSER_VIDEO_FORMATS
            or media_type not in {"video/mp4", "video/webm"}
        ):
            raise BrowserControlDriverFailure("browser video exceeds its byte bound")
        metadata: dict[str, Any] = {
            "format": actual_format,
            "backend_id": str(exported.get("backend_id") or session.backend_id or ""),
            "viewport": dict(exported.get("viewport") or {"width": session.viewport[0], "height": session.viewport[1]}),
        }
        if exported.get("fallback_reason"):
            metadata["fallback_reason"] = str(exported["fallback_reason"])
        manifest = self.artifact_store.put_bytes(
            content,
            media_type=media_type,
            producer="browser.control",
            provenance={"capability_id": "browser.control"},
            metadata=metadata,
        )
        self._emit(
            "browser.video.committed",
            outcome="success",
            details={
                "session_id": session_id,
                "artifact_id": manifest.artifact_id,
                "size_bytes": manifest.size_bytes,
                "format": actual_format,
                "media_type": media_type,
            },
        )
        response: dict[str, Any] = {
            "schema_version": BROWSER_CONTROL_SCHEMA_VERSION,
            "artifact": manifest.as_dict(),
            "format": actual_format,
            "media_type": media_type,
            "size_bytes": manifest.size_bytes,
            "refs_invalidated": True,
            "content_exposed_as_path": False,
        }
        if exported.get("fallback_reason"):
            response["fallback_reason"] = str(exported["fallback_reason"])
        return response

    def stop_all(self) -> Mapping[str, Any]:
        with self._lock:
            self._draining = True
            records = tuple(
                {
                    item.session_id: item
                    for item in (
                        *self._sessions.values(),
                        *self._reservations.values(),
                        *self._orphans.values(),
                    )
                }.values()
            )
            self._orphans.update((session.session_id, session) for session in records)
            self._sessions.clear()
            self._captured_images.clear()
            self._reservations.clear()
        results = []
        for session in records:
            self._signal_stop(
                session,
                reason="browser_distro_shutdown",
            )
        for session in records:
            clean = self._stop_record(
                session,
                reason="browser_distro_shutdown",
            )
            results.append({"session_id": session.session_id, "clean": clean})
        with self._lock:
            remaining_cleanup_count = len(self._orphans)
            remaining_worker_count = sum(
                item.thread is not None and item.thread.is_alive()
                for item in self._orphans.values()
            )
            remaining_resource_count = sum(
                item.resource_receipt is not None
                and item.resource_status not in {"released", "expired", "revoked"}
                for item in self._orphans.values()
            )
        return {
            "stopped_session_count": sum(item["clean"] for item in results),
            "session_results": results,
            "remaining_cleanup_count": remaining_cleanup_count,
            "remaining_worker_count": remaining_worker_count,
            "remaining_resource_count": remaining_resource_count,
            "clean": remaining_cleanup_count == 0,
        }


@dataclass
class BrowserControlShutdownParticipant:
    runtime: BrowserControlRuntime
    participant_id: str = "browser-control"

    def __post_init__(self) -> None:
        if not isinstance(self.runtime, BrowserControlRuntime):
            raise TypeError("runtime must be a BrowserControlRuntime")

    def stop(self) -> Mapping[str, Any]:
        result = self.runtime.stop_all()
        if not result["clean"]:
            raise DistroShutdownIncomplete(
                "one or more browser workers survived bounded shutdown"
            )
        return result


def _map_error(error: BrowserControlError) -> ApplicationServiceError:
    if isinstance(error, BrowserControlInvalidRequest):
        return ApplicationServiceError("browser.invalid_request", str(error), status=400)
    if isinstance(error, BrowserControlForbidden):
        return ApplicationServiceError("browser.forbidden", str(error), status=403)
    if isinstance(error, BrowserControlStaleReference):
        return ApplicationServiceError("browser.stale_reference", str(error), status=404)
    if isinstance(error, BrowserControlNotFound):
        return ApplicationServiceError("browser.not_found", str(error), status=404)
    if isinstance(error, BrowserControlBusy):
        return ApplicationServiceError("browser.capacity_reached", str(error), status=429)
    if isinstance(error, BrowserControlTimeout):
        return ApplicationServiceError("browser.timeout", str(error), status=408)
    if isinstance(error, BrowserControlCancelled):
        return ApplicationServiceError("browser.cancelled", str(error), status=408)
    if isinstance(error, BrowserControlUnavailable):
        return ApplicationServiceError("browser.unavailable", str(error), status=503)
    return ApplicationServiceError(
        "browser.driver_failed", "Browser runtime operation failed", status=502
    )


def _action_arguments(payload: Mapping[str, Any], interaction: str) -> dict[str, Any]:
    arguments: dict[str, Any] = {}
    if interaction == "fill":
        text = payload.get("text")
        arguments["text"] = ("" if text == "" else _bounded_text(
            text, "text", maximum_bytes=MAX_BROWSER_ACTION_TEXT_BYTES
        ))
    elif interaction == "select_option":
        arguments["option"] = _bounded_text(
            payload.get("option"), "option", maximum_bytes=1_024
        )
    elif interaction == "press":
        key = payload.get("key")
        if not isinstance(key, str) or key not in _ALLOWED_PRESS_KEYS:
            raise BrowserControlInvalidRequest(
                "browser key is unsupported; page shortcuts include /, Control+Enter, Control+z, "
                "Control+Shift+z, Control+y and Control+r"
            )
        # Literal punctuation is not a modifier expression. Map these common
        # app/game keys to Playwright's standard US-layout key names.
        arguments["key"] = {"+": "Shift+Equal", "-": "Minus"}.get(key, key)
    return arguments


def validate_browser_interaction(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Check interact input without a browser, authority lookup or side effect.

    The runtime still checks session ownership and reference freshness. Both the
    service and new mediated projection share these exact request semantics.
    """
    if payload.get("action") != "interact":
        raise BrowserControlInvalidRequest("browser action must be interact")
    timeout_seconds = _integer(
        payload.get("timeout_seconds"), "timeout_seconds",
        default=DEFAULT_BROWSER_OPERATION_TIMEOUT_SECONDS, minimum=1,
        maximum=MAX_BROWSER_OPERATION_TIMEOUT_SECONDS,
    )
    session_id = _bounded_text(payload.get("session_id"), "session_id", maximum_bytes=64)
    if payload.get("confirm") is not True:
        raise BrowserControlForbidden("browser interaction requires confirm=true")
    interaction = payload.get("interaction")
    if not isinstance(interaction, str) or interaction not in _ALLOWED_ACTIONS:
        raise BrowserControlInvalidRequest("browser interaction is unsupported")
    argument_field = {"fill": "text", "select_option": "option", "press": "key"}.get(interaction)
    allowed = {"action", "session_id", "ref", "interaction", "confirm", "timeout_seconds", "observe_after"}
    if argument_field is not None:
        allowed.add(argument_field)
    _strict_fields(payload, allowed)
    if 'observe_after' in payload and type(payload['observe_after']) is not bool:
        raise BrowserControlInvalidRequest('observe_after must be boolean')
    return {
        "session_id": session_id,
        "reference": _bounded_text(payload.get("ref"), "ref", maximum_bytes=64),
        "interaction": interaction,
        "arguments": _action_arguments(payload, interaction),
        "timeout_seconds": timeout_seconds,
        **({"observe_after": True} if payload.get('observe_after') else {}),
    }


def build_browser_control_application_service_binding(
    runtime: BrowserControlRuntime,
    *, model_fleet=None, finished_media=None,
) -> ApplicationServiceBinding:
    """Expose the one browser surface through AR's shared auth/audit boundary."""

    if not isinstance(runtime, BrowserControlRuntime):
        raise TypeError("runtime must be a BrowserControlRuntime")
    recipes = BrowserRecipeStore(runtime.artifact_store)
    snapshots = BrowserSnapshotStore(runtime.artifact_store)
    from .browser_vision import BrowserVision
    vision = BrowserVision(runtime, model_fleet, finished_media)  # Source215.

    def handle(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action", "status")
            if not isinstance(action, str):
                raise BrowserControlInvalidRequest("browser action must be text")
            if action == "research":
                from .web_research import BrowserResearch, ResearchCancelled
                try:
                    return BrowserResearch(runtime).run(context, {key: value for key, value in payload.items() if key != "action"})
                except ValueError as exc:
                    raise BrowserControlInvalidRequest(str(exc)) from exc
                except ResearchCancelled as exc:
                    raise BrowserControlCancelled(str(exc)) from exc
            if action.startswith("vision."):
                return vision.handle(context, payload)
            if action in {"plan.compile", "plan.preview"}:
                _strict_fields(payload, {"action", "document", "schema"} | ({"previous"} if action == "plan.preview" else set()))
                try:
                    return compile_plan(payload.get("document"), payload.get("schema"),
                        preview=action == "plan.preview", previous=payload.get("previous"))
                except ValueError as exc:
                    raise BrowserControlInvalidRequest(str(exc)) from exc
            if action in {"snapshot.load", "snapshot.list"}:
                owner = runtime._owner_id(context)
                try:
                    if action == "snapshot.load":
                        _strict_fields(payload, {"action", "artifact_id"})
                        return snapshots.load(owner, payload.get("artifact_id"))
                    _strict_fields(payload, {"action", "after_artifact_id"})
                    return snapshots.list(owner, payload.get("after_artifact_id"))
                except (ValueError, KeyError, ProductArtifactError) as exc:
                    raise BrowserControlInvalidRequest(str(exc)) from exc
            if isinstance(action, str) and action.startswith("recipe."):
                owner = runtime._owner_id(context)
                try:
                    if action == "recipe.derive":
                        _strict_fields(payload, {"action", "har_artifact_id", "title", "origin"})
                        return recipes.derive(owner, har_artifact_id=payload.get("har_artifact_id"),
                                              title=payload.get("title"), origin=payload.get("origin"))
                    if action == "recipe.list":
                        _strict_fields(payload, {"action", "after_artifact_id"})
                        return recipes.list(owner, after_artifact_id=payload.get("after_artifact_id"))
                    if action == "recipe.get":
                        _strict_fields(payload, {"action", "artifact_id"})
                        return recipes.get(owner, payload.get("artifact_id"))
                    if action == "recipe.preview":
                        _strict_fields(payload, {"action", "artifact_id", "operation_id", "inputs"})
                        return recipes.preview(owner, artifact_id=payload.get("artifact_id"),
                            operation_id=payload.get("operation_id"), inputs=payload.get("inputs", {}))
                    raise BrowserControlInvalidRequest("Recipe action is unsupported")
                except (ValueError, KeyError, ProductArtifactError) as exc:
                    raise BrowserControlInvalidRequest(str(exc)) from exc
            if action == "status":
                _strict_fields(payload, {"action"})
                return runtime.availability()
            if action == "session.list":
                _strict_fields(payload, {"action"})
                return runtime.list_sessions(context)
            if action == "devices":
                _strict_fields(payload, {"action"})
                return {"devices": list(BROWSER_DEVICE_PRESETS)}
            if action == "session.open":
                _strict_fields(payload, {"action", "viewport", "device", "preview_origins", "policy", "record_video"})
                viewport = payload.get("viewport", {})
                if not isinstance(viewport, Mapping):
                    raise BrowserControlInvalidRequest("viewport must be an object")
                _strict_fields(viewport, {"width", "height"})
                width = _integer(
                    viewport.get("width"), "viewport.width", default=1_280, minimum=320, maximum=1_920
                )
                height = _integer(
                    viewport.get("height"), "viewport.height", default=800, minimum=240, maximum=1_080
                )
                device = payload.get("device")
                if device is not None and (not isinstance(device, str) or device not in BROWSER_DEVICE_PRESETS):
                    raise BrowserControlInvalidRequest("device must be one reviewed preset")
                origins = payload.get("preview_origins", ())
                if "preview_origins" in payload:
                    try:
                        origins = normalize_preview_origins(origins)
                    except ValueError as exc:
                        raise BrowserControlInvalidRequest(str(exc)) from exc
                session_policy = payload.get("policy")
                if session_policy is not None and session_policy not in {"public", "private_exact", "unrestricted"}:
                    raise BrowserControlInvalidRequest("policy must be public, private_exact, or unrestricted")
                record_video = payload.get("record_video", False)
                if type(record_video) is not bool:
                    raise BrowserControlInvalidRequest("record_video must be boolean")
                return runtime.open_session(
                    context, viewport=(width, height), device=device,
                    preview_origins=origins, policy=session_policy,
                    record_video=record_video,
                )
            if action == "session.close":
                _strict_fields(payload, {"action", "session_id"})
                return runtime.close_session(
                    context,
                    _bounded_text(payload.get("session_id"), "session_id", maximum_bytes=64),
                )

            timeout_seconds = _integer(
                payload.get("timeout_seconds"),
                "timeout_seconds",
                default=DEFAULT_BROWSER_OPERATION_TIMEOUT_SECONDS,
                minimum=1,
                maximum=MAX_BROWSER_OPERATION_TIMEOUT_SECONDS,
            )
            session_id = _bounded_text(
                payload.get("session_id"), "session_id", maximum_bytes=64
            )
            if action == "navigate":
                _strict_fields(
                    payload,
                    {
                        "action",
                        "session_id",
                        "url",
                        "navigation_policy",
                        "policy",
                        "confirm_private",
                        "timeout_seconds",
                    },
                )
                has_nav = "navigation_policy" in payload
                has_alias = "policy" in payload
                if has_nav and has_alias and payload["navigation_policy"] != payload["policy"]:
                    raise BrowserControlInvalidRequest(
                        "navigation_policy and policy conflict"
                    )
                policy = payload.get("navigation_policy", payload.get("policy"))
                if policy is not None and policy not in {"public", "private_exact", "unrestricted"}:
                    raise BrowserControlInvalidRequest(
                        "navigation_policy must be public, private_exact, or unrestricted"
                    )
                confirm_private = payload.get("confirm_private", False)
                if not isinstance(confirm_private, bool):
                    raise BrowserControlInvalidRequest("confirm_private must be boolean")
                return runtime.navigate(
                    context,
                    session_id=session_id,
                    url=_bounded_text(payload.get("url"), "url", maximum_bytes=MAX_BROWSER_URL_BYTES),
                    policy=policy,
                    confirm_private=confirm_private,
                    timeout_seconds=timeout_seconds,
                )
            if action == "extract_html":
                _strict_fields(payload, {"action", "session_id", "max_bytes", "wait_ms", "timeout_seconds"})
                return runtime.extract_html(
                    context,
                    session_id=session_id,
                    max_bytes=_integer(
                        payload.get("max_bytes"), "max_bytes", default=64 * 1024,
                        minimum=1_024, maximum=MAX_BROWSER_EXTRACT_HTML_BYTES,
                    ),
                    wait_ms=_integer(
                        payload.get("wait_ms"), "wait_ms", default=0, minimum=0,
                        maximum=MAX_BROWSER_EXTRACT_WAIT_MS,
                    ),
                    timeout_seconds=timeout_seconds,
                )
            if action == "upload":
                if payload.get("confirm") is not True:
                    raise BrowserControlForbidden("browser upload requires confirm=true")
                _strict_fields(
                    payload,
                    {"action", "session_id", "ref", "artifact_ids", "file_names", "confirm", "timeout_seconds"},
                )
                artifact_ids = payload.get("artifact_ids")
                if (
                    not isinstance(artifact_ids, (list, tuple))
                    or not 1 <= len(artifact_ids) <= MAX_BROWSER_UPLOAD_FILES
                    or len(set(map(str, artifact_ids))) != len(artifact_ids)
                    or any(not isinstance(item, str) or _ARTIFACT_ID.fullmatch(item) is None
                           for item in artifact_ids)
                ):
                    raise BrowserControlInvalidRequest("artifact_ids must list 1-4 distinct artifact IDs")
                file_names = payload.get("file_names")
                if file_names is not None and (
                    not isinstance(file_names, (list, tuple))
                    or len(file_names) != len(artifact_ids)
                    or any(not isinstance(item, str) or _UPLOAD_FILE_NAME.fullmatch(item) is None
                           or item in {".", ".."} for item in file_names)
                ):
                    raise BrowserControlInvalidRequest(
                        "file_names must match artifact_ids and be plain file names"
                    )
                return runtime.upload(
                    context,
                    session_id=session_id,
                    reference=_bounded_text(payload.get("ref"), "ref", maximum_bytes=64),
                    artifact_ids=tuple(artifact_ids),
                    file_names=None if file_names is None else tuple(file_names),
                    timeout_seconds=timeout_seconds,
                )
            if action == "download":
                _strict_fields(payload, {"action", "session_id", "ref", "max_bytes", "confirm", "timeout_seconds"})
                if payload.get("confirm") is not True:
                    raise BrowserControlForbidden("Downloading requires confirm=true")
                return runtime.download(context, session_id=session_id,
                    reference=_bounded_text(payload.get("ref"), "ref", maximum_bytes=64),
                    max_bytes=_integer(payload.get("max_bytes"), "max_bytes", default=MAX_DOWNLOAD_BYTES,
                                       minimum=1, maximum=MAX_DOWNLOAD_BYTES), timeout_seconds=timeout_seconds)
            if action in {"har.start", "har.export", "trace.start", "trace.export"}:
                _strict_fields(payload, {"action", "session_id", "timeout_seconds"})
                return runtime.capture_export(context, session_id=session_id, action=action,
                                              timeout_seconds=timeout_seconds)
            if action == "codegen.export":
                _strict_fields(payload, {"action", "session_id", "format", "timeout_seconds"})
                format_name = payload.get("format", "playwright_python")
                if format_name not in CODEGEN_FORMATS:
                    raise BrowserControlInvalidRequest(
                        "format must be playwright_python, playwright_js, or gherkin"
                    )
                return runtime.codegen_export(
                    context, session_id=session_id, format=format_name,
                    timeout_seconds=timeout_seconds,
                )
            if action in {"journal", "journal.clear"}:
                # Reading never mutates; clearing is its own approval-gated action.
                _strict_fields(payload, {"action", "session_id", "timeout_seconds"})
                return runtime.journal(
                    context, session_id=session_id, clear=action == "journal.clear",
                    timeout_seconds=timeout_seconds,
                )
            if action == "route.set":
                _strict_fields(payload, {"action", "session_id", "block_hosts", "timeout_seconds"})
                hosts = payload.get("block_hosts", [])
                if (
                    not isinstance(hosts, (list, tuple))
                    or len(hosts) > MAX_BROWSER_ROUTE_BLOCKS
                    or any(not isinstance(item, str) or _ROUTE_BLOCK.fullmatch(item.lower()) is None for item in hosts)
                ):
                    raise BrowserControlInvalidRequest(
                        "block_hosts must be up to 32 host names or *.suffix patterns"
                    )
                return runtime.set_route_blocks(
                    context, session_id=session_id,
                    patterns=tuple(dict.fromkeys(item.lower() for item in hosts)),
                    timeout_seconds=timeout_seconds,
                )
            if action == "layout.inspect":
                _strict_fields(payload, {"action", "session_id", "selectors", "max_matches", "timeout_seconds"})
                try:
                    selectors = normalize_selectors(payload.get("selectors"))
                except ValueError as exc:
                    raise BrowserControlInvalidRequest(str(exc)) from exc
                return runtime._submit(context, session_id, "layout", {"selectors": selectors,
                    "max_matches": _integer(payload.get("max_matches"), "max_matches", default=1, minimum=1, maximum=4)},
                    timeout_seconds=timeout_seconds)
            if action in {"snapshot", "snapshot.save"}:
                _strict_fields(
                    payload,
                    {
                        "action",
                        "session_id",
                        "include_text",
                        "max_nodes",
                        "max_text_bytes",
                        "timeout_seconds",
                    } | ({"label"} if action == "snapshot.save" else set()),
                )
                include_text = payload.get("include_text", False)
                if not isinstance(include_text, bool):
                    raise BrowserControlInvalidRequest("include_text must be boolean")
                label = payload.get("label", "")
                if action == "snapshot.save" and (not isinstance(label, str) or len(label) > 96):
                    raise BrowserControlInvalidRequest("Snapshot label must be at most 96 characters")
                result = runtime.snapshot(
                    context,
                    session_id=session_id,
                    include_text=include_text,
                    max_nodes=_integer(
                        payload.get("max_nodes"), "max_nodes", default=200, minimum=1, maximum=MAX_BROWSER_SNAPSHOT_NODES
                    ),
                    max_text_bytes=_integer(
                        payload.get("max_text_bytes"),
                        "max_text_bytes",
                        default=16 * 1024,
                        minimum=1_024,
                        maximum=MAX_BROWSER_SNAPSHOT_TEXT_BYTES,
                    ),
                    timeout_seconds=timeout_seconds,
                )
                if action == "snapshot.save":
                    try:
                        return snapshots.save(runtime._owner_id(context), result, label)
                    except (ValueError, KeyError, ProductArtifactError) as exc:
                        raise BrowserControlInvalidRequest(str(exc)) from exc
                return result
            if action == "interact":
                return runtime.action(context, **validate_browser_interaction(payload))
            if action == "screenshot":
                _strict_fields(
                    payload,
                    {"action", "session_id", "full_page", "timeout_seconds"},
                )
                full_page = payload.get("full_page", False)
                if not isinstance(full_page, bool):
                    raise BrowserControlInvalidRequest("full_page must be boolean")
                return runtime.screenshot(
                    context,
                    session_id=session_id,
                    full_page=full_page,
                    timeout_seconds=timeout_seconds,
                )
            if action == "video.export":
                _strict_fields(
                    payload,
                    {"action", "session_id", "format", "timeout_seconds"},
                )
                fmt = payload.get("format", "mp4")
                if not isinstance(fmt, str) or fmt not in BROWSER_VIDEO_FORMATS:
                    raise BrowserControlInvalidRequest("format must be mp4 or webm")
                return runtime.video_export(
                    context,
                    session_id=session_id,
                    format=fmt,
                    timeout_seconds=timeout_seconds,
                )
            raise BrowserControlInvalidRequest("browser action is unsupported")
        except BrowserControlError as exc:
            raise _map_error(exc) from exc

    def status() -> ApplicationCapabilityStatus:
        availability = runtime.availability()
        if availability["available"]:
            degraded = (
                int(availability["orphaned_worker_count"]) > 0
                or int(availability["orphaned_resource_count"]) > 0
            )
            return ApplicationCapabilityStatus(
                "browser.control",
                "degraded" if degraded else "available",
                "degraded" if degraded else "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "A browser worker or H2 lease did not finish cleanup; new work remains bounded"
                    if degraded
                    else (
                        "Optional headless browser runtime is executable-verified; "
                        "sessions, queues, navigation, semantic refs, and artifacts are bounded"
                    )
                ),
            )
        return ApplicationCapabilityStatus(
            "browser.control",
            "unavailable",
            str(availability["lifecycle_state"]),
            "deferred",
            False,
            reason=(
                "Optional Playwright/Camoufox execution or global H2 browser "
                "resource governance is unavailable"
            ),
        )

    return ApplicationServiceBinding("browser.control", handle, status)


__all__ = [
    "BROWSER_CONTROL_SCHEMA_VERSION",
    "BrowserBackendAvailability",
    "BrowserControlBusy",
    "BrowserControlCancelled",
    "BrowserControlError",
    "BrowserControlForbidden",
    "BrowserControlInvalidRequest",
    "BrowserControlNotFound",
    "BrowserControlRuntime",
    "BrowserControlShutdownParticipant",
    "BrowserControlTimeout",
    "BrowserControlUnavailable",
    "BrowserDriverFactory",
    "BrowserNavigationDecision",
    "BrowserNavigationPolicy",
    "BrowserNavigationRejected",
    "BrowserSessionDriver",
    "DefaultBrowserDriverFactory",
    "MAX_BROWSER_SCREENSHOT_BYTES",
    "MAX_BROWSER_VIDEO_BYTES",
    "MAX_BROWSER_SESSIONS",
    "MAX_BROWSER_SNAPSHOT_NODES",
    "MAX_BROWSER_SNAPSHOT_TEXT_BYTES",
    "build_browser_control_application_service_binding",
]
