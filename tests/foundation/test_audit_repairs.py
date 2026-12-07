"""Regression checks for master permissions, JIT capabilities and bounded cleanup."""
from types import SimpleNamespace

import pytest

from agent_rocko.on_demand_models import OnDemandModels
from agent_rocko.model_context_budget import context_limit
from agent_rocko.model_provider import ModelProviderError, ModelRoute
from agent_rocko.model_route_execution import _ExternalModelExecutor
from tests.foundation.test_on_demand_models import Fleet, LMStudio, lm_recipe, save


def test_rocko_can_remove_a_setup_saved_through_the_operator_ui(tmp_path):
    manager=OnDemandModels(tmp_path,fleet=Fleet(),operator_capsule_id="rocko")
    record=save(manager)
    manager.remove(principal='capsule/rocko',route_ref=record['route_ref'],
        expected_revision=record['revision'],command_id='rocko-remove',confirmed=True)
    assert manager.snapshot()['setups']==[]


def test_same_setup_name_from_rocko_updates_the_operator_recipe(tmp_path):
    manager=OnDemandModels(tmp_path,fleet=Fleet(),operator_capsule_id="rocko")
    record=save(manager)
    plan=manager.plan('Coding',record['setups'][0]['recipe'])
    updated=manager.save(principal='capsule/rocko',name='Coding',recipe=plan['recipe'],
        reviewed_sha256=plan['reviewed_sha256'],expected_revision=record['revision'],
        command_id='rocko-save',confirmed=True)
    assert updated['route_ref']==record['route_ref']
    assert len(updated['setups'])==1


def test_child_cannot_remove_or_overwrite_an_operator_recipe(tmp_path):
    manager=OnDemandModels(tmp_path,fleet=Fleet(),operator_capsule_id="rocko")
    record=save(manager)
    with pytest.raises(PermissionError):
        manager.remove(principal='capsule/child',route_ref=record['route_ref'],
            expected_revision=record['revision'],command_id='child-remove',confirmed=True)
    plan=manager.plan('Coding',record['setups'][0]['recipe'])
    updated=manager.save(principal='capsule/child',name='Coding',recipe=plan['recipe'],
        reviewed_sha256=plan['reviewed_sha256'],expected_revision=record['revision'],
        command_id='child-save',confirmed=True)
    assert updated['route_ref'] != record['route_ref']
    assert len(updated['setups'])==2


def test_existing_master_owned_recipe_keeps_its_route_when_adopted_by_operator(tmp_path):
    old=OnDemandModels(tmp_path,fleet=Fleet())
    plan=old.plan('Legacy',{'backend':'local','configuration':
        save(OnDemandModels(tmp_path/'fixture',fleet=Fleet()))['setups'][0]['recipe']['configuration']})
    record=old.save(principal='capsule/rocko',name='Legacy',recipe=plan['recipe'],
        reviewed_sha256=plan['reviewed_sha256'],expected_revision=0,command_id='legacy-save',confirmed=True)
    manager=OnDemandModels(tmp_path,fleet=Fleet(),operator_capsule_id='rocko')
    updated=manager.save(principal='first-party-ui:one',name='Legacy',recipe=plan['recipe'],
        reviewed_sha256=plan['reviewed_sha256'],expected_revision=record['revision'],command_id='adopt',confirmed=True)
    assert updated['route_ref']==record['route_ref'] and len(updated['setups'])==1


def test_manual_unload_is_reflected_by_on_demand_status_without_another_inference(tmp_path):
    fleet=Fleet();manager=OnDemandModels(tmp_path,fleet=fleet)
    ref=save(manager)['route_ref']
    manager.executor(ref,'alice','first').execute('first')
    fleet.state='stopped'
    assert manager.route_statuses()[0]['state']=='standby'


def test_failed_load_backoff_is_not_advertised_as_available_capacity(tmp_path):
    fleet=Fleet();manager=OnDemandModels(tmp_path,fleet=fleet)
    ref=save(manager)['route_ref']
    fleet.proof='b'*64
    with pytest.raises(ModelProviderError):
        manager.executor(ref,'alice','first').execute('first')
    status=manager.route_statuses()[0]
    assert not status['published'] or status['capacity_state']=='not_accepting'


def test_a_warm_lmstudio_jit_route_preserves_qualified_prompt_counting(tmp_path):
    lm=LMStudio()
    delegate=SimpleNamespace(context_tokens=4096,supports_prompt_token_count=True,
        measure_prompt_tokens=lambda request,**kwargs:100,execute=lambda request,**kwargs:request)
    lm.executor=lambda instance:delegate
    manager=OnDemandModels(tmp_path,lmstudio=lm)
    ref=save(manager,lm_recipe())['route_ref']
    route=_ExternalModelExecutor(manager.executor(ref,'alice','first'))
    route.execute('warm the fake only')
    assert route.supports_prompt_token_count is True
    assert route.measure_prompt_tokens('count me')==100


def test_counting_does_not_load_a_cold_or_manually_unloaded_jit_model(tmp_path):
    lm=LMStudio()
    delegate=SimpleNamespace(context_tokens=4096,supports_prompt_token_count=True,
        measure_prompt_tokens=lambda request,**kwargs:100,execute=lambda request,**kwargs:request)
    lm.executor=lambda instance:delegate
    manager=OnDemandModels(tmp_path,lmstudio=lm)
    ref=save(manager,lm_recipe())['route_ref']
    route=manager.executor(ref,'alice','first')
    assert route.measure_prompt_tokens('cold') is None and lm.loads==0
    route.execute('warm fake')
    lm.records[-1]['state']='released'
    assert route.measure_prompt_tokens('unloaded') is None and lm.loads==1
    assert manager.route_statuses()[0]['state']=='standby'


def test_counting_needs_a_ready_instance_and_never_clears_the_cached_executor(tmp_path):
    lm=LMStudio()
    delegate=SimpleNamespace(context_tokens=4096,supports_prompt_token_count=True,
        measure_prompt_tokens=lambda request,**kwargs:100,execute=lambda request,**kwargs:request)
    lm.executor=lambda instance:delegate
    manager=OnDemandModels(tmp_path,lmstudio=lm)
    ref=save(manager,lm_recipe())['route_ref']
    route=manager.executor(ref,'alice','first')
    route.execute('warm fake')
    assert route.measure_prompt_tokens('warm')==100
    lm.records[-1]['state']='loading'
    assert route.measure_prompt_tokens('not ready') is None
    lm.records[-1]['state']='ready'
    assert route.measure_prompt_tokens('ready again')==100  # counting did not discard the executor
    lm.status=lambda instance=None:(_ for _ in ()).throw(RuntimeError('status is down'))
    assert route.measure_prompt_tokens('status unreadable') is None and lm.loads==1


def test_status_projection_passes_fleet_parser_and_retries_only_after_backoff(tmp_path):
    from agent_rocko.inference_fleet_status import _model_route_statuses
    manager=OnDemandModels(tmp_path,fleet=Fleet())
    ref=save(manager)['route_ref']
    record=manager.snapshot()['setups'][0]
    import threading
    import time
    manager._routes[ref]={'lock':threading.RLock(),'active':0,'record':record,
        'error':'temporary failure','retry_after':time.monotonic()+30}
    parsed=_model_route_statuses(manager.route_statuses())[ref]
    assert parsed['available_capacity']==0 and not parsed['published']
    manager._routes[ref]['retry_after']=0
    assert manager.runtime_status(record)['accepting']
    manager._routes[ref]['error_code']='model_configuration_changed'
    assert not manager.runtime_status(record)['accepting']


def test_independently_known_model_maximum_survives_production_wrapper():
    direct=SimpleNamespace(route=ModelRoute('provider','http://127.0.0.1:1234/v1','model','local_only'),
        context_tokens=32768,model_context_tokens=8192,execute=lambda request,**kwargs:request)
    wrapped=_ExternalModelExecutor(direct)
    assert context_limit(wrapped)==context_limit(direct)==8192


def test_qualified_small_local_preflight_recovers_room_without_changing_remote_estimates(tmp_path):
    from tests.foundation.test_model_harness_runtime import _runtime
    runtime,worker,_=_runtime(tmp_path,[])
    worker.context_tokens=16384
    worker.route=ModelRoute(worker.route.provider_id,worker.route.endpoint,worker.route.model,'local_only')
    context='Required instruction. '*500
    estimated=runtime._chat_context_projector(worker,phase='chat',system_context=context,max_output_tokens=512)
    assert estimated.max_bytes>1024
    calls=[]
    worker.supports_prompt_token_count=True
    worker.measure_prompt_tokens=lambda request,**kwargs:calls.append(request) or 1200
    measured=runtime._chat_context_projector(worker,phase='chat',system_context=context,max_output_tokens=512)
    assert calls and measured.max_bytes>estimated.max_bytes
    # An endpoint without the qualified local identity stays on the estimate.
    worker.route=ModelRoute(worker.route.provider_id,worker.route.endpoint,worker.route.model,'remote_allowed')
    runtime._chat_context_projector(worker,phase='chat',system_context=context,max_output_tokens=512)
    assert len(calls)==1


def test_numeric_budget_diagnostics_keep_the_canonical_failure_reason(tmp_path):
    from tests.foundation.test_model_harness_runtime import _runtime,_session
    from agent_rocko.harness_event_store import session_stream_id
    runtime,worker,_=_runtime(tmp_path,[])
    worker.context_tokens=4096
    with pytest.raises(ModelProviderError,match=r'Budget: This model has 4,096 tokens, chat needs about [\d,]+\. context=4096 tokens'):
        runtime.chat(_session(),request_id='budget-diagnostics',prompt='Hello',
            system_context='Required authority. '*500)
    failed=[e for e in runtime.store.read_stream(session_stream_id(_session())) if e.event_type=='model.execution.failed']
    assert failed[-1].payload['context_failure_reason']=='required_route_capacity'


def test_codex_split_prefix_accepts_an_otherwise_valid_system_only_request(tmp_path):
    import sys
    from agent_rocko.model_provider import ModelRequest, ModelMessage
    from agent_rocko.native_cli_provider import CodexCliModelAdapter, _prompt_payload
    adapter=CodexCliModelAdapter(executable=sys.executable,workspace_root=tmp_path,
        scratch_root=tmp_path).bind_mediated()
    request=ModelRequest('system-only',(ModelMessage('system','Give a short status.'),))
    assert _prompt_payload(request)  # The pre-split encoder accepts this request.
    body,prefix=adapter._prepared_prompt(request)
    assert body and (prefix is None or prefix)


def test_native_cache_diagnostics_record_hashes_without_private_context(tmp_path,monkeypatch):
    from dataclasses import replace
    from agent_rocko import native_cli_provider as native
    from agent_rocko.model_provider import ModelMessage
    from agent_rocko.operation_debug_log import OperationDebugLog
    from tests.foundation.test_codex_structured_tool_response import adapter,request,response
    _,captured=response({'type':'assistant','content':'OK','calls':[]})
    monkeypatch.setattr(native,'_run_bounded_process',lambda *a,**k:captured)
    route=adapter(tmp_path)
    route.operation_log=OperationDebugLog(tmp_path/'logs')
    value=replace(request(),messages=(ModelMessage('system','private-host-instruction'),ModelMessage('user','private-user-input')))
    route.execute(value)
    records=route.operation_log.tail(event_type='native_cli.request_fingerprint')
    assert len(records)==1 and records[0]['details']['leading_instruction_bytes']>0
    import json
    text=json.dumps(records)
    assert 'private-host-instruction' not in text and 'private-user-input' not in text


def test_retention_does_not_give_up_on_an_oversized_but_owned_session_inventory(monkeypatch):
    from agent_rocko import native_cli_retention as retention
    # No filesystem access: represent an otherwise valid flat owned workspace
    # with 20,001 sessions, so the inventory cap must become a page boundary.
    workspace=SimpleNamespace(name='owned',is_symlink=lambda:False,is_dir=lambda:True,
        iterdir=lambda:(SimpleNamespace(name=f'00000000-0000-0000-0000-{i:012x}') for i in range(20001)))
    root=SimpleNamespace(exists=lambda:True,iterdir=lambda:iter([workspace]))
    monkeypatch.setattr(retention,'_directory',lambda path:None)
    from itertools import islice
    monkeypatch.setattr(retention,'_children',lambda path:path.iterdir())
    rows=[row for row in islice(retention._session_rows(root),33) if row is not None]
    assert len(rows)==32 and len({key for key,_ in rows})==32


def test_oversized_session_is_refused_after_65_streamed_entries(monkeypatch):
    from agent_rocko import native_cli_retention as retention
    monkeypatch.setattr(retention,'_directory',lambda path:None)
    observed=[]
    def entries(path):
        for index in range(1000000):
            observed.append(index)
            yield object()
    monkeypatch.setattr(retention,'_children',entries)
    assert retention._remove_old_session(object(),0)==(0,False)
    assert len(observed)==65


