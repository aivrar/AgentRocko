"""Pagefiles never become RAM; cheap pressure checks avoid inventory work."""
from types import SimpleNamespace
import threading

import pytest

from agent_rocko import host_resource_pressure as host
from agent_rocko import memory_pressure_counters as memory
from agent_rocko.system_resource_observer import ProcResourceCounterSource, PsutilResourceCounterSource
from .test_host_pressure_admission import heavy_request, sample

GIB = 1024**3


def test_proc_pressure_needs_only_cpu_and_memory_files(tmp_path):
    (tmp_path/'stat').write_text('cpu  100 0 20 800 80 0 0 0 100 0\n')
    (tmp_path/'meminfo').write_text('MemTotal: 8388608 kB\nMemAvailable: 2097152 kB\n'
        'Cached: 3145728 kB\nSReclaimable: 1048576 kB\nShmem: 524288 kB\n'
        'SwapTotal: 16777216 kB\nSwapFree: 12582912 kB\n')
    source = ProcResourceCounterSource(proc_root=tmp_path, clock_ticks=100)
    result = source.read_pressure()
    assert result.ram_available_bytes == 2*GIB  # no cache/swap double counting
    assert result.cpu_total_seconds == 10
    assert result.cpu_idle_seconds == 8.8
    assert result.memory_details == dict(cache_bytes=7*GIB//2, swap_total_bytes=16*GIB, swap_used_bytes=4*GIB)


def test_portable_pressure_does_not_read_disk_network_processes_or_gpu(monkeypatch):
    monkeypatch.setattr(memory.sys, 'platform', 'darwin')
    fake = SimpleNamespace(cpu_times=lambda **_: SimpleNamespace(_asdict=lambda: dict(user=1, idle=8, iowait=1)),
                           virtual_memory=lambda: SimpleNamespace(total=8*GIB, available=2*GIB))
    source = object.__new__(PsutilResourceCounterSource)
    source._psutil = fake
    result = source.read_pressure()
    assert result.cpu_idle_seconds == 9 and result.ram_available_bytes == 2*GIB


def test_headroom_prefers_cheap_pressure_reader(monkeypatch):
    monkeypatch.setattr(host.sys, 'platform', 'win32')
    values=iter([memory.PressureCounters(10, 8, 8*GIB, 2*GIB),
                 memory.PressureCounters(11, 8.9, 8*GIB, 2*GIB)])
    source=SimpleNamespace(read=lambda: pytest.fail('full inventory'), read_pressure=lambda: next(values))
    result=host.observe_host_headroom(counter_source=source)
    assert result['ram_headroom_bytes'] == 2*GIB - (8*GIB//10)


@pytest.mark.parametrize('details', [dict(commit_used_bytes=1), dict(swap_total_bytes=1),
    dict(commit_limit_bytes=10, commit_used_bytes=11), dict(cache_bytes=True), dict(cache_bytes=-1)])
def test_invalid_or_incomplete_memory_details_refused(details):
    with pytest.raises(ValueError):
        host._checked_host(dict(ram_total_bytes=10, ram_available_bytes=5,
                                cpu_busy_fraction=.1, memory_details=details))


def windows_sample(ram=4*GIB, free_commit=2*GIB):
    value=sample(ram=ram)
    value['domains']=[dict(domain='windows', ram_total_bytes=64*GIB, margin_bytes=GIB,
        memory_details=dict(commit_limit_bytes=128*GIB, commit_used_bytes=128*GIB-free_commit))]
    return value


def test_commit_shortage_defers_allocation_without_charging_resident_memory_twice(monkeypatch):
    monkeypatch.setattr(host, '_SAMPLING_LOCK', threading.Lock())
    monkeypatch.setattr(host, '_REFUSAL_HOLD', None)
    guard=host.HostResourcePressureGuard(host_observer=lambda: windows_sample(free_commit=3*GIB//2))
    assert guard(heavy_request()).startswith('host_pressure_commit:')
    assert guard.for_effect(heavy_request()) is None
    assert guard(heavy_request(admission_class='recovery')) is None
    assert guard(heavy_request(admission_class='interactive')) is None
    guard=host.HostResourcePressureGuard(host_observer=lambda: windows_sample(ram=100, free_commit=100*GIB))
    assert guard(heavy_request()).startswith('host_pressure_ram:')


def test_commit_exhaustion_stops_resident_batch_but_not_cleanup(monkeypatch):
    monkeypatch.setattr(host, '_REFUSAL_HOLD', None)
    guard=host.HostResourcePressureGuard(host_observer=lambda: windows_sample(free_commit=GIB//2))
    assert guard.for_effect(heavy_request()).startswith('host_pressure_commit:')
    assert guard.for_effect(heavy_request(admission_class='recovery')) is None


def test_windows_commit_details_omits_underflowed_system_cache(monkeypatch):
    def fake_get_perf(ptr, size):
        info = ptr._obj
        info.PageSize = 4096
        info.PhysicalTotal = 16 * 1024 * 1024
        info.CommitLimit = 32 * 1024 * 1024
        info.CommitTotal = 10 * 1024 * 1024
        info.SystemCache = (1 << 64) - 40889  # 0xffffffffffff6047 underflow
        return 1

    fake_psapi = SimpleNamespace(GetPerformanceInfo=fake_get_perf)
    monkeypatch.setattr(memory.ctypes, 'WinDLL', lambda name, **kwargs: fake_psapi, raising=False)
    details = memory.windows_commit_details()
    assert details == {
        'commit_limit_bytes': 32 * 1024 * 1024 * 4096,
        'commit_used_bytes': 10 * 1024 * 1024 * 4096,
    }
    assert 'cache_bytes' not in details
    assert 'cachePages -ge 0' in host._WINDOWS_COUNTER_SAMPLE

