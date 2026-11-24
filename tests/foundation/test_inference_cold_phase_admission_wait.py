"""Fresh final cold-load admission can wait, while exact ownership remains bounded."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest

from agent_rocko.inference_model_worker import InferenceModelWorkerUnavailable
from .test_inference_startup_admission_wait import setup_worker, worker_module


def pending_phase(broker):
    connection = broker._connect()
    try:
        return connection.execute('SELECT COUNT(*) FROM global_resource_model_load').fetchone()[0]
    finally:
        connection.close()


def test_transient_cold_phase_refusal_rechecks_exact_lease_and_spawns_once(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    receipts = []

    def effect(receipt, **kwargs):
        assert pending_phase(broker) == 1
        receipts.append(receipt.as_dict())
        return 'host_pressure_unknown: counter collection aged out' if len(receipts) == 1 else None

    monkeypatch.setattr(broker, 'effect_headroom', effect)
    try:
        assert worker.start()['healthy']
        assert len(receipts) == 2 and receipts[0] == receipts[1]
        assert len(spawns) == 1 and not pending_phase(broker)
    finally:
        worker.stop()
    assert not containment.active() and not broker.active_leases()


def test_permanent_cold_phase_pressure_expires_and_releases_exact_lease(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    monkeypatch.setattr(worker_module, 'MAX_STARTUP_RESOURCE_WAIT_SECONDS', .05)
    attempts = []
    monkeypatch.setattr(broker, 'effect_headroom', lambda receipt, **kwargs:
                        (attempts.append(receipt.lease_id) or 'host_pressure_ram: wait'))
    with pytest.raises(InferenceModelWorkerUnavailable, match='host_pressure_ram'):
        worker.start()
    assert len(attempts) > 1 and len(set(attempts)) == 1
    assert not pending_phase(broker) and not spawns and not containment.active() and not broker.active_leases()


def test_stop_interrupts_cold_phase_wait_and_clears_reservation(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    entered = threading.Event()
    monkeypatch.setattr(broker, 'effect_headroom', lambda *args, **kwargs:
                        (entered.set() or 'host_pressure_loading: another load'))
    with ThreadPoolExecutor(max_workers=2) as pool:
        starting = pool.submit(worker.start)
        assert entered.wait(3)
        pool.submit(worker.stop).result(3)
        with pytest.raises(InferenceModelWorkerUnavailable, match='cancelled'):
            starting.result(3)
    assert not pending_phase(broker) and not spawns and not containment.active() and not broker.active_leases()


def test_late_cold_phase_success_is_captured_then_cleaned_without_spawn(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    monkeypatch.setattr(worker_module, 'MAX_STARTUP_RESOURCE_WAIT_SECONDS', .02)
    original = broker.acquire_model_load
    acquired = []

    def delayed(*args, **kwargs):
        token = original(*args, **kwargs)
        acquired.append(token)
        time.sleep(.03)
        return token

    monkeypatch.setattr(broker, 'acquire_model_load', delayed)
    try:
        with pytest.raises(InferenceModelWorkerUnavailable, match='wait deadline'):
            worker.start()
    finally:
        worker.stop()
    assert len(acquired) == 1, "the late-success path must actually acquire its phase"
    assert not pending_phase(broker) and not spawns and not containment.active() and not broker.active_leases()


def test_permanent_cold_phase_rejection_is_not_retried(tmp_path, monkeypatch):
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    attempts = []
    monkeypatch.setattr(broker, 'effect_headroom', lambda *args, **kwargs:
                        (attempts.append(1) or 'host_capacity_exceeded: impossible'))
    with pytest.raises(InferenceModelWorkerUnavailable, match='host_capacity_exceeded'):
        worker.start()
    assert attempts == [1]
    assert not pending_phase(broker) and not spawns and not containment.active() and not broker.active_leases()
