"""Transport-neutral bounded JSON RPC and SDK for canonical H3 authorities."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .durable_agent_graph import DurableAgentGraphAuthority
from .durable_operation_graph import DurableOperationGraphAuthority
from .harness_event_store import HarnessEventStore
from .historical_archive import (
    HistoricalArchiveIndex,
    HistoricalRecallAuthority,
)
from .implementation_graph import ImplementationGraphIndex
from .mediated_tool_control import MediatedToolControlAuthority


HEADLESS_HARNESS_SCHEMA_VERSION = 1
MAX_HEADLESS_REQUEST_BYTES = 64 * 1024
MAX_HEADLESS_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_HEADLESS_EVENT_PAGE = 1_000
HEADLESS_METHODS = (
    "agent_graph.list",
    "agent_graph.get",
    "operation.get",
    "operation.pause",
    "operation.resume",
    "operation.cancel",
    "operation.steer",
    "operation.attach",
    "operation.detach",
    "tool.catalog",
    "tool.pending",
    "tool.status",
    "tool.approve",
    "implementation.search",
    "implementation.describe",
    "implementation.capability",
    "implementation.status",
    "history.search",
    "history.recall",
    "history.status",
    "events.page",
)

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _ids(value: Any, field: str, *, maximum: int = 10_000) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > maximum:
        raise ValueError(f"{field} exceeds its item limit")
    if len(set(result)) != len(result):
        raise ValueError(f"{field} must contain unique values")
    return result


def _strict(value: Any, field: str, expected: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [name for name in expected if name not in value]
    unexpected = sorted(key for key in value if key not in expected)
    if missing or unexpected:
        raise ValueError(
            f"{field} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {name: value[name] for name in expected}


def _canonical_json(value: Mapping[str, Any], *, maximum: int) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > maximum:
        raise ValueError("headless JSON exceeds its byte limit")
    return encoded


@dataclass(frozen=True)
class HeadlessCallerAuthority:
    caller_id: str
    allowed_methods: tuple[str, ...]
    visible_capsule_ids: tuple[str, ...]
    readable_operation_ids: tuple[str, ...]
    controllable_operation_ids: tuple[str, ...]
    readable_stream_ids: tuple[str, ...]
    historical_query_allowed: bool
    implementation_query_allowed: bool

    def __post_init__(self) -> None:
        _identifier(self.caller_id, "caller_id")
        methods = _ids(self.allowed_methods, "allowed_method", maximum=len(HEADLESS_METHODS))
        unknown = sorted(set(methods) - set(HEADLESS_METHODS))
        if unknown:
            raise ValueError(f"allowed_methods contains unsupported method: {unknown[0]}")
        object.__setattr__(self, "allowed_methods", methods)
        for field in (
            "visible_capsule_ids",
            "readable_operation_ids",
            "controllable_operation_ids",
            "readable_stream_ids",
        ):
            object.__setattr__(self, field, _ids(getattr(self, field), field))
        if not set(self.controllable_operation_ids) <= set(self.readable_operation_ids):
            raise ValueError("controllable operations must also be readable")
        for field in ("historical_query_allowed", "implementation_query_allowed"):
            if not isinstance(getattr(self, field), bool):
                raise TypeError(f"{field} must be a boolean")

    def allows(self, method: str) -> bool:
        return method in self.allowed_methods


@dataclass(frozen=True)
class HeadlessHarnessRequest:
    schema_version: int
    request_id: str
    caller_id: str
    method: str
    params: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.schema_version != HEADLESS_HARNESS_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.request_id, "request_id")
        _identifier(self.caller_id, "caller_id")
        if self.method not in HEADLESS_METHODS:
            raise ValueError("headless method is unsupported")
        if not isinstance(self.params, Mapping) or any(
            not isinstance(key, str) for key in self.params
        ):
            raise TypeError("params must be an object with string keys")
        object.__setattr__(self, "params", dict(self.params))
        self.to_json()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "caller_id": self.caller_id,
            "method": self.method,
            "params": dict(self.params),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict(), maximum=MAX_HEADLESS_REQUEST_BYTES)

    @classmethod
    def from_dict(cls, value: Any) -> "HeadlessHarnessRequest":
        return cls(**_strict(value, "request", tuple(cls.__dataclass_fields__)))

    @classmethod
    def from_json(cls, value: bytes | str) -> "HeadlessHarnessRequest":
        return cls.from_dict(
            loads_bounded_json(value, max_bytes=MAX_HEADLESS_REQUEST_BYTES)
        )


@dataclass(frozen=True)
class HeadlessHarnessResponse:
    schema_version: int
    request_id: str
    ok: bool
    result: Any
    error_code: str | None
    error_message: str | None

    def __post_init__(self) -> None:
        if self.schema_version != HEADLESS_HARNESS_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.request_id, "request_id")
        if not isinstance(self.ok, bool):
            raise TypeError("ok must be a boolean")
        if self.ok:
            if self.error_code is not None or self.error_message is not None:
                raise ValueError("successful response cannot contain an error")
        else:
            _identifier(self.error_code, "error_code")
            if not isinstance(self.error_message, str) or not self.error_message:
                raise ValueError("failed response requires an error message")
            if len(self.error_message.encode("utf-8")) > 1_024:
                raise ValueError("error_message exceeds its byte limit")
            if self.result is not None:
                raise ValueError("failed response result must be null")
        self.to_json()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "ok": self.ok,
            "result": self.result,
            "error_code": self.error_code,
            "error_message": self.error_message,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict(), maximum=MAX_HEADLESS_RESPONSE_BYTES)

    @classmethod
    def from_dict(cls, value: Any) -> "HeadlessHarnessResponse":
        return cls(**_strict(value, "response", tuple(cls.__dataclass_fields__)))

    @classmethod
    def from_json(cls, value: bytes | str) -> "HeadlessHarnessResponse":
        return cls.from_dict(
            loads_bounded_json(value, max_bytes=MAX_HEADLESS_RESPONSE_BYTES)
        )


class AgentRockoHeadlessApi:
    """Explicit method dispatcher; transports remain projections, not authorities."""

    def __init__(
        self,
        *,
        authority: HeadlessCallerAuthority,
        event_store: HarnessEventStore,
        agent_graph: DurableAgentGraphAuthority,
        operations: Mapping[str, DurableOperationGraphAuthority] | None = None,
        tool_controls: Mapping[str, MediatedToolControlAuthority] | None = None,
        implementation_graph: ImplementationGraphIndex | None = None,
        historical_archive: HistoricalArchiveIndex | None = None,
        authority_resolver: Callable[[], HeadlessCallerAuthority] | None = None,
    ) -> None:
        if not isinstance(authority, HeadlessCallerAuthority):
            raise TypeError("authority must be a HeadlessCallerAuthority")
        if authority_resolver is not None and not callable(authority_resolver):
            raise TypeError("authority_resolver must be callable or null")
        if not isinstance(event_store, HarnessEventStore):
            raise TypeError("event_store must be a HarnessEventStore")
        if not isinstance(agent_graph, DurableAgentGraphAuthority):
            raise TypeError("agent_graph must be a DurableAgentGraphAuthority")
        operations = {} if operations is None else operations
        if not isinstance(operations, Mapping) or any(
            not isinstance(key, str)
            or not isinstance(value, DurableOperationGraphAuthority)
            for key, value in operations.items()
        ):
            raise TypeError("operations must map IDs to operation authorities")
        tool_controls = {} if tool_controls is None else tool_controls
        if not isinstance(tool_controls, Mapping) or any(
            not isinstance(key, str)
            or not isinstance(value, MediatedToolControlAuthority)
            or value.operation_id != key
            for key, value in tool_controls.items()
        ):
            raise TypeError("tool_controls must map operation IDs to tool authorities")
        if implementation_graph is not None and not isinstance(
            implementation_graph, ImplementationGraphIndex
        ):
            raise TypeError(
                "implementation_graph must be an ImplementationGraphIndex or null"
            )
        if historical_archive is not None and not isinstance(
            historical_archive, HistoricalArchiveIndex
        ):
            raise TypeError(
                "historical_archive must be a HistoricalArchiveIndex or null"
            )
        self.authority = authority
        self.authority_resolver = authority_resolver
        self.event_store = event_store
        self.agent_graph = agent_graph
        self.operations = dict(operations)
        self.tool_controls = dict(tool_controls)
        self.implementation_graph = implementation_graph
        self.historical_archive = historical_archive

    def handle_json(self, value: bytes | str) -> bytes:
        try:
            request = HeadlessHarnessRequest.from_json(value)
        except Exception as exc:
            return HeadlessHarnessResponse(
                schema_version=HEADLESS_HARNESS_SCHEMA_VERSION,
                request_id="invalid-request",
                ok=False,
                result=None,
                error_code="invalid_request",
                error_message=f"{type(exc).__name__}: request validation failed",
            ).to_json()
        return self.handle(request).to_json()

    def handle(self, request: HeadlessHarnessRequest) -> HeadlessHarnessResponse:
        if not isinstance(request, HeadlessHarnessRequest):
            raise TypeError("request must be a HeadlessHarnessRequest")
        if request.caller_id != self.authority.caller_id:
            return self._error(request, "unauthorized", "caller identity mismatch")
        if not self.authority.allows(request.method):
            return self._error(request, "unauthorized", "method is not authorized")
        try:
            # One immutable authority snapshot per request. A long-lived transport
            # must not retain revoked grants or mutate another request's scope.
            authority = self.resolve_authority()
            if authority.caller_id != request.caller_id:
                return self._error(request, "unauthorized", "caller identity mismatch")
            if not authority.allows(request.method):
                return self._error(request, "unauthorized", "method is not authorized")
            result = self._dispatch(request.method, request.params, authority)
            return HeadlessHarnessResponse(
                schema_version=HEADLESS_HARNESS_SCHEMA_VERSION,
                request_id=request.request_id,
                ok=True,
                result=result,
                error_code=None,
                error_message=None,
            )
        except PermissionError:
            return self._error(request, "unauthorized", "scope is not authorized")
        except KeyError:
            return self._error(request, "not_found", "requested object was not found")
        except (TypeError, ValueError) as exc:
            return self._error(
                request,
                "invalid_params",
                f"{type(exc).__name__}: parameter validation failed",
            )
        except Exception as exc:
            return self._error(
                request,
                "operation_failed",
                f"{type(exc).__name__}: canonical authority rejected the request",
            )

    def resolve_authority(self) -> HeadlessCallerAuthority:
        """Read current scope; callers still enforce caller and method policy."""
        authority = (
            self.authority if self.authority_resolver is None
            else self.authority_resolver()
        )
        if not isinstance(authority, HeadlessCallerAuthority):
            raise RuntimeError("resolved caller authority is invalid")
        return authority

    @staticmethod
    def _error(
        request: HeadlessHarnessRequest,
        code: str,
        message: str,
    ) -> HeadlessHarnessResponse:
        return HeadlessHarnessResponse(
            schema_version=HEADLESS_HARNESS_SCHEMA_VERSION,
            request_id=request.request_id,
            ok=False,
            result=None,
            error_code=code,
            error_message=message,
        )

    def _operation(
        self, operation_id: Any, *, control: bool,
        caller_authority: HeadlessCallerAuthority,
    ) -> DurableOperationGraphAuthority:
        operation_id = _identifier(operation_id, "operation_id")
        allowed = (
            caller_authority.controllable_operation_ids
            if control
            else caller_authority.readable_operation_ids
        )
        if operation_id not in allowed:
            raise PermissionError(operation_id)
        operation = self.operations.get(operation_id)
        if operation is None:
            raise KeyError(operation_id)
        return operation

    def _implementation(self, caller_authority: HeadlessCallerAuthority) -> ImplementationGraphIndex:
        if not caller_authority.implementation_query_allowed:
            raise PermissionError("implementation")
        if self.implementation_graph is None:
            raise KeyError("implementation")
        return self.implementation_graph

    def _tool_control(
        self,
        operation_id: Any,
        *,
        control: bool,
        caller_authority: HeadlessCallerAuthority,
    ) -> MediatedToolControlAuthority:
        operation_id = _identifier(operation_id, "operation_id")
        allowed = (
            caller_authority.controllable_operation_ids
            if control
            else caller_authority.readable_operation_ids
        )
        if operation_id not in allowed:
            raise PermissionError(operation_id)
        authority = self.tool_controls.get(operation_id)
        if authority is None:
            raise KeyError(operation_id)
        return authority

    def _history(
        self, caller_authority: HeadlessCallerAuthority,
    ) -> tuple[HistoricalArchiveIndex, HistoricalRecallAuthority]:
        if not caller_authority.historical_query_allowed:
            raise PermissionError("history")
        if self.historical_archive is None:
            raise KeyError("history")
        return self.historical_archive, HistoricalRecallAuthority(
            caller_id=caller_authority.caller_id,
            readable_capsule_ids=caller_authority.visible_capsule_ids,
            readable_stream_ids=caller_authority.readable_stream_ids,
        )

    def _recheck_history(self, method, original):
        current = self.resolve_authority()
        if not current.allows(method):
            raise PermissionError(method)
        _, readable = self._history(current)
        original.recheck(readable)

    def _dispatch(
        self, method: str, params: Mapping[str, Any],
        caller_authority: HeadlessCallerAuthority,
    ) -> Any:
        if method == "agent_graph.list":
            _strict(params, "params", ())
            snapshot = self.agent_graph.snapshot()
            return {
                "graph_id": snapshot.graph_id,
                "revision": snapshot.revision,
                "capsules": [
                    {
                        "capsule_id": item.capsule_id,
                        "parent_capsule_id": item.parent_capsule_id,
                        "capsule_kind": item.capsule_kind,
                        "status": item.status,
                        "isolation_level": item.isolation_level,
                        "updated_at_ns": item.updated_at_ns,
                    }
                    for item in snapshot.capsules
                    if item.capsule_id in caller_authority.visible_capsule_ids
                ],
            }
        if method == "agent_graph.get":
            fields = _strict(params, "params", ("capsule_id",))
            capsule_id = _identifier(fields["capsule_id"], "capsule_id")
            if capsule_id not in caller_authority.visible_capsule_ids:
                raise PermissionError(capsule_id)
            snapshot = self.agent_graph.snapshot()
            capsule = next(
                (item for item in snapshot.capsules if item.capsule_id == capsule_id),
                None,
            )
            if capsule is None:
                raise KeyError(capsule_id)
            return capsule.as_dict()
        if method == "operation.get":
            fields = _strict(params, "params", ("operation_id",))
            snapshot = self._operation(
                fields["operation_id"], control=False, caller_authority=caller_authority,
            ).snapshot()
            if snapshot is None:
                raise KeyError(fields["operation_id"])
            return snapshot.as_dict()
        if method in ("operation.pause", "operation.resume", "operation.cancel"):
            fields = _strict(
                params,
                "params",
                (
                    "operation_id",
                    "expected_operation_revision",
                    "observed_at_ns",
                    "command_id",
                ),
            )
            statuses = {
                "operation.pause": "paused",
                "operation.resume": "active",
                "operation.cancel": "cancelled",
            }
            result = self._operation(
                fields["operation_id"], control=True, caller_authority=caller_authority,
            ).change_status(
                statuses[method],
                expected_operation_revision=fields["expected_operation_revision"],
                observed_at_ns=fields["observed_at_ns"],
                command_id=fields["command_id"],
            )
            return result.snapshot.as_dict()
        if method == "operation.steer":
            fields = _strict(
                params,
                "params",
                (
                    "operation_id",
                    "steering_id",
                    "instruction",
                    "expected_operation_revision",
                    "observed_at_ns",
                    "command_id",
                ),
            )
            result = self._operation(
                fields["operation_id"], control=True, caller_authority=caller_authority,
            ).steer(
                fields["steering_id"],
                fields["instruction"],
                expected_operation_revision=fields["expected_operation_revision"],
                observed_at_ns=fields["observed_at_ns"],
                command_id=fields["command_id"],
            )
            return result.snapshot.as_dict()
        if method in ("operation.attach", "operation.detach"):
            fields = _strict(
                params,
                "params",
                (
                    "operation_id",
                    "client_id",
                    "expected_operation_revision",
                    "observed_at_ns",
                    "command_id",
                ),
            )
            action = "attach" if method == "operation.attach" else "detach"
            result = self._operation(
                fields["operation_id"], control=True, caller_authority=caller_authority,
            ).change_attachment(
                fields["client_id"],
                action,
                expected_operation_revision=fields["expected_operation_revision"],
                observed_at_ns=fields["observed_at_ns"],
                command_id=fields["command_id"],
            )
            return result.snapshot.as_dict()
        if method == "tool.catalog":
            fields = _strict(params, "params", ("operation_id",))
            return self._tool_control(
                fields["operation_id"],
                control=False,
                caller_authority=caller_authority,
            ).catalog()
        if method == "tool.pending":
            fields = _strict(params, "params", ("operation_id",))
            pending = self._tool_control(
                fields["operation_id"],
                control=False,
                caller_authority=caller_authority,
            ).pending()
            return {"pending": [item.as_dict() for item in pending]}
        if method == "tool.status":
            fields = _strict(
                params,
                "params",
                ("operation_id", "invocation_id"),
            )
            return self._tool_control(
                fields["operation_id"],
                control=False,
                caller_authority=caller_authority,
            ).status(fields["invocation_id"])
        if method == "tool.approve":
            fields = _strict(
                params,
                "params",
                (
                    "operation_id",
                    "invocation_id",
                    "expected_invocation_sha256",
                    "approval_id",
                    "approved_by",
                    "expires_at_ns",
                ),
            )
            return self._tool_control(
                fields["operation_id"],
                control=True,
                caller_authority=caller_authority,
            ).approve(
                fields["invocation_id"],
                expected_invocation_sha256=fields["expected_invocation_sha256"],
                approval_id=fields["approval_id"],
                approved_by=fields["approved_by"],
                expires_at_ns=fields["expires_at_ns"],
            )
        if method.startswith("implementation."):
            graph = self._implementation(caller_authority)
            if method == "implementation.search":
                fields = _strict({"scope": None, **params}, "params",
                                 ("query", "limit", "cursor", "role", "language", "scope"))
                read = lambda: graph.search(**fields).as_dict()
            elif method == "implementation.describe":
                fields = _strict({"cursor": None, **params}, "params", ("path", "relation_limit", "cursor"))
                read = lambda: graph.describe(**fields)
            elif method == "implementation.capability":
                fields = _strict({"cursor": None, **params}, "params", ("capability_id", "cursor"))
                read = lambda: graph.capability_page(**fields)
            else:
                _strict(params, "params", ())
                read = graph.verify
            if not graph.is_open:
                try:
                    graph.ensure_open()
                except (sqlite3.Error, OSError, RuntimeError):
                    return {"index_state": graph.index_state()}
            try:
                result = read()
            except KeyError:
                state = graph.index_state()
                if state.startswith("current"):
                    raise
                return {"index_state": state, "source_status": "absent_from_snapshot"}
            return dict(result, index_state=graph.index_state(result.get("generation")))
        if method == "history.search":
            fields = _strict(
                params, "params", ("query", "limit", "cursor", "event_types")
            )
            archive, authority = self._history(caller_authority)
            result = archive.search(
                fields["query"],
                bindings=authority.chat_bindings(self.agent_graph),
                authority=authority,
                limit=fields["limit"],
                cursor=fields["cursor"],
                event_types=fields["event_types"],
            ).as_dict()
            self._recheck_history(method, authority)
            return result
        if method == "history.recall":
            fields = _strict(params, "params", ("stream_id", "sequence"))
            archive, authority = self._history(caller_authority)
            stream_id = _identifier(fields["stream_id"], "stream_id")
            result = archive.recall(
                fallback_bindings=authority.chat_bindings(self.agent_graph),
                offset=None,  # This external v1 method promises the complete indexed event document.
                stream_id=stream_id,
                sequence=fields["sequence"],
                authority=authority,
            ).as_dict()
            self._recheck_history(method, authority)
            return result
        if method == "history.status":
            _strict(params, "params", ())
            archive, authority = self._history(caller_authority)
            result = archive.verify(stream_ids=authority.readable_stream_ids)
            self._recheck_history(method, authority)
            return result
        if method == "events.page":
            fields = _strict(
                params, "params", ("stream_id", "after_sequence", "limit")
            )
            stream_id = _identifier(fields["stream_id"], "stream_id")
            if stream_id not in caller_authority.readable_stream_ids:
                raise PermissionError(stream_id)
            limit = fields["limit"]
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or limit < 1
                or limit > MAX_HEADLESS_EVENT_PAGE
            ):
                raise ValueError("event page limit is outside its bound")
            page = self.event_store.read_stream_page(
                stream_id,
                after_sequence=fields["after_sequence"],
                limit=limit,
            )
            # MCP carries the result as structured data and as escaped JSON text.
            # Leave room for both copies and for the response metadata.
            remaining_bytes = MAX_HEADLESS_RESPONSE_BYTES // 4
            events = []
            next_sequence = page.after_sequence
            for item in page.events:
                event = item.as_dict()
                event_bytes = len(_canonical_json(event, maximum=MAX_HEADLESS_RESPONSE_BYTES)) + 1
                if event_bytes > remaining_bytes:
                    break
                events.append(event)
                remaining_bytes -= event_bytes
                next_sequence = item.sequence
            return {
                "stream_id": page.stream_id,
                "after_sequence": page.after_sequence,
                "events": events,
                "next_sequence": next_sequence,
                "has_more": next_sequence < page.stream_sequence,
                "stream_sequence": page.stream_sequence,
                "stream_head_hash": page.stream_head_hash,
            }
        raise ValueError("method has no dispatcher")


class AgentRockoHeadlessClient:
    """Small SDK client over any bytes-in/bytes-out local or remote transport."""

    def __init__(
        self,
        transport: Callable[[bytes], bytes],
        *,
        caller_id: str,
    ) -> None:
        if not callable(transport):
            raise TypeError("transport must be callable")
        self.transport = transport
        self.caller_id = _identifier(caller_id, "caller_id")

    def call(
        self,
        method: str,
        params: Mapping[str, Any],
        *,
        request_id: str,
    ) -> HeadlessHarnessResponse:
        request = HeadlessHarnessRequest(
            schema_version=HEADLESS_HARNESS_SCHEMA_VERSION,
            request_id=request_id,
            caller_id=self.caller_id,
            method=method,
            params=params,
        )
        response = HeadlessHarnessResponse.from_json(self.transport(request.to_json()))
        if response.request_id != request_id:
            raise RuntimeError("headless response request_id mismatch")
        return response


__all__ = [
    "HEADLESS_HARNESS_SCHEMA_VERSION",
    "HEADLESS_METHODS",
    "MAX_HEADLESS_EVENT_PAGE",
    "MAX_HEADLESS_REQUEST_BYTES",
    "MAX_HEADLESS_RESPONSE_BYTES",
    "AgentRockoHeadlessApi",
    "AgentRockoHeadlessClient",
    "HeadlessCallerAuthority",
    "HeadlessHarnessRequest",
    "HeadlessHarnessResponse",
]
