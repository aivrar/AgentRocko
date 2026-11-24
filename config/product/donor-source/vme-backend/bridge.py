"""HTTP server for the Video Maker Editor app.

Serves the web UI, media reference endpoints, project APIs, audio generation,
rendering, and the video tool registry.
"""
from __future__ import annotations

import atexit
import concurrent.futures
import contextlib
import copy
import ipaddress
import json
import logging
import math
import mimetypes
import os
import base64
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse, urlsplit

from bridge_portable_env import redirect_portable_process_environment

redirect_portable_process_environment()

# The packaged watchdog already launches Python with ``-B``. Apply the same
# source-hygiene rule to direct ``python bridge.py`` development launches
# before importing any app modules, so bytecode never lands in the checkout.
sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

import bridge_core as core
import bridge_runtime
import bridge_http
from bridge_api_contract import _openapi_payload
from bridge_core import (
    CACHE_DIR, DATA_DIR, EXPORTS_DIR, PROJECTS_DIR, SCRIPT_DIR, SESSION_TOKEN, WEB_DIR,
    check_auth, distro_name, kill_child_processes, log,
    list_refs, register_ref, resolve_ref, to_wsl_path, unregister_ref,
    warm_caps_async, warm_ffmpeg_async,
)
import discovery
import bridge_tools  # noqa: F401  (registers @tool decorators on import)
import bridge_project
import bridge_beats
import bridge_models
import bridge_acquisition
import bridge_storage
import bridge_gpu
import bridge_ai_skills
import bridge_codex_provider
import bridge_codex_login
import bridge_grok_login
import bridge_ai_media
import bridge_ai_production
import bridge_llm_providers
import bridge_llm_settings
import bridge_llm_credentials
import bridge_orchestrator
import bridge_suite_companions
import bridge_tts
import bridge_tts_providers
import bridge_tts_settings
import bridge_tts_workflow
from bridge_services import (
    FFmpegRenderService,
    OrchestratorService,
    ProjectRepository,
    ProjectService,
    RenderJobService,
)
from bridge_tools import TOOLS
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    JobRegistry,
    JobState,
    SHUTDOWN_REGISTRY,
    body_policy_for,
    bounded_diagnostic,
    bounded_exception,
    config_summary,
    config_warnings,
    env_bool,
    env_float,
    env_int,
    register_metric_source,
    register_personal_value,
    resource_metrics,
    run_process,
    stop_all_admission,
    terminate_all_children,
    validate_json_shape,
    validate_route_complexity,
)

class _AudioGenUnavailable:
    class AudioBusyError(RuntimeError):
        pass

    STYLES: dict = {}

    def __init__(self, error: Exception):
        self.error = str(error)

    def setup_status(self) -> dict:
        return {"ready": False, "installed": False, "error": self.error}

    def warm_async(self) -> bool:
        return False

    def list_styles(self, *_, **__) -> list:
        return []

    def list_installed_soundfonts(self) -> list:
        return []

    def list_available_extras(self) -> dict:
        return {}

    def get_install_job(self, job_id=None):
        return None

    def get_latest_install_job(self):
        return None

    def reset_install(self) -> bool:
        return False

    def teardown_synth_pool(self) -> int:
        return 0

    def synth_pool_metrics(self) -> dict:
        return {"workers": 0, "estimated_bytes": 0, "unavailable": True}

    def install_async(self):
        raise RuntimeError(f"audiogen unavailable: {self.error}")

    def install_extra_soundfont_async(self, key, source_path=None):
        del source_path
        raise RuntimeError(f"audiogen unavailable: {self.error}")

    def rollback_soundfont(self, key="default"):
        raise RuntimeError(f"audiogen unavailable: {self.error}")

    def rollback_python_dependencies(self):
        raise RuntimeError(f"audiogen unavailable: {self.error}")

    def install_job_metrics(self):
        return {"retained": 0, "active": 0, "unavailable": True}

    def cancel_install_job(self, job_id):
        return None

    def shutdown_install_jobs(self, timeout=3.0):
        return {"queued_cancelled": 0, "remaining": 0}

    def generate(self, *args, **kwargs):
        raise RuntimeError(f"audiogen unavailable: {self.error}")

    def generate_random(self, *args, **kwargs):
        raise RuntimeError(f"audiogen unavailable: {self.error}")


class _LazyAudioGen:
    """Import audiogen only when audio generation endpoints need it."""

    def __init__(self):
        self._module = None
        self._error: Exception | None = None
        self._lock = threading.RLock()

    def _load(self):
        with self._lock:
            if self._module is not None:
                return self._module
            if self._error is not None:
                return _AudioGenUnavailable(self._error)
            try:
                import audiogen as module
                self._module = module
                return module
            except Exception as exc:
                self._error = exc
                log.warning("audiogen unavailable; audio generation endpoints will report not ready: %s", exc)
                return _AudioGenUnavailable(exc)

    def __getattr__(self, name: str):
        return getattr(self._load(), name)


bridge_audiogen = _LazyAudioGen()


def _parse_port(raw: str | None, default: int = 8764) -> int:
    """Coerce BRIDGE_PORT to a valid 1-65535 int. Garbage falls back to default
    with a log warning rather than crashing the bridge at import time."""
    if not raw:
        return default
    try:
        p = int(raw)
    except (TypeError, ValueError):
        log.warning("BRIDGE_PORT=%r not an int; using default %d", raw, default)
        return default
    if not (1 <= p <= 65535):
        log.warning("BRIDGE_PORT=%d out of range; using default %d", p, default)
        return default
    return p


def _json_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off", ""}:
            return False
    return default


PORT = env_int("BRIDGE_PORT", 8764, 1, 65535)


def _coerce_tts_int_param(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        match = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(?:hz|%)?\s*$", value, re.I)
        if match:
            number = float(match.group(1))
            if number.is_integer():
                return int(number)
    return value


def _normalize_tts_params(params: dict) -> dict:
    normalized = dict(params or {})
    for key in ("pitch", "volume"):
        if key in normalized:
            normalized[key] = _coerce_tts_int_param(normalized[key])
    return normalized


_SRT_IMPORT_TS_RE = re.compile(
    r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)"
)


def _srt_text_to_cues(raw: str) -> list[dict]:
    cues: list[dict] = []
    for block in re.split(r"\r?\n\r?\n", str(raw or "").strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_index = next((idx for idx, line in enumerate(lines) if "-->" in line), -1)
        if ts_index < 0:
            continue
        match = _SRT_IMPORT_TS_RE.search(lines[ts_index])
        if not match:
            continue
        text = " ".join(lines[ts_index + 1:]).strip()
        if not text:
            continue
        g = match.groups()
        h1, m1, s1 = int(g[0]), int(g[1]), int(g[2])
        h2, m2, s2 = int(g[4]), int(g[5]), int(g[6])
        # Scale the fractional component by its digit count, not a fixed /1000.
        # A 2-digit ",50" is centiseconds (0.50s), not 0.050s; a 1-digit ",5"
        # is 0.5s. The old fixed /1000.0 mistimed any non-3-digit fraction
        # (some VTT-ish exporters emit them). (Audit L7)
        frac1, frac2 = g[3], g[7]
        start = h1 * 3600 + m1 * 60 + s1 + int(frac1) / (10 ** len(frac1))
        end = h2 * 3600 + m2 * 60 + s2 + int(frac2) / (10 ** len(frac2))
        if end <= start:
            continue
        cues.append({"start": start, "end": end, "text": text})
    return cues


def _subtitle_text_style(raw: dict | None = None) -> dict:
    style = {
        "font_family": "Segoe UI",
        "font_size": 38,
        "color": "#ffffff",
        "box": True,
        "box_color": "#000000",
        "box_opacity": 0.35,
        "align": "center",
        "valign": "bottom",
        "stroke": True,
        "stroke_color": "#000000",
        "stroke_width": 2,
        "shadow": True,
    }
    if isinstance(raw, dict):
        style.update(raw)
    return style


def _subtitle_cues_to_clips(
    cues: list[dict],
    *,
    track: int = 0,
    start_offset_s: float = 0.0,
    style: dict | None = None,
) -> list[dict]:
    try:
        track_num = int(track)
    except (TypeError, ValueError):
        track_num = 0
    try:
        offset = float(start_offset_s)
    except (TypeError, ValueError):
        offset = 0.0
    text_style = _subtitle_text_style(style)
    clips: list[dict] = []
    for idx, cue in enumerate(cues):
        try:
            start = float(cue.get("start", 0)) + offset
            end = float(cue.get("end", 0)) + offset
        except (TypeError, ValueError):
            continue
        text = str(cue.get("text") or "").strip()
        if not text or end <= start:
            continue
        clips.append({
            "type": "text",
            "text": text,
            "start": round(start, 3),
            "end": round(end, 3),
            "start_at": round(start, 3),
            "track": track_num,
            "text_style": dict(text_style),
            "source": "subtitle",
            "subtitle_index": idx,
        })
    return clips


class _RequestBodyError(Exception):
    """Raised by _read_json when the request body can't be read. Carries an
    HTTP status so the dispatcher emits exactly ONE response. (Audit M1: the
    old code wrote a response *inside* _read_json then returned {}, so callers
    proceeded and wrote a SECOND response onto the same socket.)"""

    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


# Concurrent media-probe ffmpeg/ffprobe invocations are capped by
# bridge_core.MEDIA_PROBE_SEM, acquired inside probe_video / thumbnail_data_url
# / waveform_peaks so the direct media routes AND the /api/tool/* routes share
# ONE limit (audit L9 — the cap used to live here and the tool routes bypassed
# it). Registration and render preparation share bridge_tools' bounded pool.

# Bounded executor for /api/tool/* dispatch. Without this, every tool
# invocation runs on the request handler thread; a hung tool keeps that
# thread alive forever and (combined with ThreadingMixIn unbounded
# request threads) accumulates into a thread/fd leak. The executor caps
# concurrency *and* gives us a deadline knob: ``future.result(timeout=…)``
# bails the request thread cleanly if the tool exceeds its budget.
_TOOL_EXEC_LIMIT = env_int(
    "VME_TOOL_WORKERS",
    max(2, min(8, (os.cpu_count() or 4) // 2)),
    1,
    32,
)
_TOOL_EXECUTOR = BoundedExecutor(
    "bridge-tool",
    max_workers=_TOOL_EXEC_LIMIT,
    max_queue=env_int("VME_TOOL_QUEUE", 16, 0, 256),
)
_PROVIDER_EXECUTOR = BoundedExecutor(
    "ai-provider",
    max_workers=env_int("VME_AI_PROVIDER_WORKERS", 2, 1, 8),
    max_queue=env_int("VME_AI_PROVIDER_QUEUE", 4, 0, 32),
)
_DIRECT_TOOL_JOBS = JobRegistry(
    "direct-tools",
    retention_ttl=env_float("VME_TOOL_JOB_TTL_SECONDS", 3600.0, 60.0, 86400.0),
    max_retained=env_int("VME_TOOL_JOB_HISTORY", 100, 10, 1000),
)
_DIRECT_TOOL_FUTURES_LOCK = threading.RLock()
_DIRECT_TOOL_FUTURES: dict[str, concurrent.futures.Future] = {}
# Per-tool deadlines (seconds). Fast probes get a short cap so a wedged
# probe can't hold a worker. ``video/render`` gets an effectively-uncapped 8 h
# budget (matching the internal render-timeout ceiling) instead of silently
# falling through to the 10 min default and 504-ing legitimate long renders
# (audit L104). On the rare hit the dispatcher sets the injected cancel_event
# so ffmpeg is terminated and the worker freed (audit M3).
_TOOL_DEADLINES: dict[str, float] = {
    "video/probe": 30.0,
    "video/thumbnail": 30.0,
    "audio/waveform": 120.0,
    "video/transitions": 5.0,
    "video/render": 8 * 3600.0,
}
_TOOL_DEFAULT_DEADLINE = env_float("VME_TOOL_TIMEOUT", 600.0, 1.0, 8 * 3600.0)
EXPORT_LIST_SCAN_MAX_ENTRIES = env_int(
    "VME_EXPORT_LIST_SCAN_MAX_ENTRIES", 10_000, 500, 250_000
)
PROJECT_REPOSITORY = ProjectRepository()
PROJECT_SERVICE = ProjectService(PROJECT_REPOSITORY)
FFMPEG_RENDER_SERVICE = FFmpegRenderService()
RENDER_JOBS = bridge_project.RenderJobManager(
    render_timeline=FFMPEG_RENDER_SERVICE.render_timeline
)
AI_ORCHESTRATOR_JOBS = bridge_orchestrator.OrchestratorJobManager()
AI_TOOL_EXECUTION_JOBS = bridge_orchestrator.ToolExecutionJobManager()
RENDER_SERVICE = RenderJobService(PROJECT_SERVICE, RENDER_JOBS)
ORCHESTRATOR_SERVICE = OrchestratorService(
    AI_ORCHESTRATOR_JOBS,
    AI_TOOL_EXECUTION_JOBS,
)
register_personal_value(SESSION_TOKEN)
RUNTIME_IDENTITY = bridge_runtime.runtime_identity(app_dir=SCRIPT_DIR, data_dir=DATA_DIR)
DISCOVERY_INSTANCE_ID = re.sub(
    r"[^A-Za-z0-9_.-]+", "-", str(RUNTIME_IDENTITY["runtime_id"])
).strip("-.")[:96] or uuid.uuid4().hex
STARTUP_HEALTH = bridge_runtime.StartupHealth(RUNTIME_IDENTITY)


def _bounded_tree_usage(root: Path, *, max_files: int = 20_000) -> dict:
    files = 0
    total = 0
    walk = bridge_storage.WalkState()
    for item, is_dir in bridge_storage.bounded_walk(
        root, walk, max_entries=max_files
    ):
        if is_dir:
            continue
        try:
            if item.is_file():
                files += 1
                total += item.stat().st_size
        except OSError as exc:
            if len(walk.errors) < 20:
                walk.errors.append(f"{item}: {exc}")
    return {
        "files": files,
        "bytes": total,
        "truncated": walk.truncated,
        "errors": walk.errors,
    }


def _application_resource_metrics() -> dict:
    render_metrics = RENDER_SERVICE.metrics()
    orchestrator_metrics = ORCHESTRATOR_SERVICE.metrics()
    tts_jobs = bridge_tts.list_jobs()
    local_tts_metrics = bridge_tts_providers.job_metrics()
    timeline_tts_jobs = bridge_tts_workflow.list_timeline_tts_batch_jobs()
    with _DIRECT_TOOL_FUTURES_LOCK:
        direct_tool_futures = len(_DIRECT_TOOL_FUTURES)
    return {
        "retained_jobs": {
            "render": render_metrics["retained"],
            "tts_companion": len(tts_jobs),
            "tts_local": int(local_tts_metrics.get("retained_local") or 0),
            "tts_timeline_batch": len(timeline_tts_jobs),
        },
        "active_jobs": {
            "render": render_metrics["active"],
            "tts_companion": sum(1 for job in tts_jobs if str(job.get("status")) not in {"done", "error", "cancelled"}),
            "tts_local": int(local_tts_metrics.get("active_local") or 0),
            "tts_timeline_batch": sum(1 for job in timeline_tts_jobs if not bool(job.get("terminal"))),
        },
        "storage": {
            "cache": _bounded_tree_usage(CACHE_DIR),
            "exports": _bounded_tree_usage(EXPORTS_DIR),
            "reservations": bridge_storage.reservation_status(),
            "active_paths": bridge_storage.active_path_status(),
        },
        "media_refs": len(list_refs()),
        "project_persistence": PROJECT_REPOSITORY.metrics(),
        "render_jobs": render_metrics,
        "ai_orchestrator_jobs": orchestrator_metrics["plan_jobs"],
        "ai_tool_jobs": orchestrator_metrics["tool_jobs"],
        "codex_install_jobs": bridge_codex_provider.install_job_metrics(),
        "codex_login_job": bridge_codex_login.get_login_job(),
        "grok_login_job": bridge_grok_login.get_login_job(),
        "ai_media_jobs": bridge_ai_media.metrics(),
        "ai_production_jobs": bridge_ai_production.metrics(),
        "model_download_jobs": bridge_models.download_job_metrics(),
        "tts_companion_jobs": bridge_tts.job_metrics(),
        "tts_local_jobs": local_tts_metrics,
        "tts_timeline_batch_jobs": bridge_tts_workflow.timeline_tts_batch_metrics(),
        "audio_install_jobs": bridge_audiogen.install_job_metrics(),
        "synth_pool": bridge_audiogen.synth_pool_metrics(),
        "optional_acquisitions": bridge_acquisition.reservation_status(),
        "provider_executor": _PROVIDER_EXECUTOR.metrics(),
        "direct_tool_jobs": {
            **_DIRECT_TOOL_JOBS.metrics(),
            "futures": direct_tool_futures,
        },
        "tool_background_workers": bridge_tools.background_worker_metrics(),
        "beat_analysis": bridge_beats.analysis_metrics(),
    }


register_metric_source("application", _application_resource_metrics)


def _capabilities_payload() -> dict:
    """Lightweight machine-readable contract for peer apps and agents."""
    return {
        "app": "video_maker_editor",
        "title": "Video Maker Editor",
        "version": "0.1",
        "capabilities": [
            "video_editing",
            "video_rendering",
            "audio_generation",
            "tts_server_integration",
            "ai_endpoint_profiles",
            "ai_routing_preview",
            "ai_session_credentials",
            "ai_chat_completions",
            "codex_sdk_agent",
            "grok_build_agent",
            "xai_imagine_media",
            "ai_full_video_production",
            "project_render",
        ],
        "status_endpoints": [
            "GET /api/live",
            "GET /api/capabilities",
            "GET /api/media/refs",
            "GET /api/exports",
            "GET /api/exports/reveal",
            "GET /api/storage",
            "GET /api/models/status",
            "GET /api/tts/status",
            "GET /api/tts/providers",
            "GET /api/tts/defaults",
            "GET /api/ai/providers",
            "GET /api/ai/defaults",
            "GET /api/ai/credentials/session",
            "GET /api/ai/models",
            "GET /api/ai/runtime/status",
            "GET /api/ai/companions",
            "GET /api/ai/skills",
            "GET /api/ai/codex/install_status",
            "GET /api/ai/codex/status",
            "GET /api/ai/grok/status",
            "GET /api/ai/media/capabilities",
            "GET /api/ai/media/jobs",
            "GET /api/ai/media/jobs/{job_id}",
            "GET /api/ai/production/capabilities",
            "GET /api/ai/production/jobs",
            "GET /api/ai/production/jobs/{job_id}",
            "GET /api/ai/orchestrator/tools",
            "GET /api/ai/orchestrator/tools/{tool_id}",
            "GET /api/ai/orchestrator/tool-jobs",
            "GET /api/ai/orchestrator/tool-jobs/{job_id}",
            "GET /api/ai/orchestrator/jobs",
            "GET /api/ai/orchestrator/jobs/{job_id}",
            "GET /api/tts/jobs",
            "GET /api/tts/jobs/{job_id}",
            "GET /api/tts/jobs/{job_id}/result",
            "GET /api/tts/jobs/{job_id}/diagnostics",
            "GET /api/render/jobs/{job_id}",
        ],
        "settings_endpoints": [
            "GET /api/ai/providers",
            "GET /api/ai/defaults",
            "POST /api/ai/defaults",
            "POST /api/ai/credentials/session",
            "POST /api/ai/credentials/session/clear",
            "POST /api/ai/routing/resolve",
            "GET /api/ai/models",
            "GET /api/ai/runtime/status",
            "POST /api/ai/runtime/status",
            "POST /api/ai/compatibility/probe",
            "POST /api/ai/providers/test",
            "GET /api/ai/companions",
            "GET /api/ai/skills",
            "POST /api/ai/skills/pack",
            "POST /api/ai/codex/install",
            "POST /api/ai/codex/install/{job_id}/cancel",
            "POST /api/ai/codex/rollback",
            "POST /api/ai/codex/login",
            "POST /api/ai/codex/login/{job_id}/cancel",
            "POST /api/ai/codex/logout",
            "POST /api/ai/grok/login",
            "POST /api/ai/grok/login/{job_id}/cancel",
            "GET /api/ai/orchestrator/tools",
            "GET /api/ai/orchestrator/tools/{tool_id}",
        ],
        "model_endpoints": [
            "GET /api/models",
            "POST /api/models/download",
            "POST /api/models/rollback",
            "GET /api/models/download/status",
            "POST /api/models/download/{job_id}/cancel",
            "GET /api/tts/models",
            "GET /api/tts/devices",
            "GET /api/tts/config",
            "GET /api/tts/voices",
            "GET /api/tts/schema",
            "GET /api/tts/schema/{model}",
            "GET /api/tts/models/{model}/capabilities",
            "GET /api/tts/models/{model}/voices",
            "POST /api/tts/defaults",
            "POST /api/tts/install",
            "POST /api/audio/install",
            "POST /api/audio/install_soundfont",
            "POST /api/audio/rollback",
        ],
        "generation_endpoints": [
            "POST /api/audio/generate",
            "POST /api/audio/generate_random",
            "POST /api/tts/dryrun",
            "POST /api/tts/generate",
            "POST /api/tts/generate_sync",
            "POST /api/tts/generate_timeline",
            "POST /api/tts/generate_timeline_batch",
            "POST /api/tts/jobs/{job_id}/retry",
            "POST /api/tts/assets/audit",
            "GET /api/tts/cache/audit",
            "GET /api/tts/jobs/{job_id}",
            "GET /api/project/catalog",
            "POST /api/project/relink",
            "POST /api/project/patch",
            "POST /api/project/clips/add",
            "POST /api/project/import",
            "POST /api/project/subtitles/import",
            "POST /api/ai/chat",
            "POST /api/ai/structured",
            "POST /api/ai/runtime/status",
            "POST /api/ai/compatibility/probe",
            "POST /api/ai/skills/pack",
            "POST /api/ai/codex/install",
            "POST /api/ai/codex/login",
            "POST /api/ai/media/generate",
            "POST /api/ai/production",
            "POST /api/ai/production/jobs/{job_id}/resume",
            "POST /api/ai/companions/tq_server/probe",
            "POST /api/ai/orchestrator/plan",
            "POST /api/ai/orchestrator/apply",
            "POST /api/ai/orchestrator/tool-jobs",
            "POST /api/ai/orchestrator/jobs",
            "POST /api/render/jobs",
            "GET /api/render/jobs/{job_id}",
        ],
        "destructive_endpoints": [
            "POST /api/media/delete",
            "POST /api/storage/cleanup/execute",
            "POST /api/storage/webview/maintenance",
            "POST /api/audio/install/{job_id}/cancel",
            "POST /api/ai/codex/install/{job_id}/cancel",
            "POST /api/ai/codex/login/{job_id}/cancel",
            "POST /api/ai/grok/login/{job_id}/cancel",
            "POST /api/ai/media/jobs/{job_id}/cancel",
            "POST /api/ai/production/jobs/{job_id}/cancel",
            "POST /api/models/download/{job_id}/cancel",
            "POST /api/tts/assets/cleanup",
            "POST /api/tts/cache/cleanup",
            "POST /api/ai/orchestrator/tool-jobs/{job_id}/cancel",
            "POST /api/ai/orchestrator/jobs/{job_id}/cancel",
            "POST /api/tts/jobs/{job_id}/cancel",
            "POST /api/render/jobs/{job_id}/cancel",
            "POST /api/shutdown",
        ],
        "artifact_roots": {
            "cache": str(CACHE_DIR),
            "exports": str(EXPORTS_DIR),
            "models": str(bridge_models.MODELS_DIR),
        },
        "policy": {
            "unload_after_artifact_capture": True,
            "poll_job_status_instead_of_resubmitting": True,
        },
    }


def _route_inventory_payload() -> dict:
    """Return the versioned domain-router inventory."""
    return bridge_http.route_inventory_payload()


def _default_host() -> str:
    """Inside WSL, bind all interfaces so the Windows-side exe can reach us
    via the WSL2 VM IP (e.g. 172.30.x.x). Elsewhere, stick to loopback."""
    try:
        with open("/proc/version") as f:
            if "microsoft" in f.read().lower():
                return "0.0.0.0"
    except (OSError, IOError):
        pass
    return "127.0.0.1"


def _parse_host(raw: str | None) -> str:
    value = str(raw or "").strip()
    if not value:
        return _default_host()
    candidate = value[1:-1] if value.startswith("[") and value.endswith("]") else value
    if candidate.lower() in {"localhost", "localhost.localdomain"}:
        return candidate
    try:
        ipaddress.ip_address(candidate)
        return candidate
    except ValueError:
        log.warning("BRIDGE_HOST=%r is not an IP literal/localhost; using %s", value, _default_host())
        return _default_host()


HOST = _parse_host(os.environ.get("BRIDGE_HOST"))

# ── DNS-rebinding / cross-origin request guard ──────────────────
# Native Windows binds loopback. The retained Linux/WSL compatibility launch
# may bind a VM-facing IP so its Windows host can reach the bridge. In both
# modes, accept IP-literal/localhost Host and Origin values (plus an explicit
# BRIDGE_ALLOWED_HOSTS override) so the browser and API agree on the same local
# process boundary. The per-launch session token remains the API identity.
_ALLOWED_HOST_NAMES = {"localhost", "localhost.localdomain", ""}
_EXTRA_ALLOWED_HOSTS = {
    h.strip().lower()
    for h in os.environ.get("BRIDGE_ALLOWED_HOSTS", "").split(",")
    if h.strip()
}


def _hostname_allowed(hostname: str) -> bool:
    hn = (hostname or "").lower()
    if hn in _ALLOWED_HOST_NAMES or hn in _EXTRA_ALLOWED_HOSTS:
        return True
    try:
        ipaddress.ip_address(hostname)
        return True            # any IP literal (loopback or the WSL NIC)
    except ValueError:
        return False


def _header_host_allowed(host_header: str) -> bool:
    raw = (host_header or "").strip()
    if not raw:
        return True            # no Host (HTTP/1.0) — not a rebinding vector
    try:
        return _hostname_allowed(urlsplit("//" + raw).hostname or "")
    except ValueError:
        return False


def _origin_allowed(origin_header: str) -> bool:
    raw = (origin_header or "").strip()
    if not raw or raw.lower() == "null":
        return True            # most GETs / same-origin navs send no Origin
    try:
        return _hostname_allowed(urlsplit(raw).hostname or "")
    except ValueError:
        return False

_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._\- ]+$")
# Strip the session token from any logged URL so log files we share or
# collect can't leak it. Matches both `?tok=…&` and `?tok=…` at end.
_TOKEN_REDACT_RE = re.compile(r"([?&]tok=)[^&\s]*")

_LOG_BODY_CAP = 1500  # max chars to keep when dumping a body


def _summarize_obj(obj) -> str:
    """Recursively redacted, depth/item/string-bounded diagnostic summary."""
    return bounded_diagnostic(
        obj,
        max_chars=_LOG_BODY_CAP,
        max_depth=8,
        max_items=96,
        max_string=512,
    )


def _compact_error(err) -> str | None:
    if not err:
        return None
    text = str(err).strip()
    if not text:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("File ") and line != "^^^^":
            return line[:500]
    return text[:500]


def _normalize_download_job(job, requested_job_id: str = "") -> dict:
    payload = {"job": job}
    if not isinstance(job, dict):
        payload.update({
            "job_id": requested_job_id or None,
            "status": "missing",
            "progress": None,
            "percent": None,
            "done": False,
            "error": None,
            "message": "No download job found.",
        })
        return payload

    done = bool(job.get("done"))
    error = _compact_error(job.get("error"))
    if error:
        status = "failed"
    elif done:
        status = "completed"
    else:
        status = str(job.get("phase") or "running")

    percent = job.get("percent")
    payload.update({
        "job_id": job.get("id") or requested_job_id or None,
        "status": status,
        "progress": percent,
        "percent": percent,
        "done": done,
        "error": error,
        "message": job.get("message"),
        "repo_id": job.get("repo_id"),
    })
    return payload


_DROP_JSON_BEGIN = "__VME_JSON_BEGIN__"
_DROP_JSON_END = "__VME_JSON_END__"
_DROP_QUERY_PS = [
    "$ErrorActionPreference='SilentlyContinue'",
    "$WarningPreference='SilentlyContinue'",
    "$ProgressPreference='SilentlyContinue'",
    "$VerbosePreference='SilentlyContinue'",
    "try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}",
    "$shell = New-Object -ComObject Shell.Application",
    "$items = New-Object System.Collections.ArrayList",
    "$seen = @{}",
    "function Add-Path($p) {",
    "  try {",
    "    if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) {",
    "      $fi = Get-Item -LiteralPath $p",
    "      $key = $fi.FullName.ToLowerInvariant()",
    "      if (-not $seen.ContainsKey($key)) {",
    "        $seen[$key] = $true",
    "        [void]$items.Add(@{ name=$fi.Name; path=$fi.FullName; size=[int64]$fi.Length })",
    "      }",
    "    }",
    "  } catch {}",
    "}",
    "foreach ($w in $shell.Windows()) {",
    "  try {",
    "    $sel = $w.Document.SelectedItems()",
    "    foreach ($it in $sel) {",
    "      try { Add-Path $it.Path } catch {}",
    "    }",
    "  } catch {}",
    "  try {",
    "    $folder = $w.Document.Folder.Self.Path",
    "    if ($folder -and (Test-Path -LiteralPath $folder -PathType Container)) {",
    "      foreach ($it in $w.Document.Folder.Items()) {",
    "        try { Add-Path $it.Path } catch {}",
    "      }",
    "    }",
    "  } catch {}",
    "}",
    "$json = if ($items.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject @($items) -Compress -Depth 3 }",
    f"[Console]::Out.WriteLine('{_DROP_JSON_BEGIN}' + $json + '{_DROP_JSON_END}')",
]


def _extract_drop_json(stdout: str):
    if not stdout:
        return None
    i = stdout.find(_DROP_JSON_BEGIN)
    j = stdout.find(_DROP_JSON_END, i + len(_DROP_JSON_BEGIN))
    if i != -1 and j != -1:
        inner = stdout[i + len(_DROP_JSON_BEGIN):j]
        try:
            return json.loads(inner)
        except Exception:
            pass
    for line in stdout.splitlines():
        t = line.strip()
        if not t or t[0] in "#<":
            continue
        if t[0] in "[{":
            try:
                return json.loads(t)
            except Exception:
                pass
    return None


def _prewarm_powershell_async() -> None:
    """Spawn a trivial powershell.exe in the background so the first
    drop/resolve query doesn't pay the ~6-10s cold-start cost.

    Without this, the first OS-file drop after a fresh app launch routinely
    hits the 8s timeout in `_query_explorer_file_candidates`, the resolver
    returns 0/N, and the user sees the "Couldn't recover the dropped file
    paths from Explorer" toast. The second drop works because Windows has
    by then cached powershell.exe in memory. Pre-running the binary here
    populates that cache before the user's first drag.

    Runs on its own daemon thread so bridge startup never blocks on it.
    Failures are logged at debug level — this is a best-effort warmup."""
    def _run():
        try:
            t0 = time.time()
            run_process(
                ["powershell.exe", "-NoProfile", "-NonInteractive",
                 "-Command", "exit 0"],
                timeout=30.0,
                max_output_bytes=16 * 1024,
                owner="powershell-prewarm",
            )
            log.info("powershell prewarm: %.2fs", time.time() - t0)
        except FileNotFoundError:
            log.debug("powershell prewarm: powershell.exe not found (non-Windows host?)")
        except Exception as e:
            log.debug("powershell prewarm failed: %s", e)
    threading.Thread(target=_run, name="ps-prewarm", daemon=True).start()


def _query_explorer_file_candidates(timeout: float = 8.0) -> list[dict]:
    """Ask Windows Explorer which files are selected or visible in open folders.

    WebView2 does not expose dropped file paths. Explorer keeps dragged files
    selected after a drop, and scanning visible folder items gives us a useful
    fallback when the selection is lost before we query it.
    """
    encoded = base64.b64encode("; ".join(_DROP_QUERY_PS).encode("utf-16le")).decode("ascii")
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-Sta",
        "-NonInteractive",
        "-OutputFormat",
        "Text",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encoded,
    ]
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run(cmd, **kwargs)
    except FileNotFoundError:
        log.warning("drop/resolve: powershell.exe not found")
        return []
    except subprocess.TimeoutExpired:
        log.warning("drop/resolve: powershell query timed out after %.1fs", timeout)
        return []
    except Exception as e:
        log.warning("drop/resolve: powershell query failed: %s", e)
        return []

    if proc.returncode != 0:
        log.warning("drop/resolve: powershell rc=%s stderr=%s",
                    proc.returncode, (proc.stderr or "")[:500])
    data = _extract_drop_json(proc.stdout or "")
    if not data:
        head = (proc.stdout or "")[:300]
        log.info("drop/resolve: no explorer candidates parsed; stdout head=%r", head)
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []

    out = []
    seen = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        path = str(item.get("path") or "")
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if not name or not path:
            continue
        key = path.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "path": path, "size": size})
    return out


# ── HTML token injection + cache-busting ───────────────────────
# WebView2 caches /src/*.js aggressively even with Cache-Control: no-store
# (observed in practice). Each <script src> and <link href> gets a ?v=…
# query param built from the file's content hash so:
#   - changes to the file invalidate the cached entry on next reload
#   - unchanged files keep the same URL across bridge restarts (the old
#     session-token approach made every restart stuff WebView2's cache
#     with stale entries that never get evicted)
_SCRIPT_SRC_RE = re.compile(r'(<script\s+src="(/[^"?]+))(\?[^"]*)?"')
_LINK_HREF_RE  = re.compile(r'(<link\b[^>]*?\shref="(/[^"?]+))(\?[^"]*)?"')


def _content_hash_for(rel_url: str) -> str:
    """Return an 8-char content hash for a /src/... or /style.css URL,
    or empty string if the file doesn't exist (caller falls back to the
    raw URL with no cache-buster)."""
    rel = rel_url.lstrip("/")
    fs = (WEB_DIR / rel)
    try:
        with fs.open("rb") as f:
            import hashlib
            h = hashlib.sha1()
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()[:8]
    except OSError:
        return ""


def _load_index_with_token() -> bytes:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    def _bust(m: re.Match) -> str:
        prefix, url = m.group(1), m.group(2)
        v = _content_hash_for(url)
        return f'{prefix}?v={v}"' if v else f'{prefix}"'

    html = _SCRIPT_SRC_RE.sub(_bust, html)
    html = _LINK_HREF_RE.sub(_bust, html)
    public_identity = {
        name: RUNTIME_IDENTITY[name]
        for name in (
            "runtime_id", "build_id", "payload_id", "api_contract", "ui_contract"
        )
    }
    token_script = (
        f'<script>window.__BRIDGE_TOKEN={json.dumps(SESSION_TOKEN)};'
        f'window.__APP_PORT={PORT};'
        f'window.__VME_RUNTIME_IDENTITY=Object.freeze({json.dumps(public_identity)});'
        f'</script>'
    )
    if "</head>" in html:
        html = html.replace("</head>", token_script + "</head>", 1)
    else:
        html = token_script + html
    return html.encode("utf-8")


# ── Handler ─────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    server_version = "VideoMakerEditor/0.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(env_float("VME_HTTP_IO_TIMEOUT", 15.0, 1.0, 120.0))
        self._correlation_id = uuid.uuid4().hex[:12]

    def handle_one_request(self):
        self._correlation_id = uuid.uuid4().hex[:12]
        return super().handle_one_request()

    def log_message(self, fmt, *args):
        line = fmt % args
        # Redact the session token if it was passed via query string —
        # /media/, /exports/, and /api/shutdown all accept ?tok=… and the
        # default access-log line embeds the request path verbatim.
        line = _TOKEN_REDACT_RE.sub(r"\1***", line)
        log.info("[request=%s] %s - %s", self._correlation_id, self.address_string(), line)

    # ── helpers
    def _json(self, obj, status: int = 200, headers: dict | None = None):
        body = json.dumps(obj).encode("utf-8")
        # Surface non-2xx responses in the log so failures are traceable
        # without having to correlate with the client side.
        if status >= 400:
            log.warning("← %d %s", status, _summarize_obj(obj))
        elif log.isEnabledFor(logging.DEBUG):
            log.debug("← %d %s", status, _summarize_obj(obj))
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Correlation-ID", self._correlation_id)
            for k, v in (headers or {}).items():
                self.send_header(k, str(v))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # client closed before the JSON response was flushed

    def _error(self, msg: str, status: int = 400):
        self._json({"error": msg}, status)

    def _read_json(self, *, log_payload: bool = True, strict_json: bool = False) -> dict:
        del strict_json  # malformed JSON is always rejected; silent {} fallback was ambiguous.
        path = urlparse(self.path).path
        policy = body_policy_for(path)
        lengths = self.headers.get_all("Content-Length", failobj=[]) or []
        if len(lengths) != 1 or "," in str(lengths[0]):
            raise _RequestBodyError("exactly one Content-Length header is required", 400)
        if self.headers.get("Transfer-Encoding"):
            raise _RequestBodyError("Transfer-Encoding is not accepted for JSON requests", 400)
        raw_length = str(lengths[0]).strip()
        if not re.fullmatch(r"[0-9]+", raw_length):
            raise _RequestBodyError("invalid Content-Length", 400)
        try:
            n = int(raw_length, 10)
        except (TypeError, ValueError, OverflowError):
            raise _RequestBodyError("invalid Content-Length", 400)
        if n <= 0:
            raise _RequestBodyError("a JSON object body is required", 400)
        if n > policy.max_bytes:
            log.warning("rejecting %d-byte POST body (cap=%d) on %s",
                        n, policy.max_bytes, path)
            raise _RequestBodyError(
                f"payload too large for {path} (max {policy.max_bytes} bytes)", 413)
        try:
            raw = self.rfile.read(n)
        except (TimeoutError, OSError) as exc:
            raise _RequestBodyError(f"request body read failed: {type(exc).__name__}", 408)
        if len(raw) != n:
            raise _RequestBodyError(
                f"incomplete request body (declared {n} bytes, received {len(raw)})",
                400,
            )
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            log.warning("bad json body (%d bytes): %s", n, e)
            raise _RequestBodyError("malformed UTF-8 JSON body", 400)
        try:
            validate_json_shape(data, policy)
            validate_route_complexity(path, data)
        except ValueError as exc:
            raise _RequestBodyError(str(exc), 422)
        # Log every request payload at INFO so failed renders/imports can
        # be reproduced later — truncated so enormous payloads don't blow
        # up the log file. Skip /api/log to avoid self-recursion noise.
        try:
            if log_payload and path != "/api/log":
                log.info("[request=%s] → %s %s", self._correlation_id, path, _summarize_obj(data))
        except Exception:
            pass
        return data

    def _guard_or_fail(self, path: str) -> bool:
        """DNS-rebinding / cross-origin gate. Runs before auth on every
        request (including the auth-exempt index that carries the token)."""
        if _header_host_allowed(self.headers.get("Host", "")) and \
                _origin_allowed(self.headers.get("Origin", "")):
            return True
        log.warning("blocked %s: Host=%r Origin=%r (rebinding/cross-origin guard)",
                    path, self.headers.get("Host", ""), self.headers.get("Origin", ""))
        self._error("forbidden", 403)
        return False

    def _auth_or_fail(self, path: str, query: str = "") -> bool:
        if check_auth(path, self.headers, query):
            return True
        self._error("unauthorized", 401)
        return False

    def _serve_file(self, fs_path: Path, content_type: str | None = None,
                    allow_range: bool = False):
        with bridge_storage.active_path_lease(
            f"http-file:{self._correlation_id}", (fs_path,)
        ):
            return self._serve_file_impl(fs_path, content_type, allow_range)

    def _serve_file_impl(self, fs_path: Path, content_type: str | None = None,
                         allow_range: bool = False):
        """Serve a file from disk. Supports HTTP Range for video streaming."""
        try:
            size = fs_path.stat().st_size
        except (FileNotFoundError, PermissionError):
            self.send_error(404)
            return
        if content_type is None:
            content_type, _ = mimetypes.guess_type(fs_path.name)
            content_type = content_type or "application/octet-stream"

        start, end = 0, size - 1
        status = HTTPStatus.OK
        rng = self.headers.get("Range", "") if allow_range else ""
        if rng:
            m = _RANGE_RE.match(rng)
            if m:
                s, e = m.group(1), m.group(2)
                start = int(s) if s else 0
                end = int(e) if e else size - 1
                if end >= size:
                    end = size - 1
                if start > end or start < 0:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes" if allow_range else "none")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        CHUNK = 256 * 1024
        try:
            with fs_path.open("rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    buf = f.read(min(CHUNK, remaining))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    remaining -= len(buf)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # client closed

    # ── GET
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._guard_or_fail(path):
            return
        if not self._auth_or_fail(path, parsed.query):
            return
        if path.startswith("/api/"):
            self._route_match = bridge_http.match_route("GET", path)
            if self._route_match is None:
                self.send_error(404)
                return
        try:
            if path.startswith("/api/") and bridge_http.dispatch_route(
                self._route_match, self
            ):
                return
            if path == "/" or path == "/index.html":
                body = _load_index_with_token()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/live":
                self._json({
                    "ok": True,
                    "app": "video-maker-editor",
                    "runtime_id": RUNTIME_IDENTITY["runtime_id"],
                    "startup": STARTUP_HEALTH.snapshot()["ready_through"],
                })
                return

            if path == "/api/ready":
                startup = STARTUP_HEALTH.snapshot()
                self._json({"ok": startup["ready"], "startup": startup})
                return

            if path == "/api/diagnostics/resources":
                self._json({
                    "resources": resource_metrics(),
                    "configuration": config_summary(),
                    "configuration_warnings": config_warnings(),
                })
                return

            if path == "/api/storage":
                self._json({"ok": True, "storage": bridge_storage.snapshot()})
                return

            if path == "/api/capabilities":
                self._json(_capabilities_payload())
                return

            if path == "/api/media/refs":
                self._handle_media_refs(parsed.query)
                return

            if path == "/api/exports":
                self._handle_exports_list()
                return

            if path == "/api/exports/reveal":
                self._handle_export_reveal(parsed.query)
                return

            if path == "/api/routes":
                self._json(_route_inventory_payload())
                return

            if path == "/api/openapi.json":
                self._json(_openapi_payload())
                return

            if path == "/api/system":
                caps = core.detect_caps_snapshot()
                ffmpeg_info = core.resolve_binary_info("ffmpeg")
                self._json({
                    "python": sys.version.split()[0],
                    "platform": sys.platform,
                    "os_name": os.name,
                    "ffmpeg": core.ffmpeg_version_cached(),
                    "ffmpeg_available": bool(ffmpeg_info.get("available")) or core.have_ffmpeg_cached(),
                    "tools": sorted(TOOLS.keys()),
                    "distro": distro_name(),
                    "port": PORT,
                    "caps": caps,
                    "models": bridge_models.list_models_fast(),
                    "quality_models": bridge_models.quality_status_fast(),
                    "runtime": {
                        "is_wsl": core.is_wsl(),
                        "platform": sys.platform,
                        "os_name": os.name,
                        "python_executable": sys.executable,
                        "identity": RUNTIME_IDENTITY,
                        "contract": core.portable_runtime_status(),
                    },
                    "startup": STARTUP_HEALTH.snapshot(),
                    "binaries": core.media_binaries_status(),
                    "paths": {
                        "data_dir": str(DATA_DIR),
                        "app_dir": str(SCRIPT_DIR),
                        "cache": str(CACHE_DIR),
                        "exports": str(EXPORTS_DIR),
                        "models": str(bridge_models.MODELS_DIR),
                        "projects": str(PROJECTS_DIR),
                        "settings": str(DATA_DIR / "settings"),
                    },
                })
                return

            if path == "/api/project/current":
                self._handle_project_current_get()
                return

            if path == "/api/project/files":
                self._handle_project_files_get()
                return

            if path == "/api/project/schema":
                self._handle_project_schema_get()
                return

            if path == "/api/project/catalog":
                self._handle_project_catalog_get()
                return

            if path == "/api/models":
                self._json(bridge_models.quality_status())
                return

            if path == "/api/models/status":
                self._json(bridge_models.quality_status_fast())
                return

            if path == "/api/models/download/status":
                q = parse_qs(urlparse(self.path).query)
                job_id = (q.get("job_id") or [""])[0].strip()
                st = bridge_models.download_status(job_id)
                if st is None:
                    self._error("unknown job", 404)
                    return
                self._json(st)
                return

            if path == "/api/render/jobs":
                q = parse_qs(parsed.query)
                try:
                    limit = int((q.get("limit") or [str(RENDER_SERVICE.limits()["list_default"])])[0])
                    offset = int((q.get("offset") or ["0"])[0])
                except (TypeError, ValueError):
                    self._error("limit and offset must be integers", 400)
                    return
                self._json(RENDER_SERVICE.page(limit=limit, offset=offset))
                return

            if path == "/api/tool/jobs":
                self._json({"jobs": _DIRECT_TOOL_JOBS.list(limit=100)})
                return

            if path.startswith("/api/tool/jobs/"):
                job_id = path[len("/api/tool/jobs/"):].strip("/")
                job = _DIRECT_TOOL_JOBS.get(job_id)
                if not job:
                    self._error(f"unknown tool job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path.startswith("/api/render/jobs/"):
                job_id = path[len("/api/render/jobs/"):].strip("/")
                job = RENDER_SERVICE.get(job_id)
                if not job:
                    self._error(f"unknown job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/audio/setup_status":
                status = bridge_audiogen.setup_status()
                if status.get("ready"):
                    try:
                        bridge_audiogen.warm_async()
                    except Exception:
                        pass
                self._json(status)
                return

            if path == "/api/audio/styles":
                try:
                    bridge_audiogen.warm_async()
                except Exception:
                    pass
                q = parse_qs(parsed.query or "")
                include_unavailable = str(
                    (q.get("include_unavailable")
                     or q.get("all")
                     or [""])[0]
                ).strip().lower() in {"1", "true", "yes", "on"}
                self._json({
                    "styles": bridge_audiogen.list_styles(
                        include_unavailable=include_unavailable),
                    "include_unavailable": include_unavailable,
                })
                return

            if path == "/api/audio/soundfonts":
                # GET /api/audio/soundfonts → list installed + available extras
                self._json({
                    "installed": bridge_audiogen.list_installed_soundfonts(),
                    "available": bridge_audiogen.list_available_extras(),
                })
                return

            if path == "/api/audio/install_status":
                q = parse_qs(parsed.query or "")
                job_id = (q.get("job_id") or [""])[0]
                # If no job_id provided, return the most recent install job
                # so callers polling without a known id (e.g. "did the previous
                # install finish?") can still get an answer.
                if job_id:
                    job = bridge_audiogen.get_install_job(job_id)
                else:
                    job = bridge_audiogen.get_latest_install_job()
                if not job:
                    self._json({"job": None})
                    return
                self._json({"job": job})
                return

            # ── GPU detection ──────────────────────────────────
            # TTS server integration. bridge_tts handles upstream auth,
            # async job polling, delivery into cache/generated/tts, and
            # registration of the final audio item for the editor.
            if path == "/api/tts/status":
                self._json(bridge_tts.setup_status())
                return

            if path == "/api/tts/providers":
                self._json(bridge_tts_settings.provider_catalog(include_status=True))
                return

            if path == "/api/tts/defaults":
                self._json({"settings": bridge_tts_settings.read_global_settings()})
                return

            if path == "/api/ai/providers":
                self._json(bridge_llm_settings.provider_catalog())
                return

            if path == "/api/ai/defaults":
                settings, settings_status = bridge_llm_settings.read_global_settings_with_status()
                self._json({"settings": settings, "settings_status": settings_status})
                return

            if path == "/api/ai/credentials/session":
                self._handle_ai_session_credentials_get(parsed.query)
                return

            if path == "/api/ai/models":
                self._handle_ai_models(parsed.query)
                return

            if path == "/api/ai/runtime/status":
                self._handle_ai_runtime_status_get(parsed.query)
                return

            if path == "/api/ai/companions":
                self._json(bridge_suite_companions.companion_catalog())
                return

            if path == "/api/ai/skills":
                self._handle_ai_skills(parsed.query)
                return

            if path == "/api/ai/codex/install_status":
                query = parse_qs(parsed.query)
                install_job_id = (query.get("job_id") or [""])[0].strip()
                self._json({
                    "install": bridge_codex_provider.portable_install_status(),
                    "job": bridge_codex_provider.get_install_job(install_job_id),
                    "metrics": bridge_codex_provider.install_job_metrics(),
                })
                return

            if self._handle_ai_xai_get(path, parsed.query):
                return

            if path == "/api/ai/orchestrator/tools":
                self._handle_ai_orchestrator_tools(parsed.query)
                return

            if path == "/api/beats/analyze/jobs":
                query = parse_qs(parsed.query)
                try:
                    limit = int((query.get("limit") or [50])[0])
                    offset = int((query.get("offset") or [0])[0])
                except (TypeError, ValueError):
                    self._error("limit and offset must be integers", 400)
                    return
                self._json({
                    "jobs": bridge_beats.list_analysis_jobs(limit=limit, offset=offset),
                    "metrics": bridge_beats.analysis_metrics(),
                })
                return

            if path.startswith("/api/beats/analyze/jobs/"):
                job_id = path[len("/api/beats/analyze/jobs/"):].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = bridge_beats.get_analysis_job(unquote(job_id))
                if not job:
                    self._error(f"unknown beat analysis job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path.startswith("/api/ai/orchestrator/tools/"):
                tool_id = path[len("/api/ai/orchestrator/tools/"):].strip("/")
                self._handle_ai_orchestrator_tool_detail(tool_id)
                return

            if path == "/api/ai/orchestrator/tool-jobs":
                self._handle_ai_orchestrator_tool_jobs_get()
                return

            if path.startswith("/api/ai/orchestrator/tool-jobs/"):
                job_id = path[len("/api/ai/orchestrator/tool-jobs/"):].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = ORCHESTRATOR_SERVICE.get_tool_job(unquote(job_id))
                if not job:
                    self._error(f"unknown ai tool execution job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/ai/orchestrator/jobs":
                self._handle_ai_orchestrator_jobs_get()
                return

            if path.startswith("/api/ai/orchestrator/jobs/"):
                job_id = path[len("/api/ai/orchestrator/jobs/"):].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = ORCHESTRATOR_SERVICE.get_plan_job(unquote(job_id))
                if not job:
                    self._error(f"unknown ai orchestrator job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/tts/models":
                self._tts_json(lambda: {"models": bridge_tts.list_models()}, "models")
                return

            if path == "/api/tts/devices":
                self._tts_json(lambda: bridge_tts.get_devices(), "devices")
                return

            if path == "/api/tts/config":
                self._tts_json(lambda: bridge_tts.get_config(), "config")
                return

            if path == "/api/tts/voices":
                self._tts_json(lambda: bridge_tts.list_voices(), "voices")
                return

            if path == "/api/tts/schema":
                self._tts_json(lambda: bridge_tts.get_schema(), "schema")
                return

            if path.startswith("/api/tts/schema/"):
                model = path[len("/api/tts/schema/"):].strip("/")
                if not model:
                    self._error("model required", 400)
                    return
                self._tts_json(lambda: bridge_tts.get_schema(unquote(model)), "schema model")
                return

            if path.startswith("/api/tts/models/") and path.endswith("/capabilities"):
                model = path[len("/api/tts/models/"):-len("/capabilities")].strip("/")
                if not model:
                    self._error("model required", 400)
                    return
                self._tts_json(lambda: bridge_tts.get_capabilities(unquote(model)), "capabilities")
                return

            if path.startswith("/api/tts/models/") and path.endswith("/voices"):
                model = path[len("/api/tts/models/"):-len("/voices")].strip("/")
                if not model:
                    self._error("model required", 400)
                    return
                self._tts_json(lambda: bridge_tts.list_builtin_voices(unquote(model)), "model voices")
                return

            if path == "/api/tts/jobs":
                self._json({
                    "jobs": (
                        bridge_tts_workflow.list_timeline_tts_batch_jobs()
                        + bridge_tts_providers.list_jobs()
                    )
                })
                return

            if path.startswith("/api/tts/jobs/") and path.endswith("/result"):
                job_id = path[len("/api/tts/jobs/"):-len("/result")].strip("/")
                result = bridge_tts_workflow.get_timeline_tts_batch_result(unquote(job_id))
                if result is None:
                    job = bridge_tts_workflow.get_timeline_tts_batch_job(unquote(job_id))
                    if not job:
                        self._error(f"unknown timeline TTS job: {job_id}", 404)
                        return
                    self._error("timeline TTS result is not ready", 409)
                    return
                self._json({"result": result})
                return

            if path.startswith("/api/tts/jobs/") and path.endswith("/diagnostics"):
                job_id = path[len("/api/tts/jobs/"):-len("/diagnostics")].strip("/")
                diagnostics = bridge_tts_workflow.get_timeline_tts_batch_diagnostics(unquote(job_id))
                if diagnostics is None:
                    self._error(f"unknown timeline TTS job: {job_id}", 404)
                    return
                self._json(diagnostics)
                return

            if path.startswith("/api/tts/jobs/"):
                job_id = path[len("/api/tts/jobs/"):].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = (
                    bridge_tts_workflow.get_timeline_tts_batch_job(unquote(job_id))
                    or bridge_tts_providers.get_job(unquote(job_id))
                )
                if not job:
                    self._error(f"unknown tts job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/gpu/list":
                # Full snapshot — used on first paint of the GPU modal
                self._json({
                    "available": bridge_gpu.has_nvidia_smi(),
                    "gpus": bridge_gpu.list_gpus(),
                })
                return

            if path == "/api/gpu/stats":
                # Lightweight — call this on the polling tick (every 1-2s)
                self._json({"stats": bridge_gpu.gpu_stats()})
                return


            if path == "/style.css":
                self._serve_file(WEB_DIR / "style.css", "text/css; charset=utf-8")
                return

            if path.startswith("/src/"):
                rel = path[len("/src/"):]
                if ".." in rel or rel.startswith("/"):
                    self.send_error(400)
                    return
                target = WEB_DIR / "src" / rel
                # resolve inside WEB_DIR only
                try:
                    target.resolve().relative_to(WEB_DIR.resolve())
                except ValueError:
                    self.send_error(400)
                    return
                ct = "text/javascript; charset=utf-8" if rel.endswith(".js") else None
                self._serve_file(target, ct)
                return

            if path.startswith("/media/"):
                ref = unquote(path[len("/media/"):])
                abs_path = resolve_ref(ref)
                if not abs_path:
                    self.send_error(404)
                    return
                p = Path(abs_path)
                if not p.exists():
                    self.send_error(410)
                    return
                self._serve_file(p, allow_range=True)
                return

            if path.startswith("/exports/"):
                name = unquote(path[len("/exports/"):])
                # First-level filter rejects obvious bad chars cheaply.
                if not _SAFE_NAME.match(name):
                    self.send_error(400)
                    return
                # Second-level: resolve symlinks and verify the final path
                # still sits inside EXPORTS_DIR. Catches edge-cases the
                # regex allows (".. mp4", "...", trailing-dot weirdness)
                # plus any future symlink-injection vector.
                try:
                    p = (EXPORTS_DIR / name).resolve(strict=False)
                    p.relative_to(EXPORTS_DIR.resolve())
                except (ValueError, OSError):
                    self.send_error(400)
                    return
                if not p.is_file():
                    self.send_error(404)
                    return
                self._serve_file(p, allow_range=True)
                return

            self.send_error(404)
        except Exception:
            log.error("GET %s failed:\n%s", path, traceback.format_exc())
            try:
                self._error("internal error", 500)
            except Exception:
                pass

    # ── POST
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._guard_or_fail(path):
            return
        if not self._auth_or_fail(path, parsed.query):
            return
        if path.startswith("/api/"):
            self._route_match = bridge_http.match_route("POST", path)
            if self._route_match is None:
                self.send_error(404)
                return
        try:
            if path.startswith("/api/") and bridge_http.dispatch_route(
                self._route_match, self
            ):
                return
            if path == "/api/startup/ui-ready":
                body = self._read_json(log_payload=False) or {}
                validation = bridge_runtime.validate_ui_readiness(body, RUNTIME_IDENTITY)
                if not validation["ok"]:
                    STARTUP_HEALTH.mark(
                        "ui_ready",
                        False,
                        errors=validation["errors"],
                    )
                    self._json(
                        {
                            "ok": False,
                            "error": "UI readiness identity or contract did not match",
                            "errors": validation["errors"],
                        },
                        409,
                    )
                    return
                STARTUP_HEALTH.mark(
                    "ui_ready",
                    True,
                    client=str(body.get("client") or "web")[:80],
                    schema=validation["schema"],
                    api_contract=validation["api_contract"],
                    ui_contract=validation["ui_contract"],
                    critical_modules=validation["critical_modules"],
                    critical_dom=validation["critical_dom"],
                )
                self._json({"ok": True, "startup": STARTUP_HEALTH.snapshot()})
                return

            if path == "/api/storage/cleanup/plan":
                body = self._read_json() or {}
                categories = body.get("categories")
                if categories is not None and not isinstance(categories, list):
                    self._error("categories must be a list", 400)
                    return
                plan = bridge_storage.plan_cleanup(categories)
                self._json({"ok": True, "plan": plan})
                return

            if path == "/api/storage/cleanup/execute":
                body = self._read_json() or {}
                result = bridge_storage.execute_cleanup(
                    str(body.get("plan_id") or ""),
                    confirm=_json_bool(body.get("confirm"), False),
                )
                self._json({"ok": bool(result.get("ok")), "cleanup": result})
                return

            if path == "/api/storage/webview/maintenance":
                body = self._read_json() or {}
                result = bridge_storage.schedule_webview_maintenance(
                    str(body.get("mode") or "safe-cache"),
                    confirm=_json_bool(body.get("confirm"), False),
                )
                self._json(result)
                return

            if path == "/api/media/register":
                self._handle_media_register()
                return

            if path == "/api/media/delete":
                self._handle_media_delete()
                return

            if path == "/api/drop/resolve":
                self._handle_drop_resolve()
                return

            if path == "/api/media/thumbnail":
                self._handle_media_thumbnail()
                return

            if path == "/api/media/waveform":
                self._handle_media_waveform()
                return

            if path == "/api/media/audio-analysis":
                self._handle_media_audio_analysis()
                return

            if path.startswith("/api/audio/install/") and path.endswith("/cancel"):
                job_id = path[len("/api/audio/install/"):-len("/cancel")].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = bridge_audiogen.cancel_install_job(unquote(job_id))
                if not job:
                    self._error(f"unknown audio install job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/tts/cache/audit":
                self._json({
                    "cache": bridge_tts_workflow.audit_generated_tts_cache(
                        delete_unreferenced=False)
                })
                return

            if path == "/api/audio/install":
                self._handle_audio_install()
                return

            if path == "/api/audio/generate":
                self._handle_audio_generate()
                return

            if path == "/api/audio/generate_random":
                self._handle_audio_generate_random()
                return

            if path == "/api/tts/dryrun":
                self._handle_tts_dryrun()
                return

            if path == "/api/tts/defaults":
                self._handle_tts_defaults_save()
                return

            if path == "/api/ai/defaults":
                self._handle_ai_defaults_save()
                return

            if path == "/api/ai/credentials/session":
                self._handle_ai_session_credential_set()
                return

            if path == "/api/ai/credentials/session/clear":
                self._handle_ai_session_credential_clear()
                return

            if path == "/api/ai/routing/resolve":
                self._handle_ai_routing_resolve()
                return

            if path == "/api/ai/providers/test":
                self._handle_ai_provider_test()
                return

            if path == "/api/ai/chat":
                self._handle_ai_chat()
                return

            if path == "/api/ai/structured":
                self._handle_ai_structured()
                return

            if path == "/api/ai/runtime/status":
                self._handle_ai_runtime_status()
                return

            if path == "/api/ai/compatibility/probe":
                self._handle_ai_compatibility_probe()
                return

            if path == "/api/ai/skills/pack":
                self._handle_ai_skills_pack()
                return

            if path.startswith("/api/ai/codex/install/") and path.endswith("/cancel"):
                job_id = path[len("/api/ai/codex/install/"):-len("/cancel")].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = bridge_codex_provider.cancel_install_job(unquote(job_id))
                if not job:
                    self._error("unknown Codex install job", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/ai/codex/rollback":
                try:
                    self._json(bridge_codex_provider.rollback_dependency())
                except RuntimeError as exc:
                    self._error(str(exc), 400)
                return

            if path == "/api/ai/codex/install":
                body = self._read_json() or {}
                try:
                    install_timeout = int(float(body.get("timeout_seconds") or 900))
                except (TypeError, ValueError):
                    self._error("timeout_seconds must be numeric", 400)
                    return
                result = bridge_codex_provider.install_dependency_async(
                    confirm=_json_bool(body.get("confirm"), False),
                    timeout_seconds=install_timeout,
                    version=str(body.get("version") or ""),
                )
                status = 202 if result.get("ok") and result.get("job") else int(result.get("status") or 400)
                self._json(result, status)
                return

            if self._handle_ai_xai_post(path):
                return

            if path == "/api/ai/companions/tq_server/probe":
                self._handle_ai_tq_server_probe()
                return

            if path == "/api/ai/orchestrator/plan":
                self._handle_ai_orchestrator_plan()
                return

            if path == "/api/ai/orchestrator/apply":
                self._handle_ai_orchestrator_apply()
                return

            if path == "/api/ai/orchestrator/tool-jobs":
                self._handle_ai_orchestrator_tool_job_create()
                return

            if path.startswith("/api/ai/orchestrator/tool-jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/ai/orchestrator/tool-jobs/"):-len("/cancel")].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = ORCHESTRATOR_SERVICE.cancel_tool_job(unquote(job_id))
                if not job:
                    self._error(f"unknown ai tool execution job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/ai/orchestrator/jobs":
                self._handle_ai_orchestrator_job_create()
                return

            if path.startswith("/api/ai/orchestrator/jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/ai/orchestrator/jobs/"):-len("/cancel")].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = ORCHESTRATOR_SERVICE.cancel_plan_job(unquote(job_id))
                if not job:
                    self._error(f"unknown ai orchestrator job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path.startswith("/api/tool/jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/tool/jobs/"):-len("/cancel")].strip("/")
                with _DIRECT_TOOL_FUTURES_LOCK:
                    future = _DIRECT_TOOL_FUTURES.get(job_id)
                if future is not None:
                    future.cancel()
                job = _DIRECT_TOOL_JOBS.request_cancel(job_id, "cancel requested by API")
                if not job:
                    self._error(f"unknown tool job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/tts/generate":
                self._handle_tts_generate()
                return

            if path == "/api/tts/generate_sync":
                self._handle_tts_generate_sync()
                return

            if path == "/api/tts/generate_timeline":
                self._handle_tts_generate_timeline()
                return

            if path == "/api/tts/generate_timeline_batch":
                self._handle_tts_generate_timeline_batch()
                return

            if path == "/api/tts/assets/audit":
                self._handle_tts_assets_audit(cleanup=False)
                return

            if path == "/api/tts/assets/cleanup":
                self._handle_tts_assets_audit(cleanup=True)
                return

            if path == "/api/tts/cache/cleanup":
                self._json({
                    "cache": bridge_tts_workflow.audit_generated_tts_cache(
                        delete_unreferenced=True)
                })
                return

            if path == "/api/tts/install":
                self._handle_tts_install()
                return

            if path.startswith("/api/tts/jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/tts/jobs/"):-len("/cancel")].strip("/")
                self._handle_tts_cancel(job_id)
                return

            if path.startswith("/api/tts/jobs/") and path.endswith("/retry"):
                job_id = path[len("/api/tts/jobs/"):-len("/retry")].strip("/")
                self._handle_tts_retry(job_id)
                return

            if path == "/api/audio/install_soundfont":
                self._handle_audio_install_soundfont()
                return

            if path == "/api/audio/rollback":
                body = self._read_json() or {}
                asset = str(body.get("asset") or "soundfont").strip().lower()
                try:
                    if asset == "python":
                        result = bridge_audiogen.rollback_python_dependencies()
                    elif asset == "soundfont":
                        result = bridge_audiogen.rollback_soundfont(
                            str(body.get("key") or "default")
                        )
                    else:
                        self._error("asset must be 'python' or 'soundfont'", 400)
                        return
                    self._json(result)
                except RuntimeError as exc:
                    self._error(str(exc), 400)
                return

            if path == "/api/beats/manual":
                self._handle_beats_manual()
                return

            if path.startswith("/api/beats/analyze/jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/beats/analyze/jobs/"):-len("/cancel")].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = bridge_beats.cancel_analysis_job(unquote(job_id))
                if not job:
                    self._error(f"unknown beat analysis job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/beats/analyze":
                self._handle_beats_analyze()
                return

            if path == "/api/project/current":
                self._handle_project_current_post()
                return

            if path == "/api/project/draft":
                self._handle_project_draft()
                return

            if path == "/api/project/save":
                self._handle_project_save()
                return

            if path == "/api/project/load":
                self._handle_project_load()
                return

            if path == "/api/project/import":
                self._handle_project_import()
                return

            if path == "/api/project/relink":
                self._handle_project_relink()
                return

            if path == "/api/project/patch":
                self._handle_project_patch()
                return

            if path == "/api/project/clips/add":
                self._handle_project_clips_add()
                return

            if path == "/api/project/beat_reactors/apply":
                self._handle_project_beat_reactors_apply()
                return

            if path == "/api/project/subtitles/import":
                self._handle_project_subtitles_import()
                return

            if path == "/api/project/delete":
                self._handle_project_delete()
                return

            if path == "/api/project/validate":
                self._handle_project_validate()
                return

            if path == "/api/project/render":
                self._handle_project_render()
                return

            if path.startswith("/api/models/download/") and path.endswith("/cancel"):
                job_id = path[len("/api/models/download/"):-len("/cancel")].strip("/")
                if not job_id:
                    self._error("job_id required", 400)
                    return
                job = bridge_models.cancel_download_job(unquote(job_id))
                if not job:
                    self._error(f"unknown model download job: {job_id}", 404)
                    return
                self._json({"job": job})
                return

            if path == "/api/models/download":
                self._handle_model_download()
                return

            if path == "/api/models/rollback":
                body = self._read_json()
                model_id = str(body.get("model") or body.get("id") or "").strip()
                if not model_id:
                    self._error("missing model", 400)
                    return
                try:
                    self._json(bridge_models.rollback_model(model_id))
                except (ValueError, RuntimeError) as exc:
                    self._error(str(exc), 400)
                return

            if path == "/api/render/jobs":
                self._handle_render_job_submit()
                return

            if path.startswith("/api/render/jobs/"):
                self._handle_render_job_action(path)
                return

            if path == "/api/render":
                self._handle_render()
                return

            if path == "/api/shutdown":
                self._handle_shutdown()
                return

            if path == "/api/log":
                self._handle_frontend_log()
                return

            if path.startswith("/api/tool/"):
                name = path[len("/api/tool/"):]
                if name not in TOOLS:
                    log.warning("tool not found: %s (known: %s)", name, sorted(TOOLS.keys()))
                    self._error(f"unknown tool: {name}", 404)
                    return
                body = self._read_json()
                job_id = "tool_" + uuid.uuid4().hex[:16]
                job = _DIRECT_TOOL_JOBS.create(
                    owner=f"tool:{name}",
                    public={"tool": name, "request_path": path},
                    job_id=job_id,
                )
                cancel_token = _DIRECT_TOOL_JOBS.token(job_id)
                if isinstance(body, dict):
                    body["_cancel_event"] = cancel_token
                deadline = _TOOL_DEADLINES.get(name, _TOOL_DEFAULT_DEADLINE)
                t0 = time.perf_counter()
                log.info("tool/%s: invoking (deadline=%.0fs)", name, deadline)

                def invoke_tool():
                    if cancel_token is not None and cancel_token.is_set():
                        _DIRECT_TOOL_JOBS.transition(
                            job_id, JobState.CANCELED, error="canceled before start"
                        )
                        return {"error": "tool canceled", "canceled": True}
                    _DIRECT_TOOL_JOBS.transition(job_id, JobState.RUNNING)
                    try:
                        value = TOOLS[name]["fn"](body)
                    except Exception as exc:
                        _DIRECT_TOOL_JOBS.transition(
                            job_id,
                            JobState.FAILED,
                            error=str(exc),
                        )
                        raise
                    if cancel_token is not None and cancel_token.is_set():
                        _DIRECT_TOOL_JOBS.transition(
                            job_id,
                            JobState.CANCELED,
                            error="canceled",
                            diagnostics={"result": _summarize_obj(value)},
                        )
                    elif isinstance(value, dict) and value.get("error"):
                        _DIRECT_TOOL_JOBS.transition(
                            job_id,
                            JobState.FAILED,
                            error=value.get("error"),
                        )
                    else:
                        _DIRECT_TOOL_JOBS.transition(
                            job_id,
                            JobState.SUCCEEDED,
                            progress=100,
                            diagnostics={"result": _summarize_obj(value)},
                        )
                    return value

                try:
                    fut = _TOOL_EXECUTOR.submit(
                        invoke_tool,
                        admission_timeout=env_float("VME_TOOL_ADMISSION_TIMEOUT", 0.05, 0.0, 5.0),
                        owner=f"tool:{name}:{job_id}",
                    )
                except AdmissionRejected as exc:
                    _DIRECT_TOOL_JOBS.transition(job_id, JobState.FAILED, error=str(exc))
                    retry = max(1, int(math.ceil(exc.retry_after)))
                    self._json(
                        {"error": str(exc), "retry_after": retry, "overloaded": True},
                        exc.status,
                        {"Retry-After": str(retry)},
                    )
                    return
                with _DIRECT_TOOL_FUTURES_LOCK:
                    _DIRECT_TOOL_FUTURES[job_id] = fut

                def release_tool_future(done: concurrent.futures.Future) -> None:
                    with _DIRECT_TOOL_FUTURES_LOCK:
                        _DIRECT_TOOL_FUTURES.pop(job_id, None)
                    if done.cancelled():
                        with contextlib.suppress(ValueError):
                            _DIRECT_TOOL_JOBS.transition(
                                job_id, JobState.CANCELED, error="canceled before start"
                            )

                fut.add_done_callback(release_tool_future)
                try:
                    result = fut.result(timeout=deadline)
                except concurrent.futures.TimeoutError:
                    elapsed = (time.perf_counter() - t0) * 1000
                    log.warning("tool/%s [%.0fms]: TIMEOUT after %.0fs",
                                 name, elapsed, deadline)
                    pending = _DIRECT_TOOL_JOBS.request_cancel(
                        job_id, f"deadline exceeded after {deadline:.0f}s"
                    )
                    grace = env_float("VME_TOOL_CANCEL_GRACE_SECONDS", 5.0, 0.1, 60.0)
                    try:
                        fut.result(timeout=grace)
                    except concurrent.futures.TimeoutError:
                        self._json(
                            {
                                "error": f"tool exceeded {deadline:.0f}s; cancellation is still pending",
                                "job": _DIRECT_TOOL_JOBS.get(job_id) or pending,
                                "underlying_work_active": True,
                            },
                            202,
                            {"Retry-After": "1"},
                        )
                        return
                    except Exception:
                        pass
                    self._json(
                        {
                            "error": f"tool timed out after {deadline:.0f}s and stopped",
                            "job": _DIRECT_TOOL_JOBS.get(job_id),
                            "underlying_work_active": False,
                        },
                        504,
                    )
                    return
                elapsed = (time.perf_counter() - t0) * 1000
                if isinstance(result, dict) and result.get("error"):
                    log.warning("tool/%s [%.0fms]: error=%s", name, elapsed, result["error"])
                else:
                    log.info("tool/%s [%.0fms]: ok", name, elapsed)
                self._json(
                    result if isinstance(result, dict) else {"result": result},
                    200,
                    {"X-VME-Job-ID": job_id},
                )
                return

            self.send_error(404)
        except bridge_storage.StorageError as e:
            self._error(str(e), 409)
        except _RequestBodyError as e:
            # Body couldn't be read (bad Content-Length / oversized). Emit
            # exactly ONE response here instead of letting a handler proceed
            # on {} and write a second. (Audit M1)
            self._error(str(e), e.status)
        except Exception as e:
            log.error("POST %s failed:\n%s", path, traceback.format_exc())
            self._error(f"internal: {e}", 500)

    # ── Route handlers
    def _handle_media_refs(self, query: str = ""):
        from urllib.parse import parse_qs
        q = parse_qs(query or "")
        media_type = (q.get("media_type") or q.get("type") or [""])[0].strip().lower()
        sort_key = (q.get("sort") or ["added"])[0].strip().lower()
        order = (q.get("order") or ["desc"])[0].strip().lower()
        rows = list_refs()
        if media_type:
            rows = [
                item for item in rows
                if str(item.get("media_type") or "").lower() == media_type
            ]
        sorters = {
            "added": lambda item: float(item.get("added") or 0),
            "filename": lambda item: str(item.get("filename") or "").lower(),
            "size": lambda item: int(item.get("size") or 0),
            "duration": lambda item: float(item.get("duration") or 0),
            "media_type": lambda item: str(item.get("media_type") or "").lower(),
        }
        key_fn = sorters.get(sort_key, sorters["added"])
        rows.sort(key=key_fn, reverse=(order != "asc"))
        self._json({
            "items": rows,
            "count": len(rows),
            "sort": sort_key if sort_key in sorters else "added",
            "order": "asc" if order == "asc" else "desc",
        })

    def _handle_media_delete(self):
        body = self._read_json()
        refs = body.get("refs")
        if refs is None and body.get("ref"):
            refs = [body.get("ref")]
        if not isinstance(refs, list):
            self._error("refs must be a list")
            return
        results = []
        for ref in refs:
            if not isinstance(ref, str) or not ref.startswith("ref_"):
                results.append({"ref": ref, "removed": False, "error": "invalid ref"})
                continue
            results.append(unregister_ref(ref))
        self._json({
            "ok": all(item.get("removed") for item in results) if results else True,
            "results": results,
        })

    def _handle_exports_list(self):
        items = []
        walk = bridge_storage.WalkState()
        files: list[tuple[Path, os.stat_result]] = []
        for p, is_dir in bridge_storage.bounded_walk(
            EXPORTS_DIR,
            walk,
            max_entries=EXPORT_LIST_SCAN_MAX_ENTRIES,
            recursive=False,
        ):
            if is_dir:
                continue
            try:
                stat = p.stat()
                if p.is_file():
                    files.append((p, stat))
            except OSError as exc:
                if len(walk.errors) < 20:
                    walk.errors.append(f"{p}: {exc}")
                continue
        files.sort(key=lambda row: row[1].st_mtime, reverse=True)
        for p, stat in files[:500]:
            items.append({
                "name": p.name,
                "path": str(p),
                "url": f"/exports/{p.name}",
                "size": stat.st_size,
                "modified": stat.st_mtime,
            })
        self._json({
            "items": items,
            "count": len(items),
            "dir": str(EXPORTS_DIR),
            "scan_truncated": walk.truncated,
            "scan_errors": walk.errors,
        })

    def _handle_export_reveal(self, query: str = ""):
        from urllib.parse import parse_qs
        q = parse_qs(query or "")
        name = (q.get("name") or [""])[0].strip()
        if not name:
            self._error("name required", 400)
            return
        name = Path(name).name
        if not _SAFE_NAME.match(name):
            self._error("invalid export name", 400)
            return
        try:
            p = (EXPORTS_DIR / name).resolve(strict=False)
            p.relative_to(EXPORTS_DIR.resolve())
        except (ValueError, OSError):
            self._error("invalid export path", 400)
            return
        if not p.is_file():
            self._error("export not found", 404)
            return
        stat = p.stat()
        self._json({
            "name": p.name,
            "path": str(p),
            "dir": str(EXPORTS_DIR),
            "url": f"/exports/{p.name}",
            "size": stat.st_size,
            "modified": stat.st_mtime,
        })

    def _handle_media_register(self):
        body = self._read_json()
        raw_paths = body.get("paths") or []
        if not isinstance(raw_paths, list):
            self._error("paths must be a list")
            return
        items = []
        errors = []
        # First pass: cheap, thread-local validation (protocol guard + exists).
        prelim = []  # list of (raw, wsl, Path)
        for raw in raw_paths:
            if not isinstance(raw, str) or not raw.strip():
                continue
            proto_err = bridge_tools._input_path_error(raw)
            if proto_err:
                errors.append({"path": raw, "error": proto_err})
                continue
            wsl = to_wsl_path(raw)
            p = Path(wsl)
            if not p.exists() or not p.is_file():
                errors.append({"path": raw, "error": "not found"})
                continue
            prelim.append((raw, wsl, p))
        # Second pass: probe concurrently. ffprobe on a cold drvfs-mounted
        # Windows file can take tens of seconds; a serial loop made a
        # multi-file import block one handler thread for sum(probe) instead of
        # max(probe). Real ffprobe concurrency is still capped by
        # bridge_core.MEDIA_PROBE_SEM (acquired inside probe_video), so this
        # can't fork 50 subprocesses at once. (Audit M18)
        if prelim:
            probed = bridge_tools.probe_video_batch(
                [entry[1] for entry in prelim],
                timeout=60.0,
            )
            for (raw, wsl, p), info in zip(prelim, probed):
                if info.get("error"):
                    errors.append({"path": raw, "error": info["error"]})
                    continue
                meta = {
                    "filename": p.name,
                    "size": p.stat().st_size,
                    "duration": info.get("duration", 0.0),
                    "width": info.get("width", 0),
                    "height": info.get("height", 0),
                    "codec": info.get("codec", ""),
                    "audio_codec": info.get("audio_codec", ""),
                    "fps": info.get("fps", 0.0),
                    "has_audio": info.get("has_audio", False),
                    "media_type": info.get("media_type", "video"),
                    "source_size": info.get("source_size", p.stat().st_size),
                    "source_mtime_ns": str(info.get("source_mtime_ns", p.stat().st_mtime_ns)),
                }
                ref = register_ref(wsl, meta)
                log.info("registered %s → %s (%s, %dx%d, %.1fs)",
                         ref, p.name, meta["codec"], meta["width"],
                         meta["height"], meta["duration"])
                items.append(dict(meta, ref=ref, path=wsl, original=raw))
        if errors:
            log.warning("media/register: %d ok, %d failed: %s",
                        len(items), len(errors),
                        _summarize_obj(errors))
        self._json({"items": items, "errors": errors})

    def _handle_drop_resolve(self):
        body = self._read_json()
        raw_files = body.get("files") or []
        if not isinstance(raw_files, list):
            self._error("files must be a list")
            return

        requested = []
        for item in raw_files:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            try:
                size = int(float(item.get("size") or 0))
            except (TypeError, ValueError):
                size = 0
            requested.append({"name": name, "size": max(0, size)})

        if not requested:
            self._json({"resolved": [], "unresolved": [], "candidate_count": 0})
            return

        candidates = _query_explorer_file_candidates()
        by_key: dict[tuple[str, int], list[dict]] = {}
        by_name: dict[str, list[dict]] = {}
        for cand in candidates:
            name = str(cand.get("name") or "")
            path = str(cand.get("path") or "")
            try:
                size = int(cand.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            if not name or not path:
                continue
            by_key.setdefault((name, size), []).append(cand)
            by_name.setdefault(name, []).append(cand)

        resolved = []
        unresolved = []
        for req in requested:
            matches = by_key.get((req["name"], req["size"]), [])
            if not matches and req["size"] == 0:
                name_matches = by_name.get(req["name"], [])
                if len(name_matches) == 1:
                    matches = name_matches
            if matches:
                cand = matches[0]
                resolved.append({
                    "name": req["name"],
                    "size": req["size"],
                    "path": cand["path"],
                })
            else:
                unresolved.append(req["name"])

        log.info("drop/resolve: %d candidate(s), %d/%d resolved",
                 len(candidates), len(resolved), len(requested))
        if unresolved:
            log.info("drop/resolve unresolved: %s", _summarize_obj(unresolved))
        self._json({
            "resolved": resolved,
            "unresolved": unresolved,
            "candidate_count": len(candidates),
        })

    def _handle_media_thumbnail(self):
        body = self._read_json()
        ref = body.get("ref", "")
        try:
            t = float(body.get("time", 0.0))
        except (TypeError, ValueError):
            t = 0.0  # garbage 'time' → 0.0 instead of a 500 (audit L5)
        try:
            width = int(body.get("width", 160) or 160)
        except (TypeError, ValueError):
            width = 160
        width = max(32, min(2048, width))
        abs_path = resolve_ref(ref)
        if not abs_path:
            self._error("unknown ref", 404)
            return
        # ffmpeg concurrency is capped inside thumbnail_data_url (MEDIA_PROBE_SEM).
        data_url = bridge_tools.thumbnail_data_url(abs_path, t, width)
        if data_url.startswith("data:"):
            self._json({"ref": ref, "image": data_url})
        else:
            self._error(data_url or "thumbnail failed", 500)

    def _handle_media_waveform(self):
        body = self._read_json()
        ref = body.get("ref", "")
        try:
            count = int(body.get("count", 128) or 128)
        except (TypeError, ValueError):
            count = 128
        abs_path = resolve_ref(ref)
        if not abs_path:
            self._error("unknown ref", 404)
            return
        # ffmpeg concurrency is capped inside waveform_peaks (MEDIA_PROBE_SEM).
        result = bridge_tools.waveform_peaks(abs_path, count)
        if result.get("error"):
            self._error(result["error"], 500)
        else:
            self._json({"ref": ref, **result})

    def _handle_media_audio_analysis(self):
        body = self._read_json()
        ref = str(body.get("ref") or "").strip()
        abs_path = resolve_ref(ref)
        if not abs_path:
            self._error("unknown ref", 404)
            return
        result = bridge_tools.audio_loudness_analysis(abs_path)
        if result.get("error"):
            self._error(result["error"], 500)
        else:
            self._json({"ref": ref, **result})

    def _handle_audio_install(self):
        # Body is small: {confirm: true, force?: bool}. ``force`` deactivates
        # optional extension/SoundFont pointers without touching bundled or
        # immutable runtime files; missing phases are then reinstalled.
        body = self._read_json() or {}
        if not _json_bool(body.get("confirm"), False):
            self._error("confirm=true is required for explicit audio dependency installation", 400)
            return
        force = _json_bool(body.get("force"), False)
        try:
            if force:
                bridge_audiogen.reset_install()
            job_id = bridge_audiogen.install_async()
            status = bridge_audiogen.setup_status()
            self._json({
                "job_id": job_id,
                "forced": force,
                "setup_status": status,
            })
        except bridge_audiogen.AudioBusyError as e:
            # Generate is in flight — install would corrupt fluidsynth/sf
            # under the renderer. Frontend should retry shortly.
            self._json({"error": str(e), "audio_busy": True}, 409)
        except Exception as e:
            log.error("audio install kickoff failed:\n%s", traceback.format_exc())
            self._error(f"install failed: {e}", 500)

    def _audio_finish_from_body(self, body: dict):
        raw = body.get("finish") if isinstance(body, dict) else None
        if isinstance(raw, dict):
            finish = dict(raw)
        elif isinstance(raw, str):
            finish = {"profile": raw}
        else:
            finish = {}
        aliases = {
            "finish_profile": "profile",
            "finishProfile": "profile",
            "bass": "bass_presence",
            "bass_level": "bass_presence",
            "bassPresence": "bass_presence",
            "lead": "lead_focus",
            "lead_level": "lead_focus",
            "leadFocus": "lead_focus",
            "melody": "lead_focus",
            "punch": "drum_punch",
            "drum_punch": "drum_punch",
            "drumPunch": "drum_punch",
            "pad_space": "pad_space",
            "padSpace": "pad_space",
            "master_gain_db": "master_gain_db",
            "masterGainDb": "master_gain_db",
        }
        for src, dst in aliases.items():
            if src in body:
                finish[dst] = body.get(src)
        return finish or None

    def _handle_audio_generate(self):
        body = self._read_json()
        # Canonical param name is `style`. `style_id` is accepted as a legacy
        # alias from older callers; new integrations should use `style`.
        style_id = str(body.get("style") or body.get("style_id") or "").strip()
        if not style_id:
            self._error("style required")
            return
        try:
            duration = float(body.get("duration", 30.0))
        except (TypeError, ValueError):
            duration = 30.0
        key = body.get("key")
        try:
            tempo = float(body["tempo"]) if body.get("tempo") not in (None, "") else None
        except (TypeError, ValueError):
            tempo = None
        try:
            seed = int(body["seed"]) if body.get("seed") not in (None, "") else None
        except (TypeError, ValueError):
            seed = None
        # Optional output filename override. Stripped to a basename and
        # forced to end in .wav by bridge_audiogen.generate().
        name = body.get("name") or body.get("filename") or None
        if name is not None:
            name = str(name).strip() or None
        finish = self._audio_finish_from_body(body)
        # Refuse if setup not ready, with a 412 so frontend can recover.
        status = bridge_audiogen.setup_status()
        if not status.get("ready"):
            self.send_response(412)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            payload = json.dumps({"error": "audio generator not ready",
                                  "setup_status": status}).encode("utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        style_spec = bridge_audiogen.STYLES.get(style_id)
        if not style_spec:
            self._error(f"generate failed: unknown style: {style_id}", 400)
            return
        backend = str(style_spec.get("backend") or "")
        if backend == "numpy" and not status.get("numpy_ready", status.get("numpy")):
            self._json({
                "error": "NumPy audio backend is not ready",
                "setup_status": status,
            }, 412)
            return
        if backend == "fluidsynth" and not status.get("fluidsynth_ready"):
            self._json({
                "error": "FluidSynth audio backend is not ready",
                "setup_status": status,
            }, 412)
            return
        try:
            item = bridge_audiogen.generate(
                style_id, duration=duration, key=key, tempo=tempo, seed=seed,
                name=name, finish=finish)
            self._json({"item": item})
        except bridge_audiogen.AudioBusyError as e:
            # Engine occupied (install running, or another generate in
            # flight). Frontend retries after a short delay.
            self._json({"error": str(e), "audio_busy": True}, 409)
        except ValueError as e:
            # ValueError means a known-invalid input (unknown style etc.) —
            # surface as 400 so callers can distinguish from server errors.
            self._error(f"generate failed: {e}", 400)
        except Exception as e:
            log.error("audio generate failed:\n%s", traceback.format_exc())
            self._error(f"generate failed: {e}", 500)

    def _handle_audio_install_soundfont(self):
        """POST /api/audio/install_soundfont {key}
        — kicks off background download of an extra SoundFont. Returns
        ``{job_id}`` which the frontend can poll via
        ``/api/audio/install_status?job_id=…`` (same pattern as the main install).
        """
        body = self._read_json() or {}
        key = str(body.get("key") or "").strip()
        if not key:
            self._error("key required ('default' or an approved extra)", 400)
            return
        if not _json_bool(body.get("confirm"), False):
            self._error("confirm=true is required for explicit SoundFont acquisition", 400)
            return
        source_path = str(body.get("source_path") or "").strip()
        if len(source_path) > 32_000:
            self._error("manual source_path is too long", 400)
            return
        try:
            job_id = bridge_audiogen.install_extra_soundfont_async(
                key,
                source_path=source_path or None,
            )
            self._json({"job_id": job_id, "key": key})
        except ValueError as e:
            self._error(f"install_soundfont failed: {e}", 400)
        except Exception as e:
            log.error("audio install_soundfont failed:\n%s", traceback.format_exc())
            self._error(f"install_soundfont failed: {e}", 500)

    def _handle_audio_generate_random(self):
        """POST /api/audio/generate_random — sample a coherent recipe based
        on mood/energy/brightness dials and render it. Returns the same
        media-item shape as /api/audio/generate plus extra fields:
        ``picked_style_id``, ``dials``, ``match_score``, etc."""
        body = self._read_json() or {}
        try:
            duration = float(body.get("duration", 30.0))
        except (TypeError, ValueError):
            duration = 30.0
        def _f(name, default=None):
            v = body.get(name)
            if v in (None, ""):
                return default
            try:
                return float(v)
            except (TypeError, ValueError):
                return default
        mood       = _f("mood")
        energy     = _f("energy")
        brightness = _f("brightness")
        family = body.get("family")
        if family is not None:
            family = str(family).strip() or None
        try:
            seed = int(body["seed"]) if body.get("seed") not in (None, "") else None
        except (TypeError, ValueError):
            seed = None
        name = body.get("name") or body.get("filename") or None
        if name is not None:
            name = str(name).strip() or None
        finish = self._audio_finish_from_body(body)

        status = bridge_audiogen.setup_status()
        if not status.get("ready"):
            self.send_response(412)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            payload = json.dumps({"error": "audio generator not ready",
                                  "setup_status": status}).encode("utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        try:
            item = bridge_audiogen.generate_random(
                duration=duration,
                mood=mood, energy=energy, brightness=brightness,
                family=family, seed=seed, name=name, finish=finish,
            )
            self._json({"item": item})
        except bridge_audiogen.AudioBusyError as e:
            self._json({"error": str(e), "audio_busy": True}, 409)
        except ValueError as e:
            self._error(f"generate_random failed: {e}", 400)
        except Exception as e:
            log.error("audio generate_random failed:\n%s", traceback.format_exc())
            self._error(f"generate_random failed: {e}", 500)


    def _tts_json(self, producer, label: str = "request"):
        try:
            self._json(producer())
        except Exception as e:
            log.warning("tts %s failed: %s", label, e)
            self._tts_error(e)

    def _tts_error(self, exc: Exception):
        status = getattr(exc, "status", 0)
        if isinstance(exc, (bridge_tts.TtsUnreachable, bridge_tts_providers.TtsProviderUnavailable)):
            code = 503
        elif status in (400, 401, 409, 412, 413, 422, 424, 429, 503, 504, 507):
            code = status
        elif status:
            code = 502
        else:
            code = 500
        self._json({
            "error": str(exc),
            "upstream_status": status or None,
        }, code)

    def _tts_payload(self):
        body = self._read_json() or {}
        model = str(body.get("model") or "edge").strip()
        text = str(body.get("text") or "").strip()
        params = _normalize_tts_params(body.get("params") if isinstance(body.get("params"), dict) else {})
        if not model:
            self._error("model required", 400)
            return None
        if not text:
            self._error("text required", 400)
            return None
        body["model"] = model
        body["text"] = text
        body["params"] = params
        return body, model, text, params

    def _handle_tts_dryrun(self):
        payload = self._tts_payload()
        if payload is None:
            return
        body, _model, _text, _params = payload
        try:
            self._json({"dryrun": bridge_tts_providers.dryrun(body)})
        except Exception as e:
            log.warning("tts dryrun failed: %s", e)
            self._tts_error(e)

    def _handle_tts_defaults_save(self):
        try:
            body = self._read_json() or {}
            raw = body.get("settings") if isinstance(body.get("settings"), dict) else body
            settings = bridge_tts_settings.save_global_settings(raw)
            self._json({"settings": settings})
        except _RequestBodyError:
            raise
        except Exception as e:
            log.warning("tts defaults save failed: %s", e)
            self._error(f"tts defaults save failed: {e}", 400)

    def _handle_ai_xai_get(self, path: str, query: str) -> bool:
        if path == "/api/ai/codex/status":
            profile = self._ai_profile_from_query(query)
            self._json(bridge_codex_login.auth_status(profile))
            return True
        if path == "/api/ai/grok/status":
            profile = self._ai_profile_from_query(query)
            self._json(bridge_grok_login.auth_status(profile))
            return True
        if path == "/api/ai/media/capabilities":
            self._json(bridge_ai_media.capabilities())
            return True
        if path == "/api/ai/production/capabilities":
            self._json(bridge_ai_production.capabilities())
            return True
        if path == "/api/ai/production/jobs":
            parsed = parse_qs(query)
            try:
                limit = int((parsed.get("limit") or [30])[0])
            except (TypeError, ValueError):
                self._error("limit must be an integer", 400)
                return True
            self._json({
                "jobs": bridge_ai_production.list_jobs(limit=limit),
                "metrics": bridge_ai_production.metrics(),
            })
            return True
        if path.startswith("/api/ai/production/jobs/"):
            job_id = path[len("/api/ai/production/jobs/"):].strip("/")
            job = bridge_ai_production.get_job(unquote(job_id)) if job_id else None
            if not job:
                self._error("unknown AI full-video job", 404)
            else:
                self._json({"job": job})
            return True
        if path == "/api/ai/media/jobs":
            self._json({"jobs": bridge_ai_media.list_jobs(), "metrics": bridge_ai_media.metrics()})
            return True
        if not path.startswith("/api/ai/media/jobs/"):
            return False
        job_id = path[len("/api/ai/media/jobs/"):].strip("/")
        if not job_id:
            self._error("job_id required", 400)
            return True
        job = bridge_ai_media.get_job(unquote(job_id))
        if not job:
            self._error(f"unknown AI media job: {job_id}", 404)
            return True
        self._json({"job": job})
        return True

    def _handle_ai_xai_post(self, path: str) -> bool:
        if path == "/api/ai/codex/login":
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(dict(body, provider="codex_sdk"))
            result = bridge_codex_login.start_login(
                profile,
                confirm=body.get("confirm") is True,
                method=str(body.get("method") or "device"),
                timeout_seconds=body.get("timeout_seconds") or 600,
            )
            self._json(result, 202 if result.get("ok") else int(result.get("status") or 400))
            return True
        if path.startswith("/api/ai/codex/login/") and path.endswith("/cancel"):
            job_id = path[len("/api/ai/codex/login/"):-len("/cancel")].strip("/")
            job = bridge_codex_login.cancel_login(unquote(job_id)) if job_id else None
            if not job:
                self._error("unknown Codex login job", 404)
            else:
                self._json({"job": job})
            return True
        if path == "/api/ai/codex/logout":
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(dict(body, provider="codex_sdk"))
            result = bridge_codex_login.logout(profile, confirm=body.get("confirm") is True)
            self._json(result, 200 if result.get("ok") else int(result.get("status") or 400))
            return True
        if path == "/api/ai/grok/login":
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(dict(body, provider="grok_build"))
            result = bridge_grok_login.start_login(
                profile,
                confirm=body.get("confirm") is True,
                method=str(body.get("method") or "device"),
                timeout_seconds=body.get("timeout_seconds") or 300,
            )
            self._json(result, 202 if result.get("ok") else int(result.get("status") or 400))
            return True
        if path == "/api/ai/production":
            body = self._read_json(log_payload=False) or {}
            try:
                result = bridge_ai_production.submit_production(body)
            except ValueError as exc:
                self._error(str(exc), 400)
                return True
            self._json(result, 202 if result.get("ok") else int(result.get("status") or 400))
            return True
        if path.startswith("/api/ai/production/jobs/") and path.endswith("/cancel"):
            job_id = path[len("/api/ai/production/jobs/"):-len("/cancel")].strip("/")
            job = bridge_ai_production.cancel_job(unquote(job_id)) if job_id else None
            if not job:
                self._error("unknown AI full-video job", 404)
            else:
                self._json({"job": job})
            return True
        if path.startswith("/api/ai/production/jobs/") and path.endswith("/resume"):
            job_id = path[len("/api/ai/production/jobs/"):-len("/resume")].strip("/")
            body = self._read_json(log_payload=False) or {}
            try:
                result = bridge_ai_production.resume_job(unquote(job_id), body)
            except ValueError as exc:
                self._error(str(exc), 400)
                return True
            self._json(result, 202 if result.get("ok") else int(result.get("status") or 400))
            return True
        if path.startswith("/api/ai/grok/login/") and path.endswith("/cancel"):
            job_id = path[len("/api/ai/grok/login/"):-len("/cancel")].strip("/")
            job = bridge_grok_login.cancel_login(unquote(job_id)) if job_id else None
            if not job:
                self._error("unknown Grok login job", 404)
            else:
                self._json({"job": job})
            return True
        if path == "/api/ai/media/generate":
            body = self._read_json(log_payload=False) or {}
            payload = dict(body)
            payload["profile"] = self._ai_profile_from_body(body)
            try:
                result = bridge_ai_media.submit_generation(payload)
            except ValueError as exc:
                self._error(str(exc), 400)
                return True
            self._json(result, 202 if result.get("ok") else int(result.get("status") or 400))
            return True
        if not (path.startswith("/api/ai/media/jobs/") and path.endswith("/cancel")):
            return False
        job_id = path[len("/api/ai/media/jobs/"):-len("/cancel")].strip("/")
        job = bridge_ai_media.cancel_job(unquote(job_id)) if job_id else None
        if not job:
            self._error("unknown AI media job", 404)
        else:
            self._json({"job": job})
        return True

    def _handle_ai_defaults_save(self):
        try:
            body = self._read_json() or {}
            raw = body.get("settings") if isinstance(body.get("settings"), dict) else body
            settings = bridge_llm_settings.save_global_settings(raw)
            self._json({"settings": settings})
        except _RequestBodyError:
            raise
        except Exception as e:
            log.warning("ai defaults save failed: %s", e)
            self._error(f"ai defaults save failed: {e}", 400)

    def _ai_session_credential_statuses(self, requested_profile_id: str = "") -> list[dict]:
        settings = bridge_llm_settings.read_global_settings()
        profiles = {
            str(item.get("id") or ""): item
            for item in (settings.get("profiles") or [])
            if isinstance(item, dict) and item.get("id")
        }
        if requested_profile_id:
            profile = profiles.get(requested_profile_id, {"id": requested_profile_id})
            return [bridge_llm_credentials.credential_status(profile)]
        for profile_id in bridge_llm_credentials.session_profile_ids():
            profiles.setdefault(profile_id, {"id": profile_id})
        return [
            bridge_llm_credentials.credential_status(profiles[profile_id])
            for profile_id in sorted(profiles)
        ]

    def _handle_ai_session_credentials_get(self, query: str):
        try:
            q = parse_qs(query or "")
            profile_id = str((q.get("profile_id") or [""])[0]).strip()
            if profile_id and not bridge_llm_credentials.normalize_profile_id(profile_id):
                self._error("valid profile_id is required", 400)
                return
            statuses = self._ai_session_credential_statuses(profile_id)
            self._json({
                "schema": "vme.ai.session_credentials",
                "version": 1,
                "persistent": False,
                "credentials": statuses,
            })
        except Exception as e:
            log.warning("ai session credential status failed: %s", e)
            self._error(f"ai session credential status failed: {e}", 400)

    def _handle_ai_session_credential_set(self):
        try:
            body = self._read_json(log_payload=False, strict_json=True) or {}
            if not isinstance(body, dict):
                self._error("session credential request requires a JSON object", 400)
                return
            status = bridge_llm_credentials.set_session_secret(
                body.get("profile_id"),
                body.get("credential"),
            )
            self._json({"credential": status, "persistent": False})
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except Exception as e:
            log.warning("ai session credential set failed: %s", e)
            self._error(f"ai session credential set failed: {e}", 400)

    def _handle_ai_session_credential_clear(self):
        try:
            body = self._read_json(log_payload=False, strict_json=True) or {}
            if not isinstance(body, dict):
                self._error("session credential clear requires a JSON object", 400)
                return
            status = bridge_llm_credentials.clear_session_secret(body.get("profile_id"))
            self._json({"credential": status, "persistent": False})
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except Exception as e:
            log.warning("ai session credential clear failed: %s", e)
            self._error(f"ai session credential clear failed: {e}", 400)

    def _handle_ai_routing_resolve(self):
        try:
            body = self._read_json(log_payload=False, strict_json=True) or {}
            if not isinstance(body, dict):
                self._error("ai routing resolve requires a JSON object", 400)
                return
            global_settings = body.get("global_settings")
            if global_settings is None:
                global_settings = bridge_llm_settings.read_global_settings()
            elif not isinstance(global_settings, dict):
                self._error("global_settings must be an object", 400)
                return
            project_ai = body.get("project_ai")
            if project_ai is not None and not isinstance(project_ai, dict):
                self._error("project_ai must be an object", 400)
                return
            if body.get("roles") is not None and not isinstance(body.get("roles"), list):
                self._error("roles must be an array", 400)
                return
            if body.get("request_route") is not None and not isinstance(body.get("request_route"), dict):
                self._error("request_route must be an object", 400)
                return
            if body.get("request_routing") is not None and not isinstance(body.get("request_routing"), dict):
                self._error("request_routing must be an object", 400)
                return
            if body.get("role") and not body.get("stage"):
                self._error("role requires a stage; use roles for a bulk preview", 400)
                return
            if body.get("request_route") is not None and not body.get("stage"):
                self._error("request_route requires a stage; use request_routing for a bulk preview", 400)
                return
            preview = bridge_llm_settings.build_routing_preview(
                global_settings,
                project_ai,
                stage=str(body.get("stage") or ""),
                role=str(body.get("role") or ""),
                roles=body.get("roles"),
                request_route=body.get("request_route"),
                request_routing=body.get("request_routing"),
            )
            self._json(preview)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except Exception as e:
            log.warning("ai routing resolve failed: %s", e)
            self._error(f"ai routing resolve failed: {e}", 400)

    def _ai_profile_from_query(self, query: str) -> dict:
        q = parse_qs(query or "")
        provider = (q.get("provider") or [""])[0].strip()
        profile_id = (q.get("profile_id") or q.get("profile") or [""])[0].strip()
        settings = bridge_llm_settings.read_global_settings()
        profile = {}
        if profile_id:
            for item in settings.get("profiles") or []:
                if str(item.get("id") or "") == profile_id:
                    profile = item
                    break
            if not profile:
                profile = {"id": profile_id}
        elif not provider:
            profile = bridge_llm_settings.active_profile(settings)
        if provider:
            profile = dict(profile)
            profile["provider"] = provider
        for key in (
            "base_url",
            "model",
            "credential_ref",
            "structured_output_mode",
            "sandbox",
            "thread_mode",
            "approval_mode",
            "cwd",
            "codex_bin",
            "grok_bin",
        ):
            if q.get(key):
                profile = dict(profile)
                profile[key] = (q.get(key) or [""])[0]
        if q.get("allow_local_url"):
            profile = dict(profile)
            profile["allow_local_url"] = _json_bool((q.get("allow_local_url") or [""])[0], False)
        if q.get("timeout_seconds"):
            profile = dict(profile)
            profile["timeout_seconds"] = (q.get("timeout_seconds") or [""])[0]
        return bridge_llm_settings.normalize_profile(profile)

    def _run_provider_call(self, owner: str, fn, /, *args, **kwargs):
        future = _PROVIDER_EXECUTOR.submit(
            fn,
            *args,
            admission_timeout=env_float("VME_AI_PROVIDER_ADMISSION_TIMEOUT", 0.05, 0.0, 2.0),
            owner=f"provider:{owner}",
            **kwargs,
        )
        # Provider implementations own their actual network/SDK deadlines.
        # Waiting for the real completion avoids declaring a timeout while a
        # Python worker is still mutating state in the background.
        return future.result()

    def _send_admission_rejected(self, exc: AdmissionRejected) -> None:
        retry = max(1, int(math.ceil(exc.retry_after)))
        self._json(
            {"error": str(exc), "overloaded": True, "retry_after": retry},
            exc.status,
            {"Retry-After": str(retry)},
        )

    def _ai_profile_from_body(self, body: dict) -> dict:
        source = body if isinstance(body, dict) else {}
        settings = bridge_llm_settings.read_global_settings()
        raw_profile = source.get("profile") if isinstance(source.get("profile"), dict) else None
        if raw_profile is not None:
            profile = dict(raw_profile)
        else:
            profile_id = str(source.get("profile_id") or source.get("profile") or "").strip()
            profile = {}
            if profile_id:
                for item in settings.get("profiles") or []:
                    if str(item.get("id") or "") == profile_id:
                        profile = dict(item)
                        break
            if not profile:
                profile = bridge_llm_settings.active_profile(settings)
        for key in (
            "provider",
            "base_url",
            "model",
            "credential_ref",
            "structured_output_mode",
            "sandbox",
            "thread_mode",
            "approval_mode",
            "cwd",
            "codex_bin",
            "grok_bin",
        ):
            if source.get(key) not in (None, ""):
                profile = dict(profile)
                profile[key] = source.get(key)
        for key in ("allow_local_url", "timeout_seconds", "max_concurrency"):
            if key in source:
                profile = dict(profile)
                profile[key] = source.get(key)
        return bridge_llm_settings.normalize_profile(profile)

    def _ai_api_key_from_body(self, body: dict) -> str:
        source = body if isinstance(body, dict) else {}
        return str(
            source.get("api_key")
            or source.get("key")
            or source.get("credential_value")
            or ""
        )

    def _ai_options_from_body(self, body: dict) -> dict:
        source = body if isinstance(body, dict) else {}
        options = {}
        if isinstance(source.get("options"), dict):
            options.update(source["options"])
        if isinstance(source.get("params"), dict):
            options.update(source["params"])
        for key in (
            "model",
            "temperature",
            "max_tokens",
            "max_completion_tokens",
            "top_p",
            "seed",
            "response_format_mode",
            "supported_parameters",
            "model_supported_parameters",
            "sandbox",
            "cwd",
            "approval_mode",
            "effort",
            "service_tier",
            "personality",
            "summary",
        ):
            if key in source:
                options[key] = source.get(key)
        return options

    def _handle_ai_models(self, query: str):
        try:
            profile = self._ai_profile_from_query(query)
            result = self._run_provider_call("models", bridge_llm_providers.list_models, profile)
            self._json(result)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai models failed: %s", e)
            self._error(f"ai models failed: {e}", 400)

    def _handle_ai_runtime_status_get(self, query: str):
        try:
            q = parse_qs(query or "")
            profile = self._ai_profile_from_query(query)
            previous = (q.get("previous_fingerprint") or q.get("fingerprint") or [""])[0]
            result = self._run_provider_call(
                "runtime-status",
                bridge_llm_providers.runtime_status,
                profile,
                previous_fingerprint=str(previous or ""),
            )
            self._json(result)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai runtime status failed: %s", e)
            self._error(f"ai runtime status failed: {e}", 400)

    def _handle_ai_runtime_status(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(body)
            previous = str(body.get("previous_fingerprint") or body.get("fingerprint") or "")
            result = self._run_provider_call(
                "runtime-status",
                bridge_llm_providers.runtime_status,
                profile,
                api_key=self._ai_api_key_from_body(body),
                previous_fingerprint=previous,
            )
            self._json(result)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai runtime status failed: %s", e)
            self._error(f"ai runtime status failed: {e}", 400)

    def _handle_ai_compatibility_probe(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(body)
            result = self._run_provider_call(
                "compatibility-probe",
                bridge_llm_providers.compatibility_probe,
                profile,
                api_key=self._ai_api_key_from_body(body),
            )
            self._json(result)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai compatibility probe failed: %s", e)
            self._error(f"ai compatibility probe failed: {e}", 400)

    def _handle_ai_skills(self, query: str):
        try:
            q = parse_qs(query or "")
            include_content = _json_bool((q.get("include_content") or ["false"])[0], False)
            self._json(bridge_ai_skills.list_skills(include_content=include_content))
        except Exception as e:
            log.warning("ai skills catalog failed: %s", e)
            self._error(f"ai skills catalog failed: {e}", 400)

    def _handle_ai_skills_pack(self):
        try:
            body = self._read_json() or {}
            skill_ids = body.get("skill_ids") if "skill_ids" in body else body.get("skills")
            if isinstance(skill_ids, str):
                skill_ids = [item.strip() for item in skill_ids.split(",")]
            max_chars = body.get("max_chars") or body.get("skill_prompt_budget_chars") or 16000
            result = bridge_ai_skills.build_skill_prompt_pack(
                skill_ids if isinstance(skill_ids, list) else [],
                max_chars=int(float(max_chars)),
            )
            status = 200 if result.get("ok") else int(result.get("status") or 400)
            self._json(result, status)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except Exception as e:
            log.warning("ai skills pack failed: %s", e)
            self._error(f"ai skills pack failed: {e}", 400)

    def _handle_ai_orchestrator_tools(self, query: str):
        try:
            q = parse_qs(query or "")
            mode = (q.get("mode") or q.get("view") or ["full"])[0]
            self._json(ORCHESTRATOR_SERVICE.tool_catalog(mode=str(mode or "full")))
        except Exception as e:
            log.warning("ai orchestrator tools failed: %s", e)
            self._error(f"ai orchestrator tools failed: {e}", 400)

    def _handle_ai_orchestrator_tool_detail(self, tool_id: str):
        try:
            result = ORCHESTRATOR_SERVICE.tool_detail(unquote(tool_id or ""))
            status = 200 if result.get("ok") else int(result.get("status") or 404)
            self._json(result, status)
        except Exception as e:
            log.warning("ai orchestrator tool detail failed: %s", e)
            self._error(f"ai orchestrator tool detail failed: {e}", 400)

    def _handle_ai_orchestrator_tool_job_create(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(body)
            payload = dict(body)
            payload["profile"] = profile
            job = ORCHESTRATOR_SERVICE.create_tool_job(payload)
            self._json({"job": job}, 202)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            retry = max(1, int(math.ceil(e.retry_after)))
            self._json(
                {"error": str(e), "overloaded": True, "retry_after": retry},
                e.status,
                {"Retry-After": str(retry)},
            )
        except Exception as e:
            log.warning("ai orchestrator tool job create failed: %s", e)
            self._error(f"ai orchestrator tool job create failed: {e}", 400)

    def _handle_ai_orchestrator_tools_registered_get(self):
        self._handle_ai_orchestrator_tools(urlparse(self.path).query)

    def _handle_ai_orchestrator_tool_registered_get(self, tool_id: str):
        self._handle_ai_orchestrator_tool_detail(tool_id)

    def _handle_ai_orchestrator_tool_jobs_get(self):
        self._json(ORCHESTRATOR_SERVICE.list_tool_jobs())

    def _handle_ai_orchestrator_tool_job_get(self, job_id: str):
        if not job_id:
            self._error("job_id required", 400)
            return
        job = ORCHESTRATOR_SERVICE.get_tool_job(job_id)
        if not job:
            self._error(f"unknown ai tool execution job: {job_id}", 404)
            return
        self._json({"job": job})

    def _handle_ai_orchestrator_tool_job_cancel(self, job_id: str):
        if not job_id:
            self._error("job_id required", 400)
            return
        job = ORCHESTRATOR_SERVICE.cancel_tool_job(job_id)
        if not job:
            self._error(f"unknown ai tool execution job: {job_id}", 404)
            return
        self._json({"job": job})

    def _handle_ai_orchestrator_jobs_get(self):
        self._json(ORCHESTRATOR_SERVICE.list_plan_jobs())

    def _handle_ai_orchestrator_job_get(self, job_id: str):
        if not job_id:
            self._error("job_id required", 400)
            return
        job = ORCHESTRATOR_SERVICE.get_plan_job(job_id)
        if not job:
            self._error(f"unknown ai orchestrator job: {job_id}", 404)
            return
        self._json({"job": job})

    def _handle_ai_orchestrator_job_cancel(self, job_id: str):
        if not job_id:
            self._error("job_id required", 400)
            return
        job = ORCHESTRATOR_SERVICE.cancel_plan_job(job_id)
        if not job:
            self._error(f"unknown ai orchestrator job: {job_id}", 404)
            return
        self._json({"job": job})

    def _handle_ai_provider_test(self):
        try:
            body = self._read_json(log_payload=False) or {}
            raw_profile = body.get("profile") if isinstance(body.get("profile"), dict) else body
            api_key = (
                body.get("api_key")
                or body.get("key")
                or body.get("credential_value")
                or ""
            )
            result = self._run_provider_call(
                "test",
                bridge_llm_providers.test_provider,
                raw_profile,
                api_key=str(api_key or ""),
            )
            self._json(result)
        except _RequestBodyError:
            raise
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai provider test failed: %s", e)
            self._error(f"ai provider test failed: {e}", 400)

    def _handle_ai_chat(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(body)
            result = self._run_provider_call(
                "chat",
                bridge_llm_providers.chat_completion,
                profile,
                body.get("messages") if isinstance(body.get("messages"), list) else None,
                prompt=body.get("prompt"),
                options=self._ai_options_from_body(body),
                api_key=self._ai_api_key_from_body(body),
            )
            status = 200 if result.get("ok") else int(result.get("status") or 502)
            self._json(result, status)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai chat failed: %s", e)
            self._error(f"ai chat failed: {e}", 400)

    def _handle_ai_structured(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(body)
            schema = body.get("schema") if isinstance(body.get("schema"), dict) else body.get("json_schema")
            result = self._run_provider_call(
                "structured",
                bridge_llm_providers.structured_completion,
                profile,
                body.get("messages") if isinstance(body.get("messages"), list) else None,
                prompt=body.get("prompt"),
                schema=schema,
                options=self._ai_options_from_body(body),
                api_key=self._ai_api_key_from_body(body),
            )
            status = 200 if result.get("ok") else int(result.get("status") or 422)
            self._json(result, status)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai structured failed: %s", e)
            self._error(f"ai structured failed: {e}", 400)

    def _handle_ai_tq_server_probe(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(dict(body, provider="tq_server"))
            result = self._run_provider_call(
                "tq-probe",
                bridge_llm_providers.tq_server_probe,
                profile,
                api_key=self._ai_api_key_from_body(body),
            )
            status = 200 if result.get("ok") else 503
            self._json(result, status)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai tq server probe failed: %s", e)
            self._error(f"ai tq server probe failed: {e}", 400)

    def _handle_ai_orchestrator_job_create(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(body)
            payload = dict(body)
            payload["profile"] = profile
            job = ORCHESTRATOR_SERVICE.create_plan_job(payload)
            self._json({"job": job}, 202)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            retry = max(1, int(math.ceil(e.retry_after)))
            self._json(
                {"error": str(e), "overloaded": True, "retry_after": retry},
                e.status,
                {"Retry-After": str(retry)},
            )
        except Exception as e:
            log.warning("ai orchestrator job create failed: %s", e)
            self._error(f"ai orchestrator job create failed: {e}", 400)

    def _handle_ai_orchestrator_plan(self):
        try:
            body = self._read_json(log_payload=False) or {}
            profile = self._ai_profile_from_body(body)
            payload = dict(body)
            payload["profile"] = profile
            if "media_refs" not in payload and _json_bool(body.get("include_media_refs", True), True):
                payload["media_refs"] = list_refs()
            result = self._run_provider_call(
                "orchestrator-plan",
                ORCHESTRATOR_SERVICE.generate_plan,
                profile,
                payload,
                options=self._ai_options_from_body(body),
                api_key=self._ai_api_key_from_body(body),
            )
            status = 200 if result.get("ok") else int(result.get("status") or 422)
            self._json(result, status)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except AdmissionRejected as e:
            self._send_admission_rejected(e)
        except Exception as e:
            log.warning("ai orchestrator plan failed: %s", e)
            self._error(f"ai orchestrator plan failed: {e}", 400)

    def _handle_ai_orchestrator_apply(self):
        try:
            body = self._read_json() or {}
            result = ORCHESTRATOR_SERVICE.apply_plan(body)
            status = 200 if result.get("ok") else int(result.get("status") or 422)
            self._json(result, status)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e),
                "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except _RequestBodyError as e:
            self._error(str(e), e.status)
        except Exception as e:
            log.warning("ai orchestrator apply failed: %s", e)
            self._error(f"ai orchestrator apply failed: {e}", 400)

    def _handle_tts_generate(self):
        payload = self._tts_payload()
        if payload is None:
            return
        body, _model, _text, _params = payload
        try:
            job = bridge_tts_providers.generate_async(body)
            self._json({"job": job})
        except Exception as e:
            log.warning("tts generate failed: %s", e)
            self._tts_error(e)

    def _handle_tts_generate_sync(self):
        payload = self._tts_payload()
        if payload is None:
            return
        body, _model, _text, _params = payload
        try:
            timeout = float(body.get("timeout") or 120.0)
        except (TypeError, ValueError):
            timeout = 120.0
        timeout = max(5.0, min(600.0, timeout))
        body["timeout"] = timeout
        try:
            job = bridge_tts_providers.generate_sync(body)
            self._json({"job": job})
        except Exception as e:
            log.warning("tts generate_sync failed: %s", e)
            self._tts_error(e)

    def _handle_tts_generate_timeline(self):
        body = self._read_json() or {}
        try:
            resp = bridge_tts_workflow.generate_timeline_tts(body)
            self._json(resp, 200 if resp.get("ok") else 400)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except (ValueError, FileNotFoundError) as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:
            log.warning("tts generate_timeline failed: %s", e)
            self._tts_error(e)

    def _handle_tts_generate_timeline_batch(self):
        body = self._read_json() or {}
        try:
            resp = bridge_tts_workflow.generate_timeline_tts_batch(body)
            self._json(resp, 202)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except (ValueError, FileNotFoundError) as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:
            log.warning("tts generate_timeline_batch failed: %s", e)
            self._tts_error(e)

    def _handle_tts_assets_audit(self, cleanup: bool = False):
        body = self._read_json() or {}
        try:
            resp = bridge_tts_workflow.audit_tts_assets(body, delete_orphans=cleanup)
            self._json(resp, 200 if resp.get("ok") else 400)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except (ValueError, FileNotFoundError) as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:
            log.warning("tts assets audit failed: %s", e)
            self._tts_error(e)

    def _handle_tts_install(self):
        body = self._read_json() or {}
        model = str(body.get("model") or "").strip()
        if not model:
            self._error("model required", 400)
            return
        try:
            self._json({"install": bridge_tts.install_model(model)})
        except Exception as e:
            log.warning("tts install failed: %s", e)
            self._tts_error(e)

    def _handle_tts_cancel(self, job_id: str):
        if not job_id:
            self._error("job_id required", 400)
            return
        try:
            decoded = unquote(job_id)
            job = (
                bridge_tts_workflow.cancel_timeline_tts_batch_job(decoded)
                or bridge_tts_providers.cancel_job(decoded)
            )
            if not job:
                self._error(f"unknown tts job: {job_id}", 404)
                return
            self._json({"job": job})
        except Exception as e:
            log.warning("tts cancel failed: %s", e)
            self._tts_error(e)

    def _handle_tts_retry(self, job_id: str):
        if not job_id:
            self._error("job_id required", 400)
            return
        body = self._read_json() or {}
        try:
            job = bridge_tts_workflow.retry_timeline_tts_batch_job(
                unquote(job_id), body)
            if not job:
                self._error(f"unknown timeline TTS job: {job_id}", 404)
                return
            self._json({"accepted": True, "job": job}, 202)
        except (ValueError, FileNotFoundError) as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:
            log.warning("tts retry failed: %s", e)
            self._tts_error(e)



    def _handle_frontend_log(self):
        """Receive a log entry from the browser so frontend + backend
        activity lands in the same file.

        Auth: this route is NOT in AUTH_EXEMPT_PATHS, so do_POST's
        _auth_or_fail() guard at the top of dispatch already verified the
        X-Bridge-Token header before we get here. The route is just
        deliberately ordinary — no special exemption — and api.js sets
        the header on every log POST."""
        body = self._read_json()
        level = str(body.get("level", "info")).lower()
        msg = str(body.get("message", ""))[:4000]
        stack = body.get("stack", "")
        ctx = body.get("context", "")
        tag = "[ui]"
        if ctx:
            tag = f"[ui:{ctx}]"
        line = f"{tag} {msg}"
        if stack:
            line += "\n" + str(stack)[:3000]
        if level in ("error", "err"):
            log.error(line)
        elif level in ("warn", "warning"):
            log.warning(line)
        elif level == "debug":
            log.debug(line)
        else:
            log.info(line)
        self._json({"ok": True})

    def _handle_project_current_get(self):
        try:
            project, recovery = PROJECT_REPOSITORY.load_current_details()
            recovered = bool(recovery.get("recovered"))
            resp = {"project": project,
                    "path": str(PROJECT_REPOSITORY.current_path()),
                    "change_token": bridge_project.current_project_change_token()}
            if recovered:
                resp["recovered_from_backup"] = True
                resp["recovery_source"] = recovery.get("source")
                resp["recovery_path"] = recovery.get("source_path")
            self._json(resp)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_schema_get(self):
        try:
            docs_dir = SCRIPT_DIR / "docs"
            schema = json.loads((docs_dir / "project.schema.json").read_text(encoding="utf-8"))
            example = json.loads((docs_dir / "project_api_example.json").read_text(encoding="utf-8"))
            self._json({
                "schema": schema,
                "example": example,
                "docs": str(docs_dir / "project_api_schema.md"),
                "routes": {
                    "path": "/api/routes",
                    "count": _route_inventory_payload().get("route_count", 0),
                },
                "openapi": {
                    "path": "/api/openapi.json",
                    "version": "3.0.0",
                },
            })
        except Exception as e:
            self._error(str(e), 500)

    def _handle_project_catalog_get(self):
        try:
            self._json(PROJECT_SERVICE.catalog())
        except Exception as e:
            self._error(str(e), 500)

    def _handle_project_files_get(self):
        query = parse_qs(urlparse(self.path).query or "")
        lightweight = _json_bool(
            (query.get("lightweight") or query.get("light") or [False])[0],
            False,
        )
        self._json({
            "projects": PROJECT_REPOSITORY.list_files(lightweight=lightweight),
            "lightweight": lightweight,
        })

    def _handle_model_download(self):
        body = self._read_json()
        model_id = str(body.get("model") or body.get("id") or "").strip()
        if not model_id:
            self._error("missing model", 400)
            return
        if not _json_bool(body.get("confirm"), False):
            self._error(
                "confirm=true is required for explicit optional model acquisition",
                400,
            )
            return
        source_path = str(body.get("source_path") or "").strip()
        if len(source_path) > 32_000:
            self._error("manual source_path is too long", 400)
            return
        # Default async: the pinned model copy/fetch can take minutes, so don't
        # hold the request handler thread (audit M28). Returns a job_id the
        # client polls via GET /api/models/download/status?job_id=…. Callers
        # that want the old blocking behaviour can pass {"wait": true}.
        try:
            job_id = bridge_models.download_model_async(
                model_id,
                source_path=source_path or None,
            )
            if bool(body.get("wait")):
                deadline = time.monotonic() + env_float(
                    "VME_MODEL_WAIT_TIMEOUT", 3600.0, 30.0, 8 * 3600.0
                )
                while time.monotonic() < deadline:
                    job = bridge_models.download_status(job_id) or {}
                    if job.get("status") in {"done", "error", "cancelled"}:
                        if job.get("status") == "done":
                            self._json(job.get("result") or {"ok": True, "job_id": job_id})
                        else:
                            self._error(str(job.get("error") or job.get("status")), 400)
                        return
                    time.sleep(0.25)
                self._json(
                    {"job_id": job_id, "status": "running", "wait_timed_out": True},
                    202,
                )
                return
            current = bridge_models.download_status(job_id) or {}
            self._json({
                "job_id": job_id,
                "status": current.get("status") or "queued",
                "job": current,
            }, 202)
        except AdmissionRejected as e:
            retry = max(1, int(math.ceil(e.retry_after)))
            self._json(
                {"error": str(e), "overloaded": True, "retry_after": retry},
                e.status,
                {"Retry-After": str(retry)},
            )
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_current_post(self):
        body = self._read_json()
        project = body.get("project") if isinstance(body.get("project"), dict) else body
        expected_change_token = body.get("expected_change_token")
        if expected_change_token is not None and not isinstance(expected_change_token, str):
            self._error("expected_change_token must be a string", 400)
            return
        try:
            result = PROJECT_REPOSITORY.save_current(
                project,
                expected_change_token=expected_change_token,
            )
            self._json(result)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e),
                "conflict": True,
                "current_revision": 0,
                "current_change_token": e.current_change_token,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_draft(self):
        body = self._read_json()
        try:
            action = str(body.get("action") or "write").strip().lower()
            draft_id = body.get("draft_id")
            if action == "write":
                self._json(PROJECT_REPOSITORY.save_draft(draft_id, body))
            elif action == "read":
                self._json(PROJECT_REPOSITORY.load_draft(
                    draft_id,
                    active_name=body.get("active_name"),
                    find_latest=bool(body.get("find_latest", False)),
                ))
            elif action == "clear":
                self._json(PROJECT_REPOSITORY.clear_draft(
                    draft_id,
                    through_generation=body.get("through_generation"),
                ))
            else:
                self._error("draft action must be write, read, or clear", 400)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_save(self):
        body = self._read_json()
        try:
            project = (
                body.get("project")
                if isinstance(body.get("project"), dict)
                else PROJECT_REPOSITORY.load_file()
            )
            name = str(body.get("name") or project.get("name") or "project")
            expected_revision = body.get("expected_revision")
            if expected_revision is not None:
                try:
                    expected_revision = int(expected_revision)
                except (TypeError, ValueError):
                    self._error("expected_revision must be an integer", 400)
                    return
            self._json(PROJECT_REPOSITORY.save_named(
                project,
                name,
                expected_revision=expected_revision,
                require_sources=bool(body.get("require_sources", True)),
                import_media=bool(body.get("import_media", True)),
            ))
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e),
                "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_load(self):
        body = self._read_json()
        try:
            name = body.get("name")
            project, recovery = PROJECT_REPOSITORY.load_details(
                body.get("path") or body.get("project_path"), name)
            recovered = bool(recovery.get("recovered"))
            make_current = bool(body.get("make_current", True))
            if make_current:
                PROJECT_REPOSITORY.save_current(project)
            resp: dict = {"project": project}
            if name:
                safe = PROJECT_REPOSITORY.sanitize_name(str(name))
                resp["name"] = safe
                resp["revision"] = int(project.get("revision") or 0)
                resp["path"] = str(PROJECT_REPOSITORY.named_file(safe))
            else:
                resp["path"] = str(PROJECT_REPOSITORY.current_path())
            if recovered:
                resp["recovered_from_backup"] = True
            self._json(resp)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_import(self):
        body = self._read_json()
        try:
            if not isinstance(body, dict):
                self._error("request body must be a JSON object", 400)
                return
            source_path = str(
                body.get("source_path")
                or body.get("source")
                or body.get("path")
                or ""
            ).strip()
            if not source_path:
                self._error("source_path is required", 400)
                return
            result = PROJECT_REPOSITORY.import_project(
                source_path,
                name=body.get("name"),
                overwrite=_json_bool(body.get("overwrite"), False),
                make_current=_json_bool(body.get("make_current"), False),
            )
            self._json(result)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e),
                "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_patch(self):
        body = self._read_json()
        try:
            if not isinstance(body, dict):
                self._error("request body must be a JSON object", 400)
                return
            if isinstance(body.get("project"), dict):
                raw_project = copy.deepcopy(body["project"])
                recovered = False
                recovery: dict[str, object] = {}
            else:
                raw_project, recovery = PROJECT_REPOSITORY.load_details(
                    body.get("path") or body.get("project_path"),
                    body.get("name"),
                )
                recovered = bool(recovery.get("recovered"))
                raw_project = copy.deepcopy(raw_project)
            project_dir = PROJECT_REPOSITORY.project_dir(
                body.get("path") or body.get("project_path"),
                body.get("name"),
            )
            base_project, base_errors = PROJECT_SERVICE.normalize(
                raw_project,
                allow_empty=True,
                require_sources=False,
                project_dir=project_dir,
            )
            operations = body.get("patch", body.get("operations", body.get("ops")))
            patched, patch_errors, meta = PROJECT_SERVICE.apply_patch(
                base_project,
                operations,
            )
            if patch_errors:
                self._json({
                    "ok": False,
                    "errors": patch_errors,
                    "base_errors": base_errors,
                    "project": base_project,
                    **meta,
                }, 400)
                return
            normalized, validation_errors = PROJECT_SERVICE.normalize(
                patched,
                allow_empty=True,
                require_sources=bool(body.get("require_sources", False)),
                project_dir=project_dir,
            )
            resp = {
                "ok": not validation_errors,
                "errors": validation_errors,
                "base_errors": base_errors,
                "project": normalized,
                **meta,
            }
            if recovered:
                resp["recovered_from_backup"] = True
                resp["recovery_source"] = recovery.get("source")
                resp["recovery_path"] = recovery.get("source_path")
            if bool(body.get("save_current", False)) and not validation_errors:
                saved = PROJECT_REPOSITORY.save_current(
                    normalized,
                    expected_change_token=body.get("expected_change_token"),
                )
                resp["saved_current"] = True
                resp["path"] = saved.get("path")
                resp["change_token"] = saved.get("change_token")
            self._persist_mutation_if_requested(body, normalized, validation_errors, resp)
            self._json(resp, 200 if not validation_errors else 400)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_clips_add(self):
        body = self._read_json()
        try:
            if not isinstance(body, dict):
                self._error("request body must be a JSON object", 400)
                return
            if isinstance(body.get("project"), dict):
                project = copy.deepcopy(body["project"])
                recovered = False
            else:
                project, recovered = PROJECT_REPOSITORY.load(
                    body.get("path") or body.get("project_path"),
                    body.get("name"),
                )
                project = copy.deepcopy(project)
            project_dir = PROJECT_REPOSITORY.project_dir(
                body.get("path") or body.get("project_path"),
                body.get("name"),
            )

            raw_clips = body.get("clips")
            if raw_clips is None and isinstance(body.get("clip"), dict):
                raw_clips = [body["clip"]]
            if not isinstance(raw_clips, list) or not raw_clips:
                self._error("provide clip object or non-empty clips array", 400)
                return

            defaults = body.get("clip_defaults") if isinstance(body.get("clip_defaults"), dict) else {}
            top_track = body.get("track")
            top_start = body.get("timeline_start", body.get("start_at"))
            prepared: list[dict] = []
            errors: list[str] = []
            for idx, raw in enumerate(raw_clips):
                if not isinstance(raw, dict):
                    errors.append(f"clips[{idx}] must be an object")
                    continue
                clip = copy.deepcopy(defaults)
                clip.update(copy.deepcopy(raw))
                if "track" not in clip and top_track is not None:
                    clip["track"] = top_track
                if ("timeline_start" not in clip and "start_at" not in clip
                        and top_start is not None):
                    clip["timeline_start"] = top_start
                if str(clip.get("type", clip.get("media_type", "")) or "").lower() == "text":
                    clip["track"] = 0
                if not str(clip.get("id", "") or "").strip():
                    clip["id"] = "api_" + uuid.uuid4().hex[:12]
                prepared.append(clip)
            if errors:
                self._json({"ok": False, "errors": errors}, 400)
                return

            timeline = project.setdefault("timeline", {})
            if not isinstance(timeline, dict):
                self._error("project.timeline must be an object", 400)
                return
            project_clips = timeline.setdefault("clips", [])
            if not isinstance(project_clips, list):
                self._error("project.timeline.clips must be a list", 400)
                return
            tracks = timeline.setdefault("tracks", [])
            if not isinstance(tracks, list):
                self._error("project.timeline.tracks must be a list", 400)
                return

            def _track_num(value, default=0) -> int:
                try:
                    return max(0, min(200, int(float(value))))
                except (TypeError, ValueError):
                    return default

            def _clip_type(clip: dict) -> str:
                ctype = str(clip.get("type", clip.get("media_type", "video")) or "video").lower()
                if ctype == "audio":
                    return "audio"
                if ctype == "text":
                    return "text"
                if ctype == "image":
                    return "video"
                return "video"

            def _upsert_track(track_def: dict, replace: bool = True) -> None:
                if not isinstance(track_def, dict):
                    return
                tnum = _track_num(track_def.get("track"), len(tracks))
                item = copy.deepcopy(track_def)
                item["track"] = tnum
                for i, existing in enumerate(tracks):
                    if isinstance(existing, dict) and _track_num(existing.get("track")) == tnum:
                        if replace:
                            merged = copy.deepcopy(existing)
                            merged.update(item)
                            tracks[i] = merged
                        return
                tracks.append(item)

            body_tracks = body.get("tracks") or []
            if not isinstance(body_tracks, list):
                self._error("tracks must be a list", 400)
                return
            for track_def in body_tracks:
                _upsert_track(track_def, replace=True)

            if bool(body.get("ensure_tracks", True)):
                existing_nums = {
                    _track_num(t.get("track"))
                    for t in tracks
                    if isinstance(t, dict)
                }
                for clip in prepared:
                    tnum = _track_num(clip.get("track", 0))
                    if tnum in existing_nums:
                        continue
                    ttype = _clip_type(clip)
                    if ttype == "text":
                        tnum = 0
                    _upsert_track({"track": tnum, "type": ttype}, replace=False)
                    existing_nums.add(tnum)

            project_clips.extend(prepared)
            normalized, validation_errors = PROJECT_SERVICE.normalize(
                project,
                allow_empty=True,
                require_sources=bool(body.get("require_sources", False)),
                project_dir=project_dir,
            )
            added_ids = [str(c.get("id") or "") for c in prepared if c.get("id")]
            normalized_clips = (normalized.get("timeline", {}).get("clips", [])
                                if isinstance(normalized.get("timeline"), dict) else [])
            added_id_set = set(added_ids)
            added = [
                c for c in normalized_clips
                if isinstance(c, dict) and c.get("id") in added_id_set
            ]
            resp = {
                "ok": not validation_errors,
                "errors": validation_errors,
                "added_ids": added_ids,
                "added": added,
                "clip_count": len(added),
                "project": normalized,
            }
            if recovered:
                resp["recovered_from_backup"] = True
            if bool(body.get("save_current", False)) and not validation_errors:
                saved = PROJECT_REPOSITORY.save_current(
                    normalized,
                    expected_change_token=body.get("expected_change_token"),
                )
                resp["saved_current"] = True
                resp["path"] = saved.get("path")
                resp["change_token"] = saved.get("change_token")
            self._persist_mutation_if_requested(body, normalized, validation_errors, resp)
            self._json(resp, 200 if not validation_errors else 400)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_beat_reactors_apply(self):
        body = self._read_json()
        try:
            if not isinstance(body, dict):
                self._error("request body must be a JSON object", 400)
                return
            if isinstance(body.get("project"), dict):
                project = copy.deepcopy(body["project"])
                recovered = False
            else:
                project, recovered = PROJECT_REPOSITORY.load(
                    body.get("path") or body.get("project_path"),
                    body.get("name"),
                )
                project = copy.deepcopy(project)
            project_dir = PROJECT_REPOSITORY.project_dir(
                body.get("path") or body.get("project_path"),
                body.get("name"),
            )
            normalized, errors, meta = PROJECT_SERVICE.apply_beat_reactors(
                project,
                body,
                project_dir=project_dir,
            )
            resp = {
                "ok": not errors,
                "errors": errors,
                "project": normalized,
                **meta,
            }
            if recovered:
                resp["recovered_from_backup"] = True
            if bool(body.get("save_current", False)) and not errors:
                saved = PROJECT_REPOSITORY.save_current(normalized)
                resp["saved_current"] = True
                resp["path"] = saved.get("path")
            self._persist_mutation_if_requested(body, normalized, errors, resp)
            self._json(resp, 200 if not errors else 400)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_relink(self):
        body = self._read_json()
        try:
            if isinstance(body.get("project"), dict):
                project = body["project"]
            else:
                project, _recovered = PROJECT_REPOSITORY.load(
                    body.get("path") or body.get("project_path"),
                    body.get("name"),
                )
            project_dir = PROJECT_REPOSITORY.project_dir(
                body.get("path") or body.get("project_path"),
                body.get("name"),
            )
            replacements_raw = body.get("replacements") or body.get("map") or {}
            if isinstance(replacements_raw, list):
                replacements_raw = {
                    str(item.get("old") or item.get("from") or ""):
                    str(item.get("new") or item.get("to") or "")
                    for item in replacements_raw
                    if isinstance(item, dict)
                }
            if not isinstance(replacements_raw, dict) or not replacements_raw:
                self._error("replacements must be a non-empty object or list", 400)
                return
            replacements: dict[str, str] = {}
            errors: list[str] = []
            for old, new in replacements_raw.items():
                old_key = str(old or "").strip()
                new_path = to_wsl_path(str(new or "").strip())
                if not old_key or not new_path:
                    errors.append(f"invalid replacement: {old!r} -> {new!r}")
                    continue
                p = Path(new_path)
                if not p.exists() or not p.is_file():
                    errors.append(f"replacement not found: {new_path}")
                    continue
                resolved_old = PROJECT_REPOSITORY.resolve_owned_path(
                    old_key, project_dir=project_dir)
                if resolved_old:
                    replacements[resolved_old] = new_path
                replacements[to_wsl_path(old_key)] = new_path
                replacements[old_key] = new_path
                replacements[Path(old_key).name] = new_path
            project = json.loads(json.dumps(project))
            timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else {}
            clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
            relinked = []
            for idx, clip in enumerate(clips):
                if not isinstance(clip, dict):
                    continue
                current = str(clip.get("path") or clip.get("source_path") or clip.get("file") or "").strip()
                ref = str(clip.get("ref") or "").strip()
                candidates = []
                if current:
                    current_wsl = to_wsl_path(current)
                    current_resolved = PROJECT_REPOSITORY.resolve_owned_path(
                        current, project_dir=project_dir)
                    candidates.extend([current_wsl, current, Path(current_wsl).name])
                    if current_resolved:
                        candidates.extend([current_resolved, Path(current_resolved).name])
                if ref:
                    candidates.append(ref)
                new_path = next((replacements[c] for c in candidates if c in replacements), "")
                if not new_path:
                    continue
                old_path = current
                clip["path"] = new_path
                clip["source_path"] = new_path
                clip["ref"] = ""
                clip["filename"] = Path(new_path).name
                relinked.append({"index": idx, "old": old_path, "new": new_path})
            normalized, validation_errors = PROJECT_SERVICE.normalize(
                project,
                allow_empty=True,
                require_sources=bool(body.get("require_sources", True)),
                project_dir=project_dir,
            )
            errors.extend(validation_errors)
            resp = {
                "ok": not errors,
                "relinked": relinked,
                "errors": errors,
                "project": normalized,
            }
            # Opt-in atomic persist. Relink used to return the mutated project
            # but never write it, so a client that forgot a follow-up save lost
            # the work (audit M8). With save=true + a project name we persist
            # through save_named_project, which carries the optimistic-
            # concurrency (expected_revision → 409) guard. Default stays
            # preview-only so existing callers are unaffected.
            self._persist_mutation_if_requested(body, normalized, errors, resp)
            self._json(resp, 200 if not errors else 400)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _persist_mutation_if_requested(self, body, normalized, errors, resp):
        """Shared opt-in persist for relink/subtitle-import. When body.save is
        truthy and there are no validation errors, write `normalized` to the
        named project atomically with an expected_revision guard, merging
        {saved, name, revision} into `resp`. Raises ProjectConflictError on a
        revision mismatch (handler maps it to 409). (Audit M8)"""
        if errors or not bool(body.get("save")):
            return
        name = str(body.get("name") or normalized.get("name") or "").strip()
        if not name:
            raise ValueError("save=true requires a project name")
        exp = body.get("expected_revision")
        if exp is not None:
            try:
                exp = int(exp)
            except (TypeError, ValueError):
                raise ValueError("expected_revision must be an integer")
        saved = PROJECT_REPOSITORY.save_named(
            normalized,
            name,
            expected_revision=exp,
        )
        resp["project"] = saved.get("project", normalized)
        resp["saved"] = True
        resp["name"] = saved.get("name")
        resp["revision"] = saved.get("revision")

    def _handle_project_subtitles_import(self):
        body = self._read_json()
        try:
            if isinstance(body.get("project"), dict):
                project = json.loads(json.dumps(body["project"]))
            else:
                project, _recovered = PROJECT_REPOSITORY.load(
                    body.get("path") or body.get("project_path"),
                    body.get("name"),
                )
                project = json.loads(json.dumps(project))
            project_dir = PROJECT_REPOSITORY.project_dir(
                body.get("path") or body.get("project_path"),
                body.get("name"),
            )

            cues: list[dict]
            if isinstance(body.get("cues"), list):
                cues = [cue for cue in body["cues"] if isinstance(cue, dict)]
            elif str(body.get("srt_text") or "").strip():
                cues = _srt_text_to_cues(str(body.get("srt_text") or ""))
            else:
                raw_path = str(body.get("srt_path") or body.get("path_srt") or "").strip()
                if not raw_path:
                    self._error("provide cues, srt_text, or srt_path", 400)
                    return
                srt_path = Path(to_wsl_path(raw_path))
                if srt_path.suffix.lower() != ".srt":
                    self._error("srt_path must point to a .srt file", 400)
                    return
                cues = bridge_tts.parse_srt(srt_path)

            clips = _subtitle_cues_to_clips(
                cues,
                track=body.get("track", 0),
                start_offset_s=body.get("start_offset_s", body.get("offset_s", 0.0)),
                style=body.get("text_style") if isinstance(body.get("text_style"), dict) else body.get("style"),
            )
            if not clips:
                self._json({"ok": False, "errors": ["no valid subtitle cues found"], "clips": []}, 400)
                return

            timeline = project.setdefault("timeline", {})
            project_clips = timeline.setdefault("clips", [])
            if bool(body.get("replace_existing", False)):
                try:
                    target_track = int(body.get("track", 0))
                except (TypeError, ValueError):
                    target_track = 0
                preserve_non_subtitle_text = bool(body.get("preserve_non_subtitle_text", False))
                def _same_text_track(clip: dict) -> bool:
                    try:
                        clip_track = int(clip.get("track", 0) or 0)
                    except (TypeError, ValueError):
                        clip_track = 0
                    return clip.get("type") == "text" and clip_track == target_track
                project_clips[:] = [
                    clip for clip in project_clips
                    if not (
                        isinstance(clip, dict)
                        and (
                            clip.get("source") == "subtitle"
                            or (not preserve_non_subtitle_text and _same_text_track(clip))
                        )
                    )
                ]
            project_clips.extend(clips)
            tracks = timeline.setdefault("tracks", [])
            track_num = clips[0].get("track", 0)
            if isinstance(tracks, list) and not any(
                isinstance(track, dict) and track.get("track") == track_num for track in tracks
            ):
                tracks.insert(0, {"track": track_num, "type": "text"})

            normalized, errors = PROJECT_SERVICE.normalize(
                project,
                allow_empty=True,
                require_sources=bool(body.get("require_sources", False)),
                project_dir=project_dir,
            )
            if bool(body.get("save_current", False)) and not errors:
                PROJECT_REPOSITORY.save_current(normalized)
            resp = {
                "ok": not errors,
                "errors": errors,
                "cue_count": len(cues),
                "clip_count": len(clips),
                "clips": clips,
                "project": normalized,
            }
            # Opt-in atomic persist to a named project (audit M8) — same guard
            # as relink. The existing save_current path (ephemeral) is kept.
            self._persist_mutation_if_requested(body, normalized, errors, resp)
            self._json(resp, 200 if not errors else 400)
        except bridge_project.ProjectConflictError as e:
            self._json({
                "error": str(e), "conflict": True,
                "current_revision": e.current_revision,
                "current_project": e.current_project,
            }, 409)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_delete(self):
        body = self._read_json()
        names = body.get("names")
        if isinstance(body.get("name"), str) and not names:
            names = [body["name"]]
        if not isinstance(names, list) or not names:
            self._error("names must be a non-empty list", 400)
            return
        try:
            self._json(PROJECT_REPOSITORY.delete_named(
                [str(n) for n in names if isinstance(n, str)]))
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_validate(self):
        body = self._read_json()
        require_sources = bool(body.get("require_sources", False))
        try:
            project, errors = PROJECT_SERVICE.request_to_project(
                body, allow_empty=True, require_sources=require_sources)
            self._json({"ok": not errors, "errors": errors, "project": project})
        except Exception as e:
            self._json({"ok": False, "errors": [str(e)]}, 400)

    def _handle_beats_manual(self):
        body = self._read_json()
        try:
            beat_map = bridge_beats.manual_beat_map(body)
            self._json({"ok": True, "beat_map": beat_map})
        except Exception as e:
            self._error(str(e), 400)

    def _handle_beats_analyze(self):
        body = self._read_json()
        ref = str(body.get("ref", "") or "")
        path = str(body.get("path", "") or "")
        if ref:
            path = resolve_ref(ref) or ""
            if not path:
                self._error("unknown ref", 404)
                return
        elif path:
            err = bridge_tools._input_path_error(path)
            if err:
                self._error(err, 400)
                return
            path = to_wsl_path(path)
        else:
            self._error("ref or path is required", 400)
            return
        try:
            payload = dict(body, path=path)
            beat_map = bridge_beats.analyze_audio_beats(payload)
            self._json({
                "ok": True,
                "ref": ref,
                "path": path if not ref else "",
                "analysis_id": beat_map.get("analysis_id", ""),
                "cached": bool(beat_map.get("cached")),
                "cache_key": beat_map.get("cache_key", ""),
                "beat_map": beat_map,
            })
        except bridge_beats.BeatAnalysisCancelled as e:
            self._error(str(e), 409)
        except bridge_beats.BeatAnalysisTimeout as e:
            self._error(str(e), 504)
        except bridge_beats.BeatAnalysisLimitError as e:
            self._error(str(e), 422)
        except RuntimeError as e:
            status = 429 if "queue full" in str(e).lower() else 400
            self._error(str(e), status)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_project_render(self):
        body = self._read_json()
        try:
            project, errors = RENDER_SERVICE.project_from_request(body)
            if errors:
                self._error("; ".join(errors), 400)
                return
            result = RENDER_SERVICE.render(project)
            if result.get("error"):
                self._error(result["error"], 400)
                return
            self._json(result)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_render_job_submit(self):
        body = self._read_json()
        try:
            project, errors = RENDER_SERVICE.project_from_request(body)
            if errors:
                self._error("; ".join(errors), 400)
                return
            job = RENDER_SERVICE.submit(project)
            self._json({"job": job}, 202)
        except ValueError as e:
            # Malformed request body / project shape → client error.
            self._error(str(e), 400)
        except RuntimeError as e:
            # A full queue is a transient capacity condition, not a bad
            # request — answer 503 + Retry-After so clients (and the adaptive
            # poller) can distinguish "try again shortly" from "invalid
            # project". Anything else is an unexpected server fault. (Audit L6)
            if "queue full" in str(e).lower():
                self._json({"error": str(e), "retry_after": 5}, 503,
                           {"Retry-After": "5"})
            elif "render preflight failed" in str(e).lower():
                self._error(str(e), 400)
            else:
                log.error("render submit failed:\n%s", traceback.format_exc())
                self._error(str(e), 500)
        except Exception as e:
            log.error("render submit failed:\n%s", traceback.format_exc())
            self._error(str(e), 500)

    def _handle_render_job_action(self, path: str):
        rel = path[len("/api/render/jobs/"):].strip("/")
        parts = [p for p in rel.split("/") if p]
        if len(parts) != 2:
            self._error("expected /api/render/jobs/<id>/cancel or /retry", 404)
            return
        job_id, action = parts
        try:
            if action == "cancel":
                self._handle_render_job_cancel(job_id)
                return
            if action == "retry":
                self._handle_render_job_retry(job_id)
                return
            self._error(f"unknown job action: {action}", 404)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_render_jobs_get(self):
        query = parse_qs(urlparse(self.path).query)
        try:
            limit = int(
                (query.get("limit") or [str(RENDER_SERVICE.limits()["list_default"])])[0]
            )
            offset = int((query.get("offset") or ["0"])[0])
        except (TypeError, ValueError):
            self._error("limit and offset must be integers", 400)
            return
        self._json(RENDER_SERVICE.page(limit=limit, offset=offset))

    def _handle_render_job_get(self, job_id: str):
        job = RENDER_SERVICE.get(job_id)
        if not job:
            self._error(f"unknown job: {job_id}", 404)
            return
        self._json({"job": job})

    def _handle_render_job_cancel(self, job_id: str):
        try:
            job = RENDER_SERVICE.cancel(job_id)
            if not job:
                self._error(f"unknown job: {job_id}", 404)
                return
            self._json({"job": job})
        except Exception as e:
            self._error(str(e), 400)

    def _handle_render_job_retry(self, job_id: str):
        try:
            job = RENDER_SERVICE.retry(job_id)
            if not job:
                self._error(f"unknown job: {job_id}", 404)
                return
            self._json({"job": job}, 202)
        except Exception as e:
            self._error(str(e), 400)

    def _handle_shutdown(self):
        """Kill all child processes and exit the bridge.

        Respond first, then do the work in a background thread so the client
        gets the 200 before the socket dies. The thread runs the same
        ``_clean_exit`` path that signal-driven shutdown does — kills
        children, tears down the audiogen synth pool (so SoundFonts free
        their RAM), flushes log buffers, then ``os._exit(0)``.
        When running inside WSL, the frontend may follow up with
        `wsl.exe --terminate <distro>` to reap the distro itself (releasing VM
        memory back to Windows). Native portable hosts only need to close the
        window after this bridge exits.
        """
        self._json({
            "ok": True,
            "distro": distro_name(),
            "pid": os.getpid(),
            "runtime": {"is_wsl": core.is_wsl(), "platform": sys.platform, "os_name": os.name},
        })
        threading.Thread(target=_clean_exit, args=("api/shutdown",),
                          name="bridge-shutdown", daemon=True).start()

    def _handle_render(self):
        body = self._read_json()
        try:
            project, errors = RENDER_SERVICE.project_from_request(body)
            if errors:
                self._error("; ".join(errors), 400)
                return
            result = RENDER_SERVICE.render(project)
            if result.get("error"):
                self._error(result["error"], 400)
                return
            self._json(result)
        except Exception as e:
            self._error(str(e), 400)


# ── Server ──────────────────────────────────────────────────────
class VMEHTTPServer(HTTPServer):
    """HTTPServer with separate bounded work and control-plane capacity."""

    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, server_address, handler_class, *, workers: int | None = None,
                 max_queue: int | None = None, control_workers: int | None = None,
                 control_queue: int | None = None):
        self._request_lock = threading.RLock()
        self._queued_requests: set[socket.socket] = set()
        self._active_requests: set[socket.socket] = set()
        self._accepting = True
        try:
            if ipaddress.ip_address(str(server_address[0]).strip("[]")).version == 6:
                self.address_family = socket.AF_INET6
        except ValueError:
            pass
        super().__init__(server_address, handler_class)
        worker_count = workers or env_int("VME_HTTP_WORKERS", 8, 1, 32)
        queue_count = max_queue if max_queue is not None else env_int("VME_HTTP_QUEUE", 16, 0, 256)
        self._request_executor = BoundedExecutor(
            f"bridge-http-{self.server_address[1]}",
            max_workers=worker_count,
            max_queue=queue_count,
        )
        self._control_executor = BoundedExecutor(
            f"bridge-http-control-{self.server_address[1]}",
            max_workers=control_workers or env_int("VME_HTTP_CONTROL_WORKERS", 2, 1, 8),
            max_queue=(
                control_queue
                if control_queue is not None
                else env_int("VME_HTTP_CONTROL_QUEUE", 16, 0, 128)
            ),
        )

    @staticmethod
    def _is_control_request(request: socket.socket) -> bool:
        """Classify from a non-consuming request-line peek before dispatch."""
        try:
            previous_timeout = request.gettimeout()
            request.settimeout(0.05)
            raw = request.recv(4096, socket.MSG_PEEK)
            request.settimeout(previous_timeout)
            line = raw.split(b"\r\n", 1)[0].decode("ascii", errors="ignore")
            method, target, _version = line.split(" ", 2)
            path = urlsplit(target).path
        except (OSError, TimeoutError, ValueError):
            with contextlib.suppress(OSError):
                request.settimeout(None)
            return False
        exact = {
            "/health",
            "/api/health",
            "/api/ready",
            "/api/startup/ui-ready",
            "/api/capabilities",
            "/api/diagnostics/resources",
            "/api/shutdown",
            "/api/project/current",
            "/api/project/save",
            "/api/project/draft",
            "/api/project/schema",
            "/api/project/catalog",
            "/api/models/status",
            "/api/tts/status",
            "/api/ai/codex/install_status",
            "/api/ai/codex/status",
            "/api/ai/grok/status",
            "/api/ai/media/capabilities",
            "/api/ai/production/capabilities",
        }
        status_prefixes = (
            "/api/render/jobs",
            "/api/tts/jobs",
            "/api/ai/orchestrator/jobs",
            "/api/ai/orchestrator/tool-jobs",
            "/api/ai/media/jobs",
            "/api/ai/production/jobs",
            "/api/models/download/status",
            "/api/tool/jobs",
            "/api/beats/analyze/jobs",
        )
        if path in exact or (
            method.upper() == "GET"
            and any(path.startswith(prefix) for prefix in status_prefixes)
        ):
            return True
        return method.upper() == "POST" and (
            path.endswith("/cancel") or path == "/api/shutdown"
        )

    def process_request(self, request, client_address):
        with self._request_lock:
            accepting = self._accepting
        if not accepting:
            self._reject_request(request, 503, "bridge is shutting down")
            return
        with self._request_lock:
            self._queued_requests.add(request)
        control = self._is_control_request(request)
        executor = self._control_executor if control else self._request_executor
        try:
            future = executor.submit(
                self._process_request_worker,
                request,
                client_address,
                owner="http-control" if control else "http-work",
            )
        except AdmissionRejected as exc:
            with self._request_lock:
                self._queued_requests.discard(request)
            self._reject_request(request, 503, str(exc))
            return

        def close_canceled_request(done: concurrent.futures.Future) -> None:
            if not done.cancelled():
                return
            with self._request_lock:
                self._queued_requests.discard(request)
            self.shutdown_request(request)

        future.add_done_callback(close_canceled_request)

    def _process_request_worker(self, request, client_address):
        with self._request_lock:
            self._queued_requests.discard(request)
            self._active_requests.add(request)
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            with self._request_lock:
                self._active_requests.discard(request)
            self.shutdown_request(request)

    def _reject_request(self, request, status: int, message: str) -> None:
        payload = json.dumps({
            "error": message,
            "overloaded": True,
            "retry_after": 1,
        }).encode("utf-8")
        response = (
            f"HTTP/1.1 {status} Service Unavailable\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n"
            "Cache-Control: no-store\r\n"
            "Retry-After: 1\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii") + payload
        try:
            # Admission happens before BaseHTTPRequestHandler consumes the
            # request. On Windows, closing a socket with unread request bytes
            # commonly sends RST and discards the 503 we just wrote. Drain a
            # small, time-bounded header first so overload stays observable.
            request.settimeout(0.25)
            received = bytearray()
            while len(received) < 16 * 1024 and b"\r\n\r\n" not in received:
                chunk = request.recv(min(4096, 16 * 1024 - len(received)))
                if not chunk:
                    break
                received.extend(chunk)
            request.sendall(response)
            with contextlib.suppress(OSError):
                request.shutdown(socket.SHUT_WR)
        except (OSError, TimeoutError):
            pass
        finally:
            self.shutdown_request(request)

    def stop_admission(self) -> None:
        with self._request_lock:
            self._accepting = False
        self._request_executor.close_admission()
        self._control_executor.close_admission()

    def close_active_requests(self) -> int:
        with self._request_lock:
            requests = list(self._active_requests | self._queued_requests)
            self._active_requests.clear()
            self._queued_requests.clear()
        for request in requests:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                request.close()
            except OSError:
                pass
        return len(requests)

    def handle_error(self, request, client_address) -> None:
        log.error(
            "HTTP worker failed for %s: %s",
            client_address,
            bounded_exception(max_chars=4000),
        )

    def shutdown_workers(self, *, wait: bool = False) -> None:
        self.stop_admission()
        self._request_executor.shutdown(wait=wait, cancel_futures=True)
        self._control_executor.shutdown(wait=wait, cancel_futures=True)

    def server_close(self) -> None:
        try:
            if hasattr(self, "_request_executor") and hasattr(self, "_control_executor"):
                self.shutdown_workers(wait=False)
        finally:
            super().server_close()

    def metrics(self) -> dict:
        with self._request_lock:
            active_sockets = len(self._active_requests)
            queued_sockets = len(self._queued_requests)
            accepting = self._accepting
        return {
            "accepting": accepting,
            "active_sockets": active_sockets,
            "queued_sockets": queued_sockets,
            "pool": self._request_executor.metrics(),
            "control_pool": self._control_executor.metrics(),
        }


# ── Process lifecycle ───────────────────────────────────────────
# A single coordinated shutdown path serves both signal-driven shutdown
# (SIGTERM/SIGINT) and the /api/shutdown route. Using one path avoids
# the classic "shutdown() blocks on serve_forever() but signal handler
# runs on the main thread which is serve_forever()" deadlock.
_SHUTDOWN_EVENT = threading.Event()
_SHUTDOWN_COMPLETE = threading.Event()
_CLEAN_EXIT_RAN = False
_CLEAN_EXIT_LOCK = threading.Lock()
_STORAGE_MAINTENANCE_LOCK = threading.Lock()
_STORAGE_MAINTENANCE_THREAD: threading.Thread | None = None


def _register_shutdown_callbacks(server: VMEHTTPServer) -> None:
    SHUTDOWN_REGISTRY.register(
        "http-requests",
        lambda: {
            "closed_sockets": server.close_active_requests(),
            "workers": server.shutdown_workers(wait=False),
        },
        order=10,
        timeout=2.0,
    )
    SHUTDOWN_REGISTRY.register(
        "render-jobs", lambda: RENDER_SERVICE.shutdown(timeout=3.0), order=20, timeout=4.0
    )
    SHUTDOWN_REGISTRY.register(
        "ai-orchestrator-jobs",
        lambda: ORCHESTRATOR_SERVICE.shutdown_plan_jobs(timeout=3.0),
        order=21,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "ai-tool-jobs",
        lambda: ORCHESTRATOR_SERVICE.shutdown_tool_jobs(timeout=3.0),
        order=22,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "codex-install-jobs",
        lambda: bridge_codex_provider.shutdown_install_jobs(timeout=3.0),
        order=23,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "codex-login-jobs",
        lambda: bridge_codex_login.shutdown_login_jobs(timeout=3.0),
        order=23,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "grok-login-jobs",
        lambda: bridge_grok_login.shutdown_login_jobs(timeout=3.0),
        order=23,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "ai-media-jobs",
        lambda: bridge_ai_media.shutdown_jobs(timeout=3.0),
        order=23,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "ai-production-jobs",
        lambda: bridge_ai_production.shutdown_jobs(timeout=3.0),
        order=22,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "model-download-jobs",
        lambda: bridge_models.shutdown_download_jobs(timeout=3.0),
        order=24,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "beat-analysis-jobs",
        lambda: bridge_beats.shutdown_analysis_jobs(timeout=3.0),
        order=24,
        timeout=4.0,
    )
    SHUTDOWN_REGISTRY.register(
        "audio-install-jobs",
        bridge_audiogen.shutdown_install_jobs,
        order=24,
        timeout=3.0,
    )
    SHUTDOWN_REGISTRY.register(
        "tts-timeline-batches",
        lambda: bridge_tts_workflow.shutdown_timeline_tts_batches(timeout=5.0),
        order=24,
        timeout=6.0,
    )
    SHUTDOWN_REGISTRY.register(
        "tts-local", lambda: bridge_tts_providers.shutdown_jobs(timeout=2.0), order=25, timeout=3.0
    )
    SHUTDOWN_REGISTRY.register(
        "tts-companion", bridge_tts.shutdown_jobs, order=26, timeout=4.0
    )
    SHUTDOWN_REGISTRY.register(
        "session-values", bridge_llm_credentials.clear_all_session_secrets, order=30, timeout=1.0
    )
    SHUTDOWN_REGISTRY.register(
        "discovery",
        lambda: discovery.unpublish(
            "video_maker_editor",
            fallback_dir=str(CACHE_DIR / "run"),
            expected_pid=os.getpid(),
            expected_token=SESSION_TOKEN,
            expected_instance_id=DISCOVERY_INSTANCE_ID,
        ),
        order=40,
        timeout=1.0,
    )
    SHUTDOWN_REGISTRY.register(
        "owned-children", lambda: terminate_all_children(grace=1.0), order=60, timeout=3.0
    )
    SHUTDOWN_REGISTRY.register(
        "legacy-media-children", kill_child_processes, order=61, timeout=4.0
    )
    SHUTDOWN_REGISTRY.register(
        "synth-pool", bridge_audiogen.teardown_synth_pool, order=70, timeout=3.0
    )
    SHUTDOWN_REGISTRY.register(
        "tool-workers",
        lambda: _TOOL_EXECUTOR.shutdown(wait=False, cancel_futures=True),
        order=80,
        timeout=1.0,
    )
    SHUTDOWN_REGISTRY.register(
        "provider-workers",
        lambda: _PROVIDER_EXECUTOR.shutdown(wait=False, cancel_futures=True),
        order=79,
        timeout=1.0,
    )
    SHUTDOWN_REGISTRY.register(
        "direct-tool-job-registry",
        _DIRECT_TOOL_JOBS.close,
        order=78,
        timeout=1.0,
    )
    SHUTDOWN_REGISTRY.register(
        "probe-workers",
        bridge_tools.shutdown_background_workers,
        order=77,
        timeout=1.0,
    )
    SHUTDOWN_REGISTRY.register(
        "dll-directories",
        core.close_dll_directories,
        order=95,
        timeout=1.0,
    )


def _clean_exit(reason: str = "exit", *, exit_code: int = 0,
                drain_seconds: float = 1.5) -> None:
    """Tear down everything orderly, then ``os._exit(exit_code)``.

    Idempotent and thread-safe — multiple callers (signal + /api/shutdown +
    atexit) collapse to one teardown. Steps:
      1. signal _SHUTDOWN_EVENT so serve_forever's main loop can exit
      2. let in-flight requests drain briefly (default 1.5 s)
      3. kill ffmpeg/ffprobe in this distro
      4. tear down audiogen pyFluidSynth pool (~140 MB+ per cached SF)
      5. flush + close logging handlers
      6. os._exit(exit_code) so daemon threads can't keep us alive
    """
    global _CLEAN_EXIT_RAN
    with _CLEAN_EXIT_LOCK:
        if _CLEAN_EXIT_RAN:
            return
        _CLEAN_EXIT_RAN = True
    try:
        log.info("shutdown (%s) — beginning teardown", reason)
    except Exception:
        pass
    _SHUTDOWN_EVENT.set()
    stop_all_admission()
    if drain_seconds > 0:
        time.sleep(drain_seconds)
    try:
        shutdown_result = SHUTDOWN_REGISTRY.shutdown(reason, timeout=10.0)
        log.info("shutdown registry: %s", bounded_diagnostic(shutdown_result, max_chars=4000))
    except Exception as exc:
        log.error("shutdown registry failed: %s", bounded_exception(exc, max_chars=2000))
    try:
        log.info("shutdown — bridge exiting (rc=%d)", exit_code)
        logging.shutdown()
    except Exception:
        pass
    _SHUTDOWN_COMPLETE.set()
    os._exit(exit_code)


def _atexit_safety_net() -> None:
    """If somehow the process is unwinding without _clean_exit having run
    (uncaught exception, sys.exit, etc.), still try to free the obvious
    resources. Best-effort, exceptions swallowed."""
    if _CLEAN_EXIT_RAN:
        return
    try:
        discovery.unpublish("video_maker_editor",
                            fallback_dir=str(CACHE_DIR / "run"),
                            expected_pid=os.getpid(),
                            expected_token=SESSION_TOKEN,
                            expected_instance_id=DISCOVERY_INSTANCE_ID)
    except Exception:
        pass
    try:
        kill_child_processes()
    except Exception:
        pass
    try:
        bridge_audiogen.teardown_synth_pool()
    except Exception:
        pass


atexit.register(_atexit_safety_net)


def _ensure_web_assets() -> bool:
    index = WEB_DIR / "index.html"
    missing: list[str] = []
    try:
        html = index.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        log.warning("web/index.html unavailable; serve / will fail: %s", exc)
        STARTUP_HEALTH.mark("app_index_ready", False, missing=["index.html"])
        return False
    urls = [match.group(2) for match in _SCRIPT_SRC_RE.finditer(html)]
    urls.extend(match.group(2) for match in _LINK_HREF_RE.finditer(html))
    for url in urls:
        candidate = (WEB_DIR / url.lstrip("/")).resolve()
        try:
            candidate.relative_to(WEB_DIR.resolve())
        except ValueError:
            missing.append(url)
            continue
        if not candidate.is_file():
            missing.append(url)
    if missing:
        log.warning("web index references missing assets: %s", ", ".join(missing[:20]))
        STARTUP_HEALTH.mark("app_index_ready", False, missing=missing[:50])
        return False
    STARTUP_HEALTH.mark("app_index_ready", True, asset_count=len(urls))
    return True


def _boot_orphan_sweep():
    """Reap process leftovers without delaying the startup socket bind."""
    try:
        kill_child_processes()
    except Exception as e:
        log.warning("boot sweep: kill_child_processes failed: %s", e)


def _run_storage_maintenance() -> None:
    """Run bounded, app-owned cleanup after the bridge is already healthy.

    Even entry-bounded scans are comparatively slow over WSL/DrvFs.  Running
    them before ``bind()`` made a healthy bridge appear dead for more than the
    launcher's readiness window.  Cleanup remains a one-shot startup task, but
    it cannot gate the control plane or UI bootstrap.
    """

    delay = env_float("VME_STARTUP_MAINTENANCE_DELAY_SECONDS", 2.0, 0.0, 60.0)
    if _SHUTDOWN_EVENT.wait(delay):
        return
    started = time.monotonic()
    try:
        result = bridge_storage.startup_maintenance()
        removed = int(result.get("deleted_count") or 0)
        for value in (result.get("special_actions") or {}).values():
            if isinstance(value, dict):
                removed += int(value.get("deleted_count") or 0)
        if removed:
            log.info("boot storage maintenance removed %d old owned item(s)", removed)
        if result.get("skipped"):
            log.info(
                "boot storage maintenance skipped %d changed/active item(s)",
                len(result["skipped"]),
            )
        log.info(
            "boot storage maintenance finished in %.2fs",
            time.monotonic() - started,
        )
    except Exception as e:
        log.warning("boot storage maintenance failed: %s", e)


def _start_storage_maintenance_async() -> bool:
    """Start the one-shot maintenance worker once after successful bind."""

    global _STORAGE_MAINTENANCE_THREAD
    with _STORAGE_MAINTENANCE_LOCK:
        if (
            _STORAGE_MAINTENANCE_THREAD is not None
            and _STORAGE_MAINTENANCE_THREAD.is_alive()
        ):
            return False
        _STORAGE_MAINTENANCE_THREAD = threading.Thread(
            target=_run_storage_maintenance,
            name="bridge-startup-storage-maintenance",
            daemon=True,
        )
        _STORAGE_MAINTENANCE_THREAD.start()
        return True


def _verify_authenticated_health(host: str, port: int, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + max(0.2, timeout)
    while time.monotonic() < deadline:
        connection = HTTPConnection(host, port, timeout=0.35)
        try:
            connection.request("GET", "/api/ready", headers={"X-Bridge-Token": SESSION_TOKEN})
            response = connection.getresponse()
            payload = json.loads(response.read(64 * 1024).decode("utf-8"))
            if isinstance(payload, dict) and "startup" in payload:
                return True
        except Exception:
            time.sleep(0.05)
        finally:
            connection.close()
    return False


def main():
    _ensure_web_assets()
    _boot_orphan_sweep()
    PROJECT_REPOSITORY.ensure_current()
    log.info("video-maker-editor bridge starting on %s:%d", HOST, PORT)
    log.info("configuration: %s", bounded_diagnostic(config_summary(), max_chars=4000))
    for warning in config_warnings():
        log.warning("configuration fallback: %s", warning)
    log.info("script dir: %s", SCRIPT_DIR)
    log.info("exports:    %s", EXPORTS_DIR)
    log.info("tools:      %s", ", ".join(sorted(TOOLS.keys())) or "(none)")
    try:
        srv = VMEHTTPServer((HOST, PORT), Handler)
    except OSError as e:
        diagnostics = bridge_runtime.port_diagnostics(
            HOST,
            PORT,
            is_wsl=core.is_wsl(),
            log_path=core.LOG_FILE,
        )
        log.error("could not bind %s:%d — %s", HOST, PORT, e)
        log.error("bind diagnostics: %s", bounded_diagnostic(diagnostics, max_chars=4000))
        log.error("recovery: %s", diagnostics["guidance"])
        sys.exit(2)
    _register_shutdown_callbacks(srv)
    register_metric_source("http_server", srv.metrics)
    bound_host = str(srv.server_address[0])
    bound_port = int(srv.server_address[1])
    STARTUP_HEALTH.mark("port_bound", True, host=bound_host, port=bound_port)
    log.info("bridge listening on %s:%d", bound_host, bound_port)

    def _on_signal(signum, frame):
        # Signal handlers run on the main thread which is currently in
        # srv.serve_forever(). We MUST NOT call srv.shutdown() here — that
        # would block on its internal event waiting for serve_forever to
        # exit, which can't happen because serve_forever IS this thread.
        # Instead: set the shutdown event and dispatch the teardown to a
        # worker thread. serve_forever's main loop polls the event below
        # and returns once it's set.
        try:
            log.info("signal %s → shutting down", signum)
        except Exception:
            pass
        _SHUTDOWN_EVENT.set()
        threading.Thread(target=_clean_exit, args=(f"signal-{signum}",),
                          name="bridge-signal-shutdown", daemon=True).start()
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    # Run the server in a background thread so the main thread can wait
    # on _SHUTDOWN_EVENT without holding off the HTTPServer's internal
    # bookkeeping (which is what made the old single-thread setup deadlock
    # under SIGTERM).
    server_thread = threading.Thread(target=srv.serve_forever,
                                       name="bridge-server", daemon=False)
    server_thread.start()

    probe_host = bound_host
    if bound_host == "0.0.0.0":
        probe_host = "127.0.0.1"
    elif bound_host == "::":
        probe_host = "::1"
    if _verify_authenticated_health(probe_host, bound_port):
        STARTUP_HEALTH.mark(
            "authenticated_health_ready", True,
            url=bridge_runtime.http_url(probe_host, bound_port, "/api/ready"),
        )
    else:
        log.error("authenticated startup health probe failed on %s:%d", probe_host, bound_port)

    # Publish only endpoints that answer on the address actually bound. The
    # flattened aliases remain for older companion readers through the stated
    # schema-v2 compatibility period.
    try:
        publication = bridge_runtime.build_endpoint_publication(
            bound_host,
            bound_port,
            is_wsl=core.is_wsl(),
            publish_lan=env_bool("VME_DISCOVERY_PUBLISH_LAN", False),
        )
        runtime = dict(RUNTIME_IDENTITY, is_wsl=core.is_wsl())
        endpoints = publication["endpoints"]
        published = discovery.publish(
            "video_maker_editor",
            endpoints=endpoints,
            endpoint_roles=publication["endpoint_roles"],
            auth={
                "header": "X-Bridge-Token",
                "token": SESSION_TOKEN,
                "bootstrap_url": endpoints["web"],
            },
            app_dir=str(SCRIPT_DIR),
            version="1.0.0",
            runtime=runtime,
            health={
                "ready_url": endpoints["api"] + "/api/ready",
                "live_url": endpoints["api"] + "/api/live",
                "authenticated": True,
                "startup": STARTUP_HEALTH.snapshot()["ready_through"],
            },
            instance_id=DISCOVERY_INSTANCE_ID,
            extra={
                "tools": sorted(TOOLS.keys()),
                "discovery_schema": bridge_runtime.DISCOVERY_SCHEMA,
                "discovery_schema_version": bridge_runtime.DISCOVERY_SCHEMA_VERSION,
            },
            fallback_dir=str(CACHE_DIR / "run"),
        )
        log.info("discovery registry published at %s", published)
    except Exception as e:
        log.warning("could not publish discovery registry: %s", e)

    _start_storage_maintenance_async()

    # Start optional warmups only after bind/auth/discovery succeed. Launching
    # worker threads before bind used to keep a failed port-conflict process
    # alive and made the watchdog restart path look hung.
    warm_ffmpeg_async()
    warm_caps_async()
    if env_bool("VME_PREWARM_AUDIOGEN", False):
        try:
            bridge_audiogen.warm_async()
        except Exception as e:
            log.warning("audiogen warmup start failed: %s", e)
    _prewarm_powershell_async()

    try:
        _SHUTDOWN_EVENT.wait()
    finally:
        try:
            srv.shutdown()
        except Exception as e:
            log.warning("srv.shutdown() raised: %s", e)
        try:
            srv.server_close()
        except Exception:
            pass
        try:
            srv.shutdown_workers(wait=False)
        except Exception:
            pass
        log.info("bridge stopped")
        # `_clean_exit` owns process-wide cleanup and the final exit. Do not
        # let the main thread return while that daemon is still between its
        # drain delay and the shutdown registry.
        if _CLEAN_EXIT_RAN:
            _SHUTDOWN_COMPLETE.wait(timeout=15.0)


if __name__ == "__main__":
    main()
