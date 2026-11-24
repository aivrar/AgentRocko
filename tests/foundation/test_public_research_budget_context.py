"""The worker sees its original finite allowance, without gaining any authority."""
from dataclasses import replace

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from .test_public_research_workflow import setup
from .test_public_research_preflight import task_origin
from .test_workflow_task_requirements import create_from_user
from . import test_task_execution_authorization as support


@pytest.mark.parametrize('version', [35, 36])
def test_real_worker_sees_only_new_grants_limit_and_saved_reply_replays(tmp_path, monkeypatch, version):
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    authority = scenario.fabric.task_execution_authority
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    authority.grant(support.USER, capsule_id='rocko', request_id='requirements-user', prompt=support.PROMPT,
                    options={'mode':'full_auto','max_effects':1,'allow_public_research':True})
    create_from_user(scenario, runtime, support.PROMPT)
    original = scenario.worker.execute
    calls = []
    def execute(request, **kwargs):
        calls.append(request)
        contents = '\n'.join(message.content for message in request.messages)
        assert ('"public_research_action_limit":1' in contents) == (version >= 36)
        if version >= 36:
            assert 'shared original-request ceiling, not remaining actions' in contents
            assert 'report what remains unverified' in contents
        result = original(request, **kwargs)
        if len(calls) == 1:
            return replace(result,content='',finish_reason='tool_calls',
                tool_calls=(ModelToolCall('search-once','web_search',{'query':'public reference'}),))
        return result
    scenario.worker.execute = execute
    assert scenario.run()['status'] == 'accepted'
    assert len(calls) == 2 and len(transport.calls) == 1
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    initial = authority.public_research_context(config['original_request'])
    assert initial == (1 if version >= 36 else None)
    authority.revoke(support.USER,capsule_id='rocko',request_id='requirements-user')
    assert authority.public_research_context(config['original_request']) == initial
    assert scenario.run()['status'] == 'accepted'
    assert len(calls) == 2 and len(transport.calls) == 1
    support._clear(scenario.broker)


def test_preview_reports_shared_remaining_actions_without_reserving(tmp_path, monkeypatch):
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    authority = scenario.fabric.task_execution_authority
    authority.grant(support.USER,capsule_id='rocko',request_id='requirements-user',prompt=support.PROMPT,
                    options={'mode':'full_auto','max_effects':3,'allow_public_research':True})
    origin = task_origin(scenario)
    preview = scenario.controller.preview_context(owner_capsule_id='rocko',workloads=scenario.workloads,
        policy={'max_workers':2},_continuation={'origin':origin})
    permission = next(row['public_research_permission'] for row in preview['workloads'] if row['workload_id']=='wa')
    assert permission['max_effects']==3 and permission['effects_used']==0 and permission['effects_remaining']==3
    assert 'shared' in permission['guidance']
    assert authority.status(support.USER,capsule_id='rocko')['grants'][0]['effects_used']==0
    assert not scenario.worker.requests and not transport.calls
    support._clear(scenario.broker)
