"""Loaded-route pressure must refuse new work without consuming its identity."""
import threading
import time

import pytest

from agent_rocko.inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetConflict,
    InferenceModelFleetGenerationChanged,
)
from agent_rocko.model_provider import ModelExecutionCancelled, ModelMessage, ModelRequest
from .test_global_resource_broker import _request
from .test_inference_model_fleet import (
    _composition, _configuration, _manager, _model_result, _port, _ready_record,
    fleet_module,
)


def _loaded(tmp_path, monkeypatch):
    configuration = _configuration(_port())
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    broker = composition[3]
    record = _ready_record(configuration)
    record["launch_contract_sha256"] = manager.plan_load(configuration)["launch_contract_sha256"]
    manager._save_record(record)
    now = time.time_ns()
    request = _request('resident-model', resources=configuration.resource_request,
                       owner=composition[0], submitted_at_ns=now, duration_ns=60 * 10**9)
    receipt = broker.admit(request, now_ns=now).receipt
    assert receipt is not None
    supervisor = manager._supervisor(configuration, composition[4].resolve(configuration),
                                     composition[5].resolve(configuration))
    supervisor._resource_receipt = receipt
    supervisor._resource_process_bound = True
    manager._supervisors[configuration.instance_id] = supervisor
    monkeypatch.setattr(manager, '_record_for_route', lambda _: record)
    monkeypatch.setattr(manager, 'status', lambda *args, **kwargs: {
        'published': True, 'active_health': True,
        'request_context_tokens': configuration.request_context_tokens,
        'worker_generation': record['worker_generation'],
        'configuration_sha256': record['configuration_sha256'],
    })
    calls = []

    class Adapter:
        def __init__(self, *args, **kwargs):
            pass

        def execute(self, request, **kwargs):
            calls.append(request)
            return _model_result(request)

    monkeypatch.setattr(fleet_module, 'OpenAICompatibleModelAdapter', Adapter)
    request = ModelRequest('pressure-request', (ModelMessage('user', 'respond'),), stream=False)
    return manager, configuration, broker, supervisor, record, request, calls


class Pressure:
    reason = 'host_pressure_ram: wait for memory headroom'

    def __init__(self):
        self.calls = []

    def __call__(self, request):
        raise AssertionError('A resident request must use the effect check')

    def for_effect(self, request, *, additional_allocation):
        assert additional_allocation is False
        self.calls.append(request)
        return self.reason


def _invoke(manager, config, request, **kwargs):
    return manager.infer(config.route_ref, request, idempotency_scope='pressure-session', **kwargs)


def _empty(manager, config):
    with manager._connection() as connection:
        assert connection.execute('SELECT COUNT(*) FROM inference_model_invocations').fetchone()[0] == 0
    assert manager._active_invocations_by_instance.get(config.instance_id, 0) == 0
    slot = manager._route_slots[config.instance_id]
    acquired = [slot.acquire(blocking=False) for _ in range(config.capacity)]
    assert all(acquired)
    for _ in acquired:
        slot.release()


def test_refusal_retains_exact_retry_and_does_not_reserve_resident_weights_twice(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    pressure = Pressure()
    broker.pressure_guard = pressure
    monkeypatch.setattr(fleet_module, 'LOCAL_MODEL_RESOURCE_WAIT_SECONDS', 0)
    with pytest.raises(InferenceModelFleetBusy, match='host_pressure_ram'):
        _invoke(manager, config, request)
    assert calls == []
    _empty(manager, config)
    monkeypatch.setattr(fleet_module, 'LOCAL_MODEL_RESOURCE_WAIT_SECONDS', 30)
    pressure.reason = None
    assert not _invoke(manager, config, request).replayed
    assert calls == [request] and len(pressure.calls) == 2
    assert len(broker.active_leases()) == 1
    assert pressure.calls[0].requested == config.resource_request


def test_completed_replay_needs_no_new_pressure_check_but_changed_input_is_refused(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    pressure = Pressure()
    pressure.reason = None
    broker.pressure_guard = pressure
    first = _invoke(manager, config, request)
    pressure.reason = 'host_pressure_unknown: unavailable'
    replay = _invoke(manager, config, request)
    assert replay.replayed and replay.result == first.result
    assert len(pressure.calls) == 1 and calls == [request]
    changed = ModelRequest(request.request_id, (ModelMessage('user', 'changed'),), stream=False)
    with pytest.raises(InferenceModelFleetConflict, match='conflicts'):
        _invoke(manager, config, changed)
    assert len(pressure.calls) == 1


@pytest.mark.parametrize('change', ['cancel', 'generation'])
def test_pressure_observation_rechecks_cancellation_and_generation_before_claim(tmp_path, monkeypatch, change):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    cancelled = threading.Event()
    pressure = Pressure()
    pressure.reason = None

    def observe(request, *, additional_allocation):
        if change == 'cancel':
            cancelled.set()
        else:
            record['worker_generation'] += 1
        return None

    pressure.for_effect = observe
    broker.pressure_guard = pressure
    error = ModelExecutionCancelled if change == 'cancel' else InferenceModelFleetGenerationChanged
    with pytest.raises(error):
        _invoke(manager, config, request, cancellation=cancelled)
    assert calls == []
    _empty(manager, config)


class Clock:
    def __init__(self, on_sleep=lambda: None):
        self.now = 0.0
        self.on_sleep = on_sleep

    def monotonic(self):
        return self.now

    def sleep(self, duration):
        self.now += duration
        self.on_sleep()

    def __getattr__(self, name):
        return getattr(time, name)


def test_transient_pressure_waits_without_replaying_or_consuming_a_model_call(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    clock = Clock()
    monkeypatch.setattr(fleet_module, 'time', clock)
    pressure = Pressure()
    observations = []

    def observe(request, *, additional_allocation):
        observations.append(clock.now)
        with manager._connection() as connection:
            assert connection.execute('SELECT COUNT(*) FROM inference_model_invocations').fetchone()[0] == 0
        return 'host_pressure_cpu: busy' if len(observations) == 1 else None

    pressure.for_effect = observe
    broker.pressure_guard = pressure
    assert not _invoke(manager, config, request).replayed
    assert observations == [0, 1] and calls == [request]


@pytest.mark.parametrize('cancel', [True, False])
def test_pressure_wait_is_cancellable_and_bounded_before_claim(tmp_path, monkeypatch, cancel):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    cancelled = threading.Event()
    clock = Clock(cancelled.set if cancel else lambda: None)
    monkeypatch.setattr(fleet_module, 'time', clock)
    pressure = Pressure()
    broker.pressure_guard = pressure
    error = ModelExecutionCancelled if cancel else InferenceModelFleetBusy
    with pytest.raises(error):
        _invoke(manager, config, request, cancellation=cancelled)
    assert calls == []
    assert clock.now <= (0.05 if cancel else 30.0)
    assert len(pressure.calls) <= (1 if cancel else 30)
    _empty(manager, config)


def test_pressure_observer_holds_neither_fleet_lock_nor_invocation_transaction(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    observed = threading.Event()
    release = threading.Event()
    failures = []
    pressure = Pressure()

    def observe(request, *, additional_allocation):
        observed.set()
        assert release.wait(5), 'test did not release observer'
        return None

    pressure.for_effect = observe
    broker.pressure_guard = pressure

    def run():
        try:
            _invoke(manager, config, request)
        except BaseException as error:
            failures.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert observed.wait(2)
        assert manager._lock.acquire(timeout=1)
        manager._lock.release()
        with manager._connection() as connection:
            connection.execute('PRAGMA busy_timeout=100')
            connection.execute('BEGIN IMMEDIATE')
            connection.rollback()
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and failures == [] and calls == [request]


def test_lost_resident_lease_during_observation_never_calls_provider(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    pressure = Pressure()

    def observe(request, *, additional_allocation):
        receipt = supervisor._resource_receipt
        broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                       owner_instance_id=receipt.request.owner_instance_id,
                       operation_id=receipt.request.operation_id,
                       now_ns=time.time_ns(), reason='qualification lease revocation')
        return None

    pressure.for_effect = observe
    broker.pressure_guard = pressure
    with pytest.raises(InferenceModelFleetGenerationChanged, match='resource ownership changed') as error:
        _invoke(manager, config, request)
    assert 'lease is no longer active' in str(error.value.__cause__)
    assert calls == []
    _empty(manager, config)
