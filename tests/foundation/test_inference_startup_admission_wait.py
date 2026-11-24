"""Wait only before a lease/process exists, with bounded startup and cancellation."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor, InferenceModelWorkerUnavailable
from .test_inference_model_worker import (
    _configuration, _runtime_and_model, _owners, _helper_script, _port, worker_module,
)


def setup_worker(tmp_path, monkeypatch):
    config = _configuration(_port())
    runtime, model = _runtime_and_model(tmp_path, config)
    owner, containment, lifecycle, broker = _owners(tmp_path)
    helper = _helper_script(tmp_path)
    real_popen = subprocess.Popen
    spawns = []

    def popen(argv, **kwargs):
        if 'serve' in argv:
            spawns.append(tuple(argv))
            return real_popen([sys.executable, str(helper), str(config.port), config.served_model_id], **kwargs)
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(worker_module.subprocess, 'Popen', popen)
    monkeypatch.setattr(worker_module, 'STARTUP_RESOURCE_RECHECK_SECONDS', 0.01, raising=False)
    worker = InferenceModelWorkerSupervisor(config, runtime=runtime, model=model,
        cache_root=tmp_path/'cache', run_root=tmp_path/'run', log_root=tmp_path/'logs',
        containment=containment, worker_lifecycle=lifecycle, resource_broker=broker,
        resource_owner_instance_id=owner, startup_timeout_seconds=5, require_linux=False)
    return worker, broker, containment, spawns


def test_transient_final_pressure_waits_with_one_request_and_one_spawn(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    requests = []

    def guard(request):
        requests.append(request.as_dict())
        return 'host_pressure_cpu: transient busy' if len(requests) == 1 else None

    broker.pressure_guard = guard
    try:
        result = worker.start()
        assert result['state'] == 'loaded' and result['healthy']
        assert requests[0] == requests[1], 'waiting must retain immutable request identity'
        assert len(spawns) == 1 and len(broker.active_leases()) == 1
    finally:
        worker.stop()
    assert not containment.active() and not broker.active_leases()


def test_permanent_pressure_expires_without_any_lease_or_spawn(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    monkeypatch.setattr(worker_module, 'MAX_STARTUP_RESOURCE_WAIT_SECONDS', 0.05, raising=False)
    requests = []
    broker.pressure_guard = lambda request: (requests.append(request.request_id) or 'host_pressure_ram: unavailable')
    with pytest.raises(InferenceModelWorkerUnavailable, match='resource admission was rejected'):
        worker.start()
    assert len(requests) >= 2 and len(set(requests)) == 1
    assert not spawns and not containment.active() and not broker.active_leases()


def test_nontransient_capacity_refusal_is_not_retried(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    requests = []
    broker.pressure_guard = lambda request: (requests.append(request.request_id) or 'host_capacity_exceeded: impossible allocation')
    with pytest.raises(InferenceModelWorkerUnavailable, match='host_capacity_exceeded'):
        worker.start()
    assert len(requests) == 1
    assert not spawns and not containment.active() and not broker.active_leases()


def test_stop_interrupts_wait_before_lifecycle_lock_is_available(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    entered = threading.Event()
    broker.pressure_guard = lambda request: (entered.set() or 'host_pressure_cpu: busy')
    with ThreadPoolExecutor(max_workers=2) as pool:
        starting = pool.submit(worker.start)
        assert entered.wait(timeout=3)
        stopping = pool.submit(worker.stop)
        stopping.result(timeout=3)
        with pytest.raises(InferenceModelWorkerUnavailable, match='cancelled'):
            starting.result(timeout=3)
    assert not spawns and not containment.active() and not broker.active_leases()


@pytest.mark.parametrize('stage', ['pressure', 'admission', 'launch_guard'])
def test_request_cancellation_before_spawn_never_strands_a_lease(tmp_path, monkeypatch, stage):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    cancelled = threading.Event()
    if stage == 'admission':
        original = broker.admit

        def admit(*args, **kwargs):
            outcome = original(*args, **kwargs)
            assert outcome.admitted
            cancelled.set()
            return outcome

        monkeypatch.setattr(broker, 'admit', admit)
    elif stage == 'launch_guard':
        original = broker.bind_activity

        def bind(*args, **kwargs):
            value = original(*args, **kwargs)
            cancelled.set()
            return value

        monkeypatch.setattr(broker, 'bind_activity', bind)
    else:
        broker.pressure_guard = lambda request: (cancelled.set() or 'host_pressure_cpu: busy')
    with pytest.raises(InferenceModelWorkerUnavailable, match='cancelled'):
        worker.start(cancellation_requested=cancelled.is_set)
    assert not spawns and not containment.active() and not broker.active_leases()


def test_load_service_cancellation_reaches_actual_fleet_and_startup(tmp_path, monkeypatch):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_inference_model_fleet import _composition, _manager, _configuration as fleet_configuration

    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = fleet_configuration(_port())
    plan = manager.plan_load(config)
    cancelled = threading.Event()
    observations = []

    def guard(request):
        observations.append(request.request_id)
        if not request.request_id.startswith('model-preflight-'):
            cancelled.set()
            return 'host_pressure_cpu: busy'
        return None

    composition[3].pressure_guard = guard
    monkeypatch.setattr(worker_module, 'MAX_STARTUP_RESOURCE_WAIT_SECONDS', 0.05)
    authority = OptionalComponentStateAuthority(tmp_path/'components')
    binding = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager)}['models.fleet']
    context = ApplicationServiceContext('cancel-during-load',
        ApplicationPrincipal.internal('operator', ('models:manage',)), cancel_event=cancelled)
    with pytest.raises(ApplicationServiceError, match='cancelled'):
        binding.handler(context, dict(action='load', configuration=config.as_dict(),
            reviewed_plan_sha256=plan['plan_sha256'], idempotency_key='cancel-during-load', confirmed=True))
    assert any(not key.startswith('model-preflight-') for key in observations)
    assert not composition[3].active_leases() and not manager.containment.active()


def test_resource_wait_does_not_make_one_last_admission_after_expiry(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    monkeypatch.setattr(worker_module, 'MAX_STARTUP_RESOURCE_WAIT_SECONDS', 0.02)
    monkeypatch.setattr(worker_module, 'STARTUP_RESOURCE_RECHECK_SECONDS', 1)
    calls = []
    broker.pressure_guard = lambda request: (
        calls.append(request.request_id) or
        ('host_pressure_cpu: busy' if len(calls) == 1 else None))
    try:
        with pytest.raises(InferenceModelWorkerUnavailable, match='resource admission'):
            worker.start()
    finally:
        worker.stop()
    assert len(calls) == 1
    assert not spawns and not containment.active() and not broker.active_leases()


def test_late_admission_grant_is_released_without_starting_a_child(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    clock = [100.0]
    monkeypatch.setattr(worker_module, 'time', SimpleNamespace(
        monotonic=lambda: clock[0], time_ns=time.time_ns, sleep=time.sleep))
    # Keep the overall deadline open; only the admission window expires.
    worker.startup_timeout_seconds = 60
    original = broker.admit
    granted = []

    def admit(*args, **kwargs):
        outcome = original(*args, **kwargs)
        assert outcome.admitted
        granted.append(outcome.receipt)
        clock[0] += 31
        return outcome

    monkeypatch.setattr(broker, 'admit', admit)
    try:
        with pytest.raises(InferenceModelWorkerUnavailable, match='resource admission'):
            worker.start()
    finally:
        worker.stop()
    assert len(granted) == 1
    assert not spawns and not containment.active() and not broker.active_leases()
    assert worker.worker_lifecycle.get(worker.worker_id).cleanup_verified


def test_cancel_during_runtime_preparation_reserves_no_listener(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    cancelled = threading.Event()
    prepare = worker._prepare_runtime

    def prepare_then_cancel():
        result = prepare()
        cancelled.set()
        return result

    monkeypatch.setattr(worker, '_prepare_runtime', prepare_then_cancel)
    with pytest.raises(InferenceModelWorkerUnavailable, match='cancelled'):
        worker.start(cancellation_requested=cancelled.is_set)
    assert worker.worker_lifecycle.get(worker.worker_id) is None
    assert not spawns and not containment.active() and not broker.active_leases()


@pytest.mark.parametrize('stage', ['resolution', 'owner_lock'])
def test_cancel_before_fleet_ownership_saves_nothing(tmp_path, monkeypatch, stage):
    from agent_rocko.inference_model_fleet import InferenceModelFleetError
    from .test_inference_model_fleet import _composition, _manager, _configuration as fleet_configuration

    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = fleet_configuration(_port())
    plan = manager.plan_load(config)
    cancelled = threading.Event()
    effects = []
    if stage == 'resolution':
        resolve = manager._resolved_plan

        def resolve_then_cancel(*args):
            result = resolve(*args)
            cancelled.set()
            return result

        monkeypatch.setattr(manager, '_resolved_plan', resolve_then_cancel)
    else:
        owner_lock = manager._process_lock

        @contextmanager
        def lock_then_cancel():
            with owner_lock():
                cancelled.set()
                yield

        monkeypatch.setattr(manager, '_process_lock', lock_then_cancel)
    save, reference = manager._save_record, manager._add_artifact_reference
    monkeypatch.setattr(manager, '_save_record', lambda *a, **k: (effects.append('record'), save(*a, **k))[1])
    monkeypatch.setattr(manager, '_add_artifact_reference', lambda *a, **k: (effects.append('artifact'), reference(*a, **k))[1])
    with pytest.raises(InferenceModelFleetError, match='cancelled'):
        manager.load(config, reviewed_plan_sha256=plan['plan_sha256'], idempotency_key='cancel-before-owned',
            principal_id='operator', operation_id='cancel-before-owned', confirmed=True,
            cancellation_requested=cancelled.is_set)
    assert effects == [] and manager._get_record(config.instance_id) is None
    assert composition[2].get(config.component_id) is None
    assert not composition[3].active_leases() and not composition[1].active()


def test_delayed_stop_cannot_stop_the_next_start_attempt(tmp_path, monkeypatch):
    from agent_rocko.inference_model_worker import InferenceModelWorkerConflict

    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    original_lock = worker._lifecycle_lock
    stop_waiting, allow_stop = threading.Event(), threading.Event()
    result = []

    class DelayedStopLock:
        def __enter__(self):
            if threading.current_thread().name == 'delayed-stop':
                stop_waiting.set()
                assert allow_stop.wait(5)
            return original_lock.__enter__()

        def __exit__(self, *args):
            return original_lock.__exit__(*args)

    monkeypatch.setattr(worker, '_lifecycle_lock', DelayedStopLock())

    def stop():
        try:
            result.append(worker.stop())
        except InferenceModelWorkerConflict as error:
            result.append(error)

    thread = threading.Thread(target=stop, name='delayed-stop')
    thread.start()
    assert stop_waiting.wait(3)
    try:
        # Another caller finishes the old stop before a later restart. The
        # delayed caller still owns the old token and must not touch the new one.
        worker.stop()
        assert worker.start()['healthy']
        allow_stop.set()
        thread.join(3)
        assert not thread.is_alive()
        assert len(result) == 1 and isinstance(result[0], InferenceModelWorkerConflict)
        assert worker.status()['healthy'] and len(spawns) == 1
    finally:
        allow_stop.set()
        thread.join(3)
        worker.stop()
    assert not containment.active() and not broker.active_leases()
