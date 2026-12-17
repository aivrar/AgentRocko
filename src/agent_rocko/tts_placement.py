"""Dynamic part placement for speech workers.

Pure planning: given an engine's placeable parts and the live free memory of
each device, choose where every part goes. It never probes hardware, starts a
process or allocates memory; callers observe devices and re-plan at load.

Policy, in order:

1. The whole engine on the requested device (or, with no request, the GPU with
   the most free memory) when it fits beside the safety reserve.
2. Split: the primary part stays on that GPU and the remaining parts go to the
   other GPUs with the most headroom, then to the CPU for parts marked
   ``cpu_ok``.
3. With no device requested and no GPU able to hold the primary part, engines
   marked ``cpu_fallback`` run entirely on the CPU.

Engines without declared ``parts`` are one part named ``model``, so they keep
the single-device behaviour of the original capacity gate.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .tts_engine_registry import TTS_ENGINES
from .tts_precision import normalize_precision, precision_memory_factor

# A CUDA context on each additional GPU costs memory before any weights land.
SECONDARY_DEVICE_CONTEXT_GB = 0.5
_CUDA = re.compile(r"cuda:[0-9]+")


def eligible_gpus(model: str, devices: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Use the same architecture eligibility for preview and actual admission.

    A GPU with unknown capability cannot qualify for a declared minimum.
    """
    minimum = TTS_ENGINES[model].get("min_compute_capability")
    result = []
    for row in devices:
        if not isinstance(row.get("id"), str) or not _CUDA.fullmatch(row["id"]):
            continue
        capability = row.get("compute_capability")
        if minimum is not None and (isinstance(capability, bool)
                or not isinstance(capability, (int, float))
                or not math.isfinite(capability) or capability < minimum):
            continue
        result.append(row)
    return result


def engine_parts(model: str, precision: str | None = None,
                 *, estimate_gb: float | None = None) -> dict[str, dict[str, Any]]:
    """Planning parts for ``model``; the first part is primary.

    ``estimate_gb`` overrides a single-part engine's estimate (for example the
    Whisper size being loaded).
    """
    entry = TTS_ENGINES[model]
    factor = precision_memory_factor(precision or "auto")
    declared = entry.get("parts")
    if not declared or estimate_gb is not None:
        amount = float(entry["vram_gb"] if estimate_gb is None else estimate_gb)
        return {"model": {"vram_gb": amount * factor, "cpu_ok": False}}
    return {
        name: {"vram_gb": float(spec["vram_gb"]) * factor, "cpu_ok": bool(spec.get("cpu_ok", False))}
        for name, spec in declared.items()
    }


def _blocked(reason: str, device: str | None, **extra: Any) -> dict[str, Any]:
    return {"status": "blocked", "primary": device, "placement": {}, "vram_mb_by_device": {},
            "cpu_parts": [], "reason": reason, **extra}


def _requested_parts(parts: Mapping[str, Mapping[str, Any]], placement: Any,
                     *, allow_whole_cpu: bool) -> dict[str, str]:
    if not isinstance(placement, Mapping) or set(placement) != set(parts):
        raise ValueError("Choose a device for every model part, with no extra parts")
    if any(not isinstance(value, str) or (value != "cpu" and not _CUDA.fullmatch(value))
           for value in placement.values()):
        raise ValueError("Part devices must be cpu or cuda:N")
    whole_cpu = all(value == "cpu" for value in placement.values())
    for name in parts:
        if placement[name] == "cpu" and not (whole_cpu and allow_whole_cpu) and not parts[name].get("cpu_ok"):
            raise ValueError(f"The {name} part needs a CUDA GPU")
    return {name: placement[name] for name in parts}


def normalize_part_placement(model: str, placement: Any, *,
                             requested_device: str | None = None) -> dict[str, str] | None:
    """Validate a complete physical-device map without observing hardware."""
    if placement is None:
        return None
    parts = engine_parts(model)
    result = _requested_parts(parts, placement, allow_whole_cpu=not TTS_ENGINES[model].get("requires_gpu"))
    primary = result[next(iter(parts))]
    if requested_device is not None and requested_device != primary:
        raise ValueError("The main device must match the first model part")
    if TTS_ENGINES[model].get("requires_gpu") and primary == "cpu":
        raise ValueError("The main model part requires a supported CUDA GPU")
    return result


def plan_placement(
    parts: Mapping[str, Mapping[str, Any]],
    requested_device: str | None,
    devices: Sequence[Mapping[str, Any]],
    *,
    reserve_gb: float,
    cpu_fallback: bool = False,
    allow_split: bool = True,
    placement: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return a placement decision for ``parts`` (see module docstring)."""
    if not parts:
        raise ValueError("A speech engine needs at least one part")
    if not math.isfinite(reserve_gb) or reserve_gb < 0:
        raise ValueError("The speech safety reserve is invalid")
    names = list(parts)
    need_gb = {name: float(parts[name]["vram_gb"]) for name in names}
    if any(not math.isfinite(value) or value < 0 for value in need_gb.values()):
        raise ValueError("Speech part memory must be finite and nonnegative")
    total_gb = sum(need_gb.values())

    def mb(gb: float) -> int:
        # Same rounding as the original single-device gate.
        return int(gb * 1024)

    need_mb = {name: mb(need_gb[name]) for name in names}
    total_mb = mb(total_gb)
    required_total_mb = mb(total_gb + reserve_gb)
    reserve_mb = mb(reserve_gb)
    context_mb = mb(SECONDARY_DEVICE_CONTEXT_GB)

    if placement is not None:
        chosen = _requested_parts(parts, placement, allow_whole_cpu=cpu_fallback)
        primary = chosen[names[0]]
        if requested_device is not None and requested_device != primary:
            raise ValueError("The main device must match the first model part")
        free = {row["id"]: row["vram_free_mb"] for row in devices
                if isinstance(row.get("id"), str) and _CUDA.fullmatch(row["id"])
                and type(row.get("vram_free_mb")) is int and row["vram_free_mb"] >= 0}
        booked: dict[str, int] = {}
        for name, target in chosen.items():
            if target != "cpu":
                if target not in free:
                    return _blocked(f"CUDA device {target} is not available or supported.", primary)
                booked[target] = booked.get(target, 0) + need_mb[name]
        for target in booked:
            if target != primary:
                booked[target] += context_mb
            if booked[target] + reserve_mb > free[target]:
                return _blocked(f"The selected parts need more free memory on {target}; choose another device or unload a model.",
                                primary, free_mb=free[target], required_mb=booked[target] + reserve_mb)
        return {"status": "ready", "primary": primary, "placement": chosen,
                "vram_mb_by_device": booked, "cpu_parts": [name for name in names if chosen[name] == "cpu"],
                "free_mb": free.get(primary),
                "required_mb": booked.get(primary, 0) + reserve_mb if primary != "cpu" else None,
                "reason": "Selected model parts fit the current memory estimates; load checks again."}

    if requested_device == "cpu":
        return {"status": "ready", "primary": "cpu", "placement": {n: "cpu" for n in names},
                "vram_mb_by_device": {}, "cpu_parts": names,
                "reason": "CPU selected; RAM availability is checked during load."}
    if requested_device is not None and not _CUDA.fullmatch(requested_device):
        return _blocked("Choose CPU or an available CUDA device.", requested_device)

    free = {}
    for row in devices:
        device_id = row.get("id")
        value = row.get("vram_free_mb")
        if isinstance(device_id, str) and _CUDA.fullmatch(device_id) and type(value) is int and value >= 0:
            free[device_id] = value

    if requested_device is not None:
        if requested_device not in free:
            return _blocked(f"CUDA device {requested_device} is not available.", requested_device)
        primaries = [requested_device]
    else:
        primaries = sorted(free, key=lambda device_id: (-free[device_id], device_id))

    for primary in primaries:
        if not required_total_mb or free[primary] >= required_total_mb:
            return {"status": "ready", "primary": primary, "placement": {n: primary for n in names},
                    "vram_mb_by_device": {primary: total_mb}, "cpu_parts": [],
                    "free_mb": free[primary], "required_mb": required_total_mb,
                    "reason": "Current free VRAM meets the model estimate and safety reserve; load checks again."}

    if allow_split and len(names) > 1:
        for primary in primaries:
            head = names[0]
            if free[primary] < need_mb[head] + reserve_mb:
                continue
            remaining = dict(free)
            remaining[primary] -= need_mb[head]
            placement = {head: primary}
            booked = {primary: need_mb[head]}
            cpu_parts: list[str] = []
            feasible = True
            for name in sorted(names[1:], key=lambda part: -need_mb[part]):
                if remaining[primary] >= need_mb[name] + reserve_mb:
                    target = primary
                    cost = need_mb[name]
                else:
                    target, cost = None, 0
                    for device_id in sorted(remaining, key=lambda d: (-remaining[d], d)):
                        if device_id == primary:
                            continue
                        extra = 0 if device_id in booked else context_mb
                        if remaining[device_id] >= need_mb[name] + extra + reserve_mb:
                            target, cost = device_id, need_mb[name] + extra
                            break
                if target is None:
                    if parts[name].get("cpu_ok"):
                        placement[name] = "cpu"
                        cpu_parts.append(name)
                        continue
                    feasible = False
                    break
                placement[name] = target
                remaining[target] -= cost
                booked[target] = booked.get(target, 0) + cost
            if feasible:
                ordered = {name: placement[name] for name in names}
                spread = ", ".join(f"{part}→{device}" for part, device in ordered.items())
                return {"status": "ready", "primary": primary, "placement": ordered,
                        "vram_mb_by_device": booked, "cpu_parts": cpu_parts,
                        "free_mb": free[primary], "required_mb": need_mb[head] + reserve_mb,
                        "reason": f"Split across devices to fit current free memory: {spread}. Load checks again."}

    if requested_device is None and cpu_fallback:
        return {"status": "ready", "primary": "cpu", "placement": {n: "cpu" for n in names},
                "vram_mb_by_device": {}, "cpu_parts": names,
                "reason": "No GPU has room for this engine now; it will run on the CPU (slower)."}

    device = requested_device or (primaries[0] if primaries else None)
    if device is None:
        return _blocked("No CUDA device is available and this engine needs a GPU.", None)
    required_mb = required_total_mb
    return _blocked(
        f"Refusing to load on {device}: {free[device] / 1024:.1f} GiB VRAM is free, but the "
        f"model estimate plus safety reserve is {required_mb / 1024:.1f} GiB"
        + (" and no split across the other devices fits" if allow_split and len(names) > 1 else "")
        + ". Unload another model, choose a different device, or explicitly lower "
          "TTS_SERVER_GPU_RESERVE_GB.",
        device, free_mb=free[device], required_mb=required_mb,
    )


def plan_speech_load(model: str, requested_device: str | None,
                     devices: Sequence[Mapping[str, Any]], *, precision: str | None = None,
                     placement: Mapping[str, str] | None = None, reserve_gb: float = 1.5) -> dict[str, Any]:
    """Shared pure policy for the public preview and live worker admission."""
    entry = TTS_ENGINES[model]
    precision = normalize_precision(model, precision)
    if placement is None and requested_device == "cuda":
        requested_device = "cuda:0"
    placement = normalize_part_placement(model, placement, requested_device=requested_device)
    parts = engine_parts(model, precision, estimate_gb=entry.get("worker_base_vram_gb"))
    if not math.isfinite(reserve_gb):
        raise ValueError("The speech safety reserve is invalid")
    reserve_gb = max(0.0, reserve_gb)
    requires_gpu = bool(entry.get("requires_gpu"))
    gpus = eligible_gpus(model, devices)
    if requested_device == "cpu" and requires_gpu:
        plan = _blocked("This speech engine requires a supported CUDA GPU.", "cpu")
    else:
        plan = plan_placement(parts, requested_device, gpus, reserve_gb=reserve_gb,
            placement=placement,
            cpu_fallback=not requires_gpu and (placement is not None or bool(entry.get("cpu_fallback"))))
        if placement is None and requested_device is None and not gpus and not requires_gpu:
            plan = plan_placement(parts, "cpu", [], reserve_gb=reserve_gb)
    plan.setdefault("free_mb", None)
    plan.setdefault("required_mb", None)
    plan["device"] = plan["primary"] if requested_device is None else requested_device
    plan["estimate_mb"] = None if plan["primary"] == "cpu" else int(sum(part["vram_gb"] for part in parts.values()) * 1024)
    if plan["reason"].startswith("Refusing to load on"):
        plan["reason"] = plan["reason"].replace("Refusing to load on", f"Refusing to load {model} on", 1)
    return plan


def engine_feasibility(model: str, devices: Sequence[Mapping[str, Any]], *,
                       precision: str | None = None, reserve_gb: float = 1.5) -> dict[str, Any]:
    """Can this machine run ``model`` at all, and can it right now?

    ``fits`` uses each GPU's total memory (the machine when idle); ``fits_now``
    uses current free memory. Compute capability and required kernels come
    from the registry (``min_compute_capability``, ``requires_gpu``).
    """
    entry = TTS_ENGINES[model]
    reasons: list[str] = []
    gpus = eligible_gpus(model, devices)
    minimum = entry.get("min_compute_capability")
    if minimum is not None:
        if devices and not gpus:
            reasons.append(f"needs a GPU with compute capability {minimum} or newer")
    requires_gpu = bool(entry.get("requires_gpu"))
    if requires_gpu and not gpus:
        reasons.append("needs a CUDA GPU")
    parts = engine_parts(model, precision)
    cpu_fallback = bool(entry.get("cpu_fallback")) and not requires_gpu

    def check(field: str) -> bool:
        if requires_gpu and not gpus:
            return False
        if not gpus:
            return not requires_gpu
        rows = [{"id": row["id"], "vram_free_mb": int(row.get(field) or 0)} for row in gpus]
        plan = plan_placement(parts, None, rows, reserve_gb=reserve_gb, cpu_fallback=cpu_fallback)
        return plan["status"] == "ready"

    fits = not reasons and check("vram_total_mb")
    if not reasons and not fits:
        reasons.append("needs more GPU memory than this machine has, even when idle")
    return {
        "model": model,
        "fits": fits,
        "fits_now": fits and check("vram_free_mb"),
        "estimate_gb": round(sum(part["vram_gb"] for part in parts.values()), 2),
        "reasons": reasons,
    }


def worker_cpu_millicores(placement: Mapping[str, str], *, cpu_count: int | None,
                         model: str | None = None) -> int:
    """CPU claim for a speech worker: one CPU for GPU work, more for CPU parts.

    CPU-resident parts get up to a quarter of the host's logical CPUs (at most
    eight); the launcher's affinity fence still keeps a host reserve free.
    """
    offload = TTS_ENGINES.get(model, {}).get('cpu_offload', False)
    if not offload and not any(device == "cpu" for device in placement.values()):
        return 1000
    cpus = max(1, int(cpu_count or 1))
    return max(1000, min(8000, (cpus // 4) * 1000))


__all__ = [
    "SECONDARY_DEVICE_CONTEXT_GB",
    "engine_feasibility",
    "eligible_gpus",
    "engine_parts",
    "plan_placement",
    "normalize_part_placement",
    "plan_speech_load",
    "worker_cpu_millicores",
]
