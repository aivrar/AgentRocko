"""TTS settings and provider catalog helpers for Video Maker Editor.

This module deliberately contains no generation code. It owns the stable
settings contract shared by global defaults, project JSON, and future TTS UI
surfaces.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
from pathlib import Path
from typing import Any

from bridge_core import DATA_DIR, log
from bridge_reliability import atomic_write_json as _shared_atomic_write_json


SETTINGS_SCHEMA = "vme.tts.defaults"
PROJECT_TTS_SCHEMA = "vme.project.tts"
PROFILE_SCHEMA = "vme.tts.profile"
SETTINGS_VERSION = 1

SETTINGS_DIR = DATA_DIR / "settings"
DEFAULTS_PATH = SETTINGS_DIR / "tts_defaults.json"

PROVIDERS = ("tts_server", "windows", "edge_online", "piper")
PROJECT_MODES = ("global", "project")
OUTPUT_FORMATS = ("wav", "mp3", "flac", "ogg", "m4a")
SRT_SIZES = ("tiny", "base", "small", "medium", "large")
MAX_PARAM_KEYS = 96
MAX_PARAM_STRING = 2048
MAX_FALLBACKS = 8


DEFAULT_PROFILE: dict[str, Any] = {
    "schema": PROFILE_SCHEMA,
    "version": SETTINGS_VERSION,
    "provider": "tts_server",
    "model": "edge",
    "voice": "en-US-JennyNeural",
    "output_format": "wav",
    "generate_srt": False,
    "srt_words_per_line": 4,
    "srt_size": "base",
    "allow_online": True,
    "fallback_order": ["tts_server", "edge_online", "windows"],
    "params": {
        "skip_post_process": True,
    },
}

DEFAULT_PROJECT_TTS: dict[str, Any] = {
    "schema": PROJECT_TTS_SCHEMA,
    "version": SETTINGS_VERSION,
    "mode": "global",
    "profile": copy.deepcopy(DEFAULT_PROFILE),
    "asset_policy": {
        "save_generated_to_project": True,
        "directory": "media/tts",
    },
}

DEFAULT_GLOBAL_SETTINGS: dict[str, Any] = {
    "schema": SETTINGS_SCHEMA,
    "version": SETTINGS_VERSION,
    "profile": copy.deepcopy(DEFAULT_PROFILE),
    "providers": {
        "allow_online": True,
        "allow_companion": True,
        "allow_local_aux": True,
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


def _enum(value: Any, allowed: tuple[str, ...], default: str) -> str:
    text = _safe_string(value, default, 128).lower()
    return text if text in allowed else default


def _is_json_scalar(value: Any) -> bool:
    return value is None or isinstance(value, (bool, int, float, str))


def _safe_param_value(value: Any) -> Any:
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, str):
        return value[:MAX_PARAM_STRING]
    if isinstance(value, list):
        out = []
        for item in value[:64]:
            if _is_json_scalar(item):
                out.append(_safe_param_value(item))
        return out
    return None


def _normalize_params(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in raw.items():
        name = _safe_string(key, "", 80)
        if not name:
            continue
        if len(out) >= MAX_PARAM_KEYS:
            break
        if not all(ch.isalnum() or ch in "_-." for ch in name):
            continue
        safe_value = _safe_param_value(value)
        if safe_value is not None or value is None:
            out[name] = safe_value
    return out


def _normalize_fallbacks(raw: Any, primary: str) -> list[str]:
    primary_provider = _enum(primary, PROVIDERS, DEFAULT_PROFILE["provider"])
    values = raw if isinstance(raw, list) else []
    out: list[str] = []
    for item in values:
        provider = _enum(item, PROVIDERS, "")
        if provider and provider != primary_provider and provider not in out:
            out.append(provider)
        if len(out) >= MAX_FALLBACKS:
            break
    return [primary_provider, *out][:MAX_FALLBACKS]


def normalize_profile(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    provider = _enum(source.get("provider"), PROVIDERS, DEFAULT_PROFILE["provider"])
    fmt = _enum(
        source.get("output_format", source.get("format")),
        OUTPUT_FORMATS,
        DEFAULT_PROFILE["output_format"],
    )
    return {
        "schema": PROFILE_SCHEMA,
        "version": SETTINGS_VERSION,
        "provider": provider,
        "model": _safe_string(source.get("model"), DEFAULT_PROFILE["model"], 96),
        "voice": _safe_string(source.get("voice"), DEFAULT_PROFILE["voice"], 160),
        "output_format": fmt,
        "generate_srt": _safe_bool(
            source.get("generate_srt", source.get("srt")),
            DEFAULT_PROFILE["generate_srt"],
        ),
        "srt_words_per_line": _clamp_int(
            source.get("srt_words_per_line"),
            1,
            20,
            DEFAULT_PROFILE["srt_words_per_line"],
        ),
        "srt_size": _enum(source.get("srt_size"), SRT_SIZES, DEFAULT_PROFILE["srt_size"]),
        "allow_online": _safe_bool(source.get("allow_online"), DEFAULT_PROFILE["allow_online"]),
        "fallback_order": _normalize_fallbacks(source.get("fallback_order"), provider),
        "params": _normalize_params(source.get("params", DEFAULT_PROFILE["params"])),
    }


def normalize_project_tts(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    mode = _enum(source.get("mode"), PROJECT_MODES, DEFAULT_PROJECT_TTS["mode"])
    asset = source.get("asset_policy") if isinstance(source.get("asset_policy"), dict) else {}
    directory = _safe_string(asset.get("directory"), "media/tts", 160).replace("\\", "/")
    directory = "/".join(part for part in directory.split("/") if part not in ("", ".", ".."))
    if not directory:
        directory = "media/tts"
    return {
        "schema": PROJECT_TTS_SCHEMA,
        "version": SETTINGS_VERSION,
        "mode": mode,
        "profile": normalize_profile(source.get("profile")),
        "asset_policy": {
            "save_generated_to_project": _safe_bool(
                asset.get("save_generated_to_project"),
                DEFAULT_PROJECT_TTS["asset_policy"]["save_generated_to_project"],
            ),
            "directory": directory,
        },
    }


def normalize_global_settings(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    providers = source.get("providers") if isinstance(source.get("providers"), dict) else {}
    return {
        "schema": SETTINGS_SCHEMA,
        "version": SETTINGS_VERSION,
        "profile": normalize_profile(source.get("profile")),
        "providers": {
            "allow_online": _safe_bool(providers.get("allow_online"), True),
            "allow_companion": _safe_bool(providers.get("allow_companion"), True),
            "allow_local_aux": _safe_bool(providers.get("allow_local_aux"), True),
        },
    }


def _provider_allowed(provider: str, policy: dict[str, Any], allow_online: bool) -> bool:
    if provider not in PROVIDERS:
        return False
    if provider == "edge_online" and (not allow_online or policy.get("allow_online") is False):
        return False
    if provider == "tts_server" and policy.get("allow_companion") is False:
        return False
    if provider == "piper" and policy.get("allow_local_aux") is False:
        return False
    return True


def apply_provider_policy(profile: Any, provider_policy: Any) -> dict[str, Any]:
    normalized = normalize_profile(profile)
    policy = provider_policy if isinstance(provider_policy, dict) else {}
    allow_online = bool(normalized.get("allow_online")) and policy.get("allow_online") is not False
    allowed: list[str] = []
    for item in normalized.get("fallback_order") or []:
        provider = _enum(item, PROVIDERS, "")
        if _provider_allowed(provider, policy, allow_online) and provider not in allowed:
            allowed.append(provider)
    if not allowed:
        for provider in PROVIDERS:
            if _provider_allowed(provider, policy, allow_online):
                allowed.append(provider)
    if not allowed:
        return normalized
    provider = normalized["provider"] if _provider_allowed(normalized["provider"], policy, allow_online) else allowed[0]
    adjusted = dict(normalized)
    adjusted["provider"] = provider
    adjusted["allow_online"] = allow_online
    adjusted["fallback_order"] = allowed
    return normalize_profile(adjusted)


def default_project_tts() -> dict[str, Any]:
    return normalize_project_tts(DEFAULT_PROJECT_TTS)


def default_global_settings() -> dict[str, Any]:
    return normalize_global_settings(DEFAULT_GLOBAL_SETTINGS)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    _shared_atomic_write_json(path, payload, backup_count=1, sort_keys=True)


def read_global_settings() -> dict[str, Any]:
    if not DEFAULTS_PATH.exists():
        return default_global_settings()
    try:
        raw = json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("tts settings: could not read %s: %s", DEFAULTS_PATH, exc)
        return default_global_settings()
    return normalize_global_settings(raw)


def save_global_settings(raw: Any) -> dict[str, Any]:
    settings = normalize_global_settings(raw)
    _atomic_write_json(DEFAULTS_PATH, settings)
    return settings


def resolve_project_profile(project_tts: Any, global_settings: Any | None = None) -> dict[str, Any]:
    project_settings = normalize_project_tts(project_tts)
    if project_settings["mode"] == "project":
        return normalize_profile(project_settings["profile"])
    defaults = normalize_global_settings(global_settings) if global_settings is not None else read_global_settings()
    return apply_provider_policy(defaults["profile"], defaults["providers"])


def static_provider_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": "tts_server",
            "label": "TTS Server",
            "kind": "companion",
            "implemented": True,
            "requires_server": True,
            "requires_online": False,
            "description": "Uses the companion E:/tts_server app and its installed AI/cloud engines.",
        },
        {
            "id": "windows",
            "label": "Windows TTS",
            "kind": "local",
            "implemented": True,
            "requires_server": False,
            "requires_online": False,
            "description": "Built-in Windows System.Speech voices for offline fallback generation.",
        },
        {
            "id": "edge_online",
            "label": "Edge Online",
            "kind": "cloud",
            "implemented": True,
            "requires_server": False,
            "requires_online": True,
            "description": "Optional direct Edge voice fallback inside the editor when edge-tts is installed. Separate from the companion server's edge model.",
        },
        {
            "id": "piper",
            "label": "Piper Local",
            "kind": "local_aux",
            "implemented": True,
            "requires_server": False,
            "requires_online": False,
            "description": "Optional offline Piper engine using an auxiliary binary and voice model.",
        },
    ]


def _piper_candidate_paths() -> list[str]:
    roots = [
        DATA_DIR / "aux" / "piper",
        DATA_DIR / "runtime" / "piper",
        DATA_DIR / "bin",
    ]
    names = ["piper.exe", "piper"]
    found: list[str] = []
    for root in roots:
        for name in names:
            p = root / name
            if p.is_file():
                found.append(str(p.resolve()))
    which = shutil.which("piper")
    if which:
        found.append(str(Path(which).resolve()))
    out: list[str] = []
    for item in found:
        if item not in out:
            out.append(item)
    return out


def provider_catalog(include_status: bool = True) -> dict[str, Any]:
    providers = static_provider_catalog()
    if include_status:
        try:
            import bridge_tts_providers
            statuses = bridge_tts_providers.provider_statuses()
        except Exception as exc:
            statuses = {
                provider: {
                    "ready": False,
                    "state": "status_error",
                    "details": f"TTS provider status failed: {exc}",
                }
                for provider in PROVIDERS
            }
            capabilities = {}
        else:
            try:
                capabilities = bridge_tts_providers.provider_capabilities(statuses)
            except Exception as exc:
                log.warning("tts provider capabilities failed: %s", exc)
                capabilities = {}
        for item in providers:
            provider_id = item["id"]
            status = statuses.get(provider_id) or {}
            if "implemented" in status:
                item["implemented"] = bool(status.get("implemented"))
            item["status"] = status
            caps = capabilities.get(provider_id) or {}
            item["capabilities"] = caps
            item["models"] = caps.get("models", [])
            item["voices"] = caps.get("voices", [])
            item["params"] = caps.get("params", [])
    return {
        "schema": "vme.tts.providers",
        "version": SETTINGS_VERSION,
        "providers": providers,
        "defaults": read_global_settings(),
    }


def project_catalog() -> dict[str, Any]:
    return {
        "providers": static_provider_catalog(),
        "project_modes": list(PROJECT_MODES),
        "output_formats": list(OUTPUT_FORMATS),
        "srt_sizes": list(SRT_SIZES),
        "default_project_tts": default_project_tts(),
        "default_global_settings": default_global_settings(),
    }
