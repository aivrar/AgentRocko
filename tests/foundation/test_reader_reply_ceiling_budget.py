"""A recalled page must fit the reply ceiling used on its following turn."""
from dataclasses import replace
import pytest
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from .test_context_page_allocation import _setup
from .test_fresh_result_reply_budget import assert_bounded


def test_mixed_archive_pages_fit_the_following_reply_ceiling_and_replay(tmp_path,monkeypatch):
    env,provider,registry,runner,request,effects,reads=_setup(tmp_path,mixed=True,version=35,monkeypatch=monkeypatch)
    request=replace(request,max_output_tokens=3000)
    outcome=runner.run(request)
    assert outcome.tool_call_count==6 and effects==[1,2]
    assert len(provider.requests)==3
    assert_bounded(provider,3000)
    assert runner.run(request).replayed and len(provider.requests)==3 and effects==[1,2]


def test_saved_reader_policy_without_ceiling_flag_keeps_its_original_failure(tmp_path,monkeypatch):
    _,provider,_,runner,request,effects,_=_setup(tmp_path,mixed=True,version=35,monkeypatch=monkeypatch)
    request=replace(request,max_output_tokens=3000)
    append=runner._append
    def old_policy(*args,**kwargs):
        if kwargs.get('event_type')==POLICY_EVENT:
            kwargs['payload'].pop('reader_reply_floor_commit',None)
        return append(*args,**kwargs)
    runner._append=old_policy
    with pytest.raises(ModelProviderError,match='latest exact reader response'):
        runner.run(request)
    assert effects==[1,2] and len(provider.requests)==2


def test_reader_floor_is_restored_after_interruption_without_repeating_effects(tmp_path,monkeypatch):
    from agent_rocko.mediated_tool_execution import MediatedToolExecutor
    from .test_mediated_tool_execution import _turn_runner
    env,provider,registry,runner,request,effects,_=_setup(tmp_path,mixed=True,version=35,monkeypatch=monkeypatch)
    request=replace(request,max_output_tokens=3000)
    execute=MediatedToolExecutor.execute
    interrupted=[]
    class Crash(BaseException):pass
    def stop_once(self,invocation,*args,**kwargs):
        outcome=execute(self,invocation,*args,**kwargs)
        if invocation.tool_id=='context.read_tool_result' and not interrupted:
            interrupted.append(outcome.receipt.terminal_event_hash)
            raise Crash()
        return outcome
    monkeypatch.setattr(MediatedToolExecutor,'execute',stop_once)
    with pytest.raises(Crash):runner.run(request)
    resumed,_=_turn_runner(env,provider,registry)
    result=resumed.run(request)
    assert len(provider.requests)==3 and effects==[1,2]
    assert any(r.terminal_event_hash==interrupted[0] and r.replayed for r in result.tool_receipts)
    assert_bounded(provider,3000)


def test_small_exact_page_keeps_normal_reply_space_without_a_token_counter(tmp_path,monkeypatch):
    import json
    from agent_rocko.mediated_context_rollover import READ_TOOL_NAME
    from agent_rocko.model_tool_contracts import ModelToolCall
    _,provider,_,runner,request,_,_=_setup(tmp_path,version=35,monkeypatch=monkeypatch)
    provider.responses[1]=('',(ModelToolCall('small-page',READ_TOOL_NAME,
        {'result':1,'offset':0,'limit':32}),))
    assert not getattr(provider,'supports_prompt_token_count',False)
    runner.run(replace(request,max_output_tokens=3000))
    final=provider.requests[-1]
    page=next(json.loads(m.content)['result'] for m in final.messages if m.tool_call_id=='small-page')
    assert len(page['text'])==32
    assert final.max_output_tokens==3000  # Enough for the observed 2673-token domain write.
    assert_bounded(provider,3000)


def test_archive_page_allocation_includes_the_new_refusal_warning(tmp_path,monkeypatch):
    from agent_rocko.application_services import ApplicationServiceError
    from agent_rocko.mediated_context_rollover import READ_TOOL_NAME
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_mediated_context_rollover import _call,_registry
    from .test_mediated_tool_execution import _turn_runner
    env,provider,_,_,request,_,_=_setup(tmp_path,version=35,monkeypatch=monkeypatch)
    def handler(_ctx,args):
        if args['value']==1:
            return {'text':'"\\\n?'*7000}
        raise ApplicationServiceError('fixture.denied','Denied',status=403)
    provider.responses=[('',(_call(1),)),
        ('',(_call(2),_call(3),_call(4),ModelToolCall('first-page',READ_TOOL_NAME,
            {'result':1,'offset':0,'limit':8192}))),
        ('',(_call(5),ModelToolCall('warning-page',READ_TOOL_NAME,
            {'result':1,'offset':8192,'limit':8192}))),('Blocked; source remains available.',())]
    runner,_=_turn_runner(env,provider,_registry(handler))
    result=runner.run(replace(request,max_output_tokens=3000))
    assert len(provider.requests)==4
    assert sum(r.status=='failed' for r in result.tool_receipts)==4
    assert 'Host progress check:' in '\n'.join(m.content for m in provider.requests[-1].messages)
    assert_bounded(provider,3000)
