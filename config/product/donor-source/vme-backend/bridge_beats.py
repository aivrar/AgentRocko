"""Beat reaction helpers for project/API/render plumbing.

This module deliberately keeps beat support deterministic and light:
manual BPM sources can produce beat maps for API callers, and audio sources
can be analyzed with a small onset-energy detector without mandatory AI or DSP
dependencies. Render turns beat sources into FFmpeg expressions for a safe
subset of visual effect targets.
"""
from __future__ import annotations

from array import array
import concurrent.futures
import copy
import hashlib
import json
import math
import operator
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import bridge_anim
from bridge_cache import enforce as _cache_enforce, policy_from_env as _cache_policy
from bridge_core import CACHE_DIR, env_int, log, resolve_binary_info, to_wsl_path
from bridge_reliability import (
    JobRegistry,
    JobState,
    atomic_write_json,
    env_bool,
    read_json_recover,
    run_process,
)


MAX_BEATS = 20_000
MAX_RENDER_REACTORS = 96
MAX_RENDER_EFFECTS = 32
MAX_RENDER_TARGETS = 64
MAX_RENDER_ANALYZED_BEATS = 48
MAX_RENDER_EXPR_CHARS = 5400
MAX_RENDER_REACTOR_FANOUT_WARN = 512
ANALYSIS_SAMPLE_RATE = 11025
ANALYSIS_FRAME_MS = 32
ANALYSIS_MAX_SECONDS = 30 * 60
BEAT_MAP_SCHEMA = "vme.beat-map/2"
BEAT_ANALYSIS_ENGINE_VERSION = "onset_energy_streaming_v2"
ANALYSIS_CHANNELS = 1
ANALYSIS_SAMPLE_BYTES = 4
ANALYSIS_MAX_INPUT_BYTES = env_int(
    "VME_BEAT_INPUT_MAX_BYTES", 8 * 1024 * 1024 * 1024, 1024, 64 * 1024 * 1024 * 1024
)
ANALYSIS_WALL_SECONDS = env_int("VME_BEAT_WALL_SECONDS", 360, 10, 1800)
ANALYSIS_CACHE_MAX_BYTES = env_int(
    "VME_BEAT_CACHE_ENTRY_MAX_BYTES", 8 * 1024 * 1024, 64 * 1024, 64 * 1024 * 1024
)
BEAT_MEMORY_PER_JOB_MB = env_int("VME_BEAT_MEMORY_PER_JOB_MB", 64, 16, 192)
BEAT_CONFIGURED_MEMORY_BUDGET_MB = env_int(
    "VME_BEAT_MEMORY_BUDGET_MB", 192, 64, 384
)
# Admission must always have room for the one job required to make progress.
# Treat an inconsistent environment override as a request to raise the
# effective aggregate budget to one measured job, rather than silently
# admitting work that exceeds the budget reported in diagnostics.
BEAT_MEMORY_BUDGET_MB = max(
    BEAT_MEMORY_PER_JOB_MB,
    BEAT_CONFIGURED_MEMORY_BUDGET_MB,
)
BEAT_ANALYSIS_HARD_MAX = env_int("VME_BEAT_ANALYSIS_HARD_MAX", 2, 1, 2)
BEAT_MEMORY_DERIVED_CAP = max(
    1,
    min(BEAT_ANALYSIS_HARD_MAX, BEAT_MEMORY_BUDGET_MB // BEAT_MEMORY_PER_JOB_MB),
)
BEAT_ANALYSIS_LIMIT = env_int(
    "VME_BEAT_ANALYSIS_JOBS", 1, 1, BEAT_MEMORY_DERIVED_CAP
)
_BEAT_ANALYSIS_SEM = threading.BoundedSemaphore(BEAT_ANALYSIS_LIMIT)
_ANALYSIS_JOBS = JobRegistry("beat-analysis", retention_ttl=3600, max_retained=100)
_ANALYSIS_SHUTTING_DOWN = threading.Event()
_ANALYSIS_STATS_LOCK = threading.RLock()
_ANALYSIS_STATS = {
    "cache_hits": 0,
    "cache_misses": 0,
    "singleflight_waiters": 0,
    "completed": 0,
    "canceled": 0,
    "timed_out": 0,
    "failed": 0,
    "decoded_samples": 0,
    "energy_frames": 0,
}
_ANALYSIS_FLIGHTS_LOCK = threading.RLock()
_ANALYSIS_FLIGHTS: dict[str, concurrent.futures.Future] = {}
_FFMPEG_RUNTIME_LOCK = threading.RLock()
_FFMPEG_RUNTIME_CACHE: dict[str, Any] = {}
_ANALYSIS_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_BEATS_DIR = CACHE_DIR / "beats"
_BEATS_DIR.mkdir(parents=True, exist_ok=True)
_BEATS_POLICY = _cache_policy(
    "beats", _BEATS_DIR,
    default_bytes=100 * 1024 * 1024,
    default_files=5000,
    glob="*.json",
)

EFFECT_RENDER_TARGETS = set(bridge_anim.BEAT_EFFECT_RENDER_TARGETS)
TEXT_RENDER_TARGETS = set(bridge_anim.BEAT_TEXT_RENDER_TARGETS)
BACKGROUND_RENDER_TARGETS = set(bridge_anim.BEAT_BACKGROUND_RENDER_TARGETS)
TRANSFORM_RENDER_TARGETS = set(bridge_anim.BEAT_TRANSFORM_RENDER_TARGETS)
SUPPORTED_RENDER_TARGETS = (
    EFFECT_RENDER_TARGETS
    | TEXT_RENDER_TARGETS
    | BACKGROUND_RENDER_TARGETS
    | TRANSFORM_RENDER_TARGETS
)

BEAT_SOURCE_MODES = {"manual_bpm", "audio_clip", "audio_track", "generated", "mix"}
BEAT_FREQUENCY_FOCUS = {"full", "low", "mid", "high"}
BEAT_ALGORITHMS = {"manual_grid_v1", "onset_energy_v1"}
BEAT_FILTERS = {"all", "strong", "downbeat", "bar"}
BEAT_DIVISIONS = {"beat", "half", "two_beats", "bar"}
BEAT_TARGET_MIX_MODES = {"override", "add", "multiply"}

TARGET_DEFAULTS: dict[str, dict[str, float | str]] = bridge_anim.BEAT_TARGET_DEFAULTS

PRESET_TARGETS: dict[str, list[dict[str, float | str]]] = {
    "bass_punch": [
        {"property": "camera_shake.strength", "base": 0.0, "amount": 1.05, "min": 0.0, "max": 2.0},
        {"property": "brightness_contrast.strength", "base": 1.0, "amount": 0.32, "min": 0.0, "max": 2.0},
    ],
    "club_flash": [
        {"property": "strobe.strength", "base": 0.0, "amount": 1.15, "min": 0.0, "max": 2.0},
        {"property": "saturate.strength", "base": 0.25, "amount": 0.55, "min": 0.0, "max": 2.0},
    ],
    "soft_pulse": [
        {"property": "brightness_contrast.strength", "base": 1.0, "amount": 0.18, "min": 0.0, "max": 2.0},
        {"property": "saturate.strength", "base": 0.12, "amount": 0.24, "min": 0.0, "max": 2.0},
    ],
    "kick_flash": [
        {"property": "exposure.strength", "base": 1.0, "amount": 0.45, "min": 0.0, "max": 2.0},
    ],
    "micro_shake": [
        {"property": "camera_shake.strength", "base": 0.0, "amount": 0.55, "min": 0.0, "max": 1.2},
    ],
    "focus_blur": [
        {"property": "blur.strength", "base": 0.0, "amount": 1.1, "min": 0.0, "max": 1.6},
        {"property": "hue_shift.strength", "base": 1.0, "amount": 0.22, "min": 0.0, "max": 2.0},
    ],
    "grain_kick": [
        {"property": "grain.strength", "base": 0.0, "amount": 1.15, "min": 0.0, "max": 1.8},
        {"property": "opacity", "base": 1.0, "amount": -0.18, "min": 0.2, "max": 1.0},
    ],
    "bass_slam": [
        {"property": "camera_shake.amount", "base": 0.0, "amount": 13.0, "min": 0.0, "max": 22.0},
        {"property": "camera_push_in.amount", "base": 0.0, "amount": 0.18, "min": 0.0, "max": 0.35},
        {"property": "light_flash.strength", "base": 0.0, "amount": 1.15, "min": 0.0, "max": 1.5},
        {"property": "chromatic_aberration.offset", "base": 0.0, "amount": 16.0, "min": 0.0, "max": 36.0},
    ],
    "club_strobe": [
        {"property": "strobe.strength", "base": 0.0, "amount": 1.25, "min": 0.0, "max": 2.0},
        {"property": "saturate.strength", "base": 0.35, "amount": 0.65, "min": 0.0, "max": 2.0},
        {"property": "rgb_jitter.strength", "base": 0.0, "amount": 1.1, "min": 0.0, "max": 1.7},
    ],
    "vhs_bass": [
        {"property": "vhs_damage.strength", "base": 0.0, "amount": 1.05, "min": 0.0, "max": 1.6},
        {"property": "scanlines.line_opacity", "base": 0.05, "amount": 0.35, "min": 0.0, "max": 0.65},
        {"property": "chromatic_aberration.offset", "base": 0.0, "amount": 12.0, "min": 0.0, "max": 28.0},
    ],
    "drop_flash": [
        {"property": "light_flash.strength", "base": 0.0, "amount": 1.25, "min": 0.0, "max": 1.6},
        {"property": "vignette.radius", "base": 0.0, "amount": 1.05, "min": 0.0, "max": 2.0},
        {"property": "opacity", "base": 1.0, "amount": -0.18, "min": 0.35, "max": 1.0},
    ],
    "ghost_trail": [
        {"property": "echo_trails.strength", "base": 0.0, "amount": 1.05, "min": 0.0, "max": 1.5},
        {"property": "blur.strength", "base": 0.0, "amount": 0.85, "min": 0.0, "max": 1.4},
        {"property": "saturate.strength", "base": 1.0, "amount": -0.35, "min": 0.0, "max": 2.0},
    ],
    "glitch_hit": [
        {"property": "glitch.strength", "base": 0.0, "amount": 1.25, "min": 0.0, "max": 2.0},
        {"property": "rgb_jitter.strength", "base": 0.0, "amount": 1.15, "min": 0.0, "max": 1.8},
        {"property": "light_flash.strength", "base": 0.0, "amount": 0.85, "min": 0.0, "max": 1.4},
    ],
    "bass_bounce": [
        {"property": "transform.scale", "base": 1.0, "amount": 0.16, "min": 0.8, "max": 1.35, "mix_mode": "multiply"},
        {"property": "transform.y", "base": 0.5, "amount": -0.055, "min": -2.0, "max": 3.0, "mix_mode": "add"},
    ],
    "kick_punch_zoom": [
        {"property": "transform.scale", "base": 1.0, "amount": 0.24, "min": 0.9, "max": 1.55, "mix_mode": "multiply"},
        {"property": "brightness_contrast.strength", "base": 1.0, "amount": 0.18, "min": 0.0, "max": 2.0},
    ],
    "snare_slide": [
        {"property": "transform.x", "base": 0.5, "amount": 0.12, "min": -2.0, "max": 3.0, "mix_mode": "add"},
        {"property": "transform.rotation", "base": 0.0, "amount": -3.5, "min": -45.0, "max": 45.0, "mix_mode": "add"},
    ],
    "wobble": [
        {"property": "transform.rotation", "base": 0.0, "amount": 7.0, "min": -45.0, "max": 45.0, "mix_mode": "add"},
        {"property": "transform.x", "base": 0.5, "amount": -0.045, "min": -2.0, "max": 3.0, "mix_mode": "add"},
    ],
    "offscreen_hit": [
        {"property": "transform.x", "base": 0.5, "amount": 0.55, "min": -2.0, "max": 3.0, "mix_mode": "add"},
        {"property": "transform.scale", "base": 1.0, "amount": 0.08, "min": 0.8, "max": 1.35, "mix_mode": "multiply"},
    ],
    "beat_fade": [
        {"property": "transform.opacity", "base": 1.0, "amount": -0.45, "min": 0.0, "max": 1.0, "mix_mode": "multiply"},
    ],
    "text_bounce": [
        {"property": "text.scale", "base": 1.0, "amount": 0.22, "min": 0.5, "max": 1.8},
        {"property": "text.opacity", "base": 0.82, "amount": 0.18, "min": 0.0, "max": 1.0},
    ],
    "background_pulse": [
        {"property": "background.opacity", "base": 0.0, "amount": 0.65, "min": 0.0, "max": 1.0},
        {"property": "background.pattern_opacity", "base": 0.2, "amount": 0.45, "min": 0.0, "max": 1.0},
    ],
}


def _clamp_float(value: Any, lo: float, hi: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(lo, min(hi, number))


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, number))


def _time_signature(raw: Any) -> list[int]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        return [
            _clamp_int(raw[0], 1, 32, 4),
            _clamp_int(raw[1], 1, 32, 4),
        ]
    return [4, 4]


def normalize_beat_analysis(raw: dict | None, *, mode: str = "audio_clip") -> dict:
    raw = raw if isinstance(raw, dict) else {}
    algorithm = str(raw.get("algorithm", "onset_energy_v1") or "onset_energy_v1").lower()
    if mode == "manual_bpm":
        algorithm = "manual_grid_v1"
    elif algorithm != "onset_energy_v1":
        algorithm = "onset_energy_v1"
    focus = str(raw.get("frequency_focus", raw.get("focus", "full")) or "full").lower()
    if focus not in BEAT_FREQUENCY_FOCUS:
        focus = "full"
    return {
        "algorithm": algorithm,
        "sensitivity": _clamp_float(raw.get("sensitivity", 0.65), 0.0, 1.0, 0.65),
        "min_interval": _clamp_float(raw.get("min_interval", 0.18), 0.05, 2.0, 0.18),
        "frequency_focus": focus,
    }


def normalize_beat_source(raw: dict | None) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    mode = str(raw.get("mode", "manual_bpm") or "manual_bpm").lower()
    if mode not in BEAT_SOURCE_MODES:
        mode = "manual_bpm"
    analysis_raw = raw.get("analysis") if isinstance(raw.get("analysis"), dict) else {}
    return {
        "id": str(raw.get("id", "beat_src") or "beat_src")[:96],
        "mode": mode,
        "audio_clip_id": str(raw.get("audio_clip_id", raw.get("clip_id", "")) or "")[:96],
        "audio_track": _clamp_int(raw.get("audio_track", raw.get("track", 0)), 0, 200, 0),
        "bpm": _clamp_float(raw.get("bpm", raw.get("tempo", 120.0)), 20.0, 320.0, 120.0),
        "offset": _clamp_float(raw.get("offset", 0.0), -3600.0, 24 * 3600.0, 0.0),
        "time_signature": _time_signature(raw.get("time_signature", raw.get("timeSignature"))),
        "duration": _clamp_float(raw.get("duration", 0.0), 0.0, 24 * 3600.0, 0.0),
        "analysis": normalize_beat_analysis(analysis_raw, mode=mode),
    }


def normalize_manual_source(raw: dict | None) -> dict:
    source = normalize_beat_source(dict(raw or {}, mode="manual_bpm"))
    source["mode"] = "manual_bpm"
    source["analysis"]["algorithm"] = "manual_grid_v1"
    return source


def manual_beat_map(raw: dict | None = None) -> dict:
    """Return a deterministic manual BPM beat map.

    ``duration`` is an absolute timeline ceiling. Beats are generated at
    ``offset + n * (60 / bpm)`` and only non-negative beat times are returned.
    Large maps are truncated instead of allocating unbounded memory.
    """
    body = raw if isinstance(raw, dict) else {}
    source_raw = body.get("source") if isinstance(body.get("source"), dict) else body
    source = normalize_manual_source(source_raw)
    if "duration" in body:
        source["duration"] = _clamp_float(body.get("duration"), 0.0, 24 * 3600.0, source["duration"])

    bpm = float(source["bpm"])
    offset = float(source["offset"])
    duration = float(source["duration"])
    beats_per_bar = max(1, int(source["time_signature"][0]))
    period = 60.0 / bpm
    max_beats = _clamp_int(body.get("max_beats", MAX_BEATS), 1, MAX_BEATS, MAX_BEATS)

    beats: list[dict] = []
    if duration <= 0:
        return {
            "schema": BEAT_MAP_SCHEMA,
            "engine_version": "manual_grid_v1",
            "source": source,
            "period": round(period, 6),
            "beat_count": 0,
            "truncated": False,
            "beats": beats,
        }

    index = max(0, int(math.ceil((0.0 - offset) / period - 1e-9)))
    truncated = False
    while True:
        time_s = offset + index * period
        if time_s > duration + 1e-9:
            break
        if len(beats) >= max_beats:
            truncated = True
            break
        beat_in_bar = index % beats_per_bar + 1
        bar = index // beats_per_bar + 1
        strong = beat_in_bar == 1
        beats.append({
            "time": round(max(0.0, time_s), 6),
            "strength": 1.0 if strong else 0.65,
            "bar": bar,
            "beat": beat_in_bar,
            "kind": "downbeat" if strong else "beat",
        })
        index += 1

    return {
        "schema": BEAT_MAP_SCHEMA,
        "engine_version": "manual_grid_v1",
        "source": source,
        "period": round(period, 6),
        "beat_count": len(beats),
        "truncated": truncated,
        "beats": beats,
    }


def _safe_local_path(path: str) -> str:
    value = str(path or "").strip()
    if not value:
        raise ValueError("missing audio path")
    low = value.lower()
    if value.startswith("-") or "://" in value or low.startswith((
        "concat:", "pipe:", "subfile:", "crypto:", "data:", "async:", "cache:",
        "fd:", "gopher:", "hls:", "http:", "https:", "tcp:", "udp:", "ftp:",
        "sftp:",
    )):
        raise ValueError("unsupported audio path")
    resolved = Path(to_wsl_path(value)).resolve()
    if not resolved.is_file():
        raise ValueError("audio path does not exist")
    return str(resolved)


def _media_identity(path: str) -> dict[str, Any]:
    try:
        st = os.stat(path)
    except OSError as exc:
        raise ValueError(f"audio path is not readable: {exc}") from exc
    return {
        "path": str(path),
        "mtime_ns": int(st.st_mtime_ns),
        "size": int(st.st_size),
    }


def _decoder_cache_identity(runtime: dict[str, Any]) -> dict[str, str]:
    return {
        "path": str(runtime.get("path") or runtime.get("command") or ""),
        "source": str(runtime.get("source") or "unknown"),
        "version": str(runtime.get("version") or ""),
    }


def cache_key_for_beat_source(path: str, settings: dict | None = None, *,
                              media_identity: dict[str, Any] | None = None,
                              decoder_identity: dict[str, Any] | None = None) -> str:
    safe_path = _safe_local_path(path)
    identity = media_identity if isinstance(media_identity, dict) else _media_identity(safe_path)
    decoder = (
        decoder_identity
        if isinstance(decoder_identity, dict)
        else _ffmpeg_runtime()
    )
    payload = {
        "schema": BEAT_MAP_SCHEMA,
        "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
        "path": safe_path,
        "mtime_ns": int(identity["mtime_ns"]),
        "size": int(identity["size"]),
        "settings": settings if isinstance(settings, dict) else {},
        "analysis_backend": _analysis_backend(),
        "decoder": _decoder_cache_identity(decoder),
        "sample_rate": ANALYSIS_SAMPLE_RATE,
        "frame_ms": ANALYSIS_FRAME_MS,
        "max_seconds": ANALYSIS_MAX_SECONDS,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class BeatAnalysisCancelled(RuntimeError):
    pass


class BeatAnalysisTimeout(TimeoutError):
    pass


class BeatAnalysisLimitError(ValueError):
    pass


def _check_analysis_deadline(deadline: float | None, phase: str) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise BeatAnalysisTimeout(f"beat analysis timed out during {phase}")


class _CancelUnion:
    def __init__(self, *events: Any) -> None:
        self._events = events

    def is_set(self) -> bool:
        return any(event is not None and event.is_set() for event in self._events)


def _analysis_backend() -> str:
    # Each sample is squared once in a half-frame block. Adjacent block sums
    # produce the overlapping RMS windows, avoiding both NumPy's large Windows
    # DLL reservation and the former twice-per-sample Python hot loop.
    return "rolling_mapmul_rms_v1"


def _block_square_sum(samples: array, start: int, count: int) -> float:
    block = samples[start:start + count]
    return float(sum(map(operator.mul, block, block)))


def _stat_add(name: str, amount: int = 1) -> None:
    with _ANALYSIS_STATS_LOCK:
        _ANALYSIS_STATS[name] = int(_ANALYSIS_STATS.get(name, 0)) + int(amount)


def _ffmpeg_runtime(*, timeout_seconds: float = 30.0, cancel_event: Any = None) -> dict[str, Any]:
    info = resolve_binary_info("ffmpeg")
    command = str(info.get("command") or "")
    if not info.get("available") or not command:
        raise ValueError("portable FFmpeg is not available")
    try:
        stamp = Path(command).stat().st_mtime_ns
    except OSError:
        stamp = 0
    cache_key = f"{command}|{stamp}"
    with _FFMPEG_RUNTIME_LOCK:
        if _FFMPEG_RUNTIME_CACHE.get("cache_key") == cache_key:
            return dict(_FFMPEG_RUNTIME_CACHE["value"])
    version_result = run_process(
        [command, "-version"],
        timeout=max(0.05, min(30.0, float(timeout_seconds))),
        cancel=cancel_event,
        max_output_bytes=64 * 1024,
        owner="beat-ffmpeg-version",
    )
    if version_result.canceled:
        raise BeatAnalysisCancelled("beat analysis canceled while resolving FFmpeg")
    if version_result.timed_out:
        raise BeatAnalysisTimeout("beat analysis timed out resolving FFmpeg")
    if version_result.returncode != 0:
        raise ValueError(
            f"resolved FFmpeg version probe failed (rc={version_result.returncode}): "
            f"{version_result.stderr[:300]}"
        )
    first_line = (version_result.stdout.splitlines() or [""])[0][:512]
    if "ffmpeg version" not in first_line.lower():
        raise ValueError("resolved FFmpeg did not return a recognizable version")
    value = {
        "command": command,
        "path": str(info.get("path") or command),
        "source": str(info.get("source") or "unknown"),
        "version": first_line,
    }
    with _FFMPEG_RUNTIME_LOCK:
        _FFMPEG_RUNTIME_CACHE.clear()
        _FFMPEG_RUNTIME_CACHE.update({"cache_key": cache_key, "value": dict(value)})
    return value


def _ffmpeg_decode_command(runtime: dict[str, Any], path: str,
                           max_seconds: float, settings: dict[str, Any]) -> list[str]:
    # Decode slightly past the ceiling so the stream consumer can distinguish
    # an exact-limit source from a source that must be rejected.
    decode_seconds = max_seconds + 0.25
    command = [
        str(runtime["command"]),
        "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "1",
    ]
    if env_bool("VME_PHASE5_TEST_MODE", False) and env_bool(
        "VME_BEAT_TEST_REALTIME_DECODE", False
    ):
        command.append("-re")
    command.extend([
        "-i", path,
        "-vn",
    ])
    focus = str(settings.get("frequency_focus") or "full")
    if focus == "low":
        command.extend(["-af", "lowpass=f=220"])
    elif focus == "mid":
        command.extend(["-af", "highpass=f=200,lowpass=f=2500"])
    elif focus == "high":
        command.extend(["-af", "highpass=f=2500"])
    command.extend([
        "-ac", str(ANALYSIS_CHANNELS), "-ar", str(ANALYSIS_SAMPLE_RATE),
        "-t", f"{decode_seconds:.3f}",
        "-f", "f32le", "pipe:1",
    ])
    return command


class _StreamingEnergyCollector:
    """Convert arbitrary f32le chunks into overlapping frame-energy features."""

    def __init__(self, *, focus: str, max_seconds: float, cancel_event: Any,
                 progress_callback: Callable[[dict[str, Any]], None] | None) -> None:
        self.focus = focus
        self.max_samples = int(math.floor(max_seconds * ANALYSIS_SAMPLE_RATE + 1e-9))
        self.max_seconds = max_seconds
        self.cancel_event = cancel_event
        self.progress_callback = progress_callback
        requested_frame = max(64, int(ANALYSIS_SAMPLE_RATE * ANALYSIS_FRAME_MS / 1000.0))
        self.hop = max(32, requested_frame // 2)
        self.frame = self.hop * 2
        self.buffer = array("f")
        self.offset = 0
        self.carry = b""
        self.total_samples = 0
        self.energies: list[float] = []
        self._previous_hop_square_sum: float | None = None
        self.peak_buffer_samples = 0
        self._last_progress_samples = 0
        self._last_progress_time = 0.0

    def _progress(self, *, force: bool = False) -> None:
        if self.progress_callback is None:
            return
        now = time.monotonic()
        sample_step = max(ANALYSIS_SAMPLE_RATE, self.max_samples // 100)
        if not force and (
            self.total_samples - self._last_progress_samples < sample_step
            and now - self._last_progress_time < 0.25
        ):
            return
        self._last_progress_samples = self.total_samples
        self._last_progress_time = now
        decoded_seconds = self.total_samples / float(ANALYSIS_SAMPLE_RATE)
        try:
            self.progress_callback({
                "phase": "decoding",
                "decoded_seconds": round(decoded_seconds, 3),
                "duration_limit_seconds": self.max_seconds,
                "samples_decoded": self.total_samples,
                "progress": min(80.0, 80.0 * decoded_seconds / max(0.001, self.max_seconds)),
            })
        except Exception:
            pass

    def feed(self, chunk: bytes) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise BeatAnalysisCancelled("beat analysis canceled during decode")
        data = self.carry + bytes(chunk)
        complete = len(data) - (len(data) % ANALYSIS_SAMPLE_BYTES)
        self.carry = data[complete:]
        if complete <= 0:
            return
        values = array("f")
        values.frombytes(data[:complete])
        if sys.byteorder != "little":
            values.byteswap()
        next_total = self.total_samples + len(values)
        if next_total > self.max_samples:
            raise BeatAnalysisLimitError(
                f"audio duration exceeds the {self.max_seconds:.3f}s analysis limit"
            )
        self.total_samples = next_total
        self.buffer.extend(values)
        self.peak_buffer_samples = max(
            self.peak_buffer_samples, len(self.buffer) - self.offset
        )
        # FFmpeg applies any requested frequency filter before this collector.
        # Calculate each half-frame square sum once and reuse adjacent sums for
        # the overlapping 32 ms windows. This keeps duration-scaled work linear
        # without loading a heavyweight numerical runtime.
        while len(self.buffer) - self.offset >= self.hop:
            square_sum = _block_square_sum(self.buffer, self.offset, self.hop)
            if self._previous_hop_square_sum is not None:
                self.energies.append(math.sqrt(max(
                    0.0,
                    (self._previous_hop_square_sum + square_sum) / self.frame,
                )))
            self._previous_hop_square_sum = square_sum
            self.offset += self.hop
        if self.offset >= self.frame * 8:
            del self.buffer[:self.offset]
            self.offset = 0
        self._progress()

    def finish(self) -> tuple[list[float], float, float, int]:
        if self.carry:
            raise ValueError("FFmpeg produced an incomplete f32le sample")
        if self.total_samples <= 0:
            raise ValueError("audio decode produced no samples")
        remaining = len(self.buffer) - self.offset
        if not self.energies:
            square_sum = self._previous_hop_square_sum or 0.0
            sample_count = self.hop if self._previous_hop_square_sum is not None else 0
            if remaining:
                square_sum += _block_square_sum(self.buffer, self.offset, remaining)
                sample_count += remaining
            if sample_count:
                self.energies.append(math.sqrt(max(0.0, square_sum / sample_count)))
        self._progress(force=True)
        duration = self.total_samples / float(ANALYSIS_SAMPLE_RATE)
        return self.energies, duration, self.hop / float(ANALYSIS_SAMPLE_RATE), self.peak_buffer_samples


def _decode_audio_stream(
    path: str,
    *,
    settings: dict[str, Any],
    max_seconds: float,
    timeout_seconds: float,
    cancel_event: Any = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    runtime: dict[str, Any] | None = None,
) -> tuple[list[float], float, float, int, dict[str, Any]]:
    safe_path = _safe_local_path(path)
    runtime = dict(runtime) if isinstance(runtime, dict) else _ffmpeg_runtime(
        timeout_seconds=timeout_seconds
    )
    collector = _StreamingEnergyCollector(
        # Frequency selection is applied by FFmpeg's native filters. The
        # collector therefore always computes full-band RMS on the filtered
        # stream and can use the rolling overlapping-window path.
        focus="full",
        max_seconds=max_seconds,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
    )
    try:
        result = run_process(
            _ffmpeg_decode_command(runtime, safe_path, max_seconds, settings),
            timeout=timeout_seconds,
            cancel=cancel_event,
            max_output_bytes=64 * 1024,
            terminate_grace=1.0,
            owner="beat-analysis-ffmpeg",
            stdout_chunk_callback=collector.feed,
        )
    except (BeatAnalysisCancelled, BeatAnalysisLimitError, BeatAnalysisTimeout):
        raise
    except Exception as exc:
        raise ValueError(f"audio decode failed: {exc}") from exc
    if result.canceled:
        raise BeatAnalysisCancelled("beat analysis canceled; FFmpeg terminated")
    if result.timed_out:
        raise BeatAnalysisTimeout(
            f"beat analysis exceeded the {timeout_seconds:.1f}s wall-clock limit; FFmpeg terminated"
        )
    if result.returncode != 0:
        raise ValueError(
            f"ffmpeg audio decode rc={result.returncode}: {result.stderr[:500]}"
        )
    energies, duration, hop_s, peak_buffer_samples = collector.finish()
    return energies, duration, hop_s, peak_buffer_samples, runtime


def _focused_frame_energy(samples: array, start: int, end: int, focus: str) -> float:
    total = 0.0
    count = max(1, end - start)
    if focus == "full":
        for i in range(start, end):
            v = float(samples[i])
            total += v * v
        return math.sqrt(total / count)

    prev = float(samples[start]) if start < end else 0.0
    low = prev
    alpha = 0.08 if focus == "low" else 0.18
    for i in range(start, end):
        x = float(samples[i])
        low += alpha * (x - low)
        if focus == "low":
            y = low
        elif focus == "high":
            y = x - low
        else:
            y = (x - low) * 0.65 + low * 0.35
        total += y * y
        prev = x
    return math.sqrt(total / count)


def _energy_frames(samples: array, sample_rate: int, focus: str) -> tuple[list[float], float]:
    frame = max(64, int(sample_rate * ANALYSIS_FRAME_MS / 1000.0))
    hop = max(32, frame // 2)
    energies: list[float] = []
    if len(samples) <= frame:
        return [_focused_frame_energy(samples, 0, len(samples), focus)], len(samples) / sample_rate
    for start in range(0, len(samples) - frame + 1, hop):
        energies.append(_focused_frame_energy(samples, start, start + frame, focus))
    return energies, hop / float(sample_rate)


def _estimate_bpm(beats: list[dict]) -> float | None:
    if len(beats) < 2:
        return None
    intervals = []
    prev = float(beats[0]["time"])
    for beat in beats[1:]:
        cur = float(beat["time"])
        dt = cur - prev
        prev = cur
        if 0.18 <= dt <= 2.5:
            intervals.append(dt)
    if not intervals:
        return None
    intervals.sort()
    median = intervals[len(intervals) // 2]
    if median <= 0:
        return None
    bpm = 60.0 / median
    while bpm < 70 and bpm * 2 <= 320:
        bpm *= 2
    while bpm > 180 and bpm / 2 >= 20:
        bpm /= 2
    return round(max(20.0, min(320.0, bpm)), 3)


def _detect_onsets_from_energies(
    energies: list[float],
    *,
    duration: float,
    hop_s: float,
    settings: dict,
    max_beats: int = MAX_BEATS,
    cancel_event: Any = None,
    deadline: float | None = None,
) -> tuple[list[dict], float, bool]:
    _check_analysis_deadline(deadline, "onset preparation")
    analysis = normalize_beat_analysis(settings, mode="audio_clip")
    sensitivity = float(analysis["sensitivity"])
    min_interval = float(analysis["min_interval"])
    if len(energies) < 3:
        return [], duration, False

    sorted_energy = sorted(energies)
    _check_analysis_deadline(deadline, "onset preparation")
    noise_floor = sorted_energy[max(0, int(len(sorted_energy) * 0.35) - 1)]
    onset: list[float] = [0.0] * len(energies)
    for i in range(1, len(energies)):
        if i % 4096 == 0:
            if cancel_event is not None and cancel_event.is_set():
                raise BeatAnalysisCancelled("beat analysis canceled during onset detection")
            _check_analysis_deadline(deadline, "onset detection")
        start = max(0, i - 8)
        baseline = sum(energies[start:i]) / max(1, i - start)
        onset[i] = max(0.0, energies[i] - baseline)
    max_onset = max(onset) or 1.0
    threshold = max(0.05, 0.42 - sensitivity * 0.30)
    min_gap_frames = max(1, int(round(min_interval / hop_s)))
    last_idx = -min_gap_frames * 2
    candidates: list[tuple[int, float]] = []
    max_energy = max(energies) or 1.0
    if energies[0] >= max(noise_floor * 1.35, max_energy * 0.25):
        candidates.append((0, min(1.0, energies[0] / max_energy)))
        last_idx = 0
    truncated = False
    candidate_limit = max(1, min(int(max_beats), MAX_BEATS))
    for i in range(1, len(onset) - 1):
        if i % 4096 == 0:
            if cancel_event is not None and cancel_event.is_set():
                raise BeatAnalysisCancelled("beat analysis canceled during onset detection")
            _check_analysis_deadline(deadline, "onset detection")
        strength = onset[i] / max_onset
        if strength < threshold:
            continue
        if energies[i] < max(noise_floor * 1.12, 1e-6):
            continue
        if onset[i] < onset[i - 1] or onset[i] < onset[i + 1]:
            continue
        if i - last_idx < min_gap_frames:
            if candidates and strength > candidates[-1][1]:
                candidates[-1] = (i, strength)
                last_idx = i
            continue
        candidates.append((i, strength))
        last_idx = i
        if len(candidates) >= candidate_limit:
            truncated = True
            break

    beats: list[dict] = []
    for idx, (frame_idx, strength) in enumerate(candidates):
        time_s = round(frame_idx * hop_s, 6)
        beat_in_bar = idx % 4 + 1
        is_downbeat = beat_in_bar == 1
        beats.append({
            "time": time_s,
            "strength": round(max(0.05, min(1.0, strength)), 4),
            "bar": idx // 4 + 1,
            "beat": beat_in_bar,
            "kind": "downbeat" if is_downbeat else ("strong" if strength >= 0.72 else "beat"),
        })
    _check_analysis_deadline(deadline, "onset finalization")
    return beats, duration, truncated


def _detect_onsets(samples: array, sample_rate: int, settings: dict,
                   max_beats: int = MAX_BEATS) -> tuple[list[dict], float, bool]:
    """Compatibility wrapper for deterministic fixtures using in-memory PCM."""
    analysis = normalize_beat_analysis(settings, mode="audio_clip")
    energies, hop_s = _energy_frames(samples, sample_rate, analysis["frequency_focus"])
    return _detect_onsets_from_energies(
        energies,
        duration=len(samples) / float(sample_rate),
        hop_s=hop_s,
        settings=analysis,
        max_beats=max_beats,
    )


def _request_number(value: Any, *, name: str, default: float,
                    minimum: float, maximum: float) -> float:
    if value is None:
        return float(default)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    if number < minimum or number > maximum:
        raise BeatAnalysisLimitError(
            f"{name} must be between {minimum:g} and {maximum:g}"
        )
    return number


def _validated_audio_analysis_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Normalize saved-project settings while rejecting invalid API values."""
    settings = settings if isinstance(settings, dict) else {}
    algorithm = str(settings.get("algorithm", "onset_energy_v1") or "onset_energy_v1").lower()
    if algorithm != "onset_energy_v1":
        raise ValueError("algorithm must be onset_energy_v1 for audio analysis")
    focus = str(settings.get("frequency_focus", settings.get("focus", "full")) or "full").lower()
    if focus not in BEAT_FREQUENCY_FOCUS:
        raise ValueError("frequency_focus must be full, low, mid, or high")
    return {
        "algorithm": "onset_energy_v1",
        "sensitivity": _request_number(
            settings.get("sensitivity"),
            name="sensitivity",
            default=0.65,
            minimum=0.0,
            maximum=1.0,
        ),
        "min_interval": _request_number(
            settings.get("min_interval"),
            name="min_interval",
            default=0.18,
            minimum=0.05,
            maximum=2.0,
        ),
        "frequency_focus": focus,
    }


def _cache_value_valid(value: Any, expected_cache_key: str = "") -> bool:
    if not isinstance(value, dict):
        return False
    if value.get("schema") != BEAT_MAP_SCHEMA:
        return False
    if value.get("engine_version") != BEAT_ANALYSIS_ENGINE_VERSION:
        return False
    if value.get("analysis_backend") != _analysis_backend():
        return False
    decoder = value.get("decoder")
    if (not isinstance(decoder, dict)
            or str(decoder.get("name") or "") != "ffmpeg"
            or not str(decoder.get("path") or "")
            or "ffmpeg version" not in str(decoder.get("version") or "").lower()):
        return False
    if expected_cache_key and value.get("cache_key") != expected_cache_key:
        return False
    beats = value.get("beats")
    if not isinstance(beats, list) or len(beats) > MAX_BEATS:
        return False
    if value.get("beat_count") != len(beats):
        return False
    try:
        duration = float(value.get("duration"))
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(duration) or duration <= 0 or duration > ANALYSIS_MAX_SECONDS:
        return False
    previous = -1.0
    for beat in beats:
        if not isinstance(beat, dict):
            return False
        try:
            timestamp = float(beat.get("time"))
            strength = float(beat.get("strength"))
        except (TypeError, ValueError, OverflowError):
            return False
        if (not math.isfinite(timestamp) or not math.isfinite(strength)
                or timestamp < previous or timestamp < 0
                or timestamp > duration + 0.001 or not 0 <= strength <= 1):
            return False
        previous = timestamp
    return True


def _read_beat_cache(path: Path, cache_key: str) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data, _source = read_json_recover(
            path,
            backup_count=0,
            validator=lambda value: _cache_value_valid(value, cache_key),
            max_bytes=ANALYSIS_CACHE_MAX_BYTES,
        )
        try:
            os.utime(path, None)
        except OSError:
            pass
        result = copy.deepcopy(data)
        result["cached"] = True
        result["cache_key"] = cache_key
        return result
    except (OSError, ValueError) as exc:
        log.debug("beat cache read failed: %s", exc)
        return None


def _write_beat_cache(path: Path, result: dict[str, Any]) -> None:
    atomic_write_json(
        path,
        result,
        backup_count=0,
        indent=None,
        max_bytes=ANALYSIS_CACHE_MAX_BYTES,
    )
    _cache_enforce(_BEATS_POLICY)


def _job_progress(job_id: str, callback: Callable[[dict[str, Any]], None] | None,
                  payload: dict[str, Any]) -> None:
    current = _ANALYSIS_JOBS.get(job_id)
    if current and not current.get("terminal"):
        state = current.get("state")
        target = JobState.CANCEL_REQUESTED if state == JobState.CANCEL_REQUESTED.value else JobState.RUNNING
        _ANALYSIS_JOBS.transition(job_id, target, **payload)
    if callback is not None:
        try:
            callback(copy.deepcopy(payload))
        except Exception:
            pass


def _result_summary(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": result.get("schema"),
        "engine_version": result.get("engine_version"),
        "analysis_backend": result.get("analysis_backend"),
        "cache_key": result.get("cache_key"),
        "cached": bool(result.get("cached")),
        "duration": result.get("duration"),
        "beat_count": result.get("beat_count"),
        "estimated_bpm": result.get("estimated_bpm"),
        "truncated": bool(result.get("truncated")),
    }


def analyze_audio_beats(
    path_or_raw: str | dict,
    *,
    sensitivity: float | None = None,
    min_interval: float | None = None,
    frequency_focus: str | None = None,
    max_beats: int = MAX_BEATS,
    max_seconds: float = ANALYSIS_MAX_SECONDS,
    timeout_seconds: float = ANALYSIS_WALL_SECONDS,
    cancel_event: Any = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    analysis_id: str | None = None,
) -> dict:
    """Analyze local audio through bounded streaming PCM and a versioned cache."""
    if _ANALYSIS_SHUTTING_DOWN.is_set():
        raise RuntimeError("beat analysis is shutting down")
    body: dict[str, Any]
    if isinstance(path_or_raw, dict):
        body = path_or_raw
        path = str(body.get("path", body.get("audio_path", "")) or "")
        source_raw = body.get("source") if isinstance(body.get("source"), dict) else {}
        settings: dict[str, Any] = {}
        if isinstance(source_raw.get("analysis"), dict):
            settings.update(source_raw["analysis"])
        if isinstance(body.get("settings"), dict):
            settings.update(body["settings"])
        for key, value in {
            "sensitivity": body.get("sensitivity", sensitivity),
            "min_interval": body.get("min_interval", min_interval),
            "frequency_focus": body.get("frequency_focus", frequency_focus),
        }.items():
            if value is not None:
                settings[key] = value
        max_beats_raw = body.get("max_beats", max_beats)
        max_seconds = _request_number(
            body.get("max_seconds", max_seconds),
            name="max_seconds",
            default=ANALYSIS_MAX_SECONDS,
            minimum=0.1,
            maximum=ANALYSIS_MAX_SECONDS,
        )
        timeout_seconds = _request_number(
            body.get("timeout_seconds", timeout_seconds),
            name="timeout_seconds",
            default=ANALYSIS_WALL_SECONDS,
            minimum=1.0,
            maximum=1800.0,
        )
        analysis_id = str(body.get("analysis_id", analysis_id or "") or "") or None
    else:
        body = {}
        path = str(path_or_raw or "")
        settings = {
            "sensitivity": sensitivity if sensitivity is not None else 0.65,
            "min_interval": min_interval if min_interval is not None else 0.18,
            "frequency_focus": frequency_focus if frequency_focus is not None else "full",
        }
        max_beats_raw = max_beats
        max_seconds = _request_number(
            max_seconds,
            name="max_seconds",
            default=ANALYSIS_MAX_SECONDS,
            minimum=0.1,
            maximum=ANALYSIS_MAX_SECONDS,
        )
        timeout_seconds = _request_number(
            timeout_seconds,
            name="timeout_seconds",
            default=ANALYSIS_WALL_SECONDS,
            minimum=1.0,
            maximum=1800.0,
        )
    try:
        max_beats_float = float(max_beats_raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("max_beats must be an integer") from exc
    if not math.isfinite(max_beats_float) or not max_beats_float.is_integer():
        raise ValueError("max_beats must be an integer")
    max_beats_number = int(max_beats_float)
    if max_beats_number < 1 or max_beats_number > MAX_BEATS:
        raise BeatAnalysisLimitError(f"max_beats must be between 1 and {MAX_BEATS}")
    max_beats = max_beats_number
    if analysis_id is not None and not _ANALYSIS_ID_RE.fullmatch(analysis_id):
        raise ValueError("analysis_id must be 1-64 letters, digits, dot, underscore, or hyphen")

    analysis = _validated_audio_analysis_settings(settings)
    wall_deadline = time.monotonic() + timeout_seconds
    safe_path = _safe_local_path(path)
    initial_identity = _media_identity(safe_path)
    input_bytes = int(initial_identity["size"])
    if input_bytes <= 0:
        raise ValueError("audio input is empty")
    if input_bytes > ANALYSIS_MAX_INPUT_BYTES:
        raise BeatAnalysisLimitError(
            f"audio input is {input_bytes} bytes; limit is {ANALYSIS_MAX_INPUT_BYTES} bytes"
        )
    job = _ANALYSIS_JOBS.create(
        owner="beat-analysis",
        public={
            "input_name": Path(safe_path).name[:256],
            "phase": "queued",
            "decoded_seconds": 0.0,
            "duration_limit_seconds": max_seconds,
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": _analysis_backend(),
        },
        job_id=analysis_id,
    )
    job_id = str(job["id"])
    token = _ANALYSIS_JOBS.token(job_id)
    combined_cancel = _CancelUnion(cancel_event, token, _ANALYSIS_SHUTTING_DOWN)
    _ANALYSIS_JOBS.transition(job_id, JobState.RUNNING, phase="resolving-ffmpeg", progress=0.5)

    flight: concurrent.futures.Future | None = None
    flight_owner = False
    acquired = False
    cache_key = ""
    try:
        _check_analysis_deadline(wall_deadline, "input validation")
        if combined_cancel.is_set():
            raise BeatAnalysisCancelled("beat analysis canceled before FFmpeg resolution")
        decoder_runtime = _ffmpeg_runtime(
            timeout_seconds=max(0.05, wall_deadline - time.monotonic()),
            cancel_event=combined_cancel,
        )
        _check_analysis_deadline(wall_deadline, "FFmpeg resolution")
        cache_key = cache_key_for_beat_source(
            safe_path,
            {
                **analysis,
                "max_beats": max_beats,
                "max_seconds": max_seconds,
            },
            media_identity=initial_identity,
            decoder_identity=decoder_runtime,
        )
        cache_path = _BEATS_DIR / f"{cache_key}.json"
        _ANALYSIS_JOBS.transition(job_id, JobState.RUNNING, phase="cache-check", progress=1.0)
        cached = _read_beat_cache(cache_path, cache_key)
        _check_analysis_deadline(wall_deadline, "cache lookup")
        if cached is not None:
            if _media_identity(safe_path) != initial_identity:
                raise ValueError("audio changed during cache lookup; retry analysis")
            _check_analysis_deadline(wall_deadline, "cache identity validation")
            _stat_add("cache_hits")
            cached["analysis_id"] = job_id
            _ANALYSIS_JOBS.transition(
                job_id,
                JobState.SUCCEEDED,
                phase="complete",
                progress=100.0,
                result=_result_summary(cached),
            )
            _stat_add("completed")
            return cached
        _stat_add("cache_misses")

        with _ANALYSIS_FLIGHTS_LOCK:
            flight = _ANALYSIS_FLIGHTS.get(cache_key)
            if flight is None:
                flight = concurrent.futures.Future()
                _ANALYSIS_FLIGHTS[cache_key] = flight
                flight_owner = True
            else:
                _stat_add("singleflight_waiters")

        if not flight_owner:
            _job_progress(job_id, progress_callback, {
                "phase": "waiting-for-identical-analysis",
                "progress": 2.0,
            })
            while True:
                if combined_cancel.is_set():
                    raise BeatAnalysisCancelled("beat analysis canceled while waiting")
                remaining = wall_deadline - time.monotonic()
                if remaining <= 0:
                    raise BeatAnalysisTimeout("timed out waiting for identical beat analysis")
                try:
                    shared = flight.result(timeout=min(0.1, remaining))
                    break
                except concurrent.futures.TimeoutError:
                    continue
            if _media_identity(safe_path) != initial_identity:
                raise ValueError("audio changed while waiting for identical analysis; retry analysis")
            _check_analysis_deadline(wall_deadline, "single-flight completion")
            result = copy.deepcopy(shared)
            result["cached"] = True
            result["singleflight"] = True
            result["analysis_id"] = job_id
            _ANALYSIS_JOBS.transition(
                job_id,
                JobState.SUCCEEDED,
                phase="complete",
                progress=100.0,
                result=_result_summary(result),
            )
            _stat_add("completed")
            return result

        admission_deadline = min(wall_deadline, time.monotonic() + 0.25)
        while not acquired:
            if combined_cancel.is_set():
                raise BeatAnalysisCancelled("beat analysis canceled before decode")
            remaining = admission_deadline - time.monotonic()
            if remaining <= 0:
                if time.monotonic() >= wall_deadline:
                    raise BeatAnalysisTimeout("beat analysis timed out waiting for admission")
                raise RuntimeError(
                    f"beat analysis queue full ({BEAT_ANALYSIS_LIMIT} active); retry shortly"
                )
            acquired = _BEAT_ANALYSIS_SEM.acquire(timeout=min(0.05, remaining))

        def publish(payload: dict[str, Any]) -> None:
            _job_progress(job_id, progress_callback, payload)

        _check_analysis_deadline(wall_deadline, "admission")
        energies, duration, hop_s, peak_buffer_samples, runtime = _decode_audio_stream(
            safe_path,
            settings=analysis,
            max_seconds=max_seconds,
            timeout_seconds=max(0.05, wall_deadline - time.monotonic()),
            cancel_event=combined_cancel,
            progress_callback=publish,
            runtime=decoder_runtime,
        )
        _check_analysis_deadline(wall_deadline, "decode completion")
        if _decoder_cache_identity(runtime) != _decoder_cache_identity(decoder_runtime):
            raise ValueError("FFmpeg identity changed during beat analysis; retry analysis")
        if combined_cancel.is_set():
            raise BeatAnalysisCancelled("beat analysis canceled before onset detection")
        publish({
            "phase": "detecting-onsets",
            "decoded_seconds": round(duration, 3),
            "duration_limit_seconds": max_seconds,
            "progress": 85.0,
        })
        beats, duration, detect_truncated = _detect_onsets_from_energies(
            energies,
            duration=duration,
            hop_s=hop_s,
            settings=analysis,
            max_beats=max_beats,
            cancel_event=combined_cancel,
            deadline=wall_deadline,
        )
        if combined_cancel.is_set():
            raise BeatAnalysisCancelled("beat analysis canceled during onset detection")
        if _media_identity(safe_path) != initial_identity:
            raise ValueError("audio changed during beat analysis; retry with the stable file")
        _check_analysis_deadline(wall_deadline, "result finalization")
        estimated_bpm = _estimate_bpm(beats)
        result = {
            "schema": BEAT_MAP_SCHEMA,
            "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
            "analysis_backend": _analysis_backend(),
            "analysis_id": job_id,
            "source": {
                "mode": "audio_clip",
                "path": safe_path,
                "input_bytes": input_bytes,
                "duration": round(duration, 6),
                "analysis": analysis,
            },
            "algorithm": analysis["algorithm"],
            "sample_rate": ANALYSIS_SAMPLE_RATE,
            "channels": ANALYSIS_CHANNELS,
            "sample_format": "f32le",
            "duration": round(duration, 6),
            "estimated_bpm": estimated_bpm,
            "beat_count": len(beats),
            "truncated": bool(detect_truncated),
            "cache_key": cache_key,
            "cached": False,
            "created_at": int(time.time()),
            "decoder": {
                "name": "ffmpeg",
                "path": runtime.get("path"),
                "source": runtime.get("source"),
                "version": runtime.get("version"),
            },
            "streaming": {
                "energy_frames": len(energies),
                "peak_pcm_buffer_samples": peak_buffer_samples,
                "peak_pcm_buffer_bytes": peak_buffer_samples * ANALYSIS_SAMPLE_BYTES,
            },
            "limits": {
                "max_seconds": max_seconds,
                "timeout_seconds": timeout_seconds,
                "max_input_bytes": ANALYSIS_MAX_INPUT_BYTES,
                "max_beats": max_beats,
            },
            "beats": beats,
        }
        publish({"phase": "writing-cache", "progress": 95.0})
        _check_analysis_deadline(wall_deadline, "cache write")
        try:
            _write_beat_cache(cache_path, result)
        except (OSError, ValueError) as exc:
            log.debug("beat cache write failed: %s", exc)
        _check_analysis_deadline(wall_deadline, "completion")
        _stat_add("decoded_samples", int(round(duration * ANALYSIS_SAMPLE_RATE)))
        _stat_add("energy_frames", len(energies))
        if flight is not None and not flight.done():
            flight.set_result(copy.deepcopy(result))
        _ANALYSIS_JOBS.transition(
            job_id,
            JobState.SUCCEEDED,
            phase="complete",
            progress=100.0,
            result=_result_summary(result),
        )
        _stat_add("completed")
        if progress_callback is not None:
            try:
                progress_callback({"phase": "complete", "progress": 100.0})
            except Exception:
                pass
        return result
    except BeatAnalysisCancelled as exc:
        if flight_owner and flight is not None and not flight.done():
            flight.set_exception(exc)
        _ANALYSIS_JOBS.transition(job_id, JobState.CANCELED, phase="canceled", error=str(exc))
        _stat_add("canceled")
        raise
    except BeatAnalysisTimeout as exc:
        if flight_owner and flight is not None and not flight.done():
            flight.set_exception(exc)
        _ANALYSIS_JOBS.transition(job_id, JobState.TIMED_OUT, phase="timed-out", error=str(exc))
        _stat_add("timed_out")
        raise
    except Exception as exc:
        if flight_owner and flight is not None and not flight.done():
            flight.set_exception(exc)
        _ANALYSIS_JOBS.transition(job_id, JobState.FAILED, phase="failed", error=str(exc))
        _stat_add("failed")
        raise
    finally:
        if acquired:
            _BEAT_ANALYSIS_SEM.release()
        if flight_owner and flight is not None:
            with _ANALYSIS_FLIGHTS_LOCK:
                if _ANALYSIS_FLIGHTS.get(cache_key) is flight:
                    _ANALYSIS_FLIGHTS.pop(cache_key, None)


def get_analysis_job(job_id: str) -> dict[str, Any] | None:
    return _ANALYSIS_JOBS.get(str(job_id or ""))


def list_analysis_jobs(*, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    return _ANALYSIS_JOBS.list(limit=max(1, min(int(limit), 100)), offset=max(0, int(offset)))


def cancel_analysis_job(job_id: str) -> dict[str, Any] | None:
    return _ANALYSIS_JOBS.request_cancel(str(job_id or ""), "beat analysis canceled by caller")


def analysis_metrics() -> dict[str, Any]:
    jobs = _ANALYSIS_JOBS.metrics()
    with _ANALYSIS_FLIGHTS_LOCK:
        flights = len(_ANALYSIS_FLIGHTS)
    with _ANALYSIS_STATS_LOCK:
        stats = dict(_ANALYSIS_STATS)
    with _FFMPEG_RUNTIME_LOCK:
        runtime = dict((_FFMPEG_RUNTIME_CACHE.get("value") or {}))
    runtime.pop("command", None)
    states = jobs.get("states") or {}
    return {
        **jobs,
        **stats,
        "active": sum(int(states.get(name, 0)) for name in (
            JobState.QUEUED.value,
            JobState.RUNNING.value,
            JobState.CANCEL_REQUESTED.value,
        )),
        "singleflight_active": flights,
        "admission": {
            "active_limit": BEAT_ANALYSIS_LIMIT,
            "memory_derived_cap": BEAT_MEMORY_DERIVED_CAP,
            "hard_max": BEAT_ANALYSIS_HARD_MAX,
            "per_job_memory_mb": BEAT_MEMORY_PER_JOB_MB,
            "configured_aggregate_memory_mb": BEAT_CONFIGURED_MEMORY_BUDGET_MB,
            "aggregate_memory_mb": BEAT_MEMORY_BUDGET_MB,
        },
        "limits": {
            "duration_seconds": ANALYSIS_MAX_SECONDS,
            "input_bytes": ANALYSIS_MAX_INPUT_BYTES,
            "wall_seconds": ANALYSIS_WALL_SECONDS,
            "beats": MAX_BEATS,
            "sample_rate": ANALYSIS_SAMPLE_RATE,
            "channels": ANALYSIS_CHANNELS,
        },
        "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
        "analysis_backend": _analysis_backend(),
        "decoder": runtime,
    }


def shutdown_analysis_jobs(timeout: float = 3.0) -> dict[str, Any]:
    _ANALYSIS_SHUTTING_DOWN.set()
    requested = 0
    for job in _ANALYSIS_JOBS.list(limit=100):
        if not job.get("terminal"):
            requested += 1
            _ANALYSIS_JOBS.request_cancel(job["id"], "application shutdown")
    deadline = time.monotonic() + max(0.0, float(timeout))
    while analysis_metrics()["active"] and time.monotonic() < deadline:
        time.sleep(0.025)
    remaining = int(analysis_metrics()["active"])
    _ANALYSIS_JOBS.close()
    return {"cancel_requested": requested, "remaining": remaining}


def _fmt(number: float) -> str:
    return f"{number:.6f}".rstrip("0").rstrip(".") if math.isfinite(number) else "0"


def _expr_sub_time(time_var: str, offset: float) -> str:
    if offset < 0:
        return f"({time_var}+{_fmt(abs(offset))})"
    return f"({time_var}-{_fmt(offset)})"


def _expr_min_max(expr: str, lo: float, hi: float) -> str:
    return f"min(max(({expr})\\,{_fmt(lo)})\\,{_fmt(hi)})"


def _expr_add(terms: list[str]) -> str:
    if not terms:
        return "0"
    expr = terms[0]
    for term in terms[1:]:
        expr = f"({expr})+({term})"
    return expr


def _division_period(source: dict, reactor: dict) -> float:
    bpm = _clamp_float(source.get("bpm", 120.0), 20.0, 320.0, 120.0)
    base = 60.0 / bpm
    triggers = reactor.get("triggers") if isinstance(reactor.get("triggers"), dict) else {}
    division = str(triggers.get("division", "beat") or "beat").lower()
    beat_filter = str(triggers.get("beat_filter", "all") or "all").lower()
    beats_per_bar = max(1, _time_signature(source.get("time_signature"))[0])
    if division == "half":
        period = base * 0.5
    elif division == "two_beats":
        period = base * 2.0
    elif division == "bar" or beat_filter in {"downbeat", "bar"}:
        period = base * beats_per_bar
    else:
        period = base
    return _clamp_float(period, 0.05, 30.0, base)


def _manual_envelope_expr(source: dict, reactor: dict, clip_start: float,
                          *, timeline_time: bool = False) -> str:
    triggers = reactor.get("triggers") if isinstance(reactor.get("triggers"), dict) else {}
    response = reactor.get("response") if isinstance(reactor.get("response"), dict) else {}
    period = _division_period(source, reactor)
    offset = _clamp_float(source.get("offset", 0.0), -3600.0, 24 * 3600.0, 0.0)
    offset += _clamp_float(triggers.get("phase_offset", 0.0), -8.0, 8.0, 0.0)
    attack = _clamp_float(response.get("attack", 0.025), 0.001, max(0.001, period * 0.45), 0.025)
    release_hi = max(0.001, min(5.0, period - attack))
    release = _clamp_float(response.get("release", 0.18), 0.001, release_hi, min(0.18, release_hi))
    time_var = "t" if timeline_time or abs(clip_start) <= 1e-9 else f"(t+{_fmt(clip_start)})"
    pos = f"mod({_expr_sub_time(time_var, offset)}\\,{_fmt(period)})"
    rise = f"({pos})/{_fmt(attack)}"
    fall = f"1-(({pos})-{_fmt(attack)})/{_fmt(release)}"
    env = (
        f"if(lt({time_var}\\,{_fmt(offset)})\\,0\\,"
        f"if(lt({pos}\\,{_fmt(attack)})\\,{rise}\\,"
        f"if(lt({pos}\\,{_fmt(attack + release)})\\,{fall}\\,0)))"
    )
    duration = _clamp_float(source.get("duration", 0.0), 0.0, 24 * 3600.0, 0.0)
    if duration > 0:
        env = f"if(gt({time_var}\\,{_fmt(duration)})\\,0\\,{env})"
    return env


def _beat_map_for_source(source: dict) -> dict | None:
    if isinstance(source.get("_beat_map"), dict):
        return source["_beat_map"]
    path = str(source.get("_audio_path", source.get("path", "")) or "")
    if not path:
        return None
    try:
        beat_map = analyze_audio_beats({
            "path": path,
            "settings": source.get("analysis") if isinstance(source.get("analysis"), dict) else {},
            "source": source,
        })
    except Exception as e:
        log.warning("beat analysis unavailable for render source %s: %s", source.get("id", ""), e)
        return None
    source["_beat_map"] = beat_map
    if beat_map.get("estimated_bpm"):
        source["bpm"] = _clamp_float(beat_map.get("estimated_bpm"), 20.0, 320.0, source.get("bpm", 120.0))
    if beat_map.get("duration"):
        source["duration"] = _clamp_float(beat_map.get("duration"), 0.0, 24 * 3600.0, source.get("duration", 0.0))
    return beat_map


def _beat_allowed(beat: dict, idx: int, reactor: dict) -> bool:
    triggers = reactor.get("triggers") if isinstance(reactor.get("triggers"), dict) else {}
    beat_filter = str(triggers.get("beat_filter", "all") or "all").lower()
    if beat_filter not in BEAT_FILTERS:
        beat_filter = "all"
    division = str(triggers.get("division", "beat") or "beat").lower()
    if division not in BEAT_DIVISIONS:
        division = "beat"
    strength = _clamp_float(beat.get("strength", 1.0), 0.0, 1.0, 1.0)
    min_strength = _clamp_float(triggers.get("min_strength", 0.0), 0.0, 1.0, 0.0)
    kind = str(beat.get("kind", "beat") or "beat").lower()
    if strength < min_strength:
        return False
    if beat_filter == "strong" and strength < 0.72 and kind not in {"strong", "downbeat", "bar"}:
        return False
    if beat_filter in {"downbeat", "bar"} and kind not in {"downbeat", "bar"}:
        return False
    if division == "two_beats" and idx % 2:
        return False
    if division == "bar" and kind not in {"downbeat", "bar"}:
        return False
    return True


def _analyzed_envelope_expr(source: dict, reactor: dict,
                            clip_start: float, clip_duration: float | None,
                            *, timeline_time: bool = False) -> str:
    beat_map = _beat_map_for_source(source)
    beats = beat_map.get("beats", []) if isinstance(beat_map, dict) else []
    if not isinstance(beats, list) or not beats:
        return "0"
    response = reactor.get("response") if isinstance(reactor.get("response"), dict) else {}
    triggers = reactor.get("triggers") if isinstance(reactor.get("triggers"), dict) else {}
    attack = _clamp_float(response.get("attack", 0.025), 0.001, 2.0, 0.025)
    release = _clamp_float(response.get("release", 0.18), 0.001, 5.0, 0.18)
    phase_offset = _clamp_float(triggers.get("phase_offset", 0.0), -8.0, 8.0, 0.0)
    source_offset = _clamp_float(source.get("offset", 0.0), -3600.0, 24 * 3600.0, 0.0)
    start = max(0.0, clip_start - release - attack - abs(phase_offset) - abs(source_offset) - 0.05)
    end = clip_start + max(0.1, _clamp_float(clip_duration, 0.1, 24 * 3600.0, 10.0)) + attack + release + abs(phase_offset) + 0.05
    map_duration = _clamp_float(beat_map.get("duration", source.get("duration", 0.0)),
                                0.0, 24 * 3600.0, 0.0)
    map_start = source_offset + phase_offset
    if map_duration > 0 and (map_start > end or map_start + map_duration < start):
        return "0"
    selected: list[tuple[float, float]] = []
    for idx, beat in enumerate(beats):
        if not isinstance(beat, dict):
            continue
        if not _beat_allowed(beat, idx, reactor):
            continue
        t = _clamp_float(beat.get("time", beat.get("t", 0.0)), 0.0, 24 * 3600.0, 0.0)
        t += source_offset + phase_offset
        if t < start or t > end:
            continue
        strength = _clamp_float(beat.get("strength", 1.0), 0.0, 1.0, 1.0)
        selected.append((t, strength))

    if not selected:
        return "0"
    def manual_fallback() -> str:
        fallback = dict(source, mode="manual_bpm")
        if beat_map and beat_map.get("estimated_bpm"):
            fallback["bpm"] = beat_map["estimated_bpm"]
        fallback["offset"] = selected[0][0]
        return _manual_envelope_expr(fallback, reactor, clip_start, timeline_time=timeline_time)

    if len(selected) > MAX_RENDER_ANALYZED_BEATS:
        return manual_fallback()

    time_var = "t" if timeline_time or abs(clip_start) <= 1e-9 else f"(t+{_fmt(clip_start)})"
    terms: list[str] = []
    span = attack + release
    for beat_time, strength in selected:
        pos = f"({time_var}-{_fmt(beat_time)})"
        rise = f"({pos})/{_fmt(attack)}"
        fall = f"1-(({pos})-{_fmt(attack)})/{_fmt(release)}"
        pulse = (
            f"if(lt({pos}\\,0)\\,0\\,"
            f"if(lt({pos}\\,{_fmt(attack)})\\,{rise}\\,"
            f"if(lt({pos}\\,{_fmt(span)})\\,{fall}\\,0)))"
        )
        if abs(strength - 1.0) > 1e-6:
            pulse = f"({_fmt(strength)})*({pulse})"
        terms.append(pulse)
    expr = f"min(1\\,{_expr_add(terms)})"
    if len(expr) > MAX_RENDER_EXPR_CHARS:
        return manual_fallback()
    return expr


def _envelope_expr(source: dict, reactor: dict,
                   clip_start: float, clip_duration: float | None = None,
                   *, timeline_time: bool = False) -> str:
    mode = str(source.get("mode", "manual_bpm") or "manual_bpm").lower()
    if mode == "manual_bpm":
        return _manual_envelope_expr(source, reactor, clip_start, timeline_time=timeline_time)
    return _analyzed_envelope_expr(source, reactor, clip_start, clip_duration, timeline_time=timeline_time)


def _reactors_for_clip(clip: dict) -> list[tuple[str, dict]]:
    reactors: list[tuple[str, dict]] = []
    clip_items = [
        item for item in (clip.get("beat_reactors") if isinstance(clip.get("beat_reactors"), list) else [])
        if isinstance(item, dict)
    ]
    override_track = any(
        item.get("enabled", True)
        and str(item.get("scope", "clip") or "clip").lower() == "clip"
        and str(item.get("mix_mode", "stack") or "stack").lower() in {"override_track", "override", "replace_track"}
        for item in clip_items
    )
    for key in ("timeline_beat_reactors", "track_beat_reactors", "beat_reactors"):
        if key == "track_beat_reactors" and override_track:
            continue
        items = clip.get(key)
        if isinstance(items, list):
            reactors.extend((key, item) for item in items if isinstance(item, dict))
    return reactors[:MAX_RENDER_REACTORS]


def _source_map(clip: dict) -> dict[str, dict]:
    sources: dict[str, dict] = {}
    raw_sources = clip.get("beat_sources")
    if not isinstance(raw_sources, list):
        return sources
    for item in raw_sources:
        if not isinstance(item, dict):
            continue
        source = normalize_beat_source(item)
        for private_key in ("_audio_path", "_beat_map"):
            if private_key in item:
                source[private_key] = item[private_key]
        sources[source["id"]] = source
    return sources


def _target_effect(prop: str, value_expr: str,
                   target: dict | None = None, env_expr: str | None = None) -> dict | None:
    if prop == "brightness_contrast.strength":
        return {"type": "brightness_contrast", "strength": 1.0, "_beat_strength_expr": value_expr}
    if prop == "exposure.strength":
        return {"type": "exposure", "strength": 1.0, "_beat_strength_expr": value_expr}
    if prop == "saturate.strength":
        return {"type": "saturate", "strength": 0.0, "_beat_strength_expr": value_expr}
    if prop == "camera_shake.strength":
        return {"type": "camera_shake", "strength": 0.0, "_beat_strength_expr": value_expr}
    if prop == "camera_push_in.strength":
        return {"type": "camera_push_in", "strength": 0.0, "_beat_strength_expr": value_expr}
    if prop == "camera_push_out.strength":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "camera_push_out",
            "strength": 0.0,
            "_beat_strength_expr": value_expr,
            "_beat_pull_max": hi,
        }
    if prop == "camera_shake.amount":
        return {
            "type": "camera_shake",
            "strength": 0.0,
            "amplitude": 1.0,
            "_beat_strength_expr": value_expr,
        }
    if prop == "camera_push_in.amount":
        return {
            "type": "camera_push_in",
            "strength": 0.0,
            "_beat_strength_expr": value_expr,
            "_beat_amount_target": True,
        }
    if prop == "chromatic_aberration.strength":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "chromatic_aberration",
            "strength": hi,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": value_expr,
        }
    if prop == "chromatic_aberration.offset":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "chromatic_aberration",
            "strength": 1.0,
            "offset": hi,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "strobe.strength":
        return {"type": "beat_flash", "strength": 0.0, "_beat_strength_expr": value_expr}
    if prop == "vignette.strength":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "vignette",
            "strength": hi,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": value_expr,
        }
    if prop == "vignette.radius":
        return {
            "type": "vignette",
            "strength": 2.0,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "hue_shift.strength":
        return {"type": "hue_shift", "strength": 1.0, "_beat_strength_expr": value_expr}
    if prop == "grain.strength":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "grain",
            "strength": hi,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "blur.strength":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "blur",
            "strength": hi,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "scanlines.line_opacity":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "scanlines",
            "strength": 1.0,
            "line_opacity": hi,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "glitch.strength":
        hi = _target_range(prop, target or {})[1]
        return {"type": "glitch", "strength": hi, "_beat_enable_expr": env_expr or value_expr}
    if prop == "vhs_damage.strength":
        hi = _target_range(prop, target or {})[1]
        return {"type": "vhs_damage", "strength": hi, "_beat_enable_expr": env_expr or value_expr}
    if prop == "rgb_jitter.strength":
        hi = _target_range(prop, target or {})[1]
        return {"type": "rgb_jitter", "strength": hi, "_beat_enable_expr": env_expr or value_expr}
    if prop == "zoom_blur.strength":
        return {
            "type": "zoom_blur",
            "strength": 1.0,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "pixelate.strength":
        hi = _target_range(prop, target or {})[1]
        return {"type": "pixelate", "strength": hi, "_beat_enable_expr": env_expr or value_expr}
    if prop == "echo_trails.strength":
        hi = _target_range(prop, target or {})[1]
        return {"type": "echo_trails", "strength": hi, "_beat_enable_expr": env_expr or value_expr}
    if prop == "light_flash.strength":
        return {
            "type": "light_flash",
            "strength": 1.0,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "glow.strength":
        hi = _target_range(prop, target or {})[1]
        return {
            "type": "glow",
            "strength": hi,
            "_beat_strength_expr": value_expr,
            "_beat_enable_expr": env_expr or value_expr,
        }
    if prop == "opacity":
        return {"type": "beat_opacity", "strength": 1.0, "_beat_strength_expr": value_expr}
    return None


def _target_defaults(prop: str) -> dict[str, float | str]:
    defaults = TARGET_DEFAULTS.get(prop)
    if defaults:
        return defaults
    return {"property": prop, "base": 0.0, "amount": 1.0, "min": 0.0, "max": 2.0, "bound_min": 0.0, "bound_max": 2.0}


def _target_bounds(prop: str) -> tuple[float, float, float, float]:
    defaults = _target_defaults(prop)
    bound_lo = float(defaults.get("bound_min", 0.0))
    bound_hi = float(defaults.get("bound_max", 2.0))
    default_lo = float(defaults.get("min", bound_lo))
    default_hi = float(defaults.get("max", bound_hi))
    return bound_lo, bound_hi, default_lo, default_hi


def _target_base_amount(prop: str, target: dict) -> tuple[float, float]:
    defaults = _target_defaults(prop)
    bound_lo = float(defaults.get("bound_min", 0.0))
    bound_hi = float(defaults.get("bound_max", 2.0))
    default_base = float(defaults.get("base", 0.0))
    default_amount = float(defaults.get("amount", 0.0))
    span = max(abs(bound_lo), abs(bound_hi), 1.0)
    base = _clamp_float(target.get("base", default_base), bound_lo, bound_hi, default_base)
    amount = _clamp_float(target.get("amount", target.get("strength", default_amount)), -span, span, default_amount)
    return base, amount


def _target_range(prop: str, target: dict) -> tuple[float, float]:
    bound_lo, bound_hi, default_lo, default_hi = _target_bounds(prop)
    lo = _clamp_float(target.get("min", default_lo), bound_lo, bound_hi, default_lo)
    hi = _clamp_float(target.get("max", default_hi), bound_lo, bound_hi, default_hi)
    if lo > hi:
        lo, hi = hi, lo
    return lo, hi


def _target_mix_mode(prop: str, target: dict) -> str:
    defaults = _target_defaults(prop)
    mix = str(target.get("mix_mode", defaults.get("mix_mode", "override")) or "override").lower()
    if mix in {"relative", "additive", "sum"}:
        mix = "add"
    if mix in {"mult", "scale"}:
        mix = "multiply"
    if mix not in BEAT_TARGET_MIX_MODES:
        mix = str(defaults.get("mix_mode", "override") or "override").lower()
    return mix if mix in BEAT_TARGET_MIX_MODES else "override"


def _reactor_targets(reactor: dict) -> list[dict]:
    targets = reactor.get("targets") if isinstance(reactor.get("targets"), list) else []
    valid = [copy.deepcopy(t) for t in targets if isinstance(t, dict)]
    if valid:
        return valid[:MAX_RENDER_TARGETS]
    preset = str(reactor.get("preset", "") or "").lower()
    return copy.deepcopy(PRESET_TARGETS.get(preset, []))


def _target_allowed_for_kind(prop: str, target_kind: str) -> bool:
    if target_kind == "background":
        return prop in BACKGROUND_RENDER_TARGETS
    if target_kind == "text":
        return prop in (TEXT_RENDER_TARGETS | {"opacity"})
    return prop in (EFFECT_RENDER_TARGETS | TRANSFORM_RENDER_TARGETS)


def _iter_target_expressions(
    clip: dict,
    duration: float | None = None,
    *,
    properties: set[str] | None = None,
    timeline_time: bool = False,
    target_kind: str = "clip",
):
    if not isinstance(clip, dict):
        return
    sources = _source_map(clip)
    if not sources:
        return
    clip_id = str(clip.get("id", "") or "")
    clip_track = _clamp_int(clip.get("track", 0), 0, 200, 0)
    clip_start = _clamp_float(clip.get("start_at", clip.get("timeline_start", 0.0)), 0.0, 24 * 3600.0, 0.0)

    for origin, reactor in _reactors_for_clip(clip):
        if not reactor.get("enabled", True):
            continue
        scope = str(reactor.get("scope", "track") or "track").lower()
        if target_kind == "background":
            if scope not in {"background", "project"}:
                continue
        elif scope == "background":
            continue
        target_clip_id = str(reactor.get("target_clip_id", "") or "")
        if target_clip_id and target_clip_id != clip_id:
            continue
        if scope == "clip" and not target_clip_id and origin != "beat_reactors":
            continue
        if scope == "track":
            target_track = _clamp_int(reactor.get("target_track", clip_track), 0, 200, clip_track)
            if target_track != clip_track:
                continue
        source_id = str(reactor.get("source_id", "") or "")
        source = sources.get(source_id) if source_id else next(iter(sources.values()), None)
        if not source:
            continue
        env = _envelope_expr(source, reactor, clip_start, duration, timeline_time=timeline_time)
        response = reactor.get("response") if isinstance(reactor.get("response"), dict) else {}
        intensity = _clamp_float(response.get("intensity", 1.0), 0.0, 2.0, 1.0)
        for target in _reactor_targets(reactor):
            prop = str(target.get("property", target.get("target", "")) or "").lower()
            if prop not in SUPPORTED_RENDER_TARGETS:
                continue
            if properties is not None and prop not in properties:
                continue
            if not _target_allowed_for_kind(prop, target_kind):
                continue
            base, amount = _target_base_amount(prop, target)
            lo, hi = _target_range(prop, target)
            value_expr = _expr_min_max(f"{_fmt(base)}+({_fmt(amount * intensity)})*({env})", lo, hi)
            yield prop, value_expr, env, reactor, target, source


def target_value_exprs_for_clip(
    clip: dict,
    duration: float | None = None,
    *,
    properties: set[str] | None = None,
    timeline_time: bool = False,
    target_kind: str = "clip",
) -> dict[str, str]:
    """Return first matching render expression per target property.

    Text/background consumers need scalar expressions rather than effect
    dictionaries. The first expression wins to keep alpha/font/background
    filters bounded and predictable when multiple reactors are present.
    """
    out: dict[str, str] = {}
    for prop, value_expr, _env, _reactor, _target, _source in _iter_target_expressions(
        clip,
        duration,
        properties=properties,
        timeline_time=timeline_time,
        target_kind=target_kind,
    ) or []:
        out.setdefault(prop, value_expr)
    return out


def target_value_expr_details_for_clip(
    clip: dict,
    duration: float | None = None,
    *,
    properties: set[str] | None = None,
    timeline_time: bool = False,
    target_kind: str = "clip",
) -> dict[str, list[dict[str, Any]]]:
    """Return render expression metadata for beat-reactive scalar targets."""
    out: dict[str, list[dict[str, Any]]] = {}
    for prop, value_expr, env, reactor, target, source in _iter_target_expressions(
        clip,
        duration,
        properties=properties,
        timeline_time=timeline_time,
        target_kind=target_kind,
    ) or []:
        base, amount = _target_base_amount(prop, target)
        response = reactor.get("response") if isinstance(reactor.get("response"), dict) else {}
        intensity = _clamp_float(response.get("intensity", 1.0), 0.0, 2.0, 1.0)
        lo, hi = _target_range(prop, target)
        delta = amount * intensity
        out.setdefault(prop, []).append({
            "property": prop,
            "value_expr": value_expr,
            "env_expr": env,
            "delta_expr": f"({_fmt(delta)})*({env})",
            "base": base,
            "amount": amount,
            "intensity": intensity,
            "delta": delta,
            "min": lo,
            "max": hi,
            "mix_mode": _target_mix_mode(prop, target),
            "reactor_id": str(reactor.get("id", "") or "")[:96],
            "source_id": source.get("id", ""),
        })
    return out


def has_reactor_target(
    clip: dict,
    properties: set[str],
    *,
    target_kind: str = "clip",
) -> bool:
    if not isinstance(clip, dict) or not properties:
        return False
    sources = _source_map(clip)
    if not sources:
        return False
    clip_id = str(clip.get("id", "") or "")
    clip_track = _clamp_int(clip.get("track", 0), 0, 200, 0)
    wanted = set(properties)
    for origin, reactor in _reactors_for_clip(clip):
        if not reactor.get("enabled", True):
            continue
        scope = str(reactor.get("scope", "track") or "track").lower()
        if target_kind == "background":
            if scope not in {"background", "project"}:
                continue
        elif scope == "background":
            continue
        target_clip_id = str(reactor.get("target_clip_id", "") or "")
        if target_clip_id and target_clip_id != clip_id:
            continue
        if scope == "clip" and not target_clip_id and origin != "beat_reactors":
            continue
        if scope == "track":
            target_track = _clamp_int(reactor.get("target_track", clip_track), 0, 200, clip_track)
            if target_track != clip_track:
                continue
        source_id = str(reactor.get("source_id", "") or "")
        if source_id and source_id not in sources:
            continue
        if not source_id and not sources:
            continue
        for target in _reactor_targets(reactor):
            prop = str(target.get("property", target.get("target", "")) or "").lower()
            if prop in wanted and _target_allowed_for_kind(prop, target_kind):
                return True
    return False


def effects_for_clip(clip: dict, duration: float | None = None) -> list[dict]:
    """Return synthetic FFmpeg effect dictionaries for renderable beat reactors."""
    effects: list[dict] = []
    for prop, value_expr, env, reactor, target, source in _iter_target_expressions(
        clip,
        duration,
        properties=EFFECT_RENDER_TARGETS,
        target_kind="clip",
    ) or []:
        effect = _target_effect(prop, value_expr, target, env)
        if effect is None:
            continue
        effect["_beat_generated"] = True
        effect["_beat_reactor_id"] = str(reactor.get("id", "") or "")[:96]
        effect["_beat_source_id"] = source["id"]
        effects.append(effect)
        if len(effects) >= MAX_RENDER_EFFECTS:
            return effects
    return effects


def render_performance_summary(clips: list[dict] | tuple[dict, ...],
                               output: dict | None = None) -> dict:
    """Summarize beat-reactive render-prep pressure without mutating payloads.

    This is intentionally cheap: render uses it to surface clear warnings for
    projects that are still supported but likely to produce large filter graphs
    or use dense-map degradation.
    """
    clip_items = [c for c in clips if isinstance(c, dict)]
    source_counts: dict[str, int] = {}
    reactor_refs = 0
    max_reactors_per_clip = 0
    for clip in clip_items:
        reactors = _reactors_for_clip(clip)
        reactor_refs += len(reactors)
        max_reactors_per_clip = max(max_reactors_per_clip, len(reactors))
        raw_sources = clip.get("beat_sources")
        if not isinstance(raw_sources, list):
            continue
        for source in raw_sources:
            if not isinstance(source, dict):
                continue
            source_id = str(source.get("id", "") or "")
            if not source_id:
                continue
            beat_map = source.get("_beat_map") if isinstance(source.get("_beat_map"), dict) else {}
            beats = beat_map.get("beats") if isinstance(beat_map.get("beats"), list) else []
            source_counts[source_id] = max(source_counts.get(source_id, 0), len(beats))

    dense_sources = {
        source_id: count
        for source_id, count in source_counts.items()
        if count > MAX_RENDER_ANALYZED_BEATS
    }
    warnings: list[str] = []
    if reactor_refs > MAX_RENDER_REACTOR_FANOUT_WARN:
        warnings.append(
            f"Large beat-reactor fanout ({reactor_refs} clip/reactor pairings "
            f"across {len(clip_items)} clips) may slow render preparation; render "
            f"caps each clip to {MAX_RENDER_REACTORS} reactors and "
            f"{MAX_RENDER_EFFECTS} generated beat effects."
        )
    if dense_sources:
        source_id, count = max(dense_sources.items(), key=lambda item: item[1])
        warnings.append(
            f"Dense analyzed beat source '{source_id}' has {count} beats; render "
            f"uses at most {MAX_RENDER_ANALYZED_BEATS} explicit beats per clip "
            "window and falls back to a BPM envelope for denser windows."
        )

    return {
        "clips": len(clip_items),
        "beat_reactor_refs": reactor_refs,
        "max_reactors_per_clip": max_reactors_per_clip,
        "unique_beat_sources": len(source_counts),
        "max_analyzed_beats": max(source_counts.values(), default=0),
        "dense_beat_sources": dense_sources,
        "warnings": warnings,
    }


def background_value_exprs(output: dict | None, duration: float | None = None) -> dict[str, str]:
    output = output if isinstance(output, dict) else {}
    sources = output.get("_beat_sources") if isinstance(output.get("_beat_sources"), list) else []
    reactors = (
        output.get("_background_beat_reactors")
        if isinstance(output.get("_background_beat_reactors"), list)
        else []
    )
    if not sources or not reactors:
        return {}
    context = {
        "id": "background",
        "track": 0,
        "start_at": 0.0,
        "beat_sources": sources,
        "beat_reactors": reactors,
    }
    return target_value_exprs_for_clip(
        context,
        duration,
        properties=BACKGROUND_RENDER_TARGETS,
        timeline_time=True,
        target_kind="background",
    )


def background_has_reactors(output: dict | None) -> bool:
    output = output if isinstance(output, dict) else {}
    reactors = output.get("_background_beat_reactors")
    if not isinstance(reactors, list) or not reactors:
        return False
    sources = output.get("_beat_sources")
    if not isinstance(sources, list) or not sources:
        return False
    context = {
        "id": "background",
        "track": 0,
        "start_at": 0.0,
        "beat_sources": sources,
        "beat_reactors": reactors,
    }
    return has_reactor_target(context, BACKGROUND_RENDER_TARGETS, target_kind="background")
