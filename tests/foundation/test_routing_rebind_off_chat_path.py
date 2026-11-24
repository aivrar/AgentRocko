"""Source214 (auditor 010446): after a routing update the idle chat agent moves off the chat path, once."""
import threading
import uuid

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id, session_stream_id
from agent_rocko.model_harness_runtime import HarnessSessionPolicyMismatch, RoutingPolicyRebindConflict
from .test_orchestration_workflow import _Scenario
from .test_workflow_policy_preflight import _append, _sessions, _stale_policy


def _operation(runtime, session, operation_id, *event_types, correlation="attempt"):
    identity = "history-" + uuid.uuid4().hex
    runtime.store.append_command(
        command_id=identity, command={"event_type": "history"},
        stream_id=operation_stream_id(session, operation_id), stream_kind="operation",
        session=session, operation_id=operation_id, correlation_id=correlation,
        events=tuple(HarnessEventSpec(kind, {}) for kind in event_types))


def _stale_master(tmp_path, finished=3):
    """The master agent with finished operations in its history, then an installed routing update."""
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = scenario.fabric.harness.runtime
    session = _sessions(scenario)["rocko"]
    runtime._ensure_session(session)
    for index in range(finished):
        _operation(runtime, session, f"history-{index}", "recursive.model.started", "recursive.model.completed")
    _append(runtime, session, "chat.user.message", {"content": "hello"})  # Source216: used just now.
    _append(runtime, session, "routing.policy.bound", _stale_policy(runtime))
    return scenario.fabric, runtime, session


def _rebound(runtime, session):
    return [event for event in runtime.store.read_stream(session_stream_id(session))
            if event.event_type == "routing.policy.rebound"]


def _scans(runtime):
    rows = []
    emit = runtime.debug_log.emit
    def record(**kwargs):
        if kwargs["event_type"] == "harness.routing.policy.scanned":
            rows.append(kwargs["details"])
        return emit(**kwargs)
    runtime.debug_log.emit = record
    return rows


def test_the_background_pass_moves_the_idle_master_and_the_first_chat_finds_it_current(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    scans = _scans(runtime)
    statuses = []
    emit = fabric._emit
    def record(**kwargs):
        if kwargs.get("event_type") == "orchestrator.routing.policy.status_scanned":
            statuses.append(kwargs["details"])
        return emit(**kwargs)
    fabric._emit = record
    thread = fabric.start_idle_routing_rebind()
    thread.join(60)
    assert not thread.is_alive()
    runtime.validate_session_policy_compatibility(session)  # Current before any chat.
    assert len(_rebound(runtime, session)) == 1
    assert fabric._rebind_routing_when_idle(fabric._chat_capsule("rocko")) is False  # What chat runs first: no work.
    [status] = statuses
    assert status["operation_streams"] == 3 and status["streams_read"] == 3 and status["events_read"] == 6
    assert status["rebind_allowed"] and {"session_stream_ms", "operation_streams_ms"} <= set(status)
    [rebind] = scans
    assert rebind["scan"] == "rebind" and rebind["operation_streams"] == 3
    assert rebind["streams_read"] == 0  # The memo: unchanged heads, no reread.
    assert {"session_stream_ms", "operation_streams_ms", "lease_probe_ms"} <= set(rebind)


def test_a_chat_arriving_mid_scan_makes_the_pass_stand_down_and_only_one_rebind_is_written(tmp_path, monkeypatch):
    # Source266 (auditor 142751 C): the chat no longer waits out the whole background scan.
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    rows = []
    emit = fabric._emit
    def record(**kwargs):
        rows.append(kwargs.get("event_type"))
        if kwargs.get("event_type") == "orchestrator.routing.policy.idle_pass":
            rows.append(("summary", kwargs["details"]))
        return emit(**kwargs)
    fabric._emit = record
    inside, release = threading.Event(), threading.Event()
    scan = runtime._operation_stream_blockers
    def gated(descriptor, timing):
        inside.set()
        assert release.wait(30)
        return scan(descriptor, timing)
    runtime._operation_stream_blockers = gated
    background = fabric.start_idle_routing_rebind()
    assert inside.wait(30)
    chat_result = []
    chat = threading.Thread(target=lambda: chat_result.append(
        fabric._rebind_routing_when_idle(fabric._chat_capsule("rocko"))))
    chat.start()
    chat.join(0.5)
    assert chat.is_alive() and not chat_result  # The stream being read finishes first.
    release.set()
    background.join(60)
    chat.join(60)
    assert chat_result == [True]  # The pass stood down at its next stream; the chat moved the agent itself.
    assert len(_rebound(runtime, session)) == 1
    [summary] = [details for kind, details in _summaries(rows)]
    assert summary["yielded"] == 1 and summary["failed"] == 0 and summary["moved"] == 0
    assert rows.count("orchestrator.routing.policy.status_scanned") == 1  # One history scan, not one per caller.
    assert "orchestrator.routing.policy.auto_rebind_failed" not in rows


def _summaries(rows):
    return [row for row in rows if isinstance(row, tuple) and row[0] == "summary"]


def test_a_moved_stream_is_read_again_so_the_memo_never_hides_a_change(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=1)
    _operation(runtime, session, "open-now", "model.execution.started", correlation="open-1")
    _operation(runtime, session, "open-later", "model.execution.started", correlation="open-2")
    events = runtime.store.read_stream(session_stream_id(session))
    timing = {"streams_read": 0, "events_read": 0, "operation_streams_ns": 0}
    first = runtime._session_routing_policy_blockers(session, events, timing=timing)
    assert {row["correlation_id"] for row in first} == {"open-1", "open-2"} and timing["streams_read"] == 3
    _operation(runtime, session, "open-now", "model.execution.completed", correlation="open-1")
    timing = {"streams_read": 0, "events_read": 0, "operation_streams_ns": 0}
    second = runtime._session_routing_policy_blockers(session, events, timing=timing)
    assert [row["correlation_id"] for row in second] == ["open-2"]  # Still open: kept from the memo.
    assert timing["streams_read"] == 1  # Only the stream that moved.


def test_a_rebind_observed_before_an_operation_head_is_refused_with_the_memo_warm(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=1)
    _operation(runtime, session, "late", "recursive.model.started", "recursive.model.completed")
    session_head = runtime.store.read_stream(session_stream_id(session))[-1].occurred_at_ns
    status = runtime.session_routing_policy_status(session)  # Fills the memo, including the late stream's head.
    assert status["rebind_allowed"]
    with pytest.raises(RoutingPolicyRebindConflict, match="predates an operation stream head"):
        runtime.rebind_session_routing_policy(
            session, expected_previous_policy_sha256=status["persisted_policy_sha256"],
            command_id="observed-too-early", observed_at_ns=session_head + 1)
    assert _rebound(runtime, session) == []


def test_the_saved_manual_setting_starts_no_background_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", "1")
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    assert fabric.start_idle_routing_rebind() is None
    with pytest.raises(HarnessSessionPolicyMismatch):
        runtime.validate_session_policy_compatibility(session)  # Still waits for the person's press.
    assert _rebound(runtime, session) == []


def _rows(fabric):
    rows = []
    emit = fabric._emit
    def record(**kwargs):
        rows.append((kwargs.get("event_type"), kwargs.get("details")))
        return emit(**kwargs)
    fabric._emit = record
    return rows


def _lease(broker, kind="vme"):
    """A real admitted lease, as a running media job (or any leased work) holds one."""
    import time
    from agent_rocko.resource_contracts import AdmissionClass
    from agent_rocko.global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
    from agent_rocko.resource_contracts import ResourceVector
    now = time.time_ns()
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION, request_id="job-" + uuid.uuid4().hex[:12],
        operation_id="media-job-1", workload_id="render", workload_kind=kind, owner_instance_id="media-runner",
        admission_class=AdmissionClass("batch"), requested=ResourceVector(1, 1, 0, 0, 0, {}),
        submitted_at_ns=now, lease_duration_ns=120 * 10**9, priority=1, preemptible=False)
    outcome = broker.admit(request, now_ns=now)
    assert outcome.admitted, outcome.reason
    return outcome.receipt


def test_the_pass_waits_while_a_job_runs_and_moves_the_agent_once_it_ends(tmp_path, monkeypatch):
    # Source216 (auditor 020437 F1): the pass yields to running work, and the broker's release wakes it.
    import time
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    rows = _rows(fabric)
    receipt = _lease(fabric.resource_broker)
    reads = []
    dated = fabric._last_messages_at_ns
    fabric._last_messages_at_ns = lambda capsules: reads.extend(item.capsule_id for item in capsules) or dated(capsules)
    thread = fabric.start_idle_routing_rebind()
    thread.join(1.0)
    assert thread.is_alive() and _rebound(runtime, session) == []  # Held while the job runs.
    assert "orchestrator.routing.policy.status_scanned" not in [kind for kind, _ in rows]  # Not even a scan.
    assert reads == []  # Source217: the history reads that date each agent wait too.
    released = time.monotonic()
    fabric.resource_broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                                   owner_instance_id="media-runner", operation_id="media-job-1",
                                   now_ns=time.time_ns(), reason="completed")
    thread.join(20)
    assert not thread.is_alive() and time.monotonic() - released < 20  # Woken by the release, not the 30 s recheck.
    assert len(_rebound(runtime, session)) == 1
    [summary] = [details for kind, details in rows if kind == "orchestrator.routing.policy.idle_pass"]
    assert summary["moved"] == 1 and summary["waited_ms"] >= 900 and "recency_read_ms" in summary


def test_a_chat_turn_in_progress_also_holds_the_pass(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    with fabric._active_chat_lock:
        fabric._active_chat_cancellations[("other-agent", "turn-1")] = threading.Event()
    assert fabric._work_running()
    with fabric._active_chat_lock:
        del fabric._active_chat_cancellations[("other-agent", "turn-1")]
    assert not fabric._work_running()


def test_agents_unused_in_the_window_are_left_to_their_next_chat(tmp_path, monkeypatch):
    # Source216: "used" is the newest message, not the session head, which a routing rebind also moves.
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    monkeypatch.setenv("AR_HARNESS_ROUTING_UPDATE_RECENT_DAYS", "7")
    fabric, runtime, session = _stale_master(tmp_path)
    rows = _rows(fabric)
    last = fabric._last_message_at_ns(fabric._chat_capsule("rocko"))
    assert last > 0
    import time
    real = time.time_ns
    monkeypatch.setattr(time, "time_ns", lambda: real() + 8 * 86_400 * 10**9)  # Eight days later.
    thread = fabric.start_idle_routing_rebind()
    thread.join(60)
    assert _rebound(runtime, session) == []
    with pytest.raises(HarnessSessionPolicyMismatch):
        runtime.validate_session_policy_compatibility(session)  # Its next chat moves it, as before 214.
    [summary] = [details for kind, details in rows if kind == "orchestrator.routing.policy.idle_pass"]
    assert summary["examined"] == 0 and summary["left_for_next_chat"] >= 1 and summary["recent_days"] == 7


def test_a_recent_routing_write_does_not_make_an_old_agent_recent(tmp_path, monkeypatch):
    # Source216: the 01:45 pass wrote rebinds into 246 old agents' sessions; their next update must still skip them.
    import time
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    scenario = _Scenario(tmp_path, mode="approved")
    fabric, runtime = scenario.fabric, scenario.fabric.harness.runtime
    session = _sessions(scenario)["rocko"]
    runtime._ensure_session(session)
    month_ago = time.time_ns() - 30 * 86_400 * 10**9
    runtime.store.append_command(
        command_id="old-chat", command={"event_type": "chat.user.message"}, stream_id=session_stream_id(session),
        stream_kind="session", session=session, operation_id=None, correlation_id="old-chat",
        events=(HarnessEventSpec("chat.user.message", {"content": "hello"}, occurred_at_ns=month_ago),))
    _append(runtime, session, "routing.policy.bound", _stale_policy(runtime))  # Written now.
    assert fabric._last_message_at_ns(fabric._chat_capsule("rocko")) == month_ago
    thread = fabric.start_idle_routing_rebind()
    thread.join(60)
    assert _rebound(runtime, session) == []


def test_a_window_of_zero_moves_nothing_in_the_background(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    monkeypatch.setenv("AR_HARNESS_ROUTING_UPDATE_RECENT_DAYS", "0")
    fabric, runtime, session = _stale_master(tmp_path)
    rows = _rows(fabric)
    def unread(capsules):
        raise AssertionError("a window of 0 reads no agent's history")
    fabric._last_messages_at_ns = unread
    thread = fabric.start_idle_routing_rebind()
    thread.join(60)
    assert _rebound(runtime, session) == []
    [summary] = [details for kind, details in rows if kind == "orchestrator.routing.policy.idle_pass"]
    assert summary["examined"] == 0 and summary["left_for_next_chat"] >= 1


def test_one_read_dates_every_agent_as_the_verified_newest_reads_do(tmp_path, monkeypatch):
    # Source220 (auditor 024839 F2): one connection for all agents, the same answer as two verified reads each.
    import time
    fabric, runtime, session = _stale_master(tmp_path)
    stream = session_stream_id(session)
    later, month_ago = time.time_ns() + 60 * 10**9, time.time_ns() - 30 * 86_400 * 10**9
    for kind, at in (("chat.notification.message", later), ("chat.user.message", month_ago)):  # Newest by sequence.
        runtime.store.append_command(
            command_id="dated-" + kind, command={"event_type": kind}, stream_id=stream, stream_kind="session",
            session=session, operation_id=None, correlation_id="dated-" + kind,
            events=(HarnessEventSpec(kind, {"content": "hello"}, occurred_at_ns=at),))
    store = fabric.event_store
    kinds = ("chat.user.message", "chat.notification.message")
    def verified(stream_id):
        return max((event.occurred_at_ns for kind in kinds
                    for event in store.read_stream_events_by_type(stream_id, kind, newest=True, limit=1)), default=0)
    from agent_rocko.orchestrator_fabric import _CHAT_CAPSULE_KINDS
    chats = [item for item in fabric.agent_graph.snapshot().capsules if item.capsule_kind in _CHAT_CAPSULE_KINDS]
    connections = []
    real = store._connect
    monkeypatch.setattr(store, "_connect", lambda: connections.append(1) or real())
    dated = fabric._last_messages_at_ns(chats)
    assert len(connections) == 1
    monkeypatch.setattr(store, "_connect", real)
    assert dated == {item.capsule_id: verified(session_stream_id(item.session)) for item in chats}
    assert dated["rocko"] == later == fabric._last_message_at_ns(fabric._chat_capsule("rocko"))
    assert store.newest_event_times([stream, "stream-with-no-events"], kinds) == {stream: later}
    assert store.newest_event_times([stream], ("chat.user.message",)) == {stream: month_ago}
    with pytest.raises(ValueError):
        store.newest_event_times([stream], ())


def test_the_pass_dates_every_agent_in_one_read(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    store, reads, singles = fabric.event_store, [], []
    newest, single = store.newest_event_times, fabric._last_message_at_ns
    monkeypatch.setattr(store, "newest_event_times", lambda *args: reads.append(args) or newest(*args))
    fabric._last_message_at_ns = lambda capsule: singles.append(capsule) or single(capsule)
    result = fabric._idle_routing_rebind_pass()
    assert len(reads) == 1 and singles == [] and result["moved"] == 1
    assert session_stream_id(session) in reads[0][0]


def test_the_scan_times_the_policy_read_the_listings_and_the_compatibility_check(tmp_path, monkeypatch):
    # Source220 (auditor 032712 F3): the gap the 216/217 timers didn't cover is measured, on both scans.
    import time
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    scans = _scans(runtime)
    rows = _rows(fabric)
    def slow(function):
        return lambda *args, **kwargs: time.sleep(0.25) or function(*args, **kwargs)
    windows = runtime.context_checkpoint_store.history_windows
    windows.read_policy_events = slow(windows.read_policy_events)
    runtime._session_operation_streams = slow(runtime._session_operation_streams)
    runtime.validate_session_policy_compatibility = slow(runtime.validate_session_policy_compatibility)
    assert fabric._rebind_routing_when_idle(fabric._chat_capsule("rocko")) is True
    [status] = [details for kind, details in rows if kind == "orchestrator.routing.policy.status_scanned"]
    assert status["policy_events_ms"] >= 250 and status["stream_listing_ms"] >= 250 and status["compat_check_ms"] >= 250
    [rebind] = scans
    assert rebind["stream_listing_ms"] >= 500  # Both listings: before and after the lease probes.
