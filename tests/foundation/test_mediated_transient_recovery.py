"""One durable model-exchange retry, never replaying completed host actions."""
import pytest
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment,_fixture_registry,_ScriptedProvider,_turn_runner

def request():
    return ModelRequest('transient-recovery',(ModelMessage('user','Read once and report.'),),max_output_tokens=512,stream=False)

def test_transient_exchange_retries_once_without_repeating_saved_tool(tmp_path):
    env,calls=_environment(tmp_path),[]
    registry=_fixture_registry(lambda _context,args:calls.append(args['value']) or {'value':args['value']})
    provider=_ScriptedProvider(env.binding.route,[
        ('',(ModelToolCall('read-once','fixture_operation',{'value':7}),)),
        ModelProviderError('provider_server_error','private provider prose'),('Saved result:7.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,registry,max_turns=4)
    events=[]
    result=runner.run(request(),on_stream_event=events.append)
    assert result.final_result.content=='Saved result:7.' and calls==[7]
    assert len(provider.requests)==3
    assert any(e.activity and e.activity['activity_id']=='provider-retry-2' for e in events)
    restarted,_=_turn_runner(env,provider,registry,max_turns=4)
    assert restarted.run(request()).final_result==result.final_result
    assert len(provider.requests)==3 and calls==[7]

def test_transient_allowance_cannot_reset_after_restart(tmp_path):
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[ModelProviderError('provider_server_error','busy')]*2)
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    for _ in range(2):
        runner,_=_turn_runner(env,provider,max_turns=5)
        with pytest.raises(ModelProviderError):runner.run(request())
    assert len(provider.requests)==2

def test_one_cli_exit_retries_without_repeating_a_saved_tool(tmp_path):
    env,calls=_environment(tmp_path),[]
    registry=_fixture_registry(lambda _context,args:calls.append(args['value']) or {'value':args['value']})
    provider=_ScriptedProvider(env.binding.route,[
        ('',(ModelToolCall('read-once','fixture_operation',{'value':7}),)),
        ModelProviderError('cli_exit_error','native CLI exited unsuccessfully',process_returncode=1),('Saved result:7.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,registry,max_turns=4)
    assert runner.run(request()).final_result.content=='Saved result:7.'
    assert len(provider.requests)==3 and calls==[7]


@pytest.mark.parametrize('code',['provider_unavailable','provider_cancelled'])
def test_a_reported_outage_or_a_stray_cancel_retries_once(tmp_path,code):
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[ModelProviderError(code,'stopped'),('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=4)
    assert runner.run(request()).final_result.content=='Done.' and len(provider.requests)==2


def test_a_cancel_the_cli_reports_in_its_stream_retries_once_and_a_real_cancel_does_not(tmp_path):
    from agent_rocko.model_provider import ModelExecutionCancelled
    from agent_rocko.native_cli_provider import _NativeCliTerminalFailure
    env=_environment(tmp_path/'reported')
    provider=_ScriptedProvider(env.binding.route,[_NativeCliTerminalFailure('provider_cancelled','Grok CLI reported a terminal cancelled'),('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=4)
    assert runner.run(request()).final_result.content=='Done.' and len(provider.requests)==2
    env=_environment(tmp_path/'person')
    provider=_ScriptedProvider(env.binding.route,[ModelExecutionCancelled(cancellation_reason='cancelled'),('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=4)
    with pytest.raises(Exception):
        runner.run(request())
    assert len(provider.requests)==1


def test_a_real_grok_process_that_reports_cancelled_is_replayed_once_and_finishes(tmp_path, monkeypatch):
    import sys
    from dataclasses import replace
    from agent_rocko.native_cli_provider import GrokCliModelAdapter
    env=_environment(tmp_path)
    marker=tmp_path/'first-call-done'
    answer='{"type":"assistant","content":"Done.","calls":[]}'
    program=("import json, pathlib\n"
             f"marker=pathlib.Path({str(marker)!r})\n"
             "if not marker.exists():\n"
             "    marker.write_text('x')\n"
             "    print(json.dumps({'type':'end','stopReason':'cancelled'}),flush=True)\n"
             "else:\n"
             f"    print(json.dumps({{'type':'text','data':{answer!r}}}),flush=True)\n"
             "    print(json.dumps({'type':'end','stopReason':'end_turn'}),flush=True)\n")
    adapter=GrokCliModelAdapter(executable=sys.executable,workspace_root=tmp_path,scratch_root=tmp_path,timeout_seconds=30)
    monkeypatch.setattr(adapter,'_command',lambda *_:[sys.executable,'-c',program])
    route=env.binding.route
    class RealChild:
        native_tool_owner=False
        host_only_exchange=True
        def __init__(self):
            self.route,self.requests=route,[]
        def execute(self,request,*,cancellation=None,on_stream_event=None):
            self.requests.append(request)
            result=adapter.execute(request,cancellation=cancellation,on_stream_event=on_stream_event)
            # The child really ran; only the route labels are the test binding's.
            return replace(result,provider_id=route.provider_id,endpoint_origin=route.endpoint_origin,
                           requested_model=route.model,observed_model=route.model,privacy=route.privacy)
    provider=RealChild()
    runner,_=_turn_runner(env,provider,_fixture_registry(lambda _context,args:{'value':args['value']}),max_turns=4)
    assert runner.run(request()).final_result.content=='Done.'
    assert len(provider.requests)==2 and marker.exists()


@pytest.mark.parametrize('reason',['no_start','gone_quiet'])
def test_a_call_the_watcher_stopped_retries_once(tmp_path,reason):
    env=_environment(tmp_path)
    error=ModelProviderError('timeout','stopped')
    error.watch_reason=reason
    provider=_ScriptedProvider(env.binding.route,[error,('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=4)
    assert runner.run(request()).final_result.content=='Done.' and len(provider.requests)==2


def test_after_a_stray_cancel_the_retry_says_to_use_host_tools_only(tmp_path):
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[ModelProviderError('provider_cancelled','stopped'),('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=4)
    runner.run(request())
    sent=' '.join(message.content for message in provider.requests[1].messages)
    first=' '.join(message.content for message in provider.requests[0].messages)
    assert 'run nothing yourself' in sent and 'run nothing yourself' not in first


def test_other_retries_do_not_carry_that_line(tmp_path):
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[ModelProviderError('provider_unavailable','stopped'),('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=4)
    runner.run(request())
    assert 'run nothing yourself' not in ' '.join(message.content for message in provider.requests[1].messages)


def test_a_second_cli_exit_ends_the_turn(tmp_path):
    env=_environment(tmp_path)
    error=ModelProviderError('cli_exit_error','native CLI exited unsuccessfully',process_returncode=1)
    provider=_ScriptedProvider(env.binding.route,[error,error])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=5)
    with pytest.raises(ModelProviderError):runner.run(request())
    assert len(provider.requests)==2


def judge_off(monkeypatch):
    # Source337a: these check the wait-in-line count and the retry allowance on their own. With the unreliable-route
    # judge on, a scripted route failing twice before any work is left at its second failure
    # (test_route_unreliable_left.py).
    monkeypatch.setenv('AR_HARNESS_UNRELIABLE_LOST_PERCENT','0')


def rate_limit():
    return ModelProviderError('upstream_status','provider returned HTTP 429',status_code=429)


@pytest.mark.parametrize('failure',[rate_limit(),ModelProviderError('provider_server_error','busy')])
def test_a_free_route_gets_no_retry_and_no_wait_so_a_backup_can_start(tmp_path,failure):
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[failure,('Never reached.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    provider.retries_allowed=False
    runner,_=_turn_runner(env,provider,max_turns=4)
    with pytest.raises(ModelProviderError):runner.run(request())
    assert len(provider.requests)==1


def test_the_pool_and_its_wrapper_say_which_routes_may_retry():
    from types import SimpleNamespace
    from agent_rocko.endpoint_model_pool import _PoolExecutor
    from agent_rocko.model_route_execution import _ExternalModelExecutor
    def adapter(**options):
        return SimpleNamespace(route=SimpleNamespace(),context_tokens=1024,**options)
    free=_PoolExecutor(adapter(max_rate_limit_retries=0),1)
    paid=_PoolExecutor(adapter(max_rate_limit_retries=2),1)
    assert free.retries_allowed is False and paid.retries_allowed is True
    assert _ExternalModelExecutor(free).retries_allowed is False and _ExternalModelExecutor(paid).retries_allowed is True
    assert _ExternalModelExecutor(SimpleNamespace(route=SimpleNamespace())).retries_allowed is True


def test_a_rate_limit_gets_back_in_line_without_repeating_a_saved_tool(tmp_path):
    env,calls=_environment(tmp_path),[]
    registry=_fixture_registry(lambda _context,args:calls.append(args['value']) or {'value':args['value']})
    provider=_ScriptedProvider(env.binding.route,[
        ('',(ModelToolCall('read-once','fixture_operation',{'value':7}),)),rate_limit(),('Saved result:7.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,registry,max_turns=4)
    events=[]
    assert runner.run(request(),on_stream_event=events.append).final_result.content=='Saved result:7.'
    assert len(provider.requests)==3 and calls==[7]
    assert any(e.activity and e.activity.get('label')=='Rate limited; waiting in line' for e in events)


def test_a_rate_limit_spends_none_of_the_retry_allowance(tmp_path,monkeypatch):
    judge_off(monkeypatch)
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[rate_limit(),ModelProviderError('provider_server_error','busy'),('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=5)
    assert runner.run(request()).final_result.content=='Done.' and len(provider.requests)==3


def test_a_rate_limit_still_waits_after_the_retry_is_spent(tmp_path,monkeypatch):
    judge_off(monkeypatch)
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[ModelProviderError('provider_server_error','busy'),rate_limit(),('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=5)
    assert runner.run(request()).final_result.content=='Done.' and len(provider.requests)==3


def test_rate_limits_in_a_row_end_so_a_backup_can_take_over(tmp_path,monkeypatch):
    judge_off(monkeypatch)
    from agent_rocko.mediated_model_tools import MAX_RATE_LIMIT_WAITS
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[rate_limit()]*(MAX_RATE_LIMIT_WAITS+1))
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=12)
    with pytest.raises(ModelProviderError):runner.run(request())
    assert len(provider.requests)==MAX_RATE_LIMIT_WAITS+1


def test_a_good_answer_starts_the_count_again(tmp_path,monkeypatch):
    judge_off(monkeypatch)
    from agent_rocko.mediated_model_tools import MAX_RATE_LIMIT_WAITS
    env,calls=_environment(tmp_path),[]
    registry=_fixture_registry(lambda _context,args:calls.append(args['value']) or {'value':args['value']})
    provider=_ScriptedProvider(env.binding.route,[*[rate_limit()]*MAX_RATE_LIMIT_WAITS,
        ('',(ModelToolCall('read-once','fixture_operation',{'value':7}),)),*[rate_limit()]*MAX_RATE_LIMIT_WAITS,('Done.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,registry,max_turns=12)
    assert runner.run(request()).final_result.content=='Done.' and calls==[7]


def test_a_bound_grok_or_codex_turn_is_host_only():
    import threading
    from types import SimpleNamespace
    from agent_rocko.gateway_cli_routes import _CliExecutor
    from agent_rocko.native_cli_provider import CodexCliModelAdapter,GrokCliModelAdapter
    from agent_rocko.route_call_line import RouteCallLine
    grok=GrokCliModelAdapter.__new__(GrokCliModelAdapter)
    assert grok.host_only_exchange is False
    row={'id':'cli-test','transport':'grok_cli','profile':'test','capacity':1,'context_tokens':32768,'timeout_seconds':180}
    owner=SimpleNamespace(_lock=threading.Lock(),_stop=threading.Event(),_rows=[row],_active={},line=RouteCallLine())
    grok=GrokCliModelAdapter.__new__(GrokCliModelAdapter)
    grok.route=SimpleNamespace(provider_id='xai.grok-cli')
    assert _CliExecutor(owner,row,grok.bind_mediated(),('grok_cli','test')).host_only_exchange is True
    codex=CodexCliModelAdapter.__new__(CodexCliModelAdapter)
    assert codex.host_only_exchange is False
    assert codex.bind_mediated().host_only_exchange is True  # Read-only sandbox, its own tools off (Source118).


def test_only_a_cli_that_does_not_own_its_tools_is_bound():
    from agent_rocko.mediated_model_tools import mediated_provider
    from agent_rocko.native_cli_provider import GrokCliModelAdapter
    grok=GrokCliModelAdapter.__new__(GrokCliModelAdapter)
    assert mediated_provider(grok).host_only_exchange is True and grok.host_only_exchange is False
    grok.native_tool_owner=True
    assert mediated_provider(grok) is grok


@pytest.mark.parametrize('owner,code,status',[
    (True,'provider_server_error',None),(None,'provider_server_error',None),
    (False,'provider_account_unavailable',None),(False,'provider_failed',None),
    (False,'cancelled',None),(False,'upstream_status',401),(True,'upstream_status',429),(None,'upstream_status',429),(False,'timeout',None)])
def test_unproven_owner_and_nontransient_failures_do_not_retry(tmp_path,owner,code,status):
    env=_environment(tmp_path)
    error=ModelProviderError(code,'private',status_code=status)
    provider=_ScriptedProvider(env.binding.route,[error])
    if owner is not None:
        provider.native_tool_owner=owner
        provider.host_only_exchange=True
    runner,_=_turn_runner(env,provider,max_turns=5)
    with pytest.raises(ModelProviderError):runner.run(request())
    assert len(provider.requests)==1


@pytest.mark.parametrize('transport',['grok_cli','codex_cli'])
def test_cli_wrapper_does_not_invent_host_only_guarantee(tmp_path,transport):
    import threading
    from types import SimpleNamespace
    from agent_rocko.gateway_cli_routes import _CliExecutor
    from agent_rocko.route_call_line import RouteCallLine
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[ModelProviderError('provider_server_error','busy')])
    provider.native_tool_owner=False
    row={'id':'cli-test','transport':transport,'profile':'test','capacity':1,'context_tokens':32768,'timeout_seconds':180}
    owner=SimpleNamespace(_lock=threading.Lock(),_stop=threading.Event(),_rows=[row],_active={},line=RouteCallLine())
    wrapped=_CliExecutor(owner,row,provider,(transport,'test'))
    assert wrapped.host_only_exchange is False
    runner,_=_turn_runner(env,wrapped,max_turns=4)
    with pytest.raises(ModelProviderError):runner.run(request())
    assert len(provider.requests)==1


def test_streamed_partial_answer_is_not_concatenated_with_a_retry(tmp_path):
    from agent_rocko.model_provider import ModelStreamEvent
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[])
    provider.native_tool_owner=False
    provider.host_only_exchange=True
    def fail(request,*,on_stream_event=None,**_kwargs):
        provider.requests.append(request)
        on_stream_event(ModelStreamEvent(1,'content.delta',delta='An incomplete answer'))
        raise ModelProviderError('provider_server_error','busy')
    provider.execute=fail
    runner,_=_turn_runner(env,provider,max_turns=4)
    events=[]
    with pytest.raises(ModelProviderError):runner.run(request(),on_stream_event=events.append)
    restarted,_=_turn_runner(env,provider,max_turns=4)
    with pytest.raises(ModelProviderError):restarted.run(request(),on_stream_event=events.append)
    assert len(provider.requests)==1


@pytest.mark.parametrize('proof,returncode,expected_calls',[(True,0,2),(False,0,1),(True,1,1),(True,None,1)])
def test_rejected_sdk_proposal_corrects_once_only_with_positive_host_only_cleanup(tmp_path,proof,returncode,expected_calls):
    env=_environment(tmp_path)
    error=ModelProviderError('invalid_tool_protocol','SDK returned an ambiguous host tool proposal')
    error.process_returncode=returncode
    provider=_ScriptedProvider(env.binding.route,[error,('Corrected answer.',())])
    provider.native_tool_owner=False
    provider.host_only_exchange=proof
    runner,_=_turn_runner(env,provider,max_turns=4)
    if expected_calls==2:
        assert runner.run(request()).final_result.content=='Corrected answer.'
        restarted,_=_turn_runner(env,provider,max_turns=4)
        assert restarted.run(request()).final_result.content=='Corrected answer.'
    else:
        with pytest.raises(ModelProviderError):runner.run(request())
    assert len(provider.requests)==expected_calls


def test_activity_only_events_do_not_prevent_a_safe_transient_retry(tmp_path):
    from agent_rocko.chat_activity import activity_event
    from dataclasses import replace
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[ModelProviderError('provider_server_error','busy'),('Recovered.',())])
    provider.native_tool_owner=False;provider.host_only_exchange=True
    original=provider.execute
    def execute(request,*,on_stream_event=None,**kwargs):
        if not provider.requests:
            on_stream_event(replace(activity_event('native-model-start','system','running','Starting model'),sequence=1))
        return original(request,on_stream_event=on_stream_event,**kwargs)
    provider.execute=execute;runner,_=_turn_runner(env,provider,max_turns=4)
    assert runner.run(request(),on_stream_event=lambda event:None).final_result.content=='Recovered.'
    assert len(provider.requests)==2
