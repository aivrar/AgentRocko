"""Frozen public evidence survives campaign repair and an explicit model fallback."""
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workflow_public_repair_evidence import eligible_saved_repair
from agent_rocko.workflow_public_source_evidence import public_source_evidence
from . import test_task_execution_authorization as permissions
from .test_public_research_workflow import setup
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow import _Adapter, _create_route_bound_capsule
from .test_workflow_campaigns import _decisions


@pytest.mark.parametrize('fallback,grant_limit',[(False,2),(True,2),(False,1)])
def test_frozen_foreign_sources_stay_bound_without_grant_transfer(tmp_path,monkeypatch,fallback,grant_limit):
    s,runtime,transport=setup(tmp_path,monkeypatch)
    for adapter in (s.worker,s.reviewer):
        adapter.native_tool_owner=False
        adapter.host_only_exchange=True
        adapter.context_tokens=32768
    authority=s.fabric.task_execution_authority
    authority.grant(permissions.USER,capsule_id='rocko',request_id='requirements-user',prompt=permissions.PROMPT,
        options={'mode':'full_auto','max_effects':grant_limit,'allow_public_research':True})
    def approve(document):
        return dict(schema_version=2,plan_sha256=document['plan_sha256'],verdict='approved',
            summary='Checked saved source evidence.',
            evidence_sha256=list(dict.fromkeys(row['artifact_sha256'] for row in document['dependencies'])),
            blocking_findings=[],suggested_tasks=[])
    backup=_Adapter('reviewer',lambda doc:json.dumps(approve(doc)))
    backup.route=replace(backup.route,model='research-backup')
    backup.native_tool_owner=False;backup.host_only_exchange=True;backup.context_tokens=32768
    s.resolver.executors['model-route:backup']=backup
    _create_route_bound_capsule(s.fabric,capsule_id='research-backup',capsule_kind='reviewer',model_route_ref='model-route:backup')
    s.resolver.configured_model_routes=lambda:[dict(route_ref=ref,provider_id=adapter.route.provider_id,
        model=adapter.route.model,privacy=adapter.route.privacy,context_tokens=32768,supported_roles=['worker','reviewer'])
        for ref,adapter in s.resolver.executors.items()]
    s.resolver.route_statuses=lambda:[dict(route_ref=ref,published=True,available_capacity=2,active_health=None)
                                    for ref in s.resolver.executors]
    policy=dict(max_workers=2,max_repair_rounds=2,failure_recovery=dict(retry_once=False,
        fallback_capsules={'ra':['research-backup']},minimum_context_tokens=16384,privacy='local_only'))
    create=s.controller.create
    def first_campaign(**kw):
        if '_campaign_binding' not in kw:
            kw['campaign']=dict(campaign_id='campaign-test',expected_version=0,max_versions=2)
        kw['policy']=policy
        return create(**kw)
    with monkeypatch.context() as patch:
        patch.setattr(s.controller,'create',first_campaign)
        origin=create_from_user(s,runtime,permissions.PROMPT)
    s.worker.reply=lambda doc:json.dumps({'worker':'wa','ok':True})
    execute=s.worker.execute
    def worker(request,**kwargs):
        result=execute(request,**kwargs)
        if len(s.worker.requests)==1:
            return replace(result,content='',finish_reason='tool_calls',tool_calls=(
                ModelToolCall('initial-search','web_search',{'query':'public reference','max_results':1}),))
        return result
    s.worker.execute=worker
    first=s.run();assert first['status']=='accepted',first
    receipt=first['outputs']['wa'];first_id=s.workflow_id
    original_bundle=s.reviewer.payloads[0]['dependencies'][0]['public_source_evidence']
    first_events=tuple(s.fabric.event_store.read_stream(s.controller._journal(first_id).stream_id))
    s.workloads=deepcopy(s.workloads)
    next(row for row in s.workloads if row['role']=='reviewer')['prompt']+=' Check one more claim.'
    def reviewer(document):
        if fallback and len(s.reviewer.payloads)==3:
            raise ModelProviderError('output_budget_exhausted','simulated repaired-review failure')
        result=approve(document)
        if len(s.reviewer.payloads)==2 or not fallback and len(s.reviewer.payloads)==3:
            result.update(verdict='rejected',blocking_findings=[dict(workload_id='wa',kind='repairable',detail='Clarify this saved claim.')])
        return json.dumps(result)
    s.reviewer.reply=reviewer
    s.workflow_id='second-research-version'
    s.controller.create(workflow_id=s.workflow_id,owner_capsule_id='rocko',workloads=s.workloads,policy=policy,
        command_id='second-create',_continuation={'origin':origin},campaign=dict(campaign_id='campaign-test',
        expected_version=1,max_versions=2,decisions=_decisions(s),rationale='Recheck the saved claim.'))
    second=s.run()
    if grant_limit==1:
        assert second['status']=='blocked' and second['resource_status']=='clear'
        assert len(s.worker.requests)==2 and len(s.reviewer.payloads)==2 and not backup.requests
        assert len(transport.calls)==1
        assert authority.status(permissions.USER,capsule_id='rocko')['grants'][0]['effects_used']==1
        assert tuple(s.fabric.event_store.read_stream(s.controller._journal(first_id).stream_id))==first_events
        permissions._clear(s.broker)
        return
    if second['status'] != 'accepted':
        failures=[dict(e.payload) for row in second['rounds'] for e in s.fabric.event_store.read_stream(
            s.fabric._operation_authority(row['operation_id']).stream_id) if 'failed' in e.event_type or 'transitioned' in e.event_type]
        pytest.fail(json.dumps({'reason':second['reason'],'failures':failures}))
    assert len(transport.calls)==1 and authority.status(permissions.USER,capsule_id='rocko')['grants'][0]['effects_used']==1
    assert s.reviewer.payloads[1]['dependencies'][0]['public_source_evidence']==original_bundle
    repair_context=s.controller._journal(s.workflow_id).snapshot()['rounds'][1]['context']
    _,direct=public_source_evidence(s.fabric,receipt,workflow_context=repair_context,owner_capsule_id='rocko')
    assert direct==original_bundle
    assert not eligible_saved_repair(s.fabric,repair_context,receipt,'rocko',direct)
    repaired=s.worker.payloads[-1]['previous_own_output']['public_source_evidence']
    assert repaired['sources'][0]['result']==original_bundle['sources'][0]['result']
    last=s.controller._journal(s.workflow_id).snapshot()['rounds'][-1]
    _,reviewed=public_source_evidence(s.fabric,second['outputs']['wa'],
        workflow_context=last['context'],owner_capsule_id='rocko')
    assert reviewed['schema_version']==4
    assert reviewed['prior_evidence'][-1]['provenance']=='referenced_output'
    assert reviewed['prior_evidence'][-1]['evidence']==original_bundle
    from agent_rocko.orchestration_workflow_plan import canonical_bytes
    with monkeypatch.context() as patch:
        patch.setattr('agent_rocko.workflow_public_repair_evidence.EVIDENCE_LIMIT',len(canonical_bytes(reviewed))-1)
        with pytest.raises(ValueError,match='byte bound'):
            public_source_evidence(s.fabric,second['outputs']['wa'],workflow_context=last['context'],owner_capsule_id='rocko')
    plan=s.fabric._operation_plan
    def foreign_owner(operation_id):
        value=plan(operation_id)
        return {**value,'owner_capsule_id':'other'} if operation_id==receipt['operation_id'] else value
    with monkeypatch.context() as patch:
        patch.setattr(s.fabric,'_operation_plan',foreign_owner)
        with pytest.raises(ValueError,match='verification'):
            public_source_evidence(s.fabric,second['outputs']['wa'],workflow_context=last['context'],owner_capsule_id='rocko')
    if not fallback:
        previous=last['context']['prior_outputs']['wa']
        _,prior_bundle=public_source_evidence(s.fabric,previous,workflow_context=last['context'],owner_capsule_id='rocko')
        assert not eligible_saved_repair(s.fabric,last['context'],previous,'rocko',prior_bundle)
    for row in second['rounds'][1:]:
        stream=s.fabric._operation_authority(row['operation_id']).stream_id
        markers=[e.payload for e in s.fabric.event_store.read_stream(stream)
                 if e.event_type=='mediated_model_turn.context_policy' and e.payload['workload_id']=='wa']
        assert all('base_evidence_reply_budget' not in marker for marker in markers)
    if fallback:
        assert s.fabric.operation(last['operation_id'])['outputs']['ra']['capsule_id']=='research-backup'
        assert second['rounds'][-1]['recovery']['decisions'][0]['action']=='fallback'
        assert backup.payloads[-1]['dependencies'][0]['public_source_evidence']==reviewed
    request=s.worker.requests[-1]
    assert any('may come from an earlier workflow' in m.content for m in request.messages)
    assert tuple(s.fabric.event_store.read_stream(s.controller._journal(first_id).stream_id))==first_events
    assert s.run()['status']=='accepted' and len(transport.calls)==1
    permissions._clear(s.broker)
