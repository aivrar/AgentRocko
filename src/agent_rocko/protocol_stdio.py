"""Bounded stdio entrypoints for the canonical Agent Rocko MCP and ACP projections.

The transport owns newline framing only.  MCP, ACP, model execution, durable
state, and authorization remain with their existing authorities.
"""

from __future__ import annotations

import hashlib
import os
import queue
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Any

from .acp_server import (
    MAX_ACP_REQUEST_BYTES,
    MAX_ACP_RESPONSE_BYTES,
    AcpSessionRegistry,
    AgentRockoAcpServer,
    _rpc_id,
)
from .bounded_json import loads_bounded_json
from .distro_containment import DistroProcessContainment
from .harness_bootstrap import HarnessBootstrap, model_harness_from_environment
from .headless_harness_api import (
    HEADLESS_METHODS,
    AgentRockoHeadlessApi,
    HeadlessCallerAuthority,
)
from .mcp_server import (
    MAX_MCP_REQUEST_BYTES,
    MAX_MCP_RESPONSE_BYTES,
    AgentRockoMcpServer,
)
from .operation_debug_log import OperationDebugLog
from .orchestrator_fabric import OrchestratorFabric
from .product_source import resolve_product_source_root


class ProtocolStdioError(RuntimeError):
    """A bounded stdio transport or composition failed closed."""


class JsonLineWriter:
    """Thread-safe JSON-line writer shared by responses and notifications."""

    def __init__(self, stream: BinaryIO, *, max_message_bytes: int) -> None:
        if not callable(getattr(stream, "write", None)) or not callable(
            getattr(stream, "flush", None)
        ):
            raise TypeError("stream must be a writable binary stream")
        if (
            isinstance(max_message_bytes, bool)
            or not isinstance(max_message_bytes, int)
            or max_message_bytes < 1
        ):
            raise ValueError("max_message_bytes must be positive")
        self.stream = stream
        self.max_message_bytes = max_message_bytes
        self._lock = threading.Lock()

    def write(self, payload: bytes) -> None:
        if not isinstance(payload, bytes):
            raise TypeError("protocol payload must be bytes")
        if not payload:
            return
        if len(payload) > self.max_message_bytes:
            raise ProtocolStdioError("protocol response exceeds its byte bound")
        if b"\n" in payload or b"\r" in payload:
            raise ProtocolStdioError("protocol response is not one JSON line")
        with self._lock:
            remaining = memoryview(payload + b"\n")
            while remaining:
                written = self.stream.write(remaining)
                if written is None or written <= 0:
                    raise ProtocolStdioError("protocol output stopped accepting bytes")
                remaining = remaining[written:]
            self.stream.flush()


class _PipeLines:
    """Bounded line buffering owned by the input thread, not sys.stdin's lock.

    The underlying raw pipe read releases the GIL without holding CPython's
    buffered-stdio lock across process shutdown after a broken connection.
    """
    def __init__(self, raw):
        self.raw = raw
        self.pending = bytearray()

    def readline(self, limit):
        while True:
            newline = self.pending.find(b"\n", 0, limit)
            if newline >= 0 or len(self.pending) >= limit:
                end = newline + 1 if newline >= 0 else limit
                line = bytes(self.pending[:end])
                del self.pending[:end]
                return line
            chunk = self.raw.read(min(64 * 1024, limit - len(self.pending)))
            if not chunk:
                line = bytes(self.pending)
                self.pending.clear()
                return line
            self.pending.extend(chunk)


def serve_json_lines(
    handler: Callable[[bytes], bytes | None],
    input_stream: BinaryIO,
    writer: JsonLineWriter,
    *,
    max_request_bytes: int,
) -> int:
    """Serve bounded newline-delimited JSON until clean EOF.

    The function is deliberately sequential.  Protocol implementations own
    cancellation and streaming, while a single connection never races its own
    initialization or request order.
    """

    if not callable(handler):
        raise TypeError("handler must be callable")
    if not callable(getattr(input_stream, "readline", None)):
        raise TypeError("input_stream must be a readable binary stream")
    if (
        isinstance(max_request_bytes, bool)
        or not isinstance(max_request_bytes, int)
        or max_request_bytes < 1
    ):
        raise ValueError("max_request_bytes must be positive")
    handled = 0
    while True:
        line = input_stream.readline(max_request_bytes + 2)
        if not line:
            return handled
        if not isinstance(line, bytes):
            raise TypeError("protocol input must be a binary stream")
        terminated = line.endswith(b"\n")
        payload = line[:-1] if terminated else line
        if payload.endswith(b"\r"):
            payload = payload[:-1]
        if len(payload) > max_request_bytes or not terminated:
            # The connection is rejected, so waiting for the rest of an
            # unterminated record only delays cancellation and cleanup.
            raise ProtocolStdioError("protocol request exceeds its byte bound")
        if not payload:
            raise ProtocolStdioError("blank protocol records are invalid")
        response = handler(payload)
        if response is not None:
            writer.write(response)
        handled += 1


def _environment_root(name: str, fallback: Path, *, must_exist: bool) -> Path:
    path = Path(os.environ.get(name, str(fallback))).resolve(strict=must_exist)
    if must_exist and (not path.is_dir() or path.is_symlink()):
        raise ProtocolStdioError(f"{name} must name a real directory")
    return path


def serve_acp_json_lines(
    server: AgentRockoAcpServer, input_stream: BinaryIO, writer: JsonLineWriter,
    *, drain_timeout_seconds: float = 10.0,
) -> int:
    """Keep cancellation readable while one bounded prompt runs per connection.

    Short lifecycle requests stay ordered on the control thread. There is no
    prompt queue; another prompt receives a busy response. One bounded input
    queue lets output failure end the connection even if stdin stays open.
    The admission handshake prevents an immediate cancel racing registration.
    """
    if (isinstance(drain_timeout_seconds, bool) or not isinstance(drain_timeout_seconds, (int, float))
            or not 0 < drain_timeout_seconds <= 30):
        raise ValueError("ACP drain timeout is outside its bound")
    worker = None
    prompt_returned = threading.Event()
    failures = []
    incoming = queue.Queue(maxsize=1)
    stopped = threading.Event()

    def post(value):
        while not stopped.is_set():
            try:
                incoming.put(value, timeout=.1)
                return True
            except queue.Full:
                continue
        return False

    def read_input():
        def receive(payload):
            if not post((payload, None)):
                raise InterruptedError("ACP input closed")
        try:
            serve_json_lines(receive, input_stream, writer, max_request_bytes=MAX_ACP_REQUEST_BYTES)
        except Exception as exc:
            post((None, exc))
        else:
            post((None, None))

    # A blocked stdin pipe read cannot be interrupted portably. This daemon
    # owns no model/resources; CLI process exit closes that pipe after failure.
    # The input queue and active model work are bounded independently.
    reader = threading.Thread(target=read_input, name="ar-acp-input", daemon=True)

    def check_failure():
        if failures:
            raise ProtocolStdioError("ACP prompt transport failed") from failures[0]

    def dispatch(payload):
        nonlocal worker
        check_failure()
        try:
            request = loads_bounded_json(payload, max_bytes=MAX_ACP_REQUEST_BYTES)
        except (TypeError, ValueError, RecursionError):
            return server.handle_json(payload)
        if not isinstance(request, dict) or request.get("method") not in ("session/prompt", "session/load"):
            return server.handle_json(payload)
        if worker is not None and prompt_returned.is_set():
            worker.join(drain_timeout_seconds)
            check_failure()
            if worker.is_alive():
                raise ProtocolStdioError("ACP prompt response did not finish writing")
        if worker is not None and worker.is_alive():
            try:
                rpc_id = _rpc_id(request.get("id"))
            except ValueError:
                # Invalid envelopes and notifications still use the normal
                # protocol validator and cannot invoke an additional prompt/load.
                return server.handle_json(payload)
            return server._error(rpc_id, "internal_error", "ACP connection has an active prompt; cancel it or wait for completion")
        if request.get("method") == "session/load":
            return server.handle_json(payload)
        ready = threading.Event()
        prompt_returned.clear()

        def run_prompt():
            try:
                response = server.handle_json(payload, on_prompt_ready=ready.set)
                # Publish completion before the peer can read the terminal reply.
                prompt_returned.set()
                if response is not None:
                    writer.write(response)
            except Exception as exc:
                failures.append(exc)
            finally:
                ready.set()  # Invalid requests also release the reader.

        worker = threading.Thread(target=run_prompt, name="ar-acp-prompt", daemon=True)
        worker.start()
        if not ready.wait(drain_timeout_seconds):
            raise ProtocolStdioError("ACP prompt admission did not complete")
        check_failure()
        return None

    try:
        reader.start()
        handled = 0
        while True:
            check_failure()
            try:
                payload, error = incoming.get(timeout=.1)
            except queue.Empty:
                continue
            if error is not None:
                raise error
            if payload is None:
                return handled
            response = dispatch(payload)
            if response is not None:
                writer.write(response)
            handled += 1
    finally:
        stopped.set()
        server.close()
        if worker is not None and worker.ident is not None:
            worker.join(drain_timeout_seconds)
            if worker.is_alive():
                raise ProtocolStdioError("ACP prompt did not stop after transport closure")
        if reader.ident is not None:
            reader.join(.1)
        check_failure()


def _state_and_log_roots() -> tuple[Path, Path]:
    if os.name == "posix":
        default_state = Path("/var/lib/agent-rocko")
        default_log = Path("/var/log/agent-rocko")
    else:
        default_state = Path.cwd() / "state"
        default_log = Path.cwd() / "logs"
    state_root = _environment_root("AR_STATE_ROOT", default_state, must_exist=False)
    log_root = _environment_root("AR_LOG_ROOT", default_log, must_exist=False)
    state_root.mkdir(parents=True, exist_ok=True)
    log_root.mkdir(parents=True, exist_ok=True)
    return state_root, log_root


def _bridge_identity(protocol: str) -> str:
    material = f"{protocol}:{os.getpid()}:{time.time_ns()}".encode("ascii")
    return f"{protocol}-stdio-{hashlib.sha256(material).hexdigest()[:24]}"


@dataclass(frozen=True)
class McpStdioComposition:
    server: AgentRockoMcpServer
    fabric: OrchestratorFabric


def compose_mcp_stdio() -> McpStdioComposition:
    """Compose a local-operator, read-only MCP view of canonical AR state."""

    state_root, log_root = _state_and_log_roots()
    source_root = resolve_product_source_root()
    caller_id = os.environ.get("AR_MCP_CALLER_ID", "user").strip() or "user"
    fabric = OrchestratorFabric(
        state_root=state_root,
        source_root=source_root,
        build_id=os.environ.get("AR_BUILD_ID", "release-0.1.0"),
        instance_id=_bridge_identity("mcp"),
        resource_broker=None,
        harness=None,
        operation_log=OperationDebugLog(log_root / "protocols" / "mcp"),
    )
    startup_authority = fabric.history_authority(caller_id)
    for binding in startup_authority.chat_bindings(fabric.agent_graph):
        fabric.historical_archive.refresh(binding)
    readable_methods = (
        "agent_graph.list",
        "agent_graph.get",
        "implementation.search",
        "implementation.describe",
        "implementation.capability",
        "implementation.status",
        "history.search",
        "history.recall",
        "history.status",
        "events.page",
    )
    if not set(readable_methods) <= set(HEADLESS_METHODS):  # pragma: no cover
        raise ProtocolStdioError("MCP read policy references an unsupported method")
    def current_authority() -> HeadlessCallerAuthority:
        # Refresh grants and expiry, not the archive, on each request. Revoking a
        # share must take effect without disconnecting this stdio client.
        current = fabric.history_authority(caller_id)
        return HeadlessCallerAuthority(
            caller_id=caller_id,
            allowed_methods=readable_methods,
            visible_capsule_ids=current.readable_capsule_ids,
            readable_operation_ids=(),
            controllable_operation_ids=(),
            readable_stream_ids=current.readable_stream_ids,
            historical_query_allowed=True,
            implementation_query_allowed=True,
        )

    api = AgentRockoHeadlessApi(
        authority=current_authority(),
        authority_resolver=current_authority,
        event_store=fabric.event_store,
        agent_graph=fabric.agent_graph,
        implementation_graph=fabric.implementation_graph,
        historical_archive=fabric.historical_archive,
    )
    return McpStdioComposition(
        AgentRockoMcpServer(api, operation_log=fabric.operation_log),
        fabric,
    )


@dataclass(frozen=True)
class AcpStdioComposition:
    server: AgentRockoAcpServer
    harness: HarnessBootstrap
    containment: DistroProcessContainment

    def stop_owned_processes(self) -> None:
        _, survivors, backend_survivors = self.containment.stop_all(
            observed_at_ns=max(time.time_ns(), 1),
            graceful_timeout_seconds=5.0,
            force_timeout_seconds=2.0,
        )
        if survivors or backend_survivors:
            raise ProtocolStdioError("ACP stdio shutdown left an owned process")
        self._remove_lifecycle_store()

    def _remove_lifecycle_store(self) -> None:
        """This connection's own process registry has no reader once nothing it registered is left running."""
        _remove_acp_lifecycle_store(Path(self.containment.database_path))


def _remove_acp_lifecycle_store(database: Path) -> None:
    """Remove an acp-stdio-*.sqlite3 lifecycle registry and any SQLite sidecar files."""
    if not database.name.startswith("acp-stdio-") or database.suffix != ".sqlite3":
        return
    for path in (
        database,
        database.with_name(database.name + "-journal"),
        database.with_name(database.name + "-wal"),
        database.with_name(database.name + "-shm"),
    ):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass  # A leftover file is harmless; every process is already stopped.


def _acp_workspace_roots(repository_root: Path) -> tuple[Path, ...]:
    configured = os.environ.get("AR_ACP_WORKSPACE_ROOTS", "").strip()
    values = (str(repository_root),) if not configured else tuple(
        item for item in configured.split(os.pathsep) if item
    )
    roots = tuple(Path(item).resolve(strict=True) for item in values)
    if not roots or len(roots) != len(set(roots)):
        raise ProtocolStdioError("ACP workspace roots must be nonempty and unique")
    return roots


def compose_acp_stdio(writer: JsonLineWriter) -> AcpStdioComposition:
    """Compose ACP over the one configured model harness and owned children."""

    if not isinstance(writer, JsonLineWriter):
        raise TypeError("writer must be a JsonLineWriter")
    state_root, log_root = _state_and_log_roots()
    bridge_id = _bridge_identity("acp")
    operation_log = OperationDebugLog(log_root / "protocols" / "acp")
    containment = DistroProcessContainment(
        state_root / "lifecycle" / f"{bridge_id}.sqlite3",
        distro_instance_id=bridge_id,
        operation_log=operation_log,
    )
    try:
        harness = model_harness_from_environment(containment=containment)
        server = AgentRockoAcpServer(
            runtime=harness.runtime,
            registry=AcpSessionRegistry(
                state_root / "harness" / "acp-session-bindings.sqlite3"
            ),
            connection_id=bridge_id,
            build_id=os.environ.get("AR_BUILD_ID", "release-0.1.0"),
            instance_id=bridge_id,
            workspace_roots=_acp_workspace_roots(harness.repository_root),
            send_notification=writer.write,
            operation_log=operation_log,
        )
    except BaseException:
        try:
            _, survivors, backend_survivors = containment.stop_all(
                observed_at_ns=max(time.time_ns(), 1),
                graceful_timeout_seconds=5.0,
                force_timeout_seconds=2.0,
            )
        except Exception:
            survivors, backend_survivors = ("unknown",), ()
        if not survivors and not backend_survivors:
            _remove_acp_lifecycle_store(Path(containment.database_path))
        raise
    return AcpStdioComposition(server, harness, containment)


def _binary_standard_stream(name: str) -> BinaryIO:
    stream: Any = getattr(sys, name)
    return getattr(stream, "buffer", stream)


def mcp_stdio_main(argv: Sequence[str] | None = None) -> int:
    """Run the installed MCP stdio entrypoint; stdout remains protocol-only."""

    selected_argv = tuple(sys.argv[1:] if argv is None else argv)
    if selected_argv:
        print("error: MCP stdio accepts no arguments", file=sys.stderr)
        return 2
    try:
        composition = compose_mcp_stdio()
        writer = JsonLineWriter(
            _binary_standard_stream("stdout"),
            max_message_bytes=MAX_MCP_RESPONSE_BYTES,
        )
        serve_json_lines(
            composition.server.handle_json,
            _binary_standard_stream("stdin"),
            writer,
            max_request_bytes=MAX_MCP_REQUEST_BYTES,
        )
        return 0
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def acp_stdio_main(argv: Sequence[str] | None = None) -> int:
    """Run the installed ACP stdio entrypoint and stop every owned child."""

    selected_argv = tuple(sys.argv[1:] if argv is None else argv)
    if selected_argv:
        print("error: ACP stdio accepts no arguments", file=sys.stderr)
        return 2
    composition: AcpStdioComposition | None = None
    result = 0
    try:
        input_stream = _binary_standard_stream("stdin")
        output_stream = _binary_standard_stream("stdout")
        # Only this standalone threaded transport uses raw standard pipes.
        # In-memory callers retain their existing binary stream interface.
        if hasattr(input_stream, "raw"):
            input_stream = _PipeLines(input_stream.raw)
        writer = JsonLineWriter(
            getattr(output_stream, "raw", output_stream),
            max_message_bytes=MAX_ACP_RESPONSE_BYTES,
        )
        composition = compose_acp_stdio(writer)
        serve_acp_json_lines(
            composition.server,
            input_stream,
            writer,
        )
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        result = 1
    finally:
        if composition is not None:
            try:
                composition.stop_owned_processes()
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                print(
                    f"error: ACP cleanup {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )
                result = 1
    return result


__all__ = [
    "AcpStdioComposition",
    "JsonLineWriter",
    "McpStdioComposition",
    "ProtocolStdioError",
    "acp_stdio_main",
    "compose_acp_stdio",
    "compose_mcp_stdio",
    "mcp_stdio_main",
    "serve_json_lines",
    "serve_acp_json_lines",
]
