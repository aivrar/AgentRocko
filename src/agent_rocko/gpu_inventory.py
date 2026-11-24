"""Stable CUDA inventory for AR placement and worker launch."""

from __future__ import annotations

import subprocess
from typing import Any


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


def observe_cuda_devices() -> list[dict[str, Any]]:
    """Join process-local CUDA indices to physical GPUs by stable UUID."""
    import torch

    if not torch.cuda.is_available():
        return []
    gpu_rows = _nvidia_rows("gpu=uuid,name,memory.total")
    gpu_by_uuid = {
        row[0].lower().removeprefix("gpu-"): row
        for row in gpu_rows
        if len(row) == 3
    }
    if torch.cuda.device_count() != len(gpu_by_uuid):
        raise RuntimeError("PyTorch and nvidia-smi disagree about GPU count")

    pids_by_uuid: dict[str, list[int]] = {}
    for row in _nvidia_rows("compute-apps=gpu_uuid,pid"):
        if len(row) == 2 and row[1].isdigit():
            pids_by_uuid.setdefault(row[0], []).append(int(row[1]))

    devices: list[dict[str, Any]] = []
    for index in range(torch.cuda.device_count()):
        free_bytes, total_bytes = torch.cuda.mem_get_info(index)
        properties = torch.cuda.get_device_properties(index)
        stable_uuid = str(properties.uuid).lower().removeprefix("gpu-")
        row = gpu_by_uuid.get(stable_uuid)
        if row is None or properties.name != row[1]:
            raise RuntimeError(f"stable GPU identity mismatch at CUDA index {index}")
        devices.append(
            {
                "id": f"cuda:{index}",
                "uuid": row[0],
                "stable_id": row[0],
                "name": row[1],
                "vram_total_mb": total_bytes // (1024 * 1024),
                "vram_free_mb": free_bytes // (1024 * 1024),
                "compute_pids": sorted(set(pids_by_uuid.get(row[0], []))),
            }
        )
    return devices


def observe_nvidia_devices() -> list[dict[str, Any]]:
    """Observe physical NVIDIA GPUs without creating a CUDA context."""
    pids_by_uuid: dict[str, list[int]] = {}
    for row in _nvidia_rows("compute-apps=gpu_uuid,pid"):
        if len(row) == 2 and row[1].isdigit():
            pids_by_uuid.setdefault(row[0], []).append(int(row[1]))
    devices: list[dict[str, Any]] = []
    try:
        rows = _nvidia_rows("gpu=index,uuid,name,memory.total,memory.free,compute_cap")
    except RuntimeError:
        # Drivers older than R510 do not report compute capability.
        rows = [row + [""] for row in _nvidia_rows("gpu=index,uuid,name,memory.total,memory.free")]
    for row in rows:
        if len(row) != 6 or not row[0].isdigit():
            raise RuntimeError(f"unexpected nvidia-smi GPU row: {row}")
        devices.append(
            {
                "id": f"cuda:{row[0]}",
                "uuid": row[1],
                "stable_id": row[1],
                "name": row[2],
                "vram_total_mb": int(float(row[3])),
                "vram_free_mb": int(float(row[4])),
                "compute_capability": parse_compute_capability(row[5]),
                "compute_pids": sorted(set(pids_by_uuid.get(row[1], []))),
            }
        )
    return devices


def parse_compute_capability(value: str) -> float | None:
    """``"8.6"`` -> 8.6; unknown or malformed values -> ``None``."""
    try:
        major, minor = value.strip().split(".")
        return int(major) + int(minor) / 10
    except (ValueError, AttributeError):
        return None


__all__ = ["observe_cuda_devices", "observe_nvidia_devices", "parse_compute_capability"]
