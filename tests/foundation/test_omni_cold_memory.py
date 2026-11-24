"""Standalone cold headroom, complete metadata and pre-dispatch boundaries."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.omni_cold_memory import standalone_cold_memory_estimate
from agent_rocko.omni_private_worker import OmniWorkerLaunchConfiguration, OmniPrivateWorkerUnavailable
from tests.foundation.test_omni_private_worker import _manager, _placement, _free_managed_port
from tests.foundation.test_omni_family_content_preflight import publish

GIB = 1024**3


def model_root(tmp_path, monkeypatch, *, source_bytes=26 * GIB):
    root = tmp_path / "model"
    root.mkdir()
    (root / "config.json").write_text(json.dumps({"torch_dtype": "float32"}))
    weight = root / "pytorch_model.bin"
    weight.write_bytes(b"metadata fixture only")
    original_stat = Path.stat
    original_open = Path.open
    def stat(path, *args, **kwargs):
        info = original_stat(path, *args, **kwargs)
        if path == weight:
            return SimpleNamespace(st_size=source_bytes, st_mode=info.st_mode,
                                   st_mtime_ns=info.st_mtime_ns, st_ino=info.st_ino)
        return info
    def read(path, *args, **kwargs):
        if path == weight:
            pytest.fail("Memory planning must not deserialize or hash weight bytes")
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "open", read)
    return root


def estimate(root, **kwargs):
    return standalone_cold_memory_estimate(root, precision=kwargs.get("precision", "bf16"),
        device=kwargs.get("device", "cuda:0"), minimum_cpu_memory_mb=kwargs.get("minimum", 2048))


def test_large_gpu_only_checkpoint_accounts_for_cold_memory_without_reading_weights(tmp_path, monkeypatch):
    root = model_root(tmp_path, monkeypatch)
    small = estimate(root)
    assert small["checkpoint_bytes"] == 26 * GIB
    assert small["selected_dtype_bytes_estimate"] == 52 * GIB
    assert small["cpu_memory_mb"] > 42 * 1024
    assert estimate(root, precision="fp32")["cpu_memory_mb"] > small["cpu_memory_mb"]
    assert estimate(root, device="cpu", precision="auto")["cpu_memory_mb"] == estimate(root, precision="fp32")["cpu_memory_mb"]
    assert estimate(root, minimum=50000)["cpu_memory_mb"] >= 50000 + 26 * 1024
    config = root / "config.json"
    config.write_text(json.dumps({"torch_dtype": "float32", "quantization_config": {"bits": 4}}))
    assert estimate(root)["cpu_memory_mb"] >= small["cpu_memory_mb"], "quantized metadata must not claim unproven cold savings"


@pytest.mark.parametrize("fault", ["missing", "escape", "indexless", "walk", "oversized"])
def test_incomplete_or_unreadable_inventory_refuses(tmp_path, monkeypatch, fault):
    import agent_rocko.omni_cold_memory as module
    root = model_root(tmp_path, monkeypatch)
    if fault in {"missing", "escape"}:
        (root / "pytorch_model.bin").unlink()
        (root / "pytorch_model.bin.index.json").write_text(json.dumps({"weight_map": {
            "weight": "missing.bin" if fault == "missing" else "../outside.bin"}}))
    elif fault == "indexless":
        (root / "pytorch_model.bin").unlink()
        (root / "pytorch_model-00002-of-00002.bin").write_bytes(b"second shard")
    elif fault == "walk":
        def denied(path, **kwargs):
            kwargs["onerror"](PermissionError("fixture"))
            yield
        monkeypatch.setattr(module.os, "walk", denied)
    else:
        (root / "config.json").write_bytes(b" " * (2 * 1024**2 + 1))
    with pytest.raises((ValueError, OSError)):
        estimate(root)


def configuration():
    return OmniWorkerLaunchConfiguration(instance_id="cold-test", engine_id="anygpt", variant_id="chat",
        port=_free_managed_port(), placement_plan=_placement("anygpt", "chat", memory_mb=2048), precision="bf16")


def prepared(tmp_path):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    model, manifest = publish(manager, "anygpt", "chat")
    return manager, model, manifest, broker


def test_constructor_estimate_failure_releases_pending_identity(tmp_path, monkeypatch):
    manager, model, manifest, broker = prepared(tmp_path)
    (model / "config.json").write_bytes(b"[{")  # Same published size; fails metadata parsing.
    config = configuration()
    for _ in range(2):
        with pytest.raises(ValueError):
            manager.start(config)
        assert manager._pending == {} and manager.list() == ()
    assert broker.snapshot()["active_count"] == 0


def test_manager_preserves_reservation_and_keeps_larger_cold_requirement(tmp_path, monkeypatch):
    manager, model, manifest, broker = prepared(tmp_path)
    worker = manager._supervisor(configuration())
    assert worker._cold_memory_estimate["checkpoint_bytes"] > 0
    worker._worker_snapshot = SimpleNamespace(generation=1)
    request = worker._resource_request()
    assert request.requested.ram_bytes == worker.configuration.cpu_memory_mb * 1024**2
    assert worker._cold_ram_bytes == worker._cold_memory_estimate["cpu_memory_mb"] * 1024**2
    assert worker._cold_ram_bytes > request.requested.ram_bytes


@pytest.mark.parametrize("failure", ["changed_content", "fresh_host_refusal", "uncertain_response"])
def test_cold_load_keeps_exact_lease_and_dispatch_boundaries(tmp_path, monkeypatch, failure):
    manager, model, manifest, broker = prepared(tmp_path)
    worker = manager._supervisor(configuration())
    worker._worker_snapshot = SimpleNamespace(generation=1)
    request = worker._resource_request()
    admitted = broker.admit(request, now_ns=request.submitted_at_ns)
    assert admitted.admitted
    worker._resource_receipt = admitted.receipt
    monkeypatch.setattr(worker, "_renew_resources", lambda: None)
    monkeypatch.setattr(worker.worker_lifecycle, "get", lambda *args: SimpleNamespace(state="ready", generation=1))
    monkeypatch.setattr(worker, "_transition", lambda *args: None)
    monkeypatch.setattr(worker, "_degrade", lambda *args: None)
    calls = []
    def post(*args, **kwargs):
        calls.append(args)
        raise TimeoutError("unknown native allocation outcome")
    monkeypatch.setattr(worker._client, "post", post)
    if failure == "changed_content":
        (model / "config.json").write_text("{ ")
        expected = ValueError
    elif failure == "fresh_host_refusal":
        def guard(req):
            from dataclasses import replace
            assert replace(req, requested=admitted.receipt.request.requested) == admitted.receipt.request
            assert req.requested.ram_bytes == worker._cold_ram_bytes
            assert req.requested.ram_bytes > admitted.receipt.request.requested.ram_bytes
            return "host_pressure_memory: fixture Windows headroom is insufficient"
        from tests.foundation.test_omni_load_resource_wait import clock
        clock(monkeypatch)
        broker.pressure_guard = guard
        expected = OmniPrivateWorkerUnavailable
    else:
        expected = TimeoutError
    with pytest.raises(expected):
        worker.load()
    assert bool(calls) == (failure == "uncertain_response")
    assert (broker.model_load_phase(admitted.receipt) is not None) == (failure == "uncertain_response")
    assert worker._resource_receipt == admitted.receipt
    assert broker.lease_view(admitted.receipt.lease_id).receipt == admitted.receipt


def test_cold_requirement_uses_real_guard_without_rebooking_or_weakening_floor(tmp_path):
    from agent_rocko.host_resource_pressure import HostResourcePressureGuard
    from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
    from tests.foundation.test_model_load_admission import setup_broker
    from tests.foundation.test_host_pressure_admission import sample
    broker, receipt, _ = setup_broker(tmp_path)
    observed = []
    free = [3 * GIB]
    def observe():
        observed.append(free[0])
        return sample(ram=free[0])
    broker.pressure_guard = HostResourcePressureGuard(host_observer=observe)
    with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_ram"):
        broker.acquire_model_load(receipt, now_ns=101, required_ram_bytes=4 * GIB)
    assert broker.model_load_phase(receipt) is None
    assert broker.lease_view(receipt.lease_id).receipt == receipt
    free[0] = 8 * GIB
    token = broker.acquire_model_load(receipt, now_ns=102, required_ram_bytes=4 * GIB)
    assert broker.lease_view(receipt.lease_id).receipt == receipt
    assert broker.snapshot()["active_count"] == 2
    broker.release_model_load(receipt, token)
    floor = []
    broker.pressure_guard = lambda request: floor.append(request.requested.ram_bytes)
    token = broker.acquire_model_load(receipt, now_ns=103, required_ram_bytes=1)
    assert floor == [receipt.request.requested.ram_bytes]
    broker.release_model_load(receipt, token)
    assert observed == [3 * GIB, 8 * GIB]


@pytest.mark.parametrize("value", [True, 0, -1, 1.5, 1024**4 + 1])
def test_invalid_cold_requirement_leaves_no_phase_or_lease_changes(tmp_path, value):
    from tests.foundation.test_model_load_admission import setup_broker
    broker, receipt, _ = setup_broker(tmp_path)
    broker.pressure_guard = lambda request: pytest.fail("invalid input reached observer")
    with pytest.raises(ValueError, match="required_ram_bytes"):
        broker.acquire_model_load(receipt, now_ns=101, required_ram_bytes=value)
    assert broker.model_load_phase(receipt) is None
    assert broker.lease_view(receipt.lease_id).receipt == receipt
