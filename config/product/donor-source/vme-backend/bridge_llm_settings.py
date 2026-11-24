"""LLM orchestration settings contract for Video Maker Editor.

This module owns only stable data shapes for AI endpoint profiles and project
AI defaults. It deliberately performs no network calls and stores no secrets.
Provider connectivity and credential persistence are added in later phases.
"""
from __future__ import annotations

import copy
import json
import math
import tempfile
from pathlib import Path
from typing import Any

import bridge_suite_companions
from urllib.parse import urlsplit, urlunsplit

from bridge_core import DATA_DIR, log


SETTINGS_SCHEMA = "vme.ai.defaults"
PROJECT_AI_SCHEMA = "vme.project.ai"
PROFILE_SCHEMA = "vme.ai.profile"
VIDEO_BUILD_PLAN_SCHEMA = "vme.ai.video_build_plan"
SETTINGS_VERSION = 1
ROUTING_SETTINGS_VERSION = 2
ROUTE_TARGET_SCHEMA = "vme.ai.route_target"
ROUTING_PRESET_SCHEMA = "vme.ai.routing_preset"
ROUTE_RESOLUTION_SCHEMA = "vme.ai.route_resolution"

PROVIDERS = (
    "openai_compat",
    "openai_api",
    "lm_studio",
    "llama_cpp",
    "openrouter",
    "xai_api",
    "tq_server",
    "codex_sdk",
    "grok_build",
)
PROJECT_MODES = ("global", "project")
STRUCTURED_OUTPUT_MODES = ("auto", "json_schema", "json_object", "prompt_json", "off")
CODEX_SANDBOXES = ("read_only", "workspace_write", "full_access")
CODEX_THREAD_MODES = ("new_per_request", "resume_project", "new_per_subagent")
CODEX_APPROVAL_MODES = ("auto_review", "deny_all")
MAX_PARAM_KEYS = 96
MAX_PARAM_STRING = 4096
MAX_EXTRA_HEADERS = 16
MAX_PROFILES = 32
MAX_SKILL_IDS = 24
MAX_ROUTING_PRESETS = 32
MAX_ROUTE_ROLES = 32
MAX_ROUTE_FALLBACKS = 4
ROUTING_STAGES = ("director", "specialists", "critic", "synthesis")
PROJECT_ROUTING_MODES = ("inherit", "preset", "custom")
ROUTE_PROVIDER_CLASSES = ("any", "local", "online", "companion", "agent")
LEGACY_ROUTING_PRESET_ID = "legacy_single_provider"

SETTINGS_DIR = DATA_DIR / "settings"
DEFAULTS_PATH = SETTINGS_DIR / "ai_defaults.json"
DEFAULTS_BACKUP_PATH = SETTINGS_DIR / "ai_defaults.json.bak"


PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "openai_compat": {
        "id": "openai_compat",
        "label": "OpenAI-compatible",
        "default_base_url": "https://api.openai.com/v1",
        "requires_key": False,
        "allows_local_url": False,
        "models_path": "/v1/models",
        "chat_path": "/v1/chat/completions",
        "supports_model_list": True,
        "supports_structured_output": "provider_dependent",
        "description": "Generic OpenAI-compatible HTTP endpoint.",
    },
    "openai_api": {
        "id": "openai_api",
        "label": "OpenAI API (GPT Image + Sora)",
        "default_base_url": "https://api.openai.com/v1",
        "fixed_base_url": True,
        "default_credential_ref": "env:OPENAI_API_KEY",
        "default_model": "gpt-5.6",
        "requires_key": True,
        "allows_local_url": False,
        "models_path": "/v1/models",
        "chat_path": "/v1/chat/completions",
        "supports_model_list": True,
        "supports_structured_output": "model_dependent",
        "supports_image_generation": True,
        "supports_video_generation": True,
        "video_lifecycle": {
            "state": "deprecated",
            "shutdown_date": "2026-09-24",
        },
        "provider_class": "online",
        "billing": "openai_api_credits",
        "description": (
            "Official OpenAI API for text/structured tasks, GPT Image creation and editing, "
            "and Sora video generation, image guidance, editing, and extension. OpenAI "
            "documents Sora 2/Videos API shutdown on 2026-09-24. ChatGPT subscriptions "
            "do not provide an OpenAI API key or guarantee API credits."
        ),
    },
    "lm_studio": {
        "id": "lm_studio",
        "label": "LM Studio",
        "default_base_url": "http://127.0.0.1:1234/v1",
        "requires_key": False,
        "allows_local_url": True,
        "models_path": "/v1/models",
        "chat_path": "/v1/chat/completions",
        "supports_model_list": True,
        "supports_structured_output": "provider_dependent",
        "description": "Local LM Studio OpenAI-compatible server.",
    },
    "llama_cpp": {
        "id": "llama_cpp",
        "label": "llama.cpp",
        "ui_visible": False,
        "legacy_alias": True,
        "default_base_url": "http://127.0.0.1:18570/v1",
        "requires_key": False,
        "allows_local_url": True,
        "models_path": "/v1/models",
        "chat_path": "/v1/chat/completions",
        "supports_model_list": True,
        "supports_structured_output": "provider_dependent",
        "description": "Local llama.cpp OpenAI-compatible server with dynamic model reload support.",
    },
    "openrouter": {
        "id": "openrouter",
        "label": "OpenRouter",
        "default_base_url": "https://openrouter.ai/api/v1",
        "requires_key": True,
        "allows_local_url": False,
        "models_path": "/v1/models",
        "chat_path": "/v1/chat/completions",
        "supports_model_list": True,
        "supports_structured_output": "model_dependent",
        "description": "OpenRouter OpenAI-compatible model router.",
    },
    "xai_api": {
        "id": "xai_api",
        "label": "xAI API (Grok + Imagine)",
        "default_base_url": "https://api.x.ai/v1",
        "fixed_base_url": True,
        "default_credential_ref": "env:XAI_API_KEY",
        "default_model": "grok-4.5",
        "requires_key": True,
        "allows_local_url": False,
        "models_path": "/v1/models",
        "chat_path": "/v1/chat/completions",
        "supports_model_list": True,
        "supports_structured_output": "model_dependent",
        "supports_image_generation": True,
        "supports_video_generation": True,
        "provider_class": "online",
        "billing": "xai_api_credits",
        "description": (
            "xAI API for Grok text/structured tasks and Imagine image/video workflows. "
            "An API key and explicit usage confirmation are required; included credits and "
            "overage policy depend on the linked xAI account."
        ),
    },
    "tq_server": {
        "id": "tq_server",
        "label": "TQ Server",
        "default_base_url": "http://127.0.0.1:10090",
        "requires_key": False,
        "allows_local_url": True,
        "models_path": "/api/fleet/list",
        "chat_path": "/api/agent/chat",
        "supports_model_list": True,
        "supports_structured_output": "provider_dependent",
        "description": "Creator-suite companion server with native fleet/model discovery.",
    },
    "codex_sdk": {
        "id": "codex_sdk",
        "label": "Codex SDK Agent",
        "default_base_url": "codex-sdk://local",
        "requires_key": False,
        "allows_local_url": False,
        "models_path": "",
        "chat_path": "",
        "supports_model_list": True,
        "supports_structured_output": "sdk_output_schema",
        "supports_image_generation": False,
        "supports_video_generation": False,
        "provider_class": "agent",
        "sdk_package": "openai-codex",
        "optional_dependency": True,
        "default_sandbox": "read_only",
        "description": "OpenAI Codex SDK agent provider for planning, structured timeline JSON, and orchestrator subagents.",
    },
    "grok_build": {
        "id": "grok_build",
        "label": "Grok Build Agent",
        "default_base_url": "grok-build://local",
        "requires_key": False,
        "allows_local_url": False,
        "models_path": "",
        "chat_path": "",
        "supports_model_list": True,
        "supports_structured_output": "prompt_validated_json",
        "supports_image_generation": False,
        "supports_video_generation": False,
        "provider_class": "agent",
        "optional_dependency": True,
        "default_sandbox": "read_only",
        "default_model": "grok-build",
        "subscription_auth": True,
        "description": (
            "Official Grok Build CLI agent for planning and structured editor tasks. "
            "It can use X subscription sign-in; VME confines its mutable home and task workspace to E."
        ),
    },
}


DEFAULT_PROFILE: dict[str, Any] = {
    "schema": PROFILE_SCHEMA,
    "version": SETTINGS_VERSION,
    "id": "default",
    "name": "Default",
    "provider": "openai_compat",
    "base_url": PROVIDER_CATALOG["openai_compat"]["default_base_url"],
    "model": "",
    "credential_ref": "",
    "allow_local_url": False,
    "max_concurrency": 4,
    "timeout_seconds": 120,
    "structured_output_mode": "auto",
    "sandbox": "read_only",
    "thread_mode": "new_per_request",
    "approval_mode": "auto_review",
    "cwd": "",
    "codex_bin": "",
    "grok_bin": "",
    "extra_headers": {},
    "params": {},
}

DEFAULT_PROJECT_AI: dict[str, Any] = {
    "schema": PROJECT_AI_SCHEMA,
    "version": SETTINGS_VERSION,
    "mode": "global",
    "profile": copy.deepcopy(DEFAULT_PROFILE),
    "asset_policy": {
        "save_generated_to_project": True,
        "directory": "media/ai",
    },
    "orchestrator_defaults": {
        "max_subagents": 4,
        "default_skill_set": ["video_builder"],
        "plan_only_by_default": True,
    },
}

DEFAULT_GLOBAL_SETTINGS: dict[str, Any] = {
    "schema": SETTINGS_SCHEMA,
    "version": SETTINGS_VERSION,
    "active_profile_id": "default",
    "profiles": [copy.deepcopy(DEFAULT_PROFILE)],
    "providers": {
        "allow_online": True,
        "allow_local": True,
        "allow_companion": True,
        "allow_agent": True,
    },
}


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _safe_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
    if value is None:
        return default
    return bool(value)


def _safe_string(value: Any, default: str = "", limit: int = 256) -> str:
    text = str(value if value is not None else default).strip()
    if not text:
        text = default
    if len(text) > limit:
        text = text[:limit]
    return text


def _safe_identifier(value: Any, default: str = "", limit: int = 80) -> str:
    text = _safe_string(value, default, limit)
    out = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in text)
    out = out.strip("._-")
    return out[:limit] or default


def _safe_credential_ref(value: Any, default: str = "", limit: int = 96) -> str:
    text = _safe_string(value, default, limit)
    out = "".join(ch if ch.isalnum() or ch in "._-:" else "_" for ch in text)
    out = out.strip("._-:")
    if out.lower().startswith("env:"):
        name = out[4:]
        if name and all(ch.isalnum() or ch == "_" for ch in name):
            return ("env:" + name)[:limit]
        return default
    return out[:limit] or default


def _enum(value: Any, allowed: tuple[str, ...], default: str) -> str:
    text = _safe_string(value, default, 128).lower()
    return text if text in allowed else default


def _safe_param_value(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, str):
        return value[:MAX_PARAM_STRING]
    if isinstance(value, list):
        out = []
        for item in value[:64]:
            if item is None or isinstance(item, (bool, int, float, str)):
                safe = _safe_param_value(item)
                if safe is not None or item is None:
                    out.append(safe)
        return out
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:64]:
            name = _safe_identifier(key, "", 80)
            if not name:
                continue
            safe = _safe_param_value(item)
            if safe is not None or item is None:
                out[name] = safe
        return out
    return None


def _normalize_params(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in raw.items():
        name = _safe_identifier(key, "", 80)
        if not name:
            continue
        if name.lower() in {"api_key", "apikey", "authorization", "bearer", "token"}:
            continue
        if len(out) >= MAX_PARAM_KEYS:
            break
        safe = _safe_param_value(value)
        if safe is not None or value is None:
            out[name] = safe
    return out


def _normalize_extra_headers(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        name = _safe_string(key, "", 80)
        if not name or len(out) >= MAX_EXTRA_HEADERS:
            continue
        if not all(ch.isalnum() or ch in "-" for ch in name):
            continue
        if name.lower() in {"authorization", "proxy-authorization", "cookie", "set-cookie"}:
            continue
        out[name] = _safe_string(value, "", 512)
    return out


def _normalize_directory(value: Any, default: str = "media/ai") -> str:
    text = _safe_string(value, default, 160).replace("\\", "/")
    parts = [part for part in text.split("/") if part not in ("", ".", "..")]
    return "/".join(parts) or default


def _is_loopback_url(text: str) -> bool:
    lowered = str(text or "").strip().lower()
    return (
        lowered.startswith("http://localhost")
        or lowered.startswith("https://localhost")
        or lowered.startswith("http://127.")
        or lowered.startswith("https://127.")
        or lowered.startswith("http://[::1]")
        or lowered.startswith("https://[::1]")
    )


def _provider_class(profile: dict[str, Any]) -> str:
    provider = str(profile.get("provider") or "openai_compat")
    if provider in {"codex_sdk", "grok_build"}:
        return "agent"
    if provider in {"openrouter", "xai_api", "openai_api"}:
        return "online"
    if provider in {"lm_studio", "llama_cpp"}:
        return "local"
    if provider == "tq_server":
        return "companion"
    if provider == "openai_compat":
        if bool(profile.get("allow_local_url")) or _is_loopback_url(str(profile.get("base_url") or "")):
            return "local"
        return "online"
    return "online"


def _profile_allowed(profile: dict[str, Any], provider_policy: Any) -> bool:
    policy = provider_policy if isinstance(provider_policy, dict) else {}
    cls = _provider_class(profile)
    if cls == "online":
        return _safe_bool(policy.get("allow_online"), True)
    if cls == "local":
        return _safe_bool(policy.get("allow_local"), True)
    if cls == "companion":
        return _safe_bool(policy.get("allow_companion"), True)
    if cls == "agent":
        return _safe_bool(policy.get("allow_agent"), True)
    return True


def provider_meta(provider: str) -> dict[str, Any]:
    provider_id = _enum(provider, PROVIDERS, "openai_compat")
    return copy.deepcopy(PROVIDER_CATALOG[provider_id])


def normalize_profile(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    provider = _enum(source.get("provider"), PROVIDERS, DEFAULT_PROFILE["provider"])
    meta = PROVIDER_CATALOG[provider]
    profile_id = _safe_identifier(source.get("id"), DEFAULT_PROFILE["id"])
    name = _safe_string(source.get("name"), profile_id or DEFAULT_PROFILE["name"], 80)
    allow_local_default = bool(meta.get("allows_local_url"))
    base_url = (
        str(meta["default_base_url"])
        if meta.get("fixed_base_url")
        else _safe_string(source.get("base_url"), meta["default_base_url"], 500)
    )
    if provider == "tq_server" and base_url.rstrip("/") in {
        "http://127.0.0.1:9090",
        "http://127.0.0.1:10090",
    }:
        base_url = bridge_suite_companions.companion_base_url("tq_server") or base_url
    if "credential_ref" in source:
        credential_source = source.get("credential_ref")
    elif "credential" in source:
        credential_source = source.get("credential")
    else:
        credential_source = meta.get("default_credential_ref", "")
    return {
        "schema": PROFILE_SCHEMA,
        "version": SETTINGS_VERSION,
        "id": profile_id,
        "name": name,
        "provider": provider,
        "base_url": base_url,
        "model": _safe_string(source.get("model"), str(meta.get("default_model") or ""), 160),
        "credential_ref": _safe_credential_ref(
            credential_source,
            "",
            96,
        ),
        "allow_local_url": False if meta.get("fixed_base_url") else _safe_bool(
            source.get("allow_local_url"), allow_local_default
        ),
        "max_concurrency": _clamp_int(source.get("max_concurrency"), 1, 16, 4),
        "timeout_seconds": _clamp_int(source.get("timeout_seconds"), 5, 900, 120),
        "structured_output_mode": _enum(
            source.get("structured_output_mode"),
            STRUCTURED_OUTPUT_MODES,
            "auto",
        ),
        "sandbox": _enum(source.get("sandbox"), CODEX_SANDBOXES, "read_only"),
        "thread_mode": _enum(source.get("thread_mode"), CODEX_THREAD_MODES, "new_per_request"),
        "approval_mode": _enum(source.get("approval_mode"), CODEX_APPROVAL_MODES, "auto_review"),
        "cwd": _safe_string(source.get("cwd"), "", 500),
        "codex_bin": _safe_string(source.get("codex_bin"), "", 500),
        "grok_bin": _safe_string(source.get("grok_bin"), "", 500),
        "extra_headers": _normalize_extra_headers(source.get("extra_headers")),
        "params": _normalize_params(source.get("params")),
    }


def normalize_global_settings(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    raw_profiles = source.get("profiles")
    profiles: list[dict[str, Any]] = []
    if isinstance(raw_profiles, list):
        for item in raw_profiles[:MAX_PROFILES]:
            profile = normalize_profile(item)
            if profile["id"] and profile["id"] not in {p["id"] for p in profiles}:
                profiles.append(profile)
    if not profiles:
        profiles = [copy.deepcopy(DEFAULT_PROFILE)]
    active = _safe_identifier(source.get("active_profile_id"), profiles[0]["id"])
    if active not in {p["id"] for p in profiles}:
        active = profiles[0]["id"]
    providers = source.get("providers") if isinstance(source.get("providers"), dict) else {}
    return {
        "schema": SETTINGS_SCHEMA,
        "version": SETTINGS_VERSION,
        "active_profile_id": active,
        "profiles": profiles,
        "providers": {
            "allow_online": _safe_bool(providers.get("allow_online"), True),
            "allow_local": _safe_bool(providers.get("allow_local"), True),
            "allow_companion": _safe_bool(providers.get("allow_companion"), True),
            "allow_agent": _safe_bool(providers.get("allow_agent"), True),
        },
    }


def active_profile(settings: Any) -> dict[str, Any]:
    normalized = normalize_global_settings(settings)
    profiles = normalized.get("profiles") or []
    active = normalized.get("active_profile_id")
    for profile in profiles:
        if profile.get("id") == active:
            return copy.deepcopy(profile)
    return copy.deepcopy(profiles[0] if profiles else DEFAULT_PROFILE)


def resolve_global_profile(settings: Any) -> dict[str, Any]:
    normalized = normalize_global_settings(settings)
    policy = normalized.get("providers") or {}
    selected = active_profile(normalized)
    if _profile_allowed(selected, policy):
        return selected
    for profile in normalized.get("profiles") or []:
        if _profile_allowed(profile, policy):
            return copy.deepcopy(profile)
    fallback = copy.deepcopy(selected)
    fallback["disabled_by_policy"] = True
    return fallback


def normalize_project_ai(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    asset = source.get("asset_policy") if isinstance(source.get("asset_policy"), dict) else {}
    defaults = (
        source.get("orchestrator_defaults")
        if isinstance(source.get("orchestrator_defaults"), dict)
        else {}
    )
    skill_ids: list[str] = []
    raw_skills = defaults.get("default_skill_set")
    if isinstance(raw_skills, list):
        for item in raw_skills[:MAX_SKILL_IDS]:
            skill_id = _safe_identifier(item, "", 96)
            if skill_id and skill_id not in skill_ids:
                skill_ids.append(skill_id)
    if not skill_ids:
        skill_ids = list(DEFAULT_PROJECT_AI["orchestrator_defaults"]["default_skill_set"])
    return {
        "schema": PROJECT_AI_SCHEMA,
        "version": SETTINGS_VERSION,
        "mode": _enum(source.get("mode"), PROJECT_MODES, "global"),
        "profile": normalize_profile(source.get("profile")),
        "asset_policy": {
            "save_generated_to_project": _safe_bool(
                asset.get("save_generated_to_project"),
                True,
            ),
            "directory": _normalize_directory(asset.get("directory"), "media/ai"),
        },
        "orchestrator_defaults": {
            "max_subagents": _clamp_int(defaults.get("max_subagents"), 1, 8, 4),
            "default_skill_set": skill_ids,
            "plan_only_by_default": _safe_bool(defaults.get("plan_only_by_default"), True),
        },
    }


def resolve_project_profile(project_ai: Any, global_settings: Any | None = None) -> dict[str, Any]:
    project = normalize_project_ai(project_ai)
    global_cfg = normalize_global_settings(global_settings or read_global_settings())
    if project.get("mode") == "project":
        profile = normalize_profile(project.get("profile"))
        if _profile_allowed(profile, global_cfg.get("providers")):
            return profile
        profile["disabled_by_policy"] = True
        return profile
    return resolve_global_profile(global_cfg)


def _normalize_route_options(raw: Any) -> dict[str, Any]:
    """Return the small request-level option subset routes may safely override."""
    source = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    if "temperature" in source:
        try:
            value = float(source["temperature"])
            if math.isfinite(value):
                out["temperature"] = max(0.0, min(2.0, value))
        except (TypeError, ValueError):
            pass
    if "top_p" in source:
        try:
            value = float(source["top_p"])
            if math.isfinite(value):
                out["top_p"] = max(0.0, min(1.0, value))
        except (TypeError, ValueError):
            pass
    if "max_tokens" in source:
        out["max_tokens"] = _clamp_int(source["max_tokens"], 1, 131072, 4096)
    if "seed" in source:
        out["seed"] = _clamp_int(source["seed"], -2147483648, 2147483647, 0)
    return out


def normalize_route_target(raw: Any, default_profile_id: str = "") -> dict[str, Any]:
    """Normalize one primary connection plus its explicit fallback candidates."""
    source = raw if isinstance(raw, dict) else {}
    primary_id = _safe_identifier(source.get("profile_id"), default_profile_id, 80)
    fallbacks: list[str] = []
    raw_fallbacks = source.get("fallback_profile_ids")
    if isinstance(raw_fallbacks, list):
        for item in raw_fallbacks[:MAX_ROUTE_FALLBACKS * 4]:
            profile_id = _safe_identifier(item, "", 80)
            if profile_id and profile_id != primary_id and profile_id not in fallbacks:
                fallbacks.append(profile_id)
                if len(fallbacks) >= MAX_ROUTE_FALLBACKS:
                    break
    requirements = source.get("requirements") if isinstance(source.get("requirements"), dict) else {}
    provider_class = _enum(
        requirements.get("provider_class"),
        ROUTE_PROVIDER_CLASSES,
        "any",
    )
    return {
        "schema": ROUTE_TARGET_SCHEMA,
        "version": ROUTING_SETTINGS_VERSION,
        "profile_id": primary_id,
        "model_override": _safe_string(source.get("model_override"), "", 160),
        "fallback_profile_ids": fallbacks,
        "requirements": {
            "min_context_tokens": _clamp_int(
                requirements.get("min_context_tokens"),
                0,
                2097152,
                0,
            ),
            "structured_output": _safe_bool(requirements.get("structured_output"), False),
            "tool_calls": _safe_bool(requirements.get("tool_calls"), False),
            "provider_class": provider_class,
        },
        "options_override": _normalize_route_options(source.get("options_override")),
    }


def normalize_route_map(raw: Any) -> dict[str, Any]:
    """Normalize sparse stage/default routes and bounded exact-role overrides."""
    source = raw if isinstance(raw, dict) else {}
    if isinstance(source.get("routes"), dict):
        source = source["routes"]
    out: dict[str, Any] = {}
    for key in ("default",) + ROUTING_STAGES:
        if key in source:
            out[key] = normalize_route_target(source.get(key))
    raw_roles = source.get("roles")
    roles: dict[str, Any] = {}
    if isinstance(raw_roles, dict):
        for raw_role, target in raw_roles.items():
            role = _safe_identifier(raw_role, "", 96)
            if role and role not in roles:
                roles[role] = normalize_route_target(target)
            if len(roles) >= MAX_ROUTE_ROLES:
                break
    if roles:
        out["roles"] = roles
    return out


def normalize_routing_preset(raw: Any, default_profile_id: str = "") -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    preset_id = _safe_identifier(source.get("id"), "", 80)
    routes = normalize_route_map(source.get("routes"))
    if not routes and default_profile_id:
        routes = {"default": normalize_route_target({"profile_id": default_profile_id})}
    return {
        "schema": ROUTING_PRESET_SCHEMA,
        "version": ROUTING_SETTINGS_VERSION,
        "id": preset_id,
        "name": _safe_string(source.get("name"), preset_id or "Routing preset", 80),
        "description": _safe_string(source.get("description"), "", 500),
        "routes": routes,
    }


def _legacy_routing_preset(active_profile_id: str) -> dict[str, Any]:
    return normalize_routing_preset(
        {
            "id": LEGACY_ROUTING_PRESET_ID,
            "name": "Legacy single-provider",
            "description": "Automatically preserves the previous active connection for every stage.",
            "routes": {"default": {"profile_id": active_profile_id}},
        }
    )


def normalize_global_settings_v2(raw: Any) -> dict[str, Any]:
    """Migrate/normalize global settings in memory without changing disk persistence."""
    source = raw if isinstance(raw, dict) else {}
    legacy = normalize_global_settings(source)
    try:
        source_version = int(source.get("version", 1))
    except (TypeError, ValueError):
        source_version = 1
    presets: list[dict[str, Any]] = []
    raw_presets = source.get("routing_presets")
    if source_version >= ROUTING_SETTINGS_VERSION and isinstance(raw_presets, list):
        for item in raw_presets[:MAX_ROUTING_PRESETS]:
            preset = normalize_routing_preset(item)
            if preset["id"] and preset["id"] not in {entry["id"] for entry in presets}:
                presets.append(preset)
    if not presets:
        presets = [_legacy_routing_preset(legacy["active_profile_id"])]
    active_routing = _safe_identifier(
        source.get("active_routing_preset_id"),
        presets[0]["id"],
        80,
    )
    if active_routing not in {preset["id"] for preset in presets}:
        active_routing = presets[0]["id"]
    return {
        "schema": SETTINGS_SCHEMA,
        "version": ROUTING_SETTINGS_VERSION,
        "active_profile_id": legacy["active_profile_id"],
        "profiles": copy.deepcopy(legacy["profiles"]),
        "providers": copy.deepcopy(legacy["providers"]),
        "active_routing_preset_id": active_routing,
        "routing_presets": presets,
    }


def normalize_project_ai_v2(raw: Any) -> dict[str, Any]:
    """Migrate/normalize project routing in memory while retaining legacy fields."""
    source = raw if isinstance(raw, dict) else {}
    legacy = normalize_project_ai(source)
    try:
        source_version = int(source.get("version", 1))
    except (TypeError, ValueError):
        source_version = 1
    if source_version < ROUTING_SETTINGS_VERSION:
        if legacy["mode"] == "project":
            routing_mode = "custom"
            routing_preset_id = ""
            routing = {
                "default": normalize_route_target(
                    {"profile_id": legacy["profile"]["id"]}
                )
            }
        else:
            routing_mode = "inherit"
            routing_preset_id = ""
            routing = {}
    else:
        routing_mode = _enum(
            source.get("routing_mode"),
            PROJECT_ROUTING_MODES,
            "inherit",
        )
        routing_preset_id = _safe_identifier(source.get("routing_preset_id"), "", 80)
        routing = normalize_route_map(source.get("routing"))
    return {
        "schema": PROJECT_AI_SCHEMA,
        "version": ROUTING_SETTINGS_VERSION,
        "mode": legacy["mode"],
        "profile": copy.deepcopy(legacy["profile"]),
        "asset_policy": copy.deepcopy(legacy["asset_policy"]),
        "orchestrator_defaults": copy.deepcopy(legacy["orchestrator_defaults"]),
        "routing_mode": routing_mode,
        "routing_preset_id": routing_preset_id,
        "routing": routing,
    }


def _validation_issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _raw_canonical_duplicates(items: Any, path: str) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(items, list):
        return issues
    for index, item in enumerate(items):
        raw_id = item.get("id") if isinstance(item, dict) else ""
        canonical = _safe_identifier(raw_id, "", 80)
        if not canonical:
            continue
        if canonical in seen:
            issues.append(_validation_issue(
                "duplicate_id",
                f"{path}[{index}].id",
                f"ID duplicates canonical ID '{canonical}'.",
            ))
        seen.add(canonical)
    return issues


def _iter_route_targets(route_map: Any, base_path: str):
    routes = route_map if isinstance(route_map, dict) else {}
    for stage in ("default",) + ROUTING_STAGES:
        if stage in routes:
            yield f"{base_path}.{stage}", routes[stage]
    roles = routes.get("roles") if isinstance(routes.get("roles"), dict) else {}
    for role, target in roles.items():
        yield f"{base_path}.roles.{role}", target


def _validate_target_references(
    target: Any,
    path: str,
    profile_ids: set[str],
) -> list[dict[str, str]]:
    normalized = normalize_route_target(target)
    issues: list[dict[str, str]] = []
    primary = normalized["profile_id"]
    if not primary:
        issues.append(_validation_issue("missing_profile_id", f"{path}.profile_id", "A primary profile is required."))
    elif primary not in profile_ids:
        issues.append(_validation_issue("unknown_profile", f"{path}.profile_id", f"Profile '{primary}' does not exist."))
    for index, fallback_id in enumerate(normalized["fallback_profile_ids"]):
        if fallback_id not in profile_ids:
            issues.append(_validation_issue(
                "unknown_fallback_profile",
                f"{path}.fallback_profile_ids[{index}]",
                f"Fallback profile '{fallback_id}' does not exist.",
            ))
    return issues


def _validate_raw_target_shape(target: Any, path: str) -> list[dict[str, str]]:
    """Report ambiguous fallback input that normalization intentionally removes."""
    source = target if isinstance(target, dict) else {}
    primary = _safe_identifier(source.get("profile_id"), "", 80)
    raw_fallbacks = source.get("fallback_profile_ids")
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(raw_fallbacks, list):
        return issues
    for index, item in enumerate(raw_fallbacks[:MAX_ROUTE_FALLBACKS * 4]):
        fallback_id = _safe_identifier(item, "", 80)
        if not fallback_id:
            continue
        if fallback_id == primary:
            issues.append(_validation_issue(
                "primary_in_fallbacks",
                f"{path}.fallback_profile_ids[{index}]",
                "The primary profile cannot also be a fallback.",
            ))
        elif fallback_id in seen:
            issues.append(_validation_issue(
                "duplicate_fallback",
                f"{path}.fallback_profile_ids[{index}]",
                f"Fallback profile '{fallback_id}' is duplicated.",
            ))
        seen.add(fallback_id)
    return issues


def _validate_raw_route_map(route_map: Any, path: str) -> list[dict[str, str]]:
    source = route_map if isinstance(route_map, dict) else {}
    if isinstance(source.get("routes"), dict):
        source = source["routes"]
    issues: list[dict[str, str]] = []
    for target_path, target in _iter_route_targets(source, path):
        issues.extend(_validate_raw_target_shape(target, target_path))
    roles = source.get("roles") if isinstance(source.get("roles"), dict) else {}
    seen_roles: set[str] = set()
    for raw_role in roles:
        role = _safe_identifier(raw_role, "", 96)
        if role and role in seen_roles:
            issues.append(_validation_issue(
                "duplicate_role",
                f"{path}.roles.{raw_role}",
                f"Role duplicates canonical role '{role}'.",
            ))
        seen_roles.add(role)
    return issues


def validate_global_settings_v2(raw: Any) -> list[dict[str, str]]:
    """Return structural/reference issues without modifying the input."""
    source = raw if isinstance(raw, dict) else {}
    normalized = normalize_global_settings_v2(source)
    try:
        source_version = int(source.get("version", 1))
    except (TypeError, ValueError):
        source_version = 1
    issues = _raw_canonical_duplicates(source.get("profiles"), "profiles")
    if source_version >= ROUTING_SETTINGS_VERSION:
        issues.extend(_raw_canonical_duplicates(source.get("routing_presets"), "routing_presets"))
    raw_profiles = source.get("profiles") if isinstance(source.get("profiles"), list) else []
    for index, item in enumerate(raw_profiles):
        if not _safe_identifier(item.get("id") if isinstance(item, dict) else "", "", 80):
            issues.append(_validation_issue("missing_profile_id", f"profiles[{index}].id", "Profile ID is required."))
    raw_profile_ids = {
        _safe_identifier(item.get("id"), "", 80)
        for item in raw_profiles
        if isinstance(item, dict) and _safe_identifier(item.get("id"), "", 80)
    }
    requested_active_profile = _safe_identifier(source.get("active_profile_id"), "", 80)
    if requested_active_profile and requested_active_profile not in raw_profile_ids:
        issues.append(_validation_issue(
            "unknown_active_profile",
            "active_profile_id",
            f"Active profile '{requested_active_profile}' does not exist.",
        ))
    raw_presets = (
        source.get("routing_presets")
        if source_version >= ROUTING_SETTINGS_VERSION and isinstance(source.get("routing_presets"), list)
        else []
    )
    for index, item in enumerate(raw_presets):
        if not _safe_identifier(item.get("id") if isinstance(item, dict) else "", "", 80):
            issues.append(_validation_issue("missing_preset_id", f"routing_presets[{index}].id", "Routing preset ID is required."))
        route_map = item.get("routes") if isinstance(item, dict) else {}
        issues.extend(_validate_raw_route_map(route_map, f"routing_presets[{index}].routes"))
    if source_version >= ROUTING_SETTINGS_VERSION:
        raw_preset_ids = {
            _safe_identifier(item.get("id"), "", 80)
            for item in raw_presets
            if isinstance(item, dict) and _safe_identifier(item.get("id"), "", 80)
        }
        requested_active_preset = _safe_identifier(source.get("active_routing_preset_id"), "", 80)
        if requested_active_preset and requested_active_preset not in raw_preset_ids:
            issues.append(_validation_issue(
                "unknown_active_routing_preset",
                "active_routing_preset_id",
                f"Active routing preset '{requested_active_preset}' does not exist.",
            ))
    profile_ids = {profile["id"] for profile in normalized["profiles"]}
    for index, preset in enumerate(normalized["routing_presets"]):
        if not preset["routes"]:
            issues.append(_validation_issue(
                "empty_routing_preset",
                f"routing_presets[{index}].routes",
                "Routing preset has no routes.",
            ))
        elif "default" not in preset["routes"]:
            issues.append(_validation_issue(
                "missing_default_route",
                f"routing_presets[{index}].routes.default",
                "Routing preset needs a default route.",
            ))
        for path, target in _iter_route_targets(preset["routes"], f"routing_presets[{index}].routes"):
            issues.extend(_validate_target_references(target, path, profile_ids))
    return issues


def validate_project_ai_v2(raw: Any, global_settings: Any) -> list[dict[str, str]]:
    """Validate project routing references against saved and inline profiles."""
    source = raw if isinstance(raw, dict) else {}
    project = normalize_project_ai_v2(source)
    global_cfg = normalize_global_settings_v2(global_settings)
    profile_ids = {profile["id"] for profile in global_cfg["profiles"]}
    if project["mode"] == "project":
        profile_ids.add(project["profile"]["id"])
    issues = _validate_raw_route_map(source.get("routing"), "routing")
    if project["routing_mode"] == "preset":
        preset_id = project["routing_preset_id"]
        if not preset_id:
            issues.append(_validation_issue(
                "missing_project_preset",
                "routing_preset_id",
                "Preset routing mode requires a routing preset ID.",
            ))
        elif _preset_by_id(global_cfg, preset_id) is None:
            issues.append(_validation_issue(
                "unknown_routing_preset",
                "routing_preset_id",
                f"Routing preset '{preset_id}' does not exist.",
            ))
    if project["routing_mode"] == "custom" and not project["routing"]:
        issues.append(_validation_issue(
            "empty_project_routing",
            "routing",
            "Custom routing mode requires at least one route.",
        ))
    if project["routing_mode"] != "inherit":
        for path, target_value in _iter_route_targets(project["routing"], "routing"):
            issues.extend(_validate_target_references(target_value, path, profile_ids))
    return issues


def _preset_by_id(settings: dict[str, Any], preset_id: str) -> dict[str, Any] | None:
    for preset in settings.get("routing_presets") or []:
        if preset.get("id") == preset_id:
            return preset
    return None


def _candidate_from_map(
    candidates: list[dict[str, Any]],
    route_map: Any,
    key: str,
    source: str,
) -> None:
    routes = route_map if isinstance(route_map, dict) else {}
    if key in routes:
        candidates.append({"source": source, "route": normalize_route_target(routes[key])})


def resolve_routing_target(
    global_settings: Any,
    project_ai: Any | None = None,
    *,
    stage: str,
    role: str = "",
    request_route: Any | None = None,
) -> dict[str, Any]:
    """Resolve one stage/role deterministically and return full safe diagnostics."""
    global_cfg = normalize_global_settings_v2(global_settings)
    project_cfg = normalize_project_ai_v2(project_ai or {})
    stage_id = _safe_identifier(stage, "", 32).lower()
    role_id = _safe_identifier(role, "", 96)
    issues: list[dict[str, str]] = []
    if stage_id not in ROUTING_STAGES:
        issues.append(_validation_issue(
            "invalid_stage",
            "stage",
            f"Stage must be one of: {', '.join(ROUTING_STAGES)}.",
        ))
    candidates: list[dict[str, Any]] = []
    if request_route is not None:
        candidates.append({"source": "request", "route": normalize_route_target(request_route)})

    routing_mode = project_cfg.get("routing_mode")
    project_routes = project_cfg.get("routing") or {} if routing_mode != "inherit" else {}
    project_preset = None
    if routing_mode == "preset":
        requested_preset_id = project_cfg.get("routing_preset_id") or ""
        project_preset = _preset_by_id(global_cfg, requested_preset_id)
        if not requested_preset_id:
            issues.append(_validation_issue(
                "missing_project_preset",
                "routing_preset_id",
                "Preset routing mode requires a routing preset ID.",
            ))
        elif project_preset is None:
            issues.append(_validation_issue(
                "unknown_routing_preset",
                "routing_preset_id",
                f"Routing preset '{requested_preset_id}' does not exist.",
            ))
    global_preset = _preset_by_id(global_cfg, global_cfg["active_routing_preset_id"])

    if stage_id in ROUTING_STAGES:
        if stage_id == "specialists" and role_id:
            project_roles = project_routes.get("roles") if isinstance(project_routes.get("roles"), dict) else {}
            _candidate_from_map(candidates, project_roles, role_id, "project.role")
        _candidate_from_map(candidates, project_routes, stage_id, "project.stage")

        if project_preset is not None:
            preset_routes = project_preset.get("routes") or {}
            if stage_id == "specialists" and role_id:
                preset_roles = preset_routes.get("roles") if isinstance(preset_routes.get("roles"), dict) else {}
                _candidate_from_map(candidates, preset_roles, role_id, "project_preset.role")
            _candidate_from_map(candidates, preset_routes, stage_id, "project_preset.stage")

        if global_preset is not None:
            preset_routes = global_preset.get("routes") or {}
            if stage_id == "specialists" and role_id:
                preset_roles = preset_routes.get("roles") if isinstance(preset_routes.get("roles"), dict) else {}
                _candidate_from_map(candidates, preset_roles, role_id, "global_preset.role")
            _candidate_from_map(candidates, preset_routes, stage_id, "global_preset.stage")

        _candidate_from_map(candidates, project_routes, "default", "project.default")
        if project_preset is not None:
            _candidate_from_map(candidates, project_preset.get("routes"), "default", "project_preset.default")
        if global_preset is not None:
            _candidate_from_map(candidates, global_preset.get("routes"), "default", "global_preset.default")

    selected = candidates[0] if candidates else None
    profiles = {profile["id"]: profile for profile in global_cfg["profiles"]}
    if project_cfg["mode"] == "project":
        profiles[project_cfg["profile"]["id"]] = project_cfg["profile"]
    if selected is None and not issues:
        issues.append(_validation_issue("unresolved_route", "route", "No route applies to this stage."))
    if selected is not None:
        issues.extend(_validate_target_references(selected["route"], "route", set(profiles)))
        required_class = selected["route"]["requirements"]["provider_class"]
        requires_structured = selected["route"]["requirements"]["structured_output"]
        for profile_id in [selected["route"]["profile_id"], *selected["route"]["fallback_profile_ids"]]:
            profile = profiles.get(profile_id)
            if profile is not None and not _profile_allowed(profile, global_cfg["providers"]):
                issues.append(_validation_issue(
                    "profile_disabled_by_policy",
                    "route",
                    f"Profile '{profile_id}' is disabled by provider policy.",
                ))
            if profile is not None and required_class != "any" and _provider_class(profile) != required_class:
                issues.append(_validation_issue(
                    "provider_class_mismatch",
                    "route.requirements.provider_class",
                    f"Profile '{profile_id}' is {_provider_class(profile)}, not {required_class}.",
                ))
            if (
                profile is not None
                and requires_structured
                and profile.get("structured_output_mode") == "off"
            ):
                issues.append(_validation_issue(
                    "structured_output_disabled",
                    "route.requirements.structured_output",
                    f"Profile '{profile_id}' explicitly disables structured output.",
                ))

    diagnostics = []
    for index, candidate in enumerate(candidates):
        diagnostics.append({
            "source": candidate["source"],
            "selected": index == 0,
            "route": copy.deepcopy(candidate["route"]),
        })
    selected_route = copy.deepcopy(selected["route"]) if selected is not None else None
    selected_profiles: list[dict[str, Any]] = []
    if selected_route is not None:
        for profile_id in [selected_route["profile_id"], *selected_route["fallback_profile_ids"]]:
            if profile_id in profiles:
                selected_profiles.append(copy.deepcopy(profiles[profile_id]))
    return {
        "schema": ROUTE_RESOLUTION_SCHEMA,
        "version": ROUTING_SETTINGS_VERSION,
        "stage": stage_id,
        "role": role_id,
        "source": selected["source"] if selected is not None else "",
        "route": selected_route,
        "profiles": selected_profiles,
        "candidates": diagnostics,
        "errors": issues,
        "ok": selected is not None and not issues,
    }


def _redacted_endpoint(value: Any) -> str:
    """Keep an endpoint recognizable while removing userinfo, query, and fragment."""
    text = _safe_string(value, "", 500)
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
        if not parsed.scheme:
            return text.split("?", 1)[0].split("#", 1)[0]
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = host
        if parsed.port is not None:
            netloc = f"{host}:{parsed.port}"
        return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
    except (TypeError, ValueError):
        return text.split("?", 1)[0].split("#", 1)[0]


def routing_profile_summary(profile: Any) -> dict[str, Any]:
    """Return only fields suitable for a local route-preview response."""
    normalized = normalize_profile(profile)
    credential_ref = str(normalized.get("credential_ref") or "")
    return {
        "id": normalized["id"],
        "name": normalized["name"],
        "provider": normalized["provider"],
        "provider_class": _provider_class(normalized),
        "endpoint": _redacted_endpoint(normalized.get("base_url")),
        "model": normalized["model"],
        "credential_configured": bool(credential_ref),
        "credential_source": "environment" if credential_ref.lower().startswith("env:") else (
            "reference" if credential_ref else "none"
        ),
        "allow_local_url": bool(normalized["allow_local_url"]),
        "max_concurrency": normalized["max_concurrency"],
        "timeout_seconds": normalized["timeout_seconds"],
        "structured_output_mode": normalized["structured_output_mode"],
        "sandbox": normalized["sandbox"],
        "thread_mode": normalized["thread_mode"],
        "approval_mode": normalized["approval_mode"],
    }


def _request_override_for(route_map: Any, stage: str, role: str) -> dict[str, Any] | None:
    routes = normalize_route_map(route_map)
    if stage == "specialists" and role:
        roles = routes.get("roles") if isinstance(routes.get("roles"), dict) else {}
        if role in roles:
            return roles[role]
    if stage in routes:
        return routes[stage]
    if "default" in routes:
        return routes["default"]
    return None


def routing_override_for(route_map: Any, stage: str, role: str = "") -> dict[str, Any] | None:
    """Public copy-returning selector for an inline request routing map."""
    selected = _request_override_for(
        route_map,
        _safe_identifier(stage, "", 32).lower(),
        _safe_identifier(role, "", 96),
    )
    return copy.deepcopy(selected) if selected is not None else None


def _resolution_capability_checks(resolution: dict[str, Any]) -> dict[str, Any]:
    route = resolution.get("route") if isinstance(resolution.get("route"), dict) else {}
    requirements = route.get("requirements") if isinstance(route.get("requirements"), dict) else {}
    minimum_context = _clamp_int(requirements.get("min_context_tokens"), 0, 2097152, 0)
    needs_structured = _safe_bool(requirements.get("structured_output"), False)
    needs_tools = _safe_bool(requirements.get("tool_calls"), False)
    profile_checks = []
    for index, profile in enumerate(resolution.get("profiles") or []):
        structured_mode = str(profile.get("structured_output_mode") or "auto")
        profile_checks.append({
            "profile_id": profile.get("id") or "",
            "candidate": "primary" if index == 0 else "fallback",
            "context": {
                "status": "not_required" if minimum_context <= 0 else "unknown_not_probed",
                "minimum_tokens": minimum_context,
                "available_tokens": None,
            },
            "structured_output": {
                "status": (
                    "not_required"
                    if not needs_structured
                    else ("configured_off" if structured_mode == "off" else "unknown_not_probed")
                ),
                "mode": structured_mode,
            },
            "tool_calls": {
                "status": "not_required" if not needs_tools else "unknown_not_probed",
            },
        })
    return {
        "network_calls_made": False,
        "profiles": profile_checks,
    }


def build_routing_preview(
    global_settings: Any,
    project_ai: Any | None = None,
    *,
    stage: str = "",
    role: str = "",
    roles: Any = None,
    request_route: Any | None = None,
    request_routing: Any | None = None,
) -> dict[str, Any]:
    """Build a deterministic, redacted preview without provider/model calls."""
    global_cfg = normalize_global_settings_v2(global_settings)
    project_cfg = normalize_project_ai_v2(project_ai or {})
    requested: list[tuple[str, str, Any | None]] = []
    stage_id = _safe_identifier(stage, "", 32).lower()
    role_id = _safe_identifier(role, "", 96)
    if stage_id:
        override = request_route
        if override is None and request_routing is not None:
            override = _request_override_for(request_routing, stage_id, role_id)
        requested.append((stage_id, role_id, override))
    else:
        for default_stage in ROUTING_STAGES:
            override = _request_override_for(request_routing, default_stage, "") if request_routing is not None else None
            requested.append((default_stage, "", override))
        normalized_roles: list[str] = []
        if isinstance(roles, list):
            for raw_role in roles[:MAX_ROUTE_ROLES]:
                normalized_role = _safe_identifier(raw_role, "", 96)
                if normalized_role and normalized_role not in normalized_roles:
                    normalized_roles.append(normalized_role)
        for normalized_role in normalized_roles:
            override = _request_override_for(request_routing, "specialists", normalized_role) if request_routing is not None else None
            requested.append(("specialists", normalized_role, override))

    resolutions: list[dict[str, Any]] = []
    boundary_warnings: list[str] = []
    for requested_stage, requested_role, override in requested:
        resolution = resolve_routing_target(
            global_cfg,
            project_cfg,
            stage=requested_stage,
            role=requested_role,
            request_route=override,
        )
        summaries = [routing_profile_summary(profile) for profile in resolution.get("profiles") or []]
        classes = [summary["provider_class"] for summary in summaries]
        if classes and classes[0] == "local" and "online" in classes[1:]:
            warning = (
                f"{requested_stage}{':' + requested_role if requested_role else ''} "
                "has an explicit local-to-online fallback."
            )
            if warning not in boundary_warnings:
                boundary_warnings.append(warning)
        safe_resolution = copy.deepcopy(resolution)
        safe_resolution["profiles"] = summaries
        safe_resolution["capability_checks"] = _resolution_capability_checks(resolution)
        resolutions.append(safe_resolution)

    settings_errors = validate_global_settings_v2(global_settings)
    project_errors = validate_project_ai_v2(project_ai or {}, global_cfg)
    return {
        "schema": "vme.ai.routing_preview",
        "version": ROUTING_SETTINGS_VERSION,
        "ok": (
            not settings_errors
            and not project_errors
            and bool(resolutions)
            and all(item.get("ok") for item in resolutions)
        ),
        "network_calls_made": False,
        "active_routing_preset_id": global_cfg["active_routing_preset_id"],
        "settings_errors": settings_errors,
        "project_errors": project_errors,
        "warnings": boundary_warnings,
        "resolutions": resolutions,
    }


def default_profile() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_PROFILE)


def default_global_settings() -> dict[str, Any]:
    return normalize_global_settings_v2(DEFAULT_GLOBAL_SETTINGS)


def default_project_ai() -> dict[str, Any]:
    return normalize_project_ai_v2(DEFAULT_PROJECT_AI)


def provider_catalog() -> dict[str, Any]:
    return {
        "schema": "vme.ai.provider_catalog",
        "version": SETTINGS_VERSION,
        "providers": [copy.deepcopy(PROVIDER_CATALOG[key]) for key in PROVIDERS],
        "project_modes": list(PROJECT_MODES),
        "structured_output_modes": list(STRUCTURED_OUTPUT_MODES),
        "codex_sandbox_modes": list(CODEX_SANDBOXES),
        "codex_thread_modes": list(CODEX_THREAD_MODES),
        "codex_approval_modes": list(CODEX_APPROVAL_MODES),
        "defaults": {
            "profile": default_profile(),
            "project_ai": default_project_ai(),
        },
        "network_enabled": True,
    }


def project_catalog() -> dict[str, Any]:
    catalog = provider_catalog()
    return {
        "schema": "vme.ai.project_catalog",
        "version": SETTINGS_VERSION,
        "providers": catalog["providers"],
        "project_modes": catalog["project_modes"],
        "structured_output_modes": catalog["structured_output_modes"],
        "codex_sandbox_modes": list(CODEX_SANDBOXES),
        "codex_thread_modes": list(CODEX_THREAD_MODES),
        "codex_approval_modes": list(CODEX_APPROVAL_MODES),
        "orchestrator_defaults": copy.deepcopy(DEFAULT_PROJECT_AI["orchestrator_defaults"]),
        "asset_policy": copy.deepcopy(DEFAULT_PROJECT_AI["asset_policy"]),
    }


def _settings_source_version(raw: Any) -> int:
    try:
        return int(raw.get("version", 1)) if isinstance(raw, dict) else 1
    except (TypeError, ValueError):
        return 1


def read_global_settings_with_status() -> tuple[dict[str, Any], dict[str, Any]]:
    status = {
        "recovered_from_backup": False,
        "migrated_in_memory": False,
        "source_version": ROUTING_SETTINGS_VERSION,
        "newer_version_warning": "",
    }
    try:
        raw = json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default_global_settings(), status
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("AI defaults read failed, trying backup: %s", exc)
        try:
            raw = json.loads(DEFAULTS_BACKUP_PATH.read_text(encoding="utf-8"))
            status["recovered_from_backup"] = True
        except (FileNotFoundError, OSError, json.JSONDecodeError) as backup_exc:
            log.warning("AI defaults backup read failed, using defaults: %s", backup_exc)
            return default_global_settings(), status
    source_version = _settings_source_version(raw)
    status["source_version"] = source_version
    status["migrated_in_memory"] = source_version < ROUTING_SETTINGS_VERSION
    if source_version > ROUTING_SETTINGS_VERSION:
        status["newer_version_warning"] = (
            f"AI defaults version {source_version} is newer than supported version "
            f"{ROUTING_SETTINGS_VERSION}; saving is disabled to prevent downgrade data loss."
        )
        log.warning(status["newer_version_warning"])
    return normalize_global_settings_v2(raw), status


def read_global_settings() -> dict[str, Any]:
    settings, _status = read_global_settings_with_status()
    return settings


def _atomic_write_settings(path: Path, payload: str, prefix: str) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=str(SETTINGS_DIR),
            delete=False,
            prefix=prefix,
            suffix=".tmp",
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
        tmp_path.replace(path)
    except OSError:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def save_global_settings(raw: Any) -> dict[str, Any]:
    if _settings_source_version(raw) > ROUTING_SETTINGS_VERSION:
        raise ValueError("AI defaults use a newer unsupported version; refusing to downgrade them.")
    if DEFAULTS_PATH.exists():
        try:
            existing_raw = json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))
            if _settings_source_version(existing_raw) > ROUTING_SETTINGS_VERSION:
                raise ValueError(
                    "AI defaults were written by a newer app version; refusing to overwrite them."
                )
        except json.JSONDecodeError:
            existing_raw = None
    else:
        existing_raw = None
    if existing_raw is None and DEFAULTS_BACKUP_PATH.exists():
        try:
            backup_raw = json.loads(DEFAULTS_BACKUP_PATH.read_text(encoding="utf-8"))
            if _settings_source_version(backup_raw) > ROUTING_SETTINGS_VERSION:
                raise ValueError(
                    "AI defaults backup was written by a newer app version; refusing to overwrite recovery state."
                )
        except json.JSONDecodeError:
            pass
    issues = validate_global_settings_v2(raw)
    if issues:
        raise ValueError(f"invalid AI defaults: {issues}")
    settings = normalize_global_settings_v2(raw)
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(settings, indent=2, sort_keys=True) + "\n"
    if isinstance(existing_raw, dict):
        backup_payload = json.dumps(existing_raw, indent=2, sort_keys=True) + "\n"
        _atomic_write_settings(DEFAULTS_BACKUP_PATH, backup_payload, "ai_defaults_backup.")
    _atomic_write_settings(DEFAULTS_PATH, payload, "ai_defaults.")
    return settings
