"""New lead requests need discovery and evidence, not zero-score filler tools."""
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_model_tools import READ_TOOL_ID
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from tests.foundation.test_leading_tool_schema_page import setup


def page(runner, request, version, **kwargs):
    return runner._turn_catalog(request,request.messages,set(),context_version=version,**kwargs)


def test_simple_conversion_drops_unrelated_fillers_but_keeps_discovery(tmp_path):
    runner,_,request=setup(tmp_path,context=131072,discovery=66)
    request=replace(request,messages=(ModelMessage('user','Convert 45 minutes to seconds.'),))
    old,_,before=page(runner,request,30)
    new,_,after=page(runner,request,31)
    names={tool.name for tool in new}
    assert {'tool_catalog_page','tool_schema'} <= names
    assert 'application_browser_control' not in names
    assert 'application_comfy_manage' not in names
    assert len(new)<len(old) and after['schema_bytes']<min(before['schema_bytes'],16*1024)
    assert after['catalog_tool_count']==before['catalog_tool_count']


@pytest.mark.parametrize('prompt,target',[
    ('Create a Comfy workflow image.','application_comfy_workflows'),
    ('Use application.orchestrators.read','application_orchestrators_read'),
    ('Read workspace files.','application_workspaces_read'),
])
def test_relevant_schema_remains_available_without_changing_definitions(tmp_path,prompt,target):
    runner,_,request=setup(tmp_path,context=131072,discovery=66)
    request=replace(request,messages=(ModelMessage('user',prompt),))
    old={t.name:t for t in page(runner,request,30)[0]}
    new={t.name:t for t in page(runner,request,31)[0]}
    assert target in new and new[target]==old[target]


@pytest.mark.parametrize('reason',['required','recent','self_inspection','promoted','archive'])
def test_nonlexical_required_and_known_tools_still_reach_model(tmp_path,reason):
    runner,_,request=setup(tmp_path,context=131072,discovery=66)
    request=replace(request,messages=(ModelMessage('user','Hello.'),))
    target='application.orchestrators.read'
    preferred=();promoted=set();context_read=False;self_inspection=False
    if reason=='required': runner.required_tool_ids=(target,)
    elif reason=='recent': preferred=(target,)
    elif reason=='self_inspection':
        target='application.implementation.read';self_inspection=True
    elif reason=='promoted': promoted.add(target)
    else: target=READ_TOOL_ID;context_read=True
    _,bindings,_=runner._turn_catalog(request,request.messages,promoted,context_version=31,
        preferred_tool_ids=preferred,context_read=context_read,initial_self_inspection=self_inspection)
    assert target in {b.tool_id for b in bindings.values()}


def test_worker_selection_and_legacy_lead_pages_are_unchanged(tmp_path):
    runner,provider,request=setup(tmp_path,context=32768,discovery=66)
    request=replace(request,messages=(ModelMessage('user','Hello.'),))
    legacy=page(runner,request,30)
    page(runner,request,31)
    assert page(runner,request,30)==legacy
    runner.routing_binding=default_harness_routing_policy().bind(
        'operation.repository-tool.worker',provider.route,core_system_prompt='Core')
    assert page(runner,request,31)==page(runner,request,30)


def test_new_run_saves_policy_and_replays_without_another_call(tmp_path):
    runner,provider,request=setup(tmp_path,context=32768,discovery=66)
    request=replace(request,messages=(ModelMessage('user','Hello.'),))
    first=runner.run(request)
    assert len(provider.requests)==1
    assert {t.name for t in provider.requests[0].tools}=={'tool_catalog_page','tool_schema'}
    replay=runner.run(request)
    assert replay.replayed and replay.final_result==first.final_result
    assert len(provider.requests)==1


def test_hidden_tool_can_be_discovered_and_used_without_extra_permission(tmp_path):
    runner,provider,request=setup(tmp_path,context=32768,discovery=66)
    request=replace(request,messages=(ModelMessage('user','Hello.'),))
    provider.responses=[
        ('',(ModelToolCall('discover','tool_schema',{'tool_id':'repository.file_hash'}),)),
        ('',(ModelToolCall('read','repository_file_hash',{'path':'sample.txt'}),)),
        ('Read the existing fixture.',()),
        ('Read the existing fixture.',()),  # Source337a triage: Source313a asks once more after a turn that only looked things up.
    ]
    result=runner.run(request)
    assert 'repository_file_hash' not in {t.name for t in provider.requests[0].tools}
    assert 'repository_file_hash' in {t.name for t in provider.requests[1].tools}
    assert [r.status for r in result.tool_receipts]==['succeeded','succeeded']
    assert len(provider.requests)==4
