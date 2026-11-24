from __future__ import annotations

import hashlib
import threading
from itertools import count
from pathlib import Path

from agent_rocko.agent_graph_contracts import (
    AGENT_GRAPH_SCHEMA_VERSION,
    AgentCapsule,
    AgentGoal,
    AgentSchedule,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.durable_schedule_dispatcher import (
    DurableScheduleDispatcher,
    ScheduleDispatchEvidence,
)
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.operation_debug_log import OperationDebugLog


def _session() -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")


def _clock(start: int = 30_000_000_000):
    values = count(start)
    return lambda: next(values)


def _schedule(schedule_id: str, *, kind: str = "once", due: int = 10_000_000_000):
    return AgentSchedule(
        AGENT_GRAPH_SCHEMA_VERSION,
        "graph-1",
        schedule_id,
        "rocko",
        "goal-1",
        kind,
        5_000_000_000 if kind == "interval" else None,
        due,
        True,
        0,
    )


def _authority(tmp_path: Path, schedules: tuple[AgentSchedule, ...]):
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    authority = DurableAgentGraphAuthority(
        event_store,
        session=_session(),
        graph_id="graph-1",
    )
    snapshot = authority.create_capsule(
        AgentCapsule(
            AGENT_GRAPH_SCHEMA_VERSION,
            "graph-1",
            "rocko",
            _session(),
            "master_orchestrator",
            "system",
            None,
            "Rocko",
            "Own scheduled work",
            "active",
            "logical",
            0,
            1_000_000_000,
            1_000_000_000,
            None,
            (),
            (),
            True,
            8,
        ),
        expected_graph_revision=0,
        command_id="create-rocko",
    ).snapshot
    snapshot = authority.create_goal(
        AgentGoal(
            AGENT_GRAPH_SCHEMA_VERSION,
            "graph-1",
            "goal-1",
            "rocko",
            None,
            "Exercise a bounded existing schedule",
            "active",
            ("schedule-evidence",),
            2_000_000_000,
            None,
            0,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="create-goal",
    ).snapshot
    for item in schedules:
        snapshot = authority.create_schedule(
            item,
            expected_graph_revision=snapshot.revision,
            command_id=f"create-{item.schedule_id}",
        ).snapshot
    return authority


def _evidence(schedule_id: str) -> ScheduleDispatchEvidence:
    return ScheduleDispatchEvidence(
        hashlib.sha256(schedule_id.encode()).hexdigest(),
        f"operation-{schedule_id}",
    )


def test_once_schedule_claim_and_terminal_are_hash_linked_and_not_replayed(
    tmp_path: Path,
):
    authority = _authority(tmp_path, (_schedule("once-1"),))
    calls = 0

    def handler(context):
        nonlocal calls
        calls += 1
        assert context.schedule.schedule_id == "once-1"
        assert context.schedule.revision == 0
        return _evidence("once-1")

    dispatcher = DurableScheduleDispatcher(
        authority,
        {"once-1": handler},
        clock_ns=_clock(),
    )
    result = dispatcher.dispatch_due(now_ns=10_000_000_000)

    assert calls == 1
    assert len(result.receipts) == 1
    receipt = result.receipts[0]
    assert receipt.status == "succeeded"
    assert receipt.evidence == _evidence("once-1")
    assert not authority.snapshot().schedules[0].enabled
    assert authority.snapshot().schedules[0].revision == 1
    events = authority.event_store.read_correlation(
        authority.stream_id, receipt.dispatch_id
    )
    assert [item.event_type for item in events] == [
        "agent_graph.schedule_advanced",
        "schedule_dispatch.prepared",
        "schedule_dispatch.succeeded",
    ]
    assert authority.event_store.verify_stream(authority.stream_id)[0] == 6

    replay = dispatcher.dispatch_due(now_ns=20_000_000_000)
    assert replay.receipts == ()
    assert calls == 1


def test_interval_schedule_catches_up_once_and_can_dispatch_next_revision(
    tmp_path: Path,
):
    authority = _authority(tmp_path, (_schedule("interval-1", kind="interval"),))
    revisions: list[int] = []

    def handler(context):
        revisions.append(context.schedule.revision)
        return _evidence("interval-1")

    dispatcher = DurableScheduleDispatcher(
        authority,
        {"interval-1": handler},
        clock_ns=_clock(),
    )
    first = dispatcher.dispatch_due(now_ns=21_000_000_000)
    assert first.receipts[0].status == "succeeded"
    schedule = authority.snapshot().schedules[0]
    assert schedule.next_due_at_ns == 25_000_000_000
    assert schedule.revision == 1

    second = dispatcher.dispatch_due(now_ns=25_000_000_000)
    assert second.receipts[0].dispatch_id != first.receipts[0].dispatch_id
    assert authority.snapshot().schedules[0].next_due_at_ns == 30_000_000_000
    assert revisions == [0, 1]


def test_handler_failure_is_terminal_and_does_not_retry_the_occurrence(tmp_path: Path):
    authority = _authority(tmp_path, (_schedule("once-fails"),))
    calls = 0

    def handler(_context):
        nonlocal calls
        calls += 1
        raise RuntimeError("expected test failure")

    dispatcher = DurableScheduleDispatcher(
        authority,
        {"once-fails": handler},
        clock_ns=_clock(),
    )
    first = dispatcher.dispatch_due(now_ns=10_000_000_000)
    assert first.receipts[0].status == "failed"
    assert first.receipts[0].failure_code == "handler_error:RuntimeError"
    assert dispatcher.dispatch_due(now_ns=20_000_000_000).receipts == ()
    assert calls == 1


def test_restart_marks_prepared_without_terminal_indeterminate_without_dispatch(
    tmp_path: Path,
):
    authority = _authority(tmp_path, (_schedule("once-crash"),))
    snapshot = authority.snapshot()
    schedule = snapshot.schedules[0]
    dispatch_id = "schedule-dispatch-" + hashlib.sha256(
        b"graph-1:once-crash:0"
    ).hexdigest()
    authority.claim_schedule_dispatch(
        schedule.schedule_id,
        dispatch_id,
        expected_graph_revision=snapshot.revision,
        expected_schedule_revision=schedule.revision,
        observed_at_ns=10_000_000_000,
        command_id=dispatch_id,
    )
    calls = 0

    def handler(_context):
        nonlocal calls
        calls += 1
        return _evidence("once-crash")

    recovered = DurableScheduleDispatcher(
        authority,
        {"once-crash": handler},
        clock_ns=_clock(),
    ).dispatch_due(now_ns=20_000_000_000)
    assert recovered.recovered_indeterminate_count == 1
    assert recovered.receipts[0].status == "indeterminate"
    assert recovered.receipts[0].failure_code == "prepared_without_terminal"
    assert calls == 0

    repeated = DurableScheduleDispatcher(
        authority,
        {"once-crash": handler},
        clock_ns=_clock(),
    ).dispatch_due(now_ns=30_000_000_000)
    assert repeated.receipts == ()
    assert calls == 0


def test_live_dispatch_lease_prevents_false_crash_recovery(tmp_path: Path):
    authority = _authority(tmp_path, (_schedule("once-live"),))
    started = threading.Event()
    release = threading.Event()
    result_holder = []

    def handler(_context):
        started.set()
        assert release.wait(timeout=5)
        return _evidence("once-live")

    active = DurableScheduleDispatcher(
        authority,
        {"once-live": handler},
        clock_ns=_clock(),
    )
    thread = threading.Thread(
        target=lambda: result_holder.append(
            active.dispatch_due(now_ns=10_000_000_000)
        )
    )
    thread.start()
    assert started.wait(timeout=5)

    concurrent = DurableScheduleDispatcher(
        authority,
        {"once-live": handler},
        clock_ns=_clock(),
    ).dispatch_due(now_ns=20_000_000_000)
    assert concurrent.receipts == ()
    assert concurrent.recovered_indeterminate_count == 0

    release.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert result_holder[0].receipts[0].status == "succeeded"


def test_dispatch_pass_is_bounded_and_reports_remaining_due_work(tmp_path: Path):
    authority = _authority(
        tmp_path,
        (_schedule("once-a"), _schedule("once-b"), _schedule("once-c")),
    )
    handlers = {
        schedule_id: (lambda context: _evidence(context.schedule.schedule_id))
        for schedule_id in ("once-a", "once-b", "once-c")
    }
    dispatcher = DurableScheduleDispatcher(authority, handlers, clock_ns=_clock())
    first = dispatcher.dispatch_due(now_ns=10_000_000_000, max_dispatches=1)
    assert len(first.receipts) == 1
    assert first.remaining_due_schedule_ids == ("once-b", "once-c")
    second = dispatcher.dispatch_due(now_ns=10_000_000_000, max_dispatches=2)
    assert len(second.receipts) == 2
    assert second.remaining_due_schedule_ids == ()


def test_missing_handler_leaves_schedule_due_and_unadvanced(tmp_path: Path):
    authority = _authority(tmp_path, (_schedule("once-missing"),))
    result = DurableScheduleDispatcher(
        authority,
        {},
        clock_ns=_clock(),
    ).dispatch_due(now_ns=10_000_000_000)
    assert result.receipts == ()
    assert result.missing_handler_schedule_ids == ("once-missing",)
    assert authority.snapshot().schedules[0] == _schedule("once-missing")


def test_atomic_schedule_claim_is_idempotent_with_the_same_exact_command(
    tmp_path: Path,
):
    authority = _authority(tmp_path, (_schedule("once-idempotent"),))
    snapshot = authority.snapshot()
    schedule = snapshot.schedules[0]
    dispatch_id = "schedule-dispatch-" + hashlib.sha256(
        b"graph-1:once-idempotent:0"
    ).hexdigest()
    first = authority.claim_schedule_dispatch(
        schedule.schedule_id,
        dispatch_id,
        expected_graph_revision=snapshot.revision,
        expected_schedule_revision=0,
        observed_at_ns=10_000_000_000,
        command_id=dispatch_id,
    )
    replay = authority.claim_schedule_dispatch(
        schedule.schedule_id,
        dispatch_id,
        expected_graph_revision=snapshot.revision,
        expected_schedule_revision=0,
        observed_at_ns=10_000_000_000,
        command_id=dispatch_id,
    )
    assert replay.snapshot.sha256() == first.snapshot.sha256()
    assert [item.event_hash for item in replay.events] == [
        item.event_hash for item in first.events
    ]


def test_schedule_dispatch_writes_start_and_terminal_tell_all_records(tmp_path: Path):
    authority = _authority(tmp_path, (_schedule("once-logged"),))
    debug_log = OperationDebugLog(tmp_path / "logs")
    result = DurableScheduleDispatcher(
        authority,
        {"once-logged": lambda _context: _evidence("once-logged")},
        debug_log=debug_log,
        clock_ns=_clock(),
    ).dispatch_due(now_ns=10_000_000_000)
    records = debug_log.tail(limit=20)
    assert result.receipts[0].status == "succeeded"
    assert [item["event_type"] for item in records] == [
        "harness.schedule.started",
        "harness.schedule.succeeded",
    ]
    assert records[-1]["details"]["schedule_id"] == "once-logged"
