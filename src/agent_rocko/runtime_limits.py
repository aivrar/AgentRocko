"""AR-owned process limits transferred from Omni's workload controls."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
import os
import shutil
import sys
import threading
from pathlib import Path


_WORKLOAD_CGROUP_LOCK = threading.Lock()
WORKER_NOFILE_MINIMUM = 65536
TTS_CPU_POOL_ORIGIN = "AR_TTS_INHERITED_CPU_POOL_ENV"
_NATIVE_CPU_POOL_KEYS = ("OMP_NUM_THREADS", "OMP_THREAD_LIMIT", "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "BLIS_NUM_THREADS")


def _default_cgroup_candidates() -> tuple[Path, ...]:
    configured = os.environ.get("AR_WORKLOAD_CGROUP")
    if configured:
        return (Path(configured),)
    return (
        Path("/sys/fs/cgroup/agent-rocko/workloads"),
        Path("/sys/fs/cgroup/memory/agent-rocko/workloads"),
    )


def _workload_cgroup(cgroup_root: str | Path | None = None) -> Path | None:
    candidates = (
        (Path(cgroup_root),) if cgroup_root is not None else _default_cgroup_candidates()
    )
    return next((path for path in candidates if path.is_dir()), None)


def raise_nofile_limit(minimum: int = WORKER_NOFILE_MINIMUM) -> dict[str, object]:
    """Raise a worker's file-descriptor limit when the kernel permits it."""
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum <= 0:
        raise ValueError("minimum must be a positive integer")
    try:
        import resource
    except ImportError:
        return {
            "applied": False,
            "reason": "resource-module-unavailable",
            "soft": 0,
            "hard": 0,
        }
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        wanted = max(minimum, int(soft))
        if hard != resource.RLIM_INFINITY and hard >= 0:
            wanted = min(wanted, int(hard))
        if wanted <= soft:
            return {
                "applied": False,
                "reason": "already-at-or-above-target",
                "soft": soft,
                "hard": hard,
            }
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
        new_soft, new_hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        return {
            "applied": True,
            "reason": None,
            "soft": new_soft,
            "hard": new_hard,
        }
    except (OSError, ValueError) as exc:
        return {
            "applied": False,
            "reason": str(exc),
            "soft": 0,
            "hard": 0,
        }


def _active_workload_members(root: Path) -> tuple[int, ...] | None:
    members: set[int] = set()
    readable = False
    for name in ("tasks", "cgroup.procs"):
        path = root / name
        if not path.exists():
            continue
        try:
            members.update(
                int(line.strip())
                for line in path.read_text(encoding="ascii").splitlines()
                if line.strip()
            )
            readable = True
        except (OSError, ValueError):
            return None
    if not readable:
        return None
    return tuple(sorted(members))


def place_process_in_workload_cgroup(
    pid: int, *, cgroup_root: str | Path | None = None
) -> dict[str, object]:
    """Place one new worker into an optional AR workload cgroup."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise ValueError("pid must be a positive integer")
    root = _workload_cgroup(cgroup_root)
    if root is None:
        return {
            "applied": False,
            "pid": pid,
            "cgroup": None,
            "reason": "workload-cgroup-unavailable",
        }
    membership_file = root / (
        "cgroup.procs" if (root / "cgroup.procs").exists() else "tasks"
    )
    try:
        with _WORKLOAD_CGROUP_LOCK:
            membership_file.write_text(str(pid), encoding="ascii")
    except OSError as exc:
        raise RuntimeError(
            f"could not place process {pid} in AR workload cgroup: {exc}"
        ) from exc
    return {
        "applied": True,
        "pid": pid,
        "cgroup": str(root),
        "reason": None,
    }


def release_empty_workload_cache(
    *, cgroup_root: str | Path | None = None
) -> dict[str, object]:
    """Request cache reclaim only after the AR workload group is empty."""
    root = _workload_cgroup(cgroup_root)
    if root is None:
        return {
            "released": False,
            "reason": "workload-cgroup-unavailable",
            "members": [],
        }
    with _WORKLOAD_CGROUP_LOCK:
        members = _active_workload_members(root)
        if members is None:
            return {
                "released": False,
                "reason": "workload-membership-unreadable",
                "members": [],
            }
        if members:
            return {
                "released": False,
                "reason": "workload-processes-active",
                "members": list(members),
            }
        v1_reclaim = root / "memory.force_empty"
        v2_reclaim = root / "memory.reclaim"
        try:
            if v1_reclaim.exists():
                v1_reclaim.write_text("0", encoding="ascii")
            elif v2_reclaim.exists():
                v2_reclaim.write_text(str(1024 * 1024 * 1024), encoding="ascii")
            else:
                return {
                    "released": False,
                    "reason": "workload-cache-control-unavailable",
                    "members": [],
                }
        except OSError as exc:
            return {
                "released": False,
                "reason": f"workload-cache-release-failed: {exc}",
                "members": [],
            }
    return {"released": True, "reason": None, "members": []}



def _native_cpu_assignment(cpu_millicores, operation_id, *, whole_set=False):
    if type(cpu_millicores) is not int or cpu_millicores < 1:
        raise ValueError("cpu_millicores must be positive")
    if not isinstance(operation_id, str) or not operation_id:
        raise ValueError("operation_id must be nonempty")
    allowed = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else list(range(os.cpu_count() or 1))
    if not allowed:
        raise RuntimeError("No CPUs are available to this worker")
    usable = allowed[:max(1, len(allowed) - max(1, (len(allowed) + 3) // 4))]
    threads = min(max(1, cpu_millicores // 1000), len(usable))
    if whole_set:
        return threads, usable  # A quota sets the amount, so any free CPU may serve it.
    start = int.from_bytes(hashlib.sha256(operation_id.encode()).digest()[:4], "big") % len(usable)
    chosen = sorted(usable[(start + index) % len(usable)] for index in range(threads))
    return threads, chosen


def capture_tts_cpu_pool_origin(environment):
    """Remember user pool caps before the speech gateway limits its own pools."""
    values = {key: environment[key] for key in _NATIVE_CPU_POOL_KEYS if key in environment}
    if any(not isinstance(value, str) or not value.isascii() or not value.isdecimal()
           or len(value) > 5 or not 0 < int(value) <= 65536 for value in values.values()):
        return None
    return json.dumps(values, sort_keys=True, separators=(",", ":"))


def restore_tts_cpu_pool_origin(environment):
    """Remove gateway defaults only with a valid origin; old gateways stay capped."""
    result = dict(environment)
    raw = result.get(TTS_CPU_POOL_ORIGIN)
    if not isinstance(raw, str) or len(raw) > 2048:
        return result
    try:
        values = json.loads(raw)
    except (ValueError, RecursionError):
        return result
    if (not isinstance(values, dict) or set(values) - set(_NATIVE_CPU_POOL_KEYS)
            or capture_tts_cpu_pool_origin(values) is None):
        return result
    for key in _NATIVE_CPU_POOL_KEYS:
        if key in values:
            result[key] = values[key]
        elif "OMP_NUM_THREADS" in values:
            # Do not invent a larger MKL/OpenBLAS default that defeats a
            # user's general OpenMP cap. Explicit per-library caps still win.
            result[key] = values["OMP_NUM_THREADS"]
        else:
            result.pop(key, None)
    return result


def bounded_native_cpu_environment(environment, *, threads):
    """Set pool ceilings before native libraries are imported; no global mutation."""
    if type(threads) is not int or threads < 1:
        raise ValueError("threads must be positive")
    result = dict(environment)
    for key in _NATIVE_CPU_POOL_KEYS:
        current = result.get(key, "")
        if (
            isinstance(current, str)
            and len(current) <= 10
            and current.isascii()
            and current.isdecimal()
            and int(current) > 0
        ):
            result[key] = str(min(threads, int(current)))
        else:
            result[key] = str(threads)
    result["TOKENIZERS_PARALLELISM"] = "false"
    return result


def bounded_native_cpu_launch(arguments, environment, *, cpu_millicores, operation_id, whole_set=False):
    """Bound inherited worker CPU pools; on Linux fence affinity before exec.

    The CPU count is derived from the admitted claim and current affinity. A
    quarter of available logical CPUs stays outside background worker affinity.
    One-CPU machines retain one CPU. This is an affinity ceiling, not a
    fractional-core quota or a replacement for live host-pressure admission.
    """
    threads, chosen = _native_cpu_assignment(cpu_millicores, operation_id, whole_set=whole_set)
    result = bounded_native_cpu_environment(environment, threads=threads)
    command = tuple(arguments)
    if sys.platform.startswith("linux"):
        taskset, nice = shutil.which("taskset"), shutil.which("nice")
        if not taskset or not nice:
            raise RuntimeError("Bounded worker execution requires taskset and nice")
        command = (nice, "-n", "10", taskset, "--cpu-list", ",".join(map(str, chosen)), *command)
    return command, result


@contextmanager
def bounded_native_cpu_thread(*, cpu_millicores, operation_id):
    """Fence only the calling Linux thread and restore it even after failure.

    The owning process must cap native pools before imports. Do not wrap worker
    spawning or control/HTTP paths: those must retain the parent's CPU set.
    """
    _, chosen = _native_cpu_assignment(cpu_millicores, operation_id)
    if not sys.platform.startswith("linux"):
        yield
        return
    previous = os.sched_getaffinity(0)
    os.sched_setaffinity(0, chosen)
    try:
        yield
    finally:
        os.sched_setaffinity(0, previous)


__all__ = [
    "WORKER_NOFILE_MINIMUM",
    "bounded_native_cpu_launch",
    "place_process_in_workload_cgroup",
    "raise_nofile_limit",
    "release_empty_workload_cache",
]


def source_library_path_for_engine(engine_script, *, library_file=__file__):
    """Use this loaded source package only for an engine in the same checkout.

    Installed layouts and external engine trees retain sterile imports. Never
    pass through an inherited PYTHONPATH or a user-supplied source root.
    """
    library = Path(library_file).resolve().parent.parent
    script = Path(engine_script).resolve()
    if (library.name == "src" and script.is_file()
            and script.is_relative_to(library.parent / "engines")):
        return str(library)
    return None
