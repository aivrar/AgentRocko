"""Cross-platform host counter sampling for adaptive resource decisions."""

from __future__ import annotations

import math
import os
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .model_provider import CancellationSignal
from .resource_contracts import ResourceObservation, ResourceVector


MIN_RESOURCE_SAMPLE_SECONDS = 0.05
MAX_RESOURCE_SAMPLE_SECONDS = 60.0
MAX_OBSERVED_RESOURCE_VALUE = 10**18


def _non_negative_int(value: Any, field_name: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= MAX_OBSERVED_RESOURCE_VALUE
    ):
        raise ValueError(f"{field_name} must be a bounded non-negative integer")
    return value


def _counter(value: Any, field_name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{field_name} must be a finite non-negative counter")
    return float(value)


@dataclass(frozen=True)
class SystemResourceCounters:
    """One immutable cumulative host counter snapshot."""

    monotonic_ns: int
    wall_time_ns: int
    logical_cpu_count: int
    cpu_total_seconds: float
    cpu_idle_seconds: float
    ram_total_bytes: int
    ram_available_bytes: int
    process_count: int
    disk_read_bytes: int
    disk_write_bytes: int
    network_receive_bytes: int
    network_send_bytes: int
    vram_used_bytes_by_device: dict[str, int]

    def __post_init__(self) -> None:
        if (
            isinstance(self.monotonic_ns, bool)
            or not isinstance(self.monotonic_ns, int)
            or self.monotonic_ns < 1
            or isinstance(self.wall_time_ns, bool)
            or not isinstance(self.wall_time_ns, int)
            or self.wall_time_ns < 1
        ):
            raise ValueError("sample clocks must be positive integers")
        if (
            isinstance(self.logical_cpu_count, bool)
            or not isinstance(self.logical_cpu_count, int)
            or not 1 <= self.logical_cpu_count <= 65_536
        ):
            raise ValueError("logical_cpu_count is outside its supported bound")
        total = _counter(self.cpu_total_seconds, "cpu_total_seconds")
        idle = _counter(self.cpu_idle_seconds, "cpu_idle_seconds")
        if idle > total:
            raise ValueError("cpu_idle_seconds cannot exceed total CPU time")
        object.__setattr__(self, "cpu_total_seconds", total)
        object.__setattr__(self, "cpu_idle_seconds", idle)
        for field_name in (
            "ram_total_bytes",
            "ram_available_bytes",
            "process_count",
            "disk_read_bytes",
            "disk_write_bytes",
            "network_receive_bytes",
            "network_send_bytes",
        ):
            _non_negative_int(getattr(self, field_name), field_name)
        if self.ram_available_bytes > self.ram_total_bytes:
            raise ValueError("available RAM cannot exceed total RAM")
        if not isinstance(self.vram_used_bytes_by_device, Mapping):
            raise TypeError("vram_used_bytes_by_device must be an object")
        normalized_vram: dict[str, int] = {}
        for device_id, amount in self.vram_used_bytes_by_device.items():
            if not isinstance(device_id, str) or not device_id or len(device_id) > 256:
                raise ValueError("GPU device identities must be bounded text")
            normalized_vram[device_id] = _non_negative_int(
                amount,
                f"vram_used_bytes_by_device[{device_id!r}]",
            )
        object.__setattr__(
            self,
            "vram_used_bytes_by_device",
            dict(sorted(normalized_vram.items())),
        )


@runtime_checkable
class SystemResourceCounterSource(Protocol):
    def read(self) -> SystemResourceCounters: ...


class PsutilResourceCounterSource:
    """Read portable counters through AR's qualified common psutil dependency."""

    def __init__(
        self,
        *,
        vram_observer: Callable[[], Mapping[str, int]] | None = None,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        wall_time_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        if vram_observer is not None and not callable(vram_observer):
            raise TypeError("vram_observer must be callable")
        if not callable(monotonic_ns) or not callable(wall_time_ns):
            raise TypeError("clock sources must be callable")
        try:
            import psutil
        except ImportError as error:
            raise RuntimeError(
                "psutil is required by the system resource counter source"
            ) from error
        self._psutil = psutil
        self._vram_observer = vram_observer
        self._monotonic_ns = monotonic_ns
        self._wall_time_ns = wall_time_ns

    def read_pressure(self):
        """CPU/RAM only: no disk, network, PID or GPU enumeration."""
        from .memory_pressure_counters import psutil_pressure
        return psutil_pressure(self._psutil)

    def read(self) -> SystemResourceCounters:
        cpu = self._psutil.cpu_times(percpu=False)
        cpu_fields = cpu._asdict()
        total = sum(
            float(value)
            for name, value in cpu_fields.items()
            if name not in {"guest", "guest_nice"}
        )
        idle = float(cpu_fields.get("idle", 0.0)) + float(
            cpu_fields.get("iowait", 0.0)
        )
        memory = self._psutil.virtual_memory()
        disk = self._psutil.disk_io_counters(perdisk=False)
        network = self._psutil.net_io_counters(pernic=False)
        vram = {} if self._vram_observer is None else dict(self._vram_observer())
        logical_cpu_count = self._psutil.cpu_count(logical=True) or os.cpu_count() or 1
        return SystemResourceCounters(
            monotonic_ns=self._monotonic_ns(),
            wall_time_ns=self._wall_time_ns(),
            logical_cpu_count=logical_cpu_count,
            cpu_total_seconds=total,
            cpu_idle_seconds=idle,
            ram_total_bytes=int(memory.total),
            ram_available_bytes=int(memory.available),
            process_count=len(self._psutil.pids()),
            disk_read_bytes=0 if disk is None else int(disk.read_bytes),
            disk_write_bytes=0 if disk is None else int(disk.write_bytes),
            network_receive_bytes=0 if network is None else int(network.bytes_recv),
            network_send_bytes=0 if network is None else int(network.bytes_sent),
            vram_used_bytes_by_device=vram,
        )


class ProcResourceCounterSource:
    """Linux host counters without installing an optional Python dependency."""

    def __init__(
        self, *, proc_root: Path = Path("/proc"), sys_root: Path = Path("/sys"),
        clock_ticks: int | None = None,
        vram_observer: Callable[[], Mapping[str, int]] | None = None,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        wall_time_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.proc_root, self.sys_root = Path(proc_root), Path(sys_root)
        self.clock_ticks = os.sysconf("SC_CLK_TCK") if clock_ticks is None else clock_ticks
        if not isinstance(self.clock_ticks, int) or self.clock_ticks < 1:
            raise ValueError("clock_ticks must be positive")
        self._vram_observer = vram_observer
        self._monotonic_ns, self._wall_time_ns = monotonic_ns, wall_time_ns

    def _lines(self, name: str) -> list[str]:
        with (self.proc_root / name).open("r", encoding="ascii") as source:
            value = source.read(4 * 1024 * 1024 + 1)
        if len(value) > 4 * 1024 * 1024:
            raise RuntimeError("host counter file exceeds its bound")
        return value.splitlines()

    def read_allocation_limits(self):
        from .linux_allocation_limits import effective_allocation_limits
        return effective_allocation_limits(self.proc_root)

    def read_pressure(self):
        """Two bounded proc files instead of a full-system inventory."""
        from .memory_pressure_counters import proc_pressure
        return proc_pressure(self._lines, self.clock_ticks)

    def read(self) -> SystemResourceCounters:
        stat = self._lines("stat")
        cpu = [int(value) for value in stat[0].split()[1:9]]
        if not stat[0].startswith("cpu ") or len(cpu) < 5:
            raise RuntimeError("aggregate Linux CPU counters are unavailable")
        # guest and guest_nice are already included in user/nice, so exclude
        # those trailing fields. iowait is idle time, as in the psutil source.
        memory = {line.split(":", 1)[0]: int(line.split()[1]) * 1024
                  for line in self._lines("meminfo") if ":" in line}
        if "MemAvailable" not in memory:
            raise RuntimeError("available Linux memory is not reported")
        disk_read = disk_write = 0
        for line in self._lines("diskstats"):
            fields = line.split()
            if len(fields) < 14:
                continue
            device = fields[2]
            # Whole devices only; partitions and stacked/loop devices would
            # count the same IO again. Linux diskstats sectors are 512 bytes.
            if device.startswith(("loop", "ram", "dm-", "md")) or not (self.sys_root / "block" / device).exists():
                continue
            disk_read += int(fields[5]) * 512
            disk_write += int(fields[9]) * 512
        receive = send = 0
        for line in self._lines("net/dev"):
            if ":" not in line:
                continue
            fields = line.split(":", 1)[1].split()
            receive += int(fields[0])
            send += int(fields[8])
        with os.scandir(self.proc_root) as entries:
            processes = sum(1 for entry in entries if entry.name.isdecimal())
        return SystemResourceCounters(
            monotonic_ns=self._monotonic_ns(), wall_time_ns=self._wall_time_ns(),
            logical_cpu_count=sum(1 for line in stat if line.split()[0][3:].isdigit()),
            cpu_total_seconds=sum(cpu) / self.clock_ticks,
            cpu_idle_seconds=(cpu[3] + cpu[4]) / self.clock_ticks,
            ram_total_bytes=memory["MemTotal"], ram_available_bytes=memory["MemAvailable"],
            process_count=processes, disk_read_bytes=disk_read, disk_write_bytes=disk_write,
            network_receive_bytes=receive, network_send_bytes=send,
            vram_used_bytes_by_device={} if self._vram_observer is None else dict(self._vram_observer()),
        )


def default_resource_counter_source() -> SystemResourceCounterSource:
    if sys.platform.startswith("linux"):
        return ProcResourceCounterSource()
    return PsutilResourceCounterSource()


class SystemResourceObserver:
    """Convert two counter snapshots into one exact bounded rate observation."""

    def __init__(
        self,
        source: SystemResourceCounterSource,
        *,
        waiter: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(source, SystemResourceCounterSource):
            raise TypeError("source must implement SystemResourceCounterSource")
        if not callable(waiter):
            raise TypeError("waiter must be callable")
        self.source = source
        self.waiter = waiter

    def sample(
        self,
        *,
        sequence_number: int,
        interval_seconds: float,
        cancellation: CancellationSignal | None = None,
    ) -> ResourceObservation:
        if (
            isinstance(sequence_number, bool)
            or not isinstance(sequence_number, int)
            or sequence_number < 0
        ):
            raise ValueError("sequence_number must be a non-negative integer")
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or not math.isfinite(interval_seconds)
            or not MIN_RESOURCE_SAMPLE_SECONDS
            <= interval_seconds
            <= MAX_RESOURCE_SAMPLE_SECONDS
        ):
            raise ValueError("interval_seconds is outside its supported bound")
        if cancellation is not None and cancellation.is_set():
            raise RuntimeError("system resource sample was cancelled")
        before = self.source.read()
        self.waiter(float(interval_seconds))
        if cancellation is not None and cancellation.is_set():
            raise RuntimeError("system resource sample was cancelled")
        after = self.source.read()
        if cancellation is not None and cancellation.is_set():
            raise RuntimeError("system resource sample was cancelled")
        duration_ns = after.monotonic_ns - before.monotonic_ns
        if duration_ns <= 0:
            raise RuntimeError("system resource counter clock did not advance")
        cpu_total_delta = after.cpu_total_seconds - before.cpu_total_seconds
        cpu_idle_delta = after.cpu_idle_seconds - before.cpu_idle_seconds
        if cpu_total_delta <= 0 or cpu_idle_delta < 0:
            raise RuntimeError("system CPU counters did not advance monotonically")
        busy_fraction = min(
            1.0,
            max(0.0, (cpu_total_delta - cpu_idle_delta) / cpu_total_delta),
        )
        def rate(current: int, prior: int) -> int:
            return (max(0, current - prior) * 1_000_000_000) // duration_ns

        resources = ResourceVector(
            cpu_millicores=round(
                busy_fraction * after.logical_cpu_count * 1_000
            ),
            ram_bytes=after.ram_total_bytes - after.ram_available_bytes,
            process_slots=after.process_count,
            io_read_bytes_per_second=rate(
                after.disk_read_bytes,
                before.disk_read_bytes,
            ),
            io_write_bytes_per_second=rate(
                after.disk_write_bytes,
                before.disk_write_bytes,
            ),
            vram_bytes_by_device=dict(after.vram_used_bytes_by_device),
            network_receive_bytes_per_second=rate(
                after.network_receive_bytes,
                before.network_receive_bytes,
            ),
            network_send_bytes_per_second=rate(
                after.network_send_bytes,
                before.network_send_bytes,
            ),
            provider_slots_by_provider={},
        )
        observed_at = datetime.fromtimestamp(
            after.wall_time_ns / 1_000_000_000,
            tz=UTC,
        ).isoformat()
        return ResourceObservation(
            observation_id=(
                f"system-resource-{sequence_number}-{after.wall_time_ns}"
            ),
            observation_time=observed_at,
            sequence_number=sequence_number,
            caller_provenance="agent-rocko.system-resource-observer/1",
            resources_observed=resources,
        )


__all__ = [
    "MIN_RESOURCE_SAMPLE_SECONDS",
    "MAX_RESOURCE_SAMPLE_SECONDS",
    "MAX_OBSERVED_RESOURCE_VALUE",
    "SystemResourceCounters",
    "SystemResourceCounterSource",
    "PsutilResourceCounterSource",
    "ProcResourceCounterSource",
    "default_resource_counter_source",
    "SystemResourceObserver",
]
