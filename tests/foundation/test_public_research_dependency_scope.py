"""Synthesis gets bounded worker outputs; independent review gets direct sources."""
import hashlib
import json

import pytest

from agent_rocko.orchestration_workflow import CURRENT_WORKFLOW_CONTEXT_VERSION
from agent_rocko.orchestration_workflow_plan import make_context,evidence_prompt
from .test_orchestration_workflow_plan import spec,receipt,finding


@pytest.mark.parametrize('version',[9,10,None])
@pytest.mark.parametrize('round_index',[0,1])
def test_dependent_worker_does_not_silently_inherit_full_pages(version,round_index):
    current=version is None;version=version or CURRENT_WORKFLOW_CONTEXT_VERSION
    research=spec('research');research['routing_phase']='operation.public-research.worker'
    synthesis=spec('synthesis',['research'])
    reviewer=spec('review',['research','synthesis'],'reviewer')
    workloads=[research,synthesis,reviewer]
    def output(wid,body):
        return dict(receipt(body),operation_id='previous',workload_id=wid,capsule_id='capsule-'+wid,role='worker',attempt=1)
    outputs={wid:output(wid,'Short output from '+wid) for wid in ('research','synthesis')}
    context=make_context('research-to-synthesis',round_index,workloads,outputs if round_index else {},
        [finding('research')] if round_index else [],context_version=version)
    exact='Official source '+ 'x'*50766
    bundle=dict(sources=[dict(tool_id='web.read_page',tool_version='1.0.0',status='succeeded',error_code=None,
        result=dict(text=exact,text_sha256=hashlib.sha256(exact.encode()).hexdigest(),truncated=False))])
    def prompt(assignment):
        calls=[]
        def sources(row,**kw):calls.append(row['workload_id']);return 'a'*64,bundle
        text,hashes=evidence_prompt(assignment,outputs,context,read_artifact=lambda ref:ref['ref'],read_public_sources=sources,
            read_observations=lambda row,**_:(row['artifact']['sha256'],{}))  # tfix1: context 17+ reviews
        document=json.loads(text[text.index('{"assignment"'):])
        return text,document,hashes,calls
    text,body,hashes,calls=prompt(synthesis)
    assert ('public_source_evidence' in body['dependencies'][0]) is not current
    if current:
        assert calls==[] and exact not in text and len(text.encode())<8000
        assert hashes==[outputs['research']['artifact']['sha256']]
    else:
        assert calls==['research'] and exact in text and hashes==['a'*64]
    _,body,hashes,calls=prompt(reviewer)
    assert body['dependencies'][0]['public_source_evidence']==bundle
    assert 'a'*64 in hashes and calls==['research']
    if round_index:
        _,body,_,calls=prompt(research)
        assert body['previous_own_output']['public_source_evidence']['sources'][0]['result']['text']==exact
        assert calls==['research']
