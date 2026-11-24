import pytest
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from tests.foundation.test_task_execution_authorization import PROMPT,USER,grant,invocation,task
from tests.foundation.test_workflow_task_requirements import create_from_user
from tests.foundation.test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('version',[53,54])
@pytest.mark.parametrize('tool,action',[('application.vme.audio','dry_run'),('application.vme.projects','list')])
def test_pure_reads_are_prospective_exact_finite_and_revocable(task,monkeypatch,version,tool,action):
    scenario,runtime,authority=task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION',version)
    grant(task,maximum=1)
    create_from_user(scenario,runtime,PROMPT)
    original=scenario.worker.reply
    def worker(document):
        if document['assignment']['workload_id']=='wa':
            call=invocation(scenario,document,action=action,tool=tool)
            approval=authority.authorize(call)
            if version==53:
                assert approval is None
                assert authority.status(USER,capsule_id='rocko')['grants'][0]['effects_used']==0
            else:
                assert approval is not None and authority.authorize(call,previous=approval)==approval
                assert authority.status(USER,capsule_id='rocko')['grants'][0]['effects_used']==1
                with pytest.raises(MediatedToolPermissionDenied,match='limit reached'):
                    authority.authorize(invocation(scenario,document,action=action,tool=tool,nonce='another'))
                authority.revoke(USER,capsule_id='rocko',request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied,match='revoked'):
                    authority.authorize(call,previous=approval)
        return original(document)
    scenario.worker.reply=worker
    assert scenario.run()['status']=='accepted'
    _clear(scenario.broker)


def test_only_existing_pure_projections_are_added():
    from agent_rocko.task_execution_authorization import _ACTIONS_V53,_ACTIONS_V54
    from agent_rocko.mediated_application_services import _read_projections
    projections={x.capability_id:x.allowed_actions for x in _read_projections(85)}
    assert set(_ACTIONS_V54)==set(_ACTIONS_V53)
    for tool,actions in _ACTIONS_V54.items():
        added=actions-_ACTIONS_V53[tool]
        if added:
            assert added<=projections[tool.removeprefix('application.')]
    assert 'remove' not in _ACTIONS_V54['application.vme.projects']
    assert 'stop' not in _ACTIONS_V54['application.vme.audio']


@pytest.mark.parametrize('version', [54,55])
@pytest.mark.parametrize('action', ['history','placement'])
def test_comfy_plan_reads_are_prospective_exact_finite_and_revocable(task, monkeypatch, version, action):
    scenario,runtime,authority=task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION',version)
    grant(task,maximum=1)
    create_from_user(scenario,runtime,PROMPT)
    original=scenario.worker.reply
    def worker(document):
        if document['assignment']['workload_id']=='wa':
            call=invocation(scenario,document,action=action,tool='application.comfy.workflows')
            approval=authority.authorize(call)
            if version==54:
                assert approval is None
                assert authority.status(USER,capsule_id='rocko')['grants'][0]['effects_used']==0
            else:
                assert approval is not None
                assert authority.authorize(call,previous=approval)==approval
                assert authority.status(USER,capsule_id='rocko')['grants'][0]['effects_used']==1
                with pytest.raises(MediatedToolPermissionDenied,match='limit reached'):
                    authority.authorize(invocation(scenario,document,action=action,tool='application.comfy.workflows',nonce='second'))
                authority.revoke(USER,capsule_id='rocko',request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied,match='revoked'):
                    authority.authorize(call,previous=approval)
        return original(document)
    scenario.worker.reply=worker
    assert scenario.run()['status']=='accepted'
    _clear(scenario.broker)


def test_additions_are_only_existing_comfy_history_and_placement_reads():
    from agent_rocko.task_execution_authorization import _ACTIONS_V54,_ACTIONS_V55
    from agent_rocko.mediated_application_services import _read_projections
    assert set(_ACTIONS_V55)==set(_ACTIONS_V54)
    deltas={key:actions-_ACTIONS_V54[key] for key,actions in _ACTIONS_V55.items() if actions-_ACTIONS_V54[key]}
    assert deltas=={'application.comfy.workflows':frozenset({'history','placement'})}
    projection=next(row for row in _read_projections(85) if row.capability_id=='comfy.workflows')
    assert 'history' in projection.allowed_actions
    # Placement is an existing mixed-tool planning action, not an observer
    # addition. Its service/runtime tests assert it does not submit or load.
