"""Natural expiry settles paused foreground work without approving its action."""
import json
import time

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


def paused(tmp_path):
    worker = _ToolExecutor((('Discover exact schema.', (ModelToolCall(
        'schema', 'tool_schema', {'tool_id': 'application.fixture.write'}),)), ('', (ModelToolCall('write', 'application_fixture_write',
        {'payload': {'value': 7}}),)), ('New request finished.', ())))
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    result = fabric.chat(capsule_id='rocko', request_id='paused-deadline', prompt='Save this value.')
    assert result['status'] == 'waiting_approval'
    pending = result['pause']['details']['tool']['pending']
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'paused-deadline')
    graph = fabric._operation_authority(operation)
    budget = graph.event_store.read_stream_events_by_type(graph.stream_id, 'mediated_model_turn.budget_started')[0]
    return fabric, broker, worker, calls, pending, budget.payload['deadline_ns']


@pytest.mark.parametrize('trigger', ['pending', 'activity', 'new_message', 'notification'])
def test_expired_paused_turn_settles_exact_request_and_releases_foreground_without_running_action(
    tmp_path, monkeypatch, trigger):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1_000_000)
    if trigger == 'pending':
        result = fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline', action='pending')
        assert result['pending'] == [] and result['approval_window']['expired']
    elif trigger == 'activity':
        fabric.chat_activity(capsule_id='rocko')
    elif trigger == 'notification':
        from .test_notification_mediated_admission import _Host
        host = _Host(fabric, worker)
        assert fabric.notify(capsule_id='rocko', notice=host.notice,
                             validate_notice=host.validate)['status'] == 'completed'
    else:
        assert fabric.chat(capsule_id='rocko', request_id='next', prompt='Just acknowledge.')['status'] == 'completed'
    capsule = fabric._chat_capsule('rocko')
    before = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'paused-deadline')
    failures = [e for e in before if e.event_type == 'model.execution.failed']
    assert len(failures) == 1 and failures[0].payload['error_code'] == 'task_timeout'
    assert not any(e.event_type == 'model.execution.cancelled' for e in before)
    assert broker.snapshot()['active_count'] == 0
    assert not calls and len(worker.requests) == (3 if trigger in {'new_message', 'notification'} else 2)
    fabric.chat_activity(capsule_id='rocko')
    assert fabric.event_store.read_correlation(session_stream_id(capsule.session), 'paused-deadline') == before


def test_approval_boundary_uses_foreground_deadline_and_keeps_unexpired_pause(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    fabric.chat_activity(capsule_id='rocko')
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'waiting_approval'
    assert broker.snapshot()['active_count'] == 1 and not calls
    monkeypatch.setattr(time, 'time_ns', lambda: deadline)
    fabric.chat_activity(capsule_id='rocko')
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'failed'
    assert len(worker.requests) == 2 and broker.snapshot()['active_count'] == 0


def test_cancel_keeps_existing_saved_receipt_if_new_summary_conflicts(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, _deadline = paused(tmp_path)
    capsule = fabric._chat_capsule('rocko')
    class ReceiptControl:
        def __init__(self, value): self.value = value
        def saved_effect_receipts(self): return self.value
    old = ReceiptControl({'completed_actions': [], 'legacy': True})
    changed = ReceiptControl({'completed_actions': [], 'unconfirmed_effectful_entries': 1})
    fabric._save_chat_work_receipt(capsule, 'paused-deadline', old)
    monkeypatch.setattr(fabric, '_saved_chat_work_control', lambda *_args: changed)
    result = fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
    assert result['status'] == 'cancelled' and broker.snapshot()['active_count'] == 0
    saved = json.loads(fabric.transcript(capsule_id='rocko')['turns'][-1]['saved_work']['content'])
    assert saved['legacy'] is True and 'unconfirmed_effectful_entries' not in saved
    assert not calls and len(worker.requests) == 2


def test_unconfirmed_warning_fits_receipt_by_explicitly_omitting_oldest_verified_action(tmp_path):
    fabric, _broker, _worker, calls, _pending, _deadline = paused(tmp_path)
    capsule = fabric._chat_capsule('rocko')
    actions = []
    for i in range(16):
        services = {key: 'x' * 128 for key in ('operation_id', 'production_id', 'batch_id')}
        if i < 6: services['workflow_id'] = 'x' * 128
        actions.append({'tool_id': 't' * 100, 'invocation_id': f'{i:02d}' + 'i' * 98,
                        'sequence': i, 'event_hash': 'a' * 64, 'result_artifact_id': 'sha256:' + 'b' * 64,
                        'result_storage': 'harness_history', 'service_ids': services})
    base = {'completed_actions': actions, 'omitted_actions': 0,
            'result_reader': {'guidance': 'x' * 400}, 'instruction_authority': False,
            'background_completion_verified': False}
    before = json.dumps({'request_id': 'paused-deadline', **base}, sort_keys=True).encode('utf-8')
    extended = {**base, 'unconfirmed_effectful_entries': 1,
                'unconfirmed_note': 'Prepared actions without verified success may have partial or unknown outcomes.',
                'incomplete': True}
    assert len(before) <= 16384 < len(json.dumps({'request_id': 'paused-deadline', **extended}, sort_keys=True).encode('utf-8'))
    class ReceiptControl:
        def __init__(self, value): self.value = value
        def saved_effect_receipts(self): return self.value
    fabric._save_chat_work_receipt(capsule, 'legacy-check', ReceiptControl(base))
    legacy = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'legacy-check')
    assert next(event.payload['content'] for event in legacy if event.event_type == 'chat.work.saved') == json.dumps({'request_id': 'legacy-check', **base}, sort_keys=True)
    oversized_actions = [{**item, 'service_ids': dict(item['service_ids'])} for item in actions]
    for item in oversized_actions[6:8]: item['service_ids']['workflow_id'] = 'x' * 128
    oversized = {**base, 'completed_actions': oversized_actions}
    assert len(json.dumps({'request_id': 'legacy-big', **oversized}, sort_keys=True).encode('utf-8')) > 16384
    fabric._save_chat_work_receipt(capsule, 'legacy-big', ReceiptControl(oversized))
    fabric._save_chat_work_receipt(capsule, 'legacy-big', ReceiptControl(oversized))
    large_events = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'legacy-big')
    large_saved = [event for event in large_events if event.event_type == 'chat.work.saved']
    assert len(large_saved) == 1
    large = json.loads(large_saved[0].payload['content'])
    assert large['omitted_actions'] > 0 and 'unconfirmed_effectful_entries' not in large
    assert len(oversized['completed_actions']) == 16 and oversized['omitted_actions'] == 0
    fabric._save_chat_work_receipt(capsule, 'paused-deadline', ReceiptControl(extended))
    events = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'paused-deadline')
    content = next(event.payload['content'] for event in events if event.event_type == 'chat.work.saved')
    saved = json.loads(content)
    assert len(content.encode('utf-8')) <= 16384 and saved['unconfirmed_effectful_entries'] == 1
    assert saved['omitted_actions'] > 0 and saved['completed_actions'][-1] == actions[-1]
    assert not calls


def test_expiry_defers_when_an_executor_owns_session_then_settles_after_release(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    capsule = fabric._chat_capsule('rocko')
    lease = fabric.event_store.acquire_execution_lease(session_stream_id(capsule.session))
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1_000_000)
    try:
        fabric.chat_activity(capsule_id='rocko')
        assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'unresolved'
        assert broker.snapshot()['active_count'] == 1 and not calls
    finally:
        lease.close()
    fabric.chat_activity(capsule_id='rocko')
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'failed'
    assert broker.snapshot()['active_count'] == 0 and len(worker.requests) == 2


def test_short_approval_credential_expiry_does_not_end_the_foreground_budget(tmp_path, monkeypatch):
    fabric, _broker, worker, calls, pending, deadline = paused(tmp_path)
    now = time.time_ns()
    fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline', action='approve',
        invocation_id=pending['invocation']['invocation_id'], expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='short-credential', approved_by='user', expires_at_ns=now + 1_000_000_000)
    monkeypatch.setattr(time, 'time_ns', lambda: now + 2_000_000_000)
    assert time.time_ns() < deadline
    fabric.chat_activity(capsule_id='rocko')
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'waiting_approval'
    assert len(worker.requests) == 2 and not calls
    fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')


def test_repeated_expired_controls_need_no_provider_or_new_reservation(tmp_path, monkeypatch):
    fabric, broker, worker, calls, pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1)

    def unavailable(*args, **kwargs):
        raise AssertionError('Expiry housekeeping must not resolve an AI account')

    monkeypatch.setattr(fabric, '_capsule_model_executor', unavailable)
    invocation_id = pending['invocation']['invocation_id']
    for _ in range(2):
        assert fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline',
                                        action='pending')['pending'] == []
        assert fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline',
                                        action='status', invocation_id=invocation_id)['state'] == 'expired'
        with pytest.raises(ValueError, match='turn has expired; no approval was saved'):
            fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline', action='approve',
                invocation_id=invocation_id, expected_invocation_sha256=pending['invocation_sha256'],
                approval_id='too-late', approved_by='user', expires_at_ns=deadline + 60_000_000_000)
    assert broker.snapshot()['active_count'] == 0 and not calls and len(worker.requests) == 2


def test_interruption_after_foreground_release_can_settle_without_releasing_native_jobs(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1)
    release = fabric._finish_chat_resource_operation

    def interrupted(*args, **kwargs):
        release(*args, **kwargs)
        raise RuntimeError('Simulated interruption after exact foreground release')

    monkeypatch.setattr(fabric, '_finish_chat_resource_operation', interrupted)
    with pytest.raises(RuntimeError, match='Simulated interruption'):
        fabric.chat_activity(capsule_id='rocko')
    assert broker.snapshot()['active_count'] == 0
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'unresolved'
    monkeypatch.setattr(fabric, '_finish_chat_resource_operation', release)
    fabric.chat_activity(capsule_id='rocko')
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'failed'
    assert not calls and len(worker.requests) == 2


@pytest.mark.parametrize('context_changed', (False, True))
@pytest.mark.parametrize('trigger', ('expiry', 'cancel'))
def test_expired_turn_keeps_completed_receipts_after_default_model_route_changes(tmp_path, monkeypatch, context_changed, trigger):
    from dataclasses import replace

    worker = _ToolExecutor((('Discover exact schema.', (ModelToolCall(
        'schema', 'tool_schema', {'tool_id': 'application.fixture.write'}),)), ('', (ModelToolCall('done', 'application_fixture_write',
        {'payload': {'value': 7}}),)), ('', (ModelToolCall('pending',
        'application_fixture_write', {'payload': {'value': 8}}),))))
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    prompt = 'Save the two values.'
    request = 'saved-route-expiry'
    first = fabric.chat(capsule_id='rocko', request_id=request, prompt=prompt)
    pending = first['pause']['details']['tool']['pending']
    fabric.chat_tool_control(capsule_id='rocko', request_id=request, action='approve',
        invocation_id=pending['invocation']['invocation_id'],
        expected_invocation_sha256=pending['invocation_sha256'], approval_id='first-effect-only',
        approved_by='user', expires_at_ns=time.time_ns()+60_000_000_000)
    second = fabric.chat(capsule_id='rocko', request_id=request, prompt=prompt)
    assert second['status'] == 'waiting_approval' and len(calls) == 1
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', request)
    graph = fabric._operation_authority(operation)
    budget = graph.event_store.read_stream_events_by_type(graph.stream_id, 'mediated_model_turn.budget_started')[0]
    success = graph.event_store.read_stream_events_by_type(graph.stream_id, 'mediated_tool.succeeded')[-1]
    # The next primary route is not the route that performed this saved effect.
    worker.route = replace(worker.route, model='new-primary-model')
    if context_changed:
        context = fabric._chat_request_system_context(fabric._chat_capsule('rocko'), request)
        monkeypatch.setattr(fabric, '_chat_request_system_context', lambda *args, **kwargs: context+' changed')

    def unavailable(*args, **kwargs):
        raise AssertionError('Expired receipt recovery must not resolve a model')

    monkeypatch.setattr(fabric, '_capsule_model_executor', unavailable)
    if trigger == 'expiry':
        monkeypatch.setattr(time, 'time_ns', lambda: budget.payload['deadline_ns']+1)
        fabric.chat_activity(capsule_id='rocko')
    else:
        fabric.cancel_chat(capsule_id='rocko', request_id=request)
    turn = fabric.transcript(capsule_id='rocko')['turns'][-1]
    assert turn['status'] == ('failed' if trigger == 'expiry' else 'cancelled')
    if trigger == 'expiry':
        assert turn['failure']['error_code'] == 'task_timeout'
    if context_changed:
        assert 'saved_work' not in turn, 'A changed prompt authority must not be promoted into a verified pointer'
    else:
        saved = json.loads(turn['saved_work']['content'])
        assert len(saved['completed_actions']) == 1
        assert saved['completed_actions'][0]['result_artifact_id'] == success.payload['result_artifact']['artifact_id']
        assert saved.get('unverified_entries', 0) == 0
        assert saved['instruction_authority'] is saved['background_completion_verified'] is False
    assert len(worker.requests) == 3 and len(calls) == 1 and broker.snapshot()['active_count'] == 0
