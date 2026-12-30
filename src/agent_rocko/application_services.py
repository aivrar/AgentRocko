"""Frontend-neutral application-service registry for Agent Rocko.

Public transports and trusted in-process callers converge here.  The registry
owns neither HTTP nor job scheduling; it enforces the common capability,
authorization, payload, deadline, cancellation, result, and audit boundary
before a concrete service reaches those existing authorities.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path
from sysconfig import get_path
from types import MappingProxyType
from typing import Any, Protocol

from .bounded_json import BoundedJsonError, read_bounded_json
from .model_provider import CancellationSignal
from .model_cancellation import CombinedCancellationSignal, cancellation_deadline_unix_ns


APPLICATION_SERVICE_SCHEMA_VERSION = 1
APPLICATION_SERVICE_CATALOG_VERSION = "v1"
APPLICATION_SERVICE_MANIFEST_SCHEMA_VERSION = "1.0.0"
APPLICATION_SERVICE_BOUNDARIES = (
    "in_process",
    "private_worker",
    "external_provider",
)
APPLICATION_SERVICE_OPERATION_MODES = ("immediate", "job", "streaming")
APPLICATION_SERVICE_REMOTE_POLICIES = ("disabled", "authenticated")
APPLICATION_SERVICE_TRANSPORTS = ("internal", "http", "cli", "mcp", "acp")
# Conservative mixed-capability reads used to open the native editor/catalog.
# This classifies audit collection only; it grants no admission or permissions.
_ROUTINE_AUDIT_READ_ACTIONS = {
    "media.hosted": frozenset({"capabilities", "list", "status"}),
    "components.read": frozenset({"first_run", "capabilities", "pack_acquisition_progress", "pack_installation_status", "runtime_updates", "runtime_update_status"}),
    "models.fleet": frozenset({"status", "presets", "endpoints.status"}),
    "resources.read": frozenset({"hardware"}),
    "server.cli": frozenset({"status"}),
    "storage.manage": frozenset({"status"}),  # storage-engine part 2: the Storage panel reads it every 2 s while a run goes.
    "vme.projects": frozenset({"capabilities", "list", "load"}),
    "vme.timeline": frozenset({"capabilities", "render_contract"}),
    "vme.render": frozenset({"capabilities"}),
    "comfy.manage": frozenset({"instances", "supervisor_status", "model_assets"}),
    "comfy.workflows": frozenset({"catalog_list", "catalog_search", "catalog_get", "catalog_events"}),
}
_AUDITED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})  # Source338a (B6)
APPLICATION_SERVICE_AVAILABILITY_STATES = (
    "available",
    "degraded",
    "unavailable",
)
APPLICATION_SERVICE_LIFECYCLE_STATES = (
    "not_installed",
    "installing",
    "installed",
    "starting",
    "process_live",
    "ready",
    "loading",
    "loaded",
    "busy",
    "draining",
    "stopped",
    "degraded",
    "blocked",
    "deferred",
    "unknown",
)
APPLICATION_SERVICE_CONFIDENCE_GRADES = (
    "verified",
    "qualified_with_limits",
    "blocked",
    "deferred",
    "unqualified",
)
MAX_APPLICATION_SERVICE_REQUEST_BYTES = 64 * 1024 * 1024
MAX_APPLICATION_SERVICE_RESPONSE_BYTES = 512 * 1024 * 1024
MAX_APPLICATION_SERVICE_CAPABILITIES = 512
MAX_APPLICATION_SERVICE_SCOPES = 64
MAX_APPLICATION_SERVICE_CATALOG_BYTES = 2 * 1024 * 1024
MAX_APPLICATION_SERVICE_STREAM_EVENTS = 100_000
# The host owns these turns and the caller only watches, so a lost connection never stops one. Stop, shutdown and session end do.
HOST_OWNED_STREAMS = frozenset({"orchestrators.chat"})
# How a chat turn's stream ends without anything being wrong: the page let go, or a person pressed Stop.
HOST_OWNED_QUIET_ENDS = frozenset({"capability.stream_disconnected", "orchestrators.chat.stopped"})
# L5 (live 2026-11-23): an answer that means "not ready yet, ask again". The page waits on its code and asks again by
# itself, so its HTTP status and body stay as they are, but its rows are completed (the code under ended_code), never
# an ERROR or a counted failure. A routing check still walking an agent's history after a start is one.
NOT_READY_ANSWERS = {"orchestrators.read": frozenset({"orchestrators.read.routing_check_unfinished"})}
QUIET_MAINTENANCE_ANSWERS = frozenset({"application.restarting"})


def quiet_answer(capability_id, code) -> bool:
    """Return whether the registry and UI should record this answer as completed."""
    return ((code in HOST_OWNED_QUIET_ENDS and capability_id in HOST_OWNED_STREAMS)
            or code in QUIET_MAINTENANCE_ANSWERS
            or code in NOT_READY_ANSWERS.get(capability_id, ()))


# A person's Stop doesn't queue behind telemetry. Its record follows, still durable.
_AUDIT_AFTER_EFFECT_ACTIONS = {"orchestrators.chat": frozenset({"cancel"})}

_CAPABILITY_ID = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_SCOPE_ID = re.compile(r"^[a-z][a-z0-9:_.-]{0,127}$")
_VERSION = re.compile(r"^v[1-9][0-9]{0,5}$")
_PATH_PARAMETER = re.compile(r"^\{([a-z][a-z0-9_]{0,63})\}$")
_SOURCE_CATALOG_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "application-services.json"
)
_DEFINITION_FIELDS = frozenset(
    {
        "schema_version",
        "api_version",
        "capability_id",
        "summary",
        "routes",
        "required_scopes",
        "execution_boundaries",
        "operation_modes",
        "remote_policy",
        "request_max_bytes",
        "response_max_bytes",
        "emits_events",
        "supports_cancellation",
        "supports_idempotency",
        "supports_dry_run",
    }
)


class ApplicationServiceCatalogError(ValueError):
    """The product application-service catalog is malformed or ambiguous."""


class ApplicationServiceHandler(Protocol):
    """Concrete typed application-service handler."""

    def __call__(
        self,
        context: "ApplicationServiceContext",
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...


class ApplicationServiceStreamHandler(Protocol):
    """Concrete typed application-service streaming handler."""

    def __call__(
        self,
        context: "ApplicationServiceContext",
        payload: Mapping[str, Any],
        emit: "ApplicationServiceStreamEmitter",
    ) -> Mapping[str, Any]: ...


class ApplicationServiceStreamEmitter(Protocol):
    def __call__(self, event: "ApplicationServiceStreamEvent") -> bool: ...


class ApplicationServiceAuditSink(Protocol):
    """Receives bounded payload-free lifecycle records."""

    def __call__(self, event: Mapping[str, Any]) -> None: ...


class ApplicationServiceStatusProvider(Protocol):
    """Projects current capability state from its owning authorities."""

    def __call__(self) -> "ApplicationCapabilityStatus": ...


@dataclass(frozen=True)
class ApplicationServiceBinding:
    """Explicit behavior and status projection for one declared contract."""

    capability_id: str
    handler: ApplicationServiceHandler
    status_provider: ApplicationServiceStatusProvider
    stream_handler: ApplicationServiceStreamHandler | None = None
    # The actions the handler's dispatcher handles, stated beside it; None when the service states none. The tool
    # check before an approval card reads them (mediated_application_services), so a call the service would refuse
    # is refused before anyone is asked to approve it.
    actions: frozenset[str] | None = None
    # sw27: the words the service's own refusal of an action outside `actions` carries (where to go instead), so the
    # check before the card refuses with them too. None: the refusal names other tools only, as before.
    refusal_words: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not _CAPABILITY_ID.fullmatch(
            self.capability_id
        ):
            raise ValueError("capability_id is invalid")
        if not callable(self.handler):
            raise TypeError("handler must be callable")
        if not callable(self.status_provider):
            raise TypeError("status_provider must be callable")
        if self.stream_handler is not None and not callable(self.stream_handler):
            raise TypeError("stream_handler must be callable")
        _validate_actions(self.actions)
        _validate_refusal_words(self.refusal_words, self.actions)


def _validate_actions(actions: Any) -> None:
    if actions is not None and (
        not isinstance(actions, frozenset)
        or not actions
        or any(not isinstance(item, str) or not item for item in actions)
    ):
        raise TypeError("actions must be a nonempty frozenset of action names or None")


MAX_REFUSAL_WORDS = 900  # sw27: the check's refusal plus these words stay within the 1024 a saved detail keeps.


def _validate_refusal_words(words: Any, actions: Any) -> None:
    if words is None:
        return
    if not isinstance(words, str) or not words.strip() or len(words) > MAX_REFUSAL_WORDS:
        raise TypeError(f"refusal_words must be text of 1 to {MAX_REFUSAL_WORDS} characters or None")
    if actions is None:
        raise TypeError("refusal_words need the actions they refuse against")


@dataclass(frozen=True)
class ApplicationServiceRoute:
    """One versioned public route projected over an application service."""

    method: str
    path: str

    def __post_init__(self) -> None:
        method = str(self.method or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("route method is invalid")
        if (
            not isinstance(self.path, str)
            or not self.path.startswith("/api/v1/")
            or "?" in self.path
            or "#" in self.path
            or len(self.path.encode("utf-8")) > 512
        ):
            raise ValueError("route path must be a bounded /api/v1 path")
        parameters = []
        for segment in self.path.split("/")[1:]:
            if "{" not in segment and "}" not in segment:
                continue
            match = _PATH_PARAMETER.fullmatch(segment)
            if match is None:
                raise ValueError("route path parameter is invalid")
            parameters.append(match.group(1))
        if len(parameters) != len(set(parameters)):
            raise ValueError("route path parameters must be unique")
        object.__setattr__(self, "method", method)

    def as_dict(self) -> dict[str, str]:
        return {"method": self.method, "path": self.path}


@dataclass(frozen=True)
class ApplicationServiceRouteMatch:
    """One resolved service route and its raw path parameters."""

    capability_id: str
    parameters: Mapping[str, str]

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not _CAPABILITY_ID.fullmatch(
            self.capability_id
        ):
            raise ValueError("capability_id is invalid")
        if not isinstance(self.parameters, Mapping) or any(
            not isinstance(name, str)
            or _PATH_PARAMETER.fullmatch("{" + name + "}") is None
            or not isinstance(value, str)
            or not value
            for name, value in self.parameters.items()
        ):
            raise ValueError("route parameters are invalid")
        object.__setattr__(self, "parameters", MappingProxyType(dict(self.parameters)))


@dataclass(frozen=True)
class ApplicationServiceStreamEvent:
    """One bounded, ordered semantic event emitted by a streaming service."""

    sequence: int
    event_type: str
    data: Mapping[str, Any]

    def __post_init__(self) -> None:
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int) or self.sequence < 1:
            raise ValueError("stream event sequence must be positive")
        if not isinstance(self.event_type, str) or not _CAPABILITY_ID.fullmatch(
            self.event_type
        ):
            raise ValueError("stream event type is invalid")
        if not isinstance(self.data, Mapping):
            raise TypeError("stream event data must be an object")
        object.__setattr__(self, "data", _freeze_json_mapping(self.data))

    def as_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "event_type": self.event_type,
            "data": _clone_json(self.data),
        }


@dataclass(frozen=True)
class ApplicationServiceDefinition:
    """Stable discovery and enforcement definition for one capability."""

    capability_id: str
    summary: str
    routes: tuple[ApplicationServiceRoute, ...] = ()
    required_scopes: tuple[str, ...] = ()
    execution_boundaries: tuple[str, ...] = ("in_process",)
    operation_modes: tuple[str, ...] = ("immediate",)
    remote_policy: str = "authenticated"
    request_max_bytes: int = 1024 * 1024
    response_max_bytes: int = 16 * 1024 * 1024
    emits_events: bool = False
    supports_cancellation: bool = False
    supports_idempotency: bool = False
    supports_dry_run: bool = False
    api_version: str = APPLICATION_SERVICE_CATALOG_VERSION
    schema_version: int = APPLICATION_SERVICE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != APPLICATION_SERVICE_SCHEMA_VERSION:
            raise ValueError("application-service schema version is invalid")
        if not isinstance(self.capability_id, str) or not _CAPABILITY_ID.fullmatch(
            self.capability_id
        ):
            raise ValueError("capability_id is invalid")
        if not isinstance(self.api_version, str) or not _VERSION.fullmatch(
            self.api_version
        ):
            raise ValueError("api_version is invalid")
        if (
            not isinstance(self.summary, str)
            or not self.summary.strip()
            or len(self.summary.encode("utf-8")) > 512
        ):
            raise ValueError("summary must be non-empty and at most 512 bytes")
        boundaries = tuple(sorted(set(self.execution_boundaries)))
        if boundaries != self.execution_boundaries or not boundaries:
            raise ValueError("execution_boundaries must be unique, sorted, and non-empty")
        if any(value not in APPLICATION_SERVICE_BOUNDARIES for value in boundaries):
            raise ValueError("execution boundary is invalid")
        modes = tuple(sorted(set(self.operation_modes)))
        if modes != self.operation_modes or not modes:
            raise ValueError("operation_modes must be unique, sorted, and non-empty")
        if any(value not in APPLICATION_SERVICE_OPERATION_MODES for value in modes):
            raise ValueError("operation mode is invalid")
        if self.remote_policy not in APPLICATION_SERVICE_REMOTE_POLICIES:
            raise ValueError("remote_policy is invalid")
        _validate_size(
            self.request_max_bytes,
            "request_max_bytes",
            MAX_APPLICATION_SERVICE_REQUEST_BYTES,
        )
        _validate_size(
            self.response_max_bytes,
            "response_max_bytes",
            MAX_APPLICATION_SERVICE_RESPONSE_BYTES,
        )
        if not isinstance(self.emits_events, bool):
            raise TypeError("emits_events must be boolean")
        if not isinstance(self.supports_cancellation, bool):
            raise TypeError("supports_cancellation must be boolean")
        if not isinstance(self.supports_idempotency, bool):
            raise TypeError("supports_idempotency must be boolean")
        if not isinstance(self.supports_dry_run, bool):
            raise TypeError("supports_dry_run must be boolean")
        if len(self.required_scopes) > MAX_APPLICATION_SERVICE_SCOPES:
            raise ValueError("too many required scopes")
        scopes = tuple(sorted(set(self.required_scopes)))
        if scopes != self.required_scopes:
            raise ValueError("required scopes must be unique and sorted")
        if any(not isinstance(scope, str) or not _SCOPE_ID.fullmatch(scope) for scope in scopes):
            raise ValueError("required scope is invalid")
        routes = tuple(self.routes)
        if any(not isinstance(route, ApplicationServiceRoute) for route in routes):
            raise TypeError("routes must contain ApplicationServiceRoute values")
        if len({(route.method, route.path) for route in routes}) != len(routes):
            raise ValueError("routes must be unique")
        object.__setattr__(self, "routes", routes)
        object.__setattr__(self, "required_scopes", scopes)
        object.__setattr__(self, "summary", self.summary.strip())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "api_version": self.api_version,
            "capability_id": self.capability_id,
            "summary": self.summary,
            "routes": [route.as_dict() for route in self.routes],
            "required_scopes": list(self.required_scopes),
            "execution_boundaries": list(self.execution_boundaries),
            "operation_modes": list(self.operation_modes),
            "remote_policy": self.remote_policy,
            "request_max_bytes": self.request_max_bytes,
            "response_max_bytes": self.response_max_bytes,
            "emits_events": self.emits_events,
            "supports_cancellation": self.supports_cancellation,
            "supports_idempotency": self.supports_idempotency,
            "supports_dry_run": self.supports_dry_run,
        }


@dataclass(frozen=True)
class ApplicationCapabilityStatus:
    """Dynamic capability truth projected from existing runtime authorities."""

    capability_id: str
    availability: str
    lifecycle_state: str
    confidence_grade: str
    accepts_requests: bool
    reason: str | None = None
    build_id: str | None = None
    instance_ids: tuple[str, ...] = ()
    observed_at_unix_ns: int | None = None
    expires_at_unix_ns: int | None = None
    partial: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.capability_id, str) or not _CAPABILITY_ID.fullmatch(
            self.capability_id
        ):
            raise ValueError("capability_id is invalid")
        if self.availability not in APPLICATION_SERVICE_AVAILABILITY_STATES:
            raise ValueError("availability is invalid")
        if self.lifecycle_state not in APPLICATION_SERVICE_LIFECYCLE_STATES:
            raise ValueError("lifecycle_state is invalid")
        if self.confidence_grade not in APPLICATION_SERVICE_CONFIDENCE_GRADES:
            raise ValueError("confidence_grade is invalid")
        if not isinstance(self.accepts_requests, bool):
            raise TypeError("accepts_requests must be boolean")
        if self.availability == "unavailable" and self.accepts_requests:
            raise ValueError("unavailable capability cannot accept requests")
        if self.availability == "available" and not self.accepts_requests:
            raise ValueError("available capability must accept requests")
        if self.reason is not None and (
            not isinstance(self.reason, str)
            or not self.reason.strip()
            or len(self.reason.encode("utf-8")) > 1024
        ):
            raise ValueError("reason must be non-empty and at most 1024 bytes")
        if self.build_id is not None and (
            not isinstance(self.build_id, str)
            or not self.build_id
            or len(self.build_id.encode("utf-8")) > 256
        ):
            raise ValueError("build_id is invalid")
        instance_ids = tuple(sorted(set(self.instance_ids)))
        if instance_ids != self.instance_ids or len(instance_ids) > 256:
            raise ValueError("instance_ids must be unique, sorted, and bounded")
        for instance_id in instance_ids:
            if (
                not isinstance(instance_id, str)
                or not instance_id
                or len(instance_id.encode("utf-8")) > 256
            ):
                raise ValueError("instance_id is invalid")
        for name, value in (
            ("observed_at_unix_ns", self.observed_at_unix_ns),
            ("expires_at_unix_ns", self.expires_at_unix_ns),
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value <= 0
            ):
                raise ValueError(f"{name} is invalid")
        if (
            self.observed_at_unix_ns is not None
            and self.expires_at_unix_ns is not None
            and self.expires_at_unix_ns <= self.observed_at_unix_ns
        ):
            raise ValueError("status expiry must follow observation time")
        if not isinstance(self.partial, bool):
            raise TypeError("partial must be boolean")
        if self.reason is not None:
            object.__setattr__(self, "reason", self.reason.strip())

    def as_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "availability": self.availability,
            "lifecycle_state": self.lifecycle_state,
            "confidence_grade": self.confidence_grade,
            "accepts_requests": self.accepts_requests,
            "reason": self.reason,
            "build_id": self.build_id,
            "instance_ids": list(self.instance_ids),
            "observed_at_unix_ns": self.observed_at_unix_ns,
            "expires_at_unix_ns": self.expires_at_unix_ns,
            "partial": self.partial,
        }


@dataclass(frozen=True)
class ApplicationPrincipal:
    """Authenticated or internal caller identity supplied by a transport."""

    principal_id: str
    transport: str
    scopes: tuple[str, ...]
    authenticated: bool
    remote: bool

    def __post_init__(self) -> None:
        if (
            not isinstance(self.principal_id, str)
            or not self.principal_id
            or len(self.principal_id.encode("utf-8")) > 256
        ):
            raise ValueError("principal_id is invalid")
        if self.transport not in APPLICATION_SERVICE_TRANSPORTS:
            raise ValueError("transport is invalid")
        if not isinstance(self.authenticated, bool) or not isinstance(self.remote, bool):
            raise TypeError("authenticated and remote must be boolean")
        scopes = tuple(sorted(set(self.scopes)))
        if len(scopes) != len(self.scopes) or len(scopes) > MAX_APPLICATION_SERVICE_SCOPES:
            raise ValueError("scopes must be unique, sorted, and bounded")
        if any(not isinstance(scope, str) or not _SCOPE_ID.fullmatch(scope) for scope in scopes):
            raise ValueError("scope is invalid")
        if self.transport == "internal" and (self.remote or not self.authenticated):
            raise ValueError("internal principals must be trusted and local")
        object.__setattr__(self, "scopes", scopes)

    @classmethod
    def internal(
        cls, principal_id: str, scopes: Sequence[str]
    ) -> "ApplicationPrincipal":
        return cls(principal_id, "internal", tuple(sorted(set(scopes))), True, False)


class _ApplicationDeadlineSignal:
    def __init__(self, source: CancellationSignal | None, deadline_monotonic_ns: int) -> None:
        self.source, self.deadline_monotonic_ns = source, deadline_monotonic_ns

    def is_set(self) -> bool:
        return bool((self.source is not None and self.source.is_set())
                    or time.monotonic_ns() >= self.deadline_monotonic_ns)

    @property
    def deadline_unix_ns(self) -> int | None:
        # This service's own deadline uses a different clock. Only forward
        # explicitly declared enclosing Unix time to model feedback.
        return cancellation_deadline_unix_ns(self.source)

    @property
    def reason(self) -> str | None:
        if self.source is not None and self.source.is_set():
            return getattr(self.source, 'reason', None) or 'cancelled'
        return 'application_deadline' if time.monotonic_ns() >= self.deadline_monotonic_ns else None


@dataclass(frozen=True)
class ApplicationServiceContext:
    """Request-scoped context shared by every transport."""

    request_id: str
    principal: ApplicationPrincipal
    operation_id: str | None = None
    deadline_monotonic_ns: int | None = None
    cancel_event: threading.Event | None = field(default=None, compare=False, repr=False)
    # Host-only execution identity; never populated from an HTTP/tool payload.
    mediated_workload_id: str | None = None
    mediated_lease_id: str | None = None
    mediated_fencing_token: int | None = None
    coordination_action: str | None = None
    # Read-only host signals (task deadlines and composed stops) are distinct
    # from the mutable Event owned by an HTTP/CLI transport.
    cancel_signal: CancellationSignal | None = field(default=None, compare=False, repr=False)
    # Invoked by workspace command admission, not populated by public transports.
    admit_workspace_run: Callable[[], None] | None = field(default=None, compare=False, repr=False)
    # Internal provenance only; transports never populate this from request JSON.
    task_grant: Mapping[str, str] | None = None
    # Source309a: the argument names the calling mediated tool's schema offers; None for a free-form payload. Set by
    # the host's tool projection, so a service can tell what an older catalog never offered.
    tool_argument_names: frozenset | None = field(default=None, compare=False, repr=False)
    # Source338a (B6): the HTTP method the request declared (set by the page's transport). Logs read it to tell a
    # read-only request from a change; it grants and refuses nothing.
    request_method: str | None = field(default=None, compare=False)
    # Source342a (X3): the largest reply (compact JSON bytes, with the host's own fields) the calling tool can show its
    # model; set by the host's tool projection, None for every other transport. A service that can shorten its answer
    # fits it; it grants and refuses nothing.
    tool_result_bytes: int | None = field(default=None, compare=False)
    # imgtool1: the calling mediated tool's routing binding (MediatedToolContext.routing_binding), set by the host's tool
    # projection only. A service that asks AR's Full auto check about a further call of the same step (the workspace
    # image tool's submit) builds that call from it, as a job's tools do; it grants and refuses nothing by itself.
    routing_binding: Any = field(default=None, compare=False, repr=False)
    # STEP1-D (F1): True only when the mediated tool executor's own projection makes this call
    # (mediated_application_services.py, its service_context): the executor writes the counted harness.tool.failed row
    # for any refusal, so the registry's own refusal row passes it on. Host-only: no transport sets it, and it needs
    # the full mediated execution identity over the internal transport (checked below).
    mediated_tool_call: bool = field(default=False, compare=False)
    # Host-only approval of a settings save checked against a live originating message.
    permission_save_approver: str | None = field(default=None, compare=False)
    permission_message_live: Callable[[bool], bool] | None = field(default=None, compare=False, repr=False)
    local_ui_approved: bool = field(default=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.principal, ApplicationPrincipal):
            raise TypeError("principal must be an ApplicationPrincipal")
        if self.tool_result_bytes is not None and (type(self.tool_result_bytes) is not int
                                                   or self.tool_result_bytes < 4096):
            raise ValueError("tool_result_bytes is invalid")
        for name, value in (
            ("request_id", self.request_id),
            ("operation_id", self.operation_id),
            ("mediated_workload_id", self.mediated_workload_id),
            ("mediated_lease_id", self.mediated_lease_id),
        ):
            if value is not None and (
                not isinstance(value, str)
                or not value
                or len(value.encode("utf-8")) > 256
            ):
                raise ValueError(f"{name} is invalid")
        if self.task_grant is not None:
            if self.mediated_workload_id is None or self.principal.transport != "internal":
                raise ValueError("automatic task provenance requires internal mediated execution")
            from .mediated_tool_contracts import freeze_task_grant_reference
            object.__setattr__(self, "task_grant", freeze_task_grant_reference(self.task_grant))
        execution_fields = (self.mediated_workload_id, self.mediated_lease_id,
                            self.mediated_fencing_token)
        if self.coordination_action is not None and (
                self.coordination_action not in {"create", "create_workflow", "run_workflow", "control_workflow"}
                or self.mediated_workload_id is None
                or not self.principal.principal_id.startswith("capsule/")):
            raise ValueError("internal coordination lacks its owned capsule execution")
        if any(value is not None for value in execution_fields):
            if (any(value is None for value in execution_fields)
                    or self.operation_id is None
                    or self.principal.transport != "internal"
                    or type(self.mediated_fencing_token) is not int
                    or self.mediated_fencing_token < 1):
                raise ValueError("mediated execution identity is incomplete or untrusted")
        if self.mediated_tool_call is not False and (
                self.mediated_tool_call is not True or self.mediated_workload_id is None):
            raise ValueError("a mediated tool call needs the mediated execution identity")  # STEP1-D (F1)
        if self.deadline_monotonic_ns is not None and (
            isinstance(self.deadline_monotonic_ns, bool)
            or not isinstance(self.deadline_monotonic_ns, int)
            or self.deadline_monotonic_ns <= 0
        ):
            raise ValueError("deadline_monotonic_ns is invalid")
        if self.cancel_event is not None and not isinstance(
            self.cancel_event, threading.Event
        ):
            raise TypeError("cancel_event must be a threading.Event")
        if self.cancel_signal is not None and not callable(getattr(self.cancel_signal, "is_set", None)):
            raise TypeError("cancel_signal must implement is_set")
        if self.admit_workspace_run is not None and (
                not callable(self.admit_workspace_run) or self.mediated_workload_id is None):
            raise ValueError("workspace run admission requires an internal mediated execution")

    @property
    def effective_cancellation(self) -> CancellationSignal | None:
        signal = self._stop_signal()
        if self.deadline_monotonic_ns is not None:
            return _ApplicationDeadlineSignal(signal, self.deadline_monotonic_ns)
        return signal

    def _stop_signal(self) -> CancellationSignal | None:
        if self.cancel_signal is None:
            return self.cancel_event
        if self.cancel_event is None or self.cancel_event is self.cancel_signal:
            return self.cancel_signal
        return CombinedCancellationSignal(self.cancel_event, self.cancel_signal)

    def cancelled(self) -> bool:
        # Preserve the registry's distinct cancelled and deadline error codes.
        signal = self._stop_signal()
        return signal is not None and signal.is_set()

    def deadline_expired(self, *, now_ns: int | None = None) -> bool:
        return self.deadline_monotonic_ns is not None and (
            time.monotonic_ns() if now_ns is None else now_ns
        ) >= self.deadline_monotonic_ns


def approved_model_call(context: ApplicationServiceContext) -> bool:
    """parity-1: a model's own tool call, made by the mediated executor's projection after it was approved (the
    person's card, or what the orchestrator's permission level lets run), never a coordination call (those carry no
    card). Services that keep a page action for the local page accept this as well; a remote client never is one."""
    principal = getattr(context, "principal", None)
    return (isinstance(context, ApplicationServiceContext) and context.mediated_tool_call is True
            and context.coordination_action is None and principal is not None
            and principal.transport == "internal" and principal.principal_id.startswith("capsule/"))


@dataclass(frozen=True)
class ApplicationServiceResult:
    """Transport-neutral normalized application-service result."""

    request_id: str
    capability_id: str
    status: int
    result: Mapping[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    # ui1 (V1, V6): the registry's own audit row for this result, for the caller of THIS request only (never compared,
    # shown or sent): the code of the counted failure row it wrote or meant to write (None on success and on a quiet
    # end), and True only when the audit sink said that row is in the operation log.
    audit_failure: str | None = field(default=None, compare=False, repr=False)
    audit_written: bool | None = field(default=None, compare=False, repr=False)
    # chat1 (C3): when that row passed on a failure an inner row counts: the passed-on code and kind it wrote.
    audit_passed_on: Mapping[str, Any] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.request_id, str)
            or not self.request_id
            or len(self.request_id.encode("utf-8")) > 256
        ):
            raise ValueError("request_id is invalid")
        if (
            not isinstance(self.capability_id, str)
            or not _CAPABILITY_ID.fullmatch(self.capability_id)
        ):
            raise ValueError("capability_id is invalid")
        if isinstance(self.status, bool) or not isinstance(self.status, int):
            raise TypeError("status must be an integer")
        if not (100 <= self.status <= 599):
            raise ValueError("status is invalid")
        success = 200 <= self.status < 300
        if success != (self.error_code is None and self.error_message is None):
            raise ValueError("success and error fields are inconsistent")
        if success and self.result is None:
            raise ValueError("successful result is required")
        if not success and self.result is not None:
            raise ValueError("failed result must not include result data")
        if self.error_code is not None and not _CAPABILITY_ID.fullmatch(self.error_code):
            raise ValueError("error_code is invalid")
        if self.error_message is not None and len(self.error_message.encode("utf-8")) > 1024:
            raise ValueError("error_message is too large")
        if self.result is not None:
            frozen = _freeze_json_mapping(self.result)
            object.__setattr__(self, "result", frozen)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "request_id": self.request_id,
            "capability_id": self.capability_id,
            "ok": self.ok,
            "status": self.status,
        }
        if self.ok:
            value["result"] = _clone_json(self.result)
        else:
            value["error"] = {
                "code": self.error_code,
                "message": self.error_message,
            }
        return value


def _after_let_go(stop_reason, error, stop_raised, capability_id) -> dict:
    """ui1 (V6): on a host-owned stream (the work outlives its page), a real error after the receiver let go is
    answered as the stop (result unchanged), but the audit row carries it, counted: its code (else
    capability.stream_failed), its class, and that the receiver had gone. The registry's own stop error and a quiet
    code stay the quiet end. Other streams are cancelled by the disconnect: their later error is that cancellation."""
    if stop_reason != "disconnected" or error is stop_raised or capability_id not in HOST_OWNED_STREAMS:
        return {}
    if isinstance(error, ApplicationServiceError):
        if error.code in HOST_OWNED_QUIET_ENDS:
            return {}
        cause = error.diagnostic_cause if error.diagnostic_cause is not None else (error.__cause__ or error.__context__)
        return {"audit_code": error.code, "audit_status": error.status, "exception": cause or error,
                "receiver_gone": True, "failure_error": error}
    return {"audit_code": "capability.stream_failed", "audit_status": 500, "exception": error, "receiver_gone": True,
            "failure_error": error}


def _passed_on(error, event_type: str, code: str) -> dict:
    """chat1 (C3): the registry's audit row for an error whose failure an inner row already counts (failure_mark: a
    carried mark, or the same code): three plain event fields the audit sink turns into its pass-on; {} when the row
    counts. Never raises."""
    try:
        from .failure_mark import passing_on
        outcome = "failed" if event_type.endswith(".failed") else "rejected"
        marked = passing_on(error, event_type=event_type, outcome=outcome, details={"error_code": code})
        if marked.get("failure_passed_on") is True:
            return {"failure_passed_on": True, "passed_on_code": marked.get("passed_on_code"),
                    "passed_on_kind": marked.get("passed_on_kind")}
    except Exception:
        pass
    return {}


class ApplicationServiceError(RuntimeError):
    """Expected safe service rejection."""

    def __init__(self, code: str, message: str, *, status: int = 400,
                 diagnostic_cause: BaseException | None = None, next_step=None, stop=None) -> None:
        if not isinstance(code, str) or not _CAPABILITY_ID.fullmatch(code):
            raise ValueError("service error code is invalid")
        if not isinstance(message, str) or not message:
            raise ValueError("service error message is invalid")
        if isinstance(status, bool) or not isinstance(status, int) or not 400 <= status <= 599:
            raise ValueError("service error status is invalid")
        if diagnostic_cause is not None and not isinstance(diagnostic_cause, BaseException):
            raise TypeError('diagnostic_cause must be an exception or None')
        super().__init__(message)
        self.code = code
        # Bounded in bytes, as ApplicationServiceResult checks it; a cut multi-byte character is dropped.
        self.message = message.encode("utf-8", "replace")[:1024].decode("utf-8", "ignore")
        self.status = status
        # Internal only: transports retain the safe code/message. The audit
        # formatter records bounded frame metadata and omits exception text.
        self.diagnostic_cause = diagnostic_cause
        # Source243: typed facts for the host (the way forward, a stop the person must hear), never read from text.
        from .typed_failure_facts import next_step_fact, stop_fact
        self.next_step = next_step_fact(next_step)
        self.stop = stop_fact(stop)


@dataclass(frozen=True)
class _Registration:
    definition: ApplicationServiceDefinition
    handler: ApplicationServiceHandler | None = None
    status_provider: ApplicationServiceStatusProvider | None = None
    stream_handler: ApplicationServiceStreamHandler | None = None
    actions: frozenset[str] | None = None
    refusal_words: str | None = None


def _frame_file(name: str) -> str:
    """Fix round 1 (2): a frame's file from the package on (agent_rocko/...), else its base name; never the install
    path."""
    parts = str(name).replace("\\", "/").split("/")
    if "agent_rocko" in parts:
        at = len(parts) - 1 - parts[::-1].index("agent_rocko")
        return "/".join(parts[at:])
    return parts[-1]


def _exception_diagnostic(error: BaseException) -> dict[str, Any]:
    frames = deque(maxlen=24)
    frame_count = 0
    trace = error.__traceback__
    while trace is not None:
        frame_count += 1
        frames.append({"file": _frame_file(trace.tb_frame.f_code.co_filename),
                       "function": trace.tb_frame.f_code.co_name, "line": trace.tb_lineno})
        trace = trace.tb_next
    value = {"type": type(error).__name__, "frames": list(frames),
             "message_omitted": True, "truncated": frame_count > 24}
    errors = getattr(error, "errors", None)
    if isinstance(errors, (list, tuple)):  # imgfix6 (C): a compiler's refusal: how many errors, never their text.
        value["error_count"] = len(errors)
    cause = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    if cause is not None and cause is not error:
        value["cause_type"] = type(cause).__name__
    sqlite_code = getattr(error, 'sqlite_errorcode', None)
    if (isinstance(error, sqlite3.OperationalError) and type(sqlite_code) is int
            and sqlite_code & 255 in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}):
        value['sqlite_errorcode'] = sqlite_code
        # A failed COMMIT identifies the waiter, not the blocking reader. Only
        # rare typed contention captures peer locations: no SQL text, locals,
        # thread names or exception messages, and no persistent frame objects.
        snapshots = None
        try:
            peers = []
            current = threading.get_ident()
            snapshots = sys._current_frames()
            count = len(snapshots) - int(current in snapshots)
            for identity, frame in snapshots.items():
                if identity == current:
                    continue
                if len(peers) == 16:
                    break
                locations = []
                while frame is not None and len(locations) < 8:
                    locations.append({'file': _frame_file(frame.f_code.co_filename),
                        'function': frame.f_code.co_name, 'line': frame.f_lineno})
                    frame = frame.f_back
                peers.append({'thread_id': identity, 'frames': locations})
            value['other_threads'] = peers
            value['thread_snapshot_truncated'] = count > len(peers)
        except Exception:
            value['thread_snapshot_unavailable'] = True
        finally:
            if snapshots is not None:
                snapshots.clear()
            frame = None
    return value


class ApplicationMaintenanceClosed(RuntimeError):
    """Raised when an internal dispatch attempts to start after maintenance closed admission."""


class ApplicationServiceRegistry:
    """Explicit bounded application-service composition and invocation point."""

    def __init__(
        self,
        *,
        audit_sink: ApplicationServiceAuditSink | None = None,
    ) -> None:
        self._audit_sink = audit_sink
        self._registrations: dict[str, _Registration] = {}
        self._route_index: dict[tuple[str, str], str] = {}
        self._lock = threading.RLock()
        self._frozen = False

    def record_boundary_failure(self, request_id: str, error: BaseException) -> None:
        """Keep transport failures correlated without exposing exception prose."""
        if self._audit_sink is None:
            return
        try:
            self._audit_sink(MappingProxyType({
                "schema_version": APPLICATION_SERVICE_SCHEMA_VERSION,
                "event_type": "application.ingress.failed", "request_id": request_id,
                "error_code": "ingress.internal_error", "exception": _exception_diagnostic(error),
            }))
        except Exception:
            pass  # Failure reporting cannot replace the original response.

    @property
    def frozen(self) -> bool:
        with self._lock:
            return self._frozen

    def declare(self, definition: ApplicationServiceDefinition) -> None:
        """Declare one contract without pretending its runtime is available."""

        if not isinstance(definition, ApplicationServiceDefinition):
            raise TypeError("definition must be an ApplicationServiceDefinition")
        with self._lock:
            if self._frozen:
                raise RuntimeError("application-service registry is frozen")
            if definition.capability_id in self._registrations:
                raise ValueError("capability is already registered")
            if len(self._registrations) >= MAX_APPLICATION_SERVICE_CAPABILITIES:
                raise ValueError("application-service registry is full")
            collisions = [
                (route.method, route.path)
                for route in definition.routes
                if (route.method, route.path) in self._route_index
            ]
            if collisions:
                raise ValueError(f"application-service route collision: {collisions[0]}")
            self._registrations[definition.capability_id] = _Registration(definition)
            for route in definition.routes:
                self._route_index[(route.method, route.path)] = definition.capability_id

    def bind(
        self,
        capability_id: str,
        handler: ApplicationServiceHandler,
        status_provider: ApplicationServiceStatusProvider,
        stream_handler: ApplicationServiceStreamHandler | None = None,
        *,
        actions: frozenset[str] | None = None,
        refusal_words: str | None = None,
    ) -> None:
        """Bind a declared contract to behavior and current-state projection."""

        if not callable(handler):
            raise TypeError("handler must be callable")
        if not callable(status_provider):
            raise TypeError("status_provider must be callable")
        if stream_handler is not None and not callable(stream_handler):
            raise TypeError("stream_handler must be callable")
        _validate_actions(actions)
        _validate_refusal_words(refusal_words, actions)
        with self._lock:
            if self._frozen:
                raise RuntimeError("application-service registry is frozen")
            registration = self._registrations.get(capability_id)
            if registration is None:
                raise KeyError("application-service definition is not declared")
            if registration.handler is not None:
                raise ValueError("application service is already bound")
            self._registrations[capability_id] = _Registration(
                registration.definition,
                handler,
                status_provider,
                stream_handler,
                actions,
                refusal_words,
            )

    def register(
        self,
        definition: ApplicationServiceDefinition,
        handler: ApplicationServiceHandler,
        status_provider: ApplicationServiceStatusProvider,
        stream_handler: ApplicationServiceStreamHandler | None = None,
    ) -> None:
        """Declare and bind one service before the registry is published."""

        self.declare(definition)
        try:
            self.bind(
                definition.capability_id,
                handler,
                status_provider,
                stream_handler,
            )
        except Exception:
            with self._lock:
                self._registrations.pop(definition.capability_id, None)
                for route in definition.routes:
                    self._route_index.pop((route.method, route.path), None)
            raise

    def freeze(self) -> None:
        with self._lock:
            self._frozen = True

    def definition(self, capability_id: str) -> ApplicationServiceDefinition | None:
        with self._lock:
            registration = self._registrations.get(capability_id)
            return None if registration is None else registration.definition

    def supported_actions(self, capability_id: str) -> frozenset[str] | None:
        """The actions the bound service states it handles, or None when it states none."""
        with self._lock:
            registration = self._registrations.get(capability_id)
            return None if registration is None else registration.actions

    def refusal_words(self, capability_id: str) -> str | None:
        """sw27: the words the bound service's refusal of an action it does not take carries, or None."""
        with self._lock:
            registration = self._registrations.get(capability_id)
            return None if registration is None else registration.refusal_words

    def capability_for_route(self, method: str, path: str) -> str | None:
        with self._lock:
            return self._route_index.get((str(method or "").upper(), path))

    def resolve_route(
        self,
        method: str,
        path: str,
    ) -> ApplicationServiceRouteMatch | None:
        """Resolve one exact or single-segment-template public route."""

        normalized_method = str(method or "").upper()
        with self._lock:
            exact = self._route_index.get((normalized_method, path))
            registrations = tuple(self._registrations.values())
        if exact is not None:
            return ApplicationServiceRouteMatch(exact, {})
        matches = []
        for registration in registrations:
            for route in registration.definition.routes:
                if route.method != normalized_method or "{" not in route.path:
                    continue
                parameters = _match_route_path(route.path, path)
                if parameters is not None:
                    matches.append(
                        ApplicationServiceRouteMatch(
                            registration.definition.capability_id,
                            parameters,
                        )
                    )
        if len(matches) > 1:
            raise RuntimeError("application-service route resolution is ambiguous")
        return None if not matches else matches[0]

    def catalog(
        self,
        *,
        include_unavailable: bool = True,
        principal: ApplicationPrincipal | None = None,
    ) -> dict[str, Any]:
        if principal is not None and not isinstance(principal, ApplicationPrincipal):
            raise TypeError("principal must be an ApplicationPrincipal")
        with self._lock:
            registrations = tuple(self._registrations.values())
        entries = []
        for registration in sorted(
            registrations,
            key=lambda item: item.definition.capability_id,
        ):
            definition = registration.definition
            if principal is not None and not _principal_can_discover(
                principal,
                definition,
            ):
                continue
            status = self._status(registration)
            if not include_unavailable and not status.accepts_requests:
                continue
            entry = definition.as_dict()
            entry["status"] = status.as_dict()
            if principal is not None:
                entry["authorized"] = all(
                    scope in principal.scopes
                    for scope in definition.required_scopes
                )
            entries.append(entry)
        return {
            "schema_version": APPLICATION_SERVICE_SCHEMA_VERSION,
            "api_version": APPLICATION_SERVICE_CATALOG_VERSION,
            "capabilities": entries,
        }

    def begin_application_maintenance(self):
        """Close admission before testing for a quiescent restart boundary."""
        with self._lock:
            if getattr(self, '_active_invocations', 0):
                return False
            self._application_maintenance = True
            return True

    @contextmanager
    def internal_dispatch(self):
        with self._lock:
            if getattr(self, '_application_maintenance', False):
                raise ApplicationMaintenanceClosed()
            self._active_invocations = getattr(self, '_active_invocations', 0) + 1
        try:
            yield
        finally:
            with self._lock:
                self._active_invocations -= 1

    def end_application_maintenance(self):
        with self._lock:
            self._application_maintenance = False

    def _maintenance_invoke(self, capability_id, context, payload, invoke, *, audit_operation):
        with self._lock:
            allowed = ((capability_id == 'self_build.application_update' and payload.get('action') == 'status')
                       or capability_id == 'system.shutdown')
            if getattr(self, '_application_maintenance', False) and not allowed:
                return self._error(context, capability_id, 'application.restarting',
                    'Agent Rocko is applying a checked update and restarting. Please wait.',
                    503, time.monotonic_ns(), audit_operation=audit_operation)
            self._active_invocations = getattr(self, '_active_invocations', 0) + 1
        try:
            return invoke()
        finally:
            with self._lock:
                self._active_invocations -= 1

    def invoke(self, capability_id, context, payload):
        return self._maintenance_invoke(capability_id, context, payload,
            lambda: self._invoke(capability_id, context, payload), audit_operation="invoke")

    def stream(self, capability_id, context, payload, emit):
        return self._maintenance_invoke(capability_id, context, payload,
            lambda: self._stream(capability_id, context, payload, emit), audit_operation="stream")

    def _invoke(
        self,
        capability_id: str,
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> ApplicationServiceResult:
        started_ns = time.monotonic_ns()
        with self._lock:
            registration = self._registrations.get(capability_id)
        if registration is None:
            return self._error(
                context,
                capability_id,
                "capability.not_found",
                "Capability is not registered",
                404,
                started_ns,
            )
        definition = registration.definition
        status = self._status(registration)
        rejection = self._preflight(definition, status, context, payload)
        if rejection is not None:
            code, message, status = rejection
            return self._error(
                context, capability_id, code, message, status, started_ns
            )
        action = payload.get("action")
        routine_read = isinstance(action, str) and action in _ROUTINE_AUDIT_READ_ACTIONS.get(capability_id, ())
        audit_after = isinstance(action, str) and action in _AUDIT_AFTER_EFFECT_ACTIONS.get(capability_id, ())
        if not audit_after:
            self._audit("capability.invoke.started", definition, context, started_ns, routine_read=routine_read)
        try:
            if registration.handler is None:
                raise RuntimeError("application service is not bound")
            frozen_payload = _freeze_json_mapping(payload)
            # Audit delivery and payload preparation may have consumed the
            # request's remaining lifetime. Do not start effects after expiry.
            rejection = self._lifetime_rejection(context)
            if rejection is not None:
                code, message, response_status = rejection
                return self._error(
                    context, capability_id, code, message, response_status, started_ns
                )
            raw_result = registration.handler(context, frozen_payload)
            if not isinstance(raw_result, Mapping):
                raise TypeError("application-service handler returned a non-object")
            encoded = _json_bytes(raw_result)
            if len(encoded) > definition.response_max_bytes:
                return self._error(
                    context,
                    capability_id,
                    "capability.response_too_large",
                    "Capability response exceeded its configured limit",
                    502,
                    started_ns,
                )
            result = ApplicationServiceResult(
                context.request_id,
                capability_id,
                200,
                result=raw_result,
            )
        except ApplicationServiceError as exc:
            return self._error(
                context,
                capability_id,
                exc.code,
                exc.message,
                exc.status,
                started_ns,
                exception=(exc.diagnostic_cause if exc.diagnostic_cause is not None else
                           (exc.__cause__ or exc.__context__) if exc.status >= 500 else None),
                failure_error=exc,  # chat1 (C3)
            )
        except Exception as exc:
            return self._error(
                context,
                capability_id,
                "capability.internal_error",
                "Capability execution failed",
                500,
                started_ns,
                exception=exc,
                failure_error=exc,  # chat1 (C3)
            )
        if audit_after:
            self._audit("capability.invoke.started", definition, context, started_ns)
        self._audit("capability.invoke.completed", definition, context, started_ns, routine_read=routine_read)
        return result

    def preflight(
        self,
        capability_id: str,
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> ApplicationServiceResult | None:
        """Validate one invocation without running its bound handler.

        Native transports use this narrow entry point when the semantic body is
        streamed outside JSON.  It preserves the same availability, scope,
        cancellation, deadline, and request-size checks as ``invoke`` without
        fabricating a second authorization policy or buffering the payload.
        ``None`` means the invocation is admitted; a result is the exact
        normalized rejection that a regular invocation would return.
        """

        started_ns = time.monotonic_ns()
        with self._lock:
            registration = self._registrations.get(capability_id)
        if registration is None:
            return self._error(
                context,
                capability_id,
                "capability.not_found",
                "Capability is not registered",
                404,
                started_ns,
            )
        definition = registration.definition
        status = self._status(registration)
        rejection = self._preflight(definition, status, context, payload)
        if rejection is None:
            return None
        code, message, response_status = rejection
        return self._error(
            context,
            capability_id,
            code,
            message,
            response_status,
            started_ns,
        )

    def _stream(
        self,
        capability_id: str,
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: ApplicationServiceStreamEmitter,
    ) -> ApplicationServiceResult:
        """Invoke one explicitly bound ordered stream through common preflight."""

        started_ns = time.monotonic_ns()
        if not callable(emit):
            raise TypeError("emit must be callable")
        with self._lock:
            registration = self._registrations.get(capability_id)
        if registration is None:
            return self._error(
                context,
                capability_id,
                "capability.not_found",
                "Capability is not registered",
                404,
                started_ns,
            )
        definition = registration.definition
        status = self._status(registration)
        rejection = self._preflight(definition, status, context, payload)
        if rejection is not None:
            code, message, response_status = rejection
            return self._error(
                context,
                capability_id,
                code,
                message,
                response_status,
                started_ns,
                audit_operation="stream",
            )
        if "streaming" not in definition.operation_modes:
            return self._error(
                context,
                capability_id,
                "capability.streaming_unsupported",
                "Capability does not support streaming",
                405,
                started_ns,
                audit_operation="stream",
            )
        if registration.stream_handler is None:
            return self._error(
                context,
                capability_id,
                "capability.streaming_unavailable",
                "Capability streaming is not currently available",
                503,
                started_ns,
                audit_operation="stream",
            )
        self._audit("capability.stream.started", definition, context, started_ns)
        last_sequence = 0
        event_count = 0
        transferred = 0
        stop_reason: str | None = None
        stop_raised: ApplicationServiceError | None = None  # ui1 (V6): the registry's own stop error, as raised.

        def stream_stop_error(reason: str) -> ApplicationServiceError:
            code, message, response_status = {
                "cancelled": (
                    "capability.cancelled",
                    "Capability request was cancelled",
                    409,
                ),
                "deadline": (
                    "capability.deadline_exceeded",
                    "Capability deadline expired",
                    408,
                ),
                "disconnected": (
                    "capability.stream_disconnected",
                    "Capability stream receiver disconnected",
                    409,
                ),
            }[reason]
            return ApplicationServiceError(code, message, status=response_status)

        def bounded_emit(event: ApplicationServiceStreamEvent) -> bool:
            nonlocal last_sequence, event_count, transferred, stop_reason
            # A rejected delivery is terminal. Later cleanup/progress events must
            # not turn a disconnect, cancellation or deadline into a sequence fault.
            if stop_reason is not None:
                return False
            if not isinstance(event, ApplicationServiceStreamEvent):
                raise TypeError("stream handler emitted an invalid event")
            if context.cancelled():
                stop_reason = "cancelled"
                return False
            if context.deadline_expired():
                stop_reason = "deadline"
                return False
            if event.sequence != last_sequence + 1:
                raise ValueError("stream event sequence is not contiguous")
            encoded = _json_bytes(event.as_dict())
            event_count += 1
            transferred += len(encoded)
            if (
                event_count > MAX_APPLICATION_SERVICE_STREAM_EVENTS
                or transferred > definition.response_max_bytes
            ):
                raise ValueError("stream exceeded its configured bound")
            accepted = emit(event)
            if not isinstance(accepted, bool):
                raise TypeError("stream emitter must return boolean")
            if accepted:
                last_sequence = event.sequence
            else:
                stop_reason = "disconnected"
            return accepted

        try:
            frozen_payload = _freeze_json_mapping(payload)
            rejection = self._lifetime_rejection(context)
            if rejection is not None:
                code, message, response_status = rejection
                return self._error(
                    context, capability_id, code, message, response_status, started_ns,
                    audit_operation="stream",
                )
            raw_result = registration.stream_handler(
                context,
                frozen_payload,
                bounded_emit,
            )
            if not isinstance(raw_result, Mapping):
                raise TypeError("stream handler returned a non-object")
            if stop_reason is not None:
                stop_raised = stream_stop_error(stop_reason)
                raise stop_raised
            encoded_result = _json_bytes(raw_result)
            if transferred + len(encoded_result) > definition.response_max_bytes:
                raise ValueError("stream result exceeded its configured bound")
            result = ApplicationServiceResult(
                context.request_id,
                capability_id,
                200,
                result=raw_result,
            )
        except ApplicationServiceError as exc:
            if stop_reason is not None:
                stopped = stream_stop_error(stop_reason)
                return self._error(
                    context,
                    capability_id,
                    stopped.code,
                    stopped.message,
                    stopped.status,
                    started_ns,
                    audit_operation="stream",
                    **_after_let_go(stop_reason, exc, stop_raised, capability_id),
                )
            return self._error(
                context,
                capability_id,
                exc.code,
                exc.message,
                exc.status,
                started_ns,
                audit_operation="stream",
                exception=(exc.diagnostic_cause if exc.diagnostic_cause is not None else
                           (exc.__cause__ or exc.__context__) if exc.status >= 500 else None),
                failure_error=exc,  # chat1 (C3)
            )
        except Exception as error:
            if stop_reason is not None:
                exc = stream_stop_error(stop_reason)
                return self._error(
                    context,
                    capability_id,
                    exc.code,
                    exc.message,
                    exc.status,
                    started_ns,
                    audit_operation="stream",
                    **_after_let_go(stop_reason, error, stop_raised, capability_id),
                )
            return self._error(
                context,
                capability_id,
                "capability.stream_failed",
                "Capability stream failed",
                500,
                started_ns,
                audit_operation="stream",
                exception=error,
                failure_error=error,  # chat1 (C3)
            )
        self._audit("capability.stream.completed", definition, context, started_ns)
        return result

    def _preflight(
        self,
        definition: ApplicationServiceDefinition,
        capability_status: ApplicationCapabilityStatus,
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> tuple[str, str, int] | None:
        if not isinstance(context, ApplicationServiceContext):
            raise TypeError("context must be an ApplicationServiceContext")
        if not isinstance(payload, Mapping):
            return "capability.invalid_request", "Capability payload must be an object", 400
        if not capability_status.accepts_requests:
            return (
                "capability.unavailable",
                capability_status.reason or "Capability is not currently available",
                503,
            )
        rejection = self._lifetime_rejection(context)
        if rejection is not None:
            return rejection
        principal = context.principal
        if principal.remote and definition.remote_policy == "disabled":
            return "capability.remote_disabled", "Capability is not remotely available", 403
        if definition.remote_policy == "authenticated" and not principal.authenticated:
            return "capability.authentication_required", "Authentication is required", 401
        missing = tuple(
            scope for scope in definition.required_scopes if scope not in principal.scopes
        )
        if missing:
            return "capability.forbidden", "Caller lacks a required capability scope", 403
        try:
            size = len(_json_bytes(payload))
        except (TypeError, ValueError, OverflowError):
            return "capability.invalid_request", "Capability payload is not valid JSON", 400
        if size > definition.request_max_bytes:
            return "capability.request_too_large", "Capability payload exceeded its configured limit", 413
        return None

    @staticmethod
    def _lifetime_rejection(
        context: ApplicationServiceContext,
    ) -> tuple[str, str, int] | None:
        if context.cancelled():
            return "capability.cancelled", "Capability request was cancelled", 409
        if context.deadline_expired():
            return "capability.deadline_exceeded", "Capability deadline expired", 408
        return None

    def _status(self, registration: _Registration) -> ApplicationCapabilityStatus:
        capability_id = registration.definition.capability_id
        if registration.handler is None or registration.status_provider is None:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "not_installed",
                "deferred",
                False,
                reason="Capability contract is declared but has no runtime binding",
            )
        try:
            status = registration.status_provider()
        except Exception:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "unknown",
                "unqualified",
                False,
                reason="Capability status could not be observed",
            )
        if not isinstance(status, ApplicationCapabilityStatus):
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "unknown",
                "unqualified",
                False,
                reason="Capability status provider returned an invalid contract",
            )
        if status.capability_id != capability_id:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "unknown",
                "unqualified",
                False,
                reason="Capability status identity did not match the service contract",
            )
        if (
            status.expires_at_unix_ns is not None
            and time.time_ns() >= status.expires_at_unix_ns
        ):
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "unknown",
                "unqualified",
                False,
                reason="Capability status is stale",
                build_id=status.build_id,
                instance_ids=status.instance_ids,
                observed_at_unix_ns=status.observed_at_unix_ns,
                expires_at_unix_ns=status.expires_at_unix_ns,
                partial=True,
            )
        return status

    def _error(
        self,
        context: ApplicationServiceContext,
        capability_id: str,
        code: str,
        message: str,
        status: int,
        started_ns: int,
        *,
        audit_operation: str = "invoke",
        exception: BaseException | None = None,
        audit_code: str | None = None,
        audit_status: int | None = None,
        receiver_gone: bool = False,
        failure_error: BaseException | None = None,
    ) -> ApplicationServiceResult:
        if audit_operation not in {"invoke", "stream"}:
            raise ValueError("application-service audit operation is invalid")
        definition = self.definition(capability_id)
        audit_failure, written, passed = None, False, None
        if definition is not None:
            # ui1 (V6): the audit may name a different failure than the result (a real error after the receiver let go).
            audited_code = code if audit_code is None else audit_code
            audited_status = status if audit_status is None else audit_status
            released = quiet_answer(capability_id, audited_code)
            audit_failure = None if released else audited_code
            if failure_error is not None and not released:  # chat1 (C3)
                passed = _passed_on(failure_error, f"capability.{audit_operation}." + (
                    "rejected" if audited_status < 500 else "failed"), audited_code) or None
            written = self._audit(
                (
                    f"capability.{audit_operation}.completed"
                    if released
                    else f"capability.{audit_operation}.rejected"
                    if audited_status < 500
                    else f"capability.{audit_operation}.failed"
                ),
                definition,
                context,
                started_ns,
                error_code=audited_code,
                # L5: a not-ready answer is no failure, so its row carries no exception diagnostic.
                exception=None if (audited_code in QUIET_MAINTENANCE_ANSWERS
                                   or audited_code in NOT_READY_ANSWERS.get(capability_id, ())) else exception,
                http_status=audited_status,
                receiver_gone=receiver_gone,
                passed_on=passed,
            )
        return ApplicationServiceResult(
            context.request_id,
            capability_id,
            status,
            error_code=code,
            error_message=message,
            audit_failure=audit_failure,
            audit_written=written,
            audit_passed_on=passed,
        )

    def _audit(
        self,
        event_type: str,
        definition: ApplicationServiceDefinition,
        context: ApplicationServiceContext,
        started_ns: int,
        *,
        error_code: str | None = None,
        routine_read: bool = False,
        exception: BaseException | None = None,
        http_status: int | None = None,
        receiver_gone: bool = False,
        passed_on: Mapping[str, Any] | None = None,
    ) -> bool:
        """ui1 (V1): True only when the sink said its row is in the operation log (it returned True)."""
        if self._audit_sink is None:
            return False
        event: dict[str, Any] = {
            "schema_version": APPLICATION_SERVICE_SCHEMA_VERSION,
            "event_type": event_type,
            "capability_id": definition.capability_id,
            "request_id": context.request_id,
            "operation_id": context.operation_id,
            "principal_id": context.principal.principal_id,
            "transport": context.principal.transport,
            "remote": context.principal.remote,
            "elapsed_ms": max(0, (time.monotonic_ns() - started_ns) // 1_000_000),
        }
        if error_code is not None:
            event["error_code"] = error_code
        if exception is not None:
            event["exception"] = _exception_diagnostic(exception)
        if routine_read:
            # Do not copy arbitrary action strings or payload data into logs.
            event["routine_read"] = True
        if receiver_gone is True:
            event["receiver_gone"] = True  # ui1 (V6): this failure came after the receiver had let go.
        if passed_on:
            event.update(passed_on)  # chat1 (C3): the sink writes it as this row's pass-on.
        if context.request_method in _AUDITED_METHODS:
            event["request_method"] = context.request_method  # Source338a (B6): the request's declared method.
        if context.mediated_tool_call is True:
            event["mediated_tool_call"] = True  # STEP1-D (F1): from the context only, never from the request.
            if type(http_status) is int:
                event["http_status"] = http_status  # STEP1-D (F10): for the passed-on kind (the executor's rule).
        try:
            return self._audit_sink(MappingProxyType(event)) is True
        except Exception:
            # Audit delivery must never manufacture invocation success/failure.
            # Durable production sinks own their own diagnostic fallback.
            return False


def _default_application_service_catalog_path() -> Path:
    relative = Path("agent_rocko_config") / "product" / "application-services.json"
    candidates = (
        _SOURCE_CATALOG_PATH,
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
    suffix = "agent_rocko_config/product/application-services.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file():
                return candidate
    return _SOURCE_CATALOG_PATH


DEFAULT_APPLICATION_SERVICE_CATALOG_PATH = (
    _default_application_service_catalog_path()
)


def load_application_service_catalog(
    path: str | Path | None = None,
) -> tuple[ApplicationServiceDefinition, ...]:
    """Load the strict bounded static service-contract catalog."""

    selected = (
        Path(path) if path is not None else DEFAULT_APPLICATION_SERVICE_CATALOG_PATH
    )
    try:
        value = read_bounded_json(
            selected,
            max_bytes=MAX_APPLICATION_SERVICE_CATALOG_BYTES,
        )
    except (BoundedJsonError, OSError, UnicodeError, ValueError) as exc:
        raise ApplicationServiceCatalogError(
            "application-service catalog could not be read"
        ) from exc
    root = _strict_catalog_object(
        value,
        frozenset({"schema_version", "api_version", "product_id", "capabilities"}),
        "catalog",
    )
    if root["schema_version"] != APPLICATION_SERVICE_MANIFEST_SCHEMA_VERSION:
        raise ApplicationServiceCatalogError("catalog schema_version is unsupported")
    if root["api_version"] != APPLICATION_SERVICE_CATALOG_VERSION:
        raise ApplicationServiceCatalogError("catalog api_version is unsupported")
    if root["product_id"] != "agent-rocko":
        raise ApplicationServiceCatalogError("catalog product_id is invalid")
    entries = root["capabilities"]
    if not isinstance(entries, list):
        raise ApplicationServiceCatalogError("catalog capabilities must be an array")
    if not entries or len(entries) > MAX_APPLICATION_SERVICE_CAPABILITIES:
        raise ApplicationServiceCatalogError("catalog capability count is invalid")
    definitions = tuple(
        _application_service_definition_from_value(entry, index)
        for index, entry in enumerate(entries)
    )
    identities = tuple(item.capability_id for item in definitions)
    if len(identities) != len(set(identities)):
        raise ApplicationServiceCatalogError("catalog capability identities must be unique")
    routes = tuple(
        (route.method, route.path)
        for definition in definitions
        for route in definition.routes
    )
    if len(routes) != len(set(routes)):
        raise ApplicationServiceCatalogError("catalog public routes must be unique")
    return tuple(sorted(definitions, key=lambda item: item.capability_id))


def declare_application_service_catalog(
    registry: ApplicationServiceRegistry,
    definitions: Sequence[ApplicationServiceDefinition] | None = None,
) -> tuple[ApplicationServiceDefinition, ...]:
    """Declare every static product contract without creating runtime truth."""

    if not isinstance(registry, ApplicationServiceRegistry):
        raise TypeError("registry must be an ApplicationServiceRegistry")
    selected = (
        load_application_service_catalog()
        if definitions is None
        else tuple(definitions)
    )
    for definition in selected:
        registry.declare(definition)
    return selected


def build_application_service_registry(
    bindings: Sequence[ApplicationServiceBinding] = (),
    *,
    audit_sink: ApplicationServiceAuditSink | None = None,
    definitions: Sequence[ApplicationServiceDefinition] | None = None,
    freeze: bool = True,
) -> ApplicationServiceRegistry:
    """Build the full static catalog with only explicitly supplied runtimes."""

    registry = ApplicationServiceRegistry(audit_sink=audit_sink)
    declared = declare_application_service_catalog(registry, definitions)
    declared_ids = {definition.capability_id for definition in declared}
    selected = tuple(bindings)
    if any(not isinstance(binding, ApplicationServiceBinding) for binding in selected):
        raise TypeError("bindings must contain ApplicationServiceBinding values")
    identities = tuple(binding.capability_id for binding in selected)
    if len(identities) != len(set(identities)):
        raise ValueError("application-service bindings must be unique")
    if "capabilities.discover" in identities:
        raise ValueError("capabilities.discover is owned by the registry composition")
    unknown = sorted(set(identities) - declared_ids)
    if unknown:
        raise KeyError(f"application-service binding is not declared: {unknown[0]}")
    for binding in selected:
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
            actions=binding.actions,
            refusal_words=binding.refusal_words,
        )

    def discover(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        # The whole catalog (every definition, its status and authorization) outgrew a model's 64 KiB tool result.
        # A model caller gets short rows and pages (models.catalog's way); HTTP and first-party callers that send no
        # bound field get the whole catalog exactly as before.
        from .model_read_bounds import MODEL_READ_BOUNDS, bounded_read, take_bound_fields
        payload, request = take_bound_fields(payload)
        include_unavailable = payload.get("include_unavailable", True)
        if not isinstance(include_unavailable, bool) or set(payload) - {
            "include_unavailable"
        }:
            raise ApplicationServiceError(
                "capability.invalid_request",
                "Discovery accepts only boolean include_unavailable",
            )
        answer = registry.catalog(
            include_unavailable=include_unavailable,
            principal=context.principal,
        )
        try:
            return bounded_read(
                MODEL_READ_BOUNDS[("capabilities.discover", None)], answer, request,
                model_read=(context.mediated_workload_id is not None
                            or context.principal.principal_id.startswith("capsule/")))
        except LookupError as exc:
            raise ApplicationServiceError("capability.item_not_found", str(exc), status=404) from None
        except ValueError as exc:
            raise ApplicationServiceError("capability.invalid_request", str(exc), status=400) from None

    registry.bind(
        "capabilities.discover",
        discover,
        lambda: ApplicationCapabilityStatus(
            "capabilities.discover",
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Transport-neutral discovery is ready; authenticated remote "
                "socket publication is qualified separately"
            ),
        ),
    )
    if freeze:
        registry.freeze()
    return registry


def _application_service_definition_from_value(
    value: Any,
    index: int,
) -> ApplicationServiceDefinition:
    path = f"catalog capabilities[{index}]"
    fields = _strict_catalog_object(value, _DEFINITION_FIELDS, path)
    routes = fields["routes"]
    if not isinstance(routes, list):
        raise ApplicationServiceCatalogError(f"{path}.routes must be an array")
    if len(routes) > 64:
        raise ApplicationServiceCatalogError(f"{path}.routes is too large")
    parsed_routes = []
    for route_index, route in enumerate(routes):
        route_fields = _strict_catalog_object(
            route,
            frozenset({"method", "path"}),
            f"{path}.routes[{route_index}]",
        )
        try:
            parsed_routes.append(
                ApplicationServiceRoute(route_fields["method"], route_fields["path"])
            )
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceCatalogError(
                f"{path}.routes[{route_index}] is invalid"
            ) from exc
    try:
        return ApplicationServiceDefinition(
            capability_id=fields["capability_id"],
            summary=fields["summary"],
            routes=tuple(parsed_routes),
            required_scopes=_catalog_string_tuple(
                fields["required_scopes"], f"{path}.required_scopes"
            ),
            execution_boundaries=_catalog_string_tuple(
                fields["execution_boundaries"], f"{path}.execution_boundaries"
            ),
            operation_modes=_catalog_string_tuple(
                fields["operation_modes"], f"{path}.operation_modes"
            ),
            remote_policy=fields["remote_policy"],
            request_max_bytes=fields["request_max_bytes"],
            response_max_bytes=fields["response_max_bytes"],
            emits_events=fields["emits_events"],
            supports_cancellation=fields["supports_cancellation"],
            supports_idempotency=fields["supports_idempotency"],
            supports_dry_run=fields["supports_dry_run"],
            api_version=fields["api_version"],
            schema_version=fields["schema_version"],
        )
    except (TypeError, ValueError) as exc:
        raise ApplicationServiceCatalogError(f"{path} is invalid") from exc


def _strict_catalog_object(
    value: Any,
    fields: frozenset[str],
    path: str,
) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ApplicationServiceCatalogError(f"{path} must be an object")
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields)
    if missing:
        raise ApplicationServiceCatalogError(f"{path} is missing {missing[0]!r}")
    if unknown:
        raise ApplicationServiceCatalogError(
            f"{path} has unknown field {unknown[0]!r}"
        )
    return value


def _catalog_string_tuple(value: Any, path: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ApplicationServiceCatalogError(f"{path} must be a string array")
    return tuple(value)


def _principal_can_discover(
    principal: ApplicationPrincipal,
    definition: ApplicationServiceDefinition,
) -> bool:
    if definition.remote_policy == "authenticated" and not principal.authenticated:
        return False
    if principal.remote and definition.remote_policy == "disabled":
        return False
    return True


def _match_route_path(template: str, path: str) -> dict[str, str] | None:
    template_parts = template.split("/")
    path_parts = path.split("/")
    if len(template_parts) != len(path_parts):
        return None
    parameters: dict[str, str] = {}
    for expected, observed in zip(template_parts, path_parts, strict=True):
        parameter = _PATH_PARAMETER.fullmatch(expected)
        if parameter is None:
            if expected != observed:
                return None
            continue
        if not observed:
            return None
        parameters[parameter.group(1)] = observed
    return parameters


def _validate_size(value: int, name: str, maximum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if not 1 <= value <= maximum:
        raise ValueError(f"{name} must be between 1 and {maximum}")


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _freeze_json_mapping(value: Mapping[str, Any]) -> Mapping[str, Any]:
    cloned = _clone_json(value)
    if not isinstance(cloned, dict):
        raise TypeError("JSON payload must be an object")
    return _freeze_json(cloned)


def _freeze_json(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_json(item) for item in value)
    return value


def _clone_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _clone_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_clone_json(item) for item in value]
    return value


__all__ = [
    "APPLICATION_SERVICE_AVAILABILITY_STATES",
    "APPLICATION_SERVICE_BOUNDARIES",
    "APPLICATION_SERVICE_CATALOG_VERSION",
    "APPLICATION_SERVICE_CONFIDENCE_GRADES",
    "APPLICATION_SERVICE_LIFECYCLE_STATES",
    "APPLICATION_SERVICE_MANIFEST_SCHEMA_VERSION",
    "APPLICATION_SERVICE_OPERATION_MODES",
    "APPLICATION_SERVICE_REMOTE_POLICIES",
    "APPLICATION_SERVICE_SCHEMA_VERSION",
    "APPLICATION_SERVICE_TRANSPORTS",
    "MAX_APPLICATION_SERVICE_CAPABILITIES",
    "MAX_APPLICATION_SERVICE_CATALOG_BYTES",
    "MAX_APPLICATION_SERVICE_REQUEST_BYTES",
    "MAX_APPLICATION_SERVICE_RESPONSE_BYTES",
    "MAX_APPLICATION_SERVICE_STREAM_EVENTS",
    "ApplicationCapabilityStatus",
    "ApplicationServiceBinding",
    "ApplicationPrincipal",
    "ApplicationServiceContext",
    "ApplicationServiceDefinition",
    "ApplicationServiceError",
    "ApplicationServiceRegistry",
    "ApplicationServiceResult",
    "ApplicationServiceRoute",
    "ApplicationServiceRouteMatch",
    "ApplicationServiceStreamEmitter",
    "ApplicationServiceStreamEvent",
    "ApplicationServiceStreamHandler",
    "ApplicationServiceCatalogError",
    "DEFAULT_APPLICATION_SERVICE_CATALOG_PATH",
    "declare_application_service_catalog",
    "build_application_service_registry",
    "load_application_service_catalog",
]
