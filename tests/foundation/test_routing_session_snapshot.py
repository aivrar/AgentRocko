"""Source266: a routing status or rebind reads a session's blocker events, policies and head, not its whole history;
operation streams are proved idle without writing lock files; a waiting caller makes the background pass stand down."""
import inspect
import re
import sqlite3
import threading

import pytest

from agent_rocko import model_harness_runtime as runtime_module
from agent_rocko.context_checkpoint import ContextCheckpointIntegrityError
from agent_rocko.harness_event_store import operation_stream_id, session_stream_id
from agent_rocko.model_harness_runtime import (
    ROUTING_BLOCKER_EVENT_TYPES, RoutingPolicyRebindBlocked, RoutingPolicyRebindConflict, RoutingScanYielded)
from .test_routing_rebind_off_chat_path import _operation, _rebound, _stale_master
from .test_workflow_policy_preflight import _append


def _no_whole_session_read(runtime, session):
    full, stream = runtime.store.read_stream, session_stream_id(session)
    def guarded(stream_id, *args, **kwargs):
        assert stream_id != stream, "the whole session was read"
        return full(stream_id, *args, **kwargs)
    runtime.store.read_stream = guarded
    return full


def test_the_type_set_is_exactly_what_the_fold_reads():
    source = inspect.getsource(runtime_module._routing_policy_rebind_blockers)
    named = set(re.findall(r'"((?:model|recursive|operation)[.][a-z_.]+)"', source))
    assert named == ROUTING_BLOCKER_EVENT_TYPES and len(named) == 26


def test_status_reads_only_typed_events_and_finds_what_the_whole_history_shows(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=2)
    for kind in ("model.execution.started", "model.inference.started", "model.inference.completed"):
        _append(runtime, session, kind, {})
    _append(runtime, session, "chat.user.message", {"content": "later"})
    full = _no_whole_session_read(runtime, session)
    status = runtime.session_routing_policy_status(session)
    runtime.store.read_stream = full
    whole = runtime_module._routing_policy_rebind_blockers(full(session_stream_id(session)))
    session_rows = [row for row in status["blockers"] if row["stream_id"] == session_stream_id(session)]
    # Each append is its own correlation, so the inference start stays open beside the chat start.
    assert session_rows == list(whole) and [row["attempt_kind"] for row in whole] == ["chat", "inference"]
    assert status["status"] == "blocked" and not status["rebind_allowed"]


def test_the_rebind_reads_no_whole_session_and_its_replay_and_conflict_hold(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path)
    status = runtime.session_routing_policy_status(session)
    full = _no_whole_session_read(runtime, session)
    old, seen = status["persisted_policy_sha256"], int(status["observed_at_ns"])
    first = runtime.rebind_session_routing_policy(session, expected_previous_policy_sha256=old,
                                                  command_id="move-1", observed_at_ns=seen)
    assert first["status"] == "rebound" and not first["replayed"]
    again = runtime.rebind_session_routing_policy(session, expected_previous_policy_sha256=old,
                                                  command_id="move-1", observed_at_ns=seen)
    assert again["replayed"] and again["event_id"] == first["event_id"]
    with pytest.raises(RoutingPolicyRebindConflict, match="reused with different input"):
        runtime.rebind_session_routing_policy(session, expected_previous_policy_sha256=old,
                                              command_id="move-1", observed_at_ns=seen + 1)
    runtime.store.read_stream = full
    assert len(_rebound(runtime, session)) == 1


def test_a_rebind_observed_before_the_session_head_is_refused(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    status = runtime.session_routing_policy_status(session)
    head = runtime.store.read_stream(session_stream_id(session))[-1].occurred_at_ns
    with pytest.raises(RoutingPolicyRebindConflict, match="predates the durable stream head"):
        runtime.rebind_session_routing_policy(session, expected_previous_policy_sha256=status["persisted_policy_sha256"],
                                              command_id="too-early", observed_at_ns=head - 1)
    assert _rebound(runtime, session) == []


def test_an_append_after_the_captured_head_is_left_out_and_an_edit_fails_the_read(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path)
    windows, store, stream = runtime.context_checkpoint_store.history_windows, runtime.store, session_stream_id(session)
    typed, newest = store.read_stream_events_of_types, store.read_stream_events_by_type
    def append_first(*args, **kwargs):  # After the head is captured, before the typed rows are read.
        store.read_stream_events_by_type = newest
        _append(runtime, session, "model.execution.started", {})
        return newest(*args, **kwargs)
    store.read_stream_events_by_type = append_first
    events, head = windows.read_policy_snapshot(stream, every=ROUTING_BLOCKER_EVENT_TYPES, head=True)
    assert head.sequence == events[-1].sequence < store.read_stream_page(stream, limit=1).stream_sequence
    assert not any(event.event_type == "model.execution.started" for event in events)
    def edit_first(*args, **kwargs):
        store.read_stream_events_of_types = typed
        with sqlite3.connect(store.database_path) as connection:
            connection.execute("UPDATE harness_events SET occurred_at_ns=occurred_at_ns "
                               "WHERE rowid=(SELECT MIN(rowid) FROM harness_events)")
        return typed(*args, **kwargs)
    store.read_stream_events_of_types = edit_first
    with pytest.raises(ContextCheckpointIntegrityError, match="history changed while its policy snapshot was read"):
        windows.read_policy_snapshot(stream, every=ROUTING_BLOCKER_EVENT_TYPES)


def test_typed_pages_cover_every_row_past_one_page(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    store, stream = runtime.store, session_stream_id(session)
    for index in range(1005):
        _append(runtime, session, "model.inference.started" if index % 2 else "model.inference.completed", {})
    windows = runtime.context_checkpoint_store.history_windows
    events, _ = windows.read_policy_snapshot(stream, every=ROUTING_BLOCKER_EVENT_TYPES)
    assert sum(event.event_type.startswith("model.inference.") for event in events) == 1005
    with pytest.raises(ValueError):
        store.read_stream_events_of_types(stream, (), after_sequence=0, before_sequence=1)


def test_a_probe_writes_no_lock_file_and_still_sees_a_live_executor(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    store = runtime.store
    root = store._execution_lock_root()
    ids = [operation_stream_id(session, f"probe-{index}") for index in range(3)]
    before = sorted(path.name for path in root.iterdir())
    assert store.probe_execution_leases(ids) is None
    assert sorted(path.name for path in root.iterdir()) == before  # Absent files stay absent.
    lease = store.acquire_execution_lease(ids[1])
    path = lease.path
    try:
        content, changed = path.read_bytes(), path.stat().st_mtime_ns
        assert store.probe_execution_leases(ids) == ids[1]
    finally:
        lease.close()
    assert store.probe_execution_leases(ids) is None
    assert path.read_bytes() == content and path.stat().st_mtime_ns == changed  # Probed, not rewritten.


def test_a_live_operation_executor_still_blocks_the_rebind(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=2)
    status = runtime.session_routing_policy_status(session)
    busy = operation_stream_id(session, "history-1")
    lease = runtime.store.acquire_execution_lease(busy)
    try:
        with pytest.raises(RoutingPolicyRebindBlocked, match="active executor: " + re.escape(busy)):
            runtime.rebind_session_routing_policy(session, expected_previous_policy_sha256=status["persisted_policy_sha256"],
                                                  command_id="blocked", observed_at_ns=int(status["observed_at_ns"]))
    finally:
        lease.close()
    assert _rebound(runtime, session) == []


def test_the_rebind_stands_down_for_a_waiting_caller(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path)
    with pytest.raises(RoutingScanYielded):  # The status scan stands down between operation streams.
        runtime.session_routing_policy_status(session, should_yield=lambda: True)
    status = runtime.session_routing_policy_status(session)
    probes = []
    probe = runtime.store.probe_execution_leases
    runtime.store.probe_execution_leases = lambda stream_ids: probes.append(stream_ids) or probe(stream_ids)
    with pytest.raises(RoutingScanYielded):
        runtime.rebind_session_routing_policy(session, expected_previous_policy_sha256=status["persisted_policy_sha256"],
                                              command_id="yield", observed_at_ns=int(status["observed_at_ns"]),
                                              should_yield=lambda: True)
    assert _rebound(runtime, session) == [] and probes == []  # It stood down before the first probe.
    runtime.store.acquire_execution_lease(session_stream_id(session)).close()  # The session lease was released.


def test_a_waiting_caller_makes_the_background_check_stand_down(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    capsule = fabric._chat_capsule("rocko")
    with fabric._routing_rebind_locks_guard:
        fabric._routing_waiting[capsule.capsule_id] = 1
    assert fabric._work_running()
    with pytest.raises(RoutingScanYielded):
        fabric._rebind_routing_when_idle(capsule, background=True)
    assert _rebound(runtime, session) == []
    with fabric._routing_rebind_locks_guard:
        fabric._routing_waiting.clear()
    assert not fabric._work_running()
    assert fabric._rebind_routing_when_idle(capsule, background=True) is True


def test_a_current_agent_is_checked_without_the_lock(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path)
    capsule = fabric._chat_capsule("rocko")
    assert fabric._rebind_routing_when_idle(capsule) is True
    def no_lock(capsule_id):
        raise AssertionError("a current agent with no check running took the lock")
    fabric._foreground_routing = no_lock
    assert fabric._rebind_routing_when_idle(capsule) is False


def test_a_current_agent_still_waits_while_its_check_finishes(tmp_path):
    # gk3: the pass's archive refresh after its rebind runs under the agent's lock; a chat must not race it.
    fabric, runtime, session = _stale_master(tmp_path)
    capsule = fabric._chat_capsule("rocko")
    assert fabric._rebind_routing_when_idle(capsule) is True
    result = []
    with fabric._routing_agent_lock(capsule.capsule_id):
        caller = threading.Thread(target=lambda: result.append(fabric._rebind_routing_when_idle(capsule)))
        caller.start()
        caller.join(0.5)
        assert caller.is_alive() and result == [] and fabric._routing_waited_on(capsule.capsule_id)
    caller.join(10)
    assert result == [False] and not fabric._routing_waited_on(capsule.capsule_id)


def test_optional_recall_adds_nothing_when_the_index_is_busy_or_unavailable(tmp_path):
    from agent_rocko.conversation_auto_recall import recall_conversation
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    capsule = fabric._chat_capsule("rocko")
    for index in range(9):
        _append(runtime, session, "chat.user.message", {"content": f"older note {index} about lanterns"})
    rows = []
    emit = fabric._emit
    fabric._emit = lambda **kwargs: rows.append(kwargs.get("event_type")) or emit(**kwargs)
    archive = fabric.historical_archive
    archive.busy_timeout_ms = 50
    holder = sqlite3.connect(archive.database_path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        recall_conversation(fabric, capsule, "lanterns again", None, lambda: None)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert "orchestrator.recall.archive_busy" in rows
    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")
    archive.refresh = broken
    assert recall_conversation(fabric, capsule, "lanterns again", None, lambda: None) is None
    assert "orchestrator.recall.archive_unavailable" in rows


def test_the_pass_wakes_when_the_last_waiting_caller_leaves(tmp_path):
    import time
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    assert fabric.resource_broker is not None  # Without the wake it would wait on the broker for 30 s.
    entered, leave = threading.Event(), threading.Event()
    def caller():
        with fabric._foreground_routing("rocko"):
            entered.set()
            leave.wait(10)
    thread = threading.Thread(target=caller)
    thread.start()
    assert entered.wait(10)
    threading.Timer(0.5, leave.set).start()
    started = time.monotonic()
    waited = fabric._wait_while_work_runs()
    thread.join(10)
    assert waited >= 400 and time.monotonic() - started < 10


def test_a_yield_inside_the_rebind_reaches_the_pass_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path)
    capsule = fabric._chat_capsule("rocko")
    probe = runtime.store.probe_execution_leases
    def chat_arrives(stream_ids):
        with fabric._routing_rebind_locks_guard:
            fabric._routing_waiting[capsule.capsule_id] = 1
        return probe(stream_ids)
    runtime.store.probe_execution_leases = chat_arrives
    with pytest.raises(RoutingScanYielded):
        fabric._rebind_routing_when_idle(capsule, background=True)
    assert _rebound(runtime, session) == []


def test_the_waiting_mark_is_cleared_on_every_exit(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    with pytest.raises(RuntimeError):
        with fabric._foreground_routing("rocko"):
            assert fabric._routing_waited_on("rocko") and fabric._work_running()
            raise RuntimeError("the caller failed")
    assert not fabric._routing_waited_on("rocko") and not fabric._work_running()
    assert not fabric._routing_agent_lock("rocko").locked()


def test_a_checkpoint_holds_the_lock_only_for_its_commit(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    capsule_id = fabric._chat_capsule("rocko").capsule_id
    lock, seen = fabric._routing_agent_lock(capsule_id), []
    windows = fabric.context_checkpoints.history_windows
    read, commit = windows.read_new_chat_input, fabric.context_checkpoints.commit  # Source272: New chat's read.
    def reading(stream_id, *args, **kwargs):
        seen.append(("read", lock.locked(), fabric._routing_waited_on(capsule_id)))
        return read(stream_id, *args, **kwargs)
    def committing(*args, **kwargs):
        seen.append(("commit", lock.locked(), fabric._routing_waited_on(capsule_id)))
        return commit(*args, **kwargs)
    windows.read_new_chat_input = reading
    fabric.context_checkpoints.commit = committing
    import time
    result = fabric.create_context_checkpoint(
        capsule_id="rocko", checkpoint_id="c-1", trigger="manual", summary="New chat.", max_projected_bytes=128 * 1024,
        observed_at_ns=time.time_ns(), command_id="checkpoint-1", retain_recent=False)
    assert result["replayed"] is False
    assert seen == [("read", False, False), ("commit", True, True)]
    assert not fabric._routing_waited_on(capsule_id) and not lock.locked()


def test_a_head_set_back_over_later_rows_fails_the_typed_read(tmp_path):
    from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
    fabric, runtime, session = _stale_master(tmp_path, finished=0)
    store, stream = runtime.store, session_stream_id(session)
    events = store.read_stream(stream)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("UPDATE harness_streams SET sequence=?, head_hash=? WHERE stream_id=?",
                           (events[-2].sequence, events[-2].event_hash, stream))
    # 5b8bc77: the snapshot's first page read already refuses a head that no longer names the last event.
    with pytest.raises(HarnessEventStoreIntegrityError, match="stream descriptor does not match its last event"):
        runtime.context_checkpoint_store.history_windows.read_policy_snapshot(
            stream, every=ROUTING_BLOCKER_EVENT_TYPES)
    # And the typed read itself still refuses the rows past the set-back head (Source266).
    with pytest.raises(HarnessEventStoreIntegrityError, match="past the stream head"):
        store.read_stream_events_of_types(stream, ROUTING_BLOCKER_EVENT_TYPES, after_sequence=0,
                                          before_sequence=events[-2].sequence + 1)
