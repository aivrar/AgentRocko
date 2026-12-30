"""Fresh host headroom checks before starting additional batch work.

This is an admission guard, not an OOM killer or a replacement for reservations
and process limits. WSL must check Windows as well as its guest counters.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from dataclasses import dataclass, field
import shutil
import subprocess
import sys
import threading
import time
from tempfile import TemporaryFile
from concurrent.futures import ThreadPoolExecutor

from .system_resource_observer import default_resource_counter_source
from .memory_pressure_counters import checked_memory_details
from .log_failure_note import note_failure

_MIB = 1024 ** 2
_SAMPLING_LOCK = threading.Lock()
# Admission checks queue behind a running collection for at most this long
# instead of failing at once: concurrent batch admissions were refusing each
# other with host_pressure_sampling. Every caller still takes its own fresh
# sample after the wait; no healthy sample is shared or cached across checks.
# Advisory probes (planning, verification cache) stay non-blocking.
_SAMPLING_WAIT_SECONDS = 3.5
_SAMPLING_WAIT_SLICE_SECONDS = 0.05
# Reuse refusals only. Healthy samples never authorize a later allocation.
_REFUSAL_HOLD = None
_REFUSAL_SECONDS = 3.0
_MAX_COLLECTION_AGE_SECONDS = 3.0
BATCH_CPU_BUSY_LIMIT = 0.85
_SMALL_RAM_BYTES = 512 * _MIB
_OBSERVATION_CODES = frozenset(
    domain + '_' + cause for domain in ('host', 'windows', 'gpu')
    for cause in ('timeout', 'exit', 'output_limit', 'invalid', 'unavailable')
) | {'sample_stale', 'sample_invalid'} | frozenset(
    'windows_prepare_' + cause for cause in ('timeout', 'exit', 'output_limit', 'invalid', 'unavailable')
)


_INTERRUPTED_REASON = "host_pressure_interrupted: resource observation no longer requested"


def _acquire_sampling_lock(interrupted=None, timeout=None):
    """Wait boundedly for the shared sampling lock; False on timeout or interrupt."""
    if interrupted is not None and interrupted():
        return False
    budget = _SAMPLING_WAIT_SECONDS if timeout is None else timeout
    if _SAMPLING_LOCK.acquire(blocking=False):
        return True
    deadline = time.monotonic() + max(0.0, budget)
    while True:
        if interrupted is not None and interrupted():
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        if _SAMPLING_LOCK.acquire(timeout=min(_SAMPLING_WAIT_SLICE_SECONDS, remaining)):
            return True


class _CounterFailure(RuntimeError):
    def __init__(self, kind):
        if kind not in ('timeout', 'exit', 'output_limit'):
            raise ValueError('Invalid counter failure kind')
        self.kind = kind
        super().__init__('Resource counter output failed: ' + kind)


class _ObservationFailure(RuntimeError):
    def __init__(self, code):
        if code not in _OBSERVATION_CODES:
            raise ValueError('Invalid observation code')
        self.code = code
        super().__init__('Resource observation failed: ' + code)


def resource_observation_reason(reason):
    """Project only a fixed diagnostic token, never arbitrary counter text."""
    prefix = 'host_pressure_unknown: observation='
    if type(reason) is str and reason.startswith(prefix):
        code, separator, _ = reason[len(prefix):].partition(';')
        if separator and code in _OBSERVATION_CODES:
            return code
    return None


def _observation_failure_code(error, domain):
    if isinstance(error, _ObservationFailure):
        return error.code
    if isinstance(error, _CounterFailure):
        return domain + '_' + error.kind
    if isinstance(error, subprocess.TimeoutExpired):
        return domain + '_timeout'
    return domain + ('_invalid' if isinstance(error, (ValueError, KeyError, TypeError)) else '_unavailable')


_WINDOWS_COUNTER_SETUP = """$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$assembly=[AppDomain]::CurrentDomain.DefineDynamicAssembly([Reflection.AssemblyName]::new('RockoResourceCounters'),[Reflection.Emit.AssemblyBuilderAccess]::Run)
$module=$assembly.DefineDynamicModule('Counters')
$type=$module.DefineType('RockoResourceCounters',[Reflection.TypeAttributes]'Public, Abstract, Sealed')
$flags=[Reflection.MethodAttributes]'Public, Static, PinvokeImpl'
$u64ref=[UInt64].MakeByRefType()
$methods=@(
  @{Name='GetPerformanceInfo';Dll='psapi.dll';Result=[Boolean];Parameters=[Type[]]@([IntPtr],[UInt32])},
  @{Name='GlobalMemoryStatusEx';Result=[Boolean];Parameters=[Type[]]@([IntPtr])},
  @{Name='GetSystemTimes';Result=[Boolean];Parameters=[Type[]]@($u64ref,$u64ref,$u64ref)},
  @{Name='GetActiveProcessorCount';Result=[UInt32];Parameters=[Type[]]@([UInt16])}
)
foreach($spec in $methods) {
  $dll=if($spec.Dll){$spec.Dll}else{'kernel32.dll'}
  $method=$type.DefinePInvokeMethod($spec.Name,$dll,$flags,[Reflection.CallingConventions]::Standard,$spec.Result,$spec.Parameters,[Runtime.InteropServices.CallingConvention]::Winapi,[Runtime.InteropServices.CharSet]::Auto)
  $method.SetImplementationFlags([Reflection.MethodImplAttributes]::PreserveSig)
}
$native=$type.CreateType()
# Define only fixed OS counter signatures in memory. No C# compiler,
# external assembly, cached measurement or on-disk executable is needed.
function Get-RockoCpuBusy([UInt64[]]$before,[UInt64[]]$after) {
  if($before.Length -ne 3 -or $after.Length -ne 3) { throw 'CPU counter shape' }
  for($i=0;$i -lt 3;$i++) { if($after[$i] -lt $before[$i]) { throw 'CPU counter reversal' } }
  $idle=$after[0]-$before[0]
  $total=[double]($after[1]-$before[1])+[double]($after[2]-$before[2])
  if($total -le 0 -or $idle -gt $total) { throw 'CPU counter interval' }
  return 1.0-$idle/$total
}
"""

_WINDOWS_COUNTER_SAMPLE = """$count=$native::GetActiveProcessorCount(65535)
if($count -eq 0) { throw 'CPU count unavailable' }
if($count -le 64) {
  [UInt64]$idle0=0; [UInt64]$kernel0=0; [UInt64]$user0=0
  [UInt64]$idle1=0; [UInt64]$kernel1=0; [UInt64]$user1=0
  if(-not $native::GetSystemTimes([ref]$idle0,[ref]$kernel0,[ref]$user0)) { throw 'CPU counters unavailable' }
  Start-Sleep -Milliseconds 100
  if(-not $native::GetSystemTimes([ref]$idle1,[ref]$kernel1,[ref]$user1)) { throw 'CPU counters unavailable' }
  $busy=Get-RockoCpuBusy @($idle0,$kernel0,$user0) @($idle1,$kernel1,$user1)
} else {
  $p=Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'" -OperationTimeoutSec 1
  if($null -eq $p.PercentProcessorTime) { throw 'CPU sample unavailable' }
  $busy=[double]$p.PercentProcessorTime/100
}
# MEMORYSTATUSEX is 64 bytes on both 32- and 64-bit Windows. The two DWORDs
# precede TotalPhysical (offset 8) and AvailablePhysical (offset 16).
$memory=[Runtime.InteropServices.Marshal]::AllocHGlobal(64)
try {
  [Runtime.InteropServices.Marshal]::WriteInt32($memory,64)
  if(-not $native::GlobalMemoryStatusEx($memory)) { throw 'Memory counters unavailable' }
  $totalRam=[Runtime.InteropServices.Marshal]::ReadInt64($memory,8)
  $availableRam=[Runtime.InteropServices.Marshal]::ReadInt64($memory,16)
} finally {
  [Runtime.InteropServices.Marshal]::FreeHGlobal($memory)
}
# PERFORMANCE_INFORMATION has ten pointer-sized counters after cb/alignment.
$word=[IntPtr]::Size
$size=if($word -eq 8){104}else{56}
$info=[Runtime.InteropServices.Marshal]::AllocHGlobal($size)
try {
  [Runtime.InteropServices.Marshal]::WriteInt32($info,$size)
  if(-not $native::GetPerformanceInfo($info,$size)) { throw 'Commit counters unavailable' }
  $page=[Runtime.InteropServices.Marshal]::ReadIntPtr($info,10*$word).ToInt64()
  if($page -le 0) { throw 'Invalid page size' }
  $used=[Runtime.InteropServices.Marshal]::ReadIntPtr($info,$word).ToInt64()*$page
  $limit=[Runtime.InteropServices.Marshal]::ReadIntPtr($info,2*$word).ToInt64()*$page
  $physPages=[Runtime.InteropServices.Marshal]::ReadIntPtr($info,4*$word).ToInt64()
  $cachePages=[Runtime.InteropServices.Marshal]::ReadIntPtr($info,6*$word).ToInt64()
} finally {
  [Runtime.InteropServices.Marshal]::FreeHGlobal($info)
}
$details=@{commit_used_bytes=$used;commit_limit_bytes=$limit}
# Windows 11 GetPerformanceInfo.SystemCache can wrap below zero after heavy VHDX/standby reclamation; omit diagnostic cache_bytes when out of bounds.
if($cachePages -ge 0 -and ($physPages -le 0 -or $cachePages -le $physPages)) { $details.cache_bytes=$cachePages*$page }
@{ram_total_bytes=$totalRam;ram_available_bytes=$availableRam;cpu_busy_fraction=$busy;memory_details=$details} | ConvertTo-Json -Compress
"""


# Keep the original one-shot query byte-identical for non-WSL/injected callers.
_WINDOWS_QUERY = _WINDOWS_COUNTER_SETUP + _WINDOWS_COUNTER_SAMPLE
_WINDOWS_SESSION_QUERY = _WINDOWS_COUNTER_SETUP + """
[Console]::Out.WriteLine('AR_COUNTER_READY_V1')
[Console]::Out.Flush()
$counterInput=[Console]::OpenStandardInput()
$counterByte=[byte[]]::new(1)
while($true) {
  $counterRequest=''
  $idle=[Diagnostics.Stopwatch]::StartNew()
  while($true) {
    $remaining=120000-$idle.ElapsedMilliseconds
    if($remaining -le 0) { return }
    $pending=$counterInput.ReadAsync($counterByte,0,1)
    if(-not $pending.Wait([int]$remaining)) { return }
    if($pending.Result -eq 0) { return }
    $digit=[int]$counterByte[0]
    if($digit -eq 10) { break }
    if($digit -lt 48 -or $digit -gt 57 -or $counterRequest.Length -ge 20) { throw 'Invalid counter request' }
    $counterRequest += [char]$digit
  }
  if($counterRequest.Length -eq 0) { throw 'Invalid counter request' }
  $counterJson=& {
""" + _WINDOWS_COUNTER_SAMPLE + """
  }
  [Console]::Out.WriteLine($counterRequest + "`t" + $counterJson)
  [Console]::Out.Flush()
}
"""
_WINDOWS_COUNTER_LOCK = threading.Lock()
_WINDOWS_COUNTER = None
_WINDOWS_COUNTER_KEY = None
_WINDOWS_COUNTER_STOPPED = False


def _windows_session_host(executable, *, prepare=False):
    global _WINDOWS_COUNTER, _WINDOWS_COUNTER_KEY
    from .windows_resource_counter import CounterProcessFailure, WindowsCounterProcess
    if not _WINDOWS_COUNTER_LOCK.acquire(blocking=False):
        raise RuntimeError('Windows resource query is already in progress')
    try:
        if _WINDOWS_COUNTER_STOPPED:
            raise RuntimeError('Windows resource observer is stopped')
        key = (os.getpid(), executable)
        if _WINDOWS_COUNTER is not None and (
            _WINDOWS_COUNTER_KEY != key or getattr(_WINDOWS_COUNTER, "_closed", False)
        ):
            _WINDOWS_COUNTER.close()
            _WINDOWS_COUNTER = None
        if _WINDOWS_COUNTER is None:
            _WINDOWS_COUNTER = WindowsCounterProcess([
                executable, '-NoLogo', '-NoProfile', '-NonInteractive',
                '-Command', _WINDOWS_SESSION_QUERY], ready_line=b'AR_COUNTER_READY_V1')
            _WINDOWS_COUNTER_KEY = key
        try:
            if prepare:
                return _WINDOWS_COUNTER.ensure_ready()
            data = _WINDOWS_COUNTER.query()
            return _checked_host(json.loads(data.decode('utf-8-sig')))
        except CounterProcessFailure as exc:
            raise _CounterFailure(exc.kind) from exc
        except (ValueError, TypeError, KeyError, UnicodeError) as primary:
            # Invalid measurements cannot leave a reusable protocol session.
            try:
                _WINDOWS_COUNTER.close()
            except Exception as cleanup:
                primary.add_note('Counter cleanup also failed: ' + type(cleanup).__name__)
            else:
                _WINDOWS_COUNTER = None
            raise
    finally:
        _WINDOWS_COUNTER_LOCK.release()


def close_windows_host_counter():
    """The app shutdown owner stops this process before reporting clean closure."""
    global _WINDOWS_COUNTER, _WINDOWS_COUNTER_STOPPED
    _WINDOWS_COUNTER_STOPPED = True
    if not _WINDOWS_COUNTER_LOCK.acquire(timeout=7):
        raise RuntimeError('Windows resource observer did not finish shutdown')
    try:
        if _WINDOWS_COUNTER is not None:
            _WINDOWS_COUNTER.close()
            _WINDOWS_COUNTER = None
    finally:
        _WINDOWS_COUNTER_LOCK.release()


class WindowsHostCounterShutdownParticipant:
    participant_id = 'windows-resource-counter'

    def stop(self):
        close_windows_host_counter()
        return {'clean': True, 'active_counter_processes': 0}


def _checked_host(value):
    required = {"ram_total_bytes", "ram_available_bytes", "cpu_busy_fraction"}
    if (not isinstance(value, dict) or not required <= set(value)
            or not set(value) <= required | {"memory_details"}):
        raise ValueError("Host headroom response has unexpected fields")
    total, available, busy = (value[name] for name in (
        "ram_total_bytes", "ram_available_bytes", "cpu_busy_fraction"))
    if (type(total) is not int or type(available) is not int
            or not 0 <= available <= total or total < 1
            or isinstance(busy, bool) or not isinstance(busy, (float, int))
            or not math.isfinite(busy) or not 0 <= busy <= 1):
        raise ValueError("Host headroom response has invalid counters")
    if "memory_details" in value:
        checked_memory_details(value["memory_details"])
    return value


def _counter_output(arguments, *, timeout):
    # Counter output is never accumulated without a bound in Python memory.
    # Commands and their wall-time are fixed; stderr is not credential evidence.
    with TemporaryFile(mode="w+b") as output:
        try:
            result = subprocess.run(
                arguments, stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.DEVNULL, timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as exc:
            raise _CounterFailure('timeout') from exc
        output.seek(0)
        data = output.read(16_385)
    if result.returncode:
        raise _CounterFailure('exit')
    if len(data) > 16_384:
        raise _CounterFailure('output_limit')
    return data


def windows_host_observer_environment():
    """Retain only the host counter executable across a private Linux PATH.

    Speech deliberately removes Windows applications from PATH. Capture the
    existing observer before that boundary; children inherit this one absolute
    executable, not the Windows search path or arbitrary counter arguments.
    """
    executable = os.environ.get("AR_WINDOWS_RESOURCE_POWERSHELL") or shutil.which("powershell.exe")
    if not executable:
        return {}
    path = Path(executable)
    if not path.is_absolute() or path.name.lower() != "powershell.exe" or not path.is_file():
        raise RuntimeError("Windows host counter executable is unavailable")
    return {"AR_WINDOWS_RESOURCE_POWERSHELL": str(path)}


def _windows_host():
    try:
        executable = windows_host_observer_environment().get("AR_WINDOWS_RESOURCE_POWERSHELL")
        if not executable:
            raise RuntimeError("Windows host observation is unavailable")
        if sys.platform.startswith('linux'):
            with Path('/proc/sys/kernel/osrelease').open(encoding='ascii') as stream:
                if 'microsoft' in stream.read(512).lower():
                    return _windows_session_host(executable)
        data = _counter_output(
            [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_QUERY],
            timeout=4,
        )
        return _checked_host(json.loads(data.decode("utf-8-sig")))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise _ObservationFailure(_observation_failure_code(exc, 'windows')) from exc


def prepare_host_headroom():
    """Bounded WSL counter startup, before the fresh host/GPU sample clock."""
    try:
        if sys.platform.startswith('linux'):
            with Path('/proc/sys/kernel/osrelease').open(encoding='ascii') as stream:
                if 'microsoft' in stream.read(512).lower():
                    executable = windows_host_observer_environment().get('AR_WINDOWS_RESOURCE_POWERSHELL')
                    if not executable:
                        raise RuntimeError('Windows host observation is unavailable')
                    _windows_session_host(executable, prepare=True)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        code = _observation_failure_code(exc, 'windows')
        raise _ObservationFailure('windows_prepare_' + code.removeprefix('windows_')) from exc


def observe_host_headroom(*, counter_source=None, windows_observer=_windows_host):
    """Fresh counters without CUDA initialization, downloads or healthy-sample caching."""
    if windows_observer is _windows_host:
        prepare_host_headroom()
    started = time.monotonic()
    source = counter_source or default_resource_counter_source()
    read = getattr(source, "read_pressure", source.read)
    before = read()
    time.sleep(0.05)
    after = read()
    total_delta = after.cpu_total_seconds - before.cpu_total_seconds
    idle_delta = after.cpu_idle_seconds - before.cpu_idle_seconds
    # Subtracting large cumulative floats can put idle just above total on an
    # idle host. Allow only representational roundoff, capped at one microsecond;
    # a real counter reversal or zero elapsed CPU time still refuses the sample.
    roundoff = min(1e-6, math.fsum(math.ulp(value) for value in (
        before.cpu_total_seconds, after.cpu_total_seconds,
        before.cpu_idle_seconds, after.cpu_idle_seconds)))
    if total_delta <= 0 or not -roundoff <= idle_delta <= total_delta + roundoff:
        raise RuntimeError("CPU counters did not advance monotonically")
    idle_delta = min(total_delta, max(0.0, idle_delta))
    guest = _checked_host({
        "ram_total_bytes": after.ram_total_bytes,
        "ram_available_bytes": after.ram_available_bytes,
        "cpu_busy_fraction": (total_delta - idle_delta) / total_delta,
        "memory_details": getattr(after, "memory_details", {}),
    })
    is_wsl = False
    if sys.platform.startswith("linux"):
        with Path("/proc/sys/kernel/osrelease").open(encoding="ascii") as stream:
            is_wsl = "microsoft" in stream.read(512).lower()
    hosts = {"windows" if sys.platform == "win32" else "linux": guest}
    if is_wsl:
        # Guest cache size cannot tell us how many pages Windows can reclaim
        # in time for admission. Keep each domain's measured availability independent.
        hosts["windows"] = _checked_host(windows_observer())
    domains = []
    for name, item in hosts.items():
        margin = max(512 * _MIB, item["ram_total_bytes"] // 10)
        headroom = max(0, item["ram_available_bytes"] - margin)
        domains.append({"domain": name, **item, "margin_bytes": margin,
                        "ram_headroom_bytes": headroom})
    cpu = max(domains, key=lambda item: item["cpu_busy_fraction"])
    allocation = source.read_allocation_limits() if hasattr(source, "read_allocation_limits") else {"state": "not_observed"}
    if allocation.get("memory_limit_bytes") is not None:
        limit = allocation["memory_limit_bytes"]
        available = min(limit, allocation["memory_available_bytes"])
        margin = max(512 * _MIB, limit // 10)
        domains.append({"domain": "cgroup", "ram_total_bytes": limit, "ram_available_bytes": available,
                        "margin_bytes": margin, "ram_headroom_bytes": max(0, available-margin)})
    ram = min(domains, key=lambda item: item["ram_headroom_bytes"])
    return {
        "cpu_busy_fraction": cpu["cpu_busy_fraction"],
        "ram_headroom_bytes": ram["ram_headroom_bytes"],
        "windows_host_checked": is_wsl or sys.platform == "win32",
        "cpu_limiting_domain": cpu["domain"], "ram_limiting_domain": ram["domain"],
        "collection_started_monotonic": started, "domains": domains,
        "allocation_limits": allocation,
    }


def observe_planning_headroom(context):
    """Explicit advisory probe using the same host margins as batch admission.

    Never cache a healthy sample or acquire a workload reservation. Share the
    sampling lock so planning cannot fan out host queries alongside admission.
    """
    from .application_services import ApplicationServiceError

    def check_active():
        if context.cancelled():
            raise ApplicationServiceError("resources.cancelled", "Hardware observation was cancelled", status=409)
        if context.deadline_expired():
            raise ApplicationServiceError("resources.deadline", "Hardware observation exceeded its deadline", status=504)

    def unavailable(reason):
        return {"state": "unavailable", "reason": reason, "advisory_only": True,
                "requires_admission_recheck": True}

    check_active()
    deadline = getattr(context, "deadline_monotonic_ns", None)
    if deadline is not None:
        # Cold WSL needs up to4s preparation,4s sampling and2.5s owned
        # cleanup. Refuse short requests before starting this advisory probe.
        minimum_ns = 5_000_000_000
        if sys.platform.startswith("linux"):
            try:
                with Path("/proc/sys/kernel/osrelease").open(encoding="ascii") as stream:
                    if "microsoft" in stream.read(512).lower():
                        minimum_ns = 11_000_000_000
            except (OSError, UnicodeError) as error:
                note_failure("resources.planning_probe_failed",
                             "The host kind could not be read, so the hardware headroom check was reported "
                             "as unavailable.",
                             component="host_resource_pressure", error=error,
                             code="resources.os_release_unreadable")
                return unavailable("fresh_headroom_unavailable")
        if deadline - time.monotonic_ns() < minimum_ns:
            return unavailable("insufficient_probe_time")
    if not _SAMPLING_LOCK.acquire(blocking=False):
        return unavailable("query_busy")
    try:
        try:
            host = observe_host_headroom()
            age = time.monotonic() - host["collection_started_monotonic"]
            if not 0 <= age <= _MAX_COLLECTION_AGE_SECONDS:
                raise RuntimeError("Host collection is stale")
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as note_error:
            note_failure("resources.planning_probe_failed",
                         "The host hardware headroom could not be read, so the check was reported as unavailable.",
                         component="host_resource_pressure", error=note_error,
                         code="resources.host_headroom_unreadable",
                         observation_code=getattr(note_error, "code", None))
            check_active()
            return unavailable("fresh_headroom_unavailable")
        check_active()
        return {"state": "available", "observed_at_ns": max(time.time_ns(), 1),
                "advisory_only": True, "requires_admission_recheck": True,
                "cpu_busy_fraction": host["cpu_busy_fraction"],
                "batch_cpu_busy_limit_fraction": BATCH_CPU_BUSY_LIMIT,
                "ram_headroom_bytes": host["ram_headroom_bytes"],
                "cpu_limiting_domain": host["cpu_limiting_domain"],
                "ram_limiting_domain": host["ram_limiting_domain"],
                "windows_host_checked": host["windows_host_checked"],
                "domains": host["domains"],
                "allocation_limits": host.get("allocation_limits", {"state": "not_observed"}),
                "memory_accounting": "Physical available RAM already includes reclaimable cache; do not add cache or swap. Windows commit is a separate allocation ceiling, not RAM.",
                "suggested_action": ("defer_new_batch" if host["cpu_busy_fraction"] >= BATCH_CPU_BUSY_LIMIT
                                     or host["ram_headroom_bytes"] <= 0 or _commit_refusal(host, 0) else "check_job_reservations")}
    finally:
        _SAMPLING_LOCK.release()


def _commit_refusal(host, required_ram):
    for domain in host.get("domains", ()):
        details = checked_memory_details(domain.get("memory_details", {}))
        if domain.get("domain") != "windows" or "commit_limit_bytes" not in details:
            continue
        # Same physical safety margin, independently applied to commit. A larger
        # pagefile can remove this limit but never adds physical admission room.
        free = details["commit_limit_bytes"] - details["commit_used_bytes"]
        room = max(0, free - domain["margin_bytes"])
        if room <= 0 or required_ram > room:
            return (f"host_pressure_commit: Windows allocation headroom is low; "
                    f"required={required_ram} available={room} bytes after margin; "
                    "release owned idle work or review the system pagefile")
    return None


def observe_gpu_headroom():
    data = _counter_output(
        ["nvidia-smi", "--query-gpu=uuid,memory.free", "--format=csv,noheader,nounits"],
        timeout=3,
    )
    values = {}
    for line in data.decode("ascii").splitlines():
        fields = [part.strip() for part in line.split(",")]
        if len(fields) != 2 or not fields[0].startswith("GPU-") or fields[0] in values:
            raise ValueError("Invalid GPU headroom response")
        free_mb = float(fields[1])
        if not math.isfinite(free_mb) or free_mb < 0:
            raise ValueError("Invalid GPU free memory")
        values[fields[0]] = max(0, int(free_mb * _MIB) - 512 * _MIB)
    return values


@dataclass
class _ResidentObservation:
    preparation_started: float
    observers: tuple
    started: float | None = None
    done: threading.Event = field(default_factory=threading.Event)
    followers: int = 0
    reason: str | None = None
    failed: bool = True


_MAX_RESIDENT_OBSERVATION_FOLLOWERS = 64
_MAX_PREPARATION_WAIT_SECONDS = 7.0  # Fixed four-second setup plus owned cleanup.


class HostResourcePressureGuard:
    """Keep cleanup/interactive work available; refuse new heavy work on pressure.

    Cold allocations never reuse healthy samples. Resident effects may join
    an already running observation on this guard only; no completed healthy
    sample can authorize later work. Each broker caller rechecks its own lease.
    """
    def __init__(self, *, host_observer=observe_host_headroom, gpu_observer=observe_gpu_headroom, host_preparer=None):
        self.host_observer = host_observer
        self.host_preparer = (prepare_host_headroom if host_observer is observe_host_headroom else (lambda: None)) if host_preparer is None else host_preparer
        self.gpu_observer = gpu_observer
        self._resident_lock = threading.Lock()
        self._resident_observation = None
        self._admission_observation = threading.local()

    def __call__(self, request):
        # Refusals and skipped observations cannot reuse a previous success.
        self._admission_observation.started = None
        return self._check(request, force=False, additional_allocation=True)

    def last_observation_started(self):
        """Actual collection start for this thread, never counter preparation."""
        return getattr(self._admission_observation, "started", None)

    def verification_cache_headroom(self, reserved_bytes):
        """Fresh RAM/commit observation for reclaimable cache, never admission."""
        if type(reserved_bytes) is not int or reserved_bytes < 0:
            raise ValueError("invalid verification reservation")
        if not _SAMPLING_LOCK.acquire(blocking=False):
            return None
        try:
            self.host_preparer()
            started = time.monotonic()
            host = self.host_observer()
            started = host.get("collection_started_monotonic", started)
            if (not 0 <= time.monotonic()-started <= _MAX_COLLECTION_AGE_SECONDS
                    or host["cpu_busy_fraction"] >= BATCH_CPU_BUSY_LIMIT
                    or host["ram_headroom_bytes"] < reserved_bytes
                    or _commit_refusal(host, reserved_bytes)):
                return None
            return host["ram_headroom_bytes"], started
        finally:
            _SAMPLING_LOCK.release()

    def for_effect(self, request, *, additional_allocation=False):
        """Observe pressure without reserving a resident workload's memory twice."""
        return self.for_effect_interruptible(request, additional_allocation=additional_allocation)

    def for_effect_interruptible(self, request, *, additional_allocation=False, interrupted=None):
        if request.admission_class.name != "batch":
            return None
        if interrupted is not None and interrupted():
            return _INTERRUPTED_REASON
        if additional_allocation:
            reason = self._check(request, force=True, additional_allocation=True,
                                 interrupted=interrupted)
            if interrupted is not None and interrupted():
                return _INTERRUPTED_REASON
            return reason
        observers = (self.host_observer, self.gpu_observer, self.host_preparer, BATCH_CPU_BUSY_LIMIT, _MAX_COLLECTION_AGE_SECONDS)
        with self._resident_lock:
            cohort = self._resident_observation
            leader = cohort is None
            if leader:
                cohort = _ResidentObservation(time.monotonic(), observers)
                self._resident_observation = cohort
            else:
                if (cohort.observers != observers
                        or cohort.followers >= _MAX_RESIDENT_OBSERVATION_FOLLOWERS):
                    return "host_pressure_sampling: resident observation cohort is unavailable; retry shortly"
                cohort.followers += 1
        if leader:
            try:
                def prepared():
                    cohort.started = time.monotonic()

                def locked():
                    # Queueing for the shared lock is not counter preparation.
                    cohort.preparation_started = time.monotonic()

                def collection_interrupted():
                    if interrupted is None or not interrupted():
                        return False
                    with self._resident_lock:
                        if cohort.followers:
                            return False
                        # Stop accepting followers before abandoning the collection.
                        if self._resident_observation is cohort:
                            self._resident_observation = None
                        return True

                cohort.reason = self._check(request, force=True, additional_allocation=False,
                                            on_prepared=prepared, on_locked=locked,
                                            interrupted=collection_interrupted if interrupted is not None else None)
                cohort.failed = False
            finally:
                # Clear before publishing: later callers must start a new check,
                # never join a completed healthy observation.
                with self._resident_lock:
                    if self._resident_observation is cohort:
                        self._resident_observation = None
                    cohort.done.set()
        else:
            try:
                while not cohort.done.is_set():
                    if interrupted is not None and interrupted():
                        return _INTERRUPTED_REASON
                    start = cohort.started
                    if start is None:
                        if time.monotonic() - cohort.preparation_started >= _MAX_PREPARATION_WAIT_SECONDS:
                            return "host_pressure_unknown: joined resource preparation exceeded its setup budget"
                    elif time.monotonic() - start >= _MAX_COLLECTION_AGE_SECONDS:
                        return "host_pressure_unknown: joined resource observation exceeded its freshness budget"
                    cohort.done.wait(0.05)
            finally:
                with self._resident_lock:
                    cohort.followers -= 1
        if interrupted is not None and interrupted():
            return _INTERRUPTED_REASON
        if not cohort.failed and cohort.started is None and cohort.reason is not None:
            return cohort.reason  # A setup/held refusal never becomes health.
        if cohort.failed or cohort.started is None or not 0 <= time.monotonic() - cohort.started <= _MAX_COLLECTION_AGE_SECONDS:
            return "host_pressure_unknown: joined resource observation is unavailable or stale"
        return cohort.reason

    def _check(self, request, *, force, additional_allocation, on_prepared=None, on_locked=None,
               interrupted=None):
        global _REFUSAL_HOLD
        if request.admission_class.name != "batch":
            return None
        resources = request.requested
        # A model call or a step's owner waits on its provider, not on this machine.
        if (not force and resources.cpu_millicores < 1000 and resources.ram_bytes <= _SMALL_RAM_BYTES
                and not any(resources.vram_bytes_by_device.values())):
            return None
        if interrupted is not None and interrupted():
            return _INTERRUPTED_REASON
        # Bound before the lock: the except/finally below may use them whatever raises.
        observers = (self.host_observer, self.gpu_observer, self.host_preparer)
        devices = ()
        gpu_started = False
        gpu_executor = None
        observation_domain = 'host'
        if not _acquire_sampling_lock(interrupted):
            if interrupted is not None and interrupted():
                return _INTERRUPTED_REASON
            return "host_pressure_sampling: another resource check is in progress; retry shortly"
        try:  # From here the finally always releases _SAMPLING_LOCK, even if on_locked() or setup raises.
            if interrupted is not None and interrupted():
                return _INTERRUPTED_REASON
            if on_locked is not None:
                on_locked()
            if interrupted is not None and interrupted():
                return _INTERRUPTED_REASON
            if additional_allocation:
                devices = tuple(sorted(device for device, amount in resources.vram_bytes_by_device.items() if amount))
            now = time.monotonic()
            if _REFUSAL_HOLD is not None:
                owner, scope, until, held_reason = _REFUSAL_HOLD
                if owner == observers and (scope is None or scope == devices) and now < until:
                    return held_reason + f"; recent refusal, retry after {until-now:.1f}s"
            _REFUSAL_HOLD = None
            self.host_preparer()
            if on_prepared is not None:
                on_prepared()
            # Independent fixed, bounded counter commands overlap. Serial GPU
            # collection was ageing otherwise valid Windows/WSL observations.
            # Retain the earliest start and the same three-second freshness cap.
            gpu_collection_started = None
            if devices:
                gpu_collection_started = time.monotonic()
                gpu_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ar-gpu-counter")
                gpu_future = gpu_executor.submit(self.gpu_observer)
            host = self.host_observer()
            started = host["collection_started_monotonic"]
            if gpu_collection_started is not None:
                started = min(started, gpu_collection_started)
            age = time.monotonic() - started
            if not 0 <= age <= _MAX_COLLECTION_AGE_SECONDS:
                raise _ObservationFailure('sample_stale' if age > _MAX_COLLECTION_AGE_SECONDS else 'sample_invalid')
            if host["cpu_busy_fraction"] >= BATCH_CPU_BUSY_LIMIT:
                reason = ("host_pressure_cpu: wait for CPU headroom; domain="
                          + host["cpu_limiting_domain"] + f" busy={host['cpu_busy_fraction']:.0%}")
                _REFUSAL_HOLD = (observers, None, time.monotonic()+_REFUSAL_SECONDS, reason)
                return reason
            allocation = host.get("allocation_limits", {})
            cpu_capacity = allocation.get("cpu_capacity_millicores")
            if additional_allocation and cpu_capacity is not None and resources.cpu_millicores > cpu_capacity:
                return (f"host_capacity_exceeded: requested CPU exceeds current affinity/cgroup quota; "
                        f"required={resources.cpu_millicores} available={cpu_capacity} millicores")
            required_ram = resources.ram_bytes if additional_allocation else 0
            for domain in host.get("domains", ()):
                total, margin = domain["ram_total_bytes"], domain["margin_bytes"]
                if type(total) is not int or type(margin) is not int or total < 0 or margin < 0:
                    raise ValueError("Invalid host capacity")
                if required_ram > max(0, total - margin):
                    return (f"host_capacity_exceeded: request exceeds current {domain['domain']} capacity; "
                            f"required={required_ram} total={total} margin={margin} bytes")
            commit_refusal = _commit_refusal(host, required_ram)
            if commit_refusal:
                return commit_refusal
            if host["ram_headroom_bytes"] <= 0 or required_ram > host["ram_headroom_bytes"]:
                # This refusal is request-sized: do not hold unrelated smaller work.
                return ("host_pressure_ram: wait for memory headroom; domain="
                        + host["ram_limiting_domain"] + f" required={required_ram} available={host['ram_headroom_bytes']} bytes")
            if devices:
                gpu_started = True
                observation_domain = 'gpu'
                available = gpu_future.result()
                for device, required in resources.vram_bytes_by_device.items():
                    if required and (device not in available or required > available[device]):
                        return (f"host_pressure_vram: GPU {device} required={required} "
                                f"available={available.get(device, 'unknown')} bytes after margin")
            # Host data may have aged while querying GPUs. Never timestamp it
            # afresh merely because the last subprocess just returned.
            if time.monotonic() - started > _MAX_COLLECTION_AGE_SECONDS:
                raise _ObservationFailure('sample_stale')
            if additional_allocation:
                # Reuse this observation for cache hints only. The request-local
                # scope is absent outside verification; admission stays unchanged.
                from .verification_read_cache import record_verification_headroom
                record_verification_headroom(host["ram_headroom_bytes"], resources.ram_bytes, observed_at=started)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            # Do not convert absent Windows/GPU counters into a healthy result.
            reason = ('host_pressure_unknown: observation=' + _observation_failure_code(exc, observation_domain)
                      + '; fresh system headroom could not be checked')
            _REFUSAL_HOLD = (observers, devices if gpu_started else None,
                             time.monotonic()+_REFUSAL_SECONDS, reason)
            return reason
        finally:
            try:
                if gpu_executor is not None:
                    # A refusal must not leave a counter thread or subprocess
                    # running beyond this serialized observation boundary.
                    gpu_executor.shutdown(wait=True, cancel_futures=True)
            finally:
                _SAMPLING_LOCK.release()
        if additional_allocation and interrupted is not None and interrupted():
            return _INTERRUPTED_REASON
        self._admission_observation.started = started
        return None
