"""Road line 5 (step 5a): AR's chat tools for Rocko's turn on its CLI's own tools, as an MCP server.

The CLI (Claude, in AR's job sandbox) reaches this server through line 4's bridge (job_tool_bridge.py) on the turn's
socket. Every rule stays on AR's side and in AR's existing tool path:
- tools/list is the context-sized page AR's own loop would advertise for this turn (with tool.catalog_page and
  tool.schema); a tool that a successful tool.schema call names is added, as the loop promotes it, and the CLI is
  told the list changed.
- tools/call becomes a mediated invocation for the chat's own workload, lease and routing binding and runs through the
  executor's existing `execute` (validation, Full auto or a person's approval, prepared and terminal records, rows,
  replay). Nothing here prepares, approves or runs a tool itself.
- The caller is the chat's capsule, fixed when the server is made; nothing the CLI sends changes it.
- The invocation id is fixed per call: the turn's request, the tool, the exact arguments, and how many times this same
  call came before in the turn. A rerun of the turn (after a restart) asks the same calls in order and gets the saved
  outcomes back; the executor never runs a call twice under one id.
- A call that needs a person's card (5b): with the turn's control, the server holds the CLI's call open on the card
  the executor itself wrote (the same pending card AR's loop shows; the server's authority passes `authorize` and the
  real refusals through untouched). The call waits for the page's Approve or Decline, which use the existing control
  (no second way to approve: nothing here approves). Approved: the call runs once through `execute`. Otherwise the
  executor's own saved refusal goes back as that tool's result and the turn goes on. The wait is bounded by
  min(chat_approval_answer_minutes, the turn's own budget, the job's limit, MAX_HOLD_SECONDS) less HOLD_MARGIN_SECONDS;
  at its end, or at a Stop, the card is declined "not_answered" through control.decline, so a finished or stopped
  turn leaves no card pending. While it waits the call is in HELD (this process only, so a restart leaves nothing
  held): the page's Approve and Decline then answer resume_required false, the chat's activity marks the request,
  and the job's watch gets a pulse (`on_card`) for exactly that time. Without a control (step 5a) a card is refused
  with the needs-card words; the executor's existing refusal path writes the call's deny terminal. The turn's shared
  executor is never changed.
- The request's own tool call limit applies: past it a call is not run and the CLI is told so.
- Each call that ran is kept, bounded, in the turn's AR-private record of completed calls (`done_path`) as its id,
  tool and action only (never its arguments or answer), so a cut turn's close can name its steps.
- The calls feed the loop's own turn record (owner_turn_record.TurnRecord), for the reply check at the turn's end.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import queue
import re
import socket
import stat
import struct
import threading
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Mapping

from .execution_archive_sources import execution_record_id
from .job_tool_server import (MAX_CONNECTIONS, NO_ROW, PROTOCOL_VERSIONS, _CLOSED, _Connection, EndedCalls, _error,
                              _result, _text, call_key, ended_entry)
from .log_failure_note import note_failure
from .job_tool_bridge import GUARD_PREFIX
from .mediated_context_rollover import CURRENT_CONTEXT_VERSION
from .mediated_model_tools import (MediatedModelToolTurnRunner, _DISCOVERY_TOOL_IDS, _hash_id, archive_tool_result,
                                  archived_tool_body, bounded_tool_result_message, logged_failure,
                                  record_unarchived_tool_delivery)
from .mediated_tool_builtin import mediated_tool_invocation_for_binding
from .mediated_tool_contracts import (APPROVAL_LAPSE_CODES, MediatedToolApprovalRequired,
                                      MediatedToolExecutionError, MediatedToolIndeterminate,
                                      MediatedToolPermissionDenied)
from .model_provider import ModelMessage
from .model_tool_contracts import ModelToolCall
from .owner_turn_record import TurnRecord

ROW = "chat_tools.call"
# A call row's outcome as the chat activity's status; any other outcome (a refusal, a decline) shows as failed.
# The live rows go to the page off the call's path: a bounded hand-off to one sender per server. A row that does not fit
# is dropped; a page that stops reading never delays a call. The sender ends when idle and at stop().
ACTIVITY_QUEUE = 64
ACTIVITY_IDLE_SECONDS = 2.0
ACTIVITY_STOP_SECONDS = 5.0
_ACTIVITY_END = object()
_ACTIVITY_STATUS = {"succeeded": "completed", "replayed": "completed", "stopped": "cancelled",
                    "not_confirmed": "unconfirmed", "left_pending": "unconfirmed"}
CONTEXT_READER = "context.read_tool_result"  # AR's loop serves it from its own context; a CLI keeps its own.
_DISCOVERY_STAGES = ("listening", "socket_reached", "initialize_received", "initialized",
                     "list_requested", "list_undelivered", "list_delivered")
NEEDS_CARD = ("Not run: this call needs the person's approval card, which a turn on your own tools does not show. "
              "Tell the person what you wanted to do and why; they can do it in an ordinary turn.")
NOT_CONFIRMED = ("Not run: an earlier run of this exact call cannot be confirmed, so it is not run again. Tell the "
                 "person, and continue without it.")
STOPPED = "Not run: the turn was stopped."
OVER_LIMIT = ("Not run: this turn has used all {limit} of its tool calls. Finish with what you have and tell the person "
              "what is left to do.")
MAX_DONE = 64  # Completed calls kept in the record (a turn's own limit is far lower).
CARD_ROW = "chat_tools.card"  # 5b: one row when a card is held, one when the hold ends (outcome: how).
CARD_ENDS = ("approved", "declined", "not_answered", "superseded", "stopped", "approved_stopped", "left_pending")
LAPSE_TRIES = 3  # 5b fix round (1): declines of a card the hold must close, before it is left to approve1's seed.
LAPSE_RETRY_SECONDS = 0.5
NOT_CLOSED = ("Not run: the person's approval card for this call could not be closed just now, so the call did not run. "
              "Tell the person, and continue without it.")
MAX_HOLD_SECONDS = 3600  # 5b: the longest one card is held; the CLI's own wait for an AR call is longer (claude_sdk_worker).
HOLD_MARGIN_SECONDS = 60  # 5b: what the turn keeps after a card's wait, to answer and close.
HOLD_POLL_SECONDS = 1.0
# 5b: the calls held on a card right now, in this process: (capsule id, request id) -> invocation id.
HELD: dict[tuple[str, str], str] = {}
_HELD_LOCK = threading.Lock()


def held_call(capsule_id: str, request_id: str) -> str | None:
    """5b: the invocation a live own-tools turn of this chat request holds on a card now, else None."""
    with _HELD_LOCK:
        return HELD.get((capsule_id, request_id))
TRAMPOLINE = "tool_invoke"
TRAMPOLINE_TOOL = {
    "name": TRAMPOLINE,
    "description": ("Call a tool that is already in this turn's tool list, or that tool_schema just promoted, by its "
                    "tool_id, for clients that do not refresh their tool list. It never admits a tool that "
                    "tool_schema has not promoted."),
    "inputSchema": {"type": "object",
                    "properties": {"tool_id": {"type": "string", "minLength": 1, "maxLength": 256},
                                   "arguments": {"type": "object"}},
                    "required": ["tool_id", "arguments"], "additionalProperties": False}}
TRAMPOLINE_REFUSAL = "Invalid tool_invoke: give exactly tool_id and arguments for a tool already in your list"
_UNSET = object()
PLAIN_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,64}")


class BoundedApprovalAuthority:
    """The real authority, with one difference: a call it neither authorizes nor refuses (a card) is refused with the
    needs-card words, unless the server holds cards (5b: `hold`), when the executor's own card path runs.
    `authorize` and the real refusals pass through unchanged."""

    def __init__(self, real, hold: bool = False) -> None:
        self.real = real
        self.hold = hold

    def authorize(self, invocation, *, previous=None):
        return None if self.real is None else self.real.authorize(invocation, previous=previous)

    def full_auto_refusal(self, invocation):
        refusal = getattr(self.real, "full_auto_refusal", None)
        reason = refusal(invocation) if refusal is not None else None
        return reason if reason else None if self.hold else NEEDS_CARD

    def __getattr__(self, name):
        if name in ("real", "hold"):
            raise AttributeError(name)
        return getattr(self.real, name)


class ChatToolServer:
    """One chat turn's AR tools. `page` is the turn's advertised (definitions, bindings by provider name); `catalog`
    is the whole catalog (for a tool.schema promotion); `workload` holds the turn's operation_id, workload_id,
    workload_attempt, lease_id and fencing_token (the runner's own)."""

    def __init__(self, socket_path: Path, *, capsule_id: str, request_id: str, executor, routing_binding, workload,
                 page: tuple, catalog, cancellation=None, record: Callable[[str, dict], None] | None = None,
                 clock_ns: Callable[[], int] = time.time_ns, max_calls: int | None = None,
                 done_path: Path | None = None, control=None, answer_seconds: float | None = None,
                 ends_at: float | None = None, clock: Callable[[], float] = time.monotonic,
                 on_stream_event: Callable[[Any], None] | None = None) -> None:
        if (not isinstance(capsule_id, str) or not capsule_id or capsule_id == "user" or "/" in capsule_id
                or not capsule_id.isprintable() or len(capsule_id) > 256):
            raise ValueError("a chat tool server needs the chat's own capsule id")
        if not isinstance(request_id, str) or not request_id or not request_id.isprintable():
            raise ValueError("a chat tool server needs the turn's request id")
        self.socket_path = Path(socket_path)
        self.capsule_id, self.request_id = capsule_id, request_id
        # The server's own view: the same executor, its authority wrapped (the shared executor stays as it is).
        self.executor = copy.copy(executor)
        self.executor.task_approval_authority = BoundedApprovalAuthority(getattr(executor, "task_approval_authority", None),
                                                              hold=control is not None)
        # 5b: the turn's control (its pending, status and decline), the setting's answer time and the job's own end
        # (monotonic); `on_card(True/False)` is the job watch's, set by the job runner.
        self.control, self.answer_seconds, self.ends_at, self.clock = control, answer_seconds, ends_at, clock
        self.on_card: Callable[[bool], None] | None = None
        self.routing_binding, self.workload = routing_binding, workload
        self.max_calls = max_calls
        self.done_path = None if done_path is None else Path(done_path)
        self.done = read_done(self.done_path)
        self.turn_record = TurnRecord()
        definitions, bindings = page
        self.catalog_ready = threading.Event()
        self.discovery_seconds = 20
        self.delivered_ns = None
        self.inference_permitted = False
        self.inference_refused = threading.Event()
        self.worker_hooks_ready = threading.Event()
        self.guard_inference = False
        self.catalog_delivery_failed = threading.Event()
        self.discovery_stage = "listening"
        self._definitions = {d.name: d for d in definitions if bindings[d.name].tool_id != CONTEXT_READER}
        self._bindings = {name: bindings[name] for name in self._definitions}
        self._catalog = catalog
        self.cancellation, self._record, self.clock_ns = cancellation, record, clock_ns
        self.ended = EndedCalls()  # STEP1-D (D1)
        self._seen: Counter = Counter()
        self._rpc_results = {}
        self._server_id = uuid.uuid4().hex
        self.counts = Counter()  # listed, calls, succeeded, failed, needs_card, not_confirmed, replayed, promoted
        self._stopping = threading.Event()
        self._listener: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._connections: set[socket.socket] = set()
        self._lock = threading.Lock()
        # One call at a time: the turn's calls are ordered, as the loop's are. Re-entrant (STEP1-D, F2): call() holds
        # it around _call() so each call's entry is added in the order the calls end.
        self._calling = threading.RLock()
        self._ended_row: dict | None = None
        # The chat's live activity: one "tool" row per call, as AR's own loop shows (the page counts these).
        self.on_stream_event = on_stream_event
        self._activity_started: dict[str, float] = {}
        self._rows: queue.Queue = queue.Queue(maxsize=ACTIVITY_QUEUE)
        self._rows_lock = threading.Lock()
        self._sender: threading.Thread | None = None
        self._rows_closed = False

    # Lifecycle (as line 4's job tool server) ------------------------------------------------------------------------
    def start(self) -> None:
        if self._listener is not None:
            raise RuntimeError("the chat tool server is already started")
        try:
            if stat.S_ISSOCK(os.lstat(self.socket_path).st_mode):
                os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        listener.listen(MAX_CONNECTIONS)
        listener.settimeout(0.2)
        self._listener = listener
        thread = threading.Thread(target=self._accept, name="ar-chat-tools", daemon=True)
        with self._lock:
            self._threads.append(thread)
        thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        self._stopping.set()
        self._end_rows()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        with self._lock:
            threads = list(self._threads)
        ends = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, ends - time.monotonic()))
        with self._lock:
            for connection in list(self._connections):
                try:
                    connection.close()
                except OSError:
                    pass
            self._connections.clear()
        try:
            if stat.S_ISSOCK(os.lstat(self.socket_path).st_mode):
                os.unlink(self.socket_path)
        except FileNotFoundError:
            pass

    def _accept(self) -> None:
        while not self._stopping.is_set():
            try:
                connection, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError as noted:
                if not self._stopping.is_set():  # At stop() the listener is closed on purpose: that is not a failure.
                    note_failure("chat_tools.accept_failed",
                                 "The turn's tool socket stopped accepting connections; the CLI gets no new tool calls this turn.",
                                 component="chat_tool_server", error=noted, code="accept_failed",
                                 correlation={"request_id": self.request_id})
                return
            try:
                _, uid, _ = struct.unpack("3i", connection.getsockopt(
                    socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            except OSError:
                try:
                    connection.close()
                except OSError:
                    pass
                continue
            with self._lock:
                self._threads = [t for t in self._threads if t.is_alive()]
                full = len(self._connections) >= MAX_CONNECTIONS
                if uid == os.getuid() and not full:
                    self._connections.add(connection)
                elif self.discovery_stage in ("listening", "peer_uid_refused", "connection_limit_reached"):
                    self.discovery_stage = "peer_uid_refused" if uid != os.getuid() else "connection_limit_reached"
            if uid != os.getuid() or full:
                connection.close()  # Only the turn's CLI (AR's own user, mapped into its sandbox) may connect.
                continue
            thread = threading.Thread(target=self._serve, args=(_Connection(connection),),
                                      name="ar-chat-tools-call", daemon=True)
            with self._lock:
                self._threads.append(thread)
            thread.start()

    def _serve(self, connection: _Connection) -> None:
        self._advance_discovery("socket_reached")
        expected_receipt = None
        try:
            while not self._stopping.is_set():
                line = connection.next_line(0.2)
                if line is _CLOSED:
                    return
                if line is None:
                    continue
                if line.startswith(GUARD_PREFIX):
                    connection.send({"permit": self._worker_permit(line[len(GUARD_PREFIX):])})
                    return
                receipt, _, stamp = line.partition(b" ") if expected_receipt is not None else (None, None, b"")
                if expected_receipt is not None and receipt == expected_receipt and stamp.isdigit() and len(stamp) <= 20:
                    with self._lock:
                        self.discovery_stage = "list_delivered"
                        if self.delivered_ns is None:
                            self.delivered_ns = int(stamp)  # Bridge clock immediately after the CLI pipe flush.
                        self.catalog_ready.set()
                    expected_receipt = None
                    continue
                try:
                    replies = self._handle(line)
                except Exception as noted:  # Never a dead connection the CLI waits on: it is told, and the turn goes on.
                    if not self._stopped():  # A Stop or the turn's end can cut a call short: that is not a failure.
                        note_failure("chat_tools.request_failed",
                                     "AR failed while handling one tool request from the CLI; the CLI was told Internal error and that call failed.",
                                     component="chat_tool_server", error=noted, code="request_handling_failed",
                                     correlation={"request_id": self.request_id,
                                                  "call_index": str(self.counts.get("calls", 0))})
                    replies = [_error(_message_id(line), -32603, "Internal error")]
                for reply in replies:
                    listing = "tools" in reply.get("result", {}) and not self.catalog_ready.is_set() and expected_receipt is None
                    if listing:
                        # The private bridge echoes this connection's nonce after flushing the list to CLI stdout.
                        confirmation = {"ar_confirm_tool_list": uuid.uuid4().hex}
                        expected_receipt = json.dumps(confirmation, separators=(",", ":")).encode()
                    if not connection.send(reply):
                        return
                    if listing and not connection.send(confirmation):
                        return
        finally:
            with self._lock:
                if expected_receipt is not None and not self.catalog_ready.is_set():
                    self.discovery_stage = "list_undelivered"
                    self.catalog_delivery_failed.set()
                self._connections.discard(connection.socket)
            connection.close()

    # MCP ------------------------------------------------------------------------------------------------------------
    def _worker_permit(self, frame: bytes) -> bool:
        parts = frame.split()
        if len(parts) != 2 or not parts[1].isdigit() or len(parts[1]) > 20:
            return False
        if parts[0] == b"hooks":
            self.worker_hooks_ready.set()
            return True
        if parts[0] == b"wait":
            end = time.monotonic() + self.discovery_seconds
            while not self._stopping.is_set() and (remaining := end - time.monotonic()) > 0:
                if self.catalog_ready.wait(min(.2, remaining)):
                    return True
            return False
        if parts[0] not in (b"prompt", b"stream", b"tool"):
            return False
        if self.discovery_stage == "list_requested":
            self.catalog_ready.wait(.2)  # The acknowledgement travels on a different socket. Compare source times below.
        observed = int(parts[1])
        with self._lock:
            if self.inference_refused.is_set():
                return False
            if (self.delivered_ns is None or not 0 < self.delivered_ns < observed <= time.monotonic_ns()
                    or parts[0] == b"tool" and not self.inference_permitted):
                self.inference_refused.set()  # Late delivery cannot validate an earlier inference or its tools.
                return False
            self.inference_permitted = True
            return True

    def _advance_discovery(self, stage: str) -> None:
        # The launcher probe, bridge reconnects and repeat requests can overlap.
        with self._lock:
            previous = self.discovery_stage
            if previous not in _DISCOVERY_STAGES or _DISCOVERY_STAGES.index(previous) < _DISCOVERY_STAGES.index(stage):
                self.discovery_stage = stage

    def _handle(self, line: bytes) -> list[dict]:
        try:
            message = json.loads(line)
        except (ValueError, UnicodeDecodeError) as noted:
            note_failure("chat_tools.request_unparsable",
                         "A request line from the CLI was not valid JSON; it was dropped and the CLI was told Parse error.",
                         component="chat_tool_server", error=noted, code="request_not_json",
                         correlation={"request_id": self.request_id})
            return [_error(None, -32700, "Parse error")]
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return [_error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid request")]
        if "id" not in message:
            if message["method"] == "notifications/initialized":
                self._advance_discovery("initialized")
            return []  # A notification.
        identity, method = message["id"], message["method"]
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            self._advance_discovery("initialize_received")
            asked = params.get("protocolVersion")
            return [_result(identity, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": "agent-rocko-chat-tools", "version": "1"},
                "instructions": "Agent Rocko's own tools for this chat. Use tool_catalog_page and tool_schema to find "
                                "a tool that is not listed; it is added to your list once its schema is read. If your client does not show a tool "
                                "after its schema is read, call tool_invoke with that tool's tool_id and its arguments."})]
        if method == "ping":
            return [_result(identity, {})]
        if method == "tools/list":
            self._advance_discovery("list_requested")
            tools = [self._listed_tool(d) for d in self._definitions.values()]
            tools.append(copy.deepcopy(TRAMPOLINE_TOOL))
            self.counts["listed"] = len(tools)
            return [_result(identity, {"tools": tools})]
        if method == "tools/call":
            if self.guard_inference and (not self.inference_permitted or self.inference_refused.is_set()):
                self.inference_refused.set()
                return [_error(identity, -32000, "Tool call preceded catalog admission")]
            name = params.get("name")
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if type(identity) not in (str, int):
                return [_error(None, -32600, "Invalid call id")]
            signature = hashlib.sha256(json.dumps([name, arguments], sort_keys=True).encode()).digest()
            with self._calling:
                previous = self._rpc_results.get(identity)
                if previous is not None:
                    return previous[1] if signature == previous[0] else [_error(identity, -32600, "Call id reused for a different request")]
                if len(self._rpc_results) >= 512:
                    return [_error(identity, -32000, "Tool call limit reached")]
                if name == TRAMPOLINE:
                    resolved, inner = self._trampoline_target(arguments)
                    if resolved is None:
                        self.ended.add(call_key(name, arguments), NO_ROW)
                        replies = [_error(identity, -32602, TRAMPOLINE_REFUSAL)]
                    else:
                        call_id = _hash_id("rpc", self._server_id, json.dumps(identity))
                        self._rpc_results[identity] = (signature, [_error(identity, -32603, "Tool outcome unavailable")])
                        reply, promoted = self.call(resolved, inner, rpc_id=call_id,
                                                    ended_key=call_key(name, arguments))
                        replies = [_result(identity, reply)]
                        if promoted:
                            replies.append({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
                elif not isinstance(name, str) or name not in self._bindings:
                    self.ended.add(call_key(name, arguments), NO_ROW)
                    replies = [_error(identity, -32602, "Unknown tool")]
                else:
                    call_id = _hash_id("rpc", self._server_id, json.dumps(identity))
                    # Keep a terminal refusal even if a host exception interrupts receipt delivery.
                    self._rpc_results[identity] = (signature, [_error(identity, -32603, "Tool outcome unavailable")])
                    reply, promoted = self.call(name, arguments, rpc_id=call_id)
                    replies = [_result(identity, reply)]
                    if promoted:
                        replies.append({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
                self._rpc_results[identity] = (signature, replies)
                return replies
        return [_error(identity, -32601, "Method not found")]

    def _trampoline_target(self, arguments: Mapping[str, Any]):
        """(binding name, inner arguments) for a valid tool_invoke, else (None, None). Only a tool already in this
        turn's bindings; never the trampoline itself, tool_catalog_page's catalog or a promotion by this path."""
        if set(arguments) != {"tool_id", "arguments"}:
            return None, None
        wanted, inner = arguments["tool_id"], arguments["arguments"]
        if not isinstance(wanted, str) or not 0 < len(wanted) <= 256 or not isinstance(inner, dict) or wanted == TRAMPOLINE:
            return None, None
        matches = [name for name, binding in self._bindings.items() if name == wanted or binding.tool_id == wanted]
        if len(set(matches)) != 1 or matches[0] == TRAMPOLINE or self._bindings[matches[0]].tool_id == TRAMPOLINE:
            return None, None
        return matches[0], inner

    # One call through AR's executor -----------------------------------------------------------------------------------
    def _listed_tool(self, definition):
        schema = _plain(definition.parameters)
        tool_id = self._bindings[definition.name].tool_id
        props = schema.get("properties", {})
        if tool_id == "application.history.memory_search" and "capsule_id" in props:
            # The host fills only an omitted caller ID. An explicit target goes through normal permission checks.
            schema["required"] = [key for key in schema["required"] if key != "capsule_id"]
            props["capsule_id"]["description"] = "Omit to search your own memory. An explicit target needs read access."
        elif "payload" in props:
            hint = {
                "application.resources.read": 'Required request object. Use {"action":"host"} for the live Linux name.',
                "application.orchestrators.read": ('Required request object. Use {"action":"capabilities"} to list actions. '
                    f'For your identity use action capsule and capsule_id {self.capsule_id}.'),
                "application.implementation.read": 'Required request object. Use {"action":"self_model"} for live runtime facts.',
            }.get(tool_id)
            if hint:
                props["payload"]["description"] = hint
        return {"name": definition.name, "description": definition.description, "inputSchema": schema}

    def invocation_id(self, tool_id: str, arguments: Mapping[str, Any], occurrence: int) -> str:
        exact = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return _hash_id("native-tool-call", self.request_id, tool_id,
                        hashlib.sha256(exact.encode("utf-8")).hexdigest(), str(occurrence))

    def _created_at(self, invocation_id: str) -> int:
        """The time an earlier run of this exact call was made with (so its saved outcome matches), else now."""
        for event in self.executor.events_for_invocation(invocation_id):
            saved = event.payload.get("invocation") if isinstance(event.payload, Mapping) else None
            if isinstance(saved, Mapping) and type(saved.get("created_at_ns")) is int:
                return saved["created_at_ns"]
        return self.clock_ns()

    def call(self, name: str, arguments: Mapping[str, Any], *, rpc_id=None, ended_key=_UNSET) -> tuple[dict, bool]:
        """One call; then its entry for the CLI's row of the same use (STEP1-D, F2): what the call's own row says
        (ended_entry), or NO_ROW."""
        with self._calling:
            self._ended_row = None
            try:
                return self._call(name, arguments, rpc_id=rpc_id)
            finally:
                self.ended.add(call_key(name, arguments) if ended_key is _UNSET else ended_key,
                               self._ended_row or NO_ROW)

    def _call(self, name: str, arguments: Mapping[str, Any], *, rpc_id=None) -> tuple[dict, bool]:
        with self._calling:
            binding = self._bindings[name]
            if binding.tool_id == "application.history.memory_search" and "capsule_id" not in arguments:
                arguments = {**arguments, "capsule_id": self.capsule_id}
            if self.cancellation is not None and self.cancellation.is_set():
                self._row(binding.tool_id, "stopped")  # STEP1-D (F3): every call the server ends has its row.
                return _text(STOPPED), False
            if self._stopped():
                self._row(binding.tool_id, "stopped")  # STEP1-D (F3)
                return _text(STOPPED), False  # 5b fix round (4): a call queued behind a held card, after a Stop.
            if self.max_calls is not None and self.counts["calls"] >= self.max_calls:
                self.counts["over_limit"] += 1
                self._row(binding.tool_id, "over_limit")
                return _text(OVER_LIMIT.format(limit=self.max_calls)), False
            key = (binding.tool_id, json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str))
            self._seen[key] += 1
            invocation_id = rpc_id or self.invocation_id(binding.tool_id, arguments, self._seen[key])
            self.counts["calls"] += 1
            try:
                invocation = mediated_tool_invocation_for_binding(
                    invocation_id=invocation_id, operation_id=self.workload.operation_id,
                    workload_id=self.workload.workload_id, workload_attempt=self.workload.workload_attempt,
                    tool_id=binding.tool_id, tool_version=binding.tool_version, arguments=dict(arguments),
                    binding=self.routing_binding, lease_id=self.workload.lease_id,
                    fencing_token=self.workload.fencing_token, created_at_ns=self._created_at(invocation_id))
            except (TypeError, ValueError) as error:
                self.counts["failed"] += 1
                self._row(binding.tool_id, "failed", invocation_id=invocation_id, code="invalid_arguments")
                return _text("Not run: the arguments do not fit this tool: " + str(error)[:300]), False
            call = ModelToolCall("mcp-" + invocation_id[-12:], name, dict(arguments))
            self._activity(invocation_id, "running", binding.tool_id, arguments)

            def archive_body(raw):
                return archive_tool_result(self.executor.operation_graph.artifact_store,
                    ModelMessage("assistant", "", tool_calls=(call,)), call,
                    archived_tool_body(raw, invocation.invocation_sha256), version=CURRENT_CONTEXT_VERSION)

            def execute():
                return self.executor.execute(invocation, self.routing_binding, cancellation=self.cancellation,
                    **({} if binding.tool_id in _DISCOVERY_TOOL_IDS else {"archive_oversized_result": archive_body}))

            try:
                try:
                    outcome = execute()
                except MediatedToolApprovalRequired:
                    if self.control is None:
                        raise
                    ended = self._hold(binding.tool_id, invocation)
                    if ended in ("stopped", "approved_stopped"):
                        self._row(binding.tool_id, "stopped", invocation_id=invocation_id)  # STEP1-D (F3)
                        return _text(STOPPED), False  # Nothing runs after a Stop (fix round (3)).
                    if ended == "left_pending":
                        self._row(binding.tool_id, "left_pending", invocation_id=invocation_id)  # STEP1-D (F3)
                        return _text(NOT_CLOSED), False  # Never the same card met again (fix round (1)).
                    # Approved, or ended unapproved: the executor answers from its own records (an approved call
                    # runs once; a declined one replays its saved refusal; a rerun never runs it twice).
                    outcome = execute()
            except MediatedToolApprovalRequired:
                self.counts["needs_card"] += 1
                self._row(binding.tool_id, "needs_card", invocation_id=invocation_id)
                return _text(NEEDS_CARD), False
            except MediatedToolIndeterminate:
                self.counts["not_confirmed"] += 1
                self._row(binding.tool_id, "not_confirmed", invocation_id=invocation_id)
                return _text(NOT_CONFIRMED), False
            except MediatedToolExecutionError as error:
                needs_card = NEEDS_CARD in str(getattr(error, "failure_detail", "") or "")
                self.counts["needs_card" if needs_card else "failed"] += 1
                # STEP1-D (D1, F15): a fresh receipt from an executor that has a log means it wrote
                # harness.tool.failed/rejected for this call just now: that row counts; this one passes on its code
                # and kind (logged_failure: the block the executor's row declared). Else this row counts itself.
                fresh = error.receipt is not None and error.receipt.replayed is False
                inner = logged_failure(error, self.cancellation) if fresh else {}
                self._row(binding.tool_id, "needs_card" if needs_card else "failed", invocation_id=invocation_id,
                          code=inner.get("code") or (error.receipt.error_code if error.receipt is not None
                                                     and error.receipt.error_code else error.code),
                          passed_on=fresh and getattr(self.executor, "debug_log", None) is not None,
                          passed_kind=inner.get("kind"))
                self.turn_record.refused(error.failure_detail)  # As the loop: a typed stop the host states itself.
                if error.receipt is None:
                    return _text(NOT_CONFIRMED), False
                message = MediatedModelToolTurnRunner._tool_message(
                    call, receipt=error.receipt, result=None, failure=(error.failure_detail or str(error))[:3000])
                return _text(message.content), False
            self.counts["succeeded"] += 1
            self.turn_record.note(binding.tool_id, dict(arguments), outcome.result)
            if outcome.receipt.replayed:
                self.counts["replayed"] += 1
            self._row(binding.tool_id, "replayed" if outcome.receipt.replayed else "succeeded",
                      invocation_id=invocation_id)
            try:
                answer = MediatedModelToolTurnRunner._tool_message(
                    call, receipt=outcome.receipt, result=outcome.result, result_overflow=outcome.result_overflow,
                    overflow=self._overflow_answer,
                ).content
            except Exception as noted:
                note_failure("chat_tools.answer_build_failed",
                             "The tool ran, but its answer message could not be built; the CLI was told the result is larger than a tool answer may be.",
                             component="chat_tool_server", error=noted, code="answer_not_built",
                             correlation={"request_id": self.request_id, "invocation_id": invocation_id})
                answer = None
            self._keep_done(invocation_id, name, arguments)
            if answer is None:
                return _text("The call ran, but its result is larger than a tool answer may be. Ask for less."), False
            return _text(answer, error=False), self._promote(binding.tool_id, outcome.result)

    def _overflow_answer(self, payload, content, receipt, result_overflow):
        graph = self.executor.operation_graph
        # A fitting body is already stored whole by the executor, even if its answer envelope is too large.
        body_oversized = result_overflow is not None
        reference = result_overflow["archive"] if body_oversized else receipt.result_artifact.as_dict()
        terminal_hash = receipt.terminal_event_hash
        try:
            terminal = graph.event_store.read_event_by_hash(graph.stream_id, terminal_hash)
        except Exception as error:
            note_failure("chat_tools.result_coordinates_unavailable", "The tool receipt coordinates could not be read.",
                         component="chat_tool_server", error=error, code="archive_unavailable")
            terminal = None
        archived_result = read = notice = None
        if reference is not None:
            if terminal is None:
                notice = "Full result saved. Its execution history coordinates could not be read."
            else:
                coordinates = {"record_id": execution_record_id(terminal.stream_id, terminal.sequence, "result"),
                               "stream_id": terminal.stream_id, "sequence": terminal.sequence}
                size = payload["result"]["size_bytes"] if body_oversized else receipt.result_artifact.size_bytes
                archived_result = {**coordinates, "size_bytes": size}
                read, notice = self._overflow_history_read(coordinates, size)
        message = bounded_tool_result_message(payload, len(content), receipt, body_oversized=body_oversized,
            archived_result=archived_result, read=read, notice=notice,
            body_sha256=None if body_oversized else receipt.result_artifact.sha256)
        if reference is None and terminal is not None:
            try:
                record_unarchived_tool_delivery(graph, terminal_hash, message.decode("utf-8"),
                                                correlation_id=terminal.correlation_id)
            except Exception as error:
                note_failure("chat_tools.delivery_record_failed", "The bounded tool answer could not be recorded.",
                             component="chat_tool_server", error=error, code="archive_unavailable")
        return message

    def _overflow_history_read(self, coordinates, size_bytes):
        history_id = "application.history.read"
        entry = next(((binding, definition) for binding, definition in
                      zip(self._catalog.bindings, self._catalog.definitions) if binding.tool_id == history_id), None)
        unavailable = "Full result saved. It cannot be read in this turn because the execution history tool is unavailable."
        if entry is None:
            return None, unavailable
        binding, definition = entry
        name = binding.provider_name
        prefix = ""
        setup_calls = 0
        if name not in self._bindings:
            schema = next((name for name, binding in self._bindings.items() if binding.tool_id == "tool.schema"), None)
            if schema is None:
                return None, unavailable
            prefix = f'First call mcp__ar__{schema} with {{"tool_id":"{history_id}"}}. '
            setup_calls = 1
        limit = 16000
        payload = {"action": "recall_execution", **coordinates, "offset": 0, "limit": limit}
        arguments = ({"payload": payload} if "payload" in definition.parameters["properties"] else
                     {"payload_json": json.dumps(payload, separators=(",", ":"))})
        model_name = f"mcp__ar__{name}"
        instruction = f"{prefix}Call {model_name} with the arguments in read."
        notice = f"{instruction} Use next_offset as the next offset until it is null."
        if self.max_calls is not None:
            remaining = self.max_calls - self.counts["calls"]
            # Each nonfinal page can lose up to three bytes at a UTF-8 boundary.
            more_bytes = max(0, size_bytes - limit)
            pages = 1 + (more_bytes + limit - 4) // (limit - 3)
            if remaining < setup_calls + pages:
                calls = f"{remaining} tool call{'s' if remaining != 1 else ''} left this turn."
                if remaining <= setup_calls:
                    notice = f"{calls} In a later turn, use the arguments in read to call {model_name}."
                else:
                    notice = (f"{calls} {instruction} Use next_offset as the next offset. "
                              "Read any remaining pages in a later turn with the same arguments and last next_offset.")
        return {"name": model_name, "arguments": arguments}, f"Full result saved. {notice}"

    # 5b: a card held open inside the CLI's call ----------------------------------------------------------------------
    def _hold_ends(self) -> float:
        """When this card's wait ends (monotonic): the user's answer setting (up to MAX_HOLD_SECONDS),
        or the turn's own budget / job's end less the 60 s margin the turn keeps to answer."""
        now = self.clock()
        ends = now + min(MAX_HOLD_SECONDS, self.answer_seconds if self.answer_seconds is not None else MAX_HOLD_SECONDS)
        if self.ends_at is not None:
            ends = min(ends, self.ends_at - HOLD_MARGIN_SECONDS)
        try:
            window = self.control.approval_window()
        except Exception as noted:
            note_failure("chat_tools.card_window_failed",
                         "The turn's approval window could not be read; the card was not held and was declined at once.",
                         component="chat_tool_server", error=noted, code="approval_window_unreadable",
                         correlation={"request_id": self.request_id, "card": str(self.counts.get("held", 0))})
            return now  # The turn's budget cannot be read: the card is not held (declined at once).
        if window is not None:
            ends = min(ends, now + (window["deadline_at_ms"] * 1_000_000 - self.clock_ns()) / 1e9 - HOLD_MARGIN_SECONDS)
        return ends

    def _card_state(self, invocation_id: str) -> str | None:
        """How the card stands: None while it waits, else "approved" or a lapse reason ("ended" for anything else)."""
        status = self.control.status(invocation_id)
        if status["state"] == "approval_required":
            return None
        if status["state"] == "approved":
            return "approved"
        code = (status.get("receipt") or {}).get("error_code")
        return code.removeprefix("approval_") if code in APPROVAL_LAPSE_CODES else "ended"

    def _lapse(self, invocation, reason: str) -> str:
        """The card's end unanswered, through the same decline approve1's sweep uses; then how the card stands. An
        answer that came first stands (decline refuses a card that is no longer waiting). Fix round (1): a decline that
        fails is tried again, LAPSE_TRIES in all; a card still waiting then is "left_pending" (approve1's seed declines
        it at the next start, chat_approval_answer.settle_left_cards)."""
        for attempt in range(LAPSE_TRIES):
            try:
                self.control.decline(invocation.invocation_id,
                                     expected_invocation_sha256=invocation.invocation_sha256, reason="not_answered")
                return "stopped" if reason == "stopped" else "not_answered"  # Declined: the card is closed.
            except Exception as noted:
                # control.decline's own ValueError is "not awaiting approval": answered first, normal. At a Stop the
                # operation is no longer active, so the decline is refused as not permitted: normal too.
                if not isinstance(noted, ValueError) and not (
                        reason == "stopped" and isinstance(noted, MediatedToolPermissionDenied)):
                    note_failure("chat_tools.card_decline_failed",
                                 "An unanswered card could not be declined; how the card stands decides: an answer that came first stands, a card still waiting is declined again, and one still waiting after the last try is left for the next start to decline.",
                                 component="chat_tool_server", error=noted, code="card_decline_failed",
                                 correlation={"request_id": self.request_id,
                                              "invocation_id": getattr(invocation, "invocation_id", None)})
                pass  # Refused (answered first) or failed: how the card stands decides.
            try:
                state = self._card_state(invocation.invocation_id)
            except Exception as noted_state:
                note_failure("chat_tools.card_state_failed",
                             "The card's state could not be read after a failed decline; the card was treated as still waiting.",
                             component="chat_tool_server", error=noted_state, code="card_state_unreadable",
                             correlation={"request_id": self.request_id,
                                          "invocation_id": getattr(invocation, "invocation_id", None)})
                state = None
            if state is not None:
                # Fix round (3): at a Stop, an approval that came first is not run (nothing runs after a Stop).
                if reason == "stopped":
                    return "approved_stopped" if state == "approved" else "stopped"
                return state
            if attempt + 1 < LAPSE_TRIES:
                time.sleep(LAPSE_RETRY_SECONDS)
        return "left_pending"

    def _stopped(self) -> bool:
        return self._stopping.is_set() or (self.cancellation is not None and self.cancellation.is_set())

    def _hold(self, tool_id: str, invocation) -> str:
        """Hold the CLI's call on the card the executor wrote until it is answered, lapses, or the turn stops. Returns
        how it ended (CARD_ENDS, or "ended"). Nothing here approves."""
        key, invocation_id = (self.capsule_id, self.request_id), invocation.invocation_id
        with _HELD_LOCK:
            HELD[key] = invocation_id
        self._activity(invocation_id, "waiting", tool_id)
        self.counts["held"] += 1
        self._row(tool_id, "held", CARD_ROW)
        self._watch(True)
        try:
            ends = self._hold_ends()
            while True:
                state = self._card_state(invocation_id)
                if state is not None:
                    if state == "approved" and self._stopped():
                        state = "approved_stopped"  # Fix round (3): approved, but the turn is stopping.
                    break
                if self._stopped():
                    state = self._lapse(invocation, "stopped")
                    break
                if self.clock() >= ends:
                    state = self._lapse(invocation, "not_answered")
                    break
                if self._stopping.wait(max(0.0, min(HOLD_POLL_SECONDS, ends - self.clock()))):
                    continue
        except Exception as noted:
            note_failure("chat_tools.card_hold_failed",
                         "The held card's state could not be read; AR tried to decline the card and ended the call from its records, or left it unrun if the card could not be closed.",
                         component="chat_tool_server", error=noted, code="card_state_unreadable",
                         correlation={"request_id": self.request_id, "invocation_id": invocation_id})
            # The card's state could not be read: it is declined if it still can be (fix round (1): tried again), and
            # the executor's own records answer the call. A card it cannot close is "left_pending".
            state = self._lapse(invocation, "not_answered")
            if state not in ("left_pending", "approved", "approved_stopped"):
                state = "ended"
        finally:
            with _HELD_LOCK:
                if HELD.get(key) == invocation_id:
                    del HELD[key]
            self._watch(False)
        self._row(tool_id, state, CARD_ROW)
        return state

    def _watch(self, held: bool) -> None:
        if self.on_card is not None:
            try:
                self.on_card(held)
            except Exception:
                pass  # The watch's pulse is advisory; the card's own bound still ends the wait.

    def _keep_done(self, invocation_id: str, name: str, arguments: Mapping[str, Any]) -> None:
        """The turn's record of calls that ran (bounded; AR-private; replaced whole): id, tool and action only."""
        if self.done_path is None or any(row.get("id") == invocation_id for row in self.done):
            return
        self.done.append({"id": invocation_id, "tool": name, "action": call_action(arguments)})
        del self.done[:-MAX_DONE]
        try:
            write_done(self.done_path, self.done)
        except OSError as noted:
            note_failure("chat_tools.done_record_write_failed",
                         "The record of completed calls could not be written; the call result was still delivered.",
                         component="chat_tool_server", error=noted, code="done_record_unwritable",
                         correlation={"request_id": self.request_id, "invocation_id": invocation_id})
            pass  # The call ran and its receipt is AR's record; only a rerun's note would be shorter.

    def _promote(self, tool_id: str, result: Mapping[str, Any]) -> bool:
        """As AR's loop does: a successful tool.schema adds the tool it names to this turn's list."""
        if tool_id != "tool.schema" or not isinstance(result, Mapping):
            return False
        named = (result.get("tool") or {}).get("tool_id") if isinstance(result.get("tool"), Mapping) else None
        for binding, definition in zip(self._catalog.bindings, self._catalog.definitions):
            if binding.tool_id == named and binding.tool_id != CONTEXT_READER and definition.name not in self._bindings:
                self._definitions[definition.name] = definition
                self._bindings[definition.name] = binding
                self.counts["promoted"] += 1
                return True
        return False

    def _activity(self, invocation_id: str, status: str, tool_id: str, arguments: Any = None) -> None:
        """The call's live row on the chat's activity (its arguments when it starts). Advisory: a page that went away
        or a failed send never changes the call."""
        if self.on_stream_event is None:
            return
        from .chat_activity import activity_event
        try:
            elapsed = None
            if status == "running":
                self._activity_started[invocation_id] = self.clock()
            elif status != "waiting" and invocation_id in self._activity_started:
                elapsed = max(0.0, (self.clock() - self._activity_started.pop(invocation_id)) * 1000)
            event = activity_event(
                invocation_id, "tool", status, tool_id,
                details=None if arguments is None else {"arguments": _plain(dict(arguments))}, elapsed_ms=elapsed)
            with self._rows_lock:
                if self._rows_closed:
                    return
                self._rows.put_nowait(event)  # Full: the row is dropped (queue.Full, below).
                if self._sender is None:
                    self._sender = threading.Thread(target=self._send_rows, name="ar-chat-tools-rows", daemon=True)
                    self._sender.start()
        except Exception:
            return

    def _send_rows(self) -> None:
        """The one sender: rows in the order they were handed over. Ends when idle, at stop(), or when closed."""
        while True:
            try:
                event = self._rows.get(timeout=ACTIVITY_IDLE_SECONDS)
            except queue.Empty:
                with self._rows_lock:
                    if self._rows.empty():
                        self._sender = None
                        return
                continue
            if event is _ACTIVITY_END or self._rows_closed:
                with self._rows_lock:
                    self._sender = None
                return
            try:
                self.on_stream_event(event)
            except Exception:
                pass  # A failed send drops that row only.

    def _end_rows(self) -> None:
        """At the turn's end: the rows already handed over go out, for at most ACTIVITY_STOP_SECONDS; then none."""
        with self._rows_lock:
            sender = self._sender
        if sender is not None:
            ends = time.monotonic() + ACTIVITY_STOP_SECONDS
            try:
                self._rows.put(_ACTIVITY_END, timeout=ACTIVITY_STOP_SECONDS)
            except queue.Full:
                pass
            sender.join(max(0.0, ends - time.monotonic()))
        with self._rows_lock:
            self._rows_closed = True

    def _row(self, tool_id: str, outcome: str, kind: str = ROW, *, invocation_id: str | None = None,
             code: str | None = None, passed_on: bool = False, passed_kind: str | None = None) -> None:
        """One row per call. Slice 5 (c): with the call's invocation ID (the tool executor's own rows carry it in
        their correlation), and, for a failed call, why: the receipt's or the error's fixed code (never its text)."""
        if self._record is not None:
            try:
                row = {"tool_id": tool_id, "outcome": outcome}
                if invocation_id is not None:
                    row["invocation_id"] = invocation_id
                if outcome == "failed" and code in APPROVAL_LAPSE_CODES:
                    # A person's decline or a lapsed card is a decision, not a failure: the row says the decision's own
                    # word as its outcome and keeps its code.
                    row["outcome"], row["code"] = code.removeprefix("approval_"), code
                elif outcome == "failed" and passed_on:
                    from .log_failure import passed_on_fields
                    row.update(passed_on_fields(code if isinstance(code, str) and code else None,
                                                passed_kind))  # STEP1-D (D1)
                elif outcome == "failed":
                    from .log_failure import failure_fields
                    row.update(failure_fields(code=code if isinstance(code, str) and code else None,
                                              kind=passed_kind, words="An AR tool call from Rocko's turn failed"))
                elif outcome == "not_confirmed":
                    # STEP1-D (K1): MediatedToolIndeterminate: the call's result is not known, a real failure, counted
                    # here once (the CLI's row of the same use passes it on).
                    from .log_failure import failure_fields
                    row.update(failure_fields(kind="internal", code="not_confirmed",
                                              words="AR could not confirm whether the AR tool call ran"))
                elif outcome == "over_limit":  # STEP1-D (F9): AR's own limit refused the call: counted here, once.
                    from .log_failure import failure_fields
                    row.update(failure_fields(kind="resource", code="over_limit",
                                              words="The turn's AR tool call limit was reached; the call did not run"))
                self._record(kind, row)
            except Exception:
                pass  # A log failure does not suppress the live activity update below.
            else:
                if kind == ROW:
                    self._ended_row = ended_entry(ROW, row)  # STEP1-D (F2, F9): written, so the CLI's row may read it.
        if kind == ROW and invocation_id is not None:
            self._activity(invocation_id, _ACTIVITY_STATUS.get(outcome, "failed"), tool_id)


def call_action(arguments: Any) -> str:
    """A call's action when it is a short plain token (its own `action`, or its payload's), else "". As cardfix1's
    _paused_tool_label: never any other argument."""
    for holder in (arguments, arguments.get("payload") if isinstance(arguments, Mapping) else None):
        action = holder.get("action") if isinstance(holder, Mapping) else None
        if isinstance(action, str) and PLAIN_TOKEN.fullmatch(action):
            return action
    return ""


def read_done(path: Path | None) -> list[dict]:
    """The completed-calls record, or [] when there is none or it is not a small regular file of the right shape."""
    if path is None:
        return []
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 512 * 1024:
            note_failure("chat_tools.done_read_failed",
                         "The record of completed calls is not a small regular file; it was treated as no calls run.",
                         component="chat_tool_server", code="done_record_unusable", max_bytes=512 * 1024)
            return []
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as noted:
        if not isinstance(noted, FileNotFoundError):  # No record yet is the normal start of a turn, not a failure.
            note_failure("chat_tools.done_read_failed",
                         "The record of completed calls could not be read or parsed; it was treated as no calls run.",
                         component="chat_tool_server", error=noted, code="done_record_unreadable")
        return []
    if not isinstance(rows, list):
        return []
    return [{key: row[key] for key in ("id", "tool", "action")} for row in rows[-MAX_DONE:] if isinstance(row, dict)
            and all(isinstance(row.get(key), str) for key in ("id", "tool", "action"))]


def write_done(path: Path, rows: list[dict]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(rows, stream, ensure_ascii=True)
    os.replace(temporary, path)


def _plain(value: Any) -> Any:
    """A schema as plain JSON (the catalog keeps it frozen)."""
    return json.loads(json.dumps(value, default=lambda o: dict(o) if isinstance(o, Mapping) else list(o)))


def _message_id(line: bytes) -> Any:
    try:
        message = json.loads(line)
        return message.get("id") if isinstance(message, dict) else None
    except (ValueError, UnicodeDecodeError):
        return None
