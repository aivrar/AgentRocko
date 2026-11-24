"""Project JSON normalization and async render jobs for Video Maker Editor."""
from __future__ import annotations

import concurrent.futures
import copy
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import bridge_anim
import bridge_llm_settings
import bridge_models
import bridge_render_contract
import bridge_storage
import bridge_tools
import bridge_tts_settings
from bridge_core import (
    CACHE_DIR, EXPORTS_DIR, PROJECTS_DIR, detect_caps, log,
    env_int, resolve_ref, to_wsl_path, translate_legacy_data_path,
)
from bridge_reliability import (
    BoundedExecutor,
    atomic_write_json,
    bounded_payload,
    cleanup_atomic_temps,
    env_float,
    read_json_recover,
    project_complexity_limits,
    standardize_job_snapshot,
    validate_project_complexity,
)


CURRENT_PROJECT_PATH = PROJECTS_DIR / "current_project.json"
PROJECT_DRAFTS_DIR = PROJECTS_DIR / ".drafts"
RENDER_JOBS_PATH = CACHE_DIR / "render_jobs.json"
RENDER_RETRY_DIR = CACHE_DIR / "render_retry"
PROJECT_SCHEMA = "vme.project"
PROJECT_VERSION = 1


PROJECT_IMPORT_MAX_BYTES = env_int("VME_PROJECT_IMPORT_MAX_MB", 50, 1, 1024) * 1024 * 1024
PROJECT_BACKUP_COUNT = env_int("VME_PROJECT_BACKUP_COUNT", 3, 1, 10)
PROJECT_LOCK_MAX_ENTRIES = env_int("VME_PROJECT_LOCK_MAX_ENTRIES", 256, 16, 4096)
PROJECT_LOCK_IDLE_SECONDS = env_int("VME_PROJECT_LOCK_IDLE_SECONDS", 300, 10, 86400)
PROJECT_ATOMIC_TEMP_MAX_AGE_SECONDS = env_int(
    "VME_PROJECT_ATOMIC_TEMP_MAX_AGE_SECONDS", 24 * 3600, 60, 30 * 24 * 3600)
PROJECT_DRAFT_MAX_BYTES = env_int("VME_PROJECT_DRAFT_MAX_MB", 8, 1, 64) * 1024 * 1024
PROJECT_DRAFT_MAX_FILES = env_int("VME_PROJECT_DRAFT_MAX_FILES", 32, 4, 256)
PROJECT_DRAFT_MAX_AGE_SECONDS = env_int(
    "VME_PROJECT_DRAFT_MAX_AGE_DAYS", 30, 1, 365) * 24 * 3600
PROJECT_DIRECTORY_SCAN_MAX_ENTRIES = env_int(
    "VME_PROJECT_DIRECTORY_SCAN_MAX_ENTRIES", 10_000, 256, 250_000
)

PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

_SAFE_PROJECT_NAME = re.compile(r"^[A-Za-z0-9._ -]+$")
_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
_EFFECT_TYPES = {
    "none", "strobe", "chromatic_aberration", "key_color", "vignette",
    "sharpen", "blur", "grayscale", "sepia", "invert", "saturate",
    "brightness_contrast", "exposure", "gamma", "hue_shift", "temperature",
    "grain", "scanlines", "edge_detect", "emboss", "film_warm",
    "film_cool", "cinematic", "matte", "camera_push_in", "camera_push_out",
    "camera_pan_left", "camera_pan_right", "camera_pan_up", "camera_pan_down",
    "camera_shake", "glitch", "vhs_damage", "rgb_jitter", "zoom_blur",
    "pixelate", "posterize", "echo_trails", "light_flash", "glow", "mirror",
    "lens_distortion",
}
_EFFECT_PARAM_SPECS = {
    "strobe": {
        "duty": (0.02, 0.80, 0.18),
        "phase": (0.0, 1.0, 0.0),
        "low_brightness": (-0.95, 0.95, 0.0),
        "high_brightness": (-0.95, 0.95, 0.65),
        "flicker": (0.0, 1.0, 0.0),
    },
    "chromatic_aberration": {
        "offset": (0.0, 48.0, 8.0),
        "angle": (-180.0, 180.0, 0.0),
        "red_scale": (0.0, 2.0, 1.0),
        "blue_scale": (0.0, 2.0, 1.0),
        "edge_wrap": (0.0, 1.0, 0.0),
        "jitter": (0.0, 1.0, 0.0),
        "jitter_rate": (1.0, 30.0, 12.0),
    },
    "blur": {
        "radius": (0.0, 32.0, 5.0),
        "passes": (1.0, 3.0, 1.0),
        "angle": (0.0, 360.0, 45.0),
        "center_x": (0.0, 1.0, 0.5),
        "center_y": (0.0, 1.0, 0.5),
    },
    "vignette": {
        "angle": (0.35, 1.25, 0.8),
        "center_x": (0.0, 1.0, 0.5),
        "center_y": (0.0, 1.0, 0.5),
        "intensity": (0.0, 2.0, 1.0),
        "color_mix": (0.0, 1.0, 0.0),
    },
    "brightness_contrast": {
        "brightness": (-0.6, 0.6, 0.0),
        "contrast": (0.1, 3.0, 1.0),
    },
    "exposure": {
        "brightness": (-0.8, 0.8, 0.0),
    },
    "gamma": {
        "gamma": (0.1, 3.0, 1.0),
    },
    "hue_shift": {
        "degrees": (-360.0, 360.0, 0.0),
    },
    "saturate": {
        "saturation": (0.0, 4.0, 2.0),
    },
    "sharpen": {
        "sharpness": (0.1, 3.0, 1.0),
        "kernel": (3.0, 11.0, 5.0),
        "chroma": (0.0, 3.0, 0.0),
        "threshold": (0.0, 1.0, 0.0),
    },
    "grain": {
        "noise": (0.0, 30.0, 10.0),
        "temporal": (0.0, 1.0, 1.0),
        "uniform": (0.0, 1.0, 1.0),
        "seed": (0.0, 999999.0, 0.0),
        "blend_opacity": (0.0, 1.0, 1.0),
    },
    "scanlines": {
        "spacing": (2.0, 24.0, 4.0),
        "line_opacity": (0.0, 0.8, 0.16),
        "thickness": (1.0, 6.0, 1.0),
        "scroll_speed": (-60.0, 60.0, 0.0),
        "flicker": (0.0, 1.0, 0.0),
        "rgb_split": (0.0, 16.0, 0.0),
    },
    "edge_detect": {
        "low_threshold": (0.01, 0.5, 0.08),
        "high_threshold": (0.05, 1.0, 0.42),
        "mix": (0.0, 1.0, 1.0),
    },
    "emboss": {
        "low_threshold": (0.01, 0.5, 0.08),
        "high_threshold": (0.05, 1.0, 0.36),
        "contrast": (0.1, 3.0, 1.12),
        "mix": (0.0, 1.0, 1.0),
    },
    "key_color": {
        "spill_suppression": (0.0, 1.0, 0.0),
    },
    "temperature": {
        "temperature_shift": (-1.0, 1.0, 0.0),
        "tint": (-1.0, 1.0, 0.0),
    },
    "film_warm": {
        "contrast": (0.1, 3.0, 1.08),
        "saturation": (0.0, 4.0, 0.96),
        "temperature_shift": (-1.0, 1.0, 0.6),
    },
    "film_cool": {
        "contrast": (0.1, 3.0, 1.08),
        "saturation": (0.0, 4.0, 0.95),
        "temperature_shift": (-1.0, 1.0, -0.6),
    },
    "cinematic": {
        "contrast": (0.1, 3.0, 1.16),
        "saturation": (0.0, 4.0, 0.86),
        "brightness": (-0.3, 0.3, -0.025),
    },
    "matte": {
        "contrast": (0.1, 3.0, 0.9),
        "saturation": (0.0, 4.0, 0.92),
        "brightness": (-0.3, 0.3, 0.04),
    },
    "camera_push_in": {
        "zoom": (0.0, 0.5, 0.14),
        "center_x": (0.0, 1.0, 0.5),
        "center_y": (0.0, 1.0, 0.5),
        "smear": (0.0, 1.0, 0.0),
    },
    "camera_push_out": {
        "zoom": (0.0, 0.5, 0.14),
        "center_x": (0.0, 1.0, 0.5),
        "center_y": (0.0, 1.0, 0.5),
        "smear": (0.0, 1.0, 0.0),
    },
    "camera_pan_left": {
        "zoom": (0.0, 0.5, 0.14),
        "smear": (0.0, 1.0, 0.0),
    },
    "camera_pan_right": {
        "zoom": (0.0, 0.5, 0.14),
        "smear": (0.0, 1.0, 0.0),
    },
    "camera_pan_up": {
        "zoom": (0.0, 0.5, 0.14),
        "smear": (0.0, 1.0, 0.0),
    },
    "camera_pan_down": {
        "zoom": (0.0, 0.5, 0.14),
        "smear": (0.0, 1.0, 0.0),
    },
    "camera_shake": {
        "amplitude": (0.0, 32.0, 8.0),
        "smear": (0.0, 1.0, 0.0),
    },
    "glitch": {
        "block_shift": (0.0, 64.0, 18.0),
        "line_tears": (0.0, 1.0, 0.45),
        "dropout": (0.0, 1.0, 0.25),
        "chroma_shift": (0.0, 64.0, 12.0),
        "seed": (0.0, 999999.0, 0.0),
    },
    "vhs_damage": {
        "tape_wobble": (0.0, 1.0, 0.35),
        "noise": (0.0, 30.0, 12.0),
        "line_opacity": (0.0, 0.8, 0.18),
        "roll_speed": (-60.0, 60.0, 12.0),
        "chroma_smear": (0.0, 64.0, 10.0),
        "tracking_bars": (0.0, 1.0, 0.25),
    },
    "rgb_jitter": {
        "split_amount": (0.0, 48.0, 12.0),
        "jitter_rate": (1.0, 30.0, 12.0),
        "burst_width": (0.02, 1.0, 0.35),
        "edge_wrap": (0.0, 1.0, 0.0),
    },
    "zoom_blur": {
        "zoom": (0.0, 0.5, 0.14),
        "radius": (0.0, 32.0, 8.0),
        "center_x": (0.0, 1.0, 0.5),
        "center_y": (0.0, 1.0, 0.5),
        "pulse": (0.0, 1.0, 0.0),
        "pulse_rate": (0.5, 30.0, 4.0),
    },
    "pixelate": {
        "pixel_size": (1.0, 128.0, 16.0),
        "mix": (0.0, 1.0, 1.0),
    },
    "posterize": {
        "levels": (2.0, 256.0, 32.0),
        "steps": (1.0, 8.0, 2.0),
        "mix": (0.0, 1.0, 1.0),
        "seed": (0.0, 999999.0, 0.0),
    },
    "echo_trails": {
        "frames": (2.0, 12.0, 5.0),
        "decay": (0.0, 1.0, 0.65),
        "mix": (0.0, 1.0, 0.75),
    },
    "light_flash": {
        "brightness": (-0.8, 0.8, 0.45),
        "color_mix": (0.0, 1.0, 0.35),
        "duty": (0.02, 0.80, 0.18),
        "phase": (0.0, 1.0, 0.0),
        "decay": (0.0, 1.0, 0.4),
    },
    "glow": {
        "glow_radius": (0.0, 32.0, 10.0),
        "glow_intensity": (0.0, 2.0, 0.65),
        "color_mix": (0.0, 1.0, 0.0),
    },
    "mirror": {
        "split_center": (0.0, 1.0, 0.5),
    },
    "lens_distortion": {
        "distortion": (0.0, 1.0, 0.25),
        "edge_stretch": (-1.0, 1.0, 0.0),
        "center_x": (0.0, 1.0, 0.5),
        "center_y": (0.0, 1.0, 0.5),
    },
}
_EFFECT_SELECT_PARAM_SPECS = {
    "strobe": {
        "flash_mode": ({"white", "black", "color", "invert"}, "white"),
    },
    "blur": {
        "blur_mode": ({"box", "gaussian", "directional", "zoom", "radial"}, "box"),
    },
    "vignette": {
        "vignette_mode": ({"dark", "spotlight", "light"}, "dark"),
    },
    "edge_detect": {
        "edge_mode": ({"wires", "color", "canny"}, "wires"),
    },
    "emboss": {
        "edge_mode": ({"wires", "color", "canny"}, "color"),
    },
    "key_color": {
        "key_mode": ({"transparent", "invert", "matte", "inverse_matte"}, "transparent"),
    },
    "camera_push_in": {
        "easing": ({"linear", "ease_in", "ease_out", "ease_in_out"}, "linear"),
    },
    "camera_push_out": {
        "easing": ({"linear", "ease_in", "ease_out", "ease_in_out"}, "linear"),
    },
    "camera_pan_left": {
        "easing": ({"linear", "ease_in", "ease_out", "ease_in_out"}, "linear"),
    },
    "camera_pan_right": {
        "easing": ({"linear", "ease_in", "ease_out", "ease_in_out"}, "linear"),
    },
    "camera_pan_up": {
        "easing": ({"linear", "ease_in", "ease_out", "ease_in_out"}, "linear"),
    },
    "camera_pan_down": {
        "easing": ({"linear", "ease_in", "ease_out", "ease_in_out"}, "linear"),
    },
    "pixelate": {
        "pixel_mode": ({"avg", "min", "max"}, "avg"),
    },
    "posterize": {
        "posterize_mode": ({"color", "luma"}, "color"),
    },
    "echo_trails": {
        "trail_mode": ({"mix", "ghost", "darken"}, "mix"),
    },
    "light_flash": {
        "flash_mode": ({"white", "black", "color", "invert"}, "white"),
    },
    "mirror": {
        "mirror_mode": ({"horizontal", "vertical", "quadrant"}, "horizontal"),
    },
    "lens_distortion": {
        "lens_mode": ({"barrel", "pincushion"}, "barrel"),
    },
}
_EFFECT_COLOR_PARAM_SPECS = {
    "strobe": {
        "flash_color": "#ffffff",
    },
    "vignette": {
        "vignette_color": "#000000",
    },
    "light_flash": {
        "flash_color": "#ffffff",
    },
    "glow": {
        "glow_color": "#ffffff",
    },
}
_BACKGROUND_PATTERNS = {"none", "grid", "diagonal", "dots", "checker", "scanlines"}
_BACKGROUND_ANIMATIONS = {"none", "slow_drift", "horizontal_scroll", "vertical_scroll", "pulse", "shimmer"}
_BEAT_SOURCE_MODES = {"manual_bpm", "audio_clip", "audio_track", "generated", "mix"}
_BEAT_ALGORITHMS = {"manual_grid_v1", "onset_energy_v1"}
_BEAT_FREQUENCY_FOCUS = {"full", "low", "mid", "high"}
_BEAT_SCOPES = {"project", "track", "clip", "background"}
_BEAT_MIX_MODES = {"stack", "override_track"}
_BEAT_FILTERS = {"all", "strong", "downbeat", "bar"}
_BEAT_DIVISIONS = {"beat", "half", "two_beats", "bar"}
_BEAT_TARGET_MIX_MODES = {"override", "add", "multiply"}
_MAX_BEAT_TARGETS = 64
_BEAT_TARGET_PROPERTIES = set(bridge_anim.BEAT_TARGET_PROPERTIES)

EFFECT_PRESETS = [
    {
        "id": "strobe.club_white",
        "type": "strobe",
        "label": "Club white hits",
        "effect": {
            "type": "strobe", "strength": 1.25, "rate": 8, "duty": 0.14,
            "high_brightness": 0.72, "low_brightness": -0.18,
        },
    },
    {
        "id": "strobe.color_pulse",
        "type": "strobe",
        "label": "Color pulse",
        "effect": {
            "type": "strobe", "strength": 1.1, "rate": 5,
            "flash_mode": "color", "flash_color": "#57c5ff", "duty": 0.22,
        },
    },
    {
        "id": "chromatic_aberration.music_split",
        "type": "chromatic_aberration",
        "label": "Music RGB split",
        "effect": {
            "type": "chromatic_aberration", "strength": 1.2, "offset": 14,
            "angle": 0, "red_scale": 1.04, "blue_scale": 0.96,
            "jitter": 0.22, "jitter_rate": 12,
        },
    },
    {
        "id": "chromatic_aberration.edge_prism",
        "type": "chromatic_aberration",
        "label": "Edge prism",
        "effect": {
            "type": "chromatic_aberration", "strength": 0.85, "offset": 9,
            "angle": 35, "red_scale": 1.08, "blue_scale": 1.02,
            "edge_wrap": 1,
        },
    },
    {
        "id": "vignette.cinematic_focus",
        "type": "vignette",
        "label": "Cinematic focus",
        "effect": {
            "type": "vignette", "strength": 0.9, "vignette_mode": "dark",
            "angle": 0.72, "intensity": 1.12, "color_mix": 0.08,
        },
    },
    {
        "id": "grain.film_texture",
        "type": "grain",
        "label": "Film texture",
        "effect": {
            "type": "grain", "strength": 0.8, "noise": 12,
            "temporal": 1, "uniform": 1, "blend_opacity": 0.72,
        },
    },
    {
        "id": "scanlines.crt",
        "type": "scanlines",
        "label": "CRT scanlines",
        "effect": {
            "type": "scanlines", "strength": 0.85, "spacing": 4,
            "line_opacity": 0.18, "thickness": 1, "flicker": 0.12,
            "rgb_split": 2,
        },
    },
    {
        "id": "cinematic.music_video",
        "type": "cinematic",
        "label": "Music video grade",
        "effect": {
            "type": "cinematic", "strength": 0.95, "contrast": 1.22,
            "saturation": 0.92, "brightness": -0.03,
        },
    },
    {
        "id": "matte.soft_print",
        "type": "matte",
        "label": "Soft print",
        "effect": {
            "type": "matte", "strength": 0.9, "contrast": 0.86,
            "saturation": 0.88, "brightness": 0.05,
        },
    },
    {
        "id": "camera_shake.bass_hit",
        "type": "camera_shake",
        "label": "Bass hit shake",
        "effect": {
            "type": "camera_shake", "strength": 1.25, "rate": 10,
            "amplitude": 13, "smear": 0.18,
        },
    },
    {
        "id": "camera_push_in.dramatic",
        "type": "camera_push_in",
        "label": "Dramatic push",
        "effect": {
            "type": "camera_push_in", "strength": 1, "zoom": 0.18,
            "easing": "ease_out", "smear": 0.12,
        },
    },
    {
        "id": "glitch.datamosh_burst",
        "type": "glitch",
        "label": "Datamosh burst",
        "effect": {
            "type": "glitch", "strength": 1.05, "block_shift": 24,
            "line_tears": 0.55, "dropout": 0.25, "chroma_shift": 18,
        },
    },
    {
        "id": "glitch.light_static",
        "type": "glitch",
        "label": "Light static",
        "effect": {
            "type": "glitch", "strength": 0.65, "block_shift": 10,
            "line_tears": 0.25, "dropout": 0.16, "chroma_shift": 8,
        },
    },
    {
        "id": "vhs_damage.tape_worn",
        "type": "vhs_damage",
        "label": "Worn tape",
        "effect": {
            "type": "vhs_damage", "strength": 0.95, "tape_wobble": 0.42,
            "noise": 14, "line_opacity": 0.2, "roll_speed": 10,
            "chroma_smear": 12, "tracking_bars": 0.3,
        },
    },
    {
        "id": "rgb_jitter.beat_split",
        "type": "rgb_jitter",
        "label": "Beat RGB split",
        "effect": {
            "type": "rgb_jitter", "strength": 1.15, "split_amount": 16,
            "jitter_rate": 12, "burst_width": 0.26, "edge_wrap": 1,
        },
    },
    {
        "id": "zoom_blur.impact",
        "type": "zoom_blur",
        "label": "Impact zoom blur",
        "effect": {
            "type": "zoom_blur", "strength": 1.1, "zoom": 0.16,
            "radius": 12, "pulse": 0.35, "pulse_rate": 4,
        },
    },
    {
        "id": "pixelate.digital_punch",
        "type": "pixelate",
        "label": "Digital punch",
        "effect": {
            "type": "pixelate", "strength": 0.95, "pixel_size": 18,
            "mix": 0.8, "pixel_mode": "avg",
        },
    },
    {
        "id": "posterize.neon_steps",
        "type": "posterize",
        "label": "Neon steps",
        "effect": {
            "type": "posterize", "strength": 0.85, "levels": 18,
            "steps": 3, "mix": 0.7,
        },
    },
    {
        "id": "echo_trails.ghost",
        "type": "echo_trails",
        "label": "Ghost trails",
        "effect": {
            "type": "echo_trails", "strength": 0.95, "trail_mode": "ghost",
            "frames": 6, "decay": 0.66, "mix": 0.72,
        },
    },
    {
        "id": "light_flash.bass_white",
        "type": "light_flash",
        "label": "Bass white flash",
        "effect": {
            "type": "light_flash", "strength": 1.15, "brightness": 0.55,
            "duty": 0.13, "decay": 0.32, "flash_mode": "white",
        },
    },
    {
        "id": "light_flash.color_hit",
        "type": "light_flash",
        "label": "Color hit",
        "effect": {
            "type": "light_flash", "strength": 1, "flash_mode": "color",
            "flash_color": "#ff4fd8", "brightness": 0.42,
            "color_mix": 0.45, "duty": 0.18,
        },
    },
    {
        "id": "glow.neon_bloom",
        "type": "glow",
        "label": "Neon bloom",
        "effect": {
            "type": "glow", "strength": 0.95, "glow_radius": 14,
            "glow_intensity": 0.82, "color_mix": 0.18,
            "glow_color": "#57c5ff",
        },
    },
    {
        "id": "mirror.kaleido",
        "type": "mirror",
        "label": "Kaleido split",
        "effect": {
            "type": "mirror", "strength": 1, "mirror_mode": "quadrant",
            "split_center": 0.5,
        },
    },
    {
        "id": "lens_distortion.fisheye",
        "type": "lens_distortion",
        "label": "Fisheye warp",
        "effect": {
            "type": "lens_distortion", "strength": 0.9,
            "lens_mode": "barrel", "distortion": 0.28,
            "edge_stretch": 0.12,
        },
    },
]

EFFECT_STACK_PRESETS = [
    {
        "id": "club",
        "label": "Club",
        "effects": [
            {"type": "cinematic", "strength": 0.55, "contrast": 1.18, "saturation": 0.95, "brightness": -0.02},
            {"type": "rgb_jitter", "strength": 0.95, "split_amount": 14, "jitter_rate": 12, "burst_width": 0.25, "edge_wrap": 1},
            {"type": "light_flash", "strength": 1.05, "brightness": 0.48, "duty": 0.14, "decay": 0.35},
            {"type": "strobe", "strength": 0.7, "rate": 8, "duty": 0.12, "high_brightness": 0.52},
        ],
    },
    {
        "id": "cinematic",
        "label": "Cinematic",
        "effects": [
            {"type": "cinematic", "strength": 0.95, "contrast": 1.2, "saturation": 0.88, "brightness": -0.025},
            {"type": "vignette", "strength": 0.75, "angle": 0.72, "intensity": 1.1},
            {"type": "grain", "strength": 0.55, "noise": 8, "blend_opacity": 0.58},
            {"type": "glow", "strength": 0.35, "glow_radius": 10, "glow_intensity": 0.36},
        ],
    },
    {
        "id": "vhs",
        "label": "VHS",
        "effects": [
            {"type": "vhs_damage", "strength": 0.95, "tape_wobble": 0.4, "noise": 13, "line_opacity": 0.18, "chroma_smear": 10, "tracking_bars": 0.28},
            {"type": "scanlines", "strength": 0.7, "spacing": 4, "line_opacity": 0.15, "flicker": 0.16, "rgb_split": 2},
            {"type": "chromatic_aberration", "strength": 0.65, "offset": 8, "angle": 0, "jitter": 0.18, "jitter_rate": 10},
            {"type": "grain", "strength": 0.5, "noise": 10, "blend_opacity": 0.55},
        ],
    },
    {
        "id": "glitch",
        "label": "Glitch",
        "effects": [
            {"type": "glitch", "strength": 1.05, "block_shift": 26, "line_tears": 0.56, "dropout": 0.28, "chroma_shift": 18},
            {"type": "pixelate", "strength": 0.55, "pixel_size": 18, "mix": 0.62},
            {"type": "rgb_jitter", "strength": 0.9, "split_amount": 16, "jitter_rate": 14, "burst_width": 0.28},
            {"type": "light_flash", "strength": 0.72, "brightness": 0.36, "duty": 0.1, "decay": 0.25},
        ],
    },
    {
        "id": "dream",
        "label": "Dream / ghost",
        "effects": [
            {"type": "glow", "strength": 0.9, "glow_radius": 18, "glow_intensity": 0.78, "color_mix": 0.12},
            {"type": "echo_trails", "strength": 0.7, "trail_mode": "ghost", "frames": 6, "decay": 0.68, "mix": 0.6},
            {"type": "blur", "strength": 0.35, "blur_mode": "gaussian", "radius": 3, "passes": 1},
            {"type": "vignette", "strength": 0.45, "vignette_mode": "spotlight", "angle": 0.82, "intensity": 0.85},
        ],
    },
    {
        "id": "bass_hit",
        "label": "Bass hit",
        "effects": [
            {"type": "camera_shake", "strength": 1.25, "rate": 10, "amplitude": 14, "smear": 0.18},
            {"type": "camera_push_in", "strength": 0.85, "zoom": 0.16, "easing": "ease_out", "smear": 0.12},
            {"type": "chromatic_aberration", "strength": 0.9, "offset": 12, "jitter": 0.35, "jitter_rate": 14},
            {"type": "light_flash", "strength": 0.9, "brightness": 0.5, "duty": 0.12, "decay": 0.28},
        ],
    },
]


def _beat_target_defaults(prop: str) -> dict:
    defaults = bridge_anim.beat_target_defaults(prop)
    if defaults:
        return defaults
    return {
        "property": prop,
        "base": 0.0,
        "amount": 1.0,
        "min": 0.0,
        "max": 2.0,
        "bound_min": 0.0,
        "bound_max": 2.0,
    }


def _effect_param_catalog() -> dict:
    common = [
        {"key": "enabled", "kind": "boolean", "default": True},
        {"key": "strength", "kind": "number", "min": 0.0, "max": 2.0, "default": 1.0},
        {"key": "rate", "kind": "number", "min": 0.5, "max": 30.0, "default": 6.0},
        {"key": "color", "kind": "color", "default": "#00ff00"},
        {"key": "similarity", "kind": "number", "min": 0.01, "max": 1.0, "default": 0.25},
        {"key": "blend", "kind": "number", "min": 0.0, "max": 1.0, "default": 0.05},
    ]
    by_type: dict[str, list[dict]] = {}
    for etype in sorted(t for t in _EFFECT_TYPES if t != "none"):
        params: list[dict] = []
        for key, (lo, hi, default) in sorted(_EFFECT_PARAM_SPECS.get(etype, {}).items()):
            params.append({
                "key": key,
                "kind": "number",
                "min": float(lo),
                "max": float(hi),
                "default": float(default),
            })
        for key, (allowed, default) in sorted(_EFFECT_SELECT_PARAM_SPECS.get(etype, {}).items()):
            params.append({
                "key": key,
                "kind": "select",
                "options": sorted(str(item) for item in allowed),
                "default": str(default),
            })
        for key, default in sorted(_EFFECT_COLOR_PARAM_SPECS.get(etype, {}).items()):
            params.append({
                "key": key,
                "kind": "color",
                "default": str(default),
            })
        by_type[etype] = params
    return {
        "common": common,
        "by_type": by_type,
    }


def project_api_catalog() -> dict:
    """Machine-readable UI/API editing surface for external project builders."""
    transitions_grouped: dict[str, list[str]] = {}
    for name, meta in bridge_tools.TRANSITIONS.items():
        transitions_grouped.setdefault(str(meta.get("group", "Other")), []).append(name)
    for names in transitions_grouped.values():
        names.sort()
    complexity = project_complexity_limits()
    return {
        "schema": "vme.api_catalog",
        "version": PROJECT_VERSION,
        "project_schema": PROJECT_SCHEMA,
        "render_contract": bridge_render_contract.public_contract(),
        "render_contract_sha256": bridge_render_contract.contract_digest(),
        "limits": {
            "max_tracks": complexity.tracks,
            "max_clips": complexity.clips,
            "max_transitions": complexity.transitions,
            "max_effects_per_clip_or_track": complexity.effects_per_owner,
            "max_effects_total": complexity.effects_total,
            "max_beat_sources": 16,
            "max_beat_reactors": 64,
            "max_beat_targets": _MAX_BEAT_TARGETS,
            "max_keyframe_groups_per_owner": bridge_anim.MAX_KEYFRAME_GROUPS,
            "max_keyframe_points_per_group": bridge_anim.MAX_KEYFRAME_POINTS,
            "max_keyframe_groups_total": complexity.keyframe_groups,
            "max_keyframe_points_total": complexity.keyframe_points,
            "max_text_chars_per_clip": complexity.text_per_clip,
            "max_text_chars_total": complexity.text_total,
            "max_filter_graph_chars": complexity.filter_graph_chars,
        },
        "effects": {
            "types": sorted(_EFFECT_TYPES),
            "enabled_types": sorted(t for t in _EFFECT_TYPES if t != "none"),
            "params": _effect_param_catalog(),
            "presets": copy.deepcopy(EFFECT_PRESETS),
            "stack_presets": copy.deepcopy(EFFECT_STACK_PRESETS),
        },
        "timeline": {
            "track_types": ["text", "video", "audio"],
            "blend_modes": ["normal", "multiply", "screen", "overlay", "darken", "lighten"],
            "transition_types": sorted(bridge_tools.TRANSITIONS.keys()),
            "transition_groups": transitions_grouped,
            "endpoint_transition_types": sorted(bridge_tools._ENDPOINT_TRANSITIONS),
            "background": {
                "patterns": sorted(_BACKGROUND_PATTERNS),
                "animations": sorted(_BACKGROUND_ANIMATIONS),
            },
        },
        "animation": {
            "easings": sorted(bridge_anim.KEYFRAME_EASINGS),
            "transform_fits": sorted(bridge_anim.TRANSFORM_FITS),
            "transform_defaults": bridge_anim.transform_defaults(),
            "transform_targets": copy.deepcopy(bridge_anim.TRANSFORM_TARGET_DEFAULTS),
            "keyframe_targets": copy.deepcopy(bridge_anim.KEYFRAME_TARGET_DEFAULTS),
            "beat_targets": copy.deepcopy(bridge_anim.BEAT_TARGET_DEFAULTS),
        },
        "beat_reactors": {
            "source_modes": sorted(_BEAT_SOURCE_MODES),
            "algorithms": sorted(_BEAT_ALGORITHMS),
            "frequency_focus": sorted(_BEAT_FREQUENCY_FOCUS),
            "scopes": sorted(_BEAT_SCOPES),
            "mix_modes": sorted(_BEAT_MIX_MODES),
            "filters": sorted(_BEAT_FILTERS),
            "divisions": sorted(_BEAT_DIVISIONS),
            "target_mix_modes": sorted(_BEAT_TARGET_MIX_MODES),
        },
        "tts": bridge_tts_settings.project_catalog(),
        "ai": bridge_llm_settings.project_catalog(),
        "output": {
            "fit_modes": ["auto", "letterbox", "fill"],
            "acceleration": ["auto", "cpu", "gpu"],
            "scale_quality": ["auto", "fast", "hq", "ai"],
            "fps_interpolation": ["auto", "off", "minterpolate", "rife"],
            "width": {"min": 16, "max": 8192, "default": 1920},
            "height": {"min": 16, "max": 8192, "default": 1080},
            "fps": {"min": 1, "max": 240, "default": 30},
        },
    }


class _ProjectLockEntry:
    __slots__ = ("lock", "users", "last_used", "key")

    def __init__(self, key: str):
        self.lock = threading.RLock()
        self.users = 0
        self.last_used = time.monotonic()
        self.key = key


class _ProjectLockRegistry:
    """Bounded lock ownership for a complete project transaction.

    A caller increments ``users`` before waiting on the entry lock, so an entry
    can never be reaped while a waiter still references it.  If every bounded
    slot is busy, new identities share one overflow lock.  An identity remains
    assigned to that overflow lock until all of its holders and waiters finish,
    even if a regular slot becomes free meanwhile.  That briefly serializes
    unrelated projects but preserves correctness without allowing an unbounded
    lock map.
    """

    def __init__(self, max_entries: int, idle_seconds: float):
        self._max_entries = max(1, int(max_entries))
        self._idle_seconds = max(1.0, float(idle_seconds))
        self._guard = threading.Lock()
        self._entries: dict[str, _ProjectLockEntry] = {}
        self._overflow = _ProjectLockEntry("<overflow>")
        self._overflow_keys: dict[str, int] = {}
        self._reaped = 0
        self._overflow_uses = 0
        self._acquires = 0
        self._wait_seconds = 0.0

    @staticmethod
    def _key(identity: str | os.PathLike[str] | Path) -> str:
        try:
            return os.path.normcase(str(Path(identity).resolve()))
        except (OSError, ValueError):
            return os.path.normcase(os.path.abspath(os.fspath(identity)))

    def _reap_locked(self, now: float, *, make_room: bool = False) -> None:
        removable = sorted(
            (
                (entry.last_used, key)
                for key, entry in self._entries.items()
                if entry.users == 0
                and (make_room or now - entry.last_used >= self._idle_seconds)
            ),
            key=lambda row: row[0],
        )
        for _last_used, key in removable:
            if not make_room and now - self._entries[key].last_used < self._idle_seconds:
                continue
            self._entries.pop(key, None)
            self._reaped += 1
            if make_room and len(self._entries) < self._max_entries:
                break

    @contextmanager
    def hold(self, identity: str | os.PathLike[str] | Path):
        key = self._key(identity)
        with self._guard:
            now = time.monotonic()
            self._reap_locked(now)
            entry = self._overflow if key in self._overflow_keys else self._entries.get(key)
            if entry is None:
                if len(self._entries) >= self._max_entries:
                    self._reap_locked(now, make_room=True)
                if len(self._entries) < self._max_entries:
                    entry = _ProjectLockEntry(key)
                    self._entries[key] = entry
                else:
                    entry = self._overflow
                    self._overflow_uses += 1
            if entry is self._overflow:
                self._overflow_keys[key] = self._overflow_keys.get(key, 0) + 1
            entry.users += 1
            self._acquires += 1
        waited_at = time.monotonic()
        entry.lock.acquire()
        waited = time.monotonic() - waited_at
        with self._guard:
            self._wait_seconds += waited
        try:
            yield
        finally:
            entry.lock.release()
            with self._guard:
                entry.users = max(0, entry.users - 1)
                entry.last_used = time.monotonic()
                if entry is self._overflow:
                    remaining = self._overflow_keys.get(key, 0) - 1
                    if remaining > 0:
                        self._overflow_keys[key] = remaining
                    else:
                        self._overflow_keys.pop(key, None)
                self._reap_locked(entry.last_used)

    def metrics(self) -> dict:
        with self._guard:
            return {
                "entries": len(self._entries),
                "active_entries": sum(1 for entry in self._entries.values() if entry.users),
                "users": sum(entry.users for entry in self._entries.values()),
                "overflow_users": self._overflow.users,
                "overflow_identities": len(self._overflow_keys),
                "overflow_uses": self._overflow_uses,
                "reaped": self._reaped,
                "acquires": self._acquires,
                "wait_seconds": round(self._wait_seconds, 6),
                "max_entries": self._max_entries,
                "idle_seconds": self._idle_seconds,
            }


_PROJECT_LOCKS = _ProjectLockRegistry(
    PROJECT_LOCK_MAX_ENTRIES, PROJECT_LOCK_IDLE_SECONDS)
_PERSISTENCE_METRICS_LOCK = threading.Lock()
_PERSISTENCE_COUNTERS: dict[str, int] = {
    "current_saves": 0,
    "named_saves": 0,
    "conflicts": 0,
    "recoveries": 0,
    "temp_recoveries": 0,
    "backup_recoveries": 0,
    "stale_temps_removed": 0,
    "media_hash_calls": 0,
    "media_hash_bytes": 0,
    "media_identity_reuses": 0,
    "media_copies": 0,
    "draft_writes": 0,
    "draft_recoveries": 0,
    "draft_clears": 0,
    "draft_clear_retained": 0,
}


def _persistence_count(key: str, amount: int = 1) -> None:
    with _PERSISTENCE_METRICS_LOCK:
        _PERSISTENCE_COUNTERS[key] = _PERSISTENCE_COUNTERS.get(key, 0) + int(amount)


def project_persistence_metrics() -> dict:
    with _PERSISTENCE_METRICS_LOCK:
        counters = dict(_PERSISTENCE_COUNTERS)
    return {
        "locks": _PROJECT_LOCKS.metrics(),
        "counters": counters,
        "backup_count": PROJECT_BACKUP_COUNT,
        "draft_max_bytes": PROJECT_DRAFT_MAX_BYTES,
        "draft_max_files": PROJECT_DRAFT_MAX_FILES,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp_float(v, lo: float, hi: float, default: float) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(n):
        return default
    return max(lo, min(hi, n))


def _clamp_int(v, lo: int, hi: int, default: int) -> int:
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clamp_identity_int(v, lo: int, hi: int, default: int) -> int:
    """Clamp stat identities without a precision-losing float round-trip."""
    try:
        if isinstance(v, str) and re.fullmatch(r"[+-]?\d+", v.strip()):
            n = int(v.strip(), 10)
        elif isinstance(v, int) and not isinstance(v, bool):
            n = v
        else:
            numeric = float(v)
            if not math.isfinite(numeric):
                return default
            n = int(numeric)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, n))


def _safe_id(prefix: str, value, idx: int, used: set[str] | None = None) -> str:
    raw = str(value or "").strip()[:96]
    raw = re.sub(r"[^A-Za-z0-9._:-]", "_", raw)
    if not raw:
        raw = f"{prefix}_{idx + 1}"
    if used is None:
        return raw
    candidate = raw
    suffix = 2
    while candidate in used:
        tail = f"_{suffix}"
        candidate = (raw[:96 - len(tail)] + tail) if len(raw) + len(tail) > 96 else raw + tail
        suffix += 1
    used.add(candidate)
    return candidate


def _atomic_write_json(path: Path, obj: dict) -> None:
    # parents=True so writes into nested dirs (cache/, projects/foo/) work
    # even when the parent doesn't exist yet — the previous bare
    # `mkdir(exist_ok=True)` would raise on a missing intermediate dir.
    atomic_write_json(path, obj, backup_count=0)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_project_json(path: Path) -> dict:
    try:
        size = path.stat().st_size
    except OSError as e:
        raise FileNotFoundError(path) from e
    if size > PROJECT_IMPORT_MAX_BYTES:
        raise ValueError(
            f"project JSON is too large: {size} bytes "
            f"(limit {PROJECT_IMPORT_MAX_BYTES} bytes)")
    return _read_json(path)


def _sanitize_project_name(name: str) -> str:
    """Bare directory-safe project name. No `.json` suffix, no path separators."""
    name = (name or "").strip() or "project"
    name = name.replace("\\", "/").split("/")[-1]
    if name.lower().endswith(".json"):
        name = name[:-5]
    if not _SAFE_PROJECT_NAME.match(name):
        name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return name.strip(" .") or "project"


def named_project_dir(name: str) -> Path:
    safe = _sanitize_project_name(name)
    path = (PROJECTS_DIR / safe).resolve()
    path.relative_to(PROJECTS_DIR.resolve())
    return path


def named_project_file(name: str) -> Path:
    return named_project_dir(name) / "project.json"


def project_dir_for_locator(path: str | None = None,
                            name: str | None = None) -> Path | None:
    """Return the folder relative media paths should resolve against."""
    if name:
        return named_project_dir(name)
    if path:
        p = Path(to_wsl_path(path)).resolve()
        if p.is_file() or p.suffix:
            p = p.parent
        if p.name == "media":
            p = p.parent
        try:
            p.relative_to(PROJECTS_DIR.resolve())
        except ValueError:
            raise ValueError("project path must be inside the projects directory")
        return p
    return None


class ProjectConflictError(Exception):
    """Raised when a save's expected_revision doesn't match disk."""
    def __init__(self, message: str, current_revision: int,
                 current_project: dict | None = None,
                 current_change_token: str | None = None):
        super().__init__(message)
        self.current_revision = current_revision
        self.current_project = current_project
        self.current_change_token = current_change_token


def _read_existing_revision(project_file: Path) -> int:
    candidates = [project_file]
    candidates.extend(
        project_file.with_suffix(
            project_file.suffix + (".bak" if index == 1 else f".bak.{index}"))
        for index in range(1, PROJECT_BACKUP_COUNT + 1)
    )
    for candidate in candidates:
        if not candidate.exists():
            continue
        try:
            return int((_read_json(candidate).get("revision") or 0))
        except (OSError, ValueError, TypeError):
            continue
    return 0


def _atomic_write_with_backup(path: Path, obj: dict, *, fault_hook=None) -> None:
    """Durably replace ``path`` while retaining a bounded recovery chain."""
    atomic_write_json(
        path,
        obj,
        backup_count=PROJECT_BACKUP_COUNT,
        fault_hook=fault_hook,
    )


def _cleanup_project_temps(directory: Path) -> int:
    removed = cleanup_atomic_temps(
        directory, older_than_seconds=PROJECT_ATOMIC_TEMP_MAX_AGE_SECONDS)
    if removed:
        _persistence_count("stale_temps_removed", removed)
    return removed


def _file_hash(p: Path) -> str:
    """Strong, chunked SHA-256 used only at explicit media-import boundaries."""
    h = hashlib.sha256()
    read_bytes = 0
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
            read_bytes += len(chunk)
    _persistence_count("media_hash_calls")
    _persistence_count("media_hash_bytes", read_bytes)
    return h.hexdigest()


def _resolve_project_path(path: str | None,
                          project_dir: Path | None = None) -> str | None:
    """Resolve stored media paths to native absolute paths when possible."""
    raw = str(path or "").strip()
    if not raw:
        return None
    native = to_wsl_path(raw)
    p = Path(native)
    if p.is_absolute():
        return str(translate_legacy_data_path(p))
    if project_dir is not None:
        try:
            return str((project_dir / native).resolve())
        except OSError:
            return str(project_dir / native)
    return native


def _project_relative_path(project_dir: Path, path: str | Path) -> str | None:
    try:
        rel = Path(path).resolve().relative_to(project_dir.resolve())
    except (OSError, ValueError):
        return None
    return rel.as_posix()


_MEDIA_IDENTITY_FILE = ".media-identity.json"


def _media_identity_path(project_dir: Path) -> Path:
    return project_dir / _MEDIA_IDENTITY_FILE


def _media_stat(path: Path) -> dict[str, int]:
    stat = path.stat()
    return {"size": int(stat.st_size), "mtime_ns": int(stat.st_mtime_ns)}


def _media_source_key(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


def _load_media_identity(project_dir: Path) -> dict:
    path = _media_identity_path(project_dir)
    backup = path.with_suffix(path.suffix + ".bak")
    if not path.exists() and not backup.exists():
        return {"version": 1, "entries": {}}
    try:
        payload, _used = read_json_recover(
            path,
            backup_count=1,
            max_bytes=min(PROJECT_IMPORT_MAX_BYTES, 16 * 1024 * 1024),
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("entries"), dict):
            raise ValueError("invalid media identity index")
        return {"version": 1, "entries": dict(payload["entries"])}
    except (OSError, ValueError, TypeError):
        log.warning("media identity index unreadable for %s; rebuilding lazily", project_dir)
        return {"version": 1, "entries": {}}


def _save_media_identity(project_dir: Path, payload: dict) -> None:
    atomic_write_json(
        _media_identity_path(project_dir),
        payload,
        backup_count=1,
        max_bytes=min(PROJECT_IMPORT_MAX_BYTES, 16 * 1024 * 1024),
    )


def _identity_matches(entry: dict, source_stat: dict[str, int]) -> bool:
    return (
        int(entry.get("source_size", -1)) == source_stat["size"]
        and int(entry.get("source_mtime_ns", -1)) == source_stat["mtime_ns"]
        and isinstance(entry.get("sha256"), str)
        and len(entry["sha256"]) == 64
    )


def _owned_copy_from_entry(project_dir: Path, entry: dict) -> Path | None:
    raw = str(entry.get("owned_path") or "").strip()
    if not raw:
        return None
    try:
        owned = (project_dir / raw).resolve()
        owned.relative_to(project_dir.resolve())
        stat = _media_stat(owned)
    except (OSError, ValueError):
        return None
    if (
        stat["size"] != int(entry.get("copy_size", -1))
        or stat["mtime_ns"] != int(entry.get("copy_mtime_ns", -1))
    ):
        return None
    return owned


def _candidate_matches_digest(candidate: Path, digest: str, entries: dict) -> bool:
    try:
        candidate_stat = _media_stat(candidate)
    except OSError:
        return False
    for entry in entries.values():
        if not isinstance(entry, dict) or entry.get("sha256") != digest:
            continue
        try:
            indexed_copy = (candidate.parent.parent / str(entry.get("owned_path") or "")).resolve()
            if indexed_copy != candidate.resolve():
                continue
        except (OSError, ValueError):
            continue
        if int(entry.get("copy_size", -1)) != candidate_stat["size"]:
            continue
        if int(entry.get("copy_mtime_ns", -1)) != candidate_stat["mtime_ns"]:
            continue
        return True
    try:
        return _file_hash(candidate) == digest
    except OSError:
        return False


def _unique_media_dest(media_dir: Path, src: Path, digest: str,
                       entries: dict) -> Path:
    """Choose a stable owned-media path without hashing unchanged copies."""
    candidate = media_dir / src.name
    if not candidate.exists() or _candidate_matches_digest(candidate, digest, entries):
        return candidate
    base = media_dir / f"{src.stem}_{digest[:12]}{src.suffix}"
    candidate = base
    suffix = 2
    while candidate.exists() and not _candidate_matches_digest(candidate, digest, entries):
        candidate = media_dir / f"{base.stem}_{suffix}{base.suffix}"
        suffix += 1
    return candidate


def _copy_file_atomic(source: Path, destination: Path, _reserved: bool = False) -> None:
    if not _reserved:
        source_size = max(1, int(source.stat().st_size))
        with bridge_storage.reserve_storage(
            "projects",
            destination,
            source_size + 1024 * 1024,
            owner=f"project-media:{destination.name}",
        ), bridge_storage.active_path_lease(
            f"project-media:{destination.name}",
            (source, destination),
        ):
            _copy_file_atomic(source, destination, _reserved=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=str(destination.parent))
    os.close(fd)
    temp = Path(temp_name)
    try:
        shutil.copy2(source, temp)
        with temp.open("rb+") as handle:
            os.fsync(handle.fileno())
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def _copy_clip_media_into(
    project_dir: Path,
    project: dict,
    *,
    _storage_reserved: bool = False,
) -> tuple[dict, list[str], dict | None]:
    """Copy non-text clip sources into <project_dir>/media/ and rewrite
    each clip's `path` to the copied file. Idempotent: clips already
    inside the project dir are left alone. In-flight dedupe ensures two
    clips referencing the same source produce one copy."""
    errors: list[str] = []
    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else None
    if not isinstance(timeline, dict):
        return project, errors, None
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else None
    if not clips:
        identity = _load_media_identity(project_dir.resolve())
        if identity.get("entries"):
            identity["entries"] = {}
            identity["updated_at"] = _now()
            return project, errors, identity
        return project, errors, None

    media_dir = project_dir / "media"
    project_root = project_dir.resolve()
    if not _storage_reserved:
        # Reserve the entire likely copy set before the first project-media
        # mutation. Identity hits are excluded; unknown pre-existing copies
        # remain conservatively budgeted until their digest is verified.
        preflight_identity = _load_media_identity(project_root)
        preflight_entries = preflight_identity["entries"]
        seen_sources: set[str] = set()
        reserve_bytes = 0
        for clip in clips:
            if not isinstance(clip, dict) or clip.get("type") == "text":
                continue
            source_path = _clip_source_path(clip, project_dir=project_dir)
            if not source_path:
                continue
            try:
                source = Path(source_path).resolve()
                source.relative_to(project_root)
                continue
            except ValueError:
                pass
            except OSError:
                continue
            key = _media_source_key(source)
            if key in seen_sources or not source.is_file():
                continue
            seen_sources.add(key)
            try:
                source_stat = _media_stat(source)
                prior = preflight_entries.get(key)
                if isinstance(prior, dict) and _identity_matches(prior, source_stat):
                    if _owned_copy_from_entry(project_root, prior) is not None:
                        continue
                reserve_bytes += int(source_stat["size"]) + 1024 * 1024
            except OSError:
                continue
        if reserve_bytes > 0:
            with bridge_storage.reserve_storage(
                "projects",
                media_dir,
                reserve_bytes,
                owner=f"project-media-batch:{project_dir.name}",
            ):
                return _copy_clip_media_into(
                    project_dir, project, _storage_reserved=True
                )
        return _copy_clip_media_into(project_dir, project, _storage_reserved=True)

    identity = _load_media_identity(project_root)
    identity_entries = identity["entries"]
    identity_dirty = False
    active_identity_keys: set[str] = set()

    out_clips: list = []
    src_to_dst: dict[str, Path] = {}

    for clip in clips:
        if not isinstance(clip, dict) or clip.get("type") == "text":
            out_clips.append(clip)
            continue
        src_path = _clip_source_path(clip, project_dir=project_dir)
        if not src_path:
            out_clips.append(clip)
            continue
        try:
            src = Path(src_path).resolve()
        except OSError:
            out_clips.append(clip)
            continue
        try:
            src.relative_to(project_root)
            new_clip = dict(clip)
            rel = _project_relative_path(project_root, src)
            if rel:
                new_clip["path"] = rel
                new_clip["ref"] = ""
            out_clips.append(new_clip)
            continue
        except ValueError:
            pass
        key = _media_source_key(src)
        active_identity_keys.add(key)
        if not src.exists() or not src.is_file():
            errors.append(f"media source missing: {src}")
            log.warning("media copy: source missing for clip, leaving path: %s", src)
            out_clips.append(clip)
            continue

        dst = src_to_dst.get(key)
        if dst is None:
            dst = None
            try:
                media_dir.mkdir(parents=True, exist_ok=True)
                source_stat = _media_stat(src)
                prior = identity_entries.get(key)
                if isinstance(prior, dict) and _identity_matches(prior, source_stat):
                    dst = _owned_copy_from_entry(project_root, prior)
                    if dst is not None:
                        _persistence_count("media_identity_reuses")
                if dst is None:
                    digest = _file_hash(src)
                    dst = _unique_media_dest(media_dir, src, digest, identity_entries)
                    if not dst.exists() or not _candidate_matches_digest(
                            dst, digest, identity_entries):
                        _copy_file_atomic(src, dst, _reserved=True)
                        _persistence_count("media_copies")
                    copy_stat = _media_stat(dst)
                    identity_entries[key] = {
                        "source_path": str(src),
                        "source_size": source_stat["size"],
                        "source_mtime_ns": source_stat["mtime_ns"],
                        "sha256": digest,
                        "owned_path": _project_relative_path(project_root, dst) or str(dst),
                        "copy_size": copy_stat["size"],
                        "copy_mtime_ns": copy_stat["mtime_ns"],
                    }
                    identity_dirty = True
            except OSError as e:
                errors.append(f"media copy failed: {src} -> {dst}: {e}")
                log.warning("media copy failed (%s → %s): %s", src, dst, e)
                out_clips.append(clip)
                continue
            src_to_dst[key] = dst

        new_clip = dict(clip)
        new_clip["path"] = _project_relative_path(project_root, dst) or str(dst)
        new_clip["ref"] = ""
        out_clips.append(new_clip)

    new_timeline = dict(timeline)
    new_timeline["clips"] = out_clips
    new_project = dict(project)
    new_project["timeline"] = new_timeline
    stale_identity_keys = set(identity_entries) - active_identity_keys
    if stale_identity_keys:
        for key in stale_identity_keys:
            identity_entries.pop(key, None)
        identity_dirty = True
    if identity_dirty:
        identity["updated_at"] = _now()
    return new_project, errors, identity if identity_dirty else None


def _relativize_project_media_paths(project_dir: Path, project: dict) -> dict:
    """Return a storage copy whose project-internal media paths are relative."""
    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else None
    if not isinstance(timeline, dict):
        return project
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else None
    if not clips:
        return project
    out_clips: list = []
    for clip in clips:
        if not isinstance(clip, dict) or clip.get("type") == "text":
            out_clips.append(clip)
            continue
        new_clip = dict(clip)
        rel = _project_relative_path(project_dir, str(new_clip.get("path") or ""))
        if rel:
            new_clip["path"] = rel
            new_clip["ref"] = ""
        out_clips.append(new_clip)
    out_timeline = dict(timeline)
    out_timeline["clips"] = out_clips
    out_project = dict(project)
    out_project["timeline"] = out_timeline
    return out_project


def _missing_media_sources(project: dict, project_dir: Path | None = None) -> list[dict]:
    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else {}
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    missing: list[dict] = []
    seen: set[str] = set()
    for idx, clip in enumerate(clips):
        if not isinstance(clip, dict) or clip.get("type") == "text":
            continue
        path = _clip_source_path(clip, project_dir=project_dir)
        if not path:
            continue
        try:
            p = Path(path)
            exists = p.exists() and p.is_file()
        except OSError:
            exists = False
        if exists:
            continue
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        missing.append({
            "index": idx,
            "id": str(clip.get("id") or ""),
            "path": str(path),
            "filename": str(clip.get("filename") or Path(str(path)).name),
        })
    return missing


def _media_dir_stats(media_dir: Path) -> dict:
    files = 0
    bytes_total = 0
    if not media_dir.exists():
        return {"files": 0, "bytes": 0, "truncated": False, "errors": []}
    walk = bridge_storage.WalkState()
    for child, is_dir in bridge_storage.bounded_walk(media_dir, walk):
        if is_dir or ".trash" in child.parts:
            continue
        try:
            files += 1
            bytes_total += child.stat().st_size
        except OSError as exc:
            if len(walk.errors) < 20:
                walk.errors.append(f"{child}: {exc}")
    return {
        "files": files,
        "bytes": bytes_total,
        "truncated": walk.truncated,
        "errors": walk.errors,
    }


# How much per-project media to retain in media/.trash as a recovery window
# for clips that were removed (then maybe re-added / undone). Trash beyond this
# is pruned oldest-first.
_MEDIA_TRASH_CAP_BYTES = env_int("VME_MEDIA_TRASH_CAP_MB", 256, 16, 2_048) * 1024 * 1024
_MEDIA_TRASH_PRUNE_LOCK = threading.Lock()


def _gc_orphan_media(media_dir: Path, project: dict,
                     project_dir: Path | None = None) -> None:
    """Move media files no longer referenced by the project into media/.trash/
    (recoverable) instead of deleting them outright. Runs after a successful
    save. The non-destructive move means a clip that was temporarily removed
    (then re-added or undone) doesn't lose its only on-disk copy — the old
    behavior unlinked it immediately. Trash is size-capped + pruned."""
    if not media_dir.exists():
        return
    referenced: set[str] = set()
    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else {}
    for clip in (timeline.get("clips") or []):
        if not isinstance(clip, dict):
            continue
        p = _resolve_project_path(clip.get("path"), project_dir=project_dir)
        if not (isinstance(p, str) and p):
            continue
        try:
            referenced.add(str(Path(p).resolve()).lower())
        except OSError:
            continue
    trash = media_dir / ".trash"
    walk = bridge_storage.WalkState()
    children = [
        path
        for path, is_dir in bridge_storage.bounded_walk(
            media_dir, walk, recursive=False
        )
        if not is_dir
    ]
    if walk.truncated or walk.errors:
        log.warning(
            "orphan media scan was incomplete; no media was moved to trash"
        )
        return
    for child in children:
        try:
            if str(child.resolve()).lower() in referenced:
                continue
            trash.mkdir(parents=True, exist_ok=True)
            dest = trash / child.name
            if dest.exists():
                dest = trash / f"{child.stem}_{uuid.uuid4().hex[:12]}{child.suffix}"
            child.replace(dest)
        except OSError as e:
            log.warning("orphan media trash failed %s: %s", child, e)
    _prune_media_trash(trash)
    _prune_global_media_trash()


def _prune_media_trash(trash: Path) -> None:
    """Keep media/.trash under _MEDIA_TRASH_CAP_BYTES, deleting oldest first."""
    if not trash.exists():
        return
    walk = bridge_storage.WalkState()
    entries = [
        path
        for path, is_dir in bridge_storage.bounded_walk(
            trash, walk, recursive=False
        )
        if not is_dir
    ]
    if walk.truncated or walk.errors:
        log.warning("project media trash scan was incomplete; per-project prune skipped")
        return
    sized = []
    total = 0
    for c in entries:
        try:
            st = c.stat()
        except OSError:
            continue
        sized.append((st.st_mtime, st.st_size, c))
        total += st.st_size
    if total <= _MEDIA_TRASH_CAP_BYTES:
        return
    sized.sort(key=lambda t: t[0])       # oldest mtime first
    for _mtime, size, c in sized:
        if total <= _MEDIA_TRASH_CAP_BYTES:
            break
        try:
            c.unlink()
            total -= size
        except OSError:
            pass


def _prune_global_media_trash() -> None:
    """Apply the cross-project trash cap without racing another save."""

    if not _MEDIA_TRASH_PRUNE_LOCK.acquire(blocking=False):
        return
    try:
        plan = bridge_storage.plan_cleanup({"project-trash"}, automatic=True)
        if int(plan.get("candidate_count") or 0) > 0:
            bridge_storage.execute_cleanup(str(plan["id"]), _automatic=True)
    except Exception as exc:
        log.warning("global project media trash prune failed: %s", exc)
    finally:
        _MEDIA_TRASH_PRUNE_LOCK.release()


def empty_project() -> dict:
    return {
        "schema": PROJECT_SCHEMA,
        "version": PROJECT_VERSION,
        "revision": 0,
        "updated_at": _now(),
        "output": {
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "filename": "video.mp4",
            "fit_mode": "auto",
            "acceleration": "auto",
            "gpu_index": "auto",
            "threads": 0,
            "scale_quality": "auto",
            "fps_interpolation": "auto",
            "auto_download_models": False,
            "upscale_model": "realesrgan-x4plus-onnx",
            "rife_model": "rife-fp32-onnx",
        },
        "tts": bridge_tts_settings.default_project_tts(),
        "ai": bridge_llm_settings.default_project_ai(),
        "timeline": {
            "clips": [],
            "transitions": [],
            "transition_pairs": [],
            "render_contract": bridge_render_contract.CONTRACT_ID,
            "tracks": [],
            "background": {
                "color": "#000000",
                "opacity": 0.0,
                "pattern": "none",
                "pattern_opacity": 0.2,
                "grain": 0.0,
                "animation": "none",
                "speed": 0.35,
                "patterns": [],
            },
            "intro": {"type": "cut", "duration": 0.5},
            "outro": {"type": "cut", "duration": 0.5},
        },
    }


def ensure_current_project() -> Path:
    with _PROJECT_LOCKS.hold(CURRENT_PROJECT_PATH):
        recovery_exists = any(
            _project_backup_path(CURRENT_PROJECT_PATH, index).exists()
            for index in range(1, PROJECT_BACKUP_COUNT + 1)
        ) or bool(_project_atomic_temps(CURRENT_PROJECT_PATH))
        if not CURRENT_PROJECT_PATH.exists() and not recovery_exists:
            _atomic_write_json(CURRENT_PROJECT_PATH, empty_project())
    return CURRENT_PROJECT_PATH


def _current_project_change_token_unlocked() -> str:
    stat = CURRENT_PROJECT_PATH.stat()
    return f"current:{stat.st_mtime_ns}:{stat.st_size}"


def current_project_change_token() -> str:
    ensure_current_project()
    with _PROJECT_LOCKS.hold(CURRENT_PROJECT_PATH):
        return _current_project_change_token_unlocked()


def _dir_total_size(p: Path) -> int:
    return int(bridge_storage._tree_usage(p).get("bytes") or 0)


def list_project_files(*, lightweight: bool = False) -> list[dict]:
    """List the ephemeral autosave plus all named projects (directory layout).

    Each entry has: kind ("current"|"named"), name, path (the project.json),
    size (total bytes — for named projects this includes copied media),
    modified, revision."""
    ensure_current_project()
    out: list[dict] = []
    if CURRENT_PROJECT_PATH.exists():
        try:
            stat = CURRENT_PROJECT_PATH.stat()
            out.append({
                "name": "current",
                "kind": "current",
                "path": str(CURRENT_PROJECT_PATH),
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "modified_ns": stat.st_mtime_ns,
                "change_token": f"current:{stat.st_mtime_ns}:{stat.st_size}",
                "revision": 0,
            })
        except OSError:
            pass
    project_walk = bridge_storage.WalkState()
    children = sorted(
        (
            path
            for path, is_dir in bridge_storage.bounded_walk(
                PROJECTS_DIR, project_walk, recursive=False
            )
            if is_dir
        ),
        key=lambda path: path.name.lower(),
    )
    if project_walk.truncated:
        log.warning("project listing reached its bounded directory-scan limit")
    if project_walk.errors:
        log.warning("project listing had %d filesystem error(s)", len(project_walk.errors))
    remaining_size_scan_files = bridge_storage.SCAN_MAX_FILES
    for p in children:
        if not p.is_dir():
            continue
        pfile = p / "project.json"
        if not pfile.exists():
            continue
        try:
            stat = pfile.stat()
        except OSError:
            continue
        if lightweight:
            usage = {
                "bytes": stat.st_size,
                "files": 1,
                "truncated": False,
                "errors": [],
            }
        elif remaining_size_scan_files <= 0:
            usage = {
                "bytes": 0,
                "files": 0,
                "truncated": True,
                "errors": ["project-list aggregate size scan bound reached"],
            }
        else:
            usage = bridge_storage._tree_usage(
                p, max_files=remaining_size_scan_files
            )
            remaining_size_scan_files = max(
                0,
                remaining_size_scan_files - int(usage.get("files") or 0),
            )
        revision = _read_existing_revision(pfile)
        out.append({
            "name": p.name,
            "kind": "named",
            "path": str(pfile),
            "size": int(usage.get("bytes") or 0),
            "size_files": int(usage.get("files") or 0),
            "size_truncated": bool(usage.get("truncated")),
            "size_errors": list(usage.get("errors") or [])[:5],
            "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "modified_ns": stat.st_mtime_ns,
            "change_token": f"named:{p.name}:{revision}:{stat.st_mtime_ns}:{stat.st_size}",
            "revision": revision,
        })
    return out


def delete_named_projects(names: list[str]) -> dict:
    """Recursively delete named project directories. Returns per-name status."""
    results: list[dict] = []
    deleted_bytes = 0
    for raw_name in (names or []):
        safe = _sanitize_project_name(str(raw_name))
        try:
            pdir = named_project_dir(safe)
        except (ValueError, OSError) as e:
            results.append({"name": safe, "ok": False, "error": f"path rejected: {e}"})
            continue
        with _PROJECT_LOCKS.hold(pdir / "project.json"):
            if not pdir.exists() or not pdir.is_dir():
                results.append({"name": safe, "ok": False, "error": "not found"})
                continue
            size = _dir_total_size(pdir)
            try:
                shutil.rmtree(pdir)
                results.append({"name": safe, "ok": True, "size": size})
                deleted_bytes += size
            except OSError as e:
                results.append({"name": safe, "ok": False, "error": str(e)})
    return {
        "results": results,
        "deleted": sum(1 for r in results if r.get("ok")),
        "failed": sum(1 for r in results if not r.get("ok")),
        "bytes_freed": deleted_bytes,
    }


def _attempt_read_and_normalize(p: Path) -> dict:
    project = _read_project_json(p)
    normalized, errors = normalize_project(
        project, allow_empty=True, require_sources=False, project_dir=p.parent)
    if errors:
        raise ValueError("; ".join(errors))
    return normalized


def _project_backup_path(path: Path, index: int) -> Path:
    suffix = ".bak" if index == 1 else f".bak.{index}"
    return path.with_suffix(path.suffix + suffix)


def _bounded_immediate_files(directory: Path) -> tuple[list[Path], bridge_storage.WalkState]:
    walk = bridge_storage.WalkState()
    rows = [
        path
        for path, is_dir in bridge_storage.bounded_walk(
            directory,
            walk,
            max_entries=PROJECT_DIRECTORY_SCAN_MAX_ENTRIES,
            recursive=False,
        )
        if not is_dir
    ]
    return rows, walk


def _project_atomic_temps(path: Path) -> list[Path]:
    try:
        rows, walk = _bounded_immediate_files(path.parent)
        if walk.truncated or walk.errors:
            log.warning("project temp recovery scan incomplete for %s", path.parent)
            return []
        prefix = f".{path.name}."
        candidates = [
            item for item in rows
            if item.name.startswith(prefix)
            and item.name.endswith(".tmp")
            and item.is_file()
            and not item.name.startswith(f".{path.name}.bak")
        ]
    except OSError:
        return []
    def _mtime(item: Path) -> int:
        try:
            return item.stat().st_mtime_ns
        except OSError:
            return -1
    return sorted(candidates, key=_mtime, reverse=True)


def _read_candidate(path: Path) -> tuple[dict | None, Exception | None, int]:
    try:
        project = _attempt_read_and_normalize(path)
        return project, None, path.stat().st_mtime_ns
    except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, exc, -1


def _load_project_path_with_recovery(path: Path) -> tuple[dict, dict]:
    primary, primary_error, primary_mtime = _read_candidate(path)
    valid_temps: list[tuple[dict, Path, int]] = []
    for temp in _project_atomic_temps(path):
        project, _error, mtime = _read_candidate(temp)
        if project is not None:
            valid_temps.append((project, temp, mtime))

    # A fully fsynced temp newer than the primary is the intended payload from
    # a process that died immediately before os.replace.  For named projects,
    # never move backwards in revision even if clocks/mtimes are unusual.
    if valid_temps:
        primary_revision = int((primary or {}).get("revision") or 0)
        eligible_temps = [
            row for row in valid_temps
            if primary is None or (
                row[2] > primary_mtime
                and int(row[0].get("revision") or 0) >= primary_revision
            )
        ]
        if eligible_temps:
            # Revision is the logical clock for named projects. Mtime breaks
            # ties and also orders ephemeral/current-project temps (rev 0).
            temp_project, temp_path, _temp_mtime = max(
                eligible_temps,
                key=lambda row: (int(row[0].get("revision") or 0), row[2]),
            )
            _persistence_count("recoveries")
            _persistence_count("temp_recoveries")
            return temp_project, {
                "recovered": True,
                "source": "atomic_temp",
                "source_path": str(temp_path),
                "stale_temps_removed": 0,
            }

    if primary is not None:
        removed = _cleanup_project_temps(path.parent)
        return primary, {
            "recovered": False,
            "source": "primary",
            "source_path": str(path),
            "stale_temps_removed": removed,
        }

    backup_errors: list[str] = []
    for index in range(1, PROJECT_BACKUP_COUNT + 1):
        backup = _project_backup_path(path, index)
        if not backup.exists():
            continue
        project, error, _mtime = _read_candidate(backup)
        if project is not None:
            _persistence_count("recoveries")
            _persistence_count("backup_recoveries")
            return project, {
                "recovered": True,
                "source": "backup",
                "backup_index": index,
                "source_path": str(backup),
                "stale_temps_removed": 0,
            }
        if error is not None:
            backup_errors.append(f"{backup.name}: {type(error).__name__}")

    if primary_error is not None:
        if backup_errors:
            log.error("project recovery failed for %s (%s)", path, "; ".join(backup_errors))
        raise primary_error
    raise FileNotFoundError(path)


def load_project_with_recovery_details(path: str | None = None,
                                       name: str | None = None) -> tuple[dict, dict]:
    """Read the newest complete project and describe any recovery source."""
    if name:
        p = named_project_file(name)
    elif path:
        p = Path(to_wsl_path(path)).resolve()
        if p.is_dir():
            p = p / "project.json"
        # Containment: an explicit client-supplied path must resolve inside
        # PROJECTS_DIR. Without it, /api/project/load {"path": "/etc/…"} (and
        # the relink loader, which shares this function) would read arbitrary
        # files and reconstruct them through normalize_project. The frontend
        # only ever loads by `name`, so this rejects nothing legitimate.
        try:
            p.relative_to(PROJECTS_DIR.resolve())
        except ValueError:
            raise ValueError("project path must be inside the projects directory")
    else:
        p = ensure_current_project()
    with _PROJECT_LOCKS.hold(p):
        project, details = _load_project_path_with_recovery(p)
    if details.get("recovered"):
        log.warning("project %s recovered from %s", p, details.get("source_path"))
    return project, details


def load_project_with_recovery(path: str | None = None,
                               name: str | None = None) -> tuple[dict, bool]:
    """Compatibility wrapper returning ``(project, recovered)``."""
    project, details = load_project_with_recovery_details(path, name)
    return project, bool(details.get("recovered"))


def load_project_file(path: str | None = None, name: str | None = None) -> dict:
    """Backwards-compatible loader; discards the recovery flag. Callers
    that want to surface backup-recovery should use
    load_project_with_recovery."""
    project, _ = load_project_with_recovery(path, name)
    return project


_SAFE_DRAFT_ID = re.compile(r"^[A-Za-z0-9_-]{8,96}$")


def _draft_id(value: str | None) -> str:
    raw = str(value or "").strip()
    if _SAFE_DRAFT_ID.fullmatch(raw):
        return raw
    if not raw:
        raw = uuid.uuid4().hex
    return "draft_" + hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:32]


def _draft_path(draft_id: str | None) -> Path:
    return PROJECT_DRAFTS_DIR / f"{_draft_id(draft_id)}.json"


def _prune_recovery_drafts(keep: Path | None = None) -> int:
    try:
        rows = []
        now = time.time()
        candidates, walk = _bounded_immediate_files(PROJECT_DRAFTS_DIR)
        if walk.truncated or walk.errors:
            log.warning("project draft retention scan incomplete; pruning deferred")
            return 0
        for path in candidates:
            if path.suffix.casefold() != ".json":
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            rows.append((stat.st_mtime, path))
        rows.sort(key=lambda row: row[0], reverse=True)
        remove = {
            path for mtime, path in rows
            if now - mtime > PROJECT_DRAFT_MAX_AGE_SECONDS and path != keep
        }
        for _mtime, path in rows[PROJECT_DRAFT_MAX_FILES:]:
            if path != keep:
                remove.add(path)
        for path in remove:
            with _PROJECT_LOCKS.hold(path):
                path.unlink(missing_ok=True)
                for index in range(1, 3):
                    _project_backup_path(path, index).unlink(missing_ok=True)
        return len(remove)
    except OSError:
        return 0


def save_recovery_draft(draft_id: str | None, payload: dict,
                        _storage_leased: bool = False) -> dict:
    payload = payload if isinstance(payload, dict) else {}
    project = payload.get("project")
    if not isinstance(project, dict):
        raise ValueError("draft project must be an object")
    complexity_errors = validate_project_complexity(project)
    if complexity_errors:
        raise ValueError("; ".join(complexity_errors))
    path = _draft_path(draft_id)
    if not _storage_leased:
        with bridge_storage.active_path_lease(
            f"project-draft:{path.stem}",
            (path, *bridge_storage.referenced_paths_in_value(project)),
        ):
            return save_recovery_draft(
                draft_id, payload, _storage_leased=True
            )
    record = {
        "schema": "vme.recovery-draft",
        "version": 1,
        "draft_id": path.stem,
        "saved_at": _now(),
        "generation": max(0, int(payload.get("generation") or 0)),
        "active_name": str(payload.get("active_name") or "")[:160],
        "base_revision": max(0, int(payload.get("base_revision") or 0)),
        "project": project,
    }
    with _PROJECT_LOCKS.hold(path):
        atomic_write_json(
            path,
            record,
            backup_count=2,
            max_bytes=PROJECT_DRAFT_MAX_BYTES,
        )
        _cleanup_project_temps(path.parent)
    _prune_recovery_drafts(keep=path)
    _persistence_count("draft_writes")
    return {
        "ok": True,
        "stored": True,
        "draft_id": path.stem,
        "generation": record["generation"],
        "saved_at": record["saved_at"],
    }


def load_recovery_draft(draft_id: str | None, *, active_name: str | None = None,
                        find_latest: bool = False) -> dict:
    requested = _draft_path(draft_id)
    candidates = [requested]
    if find_latest:
        try:
            rows, walk = _bounded_immediate_files(PROJECT_DRAFTS_DIR)
            if walk.truncated or walk.errors:
                log.warning("project latest-draft scan incomplete; using requested draft only")
                rows = []
            others = sorted(
                (item for item in rows if item.suffix.casefold() == ".json"),
                key=lambda item: item.stat().st_mtime_ns,
                reverse=True,
            )
            candidates.extend(path for path in others if path != requested)
        except OSError:
            pass
    record = None
    used = None
    path = requested
    wanted_name = str(active_name or "")
    for candidate in candidates:
        with _PROJECT_LOCKS.hold(candidate):
            if not candidate.exists() and not _project_backup_path(candidate, 1).exists():
                continue
            try:
                candidate_record, candidate_used = read_json_recover(
                    candidate,
                    backup_count=2,
                    max_bytes=PROJECT_DRAFT_MAX_BYTES,
                    validator=lambda value: (
                        isinstance(value, dict)
                        and value.get("schema") == "vme.recovery-draft"
                        and isinstance(value.get("project"), dict)
                    ),
                )
            except ValueError:
                continue
        if find_latest and str(candidate_record.get("active_name") or "") != wanted_name:
            continue
        record, used, path = candidate_record, candidate_used, candidate
        break
    if record is None or used is None:
        return {"ok": True, "found": False, "draft_id": requested.stem}
    recovered = Path(used) != path
    if recovered:
        _persistence_count("draft_recoveries")
    return {
        "ok": True,
        "found": True,
        "recovered": recovered,
        "draft_id": path.stem,
        "generation": int(record.get("generation") or 0),
        "active_name": str(record.get("active_name") or ""),
        "base_revision": int(record.get("base_revision") or 0),
        "saved_at": record.get("saved_at"),
        "project": record["project"],
    }


def clear_recovery_draft(draft_id: str | None,
                         through_generation: int | None = None) -> dict:
    path = _draft_path(draft_id)
    threshold = None
    if through_generation is not None:
        threshold = max(0, int(through_generation))
    removed = False
    with _PROJECT_LOCKS.hold(path):
        stored_generation = None
        if threshold is not None:
            try:
                record, _used = read_json_recover(
                    path,
                    backup_count=2,
                    max_bytes=PROJECT_DRAFT_MAX_BYTES,
                    validator=lambda value: (
                        isinstance(value, dict)
                        and value.get("schema") == "vme.recovery-draft"
                        and isinstance(value.get("project"), dict)
                    ),
                )
                stored_generation = max(0, int(record.get("generation") or 0))
            except (OSError, TypeError, ValueError):
                stored_generation = None
            if stored_generation is not None and stored_generation > threshold:
                _persistence_count("draft_clear_retained")
                return {
                    "ok": True,
                    "cleared": False,
                    "retained": True,
                    "draft_id": path.stem,
                    "generation": stored_generation,
                    "through_generation": threshold,
                }
        for candidate in [path, _project_backup_path(path, 1), _project_backup_path(path, 2)]:
            if candidate.exists():
                candidate.unlink(missing_ok=True)
                removed = True
    if removed:
        _persistence_count("draft_clears")
    return {
        "ok": True,
        "cleared": removed,
        "retained": False,
        "draft_id": path.stem,
        "through_generation": threshold,
    }


def _endpoint(spec) -> tuple[dict, str | None]:
    if spec is None:
        return {"type": "cut", "duration": 0.5}, None
    if not isinstance(spec, dict):
        return {"type": "cut", "duration": 0.5}, "endpoint must be an object"
    t = str(spec.get("type", "cut")).lower()
    if t not in bridge_render_contract.ENDPOINT_TRANSITIONS:
        return {"type": "cut", "duration": 0.5}, f"unsupported endpoint transition: {t}"
    raw_duration = spec.get("duration", 0.5)
    try:
        numeric_duration = float(raw_duration)
    except (TypeError, ValueError):
        return {"type": t, "duration": 0.5}, "transition duration must be numeric"
    if not math.isfinite(numeric_duration) or numeric_duration <= 0:
        return {"type": t, "duration": 0.5}, "transition duration must be greater than zero"
    d = _clamp_float(numeric_duration, 0.04, 5.0, 0.5)
    return {"type": t, "duration": d}, None


def _transition(spec) -> tuple[dict, str | None]:
    if spec is None:
        return {"type": "cut", "duration": 0.5}, None
    if not isinstance(spec, dict):
        return {"type": "cut", "duration": 0.5}, "transition must be an object"
    t = str(spec.get("type", "cut")).lower()
    if t not in bridge_render_contract.TRANSITIONS:
        return {"type": "cut", "duration": 0.5}, f"unsupported transition: {t}"
    raw_duration = spec.get("duration", 0.5)
    try:
        numeric_duration = float(raw_duration)
    except (TypeError, ValueError):
        return {"type": t, "duration": 0.5}, "transition duration must be numeric"
    if not math.isfinite(numeric_duration) or numeric_duration <= 0:
        return {"type": t, "duration": 0.5}, "transition duration must be greater than zero"
    d = _clamp_float(numeric_duration, 0.04, 5.0, 0.5)
    return {"type": t, "duration": d}, None


def _normalize_output(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    accel = str(raw.get("acceleration", "auto")).lower()
    if accel not in ("auto", "cpu", "gpu"):
        accel = "auto"
    fit = str(raw.get("fit_mode", "auto")).lower()
    if fit not in ("auto", "letterbox", "fill"):
        fit = "auto"
    return {
        "width": _clamp_int(raw.get("width", 1920), 16, 8192, 1920),
        "height": _clamp_int(raw.get("height", 1080), 16, 8192, 1080),
        "fps": _clamp_int(raw.get("fps", 30), 1, 240, 30),
        "filename": bridge_tools._sanitize_filename(str(raw.get("filename", "") or ""), "video"),
        "fit_mode": fit,
        "acceleration": accel,
        "gpu_index": raw.get("gpu_index", "auto"),
        "threads": _clamp_int(raw.get("threads", 0), 0, max(1, os.cpu_count() or 1), 0),
        "scale_quality": (
            str(raw.get("scale_quality", "auto") or "auto").lower()
            if str(raw.get("scale_quality", "auto") or "auto").lower() in ("auto", "fast", "hq", "ai")
            else "auto"
        ),
        "fps_interpolation": (
            str(raw.get("fps_interpolation", "auto") or "auto").lower()
            if str(raw.get("fps_interpolation", "auto") or "auto").lower() in ("auto", "off", "minterpolate", "rife")
            else "auto"
        ),
        # Retired legacy flag: model installation is an explicit preflight
        # action and can never occur inside render admission/execution.
        "auto_download_models": False,
        "upscale_model": str(raw.get("upscale_model", "realesrgan-x4plus-onnx") or "realesrgan-x4plus-onnx"),
        "rife_model": str(raw.get("rife_model", "rife-fp32-onnx") or "rife-fp32-onnx"),
    }


def _clip_source_path(raw: dict, project_dir: Path | None = None) -> str | None:
    for key in ("path", "source_path", "file"):
        v = raw.get(key)
        if isinstance(v, str) and v.strip():
            return _resolve_project_path(v.strip(), project_dir=project_dir)
    ref = str(raw.get("ref", "") or "")
    if ref:
        return resolve_ref(ref)
    return None


def _normalize_clip_sidecars(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, str] = {}
    for key in ("audio", "srt", "timing"):
        value = str(raw.get(key, "") or "").strip()
        if value:
            out[key] = value[:500]
    return out


def _normalize_media_metadata(raw) -> dict:
    """Retain only portable probe fields and their stat identity."""
    raw = raw if isinstance(raw, dict) else {}
    out = {
        "duration": _clamp_float(raw.get("duration", 0.0), 0.0, 24 * 3600.0, 0.0),
        "width": _clamp_int(raw.get("width", 0), 0, 65536, 0),
        "height": _clamp_int(raw.get("height", 0), 0, 65536, 0),
        "fps": _clamp_float(raw.get("fps", 0.0), 0.0, 1000.0, 0.0),
        "codec": str(raw.get("codec", "") or "")[:64],
        "audio_codec": str(raw.get("audio_codec", "") or "")[:64],
        "has_audio": bool(raw.get("has_audio", False)),
        "media_type": str(raw.get("media_type", "") or "")[:16].lower(),
        "source_size": _clamp_identity_int(raw.get("source_size", 0), 0, 2**63 - 1, 0),
        "source_mtime_ns": str(_clamp_identity_int(
            raw.get("source_mtime_ns", 0), 0, 2**63 - 1, 0
        )),
    }
    required = {"duration", "codec", "media_type", "source_size", "source_mtime_ns"}
    if not all(out.get(key) not in (None, "") for key in required):
        return {}
    return out


def _normalize_clip(raw, idx: int, require_sources: bool,
                    project_dir: Path | None = None) -> tuple[dict | None, list[str]]:
    errors: list[str] = []
    if not isinstance(raw, dict):
        return None, [f"clip[{idx}] must be an object"]
    clip_type = str(raw.get("type", raw.get("media_type", "video")) or "video").lower()
    is_text = clip_type == "text"
    path = _clip_source_path(raw, project_dir=project_dir)
    is_audio = clip_type == "audio" or (bool(path) and Path(path).suffix.lower() in _AUDIO_EXTS)
    is_image = clip_type == "image" or (bool(path) and Path(path).suffix.lower() in _IMAGE_EXTS)
    if require_sources and not path and not is_text:
        errors.append(f"clip[{idx}] needs path/source_path or a live ref")
    if path:
        path_err = bridge_tools._input_path_error(path)
        if require_sources and path_err and not is_text:
            errors.append(f"clip[{idx}] {path_err}: {path}")
        p = Path(path)
        if require_sources and not path_err and not p.is_absolute() and not is_text:
            errors.append(f"clip[{idx}] relative source needs project path/name: {path}")
        if require_sources and not path_err and (not p.exists() or not p.is_file()):
            errors.append(f"clip[{idx}] source not found: {path}")
    # Field name precedence: prefer the unambiguous `in_time`/`out_time`
    # aliases (pass-2 fix for bug #20 — `c.start` collides between
    # in-memory absolute-position semantics and serialized in-time).
    # Fall back to legacy `start`/`end` and even older `in`/`out` so
    # existing project files and bridge integrations keep working.
    # Without this precedence, a caller that emits ONLY the new names
    # (JSON editor, external tooling) silently lands on `end=None`
    # → full source duration on render. That's bug #23.
    raw_start = raw.get("in_time")
    if raw_start in (None, ""):
        raw_start = raw.get("start", raw.get("in", 0.0))
    start = _clamp_float(raw_start, 0.0, 24 * 3600.0, 0.0)
    end_raw = raw.get("out_time")
    if end_raw in (None, ""):
        end_raw = raw.get("end", raw.get("out", None))
    if is_text and end_raw in (None, ""):
        end_raw = raw.get("duration", 4.0)
    if is_image and end_raw in (None, ""):
        end_raw = raw.get("duration", 4.0)
    end = None if end_raw in (None, "") else _clamp_float(end_raw, 0.0, 24 * 3600.0, start + 0.1)
    if end is not None and end <= start + 0.001:
        errors.append(f"clip[{idx}] end must be greater than start")
    duration = (end - start) if end is not None and end > start else None
    intro, err = _endpoint(raw.get("intro", raw.get("fade_in")))
    if err:
        errors.append(f"clip[{idx}] {err}")
    outro, err = _endpoint(raw.get("outro", raw.get("fade_out")))
    if err:
        errors.append(f"clip[{idx}] {err}")
    # Timeline position. `timeline_start` is the canonical newer name and
    # `start_at` the legacy alias; prefer timeline_start so the backend matches
    # the frontend loader (these were resolved in OPPOSITE order — bug M23).
    # Record when NEITHER was supplied so normalize_project can lay legacy
    # start/end-as-position clips out contiguously instead of stacking on 0.
    pos_raw = raw.get("timeline_start", raw.get("start_at", None))
    has_explicit_pos = pos_raw not in (None, "")
    start_at = _clamp_float(pos_raw if has_explicit_pos else 0.0, 0.0, 24 * 3600.0, 0.0)
    clip = {
        "type": "text" if is_text else ("audio" if is_audio else ("image" if is_image else "video")),
        "path": path or "",
        "ref": str(raw.get("ref", "") or ""),
        "filename": str(raw.get("filename", "") or (Path(path).name if path else "")),
        "start": start,
        "end": end,
        "gap_before": _clamp_float(raw.get("gap_before", 0.0), 0.0, 24 * 3600.0, 0.0),
        "start_at": start_at,
        "track": _clamp_int(raw.get("track", 0), 0, 200, 0),
        "volume": _clamp_float(raw.get("volume", 1.0), 0.0, 4.0, 1.0),
        "muted": bool(raw.get("muted", False)),
        "track_volume": _clamp_float(raw.get("track_volume", 1.0), 0.0, 4.0, 1.0),
        "track_muted": bool(raw.get("track_muted", False)),
        "track_opacity": _clamp_float(raw.get("track_opacity", raw.get("opacity", 1.0)), 0.0, 1.0, 1.0),
        "blend_mode": _blend_mode(raw.get("blend_mode", "normal")),
        "track_locked": bool(raw.get("track_locked", False)),
        "normalize_audio": bool(raw.get("normalize_audio", False)),
        "normalize_target": _clamp_float(raw.get("normalize_target", -16.0), -24.0, -8.0, -16.0),
        "audio_quality": str(raw.get("audio_quality", "neutral") or "neutral"),
        "effects": _normalize_effects(raw.get("effects", raw.get("style_effects", []))),
        "track_effects": _normalize_effects(raw.get("track_effects", [])),
        "beat_reactors": _normalize_beat_reactors(raw.get("beat_reactors", []), max_items=8),
        "volume_keyframes": _normalize_keyframes(
            raw.get("volume_keyframes", raw.get("volumeKeyframes", [])),
            0.0, 4.0, 1.0, duration),
        "intro": intro,
        "outro": outro,
    }
    raw_id = str(raw.get("id", "") or "").strip()
    clip["id"] = raw_id[:96] if raw_id else f"legacy-clip-{idx + 1}"
    source = str(raw.get("source", "") or "").strip()
    if source:
        clip["source"] = source[:64]
    source_clip_id = str(raw.get("source_clip_id", raw.get("sourceClipId", "")) or "").strip()
    if source_clip_id:
        clip["source_clip_id"] = source_clip_id[:96]
    if bool(raw.get("generated")) or source == "tts":
        clip["generated"] = True
    sidecars = _normalize_clip_sidecars(raw.get("sidecars"))
    if sidecars:
        clip["sidecars"] = sidecars
    media_metadata = _normalize_media_metadata(
        raw.get("media_metadata", raw.get("mediaMetadata"))
    )
    if media_metadata and not is_text:
        clip["media_metadata"] = media_metadata
    if is_text:
        text = str(raw.get("text", "") or "")
        clip["text"] = text[:4000]
        if raw.get("subtitle_index") not in (None, ""):
            clip["subtitle_index"] = _clamp_int(raw.get("subtitle_index"), 0, 100000, 0)
        style = raw.get("text_style") if isinstance(raw.get("text_style"), dict) else {}
        clip["text_style"] = _normalize_text_style(style)
        clip["filename"] = str(raw.get("filename", "") or "Text")
        clip["path"] = ""
        clip["ref"] = ""
        clip["muted"] = True
        clip["volume"] = 0.0
    transform_raw = raw.get(bridge_anim.TRANSFORM_JSON_FIELD, None)
    if transform_raw is not None and not is_audio:
        clip[bridge_anim.TRANSFORM_JSON_FIELD] = bridge_anim.normalize_transform(transform_raw)
    keyframes_raw = raw.get(bridge_anim.KEYFRAMES_JSON_FIELD, raw.get("keyFrames", None))
    if keyframes_raw is not None:
        clip[bridge_anim.KEYFRAMES_JSON_FIELD] = _normalize_visual_keyframes(
            keyframes_raw, duration, errors, f"clip[{idx}]"
        )
    # Transient hint for normalize_project's contiguous-position pass (M27);
    # popped there so it never reaches the serialized project.
    clip["_no_explicit_pos"] = not has_explicit_pos
    return clip, errors


def _blend_mode(v) -> str:
    mode = str(v or "normal").lower()
    return mode if mode in ("normal", "multiply", "screen", "overlay", "darken", "lighten") else "normal"


def _normalize_effects(raw) -> list[dict]:
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw[:16]:
        if not isinstance(item, dict):
            continue
        etype = str(item.get("type", item.get("effect", "none")) or "none").lower()
        if etype not in _EFFECT_TYPES or etype == "none":
            continue
        effect = {
            "type": etype,
            "enabled": bool(item.get("enabled", True)),
            "strength": _clamp_float(item.get("strength", item.get("amount", 1.0)), 0.0, 2.0, 1.0),
            "rate": _clamp_float(item.get("rate", 6.0), 0.5, 30.0, 6.0),
            "color": _hex_color(item.get("color", "#00ff00"), "#00ff00"),
            "similarity": _clamp_float(item.get("similarity", 0.25), 0.01, 1.0, 0.25),
            "blend": _clamp_float(item.get("blend", 0.05), 0.0, 1.0, 0.05),
        }
        effect_id = bridge_anim.normalize_effect_id(
            item.get("effect_id", item.get("effectId", item.get("id", "")))
        )
        if effect_id:
            effect["id"] = effect_id
            effect["effect_id"] = effect_id
        for key, (lo, hi, default) in _EFFECT_PARAM_SPECS.get(etype, {}).items():
            if key in item:
                effect[key] = _clamp_float(item.get(key, default), lo, hi, default)
        for key, (allowed, default) in _EFFECT_SELECT_PARAM_SPECS.get(etype, {}).items():
            if key in item:
                value = str(item.get(key, default) or default).lower()
                effect[key] = value if value in allowed else default
        for key, default in _EFFECT_COLOR_PARAM_SPECS.get(etype, {}).items():
            if key in item:
                effect[key] = _hex_color(item.get(key, default), default)
        out.append(effect)
    return out


def _normalize_time_signature(raw) -> list[int]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        num, den = raw[0], raw[1]
    else:
        num, den = 4, 4
    return [
        _clamp_int(num, 1, 32, 4),
        _clamp_int(den, 1, 32, 4),
    ]


def _normalize_beat_analysis(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    algorithm = str(raw.get("algorithm", "onset_energy_v1") or "onset_energy_v1").lower()
    if algorithm not in _BEAT_ALGORITHMS:
        algorithm = "onset_energy_v1"
    focus = str(raw.get("frequency_focus", raw.get("focus", "full")) or "full").lower()
    if focus not in _BEAT_FREQUENCY_FOCUS:
        focus = "full"
    return {
        "algorithm": algorithm,
        "sensitivity": _clamp_float(raw.get("sensitivity", 0.65), 0.0, 1.0, 0.65),
        "min_interval": _clamp_float(raw.get("min_interval", 0.18), 0.05, 2.0, 0.18),
        "frequency_focus": focus,
    }


def _normalize_beat_source(raw, idx: int, used: set[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    mode = str(raw.get("mode", "manual_bpm") or "manual_bpm").lower()
    if mode not in _BEAT_SOURCE_MODES:
        mode = "manual_bpm"
    analysis = raw.get("analysis") if isinstance(raw.get("analysis"), dict) else {}
    if mode == "manual_bpm":
        analysis = dict(analysis, algorithm="manual_grid_v1")
    return {
        "id": _safe_id("beat_src", raw.get("id"), idx, used),
        "mode": mode,
        "audio_clip_id": str(raw.get("audio_clip_id", raw.get("clip_id", "")) or "")[:96],
        "audio_track": _clamp_int(raw.get("audio_track", raw.get("track", 0)), 0, 200, 0),
        "bpm": _clamp_float(raw.get("bpm", raw.get("tempo", 120.0)), 20.0, 320.0, 120.0),
        "offset": _clamp_float(raw.get("offset", 0.0), -3600.0, 24 * 3600.0, 0.0),
        "time_signature": _normalize_time_signature(raw.get("time_signature")),
        "duration": _clamp_float(raw.get("duration", 0.0), 0.0, 24 * 3600.0, 0.0),
        "analysis": _normalize_beat_analysis(analysis),
    }


def _normalize_beat_sources(raw, max_items: int = 16) -> list[dict]:
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    used: set[str] = set()
    out: list[dict] = []
    for idx, item in enumerate(raw[:max_items]):
        source = _normalize_beat_source(item, idx, used)
        if source is not None:
            out.append(source)
    return out


def _normalize_beat_triggers(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    beat_filter = str(raw.get("beat_filter", raw.get("filter", "all")) or "all").lower()
    if beat_filter not in _BEAT_FILTERS:
        beat_filter = "all"
    division = str(raw.get("division", "beat") or "beat").lower()
    if division not in _BEAT_DIVISIONS:
        division = "beat"
    return {
        "beat_filter": beat_filter,
        "division": division,
        "phase_offset": _clamp_float(raw.get("phase_offset", raw.get("offset", 0.0)), -8.0, 8.0, 0.0),
        "min_strength": _clamp_float(raw.get("min_strength", 0.0), 0.0, 1.0, 0.0),
    }


def _normalize_beat_response(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "attack": _clamp_float(raw.get("attack", 0.025), 0.0, 2.0, 0.025),
        "release": _clamp_float(raw.get("release", 0.18), 0.0, 5.0, 0.18),
        "smooth": _clamp_float(raw.get("smooth", 0.2), 0.0, 1.0, 0.2),
        "intensity": _clamp_float(raw.get("intensity", 1.0), 0.0, 2.0, 1.0),
        "randomness": _clamp_float(raw.get("randomness", 0.0), 0.0, 1.0, 0.0),
    }


def _normalize_beat_targets(raw) -> list[dict]:
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw[:_MAX_BEAT_TARGETS]:
        if not isinstance(item, dict):
            continue
        prop = str(item.get("property", item.get("target", "")) or "").strip().lower()
        if prop not in _BEAT_TARGET_PROPERTIES:
            continue
        defaults = _beat_target_defaults(prop)
        bound_lo = _clamp_float(defaults.get("bound_min", 0.0), -128.0, 128.0, 0.0)
        bound_hi = _clamp_float(defaults.get("bound_max", 2.0), -128.0, 128.0, 2.0)
        if bound_lo > bound_hi:
            bound_lo, bound_hi = bound_hi, bound_lo
        default_min = _clamp_float(defaults.get("min", bound_lo), bound_lo, bound_hi, bound_lo)
        default_max = _clamp_float(defaults.get("max", bound_hi), bound_lo, bound_hi, bound_hi)
        default_base = _clamp_float(defaults.get("base", 0.0), bound_lo, bound_hi, 0.0)
        default_amount = _clamp_float(defaults.get("amount", 0.0), -max(abs(bound_lo), abs(bound_hi), 1.0), max(abs(bound_lo), abs(bound_hi), 1.0), 0.0)
        amount_span = max(abs(bound_lo), abs(bound_hi), 1.0)
        lo = _clamp_float(item.get("min", default_min), bound_lo, bound_hi, default_min)
        hi = _clamp_float(item.get("max", default_max), bound_lo, bound_hi, default_max)
        if lo > hi:
            lo, hi = hi, lo
        mix_mode = str(item.get("mix_mode", defaults.get("mix_mode", "override")) or "override").lower()
        if mix_mode in {"relative", "additive", "sum"}:
            mix_mode = "add"
        if mix_mode in {"mult", "scale"}:
            mix_mode = "multiply"
        if mix_mode not in _BEAT_TARGET_MIX_MODES:
            mix_mode = str(defaults.get("mix_mode", "override") or "override").lower()
        if mix_mode not in _BEAT_TARGET_MIX_MODES:
            mix_mode = "override"
        out.append({
            "property": prop,
            "base": _clamp_float(item.get("base", default_base), bound_lo, bound_hi, default_base),
            "amount": _clamp_float(item.get("amount", item.get("strength", default_amount)), -amount_span, amount_span, default_amount),
            "min": lo,
            "max": hi,
            "mix_mode": mix_mode,
        })
    return out


def _normalize_beat_reactor(raw, idx: int, used: set[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    scope = str(raw.get("scope", "track") or "track").lower()
    if scope not in _BEAT_SCOPES:
        scope = "track"
    mix_mode = str(
        raw.get("mix_mode", raw.get("stack_mode", raw.get("inheritance", "stack"))) or "stack"
    ).lower()
    if mix_mode in {"override", "replace", "replace_track"}:
        mix_mode = "override_track"
    if mix_mode not in _BEAT_MIX_MODES:
        mix_mode = "stack"
    return {
        "id": _safe_id("reactor", raw.get("id"), idx, used),
        "enabled": bool(raw.get("enabled", True)),
        "source_id": str(raw.get("source_id", raw.get("source", "")) or "")[:96],
        "scope": scope,
        "mix_mode": mix_mode,
        "target_track": _clamp_int(raw.get("target_track", raw.get("track", 0)), 0, 200, 0),
        "target_clip_id": str(raw.get("target_clip_id", raw.get("clip_id", "")) or "")[:96],
        "preset": str(raw.get("preset", "") or "")[:64],
        "triggers": _normalize_beat_triggers(raw.get("triggers", {})),
        "response": _normalize_beat_response(raw.get("response", {})),
        "targets": _normalize_beat_targets(raw.get("targets", [])),
    }


def _normalize_beat_reactors(raw, max_items: int = 64) -> list[dict]:
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    used: set[str] = set()
    out: list[dict] = []
    for idx, item in enumerate(raw[:max_items]):
        reactor = _normalize_beat_reactor(item, idx, used)
        if reactor is not None:
            out.append(reactor)
    return out


def _hex_color(v: str, default: str) -> str:
    s = str(v or "").strip()
    return s if re.match(r"^#[0-9A-Fa-f]{6}$", s) else default


def _normalize_background(raw, errors: list[str] | None = None, prefix: str = "timeline.background") -> dict:
    raw = raw if isinstance(raw, dict) else {}
    raw_patterns = raw.get("patterns") if isinstance(raw.get("patterns"), list) else []
    first_pattern = raw_patterns[0] if raw_patterns and isinstance(raw_patterns[0], dict) else {}
    pattern = str(raw.get("pattern", raw.get("style", first_pattern.get("type", "none"))) or "none").lower()
    if pattern not in _BACKGROUND_PATTERNS:
        pattern = "none"
    animation = str(raw.get("animation", raw.get("motion", "none")) or "none").lower()
    if animation not in _BACKGROUND_ANIMATIONS:
        animation = "none"
    pattern_opacity = raw.get("pattern_opacity", raw.get("patternOpacity", first_pattern.get("opacity", 0.2)))
    bg = {
        "color": _hex_color(raw.get("color", "#000000"), "#000000"),
        "opacity": _clamp_float(raw.get("opacity", 0.0), 0.0, 1.0, 0.0),
        "pattern": pattern,
        "pattern_opacity": _clamp_float(pattern_opacity, 0.0, 1.0, 0.2),
        "grain": _clamp_float(raw.get("grain", 0.0), 0.0, 1.0, 0.0),
        "animation": animation,
        "speed": _clamp_float(raw.get("speed", 0.35), 0.05, 2.0, 0.35),
    }
    raw_keyframes = raw.get(bridge_anim.KEYFRAMES_JSON_FIELD, raw.get("keyFrames", None))
    keyframes = bridge_anim.normalize_keyframe_groups(
        raw_keyframes,
        duration=None,
        errors=errors,
        prefix=prefix,
    )
    background_props = set(bridge_anim.BACKGROUND_KEYFRAME_TARGET_DEFAULTS)
    if errors is not None:
        for group in keyframes:
            prop = str(group.get("property", "") or "") if isinstance(group, dict) else ""
            if prop and prop not in background_props:
                errors.append(f"{prefix} keyframes unsupported background property: {prop}")
    keyframes = [
        group for group in keyframes
        if isinstance(group, dict) and str(group.get("property", "") or "") in background_props
    ]
    if keyframes:
        bg[bridge_anim.KEYFRAMES_JSON_FIELD] = keyframes
    bg["patterns"] = [] if pattern == "none" else [{
        "type": pattern,
        "opacity": bg["pattern_opacity"],
    }]
    return bg


_TEXT_FONTS = {
    "arial": "Arial",
    "segoe ui": "Segoe UI",
    "calibri": "Calibri",
    "times new roman": "Times New Roman",
    "georgia": "Georgia",
    "verdana": "Verdana",
    "tahoma": "Tahoma",
    "trebuchet ms": "Trebuchet MS",
    "courier new": "Courier New",
    "impact": "Impact",
}


def _normalize_font_family(v) -> str:
    return _TEXT_FONTS.get(str(v or "Arial").strip().lower(), "Arial")


def _normalize_text_style(raw: dict) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    align = str(raw.get("align", "center") or "center").lower()
    valign = str(raw.get("valign", "middle") or "middle").lower()
    return {
        "font_family": _normalize_font_family(raw.get("font_family", "Arial")),
        "font_size": _clamp_int(raw.get("font_size", 72), 12, 240, 72),
        "color": _hex_color(raw.get("color", "#ffffff"), "#ffffff"),
        "box": bool(raw.get("box", True)),
        "box_color": _hex_color(raw.get("box_color", "#000000"), "#000000"),
        "box_opacity": _clamp_float(raw.get("box_opacity", 0.35), 0.0, 1.0, 0.35),
        "align": align if align in ("left", "center", "right") else "center",
        "valign": valign if valign in ("top", "middle", "bottom") else "middle",
        "stroke": bool(raw.get("stroke", False)),
        "stroke_color": _hex_color(raw.get("stroke_color", "#000000"), "#000000"),
        "stroke_width": _clamp_int(raw.get("stroke_width", 2), 1, 16, 2),
        "shadow": bool(raw.get("shadow", False)),
    }


def _normalize_keyframes(raw, value_min: float, value_max: float, default_value: float,
                         duration: float | None = None) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw[:64]:
        if isinstance(item, dict):
            t_raw = item.get("time", item.get("t", item.get("at", 0.0)))
            v_raw = item.get("value", item.get("v", default_value))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            t_raw, v_raw = item[0], item[1]
        else:
            continue
        upper_t = duration if duration is not None and duration > 0 else 24 * 3600.0
        t = _clamp_float(t_raw, 0.0, upper_t, 0.0)
        v = _clamp_float(v_raw, value_min, value_max, default_value)
        out.append({"time": round(t, 3), "value": round(v, 4)})
    out.sort(key=lambda k: (k["time"], k["value"]))
    deduped: list[dict] = []
    for k in out:
        if deduped and abs(deduped[-1]["time"] - k["time"]) <= 0.001:
            deduped[-1] = k
        else:
            deduped.append(k)
    return deduped


def _normalize_visual_keyframes(raw, duration: float | None,
                                errors: list[str], prefix: str) -> list[dict]:
    """Normalize visual/effect keyframes through the shared animation core."""
    return bridge_anim.normalize_keyframe_groups(
        raw,
        duration=duration,
        errors=errors,
        prefix=prefix,
    )


def _normalize_track(raw, idx: int) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    track = _clamp_int(raw.get("track", idx), 0, 200, idx)
    ttype = str(raw.get("type", "video") or "video").lower()
    if ttype not in ("text", "audio", "video"):
        ttype = "video"
    return {
        "track": track,
        "type": ttype,
        "name": str(raw.get("name", "") or "")[:48],
        "volume": _clamp_float(raw.get("volume", 1.0), 0.0, 4.0, 1.0),
        "muted": bool(raw.get("muted", False)),
        "solo": bool(raw.get("solo", False)),
        "normalize": bool(raw.get("normalize", False)),
        "normalize_target": _clamp_float(raw.get("normalize_target", -16.0), -24.0, -8.0, -16.0),
        "quality": str(raw.get("quality", "neutral") or "neutral"),
        "opacity": _clamp_float(raw.get("opacity", 1.0), 0.0, 1.0, 1.0),
        "blend_mode": _blend_mode(raw.get("blend_mode", "normal")),
        "effects": _normalize_effects(raw.get("effects", [])),
        "beat_reactors": _normalize_beat_reactors(raw.get("beat_reactors", []), max_items=8),
        "locked": bool(raw.get("locked", False)),
        "collapsed": bool(raw.get("collapsed", False)),
    }


def _duration_for_validation(c: dict) -> float | None:
    if c.get("end") is None:
        return None
    return max(0.0, float(c["end"]) - float(c.get("start", 0.0)))


def _validate_timeline_layout(clips: list[dict], tracks: list[dict]) -> list[str]:
    """Validate layout invariants the UI normally preserves while editing."""
    errors: list[str] = []
    has_text_layer = (
        any(c.get("type") == "text" for c in clips)
        or any(int(t.get("track", -1)) == 0 and t.get("type") == "text" for t in tracks)
    )
    if has_text_layer:
        for i, c in enumerate(clips):
            track = int(c.get("track", 0))
            if c.get("type") == "text" and track != 0:
                errors.append(f"clip[{i}] text clips must be on track 0")
            if c.get("type") != "text" and track == 0:
                errors.append("track 0 is reserved for the text layer when text clips exist")
        for t in tracks:
            track = int(t.get("track", 0))
            if track == 0 and t.get("type") != "text":
                errors.append("track 0 must be type text when text clips exist")
            if t.get("type") == "text" and track != 0:
                errors.append(f"track[{track}] text layer must be track 0")

    track_map = {int(t.get("track", 0)): t for t in tracks}
    for i, c in enumerate(clips):
        layer = track_map.get(int(c.get("track", 0)))
        if not layer:
            continue
        ctype = c.get("type", "video")
        ltype = layer.get("type", "video")
        if ctype == "audio" and ltype != "audio":
            errors.append(f"clip[{i}] audio clips must be on an audio track")
        if ctype in ("video", "image") and ltype == "audio":
            errors.append(f"clip[{i}] visual clips cannot be on an audio track")

    by_track: dict[int, list[tuple[float, float, int]]] = {}
    for i, c in enumerate(clips):
        dur = _duration_for_validation(c)
        if dur is None:
            continue
        start = float(c.get("start_at", 0.0))
        end = start + dur
        by_track.setdefault(int(c.get("track", 0)), []).append((start, end, i))

    for track, spans in by_track.items():
        # Track 0 is the composited text layer. Concurrent captions, titles,
        # watermarks, and credits are legitimate and the renderer applies
        # each drawtext layer independently. Media tracks still prohibit
        # overlap so edit-boundary and transition semantics remain unambiguous.
        if track == 0 and all(clips[idx].get("type") == "text" for _, _, idx in spans):
            continue
        spans.sort(key=lambda item: (item[0], item[1], item[2]))
        active_end = -math.inf
        active_idx = -1
        for start, end, idx in spans:
            if start < active_end - 0.001:
                errors.append(f"clip[{idx}] overlaps clip[{active_idx}] on track {track}")
            if end > active_end:
                active_end = end
                active_idx = idx
    return errors


def normalize_project(raw: dict, allow_empty: bool = True,
                      require_sources: bool = True,
                      project_dir: Path | None = None) -> tuple[dict, list[str]]:
    errors: list[str] = []
    raw = raw if isinstance(raw, dict) else {}
    complexity_errors = validate_project_complexity(raw)
    if complexity_errors:
        return empty_project(), complexity_errors
    if "project" in raw and isinstance(raw["project"], dict):
        raw = raw["project"]
    # Schema version awareness (audit M9). Only v1 ships, so there's no
    # migration table yet — but read the incoming version and surface a
    # mismatch instead of silently stamping v1 and down-coercing. When
    # PROJECT_VERSION is bumped, branch here to run per-version migrations.
    incoming_version = raw.get("version")
    try:
        incoming_version = int(incoming_version) if incoming_version is not None else None
    except (TypeError, ValueError):
        incoming_version = None
    if incoming_version is not None and incoming_version != PROJECT_VERSION:
        log.warning("project schema version %s != current v%s — fields outside "
                    "the v%s shape will be coerced/dropped on normalize",
                    incoming_version, PROJECT_VERSION, PROJECT_VERSION)
    timeline = raw.get("timeline") if isinstance(raw.get("timeline"), dict) else raw
    incoming_render_contract = (
        timeline.get("render_contract") if isinstance(timeline, dict) else None
    )
    if incoming_render_contract not in (None, "", bridge_render_contract.CONTRACT_ID):
        errors.append(
            f"unsupported timeline render_contract '{incoming_render_contract}'; "
            f"expected {bridge_render_contract.CONTRACT_ID}"
        )
    clips_raw = timeline.get("clips", []) if isinstance(timeline, dict) else []
    if not isinstance(clips_raw, list):
        clips_raw = []
        errors.append("timeline.clips must be a list")
    if not clips_raw and not allow_empty:
        errors.append("timeline has no clips")

    clips: list[dict] = []
    for i, raw_clip in enumerate(clips_raw):
        clip, clip_errors = _normalize_clip(
            raw_clip, i, require_sources, project_dir=project_dir)
        errors.extend(clip_errors)
        if clip is not None:
            clips.append(clip)

    # M27: clips that arrived without an explicit timeline position (legacy
    # start/end-as-position files, or naive API bodies) would all default to
    # start_at=0 and trip spurious same-track overlap errors that block
    # save/render. Lay those out contiguously per track (honoring gap_before)
    # instead of stacking on 0. Clips that DID carry a position keep it; the
    # per-track cursor still advances past them so a mix never overlaps.
    # App-saved projects always carry a position, so this is a no-op for them.
    track_cursor: dict[int, float] = {}
    for clip in clips:
        track_id = int(clip.get("track", 0))
        cur = track_cursor.get(track_id, 0.0)
        if clip.pop("_no_explicit_pos", False):
            gap = _clamp_float(clip.get("gap_before", 0.0), 0.0, 24 * 3600.0, 0.0)
            clip["start_at"] = round(cur + gap, 6)
        dur = _duration_for_validation(clip)
        clip_end = clip["start_at"] + (dur if dur is not None else 0.0)
        track_cursor[track_id] = max(cur, clip_end)

    trans_raw = timeline.get("transitions", []) if isinstance(timeline, dict) else []
    if not isinstance(trans_raw, list):
        trans_raw = []
        errors.append("timeline.transitions must be a list")
    transitions: list[dict] = []
    for i in range(max(0, len(clips) - 1)):
        t, err = _transition(trans_raw[i] if i < len(trans_raw) else {"type": "cut", "duration": 0.5})
        if err:
            errors.append(f"transition[{i}] {err}")
        transitions.append(t)

    pair_raw = timeline.get("transition_pairs") if isinstance(timeline, dict) else None
    if pair_raw is not None and not isinstance(pair_raw, list):
        pair_raw = []
        errors.append("timeline.transition_pairs must be a list")
    normalized_pair_input: list[dict] | None = None
    if isinstance(pair_raw, list):
        normalized_pair_input = []
        for pair_index, raw_pair in enumerate(pair_raw):
            if not isinstance(raw_pair, dict):
                errors.append(f"transition_pair[{pair_index}] must be an object")
                continue
            t, err = _transition(raw_pair)
            if err:
                errors.append(f"transition_pair[{pair_index}] {err}")
            normalized_pair_input.append({
                "schema": bridge_render_contract.TRANSITION_PAIR_SCHEMA,
                "from_clip_id": str(raw_pair.get("from_clip_id", raw_pair.get("from", "")) or "")[:96],
                "to_clip_id": str(raw_pair.get("to_clip_id", raw_pair.get("to", "")) or "")[:96],
                "type": t["type"],
                "duration": raw_pair.get("duration", t["duration"]),
            })
    tracks_raw = timeline.get("tracks", []) if isinstance(timeline, dict) else []
    if not isinstance(tracks_raw, list):
        tracks_raw = []
        errors.append("timeline.tracks must be a list")
    tracks = [_normalize_track(t, i) for i, t in enumerate(tracks_raw)]
    timeline_beat_sources = _normalize_beat_sources(
        timeline.get("beat_sources", []), max_items=16
    )
    timeline_beat_reactors = _normalize_beat_reactors(
        timeline.get("beat_reactors", []), max_items=64
    )
    track_map = {int(t["track"]): t for t in tracks}
    audio_solo = {int(t["track"]) for t in tracks if t.get("type") == "audio" and t.get("solo")}
    visual_solo = {int(t["track"]) for t in tracks if t.get("type") != "audio" and t.get("solo")}
    for clip in clips:
        track_id = int(clip.get("track", 0))
        layer = track_map.get(track_id)
        if not layer:
            continue
        clip["track_volume"] = layer["volume"]
        clip["track_muted"] = layer["muted"]
        if audio_solo and (layer.get("type") != "audio" or track_id not in audio_solo):
            clip["track_muted"] = True
        elif clip.get("type") != "audio" and layer.get("type") != "audio" and visual_solo and track_id not in visual_solo:
            clip["track_muted"] = True
        clip["normalize_audio"] = layer["normalize"]
        clip["normalize_target"] = layer["normalize_target"]
        clip["audio_quality"] = layer["quality"]
        clip["track_opacity"] = layer["opacity"]
        clip["track_effects"] = copy.deepcopy(layer.get("effects", []))
        if clip.get("type") != "audio" and visual_solo and track_id not in visual_solo:
            clip["track_opacity"] = 0.0
        clip["blend_mode"] = layer["blend_mode"]
        clip["track_locked"] = layer["locked"]

    # Validate transition compatibility against the exact normalized state
    # that render will receive.  In particular, track effects/opacities and
    # scoped beat reactors must be visible here; otherwise save can accept a
    # pair that the render preflight later rejects (or reject an unrelated
    # reactor assigned to another track/clip).
    planning_clips = [dict(clip) for clip in clips]
    shared_sources = copy.deepcopy(timeline_beat_sources)
    shared_timeline_reactors = copy.deepcopy(timeline_beat_reactors)
    track_reactors = {
        track_id: copy.deepcopy(layer.get("beat_reactors", []))
        for track_id, layer in track_map.items()
        if layer.get("beat_reactors")
    }
    for planning_clip in planning_clips:
        if shared_sources:
            planning_clip["beat_sources"] = shared_sources
        if shared_timeline_reactors:
            planning_clip["timeline_beat_reactors"] = shared_timeline_reactors
        scoped_track_reactors = track_reactors.get(int(planning_clip.get("track", 0) or 0))
        if scoped_track_reactors:
            planning_clip["track_beat_reactors"] = scoped_track_reactors
    transition_plan = bridge_render_contract.plan_transitions(
        planning_clips,
        transition_pairs=normalized_pair_input,
        legacy_transitions=transitions,
        defer_unknown_durations=True,
    )
    errors.extend(transition_plan["errors"])
    transition_pairs = [
        {
            "schema": bridge_render_contract.TRANSITION_PAIR_SCHEMA,
            "from_clip_id": item["from_clip_id"],
            "to_clip_id": item["to_clip_id"],
            "type": item["type"],
            "duration": item["requested_duration"],
        }
        for item in transition_plan["transitions"]
    ]
    errors.extend(_validate_timeline_layout(clips, tracks))
    intro, err = _endpoint(timeline.get("intro") if isinstance(timeline, dict) else None)
    if err:
        errors.append(f"timeline intro {err}")
    outro, err = _endpoint(timeline.get("outro") if isinstance(timeline, dict) else None)
    if err:
        errors.append(f"timeline outro {err}")

    project = {
        "schema": PROJECT_SCHEMA,
        "version": PROJECT_VERSION,
        "revision": _clamp_int(raw.get("revision", 0), 0, 2**31 - 1, 0),
        "updated_at": _now(),
        "name": str(raw.get("name", "") or ""),
        "output": _normalize_output(raw.get("output", {})),
        "tts": bridge_tts_settings.normalize_project_tts(raw.get("tts")),
        "ai": bridge_llm_settings.normalize_project_ai_v2(raw.get("ai")),
        "timeline": {
            "clips": clips,
            "transitions": transitions,
            "transition_pairs": transition_pairs,
            "render_contract": bridge_render_contract.CONTRACT_ID,
            "tracks": tracks,
            "background": _normalize_background(
                timeline.get("background") if isinstance(timeline, dict) else None,
                errors,
            ),
            "beat_sources": timeline_beat_sources,
            "beat_reactors": timeline_beat_reactors,
            "intro": intro,
            "outro": outro,
        },
    }
    # Make silent field-dropping traceable: normalize rebuilds from a fixed
    # allowlist even though the schema advertises additionalProperties:true,
    # so any unknown top-level key is dropped on the first save. (Audit M9)
    _known_top = set(project.keys()) | {"project", "timeline", "schema", "version"}
    _dropped = [k for k in raw.keys() if k not in _known_top]
    if _dropped:
        log.info("normalize_project dropped %d non-schema top-level field(s): %s",
                 len(_dropped), ", ".join(sorted(_dropped)[:20]))
    return project, errors


def request_to_project(body: dict, allow_empty: bool = True, require_sources: bool = True) -> tuple[dict, list[str]]:
    body = body if isinstance(body, dict) else {}
    project_dir = project_dir_for_locator(
        body.get("project_path") or body.get("path"),
        body.get("name"),
    )
    if isinstance(body.get("project"), dict):
        raw = body["project"]
    elif isinstance(body.get("timeline"), dict) or body.get("schema") == PROJECT_SCHEMA:
        raw = body
    elif isinstance(body.get("clips"), list):
        raw = {
            "schema": PROJECT_SCHEMA,
            "version": PROJECT_VERSION,
            "output": body.get("output", {}),
            "timeline": {
                "clips": body.get("clips", []),
                "transitions": body.get("transitions", []),
                "transition_pairs": body.get("transition_pairs", body.get("transitionPairs")),
                "render_contract": body.get("render_contract", body.get("renderContract")),
                "tracks": body.get("tracks", []),
                "beat_sources": body.get("beat_sources", body.get("beatSources", [])),
                "beat_reactors": body.get("beat_reactors", body.get("beatReactors", [])),
                "intro": body.get("intro"),
                "outro": body.get("outro"),
            },
            "tts": body.get("tts", {}),
            "ai": body.get("ai", {}),
        }
    elif body.get("project_path") or body.get("path") or body.get("name"):
        raw = load_project_file(body.get("project_path") or body.get("path"), body.get("name"))
    else:
        raw = load_project_file()

    if isinstance(body.get("output"), dict):
        raw = copy.deepcopy(raw)
        raw["output"] = dict(raw.get("output") or {}, **body["output"])
    if isinstance(body.get("tts"), dict):
        raw = copy.deepcopy(raw)
        raw["tts"] = body["tts"]
    if isinstance(body.get("ai"), dict):
        raw = copy.deepcopy(raw)
        raw["ai"] = body["ai"]
    return normalize_project(
        raw,
        allow_empty=allow_empty,
        require_sources=require_sources,
        project_dir=project_dir,
    )


def _patch_tokens(path) -> list[str]:
    if not isinstance(path, str) or not path:
        raise ValueError("path must be a non-empty JSON pointer")
    if not path.startswith("/"):
        raise ValueError("path must start with /")
    raw_tokens = path.split("/")[1:]
    if not raw_tokens or len(raw_tokens) > 32:
        raise ValueError("path depth must be between 1 and 32")
    tokens: list[str] = []
    for raw in raw_tokens:
        if raw == "":
            raise ValueError("empty path segments are not supported")
        if re.search(r"~(?![01])", raw):
            raise ValueError("invalid JSON pointer escape")
        token = raw.replace("~1", "/").replace("~0", "~")
        if token in {"__proto__", "prototype", "constructor"}:
            raise ValueError(f"reserved path segment: {token}")
        tokens.append(token)
    return tokens


def _patch_list_index(token: str, length: int, path: str,
                      allow_end: bool = False, allow_append: bool = False) -> int:
    if token == "-":
        if allow_append:
            return length
        raise ValueError(f"{path} cannot use '-' here")
    if not re.match(r"^(0|[1-9]\d*)$", token):
        raise ValueError(f"{path} list index must be a non-negative integer")
    idx = int(token)
    max_idx = length if allow_end else length - 1
    if idx < 0 or idx > max_idx:
        raise IndexError(f"{path} list index out of range")
    return idx


def _patch_parent(root, tokens: list[str], path: str, create_missing: bool = False):
    cur = root
    for pos, token in enumerate(tokens[:-1]):
        if isinstance(cur, dict):
            if token not in cur:
                if not create_missing:
                    raise KeyError(f"{path} parent does not exist")
                next_token = tokens[pos + 1] if pos + 1 < len(tokens) else ""
                cur[token] = [] if next_token == "-" or re.match(r"^(0|[1-9]\d*)$", next_token) else {}
            cur = cur[token]
        elif isinstance(cur, list):
            cur = cur[_patch_list_index(token, len(cur), path)]
        else:
            raise ValueError(f"{path} parent is not a container")
    return cur, tokens[-1]


def _patch_get(root, tokens: list[str], path: str):
    cur = root
    for token in tokens:
        if isinstance(cur, dict):
            if token not in cur:
                raise KeyError(f"{path} does not exist")
            cur = cur[token]
        elif isinstance(cur, list):
            cur = cur[_patch_list_index(token, len(cur), path)]
        else:
            raise ValueError(f"{path} target is not addressable")
    return cur


def _patch_deep_merge(target: dict, value: dict) -> None:
    for key, incoming in value.items():
        if (
            isinstance(incoming, dict)
            and isinstance(target.get(key), dict)
        ):
            _patch_deep_merge(target[key], incoming)
        else:
            target[key] = copy.deepcopy(incoming)


def apply_project_patch(project: dict, operations) -> tuple[dict, list[str], dict]:
    """Apply an atomic JSON-pointer patch batch to a project-shaped dict."""
    if isinstance(operations, dict):
        operations = [operations]
    if not isinstance(operations, list) or not operations:
        return copy.deepcopy(project if isinstance(project, dict) else {}), [
            "patch must be a non-empty operation object or list"
        ], {"applied": [], "operation_count": 0}
    if len(operations) > 200:
        return copy.deepcopy(project if isinstance(project, dict) else {}), [
            "patch may contain at most 200 operations"
        ], {"applied": [], "operation_count": 0}

    original = copy.deepcopy(project if isinstance(project, dict) else {})
    patched = copy.deepcopy(original)
    applied: list[dict] = []
    errors: list[str] = []
    allowed_ops = {"add", "set", "replace", "remove", "merge"}
    for idx, raw_op in enumerate(operations):
        try:
            if not isinstance(raw_op, dict):
                raise ValueError("operation must be an object")
            op = str(raw_op.get("op", "set") or "set").lower()
            if op not in allowed_ops:
                raise ValueError(f"unsupported op: {op}")
            path = str(raw_op.get("path", "") or "")
            tokens = _patch_tokens(path)

            if op == "merge":
                value = raw_op.get("value")
                if not isinstance(value, dict):
                    raise ValueError("merge value must be an object")
                target = _patch_get(patched, tokens, path)
                if not isinstance(target, dict):
                    raise ValueError("merge target must be an object")
                _patch_deep_merge(target, value)
            elif op == "remove":
                parent, token = _patch_parent(patched, tokens, path)
                if isinstance(parent, dict):
                    if token not in parent:
                        raise KeyError(f"{path} does not exist")
                    del parent[token]
                elif isinstance(parent, list):
                    del parent[_patch_list_index(token, len(parent), path)]
                else:
                    raise ValueError("remove parent is not a container")
            elif op == "add":
                parent, token = _patch_parent(patched, tokens, path, create_missing=True)
                value = copy.deepcopy(raw_op.get("value"))
                if isinstance(parent, dict):
                    parent[token] = value
                elif isinstance(parent, list):
                    parent.insert(
                        _patch_list_index(
                            token, len(parent), path,
                            allow_end=True, allow_append=True,
                        ),
                        value,
                    )
                else:
                    raise ValueError("add parent is not a container")
            else:
                parent, token = _patch_parent(patched, tokens, path)
                value = copy.deepcopy(raw_op.get("value"))
                if isinstance(parent, dict):
                    if op == "replace" and token not in parent:
                        raise KeyError(f"{path} does not exist")
                    parent[token] = value
                elif isinstance(parent, list):
                    parent[_patch_list_index(token, len(parent), path)] = value
                else:
                    raise ValueError("set parent is not a container")
            applied.append({"op": op, "path": path})
        except Exception as exc:
            errors.append(f"patch[{idx}] {exc}")
            break
    if errors:
        return original, errors, {"applied": [], "operation_count": 0}
    return patched, [], {"applied": applied, "operation_count": len(applied)}


def _timeline_duration(timeline: dict) -> float:
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    end = 0.0
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        start_at = _clamp_float(clip.get("start_at", clip.get("timeline_start", 0.0)), 0.0, 24 * 3600.0, 0.0)
        trim_start = _clamp_float(clip.get("start", clip.get("in_time", 0.0)), 0.0, 24 * 3600.0, 0.0)
        trim_end = clip.get("end", clip.get("out_time"))
        if trim_end in (None, ""):
            duration = _clamp_float(clip.get("duration", 0.0), 0.0, 24 * 3600.0, 0.0)
        else:
            duration = max(0.0, _clamp_float(trim_end, 0.0, 24 * 3600.0, trim_start) - trim_start)
        end = max(end, start_at + duration)
    return end


def _beat_preset_targets(preset: str) -> list[dict]:
    try:
        import bridge_beats
        targets = bridge_beats.PRESET_TARGETS.get(str(preset or "").lower(), [])
    except Exception:
        targets = []
    return copy.deepcopy(targets)


def _beat_reactor_has_target(reactor: dict, props: set[str]) -> bool:
    if not isinstance(reactor, dict) or not props:
        return False
    targets = reactor.get("targets") if isinstance(reactor.get("targets"), list) else []
    if not targets:
        targets = _beat_preset_targets(str(reactor.get("preset", "") or ""))
    return any(
        isinstance(t, dict)
        and str(t.get("property", t.get("target", "")) or "").lower() in props
        for t in targets
    )


def _beat_source_used(project: dict, source_id: str) -> bool:
    if not source_id:
        return False
    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else {}
    def _used(items) -> bool:
        return any(
            isinstance(r, dict) and str(r.get("source_id", "") or "") == source_id
            for r in (items if isinstance(items, list) else [])
        )
    if _used(timeline.get("beat_reactors")):
        return True
    for track in timeline.get("tracks", []) if isinstance(timeline.get("tracks"), list) else []:
        if isinstance(track, dict) and _used(track.get("beat_reactors")):
            return True
    for clip in timeline.get("clips", []) if isinstance(timeline.get("clips"), list) else []:
        if isinstance(clip, dict) and _used(clip.get("beat_reactors")):
            return True
    return False


def _body_clip_ids(body: dict) -> list[str]:
    raw = body.get("clip_ids", body.get("selected_clip_ids", body.get("target_clip_ids")))
    if raw is None and body.get("target_clip_id") not in (None, ""):
        raw = [body.get("target_clip_id")]
    if raw is None and body.get("clip_id") not in (None, ""):
        raw = [body.get("clip_id")]
    if raw is None and isinstance(body.get("clips"), list):
        raw = body.get("clips")
    if isinstance(raw, (str, int)):
        raw = [raw]
    out: list[str] = []
    seen: set[str] = set()
    if isinstance(raw, list):
        for item in raw[:512]:
            if isinstance(item, dict):
                item = item.get("id", item.get("clip_id", item.get("target_clip_id", "")))
            cid = str(item or "").strip()[:96]
            if cid and cid not in seen:
                seen.add(cid)
                out.append(cid)
    return out


def _apply_action(body: dict) -> str:
    action = str(body.get("action", "") or "").lower()
    if bool(body.get("clear")):
        return "clear"
    return action if action in {"apply", "set", "clear"} else "apply"


def _apply_scope(body: dict) -> str:
    scope = str(body.get("scope", "") or "").lower()
    if scope not in {"project", "track", "clip", "background"}:
        if _body_clip_ids(body):
            scope = "clip"
        elif body.get("track") is not None or body.get("target_track") is not None:
            scope = "track"
        else:
            scope = "clip"
    return scope


def apply_beat_reactors(project: dict, body: dict,
                        project_dir: Path | None = None) -> tuple[dict, list[str], dict]:
    """Apply or clear beat reactors on a normalized project copy.

    This is used by the public API. It intentionally returns a normalized
    project and error list instead of raising on semantic input errors, matching
    the other project mutation endpoints.
    """
    body = body if isinstance(body, dict) else {}
    normalized, errors = normalize_project(
        project,
        allow_empty=True,
        require_sources=bool(body.get("require_sources", False)),
        project_dir=project_dir,
    )
    if errors:
        return normalized, errors, {"applied": 0, "cleared": 0, "affected_clip_ids": []}

    action = _apply_action(body)
    scope = _apply_scope(body)
    replace = bool(body.get("replace", True))
    prune_sources = bool(body.get("prune_sources", True))
    work = copy.deepcopy(normalized)
    timeline = work.setdefault("timeline", {})
    clips = timeline.setdefault("clips", [])
    tracks = timeline.setdefault("tracks", [])
    sources = timeline.setdefault("beat_sources", [])
    if not isinstance(clips, list) or not isinstance(tracks, list) or not isinstance(sources, list):
        return normalized, ["project timeline clips/tracks/beat_sources must be lists"], {
            "applied": 0, "cleared": 0, "affected_clip_ids": [],
        }

    clip_ids = _body_clip_ids(body)
    target_track = _clamp_int(body.get("target_track", body.get("track", 0)), 0, 200, 0)
    reactor_id = str(body.get("reactor_id", body.get("id", "")) or "").strip()[:96]
    affected_ids: list[str] = []
    cleared = 0
    applied = 0
    source_ids_to_prune: set[str] = set()

    def _remove_matching(items: list, item_scope: str, clip_id: str = "") -> int:
        kept = []
        removed = 0
        for reactor in items:
            if not isinstance(reactor, dict):
                kept.append(reactor)
                continue
            same_scope = str(reactor.get("scope", item_scope) or item_scope).lower() == item_scope
            same_id = not reactor_id or str(reactor.get("id", "") or "") == reactor_id
            if item_scope == "track":
                same_target = _clamp_int(reactor.get("target_track", target_track), 0, 200, target_track) == target_track
            elif item_scope == "clip":
                target = str(reactor.get("target_clip_id", "") or "")
                same_target = not target or not clip_id or target == clip_id
            else:
                same_target = True
            if same_scope and same_id and same_target:
                removed += 1
                source_id = str(reactor.get("source_id", "") or "")
                if source_id:
                    source_ids_to_prune.add(source_id)
            else:
                kept.append(reactor)
        items[:] = kept
        return removed

    if action == "clear":
        if scope in {"project", "background"}:
            timeline_reactors = timeline.setdefault("beat_reactors", [])
            if not isinstance(timeline_reactors, list):
                timeline_reactors = []
                timeline["beat_reactors"] = timeline_reactors
            cleared = _remove_matching(timeline_reactors, scope)
        elif scope == "track":
            for track in tracks:
                if not isinstance(track, dict):
                    continue
                if _clamp_int(track.get("track", 0), 0, 200, 0) != target_track:
                    continue
                items = track.setdefault("beat_reactors", [])
                if isinstance(items, list):
                    cleared += _remove_matching(items, "track")
        else:
            wanted = set(clip_ids)
            for clip in clips:
                if not isinstance(clip, dict):
                    continue
                cid = str(clip.get("id", "") or "")
                if wanted and cid not in wanted:
                    continue
                items = clip.setdefault("beat_reactors", [])
                if isinstance(items, list):
                    n = _remove_matching(items, "clip", cid)
                    if n:
                        affected_ids.append(cid)
                        cleared += n
        if prune_sources and source_ids_to_prune:
            sources[:] = [
                s for s in sources
                if not (
                    isinstance(s, dict)
                    and s.get("id") in source_ids_to_prune
                    and not _beat_source_used(work, str(s.get("id") or ""))
                )
            ]
        final, final_errors = normalize_project(work, allow_empty=True, require_sources=False, project_dir=project_dir)
        return final, final_errors, {
            "applied": 0, "cleared": cleared, "affected_clip_ids": affected_ids,
            "scope": scope, "target_track": target_track,
        }

    existing_sources = {
        str(s.get("id", "") or ""): s
        for s in sources
        if isinstance(s, dict) and s.get("id")
    }
    reactor_raw = body.get("reactor") if isinstance(body.get("reactor"), dict) else {}
    source_raw = body.get("source") if isinstance(body.get("source"), dict) else {}
    source_id = str(
        body.get("source_id", reactor_raw.get("source_id", source_raw.get("id", ""))) or ""
    ).strip()[:96]
    source_mode = str(
        body.get("source_mode", body.get("mode", source_raw.get("mode", "manual_bpm"))) or "manual_bpm"
    ).lower()
    if source_mode not in _BEAT_SOURCE_MODES:
        source_mode = "manual_bpm"
    if not source_id:
        if source_raw.get("id"):
            source_id = str(source_raw.get("id"))[:96]
        elif scope == "track":
            source_id = f"beat_src_track_{target_track}_manual"
        elif scope == "clip" and clip_ids:
            source_id = f"beat_src_clip_{clip_ids[0]}_manual"[:96]
        elif scope == "background":
            source_id = "beat_src_background_manual"
        else:
            source_id = "beat_src_project_manual"
    duration = _clamp_float(body.get("duration", _timeline_duration(timeline)), 0.0, 24 * 3600.0, _timeline_duration(timeline))
    source_mode_overridden = bool(source_raw.get("mode") or body.get("source_mode") is not None or body.get("mode") is not None)
    if source_id in existing_sources:
        source = copy.deepcopy(existing_sources[source_id])
        source.update(source_raw)
        source["id"] = source_id
        if source_mode_overridden:
            source["mode"] = source_mode
    elif not source_raw and source_id not in existing_sources and "source_id" in body and not body.get("create_source", False):
        return normalized, [f"source_id not found: {source_id}"], {
            "applied": 0, "cleared": 0, "affected_clip_ids": [],
        }
    else:
        source = dict(source_raw, id=source_id, mode=source_mode)
    if body.get("bpm") is not None or body.get("tempo") is not None:
        source["bpm"] = body.get("bpm", body.get("tempo"))
    if body.get("offset") is not None:
        source["offset"] = body.get("offset")
    if body.get("duration") is not None:
        source["duration"] = body.get("duration")
    else:
        source.setdefault("duration", duration)
    if body.get("time_signature") is not None:
        source["time_signature"] = body.get("time_signature")
    if isinstance(body.get("analysis"), dict):
        source["analysis"] = body["analysis"]
    source.setdefault("bpm", 120.0)
    source.setdefault("offset", 0.0)
    source.setdefault("time_signature", [4, 4])
    normalized_source = _normalize_beat_sources([source], max_items=1)
    if not normalized_source:
        return normalized, ["invalid beat source"], {"applied": 0, "cleared": 0, "affected_clip_ids": []}
    source = normalized_source[0]
    source_id = source["id"]
    source_idx = next((i for i, s in enumerate(sources) if isinstance(s, dict) and s.get("id") == source_id), -1)
    if source_idx >= 0:
        sources[source_idx] = source
    else:
        sources.append(source)

    default_preset = "background_pulse" if scope == "background" else "bass_punch"
    preset = str(body.get("preset", reactor_raw.get("preset", default_preset)) or default_preset)[:64]
    mix_mode = str(body.get("mix_mode", reactor_raw.get("mix_mode", "override_track" if scope == "clip" else "stack")) or "stack").lower()
    if mix_mode in {"override", "replace", "replace_track"}:
        mix_mode = "override_track"
    if mix_mode not in _BEAT_MIX_MODES:
        mix_mode = "stack"
    targets = body.get("targets", reactor_raw.get("targets"))
    if not targets:
        targets = _beat_preset_targets(preset)

    def _reactor_for(item_scope: str, clip_id: str = "", track_num: int = 0) -> dict:
        rid = reactor_id or str(reactor_raw.get("id", "") or "")
        if not rid:
            if item_scope == "clip":
                rid = f"reactor_clip_{clip_id}_{preset}"[:96]
            elif item_scope == "track":
                rid = f"reactor_track_{track_num}_{preset}"[:96]
            elif item_scope == "background":
                rid = f"reactor_background_{preset}"[:96]
            else:
                rid = f"reactor_project_{preset}"[:96]
        return {
            "id": rid,
            "enabled": reactor_raw.get("enabled", body.get("enabled", True)),
            "source_id": source_id,
            "scope": item_scope,
            "mix_mode": mix_mode,
            "target_track": track_num,
            "target_clip_id": clip_id if item_scope == "clip" else "",
            "preset": preset,
            "triggers": body.get("triggers", reactor_raw.get("triggers", {})),
            "response": body.get("response", reactor_raw.get("response", {})),
            "targets": targets,
        }

    if scope in {"project", "background"}:
        timeline_reactors = timeline.setdefault("beat_reactors", [])
        if not isinstance(timeline_reactors, list):
            timeline_reactors = []
            timeline["beat_reactors"] = timeline_reactors
        if replace:
            _remove_matching(timeline_reactors, scope)
        timeline_reactors.append(_reactor_for(scope, "", 0))
        applied = 1
    elif scope == "track":
        track_obj = None
        for item in tracks:
            if isinstance(item, dict) and _clamp_int(item.get("track", 0), 0, 200, 0) == target_track:
                track_obj = item
                break
        if track_obj is None:
            track_obj = {"track": target_track, "type": "video"}
            tracks.append(track_obj)
        items = track_obj.setdefault("beat_reactors", [])
        if not isinstance(items, list):
            items = []
            track_obj["beat_reactors"] = items
        if replace:
            _remove_matching(items, "track")
        items.append(_reactor_for("track", "", target_track))
        applied = 1
    else:
        wanted = set(clip_ids)
        if not wanted:
            return normalized, ["clip_ids are required for clip-scoped beat reactors"], {
                "applied": 0, "cleared": 0, "affected_clip_ids": [],
            }
        for clip in clips:
            if not isinstance(clip, dict):
                continue
            cid = str(clip.get("id", "") or "")
            if cid not in wanted:
                continue
            items = clip.setdefault("beat_reactors", [])
            if not isinstance(items, list):
                items = []
                clip["beat_reactors"] = items
            if replace:
                _remove_matching(items, "clip", cid)
            items.append(_reactor_for("clip", cid, _clamp_int(clip.get("track", 0), 0, 200, 0)))
            affected_ids.append(cid)
            applied += 1
        missing = sorted(wanted - set(affected_ids))
        if missing:
            errors.extend(f"clip_id not found: {cid}" for cid in missing[:20])

    if prune_sources and source_ids_to_prune:
        sources[:] = [
            s for s in sources
            if not (
                isinstance(s, dict)
                and s.get("id") in source_ids_to_prune
                and not _beat_source_used(work, str(s.get("id") or ""))
            )
        ]

    final, final_errors = normalize_project(work, allow_empty=True, require_sources=False, project_dir=project_dir)
    return final, errors + final_errors, {
        "applied": applied,
        "cleared": cleared,
        "affected_clip_ids": affected_ids,
        "scope": scope,
        "target_track": target_track,
        "source_id": source_id,
        "mix_mode": mix_mode,
    }


def save_current_project(project: dict, *, expected_change_token: str | None = None,
                         atomic_fault_hook=None,
                         _storage_leased: bool = False) -> dict:
    # The ephemeral "current" project is an autosave/draft, not a render input,
    # so it persists with require_sources=False. A project that references one
    # moved/disconnected/registry-evicted clip must still autosave and still
    # re-open — otherwise a single missing source silently rejects every
    # autosave (data loss; current_project.json has no .bak) and makes the
    # project impossible to open, which in turn makes the relink recovery flow
    # (built for exactly this case) unreachable. Existing backups cannot make a
    # newly rejected edit durable. Strict source validation lives
    # solely on the render path (project_to_render_payload), the only place a
    # missing source must hard-fail.
    if not _storage_leased:
        with bridge_storage.active_path_lease(
            "project:current-save",
            (CURRENT_PROJECT_PATH, *bridge_storage.referenced_paths_in_value(project)),
        ):
            return save_current_project(
                project,
                expected_change_token=expected_change_token,
                atomic_fault_hook=atomic_fault_hook,
                _storage_leased=True,
            )
    with _PROJECT_LOCKS.hold(CURRENT_PROJECT_PATH):
        ensure_current_project()
        current_change_token = _current_project_change_token_unlocked()
        if (expected_change_token is not None
                and str(expected_change_token) != current_change_token):
            current_project = None
            try:
                current_project = _read_json(CURRENT_PROJECT_PATH)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                pass
            raise ProjectConflictError(
                "current project changed on disk; reload before saving",
                current_revision=0,
                current_project=current_project,
                current_change_token=current_change_token,
            )
        normalized, errors = normalize_project(
            project, allow_empty=True, require_sources=False)
        if errors:
            raise ValueError("; ".join(errors))
        _atomic_write_with_backup(
            CURRENT_PROJECT_PATH, normalized, fault_hook=atomic_fault_hook)
        _cleanup_project_temps(CURRENT_PROJECT_PATH.parent)
        _persistence_count("current_saves")
        change_token = _current_project_change_token_unlocked()
    return {
        "project": normalized,
        "path": str(CURRENT_PROJECT_PATH),
        "change_token": change_token,
    }


def save_named_project(project: dict, name: str,
                       expected_revision: int | None = None,
                       require_sources: bool = True,
                       import_media: bool = True,
                       atomic_fault_hook=None,
                       _storage_leased: bool = False) -> dict:
    safe_name = _sanitize_project_name(
        name or (isinstance(project, dict) and project.get("name")) or "project")
    pdir = named_project_dir(safe_name)
    pfile = named_project_file(safe_name)

    if not _storage_leased:
        with bridge_storage.active_path_lease(
            f"project:{safe_name}:save",
            (pdir, *bridge_storage.referenced_paths_in_value(project)),
        ):
            return save_named_project(
                project,
                safe_name,
                expected_revision=expected_revision,
                require_sources=require_sources,
                import_media=import_media,
                atomic_fault_hook=atomic_fault_hook,
                _storage_leased=True,
            )

    with _PROJECT_LOCKS.hold(pfile):
        disk_rev = 0
        current = None
        try:
            current, _recovery = _load_project_path_with_recovery(pfile)
            disk_rev = int(current.get("revision") or 0)
        except FileNotFoundError:
            current = None
            disk_rev = 0
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            current = None
            disk_rev = _read_existing_revision(pfile)

        if expected_revision is not None and int(expected_revision) != disk_rev:
            _persistence_count("conflicts")
            raise ProjectConflictError(
                f"project '{safe_name}' has revision {disk_rev} on disk "
                f"(expected {expected_revision}); reload before saving",
                current_revision=disk_rev,
                current_project=current,
            )

        bumped = dict(project) if isinstance(project, dict) else {}
        bumped["revision"] = disk_rev + 1
        bumped["name"] = safe_name

        # Media ownership is deliberately an explicit boundary. Debounced
        # metadata autosaves pass import_media=False and never hash/copy large
        # files. Save As/import requests opt in and receive normalized owned
        # paths in the response.
        copy_errors: list[str] = []
        identity_commit: dict | None = None
        if import_media:
            # Reject structural/timeline errors before copying potentially
            # large sources. A second normalization below resolves the final
            # owned paths and is the payload that actually commits.
            preflight, preflight_errors = normalize_project(
                bumped,
                allow_empty=True,
                require_sources=require_sources,
                project_dir=pdir,
            )
            if preflight_errors and require_sources:
                raise ValueError("; ".join(preflight_errors))
            bumped, copy_errors, identity_commit = _copy_clip_media_into(pdir, preflight)

        normalized, errors = normalize_project(
            bumped, allow_empty=True, require_sources=require_sources, project_dir=pdir)
        errors = copy_errors + errors
        if errors and require_sources:
            raise ValueError("; ".join(errors))
        stored = _relativize_project_media_paths(pdir, normalized)
        _atomic_write_with_backup(pfile, stored, fault_hook=atomic_fault_hook)
        if identity_commit is not None:
            # Commit identity metadata only after project.json. If a process
            # stops between the two, the project and copied media are already
            # usable; the next explicit import merely recomputes the index.
            try:
                _save_media_identity(pdir, identity_commit)
            except (OSError, TypeError, ValueError) as exc:
                # project.json and owned media are already durable. Treat the
                # index as a performance cache: a later import can rebuild it
                # instead of reporting this committed save as failed.
                errors.append(
                    f"media identity index will be rebuilt on a later import: {exc}")
                log.warning("media identity index commit failed for %s: %s", safe_name, exc)
        _cleanup_project_temps(pdir)
        _cleanup_project_temps(pdir / "media")
        if import_media:
            # Garbage collection belongs to the same explicit media boundary;
            # a metadata-only request must never move owned media merely
            # because an older client has not adopted a normalized path yet.
            try:
                _gc_orphan_media(pdir / "media", normalized, project_dir=pdir)
            except Exception as e:
                log.warning("orphan media gc failed for %s: %s", safe_name, e)
        _persistence_count("named_saves")
        resp = {
            "project": normalized,
            "path": str(pfile),
            "name": safe_name,
            "revision": normalized["revision"],
            "media_imported": bool(import_media),
            "metadata_only": not bool(import_media),
        }
        if errors:
            resp["warnings"] = errors
        return resp


def _resolve_import_project_file(source_path: str) -> Path:
    raw = str(source_path or "").strip()
    if not raw:
        raise ValueError("source_path is required")
    err = bridge_tools._input_path_error(raw)
    if err:
        raise ValueError(err)
    p = Path(to_wsl_path(raw)).expanduser().resolve()
    if p.is_dir():
        p = p / "project.json"
    if p.suffix.lower() != ".json":
        raise ValueError("source_path must point to a project JSON file or project folder")
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(p)
    return p


def import_project(source_path: str, name: str | None = None,
                   overwrite: bool = False,
                   make_current: bool = False) -> dict:
    """Import an existing project folder/file into PROJECTS_DIR.

    Unlike a normal named save, migration is intentionally tolerant of missing
    media: it imports the project and reports missing sources so the existing
    relink flow can repair them. Existing target projects are protected unless
    overwrite=True.
    """
    source_file = _resolve_import_project_file(source_path)
    source_dir = source_file.parent
    raw = _read_project_json(source_file)
    if not isinstance(raw, dict):
        raise ValueError("project JSON must be an object")
    normalized, errors = normalize_project(
        raw, allow_empty=True, require_sources=False, project_dir=source_dir)
    if errors:
        raise ValueError("; ".join(errors))

    target_name = _sanitize_project_name(
        name or normalized.get("name") or source_dir.name or source_file.stem)
    expected_revision = (
        _read_existing_revision(named_project_file(target_name))
        if overwrite else 0
    )
    saved = save_named_project(
        normalized,
        target_name,
        expected_revision=expected_revision,
        require_sources=False,
    )
    project_dir = named_project_dir(saved["name"])
    missing = _missing_media_sources(saved["project"], project_dir=project_dir)
    if make_current:
        save_current_project(saved["project"])
    return {
        "ok": True,
        "imported": True,
        "name": saved["name"],
        "revision": saved["revision"],
        "path": saved["path"],
        "project_dir": str(project_dir),
        "source_path": str(source_file),
        "source_dir": str(source_dir),
        "project": saved["project"],
        "warnings": list(saved.get("warnings") or []),
        "missing": len(missing),
        "missing_sources": missing,
        "media": _media_dir_stats(project_dir / "media"),
        "made_current": bool(make_current),
    }


def project_to_render_payload(project: dict,
                              project_dir: Path | None = None) -> dict:
    normalized, errors = normalize_project(
        project,
        allow_empty=False,
        require_sources=True,
        project_dir=project_dir,
    )
    if errors:
        raise ValueError("; ".join(errors))
    timeline = normalized["timeline"]
    output = copy.deepcopy(normalized["output"])
    output["background"] = copy.deepcopy(timeline.get("background") or _normalize_background(None))
    clips = copy.deepcopy(timeline["clips"])
    beat_sources = copy.deepcopy(timeline.get("beat_sources", []))
    timeline_beat_reactors = copy.deepcopy(timeline.get("beat_reactors", []))
    background_props = {"background.opacity", "background.pattern_opacity"}
    background_beat_reactors = [
        copy.deepcopy(r)
        for r in timeline_beat_reactors
        if (
            isinstance(r, dict)
            and str(r.get("scope", "") or "").lower() in {"background", "project"}
            and _beat_reactor_has_target(r, background_props)
        )
    ]
    audio_by_id = {
        str(c.get("id", "") or ""): c
        for c in clips
        if isinstance(c, dict) and c.get("type") == "audio" and c.get("id")
    }
    audio_by_track: dict[int, list[dict]] = {}
    for c in clips:
        if isinstance(c, dict) and c.get("type") == "audio":
            audio_by_track.setdefault(int(c.get("track", 0) or 0), []).append(c)
    for source in beat_sources:
        if not isinstance(source, dict):
            continue
        mode = str(source.get("mode", "manual_bpm") or "manual_bpm").lower()
        audio_clip = None
        if mode == "audio_clip":
            audio_clip = audio_by_id.get(str(source.get("audio_clip_id", "") or ""))
        elif mode in {"audio_track", "mix"}:
            candidates = audio_by_track.get(int(source.get("audio_track", 0) or 0), [])
            audio_clip = candidates[0] if candidates else None
        if audio_clip and audio_clip.get("path"):
            source["_audio_path"] = audio_clip["path"]
            if not source.get("duration"):
                source["duration"] = audio_clip.get("duration", 0.0)
    # Render prep treats beat sources/reactors as read-only. Keep one shared
    # in-memory copy instead of deep-copying dense analyzed maps into every
    # clip, which can otherwise turn large track-reactor projects into a
    # memory and serialization hotspot before ffmpeg even starts.
    render_beat_sources = copy.deepcopy(beat_sources)
    render_timeline_beat_reactors = copy.deepcopy(timeline_beat_reactors)
    if beat_sources:
        output["_beat_sources"] = render_beat_sources
    if background_beat_reactors:
        output["_background_beat_reactors"] = background_beat_reactors
    track_map = {int(t.get("track", 0)): t for t in timeline.get("tracks", []) if isinstance(t, dict)}
    render_track_beat_reactors = {
        track_no: copy.deepcopy(layer.get("beat_reactors", []))
        for track_no, layer in track_map.items()
        if isinstance(layer.get("beat_reactors"), list) and layer.get("beat_reactors")
    }
    for clip in clips:
        if beat_sources:
            clip["beat_sources"] = render_beat_sources
        if timeline_beat_reactors:
            clip["timeline_beat_reactors"] = render_timeline_beat_reactors
        layer = track_map.get(int(clip.get("track", 0)))
        if layer and layer.get("beat_reactors"):
            clip["track_beat_reactors"] = render_track_beat_reactors.get(int(clip.get("track", 0)), [])
    return {
        "clips": clips,
        "transitions": copy.deepcopy(timeline["transitions"]),
        "transition_pairs": copy.deepcopy(timeline.get("transition_pairs", [])),
        "output": output,
        "intro": copy.deepcopy(timeline.get("intro")),
        "outro": copy.deepcopy(timeline.get("outro")),
        "project": normalized,
    }


def _augment_model_readiness(preflight: dict, output: dict) -> None:
    """Attach bounded model readiness and fail strict unavailable requests.

    This runs before render admission, so a render worker/slot is never held
    while discovering that a required local model/runtime is absent.
    """
    quality = preflight.setdefault("quality_preflight", {})
    scale_mode = str(output.get("scale_quality", "auto") or "auto").lower()
    fps_mode = str(output.get("fps_interpolation", "auto") or "auto").lower()
    upscale_id = str(output.get("upscale_model") or "realesrgan-x4plus-onnx")
    rife_id = str(output.get("rife_model") or "rife-fp32-onnx")
    if upscale_id == "auto":
        upscale_id = "realesrgan-x4plus-onnx"
    if rife_id == "auto":
        rife_id = "rife-fp32-onnx"
    try:
        catalog = {str(item.get("id")): item for item in bridge_models.list_models()}
    except Exception as exc:
        catalog = {}
        quality["readiness_error"] = str(exc)[:300]
    statuses = []
    for role, model_id in (("upscale", upscale_id), ("fps", rife_id)):
        model = catalog.get(model_id) or {}
        statuses.append({
            "role": role,
            "id": model_id,
            "installed": bool(model.get("installed")),
            "runtime_available": bool(model.get("runtime_available")),
            "ready": bool(model.get("ready")),
            "availability": str(model.get("availability") or "missing")[:64],
            "integrity_status": str(model.get("integrity_status") or "missing")[:64],
        })
    quality["models"] = statuses
    status_by_role = {item["role"]: item for item in statuses}
    strict_requirements = []
    if scale_mode == "ai" and (
        bool(quality.get("upscale_needed_from_known_metadata"))
        or int(quality.get("unknown_visual_dimensions") or 0) > 0
    ):
        strict_requirements.append(status_by_role["upscale"])
    if fps_mode == "rife" and (
        bool(quality.get("fps_needed_from_known_metadata"))
        or int(quality.get("unknown_visual_fps") or 0) > 0
    ):
        strict_requirements.append(status_by_role["fps"])
    unavailable = [item for item in strict_requirements if not item["ready"]]
    if unavailable:
        names = ", ".join(f"{item['id']} ({item['availability']})" for item in unavailable)
        preflight.setdefault("errors", []).append(
            "required AI model/runtime is not ready before render admission: "
            + names + "; install/verify it first or select auto/standard quality"
        )
        preflight["ok"] = False


def _render_storage_estimate(preflight: dict, output: dict,
                             retry_project: dict) -> tuple[int, int]:
    """Return conservative cache/output reservation sizes for one render."""

    estimates = preflight.get("estimates") if isinstance(preflight, dict) else {}
    estimates = estimates if isinstance(estimates, dict) else {}
    temporary = max(0, int(estimates.get("temporary_bytes") or 0))
    # Retry snapshots are atomically staged, so old/new/temp copies can
    # coexist briefly. Bound serialization already happened during project
    # validation; this estimate never writes the payload.
    retry_bytes = len(json.dumps(
        retry_project, ensure_ascii=False, separators=(",", ":"), default=str
    ).encode("utf-8"))
    cache_bytes = max(8 * 1024 * 1024, temporary) + retry_bytes * 3 + 1024 * 1024

    seconds = max(0.1, float(estimates.get("timeline_seconds") or 0.1))
    width = max(16, int(output.get("width") or 1920))
    height = max(16, int(output.get("height") or 1080))
    fps = max(1, int(output.get("fps") or 30))
    # CRF output size is content-dependent. 0.03 encoded bytes/pixel/frame
    # plus AAC and a fixed mux/manifest margin is deliberately conservative
    # without reserving raw-video scale capacity for ordinary H.264 output.
    encoded_video = int(width * height * fps * seconds * 0.03)
    encoded_audio = int(seconds * 32 * 1024)
    output_bytes = max(32 * 1024 * 1024, encoded_video + encoded_audio + 16 * 1024 * 1024)
    return cache_bytes, output_bytes


class RenderJobManager:
    TERMINAL_STATUSES = {"completed", "failed", "canceled"}

    def __init__(self, render_timeline=None):
        self._render_timeline = render_timeline or bridge_tools.render_timeline
        if not callable(self._render_timeline):
            raise TypeError("render_timeline must be callable")
        self._jobs: dict[str, dict] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._lock = threading.RLock()
        self._cpu_limit = env_int("VME_CPU_JOBS", 1, 1, 16)
        # One CPU and one GPU render may coexist by default.  This keeps the
        # combined active-render ceiling at the approved personal-machine
        # budget of two while still allowing explicit expert overrides.
        self._gpu_limit = env_int("VME_GPU_JOBS", 1, 1, 16)
        self._history_limit = env_int("VME_JOB_HISTORY", 200, 20, 2000)
        self._history_ttl_seconds = env_float(
            "VME_JOB_HISTORY_TTL_SECONDS", 2 * 60 * 60, 60.0, 30 * 24 * 60 * 60
        )
        self._list_default = env_int("VME_JOB_LIST_DEFAULT", 50, 1, 500)
        # Cap on queued+running jobs combined. Each job retains its full
        # render payload + project copy in memory until terminal — a runaway
        # client could otherwise OOM the bridge by submitting thousands of
        # large projects in a tight loop. 32 is generous for interactive use.
        self._active_limit = env_int("VME_JOB_ACTIVE_CAP", 32, 4, 1024)
        self._cpu_sem = threading.BoundedSemaphore(self._cpu_limit)
        self._gpu_sem = threading.BoundedSemaphore(self._gpu_limit)
        self._cpu_executor = BoundedExecutor(
            "render-cpu",
            max_workers=self._cpu_limit,
            max_queue=self._active_limit,
        )
        self._gpu_executor = BoundedExecutor(
            "render-gpu",
            max_workers=self._gpu_limit,
            max_queue=self._active_limit,
        )
        self._futures: dict[str, concurrent.futures.Future] = {}
        self._storage_reservations: dict[
            str,
            list[bridge_storage.StorageReservation | bridge_storage.StorageReservationGroup],
        ] = {}
        # History persistence is kept off the hot path: progress ticks (which
        # fire ~1-2x/sec per active render) do NOT rewrite the multi-MB
        # history file. We persist only on significant state changes plus a
        # coarse time-based checkpoint, and the serialize+disk-write happens
        # outside self._lock (guarded by _history_io_lock) so cancel/list/get/
        # submit never stall behind a render's progress writes.
        self._history_io_lock = threading.Lock()
        self._last_history_save = 0.0      # time.monotonic() of last persist
        self._history_throttle_secs = env_int("VME_JOB_HISTORY_THROTTLE", 10, 1, 120)
        self._created_count = 0
        self._pruned_count = 0
        self._high_water_retained = 0
        self._high_water_active = 0
        RENDER_RETRY_DIR.mkdir(parents=True, exist_ok=True)
        self._load_history()

    def limits(self) -> dict:
        return {
            "cpu": self._cpu_limit,
            "gpu": self._gpu_limit,
            "history": self._history_limit,
            "history_ttl_seconds": self._history_ttl_seconds,
            "list_default": self._list_default,
            "active": self._active_limit,
        }

    def _active_count_locked(self) -> int:
        """Count jobs that aren't yet in a terminal state. Caller holds lock."""
        return sum(1 for j in self._jobs.values()
                    if str(j.get("status") or "") not in self.TERMINAL_STATUSES)

    @staticmethod
    def _finished_epoch(job: dict) -> float:
        raw = job.get("_finished_epoch")
        if raw is not None:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
        text = str(job.get("finished_at") or "")
        if text:
            try:
                return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                pass
        return 0.0

    @staticmethod
    def _retry_path(job_id: str) -> Path:
        return RENDER_RETRY_DIR / f"{str(job_id)}.json"

    def _write_retry_snapshot(self, job_id: str, project: dict) -> Path:
        path = self._retry_path(job_id)
        atomic_write_json(
            path,
            {"schema": "vme.render.retry", "version": 1, "project": project},
            backup_count=0,
            max_bytes=64 * 1024 * 1024,
        )
        return path

    def _terminal_cleanup_locked(self, job_id: str, job: dict) -> None:
        """Release all live-only state while retaining a bounded public row."""
        for reservation in self._storage_reservations.pop(job_id, []):
            reservation.release()
        job.pop("_payload", None)
        job.pop("_project", None)
        self._cancel_events.pop(job_id, None)
        job["_finished_epoch"] = self._finished_epoch(job) or time.time()
        # Keep the complete terminal row below the 256 KiB retention budget,
        # leaving room for timestamps, status, and other public metadata.
        job["result"] = bounded_payload(job.get("result"), max_bytes=96 * 1024)
        job["preflight"] = bounded_payload(job.get("preflight"), max_bytes=64 * 1024)
        job["output"] = bounded_payload(job.get("output"), max_bytes=32 * 1024)
        if job.get("error"):
            job["error"] = str(job["error"])[:4096]
        retry_path = Path(str(job.get("_retry_path") or self._retry_path(job_id)))
        job["retry_available"] = retry_path.is_file()

    def _prune_locked(self) -> None:
        now = time.time()
        terminal = [
            (job_id, job)
            for job_id, job in self._jobs.items()
            if str(job.get("status") or "") in self.TERMINAL_STATUSES
        ]
        remove = {
            job_id
            for job_id, job in terminal
            if self._finished_epoch(job) > 0
            and now - self._finished_epoch(job) > self._history_ttl_seconds
        }
        remaining = [
            (job_id, job) for job_id, job in terminal if job_id not in remove
        ]
        remaining.sort(key=lambda row: self._finished_epoch(row[1]))
        if len(remaining) > self._history_limit:
            remove.update(job_id for job_id, _job in remaining[:-self._history_limit])
        for job_id in remove:
            job = self._jobs.pop(job_id, None) or {}
            self._cancel_events.pop(job_id, None)
            future = self._futures.get(job_id)
            if future is None or future.done():
                self._futures.pop(job_id, None)
            retry_path = Path(str(job.get("_retry_path") or self._retry_path(job_id)))
            try:
                retry_path.unlink(missing_ok=True)
            except OSError:
                pass
        self._pruned_count += len(remove)

    def _cleanup_retry_files(self) -> None:
        with self._lock:
            retained = set(self._jobs)
        cutoff = time.time() - self._history_ttl_seconds
        walk = bridge_storage.WalkState()
        paths = [
            path
            for path, is_dir in bridge_storage.bounded_walk(
                RENDER_RETRY_DIR, walk, recursive=False
            )
            if not is_dir and path.suffix.casefold() == ".json"
        ]
        if walk.truncated:
            log.warning("render retry cleanup reached its bounded file-scan limit")
        if walk.errors:
            log.warning("render retry cleanup had %d filesystem error(s)", len(walk.errors))
        for path in paths:
            try:
                if path.stem not in retained or path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
            except OSError:
                continue

    def _job_public(self, job: dict, include_project: bool = False) -> dict:
        # Deep-copy only mutable containers; reference immutable scalars
        # directly so the frequently-polled list() path doesn't deepcopy
        # strings/numbers for every retained job on each tick. (Audit L32)
        out = {}
        for k, v in job.items():
            if k.startswith("_"):
                continue
            out[k] = copy.deepcopy(v) if isinstance(v, (dict, list)) else v
        result = out.get("result")
        if isinstance(result, dict) and isinstance(result.get("artifact"), dict):
            artifact = result["artifact"]
            if artifact.get("duration") is None:
                duration = out.get("total_seconds") or out.get("processed_seconds")
                if duration is not None:
                    try:
                        artifact["duration"] = round(float(duration), 3)
                    except (TypeError, ValueError):
                        pass
        if include_project and job.get("_project"):
            out["project"] = copy.deepcopy(job["_project"])
        return standardize_job_snapshot(out)

    def _snapshot_history_locked(self) -> dict:
        """Build the serializable history payload. Caller holds self._lock.
        The (cheap, in-memory) deep copies happen here; the expensive JSON
        serialize + disk write is done later by _write_history outside the
        lock."""
        jobs = sorted(
            (self._job_public(j) for j in self._jobs.values()),
            key=lambda j: j.get("created_at", ""),
            reverse=True,
        )[:self._history_limit]
        return {
            "version": 2,
            "updated_at": _now(),
            "limits": self.limits(),
            "jobs": jobs,
        }

    def _write_history(self, payload: dict) -> None:
        """Serialize + atomically write the history file. Runs OUTSIDE
        self._lock; _history_io_lock serializes concurrent writers so two
        snapshots can't interleave their writes."""
        with self._history_io_lock:
            try:
                _atomic_write_json(RENDER_JOBS_PATH, payload)
            except Exception as e:
                log.warning("save render job history failed: %s", e)

    def _persist_history(self) -> None:
        """Snapshot under the job lock, then write outside it. Call only when
        NOT already holding self._lock."""
        with self._lock:
            payload = self._snapshot_history_locked()
            self._last_history_save = time.monotonic()
        self._write_history(payload)

    def _load_history(self) -> None:
        if not RENDER_JOBS_PATH.exists():
            return
        try:
            raw = _read_json(RENDER_JOBS_PATH)
            rows = raw.get("jobs", []) if isinstance(raw, dict) else []
            if not isinstance(rows, list):
                return
            now = _now()
            for row in rows[:self._history_limit]:
                if not isinstance(row, dict) or not row.get("id"):
                    continue
                job = copy.deepcopy(row)
                # Version 1 persisted entire project copies.  Never restore
                # those into memory; retry input now lives in a separately
                # bounded, reference-only cache entry.
                job.pop("project", None)
                job["_payload"] = None
                job["_retry_path"] = str(self._retry_path(str(job["id"])))
                status = str(job.get("status") or "failed")
                if status not in self.TERMINAL_STATUSES:
                    job["status"] = "canceled"
                    job["phase"] = "stopped"
                    job["error"] = "bridge stopped before this job finished"
                    job["finished_at"] = job.get("finished_at") or now
                job.setdefault("progress", 100 if job.get("status") == "completed" else 0)
                self._jobs[str(job["id"])] = job
                self._terminal_cleanup_locked(str(job["id"]), job)
            self._prune_locked()
            self._high_water_retained = len(self._jobs)
            self._cleanup_retry_files()
        except Exception as e:
            log.warning("load render job history failed: %s", e)

    def _prepare_output(self, output: dict, job_id: str, unique_filename: bool = False) -> str:
        caps = detect_caps()
        accel = str(output.get("acceleration", "auto")).lower()
        will_gpu = accel == "gpu" or (accel == "auto" and caps.get("has_gpu"))
        if not output.get("filename"):
            output["filename"] = f"job_{job_id}.mp4"
        output["filename"] = bridge_tools._sanitize_filename(str(output.get("filename") or ""), "job")
        if unique_filename:
            p = Path(output["filename"])
            suffix = p.suffix or ".mp4"
            stem = p.stem or "job"
            if not stem.endswith(f"_{job_id}"):
                output["filename"] = f"{stem}_{job_id}{suffix}"
        if not will_gpu:
            try:
                threads = int(output.get("threads") or 0)
            except (TypeError, ValueError):
                threads = 0
            if threads <= 0:
                output["threads"] = max(1, int((caps.get("cpus") or os.cpu_count() or 2) * 2 / 3))
        return "gpu" if will_gpu else "cpu"

    def render_project(self, project: dict) -> dict:
        """Synchronous render entrypoint (/api/render, /api/project/render).

        Delegates to the async job machinery and blocks until the job reaches
        a terminal state, returning the same {output,file,size,…}/{error} shape
        the callers expect. Routing through a job (rather than acquiring the
        render semaphore on this unbounded HTTP handler thread) means:
          • the render holds the bounded CPU/GPU slot on the worker thread, not
            the handler — a wedged render can't pin the slot and starve the
            whole queue;
          • it carries a cancel_event and is cancelable via /api/render/jobs;
          • if the client disconnects/refreshes mid-render the work survives as
            a tracked, cancelable job instead of an orphaned ffmpeg + held slot.
        """
        job = self.submit(project)
        job_id = job.get("id")
        if not job_id:
            return {"error": "failed to start render job"}
        # Block until terminal. The render runs on the worker thread; this
        # handler thread only polls. A client disconnect just makes the final
        # response write fail harmlessly — the job finishes (or is cancelable).
        while True:
            cur = self.get(job_id)
            if not cur or str(cur.get("status")) in self.TERMINAL_STATUSES:
                break
            time.sleep(0.25)
        cur = self.get(job_id) or {}
        status = str(cur.get("status"))
        if status == "completed":
            return cur.get("result") or {"output": None}
        if status == "canceled":
            return {"error": cur.get("error") or "render canceled", "canceled": True}
        return {"error": cur.get("error") or "render failed"}

    def submit(self, project: dict, retry_of: str | None = None,
               attempt: int | None = None) -> dict:
        payload = project_to_render_payload(project)
        retry_project = payload.pop("project", None)
        if not isinstance(retry_project, dict):
            retry_project = copy.deepcopy(project)
        job_id = uuid.uuid4().hex[:12]
        preflight = bridge_render_contract.build_preflight(
            payload["clips"],
            payload["output"],
            transition_pairs=payload.get("transition_pairs"),
            legacy_transitions=payload.get("transitions"),
            intro=payload.get("intro"),
            outro=payload.get("outro"),
        )
        _augment_model_readiness(preflight, payload["output"])
        if not preflight["ok"]:
            raise RuntimeError("render preflight failed: " + "; ".join(preflight["errors"]))
        payload["output"]["_render_job_id"] = job_id
        payload["output"]["_render_preflight"] = preflight
        kind = self._prepare_output(payload["output"], job_id, unique_filename=True)
        cache_reserve, output_reserve = _render_storage_estimate(
            preflight, payload["output"], retry_project
        )
        now = _now()
        job = {
            "id": job_id,
            "status": "queued",
            "phase": "queued",
            "kind": kind,
            "created_at": now,
            "updated_at": now,
            "started_at": None,
            "finished_at": None,
            "output": copy.deepcopy(payload["output"]),
            "clip_count": len(payload["clips"]),
            "progress": 0.0,
            "processed_seconds": 0.0,
            "total_seconds": None,
            "queue": kind,
            "limits": self.limits(),
            "preflight": copy.deepcopy(preflight),
            "attempt": max(1, int(attempt or 1)),
            "retry_of": retry_of,
            "retry_available": True,
            "error": None,
            "result": None,
            "_payload": payload,
            "_retry_path": str(self._retry_path(job_id)),
        }
        cancel_event = threading.Event()
        retry_path: Path | None = None
        with self._lock:
            active = self._active_count_locked()
            if active >= self._active_limit:
                raise RuntimeError(
                    f"render queue full ({active}/{self._active_limit} "
                    f"active); cancel or wait for jobs to finish")
        acquired: list[
            bridge_storage.StorageReservation | bridge_storage.StorageReservationGroup
        ] = []
        try:
            reservation = bridge_storage.reserve_storage_many(
                (
                    ("cache", self._retry_path(job_id), cache_reserve),
                    (
                        "exports",
                        EXPORTS_DIR / str(payload["output"]["filename"]),
                        output_reserve,
                    ),
                ),
                owner=f"render:{job_id}",
            )
            reservation.acquire()
            acquired.append(reservation)
            retry_path = self._write_retry_snapshot(job_id, retry_project)
        except Exception as exc:
            for reservation in reversed(acquired):
                reservation.release()
            raise RuntimeError(
                f"could not reserve and stage render storage: {exc}"
            ) from exc
        with self._lock:
            active = self._active_count_locked()
            if active >= self._active_limit:
                try:
                    retry_path.unlink(missing_ok=True)
                except OSError:
                    pass
                for reservation in reversed(acquired):
                    reservation.release()
                raise RuntimeError(
                    f"render queue full ({active}/{self._active_limit} "
                    f"active); cancel or wait for jobs to finish")
            self._jobs[job_id] = job
            self._cancel_events[job_id] = cancel_event
            self._storage_reservations[job_id] = acquired
            self._created_count += 1
            self._high_water_retained = max(self._high_water_retained, len(self._jobs))
            self._high_water_active = max(self._high_water_active, active + 1)
        executor = self._gpu_executor if kind == "gpu" else self._cpu_executor
        try:
            future = executor.submit(
                self._run,
                job_id,
                kind,
                owner=f"render:{job_id}",
            )
        except Exception as exc:
            with self._lock:
                self._jobs.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
                for reservation in self._storage_reservations.pop(job_id, []):
                    reservation.release()
            try:
                if retry_path is not None:
                    retry_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError(str(exc)) from exc
        with self._lock:
            self._futures[job_id] = future
        self._persist_history()

        def release_future(_future) -> None:
            with self._lock:
                self._futures.pop(job_id, None)

        future.add_done_callback(release_future)
        return self.get(job_id) or self._job_public(job)

    def retry(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            if str(job.get("status")) not in self.TERMINAL_STATUSES:
                raise ValueError("only completed, failed, or canceled jobs can be retried")
            attempt = int(job.get("attempt") or 1) + 1
            retry_path = Path(str(job.get("_retry_path") or self._retry_path(job_id)))
        if not retry_path.is_file():
            raise ValueError("job retry snapshot has expired")
        try:
            raw, _source = read_json_recover(
                retry_path,
                max_bytes=64 * 1024 * 1024,
                validator=lambda value: isinstance(value, dict)
                and isinstance(value.get("project"), dict),
            )
            project = raw["project"]
        except Exception as exc:
            raise ValueError(f"job retry snapshot is unreadable: {exc}") from exc
        return self.submit(project, retry_of=job_id, attempt=attempt)

    def cancel(self, job_id: str) -> dict | None:
        persist = False
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            status = str(job.get("status") or "")
            if status in self.TERMINAL_STATUSES:
                return self._job_public(job)
            event = self._cancel_events.setdefault(job_id, threading.Event())
            if status == "queued":
                event.set()
                future = self._futures.get(job_id)
                if future is not None:
                    future.cancel()
                job.update({
                    "status": "canceled",
                    "phase": "canceled",
                    "finished_at": _now(),
                    "updated_at": _now(),
                    "error": "canceled before start",
                })
                self._terminal_cleanup_locked(job_id, job)
                self._prune_locked()
                persist = True
            elif status in ("running", "cancel_requested"):
                event.set()
                job.update({
                    "status": "cancel_requested",
                    "phase": "canceling",
                    "cancel_requested_at": _now(),
                    "updated_at": _now(),
                })
                persist = True
            result = self._job_public(job)
        if persist:
            self._persist_history()
        return result

    def shutdown(self, timeout: float = 5.0) -> dict:
        """Stop admission, cancel owned jobs, and wait a bounded interval."""
        self._cpu_executor.close_admission()
        self._gpu_executor.close_admission()
        with self._lock:
            active_ids = [
                job_id for job_id, job in self._jobs.items()
                if str(job.get("status") or "") not in self.TERMINAL_STATUSES
            ]
            futures = list(self._futures.items())
            for job_id in active_ids:
                self._cancel_events.setdefault(job_id, threading.Event()).set()
        canceled_queued = 0
        for job_id, future in futures:
            canceled = future.cancel()
            with self._lock:
                job = self._jobs.get(job_id)
                if not job or str(job.get("status") or "") in self.TERMINAL_STATUSES:
                    continue
                now = _now()
                if canceled:
                    canceled_queued += 1
                    job.update(
                        status="canceled",
                        phase="canceled",
                        error="application shutdown",
                        cancel_requested_at=job.get("cancel_requested_at") or now,
                        finished_at=now,
                        updated_at=now,
                    )
                    self._terminal_cleanup_locked(job_id, job)
                else:
                    job.update(
                        status="cancel_requested",
                        phase="canceling",
                        cancel_requested_at=job.get("cancel_requested_at") or now,
                        updated_at=now,
                    )
        with self._lock:
            self._prune_locked()
        if active_ids:
            self._persist_history()
        self._cpu_executor.shutdown(wait=False, cancel_futures=True)
        self._gpu_executor.shutdown(wait=False, cancel_futures=True)
        deadline = time.monotonic() + max(0.1, float(timeout))
        while time.monotonic() < deadline:
            with self._lock:
                remaining = sum(1 for future in self._futures.values() if not future.done())
            if remaining == 0:
                break
            time.sleep(0.025)
        with self._lock:
            remaining = sum(1 for future in self._futures.values() if not future.done())
        return {
            "cancel_requested": len(active_ids),
            "queued_canceled": canceled_queued,
            "remaining": remaining,
        }

    # Fields whose change is worth an immediate history write. Pure progress
    # ticks (progress / processed_seconds / total_seconds, with phase staying
    # "encoding") are NOT persisted per-tick — only checkpointed on a timer.
    _PERSIST_FIELDS = ("status", "phase", "error", "started_at", "finished_at")

    def _update(self, job_id: str, **fields) -> None:
        persist = False
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            before = {k: job.get(k) for k in self._PERSIST_FIELDS}
            job.update(fields)
            job["updated_at"] = _now()
            if str(job.get("status") or "") in self.TERMINAL_STATUSES:
                self._terminal_cleanup_locked(job_id, job)
                self._prune_locked()
            significant = any(job.get(k) != before[k] for k in self._PERSIST_FIELDS)
            stale = (time.monotonic() - self._last_history_save) >= self._history_throttle_secs
            if significant or stale:
                payload = self._snapshot_history_locked()
                self._last_history_save = time.monotonic()
                persist = True
        if persist:
            self._write_history(payload)

    def _run(self, job_id: str, kind: str) -> None:
        sem = self._gpu_sem if kind == "gpu" else self._cpu_sem
        with sem:
            canceled_before_start = False
            with self._lock:
                job = self._jobs.get(job_id)
                event = self._cancel_events.get(job_id)
                if not job or not event:
                    return
                if event.is_set() or job.get("status") == "canceled":
                    if str(job.get("status") or "") not in self.TERMINAL_STATUSES:
                        now = _now()
                        job.update(
                            status="canceled",
                            phase="canceled",
                            error="canceled",
                            finished_at=now,
                            updated_at=now,
                        )
                    self._terminal_cleanup_locked(job_id, job)
                    self._prune_locked()
                    canceled_before_start = True
                    payload = None
                else:
                    payload = job.get("_payload")
                    job.update({
                        "status": "running",
                        "phase": "encoding",
                        "started_at": _now(),
                        "progress": max(0.0, float(job.get("progress") or 0.0)),
                    })
            self._persist_history()
            if canceled_before_start:
                return
            if not payload:
                self._update(job_id, status="failed", phase="failed",
                             error="missing render payload", finished_at=_now())
                return

            t0 = time.perf_counter()

            def on_progress(info: dict) -> None:
                if event.is_set():
                    return
                self._update(
                    job_id,
                    phase=info.get("phase", "encoding"),
                    progress=float(info.get("progress") or 0.0),
                    processed_seconds=info.get("processed_seconds"),
                    total_seconds=info.get("total_seconds"),
                )

            try:
                output_path = EXPORTS_DIR / str(payload["output"].get("filename") or "")
                retry_path = self._retry_path(job_id)
                with bridge_storage.active_path_lease(
                    f"render:{job_id}",
                    (CACHE_DIR, output_path, retry_path),
                ), bridge_tools.render_storage_reservation_handoff(
                    payload["output"]
                ):
                    result = self._render_timeline(
                        payload["clips"],
                        payload["transitions"],
                        payload["output"],
                        transition_pairs=payload.get("transition_pairs"),
                        intro=payload.get("intro"),
                        outro=payload.get("outro"),
                        progress_callback=on_progress,
                        cancel_event=event,
                    )
                elapsed = round(time.perf_counter() - t0, 3)
                if event.is_set() or (isinstance(result, dict) and result.get("canceled")):
                    self._update(job_id, status="canceled", phase="canceled",
                                 error="canceled", finished_at=_now(), elapsed=elapsed)
                elif isinstance(result, dict) and result.get("error"):
                    self._update(job_id, status="failed", phase="failed",
                                 error=result["error"], finished_at=_now(),
                                 elapsed=elapsed)
                else:
                    try:
                        bridge_storage.enforce_after_write(
                            "exports", protected_paths=(output_path,)
                        )
                    except Exception as ev_e:
                        log.warning("post-render storage enforcement failed: %s", ev_e)
                    self._update(job_id, status="completed", phase="completed",
                                 progress=100.0, result=result, error=None,
                                 finished_at=_now(), elapsed=elapsed)
            except Exception as e:
                log.error("render job %s failed: %s", job_id, e)
                self._update(job_id, status="failed", phase="failed",
                             error=str(e), finished_at=_now(),
                             elapsed=round(time.perf_counter() - t0, 3))

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            self._prune_locked()
            job = self._jobs.get(job_id)
            return self._job_public(job) if job else None

    def list(self, *, limit: int | None = None, offset: int = 0) -> list[dict]:
        with self._lock:
            self._prune_locked()
            jobs = [self._job_public(j) for j in self._jobs.values()]
        # Sort ONCE (ascending) to assign per-kind queue positions, then
        # reverse for newest-first display — the old code sorted the list
        # twice every poll tick. (Audit L32)
        jobs.sort(key=lambda j: j.get("created_at", ""))
        queue_positions = {"cpu": 0, "gpu": 0}
        for job in jobs:
            if job.get("status") == "queued":
                kind = str(job.get("kind") or "cpu")
                queue_positions[kind] = queue_positions.get(kind, 0) + 1
                job["queue_position"] = queue_positions[kind]
        jobs.reverse()
        start = max(0, int(offset))
        page_limit = self._list_default if limit is None else max(1, min(int(limit), 500))
        return jobs[start:start + page_limit]

    def page(self, *, limit: int | None = None, offset: int = 0) -> dict:
        with self._lock:
            self._prune_locked()
            total = len(self._jobs)
        page_limit = self._list_default if limit is None else max(1, min(int(limit), 500))
        start = max(0, int(offset))
        rows = self.list(limit=page_limit, offset=start)
        next_offset = start + len(rows)
        return {
            "jobs": rows,
            "pagination": {
                "offset": start,
                "limit": page_limit,
                "returned": len(rows),
                "total": total,
                "next_offset": next_offset if next_offset < total else None,
            },
            "limits": self.limits(),
        }

    def metrics(self) -> dict:
        with self._lock:
            self._prune_locked()
            active = self._active_count_locked()
            terminal = len(self._jobs) - active
            private_payloads = sum(1 for job in self._jobs.values() if job.get("_payload") is not None)
            private_projects = sum(1 for job in self._jobs.values() if job.get("_project") is not None)
            return {
                "retained": len(self._jobs),
                "active": active,
                "terminal": terminal,
                "private_payloads": private_payloads,
                "private_projects": private_projects,
                "cancel_events": len(self._cancel_events),
                "futures": len(self._futures),
                "storage_reservations": len(self._storage_reservations),
                "storage_reserved_bytes": sum(
                    reservation.size
                    for rows in self._storage_reservations.values()
                    for reservation in rows
                ),
                "created": self._created_count,
                "pruned": self._pruned_count,
                "high_water_retained": self._high_water_retained,
                "high_water_active": self._high_water_active,
                "limits": self.limits(),
                "executors": {
                    "cpu": self._cpu_executor.metrics(),
                    "gpu": self._gpu_executor.metrics(),
                },
            }
