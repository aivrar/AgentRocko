"""Remote-API service lifecycle.

Unlike llama/vllm there is no subprocess to manage — "starting" a remote
endpoint registers a fleet entry whose ``load_config`` carries the
``base_url``, ``provider``, and ``credential_name``. The bridge proxy
forwards calls to the upstream with auth injected; "stopping" just
unregisters the entry.

A virtual port is allocated from REMOTE_API_PROXY_PORT_MIN/MAX. The port
isn't bound — it's just the key the fleet registry uses and the segment
the proxy routes on (/api/remote/proxy/<port>/...).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from bridge_common import log
from remote_api import agent_runtimes
from remote_api import credentials as creds
from remote_api import lmstudio as lmstudio_api
from remote_api import models as model_catalog
from remote_api import providers as provs
from shared.capabilities import (
    MODEL_RESPONSIBILITIES,
    MODEL_RESPONSIBILITY_AUXILIARY,
    MODEL_RESPONSIBILITY_QUALIFIED,
    normalize_model_responsibility,
)
from shared.ports import REMOTE_API_PROXY_PORT_MIN, REMOTE_API_PROXY_PORT_MAX

_SVC_NAME_RE = re.compile(r"^[a-zA-Z0-9_.\-]{1,64}$")
_lock = threading.Lock()
# svc -> {port, provider, credential_name, base_url, model, max_concurrent, started_at}
_services: dict[str, dict] = {}

_STATE_VERSION = 1
_PERSISTED_ENTRY_KEYS = (
    "port", "provider", "credential_name", "base_url", "model",
    "model_type", "max_concurrent", "allow_local", "context_length",
    "context_length_override", "context_source", "capabilities",
    "runtime_config", "responsibility_class", "started_at",
)

_DEFAULT_MAX_CONCURRENT = 8
_MIN_MAX_CONCURRENT = 1
_CONTEXT_SOURCES = frozenset({
    "unknown", "provider_catalog", "user_override", "engine_allocation",
    "client_metadata",
})
_CATALOG_CAPABILITIES = frozenset({
    "chat", "code", "reasoning", "fast", "streaming", "tool_calling", "vision",
    "long_context", "web", "tools", "skills", "native_agent",
    "native_subagents", "image_generation", "image_edit",
    "image_to_video", "reference_to_video", "video_generation",
    "embeddings", "worker", "researcher", "reviewer", "planner",
    "orchestrator", "many_slots",
})
# These statuses identify the saved route itself as unusable, rather than a
# particular request as malformed or temporarily busy. Keep the list narrow:
# a 400 can be a request-shape issue, and 402/429/5xx/network failures retain
# their existing retry/failover semantics.
_DEFINITIVE_UPSTREAM_UNAVAILABLE = frozenset({401, 403, 410})


def _state_path() -> Path:
    override = os.environ.get("TQ_REMOTE_SERVICES_STATE_PATH", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[1] / ".setup_state" / "remote_services.json"


def _active_team_role_capabilities() -> dict[tuple[str, int, str, str], set[str]]:
    """Recover explicit role authority from active TQ team manifests.

    Early team manifests recorded the semantic role on the durable team
    resource but did not duplicate it into the restart-safe remote-service
    capability list.  Do not infer authority from a friendly service name.
    Instead, accept a role only when one active manifest matches the exact
    service, port, provider, and model that is being restored.
    """
    role_capabilities = {
        "orchestrator": "orchestrator",
        "planner": "planner",
        "worker": "worker",
        "coder": "worker",
        "researcher": "researcher",
        "reviewer": "reviewer",
        "verification": "worker",
    }
    try:
        from agent.agent_memory import store

        manifests = (
            store.fleet_team_manifest_list(active_only=True)
            if store is not None else []
        )
    except (AttributeError, ImportError, OSError, RuntimeError, TypeError,
            ValueError) as exc:
        log.debug("REMOTE active-team capability reconciliation unavailable: %s", exc)
        return {}

    recovered: dict[tuple[str, int, str, str], set[str]] = {}
    for manifest in list(manifests or [])[:100]:
        if not isinstance(manifest, dict):
            continue
        role_kinds = {
            str(role.get("name") or "").strip().lower():
                str(role.get("kind") or "").strip().lower()
            for role in (manifest.get("roles") or [])[:64]
            if isinstance(role, dict) and str(role.get("name") or "").strip()
        }
        for resource in (manifest.get("resources") or [])[:128]:
            if not isinstance(resource, dict) or resource.get("kind") != "remote":
                continue
            group = str(resource.get("role") or "").strip().lower()
            capability = role_capabilities.get(role_kinds.get(group, ""), "")
            if not capability:
                continue
            try:
                port = int(resource.get("port") or 0)
            except (TypeError, ValueError):
                continue
            key = (
                str(resource.get("service") or "").strip(),
                port,
                str(resource.get("provider") or "").strip(),
                str(resource.get("model") or "").strip(),
            )
            if key[0] and 1 <= port <= 65535 and key[2] and key[3]:
                recovered.setdefault(key, set()).add(capability)
    return recovered


def _persist_services() -> None:
    """Persist restart-safe virtual endpoints without credential material.

    LM Studio is deliberately excluded: its external model instance must be
    rediscovered and proved live instead of being inferred from stale bridge
    state. Native CLI and ordinary remote API endpoints are registrations only
    and can be recreated without loading a model or spending provider credit.
    """
    with _lock:
        snapshot = {
            svc: {
                key: entry[key]
                for key in _PERSISTED_ENTRY_KEYS
                if key in entry
            }
            for svc, entry in _services.items()
            if str(entry.get("provider") or "") != "lmstudio"
        }
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(
        f".tmp.{os.getpid()}.{threading.get_ident()}"
    )
    try:
        temporary.write_text(
            json.dumps(
                {"version": _STATE_VERSION, "services": snapshot},
                indent=2, sort_keys=True,
            ) + "\n",
            encoding="utf-8",
        )
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _restore_services() -> int:
    """Re-register validated virtual endpoints after a bridge restart."""
    path = _state_path()
    try:
        if path.stat().st_size > 1024 * 1024:
            raise ValueError("state exceeds 1 MiB")
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 0
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        log.warning("REMOTE persisted service state unreadable: %s", exc)
        return 0
    raw_services = document.get("services") if isinstance(document, dict) else None
    version = document.get("version") if isinstance(document, dict) else None
    if version != _STATE_VERSION or not isinstance(raw_services, dict):
        log.warning("REMOTE persisted service state has an unsupported schema")
        return 0

    team_role_capabilities = _active_team_role_capabilities()
    restored = 0
    used_ports: set[int] = set()
    for raw_svc, raw_entry in list(raw_services.items())[:100]:
        svc = str(raw_svc or "").strip()
        if not _SVC_NAME_RE.fullmatch(svc) or not isinstance(raw_entry, dict):
            continue
        provider = str(raw_entry.get("provider") or "").strip()
        provider_meta = provs.get_provider(provider)
        if not provider_meta or provider == "lmstudio":
            continue
        try:
            port = int(raw_entry.get("port") or 0)
        except (TypeError, ValueError):
            continue
        if (
            not REMOTE_API_PROXY_PORT_MIN <= port <= REMOTE_API_PROXY_PORT_MAX
            or port in used_ports
        ):
            continue
        model = str(raw_entry.get("model") or "").strip()
        model_type = str(raw_entry.get("model_type") or "llm").strip().lower()
        credential_name = str(raw_entry.get("credential_name") or "").strip()
        if not model or model_type not in {"llm", "embedding"}:
            continue
        is_agent_runtime = provider_meta.get("kind") == "agent_runtime"
        credential_missing = False
        responsibility_class = normalize_model_responsibility(
            raw_entry.get("responsibility_class"),
            default=(
                MODEL_RESPONSIBILITY_QUALIFIED
                if is_agent_runtime else MODEL_RESPONSIBILITY_AUXILIARY
            ),
        )
        if is_agent_runtime:
            status = agent_runtimes.runtime_status(provider, live=False)
            if (
                not status.get("installed")
                or not status.get("auth_present")
                or not status.get("execution_ready", True)
            ):
                continue
            base_url = f"agent-runtime://{provider}"
            allow_local = False
        else:
            saved_credential = (
                creds.get_credential(provider, credential_name)
                if credential_name else None
            )
            if provider_meta.get("requires_key") and saved_credential is None:
                continue
            # Generic OpenAI-compatible endpoints may legitimately omit a
            # key, but an explicit saved-key reference is a different
            # contract. If that referenced secret is absent after restart,
            # retain the operator's registration for inspection while
            # excluding it from automatic routing until it is requalified.
            credential_missing = bool(
                credential_name and saved_credential is None
            )
            base_url = str(raw_entry.get("base_url") or "").strip().rstrip("/")
            allow_local = bool(raw_entry.get("allow_local", False))
            ok, _reason = provs.validate_remote_url(
                base_url, allow_local=allow_local,
            )
            if not ok:
                continue
        max_concurrent = _coerce_max_concurrent(
            raw_entry.get("max_concurrent"),
        )
        context_length = _coerce_context_length(
            raw_entry.get("context_length"),
        )
        context_length_override = _coerce_context_length(
            raw_entry.get("context_length_override"),
        )
        context_source = _coerce_context_source(
            raw_entry.get("context_source"),
        )
        runtime_config = dict(raw_entry.get("runtime_config") or {})
        model_meta: dict = {}
        if is_agent_runtime:
            if context_length_override:
                context_length = context_length_override
                context_source = "user_override"
            elif not context_length:
                # Old registrations can predate native runtime discovery and
                # therefore restore with an unusable zero context window.
                # Discover only that missing value: refreshing every valid
                # endpoint at bridge startup would turn a cheap restart into
                # an avoidable sequence of CLI catalog probes.
                try:
                    discovered_meta = agent_runtimes.model_metadata(provider, model)
                    model_meta = (
                        dict(discovered_meta)
                        if isinstance(discovered_meta, dict) else {}
                    )
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    log.warning(
                        "REMOTE native metadata refresh failed svc=%s provider=%s: %s",
                        svc, provider, exc,
                    )
                catalog_context = _coerce_context_length(
                    model_meta.get("context_length")
                )
                if catalog_context:
                    context_length = catalog_context
                    context_source = "provider_catalog"
            capability_input = (
                list(raw_entry.get("capabilities") or [])
                + list(provider_meta.get("capabilities") or [])
                + list(model_meta.get("capabilities") or [])
            )
        else:
            compatibility = model_catalog.compatibility_catalog_hints(
                base_url, model,
            )
            compatibility_context = _coerce_context_length(
                compatibility.get("context_length")
            )
            if (
                compatibility_context
                and not context_length_override
                and context_source != "user_override"
            ):
                context_length = compatibility_context
                context_source = "provider_catalog"
            capability_input = (
                list(raw_entry.get("capabilities") or [])
                + list(compatibility.get("capabilities") or [])
            )
        capability_input += sorted(team_role_capabilities.get(
            (svc, port, provider, model), set(),
        ))
        capabilities = _remote_capabilities(
            capability_input, model, context_length, max_concurrent,
            model_type,
        )
        if is_agent_runtime:
            if "native_agent" not in capabilities:
                capabilities.append("native_agent")
                capabilities.sort()
            capabilities = agent_runtimes.effective_runtime_capabilities(
                provider, capabilities, runtime_config,
            )
        try:
            started_at = float(raw_entry.get("started_at") or time.time())
        except (TypeError, ValueError):
            started_at = time.time()
        entry = {
            "port": port,
            "provider": provider,
            "credential_name": credential_name,
            "base_url": base_url,
            "model": model,
            "model_type": model_type,
            "max_concurrent": max_concurrent,
            "allow_local": allow_local,
            "context_length": context_length,
            "context_length_override": context_length_override,
            "context_source": context_source,
            "capabilities": capabilities,
            "runtime_config": runtime_config,
            "responsibility_class": responsibility_class,
            "lmstudio": {},
            "started_at": started_at,
            "availability": "unavailable" if credential_missing else "ready",
            "availability_reason": (
                "saved_credential_missing" if credential_missing else ""
            ),
            "availability_updated_at": time.time() if credential_missing else None,
        }
        with _lock:
            if svc in _services:
                continue
            _services[svc] = entry
        used_ports.add(port)
        if model_type != "embedding":
            _fleet_register(
                svc, port, provider, credential_name, base_url, model,
                max_concurrent, allow_local,
                context_length=context_length,
                context_length_override=entry["context_length_override"],
                context_source=entry["context_source"],
                capabilities=capabilities,
                runtime_config=runtime_config,
                responsibility_class=responsibility_class,
                model_type=model_type,
            )
            _evict_agent_semaphore(port)
            if credential_missing:
                _fleet_update_remote_availability(port, "unavailable")
        if is_agent_runtime:
            agent_runtimes.configure_service(port, max_concurrent)
        restored += 1
    return restored


def _coerce_max_concurrent(value, default: int = _DEFAULT_MAX_CONCURRENT) -> int:
    """Validate concurrency without imposing a workstation-era ceiling."""
    if value is None or value == "":
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(_MIN_MAX_CONCURRENT, n)


def _coerce_context_length(value) -> int:
    """Validate a context window without imposing a product-era ceiling."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, n)


def _coerce_context_source(value, default: str = "unknown") -> str:
    source = str(value or "").strip().lower()
    return source if source in _CONTEXT_SOURCES else default


def _fleet_update_remote_availability(port: int, availability: str) -> None:
    """Reflect a definitive remote-route outcome in automatic routing.

    The persisted service registration remains intact. This only changes the
    in-memory fleet state used by automatic selection; a direct retry through
    the same virtual port can prove the route healthy again.
    """
    try:
        from agent.agent_router import fleet
        fleet.update_status(
            int(port), "ready" if availability == "ready" else "error",
        )
    except (ImportError, AttributeError, OSError, RuntimeError, TypeError,
            ValueError) as exc:
        log.debug("REMOTE availability fleet update failed port=%s: %s", port, exc)


def record_upstream_result(port: int, status: int) -> bool:
    """Record an outcome that is conclusive about one remote route.

    A saved remote service is an operator configuration, not a disposable
    process. When the upstream explicitly rejects its credentials/permission
    or says the endpoint is gone, mark it unavailable for automatic routing
    without unregistering it. Only a later 2xx/3xx response clears that
    state. All other status codes are request- or capacity-scoped and leave
    the route's availability unchanged.

    Returns ``True`` only when the route's effective availability changed.
    """
    try:
        port = int(port)
        status = int(status)
    except (TypeError, ValueError):
        return False
    if 200 <= status < 400:
        availability = "ready"
        reason = ""
    elif status in _DEFINITIVE_UPSTREAM_UNAVAILABLE:
        availability = "unavailable"
        reason = f"upstream_http_{status}"
    else:
        return False

    model_type = "llm"
    with _lock:
        entry = None
        for candidate in _services.values():
            try:
                candidate_port = int(candidate.get("port") or 0)
            except (TypeError, ValueError):
                # A corrupt unrelated persisted record must not prevent a
                # healthy route from reporting its own definitive outcome.
                continue
            if candidate_port == port:
                entry = candidate
                break
        if entry is None:
            return False
        previous = str(entry.get("availability") or "ready")
        previous_reason = str(entry.get("availability_reason") or "")
        if previous == availability and previous_reason == reason:
            return False
        entry["availability"] = availability
        entry["availability_reason"] = reason
        entry["availability_updated_at"] = time.time()
        model_type = str(entry.get("model_type") or "llm")

    if model_type != "embedding":
        _fleet_update_remote_availability(port, availability)
    log.info(
        "REMOTE route availability port=%d state=%s reason=%s",
        port, availability, reason or "upstream_success",
    )
    return True


def _remote_capabilities(value, model: str, context_length: int,
                         max_concurrent: int,
                         model_type: str = "llm") -> list[str]:
    """Allowlist catalog capabilities and add local routing properties."""
    if model_type == "embedding":
        return ["embeddings"]
    caps = {"chat"}
    if isinstance(value, (list, tuple, set)):
        caps.update(
            str(item or "").strip().lower()
            for item in value
            if str(item or "").strip().lower() in _CATALOG_CAPABILITIES
        )

    lowered = str(model or "").lower()
    if any(token in lowered for token in (
        "coder", "codestral", "devstral", "deepseek", "qwen",
        "gpt", "claude", "gemini",
    )):
        caps.add("code")
    if context_length >= 32768:
        caps.add("long_context")
    if max_concurrent >= 4:
        caps.add("worker")
    if max_concurrent >= 8:
        caps.add("many_slots")
    return sorted(caps)


_BRIDGE_PROXY_PORT_RE = re.compile(r"/api/remote/proxy/(\d+)")


def capacity_for_proxy_url(base_url: str) -> int | None:
    """Resolve ``http://localhost:<bridge>/api/remote/proxy/<vport>`` to
    the registered endpoint's ``max_concurrent``.

    Called from ``agent_model._probe_port_capacity`` so the per-endpoint
    concurrency cap configured at load time flows into the agent's
    request semaphore on first chat call. Returns None if the URL doesn't
    match the proxy pattern, the port isn't registered, or no
    ``max_concurrent`` was stored.
    """
    if not base_url:
        return None
    m = _BRIDGE_PROXY_PORT_RE.search(base_url)
    if not m:
        return None
    try:
        port = int(m.group(1))
    except (TypeError, ValueError):
        return None
    entry = lookup_by_port(port)
    if not entry:
        return None
    return _coerce_max_concurrent(entry.get("max_concurrent"))


def _allocate_port(requested: int | None) -> int:
    """Pick a free virtual port. If a specific port is requested AND it
    fits in the range AND it isn't already used, return it; otherwise
    scan the range for the first free slot."""
    used = set()
    with _lock:
        for entry in _services.values():
            used.add(int(entry["port"]))
    try:
        from agent.agent_router import fleet
        for ep in fleet.list_active():
            p = getattr(ep, "port", None)
            if p is not None:
                used.add(int(p))
    except Exception:  # noqa: BLE001 — fleet may be unavailable in tests
        pass
    if requested is not None:
        try:
            r = int(requested)
        except (TypeError, ValueError):
            r = -1
        if REMOTE_API_PROXY_PORT_MIN <= r <= REMOTE_API_PROXY_PORT_MAX and r not in used:
            return r
    for p in range(REMOTE_API_PROXY_PORT_MIN, REMOTE_API_PROXY_PORT_MAX + 1):
        if p not in used:
            return p
    raise RuntimeError(
        f"No free remote-API port in [{REMOTE_API_PROXY_PORT_MIN}, "
        f"{REMOTE_API_PROXY_PORT_MAX}]"
    )


def _allocate_service_port(service: str, requested: int | None) -> int:
    """Keep a service on its own virtual port when reloading its metadata.

    ``handle_start`` replaces an existing service entry, but the ordinary port
    allocator quite correctly sees that entry (and its fleet registration) as
    busy.  Without this ownership-aware fast path, saving an edited endpoint
    silently moves it to another port even when the UI/API submits the same
    port.  Only the exact service that already owns the requested port may
    reuse it; every other case still goes through the normal collision checks.
    """
    try:
        port = int(requested) if requested is not None else 0
    except (TypeError, ValueError):
        port = 0
    with _lock:
        existing = _services.get(str(service or ""))
        existing_port = int((existing or {}).get("port") or 0)
    if (
        existing_port
        and port == existing_port
        and REMOTE_API_PROXY_PORT_MIN <= port <= REMOTE_API_PROXY_PORT_MAX
    ):
        return port
    return _allocate_port(requested)


def _safe_base_url(base_url: str | None, provider: str) -> str:
    if base_url and str(base_url).strip():
        return str(base_url).strip().rstrip("/")
    p = provs.get_provider(provider) or {}
    return str(p.get("default_base_url") or "").rstrip("/")


def _fleet_register(svc: str, port: int, provider: str, credential_name: str,
                    base_url: str, model: str, max_concurrent: int,
                    allow_local: bool = False, *, context_length: int = 0,
                    context_length_override: int = 0,
                    context_source: str = "unknown",
                     capabilities=None, runtime_config=None,
                     lmstudio_config=None, model_type: str = "llm",
                     responsibility_class: str = MODEL_RESPONSIBILITY_AUXILIARY) -> None:
    """Best-effort fleet register. Failures are logged — the service still
    exists in our local table so the proxy can route, but it won't appear
    in /api/fleet/list (the chat UI's source of truth for picker rows)."""
    try:
        from agent.agent_router import fleet
        lmstudio_config = dict(lmstudio_config or {})
        gpu_ids = [
            int(value) for value in (lmstudio_config.get("gpu_ids") or [])
            if isinstance(value, int) or str(value).isdigit()
        ]
        fleet.register(
            port=port,
            engine="remote",
            model_name=model or f"{provider}:unknown",
            status="ready",
            gpu_id=gpu_ids[0] if gpu_ids else 0,
            gpu_ids=gpu_ids,
            vram_mb=0,
            context_length=context_length,
            capabilities=capabilities or ["chat"],
            tool_parser="",
            uses_jinja=False,
            engine_binary="remote",
            kv_cache_dtype="",
            load_config={
                "engine": "remote",
                "provider": provider,
                "credential_name": credential_name,
                "base_url": base_url,
                "model": model,
                "model_type": model_type,
                "port": port,
                "service": svc,
                "max_concurrent": max_concurrent,
                "allow_local": bool(allow_local),
                "context_length": context_length,
                "context_length_override": context_length_override,
                "context_source": _coerce_context_source(context_source),
                "capabilities": list(capabilities or ["chat"]),
                "runtime_config": dict(runtime_config or {}),
                "responsibility_class": normalize_model_responsibility(
                    responsibility_class,
                ),
                "lmstudio": lmstudio_config,
            },
        )
    except Exception as e:
        log.warning("REMOTE fleet register failed svc=%s: %s", svc, e)


def _evict_agent_semaphore(port: int) -> None:
    """Drop the cached ModelClient semaphore for this endpoint so a
    Reload with a new ``max_concurrent`` takes effect on the next chat
    call. No-op when the agent module isn't importable (tests, partial
    boot)."""
    try:
        from agent.agent_router import _endpoint_base_url
        from agent.agent_model import reset_port_semaphore_for
        url = _endpoint_base_url(port, "remote")
        reset_port_semaphore_for(url)
    except Exception as e:
        log.debug("REMOTE evict agent semaphore failed: %s", e)


def _fleet_unregister(port: int, reason: str = "user") -> None:
    try:
        from agent.agent_router import fleet
        if fleet.get(port) is not None:
            fleet.unregister(port, reason=reason)
    except Exception as e:
        log.warning("REMOTE fleet unregister failed port=%s: %s", port, e)


def lookup_by_port(port: int) -> dict | None:
    """Used by the proxy to resolve port -> {provider, credential_name,
    base_url, max_concurrent} on every forwarded request."""
    with _lock:
        for entry in _services.values():
            if int(entry["port"]) == int(port):
                return dict(entry)
    # Fall back to the fleet registry. The local _services table is
    # in-memory and won't survive a bridge restart, but fleet entries
    # registered through this module ship the same fields in load_config.
    try:
        from agent.agent_router import fleet
        ep = fleet.get(int(port))
        if ep is None:
            return None
        cfg = getattr(ep, "load_config", None) or {}
        if cfg.get("engine") != "remote":
            return None
        return {
            "port": int(port),
            "provider": cfg.get("provider", ""),
            "credential_name": cfg.get("credential_name", ""),
            "base_url": cfg.get("base_url", ""),
            "model": cfg.get("model", ""),
            "model_type": cfg.get("model_type", "llm"),
            "max_concurrent": _coerce_max_concurrent(cfg.get("max_concurrent")),
            "allow_local": bool(cfg.get("allow_local", False)),
            "context_length": _coerce_context_length(
                cfg.get("context_length") or getattr(ep, "context_length", 0)
            ),
            "context_length_override": _coerce_context_length(
                cfg.get("context_length_override")
            ),
            "context_source": _coerce_context_source(cfg.get("context_source")),
            "capabilities": list(
                cfg.get("capabilities") or getattr(ep, "capabilities", []) or []
            ),
            "runtime_config": dict(cfg.get("runtime_config") or {}),
            "responsibility_class": normalize_model_responsibility(
                cfg.get("responsibility_class"),
            ),
            "lmstudio": dict(cfg.get("lmstudio") or {}),
        }
    except Exception:
        return None


def embedding_fingerprint_for_entry(entry: dict) -> tuple[str, dict]:
    """Return the stable embedding-space fingerprint for one endpoint.

    Virtual ports and LM Studio instance identifiers are intentionally not
    part of the identity: both can change when an otherwise identical model
    is reloaded.  The provider, normalized upstream root, and stable model key
    *are* part of it, so repointing a port or model alias cannot silently mix
    vectors from unrelated spaces.  TQ normalizes every remote vector to unit
    length before persistence, hence that post-processing contract is pinned
    too.
    """
    if not isinstance(entry, dict):
        raise ValueError("embedding endpoint entry must be an object")
    model_type = str(entry.get("model_type") or "llm").strip().lower()
    if model_type not in {"embedding", "embeddings"}:
        raise ValueError("endpoint is not embedding-only")
    provider = str(entry.get("provider") or "").strip().lower()
    base_url = str(entry.get("base_url") or "").strip().rstrip("/")
    lmstudio = entry.get("lmstudio")
    if not isinstance(lmstudio, dict):
        lmstudio = {}
    model = str(
        lmstudio.get("model_key") or entry.get("model") or ""
    ).strip()
    if not provider or not base_url or not model:
        raise ValueError("embedding endpoint identity is incomplete")
    descriptor = {
        "backend": "remote-openai-v1",
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "normalization": "l2",
        "version": 1,
    }
    canonical = json.dumps(
        descriptor, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest(), descriptor


def embedding_endpoint_descriptor(port: int) -> dict | None:
    """Describe a loaded embedding endpoint without exposing credentials."""
    entry = lookup_by_port(port)
    if not entry:
        return None
    try:
        fingerprint, descriptor = embedding_fingerprint_for_entry(entry)
    except (TypeError, ValueError):
        return None
    return {
        "port": int(port),
        "fingerprint": fingerprint,
        **descriptor,
    }


def list_embedding_endpoints() -> list[dict]:
    """Return the loaded embedding-only endpoints available for recall."""
    with _lock:
        entries = [dict(entry) for entry in _services.values()]
    out = []
    for entry in entries:
        try:
            fingerprint, descriptor = embedding_fingerprint_for_entry(entry)
        except (TypeError, ValueError):
            continue
        out.append({
            "port": int(entry["port"]),
            "fingerprint": fingerprint,
            "max_concurrent": _coerce_max_concurrent(
                entry.get("max_concurrent"),
            ),
            **descriptor,
        })
    return sorted(out, key=lambda item: (item["provider"], item["model"], item["port"]))


# -- HTTP handlers --

def handle_start(handler, path, qs, body=None):
    """POST /api/remote/start

    Body:
      {
        "service":         "inst-1",          # required; UI uses the tab id
        "provider":        "openrouter",      # required; one of /api/remote/providers
        "credential_name": "main",            # optional for providers where
                                              # requires_key is false
        "base_url":        "https://...",     # optional; defaults from provider
        "model":           "openai/gpt-4o",   # required; the model id forwarded
        "port":            9100,              # optional; auto-allocated otherwise
        "context_length":  128000,            # optional provider metadata
        "context_length_override": 0,         # optional explicit user override
        "context_source": "provider_catalog",
        "capabilities":    ["chat", "vision", "tool_calling"]
        "responsibility_class": "auxiliary" | "qualified"
      }
    """
    body = body or {}
    svc = str(body.get("service") or "").strip()
    provider = str(body.get("provider") or "").strip()
    credential_name = str(body.get("credential_name") or "").strip()
    base_url = body.get("base_url")
    model = str(body.get("model") or "").strip()
    model_type = str(body.get("model_type") or "llm").strip().lower()
    if model_type in {"embeddings", "text_embedding", "text-embedding"}:
        model_type = "embedding"
    requested_port = body.get("port")
    max_concurrent = _coerce_max_concurrent(body.get("max_concurrent"))
    context_length = _coerce_context_length(body.get("context_length"))
    context_length_override = _coerce_context_length(
        body.get("context_length_override")
    )
    context_source = _coerce_context_source(
        body.get("context_source"),
        "client_metadata" if context_length else "unknown",
    )
    if context_length_override:
        context_length = context_length_override
        context_source = "user_override"
    if model_type not in {"llm", "embedding"}:
        handler._json({"error": "model_type must be 'llm' or 'embedding'"}, 400)
        return
    capabilities = _remote_capabilities(
        body.get("capabilities"), model, context_length, max_concurrent,
        model_type,
    )

    if not svc or not _SVC_NAME_RE.match(svc):
        handler._json({"error": "Invalid or missing 'service'"}, 400)
        return
    p = provs.get_provider(provider)
    if not p:
        handler._json({"error": f"Unknown provider: {provider!r}"}, 400)
        return
    is_agent_runtime = p.get("kind") == "agent_runtime"
    is_lmstudio = p.get("kind") == "lmstudio"
    raw_responsibility = body.get("responsibility_class")
    if raw_responsibility not in (None, "") and str(
        raw_responsibility
    ).strip().lower() not in MODEL_RESPONSIBILITIES:
        handler._json({
            "error": "responsibility_class must be 'auxiliary' or 'qualified'",
        }, 400)
        return
    responsibility_class = normalize_model_responsibility(
        raw_responsibility,
        default=(
            MODEL_RESPONSIBILITY_QUALIFIED
            if is_agent_runtime else MODEL_RESPONSIBILITY_AUXILIARY
        ),
    )
    model_meta: dict = {}
    if is_agent_runtime:
        model_meta = agent_runtimes.model_metadata(provider, model)
        catalog_context = _coerce_context_length(model_meta.get("context_length"))
        if context_length_override:
            context_length = context_length_override
            context_source = "user_override"
        elif catalog_context:
            # Native model capability is authoritative. Legacy clients used
            # to submit 32K/64K working budgets in context_length; those must
            # not keep capping a model whose runtime now reports more.
            context_length = catalog_context
            context_source = "provider_catalog"
        runtime_config = agent_runtimes.runtime_config_for_model(
            provider, model, body.get("runtime_config"), model_meta,
        )
        if not agent_runtimes.service_tier_supported(
            provider, model,
            str(runtime_config.get("service_tier") or "standard"),
            model_meta,
        ):
            handler._json({
                "error": (
                    f"Model {model!r} does not support service tier "
                    f"{runtime_config.get('service_tier')!r}"
                ),
            }, 400)
            return
    else:
        reasoning_metadata = model_catalog.normalize_reasoning_metadata(
            body.get("reasoning_metadata")
        )
        runtime_config = (
            {"reasoning_metadata": reasoning_metadata}
            if reasoning_metadata else {}
        )
    if is_agent_runtime and (
        runtime_config.get("mode") == "native_team"
        or int(runtime_config.get("best_of_n") or 1) > 1
    ):
        # One outer orchestrator owns the bounded native team.  This prevents
        # TQ workers × native subagents (and Grok best-of-N) from multiplying.
        max_concurrent = 1
    if is_agent_runtime:
        provider_caps = list(p.get("capabilities") or [])
        capabilities = _remote_capabilities(
            list(body.get("capabilities") or []) + provider_caps
            + list(model_meta.get("capabilities") or []),
            model, context_length, max_concurrent,
        )
        if "native_agent" not in capabilities:
            capabilities.append("native_agent")
            capabilities.sort()
        capabilities = agent_runtimes.effective_runtime_capabilities(
            provider, capabilities, runtime_config,
        )
    if p["requires_key"] and not credential_name:
        handler._json({
            "error": f"Provider {provider!r} requires a saved credential",
        }, 400)
        return
    if credential_name and not is_agent_runtime:
        err = creds.validate_pair(provider, credential_name)
        if err:
            handler._json({"error": err}, 400)
            return
        if creds.get_credential(provider, credential_name) is None:
            handler._json({
                "error": (
                    f"No saved credential {credential_name!r} for "
                    f"provider {provider!r}"
                ),
            }, 404)
            return
    if not model:
        handler._json({"error": "Missing 'model'"}, 400)
        return

    if is_agent_runtime:
        status = agent_runtimes.runtime_status(provider, live=False)
        if not status.get("installed"):
            handler._json({
                "error": f"{p['display_name']} is not installed in TQ runtime state",
            }, 503)
            return
        if not status.get("auth_present"):
            handler._json({
                "error": f"{p['display_name']} is not signed in; import the existing session",
            }, 401)
            return
        if not status.get("execution_ready", True):
            handler._json({
                "error": status.get("error") or (
                    f"{p['display_name']} runtime dependencies are incomplete"
                ),
            }, 503)
            return
        safe_base = f"agent-runtime://{provider}"
        allow_local = False
    else:
        try:
            safe_base = (
                lmstudio_api.normalize_base_url(base_url)
                if is_lmstudio else _safe_base_url(base_url, provider)
            )
        except lmstudio_api.LMStudioError as exc:
            handler._json({"error": str(exc)}, exc.status)
            return
        if not safe_base:
            handler._json({"error": "Missing base_url"}, 400)
            return

        # RAS-01: SSRF-validate the operator-supplied base_url before it becomes a
        # credential-bearing proxy target. Loopback (local Ollama) requires an
        # explicit allow_local_url opt-in.
        # Selecting the dedicated LM Studio provider is itself the explicit
        # localhost opt-in.  Other providers retain the manual safety toggle.
        allow_local = bool(body.get("allow_local_url")) or is_lmstudio
        ok, reason = provs.validate_remote_url(safe_base, allow_local=allow_local)
        if not ok:
            handler._json({"error": f"Rejected base_url: {reason}"}, 400)
            return

        # Keep exact, provider-scoped compatibility qualifications
        # authoritative at the service boundary too. A stale browser tab or
        # persisted route must not erase a newly qualified context/tool/role
        # contract when the endpoint is reloaded or the bridge restarts.
        compatibility = model_catalog.compatibility_catalog_hints(
            safe_base, model,
        )
        compatibility_context = _coerce_context_length(
            compatibility.get("context_length")
        )
        if (
            compatibility_context
            and not context_length_override
            and context_source != "user_override"
        ):
            context_length = compatibility_context
            context_source = "provider_catalog"
        if compatibility.get("capabilities"):
            capabilities = _remote_capabilities(
                list(capabilities)
                + list(compatibility.get("capabilities") or []),
                model, context_length, max_concurrent, model_type,
            )
        # Minimal OpenAI-compatible model catalogs may omit reasoning details.
        # Preserve richer client/catalog metadata when it exists, but fill an
        # absent contract from the same exact-host/model compatibility record
        # already trusted for context and capabilities.  This keeps reloads
        # from silently dropping effort controls when an older UI is open.
        if "reasoning_metadata" not in runtime_config:
            compatibility_reasoning = (
                model_catalog.normalize_reasoning_metadata(
                    compatibility.get("reasoning")
                )
            )
            if compatibility_reasoning:
                runtime_config["reasoning_metadata"] = compatibility_reasoning

    try:
        port = _allocate_service_port(svc, requested_port)
    except RuntimeError as e:
        handler._json({"error": str(e)}, 503)
        return

    lmstudio_config: dict = {}
    if is_lmstudio:
        mode = str(body.get("lmstudio_mode") or "load_new").strip().lower()
        token = (
            creds.get_credential(provider, credential_name)
            if credential_name else None
        )
        try:
            if mode == "attach":
                instance_id = str(body.get("lmstudio_instance_id") or "").strip()
                managed = lmstudio_api.attach_instance(
                    safe_base, model, instance_id, token,
                )
            elif mode == "load_new":
                instance_id = str(body.get("lmstudio_instance_id") or "").strip()
                if not instance_id:
                    instance_id = lmstudio_api.make_instance_identifier(model, port)
                managed = lmstudio_api.load_instance(
                    safe_base,
                    model,
                    instance_id,
                    body.get("lmstudio_config"),
                    token,
                    model_type,
                )
            else:
                handler._json({
                    "error": "lmstudio_mode must be 'load_new' or 'attach'",
                }, 400)
                return
        except lmstudio_api.LMStudioError as exc:
            handler._json({"error": str(exc)}, exc.status)
            return

        model_key = str(managed.get("model_key") or model)
        model_type = str(managed.get("model_type") or model_type or "llm")
        model = str(managed.get("instance_id") or "").strip()
        applied_load_config = dict(managed.get("load_config") or {})
        if mode == "load_new":
            context_length = _coerce_context_length(
                applied_load_config.get("context_length") or context_length,
            )
            if model_type == "llm":
                max_concurrent = _coerce_max_concurrent(
                    applied_load_config.get("parallel"), 1,
                )
        context_length_override = 0
        context_source = "engine_allocation"
        capabilities = _remote_capabilities(
            body.get("capabilities"), model_key, context_length, max_concurrent,
            model_type,
        )
        lmstudio_config = {
            "mode": mode,
            "owned": bool(managed.get("owned")),
            "instance_id": model,
            "model_key": model_key,
            "model_type": model_type,
            "load_config": applied_load_config,
            "gpu_ids": list(managed.get("gpu_ids") or []),
            "elapsed_ms": int(managed.get("elapsed_ms") or 0),
        }

    with _lock:
        # Replace any existing entry for this svc — UI restart shouldn't leak.
        prev = _services.get(svc)
        if prev:
            try:
                _fleet_unregister(int(prev["port"]), reason="reload")
                agent_runtimes.remove_service(int(prev["port"]))
            except Exception:
                pass
        entry = {
            "port": int(port),
            "provider": provider,
            "credential_name": credential_name,
            "base_url": safe_base,
            "model": model,
            "model_type": model_type,
            "max_concurrent": max_concurrent,
            "allow_local": allow_local,
            "context_length": context_length,
            "context_length_override": context_length_override,
            "context_source": context_source,
            "capabilities": capabilities,
            "runtime_config": runtime_config,
            "responsibility_class": responsibility_class,
            "lmstudio": lmstudio_config,
            "started_at": time.time(),
        }
        _services[svc] = entry
    _persist_services()
    # Embedding-only endpoints are available through the remote proxy but are
    # not chat workers.  Keeping them out of the agent fleet prevents a model
    # picker or orchestrator from accidentally routing a chat turn to
    # ``/v1/embeddings``.
    if model_type != "embedding":
        _fleet_register(svc, port, provider, credential_name, safe_base, model,
                        max_concurrent, allow_local,
                        context_length=context_length,
                        context_length_override=context_length_override,
                        context_source=context_source,
                        capabilities=capabilities,
                        runtime_config=runtime_config,
                        responsibility_class=responsibility_class,
                        lmstudio_config=lmstudio_config,
                        model_type=model_type)
    if is_agent_runtime:
        agent_runtimes.configure_service(port, max_concurrent)
    # Evict any stale ModelClient semaphore for this endpoint so the new
    # max_concurrent is applied on the next chat. The semaphore is keyed
    # on the bridge-proxy URL, which is reconstructible from (port,
    # engine="remote").
    if model_type != "embedding":
        _evict_agent_semaphore(port)
    log.info("REMOTE START svc=%s port=%d provider=%s model=%s max_concurrent=%d",
             svc, port, provider, model, max_concurrent)
    handler._json({"ok": True, "port": port, "status": "ready",
                   "max_concurrent": max_concurrent,
                   "context_length": context_length,
                   "context_length_override": context_length_override,
                   "context_source": context_source,
                   "capabilities": capabilities,
                   "runtime_config": runtime_config,
                   "responsibility_class": responsibility_class,
                   "model": model,
                   "model_type": model_type,
                   "lmstudio": lmstudio_config})


def handle_stop(handler, path, qs, body=None):
    body = body or {}
    svc = str(body.get("service") or "").strip()
    if not svc or not _SVC_NAME_RE.match(svc):
        handler._json({"error": "Invalid or missing 'service'"}, 400)
        return
    with _lock:
        entry = _services.get(svc)
    if not entry:
        handler._json({"error": f"Unknown service: {svc!r}"}, 404)
        return
    lmstudio_config = dict(entry.get("lmstudio") or {})
    unloaded = False
    if entry.get("provider") == "lmstudio" and lmstudio_config.get("owned"):
        nickname = str(entry.get("credential_name") or "").strip()
        token = creds.get_credential("lmstudio", nickname) if nickname else None
        try:
            lmstudio_api.unload_instance(
                entry.get("base_url"),
                str(lmstudio_config.get("instance_id") or entry.get("model") or ""),
                token,
            )
            unloaded = True
        except lmstudio_api.LMStudioError as exc:
            # Keep the fleet/service entry intact so the operator can retry;
            # reporting success here would leave a live model orphaned.
            handler._json({"error": str(exc)}, exc.status)
            return
    with _lock:
        if _services.get(svc) is entry:
            _services.pop(svc, None)
    _persist_services()
    _fleet_unregister(int(entry["port"]), reason="user")
    # Drop the cached agent-side semaphore too so a subsequent load on
    # the same port (after pool churn) gets a fresh capacity probe.
    _evict_agent_semaphore(int(entry["port"]))
    agent_runtimes.remove_service(int(entry["port"]))
    log.info("REMOTE STOP svc=%s port=%d", svc, entry["port"])
    handler._json({
        "ok": True,
        "lmstudio_unloaded": unloaded,
        "lmstudio_detached": bool(
            entry.get("provider") == "lmstudio" and not unloaded
        ),
    })


def handle_status(handler, path, qs):
    """GET /api/remote/status — same shape as /api/llama/status."""
    out = {}
    with _lock:
        for svc, entry in _services.items():
            out[svc] = {
                "status": "running",
                # Registration and availability are deliberately separate:
                # the route remains configured even when automatic routing
                # temporarily excludes a definitive upstream failure.
                "availability": str(entry.get("availability") or "ready"),
                "availability_reason": str(entry.get("availability_reason") or ""),
                "availability_updated_at": entry.get("availability_updated_at"),
                "port": int(entry["port"]),
                "_port": int(entry["port"]),
                "provider": entry["provider"],
                "model": entry["model"],
                "model_type": entry.get("model_type", "llm"),
                "credential_name": entry["credential_name"],
                "base_url": entry.get("base_url", ""),
                "allow_local": bool(entry.get("allow_local", False)),
                "max_concurrent": int(entry.get("max_concurrent", _DEFAULT_MAX_CONCURRENT)),
                "context_length": int(entry.get("context_length", 0)),
                "context_length_override": int(entry.get("context_length_override", 0)),
                "context_source": _coerce_context_source(entry.get("context_source")),
                "capabilities": list(entry.get("capabilities") or ["chat"]),
                "runtime_config": dict(entry.get("runtime_config") or {}),
                "responsibility_class": normalize_model_responsibility(
                    entry.get("responsibility_class"),
                    default=(
                        MODEL_RESPONSIBILITY_QUALIFIED
                        if provs.get_provider(entry.get("provider", "") or {}).get("kind") == "agent_runtime"
                        else MODEL_RESPONSIBILITY_AUXILIARY
                    ),
                ),
                "lmstudio": dict(entry.get("lmstudio") or {}),
            }
    handler._json(out)


class _LifecycleCapture:
    """Minimal HTTP-handler adapter for trusted in-process lifecycle callers."""

    def __init__(self):
        self.payload: dict = {}
        self.status = 200

    def _json(self, payload, status=200):
        self.payload = dict(payload) if isinstance(payload, dict) else {"result": payload}
        self.status = int(status)


def service_snapshot() -> dict[str, dict]:
    """Return public runtime registrations keyed by service name.

    Credential values are not stored in this registry, so the snapshot carries
    only the saved credential nickname used by the proxy.
    """
    with _lock:
        return {
            name: {
                **entry,
                "runtime_config": dict(entry.get("runtime_config") or {}),
                "lmstudio": dict(entry.get("lmstudio") or {}),
                "capabilities": list(entry.get("capabilities") or []),
            }
            for name, entry in _services.items()
        }


def start_service(config: dict) -> dict:
    """Apply one remote/native registration through the canonical validator."""
    capture = _LifecycleCapture()
    handle_start(capture, "/api/remote/start", {}, dict(config or {}))
    result = {"http_status": capture.status, **capture.payload}
    if capture.status >= 400 or not result.get("ok"):
        raise RuntimeError(str(result.get("error") or "Remote service start failed"))
    return result


def stop_service(service: str) -> dict:
    """Release one remote/native registration through the canonical handler."""
    capture = _LifecycleCapture()
    handle_stop(
        capture, "/api/remote/stop", {}, {"service": str(service or "").strip()},
    )
    result = {"http_status": capture.status, **capture.payload}
    if capture.status >= 400 or not result.get("ok"):
        raise RuntimeError(str(result.get("error") or "Remote service stop failed"))
    return result


def _shutdown_all():
    """Bridge shutdown hook — release every fleet entry we own."""
    with _lock:
        entries = list(_services.items())
        _services.clear()
    for svc, entry in entries:
        try:
            _fleet_unregister(int(entry["port"]), reason="shutdown")
            agent_runtimes.remove_service(int(entry["port"]))
        except Exception as e:
            log.debug("REMOTE shutdown unregister svc=%s err=%s", svc, e)
    agent_runtimes.shutdown()


def register(ctx):
    restored = _restore_services()
    if restored:
        log.info("REMOTE restored %d virtual endpoint registration(s)", restored)
    ctx.on_shutdown(_shutdown_all)
    return {
        "GET": {
            "/api/remote/status": handle_status,
        },
        "POST": {
            "/api/remote/start": handle_start,
            "/api/remote/stop": handle_stop,
        },
    }
