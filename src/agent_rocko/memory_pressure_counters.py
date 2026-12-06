"""Small pressure samples; swap and cache are diagnostics, never extra RAM."""
from dataclasses import dataclass, field
import ctypes
import math
import sys


def checked_memory_details(value):
    allowed = {"commit_limit_bytes", "commit_used_bytes", "cache_bytes",
               "swap_total_bytes", "swap_used_bytes"}
    if not isinstance(value, dict) or not set(value) <= allowed:
        raise ValueError("Unexpected memory detail fields")
    if any(type(v) is not int or not 0 <= v <= 10**18 for v in value.values()):
        raise ValueError("Invalid memory detail counter")
    for total, used in (("commit_limit_bytes", "commit_used_bytes"),
                        ("swap_total_bytes", "swap_used_bytes")):
        if (total in value) != (used in value):
            raise ValueError("Incomplete memory detail pair")
        if total in value and value[used] > value[total]:
            raise ValueError("Memory use exceeds its reported limit")
    return dict(value)


@dataclass(frozen=True)
class PressureCounters:
    cpu_total_seconds: float
    cpu_idle_seconds: float
    ram_total_bytes: int
    ram_available_bytes: int
    memory_details: dict = field(default_factory=dict)

    def __post_init__(self):
        if (not all(type(v) in (int, float) and math.isfinite(v) and v >= 0
                    for v in (self.cpu_total_seconds, self.cpu_idle_seconds))
                or self.cpu_idle_seconds > self.cpu_total_seconds):
            raise ValueError("Invalid CPU pressure counters")
        if (type(self.ram_total_bytes) is not int or type(self.ram_available_bytes) is not int
                or not 0 <= self.ram_available_bytes <= self.ram_total_bytes <= 10**18
                or self.ram_total_bytes == 0):
            raise ValueError("Invalid physical memory counters")
        object.__setattr__(self, "memory_details", checked_memory_details(self.memory_details))


def windows_commit_details():
    # GlobalMemoryStatusEx's PageFile fields are process-limited. This API
    # reports system CommitTotal/CommitLimit, in pages, on 32- and 64-bit hosts.
    class PerformanceInformation(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32)] + [
            (name, ctypes.c_size_t) for name in (
                "CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal",
                "PhysicalAvailable", "SystemCache", "KernelTotal", "KernelPaged",
                "KernelNonpaged", "PageSize")
        ] + [(name, ctypes.c_uint32) for name in ("HandleCount", "ProcessCount", "ThreadCount")]
    info = PerformanceInformation()
    info.cb = ctypes.sizeof(info)
    function = ctypes.WinDLL("psapi", use_last_error=True).GetPerformanceInfo
    function.argtypes = [ctypes.POINTER(PerformanceInformation), ctypes.c_uint32]
    function.restype = ctypes.c_int
    if not function(ctypes.byref(info), info.cb) or not info.PageSize:
        raise OSError("Windows system commit counters are unavailable")
    details = {
        "commit_limit_bytes": info.CommitLimit * info.PageSize,
        "commit_used_bytes": info.CommitTotal * info.PageSize,
    }
    # Windows 11 GetPerformanceInfo.SystemCache can underflow (e.g. 0xffffffffffffxxxx)
    # after heavy standby/VHDX reclamation; omit the diagnostic field when out of range.
    if info.PhysicalTotal and info.SystemCache <= info.PhysicalTotal:
        details["cache_bytes"] = info.SystemCache * info.PageSize
    return checked_memory_details(details)


def psutil_pressure(psutil):
    fields = psutil.cpu_times(percpu=False)._asdict()
    memory = psutil.virtual_memory()
    details = windows_commit_details() if sys.platform == "win32" else {}
    return PressureCounters(
        sum(float(v) for k, v in fields.items() if k not in {"guest", "guest_nice"}),
        float(fields.get("idle", 0)) + float(fields.get("iowait", 0)),
        int(memory.total), int(memory.available), details,
    )


def proc_pressure(lines, clock_ticks):
    stat = lines("stat")
    cpu = [int(value) for value in stat[0].split()[1:9]]
    if not stat[0].startswith("cpu ") or len(cpu) < 5:
        raise RuntimeError("Aggregate Linux CPU counters are unavailable")
    memory = {line.split(":", 1)[0]: int(line.split()[1]) * 1024
              for line in lines("meminfo") if ":" in line}
    if "MemAvailable" not in memory:
        raise RuntimeError("Available Linux memory is not reported")
    details = {}
    if "SwapTotal" in memory and "SwapFree" in memory:
        details.update(swap_total_bytes=memory["SwapTotal"],
                       swap_used_bytes=memory["SwapTotal"]-memory["SwapFree"])
    if "Cached" in memory:
        details["cache_bytes"] = max(0, memory["Cached"] + memory.get("SReclaimable", 0)
                                     - memory.get("Shmem", 0))
    return PressureCounters(sum(cpu)/clock_ticks, (cpu[3]+cpu[4])/clock_ticks,
                            memory["MemTotal"], memory["MemAvailable"], details)
