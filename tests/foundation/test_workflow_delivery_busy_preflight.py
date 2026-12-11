"""Foreground work must not consume background completion retries."""
import sqlite3
import threading

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.conversation_authority import user_message
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
from .test_orchestration_workflow import _Scenario
from .test_workflow_completion_delivery import _completed_without_delivery
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('reason', ['session_busy', 'conversation_busy'])
def test_long_busy_wait_is_read_only_then_delivers_once(tmp_path, monkeypatch, reason):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    journal = runtime.delivery.journal
    root = journal.validate_workflow(config)
    before = journal._events('delivery', scenario.workflow_id)
    monkeypatch.setattr(scenario.fabric, 'notification_busy', lambda capsule_id: reason, raising=False)
    start = root['expires_at_ns'] - 6 * 60 * 60 * 1_000_000_000
    # More than the old 32-attempt limit, across a full 40-minute foreground job.
    for minute in range(41):
        runtime.delivery.clock = lambda minute=minute: start + minute * 60 * 1_000_000_000
        assert runtime.delivery.deliver_one(scenario.workflow_id) is None
    assert journal._events('delivery', scenario.workflow_id) == before
    assert journal.validate_workflow(config)['turns'] == {}
    assert not scenario.bootstrap_worker.requests
    # Restart does not need a transient cache or a renewed allowance.
    restarted = BoundedWorkflowRuntime(scenario.controller)
    monkeypatch.setattr(scenario.fabric, 'notification_busy', lambda capsule_id: None, raising=False)
    assert restarted.delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
    assert restarted.delivery.deliver_one(scenario.workflow_id)['state'] == 'delivered'
    assert len(scenario.bootstrap_worker.requests) == 1
    _clear(scenario.broker)


def test_busy_probes_are_throttled_without_durable_writes(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    now = runtime.delivery.clock()
    probes = []
    monkeypatch.setattr(scenario.fabric, 'notification_busy',
        lambda capsule_id: (probes.append(capsule_id), 'conversation_busy')[1])
    for seconds in range(0, 600, 5):
        runtime.delivery.clock = lambda seconds=seconds: now + seconds * 1_000_000_000
        assert runtime.delivery.deliver_one(scenario.workflow_id) is None
    assert len(probes) == 20
    assert runtime.delivery.journal.delivery(scenario.workflow_id) is None
    assert not scenario.bootstrap_worker.requests
    _clear(scenario.broker)


def test_real_admission_race_keeps_existing_deferral_limit(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    notice = runtime.completion_notice(scenario.workflow_id)
    runtime.delivery.journal.update_delivery(scenario.workflow_id, notice.request_id,
        'deferred', expected_revision=0, deferrals=31, reason='resource_capacity')
    monkeypatch.setattr(scenario.fabric, 'notification_busy', lambda capsule_id: None)
    def collide(**kwargs):
        raise HarnessNotificationDeferred('resource_capacity')
    monkeypatch.setattr(scenario.fabric, 'notify', collide)
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] == 'blocked'
    assert result['reason'] == 'delivery_deferral_limit'
    assert result['deferrals'] == 32
    assert not scenario.bootstrap_worker.requests
    _clear(scenario.broker)


def test_expired_unstarted_reservation_is_not_replayed(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    root = runtime.delivery.journal.reserve_turn(config, runtime.completion_notice(scenario.workflow_id).request_id)
    runtime.delivery.clock = lambda: root['expires_at_ns']
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] == 'blocked'
    assert result['reason'] == 'continuation_lifetime_exhausted'
    assert not scenario.bootstrap_worker.requests
    _clear(scenario.broker)


def test_busy_root_expires_without_model_or_unbounded_journal(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    root = runtime.delivery.journal.validate_workflow(config)
    monkeypatch.setattr(scenario.fabric, 'notification_busy', lambda capsule_id: 'session_busy', raising=False)
    runtime.delivery.clock = lambda: root['expires_at_ns'] - 1
    for _ in range(250):
        assert runtime.delivery.deliver_one(scenario.workflow_id) is None
    runtime.delivery.clock = lambda: root['expires_at_ns']
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] == 'blocked'
    assert result['reason'] == 'continuation_lifetime_exhausted'
    assert result['deferrals'] == 0
    assert len(runtime.delivery.journal._events('delivery', scenario.workflow_id)) == 1
    assert not scenario.bootstrap_worker.requests
    _clear(scenario.broker)


def test_busy_probe_checks_other_requests_in_same_capsule_without_writes(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    fabric = scenario.fabric
    runtime = fabric.harness.runtime
    capsule = fabric._chat_capsule('rocko')
    events = runtime._ensure_session(capsule.session)
    awaiting, error = user_message(runtime._conversation_state(events, capsule.session))
    assert error is None
    stream = session_stream_id(capsule.session)
    runtime.store.append_command(command_id='fixture-foreground', command={'prompt': 'foreground'},
        stream_id=stream, stream_kind='session', session=capsule.session, operation_id=None,
        correlation_id='fixture-foreground', events=(HarnessEventSpec('chat.user.message',
            {'content': 'foreground', 'conversation_state': awaiting.to_dict()}),))
    before = runtime.store.read_stream(stream)
    reads = []
    store = fabric.harness.runtime.context_checkpoint_store
    original = store.read_chat_window
    monkeypatch.setattr(store, 'read_chat_window', lambda stream: (reads.append(stream), original(stream))[1])
    with fabric._active_chat_lock:
        fabric._active_chat_cancellations[('unrelated-capsule', 'request')] = threading.Event()
        fabric._active_chat_cancellations[('rocko', 'foreground-request')] = threading.Event()
    assert fabric.notification_busy('rocko') == 'session_busy'
    assert not reads  # Active work needs no archive/index scan.
    with fabric._active_chat_lock:
        del fabric._active_chat_cancellations[('rocko', 'foreground-request')]
    # A durable awaiting-reply state is checked through the bounded context reader.
    assert fabric.notification_busy('rocko') == 'conversation_busy'
    assert len(reads) == 1
    assert runtime.store.read_stream(stream) == before
    with fabric._active_chat_lock:
        fabric._active_chat_cancellations.clear()
    _clear(scenario.broker)


def test_nested_delivery_sqlite_busy_waits_for_parent_instead_of_blocking(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    journal = scenario.controller._journal(scenario.workflow_id)
    original_snapshot = journal.snapshot
    real_root = runtime.delivery.journal.validate_workflow(original_snapshot()['config'])

    def snapshot_with_parent():
        snap = original_snapshot()
        cfg = dict(snap['config'])
        cd = dict(cfg['completion_delivery'])
        cd['parent'] = {
            'workflow_id': 'parent-wf',
            'operation_id': 'parent-op',
            'workload_id': 'parent-step',
            'capsule_id': 'rocko',
            'attempt': 1,
            'round_index': 0,
            'graph_sha256': 'a' * 64,
            'assignment_sha256': 'b' * 64,
            'context_sha256': 'c' * 64,
            'accepted_event': {
                'stream_id': 'operation/parent',
                'event_id': 'evt-1',
                'event_hash': 'd' * 64,
            },
        }
        cfg['completion_delivery'] = cd
        return {**snap, 'config': cfg}

    monkeypatch.setattr(journal, 'snapshot', snapshot_with_parent)
    monkeypatch.setattr(scenario.controller, '_journal', lambda _wf_id: journal)
    monkeypatch.setattr(runtime.delivery.journal, 'validate_workflow', lambda _cfg: real_root)
    busy = sqlite3.OperationalError('database is locked')
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    monkeypatch.setattr(
        runtime.nested,
        'delivery_gate',
        lambda _cfg: (_ for _ in ()).throw(busy),
    )
    result = runtime.delivery.deliver_one(scenario.workflow_id)
    assert result['state'] == 'waiting_parent'
    assert result['reason'] == 'nested_parent_busy'
    _clear(scenario.broker)
