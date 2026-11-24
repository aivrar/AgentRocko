"""An admitted approval resume keeps its authority when its producer advances."""
import json
import time

import pytest

from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.production_stage_delivery import ProductionStageDelivery
from .test_production_stage_delivery import (USER, _completed_saved_production,
    capsule_session, scenario)  # noqa: F401

pytestmark = pytest.mark.parametrize('scenario', [22], indirect=True)


@pytest.fixture(autouse=True)
def close_owned_pause(scenario, monkeypatch):  # noqa: F811
    yield
    # A refused resume intentionally retains its original paused lease. Tests
    # must cancel that exact owned turn before the shared fixture checks cleanup.
    monkeypatch.undo()
    current = scenario.producer._load('stage-story', 'capsule/rocko')
    if current.document['stage_delivery'] != scenario.row.document['stage_delivery']:
        scenario.producer._save(current, stage_delivery=thaw_json_value(scenario.row.document['stage_delivery']))
    events = scenario.delivery.store.read_correlation(session_stream_id(capsule_session(scenario)), scenario.notice.request_id)
    terminal = {'model.execution.completed', 'model.execution.failed', 'model.execution.cancelled'}
    if any(e.event_type == 'model.execution.paused' for e in events) and not any(e.event_type in terminal for e in events):
        assert scenario.fabric.cancel_chat(capsule_id='rocko', request_id=scenario.notice.request_id)['status'] == 'cancelled'


def pause(s):
    s.worker.responses.extend([
        ('', (ModelToolCall('stage-schema', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('stage-status', 'application_vme_production', {'payload': (
            dict(action='status', production_id='stage-story', summary=True))}),)),
        ('The existing saved production is complete.', ())])
    waiting = s.delivery.deliver_one(s.saved, s.notice)
    assert waiting.document['state'] == 'waiting_approval'
    pending = s.fabric.chat_tool_control(capsule_id='rocko', request_id=s.notice.request_id,
                                        action='pending')['pending'][0]
    s.fabric.chat_tool_control(capsule_id='rocko', request_id=s.notice.request_id, action='approve',
        invocation_id=pending['invocation']['invocation_id'],
        expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='exact-stage-status', approved_by='user', expires_at_ns=time.time_ns()+60*10**9)
    return waiting


def resume(s):
    return s.delivery.request_resume('stage-story', capsule_id='rocko', request_id=s.notice.request_id)


def ledger(s):
    operation, _, _ = s.fabric._chat_tool_operation_ids('rocko', s.notice.request_id)
    authority = s.fabric._operation_authority(operation)
    return authority.event_store.read_stream(authority.stream_id)


@pytest.mark.parametrize('producer_active', [False, True])
def test_exact_approved_resume_survives_changed_checkpoint_without_new_authority(scenario, producer_active):  # noqa: F811
    s = scenario
    waiting = pause(s)
    completed = _completed_saved_production(s)
    source = s.fabric._chat_capsule('rocko')
    grants = s.fabric.task_execution_authority._records(source, 'stage-task')
    root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    original = [e.payload for e in ledger(s) if e.event_type in
                {'mediated_model_turn.budget_started', 'mediated_model_turn.context_policy'}]
    s.producer._active = 'stage-story' if producer_active else None
    try:
        assert resume(s)['status'] == 'resume_requested'
        queued = s.producer.store.load(waiting.document_id)
        delivered = s.delivery.deliver_one(queued, s.notice, resume=True)
        assert delivered.document['state'] == 'delivered', delivered.document
    finally:
        s.producer._active = None
    assert s.producer._load('stage-story', 'capsule/rocko') == completed
    assert s.fabric.task_execution_authority._records(source, 'stage-task') == grants
    assert s.delivery.journal.root(root['root_id']) == root
    assert [e.payload for e in ledger(s) if e.event_type in
            {'mediated_model_turn.budget_started', 'mediated_model_turn.context_policy'}] == original
    assert len(s.worker.requests) == 4
    calls = len(s.worker.requests)
    assert s.delivery.deliver_one(delivered, s.notice, resume=True) == delivered
    assert len(s.worker.requests) == calls


def test_restart_finds_old_resume_and_preserves_it_across_busy_deferral(scenario, monkeypatch):  # noqa: F811
    s = scenario
    waiting = pause(s)
    resume(s)
    completed = _completed_saved_production(s)
    restarted = ProductionStageDelivery(s.workflow, s.producer)
    s.delivery = restarted
    notify = s.fabric.notify
    calls = []

    def busy(**kwargs):
        calls.append(kwargs)
        raise HarnessNotificationDeferred('session_busy')

    monkeypatch.setattr(s.fabric, 'notify', busy)
    restarted.scan_page()
    for thread in restarted.threads():
        thread.join(10)
        assert not thread.is_alive()
    deferred = s.producer.store.load(waiting.document_id)
    assert deferred.document['state'] == 'resume_requested', deferred.document
    assert deferred.document['deferrals'] == 1
    assert len(calls) == 1 and calls[0]['notice'] == s.notice
    assert len(s.worker.requests) == 3
    # Advance this persisted retry timestamp without changing the original clock/budget.
    restarted._save_delivery(deferred, next_attempt_at_ns=0)
    monkeypatch.setattr(s.fabric, 'notify', notify)
    restarted.scan_page()
    for thread in restarted.threads():
        thread.join(10)
        assert not thread.is_alive()
    assert s.producer.store.load(waiting.document_id).document['state'] == 'delivered'
    assert s.producer._load('stage-story', 'capsule/rocko') == completed
    assert len(s.worker.requests) == 4


@pytest.mark.parametrize('change', ['revoked', 'expired', 'stopped', 'root', 'context', 'resource'])
def test_admitted_checkpoint_exception_keeps_ownership_and_live_authority_fences(scenario, monkeypatch, change):  # noqa: F811
    s = scenario
    pause(s)
    _completed_saved_production(s)
    if change == 'revoked':
        s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
    elif change == 'expired':
        root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: root['expires_at_ns']+1)
    elif change == 'stopped':
        s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    elif change == 'root':
        current = s.producer._load('stage-story', 'capsule/rocko')
        s.producer._save(current, stage_delivery={'schema_version': 1, 'root_id': 'foreign'})
    elif change == 'context':
        context = s.delivery.system_context
        monkeypatch.setattr(s.delivery, 'system_context', lambda *args: context(*args)+' changed')
    else:
        operation, _, _ = s.fabric._chat_tool_operation_ids('rocko', s.notice.request_id)
        authority = s.fabric._operation_authority(operation)
        monkeypatch.setattr(authority, 'snapshot', lambda: None)
        lookup = s.fabric._operation_authority
        monkeypatch.setattr(s.fabric, '_operation_authority',
                            lambda key: authority if key == operation else lookup(key))
    with pytest.raises((PermissionError, ValueError, KeyError, RuntimeError)):
        resume(s)
    assert len(s.worker.requests) == 3


def test_fresh_changed_checkpoint_and_mutable_resume_flag_cannot_gain_admission(scenario):  # noqa: F811
    s = scenario
    s.producer._save(s.row, review_token='b'*64)
    with pytest.raises(ValueError, match='checkpoint changed'):
        s.delivery.validate_notice(capsule_session(s), s.notice)
    queued = s.delivery._save_delivery(s.saved, state='resume_requested')
    refused = s.delivery.deliver_one(queued, s.notice, resume=True)
    assert refused.document['state'] == 'blocked', thaw_json_value(refused.document)
    assert len(s.worker.requests) == 1


def test_resumed_exact_tool_clears_stale_pause_in_read_only_views(scenario):  # noqa: F811
    s = scenario
    waiting = pause(s)
    assert s.fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'waiting_approval'
    execute = s.worker.execute
    inspected = []

    def inspect(request, **kwargs):
        before = tuple(ledger(s))
        transcript = s.fabric.transcript(capsule_id='rocko')['turns'][-1]
        activity = s.fabric.saved_chat_activity(capsule_id='rocko', request_id=s.notice.request_id)
        assert transcript['status'] == activity['status'] == 'unresolved'
        assert transcript['pause'] is None
        assert tuple(ledger(s)) == before
        inspected.append(True)
        return execute(request, **kwargs)

    s.worker.execute = inspect
    assert s.delivery.deliver_one(waiting, s.notice, resume=True).document['state'] == 'delivered'
    assert inspected == [True]
    assert s.fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'completed'


def test_new_pause_is_not_cleared_by_an_earlier_settled_tool(scenario):  # noqa: F811
    s = scenario
    waiting = pause(s)
    s.worker.responses[:] = [
        ('', (ModelToolCall('second-status', 'application_vme_production', {'payload': (
            dict(action='status', production_id='stage-story', summary=True))}),)),
        ('Done.', ())]
    waiting = s.delivery.deliver_one(waiting, s.notice, resume=True)
    assert waiting.document['state'] == 'waiting_approval'
    pending = s.fabric.chat_tool_control(capsule_id='rocko', request_id=s.notice.request_id,
                                        action='pending')['pending'][0]
    view = s.fabric.transcript(capsule_id='rocko')['turns'][-1]
    assert view['status'] == 'waiting_approval'
    assert view['pause']['pause_id'] == pending['invocation']['invocation_id']
    s.fabric.cancel_chat(capsule_id='rocko', request_id=s.notice.request_id)


def test_expired_old_callback_settles_without_a_model_after_checkpoint_advances(scenario, monkeypatch):  # noqa: F811
    s = scenario
    waiting = pause(s)
    completed = _completed_saved_production(s)
    budget = next(e.payload for e in ledger(s) if e.event_type == 'mediated_model_turn.budget_started')
    deadline = budget['started_at_ns'] + budget['duration_ns']
    monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: deadline+1)
    s.delivery.scan_page()
    for thread in s.delivery.threads():
        thread.join(10)
        assert not thread.is_alive()
    assert s.producer.store.load(waiting.document_id).document['state'] == 'failed'
    assert s.producer._load('stage-story', 'capsule/rocko') == completed
    assert len(s.worker.requests) == 3
