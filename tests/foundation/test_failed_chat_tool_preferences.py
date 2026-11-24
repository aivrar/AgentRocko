"""Successful tools remain discoverable after failure/cancel, without authority."""
import json
import time
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_failed_creative_work_receipt import FailingAfterTool
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


def test_failed_chat_retains_only_successful_tools_for_its_next_new_run(tmp_path):
    worker = FailingAfterTool(ModelToolCall('health-before-failure', 'application_system_health', {'payload': {}}), 'application.system.health')
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='failed-health', prompt='Check health.')
    capsule = fabric._chat_capsule('rocko')
    assert fabric._recent_chat_tool_ids(capsule, 'next-health') == ('application.system.health',)
    foreign = replace(capsule, capsule_id='other', session=replace(capsule.session, session_id='other'))
    assert fabric._recent_chat_tool_ids(foreign, 'next-health') == ()
    fabric.chat(capsule_id='rocko', request_id='next-health', prompt='Continue.')
    operation_id, _, _ = fabric._chat_tool_operation_ids('rocko', 'next-health')
    policy = fabric.event_store.read_stream_events_by_type(
        fabric._operation_authority(operation_id).stream_id, POLICY_EVENT)[0]
    assert policy.payload['preferred_tool_ids'] == ['application.system.health']
    assert policy.payload['run_limits']['max_turns'] == 8
    assert len(calls) == 1, 'Remembering a tool must not replay the previous call'
    before = tuple(worker.requests)
    fabric.chat(capsule_id='rocko', request_id='next-health', prompt='Continue.')
    assert tuple(worker.requests) == before, 'Exact replay uses its saved policy and reply'


def test_cancelled_chat_tool_hints_do_not_authorize_a_new_write(tmp_path):
    worker = _ToolExecutor((
        ('Discover health.', (ModelToolCall('schema-health', 'tool_schema', {'tool_id': 'application.system.health'}),)),
        ('', (ModelToolCall('read', 'application_system_health', {'payload': {}}),)),
        ('Discover the write.', (ModelToolCall('schema-write', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ('', (ModelToolCall('unapproved', 'application_fixture_write', {'payload': {'value': 7}}),)),
    ))
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    request = dict(capsule_id='rocko', request_id='cancel-after-read', prompt='Read, then save.')
    waiting = fabric.chat(**request)
    assert waiting['status'] == 'waiting_approval'
    old_pending = waiting['pause']['details']['tool']['pending']
    assert fabric.cancel_chat(capsule_id='rocko', request_id=request['request_id'])['status'] == 'cancelled'
    # Schema discovery is only a ranking hint, even when the write was not approved.
    hints = fabric._recent_chat_tool_ids(fabric._chat_capsule('rocko'), 'next')
    assert 'application.system.health' in hints and 'application.fixture.write' in hints
    assert len(calls) == 1 and calls[0]['payload'] == {}, 'The unapproved write must not run.'
    operation_id, _, _ = fabric._chat_tool_operation_ids('rocko', request['request_id'])
    stream = fabric._operation_authority(operation_id).stream_id
    prepared = fabric.event_store.read_stream_events_by_type(stream, 'mediated_tool.prepared')
    assert not any(event.payload.get('invocation', {}).get('invocation_id') == old_pending['invocation']['invocation_id'] for event in prepared)
    worker.responses = [
        ('Discover the write.', (ModelToolCall('schema-next', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ('', (ModelToolCall('new-write', 'application_fixture_write', {'payload': {'value': 7}}),)),
    ]
    next_request = dict(capsule_id='rocko', request_id='next-write', prompt='Save it now.')
    next_waiting = fabric.chat(**next_request)
    assert next_waiting['status'] == 'waiting_approval', 'A hint must not grant write authority.'
    old_invocation_id = old_pending['invocation']['invocation_id']
    old_hash = old_pending['invocation_sha256']
    new_hash = next_waiting['pause']['details']['tool']['pending']['invocation_sha256']
    with pytest.raises(KeyError, match=old_invocation_id):
        fabric.chat_tool_control(capsule_id='rocko', request_id='next-write', action='approve',
            invocation_id=old_invocation_id, expected_invocation_sha256=old_hash, approval_id='stale-approval',
            approved_by='user', expires_at_ns=time.time_ns() + 60_000_000_000)
    still_pending = fabric.chat_tool_control(capsule_id='rocko', request_id='next-write', action='pending')['pending']
    assert len(still_pending) == 1 and still_pending[0]['invocation_sha256'] == new_hash
    assert len(calls) == 1, 'The new write must also remain unexecuted without its own approval.'
    assert fabric.cancel_chat(capsule_id='rocko', request_id='next-write')['status'] == 'cancelled'


def test_earlier_approval_does_not_authorize_later_request(tmp_path):
    worker = _ToolExecutor((
        ('Discover write.', (ModelToolCall('schema-first', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ('', (ModelToolCall('write-first', 'application_fixture_write', {'payload': {'value': 7}}),)),
        ('Done.', ()),
        ('Discover write.', (ModelToolCall('schema-second', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ('', (ModelToolCall('write-second', 'application_fixture_write', {'payload': {'value': 7}}),)),
    ))
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    first = dict(capsule_id='rocko', request_id='write-first-request', prompt='Save once.')
    pending = fabric.chat(**first)['pause']['details']['tool']['pending']
    fabric.chat_tool_control(capsule_id='rocko', request_id=first['request_id'], action='approve',
        invocation_id=pending['invocation']['invocation_id'], expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='first-approved', approved_by='user', expires_at_ns=time.time_ns() + 60_000_000_000)
    assert fabric.chat(**first)['status'] == 'completed'
    assert len(calls) == 1 and calls[0]['payload'] == {'value': 7}
    second = dict(capsule_id='rocko', request_id='write-second-request', prompt='Save once more.')
    waiting = fabric.chat(**second)
    assert waiting['status'] == 'waiting_approval'
    new_pending = waiting['pause']['details']['tool']['pending']
    with pytest.raises(ValueError, match='expected invocation hash differs'):
        fabric.chat_tool_control(capsule_id='rocko', request_id=second['request_id'], action='approve',
            invocation_id=new_pending['invocation']['invocation_id'],
            expected_invocation_sha256=pending['invocation_sha256'], approval_id='first-approved',
            approved_by='user', expires_at_ns=time.time_ns() + 60_000_000_000)
    assert len(calls) == 1, 'A prior approval must not execute the new write.'
    # This explicit second approval request uses the new invocation hash. The ID
    # is a per-invocation label, not an authorization token by itself.
    new_approval = fabric.chat_tool_control(capsule_id='rocko', request_id=second['request_id'], action='approve',
        invocation_id=new_pending['invocation']['invocation_id'],
        expected_invocation_sha256=new_pending['invocation_sha256'], approval_id='first-approved',
        approved_by='user', expires_at_ns=time.time_ns() + 60_000_000_000)
    assert new_approval['approval']['invocation_sha256'] == new_pending['invocation_sha256']
    assert len(calls) == 1, 'Approving does not itself execute the write.'
    assert fabric.cancel_chat(capsule_id='rocko', request_id=second['request_id'])['status'] == 'cancelled'
