"""Whitelisted editor tools for the AI orchestrator.

This module deliberately exposes a small, local adapter surface. It does not
dispatch arbitrary bridge routes, shell commands, or file writes. Tools here
are either read-only or dry-run previews for existing project APIs.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Callable

import bridge_beats
import bridge_omni_tools
import bridge_llm_providers
import bridge_project
import bridge_suite_companions
import bridge_tts
import bridge_tools
import bridge_tts_providers
import bridge_tts_settings
import bridge_tts_workflow
from bridge_core import list_refs, resolve_ref, to_wsl_path


MAX_TOOL_RESULT_ITEMS = 200
TOOL_CATALOG_SCHEMA = "vme.ai.orchestrator_tools"
TOOL_DETAIL_SCHEMA = "vme.ai.orchestrator_tool_detail"


ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


def _schema(properties: dict[str, Any], *, required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": True,
        "properties": properties,
        "required": list(required or []),
    }


TOOL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "project.catalog": {
        "description": "Return the machine-readable project editing catalog.",
        "route": "GET /api/project/catalog",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({}),
    },
    "project.validate": {
        "description": "Normalize and validate a project payload without saving.",
        "route": "POST /api/project/validate",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "require_sources": {"type": "boolean"},
            "allow_empty": {"type": "boolean"},
        }),
    },
    "project.patch.preview": {
        "description": "Preview a JSON-pointer project patch without saving.",
        "route": "POST /api/project/patch",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "patch": {"type": "array"},
            "operations": {"type": "array"},
            "require_sources": {"type": "boolean"},
        }),
    },
    "project.clips.add.preview": {
        "description": "Preview adding timeline clips without saving.",
        "route": "POST /api/project/clips/add",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "clip": {"type": "object"},
            "clips": {"type": "array"},
            "clip_defaults": {"type": "object"},
            "track": {"type": ["integer", "number", "string"]},
            "timeline_start": {"type": ["number", "string"]},
        }),
    },
    "media.refs": {
        "description": "List registered media references and metadata.",
        "route": "GET /api/media/refs",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "limit": {"type": "integer"},
        }),
    },
    "tts.dryrun": {
        "description": "Estimate a TTS request without generating audio files.",
        "route": "POST /api/tts/dryrun",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "text": {"type": "string"},
            "profile": {"type": "object"},
            "params": {"type": "object"},
        }, required=["text"]),
    },
    "tts.status": {
        "description": "Return companion and editor-side TTS provider readiness without generating audio.",
        "route": "GET /api/tts/status",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({}),
    },
    "tts.providers": {
        "description": "Return TTS provider statuses, models, voices, params, and fallback policy.",
        "route": "GET /api/tts/providers",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({}),
    },
    "tts.defaults": {
        "description": "Return app-wide TTS defaults and project TTS catalog options.",
        "route": "GET /api/tts/defaults",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({}),
    },
    "tts.models": {
        "description": "Return companion model records and provider-level model options.",
        "route": "GET /api/tts/models",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "limit": {"type": "integer"},
        }),
    },
    "tts.voices": {
        "description": "Return companion voice records and provider-level voice options.",
        "route": "GET /api/tts/voices",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "limit": {"type": "integer"},
        }),
    },
    "tts.schema": {
        "description": "Return the companion TTS schema for all models or a selected model.",
        "route": "GET /api/tts/schema/{model}",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "model": {"type": "string"},
        }),
    },
    "tts.model.capabilities": {
        "description": "Return companion capabilities for one TTS model.",
        "route": "GET /api/tts/models/{model}/capabilities",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "model": {"type": "string"},
        }, required=["model"]),
    },
    "tts.model.voices": {
        "description": "Return companion voices for one TTS model.",
        "route": "GET /api/tts/models/{model}/voices",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "model": {"type": "string"},
        }, required=["model"]),
    },
    "tts.jobs": {
        "description": "List current local and companion TTS jobs without starting or cancelling work.",
        "route": "GET /api/tts/jobs",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "status": {"type": "string"},
            "limit": {"type": "integer"},
        }),
    },
    "tts.job.status": {
        "description": "Return one TTS job snapshot by id without mutating it.",
        "route": "GET /api/tts/jobs/{job_id}",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "job_id": {"type": "string"},
        }, required=["job_id"]),
    },
    "tts.generate.plan": {
        "description": "Normalize a TTS generation request without starting a speech job.",
        "route": "POST /api/tts/generate",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "text": {"type": "string"},
            "text_clip_id": {"type": "string"},
            "profile": {"type": "object"},
            "project_tts": {"type": "object"},
            "params": {"type": "object"},
            "generate_srt": {"type": "boolean"},
            "placement": {"type": "object"},
        }),
    },
    "tts.timeline.generate.plan": {
        "description": "Preview project-aware timeline TTS placement, asset policy, and provider dry-run without generating files.",
        "route": "POST /api/tts/generate_timeline",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "name": {"type": "string"},
            "path": {"type": "string"},
            "project_path": {"type": "string"},
            "text": {"type": "string"},
            "script": {"type": "string"},
            "text_clip_id": {"type": "string"},
            "clip_id": {"type": "string"},
            "clip_index": {"type": "integer"},
            "profile": {"type": "object"},
            "project_tts": {"type": "object"},
            "params": {"type": "object"},
            "placement": {"type": "object"},
            "generate_srt": {"type": "boolean"},
        }),
    },
    "tts.assets.audit": {
        "description": "Audit generated TTS project assets and report missing, external, or orphaned files without deleting anything.",
        "route": "POST /api/tts/assets/audit",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "name": {"type": "string"},
            "path": {"type": "string"},
            "project_path": {"type": "string"},
        }),
    },
    "creator_suite.companions": {
        "description": "List known local creator-suite companions and advertised capabilities.",
        "route": "GET /api/ai/companions",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({}),
    },
    "tts.devices": {
        "description": "Return live TTS companion GPU free/total VRAM.",
        "route": "GET /api/tts/devices",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({}),
    },
    "tts.gpu.place": {
        "description": "Choose the smallest TTS GPU that fits a model's conservative VRAM estimate plus reserve.",
        "route": "GET /api/tts/devices?placement=1",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "model": {"type": "string"},
            "device": {"type": "string"},
            "estimated_vram_gb": {"type": "number"},
            "reserve_vram_gb": {"type": "number"},
        }, required=["model"]),
    },
    "tts.model.manage": {
        "description": "Load, unload, spawn, stop, or memory-unload a TTS worker with GPU preflight for load operations.",
        "route": "POST /api/tts/model/manage",
        "mutates_project": False,
        "mutates_external": True,
        "dry_run_only": False,
        "confirmation": "manage_tts_model_lifecycle",
        "input_schema": _schema({
            "operation": {"type": "string", "enum": ["load", "unload", "spawn", "stop", "worker_unload"]},
            "model": {"type": "string"},
            "worker_id": {"type": "string"},
            "device": {"type": "string"},
            "estimated_vram_gb": {"type": "number"},
            "reserve_vram_gb": {"type": "number"},
        }, required=["operation"]),
    },
    "omni.status": {
        "description": "Report Omni Studio companion readiness through bounded local probes.",
        "route": "GET omni:/api/live",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
        }),
    },
    "omni.capabilities": {
        "description": "Fetch Omni Studio capability and model catalogs when the companion is reachable.",
        "route": "GET omni:/api/capabilities + GET omni:/v1/models",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "limit": {"type": "integer"},
        }),
    },
    "omni.workflows": {
        "description": "List saved Omni/Comfy workflow files without running them.",
        "route": "GET omni:/api/workflows",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "limit": {"type": "integer"},
        }),
    },
    "omni.outputs": {
        "description": "List Omni output artifacts without downloading, deleting, or importing them.",
        "route": "GET omni:/api/outputs",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "subdir": {"type": "string"},
            "kind": {"type": "string"},
            "limit": {"type": "integer"},
        }),
    },
    "omni.outputs.import.plan": {
        "description": "Preview turning selected Omni outputs into timeline clips without registering files or saving a project.",
        "route": "POST /api/project/clips/add",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "output": {"type": "object"},
            "outputs": {"type": "array"},
            "trusted_output_root": {"type": "string"},
            "track": {"type": ["integer", "number", "string"]},
            "timeline_start": {"type": ["number", "string"]},
            "duration": {"type": ["number", "string"]},
            "ensure_tracks": {"type": "boolean"},
        }),
    },
    "omni.jobs": {
        "description": "List Omni job snapshots without starting or cancelling work.",
        "route": "GET omni:/api/jobs",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "limit": {"type": "integer"},
        }),
    },
    "omni.comfy.instances": {
        "description": "List running ComfyUI instances managed by Omni Studio.",
        "route": "GET omni:/api/comfy/instances",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
        }),
    },
    "omni.ace_step.status": {
        "description": "Read ACE-Step install/runtime status from Omni without loading or generating.",
        "route": "GET omni:/api/ace_step/status",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "limit": {"type": "integer"},
        }),
    },
    "omni.audio_lab.status": {
        "description": "Read Audio Lab install/runtime status from Omni without loading or generating.",
        "route": "GET omni:/api/audio_lab/status",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "limit": {"type": "integer"},
        }),
    },
    "omni.workflow.run.plan": {
        "description": "Preview an Omni/Comfy workflow run request without queueing it.",
        "route": "POST /api/workflows/run",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "workflow": {"type": "object"},
            "filename": {"type": "string"},
            "params": {"type": "object"},
            "instance_id": {"type": "string"},
            "client_id": {"type": "string"},
        }),
    },
    "omni.ace_step.generate.plan": {
        "description": "Preview an ACE-Step music generation request without starting GPU work.",
        "route": "POST /api/ace_step/generate",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "prompt": {"type": "string"},
            "lyrics": {"type": "string"},
            "negative_prompt": {"type": "string"},
            "duration_s": {"type": "number"},
            "steps": {"type": "integer"},
            "seed": {"type": "integer"},
            "ranked": {"type": "boolean"},
            "n": {"type": "integer"},
        }, required=["prompt"]),
    },
    "omni.audio_lab.generate.plan": {
        "description": "Preview an Audio Lab sound/music generation request without starting GPU work.",
        "route": "POST /api/audio_lab/generate",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "base_url": {"type": "string"},
            "prompt": {"type": "string"},
            "negative_prompt": {"type": "string"},
            "duration_s": {"type": "number"},
            "steps": {"type": "integer"},
            "seed": {"type": "integer"},
            "ranked": {"type": "boolean"},
            "n": {"type": "integer"},
        }, required=["prompt"]),
    },
    "omni.devices": {
        "description": "Return live GPU free/total VRAM and current Omni worker/Comfy placement.",
        "route": "GET omni:/api/devices",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({"limit": {"type": "integer"}}),
    },
    "omni.gpu.place": {
        "description": "Choose a GPU only when live free VRAM can fit the selected model estimate plus a reserve.",
        "route": "GET omni:/api/devices?placement=1",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "model": {"type": "string"},
            "variant": {"type": "string"},
            "model_variant": {"type": "string"},
            "sa_variant": {"type": "string"},
            "lm_variant": {"type": "string"},
            "device": {"type": "string"},
            "estimated_vram_gb": {"type": "number"},
            "reserve_vram_gb": {"type": "number"},
        }),
    },
    "omni.model.manage": {
        "description": "Load, unload, spawn, or stop an Omni model worker through fixed operations with mandatory GPU preflight for loads.",
        "route": "POST omni:/api/model/manage",
        "mutates_project": False,
        "mutates_external": True,
        "dry_run_only": False,
        "confirmation": "manage_omni_model_lifecycle",
        "input_schema": _schema({
            "operation": {"type": "string", "enum": ["worker_spawn", "worker_stop", "ace_step_load", "ace_step_unload", "audio_lab_load", "audio_lab_unload"]},
            "model": {"type": "string"},
            "variant": {"type": "string"},
            "model_variant": {"type": "string"},
            "lm_variant": {"type": "string"},
            "sa_variant": {"type": "string"},
            "vae_variant": {"type": "string"},
            "clap_variant": {"type": "string"},
            "worker_id": {"type": "string"},
            "device": {"type": "string"},
            "precision": {"type": "string"},
            "component": {"type": "string"},
            "estimated_vram_gb": {"type": "number"},
            "reserve_vram_gb": {"type": "number"},
            "cpu_offload": {"type": "boolean"},
            "int8": {"type": "boolean"},
        }, required=["operation"]),
    },
    "omni.generate": {
        "description": "Queue a saved workflow, ACE-Step song, or Audio Lab asset job through a fixed Omni operation.",
        "route": "POST omni:/api/generate",
        "mutates_project": False,
        "mutates_external": True,
        "dry_run_only": False,
        "confirmation": "queue_omni_generation",
        "input_schema": _schema({
            "operation": {"type": "string", "enum": ["workflow_run", "workflow_run_saved", "ace_step_generate", "audio_lab_generate"]},
            "filename": {"type": "string"},
            "workflow": {"type": "object"},
            "params": {"type": "object"},
            "prompt": {"type": "string"},
            "lyrics": {"type": "string"},
            "negative_prompt": {"type": "string"},
            "duration_s": {"type": "number"},
            "steps": {"type": "integer"},
            "seed": {"type": "integer"},
            "autospawn": {"type": "boolean"},
        }, required=["operation"]),
    },
    "omni.job.cancel": {
        "description": "Cancel one Omni job by id.",
        "route": "POST omni:/api/jobs/{job_id}/cancel",
        "mutates_project": False,
        "mutates_external": True,
        "dry_run_only": False,
        "confirmation": "cancel_omni_job",
        "input_schema": _schema({"job_id": {"type": "string"}}, required=["job_id"]),
    },
    "tq_server.probe": {
        "description": "Probe TQ Server capabilities and loaded fleet models using a configured companion profile.",
        "route": "POST /api/ai/companions/tq_server/probe",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "profile": {"type": "object"},
            "api_key": {"type": "string"},
        }),
    },
    "audio.generate.plan": {
        "description": "Normalize an audio-generation request without rendering a WAV.",
        "route": "POST /api/audio/generate",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "style": {"type": "string"},
            "duration": {"type": ["number", "string"]},
            "tempo": {"type": ["number", "string"]},
            "seed": {"type": ["integer", "string"]},
            "finish": {"type": "object"},
            "random": {"type": "boolean"},
        }),
    },
    "beats.manual.preview": {
        "description": "Build a deterministic manual BPM beat map.",
        "route": "POST /api/beats/manual",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "bpm": {"type": ["number", "string"]},
            "duration": {"type": ["number", "string"]},
            "offset": {"type": ["number", "string"]},
            "max_beats": {"type": "integer"},
        }),
    },
    "beats.analyze.preview": {
        "description": "Analyze a local registered audio file into a beat map.",
        "route": "POST /api/beats/analyze",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "ref": {"type": "string"},
            "path": {"type": "string"},
            "sensitivity": {"type": ["number", "string"]},
        }),
    },
    "beat_reactors.apply.preview": {
        "description": "Preview applying beat reactors to a project without saving.",
        "route": "POST /api/project/beat_reactors/apply",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "scope": {"type": "string"},
            "preset": {"type": "string"},
            "source_id": {"type": "string"},
        }),
    },
    "render.estimate": {
        "description": "Prepare a render payload summary without starting ffmpeg.",
        "route": "POST /api/render/jobs",
        "mutates_project": False,
        "dry_run_only": True,
        "input_schema": _schema({
            "project": {"type": "object"},
            "require_sources": {"type": "boolean"},
        }),
    },
}

ROUTE_GROUPS = [
    {
        "id": "video_maker",
        "label": "Video Maker Editor",
        "dependency": "",
        "status": "available",
        "routes": [
            "GET /api/project/catalog",
            "POST /api/project/validate",
            "POST /api/project/patch",
            "POST /api/project/clips/add",
            "GET /api/media/refs",
            "POST /api/beats/manual",
            "POST /api/beats/analyze",
            "POST /api/project/beat_reactors/apply",
            "POST /api/render/jobs",
        ],
    },
    {
        "id": "tts_server",
        "label": "TTS Server / TTS bridge",
        "dependency": "tts_server",
        "status": "optional",
        "routes": [
            "GET /api/tts/providers",
            "GET /api/tts/defaults",
            "GET /api/tts/status",
            "GET /api/tts/models",
            "GET /api/tts/devices",
            "GET /api/tts/config",
            "GET /api/tts/voices",
            "GET /api/tts/schema",
            "GET /api/tts/schema/{model}",
            "GET /api/tts/models/{model}/capabilities",
            "GET /api/tts/models/{model}/voices",
            "GET /api/tts/jobs",
            "GET /api/tts/jobs/{job_id}",
            "POST /api/tts/dryrun",
            "POST /api/tts/generate",
            "POST /api/tts/generate_timeline",
            "POST /api/tts/generate_timeline_batch",
            "POST /api/tts/assets/audit",
        ],
    },
    {
        "id": "omni_studio",
        "label": "Omni Studio / ComfyUI companion",
        "dependency": "omni_studio",
        "status": "optional",
        "routes": [
            "GET /api/ai/companions",
            "GET /api/capabilities",
            "GET /v1/models",
            "GET /api/workflows",
            "GET /api/outputs",
            "GET /api/jobs",
            "GET /api/comfy/instances",
            "GET /api/ace_step/status",
            "GET /api/audio_lab/status",
            "POST /api/project/clips/add",
            "POST /api/workflows/run",
            "POST /api/comfy/{instance_id}/workflow",
            "POST /api/ace_step/generate",
            "POST /api/audio_lab/generate",
        ],
    },
    {
        "id": "endpoint_tools",
        "label": "AI endpoint diagnostics",
        "dependency": "",
        "status": "available",
        "routes": [
            "GET /api/ai/runtime/status",
            "POST /api/ai/runtime/status",
            "POST /api/ai/compatibility/probe",
            "POST /api/ai/companions/tq_server/probe",
        ],
    },
]

MUTATING_TARGET_ROUTES = {
    "POST /api/project/patch": "apply_project_patch",
    "POST /api/project/clips/add": "add_timeline_clips",
    "POST /api/tts/generate": "generate_tts_asset",
    "POST /api/tts/generate_timeline": "generate_timeline_tts_asset",
    "POST /api/tts/generate_timeline_batch": "generate_timeline_tts_assets",
    "POST /api/audio/generate": "generate_audio_asset",
    "POST /api/audio/generate_random": "generate_audio_asset",
    "POST /api/project/beat_reactors/apply": "apply_beat_reactors",
    "POST /api/render/jobs": "start_render_job",
    "POST /api/workflows/run": "queue_omni_workflow",
    "POST /api/workflows/{filename}/run": "queue_saved_omni_workflow",
    "POST /api/ace_step/generate": "generate_ace_step_audio",
    "POST /api/audio_lab/generate": "generate_audio_lab_audio",
}

CATEGORY_BY_PREFIX = {
    "project": "project",
    "media": "media",
    "tts": "tts",
    "omni": "omni",
    "creator_suite": "creator_suite",
    "tq_server": "endpoint",
    "audio": "audio",
    "beats": "beats",
    "beat_reactors": "effects",
    "render": "render",
}

COMPANION_BY_PREFIX = {
    "tts": "tts_server",
    "omni": "omni_studio",
    "creator_suite": "suite_registry",
    "tq_server": "tq_server",
}


def _category_for_tool(name: str) -> str:
    prefix = name.split(".", 1)[0]
    return CATEGORY_BY_PREFIX.get(prefix, "editor")


def _companion_for_tool(name: str) -> str:
    prefix = name.split(".", 1)[0]
    return COMPANION_BY_PREFIX.get(prefix, "")


def _companion_status_snapshot() -> dict[str, str]:
    try:
        catalog = bridge_suite_companions.companion_catalog()
    except Exception:
        return {}
    statuses: dict[str, str] = {}
    for item in catalog.get("companions") or []:
        if not isinstance(item, dict):
            continue
        comp_id = str(item.get("id") or "")
        if not comp_id:
            continue
        health = item.get("health") if isinstance(item.get("health"), dict) else {}
        if health.get("ok") is True:
            statuses[comp_id] = "available"
        else:
            statuses[comp_id] = str(health.get("status") or "unavailable")
    return statuses


def _mutability_for_tool(name: str, definition: dict[str, Any]) -> str:
    if definition.get("mutates_external"):
        return "external_action"
    route = str(definition.get("route") or "")
    if route.startswith("GET "):
        return "read"
    if name.endswith(".preview"):
        return "preview"
    if name.endswith(".plan") or name.endswith(".estimate") or name.endswith(".dryrun"):
        return "plan"
    return "diagnostic"


def _safety_level_for_tool(name: str, definition: dict[str, Any]) -> str:
    mutability = _mutability_for_tool(name, definition)
    if mutability == "read":
        return "read_only"
    if mutability in {"preview", "plan"}:
        return "preview_only"
    if mutability == "external_action":
        return "confirmation_required"
    return "diagnostic_only"


def _tool_metadata(name: str, definition: dict[str, Any],
                   companion_statuses: dict[str, str] | None = None) -> dict[str, Any]:
    route = str(definition.get("route") or "")
    confirmation = str(definition.get("confirmation") or MUTATING_TARGET_ROUTES.get(route, ""))
    mutability = _mutability_for_tool(name, definition)
    dependency = _companion_for_tool(name)
    if name not in TOOL_HANDLERS:
        status = "planned_unavailable"
    elif dependency == "omni_studio":
        status = (companion_statuses or {}).get(dependency, "unavailable")
    else:
        status = "available"
    return {
        "id": name,
        "category": _category_for_tool(name),
        "safety_level": _safety_level_for_tool(name, definition),
        "mutability": mutability,
        "mutates_project": bool(definition.get("mutates_project", False)),
        "mutates_external": bool(definition.get("mutates_external", False)),
        "dry_run_only": bool(definition.get("dry_run_only", True)),
        "requires_preview": bool(confirmation or mutability in {"preview", "plan"}),
        "requires_confirmation": bool(confirmation),
        "required_confirmations": [confirmation] if confirmation else [],
        "companion_dependency": dependency,
        "status": status,
        "detail_route": f"/api/ai/orchestrator/tools/{name}",
        "max_result_items": MAX_TOOL_RESULT_ITEMS,
    }


def _tool_public_record(name: str, *, include_schema: bool,
                        companion_statuses: dict[str, str] | None = None) -> dict[str, Any]:
    definition = copy.deepcopy(TOOL_DEFINITIONS[name])
    metadata = _tool_metadata(name, definition, companion_statuses)
    item = {
        "name": name,
        "description": definition.get("description", ""),
        "route": definition.get("route", ""),
        **metadata,
    }
    if include_schema:
        item["input_schema"] = definition.get("input_schema", _schema({}))
    return item


def _tool_policy() -> dict[str, Any]:
    return {
        "arbitrary_shell": False,
        "arbitrary_http": False,
        "dry_run_first": True,
        "persistent_project_mutation": False,
        "preview_response_application": True,
        "unknown_tools_rejected": True,
        "mutating_tools_require_preview": True,
        "tool_execution_default": "preview_or_read_only",
    }


def route_inventory() -> list[dict[str, Any]]:
    return copy.deepcopy(ROUTE_GROUPS)


def tool_catalog(*, mode: str = "full") -> dict[str, Any]:
    mode = str(mode or "full").strip().lower()
    if mode not in {"full", "compact"}:
        mode = "full"
    include_schema = mode == "full"
    companion_statuses = _companion_status_snapshot()
    tools = []
    for name in sorted(TOOL_DEFINITIONS):
        tools.append(_tool_public_record(name, include_schema=include_schema,
                                         companion_statuses=companion_statuses))
    return {
        "schema": TOOL_CATALOG_SCHEMA,
        "version": 2,
        "mode": mode,
        "tool_count": len(tools),
        "tools": tools,
        "detail_route": "/api/ai/orchestrator/tools/{tool_id}",
        "route_inventory": route_inventory(),
        "policy": _tool_policy(),
    }


def tool_detail(name: str) -> dict[str, Any]:
    tool_name = str(name or "").strip()
    if tool_name not in TOOL_DEFINITIONS:
        return {
            "ok": False,
            "status": 404,
            "schema": TOOL_DETAIL_SCHEMA,
            "error": f"unknown orchestrator tool: {tool_name}",
            "tool": tool_name,
        }
    return {
        "ok": True,
        "schema": TOOL_DETAIL_SCHEMA,
        "version": 2,
        "tool": _tool_public_record(tool_name, include_schema=True,
                                    companion_statuses=_companion_status_snapshot()),
        "policy": _tool_policy(),
    }


def _project_dir_from_body(body: dict[str, Any]):
    return bridge_project.project_dir_for_locator(
        body.get("path") or body.get("project_path"),
        body.get("name"),
    )


def _project_from_body(body: dict[str, Any], *,
                       allow_empty: bool = True,
                       require_sources: bool = False) -> tuple[dict[str, Any], list[str]]:
    project_dir = _project_dir_from_body(body)
    if isinstance(body.get("project"), dict):
        raw_project = copy.deepcopy(body["project"])
    elif isinstance(body.get("timeline"), dict) or body.get("schema") == bridge_project.PROJECT_SCHEMA:
        raw_project = copy.deepcopy(body)
    elif body.get("path") or body.get("project_path") or body.get("name"):
        raw_project, _recovered = bridge_project.load_project_with_recovery(
            body.get("path") or body.get("project_path"),
            body.get("name"),
        )
    else:
        raw_project = {
            "schema": bridge_project.PROJECT_SCHEMA,
            "version": bridge_project.PROJECT_VERSION,
            "output": {},
            "timeline": {"clips": [], "tracks": [], "transitions": []},
        }
    return bridge_project.normalize_project(
        raw_project,
        allow_empty=allow_empty,
        require_sources=require_sources,
        project_dir=project_dir,
    )


def _track_num(value: Any, default: int = 0) -> int:
    try:
        return max(0, min(200, int(float(value))))
    except (TypeError, ValueError):
        return default


def _clip_type(clip: dict[str, Any]) -> str:
    ctype = str(clip.get("type", clip.get("media_type", "video")) or "video").lower()
    if ctype in {"audio", "text"}:
        return ctype
    return "video"


def _upsert_track(tracks: list[Any], track_def: dict[str, Any], replace: bool = True) -> None:
    if not isinstance(track_def, dict):
        return
    tnum = _track_num(track_def.get("track"), len(tracks))
    item = copy.deepcopy(track_def)
    item["track"] = tnum
    for idx, existing in enumerate(tracks):
        if isinstance(existing, dict) and _track_num(existing.get("track")) == tnum:
            if replace:
                merged = copy.deepcopy(existing)
                merged.update(item)
                tracks[idx] = merged
            return
    tracks.append(item)


def _handle_project_catalog(args: dict[str, Any]) -> dict[str, Any]:
    return {"catalog": bridge_project.project_api_catalog()}


def _handle_project_validate(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    project, errors = _project_from_body(
        body,
        allow_empty=bool(body.get("allow_empty", True)),
        require_sources=bool(body.get("require_sources", False)),
    )
    return {"ok": not errors, "errors": errors, "project": project}


def _handle_project_patch_preview(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    base_project, base_errors = _project_from_body(body, allow_empty=True, require_sources=False)
    operations = body.get("patch", body.get("operations", body.get("ops")))
    patched, patch_errors, meta = bridge_project.apply_project_patch(base_project, operations)
    if patch_errors:
        return {
            "ok": False,
            "errors": patch_errors,
            "base_errors": base_errors,
            "project": base_project,
            **meta,
        }
    normalized, validation_errors = bridge_project.normalize_project(
        patched,
        allow_empty=True,
        require_sources=bool(body.get("require_sources", False)),
        project_dir=_project_dir_from_body(body),
    )
    return {
        "ok": not validation_errors,
        "errors": validation_errors,
        "base_errors": base_errors,
        "project": normalized,
        **meta,
    }


def _handle_clips_add_preview(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    project, base_errors = _project_from_body(body, allow_empty=True, require_sources=False)
    raw_clips = body.get("clips")
    if raw_clips is None and isinstance(body.get("clip"), dict):
        raw_clips = [body["clip"]]
    if not isinstance(raw_clips, list) or not raw_clips:
        return {"ok": False, "errors": ["provide clip object or non-empty clips array"], "project": project}

    defaults = body.get("clip_defaults") if isinstance(body.get("clip_defaults"), dict) else {}
    top_track = body.get("track")
    top_start = body.get("timeline_start", body.get("start_at"))
    prepared: list[dict[str, Any]] = []
    errors: list[str] = []
    for idx, raw in enumerate(raw_clips[:MAX_TOOL_RESULT_ITEMS]):
        if not isinstance(raw, dict):
            errors.append(f"clips[{idx}] must be an object")
            continue
        clip = copy.deepcopy(defaults)
        clip.update(copy.deepcopy(raw))
        if "track" not in clip and top_track is not None:
            clip["track"] = top_track
        if "timeline_start" not in clip and "start_at" not in clip and top_start is not None:
            clip["timeline_start"] = top_start
        if _clip_type(clip) == "text":
            clip["track"] = 0
        if not str(clip.get("id", "") or "").strip():
            clip["id"] = f"ai_preview_{len(prepared) + 1:03d}"
        prepared.append(clip)
    if errors:
        return {"ok": False, "errors": errors, "base_errors": base_errors, "project": project}

    timeline = project.setdefault("timeline", {})
    project_clips = timeline.setdefault("clips", [])
    tracks = timeline.setdefault("tracks", [])
    if not isinstance(project_clips, list) or not isinstance(tracks, list):
        return {"ok": False, "errors": ["project timeline clips/tracks must be lists"], "project": project}

    body_tracks = body.get("tracks") or []
    if not isinstance(body_tracks, list):
        return {"ok": False, "errors": ["tracks must be a list"], "project": project}
    for track_def in body_tracks:
        _upsert_track(tracks, track_def, replace=True)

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
            _upsert_track(tracks, {"track": tnum, "type": _clip_type(clip)}, replace=False)
            existing_nums.add(tnum)

    project_clips.extend(copy.deepcopy(prepared))
    normalized, validation_errors = bridge_project.normalize_project(
        project,
        allow_empty=True,
        require_sources=bool(body.get("require_sources", False)),
        project_dir=_project_dir_from_body(body),
    )
    added_ids = [str(c.get("id") or "") for c in prepared if c.get("id")]
    added_id_set = set(added_ids)
    normalized_clips = normalized.get("timeline", {}).get("clips", [])
    added = [
        c for c in normalized_clips
        if isinstance(c, dict) and c.get("id") in added_id_set
    ]
    return {
        "ok": not validation_errors,
        "errors": validation_errors,
        "base_errors": base_errors,
        "added_ids": added_ids,
        "added": added,
        "clip_count": len(added),
        "project": normalized,
    }


def _handle_media_refs(args: dict[str, Any]) -> dict[str, Any]:
    try:
        limit = max(1, min(MAX_TOOL_RESULT_ITEMS, int(args.get("limit") or MAX_TOOL_RESULT_ITEMS)))
    except (TypeError, ValueError):
        limit = MAX_TOOL_RESULT_ITEMS
    refs = list_refs()
    return {"count": len(refs), "refs": refs[:limit], "truncated": len(refs) > limit}


def _handle_tts_dryrun(args: dict[str, Any]) -> dict[str, Any]:
    try:
        dryrun = bridge_tts_providers.dryrun(args if isinstance(args, dict) else {})
        return {"ok": True, "dryrun": dryrun}
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)]}


def _limit_arg(args: dict[str, Any], default: int = MAX_TOOL_RESULT_ITEMS) -> int:
    try:
        return max(1, min(MAX_TOOL_RESULT_ITEMS, int(args.get("limit") or default)))
    except (TypeError, ValueError):
        return default


def _limited_items(items: Any, limit: int) -> list[Any]:
    if not isinstance(items, list):
        return []
    return copy.deepcopy(items[:limit])


def _safe_tts_call(label: str, producer: Callable[[], Any]) -> tuple[Any, list[str]]:
    try:
        return producer(), []
    except Exception as exc:
        return None, [f"{label} unavailable: {exc}"]


def _handle_tts_status(args: dict[str, Any]) -> dict[str, Any]:
    status, warnings = _safe_tts_call("TTS companion status", bridge_tts.setup_status)
    provider_statuses, provider_warnings = _safe_tts_call(
        "TTS provider statuses",
        bridge_tts_providers.provider_statuses,
    )
    warnings.extend(provider_warnings)
    return {
        "ok": True,
        "status": status or {"ready": False, "state": "unavailable"},
        "providers": provider_statuses or {},
        "warnings": warnings,
    }


def _handle_tts_providers(args: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "catalog": bridge_tts_settings.provider_catalog(include_status=True)}


def _handle_tts_defaults(args: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "settings": bridge_tts_settings.read_global_settings(),
        "project_catalog": bridge_tts_settings.project_catalog(),
    }


def _handle_tts_models(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    limit = _limit_arg(body)
    catalog = bridge_tts_settings.provider_catalog(include_status=True)
    companion_models, warnings = _safe_tts_call("TTS companion models", bridge_tts.list_models)
    provider_models: dict[str, Any] = {}
    for provider in catalog.get("providers") or []:
        if isinstance(provider, dict):
            provider_models[str(provider.get("id") or "")] = _limited_items(provider.get("models"), limit)
    return {
        "ok": True,
        "companion_models": _limited_items(companion_models, limit),
        "provider_models": provider_models,
        "warnings": warnings,
    }


def _handle_tts_devices(args: dict[str, Any]) -> dict[str, Any]:
    data, warnings = _safe_tts_call("TTS devices", bridge_tts.get_devices)
    return {"ok": not warnings, "data": data or {}, "warnings": warnings}


def _handle_tts_gpu_place(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    model = str(body.get("model") or "").strip()
    if not model:
        return {"ok": False, "errors": ["model is required"]}
    return bridge_tts.gpu_placement(
        model,
        device=str(body.get("device") or ""),
        estimated_vram_gb=body.get("estimated_vram_gb"),
        reserve_vram_gb=float(body.get("reserve_vram_gb") or 1.5),
    )


def _handle_tts_model_manage(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    return bridge_tts.manage_model(
        str(body.get("operation") or ""),
        model=str(body.get("model") or ""),
        worker_id=str(body.get("worker_id") or ""),
        device=str(body.get("device") or ""),
        estimated_vram_gb=body.get("estimated_vram_gb"),
        reserve_vram_gb=float(body.get("reserve_vram_gb") or 1.5),
        confirm=body.get("confirm") is True,
        allow_unknown_vram=body.get("allow_unknown_vram") is True,
    )


def _handle_tts_voices(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    limit = _limit_arg(body)
    catalog = bridge_tts_settings.provider_catalog(include_status=True)
    companion_voices, warnings = _safe_tts_call("TTS companion voices", bridge_tts.list_voices)
    provider_voices: dict[str, Any] = {}
    for provider in catalog.get("providers") or []:
        if isinstance(provider, dict):
            provider_voices[str(provider.get("id") or "")] = _limited_items(provider.get("voices"), limit)
    return {
        "ok": True,
        "companion_voices": _limited_items(companion_voices, limit),
        "provider_voices": provider_voices,
        "warnings": warnings,
    }


def _handle_tts_schema(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    model = str(body.get("model") or "").strip()
    schema, warnings = _safe_tts_call(
        f"TTS schema for {model}" if model else "TTS schema",
        lambda: bridge_tts.get_schema(model or None),
    )
    return {
        "ok": True,
        "model": model,
        "schema": schema,
        "provider_catalog": bridge_tts_settings.project_catalog(),
        "warnings": warnings,
    }


def _handle_tts_model_capabilities(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    model = str(body.get("model") or "").strip()
    if not model:
        return {"ok": False, "errors": ["model is required"]}
    capabilities, warnings = _safe_tts_call(
        f"TTS model capabilities for {model}",
        lambda: bridge_tts.get_capabilities(model),
    )
    return {
        "ok": True,
        "model": model,
        "capabilities": capabilities,
        "warnings": warnings,
    }


def _handle_tts_model_voices(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    model = str(body.get("model") or "").strip()
    if not model:
        return {"ok": False, "errors": ["model is required"]}
    voices, warnings = _safe_tts_call(
        f"TTS model voices for {model}",
        lambda: bridge_tts.list_builtin_voices(model),
    )
    return {
        "ok": True,
        "model": model,
        "voices": voices or [],
        "warnings": warnings,
    }


def _handle_tts_jobs(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    limit = _limit_arg(body)
    wanted_status = str(body.get("status") or "").strip().lower()
    jobs, warnings = _safe_tts_call("TTS jobs", bridge_tts_providers.list_jobs)
    filtered = []
    for job in jobs or []:
        if not isinstance(job, dict):
            continue
        if wanted_status and str(job.get("status") or "").strip().lower() != wanted_status:
            continue
        filtered.append(copy.deepcopy(job))
        if len(filtered) >= limit:
            break
    return {
        "ok": True,
        "jobs": filtered,
        "count": len(filtered),
        "truncated": bool(isinstance(jobs, list) and len(jobs) > len(filtered)),
        "warnings": warnings,
    }


def _handle_tts_job_status(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    job_id = str(body.get("job_id") or body.get("id") or "").strip()
    if not job_id:
        return {"ok": False, "errors": ["job_id is required"]}
    job, warnings = _safe_tts_call(f"TTS job {job_id}", lambda: bridge_tts_providers.get_job(job_id))
    if not job:
        return {
            "ok": False,
            "status": 404,
            "job_id": job_id,
            "errors": warnings or ["TTS job not found"],
        }
    return {"ok": True, "job": job, "warnings": warnings}


def _tts_text_from_project(project: dict[str, Any], body: dict[str, Any]) -> tuple[str, dict[str, Any] | None, list[str]]:
    text = str(body.get("text") or body.get("script") or "").strip()
    if text:
        return text, None, []
    timeline = project.get("timeline") if isinstance(project.get("timeline"), dict) else {}
    clips = timeline.get("clips") if isinstance(timeline.get("clips"), list) else []
    clip_id = str(body.get("text_clip_id") or body.get("clip_id") or "").strip()
    if clip_id:
        for clip in clips:
            if isinstance(clip, dict) and str(clip.get("id") or "") == clip_id:
                if clip.get("type") == "text" and str(clip.get("text") or "").strip():
                    return str(clip.get("text") or "").strip(), clip, []
                return "", clip, [f"text clip has no script: {clip_id}"]
        return "", None, [f"text clip not found: {clip_id}"]
    if body.get("clip_index") not in (None, ""):
        try:
            idx = int(float(body.get("clip_index")))
        except (TypeError, ValueError):
            return "", None, ["clip_index must be an integer"]
        if 0 <= idx < len(clips) and isinstance(clips[idx], dict):
            clip = clips[idx]
            if clip.get("type") == "text" and str(clip.get("text") or "").strip():
                return str(clip.get("text") or "").strip(), clip, []
        return "", None, [f"text clip index not found or invalid: {idx}"]
    return "", None, ["provide text, script, text_clip_id, clip_id, or clip_index"]


def _tts_placement_from_body(body: dict[str, Any], source_clip: dict[str, Any] | None) -> dict[str, Any]:
    placement = copy.deepcopy(body.get("placement")) if isinstance(body.get("placement"), dict) else {}
    for key in (
        "add_audio_clip", "audio_track", "start_at", "timeline_start",
        "import_srt_as_text", "subtitle_track", "replace_subtitles",
        "replace_source_text", "replace_subtitles_scope", "keep_source_text",
        "text_style", "save_current",
    ):
        if key in body:
            placement[key] = body[key]
    if placement.get("timeline_start", placement.get("start_at", None)) in (None, "") and source_clip:
        placement["timeline_start"] = source_clip.get("start_at", source_clip.get("timeline_start", 0.0))
    placement.setdefault("add_audio_clip", True)
    placement.setdefault("import_srt_as_text", False)
    return placement


def _handle_tts_timeline_generate_plan(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    project, base_errors = _project_from_body(body, allow_empty=True, require_sources=False)
    project_dir = _project_dir_from_body(body)
    text, source_clip, text_errors = _tts_text_from_project(project, body)
    placement = _tts_placement_from_body(body, source_clip)
    policy = bridge_tts_settings.normalize_project_tts(
        {"asset_policy": body.get("asset_policy")}
        if isinstance(body.get("asset_policy"), dict)
        else project.get("tts") if isinstance(project.get("tts"), dict) else {}
    )["asset_policy"]
    request = copy.deepcopy(body)
    request["text"] = text
    if isinstance(project.get("tts"), dict) and "project_tts" not in request and "tts" not in request:
        request["project_tts"] = project["tts"]
    if bool(placement.get("import_srt_as_text")):
        request["generate_srt"] = True
    dryrun = None
    warnings: list[str] = []
    if text:
        dryrun, warnings = _safe_tts_call("TTS timeline generation dry-run", lambda: bridge_tts_providers.dryrun(request))
    errors = list(base_errors) + list(text_errors)
    target_directory = str(policy.get("directory") or "media/tts")
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "will_generate_file": False,
        "will_mutate_project": False,
        "text_len": len(text),
        "source_clip_id": str((source_clip or {}).get("id") or ""),
        "request": request,
        "dryrun": dryrun,
        "placement": {
            "add_audio_clip": bool(placement.get("add_audio_clip", True)),
            "audio_track": placement.get("audio_track"),
            "timeline_start": placement.get("timeline_start", placement.get("start_at", 0.0)),
            "import_srt_as_text": bool(placement.get("import_srt_as_text")),
            "subtitle_track": placement.get("subtitle_track", 0),
            "replace_subtitles": bool(placement.get("replace_subtitles")),
        },
        "asset_policy": policy,
        "project_dir": str(project_dir) if project_dir else "",
        "target_directory": target_directory,
        "would_copy_to_project": bool(project_dir and policy.get("save_generated_to_project", True)),
    }


def _handle_tts_assets_audit(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    request = copy.deepcopy(body)
    request.pop("delete_orphans", None)
    request.pop("cleanup", None)
    try:
        return bridge_tts_workflow.audit_tts_assets(request, delete_orphans=False)
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)]}


def _handle_tts_generate_plan(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    request = copy.deepcopy(body)
    project = request.get("project") if isinstance(request.get("project"), dict) else {}
    if isinstance(project.get("tts"), dict) and "project_tts" not in request and "tts" not in request:
        request["project_tts"] = project["tts"]
    text = str(request.get("text") or request.get("script") or "").strip()
    if not text and request.get("text_clip_id") and isinstance(project, dict):
        clips = ((project.get("timeline") or {}).get("clips") or [])
        for clip in clips:
            if isinstance(clip, dict) and str(clip.get("id") or "") == str(request.get("text_clip_id")):
                text = str(clip.get("text") or "").strip()
                break
    if not text:
        return {
            "ok": False,
            "errors": ["text or text_clip_id with project text is required"],
            "will_generate_file": False,
        }
    request["text"] = text
    try:
        dryrun = bridge_tts_providers.dryrun(request)
        return {
            "ok": True,
            "will_generate_file": False,
            "request": request,
            "dryrun": dryrun,
        }
    except Exception as exc:
        return {
            "ok": True,
            "will_generate_file": False,
            "request": request,
            "warnings": [str(exc)],
        }


def _handle_creator_suite_companions(args: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "catalog": bridge_suite_companions.companion_catalog()}


def _handle_omni_status(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.status(args if isinstance(args, dict) else {})


def _handle_omni_capabilities(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.capabilities(args if isinstance(args, dict) else {})


def _handle_omni_workflows(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.read_endpoint("/api/workflows", args if isinstance(args, dict) else {})


def _handle_omni_outputs(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.read_endpoint("/api/outputs", args if isinstance(args, dict) else {})


def _handle_omni_outputs_import_plan(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    plan = bridge_omni_tools.output_import_plan(body)
    if not plan.get("clips") or not isinstance(body.get("project"), dict):
        return plan
    preview = _handle_clips_add_preview({
        "project": body.get("project"),
        "clips": plan.get("clips"),
        "track": body.get("track"),
        "timeline_start": body.get("timeline_start", body.get("start_at")),
        "ensure_tracks": body.get("ensure_tracks", True),
        "require_sources": False,
    })
    out = copy.deepcopy(plan)
    out["clip_add_preview"] = {
        "ok": bool(preview.get("ok")),
        "errors": preview.get("errors") or [],
        "added_ids": preview.get("added_ids") or [],
        "clip_count": preview.get("clip_count") or 0,
        "project": preview.get("project"),
    }
    return out


def _handle_omni_jobs(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.read_endpoint("/api/jobs", args if isinstance(args, dict) else {})


def _handle_omni_comfy_instances(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.read_endpoint("/api/comfy/instances", args if isinstance(args, dict) else {})


def _handle_omni_ace_step_status(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.read_endpoint("/api/ace_step/status", args if isinstance(args, dict) else {})


def _handle_omni_audio_lab_status(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.read_endpoint("/api/audio_lab/status", args if isinstance(args, dict) else {})


def _handle_omni_workflow_run_plan(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.workflow_run_plan(args if isinstance(args, dict) else {})


def _handle_omni_ace_step_generate_plan(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.generation_plan("ace_step", args if isinstance(args, dict) else {})


def _handle_omni_audio_lab_generate_plan(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.generation_plan("audio_lab", args if isinstance(args, dict) else {})


def _handle_omni_devices(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.read_endpoint("/api/devices", args if isinstance(args, dict) else {})


def _handle_omni_gpu_place(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.gpu_placement(args if isinstance(args, dict) else {})


def _handle_omni_model_manage(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    return bridge_omni_tools.execute_action(str(body.get("operation") or ""), body)


def _handle_omni_generate(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    return bridge_omni_tools.execute_action(str(body.get("operation") or ""), body)


def _handle_omni_job_cancel(args: dict[str, Any]) -> dict[str, Any]:
    return bridge_omni_tools.execute_action("job_cancel", args if isinstance(args, dict) else {})


def _handle_tq_server_probe(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    profile = body.get("profile") if isinstance(body.get("profile"), dict) else {"provider": "tq_server"}
    return bridge_llm_providers.tq_server_probe(profile, api_key=str(body.get("api_key") or ""))


def _float_arg(args: dict[str, Any], name: str, default: float, lo: float, hi: float) -> float:
    try:
        value = float(args.get(name, default))
    except (TypeError, ValueError):
        value = default
    if not math.isfinite(value):
        value = default
    return max(lo, min(hi, value))


def _handle_audio_generate_plan(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    random_mode = bool(body.get("random") or body.get("generate_random"))
    request: dict[str, Any] = {
        "duration": round(_float_arg(body, "duration", 30.0, 0.5, 3600.0), 3),
    }
    for key in ("style", "style_id", "tempo", "seed", "key", "name", "filename", "family",
                "mood", "energy", "brightness"):
        if body.get(key) not in (None, ""):
            request[key] = body.get(key)
    if isinstance(body.get("finish"), dict):
        request["finish"] = copy.deepcopy(body["finish"])
    route = "POST /api/audio/generate_random" if random_mode else "POST /api/audio/generate"
    if not random_mode and not str(request.get("style") or request.get("style_id") or "").strip():
        return {"ok": False, "errors": ["style is required unless random is true"], "route": route}
    return {
        "ok": True,
        "route": route,
        "request": request,
        "will_generate_file": False,
    }


def _handle_beats_manual(args: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "beat_map": bridge_beats.manual_beat_map(args if isinstance(args, dict) else {})}


def _handle_beats_analyze(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    ref = str(body.get("ref") or "")
    path = ""
    if ref:
        path = resolve_ref(ref) or ""
        if not path:
            return {"ok": False, "errors": ["unknown ref"]}
    else:
        path = str(body.get("path") or "")
        err = bridge_tools._input_path_error(path)
        if err:
            return {"ok": False, "errors": [err]}
        path = to_wsl_path(path)
    payload = dict(body, path=path)
    try:
        beat_map = bridge_beats.analyze_audio_beats(payload)
        return {
            "ok": True,
            "ref": ref,
            "path": "" if ref else path,
            "cached": bool(beat_map.get("cached")),
            "cache_key": beat_map.get("cache_key", ""),
            "beat_map": beat_map,
        }
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)]}


def _handle_beat_reactors_preview(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    project, base_errors = _project_from_body(body, allow_empty=True, require_sources=False)
    apply_body = dict(body, project=project)
    normalized, errors, meta = bridge_project.apply_beat_reactors(
        project,
        apply_body,
        project_dir=_project_dir_from_body(body),
    )
    return {"ok": not errors, "errors": errors, "base_errors": base_errors, "project": normalized, **meta}


def _timeline_duration(clips: list[Any]) -> float:
    end = 0.0
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        start_at = _float_arg(clip, "start_at", 0.0, 0.0, 24 * 3600.0)
        start = _float_arg(clip, "start", 0.0, 0.0, 24 * 3600.0)
        if clip.get("end") in (None, ""):
            duration = _float_arg(clip, "duration", 0.0, 0.0, 24 * 3600.0)
        else:
            duration = max(0.0, _float_arg(clip, "end", start, 0.0, 24 * 3600.0) - start)
        end = max(end, start_at + duration)
    return round(end, 3)


def _handle_render_estimate(args: dict[str, Any]) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    project, errors = _project_from_body(
        body,
        allow_empty=False,
        require_sources=bool(body.get("require_sources", False)),
    )
    if errors:
        return {"ok": False, "errors": errors}
    try:
        payload = bridge_project.project_to_render_payload(project, project_dir=_project_dir_from_body(body))
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "project": project}
    clips = payload.get("clips") or []
    output = payload.get("output") or {}
    return {
        "ok": True,
        "will_render": False,
        "clip_count": len(clips),
        "transition_count": len(payload.get("transitions") or []),
        "timeline_duration": _timeline_duration(clips),
        "output": {
            "width": output.get("width"),
            "height": output.get("height"),
            "fps": output.get("fps"),
            "filename": output.get("filename"),
            "fit_mode": output.get("fit_mode"),
            "acceleration": output.get("acceleration"),
        },
    }


TOOL_HANDLERS: dict[str, ToolHandler] = {
    "project.catalog": _handle_project_catalog,
    "project.validate": _handle_project_validate,
    "project.patch.preview": _handle_project_patch_preview,
    "project.clips.add.preview": _handle_clips_add_preview,
    "media.refs": _handle_media_refs,
    "tts.dryrun": _handle_tts_dryrun,
    "tts.status": _handle_tts_status,
    "tts.providers": _handle_tts_providers,
    "tts.defaults": _handle_tts_defaults,
    "tts.models": _handle_tts_models,
    "tts.devices": _handle_tts_devices,
    "tts.gpu.place": _handle_tts_gpu_place,
    "tts.model.manage": _handle_tts_model_manage,
    "tts.voices": _handle_tts_voices,
    "tts.schema": _handle_tts_schema,
    "tts.model.capabilities": _handle_tts_model_capabilities,
    "tts.model.voices": _handle_tts_model_voices,
    "tts.jobs": _handle_tts_jobs,
    "tts.job.status": _handle_tts_job_status,
    "tts.generate.plan": _handle_tts_generate_plan,
    "tts.timeline.generate.plan": _handle_tts_timeline_generate_plan,
    "tts.assets.audit": _handle_tts_assets_audit,
    "creator_suite.companions": _handle_creator_suite_companions,
    "omni.status": _handle_omni_status,
    "omni.capabilities": _handle_omni_capabilities,
    "omni.workflows": _handle_omni_workflows,
    "omni.outputs": _handle_omni_outputs,
    "omni.outputs.import.plan": _handle_omni_outputs_import_plan,
    "omni.jobs": _handle_omni_jobs,
    "omni.comfy.instances": _handle_omni_comfy_instances,
    "omni.ace_step.status": _handle_omni_ace_step_status,
    "omni.audio_lab.status": _handle_omni_audio_lab_status,
    "omni.workflow.run.plan": _handle_omni_workflow_run_plan,
    "omni.ace_step.generate.plan": _handle_omni_ace_step_generate_plan,
    "omni.audio_lab.generate.plan": _handle_omni_audio_lab_generate_plan,
    "omni.devices": _handle_omni_devices,
    "omni.gpu.place": _handle_omni_gpu_place,
    "omni.model.manage": _handle_omni_model_manage,
    "omni.generate": _handle_omni_generate,
    "omni.job.cancel": _handle_omni_job_cancel,
    "tq_server.probe": _handle_tq_server_probe,
    "audio.generate.plan": _handle_audio_generate_plan,
    "beats.manual.preview": _handle_beats_manual,
    "beats.analyze.preview": _handle_beats_analyze,
    "beat_reactors.apply.preview": _handle_beat_reactors_preview,
    "render.estimate": _handle_render_estimate,
}


def execute_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    tool_name = str(name or "").strip()
    handler = TOOL_HANDLERS.get(tool_name)
    if not handler:
        return {
            "ok": False,
            "tool": tool_name,
            "mutated_project": False,
            "errors": [f"unknown orchestrator tool: {tool_name}"],
        }
    body = args if isinstance(args, dict) else {}
    try:
        result = handler(copy.deepcopy(body))
        ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
        return {
            "ok": ok,
            "tool": tool_name,
            "mutated_project": False,
            "result": result,
        }
    except Exception as exc:
        return {
            "ok": False,
            "tool": tool_name,
            "mutated_project": False,
            "errors": [str(exc)],
        }
