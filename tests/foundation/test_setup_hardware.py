from types import SimpleNamespace
import subprocess
import threading

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko import hardware_setup
from agent_rocko.observability import ObservabilityAuthority, build_observability_application_service_bindings


SAMPLE = b"GPU-11111111-1111-1111-1111-111111111111, NVIDIA Example 24G, 24576, 21000\nGPU-22222222-2222-2222-2222-222222222222, NVIDIA Example 12G, 12288, 4000\n"


def context(**changes):
    value = {"cancelled": lambda: False, "deadline_expired": lambda: False, "deadline_monotonic_ns": None}
    return SimpleNamespace(**{**value, **changes})


@pytest.fixture(autouse=True)
def isolated_probe_lock(monkeypatch):
    monkeypatch.setattr(hardware_setup, "_PROBE_LOCK", threading.Lock())


def process(monkeypatch, raw=SAMPLE, *, error=None, code=0, on_wait=None, stuck=False):
    calls = []
    class Process:
        returncode = None
        killed = False
        def poll(self):
            return self.returncode
        def wait(self, timeout):
            calls.append(("wait", timeout))
            if stuck:
                raise subprocess.TimeoutExpired("nvidia-smi", timeout)
            if self.killed:
                self.returncode = -9
                return -9
            if on_wait:
                on_wait()
                raise subprocess.TimeoutExpired("nvidia-smi", timeout)
            self.returncode = code
            return code
        def kill(self):
            self.killed = True
            calls.append(("kill",))
    owned = Process()
    def start(command, **kwargs):
        calls.append(("start", command, kwargs))
        if error:
            raise error
        kwargs["stdout"].write(raw)
        kwargs["stdout"].flush()
        return owned
    monkeypatch.setattr(hardware_setup.subprocess, "Popen", start)
    return calls, owned


def test_observes_actual_total_and_free_without_cuda_or_process_inventory(monkeypatch):
    calls, owned = process(monkeypatch)
    result = hardware_setup.observe_setup_gpus(context())
    assert result["state"] == "available" and result["reason"] is None
    assert result["scope"] == "visible_nvidia_devices" and result["observed_at_ns"] > 0
    assert result["devices"][0] == {"id": "GPU-11111111-1111-1111-1111-111111111111", "name": "NVIDIA Example 24G", "vram_total_bytes": 24576 * 1048576, "vram_free_bytes": 21000 * 1048576}
    assert result["devices"][1]["vram_free_bytes"] == 4000 * 1048576
    assert len([call for call in calls if call[0] == "start"]) == 1
    assert calls[0][1] == ("nvidia-smi", "--query-gpu=uuid,name,memory.total,memory.free", "--format=csv,noheader,nounits")
    assert calls[0][2]["stdin"] == calls[0][2]["stderr"] == subprocess.DEVNULL
    assert calls[0][2]["close_fds"] and calls[0][2]["stdout"].closed
    assert not owned.killed and not hardware_setup._PROBE_LOCK.locked()


@pytest.mark.parametrize("error,reason", [(FileNotFoundError(), "nvidia_smi_not_found"), (OSError("private driver output"), "query_unavailable")])
def test_missing_or_failed_driver_is_unknown_not_no_gpu(monkeypatch, error, reason):
    process(monkeypatch, error=error)
    result = hardware_setup.observe_setup_gpus(context())
    assert result == {"state": "unavailable", "source": "nvidia-smi", "scope": "visible_nvidia_devices", "observed_at_ns": None, "devices": [], "reason": reason}
    assert not hardware_setup._PROBE_LOCK.locked()


@pytest.mark.parametrize("raw,reason", [
    (b"x" * (65536 + 1), "query_output_too_large"),
    (b"GPU-11111111, Model, 10, 11\n", "query_invalid_output"),
    (b"GPU-11111111, Model, [N/A], 1\n", "query_invalid_output"),
    (b"GPU-11111111, Model, NaN, 1\n", "query_invalid_output"),
    (b"GPU-11111111, Model, 12, 1\n" * 2, "query_invalid_output"),
    (b"unknown, Model, 12, 1\n", "query_invalid_output"),
], ids=["oversized", "free-over-total", "unsupported-memory", "nan", "duplicate-device", "bad-identity"])
def test_invalid_output_never_invents_capacity(monkeypatch, raw, reason):
    _, owned = process(monkeypatch, raw)
    result = hardware_setup.observe_setup_gpus(context())
    assert result["state"] == "unavailable" and result["reason"] == reason and result["devices"] == []
    assert not hardware_setup._PROBE_LOCK.locked()
    if reason == "query_output_too_large":
        assert owned.killed


def test_empty_nvidia_list_is_scoped_not_claimed_as_all_vendor_inventory(monkeypatch):
    process(monkeypatch, b"")
    result = hardware_setup.observe_setup_gpus(context())
    assert result["state"] == "available" and result["devices"] == [] and result["scope"] == "visible_nvidia_devices"


def test_concurrent_probe_is_refused_without_a_second_process(monkeypatch):
    calls, _ = process(monkeypatch)
    hardware_setup._PROBE_LOCK.acquire()
    try:
        assert hardware_setup.observe_setup_gpus(context())["reason"] == "query_busy"
        assert calls == []
    finally:
        hardware_setup._PROBE_LOCK.release()


@pytest.mark.parametrize("expired,error_code", [(False, "resources.cancelled"), (True, "resources.deadline")])
def test_cancel_or_deadline_kills_and_reaps_before_releasing_lock(monkeypatch, expired, error_code):
    ctx = context()
    def cancel():
        setattr(ctx, "deadline_expired" if expired else "cancelled", lambda: True)
    calls, owned = process(monkeypatch, on_wait=cancel)
    with pytest.raises(ApplicationServiceError) as stopped:
        hardware_setup.observe_setup_gpus(ctx)
    assert stopped.value.code == error_code and owned.killed
    assert calls[-1] == ("wait", 2) and owned.returncode == -9
    assert not hardware_setup._PROBE_LOCK.locked()


def test_already_cancelled_never_starts_a_probe(monkeypatch):
    calls, _ = process(monkeypatch)
    with pytest.raises(ApplicationServiceError):
        hardware_setup.observe_setup_gpus(context(cancelled=lambda: True))
    assert calls == [] and not hardware_setup._PROBE_LOCK.locked()


def test_probe_timeout_and_short_application_deadline_are_bounded(monkeypatch):
    ticks = iter([0.0, 0.1, 0.21])
    monkeypatch.setattr(hardware_setup.time, "monotonic", lambda: next(ticks))
    calls, owned = process(monkeypatch, on_wait=lambda: None)
    result = hardware_setup.observe_setup_gpus(context(deadline_monotonic_ns=200_000_000))
    assert result["reason"] == "query_timeout" and owned.killed
    assert calls[1] == ("wait", 0.05)
    assert not hardware_setup._PROBE_LOCK.locked()


def test_unconfirmed_cleanup_prevents_subprocess_storm(monkeypatch):
    _, owned = process(monkeypatch, b"x" * 65537, stuck=True)
    with pytest.raises(ApplicationServiceError) as stopped:
        hardware_setup.observe_setup_gpus(context())
    assert stopped.value.code == "resources.cleanup_unconfirmed" and owned.killed
    assert hardware_setup._PROBE_LOCK.locked()
    assert hardware_setup.observe_setup_gpus(context())["reason"] == "query_busy"


def test_hardware_read_is_additive_and_host_read_does_not_run_it(tmp_path, monkeypatch):
    calls = []
    def observe(ctx):
        calls.append(ctx)
        return {"state": "unavailable", "source": "nvidia-smi", "scope": "visible_nvidia_devices", "observed_at_ns": None, "devices": [], "reason": "query_failed"}
    monkeypatch.setattr("agent_rocko.observability.observe_setup_gpus", observe)
    monkeypatch.setattr("agent_rocko.observability.observe_planning_headroom", lambda ctx: {"state": "unavailable"})
    bindings = build_observability_application_service_bindings(ObservabilityAuthority(tmp_path / "observe.sqlite3"))
    binding = next(item for item in bindings if item.capability_id == "resources.read")
    ctx = context()
    host = binding.handler(ctx, {"action": "host"})
    assert host["state"] == "unavailable" and host["freshness"] == "unknown" and "gpu" not in host
    assert calls == []
    result = binding.handler(ctx, {"action": "hardware"})
    assert result["schema_version"] == 1 and result["gpu"]["reason"] == "query_failed" and calls == [ctx]
    with pytest.raises(ApplicationServiceError, match="unsupported fields"):
        binding.handler(ctx, {"action": "hardware", "query": "unapproved"})
    assert calls == [ctx]
