"""Crash-safe bounded dispatch for schedules owned by the durable agent graph."""

from __future__ import annotations

import hashlib
import re
import time
from contextlib import AbstractContextManager, ExitStack
from threading import RLock
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .agent_graph_contracts import AGENT_GRAPH_SCHEMA_VERSION, AgentSchedule
from .durable_agent_graph import (
    GRAPH_REVISION_MISMATCH,
    DurableAgentGraphAuthority,
    DurableAgentGraphConflict,
)
from .harness_event_store import (
    HarnessEvent,
    HarnessEventSpec,
    HarnessExecutionLeaseUnavailable,
)
from .operation_debug_log import OperationDebugLog, OperationDebugLogError


MAX_SCHEDULE_DISPATCHES_PER_PASS = 32
MAX_SCHEDULE_DISPATCH_EVENTS = 1_000_000
SCHEDULE_DISPATCH_EVENT_PAGE_SIZE = 5_000
SCHEDULE_DISPATCH_STATUSES = frozenset({"succeeded", "failed", "indeterminate"})

_IDENTIFIER = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_TERMINAL_EVENT_TYPES = frozenset(
    {
        "schedule_dispatch.failed",
        "schedule_dispatch.indeterminate",
        "schedule_dispatch.succeeded",
    }
)
# Every event type a dispatch occurrence can own. The cold bootstrap reads
# exactly these through the (stream_id, event_type, sequence) index.
_DISPATCH_EVENT_TYPES = (
    "schedule_dispatch.prepared",
    "schedule_dispatch.succeeded",
    "schedule_dispatch.failed",
    "schedule_dispatch.indeterminate",
)
# read_stream_events_by_type enforces 1 <= limit <= 1_000.
_MAX_TYPED_EVENT_PAGE = 1_000
# Wave 19: completed occurrences kept in memory (newest by terminal sequence) beside every incomplete one. Each is
# validated once when it is read; only incomplete ones are acted on, so memory and per-tick work stay bounded.
_RECENT_COMPLETED_DISPATCHES = 256


class DurableScheduleDispatcherError(RuntimeError):
    """Base error for schedule dispatch composition."""


class DurableScheduleDispatchIntegrityError(DurableScheduleDispatcherError):
    """Raised when schedule dispatch evidence cannot be reconstructed exactly."""


def _identifier(value: str, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _dispatch_id(graph_id: str, schedule_id: str, revision: int) -> str:
    material = f"{graph_id}:{schedule_id}:{revision}".encode("utf-8")
    return f"schedule-dispatch-{hashlib.sha256(material).hexdigest()}"


def _terminal_command_id(dispatch_id: str, status: str) -> str:
    material = f"{dispatch_id}:{status}".encode("utf-8")
    return f"schedule-terminal-{hashlib.sha256(material).hexdigest()}"


def _dispatch_lock_id(dispatch_id: str) -> str:
    return f"schedule-lock-{hashlib.sha256(dispatch_id.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True)
class ScheduleDispatchEvidence:
    """Content-free evidence returned by an exact schedule handler."""

    evidence_sha256: str
    operation_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_sha256, str) or _SHA256.fullmatch(
            self.evidence_sha256
        ) is None:
            raise ValueError("evidence_sha256 must be lowercase SHA-256")
        if self.operation_id is not None:
            _identifier(self.operation_id, "operation_id")

    def as_dict(self) -> dict[str, Any]:
        return {
            "evidence_sha256": self.evidence_sha256,
            "operation_id": self.operation_id,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ScheduleDispatchEvidence":
        if not isinstance(value, Mapping) or set(value) != {
            "evidence_sha256",
            "operation_id",
        }:
            raise DurableScheduleDispatchIntegrityError(
                "schedule dispatch evidence is malformed"
            )
        return cls(
            evidence_sha256=value["evidence_sha256"],
            operation_id=value["operation_id"],
        )


@dataclass(frozen=True)
class ScheduleDispatchContext:
    """Exact durable occurrence handed to one schedule handler."""

    dispatch_id: str
    schedule: AgentSchedule
    claimed_at_ns: int
    prepared_event_hash: str


@dataclass(frozen=True)
class ScheduleDispatchReceipt:
    """Terminal reconstruction of one schedule occurrence."""

    dispatch_id: str
    schedule: AgentSchedule
    status: str
    prepared_event_hash: str
    terminal_event_hash: str
    evidence: ScheduleDispatchEvidence | None
    failure_code: str | None
    replayed: bool

    def __post_init__(self) -> None:
        _identifier(self.dispatch_id, "dispatch_id")
        if self.status not in SCHEDULE_DISPATCH_STATUSES:
            raise ValueError("schedule dispatch status is unsupported")
        for value, field in (
            (self.prepared_event_hash, "prepared_event_hash"),
            (self.terminal_event_hash, "terminal_event_hash"),
        ):
            if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
                raise ValueError(f"{field} must be lowercase SHA-256")
        if self.status == "succeeded":
            if self.evidence is None or self.failure_code is not None:
                raise ValueError("succeeded dispatch requires only evidence")
        elif self.evidence is not None or not self.failure_code:
            raise ValueError("unsuccessful dispatch requires only failure_code")


@dataclass(frozen=True)
class ScheduleDispatchBatchResult:
    """One bounded wall-clock pass over durable schedule occurrences."""

    receipts: tuple[ScheduleDispatchReceipt, ...]
    missing_handler_schedule_ids: tuple[str, ...]
    remaining_due_schedule_ids: tuple[str, ...]
    recovered_indeterminate_count: int


ScheduleHandler = Callable[[ScheduleDispatchContext], ScheduleDispatchEvidence]


class DurableScheduleDispatcher:
    """Advance and dispatch due schedules exactly once or visibly ambiguously."""

    def __init__(
        self,
        agent_graph: DurableAgentGraphAuthority,
        handlers: Mapping[str, ScheduleHandler],
        *,
        debug_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] | None = None,
        admission: Callable[[AgentSchedule], AbstractContextManager | None] | None = None,
        skip: Callable[[AgentSchedule], bool] | None = None,
        reconcile_prepared: Callable[[AgentSchedule, str, int], ScheduleDispatchEvidence | None] | None = None,
    ) -> None:
        if not isinstance(agent_graph, DurableAgentGraphAuthority):
            raise TypeError("agent_graph must be a DurableAgentGraphAuthority")
        if not isinstance(handlers, Mapping):
            raise TypeError("handlers must be a mapping")
        normalized: dict[str, ScheduleHandler] = {}
        for schedule_id, handler in handlers.items():
            schedule_id = _identifier(schedule_id, "schedule_id")
            if not callable(handler):
                raise TypeError("every schedule handler must be callable")
            normalized[schedule_id] = handler
        if debug_log is not None and not isinstance(debug_log, OperationDebugLog):
            raise TypeError("debug_log must be an OperationDebugLog or null")
        if clock_ns is not None and not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.agent_graph = agent_graph
        self.handlers = normalized
        self.debug_log = debug_log
        self.clock_ns = time.time_ns if clock_ns is None else clock_ns
        # Wave 19: called before a due occurrence is claimed. It returns a held reservation for the owner (kept until
        # the occurrence's terminal event is written), or None to leave the occurrence due and skip it this pass.
        self.admission = admission
        # Wave 19: a cheap check against the pass's own snapshot (an owner being retired). True leaves the schedule due
        # and passes over it before its lease, snapshot or admission is taken, and outside the bounded scan.
        self.skip = skip
        if reconcile_prepared is not None and not callable(reconcile_prepared):
            raise TypeError("reconcile_prepared must be callable or null")
        self._reconcile_prepared = reconcile_prepared
        self._replay_lock = RLock()
        self._replay_sequence = 0
        self._replay_head_hash: str | None = None
        self._replayed_dispatches: dict[str, tuple[HarnessEvent, ...]] = {}
        self._incomplete_dispatches: dict[str, tuple[HarnessEvent, ...]] = {}
        # Wave 19: every completed dispatch id (compact), so warm replay refuses a later event for one whose events
        # were pruned from _replayed_dispatches exactly as cold replay does.
        self._completed_dispatch_ids: set[str] = set()

    def _emit(
        self,
        *,
        event_type: str,
        level: str,
        message: str,
        outcome: str,
        dispatch_id: str | None = None,
        details: Mapping[str, object] | None = None,
    ) -> None:
        if self.debug_log is None:
            return
        correlation: dict[str, object] = {"graph_id": self.agent_graph.graph_id}
        if dispatch_id is not None:
            correlation["dispatch_id"] = dispatch_id
        try:
            self.debug_log.emit(
                level=level,
                event_type=event_type,
                component="durable_schedule_dispatcher",
                message=message,
                correlation=correlation,
                details=details,
                outcome=outcome,
                durable=level != "DEBUG",
            )
        except OperationDebugLogError:
            return

    def _bootstrap_dispatch_events(self) -> dict[str, tuple[HarnessEvent, ...]]:
        """Cold start: read only dispatch events through the type index.

        The shared session stream holds thousands of unrelated conversation and
        graph events; a full replay fetched and hashed every one of them only
        to discard it (Wave 10: 129.7 s on a cold 407 MiB store). The stream
        head and the typed reads share one SQLite read snapshot, so no append
        can land between them. Every selected row's predecessor link and the
        stream head are verified by the store; the projection is published
        only after the whole snapshot succeeds. Later ticks continue from the
        verified head through the hash-chain-anchored tail read.
        """
        store = self.agent_graph.event_store
        stream_id = self.agent_graph.stream_id
        page_limit = max(1, min(SCHEDULE_DISPATCH_EVENT_PAGE_SIZE, _MAX_TYPED_EVENT_PAGE))
        collected: list[HarnessEvent] = []
        with store.read_snapshot():
            _, stream_sequence, stream_head_hash, _ = store.session_routing_fingerprint(
                self.agent_graph.session, include_operations=False
            )
            if stream_sequence > MAX_SCHEDULE_DISPATCH_EVENTS:
                raise DurableScheduleDispatchIntegrityError(
                    "schedule dispatch stream exceeds its reconstruction limit"
                )
            if stream_sequence > 0:
                for event_type in _DISPATCH_EVENT_TYPES:
                    type_cursor = 0
                    while True:
                        chunk = store.read_stream_events_by_type(
                            stream_id,
                            event_type,
                            after_sequence=type_cursor,
                            limit=page_limit,
                        )
                        for event in chunk:
                            if (
                                event.stream_id != stream_id
                                or event.event_type != event_type
                                or not type_cursor < event.sequence <= stream_sequence
                            ):
                                raise DurableScheduleDispatchIntegrityError(
                                    "schedule dispatch index page is out of order"
                                )
                            type_cursor = event.sequence
                            collected.append(event)
                        if len(chunk) < page_limit or type_cursor >= stream_sequence:
                            break
        collected.sort(key=lambda event: event.sequence)
        grouped: dict[str, list[HarnessEvent]] = {}
        previous_sequence = 0
        for event in collected:
            if event.sequence == previous_sequence:
                raise DurableScheduleDispatchIntegrityError(
                    "schedule dispatch index returned one sequence twice"
                )
            previous_sequence = event.sequence
            if event.payload.get("graph_id") != self.agent_graph.graph_id:
                continue
            grouped.setdefault(event.correlation_id, []).append(event)
        # Publish only after the entire snapshot verified.
        self._publish(grouped, set(grouped), cold=True)
        self._replay_sequence = stream_sequence
        self._replay_head_hash = stream_head_hash
        return dict(self._replayed_dispatches)

    def _publish(self, grouped: Mapping[str, Any], touched: set[str], *, cold: bool = False) -> None:
        """Wave 19: validate each occurrence read just now (`touched`) once, then keep every incomplete occurrence and
        only the most recently completed ones (every completed id is remembered; a cold replay starts that set over).
        Raises before publishing anything when one is invalid."""
        incomplete: dict[str, tuple[HarnessEvent, ...]] = {}
        completed: list[tuple[int, str, tuple[HarnessEvent, ...]]] = []
        for dispatch_id, events in grouped.items():
            events = tuple(events)
            if dispatch_id in touched:
                receipt = self._receipt(events, replayed=True)
                if receipt is not None and receipt.dispatch_id != dispatch_id:
                    raise DurableScheduleDispatchIntegrityError(
                        "schedule dispatch grouping identity differs"
                    )
                done = receipt is not None
            else:
                done = dispatch_id not in self._incomplete_dispatches
            if done:
                completed.append((events[-1].sequence, dispatch_id, events))
            else:
                incomplete[dispatch_id] = events
        completed.sort(key=lambda item: item[0])
        kept = {dispatch_id: events for _, dispatch_id, events in completed[-_RECENT_COMPLETED_DISPATCHES:]}
        self._replayed_dispatches = {
            dispatch_id: (kept.get(dispatch_id) or incomplete[dispatch_id])
            for dispatch_id in grouped
            if dispatch_id in kept or dispatch_id in incomplete
        }
        self._incomplete_dispatches = incomplete
        done_ids = {dispatch_id for _, dispatch_id, _ in completed}
        self._completed_dispatch_ids = done_ids if cold else self._completed_dispatch_ids | done_ids

    def _dispatch_events(self) -> dict[str, tuple[HarnessEvent, ...]]:
        # Cold: indexed dispatch events anchored to one verified stream head.
        # Warm: verify only the tail after our last accepted head, keeping only
        # dispatch events, never the unrelated conversation/graph history.
        with self._replay_lock:
            if self._replay_sequence == 0:
                return self._bootstrap_dispatch_events()
            cursor = self._replay_sequence
            previous_hash = self._replay_head_hash
            grouped: dict[str, list[HarnessEvent]] | None = None
            touched: set[str] = set()
            while True:
                page = self.agent_graph.event_store.read_stream_page(
                    self.agent_graph.stream_id,
                    after_sequence=cursor,
                    limit=SCHEDULE_DISPATCH_EVENT_PAGE_SIZE,
                )
                if page.stream_sequence > MAX_SCHEDULE_DISPATCH_EVENTS:
                    raise DurableScheduleDispatchIntegrityError(
                        "schedule dispatch stream exceeds its reconstruction limit"
                    )
                for event in page.events:
                    if event.previous_event_hash != previous_hash:
                        raise DurableScheduleDispatchIntegrityError(
                            "schedule dispatch cache anchor differs from event chain"
                        )
                    previous_hash = event.event_hash
                    if (not event.event_type.startswith("schedule_dispatch.")
                            or event.payload.get("graph_id") != self.agent_graph.graph_id):
                        continue
                    if grouped is None:
                        grouped = {key: list(value) for key, value in self._replayed_dispatches.items()}
                    if event.correlation_id in self._completed_dispatch_ids and event.correlation_id not in grouped:
                        # Its pruned events held a prepared and a terminal event: refused like a cold replay.
                        raise DurableScheduleDispatchIntegrityError(
                            "schedule occurrence must have exactly one prepared event"
                            if event.event_type == "schedule_dispatch.prepared"
                            else "schedule occurrence has multiple terminal events"
                        )
                    grouped.setdefault(event.correlation_id, []).append(event)
                    touched.add(event.correlation_id)
                if not page.has_more:
                    if previous_hash != page.stream_head_hash:
                        raise DurableScheduleDispatchIntegrityError(
                            "schedule dispatch cache differs from stream head"
                        )
                    # Publish only after the entire observed tail verifies.
                    if grouped is not None:
                        self._publish(grouped, touched)
                    self._replay_sequence = page.next_sequence
                    self._replay_head_hash = page.stream_head_hash
                    return dict(self._replayed_dispatches)
                if page.next_sequence <= cursor:
                    raise DurableScheduleDispatchIntegrityError(
                        "schedule dispatch event paging made no progress"
                    )
                cursor = page.next_sequence

    @staticmethod
    def _prepared(events: tuple[HarnessEvent, ...]) -> HarnessEvent:
        prepared = [
            event for event in events if event.event_type == "schedule_dispatch.prepared"
        ]
        if len(prepared) != 1:
            raise DurableScheduleDispatchIntegrityError(
                "schedule occurrence must have exactly one prepared event"
            )
        return prepared[0]

    @staticmethod
    def _schedule(prepared: HarnessEvent) -> AgentSchedule:
        try:
            schedule = AgentSchedule.from_dict(prepared.payload.get("schedule"))
        except Exception as exc:
            raise DurableScheduleDispatchIntegrityError(
                "prepared schedule snapshot is invalid"
            ) from exc
        if prepared.payload.get("dispatch_id") != prepared.correlation_id:
            raise DurableScheduleDispatchIntegrityError(
                "prepared dispatch identity differs from correlation"
            )
        return schedule

    def _receipt(
        self,
        events: tuple[HarnessEvent, ...],
        *,
        replayed: bool,
    ) -> ScheduleDispatchReceipt | None:
        prepared = self._prepared(events)
        terminal = [event for event in events if event.event_type in _TERMINAL_EVENT_TYPES]
        if not terminal:
            return None
        if len(terminal) != 1:
            raise DurableScheduleDispatchIntegrityError(
                "schedule occurrence has multiple terminal events"
            )
        event = terminal[0]
        status = event.event_type.removeprefix("schedule_dispatch.")
        if (
            event.payload.get("dispatch_id") != prepared.correlation_id
            or event.payload.get("prepared_event_hash") != prepared.event_hash
            or event.payload.get("status") != status
        ):
            raise DurableScheduleDispatchIntegrityError(
                "schedule terminal event differs from its prepared occurrence"
            )
        evidence_value = event.payload.get("evidence")
        evidence = (
            None
            if evidence_value is None
            else ScheduleDispatchEvidence.from_dict(evidence_value)
        )
        return ScheduleDispatchReceipt(
            dispatch_id=prepared.correlation_id,
            schedule=self._schedule(prepared),
            status=status,
            prepared_event_hash=prepared.event_hash,
            terminal_event_hash=event.event_hash,
            evidence=evidence,
            failure_code=event.payload.get("failure_code"),
            replayed=replayed,
        )

    def _append_terminal(
        self,
        prepared: HarnessEvent,
        *,
        status: str,
        evidence: ScheduleDispatchEvidence | None,
        failure_code: str | None,
    ) -> ScheduleDispatchReceipt:
        if status not in SCHEDULE_DISPATCH_STATUSES:
            raise ValueError("schedule dispatch status is unsupported")
        payload = {
            "schema_version": AGENT_GRAPH_SCHEMA_VERSION,
            "graph_id": self.agent_graph.graph_id,
            "dispatch_id": prepared.correlation_id,
            "schedule_id": self._schedule(prepared).schedule_id,
            "schedule_revision": self._schedule(prepared).revision,
            "status": status,
            "prepared_event_hash": prepared.event_hash,
            "evidence": None if evidence is None else evidence.as_dict(),
            "failure_code": failure_code,
            "terminal_at_ns": self.clock_ns(),
        }
        from .durable_agent_graph import MAX_AGENT_GRAPH_STREAM_EVENTS
        stream_id = self.agent_graph.stream_id
        terminal_spec = HarnessEventSpec(
            event_type=f"schedule_dispatch.{status}",
            payload=payload,
            occurred_at_ns=payload["terminal_at_ns"],
        )

        def _bounded_terminal_events(connection):
            row = connection.execute(
                "SELECT sequence FROM harness_streams WHERE stream_id=?",
                (stream_id,),
            ).fetchone()
            sequence = 0 if row is None else int(row["sequence"])
            if sequence >= MAX_AGENT_GRAPH_STREAM_EVENTS:
                raise DurableAgentGraphConflict(
                    "Retained graph event capacity is exhausted; history remains readable. Back up and review storage."
                )
            return (terminal_spec,)

        with self.agent_graph._mutation_lease():
            events = self.agent_graph.event_store.append_command(
                command_id=_terminal_command_id(prepared.correlation_id, status),
                command={
                    "event_type": f"schedule_dispatch.{status}",
                    "payload": payload,
                },
                stream_id=stream_id,
                stream_kind="session",
                session=self.agent_graph.session,
                operation_id=None,
                correlation_id=prepared.correlation_id,
                events=_bounded_terminal_events,
            )
        receipt = self._receipt((prepared, events[0]), replayed=False)
        if receipt is None:
            raise DurableScheduleDispatchIntegrityError(
                "terminal command did not produce a receipt"
            )
        return receipt

    def _dispatch_one(
        self,
        schedule: AgentSchedule,
        *,
        now_ns: int,
    ) -> ScheduleDispatchReceipt | None:
        dispatch_id = _dispatch_id(
            schedule.graph_id,
            schedule.schedule_id,
            schedule.revision,
        )
        try:
            execution_lease = self.agent_graph.event_store.acquire_execution_lease(
                _dispatch_lock_id(dispatch_id)
            )
        except HarnessExecutionLeaseUnavailable:
            return None
        with ExitStack() as scope:
            scope.enter_context(execution_lease)
            current = self.agent_graph.snapshot()
            current_schedule = next(
                (
                    item
                    for item in current.schedules
                    if item.schedule_id == schedule.schedule_id
                ),
                None,
            )
            if (
                current_schedule is None
                or not current_schedule.enabled
                or current_schedule.next_due_at_ns > now_ns
                or current_schedule.revision != schedule.revision
            ):
                return None
            if self.admission is not None:
                reservation = self.admission(current_schedule)
                if reservation is None:
                    return None  # Owner fenced or archived: nothing is claimed, so no occurrence is consumed.
                scope.enter_context(reservation)
            try:
                claimed = self.agent_graph.claim_schedule_dispatch(
                    current_schedule.schedule_id,
                    dispatch_id,
                    expected_graph_revision=current.revision,
                    expected_schedule_revision=current_schedule.revision,
                    observed_at_ns=now_ns,
                    command_id=dispatch_id,
                )
            except DurableAgentGraphConflict as error:
                if str(error) == GRAPH_REVISION_MISMATCH:
                    return None  # Retry this occurrence on a later pass.
                raise
            prepared = next(
                event
                for event in claimed.events
                if event.event_type == "schedule_dispatch.prepared"
            )
            context = ScheduleDispatchContext(
                dispatch_id=dispatch_id,
                schedule=current_schedule,
                claimed_at_ns=now_ns,
                prepared_event_hash=prepared.event_hash,
            )
            self._emit(
                event_type="harness.schedule.started",
                level="INFO",
                message="Durable schedule occurrence dispatch started",
                outcome="started",
                dispatch_id=dispatch_id,
                details={
                    "schedule_id": current_schedule.schedule_id,
                    "schedule_revision": current_schedule.revision,
                    "goal_id": current_schedule.goal_id,
                    "owner_capsule_id": current_schedule.owner_capsule_id,
                },
            )
            try:
                evidence = self.handlers[current_schedule.schedule_id](context)
                if not isinstance(evidence, ScheduleDispatchEvidence):
                    raise TypeError(
                        "schedule handler must return ScheduleDispatchEvidence"
                    )
            except Exception as error:
                receipt = self._append_terminal(
                    prepared,
                    status="failed",
                    evidence=None,
                    failure_code=f"handler_error:{type(error).__name__}"[:256],
                )
                self._emit(
                    event_type="harness.schedule.failed",
                    level="ERROR",
                    message="Durable schedule occurrence dispatch failed",
                    outcome="failed",
                    dispatch_id=dispatch_id,
                    details={
                        "schedule_id": current_schedule.schedule_id,
                        "error_type": type(error).__name__,
                    },
                )
            else:
                receipt = self._append_terminal(
                    prepared,
                    status="succeeded",
                    evidence=evidence,
                    failure_code=None,
                )
                self._emit(
                    event_type="harness.schedule.succeeded",
                    level="INFO",
                    message="Durable schedule occurrence dispatch succeeded",
                    outcome="succeeded",
                    dispatch_id=dispatch_id,
                    details={
                        "schedule_id": current_schedule.schedule_id,
                        "operation_id": evidence.operation_id,
                        "evidence_sha256": evidence.evidence_sha256,
                    },
                )
            return receipt

    def dispatch_due(
        self,
        *,
        now_ns: int,
        max_dispatches: int = MAX_SCHEDULE_DISPATCHES_PER_PASS,
    ) -> ScheduleDispatchBatchResult:
        """Reconcile ambiguous effects, then dispatch a bounded due set."""

        if isinstance(now_ns, bool) or not isinstance(now_ns, int) or now_ns < 1:
            raise ValueError("now_ns must be a positive integer")
        if (
            isinstance(max_dispatches, bool)
            or not isinstance(max_dispatches, int)
            or not 1 <= max_dispatches <= MAX_SCHEDULE_DISPATCHES_PER_PASS
        ):
            raise ValueError(
                f"max_dispatches must be between 1 and {MAX_SCHEDULE_DISPATCHES_PER_PASS}"
            )
        receipts: list[ScheduleDispatchReceipt] = []
        recovered = 0

        # Wave 19: every occurrence was validated once when it was read; only incomplete ones need recovery.
        with self._replay_lock:
            self._dispatch_events()
            incomplete = [self._prepared(events) for events in self._incomplete_dispatches.values()]
        for prepared in sorted(incomplete, key=lambda event: event.sequence):
            if len(receipts) >= max_dispatches:
                break
            try:
                execution_lease = self.agent_graph.event_store.acquire_execution_lease(
                    _dispatch_lock_id(prepared.correlation_id)
                )
            except HarnessExecutionLeaseUnavailable:
                continue
            reconcile_failed = None
            with execution_lease:
                current_events = self.agent_graph.event_store.read_correlation(
                    self.agent_graph.stream_id,
                    prepared.correlation_id,
                )
                current_receipt = self._receipt(current_events, replayed=True)
                if current_receipt is not None:
                    continue
                prepared_event = self._prepared(current_events)
                reconciled_evidence = None
                if self._reconcile_prepared is not None:
                    # Isolate per-occurrence errors so one broken or transiently failing
                    # prepared occurrence remains un-terminalized for retry without
                    # starving other incomplete occurrences or healthy due schedules.
                    try:
                        candidate = self._reconcile_prepared(
                            self._schedule(prepared_event),
                            prepared_event.correlation_id,
                            int(prepared_event.payload.get("claimed_at_ns", 1)),
                        )
                    except Exception as error:
                        reconcile_failed = error
                    else:
                        if isinstance(candidate, ScheduleDispatchEvidence):
                            reconciled_evidence = candidate
                if reconcile_failed is None:
                    if reconciled_evidence is not None:
                        receipt = self._append_terminal(
                            prepared_event,
                            status="succeeded",
                            evidence=reconciled_evidence,
                            failure_code=None,
                        )
                    else:
                        receipt = self._append_terminal(
                            prepared_event,
                            status="indeterminate",
                            evidence=None,
                            failure_code="prepared_without_terminal",
                        )
            if reconcile_failed is not None:
                self._emit(
                    event_type="harness.schedule.reconcile_failed",
                    level="WARNING",
                    message="Prepared schedule reconciliation failed; skipping occurrence so due schedules continue",
                    outcome="failed",
                    dispatch_id=prepared.correlation_id,
                    details={
                        "error_type": type(reconcile_failed).__name__,
                        "error": str(reconcile_failed)[:200],
                    },
                )
                continue
            receipts.append(receipt)
            if reconciled_evidence is None:
                recovered += 1
                self._emit(
                    event_type="harness.schedule.indeterminate",
                    level="ERROR",
                    message="Prepared schedule effect is indeterminate and was not replayed",
                    outcome="indeterminate",
                    dispatch_id=receipt.dispatch_id,
                    details={
                        "schedule_id": receipt.schedule.schedule_id,
                        "schedule_revision": receipt.schedule.revision,
                    },
                )
            else:
                self._emit(
                    event_type="harness.schedule.reconciled",
                    level="INFO",
                    message="Reconciled already-committed durable schedule effect",
                    outcome="succeeded",
                    dispatch_id=receipt.dispatch_id,
                    details={
                        "schedule_id": receipt.schedule.schedule_id,
                        "schedule_revision": receipt.schedule.revision,
                        "evidence_sha256": reconciled_evidence.evidence_sha256,
                    },
                )

        snapshot = self.agent_graph.snapshot()
        due = sorted(
            (
                item
                for item in snapshot.schedules
                if item.enabled and item.next_due_at_ns <= now_ns
            ),
            key=lambda item: (item.next_due_at_ns, item.schedule_id),
        )
        missing = tuple(
            item.schedule_id for item in due if item.schedule_id not in self.handlers
        )
        dispatchable = [item for item in due if item.schedule_id in self.handlers]
        remaining_slots = max_dispatches - len(receipts)
        # Wave 19: only an occurrence actually dispatched uses a slot. One left due (its owner fenced, or another
        # dispatcher holding it) is passed over, within a bounded scan, so it never holds up later runnable schedules.
        # Owners being retired are passed over before the scan (skip), so they neither cost a lease and snapshots
        # each tick nor use up the scan budget of the schedules behind them.
        if self.skip is not None:
            dispatchable = [item for item in dispatchable if not self.skip(item)]
        dispatched = 0
        for schedule in dispatchable[:max(max_dispatches * 8, 32)]:
            if dispatched >= remaining_slots:
                break
            receipt = self._dispatch_one(schedule, now_ns=now_ns)
            if receipt is not None:
                receipts.append(receipt)
                dispatched += 1

        final_snapshot = self.agent_graph.snapshot()
        remaining = tuple(
            item.schedule_id
            for item in sorted(
                final_snapshot.schedules,
                key=lambda item: (item.next_due_at_ns, item.schedule_id),
            )
            if item.enabled
            and item.next_due_at_ns <= now_ns
            and item.schedule_id in self.handlers
        )
        return ScheduleDispatchBatchResult(
            receipts=tuple(receipts),
            missing_handler_schedule_ids=missing,
            remaining_due_schedule_ids=remaining,
            recovered_indeterminate_count=recovered,
        )


__all__ = [
    "MAX_SCHEDULE_DISPATCHES_PER_PASS",
    "MAX_SCHEDULE_DISPATCH_EVENTS",
    "SCHEDULE_DISPATCH_EVENT_PAGE_SIZE",
    "SCHEDULE_DISPATCH_STATUSES",
    "DurableScheduleDispatchIntegrityError",
    "DurableScheduleDispatcher",
    "DurableScheduleDispatcherError",
    "ScheduleDispatchBatchResult",
    "ScheduleDispatchContext",
    "ScheduleDispatchEvidence",
    "ScheduleDispatchReceipt",
    "ScheduleHandler",
]
