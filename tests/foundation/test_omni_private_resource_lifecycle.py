from __future__ import annotations

import sys
import time

import pytest

import agent_rocko.omni_runtime_supervisor as supervisor_module
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.omni_runtime_supervisor import (
    MAX_MINIMAX_WORKER_RESPONSE_BYTES,
    MiniMaxMusic3Supervisor,
)
from agent_rocko.private_worker_lifecycle import (
    PrivateWorkerLifecycleAuthority,
    minimax_music3_worker_definition,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


GIB = 1024**3


def test_minimax_private_response_is_bounded_before_read(tmp_path, monkeypatch):
    supervisor = MiniMaxMusic3Supervisor(
        source_root=tmp_path,
        placement_plan={},
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        port=18291,
    )

    class Response:
        headers = {"Content-Length": str(MAX_MINIMAX_WORKER_RESPONSE_BYTES + 1)}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _maximum):
            raise AssertionError("oversized response body must not be read")

    monkeypatch.setattr(
        supervisor_module.urllib.request, "urlopen", lambda *_args, **_kwargs: Response()
    )
    with pytest.raises(RuntimeError, match="byte limit"):
        supervisor._request("/health", timeout=1)


def _vector(*, cpu=0, ram=0, processes=0, io=0, vram=None):
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=processes,
        io_read_bytes_per_second=io,
        io_write_bytes_per_second=io,
        vram_bytes_by_device=vram or {},
    )


def test_minimax_process_resource_and_listener_ownership_release_together(tmp_path):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-minimax-resource-test",
    )
    lifecycle = PrivateWorkerLifecycleAuthority(
        tmp_path / "private-workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id="distro-minimax-resource-test",
    )
    broker = GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(
            total=_vector(
                cpu=4_000,
                ram=32 * GIB,
                processes=16,
                io=128 * 1024**2,
                vram={"GPU-stable": 24 * GIB},
            ),
            interactive_reserve=_vector(cpu=100, ram=GIB, processes=1),
            recovery_reserve=_vector(cpu=100, ram=GIB, processes=1),
        ),
    )
    supervisor = MiniMaxMusic3Supervisor(
        source_root=tmp_path,
        placement_plan={},
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        port=18291,
        containment=containment,
        worker_lifecycle=lifecycle,
        resource_broker=broker,
        resource_owner_instance_id="distro-minimax-resource-test",
        resource_cpu_memory_mb=2 * 1024,
        resource_vram_mb=22 * 1024,
    )
    reserved = lifecycle.reserve(
        minimax_music3_worker_definition(18291, resource_governed=True),
        holder_id="runtime-supervisor",
        operation_id="runtime-omni-minimax-music3",
        command_id="reserve-minimax-resource-test",
        observed_at_ns=max(time.time_ns(), 1),
    )
    supervisor._worker_snapshot = reserved
    supervisor._admit_resources("GPU-stable")
    first_expiry = supervisor._resource_receipt.expires_at_ns
    supervisor._renew_resources()
    assert supervisor._resource_receipt.expires_at_ns > first_expiry
    process, record = containment.launch(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        component_id="omni-minimax-music3",
        operation_id="runtime-omni-minimax-music3",
        cwd=tmp_path,
        observed_at_ns=max(time.time_ns(), 1),
    )
    supervisor._contained_record = record
    supervisor._worker_snapshot = lifecycle.attach_process(
        "omni-minimax-music3",
        record,
        expected_generation=reserved.generation,
        command_id="attach-minimax-resource-test",
        observed_at_ns=max(time.time_ns(), 1),
    )
    supervisor._bind_resource_process()
    assert broker.snapshot()["active_process_count"] == 1
    assert broker.snapshot()["active_count"] == 1

    lifecycle.stop_worker(
        "omni-minimax-music3", observed_at_ns=max(time.time_ns(), 1)
    )
    process.wait(timeout=10)
    supervisor._worker_snapshot = lifecycle.get("omni-minimax-music3")
    supervisor._contained_record = None
    supervisor._release_resources()
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_process_count"] == 0
    assert lifecycle.get("omni-minimax-music3").cleanup_verified
    assert containment.active() == ()


@pytest.mark.parametrize("mode", ["clears", "capacity", "cancel", "deadline"])
def test_minimax_admission_wait_is_bounded_and_effect_free(tmp_path, monkeypatch, mode):
    from types import SimpleNamespace
    supervisor = MiniMaxMusic3Supervisor(source_root=tmp_path, placement_plan={},
        state_root=tmp_path / "state", cache_root=tmp_path / "cache",
        run_root=tmp_path / "run", log_root=tmp_path / "logs")
    calls, waits = [], []
    clock = [0.0]
    receipt = object()
    def admit(request, *, now_ns):
        calls.append(request)
        assert now_ns >= request.submitted_at_ns
        assert supervisor._process is None
        accepted = mode == "clears" and len(calls) == 2
        return SimpleNamespace(admitted=accepted, receipt=receipt if accepted else None,
            reason=None if accepted else ("insufficient_resources" if mode == "capacity"
                                         else "host_pressure_unknown: cold counters"))
    def wait(seconds):
        waits.append(seconds)
        clock[0] += seconds
        if mode == "cancel":
            supervisor._shutdown_requested.set()
    supervisor.resource_broker = SimpleNamespace(admit=admit)
    monkeypatch.setattr(supervisor._shutdown_requested, "wait", wait)
    monkeypatch.setattr(supervisor_module, "time", SimpleNamespace(
        monotonic=lambda: clock[0], time_ns=lambda: 100 + int(clock[0] * 1e9)))
    if mode == "clears":
        supervisor._admit_resources("GPU-stable")
        assert supervisor._resource_receipt is receipt
        assert len(calls) == 2 and len(waits) == 1
    else:
        expected = "insufficient_resources" if mode == "capacity" else (
            "shutting down" if mode == "cancel" else "host_pressure_unknown")
        with pytest.raises(RuntimeError, match=expected):
            supervisor._admit_resources("GPU-stable")
        assert supervisor._resource_receipt is None
        if mode == "capacity":
            assert len(calls) == 1 and not waits
        elif mode == "cancel":
            assert len(calls) == 1 and len(waits) == 1
        else:
            assert clock[0] == 15.0 and len(calls) < 15
    assert all(request == calls[0] for request in calls)
    assert supervisor._process is None
