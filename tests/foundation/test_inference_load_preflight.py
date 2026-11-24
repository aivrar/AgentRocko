"""Do not hash gigabytes for a new model load that currently cannot fit."""
from dataclasses import replace
from types import SimpleNamespace
import time

import pytest

from agent_rocko.inference_model_fleet import InferenceModelFleetBusy
from .test_inference_model_fleet import (
    _composition, _manager, _configuration, _port, _ready_record,
    _patch_engine, _helper_script,
)


@pytest.mark.parametrize('reason', ['host_pressure_ram: insufficient RAM', 'host_pressure_cpu: busy', 'host_pressure_vram: full'])
def test_pressure_refuses_before_any_model_or_runtime_file_resolution(tmp_path, monkeypatch, reason):
    composition=_composition(tmp_path)
    manager=_manager(tmp_path,composition)
    config=_configuration(_port())
    before=composition[3].snapshot()
    requests=[]

    def guard(request):
        requests.append(request)
        return reason

    def forbidden(_):
        pytest.fail('expensive resolution must not run under known pressure')

    composition[3].pressure_guard=guard
    monkeypatch.setattr(manager.runtime_resolver,'resolve',forbidden)
    monkeypatch.setattr(manager.model_resolver,'resolve',forbidden)
    with pytest.raises(InferenceModelFleetBusy,match='before model verification'):
        manager.plan_load(config)
    assert len(requests)==1 and requests[0].requested==config.resource_request
    assert requests[0].admission_class.name=='batch'
    assert before==composition[3].snapshot()
    assert manager._get_record(config.instance_id) is None


def test_changed_pressure_does_not_claim_load_identity_and_same_request_can_retry(tmp_path,monkeypatch):
    composition=_composition(tmp_path)
    manager=_manager(tmp_path,composition)
    config=_configuration(_port())
    _patch_engine(monkeypatch,_helper_script(tmp_path),config.port,config.served_model_id)
    plan=manager.plan_load(config)
    composition[3].pressure_guard=lambda _: 'host_pressure_ram: newly busy'
    arguments={'reviewed_plan_sha256':plan['plan_sha256'],'idempotency_key':'preflight-retry',
               'principal_id':'operator','operation_id':'preflight-retry','confirmed':True}
    with pytest.raises(InferenceModelFleetBusy,match='before model verification'):
        manager.load(config,**arguments)
    assert manager._command_replay('preflight-retry','load','a'*64) is None
    assert manager._get_record(config.instance_id) is None
    composition[3].pressure_guard=lambda _: None
    try:
        loaded=manager.load(config,**arguments)
        assert loaded['route']['published']
        composition[3].pressure_guard=lambda _: pytest.fail('completed replay must not probe pressure')
        assert manager.load(config,**arguments)==loaded
    finally:
        manager.shutdown()
    assert composition[3].snapshot()['active_count']==0


@pytest.mark.parametrize('same_configuration',[True,False])
def test_existing_ready_intent_is_not_counted_as_another_weight_allocation(tmp_path,monkeypatch,same_configuration):
    composition=_composition(tmp_path)
    manager=_manager(tmp_path,composition)
    config=_configuration(_port())
    manager._save_record(_ready_record(config))
    composition[3].pressure_guard=lambda _: 'host_pressure_ram: resident weights already occupy RAM'
    if not same_configuration:
        config=replace(config,context_tokens=config.context_tokens*2)
        with pytest.raises(InferenceModelFleetBusy):
            manager.plan_load(config)
    else:
        # Plan still performs exact resolution; this optimization grants no load.
        calls=[]
        resolve=manager.model_resolver.resolve
        monkeypatch.setattr(manager.model_resolver,'resolve',lambda value:(calls.append(value),resolve(value))[1])
        assert manager.plan_load(config)['status']=='review_ready'
        assert calls==[config]


def test_healthy_early_check_does_not_replace_transactional_admission(tmp_path,monkeypatch):
    monkeypatch.setattr('agent_rocko.inference_model_worker.MAX_STARTUP_RESOURCE_WAIT_SECONDS', 0)
    composition=_composition(tmp_path)
    manager=_manager(tmp_path,composition)
    config=_configuration(_port())
    _patch_engine(monkeypatch,_helper_script(tmp_path),config.port,config.served_model_id)
    requests=[]

    def guard(request):
        requests.append(request.request_id)
        return None if request.request_id.startswith('model-preflight-') else 'host_pressure_ram: changed after verification'

    composition[3].pressure_guard=guard
    plan=manager.plan_load(config)
    with pytest.raises(Exception,match='resource admission was rejected'):
        manager.load(config,reviewed_plan_sha256=plan['plan_sha256'],idempotency_key='fresh-final',
                     principal_id='operator',operation_id='fresh-final',confirmed=True)
    assert sum(v.startswith('model-preflight-') for v in requests)==2
    assert any(not v.startswith('model-preflight-') for v in requests)
    assert composition[3].snapshot()['active_count']==0
    assert manager._get_record(config.instance_id)['state']=='start_failed'


def test_optional_sampler_collision_still_requires_independent_final_admission(tmp_path, monkeypatch):
    monkeypatch.setattr('agent_rocko.inference_model_worker.MAX_STARTUP_RESOURCE_WAIT_SECONDS', 0)
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _configuration(_port())
    _patch_engine(monkeypatch, _helper_script(tmp_path), config.port, config.served_model_id)
    requests = []

    def guard(request):
        requests.append(request.request_id)
        if request.request_id.startswith('model-preflight-'):
            return 'host_pressure_sampling: another resource check is in progress; retry shortly'
        return 'host_pressure_ram: insufficient memory at real admission'

    composition[3].pressure_guard = guard
    plan = manager.plan_load(config)
    with pytest.raises(Exception, match='resource admission was rejected'):
        manager.load(config, reviewed_plan_sha256=plan['plan_sha256'],
                     idempotency_key='sampling-final', principal_id='operator',
                     operation_id='sampling-final', confirmed=True)
    assert sum(value.startswith('model-preflight-') for value in requests) == 2
    assert any(not value.startswith('model-preflight-') for value in requests)
    assert composition[3].snapshot()['active_count'] == 0
    assert manager._get_record(config.instance_id)['state'] == 'start_failed'


@pytest.mark.parametrize('case',['recovers','persistent','expired','foreign','cpu','sampler'])
def test_recent_owned_release_rechecks_only_transient_windows_ram(tmp_path,monkeypatch,case):
    import agent_rocko.inference_model_fleet as fleet
    composition=_composition(tmp_path);manager=_manager(tmp_path,composition)
    config=_configuration(_port());clock=[100.0];sleeps=[];calls=[]
    manager._recent_cache_release=(39 if case=='expired' else 99,8*1024**3)
    def sleep(seconds):sleeps.append(seconds);clock[0]+=seconds
    monkeypatch.setattr(fleet,'time',SimpleNamespace(monotonic=lambda:clock[0],time_ns=time.time_ns,sleep=sleep))
    def guard(request):
        calls.append(request)
        if case=='recovers'and len(calls)==3:return None
        if case=='sampler'and len(calls)>1:return 'host_pressure_sampling: busy'
        if case=='cpu':return 'host_pressure_cpu: busy'
        return 'host_pressure_ram: wait; domain='+('linux'if case=='foreign'else'windows')
    composition[3].pressure_guard=guard
    if case=='recovers':manager._preflight_load_pressure(config)
    else:
        with pytest.raises(InferenceModelFleetBusy):manager._preflight_load_pressure(config)
    assert len(calls)==(3 if case=='recovers' else 5 if case in{'persistent','sampler'} else 1)
    assert sum(sleeps)==(6 if case=='recovers' else 30 if case in{'persistent','sampler'} else 0)
    assert manager._get_record(config.instance_id)is None and composition[3].snapshot()['active_count']==0
