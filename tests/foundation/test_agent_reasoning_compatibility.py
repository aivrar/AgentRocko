"""A text-only thinking connection cannot silently become a tool agent."""
from dataclasses import replace
import pytest
from agent_rocko.model_route_selection import require_agent_tool_support
from .test_model_route_switching import setup,choose
from .test_orchestrator_create_model_route import _setup,_invoke,_request


@pytest.mark.parametrize('effort',['low','high','max'])
def test_agent_selection_refuses_before_persisting_or_resolving(tmp_path,effort):
    fabric,a,b,routes=setup(tmp_path)
    routes[0].update(provider_id='deepseek',reasoning_effort=effort)
    retained=fabric._retained_capsule
    fabric._retained_capsule=lambda key:replace(retained(key),capability_ids=('workspaces.read',))
    revision=fabric.agent_graph.snapshot().revision
    with pytest.raises(ValueError,match='agent tools require'):
        choose(fabric,'endpoint:a')
    assert fabric.agent_graph.snapshot().revision==revision
    assert not a.requests and not b.requests


def test_create_tool_agent_refuses_before_graph_write_load_or_inference(tmp_path):
    fabric,registry,context,worker,reviewer,resolver=_setup(tmp_path)
    ref='endpoint:deepseek-thinking'
    resolver.configured_model_routes=lambda:[dict(route_ref=ref,provider_id='deepseek',reasoning_effort='high')]
    request=_request(ref);request['capability_ids']=['workspaces.read']
    result=_invoke(registry,context,request)
    assert result.status==400 and 'agent tools require' in result.error_message
    assert resolver.resolutions==worker.requests==reviewer.requests==[]
    assert all(c.capsule_id!='child' for c in fabric.agent_graph.snapshot().capsules)


def test_off_default_and_text_only_assignments_keep_their_existing_paths():
    for effort in (None,'none'):
        require_agent_tool_support(dict(provider_id='deepseek',reasoning_effort=effort),['workspaces.read'])
    require_agent_tool_support(dict(provider_id='deepseek',reasoning_effort='high'),[])
    require_agent_tool_support(dict(provider_id='other',reasoning_effort='high'),['workspaces.read'])
