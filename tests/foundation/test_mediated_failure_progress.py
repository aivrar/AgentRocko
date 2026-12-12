import json
from types import SimpleNamespace

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_failure_progress import FailureProgress, service_failure_detail
from agent_rocko.operation_debug_log import activity_detail


def receipt(key, status='failed'):
    return SimpleNamespace(invocation_sha256=key, status=status)


def test_repeated_permanent_refusals_warn_then_stop_and_reconstruct_identically():
    details={str(i): service_failure_detail(ApplicationServiceError('fixture.denied', 'Denied', status=403)) for i in range(6)}
    guards=[FailureProgress(), FailureProgress()]
    for guard in guards:
        guard.observe([receipt('0'),receipt('1'),receipt('2')],details,{})
        assert not guard.warn and not guard.stop
        guard.observe([receipt('3'),receipt('4')],details,{})
        assert guard.warn and not guard.stop
        guard.observe([receipt('5')],details,{})
        assert guard.stop and 'Tool attempts have ended' in guard.guidance()
    assert guards[0].snapshot()==guards[1].snapshot()


def test_successful_real_reads_or_writes_reset_failure_progress():
    guard=FailureProgress()
    details={'x': service_failure_detail(ApplicationServiceError('fixture.invalid', 'Bad arguments'))}
    for _ in range(20):
        guard.observe([receipt('x')],details,{})
        guard.observe([receipt('read','succeeded')],{},{'read':'application.workspaces.file'})
        assert guard.snapshot()=={'nonproductive_turns':0,'refused_turns':0,'permanent_refusals':{}}
        assert not guard.stop


def test_discovery_or_legacy_error_text_alone_never_triggers_the_guard():
    guard=FailureProgress()
    for _ in range(10):
        guard.observe([receipt('schema','succeeded'),receipt('x')],
            {'x':'{"type":"ApplicationServiceError","message":"permission denied"}'},{'schema':'tool.schema'})
    assert not guard.warn and not guard.stop


def test_conflicts_and_temporary_unavailability_do_not_count_as_permanent():
    guard=FailureProgress()
    for status in [409,503]*5:
        guard.observe([receipt('x')],{'x': service_failure_detail(ApplicationServiceError('fixture.retry', 'Retry',status=status))},{})
    assert not guard.stop


def test_service_facts_are_typed_and_nonservice_diagnostics_keep_exact_bytes():
    detail=json.loads(service_failure_detail(ApplicationServiceError('fixture.denied','Denied',status=403)))
    assert (detail['service_code'],detail['service_status'],detail['failure_class'])==('fixture.denied',403,'authorization')
    error=ValueError('Other error')
    assert service_failure_detail(error)==activity_detail(error)


def test_projecting_a_batch_does_not_mutate_the_live_guard():
    guard=FailureProgress()
    details={'x':service_failure_detail(ApplicationServiceError('fixture.denied','Denied',status=403))}
    guard.observe([receipt('x')]*3,details,{})
    saved=guard.snapshot()
    projected=guard.projected([receipt('x'),receipt('page','succeeded')],details,
        {'page':'context.read_tool_result'})
    assert guard.snapshot()==saved and not guard.warn
    assert projected.warn and not projected.stop
    assert 'Host progress check:' in projected.host_note(None).content


def test_service_diagnostics_preserve_the_receipt_byte_limit_for_unicode():
    detail=service_failure_detail(ApplicationServiceError('fixture.denied','\U0001f680'*1024,status=403))
    assert len(detail.encode('utf-8')) <= 6000
    assert json.loads(detail)['failure_class']=='authorization'


def test_runner_forces_final_only_after_three_refused_turns_and_replays(tmp_path):
    from .test_mediated_tool_execution import _environment,_fixture_registry,_ScriptedProvider,_turn_runner
    from agent_rocko.model_provider import ModelMessage,ModelRequest
    from agent_rocko.model_tool_contracts import ModelToolCall
    env=_environment(tmp_path)
    attempted=[]
    def deny(_ctx,args):
        attempted.append(args['value'])
        raise ApplicationServiceError('fixture.denied','Denied',status=403)
    registry=_fixture_registry(deny)
    provider=_ScriptedProvider(env.binding.route,[
        ('',(ModelToolCall('refused-'+str(i),'fixture_operation',{'value':i}),)) for i in range(1,4)
    ]+[('Blocked by the saved permission refusals.',())])
    runner,_=_turn_runner(env,provider,registry,max_turns=8)
    request=ModelRequest('bounded-refusal-run',(ModelMessage('user','Do the authorized work.'),),max_output_tokens=512,stream=False)
    result=runner.run(request)
    assert len(provider.requests)==4 and not provider.requests[-1].tools
    assert 'Tool attempts have ended' in '\n'.join(m.content for m in provider.requests[-1].messages)
    markers=[e for e in runner._events(request.request_id) if e.event_type=='mediated_model_turn.no_progress']
    assert len(markers)==1 and markers[0].payload['after_turn']==3
    saved=runner._events(request.request_id)
    restarted,_=_turn_runner(env,provider,registry,max_turns=8)
    assert restarted.run(request).final_result==result.final_result
    assert restarted._events(request.request_id)==saved
    assert attempted==[1,2,3] and len(provider.requests)==4


def test_an_exact_refused_call_is_not_run_again_until_something_succeeds(tmp_path):
    # G2 (Source152): the same exact call after a permanent refusal is answered from the saved refusal.
    from .test_mediated_tool_execution import _environment,_fixture_registry,_ScriptedProvider,_turn_runner
    from agent_rocko.model_provider import ModelMessage,ModelRequest
    from agent_rocko.model_tool_contracts import ModelToolCall
    from dataclasses import replace
    from agent_rocko.mediated_model_tools import host_feedback_version_for_binding
    env=_environment(tmp_path)
    assert host_feedback_version_for_binding(env.binding)==10
    assert host_feedback_version_for_binding(replace(env.binding,policy_version='2.122.0'))==8  # Saved runs keep 8.
    attempted=[]
    def handler(_ctx,args):
        value=args['value']
        attempted.append(value)
        if value==1:
            raise ApplicationServiceError('fixture.invalid','value 1 names no item',status=400)
        # Auditor 184027 item 1: a run that was just started can appear, and a grant can arrive mid-request.
        if value==3 and attempted.count(3)==1:
            raise ApplicationServiceError('fixture.missing','run 3 was not found',status=404)
        if value==4 and attempted.count(4)==1:
            raise ApplicationServiceError('fixture.denied','value 4 needs a grant',status=403)
        return {'ok':True}
    # b repeats a exactly; c succeeds; d may run again; f repeats a not-found poll and g a refused grant: both run.
    calls=[('a',1),('b',1),('c',2),('d',1),('e',3),('f',3),('g',4),('h',4)]
    provider=_ScriptedProvider(env.binding.route,[('',(ModelToolCall(i,'fixture_operation',{'value':v}),)) for i,v in calls]
        +[('Done.',())])
    runner,_=_turn_runner(env,provider,_fixture_registry(handler),max_turns=12)
    request=ModelRequest('exact-repeat-run',(ModelMessage('user','Do the work.'),),max_output_tokens=512,stream=False)
    assert runner.run(request).final_result.content=='Done.'
    assert attempted==[1,2,1,3,3,4,4]
    after_repeat='\n'.join(m.content for m in provider.requests[2].messages)
    assert ('This exact call already failed in this request and was not run again. Its refusal: value 1 names no item'
            ' Change the arguments or take a different step first' in after_repeat)
    saved=runner._events(request.request_id)
    restarted,_=_turn_runner(env,provider,_fixture_registry(handler),max_turns=12)
    assert restarted.run(request).final_result.content=='Done.' and restarted._events(request.request_id)==saved
    assert attempted==[1,2,1,3,3,4,4]


def test_saved_feedback_five_does_not_acquire_the_new_guard(tmp_path,monkeypatch):
    from .test_mediated_tool_execution import _environment,_fixture_registry,_ScriptedProvider,_turn_runner
    from agent_rocko import mediated_model_tools
    from agent_rocko.model_provider import ModelMessage,ModelRequest
    from agent_rocko.model_tool_contracts import ModelToolCall
    monkeypatch.setattr(mediated_model_tools,'CURRENT_HOST_FEEDBACK_VERSION',5)
    env=_environment(tmp_path)
    def deny(_ctx,_args):
        raise ApplicationServiceError('fixture.denied','Denied',status=403)
    provider=_ScriptedProvider(env.binding.route,[
        ('',(ModelToolCall('legacy-'+str(i),'fixture_operation',{'value':i}),)) for i in range(1,5)
    ]+[('Legacy result.',())])
    runner,_=_turn_runner(env,provider,_fixture_registry(deny),max_turns=8)
    request=ModelRequest('legacy-refusal-run',(ModelMessage('user','Legacy behavior.'),),max_output_tokens=512,stream=False)
    assert runner.run(request).final_result.content=='Legacy result.'
    assert len(provider.requests)==5
    assert not any(e.event_type=='mediated_model_turn.no_progress' for e in runner._events(request.request_id))


def test_provider_cannot_execute_another_tool_after_the_guard_stops_it(tmp_path):
    import pytest
    from .test_mediated_tool_execution import _environment,_fixture_registry,_ScriptedProvider,_turn_runner
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnLimit
    from agent_rocko.model_provider import ModelMessage,ModelRequest
    from agent_rocko.model_tool_contracts import ModelToolCall
    env=_environment(tmp_path);attempts=[]
    def deny(_ctx,args):
        attempts.append(args['value'])
        raise ApplicationServiceError('fixture.denied','Denied',status=403)
    provider=_ScriptedProvider(env.binding.route,[
        ('',(ModelToolCall('bad-'+str(i),'fixture_operation',{'value':i}),)) for i in range(1,5)])
    runner,_=_turn_runner(env,provider,_fixture_registry(deny),max_turns=8)
    request=ModelRequest('guard-ignored',(ModelMessage('user','Bounded work.'),),max_output_tokens=512,stream=False)
    with pytest.raises(MediatedModelToolTurnLimit): runner.run(request)
    assert attempts==[1,2,3] and not provider.requests[-1].tools


def test_service_failure_detail_stays_within_receipt_bound(monkeypatch):
    from agent_rocko.typed_failure_facts import MAX_FAILURE_DETAIL_BYTES
    from agent_rocko import mediated_failure_progress as mfp
    error = ApplicationServiceError('fixture.oversized', 'x' * 7000, status=400)
    detail = service_failure_detail(error)
    assert len(detail.encode('utf-8')) <= MAX_FAILURE_DETAIL_BYTES
    parsed = json.loads(detail)
    assert parsed['service_code'] == 'fixture.oversized' and parsed['service_status'] == 400
    assert parsed['failure_class'] == 'invalid_request'
    monkeypatch.setattr(mfp, 'activity_detail', lambda _err: 'truncated non-json preview')
    wrapped = service_failure_detail(error)
    assert len(wrapped.encode('utf-8')) <= MAX_FAILURE_DETAIL_BYTES
    parsed_wrapped = json.loads(wrapped)
    assert parsed_wrapped['service_code'] == 'fixture.oversized' and parsed_wrapped['detail_truncated'] is True
