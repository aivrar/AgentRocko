"""Stable ACP v1 projection over the canonical Agent Rocko model runtime.

The projection owns protocol framing and an external-session binding registry only.
Conversation state, model execution, cancellation receipts, and replay remain owned by
``ModelHarnessRuntime`` and ``HarnessEventStore``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .chat_reply import HOST_RECORD_PREFIX
from .contract_spine import (
    AGENT_ROCKO_SERVICE_ID,
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from .harness_event_store import session_stream_id
from .model_harness_runtime import ModelHarnessRuntime
from .model_provider import ModelExecutionCancelled, ModelStreamEvent
from .model_request_context import freeze_route_bytes_per_token, route_bytes_per_token
from .operation_debug_log import OperationDebugLog


def _trailing_stream_update(streamed: str, final_content: str) -> str:
    if not final_content:
        return ""
    if not streamed:
        return final_content
    if final_content == streamed:
        return ""
    if final_content.startswith(streamed):
        return final_content[len(streamed):]
    prefix, sep, record = final_content.rpartition("\n\n" + HOST_RECORD_PREFIX)
    if sep and record and "\n" not in record and streamed.startswith(prefix):
        if not streamed.endswith(sep + record):
            return sep + record
    return ""


ACP_PROTOCOL_VERSION = 1
ACP_SERVER_NAME = "agent-rocko"
ACP_SERVER_VERSION = "0.1.0"
ACP_SESSION_BINDING_SCHEMA_VERSION = 1
MAX_ACP_REQUEST_BYTES = 256 * 1024
MAX_ACP_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ACP_PROMPT_CHARS = 64 * 1024
MAX_ACP_PROMPT_BLOCKS = 128
MAX_ACP_URI_CHARS = 4096

ACP_JSONRPC_ERRORS = {
    "parse_error": -32700,
    "invalid_request": -32600,
    "method_not_found": -32601,
    "invalid_params": -32602,
    "internal_error": -32603,
    "not_initialized": -32002,
}

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class AcpServerError(RuntimeError):
    """Base ACP projection or session-registry failure."""


class AcpSessionConflict(AcpServerError):
    """An idempotent ACP session identity was reused with different input."""


def _canonical_json(value: Any, *, maximum: int = MAX_ACP_RESPONSE_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("ACP value must be finite JSON") from exc
    if len(encoded) > maximum:
        raise AcpServerError("ACP message exceeds its byte bound")
    return encoded


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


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


def _rpc_id(value: Any) -> str | int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("JSON-RPC id must be a string or integer")
    if isinstance(value, str) and (not value or len(value) > 256):
        raise ValueError("JSON-RPC string id is outside its bound")
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:  # A lone surrogate could never be written back in a reply.
            raise ValueError("JSON-RPC string id is not valid Unicode text") from exc
    return value


def _is_link_or_reparse(path: Path) -> bool:
    metadata = path.lstat()
    return stat.S_ISLNK(metadata.st_mode) or bool(
        int(getattr(metadata, "st_file_attributes", 0) or 0) & 0x400
    )


def _path_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class AcpSessionBinding:
    schema_version: int
    session_id: str
    session: SessionIdentity
    cwd: str
    additional_directories: tuple[str, ...]
    mcp_servers_sha256: str
    connection_id: str
    new_request_key: str
    new_request_sha256: str
    created_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != ACP_SESSION_BINDING_SCHEMA_VERSION:
            raise ValueError("ACP session binding schema version is unsupported")
        _identifier(self.session_id, "session_id")
        if not isinstance(self.session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if self.session.session_id != self.session_id:
            raise ValueError("ACP and canonical session identities differ")
        if not isinstance(self.cwd, str) or not Path(self.cwd).is_absolute():
            raise ValueError("cwd must be an absolute path")
        if self.additional_directories:
            raise ValueError("additional directories are not enabled")
        for field in ("mcp_servers_sha256", "new_request_key", "new_request_sha256"):
            value = getattr(self, field)
            if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
                raise ValueError(f"{field} must be lowercase SHA-256")
        _identifier(self.connection_id, "connection_id")
        if (
            isinstance(self.created_at_ns, bool)
            or not isinstance(self.created_at_ns, int)
            or self.created_at_ns < 1
        ):
            raise ValueError("created_at_ns must be a positive integer")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "session": self.session.as_dict(),
            "cwd": self.cwd,
            "additional_directories": list(self.additional_directories),
            "mcp_servers_sha256": self.mcp_servers_sha256,
            "connection_id": self.connection_id,
            "new_request_key": self.new_request_key,
            "new_request_sha256": self.new_request_sha256,
            "created_at_ns": self.created_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AcpSessionBinding":
        normalized = _strict_object(
            value,
            "ACP session binding",
            required=tuple(cls.__dataclass_fields__),
        )
        session = normalized["session"]
        directories = normalized["additional_directories"]
        if not isinstance(session, Mapping):
            raise TypeError("session identity must be an object")
        if isinstance(directories, (str, bytes, bytearray)) or not isinstance(
            directories, Sequence
        ):
            raise TypeError("additional_directories must be an array")
        return cls(
            **{
                **normalized,
                "session": SessionIdentity(**dict(session)),
                "additional_directories": tuple(directories),
            }
        )


class AcpSessionRegistry:
    """Durable, hash-verified ACP-to-canonical session bindings."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self._prepare_path()
        connection = self._connect()
        try:
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS acp_sessions (
                    session_id TEXT PRIMARY KEY,
                    new_request_key TEXT NOT NULL UNIQUE,
                    new_request_sha256 TEXT NOT NULL,
                    record_json BLOB NOT NULL,
                    record_sha256 TEXT NOT NULL
                ) STRICT;
                COMMIT;
                """
            )
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if _is_link_or_reparse(self.database_path.parent) or not stat.S_ISDIR(
            self.database_path.parent.lstat().st_mode
        ):
            raise AcpServerError("ACP registry parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            if _is_link_or_reparse(self.database_path) or not stat.S_ISREG(
                self.database_path.lstat().st_mode
            ):
                raise AcpServerError("ACP registry must be a regular file")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        if str(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]).lower() != "delete":
            connection.close()
            raise AcpServerError("ACP registry must use DELETE journal mode")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA trusted_schema=OFF")
        return connection

    @staticmethod
    def _decode(row: sqlite3.Row) -> AcpSessionBinding:
        raw = bytes(row["record_json"])
        if _sha256(raw) != row["record_sha256"]:
            raise AcpServerError("ACP session binding hash mismatch")
        value = loads_bounded_json(raw, max_bytes=MAX_ACP_RESPONSE_BYTES)
        binding = AcpSessionBinding.from_dict(value)
        if (
            binding.session_id != row["session_id"]
            or binding.new_request_key != row["new_request_key"]
            or binding.new_request_sha256 != row["new_request_sha256"]
            or _canonical_json(binding.as_dict()) != raw
        ):
            raise AcpServerError("ACP session binding columns or encoding differ")
        return binding

    def create(self, binding: AcpSessionBinding) -> tuple[AcpSessionBinding, bool]:
        if not isinstance(binding, AcpSessionBinding):
            raise TypeError("binding must be an AcpSessionBinding")
        record = _canonical_json(binding.as_dict())
        digest = _sha256(record)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM acp_sessions WHERE new_request_key=?",
                (binding.new_request_key,),
            ).fetchone()
            if row is not None:
                existing = self._decode(row)
                if existing.new_request_sha256 != binding.new_request_sha256:
                    raise AcpSessionConflict(
                        "ACP session/new request identity conflicts with durable input"
                    )
                connection.commit()
                return existing, True
            collision = connection.execute(
                "SELECT * FROM acp_sessions WHERE session_id=?", (binding.session_id,)
            ).fetchone()
            if collision is not None:
                raise AcpSessionConflict("ACP session identity collision")
            connection.execute(
                "INSERT INTO acp_sessions "
                "(session_id,new_request_key,new_request_sha256,record_json,record_sha256) "
                "VALUES (?,?,?,?,?)",
                (
                    binding.session_id,
                    binding.new_request_key,
                    binding.new_request_sha256,
                    record,
                    digest,
                ),
            )
            connection.commit()
            return binding, False
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def resolve(self, session_id: str) -> AcpSessionBinding:
        normalized = _identifier(session_id, "session_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM acp_sessions WHERE session_id=?", (normalized,)
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(normalized)
        return self._decode(row)


class AgentRockoAcpServer:
    """One transport-neutral, caller-bound stable ACP v1 connection."""

    def __init__(
        self,
        *,
        runtime: ModelHarnessRuntime,
        registry: AcpSessionRegistry,
        connection_id: str,
        build_id: str,
        instance_id: str,
        workspace_roots: Sequence[str | Path],
        send_notification: Callable[[bytes], None],
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        if not isinstance(runtime, ModelHarnessRuntime):
            raise TypeError("runtime must be a ModelHarnessRuntime")
        if not isinstance(registry, AcpSessionRegistry):
            raise TypeError("registry must be an AcpSessionRegistry")
        self.connection_id = _identifier(connection_id, "connection_id")
        _identifier(build_id, "build_id")
        _identifier(instance_id, "instance_id")
        if not callable(send_notification):
            raise TypeError("send_notification must be callable")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        roots: list[Path] = []
        for value in workspace_roots:
            root = Path(os.path.abspath(os.fspath(value)))
            if (
                not root.is_dir()
                or _is_link_or_reparse(root)
                or root.resolve(strict=True) != root
            ):
                raise AcpServerError("ACP workspace roots must be real canonical directories")
            roots.append(root)
        if not roots or len(roots) != len(set(roots)):
            raise ValueError("workspace_roots must be nonempty and unique")
        self.runtime = runtime
        self.registry = registry
        self.build_id = build_id
        self.instance_id = instance_id
        self.workspace_roots = tuple(sorted(roots, key=os.fspath))
        self.send_notification = send_notification
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self._initialized = False
        self._closed = False
        self._active: dict[str, threading.Event] = {}
        self._active_lock = threading.Lock()

    def _emit_log(
        self,
        event_type: str,
        message: str,
        *,
        session_id: str | None = None,
        details: Mapping[str, Any] | None = None,
        outcome: str,
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        correlation = {"connection_id": self.connection_id}
        if session_id is not None:
            correlation["session_id"] = session_id
        try:
            self.operation_log.emit(
                level=level,
                event_type=event_type,
                component="protocol.acp",
                message=message,
                correlation=correlation,
                details=details,
                outcome=outcome,
                durable=True,
            )
        except Exception:
            pass

    def _normalize_cwd(self, value: Any) -> Path:
        if not isinstance(value, str) or not value or len(value) > 4096:
            raise ValueError("cwd must be bounded nonempty text")
        if not Path(value).is_absolute():  # Before abspath, which would resolve it against AR's own folder.
            raise ValueError("cwd must be an existing absolute directory")
        lexical = Path(os.path.abspath(value))
        if not lexical.is_dir():
            raise ValueError("cwd must be an existing absolute directory")
        resolved = lexical.resolve(strict=True)
        if lexical != resolved:
            raise PermissionError("cwd must not traverse links or aliases")
        containing = next(
            (root for root in self.workspace_roots if _path_inside(resolved, root)), None
        )
        if containing is None:
            raise PermissionError("cwd is outside caller-authorized workspace roots")
        relative = resolved.relative_to(containing)
        current = containing
        for part in relative.parts:
            current = current / part
            if _is_link_or_reparse(current):
                raise PermissionError("cwd must not traverse a link or reparse point")
        return resolved

    @staticmethod
    def _empty_optional_integrations(params: Mapping[str, Any]) -> None:
        servers = params["mcpServers"]
        directories = params.get("additionalDirectories", [])
        if not isinstance(servers, list) or servers:
            raise ValueError("ACP-managed MCP servers are not enabled")
        if not isinstance(directories, list) or directories:
            raise ValueError("ACP additional directories are not enabled")

    @staticmethod
    def _request_material(connection_id: str, method: str, rpc_id: str | int) -> bytes:
        return _canonical_json(
            {"connection_id": connection_id, "method": method, "rpc_id": rpc_id},
            maximum=4096,
        )

    def _binding(
        self, params: Mapping[str, Any], rpc_id: str | int
    ) -> tuple[AcpSessionBinding, bool]:
        cwd = self._normalize_cwd(params["cwd"])
        material = self._request_material(self.connection_id, "session/new", rpc_id)
        request_key = _sha256(material)
        request_sha = _sha256(_canonical_json(params, maximum=MAX_ACP_REQUEST_BYTES))
        session_id = "acp-" + _sha256(
            self.build_id.encode()
            + b"\0"
            + self.instance_id.encode()
            + b"\0"
            + material
        )[:48]
        session = SessionIdentity(
            SESSION_IDENTITY_SCHEMA_VERSION,
            AGENT_ROCKO_SERVICE_ID,
            self.build_id,
            self.instance_id,
            session_id,
        )
        created_at_ns = self.clock_ns()
        binding = AcpSessionBinding(
            ACP_SESSION_BINDING_SCHEMA_VERSION,
            session_id,
            session,
            str(cwd),
            (),
            _sha256(b"[]"),
            self.connection_id,
            request_key,
            request_sha,
            created_at_ns,
        )
        return self.registry.create(binding)

    def _resolve(self, params: Mapping[str, Any]) -> AcpSessionBinding:
        session_id = _identifier(params["sessionId"], "sessionId")
        binding = self.registry.resolve(session_id)
        self._normalize_cwd(binding.cwd)
        return binding

    def _notify(self, session_id: str, update: Mapping[str, Any]) -> None:
        message = {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": session_id, "update": dict(update)},
        }
        self.send_notification(_canonical_json(message))

    def _message_update(
        self,
        session_id: str,
        *,
        role: str,
        text: str,
        message_id: str,
    ) -> None:
        if role not in {"user", "agent"}:
            raise ValueError("ACP message role is unsupported")
        self._notify(
            session_id,
            {
                "sessionUpdate": f"{role}_message_chunk",
                "content": {"type": "text", "text": text},
                "messageId": message_id,
            },
        )

    @staticmethod
    def _prompt_text(value: Any) -> str:
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_ACP_PROMPT_BLOCKS:
            raise ValueError("prompt must be a bounded nonempty array")
        pieces: list[str] = []
        for index, item in enumerate(value):
            block = _strict_object(
                item,
                f"prompt[{index}]",
                required=("type",),
                optional=(
                    "text",
                    "name",
                    "uri",
                    "description",
                    "mimeType",
                    "size",
                    "title",
                    "annotations",
                    "_meta",
                ),
            )
            kind = block["type"]
            if kind == "text":
                text = block.get("text")
                if not isinstance(text, str) or not text:
                    raise ValueError("text prompt blocks must contain nonempty text")
                allowed = {"type", "text", "annotations", "_meta"}
                if set(block) - allowed:
                    raise ValueError("text prompt block fields differ")
                pieces.append(text)
            elif kind == "resource_link":
                name = block.get("name")
                uri = block.get("uri")
                if not isinstance(name, str) or not name or len(name) > 512:
                    raise ValueError("resource link name is outside its bound")
                if not isinstance(uri, str) or not uri or len(uri) > MAX_ACP_URI_CHARS:
                    raise ValueError("resource link URI is outside its bound")
                if any(ord(char) < 32 for char in uri):
                    raise ValueError("resource link URI contains control characters")
                allowed = {
                    "type",
                    "name",
                    "uri",
                    "description",
                    "mimeType",
                    "size",
                    "title",
                    "annotations",
                    "_meta",
                }
                if set(block) - allowed:
                    raise ValueError("resource link fields differ")
                pieces.append(f"Resource link: {name} <{uri}>")
            else:
                raise ValueError("prompt content type was not advertised")
        prompt = "\n\n".join(pieces)
        if len(prompt) > MAX_ACP_PROMPT_CHARS:
            raise ValueError("prompt exceeds its character bound")
        return prompt

    def _initialize(self, params: Mapping[str, Any]) -> dict[str, Any]:
        version = params["protocolVersion"]
        if isinstance(version, bool) or not isinstance(version, int) or not 0 <= version <= 65535:
            raise ValueError("protocolVersion must be an unsigned 16-bit integer")
        for field in ("clientCapabilities", "clientInfo", "_meta"):
            if field in params and params[field] is not None and not isinstance(
                params[field], Mapping
            ):
                raise ValueError(f"{field} must be an object or null")
        self._initialized = True
        self._emit_log(
            "acp.connection.initialized",
            "Stable ACP v1 connection initialized",
            details={"client_protocol_version": version, "negotiated_version": 1},
            outcome="accepted",
        )
        return {
            "protocolVersion": ACP_PROTOCOL_VERSION,
            "agentCapabilities": {
                "loadSession": True,
                "promptCapabilities": {
                    "image": False,
                    "audio": False,
                    "embeddedContext": False,
                },
                "mcpCapabilities": {"http": False, "sse": False},
                "sessionCapabilities": {},
                "auth": {},
            },
            "authMethods": [],
            "agentInfo": {
                "name": ACP_SERVER_NAME,
                "title": "Agent Rocko",
                "version": ACP_SERVER_VERSION,
            },
        }

    def _new_session(
        self, params: Mapping[str, Any], rpc_id: str | int
    ) -> dict[str, Any]:
        self._empty_optional_integrations(params)
        binding, replayed = self._binding(params, rpc_id)
        self._emit_log(
            "acp.session.bound",
            "ACP session bound to canonical Agent Rocko identity",
            session_id=binding.session_id,
            details={
                "cwd_sha256": _sha256(binding.cwd.encode()),
                "binding_replayed": replayed,
            },
            outcome="replayed" if replayed else "created",
        )
        return {"sessionId": binding.session_id}

    def _load_session(self, params: Mapping[str, Any]) -> dict[str, Any]:
        self._empty_optional_integrations(params)
        binding = self._resolve(params)
        requested_cwd = self._normalize_cwd(params["cwd"])
        if str(requested_cwd) != binding.cwd:
            raise AcpSessionConflict("session/load cwd differs from durable binding")
        events = self.runtime.store.read_stream(session_stream_id(binding.session))
        count = 0
        for event in events:
            if event.event_type not in {"chat.user.message", "chat.assistant.message"}:
                continue
            content = event.payload.get("content")
            if not isinstance(content, str):
                raise AcpServerError("canonical chat message content is invalid")
            role = "user" if event.event_type == "chat.user.message" else "agent"
            self._message_update(
                binding.session_id,
                role=role,
                text=content,
                message_id=event.event_id,
            )
            count += 1
        self._emit_log(
            "acp.session.loaded",
            "Canonical Agent Rocko session replayed through ACP",
            session_id=binding.session_id,
            details={"message_count": count},
            outcome="loaded",
        )
        return {}

    def _prompt(
        self, params: Mapping[str, Any], rpc_id: str | int,
        *, on_prompt_ready: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        binding = self._resolve(params)
        prompt = self._prompt_text(params["prompt"])
        request_material = self._request_material(
            self.connection_id + ":" + binding.session_id,
            "session/prompt",
            rpc_id,
        )
        request_id = "acp-prompt-" + _sha256(request_material)[:48]
        message_id = "acp-message-" + _sha256(request_material + b"\0response")[:48]
        cancellation = threading.Event()
        with self._active_lock:
            if self._closed:
                raise AcpServerError("ACP connection is closed")
            if binding.session_id in self._active:
                raise AcpServerError("ACP session already has an active prompt")
            self._active[binding.session_id] = cancellation
        streamed_parts: list[str] = []

        def stream(event: ModelStreamEvent) -> None:
            if event.delta:
                streamed_parts.append(event.delta)
                self._message_update(
                    binding.session_id,
                    role="agent",
                    text=event.delta,
                    message_id=message_id,
                )

        try:
            # The stdio reader can now deliver cancellation, including one
            # sent immediately after this request, before inference starts.
            if on_prompt_ready is not None:
                on_prompt_ready()
            self._emit_log(
                "acp.prompt.started",
                "ACP prompt admitted to the canonical model runtime",
                session_id=binding.session_id,
                details={
                    "request_id": request_id,
                    "prompt_sha256": _sha256(prompt.encode()),
                    "prompt_chars": len(prompt),
                },
                outcome="started",
            )
            worker = self.runtime.worker
            route = getattr(worker, "route", None)
            scope = getattr(worker, "limits_scope", None)
            with freeze_route_bytes_per_token(route, route_bytes_per_token(route, scope), scope=scope):
                outcome = self.runtime.chat(
                    binding.session,
                    request_id=request_id,
                    prompt=prompt,
                    cancellation=cancellation,
                    on_stream_event=stream,
                )
        except ModelExecutionCancelled:
            self._emit_log(
                "acp.prompt.cancelled",
                "ACP prompt cancellation reached a canonical terminal receipt",
                session_id=binding.session_id,
                details={"request_id": request_id},
                outcome="cancelled",
                level="WARNING",
            )
            return {"stopReason": "cancelled"}
        finally:
            with self._active_lock:
                if self._active.get(binding.session_id) is cancellation:
                    del self._active[binding.session_id]
        trailing = _trailing_stream_update("".join(streamed_parts), outcome.result.content)
        if trailing:
            self._message_update(
                binding.session_id,
                role="agent",
                text=trailing,
                message_id=message_id,
            )
        self._emit_log(
            "acp.prompt.completed",
            "ACP prompt completed through the canonical model runtime",
            session_id=binding.session_id,
            details={
                "request_id": request_id,
                "response_sha256": outcome.result.response_sha256,
                "replayed": outcome.replayed,
            },
            outcome="completed",
        )
        stop_reason = "max_tokens" if getattr(outcome.result, "finish_reason", None) == "length" else "end_turn"
        return {"stopReason": stop_reason}

    def close(self) -> None:
        """Fence late admission and cancel this connection's active work."""
        with self._active_lock:
            self._closed = True
            for signal in self._active.values():
                signal.set()

    def _cancel(self, params: Mapping[str, Any]) -> None:
        session_id = _identifier(params["sessionId"], "sessionId")
        self.registry.resolve(session_id)
        with self._active_lock:
            signal = self._active.get(session_id)
            active = signal is not None
            if signal is not None:
                signal.set()
        self._emit_log(
            "acp.prompt.cancel.requested",
            "ACP cooperative prompt cancellation requested",
            session_id=session_id,
            details={"active_prompt": active},
            outcome="cancel_requested" if active else "no_active_prompt",
            level="WARNING" if active else "INFO",
        )

    @staticmethod
    def _error(rpc_id: Any, kind: str, message: str) -> bytes:
        return _canonical_json(
            {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {"code": ACP_JSONRPC_ERRORS[kind], "message": message},
            }
        )

    @staticmethod
    def _success(rpc_id: str | int, result: Mapping[str, Any]) -> bytes:
        return _canonical_json({"jsonrpc": "2.0", "id": rpc_id, "result": dict(result)})

    def handle_json(
        self, value: bytes | str, *, on_prompt_ready: Callable[[], None] | None = None,
    ) -> bytes | None:
        """Handle one ACP JSON-RPC request or notification.

        A valid ``session/cancel`` notification returns ``None`` as required by
        JSON-RPC. Protocol output notifications use the injected callback.
        """

        try:
            request = loads_bounded_json(value, max_bytes=MAX_ACP_REQUEST_BYTES)
        except Exception:
            return self._error(None, "parse_error", "ACP request could not be parsed")
        try:
            envelope = _strict_object(
                request,
                "JSON-RPC request",
                required=("jsonrpc", "method"),
                optional=("id", "params"),
            )
            if envelope["jsonrpc"] != "2.0":
                raise ValueError("jsonrpc must equal 2.0")
            method = envelope["method"]
            if not isinstance(method, str):
                raise ValueError("method must be text")
            notification = "id" not in envelope
            rpc_id = None if notification else _rpc_id(envelope["id"])
            params = envelope.get("params", {})
            if not isinstance(params, Mapping):
                raise ValueError("params must be an object")
        except Exception:
            safe_id = None
            if isinstance(request, Mapping) and "id" in request:
                try:
                    safe_id = _rpc_id(request["id"])
                except Exception:
                    safe_id = None
            return self._error(
                safe_id,
                "invalid_request",
                "ACP JSON-RPC envelope is invalid",
            )

        try:
            if method == "initialize":
                if notification:
                    raise ValueError("initialize must be a request")
                normalized = _strict_object(
                    params,
                    "initialize params",
                    required=("protocolVersion",),
                    optional=("clientCapabilities", "clientInfo", "_meta"),
                )
                result = self._initialize(normalized)
            else:
                if not self._initialized:
                    if notification:
                        return None
                    return self._error(rpc_id, "not_initialized", "ACP connection is not initialized")
                if method == "session/new":
                    if notification:
                        raise ValueError("session/new must be a request")
                    normalized = _strict_object(
                        params,
                        "session/new params",
                        required=("cwd", "mcpServers"),
                        optional=("additionalDirectories", "_meta"),
                    )
                    result = self._new_session(normalized, rpc_id)
                elif method == "session/load":
                    if notification:
                        raise ValueError("session/load must be a request")
                    normalized = _strict_object(
                        params,
                        "session/load params",
                        required=("mcpServers", "cwd", "sessionId"),
                        optional=("additionalDirectories", "_meta"),
                    )
                    result = self._load_session(normalized)
                elif method == "session/prompt":
                    if notification:
                        raise ValueError("session/prompt must be a request")
                    normalized = _strict_object(
                        params,
                        "session/prompt params",
                        required=("sessionId", "prompt"),
                        optional=("_meta",),
                    )
                    result = self._prompt(normalized, rpc_id, on_prompt_ready=on_prompt_ready)
                elif method == "session/cancel":
                    if not notification:
                        raise ValueError("session/cancel must be a notification")
                    normalized = _strict_object(
                        params,
                        "session/cancel params",
                        required=("sessionId",),
                        optional=("_meta",),
                    )
                    self._cancel(normalized)
                    return None
                else:
                    if notification:
                        return None
                    return self._error(rpc_id, "method_not_found", "ACP method is unsupported")
        except (KeyError, PermissionError, AcpSessionConflict, TypeError, ValueError):
            if notification:
                return None
            return self._error(rpc_id, "invalid_params", "ACP parameters were rejected")
        except Exception as exc:
            self._emit_log(
                "acp.request.failed",
                "ACP projection failed closed",
                details={"method": method, "error_type": type(exc).__name__},
                outcome="failed",
                level="ERROR",
            )
            if notification:
                return None
            return self._error(rpc_id, "internal_error", "ACP request failed")
        return self._success(rpc_id, result)


__all__ = [
    "ACP_PROTOCOL_VERSION",
    "ACP_SERVER_NAME",
    "ACP_SERVER_VERSION",
    "ACP_SESSION_BINDING_SCHEMA_VERSION",
    "AcpServerError",
    "AcpSessionBinding",
    "AcpSessionConflict",
    "AcpSessionRegistry",
    "AgentRockoAcpServer",
    "MAX_ACP_PROMPT_BLOCKS",
    "MAX_ACP_PROMPT_CHARS",
    "MAX_ACP_REQUEST_BYTES",
    "MAX_ACP_RESPONSE_BYTES",
]
