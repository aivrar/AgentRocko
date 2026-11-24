"""OpenAPI operations for portable agent sign-in and AI media jobs."""
from __future__ import annotations

from typing import Any, Callable


JsonOperation = Callable[..., dict[str, Any]]


def job_path_parameters() -> list[dict]:
    return [{
        "name": "job_id",
        "in": "path",
        "required": True,
        "schema": {"type": "string"},
    }]


def ai_xai_openapi_overrides(
    json_operation: JsonOperation,
    profile_schema: dict,
    project_schema: dict,
    one_shot_key: dict,
) -> dict[tuple[str, str], dict]:
    return {
        ("/api/ai/codex/status", "get"): json_operation(
            "Read E-local Codex SDK authentication status",
            "Reports the hash-verified optional SDK, E-local CODEX_HOME, file-backed ChatGPT subscription authentication presence, and latest sign-in job without making a model call.",
            parameters=[{"name": "profile_id", "in": "query", "schema": {"type": "string"}}],
        ),
        ("/api/ai/codex/login", "post"): json_operation(
            "Start Codex ChatGPT subscription sign-in",
            "Starts the official Codex SDK device-code (portable default) or browser login flow. Credentials remain in E-local CODEX_HOME and confirm=true is required.",
            {
                "type": "object",
                "required": ["confirm"],
                "properties": {
                    "profile": profile_schema,
                    "method": {"type": "string", "enum": ["browser", "device"], "default": "device"},
                    "confirm": {"type": "boolean", "enum": [True]},
                    "timeout_seconds": {"type": "integer", "minimum": 60, "maximum": 1800},
                },
            },
            {"202": {"description": "Sign-in job accepted."}, "503": {"description": "Managed Codex SDK missing."}},
        ),
        ("/api/ai/codex/login/{job_id}/cancel", "post"): json_operation(
            "Cancel Codex ChatGPT sign-in",
            "Requests cancellation and terminates the isolated SDK and app-server process tree.",
            request_schema={"type": "object"},
            parameters=job_path_parameters(),
            responses={"200": {"description": "Cancellation requested."}, "404": {"description": "Unknown sign-in job."}},
        ),
        ("/api/ai/codex/logout", "post"): json_operation(
            "Clear E-local Codex authentication",
            "Calls the SDK logout operation and removes the portable file credential after confirm=true.",
            {
                "type": "object",
                "required": ["confirm"],
                "properties": {
                    "profile": profile_schema,
                    "confirm": {"type": "boolean", "enum": [True]},
                },
            },
        ),
        ("/api/ai/grok/status", "get"): json_operation(
            "Read E-local Grok Build status",
            "Reports the managed binary, E-local GROK_HOME, cached subscription authentication presence, and the latest sign-in job without making a model call.",
            parameters=[
                {"name": "profile_id", "in": "query", "schema": {"type": "string"}},
                {"name": "grok_bin", "in": "query", "schema": {"type": "string"}},
            ],
        ),
        ("/api/ai/grok/login", "post"): json_operation(
            "Start Grok Build subscription sign-in",
            "Starts the official managed CLI device-code (portable default) or browser OAuth flow. All mutable Grok state is redirected under the E-local app data directory; confirm=true is required.",
            {
                "type": "object",
                "required": ["confirm"],
                "properties": {
                    "profile": profile_schema,
                    "method": {"type": "string", "enum": ["browser", "device"], "default": "device"},
                    "confirm": {"type": "boolean", "enum": [True]},
                    "timeout_seconds": {"type": "integer", "minimum": 30, "maximum": 900},
                },
            },
            {"202": {"description": "Sign-in job accepted."}, "503": {"description": "Managed Grok binary missing."}},
        ),
        ("/api/ai/grok/login/{job_id}/cancel", "post"): json_operation(
            "Cancel Grok Build sign-in",
            "Requests cancellation and terminates the managed sign-in process tree.",
            request_schema={"type": "object"},
            parameters=job_path_parameters(),
            responses={"200": {"description": "Cancellation requested."}, "404": {"description": "Unknown sign-in job."}},
        ),
        ("/api/ai/media/capabilities", "get"): json_operation(
            "List AI media capabilities",
            "Returns provider-specific xAI Imagine and OpenAI GPT Image/Sora models, modes, lifecycle/deprecation metadata, output controls, storage roots, billing confirmation, and cancellation limits.",
        ),
        ("/api/ai/production/capabilities", "get"): json_operation(
            "List AI full-video production capabilities",
            "Returns supported direction/media strategies, native timeline features, bounds, billing policy, partial-failure behavior, and E-local storage policy.",
        ),
        ("/api/ai/production", "post"): json_operation(
            "Start a complete editable AI video production",
            "Coordinates an optional Codex/Grok/API director, xAI/OpenAI shot generation or registered existing media, native titles/effects/transitions/local audio/optional Windows narration, named-project save, and optional render. Online API work requires confirm_paid_api=true.",
            {
                "type": "object",
                "required": ["brief", "strategy"],
                "properties": {
                    "brief": {"type": "string", "maxLength": 16000},
                    "title": {"type": "string", "maxLength": 160},
                    "project_name": {"type": "string", "maxLength": 160},
                    "strategy": {"type": "string", "enum": [
                        "plan-only", "existing-media", "still-motion", "video-first", "image-to-video",
                    ]},
                    "duration_seconds": {"type": "number", "minimum": 9, "maximum": 180},
                    "shot_count": {"type": "integer", "minimum": 3, "maximum": 12},
                    "width": {"type": "integer", "minimum": 320, "maximum": 3840},
                    "height": {"type": "integer", "minimum": 320, "maximum": 3840},
                    "fps": {"type": "integer", "minimum": 12, "maximum": 60},
                    "scale_quality": {
                        "type": "string", "enum": ["fast", "hq", "auto"], "default": "fast",
                    },
                    "director_profile": profile_schema,
                    "media_profile": profile_schema,
                    "existing_refs": {
                        "type": "array", "maxItems": 32, "uniqueItems": True,
                        "items": {"type": "string", "pattern": "^ref_[A-Za-z0-9_-]+$"},
                    },
                    "plan": {"type": "object", "additionalProperties": True},
                    "render": {"type": "boolean", "default": True},
                    "include_audio": {"type": "boolean", "default": True},
                    "include_narration": {"type": "boolean", "default": False},
                    "narration_voice": {"type": "string", "maxLength": 240},
                    "overwrite_existing": {"type": "boolean", "default": False},
                    "require_director": {"type": "boolean", "default": False},
                    "confirm_paid_api": {"type": "boolean"},
                    "director_api_key": one_shot_key,
                    "media_api_key": one_shot_key,
                },
            },
            {
                "202": {"description": "Full-video production job accepted."},
                "400": {"description": "Invalid strategy, references, profiles, or billing confirmation."},
                "429": {"description": "Bounded production queue is full."},
            },
        ),
        ("/api/ai/production/jobs", "get"): json_operation(
            "List AI full-video production jobs",
            "Returns bounded redacted active and recent production snapshots.",
            parameters=[{"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 100}}],
        ),
        ("/api/ai/production/jobs/{job_id}", "get"): json_operation(
            "Get AI full-video production job",
            "Returns the plan, per-shot status, editable project path, and export result without credentials.",
            parameters=job_path_parameters(),
            responses={"200": {"description": "Production job snapshot."}, "404": {"description": "Unknown production job."}},
        ),
        ("/api/ai/production/jobs/{job_id}/cancel", "post"): json_operation(
            "Cancel AI full-video production",
            "Cancels the parent coordinator, active child media job, and local render while preserving completed assets.",
            request_schema={"type": "object"},
            parameters=job_path_parameters(),
            responses={"200": {"description": "Cancellation requested."}, "404": {"description": "Unknown production job."}},
        ),
        ("/api/ai/production/jobs/{job_id}/resume", "post"): json_operation(
            "Resume an incomplete AI full-video production",
            "Reuses the validated plan and successful E-local assets, requesting fresh billing confirmation for any remaining online media calls.",
            {
                "type": "object",
                "properties": {
                    "confirm_paid_api": {"type": "boolean"},
                    "director_profile": profile_schema,
                    "media_profile": profile_schema,
                    "director_api_key": one_shot_key,
                    "media_api_key": one_shot_key,
                },
            },
            parameters=job_path_parameters(),
            responses={"202": {"description": "Resume job accepted."}, "409": {"description": "Job is running or has no resumable plan."}},
        ),
        ("/api/ai/media/generate", "post"): json_operation(
            "Start AI media generation or editing",
            "Starts a bounded xAI Imagine or OpenAI GPT Image/Sora job. Only xai_api and openai_api profiles are accepted, confirm_paid_api=true is mandatory, source media uses opaque registered refs, and completed files use E-local project/cache storage.",
            {
                "type": "object",
                "required": ["profile", "prompt", "kind", "confirm_paid_api"],
                "properties": {
                    "profile": profile_schema,
                    "prompt": {"type": "string", "maxLength": 8000},
                    "kind": {"type": "string", "enum": ["image", "video"]},
                    "mode": {"type": "string", "enum": [
                        "generate", "image_to_video", "reference_to_video", "edit", "extend",
                    ], "default": "generate"},
                    "model": {"type": "string"},
                    "aspect_ratio": {"type": "string", "enum": [
                        "1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3",
                        "2:1", "1:2", "19.5:9", "9:19.5", "20:9", "9:20", "auto",
                    ]},
                    "resolution": {"type": "string", "enum": [
                        "1k", "2k", "480p", "720p", "1080p", "auto",
                        "1024x1024", "1536x1024", "1024x1536", "2048x2048",
                        "2048x1152", "3840x2160", "2160x3840",
                        "720x1280", "1280x720", "1024x1792", "1792x1024",
                        "1080x1920", "1920x1080",
                    ]},
                    "quality": {"type": "string", "enum": ["auto", "low", "medium", "high"]},
                    "output_format": {"type": "string", "enum": ["png", "jpeg", "webp"]},
                    "count": {"type": "integer", "minimum": 1, "maximum": 4},
                    "duration": {"type": "integer", "minimum": 1, "maximum": 20},
                    "source_refs": {
                        "type": "array", "maxItems": 16, "uniqueItems": True,
                        "items": {"type": "string", "pattern": "^ref_[A-Za-z0-9_-]+$"},
                    },
                    "project": project_schema,
                    "name": {"type": "string"},
                    "asset_policy": {"type": "object"},
                    "confirm_paid_api": {"type": "boolean", "enum": [True]},
                    "api_key": one_shot_key,
                },
            },
            {
                "202": {"description": "Media job accepted."},
                "400": {"description": "Request, credential, or billing confirmation rejected."},
                "429": {"description": "Bounded media queue is full; retry later."},
                "503": {"description": "Media job executor is shutting down."},
            },
        ),
        ("/api/ai/media/jobs", "get"): json_operation(
            "List AI media jobs", "Returns bounded redacted active and recent xAI/OpenAI job snapshots."
        ),
        ("/api/ai/media/jobs/{job_id}", "get"): json_operation(
            "Get AI media job",
            "Returns one bounded redacted job and its registered library items after success.",
            parameters=job_path_parameters(),
            responses={"200": {"description": "Media job snapshot."}, "404": {"description": "Unknown media job."}},
        ),
        ("/api/ai/media/jobs/{job_id}/cancel", "post"): json_operation(
            "Cancel AI media job",
            "Stops queued jobs before submission or local polling/download after submission; provider generation and billing may continue.",
            request_schema={"type": "object"},
            parameters=job_path_parameters(),
            responses={"200": {"description": "Cancellation requested."}, "404": {"description": "Unknown media job."}},
        ),
    }
