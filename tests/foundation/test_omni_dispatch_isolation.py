"""One worker's cleanup cannot block independent work or spend stale headroom."""
from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.omni_private_worker import (
    OmniPrivateWorkerConflict, OmniPrivateWorkerResourceDeferred,
)
from tests.foundation.test_omni_private_worker import _manager, _configuration


@pytest.mark.parametrize("failed_load", [False, True])
@pytest.mark.parametrize("stop_fails", [False, True])
def test_retirement_retains_exact_owner_without_blocking_other_workers(tmp_path, failed_load, stop_fails):
    manager, _, _, _ = _manager(tmp_path)
    first, second = _configuration(instance_id="first"), _configuration(instance_id="second")
    entered, finish = threading.Event(), threading.Event()
    calls = []
    snapshot = SimpleNamespace(state="degraded", failure_code="worker.load_failed")

    def stop():
        calls.append("stop")
        entered.set()
        assert finish.wait(5)
        if stop_fails:
            raise RuntimeError("cleanup unknown")
        return {"clean": True}

    def load(_, **_options):
        raise RuntimeError("native allocation failed")

    worker = SimpleNamespace(worker_id=first.worker_id, configuration=first, stop=stop, load=load,
        worker_lifecycle=SimpleNamespace(get=lambda _: snapshot),
        status=lambda: pytest.fail("retiring worker must not be probed"))
    other = SimpleNamespace(worker_id=second.worker_id, configuration=second,
        status=lambda: {"worker_id": second.worker_id, "state": "loaded"},
        abort=lambda invocation: {"cancel": invocation})
    manager._workers.update({first.worker_id: worker, second.worker_id: other})
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(manager.load if failed_load else manager.stop, first.worker_id)
        try:
            assert entered.wait(3)
            assert pool.submit(manager.status, second.worker_id).result(1)["state"] == "loaded"
            assert pool.submit(manager.abort, second.worker_id, "other-job").result(1) == {"cancel": "other-job"}
            rows = pool.submit(manager.list).result(1)
            assert next(row for row in rows if row["worker_id"] == first.worker_id)["state"] == "stopping"
            assert manager.status(first.worker_id)["cleanup_verified"] is False
            with pytest.raises(OmniPrivateWorkerConflict, match="already in progress"):
                manager.stop(first.worker_id)
            with pytest.raises(OmniPrivateWorkerConflict, match="stopping"):
                manager.start(first)
            with pytest.raises(OmniPrivateWorkerConflict, match="stopping"):
                manager.load(first.worker_id)
            assert manager._workers[first.worker_id] is worker
            with pytest.raises(OmniPrivateWorkerConflict):
                with manager.asset_mutation(first.engine_id):
                    pytest.fail("retiring assets were released")
        finally:
            finish.set()
        if failed_load or stop_fails:
            with pytest.raises((RuntimeError, OmniPrivateWorkerConflict)):
                running.result(3)
        else:
            assert running.result(3)["clean"]
    assert calls == ["stop"] and not manager._retiring
    assert manager._workers.get(first.worker_id) is (worker if stop_fails else None)
    assert manager._workers[second.worker_id] is other


def test_late_failed_load_cleanup_never_stops_replacement(tmp_path):
    manager, _, _, _ = _manager(tmp_path)
    config = _configuration()
    replacement = SimpleNamespace(configuration=config, stop=lambda: pytest.fail("replacement stopped"))
    manager._workers[config.worker_id] = replacement
    with pytest.raises(OmniPrivateWorkerConflict, match="incarnation changed"):
        manager._retire_worker(config.worker_id, expected=object())
    assert manager._workers[config.worker_id] is replacement and not manager._retiring


@pytest.mark.parametrize("becomes_busy", [False, True])
def test_final_headroom_follows_private_reads_with_one_probe(tmp_path, monkeypatch, becomes_busy):
    manager, containment, _, broker = _manager(tmp_path)
    config = _configuration()
    manager.start(config)
    manager.load(config.worker_id)
    worker = manager._require_worker(config.worker_id)
    order = []
    real_post = worker._client.post
    def prerequisite(**kwargs):
        order.append("private-prerequisite")
    def pressure(_):
        order.append("headroom")
        return "host_pressure_ram" if becomes_busy and "private-prerequisite" in order else None
    def post(route, *args, **kwargs):
        order.append("dispatch")
        return real_post(route, *args, **kwargs)
    monkeypatch.setattr(worker, "validate_mode_prerequisites", prerequisite)
    monkeypatch.setattr(worker._client, "post", post)
    monkeypatch.setattr("agent_rocko.omni_private_worker.RESOURCE_WAIT_SECONDS", 0)
    broker.pressure_guard = pressure
    try:
        if becomes_busy:
            with pytest.raises(OmniPrivateWorkerResourceDeferred, match="host_pressure_ram"):
                manager.invoke(config.worker_id, invocation_id="current-pressure", mode="chat", payload={"text": "hello"})
            assert order == ["private-prerequisite", "headroom"]
        else:
            result = manager.invoke(config.worker_id, invocation_id="healthy", mode="chat", payload={"text": "hello"})
            assert result["result"]
            assert order == ["private-prerequisite", "headroom", "dispatch"]
        assert not worker._invocation_cancels
    finally:
        manager.stop(config.worker_id)
    assert not containment.active()
