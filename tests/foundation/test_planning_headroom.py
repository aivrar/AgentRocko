"""Planning sees physical-host pressure without reserving or polling work."""
import threading
import math
from types import SimpleNamespace

import pytest

from agent_rocko import host_resource_pressure as pressure
from agent_rocko import observability
from agent_rocko.application_services import ApplicationServiceError


def context(**changes):
    return SimpleNamespace(**dict(cancelled=lambda: False, deadline_expired=lambda: False,
                                  deadline_monotonic_ns=None, **changes))


def sample(busy=.95, ram=2 * 1024**3):
    return dict(cpu_busy_fraction=busy, ram_headroom_bytes=ram,
                cpu_limiting_domain="windows", ram_limiting_domain="windows",
                windows_host_checked=True, domains=[dict(domain="linux"), dict(domain="windows")],
                collection_started_monotonic=pressure.time.monotonic())


@pytest.fixture(autouse=True)
def isolated_lock(monkeypatch):
    monkeypatch.setattr(pressure, "_SAMPLING_LOCK", threading.Lock())


def test_planning_exposes_limiting_host_and_rechecks_instead_of_caching(monkeypatch):
    values = [sample(), sample(.1, 1024**3)]
    monkeypatch.setattr(pressure, "observe_host_headroom", lambda: values.pop(0))
    marker = object()
    monkeypatch.setattr(pressure, "_REFUSAL_HOLD", marker)
    first = pressure.observe_planning_headroom(context())
    assert first["suggested_action"] == "defer_new_batch"
    assert first["cpu_limiting_domain"] == "windows"
    assert first["cpu_busy_fraction"] == .95
    assert first["ram_headroom_bytes"] == 2 * 1024**3
    assert first["advisory_only"] and first["requires_admission_recheck"]
    assert first["batch_cpu_busy_limit_fraction"] == pressure.BATCH_CPU_BUSY_LIMIT
    second = pressure.observe_planning_headroom(context())
    assert second["suggested_action"] == "check_job_reservations"
    assert not values and pressure._REFUSAL_HOLD is marker
    assert not pressure._SAMPLING_LOCK.locked()


@pytest.mark.parametrize("kind", ["stale", "unknown", "memory"])
def test_stale_unknown_or_exhausted_memory_never_says_ready(monkeypatch, kind):
    def observe():
        if kind == "unknown":
            raise OSError("private machine detail")
        value = sample(.1, 0 if kind == "memory" else 1024**3)
        if kind == "stale":
            value["collection_started_monotonic"] -= 4
        return value
    monkeypatch.setattr(pressure, "observe_host_headroom", observe)
    result = pressure.observe_planning_headroom(context())
    if kind == "memory":
        assert result["suggested_action"] == "defer_new_batch"
    else:
        assert result["state"] == "unavailable" and "private" not in str(result)
    assert not pressure._SAMPLING_LOCK.locked()


def test_busy_or_short_request_never_starts_another_host_probe(monkeypatch):
    def forbidden():
        raise AssertionError("must not run")
    monkeypatch.setattr(pressure, "observe_host_headroom", forbidden)
    pressure._SAMPLING_LOCK.acquire()
    assert pressure.observe_planning_headroom(context())["reason"] == "query_busy"
    pressure._SAMPLING_LOCK.release()
    ctx = context()
    ctx.deadline_monotonic_ns = pressure.time.monotonic_ns() + 4_000_000_000
    assert pressure.observe_planning_headroom(ctx)["reason"] == "insufficient_probe_time"


@pytest.mark.parametrize("expired", [False, True])
def test_stop_during_probe_discards_result_and_releases_lock(monkeypatch, expired):
    stopped = [False]
    ctx = context()
    ctx.cancelled = lambda: stopped[0] and not expired
    ctx.deadline_expired = lambda: stopped[0] and expired
    def observe():
        stopped[0] = True
        return sample()
    monkeypatch.setattr(pressure, "observe_host_headroom", observe)
    with pytest.raises(ApplicationServiceError, match="cancelled|deadline"):
        pressure.observe_planning_headroom(ctx)
    assert not pressure._SAMPLING_LOCK.locked()


def test_hardware_binding_includes_headroom_without_slowing_periodic_reads(tmp_path, monkeypatch):
    calls = []
    def observe(ctx):
        calls.append(ctx)
        return {"state": "available", "advisory_only": True, "cpu_limiting_domain": "windows"}
    monkeypatch.setattr(observability, "observe_planning_headroom", observe)
    monkeypatch.setattr(observability, "observe_setup_gpus", lambda ctx: {"state": "unavailable"})
    bindings = observability.build_observability_application_service_bindings(
        observability.ObservabilityAuthority(tmp_path / "observe.sqlite3"))
    binding = next(x for x in bindings if x.capability_id == "resources.read")
    ctx = context()
    for action in ("host", "snapshot", "capabilities", "events"):
        binding.handler(ctx, {"action": action})
    assert calls == []
    result = binding.handler(ctx, {"action": "hardware"})
    assert calls == [ctx]
    assert result["headroom"]["cpu_limiting_domain"] == "windows"
    assert result["headroom"]["advisory_only"]


@pytest.mark.parametrize("idle_after,passes", [(math.nextafter(10000.21, math.inf), True), (10000.22, False), (9999.5, False)])
def test_idle_cpu_roundoff_is_tolerated_but_real_counter_faults_are_not(monkeypatch, idle_after, passes):
    before = SimpleNamespace(cpu_total_seconds=10000.2, cpu_idle_seconds=9999.6)
    after = SimpleNamespace(cpu_total_seconds=10000.81, cpu_idle_seconds=idle_after,
                            ram_total_bytes=16 * 1024**3, ram_available_bytes=8 * 1024**3)
    values = iter((before, after))
    monkeypatch.setattr(pressure, "time", SimpleNamespace(monotonic=lambda: 10.0, sleep=lambda _: None))
    kwargs = dict(counter_source=SimpleNamespace(read=lambda: next(values)),
                  windows_observer=lambda: dict(ram_total_bytes=16 * 1024**3,
                                                ram_available_bytes=8 * 1024**3, cpu_busy_fraction=0.0))
    if passes:
        # The old strict comparison rejected exactly this representational error.
        assert after.cpu_idle_seconds - before.cpu_idle_seconds > after.cpu_total_seconds - before.cpu_total_seconds
        result = pressure.observe_host_headroom(**kwargs)
        assert result["cpu_busy_fraction"] == 0.0
    else:
        with pytest.raises(RuntimeError, match="monotonically"):
            pressure.observe_host_headroom(**kwargs)


def test_cold_wsl_probe_with_seven_seconds_remaining_refuses_before_setup(monkeypatch):
    import io
    monkeypatch.setattr(pressure,'sys',SimpleNamespace(platform='linux'))
    monkeypatch.setattr(pressure,'Path',lambda _:SimpleNamespace(open=lambda **_:io.StringIO('microsoft-standard-WSL2')))
    calls=[]
    monkeypatch.setattr(pressure,'observe_host_headroom',lambda:calls.append(1) or sample())
    ctx=context()
    ctx.deadline_monotonic_ns=pressure.time.monotonic_ns()+7_500_000_000
    assert pressure.observe_planning_headroom(ctx)['reason']=='insufficient_probe_time'
    assert calls==[] and not pressure._SAMPLING_LOCK.locked()
