"""Authenticated, replay-resistant admission for Agent Rocko's public API.

This module owns client credentials and ingress-only request limits.  It does
not own capability behavior, product operations, workers, resources, or job
state.  A transport authenticates here and then invokes the shared
``ApplicationServiceRegistry``.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import ssl
import stat
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path
from sysconfig import get_path
from types import MappingProxyType
from typing import Any, Iterator
from weakref import WeakValueDictionary

from .application_services import ApplicationPrincipal
from .bounded_json import BoundedJsonError, read_bounded_json


REMOTE_INGRESS_SCHEMA_VERSION = 1
REMOTE_INGRESS_API_VERSION = "v1"
REMOTE_INGRESS_TOKEN_VERSION = "ar1"
REMOTE_INGRESS_TRANSPORT_MODES = (
    "loopback_http",
    "direct_tls",
    "trusted_reverse_proxy",
)
REMOTE_INGRESS_COMPATIBILITY_PATHS = frozenset(
    {"/v1/models", "/v1/chat/completions"}
)
DEFAULT_REMOTE_INGRESS_WINDOW_NS = 60 * 1_000_000_000
DEFAULT_REMOTE_INGRESS_REPLAY_TTL_NS = 24 * 60 * 60 * 1_000_000_000
DEFAULT_REMOTE_INGRESS_CLOCK_SKEW_NS = 5 * 60 * 1_000_000_000
DEFAULT_REMOTE_INGRESS_TIMEOUT_MS = 120_000
MAX_REMOTE_INGRESS_TIMEOUT_MS = 15 * 60 * 1000
MAX_REMOTE_INGRESS_REQUEST_BYTES = 64 * 1024 * 1024
MAX_REMOTE_INGRESS_SCOPES = 64
MAX_REMOTE_INGRESS_CREDENTIALS = 4096
MAX_REMOTE_INGRESS_AUTHORIZATION_BYTES = 1024
MAX_REMOTE_INGRESS_CONFIG_BYTES = 64 * 1024
REMOTE_INGRESS_CONFIG_SCHEMA_VERSION = "1.0.0"

_ID = re.compile(r"\A[a-z][a-z0-9_.-]{0,127}\Z")
_OPAQUE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SCOPE = re.compile(r"\A[a-z][a-z0-9:_.-]{0,127}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_TOKEN = re.compile(
    r"\A" + REMOTE_INGRESS_TOKEN_VERSION + r"\.([a-z][a-z0-9_.-]{0,127})\.([A-Za-z0-9_-]{43})\Z"
)
_SOURCE_CONFIG_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "remote-ingress.json"
)


@dataclass(frozen=True)
class _ActiveRequest:
    identity: tuple[str, str, str]
    cancel_event: threading.Event


class _ProcessCancellationRegistry:
    """Shared cancellation state for authorities using one DB in this process."""

    __slots__ = ("active", "lock", "__weakref__")

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.active: dict[str, dict[str, _ActiveRequest]] = {}


_PROCESS_CANCELLATION_REGISTRIES_LOCK = threading.Lock()
_PROCESS_CANCELLATION_REGISTRIES: WeakValueDictionary[
    str, _ProcessCancellationRegistry
] = WeakValueDictionary()


def _process_cancellation_registry(database_path: Path) -> _ProcessCancellationRegistry:
    key = os.path.normcase(os.path.realpath(os.fspath(database_path)))
    with _PROCESS_CANCELLATION_REGISTRIES_LOCK:
        registry = _PROCESS_CANCELLATION_REGISTRIES.get(key)
        if registry is None:
            registry = _ProcessCancellationRegistry()
            _PROCESS_CANCELLATION_REGISTRIES[key] = registry
        return registry


class RemoteIngressError(RuntimeError):
    """Safe deterministic public-ingress rejection."""

    def __init__(self, code: str, message: str, *, status: int) -> None:
        if not isinstance(code, str) or _ID.fullmatch(code) is None:
            raise ValueError("remote ingress error code is invalid")
        if not isinstance(message, str) or not message or len(message) > 1024:
            raise ValueError("remote ingress error message is invalid")
        if isinstance(status, bool) or not isinstance(status, int) or not 400 <= status <= 599:
            raise ValueError("remote ingress error status is invalid")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class RemoteIngressConfigurationError(ValueError):
    """The packaged ingress security configuration is malformed."""


@dataclass(frozen=True)
class RemoteIngressLimits:
    """Durable per-credential request, byte, and concurrency ceilings."""

    window_ns: int = DEFAULT_REMOTE_INGRESS_WINDOW_NS
    max_requests_per_window: int = 120
    max_request_bytes_per_window: int = 64 * 1024 * 1024
    max_concurrent_requests: int = 8

    def __post_init__(self) -> None:
        _positive(self.window_ns, "window_ns", maximum=24 * 60 * 60 * 1_000_000_000)
        _positive(
            self.max_requests_per_window,
            "max_requests_per_window",
            maximum=1_000_000,
        )
        _positive(
            self.max_request_bytes_per_window,
            "max_request_bytes_per_window",
            maximum=1024 * 1024 * 1024 * 1024,
        )
        _positive(
            self.max_concurrent_requests,
            "max_concurrent_requests",
            maximum=4096,
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "window_ns": self.window_ns,
            "max_requests_per_window": self.max_requests_per_window,
            "max_request_bytes_per_window": self.max_request_bytes_per_window,
            "max_concurrent_requests": self.max_concurrent_requests,
        }


@dataclass(frozen=True)
class RemoteIngressConfiguration:
    schema_version: str
    api_version: str
    credential_defaults: RemoteIngressLimits
    replay_ttl_ns: int
    max_clock_skew_ns: int
    default_timeout_ms: int
    max_timeout_ms: int

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_INGRESS_CONFIG_SCHEMA_VERSION:
            raise ValueError("ingress configuration schema version is unsupported")
        if self.api_version != REMOTE_INGRESS_API_VERSION:
            raise ValueError("ingress API version is unsupported")
        if not isinstance(self.credential_defaults, RemoteIngressLimits):
            raise TypeError("credential_defaults must be RemoteIngressLimits")
        _positive(
            self.replay_ttl_ns,
            "replay_ttl_ns",
            maximum=7 * 24 * 60 * 60 * 1_000_000_000,
        )
        _positive(
            self.max_clock_skew_ns,
            "max_clock_skew_ns",
            maximum=24 * 60 * 60 * 1_000_000_000,
        )
        _positive(
            self.max_timeout_ms,
            "max_timeout_ms",
            maximum=60 * 60 * 1000,
        )
        _positive(
            self.default_timeout_ms,
            "default_timeout_ms",
            maximum=self.max_timeout_ms,
        )

    def authority(
        self,
        database_path: str | Path,
        *,
        audit_sink: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> "RemoteIngressAuthority":
        return RemoteIngressAuthority(
            database_path,
            replay_ttl_ns=self.replay_ttl_ns,
            max_clock_skew_ns=self.max_clock_skew_ns,
            default_timeout_ms=self.default_timeout_ms,
            max_timeout_ms=self.max_timeout_ms,
            audit_sink=audit_sink,
        )


@dataclass(frozen=True)
class RemoteIngressCredential:
    """Secret-free durable credential metadata."""

    schema_version: int
    credential_id: str
    principal_id: str
    scopes: tuple[str, ...]
    limits: RemoteIngressLimits
    issued_at_ns: int
    expires_at_ns: int | None
    revoked_at_ns: int | None

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_INGRESS_SCHEMA_VERSION:
            raise ValueError("credential schema version is unsupported")
        _identifier(self.credential_id, "credential_id")
        _opaque_id(self.principal_id, "principal_id")
        scopes = _scopes(self.scopes)
        object.__setattr__(self, "scopes", scopes)
        if not isinstance(self.limits, RemoteIngressLimits):
            raise TypeError("limits must be RemoteIngressLimits")
        _positive(self.issued_at_ns, "issued_at_ns")
        if self.expires_at_ns is not None:
            _positive(self.expires_at_ns, "expires_at_ns")
            if self.expires_at_ns <= self.issued_at_ns:
                raise ValueError("credential expiry must follow issue time")
        if self.revoked_at_ns is not None:
            _positive(self.revoked_at_ns, "revoked_at_ns")
            if self.revoked_at_ns < self.issued_at_ns:
                raise ValueError("credential revocation cannot precede issue time")

    def active_at(self, now_ns: int) -> bool:
        return self.revoked_at_ns is None and (
            self.expires_at_ns is None or now_ns < self.expires_at_ns
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "credential_id": self.credential_id,
            "principal_id": self.principal_id,
            "scopes": list(self.scopes),
            "limits": self.limits.as_dict(),
            "issued_at_ns": self.issued_at_ns,
            "expires_at_ns": self.expires_at_ns,
            "revoked_at_ns": self.revoked_at_ns,
        }


@dataclass(frozen=True)
class IssuedRemoteIngressCredential:
    """One-time credential issuance result; the token is never persisted."""

    credential: RemoteIngressCredential
    bearer_token: str

    def __post_init__(self) -> None:
        if not isinstance(self.credential, RemoteIngressCredential):
            raise TypeError("credential is invalid")
        match = _TOKEN.fullmatch(self.bearer_token)
        if match is None or match.group(1) != self.credential.credential_id:
            raise ValueError("bearer token does not match credential")

    def as_dict(self) -> dict[str, Any]:
        return {
            "credential": self.credential.as_dict(),
            "bearer_token": self.bearer_token,
        }


@dataclass(frozen=True)
class RemoteIngressAdmission:
    """One admitted request and its shared application-service principal."""

    schema_version: int
    credential_id: str
    request_id: str
    principal: ApplicationPrincipal
    accepted_at_ns: int
    deadline_monotonic_ns: int
    request_bytes: int
    cancel_event: threading.Event = field(compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_INGRESS_SCHEMA_VERSION:
            raise ValueError("admission schema version is unsupported")
        _identifier(self.credential_id, "credential_id")
        _opaque_id(self.request_id, "request_id")
        if not isinstance(self.principal, ApplicationPrincipal):
            raise TypeError("principal must be ApplicationPrincipal")
        if not self.principal.remote or not self.principal.authenticated:
            raise ValueError("admission principal must be authenticated and remote")
        _positive(self.accepted_at_ns, "accepted_at_ns")
        _positive(self.deadline_monotonic_ns, "deadline_monotonic_ns")
        if (
            isinstance(self.request_bytes, bool)
            or not isinstance(self.request_bytes, int)
            or not 0 <= self.request_bytes <= MAX_REMOTE_INGRESS_REQUEST_BYTES
        ):
            raise ValueError("request_bytes is invalid")
        if not isinstance(self.cancel_event, threading.Event):
            raise TypeError("cancel_event must be a threading.Event")


@dataclass(frozen=True)
class RemoteIngressBindPolicy:
    """Explicit transport-protection and non-loopback bind policy."""

    mode: str = "loopback_http"
    trusted_proxy_token_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.mode not in REMOTE_INGRESS_TRANSPORT_MODES:
            raise ValueError("remote ingress transport mode is unsupported")
        if self.mode == "trusted_reverse_proxy":
            if (
                self.trusted_proxy_token_sha256 is None
                or _SHA256.fullmatch(self.trusted_proxy_token_sha256) is None
            ):
                raise ValueError("trusted reverse proxy mode requires a token hash")
        elif self.trusted_proxy_token_sha256 is not None:
            raise ValueError("proxy token hash is valid only for trusted reverse proxy mode")

    @classmethod
    def trusted_reverse_proxy(cls, proxy_token: str) -> "RemoteIngressBindPolicy":
        if not isinstance(proxy_token, str) or len(proxy_token.encode("utf-8")) < 32:
            raise ValueError("trusted reverse proxy token must contain at least 32 bytes")
        return cls(
            "trusted_reverse_proxy",
            hashlib.sha256(proxy_token.encode("utf-8")).hexdigest(),
        )

    def validate_server(self, host: str, tls_context: ssl.SSLContext | None) -> None:
        loopback = _is_loopback(host)
        if self.mode == "direct_tls":
            if not isinstance(tls_context, ssl.SSLContext):
                raise ValueError("direct TLS ingress requires an SSLContext")
            return
        if tls_context is not None:
            raise ValueError("TLS context is valid only for direct TLS ingress")
        if not loopback:
            raise ValueError("non-loopback ingress requires direct TLS")

    def request_is_secure(
        self,
        *,
        peer_host: str,
        headers: Mapping[str, str],
    ) -> bool:
        if self.mode == "direct_tls":
            return True
        if not _is_loopback(peer_host):
            return False
        if self.mode == "loopback_http":
            return True
        if headers.get("X-Forwarded-Proto", "").strip().lower() != "https":
            return False
        authorization = headers.get("X-Agent-Rocko-Proxy-Authorization", "")
        prefix = "Bearer "
        if not authorization.startswith(prefix):
            return False
        supplied = hashlib.sha256(
            authorization[len(prefix) :].encode("utf-8")
        ).hexdigest()
        return hmac.compare_digest(
            supplied,
            self.trusted_proxy_token_sha256 or "0" * 64,
        )


class RemoteIngressAuthority:
    """Durable scoped credentials, replay fencing, and ingress quotas."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        replay_ttl_ns: int = DEFAULT_REMOTE_INGRESS_REPLAY_TTL_NS,
        max_clock_skew_ns: int = DEFAULT_REMOTE_INGRESS_CLOCK_SKEW_NS,
        default_timeout_ms: int = DEFAULT_REMOTE_INGRESS_TIMEOUT_MS,
        max_timeout_ms: int = MAX_REMOTE_INGRESS_TIMEOUT_MS,
        audit_sink: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        _positive(
            replay_ttl_ns,
            "replay_ttl_ns",
            maximum=7 * 24 * 60 * 60 * 1_000_000_000,
        )
        _positive(
            max_clock_skew_ns,
            "max_clock_skew_ns",
            maximum=24 * 60 * 60 * 1_000_000_000,
        )
        _positive(default_timeout_ms, "default_timeout_ms", maximum=max_timeout_ms)
        _positive(max_timeout_ms, "max_timeout_ms", maximum=60 * 60 * 1000)
        if default_timeout_ms > max_timeout_ms:
            raise ValueError("default timeout exceeds maximum timeout")
        if audit_sink is not None and not callable(audit_sink):
            raise TypeError("audit_sink must be callable")
        self.replay_ttl_ns = replay_ttl_ns
        self.max_clock_skew_ns = max_clock_skew_ns
        self.default_timeout_ms = default_timeout_ms
        self.max_timeout_ms = max_timeout_ms
        self._audit_sink = audit_sink
        self._process_cancellations = _process_cancellation_registry(
            self.database_path
        )
        self._lock = self._process_cancellations.lock
        self._active_cancellations = self._process_cancellations.active
        self._owned_cancellations: dict[
            tuple[str, str], threading.Event
        ] = {}
        self._prepare_database()

    def issue_credential(
        self,
        credential_id: str,
        principal_id: str,
        scopes: Sequence[str],
        *,
        limits: RemoteIngressLimits | None = None,
        expires_at_ns: int | None = None,
        now_ns: int | None = None,
    ) -> IssuedRemoteIngressCredential:
        credential_id = _identifier(credential_id, "credential_id")
        principal_id = _opaque_id(principal_id, "principal_id")
        normalized_scopes = _scopes(scopes)
        selected_limits = limits or RemoteIngressLimits()
        if not isinstance(selected_limits, RemoteIngressLimits):
            raise TypeError("limits must be RemoteIngressLimits")
        issued_at_ns = _now(now_ns)
        if expires_at_ns is not None:
            _positive(expires_at_ns, "expires_at_ns")
            if expires_at_ns <= issued_at_ns:
                raise ValueError("credential expiry must follow issue time")
        secret = secrets.token_urlsafe(32)
        token = f"{REMOTE_INGRESS_TOKEN_VERSION}.{credential_id}.{secret}"
        token_sha256 = hashlib.sha256(token.encode("ascii")).hexdigest()
        with self._lock, self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                count = connection.execute(
                    "SELECT COUNT(*) FROM credential"
                ).fetchone()[0]
                if count >= MAX_REMOTE_INGRESS_CREDENTIALS:
                    connection.rollback()
                    raise RemoteIngressError(
                        "ingress.credential_limit",
                        "Credential store is full",
                        status=409,
                    )
                connection.execute(
                    """
                    INSERT INTO credential(
                        credential_id, principal_id, scopes_json, token_sha256,
                        issued_at_ns, expires_at_ns, revoked_at_ns, window_ns,
                        max_requests, max_request_bytes, max_concurrent
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)
                    """,
                    (
                        credential_id,
                        principal_id,
                        _scopes_json(normalized_scopes),
                        token_sha256,
                        issued_at_ns,
                        expires_at_ns,
                        selected_limits.window_ns,
                        selected_limits.max_requests_per_window,
                        selected_limits.max_request_bytes_per_window,
                        selected_limits.max_concurrent_requests,
                    ),
                )
                connection.commit()
            except sqlite3.IntegrityError as exc:
                connection.rollback()
                raise RemoteIngressError(
                    "ingress.credential_conflict",
                    "Credential identity already exists",
                    status=409,
                ) from exc
        credential = RemoteIngressCredential(
            REMOTE_INGRESS_SCHEMA_VERSION,
            credential_id,
            principal_id,
            normalized_scopes,
            selected_limits,
            issued_at_ns,
            expires_at_ns,
            None,
        )
        self._audit(
            "ingress.credential.issued",
            credential_id=credential_id,
            principal_id=principal_id,
            outcome="issued",
        )
        return IssuedRemoteIngressCredential(credential, token)

    def revoke_credential(
        self,
        credential_id: str,
        *,
        now_ns: int | None = None,
    ) -> RemoteIngressCredential:
        credential_id = _identifier(credential_id, "credential_id")
        revoked_at_ns = _now(now_ns)
        with self._lock, self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT * FROM credential WHERE credential_id = ?",
                    (credential_id,),
                ).fetchone()
                if row is None:
                    raise KeyError("remote ingress credential was not found")
                if row["revoked_at_ns"] is None:
                    issued_at_ns = int(row["issued_at_ns"])
                    if revoked_at_ns < issued_at_ns:
                        if now_ns is not None:
                            raise ValueError(
                                "credential revocation cannot precede issue time"
                            )
                        revoked_at_ns = issued_at_ns
                    connection.execute(
                        "UPDATE credential SET revoked_at_ns = ? WHERE credential_id = ?",
                        (revoked_at_ns, credential_id),
                    )
                credential_row = connection.execute(
                    "SELECT * FROM credential WHERE credential_id = ?",
                    (credential_id,),
                ).fetchone()
                if credential_row is None:
                    raise RuntimeError("remote ingress credential disappeared")
                credential = self._credential_from_row(credential_row)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            self._cancel_active_locked(credential_id)
        self._audit(
            "ingress.credential.revoked",
            credential_id=credential_id,
            principal_id=credential.principal_id,
            outcome="revoked",
        )
        return credential

    def list_credentials(self) -> tuple[RemoteIngressCredential, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM credential ORDER BY credential_id"
            ).fetchall()
        return tuple(self._credential_from_row(row) for row in rows)

    def authorize(
        self,
        *,
        authorization: str,
        request_id: str,
        request_timestamp_ns: int,
        method: str,
        path: str,
        body_sha256: str,
        request_bytes: int,
        timeout_ms: int | None = None,
        now_ns: int | None = None,
        monotonic_ns: int | None = None,
    ) -> RemoteIngressAdmission:
        request_id = _opaque_id(request_id, "request_id")
        _positive(request_timestamp_ns, "request_timestamp_ns")
        method = str(method or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise RemoteIngressError(
                "ingress.method_invalid", "Request method is invalid", status=405
            )
        if (
            not isinstance(path, str)
            or len(path) > 4096
            or not (
                path.startswith("/api/v1/")
                or path in REMOTE_INGRESS_COMPATIBILITY_PATHS
            )
        ):
            raise RemoteIngressError(
                "ingress.version_invalid", "API version or path is invalid", status=404
            )
        if not isinstance(body_sha256, str) or _SHA256.fullmatch(body_sha256) is None:
            raise ValueError("body_sha256 must be lowercase SHA-256")
        if (
            isinstance(request_bytes, bool)
            or not isinstance(request_bytes, int)
            or not 0 <= request_bytes <= MAX_REMOTE_INGRESS_REQUEST_BYTES
        ):
            raise RemoteIngressError(
                "ingress.request_too_large", "Request exceeds the ingress limit", status=413
            )
        selected_timeout = self.default_timeout_ms if timeout_ms is None else timeout_ms
        if (
            isinstance(selected_timeout, bool)
            or not isinstance(selected_timeout, int)
            or not 1 <= selected_timeout <= self.max_timeout_ms
        ):
            raise RemoteIngressError(
                "ingress.timeout_invalid", "Request timeout is outside policy", status=400
            )
        observed_ns = _now(now_ns)
        credential_id, token_sha256 = self._parse_authorization(authorization)
        with self._lock, self._connection() as connection:
            # An unknown or wrong token is refused from a plain read, so it never takes the store's write lock.
            row, digest_ok = self._credential_lookup(connection, credential_id, token_sha256)
            if row is None or not digest_ok:
                self._reject_authentication(credential_id, request_id, "invalid")
            connection.execute("BEGIN IMMEDIATE")
            # Read again under the write lock: the credential may have been revoked or replaced since.
            row, digest_ok = self._credential_lookup(connection, credential_id, token_sha256)
            if row is None or not digest_ok:
                connection.rollback()
                self._reject_authentication(credential_id, request_id, "invalid")
            try:
                credential = self._credential_from_row(row)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                connection.rollback()
                raise RemoteIngressError(
                    "ingress.authority_unavailable",
                    "Ingress credential authority is unavailable",
                    status=503,
                ) from exc
            if not credential.active_at(observed_ns):
                self._cancel_active_locked(credential_id)
                connection.rollback()
                reason = "revoked" if credential.revoked_at_ns is not None else "expired"
                self._reject_authentication(credential_id, request_id, reason)
            if abs(observed_ns - request_timestamp_ns) > self.max_clock_skew_ns:
                connection.rollback()
                self._audit(
                    "ingress.request.rejected",
                    credential_id=credential.credential_id,
                    principal_id=credential.principal_id,
                    request_id=request_id,
                    outcome="stale",
                    error_code="ingress.timestamp_stale",
                )
                raise RemoteIngressError(
                    "ingress.timestamp_stale",
                    "Request timestamp is stale",
                    status=408,
                )
            active = self._active_cancellations.get(credential_id, {})
            # The replay row can expire and be pruned while the request is still running.
            identity = (method, path, body_sha256)
            current = active.get(request_id)
            if current is not None:
                connection.rollback()
                self._reject_request(
                    credential,
                    request_id,
                    "ingress.replay" if current.identity == identity else "ingress.request_id_conflict",
                    "Request identity is already active",
                    status=409,
                )
            if len(active) >= credential.limits.max_concurrent_requests:
                connection.rollback()
                self._reject_request(
                    credential,
                    request_id,
                    "ingress.concurrent_limit",
                    "Concurrent request limit reached",
                    status=429,
                )
            connection.execute(
                "DELETE FROM request_replay WHERE credential_id = ? AND expires_at_ns <= ?",
                (credential_id, observed_ns),
            )
            replay = connection.execute(
                """
                SELECT method, path, body_sha256 FROM request_replay
                WHERE credential_id = ? AND request_id = ?
                """,
                (credential_id, request_id),
            ).fetchone()
            if replay is not None:
                connection.rollback()
                same = (
                    replay["method"] == method
                    and replay["path"] == path
                    and replay["body_sha256"] == body_sha256
                )
                self._reject_request(
                    credential,
                    request_id,
                    "ingress.replay" if same else "ingress.request_id_conflict",
                    "Request identity has already been used",
                    status=409,
                )
            usage = connection.execute(
                "SELECT * FROM usage_window WHERE credential_id = ?",
                (credential_id,),
            ).fetchone()
            if usage is None or observed_ns >= int(usage["window_started_ns"]) + credential.limits.window_ns:
                window_started_ns = observed_ns
                requests_used = 0
                bytes_used = 0
            else:
                window_started_ns = int(usage["window_started_ns"])
                requests_used = int(usage["requests_used"])
                bytes_used = int(usage["bytes_used"])
            if requests_used + 1 > credential.limits.max_requests_per_window:
                connection.rollback()
                self._reject_request(
                    credential,
                    request_id,
                    "ingress.rate_limit",
                    "Request rate limit reached",
                    status=429,
                )
            if bytes_used + request_bytes > credential.limits.max_request_bytes_per_window:
                connection.rollback()
                self._reject_request(
                    credential,
                    request_id,
                    "ingress.byte_quota",
                    "Request byte quota reached",
                    status=429,
                )
            connection.execute(
                """
                INSERT INTO request_replay(
                    credential_id, request_id, method, path, body_sha256,
                    accepted_at_ns, expires_at_ns
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    credential_id,
                    request_id,
                    method,
                    path,
                    body_sha256,
                    observed_ns,
                    observed_ns + self.replay_ttl_ns,
                ),
            )
            connection.execute(
                """
                INSERT INTO usage_window(
                    credential_id, window_started_ns, requests_used, bytes_used
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(credential_id) DO UPDATE SET
                    window_started_ns = excluded.window_started_ns,
                    requests_used = excluded.requests_used,
                    bytes_used = excluded.bytes_used
                """,
                (
                    credential_id,
                    window_started_ns,
                    requests_used + 1,
                    bytes_used + request_bytes,
                ),
            )
            accepted_monotonic_ns = (
                time.monotonic_ns() if monotonic_ns is None else monotonic_ns
            )
            deadline = accepted_monotonic_ns + selected_timeout * 1_000_000
            if credential.expires_at_ns is not None:
                deadline = min(
                    deadline,
                    accepted_monotonic_ns
                    + max(credential.expires_at_ns - observed_ns, 1),
                )
            cancel_event = threading.Event()
            admission = RemoteIngressAdmission(
                REMOTE_INGRESS_SCHEMA_VERSION,
                credential_id,
                request_id,
                ApplicationPrincipal(
                    credential.principal_id,
                    "http",
                    credential.scopes,
                    True,
                    True,
                ),
                observed_ns,
                deadline,
                request_bytes,
                cancel_event,
            )
            connection.commit()
            self._active_cancellations.setdefault(credential_id, {})[
                request_id
            ] = _ActiveRequest(identity, cancel_event)
            self._owned_cancellations[(credential_id, request_id)] = (
                cancel_event
            )
        self._audit(
            "ingress.request.admitted",
            credential_id=credential_id,
            principal_id=credential.principal_id,
            request_id=request_id,
            outcome="admitted",
            details={"method": method, "path": path, "request_bytes": request_bytes},
        )
        return admission

    def release(
        self,
        admission: RemoteIngressAdmission,
        *,
        outcome: str,
        status: int,
        duration_ms: float | None = None,
        error_code: str | None = None,
        failure_passed_on: bool = False,
    ) -> None:
        if not isinstance(admission, RemoteIngressAdmission):
            raise TypeError("admission must be RemoteIngressAdmission")
        if outcome not in {"completed", "rejected", "failed", "disconnected"}:
            raise ValueError("ingress request outcome is invalid")
        if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
            raise ValueError("ingress response status is invalid")
        if duration_ms is not None and (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, (int, float))
            or duration_ms < 0
        ):
            raise ValueError("duration_ms is invalid")
        with self._lock:
            cancellations = self._active_cancellations.get(
                admission.credential_id
            )
            owned = self._owned_cancellations.get(
                (admission.credential_id, admission.request_id)
            )
            current = cancellations.get(admission.request_id) if cancellations else None
            if current is None or current.cancel_event is not admission.cancel_event or owned is not admission.cancel_event:
                raise RuntimeError("remote ingress admission is not active")
            cancellations.pop(admission.request_id)
            self._owned_cancellations.pop(
                (admission.credential_id, admission.request_id)
            )
            if not cancellations:
                self._active_cancellations.pop(admission.credential_id, None)
        details: dict[str, Any] = {"status": status, "request_bytes": admission.request_bytes}
        if failure_passed_on:
            details["failure_passed_on"] = True
        self._audit(
            "ingress.request.completed",
            credential_id=admission.credential_id,
            principal_id=admission.principal.principal_id,
            request_id=admission.request_id,
            outcome=outcome,
            error_code=error_code,
            details=details,
            duration_ms=duration_ms,
        )

    def _cancel_active_locked(self, credential_id: str) -> None:
        """Signal active in-process work while ``self._lock`` is held."""

        for request in self._active_cancellations.get(
            credential_id, {}
        ).values():
            request.cancel_event.set()

    def cancel_active_requests(self) -> int:
        """Signal work admitted by this authority instance without revoking clients."""

        with self._lock:
            active = tuple(self._owned_cancellations.values())
            for cancel_event in active:
                cancel_event.set()
            return len(active)

    @contextmanager
    def admitted(self, **request: Any) -> Iterator[RemoteIngressAdmission]:
        admission = self.authorize(**request)
        started = time.monotonic_ns()
        status = 500
        outcome = "failed"
        try:
            yield admission
            status = 200
            outcome = "completed"
        finally:
            self.release(
                admission,
                outcome=outcome,
                status=status,
                duration_ms=(time.monotonic_ns() - started) / 1_000_000,
            )

    @staticmethod
    def _credential_lookup(
        connection: sqlite3.Connection, credential_id: str, token_sha256: str
    ) -> tuple[sqlite3.Row | None, bool]:
        """The stored credential and whether its token matches; the comparison runs for an unknown ID as well."""
        row = connection.execute(
            "SELECT * FROM credential WHERE credential_id = ?",
            (credential_id,),
        ).fetchone()
        stored_hash = "0" * 64 if row is None else str(row["token_sha256"])
        digest_ok = hmac.compare_digest(stored_hash, token_sha256)
        return row, digest_ok

    def _parse_authorization(self, authorization: str) -> tuple[str, str]:
        if (
            not isinstance(authorization, str)
            or len(authorization.encode("utf-8")) > MAX_REMOTE_INGRESS_AUTHORIZATION_BYTES
            or not authorization.startswith("Bearer ")
        ):
            self._reject_authentication(None, None, "missing")
        token = authorization[7:]
        match = _TOKEN.fullmatch(token)
        if match is None:
            self._reject_authentication(None, None, "malformed")
        return match.group(1), hashlib.sha256(token.encode("ascii")).hexdigest()

    def _reject_authentication(
        self,
        credential_id: str | None,
        request_id: str | None,
        reason: str,
    ) -> None:
        self._audit(
            "ingress.request.rejected",
            credential_id=credential_id,
            request_id=request_id,
            outcome="authentication_rejected",
            error_code=f"ingress.authentication_{reason}",
        )
        raise RemoteIngressError(
            "ingress.authentication_required",
            "A valid remote client credential is required",
            status=401,
        )

    def _reject_request(
        self,
        credential: RemoteIngressCredential,
        request_id: str,
        code: str,
        message: str,
        *,
        status: int,
    ) -> None:
        self._audit(
            "ingress.request.rejected",
            credential_id=credential.credential_id,
            principal_id=credential.principal_id,
            request_id=request_id,
            outcome="rejected",
            error_code=code,
        )
        raise RemoteIngressError(code, message, status=status)

    def _prepare_database(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        _require_real_directory(self.database_path.parent)
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise RemoteIngressError(
                    "ingress.database_invalid",
                    "Ingress database must be a real file",
                    status=500,
                )
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS ingress_meta(
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS credential(
                    credential_id TEXT PRIMARY KEY,
                    principal_id TEXT NOT NULL,
                    scopes_json TEXT NOT NULL,
                    token_sha256 TEXT NOT NULL,
                    issued_at_ns INTEGER NOT NULL,
                    expires_at_ns INTEGER,
                    revoked_at_ns INTEGER,
                    window_ns INTEGER NOT NULL,
                    max_requests INTEGER NOT NULL,
                    max_request_bytes INTEGER NOT NULL,
                    max_concurrent INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS request_replay(
                    credential_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    method TEXT NOT NULL,
                    path TEXT NOT NULL,
                    body_sha256 TEXT NOT NULL,
                    accepted_at_ns INTEGER NOT NULL,
                    expires_at_ns INTEGER NOT NULL,
                    PRIMARY KEY(credential_id, request_id),
                    FOREIGN KEY(credential_id) REFERENCES credential(credential_id)
                );
                CREATE TABLE IF NOT EXISTS usage_window(
                    credential_id TEXT PRIMARY KEY,
                    window_started_ns INTEGER NOT NULL,
                    requests_used INTEGER NOT NULL,
                    bytes_used INTEGER NOT NULL,
                    FOREIGN KEY(credential_id) REFERENCES credential(credential_id)
                );
                CREATE INDEX IF NOT EXISTS request_replay_expiry
                    ON request_replay(credential_id, expires_at_ns);
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO ingress_meta(key, value) VALUES('schema_version', ?)",
                (str(REMOTE_INGRESS_SCHEMA_VERSION),),
            )
            row = connection.execute(
                "SELECT value FROM ingress_meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None or row["value"] != str(REMOTE_INGRESS_SCHEMA_VERSION):
                raise RemoteIngressError(
                    "ingress.database_version",
                    "Ingress database schema version is unsupported",
                    status=500,
                )
        if os.name == "posix":
            os.chmod(self.database_path, 0o600)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            timeout=5.0,
            isolation_level=None,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _credential_from_row(row: sqlite3.Row) -> RemoteIngressCredential:
        scopes = json.loads(row["scopes_json"])
        return RemoteIngressCredential(
            REMOTE_INGRESS_SCHEMA_VERSION,
            row["credential_id"],
            row["principal_id"],
            tuple(scopes),
            RemoteIngressLimits(
                window_ns=int(row["window_ns"]),
                max_requests_per_window=int(row["max_requests"]),
                max_request_bytes_per_window=int(row["max_request_bytes"]),
                max_concurrent_requests=int(row["max_concurrent"]),
            ),
            int(row["issued_at_ns"]),
            None if row["expires_at_ns"] is None else int(row["expires_at_ns"]),
            None if row["revoked_at_ns"] is None else int(row["revoked_at_ns"]),
        )

    def _audit(
        self,
        event_type: str,
        *,
        credential_id: str | None = None,
        principal_id: str | None = None,
        request_id: str | None = None,
        outcome: str,
        error_code: str | None = None,
        details: Mapping[str, Any] | None = None,
        duration_ms: float | None = None,
    ) -> None:
        if self._audit_sink is None:
            return
        event = {
            "schema_version": REMOTE_INGRESS_SCHEMA_VERSION,
            "event_type": event_type,
            "credential_id": credential_id,
            "principal_id": principal_id,
            "request_id": request_id,
            "outcome": outcome,
            "error_code": error_code,
            "details": dict(details or {}),
            "duration_ms": duration_ms,
        }
        try:
            self._audit_sink(MappingProxyType(event))
        except Exception:
            return


def _default_remote_ingress_config_path() -> Path:
    relative = Path("agent_rocko_config") / "product" / "remote-ingress.json"
    candidates = (
        _SOURCE_CONFIG_PATH,
        Path(__file__).resolve().parent.parent / relative,
        Path(get_path("data")) / relative,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    try:
        distribution_files = files("agent-rocko") or ()
    except PackageNotFoundError:
        distribution_files = ()
    suffix = "agent_rocko_config/product/remote-ingress.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file():
                return candidate
    return _SOURCE_CONFIG_PATH


DEFAULT_REMOTE_INGRESS_CONFIG_PATH = _default_remote_ingress_config_path()


def load_remote_ingress_configuration(
    path: str | Path | None = None,
) -> RemoteIngressConfiguration:
    selected = Path(path) if path is not None else DEFAULT_REMOTE_INGRESS_CONFIG_PATH
    try:
        value = read_bounded_json(selected, max_bytes=MAX_REMOTE_INGRESS_CONFIG_BYTES)
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version",
            "api_version",
            "credential_defaults",
            "request_policy",
        }:
            raise ValueError("remote ingress configuration fields differ")
        limits = value["credential_defaults"]
        policy = value["request_policy"]
        if not isinstance(limits, Mapping) or set(limits) != {
            "window_ns",
            "max_requests_per_window",
            "max_request_bytes_per_window",
            "max_concurrent_requests",
        }:
            raise ValueError("remote ingress credential defaults fields differ")
        if not isinstance(policy, Mapping) or set(policy) != {
            "replay_ttl_ns",
            "max_clock_skew_ns",
            "default_timeout_ms",
            "max_timeout_ms",
        }:
            raise ValueError("remote ingress request policy fields differ")
        return RemoteIngressConfiguration(
            schema_version=value["schema_version"],
            api_version=value["api_version"],
            credential_defaults=RemoteIngressLimits(**dict(limits)),
            replay_ttl_ns=policy["replay_ttl_ns"],
            max_clock_skew_ns=policy["max_clock_skew_ns"],
            default_timeout_ms=policy["default_timeout_ms"],
            max_timeout_ms=policy["max_timeout_ms"],
        )
    except (
        BoundedJsonError,
        OSError,
        UnicodeError,
        TypeError,
        ValueError,
    ) as exc:
        raise RemoteIngressConfigurationError(
            "remote ingress configuration is invalid"
        ) from exc


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a lowercase bounded identifier")
    return value


def _opaque_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _OPAQUE_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _scopes(values: Sequence[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise TypeError("scopes must be an array")
    result = tuple(sorted(set(values)))
    if not result or len(result) != len(values) or len(result) > MAX_REMOTE_INGRESS_SCOPES:
        raise ValueError("scopes must be non-empty, unique, sorted, and bounded")
    if any(not isinstance(value, str) or _SCOPE.fullmatch(value) is None for value in result):
        raise ValueError("scope is invalid")
    return result


def _scopes_json(scopes: tuple[str, ...]) -> str:
    return json.dumps(list(scopes), ensure_ascii=True, separators=(",", ":"))


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds its bound")
    return value


def _now(value: int | None) -> int:
    return max(time.time_ns(), 1) if value is None else _positive(value, "now_ns")


def _require_real_directory(path: Path) -> None:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise RemoteIngressError(
            "ingress.database_parent_invalid",
            "Ingress database parent must be a real directory",
            status=500,
        )


def _is_loopback(host: str) -> bool:
    if not isinstance(host, str) or not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


__all__ = [
    "DEFAULT_REMOTE_INGRESS_CLOCK_SKEW_NS",
    "DEFAULT_REMOTE_INGRESS_CONFIG_PATH",
    "DEFAULT_REMOTE_INGRESS_REPLAY_TTL_NS",
    "DEFAULT_REMOTE_INGRESS_TIMEOUT_MS",
    "DEFAULT_REMOTE_INGRESS_WINDOW_NS",
    "MAX_REMOTE_INGRESS_AUTHORIZATION_BYTES",
    "MAX_REMOTE_INGRESS_CONFIG_BYTES",
    "MAX_REMOTE_INGRESS_CREDENTIALS",
    "MAX_REMOTE_INGRESS_REQUEST_BYTES",
    "MAX_REMOTE_INGRESS_SCOPES",
    "MAX_REMOTE_INGRESS_TIMEOUT_MS",
    "REMOTE_INGRESS_API_VERSION",
    "REMOTE_INGRESS_COMPATIBILITY_PATHS",
    "REMOTE_INGRESS_CONFIG_SCHEMA_VERSION",
    "REMOTE_INGRESS_SCHEMA_VERSION",
    "REMOTE_INGRESS_TOKEN_VERSION",
    "REMOTE_INGRESS_TRANSPORT_MODES",
    "IssuedRemoteIngressCredential",
    "RemoteIngressAdmission",
    "RemoteIngressAuthority",
    "RemoteIngressBindPolicy",
    "RemoteIngressConfiguration",
    "RemoteIngressConfigurationError",
    "RemoteIngressCredential",
    "RemoteIngressError",
    "RemoteIngressLimits",
    "load_remote_ingress_configuration",
]
