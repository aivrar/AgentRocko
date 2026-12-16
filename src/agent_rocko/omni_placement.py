"""No-weight placement planning transferred from Omni into AR authority."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


PLACEMENT_FAMILIES = {
    "dedicated_single_device",
    "standalone_sharding",
    "component_split",
}
PLACEMENT_MODES = {"single", "auto", "manual"}
MAX_PLACEMENT_DEVICES = 16


def component_placement_blocker(plan: Mapping[str, Any]) -> str | None:
    """Refuse mappings the shipped ACE loader cannot execute, before effects."""
    if plan.get("model") == "ace_step" and (
        len(plan.get("gpu_pool") or ()) > 1 or plan.get("component_device_map")
    ):
        return (
            "ACE-Step currently executes its audio pipeline on a single GPU; "
            "component maps and multi-GPU audio placement are not implemented. "
            "Select Single, or Auto with one eligible GPU. Bounded CPU offload "
            "remains available."
        )
    return None


def _record_aliases(record: Mapping[str, Any]) -> set[str]:
    return {
        str(record.get(name) or "")
        for name in ("id", "uuid", "stable_id")
        if record.get(name)
    }


def _cuda_records(devices: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if len(devices) > MAX_PLACEMENT_DEVICES:
        raise ValueError("device snapshot exceeds placement limit")
    records: list[dict[str, Any]] = []
    identities: set[str] = set()
    for item in devices:
        if not isinstance(item, Mapping):
            raise ValueError("each device record must be an object")
        device_id = item.get("id")
        if not isinstance(device_id, str) or not device_id.startswith("cuda:"):
            continue
        aliases = _record_aliases(item)
        collision = identities.intersection(aliases)
        if collision:
            raise ValueError(
                f"duplicate CUDA device identity: {sorted(collision)[0]}"
            )
        free_mb = item.get("vram_free_mb", 0)
        if isinstance(free_mb, bool) or not isinstance(free_mb, int) or free_mb < 0:
            raise ValueError(f"invalid free VRAM for {device_id}")
        record = dict(item)
        record["vram_free_mb"] = free_mb
        records.append(record)
        identities.update(aliases)
    return records


def _resolve(identifier: Any, records: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    if identifier is None:
        return None
    wanted = str(identifier)
    for record in records:
        if wanted in _record_aliases(record):
            return dict(record)
    return None


def _positive_or_zero(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return {str(key): item for key, item in value.items()}


def _identifier_list(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a list")
    return [str(item) for item in value]


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _process_ids(value: Any, name: str) -> set[int]:
    if value is None:
        return set()
    if isinstance(value, (str, bytes)) or not isinstance(value, (set, Sequence)):
        raise ValueError(f"{name} must be a list or set")
    result: set[int] = set()
    for item in value:
        if isinstance(item, bool):
            raise ValueError(f"{name} contains an invalid process identity")
        try:
            process_id = int(item)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{name} contains an invalid process identity"
            ) from exc
        if process_id <= 0:
            raise ValueError(f"{name} contains an invalid process identity")
        result.add(process_id)
    return result


def _resolve_keyed_mb(
    values: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    blockers: list[str],
    label: str,
) -> dict[str, int]:
    resolved: dict[str, int] = {}
    for key, raw in values.items():
        record = _resolve(key, records)
        if record is None:
            blockers.append(f"Unknown {label} device: {key}")
            continue
        resolved[str(record["id"])] = _positive_or_zero(raw, f"{label} budget")
    return resolved


def analyze_omni_placement(
    *,
    model: str,
    variant: str | None,
    placement_family: str,
    estimated_vram_mb: int | None,
    legacy_device: str | None,
    placement: Mapping[str, Any] | None,
    devices: Sequence[Mapping[str, Any]],
    managed_pids: set[int] | None = None,
    available_worker_memory_mb: int = 0,
) -> dict[str, Any]:
    """Plan one worker without importing a model or allocating device memory.

    The family is explicit so Comfy component placement, standalone model
    sharding, and dedicated audio workers cannot be accidentally conflated.
    """
    if not isinstance(model, str) or not model:
        raise ValueError("model must be a nonempty string")
    if placement_family not in PLACEMENT_FAMILIES:
        raise ValueError("unsupported placement_family")
    if estimated_vram_mb is not None:
        estimated_vram_mb = _positive_or_zero(
            estimated_vram_mb, "estimated_vram_mb"
        )
    available_worker_memory_mb = _positive_or_zero(
        available_worker_memory_mb, "available_worker_memory_mb"
    )
    spec = _mapping(placement, "placement")
    mode = str(spec.get("mode") or "single").lower()
    blockers: list[str] = []
    warnings: list[str] = []
    if mode not in PLACEMENT_MODES:
        blockers.append(f"Unknown placement mode: {mode}")

    records = _cuda_records(devices)
    requested = _identifier_list(
        spec.get("eligible_devices"), "eligible_devices"
    )
    primary_requested = spec.get("primary_device") or legacy_device
    reserve_mb = _positive_or_zero(spec.get("reserve_mb", 1024), "reserve_mb")
    allow_cpu = _boolean(spec.get("allow_cpu", False), "allow_cpu")
    cpu_memory_mb = _positive_or_zero(
        spec.get("cpu_memory_mb", 0) or 0, "cpu_memory_mb"
    )
    require_all = _boolean(spec.get("require_all", False), "require_all")

    if mode == "single" and str(primary_requested or "").lower() == "cpu":
        if cpu_memory_mb <= 0:
            blockers.append("CPU placement requires an explicit positive budget")
        elif estimated_vram_mb is not None and cpu_memory_mb < estimated_vram_mb:
            blockers.append(
                f"Estimated requirement is {estimated_vram_mb} MB but CPU budget is "
                f"{cpu_memory_mb} MB"
            )
        if cpu_memory_mb > available_worker_memory_mb:
            blockers.append(
                f"CPU budget {cpu_memory_mb} MB exceeds safe worker memory "
                f"{available_worker_memory_mb} MB"
            )
        warnings.append("CPU placement requires worker deletion after use")
        return {
            "valid": not blockers,
            "model": model,
            "variant": variant,
            "placement_family": placement_family,
            "mode": mode,
            "estimated_vram_mb": estimated_vram_mb,
            "primary_device": "cpu",
            "gpu_pool": [],
            "gpu_device_map": {},
            "budgets_mb": {},
            "logical_max_memory_mb": {"cpu": cpu_memory_mb},
            "hf_device_map": (
                "cpu" if placement_family == "standalone_sharding" else None
            ),
            "worker_device": (
                "cpu" if placement_family == "dedicated_single_device" else None
            ),
            "component_devices": (
                ["cpu"] if placement_family == "component_split" else []
            ),
            "component_device_map": {},
            "allow_cpu": True,
            "cpu_memory_mb": cpu_memory_mb,
            "external_compute_pids": {},
            "blockers": blockers,
            "warnings": warnings,
        }

    eligible: list[dict[str, Any]] = []
    if requested:
        for identifier in requested:
            record = _resolve(identifier, records)
            if record is None:
                blockers.append(f"Unknown eligible GPU: {identifier}")
            elif record["id"] not in {item["id"] for item in eligible}:
                eligible.append(record)
    else:
        eligible = list(records)
    primary = _resolve(primary_requested, records)
    if primary_requested and primary is None:
        blockers.append(f"Unknown primary GPU: {primary_requested}")
    if primary and primary["id"] not in {item["id"] for item in eligible}:
        blockers.append("primary_device must be included in eligible_devices")
        primary = None
    if not eligible:
        blockers.append("No eligible CUDA GPUs are currently detected")

    device_reserve = _resolve_keyed_mb(
        _mapping(spec.get("device_reserve_mb"), "device_reserve_mb"),
        records,
        blockers,
        "reserve",
    )
    memory_caps = _resolve_keyed_mb(
        _mapping(spec.get("max_memory_mb"), "max_memory_mb"),
        records,
        blockers,
        "max-memory",
    )
    budgets: dict[str, int] = {}
    for record in eligible:
        device_id = str(record["id"])
        budget = max(
            0,
            int(record["vram_free_mb"])
            - device_reserve.get(device_id, reserve_mb),
        )
        if device_id in memory_caps:
            budget = min(budget, memory_caps[device_id])
        budgets[device_id] = budget
    if primary is None and eligible:
        primary = max(eligible, key=lambda item: budgets[str(item["id"])])

    selected: list[dict[str, Any]] = []
    if mode == "single" and primary:
        selected = [primary]
    elif mode == "manual":
        selected = list(eligible)
        if (
            placement_family == "standalone_sharding"
            and not spec.get("device_map")
        ):
            blockers.append("manual placement requires a non-empty device_map")
        if placement_family == "component_split" and not spec.get("component_map"):
            blockers.append("manual component placement requires a component_map")
    elif mode == "auto" and eligible:
        if primary:
            selected.append(primary)
        remaining = sorted(
            (item for item in eligible if primary is None or item["id"] != primary["id"]),
            key=lambda item: budgets[str(item["id"])],
            reverse=True,
        )
        if require_all or estimated_vram_mb is None:
            selected.extend(remaining)
        else:
            for item in remaining:
                if sum(budgets[str(chosen["id"])] for chosen in selected) >= estimated_vram_mb:
                    break
                if budgets[str(item["id"])] > 0:
                    selected.append(item)

    if placement_family == "dedicated_single_device" and mode != "single":
        blockers.append("dedicated audio workers require single placement mode")
    if len(selected) > 1 and placement_family == "component_split":
        warnings.append(
            "components are placed independently; this is not layer sharding"
        )
    if mode != "single" and len(selected) > 1 and placement_family not in {
        "standalone_sharding",
        "component_split",
    }:
        blockers.append("the selected placement family does not support multi-GPU")

    physical_ids = [str(item["id"]) for item in selected]
    gpu_budget_mb = sum(budgets[device_id] for device_id in physical_ids)
    single_gpu_map = placement_family == "standalone_sharding" and mode == "single"
    total_budget_mb = gpu_budget_mb + (cpu_memory_mb if allow_cpu and not single_gpu_map else 0)
    if single_gpu_map and allow_cpu:
        blockers.append("Single GPU maps all weights to the GPU; choose Auto or Manual for CPU offload")
    if (
        model == "qwen_omni_7b" and variant in {None, "base"}
        and 0 < gpu_budget_mb < 28_000 and allow_cpu
        and (mode == "auto" or any(str(target).lower() in {"cpu", "disk"}
                                  for target in _mapping(spec.get("device_map"), "device_map").values()))
    ):
        blockers.append("Qwen 7B automatic NF4 cannot use CPU/disk offload; choose a GPU-only map")
    if estimated_vram_mb is None:
        warnings.append("No VRAM estimate is available; capacity cannot be proven")
    elif total_budget_mb < estimated_vram_mb:
        blockers.append(
            f"Estimated requirement is {estimated_vram_mb} MB but selected budget "
            f"is {total_budget_mb} MB"
        )
    if allow_cpu and cpu_memory_mb <= 0:
        blockers.append("allow_cpu requires an explicit positive cpu_memory_mb budget")
    if allow_cpu and cpu_memory_mb > available_worker_memory_mb:
        blockers.append("CPU offload budget exceeds safe worker memory")

    physical_to_logical = {
        device_id: f"cuda:{index}" for index, device_id in enumerate(physical_ids)
    }
    logical_max_memory = {
        physical_to_logical[device_id]: budgets[device_id]
        for device_id in physical_ids
    }
    if allow_cpu and cpu_memory_mb:
        logical_max_memory["cpu"] = cpu_memory_mb

    hf_device_map: str | dict[str, str] | None = None
    if placement_family == "standalone_sharding" and mode == "single":
        hf_device_map = "cuda:0"
    elif placement_family == "standalone_sharding" and mode == "auto":
        hf_device_map = "auto"
    elif placement_family == "standalone_sharding":
        hf_device_map = {}
        for module_name, target in _mapping(
            spec.get("device_map"), "device_map"
        ).items():
            record = _resolve(target, records)
            if str(target).lower() == "cpu" and allow_cpu:
                hf_device_map[str(module_name)] = "cpu"
            elif record and str(record["id"]) in physical_to_logical:
                hf_device_map[str(module_name)] = physical_to_logical[str(record["id"])]
            else:
                blockers.append(f"Invalid manual target for module {module_name}: {target}")

    component_device_map: dict[str, str] = {}
    if placement_family == "component_split" and mode == "manual":
        for component, target in _mapping(
            spec.get("component_map"), "component_map"
        ).items():
            record = _resolve(target, records)
            if str(target).lower() == "cpu" and allow_cpu:
                component_device_map[component] = "cpu"
            elif record and str(record["id"]) in physical_to_logical:
                component_device_map[component] = str(record["id"])
            else:
                blockers.append(
                    f"Invalid manual target for component {component}: {target}"
                )

    managed = _process_ids(managed_pids, "managed_pids")
    external: dict[str, list[int]] = {}
    for item in selected:
        device_id = str(item["id"])
        pids = sorted(
            _process_ids(item.get("compute_pids"), "compute_pids") - managed
        )
        if pids:
            external[device_id] = pids
            warnings.append(f"{device_id} has non-AR compute PID(s) {pids}")

    plan = {
        "valid": not blockers,
        "model": model,
        "variant": variant,
        "placement_family": placement_family,
        "mode": mode,
        "estimated_vram_mb": estimated_vram_mb,
        "primary_device": physical_ids[0] if physical_ids else None,
        "gpu_pool": physical_ids,
        "gpu_uuids": [str(item.get("uuid") or "") for item in selected],
        "gpu_device_map": physical_to_logical,
        "budgets_mb": {device_id: budgets[device_id] for device_id in physical_ids},
        "logical_max_memory_mb": logical_max_memory,
        "hf_device_map": hf_device_map,
        "worker_device": (
            "cuda:0"
            if placement_family == "dedicated_single_device" and physical_ids
            else None
        ),
        "component_devices": physical_ids if placement_family == "component_split" else [],
        "component_device_map": component_device_map,
        "allow_cpu": allow_cpu,
        "cpu_memory_mb": cpu_memory_mb,
        "external_compute_pids": external,
        "blockers": blockers,
        "warnings": warnings,
    }

    unsupported = component_placement_blocker(plan)
    if unsupported:
        blockers.append(unsupported)
        plan["valid"] = False
    return plan


__all__ = [
    "MAX_PLACEMENT_DEVICES",
    "PLACEMENT_FAMILIES",
    "PLACEMENT_MODES",
    "analyze_omni_placement",
]
