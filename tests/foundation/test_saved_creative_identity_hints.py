"""Failed-turn hints keep exact bounded identities, without replay or new authority."""
import json
import time
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_failed_creative_work_receipt import FailingAfterTool
from .test_orchestrator_fabric import _mediated_chat_fabric


@pytest.mark.parametrize('extra,expected', [
    ({'project': {'kind': 'named', 'name': 'Observatory Music Video'}, 'capsule_id': 'saved-reviewer', 'workflow_id': 'saved-review'},
     {'project_kind': 'named', 'project_name': 'Observatory Music Video', 'capsule_id': 'saved-reviewer', 'workflow_id': 'saved-review'}),
    ({'project': {'kind': 'named', 'name': 'bad\nname'}, 'capsule_id': 'x' * 129}, {}),
    ({'project': {'kind': 'named', 'name': 'safe', 'path': '/private/secret'}}, {}),
    ({'project': {'kind': 'named', 'name': '\u00e9' * 65}, 'capsule_id': 'bad\x7fid'}, {}),
])
def test_failed_turn_keeps_only_verified_bounded_identity_hints(tmp_path, monkeypatch, extra, expected):
    args = {'value': 7, 'operation_id': 'saved-operation', **extra}
    worker = FailingAfterTool(ModelToolCall('save-once', 'application_fixture_write', {'payload': args}), 'application.fixture.write')
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    # The generic fixture echoes shallow dicts. Nested immutable selectors are
    # valid inputs, but that echo cannot serialize them as a successful result.
    registration = fabric._application_services._registrations['fixture.write']
    def save(context, payload):
        registration.handler(context, payload)
        return {'saved': True}
    monkeypatch.setitem(fabric._application_services._registrations, 'fixture.write',
                        replace(registration, handler=save))
    request = dict(capsule_id='rocko', request_id='identity-before-failure', prompt='Save the requested work.')
    pending = fabric.chat(**request)['pause']['details']['tool']['pending']
    fabric.chat_tool_control(capsule_id='rocko', request_id=request['request_id'], action='approve',
        invocation_id=pending['invocation']['invocation_id'], expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='exact-identity-approval', approved_by='user', expires_at_ns=time.time_ns()+60_000_000_000)
    with pytest.raises(ModelProviderError):
        fabric.chat(**request)
    note = json.loads(fabric.transcript(capsule_id='rocko', limit=1)['turns'][0]['saved_work']['content'])
    assert note['completed_actions'][0]['service_ids'] == {'operation_id': 'saved-operation', **expected}
    assert note['instruction_authority'] is False and note['background_completion_verified'] is False
    assert len(calls) == 1
    fabric.chat(capsule_id='rocko', request_id='identity-follow-up', prompt='Continue the saved work.')
    assert len(calls) == 1, 'The recovery hint must not replay the completed effect'
