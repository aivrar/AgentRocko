"""Real recursive mediation, task approval and H2; only provider/HTTP are stand-ins."""
from dataclasses import replace
import json

import pytest

from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.web_search import WebSearchRunner
from . import test_orchestration_workflow as workflows
from . import test_task_execution_authorization as permissions
from . import test_web_search as search
from .test_workflow_task_requirements import create_from_user


def setup(tmp_path, monkeypatch, *, network=True):
    factory=workflows._route_execution_fabric
    def resources(*args, **kwargs):
        capacity=100_000 if network else 0
        zero=ResourceVector(0,0,0,0,0,{})
        kwargs['budget']=ResourceBudget(ResourceVector(2000,2_000_000_000,16,0,0,{},capacity*2,capacity*2),zero,zero)
        kwargs['phase_resources']={phase:ResourceVector(100,10_000_000,1,0,0,{},capacity,capacity)
                                   for phase in ('chat','worker','reviewer')}
        return factory(*args,**kwargs)
    monkeypatch.setattr(workflows,'_route_execution_fabric',resources)
    scenario=workflows._Scenario(tmp_path,mode='approved')
    scenario.workloads=[row for row in scenario.workloads if row['workload_id'] in {'wa','ra'}]
    for row in scenario.workloads:
        if row['role']=='worker':row['routing_phase']='operation.public-research.worker'
    runtime=BoundedWorkflowRuntime(scenario.controller)
    scenario.fabric.task_execution_authority=permissions.TaskExecutionAuthorization(runtime)
    transport=search._Transport(search.RESULTS_HTML)
    runner=WebSearchRunner(scenario.broker,transport=transport)
    scenario.fabric.backend_tool_catalog_provider=lambda:MediatedBackendToolCatalog((runner.binding(),))
    return scenario,runtime,transport


@pytest.mark.parametrize('allowed,revoke_after',[(True,False),(False,False),(True,True)])
def test_real_worker_search_consumes_user_permission_and_never_runs_without_it(tmp_path,monkeypatch,allowed,revoke_after):
    scenario,runtime,transport=setup(tmp_path,monkeypatch)
    authority=scenario.fabric.task_execution_authority
    authority.grant(permissions.USER,capsule_id='rocko',request_id='requirements-user',prompt=permissions.PROMPT,
        options={'mode':'full_auto','max_effects':1,'allow_public_research':allowed})
    if not allowed:
        with pytest.raises(PermissionError,match='Public research'):
            create_from_user(scenario,runtime,permissions.PROMPT)
        assert not scenario.worker.requests and not transport.calls
        permissions._clear(scenario.broker)
        return
    create_from_user(scenario,runtime,permissions.PROMPT)
    original=scenario.worker.execute
    count=0
    def execute(request,**kwargs):
        nonlocal count
        count+=1
        if count==1:
            assert 'web_search' in {tool.name for tool in request.tools}
            result=original(request,**kwargs)
            return replace(result,content='',tool_calls=(ModelToolCall('search-one','web_search',
                {'query':'public reference','max_results':1}),),finish_reason='tool_calls')
        evidence=[message.content for message in request.messages if message.role=='tool']
        assert any('docs.example.org/guide' in content and 'untrusted_external_content' in content for content in evidence)
        return original(request,**kwargs)
    scenario.worker.execute=execute
    if revoke_after:
        authority.revoke(permissions.USER,capsule_id='rocko',request_id='requirements-user')
    result=scenario.run()
    if not revoke_after:
        assert result['status']=='accepted',result
        assert len(transport.calls)==1 and count==2
        assert authority.status(permissions.USER,capsule_id='rocko')['grants'][0]['effects_used']==1
        assert scenario.run()['status']=='accepted' and len(transport.calls)==1
    else:
        assert result['status']=='blocked',result
        assert not transport.calls
    permissions._clear(scenario.broker)


def test_networkless_worker_is_refused_before_any_model_call(tmp_path,monkeypatch):
    scenario,runtime,transport=setup(tmp_path,monkeypatch,network=False)
    with pytest.raises(RuntimeError,match='network send and receive capacity'):
        create_from_user(scenario,runtime,permissions.PROMPT)
    assert not scenario.worker.requests and not transport.calls
    permissions._clear(scenario.broker)
