"""Only new own-agent grants cover future selection, under the shared cap."""
from types import SimpleNamespace
from dataclasses import replace
import pytest

from agent_rocko.application_services import ApplicationPrincipal,ApplicationServiceContext
from agent_rocko.model_route_switching import permits_task_selection
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from .test_task_execution_authorization import grant,invocation,USER,PROMPT
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_task_requirements import create_from_user


def team(capsules, routes=()):
    rows = [SimpleNamespace(capsule_id=cid, parent_capsule_id=parent, capsule_kind='worker', model_route_ref=None)
            for cid, parent in capsules]
    return {
        'agent_graph': SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=rows)),
        'model_route_execution_resolver': SimpleNamespace(configured_model_routes=lambda: list(routes)),
        '_retained_capsule': lambda cid: next(row for row in rows if row.capsule_id == cid),
    }


ROUTES = [
    {'route_ref': 'model-route:worker', 'privacy': 'remote_allowed'},
    {'route_ref': 'endpoint:free', 'privacy': 'remote_allowed', 'usage_policy': 'free_tier'},
    {'route_ref': 'endpoint:paid', 'privacy': 'remote_allowed', 'usage_policy': 'metered'},
    {'route_ref': 'endpoint:unknown', 'privacy': 'remote_allowed', 'usage_policy': 'unknown'},
    {'route_ref': 'endpoint:unlabelled', 'privacy': 'remote_allowed'},
    {'route_ref': 'model-route:cli/grok', 'privacy': 'remote_allowed'},
    {'route_ref': 'model-route:local', 'privacy': 'local_only'},
]
SELECT = {'action': 'model_select', 'capsule_id': 'worker', 'model_route_ref': 'endpoint:free',
          'expected_graph_revision': 1, 'expected_capsule_revision': 0, 'observed_at_ns': '1', 'command_id': 'choose'}


def lead_context(name='rocko'):
    return ApplicationServiceContext('select', ApplicationPrincipal.internal('capsule/' + name, ('orchestrators:manage',)))


def test_a_lead_may_move_an_agent_below_it_to_a_free_route():
    fabric = SimpleNamespace(**team([('rocko', None), ('lead', 'rocko'), ('worker', 'lead')], ROUTES))
    origin = {'capsule_id': 'rocko'}
    assert permits_task_selection(fabric, lead_context(), SELECT, origin)
    assert permits_task_selection(fabric, lead_context('lead'), SELECT, origin)


@pytest.mark.parametrize('route', ['endpoint:paid', 'endpoint:unknown', 'endpoint:unlabelled'])
def test_a_hosted_route_not_declared_free_still_asks(route):
    fabric = SimpleNamespace(**team([('rocko', None), ('worker', 'rocko')], ROUTES))
    assert not permits_task_selection(fabric, lead_context(), {**SELECT, 'model_route_ref': route}, {'capsule_id': 'rocko'})


def test_an_own_login_has_no_per_call_bill():
    fabric = SimpleNamespace(**team([('rocko', None), ('worker', 'rocko')], ROUTES))
    assert permits_task_selection(fabric, lead_context(), {**SELECT, 'model_route_ref': 'model-route:cli/grok'}, {'capsule_id': 'rocko'})


def test_an_unknown_route_still_asks():
    fabric = SimpleNamespace(**team([('rocko', None), ('worker', 'rocko')], ROUTES))
    assert not permits_task_selection(fabric, lead_context(), {**SELECT, 'model_route_ref': 'endpoint:gone'}, {'capsule_id': 'rocko'})


def test_local_work_does_not_move_to_a_remote_route():
    rows = team([('rocko', None), ('worker', 'rocko')], ROUTES)
    capsule = rows['agent_graph'].snapshot().capsules[1]
    capsule.model_route_ref = 'model-route:local'
    assert not permits_task_selection(SimpleNamespace(**rows), lead_context(), SELECT, {'capsule_id': 'rocko'})
    assert permits_task_selection(SimpleNamespace(**rows), lead_context(), {**SELECT, 'model_route_ref': 'model-route:local'}, {'capsule_id': 'rocko'})


def test_an_agent_outside_the_team_is_not_moved():
    fabric = SimpleNamespace(**team([('rocko', None), ('other', 'rocko'), ('worker', 'other')], ROUTES))
    assert not permits_task_selection(fabric, lead_context('someone'), SELECT, {'capsule_id': 'rocko'})
    assert not permits_task_selection(fabric, lead_context('other'), {**SELECT, 'capsule_id': 'rocko'}, {'capsule_id': 'rocko'})


def test_future_selection_permission_does_not_change_another_agent_or_admit_other_actions():
    calls=[]
    fabric=SimpleNamespace(require_capsule_permission=lambda **kw:calls.append(kw),**team([('rocko',None)]))
    context=ApplicationServiceContext('select',ApplicationPrincipal.internal('capsule/rocko',('orchestrators:manage',)))
    payload={'action':'model_select','capsule_id':'rocko','model_route_ref':'endpoint:new',
             'expected_graph_revision':1,'expected_capsule_revision':0,'observed_at_ns':'1','command_id':'choose'}
    assert permits_task_selection(fabric,context,payload,{'capsule_id':'rocko'})
    assert not permits_task_selection(fabric,context,{**payload,'capsule_id':'other'},{'capsule_id':'rocko'})
    assert not permits_task_selection(fabric,context,{**payload,'action':'routing_rebind'},{'capsule_id':'rocko'})
    assert not permits_task_selection(fabric,context,{**payload,'load':True},{'capsule_id':'rocko'})
    other=replace(context,principal=ApplicationPrincipal.internal('capsule/child',context.principal.scopes))
    assert not permits_task_selection(fabric,other,payload,{'capsule_id':'rocko'})
    assert len(calls)==1


@pytest.mark.parametrize('version',[48,49])
def test_only_new_grants_reserve_selection_once_and_revocation_remains_enforced(tmp_path,monkeypatch,version):
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION',version)
    scenario=_Scenario(tmp_path,mode='approved')
    runtime=BoundedWorkflowRuntime(scenario.controller)
    authority=TaskExecutionAuthorization(runtime)
    task=scenario,runtime,authority
    grant(task,maximum=1);create_from_user(scenario,runtime,PROMPT)
    checks=[]
    monkeypatch.setattr('agent_rocko.model_route_switching.permits_task_selection',lambda *args:checks.append(True) or True)
    original=scenario.worker.reply
    def worker(document):
        if document['assignment']['workload_id']=='wa':
            current=invocation(scenario,document,tool='application.orchestrators.manage')
            current.arguments={'payload':{'action':'model_select','capsule_id':'rocko','model_route_ref':'endpoint:new',
                'expected_graph_revision':1,'expected_capsule_revision':0,'observed_at_ns':'1','command_id':'select'}}
            approval=authority.authorize(current)
            if version==48:
                assert approval is None and checks==[]
            else:
                assert approval is not None
                assert authority.authorize(current,previous=approval)==approval
                assert authority.status(USER,capsule_id='rocko')['grants'][0]['effects_used']==1
                authority.revoke(USER,capsule_id='rocko',request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied,match='revoked'):
                    authority.authorize(current,previous=approval)
        return original(document)
    scenario.worker.reply=worker
    try:assert scenario.run()['status']=='accepted'
    finally:_clear(scenario.broker)
