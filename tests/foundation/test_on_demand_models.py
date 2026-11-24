"""Cold loading is explicit, single-flight, resource-owned and caller-isolated."""
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.model_provider import ModelProviderError, ModelRoute, ModelRouteBusy
from agent_rocko.on_demand_models import OnDemandModels
from agent_rocko.inference_model_fleet import InferenceModelFleetExecutionBinding
from agent_rocko.inference_model_fleet import InferenceModelFleetBusy, InferenceModelFleetManager
from agent_rocko.inference_fleet_status import _model_route_statuses
from .test_inference_model_fleet import _configuration


class Fleet:
    def __init__(self):
        self.loads = self.releases = 0
        self.state = 'stopped'
        self.proof = 'a' * 64
        self.scopes = []

    def plan_load(self, config):
        return {'plan_sha256': self.proof}

    def load(self, config, **kwargs):
        self.loads += 1
        assert kwargs['confirmed'] is True and kwargs['reviewed_plan_sha256'] == self.proof
        self.config = config
        self.state = 'ready'
        return {'state': 'ready'}

    def status(self, instance, **kwargs):
        return {'state': self.state}

    def execution_binding(self, ref):
        c = self.config
        return InferenceModelFleetExecutionBinding(c.route_ref, c.instance_id, self.loads, c.semantic_sha256,
            ModelRoute('agent-rocko-local', f'http://127.0.0.1:{c.port}/v1', c.served_model_id, 'local_only'), c.request_context_tokens)

    def infer(self, ref, request, **kwargs):
        self.scopes.append(kwargs['idempotency_scope'])
        assert kwargs['expected_worker_generation'] == self.loads
        return SimpleNamespace(result=request)

    def release(self, **kwargs):
        self.releases += 1
        self.state = 'stopped'


def save(manager, recipe=None, name='Coding', revision=0):
    recipe = recipe or {'backend': 'local', 'configuration': _configuration(18561).as_dict(), 'idle_seconds': 60}
    plan = manager.plan(name, recipe)
    return manager.save(principal='first-party-ui:one', name=name, recipe=plan['recipe'],
        reviewed_sha256=plan['reviewed_sha256'], expected_revision=revision, command_id='save-'+name, confirmed=True)


def test_restart_and_discovery_never_load_and_slots_use_per_request_context(tmp_path):
    fleet = Fleet()
    manager = OnDemandModels(tmp_path, fleet=fleet)
    result = save(manager)
    assert fleet.loads == 0 and result['starts_models'] is False
    other = OnDemandModels(tmp_path, fleet=fleet)
    assert other.snapshot() == manager.snapshot()
    route = other.configured_model_routes()[0]
    assert route['context_tokens'] == _configuration(18561).request_context_tokens
    assert _model_route_statuses(other.route_statuses())[route['route_ref']]['state'] == 'standby'
    assert fleet.loads == 0


def test_warm_reuse_does_not_reuse_another_agents_inference_identity(tmp_path):
    fleet = Fleet()
    manager = OnDemandModels(tmp_path, fleet=fleet)
    ref = save(manager)['route_ref']
    first = manager.executor(ref, 'alice', 'alice-turn')
    second = manager.executor(ref, 'bob', 'bob-turn')
    assert first.host_only_exchange is True and second.host_only_exchange is True
    assert first.execute('one') == 'one'
    assert second.execute('two') == 'two'
    assert fleet.loads == 1 and len(set(fleet.scopes)) == 2
    fleet.state = 'stopped'
    assert first.execute('after-unload') == 'after-unload'
    assert fleet.loads == 2


def test_cold_load_progress_preserves_provider_stream_sequence(tmp_path,monkeypatch):
    from agent_rocko.model_provider import ModelStreamEvent
    fleet=Fleet();manager=OnDemandModels(tmp_path,fleet=fleet);ref=save(manager)['route_ref']
    original=fleet.infer
    def infer(reference,request,**kwargs):
        result=original(reference,request,**kwargs)
        kwargs['on_stream_event'](ModelStreamEvent(1,'content.delta',delta='answer'))
        return result
    monkeypatch.setattr(fleet,'infer',infer)
    executor=manager.executor(ref,'alice','turn');events=[]
    assert executor.execute('cold',on_stream_event=events.append)=='cold'
    assert [e.sequence for e in events]==[1,2,3]
    assert [e.activity['status'] for e in events[:2]]==['running','completed']
    assert events[-1].delta=='answer'
    events.clear();assert executor.execute('warm',on_stream_event=events.append)=='warm'
    assert len(events)==1 and events[0].sequence==1 and fleet.loads==1


def test_concurrent_first_requests_share_one_cold_load(tmp_path):
    fleet = Fleet()
    manager = OnDemandModels(tmp_path, fleet=fleet)
    ref = save(manager)['route_ref']
    barrier = threading.Barrier(2)
    replies = []
    def call(identity):
        barrier.wait()
        replies.append(manager.executor(ref, identity, identity).execute(identity))
    threads = [threading.Thread(target=call, args=(name,)) for name in ('alice', 'bob')]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(3)
    assert sorted(replies) == ['alice', 'bob'] and fleet.loads == 1


def test_stale_review_and_revocation_cannot_trigger_a_cold_load(tmp_path):
    fleet = Fleet()
    manager = OnDemandModels(tmp_path, fleet=fleet)
    saved = save(manager)
    executor = manager.executor(saved['route_ref'], 'alice', 'turn')
    fleet.proof = 'b' * 64
    with pytest.raises(ModelProviderError, match='changed'):
        executor.execute('no-load')
    assert fleet.loads == 0
    manager.remove(principal='user', route_ref=saved['route_ref'], expected_revision=saved['revision'], command_id='remove', confirmed=True)
    with pytest.raises(ModelProviderError, match='stopped or changed'):
        executor.execute('still-no-load')
    assert fleet.loads == 0


class LMStudio:
    management = SimpleNamespace(endpoint='http://127.0.0.1:1234')
    request_timeout_seconds = 180
    def __init__(self):
        self.records = []
        self.loads = 0

    def status(self, instance=None):
        return [r for r in self.records if instance is None or r['instance_id'] == instance]

    def load(self, **kwargs):
        existing = next((r for r in self.records if r['command_key'] == kwargs['command_key']), None)
        if existing is not None:
            assert existing['request'] == {k: kwargs[k] for k in ('model_key', 'config', 'resources')}
            return existing
        self.loads += 1
        record = {'instance_id': 'loaded-'+str(self.loads), 'state': 'ready', 'command_key': kwargs['command_key'],
                  'request': {k: kwargs[k] for k in ('model_key', 'config', 'resources')}}
        self.records.append(record)
        return record

    def executor(self, instance):
        return SimpleNamespace(context_tokens=4096, execute=lambda request, **kwargs: request)


def lm_recipe():
    return {'backend': 'lmstudio', 'model_key': 'local-model', 'config': {'contextLength': 8192,
        'maxParallelPredictions': 2, 'useUnifiedKvCache': True, 'gpu': {'ratio': 'off'}},
        'resources': _configuration(18561).resource_request.as_dict(), 'idle_seconds': 60}


def test_lmstudio_recovers_owned_load_and_reloads_only_after_confirmed_unload(tmp_path):
    lm = LMStudio()
    manager = OnDemandModels(tmp_path, lmstudio=lm)
    ref = save(manager, lm_recipe())['route_ref']
    assert manager.configured_model_routes()[0]['context_tokens'] == 4096
    manager.executor(ref, 'alice', 'one').execute('first')
    restarted = OnDemandModels(tmp_path, lmstudio=lm)
    restarted.executor(ref, 'bob', 'two').execute('second')
    assert lm.loads == 1
    lm.records[0]['state'] = 'released'
    restarted.executor(ref, 'bob', 'three').execute('third')
    assert lm.loads == 2
    lm.records[-1]['state'] = 'uncertain'
    other = OnDemandModels(tmp_path, lmstudio=lm)
    with pytest.raises(ModelProviderError, match='did not become ready') as failure:
        other.executor(ref, 'bob', 'four').execute('no duplicate')
    assert failure.value.code == 'route_unhealthy'
    assert lm.loads == 2


def test_explicit_opt_in_and_exact_recipe_are_required(tmp_path):
    manager = OnDemandModels(tmp_path, fleet=Fleet())
    recipe = {'backend': 'local', 'configuration': _configuration(18561).as_dict()}
    plan = manager.plan('Coding', recipe)
    with pytest.raises(ValueError, match='Confirm'):
        manager.save(principal='user', name='Coding', recipe=recipe, reviewed_sha256=plan['reviewed_sha256'],
            expected_revision=0, command_id='save', confirmed=False)
    with pytest.raises(ValueError, match='changed since review'):
        manager.save(principal='user', name='Other', recipe=recipe, reviewed_sha256=plan['reviewed_sha256'],
            expected_revision=0, command_id='save', confirmed=True)


def test_idle_release_atomically_refuses_other_agents_active_or_pending_requests():
    waiter = threading.Event()
    fleet = SimpleNamespace(_lock=threading.RLock(), _get_record=lambda _: {'worker_generation': 1, 'configuration_sha256': 'a'*64},
        _releasing_admissions={}, _pending_inference_admissions={}, _pending_prompt_counts={},
        _active_invocations_by_instance={'model': 1})
    with pytest.raises(InferenceModelFleetBusy, match='idle unload was skipped'):
        with InferenceModelFleetManager._release_admission_drain(fleet, 'model', idle_only=True):
            pytest.fail('must not enter release')
    fleet._active_invocations_by_instance.clear()
    fleet._pending_inference_admissions[('model', 1)] = {waiter}
    with pytest.raises(InferenceModelFleetBusy):
        with InferenceModelFleetManager._release_admission_drain(fleet, 'model', idle_only=True):
            pytest.fail('must not cancel resource waiters')
    assert not waiter.is_set() and not fleet._releasing_admissions
    fleet._pending_inference_admissions.clear()
    import time
    fleet._last_inference_activity = {'model': time.monotonic()}
    with pytest.raises(InferenceModelFleetBusy, match='used recently'):
        with InferenceModelFleetManager._release_admission_drain(fleet, 'model', idle_only=True, idle_seconds=60):
            pytest.fail('must not unload between another agents model calls')


def test_cancelled_cold_request_and_failed_load_do_not_spin(tmp_path):
    fleet = Fleet()
    manager = OnDemandModels(tmp_path, fleet=fleet)
    ref = save(manager)['route_ref']
    cancelled = threading.Event()
    cancelled.set()
    from agent_rocko.model_provider import ModelExecutionCancelled
    with pytest.raises(ModelExecutionCancelled):
        manager.executor(ref, 'alice', 'cancelled').execute('no load', cancellation=cancelled)
    assert fleet.loads == 0
    calls = []
    def reject(*args, **kwargs):
        calls.append(1)
        raise RuntimeError('Resources busy')
    fleet.load = reject
    with pytest.raises(RuntimeError, match='Resources busy'):
        manager.executor(ref, 'alice', 'first').execute('request')
    with pytest.raises(ModelProviderError, match='recent load failed'):
        manager.executor(ref, 'alice', 'retry').execute('retry')
    assert len(calls) == 1


def test_real_conversation_can_use_a_cold_on_demand_route(tmp_path):
    from dataclasses import replace
    from .test_conversation_branches import setup, request as creation
    from .test_model_harness_runtime import FakeExecutor
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver

    fabric, _, registry, context = setup(tmp_path)
    lm = LMStudio()
    delegate = FakeExecutor('lmstudio', 'local-model', ['READY'], port=1234)
    delegate.route = replace(delegate.route, privacy='local_only')
    delegate.context_tokens = 16384
    from agent_rocko.model_provider import ModelStreamEvent
    generation = delegate.execute
    def streamed(request, **kwargs):
        sink = kwargs.get('on_stream_event')
        if sink is not None:
            sink(ModelStreamEvent(1, 'content.delta', delta='READY'))
        return generation(request, **kwargs)
    delegate.execute = streamed
    lm.executor = lambda instance: delegate
    manager = OnDemandModels(fabric.state_root, lmstudio=lm)
    recipe = lm_recipe()
    recipe['config'].update(contextLength=16384, useUnifiedKvCache=False)
    ref = save(manager, recipe)['route_ref']
    resolver = ProductionModelRouteExecutionResolver(fabric.harness, None)
    resolver.on_demand = manager
    fabric.model_route_execution_resolver = resolver
    payload = creation('fresh', child='on-demand-child')
    payload['model_route_ref'] = ref
    created = registry.invoke('orchestrators.manage', context, payload)
    assert created.ok, created.error_message
    assert lm.loads == 0
    projection = fabric.harness.runtime._chat_context_projector
    projected = []
    def checked_projection(*args, **kwargs):
        assert lm.loads == 1, 'An admitted task prepares its model before estimating its context'
        projected.append(True)
        return projection(*args, **kwargs)
    fabric.harness.runtime._chat_context_projector = checked_projection
    stream = []
    result = fabric.chat(capsule_id='on-demand-child', request_id='first-lazy-turn', prompt='Reply READY', on_stream_event=stream.append)
    assert result['status'] == 'completed' and lm.loads == 1 and projected
    assert len(stream) >= 3 and [event.sequence for event in stream] == list(range(1, len(stream)+1))
    assert [event.activity['status'] for event in stream[:2]] == ['running', 'completed']
    manager._routes[ref]['executor'] = None
    projected.clear()
    replay = fabric.chat(capsule_id='on-demand-child', request_id='first-lazy-turn', prompt='Reply READY')
    assert replay['replayed'] and lm.loads == 1 and not projected


def test_preparing_context_loads_without_inference_or_prediction_occupancy(tmp_path):
    fleet = Fleet(); manager = OnDemandModels(tmp_path, fleet=fleet)
    ref = save(manager)['route_ref']; executor = manager.executor(ref, 'alice', 'turn')
    assert not executor.supports_prompt_token_count and fleet.loads == 0
    assert executor.ensure_model_loaded() is None
    state = manager._routes[ref]
    assert fleet.loads == 1 and not fleet.scopes and state['active'] == 0
    state['active'] = 1
    assert executor.ensure_model_loaded() is None and fleet.loads == 1
    state['active'] = manager.spec(state['record'])[1]
    with pytest.raises(ModelRouteBusy):
        executor.execute('must not run')
    assert fleet.loads == 1 and not fleet.scopes
    state['active'] = 0
    assert executor.execute('actual generation') == 'actual generation' and len(fleet.scopes) == 1


def test_keep_loaded_is_an_explicit_recipe_choice(tmp_path):
    manager=OnDemandModels(tmp_path,lmstudio=LMStudio())
    recipe=lm_recipe()
    recipe['idle_seconds']=0
    plan=manager.plan('Keep loaded',recipe)
    assert plan['recipe']['idle_seconds']==0 and 'manual unload' in plan['notice']
    recipe['idle_seconds']=59
    with pytest.raises(ValueError,match='60'):
        manager.plan('Invalid idle',recipe)


def test_storage_contention_has_plain_language_without_unknown_error_leakage():
    import sqlite3
    from agent_rocko.orchestrator_application_services import _translate
    error=sqlite3.OperationalError('database is locked')
    error.sqlite_errorcode=sqlite3.SQLITE_BUSY
    translated=_translate(error,'orchestrators.chat')
    assert translated.code=='orchestrators.chat.storage_busy' and translated.status==409
    assert 'Storage is temporarily busy' in translated.message


def test_unloaded_setup_can_be_edited_without_retargeting_an_older_request(tmp_path):
    fleet=Fleet()
    manager=OnDemandModels(tmp_path,fleet=fleet)
    saved=save(manager)
    old=manager.executor(saved['route_ref'],'alice','old-request')
    old.execute('first')
    recipe=saved['setups'][0]['recipe']
    recipe['idle_seconds']=120
    plan=manager.plan('Coding',recipe)
    options=dict(principal='user',name='Coding',recipe=recipe,reviewed_sha256=plan['reviewed_sha256'],
        expected_revision=saved['revision'],command_id='edit',confirmed=True)
    with pytest.raises(ValueError,match='Unload'):
        manager.save(**options)
    fleet.state='stopped'
    changed=manager.save(**options)
    assert changed['route_ref']==saved['route_ref']
    with pytest.raises(ModelProviderError,match='stopped or changed'):
        old.execute('must not move the old request')


def test_lmstudio_chat_names_use_verified_model_key_instead_of_internal_handle(tmp_path):
    from .test_model_harness_runtime import FakeExecutor
    from agent_rocko.model_provider import ModelRequest, ModelMessage
    lm=LMStudio()
    delegate=FakeExecutor('lmstudio','loaded-1',['READY'],port=1234)
    delegate.context_tokens=4096
    lm.executor=lambda instance:delegate
    manager=OnDemandModels(tmp_path,lmstudio=lm)
    ref=save(manager,lm_recipe())['route_ref']
    result=manager.executor(ref,'alice','first').execute(ModelRequest('hello',(ModelMessage('user','READY'),),max_output_tokens=64))
    assert result.requested_model==result.observed_model=='local-model'
    assert manager._routes[ref]['instance']=='loaded-1'


def test_unopenable_store_leaves_on_demand_unavailable_and_says_so(tmp_path):
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from agent_rocko.on_demand_models import handle_on_demand, open_on_demand_models
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable

    rows = []
    log = SimpleNamespace(emit=lambda **row: rows.append(row))
    (tmp_path / 'settings' / 'on-demand.sqlite3').mkdir(parents=True)  # A store path that cannot be opened.
    with pytest.raises(Exception):
        OnDemandModels(tmp_path, fleet=Fleet())
    assert open_on_demand_models(tmp_path, fleet=Fleet(), operation_log=log) is None
    assert [row['details']['failure']['code'] for row in rows] == ['models.on_demand.store_unavailable']

    resolver = ProductionModelRouteExecutionResolver(None, None)
    assert resolver.on_demand is None
    assert resolver.route_statuses() == []
    with pytest.raises(ModelRouteExecutionUnavailable, match='On-demand model setups are unavailable') as raised:
        resolver.resolve('model-route:on-demand/' + 'a' * 32, capsule_id='capsule', dispatch_id='dispatch')
    assert raised.value.code == 'route_missing'
    with pytest.raises(Exception, match='On-demand model loading is unavailable'):
        handle_on_demand(None, SimpleNamespace(), {'action': 'on_demand.list'})
