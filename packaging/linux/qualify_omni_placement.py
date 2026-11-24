"""Qualify AR-owned Omni placement planning against the live Linux GPUs."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import psutil
import torch

from agent_rocko.omni_placement import analyze_omni_placement


def _nvidia_rows(query: str) -> list[list[str]]:
    result = subprocess.run(
        [
            "nvidia-smi",
            f"--query-{query}",
            "--format=csv,noheader,nounits",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if result.returncode != 0:
        raise RuntimeError(f"nvidia-smi query failed: {result.stderr.strip()}")
    return [
        [field.strip() for field in line.split(",")]
        for line in result.stdout.splitlines()
        if line.strip() and "," in line
    ]


def _live_devices() -> list[dict[str, Any]]:
    process_rows = _nvidia_rows("compute-apps=gpu_uuid,pid")
    pids_by_uuid: dict[str, list[int]] = {}
    for row in process_rows:
        if len(row) == 2 and row[1].isdigit():
            pids_by_uuid.setdefault(row[0], []).append(int(row[1]))

    gpu_rows = _nvidia_rows("gpu=uuid,name,memory.total")
    gpu_by_uuid = {
        row[0].lower().removeprefix("gpu-"): row
        for row in gpu_rows
        if len(row) == 3
    }
    records: list[dict[str, Any]] = []
    if torch.cuda.device_count() != len(gpu_rows):
        raise RuntimeError("PyTorch and nvidia-smi disagree about GPU count")
    for index in range(torch.cuda.device_count()):
        free_bytes, total_bytes = torch.cuda.mem_get_info(index)
        properties = torch.cuda.get_device_properties(index)
        stable_uuid = str(properties.uuid).lower().removeprefix("gpu-")
        row = gpu_by_uuid.get(stable_uuid)
        if row is None:
            raise RuntimeError(f"stable GPU UUID mismatch at CUDA index {index}")
        if properties.name != row[1]:
            raise RuntimeError(f"GPU name mismatch for UUID {row[0]}")
        records.append(
            {
                "id": f"cuda:{index}",
                "uuid": row[0],
                "name": row[1],
                "vram_total_mb": total_bytes // (1024 * 1024),
                "vram_free_mb": free_bytes // (1024 * 1024),
                "compute_pids": pids_by_uuid.get(row[0], []),
            }
        )
    return records


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    if sys.prefix != sys.base_prefix:
        raise RuntimeError("Omni placement qualification refuses a venv")
    if not torch.cuda.is_available():
        raise RuntimeError("Omni placement qualification requires live CUDA")

    devices = _live_devices()
    if not devices:
        raise RuntimeError("no CUDA devices were detected")
    reserve_mb = 1_024
    usable = sorted(
        (max(0, int(item["vram_free_mb"]) - reserve_mb) for item in devices),
        reverse=True,
    )
    if len(usable) > 1 and usable[1] > 0:
        sharding_estimate = usable[0] + 1
    else:
        sharding_estimate = usable[0]
    available_memory_mb = psutil.virtual_memory().available // (1024 * 1024)
    common = {
        "model": "ar-omni-placement-qualification",
        "variant": "live-no-weight",
        "legacy_device": None,
        "devices": devices,
        "managed_pids": {os.getpid()},
        "available_worker_memory_mb": available_memory_mb,
    }
    dedicated = analyze_omni_placement(
        **common,
        placement_family="dedicated_single_device",
        estimated_vram_mb=min(usable[0], 2_048),
        placement={"mode": "single", "reserve_mb": reserve_mb},
    )
    standalone = analyze_omni_placement(
        **common,
        placement_family="standalone_sharding",
        estimated_vram_mb=sharding_estimate,
        placement={"mode": "auto", "reserve_mb": reserve_mb},
    )
    component = analyze_omni_placement(
        **common,
        placement_family="component_split",
        estimated_vram_mb=min(sum(usable), 2_048),
        placement={
            "mode": "auto",
            "reserve_mb": reserve_mb,
            "require_all": True,
        },
    )
    plans = {
        "dedicated_single_device": dedicated,
        "standalone_sharding": standalone,
        "component_split": component,
    }
    if not all(plan["valid"] for plan in plans.values()):
        raise RuntimeError(f"live placement plan was rejected: {plans}")
    if len(dedicated["gpu_pool"]) != 1 or dedicated["hf_device_map"] is not None:
        raise RuntimeError("dedicated placement crossed the sharding boundary")
    if standalone["hf_device_map"] != "auto":
        raise RuntimeError("standalone sharding did not emit its HF strategy")
    if len(devices) > 1 and len(standalone["gpu_pool"]) <= 1:
        raise RuntimeError("standalone capacity plan did not select multiple GPUs")
    if component["hf_device_map"] is not None:
        raise RuntimeError("component placement emitted an HF layer map")
    if component["component_devices"] != [item["id"] for item in devices]:
        raise RuntimeError("component placement did not retain its physical GPU pool")

    evidence = {
        "schema_version": "1.0.0",
        "qualification": "omni-no-weight-placement-transferred-to-agent-rocko",
        "status": "passed",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "venv": False,
        "torch": torch.__version__,
        "torch_cuda_build": torch.version.cuda,
        "available_worker_memory_mb": available_memory_mb,
        "devices": devices,
        "plans": plans,
        "invariants": {
            "dedicated_worker_is_single_device": True,
            "standalone_model_may_use_hf_sharding": True,
            "component_split_is_not_hf_layer_sharding": True,
            "no_model_weights_loaded": True,
        },
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
