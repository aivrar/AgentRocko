"""Optional SeedVR2 AI video & image upscaling planner + submit guard for VME/ComfyUI.

Built against `numz/ComfyUI-SeedVR2_VideoUpscaler` (Apache-2.0):
  - `SeedVR2LoadDiTModel`
  - `SeedVR2LoadVAEModel`
  - `SeedVR2VideoUpscaler`

Designed as a clean pre-render clip step for VME (Video Maker Editor):
  VME clip CAS artifact -> ComfyUI SeedVR2 workflow -> upscaled CAS artifact -> VME ingest/swap.

Optional-only & fail-closed:
  - Never installs extensions or downloads weights automatically.
  - Enforces frame/RAM bounds so 4K float32 batches cannot OOM 64 GB host RAM.
  - Refuses direct `comfy.workflows` submit calls containing `SeedVR2*` nodes when
    the optional SeedVR2 ComfyUI extension or local weights are absent.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from .product_artifacts import ProductArtifactStore


SEEDVR2_REQUIRED_NODES = (
    "SeedVR2LoadDiTModel",
    "SeedVR2LoadVAEModel",
    "SeedVR2VideoUpscaler",
)
SEEDVR2_EXTENSION_REPO = "numz/ComfyUI-SeedVR2_VideoUpscaler"
SEEDVR2_LICENSE = "Apache-2.0"
MAX_SEEDVR2_INPUT_BYTES = 512 * 1024 * 1024
MAX_SEEDVR2_FRAMES = 300
MIN_SEEDVR2_TARGET_SHORT_EDGE = 480
MAX_SEEDVR2_TARGET_SHORT_EDGE = 4320
SEEDVR2_COLOR_CORRECTIONS = ("lab", "wavelet", "none")
_ARTIFACT_ID_RE = re.compile(r"\Asha256:[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class SeedVR2ModelPreset:
    preset_id: str
    display_name: str
    dit_filename: str
    vae_filename: str
    default_blocks_to_swap: int
    max_blocks_to_swap: int
    estimated_vram_mb: int
    notes: str


SEEDVR2_MODEL_PRESETS: Mapping[str, SeedVR2ModelPreset] = {
    "3b": SeedVR2ModelPreset(
        preset_id="3b",
        display_name="SeedVR2 3B FP8 (Balanced — RTX 3060/3090)",
        dit_filename="seedvr2_ema_3b_fp8_e4m3fn.safetensors",
        vae_filename="ema_vae_fp16.safetensors",
        default_blocks_to_swap=16,
        max_blocks_to_swap=32,
        estimated_vram_mb=9216,
        notes="Fits RTX 3060 12 GB with BlockSwap=16-24 or RTX 3090 24 GB with minimal swap.",
    ),
    "7b": SeedVR2ModelPreset(
        preset_id="7b",
        display_name="SeedVR2 7B FP8 (Max Restoration — RTX 3090)",
        dit_filename="seedvr2_ema_7b_fp8_e4m3fn.safetensors",
        vae_filename="ema_vae_fp16.safetensors",
        default_blocks_to_swap=28,
        max_blocks_to_swap=36,
        estimated_vram_mb=18432,
        notes="Highest restoration quality for 1080p/4K VME clips on RTX 3090 24 GB.",
    ),
}


def seedvr2_workflow_nodes(workflow: Mapping[str, Any]) -> tuple[str, ...]:
    """Return sorted SeedVR2 class_types referenced in a ComfyUI workflow graph."""
    found: set[str] = set()
    if not isinstance(workflow, Mapping):
        return ()
    for node in workflow.values():
        if isinstance(node, Mapping):
            class_type = node.get("class_type")
            if isinstance(class_type, str) and class_type.startswith("SeedVR2"):
                found.add(class_type)
    return tuple(sorted(found))


def _estimate_output_ram_mb(target_short_edge: int, batch_size: int, media_kind: str) -> int:
    frames = 1 if media_kind == "image" else max(1, int(batch_size))
    # Approximate 16:9 float32 RGBA working tensor footprint in ComfyUI.
    long_edge = int(round(target_short_edge * (16.0 / 9.0)))
    bytes_per_frame = target_short_edge * long_edge * 4 * 4
    return max(128, int((bytes_per_frame * frames) // (1024 * 1024)))


def build_seedvr2_workflow(
    *,
    media_kind: str,
    input_filename: str,
    preset: SeedVR2ModelPreset,
    target_short_edge: int,
    batch_size: int,
    blocks_to_swap: int,
    seed: int,
    color_correction: str,
    tiled_vae: bool,
    device: str = "cuda:0",
    offload_device: str = "cpu",
) -> dict[str, Any]:
    """Construct a deterministic ComfyUI API graph for SeedVR2 video or image upscaling."""
    graph: dict[str, Any] = {
        "1": {
            "class_type": "SeedVR2LoadDiTModel",
            "inputs": {
                "model": preset.dit_filename,
                "device": device,
                "blocks_to_swap": blocks_to_swap,
                "swap_io_components": blocks_to_swap > 0,
                "offload_device": offload_device,
                "cache_model": False,
                "attention_mode": "sdpa",
            },
        },
        "2": {
            "class_type": "SeedVR2LoadVAEModel",
            "inputs": {
                "model": preset.vae_filename,
                "device": device,
                "encode_tiled": tiled_vae,
                "encode_tile_size": 1024,
                "encode_tile_overlap": 128,
                "decode_tiled": tiled_vae,
                "decode_tile_size": 1024,
                "decode_tile_overlap": 128,
                "offload_device": offload_device,
                "cache_model": False,
            },
        },
    }

    if media_kind == "video":
        graph["3"] = {
            "class_type": "LoadVideo",
            "inputs": {"file": input_filename},
        }
        graph["4"] = {
            "class_type": "GetVideoComponents",
            "inputs": {"video": ["3", 0]},
        }
        graph["5"] = {
            "class_type": "SeedVR2VideoUpscaler",
            "inputs": {
                "image": ["4", 0],
                "dit": ["1", 0],
                "vae": ["2", 0],
                "seed": seed,
                "resolution": target_short_edge,
                "max_resolution": target_short_edge * 2,
                "batch_size": batch_size,
                "uniform_batch_size": False,
                "color_correction": color_correction,
                "temporal_overlap": 0,
                "prepend_frames": 0,
                "input_noise_scale": 0.0,
                "latent_noise_scale": 0.0,
                "offload_device": offload_device,
                "enable_debug": False,
            },
        }
        graph["6"] = {
            "class_type": "CreateVideo",
            "inputs": {
                "images": ["5", 0],
                "fps": ["4", 2],
                "audio": ["4", 1],
            },
        }
        graph["7"] = {
            "class_type": "SaveVideo",
            "inputs": {
                "video": ["6", 0],
                "filename_prefix": "vme_seedvr2_upscaled",
                "format": "mp4",
                "codec": "h264",
            },
        }
    else:
        graph["3"] = {
            "class_type": "LoadImage",
            "inputs": {"image": input_filename},
        }
        graph["5"] = {
            "class_type": "SeedVR2VideoUpscaler",
            "inputs": {
                "image": ["3", 0],
                "dit": ["1", 0],
                "vae": ["2", 0],
                "seed": seed,
                "resolution": target_short_edge,
                "max_resolution": target_short_edge * 2,
                "batch_size": 1,
                "uniform_batch_size": False,
                "color_correction": color_correction,
                "temporal_overlap": 0,
                "prepend_frames": 0,
                "input_noise_scale": 0.0,
                "latent_noise_scale": 0.0,
                "offload_device": offload_device,
                "enable_debug": False,
            },
        }
        graph["7"] = {
            "class_type": "SaveImage",
            "inputs": {
                "images": ["5", 0],
                "filename_prefix": "vme_seedvr2_upscaled",
            },
        }
    return graph


def check_seedvr2_readiness(
    *,
    available_nodes: Sequence[str] | None,
    available_weights: Sequence[str] | None,
    preset: SeedVR2ModelPreset | None = None,
    instance_available: bool = True,
) -> list[dict[str, Any]]:
    """Return structured fail-closed blockers for optional SeedVR2 execution."""
    blockers: list[dict[str, Any]] = []
    if not instance_available:
        blockers.append(
            {
                "code": "comfy.seedvr2_instance_unavailable",
                "message": "Start a ComfyUI instance before running SeedVR2 AI upscaling.",
            }
        )
        return blockers

    node_set = set(available_nodes or ())
    missing_nodes = [n for n in SEEDVR2_REQUIRED_NODES if n not in node_set]
    if missing_nodes:
        blockers.append(
            {
                "code": "comfy.seedvr2_nodes_missing",
                "extension": SEEDVR2_EXTENSION_REPO,
                "missing_nodes": missing_nodes,
                "message": (
                    f"Optional ComfyUI SeedVR2 extension ({SEEDVR2_EXTENSION_REPO}) is not installed "
                    f"on this instance; missing nodes: {', '.join(missing_nodes)}."
                ),
            }
        )

    if preset is not None:
        weight_names = {Path(str(w)).name for w in (available_weights or ())}
        missing_weights = [
            f for f in (preset.dit_filename, preset.vae_filename) if f not in weight_names
        ]
        if missing_weights:
            blockers.append(
                {
                    "code": "comfy.seedvr2_weights_missing",
                    "model": preset.preset_id,
                    "missing_weights": missing_weights,
                    "message": (
                        f"SeedVR2 {preset.preset_id} local weights are missing ({', '.join(missing_weights)}). "
                        "Download them via Model Hub before submitting (auto-download at inference is blocked)."
                    ),
                }
            )
    return blockers


def plan_seedvr2_upscale(
    payload: Mapping[str, Any],
    *,
    artifact_store: ProductArtifactStore | None = None,
    available_nodes: Sequence[str] | None = None,
    available_weights: Sequence[str] | None = None,
    instance_id: str | None = None,
    instance_available: bool = False,
) -> dict[str, Any]:
    """Validate and build a deterministic SeedVR2 upscale plan for VME/ComfyUI."""
    source_id = str(payload.get("source_artifact_id") or "").strip()
    if not _ARTIFACT_ID_RE.fullmatch(source_id):
        raise ValueError("source_artifact_id must be a valid sha256 product artifact ID")

    media_kind = str(payload.get("media_kind") or "video").strip().lower()
    if media_kind not in {"video", "image"}:
        raise ValueError("media_kind must be 'video' or 'image'")

    source_size = None
    source_media_type = None
    if artifact_store is not None:
        manifest = artifact_store.get(source_id)
        if manifest is None:
            raise ValueError("source_artifact_id was not found in product artifact store")
        source_size = manifest.size_bytes
        source_media_type = manifest.media_type
        expected_prefix = "video/" if media_kind == "video" else "image/"
        if not str(manifest.media_type).startswith(expected_prefix):
            raise ValueError(
                f"source_artifact_id has media_type {manifest.media_type!r}, expected {expected_prefix}*"
            )
        if manifest.size_bytes > MAX_SEEDVR2_INPUT_BYTES:
            raise ValueError("source artifact exceeds the 512 MiB SeedVR2 input bound")

    model_key = str(payload.get("model") or "3b").strip().lower()
    preset = SEEDVR2_MODEL_PRESETS.get(model_key)
    if preset is None:
        raise ValueError(f"model must be one of {sorted(SEEDVR2_MODEL_PRESETS)}")

    target_short_edge = payload.get("target_short_edge", 1080)
    if isinstance(target_short_edge, bool) or not isinstance(target_short_edge, int):
        raise ValueError("target_short_edge must be an integer")
    if not MIN_SEEDVR2_TARGET_SHORT_EDGE <= target_short_edge <= MAX_SEEDVR2_TARGET_SHORT_EDGE:
        raise ValueError(
            f"target_short_edge must be between {MIN_SEEDVR2_TARGET_SHORT_EDGE} and {MAX_SEEDVR2_TARGET_SHORT_EDGE}"
        )

    batch_size = payload.get("batch_size", 5 if media_kind == "video" else 1)
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 65:
        raise ValueError("batch_size must be an integer between 1 and 65")
    if media_kind == "video" and batch_size > 1 and (batch_size - 1) % 4 != 0:
        raise ValueError("SeedVR2 video batch_size must satisfy 4n+1 (e.g. 1, 5, 9, 13, 17, 21)")

    max_frames = payload.get("max_frames", 240 if media_kind == "video" else 1)
    if isinstance(max_frames, bool) or not isinstance(max_frames, int) or not 1 <= max_frames <= MAX_SEEDVR2_FRAMES:
        raise ValueError(f"max_frames must be an integer between 1 and {MAX_SEEDVR2_FRAMES} (split longer VME clips first)")

    blocks_to_swap = payload.get("blocks_to_swap", preset.default_blocks_to_swap)
    if isinstance(blocks_to_swap, bool) or not isinstance(blocks_to_swap, int):
        raise ValueError("blocks_to_swap must be an integer")
    if not 0 <= blocks_to_swap <= preset.max_blocks_to_swap:
        raise ValueError(f"blocks_to_swap for {preset.preset_id} must be between 0 and {preset.max_blocks_to_swap}")

    seed = payload.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**31 - 1:
        raise ValueError("seed must be an integer in [0, 2147483647]")

    color_correction = str(payload.get("color_correction") or "lab").strip().lower()
    if color_correction not in SEEDVR2_COLOR_CORRECTIONS:
        raise ValueError(f"color_correction must be one of {list(SEEDVR2_COLOR_CORRECTIONS)}")

    tiled_vae = payload.get("tiled_vae", True)
    if not isinstance(tiled_vae, bool):
        raise ValueError("tiled_vae must be boolean")

    ext = "mp4" if media_kind == "video" else "png"
    input_filename = f"seedvr2_input.{ext}"
    workflow = build_seedvr2_workflow(
        media_kind=media_kind,
        input_filename=input_filename,
        preset=preset,
        target_short_edge=target_short_edge,
        batch_size=batch_size,
        blocks_to_swap=blocks_to_swap,
        seed=seed,
        color_correction=color_correction,
        tiled_vae=tiled_vae,
    )
    blockers = check_seedvr2_readiness(
        available_nodes=available_nodes,
        available_weights=available_weights,
        preset=preset,
        instance_available=instance_available,
    )
    est_ram_mb = _estimate_output_ram_mb(target_short_edge, batch_size, media_kind)

    return {
        "optional": True,
        "extension": SEEDVR2_EXTENSION_REPO,
        "license": SEEDVR2_LICENSE,
        "ready": not blockers,
        "blockers": blockers,
        "instance_id": instance_id,
        "media_kind": media_kind,
        "model": preset.preset_id,
        "display_name": preset.display_name,
        "target_short_edge": target_short_edge,
        "batch_size": batch_size,
        "max_frames": max_frames,
        "blocks_to_swap": blocks_to_swap,
        "color_correction": color_correction,
        "tiled_vae": tiled_vae,
        "seed": seed,
        "workflow": workflow,
        "input_artifacts": [
            {
                "artifact_id": source_id,
                "filename": input_filename,
                "node_id": "3",
                "input_name": "file" if media_kind == "video" else "image",
            }
        ],
        "output_estimate": {
            "estimated_vram_mb": preset.estimated_vram_mb,
            "estimated_batch_ram_mb": est_ram_mb,
            "preserves_audio": media_kind == "video",
            "preserves_fps": media_kind == "video",
            "source_size_bytes": source_size,
            "source_media_type": source_media_type,
        },
        "vme_handoff": {
            "step": "pre_render_clip_upscale",
            "next_action": "Submit this workflow via comfy.workflows submit, then pass the resulting video/image artifact_id to VME ingest_media and swap the timeline clip.",
        },
        "executes": False,
        "downloads_on_use": False,
    }
