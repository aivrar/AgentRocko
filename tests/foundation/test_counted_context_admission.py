"""One qualified tokenizer basis through schema selection and complete tool turns."""
from dataclasses import replace
import json
import pytest

from agent_rocko.model_context_budget import CountedRequestBudget
from agent_rocko.model_provider import ModelMessage,ModelRequest,ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request,estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from .test_mediated_tool_execution import _environment,_ScriptedProvider,_turn_runner,_fixture_registry


def setup(tmp_path):
    env=_environment(tmp_path)
    provider=_ScriptedProvider(env.binding.route,[('OK',())])
    provider.context_tokens=8192
    provider.supports_prompt_token_count=True
    counts=[]
    def count(request,**kwargs):
        counts.append(request)
        # A deterministic qualified tokenizer fixture with exact request framing.
        return (len(encode_http_model_request(provider.route,request))+5)//6
    provider.measure_prompt_tokens=count
    runner,_=_turn_runner(env,provider)
    request=ModelRequest('counted-admission',(ModelMessage('system','Required authority. '*1400),
        ModelMessage('user','Report the result.')),max_output_tokens=2048)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route,request),2048)>8192
    return runner,provider,request,counts


def test_qualified_catalog_uses_count_but_keeps_complete_schemas_and_output_reserve(tmp_path):
    runner,provider,request,counts=setup(tmp_path)
    with pytest.raises(ModelProviderError,match='messages and final-answer'):
        runner._turn_catalog(request,request.messages,set(),context_version=35)
    budget=CountedRequestBudget(provider)
    tools,bindings,visible=runner._turn_catalog(request,request.messages,set(),context_version=35,counted_budget=budget)
    assert tools and bindings and counts
    final=replace(request,tools=tools)
    assert budget.fits(final) and final.max_output_tokens==2048
    assert not provider.requests


def test_unavailable_counter_is_not_retried_for_each_distinct_packing_candidate(tmp_path):
    import threading
    from agent_rocko.model_provider import ModelExecutionCancelled
    _,provider,request,_=setup(tmp_path)
    attempts=[]
    provider.measure_prompt_tokens=lambda *a,**k:attempts.append(True) or None
    cancellation=threading.Event()
    budget=CountedRequestBudget(provider,cancellation)
    assert budget.count(request) is None
    other=replace(request,messages=(*request.messages,ModelMessage('user','Another candidate.')))
    assert budget.count(other) is None and attempts==[True]
    assert not budget.fits(other)
    cancellation.set()
    with pytest.raises(ModelExecutionCancelled):budget.count(other)
    assert CountedRequestBudget(provider).count(other) is None and len(attempts)==2


@pytest.mark.parametrize('count',[None,8000,True,-1])
def test_unknown_overflow_and_invalid_counts_cannot_admit_an_oversized_request(tmp_path,count):
    runner,provider,request,_=setup(tmp_path)
    provider.measure_prompt_tokens=lambda *a,**k:count
    with pytest.raises(ModelProviderError):
        runner._turn_catalog(request,request.messages,set(),context_version=35,counted_budget=CountedRequestBudget(provider))
    assert not provider.requests


def test_a_complete_fresh_run_records_its_counted_policy_and_completed_replay_needs_no_counter(tmp_path):
    runner,provider,request,counts=setup(tmp_path)
    from agent_rocko.chat_activity import activity_event
    prepared=[]
    def ensure_loaded(**kwargs):
        prepared.append(True)
        sink=kwargs.get('on_stream_event')
        if sink is not None:
            sink(replace(activity_event('load','system','running','Loading'),sequence=1))
            sink(replace(activity_event('load','system','completed','Loaded'),sequence=2))
    provider.ensure_model_loaded=ensure_loaded
    stream=[]
    result=runner.run(request,on_stream_event=stream.append)
    assert result.final_result.content=='OK' and len(provider.requests)==1
    policy=next(e for e in runner._events(request.request_id) if e.event_type=='mediated_model_turn.context_policy')
    assert policy.payload['counted_context_budget']==1
    assert prepared==[True] and len(stream)>2
    assert [event.sequence for event in stream]==list(range(1,len(stream)+1))
    original=len(counts)
    provider.supports_prompt_token_count=False
    again=runner.run(request)
    assert again.replayed and len(provider.requests)==1 and len(counts)==original
    assert prepared==[True], 'Completed replay never loads a model'


def test_real_tool_execution_and_its_result_fit_the_same_counted_window(tmp_path):
    runner,provider,request,counts=setup(tmp_path)
    calls=[]
    registry=_fixture_registry(lambda context,args:calls.append(args['value']) or {'value':args['value']})
    env=_environment(tmp_path/'tool')
    provider.route=env.binding.route
    provider.responses=[('',(ModelToolCall('one-read','fixture_operation',{'value':7}),)),('Done',())]
    runner,_=_turn_runner(env,provider,registry)
    result=runner.run(request)
    assert result.final_result.content=='Done' and calls==[7] and len(provider.requests)==2
    assert all(CountedRequestBudget(provider).fits(r) for r in provider.requests)
    again=runner.run(request)
    assert again.replayed and calls==[7] and len(provider.requests)==2


@pytest.mark.parametrize('output_tokens',[2048,4096])
def test_approval_resume_reuses_observed_counted_turn_when_counter_becomes_unavailable(tmp_path,output_tokens):
    from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
    _runner,provider,request,counts=setup(tmp_path)
    request=replace(request,max_output_tokens=output_tokens)
    env=_environment(tmp_path/'paused-counted')
    effects=[]
    registry=_fixture_registry(lambda context,args:effects.append(args['value']),effect='external_effect')
    provider.route=env.binding.route
    provider.responses=[('',(ModelToolCall('approved-later','fixture_operation',{'value':7}),)),('Done',())]
    runner,_=_turn_runner(env,provider,registry)
    with pytest.raises(MediatedModelToolApprovalPending) as first:
        runner.run(request)
    assert len(provider.requests)==1 and not effects
    count_calls=len(counts)
    provider.measure_prompt_tokens=lambda *a,**k:None
    provider.supports_prompt_token_count=False
    runner,_=_turn_runner(env,provider,registry)
    with pytest.raises(MediatedModelToolApprovalPending) as resumed:
        runner.run(request)
    assert resumed.value.invocation.invocation_sha256==first.value.invocation.invocation_sha256
    assert len(provider.requests)==1 and len(counts)==count_calls and not effects


def test_recorded_null_counts_remain_estimates_without_consulting_the_live_counter(tmp_path):
    from agent_rocko.model_context_budget import ContextCountReplayError
    _runner,provider,request,_=setup(tmp_path)
    provider.measure_prompt_tokens=lambda *a,**k:None
    budget=CountedRequestBudget(provider)
    other=replace(request,max_output_tokens=1024)
    assert budget.count(request) is None and budget.count(other) is None
    tape=budget.recorded_counts
    provider.supports_prompt_token_count=False
    def unexpected(*a,**k):raise AssertionError('Replay must never call the optional counter')
    provider.measure_prompt_tokens=unexpected
    replay=CountedRequestBudget(provider,replay_counts=tape)
    assert replay.count(other) is None and replay.count(request) is None
    assert replay.recorded_counts==tape
    with pytest.raises(ContextCountReplayError,match='inputs differ'):
        replay.count(replace(request,max_output_tokens=512))


def test_a_later_counter_timeout_keeps_the_first_measurement_for_an_existing_candidate(tmp_path):
    _runner,provider,request,_=setup(tmp_path);calls=[]
    provider.measure_prompt_tokens=lambda req,**kwargs:calls.append(req) or (4000 if len(calls)==1 else None)
    budget=CountedRequestBudget(provider)
    assert budget.count(request)==4000
    assert budget.count(replace(request,max_output_tokens=1024)) is None
    assert budget.count(request)==4000 and len(calls)==2


def test_recorded_count_overflow_retains_a_bounded_conservative_fallback(tmp_path):
    _runner,provider,_request,_=setup(tmp_path);calls=[]
    provider.measure_prompt_tokens=lambda *a,**k:calls.append(True) or 1
    requests=[ModelRequest('overflow',(ModelMessage('user',str(i)),),max_output_tokens=64) for i in range(258)]
    budget=CountedRequestBudget(provider)
    assert all(budget.count(req)==1 for req in requests[:256])
    assert budget.count(requests[256]) is None and budget.count(requests[257]) is None
    assert len(calls)==256 and len(budget.recorded_counts)==256 and budget.recorded_overflow
    provider.supports_prompt_token_count=False
    replay=CountedRequestBudget(provider,replay_counts=budget.recorded_counts,replay_overflow=True)
    assert replay.count(requests[0])==1 and replay.count(requests[257]) is None
    assert len(calls)==256


@pytest.mark.parametrize('legacy',[False,True])
def test_failed_counted_turn_replay_preserves_new_and_legacy_preparation(tmp_path,monkeypatch,legacy):
    _runner,provider,request,_=setup(tmp_path);env=_environment(tmp_path/'failed-counted')
    provider.route=env.binding.route;provider.responses=[ModelProviderError('timeout','controlled provider timeout')]
    runner,_=_turn_runner(env,provider);append=runner._append
    if legacy:
        def old_prepare(*args,**kwargs):
            if kwargs.get('event_type')=='mediated_model_turn.model_prepared':kwargs['payload'].pop('context_counts',None)
            return append(*args,**kwargs)
        monkeypatch.setattr(runner,'_append',old_prepare)
    with pytest.raises(ModelProviderError) as first:runner.run(request)
    assert first.value.code=='timeout' and len(provider.requests)==1
    before=runner._events(request.request_id)
    if not legacy:provider.supports_prompt_token_count=False
    runner,_=_turn_runner(env,provider)
    with pytest.raises(ModelProviderError) as replay:runner.run(request)
    assert replay.value.code=='timeout' and len(provider.requests)==1
    assert runner._events(request.request_id)==before


def test_count_capture_and_model_preparation_are_one_atomic_record(tmp_path,monkeypatch):
    from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
    _runner,provider,request,_=setup(tmp_path)
    env=_environment(tmp_path/'before-prepared');effects=[]
    registry=_fixture_registry(lambda context,args:effects.append(args['value']),effect='external_effect')
    provider.route=env.binding.route
    provider.responses=[('',(ModelToolCall('approval','fixture_operation',{'value':7}),))]
    runner,_=_turn_runner(env,provider,registry);append=runner._append
    def interrupted(*args,**kwargs):
        if kwargs.get('event_type')=='mediated_model_turn.model_prepared':raise OSError('controlled before append')
        return append(*args,**kwargs)
    monkeypatch.setattr(runner,'_append',interrupted)
    with pytest.raises(OSError,match='controlled before append'):runner.run(request)
    assert not provider.requests and not effects
    assert not any(e.event_type=='mediated_model_turn.model_prepared' for e in runner._events(request.request_id))
    fresh=[]
    provider.measure_prompt_tokens=lambda req,**kwargs:fresh.append(True) or (len(encode_http_model_request(provider.route,req))+5)//6
    runner,_=_turn_runner(env,provider,registry)
    with pytest.raises(MediatedModelToolApprovalPending):runner.run(request)
    assert fresh and len(provider.requests)==1 and not effects
    prepared=next(e for e in runner._events(request.request_id) if e.event_type=='mediated_model_turn.model_prepared')
    assert prepared.payload['context_counts']['schema_version']==1 and prepared.payload['context_counts']['counts']


def test_recorded_counts_resume_after_a_saved_rollover_without_repeating_an_approved_effect(tmp_path):
    from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
    from .test_mediated_context_rollover import _registry,_call,_approve
    env=_environment(tmp_path/'rollover-counts');effects=[]
    def effect(context,args):
        effects.append(args['value']);return {'value':args['value'],'evidence':'orchid '*7000}
    registry=_registry(effect,effect='external_effect')
    provider=_ScriptedProvider(env.binding.route,[('',(_call(1),)),('',(_call(2),)),('Done',())])
    provider.context_tokens=8192;provider.supports_prompt_token_count=True
    provider.measure_prompt_tokens=lambda req,**kwargs:(len(encode_http_model_request(provider.route,req))+5)//6
    request=ModelRequest('counted-rollover-resume',(ModelMessage('system','Required authority. '*600),
        ModelMessage('user','Read the evidence, then finish.')),max_output_tokens=2048)
    runner,executor=_turn_runner(env,provider,registry)
    with pytest.raises(MediatedModelToolApprovalPending) as first:runner.run(request)
    _approve(executor,env,first.value,1)
    with pytest.raises(MediatedModelToolApprovalPending) as second:runner.run(request)
    assert effects==[1] and len(provider.requests)==2
    assert any(e.event_type=='mediated_model_turn.context_rollover' for e in runner._events(request.request_id))
    provider.supports_prompt_token_count=False
    def unexpected(*a,**k):raise AssertionError('Saved preparation cannot depend on a live counter')
    provider.measure_prompt_tokens=unexpected
    runner,_=_turn_runner(env,provider,registry)
    with pytest.raises(MediatedModelToolApprovalPending) as resumed:runner.run(request)
    assert resumed.value.invocation.invocation_sha256==second.value.invocation.invocation_sha256
    assert effects==[1] and len(provider.requests)==2


@pytest.mark.parametrize('before_decision_crash',[False,True])
def test_counted_reader_allocation_replays_its_page_limits_after_a_later_approval_pause(tmp_path,monkeypatch,before_decision_crash):
    import time
    from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
    from .test_mediated_time_feedback import Deadline
    from .test_mediated_context_rollover import _registry,_call,_approve
    from .test_mediated_context_delivery import _read
    env=_environment(tmp_path/'reader-counts');effects=[]
    registry=_registry(lambda context,args:effects.append(args['value']) or {'text':'orchid '*7000},effect='external_effect')
    provider=_ScriptedProvider(env.binding.route,[('',(_call(1),)),('',(_read(),)),('',(_call(2),)),('Done',())])
    provider.context_tokens=8192;provider.supports_prompt_token_count=True
    provider.measure_prompt_tokens=lambda req,**kwargs:(len(encode_http_model_request(provider.route,req))+5)//6
    request=ModelRequest('counted-reader-resume',(ModelMessage('system','Required authority. '*(400 if before_decision_crash else 600)),
        ModelMessage('user','Read the evidence page, then finish.')),max_output_tokens=2048)
    runner,executor=_turn_runner(env,provider,registry)
    original_parent_deadline=time.time_ns()+600_000_000_000
    with pytest.raises(MediatedModelToolApprovalPending) as first:
        runner.run(request,cancellation=Deadline(original_parent_deadline))
    _approve(executor,env,first.value,1)
    if before_decision_crash:
        append=runner._append
        def interrupted(*args,**kwargs):
            if kwargs.get('event_type')=='mediated_model_turn.reader_pages_selected':raise OSError('controlled before reader decision')
            return append(*args,**kwargs)
        monkeypatch.setattr(runner,'_append',interrupted)
        with pytest.raises(OSError,match='controlled before reader decision'):runner.run(request)
        assert effects==[1] and len(provider.requests)==2
        assert not any(e.event_type=='mediated_model_turn.reader_pages_selected' for e in runner._events(request.request_id))
        live=[]
        provider.measure_prompt_tokens=lambda *a,**k:live.append(True) or None
        runner,executor=_turn_runner(env,provider,registry)
    with pytest.raises(MediatedModelToolApprovalPending) as second:runner.run(request)
    if before_decision_crash:assert live, 'Uncommitted reader decision may use a fresh optional counter'
    assert effects==[1] and len(provider.requests)==3
    before=runner._events(request.request_id)
    reader=next(m for m in provider.requests[2].messages if m.role=='tool' and m.tool_call_id=='read-0')
    assert json.loads(reader.content)['status']=='succeeded'
    allocation=next(e for e in before if e.event_type=='mediated_model_turn.reader_pages_selected')
    assert 1<=allocation.payload['limits']['read-0']<=2048
    provider.supports_prompt_token_count=False
    def unexpected(*a,**k):raise AssertionError('Replay must not query the optional counter')
    provider.measure_prompt_tokens=unexpected
    runner,_=_turn_runner(env,provider,registry)
    saved_budget=next(e.payload for e in before if e.event_type=='mediated_model_turn.budget_started')
    assert saved_budget['parent_deadline_unix_ns']==original_parent_deadline
    runner.task_budget_ns=900_000_000_000
    new_parent_deadline=time.time_ns()+1_200_000_000_000
    assert new_parent_deadline!=original_parent_deadline
    allocations=[];allocate=runner._recorded_reader_pages
    def resumed_allocation(*args,**kwargs):
        budget=kwargs['cancellation']
        allocations.append((budget.deadline_ns,budget.feedback_parent_deadline_ns))
        return allocate(*args,**kwargs)
    monkeypatch.setattr(runner,'_recorded_reader_pages',resumed_allocation)
    with pytest.raises(MediatedModelToolApprovalPending) as resumed:
        runner.run(request,cancellation=Deadline(new_parent_deadline))
    assert allocations==[(saved_budget['deadline_ns'],original_parent_deadline)]
    assert resumed.value.invocation.invocation_sha256==second.value.invocation.invocation_sha256
    assert effects==[1] and len(provider.requests)==3
    assert runner._events(request.request_id)==before


def test_existing_policy_does_not_acquire_the_new_counted_choice(tmp_path,monkeypatch):
    runner,provider,request,counts=setup(tmp_path)
    append=runner._append
    def old_policy(*args,**kwargs):
        if kwargs.get('event_type')=='mediated_model_turn.context_policy':
            kwargs['payload'].pop('counted_context_budget',None)
        return append(*args,**kwargs)
    monkeypatch.setattr(runner,'_append',old_policy)
    with pytest.raises(ModelProviderError,match='messages and final-answer'):
        runner.run(request)
    assert not provider.requests and not counts


def test_counted_policy_flag_is_strict_not_truthy(tmp_path,monkeypatch):
    runner,provider,request,_=setup(tmp_path)
    append=runner._append
    def invalid(*args,**kwargs):
        if kwargs.get('event_type')=='mediated_model_turn.context_policy':
            kwargs['payload']['counted_context_budget']=True
        return append(*args,**kwargs)
    monkeypatch.setattr(runner,'_append',invalid)
    with pytest.raises(MediatedModelToolTurnIndeterminate,match='counted-context'):
        runner.run(request)
    assert not provider.requests


def test_remote_or_cancelled_requests_do_not_use_a_local_counter(tmp_path):
    import threading
    from agent_rocko.model_provider import ModelExecutionCancelled
    runner,provider,request,counts=setup(tmp_path)
    provider.route=replace(provider.route,privacy='remote_allowed')
    assert not CountedRequestBudget(provider).fits(request) and not counts
    provider.route=replace(provider.route,privacy='local_only')
    cancel=threading.Event();cancel.set()
    with pytest.raises(ModelExecutionCancelled):
        CountedRequestBudget(provider,cancel).count(request)
    assert not counts


def test_count_memo_is_per_request_and_refuses_a_changed_context(tmp_path):
    _runner,provider,request,counts=setup(tmp_path)
    budget=CountedRequestBudget(provider)
    first=budget.count(request)
    assert budget.count(request)==first and len(counts)==1
    assert budget.count(replace(request,max_output_tokens=1024))==first
    assert len(counts)==2  # Complete encoded requests have distinct memo entries.
    provider.context_tokens=4096
    with pytest.raises(ModelProviderError,match='route changed'):
        budget.count(request)
    assert len(counts)==2


def test_counted_budget_still_enforces_the_transport_byte_limit(tmp_path,monkeypatch):
    import agent_rocko.model_provider as contract
    _runner,provider,request,counts=setup(tmp_path)
    monkeypatch.setattr(contract,'MAX_MODEL_REQUEST_BYTES',100)
    assert not CountedRequestBudget(provider).fits(request)
    assert not counts and not provider.requests


def test_native_chat_projection_and_tool_admission_use_the_same_local_count(tmp_path):
    from .test_orchestrator_fabric import _mediated_chat_fabric,_ToolExecutor
    worker=_ToolExecutor((('391',()),))
    worker.context_tokens=8192
    worker.supports_prompt_token_count=True
    counts=[]
    def count(request,**kwargs):
        counts.append(request)
        return (len(encode_http_model_request(worker.route,request))+5)//6
    worker.measure_prompt_tokens=count
    fabric,broker,_calls=_mediated_chat_fabric(tmp_path,worker)
    result=fabric.chat(capsule_id='rocko',request_id='8k-counted-chat',prompt='What is 17 times 23? Answer briefly.')
    assert result['result']['content']=='391\n\nHost record for this turn: no workflow was started and no file changed.' and counts and len(worker.requests)==1
    assert CountedRequestBudget(worker).fits(worker.requests[-1])
    assert broker.snapshot()['active_count']==0
