"""Contract tests for AR-owned workload limits transferred from Omni."""

from __future__ import annotations

import pytest

from agent_rocko.runtime_limits import (
    place_process_in_workload_cgroup,
    raise_nofile_limit,
    release_empty_workload_cache,
)


def test_unavailable_workload_cgroup_is_an_explicit_degraded_mode(tmp_path):
    result = place_process_in_workload_cgroup(
        123, cgroup_root=tmp_path / "missing"
    )
    assert result == {
        "applied": False,
        "pid": 123,
        "cgroup": None,
        "reason": "workload-cgroup-unavailable",
    }
    assert release_empty_workload_cache(
        cgroup_root=tmp_path / "missing"
    )["reason"] == "workload-cgroup-unavailable"


def test_v1_workload_placement_and_empty_only_cache_release(tmp_path):
    root = tmp_path / "workloads"
    root.mkdir()
    tasks = root / "tasks"
    tasks.write_text("")
    reclaim = root / "memory.force_empty"
    reclaim.write_text("")

    placed = place_process_in_workload_cgroup(4321, cgroup_root=root)
    assert placed["applied"] is True
    assert tasks.read_text() == "4321"
    active = release_empty_workload_cache(cgroup_root=root)
    assert active == {
        "released": False,
        "reason": "workload-processes-active",
        "members": [4321],
    }

    tasks.write_text("")
    released = release_empty_workload_cache(cgroup_root=root)
    assert released == {"released": True, "reason": None, "members": []}
    assert reclaim.read_text() == "0"


def test_v2_workload_placement_prefers_cgroup_procs(tmp_path):
    root = tmp_path / "workloads"
    root.mkdir()
    processes = root / "cgroup.procs"
    processes.write_text("")
    placed = place_process_in_workload_cgroup(987, cgroup_root=root)
    assert placed["applied"] is True
    assert processes.read_text() == "987"


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_invalid_process_identity_is_rejected(value):
    with pytest.raises(ValueError, match="positive integer"):
        place_process_in_workload_cgroup(value)


def test_nofile_result_is_typed_and_invalid_target_is_rejected():
    result = raise_nofile_limit()
    assert set(result) == {"applied", "reason", "soft", "hard"}
    with pytest.raises(ValueError, match="positive integer"):
        raise_nofile_limit(0)
