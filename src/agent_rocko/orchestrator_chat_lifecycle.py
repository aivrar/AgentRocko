"""Chat turn lifecycle for OrchestratorFabric: active-turn ownership, Stop, tool control, the chat mailbox, request
context and the idle routing rebind after startup.

OrchestratorFabric keeps every method name and signature and delegates here. Each function takes the fabric first and
calls back through it (fabric._settle_expired_chat_approval, fabric._wait_while_work_runs, ...), so a method patched on
the fabric is the one used. Names defined in orchestrator_fabric itself are imported from it at call time: that keeps
this module free of an import cycle and lets a value patched there take effect. Diagnostics stay on the
orchestrator_fabric logger.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

from .application_source_update import ApplicationUpdateNotice
from .chat_model_backup import ModelBackupNotice
from .context_history_window import HistoryCheckUnfinished
from .contract_spine.json_value import encoded_json_size
from .durable_agent_graph import DurableAgentGraphConflict
from .harness_artifacts import ImmutableHarnessArtifact
from .harness_event_store import session_stream_id
from .historical_archive import default_chat_history_binding
from .mailbox_wake_notice import MailboxWakeNotice, WAKE_ORIGIN
from .model_harness_runtime import HarnessSessionPolicyMismatch, ModelHarnessRuntimeError, RoutingScanYielded
from .model_provider import ModelExecutionCancelled
from .production_stage_notice import ProductionStageNotice

# The fabric's own logger: background maintenance warnings keep the name they always had.
_FABRIC_LOGGER = logging.getLogger(__name__.rpartition(".")[0] + ".orchestrator_fabric")

TurnKey = tuple[str, str]


class ActiveChatTurnRegistry:
    """The chat and notification turns running in this process, keyed by (capsule_id, request_id), each with the
    Event its Stop sets.

    cancellations and lock are the fabric's _active_chat_cancellations and _active_chat_lock (the same objects), so
    code that reads those attributes directly sees exactly this registry. turn() is the only way chat() and notify()
    register: it refuses a key that is already active without touching that turn's Event, and on any exit removes the
    entry only while it is still the Event this turn registered, so a finished or failed turn can never stay marked
    active (M-P1-02) and never removes a newer turn's entry.

    waiting_cards (the fabric's _waiting_cards, approve1 B) holds the turns that paused for a card. It is guarded by
    the same lock but owned by chat_approval_answer: a paused turn has already left the registry while its card
    waits, so turn() leaves it alone.

    retiring (the fabric's _retiring_capsules, Wave 19) holds the capsules retire_capsules is retiring, and admissions
    (the fabric's _active_admissions) counts the new work reserved per capsule by admit(). fence_idle() finds the
    targets idle and fences them in one step under the same lock; turn() and admit() refuse a fenced capsule, so no
    turn or other work can start between retirement's busy check and its archive.
    """

    def __init__(self) -> None:
        self.cancellations: dict[TurnKey, threading.Event] = {}
        self.lock = threading.Lock()
        self.waiting_cards: set[TurnKey] = set()
        self.retiring: set[str] = set()
        self.admissions: dict[str, int] = {}

    @contextmanager
    def admit(self, capsule_ids, *, retiring_error_factory: Callable[[], BaseException] | None = None
              ) -> Iterator[None]:
        """Wave 19: reserve admission for new work of these capsules for the body of the with block. Refused when any
        of them is being retired; otherwise each one's count goes up under the lock, and down again on every exit."""
        ids = tuple(dict.fromkeys(capsule_ids))
        with self.lock:
            fenced = next((capsule_id for capsule_id in ids if capsule_id in self.retiring), None)
            if fenced is not None:
                if retiring_error_factory is None:
                    raise ValueError(f"capsule {fenced!r} is being retired")
                raise retiring_error_factory()
            for capsule_id in ids:
                self.admissions[capsule_id] = self.admissions.get(capsule_id, 0) + 1
        try:
            yield
        finally:
            with self.lock:
                for capsule_id in ids:
                    remaining = self.admissions.get(capsule_id, 0) - 1
                    if remaining > 0:
                        self.admissions[capsule_id] = remaining
                    else:
                        self.admissions.pop(capsule_id, None)

    def fence_idle(self, capsule_ids) -> set[str]:
        """Wave 19: retire_capsules' one locked step. Returns the capsules among these that are busy: a registered
        turn (one already told to Stop counts until its handler leaves turn()), a turn paused on a card, a reserved
        admission, or a retirement already under way. When none is, all of them are fenced before the lock is
        released."""
        ids = set(capsule_ids)
        with self.lock:
            busy = {capsule_id for capsule_id, _request in self.cancellations if capsule_id in ids}
            busy.update(capsule_id for capsule_id, _request in self.waiting_cards if capsule_id in ids)
            busy.update(capsule_id for capsule_id in ids
                        if self.admissions.get(capsule_id, 0) > 0 or capsule_id in self.retiring)
            if not busy:
                self.retiring.update(ids)
        return busy

    def unfence(self, capsule_ids) -> None:
        with self.lock:
            self.retiring.difference_update(capsule_ids)

    @contextmanager
    def turn(
        self,
        capsule_id: str,
        request_id: str,
        *,
        event: threading.Event | None = None,
        duplicate_error_factory: Callable[[], BaseException] | None = None,
        on_register: Callable[[threading.Event], None] | None = None,
        retiring_error_factory: Callable[[], BaseException] | None = None,
    ) -> Iterator[threading.Event]:
        """Register one turn for the body of the with block and yield its cancellation Event.

        event: the Event to register (a fresh one when None). duplicate_error_factory: builds the error raised when
        the key is already active (ValueError when None). on_register: runs under the lock right after registration,
        atomically with it; if it raises, the registration is undone and the error propagates.
        retiring_error_factory: builds the error raised when the capsule is being retired (Wave 19).
        """
        key = (capsule_id, request_id)
        cancellation = threading.Event() if event is None else event
        with self.lock:
            if capsule_id in self.retiring:
                if retiring_error_factory is None:
                    raise ValueError(f"capsule {capsule_id!r} is being retired")
                raise retiring_error_factory()
            if key in self.cancellations:
                if duplicate_error_factory is None:
                    raise ValueError(f"chat turn {key!r} is already active")
                raise duplicate_error_factory()
            self.cancellations[key] = cancellation
            if on_register is not None:
                try:
                    on_register(cancellation)
                except BaseException:
                    if self.cancellations.get(key) is cancellation:
                        del self.cancellations[key]
                    raise
        try:
            yield cancellation
        finally:
            with self.lock:
                if self.cancellations.get(key) is cancellation:
                    del self.cancellations[key]

    def is_registered(self, capsule_id: str, request_id: str) -> bool:
        with self.lock:
            return (capsule_id, request_id) in self.cancellations

    def has_any(self) -> bool:
        with self.lock:
            return bool(self.cancellations)

    def has_capsule(self, capsule_id: str) -> bool:
        with self.lock:
            return any(key[0] == capsule_id for key in self.cancellations)

    def get(self, capsule_id: str, request_id: str) -> threading.Event | None:
        with self.lock:
            return self.cancellations.get((capsule_id, request_id))

    def cancel(self, capsule_id: str, request_id: str) -> threading.Event | None:
        """Set an active turn's Event and return it; None when that turn is not active."""
        with self.lock:
            cancellation = self.cancellations.get((capsule_id, request_id))
            if cancellation is not None:
                cancellation.set()
            return cancellation

    def snapshot_items(self) -> list[tuple[TurnKey, threading.Event]]:
        with self.lock:
            return list(self.cancellations.items())


# The functions below are OrchestratorFabric's chat methods; each is called as fabric.<method>(...) and takes the
# fabric first. They read _active_chat_lock and _active_chat_cancellations through the fabric, so a fabric that
# carries only those attributes (a test double) works as before.


def settle_expired_chat_approval(fabric, capsule, request_id=None, composition=None):
    """Lazy exact-pause settlement on normal UI reads/admission, without a model."""
    from .orchestrator_fabric import MAX_CHAT_CORRELATION_EVENTS, _paused_tool_label
    from .mediated_tool_control import MediatedToolControlAuthority

    if fabric.harness is None or fabric.resource_broker is None:
        return
    stream_id = session_stream_id(capsule.session)
    if request_id is None:
        # A newer queued notification is not ownership of the paused turn.
        # Inspect at most eight recent pauses, skipping already closed ones.
        seen = set()
        for pause in fabric.event_store.read_stream_events_by_type(
                stream_id, "model.execution.paused", limit=8, newest=True):
            if pause.correlation_id in seen:
                continue
            seen.add(pause.correlation_id)
            prior = fabric.event_store.read_correlation(
                stream_id, pause.correlation_id, limit=MAX_CHAT_CORRELATION_EVENTS)
            if any(event.event_type in {"model.execution.completed", "model.execution.failed",
                    "model.execution.cancelled", "chat.notification.cancelled"} for event in prior):
                continue
            return fabric._settle_expired_chat_approval(capsule, pause.correlation_id, composition)
        return
    prior = fabric.event_store.read_correlation(stream_id, request_id, limit=MAX_CHAT_CORRELATION_EVENTS)
    if not any(event.event_type == "model.execution.paused" for event in prior):
        return
    terminal = next((event for event in reversed(prior) if event.event_type in {
        "model.execution.completed", "model.execution.failed", "model.execution.cancelled",
        "chat.notification.cancelled"}), None)
    if terminal is not None and (terminal.event_type != "model.execution.failed"
                                or terminal.payload.get("error_code") != "task_timeout"):
        return
    operation_id, workload_id, graph_id = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
    authority = fabric._operation_authority(operation_id)
    snapshot = authority.snapshot()
    if snapshot is None:
        return
    window = MediatedToolControlAuthority.approval_window_from_events(
        authority.event_store.read_stream(authority.stream_id), time.time_ns())
    if window is None or not window["expired"]:
        return
    if terminal is not None:
        return {"window": window, "turn_closed": True}

    control = None if composition is None else composition.control

    def release_foreground():
        nonlocal control
        current = authority.snapshot()
        if (current is None or current.owner_capsule_id != capsule.capsule_id
                or current.graph.graph_id != graph_id or len(current.workloads) != 1
                or current.workloads[0].workload_id != workload_id
                or current.workloads[0].owner_capsule_id != capsule.capsule_id):
            raise ModelHarnessRuntimeError("expired chat foreground ownership differs")
        if current.workloads[0].lease_id is None:
            # There is no resource identity to release. This closes only
            # the conversation; broker recovery holds remain untouched.
            return
        # Retain completed-action IDs when possible. No provider lookup,
        # reservation, or cleanup side effects while reconstructing.
        if control is None:
            try:
                control = fabric._saved_chat_work_control(capsule, request_id, authority, prior)
            except Exception as error:
                fabric._emit(level="WARNING", event_type="orchestrator.chat.expiry_receipt_unavailable",
                    message="Expired turn will close without reconstructing its work receipt.",
                    details={"capsule_id": capsule.capsule_id, "request_id": request_id,
                             "error_type": type(error).__name__}, outcome="receipt_unavailable")
        workload = current.workloads[0]
        fabric._finish_chat_resource_operation(authority, workload_id=workload_id,
            lease_id=workload.lease_id, fencing_token=workload.fencing_token,
            succeeded=False, failure_reason="task_timeout")

    result = fabric.harness.runtime.expire_paused_chat_turn(capsule.session,
        request_id=request_id, release_foreground=release_foreground)
    if not result["changed"]:
        closed = result["status"] in {"completed", "failed", "cancelled"}
        return {"window": window, "turn_closed": closed,
                **({} if closed else {"close_deferred": "session_busy"})}
    if control is not None:
        try:
            fabric._save_chat_work_receipt(capsule, request_id, control)
        except Exception as error:
            fabric._emit(level="WARNING", event_type="orchestrator.chat.expiry_receipt_unavailable",
                message="Expired turn closed; its saved-work receipt is unavailable.",
                details={"capsule_id": capsule.capsule_id, "request_id": request_id,
                         "error_type": type(error).__name__}, outcome="receipt_unavailable")
    fabric._cancel_chat_mailbox_message(capsule.capsule_id, request_id)
    paused = next((event for event in reversed(prior) if event.event_type == "model.execution.paused"), None)
    record = fabric._pause_record(capsule.capsule_id, request_id, prior)
    given = record is None or bool(record & {"mediated_tool.approved", "mediated_tool.succeeded",
                                             "mediated_tool.failed", "mediated_tool.indeterminate"})
    # cardfix1: "ran" false only when the record holds no outcome; true for one; left out when unknown.
    ran = ({} if record is None or "mediated_tool.indeterminate" in record else
           {"ran": bool(record & {"mediated_tool.succeeded", "mediated_tool.failed"})})
    fabric._emit(level="WARNING", event_type="orchestrator.chat.approval_expired",
        message=("The turn's time ran out after its approval, before it continued." if given else
                 "An approval expired before it was given. The paused request did not run."),
        details={"capsule_id": capsule.capsule_id, "request_id": request_id,
                 **({} if paused is None else _paused_tool_label(paused)), "approval_given": given,
                 **ran},
        outcome="expired")
    fabric.historical_archive.refresh(default_chat_history_binding(stream_id, capsule.capsule_id))
    return {"window": window, "turn_closed": True}


def chat_activity(fabric, *, capsule_id):
    """Snapshot currently owned handlers, not historical completion status."""

    capsule = fabric._chat_capsule(capsule_id)
    fabric._settle_expired_chat_approval(capsule)
    from .chat_tool_server import held_call
    active_requests: list[dict[str, str]] = []
    with fabric._active_chat_lock:
        for (owner_id, request_id), cancellation in fabric._active_chat_cancellations.items():
            if owner_id != capsule.capsule_id:
                continue
            if len(active_requests) >= 64:
                raise ValueError("chat activity exceeds 64 active requests")
            held_id = None if cancellation.is_set() else held_call(owner_id, request_id)
            active_requests.append(
                {
                    "request_id": request_id,
                    "status": "stopping" if cancellation.is_set() else "working",
                    # 5b: the running turn holds a card in its CLI's call; the page shows it without a pause.
                    **({"card": "held", "held_invocation_id": held_id} if held_id is not None else {}),
                }
            )
    active_requests.sort(key=lambda item: item["request_id"])
    # Read after releasing the ownership lock. This non-atomic sequence is
    # a change hint for canonical transcript reconciliation, not an outcome.
    stream_sequence = fabric.event_store.read_stream_page(
        session_stream_id(capsule.session), limit=1
    ).stream_sequence
    return {
        "schema_version": 1,
        "capsule_id": capsule.capsule_id,
        "session_id": capsule.session.session_id,
        "active_requests": active_requests,
        "stream_sequence": stream_sequence,
    }


def cancel_pending_notification_resources(fabric, capsule, request_id):
    operation_id, workload_id, graph_id = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
    authority = fabric._operation_authority(operation_id)
    snapshot = authority.snapshot()
    if snapshot is None:
        return
    if (snapshot.owner_capsule_id != capsule.capsule_id or snapshot.graph.graph_id != graph_id
            or len(snapshot.workloads) != 1 or snapshot.workloads[0].workload_id != workload_id
            or snapshot.workloads[0].owner_capsule_id != capsule.capsule_id):
        raise ModelHarnessRuntimeError("queued notification resource ownership differs")
    workload = snapshot.workloads[0]
    if (workload.attempt != 0 or workload.lease_id is not None or workload.fencing_token is not None
            or workload.state not in {"pending", "cancelled"}):
        raise ModelHarnessRuntimeError("queued notification unexpectedly owns admitted resources")
    if snapshot.status == "cancelled":
        return
    authority.change_status(
        "cancelled", expected_operation_revision=snapshot.revision,
        observed_at_ns=max(time.time_ns(), snapshot.updated_at_ns + 1),
        command_id=f"chat-notification-cancel-{workload_id}",
    )


def cancel_chat(fabric, *, capsule_id, request_id):
    """Signal an active turn or durably close paused/restart-orphaned work."""
    from .orchestrator_fabric import ChatForegroundCleanupPending, MAX_CHAT_CORRELATION_EVENTS, _identifier

    started = time.monotonic()
    if fabric.harness is None:
        raise RuntimeError("the optional model harness is not enabled")
    capsule = fabric._chat_capsule(capsule_id)
    request_id = _identifier(request_id, "request_id", maximum=128)
    key = (capsule.capsule_id, request_id)
    with fabric._active_chat_lock:
        active = fabric._active_chat_cancellations.get(key)
        if active is not None:
            active.set()
            return {
                "capsule_id": capsule.capsule_id,
                "session_id": capsule.session.session_id,
                "request_id": request_id,
                "status": "cancel_requested",
                "accepted": True,
            }

    stream_id = session_stream_id(capsule.session)
    prior = fabric.event_store.read_correlation(
        stream_id,
        request_id,
        limit=MAX_CHAT_CORRELATION_EVENTS,
    )
    if not prior:
        raise KeyError(request_id)
    terminal = next(
        (
            item.event_type.removeprefix("model.execution.").removeprefix("chat.notification.")
            for item in reversed(prior)
            if item.event_type
            in {
                "model.execution.cancelled",
                "model.execution.completed",
                "model.execution.failed",
                "chat.notification.cancelled",
            }
        ),
        None,
    )
    if terminal is not None:
        if any(item.event_type == "chat.notification.cancelled" for item in prior):
            fabric._cancel_pending_notification_resources(capsule, request_id)
        return {
            "capsule_id": capsule.capsule_id,
            "session_id": capsule.session.session_id,
            "request_id": request_id,
            "status": terminal,
            "accepted": False,
        }

    pending_notification = (any(item.event_type == "chat.notification.message" for item in prior)
                            and not any(item.event_type == "model.execution.started" for item in prior))
    def release_foreground():
        if pending_notification or not fabric._mediated_chat_available(capsule):
            return
        # Only run after H1 proves that no resumed executor owns this turn.
        operation_id, workload_id, graph_id = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
        authority = fabric._operation_authority(operation_id)
        snapshot = authority.snapshot()
        if snapshot is None:
            return
        if (snapshot.owner_capsule_id != capsule.capsule_id
                or snapshot.graph.graph_id != graph_id or len(snapshot.workloads) != 1
                or snapshot.workloads[0].workload_id != workload_id
                or snapshot.workloads[0].owner_capsule_id != capsule.capsule_id):
            raise ModelHarnessRuntimeError("cancelled chat foreground ownership differs")
        workload = snapshot.workloads[0]
        if workload.lease_id is None:
            return  # Conversation cancellation is not proof of resource cleanup.
        fabric._finish_chat_resource_operation(authority, workload_id=workload_id,
            lease_id=workload.lease_id, fencing_token=workload.fencing_token,
            succeeded=False, failure_reason="user_cancelled")

    def checked_release_foreground():
        try:
            release_foreground()
        except Exception as exc:
            try:
                fabric._emit(level="WARNING", event_type="orchestrator.chat.cancel_cleanup_failed",
                    message="Foreground cleanup could not be confirmed during Stop.",
                    details={"capsule_id": capsule.capsule_id, "request_id": request_id,
                             "error_type": type(exc).__name__}, outcome="cleanup_unconfirmed")
            except Exception:
                pass  # Diagnostics never replace the cleanup failure.
            raise ChatForegroundCleanupPending(
                "Resource cleanup could not be verified. Review request status before trying Stop again."
            ) from exc

    result = fabric.harness.runtime.cancel_chat_turn(capsule.session,
        request_id=request_id, release_foreground=checked_release_foreground)
    if result["status"] == "working":
        with fabric._active_chat_lock:
            active = fabric._active_chat_cancellations.get(key)
            if active is not None:
                active.set()
        return {"capsule_id": capsule_id, "session_id": capsule.session.session_id,
                "request_id": request_id, "status": "cancel_requested" if active is not None else "working",
                "accepted": active is not None}
    if result["changed"] and not pending_notification and fabric._mediated_chat_available(capsule):
        try:
            operation_id, _, _ = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
            control = fabric._saved_chat_work_control(capsule, request_id, fabric._operation_authority(operation_id), prior)
            fabric._save_chat_work_receipt(capsule, request_id, control)
        except Exception as receipt_error:
            fabric._emit(level="WARNING", event_type="orchestrator.chat.cancel_receipt_unavailable",
                message="Saved work receipt unavailable; cancellation completed.",
                details={"capsule_id": capsule.capsule_id, "request_id": request_id,
                         "error_type": type(receipt_error).__name__}, outcome="receipt_unavailable")

    closing_note = None
    if result["changed"] and not pending_notification:
        # Step 5a: a cut own-tools turn's record names the AR calls that ran; Stop closes it with that note.
        try:
            from .chat_native_turn import CUT_ROW, cut_turn_note
            closed = cut_turn_note(fabric, capsule.capsule_id, request_id)
            if closed is not None:
                closing_note = closed["note"]
                fabric._emit(level="WARNING", event_type="orchestrator.chat.cut_turn_closed",
                           message=CUT_ROW.format(count=len(closed["steps"])),
                           details={"capsule_id": capsule.capsule_id, "request_id": request_id,
                                    "found_at": "stop", "steps": closed["steps"]}, outcome="closed")
        except Exception:
            closing_note = None  # The note never blocks Stop.
    if pending_notification:
        fabric._cancel_pending_notification_resources(capsule, request_id)
    fabric._cancel_chat_mailbox_message(capsule.capsule_id, request_id)
    fabric.historical_archive.refresh(
        default_chat_history_binding(stream_id, capsule.capsule_id)
    )
    fabric._emit(
        level="WARNING",
        event_type="orchestrator.chat.cancelled",
        message="Cancelled one exact capsule chat turn.",
        details={
            "capsule_id": capsule.capsule_id,
            "request_id": request_id,
        },
        outcome="cancelled",
        duration_ms=max(0, int(round((time.monotonic() - started) * 1000))),
    )
    return {
        "capsule_id": capsule.capsule_id,
        "session_id": capsule.session.session_id,
        "request_id": request_id,
        "status": result["status"],
        "accepted": result["changed"],
        **({} if closing_note is None else {"closing_note": closing_note}),
    }


def chat_tool_control(fabric, *, capsule_id, request_id, action, invocation_id=None, expected_invocation_sha256=None,
                      approval_id=None, approved_by=None, expires_at_ns=None, check_approval=None,
                      expected_plan_hash=None):
    from .orchestrator_fabric import _identifier
    if fabric.harness is None:
        raise RuntimeError("the optional model harness is not enabled")
    request_id = _identifier(request_id, "request_id", maximum=128)
    from .model_route_switching import request_capsule
    capsule = request_capsule(fabric, fabric._chat_capsule(capsule_id), request_id)
    if action == "approve" and invocation_id is not None:
        # approve1: a card that ended unapproved (declined, not answered, superseded) is never approved after.
        from .chat_approval_answer import lapsed_message, lapsed_reason
        lapsed = lapsed_reason(fabric, capsule, request_id, str(invocation_id))
        if lapsed is not None:
            raise ValueError(lapsed_message(lapsed))
    settlement = fabric._settle_expired_chat_approval(capsule, request_id)
    if settlement is not None:
        closure = {key: value for key, value in settlement.items() if key != "window"}
        expired_window = settlement["window"]
        operation_id, _, _ = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
        if action == "pending":
            return {"operation_id": operation_id, "pending": [], "approval_window": expired_window, **closure}
        if action in {"approve", "decline"}:
            raise ValueError("This turn has expired; no approval was saved. Send a new request to continue from saved work.")
        if action == "status":
            if invocation_id is None:
                raise ValueError("invocation_id is required for tool status")
            authority = fabric._operation_authority(operation_id)
            events = authority.event_store.read_correlation(authority.stream_id, "tool/" + invocation_id)
            if not events:
                raise KeyError(invocation_id)
            if (any(event.event_type in {"mediated_tool.approval_required", "mediated_tool.approved"}
                    for event in events)
                    and not any(event.event_type in {"mediated_tool.succeeded", "mediated_tool.failed",
                                                    "mediated_tool.indeterminate"} for event in events)):
                return {"state": "expired", "receipt": None, "pending": None, **closure}
    provider = fabric._capsule_model_executor(
        capsule,
        role="worker",
        request_id=request_id,
        dispatch_id=fabric._model_dispatch_id(
            "chat-control", capsule.capsule_id, request_id
        ),
    )
    fabric._verify_chat_executor(capsule, request_id, provider)
    system_context = fabric._chat_request_system_context(capsule, request_id)
    binding = fabric.harness.runtime.routing_policy.bind(
        "chat",
        provider.route,
        core_system_prompt=fabric.harness.runtime.system_prompt
        + "\n\n"
        + system_context,
    )
    composition = fabric._chat_tool_composition(
        capsule,
        request_id,
        binding,
        provider,
        request=None,
    )
    window = composition.control.approval_window()
    expired = window is not None and window["expired"]
    closure = {}
    if expired:
        settlement = fabric._settle_expired_chat_approval(capsule, request_id, composition)
        if settlement is not None:
            closure = {key: value for key, value in settlement.items() if key != "window"}
    if action == "pending":
        return {
            "operation_id": composition.control.operation_id,
            "pending": [] if expired else [item.as_dict() for item in composition.control.pending()],
            **({"approval_window": window} if window is not None else {}),
            **closure,
        }
    if action == "status":
        if invocation_id is None:
            raise ValueError("invocation_id is required for tool status")
        result = composition.control.status(invocation_id)
        if expired and result["state"] in {"approval_required", "approved"}:
            return {"state": "expired", "receipt": None, "pending": None, **closure}
        return result
    if action == "approve":
        if expired:
            raise ValueError("This turn has expired; no approval was saved. Send a new request to continue from saved work.")
        required = {
            "invocation_id": invocation_id,
            "expected_invocation_sha256": expected_invocation_sha256,
            "approval_id": approval_id,
            "approved_by": approved_by,
            "expires_at_ns": expires_at_ns,
        }
        if any(value is None for value in required.values()):
            raise ValueError("exact tool approval fields are required")
        # 5b: read before the answer is saved (the server lets go of a call once it sees its answer).
        from .chat_tool_server import held_call
        held = held_call(capsule.capsule_id, request_id) == str(invocation_id)
        result = composition.control.approve(
            str(invocation_id),
            expected_invocation_sha256=str(expected_invocation_sha256),
            approval_id=str(approval_id),
            approved_by=str(approved_by),
            expires_at_ns=int(expires_at_ns),
            check_approval=check_approval,
            expected_plan_hash=expected_plan_hash,
        )
        # 5b: a call the running turn holds on this card goes on in that turn; the page does not resume it.
        return {**result, "resume_required": not held}
    if action == "decline":
        # approve1 (A): the person's own Decline on this chat's card; then the page's own resume, as after Approve.
        if expired:
            raise ValueError("This turn has expired; no approval was saved. Send a new request to continue from saved work.")
        if invocation_id is None or expected_invocation_sha256 is None:
            raise ValueError("exact tool decline fields are required")
        from .chat_tool_server import held_call
        held = held_call(capsule.capsule_id, request_id) == str(invocation_id)  # 5b, as for approve
        result = composition.control.decline(str(invocation_id),
            expected_invocation_sha256=str(expected_invocation_sha256), reason="declined")
        from .chat_approval_answer import lapsed_row
        lapsed_row(fabric, capsule.capsule_id, request_id, "declined", 1)
        return {**result, "resume_required": not held}
    raise ValueError("chat tool control action is unsupported")


def chat_mailbox_input_matches(fabric, payload, *, request_id, prompt):
    """Verify retained input without publishing or repairing replay evidence."""
    if not isinstance(payload, Mapping) or payload.get("request_id") != request_id:
        return False
    if set(payload) == {"request_id", "prompt"}:
        return isinstance(payload["prompt"], str) and payload["prompt"] == prompt
    if set(payload) != {"request_id", "prompt_artifact"}:
        return False
    reference = payload["prompt_artifact"]
    if not isinstance(reference, Mapping) or set(reference) != {
        "artifact_id", "sha256", "size_bytes", "media_type", "relative_path",
    }:
        return False
    content = prompt.encode("utf-8")
    digest = hashlib.sha256(content).hexdigest()
    # Accept only the exact representation produced by our private text store.
    if (
        type(reference["size_bytes"]) is not int
        or reference["size_bytes"] != len(content)
        or reference["artifact_id"] != f"sha256:{digest}"
        or reference["sha256"] != digest
        or reference["media_type"] != "text/plain; charset=utf-8"
        or reference["relative_path"] != f"blobs/sha256/{digest[:2]}/{digest}"
    ):
        return False
    try:
        artifact = ImmutableHarnessArtifact(**dict(reference))
        return fabric.artifact_store.read(artifact) == content
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("chat prompt artifact failed integrity verification") from exc


def prepare_chat_mailbox_once(fabric, *, capsule, request_id, prompt):
    """Idempotently enqueue and deliver one exact durable chat assignment."""
    from .orchestrator_fabric import MAX_CHAT_INLINE_MAILBOX_BYTES

    snapshot = fabric.agent_graph.snapshot()
    mailbox = next(
        item
        for item in snapshot.mailboxes
        if item.owner_agent_id == capsule.capsule_id
    )
    message_id = f"chat-{request_id}"
    command_token = hashlib.sha256(
        f"{capsule.capsule_id}\0{request_id}".encode("utf-8")
    ).hexdigest()
    existing_message = next(
        (item for item in mailbox.messages if item.message_id == message_id),
        None,
    )
    if existing_message is not None:
        if not fabric._chat_mailbox_input_matches(
            existing_message.payload, request_id=request_id, prompt=prompt,
        ):
            raise RuntimeError(
                "chat request identity conflicts with durable mailbox input"
            )
        if existing_message.state in {"rejected", "expired", "cancelled"}:
            raise RuntimeError("chat request already reached a terminal failure")
        enqueued_snapshot = snapshot
    else:
        graph = fabric.agent_graph
        original = graph.event_store.read_correlation(
            graph.stream_id, f"chat-enqueue-{command_token}"
        )
        if original:
            enqueues = [
                event for event in original
                if event.event_type == "agent_graph.mailbox_message_enqueued"
            ]
            if len(enqueues) != 1:
                raise RuntimeError("chat enqueue journal identity is invalid")
            recorded = enqueues[0].payload
            if (
                recorded.get("message_id") != message_id
                or recorded.get("sender_agent_id") != "user"
                or recorded.get("recipient_agent_id") != capsule.capsule_id
                or not fabric._chat_mailbox_input_matches(
                    recorded.get("payload"), request_id=request_id, prompt=prompt,
                )
            ):
                raise RuntimeError(
                    "chat request identity conflicts with durable mailbox input"
                )
            transitions = [
                event
                for command in (f"chat-ack-{command_token}", f"chat-reject-{command_token}")
                for event in graph.event_store.read_correlation(graph.stream_id, command)
                if event.event_type == "agent_graph.mailbox_message_transitioned"
            ]
            if any(
                event.payload.get("owner_agent_id") != capsule.capsule_id
                or event.payload.get("message_id") != message_id
                for event in transitions
            ):
                raise RuntimeError("chat transition journal identity is invalid")
            if any(
                event.payload.get("state") in {"rejected", "expired", "cancelled"}
                for event in transitions
            ):
                raise RuntimeError("chat request already reached a terminal failure")
            if not any(
                event.payload.get("state") == "acknowledged"
                for event in transitions
            ):
                raise RuntimeError(
                    "released chat request has no durable successful acknowledgement"
                )
            # An empty message ID skips mailbox transitions; runtime.chat
            # still performs durable replay and authority checks.
            return "", command_token
        # Publish only after both retained and journal identities are absent.
        mailbox_payload = {"request_id": request_id, "prompt": prompt}
        if encoded_json_size(mailbox_payload) > MAX_CHAT_INLINE_MAILBOX_BYTES:
            mailbox_payload = {
                "request_id": request_id,
                "prompt_artifact": fabric.artifact_store.put_text(prompt).as_dict(),
            }
        enqueued_snapshot = fabric.agent_graph.enqueue_message(
            expected_graph_revision=snapshot.revision,
            expected_mailbox_revision=mailbox.revision,
            message_id=message_id,
            sender_agent_id="user",
            recipient_agent_id=capsule.capsule_id,
            message_type="assignment",
            visibility="private",
            created_at_ns=max(time.time_ns(), 1),
            deadline_at_ns=None,
            payload=mailbox_payload,
            command_id=f"chat-enqueue-{command_token}",
        ).snapshot
    delivered_mailbox = next(
        item
        for item in enqueued_snapshot.mailboxes
        if item.owner_agent_id == capsule.capsule_id
    )
    current_message = next(
        item for item in delivered_mailbox.messages if item.message_id == message_id
    )
    if current_message.state == "queued":
        fabric.agent_graph.transition_message(
            expected_graph_revision=enqueued_snapshot.revision,
            owner_agent_id=capsule.capsule_id,
            expected_mailbox_revision=delivered_mailbox.revision,
            message_id=message_id,
            state="delivered",
            observed_at_ns=max(time.time_ns(), 1),
            command_id=f"chat-deliver-{command_token}",
        )
    return message_id, command_token


MAX_CHAT_MAILBOX_CONFLICT_ATTEMPTS = 10
MAX_CHAT_MAILBOX_CAPACITY_ATTEMPTS = 4
_CHAT_MAILBOX_LOCK_GUARD = threading.Lock()


def _chat_mailbox_lock(fabric) -> threading.Lock:
    lock = getattr(fabric, "_chat_mailbox_setup_lock", None)
    if lock is not None:
        return lock
    with _CHAT_MAILBOX_LOCK_GUARD:
        lock = getattr(fabric, "_chat_mailbox_setup_lock", None)
        if lock is None:
            lock = threading.Lock()
            try:
                setattr(fabric, "_chat_mailbox_setup_lock", lock)
            except (AttributeError, TypeError):
                return lock
        return lock


def prepare_chat_mailbox(fabric, *, capsule, request_id, prompt):
    capacity_errors = {
        "mailbox enqueue rejected: mailbox_byte_limit",
        "mailbox enqueue rejected: mailbox_message_limit",
    }
    last_capacity_error = None
    conflict_attempts = 0
    capacity_attempts = 0
    # Serialize concurrent mailbox setup calls on the same fabric so simultaneous
    # first-turn chats across sibling capsules do not race each other's graph revision.
    with _chat_mailbox_lock(fabric):
        while True:
            try:
                return fabric._prepare_chat_mailbox_once(
                    capsule=capsule,
                    request_id=request_id,
                    prompt=prompt,
                )
            except DurableAgentGraphConflict as exc:
                reason = str(exc)
                if reason not in capacity_errors:
                    if (
                        reason.startswith("mailbox enqueue rejected:")
                        and reason != "mailbox enqueue rejected: revision_mismatch"
                    ):
                        raise ValueError(reason) from exc
                    conflict_attempts += 1
                    if conflict_attempts >= MAX_CHAT_MAILBOX_CONFLICT_ATTEMPTS:
                        break
                    # Brief bounded backoff lets concurrent non-chat graph writes finish.
                    time.sleep(min(0.005 * conflict_attempts, 0.04))
                    continue
                last_capacity_error = reason
                capacity_attempts += 1
                snapshot = fabric.agent_graph.snapshot()
                mailbox = next(
                    item for item in snapshot.mailboxes
                    if item.owner_agent_id == capsule.capsule_id
                )
                prefix = []
                for message in mailbox.messages:
                    if message.state not in {"acknowledged", "rejected", "expired", "cancelled"}:
                        break
                    prefix.append(message)
                    if len(prefix) == 16:
                        break
                if not prefix:
                    raise RuntimeError(
                        f"{last_capacity_error}; no terminal mailbox prefix can be reclaimed"
                    ) from exc
                if capacity_attempts >= MAX_CHAT_MAILBOX_CAPACITY_ATTEMPTS:
                    break
                through_sequence = prefix[-1].sequence
                release_token = hashlib.sha256(
                    f"{capsule.capsule_id}\0{request_id}\0{snapshot.revision}\0{mailbox.revision}\0{through_sequence}".encode("utf-8")
                ).hexdigest()
                try:
                    fabric.agent_graph.release_terminal_mailbox_messages(
                        expected_graph_revision=snapshot.revision,
                        owner_agent_id=capsule.capsule_id,
                        expected_mailbox_revision=mailbox.revision,
                        through_sequence=through_sequence,
                        command_id=f"chat-release-{release_token}",
                    )
                except DurableAgentGraphConflict:
                    continue
                # Retry enqueue against fresh graph and mailbox revisions.
    if last_capacity_error is not None:
        raise RuntimeError(
            f"{last_capacity_error}; bounded mailbox reclamation retries exhausted"
        )
    raise RuntimeError("chat mailbox setup repeatedly conflicted")


def chat_request_system_context(fabric, capsule, request_id, *, notice=None, master_facts=''):
    from .orchestrator_fabric import _identifier
    stage_delivery = getattr(fabric, "production_stage_delivery", None)
    application_updates = getattr(fabric, 'application_updates', None)
    mailbox_wakes = getattr(fabric, "mailbox_wake_delivery", None)
    if isinstance(notice, ModelBackupNotice):
        return fabric.chat_backups.system_context(capsule, notice)
    if isinstance(notice, ApplicationUpdateNotice):
        if application_updates is None:
            raise ModelHarnessRuntimeError('Application update authority is not composed')
        return application_updates.system_context(capsule, notice)
    if isinstance(notice, ProductionStageNotice):
        if stage_delivery is None:
            raise ModelHarnessRuntimeError("Production stage authority is not composed")
        return stage_delivery.system_context(capsule, notice)
    if isinstance(notice, MailboxWakeNotice):
        if mailbox_wakes is None:
            raise ModelHarnessRuntimeError("Mailbox wake authority is not composed")
        # If this wake notice was already accepted earlier (approval resume / retry),
        # prefer the exact stored system context bound to its original acceptance hash.
        prior_events = fabric.harness.runtime.store.read_correlation(session_stream_id(capsule.session), request_id)
        prior_inputs = [e for e in prior_events if e.event_type == "chat.notification.message"]
        if prior_inputs:
            started = next((e.payload for e in reversed(prior_events) if e.event_type == "model.execution.started"), None)
            anchor = (started or {}).get("system_context_sha256") or prior_inputs[0].payload.get("system_context_sha256")
            stored = next(
                (
                    e.payload.get("system_context")
                    for e in reversed(prior_events)
                    if e.event_type == "turn.context.stored"
                    and e.payload.get("system_context_sha256") == anchor
                ),
                None,
            ) if anchor else None
            if isinstance(stored, str) and hashlib.sha256(stored.encode("utf-8")).hexdigest() == anchor:
                return stored
        return mailbox_wakes.system_context(capsule, notice)
    # Approval/cancellation reconstructs the same typed notice, never a user prompt.
    stage_events = fabric.harness.runtime.store.read_correlation(session_stream_id(capsule.session), request_id)
    stage_inputs = [e for e in stage_events if e.event_type == "chat.notification.message"]
    if stage_inputs and json.loads(stage_inputs[0].payload['content']).get('origin') == 'model.backup':
        return fabric.chat_backups.system_context(capsule, fabric.chat_backups.accepted_notice(stage_inputs[0]))
    if stage_inputs and json.loads(stage_inputs[0].payload['content']).get('origin') == 'application.source.result':
        if application_updates is None:
            raise ModelHarnessRuntimeError('Application update authority is not composed')
        return application_updates.system_context(capsule, application_updates.accepted_notice(stage_inputs[0]))
    if stage_inputs and json.loads(stage_inputs[0].payload["content"]).get("origin") == "production.stage":
        if stage_delivery is None:
            raise ModelHarnessRuntimeError("Production stage authority is not composed")
        return stage_delivery.system_context(capsule, stage_delivery.accepted_notice(stage_inputs[0]))
    if stage_inputs and json.loads(stage_inputs[0].payload["content"]).get("origin") == WAKE_ORIGIN:
        if mailbox_wakes is None:
            raise ModelHarnessRuntimeError("Mailbox wake authority is not composed")
        # Preserve exact stored system context across pauses/restarts if capsule state changed since acceptance.
        started = next((e.payload for e in reversed(stage_events) if e.event_type == "model.execution.started"), None)
        anchor = (started or {}).get("system_context_sha256") or stage_inputs[0].payload.get("system_context_sha256")
        stored = next(
            (
                e.payload.get("system_context")
                for e in reversed(stage_events)
                if e.event_type == "turn.context.stored"
                and e.payload.get("system_context_sha256") == anchor
            ),
            None,
        ) if anchor else None
        if isinstance(stored, str) and hashlib.sha256(stored.encode("utf-8")).hexdigest() == anchor:
            return stored
        return mailbox_wakes.system_context(capsule, mailbox_wakes.accepted_notice(stage_inputs[0]))
    base = fabric._request_context_base(capsule, request_id)
    # Already accepted notifications retain the exact authority context they
    # hashed, including legacy paused turns. Never rewrite their identities.
    prior = fabric.harness.runtime.store.read_correlation(
        session_stream_id(capsule.session), request_id,
    )
    accepted = [event for event in prior if event.event_type == "chat.notification.message"]
    if len(accepted) > 1:
        raise ModelHarnessRuntimeError("notification request identity has duplicate notices")
    started = next((event.payload for event in reversed(prior)
                    if event.event_type == "model.execution.started"), None)
    users = [event for event in prior if event.event_type == "chat.user.message"]
    inputs = accepted or users
    anchor = ((started or {}).get("system_context_sha256")
              or (inputs[0].payload.get("system_context_sha256") if len(inputs) == 1 else None))
    # Source244 (auditor S3): a started turn replays the exact bytes it bound, stored when it started.
    stored = next((event.payload.get("system_context") for event in reversed(prior)
                   if event.event_type == "turn.context.stored"
                   and event.payload.get("system_context_sha256") == anchor), None) if anchor else None
    if isinstance(stored, str) and hashlib.sha256(stored.encode("utf-8")).hexdigest() == anchor:
        return stored
    if accepted:
        # Reconstruct the same context for exact tool approval/cancellation.
        # The routing hash still rejects any context that differs from admission.
        value = json.loads(accepted[0].payload["content"])
        if value.get("origin") != "workflow.completion" or value.get("instruction_authority") is not False:
            raise ModelHarnessRuntimeError("notification provenance is invalid")
    elif notice is not None:
        if notice.request_id != request_id:
            raise ModelHarnessRuntimeError("notification request identity mismatch")
        value = notice.as_dict()
    else:
        # A user request is composed from the current state. The runtime refuses a replay whose context no
        # longer matches its accepted hash (Source245: no base-only anchor). The copy label is immutable branch
        # metadata, so a released copy never prevents reconstructing a saved reply or grants access to its files.
        if len(users) > 1:
            raise ModelHarnessRuntimeError("chat request identity has duplicate inputs")
        from .workspace_session_bindings import (
            capsule_workspace_context, capsule_workspace_reference,
        )
        resolver = capsule_workspace_reference if users else capsule_workspace_context
        reference = resolver(fabric, capsule.capsule_id)
        if not users:
            base += master_facts
        if reference is None:
            return base
        return base + (
            "\n\nHost workspace copy reference: use this exact experiment_id "
            "for workspace file listing and reads; a capsule ID is not a copy ID. "
            "This metadata does not grant permissions or prove files are still "
            "available. Tools enforce current access and copy state.\n"
            + json.dumps({"workspace_copy": reference}, sort_keys=True,
                         ensure_ascii=True, separators=(",", ":"))
        )
    workflow_id = _identifier(value["completion"]["workflow_id"], "workflow_id", maximum=128)
    # Source244: a started turn returned its stored bytes above; anything else is composed from typed parts.
    return fabric._workflow_return_context(capsule, request_id, base, value, workflow_id)


def request_context_base(fabric, capsule, request_id):
    base = fabric._capsule_system_context(capsule)
    if fabric.task_build_authority is not None:
        base += fabric.task_build_authority.context_suffix(capsule, request_id)
    if fabric.task_workspace_authority is not None:
        base += fabric.task_workspace_authority.context_suffix(capsule, request_id)
    if fabric.task_execution_authority is not None:
        base += fabric.task_execution_authority.context_suffix(capsule, request_id)
    return base


def workflow_return_context(fabric, capsule, request_id, base, value, workflow_id):
    """Source244 (auditor S3): the return turn's instruction, composed from typed parts. No replace on text."""
    from .orchestrator_fabric import capsule_has_capability
    from . import harness_routing
    from .workflow_return_context import compose, compose_without_reader
    if not capsule_has_capability(fabric, capsule, "orchestrators.read"):
        return compose_without_reader(base, request_id=request_id, workflow_id=workflow_id)
    system_prompt = fabric.harness.runtime.system_prompt

    def fits(candidate):
        # Optional guidance must fit the same core-prompt limit as bind() (retfix1: bind's own bound, not a skill's
        # 16K text cap); the call's route-window context fit still checks the whole request. The 32 KiB is the
        # runtime's own system_context bound (model_harness_runtime), so a context over it could not be sent.
        return (len((system_prompt + "\n\n" + candidate).encode("utf-8")) <= harness_routing.MAX_ROUTED_PROMPT_BYTES
                and len(candidate.encode("utf-8")) <= 32 * 1024)
    execution, workspace = fabric.task_execution_authority, fabric.task_workspace_authority
    compact = getattr(execution, "compact_workflow_continuation_context", None)
    context, facts = compose(
        base, request_id=request_id, workflow_id=workflow_id, status=value["completion"]["status"],
        round_count=value["completion"]["round_count"],
        card=(execution.workflow_continuation_context(capsule, request_id, workflow_id)
              if execution is not None else ""),
        compact_card=(lambda: compact(capsule, request_id, workflow_id)) if callable(compact) else None,
        workspace_card=(workspace.workflow_continuation_context(capsule, request_id, workflow_id)
                        if workspace is not None else ""),
        fits=fits)
    for layer, candidate in facts["dropped"]:
        # Source209 (auditor 212151): an optional layer left out for size says which, and by how much.
        fabric._emit(level="WARNING", event_type="orchestrator.optional_layer.dropped",
                   message="Optional guidance was left out because it does not fit.", outcome="degraded",
                   details={"layer": layer, "workflow_id": workflow_id,
                            "core_bytes": len((system_prompt + "\n\n" + candidate).encode("utf-8")),
                            "core_limit_bytes": harness_routing.MAX_ROUTED_PROMPT_BYTES,
                            "context_bytes": len(candidate.encode("utf-8")), "context_limit_bytes": 32 * 1024})
    fabric._emit(level="INFO", event_type="orchestrator.workflow_return.context",
               message="Workflow return context composed.", outcome="success",
               details={"status": value["completion"]["status"], "framed": facts["framed"],
                        "chars": len(context), "card": facts["card"]})
    return context


def notification_busy(fabric, capsule_id):
    """Read-only hint; normal notification admission still owns the race."""
    capsule = fabric._chat_capsule(capsule_id)
    with fabric._active_chat_lock:
        if any(key[0] == capsule.capsule_id for key in fabric._active_chat_cancellations):
            return "session_busy"
    if fabric.harness is None:
        return None
    runtime = fabric.harness.runtime
    events = runtime.context_checkpoint_store.read_chat_window(session_stream_id(capsule.session))
    if events and runtime._conversation_state(events, capsule.session).status == "awaiting_reply":
        return "conversation_busy"
    return None


def chat_tool_history_reader(fabric, capsule, mediated):
    from .orchestrator_fabric import capsule_has_capability
    if not mediated:
        return None
    from .mediated_tool_builtin import tool_discovery_version_for_binding
    available = None

    def authorized():
        current = fabric._retained_capsule(capsule.capsule_id)
        return (capsule_has_capability(fabric, current, "history.read") and capsule.capsule_id
                in fabric.history_authority("capsule/" + capsule.capsule_id).readable_capsule_ids)

    def lookup(event, binding):
        nonlocal available
        if available is None:
            if not authorized():
                raise PermissionError("Earlier tool evidence is not readable")
            catalog = fabric._chat_application_catalog(capsule,
                discovery_version=tool_discovery_version_for_binding(binding))
            available = ({"application.service.read", "tool.invoke"}.issubset(binding.role.authorities)
                         and any(s.skill_id == "application.services" for s in binding.selected_skills)
                         and any(e["capability_id"] == "history.read" for e in catalog.entries()))
        return fabric._chat_reference_cache.lines(capsule.capsule_id, event,
            tool_discovery_version_for_binding(binding) >= 72) if available else ()
    lookup.authorized = authorized
    return lookup


def chat_memory_context(fabric, capsule, prompt, cancellation):
    """Own opt-in records and explicit granted block sources under H1."""
    from .orchestrator_fabric import capsule_has_capability
    from .conversation_branches import branch_metadata
    metadata = branch_metadata(fabric, capsule.capsule_id)
    if metadata is not None and metadata.get("automatic_memory") is False:
        return None
    # The master inherits the application catalog, just like ordinary chat
    # tools; descendants use their explicitly assigned capabilities (parity-1: or every one, as the master).
    if not capsule_has_capability(fabric, capsule, "history.read"):
        return None
    def check():
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        fabric.require_capsule_permission(principal_id=f"capsule/{capsule.capsule_id}",
            capsule_id=capsule.capsule_id, permission="read_content")
    def check_source(source_id):
        check()
        fabric.require_capsule_permission(principal_id=f"capsule/{capsule.capsule_id}",
            capsule_id=source_id, permission="read_content")
    snapshot = fabric.memory.recall(capsule_id=capsule.capsule_id, prompt=prompt,
        observed_at_ms=time.time_ns() // 1_000_000, check=check,
        check_source=check_source)
    from .conversation_auto_recall import recall_conversation
    return recall_conversation(fabric, capsule, prompt, snapshot, check)


def completed_chat_reply(fabric, capsule_id, request_id, prompt):
    from .orchestrator_fabric import _identifier
    if fabric.harness is None:
        return None
    capsule = fabric._chat_capsule(capsule_id)
    request_id = _identifier(request_id, "request_id", maximum=128)
    outcome = fabric.harness.runtime.completed_chat_reply(capsule.session, request_id, prompt)
    if outcome is None:
        return None
    from .chat_native_turn import present_reply
    return present_reply(fabric, capsule.capsule_id, outcome)


def start_idle_routing_rebind(fabric, *, delay_seconds: float = 0.0):
    """Source214: after startup, move idle chat agents to an installed routing update in the background, so the
    first chat after an update finds its agent current instead of waiting for the whole-history scan."""
    from .orchestrator_fabric import _manual_routing_updates
    if fabric.harness is None or _manual_routing_updates():
        return None
    delay = max(0.0, float(delay_seconds))
    def _run():
        if delay > 0.0:
            time.sleep(delay)
        fabric._idle_routing_rebind_pass()
    thread = threading.Thread(
        target=_run if delay > 0.0 else fabric._idle_routing_rebind_pass,
        name="ar-routing-rebind",
        daemon=True,
    )
    thread.start()
    return thread


def idle_routing_rebind_pass(fabric):
    """One pass over the chat agents used in the recent window, most recently used first (Source216, auditor
    020437 F1). Older agents move on their next chat, as before 214. Before each agent it waits while other work
    runs, so it never competes with a chat, workflow or media job for the disk. A busy or blocked agent is left
    to its next chat, as before. One agent's failure never stops the pass; it is logged, and that agent's next
    chat checks again."""
    from .orchestrator_fabric import _CHAT_CAPSULE_KINDS, _CHAT_CAPSULE_STATES, _routing_update_recent_days
    started = time.monotonic_ns()
    days = _routing_update_recent_days()
    cutoff = time.time_ns() - days * 86_400 * 1_000_000_000
    chats = [item for item in fabric.agent_graph.snapshot().capsules
             if item.capsule_kind in _CHAT_CAPSULE_KINDS and item.status in _CHAT_CAPSULE_STATES]
    # Source217 (auditor 024839 F2): the history reads that date each agent wait for running work too, and are
    # timed, so the summary shows whether they need one grouped query.
    waited = fabric._wait_while_work_runs() if days and chats else 0
    read_started = time.monotonic_ns()
    dated = fabric._last_messages_at_ns(chats) if days else {}  # Source220: one read for every agent.
    used = [(dated.get(item.capsule_id, 0), item) for item in chats] if days else []
    capsules = [item for at, item in sorted(used, key=lambda row: row[0], reverse=True) if at >= cutoff]
    result = {"examined": 0, "moved": 0, "failed": 0, "left_for_next_chat": len(chats) - len(capsules),
              "waited_ms": waited, "recent_days": days, "prefixes_saved": 0, "yielded": 0,
              "recency_read_ms": (time.monotonic_ns() - read_started) // 1_000_000}
    for capsule in capsules:
        result["examined"] += 1
        try:
            result["waited_ms"] += fabric._wait_while_work_runs()
            moved = fabric._rebind_routing_when_idle(capsule, background=True)
            result["moved"] += int(moved)
            # Source265: the background pass, not a read, keeps the history prefix verified for a restart.
            # Even when a recently-used agent is already on the current routing policy, warm and persist
            # its verified history prefix once while idle so UI/status reads do not re-verify thousands of
            # events in small timed slices after startup.
            windows = fabric.harness.runtime.context_checkpoint_store.history_windows
            stream_id = session_stream_id(capsule.session)
            if not moved and hasattr(windows, "read_policy_events"):
                try:
                    windows.read_policy_events(
                        stream_id,
                        should_yield=lambda cid=capsule.capsule_id: (
                            fabric._routing_waited_on(cid) or fabric._work_running()
                        ),
                    )
                except HistoryCheckUnfinished:
                    # Save whatever verified prefix progress was made before yielding.
                    result["prefixes_saved"] += int(windows.save_verified(stream_id))
                    raise
            result["prefixes_saved"] += int(windows.save_verified(stream_id))
        except (RoutingScanYielded, HistoryCheckUnfinished):  # sw28: the history walk yields the same way.
            result["yielded"] += 1  # Source266: a chat was waiting on this agent; it checks the agent itself.
        except Exception as exc:
            result["failed"] += 1
            fabric._emit(level="WARNING", event_type="orchestrator.routing.policy.idle_pass_failed",
                       message="An agent's background routing check failed; its next chat checks again.",
                       details={"capsule_id": capsule.capsule_id, "error": type(exc).__name__}, outcome="failed")
    # OW34 / Burst #2: ensure optional workflow-dispatch index exists off the
    # startup path, persist the verified agent_graph prefix, and drain stale locks.
    try:
        fabric._wait_while_work_runs()
        if hasattr(fabric.event_store, "ensure_workflow_dispatch_index"):
            fabric.event_store.ensure_workflow_dispatch_index()
        if hasattr(fabric.event_store, "ensure_stream_seq_hash_index"):
            fabric.event_store.ensure_stream_seq_hash_index()
    except Exception as exc:
        _FABRIC_LOGGER.warning(
            "Background maintenance could not ensure event-store indexes (%s: %s)", type(exc).__name__, exc,
        )
    try:
        fabric._wait_while_work_runs()
        fabric.agent_graph.save_verified_prefix()
    except Exception as exc:
        _FABRIC_LOGGER.warning(
            "Background maintenance could not save the verified agent-graph prefix (%s: %s)",
            type(exc).__name__, exc,
        )
    try:
        for _ in range(12):
            fabric._wait_while_work_runs()
            removed = fabric.event_store.cleanup_stale_execution_locks(
                limit=1000, max_seconds=1.5
            )
            if removed == 0:
                break
    except Exception as exc:
        _FABRIC_LOGGER.warning(
            "Background maintenance could not clean up stale execution locks (%s: %s)", type(exc).__name__, exc,
        )
    fabric._emit(level="INFO", event_type="orchestrator.routing.policy.idle_pass",
               message="The background routing check after startup finished.",
               details={**result, "elapsed_ms": (time.monotonic_ns() - started) // 1_000_000},
               outcome="completed")
    return result


def last_messages_at_ns(fabric, capsules):
    """Source220 (auditor 024839 F2): every agent's last use in one read, not two per agent. It only orders
    and skips agents in the background pass; each agent's own check still reads and verifies its history."""
    streams = {session_stream_id(item.session): item.capsule_id for item in capsules}
    newest = fabric.event_store.newest_event_times(streams, ("chat.user.message", "chat.notification.message"))
    return {capsule_id: newest.get(stream, 0) for stream, capsule_id in streams.items()}


def work_running(fabric):
    """Source216: a chat turn in this process, or any unexpired active resource lease (chats, model calls,
    workflow steps, builds, tools and media jobs all hold one while they run)."""
    with fabric._active_chat_lock:
        if fabric._active_chat_cancellations:
            return True
    with fabric._routing_rebind_locks_guard:
        if fabric._routing_waiting:  # Source266: a caller waiting on an agent's routing check is work too.
            return True
    if fabric.resource_broker is None:
        return False
    now = time.time_ns()
    return any(lease.status == "active" and lease.receipt.expires_at_ns > now
               for lease in fabric.resource_broker.active_leases())


def wait_while_work_runs(fabric):
    """Source216 (auditor 020437 F1): the background pass yields to real work instead of sleeping between agents.
    It wakes on the broker's release signal; the 30 s recheck covers work released in another process or
    expired, which that signal does not see. Returns the milliseconds waited."""
    from .orchestrator_fabric import _ROUTING_PASS_RECHECK_SECONDS
    started = time.monotonic_ns()
    while True:
        seen = None if fabric.resource_broker is None else fabric.resource_broker.release_count()
        if not fabric._work_running():
            return (time.monotonic_ns() - started) // 1_000_000
        with fabric._routing_rebind_locks_guard:
            waiting = bool(fabric._routing_waiting)
            if waiting:
                fabric._routing_waiting_gone.clear()
        if waiting:
            # Source266 (gk3): a caller waiting on an agent's check releases no broker lease; its leaving wakes this.
            fabric._routing_waiting_gone.wait(_ROUTING_PASS_RECHECK_SECONDS)
        elif seen is None:
            time.sleep(_ROUTING_PASS_RECHECK_SECONDS)
        else:
            fabric.resource_broker.wait_for_release(seen, _ROUTING_PASS_RECHECK_SECONDS)


def rebind_routing_when_idle(fabric, capsule, *, background=False):
    """Source214: one routing check per agent at a time. Source266: a foreground caller (a chat, a notice, a
    workflow preflight) first checks the agent without the lock and goes on when it is current. Otherwise it marks
    the agent waiting and takes the lock; the background pass after startup stands down at its next stream or
    step, so the caller runs the check itself rather than waiting out the whole pass."""
    if background:
        with fabric._routing_agent_lock(capsule.capsule_id):
            return fabric._rebind_routing_when_idle_once(capsule, background=True)
    try:
        fabric.harness.runtime.validate_session_policy_compatibility(capsule.session)
        if not fabric._routing_agent_lock(capsule.capsule_id).locked():
            return False
        # Current, but a check of this agent is still finishing (gk3: the archive refresh after its rebind holds
        # the archive's write lock): wait for it as a foreground caller rather than meet that lock in recall.
    except HarnessSessionPolicyMismatch as exc:
        if exc.policy_kind != "routing":
            return False
    with fabric._foreground_routing(capsule.capsule_id):
        return fabric._rebind_routing_when_idle_once(capsule)


@contextmanager
def foreground_routing(fabric, capsule_id):
    """Source266: hold one agent's routing lock for a foreground caller, marked waiting while it waits and works,
    so the background pass yields to it."""
    with fabric._routing_rebind_locks_guard:
        fabric._routing_waiting[capsule_id] = fabric._routing_waiting.get(capsule_id, 0) + 1
    try:
        with fabric._routing_agent_lock(capsule_id):
            yield
    finally:
        with fabric._routing_rebind_locks_guard:
            left = fabric._routing_waiting.pop(capsule_id) - 1
            if left:
                fabric._routing_waiting[capsule_id] = left
            elif not fabric._routing_waiting:
                fabric._routing_waiting_gone.set()


def rebind_routing_when_idle_once(fabric, capsule, *, background=False):
    """After a routing-policy update, move an idle agent to the installed policy by itself, with the receipt
    Manage > Update model routing writes. True when it moved. A busy or blocked session, a system-prompt
    mismatch, or the saved manual setting leaves it to the explicit update, refused as before."""
    from .orchestrator_fabric import _manual_routing_updates
    if _manual_routing_updates():
        return False
    runtime = fabric.harness.runtime
    compat_started = time.monotonic_ns()  # Source220
    try:
        runtime.validate_session_policy_compatibility(capsule.session)
        return False
    except HarnessSessionPolicyMismatch as exc:
        if exc.policy_kind != "routing":
            return False
    compat_ns = time.monotonic_ns() - compat_started
    scan = {}
    should_yield = None
    if background:
        def should_yield():
            return fabric._routing_waited_on(capsule.capsule_id)
    status = runtime.session_routing_policy_status(capsule.session, timing=scan, should_yield=should_yield)
    # Source214: where the history scan spent its time (session stream, operation streams), on the automatic path.
    fabric._emit(level="INFO", event_type="orchestrator.routing.policy.status_scanned",
               message="Timed an idle agent's routing check.",
               details={"capsule_id": capsule.capsule_id, "rebind_allowed": bool(status.get("rebind_allowed")),
                        "operation_streams": scan.get("operation_streams", 0),
                        "streams_read": scan.get("streams_read", 0), "events_read": scan.get("events_read", 0),
                        "session_stream_ms": scan.get("session_stream_ns", 0) // 1_000_000,
                        "operation_streams_ms": scan.get("operation_streams_ns", 0) // 1_000_000,
                        "policy_events_ms": scan.get("policy_events_ns", 0) // 1_000_000,
                        "stream_listing_ms": scan.get("stream_listing_ns", 0) // 1_000_000,
                        "compat_check_ms": compat_ns // 1_000_000,
                        "records_used": scan.get("records_used", 0)},  # Source261
               outcome="measured")
    if not status.get("rebind_allowed"):
        return False
    if should_yield is not None and should_yield():
        raise RoutingScanYielded("routing check yielded to a waiting caller")
    old, new = status["persisted_policy_sha256"], status["current_policy_sha256"]
    try:
        # One command per agent and policy pair: a repeat is the same receipt, never a second rebind.
        key = hashlib.sha256(f"{capsule.capsule_id}:{old}:{new}".encode()).hexdigest()[:40]
        fabric.rebind_capsule_routing_policy(
            capsule_id=capsule.capsule_id, expected_previous_policy_sha256=old,
            command_id="auto-routing-rebind-" + key,
            observed_at_ns=int(status["observed_at_ns"]), should_yield=should_yield)
        runtime.validate_session_policy_compatibility(capsule.session)
    except RoutingScanYielded:
        raise
    except Exception as exc:
        fabric._emit(level="WARNING", event_type="orchestrator.routing.policy.auto_rebind_failed",
                   message="An idle agent could not move to the installed routing policy by itself.",
                   details={"capsule_id": capsule.capsule_id, "error": type(exc).__name__}, outcome="failed")
        return False
    return True
