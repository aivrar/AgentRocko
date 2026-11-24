"""Scoped repair evidence without extra citations, authority or legacy changes."""
from copy import deepcopy
import hashlib
import itertools
import json
from pathlib import Path

import pytest

from agent_rocko.contract_spine.retained_agent import AgentMailboxMessage
from agent_rocko.orchestration_review import parse_workflow_review
from agent_rocko.orchestration_workflow_plan import canonical_bytes, evidence_prompt, make_context
from agent_rocko.workflow_review_history import verify_prior_outputs
from .test_orchestration_workflow_plan import plan, finding, receipt
from .test_orchestration_workflow import _Scenario


def _ref(body, media_type='text/plain; charset=utf-8'):
    raw=body.encode()
    digest=hashlib.sha256(raw).hexdigest()
    return dict(artifact_id='sha256:'+digest,sha256=digest,size_bytes=len(raw),
                relative_path=f'blobs/sha256/{digest[:2]}/{digest}',media_type=media_type)


def _legacy_inputs():
    text='The original bounded task.'
    task=dict(origin=dict(kind='user_message',stream_id='owner',event_id='event-task',
                          event_hash='a'*64,capsule_id='rocko'),artifact=_ref(text))
    message=AgentMailboxMessage(1,'mail-one','sender','rocko','assignment','private',
                                 'queued',1,1,None,{'text':'Captured input'}).as_dict()
    inbox=dict(index=1,message=message,message_sha256=hashlib.sha256(canonical_bytes(message)).hexdigest(),selected_at_ns=2)
    selected=dict(project={'name':'Example'},revision=1,change_token='token-1')
    body=json.dumps(dict(ok=True,status=200,capability_id='vme.projects',result=dict(project={'clips':[]},revision=1,change_token='token-1')))
    event=dict(stream_id='owner',event_id='event-read',event_hash='b'*64)
    project=dict(selection=selected,owner_capsule_id='rocko',operation_id='read-project',
                 workload_id='lead',prepared=event,succeeded={**event,'event_id':'event-result'},
                 artifact=_ref(body,'application/vnd.agent-rocko.mediated-tool-result+json'))
    bodies={task['artifact']['sha256']:text,project['artifact']['sha256']:body}
    for flags in itertools.product((False,True),repeat=3):
        kwargs={key:value for key,value,flag in zip(('original_request','inbox_input','project_evidence'),(task,inbox,project),flags) if flag}
        yield ''.join(map(lambda x:str(int(x)),flags)),kwargs,bodies


def _legacy_fingerprints():
    rows=[]
    for label,kwargs,bodies in _legacy_inputs():
        context=make_context('flow',1,plan(),{'a':receipt('old'),'b':receipt('frozen')},[finding()],**kwargs)
        def read(ref):
            return ref['ref'] if 'ref' in ref else bodies[ref['sha256']]
        for spec in (plan()[0],plan()[2]):
            prompt,hashes=evidence_prompt(spec,{'a':receipt('new')},context,read_artifact=read)
            rows.append(dict(case=label,role=spec['role'],context_sha256=context['plan_sha256'],
                             prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),citations=hashes))
    return rows


def test_all_legacy_optional_context_combinations_are_byte_identical():
    path=Path(__file__).with_name('workflow_review_history_legacy.json')
    assert _legacy_fingerprints()==json.loads(path.read_bytes())


def _prior(wid='a',body='old'):
    return dict(receipt(body),operation_id='source-old-round',workload_id=wid,
                capsule_id='capsule-'+wid,role='worker',attempt=1)


def test_new_reviewer_sees_only_dependency_history_and_current_citations():
    original=plan()
    prior={'a':_prior(),'b':_prior('b','other old')}
    context=make_context('flow',3,original,prior,[finding(),finding('b')],context_version=5)
    reads=[]
    def read(ref):
        reads.append(ref['ref'])
        return ref['ref']
    prompt,hashes=evidence_prompt(original[3],{'a':receipt('current')},context,read_artifact=read)
    payload=json.loads(prompt.splitlines()[-1])
    history=payload['repair_history']
    assert history['blocking_findings']==[finding()]
    assert history['prior_output_references']==[dict(workload_id='a',source_operation_id='source-old-round',
        capsule_id='capsule-a',attempt=1,artifact_sha256=prior['a']['artifact']['sha256'])]
    assert reads==['current'] and hashes==[receipt('current')['artifact']['sha256']]
    assert 'round_index' not in history['prior_output_references'][0]
    review=dict(schema_version=2,plan_sha256=context['plan_sha256'],verdict='approved',summary='Current evidence checked.',
                evidence_sha256=hashes,blocking_findings=[],suggested_tasks=[])
    assert parse_workflow_review(json.dumps(review),hashes,plan_sha256=context['plan_sha256'],worker_ids=['a'])['verdict']=='approved'
    review['evidence_sha256']=hashes+[prior['a']['artifact']['sha256']]
    with pytest.raises(ValueError):
        parse_workflow_review(json.dumps(review),hashes,plan_sha256=context['plan_sha256'],worker_ids=['a'])


@pytest.mark.parametrize('change',[{'workload_id':'foreign'},{'role':'reviewer'},{'attempt':True},{'operation_id':'not allowed'}])
def test_new_history_refuses_malformed_identity_before_evidence_reads(change):
    with pytest.raises(ValueError):
        make_context('flow',1,plan(),{'a':{**_prior(),**change}},[finding()],context_version=5)


def test_history_stays_inside_the_aggregate_prompt_limit():
    context=make_context('flow',1,plan(),{'a':_prior()},[finding()],context_version=5)
    with pytest.raises(ValueError,match='byte bound'):
        evidence_prompt(plan()[2],{'a':receipt('a'),'b':receipt('b')},context,read_artifact=lambda _: 'x'*131072)


def test_durable_repair_scopes_history_and_exact_create_replay(tmp_path):
    scenario=_Scenario(tmp_path)
    scenario.create()
    first=scenario.controller._journal(scenario.workflow_id).snapshot()
    from agent_rocko.orchestration_workflow import CURRENT_WORKFLOW_CONTEXT_VERSION
    assert first['config']['context_version'] == CURRENT_WORKFLOW_CONTEXT_VERSION
    result=scenario.run()
    assert result['status']=='accepted'
    scenario.create()
    assert scenario.controller._journal(scenario.workflow_id).snapshot()['config']==first['config']
    repaired=[p for p in scenario.reviewer.payloads if p['round_index']==1]
    assert len(repaired)==1
    history=repaired[0]['repair_history']
    assert [r['workload_id'] for r in history['prior_output_references']]==['wa']
    assert history['prior_output_references'][0]['source_operation_id']==result['rounds'][0]['operation_id']
    context=scenario.controller._journal(scenario.workflow_id).snapshot()['rounds'][1]['context']
    verify_prior_outputs(scenario.fabric,context,'rocko')
    with pytest.raises(ValueError,match='another owner'):
        verify_prior_outputs(scenario.fabric,context,'other-owner')
    altered=deepcopy(context)
    altered['prior_outputs']['wa']['attempt']+=1
    with pytest.raises(ValueError,match='recorded completed attempt'):
        verify_prior_outputs(scenario.fabric,altered,'rocko')


def test_old_created_workflow_retains_old_context_on_resume_and_repeat(tmp_path,monkeypatch):
    # Recreate the actual prior configuration rather than rewriting a saved journal.
    scenario=_Scenario(tmp_path)
    journal=scenario.controller._journal(scenario.workflow_id)
    create=journal.create
    def legacy_create(config,**kwargs):
        return create({k:v for k,v in config.items() if k!='context_version'},**kwargs)
    monkeypatch.setattr(journal,'create',legacy_create)
    ordinary_journal=scenario.controller._journal
    monkeypatch.setattr(scenario.controller,'_journal',lambda wid: journal if wid==scenario.workflow_id else ordinary_journal(wid))
    scenario.create()
    monkeypatch.setattr(journal,'create',create)
    scenario.create()
    result=scenario.run()
    assert result['status']=='accepted'
    assert 'context_version' not in journal.snapshot()['config']
    assert all(row['context']['schema_version']==1 for row in journal.snapshot()['rounds'])
    assert all('repair_history' not in payload for payload in scenario.reviewer.payloads)


@pytest.mark.parametrize('label,kwargs,bodies',list(_legacy_inputs()))
def test_new_context_retains_original_inbox_project_and_current_citations(label,kwargs,bodies):
    context=make_context('flow',1,plan(),{'a':_prior()},[finding()],context_version=5,**kwargs)
    def read(ref):
        return ref['ref'] if 'ref' in ref else bodies[ref['sha256']]
    prompt,hashes=evidence_prompt(plan()[3],{'a':receipt('current')},context,read_artifact=read)
    payload=json.loads(prompt.splitlines()[-1])
    assert context['schema_version']==5
    for key in ('original_request','inbox_input'):
        assert (key in payload)==(key in kwargs),label
    assert ('native_project' in payload)==('project_evidence' in kwargs),label
    expected=[receipt('current')['artifact']['sha256']]
    if 'project_evidence' in kwargs:
        expected.append(kwargs['project_evidence']['artifact']['sha256'])
    assert hashes==expected
