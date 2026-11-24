"""Unified TTS provider router.

The companion ``bridge_tts`` module remains the rich AI/server integration.
This module adds provider selection and local fallback generation so the video
editor can still make speech when the companion app is not running.
"""
from __future__ import annotations

import copy
import concurrent.futures
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Any

import bridge_tts
import bridge_tts_settings
import bridge_storage
from bridge_core import CACHE_DIR, ffmpeg_cmd, ffprobe_cmd, have_ffmpeg, log, register_ref
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    bounded_payload,
    cancellation_limits,
    env_int,
    redact_text,
    run_process,
    standardize_job_snapshot,
)


TERMINAL_STATUSES = ("done", "cancelled", "error")
LOCAL_OUT_DIR = CACHE_DIR / "generated" / "tts"
LOCAL_OUT_DIR.mkdir(parents=True, exist_ok=True)
LOCAL_JOB_TTL_SECONDS = 1800
LOCAL_MAX_ACTIVE_JOBS = env_int("VME_TTS_ACTIVE_CAP", 3, 1, 64)
LOCAL_MAX_RETAINED_JOBS = env_int("VME_TTS_JOB_HISTORY", 100, 10, 1000)
LOCAL_POLL_INTERVAL_SECS = 0.25
TTS_BATCH_COMPAT_ATTEMPTS = 4
KNOWN_AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".m4a")
PIPER_MODEL_SCAN_MAX_ENTRIES = env_int(
    "VME_TTS_PIPER_SCAN_MAX_ENTRIES", 20_000, 64, 250_000
)

_jobs_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
_processes: dict[str, subprocess.Popen] = {}
_futures: dict[str, concurrent.futures.Future[Any]] = {}
_cancel_events: dict[str, threading.Event] = {}
_storage_reservations: dict[str, bridge_storage.StorageReservation] = {}
_LOCAL_EXECUTOR = BoundedExecutor(
    f"tts-local-jobs-{id(_jobs):x}",
    max_workers=env_int("VME_TTS_LOCAL_WORKERS", 2, 1, 8),
    max_queue=env_int("VME_TTS_LOCAL_QUEUE", 6, 0, 32),
)
_status_lock = threading.Lock()
_status_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_STATUS_TTL_SECS = 30.0
# In-process identity token: JSON callers cannot forge the batch-owned
# reservation handoff, while compatibility fakes can continue accepting only
# the historical request-body argument.
_STORAGE_RESERVATION_TOKEN = object()


class TtsProviderError(RuntimeError):
    def __init__(self, message: str, status: int = 500, provider: str = ""):
        super().__init__(message)
        self.status = int(status)
        self.provider = provider


class TtsProviderUnavailable(TtsProviderError):
    pass


class TtsGenerationCanceled(TtsProviderError):
    pass


class TtsCancellationUnconfirmed(TtsProviderError):
    """Cancellation was requested but the provider still reports active work."""


def _safe_error(value: Any, max_chars: int = 1_024) -> str:
    if isinstance(value, BaseException):
        value = f"{type(value).__name__}: {value}"
    return redact_text(value, max_chars=max_chars)


def _now() -> float:
    return time.time()


def _new_job_id(provider: str) -> str:
    return f"tts_{provider}_{uuid.uuid4().hex[:10]}"


def _copy_job(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    out = copy.deepcopy(job)
    out["lifecycle"] = standardize_job_snapshot(out)
    return out


def _reap_jobs_locked() -> None:
    cutoff = _now() - LOCAL_JOB_TTL_SECONDS
    stale = [
        job_id for job_id, job in _jobs.items()
        if job.get("status") in TERMINAL_STATUSES and float(job.get("ended_at") or 0.0) < cutoff
    ]
    remaining = [
        job_id for job_id, job in _jobs.items()
        if job.get("status") in TERMINAL_STATUSES and job_id not in set(stale)
    ]
    remaining.sort(key=lambda job_id: float(_jobs[job_id].get("ended_at") or 0.0))
    if len(remaining) > LOCAL_MAX_RETAINED_JOBS:
        stale.extend(remaining[:-LOCAL_MAX_RETAINED_JOBS])
    for job_id in stale:
        _jobs.pop(job_id, None)
        _processes.pop(job_id, None)
        _cancel_events.pop(job_id, None)
        future = _futures.get(job_id)
        if future is None or future.done():
            _futures.pop(job_id, None)


def _job_set(job_id: str, **changes: Any) -> None:
    reservation = None
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return
        current_status = str(job.get("status") or "")
        requested_status = str(changes.get("status") or current_status)
        if current_status in TERMINAL_STATUSES and requested_status != current_status:
            return
        for key, value in changes.items():
            job[key] = bounded_payload(
                value,
                max_bytes=96 * 1024 if key in {"item", "words"} else 48 * 1024,
            )
        if job.get("status") in TERMINAL_STATUSES:
            job["ended_at"] = float(job.get("ended_at") or _now())
            job["request"] = bounded_payload(job.get("request") or {}, max_bytes=32 * 1024)
        lifecycle_state = {
            "queued": "queued",
            "running": "running",
            "cancel_requested": "cancel-requested",
            "done": "succeeded",
            "error": "failed",
            "cancelled": "canceled",
        }.get(str(job.get("status") or ""), "running")
        job["state"] = lifecycle_state
        job["terminal"] = lifecycle_state in {"succeeded", "failed", "canceled"}
        if job["terminal"]:
            reservation = _storage_reservations.pop(job_id, None)
    if reservation is not None:
        reservation.release()


def _job_make(request: dict[str, Any], provider: str) -> dict[str, Any]:
    profile = request["profile"]
    text = request["text"]
    params = dict(request.get("params") or {})
    snapshot = {
        "schema": "vme.tts.job",
        "provider": provider,
        "model": profile.get("model") or "",
        "voice": profile.get("voice") or "",
        "output_format": profile.get("output_format") or "wav",
        "generate_srt": bool(request.get("generate_srt")),
        "srt_words_per_line": int(request.get("srt_words_per_line") or 4),
        "srt_size": request.get("srt_size") or "base",
        "text_len": len(text),
    }
    for key in (
        "rate", "speed", "volume", "volume_percent", "pitch",
        "speaker", "speaker_idx", "model_path", "voice_path",
    ):
        if key in params:
            snapshot[key] = params[key]
    return {
        "id": _new_job_id(provider),
        "status": "queued",
        "state": "queued",
        "terminal": False,
        "provider": provider,
        "model": profile.get("model") or "",
        "server_job_id": None,
        "phase": "queued",
        "message": "",
        "chunks_completed": 0,
        "total_chunks": 1,
        "item": None,
        "audio_path": None,
        "srt_path": None,
        "timing_path": None,
        "words": None,
        "language": "",
        "duration": 0.0,
        "error": None,
        "params": snapshot,
        "started_at": _now(),
        "ended_at": 0.0,
        "fallback_notes": [],
    }


def _cache_status(key: str, producer) -> dict[str, Any]:
    now = _now()
    with _status_lock:
        cached = _status_cache.get(key)
        if cached and now - cached[0] < _STATUS_TTL_SECS:
            return copy.deepcopy(cached[1])
    status = producer()
    with _status_lock:
        _status_cache[key] = (now, copy.deepcopy(status))
    return status


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _run_quiet(
    cmd: list[str],
    *,
    timeout: float,
    input_text: str | None = None,
) -> Any:
    return run_process(
        cmd,
        timeout=timeout,
        input_bytes=input_text.encode("utf-8") if input_text is not None else None,
        max_input_bytes=bridge_tts.TTS_MAX_TEXT_CHARS * 4,
        max_output_bytes=256 * 1024,
        owner="tts-provider-probe",
    )


def _run_job_process(
    job_id: str,
    provider: str,
    cmd: list[str],
    *,
    timeout: float,
    input_text: str | None = None,
) -> Any:
    with _jobs_lock:
        cancel = _cancel_events.get(job_id)
    result = run_process(
        cmd,
        timeout=max(0.05, float(timeout)),
        cancel=cancel,
        input_bytes=input_text.encode("utf-8") if input_text is not None else None,
        max_input_bytes=bridge_tts.TTS_MAX_TEXT_CHARS * 4,
        max_output_bytes=256 * 1024,
        terminate_grace=min(2.0, cancellation_limits().forced_process_seconds),
        owner=f"tts-local:{provider}:{job_id}",
    )
    if result.canceled:
        raise TtsGenerationCanceled(
            f"{provider} TTS cancelled", status=409, provider=provider)
    if result.timed_out:
        raise TtsProviderError(
            f"{provider} TTS timed out after {timeout:.0f}s",
            status=503,
            provider=provider,
        )
    return result


def _power_shell_exe() -> str:
    return shutil.which("powershell.exe") or shutil.which("powershell") or "powershell"


def _windows_voice_script() -> str:
    return r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $voices = @()
  foreach ($voice in $synth.GetInstalledVoices()) {
    if ($voice.Enabled) {
      $info = $voice.VoiceInfo
      $voices += [pscustomobject]@{
        name = $info.Name
        culture = $info.Culture.Name
        gender = [string]$info.Gender
        age = [string]$info.Age
      }
    }
  }
  $voices | ConvertTo-Json -Depth 4 -Compress
} finally {
  $synth.Dispose()
}
"""


def windows_voices() -> list[dict[str, Any]]:
    def _produce() -> dict[str, Any]:
        if platform.system().lower() != "windows":
            return {"voices": [], "error": "Windows SAPI is only available on Windows"}
        try:
            proc = _run_quiet(
                [
                    _power_shell_exe(),
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    _windows_voice_script(),
                ],
                timeout=8,
            )
        except Exception as exc:
            return {"voices": [], "error": str(exc)}
        if proc.returncode != 0:
            return {"voices": [], "error": (proc.stderr or proc.stdout or "voice query failed").strip()}
        raw = (proc.stdout or "").strip()
        if not raw:
            return {"voices": [], "error": "no Windows voices reported"}
        try:
            data = json.loads(raw)
        except Exception as exc:
            return {"voices": [], "error": f"voice JSON parse failed: {exc}"}
        if isinstance(data, dict):
            data = [data]
        voices = [item for item in data if isinstance(item, dict) and item.get("name")]
        return {"voices": voices, "error": ""}

    return _cache_status("windows_voices", _produce).get("voices") or []


def _windows_status() -> dict[str, Any]:
    def _produce() -> dict[str, Any]:
        if platform.system().lower() != "windows":
            return {
                "state": "unsupported_platform",
                "ready": False,
                "implemented": True,
                "platform": platform.system(),
                "details": "Windows TTS requires native Windows.",
            }
        voices = windows_voices()
        if voices:
            return {
                "state": "ready",
                "ready": True,
                "implemented": True,
                "platform": platform.system(),
                "voice_count": len(voices),
                "voices": voices[:32],
            }
        return {
            "state": "no_voices",
            "ready": False,
            "implemented": True,
            "platform": platform.system(),
            "details": "No enabled System.Speech voices were found.",
        }

    return _cache_status("windows_status", _produce)


def _edge_status() -> dict[str, Any]:
    spec = importlib.util.find_spec("edge_tts")
    ready = spec is not None
    return {
        "state": "ready" if ready else "missing_dependency",
        "ready": ready,
        "implemented": True,
        "requires_online": True,
        "module": spec.origin if spec else "",
        "details": "" if ready else "Optional direct Edge fallback is not installed. Install the edge-tts Python package to use this editor-side provider.",
    }


def _piper_binary_candidates() -> list[str]:
    try:
        return bridge_tts_settings._piper_candidate_paths()
    except Exception:
        found: list[str] = []
        which = shutil.which("piper")
        if which:
            found.append(str(Path(which).resolve()))
        return found


def _piper_model_candidates() -> list[str]:
    roots = []
    env_root = os.environ.get("VME_PIPER_MODELS_DIR", "").strip()
    if env_root:
        roots.append(Path(env_root))
    roots.extend([
        CACHE_DIR.parent / "models" / "piper",
        CACHE_DIR.parent / "aux" / "piper" / "voices",
    ])
    out: list[str] = []
    for root in roots:
        if not root or not root.is_dir():
            continue
        walk = bridge_storage.WalkState()
        for path, is_dir in bridge_storage.bounded_walk(
            root, walk, max_entries=PIPER_MODEL_SCAN_MAX_ENTRIES
        ):
            if is_dir or path.suffix.casefold() != ".onnx":
                continue
            out.append(str(path.resolve()))
            if len(out) >= 64:
                return out
        if walk.truncated or walk.errors:
            log.warning(
                "tts: Piper model scan incomplete for %s (visited=%d, truncated=%s, errors=%d)",
                root, walk.visited, walk.truncated, len(walk.errors),
            )
    return out


def _piper_status() -> dict[str, Any]:
    binaries = _piper_binary_candidates()
    models = _piper_model_candidates()
    ready = bool(binaries and models)
    if ready:
        state = "ready"
    elif binaries:
        state = "needs_voice_model"
    else:
        state = "missing_binary"
    return {
        "state": state,
        "ready": ready,
        "implemented": True,
        "binary_candidates": binaries,
        "model_candidates": models[:32],
        "details": "" if ready else "Optional Piper fallback needs a piper executable and at least one .onnx voice model.",
    }


def _tts_server_status() -> dict[str, Any]:
    try:
        status = bridge_tts.setup_status()
    except Exception as exc:
        return {
            "state": "server_error",
            "ready": False,
            "implemented": True,
            "details": f"TTS companion status failed: {exc}",
        }
    ready = bool(status.get("ready"))
    return {
        "state": "ready" if ready else str(status.get("status_state") or status.get("state") or "offline"),
        "ready": ready,
        "implemented": True,
        "details": status,
    }


def _catalog_option(value: Any, label: Any = None, **extra: Any) -> dict[str, Any]:
    text = str(value or "").strip()
    if not text:
        return {}
    item: dict[str, Any] = {
        "value": text[:512],
        "label": str(label or text).strip()[:512],
    }
    for key, raw in extra.items():
        if raw in (None, ""):
            continue
        if isinstance(raw, (str, int, float, bool)):
            item[key] = raw
    return item


def _dedupe_options(options: list[dict[str, Any]], limit: int = 200) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in options:
        if not isinstance(item, dict):
            continue
        value = str(item.get("value") or item.get("id") or item.get("name") or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized = dict(item)
        normalized["value"] = value[:512]
        normalized["label"] = str(normalized.get("label") or normalized.get("name") or value).strip()[:512]
        out.append(normalized)
        if len(out) >= limit:
            break
    return out


def _tts_server_model_options(status: dict[str, Any]) -> list[dict[str, Any]]:
    details = status.get("details") if isinstance(status, dict) else {}
    if not isinstance(details, dict):
        return []
    raw_models = details.get("models") or []
    ready_models = set(str(item) for item in details.get("ready_models") or [])
    options: list[dict[str, Any]] = []
    for raw in raw_models if isinstance(raw_models, list) else []:
        if isinstance(raw, dict):
            value = raw.get("id") or raw.get("model") or raw.get("name")
            label = raw.get("name") or raw.get("label") or value
            opt = _catalog_option(
                value,
                label,
                ready=str(value or "") in ready_models or bool(raw.get("ready")),
                installed=bool(raw.get("installed") or raw.get("ready")),
            )
        else:
            opt = _catalog_option(raw, raw, ready=str(raw) in ready_models)
        if opt:
            options.append(opt)
    if not options:
        for value in sorted(ready_models):
            opt = _catalog_option(value, value, ready=True)
            if opt:
                options.append(opt)
    return _dedupe_options(options)


def _windows_voice_options(status: dict[str, Any]) -> list[dict[str, Any]]:
    voices = []
    if isinstance(status, dict) and isinstance(status.get("voices"), list):
        voices = status.get("voices") or []
    if not voices:
        voices = windows_voices()
    options: list[dict[str, Any]] = []
    for raw in voices:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        label_bits = [str(name or "").strip()]
        culture = str(raw.get("culture") or "").strip()
        gender = str(raw.get("gender") or "").strip()
        if culture:
            label_bits.append(culture)
        if gender:
            label_bits.append(gender)
        opt = _catalog_option(
            name,
            " - ".join(bit for bit in label_bits if bit),
            culture=culture,
            gender=gender,
            age=str(raw.get("age") or "").strip(),
        )
        if opt:
            options.append(opt)
    return _dedupe_options(options)


def _piper_model_options() -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    for raw in _piper_model_candidates():
        path = Path(raw)
        opt = _catalog_option(str(path), path.stem, path=str(path), filename=path.name)
        if opt:
            options.append(opt)
    return _dedupe_options(options)


def _provider_param_fields(provider: str) -> list[dict[str, Any]]:
    common = [
        {
            "key": "output_format",
            "label": "Output format",
            "type": "select",
            "choices": ["wav", "mp3", "flac", "ogg", "m4a"],
            "default": "wav",
        },
        {
            "key": "generate_srt",
            "label": "Generate SRT",
            "type": "boolean",
            "default": False,
        },
    ]
    if provider == "windows":
        return common + [
            {
                "key": "rate",
                "label": "Rate",
                "type": "number",
                "min": -10,
                "max": 10,
                "step": 1,
                "default": 0,
                "aliases": ["windows_rate", "speed"],
            },
            {
                "key": "volume_percent",
                "label": "Volume",
                "type": "number",
                "min": 0,
                "max": 100,
                "step": 1,
                "default": 100,
                "aliases": ["windows_volume", "volume"],
            },
        ]
    if provider == "edge_online":
        return common + [
            {
                "key": "voice",
                "label": "Voice",
                "type": "text",
                "default": "en-US-JennyNeural",
                "description": "Any voice id accepted by the installed edge-tts package.",
            },
        ]
    if provider == "piper":
        return common + [
            {
                "key": "model_path",
                "label": "Piper model path",
                "type": "path",
                "description": "Path to a Piper .onnx voice model. Blank uses the first detected model.",
            },
        ]
    return common + [
        {
            "key": "params",
            "label": "Companion params",
            "type": "object",
            "description": "Passed through to the companion TTS server model.",
        },
    ]


def provider_capabilities(statuses: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    statuses = statuses if isinstance(statuses, dict) else provider_statuses()
    piper_models = _piper_model_options()
    return {
        "tts_server": {
            "model_mode": "catalog_or_custom",
            "voice_mode": "model_voice_catalog_or_custom",
            "models": _tts_server_model_options(statuses.get("tts_server") or {}),
            "voices": [],
            "voice_endpoint": "/api/tts/models/{model}/voices",
            "supports_srt": True,
            "supports_jobs": True,
            "params": _provider_param_fields("tts_server"),
        },
        "windows": {
            "model_mode": "fixed",
            "voice_mode": "catalog_or_default",
            "models": [_catalog_option("windows", "Windows System.Speech")],
            "voices": _windows_voice_options(statuses.get("windows") or {}),
            "supports_srt": True,
            "supports_jobs": True,
            "params": _provider_param_fields("windows"),
        },
        "edge_online": {
            "model_mode": "fixed",
            "voice_mode": "custom",
            "models": [_catalog_option("edge_online", "Edge Online")],
            "voices": [
                _catalog_option("en-US-JennyNeural", "Jenny - en-US"),
                _catalog_option("en-US-GuyNeural", "Guy - en-US"),
                _catalog_option("en-US-AriaNeural", "Aria - en-US"),
            ],
            "supports_srt": True,
            "supports_jobs": True,
            "requires_online": True,
            "params": _provider_param_fields("edge_online"),
        },
        "piper": {
            "model_mode": "file_path",
            "voice_mode": "model_path",
            "models": piper_models,
            "voices": piper_models,
            "supports_srt": True,
            "supports_jobs": True,
            "requires_local_aux": True,
            "params": _provider_param_fields("piper"),
        },
    }


def provider_statuses() -> dict[str, dict[str, Any]]:
    return {
        "tts_server": _tts_server_status(),
        "windows": _windows_status(),
        "edge_online": _edge_status(),
        "piper": _piper_status(),
    }


def _profile_from_body(body: dict[str, Any]) -> dict[str, Any]:
    source: dict[str, Any] = bridge_tts_settings.resolve_project_profile({"mode": "global"})
    if isinstance(body.get("project_tts"), dict):
        source.update(bridge_tts_settings.resolve_project_profile(body.get("project_tts")))
    if isinstance(body.get("tts"), dict):
        source.update(bridge_tts_settings.resolve_project_profile(body.get("tts")))
    if isinstance(body.get("profile"), dict):
        source.update(body.get("profile") or {})
    for key in (
        "provider", "model", "voice", "output_format", "format",
        "allow_online", "fallback_order", "generate_srt", "srt_words_per_line", "srt_size",
    ):
        if key in body:
            source[key] = body[key]
    params: dict[str, Any] = {}
    if isinstance(source.get("params"), dict):
        params.update(source["params"])
    if isinstance(body.get("params"), dict):
        params.update(body["params"])
    if params:
        source["params"] = params
    return bridge_tts_settings.normalize_profile(source)


def mark_storage_reserved(body: dict[str, Any]) -> dict[str, Any]:
    """Mark an in-process provider request as covered by an outer reservation."""

    body["_storage_reservation_token"] = _STORAGE_RESERVATION_TOKEN
    return body


def request_from_body(body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        body = {}
    text = str(body.get("text") or "").strip()
    if not text:
        raise ValueError("text required")
    if len(text) > bridge_tts.TTS_MAX_TEXT_CHARS:
        raise ValueError(
            f"text has {len(text)} characters; limit is {bridge_tts.TTS_MAX_TEXT_CHARS}")
    profile = _profile_from_body(body)
    params = dict(profile.get("params") or {})
    if isinstance(body.get("params"), dict):
        params.update(body["params"])
    if profile.get("voice") and "voice" not in params:
        params["voice"] = profile["voice"]
    if profile.get("output_format") and "output_format" not in params:
        params["output_format"] = profile["output_format"]
    generate_srt = body.get("generate_srt", profile.get("generate_srt"))
    srt_words = body.get("srt_words_per_line", profile.get("srt_words_per_line"))
    srt_size = body.get("srt_size", profile.get("srt_size"))
    timeout = body.get("timeout", 120.0)
    try:
        timeout_value = max(5.0, min(300.0, float(timeout)))
    except (TypeError, ValueError):
        timeout_value = 120.0
    return {
        "text": text,
        "profile": profile,
        "params": params,
        "generate_srt": bool(generate_srt),
        "srt_words_per_line": max(1, min(20, int(float(srt_words or 4)))),
        "srt_size": str(srt_size or "base"),
        "timeout": timeout_value,
        "_storage_reserved": (
            body.get("_storage_reservation_token") is _STORAGE_RESERVATION_TOKEN
        ),
    }


def _candidate_providers(request: dict[str, Any]) -> list[str]:
    profile = request["profile"]
    primary = profile["provider"]
    fallback_order = [primary]
    for item in profile.get("fallback_order") or []:
        if item != primary:
            fallback_order.append(item)
    allow_online = bool(profile.get("allow_online", True))
    out: list[str] = []
    for provider in fallback_order:
        if provider not in bridge_tts_settings.PROVIDERS:
            continue
        if provider == "edge_online" and not allow_online:
            continue
        if provider not in out:
            out.append(provider)
    return out or [primary]


def _provider_ready(provider: str) -> tuple[bool, str]:
    # Generation admission must not build the full provider catalog.  The
    # catalog intentionally performs richer discovery (including Windows
    # voice enumeration and companion model lists), which can outlive a short
    # item deadline.  These readiness probes are the smallest bounded checks
    # needed before an actual submit; the submit itself remains authoritative.
    if provider == "tts_server":
        alive = bridge_tts.server_alive(timeout=2.0)
        auth = bridge_tts.auth_info()
        ready = bool(alive.get("alive") and auth.get("token_present"))
        status = {
            "ready": ready,
            "state": "ready" if ready else "offline_or_unconfigured",
            "details": "" if ready else "TTS companion is offline or its token is unavailable",
        }
    elif provider == "windows":
        ready = platform.system().lower() == "windows"
        status = {
            "ready": ready,
            "state": "ready" if ready else "unsupported_platform",
            "details": "" if ready else "Windows TTS requires native Windows",
        }
    elif provider == "edge_online":
        status = _edge_status()
    elif provider == "piper":
        status = _piper_status()
    else:
        status = {"ready": False, "state": "unknown_provider"}
    if bool(status.get("ready")):
        return True, ""
    state = status.get("state") or "not_ready"
    details = status.get("details") or ""
    if isinstance(details, dict):
        details = details.get("status_label") or details.get("error") or ""
    reason = f"{provider} is not ready ({state})"
    if details:
        reason += f": {details}"
    return False, reason


def dryrun(body: dict[str, Any]) -> dict[str, Any]:
    request = request_from_body(body)
    errors: list[str] = []
    for provider in _candidate_providers(request):
        ready, reason = _provider_ready(provider)
        if not ready:
            errors.append(reason)
            continue
        if provider == "tts_server":
            try:
                result = bridge_tts.dryrun(
                    request["profile"].get("model") or "edge",
                    text=request["text"],
                    params=request["params"],
                )
                if isinstance(result, dict):
                    result = dict(result)
                    result.setdefault("provider", "tts_server")
                    if errors:
                        result["skipped_providers"] = errors
                return result
            except Exception as exc:
                errors.append(f"tts_server dryrun failed: {exc}")
                continue
        text_len = len(request["text"])
        words = len(re.findall(r"\S+", request["text"]))
        estimated = max(1.0, words / 2.4)
        return {
            "provider": provider,
            "model": request["profile"].get("model") or "",
            "voice": request["profile"].get("voice") or "",
            "chunk_count": 1,
            "estimated_runtime_sec": round(estimated, 1),
            "text_len": text_len,
            "skipped_providers": errors,
            "output_format": request["profile"].get("output_format") or "wav",
        }
    raise TtsProviderUnavailable(
        "No configured TTS provider can estimate this request. " + " | ".join(errors),
        status=503,
    )


def list_jobs() -> list[dict[str, Any]]:
    with _jobs_lock:
        _reap_jobs_locked()
        local = [_copy_job(job) for job in _jobs.values()]
    companion = bridge_tts.list_jobs()
    return [job for job in (companion + local) if job]


def get_job(job_id: str) -> dict[str, Any] | None:
    with _jobs_lock:
        _reap_jobs_locked()
        job = _copy_job(_jobs.get(job_id))
    if job:
        return job
    return bridge_tts.get_job(job_id)


def cancel_job(job_id: str) -> dict[str, Any] | None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return bridge_tts.cancel_job(job_id)
        if job.get("status") not in TERMINAL_STATUSES:
            job["status"] = "cancel_requested"
            job["state"] = "cancel-requested"
            job["terminal"] = False
            job["phase"] = "cancelling"
            job["cancel_requested_at"] = job.get("cancel_requested_at") or _now()
            event = _cancel_events.get(job_id)
            future = _futures.get(job_id)
        else:
            event = None
            future = None
        snapshot = _copy_job(job)
    if event is not None:
        event.set()
    if future is not None:
        if future.cancel():
            _job_set(
                job_id,
                status="cancelled",
                phase="cancelled",
                error="cancelled before synthesis started",
                ended_at=_now(),
            )
            return get_job(job_id)
    return snapshot


def shutdown_jobs(timeout: float = 3.0) -> dict[str, Any]:
    """Cancel local synthesis jobs and reap every owned child process."""
    with _jobs_lock:
        futures = list(_futures.items())
        active_ids: list[str] = []
        for job_id, job in _jobs.items():
            if job.get("status") not in TERMINAL_STATUSES:
                active_ids.append(job_id)
                job.update(
                    status="cancel_requested",
                    state="cancel-requested",
                    terminal=False,
                    phase="shutdown-cancelling",
                    error="application shutdown",
                )
                event = _cancel_events.get(job_id)
                if event is not None:
                    event.set()
    _LOCAL_EXECUTOR.close_admission()
    queued = 0
    for job_id, future in futures:
        if future.cancel():
            queued += 1
            _job_set(
                job_id,
                status="cancelled",
                phase="shutdown",
                error="application shutdown",
                ended_at=_now(),
            )
    deadline = time.monotonic() + max(0.1, float(timeout))
    for _job_id, future in futures:
        if future.done():
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            future.result(timeout=remaining)
        except (concurrent.futures.TimeoutError, Exception):
            pass
    _LOCAL_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    with _jobs_lock:
        completed = sum(
            1 for job_id in active_ids
            if (_jobs.get(job_id) or {}).get("status") in TERMINAL_STATUSES
        )
    return {
        "cancel_requested": len(active_ids),
        "cancelled": completed,
        "queued_cancelled": queued,
        "unfinished": sum(1 for _job_id, future in futures if not future.done()),
    }


def generate_async(body: dict[str, Any]) -> dict[str, Any]:
    request = request_from_body(body)
    errors: list[str] = []
    for provider in _candidate_providers(request):
        ready, reason = _provider_ready(provider)
        if not ready:
            errors.append(reason)
            continue
        if provider == "tts_server":
            try:
                job = bridge_tts.generate_async(
                    model=request["profile"].get("model") or "edge",
                    text=request["text"],
                    params=request["params"],
                    generate_srt=bool(request["generate_srt"]),
                    srt_words_per_line=int(request["srt_words_per_line"]),
                    srt_size=str(request["srt_size"]),
                    timeout=float(request["timeout"]),
                    storage_reserved=bool(request.get("_storage_reserved")),
                )
                job["provider"] = "tts_server"
                if errors:
                    job["fallback_notes"] = errors
                return job
            except Exception as exc:
                if int(getattr(exc, "status", 0) or 0) == 507:
                    raise TtsProviderError(
                        str(exc), status=507, provider="tts_server"
                    ) from exc
                errors.append(f"tts_server submit failed: {exc}")
                continue
        job = _submit_local(provider, request)
        if errors:
            _job_set(job["id"], fallback_notes=list(errors))
            job = get_job(job["id"]) or job
        return job
    raise TtsProviderUnavailable(
        "No configured TTS provider could start. " + " | ".join(errors),
        status=503,
    )


def generate_sync(body: dict[str, Any]) -> dict[str, Any]:
    request = request_from_body(body)
    return generate_controlled(
        body,
        deadline=time.monotonic() + float(request["timeout"]),
        max_attempts=TTS_BATCH_COMPAT_ATTEMPTS,
    )


def _cancel_and_confirm_provider_job(job_id: str, wait_seconds: float) -> bool:
    deadline = time.monotonic() + max(0.1, float(wait_seconds))
    cancel_job(job_id)
    while time.monotonic() < deadline:
        snapshot = get_job(job_id) or {}
        if str(snapshot.get("status") or "").lower() in TERMINAL_STATUSES:
            return True
        time.sleep(0.025)
    snapshot = get_job(job_id) or {}
    return str(snapshot.get("status") or "").lower() in TERMINAL_STATUSES


def generate_controlled(
    body: dict[str, Any],
    *,
    cancel: threading.Event | Any | None = None,
    deadline: float | None = None,
    max_attempts: int = 4,
    on_attempt: Any = None,
) -> dict[str, Any]:
    """Generate with one shared attempt/deadline/cancellation budget.

    Unlike the compatibility ``generate_sync`` helper, this is designed for a
    parent batch worker: every fallback is accounted, cancellation is forwarded
    to the active provider job, and no provider can reset the parent deadline.
    """
    request = request_from_body(body)
    now = time.monotonic()
    item_deadline = min(
        deadline if deadline is not None else now + float(request["timeout"]),
        now + float(request["timeout"]),
    )
    limit = max(1, min(16, int(max_attempts or 1)))
    attempts: list[dict[str, Any]] = []

    def cancelled() -> bool:
        try:
            return bool(cancel is not None and cancel.is_set())
        except Exception:
            return False

    def report(provider: str, state: str, message: str = "") -> None:
        if callable(on_attempt):
            try:
                on_attempt(provider, len(attempts), state, _safe_error(message, 512))
            except Exception:
                pass

    for provider in _candidate_providers(request):
        if len(attempts) >= limit:
            break
        if cancelled():
            exc = TtsGenerationCanceled("TTS batch cancellation requested", status=409)
            setattr(exc, "attempts", attempts)
            raise exc
        if time.monotonic() >= item_deadline:
            break
        attempt = {
            "provider": provider,
            "number": len(attempts) + 1,
            "state": "checking",
            "started_at": _now(),
        }
        attempts.append(attempt)
        report(provider, "checking")
        ready, reason = _provider_ready(provider)
        if not ready:
            attempt.update(state="skipped", message=_safe_error(reason, 512), ended_at=_now())
            report(provider, "skipped", reason)
            continue
        if cancelled():
            exc = TtsGenerationCanceled("TTS batch cancellation requested", status=409)
            setattr(exc, "attempts", attempts)
            raise exc
        if time.monotonic() >= item_deadline:
            attempt.update(
                state="timed-out",
                message="item deadline expired during provider readiness check",
                ended_at=_now(),
            )
            report(provider, "timed-out", str(attempt["message"]))
            break
        try:
            if provider == "tts_server":
                job = bridge_tts.generate_async(
                    model=request["profile"].get("model") or "edge",
                    text=request["text"],
                    params=request["params"],
                    generate_srt=bool(request["generate_srt"]),
                    srt_words_per_line=int(request["srt_words_per_line"]),
                    srt_size=str(request["srt_size"]),
                    timeout=max(5.0, item_deadline - time.monotonic()),
                    deadline=item_deadline,
                    cancel=cancel,
                    storage_reserved=bool(request.get("_storage_reserved")),
                )
            else:
                job = _submit_local(provider, request)
        except Exception as exc:
            message = _safe_error(exc, 512)
            attempt.update(state="submit-failed", message=message, ended_at=_now())
            report(provider, "submit-failed", message)
            if int(getattr(exc, "status", 0) or 0) == 507:
                storage_error = TtsProviderError(
                    message, status=507, provider=provider
                )
                setattr(storage_error, "attempts", attempts)
                raise storage_error from exc
            continue

        provider_job_id = str(job.get("id") or "")
        attempt.update(state="running", job_id=provider_job_id)
        report(provider, "running")
        while True:
            snapshot = get_job(provider_job_id) or {}
            status = str(snapshot.get("status") or "").lower()
            if status in TERMINAL_STATUSES:
                if status == "done":
                    attempt.update(state="succeeded", ended_at=_now())
                    snapshot["provider"] = provider
                    snapshot["attempts"] = attempts
                    fallback_notes = [
                        _safe_error(
                            f"{row.get('provider')}: {row.get('state')}"
                            + (f" ({row.get('message')})" if row.get("message") else ""),
                            512,
                        )
                        for row in attempts[:-1]
                    ]
                    if fallback_notes:
                        # Keep the legacy user-visible accounting field while
                        # attempts remains the canonical structured contract.
                        snapshot["fallback_notes"] = fallback_notes
                    report(provider, "succeeded")
                    return snapshot
                message = _safe_error(
                    snapshot.get("error") or snapshot.get("message") or status,
                    512,
                )
                attempt.update(state="canceled" if status == "cancelled" else "failed",
                               message=message, ended_at=_now())
                report(provider, attempt["state"], message)
                break

            if cancelled():
                confirmed = _cancel_and_confirm_provider_job(
                    provider_job_id, cancellation_limits().forced_process_seconds)
                if not confirmed:
                    attempt.update(
                        state="cancel-unconfirmed",
                        message="provider cancellation was not confirmed",
                        ended_at=_now(),
                    )
                    exc = TtsCancellationUnconfirmed(
                        "TTS provider cancellation was not confirmed within its bound",
                        status=504,
                        provider=provider,
                    )
                    setattr(exc, "attempts", attempts)
                    raise exc
                attempt.update(state="canceled", ended_at=_now())
                exc = TtsGenerationCanceled("TTS batch cancellation requested", status=409, provider=provider)
                setattr(exc, "attempts", attempts)
                raise exc

            if time.monotonic() >= item_deadline:
                confirmed = _cancel_and_confirm_provider_job(
                    provider_job_id, cancellation_limits().forced_process_seconds)
                if confirmed:
                    attempt.update(
                        state="timed-out", message="item deadline expired", ended_at=_now())
                    report(provider, "timed-out", "item deadline expired")
                else:
                    attempt.update(
                        state="cancel-unconfirmed",
                        message="item deadline expired and provider cancellation was not confirmed",
                        ended_at=_now(),
                    )
                    exc = TtsCancellationUnconfirmed(
                        "TTS item timed out and provider cancellation was not confirmed",
                        status=504,
                        provider=provider,
                    )
                    setattr(exc, "attempts", attempts)
                    raise exc
                break
            if cancel is not None and hasattr(cancel, "wait"):
                try:
                    cancel.wait(LOCAL_POLL_INTERVAL_SECS)
                except Exception:
                    time.sleep(LOCAL_POLL_INTERVAL_SECS)
            else:
                time.sleep(LOCAL_POLL_INTERVAL_SECS)

    summary = " | ".join(
        f"{row.get('provider')}: {row.get('state')}"
        + (f" ({row.get('message')})" if row.get("message") else "")
        for row in attempts
    )
    exc = TtsProviderUnavailable(
        "No configured TTS provider completed generation. " + summary,
        status=503,
    )
    setattr(exc, "attempts", attempts)
    raise exc


def _submit_local(provider: str, request: dict[str, Any]) -> dict[str, Any]:
    job = _job_make(request, provider)
    with _jobs_lock:
        _reap_jobs_locked()
        active = sum(1 for item in _jobs.values() if item.get("status") not in TERMINAL_STATUSES)
        if active >= LOCAL_MAX_ACTIVE_JOBS:
            raise TtsProviderError(
                f"TTS queue full ({active}/{LOCAL_MAX_ACTIVE_JOBS} active)",
                status=409,
                provider=provider,
            )
        _jobs[job["id"]] = job
        _cancel_events[job["id"]] = threading.Event()

    deliver_dir = LOCAL_OUT_DIR / job["id"]
    if not bool(request.get("_storage_reserved")):
        reservation = bridge_storage.reserve_storage(
            "cache",
            deliver_dir,
            bridge_tts.TTS_JOB_STORAGE_BUDGET_BYTES,
            owner=f"tts-local:{provider}:{job['id']}",
        )
        try:
            reservation.acquire()
        except bridge_storage.StorageError as exc:
            reservation.release()
            with _jobs_lock:
                _jobs.pop(job["id"], None)
                _cancel_events.pop(job["id"], None)
            raise TtsProviderError(
                f"TTS storage budget rejected: {exc}",
                status=507,
                provider=provider,
            ) from exc
        except Exception:
            reservation.release()
            with _jobs_lock:
                _jobs.pop(job["id"], None)
                _cancel_events.pop(job["id"], None)
            raise
        with _jobs_lock:
            _storage_reservations[job["id"]] = reservation
    try:
        future = _LOCAL_EXECUTOR.submit(
            _run_local_job,
            job["id"],
            provider,
            copy.deepcopy(request),
            owner=f"tts-local:{provider}:{job['id']}",
        )
    except AdmissionRejected as exc:
        reservation = None
        with _jobs_lock:
            _jobs.pop(job["id"], None)
            _cancel_events.pop(job["id"], None)
            reservation = _storage_reservations.pop(job["id"], None)
        if reservation is not None:
            reservation.release()
        raise TtsProviderError(
            str(exc),
            status=exc.status,
            provider=provider,
        ) from exc
    with _jobs_lock:
        _futures[job["id"]] = future

    def release(_future: concurrent.futures.Future[Any]) -> None:
        with _jobs_lock:
            _futures.pop(job["id"], None)

    future.add_done_callback(release)
    return get_job(job["id"]) or job


def _run_local_job(job_id: str, provider: str, request: dict[str, Any]) -> None:
    deliver_dir = LOCAL_OUT_DIR / job_id
    with bridge_storage.active_path_lease(
        f"tts-local:{provider}:{job_id}", (deliver_dir,)
    ):
        _run_local_job_impl(job_id, provider, request, deliver_dir)


def _run_local_job_impl(
    job_id: str,
    provider: str,
    request: dict[str, Any],
    deliver_dir: Path,
) -> None:
    try:
        with _jobs_lock:
            cancel = _cancel_events.get(job_id)
        if cancel is not None and cancel.is_set():
            raise TtsGenerationCanceled("TTS cancelled before synthesis", status=409, provider=provider)
        _job_set(job_id, status="running", phase="synthesizing", message=f"{provider} generating speech")
        if shutil.disk_usage(LOCAL_OUT_DIR).free < bridge_tts.TTS_MIN_FREE_BYTES + bridge_tts.TTS_MAX_AUDIO_BYTES:
            raise TtsProviderError("not enough free space for TTS output", status=507, provider=provider)
        deliver_dir.mkdir(parents=True, exist_ok=True)
        if provider == "windows":
            audio = _generate_windows(job_id, request, deliver_dir)
        elif provider == "edge_online":
            audio = _generate_edge_online(job_id, request, deliver_dir)
        elif provider == "piper":
            audio = _generate_piper(job_id, request, deliver_dir)
        else:
            raise TtsProviderError(f"unsupported provider: {provider}", status=400, provider=provider)
        if cancel is not None and cancel.is_set():
            raise TtsGenerationCanceled("TTS cancelled after synthesis", status=409, provider=provider)
        bridge_tts.validate_audio_file(audio, max_bytes=bridge_tts.TTS_MAX_AUDIO_BYTES)
        _finalize_local_success(job_id, provider, request, audio, deliver_dir)
    except TtsGenerationCanceled as exc:
        shutil.rmtree(deliver_dir, ignore_errors=True)
        _job_set(
            job_id,
            status="cancelled",
            phase="cancelled",
            error=str(exc),
            ended_at=_now(),
        )
    except Exception as exc:
        shutil.rmtree(deliver_dir, ignore_errors=True)
        log.warning("tts provider job failed (%s/%s): %s", provider, job_id, exc)
        with _jobs_lock:
            cancel = _cancel_events.get(job_id)
        if cancel is not None and cancel.is_set():
            _job_set(
                job_id,
                status="cancelled",
                phase="cancelled",
                error="TTS cancelled",
                ended_at=_now(),
            )
        else:
            _job_set(
                job_id,
                status="error",
                phase="error",
                error=_safe_error(exc, 1024),
                ended_at=_now(),
            )
    finally:
        with _jobs_lock:
            _processes.pop(job_id, None)


def job_metrics() -> dict[str, Any]:
    with _jobs_lock:
        _reap_jobs_locked()
        active = sum(1 for job in _jobs.values() if job.get("status") not in TERMINAL_STATUSES)
        reserved_bytes = sum(
            reservation.size for reservation in _storage_reservations.values()
        )
        return {
            "retained_local": len(_jobs),
            "active_local": active,
            "processes": len(_processes),
            "futures": len(_futures),
            "storage_reservations": len(_storage_reservations),
            "storage_reserved_bytes": reserved_bytes,
            "history_limit": LOCAL_MAX_RETAINED_JOBS,
            "history_ttl_seconds": LOCAL_JOB_TTL_SECONDS,
            "executor": _LOCAL_EXECUTOR.metrics(),
        }


def _coerce_rate(params: dict[str, Any]) -> int:
    value = params.get("windows_rate", params.get("rate", None))
    if value is None and "speed" in params:
        try:
            speed = float(params.get("speed"))
            return max(-10, min(10, int(round((speed - 1.0) * 10))))
        except (TypeError, ValueError):
            return 0
    try:
        return max(-10, min(10, int(round(float(value)))))
    except (TypeError, ValueError):
        return 0


def _coerce_volume(params: dict[str, Any]) -> int:
    value = params.get("windows_volume", params.get("volume_percent", params.get("volume", 100)))
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 100
    if 0.0 <= number <= 1.0:
        number *= 100.0
    return max(0, min(100, int(round(number))))


def _windows_synth_script() -> str:
    return r"""
param([Parameter(Mandatory=$true)][string]$PayloadPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$payload = Get-Content -Raw -LiteralPath $PayloadPath | ConvertFrom-Json
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $voice = [string]$payload.voice
  if ($voice) {
    $voiceNames = @{}
    foreach ($item in $synth.GetInstalledVoices()) {
      if ($item.Enabled) { $voiceNames[$item.VoiceInfo.Name] = $true }
    }
    if ($voiceNames.ContainsKey($voice)) {
      $synth.SelectVoice($voice)
    }
  }
  $synth.Rate = [Math]::Max(-10, [Math]::Min(10, [int]$payload.rate))
  $synth.Volume = [Math]::Max(0, [Math]::Min(100, [int]$payload.volume))
  $synth.SetOutputToWaveFile([string]$payload.output)
  $synth.Speak([string]$payload.text) | Out-Null
  $synth.SetOutputToNull()
} finally {
  $synth.Dispose()
}
"""


def _generate_windows(job_id: str, request: dict[str, Any], deliver_dir: Path) -> Path:
    params = request["params"]
    out_wav = deliver_dir / f"{job_id}.wav"
    payload = {
        "text": request["text"],
        "voice": params.get("voice") or request["profile"].get("voice") or "",
        "rate": _coerce_rate(params),
        "volume": _coerce_volume(params),
        "output": str(out_wav),
    }
    payload_path = deliver_dir / "windows_payload.json"
    script_path = deliver_dir / "windows_synth.ps1"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    script_path.write_text(_windows_synth_script(), encoding="utf-8")
    cmd = [
        _power_shell_exe(),
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
        "-PayloadPath",
        str(payload_path),
    ]
    try:
        result = _run_job_process(
            job_id,
            "windows",
            cmd,
            timeout=max(30.0, min(300.0, float(request.get("timeout") or 120.0))),
        )
    finally:
        for temporary in (payload_path, script_path):
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    if result.returncode != 0:
        raise TtsProviderError(
            f"Windows TTS process exited with code {result.returncode}; "
            "provider diagnostic output omitted",
            status=500,
            provider="windows",
        )
    bridge_tts.validate_audio_file(out_wav, max_bytes=bridge_tts.TTS_MAX_AUDIO_BYTES)
    return _maybe_transcode(job_id, out_wav, request)


def _generate_edge_online(job_id: str, request: dict[str, Any], deliver_dir: Path) -> Path:
    if importlib.util.find_spec("edge_tts") is None:
        raise TtsProviderUnavailable("edge-tts is not installed", status=503, provider="edge_online")
    out_mp3 = deliver_dir / f"{job_id}.mp3"
    voice = request["params"].get("voice") or request["profile"].get("voice") or "en-US-JennyNeural"
    text_path = deliver_dir / "edge_input.txt"
    text_path.write_text(request["text"], encoding="utf-8", newline="\n")
    cmd = [
        sys.executable,
        "-m",
        "edge_tts",
        "--voice",
        str(voice),
        "--file",
        str(text_path),
        "--write-media",
        str(out_mp3),
    ]
    try:
        result = _run_job_process(
            job_id,
            "edge_online",
            cmd,
            timeout=max(30.0, min(300.0, float(request.get("timeout") or 120.0))),
        )
    finally:
        try:
            text_path.unlink(missing_ok=True)
        except OSError:
            pass
    if result.returncode != 0:
        raise TtsProviderError(
            f"Edge TTS process exited with code {result.returncode}; "
            "provider diagnostic output omitted",
            status=500,
            provider="edge_online",
        )
    bridge_tts.validate_audio_file(out_mp3, max_bytes=bridge_tts.TTS_MAX_AUDIO_BYTES)
    return _maybe_transcode(job_id, out_mp3, request)


def _piper_binary() -> str:
    candidates = _piper_binary_candidates()
    if not candidates:
        raise TtsProviderUnavailable("Piper executable not found", status=503, provider="piper")
    return candidates[0]


def _piper_model(request: dict[str, Any]) -> str:
    params = request.get("params") or {}
    model = str(params.get("model_path") or request["profile"].get("model") or "").strip()
    if model and Path(model).is_file():
        return str(Path(model).resolve())
    candidates = _piper_model_candidates()
    if candidates:
        return candidates[0]
    raise TtsProviderUnavailable("Piper voice model not found", status=503, provider="piper")


def _generate_piper(job_id: str, request: dict[str, Any], deliver_dir: Path) -> Path:
    out_wav = deliver_dir / f"{job_id}.wav"
    cmd = [
        _piper_binary(),
        "--model",
        _piper_model(request),
        "--output_file",
        str(out_wav),
    ]
    result = _run_job_process(
        job_id,
        "piper",
        cmd,
        input_text=request["text"],
        timeout=max(30.0, min(300.0, float(request.get("timeout") or 120.0))),
    )
    if result.returncode != 0:
        raise TtsProviderError(
            f"Piper TTS process exited with code {result.returncode}; "
            "provider diagnostic output omitted",
            status=500,
            provider="piper",
        )
    bridge_tts.validate_audio_file(out_wav, max_bytes=bridge_tts.TTS_MAX_AUDIO_BYTES)
    return _maybe_transcode(job_id, out_wav, request)


def _maybe_transcode(job_id: str, source: Path, request: dict[str, Any]) -> Path:
    target_format = (request["profile"].get("output_format") or "wav").lower()
    if target_format not in {ext[1:] for ext in KNOWN_AUDIO_EXTS}:
        target_format = "wav"
    if source.suffix.lower() == f".{target_format}":
        return source
    if not have_ffmpeg():
        raise TtsProviderUnavailable(
            f"ffmpeg is required to create .{target_format} TTS output",
            status=503,
        )
    target = source.with_name(f"{job_id}.{target_format}")
    cmd = [
        ffmpeg_cmd(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
        str(target),
    ]
    result = _run_job_process(
        job_id,
        "ffmpeg",
        cmd,
        timeout=min(120.0, float(request.get("timeout") or 120.0)),
    )
    if result.returncode != 0:
        raise TtsProviderError(
            (result.stderr or result.stdout or "ffmpeg transcode failed").strip(), status=500)
    bridge_tts.validate_audio_file(target, max_bytes=bridge_tts.TTS_MAX_AUDIO_BYTES)
    return target


def _audio_info(path: Path, job_id: str = "") -> dict[str, Any]:
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as handle:
                frames = handle.getnframes()
                rate = handle.getframerate()
                channels = handle.getnchannels()
                duration = frames / float(rate) if rate else 0.0
                return {
                    "duration_sec": duration,
                    "sample_rate": rate,
                    "channels": channels,
                }
        except Exception as exc:
            log.info("tts provider: wav info failed (%s): %s", path, exc)
    try:
        if job_id:
            proc = _run_job_process(
                job_id,
                "ffprobe",
                [
                    ffprobe_cmd(),
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration:stream=sample_rate,channels",
                    "-of",
                    "json",
                    str(path),
                ],
                timeout=20,
            )
        else:
            proc = _run_quiet(
            [
                ffprobe_cmd(),
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=sample_rate,channels",
                "-of",
                "json",
                str(path),
            ],
            timeout=20,
            )
        if proc.returncode != 0 or not proc.stdout:
            return {}
        data = json.loads(proc.stdout)
        streams = data.get("streams") if isinstance(data, dict) else []
        first_stream = streams[0] if isinstance(streams, list) and streams else {}
        fmt = data.get("format") if isinstance(data, dict) else {}
        duration = 0.0
        try:
            duration = float((fmt or {}).get("duration") or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        return {
            "duration_sec": duration,
            "sample_rate": int(float((first_stream or {}).get("sample_rate") or 0)),
            "channels": int((first_stream or {}).get("channels") or 0),
        }
    except Exception as exc:
        log.info("tts provider: ffprobe info failed (%s): %s", path, exc)
    return {}


def _codec_for_ext(ext: str) -> str:
    return {
        ".wav": "pcm_s16le",
        ".mp3": "mp3",
        ".ogg": "vorbis",
        ".flac": "flac",
        ".m4a": "aac",
    }.get(ext.lower(), "")


def _format_srt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _write_simple_timing(
    text: str,
    duration: float,
    deliver_dir: Path,
    job_id: str,
    words_per_line: int,
) -> tuple[Path, Path, list[dict[str, Any]]]:
    words = re.findall(r"\S+", text)
    duration = max(0.1, float(duration or 0.1))
    per_word = duration / max(1, len(words))
    word_items = [
        {"word": word, "start": round(i * per_word, 3), "end": round((i + 1) * per_word, 3)}
        for i, word in enumerate(words)
    ]
    lines: list[str] = []
    cue_index = 1
    group_size = max(1, min(20, int(words_per_line or 4)))
    if not words:
        words = [text.strip() or "..."]
        group_size = 1
    for start_index in range(0, len(words), group_size):
        chunk = words[start_index:start_index + group_size]
        start = start_index * per_word
        end = min(duration, (start_index + len(chunk)) * per_word)
        lines.extend([
            str(cue_index),
            f"{_format_srt_time(start)} --> {_format_srt_time(max(end, start + 0.1))}",
            " ".join(chunk),
            "",
        ])
        cue_index += 1
    srt_path = deliver_dir / f"{job_id}.srt"
    timing_path = deliver_dir / f"{job_id}_timing.json"
    srt_path.write_text("\n".join(lines), encoding="utf-8")
    timing_path.write_text(
        json.dumps({"text": text, "language": "", "words": word_items}, indent=2),
        encoding="utf-8",
    )
    return srt_path, timing_path, word_items


def _finalize_local_success(
    job_id: str,
    provider: str,
    request: dict[str, Any],
    audio: Path,
    deliver_dir: Path,
) -> None:
    with _jobs_lock:
        cancel = _cancel_events.get(job_id)
    if cancel is not None and cancel.is_set():
        raise TtsGenerationCanceled("TTS cancelled before finalization", status=409, provider=provider)
    bridge_tts.validate_audio_file(audio, max_bytes=bridge_tts.TTS_MAX_AUDIO_BYTES)
    info = _audio_info(audio, job_id)
    if not info or float(info.get("duration_sec") or 0.0) <= 0:
        raise TtsProviderError("generated TTS audio has no readable duration", status=422, provider=provider)
    duration = float(info.get("duration_sec") or 0.0)
    sample_rate = int(info.get("sample_rate") or 0)
    channels = int(info.get("channels") or 0)
    srt_path: Path | None = None
    timing_path: Path | None = None
    words: list[dict[str, Any]] | None = None
    if request.get("generate_srt"):
        srt_path, timing_path, words = _write_simple_timing(
            request["text"],
            duration,
            deliver_dir,
            job_id,
            int(request.get("srt_words_per_line") or 4),
        )
    audio_codec = _codec_for_ext(audio.suffix)
    meta = {
        "filename": audio.name,
        "size": audio.stat().st_size,
        "duration": duration,
        "width": 0,
        "height": 0,
        "codec": audio_codec,
        "audio_codec": audio_codec,
        "fps": 0,
        "has_audio": True,
        "media_type": "audio",
    }
    ref = register_ref(str(audio.resolve()), meta)
    item = dict(
        meta,
        ref=ref,
        path=str(audio.resolve()),
        original=str(audio.resolve()),
        generated=True,
        source="tts",
        provider=provider,
        tts_job_id=job_id,
        sample_rate=sample_rate,
        channels=channels,
    )
    if cancel is not None and cancel.is_set():
        raise TtsGenerationCanceled("TTS cancelled during finalization", status=409, provider=provider)
    _job_set(
        job_id,
        status="done",
        phase="done",
        message="ready",
        item=item,
        audio_path=str(audio.resolve()),
        srt_path=str(srt_path.resolve()) if srt_path else None,
        timing_path=str(timing_path.resolve()) if timing_path else None,
        words=words,
        duration=duration,
        ended_at=_now(),
    )


__all__ = [
    "TtsProviderError",
    "TtsProviderUnavailable",
    "TtsGenerationCanceled",
    "TtsCancellationUnconfirmed",
    "provider_statuses",
    "provider_capabilities",
    "windows_voices",
    "request_from_body",
    "dryrun",
    "generate_async",
    "generate_sync",
    "generate_controlled",
    "get_job",
    "list_jobs",
    "cancel_job",
]
