from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_rocko.product_resource_policy import (
    ProductHostCapacity,
    ProductResourcePolicyError,
    build_default_product_resource_configuration,
    observe_product_host_capacity,
)


def test_default_policy_is_explicit_conservative_and_component_ready():
    configuration = build_default_product_resource_configuration(
        ProductHostCapacity(8_000, 16 * 1024**3, 128)
    )

    assert configuration.broker_id == "agent-rocko.global-resource-broker/1"
    assert configuration.owner_instance_id == "agent-rocko.local-product"
    assert configuration.budget.total.cpu_millicores == 7_200
    assert configuration.budget.total.ram_bytes == 12 * 1024**3
    assert configuration.budget.total.process_slots == 128
    assert set(configuration.activity_resources) == {
        "component_download",
        "component_probe",
        "component_release",
    }
    assert (
        configuration.activity_resources[
            "component_download"
        ].network_receive_bytes_per_second
        == 64 * 1024**2
    )
    assert configuration.activity_resources["component_probe"].process_slots == 1
    assert (
        configuration.activity_resources[
            "component_release"
        ].io_write_bytes_per_second
        == 64 * 1024**2
    )
    assert configuration.provider_quota_limits == {}
    assert configuration.budget.total.vram_bytes_by_device == {}


@pytest.mark.parametrize(
    "capacity, message",
    [
        (ProductHostCapacity(999, 4 * 1024**3, 16), "one CPU"),
        (ProductHostCapacity(2_000, 2 * 1024**3 - 1, 16), "2 GiB"),
        (ProductHostCapacity(2_000, 4 * 1024**3, 7), "eight process"),
    ],
)
def test_default_policy_refuses_hosts_below_published_minimums(
    capacity: ProductHostCapacity, message: str
):
    with pytest.raises(ProductResourcePolicyError, match=message):
        build_default_product_resource_configuration(capacity)


def test_host_observation_honors_cgroup_limits(tmp_path: Path):
    (tmp_path / "cpu.max").write_text("200000 100000\n", encoding="ascii")
    (tmp_path / "memory.max").write_text(str(4 * 1024**3), encoding="ascii")
    (tmp_path / "pids.max").write_text("64\n", encoding="ascii")

    def sysconf(name: str) -> int:
        return 4096 if name == "SC_PAGE_SIZE" else 4 * 1024**3 // 4096

    with (
        patch.object(os, "sched_getaffinity", return_value={0, 1, 2, 3}, create=True),
        patch.object(os, "sysconf", side_effect=sysconf, create=True),
    ):
        capacity = observe_product_host_capacity(
            cgroup_root=tmp_path, gpu_observer=lambda: []
        )

    assert capacity == ProductHostCapacity(2_000, 4 * 1024**3, 64)


def test_host_observation_rejects_malformed_kernel_limits(tmp_path: Path):
    (tmp_path / "cpu.max").write_text("broken\n", encoding="ascii")
    with (
        patch.object(os, "sched_getaffinity", return_value={0, 1}, create=True),
        patch.object(os, "sysconf", return_value=4096, create=True),
    ):
        # A one-token cpu.max is ignored because it is not a cgroup-v2 tuple.
        assert (
            observe_product_host_capacity(
                cgroup_root=tmp_path, gpu_observer=lambda: []
            ).cpu_millicores
            == 2_000
        )

    (tmp_path / "cpu.max").write_text("broken 100000\n", encoding="ascii")
    with patch.object(os, "sched_getaffinity", return_value={0, 1}, create=True):
        with pytest.raises(ProductResourcePolicyError, match="cpu.max"):
            observe_product_host_capacity(
                cgroup_root=tmp_path, gpu_observer=lambda: []
            )


def test_default_policy_reserves_stable_gpu_capacity_with_safety_headroom():
    gib = 1024**3
    configuration = build_default_product_resource_configuration(
        ProductHostCapacity(
            8_000,
            16 * gib,
            128,
            {"GPU-stable-a": 24 * gib},
        )
    )
    assert configuration.budget.total.vram_bytes_by_device == {
        "GPU-stable-a": 24 * gib - 512 * 1024**2
    }
    assert configuration.budget.interactive_reserve.vram_bytes_by_device == {}
    assert configuration.budget.recovery_reserve.vram_bytes_by_device == {}
