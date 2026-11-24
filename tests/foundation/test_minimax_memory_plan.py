"""Content/dtype estimates and reservations agree without loading model code."""
import json
from pathlib import Path
import struct

import pytest

from agent_rocko.minimax_memory import minimax_memory_estimate
from agent_rocko.omni_application_services import _minimax_load_request
from tests.foundation.test_omni_runtime_supervisor import _runtime, _FakeMiniMaxSupervisor


def tensor_file(path: Path, *, dtype="F32", elements=1_000_000):
    width = {"F32": 4, "BF16": 2, "I32": 4}[dtype]
    header = json.dumps({"weight": {"dtype": dtype, "shape": [elements],
                                   "data_offsets": [0, elements * width]}}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(header)) + header + bytes(elements * width))


def full_inventory(root, *, elements=1_000_000):
    from agent_rocko.minimax_content import REQUIRED_MINIMAX_FILES
    for name in REQUIRED_MINIMAX_FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".index.json"):
            shard = path.parent / "model.safetensors"
            tensor_file(shard, dtype="BF16" if name.startswith("transformer/") else "F32", elements=elements)
            path.write_text(json.dumps({"weight_map": {"weight": shard.name}}))
        elif name.endswith(".safetensors"):
            tensor_file(path, elements=2)
        else:
            path.write_text("{}")


@pytest.mark.parametrize("bf16", [False, True])
@pytest.mark.parametrize("offload", [False, True])
def test_estimate_counts_selected_dtype_and_staging_even_without_offload(tmp_path, bf16, offload):
    full_inventory(tmp_path)
    estimate = minimax_memory_estimate(tmp_path, bf16=bf16, cpu_offload=offload)
    expected = 4_000_008 if bf16 else 8_000_016
    assert estimate["tensor_bytes"] == expected
    assert estimate["cpu_memory_mb"] * 1024**2 >= expected * 1.15 + estimate["largest_shard_bytes"]
    assert estimate["weight_files"] == 4 and estimate["header_bytes_read"] < 1024
    assert estimate["vram_mb"] >= 22 * 1024 if offload else estimate["vram_mb"] < 22 * 1024


@pytest.mark.parametrize("fault", ["missing", "header_size", "payload", "dtype", "dtype_object", "overlap"])
def test_incomplete_or_unknown_weight_metadata_refuses_before_loading(tmp_path, fault):
    full_inventory(tmp_path, elements=4)
    path = tmp_path / "language_model/model.safetensors"
    if fault == "missing":
        path.unlink()
    if fault == "header_size":
        path.write_bytes(struct.pack("<Q", 9 * 1024**2))
    elif fault == "payload":
        path.write_bytes(path.read_bytes()[:-1])
    elif fault in {"dtype", "dtype_object", "overlap"}:
        raw = path.read_bytes()
        length = struct.unpack("<Q", raw[:8])[0]
        header = json.loads(raw[8:8 + length])
        if fault == "dtype":
            header["weight"]["dtype"] = "unknown"
        elif fault == "dtype_object":
            header["weight"]["dtype"] = {}
        else:
            header["other"] = dict(header["weight"])
        updated = json.dumps(header).encode()
        path.write_bytes(struct.pack("<Q", len(updated)) + updated + raw[8 + length:])
    with pytest.raises(ValueError):
        minimax_memory_estimate(tmp_path, bf16=True, cpu_offload=True)


@pytest.mark.parametrize("offload", [True, False])
def test_backend_keeps_cold_ram_reservation_and_refuses_smaller_override(tmp_path, monkeypatch, offload):
    import agent_rocko.runtime_supervisor as module
    runtime = _runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "minimax_memory_estimate", lambda path, **kwargs:
                        {"cpu_memory_mb": 30000 if kwargs["bf16"] else 45000, "vram_mb": 22528})
    for bf16, expected in [(True, 30000), (False, 45000)]:
        before = len(_FakeMiniMaxSupervisor.instances)
        with pytest.raises(ValueError, match=f"at least {expected}"):
            runtime.minimax_load({"bf16": bf16, "cpu_offload": offload, "cpu_memory_mb": expected - 1})
        assert len(_FakeMiniMaxSupervisor.instances) == before
        loaded = runtime.minimax_load({"bf16": bf16, "cpu_offload": offload})
        child = _FakeMiniMaxSupervisor.instances[-1]
        assert child.kwargs["resource_cpu_memory_mb"] == expected
        assert child.kwargs["resource_vram_mb"] == 22528
        assert loaded["resource_estimate"]["cpu_memory_mb"] == expected
        runtime.minimax_unload()


def test_application_default_does_not_replace_automatic_estimation_with_old_constant():
    request = _minimax_load_request({"request": {}})
    assert "cpu_memory_mb" not in request
    assert request == {"bf16": True, "cpu_offload": True, "reserve_mb": 256}
    assert _minimax_load_request({"request": {"cpu_memory_mb": 30720}})["cpu_memory_mb"] == 30720


@pytest.mark.parametrize("fault", ["missing_shard", "unsafe_index", "empty_index", "walk_error"])
def test_incomplete_inventory_refuses_before_gpu_or_child(tmp_path, monkeypatch, fault):
    import agent_rocko.runtime_supervisor as module
    import agent_rocko.minimax_memory as memory
    runtime = _runtime(tmp_path, monkeypatch)
    root = runtime._minimax_model_path
    index = root / "language_model/model.safetensors.index.json"
    if fault == "missing_shard":
        index.write_text(json.dumps({"weight_map": {"weight": "missing.safetensors"}}))
    elif fault == "unsafe_index":
        index.write_text(json.dumps({"weight_map": {"weight": "../outside.safetensors"}}))
    elif fault == "empty_index":
        index.write_text(json.dumps({"weight_map": {}}))
    else:
        walk = memory.os.walk
        def denied(path, **kwargs):
            yield next(walk(path, followlinks=False))
            kwargs["onerror"](PermissionError("fixture inaccessible subtree"))
        monkeypatch.setattr(memory.os, "walk", denied)
    def no_gpu():
        pytest.fail("Incomplete content must refuse before GPU observation")
    monkeypatch.setattr(module, "observe_nvidia_devices", no_gpu)
    before = len(_FakeMiniMaxSupervisor.instances)
    with pytest.raises(ValueError, match="inventory|index"):
        runtime.minimax_load({})
    assert len(_FakeMiniMaxSupervisor.instances) == before


def test_cpu_offload_ram_cannot_satisfy_minimax_gpu_requirement(tmp_path, monkeypatch):
    import agent_rocko.runtime_supervisor as module
    runtime = _runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "minimax_memory_estimate", lambda *args, **kwargs:
                        {"cpu_memory_mb": 30000, "vram_mb": 22528})
    monkeypatch.setattr(module, "observe_nvidia_devices", lambda: [{"id": "cuda:0",
        "uuid": "GPU-stable", "vram_total_mb": 24000, "vram_free_mb": 20256}])
    before = len(_FakeMiniMaxSupervisor.instances)
    with pytest.raises(RuntimeError, match="CPU memory cannot satisfy"):
        runtime.minimax_load({"cpu_offload": True, "cpu_memory_mb": 30000})
    assert len(_FakeMiniMaxSupervisor.instances) == before
