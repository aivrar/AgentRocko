"""Generated-contract-backed OpenAPI/schema builder extracted from bridge.py."""
from __future__ import annotations

import re

import bridge_http
from bridge_api_ai_xai_contract import (
    ai_xai_openapi_overrides as _ai_xai_openapi_overrides,
    job_path_parameters as _ai_job_path_parameters,
)


def _route_inventory_payload() -> dict:
    return bridge_http.route_inventory_payload()

def _clips_add_openapi_operation() -> dict:
    return {
        "summary": "Append timeline clips to a project",
        "description": (
            "Adds one clip or a batch of clips to a project, normalizes the "
            "timeline, optionally creates missing tracks, and can persist the "
            "result as the current or a named project."
        ),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "project": {
                                "type": "object",
                                "description": "Inline project object to mutate.",
                            },
                            "name": {
                                "type": "string",
                                "description": "Named project to load or save.",
                            },
                            "path": {
                                "type": "string",
                                "description": "Project JSON path to load.",
                            },
                            "clip": {
                                "type": "object",
                                "description": "Single clip to append.",
                            },
                            "clips": {
                                "type": "array",
                                "items": {"type": "object"},
                                "description": "Batch of clips to append.",
                            },
                            "clip_defaults": {
                                "type": "object",
                                "description": "Defaults merged into every clip before normalization.",
                            },
                            "tracks": {
                                "type": "array",
                                "items": {"type": "object"},
                                "description": "Track definitions to merge before clips are appended.",
                            },
                            "track": {
                                "description": "Default track for clips that do not specify one.",
                                "oneOf": [{"type": "integer"}, {"type": "number"}, {"type": "string"}],
                            },
                            "timeline_start": {
                                "type": "number",
                                "description": "Default timeline placement for clips that do not specify it.",
                            },
                            "ensure_tracks": {
                                "type": "boolean",
                                "default": True,
                                "description": "Create missing text, video, or audio tracks for the added clips.",
                            },
                            "require_sources": {
                                "type": "boolean",
                                "default": False,
                                "description": "Validate that referenced media files exist.",
                            },
                            "save_current": {
                                "type": "boolean",
                                "default": False,
                                "description": "Persist the result to projects/current_project.json.",
                            },
                            "expected_change_token": {
                                "type": "string",
                                "description": "Optional current-project compare-and-swap guard.",
                            },
                            "save": {
                                "type": "boolean",
                                "default": False,
                                "description": "Persist the result as a named project.",
                            },
                            "expected_revision": {
                                "type": "integer",
                                "description": "Revision guard for named-project saves.",
                            },
                        },
                        "oneOf": [
                            {"required": ["clip"]},
                            {"required": ["clips"]},
                        ],
                    },
                    "examples": {
                        "videoClip": {
                            "summary": "Add a video clip with track-level adjustments",
                            "value": {
                                "project": {
                                    "name": "api-build",
                                    "timeline": {"tracks": [], "clips": []},
                                    "output": {"width": 1280, "height": 720, "fps": 30},
                                },
                                "tracks": [{
                                    "track": 1,
                                    "type": "video",
                                    "volume": 0.8,
                                    "normalize": True,
                                    "normalize_target": -16,
                                    "quality": "voice",
                                    "opacity": 0.85,
                                    "blend_mode": "screen",
                                }],
                                "clip": {
                                    "id": "api_video_001",
                                    "type": "video",
                                    "path": "E:/media/input.mp4",
                                    "track": 1,
                                    "in_time": 0,
                                    "out_time": 3.5,
                                    "timeline_start": 0,
                                },
                            },
                        },
                    },
                },
            },
        },
        "responses": {
            "200": {"description": "Project normalized and clips added."},
            "400": {"description": "Malformed request or validation errors."},
            "409": {"description": "Named project revision conflict."},
        },
    }


def _project_catalog_openapi_operation() -> dict:
    return {
        "summary": "Return timeline/effects/project editing catalog",
        "description": (
            "Machine-readable catalog for API clients that need parity with the "
            "UI editing surface: effect types, effect parameters, presets, stack "
            "presets, keyframe targets, beat-reactor targets, transitions, "
            "track controls, background controls, and output options."
        ),
        "responses": {
            "200": {"description": "Project API catalog."},
        },
    }


def _project_save_openapi_operation() -> dict:
    return {
        "summary": "Save a named editable project",
        "description": (
            "Persists an inline project or the current project under a reviewed "
            "name. Use expected_revision for compare-and-swap updates. Set "
            "import_media=false for a metadata-only snapshot and "
            "require_sources=false when intentionally preserving an incomplete "
            "or offline project whose media is not currently available."
        ),
        "requestBody": {
            "required": False,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "project": {
                                "type": "object",
                                "description": "Inline project; defaults to the current project.",
                            },
                            "name": {
                                "type": "string",
                                "description": "Destination project name.",
                            },
                            "expected_revision": {
                                "type": "integer",
                                "description": "Revision guard for the destination project.",
                            },
                            "import_media": {
                                "type": "boolean",
                                "default": True,
                                "description": "Copy referenced media into the named project.",
                            },
                            "require_sources": {
                                "type": "boolean",
                                "default": True,
                                "description": (
                                    "Require every non-text clip source to be present and valid. "
                                    "Disable only for deliberate metadata/offline snapshots."
                                ),
                            },
                            "source": {
                                "type": "string",
                                "description": "Optional caller/provenance label.",
                            },
                        },
                    },
                },
            },
        },
        "responses": {
            "200": {"description": "Named project saved."},
            "400": {"description": "Malformed request or project validation error."},
            "409": {"description": "Named project revision conflict."},
        },
    }


def _project_current_post_openapi_operation() -> dict:
    return {
        "summary": "Replace the current scratch project",
        "description": (
            "Persists the current editable scratch project. Browser autosaves should "
            "send the change_token returned by GET or a prior POST as "
            "expected_change_token so a stale UI cannot overwrite a newer external/API edit. "
            "External controllers may omit the guard for an intentional replacement."
        ),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "project": {"type": "object"},
                            "expected_change_token": {"type": "string"},
                            "source": {"type": "string"},
                        },
                    },
                },
            },
        },
        "responses": {
            "200": {"description": "Current project saved with a new change_token."},
            "400": {"description": "Malformed request or project validation error."},
            "409": {"description": "Current project changed since expected_change_token."},
        },
    }


def _project_patch_openapi_operation() -> dict:
    return {
        "summary": "Atomically patch a project through validated JSON-pointer operations",
        "description": (
            "Applies add/set/replace/remove/merge operations to a supplied, named, "
            "path-loaded, or current project, then runs the normal project validator. "
            "This is the granular parity endpoint for scripted timeline builds: use "
            "it to set clip placement, transforms, keyframes, fades, track controls, "
            "effects, beat reactors, background settings, and output settings."
        ),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "project": {
                                "type": "object",
                                "description": "Inline project object to patch.",
                            },
                            "name": {
                                "type": "string",
                                "description": "Named project to load or save.",
                            },
                            "path": {
                                "type": "string",
                                "description": "Project JSON path to load.",
                            },
                            "patch": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "required": ["op", "path"],
                                    "properties": {
                                        "op": {
                                            "enum": ["add", "set", "replace", "remove", "merge"],
                                        },
                                        "path": {
                                            "type": "string",
                                            "description": "JSON pointer path, for example /timeline/clips/0/effects/0/strength.",
                                        },
                                        "value": {
                                            "description": "Value for add/set/replace/merge.",
                                        },
                                    },
                                },
                            },
                            "operations": {
                                "type": "array",
                                "items": {"type": "object"},
                                "description": "Alias for patch.",
                            },
                            "require_sources": {
                                "type": "boolean",
                                "default": False,
                            },
                            "save_current": {
                                "type": "boolean",
                                "default": False,
                            },
                            "expected_change_token": {
                                "type": "string",
                                "description": "Optional current-project compare-and-swap guard when save_current=true.",
                            },
                            "save": {
                                "type": "boolean",
                                "default": False,
                            },
                            "expected_revision": {
                                "type": "integer",
                            },
                        },
                        "oneOf": [
                            {"required": ["patch"]},
                            {"required": ["operations"]},
                        ],
                    },
                    "examples": {
                        "effectStrength": {
                            "summary": "Tune a selected clip effect",
                            "value": {
                                "name": "music-video",
                                "patch": [
                                    {
                                        "op": "set",
                                        "path": "/timeline/clips/0/effects/0/strength",
                                        "value": 1.35,
                                    }
                                ],
                                "save": True,
                                "expected_revision": 4,
                            },
                        },
                        "addTrackEffect": {
                            "summary": "Add a global track effect",
                            "value": {
                                "project": {
                                    "timeline": {
                                        "tracks": [{"track": 1, "type": "video"}],
                                        "clips": [],
                                    }
                                },
                                "patch": [
                                    {
                                        "op": "add",
                                        "path": "/timeline/tracks/0/effects/-",
                                        "value": {
                                            "type": "chromatic_aberration",
                                            "strength": 1.0,
                                            "offset": 14,
                                        },
                                    }
                                ],
                            },
                        },
                    },
                },
            },
        },
        "responses": {
            "200": {"description": "Project patched and normalized."},
            "400": {"description": "Malformed request, invalid patch, or validation errors."},
            "409": {"description": "Named project revision conflict."},
        },
    }


def _beats_manual_openapi_operation() -> dict:
    return {
        "summary": "Create a manual BPM beat map",
        "description": (
            "Builds deterministic beat timing from bpm, offset, duration, and "
            "time_signature. This is the Phase 1 source format used by manual "
            "beat reactors during render."
        ),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "bpm": {"type": "number", "minimum": 20, "maximum": 320},
                            "offset": {"type": "number"},
                            "duration": {"type": "number", "minimum": 0},
                            "time_signature": {
                                "type": "array",
                                "minItems": 2,
                                "maxItems": 2,
                                "items": {"type": "integer"},
                            },
                            "max_beats": {"type": "integer", "minimum": 1},
                            "source": {
                                "type": "object",
                                "description": "Optional beat_source object. Top-level duration/max_beats may override it.",
                            },
                        },
                    },
                    "examples": {
                        "manual128": {
                            "summary": "128 BPM, four bars at 4/4",
                            "value": {
                                "id": "beat_src_manual_128",
                                "bpm": 128,
                                "offset": 0,
                                "duration": 7.5,
                                "time_signature": [4, 4],
                            },
                        },
                    },
                },
            },
        },
        "responses": {
            "200": {"description": "Beat map generated."},
            "400": {"description": "Malformed request."},
        },
    }


def _beats_analyze_openapi_operation() -> dict:
    return {
        "summary": "Analyze an audio file into a beat map",
        "description": (
            "Streams bounded mono PCM from the resolved portable FFmpeg into a "
            "versioned onset-energy detector and identity/settings cache. The "
            "client may supply analysis_id, then poll or cancel its live job."
        ),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "ref": {
                                "type": "string",
                                "description": "Registered media reference for an audio clip.",
                            },
                            "path": {
                                "type": "string",
                                "description": "Local audio path. Only local files are accepted.",
                            },
                            "settings": {
                                "type": "object",
                                "properties": {
                                    "algorithm": {"enum": ["onset_energy_v1"]},
                                    "sensitivity": {"type": "number", "minimum": 0, "maximum": 1},
                                    "min_interval": {"type": "number", "minimum": 0.05, "maximum": 2},
                                    "frequency_focus": {"enum": ["full", "low", "mid", "high"]},
                                },
                            },
                            "source": {
                                "type": "object",
                                "description": "Optional beat_source metadata to echo through normalization.",
                            },
                            "max_beats": {"type": "integer", "minimum": 1},
                            "analysis_id": {
                                "type": "string",
                                "maxLength": 64,
                                "description": "Optional client-generated ID used for progress and cancellation.",
                            },
                            "max_seconds": {
                                "type": "number",
                                "minimum": 0.1,
                                "maximum": 1800,
                            },
                            "timeout_seconds": {
                                "type": "number",
                                "minimum": 1,
                                "maximum": 1800,
                            },
                        },
                        "oneOf": [
                            {"required": ["ref"]},
                            {"required": ["path"]},
                        ],
                    },
                    "examples": {
                        "analyzeRef": {
                            "summary": "Analyze a dropped audio clip",
                            "value": {
                                "ref": "media_abc123",
                                "settings": {
                                    "sensitivity": 0.65,
                                    "min_interval": 0.18,
                                    "frequency_focus": "full",
                                },
                            },
                        },
                    },
                },
            },
        },
        "responses": {
            "200": {"description": "Beat map generated or read from cache."},
            "400": {"description": "Malformed request."},
            "409": {"description": "Analysis was canceled."},
            "422": {"description": "Input or duration limit exceeded."},
            "429": {"description": "Memory-derived analysis admission is full."},
            "504": {"description": "End-to-end wall-clock limit expired; active FFmpeg was terminated."},
            "404": {"description": "Unknown media ref."},
        },
    }


def _beat_reactors_apply_openapi_operation() -> dict:
    return {
        "summary": "Apply or clear beat reactors on a project",
        "description": (
            "Applies a beat reactor preset/source to a supplied project, a named "
            "project, the background, a target track, or one or more clip ids. Preview-only by "
            "default; supports save_current=true or save=true with expected_revision."
        ),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "project": {"type": "object"},
                            "name": {"type": "string"},
                            "path": {"type": "string"},
                            "project_path": {"type": "string"},
                            "scope": {"enum": ["clip", "track", "project", "background"]},
                            "action": {"enum": ["apply", "set", "clear"]},
                            "clip_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "target_clip_id": {"type": "string"},
                            "target_track": {"type": "integer", "minimum": 0},
                            "track": {"type": "integer", "minimum": 0},
                            "preset": {"type": "string"},
                            "source_id": {"type": "string"},
                            "source": {"type": "object"},
                            "source_mode": {"enum": ["manual_bpm", "audio_clip", "audio_track", "generated", "mix"]},
                            "bpm": {"type": "number", "minimum": 20, "maximum": 320},
                            "offset": {"type": "number"},
                            "duration": {"type": "number", "minimum": 0},
                            "mix_mode": {"enum": ["override_track", "stack"]},
                            "replace": {"type": "boolean"},
                            "reactor": {"type": "object"},
                            "save_current": {"type": "boolean"},
                            "save": {"type": "boolean"},
                            "expected_revision": {"type": "integer"},
                        },
                    },
                    "examples": {
                        "clipOverride": {
                            "summary": "Apply a clip-only override",
                            "value": {
                                "project": {"timeline": {"clips": []}},
                                "scope": "clip",
                                "clip_ids": ["clip_001", "clip_002"],
                                "preset": "club_flash",
                                "bpm": 128,
                                "offset": 0,
                                "mix_mode": "override_track",
                            },
                        },
                    },
                },
            },
        },
        "responses": {
            "200": {"description": "Project normalized with beat reactors applied or cleared."},
            "400": {"description": "Malformed request or validation errors."},
            "409": {"description": "Named project revision conflict."},
        },
    }


def _json_operation(summary: str, description: str = "",
                    request_schema: dict | None = None,
                    responses: dict | None = None,
                    parameters: list[dict] | None = None) -> dict:
    operation: dict = {
        "summary": summary,
        "description": description or summary,
        "responses": responses or {"200": {"description": "OK"}},
    }
    if parameters:
        operation["parameters"] = parameters
    if request_schema is not None:
        operation["requestBody"] = {
            "required": True,
            "content": {"application/json": {"schema": request_schema}},
        }
    return operation


def _ai_profile_openapi_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "name": {"type": "string"},
            "provider": {
                "type": "string",
                "enum": [
                    "openai_compat", "openai_api", "lm_studio", "llama_cpp", "openrouter",
                    "xai_api", "tq_server", "codex_sdk", "grok_build",
                ],
            },
            "base_url": {"type": "string"},
            "model": {"type": "string"},
            "credential_ref": {
                "type": "string",
                "description": "Backend credential reference such as env:OPENAI_API_KEY. Raw keys are request-only.",
            },
            "allow_local_url": {"type": "boolean"},
            "max_concurrency": {"type": "integer", "minimum": 1, "maximum": 16},
            "timeout_seconds": {"type": "integer", "minimum": 5, "maximum": 900},
            "structured_output_mode": {
                "type": "string",
                "enum": ["auto", "json_schema", "json_object", "prompt_json", "off"],
            },
            "sandbox": {
                "type": "string",
                "enum": ["read_only", "workspace_write", "full_access"],
                "description": "Codex SDK sandbox mode. Ignored by HTTP providers.",
            },
            "thread_mode": {
                "type": "string",
                "enum": ["new_per_request", "resume_project", "new_per_subagent"],
                "description": "Agent thread lifecycle policy. Ignored by HTTP providers.",
            },
            "approval_mode": {
                "type": "string",
                "enum": ["auto_review", "never", "on_request", "on_failure"],
                "description": "Codex SDK approval policy when supported by the installed SDK.",
            },
            "cwd": {"type": "string", "description": "Optional agent working directory."},
            "codex_bin": {"type": "string", "description": "Advanced Codex executable override."},
            "grok_bin": {"type": "string", "description": "Managed E-local Grok Build executable override."},
            "extra_headers": {"type": "object"},
            "params": {"type": "object"},
        },
    }


def _ai_route_target_openapi_schema() -> dict:
    return {
        "type": "object",
        "required": ["profile_id"],
        "properties": {
            "profile_id": {"type": "string", "maxLength": 80},
            "model_override": {"type": "string", "maxLength": 160},
            "fallback_profile_ids": {
                "type": "array",
                "maxItems": 4,
                "items": {"type": "string", "maxLength": 80},
            },
            "requirements": {
                "type": "object",
                "properties": {
                    "min_context_tokens": {"type": "integer", "minimum": 0, "maximum": 2097152},
                    "structured_output": {"type": "boolean"},
                    "tool_calls": {"type": "boolean"},
                    "provider_class": {
                        "type": "string",
                        "enum": ["any", "local", "online", "companion", "agent"],
                    },
                },
            },
            "options_override": {
                "type": "object",
                "description": "Bounded allowlist: temperature, top_p, max_tokens, and seed.",
            },
        },
    }


def _video_build_plan_openapi_schema() -> dict:
    return {
        "type": "object",
        "required": [
            "schema", "version", "intent", "project_patch", "tts_jobs",
            "audio_jobs", "beat_jobs", "effect_jobs", "apply_safety",
        ],
        "properties": {
            "schema": {"type": "string", "enum": ["vme.ai.video_build_plan"]},
            "version": {"type": "integer", "enum": [1]},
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
                        "op": {"enum": ["add", "set", "replace", "remove", "merge"]},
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
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "apply_safety": {
                "type": "object",
                "properties": {
                    "requires_confirmation": {"type": "boolean"},
                    "destructive": {"type": "boolean"},
                    "missing_assets": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    }


def _ai_tool_path_parameters() -> list[dict]:
    return [{
        "name": "tool_id",
        "in": "path",
        "required": True,
        "schema": {"type": "string"},
    }]


def _ai_openapi_overrides() -> dict[tuple[str, str], dict]:
    profile_schema = _ai_profile_openapi_schema()
    route_target_schema = _ai_route_target_openapi_schema()
    plan_schema = _video_build_plan_openapi_schema()
    project_schema = {"type": "object", "description": "Inline Video Maker Editor project JSON."}
    one_shot_key = {
        "type": "string",
        "description": "Request-only key. The bridge never returns or stores this value.",
    }
    overrides = {
        ("/api/ai/providers", "get"): _json_operation(
            "List AI provider metadata",
            "Returns static provider metadata for HTTP, companion, Codex SDK, Grok Build, and xAI API profiles.",
        ),
        ("/api/ai/defaults", "get"): _json_operation(
            "Read global AI defaults",
            "Returns normalized version-2 app-wide connection/routing settings plus migration, backup-recovery, and newer-version status.",
        ),
        ("/api/ai/defaults", "post"): _json_operation(
            "Save global AI defaults",
            "Validates and atomically saves version-2 app-wide connection/routing settings while rotating the previous valid file to .bak.",
            {
                "type": "object",
                "properties": {
                    "version": {"type": "integer", "enum": [2]},
                    "settings": {"type": "object"},
                    "active_profile_id": {"type": "string"},
                    "profiles": {"type": "array", "items": profile_schema},
                    "providers": {"type": "object"},
                    "active_routing_preset_id": {"type": "string", "maxLength": 80},
                    "routing_presets": {
                        "type": "array",
                        "maxItems": 32,
                        "items": {
                            "type": "object",
                            "required": ["id", "routes"],
                            "properties": {
                                "id": {"type": "string", "maxLength": 80},
                                "name": {"type": "string", "maxLength": 80},
                                "description": {"type": "string", "maxLength": 500},
                                "routes": {"type": "object"},
                            },
                        },
                    },
                },
            },
            {"200": {"description": "Settings saved."}, "400": {"description": "Malformed settings."}},
        ),
        ("/api/ai/credentials/session", "get"): _json_operation(
            "Read local session credential presence",
            "Returns profile IDs and presence/source metadata only; credential values and environment names are never returned.",
            parameters=[{
                "name": "profile_id",
                "in": "query",
                "required": False,
                "schema": {"type": "string", "maxLength": 80},
            }],
        ),
        ("/api/ai/credentials/session", "post"): _json_operation(
            "Set or replace a process-lifetime profile credential",
            "Stores one credential in memory until it is cleared or the local app exits. The value is never echoed or persisted.",
            {
                "type": "object",
                "required": ["profile_id", "credential"],
                "properties": {
                    "profile_id": {"type": "string", "maxLength": 80},
                    "credential": {"type": "string", "maxLength": 16384, "writeOnly": True},
                },
            },
            {"200": {"description": "Credential presence metadata."}, "400": {"description": "Invalid profile ID or empty/oversized credential."}},
        ),
        ("/api/ai/credentials/session/clear", "post"): _json_operation(
            "Clear a process-lifetime profile credential",
            "Removes the in-memory value for one profile without changing its saved environment reference.",
            {
                "type": "object",
                "required": ["profile_id"],
                "properties": {"profile_id": {"type": "string", "maxLength": 80}},
            },
            {"200": {"description": "Cleared status."}, "400": {"description": "Invalid profile ID."}},
        ),
        ("/api/ai/routing/resolve", "post"): _json_operation(
            "Preview AI routing without making provider calls",
            (
                "Resolves one stage or the standard orchestration stages using optional "
                "in-memory settings/project overrides. Responses contain redacted profile "
                "summaries and capability status is explicitly marked unprobed."
            ),
            {
                "type": "object",
                "properties": {
                    "global_settings": {"type": "object"},
                    "project_ai": {"type": "object"},
                    "stage": {"type": "string", "enum": ["director", "specialists", "critic", "synthesis"]},
                    "role": {"type": "string", "maxLength": 96},
                    "roles": {"type": "array", "maxItems": 32, "items": {"type": "string"}},
                    "request_route": route_target_schema,
                    "request_routing": {"type": "object"},
                },
            },
            {
                "200": {"description": "Deterministic redacted route preview; inspect the body ok/errors fields."},
                "400": {"description": "Malformed request shape."},
            },
        ),
        ("/api/ai/providers/test", "post"): _json_operation(
            "Test an AI provider profile",
            "Lists models for an inline profile using an optional request-only API key.",
            {
                "type": "object",
                "properties": {
                    "profile": profile_schema,
                    "api_key": one_shot_key,
                    "key": one_shot_key,
                    "credential_value": one_shot_key,
                },
            },
            {"200": {"description": "Provider test result."}, "502": {"description": "Provider request failed."}},
        ),
        ("/api/ai/models", "get"): _json_operation(
            "List AI models",
            "Lists models for the active profile, a profile_id, or profile fields supplied as query parameters.",
            parameters=[
                {"name": "profile_id", "in": "query", "schema": {"type": "string"}},
                {"name": "provider", "in": "query", "schema": {"type": "string"}},
                {"name": "base_url", "in": "query", "schema": {"type": "string"}},
                {"name": "allow_local_url", "in": "query", "schema": {"type": "boolean"}},
            ],
            responses={"200": {"description": "Normalized model list."}},
        ),
        ("/api/ai/runtime/status", "get"): _json_operation(
            "Probe AI runtime status",
            "Probes a provider profile for model list, dynamic endpoint props, modalities, context, slots, and state.",
            parameters=[
                {"name": "profile_id", "in": "query", "schema": {"type": "string"}},
                {"name": "provider", "in": "query", "schema": {"type": "string"}},
                {"name": "base_url", "in": "query", "schema": {"type": "string"}},
                {"name": "model", "in": "query", "schema": {"type": "string"}},
                {"name": "allow_local_url", "in": "query", "schema": {"type": "boolean"}},
                {"name": "previous_fingerprint", "in": "query", "schema": {"type": "string"}},
            ],
            responses={"200": {"description": "Provider runtime status."}},
        ),
        ("/api/ai/runtime/status", "post"): _json_operation(
            "Probe AI runtime status",
            "Probes an inline provider profile for model list, dynamic endpoint props, modalities, context, slots, and state.",
            {
                "type": "object",
                "properties": {
                    "profile": profile_schema,
                    "api_key": one_shot_key,
                    "previous_fingerprint": {"type": "string"},
                },
            },
            {"200": {"description": "Provider runtime status."}},
        ),
        ("/api/ai/compatibility/probe", "post"): _json_operation(
            "Probe AI compatibility",
            "Runs non-mutating probes for json_schema, json_object, prompt JSON fallback, and no-op tool-call response support. Tool calls are never executed.",
            {
                "type": "object",
                "properties": {
                    "profile": profile_schema,
                    "api_key": one_shot_key,
                },
            },
            {"200": {"description": "Provider compatibility matrix."}},
        ),
        ("/api/ai/skills", "get"): _json_operation(
            "List AI orchestration skills",
            "Returns the compact skill catalog, including stable skill IDs, aliases, versions, sizes, summaries, and prompt-pack metadata.",
            parameters=[
                {"name": "include_content", "in": "query", "schema": {"type": "boolean"}},
            ],
            responses={"200": {"description": "Compact AI skill catalog."}},
        ),
        ("/api/ai/skills/pack", "post"): _json_operation(
            "Build AI skill prompt pack",
            "Validates selected skill IDs and returns the bounded prompt pack used by the planning orchestrator.",
            {
                "type": "object",
                "properties": {
                    "skill_ids": {"type": "array", "items": {"type": "string"}},
                    "skills": {"type": "array", "items": {"type": "string"}},
                    "max_chars": {"type": "integer", "minimum": 1000, "maximum": 64000},
                },
            },
            {
                "200": {"description": "Prompt pack created."},
                "400": {"description": "Unknown or malformed skill ID."},
            },
        ),
        ("/api/ai/codex/install_status", "get"): _json_operation(
            "Read Codex SDK optional dependency status",
            "Reports installed state, approved hashed offline versions, persistent destination, and rollback availability for the optional Codex SDK.",
            responses={"200": {"description": "Codex SDK install status."}},
        ),
        ("/api/ai/codex/install", "post"): _json_operation(
            "Install Codex SDK optional dependency",
            "Starts a guarded install of an exact approved Codex SDK wheel bundle into a versioned persistent extension. Live package resolution is disabled and confirm=true is required.",
            {
                "type": "object",
                "properties": {
                    "confirm": {"type": "boolean"},
                    "timeout_seconds": {"type": "integer", "minimum": 60, "maximum": 3600},
                    "version": {
                        "type": "string",
                        "description": "Exact version from approved_versions; no implicit latest resolution.",
                    },
                },
            },
            {"202": {"description": "Install job queued."}, "400": {"description": "Install rejected."}},
        ),
        ("/api/ai/companions", "get"): _json_operation(
            "List creator-suite companions",
            "Returns read-only companion metadata for known suite apps such as TQ Server and TTS Server.",
        ),
        ("/api/ai/companions/tq_server/probe", "post"): _json_operation(
            "Probe TQ Server companion",
            "Probes TQ Server capabilities and fleet model list using an inline profile and optional one-shot key.",
            {
                "type": "object",
                "properties": {
                    "profile": profile_schema,
                    "api_key": one_shot_key,
                },
            },
            {"200": {"description": "TQ probe succeeded."}, "503": {"description": "TQ probe failed."}},
        ),
        ("/api/ai/chat", "post"): _json_operation(
            "Run AI chat completion",
            "Runs one OpenAI-compatible chat completion request for diagnostics or custom clients.",
            {
                "type": "object",
                "properties": {
                    "profile": profile_schema,
                    "profile_id": {"type": "string"},
                    "messages": {"type": "array", "items": {"type": "object"}},
                    "prompt": {"type": "string"},
                    "options": {"type": "object"},
                    "params": {"type": "object"},
                    "api_key": one_shot_key,
                },
            },
            {"200": {"description": "Chat response."}, "502": {"description": "Provider request failed."}},
        ),
        ("/api/ai/structured", "post"): _json_operation(
            "Run structured AI completion",
            "Runs a chat completion with JSON/schema validation and bounded local repair attempts.",
            {
                "type": "object",
                "properties": {
                    "profile": profile_schema,
                    "messages": {"type": "array", "items": {"type": "object"}},
                    "prompt": {"type": "string"},
                    "schema": {"type": "object"},
                    "json_schema": {"type": "object"},
                    "options": {"type": "object"},
                    "api_key": one_shot_key,
                },
            },
            {"200": {"description": "Parsed structured JSON."}, "422": {"description": "Schema validation failed."}},
        ),
        ("/api/ai/orchestrator/tools", "get"): _json_operation(
            "List AI orchestrator tools",
            "Returns dry-run-only editor tool metadata available to the AI planner. Use mode=compact for prompt-sized summaries or the detail route for a full input schema.",
            parameters=[
                {"name": "mode", "in": "query", "schema": {"enum": ["full", "compact"]}},
            ],
        ),
        ("/api/ai/orchestrator/tools/{tool_id}", "get"): _json_operation(
            "Get AI orchestrator tool detail",
            "Returns one whitelisted tool with full input schema, safety metadata, preview requirements, companion dependency, and route mapping.",
            parameters=_ai_tool_path_parameters(),
            responses={
                "200": {"description": "Tool detail."},
                "404": {"description": "Unknown tool ID."},
            },
        ),
        ("/api/ai/orchestrator/tool-jobs", "post"): _json_operation(
            "Start AI orchestrator tool loop",
            "Starts a bounded, cancellable tool execution loop. Only known orchestrator tool IDs are allowed; preview is the default mode; apply mode requires confirmation and applies only to the returned project copy.",
            {
                "type": "object",
                "required": ["tool_calls"],
                "properties": {
                    "prompt": {"type": "string"},
                    "mode": {"enum": ["preview", "apply"]},
                    "confirm": {"type": "boolean"},
                    "allowed_tools": {"type": "array", "items": {"type": "string"}},
                    "tool_calls": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "call_id": {"type": "string"},
                                "tool": {"type": "string"},
                                "args": {"type": "object"},
                                "mode": {"enum": ["preview", "apply"]},
                                "timeout_seconds": {"type": "number"},
                            },
                        },
                    },
                    "feedback_mode": {"enum": ["off", "mock", "provider"]},
                    "profile": profile_schema,
                    "api_key": one_shot_key,
                },
            },
            {"202": {"description": "Tool loop job accepted."}, "400": {"description": "Malformed request."}},
        ),
        ("/api/ai/orchestrator/tool-jobs", "get"): _json_operation(
            "List AI orchestrator tool loop jobs",
            "Returns redacted snapshots for live or recently completed tool execution loop jobs.",
        ),
        ("/api/ai/orchestrator/tool-jobs/{job_id}", "get"): _json_operation(
            "Get AI orchestrator tool loop job",
            "Returns one redacted tool execution loop job snapshot.",
            parameters=_ai_job_path_parameters(),
            responses={"200": {"description": "Tool loop job snapshot."}, "404": {"description": "Unknown job."}},
        ),
        ("/api/ai/orchestrator/tool-jobs/{job_id}/cancel", "post"): _json_operation(
            "Cancel AI orchestrator tool loop job",
            "Requests cooperative cancellation for a queued or running tool execution loop job.",
            request_schema={"type": "object"},
            parameters=_ai_job_path_parameters(),
            responses={"200": {"description": "Cancellation requested."}, "404": {"description": "Unknown job."}},
        ),
        ("/api/ai/orchestrator/plan", "post"): _json_operation(
            "Generate VideoBuildPlan",
            "Creates and validates a non-mutating plan from a prompt, project context, media refs, tools, selected compact skills, and TTS context.",
            {
                "type": "object",
                "required": ["prompt"],
                "properties": {
                    "prompt": {"type": "string"},
                    "project": project_schema,
                    "media_refs": {"type": "array", "items": {"type": "object"}},
                    "skill_ids": {"type": "array", "items": {"type": "string"}},
                    "skills": {"type": "array", "items": {"type": "string"}},
                    "skill_prompt_budget_chars": {"type": "integer", "minimum": 1000, "maximum": 64000},
                    "context_budget_chars": {"type": "integer", "minimum": 1000, "maximum": 128000},
                    "target_context_chars": {"type": "integer", "minimum": 1000, "maximum": 128000},
                    "tool_detail_ids": {"type": "array", "items": {"type": "string"}},
                    "tool_schema_ids": {"type": "array", "items": {"type": "string"}},
                    "endpoint_status": {"type": "object"},
                    "tts_context": {"type": "object"},
                    "companion_context": {"type": "object"},
                    "include_tts_context": {"type": "boolean"},
                    "include_tts_status": {"type": "boolean"},
                    "live_tts_context": {"type": "boolean"},
                    "include_companion_context": {"type": "boolean"},
                    "include_companion_health": {"type": "boolean"},
                    "live_companion_context": {"type": "boolean"},
                    "profile": profile_schema,
                    "mock": {"type": "boolean"},
                    "options": {"type": "object"},
                    "api_key": one_shot_key,
                },
            },
            {
                "200": {"description": "Validated plan preview."},
                "400": {"description": "Malformed request or unknown skill ID."},
                "422": {"description": "Plan validation failed."},
            },
        ),
        ("/api/ai/orchestrator/apply", "post"): _json_operation(
            "Apply VideoBuildPlan",
            "Applies a validated plan to a normalized project copy. TTS jobs start only in apply_and_generate_assets mode.",
            {
                "type": "object",
                "required": ["plan"],
                "properties": {
                    "project": project_schema,
                    "plan": plan_schema,
                    "video_build_plan": plan_schema,
                    "mode": {"enum": ["plan_only", "apply_draft", "apply_and_generate_assets"]},
                    "confirm": {"type": "boolean"},
                    "save_current": {"type": "boolean"},
                    "save": {"type": "boolean"},
                    "name": {"type": "string"},
                    "expected_revision": {"type": "integer"},
                },
            },
            {
                "200": {"description": "Plan previewed or applied."},
                "409": {"description": "Plan requires confirmation."},
                "422": {"description": "Plan validation failed."},
            },
        ),
        ("/api/ai/orchestrator/jobs", "post"): _json_operation(
            "Start AI orchestrator job",
            "Starts a bounded, cancellable subagent planning job.",
            {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string"},
                    "project": project_schema,
                    "skill_ids": {"type": "array", "items": {"type": "string"}},
                    "skill_prompt_budget_chars": {"type": "integer", "minimum": 1000, "maximum": 64000},
                    "context_budget_chars": {"type": "integer", "minimum": 1000, "maximum": 128000},
                    "target_context_chars": {"type": "integer", "minimum": 1000, "maximum": 128000},
                    "tool_detail_ids": {"type": "array", "items": {"type": "string"}},
                    "tool_schema_ids": {"type": "array", "items": {"type": "string"}},
                    "endpoint_status": {"type": "object"},
                    "tts_context": {"type": "object"},
                    "companion_context": {"type": "object"},
                    "include_tts_context": {"type": "boolean"},
                    "include_tts_status": {"type": "boolean"},
                    "live_tts_context": {"type": "boolean"},
                    "include_companion_context": {"type": "boolean"},
                    "include_companion_health": {"type": "boolean"},
                    "live_companion_context": {"type": "boolean"},
                    "subagents": {"type": "array", "items": {"type": "string"}},
                    "max_subagents": {"type": "integer", "minimum": 1, "maximum": 8},
                    "concurrency": {"type": "integer", "minimum": 1, "maximum": 16},
                    "include_critic": {"type": "boolean"},
                    "mock_delay_seconds": {"type": "number", "minimum": 0, "maximum": 30},
                    "queue_delay_seconds": {"type": "number", "minimum": 0, "maximum": 30},
                    "fallback_max_candidates": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 5,
                        "default": 2,
                        "description": "Total primary-plus-fallback candidates; low default limits accidental API usage.",
                    },
                    "fallback_deadline_seconds": {
                        "type": "number",
                        "minimum": 5,
                        "maximum": 900,
                        "default": 300,
                        "description": "Checked between candidates; it does not interrupt an in-progress provider call.",
                    },
                    "probe_endpoint_for_concurrency": {"type": "boolean"},
                    "mock": {"type": "boolean"},
                    "profile": profile_schema,
                    "routing_preset_id": {"type": "string", "maxLength": 80},
                    "routing_settings": {
                        "type": "object",
                        "description": "Optional in-memory schema-v2 settings snapshot. Not persisted by this request.",
                    },
                    "global_settings": {
                        "type": "object",
                        "description": "Alias for an in-memory settings snapshot when routing_settings is absent.",
                    },
                    "project_ai": {"type": "object"},
                    "routing": {
                        "type": "object",
                        "description": "Optional sparse per-job route map with default/stage/role targets.",
                    },
                    "options": {"type": "object"},
                    "api_key": {
                        **one_shot_key,
                        "description": "Request-only key for legacy single-profile jobs only. Routed profiles use credential_ref.",
                    },
                },
            },
            {"202": {"description": "Job accepted."}, "400": {"description": "Malformed request."}},
        ),
        ("/api/ai/orchestrator/jobs", "get"): _json_operation(
            "List AI orchestrator jobs",
            "Returns redacted snapshots for live or recently completed orchestrator jobs.",
        ),
        ("/api/ai/orchestrator/jobs/{job_id}", "get"): _json_operation(
            "Get AI orchestrator job",
            "Returns one redacted orchestrator job snapshot.",
            parameters=_ai_job_path_parameters(),
            responses={"200": {"description": "Job snapshot."}, "404": {"description": "Unknown job."}},
        ),
        ("/api/ai/orchestrator/jobs/{job_id}/cancel", "post"): _json_operation(
            "Cancel AI orchestrator job",
            "Requests cooperative cancellation for a queued or running orchestrator job.",
            request_schema={"type": "object"},
            parameters=_ai_job_path_parameters(),
            responses={"200": {"description": "Cancellation requested."}, "404": {"description": "Unknown job."}},
        ),
    }
    overrides.update(_ai_xai_openapi_overrides(_json_operation, profile_schema, project_schema, one_shot_key))
    return overrides


def _apply_ai_openapi_overrides(paths: dict[str, dict]) -> None:
    for (path, method), operation in _ai_openapi_overrides().items():
        paths.setdefault(path, {})[method] = operation


def _openapi_payload() -> dict:
    inventory = _route_inventory_payload()
    paths: dict[str, dict] = {}

    def path_params(path: str) -> list[dict]:
        params: list[dict] = []
        for name in re.findall(r"\{([^{}]+)\}", path):
            params.append({
                "name": name,
                "in": "path",
                "required": True,
                "schema": {"type": "string"},
            })
        return params

    for route in inventory.get("routes", []):
        method = str(route.get("method", "GET")).lower()
        path = str(route.get("path", "/"))
        operation = {
            "summary": f"{route.get('method', 'GET')} {path}",
            "responses": {"200": {"description": "OK"}},
        }
        params = path_params(path)
        if params:
            operation["parameters"] = params
        paths.setdefault(path, {})[method] = operation
    paths.setdefault("/api/beats/manual", {})["post"] = _beats_manual_openapi_operation()
    paths.setdefault("/api/beats/analyze", {})["post"] = _beats_analyze_openapi_operation()
    paths.setdefault("/api/project/catalog", {})["get"] = _project_catalog_openapi_operation()
    paths.setdefault("/api/project/current", {})["post"] = _project_current_post_openapi_operation()
    paths.setdefault("/api/project/save", {})["post"] = _project_save_openapi_operation()
    paths.setdefault("/api/project/patch", {})["post"] = _project_patch_openapi_operation()
    paths.setdefault("/api/project/beat_reactors/apply", {})["post"] = _beat_reactors_apply_openapi_operation()
    paths.setdefault("/api/project/clips/add", {})["post"] = _clips_add_openapi_operation()
    paths.setdefault("/api/storage", {})["get"] = _json_operation(
        "Inspect unified local storage",
        "Returns disk/free-space state, category quotas, every registered surface, "
        "active reservations/leases, and any pending WebView maintenance.",
    )
    paths.setdefault("/api/storage/cleanup/plan", {})["post"] = _json_operation(
        "Plan a safe local cleanup",
        "Dry-run only. Returns identity-bound candidates and reclaimable bytes; no file is removed.",
        {
            "type": "object",
            "properties": {
                "categories": {
                    "type": "array",
                    "items": {"type": "string"},
                    "uniqueItems": True,
                },
            },
        },
    )
    paths.setdefault("/api/storage/cleanup/execute", {})["post"] = _json_operation(
        "Execute a reviewed cleanup plan",
        "Requires confirm=true. Every candidate is safe-root, identity, reference, and active-path checked again.",
        {
            "type": "object",
            "required": ["plan_id", "confirm"],
            "properties": {
                "plan_id": {"type": "string"},
                "confirm": {"type": "boolean", "enum": [True]},
            },
        },
        {"200": {"description": "Cleanup completed."}, "409": {"description": "Plan expired, changed, or was not confirmed."}},
    )
    paths.setdefault("/api/storage/webview/maintenance", {})["post"] = _json_operation(
        "Schedule WebView profile maintenance",
        "Requires confirm=true and is applied by the Windows host before WebView2 starts on the next launch.",
        {
            "type": "object",
            "required": ["mode", "confirm"],
            "properties": {
                "mode": {"type": "string", "enum": ["safe-cache", "full-profile"]},
                "confirm": {"type": "boolean", "enum": [True]},
            },
        },
        {"200": {"description": "Maintenance marker scheduled."}, "409": {"description": "Confirmation or mode rejected."}},
    )
    paths.setdefault("/api/models/download", {})["post"] = _json_operation(
        "Acquire a pinned optional quality model",
        "Requires confirm=true. Copies either the immutable catalog source or a manual local source into a verified persistent version before atomic activation.",
        {
            "type": "object",
            "required": ["model", "confirm"],
            "properties": {
                "model": {"type": "string"},
                "confirm": {"type": "boolean"},
                "source_path": {"type": "string"},
                "wait": {"type": "boolean", "default": False},
            },
        },
        {"202": {"description": "Acquisition job queued."}, "400": {"description": "Request rejected."}},
    )
    paths.setdefault("/api/models/rollback", {})["post"] = _json_operation(
        "Roll back a quality model",
        "Atomically activates the retained previous verified version.",
        {"type": "object", "required": ["model"], "properties": {"model": {"type": "string"}}},
        {"200": {"description": "Previous version activated."}, "400": {"description": "No valid rollback is available."}},
    )
    paths.setdefault("/api/audio/install", {})["post"] = _json_operation(
        "Install optional audio engine dependencies",
        "Requires confirm=true and installs only approved hashed wheels into the persistent extension root.",
        {
            "type": "object",
            "required": ["confirm"],
            "properties": {"confirm": {"type": "boolean"}, "force": {"type": "boolean"}},
        },
        {"200": {"description": "Install job returned."}, "400": {"description": "Confirmation required."}},
    )
    paths.setdefault("/api/audio/install_soundfont", {})["post"] = _json_operation(
        "Acquire a reviewed SoundFont",
        "Requires confirm=true and supports a verified manual local source.",
        {
            "type": "object",
            "required": ["key", "confirm"],
            "properties": {
                "key": {"type": "string"},
                "confirm": {"type": "boolean"},
                "source_path": {"type": "string"},
            },
        },
    )
    paths.setdefault("/api/audio/rollback", {})["post"] = _json_operation(
        "Roll back an optional audio asset",
        "Atomically activates the retained previous verified SoundFont or Python extension.",
        {
            "type": "object",
            "required": ["asset"],
            "properties": {
                "asset": {"enum": ["soundfont", "python"]},
                "key": {"type": "string"},
            },
        },
    )
    _apply_ai_openapi_overrides(paths)
    return {
        "openapi": "3.0.0",
        "info": {
            "title": "Video Maker Editor Bridge",
            "version": "0.1",
        },
        "paths": paths,
    }


