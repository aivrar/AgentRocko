"""A temporary recovery limit must not discard healthy in-flight agent work."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import threading

import pytest

from agent_rocko.inference_model_fleet import InferenceModelFleetBusy
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from .test_inference_effect_pressure import _loaded, _invoke, _empty, Clock, Pressure
from .test_inference_model_fleet import fleet_module, _model_result


@pytest.mark.parametrize('outcome', ['healthy', 'drain', 'cancel', 'timeout', 'generation'])
def test_recovery_permit_wait_is_bounded_and_fenced_before_claim(tmp_path, monkeypatch, outcome):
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
    monkeypatch.setattr(fleet_module, 'LOCAL_MODEL_RESOURCE_WAIT_SECONDS', .2 if outcome == 'timeout' else 30)
    started = threading.Barrier(3)
    finish = threading.Event()
    cancelled = threading.Event()
    requests = [replace(request, request_id=f'permit-wait-{i}') for i in range(3)]
    executor = ProductionModelRouteExecutionResolver(None, manager).resolve(
        config.route_ref, capsule_id='waiting-worker', dispatch_id='owned-harness-dispatch')

    class Adapter:
        def __init__(self, *args, **kwargs):
            pass

        def execute(self, value, **kwargs):
            calls.append(value)
            if value.request_id != requests[2].request_id:
                started.wait(timeout=5)
                assert finish.wait(timeout=5)
            return _model_result(value)

    monkeypatch.setattr(fleet_module, 'OpenAICompatibleModelAdapter', Adapter)
    changed = False

    def during_wait():
        nonlocal changed
        if changed:
            return
        # A waiting call must not reserve its durable request identity.
        with manager._connection() as connection:
            assert connection.execute(
                'SELECT COUNT(*) FROM inference_model_invocations WHERE request_id=?',
                (requests[2].request_id,),
            ).fetchone()[0] == 0
        if outcome == 'cancel':
            cancelled.set()
        elif outcome == 'drain':
            finish.set()
            for future in pending:
                future.result(timeout=5)
        elif outcome == 'generation':
            record['worker_generation'] += 1
        changed = True

    clock.on_sleep = during_wait
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(_invoke, manager, config, value) for value in requests[:2]]
        try:
            started.wait(timeout=5)
            assert recovery.active == 2
            if outcome in {'healthy', 'drain'}:
                assert executor.execute(requests[2]).request_id == requests[2].request_id
                if outcome == 'healthy':
                    assert 10 <= clock.now < 30, 'fresh healthy observations restore capacity; no instant bypass'
                else:
                    assert 0 < clock.now < 10 and recovery.limit == 2
                assert calls.count(requests[2]) == 1
            else:
                expected = ModelExecutionCancelled if outcome == 'cancel' else ModelRouteExecutionUnavailable
                with pytest.raises(expected, match='resource wait expired' if outcome == 'timeout' else None) as raised:
                    executor.execute(requests[2], cancellation=cancelled)
                if outcome != 'cancel':
                    assert raised.value.code == ('capacity_exhausted' if outcome == 'timeout' else 'generation_changed')
                assert requests[2] not in calls
                with manager._connection() as connection:
                    assert connection.execute(
                        'SELECT COUNT(*) FROM inference_model_invocations WHERE request_id=?',
                        (requests[2].request_id,),
                    ).fetchone()[0] == 0
            assert recovery.active == (0 if outcome == 'drain' else 2), 'waiting/fenced call must not leak a dispatch permit'
        finally:
            finish.set()
        assert all(not future.result(timeout=5).replayed for future in pending)
    assert recovery.active == 0
    assert manager._active_invocations_by_instance.get(config.instance_id, 0) == 0
    assert not manager._pending_inference_admissions
    if outcome in {'healthy', 'drain'}:
        pressure.reason = 'host_pressure_ram: busy again'
        before = len(pressure.calls)
        assert executor.execute(requests[2]).request_id == requests[2].request_id
        assert len(pressure.calls) == before and calls.count(requests[2]) == 1
