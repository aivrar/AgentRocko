from dataclasses import replace
import json

import pytest

from agent_rocko.model_provider import ModelProviderError, ModelUsage
from .test_fresh_result_reply_budget import setup


def capture(runner,monkeypatch):
    rows=[]
    original=runner._emit
    def emit(**kwargs):
        rows.append(kwargs)
        return original(**kwargs)
    monkeypatch.setattr(runner,'_emit',emit)
    return rows


def test_every_inner_turn_uses_its_actual_reduced_allowance_and_warns_once(tmp_path,monkeypatch):
    _,_,provider,runner,request,effects,_=setup(tmp_path)
    rows=capture(runner,monkeypatch)
    original=provider.execute
    def execute(sent,**kwargs):
        return replace(original(sent,**kwargs),usage=ModelUsage(0,sent.max_output_tokens,sent.max_output_tokens))
    monkeypatch.setattr(provider,'execute',execute)
    progress=[]
    outcome=runner.run(request,on_stream_event=progress.append)
    warnings=[r for r in rows if r['event_type']=='harness.model_tools.reply_budget.near_limit']
    assert len(warnings)==2 and effects==[1,2] and len(provider.requests)==2
    assert provider.requests[-1].max_output_tokens<request.max_output_tokens
    for warning,sent in zip(warnings,provider.requests):
        assert warning['details']['turn_allowance_tokens']==sent.max_output_tokens
        assert warning['details']['reported_completion_tokens']==sent.max_output_tokens
        assert warning['details']['allowance_scope']=='inner_provider_turn'
        assert warning['details']['automatic_limit_change'] is False
    completed=[e.activity for e in progress if e.event_type=='activity.progress'
               and e.activity.get('kind')=='model' and e.activity.get('status')=='completed']
    assert len(completed)==2 and all('turn allowance' in e['label'] for e in completed)
    assert json.loads(completed[-1]['detail'])['reply_budget']['turn_allowance_tokens']==provider.requests[-1].max_output_tokens
    assert runner.run(request).replayed and len(provider.requests)==2 and effects==[1,2]
    assert len([r for r in rows if r['event_type']=='harness.model_tools.reply_budget.near_limit'])==2
    assert outcome.turn_count==2


def test_truncated_inner_turn_warns_before_refusal_and_executes_no_tool(tmp_path,monkeypatch):
    _,_,provider,runner,request,effects,_=setup(tmp_path)
    rows=capture(runner,monkeypatch)
    original=provider.execute
    def execute(sent,**kwargs):
        return replace(original(sent,**kwargs),finish_reason='length',usage=None)
    monkeypatch.setattr(provider,'execute',execute)
    with pytest.raises(ModelProviderError) as failed:
        runner.run(request)
    assert failed.value.code=='output_budget_exhausted' and effects==[] and len(provider.requests)==1
    warnings=[r for r in rows if r['event_type']=='harness.model_tools.reply_budget.near_limit']
    assert len(warnings)==1 and warnings[0]['details']['response_truncated'] is True
    assert warnings[0]['details']['reported_completion_tokens'] is None
    assert warnings[0]['details']['turn_allowance_tokens']==provider.requests[0].max_output_tokens
    assert [r['event_type'] for r in rows].index('harness.model_tools.provider.completed') < rows.index(warnings[0])
