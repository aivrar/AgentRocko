"""Transport-neutral MCP server projection over the canonical headless API."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Mapping
from typing import Any

from .bounded_json import loads_bounded_json
from .headless_harness_api import (
    HEADLESS_HARNESS_SCHEMA_VERSION,
    MAX_HEADLESS_EVENT_PAGE,
    MAX_HEADLESS_RESPONSE_BYTES,
    AgentRockoHeadlessApi,
    HeadlessCallerAuthority,
    HeadlessHarnessRequest,
)
from .historical_archive import MAX_HISTORICAL_QUERY_RESULTS
from .implementation_graph import MAX_IMPLEMENTATION_QUERY_RESULTS
from .operation_debug_log import OperationDebugLog


MCP_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18")
MCP_SERVER_NAME = "agent-rocko"
MCP_SERVER_VERSION = "0.1.0"
MAX_MCP_REQUEST_BYTES = 64 * 1024
MAX_MCP_RESPONSE_BYTES = MAX_HEADLESS_RESPONSE_BYTES
MCP_JSONRPC_ERRORS = {
    "parse_error": -32700,
    "invalid_request": -32600,
    "method_not_found": -32601,
    "invalid_params": -32602,
    "internal_error": -32603,
    "not_initialized": -32002,
}

_TOOL = re.compile(r"\A[A-Za-z0-9_.-]{1,128}\Z")


class McpServerError(RuntimeError):
    """Base MCP projection failure."""


def _canonical_json(value: Any, *, maximum: int) -> bytes:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > maximum:
        raise McpServerError("MCP message exceeds its byte bound")
    return encoded


def _strict_object(
    value: Any,
    field: str,
    *,
    required: tuple[str, ...],
    optional: tuple[str, ...] = (),
) -> dict[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    missing = sorted(set(required) - set(value))
    unexpected = sorted(set(value) - set(required) - set(optional))
    if missing or unexpected:
        raise ValueError(f"{field} fields differ")
    return dict(value)


def _validate_meta(fields: Mapping[str, Any]) -> None:
    """Validate the reserved MCP request metadata without interpreting it."""

    if "_meta" in fields and not isinstance(fields["_meta"], Mapping):
        raise ValueError("_meta must be an object")


def _object_schema(
    properties: Mapping[str, Any],
    required: tuple[str, ...],
) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }


_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 256}
_POSITIVE_SCHEMA = {"type": "integer", "minimum": 1}
_NONNEGATIVE_SCHEMA = {"type": "integer", "minimum": 0}
_NULLABLE_ID_SCHEMA = {"oneOf": [_ID_SCHEMA, {"type": "null"}]}
_NULLABLE_CURSOR_SCHEMA = {
    "oneOf": [{"type": "string", "minLength": 1, "maxLength": 4096}, {"type": "null"}]
}

_HEADLESS_TOOL_SPECS: dict[str, tuple[str, dict[str, Any]]] = {
    "agent_graph.list": (
        "List caller-visible durable Agent Rocko capsules.",
        _object_schema({}, ()),
    ),
    "agent_graph.get": (
        "Read one caller-visible durable Agent Rocko capsule.",
        _object_schema({"capsule_id": _ID_SCHEMA}, ("capsule_id",)),
    ),
    "operation.get": (
        "Read one caller-authorized durable Agent Rocko operation.",
        _object_schema({"operation_id": _ID_SCHEMA}, ("operation_id",)),
    ),
    "operation.pause": (
        "Pause one caller-controllable durable operation using exact revision authority.",
        _object_schema(
            {
                "operation_id": _ID_SCHEMA,
                "expected_operation_revision": _NONNEGATIVE_SCHEMA,
                "observed_at_ns": _POSITIVE_SCHEMA,
                "command_id": _ID_SCHEMA,
            },
            (
                "operation_id",
                "expected_operation_revision",
                "observed_at_ns",
                "command_id",
            ),
        ),
    ),
    "operation.resume": (
        "Resume one caller-controllable durable operation using exact revision authority.",
        _object_schema(
            {
                "operation_id": _ID_SCHEMA,
                "expected_operation_revision": _NONNEGATIVE_SCHEMA,
                "observed_at_ns": _POSITIVE_SCHEMA,
                "command_id": _ID_SCHEMA,
            },
            (
                "operation_id",
                "expected_operation_revision",
                "observed_at_ns",
                "command_id",
            ),
        ),
    ),
    "operation.cancel": (
        "Cancel one caller-controllable durable operation using exact revision authority.",
        _object_schema(
            {
                "operation_id": _ID_SCHEMA,
                "expected_operation_revision": _NONNEGATIVE_SCHEMA,
                "observed_at_ns": _POSITIVE_SCHEMA,
                "command_id": _ID_SCHEMA,
            },
            (
                "operation_id",
                "expected_operation_revision",
                "observed_at_ns",
                "command_id",
            ),
        ),
    ),
    "operation.steer": (
        "Add one bounded steering instruction to a caller-controllable operation.",
        _object_schema(
            {
                "operation_id": _ID_SCHEMA,
                "steering_id": _ID_SCHEMA,
                "instruction": {"type": "string", "minLength": 1, "maxLength": 16384},
                "expected_operation_revision": _NONNEGATIVE_SCHEMA,
                "observed_at_ns": _POSITIVE_SCHEMA,
                "command_id": _ID_SCHEMA,
            },
            (
                "operation_id",
                "steering_id",
                "instruction",
                "expected_operation_revision",
                "observed_at_ns",
                "command_id",
            ),
        ),
    ),
    "operation.attach": (
        "Attach one exact client identity to a caller-controllable operation.",
        _object_schema(
            {
                "operation_id": _ID_SCHEMA,
                "client_id": _ID_SCHEMA,
                "expected_operation_revision": _NONNEGATIVE_SCHEMA,
                "observed_at_ns": _POSITIVE_SCHEMA,
                "command_id": _ID_SCHEMA,
            },
            (
                "operation_id",
                "client_id",
                "expected_operation_revision",
                "observed_at_ns",
                "command_id",
            ),
        ),
    ),
    "operation.detach": (
        "Detach one exact client identity from a caller-controllable operation.",
        _object_schema(
            {
                "operation_id": _ID_SCHEMA,
                "client_id": _ID_SCHEMA,
                "expected_operation_revision": _NONNEGATIVE_SCHEMA,
                "observed_at_ns": _POSITIVE_SCHEMA,
                "command_id": _ID_SCHEMA,
            },
            (
                "operation_id",
                "client_id",
                "expected_operation_revision",
                "observed_at_ns",
                "command_id",
            ),
        ),
    ),
    "tool.catalog": (
        "Read the exact mediated tool catalog visible to one authorized operation role.",
        _object_schema({"operation_id": _ID_SCHEMA}, ("operation_id",)),
    ),
    "tool.pending": (
        "List exact mediated tool invocations awaiting approval for one operation.",
        _object_schema({"operation_id": _ID_SCHEMA}, ("operation_id",)),
    ),
    "tool.status": (
        "Read the durable status or terminal receipt for one mediated tool invocation.",
        _object_schema(
            {"operation_id": _ID_SCHEMA, "invocation_id": _ID_SCHEMA},
            ("operation_id", "invocation_id"),
        ),
    ),
    "tool.approve": (
        "Approve one exact hash-bound mediated tool invocation until a bounded expiry.",
        _object_schema(
            {
                "operation_id": _ID_SCHEMA,
                "invocation_id": _ID_SCHEMA,
                "expected_invocation_sha256": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{64}$",
                },
                "approval_id": _ID_SCHEMA,
                "approved_by": _ID_SCHEMA,
                "expires_at_ns": _POSITIVE_SCHEMA,
            },
            (
                "operation_id",
                "invocation_id",
                "expected_invocation_sha256",
                "approval_id",
                "approved_by",
                "expires_at_ns",
            ),
        ),
    ),
    "implementation.search": (
        "Search bounded current Agent Rocko implementation knowledge.",
        _object_schema(
            {
                "query": {"type": "string", "minLength": 1, "maxLength": 4096},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_IMPLEMENTATION_QUERY_RESULTS},
                "cursor": {"type": ["string", "null"], "maxLength": 4096},
                "scope": {"enum": ["own", "vendor", "donor", "all"]},
                "role": _NULLABLE_ID_SCHEMA,
                "language": _NULLABLE_ID_SCHEMA,
            },
            ("query", "limit", "cursor", "role", "language"),
        ),
    ),
    "implementation.describe": (
        "Describe one exact current implementation path and bounded relations.",
        _object_schema(
            {
                "path": {"type": "string", "minLength": 1, "maxLength": 4096},
                "cursor": {"type": ["string", "null"], "maxLength": 4096},
                "relation_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_IMPLEMENTATION_QUERY_RESULTS,
                },
            },
            ("path", "relation_limit"),
        ),
    ),
    "implementation.capability": (
        "Read one exact capability-to-implementation record.",
        _object_schema({"capability_id": _ID_SCHEMA, "cursor": {"type": ["string", "null"], "maxLength": 4096}},
                       ("capability_id",)),
    ),
    "implementation.status": (
        "Verify current implementation-index integrity and generation.",
        _object_schema({}, ()),
    ),
    "history.search": (
        "Search permission-filtered historical evidence without raw prompt export.",
        _object_schema(
            {
                "query": {"type": "string", "minLength": 1, "maxLength": 4096},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_HISTORICAL_QUERY_RESULTS},
                "cursor": _NULLABLE_CURSOR_SCHEMA,
                "event_types": {
                    "type": "array",
                    "maxItems": 256,
                    "uniqueItems": True,
                    "items": _ID_SCHEMA,
                },
            },
            ("query", "limit", "cursor", "event_types"),
        ),
    ),
    "history.recall": (
        "Recall one exact caller-authorized historical evidence item.",
        _object_schema(
            {"stream_id": _ID_SCHEMA, "sequence": _POSITIVE_SCHEMA},
            ("stream_id", "sequence"),
        ),
    ),
    "history.status": (
        "Verify historical archive integrity and generation.",
        _object_schema({}, ()),
    ),
    "events.page": (
        "Read one bounded caller-authorized canonical event page.",
        _object_schema(
            {
                "stream_id": _ID_SCHEMA,
                "after_sequence": _NONNEGATIVE_SCHEMA,
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_HEADLESS_EVENT_PAGE},
            },
            ("stream_id", "after_sequence", "limit"),
        ),
    ),
}


class AgentRockoMcpServer:
    """One MCP connection state; canonical authorities remain in headless API."""

    def __init__(
        self,
        api: AgentRockoHeadlessApi,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(api, AgentRockoHeadlessApi):
            raise TypeError("api must be an AgentRockoHeadlessApi")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.api = api
        self.operation_log = operation_log
        self._protocol_version: str | None = None
        self._client_name: str | None = None
        self._lock = threading.RLock()

    def handle_json(self, value: bytes | str) -> bytes:
        request_id: Any = None
        try:
            request = loads_bounded_json(value, max_bytes=MAX_MCP_REQUEST_BYTES)
        except Exception:
            return self._error(None, "parse_error", "MCP request is invalid JSON")
        try:
            envelope = _strict_object(
                request,
                "request",
                required=("jsonrpc", "method"),
                optional=("id", "params"),
            )
            if envelope["jsonrpc"] != "2.0":
                raise ValueError("jsonrpc must be 2.0")
            candidate_id = envelope.get("id")
            if candidate_id is not None and (
                isinstance(candidate_id, bool)
                or not isinstance(candidate_id, (int, str))
                or isinstance(candidate_id, str)
                and (not candidate_id or len(candidate_id) > 256)
            ):
                raise ValueError("id is invalid")
            if isinstance(candidate_id, str):
                # A lone surrogate cannot be echoed back as UTF-8.
                candidate_id.encode("utf-8")
            request_id = candidate_id
            method = envelope["method"]
            if not isinstance(method, str) or not 1 <= len(method) <= 256:
                raise ValueError("method is invalid")
            params = envelope.get("params", {})
            if not isinstance(params, Mapping):
                raise ValueError("params must be an object")
        except (TypeError, ValueError):
            return self._error(request_id, "invalid_request", "MCP request is invalid")

        notification = "id" not in envelope
        try:
            with self._lock:
                result = self._dispatch(method, dict(params), request_id)
            if notification:
                return b""
            return _canonical_json(
                {"jsonrpc": "2.0", "id": request_id, "result": result},
                maximum=MAX_MCP_RESPONSE_BYTES,
            )
        except KeyError:
            if notification:
                return b""
            return self._error(request_id, "method_not_found", "MCP method is unsupported")
        except PermissionError:
            if notification:
                return b""
            return self._error(request_id, "not_initialized", "MCP connection is not initialized")
        except (TypeError, ValueError) as exc:
            if notification:
                return b""
            if self.operation_log is not None:
                try:
                    self.operation_log.emit(
                        level="WARNING",
                        event_type="ecosystem.mcp.request.rejected",
                        component="ecosystem.mcp",
                        message="Rejected one MCP request at its protocol boundary.",
                        correlation={},
                        details={
                            "method": method,
                            "parameter_names": sorted(params),
                            "validation_reason": str(exc)[:512],
                            "error_type": type(exc).__name__,
                        },
                        outcome="rejected",
                        durable=True,
                    )
                except Exception:
                    pass
            return self._error(request_id, "invalid_params", "MCP parameters are invalid")
        except Exception:
            if notification:
                return b""
            return self._error(request_id, "internal_error", "MCP request failed")

    def _dispatch(self, method: str, params: dict[str, Any], request_id: Any) -> Any:
        if method == "initialize":
            return self._initialize(params)
        if method == "notifications/initialized":
            fields = _strict_object(params, "params", required=(), optional=("_meta",))
            _validate_meta(fields)
            if self._protocol_version is None:
                raise PermissionError("not initialized")
            return None
        if self._protocol_version is None:
            raise PermissionError("not initialized")
        if method == "ping":
            fields = _strict_object(params, "params", required=(), optional=("_meta",))
            _validate_meta(fields)
            return {}
        if method == "tools/list":
            fields = _strict_object(
                params, "params", required=(), optional=("cursor", "_meta")
            )
            _validate_meta(fields)
            if fields.get("cursor") is not None:
                raise ValueError("tool pagination cursor is unsupported")
            return {"tools": self._tools()}
        if method == "tools/call":
            fields = _strict_object(
                params,
                "params",
                required=("name", "arguments"),
                optional=("_meta",),
            )
            _validate_meta(fields)
            return self._call_tool(fields["name"], fields["arguments"], request_id)
        raise KeyError(method)

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        fields = _strict_object(
            params,
            "params",
            required=("protocolVersion", "capabilities", "clientInfo"),
            optional=("_meta",),
        )
        _validate_meta(fields)
        version = fields["protocolVersion"]
        if version not in MCP_PROTOCOL_VERSIONS:
            raise ValueError("unsupported protocol version")
        if not isinstance(fields["capabilities"], Mapping):
            raise ValueError("client capabilities must be an object")
        client = _strict_object(
            fields["clientInfo"],
            "clientInfo",
            required=("name", "version"),
            optional=("title",),
        )
        for field in ("name", "version"):
            if not isinstance(client[field], str) or not 1 <= len(client[field]) <= 256:
                raise ValueError("client information is invalid")
        if self._protocol_version is not None and (
            self._protocol_version != version or self._client_name != client["name"]
        ):
            raise ValueError("MCP initialization identity changed")
        self._protocol_version = version
        self._client_name = client["name"]
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
        }

    def _tools(self) -> list[dict[str, Any]]:
        result = []
        authority = self.api.resolve_authority()
        if authority.caller_id != self.api.authority.caller_id:
            raise McpServerError("resolved caller identity differs")
        methods = set(self.api.authority.allowed_methods) & set(authority.allowed_methods)
        for method in sorted(methods):
            spec = _HEADLESS_TOOL_SPECS.get(method)
            if spec is None or not self._method_available(method, authority):
                continue
            name = f"ar.{method}"
            if _TOOL.fullmatch(name) is None:
                raise McpServerError("projected MCP tool name is invalid")
            result.append(
                {
                    "name": name,
                    "description": spec[0],
                    "inputSchema": spec[1],
                }
            )
        return result

    def _method_available(self, method: str, authority: HeadlessCallerAuthority) -> bool:
        if method == "agent_graph.get":
            return bool(authority.visible_capsule_ids)
        if method == "operation.get":
            return bool(authority.readable_operation_ids)
        if method.startswith("operation."):
            return bool(authority.controllable_operation_ids)
        if method in {"tool.catalog", "tool.pending", "tool.status"}:
            return bool(authority.readable_operation_ids and self.api.tool_controls)
        if method == "tool.approve":
            return bool(authority.controllable_operation_ids and self.api.tool_controls)
        if method.startswith("implementation."):
            return authority.implementation_query_allowed and self.api.implementation_graph is not None
        if method.startswith("history."):
            return authority.historical_query_allowed and self.api.historical_archive is not None
        if method == "events.page":
            return bool(authority.readable_stream_ids)
        return True

    @staticmethod
    def _envelope_fits(request_id: Any, result: Mapping[str, Any]) -> bool:
        try:
            _canonical_json(
                {"jsonrpc": "2.0", "id": request_id, "result": result},
                maximum=MAX_MCP_RESPONSE_BYTES,
            )
        except McpServerError:
            return False
        return True

    def _call_tool(self, name: Any, arguments: Any, request_id: Any) -> dict[str, Any]:
        if not isinstance(name, str) or _TOOL.fullmatch(name) is None:
            raise ValueError("tool name is invalid")
        if not isinstance(arguments, Mapping):
            raise ValueError("tool arguments must be an object")
        if not name.startswith("ar."):
            raise ValueError("tool is outside Agent Rocko namespace")
        method = name[3:]
        if (
            method not in self.api.authority.allowed_methods
            or method not in _HEADLESS_TOOL_SPECS
            or (self.api.authority_resolver is None
                and not self._method_available(method, self.api.authority))
        ):
            raise ValueError("tool is not authorized")
        request_digest = hashlib.sha256(
            _canonical_json(
                {"jsonrpc_id": request_id, "method": method, "arguments": dict(arguments)},
                maximum=MAX_MCP_REQUEST_BYTES,
            )
        ).hexdigest()
        response = self.api.handle(
            HeadlessHarnessRequest(
                HEADLESS_HARNESS_SCHEMA_VERSION,
                f"mcp-{request_digest[:24]}",
                self.api.authority.caller_id,
                method,
                dict(arguments),
            )
        )
        if response.ok:
            structured = response.result
            structured_bytes = _canonical_json(
                structured, maximum=MAX_MCP_RESPONSE_BYTES
            )
            text = structured_bytes.decode("utf-8")
            result = {
                "content": [{"type": "text", "text": text}],
                "structuredContent": structured,
                "isError": False,
            }
            if (
                len(structured_bytes) * 7 + 512 > MAX_MCP_RESPONSE_BYTES
                and not self._envelope_fits(request_id, result)
            ):
                summary = json.dumps(
                    {
                        "note": "See structuredContent for the full bounded result.",
                        "structured_content_bytes": len(structured_bytes),
                        "truncated": True,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                result["content"] = [{"type": "text", "text": summary}]
                if not self._envelope_fits(request_id, result):
                    result["content"] = [{"type": "text", "text": ""}]
        else:
            structured = {
                "error_code": response.error_code,
                "error_message": response.error_message,
            }
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": f"{response.error_code}: {response.error_message}",
                    }
                ],
                "structuredContent": structured,
                "isError": True,
            }
        if self.operation_log is not None:
            try:
                self.operation_log.emit(
                    level="INFO" if response.ok else "WARNING",
                    event_type="ecosystem.mcp.tool.called",
                    component="ecosystem.mcp",
                    message="Projected one MCP tool call through the canonical headless API.",
                    correlation={"headless_request_id": f"mcp-{request_digest[:24]}"},
                    details={"method": method, "ok": response.ok},
                    outcome="completed" if response.ok else "rejected",
                    durable=True,
                )
            except Exception:
                pass
        return result

    @staticmethod
    def _error(request_id: Any, kind: str, message: str) -> bytes:
        return _canonical_json(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": MCP_JSONRPC_ERRORS[kind], "message": message},
            },
            maximum=MAX_MCP_RESPONSE_BYTES,
        )


__all__ = [
    "MAX_MCP_REQUEST_BYTES",
    "MAX_MCP_RESPONSE_BYTES",
    "MCP_JSONRPC_ERRORS",
    "MCP_PROTOCOL_VERSIONS",
    "MCP_SERVER_NAME",
    "MCP_SERVER_VERSION",
    "AgentRockoMcpServer",
    "McpServerError",
]
