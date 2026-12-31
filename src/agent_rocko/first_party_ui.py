"""Bounded same-origin browser sessions over the shared application services."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from re import fullmatch
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import urlsplit

from .application_service_http import (
    ApplicationServiceHttpRequest,
    ApplicationServiceHttpResponse,
    application_service_http_json_response,
    application_service_http_payload,
)
from .application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceRegistry,
    ApplicationServiceStreamEvent,
    HOST_OWNED_STREAMS,
    quiet_answer,
)
from .bounded_json import BoundedJsonError, loads_bounded_json
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict
from .log_failure import code_kind, failure_fields, failure_of, passed_on_fields


FIRST_PARTY_UI_SCHEMA_VERSION = 1
FIRST_PARTY_UI_SESSION_PATH = "/api/ui/session"
HOST_PLATFORM_ENV = "AR_HOST_PLATFORM"
FIRST_PARTY_UI_CANCEL_PATH = "/api/ui/session/cancel"
MAX_FIRST_PARTY_UI_CANCEL_BYTES = 512
MAX_FIRST_PARTY_UI_SHUTDOWN_BYTES = 512
FIRST_PARTY_UI_SERVICE_PREFIX = "/api/ui/v1/"
FIRST_PARTY_UI_CANONICAL_PREFIX = "/api/v1/"
FIRST_PARTY_UI_MEDIA_UPLOAD_PATH = "/api/v1/vme/media-upload"
FIRST_PARTY_UI_COOKIE_NAME = "agent_rocko_ui_session"
FIRST_PARTY_UI_CSRF_HEADER = "x-agent-rocko-csrf"
FIRST_PARTY_UI_MARKER_HEADER = "x-agent-rocko-ui-request"
FIRST_PARTY_UI_REQUEST_ID_HEADER = "x-agent-rocko-request-id"
FIRST_PARTY_UI_TIMEOUT_HEADER = "x-agent-rocko-timeout-ms"
# Source340a: set to "1" by the page's own timers (product state, runtime updates, chat activity, tool counts), never
# on a request a person's click makes. A marked successful GET's rows are "page-poll rows" (Settings: own log, sampled
# or off). It is a hint for the log only: it changes no admission, limit or answer.
FIRST_PARTY_UI_POLL_HEADER = "x-agent-rocko-poll"
_PAGE_POLLS: OrderedDict[str, threading.Event] = OrderedDict()  # Marked requests in flight, by request ID (bounded).
_PAGE_POLLS_LOCK = threading.Lock()
MAX_PAGE_POLLS = 1024
SLOW_REQUEST_CHECK_INTERVAL_NS = 1_000_000_000


def runtime_host_platform(environ: Mapping[str, str] | None = None) -> str:
    """The portable launcher identifies native Linux; the Windows guardian runs the server in WSL."""
    value = (os.environ if environ is None else environ).get(HOST_PLATFORM_ENV, "")
    return "linux" if value.strip().lower() == "linux" else "windows"


def page_poll_request(request_id: Any) -> bool:
    """Source340a: whether a request now in flight was marked by the page as a poll (its service rows ask this)."""
    with _PAGE_POLLS_LOCK:
        return isinstance(request_id, str) and request_id in _PAGE_POLLS


def _poll_header(headers: Mapping[str, str]) -> bool:
    return headers.get(FIRST_PARTY_UI_POLL_HEADER) == "1"


# Source340a (R14): the server decides which marked GETs are page polls, not the header. AR's start (cli.py) sets the
# rule: (path, query) -> bool. Without a rule, or when the rule fails, no request is a page poll.
_PAGE_POLL_RULE: "Callable[[str, str], bool] | None" = None


def set_page_poll_rule(rule) -> None:
    global _PAGE_POLL_RULE
    if rule is not None and not callable(rule):
        raise TypeError("page poll rule must be callable")
    _PAGE_POLL_RULE = rule


def _page_poll(marked: bool, method: str, path: str, query: str) -> bool:
    rule = _PAGE_POLL_RULE
    if marked is not True or method != "GET" or rule is None:
        return False
    try:
        return rule(path, query or "") is True
    except Exception:
        return False
FIRST_PARTY_UI_INITIAL_SCOPES = (
    "apps:manage",
    "apps:read",
    "artifacts:manage",
    "artifacts:read",
    "browser:control",
    "canvases:manage",
    "canvases:read",
    "capabilities:read",
    "comfy:invoke",
    "comfy:manage",
    "components:manage",
    "components:read",
    "connectors:invoke",
    "connectors:manage",
    "contracts:read",
    "history:read",
    "implementation:read",
    "logs:read",
    "media:finish",
    "media:hosted",
    "media:hosted:manage-all",
    "media:process",
    "models:invoke",
    "models:manage",
    "observability:read",
    "omni:invoke",
    "omni:manage",
    "operations:control",
    "operations:read",
    "orchestrators:chat",
    "orchestrators:manage",
    "orchestrators:read",
    "product-state:read",
    "resources:read",
    "self-build:manage",
    "server:manage",
    "settings:manage",
    "settings:read",
    "storage:manage",
    "system:read",
    "system:shutdown",
    "tts:invoke",
    "tts:manage",
    "vme:projects",
    "vme:render",
    "vme:timeline",
    "workspaces:manage",
    "workspaces:read",
)
MAX_FIRST_PARTY_UI_REQUEST_BYTES = 64 * 1024 * 1024
MAX_FIRST_PARTY_UI_SECURITY_HEADER_BYTES = 64 * 1024
_TOKEN = re.compile(r"\A[A-Za-z0-9_-]{43}\Z")
_REQUEST_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,255}\Z")
_SAFE_METHODS = frozenset({"GET"})
_NATIVE_MEDIA_DESTINATIONS = frozenset({"audio", "image", "video"})
_SECURITY_HEADERS = (
    "accept",
    "authorization",
    "content-length",
    "content-type",
    "cookie",
    "host",
    "if-none-match",
    "origin",
    "range",
    "sec-fetch-dest",
    "sec-fetch-mode",
    "sec-fetch-site",
    "transfer-encoding",
    FIRST_PARTY_UI_CSRF_HEADER,
    FIRST_PARTY_UI_MARKER_HEADER,
    FIRST_PARTY_UI_REQUEST_ID_HEADER,
    FIRST_PARTY_UI_TIMEOUT_HEADER,
    FIRST_PARTY_UI_POLL_HEADER,  # Source340a: one value at most, like the others.
)


class FirstPartyUiAuditSink(Protocol):
    def __call__(self, event: Mapping[str, Any]) -> None: ...


class FirstPartyUiError(RuntimeError):
    """Safe browser-session or first-party transport rejection."""

    def __init__(self, code: str, message: str, *, status: int) -> None:
        if not isinstance(code, str) or re.fullmatch(
            r"[a-z][a-z0-9_.-]{0,127}", code
        ) is None:
            raise ValueError("first-party UI error code is invalid")
        if not isinstance(message, str) or not message or len(message) > 1024:
            raise ValueError("first-party UI error message is invalid")
        if (
            isinstance(status, bool)
            or not isinstance(status, int)
            or not 400 <= status <= 599
        ):
            raise ValueError("first-party UI error status is invalid")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class FirstPartyUiLimits:
    """Explicit per-session and authority resource ceilings."""

    idle_timeout_ns: int = 30 * 60 * 1_000_000_000
    max_lifetime_ns: int = 8 * 60 * 60 * 1_000_000_000
    request_window_ns: int = 60 * 1_000_000_000
    replay_ttl_ns: int = 10 * 60 * 1_000_000_000
    default_timeout_ms: int = 30_000
    native_media_timeout_ms: int = 15 * 60 * 1000
    max_timeout_ms: int = 15 * 60 * 1000
    component_download_timeout_ms: int = 30 * 60 * 1000
    model_load_timeout_ms: int = 30 * 60 * 1000
    # Above the longest turn's own budget, so that budget ends a turn and not this request.
    chat_turn_timeout_ms: int = 35 * 60 * 1000
    max_sessions: int = 32
    max_concurrent_requests: int = 16
    max_bootstrap_requests_per_window: int = 240
    max_session_resumes_per_window: int = 60
    max_requests_per_window: int = 240
    max_request_bytes_per_window: int = 64 * 1024 * 1024
    max_upload_requests_per_window: int = 2400
    max_upload_bytes_per_window: int = 12 * 1024 * 1024 * 1024
    max_replay_records: int = 8192

    def __post_init__(self) -> None:
        positive = (
            "idle_timeout_ns",
            "max_lifetime_ns",
            "request_window_ns",
            "replay_ttl_ns",
            "default_timeout_ms",
            "native_media_timeout_ms",
            "max_timeout_ms",
            "component_download_timeout_ms",
            "model_load_timeout_ms",
            "chat_turn_timeout_ms",
            "max_sessions",
            "max_concurrent_requests",
            "max_bootstrap_requests_per_window",
            "max_session_resumes_per_window",
            "max_requests_per_window",
            "max_request_bytes_per_window",
            "max_upload_requests_per_window",
            "max_upload_bytes_per_window",
            "max_replay_records",
        )
        for name in positive:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.idle_timeout_ns > self.max_lifetime_ns:
            raise ValueError("idle timeout cannot exceed maximum lifetime")
        if self.default_timeout_ms > self.max_timeout_ms:
            raise ValueError("default timeout cannot exceed maximum timeout")
        if self.native_media_timeout_ms > self.max_timeout_ms:
            raise ValueError("native media timeout cannot exceed maximum timeout")
        if (
            self.max_sessions > 1024
            or self.max_concurrent_requests > 128
            or self.max_bootstrap_requests_per_window > 16_384
            or self.max_session_resumes_per_window > 4096
        ):
            raise ValueError("first-party UI concurrency limits are too large")
        if self.max_replay_records > 16_384:
            raise ValueError("first-party UI replay bound is too large")


@dataclass(frozen=True)
class IssuedFirstPartyUiSession:
    session_id: str
    cookie_token: str
    csrf_token: str
    expires_at_ns: int
    idle_timeout_seconds: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": FIRST_PARTY_UI_SCHEMA_VERSION,
            "session_id": self.session_id,
            "csrf_token": self.csrf_token,
            "expires_at_ms": self.expires_at_ns // 1_000_000,
            "idle_timeout_seconds": self.idle_timeout_seconds,
            "api_prefix": FIRST_PARTY_UI_SERVICE_PREFIX.removesuffix("/"),
        }


@dataclass(frozen=True)
class FirstPartyUiAdmission:
    session_id: str
    request_id: str
    principal: ApplicationPrincipal
    deadline_monotonic_ns: int
    request_bytes: int
    cancel_event: threading.Event
    chat_turn: bool = False
    # Source338a (B6): the request's method and path, so its end row says them too (a failed read's row keeps its
    # path in the main log when its start row went to the read log).
    method: str = ""
    path: str = ""
    page_poll: bool = False  # Source340a: a GET the page's own timer made.

    def __post_init__(self) -> None:
        if not isinstance(self.principal, ApplicationPrincipal):
            raise TypeError("principal must be an ApplicationPrincipal")
        if not isinstance(self.cancel_event, threading.Event):
            raise TypeError("cancel_event must be a threading.Event")


@dataclass
class FirstPartyUiNativeAdmission:
    """Authorized native response with explicit transport completion accounting."""

    capability_id: str
    context: ApplicationServiceContext
    payload: Mapping[str, Any]
    response_status: int | None = None
    response_outcome: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not self.capability_id:
            raise ValueError("native capability_id is invalid")
        if not isinstance(self.context, ApplicationServiceContext):
            raise TypeError("native context is invalid")
        if not isinstance(self.payload, Mapping):
            raise TypeError("native payload is invalid")
        self.payload = MappingProxyType(dict(self.payload))

    def report_response(self, status: int, outcome: str) -> None:
        if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
            raise ValueError("native response status is invalid")
        if outcome not in {"completed", "rejected", "failed", "disconnected"}:
            raise ValueError("native response outcome is invalid")
        if self.response_status is not None and (
            self.response_status != status or self.response_outcome != outcome
        ):
            raise RuntimeError("native response was already reported differently")
        self.response_status = status
        self.response_outcome = outcome


@dataclass
class _SessionRecord:
    session_id: str
    token_sha256: str
    created_monotonic_ns: int
    last_seen_monotonic_ns: int
    created_wall_ns: int
    active_requests: int
    window_started_ns: int
    requests_used: int
    request_bytes_used: int
    upload_requests_used: int
    upload_bytes_used: int
    replay: OrderedDict[str, tuple[str, str, str, str, int]]
    active_cancellations: dict[
        str, tuple[str, str, str, str, threading.Event, bool]
    ]
    resume_window_started_ns: int
    resumes_used: int
    control_window_started_ns: int = 0
    controls_used: int = 0
    # Streams of host-owned turns. They run as long as the turn and the broker bounds them, so they leave the page's request slots free.
    chat_turns: int = 0


def load_first_party_ui_owner(state_root: str | Path) -> str:
    store = DurableJobDocumentStore(
        Path(state_root) / "identity" / "first-party-ui.sqlite3"
    )
    try:
        snapshot = store.load("ui-owner", include_deleted=True)
    except KeyError:
        try:
            snapshot = store.create(
                "ui-owner",
                {"principal_id": "first-party-ui:owner-" + secrets.token_hex(16)},
                document_schema="first-party-ui.owner",
                document_schema_version=1,
                command_id="ui-owner-create-" + secrets.token_hex(16),
            )
        except JobDocumentConflict:
            snapshot = store.load("ui-owner", include_deleted=True)
    if (
        snapshot.document_schema != "first-party-ui.owner"
        or type(snapshot.document_schema_version) is not int
        or snapshot.document_schema_version != 1
        or type(snapshot.revision) is not int
        or snapshot.revision != 1
        or snapshot.deleted is not False
        or not isinstance(snapshot.document, Mapping)
        or set(snapshot.document) != {"principal_id"}
    ):
        raise ValueError("invalid persisted first-party UI owner")
    principal_id = snapshot.document["principal_id"]
    if not isinstance(principal_id, str) or fullmatch(
        r"first-party-ui:owner-[0-9a-f]{32}", principal_id
    ) is None:
        raise ValueError("invalid persisted first-party UI owner principal_id")
    return principal_id


# Source190: set once any page gets or resumes a session; the startup read of the CLI programs waits for it.
FIRST_PAGE_SESSION = threading.Event()


class FirstPartyUiSessionAuthority:
    """In-memory, restart-revoked browser sessions with bounded admission."""

    def __init__(
        self,
        scopes: Sequence[str],
        *,
        limits: FirstPartyUiLimits | None = None,
        audit_sink: FirstPartyUiAuditSink | None = None,
        owner_principal_id: str | None = None,
    ) -> None:
        if owner_principal_id is not None and (
            not isinstance(owner_principal_id, str)
            or fullmatch(r"first-party-ui:owner-[0-9a-f]{32}", owner_principal_id) is None
        ):
            raise ValueError("invalid first-party UI owner_principal_id")
        self._owner_principal_id = owner_principal_id
        original_scopes = tuple(scopes)
        normalized_scopes = tuple(sorted(set(original_scopes)))
        if len(normalized_scopes) != len(original_scopes):
            raise ValueError("first-party UI scopes must be unique")
        ApplicationPrincipal(
            "first-party-ui-scope-check",
            "http",
            normalized_scopes,
            True,
            False,
        )
        self.scopes = normalized_scopes
        self.limits = limits or FirstPartyUiLimits()
        if not isinstance(self.limits, FirstPartyUiLimits):
            raise TypeError("limits must be FirstPartyUiLimits")
        if audit_sink is not None and not callable(audit_sink):
            raise TypeError("audit_sink must be callable or null")
        self._audit_sink = audit_sink
        self._csrf_secret = secrets.token_bytes(32)
        self._sessions: dict[str, _SessionRecord] = {}
        self._bootstrap_window_started_ns = 0
        self._bootstrap_requests_used = 0
        self._lock = threading.RLock()
        # Source163: requests in flight (path, live-clock start, thread), and when the last slow-thread row was written.
        self._inflight: OrderedDict[str, tuple[str, int, int, threading.Event]] = OrderedDict()
        self._slow_dump_at_ns = 0
        # W19.5 (Shard 5 L4): admissions scan the in-flight table at most once a second (a plain read and write: two
        # threads racing past it only scan twice).
        self._slow_check_at_ns: int | None = None

    @property
    def active_session_count(self) -> int:
        now = time.monotonic_ns()
        with self._lock:
            self._remove_expired(now)
            return len(self._sessions)

    def issue_or_resume(
        self,
        cookie_token: str | None,
        *,
        now_monotonic_ns: int | None = None,
        now_wall_ns: int | None = None,
    ) -> IssuedFirstPartyUiSession:
        observed = time.monotonic_ns() if now_monotonic_ns is None else now_monotonic_ns
        wall = time.time_ns() if now_wall_ns is None else now_wall_ns
        if observed < 1 or wall < 1:
            raise ValueError("session clocks must be positive")
        token_sha256 = _token_sha256(cookie_token)
        resumed = False
        with self._lock:
            self._remove_expired(observed)
            if (
                observed
                >= self._bootstrap_window_started_ns + self.limits.request_window_ns
            ):
                self._bootstrap_window_started_ns = observed
                self._bootstrap_requests_used = 0
            if (
                self._bootstrap_requests_used + 1
                > self.limits.max_bootstrap_requests_per_window
            ):
                self._reject(
                    "ui.bootstrap_rate_limit",
                    "UI session bootstrap rate limit reached",
                    429,
                )
            self._bootstrap_requests_used += 1
            record = None if token_sha256 is None else self._sessions.get(token_sha256)
            if record is not None and not self._expired(record, observed):
                if (
                    observed
                    >= record.resume_window_started_ns
                    + self.limits.request_window_ns
                ):
                    record.resume_window_started_ns = observed
                    record.resumes_used = 0
                if (
                    record.resumes_used + 1
                    > self.limits.max_session_resumes_per_window
                ):
                    self._reject(
                        "ui.session_resume_rate_limit",
                        "UI session resume rate limit reached",
                        429,
                    )
                record.resumes_used += 1
                record.last_seen_monotonic_ns = observed
                selected_token = cookie_token or ""
                resumed = True
            else:
                if len(self._sessions) >= self.limits.max_sessions:
                    raise FirstPartyUiError(
                        "ui.session_capacity",
                        "First-party UI session capacity is reached",
                        status=429,
                    )
                selected_token, token_sha256 = self._new_token()
                record = _SessionRecord(
                    session_id=f"ui-{secrets.token_hex(16)}",
                    token_sha256=token_sha256,
                    created_monotonic_ns=observed,
                    last_seen_monotonic_ns=observed,
                    created_wall_ns=wall,
                    active_requests=0,
                    window_started_ns=observed,
                    requests_used=0,
                    request_bytes_used=0,
                    upload_requests_used=0,
                    upload_bytes_used=0,
                    replay=OrderedDict(),
                    active_cancellations={},
                    resume_window_started_ns=observed,
                    resumes_used=0,
                )
                self._sessions[token_sha256] = record
            remaining = max(
                1,
                self.limits.max_lifetime_ns
                - (observed - record.created_monotonic_ns),
            )
            issued = IssuedFirstPartyUiSession(
                record.session_id,
                selected_token,
                self._csrf_token(record.token_sha256),
                wall + remaining,
                self.limits.idle_timeout_ns // 1_000_000_000,
            )
        self._audit(
            "ui.session.resumed" if resumed else "ui.session.issued",
            session_id=issued.session_id,
            outcome="resumed" if resumed else "issued",
        )
        FIRST_PAGE_SESSION.set()
        return issued

    def authorize(
        self,
        *,
        cookie_token: str,
        csrf_token: str | None,
        request_id: str,
        method: str,
        path: str,
        body_sha256: str,
        request_bytes: int,
        query: str = "",
        timeout_ms: int | None = None,
        component_download: bool = False,
        model_load: bool = False,
        chat_turn: bool = False,
        require_csrf: bool = True,
        now_monotonic_ns: int | None = None,
        page_poll: bool = False,
    ) -> FirstPartyUiAdmission:
        observed = time.monotonic_ns() if now_monotonic_ns is None else now_monotonic_ns
        method = str(method or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise FirstPartyUiError(
                "ui.method_invalid", "Request method is invalid", status=405
            )
        if not isinstance(path, str) or not path.startswith(
            FIRST_PARTY_UI_CANONICAL_PREFIX
        ) or len(path.encode("utf-8")) > 4096:
            raise FirstPartyUiError(
                "ui.route_not_found", "Application-service route was not found", status=404
            )
        if not isinstance(request_id, str) or _REQUEST_ID.fullmatch(request_id) is None:
            raise FirstPartyUiError(
                "ui.request_id_invalid", "Request identity is invalid", status=400
            )
        if not isinstance(body_sha256, str) or re.fullmatch(
            r"[0-9a-f]{64}", body_sha256
        ) is None:
            raise ValueError("body_sha256 must be lowercase SHA-256")
        if not isinstance(query, str) or len(query.encode("utf-8")) > 64 * 1024:
            raise FirstPartyUiError(
                "ui.query_invalid", "Request query is invalid", status=400
            )
        query_sha256 = hashlib.sha256(query.encode("utf-8")).hexdigest()
        if (
            isinstance(request_bytes, bool)
            or not isinstance(request_bytes, int)
            or not 0 <= request_bytes <= MAX_FIRST_PARTY_UI_REQUEST_BYTES
        ):
            raise FirstPartyUiError(
                "ui.request_too_large", "Request exceeds the UI limit", status=413
            )
        if not isinstance(component_download, bool):
            raise TypeError("component_download must be boolean")
        if not isinstance(model_load, bool):
            raise TypeError("model_load must be boolean")
        if not isinstance(chat_turn, bool):
            raise TypeError("chat_turn must be boolean")
        maximum_timeout = self.limits.max_timeout_ms
        if component_download and method == "POST" and path == "/api/v1/components/actions":
            maximum_timeout = self.limits.component_download_timeout_ms
        if model_load and method == "POST" and path == "/api/v1/models/fleet":
            maximum_timeout = self.limits.model_load_timeout_ms
        if chat_turn:
            maximum_timeout = self.limits.chat_turn_timeout_ms
        selected_timeout = (
            min(self.limits.default_timeout_ms, maximum_timeout) if timeout_ms is None else timeout_ms
        )
        if (
            isinstance(selected_timeout, bool)
            or not isinstance(selected_timeout, int)
            or not 1 <= selected_timeout <= maximum_timeout
        ):
            raise FirstPartyUiError(
                "ui.timeout_invalid", "Request timeout is outside policy", status=400
            )
        token_sha256 = _token_sha256(cookie_token)
        if token_sha256 is None:
            self._reject("ui.session_required", "A UI session is required", 401)
        with self._lock:
            self._remove_expired(observed)
            record = self._sessions.get(token_sha256)
            if record is None or self._expired(record, observed):
                if record is not None:
                    self._sessions.pop(token_sha256, None)
                self._reject("ui.session_expired", "The UI session has expired", 401)
            expected_csrf = self._csrf_token(record.token_sha256)
            if not isinstance(require_csrf, bool):
                raise TypeError("require_csrf must be boolean")
            if require_csrf and (
                not isinstance(csrf_token, str)
                or not hmac.compare_digest(expected_csrf, csrf_token)
            ):
                self._reject("ui.csrf_required", "CSRF validation failed", 403)
            shutdown_control = method == "POST" and path == "/api/v1/system/shutdown"
            # Give Stop one extra slot when ordinary requests fill the session.
            concurrent_limit = self.limits.max_concurrent_requests + int(shutdown_control)
            if not chat_turn and record.active_requests - record.chat_turns >= concurrent_limit:
                self._reject(
                    "ui.concurrent_limit", "Concurrent UI request limit reached", 429
                )
            if observed >= record.window_started_ns + self.limits.request_window_ns:
                record.window_started_ns = observed
                record.requests_used = 0
                record.request_bytes_used = 0
                record.upload_requests_used = 0
                record.upload_bytes_used = 0
            upload = method == "POST" and path == FIRST_PARTY_UI_MEDIA_UPLOAD_PATH
            if shutdown_control:
                # Navigation must not consume Stop's bounded control allowance.
                if request_bytes > MAX_FIRST_PARTY_UI_SHUTDOWN_BYTES:
                    self._reject("ui.request_too_large", "Shutdown request exceeds the UI limit", 413)
                if observed >= record.control_window_started_ns + 60_000_000_000:
                    record.control_window_started_ns = observed
                    record.controls_used = 0
                if record.controls_used >= 60:
                    self._reject("ui.control_rate_limit", "UI control request limit reached", 429)
            elif upload:
                if record.upload_requests_used + 1 > self.limits.max_upload_requests_per_window:
                    self._reject("ui.upload_rate_limit", "Media upload request limit reached", 429)
                if record.upload_bytes_used + request_bytes > self.limits.max_upload_bytes_per_window:
                    self._reject("ui.upload_byte_quota", "Media upload byte quota reached", 429)
            else:
                if record.requests_used + 1 > self.limits.max_requests_per_window:
                    self._reject("ui.rate_limit", "UI request rate limit reached", 429)
                if record.request_bytes_used + request_bytes > self.limits.max_request_bytes_per_window:
                    self._reject("ui.byte_quota", "UI request byte quota reached", 429)
            self._expire_replays(record, observed)
            replay = record.replay.get(request_id)
            if replay is not None:
                same = replay[:4] == (method, path, query_sha256, body_sha256)
                self._reject(
                    "ui.replay" if same else "ui.request_id_conflict",
                    "Request identity has already been used",
                    409,
                )
            active = record.active_cancellations.get(request_id)
            if active is not None:
                same = active[:4] == (method, path, query_sha256, body_sha256)
                self._reject(
                    "ui.replay" if same else "ui.request_id_conflict",
                    "Request identity is already active",
                    409,
                )
            if upload and len(record.replay) >= self.limits.max_replay_records - min(
                512, self.limits.max_replay_records // 4
            ):
                self._reject(
                    "ui.upload_replay_capacity",
                    "Media upload replay capacity is reached",
                    429,
                )
            if len(record.replay) >= self.limits.max_replay_records:
                self._reject(
                    "ui.replay_capacity",
                    "UI replay protection capacity is reached",
                    429,
                )
            record.replay[request_id] = (
                method,
                path,
                query_sha256,
                body_sha256,
                observed + self.limits.replay_ttl_ns,
            )
            cancel_event = threading.Event()
            record.active_requests += 1
            record.chat_turns += bool(chat_turn)
            record.active_cancellations[request_id] = (
                method,
                path,
                query_sha256,
                body_sha256,
                cancel_event,
                chat_turn,
            )
            if shutdown_control:
                record.controls_used += 1
            elif upload:
                record.upload_requests_used += 1
                record.upload_bytes_used += request_bytes
            else:
                record.requests_used += 1
                record.request_bytes_used += request_bytes
            record.last_seen_monotonic_ns = observed
            admission = FirstPartyUiAdmission(
                record.session_id,
                request_id,
                ApplicationPrincipal(
                    self._owner_principal_id
                    if self._owner_principal_id is not None
                    else f"first-party-ui:{record.session_id}",
                    "http",
                    self.scopes,
                    True,
                    False,
                ),
                min(
                    observed + selected_timeout * 1_000_000,
                    record.created_monotonic_ns + self.limits.max_lifetime_ns,
                ),
                request_bytes,
                cancel_event,
                bool(chat_turn),
                str(method or "").upper()[:16],
                str(path or "")[:256],
                _page_poll(page_poll, method, str(path or ""), str(query or "")),
            )
        if admission.page_poll:
            with _PAGE_POLLS_LOCK:
                _PAGE_POLLS[request_id] = cancel_event
                while len(_PAGE_POLLS) > MAX_PAGE_POLLS:
                    _PAGE_POLLS.popitem(last=False)
        self._audit(
            "ui.request.admitted",
            session_id=admission.session_id,
            request_id=request_id,
            outcome="admitted",
            details={"method": method, "path": path, "request_bytes": request_bytes,
                     **({"poll": True} if admission.page_poll else {})},
        )
        run_slow_check: int | None = None
        if now_monotonic_ns is None:
            with self._lock:
                if not (chat_turn or component_download or model_load):
                    self._inflight[request_id] = (str(path)[:256], observed, threading.get_ident(), cancel_event)
                    while len(self._inflight) > 4096:
                        self._inflight.popitem(last=False)
                # W19.5 review P2-12: claim the slow-request scan atomically under _lock with a fresh monotonic
                # timestamp so concurrent admissions never double-scan or roll the timestamp backward.
                check_now = time.monotonic_ns()
                if (
                    self._slow_check_at_ns is None
                    or check_now - self._slow_check_at_ns >= SLOW_REQUEST_CHECK_INTERVAL_NS
                ):
                    self._slow_check_at_ns = check_now
                    run_slow_check = check_now
        if run_slow_check is not None:
            self.check_slow_requests(run_slow_check)
        return admission

    def check_slow_requests(self, now_monotonic_ns: int) -> bool:
        """Source163: when a request has run past a minute, log every thread's code places once (five-minute gap).

        Thread names and "file:line in function" only, never values. True when a row was written.
        """
        with self._lock:
            slow = sorted(((now_monotonic_ns - started) // 1_000_000_000, path, ident)
                          for path, started, ident, _ in self._inflight.values()
                          if now_monotonic_ns - started >= 60_000_000_000)
            if not slow or (self._slow_dump_at_ns and now_monotonic_ns - self._slow_dump_at_ns < 300_000_000_000):
                return False
            self._slow_dump_at_ns = now_monotonic_ns
        names = {thread.ident: thread.name for thread in threading.enumerate()}
        threads = []
        # Source190 (batch mirror run): past 48 threads the slow request's own thread could be cut off. It goes first.
        frames = sys._current_frames()
        first = [ident for _, _, ident in slow[-8:] if ident in frames]
        for ident in list(dict.fromkeys(first + list(frames)))[:48]:
            frame = frames[ident]
            places = []
            while frame is not None and len(places) < 6:
                code = frame.f_code
                if not places or "agent_rocko" in code.co_filename:
                    places.append(f"{Path(code.co_filename).name}:{frame.f_lineno} in {code.co_name}")
                frame = frame.f_back
            threads.append({"thread": str(names.get(ident, ident))[:64], "places": places})
        self._audit("ui.request.slow_threads", outcome="observed", details={
            "slow_requests": [{"path": path, "age_s": age, "thread": str(names.get(ident, ident))[:64]}
                              for age, path, ident in slow[-8:]],
            "threads": threads})
        return True

    def release(
        self,
        admission: FirstPartyUiAdmission,
        *,
        outcome: str,
        status: int,
        duration_ms: float | None = None,
        now_monotonic_ns: int | None = None,
        error_code: str | None = None,
        passed_on: Mapping[str, Any] | None = None,
        ended_code: str | None = None,
    ) -> None:
        """Release once. Duplicate or superseded admissions cannot release a live request.

        Slice 5 (d): `error_code`, the request's own fixed code when it did not complete, goes on its
        ui.request.completed row. ui1: `passed_on`, when the request's failure was already written by the registry or
        by audit_rejection in this request's own path, marks that row passed on (counted once, on the other row), or
        declares it when it is the counted one. V5: `ended_code`, a host-owned quiet end's code, on a completed row."""
        if not isinstance(admission, FirstPartyUiAdmission):
            raise TypeError("admission must be FirstPartyUiAdmission")
        if outcome not in {"completed", "rejected", "failed", "disconnected"}:
            raise ValueError("UI request outcome is invalid")
        if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
            raise ValueError("UI response status is invalid")
        observed = time.monotonic_ns() if now_monotonic_ns is None else now_monotonic_ns
        if isinstance(observed, bool) or not isinstance(observed, int) or observed < 1:
            raise ValueError("release clock must be a positive integer")
        with self._lock:
            for record in self._sessions.values():
                if record.session_id != admission.session_id:
                    continue
                active = record.active_cancellations.get(admission.request_id)
                if active is None or active[4] is not admission.cancel_event or active[5] is not admission.chat_turn:
                    return
                record.active_requests -= 1
                record.chat_turns -= admission.chat_turn
                del record.active_cancellations[admission.request_id]
                record.last_seen_monotonic_ns = observed
                break
            # A revoked session may already be gone. Request IDs can also be
            # in use in a different session, so only retire our own markers.
            inflight = self._inflight.get(admission.request_id)
            if inflight is not None and inflight[3] is admission.cancel_event:
                del self._inflight[admission.request_id]
        self._audit(
            "ui.request.completed",
            session_id=admission.session_id,
            request_id=admission.request_id,
            outcome=outcome,
            error_code=error_code if isinstance(error_code, str) and error_code and outcome != "completed" else None,
            details={"status": status, "request_bytes": admission.request_bytes,
                     **({"method": admission.method, "path": admission.path} if admission.method else {}),
                     **({"poll": True} if admission.page_poll else {}),
                     **(dict(passed_on) if isinstance(passed_on, Mapping) and isinstance(error_code, str)
                        and error_code and outcome != "completed" else {}),
                     **({"ended_code": ended_code} if isinstance(ended_code, str) and ended_code
                        and outcome == "completed" else {})},
            duration_ms=duration_ms,
        )
        if admission.page_poll:
            with _PAGE_POLLS_LOCK:
                if _PAGE_POLLS.get(admission.request_id) is admission.cancel_event:
                    del _PAGE_POLLS[admission.request_id]

    def cancel_request(
        self, *, cookie_token: str, csrf_token: str | None, request_id: str,
        control_request_id: str, now_monotonic_ns: int | None = None,
    ) -> Mapping[str, str]:
        """Signal one current request; acknowledgment is not cleanup confirmation."""
        observed = time.monotonic_ns() if now_monotonic_ns is None else now_monotonic_ns
        if type(observed) is not int or observed < 1:
            raise ValueError("control clock must be a positive integer")
        for identity in (request_id, control_request_id):
            if not isinstance(identity, str) or _REQUEST_ID.fullmatch(identity) is None:
                raise FirstPartyUiError("ui.request_id_invalid", "Request identity is invalid", status=400)
        digest = _token_sha256(cookie_token)
        if digest is None:
            self._reject("ui.session_required", "A UI session is required", 401)
        with self._lock:
            self._remove_expired(observed)
            record = self._sessions.get(digest)
            if record is None or self._expired(record, observed):
                self._reject("ui.session_expired", "The UI session has expired", 401)
            if not isinstance(csrf_token, str) or not hmac.compare_digest(
                self._csrf_token(record.token_sha256), csrf_token
            ):
                self._reject("ui.csrf_required", "CSRF validation failed", 403)
            if observed >= record.control_window_started_ns + 60_000_000_000:
                record.control_window_started_ns = observed
                record.controls_used = 0
            if record.controls_used >= 60:
                self._reject("ui.control_rate_limit", "UI control request limit reached", 429)
            record.controls_used += 1
            record.last_seen_monotonic_ns = observed
            target = record.active_cancellations.get(request_id)
            if target is not None:
                target[4].set()
            state = "signalled" if target is not None else "not_active"
        self._audit("ui.request.cancel_requested", session_id=record.session_id,
                    request_id=control_request_id, outcome=state,
                    details={"target_request_id": request_id})
        return {"request_id": request_id, "state": state}

    def revoke(self, cookie_token: str, *, reason: str = "client_request") -> bool:
        token_sha256 = _token_sha256(cookie_token)
        if token_sha256 is None:
            return False
        with self._lock:
            record = self._sessions.pop(token_sha256, None)
        if record is not None:
            for active in record.active_cancellations.values():
                active[4].set()
            self._audit(
                "ui.session.revoked",
                session_id=record.session_id,
                outcome="revoked",
                details={"reason": reason},
            )
        return record is not None

    def revoke_all(self, *, reason: str) -> int:
        if not isinstance(reason, str) or not reason or len(reason) > 128:
            raise ValueError("revocation reason is invalid")
        with self._lock:
            records = tuple(self._sessions.values())
            self._sessions.clear()
        for record in records:
            for active in record.active_cancellations.values():
                active[4].set()
            self._audit(
                "ui.session.revoked",
                session_id=record.session_id,
                outcome="revoked",
                details={"reason": reason},
            )
        return len(records)

    def _new_token(self) -> tuple[str, str]:
        for _attempt in range(8):
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode("ascii")).hexdigest()
            if digest not in self._sessions:
                return token, digest
        raise FirstPartyUiError(
            "ui.session_unavailable", "A UI session could not be issued", status=503
        )

    def _csrf_token(self, token_sha256: str) -> str:
        digest = hmac.new(
            self._csrf_secret, token_sha256.encode("ascii"), hashlib.sha256
        ).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    def _expiration_reason(
        self,
        record: _SessionRecord,
        observed: int,
    ) -> str | None:
        if observed >= record.created_monotonic_ns + self.limits.max_lifetime_ns:
            return "absolute"
        if record.active_requests == 0 and (
            observed >= record.last_seen_monotonic_ns + self.limits.idle_timeout_ns
        ):
            return "idle"
        return None

    def _expired(self, record: _SessionRecord, observed: int) -> bool:
        return self._expiration_reason(record, observed) is not None

    def _remove_expired(self, observed: int) -> None:
        expired = [
            (digest, reason)
            for digest, record in self._sessions.items()
            if (reason := self._expiration_reason(record, observed)) is not None
        ]
        for digest, reason in expired:
            record = self._sessions.pop(digest, None)
            if record is not None:
                for active in record.active_cancellations.values():
                    active[4].set()
                self._audit(
                    "ui.session.expired",
                    session_id=record.session_id,
                    outcome="expired",
                    details={"reason": reason},
                )

    @staticmethod
    def _expire_replays(record: _SessionRecord, observed: int) -> None:
        while record.replay:
            _request_id, value = next(iter(record.replay.items()))
            if value[4] > observed:
                break
            record.replay.popitem(last=False)

    @staticmethod
    def _reject(code: str, message: str, status: int) -> None:
        raise FirstPartyUiError(code, message, status=status)

    def _audit(
        self,
        event_type: str,
        *,
        session_id: str | None = None,
        request_id: str | None = None,
        outcome: str,
        error_code: str | None = None,
        details: Mapping[str, Any] | None = None,
        duration_ms: float | None = None,
    ) -> bool:
        """ui1: True only when the sink said the row is in the log (it returned True); else False (no sink, a sink
        that returned anything else, or raised): not known, so this request's other rows count as before."""
        if self._audit_sink is None:
            return False
        event = MappingProxyType(
            {
                "schema_version": FIRST_PARTY_UI_SCHEMA_VERSION,
                "event_type": event_type,
                "session_id": session_id,
                "request_id": request_id,
                "outcome": outcome,
                "error_code": error_code,
                "details": dict(details or {}),
                "duration_ms": duration_ms,
            }
        )
        try:
            return self._audit_sink(event) is True
        except Exception:
            return False

    def audit_rejection(
        self,
        error: FirstPartyUiError,
        *,
        request_id: str | None,
        operation: str,
        registry_counted: Mapping[str, Any] | None = None,
        method: str | None = None,
        path: str | None = None,
    ) -> dict | None:
        """Record a payload-free transport rejection without changing its result.

        method and path (Wave 5): the request's method and route, so a refused route can be told apart; the path is
        logged without its query or fragment, with no control characters and bounded (_audit_method, _audit_path).

        ui1: returns what the request's ui.request.completed row passes on (log_failure.passed_on_fields), or None
        when it must count as before. A UI-own refusal counts here, once: the completed row passes on only when this
        row was written and counts (chat1: by the standard's own reading of it). `registry_counted` (given only where
        the registry's own refusal is raised as this error, and only when the registry's row counts): that row's
        passed-on fields; this row and the completed row both pass it on."""

        if not isinstance(error, FirstPartyUiError):
            raise TypeError("error must be FirstPartyUiError")
        if not isinstance(operation, str) or not operation or len(operation) > 128:
            raise ValueError("operation is invalid")
        request_id = _safe_response_request_id(request_id)
        marked: dict = {}
        below = dict(registry_counted) if isinstance(registry_counted, Mapping) and registry_counted.get(
            "failure_passed_on") is True else None
        try:
            if below is not None:
                marked = below
            elif error.status >= 500 and code_kind(error.code) is None:
                # ui1: the UI's own 5xx is AR failing, not bad input; a 4xx keeps the standard's reading.
                marked = failure_fields(kind="internal", code=error.code, http_status=error.status,
                                        words="The UI session could not do the request")
        except Exception:
            marked = {}
        outcome = "rejected" if error.status < 500 else "failed"
        details = {"operation": operation, "status": error.status, **marked}
        safe_method, safe_path = _audit_method(method), _audit_path(path)
        if safe_method is not None:
            details["method"] = safe_method
        if safe_path is not None:
            details["path"] = safe_path
        written = self._audit(
            "ui.request.rejected",
            request_id=request_id,
            outcome=outcome,
            error_code=error.code,
            details=details,
        )
        try:
            if below is not None:
                return below
            if written:
                # chat1: only what this row counts (a cancel counts nowhere: the completed row stays as before).
                return _counted_fields("ui.request.rejected", outcome, {"error_code": error.code, **details})
            # V2: this row was not written, so the completed row counts instead, with the same declaration.
            return dict(marked) or None
        except Exception:
            return None


class FirstPartyUiHttpAdapter:
    """Invoke the existing service registry through a local browser session."""

    def __init__(
        self,
        registry: ApplicationServiceRegistry,
        authority: FirstPartyUiSessionAuthority,
        expected_origin: str,
        *,
        origin_aliases: tuple[str, ...] = (),
    ) -> None:
        if not isinstance(registry, ApplicationServiceRegistry):
            raise TypeError("registry must be ApplicationServiceRegistry")
        if not isinstance(authority, FirstPartyUiSessionAuthority):
            raise TypeError("authority must be FirstPartyUiSessionAuthority")
        if not isinstance(origin_aliases, tuple):
            raise TypeError("origin_aliases must be a tuple")
        origins = (expected_origin, *origin_aliases)
        parsed_origins = tuple(urlsplit(origin) for origin in origins)
        if any(
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or not (
                _is_loopback(parsed.hostname)
                or parsed.hostname.casefold() == "localhost"
            )
            for parsed in parsed_origins
        ):
            raise ValueError("UI origins must be exact loopback origins")
        if any(parsed.scheme != parsed_origins[0].scheme for parsed in parsed_origins):
            raise ValueError("UI origin aliases must use the canonical scheme")
        self.registry = registry
        self.authority = authority
        self.expected_origin = expected_origin.rstrip("/")
        self.expected_host = parsed_origins[0].netloc
        self.allowed_origins = frozenset(origin.rstrip("/") for origin in origins)
        self.allowed_hosts = frozenset(
            parsed.netloc.casefold() for parsed in parsed_origins
        )
        self.secure_cookie = parsed_origins[0].scheme == "https"

    def request_body_limit(self, method: str, path: str) -> int:
        canonical = _canonical_service_path(path)
        match = self.registry.resolve_route(method, canonical)
        if match is None:
            return 64 * 1024
        definition = self.registry.definition(match.capability_id)
        if definition is None:
            return 64 * 1024
        return min(definition.request_max_bytes, MAX_FIRST_PARTY_UI_REQUEST_BYTES)

    def open_session(
        self, request: ApplicationServiceHttpRequest
    ) -> ApplicationServiceHttpResponse:
        request_id = _safe_response_request_id(
            request.headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER)
        )
        try:
            self._validate_browser_request(request, mutation=False)
            request_id = _required_request_id(request.headers)
            if request.method != "GET" or request.path != FIRST_PARTY_UI_SESSION_PATH:
                raise FirstPartyUiError(
                    "ui.route_not_found", "UI session route was not found", status=404
                )
            if request.query or request.body:
                raise FirstPartyUiError(
                    "ui.invalid_request", "UI session request is malformed", status=400
                )
            from .person_clock import note_page_zone  # Source335a X3: the browser's own zone; never fails the page.
            note_page_zone(request.headers.get("x-agent-rocko-time-zone"))
            issued = self.authority.issue_or_resume(_session_cookie(request.headers))
            response = application_service_http_json_response(
                200,
                issued.as_dict(),
                request_id=request_id,
            )
            return _with_headers(
                response,
                {
                    "Set-Cookie": self._session_cookie_header(issued.cookie_token),
                    "X-Agent-Rocko-UI-Session": issued.session_id,
                },
            )
        except FirstPartyUiError as exc:
            self.authority.audit_rejection(
                exc, request_id=request_id, operation="session.open", method=request.method, path=request.path)
            return _ui_error_response(exc, request_id=request_id)
        except (TypeError, ValueError):
            error = FirstPartyUiError(
                "ui.invalid_request", "UI session request is malformed", status=400
            )
            self.authority.audit_rejection(
                error, request_id=request_id, operation="session.open", method=request.method, path=request.path)
            return _ui_error_response(error, request_id=request_id)

    def cancel_request(
        self, request: ApplicationServiceHttpRequest
    ) -> ApplicationServiceHttpResponse:
        request_id = _safe_response_request_id(request.headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER))
        try:
            self._validate_browser_request(request, mutation=True)
            request_id = _required_request_id(request.headers)
            if request.method != "POST" or request.path != FIRST_PARTY_UI_CANCEL_PATH:
                raise FirstPartyUiError("ui.route_not_found", "UI control route was not found", status=404)
            if request.query or request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                raise FirstPartyUiError("ui.invalid_request", "UI control requires exact JSON input", status=400)
            if len(request.body) > MAX_FIRST_PARTY_UI_CANCEL_BYTES:
                raise FirstPartyUiError("ui.request_too_large", "UI control input exceeds limit", status=413)
            payload = loads_bounded_json(request.body, max_bytes=MAX_FIRST_PARTY_UI_CANCEL_BYTES)
            if not isinstance(payload, dict) or set(payload) != {"request_id"}:
                raise FirstPartyUiError("ui.invalid_request", "UI control requires one request identity", status=400)
            result = self.authority.cancel_request(
                cookie_token=_session_cookie(request.headers) or "",
                csrf_token=request.headers.get(FIRST_PARTY_UI_CSRF_HEADER),
                request_id=payload["request_id"], control_request_id=request_id)
            return application_service_http_json_response(
                200, {"schema_version": 1, "ok": True, "result": result}, request_id=request_id)
        except (FirstPartyUiError, TypeError, ValueError) as error:
            if not isinstance(error, FirstPartyUiError):
                error = FirstPartyUiError("ui.invalid_request", "UI control request is malformed", status=400)
            self.authority.audit_rejection(error, request_id=request_id, operation="request.cancel",
                                           method=request.method, path=request.path)
            return _ui_error_response(error, request_id=request_id)

    def close_session(
        self, request: ApplicationServiceHttpRequest
    ) -> ApplicationServiceHttpResponse:
        request_id = _safe_response_request_id(
            request.headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER)
        )
        admission: FirstPartyUiAdmission | None = None
        started = time.monotonic_ns()
        status = 500
        outcome = "failed"
        error_code: str | None = None  # Slice 5 (d)
        passed_on: dict | None = None  # ui1
        ended_code: str | None = None  # ui1 (V5)
        cookie_token: str | None = None
        try:
            cookie_token = _session_cookie(request.headers)
            self._validate_browser_request(request, mutation=True)
            if request.method != "DELETE" or request.path != FIRST_PARTY_UI_SESSION_PATH:
                raise FirstPartyUiError(
                    "ui.route_not_found", "UI session route was not found", status=404
                )
            if request.query or request.body:
                raise FirstPartyUiError(
                    "ui.invalid_request", "UI session request is malformed", status=400
                )
            admission = self.authority.authorize(
                cookie_token=cookie_token or "",
                csrf_token=request.headers.get(FIRST_PARTY_UI_CSRF_HEADER),
                request_id=_required_request_id(request.headers),
                method="DELETE",
                path="/api/v1/ui/session",
                body_sha256=hashlib.sha256(b"").hexdigest(),
                request_bytes=0,
                timeout_ms=_timeout_header(request.headers),
            )
            status = 200
            outcome = "completed"
            response = application_service_http_json_response(
                status,
                {
                    "schema_version": FIRST_PARTY_UI_SCHEMA_VERSION,
                    "revoked": self.authority.revoke(cookie_token or ""),
                },
                request_id=request_id,
            )
            return _with_headers(response, {"Set-Cookie": self._clear_cookie_header()})
        except FirstPartyUiError as exc:
            status = exc.status
            outcome = "rejected" if status < 500 else "failed"
            error_code = exc.code
            passed_on = self.authority.audit_rejection(
                exc, request_id=request_id, operation="session.close", method=request.method, path=request.path)
            return _ui_error_response(exc, request_id=request_id)
        finally:
            if admission is not None:
                self.authority.release(
                    admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started) / 1_000_000,
                    error_code=error_code,
                    passed_on=passed_on,
                    ended_code=ended_code,
                )

    def handle(
        self, request: ApplicationServiceHttpRequest
    ) -> ApplicationServiceHttpResponse:
        request_id = _safe_response_request_id(
            request.headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER)
        )
        admission: FirstPartyUiAdmission | None = None
        started = time.monotonic_ns()
        status = 500
        outcome = "failed"
        error_code: str | None = None  # Slice 5 (d)
        passed_on: dict | None = None  # ui1
        ended_code: str | None = None  # ui1 (V5)
        try:
            self._validate_browser_request(
                request, mutation=request.method not in _SAFE_METHODS
            )
            canonical = _canonical_request(request)
            match = self.registry.resolve_route(canonical.method, canonical.path)
            if match is None:
                raise FirstPartyUiError(
                    "ui.route_not_found", "Application-service route was not found", status=404
                )
            definition = self.registry.definition(match.capability_id)
            if definition is None:
                raise FirstPartyUiError(
                    "ui.route_not_found", "Application-service route was not found", status=404
                )
            if len(canonical.body) > definition.request_max_bytes:
                raise FirstPartyUiError(
                    "ui.request_too_large", "Request exceeds the capability limit", status=413
                )
            request_id = _required_request_id(canonical.headers)
            payload = application_service_http_payload(
                canonical, dict(match.parameters), match.capability_id
            )
            admission = self.authority.authorize(
                cookie_token=_session_cookie(canonical.headers) or "",
                csrf_token=canonical.headers.get(FIRST_PARTY_UI_CSRF_HEADER),
                request_id=request_id,
                method=canonical.method,
                path=canonical.path,
                body_sha256=hashlib.sha256(canonical.body).hexdigest(),
                request_bytes=len(canonical.body),
                query=canonical.query,
                timeout_ms=_timeout_header(canonical.headers),
                page_poll=_poll_header(canonical.headers),
                component_download=(
                    canonical.method == "POST"
                    and canonical.path == "/api/v1/components/actions"
                    and payload.get("action") == "pack_acquire"
                ),
                model_load=(
                    canonical.method == "POST"
                    and canonical.path == "/api/v1/models/fleet"
                    and payload.get("action") in ("load", "load_plan")
                ),
            )
            context = ApplicationServiceContext(
                request_id,
                admission.principal,
                deadline_monotonic_ns=admission.deadline_monotonic_ns,
                cancel_event=admission.cancel_event,
                request_method=canonical.method,  # Source338a (B6)
            )
            result = self.registry.invoke(match.capability_id, context, payload)
            status = result.status
            outcome, error_code, ended_code, passed_on = _registry_answer(result, match.capability_id, "invoke")
            return application_service_http_json_response(
                status, result.as_dict(), request_id=request_id
            )
        except FirstPartyUiError as exc:
            status = exc.status
            outcome = "rejected" if status < 500 else "failed"
            error_code = exc.code
            passed_on = self.authority.audit_rejection(
                exc, request_id=request_id, operation="service.invoke", method=request.method, path=request.path)
            return _ui_error_response(exc, request_id=request_id)
        except (UnicodeError, ValueError, TypeError, json.JSONDecodeError):
            status = 400
            outcome = "rejected"
            error = FirstPartyUiError(
                "ui.invalid_request", "Application-service request is malformed", status=400
            )
            passed_on = self.authority.audit_rejection(
                error, request_id=request_id, operation="service.invoke", method=request.method, path=request.path)
            error_code = error.code
            return _ui_error_response(error, request_id=request_id)
        except Exception:
            status = 500
            outcome = "failed"
            error = FirstPartyUiError(
                "ui.internal_error", "UI request processing failed", status=500
            )
            passed_on = self.authority.audit_rejection(
                error, request_id=request_id, operation="service.invoke", method=request.method, path=request.path)
            error_code = error.code
            return _ui_error_response(error, request_id=request_id)
        finally:
            if admission is not None:
                self.authority.release(
                    admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started) / 1_000_000,
                    error_code=error_code,
                    passed_on=passed_on,
                    ended_code=ended_code,
                )

    def handle_stream(
        self,
        request: ApplicationServiceHttpRequest,
        emit: Callable[[ApplicationServiceStreamEvent], bool],
    ) -> ApplicationServiceHttpResponse:
        if not callable(emit):
            raise TypeError("emit must be callable")
        request_id = _safe_response_request_id(
            request.headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER)
        )
        admission: FirstPartyUiAdmission | None = None
        started = time.monotonic_ns()
        status = 500
        outcome = "failed"
        error_code: str | None = None  # Slice 5 (d)
        passed_on: dict | None = None  # ui1
        ended_code: str | None = None  # ui1 (V5)
        try:
            self._validate_browser_request(
                request, mutation=request.method not in _SAFE_METHODS
            )
            accepted = {
                value.split(";", 1)[0].strip().lower()
                for value in request.headers.get("accept", "").split(",")
            }
            if "text/event-stream" not in accepted:
                raise FirstPartyUiError(
                    "ui.stream_accept_required",
                    "Streaming requires Accept: text/event-stream",
                    status=406,
                )
            canonical = _canonical_request(request)
            match = self.registry.resolve_route(canonical.method, canonical.path)
            if match is None:
                raise FirstPartyUiError(
                    "ui.route_not_found", "Application-service route was not found", status=404
                )
            definition = self.registry.definition(match.capability_id)
            if definition is None or len(canonical.body) > definition.request_max_bytes:
                raise FirstPartyUiError(
                    "ui.request_too_large" if definition is not None else "ui.route_not_found",
                    "Request exceeds the capability limit"
                    if definition is not None
                    else "Application-service route was not found",
                    status=413 if definition is not None else 404,
                )
            request_id = _required_request_id(canonical.headers)
            admission = self.authority.authorize(
                cookie_token=_session_cookie(canonical.headers) or "",
                csrf_token=canonical.headers.get(FIRST_PARTY_UI_CSRF_HEADER),
                request_id=request_id,
                method=canonical.method,
                path=canonical.path,
                body_sha256=hashlib.sha256(canonical.body).hexdigest(),
                request_bytes=len(canonical.body),
                query=canonical.query,
                timeout_ms=_timeout_header(canonical.headers),
                chat_turn=match.capability_id in HOST_OWNED_STREAMS,
                page_poll=_poll_header(canonical.headers),
            )
            payload = application_service_http_payload(
                canonical, dict(match.parameters), match.capability_id
            )
            context = ApplicationServiceContext(
                request_id,
                admission.principal,
                deadline_monotonic_ns=admission.deadline_monotonic_ns,
                cancel_event=admission.cancel_event,
                request_method=canonical.method,  # Source338a (B6)
            )

            def deliver(event: ApplicationServiceStreamEvent) -> bool:
                delivered = emit(event)
                if not delivered and match.capability_id not in HOST_OWNED_STREAMS:
                    admission.cancel_event.set()
                return delivered

            result = self.registry.stream(
                match.capability_id, context, payload, deliver
            )
            status = result.status
            outcome, error_code, ended_code, passed_on = _registry_answer(result, match.capability_id, "stream")
            return application_service_http_json_response(
                status, result.as_dict(), request_id=request_id
            )
        except FirstPartyUiError as exc:
            status = exc.status
            outcome = "rejected" if status < 500 else "failed"
            error_code = exc.code
            passed_on = self.authority.audit_rejection(
                exc, request_id=request_id, operation="service.stream", method=request.method, path=request.path)
            return _ui_error_response(exc, request_id=request_id)
        except (UnicodeError, ValueError, TypeError, json.JSONDecodeError):
            status = 400
            outcome = "rejected"
            error = FirstPartyUiError(
                "ui.invalid_request", "Application-service stream is malformed", status=400
            )
            passed_on = self.authority.audit_rejection(
                error, request_id=request_id, operation="service.stream", method=request.method, path=request.path)
            error_code = error.code
            return _ui_error_response(error, request_id=request_id)
        except Exception:
            status = 500
            outcome = "failed"
            error = FirstPartyUiError(
                "ui.internal_error", "UI stream processing failed", status=500
            )
            passed_on = self.authority.audit_rejection(
                error, request_id=request_id, operation="service.stream", method=request.method, path=request.path)
            error_code = error.code
            return _ui_error_response(error, request_id=request_id)
        finally:
            if admission is not None:
                self.authority.release(
                    admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started) / 1_000_000,
                    error_code=error_code,
                    passed_on=passed_on,
                    ended_code=ended_code,
                )

    @contextmanager
    def admit_native_response(
        self,
        request: ApplicationServiceHttpRequest,
        *,
        expected_capability_id: str,
    ) -> Iterator[FirstPartyUiNativeAdmission]:
        admission: FirstPartyUiAdmission | None = None
        native_admission: FirstPartyUiNativeAdmission | None = None
        disconnected = False
        request_id = _safe_response_request_id(
            request.headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER)
        )
        started = time.monotonic_ns()
        status = 500
        outcome = "failed"
        error_code: str | None = None  # Slice 5 (d)
        passed_on: dict | None = None  # ui1
        ended_code: str | None = None  # ui1 (V5)
        registry_counted = None  # ui1
        try:
            marker = request.headers.get(FIRST_PARTY_UI_MARKER_HEADER)
            native_element_request = marker is None
            if native_element_request:
                # M-P1-01: a framed navigation is only admissible on the
                # artifact body route; the server then serves it for PDF only.
                self._validate_native_browser_request(
                    request,
                    allow_frame=expected_capability_id == "artifacts.content",
                )
            else:
                self._validate_browser_request(request, mutation=False)
            canonical = _canonical_request(request)
            match = self.registry.resolve_route(canonical.method, canonical.path)
            if match is None or match.capability_id != expected_capability_id:
                raise FirstPartyUiError(
                    "ui.route_not_found", "Application-service route was not found", status=404
                )
            request_id = canonical.headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER)
            if native_element_request and not request_id:
                request_id = f"ui-native-{secrets.token_hex(16)}"
            request_id = _validated_request_id(request_id)
            admission = self.authority.authorize(
                cookie_token=_session_cookie(canonical.headers) or "",
                csrf_token=canonical.headers.get(FIRST_PARTY_UI_CSRF_HEADER),
                request_id=request_id,
                method=canonical.method,
                path=canonical.path,
                body_sha256=hashlib.sha256(canonical.body).hexdigest(),
                request_bytes=len(canonical.body),
                query=canonical.query,
                timeout_ms=(
                    self.authority.limits.native_media_timeout_ms
                    if native_element_request
                    else _timeout_header(canonical.headers)
                ),
                require_csrf=not native_element_request,
            )
            try:
                payload = application_service_http_payload(
                    canonical, dict(match.parameters), match.capability_id
                )
            except (
                BoundedJsonError,
                UnicodeError,
                ValueError,
                TypeError,
                json.JSONDecodeError,
            ) as exc:
                raise FirstPartyUiError(
                    "ui.invalid_request",
                    "Native UI request is malformed",
                    status=400,
                ) from exc
            context = ApplicationServiceContext(
                request_id,
                admission.principal,
                deadline_monotonic_ns=admission.deadline_monotonic_ns,
                cancel_event=admission.cancel_event,
                request_method=canonical.method,  # Source338a (B6)
            )
            rejected = self.registry.preflight(
                match.capability_id, context, payload
            )
            if rejected is not None:
                # ui1: the registry's own row counts this refusal only when its sink said the row is written.
                registry_counted = _registry_counted(rejected, "invoke")
                raise FirstPartyUiError(
                    rejected.error_code or "capability.rejected",
                    rejected.error_message or "Capability request was rejected",
                    status=rejected.status,
                )
            native_admission = FirstPartyUiNativeAdmission(
                match.capability_id, context, payload
            )
            yield native_admission
            if native_admission.response_status is None:
                native_admission.report_response(200, "completed")
            status = native_admission.response_status or 500
            outcome = native_admission.response_outcome or "failed"
        except GeneratorExit:
            disconnected = True
            status = 499
            outcome = "disconnected"
            raise
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            disconnected = True
            status = 499
            outcome = "disconnected"
            raise
        except FirstPartyUiError as exc:
            status = exc.status
            outcome = "rejected" if status < 500 else "failed"
            error_code = exc.code
            passed_on = self.authority.audit_rejection(
                exc, request_id=request_id, operation="artifact.content", registry_counted=registry_counted,
                method=request.method, path=request.path)
            raise
        finally:
            if (
                not disconnected
                and native_admission is not None
                and native_admission.response_status is not None
            ):
                status = native_admission.response_status
                outcome = native_admission.response_outcome or "failed"
            if admission is not None:
                self.authority.release(
                    admission,
                    outcome=outcome,
                    status=status,
                    duration_ms=(time.monotonic_ns() - started) / 1_000_000,
                    error_code=error_code,
                    passed_on=passed_on,
                    ended_code=ended_code,
                )

    def _validate_browser_request(
        self, request: ApplicationServiceHttpRequest, *, mutation: bool
    ) -> None:
        if not _is_loopback(request.peer_host):
            raise FirstPartyUiError(
                "ui.loopback_required",
                "First-party UI sessions are local-only",
                status=403,
            )
        request_host = request.headers.get("host", "").casefold()
        if request_host not in self.allowed_hosts:
            raise FirstPartyUiError(
                "ui.host_invalid", "The UI request host is invalid", status=403
            )
        if request.headers.get(FIRST_PARTY_UI_MARKER_HEADER) != "1":
            raise FirstPartyUiError(
                "ui.marker_required", "The UI request marker is required", status=403
            )
        if request.headers.get("sec-fetch-site", "").casefold() != "same-origin":
            raise FirstPartyUiError(
                "ui.fetch_site_invalid", "The UI request is not same-origin", status=403
            )
        if request.headers.get("authorization"):
            raise FirstPartyUiError(
                "ui.authorization_conflict",
                "Remote authorization is not accepted on the UI route",
                status=400,
            )
        origin = request.headers.get("origin")
        if origin is not None and (
            origin not in self.allowed_origins
            or urlsplit(origin).netloc.casefold() != request_host
        ):
            raise FirstPartyUiError(
                "ui.origin_invalid", "The UI request origin is invalid", status=403
            )
        if mutation and origin not in self.allowed_origins:
            raise FirstPartyUiError(
                "ui.origin_required", "A same-origin mutation is required", status=403
            )

    def _validate_native_browser_request(
        self,
        request: ApplicationServiceHttpRequest,
        *,
        allow_frame: bool = False,
    ) -> None:
        """Validate a cookie-authenticated media element or download GET."""

        if request.method != "GET":
            raise FirstPartyUiError(
                "ui.method_invalid", "Native media requests must use GET", status=405
            )
        if not _is_loopback(request.peer_host):
            raise FirstPartyUiError(
                "ui.loopback_required",
                "First-party UI sessions are local-only",
                status=403,
            )
        request_host = request.headers.get("host", "").casefold()
        if request_host not in self.allowed_hosts:
            raise FirstPartyUiError(
                "ui.host_invalid", "The UI request host is invalid", status=403
            )
        if request.headers.get("sec-fetch-site", "").casefold() != "same-origin":
            raise FirstPartyUiError(
                "ui.fetch_site_invalid", "The UI request is not same-origin", status=403
            )
        mode = request.headers.get("sec-fetch-mode", "").casefold()
        destination = request.headers.get("sec-fetch-dest", "").casefold()
        if mode not in {"no-cors", "navigate"}:
            raise FirstPartyUiError(
                "ui.fetch_mode_invalid", "The native media request mode is invalid", status=403
            )
        navigate_destinations = (
            {"document", "empty", "iframe"} if allow_frame else {"document", "empty"}
        )
        if not (
            (mode == "no-cors" and destination in _NATIVE_MEDIA_DESTINATIONS)
            or (mode == "navigate" and destination in navigate_destinations)
        ):
            raise FirstPartyUiError(
                "ui.fetch_destination_invalid",
                "The native media request destination is invalid",
                status=403,
            )
        if request.headers.get("authorization"):
            raise FirstPartyUiError(
                "ui.authorization_conflict",
                "Remote authorization is not accepted on the UI route",
                status=400,
            )
        origin = request.headers.get("origin")
        if origin is not None and (
            origin not in self.allowed_origins
            or urlsplit(origin).netloc.casefold() != request_host
        ):
            raise FirstPartyUiError(
                "ui.origin_invalid", "The UI request origin is invalid", status=403
            )

    def _session_cookie_header(self, token: str) -> str:
        attributes = [
            f"{FIRST_PARTY_UI_COOKIE_NAME}={token}",
            "Path=/api/ui",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if self.secure_cookie:
            attributes.append("Secure")
        return "; ".join(attributes)

    def _clear_cookie_header(self) -> str:
        attributes = [
            f"{FIRST_PARTY_UI_COOKIE_NAME}=",
            "Path=/api/ui",
            "HttpOnly",
            "SameSite=Strict",
            "Max-Age=0",
        ]
        if self.secure_cookie:
            attributes.append("Secure")
        return "; ".join(attributes)


def validate_unique_first_party_ui_headers(
    header_values: Mapping[str, list[str]],
) -> None:
    """Reject ambiguous security identity and browser-posture headers."""

    if not isinstance(header_values, Mapping):
        raise TypeError("header_values must be a mapping")
    total = 0
    for name in _SECURITY_HEADERS:
        values = header_values.get(name, [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) for value in values
        ):
            raise TypeError("security header values must be string arrays")
        if len(values) > 1:
            raise FirstPartyUiError(
                "ui.duplicate_security_header",
                "A security-sensitive UI header was repeated",
                status=400,
            )
        total += sum(len(value.encode("utf-8")) for value in values)
    if total > MAX_FIRST_PARTY_UI_SECURITY_HEADER_BYTES:
        raise FirstPartyUiError(
            "ui.headers_too_large", "UI security headers are too large", status=431
        )


def _canonical_service_path(path: str) -> str:
    if not isinstance(path, str) or not path.startswith(FIRST_PARTY_UI_SERVICE_PREFIX):
        raise FirstPartyUiError(
            "ui.route_not_found", "Application-service route was not found", status=404
        )
    return FIRST_PARTY_UI_CANONICAL_PREFIX + path.removeprefix(
        FIRST_PARTY_UI_SERVICE_PREFIX
    )


def _canonical_request(
    request: ApplicationServiceHttpRequest,
) -> ApplicationServiceHttpRequest:
    return ApplicationServiceHttpRequest(
        request.method,
        _canonical_service_path(request.path),
        request.query,
        request.headers,
        request.body,
        request.peer_host,
    )


def _required_request_id(headers: Mapping[str, str]) -> str:
    value = headers.get(FIRST_PARTY_UI_REQUEST_ID_HEADER, "")
    if not value:
        raise FirstPartyUiError(
            "ui.request_id_required", "A UI request identity is required", status=400
        )
    return _validated_request_id(value)


def _validated_request_id(value: str | None) -> str:
    if not isinstance(value, str) or _REQUEST_ID.fullmatch(value) is None:
        raise FirstPartyUiError(
            "ui.request_id_invalid", "Request identity is invalid", status=400
        )
    return value


def _counted_fields(event_type: str, outcome: str, details: Mapping[str, Any]) -> dict | None:
    """chat1: the passed-on fields for a row that COUNTS by the standard (log_failure.failure_of on that row's shape),
    with its code and kind as that reading gives them; None for a row it does not count (a cancel): then the row
    further out stays as it was. Never raises."""
    try:
        block = failure_of({"event_type": event_type, "outcome": outcome, "details": dict(details)})
        return None if block is None else passed_on_fields(block["code"], block["kind"])
    except Exception:
        return None


def _registry_counted(result, operation: str) -> dict | None:
    """ui1 + chat1: the pass-on for a request the registry answered not-ok, only when the registry's own row is in the
    log (the result's audit receipt, V1) and counts by the standard, read on the row as the audit sink writes it for a
    page caller; its code and kind from that reading. The counted row is the authority for the kind; a passed-on row
    is not counted and not shown as a failure."""
    below = getattr(result, "audit_passed_on", None)
    if isinstance(below, Mapping) and below.get("failure_passed_on") is True:
        # chat1 (C3, M5): a row further in counted this failure (its mark): the same pass-on, whether or not the
        # registry's own row was written.
        try:
            return passed_on_fields(below.get("passed_on_code"), below.get("passed_on_kind"))
        except Exception:
            return None
    failure = getattr(result, "audit_failure", None)
    if not isinstance(failure, str) or getattr(result, "audit_written", None) is not True:
        return None
    outcome = "rejected" if result.status < 500 else "failed"
    return _counted_fields(f"capability.{operation}.{outcome}", outcome,
                           {"transport": "http", "remote": False, "error_code": failure})


def _registry_answer(result, capability_id: str, operation: str):
    """ui1: how this request's ui.request.completed row reads the registry's answer: (outcome, error_code, ended_code,
    passed_on). It passes on only when the registry's own counted row is in the log (the result's audit receipt, V1);
    a host-owned quiet end is completed with its code under ended_code (V5); a real failure after the page let go is
    counted on the registry's row, or here when that row was not written (V6)."""
    status = result.status
    if result.ok:
        return "completed", None, None, None
    failed = "rejected" if status < 500 else "failed"
    released = quiet_answer(capability_id, result.error_code)
    failure = getattr(result, "audit_failure", None)
    counted_below = isinstance(failure, str) and getattr(result, "audit_written", None) is True
    if released and (failure is None or failure == result.error_code or counted_below):
        return "completed", None, result.error_code, None
    if released:  # V6: the registry audited a different, real failure and its row is not in the log: count it here.
        return failed, failure, None, None
    return failed, result.error_code, None, _registry_counted(result, operation)


_AUDIT_PATH_MAX = 256
_AUDIT_METHOD = re.compile(r"[A-Z]{1,16}")


def _audit_method(value: object) -> str | None:
    """A request method for a log row: upper-case ASCII letters, at most 16; anything else is left out."""
    if not isinstance(value, str):
        return None
    method = value.strip().upper()
    return method if _AUDIT_METHOD.fullmatch(method) else None


def _audit_path(value: object) -> str | None:
    """A request path for a log row: no query or fragment (they can carry secrets), no control characters, at most
    _AUDIT_PATH_MAX characters."""
    if not isinstance(value, str):
        return None
    path = value.split("?", 1)[0].split("#", 1)[0]
    path = "".join(character for character in path if character.isprintable())
    if len(path) > _AUDIT_PATH_MAX:
        path = path[:_AUDIT_PATH_MAX - 3] + "..."
    return path or None


def _safe_response_request_id(value: str | None) -> str | None:
    return value if isinstance(value, str) and _REQUEST_ID.fullmatch(value) else None


def _timeout_header(headers: Mapping[str, str]) -> int | None:
    value = headers.get(FIRST_PARTY_UI_TIMEOUT_HEADER)
    if value is None:
        return None
    try:
        timeout = int(value, 10)
    except ValueError as exc:
        raise FirstPartyUiError(
            "ui.timeout_invalid", "The UI request timeout is invalid", status=400
        ) from exc
    return timeout


def _session_cookie(headers: Mapping[str, str]) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    found: str | None = None
    for item in raw.split(";"):
        name, separator, value = item.strip().partition("=")
        if not separator or not name:
            raise FirstPartyUiError(
                "ui.cookie_invalid", "The UI cookie header is malformed", status=400
            )
        if name != FIRST_PARTY_UI_COOKIE_NAME:
            continue
        if found is not None:
            raise FirstPartyUiError(
                "ui.cookie_ambiguous", "The UI session cookie is ambiguous", status=400
            )
        found = value
    return found


def _token_sha256(token: str | None) -> str | None:
    if not isinstance(token, str) or _TOKEN.fullmatch(token) is None:
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _ui_error_response(
    error: FirstPartyUiError,
    *,
    request_id: str | None,
) -> ApplicationServiceHttpResponse:
    request_id = _safe_response_request_id(request_id)
    response = application_service_http_json_response(
        error.status,
        {
            "schema_version": FIRST_PARTY_UI_SCHEMA_VERSION,
            "request_id": request_id,
            "ok": False,
            "status": error.status,
            "error": {"code": error.code, "message": error.message},
        },
        request_id=request_id,
    )
    return response


def _with_headers(
    response: ApplicationServiceHttpResponse,
    headers: Mapping[str, str],
) -> ApplicationServiceHttpResponse:
    merged = dict(response.headers)
    merged.update(headers)
    return ApplicationServiceHttpResponse(response.status, merged, response.body)


__all__ = [
    "FIRST_PARTY_UI_CANONICAL_PREFIX",
    "FIRST_PARTY_UI_COOKIE_NAME",
    "FIRST_PARTY_UI_CSRF_HEADER",
    "FIRST_PARTY_UI_INITIAL_SCOPES",
    "FIRST_PARTY_UI_MARKER_HEADER",
    "FIRST_PARTY_UI_SCHEMA_VERSION",
    "FIRST_PARTY_UI_SERVICE_PREFIX",
    "FIRST_PARTY_UI_SESSION_PATH",
    "FirstPartyUiAdmission",
    "FirstPartyUiError",
    "FirstPartyUiHttpAdapter",
    "FirstPartyUiLimits",
    "FirstPartyUiNativeAdmission",
    "FirstPartyUiSessionAuthority",
    "IssuedFirstPartyUiSession",
    "runtime_host_platform",
    "validate_unique_first_party_ui_headers",
]
