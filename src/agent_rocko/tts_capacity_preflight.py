"""Read-only speech placement review, using the same planner as worker admission."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from typing import Any

from .gpu_inventory import observe_nvidia_devices
from .tts_precision import normalize_precision
from .tts_engine_registry import engine_table
from .tts_placement import normalize_part_placement, plan_speech_load


# Retained engine estimates remain registry-owned. The generic Whisper worker
# starts with the Base estimate; individual ASR sizes are admitted separately.
TTS_MODEL_VRAM_ESTIMATE_GB = engine_table("vram_gb")


def review_tts_capacity(
    model: str,
    requested_device: str | None,
    *,
    precision: str | None = None,
    placement: dict[str, str] | None = None,
    observe_devices: Callable[[], list[dict[str, Any]]] = observe_nvidia_devices,
) -> dict[str, Any]:
    """Review a load without starting a gateway, worker, or CUDA context."""
    if model not in TTS_MODEL_VRAM_ESTIMATE_GB:
        raise ValueError("Unknown speech model")
    if isinstance(requested_device, str):
        normalized_device = requested_device.strip().lower()
        if normalized_device in ("", "auto"):
            requested_device = None
        elif normalized_device == "cuda":
            requested_device = "cuda:0"
        else:
            requested_device = normalized_device
    precision = normalize_precision(model, precision)
    placement = normalize_part_placement(model, placement, requested_device=requested_device)

    def result(status, device, reason, *, free_mb=None, required_mb=None, estimate_mb=None):
        return {"status": status, "device": device, "free_mb": free_mb,
                "required_mb": required_mb, "estimate_mb": estimate_mb, "reason": reason}

    try:
        reserve = float(os.environ.get("TTS_SERVER_GPU_RESERVE_GB", "1.5"))
        cpu_only = ((requested_device == "cpu" and placement is None)
                    or (placement is not None and set(placement.values()) == {"cpu"}))
        devices = [] if cpu_only else observe_devices()
        plan = plan_speech_load(model, requested_device, devices, precision=precision,
                                placement=placement, reserve_gb=reserve)
    except (OSError, RuntimeError, ValueError, OverflowError, subprocess.TimeoutExpired):
        return result("unknown", requested_device,
            "GPU headroom or the safety reserve could not be read. Load will check capacity again.")
    reason = plan["reason"] + " Capacity is checked again at load."
    if model == "whisper":
        reason += " Each transcription model is checked separately when loaded."
    response = result(plan["status"], plan["primary"], reason,
        free_mb=plan.get("free_mb"), required_mb=plan.get("required_mb"),
        estimate_mb=plan["estimate_mb"])
    if placement is not None or plan["status"] == "ready" and len(set(plan["placement"].values())) > 1:
        response["placement"] = plan["placement"]
    return response


__all__ = ["TTS_MODEL_VRAM_ESTIMATE_GB", "review_tts_capacity"]
