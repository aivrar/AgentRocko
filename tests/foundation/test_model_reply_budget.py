from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.model_reply_budget import reply_budget_warning
from agent_rocko.model_provider import ModelUsage
from .test_model_harness_runtime import _runtime, _session


@pytest.mark.parametrize('used,finish,warning',[(None,'stop',False),(0,'stop',False),
    (899,'stop',False),(900,'stop',True),(1000,'stop',True),(1200,'stop',True),(None,'length',True)])
def test_budget_warning_uses_reported_usage_and_requested_target_only(used,finish,warning):
    request=SimpleNamespace(max_output_tokens=1000)
    result=SimpleNamespace(finish_reason=finish,usage=None if used is None else SimpleNamespace(completion_tokens=used))
    value=reply_budget_warning(request,result)
    assert (value is not None)==warning
    if warning:
        assert value['reported_completion_tokens']==used
        assert value['reported_headroom_tokens']==(None if used is None else max(0,1000-used))
        assert value['automatic_limit_change'] is False
        assert value['budget_semantics']=='requested_target_not_a_verified_provider_limit'
    assert request.max_output_tokens==1000


def test_actual_runtime_warns_before_a_followup_without_changing_request_or_answer(tmp_path,monkeypatch):
    runtime,worker,_=_runtime(tmp_path,['short answer'])
    runtime.chat_max_output_tokens=1024
    events=[]
    original_emit=runtime.debug_log.emit
    def emit(**kwargs):
        events.append(kwargs)
        return original_emit(**kwargs)
    monkeypatch.setattr(runtime.debug_log,'emit',emit)
    original=worker.execute
    def execute(*args,**kwargs):
        return replace(original(*args,**kwargs),usage=ModelUsage(10,1000,1010))
    monkeypatch.setattr(worker,'execute',execute)
    progress=[]
    result=runtime.chat(_session(),request_id='near-reply',prompt='bounded task',on_stream_event=progress.append)
    completed=[event.activity for event in progress if event.event_type=='activity.progress'
               and event.activity.get('kind')=='model' and event.activity.get('status')=='completed']
    assert len(completed)==1
    assert '1000 / 1024' in completed[0]['label'] and 'requested target' in completed[0]['label']
    assert 'automatic_limit_change' in completed[0]['detail']
    warnings=[e for e in events if e['event_type']=='harness.model.reply_budget.near_limit']
    assert len(warnings)==1 and warnings[0]['details']['reported_completion_tokens']==1000
    assert warnings[0]['details']['requested_output_tokens']==1024
    assert warnings[0]['details']['automatic_limit_change'] is False
    assert result.status=='completed' and result.result.content=='short answer'
    assert worker.requests[0].max_output_tokens==1024
    assert runtime.chat(_session(),request_id='near-reply',prompt='bounded task').replayed
    assert len([e for e in events if e['event_type']=='harness.model.reply_budget.near_limit'])==1
