"""_ensure_session(policy_only=True) checks policy from one verified prefix, never a full replay."""
from contextlib import closing
import sqlite3

import pytest

from agent_rocko.context_checkpoint import ContextCheckpointIntegrityError
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStoreIntegrityError, session_stream_id
from agent_rocko.model_harness_runtime import HarnessSessionPolicyMismatch
from .test_model_harness_runtime import _runtime, _session


def _forbid_full_read(runtime, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('policy_only must not replay the whole session stream')
    monkeypatch.setattr(runtime.store, 'read_stream', forbidden)


def _append(runtime, session, name, event_type, payload):
    runtime.store.append_command(
        command_id=name, command={'test': name}, stream_id=session_stream_id(session),
        stream_kind='session', session=session, operation_id=None, correlation_id=name,
        events=(HarnessEventSpec(event_type, payload),),
    )


def test_policy_only_validates_through_the_verified_policy_snapshot(tmp_path, monkeypatch):
    runtime, _, _ = _runtime(tmp_path, [])
    session = _session()
    runtime._ensure_session(session)
    for batch in range(4):
        _append(runtime, session, f'history-{batch}', 'fixture.recorded', {'n': batch})
    runtime.context_checkpoint_store.history_windows.prefixes.clear()
    _forbid_full_read(runtime, monkeypatch)
    snapshots = []
    windows = runtime.context_checkpoint_store.history_windows
    original = windows.read_policy_snapshot

    def spy(*args, **kwargs):
        snapshots.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(windows, 'read_policy_snapshot', spy)
    events = runtime._ensure_session(session, policy_only=True)
    assert snapshots == [{'head': True}]
    kinds = [event.event_type for event in events]
    assert kinds[:2] == ['context.system', 'routing.policy.bound']
    assert kinds[-1] == 'fixture.recorded'  # the verified head


def test_policy_only_initializes_an_empty_session(tmp_path, monkeypatch):
    runtime, _, _ = _runtime(tmp_path, [])
    session = _session()
    _forbid_full_read(runtime, monkeypatch)
    events = runtime._ensure_session(session, policy_only=True)
    assert [event.event_type for event in events] == [
        'context.system', 'routing.policy.bound', 'chat.session.started']
    # Initialized once: the second call validates instead of initializing again.
    again = runtime._ensure_session(session, policy_only=True)
    assert [event.event_type for event in again][:2] == ['context.system', 'routing.policy.bound']
    assert runtime.store.read_stream_page(session_stream_id(session), limit=1).stream_sequence == 3


@pytest.mark.parametrize('kind', ['system', 'routing'])
def test_policy_only_rejects_a_mismatched_policy(tmp_path, kind):
    runtime, _, _ = _runtime(tmp_path, [])
    session = _session()
    runtime._ensure_session(session)
    if kind == 'system':
        _append(runtime, session, 'stale', 'context.system', {'content': runtime.system_prompt + ' stale'})
    else:
        _append(runtime, session, 'stale', 'routing.policy.bound', {'policy_sha256': '0' * 64, 'policy': {}})
    with pytest.raises(HarnessSessionPolicyMismatch) as raised:
        runtime._ensure_session(session, policy_only=True)
    assert raised.value.policy_kind == kind


def test_policy_only_never_reinitializes_a_malformed_nonempty_stream(tmp_path):
    runtime, _, _ = _runtime(tmp_path, [])
    session = _session()
    _append(runtime, session, 'orphan', 'fixture.recorded', {'n': 1})
    with pytest.raises(HarnessSessionPolicyMismatch) as raised:
        runtime._ensure_session(session, policy_only=True)
    assert raised.value.policy_kind == "system"
    events = runtime.store.read_stream(session_stream_id(session))
    assert [event.event_type for event in events] == ['fixture.recorded']


def test_bounded_and_policy_only_are_exclusive(tmp_path):
    runtime, _, _ = _runtime(tmp_path, [])
    with pytest.raises(ValueError, match='cannot both be set'):
        runtime._ensure_session(_session(), bounded=True, policy_only=True)


@pytest.mark.parametrize("tracking", [True, False], ids=["revision", "snapshot"])
@pytest.mark.parametrize("damage", ["rewind", "delete"])
def test_policy_only_rejects_a_descriptor_that_disagrees_with_stored_rows(tmp_path, tracking, damage):
    runtime, _, _ = _runtime(tmp_path, [])
    session = _session()
    stream_id = session_stream_id(session)
    original_head = runtime._ensure_session(session)[-1]
    _append(runtime, session, "rebind", "routing.policy.bound", {"policy_sha256": "0" * 64, "policy": {}})

    with closing(sqlite3.connect(runtime.store.database_path)) as db, db:
        if not tracking:
            db.execute("DROP TRIGGER harness_history_event_update")
        if damage == "rewind":
            db.execute(
                "UPDATE harness_streams SET sequence=?, head_hash=? WHERE stream_id=?",
                (original_head.sequence, original_head.event_hash, stream_id),
            )
        else:
            db.execute("DELETE FROM harness_events WHERE stream_id=?", (stream_id,))

    with pytest.raises(HarnessEventStoreIntegrityError, match="head|descriptor"):
        runtime._ensure_session(session, policy_only=True)


@pytest.mark.parametrize("stage", ["empty_first_page", "first_page", "selected_policy"])
def test_policy_only_rejects_a_revision_change_during_the_read(tmp_path, monkeypatch, stage):
    runtime, _, _ = _runtime(tmp_path, [])
    session = _session()
    if stage != "empty_first_page":
        runtime._ensure_session(session)
    read_name = "read_stream_events_by_type" if stage == "selected_policy" else "read_stream_page"
    original = getattr(runtime.store, read_name)
    changed = False

    def read_then_change(*args, **kwargs):
        nonlocal changed
        result = original(*args, **kwargs)
        if not changed:
            changed = True
            with closing(sqlite3.connect(runtime.store.database_path)) as db, db:
                db.execute("UPDATE harness_history_revision SET revision=revision+1")
        return result

    monkeypatch.setattr(runtime.store, read_name, read_then_change)
    with pytest.raises(ContextCheckpointIntegrityError, match="history changed"):
        runtime._ensure_session(session, policy_only=True)
    if stage == "empty_first_page":
        assert not runtime.store.read_stream(session_stream_id(session))


def test_policy_only_selects_latest_policy_and_typed_events_without_revision_tracking(tmp_path, monkeypatch):
    runtime, _, _ = _runtime(tmp_path, [])
    session = _session()
    runtime._ensure_session(session)
    _append(runtime, session, "rebind", "routing.policy.bound", {"policy_sha256": "0" * 64, "policy": {}})
    monkeypatch.setattr(runtime.store, "context_history_revision", lambda: None)
    events, head = runtime.context_checkpoint_store.history_windows.read_policy_snapshot(
        session_stream_id(session), every=("chat.session.started",), head=True,
    )
    assert [event.event_type for event in events] == [
        "context.system", "chat.session.started", "routing.policy.bound",
    ]
    assert events[-1] == head
    with pytest.raises(HarnessSessionPolicyMismatch):
        runtime._ensure_session(session, policy_only=True)
