"""Public cancellation and resource relief while real private workers wait."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.omni_application_services import build_omni_generation_application_service_binding
from agent_rocko.omni_private_worker import OmniPrivateWorkerCancelledBeforeEffect, OmniPrivateWorkerResourceDeferred
from tests.foundation.test_omni_application_services import _context, _generic_payload, _generic_system
from tests.foundation.test_omni_private_worker import _manager, _configuration, _audio_lab_configuration


@pytest.mark.parametrize("resume", [False, True])
def test_public_cancel_fences_actual_wait_and_resume_before_dispatch(tmp_path, monkeypatch, resume):
    _, _, artifacts, operations, source = _generic_system(tmp_path / "app")
    manager, containment, _, broker = _manager(tmp_path / "runtime")
    config = _audio_lab_configuration()
    manager.start(config)
    manager.load(config.worker_id)
    worker = manager._require_worker(config.worker_id)
    registry = build_application_service_registry((build_omni_generation_application_service_binding(
        None, artifacts, operations, generic_manager=manager),))
    payload = _generic_payload(source.artifact_id, worker_id=config.worker_id)
    entered, released = threading.Event(), threading.Event()
    calls = []
    real_post = worker._client.post
    def post(path, *args, **kwargs):
        calls.append(path)
        return real_post(path, *args, **kwargs)
    monkeypatch.setattr(worker._client, "post", post)
    if resume:
        monkeypatch.setattr("agent_rocko.omni_private_worker.RESOURCE_WAIT_SECONDS", 0)
        broker.pressure_guard = lambda _: "host_pressure_ram"
        assert registry.invoke("omni.generate", _context(), payload).status == 503
    monkeypatch.setattr("agent_rocko.omni_private_worker.RESOURCE_WAIT_SECONDS", 3)
    def pressure(_):
        entered.set()
        assert released.wait(5)
        return None  # pressure clears at the same boundary as public Cancel
    broker.pressure_guard = pressure
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(registry.invoke, "omni.generate", _context(), payload)
            try:
                assert entered.wait(5)
                cancelled = registry.invoke("omni.generate", _context(), {
                    "action": "cancel", "operation_id": payload["operation_id"], "engine_id": "audio_lab"})
                assert cancelled.ok
                assert cancelled.result["operation"]["state"] == "cancelled"
                assert cancelled.result["runtime"]["cancelled_before_effect"] is True
            finally:
                released.set()
            result = running.result(timeout=5)
        assert result.ok and result.result["state"] == "cancelled"
        assert operations.load("omni:" + payload["operation_id"]).document["state"] == "cancelled"
        assert calls == []  # no cancel-clear or inference, and no native abort
        assert not worker._invocation_cancels
        broker.pressure_guard = None
        assert registry.invoke("omni.generate", _context(), payload).result["state"] == "cancelled"
    finally:
        released.set()
        manager.stop(config.worker_id)
    assert not containment.active()


@pytest.mark.parametrize("reload", [False, True])
def test_wait_releases_lock_for_unload_and_cannot_cross_model_replacement(tmp_path, monkeypatch, reload):
    manager, containment, _, broker = _manager(tmp_path)
    config = _configuration()
    manager.start(config)
    manager.load(config.worker_id)
    entered = threading.Event()
    def pressure(_):
        entered.set()
        return "host_pressure_cpu"
    broker.pressure_guard = pressure
    monkeypatch.setattr("agent_rocko.omni_private_worker.RESOURCE_WAIT_SECONDS", 30)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(manager.invoke, config.worker_id, invocation_id="wait-unload",
                                  mode="chat", payload={"text": "no generation"}, timeout_seconds=5)
            assert entered.wait(3)
            # Under the former in-lock wait this would block for the 5-second
            # invocation deadline. No real load, GPU, or stress measurement.
            assert pool.submit(manager.unload, config.worker_id).result(timeout=2)["unloaded"]
            broker.pressure_guard = None
            if reload:
                assert manager.load(config.worker_id)["loaded"]
            with pytest.raises(OmniPrivateWorkerResourceDeferred, match="worker_changed"):
                pending.result(timeout=3)
    finally:
        manager.stop(config.worker_id)
    assert not containment.active()


def test_multiple_pending_calls_can_be_cancelled_during_lock_acquisition(tmp_path):
    manager, containment, _, _ = _manager(tmp_path)
    config = _configuration()
    manager.start(config)
    manager.load(config.worker_id)
    worker = manager._require_worker(config.worker_id)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            with worker._operation_lock:
                futures = [pool.submit(manager.invoke, config.worker_id, invocation_id=name,
                                       mode="chat", payload={"text": "not dispatched"}, timeout_seconds=5)
                           for name in ("wait-one", "wait-two")]
                until = time.monotonic() + 3
                while len(worker._invocation_cancels) != 2 and time.monotonic() < until:
                    time.sleep(.01)
                assert len(worker._invocation_cancels) == 2
                for name in ("wait-one", "wait-two"):
                    assert manager.abort(config.worker_id, name)["cancelled_before_effect"]
                for future in futures:
                    with pytest.raises(OmniPrivateWorkerCancelledBeforeEffect):
                        future.result(timeout=1)
            assert not worker._invocation_cancels
    finally:
        manager.stop(config.worker_id)
    assert not containment.active()


def test_ranked_transaction_refuses_pressure_without_waiting_inside_outer_lock(tmp_path, monkeypatch):
    manager, containment, _, broker = _manager(tmp_path)
    config = _audio_lab_configuration()
    manager.start(config)
    manager.load(config.worker_id)
    broker.pressure_guard = lambda _: "host_pressure_cpu"
    monkeypatch.setattr("agent_rocko.omni_private_worker.RESOURCE_WAIT_SECONDS", 30)
    try:
        with manager.audio_lab_ranked_session(config.worker_id, timeout_seconds=2):
            started = time.monotonic()
            with pytest.raises(OmniPrivateWorkerResourceDeferred):
                manager.invoke(config.worker_id, invocation_id="ranked-wait", mode="generate",
                               payload={"prompt": "no effect"}, timeout_seconds=5)
            assert time.monotonic() - started < 2
        broker.pressure_guard = None
        assert manager.unload(config.worker_id)["unloaded"]
    finally:
        manager.stop(config.worker_id)
    assert not containment.active()
