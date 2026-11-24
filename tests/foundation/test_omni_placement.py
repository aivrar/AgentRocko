"""Tests for AR-owned, no-weight Omni placement planning."""

from __future__ import annotations

import pytest

from agent_rocko.omni_placement import analyze_omni_placement


def _devices() -> list[dict[str, object]]:
    return [
        {
            "id": "cuda:0",
            "uuid": "GPU-primary",
            "name": "RTX 3090",
            "vram_free_mb": 20_000,
            "compute_pids": [101, 202],
        },
        {
            "id": "cuda:1",
            "uuid": "GPU-secondary",
            "name": "RTX 3060",
            "vram_free_mb": 10_000,
            "compute_pids": [],
        },
    ]


def _analyze(
    *,
    family: str,
    estimate: int | None = 8_000,
    placement: dict[str, object] | None = None,
    devices: list[dict[str, object]] | None = None,
    available_worker_memory_mb: int = 0,
) -> dict[str, object]:
    return analyze_omni_placement(
        model="qualification-model",
        variant="current",
        placement_family=family,
        estimated_vram_mb=estimate,
        legacy_device=None,
        placement=placement,
        devices=_devices() if devices is None else devices,
        managed_pids={101},
        available_worker_memory_mb=available_worker_memory_mb,
    )


def test_single_gpu_does_not_count_unused_cpu_capacity():
    result = _analyze(family="standalone_sharding", estimate=61000,
                      placement={"mode": "single", "allow_cpu": True, "cpu_memory_mb": 50000},
                      available_worker_memory_mb=50000)
    assert not result["valid"]
    assert any("Single GPU maps all weights" in item for item in result["blockers"])
    assert any("Estimated requirement" in item for item in result["blockers"])
    assert result["hf_device_map"] == "cuda:0"


@pytest.mark.parametrize("mode", ["manual", "auto"])
def test_qwen7_nf4_offload_is_refused_before_weight_loading(mode):
    result = analyze_omni_placement(
        model="qwen_omni_7b", variant="base", placement_family="standalone_sharding",
        estimated_vram_mb=16000, legacy_device=None, devices=_devices(),
        available_worker_memory_mb=40000,
        placement={"mode": mode, "eligible_devices": ["GPU-primary"],
                   "allow_cpu": True, "cpu_memory_mb": 40000,
                   "device_map": {"model": "GPU-primary", "head": "cpu"}},
    )
    assert not result["valid"]
    assert any("NF4 cannot use CPU/disk offload" in item for item in result["blockers"])


def test_dedicated_worker_selects_one_gpu_and_never_emits_hf_sharding():
    result = _analyze(
        family="dedicated_single_device",
        placement={
            "mode": "single",
            "primary_device": "GPU-secondary",
            "reserve_mb": 1_000,
        },
    )
    assert result["valid"] is True
    assert result["primary_device"] == "cuda:1"
    assert result["gpu_pool"] == ["cuda:1"]
    assert result["budgets_mb"] == {"cuda:1": 9_000}
    assert result["worker_device"] == "cuda:0"
    assert result["hf_device_map"] is None
    assert result["component_device_map"] == {}


def test_standalone_auto_sharding_uses_multiple_gpus_until_capacity_is_met():
    result = _analyze(
        family="standalone_sharding",
        estimate=24_000,
        placement={"mode": "auto", "reserve_mb": 1_000},
    )
    assert result["valid"] is True
    assert result["gpu_pool"] == ["cuda:0", "cuda:1"]
    assert result["gpu_device_map"] == {
        "cuda:0": "cuda:0",
        "cuda:1": "cuda:1",
    }
    assert result["logical_max_memory_mb"] == {
        "cuda:0": 19_000,
        "cuda:1": 9_000,
    }
    assert result["hf_device_map"] == "auto"
    assert result["external_compute_pids"] == {"cuda:0": [202]}


def test_dedicated_worker_rejects_auto_multi_gpu_placement():
    result = _analyze(
        family="dedicated_single_device",
        estimate=24_000,
        placement={"mode": "auto", "reserve_mb": 1_000},
    )
    assert result["valid"] is False
    assert "dedicated audio workers require single placement mode" in result["blockers"]
    assert result["hf_device_map"] is None


def test_component_split_returns_physical_component_pool_not_layer_map():
    result = _analyze(
        family="component_split",
        estimate=24_000,
        placement={"mode": "auto", "reserve_mb": 1_000},
    )
    assert result["valid"] is True
    assert result["component_devices"] == ["cuda:0", "cuda:1"]
    assert result["component_device_map"] == {}
    assert result["hf_device_map"] is None
    assert any("not layer sharding" in warning for warning in result["warnings"])


def test_manual_standalone_map_is_translated_to_worker_logical_devices():
    result = _analyze(
        family="standalone_sharding",
        estimate=20_000,
        placement={
            "mode": "manual",
            "eligible_devices": ["GPU-primary", "GPU-secondary"],
            "reserve_mb": 1_000,
            "device_map": {
                "language_model": "GPU-primary",
                "audio_tower": "cuda:1",
            },
        },
    )
    assert result["valid"] is True
    assert result["hf_device_map"] == {
        "language_model": "cuda:0",
        "audio_tower": "cuda:1",
    }
    assert result["component_device_map"] == {}


def test_manual_component_map_remains_physical_and_rejects_unknown_target():
    valid = _analyze(
        family="component_split",
        estimate=20_000,
        placement={
            "mode": "manual",
            "eligible_devices": ["cuda:0", "cuda:1"],
            "reserve_mb": 1_000,
            "component_map": {"diffusion": "GPU-primary", "vae": "cuda:1"},
        },
    )
    assert valid["valid"] is True
    assert valid["component_device_map"] == {
        "diffusion": "cuda:0",
        "vae": "cuda:1",
    }
    assert valid["hf_device_map"] is None

    invalid = _analyze(
        family="component_split",
        placement={
            "mode": "manual",
            "eligible_devices": ["cuda:0"],
            "component_map": {"diffusion": "cuda:9"},
        },
    )
    assert invalid["valid"] is False
    assert any("component diffusion" in item for item in invalid["blockers"])


def test_explicit_cpu_placement_obeys_safe_worker_memory_budget():
    result = _analyze(
        family="dedicated_single_device",
        estimate=6_000,
        placement={
            "mode": "single",
            "primary_device": "cpu",
            "cpu_memory_mb": 8_000,
        },
        available_worker_memory_mb=10_000,
    )
    assert result["valid"] is True
    assert result["primary_device"] == "cpu"
    assert result["worker_device"] == "cpu"
    assert result["hf_device_map"] is None
    assert result["logical_max_memory_mb"] == {"cpu": 8_000}


def test_primary_outside_eligibility_is_blocked_without_crashing():
    result = _analyze(
        family="standalone_sharding",
        placement={
            "mode": "single",
            "primary_device": "cuda:0",
            "eligible_devices": ["cuda:1"],
        },
    )
    assert result["valid"] is False
    assert "primary_device must be included in eligible_devices" in result["blockers"]


@pytest.mark.parametrize(
    ("placement", "message"),
    [
        ({"eligible_devices": "cuda:0"}, "eligible_devices must be a list"),
        ({"allow_cpu": "false"}, "allow_cpu must be a boolean"),
        ({"device_reserve_mb": []}, "device_reserve_mb must be an object"),
    ],
)
def test_malformed_placement_contract_is_rejected(placement, message):
    with pytest.raises(ValueError, match=message):
        _analyze(family="standalone_sharding", placement=placement)


def test_duplicate_stable_gpu_identity_is_rejected():
    devices = _devices()
    devices[1]["uuid"] = "GPU-primary"
    with pytest.raises(ValueError, match="duplicate CUDA device identity"):
        _analyze(family="standalone_sharding", devices=devices)
