import threading

import pytest

from agent_rocko.system_resource_observer import (
    PsutilResourceCounterSource,
    SystemResourceCounters,
    SystemResourceObserver,
)
from agent_rocko.resource_contracts import ResourceObservation


class _Source:
    def __init__(self, *samples: SystemResourceCounters):
        self.samples = iter(samples)
        self.calls = 0

    def read(self) -> SystemResourceCounters:
        self.calls += 1
        return next(self.samples)


def _counters(
    *,
    monotonic_ns: int,
    wall_time_ns: int,
    cpu_total: float,
    cpu_idle: float,
    ram_available: int,
    processes: int,
    disk_read: int,
    disk_write: int,
    network_receive: int,
    network_send: int,
) -> SystemResourceCounters:
    return SystemResourceCounters(
        monotonic_ns=monotonic_ns,
        wall_time_ns=wall_time_ns,
        logical_cpu_count=4,
        cpu_total_seconds=cpu_total,
        cpu_idle_seconds=cpu_idle,
        ram_total_bytes=1_000,
        ram_available_bytes=ram_available,
        process_count=processes,
        disk_read_bytes=disk_read,
        disk_write_bytes=disk_write,
        network_receive_bytes=network_receive,
        network_send_bytes=network_send,
        vram_used_bytes_by_device={"GPU-stable-a": 100},
    )


def test_counter_deltas_become_one_complete_resource_observation():
    before = _counters(
        monotonic_ns=1_000_000_000,
        wall_time_ns=1_700_000_000_000_000_000,
        cpu_total=100,
        cpu_idle=60,
        ram_available=500,
        processes=9,
        disk_read=10_000,
        disk_write=20_000,
        network_receive=30_000,
        network_send=40_000,
    )
    after = _counters(
        monotonic_ns=2_000_000_000,
        wall_time_ns=1_700_000_001_000_000_000,
        cpu_total=104,
        cpu_idle=62,
        ram_available=400,
        processes=10,
        disk_read=11_000,
        disk_write=22_000,
        network_receive=33_000,
        network_send=44_000,
    )
    waits = []
    observer = SystemResourceObserver(
        _Source(before, after),
        waiter=waits.append,
    )

    observation = observer.sample(sequence_number=7, interval_seconds=0.5)

    assert waits == [0.5]
    resources = observation.resources_observed
    assert resources.cpu_millicores == 2_000
    assert resources.ram_bytes == 600
    assert resources.process_slots == 10
    assert resources.io_read_bytes_per_second == 1_000
    assert resources.io_write_bytes_per_second == 2_000
    assert resources.network_receive_bytes_per_second == 3_000
    assert resources.network_send_bytes_per_second == 4_000
    assert resources.vram_bytes_by_device == {"GPU-stable-a": 100}
    assert ResourceObservation.from_json(observation.to_json()) == observation


def test_pre_cancelled_sample_performs_no_counter_reads():
    source = _Source()
    observer = SystemResourceObserver(source, waiter=lambda _seconds: None)
    cancellation = threading.Event()
    cancellation.set()

    with pytest.raises(RuntimeError, match="cancelled"):
        observer.sample(
            sequence_number=0,
            interval_seconds=0.05,
            cancellation=cancellation,
        )

    assert source.calls == 0


def test_counter_reset_fails_closed_instead_of_emitting_false_headroom():
    before = _counters(
        monotonic_ns=2_000_000_000,
        wall_time_ns=1_700_000_000_000_000_000,
        cpu_total=100,
        cpu_idle=60,
        ram_available=500,
        processes=9,
        disk_read=10_000,
        disk_write=20_000,
        network_receive=30_000,
        network_send=40_000,
    )
    after = _counters(
        monotonic_ns=3_000_000_000,
        wall_time_ns=1_700_000_001_000_000_000,
        cpu_total=99,
        cpu_idle=59,
        ram_available=500,
        processes=9,
        disk_read=1,
        disk_write=1,
        network_receive=1,
        network_send=1,
    )
    observer = SystemResourceObserver(
        _Source(before, after),
        waiter=lambda _seconds: None,
    )

    with pytest.raises(RuntimeError, match="CPU counters"):
        observer.sample(sequence_number=1, interval_seconds=0.05)


def test_qualified_psutil_source_reads_host_without_gpu_probe():
    counters = PsutilResourceCounterSource().read()

    assert counters.logical_cpu_count >= 1
    assert counters.ram_total_bytes > 0
    assert counters.vram_used_bytes_by_device == {}


def test_linux_proc_counters_exclude_guest_and_duplicate_partition_io(tmp_path):
    from agent_rocko.system_resource_observer import ProcResourceCounterSource
    proc, sys = tmp_path / "proc", tmp_path / "sys"
    (proc / "net").mkdir(parents=True)
    (sys / "block" / "sda").mkdir(parents=True)
    (sys / "block" / "loop0").mkdir()
    (proc / "1").mkdir()
    (proc / "42").mkdir()
    (proc / "stat").write_text("cpu  100 20 30 400 50 6 7 8 10 2\ncpu0 1 2 3\ncpu1 4 5 6\n", encoding="ascii")
    (proc / "meminfo").write_text("MemTotal: 1000 kB\nMemAvailable: 400 kB\n", encoding="ascii")
    (proc / "diskstats").write_text("8 0 sda 1 0 10 0 2 0 20 0 0 0 0\n8 1 sda1 1 0 10 0 2 0 20 0 0 0 0\n7 0 loop0 1 0 99 0 2 0 99 0 0 0 0\n", encoding="ascii")
    (proc / "net" / "dev").write_text("eth0: 100 0 0 0 0 0 0 0 200 0 0 0 0 0 0 0\n", encoding="ascii")
    counters = ProcResourceCounterSource(proc_root=proc, sys_root=sys, clock_ticks=100).read()
    assert counters.logical_cpu_count == 2
    assert counters.cpu_total_seconds == 6.21
    assert counters.cpu_idle_seconds == 4.5
    assert counters.ram_available_bytes == 400 * 1024
    assert counters.disk_read_bytes == 10 * 512
    assert counters.disk_write_bytes == 20 * 512
    assert counters.network_send_bytes == 200
    assert counters.process_count == 2
