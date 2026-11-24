"""Pressure reduces new dispatches, never active work, replay or permissions."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import threading

import pytest

from agent_rocko.inference_model_fleet import InferenceModelFleetBusy
from agent_rocko.resource_concurrency_tuning import ResourceAdmissionRecovery
from .test_inference_effect_pressure import _loaded, _invoke, Pressure, Clock, _empty
from .test_inference_model_fleet import fleet_module, _model_result


def test_recovery_drains_existing_work_and_grows_only_on_spaced_healthy_observations():
    control = ResourceAdmissionRecovery(4)
    assert all(control.acquire() for _ in range(4))
    control.observe(pressured=True, now=0)
    assert control.limit == 2 and control.active == 4
    control.observe(pressured=True, now=3)
    assert control.limit == 2, 'one pressure episode must not repeatedly halve'
    control.release()
    control.release()
    assert not control.acquire()
    control.release()
    assert control.acquire()
    control.observe(pressured=False, now=12.99)
    assert control.limit == 2
    control.observe(pressured=False, now=13)
    assert control.limit == 3
    control.observe(pressured=False, now=1000)
    assert control.limit == 4, 'one observation restores at most one slot'
    control.observe(pressured=False, now=2000)
    assert control.limit == control.ceiling == 4
    control.observe(pressured=True, now=2001)
    assert control.limit == 2


def test_pressure_waiters_do_not_deadlock_each_other_or_consume_refused_request(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    clock = Clock()
    monkeypatch.setattr(fleet_module, 'time', clock)
    pressure = Pressure()
    broker.pressure_guard = pressure
    monkeypatch.setattr(fleet_module, 'LOCAL_MODEL_RESOURCE_WAIT_SECONDS', 0)
    with pytest.raises(InferenceModelFleetBusy):
        _invoke(manager, config, request)
    _empty(manager, config)
    recovery = manager._admission_recovery[config.instance_id][2]
    assert recovery.limit == 2 and recovery.active == 0
    pressure.reason = None
    monkeypatch.setattr(fleet_module, 'LOCAL_MODEL_RESOURCE_WAIT_SECONDS', 30)
    started = threading.Barrier(3)
    finish = threading.Event()

    class Adapter:
        def __init__(self, *args, **kwargs):
            pass

        def execute(self, request, **kwargs):
            calls.append(request)
            started.wait(timeout=5)
            assert finish.wait(timeout=5)
            return _model_result(request)

    monkeypatch.setattr(fleet_module, 'OpenAICompatibleModelAdapter', Adapter)
    requests = [replace(request, request_id=f'recovery-{i}') for i in range(3)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(_invoke, manager, config, value) for value in requests[:2]]
        try:
            started.wait(timeout=5)
            assert recovery.active == 2
            with pytest.raises(InferenceModelFleetBusy, match='temporarily reduced'):
                _invoke(manager, config, requests[2])
            assert len(calls) == 2
            assert manager._begin_invocation(
                idempotency_scope='pressure-session', request_id=requests[2].request_id,
                route_ref=config.route_ref, request_sha256='a'*64, read_only=True,
            ) is None
        finally:
            finish.set()
        assert all(not future.result().replayed for future in pending)
    assert recovery.active == 0
    # Completed replay neither probes nor consumes the reduced dispatch budget.
    pressure.reason = 'host_pressure_ram: busy again'
    before = len(pressure.calls)
    assert _invoke(manager, config, requests[0]).replayed
    assert len(pressure.calls) == before and recovery.active == 0
    # A later healthy observation grows by one; no sleeping/model repeat needed.
    clock.now = 11
    recovery.observe(pressured=False, now=clock.now)
    assert recovery.limit == 3


def test_new_generation_does_not_inherit_old_dispatches_or_pressure(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    pressure = Pressure()
    broker.pressure_guard = pressure
    monkeypatch.setattr(fleet_module, 'LOCAL_MODEL_RESOURCE_WAIT_SECONDS', 0)
    with pytest.raises(InferenceModelFleetBusy):
        _invoke(manager, config, request)
    old = manager._admission_recovery[config.instance_id][2]
    assert old.limit == 2
    record['worker_generation'] += 1
    pressure.reason = None
    monkeypatch.setattr(fleet_module, 'LOCAL_MODEL_RESOURCE_WAIT_SECONDS', 30)
    assert not _invoke(manager, config, request).replayed
    current = manager._admission_recovery[config.instance_id][2]
    assert current is not old and current.limit == config.capacity
    assert current.active == old.active == 0


def test_failed_dispatch_returns_its_recovery_permit(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)

    class FailedAdapter:
        def __init__(self, *args, **kwargs):
            raise RuntimeError('adapter setup failed')

    monkeypatch.setattr(fleet_module, 'OpenAICompatibleModelAdapter', FailedAdapter)
    with pytest.raises(RuntimeError, match='adapter setup failed'):
        _invoke(manager, config, request)
    assert manager._admission_recovery[config.instance_id][2].active == 0
    assert manager._active_invocations_by_instance.get(config.instance_id, 0) == 0


@pytest.mark.parametrize('invalid', [False, True])
def test_fleet_projection_explains_recovery_without_changing_configured_capacity(tmp_path, invalid):
    from agent_rocko.inference_fleet_status import InferenceFleetStatusProjection, InferenceFleetStatusError
    from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_inference_fleet_status import _route

    authority = OptionalComponentStateAuthority(tmp_path / 'components')
    projection = InferenceFleetStatusProjection(InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog))
    admission = {'basis':'configured_ceiling_with_pressure_recovery', 'limit':1,
                 'active_dispatches':1, 'available':1 if invalid else 0,
                 'reduced':True, 'requires_fresh_headroom':True}
    status = {'route_ref':'model-route:worker', 'state':'ready', 'published':True,
              'active_health':True, 'worker_generation':1, 'capacity':2,
              'active_invocation_count':1, 'available_capacity':1,
              'queued_invocation_count':0, 'queueing_enabled':False,
              'capacity_state':'available', 'resource_admission':admission}
    arguments = dict(component_state=authority.observe(), model_routes=[_route()], model_route_statuses=[status])
    if invalid:
        with pytest.raises(InferenceFleetStatusError, match='contradicts'):
            projection.project(**arguments)
    else:
        route = projection.project(**arguments)['configured_model_routes'][0]
        assert route['capacity'] == 2 and route['available_capacity'] == 1
        assert route['resource_admission'] == admission
        assert route['request_readiness_state'] == 'resource_recovery_wait'
        assert route['queue_pressure_state'] == 'resource_recovery_rejecting'


@pytest.mark.parametrize('reason', [
    'host_pressure_sampling: another resource check is in progress',
    'host_pressure_unknown: unavailable',
    'host_pressure_loading: another model is loading',
    'host_pressure_interrupted: observation deadline reached',
])
def test_unavailable_observation_waits_without_reducing_concurrency(tmp_path, monkeypatch, reason):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    clock = Clock()
    monkeypatch.setattr(fleet_module, 'time', clock)
    pressure = Pressure()
    observations = []

    def observe(request, *, additional_allocation):
        observations.append(clock.now)
        return reason if len(observations) == 1 else None

    pressure.for_effect = observe
    broker.pressure_guard = pressure
    assert not _invoke(manager, config, request).replayed
    assert observations == [0, 1] and calls == [request]
    assert manager._admission_recovery[config.instance_id][2].limit == config.capacity


def test_sampling_does_not_extend_real_pressure_recovery_hold(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    clock = Clock()
    monkeypatch.setattr(fleet_module, 'time', clock)
    pressure = Pressure()
    observations = []
    reasons = iter(['host_pressure_ram: insufficient memory',
                    'host_pressure_sampling: check in progress', None])

    def observe(request, *, additional_allocation):
        observations.append(clock.now)
        return next(reasons)

    pressure.for_effect = observe
    broker.pressure_guard = pressure
    assert not _invoke(manager, config, request).replayed
    control = manager._admission_recovery[config.instance_id][2]
    assert observations == [0, 1, 2] and control.limit == 2
    control.observe(pressured=False, now=9.99)
    assert control.limit == 2
    control.observe(pressured=False, now=10)
    assert control.limit == 3
