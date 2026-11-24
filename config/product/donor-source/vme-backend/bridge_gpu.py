"""GPU detection via nvidia-smi.

Read-only. We never import torch / CUDA / cupy here — that would allocate
VRAM on the bridge process itself, which is exactly what users with a
busy GPU don't want. Everything goes through `nvidia-smi --query-gpu`,
which talks to the driver and returns a CSV row per device.

Two endpoints worth knowing about:

  list_gpus() — full snapshot (name, driver, memory, util, temp, power).
                ~30-60 ms per call. Suitable for first paint and the
                periodic refresh that includes static fields.

  gpu_stats() — dynamic-only fields (memory used/free, util %, temp).
                ~15-30 ms per call. Suitable for polling at 1-2 Hz.

If `nvidia-smi` isn't present (CPU-only host, AMD/Intel), both functions
return [] and `has_nvidia_smi()` returns False. The bridge then reports
"no NVIDIA GPUs detected" rather than crashing.
"""
from __future__ import annotations

import shutil
import subprocess
from typing import Iterable

from bridge_core import log


# Static fields — driver and bus_id never change between samples, but
# polling them every tick wastes ~5-10 ms. We cache the static row at
# import time and only re-read on `list_gpus()` calls so a hot-add (a
# user plugging in an eGPU) eventually shows up without forcing a
# bridge restart.
_STATIC_FIELDS = (
    "index", "name", "uuid", "driver_version", "pci.bus_id",
    "memory.total",
)
_DYNAMIC_FIELDS = (
    "index", "memory.used", "memory.free",
    "utilization.gpu", "utilization.memory",
    "temperature.gpu", "power.draw", "power.limit",
)


def has_nvidia_smi() -> bool:
    return shutil.which("nvidia-smi") is not None


def _query(fields: Iterable[str], *, timeout: float = 5.0) -> list[dict]:
    """Run nvidia-smi --query-gpu=… --format=csv,noheader,nounits and
    return a list of dicts keyed by `fields`. Returns [] on any failure
    so callers can degrade to a CPU-only UI without try/except gymnastics."""
    if not has_nvidia_smi():
        return []
    cmd = [
        "nvidia-smi",
        "--query-gpu=" + ",".join(fields),
        "--format=csv,noheader,nounits",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError) as e:
        log.warning("nvidia-smi query failed: %s", e)
        return []
    if r.returncode != 0:
        log.warning("nvidia-smi rc=%d stderr=%s",
                    r.returncode, (r.stderr or "")[-200:])
        return []
    rows = []
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != len(list(fields)):
            # Skip malformed rows rather than scrambling the column order
            continue
        row = dict(zip(fields, parts))
        rows.append(row)
    return rows


def _coerce_int(v: str) -> int:
    """nvidia-smi sometimes returns '[N/A]' for fields like power.draw on
    devices without telemetry. Turn those into 0 so the UI doesn't have
    to special-case them."""
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _coerce_float(v: str) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def list_gpus() -> list[dict]:
    """Full snapshot of all visible NVIDIA GPUs. One dict per device.

    Fields:
      index           int    — zero-based, matches CUDA_VISIBLE_DEVICES
      name            str    — e.g. "NVIDIA GeForce RTX 3090"
      uuid            str    — stable identifier across reboots
      driver_version  str
      pci_bus_id      str
      mem_total_mb    int
      mem_used_mb     int
      mem_free_mb     int
      util_gpu        int    — 0-100
      util_mem        int    — 0-100
      temp_c          int
      power_w         float
      power_limit_w   float
      busy            bool   — heuristic: util_gpu >= 5% or mem_used > 10% of total
    """
    static = _query(_STATIC_FIELDS)
    if not static:
        return []
    dynamic = {row["index"]: row for row in _query(_DYNAMIC_FIELDS)}
    out = []
    for s in static:
        idx = _coerce_int(s.get("index", "0"))
        d = dynamic.get(s.get("index"), {})
        mem_total = _coerce_int(s.get("memory.total", "0"))
        mem_used = _coerce_int(d.get("memory.used", "0"))
        util_gpu = _coerce_int(d.get("utilization.gpu", "0"))
        busy = util_gpu >= 5 or (mem_total and mem_used >= mem_total // 10)
        out.append({
            "index": idx,
            "name": s.get("name", ""),
            "uuid": s.get("uuid", ""),
            "driver_version": s.get("driver_version", ""),
            "pci_bus_id": s.get("pci.bus_id", ""),
            "mem_total_mb": mem_total,
            "mem_used_mb": mem_used,
            "mem_free_mb": _coerce_int(d.get("memory.free", "0")),
            "util_gpu": util_gpu,
            "util_mem": _coerce_int(d.get("utilization.memory", "0")),
            "temp_c": _coerce_int(d.get("temperature.gpu", "0")),
            "power_w": _coerce_float(d.get("power.draw", "0")),
            "power_limit_w": _coerce_float(d.get("power.limit", "0")),
            "busy": bool(busy),
        })
    return out


def gpu_stats() -> list[dict]:
    """Dynamic-only fields, ordered by index. Cheaper than list_gpus()
    because it skips the static query. Use for periodic UI polling."""
    out = []
    for d in _query(_DYNAMIC_FIELDS):
        out.append({
            "index": _coerce_int(d.get("index", "0")),
            "mem_used_mb": _coerce_int(d.get("memory.used", "0")),
            "mem_free_mb": _coerce_int(d.get("memory.free", "0")),
            "util_gpu": _coerce_int(d.get("utilization.gpu", "0")),
            "util_mem": _coerce_int(d.get("utilization.memory", "0")),
            "temp_c": _coerce_int(d.get("temperature.gpu", "0")),
            "power_w": _coerce_float(d.get("power.draw", "0")),
        })
    return out
