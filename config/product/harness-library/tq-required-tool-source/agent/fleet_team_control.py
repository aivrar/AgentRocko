"""Declarative, ownership-safe fleet team control for the primary orchestrator.

The model chooses a small typed role specification. Deterministic code resolves
saved presets and current endpoints, previews the exact change, applies it
under a lock, records ownership, and releases only resources created by that
team. This module never reads or persists credential values.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import uuid
from typing import Any

from agent.agent_context import get_session_id
from agent.agent_tools import register_tool
from shared.capabilities import (
    MODEL_RESPONSIBILITY_AUXILIARY,
    MODEL_RESPONSIBILITY_QUALIFIED,
    MODEL_RESPONSIBILITIES,
    normalize_model_responsibility,
)
from shared.agent_timeouts import DEFAULT_AGENT_TURN_SECONDS

log = logging.getLogger("bridge.fleet_team_control")

PLAN_SCHEMA = "tq.fleet-team-plan/1"
MANIFEST_SCHEMA = "tq.fleet-team-manifest/1"
_APPLY_LOCK = threading.Lock()
_ROLE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_TEAM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")
_ROLE_KINDS = frozenset({
    "orchestrator", "planner", "worker", "coder", "researcher",
    "reviewer", "browser", "media", "auxiliary", "verification",
})
_RUNTIME_KEYS = (
    "mode", "sandbox", "network_access", "effort", "service_tier",
    "session_mode", "tool_profile", "native_subagents", "max_turns",
    "timeout_seconds", "web_search", "skills", "self_check", "best_of_n",
    "fleet_delegation", "fleet_helper_cap",
)


class FleetTeamError(ValueError):
    """A deterministic plan/apply conflict safe to show to the orchestrator."""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _slug(value: Any, *, fallback: str = "team") -> str:
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return (text or fallback)[:32]


def _bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _integer(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _responsibility_default(provider: Any) -> str:
    return (
        MODEL_RESPONSIBILITY_QUALIFIED
        if str(provider or "").strip().lower() in {"codex_sdk", "grok_build"}
        else MODEL_RESPONSIBILITY_AUXILIARY
    )


def _store():
    from agent.agent_memory import store
    if store is None:
        raise FleetTeamError("Fleet team storage is unavailable")
    return store


def _presets() -> dict:
    from shared.system import read_presets
    return read_presets()


def _remote_services() -> dict[str, dict]:
    from remote_api.services import service_snapshot
    return service_snapshot()


def _fleet_snapshot() -> dict:
    """Stable public configuration used to reject stale plans."""
    remotes = []
    for service, raw in sorted(_remote_services().items()):
        provider = str(raw.get("provider") or "")
        remotes.append({
            "service": service,
            "port": int(raw.get("port") or 0),
            "provider": provider,
            "credential_name": str(raw.get("credential_name") or ""),
            "base_url": str(raw.get("base_url") or ""),
            "model": str(raw.get("model") or ""),
            "model_type": str(raw.get("model_type") or "llm"),
            "max_concurrent": int(raw.get("max_concurrent") or 1),
            "context_length": int(raw.get("context_length") or 0),
            "context_length_override": int(raw.get("context_length_override") or 0),
            "responsibility_class": normalize_model_responsibility(
                raw.get("responsibility_class"),
                default=_responsibility_default(provider),
            ),
            "runtime_config": {
                key: (raw.get("runtime_config") or {}).get(key)
                for key in _RUNTIME_KEYS
                if key in (raw.get("runtime_config") or {})
            },
        })
    locals_ = []
    try:
        from agent.agent_router import fleet
        endpoints = fleet.list_active()
    except (ImportError, AttributeError, RuntimeError):
        endpoints = []
    remote_ports = {item["port"] for item in remotes}
    for endpoint in endpoints:
        port = int(getattr(endpoint, "port", 0) or 0)
        if port in remote_ports:
            continue
        cfg = dict(getattr(endpoint, "load_config", None) or {})
        locals_.append({
            "port": port,
            "engine": str(getattr(endpoint, "engine", "") or ""),
            "model": str(getattr(endpoint, "model_name", "") or ""),
            "context_length": int(getattr(endpoint, "context_length", 0) or 0),
            "max_num_seqs": int(cfg.get("max_num_seqs") or 1),
            "gpu_ids": list(getattr(endpoint, "gpu_ids", None) or []),
            "tool_parser": str(cfg.get("tool_parser") or ""),
            "runtime_build": str(cfg.get("runtime_build") or "auto"),
            "responsibility_class": normalize_model_responsibility(
                cfg.get("responsibility_class")
            ),
        })
    locals_.sort(key=lambda item: item["port"])
    return {"remote": remotes, "local": locals_}


def _fleet_fingerprint() -> str:
    return _digest(_fleet_snapshot())


def _find_remote_preset(name: str) -> dict | None:
    remote = _presets().get("remote")
    if not isinstance(remote, dict):
        return None
    wanted = str(name or "").strip()
    config = remote.get(wanted)
    if isinstance(config, dict):
        return {"name": wanted, "config": dict(config)}
    folded = wanted.casefold()
    matches = [
        (preset_name, cfg) for preset_name, cfg in remote.items()
        if str(preset_name).casefold() == folded and isinstance(cfg, dict)
    ]
    if len(matches) == 1:
        return {"name": str(matches[0][0]), "config": dict(matches[0][1])}
    return None


def _find_local_preset(name: str) -> dict | None:
    from agent.agent_router import list_fleet_presets
    wanted = str(name or "").strip()
    matches = []
    for record in list_fleet_presets():
        if record.get("name") == wanted or f"{record.get('source')}:{record.get('name')}" == wanted:
            return record
        if str(record.get("name") or "").casefold() == wanted.casefold():
            matches.append(record)
    return matches[0] if len(matches) == 1 else None


def _role_defaults(kind: str) -> dict:
    if kind in {"reviewer", "researcher", "verification"}:
        return {
            "mode": "outer_managed", "sandbox": "read_only",
            "tool_profile": "research", "native_subagents": 1,
            "web_search": kind in {"researcher", "reviewer"},
            "skills": True, "self_check": False, "fleet_delegation": False,
        }
    if kind in {"orchestrator", "planner"}:
        return {
            "mode": "native_team", "sandbox": "workspace_write",
            "tool_profile": "full", "native_subagents": 4,
            "web_search": True, "skills": True, "self_check": True,
            "fleet_delegation": True,
        }
    if kind == "media":
        return {
            "mode": "outer_managed", "sandbox": "workspace_write",
            "tool_profile": "media", "native_subagents": 1,
            "web_search": True, "skills": True, "self_check": False,
            "fleet_delegation": False,
        }
    return {
        "mode": "outer_managed", "sandbox": "workspace_write",
        "tool_profile": "lean_code", "native_subagents": 1,
        "web_search": True, "skills": True, "self_check": False,
        "fleet_delegation": False,
    }


def _role_capability(kind: str) -> str:
    """Return the explicit routing capability for one semantic team role."""
    return {
        "orchestrator": "orchestrator",
        "planner": "planner",
        "worker": "worker",
        "coder": "worker",
        "researcher": "researcher",
        "reviewer": "reviewer",
        "verification": "worker",
    }.get(str(kind or "").strip().lower(), "")


def _running_remote_template(role: dict, provider: str, model: str) -> dict:
    """Resolve a non-secret transport template from an existing exact route.

    A model name and provider are not enough to clone a generic OpenAI-
    compatible endpoint: its saved credential nickname, provider URL, context,
    and capability contract are part of its identity.  Prefer an explicit
    ``source_port``.  Otherwise reuse a running route only when all exact
    provider/model matches agree on one transport contract.
    """
    matches = []
    for service, raw in sorted(_remote_services().items()):
        if (
            str(raw.get("provider") or "").strip() != provider
            or str(raw.get("model") or "").strip() != model
        ):
            continue
        matches.append((service, dict(raw)))
    source_port = _integer(role.get("source_port"), 0, 0, 65535)
    if source_port:
        matches = [
            item for item in matches
            if int(item[1].get("port") or 0) == source_port
        ]
        if not matches:
            raise FleetTeamError(
                f"Role {role['name']!r} source_port {source_port} is not a "
                f"running {provider}/{model} route"
            )
    if not matches:
        return {}

    def contract(raw: dict) -> tuple:
        return (
            str(raw.get("credential_name") or ""),
            str(raw.get("base_url") or "").rstrip("/"),
            str(raw.get("model_type") or "llm"),
            int(raw.get("context_length_override") or raw.get("context_length") or 0),
            tuple(sorted(str(value) for value in (raw.get("capabilities") or []))),
            normalize_model_responsibility(
                raw.get("responsibility_class"),
                default=_responsibility_default(provider),
            ),
        )

    contracts = {contract(raw) for _service, raw in matches}
    if len(contracts) != 1:
        ports = sorted(int(raw.get("port") or 0) for _service, raw in matches)
        raise FleetTeamError(
            f"Role {role['name']!r} matches different running transport "
            f"contracts on ports {ports}; choose a saved preset or source_port"
        )
    _service, raw = matches[0]
    context_length = int(
        raw.get("context_length_override") or raw.get("context_length") or 0
    )
    return {
        "provider": provider,
        "credential_name": str(raw.get("credential_name") or ""),
        "base_url": str(raw.get("base_url") or ""),
        "model": model,
        "model_type": str(raw.get("model_type") or "llm"),
        "max_concurrent": int(raw.get("max_concurrent") or 1),
        "context_length_override": context_length,
        "context_source": str(raw.get("context_source") or "endpoint_context"),
        "capabilities": list(raw.get("capabilities") or []),
        "allow_local_url": bool(raw.get("allow_local", False)),
        "runtime_config": dict(raw.get("runtime_config") or {}),
        "responsibility_class": normalize_model_responsibility(
            raw.get("responsibility_class"),
            default=_responsibility_default(provider),
        ),
    }


def _preset_remote_body(preset: dict) -> dict:
    cfg = preset["config"]
    provider = str(cfg.get("rm-provider") or "").strip()
    runtime = {
        "mode": cfg.get("rm-runtime-mode", "outer_managed"),
        "sandbox": cfg.get("rm-runtime-sandbox", "workspace_write"),
        "network_access": _bool(cfg.get("rm-runtime-network"), False),
        "effort": cfg.get("rm-runtime-effort", "high"),
        "service_tier": cfg.get("rm-runtime-service-tier", "standard"),
        "native_subagents": cfg.get("rm-runtime-subagents", 1),
        "session_mode": cfg.get("rm-runtime-session", "fresh"),
        "max_turns": cfg.get("rm-runtime-max-turns", 32),
        "timeout_seconds": cfg.get(
            "rm-runtime-timeout", DEFAULT_AGENT_TURN_SECONDS,
        ),
        "tool_profile": cfg.get("rm-runtime-tool-profile", "lean_code"),
        "best_of_n": cfg.get("rm-runtime-best-of", 1),
        "web_search": _bool(cfg.get("rm-runtime-web"), True),
        "skills": _bool(cfg.get("rm-runtime-skills"), True),
        "self_check": _bool(cfg.get("rm-runtime-self-check"), False),
        "fleet_delegation": _bool(cfg.get("rm-runtime-fleet"), True),
        "fleet_helper_cap": cfg.get("rm-runtime-fleet-helpers", 4),
    }
    model = str(cfg.get("rm-model-override") or cfg.get("rm-model") or "").strip()
    context_override = _integer(
        cfg.get("rm-runtime-context") or cfg.get("rm-context-length"), 0, 0, 16_777_216,
    )
    return {
        "provider": provider,
        "credential_name": str(cfg.get("rm-credential") or "").strip(),
        "base_url": str(cfg.get("rm-base-url") or "").strip(),
        "model": model,
        "model_type": str(cfg.get("rm-model-type") or "llm"),
        "port": _integer(cfg.get("rm-port"), 0, 0, 65535),
        "max_concurrent": _integer(cfg.get("rm-max-concurrent"), 1, 1, 1024),
        "context_length_override": context_override,
        "allow_local_url": _bool(cfg.get("rm-allow-local-url"), False),
        "runtime_config": runtime,
        "responsibility_class": normalize_model_responsibility(
            cfg.get("rm-responsibility"),
            default=_responsibility_default(provider),
        ),
    }


def _remote_body(role: dict, preset: dict | None) -> tuple[dict, list[str]]:
    base = _preset_remote_body(preset) if preset else {}
    kind = role["kind"]
    defaults = _role_defaults(kind)
    runtime = dict(defaults)
    runtime.update(base.get("runtime_config") or {})
    aliases = {
        "reasoning_effort": "effort", "fast_mode": "service_tier",
    }
    for source, target in aliases.items():
        if source in role:
            value = role[source]
            runtime[target] = "fast" if source == "fast_mode" and _bool(value) else (
                "standard" if source == "fast_mode" else value
            )
    for key in _RUNTIME_KEYS:
        if key in role:
            runtime[key] = role[key]
    provider = str(role.get("provider") or base.get("provider") or "").strip()
    model = str(role.get("model") or base.get("model") or "").strip()
    source_port = _integer(role.get("source_port"), 0, 0, 65535)
    if preset is None and source_port and (not provider or not model):
        source_matches = [
            dict(raw) for raw in _remote_services().values()
            if int(raw.get("port") or 0) == source_port
        ]
        if len(source_matches) != 1:
            raise FleetTeamError(
                f"Role {role['name']!r} source_port {source_port} is not one "
                "unique running remote route"
            )
        source = source_matches[0]
        provider = provider or str(source.get("provider") or "").strip()
        model = model or str(source.get("model") or "").strip()
    if preset is None and model and not provider:
        matching_providers = {
            str(raw.get("provider") or "").strip()
            for raw in _remote_services().values()
            if str(raw.get("model") or "").strip() == model
        }
        matching_providers.discard("")
        if len(matching_providers) == 1:
            provider = next(iter(matching_providers))
    if not provider or not model:
        raise FleetTeamError(
            f"Role {role['name']!r} needs a remote preset, a running source_port, "
            "or explicit provider and model"
        )
    from remote_api import providers as remote_providers
    if remote_providers.get_provider(provider) is None:
        supported = ", ".join(sorted(remote_providers.PROVIDERS))
        raise FleetTeamError(
            f"Role {role['name']!r} uses unsupported provider {provider!r}. "
            f"Use the exact provider/source_port from fleet_team_catalog; "
            f"supported providers: {supported}. Do not retry unchanged."
        )
    if preset is None:
        running_template = _running_remote_template(role, provider, model)
        if running_template:
            base = running_template
            runtime = dict(defaults)
            runtime.update(base.get("runtime_config") or {})
            for source, target in aliases.items():
                if source in role:
                    value = role[source]
                    runtime[target] = (
                        "fast" if source == "fast_mode" and _bool(value)
                        else "standard" if source == "fast_mode" else value
                    )
            for key in _RUNTIME_KEYS:
                if key in role:
                    runtime[key] = role[key]
        elif provider == "openai_compat" and not str(
            role.get("base_url") or ""
        ).strip():
            raise FleetTeamError(
                f"Role {role['name']!r} uses generic openai_compat without a "
                "matching running route; choose a saved preset/source_port or "
                "provide base_url and credential_name"
            )
    body = {
        **base,
        "provider": provider,
        "model": model,
        "model_type": "llm",
        "credential_name": str(
            role.get("credential_name") or base.get("credential_name") or ""
        ).strip(),
        "base_url": str(role.get("base_url") or base.get("base_url") or "").strip(),
        "max_concurrent": max(
            role["count"],
            _integer(role.get("max_concurrent") or base.get("max_concurrent"), role["count"], 1, 1024),
        ),
        "allow_local_url": _bool(
            role.get("allow_local_url"), _bool(base.get("allow_local_url"), False),
        ),
        "runtime_config": runtime,
        "responsibility_class": normalize_model_responsibility(
            role.get("responsibility_class"),
            default=(
                MODEL_RESPONSIBILITY_AUXILIARY
                if kind == "auxiliary"
                else normalize_model_responsibility(
                    base.get("responsibility_class"),
                    default=_responsibility_default(provider),
                )
            ),
        ),
    }
    if (
        provider in {"codex_sdk", "grok_build"}
        and runtime != (base.get("runtime_config") or {})
    ):
        # Capabilities are derived from runtime mode by start_service. A
        # cloned route whose runtime changed must not carry stale derived
        # capabilities into apply verification.
        body.pop("capabilities", None)
    role_capability = _role_capability(kind)
    if role_capability:
        # Model/provider catalogs describe what the model can do. The team
        # declaration describes what this exact route is authorized to do.
        # Persist that semantic role explicitly so restart and helper routing
        # never have to infer worker/reviewer authority from a service name.
        capabilities = [
            str(value).strip().lower()
            for value in (body.get("capabilities") or [])
            if str(value).strip()
        ]
        if role_capability not in capabilities:
            capabilities.append(role_capability)
        body["capabilities"] = sorted(set(capabilities))
    if "port" in role:
        body["port"] = _integer(role.get("port"), 0, 0, 65535)
    if "context_length" in role:
        body["context_length_override"] = _integer(
            role.get("context_length"), 0, 0, 16_777_216,
        )
    warnings = []
    if runtime.get("mode") == "native_team" and role["count"] > 1:
        raise FleetTeamError(
            f"Role {role['name']!r} requests {role['count']} outer seats with native_team; "
            "choose outer_managed for TQ workers or count=1 for one native team"
        )
    if runtime.get("mode") == "native_team" and body["max_concurrent"] > 1:
        if "max_concurrent" in role:
            raise FleetTeamError(
                f"Role {role['name']!r} explicitly requests max_concurrent="
                f"{body['max_concurrent']}, but native_team owns one outer seat"
            )
        warnings.append(
            f"Role {role['name']} uses one outer seat because native_team owns its inner fan-out"
        )
    if provider != "codex_sdk" and str(runtime.get("service_tier")) == "fast":
        raise FleetTeamError("Fast service tier is supported only by the Codex runtime")
    if provider not in {"codex_sdk", "grok_build"} and role["count"] > 8:
        warnings.append("Large hosted endpoint concurrency is provider-controlled; verify its quota")
    return body, warnings


def _normalized_remote_body(body: dict) -> dict:
    from remote_api.agent_runtimes import (
        model_metadata,
        runtime_config_for_model,
        service_tier_supported,
    )
    provider = str(body.get("provider") or "")
    normalized = dict(body)
    if provider in {"codex_sdk", "grok_build"}:
        metadata = model_metadata(provider, str(body.get("model") or ""))
        normalized["runtime_config"] = runtime_config_for_model(
            provider, str(body.get("model") or ""),
            body.get("runtime_config"), metadata,
        )
        service_tier = str(
            normalized["runtime_config"].get("service_tier") or "standard"
        )
        if not service_tier_supported(
            provider, str(body.get("model") or ""), service_tier, metadata,
        ):
            raise FleetTeamError(
                f"Model {body.get('model')!r} does not support the "
                f"{service_tier!r} service tier"
            )
    else:
        normalized["runtime_config"] = {}
    normalized["max_concurrent"] = int(body.get("max_concurrent") or 1)
    if normalized["runtime_config"].get("mode") == "native_team":
        normalized["max_concurrent"] = 1
    if int(normalized["runtime_config"].get("best_of_n") or 1) > 1:
        normalized["max_concurrent"] = 1
    normalized["context_length_override"] = int(body.get("context_length_override") or 0)
    normalized["responsibility_class"] = normalize_model_responsibility(
        body.get("responsibility_class"),
        default=_responsibility_default(provider),
    )
    return normalized


def _remote_mismatches(expected: dict, actual: dict) -> list[str]:
    mismatches = []
    for key in ("provider", "model", "credential_name"):
        if str(actual.get(key) or "") != str(expected.get(key) or ""):
            mismatches.append(key)
    if str(expected.get("base_url") or "") and (
        str(actual.get("base_url") or "").rstrip("/")
        != str(expected.get("base_url") or "").rstrip("/")
    ):
        mismatches.append("base_url")
    if int(actual.get("max_concurrent") or 1) < int(expected.get("max_concurrent") or 1):
        mismatches.append("max_concurrent")
    if normalize_model_responsibility(
        actual.get("responsibility_class"),
        default=_responsibility_default(actual.get("provider")),
    ) != normalize_model_responsibility(
        expected.get("responsibility_class"),
        default=_responsibility_default(expected.get("provider")),
    ):
        mismatches.append("responsibility_class")
    requested_context = int(expected.get("context_length_override") or 0)
    if requested_context and int(actual.get("context_length") or 0) != requested_context:
        mismatches.append("context_length")
    expected_capabilities = {
        str(value) for value in (expected.get("capabilities") or [])
    }
    actual_capabilities = {
        str(value) for value in (actual.get("capabilities") or [])
    }
    if expected_capabilities and not expected_capabilities.issubset(actual_capabilities):
        mismatches.append("capabilities")
    expected_runtime = expected.get("runtime_config") or {}
    actual_runtime = actual.get("runtime_config") or {}
    for key, value in expected_runtime.items():
        if key in _RUNTIME_KEYS and actual_runtime.get(key) != value:
            mismatches.append(f"runtime_config.{key}")
    return mismatches


def _matching_remote(expected: dict) -> tuple[str, dict] | None:
    for service, actual in sorted(_remote_services().items()):
        if not _remote_mismatches(expected, actual):
            return service, actual
    return None


def _exact_remote_adoption(role: dict) -> tuple[str, dict]:
    """Resolve one running route without cloning or changing its contract."""
    if str(role.get("preset") or "").strip():
        raise FleetTeamError(
            f"Role {role['name']!r} cannot combine adopt_existing with a preset"
        )
    source_port = _integer(role.get("source_port"), 0, 0, 65535)
    if not source_port:
        raise FleetTeamError(
            f"Role {role['name']!r} needs source_port when adopt_existing is true"
        )
    matches = [
        (service, dict(raw))
        for service, raw in sorted(_remote_services().items())
        if int(raw.get("port") or 0) == source_port
    ]
    if len(matches) != 1:
        raise FleetTeamError(
            f"Role {role['name']!r} source_port {source_port} is not one "
            "unique running remote route"
        )
    service, actual = matches[0]

    for key in ("provider", "model", "credential_name"):
        if key in role and str(role.get(key) or "") != str(actual.get(key) or ""):
            raise FleetTeamError(
                f"Role {role['name']!r} cannot adopt source_port {source_port}: "
                f"requested {key} differs from the running route"
            )
    if "base_url" in role and (
        str(role.get("base_url") or "").rstrip("/")
        != str(actual.get("base_url") or "").rstrip("/")
    ):
        raise FleetTeamError(
            f"Role {role['name']!r} cannot adopt source_port {source_port}: "
            "requested base_url differs from the running route"
        )
    if "port" in role and _integer(role.get("port"), 0, 0, 65535) != source_port:
        raise FleetTeamError(
            f"Role {role['name']!r} cannot adopt source_port {source_port} "
            "onto a different port"
        )
    if "context_length" in role and _integer(
        role.get("context_length"), 0, 0, 16_777_216,
    ) != int(actual.get("context_length_override") or actual.get("context_length") or 0):
        raise FleetTeamError(
            f"Role {role['name']!r} cannot adopt source_port {source_port}: "
            "requested context_length differs from the running route"
        )
    if "responsibility_class" in role and normalize_model_responsibility(
        role.get("responsibility_class")
    ) != normalize_model_responsibility(
        actual.get("responsibility_class"),
        default=_responsibility_default(actual.get("provider")),
    ):
        raise FleetTeamError(
            f"Role {role['name']!r} cannot adopt source_port {source_port}: "
            "requested responsibility_class differs from the running route"
        )

    actual_runtime = dict(actual.get("runtime_config") or {})
    requested_runtime = {
        key: role[key] for key in _RUNTIME_KEYS if key in role
    }
    if "reasoning_effort" in role:
        requested_runtime["effort"] = role["reasoning_effort"]
    if "fast_mode" in role:
        requested_runtime["service_tier"] = (
            "fast" if _bool(role.get("fast_mode")) else "standard"
        )
    for key, value in requested_runtime.items():
        if actual_runtime.get(key) != value:
            raise FleetTeamError(
                f"Role {role['name']!r} cannot adopt source_port {source_port}: "
                f"requested runtime_config.{key} differs from the running route"
            )

    capacity = int(actual.get("max_concurrent") or 1)
    if role["count"] > capacity:
        raise FleetTeamError(
            f"Role {role['name']!r} needs {role['count']} seats, but exact "
            f"source_port {source_port} exposes {capacity}"
        )
    context_length = int(
        actual.get("context_length_override") or actual.get("context_length") or 0
    )
    body = {
        "provider": str(actual.get("provider") or ""),
        "credential_name": str(actual.get("credential_name") or ""),
        "base_url": str(actual.get("base_url") or ""),
        "model": str(actual.get("model") or ""),
        "model_type": str(actual.get("model_type") or "llm"),
        "max_concurrent": capacity,
        "context_length_override": context_length,
        "context_source": str(actual.get("context_source") or "endpoint_context"),
        "capabilities": list(actual.get("capabilities") or []),
        "allow_local_url": bool(actual.get("allow_local", False)),
        "runtime_config": actual_runtime,
        "responsibility_class": normalize_model_responsibility(
            actual.get("responsibility_class"),
            default=_responsibility_default(actual.get("provider")),
        ),
    }
    return service, body


def _matching_local(preset: dict, count: int) -> dict | None:
    models = list(preset.get("models") or [])
    if len(models) != 1:
        return None
    wanted = models[0]
    for actual in _fleet_snapshot()["local"]:
        if (
            actual["engine"] == str(wanted.get("engine") or "llamacpp")
            and actual["model"] == str(wanted.get("model") or "")
            and actual["max_num_seqs"] >= count
            and actual.get("responsibility_class", "auxiliary")
            == normalize_model_responsibility(
                wanted.get("responsibility_class")
            )
        ):
            return actual
    return None


def _normalize_roles(roles: Any) -> list[dict]:
    if not isinstance(roles, list) or not roles:
        raise FleetTeamError("roles must be a non-empty array")
    if len(roles) > 16:
        raise FleetTeamError("A team may define at most 16 role groups")
    normalized, names = [], set()
    total = 0
    for index, raw in enumerate(roles):
        if not isinstance(raw, dict):
            raise FleetTeamError(f"roles[{index}] must be an object")
        role = dict(raw)
        kind = str(role.get("kind") or role.get("role") or "worker").strip().lower()
        if kind not in _ROLE_KINDS:
            raise FleetTeamError(f"roles[{index}].kind is unsupported: {kind!r}")
        name = str(role.get("name") or f"{kind}-{index + 1}").strip().lower()
        if not _ROLE_RE.fullmatch(name) or name in names:
            raise FleetTeamError(f"roles[{index}].name must be unique and URL-safe")
        count = _integer(role.get("count"), 1, 1, 32)
        raw_responsibility = role.get("responsibility_class")
        if raw_responsibility not in (None, "") and str(
            raw_responsibility
        ).strip().lower() not in MODEL_RESPONSIBILITIES:
            raise FleetTeamError(
                f"roles[{index}].responsibility_class must be 'auxiliary' or 'qualified'"
            )
        total += count
        names.add(name)
        role.update({"name": name, "kind": kind, "count": count})
        normalized.append(role)
    if total > 64:
        raise FleetTeamError("A team may request at most 64 total seats")
    return normalized


def team_catalog(*, session_id: str = "") -> dict:
    """Return bounded, non-secret inputs available for a team plan."""
    remote_presets = []
    group = _presets().get("remote") or {}
    if isinstance(group, dict):
        for name, config in sorted(group.items()):
            if not isinstance(config, dict):
                continue
            body = _preset_remote_body({"name": str(name), "config": config})
            runtime = body.get("runtime_config") or {}
            remote_presets.append({
                "name": str(name),
                "provider": body.get("provider", ""),
                "model": body.get("model", ""),
                "credential_name": body.get("credential_name", ""),
                "reasoning_effort": runtime.get("effort", ""),
                "service_tier": runtime.get("service_tier", "standard"),
                "mode": runtime.get("mode", ""),
                "sandbox": runtime.get("sandbox", ""),
                "tool_profile": runtime.get("tool_profile", ""),
                "context_length": int(body.get("context_length_override") or 0),
                "max_concurrent": int(body.get("max_concurrent") or 1),
                "responsibility_class": body.get(
                    "responsibility_class", "auxiliary"
                ),
            })
            if len(remote_presets) >= 200:
                break
    local_presets = []
    try:
        from agent.agent_router import list_fleet_presets
        for record in list_fleet_presets()[:200]:
            local_presets.append({
                "name": str(record.get("name") or ""),
                "source": str(record.get("source") or ""),
                "models": [
                    {
                        "engine": str(item.get("engine") or "llamacpp"),
                        "model": str(item.get("model") or ""),
                        "context_length": int(item.get("context_length") or 0),
                        "max_num_seqs": int(item.get("max_num_seqs") or 1),
                        "responsibility_class": normalize_model_responsibility(
                            item.get("responsibility_class")
                        ),
                    }
                    for item in (record.get("models") or [])[:16]
                    if isinstance(item, dict)
                ],
            })
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
        local_presets = []
    teams = [
        {
            "team_id": record.get("team_id", ""),
            "team_name": record.get("team_name", ""),
            "state": record.get("state", ""),
            "ports": list(record.get("ports") or []),
            "roles": list(record.get("roles") or []),
        }
        for record in _store().fleet_team_manifest_list(
            session_id, active_only=True,
        )[:20]
    ]
    active_team_count = len(teams)
    if active_team_count == 1:
        team_reference = {
            "status": "resolved",
            "team_id": str(teams[0].get("team_id") or ""),
            "team_name": str(teams[0].get("team_name") or ""),
            "instruction": (
                "Deictic references such as 'this team' or 'the current team' "
                "resolve to this active session team."
            ),
        }
    elif active_team_count == 0:
        team_reference = {
            "status": "unresolved_no_active_team",
            "team_id": "",
            "team_name": "",
            "instruction": (
                "No team is active for this session. Saved presets are candidates, "
                "not current teams; ask one concise clarifying question before "
                "binding a deictic team reference."
            ),
        }
    else:
        team_reference = {
            "status": "unresolved_multiple_active_teams",
            "team_id": "",
            "team_name": "",
            "instruction": (
                "More than one team is active for this session; ask which team_id "
                "the user means before binding a deictic team reference."
            ),
        }
    return {
        "ok": True,
        "running": _fleet_snapshot(),
        "remote_presets": remote_presets,
        "local_presets": local_presets,
        "active_session_teams": teams,
        "active_session_team_count": active_team_count,
        "team_reference": team_reference,
        "limits": {"role_groups": 16, "seats": 64},
        "secrets_included": False,
    }


def _catalog_text_matches(record: Any, query: str) -> bool:
    """Match one query or comma/pipe-separated alternative queries.

    A team request commonly names several candidate runtimes in one catalog
    lookup (for example ``Grok 4.5, Luna, DeepSeek Flash``).  Treat each
    comma/pipe-delimited clause as an alternative while still requiring every
    word inside a clause.  This keeps a focused query such as ``deepseek
    reviewer`` precise without making a multi-runtime lookup return nothing.
    """
    text = str(query or "").strip().casefold()
    if not text:
        return True
    clauses = [
        [term for term in clause.split() if term]
        for clause in re.split(r"[,|]+", text)
    ]
    clauses = [terms for terms in clauses if terms]
    if not clauses:
        return True
    haystack = _json(record).casefold()
    return any(all(term in haystack for term in terms) for terms in clauses)


def _team_catalog_tool_view(catalog: dict, *, include_presets: bool = False,
                            query: str = "") -> dict:
    """Build the bounded view returned to an agent tool call.

    The durable catalog retains exact preset/runtime data for planning and UI
    use.  Most conversational team requests, however, name already-running
    routes.  Returning every saved local and remote preset on every first call
    needlessly consumes tens of thousands of prompt characters.  The tool view
    therefore defaults to concise running routes plus active-team identity;
    callers can explicitly request searched preset candidates when needed.
    """
    running = catalog.get("running") or {}
    remote_fields = (
        "service", "port", "provider", "model", "max_concurrent",
        "context_length", "responsibility_class", "capabilities",
    )
    local_fields = (
        "port", "engine", "model", "context_length", "max_num_seqs",
        "gpu_ids", "tool_parser", "runtime_build", "responsibility_class",
    )

    def _select(records, fields, *, include_runtime=False):
        selected = []
        for raw in records or []:
            if not isinstance(raw, dict) or not _catalog_text_matches(raw, query):
                continue
            item = {key: raw.get(key) for key in fields if key in raw}
            if include_runtime:
                config = raw.get("runtime_config") or {}
                runtime = {
                    key: config.get(key)
                    for key in (
                        "effort", "service_tier", "mode", "sandbox",
                        "tool_profile", "native_subagents", "web_search",
                    )
                    if key in config
                }
                if runtime:
                    item["runtime"] = runtime
            selected.append(item)
        return selected

    active_teams = []
    for raw in catalog.get("active_session_teams") or []:
        if not isinstance(raw, dict):
            continue
        roles = []
        for role in raw.get("roles") or []:
            if not isinstance(role, dict):
                continue
            roles.append({
                key: role.get(key)
                for key in (
                    "name", "kind", "count", "provider", "model", "port",
                    "context_length", "max_concurrent", "responsibility_class",
                )
                if key in role
            })
        active_teams.append({
            "team_id": raw.get("team_id", ""),
            "team_name": raw.get("team_name", ""),
            "state": raw.get("state", ""),
            "ports": list(raw.get("ports") or []),
            "roles": roles,
        })

    remote_presets = list(catalog.get("remote_presets") or [])
    local_presets = list(catalog.get("local_presets") or [])
    view = {
        "ok": bool(catalog.get("ok", True)),
        "running": {
            "remote": _select(
                running.get("remote"), remote_fields, include_runtime=True,
            ),
            "local": _select(running.get("local"), local_fields),
        },
        "active_session_teams": active_teams,
        "active_session_team_count": int(
            catalog.get("active_session_team_count") or 0
        ),
        "team_reference": dict(catalog.get("team_reference") or {}),
        "limits": dict(catalog.get("limits") or {}),
        "preset_counts": {
            "remote": len(remote_presets),
            "local": len(local_presets),
        },
        "secrets_included": False,
    }
    if include_presets:
        view["remote_presets"] = [
            item for item in remote_presets
            if isinstance(item, dict) and _catalog_text_matches(item, query)
        ][:50]
        view["local_presets"] = [
            item for item in local_presets
            if isinstance(item, dict) and _catalog_text_matches(item, query)
        ][:50]
        view["preset_results_bounded"] = True
    else:
        view["presets_omitted"] = True
        view["preset_instruction"] = (
            "Call fleet_team_catalog with include_presets=true and a concise "
            "query only when no running route satisfies the requested role."
        )
    return view


def build_plan(team_name: str, roles: list[dict], *, session_id: str = "",
               save_generated_presets: bool = True) -> dict:
    team_name = str(team_name or "").strip()
    if not _TEAM_RE.fullmatch(team_name):
        raise FleetTeamError("team_name must be 1-64 plain characters")
    normalized_roles = _normalize_roles(roles)
    primary_role_groups = [
        role for role in normalized_roles if role["kind"] != "auxiliary"
    ]
    mixed_outer_team = len(primary_role_groups) > 1
    if mixed_outer_team:
        for role in normalized_roles:
            if (
                role["kind"] in {"orchestrator", "planner"}
                and "mode" not in role
                and not _bool(role.get("adopt_existing"), False)
            ):
                # A declarative team with separate workers/reviewers already has
                # an outer fan-out layer.  Default its lead to one outer-managed
                # seat so the lead cannot silently multiply that fleet with a
                # second native team.  An explicitly requested mode is preserved.
                role["mode"] = "outer_managed"
    plan_id = "ftp-" + uuid.uuid4().hex[:16]
    actions, resolved, warnings = [], [], []
    adopted_remote_seats: dict[str, int] = {}
    for role in normalized_roles:
        preset_name = str(role.get("preset") or "").strip()
        if _bool(role.get("adopt_existing"), False):
            service, body = _exact_remote_adoption(role)
            used = adopted_remote_seats.get(service, 0)
            capacity = int(body.get("max_concurrent") or 1)
            if used + role["count"] > capacity:
                raise FleetTeamError(
                    f"Exact source_port {role.get('source_port')} has {capacity} "
                    "total seats, below the aggregate requested role count"
                )
            adopted_remote_seats[service] = used + role["count"]
            action = {
                "type": "adopt_remote",
                "role": role["name"], "kind": role["kind"],
                "count": role["count"], "service": service,
                "source_port": int(role["source_port"]),
                "preset": "", "expected": body,
            }
            actions.append(action)
            resolved.append({
                "name": role["name"], "kind": role["kind"],
                "count": role["count"], "source": "exact_running_remote",
                "source_port": int(role["source_port"]), "preset": "",
                "provider": body["provider"], "model": body["model"],
                "reasoning_effort": body["runtime_config"].get("effort"),
                "service_tier": body["runtime_config"].get("service_tier"),
                "sandbox": body["runtime_config"].get("sandbox"),
                "tool_profile": body["runtime_config"].get("tool_profile"),
                "context_length": int(body.get("context_length_override") or 0),
                "max_concurrent": body["max_concurrent"],
                "responsibility_class": body["responsibility_class"],
                "action": "adopt_remote",
            })
            continue
        remote_preset = _find_remote_preset(preset_name) if preset_name else None
        local_preset = None
        if preset_name and remote_preset is None and not role.get("provider"):
            local_preset = _find_local_preset(preset_name)
        if local_preset is not None:
            models = list(local_preset.get("models") or [])
            capacity = sum(int(model.get("max_num_seqs") or 1) for model in models)
            if capacity < role["count"]:
                raise FleetTeamError(
                    f"Local preset {preset_name!r} exposes {capacity} seat(s), "
                    f"below role {role['name']!r} count {role['count']}"
                )
            current = _matching_local(local_preset, role["count"])
            action = {
                "type": "adopt_local" if current else "load_local_preset",
                "role": role["name"], "kind": role["kind"],
                "count": role["count"], "preset": preset_name,
                "expected": current or {
                    "source": local_preset.get("source"),
                    "models": models,
                },
            }
            actions.append(action)
            resolved.append({
                "name": role["name"], "kind": role["kind"],
                "count": role["count"], "source": "local_preset",
                "preset": preset_name, "action": action["type"],
                "responsibility_class": (
                    models[0].get("responsibility_class", "auxiliary")
                    if len(models) == 1 else "mixed"
                ),
            })
            continue
        body, role_warnings = _remote_body(role, remote_preset)
        body = _normalized_remote_body(body)
        requested_effort = str(
            role.get("reasoning_effort") or role.get("effort") or ""
        ).strip().lower()
        if (
            requested_effort
            and body["provider"] in {"codex_sdk", "grok_build"}
            and body["runtime_config"].get("effort") != requested_effort
        ):
            raise FleetTeamError(
                f"Role {role['name']!r} requested reasoning {requested_effort!r}, "
                f"but the {body['provider']} runtime normalized it to "
                f"{body['runtime_config'].get('effort')!r}"
            )
        if requested_effort and body["provider"] not in {
            "codex_sdk", "grok_build",
        }:
            role_warnings.append(
                f"Role {role['name']} uses hosted per-assignment TQ reasoning; "
                "fleet setup does not pin a CLI runtime effort"
            )
        match = _matching_remote(body)
        if match:
            matched_service, matched_config = match
            used = adopted_remote_seats.get(matched_service, 0)
            capacity = int(matched_config.get("max_concurrent") or 1)
            if used + role["count"] > capacity:
                match = None
            else:
                adopted_remote_seats[matched_service] = used + role["count"]
        service = match[0] if match else (
            f"tq-team-{plan_id[4:12]}-{_slug(role['name'], fallback='role')}"
        )[:64]
        if not match:
            adopted_remote_seats[service] = role["count"]
        action = {
            "type": "adopt_remote" if match else "start_remote",
            "role": role["name"], "kind": role["kind"],
            "count": role["count"], "service": service,
            "preset": remote_preset["name"] if remote_preset else "",
            "expected": body,
        }
        actions.append(action)
        warnings.extend(role_warnings)
        resolved.append({
            "name": role["name"], "kind": role["kind"],
            "count": role["count"], "source": (
                "remote_preset" if remote_preset else "explicit_remote"
            ),
            "preset": remote_preset["name"] if remote_preset else "",
            "provider": body["provider"], "model": body["model"],
            "reasoning_effort": body["runtime_config"].get("effort"),
            "service_tier": body["runtime_config"].get("service_tier"),
            "sandbox": body["runtime_config"].get("sandbox"),
            "tool_profile": body["runtime_config"].get("tool_profile"),
            "context_length": int(body.get("context_length_override") or 0),
            "max_concurrent": body["max_concurrent"],
            "responsibility_class": body["responsibility_class"],
            "action": action["type"],
        })
    created_at = _now()
    snapshot = _fleet_snapshot()
    plan = {
        "schema": PLAN_SCHEMA,
        "plan_id": plan_id,
        "session_id": str(session_id or ""),
        "team_name": team_name,
        "state": "planned",
        "created_at": created_at,
        "fleet_fingerprint": _digest(snapshot),
        "roles": resolved,
        "actions": actions,
        "warnings": sorted(set(warnings)),
        "save_generated_presets": bool(save_generated_presets),
        "summary": {
            "role_groups": len(resolved),
            "seats": sum(item["count"] for item in resolved),
            "adopt": sum(action["type"].startswith("adopt_") for action in actions),
            "start": sum(action["type"] in {"start_remote", "load_local_preset"} for action in actions),
        },
    }
    _store().fleet_team_plan_save(plan)
    return plan


def _remote_preset_from_body(body: dict) -> dict:
    runtime = body.get("runtime_config") or {}
    return {
        "rm-provider": body.get("provider", ""),
        "rm-base-url": body.get("base_url", ""),
        "rm-allow-local-url": bool(body.get("allow_local_url", False)),
        "rm-port": str(body.get("port") or ""),
        "rm-max-concurrent": str(body.get("max_concurrent") or 1),
        "rm-credential": body.get("credential_name", ""),
        "rm-model": body.get("model", ""),
        "rm-model-override": "",
        "rm-responsibility": body.get("responsibility_class", "auxiliary"),
        "rm-runtime-mode": runtime.get("mode", "outer_managed"),
        "rm-runtime-sandbox": runtime.get("sandbox", "workspace_write"),
        "rm-runtime-network": bool(runtime.get("network_access", False)),
        "rm-runtime-effort": runtime.get("effort", "high"),
        "rm-runtime-service-tier": runtime.get("service_tier", "standard"),
        "rm-runtime-context": str(body.get("context_length_override") or ""),
        "rm-runtime-subagents": str(runtime.get("native_subagents") or 1),
        "rm-runtime-session": runtime.get("session_mode", "fresh"),
        "rm-runtime-max-turns": str(runtime.get("max_turns") or 32),
        "rm-runtime-timeout": str(
            runtime.get("timeout_seconds") or DEFAULT_AGENT_TURN_SECONDS
        ),
        "rm-runtime-tool-profile": runtime.get("tool_profile", "lean_code"),
        "rm-runtime-best-of": str(runtime.get("best_of_n") or 1),
        "rm-runtime-web": bool(runtime.get("web_search", True)),
        "rm-runtime-skills": bool(runtime.get("skills", True)),
        "rm-runtime-self-check": bool(runtime.get("self_check", False)),
        "rm-runtime-fleet": bool(runtime.get("fleet_delegation", False)),
        "rm-runtime-fleet-helpers": str(runtime.get("fleet_helper_cap") or 4),
    }


def _resource_fingerprint(resource: dict) -> str:
    return _digest({
        key: resource.get(key)
        for key in (
            "kind", "service", "port", "provider", "model", "engine",
            "credential_name", "base_url", "capabilities", "runtime_config",
            "context_length", "max_concurrent", "responsibility_class",
        )
    })


def _rollback(resources: list[dict]) -> list[str]:
    errors = []
    for resource in reversed(resources):
        if not resource.get("owned"):
            continue
        try:
            if resource["kind"] == "remote":
                from remote_api.services import stop_service
                stop_service(resource["service"])
            else:
                from shared.fleet_controller import unload_model
                unload_model(port=int(resource["port"]))
        except Exception as exc:  # noqa: BLE001 - best-effort rollback boundary
            errors.append(f"{resource.get('role')}: {exc}")
    return errors


def _delete_generated_presets(records: list[dict]) -> list[str]:
    from shared.system import delete_named_presets_if_unchanged
    return delete_named_presets_if_unchanged(records)


def apply_plan(plan_id: str, *, session_id: str = "") -> dict:
    if not _APPLY_LOCK.acquire(blocking=False):
        raise FleetTeamError("Another fleet team apply/release is in progress")
    created: list[dict] = []
    generated_records: list[dict] = []
    try:
        plan = _store().fleet_team_plan_get(str(plan_id or "").strip())
        if not plan:
            raise FleetTeamError("Unknown fleet team plan")
        if session_id and str(plan.get("session_id") or "") != str(session_id):
            raise FleetTeamError("Fleet team plan belongs to another session")
        if plan.get("state") != "planned":
            raise FleetTeamError(f"Plan is {plan.get('state')!r}, not planned")
        current_fingerprint = _fleet_fingerprint()
        if current_fingerprint != plan.get("fleet_fingerprint"):
            raise FleetTeamError(
                "Fleet changed after preview; create a fresh plan before applying"
            )
        resources = []
        generated = []
        for action in plan.get("actions") or []:
            role = str(action.get("role") or "")
            if action["type"] in {"adopt_remote", "start_remote"}:
                expected = dict(action.get("expected") or {})
                service = str(action.get("service") or "")
                owned = action["type"] == "start_remote"
                if owned:
                    from remote_api.services import start_service
                    request = dict(expected)
                    request["service"] = service
                    result = start_service(request)
                    port = int(result["port"])
                    # Record the owned lifecycle handle before any subsequent
                    # verification can fail. A settings mismatch must stop the
                    # just-created route rather than leaking it.
                    created.append({
                        "kind": "remote", "role": role, "owned": True,
                        "service": service, "port": port,
                    })
                else:
                    current = _remote_services().get(service)
                    if current is None:
                        raise FleetTeamError(f"Adopted service {service!r} disappeared")
                    port = int(current.get("port") or 0)
                from remote_api.services import lookup_by_port
                actual = lookup_by_port(port) or {}
                mismatch = _remote_mismatches(expected, actual)
                if mismatch:
                    raise FleetTeamError(
                        f"Applied settings for role {role!r} differ: {', '.join(mismatch)}"
                    )
                resource = {
                    "kind": "remote", "role": role, "owned": owned,
                    "service": service, "port": port,
                    "provider": actual.get("provider", ""),
                    "credential_name": actual.get("credential_name", ""),
                    "base_url": actual.get("base_url", ""),
                    "model": actual.get("model", ""),
                    "context_length": int(actual.get("context_length") or 0),
                    "max_concurrent": int(actual.get("max_concurrent") or 1),
                    "capabilities": list(actual.get("capabilities") or []),
                    "responsibility_class": normalize_model_responsibility(
                        actual.get("responsibility_class"),
                        default=_responsibility_default(actual.get("provider")),
                    ),
                    "runtime_config": dict(actual.get("runtime_config") or {}),
                }
                resource["fingerprint"] = _resource_fingerprint(resource)
                resources.append(resource)
                if owned:
                    preset_name = (
                        f"TQ Team - {plan['team_name']} - {role}"
                    )[:96]
                    preset_body = dict(expected)
                    preset_body["port"] = port
                    generated.append({
                        "name": preset_name,
                        "config": _remote_preset_from_body(preset_body),
                    })
                continue
            if action["type"] == "adopt_local":
                actual = dict(action.get("expected") or {})
                resource = {
                    "kind": "local", "role": role, "owned": False,
                    "port": int(actual.get("port") or 0),
                    "engine": actual.get("engine", ""),
                    "model": actual.get("model", ""),
                    "context_length": int(actual.get("context_length") or 0),
                    "max_concurrent": int(actual.get("max_num_seqs") or 1),
                    "responsibility_class": normalize_model_responsibility(
                        actual.get("responsibility_class")
                    ),
                }
                resource["fingerprint"] = _resource_fingerprint(resource)
                resources.append(resource)
                continue
            if action["type"] == "load_local_preset":
                from agent.agent_router import load_fleet_preset
                result = load_fleet_preset(str(action.get("preset") or ""))
                # A multi-model preset can fail after earlier members started.
                # Register every successfully started member before raising so
                # rollback cannot leak a partial local fleet.
                for item in result.get("models") or []:
                    if item.get("status") not in {"ready", "loading"}:
                        continue
                    port = int(item.get("port") or 0)
                    if not 1 <= port <= 65535:
                        continue
                    current = next(
                        (entry for entry in _fleet_snapshot()["local"] if entry["port"] == port),
                        {},
                    )
                    resource = {
                        "kind": "local", "role": role, "owned": True,
                        "port": port, "engine": current.get("engine", ""),
                        "model": current.get("model") or item.get("model", ""),
                        "context_length": int(current.get("context_length") or 0),
                        "max_concurrent": int(current.get("max_num_seqs") or 1),
                        "responsibility_class": normalize_model_responsibility(
                            current.get("responsibility_class")
                        ),
                    }
                    resource["fingerprint"] = _resource_fingerprint(resource)
                    resources.append(resource)
                    created.append(resource)
                failed_model = next(
                    (
                        item for item in (result.get("models") or [])
                        if item.get("status") not in {"ready", "loading"}
                    ),
                    None,
                )
                if not result.get("ok") or failed_model is not None:
                    raise FleetTeamError(str(
                        (failed_model or {}).get("error")
                        or result.get("error") or "Local preset load failed"
                    ))
                continue
            raise FleetTeamError(f"Unsupported plan action {action.get('type')!r}")

        if plan.get("save_generated_presets") and generated:
            from shared.system import upsert_named_presets
            generated_records = upsert_named_presets(
                "remote", generated,
                collision_suffix=plan["plan_id"][-6:],
            )

        team_id = "ftm-" + uuid.uuid4().hex[:16]
        manifest = {
            "schema": MANIFEST_SCHEMA, "team_id": team_id,
            "plan_id": plan["plan_id"], "session_id": plan.get("session_id", ""),
            "team_name": plan["team_name"], "state": "active",
            "created_at": _now(), "roles": plan.get("roles") or [],
            "resources": resources, "generated_presets": generated_records,
            "ports": sorted({int(item["port"]) for item in resources if item.get("port")}),
        }
        _store().fleet_team_manifest_save(manifest)
        _store().fleet_team_plan_set_state(plan["plan_id"], "applied")
        return {
            "ok": True, "team": manifest,
            "message": (
                f"Applied {manifest['team_name']}: {len(manifest['roles'])} role groups, "
                f"{sum(int(role['count']) for role in manifest['roles'])} seats on "
                f"ports {manifest['ports']}."
            ),
        }
    except Exception:
        if generated_records:
            try:
                _delete_generated_presets(generated_records)
            except Exception as exc:  # noqa: BLE001 - preserve original failure
                log.error("Fleet team generated-preset rollback failed: %s", exc)
        rollback_errors = _rollback(created)
        try:
            _store().fleet_team_plan_set_state(str(plan_id or "").strip(), "failed")
        except Exception:  # noqa: BLE001 - preserve the original apply error
            pass
        if rollback_errors:
            log.error("Fleet team rollback incomplete: %s", rollback_errors)
        raise
    finally:
        _APPLY_LOCK.release()


def _manifest(team_id: str = "", session_id: str = "") -> dict:
    if team_id:
        result = _store().fleet_team_manifest_get(team_id)
        if result:
            if session_id and str(result.get("session_id") or "") != str(session_id):
                raise FleetTeamError("Fleet team belongs to another session")
            return result
        raise FleetTeamError("Unknown fleet team")
    records = _store().fleet_team_manifest_list(session_id, active_only=True)
    if not records:
        raise FleetTeamError(
            "No active fleet team for this session. Use fleet_status to "
            "inspect the global loaded-endpoint inventory."
        )
    return records[0]


def _resource_current(resource: dict) -> tuple[bool, list[str]]:
    if resource.get("kind") == "remote":
        current = _remote_services().get(str(resource.get("service") or ""))
        if current is None:
            return False, ["missing"]
        expected = {
            "provider": resource.get("provider"), "model": resource.get("model"),
            "credential_name": resource.get("credential_name"),
            "base_url": resource.get("base_url"),
            "context_length_override": resource.get("context_length"),
            "capabilities": resource.get("capabilities") or [],
            "max_concurrent": resource.get("max_concurrent"),
            "responsibility_class": resource.get("responsibility_class"),
            "runtime_config": resource.get("runtime_config") or {},
        }
        return not _remote_mismatches(expected, current), _remote_mismatches(expected, current)
    current = next(
        (
            item for item in _fleet_snapshot()["local"]
            if item["port"] == int(resource.get("port") or 0)
        ),
        None,
    )
    if current is None:
        return False, ["missing"]
    mismatches = []
    for key in ("engine", "model"):
        if str(current.get(key) or "") != str(resource.get(key) or ""):
            mismatches.append(key)
    if normalize_model_responsibility(current.get("responsibility_class")) != (
        normalize_model_responsibility(resource.get("responsibility_class"))
    ):
        mismatches.append("responsibility_class")
    return not mismatches, mismatches


def team_status(team_id: str = "", *, session_id: str = "") -> dict:
    manifest = _manifest(team_id, session_id)
    resources = []
    for resource in manifest.get("resources") or []:
        ready, drift = _resource_current(resource)
        resources.append({**resource, "ready": ready, "drift": drift})
    return {
        "ok": True, "team_id": manifest["team_id"],
        "team_name": manifest["team_name"], "state": manifest.get("state"),
        "ready": bool(resources) and all(item["ready"] for item in resources),
        "ports": manifest.get("ports") or [], "roles": manifest.get("roles") or [],
        "resources": resources,
    }


def active_team_ports(session_id: str) -> list[int]:
    if not session_id:
        return []
    records = _store().fleet_team_manifest_list(session_id, active_only=True)
    ports = set()
    for record in records:
        for value in record.get("ports") or []:
            try:
                port = int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= port <= 65535:
                ports.add(port)
    return sorted(ports)


def active_team_role_ports(session_id: str) -> dict[str, list[int]]:
    """Return the active session team's exact role-to-port assignments.

    Team resources store the user-facing role-group name while the plan's
    ``roles`` records store that group's semantic kind.  Expose both keys so
    helper routing can honor an operator-approved team without depending on
    endpoint naming conventions or broad advertised capabilities.
    """
    if not session_id:
        return {}
    collected: dict[str, set[int]] = {}
    records = _store().fleet_team_manifest_list(session_id, active_only=True)
    for record in records:
        role_kinds = {
            str(role.get("name") or "").strip().lower():
                str(role.get("kind") or "").strip().lower()
            for role in (record.get("roles") or [])
            if isinstance(role, dict) and str(role.get("name") or "").strip()
        }
        for resource in record.get("resources") or []:
            if not isinstance(resource, dict):
                continue
            try:
                port = int(resource.get("port") or 0)
            except (TypeError, ValueError):
                continue
            if not 1 <= port <= 65535:
                continue
            group = str(resource.get("role") or "").strip().lower()
            keys = {group, role_kinds.get(group, "")}
            for key in keys:
                if key:
                    collected.setdefault(key, set()).add(port)
    return {
        key: sorted(ports)
        for key, ports in sorted(collected.items())
    }


def release_team(team_id: str = "", *, session_id: str = "",
                 delete_generated_presets: bool = False) -> dict:
    if not _APPLY_LOCK.acquire(blocking=False):
        raise FleetTeamError("Another fleet team apply/release is in progress")
    try:
        manifest = _manifest(team_id, session_id)
        other_active = [
            item for item in _store().fleet_team_manifest_list(active_only=True)
            if item.get("team_id") != manifest.get("team_id")
        ]
        referenced = {
            (resource.get("kind"), int(resource.get("port") or 0))
            for item in other_active for resource in (item.get("resources") or [])
        }
        released, preserved, conflicts = [], [], []
        for resource in manifest.get("resources") or []:
            label = f"{resource.get('kind')}:{resource.get('port')}"
            if not resource.get("owned"):
                preserved.append({"resource": label, "reason": "adopted"})
                continue
            if (resource.get("kind"), int(resource.get("port") or 0)) in referenced:
                preserved.append({"resource": label, "reason": "used_by_another_team"})
                continue
            current, drift = _resource_current(resource)
            if not current:
                conflicts.append({"resource": label, "drift": drift})
                continue
            try:
                if resource["kind"] == "remote":
                    from remote_api.services import stop_service
                    stop_service(str(resource.get("service") or ""))
                else:
                    from shared.fleet_controller import unload_model
                    unload_model(port=int(resource["port"]))
                released.append(label)
            except Exception as exc:  # noqa: BLE001 - continue independent resources
                conflicts.append({"resource": label, "error": str(exc)})

        deleted_presets = []
        if delete_generated_presets and manifest.get("generated_presets"):
            from shared.system import read_presets
            before = read_presets().get("remote") or {}
            deleted_presets = _delete_generated_presets(
                manifest["generated_presets"],
            )
            deleted_set = set(deleted_presets)
            for item in manifest["generated_presets"]:
                name = str(item.get("name") or "")
                if name in before and name not in deleted_set:
                    conflicts.append({"preset": name, "drift": ["modified"]})

        state = "released" if not conflicts else "release_conflict"
        manifest["state"] = state
        manifest["released_at"] = _now()
        manifest["release_result"] = {
            "released": released, "preserved": preserved,
            "conflicts": conflicts, "deleted_presets": deleted_presets,
        }
        _store().fleet_team_manifest_set_state(manifest["team_id"], state, manifest)
        return {"ok": not conflicts, "team": manifest, **manifest["release_result"]}
    finally:
        _APPLY_LOCK.release()


@register_tool(
    "fleet_team_catalog",
    "Inspect concise current routes and this session's active teams before deciding "
    "whether one clarifying question is necessary. Set include_presets=true with a "
    "short query only when a requested role has no suitable running route; separate "
    "alternative model/runtime searches with commas. Saved "
    "presets are never implicit active teams; follow team_reference for "
    "'this/current team'.",
    category="fleet", retryable=False,
)
def _fleet_team_catalog(include_presets: bool = False,
                        query: str = "") -> str:
    return _json(_team_catalog_tool_view(
        team_catalog(session_id=get_session_id()),
        include_presets=bool(include_presets),
        query=str(query or ""),
    ))


@register_tool(
    "fleet_team_plan",
    "Preview a complete team configuration without starting or stopping anything. "
    "team_name must be at most 64 plain characters. "
    "Pass small typed role groups (name, kind, count, and either a saved preset "
    "or exact provider/model). For a running route, prefer its source_port from "
    "fleet_team_catalog; source_port alone inherits its exact provider, model, and "
    "transport rather than guessing aliases. Set adopt_existing=true when the operator "
    "requires that exact already-running port; conflicting overrides are rejected and "
    "the route will never be cloned or owned by the team. Each role may set responsibility_class to "
    "qualified or auxiliary. The result echoes exact responsibility, model, "
    "reasoning, fast tier, context, tools, sandbox, concurrency, adoption, and start actions. "
    "reasoning_effort and fast_mode configure Codex/Grok CLI runtimes; hosted "
    "endpoint reasoning remains a per-assignment TQ decision. Reuse a catalog "
    "route's exact runtime settings unless the operator requested a supported override. "
    "Show this preview for a what-if request; for an explicit setup request the "
    "orchestrator may apply it in the same turn, then must report exact status.",
    category="fleet", parallel_safe=False, retryable=False,
)
def _fleet_team_plan(team_name: str, roles: list[dict],
                     save_generated_presets: bool = True) -> str:
    return _json(build_plan(
        team_name, roles, session_id=get_session_id(),
        save_generated_presets=save_generated_presets,
    ))


@register_tool(
    "fleet_team_apply",
    "Apply an exact fleet_team_plan after its preview is accepted. Rejects stale "
    "plans and setting mismatches, rolls back newly created resources on failure, "
    "and returns the exact active ports and applied model/runtime settings.",
    category="fleet", parallel_safe=False, retryable=False,
)
def _fleet_team_apply(plan_id: str) -> str:
    return _json(apply_plan(plan_id, session_id=get_session_id()))


@register_tool(
    "fleet_team_status",
    "Inspect a team created for the current session (or an explicit team_id), "
    "including exact models, reasoning and speed settings, ports, ownership, "
    "readiness, and drift. This is not the global fleet inventory; use "
    "fleet_status when no session team has been created.",
    category="fleet", retryable=False,
)
def _fleet_team_status(team_id: str = "") -> str:
    return _json(team_status(team_id, session_id=get_session_id()))


@register_tool(
    "fleet_team_release",
    "Release only routes created and still owned by the active team. Adopted, "
    "modified, or shared resources are preserved. Generated presets are retained "
    "unless delete_generated_presets is explicitly true.",
    category="fleet", parallel_safe=False, retryable=False,
)
def _fleet_team_release(team_id: str = "",
                        delete_generated_presets: bool = False) -> str:
    return _json(release_team(
        team_id, session_id=get_session_id(),
        delete_generated_presets=delete_generated_presets,
    ))
