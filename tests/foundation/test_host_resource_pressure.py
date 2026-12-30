"""Deterministic checks for physical RAM and commit limits on WSL and native hosts."""

import io
import sys
from types import ModuleType, SimpleNamespace

import pytest

from agent_rocko import host_resource_pressure as pressure
from agent_rocko.memory_pressure_counters import PressureCounters

MIB = 1024 * 1024
GIB = 1024 * MIB
TOTAL = 64 * GIB
MARGIN = TOTAL // 10
WSL_KERNEL = "5.15.0-microsoft-standard-WSL2"


def _guest(available=45 * GIB, total=48 * GIB, cache=28 * GIB):
    return {
        "ram_total_bytes": total,
        "ram_available_bytes": available,
        "memory_details": {} if cache is None else {"cache_bytes": cache},
    }


class _Counters:
    def __init__(self, guest):
        self.guest, self.cpu_total = guest, 0.0

    def read(self):
        self.cpu_total += 1.0
        return PressureCounters(
            self.cpu_total, self.cpu_total * 0.9, self.guest["ram_total_bytes"],
            self.guest["ram_available_bytes"], self.guest.get("memory_details", {}))


def _host(windows_available=5 * GIB, commit_used=40 * GIB, total=TOTAL):
    return {
        "ram_total_bytes": total,
        "ram_available_bytes": windows_available,
        "memory_details": {} if commit_used is None else {
            "commit_limit_bytes": 2 * total, "commit_used_bytes": commit_used,
        },
        "cpu_busy_fraction": 0.1,
    }


def _platform(monkeypatch, platform="linux", kernel=WSL_KERNEL):
    monkeypatch.setattr(pressure, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(pressure, "Path", lambda _: SimpleNamespace(
        open=lambda **__: io.StringIO(kernel)))
    monkeypatch.setattr(pressure, "_REFUSAL_HOLD", None)


def _observe(guest=None, windows=_host):
    return pressure.observe_host_headroom(
        counter_source=_Counters(guest or _guest()), windows_observer=windows)


def _admit(observer):
    request = SimpleNamespace(
        admission_class=SimpleNamespace(name="batch"),
        requested=SimpleNamespace(cpu_millicores=1000, ram_bytes=GIB,
                                  vram_bytes_by_device={}))
    return pressure.HostResourcePressureGuard(host_observer=observer)(request)


@pytest.mark.parametrize(
    "guest, windows, room",
    [
        pytest.param(_guest(), _host(), 0, id="reported-hashing-pattern"),
        pytest.param(_guest(), _host(TOTAL // 20), 0, id="five-percent-free"),
        pytest.param(_guest(), _host(MARGIN + GIB - 1), GIB - 1, id="one-byte-short"),
        pytest.param(_guest(6 * GIB, 7 * GIB, 5 * GIB),
                     _host(GIB - 1, 4 * GIB, 8 * GIB), GIB - 1 - 8 * GIB // 10,
                     id="small-host"),
        pytest.param(_guest(cache=None), _host(), 0, id="missing-cache"),
        pytest.param({"ram_total_bytes": 48 * GIB, "ram_available_bytes": 45 * GIB},
                     _host(), 0, id="missing-guest-details"),
        pytest.param(_guest(), _host(commit_used=None), 0, id="missing-commit"),
        pytest.param(_guest(24 * GIB - 1), _host(), 0, id="less-guest-ram"),
        pytest.param(_guest(total=TOTAL + 1), _host(), 0, id="larger-guest"),
        pytest.param(_guest(cache=0), _host(), 0, id="empty-cache"),
        pytest.param(_guest(24 * GIB, cache=40 * GIB), _host(), 0, id="large-cache"),
    ],
)
def test_guest_cache_cannot_override_windows_limit(monkeypatch, guest, windows, room):
    _platform(monkeypatch)
    observed = _observe(guest, lambda: windows)
    assert observed["ram_limiting_domain"] == "windows"
    assert observed["ram_headroom_bytes"] == room
    reason = _admit(lambda: observed)
    assert reason.startswith("host_pressure_ram")
    assert f"domain=windows required={GIB} available={room} " in reason


@pytest.mark.parametrize("platform, kernel", [
    ("linux", WSL_KERNEL), ("linux", "6.8.0-generic"), ("win32", ""),
])
def test_guard_admits_exact_measured_headroom(monkeypatch, platform, kernel):
    _platform(monkeypatch, platform, kernel)
    cache_hints = ModuleType("agent_rocko.verification_read_cache")
    cache_hints.record_verification_headroom = lambda *_, **__: None
    monkeypatch.setitem(sys.modules, cache_hints.__name__, cache_hints)
    host = _host(MARGIN + GIB)
    guest = _guest() if kernel == WSL_KERNEL else host
    observed = _observe(guest, lambda: host)
    assert observed["ram_headroom_bytes"] == GIB
    assert _admit(lambda: observed) is None


@pytest.mark.parametrize(
    "guest, windows_available, domain",
    [(_guest(), 3 * GIB, "windows"), (_guest(available=2 * GIB), 12 * GIB, "linux")],
    ids=["windows-low", "wsl-guest-low"],
)
def test_guard_still_refuses_real_pressure(monkeypatch, guest, windows_available, domain):
    _platform(monkeypatch)
    reason = _admit(lambda: _observe(guest, lambda: _host(windows_available)))
    assert reason.startswith("host_pressure_ram")
    assert f"domain={domain} " in reason and "available=0 " in reason


def test_windows_commit_limit_binds_with_healthy_ram(monkeypatch):
    _platform(monkeypatch)
    reason = _admit(lambda: _observe(windows=lambda: _host(12 * GIB, commit_used=2 * TOTAL - GIB)))
    assert reason.startswith("host_pressure_commit")


def test_missing_windows_telemetry_fails_closed(monkeypatch):
    _platform(monkeypatch)

    def unavailable():
        raise RuntimeError("Windows host observation is unavailable")

    reason = _admit(lambda: _observe(windows=unavailable))
    assert reason.startswith("host_pressure_unknown")


def test_stale_sample_is_refused_with_healthy_ram(monkeypatch):
    _platform(monkeypatch)

    def stale():
        observed = _observe(windows=lambda: _host(12 * GIB))
        observed["collection_started_monotonic"] -= 60
        return observed

    reason = _admit(stale)
    assert reason.startswith("host_pressure_unknown") and "sample_stale" in reason


@pytest.mark.parametrize(
    "platform, kernel, domain",
    [("linux", "6.8.0-generic", "linux"), ("win32", "", "windows")],
)
def test_native_host_gets_no_cache_credit(monkeypatch, platform, kernel, domain):
    _platform(monkeypatch, platform, kernel)

    def not_wsl():
        raise AssertionError("native hosts have no second domain")

    observed = _observe(_guest(available=5 * GIB, total=TOTAL), not_wsl)
    assert [item["domain"] for item in observed["domains"]] == [domain]
    assert observed["ram_headroom_bytes"] == 0
    assert _admit(lambda: observed).startswith("host_pressure_ram")
