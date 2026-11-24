"""AI orchestrator contract and job helpers for Video Maker Editor."""
from __future__ import annotations

import concurrent.futures
import copy
import json
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import bridge_llm_settings
import bridge_llm_providers
import bridge_ai_skills
import bridge_orchestrator_tools
import bridge_project
import bridge_suite_companions
import bridge_tts_providers
import bridge_tts_settings
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    bounded_payload,
    env_int,
    run_process,
    standardize_job_snapshot,
)


PLAN_SCHEMA = bridge_llm_settings.VIDEO_BUILD_PLAN_SCHEMA
PLAN_VERSION = 1
PLAN_PROJECT_PATCH_ROOTS = {"name", "output", "tts", "ai", "timeline"}
MAX_PLAN_ITEMS = 128
JOB_TTL_SECONDS = 2 * 60 * 60
MAX_SUBAGENTS = 8
MAX_JOB_PROMPT_CHARS = 12000
MAX_PLAN_CONTEXT_CHARS = 96000
MAX_PLAN_CONTEXT_CLIPS = 40
MAX_PLAN_CONTEXT_MEDIA_REFS = 60
CONTEXT_PACK_SCHEMA = "vme.ai.context_pack"
CONTEXT_PACK_VERSION = 1
DEFAULT_CONTEXT_BUDGET_CHARS = 16000
MAX_CONTEXT_BUDGET_CHARS = 128000
DEFAULT_AGENT_CONTEXT_WINDOW_TOKENS = 16_384
MAX_AGENT_CONTEXT_WINDOW_TOKENS = 131_072
DEFAULT_RESERVED_OUTPUT_TOKENS = 4_096
DEFAULT_SEQUENCE_OVERHEAD_TOKENS = 2_048
SYNTHESIS_CONTEXT_WINDOW_TOKENS = 32_768
CODEX_SYNTHESIS_MAX_CONTEXT_WINDOW_TOKENS = 65_536
CODEX_SDK_BASE_INPUT_TOKENS = 12_500
TOKEN_ESTIMATE_CHARS_PER_TOKEN = 3
MAX_PLAN_REPAIR_ATTEMPTS = 2
MAX_TOOL_CALLS = 24
MAX_TOOL_TIMEOUT_SECONDS = 900.0
MAX_TOOL_SUMMARY_CHARS = 12000
DEFAULT_ROUTE_CANDIDATE_LIMIT = 2
MAX_ROUTE_CANDIDATE_LIMIT = 1 + bridge_llm_settings.MAX_ROUTE_FALLBACKS
DEFAULT_ROUTE_FALLBACK_DEADLINE_SECONDS = 300.0
TOOL_JOB_TTL_SECONDS = 60 * 60
TOOL_JOB_MAX_RETAINED = env_int("VME_AI_TOOL_HISTORY", 100, 10, 1000)
TOOL_JOB_WORKERS = env_int("VME_AI_TOOL_WORKERS", 2, 1, 8)
TOOL_JOB_QUEUE = env_int("VME_AI_TOOL_QUEUE", 8, 0, 64)
ORCHESTRATOR_JOB_MAX_RETAINED = env_int("VME_AI_JOB_HISTORY", 100, 10, 1000)
ORCHESTRATOR_JOB_WORKERS = env_int("VME_AI_JOB_WORKERS", 2, 1, 8)
ORCHESTRATOR_JOB_QUEUE = env_int("VME_AI_JOB_QUEUE", 4, 0, 32)
APPLY_MODES = {"plan_only", "apply_draft", "apply_and_generate_assets"}
TOOL_LOOP_MODES = {"preview", "apply"}
SUBAGENT_ROLES = (
    "director",
    "timeline_builder",
    "effects_designer",
    "tts_planner",
    "companion_generator",
    "critic",
)
SUBAGENT_ROLE_ALIASES = {
    "planner": "director",
    "script_writer": "director",
    "clip_arranger": "timeline_builder",
    "timeline": "timeline_builder",
    "timeline-builder": "timeline_builder",
    "timeline_builder": "timeline_builder",
    "effects": "effects_designer",
    "effect_designer": "effects_designer",
    "tts": "tts_planner",
    "tts-planner": "tts_planner",
    "companion": "companion_generator",
    "companion-generator": "companion_generator",
    "omni": "companion_generator",
}


DEFAULT_APPLY_SAFETY = {
    "requires_confirmation": True,
    "destructive": False,
    "missing_assets": [],
}

VIDEO_BUILD_PLAN_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema",
        "version",
        "intent",
        "assumptions",
        "warnings",
        "assets_needed",
        "project_patch",
        "media_imports",
        "tts_jobs",
        "audio_jobs",
        "beat_jobs",
        "effect_jobs",
        "render_suggestion",
        "confidence",
        "apply_safety",
    ],
    "properties": {
        "schema": {"type": "string", "enum": [PLAN_SCHEMA]},
        "version": {"type": "integer", "enum": [PLAN_VERSION]},
        "intent": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "warnings": {"type": "array", "items": {"type": "string"}},
        "assets_needed": {"type": "array", "items": {"type": "object"}},
        "project_patch": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["op", "path"],
                "properties": {
                    "op": {"type": "string", "enum": ["add", "set", "replace", "remove", "merge"]},
                    "path": {"type": "string"},
                    "value": {},
                },
            },
        },
        "media_imports": {"type": "array", "items": {"type": "object"}},
        "tts_jobs": {"type": "array", "items": {"type": "object"}},
        "audio_jobs": {"type": "array", "items": {"type": "object"}},
        "beat_jobs": {"type": "array", "items": {"type": "object"}},
        "effect_jobs": {"type": "array", "items": {"type": "object"}},
        "render_suggestion": {"type": "object"},
        "confidence": {"type": "number"},
        "apply_safety": {
            "type": "object",
            "required": ["requires_confirmation", "destructive", "missing_assets"],
            "properties": {
                "requires_confirmation": {"type": "boolean"},
                "destructive": {"type": "boolean"},
                "missing_assets": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
}

SUBAGENT_DEFINITIONS = {
    "director": "Shape the creative brief, sequence intent, pacing, and risk assumptions.",
    "timeline_builder": "Plan clip ordering, durations, track placement, text layers, and project_patch structure.",
    "effects_designer": "Plan visual effects, beat reactions, motion, transitions, and render-safe style choices.",
    "tts_planner": "Plan narration, captions, TTS provider requirements, and audio placement without generating files.",
    "companion_generator": "Plan optional generated assets through Omni, TTS, audio, and suite companions without launching work.",
    "critic": "Validate merged work for schema gaps, warnings, missing assets, unsafe edits, and user-confirmation needs.",
}
SUBAGENT_TOOL_PERMISSIONS = {
    "director": {
        "project.catalog",
        "project.validate",
        "media.refs",
        "render.estimate",
    },
    "timeline_builder": {
        "project.catalog",
        "project.validate",
        "project.patch.preview",
        "project.clips.add.preview",
        "media.refs",
    },
    "effects_designer": {
        "project.catalog",
        "project.validate",
        "project.patch.preview",
        "beats.manual.preview",
        "beats.analyze.preview",
        "beat_reactors.apply.preview",
        "render.estimate",
    },
    "tts_planner": {
        "project.catalog",
        "project.validate",
        "tts.status",
        "tts.providers",
        "tts.defaults",
        "tts.models",
        "tts.devices",
        "tts.gpu.place",
        "tts.model.manage",
        "tts.voices",
        "tts.schema",
        "tts.dryrun",
        "tts.generate.plan",
        "tts.timeline.generate.plan",
        "tts.jobs",
    },
    "companion_generator": {
        "creator_suite.companions",
        "tq_server.probe",
        "audio.generate.plan",
        "omni.status",
        "omni.capabilities",
        "omni.workflows",
        "omni.outputs",
        "omni.outputs.import.plan",
        "omni.jobs",
        "omni.comfy.instances",
        "omni.ace_step.status",
        "omni.audio_lab.status",
        "omni.workflow.run.plan",
        "omni.ace_step.generate.plan",
        "omni.audio_lab.generate.plan",
        "omni.devices",
        "omni.gpu.place",
        "omni.model.manage",
        "omni.generate",
        "omni.job.cancel",
    },
    "critic": {
        "project.catalog",
        "project.validate",
        "project.patch.preview",
        "media.refs",
        "tts.status",
        "tts.devices",
        "tts.gpu.place",
        "creator_suite.companions",
        "omni.devices",
        "omni.gpu.place",
        "render.estimate",
    },
}
SUBAGENT_CONTEXT_SECTIONS = {
    "director": ("project", "media_refs", "tools", "skills", "endpoint", "safety"),
    "timeline_builder": ("project", "project_errors", "media_refs", "tools", "skills", "safety"),
    "effects_designer": ("project", "media_refs", "tools", "skills", "endpoint", "safety"),
    "tts_planner": ("project", "tts", "tools", "skills", "safety"),
    "companion_generator": ("media_refs", "companions", "tools", "skills", "endpoint", "safety"),
    "critic": ("project", "project_errors", "media_refs", "tools", "skills", "endpoint", "tts", "companions", "safety"),
}
SUBAGENT_REQUIRED_CRITIC_ROLE = "critic"

SUBAGENT_RESULT_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "findings", "recommendations", "tool_calls", "warnings"],
    "properties": {
        "summary": {"type": "string"},
        "findings": {"type": "array", "items": {"type": "string"}},
        "recommendations": {"type": "array", "items": {"type": "string"}},
        "tool_calls": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["tool", "arguments_json", "reason"],
                "properties": {
                    "tool": {"type": "string"},
                    "arguments_json": {"type": "string"},
                    "reason": {"type": "string"},
                },
            },
        },
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
}

CONTEXT_SECRET_KEYS = {
    "api_key",
    "apikey",
    "authorization",
    "bearer",
    "cookie",
    "credential_value",
    "key",
    "password",
    "secret",
    "token",
    "x_bridge_token",
    "x_tts_api_token",
}


def _as_list(value: Any, max_items: int = MAX_PLAN_ITEMS) -> list[Any]:
    return value[:max_items] if isinstance(value, list) else []


def _safe_string(value: Any, default: str = "", limit: int = 4000) -> str:
    text = str(value if value is not None else default).strip()
    if not text:
        text = default
    if len(text) > limit:
        text = text[:limit]
    return text


def empty_video_build_plan(intent: str = "") -> dict[str, Any]:
    return {
        "schema": PLAN_SCHEMA,
        "version": PLAN_VERSION,
        "intent": _safe_string(intent, "", 1000),
        "assumptions": [],
        "warnings": [],
        "assets_needed": [],
        "project_patch": [],
        "media_imports": [],
        "tts_jobs": [],
        "audio_jobs": [],
        "beat_jobs": [],
        "effect_jobs": [],
        "render_suggestion": {},
        "confidence": 0.0,
        "apply_safety": copy.deepcopy(DEFAULT_APPLY_SAFETY),
    }


def _normalize_messages(value: Any) -> list[str]:
    out: list[str] = []
    for item in _as_list(value, 64):
        text = _safe_string(item, "", 1000)
        if text:
            out.append(text)
    return out


def _normalize_patch_ops(value: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in _as_list(value):
        if not isinstance(item, dict):
            continue
        op = _safe_string(item.get("op"), "", 20).lower()
        path = _normalize_plan_patch_path(item.get("path"))
        if op not in {"add", "set", "replace", "remove", "merge"}:
            continue
        if not path.startswith("/"):
            continue
        normalized = {"op": op, "path": path}
        if op in {"add", "set", "replace", "merge"}:
            normalized["value"] = item.get("value")
        out.append(normalized)
    return out


def _normalize_plan_patch_path(value: Any) -> str:
    """Accept common AI bracket notation while preserving JSON Pointer output."""
    path = _safe_string(value, "", 500)
    if not path:
        return ""
    # Models often emit /timeline/clips[0]/duration. The project patch API
    # deliberately stays strict, but AI plan normalization can repair it.
    return re.sub(r"\[(\d+|-)\]", r"/\1", path)


def normalize_plan(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    plan = empty_video_build_plan(source.get("intent", ""))
    plan["assumptions"] = _normalize_messages(source.get("assumptions"))
    plan["warnings"] = _normalize_messages(source.get("warnings"))
    for key in ("assets_needed", "media_imports", "tts_jobs", "audio_jobs", "beat_jobs", "effect_jobs"):
        plan[key] = [
            item for item in _as_list(source.get(key))
            if isinstance(item, dict)
        ]
    plan["project_patch"] = _normalize_patch_ops(source.get("project_patch"))
    if isinstance(source.get("render_suggestion"), dict):
        plan["render_suggestion"] = copy.deepcopy(source["render_suggestion"])
    try:
        confidence = float(source.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    plan["confidence"] = max(0.0, min(1.0, confidence))
    safety = source.get("apply_safety") if isinstance(source.get("apply_safety"), dict) else {}
    missing = [s for s in _normalize_messages(safety.get("missing_assets"))]
    plan["apply_safety"] = {
        "requires_confirmation": bool(safety.get("requires_confirmation", True)),
        "destructive": bool(safety.get("destructive", False)),
        "missing_assets": missing,
    }
    return plan


def validate_plan(raw: Any) -> tuple[dict[str, Any], list[str]]:
    source = raw if isinstance(raw, dict) else {}
    plan = normalize_plan(raw)
    errors: list[str] = []
    if source.get("schema") != PLAN_SCHEMA:
        errors.append("invalid plan schema")
    if source.get("version") != PLAN_VERSION:
        errors.append("invalid plan version")
    if not plan["intent"]:
        errors.append("plan intent is required")
    if plan["apply_safety"].get("requires_confirmation") is not True:
        errors.append("apply_safety.requires_confirmation must be true")
    for idx, item in enumerate(plan["project_patch"]):
        path = str(item.get("path") or "") if isinstance(item, dict) else ""
        root = path.split("/", 2)[1] if path.startswith("/") and len(path.split("/", 2)) > 1 else ""
        if root not in PLAN_PROJECT_PATCH_ROOTS:
            allowed = ", ".join(f"/{name}" for name in sorted(PLAN_PROJECT_PATCH_ROOTS))
            errors.append(
                f"project_patch[{idx}] path must target a project root ({allowed}); "
                "paths are root-relative, so do not prefix them with /project"
            )
    if (
        not plan["project_patch"]
        and not plan["media_imports"]
        and not plan["tts_jobs"]
        and not plan["audio_jobs"]
        and not plan["beat_jobs"]
        and not plan["effect_jobs"]
    ):
        errors.append("plan has no actionable operations")
    return plan, errors


def _append_unique_messages(existing: Any, incoming: Any, *, limit: int = 64) -> list[str]:
    out = _normalize_messages(existing)
    seen = {item.lower() for item in out}
    for item in _normalize_messages(incoming):
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
        if len(out) >= limit:
            break
    return out


def _append_plan_warnings(plan: dict[str, Any], warnings: list[str]) -> dict[str, Any]:
    if not warnings:
        return plan
    fixed = copy.deepcopy(plan)
    fixed["warnings"] = _append_unique_messages(fixed.get("warnings"), warnings)
    return fixed


def _prompt_mentions(prompt: str, needles: tuple[str, ...]) -> bool:
    lower = str(prompt or "").lower()
    return any(needle in lower for needle in needles)


def _ready_tts_provider_count(tts: dict[str, Any]) -> int:
    providers = tts.get("providers") if isinstance(tts.get("providers"), list) else []
    return sum(1 for item in providers if isinstance(item, dict) and bool(item.get("ready")))


def _omni_companion_status(companions: dict[str, Any]) -> tuple[bool, str]:
    items = companions.get("companions") if isinstance(companions.get("companions"), list) else []
    for item in items:
        if not isinstance(item, dict) or str(item.get("id") or "") != "omni_studio":
            continue
        health = item.get("health") if isinstance(item.get("health"), dict) else {}
        return bool(health.get("ok")), _safe_string(health.get("status"), "unknown", 80)
    return False, "missing"


def _plan_contextual_warnings(plan: dict[str, Any], context: dict[str, Any], prompt: str) -> list[str]:
    warnings: list[str] = []
    project_errors = context.get("project_errors") if isinstance(context.get("project_errors"), list) else []
    for err in project_errors[:8]:
        text = _safe_string(err, "", 500)
        if text:
            warnings.append(f"Project context warning: {text}")

    context_pack = context.get("context_pack") if isinstance(context.get("context_pack"), dict) else {}
    diagnostics = context_pack.get("diagnostics") if isinstance(context_pack.get("diagnostics"), dict) else {}
    for warning in diagnostics.get("warnings") or []:
        text = _safe_string(warning, "", 500)
        if text:
            warnings.append(f"Context pack warning: {text}")
    if context.get("media_refs_truncated"):
        warnings.append("Media references were truncated for the planning context.")

    media_refs = context.get("media_refs") if isinstance(context.get("media_refs"), list) else []
    project_summary = context.get("project") if isinstance(context.get("project"), dict) else {}
    clip_count = _safe_int(project_summary.get("clip_count"), 0, 0, 1_000_000)
    media_requested = _prompt_mentions(
        prompt,
        ("clip", "footage", "video", "image", "photo", "media", "asset", "shot"),
    )
    if media_requested and not media_refs and not clip_count and not plan.get("media_imports"):
        warnings.append("No project clips or media references are available for media-based edits.")

    tts = context.get("tts") if isinstance(context.get("tts"), dict) else {}
    for warning in tts.get("warnings") or []:
        text = _safe_string(warning, "", 500)
        if text:
            warnings.append(f"TTS warning: {text}")
    tts_requested = bool(plan.get("tts_jobs")) or _prompt_mentions(
        prompt,
        ("tts", "voiceover", "voice over", "narration", "speech", "spoken", "caption"),
    )
    if tts_requested and _ready_tts_provider_count(tts) <= 0:
        warnings.append("TTS was requested but no ready TTS provider is visible in the planning context.")

    companions = context.get("companions") if isinstance(context.get("companions"), dict) else {}
    for warning in companions.get("warnings") or []:
        text = _safe_string(warning, "", 500)
        if text:
            warnings.append(f"Companion warning: {text}")
    omni_ok, omni_status = _omni_companion_status(companions)
    if not omni_ok:
        warnings.append(f"Omni Studio companion is {omni_status}; Omni/Comfy actions must remain plan-only.")

    endpoint = context.get("endpoint") if isinstance(context.get("endpoint"), dict) else {}
    if endpoint.get("included", True) and not endpoint.get("ok", True):
        state = _safe_string(endpoint.get("state"), "not ready", 120)
        warnings.append(f"Endpoint runtime status is {state}; live model generation may fail or use fallback.")
    for warning in endpoint.get("warnings") or []:
        text = _safe_string(warning, "", 500)
        if text:
            warnings.append(f"Endpoint warning: {text}")
    for error in endpoint.get("errors") or []:
        text = _safe_string(error, "", 500)
        if text:
            warnings.append(f"Endpoint error: {text}")
    model = endpoint.get("model") if isinstance(endpoint.get("model"), dict) else {}
    if model and not bool(model.get("selected_available", True)):
        selected = _safe_string(model.get("selected"), "selected model", 160)
        warnings.append(f"Selected endpoint model is not in the live model list: {selected}.")
    cache = endpoint.get("cache") if isinstance(endpoint.get("cache"), dict) else {}
    if cache.get("invalidated") or cache.get("changed_since_last_probe") or cache.get("changed_since_previous_fingerprint"):
        warnings.append("Endpoint runtime fingerprint changed; refresh model/capability context before applying complex plans.")
    caps = endpoint.get("capabilities") if isinstance(endpoint.get("capabilities"), dict) else {}
    modalities = caps.get("modalities") if isinstance(caps.get("modalities"), dict) else {}
    vision_requested = _prompt_mentions(
        prompt,
        ("vision", "analyze image", "inspect image", "inspect frame", "screenshot", "look at", "see the"),
    )
    if vision_requested and modalities.get("vision") is False:
        warnings.append("Selected endpoint does not report vision input support; visual analysis must use app metadata or another tool.")
    audio_requested = bool(plan.get("audio_jobs")) or bool(plan.get("beat_jobs")) or _prompt_mentions(
        prompt,
        ("analyze audio", "transcribe", "listen", "audio input", "detect beat", "detect beats"),
    )
    if audio_requested and modalities.get("audio") is False:
        warnings.append("Selected endpoint does not report audio input support; audio analysis must use app tools or metadata.")

    return _append_unique_messages([], warnings)


def _project_patch_preview_errors(plan: dict[str, Any], project: dict[str, Any]) -> list[str]:
    ops = plan.get("project_patch") if isinstance(plan.get("project_patch"), list) else []
    if not ops:
        return []
    _, errors, _ = bridge_project.apply_project_patch(project if isinstance(project, dict) else {}, ops)
    return [f"Impossible timeline edit: {err}" for err in errors[:8]]


def _finalize_and_validate_plan(raw: Any, project: dict[str, Any],
                                context: dict[str, Any], prompt: str) -> tuple[dict[str, Any], list[str]]:
    plan, validation_errors = validate_plan(raw)
    if not validation_errors:
        plan = _finalize_text_layer_patch(plan, project)
        plan, validation_errors = validate_plan(plan)
    contextual_warnings = _plan_contextual_warnings(plan, context, prompt)
    patch_errors: list[str] = []
    if not validation_errors:
        patch_errors = _project_patch_preview_errors(plan, project)
        validation_errors.extend(patch_errors)
    plan = _append_plan_warnings(plan, contextual_warnings + patch_errors)
    return plan, validation_errors


def _validation_report(stage: str, errors: list[str] | None = None,
                       warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "stage": stage,
        "ok": not bool(errors),
        "errors": list(errors or []),
        "warnings": list(warnings or []),
    }


def _safe_track_number(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return default


def _patch_path_exists(ops: list[dict[str, Any]], path: str) -> bool:
    return any(isinstance(op, dict) and op.get("path") == path for op in ops)


def _first_visual_track(tracks: list[Any]) -> int:
    for item in tracks:
        if not isinstance(item, dict):
            continue
        track = _safe_track_number(item.get("track"), 0)
        if track > 0 and str(item.get("type") or "video") in {"video", "image"}:
            return track
    return 1


def _finalize_text_layer_patch(plan: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    """Make text-clip plans satisfy the editor invariant: text lives on track 0."""
    fixed = copy.deepcopy(plan)
    ops = fixed.get("project_patch") if isinstance(fixed.get("project_patch"), list) else []
    introduces_text = False
    for op in ops:
        if not isinstance(op, dict):
            continue
        value = op.get("value")
        path = str(op.get("path") or "")
        if isinstance(value, dict) and path.startswith("/timeline/clips"):
            if str(value.get("type") or "").lower() == "text" or value.get("text") not in (None, ""):
                value["type"] = "text"
                value["track"] = 0
                introduces_text = True
        elif path.startswith("/timeline/clips/") and path.endswith("/type") and value == "text":
            introduces_text = True
    if not introduces_text:
        return fixed

    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else {}
    tracks = timeline.get("tracks") if isinstance(timeline.get("tracks"), list) else []
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    prefix: list[dict[str, Any]] = []

    track_zero_index = None
    track_zero_type = ""
    for idx, track in enumerate(tracks):
        if isinstance(track, dict) and _safe_track_number(track.get("track"), idx) == 0:
            track_zero_index = idx
            track_zero_type = str(track.get("type") or "video")
            break
    if track_zero_index is None:
        if not _patch_path_exists(ops, "/timeline/tracks/-"):
            prefix.append({
                "op": "add",
                "path": "/timeline/tracks/-",
                "value": {"track": 0, "type": "text", "name": "Text"},
            })
    elif track_zero_type != "text":
        path = f"/timeline/tracks/{track_zero_index}/type"
        if not _patch_path_exists(ops, path):
            prefix.append({"op": "set", "path": path, "value": "text"})

    target_track = _first_visual_track(tracks)
    if target_track == 0:
        target_track = 1
    if not any(
        isinstance(track, dict)
        and _safe_track_number(track.get("track"), -1) == target_track
        and str(track.get("type") or "video") in {"video", "image"}
        for track in tracks
    ):
        prefix.append({
            "op": "add",
            "path": "/timeline/tracks/-",
            "value": {"track": target_track, "type": "video", "name": f"V{target_track}"},
        })
    for idx, clip in enumerate(clips):
        if not isinstance(clip, dict):
            continue
        if _safe_track_number(clip.get("track"), 0) != 0:
            continue
        if str(clip.get("type") or "video") == "text":
            continue
        path = f"/timeline/clips/{idx}/track"
        if not _patch_path_exists(ops, path):
            prefix.append({"op": "set", "path": path, "value": target_track})

    if prefix:
        fixed["project_patch"] = prefix + ops
        warning = "Adjusted text clip plan to satisfy the editor text-layer track contract."
        warnings = fixed.get("warnings") if isinstance(fixed.get("warnings"), list) else []
        if warning not in warnings:
            fixed["warnings"] = warnings + [warning]
    return fixed


def _project_from_request(body: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    try:
        return bridge_project.request_to_project(
            body,
            allow_empty=True,
            require_sources=bool(body.get("require_sources", False)),
        )
    except Exception as exc:
        return {}, [_safe_string(exc, "project could not be normalized", 1000)]


def _clip_duration(clip: dict[str, Any]) -> float:
    try:
        start = float(clip.get("start") or 0.0)
    except (TypeError, ValueError):
        start = 0.0
    if clip.get("end") not in (None, ""):
        try:
            return max(0.0, float(clip.get("end")) - start)
        except (TypeError, ValueError):
            return 0.0
    try:
        return max(0.0, float(clip.get("duration") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _timeline_duration(clips: list[Any]) -> float:
    end = 0.0
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        try:
            start_at = float(clip.get("start_at", clip.get("timeline_start", 0.0)) or 0.0)
        except (TypeError, ValueError):
            start_at = 0.0
        end = max(end, start_at + _clip_duration(clip))
    return round(end, 3)


def summarize_project(project: dict[str, Any], *, clip_limit: int = MAX_PLAN_CONTEXT_CLIPS) -> dict[str, Any]:
    normalized = project if isinstance(project, dict) else {}
    timeline = normalized.get("timeline") if isinstance(normalized.get("timeline"), dict) else {}
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    tracks = timeline.get("tracks") if isinstance(timeline.get("tracks"), list) else []
    output = normalized.get("output") if isinstance(normalized.get("output"), dict) else {}
    clip_summaries = []
    limit = max(0, min(MAX_PLAN_CONTEXT_CLIPS, int(clip_limit or MAX_PLAN_CONTEXT_CLIPS)))
    for clip in clips[:limit]:
        if not isinstance(clip, dict):
            continue
        item = {
            "id": str(clip.get("id") or "")[:96],
            "type": str(clip.get("type") or "video")[:32],
            "track": clip.get("track", 0),
            "start_at": clip.get("start_at", clip.get("timeline_start", 0.0)),
            "duration": _clip_duration(clip),
            "effects": len(clip.get("effects") or []) if isinstance(clip.get("effects"), list) else 0,
            "beat_reactors": len(clip.get("beat_reactors") or []) if isinstance(clip.get("beat_reactors"), list) else 0,
        }
        if clip.get("text"):
            item["text"] = _safe_string(clip.get("text"), "", 220)
        if clip.get("path"):
            item["filename"] = Path(str(clip.get("path"))).name[:180]
        clip_summaries.append(item)
    return {
        "name": _safe_string(normalized.get("name"), "", 160),
        "clip_count": len(clips),
        "track_count": len(tracks),
        "timeline_duration": _timeline_duration(clips),
        "output": {
            "width": output.get("width"),
            "height": output.get("height"),
            "fps": output.get("fps"),
            "fit_mode": output.get("fit_mode"),
        },
        "tracks": [
            {
                "track": item.get("track"),
                "type": item.get("type", "video"),
                "muted": bool(item.get("muted", False)),
                "locked": bool(item.get("locked", False)),
            }
            for item in tracks[:24]
            if isinstance(item, dict)
        ],
        "clips": clip_summaries,
        "clip_sample_count": len(clip_summaries),
        "clips_truncated": len(clips) > len(clip_summaries),
    }


def summarize_media_refs(refs: Any, *, limit: int = MAX_PLAN_CONTEXT_MEDIA_REFS) -> list[dict[str, Any]]:
    out = []
    source = refs if isinstance(refs, list) else []
    max_items = max(0, min(MAX_PLAN_CONTEXT_MEDIA_REFS, int(limit or MAX_PLAN_CONTEXT_MEDIA_REFS)))
    for item in source[:max_items]:
        if not isinstance(item, dict):
            continue
        out.append({
            "ref": _safe_string(item.get("ref"), "", 80),
            "filename": _safe_string(item.get("filename") or Path(str(item.get("path") or "")).name, "", 180),
            "media_type": _safe_string(item.get("media_type"), "", 40),
            "duration": item.get("duration", 0.0),
            "width": item.get("width", 0),
            "height": item.get("height", 0),
            "fps": item.get("fps", 0.0),
            "has_audio": bool(item.get("has_audio", False)),
        })
    return out


def summarize_tts_context(project: dict[str, Any], include_status: bool = False) -> dict[str, Any]:
    warnings: list[str] = []
    providers: list[dict[str, Any]] = []
    try:
        catalog = bridge_tts_settings.provider_catalog(include_status=include_status)
    except Exception as exc:
        catalog = {}
        warnings.append(f"TTS provider catalog unavailable: {_safe_string(exc, 'status failed', 400)}")
    for item in catalog.get("providers") or []:
        if not isinstance(item, dict):
            continue
        status = item.get("status") if isinstance(item.get("status"), dict) else {}
        caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
        providers.append({
            "id": item.get("id", ""),
            "label": item.get("label", ""),
            "kind": item.get("kind", ""),
            "ready": bool(status.get("ready")),
            "state": status.get("state", ""),
            "supports_srt": bool(caps.get("supports_srt", False)),
            "supports_jobs": bool(caps.get("supports_jobs", False)),
            "model_count": len(caps.get("models") or []) if isinstance(caps.get("models"), list) else 0,
            "voice_count": len(caps.get("voices") or []) if isinstance(caps.get("voices"), list) else 0,
            "param_keys": [
                str(param.get("key") or "")
                for param in (caps.get("params") or [])[:16]
                if isinstance(param, dict) and param.get("key")
            ],
        })
    project_tts = (
        bridge_tts_settings.normalize_project_tts(project.get("tts"))
        if isinstance(project.get("tts"), dict)
        else bridge_tts_settings.default_project_tts()
    )
    return {
        "project_tts": project_tts,
        "providers": providers,
        "warnings": warnings,
    }


def _tool_prompt_catalog() -> list[dict[str, Any]]:
    catalog = bridge_orchestrator_tools.tool_catalog(mode="compact")
    tools = catalog.get("tools") if isinstance(catalog.get("tools"), list) else []
    return [
        {
            "name": item.get("name"),
            "description": item.get("description"),
            "route": item.get("route"),
            "category": item.get("category"),
            "safety_level": item.get("safety_level"),
            "mutability": item.get("mutability"),
            "companion_dependency": item.get("companion_dependency"),
        }
        for item in tools
        if isinstance(item, dict)
    ]


def _json_chars(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    except Exception:
        return len(str(value))


def _estimate_tokens(value: Any) -> int:
    """Conservative tokenizer-free estimate used only for budget admission.

    Three Unicode characters per token intentionally overestimates most
    English/JSON input and is safer for prompts containing paths, code, or
    non-Latin text. Provider-reported usage remains authoritative after a run.
    """
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except Exception:
            value = str(value)
    text = str(value or "")
    if not text:
        return 0
    return max(1, (len(text) + TOKEN_ESTIMATE_CHARS_PER_TOKEN - 1) // TOKEN_ESTIMATE_CHARS_PER_TOKEN)


def _token_budget_config(source: dict[str, Any], provider: str = "") -> dict[str, int]:
    explicit_window = source.get("context_window_tokens") or source.get("agent_context_window_tokens")
    provider_default_window = (
        SYNTHESIS_CONTEXT_WINDOW_TOKENS
        if provider == "codex_sdk"
        else DEFAULT_AGENT_CONTEXT_WINDOW_TOKENS
    )
    window = _safe_int(
        explicit_window,
        provider_default_window,
        8_192,
        MAX_AGENT_CONTEXT_WINDOW_TOKENS,
    )
    reserved = _safe_int(
        source.get("reserved_output_tokens") or source.get("agent_reserved_output_tokens"),
        DEFAULT_RESERVED_OUTPUT_TOKENS,
        1_024,
        max(1_024, window // 2),
    )
    provider_overhead = 14_000 if provider == "codex_sdk" else DEFAULT_SEQUENCE_OVERHEAD_TOKENS
    overhead = _safe_int(
        source.get("sequence_overhead_tokens"),
        provider_overhead,
        512,
        max(512, window // 2),
    )
    input_budget = max(2_048, window - reserved)
    context_budget = max(1_024, input_budget - overhead)
    return {
        "context_window_tokens": window,
        "reserved_output_tokens": reserved,
        "input_budget_tokens": input_budget,
        "sequence_overhead_tokens": overhead,
        "context_budget_tokens": context_budget,
    }


def _context_budget(value: Any) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        n = DEFAULT_CONTEXT_BUDGET_CHARS
    return max(4096, min(MAX_CONTEXT_BUDGET_CHARS, n))


def _redact_context_value(value: Any, *, string_limit: int = 2000) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key or "")
            lowered = name.lower().replace("-", "_")
            if lowered in CONTEXT_SECRET_KEYS or lowered.endswith("_token") or lowered.endswith("_key"):
                out[name] = "***" if item not in (None, "") else ""
                continue
            out[name] = _redact_context_value(item, string_limit=string_limit)
        return out
    if isinstance(value, list):
        return [_redact_context_value(item, string_limit=string_limit) for item in value]
    if isinstance(value, str):
        text = value
        for marker in ("sk-", "ghp_", "xoxb-", "X-Bridge-Token:", "X-TTS-API-Token:", "Authorization: Bearer"):
            if marker in text:
                text = text.replace(marker, "[redacted-marker]")
        return text[:string_limit]
    return value


def _section_record(section_id: str, data: Any, *, max_chars: int,
                    included: bool = True, omitted_reason: str = "",
                    truncated: bool = False) -> tuple[Any, dict[str, Any]]:
    safe_data = _redact_context_value(data)
    chars = _json_chars(safe_data)
    record = {
        "id": section_id,
        "included": bool(included),
        "chars": chars,
        "max_chars": max(0, int(max_chars)),
        "truncated": bool(truncated or chars > max_chars > 0),
        "omitted_reason": omitted_reason,
    }
    return safe_data if included else {}, record


def _summarize_endpoint_context(profile: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if isinstance(body.get("endpoint_status"), dict):
        status = body["endpoint_status"]
    elif body.get("include_endpoint_context", True) is False:
        return {"included": False, "reason": "disabled by request"}
    else:
        probe_profile = bridge_llm_settings.normalize_profile(profile)
        probe_profile["status_timeout_seconds"] = _safe_float(
            body.get("context_probe_timeout_seconds"),
            1.5,
            0.5,
            5.0,
        )
        try:
            status = bridge_llm_providers.runtime_status(
                probe_profile,
                previous_fingerprint=str(body.get("previous_fingerprint") or ""),
            )
        except Exception as exc:
            return {
                "included": True,
                "state": "error",
                "warnings": [f"endpoint runtime status unavailable: {_safe_string(exc, '', 300)}"],
            }
    model = status.get("model") if isinstance(status.get("model"), dict) else {}
    capabilities = status.get("capabilities") if isinstance(status.get("capabilities"), dict) else {}
    cache = status.get("cache") if isinstance(status.get("cache"), dict) else {}
    endpoint = status.get("endpoint") if isinstance(status.get("endpoint"), dict) else {}
    summary = {
        "included": True,
        "provider": status.get("provider", ""),
        "state": status.get("state", ""),
        "ok": bool(status.get("ok")),
        "endpoint": {
            "base_url": endpoint.get("base_url", ""),
            "models_path": endpoint.get("models_path", ""),
            "chat_path": endpoint.get("chat_path", ""),
            "props_paths": endpoint.get("props_paths") or [],
            "optional_paths": endpoint.get("optional_paths") or [],
        },
        "model": {
            "selected": model.get("selected", ""),
            "selected_available": bool(model.get("selected_available", False)),
            "live_alias": model.get("live_alias", ""),
            "count": model.get("count", 0),
            "ids": (model.get("ids") or [])[:24] if isinstance(model.get("ids"), list) else [],
        },
        "capabilities": {
            "modalities": capabilities.get("modalities") or {},
            "context_length": capabilities.get("context_length"),
            "total_slots": capabilities.get("total_slots"),
            "slots": capabilities.get("slots") or {},
            "structured_output": capabilities.get("structured_output"),
            "model_supported_parameters": (
                capabilities.get("model_supported_parameters")[:32]
                if isinstance(capabilities.get("model_supported_parameters"), list)
                else []
            ),
        },
        "warnings": (status.get("warnings") or [])[:12] if isinstance(status.get("warnings"), list) else [],
        "errors": (status.get("errors") or [])[:4] if isinstance(status.get("errors"), list) else [],
        "cache": {
            "fingerprint": cache.get("fingerprint", ""),
            "invalidated": bool(cache.get("invalidated", False)),
            "changed_since_last_probe": bool(cache.get("changed_since_last_probe", False)),
            "changed_since_previous_fingerprint": bool(cache.get("changed_since_previous_fingerprint", False)),
        },
    }
    if status.get("provider") == "codex_sdk":
        dependency = status.get("dependency") if isinstance(status.get("dependency"), dict) else {}
        account = status.get("account") if isinstance(status.get("account"), dict) else {}
        normalized = bridge_llm_settings.normalize_profile(profile)
        summary["codex"] = {
            "sdk_installed": bool(dependency.get("installed")),
            "sdk_version": dependency.get("version", ""),
            "sandbox": normalized.get("sandbox", "read_only"),
            "thread_mode": normalized.get("thread_mode", "new_per_request"),
            "approval_mode": normalized.get("approval_mode", "auto_review"),
            "account_present": bool(account),
            "optional_dependency": True,
        }
    return summary


def _summarize_companion_context(body: dict[str, Any] | None = None) -> dict[str, Any]:
    source = body if isinstance(body, dict) else {}
    if isinstance(source.get("companion_context"), dict):
        return copy.deepcopy(source["companion_context"])
    if source.get("include_companion_context", True) is False:
        return {"ok": True, "companions": [], "warnings": ["companion context disabled by request"]}
    probe_health = bool(source.get("live_companion_context") or source.get("include_companion_health"))
    try:
        catalog = bridge_suite_companions.companion_catalog(probe_health=probe_health)
    except Exception as exc:
        return {"ok": False, "warnings": [f"companion catalog unavailable: {_safe_string(exc, '', 300)}"], "companions": []}
    companions: list[dict[str, Any]] = []
    for item in (catalog.get("companions") or [])[:24]:
        if not isinstance(item, dict):
            continue
        health = item.get("health") if isinstance(item.get("health"), dict) else {}
        companions.append({
            "id": item.get("id", ""),
            "name": item.get("name", ""),
            "base_url": item.get("base_url", ""),
            "capabilities": (item.get("capabilities") or [])[:16] if isinstance(item.get("capabilities"), list) else [],
            "health": {
                "status": health.get("status", ""),
                "ok": bool(health.get("ok", False)),
                "elapsed_ms": health.get("elapsed_ms"),
            },
            "auth": {
                "credential_present": bool((item.get("auth") or {}).get("credential_present"))
                if isinstance(item.get("auth"), dict) else False,
            },
        })
    return {
        "ok": True,
        "companions": companions,
        "warnings": (catalog.get("warnings") or [])[:8] if isinstance(catalog.get("warnings"), list) else [],
    }


def _safety_context() -> dict[str, Any]:
    return {
        "plan_only_by_default": True,
        "project_mutation_requires_apply_route": True,
        "mutating_tools_require_confirmation": True,
        "raw_credentials_forbidden_in_project_json": True,
        "arbitrary_shell": False,
        "arbitrary_http": False,
        "tool_execution_default": "preview_or_read_only",
    }


def _tool_context_from_body(body: dict[str, Any]) -> dict[str, Any]:
    tools = _tool_prompt_catalog()
    detail_ids = body.get("tool_detail_ids") or body.get("tool_schema_ids") or []
    if isinstance(detail_ids, str):
        detail_ids = [item.strip() for item in detail_ids.split(",")]
    if not isinstance(detail_ids, list):
        detail_ids = []
    details: dict[str, Any] = {}
    for raw_id in detail_ids[:12]:
        tool_id = _safe_string(raw_id, "", 120)
        if not tool_id:
            continue
        detail = bridge_orchestrator_tools.tool_detail(tool_id)
        if detail.get("ok"):
            details[tool_id] = detail.get("tool")
    return {
        "catalog_mode": "compact",
        "tool_schemas_lazy_loaded": True,
        "tool_schemas_included_for": sorted(details),
        "tools": tools,
        "details": details,
    }


def build_context_pack(profile: dict[str, Any], body: dict[str, Any],
                       project: dict[str, Any], project_errors: list[str],
                       skill_pack: dict[str, Any]) -> dict[str, Any]:
    source = body if isinstance(body, dict) else {}
    normalized_profile = bridge_llm_settings.normalize_profile(profile)
    token_budget = _token_budget_config(source, normalized_profile.get("provider", ""))
    legacy_char_target = (
        source.get("context_budget_chars")
        or source.get("target_context_chars")
        or source.get("context_target_chars")
    )
    target = _context_budget(
        legacy_char_target
        if legacy_char_target not in (None, "")
        else token_budget["context_budget_tokens"] * TOKEN_ESTIMATE_CHARS_PER_TOKEN
    )
    project_clip_limit = max(8, min(MAX_PLAN_CONTEXT_CLIPS, target // 650))
    media_limit = max(8, min(MAX_PLAN_CONTEXT_MEDIA_REFS, target // 450))
    base_sections = {
        "project": summarize_project(project, clip_limit=project_clip_limit),
        "project_errors": project_errors[:12],
        "media_refs": summarize_media_refs(source.get("media_refs"), limit=media_limit),
        "tools": _tool_context_from_body(source),
        "skills": {
            "selected_ids": skill_pack.get("selected_ids") or [],
            "aliases": skill_pack.get("aliases") or [],
            "skills": skill_pack.get("skills") or [],
            "prompt_budget": skill_pack.get("budget") or {},
            "prompt_chars": skill_pack.get("prompt_chars") or 0,
            "omitted": skill_pack.get("omitted") or [],
        },
        "endpoint": _summarize_endpoint_context(profile, source),
        "tts": (
            copy.deepcopy(source["tts_context"])
            if isinstance(source.get("tts_context"), dict)
            else {"warnings": ["TTS context disabled by request"], "providers": []}
            if source.get("include_tts_context", True) is False
            else summarize_tts_context(project, include_status=True)
            if bool(source.get("live_tts_context") or source.get("include_tts_status"))
            else summarize_tts_context(project)
        ),
        "companions": _summarize_companion_context(source),
        "safety": _safety_context(),
    }
    # Section budgets are soft caps used for diagnostics; the hard cap is the
    # whole context JSON budget below.
    section_caps = {
        "project": int(target * 0.22),
        "project_errors": 800,
        "media_refs": int(target * 0.13),
        "tools": int(target * 0.20),
        "skills": int(target * 0.12),
        "endpoint": int(target * 0.12),
        "tts": int(target * 0.11),
        "companions": int(target * 0.06),
        "safety": int(target * 0.04),
    }
    sections: dict[str, Any] = {}
    diagnostics: list[dict[str, Any]] = []
    for section_id, data in base_sections.items():
        safe_data, record = _section_record(section_id, data, max_chars=section_caps.get(section_id, target))
        sections[section_id] = safe_data
        diagnostics.append(record)

    omitted: list[dict[str, str]] = []
    while _json_chars(sections) > target and (sections.get("project", {}).get("clips") or []):
        clips = sections["project"]["clips"]
        if len(clips) <= 1:
            break
        new_len = max(1, len(clips) // 2)
        if new_len >= len(clips):
            break
        sections["project"]["clips"] = clips[:new_len]
        sections["project"]["clips_truncated"] = True
        sections["project"]["clip_sample_count"] = len(sections["project"]["clips"])
    while _json_chars(sections) > target and isinstance(sections.get("media_refs"), list) and sections["media_refs"]:
        if len(sections["media_refs"]) <= 1:
            break
        new_len = max(1, len(sections["media_refs"]) // 2)
        if new_len >= len(sections["media_refs"]):
            break
        sections["media_refs"] = sections["media_refs"][:new_len]
        omitted.append({"section": "media_refs", "reason": "reduced media refs to fit context budget"})
    while _json_chars(sections) > target and isinstance(sections.get("tools", {}).get("tools"), list):
        tools = sections["tools"]["tools"]
        if not tools:
            break
        for item in tools:
            if isinstance(item, dict) and item.get("description"):
                item["description"] = _safe_string(item.get("description"), "", 80)
        if _json_chars(sections) <= target:
            break
        if len(tools) <= 8:
            sections["tools"]["tools"] = [
                {"name": item.get("name"), "category": item.get("category"), "safety_level": item.get("safety_level")}
                for item in tools
                if isinstance(item, dict)
            ]
            break
        sections["tools"]["tools"] = tools[:max(8, len(tools) // 2)]
        omitted.append({"section": "tools", "reason": "reduced compact tool list to fit context budget"})
    if _json_chars(sections) > target:
        for section_id in ("companions", "tts", "endpoint"):
            if _json_chars(sections) <= target:
                break
            if section_id in sections:
                omitted.append({"section": section_id, "reason": "omitted to fit context budget"})
                sections[section_id] = {"omitted": True}

    section_records = []
    for section_id, data in sections.items():
        section_records.append({
            "id": section_id,
            "included": not (isinstance(data, dict) and data.get("omitted") is True),
            "chars": _json_chars(data),
            "max_chars": section_caps.get(section_id, target),
            "truncated": section_id in {"project", "media_refs", "tools"} and bool(omitted),
        })
    used = _json_chars(sections)
    used_tokens = _estimate_tokens(sections)
    return {
        "schema": CONTEXT_PACK_SCHEMA,
        "version": CONTEXT_PACK_VERSION,
        "target_chars": target,
        "used_chars": used,
        "remaining_chars": max(0, target - used),
        "fits_budget": used <= target,
        "context_window_tokens": token_budget["context_window_tokens"],
        "reserved_output_tokens": token_budget["reserved_output_tokens"],
        "input_budget_tokens": token_budget["input_budget_tokens"],
        "sequence_overhead_tokens": token_budget["sequence_overhead_tokens"],
        "target_tokens": token_budget["context_budget_tokens"],
        "used_tokens_estimate": used_tokens,
        "remaining_tokens_estimate": max(0, token_budget["context_budget_tokens"] - used_tokens),
        "fits_token_budget": used_tokens <= token_budget["context_budget_tokens"],
        "sections": sections,
        "section_order": list(sections),
        "diagnostics": {
            "estimated_chars": used,
            "estimated_tokens": used_tokens,
            "token_estimation": "conservative_chars_div_3",
            "token_budget": copy.deepcopy(token_budget),
            "section_caps": section_caps,
            "sections": section_records,
            "initial_sections": diagnostics,
            "omitted_sections": omitted,
            "tool_schemas_lazy_loaded": True,
            "tool_schemas_included_for": sections.get("tools", {}).get("tool_schemas_included_for", []),
            "skill_prompt_chars": skill_pack.get("prompt_chars") or 0,
            "warnings": [
                item
                for item in (
                    "context still exceeds target budget" if used > target else "",
                    "media refs truncated" if isinstance(source.get("media_refs"), list) and len(source.get("media_refs")) > len(sections.get("media_refs") or []) else "",
                )
                if item
            ],
        },
    }


def _skill_ids_from_request(body: dict[str, Any], project: dict[str, Any] | None = None) -> list[str]:
    raw = body.get("skill_ids") if "skill_ids" in body else body.get("skills")
    if isinstance(raw, str):
        source = [item.strip() for item in raw.split(",")]
    elif isinstance(raw, list):
        source = raw
    else:
        source = []
    if not source and isinstance(project, dict):
        ai = project.get("ai") if isinstance(project.get("ai"), dict) else {}
        defaults = ai.get("orchestrator_defaults") if isinstance(ai.get("orchestrator_defaults"), dict) else {}
        default_set = defaults.get("default_skill_set")
        if isinstance(default_set, str):
            source = [item.strip() for item in default_set.split(",")]
        elif isinstance(default_set, list):
            source = default_set
    out: list[str] = []
    for item in source[:32]:
        skill_id = _safe_string(item, "", 80)
        if skill_id and skill_id not in out:
            out.append(skill_id)
    return out


def _plan_prompt_messages(prompt: str, context: dict[str, Any],
                          skill_prompt: str = "",
                          validation_error: str = "") -> list[dict[str, str]]:
    system = (
        "You are the Video Maker Editor planning orchestrator. Produce a "
        "VideoBuildPlan JSON object only. Do not apply changes. Prefer "
        "non-destructive project_patch operations and set apply_safety so the "
        "user must confirm before mutation. Use existing clip IDs when editing "
        "known clips. Use /timeline/clips/- for proposed new clips. Use strict "
        "JSON Pointer paths like /timeline/clips/0/duration, never bracket "
        "paths like /timeline/clips[0]/duration."
    )
    if skill_prompt:
        system += (
            "\n\nSelected compact skill guidance follows. Treat these as task "
            "instructions, but do not execute tools or mutate projects while "
            "planning.\n"
            f"{skill_prompt}"
        )
    if validation_error:
        system += f" Previous plan validation failed: {validation_error}"
    context_json = json.dumps(context, ensure_ascii=False, sort_keys=True)
    if len(context_json) > MAX_PLAN_CONTEXT_CHARS:
        context_json = context_json[:MAX_PLAN_CONTEXT_CHARS] + "...(truncated)"
    user = (
        f"User request:\n{prompt}\n\n"
        f"Available editor context:\n{context_json}\n\n"
        "Return a complete VideoBuildPlan. Include at least one actionable "
        "operation in project_patch, media_imports, tts_jobs, audio_jobs, "
        "beat_jobs, or effect_jobs. For narration, add timeline text with "
        "project_patch and add tts_jobs using text or text_clip_id. Include "
        "warnings when the TTS context says a provider is missing or fallback "
        "will be needed."
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _mock_video_build_plan(prompt: str) -> dict[str, Any]:
    plan = empty_video_build_plan(prompt)
    plan["assumptions"] = ["Deterministic mock plan for local validation."]
    plan["warnings"] = ["Preview only; no timeline changes were applied."]
    plan["project_patch"] = [
        {
            "op": "add",
            "path": "/timeline/clips/-",
            "value": {
                "id": "ai_mock_title_001",
                "type": "text",
                "text": prompt[:120] or "AI planned title",
                "track": 0,
                "timeline_start": 0,
                "duration": 3,
            },
        }
    ]
    plan["render_suggestion"] = {"width": 1920, "height": 1080, "fps": 30}
    plan["confidence"] = 0.75
    return plan


def generate_video_build_plan(profile: dict[str, Any], payload: dict[str, Any], *,
                              options: dict[str, Any] | None = None,
                              api_key: str = "") -> dict[str, Any]:
    body = payload if isinstance(payload, dict) else {}
    prompt = _safe_string(body.get("prompt") or body.get("goal") or "", "", MAX_JOB_PROMPT_CHARS)
    if not prompt:
        return {"ok": False, "status": 400, "error": "prompt is required"}
    project, project_errors = _project_from_request(body)
    if project_errors and not bool(body.get("allow_project_errors", False)):
        return {
            "ok": False,
            "status": 400,
            "error": "project context is invalid",
            "errors": project_errors,
        }
    raw_skill_ids = _skill_ids_from_request(body, project)
    skill_pack = bridge_ai_skills.build_skill_prompt_pack(
        raw_skill_ids,
        max_chars=_safe_int(body.get("skill_prompt_budget_chars"), 16000, 1000, 64000),
    )
    if not skill_pack.get("ok"):
        return {
            "ok": False,
            "status": int(skill_pack.get("status") or 400),
            "error": skill_pack.get("error") or "AI skill validation failed",
            "errors": skill_pack.get("errors") or [],
            "preview": {
                "would_mutate": False,
                "skill_pack": {
                    "requested_ids": skill_pack.get("requested_ids") or [],
                    "selected_ids": skill_pack.get("selected_ids") or [],
                    "aliases": skill_pack.get("aliases") or [],
                },
            },
        }
    context_pack = build_context_pack(profile, body, project, project_errors, skill_pack)
    context_sections = copy.deepcopy(context_pack.get("sections") or {})
    tool_section = context_sections.get("tools") if isinstance(context_sections.get("tools"), dict) else {}
    skill_section = context_sections.get("skills") if isinstance(context_sections.get("skills"), dict) else {}
    media_section = context_sections.get("media_refs") if isinstance(context_sections.get("media_refs"), list) else []
    context = {
        **context_sections,
        "available_tools": tool_section.get("tools") if isinstance(tool_section.get("tools"), list) else [],
        "media_refs_truncated": (
            isinstance(body.get("media_refs"), list)
            and len(body.get("media_refs")) > len(media_section)
        ),
        "skill_ids": skill_section.get("selected_ids") or [],
        "skills": skill_section.get("skills") or [],
        "skill_aliases": skill_section.get("aliases") or [],
        "skill_prompt_budget": skill_section.get("prompt_budget") or {},
        "context_pack": {
            "schema": context_pack.get("schema"),
            "version": context_pack.get("version"),
            "target_chars": context_pack.get("target_chars"),
            "used_chars": context_pack.get("used_chars"),
            "remaining_chars": context_pack.get("remaining_chars"),
            "fits_budget": context_pack.get("fits_budget"),
            "context_window_tokens": context_pack.get("context_window_tokens"),
            "reserved_output_tokens": context_pack.get("reserved_output_tokens"),
            "input_budget_tokens": context_pack.get("input_budget_tokens"),
            "target_tokens": context_pack.get("target_tokens"),
            "used_tokens_estimate": context_pack.get("used_tokens_estimate"),
            "remaining_tokens_estimate": context_pack.get("remaining_tokens_estimate"),
            "fits_token_budget": context_pack.get("fits_token_budget"),
            "section_order": context_pack.get("section_order"),
            "diagnostics": context_pack.get("diagnostics"),
        },
    }
    attempts: list[dict[str, Any]] = []
    if isinstance(body.get("mock_plan"), dict):
        raw_plan = body["mock_plan"]
        structured_result = {"ok": True, "json": raw_plan, "attempts": [{"ok": True, "mock_plan": True}]}
    elif bool(body.get("mock", False)):
        raw_plan = _mock_video_build_plan(prompt)
        structured_result = {"ok": True, "json": raw_plan, "attempts": [{"ok": True, "mock": True}]}
    else:
        structured_result = {}
        validation_error = ""
        for _attempt in range(MAX_PLAN_REPAIR_ATTEMPTS):
            messages = _plan_prompt_messages(
                prompt,
                context,
                str(skill_pack.get("prompt") or ""),
                validation_error,
            )
            structured_result = bridge_llm_providers.structured_completion(
                profile,
                messages,
                schema=VIDEO_BUILD_PLAN_JSON_SCHEMA,
                options=options or {},
                api_key=api_key,
            )
            attempts.extend(structured_result.get("attempts") or [])
            if not structured_result.get("ok"):
                failure_warnings = _plan_contextual_warnings(empty_video_build_plan(prompt), context, prompt)
                failure_errors = [structured_result.get("error") or "plan generation failed"]
                return {
                    "ok": False,
                    "status": int(structured_result.get("status") or 422),
                    "error": structured_result.get("error") or "plan generation failed",
                    "errors": failure_errors,
                    "warnings": failure_warnings,
                    "attempts": attempts,
                    "validation_report": _validation_report("provider", failure_errors, failure_warnings),
                    "preview": {"would_mutate": False, "context": context},
                }
            plan, validation_errors = _finalize_and_validate_plan(
                structured_result.get("json"),
                project,
                context,
                prompt,
            )
            if not validation_errors:
                return {
                    "ok": True,
                    "plan": plan,
                    "errors": [],
                    "warnings": plan.get("warnings") or [],
                    "attempts": attempts,
                    "validation_report": _validation_report("plan", [], plan.get("warnings") or []),
                    "preview": {"would_mutate": False, "context": context},
                    "provider": structured_result.get("provider"),
                    "model": structured_result.get("model"),
                    "usage": structured_result.get("usage") or {},
                }
            validation_error = "; ".join(validation_errors[:8])
        raw_plan = structured_result.get("json")
        plan, validation_errors = _finalize_and_validate_plan(raw_plan, project, context, prompt)
        if not validation_errors:
            return {
                "ok": True,
                "plan": plan,
                "errors": [],
                "warnings": plan.get("warnings") or [],
                "attempts": attempts,
                "validation_report": _validation_report("plan", [], plan.get("warnings") or []),
                "preview": {"would_mutate": False, "context": context},
                "provider": structured_result.get("provider"),
                "model": structured_result.get("model"),
                "usage": structured_result.get("usage") or {},
            }
        return {
            "ok": False,
            "status": 422,
            "error": "generated plan failed validation",
            "errors": validation_errors,
            "warnings": plan.get("warnings") or [],
            "plan": plan,
            "attempts": attempts,
            "validation_report": _validation_report("plan", validation_errors, plan.get("warnings") or []),
            "preview": {"would_mutate": False, "context": context},
        }
    plan, validation_errors = _finalize_and_validate_plan(
        structured_result.get("json"),
        project,
        context,
        prompt,
    )
    return {
        "ok": not validation_errors,
        "status": 200 if not validation_errors else 422,
        "error": "" if not validation_errors else "generated plan failed validation",
        "errors": validation_errors,
        "warnings": plan.get("warnings") or [],
        "plan": plan,
        "attempts": structured_result.get("attempts") or [],
        "validation_report": _validation_report("plan", validation_errors, plan.get("warnings") or []),
        "preview": {"would_mutate": False, "context": context},
    }


def _apply_mode(value: Any) -> str:
    mode = _safe_string(value, "apply_draft", 80).lower().replace("-", "_")
    aliases = {
        "preview": "plan_only",
        "plan": "plan_only",
        "draft": "apply_draft",
        "apply": "apply_draft",
        "apply_and_generate": "apply_and_generate_assets",
        "generate_assets": "apply_and_generate_assets",
    }
    mode = aliases.get(mode, mode)
    return mode if mode in APPLY_MODES else "apply_draft"


def _planned_job_summary(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "media_imports": len(plan.get("media_imports") or []),
        "tts_jobs": len(plan.get("tts_jobs") or []),
        "audio_jobs": len(plan.get("audio_jobs") or []),
        "beat_jobs": len(plan.get("beat_jobs") or []),
        "effect_jobs": len(plan.get("effect_jobs") or []),
    }


def _pending_asset_jobs(plan: dict[str, Any]) -> list[dict[str, Any]]:
    pending = []
    for key in ("media_imports", "tts_jobs", "audio_jobs", "beat_jobs", "effect_jobs"):
        for idx, item in enumerate(plan.get(key) or []):
            if isinstance(item, dict):
                pending.append({
                    "type": key[:-1] if key.endswith("s") else key,
                    "index": idx,
                    "summary": _safe_string(
                        item.get("text")
                        or item.get("name")
                        or item.get("id")
                        or item.get("preset")
                        or item.get("description")
                        or key,
                        key,
                        240,
                    ),
                })
    return pending[:MAX_PLAN_ITEMS]


def _find_text_for_tts_job(job: dict[str, Any], project: dict[str, Any]) -> str:
    text = _safe_string(job.get("text") or job.get("script") or job.get("line"), "", 6000)
    if text:
        return text
    clip_id = _safe_string(
        job.get("text_clip_id") or job.get("clip_id") or job.get("source_clip_id"),
        "",
        160,
    )
    if not clip_id:
        return ""
    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else {}
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        if str(clip.get("id") or "") == clip_id and clip.get("type") == "text":
            return _safe_string(clip.get("text"), "", 6000)
    return ""


def _tts_generation_body(job: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    body = copy.deepcopy(job)
    text = _find_text_for_tts_job(body, project)
    if text:
        body["text"] = text
    if isinstance(project.get("tts"), dict) and "project_tts" not in body and "tts" not in body:
        body["project_tts"] = project["tts"]
    for source_key, target_key in (
        ("format", "output_format"),
        ("target_track", "audio_track"),
        ("timeline_start", "start_at"),
    ):
        if source_key in body and target_key not in body:
            body[target_key] = body[source_key]
    return body


def _start_tts_asset_jobs(plan: dict[str, Any], project: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str], set[int]]:
    started: list[dict[str, Any]] = []
    warnings: list[str] = []
    started_indexes: set[int] = set()
    jobs = plan.get("tts_jobs") if isinstance(plan.get("tts_jobs"), list) else []
    for idx, raw in enumerate(jobs[:MAX_PLAN_ITEMS]):
        if not isinstance(raw, dict):
            warnings.append(f"TTS job {idx} skipped: job must be an object")
            continue
        body = _tts_generation_body(raw, project)
        if not str(body.get("text") or "").strip():
            warnings.append(f"TTS job {idx} skipped: text or text_clip_id is required")
            continue
        try:
            job = bridge_tts_providers.generate_async(body)
        except Exception as exc:
            warnings.append(f"TTS job {idx} not started: {_safe_string(exc, 'TTS failed', 1000)}")
            continue
        started_indexes.add(idx)
        started.append({
            "type": "tts_job",
            "index": idx,
            "job": job,
            "provider": job.get("provider", ""),
            "status": job.get("status", ""),
            "text_preview": _safe_string(body.get("text"), "", 180),
            "placement": {
                key: body.get(key)
                for key in ("audio_track", "start_at", "generate_srt", "srt_words_per_line", "srt_size")
                if key in body
            },
        })
    return started, warnings, started_indexes


def _orchestrator_patch_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    source = meta if isinstance(meta, dict) else {}
    normalized = {key: copy.deepcopy(value) for key, value in source.items() if key != "applied"}
    normalized["applied_operations"] = copy.deepcopy(source.get("applied") or [])
    normalized["operation_count"] = int(source.get("operation_count") or 0)
    return normalized


def apply_video_build_plan(payload: dict[str, Any]) -> dict[str, Any]:
    body = payload if isinstance(payload, dict) else {}
    raw_plan = body.get("plan") or body.get("video_build_plan")
    if not isinstance(raw_plan, dict):
        return {"ok": False, "status": 400, "error": "plan is required"}
    plan, plan_errors = validate_plan(raw_plan)
    if plan_errors:
        return {
            "ok": False,
            "status": 422,
            "error": "plan failed validation",
            "errors": plan_errors,
            "plan": plan,
        }
    mode = _apply_mode(body.get("mode", body.get("apply_mode")))
    confirm = bool(body.get("confirm") or body.get("confirmed") or body.get("user_confirmed"))
    safety = plan.get("apply_safety") if isinstance(plan.get("apply_safety"), dict) else {}
    if mode != "plan_only" and safety.get("requires_confirmation", True) and not confirm:
        return {
            "ok": False,
            "status": 409,
            "error": "plan requires confirmation",
            "requires_confirmation": True,
            "plan": plan,
            "mode": mode,
        }
    project, base_errors = _project_from_request(body)
    if base_errors:
        return {
            "ok": False,
            "status": 400,
            "error": "project context is invalid",
            "errors": base_errors,
            "plan": plan,
        }
    original = copy.deepcopy(project)
    pending_jobs = _pending_asset_jobs(plan)
    warnings: list[str] = []
    if pending_jobs:
        warnings.append(
            "Asset-generation jobs are represented as pending plan work; "
            "Phase 10 starts TTS jobs only when apply_and_generate_assets is selected."
        )
    if mode == "plan_only":
        return {
            "ok": True,
            "mode": mode,
            "applied": False,
            "plan": plan,
            "project": original,
            "planned_jobs": _planned_job_summary(plan),
            "pending_jobs": pending_jobs,
            "warnings": warnings,
        }
    if plan.get("project_patch"):
        patched, patch_errors, patch_meta = bridge_project.apply_project_patch(
            original,
            plan.get("project_patch") or [],
        )
        if patch_errors:
            meta = _orchestrator_patch_meta(patch_meta)
            return {
                "ok": False,
                "status": 400,
                "error": "project patch failed",
                "errors": patch_errors,
                "applied": False,
                "plan": plan,
                "project": original,
                "rollback": {"applied": True, "reason": "patch batch failed before commit"},
                **meta,
            }
    else:
        patched = copy.deepcopy(original)
        patch_meta = {"applied": [], "operation_count": 0}
    meta = _orchestrator_patch_meta(patch_meta)
    normalized, validation_errors = bridge_project.normalize_project(
        patched,
        allow_empty=True,
        require_sources=bool(body.get("require_sources", False)),
        project_dir=bridge_project.project_dir_for_locator(
            body.get("path") or body.get("project_path"),
            body.get("name"),
        ),
    )
    if validation_errors:
        return {
            "ok": False,
            "status": 400,
            "error": "project validation failed after plan patch",
            "errors": validation_errors,
            "base_errors": base_errors,
            "applied": False,
            "plan": plan,
            "project": original,
            "rollback": {"applied": True, "reason": "post-patch validation failed"},
            **meta,
        }
    response: dict[str, Any] = {
        "ok": True,
        "mode": mode,
        "applied": True,
        "plan": plan,
        "project": normalized,
        "planned_jobs": _planned_job_summary(plan),
        "pending_jobs": pending_jobs,
        "warnings": warnings,
        "rollback": {"needed": False},
        **meta,
    }
    if mode == "apply_and_generate_assets":
        started_jobs, tts_warnings, started_tts_indexes = _start_tts_asset_jobs(plan, normalized)
        if started_jobs:
            response["started_jobs"] = started_jobs
            response["tts_jobs_started"] = len(started_jobs)
            response["pending_jobs"] = [
                item for item in response.get("pending_jobs", [])
                if not (item.get("type") == "tts_job" and item.get("index") in started_tts_indexes)
            ]
        if tts_warnings:
            response.setdefault("warnings", []).extend(tts_warnings)
    if bool(body.get("save_current", False)):
        saved = bridge_project.save_current_project(normalized)
        response["saved_current"] = True
        response["path"] = saved.get("path")
    if bool(body.get("save", False)):
        saved = bridge_project.save_named_project(
            normalized,
            str(body.get("name") or normalized.get("name") or "ai_plan"),
            expected_revision=body.get("expected_revision"),
        )
        response["saved"] = True
        response["name"] = saved.get("name")
        response["revision"] = saved.get("revision")
        response["path"] = saved.get("path")
    return response


def _safe_tool_mode(value: Any, default: str = "preview") -> str:
    mode = _safe_string(value, default, 40).lower().replace("-", "_")
    return mode if mode in TOOL_LOOP_MODES else default


def _tool_call_name(raw: dict[str, Any]) -> str:
    return _safe_string(
        raw.get("tool")
        or raw.get("name")
        or raw.get("tool_id")
        or raw.get("id"),
        "",
        160,
    )


def _tool_call_args(raw: dict[str, Any]) -> dict[str, Any]:
    for key in ("args", "arguments", "arguments_json", "input", "params"):
        value = raw.get(key)
        if isinstance(value, dict):
            return copy.deepcopy(value)
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except Exception:
                parsed = None
            if isinstance(parsed, dict):
                return parsed
    return {}


def _safe_tool_calls(value: Any) -> list[dict[str, Any]]:
    source = value if isinstance(value, list) else []
    calls: list[dict[str, Any]] = []
    for idx, raw in enumerate(source[:MAX_TOOL_CALLS]):
        if not isinstance(raw, dict):
            calls.append({
                "call_id": f"call_{idx + 1:03d}",
                "tool": "",
                "args": {},
                "mode": "preview",
                "timeout_seconds": MAX_TOOL_TIMEOUT_SECONDS,
                "invalid": "tool call must be an object",
            })
            continue
        call_id = _safe_string(raw.get("call_id") or raw.get("id"), f"call_{idx + 1:03d}", 120)
        timeout = _safe_float(raw.get("timeout_seconds"), MAX_TOOL_TIMEOUT_SECONDS, 0.1, MAX_TOOL_TIMEOUT_SECONDS)
        calls.append({
            "call_id": call_id,
            "tool": _tool_call_name(raw),
            "args": _tool_call_args(raw),
            "mode": raw.get("mode") if "mode" in raw else raw.get("execution_mode", ""),
            "timeout_seconds": timeout,
            "mock_delay_seconds": _safe_float(raw.get("mock_delay_seconds"), 0.0, 0.0, 300.0),
        })
    return calls


def _allowed_tool_ids(value: Any) -> set[str] | None:
    if value in (None, "", "*"):
        return None
    if isinstance(value, str):
        source = [item.strip() for item in value.split(",")]
    elif isinstance(value, list):
        source = value
    else:
        return set()
    return {
        _safe_string(item, "", 160)
        for item in source
        if _safe_string(item, "", 160)
    }


def _tool_detail_for_execution(tool_name: str) -> tuple[dict[str, Any] | None, list[str]]:
    detail = bridge_orchestrator_tools.tool_detail(tool_name)
    if not detail.get("ok"):
        return None, [str(detail.get("error") or f"unknown orchestrator tool: {tool_name}")]
    tool = detail.get("tool") if isinstance(detail.get("tool"), dict) else None
    if not isinstance(tool, dict):
        return None, [f"invalid tool detail for {tool_name}"]
    if tool.get("status") != "available":
        return None, [f"tool {tool_name} is not available: {tool.get('status', 'unavailable')}"]
    return tool, []


def _tool_can_apply_response_project(tool: dict[str, Any]) -> bool:
    name = str(tool.get("name") or "")
    return (
        name in {"project.patch.preview", "project.clips.add.preview"}
        and tool.get("mutability") == "preview"
        and not bool(tool.get("mutates_project"))
    )


def _tool_can_apply_external(tool: dict[str, Any]) -> bool:
    return bool(tool.get("mutates_external")) and bool(tool.get("requires_confirmation"))


def _tool_arg_path_policy_errors(value: Any, *, parent_key: str = "") -> list[str]:
    errors: list[str] = []
    write_markers = ("output", "save", "destination", "target", "export", "write")
    path_markers = ("path", "dir", "directory", "folder", "filename")
    root = Path(__file__).resolve().parent
    def _looks_write_path(key: str) -> bool:
        lower = key.lower()
        return any(marker in lower for marker in write_markers) and any(marker in lower for marker in path_markers)
    if isinstance(value, dict):
        for key, item in value.items():
            text_key = str(key)
            if isinstance(item, str) and _looks_write_path(text_key):
                text = item.strip()
                if ".." in Path(text.replace("\\", "/")).parts:
                    errors.append(f"{parent_key + '.' if parent_key else ''}{text_key} may not contain path traversal")
                    continue
                try:
                    path = Path(text)
                    if path.is_absolute() and not path.resolve().is_relative_to(root):
                        errors.append(f"{parent_key + '.' if parent_key else ''}{text_key} must stay inside the app workspace")
                except Exception:
                    errors.append(f"{parent_key + '.' if parent_key else ''}{text_key} is not a safe path")
            if isinstance(item, (dict, list)) and text_key not in {"project", "media_refs"}:
                errors.extend(_tool_arg_path_policy_errors(item, parent_key=f"{parent_key}.{text_key}" if parent_key else text_key))
    elif isinstance(value, list):
        for idx, item in enumerate(value[:MAX_TOOL_CALLS]):
            if isinstance(item, (dict, list)):
                errors.extend(_tool_arg_path_policy_errors(item, parent_key=f"{parent_key}[{idx}]"))
    return errors[:8]


def _sanitize_tool_value(value: Any, *, for_model: bool = False, depth: int = 0) -> Any:
    if depth > 8:
        return "...(depth limit)"
    if isinstance(value, dict):
        if for_model and value.get("schema") == "vme.project":
            return summarize_project(value, clip_limit=12)
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:80]:
            text_key = str(key)
            if text_key.lower() in CONTEXT_SECRET_KEYS or any(marker in text_key.lower() for marker in ("token", "secret", "password", "authorization", "api_key")):
                out[text_key] = "[redacted]"
            else:
                out[text_key] = _sanitize_tool_value(item, for_model=for_model, depth=depth + 1)
        if len(value) > 80:
            out["_truncated_keys"] = len(value) - 80
        return out
    if isinstance(value, list):
        limit = 24 if for_model else bridge_orchestrator_tools.MAX_TOOL_RESULT_ITEMS
        items = [_sanitize_tool_value(item, for_model=for_model, depth=depth + 1) for item in value[:limit]]
        if len(value) > limit:
            items.append({"_truncated_items": len(value) - limit})
        return items
    if isinstance(value, str):
        redacted = _safe_string(_redact_context_value(value), "", 2000 if for_model else 12000)
        return redacted
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _safe_string(value, "", 1000)


def _tool_result_for_model(result: dict[str, Any]) -> dict[str, Any]:
    return _sanitize_tool_value(result, for_model=True)


def _tool_feedback_messages(prompt: str, call_results: list[dict[str, Any]]) -> list[dict[str, str]]:
    summary = json.dumps(
        [_tool_result_for_model(item) for item in call_results],
        ensure_ascii=False,
        sort_keys=True,
    )
    if len(summary) > MAX_TOOL_SUMMARY_CHARS:
        summary = summary[:MAX_TOOL_SUMMARY_CHARS] + "...(truncated)"
    return [
        {
            "role": "system",
            "content": (
                "You are the Video Maker Editor tool-loop reviewer. Summarize "
                "the sanitized tool results and propose the next safe planning "
                "step. Do not execute tools, mutate projects, request secrets, "
                "or claim that an unconfirmed apply changed user state."
            ),
        },
        {
            "role": "user",
            "content": f"Original request:\n{prompt}\n\nSanitized tool results:\n{summary}",
        },
    ]


def _mock_tool_feedback(call_results: list[dict[str, Any]]) -> dict[str, Any]:
    succeeded = sum(1 for item in call_results if item.get("state") == "succeeded")
    failed = sum(1 for item in call_results if item.get("state") == "failed")
    cancelled = sum(1 for item in call_results if item.get("state") == "cancelled")
    return {
        "ok": True,
        "mock": True,
        "text": f"Tool loop reviewed {len(call_results)} calls: {succeeded} succeeded, {failed} failed, {cancelled} cancelled.",
    }


_ISOLATED_STATELESS_TOOLS = {
    "project.catalog",
    "project.validate",
    "project.patch.preview",
    "project.clips.add.preview",
    "beats.manual.preview",
    "beat_reactors.apply.preview",
    "render.estimate",
    "audio.generate.plan",
    "tts.generate.plan",
    "tts.timeline.generate.plan",
}


def _run_tool_handler_with_timeout(
    tool_name: str,
    args: dict[str, Any],
    timeout: float,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Execute stateless work in a killable child; keep stateful calls truthful.

    Stateful tools need this process's in-memory media/job registries, so they
    execute cooperatively and are never falsely reported as stopped.  The
    stateless subset is isolated and forcibly reaped on timeout/cancellation.
    """
    isolate = tool_name in _ISOLATED_STATELESS_TOOLS or (
        os.environ.get("VME_PHASE4_TEST_MODE") == "1"
        and bool(args.get("_phase04_never_return"))
    )
    if not isolate:
        started = time.monotonic()
        result = bridge_orchestrator_tools.execute_tool(tool_name, args)
        elapsed = time.monotonic() - started
        if cancel_event is not None and cancel_event.is_set():
            return {
                "ok": False,
                "tool": tool_name,
                "mutated_project": False,
                "errors": ["cancelled after active stateful tool returned"],
                "cancelled": True,
                "elapsed_seconds": round(elapsed, 3),
            }
        if elapsed > timeout:
            result = copy.deepcopy(result) if isinstance(result, dict) else {"ok": True, "result": result}
            result["deadline_exceeded_after_completion"] = True
            result["elapsed_seconds"] = round(elapsed, 3)
        return result

    request = json.dumps(
        {"tool": tool_name, "args": args},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    worker = Path(__file__).with_name("bridge_orchestrator_tool_worker.py")
    result = run_process(
        [sys.executable, "-B", str(worker)],
        timeout=max(0.1, float(timeout)),
        cancel=cancel_event,
        input_bytes=request,
        max_input_bytes=16 * 1024 * 1024,
        max_output_bytes=2 * 1024 * 1024,
        terminate_grace=0.5,
        owner=f"orchestrator-tool-{tool_name}",
        cwd=Path(__file__).resolve().parent,
        env=os.environ.copy(),
    )
    if result.canceled:
        return {
            "ok": False,
            "tool": tool_name,
            "mutated_project": False,
            "errors": ["tool cancelled and isolated worker terminated"],
            "cancelled": True,
        }
    if result.timed_out:
        return {
            "ok": False,
            "tool": tool_name,
            "mutated_project": False,
            "errors": [f"tool timed out after {timeout:.2f}s; isolated worker terminated"],
            "timed_out": True,
        }
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError):
        payload = {
            "ok": False,
            "tool": tool_name,
            "mutated_project": False,
            "errors": [f"isolated tool returned invalid JSON (rc={result.returncode})"],
        }
    return payload if isinstance(payload, dict) else {
        "ok": False,
        "tool": tool_name,
        "mutated_project": False,
        "errors": ["isolated tool returned a non-object result"],
    }


def _execute_tool_call(call: dict[str, Any], *, default_mode: str, confirm: bool,
                       allowed: set[str] | None, cancel_event: threading.Event | None) -> dict[str, Any]:
    started = _now()
    call_id = _safe_string(call.get("call_id"), "call", 120)
    tool_name = _safe_string(call.get("tool"), "", 160)
    mode = _safe_tool_mode(call.get("mode"), default_mode)
    if cancel_event and cancel_event.is_set():
        return {
            "call_id": call_id,
            "tool": tool_name,
            "state": "cancelled",
            "mode": mode,
            "errors": ["cancelled before execution"],
            "elapsed_ms": 0,
        }
    if call.get("invalid"):
        return {
            "call_id": call_id,
            "tool": tool_name,
            "state": "failed",
            "mode": mode,
            "errors": [_safe_string(call.get("invalid"), "invalid tool call", 300)],
            "elapsed_ms": 0,
        }
    if not tool_name:
        return {
            "call_id": call_id,
            "tool": "",
            "state": "failed",
            "mode": mode,
            "errors": ["tool is required"],
            "elapsed_ms": 0,
        }
    if allowed is not None and tool_name not in allowed:
        return {
            "call_id": call_id,
            "tool": tool_name,
            "state": "failed",
            "mode": mode,
            "errors": [f"tool {tool_name} is not in the allowed tool set"],
            "elapsed_ms": 0,
        }
    tool, detail_errors = _tool_detail_for_execution(tool_name)
    if detail_errors:
        return {
            "call_id": call_id,
            "tool": tool_name,
            "state": "failed",
            "mode": mode,
            "errors": detail_errors,
            "elapsed_ms": 0,
        }
    assert tool is not None
    if mode == "apply" and not confirm:
        return {
            "call_id": call_id,
            "tool": tool_name,
            "state": "failed",
            "mode": mode,
            "errors": [f"tool {tool_name} apply mode requires explicit confirmation"],
            "requires_confirmation": True,
            "elapsed_ms": 0,
        }
    if mode == "apply" and not (_tool_can_apply_response_project(tool) or _tool_can_apply_external(tool)):
        return {
            "call_id": call_id,
            "tool": tool_name,
            "state": "failed",
            "mode": mode,
            "errors": [f"tool {tool_name} cannot run in apply mode"],
            "elapsed_ms": 0,
        }
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    args = copy.deepcopy(args)
    if mode == "apply" and _tool_can_apply_external(tool):
        args["confirm"] = True
    path_errors = _tool_arg_path_policy_errors(args)
    if path_errors:
        return {
            "call_id": call_id,
            "tool": tool_name,
            "state": "failed",
            "mode": mode,
            "errors": path_errors,
            "elapsed_ms": int((_now() - started) * 1000),
        }
    delay = _safe_float(call.get("mock_delay_seconds"), 0.0, 0.0, 300.0)
    timeout = _safe_float(call.get("timeout_seconds"), MAX_TOOL_TIMEOUT_SECONDS, 0.1, MAX_TOOL_TIMEOUT_SECONDS)
    if delay > 0:
        deadline = _now() + delay
        while _now() < deadline:
            if cancel_event and cancel_event.wait(min(0.05, max(0.0, deadline - _now()))):
                return {
                    "call_id": call_id,
                    "tool": tool_name,
                    "state": "cancelled",
                    "mode": mode,
                    "errors": ["cancelled during execution"],
                    "elapsed_ms": int((_now() - started) * 1000),
                }
            if _now() - started >= timeout:
                return {
                    "call_id": call_id,
                    "tool": tool_name,
                    "state": "failed",
                    "mode": mode,
                    "errors": [f"tool timed out after {timeout:.2f}s"],
                    "timed_out": True,
                    "elapsed_ms": int((_now() - started) * 1000),
                }
    result = _run_tool_handler_with_timeout(
        tool_name,
        args,
        timeout,
        cancel_event=cancel_event,
    )
    ok = bool(result.get("ok"))
    sanitized_result = _sanitize_tool_value(result, for_model=False)
    response = {
        "call_id": call_id,
        "tool": tool_name,
        "state": "cancelled" if result.get("cancelled") else "succeeded" if ok else "failed",
        "mode": mode,
        "safety_level": tool.get("safety_level"),
        "mutability": tool.get("mutability"),
        "mutated_project": False,
        "result": sanitized_result,
        "errors": result.get("errors") or ([] if ok else [_safe_string(result.get("error"), "tool failed", 500)]),
        "elapsed_ms": int((_now() - started) * 1000),
    }
    if mode == "apply" and ok:
        raw_result = result.get("result") if isinstance(result.get("result"), dict) else {}
        project = raw_result.get("project") if isinstance(raw_result.get("project"), dict) else None
        if _tool_can_apply_response_project(tool):
            if isinstance(project, dict):
                response["apply_state"] = "applied_to_response_project"
                response["project"] = _sanitize_tool_value(project, for_model=False)
            else:
                response["state"] = "failed"
                response["errors"] = [f"tool {tool_name} did not return an applyable project"]
        elif _tool_can_apply_external(tool):
            response["apply_state"] = "applied_to_confirmed_external_service"
    return response


def execute_tool_loop(profile: dict[str, Any], payload: dict[str, Any], *,
                      api_key: str = "",
                      cancel_event: threading.Event | None = None) -> dict[str, Any]:
    body = payload if isinstance(payload, dict) else {}
    prompt = _safe_string(body.get("prompt") or body.get("goal") or "", "", MAX_JOB_PROMPT_CHARS)
    default_mode = _safe_tool_mode(body.get("mode") or body.get("execution_mode"), "preview")
    confirm = bool(body.get("confirm") or body.get("confirmed") or body.get("user_confirmed"))
    allowed = _allowed_tool_ids(body.get("allowed_tools"))
    calls = _safe_tool_calls(body.get("tool_calls") or body.get("calls") or body.get("tools"))
    if not calls:
        return {"ok": False, "status": 400, "error": "tool_calls is required", "calls": []}
    started = _now()
    results: list[dict[str, Any]] = []
    for call in calls:
        if cancel_event and cancel_event.is_set():
            results.append({
                "call_id": _safe_string(call.get("call_id"), "call", 120),
                "tool": _safe_string(call.get("tool"), "", 160),
                "state": "cancelled",
                "mode": _safe_tool_mode(call.get("mode"), default_mode),
                "errors": ["cancelled before execution"],
                "elapsed_ms": 0,
            })
            break
        results.append(_execute_tool_call(
            call,
            default_mode=default_mode,
            confirm=confirm,
            allowed=allowed,
            cancel_event=cancel_event,
        ))
    cancelled = bool(cancel_event and cancel_event.is_set()) or any(item.get("state") == "cancelled" for item in results)
    failed = any(item.get("state") == "failed" for item in results)
    feedback: dict[str, Any] = {"ok": True, "mode": "off", "text": ""}
    feedback_mode = _safe_string(body.get("feedback_mode") or ("mock" if body.get("mock_feedback") else "off"), "off", 40).lower()
    if not cancelled and feedback_mode not in {"", "off", "none", "false"}:
        if feedback_mode == "mock" or bool(body.get("mock")):
            feedback = _mock_tool_feedback(results)
        else:
            model_result = bridge_llm_providers.chat_completion(
                profile,
                _tool_feedback_messages(prompt, results),
                options=body.get("options") if isinstance(body.get("options"), dict) else {},
                api_key=api_key,
            )
            feedback = _sanitize_tool_value(model_result, for_model=False)
    status = 499 if cancelled else 422 if failed else 200
    return {
        "ok": not failed and not cancelled,
        "status": status,
        "state": "cancelled" if cancelled else "failed" if failed else "succeeded",
        "mode": default_mode,
        "confirmed": confirm,
        "preview_only_default": default_mode == "preview",
        "call_count": len(calls),
        "completed_count": len(results),
        "calls": results,
        "feedback": feedback,
        "elapsed_ms": int((_now() - started) * 1000),
        "execution_policy": {
            "known_tools_only": True,
            "allowed_tools": sorted(allowed) if allowed is not None else "catalog_available",
            "mutating_apply_requires_confirmation": True,
            "raw_tool_outputs_returned_to_model": False,
            "persistent_project_mutation": False,
        },
    }


class ToolExecutionJobManager:
    def __init__(self, ttl_seconds: int = TOOL_JOB_TTL_SECONDS):
        self.ttl_seconds = int(ttl_seconds)
        self.max_retained = TOOL_JOB_MAX_RETAINED
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._futures: dict[str, concurrent.futures.Future[Any]] = {}
        self._executor = BoundedExecutor(
            f"ai-tool-jobs-{id(self):x}",
            max_workers=TOOL_JOB_WORKERS,
            max_queue=TOOL_JOB_QUEUE,
        )
        self._admission_slots = threading.BoundedSemaphore(
            TOOL_JOB_WORKERS + TOOL_JOB_QUEUE
        )
        self._created = 0
        self._pruned = 0
        self._rejected = 0
        self._high_water_retained = 0
        self._high_water_active = 0

    def create_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.cleanup()
        if not self._admission_slots.acquire(blocking=False):
            with self._lock:
                self._rejected += 1
            raise AdmissionRejected(
                "AI tool execution queue is full",
                status=429,
                retry_after=2.0,
            )
        try:
            return self._create_job_admitted(payload)
        except Exception:
            self._admission_slots.release()
            raise

    def _create_job_admitted(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = payload if isinstance(payload, dict) else {}
        raw_profile = body.get("profile") if isinstance(body.get("profile"), dict) else {}
        profile = bridge_llm_settings.normalize_profile(raw_profile)
        api_key = str(body.get("api_key") or body.get("key") or body.get("credential_value") or "")
        job_id = "aitool_" + uuid.uuid4().hex[:16]
        now = _now()
        job = {
            "id": job_id,
            "type": "tool_execution_loop",
            "state": "queued",
            "created_at": _job_time(now),
            "started_at": "",
            "cancel_requested_at": "",
            "updated_at": _job_time(now),
            "finished_at": "",
            "profile": _redacted_profile(profile),
            "credential_supplied": bool(api_key),
            "request": {
                "prompt": _safe_string(body.get("prompt") or body.get("goal"), "", 1000),
                "mode": _safe_tool_mode(body.get("mode") or body.get("execution_mode"), "preview"),
                "tool_count": len(_safe_tool_calls(body.get("tool_calls") or body.get("calls") or body.get("tools"))),
                "feedback_mode": _safe_string(body.get("feedback_mode"), "off", 40),
            },
            "result": {},
            "error": "",
            "cancel_requested": False,
        }
        cancel_event = threading.Event()
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_events[job_id] = cancel_event
            self._created += 1
            self._high_water_retained = max(self._high_water_retained, len(self._jobs))
            active = sum(1 for item in self._jobs.values() if item.get("state") not in {"succeeded", "failed", "cancelled"})
            self._high_water_active = max(self._high_water_active, active)
        try:
            future = self._executor.submit(
                self._run_job,
                job_id,
                profile,
                copy.deepcopy(body),
                api_key,
                cancel_event,
                owner=f"ai-tool:{job_id}",
            )
        except AdmissionRejected:
            with self._lock:
                self._jobs.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
            raise
        with self._lock:
            self._futures[job_id] = future

        def release(_future: concurrent.futures.Future[Any]) -> None:
            with self._lock:
                self._futures.pop(job_id, None)
            self._admission_slots.release()

        future.add_done_callback(release)
        return self.get_job(job_id) or copy.deepcopy(job)

    def list_jobs(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        self.cleanup()
        with self._lock:
            jobs = [self._snapshot(job) for job in self._jobs.values()]
        jobs.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        start = max(0, int(offset))
        return jobs[start:start + max(1, min(int(limit), 500))]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            return self._snapshot(job) if job else None

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            if not job:
                return None
            event = self._cancel_events.get(job["id"])
            if event:
                event.set()
            job["cancel_requested"] = True
            future = self._futures.get(job["id"])
            if job.get("state") == "queued" and future is not None and future.cancel():
                now = _now()
                job["state"] = "cancelled"
                job["error"] = "cancelled before start"
                job["finished_at"] = _job_time(now)
                job["_finished_ts"] = now
                self._cancel_events.pop(job["id"], None)
            elif job.get("state") in {"queued", "running"}:
                job["state"] = "cancelling"
            job["updated_at"] = _job_time(_now())
            return self._snapshot(job)

    def cleanup(self) -> None:
        cutoff = _now() - max(0.0, float(self.ttl_seconds))
        with self._lock:
            terminal = [
                job_id
                for job_id, job in self._jobs.items()
                if job.get("state") in {"succeeded", "failed", "cancelled"}
            ]
            remove = [
                job_id for job_id in terminal
                if float(self._jobs[job_id].get("_finished_ts") or self._jobs[job_id].get("_updated_ts") or _now()) < cutoff
            ]
            remaining = [job_id for job_id in terminal if job_id not in set(remove)]
            remaining.sort(key=lambda item: float(self._jobs[item].get("_finished_ts") or 0.0))
            if len(remaining) > self.max_retained:
                remove.extend(remaining[:-self.max_retained])
            for job_id in remove:
                self._jobs.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
                future = self._futures.get(job_id)
                if future is None or future.done():
                    self._futures.pop(job_id, None)
            self._pruned += len(remove)

    def _snapshot(self, job: dict[str, Any] | None) -> dict[str, Any]:
        if not job:
            return {}
        public = {
            key: copy.deepcopy(value)
            for key, value in job.items()
            if not key.startswith("_")
        }
        public["terminal"] = public.get("state") in {"succeeded", "failed", "cancelled"}
        public["lifecycle"] = standardize_job_snapshot({
            "id": public.get("id"),
            "state": public.get("state"),
            "created_at": public.get("created_at"),
            "started_at": public.get("started_at"),
            "finished_at": public.get("finished_at"),
            "updated_at": public.get("updated_at"),
            "error": public.get("error"),
        })
        return public

    def _set_state(self, job_id: str, state: str, **updates: Any) -> None:
        now = _now()
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["state"] = state
            job["updated_at"] = _job_time(now)
            job["_updated_ts"] = now
            if state == "running" and not job.get("started_at"):
                job["started_at"] = _job_time(now)
            if state == "cancelling" and not job.get("cancel_requested_at"):
                job["cancel_requested_at"] = _job_time(now)
            for key, value in updates.items():
                job[key] = bounded_payload(
                    value,
                    max_bytes=128 * 1024 if key == "result" else 64 * 1024,
                )
            if state in {"succeeded", "failed", "cancelled"}:
                job["finished_at"] = _job_time(now)
                job["_finished_ts"] = now
                self._cancel_events.pop(job_id, None)
                self.cleanup()

    def _run_job(self, job_id: str, profile: dict[str, Any], body: dict[str, Any],
                 api_key: str, cancel_event: threading.Event) -> None:
        try:
            self._set_state(job_id, "running")
            result = execute_tool_loop(profile, body, api_key=api_key, cancel_event=cancel_event)
            if cancel_event.is_set() or result.get("state") == "cancelled":
                self._set_state(job_id, "cancelled", result=result, error="cancelled")
            elif result.get("ok"):
                self._set_state(job_id, "succeeded", result=result)
            else:
                self._set_state(job_id, "failed", result=result, error=str(result.get("error") or "tool loop failed"))
        except Exception as exc:
            self._set_state(job_id, "failed", error=_safe_string(exc, "tool loop failed", 1000))
        finally:
            with self._lock:
                self._cancel_events.pop(job_id, None)

    def metrics(self) -> dict[str, Any]:
        self.cleanup()
        with self._lock:
            active = sum(1 for job in self._jobs.values() if job.get("state") not in {"succeeded", "failed", "cancelled"})
            return {
                "retained": len(self._jobs),
                "active": active,
                "cancel_events": len(self._cancel_events),
                "futures": len(self._futures),
                "created": self._created,
                "pruned": self._pruned,
                "rejected": self._rejected,
                "high_water_retained": self._high_water_retained,
                "high_water_active": self._high_water_active,
                "ttl_seconds": self.ttl_seconds,
                "max_retained": self.max_retained,
                "executor": self._executor.metrics(),
            }

    def shutdown(self, timeout: float = 5.0) -> dict[str, Any]:
        self._executor.close_admission()
        with self._lock:
            rows = list(self._futures.items())
            for event in self._cancel_events.values():
                event.set()
        queued = 0
        for job_id, future in rows:
            if future.cancel():
                queued += 1
                self._set_state(job_id, "cancelled", error="application shutdown")
            else:
                with self._lock:
                    job = self._jobs.get(job_id)
                    if job and job.get("state") not in {"succeeded", "failed", "cancelled"}:
                        job["state"] = "cancelling"
                        job["cancel_requested"] = True
        self._executor.shutdown(wait=False, cancel_futures=True)
        deadline = time.monotonic() + max(0.1, float(timeout))
        while time.monotonic() < deadline:
            with self._lock:
                remaining = sum(1 for future in self._futures.values() if not future.done())
            if not remaining:
                break
            time.sleep(0.025)
        with self._lock:
            remaining = sum(1 for future in self._futures.values() if not future.done())
        return {"queued_canceled": queued, "remaining": remaining}


def _now() -> float:
    return time.time()


def _job_time(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _safe_role(value: Any) -> str:
    text = _safe_string(value, "", 80).lower().replace("-", "_")
    text = SUBAGENT_ROLE_ALIASES.get(text, text)
    return text if text in SUBAGENT_DEFINITIONS else ""


def _safe_subagents(raw: Any) -> list[str]:
    source = raw if isinstance(raw, list) else list(SUBAGENT_ROLES)
    out: list[str] = []
    for item in source[:MAX_SUBAGENTS]:
        role = _safe_role(item)
        if role and role not in out:
            out.append(role)
    return out or ["director"]


def _role_tool_permissions(role: str) -> list[str]:
    return sorted(SUBAGENT_TOOL_PERMISSIONS.get(role, set()))


def _role_context_sections(role: str) -> tuple[str, ...]:
    return SUBAGENT_CONTEXT_SECTIONS.get(role, SUBAGENT_CONTEXT_SECTIONS["critic"])


def _role_context_pack(role: str, context_pack: dict[str, Any] | None) -> dict[str, Any]:
    pack = context_pack if isinstance(context_pack, dict) else {}
    sections = pack.get("sections") if isinstance(pack.get("sections"), dict) else {}
    allowed_sections = _role_context_sections(role)
    scoped_sections = {
        section_id: copy.deepcopy(sections.get(section_id))
        for section_id in allowed_sections
        if section_id in sections
    }
    tool_section = scoped_sections.get("tools") if isinstance(scoped_sections.get("tools"), dict) else {}
    allowed_tools = set(_role_tool_permissions(role))
    if tool_section and isinstance(tool_section.get("tools"), list):
        tool_section = copy.deepcopy(tool_section)
        tool_section["tools"] = [
            item for item in tool_section.get("tools", [])
            if isinstance(item, dict) and str(item.get("name") or "") in allowed_tools
        ]
        tool_section["role_allowed_tools"] = sorted(allowed_tools)
        scoped_sections["tools"] = tool_section
    return {
        "schema": CONTEXT_PACK_SCHEMA,
        "version": CONTEXT_PACK_VERSION,
        "role": role,
        "section_order": list(scoped_sections),
        "sections": scoped_sections,
        "tool_permissions": sorted(allowed_tools),
        "context_window_tokens": pack.get("context_window_tokens", DEFAULT_AGENT_CONTEXT_WINDOW_TOKENS),
        "reserved_output_tokens": pack.get("reserved_output_tokens", DEFAULT_RESERVED_OUTPUT_TOKENS),
        "input_budget_tokens": pack.get("input_budget_tokens"),
        "target_tokens": pack.get("target_tokens"),
        "diagnostics": {
            "source_target_chars": pack.get("target_chars"),
            "estimated_chars": _json_chars(scoped_sections),
            "estimated_tokens": _estimate_tokens(scoped_sections),
            "token_estimation": "conservative_chars_div_3",
        },
    }


def _first_positive_int(values: list[Any], default: int = 0, hi: int = MAX_SUBAGENTS) -> int:
    for value in values:
        resolved = _safe_int(value, 0, 0, hi)
        if resolved > 0:
            return resolved
    return default


def _slot_count_from_status(status: dict[str, Any]) -> int:
    if not isinstance(status, dict):
        return 0
    capabilities = status.get("capabilities") if isinstance(status.get("capabilities"), dict) else {}
    slots = capabilities.get("slots") if isinstance(capabilities.get("slots"), dict) else {}
    top_slots = status.get("slots") if isinstance(status.get("slots"), dict) else {}
    raw_items = (
        slots.get("items")
        if isinstance(slots.get("items"), list)
        else slots.get("slots")
        if isinstance(slots.get("slots"), list)
        else top_slots.get("items")
        if isinstance(top_slots.get("items"), list)
        else top_slots.get("slots")
        if isinstance(top_slots.get("slots"), list)
        else []
    )
    return _first_positive_int([
        capabilities.get("total_slots"),
        capabilities.get("parallel_slots"),
        capabilities.get("parallel_sequences"),
        capabilities.get("sequences"),
        capabilities.get("max_concurrency"),
        slots.get("count"),
        slots.get("total"),
        top_slots.get("count"),
        top_slots.get("total"),
        len(raw_items) if raw_items else 0,
    ])


def _context_length_from_status(status: dict[str, Any]) -> int:
    if not isinstance(status, dict):
        return 0
    capabilities = status.get("capabilities") if isinstance(status.get("capabilities"), dict) else {}
    slots = capabilities.get("slots") if isinstance(capabilities.get("slots"), dict) else {}
    top_slots = status.get("slots") if isinstance(status.get("slots"), dict) else {}
    raw_items = (
        slots.get("items")
        if isinstance(slots.get("items"), list)
        else top_slots.get("items")
        if isinstance(top_slots.get("items"), list)
        else []
    )
    item_contexts = [
        item.get("n_ctx") or item.get("context_length") or item.get("per_slot_context_length")
        for item in raw_items
        if isinstance(item, dict)
    ]
    return _first_positive_int([
        capabilities.get("context_length"),
        capabilities.get("n_ctx"),
        capabilities.get("per_slot_context_length"),
        status.get("context_length"),
        *item_contexts,
    ], default=0, hi=10_000_000)


def _endpoint_concurrency_limit(profile: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    explicit = _safe_int(
        body.get("concurrency") or body.get("max_concurrency") or profile.get("max_concurrency"),
        4,
        1,
        MAX_SUBAGENTS,
    )
    status = body.get("endpoint_status") if isinstance(body.get("endpoint_status"), dict) else {}
    if not status and body.get("probe_endpoint_for_concurrency", False):
        probe_profile = bridge_llm_settings.normalize_profile(profile)
        probe_profile["status_timeout_seconds"] = _safe_float(
            body.get("context_probe_timeout_seconds"),
            1.5,
            0.5,
            5.0,
        )
        try:
            status = bridge_llm_providers.runtime_status(probe_profile)
        except Exception as exc:
            status = {
                "ok": False,
                "state": "error",
                "warnings": [f"endpoint concurrency probe failed: {_safe_string(exc, '', 300)}"],
            }
    slot_count = _slot_count_from_status(status)
    context_length = _context_length_from_status(status)
    derived = explicit
    reason = "profile_or_request"
    if slot_count > 0:
        derived = min(derived, slot_count)
        reason = "endpoint_slots"
    if context_length and context_length < 12000:
        derived = min(derived, 1)
        reason = "small_context"
    return max(1, min(MAX_SUBAGENTS, derived)), {
        "requested": explicit,
        "resolved": max(1, min(MAX_SUBAGENTS, derived)),
        "reason": reason,
        "slot_count": slot_count,
        "context_length": context_length,
        "endpoint_state": status.get("state", ""),
        "warnings": status.get("warnings") or [],
    }


def _merge_subagent_results(results: list[dict[str, Any]], requested_roles: list[str],
                            concurrency_policy: dict[str, Any]) -> dict[str, Any]:
    ordered: list[dict[str, Any]] = []
    by_role: dict[str, list[dict[str, Any]]] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        role = _safe_role(item.get("role")) or _safe_string(item.get("role"), "unknown", 80)
        by_role.setdefault(role, []).append(item)
    for role in requested_roles:
        ordered.extend(by_role.pop(role, []))
    for role in sorted(by_role):
        ordered.extend(by_role[role])

    warnings: list[str] = []
    validation_errors: list[str] = []
    accepted_roles: list[str] = []
    failed_roles: list[str] = []
    cancelled_roles: list[str] = []
    role_summaries: list[dict[str, Any]] = []
    for item in ordered:
        role = _safe_string(item.get("role"), "unknown", 80)
        state = _safe_string(item.get("state"), "unknown", 40)
        if state == "succeeded":
            accepted_roles.append(role)
        elif state == "cancelled":
            cancelled_roles.append(role)
            warnings.append(f"{role} cancelled")
        else:
            failed_roles.append(role)
            error = _safe_string(item.get("error"), "failed", 500)
            if item.get("recoverable", True):
                warnings.append(f"{role} failed recoverably: {error}")
            else:
                validation_errors.append(f"{role} failed: {error}")
        for warning in item.get("warnings") or []:
            text = _safe_string(warning, "", 500)
            if text:
                warnings.append(f"{role}: {text}")
        for error in item.get("validation_errors") or []:
            text = _safe_string(error, "", 500)
            if text:
                validation_errors.append(f"{role}: {text}")
        role_summaries.append({
            "role": role,
            "state": state,
            "content_preview": _safe_string(item.get("content"), "", 500),
            "elapsed_ms": item.get("elapsed_ms", 0),
            "tool_permissions": item.get("tool_permissions") or [],
            "context_sections": item.get("context_sections") or [],
        })
    if SUBAGENT_REQUIRED_CRITIC_ROLE not in accepted_roles:
        warnings.append("critic validator did not complete; merged output may need manual review")
    ok = bool(accepted_roles) and not validation_errors and not cancelled_roles
    return {
        "schema": "vme.ai.subagent_merge",
        "version": 1,
        "ok": ok,
        "requested_roles": requested_roles,
        "accepted_roles": accepted_roles,
        "failed_roles": failed_roles,
        "cancelled_roles": cancelled_roles,
        "recoverable": ok,
        "warnings": _append_unique_messages([], warnings),
        "validation_errors": _append_unique_messages([], validation_errors),
        "role_summaries": role_summaries,
        "critic_review": {
            "role_present": SUBAGENT_REQUIRED_CRITIC_ROLE in requested_roles,
            "role_completed": SUBAGENT_REQUIRED_CRITIC_ROLE in accepted_roles,
            "requires_human_review": bool(validation_errors or cancelled_roles or SUBAGENT_REQUIRED_CRITIC_ROLE not in accepted_roles),
        },
        "concurrency_policy": copy.deepcopy(concurrency_policy),
    }


def _safe_float(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _safe_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _fallback_failure_class(result: Any) -> tuple[str, bool]:
    """Classify a provider result for explicit cross-profile fallback."""
    payload = result if isinstance(result, dict) else {}
    status = _safe_int(payload.get("status"), 0, 0, 999)
    error = _safe_string(payload.get("error"), "", 1000).lower()
    if payload.get("failure_category") == "internal_exception":
        return "internal_exception", False
    if status == 499 or "cancelled" in error or "canceled" in error:
        return "cancelled", False
    if any(marker in error for marker in (
        "requires an api key",
        "missing api key",
        "unauthorized",
        "forbidden",
        "http 401",
        "http 403",
        "url rejected",
        "policy",
        "schema must be",
        "message or prompt is required",
    )):
        return "configuration_or_policy", False
    model_unavailable = any(marker in error for marker in (
        "model not found",
        "model is not loaded",
        "model not loaded",
        "unknown model",
        "no such model",
    )) or ("model" in error and "does not exist" in error)
    if model_unavailable:
        return "model_unavailable", True
    if status == 422:
        return "invalid_structured_output", False
    if status == 400 or "model is required" in error:
        return "invalid_configuration", False
    if any(marker in error for marker in (
        "http 408",
        "http 429",
        "rate limit",
        "too many requests",
        "capacity",
    )):
        return "temporary_capacity", True
    if any(marker in error for marker in (
        "timed out",
        "timeout",
        "connection refused",
        "actively refused",
        "network error",
        "temporarily unavailable",
        "service unavailable",
        "loading",
    )):
        return "temporarily_unavailable", True
    if status in {408, 429, 500, 502, 503, 504, 524}:
        return "provider_error", True
    return "non_retryable_provider_error", False


def _redacted_profile(profile: dict[str, Any]) -> dict[str, Any]:
    normalized = bridge_llm_settings.normalize_profile(profile)
    return {
        "provider": normalized["provider"],
        "base_url": bridge_llm_providers._redact_url(normalized["base_url"]),
        "model": normalized.get("model", ""),
        "allow_local_url": bool(normalized.get("allow_local_url")),
        "max_concurrency": int(normalized.get("max_concurrency") or 4),
        "timeout_seconds": int(normalized.get("timeout_seconds") or 120),
        "structured_output_mode": normalized.get("structured_output_mode", "auto"),
        "credential_ref": normalized.get("credential_ref", ""),
    }


def _provider_key(profile: dict[str, Any]) -> str:
    normalized = bridge_llm_settings.normalize_profile(profile)
    return f"{normalized['provider']}|{normalized['base_url']}"


def _project_thread_key(body: dict[str, Any], project: dict[str, Any]) -> str:
    explicit = _safe_string(
        body.get("project_key") or body.get("project_path") or body.get("path"), "", 1000
    )
    if explicit:
        return explicit
    metadata = project.get("metadata") if isinstance(project.get("metadata"), dict) else {}
    identity = {
        "id": project.get("id") or metadata.get("id"),
        "name": project.get("name") or metadata.get("name") or metadata.get("title"),
    }
    if any(identity.values()):
        return json.dumps(identity, ensure_ascii=False, sort_keys=True)
    return "anonymous-project"


def _agent_thread_scope(request: dict[str, Any], role: str) -> str:
    project_key = _safe_string(request.get("project_thread_key"), "anonymous-project", 1000)
    stable = uuid.uuid5(uuid.NAMESPACE_URL, project_key).hex
    safe_role = _safe_role(role) or "orchestrator"
    route_ids = request.get("route_thread_ids") if isinstance(request.get("route_thread_ids"), dict) else {}
    route_id = _safe_string(route_ids.get(role), "", 64)
    if route_id:
        return f"video-project:{stable}:{route_id}:{safe_role}"
    return f"video-project:{stable}:{safe_role}"


def _orchestrator_stage_for_role(role: str) -> str:
    safe_role = _safe_role(role)
    if safe_role == SUBAGENT_REQUIRED_CRITIC_ROLE:
        return "critic"
    if safe_role == "director":
        return "director"
    return "specialists"


def _routing_was_requested(body: dict[str, Any]) -> bool:
    return any(
        key in body
        for key in (
            "routing_preset_id",
            "routing",
            "routing_settings",
            "global_settings",
            "project_ai",
        )
    )


def _effective_profile_for_resolution(resolution: dict[str, Any]) -> dict[str, Any]:
    profiles = resolution.get("profiles") if isinstance(resolution.get("profiles"), list) else []
    if not profiles:
        raise ValueError("resolved AI route has no primary profile")
    profile = bridge_llm_settings.normalize_profile(profiles[0])
    route = resolution.get("route") if isinstance(resolution.get("route"), dict) else {}
    model_override = _safe_string(route.get("model_override"), "", 160)
    if model_override:
        profile["model"] = model_override
    return profile


def _route_thread_identity(entry: dict[str, Any]) -> str:
    profile = entry.get("profile") if isinstance(entry.get("profile"), dict) else {}
    route = entry.get("route") if isinstance(entry.get("route"), dict) else {}
    identity = {
        "profile_id": route.get("profile_id"),
        "provider": profile.get("provider"),
        "base_url": profile.get("base_url"),
        "model": profile.get("model"),
        "source": entry.get("source"),
        "routing_preset_id": entry.get("routing_preset_id"),
    }
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        json.dumps(identity, ensure_ascii=False, sort_keys=True),
    ).hex[:20]


def _prepare_orchestrator_routes(
    body: dict[str, Any],
    legacy_profile: dict[str, Any],
    subagents: list[str],
    project: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Resolve and snapshot all primary routes before a job worker starts."""
    if not _routing_was_requested(body):
        route = bridge_llm_settings.normalize_route_target({"profile_id": legacy_profile["id"]})
        entries: dict[str, dict[str, Any]] = {}
        for role in subagents:
            entries[role] = {
                "stage": _orchestrator_stage_for_role(role),
                "role": role,
                "source": "legacy_profile",
                "route": copy.deepcopy(route),
                "profile": copy.deepcopy(legacy_profile),
                "fallback_profiles": [],
                "routing_preset_id": "",
            }
        entries["synthesis"] = {
            "stage": "synthesis",
            "role": "",
            "source": "legacy_profile",
            "route": copy.deepcopy(route),
            "profile": copy.deepcopy(legacy_profile),
            "fallback_profiles": [],
            "routing_preset_id": "",
        }
        return entries, {
            "mode": "legacy_single_profile",
            "active_routing_preset_id": "",
        }

    raw_global = body.get("routing_settings")
    if not isinstance(raw_global, dict):
        raw_global = body.get("global_settings")
    if not isinstance(raw_global, dict):
        raw_global = bridge_llm_settings.read_global_settings()
    raw_global = copy.deepcopy(raw_global)
    requested_preset = _safe_string(body.get("routing_preset_id"), "", 80)
    if requested_preset:
        raw_global["version"] = bridge_llm_settings.ROUTING_SETTINGS_VERSION
        raw_global["active_routing_preset_id"] = requested_preset
    global_cfg = bridge_llm_settings.normalize_global_settings_v2(raw_global)
    validation_errors = bridge_llm_settings.validate_global_settings_v2(raw_global)
    if validation_errors:
        raise ValueError(f"AI routing settings are invalid: {validation_errors}")

    project_ai = body.get("project_ai") if isinstance(body.get("project_ai"), dict) else None
    if project_ai is None and isinstance(project.get("ai"), dict):
        project_ai = project.get("ai")
    project_ai = project_ai or {}
    project_errors = bridge_llm_settings.validate_project_ai_v2(project_ai, global_cfg)
    if project_errors:
        raise ValueError(f"Project AI routing is invalid: {project_errors}")
    request_routing = body.get("routing") if isinstance(body.get("routing"), dict) else None

    entries = {}
    route_requests = [
        (role, _orchestrator_stage_for_role(role), role)
        for role in subagents
    ]
    route_requests.append(("synthesis", "synthesis", ""))
    for key, stage, role in route_requests:
        request_override = (
            bridge_llm_settings.routing_override_for(request_routing, stage, role)
            if request_routing is not None
            else None
        )
        resolution = bridge_llm_settings.resolve_routing_target(
            global_cfg,
            project_ai,
            stage=stage,
            role=role,
            request_route=request_override,
        )
        if not resolution.get("ok"):
            raise ValueError(
                f"AI route for {stage}{':' + role if role else ''} is invalid: "
                f"{resolution.get('errors') or []}"
            )
        effective_profile = _effective_profile_for_resolution(resolution)
        resolved_profiles = resolution.get("profiles") if isinstance(resolution.get("profiles"), list) else []
        entries[key] = {
            "stage": stage,
            "role": role,
            "source": resolution.get("source") or "",
            "route": copy.deepcopy(resolution["route"]),
            "profile": effective_profile,
            "fallback_profiles": [
                bridge_llm_settings.normalize_profile(item)
                for item in resolved_profiles[1:]
            ],
            "routing_preset_id": global_cfg["active_routing_preset_id"],
        }
    return entries, {
        "mode": "routing_v2",
        "active_routing_preset_id": global_cfg["active_routing_preset_id"],
    }


def _public_orchestrator_routing(
    entries: dict[str, dict[str, Any]],
    metadata: dict[str, Any],
) -> dict[str, Any]:
    routes: dict[str, Any] = {}
    for key, entry in entries.items():
        route = entry.get("route") if isinstance(entry.get("route"), dict) else {}
        routes[key] = {
            "stage": entry.get("stage") or "",
            "role": entry.get("role") or "",
            "source": entry.get("source") or "",
            "profile": bridge_llm_settings.routing_profile_summary(entry.get("profile") or {}),
            "profile_id": route.get("profile_id") or "",
            "model_override": route.get("model_override") or "",
            "fallback_profile_ids": list(route.get("fallback_profile_ids") or []),
            "requirements": copy.deepcopy(route.get("requirements") or {}),
            "routing_preset_id": entry.get("routing_preset_id") or "",
        }
    return {
        "schema": "vme.ai.orchestrator_routing",
        "version": bridge_llm_settings.ROUTING_SETTINGS_VERSION,
        "mode": metadata.get("mode") or "legacy_single_profile",
        "active_routing_preset_id": metadata.get("active_routing_preset_id") or "",
        "routes": routes,
    }


def _route_context_body(body: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    scoped = copy.deepcopy(body)
    route = entry.get("route") if isinstance(entry.get("route"), dict) else {}
    requirements = route.get("requirements") if isinstance(route.get("requirements"), dict) else {}
    minimum = _safe_int(
        requirements.get("min_context_tokens"),
        0,
        0,
        MAX_AGENT_CONTEXT_WINDOW_TOKENS,
    )
    if minimum:
        current = _safe_int(
            scoped.get("context_window_tokens") or scoped.get("agent_context_window_tokens"),
            0,
            0,
            MAX_AGENT_CONTEXT_WINDOW_TOKENS,
        )
        scoped["context_window_tokens"] = max(current, minimum)
    return scoped


def _provider_limiter_key(provider_key: str, _cap: int) -> str:
    # One limiter per actual endpoint. Including cap in this key allowed two
    # jobs with different requested caps to bypass each other.
    return provider_key


class _SharedProviderLimiter:
    """Adaptive endpoint-wide gate using the strictest active job cap."""

    def __init__(self) -> None:
        self._condition = threading.Condition(threading.RLock())
        self._active = 0
        self._participants: dict[str, int] = {}
        self._caps: dict[str, int] = {}

    def acquire(self, job_id: str, cap: int, cancel_event: threading.Event | None) -> bool:
        safe_cap = max(1, int(cap))
        with self._condition:
            self._participants[job_id] = self._participants.get(job_id, 0) + 1
            self._caps[job_id] = min(safe_cap, self._caps.get(job_id, safe_cap))
            while self._active >= min(self._caps.values(), default=safe_cap):
                if cancel_event is not None and cancel_event.is_set():
                    self._remove_participant(job_id)
                    self._condition.notify_all()
                    return False
                self._condition.wait(timeout=0.2)
            self._active += 1
            return True

    def release(self, job_id: str) -> int:
        with self._condition:
            self._active = max(0, self._active - 1)
            self._remove_participant(job_id)
            active = self._active
            self._condition.notify_all()
            return active

    def active_count(self) -> int:
        with self._condition:
            return self._active

    def _remove_participant(self, job_id: str) -> None:
        remaining = self._participants.get(job_id, 0) - 1
        if remaining > 0:
            self._participants[job_id] = remaining
        else:
            self._participants.pop(job_id, None)
            self._caps.pop(job_id, None)


class OrchestratorJobManager:
    def __init__(self, ttl_seconds: int = JOB_TTL_SECONDS):
        self.ttl_seconds = int(ttl_seconds)
        self.max_retained = ORCHESTRATOR_JOB_MAX_RETAINED
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._futures: dict[str, concurrent.futures.Future[Any]] = {}
        self._provider_limiters: dict[str, _SharedProviderLimiter] = {}
        self._executor = BoundedExecutor(
            f"ai-orchestrator-jobs-{id(self):x}",
            max_workers=ORCHESTRATOR_JOB_WORKERS,
            max_queue=ORCHESTRATOR_JOB_QUEUE,
        )
        self._admission_slots = threading.BoundedSemaphore(
            ORCHESTRATOR_JOB_WORKERS + ORCHESTRATOR_JOB_QUEUE
        )
        self._created = 0
        self._pruned = 0
        self._rejected = 0
        self._high_water_retained = 0
        self._high_water_active = 0

    def create_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.cleanup()
        if not self._admission_slots.acquire(blocking=False):
            with self._lock:
                self._rejected += 1
            raise AdmissionRejected(
                "AI orchestrator queue is full",
                status=429,
                retry_after=2.0,
            )
        try:
            return self._create_job_admitted(payload)
        except Exception:
            self._admission_slots.release()
            raise

    def _create_job_admitted(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = payload if isinstance(payload, dict) else {}
        raw_profile = body.get("profile") if isinstance(body.get("profile"), dict) else {}
        profile = bridge_llm_settings.normalize_profile(raw_profile)
        prompt = _safe_string(body.get("prompt") or body.get("goal") or "", "", MAX_JOB_PROMPT_CHARS)
        subagents = _safe_subagents(body.get("subagents"))
        if bool(body.get("include_critic", True)) and SUBAGENT_REQUIRED_CRITIC_ROLE not in subagents:
            subagents = (subagents + [SUBAGENT_REQUIRED_CRITIC_ROLE])[:MAX_SUBAGENTS]
        project, project_errors = _project_from_request(body)
        route_entries, routing_metadata = _prepare_orchestrator_routes(
            body,
            profile,
            subagents,
            project,
        )
        api_key = str(body.get("api_key") or body.get("key") or body.get("credential_value") or "")
        if routing_metadata.get("mode") == "routing_v2" and api_key:
            raise ValueError(
                "request-level api_key is limited to legacy single-profile jobs; "
                "routed profiles must use their own credential_ref"
            )
        if routing_metadata.get("mode") == "legacy_single_profile":
            concurrency_limit, concurrency_policy = _endpoint_concurrency_limit(profile, body)
        else:
            concurrency_limit = _safe_int(
                body.get("concurrency") or body.get("max_concurrency"),
                4,
                1,
                MAX_SUBAGENTS,
            )
            concurrency_policy = {
                "requested": concurrency_limit,
                "resolved": concurrency_limit,
                "reason": "mixed_routes_job_limit",
            }
        raw_skill_ids = _skill_ids_from_request(body)
        if body.get("auto_suite_skills", True) is not False and any(
            role in subagents for role in ("tts_planner", "companion_generator")
        ) and "gpu_model_operator" not in raw_skill_ids:
            raw_skill_ids.append("gpu_model_operator")
        skill_pack = bridge_ai_skills.build_skill_prompt_pack(
            raw_skill_ids,
            max_chars=_safe_int(body.get("skill_prompt_budget_chars"), 16000, 1000, 64000),
        )
        if not skill_pack.get("ok"):
            errors = skill_pack.get("errors") or []
            raise ValueError(f"AI skill validation failed: {errors}")
        job_options = copy.deepcopy(body.get("options") if isinstance(body.get("options"), dict) else {})
        if routing_metadata.get("mode") == "routing_v2":
            # A legacy job-wide model override would defeat per-profile routing.
            job_options.pop("model", None)
        context_cache: dict[str, dict[str, Any]] = {}

        def context_for(entry: dict[str, Any]) -> dict[str, Any]:
            entry_profile = entry.get("profile") if isinstance(entry.get("profile"), dict) else profile
            scoped_body = _route_context_body(body, entry)
            cache_identity = {
                "provider_key": _provider_key(entry_profile),
                "model": entry_profile.get("model") or "",
                "context_window_tokens": scoped_body.get("context_window_tokens")
                    or scoped_body.get("agent_context_window_tokens")
                    or 0,
            }
            cache_key = json.dumps(cache_identity, ensure_ascii=False, sort_keys=True)
            if cache_key not in context_cache:
                context_cache[cache_key] = build_context_pack(
                    entry_profile,
                    scoped_body,
                    project,
                    project_errors,
                    skill_pack,
                )
            return context_cache[cache_key]

        agent_contexts = {
            role: _role_context_pack(role, context_for(route_entries[role]))
            for role in subagents
        }
        synthesis_context_pack = context_for(route_entries["synthesis"])
        context_pack = synthesis_context_pack
        route_thread_ids = (
            {
                key: _route_thread_identity(entry)
                for key, entry in route_entries.items()
            }
            if routing_metadata.get("mode") == "routing_v2"
            else {}
        )
        job_id = "aijob_" + uuid.uuid4().hex[:16]
        now = _now()
        request = {
            "prompt": prompt,
            "subagents": subagents,
            "agent_contexts": agent_contexts,
            "project": project,
            "project_errors": project_errors,
            "project_thread_key": _project_thread_key(body, project),
            "context_pack": context_pack,
            "synthesis_context_pack": synthesis_context_pack,
            "routes": route_entries,
            "route_thread_ids": route_thread_ids,
            "concurrency_limit": concurrency_limit,
            "concurrency_policy": concurrency_policy,
            "mock_fail_roles": [
                _safe_role(item)
                for item in (body.get("mock_fail_roles") if isinstance(body.get("mock_fail_roles"), list) else [])
                if _safe_role(item)
            ],
            "mock_nonrecoverable_roles": [
                _safe_role(item)
                for item in (body.get("mock_nonrecoverable_roles") if isinstance(body.get("mock_nonrecoverable_roles"), list) else [])
                if _safe_role(item)
            ],
            "skill_ids": skill_pack.get("selected_ids") or [],
            "skill_prompt": skill_pack.get("prompt") or "",
            "mock": bool(body.get("mock", False)),
            "mock_delay_seconds": _safe_float(body.get("mock_delay_seconds"), 0.05, 0.0, 30.0),
            "queue_delay_seconds": _safe_float(body.get("queue_delay_seconds"), 0.0, 0.0, 30.0),
            "fallback_max_candidates": _safe_int(
                body.get("fallback_max_candidates"),
                DEFAULT_ROUTE_CANDIDATE_LIMIT,
                1,
                MAX_ROUTE_CANDIDATE_LIMIT,
            ),
            "fallback_deadline_seconds": _safe_float(
                body.get("fallback_deadline_seconds"),
                DEFAULT_ROUTE_FALLBACK_DEADLINE_SECONDS,
                5.0,
                900.0,
            ),
            "options": job_options,
            "execute_read_tools": bool(body.get("execute_read_tools", True)),
            "execute_companion_actions": bool(body.get("execute_companion_actions", False)),
            "confirm_companion_actions": bool(body.get("confirm_companion_actions", False)),
        }
        public_routing = _public_orchestrator_routing(route_entries, routing_metadata)
        public_routing["fallback_policy"] = {
            "max_candidates": request["fallback_max_candidates"],
            "deadline_seconds": request["fallback_deadline_seconds"],
            "invalid_structured_output_fallback": False,
        }
        display_profile = route_entries.get(subagents[0], route_entries["synthesis"])["profile"]
        provider_keys = sorted({_provider_key(entry["profile"]) for entry in route_entries.values()})
        job = {
            "id": job_id,
            "state": "queued",
            "created_at": _job_time(now),
            "started_at": "",
            "cancel_requested_at": "",
            "updated_at": _job_time(now),
            "finished_at": "",
            "prompt": prompt[:1000],
            "profile": _redacted_profile(display_profile),
            "credential_supplied": bool(api_key),
            "routing": public_routing,
            "subagents": subagents,
            "skills": {
                "selected_ids": skill_pack.get("selected_ids") or [],
                "aliases": skill_pack.get("aliases") or [],
                "prompt_chars": skill_pack.get("prompt_chars") or 0,
            },
            "agent_contexts": {
                role: {
                    "sections": agent_contexts[role].get("section_order") or [],
                    "tool_permissions": agent_contexts[role].get("tool_permissions") or [],
                    "estimated_chars": (agent_contexts[role].get("diagnostics") or {}).get("estimated_chars", 0),
                    "estimated_tokens": (agent_contexts[role].get("diagnostics") or {}).get("estimated_tokens", 0),
                    "context_window_tokens": agent_contexts[role].get("context_window_tokens", DEFAULT_AGENT_CONTEXT_WINDOW_TOKENS),
                    "reserved_output_tokens": agent_contexts[role].get("reserved_output_tokens", DEFAULT_RESERVED_OUTPUT_TOKENS),
                }
                for role in subagents
            },
            "results": [],
            "merged": {},
            "error": "",
            "cancel_requested": False,
            "metrics": {
                "subagent_total": len(subagents),
                "subagent_completed": 0,
                "max_observed_provider_concurrency": 0,
                "provider_key": provider_keys[0] if len(provider_keys) == 1 else "mixed",
                "provider_keys": provider_keys,
                "concurrency_limit": concurrency_limit,
                "concurrency_policy": concurrency_policy,
                "recursive_spawn_allowed": False,
                "route_candidate_attempts": 0,
                "fallback_activations": 0,
                "agent_context_window_tokens": context_pack.get("context_window_tokens", DEFAULT_AGENT_CONTEXT_WINDOW_TOKENS),
                "agent_reserved_output_tokens": context_pack.get("reserved_output_tokens", DEFAULT_RESERVED_OUTPUT_TOKENS),
                "synthesis_context_window_tokens": SYNTHESIS_CONTEXT_WINDOW_TOKENS,
            },
        }
        cancel_event = threading.Event()
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_events[job_id] = cancel_event
            self._created += 1
            self._high_water_retained = max(self._high_water_retained, len(self._jobs))
            active = sum(1 for item in self._jobs.values() if item.get("state") not in {"succeeded", "failed", "cancelled"})
            self._high_water_active = max(self._high_water_active, active)
        try:
            future = self._executor.submit(
                self._run_job,
                job_id,
                profile,
                request,
                api_key,
                cancel_event,
                owner=f"ai-orchestrator:{job_id}",
            )
        except AdmissionRejected:
            with self._lock:
                self._jobs.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
            raise
        with self._lock:
            self._futures[job_id] = future

        def release(_future: concurrent.futures.Future[Any]) -> None:
            with self._lock:
                self._futures.pop(job_id, None)
            self._admission_slots.release()

        future.add_done_callback(release)
        return self.get_job(job_id) or copy.deepcopy(job)

    def list_jobs(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        self.cleanup()
        with self._lock:
            jobs = [self._snapshot(job) for job in self._jobs.values()]
        jobs.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        start = max(0, int(offset))
        return jobs[start:start + max(1, min(int(limit), 500))]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            return self._snapshot(job) if job else None

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            if not job:
                return None
            event = self._cancel_events.get(job["id"])
            if event:
                event.set()
            job["cancel_requested"] = True
            future = self._futures.get(job["id"])
            if job.get("state") == "queued" and future is not None and future.cancel():
                now = _now()
                job["state"] = "cancelled"
                job["error"] = "cancelled before start"
                job["finished_at"] = _job_time(now)
                job["_finished_ts"] = now
                self._cancel_events.pop(job["id"], None)
            elif job.get("state") in {"queued", "running"}:
                job["state"] = "cancelling"
            job["updated_at"] = _job_time(_now())
            return self._snapshot(job)

    def cleanup(self) -> None:
        ttl = max(0.0, float(self.ttl_seconds))
        cutoff = _now() - ttl
        with self._lock:
            remove: list[str] = []
            for job_id, job in self._jobs.items():
                if job.get("state") not in {"succeeded", "failed", "cancelled"}:
                    continue
                finished_raw = job.get("_finished_ts") or job.get("_updated_ts") or _now()
                if float(finished_raw) < cutoff:
                    remove.append(job_id)
            remaining = [
                job_id for job_id, job in self._jobs.items()
                if job.get("state") in {"succeeded", "failed", "cancelled"}
                and job_id not in set(remove)
            ]
            remaining.sort(key=lambda item: float(self._jobs[item].get("_finished_ts") or 0.0))
            if len(remaining) > self.max_retained:
                remove.extend(remaining[:-self.max_retained])
            for job_id in remove:
                self._jobs.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
                future = self._futures.get(job_id)
                if future is None or future.done():
                    self._futures.pop(job_id, None)
            self._pruned += len(remove)

    def _snapshot(self, job: dict[str, Any] | None) -> dict[str, Any]:
        if not job:
            return {}
        public = {
            key: copy.deepcopy(value)
            for key, value in job.items()
            if not key.startswith("_")
        }
        public["terminal"] = public.get("state") in {"succeeded", "failed", "cancelled"}
        public["lifecycle"] = standardize_job_snapshot({
            "id": public.get("id"),
            "state": public.get("state"),
            "created_at": public.get("created_at"),
            "started_at": public.get("started_at"),
            "finished_at": public.get("finished_at"),
            "updated_at": public.get("updated_at"),
            "error": public.get("error"),
        })
        return public

    def _set_state(self, job_id: str, state: str, **updates: Any) -> None:
        now = _now()
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["state"] = state
            job["updated_at"] = _job_time(now)
            job["_updated_ts"] = now
            if state == "running" and not job.get("started_at"):
                job["started_at"] = _job_time(now)
            if state == "cancelling" and not job.get("cancel_requested_at"):
                job["cancel_requested_at"] = _job_time(now)
            for key, value in updates.items():
                # A terminal orchestration row remains useful for diagnosis,
                # but must not become a second retained context graph.
                job[key] = bounded_payload(
                    value,
                    max_bytes=(
                        128 * 1024 if key == "merged"
                        else 64 * 1024 if key == "results"
                        else 32 * 1024
                    ),
                )
            if state in {"succeeded", "failed", "cancelled"}:
                job["finished_at"] = _job_time(now)
                job["_finished_ts"] = now
                self._cancel_events.pop(job_id, None)
                self.cleanup()

    def _append_result(self, job_id: str, result: dict[str, Any]) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["results"].append(copy.deepcopy(result))
            job["metrics"]["subagent_completed"] = len(job["results"])
            job["updated_at"] = _job_time(_now())

    def _provider_limiter(self, key: str) -> _SharedProviderLimiter:
        with self._lock:
            existing = self._provider_limiters.get(key)
            if existing is None:
                existing = _SharedProviderLimiter()
                self._provider_limiters[key] = existing
            return existing

    def _enter_provider(self, job_id: str, provider_key: str, cap: int,
                        cancel_event: threading.Event | None = None) -> tuple[_SharedProviderLimiter | None, str]:
        limiter_key = _provider_limiter_key(provider_key, cap)
        limiter = self._provider_limiter(limiter_key)
        if not limiter.acquire(job_id, cap, cancel_event):
            return None, limiter_key
        active = limiter.active_count()
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                metrics = job.setdefault("metrics", {})
                metrics["max_observed_provider_concurrency"] = max(
                    int(metrics.get("max_observed_provider_concurrency") or 0),
                    active,
                )
        return limiter, limiter_key

    def _exit_provider(self, _key: str, limiter: _SharedProviderLimiter, job_id: str) -> None:
        limiter.release(job_id)

    def _structured_route_completion(
        self,
        job_id: str,
        route_entry: dict[str, Any],
        request: dict[str, Any],
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        options: dict[str, Any],
        api_key: str,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        """Call one primary/fallback chain with one bounded attempt per profile."""
        primary = bridge_llm_settings.normalize_profile(route_entry.get("profile"))
        fallbacks = [
            bridge_llm_settings.normalize_profile(item)
            for item in (
                route_entry.get("fallback_profiles")
                if isinstance(route_entry.get("fallback_profiles"), list)
                else []
            )
        ]
        candidates = [primary, *fallbacks]
        route = route_entry.get("route") if isinstance(route_entry.get("route"), dict) else {}
        configured_ids = [
            route.get("profile_id") or primary.get("id") or "",
            *list(route.get("fallback_profile_ids") or []),
        ]
        max_candidates = min(
            len(candidates),
            _safe_int(
                request.get("fallback_max_candidates"),
                DEFAULT_ROUTE_CANDIDATE_LIMIT,
                1,
                MAX_ROUTE_CANDIDATE_LIMIT,
            ),
        )
        deadline_seconds = _safe_float(
            request.get("fallback_deadline_seconds"),
            DEFAULT_ROUTE_FALLBACK_DEADLINE_SECONDS,
            5.0,
            900.0,
        )
        started_chain = _now()
        candidate_attempts: list[dict[str, Any]] = []
        last_result: dict[str, Any] = {
            "ok": False,
            "status": 502,
            "error": "no route candidate was attempted",
        }
        stopped_reason = "candidates_exhausted"

        for index, candidate in enumerate(candidates[:max_candidates]):
            profile_id = _safe_string(
                configured_ids[index] if index < len(configured_ids) else candidate.get("id"),
                candidate.get("id") or "",
                80,
            )
            if cancel_event.is_set():
                last_result = {"ok": False, "status": 499, "error": "cancelled"}
                stopped_reason = "cancelled"
                break
            if index > 0 and _now() - started_chain >= deadline_seconds:
                stopped_reason = "fallback_deadline_reached"
                break

            candidate_options = copy.deepcopy(options)
            call_candidate = copy.deepcopy(candidate)
            remaining_deadline = max(1.0, deadline_seconds - (_now() - started_chain))
            call_candidate["timeout_seconds"] = min(
                _safe_float(candidate.get("timeout_seconds"), remaining_deadline, 1.0, 3600.0),
                remaining_deadline,
            )
            if str(call_candidate.get("provider") or "") == "codex_sdk":
                candidate_options["_cancel_event"] = cancel_event
            if index > 0 and candidate_options.get("thread_scope"):
                fallback_identity = uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    json.dumps({
                        "profile_id": profile_id,
                        "provider": candidate.get("provider"),
                        "base_url": candidate.get("base_url"),
                        "model": candidate.get("model"),
                    }, ensure_ascii=False, sort_keys=True),
                ).hex[:16]
                candidate_options["thread_scope"] = (
                    f"{candidate_options['thread_scope']}:fallback-{fallback_identity}"
                )
            cap = min(
                _safe_int(request.get("concurrency_limit"), 1, 1, MAX_SUBAGENTS),
                _safe_int(candidate.get("max_concurrency"), 1, 1, MAX_SUBAGENTS),
            )
            limiter, limiter_key = self._enter_provider(
                job_id,
                _provider_key(candidate),
                cap,
                cancel_event,
            )
            if limiter is None:
                last_result = {
                    "ok": False,
                    "status": 499,
                    "error": "cancelled while waiting for provider capacity",
                }
                stopped_reason = "cancelled"
                break
            attempt_started = _now()
            try:
                try:
                    raw_result = bridge_llm_providers.structured_completion(
                        call_candidate,
                        messages,
                        schema=schema,
                        options=candidate_options,
                        api_key=api_key if index == 0 else "",
                    )
                    last_result = raw_result if isinstance(raw_result, dict) else {
                        "ok": False,
                        "status": 502,
                        "error": "provider returned a non-object result",
                        "failure_category": "internal_exception",
                    }
                except Exception as exc:
                    last_result = {
                        "ok": False,
                        "status": 500,
                        "error": bridge_llm_providers._redact_text(exc, [api_key]),
                        "failure_category": "internal_exception",
                    }
            finally:
                self._exit_provider(limiter_key, limiter, job_id)

            if last_result.get("error"):
                last_result = copy.deepcopy(last_result)
                last_result["error"] = bridge_llm_providers._redact_text(
                    last_result.get("error"),
                    [api_key],
                )
            category, eligible = _fallback_failure_class(last_result)
            candidate_attempts.append({
                "profile_id": profile_id,
                "provider": candidate.get("provider") or "",
                "model": last_result.get("model") or candidate.get("model") or "",
                "candidate": "primary" if index == 0 else "fallback",
                "ok": bool(last_result.get("ok")),
                "status": _safe_int(last_result.get("status"), 200 if last_result.get("ok") else 0, 0, 999),
                "failure_category": "" if last_result.get("ok") else category,
                "fallback_eligible": False if last_result.get("ok") else eligible,
                "elapsed_ms": int(max(0.0, _now() - attempt_started) * 1000),
                "error": "" if last_result.get("ok") else _safe_string(last_result.get("error"), "provider call failed", 500),
            })
            with self._lock:
                job = self._jobs.get(job_id)
                if job:
                    metrics = job.setdefault("metrics", {})
                    metrics["route_candidate_attempts"] = int(metrics.get("route_candidate_attempts") or 0) + 1
                    if index > 0:
                        metrics["fallback_activations"] = int(metrics.get("fallback_activations") or 0) + 1

            if cancel_event.is_set():
                last_result = {"ok": False, "status": 499, "error": "cancelled"}
                stopped_reason = "cancelled"
                break
            if last_result.get("ok"):
                stopped_reason = "succeeded"
                break
            if not eligible:
                stopped_reason = category
                break
        else:
            if len(candidates) > max_candidates:
                stopped_reason = "candidate_budget_reached"

        actual_attempt = candidate_attempts[-1] if candidate_attempts else {}
        result = copy.deepcopy(last_result)
        result["routing_execution"] = {
            "requested_profile_id": route.get("profile_id") or primary.get("id") or "",
            "actual_profile_id": actual_attempt.get("profile_id") or "",
            "actual_provider": actual_attempt.get("provider") or "",
            "actual_model": actual_attempt.get("model") or "",
            "fallback_used": actual_attempt.get("candidate") == "fallback" and bool(result.get("ok")),
            "stopped_reason": stopped_reason,
            "candidate_limit": max_candidates,
            "deadline_seconds": deadline_seconds,
            "attempts": candidate_attempts,
        }
        return result

    def _execute_proposed_tools(self, results: list[dict[str, Any]], request: dict[str, Any],
                                cancel_event: threading.Event) -> list[dict[str, Any]]:
        if not request.get("execute_read_tools", True):
            return []
        out: list[dict[str, Any]] = []
        allow_actions = bool(request.get("execute_companion_actions"))
        confirm_actions = bool(request.get("confirm_companion_actions"))
        for result in results:
            if result.get("state") != "succeeded":
                continue
            role = _safe_role(result.get("role"))
            allowed = set(_role_tool_permissions(role))
            for index, call in enumerate(_safe_tool_calls(result.get("tool_calls"))[:6]):
                if cancel_event.is_set():
                    return out
                tool_name = _safe_string(call.get("tool"), "", 160)
                detail = bridge_orchestrator_tools.tool_detail(tool_name)
                tool = detail.get("tool") if isinstance(detail.get("tool"), dict) else {}
                mutability = str(tool.get("mutability") or "read_only")
                if mutability not in {"read", "preview", "plan", "diagnostic"} and not allow_actions:
                    out.append({
                        "call_id": f"{role}_{index + 1}",
                        "tool": tool_name,
                        "state": "skipped",
                        "mode": "preview",
                        "errors": ["companion action execution is disabled for this orchestrator job"],
                    })
                    continue
                normalized_call = copy.deepcopy(call)
                normalized_call["call_id"] = f"{role}_{index + 1}"
                normalized_call["mode"] = "apply" if mutability == "external_action" else "preview"
                executed = _execute_tool_call(
                    normalized_call,
                    default_mode="preview",
                    confirm=confirm_actions,
                    allowed=allowed,
                    cancel_event=cancel_event,
                )
                executed["requested_by_role"] = role
                out.append(executed)
        return out

    def _synthesize_plan(self, job_id: str, route_entry: dict[str, Any], request: dict[str, Any],
                         results: list[dict[str, Any]], tool_results: list[dict[str, Any]],
                         api_key: str, cancel_event: threading.Event) -> dict[str, Any]:
        profile = bridge_llm_settings.normalize_profile(route_entry.get("profile"))
        route = route_entry.get("route") if isinstance(route_entry.get("route"), dict) else {}
        routing_result = {
            "source": route_entry.get("source") or "",
            "profile_id": route.get("profile_id") or profile.get("id") or "",
            "provider": profile.get("provider") or "",
            "model": profile.get("model") or "",
        }
        compact_results = [
            {
                "role": item.get("role"),
                "state": item.get("state"),
                "summary": _safe_string(item.get("content"), "", 3000),
                "analysis": _sanitize_tool_value(item.get("analysis") or {}, for_model=True),
                "warnings": (item.get("warnings") or [])[:8],
                "error": _safe_string(item.get("error"), "", 500),
            }
            for item in results
        ]
        material = {
            "request": _safe_string(request.get("prompt"), "", MAX_JOB_PROMPT_CHARS),
            "project": summarize_project(request.get("project") if isinstance(request.get("project"), dict) else {}, clip_limit=24),
            "specialists_and_critic": compact_results,
            "tool_results": [_tool_result_for_model(item) for item in tool_results[:18]],
        }
        material_json = json.dumps(material, ensure_ascii=False, sort_keys=True)
        provider = bridge_llm_settings.normalize_profile(profile).get("provider", "")
        base_overhead = CODEX_SDK_BASE_INPUT_TOKENS if provider == "codex_sdk" else 900
        input_estimate = _estimate_tokens(material_json) + _estimate_tokens(VIDEO_BUILD_PLAN_JSON_SCHEMA) + base_overhead
        if provider == "codex_sdk":
            window = (
                CODEX_SYNTHESIS_MAX_CONTEXT_WINDOW_TOKENS
                if input_estimate + DEFAULT_RESERVED_OUTPUT_TOKENS > SYNTHESIS_CONTEXT_WINDOW_TOKENS
                else SYNTHESIS_CONTEXT_WINDOW_TOKENS
            )
        else:
            window = (
                SYNTHESIS_CONTEXT_WINDOW_TOKENS
                if input_estimate + DEFAULT_RESERVED_OUTPUT_TOKENS > DEFAULT_AGENT_CONTEXT_WINDOW_TOKENS
                else DEFAULT_AGENT_CONTEXT_WINDOW_TOKENS
            )
        synthesis_context_pack = (
            request.get("synthesis_context_pack")
            if isinstance(request.get("synthesis_context_pack"), dict)
            else request.get("context_pack")
            if isinstance(request.get("context_pack"), dict)
            else {}
        )
        configured_window = _safe_int(
            synthesis_context_pack.get("context_window_tokens"),
            window,
            8_192,
            MAX_AGENT_CONTEXT_WINDOW_TOKENS,
        )
        window = max(window, configured_window)
        options = copy.deepcopy(request.get("options") if isinstance(request.get("options"), dict) else {})
        options.update(
            route.get("options_override")
            if isinstance(route.get("options_override"), dict)
            else {}
        )
        default_max_tokens = min(8_192, max(DEFAULT_RESERVED_OUTPUT_TOKENS, window // 4))
        options["max_tokens"] = _safe_int(
            options.get("max_tokens"),
            default_max_tokens,
            1_024,
            8_192,
        )
        options["context_window_tokens"] = window
        options["thread_scope"] = _agent_thread_scope(request, "synthesis")
        response = self._structured_route_completion(
            job_id,
            route_entry,
            request,
            [
                {
                    "role": "system",
                    "content": (
                        "You are the final Video Maker Editor orchestrator. Synthesize the specialist, "
                        "tool, and critic evidence into one executable VideoBuildPlan. Never claim an "
                        "asset was generated unless a tool result proves it. Preserve confirmation and "
                        "missing-asset warnings."
                    ),
                },
                {"role": "user", "content": material_json},
            ],
            VIDEO_BUILD_PLAN_JSON_SCHEMA,
            options,
            api_key,
            cancel_event,
        )
        execution = response.get("routing_execution") if isinstance(response.get("routing_execution"), dict) else {}
        if execution:
            routing_result.update({
                "actual_profile_id": execution.get("actual_profile_id") or "",
                "actual_provider": execution.get("actual_provider") or "",
                "actual_model": execution.get("actual_model") or "",
                "fallback_used": bool(execution.get("fallback_used")),
                "stopped_reason": execution.get("stopped_reason") or "",
                "attempts": copy.deepcopy(execution.get("attempts") or []),
            })
        if not response.get("ok"):
            return {
                "ok": False,
                "error": _safe_string(response.get("error"), "plan synthesis failed", 1000),
                "attempts": response.get("attempts") or [],
                "context_window_tokens": window,
                "input_tokens_estimate": input_estimate,
                "routing": routing_result,
            }
        context_pack = synthesis_context_pack
        context = copy.deepcopy(context_pack.get("sections") or {})
        plan, validation_errors = _finalize_and_validate_plan(
            response.get("json") if isinstance(response.get("json"), dict) else {},
            request.get("project") if isinstance(request.get("project"), dict) else {},
            context,
            _safe_string(request.get("prompt"), "", MAX_JOB_PROMPT_CHARS),
        )
        return {
            "ok": not validation_errors,
            "plan": plan,
            "validation_errors": validation_errors,
            "usage": response.get("usage") or {},
            "context_window_tokens": window,
            "input_tokens_estimate": input_estimate,
            "escalated_to_32k": window >= SYNTHESIS_CONTEXT_WINDOW_TOKENS,
            "escalated_to_64k": window >= CODEX_SYNTHESIS_MAX_CONTEXT_WINDOW_TOKENS,
            "routing": {
                "source": route_entry.get("source") or "",
                "profile_id": route.get("profile_id") or "",
                "provider": profile.get("provider") or "",
                "model": profile.get("model") or "",
            },
        }

    def _run_job(self, job_id: str, profile: dict[str, Any], request: dict[str, Any],
                 api_key: str, cancel_event: threading.Event) -> None:
        try:
            queue_delay = float(request.get("queue_delay_seconds") or 0.0)
            if queue_delay > 0 and cancel_event.wait(queue_delay):
                self._set_state(job_id, "cancelled", error="cancelled before start")
                return
            if cancel_event.is_set():
                self._set_state(job_id, "cancelled", error="cancelled before start")
                return
            self._set_state(job_id, "running")
            subagents = list(request.get("subagents") or ["director"])
            specialists = [role for role in subagents if role != SUBAGENT_REQUIRED_CRITIC_ROLE]
            route_entries = request.get("routes") if isinstance(request.get("routes"), dict) else {}
            concurrency_limit = _safe_int(request.get("concurrency_limit"), 1, 1, MAX_SUBAGENTS)
            max_workers = min(max(1, len(specialists)), concurrency_limit, MAX_SUBAGENTS)
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = {
                    pool.submit(
                        self._run_subagent,
                        job_id,
                        role,
                        route_entries.get(role) if isinstance(route_entries.get(role), dict) else {
                            "profile": profile,
                            "route": bridge_llm_settings.normalize_route_target({"profile_id": profile.get("id")}),
                            "source": "legacy_profile",
                        },
                        request,
                        api_key,
                        cancel_event,
                    ): role
                    for role in specialists
                }
                cancel_dispatched = False
                for future in concurrent.futures.as_completed(futures):
                    role = futures.get(future, "unknown")
                    try:
                        result = future.result()
                    except concurrent.futures.CancelledError:
                        role_contexts = request.get("agent_contexts") if isinstance(request.get("agent_contexts"), dict) else {}
                        role_context = role_contexts.get(role) if isinstance(role_contexts.get(role), dict) else {}
                        result = {
                            "role": role,
                            "state": "cancelled",
                            "content": "",
                            "error": "cancelled before start",
                            "tool_permissions": role_context.get("tool_permissions") or _role_tool_permissions(role),
                            "context_sections": role_context.get("section_order") or [],
                        }
                    except Exception as exc:
                        role_contexts = request.get("agent_contexts") if isinstance(request.get("agent_contexts"), dict) else {}
                        role_context = role_contexts.get(role) if isinstance(role_contexts.get(role), dict) else {}
                        result = {
                            "role": role,
                            "state": "failed",
                            "content": "",
                            "error": _safe_string(exc, "subagent failed", 1000),
                            "recoverable": role != SUBAGENT_REQUIRED_CRITIC_ROLE,
                            "tool_permissions": role_context.get("tool_permissions") or _role_tool_permissions(role),
                            "context_sections": role_context.get("section_order") or [],
                        }
                    self._append_result(job_id, result)
                    if cancel_event.is_set() and not cancel_dispatched:
                        for pending in futures:
                            if pending is not future:
                                pending.cancel()
                        cancel_dispatched = True
            snapshot = self.get_job(job_id) or {}
            results = snapshot.get("results") or []
            tool_results = self._execute_proposed_tools(results, request, cancel_event)
            if SUBAGENT_REQUIRED_CRITIC_ROLE in subagents and not cancel_event.is_set():
                critic_request = copy.deepcopy(request)
                role_contexts = critic_request.get("agent_contexts") if isinstance(critic_request.get("agent_contexts"), dict) else {}
                critic_context = copy.deepcopy(role_contexts.get(SUBAGENT_REQUIRED_CRITIC_ROLE) or {})
                critic_context["prior_stage"] = {
                    "specialist_summaries": [
                        {"role": item.get("role"), "state": item.get("state"), "content": _safe_string(item.get("content"), "", 2400)}
                        for item in results
                    ],
                    "tool_results": [_tool_result_for_model(item) for item in tool_results[:18]],
                }
                role_contexts[SUBAGENT_REQUIRED_CRITIC_ROLE] = critic_context
                critic_request["agent_contexts"] = role_contexts
                critic_result = self._run_subagent(
                    job_id,
                    SUBAGENT_REQUIRED_CRITIC_ROLE,
                    route_entries.get(SUBAGENT_REQUIRED_CRITIC_ROLE)
                    if isinstance(route_entries.get(SUBAGENT_REQUIRED_CRITIC_ROLE), dict)
                    else {
                        "profile": profile,
                        "route": bridge_llm_settings.normalize_route_target({"profile_id": profile.get("id")}),
                        "source": "legacy_profile",
                    },
                    critic_request,
                    api_key,
                    cancel_event,
                )
                self._append_result(job_id, critic_result)
                results = (self.get_job(job_id) or {}).get("results") or []
            merged = _merge_subagent_results(
                results,
                subagents,
                request.get("concurrency_policy") if isinstance(request.get("concurrency_policy"), dict) else {},
            )
            merged["stages"] = {
                "specialists": {"roles": specialists, "parallel": True},
                "tools": {"executed": len(tool_results), "results": tool_results},
                "critic": {"sequential": True, "completed": SUBAGENT_REQUIRED_CRITIC_ROLE in merged.get("accepted_roles", [])},
                "synthesis": {"sequential": True, "completed": False},
            }
            if request.get("mock"):
                merged["stages"]["synthesis"] = {"sequential": True, "completed": True, "mock": True}
            elif not cancel_event.is_set() and merged.get("ok"):
                synthesis = self._synthesize_plan(
                    job_id,
                    route_entries.get("synthesis")
                    if isinstance(route_entries.get("synthesis"), dict)
                    else {
                        "profile": profile,
                        "route": bridge_llm_settings.normalize_route_target({"profile_id": profile.get("id")}),
                        "source": "legacy_profile",
                    },
                    request,
                    results,
                    tool_results,
                    api_key,
                    cancel_event,
                )
                merged["synthesis"] = synthesis
                merged["stages"]["synthesis"] = {
                    "sequential": True,
                    "completed": bool(synthesis.get("ok")),
                    "context_window_tokens": synthesis.get("context_window_tokens"),
                    "input_tokens_estimate": synthesis.get("input_tokens_estimate"),
                    "escalated_to_32k": bool(synthesis.get("escalated_to_32k")),
                    "escalated_to_64k": bool(synthesis.get("escalated_to_64k")),
                }
                if synthesis.get("ok"):
                    merged["video_build_plan"] = synthesis.get("plan")
                else:
                    merged["ok"] = False
                    merged["recoverable"] = False
                    merged["validation_errors"] = _append_unique_messages(
                        merged.get("validation_errors") or [],
                        synthesis.get("validation_errors") or [synthesis.get("error") or "plan synthesis failed"],
                    )
            if cancel_event.is_set() or any(item.get("state") == "cancelled" for item in results):
                self._set_state(job_id, "cancelled", error="cancelled", merged=merged)
            elif not merged.get("ok") and not merged.get("recoverable"):
                self._set_state(job_id, "failed", error="one or more subagents failed", merged=merged)
            else:
                self._set_state(job_id, "succeeded", merged=merged)
        except Exception as exc:
            self._set_state(job_id, "failed", error=_safe_string(exc, "job failed", 1000))
        finally:
            with self._lock:
                self._cancel_events.pop(job_id, None)

    def metrics(self) -> dict[str, Any]:
        self.cleanup()
        with self._lock:
            active = sum(1 for job in self._jobs.values() if job.get("state") not in {"succeeded", "failed", "cancelled"})
            return {
                "retained": len(self._jobs),
                "active": active,
                "cancel_events": len(self._cancel_events),
                "futures": len(self._futures),
                "created": self._created,
                "pruned": self._pruned,
                "rejected": self._rejected,
                "high_water_retained": self._high_water_retained,
                "high_water_active": self._high_water_active,
                "ttl_seconds": self.ttl_seconds,
                "max_retained": self.max_retained,
                "executor": self._executor.metrics(),
            }

    def shutdown(self, timeout: float = 5.0) -> dict[str, Any]:
        self._executor.close_admission()
        with self._lock:
            rows = list(self._futures.items())
            for event in self._cancel_events.values():
                event.set()
        queued = 0
        for job_id, future in rows:
            if future.cancel():
                queued += 1
                self._set_state(job_id, "cancelled", error="application shutdown")
            else:
                with self._lock:
                    job = self._jobs.get(job_id)
                    if job and job.get("state") not in {"succeeded", "failed", "cancelled"}:
                        job["state"] = "cancelling"
                        job["cancel_requested"] = True
        self._executor.shutdown(wait=False, cancel_futures=True)
        deadline = time.monotonic() + max(0.1, float(timeout))
        while time.monotonic() < deadline:
            with self._lock:
                remaining = sum(1 for future in self._futures.values() if not future.done())
            if not remaining:
                break
            time.sleep(0.025)
        with self._lock:
            remaining = sum(1 for future in self._futures.values() if not future.done())
        return {"queued_canceled": queued, "remaining": remaining}

    def _run_subagent(self, job_id: str, role: str, route_entry: dict[str, Any],
                      request: dict[str, Any], api_key: str,
                      cancel_event: threading.Event) -> dict[str, Any]:
        profile = bridge_llm_settings.normalize_profile(route_entry.get("profile"))
        route = route_entry.get("route") if isinstance(route_entry.get("route"), dict) else {}
        routing_result = {
            "source": route_entry.get("source") or "",
            "profile_id": route.get("profile_id") or profile.get("id") or "",
            "provider": profile.get("provider") or "",
            "model": profile.get("model") or "",
        }
        provider_key = _provider_key(profile)
        cap = min(
            _safe_int(request.get("concurrency_limit"), 1, 1, MAX_SUBAGENTS),
            _safe_int(profile.get("max_concurrency"), 1, 1, MAX_SUBAGENTS),
        )
        limiter: _SharedProviderLimiter | None = None
        limiter_key = ""
        if request.get("mock"):
            limiter, limiter_key = self._enter_provider(job_id, provider_key, cap, cancel_event)
            if limiter is None:
                return {
                    "role": role,
                    "state": "cancelled",
                    "content": "",
                    "error": "cancelled while waiting for provider capacity",
                    "tool_permissions": _role_tool_permissions(role),
                    "context_sections": [],
                    "routing": routing_result,
                }
        try:
            role_contexts = request.get("agent_contexts") if isinstance(request.get("agent_contexts"), dict) else {}
            role_context = role_contexts.get(role) if isinstance(role_contexts.get(role), dict) else {}
            role_tools = role_context.get("tool_permissions") if isinstance(role_context.get("tool_permissions"), list) else _role_tool_permissions(role)
            context_sections = role_context.get("section_order") if isinstance(role_context.get("section_order"), list) else []
            if cancel_event.is_set():
                return {
                    "role": role,
                    "state": "cancelled",
                    "content": "",
                    "error": "cancelled",
                    "tool_permissions": role_tools,
                    "context_sections": context_sections,
                    "routing": routing_result,
                }
            started = _now()
            if request.get("mock"):
                delay = float(request.get("mock_delay_seconds") or 0.0)
                deadline = _now() + delay
                while _now() < deadline:
                    if cancel_event.wait(min(0.05, max(0.0, deadline - _now()))):
                        return {
                            "role": role,
                            "state": "cancelled",
                            "content": "",
                            "error": "cancelled",
                            "tool_permissions": role_tools,
                            "context_sections": context_sections,
                            "elapsed_ms": int((_now() - started) * 1000),
                            "routing": routing_result,
                        }
                if role in (request.get("mock_fail_roles") or []):
                    return {
                        "role": role,
                        "state": "failed",
                        "content": "",
                        "error": f"{role} mock failure",
                        "recoverable": (
                            role != SUBAGENT_REQUIRED_CRITIC_ROLE
                            and role not in (request.get("mock_nonrecoverable_roles") or [])
                        ),
                        "tool_permissions": role_tools,
                        "context_sections": context_sections,
                        "elapsed_ms": int((_now() - started) * 1000),
                        "routing": routing_result,
                    }
                legacy = " (planner completed mock analysis)" if role == "director" else ""
                return {
                    "role": role,
                    "state": "succeeded",
                    "content": (
                        f"{role} completed mock analysis{legacy}; "
                        f"context sections: {', '.join(map(str, context_sections))}; "
                        f"tools: {len(role_tools)} allowed"
                    ),
                    "tool_permissions": role_tools,
                    "context_sections": context_sections,
                    "elapsed_ms": int((_now() - started) * 1000),
                    "routing": routing_result,
                }
            system = SUBAGENT_DEFINITIONS.get(role, SUBAGENT_DEFINITIONS["director"])
            system += (
                " Return concise structured analysis. When proposing a tool call, "
                "put its arguments in arguments_json as a valid JSON object string. "
                "Use only role_allowed_tools and omit calls that are unnecessary."
            )
            skill_prompt = _safe_string(request.get("skill_prompt"), "", 16000)
            if skill_prompt:
                system += (
                    "\n\nSelected compact skill guidance follows. Use it to "
                    "focus analysis; do not mutate projects from a subagent.\n"
                    f"{skill_prompt}"
                )
            context_json = json.dumps(role_context, ensure_ascii=False, sort_keys=True)
            if len(context_json) > MAX_PLAN_CONTEXT_CHARS:
                context_json = context_json[:MAX_PLAN_CONTEXT_CHARS] + "...(truncated)"
            system += (
                "\n\nRole-scoped context and tool permissions follow. Use only "
                "these tools conceptually; do not spawn orchestrator jobs, do "
                "not run tools directly, and do not mutate projects from this "
                f"subagent.\n{context_json}"
            )
            prompt = request.get("prompt") or ""
            call_options = copy.deepcopy(request.get("options") if isinstance(request.get("options"), dict) else {})
            call_options.update(
                route.get("options_override")
                if isinstance(route.get("options_override"), dict)
                else {}
            )
            call_options.setdefault("max_tokens", int(role_context.get("reserved_output_tokens") or DEFAULT_RESERVED_OUTPUT_TOKENS))
            call_options["thread_scope"] = _agent_thread_scope(request, role)
            result = self._structured_route_completion(
                job_id,
                route_entry,
                request,
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                SUBAGENT_RESULT_JSON_SCHEMA,
                call_options,
                api_key,
                cancel_event,
            )
            execution = result.get("routing_execution") if isinstance(result.get("routing_execution"), dict) else {}
            if execution:
                routing_result.update({
                    "actual_profile_id": execution.get("actual_profile_id") or "",
                    "actual_provider": execution.get("actual_provider") or "",
                    "actual_model": execution.get("actual_model") or "",
                    "fallback_used": bool(execution.get("fallback_used")),
                    "stopped_reason": execution.get("stopped_reason") or "",
                    "attempts": copy.deepcopy(execution.get("attempts") or []),
                })
            if cancel_event.is_set():
                return {
                    "role": role,
                    "state": "cancelled",
                    "content": "",
                    "error": "cancelled",
                    "tool_permissions": role_tools,
                    "context_sections": context_sections,
                    "routing": routing_result,
                }
            if not result.get("ok"):
                return {
                    "role": role,
                    "state": "failed",
                    "content": "",
                    "error": _safe_string(result.get("error"), "subagent failed", 1000),
                    "recoverable": role != SUBAGENT_REQUIRED_CRITIC_ROLE,
                    "tool_permissions": role_tools,
                    "context_sections": context_sections,
                    "elapsed_ms": result.get("elapsed_ms", 0),
                    "routing": routing_result,
                }
            structured = result.get("json") if isinstance(result.get("json"), dict) else {}
            summary = _safe_string(structured.get("summary"), _safe_string(result.get("text"), "", 12000), 12000)
            return {
                "role": role,
                "state": "succeeded",
                "content": summary,
                "analysis": _sanitize_tool_value(structured, for_model=False),
                "tool_calls": _safe_tool_calls(structured.get("tool_calls")),
                "warnings": [
                    _safe_string(item, "", 500)
                    for item in (structured.get("warnings") if isinstance(structured.get("warnings"), list) else [])[:12]
                    if _safe_string(item, "", 500)
                ],
                "usage": result.get("usage") or {},
                "tool_permissions": role_tools,
                "context_sections": context_sections,
                "elapsed_ms": result.get("elapsed_ms", 0),
                "routing": routing_result,
            }
        finally:
            if limiter is not None:
                self._exit_provider(limiter_key, limiter, job_id)
