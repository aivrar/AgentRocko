"""Tests for singleflight coalescing, immutable-revision caching, index-only typed scans,
and pre-schema object-vs-string error guidance."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from agent_rocko.context_history_window import HistoryCheckUnfinished
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStoreIntegrityError,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition, MediatedToolExecutionError
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_harness_runtime import RoutingScanYielded
from .test_mediated_tool_execution import _executor
from .test_routing_rebind_off_chat_path import _operation, _stale_master
from .test_task_input_rejection import setup as _tool_setup
from .test_workflow_policy_preflight import _append, _stale_policy


def test_concurrent_status_checks_coalesce_and_cache_at_same_revision(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=3)
    stream = session_stream_id(session)
    _append(runtime, session, "model.execution.started", {})
    _operation(runtime, session, "open-op", "model.execution.started", correlation="op-1")

    entered = threading.Event()
    release = threading.Event()
    typed_calls = 0
    typed_lock = threading.Lock()
    original_typed = runtime.store.read_stream_events_of_types

    def gated_typed(*args, **kwargs):
        nonlocal typed_calls
        with typed_lock:
            typed_calls += 1
        entered.set()
        assert release.wait(30)
        return original_typed(*args, **kwargs)

    runtime.store.read_stream_events_of_types = gated_typed

    results = []
    timings = []
    errors = []

    def worker():
        t = {}
        try:
            res = runtime.session_routing_policy_status(session, timing=t)
            results.append(res)
            timings.append(t)
        except BaseException as exc:
            errors.append(exc)

    leader = threading.Thread(target=worker)
    leader.start()
    assert entered.wait(30)

    followers = [threading.Thread(target=worker) for _ in range(5)]
    for thread in followers:
        thread.start()
    time.sleep(0.2)
    assert all(thread.is_alive() for thread in followers)

    release.set()
    leader.join(30)
    for thread in followers:
        thread.join(30)

    assert not errors
    assert len(results) == 6
    assert typed_calls == 1  # All 6 concurrent callers shared one typed scan.
    assert sorted(t["streams_read"] for t in timings) == [0, 0, 0, 0, 0, 4]
    assert all(r["status"] == "blocked" and len(r["blockers"]) == 2 for r in results)

    # Mutating a returned dict must not corrupt the cached template.
    results[0]["blockers"].clear()
    results[0]["status"] = "mutated"

    # Repeat reads at the same revision hit the cache with zero event-store scans.
    read_stream_calls = 0
    original_read_stream = runtime.store.read_stream

    def counting_read_stream(*args, **kwargs):
        nonlocal read_stream_calls
        read_stream_calls += 1
        return original_read_stream(*args, **kwargs)

    runtime.store.read_stream = counting_read_stream
    repeat_timing = {}
    started = time.monotonic()
    repeat = runtime.session_routing_policy_status(session, timing=repeat_timing)
    elapsed_ms = (time.monotonic() - started) * 1000

    assert repeat["status"] == "blocked" and len(repeat["blockers"]) == 2
    assert typed_calls == 1
    assert read_stream_calls == 0
    assert repeat_timing["streams_read"] == 0
    assert repeat_timing["operation_streams"] == 4
    assert elapsed_ms < 250  # Sub-millisecond in steady state; generous CI margin.
    assert stream == session_stream_id(session)


def test_committing_session_event_immediately_invalidates_cached_status(tmp_path):
    _fabric, runtime, session = _stale_master(tmp_path, finished=1)
    stream = session_stream_id(session)

    initial = runtime.session_routing_policy_status(session)
    assert initial["status"] == "rebind_ready" and initial["rebind_allowed"] is True
    assert initial["blockers"] == []

    # Commit an unfinished attempt to the session stream -> immediate cache invalidation.
    runtime.store.append_command(
        command_id="start-chat-1",
        command={"kind": "start"},
        stream_id=stream,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="chat-turn-1",
        events=(HarnessEventSpec("model.execution.started", {}),),
    )
    blocked = runtime.session_routing_policy_status(session)
    assert blocked["status"] == "blocked" and blocked["rebind_allowed"] is False
    assert [b["correlation_id"] for b in blocked["blockers"]] == ["chat-turn-1"]

    # Complete that attempt -> immediate cache invalidation back to rebind_ready.
    runtime.store.append_command(
        command_id="complete-chat-1",
        command={"kind": "complete"},
        stream_id=stream,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="chat-turn-1",
        events=(HarnessEventSpec("model.execution.completed", {}),),
    )
    ready = runtime.session_routing_policy_status(session)
    assert ready["status"] == "rebind_ready" and ready["rebind_allowed"] is True
    assert ready["blockers"] == []

    # Rebind session -> immediate cache invalidation to current.
    rebound = runtime.rebind_session_routing_policy(
        session,
        expected_previous_policy_sha256=ready["persisted_policy_sha256"],
        command_id="rebind-cache-test-1",
        observed_at_ns=int(ready["observed_at_ns"]),
    )
    assert rebound["status"] == "rebound"
    current = runtime.session_routing_policy_status(session)
    assert current["status"] == "current" and current["exact_policy_match"] is True
    assert current["rebind_required"] is False


def test_committing_operation_event_invalidates_status_and_reuses_session_blocker_memo(tmp_path):
    _fabric, runtime, session = _stale_master(tmp_path, finished=2)
    _operation(runtime, session, "op-active", "model.execution.started", correlation="op-corr-1")

    typed_calls = 0
    original_typed = runtime.store.read_stream_events_of_types

    def counting_typed(*args, **kwargs):
        nonlocal typed_calls
        typed_calls += 1
        return original_typed(*args, **kwargs)

    runtime.store.read_stream_events_of_types = counting_typed

    first_timing = {}
    first = runtime.session_routing_policy_status(session, timing=first_timing)
    assert first["status"] == "blocked" and first["rebind_allowed"] is False
    assert [b["correlation_id"] for b in first["blockers"]] == ["op-corr-1"]
    assert typed_calls == 1
    assert first_timing["streams_read"] == 3

    # Advance only the operation stream (session stream head is unchanged).
    _operation(runtime, session, "op-active", "model.execution.completed", correlation="op-corr-1")

    second_timing = {}
    second = runtime.session_routing_policy_status(session, timing=second_timing)
    assert second["status"] == "rebind_ready" and second["rebind_allowed"] is True
    assert second["blockers"] == []
    assert typed_calls == 1  # Session stream head unchanged: reused per-head session blocker memo!
    assert second_timing["streams_read"] == 1  # Only the 1 moved operation stream was read.


def test_sql_edit_bumping_history_revision_invalidates_cache(tmp_path):
    _fabric, runtime, session = _stale_master(tmp_path, finished=0)
    status = runtime.session_routing_policy_status(session)
    runtime.rebind_session_routing_policy(
        session,
        expected_previous_policy_sha256=status["persisted_policy_sha256"],
        command_id="rebind-rev-test",
        observed_at_ns=int(status["observed_at_ns"]),
    )
    assert runtime.session_routing_policy_status(session)["status"] == "current"

    verify_calls = 0
    windows = runtime.context_checkpoint_store.history_windows
    original_verify = windows.verify

    def counting_verify(*args, **kwargs):
        nonlocal verify_calls
        verify_calls += 1
        return original_verify(*args, **kwargs)

    windows.verify = counting_verify
    # Cached hit at same revision: verify is not called.
    assert runtime.session_routing_policy_status(session)["status"] == "current"
    assert verify_calls == 0

    # SQL edit triggers harness_history_revision bump -> cache invalidated.
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute(
            "UPDATE harness_events SET occurred_at_ns=occurred_at_ns "
            "WHERE rowid=(SELECT MIN(rowid) FROM harness_events)"
        )
    assert runtime.session_routing_policy_status(session)["status"] == "current"
    assert verify_calls >= 1


def test_no_deadline_follower_takes_over_when_deadline_leader_yields(tmp_path):
    _fabric, runtime, session = _stale_master(tmp_path, finished=2)

    entered = threading.Event()
    release = threading.Event()
    yield_now = threading.Event()
    original_typed = runtime.store.read_stream_events_of_types

    def gated_typed(*args, **kwargs):
        entered.set()
        assert release.wait(30)
        return original_typed(*args, **kwargs)

    runtime.store.read_stream_events_of_types = gated_typed

    leader_outcome = []
    follower_outcome = []

    def run_leader():
        try:
            leader_outcome.append(
                ("ok", runtime.session_routing_policy_status(session, should_yield=yield_now.is_set))
            )
        except RoutingScanYielded as exc:
            leader_outcome.append(("yielded", exc))

    def run_follower():
        follower_outcome.append(runtime.session_routing_policy_status(session, should_yield=None))

    leader = threading.Thread(target=run_leader)
    leader.start()
    assert entered.wait(10)

    follower = threading.Thread(target=run_follower)
    follower.start()
    time.sleep(0.15)
    assert follower.is_alive()

    # Let the leader finish read_stream_events_of_types and immediately yield in _session_routing_policy_blockers.
    yield_now.set()
    release.set()

    leader.join(30)
    follower.join(30)

    assert len(leader_outcome) == 1 and leader_outcome[0][0] == "yielded"
    assert len(follower_outcome) == 1 and follower_outcome[0]["status"] == "rebind_ready"


def test_read_stream_events_of_types_index_only_multipage_ordering(tmp_path):
    _fabric, runtime, session = _stale_master(tmp_path, finished=0)
    store = runtime.store
    stream = session_stream_id(session)
    wanted = ("model.execution.started", "model.execution.completed", "model.inference.started")
    pattern = (
        "model.execution.started",
        "fixture.noise",
        "model.execution.completed",
        "model.inference.started",
    )
    for batch in range(60):  # 60 * 24 = 1440 events -> 1080 matching events across 2 pages.
        store.append_command(
            command_id=f"mix-{batch}",
            command={"batch": batch},
            stream_id=stream,
            stream_kind="session",
            session=session,
            operation_id=None,
            correlation_id=f"mix-{batch}",
            events=tuple(
                HarnessEventSpec(pattern[i % len(pattern)], {"batch": batch, "i": i})
                for i in range(24)
            ),
        )

    head = store.read_stream_page(stream, limit=1).stream_sequence
    paged = []
    cursor = 0
    while True:
        page = store.read_stream_events_of_types(
            stream, wanted, after_sequence=cursor, before_sequence=head + 1, limit=500,
        )
        paged.extend(page)
        if len(page) < 500:
            break
        cursor = page[-1].sequence

    full = [event for event in store.read_stream(stream) if event.event_type in wanted]
    assert [e.sequence for e in paged] == [e.sequence for e in full]
    assert len(paged) == 1080


def test_pre_schema_object_argument_string_rejection_guides_tool_schema(tmp_path):
    env, _base_registry, _authority, _calls = _tool_setup(tmp_path)
    registry = MediatedToolRegistry()
    registry.register(
        MediatedToolDefinition(
            tool_id="application.sample.read",
            version="1.0.1",
            description="Sample structured application tool.",
            category="application",
            effect="read_only",
            required_authorities=("tool.invoke",),
            required_skill_ids=(),
            approval_required=False,
            max_result_bytes=4096,
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["payload"],
                "properties": {
                    "payload": {
                        "type": "object",
                        "additionalProperties": True,
                        "maxProperties": 64,
                        "properties": {},
                        "required": [],
                    }
                },
            },
        ),
        lambda _ctx, _args: {"ok": True},
    )
    registry.seal()
    executor = _executor(env, registry)
    invocation = env.invocation(
        "pre-schema-str-payload",
        tool_id="application.sample.read",
        tool_version="1.0.1",
        arguments={"payload": '{"action":"status"}'},
    )
    with pytest.raises(MediatedToolExecutionError) as caught:
        executor.execute(invocation, env.binding)

    assert caught.value.code == "invalid_arguments"
    failure = caught.value.failure_detail
    detail = json.loads(failure)
    assert detail["argument_type"] == {
        "argument": "payload",
        "expected": "object",
        "received": "string",
    }
    assert "must be object, not string" in failure
    assert "tool.schema" in failure
    assert "application.sample.read" in failure
    assert "Nothing was approved or executed" in failure


def test_cold_status_read_never_caches_old_policy_under_newer_prefix_head(tmp_path):
    """Codex Issue 1: a cold read at seq N must not cache its old policy under seq N+1
    even if another caller appends a policy change and advances windows.prefixes before caching."""
    _fabric, runtime, session = _stale_master(tmp_path, finished=0)
    stream = session_stream_id(session)
    # Move the session to current first, then clear in-memory caches to simulate a cold status read.
    ready = runtime.session_routing_policy_status(session)
    runtime.rebind_session_routing_policy(
        session,
        expected_previous_policy_sha256=ready["persisted_policy_sha256"],
        command_id="rebind-issue1-setup",
        observed_at_ns=int(ready["observed_at_ns"]),
    )
    windows = runtime.context_checkpoint_store.history_windows
    with runtime._routing_status_lock:
        runtime._routing_status_cache.clear()
    with windows.lock:
        windows.prefixes.clear()

    original_read_policy_events = windows.read_policy_events
    injected = False

    def race_read_policy_events(stream_id, *args, **kwargs):
        nonlocal injected
        events = original_read_policy_events(stream_id, *args, **kwargs)
        if not injected and stream_id == stream:
            injected = True
            # Concurrent writer appends a stale routing.policy.bound and verifies the new prefix head.
            _append(runtime, session, "routing.policy.bound", _stale_policy(runtime))
            original_read_policy_events(stream_id)
        return events

    windows.read_policy_events = race_read_policy_events
    first = runtime.session_routing_policy_status(session)
    assert first["status"] == "current"  # Valid snapshot of seq N.
    assert injected

    # Restore normal reader; the next call MUST observe the new stale policy at seq N+1, never cached "current".
    windows.read_policy_events = original_read_policy_events
    second = runtime.session_routing_policy_status(session)
    assert second["status"] == "rebind_ready"
    assert second["rebind_required"] is True
    assert second["exact_policy_match"] is False


def test_operation_blocker_memo_invalidated_on_history_revision_change_and_no_revision(
    tmp_path, monkeypatch
):
    """Codex Issue 2a: _routing_blocker_memo must never reuse entries across a history_revision
    change (without process restart) or when revision tracking is unavailable."""
    _fabric, runtime, session = _stale_master(tmp_path, finished=3)

    cold_timing = {}
    first = runtime.session_routing_policy_status(session, timing=cold_timing)
    assert first["status"] == "rebind_ready" and cold_timing["streams_read"] == 3

    # Bump history_revision via SQL UPDATE while keeping the live process and its in-memory memo intact.
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute(
            "UPDATE harness_events SET occurred_at_ns=occurred_at_ns "
            "WHERE rowid=(SELECT MIN(rowid) FROM harness_events)"
        )

    after_edit_timing = {}
    second = runtime.session_routing_policy_status(session, timing=after_edit_timing)
    assert second["status"] == "rebind_ready"
    assert after_edit_timing["records_used"] == 0
    assert after_edit_timing["streams_read"] == 3  # Every operation stream re-read and re-verified!

    # Also verify rebind path does not reuse memo across another revision bump.
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute(
            "UPDATE harness_events SET occurred_at_ns=occurred_at_ns "
            "WHERE rowid=(SELECT MIN(rowid) FROM harness_events)"
        )
    read_op_streams = []
    original_read_stream = runtime.store.read_stream

    def spy_read_stream(stream_id, *args, **kwargs):
        if stream_id != session_stream_id(session):
            read_op_streams.append(stream_id)
        return original_read_stream(stream_id, *args, **kwargs)

    monkeypatch.setattr(runtime.store, "read_stream", spy_read_stream)
    rebound = runtime.rebind_session_routing_policy(
        session,
        expected_previous_policy_sha256=second["persisted_policy_sha256"],
        command_id="rebind-issue2a",
        observed_at_ns=int(second["observed_at_ns"]),
    )
    assert rebound["status"] == "rebound"
    assert len(read_op_streams) == 3

    # When revision tracking is unavailable (returns None), memo reuse is disabled completely.
    _append(runtime, session, "routing.policy.bound", _stale_policy(runtime))
    monkeypatch.setattr(runtime.store, "context_history_revision", lambda: None)
    for _ in range(2):
        no_rev_timing = {}
        status = runtime.session_routing_policy_status(session, timing=no_rev_timing)
        assert status["status"] == "rebind_ready"
        assert no_rev_timing["streams_read"] == 3


def test_session_routing_fingerprint_rejects_operation_stream_tail_mismatch(tmp_path):
    """Codex Issue 2b: session_routing_fingerprint must verify operation stream tails against
    their descriptors so tampered/rewound operation descriptors cannot match a cached status."""
    _fabric, runtime, session = _stale_master(tmp_path, finished=2)
    op_stream = operation_stream_id(session, "history-0")

    # Warm status cache at the clean state.
    status = runtime.session_routing_policy_status(session)
    assert status["status"] == "rebind_ready"

    # Rewind the operation stream descriptor in harness_streams without deleting its tail event.
    op_events = runtime.store.read_stream(op_stream)
    assert len(op_events) == 2
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute(
            "UPDATE harness_streams SET sequence=?, head_hash=? WHERE stream_id=?",
            (op_events[0].sequence, op_events[0].event_hash, op_stream),
        )

    with pytest.raises(
        HarnessEventStoreIntegrityError,
        match="operation stream descriptor does not match its last event",
    ):
        runtime.store.session_routing_fingerprint(session, include_operations=True)

    with pytest.raises(
        HarnessEventStoreIntegrityError,
        match="operation stream descriptor does not match its last event",
    ):
        runtime.session_routing_policy_status(session)


def test_singleflight_never_publishes_mismatched_result_to_followers(tmp_path):
    """Codex Issue 3a: if history/operations advance while a leader scans, it must never publish
    the stale unverified result to followers; both leader and follower retry cleanly."""
    _fabric, runtime, session = _stale_master(tmp_path, finished=1)

    entered = threading.Event()
    release = threading.Event()
    original_typed = runtime.store.read_stream_events_of_types
    calls = 0

    def gated_typed(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            assert release.wait(30)
        return original_typed(*args, **kwargs)

    runtime.store.read_stream_events_of_types = gated_typed

    results = []
    errors = []

    def worker():
        try:
            results.append(runtime.session_routing_policy_status(session))
        except BaseException as exc:
            errors.append(exc)

    leader = threading.Thread(target=worker)
    leader.start()
    assert entered.wait(10)

    follower = threading.Thread(target=worker)
    follower.start()
    time.sleep(0.15)
    assert follower.is_alive()

    # Commit a new blocker on an operation stream mid-flight before releasing the leader.
    _operation(runtime, session, "midflight-op", "model.execution.started", correlation="mid-1")
    release.set()

    leader.join(30)
    follower.join(30)

    assert not errors
    assert len(results) == 2
    # Neither leader nor follower may receive the pre-mutation "rebind_ready" result.
    assert all(r["status"] == "blocked" for r in results)
    assert all([b["correlation_id"] for b in r["blockers"]] == ["mid-1"] for r in results)


def test_singleflight_follower_respects_should_yield_before_wait_and_on_wakeup(tmp_path):
    """Codex Issue 3b: a follower whose should_yield is already set before waiting OR expires
    before/on wakeup must raise RoutingScanYielded rather than returning success past its deadline."""
    _fabric, runtime, session = _stale_master(tmp_path, finished=2)

    entered = threading.Event()
    release = threading.Event()
    original_typed = runtime.store.read_stream_events_of_types

    def gated_typed(*args, **kwargs):
        entered.set()
        assert release.wait(30)
        return original_typed(*args, **kwargs)

    runtime.store.read_stream_events_of_types = gated_typed

    leader_results = []
    leader = threading.Thread(
        target=lambda: leader_results.append(runtime.session_routing_policy_status(session))
    )
    leader.start()
    assert entered.wait(10)

    # Case A: follower's should_yield is ALREADY True before waiting -> yields immediately.
    with pytest.raises(RoutingScanYielded):
        runtime.session_routing_policy_status(session, should_yield=lambda: True)

    # Case B: follower joins, its deadline fires right as the leader finishes (wakeup, not timeout).
    expired = threading.Event()
    follower_outcome = []

    def run_follower():
        try:
            follower_outcome.append(
                ("ok", runtime.session_routing_policy_status(session, should_yield=expired.is_set))
            )
        except RoutingScanYielded as exc:
            follower_outcome.append(("yielded", exc))

    follower = threading.Thread(target=run_follower)
    follower.start()
    time.sleep(0.15)
    assert follower.is_alive()

    # Mark deadline expired immediately before waking the follower via leader completion.
    expired.set()
    release.set()

    leader.join(30)
    follower.join(30)

    assert len(leader_results) == 1 and leader_results[0]["status"] == "rebind_ready"
    assert len(follower_outcome) == 1 and follower_outcome[0][0] == "yielded"


def test_session_routing_fingerprint_uses_covering_index(tmp_path):
    """Ensure session_routing_fingerprint tail lookups stay index-only (no full table page reads)."""
    _fabric, runtime, session = _stale_master(tmp_path, finished=2)
    session_json = json.dumps(session.as_dict(), sort_keys=True, separators=(",", ":"))
    with sqlite3.connect(runtime.store.database_path) as connection:
        plan = "\n".join(
            row[3]
            for row in connection.execute(
                "EXPLAIN QUERY PLAN "
                "SELECT s.stream_id, s.sequence, s.head_hash, "
                "(SELECT e.sequence FROM harness_events e "
                " WHERE e.stream_id = s.stream_id ORDER BY e.sequence DESC LIMIT 1) AS tail_sequence, "
                "(SELECT e.event_hash FROM harness_events e "
                " WHERE e.stream_id = s.stream_id ORDER BY e.sequence DESC LIMIT 1) AS tail_hash "
                "FROM harness_streams s "
                "WHERE s.session_json=? AND s.stream_kind='operation' "
                "ORDER BY s.stream_id COLLATE BINARY ASC",
                (session_json,),
            ).fetchall()
        )
    assert "COVERING INDEX harness_events_stream_seq_hash" in plan

