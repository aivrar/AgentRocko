"""Automatic creative checkpoints retain bounded work without renewing effects."""
import json

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from .test_production_stage_delivery import USER, scenario  # noqa: F401


def records(s):
    operation, _, _ = s.fabric._chat_tool_operation_ids('rocko', s.notice.request_id)
    authority = s.fabric._operation_authority(operation)
    return authority.event_store.read_stream(authority.stream_id)


@pytest.mark.parametrize('scenario', [19, 21, 22], indirect=True)
def test_real_stage_can_finish_after_eight_rounds_without_new_effect_authority(scenario):  # noqa: F811
    s = scenario
    capsule = s.fabric._chat_capsule('rocko')
    grants = s.fabric.task_execution_authority._records(capsule, 'stage-task')
    s.worker.responses.append(('', (ModelToolCall('schema-status', 'tool_schema',
        {'tool_id': 'application.vme.production.observe'}),)))
    s.worker.responses.extend([
        ('', (ModelToolCall(f'status-{i}', 'application_vme_production_observe',
            {'payload': (dict(action='status', production_id='stage-story'))}),))
        for i in range(17 if grants[0].payload['policy_version'] >= 21 else 9)
    ] + [('Checkpoint completed.', ())] * (2 if grants[0].payload['policy_version'] >= 21 else 1))
    result = s.delivery.deliver_one(s.saved, s.notice)
    assert result.document['state'] == 'delivered', result.document
    events = records(s)
    policy = next(e for e in events if e.event_type == 'mediated_model_turn.context_policy')
    budget = next(e for e in events if e.event_type == 'mediated_model_turn.budget_started')
    assert policy.payload['run_limits']['max_turns'] == (24 if grants[0].payload['policy_version'] >= 21 else 12)
    assert policy.payload['run_limits']['max_total_tool_calls'] == 64
    assert budget.payload['duration_ns'] == 900 * 10**9
    root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    assert budget.payload['parent_deadline_unix_ns'] <= root['expires_at_ns']
    assert s.fabric.task_execution_authority._records(capsule, 'stage-task') == grants
    assert s.producer._load('stage-story', 'capsule/rocko') == s.row
    before = len(s.worker.requests), len(events)
    assert s.delivery.deliver_one(result, s.notice) == result
    assert (len(s.worker.requests), len(records(s))) == before


def test_preexisting_approval_wait_keeps_its_original_short_allowance(scenario, monkeypatch):  # noqa: F811
    s = scenario
    select = s.delivery.chat_limits
    monkeypatch.setattr(s.delivery, 'chat_limits', lambda *_: {})
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-forget', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('forget-production', 'application_vme_production', {'payload': (
            dict(action='forget', production_id='stage-story', confirmation='forget:stage-story'))}),))])
    waiting = s.delivery.deliver_one(s.saved, s.notice)
    assert waiting.document['state'] == 'waiting_approval'
    before = records(s)
    monkeypatch.setattr(s.delivery, 'chat_limits', select)
    assert select(s.fabric._chat_capsule('rocko'), s.notice.request_id) == {}
    assert records(s) == before
    budget = next(e for e in before if e.event_type == 'mediated_model_turn.budget_started')
    assert budget.payload['duration_ns'] == 300 * 10**9
    s.fabric.cancel_chat(capsule_id='rocko', request_id=s.notice.request_id)


@pytest.mark.parametrize('condition', ['revoked', 'expired', 'stopped'])
def test_stage_rechecks_original_limits_and_cannot_renew_a_stopped_task(scenario, monkeypatch, condition):  # noqa: F811
    s = scenario
    s.worker.responses.append(('Checkpoint complete.', ()))
    assert s.delivery.deliver_one(s.saved, s.notice).document['state'] == 'delivered'
    capsule = s.fabric._chat_capsule('rocko')
    if condition == 'revoked':
        s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
    elif condition == 'expired':
        expiry = s.fabric.task_execution_authority._records(capsule, 'stage-task')[0].payload['expires_at_ns']
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: expiry)
    else:
        s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    with pytest.raises(PermissionError):
        s.delivery.chat_limits(capsule, s.notice.request_id)
    assert len(s.worker.requests) == 2
