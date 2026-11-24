"""Round 3: Model Fleet Management — fleet registry, model routing, fleet presets.
Tracks loaded models across GPUs/engines, routes tasks to the best available model,
and manages multi-model fleet configurations."""
import dataclasses
import json
import logging
import math
import os
import re
import threading
import time

from shared.system import atomic_write_json
from shared.endpoint_context import (
    endpoint_context_contract,
    endpoint_request_context,
)
from shared.capabilities import (
    MODEL_RESPONSIBILITY_QUALIFIED,
    endpoint_model_responsibility,
    normalize_model_responsibility,
)

log = logging.getLogger("bridge.agent_router")

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_APP_DIR = os.path.dirname(_SCRIPT_DIR)  # parent of agent/ = app root


def _endpoint_base_url(ep_or_port, engine=None):
    """Return the URL ModelClient should hit for a fleet endpoint.

    Local engines (llamacpp / vllm) bind their own port locally, so the
    base URL is ``http://localhost:<port>``. Remote endpoints (engine=
    ``remote``) don't bind anything — they're served by the bridge's
    /api/remote/proxy/<port>/ which injects the saved credential. Routing
    those through the bridge's own listen port keeps the auth injection
    in one place.
    """
    if hasattr(ep_or_port, "port"):
        port = int(ep_or_port.port)
        eng = ep_or_port.engine
    else:
        port = int(ep_or_port)
        eng = engine
    if eng == "remote":
        try:
            from bridge_common import PORT as _BRIDGE_PORT
            return f"http://localhost:{int(_BRIDGE_PORT)}/api/remote/proxy/{port}"
        except Exception:
            pass
    try:
        from bridge_common import engine_base_url
        return engine_base_url(port)
    except Exception:
        return f"http://localhost:{port}"


def _endpoint_value(endpoint, name, default=None):
    """Read one endpoint field from either a registry object or API dict."""
    if isinstance(endpoint, dict):
        return endpoint.get(name, default)
    return getattr(endpoint, name, default)


def _endpoint_reference_names(endpoint) -> set[str]:
    """Return every stable name by which a profile may reference an endpoint."""
    cfg = _endpoint_value(endpoint, "load_config", {}) or {}
    if not isinstance(cfg, dict):
        cfg = {}
    provider = str(
        cfg.get("provider")
        or _endpoint_value(endpoint, "provider", "")
        or ""
    ).strip()
    model_names = {
        str(value).strip()
        for value in (
            _endpoint_value(endpoint, "model_name", ""),
            cfg.get("model_id"),
            cfg.get("remote_model"),
            cfg.get("model"),
        )
        if str(value or "").strip()
    }
    names = set(model_names)
    # Scorecards and background managers use ``local-fleet`` as the stable
    # namespace for every endpoint registered in this TQ fleet, including
    # hosted model IDs that contain ``/``.  Keep that alias resolvable instead
    # of treating it as the endpoint's upstream provider name.
    for model_name in model_names:
        names.add(f"local-fleet.{model_name}")
        names.add(f"local-fleet:{model_name}")
    if provider:
        for model_name in model_names:
            names.add(f"{provider}.{model_name}")
            names.add(f"{provider}:{model_name}")
    return names


def resolve_endpoint_reference(reference, fleet_registry, *,
                               exclude_ports=None, routable_only=True):
    """Resolve an integer or named profile model reference to a fleet endpoint.

    Accepted references are integer ports, numeric strings, exact registered
    model ids, and ``provider.model-id`` / ``provider:model-id``.  Name matching
    is case-insensitive because remote provider/model selectors are commonly
    entered by hand in the profile editor.  When multiple replicas have the
    same name, a ready/running replica with the lowest port is selected; users
    who require a particular replica can always pin its port explicitly.
    """
    if reference is None or fleet_registry is None:
        return None
    excluded = {
        int(port) for port in (exclude_ports or [])
        if str(port or "").strip().isdigit()
    }
    ref_text = str(reference).strip()
    if not ref_text:
        return None

    try:
        endpoints = list(fleet_registry.list_active())
    except (AttributeError, TypeError, RuntimeError, OSError):
        return None

    def _usable(endpoint):
        port = _endpoint_value(endpoint, "port", None)
        if port in excluded:
            return False
        if not routable_only:
            return True
        return str(_endpoint_value(endpoint, "status", "") or "").lower() \
            not in {"error", "stopped"}

    candidates = [endpoint for endpoint in endpoints if _usable(endpoint)]
    if isinstance(reference, int) or ref_text.isdigit():
        ref_port = int(ref_text)
        matches = [
            endpoint for endpoint in candidates
            if _endpoint_value(endpoint, "port", None) == ref_port
        ]
    else:
        ref_folded = ref_text.casefold()
        matches = [
            endpoint for endpoint in candidates
            if ref_folded in {
                name.casefold() for name in _endpoint_reference_names(endpoint)
            }
        ]
    if not matches:
        return None

    status_rank = {"ready": 0, "running": 0, "loading": 1}
    matches.sort(key=lambda endpoint: (
        status_rank.get(str(
            _endpoint_value(endpoint, "status", "") or "").lower(), 2),
        int(_endpoint_value(endpoint, "port", 0) or 0),
    ))
    if len(matches) > 1:
        log.info(
            "PROFILE MODEL reference=%r matched %d replicas; selected port=%s",
            reference, len(matches), _endpoint_value(matches[0], "port", None),
        )
    return matches[0]


_SERVICE_ROLE_CAPABILITIES = frozenset({
    "orchestrator", "planner", "reviewer", "researcher", "worker",
})
_SERVICE_ROLE_ALIASES = {
    "orchestrators": "orchestrator",
    "planners": "planner",
    "reviewers": "reviewer",
    "researchers": "researcher",
    "workers": "worker",
}

_NATIVE_HARNESS_PROVIDERS = frozenset({"codex_sdk", "grok_build"})


def _endpoint_provider(endpoint) -> str:
    """Return the normalized provider recorded for an endpoint."""
    cfg = _endpoint_value(endpoint, "load_config", {}) or {}
    configured = cfg.get("provider", "") if isinstance(cfg, dict) else ""
    return str(
        configured or _endpoint_value(endpoint, "provider", "") or ""
    ).strip().lower()


def endpoint_effective_capabilities(endpoint) -> set[str]:
    """Return capabilities available through the endpoint's owning harness.

    Saved native-runtime services already use stable names such as
    ``atlas-sol-orchestrator`` and ``atlas-terra-reviewers``. Delegation
    honors those names, but profile routing previously ignored them and could
    select a reviewer route as the owning orchestrator merely because the
    generic model capabilities tied. Treat only exact, tokenized role words
    as routing capabilities; never infer quality or responsibility from model
    names. Hosted and local tool-calling endpoints execute inside TQ's agent
    loop, so they also have TQ's registered web/browser surface. Native CLI
    runtimes own their tool surface and must continue to advertise ``web``
    explicitly; deriving it for them could route browser work to a code-only
    native service.
    """
    available = {
        _canonical_capability(capability)
        for capability in (
            _endpoint_value(endpoint, "capabilities", []) or []
        )
        if str(capability or "").strip()
    }
    if (
        "tool_calling" in available
        and _endpoint_provider(endpoint) not in _NATIVE_HARNESS_PROVIDERS
    ):
        available.add("web")
    cfg = _endpoint_value(endpoint, "load_config", {}) or {}
    service = str(cfg.get("service") or "") if isinstance(cfg, dict) else ""
    for token in re.split(r"[^a-z0-9]+", service.strip().lower()):
        canonical = _SERVICE_ROLE_ALIASES.get(token, token)
        if canonical in _SERVICE_ROLE_CAPABILITIES:
            available.add(canonical)
    return available


def endpoint_supports_capabilities(endpoint, required_capabilities) -> bool:
    """Return whether an endpoint satisfies every requested capability alias."""
    required = {
        _canonical_capability(capability)
        for capability in (required_capabilities or [])
        if str(capability or "").strip()
    }
    if not required:
        return True
    available = endpoint_effective_capabilities(endpoint)
    return required.issubset(available)


def endpoint_has_capability_metadata(endpoint) -> bool:
    """Return whether an endpoint explicitly advertises a capability set.

    Missing metadata is unknown, not evidence of support. Capability-routed
    callers fail closed when this returns false. An intentional empty list is
    valid metadata and declares that no optional capability was advertised.
    """
    if endpoint is None:
        return False
    if isinstance(endpoint, dict) and "capabilities" in endpoint:
        return endpoint.get("capabilities") is not None
    if hasattr(endpoint, "capabilities"):
        return getattr(endpoint, "capabilities", None) is not None
    cfg = _endpoint_value(endpoint, "load_config", {}) or {}
    return isinstance(cfg, dict) and cfg.get("capabilities") is not None


def endpoint_capability_error(endpoint, required_capabilities) -> str:
    """Return a stable fail-closed reason for a constrained endpoint."""
    required = sorted({
        _canonical_capability(capability)
        for capability in (required_capabilities or [])
        if str(capability or "").strip()
    })
    if not required:
        return ""
    if not endpoint_has_capability_metadata(endpoint):
        return "capability metadata missing"
    if endpoint_supports_capabilities(endpoint, required):
        return ""
    available = sorted(endpoint_effective_capabilities(endpoint))
    missing = sorted(set(required) - set(available))
    return "missing required capabilities: " + ", ".join(missing)


def profile_fallback_targets(profile, fleet_registry, primary_endpoint=None):
    """Resolve ``AgentProfile.fallback_models`` against the loaded fleet.

    References may be integer ports, numeric strings, exact model ids, or
    ``provider.model-id`` / ``provider:model-id`` values.  Only currently
    active endpoints are returned; a declared but unloaded fallback remains
    visible in the profile but is never advertised as runnable.
    """
    refs = list(getattr(profile, "fallback_models", None) or [])
    if not refs or fleet_registry is None:
        return []
    primary_port = _endpoint_value(primary_endpoint, "port", None)
    selected = []
    seen_ports = set()
    for ref in refs:
        match = resolve_endpoint_reference(
            ref,
            fleet_registry,
            exclude_ports={primary_port, *seen_ports},
            routable_only=True,
        )
        if match is None:
            log.warning("PROFILE FALLBACK reference=%r is not loaded/routable", ref)
            continue
        port = _endpoint_value(match, "port", None)
        seen_ports.add(port)
        cfg = _endpoint_value(match, "load_config", {}) or {}
        provider = str(
            cfg.get("provider") if isinstance(cfg, dict) else ""
        ).strip().lower()
        selected.append({
            "base_url": _endpoint_base_url(
                match, _endpoint_value(match, "engine", None)),
            "model_id": _endpoint_value(match, "model_name", None),
            "native_runtime": provider in {"codex_sdk", "grok_build"},
            "progress_streaming": "streaming" in endpoint_effective_capabilities(match),
        })
    return selected


def configure_profile_fallbacks(client, profile, fleet_registry,
                                primary_endpoint=None):
    """Configure primary harness identity plus explicit profile fallbacks.

    The primary endpoint contract is required even when a profile declares no
    fallback models: native Codex/Grok clients use it to enable their
    sanitized lifecycle stream and replay-safe transport policy.
    """
    targets = profile_fallback_targets(
        profile, fleet_registry, primary_endpoint=primary_endpoint)
    if client is None or not hasattr(client, "configure_fleet_failover"):
        return client
    if primary_endpoint is not None and hasattr(client, "_fallback_urls"):
        # A resolved fleet endpoint has an authoritative harness owner.
        # URL-only fallbacks cannot carry that identity, model pin, context,
        # or replay policy.  Inheriting them from a parent agent can therefore
        # replay a hosted request into a local engine (or a native CLI turn
        # into a raw model endpoint).  Keep legacy URL fallbacks for clients
        # that are not fleet-bound; fleet-bound clients use only the explicit,
        # identity-aware profile targets resolved above.
        client._fallback_urls = []
    existing = list(getattr(client, "_fleet_failover_targets", None) or [])
    primary_native = bool(
        getattr(client, "_fleet_primary_native_runtime", False))
    primary_streaming = bool(
        getattr(client, "_fleet_primary_progress_streaming", False))
    cfg = _endpoint_value(primary_endpoint, "load_config", {}) or {}
    if isinstance(cfg, dict):
        primary_native = primary_native or str(
            cfg.get("provider") or "").strip().lower() in {
                "codex_sdk", "grok_build",
            }
    if primary_endpoint is not None:
        primary_streaming = (
            "streaming" in endpoint_effective_capabilities(primary_endpoint)
        )
    client.configure_fleet_failover(
        [*targets, *existing],
        primary_native_runtime=primary_native,
        primary_progress_streaming=primary_streaming,
    )
    return client


# ── ModelEndpoint ─────────────────────────────────────────────

def normalize_endpoint_capabilities(
        engine, capabilities=None, *, tool_parser="", uses_jinja=False):
    """Return the routing capabilities an endpoint can provide through TQ.

    ``tool_calling`` is an end-to-end agent capability, not a claim that the
    serving engine natively emits OpenAI ``tool_calls``. Local llama.cpp and
    vLLM endpoints can still participate through the agent loop's grammar/XML
    fallbacks. ``tool_parser`` and ``uses_jinja`` remain the authoritative
    native-structured-tool signals used by ``ModelClient``.
    """
    if isinstance(capabilities, str):
        values = [part.strip() for part in capabilities.split(",")]
    else:
        values = list(capabilities or [])
    normalized = []
    seen = set()

    def add(value):
        value = str(value or "").strip()
        if value and value not in seen:
            seen.add(value)
            normalized.append(value)

    for value in values:
        add(value)
    add("chat")
    if str(engine or "").strip().lower() in {"llamacpp", "vllm"}:
        add("tool_calling")
    elif tool_parser or uses_jinja:
        add("tool_calling")
    return normalized


@dataclasses.dataclass
class ModelEndpoint:
    """A loaded model endpoint in the fleet.

    For multi-GPU loads (llama.cpp tensor-split or vLLM tensor-parallel),
    `gpu_ids` carries the full list of physical PCI indices the model
    occupies. `gpu_id` is kept as an alias for the primary index so older
    callers that read it as a single int don't break.

    Plan 3 Phase A - native structured-tool flags:
    - tool_parser: non-empty when vLLM was launched with --tool-call-parser <X>
    - uses_jinja: True when llama.cpp was launched with --jinja (chat template
      does tool-call parsing server-side for us)
    Either flag means the engine converts the model's text output into
    structured tool_calls server-side, so `tool_format: "openai"` works
    without further probing - Tier 1 of the auto-resolver. The separate
    ``tool_calling`` routing capability may also be present on local endpoints
    that use TQ's grammar/XML fallback instead.
    """
    port: int
    engine: str          # "llamacpp" or "vllm"
    model_name: str
    status: str          # "loading", "ready", "error", "stopped"
    gpu_id: int = 0      # primary GPU (alias for gpu_ids[0])
    gpu_ids: list = dataclasses.field(default_factory=list)
    vram_mb: int = 0
    context_length: int = 8192
    capabilities: list = dataclasses.field(default_factory=lambda: ["chat"])
    registered_at: float = dataclasses.field(default_factory=time.time)
    tool_parser: str = ""       # vLLM --tool-call-parser value, or "" if unset
    uses_jinja: bool = False    # True when llama.cpp was launched with --jinja
    engine_binary: str = ""     # Absolute path of the binary that actually
                                # served the load. llama.cpp routes to one
                                # of three forks (stock / buun / rotor) based
                                # on kv_cache_dtype; recording the resolved
                                # choice lets clients see the decision
                                # without re-implementing the resolver.
    kv_cache_dtype: str = ""    # The kv_cache_dtype the endpoint was loaded
                                # with (or "" for default). Handy for
                                # inventory views that want to show the
                                # cache type at a glance.
    # Codex audit #5 (2026-05-01): the original normalized load body so
    # presets can round-trip lossless. /api/fleet/list previously returned
    # only a subset of fields, forcing the UI's "Save preset" button to
    # reconstruct from display values — losing gpu_memory_utilization,
    # max_num_seqs, enforce_eager, mmproj, mm_processor_kwargs,
    # limit_mm_per_prompt, extra_args, trust_remote_code, quantization,
    # prefix_caching. With this dict the UI just hands ep.load_config back
    # to /api/fleet/presets and the saved preset replays exactly what was
    # loaded.
    load_config: dict = dataclasses.field(default_factory=dict)

    def to_dict(self):
        d = dataclasses.asdict(self)
        # Ensure gpu_ids is always populated with at least the primary id
        if not d.get("gpu_ids"):
            d["gpu_ids"] = [d.get("gpu_id", 0)]
        return d


# ── FleetRegistry ─────────────────────────────────────────────

class FleetRegistry:
    """Tracks all loaded model endpoints. Thread-safe singleton."""

    def __init__(self):
        self._endpoints = {}  # port -> ModelEndpoint
        self._lock = threading.Lock()
        # BUG-RW1 fix: subscribers notified on register/unregister so caches
        # keyed on (port, model) can invalidate when a port's model swaps.
        # Callbacks receive (event, port, endpoint). Endpoint is the NEW one
        # for "register" and the OLD one for "unregister". Errors in callbacks
        # are logged but never re-raised — one broken subscriber must not
        # break fleet mutations.
        self._change_subscribers = []
        self._change_subscribers_lock = threading.Lock()

    def on_change(self, fn):
        """Subscribe to fleet changes and return an idempotent unsubscribe."""
        with self._change_subscribers_lock:
            if fn not in self._change_subscribers:
                self._change_subscribers.append(fn)

        def unsubscribe():
            return self.remove_change_listener(fn)

        return unsubscribe

    def remove_change_listener(self, fn):
        """Remove one fleet-change callback. Returns whether it was present."""
        with self._change_subscribers_lock:
            try:
                self._change_subscribers.remove(fn)
            except ValueError:
                return False
        return True

    def _notify_change(self, event, port, ep, *, unload_ctx=None):
        with self._change_subscribers_lock:
            subscribers = list(self._change_subscribers)
        for fn in subscribers:
            try:
                fn(event, port, ep)
            except Exception as e:
                log.warning("Fleet on_change subscriber raised: %s", e)
        # Wave 1 F3: shadow publish on the event bus alongside the
        # existing direct callbacks. Existing subscribers remain the
        # primary delivery mechanism; F3 subscribers must treat this
        # as informational only.
        try:
            from shared.event_bus import get_bus
            from shared.schemas import FleetLoadedEvent, FleetUnloadedEvent, FleetEmptyEvent
            if event == "register":
                payload = FleetLoadedEvent(
                    source="fleet",
                    port=int(getattr(ep, "port", 0) or 0),
                    model=getattr(ep, "model_name", "") or "",
                    engine=getattr(ep, "engine", "") or "",
                    service=f"fleet-{port}",
                    status=getattr(ep, "status", "") or "",
                )
            elif event == "ready":
                payload = FleetLoadedEvent(
                    source="fleet",
                    port=int(getattr(ep, "port", 0) or 0),
                    model=getattr(ep, "model_name", "") or "",
                    engine=getattr(ep, "engine", "") or "",
                    service=f"fleet-{port}",
                    status=getattr(ep, "status", "") or "",
                )
            elif event == "unregister":
                # Pickup 2026-05-01: caller (typically READY_WATCHER) may
                # stamp ``unload_ctx`` with reason / last_log_line / error /
                # crash_tail when an unregister was driven by a load
                # failure. Empty dict (or None) → clean user-initiated
                # unload, fields default to "".
                _uctx = unload_ctx or {}
                payload = FleetUnloadedEvent(
                    source="fleet",
                    port=int(getattr(ep, "port", 0) or 0) if ep else int(port or 0),
                    service=f"fleet-{port}",
                    reason=str(_uctx.get("reason", "") or ""),
                    last_log_line=str(_uctx.get("last_log_line", "") or "")[:500],
                    error=str(_uctx.get("error", "") or "")[:500],
                    crash_tail=list(_uctx.get("crash_tail") or []),
                )
            else:
                payload = None
            if payload is not None:
                get_bus().publish(payload)
            # Wave 2 C8: after unregister, if the fleet is now empty,
            # publish ``FleetEmptyEvent`` so the UI Quick Start card
            # can re-appear. Only fires on the 1→0 transition — on
            # register we emit ``fleet_loaded`` which suppresses the card.
            if event == "unregister" and not self._endpoints:
                get_bus().publish(FleetEmptyEvent(
                    source="fleet", reason="last_unload",
                ))
        except Exception as _e:
            log.debug("F3 fleet shadow publish failed: %s", _e)

    def register(self, port, engine, model_name, status="ready",
                 gpu_id=0, gpu_ids=None, vram_mb=0, context_length=8192,
                 capabilities=None, tool_parser="", uses_jinja=False,
                 engine_binary="", kv_cache_dtype="",
                 load_config=None,
                 **kwargs):
        """Register a model endpoint. Returns the ModelEndpoint.

        For single-GPU loads pass `gpu_id`; for multi-GPU pass `gpu_ids`
        (a list of all PCI indices the model occupies). When both are
        supplied, gpu_ids wins and gpu_id is set from gpu_ids[0]. When
        only gpu_id is supplied, gpu_ids defaults to [gpu_id].

        Phase A: tool_parser / uses_jinja are tool-calling capability flags.
        See ModelEndpoint docstring. Stored on the endpoint so the auto-
        resolver's Tier 1 can see them without re-probing.
        """
        caps = normalize_endpoint_capabilities(
            engine,
            capabilities,
            tool_parser=tool_parser,
            uses_jinja=uses_jinja,
        )
        if gpu_ids:
            gpu_ids_list = [int(g) for g in gpu_ids]
            primary = gpu_ids_list[0]
        else:
            primary = gpu_id
            gpu_ids_list = [int(primary)]
        normalized_load_config = (
            dict(load_config) if isinstance(load_config, dict) else {}
        )
        responsibility = endpoint_model_responsibility({
            "capabilities": caps,
            "load_config": normalized_load_config,
        })
        normalized_load_config["responsibility_class"] = responsibility
        caps = [value for value in caps if value != "qualified_agent"]
        if responsibility == MODEL_RESPONSIBILITY_QUALIFIED:
            caps.append("qualified_agent")
        normalized_load_config["capabilities"] = list(caps)
        ep = ModelEndpoint(
            port=port, engine=engine, model_name=model_name,
            status=status, gpu_id=primary, gpu_ids=gpu_ids_list,
            vram_mb=vram_mb, context_length=context_length, capabilities=caps,
            registered_at=time.time(),
            tool_parser=tool_parser or "",
            uses_jinja=bool(uses_jinja),
            engine_binary=engine_binary or "",
            kv_cache_dtype=kv_cache_dtype or "",
            load_config=normalized_load_config,
        )
        with self._lock:
            if port in self._endpoints:
                log.warning("FLEET REGISTER overwriting existing port=%d (was %s)",
                            port, self._endpoints[port].model_name)
            self._endpoints[port] = ep
        # A port may be re-used immediately with different parallel/sequence
        # settings. Drop its old admission semaphore now so the next request
        # derives capacity from this registration rather than the previous
        # model loaded on the same port.
        try:
            from agent.agent_model import reset_port_semaphore_for
            reset_port_semaphore_for(_endpoint_base_url(ep, engine), engine)
        except (ImportError, AttributeError, OSError, RuntimeError, ValueError):
            pass
        log.info("FLEET REGISTER port=%d engine=%s model=%s gpus=%s vram=%dMB ctx=%d caps=%s",
                 port, engine, model_name, gpu_ids_list, vram_mb, context_length, caps)
        self._notify_change("register", port, ep)
        return ep

    def unregister(self, port, *, reason="", last_log_line="", error="", crash_tail=None):
        """Remove a model endpoint. Returns True if found.

        Optional keyword args carry *why* the endpoint went away. They flow
        through ``_notify_change`` into the F3 ``FleetUnloadedEvent`` so the
        UI can show a real error toast on a phantom-died / timed-out load
        instead of the same silent "Unloaded :port" it shows on a clean
        user-initiated stop. Existing callers passing only ``port`` get the
        old behaviour unchanged (reason="" → UI treats as clean unload).
        """
        with self._lock:
            ep = self._endpoints.pop(port, None)
        if ep:
            try:
                from agent.agent_model import reset_port_semaphore_for
                reset_port_semaphore_for(
                    _endpoint_base_url(ep, ep.engine), ep.engine,
                )
            except (ImportError, AttributeError, OSError, RuntimeError, ValueError):
                pass
            age = time.time() - ep.registered_at
            log.info("FLEET UNREGISTER port=%d model=%s (age=%.1fs) reason=%s",
                     port, ep.model_name, age, reason or "user")
            unload_ctx = None
            if reason or last_log_line or error or crash_tail:
                unload_ctx = {
                    "reason": reason,
                    "last_log_line": last_log_line,
                    "error": error,
                    "crash_tail": list(crash_tail or []),
                }
            self._notify_change("unregister", port, ep, unload_ctx=unload_ctx)
            return True
        log.warning("FLEET UNREGISTER port=%d not found", port)
        return False

    def get(self, port):
        """Get endpoint by port. Returns ModelEndpoint or None."""
        with self._lock:
            return self._endpoints.get(port)

    def update_status(self, port, status):
        """Atomic status update. Returns True if endpoint found and updated."""
        notify_ready = False
        with self._lock:
            ep = self._endpoints.get(port)
            if ep is None:
                return False
            old_status = ep.status
            ep.status = status
            notify_ready = old_status != status and status in ("ready", "running")
        if notify_ready:
            self._notify_change("ready", port, ep)
        return True

    def list_active(self):
        """List endpoints with status != 'stopped'."""
        with self._lock:
            active = [ep for ep in self._endpoints.values() if ep.status != "stopped"]
        log.debug("FLEET LIST active=%d total=%d", len(active), len(self._endpoints))
        return active

    def find_by_capability(self, capability):
        """Find active endpoints with a specific capability."""
        active = self.list_active()
        matches = [ep for ep in active if capability in ep.capabilities]
        log.debug("FLEET FIND_CAP %s matches=%d", capability, len(matches))
        return matches

    def health_check(self, port):
        """Probe a model endpoint via /v1/models. Updates status."""
        from agent.agent_model import ModelClient
        # Remote endpoints have no local process to die; their health is
        # a per-request concern handled by the bridge proxy. Skip the
        # synthetic probe so the status stays at whatever the loader set.
        with self._lock:
            ep0 = self._endpoints.get(port)
        if ep0 and getattr(ep0, "engine", None) == "remote":
            # Remote services have no local process to probe. A definitive
            # upstream outcome is reflected by the proxy as ``error``;
            # reporting that endpoint healthy here would make refresh metrics
            # contradict the route state used by automatic selection.
            return getattr(ep0, "status", "ready") not in ("error", "stopped")
        t0 = time.perf_counter()
        try:
            client = ModelClient(_endpoint_base_url(port), timeout=5)
            available = client.is_available()
            elapsed = (time.perf_counter() - t0) * 1000
            with self._lock:
                ep = self._endpoints.get(port)
                if ep:
                    ep.status = "ready" if available else "error"
            log.info("FLEET HEALTH port=%d result=%s [%.0fms]",
                     port, "ready" if available else "error", elapsed)
            return available
        except Exception as e:
            elapsed = (time.perf_counter() - t0) * 1000
            with self._lock:
                ep = self._endpoints.get(port)
                if ep:
                    ep.status = "error"
            log.error("FLEET HEALTH port=%d exception [%.0fms]: %s", port, elapsed, e)
            return False

    def refresh_all(self):
        """Re-probe all endpoints in parallel. Returns (ready_count, error_count)."""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        t0 = time.perf_counter()
        with self._lock:
            ports = list(self._endpoints.keys())
        ready = 0
        errors = 0
        if not ports:
            log.debug("FLEET REFRESH no endpoints; nothing to check")
            return 0, 0
        with ThreadPoolExecutor(max_workers=max(1, min(len(ports), 8)),
                                thread_name_prefix="fleet-health") as pool:
            futures = {pool.submit(self.health_check, port): port for port in ports}
            for fut in as_completed(futures):
                try:
                    if fut.result():
                        ready += 1
                    else:
                        errors += 1
                except Exception:
                    errors += 1
        elapsed = (time.perf_counter() - t0) * 1000
        log.info("FLEET REFRESH checked=%d ready=%d error=%d [%.0fms]",
                 len(ports), ready, errors, elapsed)
        return ready, errors

    def to_dict(self):
        """JSON-serializable fleet status."""
        with self._lock:
            return {port: ep.to_dict() for port, ep in self._endpoints.items()}


# ── ModelRouter ───────────────────────────────────────────────

# Keyword → capability mapping for task-based routing.
# Values are frozensets for O(1) membership testing.
_KEYWORD_MAP = {
    "code":         frozenset(("code", "programming", "debug", "refactor", "implement", "function",
                     "class", "python", "javascript", "rust", "compile", "syntax")),
    "reasoning":    frozenset(("research", "analysis", "reasoning", "compare", "evaluate", "think",
                     "explain", "understand", "why", "complex", "math", "logic")),
    "fast":         frozenset(("quick", "simple", "translate", "short", "summarize", "brief",
                     "one-liner", "yes or no", "hello")),
    "tool_calling": frozenset(("tool", "execute", "run", "shell", "file", "search", "fetch",
                     "download", "command", "script")),
    "vision":       frozenset(("ocr", "image", "read image", "extract text from image",
                     "screenshot", "multimodal", "picture", "photo", "visual",
                     "diagram", "chart", "browser", "web page", "scan", "pdf page")),
    "ui_localization": frozenset(("click", "button", "form input", "ui element", "pixel",
                        "coordinate", "locate on page", "find on screen",
                        "bounding box", "element at")),
    "document_ocr": frozenset(("pdf document", "parse document", "document layout",
                     "receipt", "invoice", "table extraction", "extract table",
                     "formula", "research paper", "scanned document",
                     "multi-column", "form field", "page layout", "ocr document")),
}


class ModelRouter:
    """Routes model requests to the best available fleet endpoint."""

    def __init__(self, fleet_registry, default_port=8080, allowed_ports=None):
        self._fleet = fleet_registry
        self._default_port = default_port
        self._allowed_ports = {
            int(port) for port in (allowed_ports or ())
            if str(port).strip().isdigit() and 1 <= int(port) <= 65535
        }
        self._last_refresh = 0
        self._refresh_lock = threading.Lock()
        self._nli_model = None
        # Phase 10.4: exponential backoff on fleet refresh TTL when the
        # endpoint set is steady. Starts at 60s; doubles each refresh
        # that finds no change; resets on any endpoint change; capped
        # by TQ_FLEET_REFRESH_MAX_TTL (default 300s).
        self._refresh_min_ttl = 60.0
        self._refresh_max_ttl = float(
            os.environ.get("TQ_FLEET_REFRESH_MAX_TTL", "300"))
        self._refresh_ttl = self._refresh_min_ttl
        self._last_endpoint_hash = None

    def _get_nli(self):
        """Lazy-load NLI model for task type classification. Returns NLIClassifier or None."""
        if self._nli_model is None:
            try:
                from agent.agent_nlp import get_nli_model
                self._nli_model = get_nli_model()
            except Exception as e:
                log.debug("NLI model unavailable for fleet routing: %s", e)
                self._nli_model = False  # sentinel: don't retry
        return self._nli_model if self._nli_model else None

    def _get_nli_if_ready(self):
        """Return the shared NLI model only when it is already warm.

        Free-form fleet routing has a complete keyword/capability fallback.
        It therefore must not turn the first routed request into a synchronous
        ONNX model-load operation. ``warmup_nli`` and the explicit classifier
        tool remain the only paths that intentionally initiate a load.
        """
        if self._nli_model is None:
            try:
                from agent.agent_nlp import get_nli_model_if_ready
                ready = get_nli_model_if_ready()
                if ready is not None:
                    self._nli_model = ready
            except Exception as e:
                log.debug("Ready NLI lookup unavailable for fleet routing: %s", e)
        return self._nli_model if self._nli_model else None

    def warmup_nli(self):
        """Eagerly load NLI model in background thread. Call at startup to avoid
        cold-start latency on first fleet routing request."""
        def _load():
            t0 = time.perf_counter()
            nli = self._get_nli()
            elapsed = (time.perf_counter() - t0) * 1000
            available = hasattr(nli, 'available') and nli.available if nli else False
            log.info("FLEET NLI warmup [%.0fms] available=%s", elapsed, available)
        thread = threading.Thread(target=_load, daemon=True, name="nli-warmup")
        thread.start()

    def _compute_endpoint_hash(self):
        """Phase 10.4: stable hash of the current endpoint set used to
        detect steady state. Includes each endpoint's port, status, and
        capabilities so that a status transition (e.g. ready→error)
        correctly resets the backoff."""
        import hashlib
        endpoints = self._fleet.list_active()
        if self._allowed_ports:
            endpoints = [
                endpoint for endpoint in endpoints
                if int(_endpoint_value(endpoint, "port", 0) or 0)
                in self._allowed_ports
            ]
        parts = []
        for ep in endpoints:
            capabilities = _endpoint_value(ep, "capabilities", None)
            capability_text = (
                "<missing>" if capabilities is None
                else ",".join(sorted(str(item) for item in capabilities))
            )
            parts.append(
                f"{_endpoint_value(ep, 'port', '?')}:"
                f"{_endpoint_value(ep, 'status', '?')}:"
                f"{capability_text}"
            )
        parts.sort()
        return hashlib.sha1(
            "|".join(parts).encode(), usedforsecurity=False
        ).hexdigest()

    def force_refresh(self):
        """Phase 10.4: bypass backoff and refresh immediately (for the
        explicit ``/api/fleet/refresh`` path and the post-start hook)."""
        with self._refresh_lock:
            self._fleet.refresh_all()
            self._last_refresh = time.time()
            new_hash = self._compute_endpoint_hash()
            if self._last_endpoint_hash is None or \
                    new_hash != self._last_endpoint_hash:
                self._refresh_ttl = self._refresh_min_ttl
            self._last_endpoint_hash = new_hash

    def route(self, task_description, required_capabilities=None,
              task_type=None, model_tier=None):
        """Pick the best endpoint for a task. Returns a ModelClient."""

        # Phase 10.4: refresh fleet if stale, where "stale" grows with
        # steady state. Lock prevents concurrent refresh stampede. After
        # refresh, hash the endpoint set; if unchanged from last refresh,
        # double TTL up to _refresh_max_ttl; any change resets to 60s.
        if time.time() - self._last_refresh > self._refresh_ttl:
            with self._refresh_lock:
                if time.time() - self._last_refresh > self._refresh_ttl:
                    self._fleet.refresh_all()
                    self._last_refresh = time.time()
                    new_hash = self._compute_endpoint_hash()
                    if self._last_endpoint_hash is not None and \
                            new_hash == self._last_endpoint_hash:
                        self._refresh_ttl = min(
                            self._refresh_ttl * 2, self._refresh_max_ttl)
                    else:
                        self._refresh_ttl = self._refresh_min_ttl
                    self._last_endpoint_hash = new_hash

        endpoints = self._fleet.list_active()
        if self._allowed_ports:
            endpoints = [
                endpoint for endpoint in endpoints
                if int(_endpoint_value(endpoint, "port", 0) or 0)
                in self._allowed_ports
            ]
        requested_caps = [
            _canonical_capability(cap)
            for cap in (required_capabilities or [])
            if str(cap).strip()
        ]
        if not endpoints:
            if self._allowed_ports:
                raise RuntimeError(
                    "No active fleet endpoint is available inside the "
                    f"request allowlist {sorted(self._allowed_ports)!r}"
                )
            if requested_caps:
                raise RuntimeError(
                    "No active fleet endpoint is available for required "
                    f"capabilities {requested_caps!r}"
                )
            # RM-08: surface the default's state instead of returning a client
            # to it blind. We still return it (it's the only option pre-load,
            # e.g. cold start) but a definitively-broken default is logged at
            # ERROR rather than masked as a normal fallback.
            _default_ep = self._fleet.get(self._default_port)
            _default_engine = _default_ep.engine if _default_ep else None
            _dstatus = getattr(_default_ep, "status", None) if _default_ep else "missing"
            if _default_ep is None or _dstatus in ("error", "stopped"):
                log.error("FLEET ROUTE no active endpoints and default port=%d is %s "
                          "— returning it but it is unlikely to serve",
                          self._default_port, _dstatus)
            else:
                log.warning("FLEET ROUTE no active endpoints, fallback default port=%d status=%s",
                            self._default_port, _dstatus)
            return self._client_for_endpoint(
                _default_ep or self._default_port,
                engine=_default_engine,
            )

        if requested_caps:
            eligible = [
                ep for ep in endpoints
                if not endpoint_capability_error(ep, requested_caps)
            ]
            if not eligible:
                reasons = {
                    getattr(ep, "port", "?"): endpoint_capability_error(
                        ep, requested_caps)
                    for ep in endpoints
                }
                raise RuntimeError(
                    "No active fleet endpoint satisfies required capabilities "
                    f"{requested_caps!r}: {reasons!r}"
                )
            log.info(
                "FLEET ROUTE constrained to %d/%d endpoints for caps=%s",
                len(eligible), len(endpoints), requested_caps,
            )
            endpoints = eligible

        if len(endpoints) == 1:
            ep = endpoints[0]
            if getattr(ep, "status", None) in ("error", "stopped"):
                log.error("FLEET ROUTE sole endpoint port=%d model=%s status=%s "
                          "is not routable — returning it but it is unlikely to serve",
                          ep.port, ep.model_name, ep.status)
            else:
                log.debug("FLEET ROUTE single endpoint port=%d model=%s status=%s",
                          ep.port, ep.model_name, ep.status)
            return self._client_for_endpoint(ep)

        # Score and select best
        scored = []
        for ep in endpoints:
            score = self._score_endpoint(
                ep,
                task_description,
                required_capabilities,
                task_type=task_type,
                model_tier=model_tier,
            )
            scored.append((ep, score))

        # RM-09: never select a definitively-broken endpoint when a routable
        # one exists. Only when EVERY candidate is error/stopped do we fall
        # back to the best-scored (avoids stranding the caller on a transient
        # all-down blip — the request-time client surfaces the failure).
        routable = [(ep, s) for ep, s in scored if getattr(ep, "status", None)
                    not in ("error", "stopped")]
        if routable:
            scored = routable
        else:
            log.error("FLEET ROUTE all %d candidates are error/stopped — "
                      "routing to best-scored as a last resort", len(scored))

        scored.sort(key=lambda x: x[1], reverse=True)

        # RM-10: round-robin among endpoints tied for the top score so a tie
        # doesn't permanently hot-spot the first-registered endpoint.
        top_score = scored[0][1]
        tied = [ep for ep, s in scored if s == top_score]
        if len(tied) > 1:
            cnt = getattr(self, "_tiebreak_counter", 0)
            best_ep = tied[cnt % len(tied)]
            self._tiebreak_counter = cnt + 1
            best_score = top_score
        else:
            best_ep, best_score = scored[0]

        candidates = [(ep.port, ep.model_name, f"{s:.2f}") for ep, s in scored]
        log.info("FLEET ROUTE task='%s' type=%s tier=%s selected port=%d model=%s score=%.2f (candidates: %s)",
                 task_description[:60], task_type or "", model_tier or "",
                 best_ep.port, best_ep.model_name, best_score, candidates)

        client = self._client_for_endpoint(best_ep)
        # Preserve score order as a bounded failover chain. Previously the
        # router scored every live endpoint and then discarded every candidate
        # except the winner, so a rate-limited model could not use idle fleet
        # capacity. Model identity matters because strict servers (vLLM) reject
        # a request bearing another endpoint's model id.
        fallback_targets = []
        for candidate, _score in scored:
            if candidate is best_ep:
                continue
            cfg = getattr(candidate, "load_config", {}) or {}
            provider = str(cfg.get("provider") or "").strip().lower()
            fallback_targets.append({
                "base_url": _endpoint_base_url(candidate, candidate.engine),
                "model_id": candidate.model_name,
                "native_runtime": provider in {"codex_sdk", "grok_build"},
                "progress_streaming": (
                    "streaming" in endpoint_effective_capabilities(candidate)
                ),
            })
        primary_cfg = getattr(best_ep, "load_config", {}) or {}
        primary_provider = str(
            primary_cfg.get("provider") or ""
        ).strip().lower()
        client.configure_fleet_failover(
            fallback_targets,
            primary_native_runtime=(
                primary_provider in {"codex_sdk", "grok_build"}
            ),
            primary_progress_streaming=(
                "streaming" in endpoint_effective_capabilities(best_ep)
            ),
        )
        return client

    def get_default(self):
        """Return ModelClient for the default port."""
        _default_ep = self._fleet.get(self._default_port)
        _default_engine = _default_ep.engine if _default_ep else None
        return self._client_for_endpoint(
            _default_ep or self._default_port,
            engine=_default_engine,
        )

    @staticmethod
    def _client_for_endpoint(ep_or_port, engine=None):
        from agent.agent_model import ModelClient

        resolved_engine = getattr(ep_or_port, "engine", engine)
        client = ModelClient(
            _endpoint_base_url(ep_or_port, resolved_engine),
            engine=resolved_engine,
            model_id=getattr(ep_or_port, "model_name", None),
            max_model_len=(endpoint_request_context(ep_or_port) or None),
            max_concurrent=(
                endpoint_context_contract(ep_or_port).get("sequences") or None
            ),
        )
        if hasattr(ep_or_port, "port"):
            client._fleet_endpoint = ep_or_port
        return client

    # Cached GPU info with TTL to avoid calling detect_gpus per-endpoint
    _gpu_cache = None
    _gpu_cache_time = 0
    _GPU_CACHE_TTL = 30  # seconds

    @classmethod
    def _get_cached_gpus(cls):
        """Return GPU info, cached for _GPU_CACHE_TTL seconds."""
        now = time.time()
        if cls._gpu_cache is not None and (now - cls._gpu_cache_time) < cls._GPU_CACHE_TTL:
            return cls._gpu_cache
        try:
            from bridge_common import detect_gpus
            cls._gpu_cache = detect_gpus()
            cls._gpu_cache_time = now
        except Exception as e:
            log.debug("GPU cache refresh failed: %s", e)
            cls._gpu_cache = []
            cls._gpu_cache_time = now
        return cls._gpu_cache

    @staticmethod
    def _model_size_b(model_name):
        """Best-effort model size in billions from names like Qwen-14B."""
        import re
        m = re.search(r"(\d+(?:\.\d+)?)\s*b\b", (model_name or "").lower())
        if not m:
            return 0.0
        try:
            return float(m.group(1))
        except ValueError:
            return 0.0

    @staticmethod
    def _load_slots(endpoint):
        cfg = getattr(endpoint, "load_config", None) or {}
        for key in ("max_num_seqs", "parallel", "np", "max-seqs"):
            val = cfg.get(key)
            try:
                if val:
                    return int(val)
            except (TypeError, ValueError):
                pass
        # Remote APIs do not expose llama.cpp/vLLM sequence flags. Their
        # independently serviceable request capacity is the configured
        # max_concurrent value (OpenRouter calls, generic OpenAI endpoints,
        # or the outer SDK runtime after its own native-team clamp).
        if str(getattr(endpoint, "engine", "") or "").lower() == "remote":
            try:
                return max(1, int(cfg.get("max_concurrent") or 1))
            except (TypeError, ValueError):
                pass
        return 1

    def _score_endpoint(self, endpoint, task_desc, capabilities=None,
                        task_type=None, model_tier=None):
        """Score an endpoint for a task. Higher is better.
        Uses both keyword matching and NLI classification (Round 6), taking the max."""
        score = 1.0
        cap_score = 0.0
        kw_score = 0.0
        nli_score = 0.0
        vram_score = 0.0
        ctx_score = 0.0

        task_type = (task_type or "").strip().lower()
        model_tier = (model_tier or "").strip().lower()
        effective_caps = [
            _canonical_capability(cap)
            for cap in (capabilities or [])
            if str(cap).strip()
        ]
        task_type_caps = {
            "plan": ["reasoning", "code"],
            "explore": ["code", "fast"],
            "implement": ["code", "tool_calling"],
            "test": ["code", "tool_calling", "fast"],
            "review": ["code", "fast"],
            "security": ["code", "reasoning"],
            "integrate": ["code", "reasoning", "tool_calling"],
        }
        for cap in task_type_caps.get(task_type, []):
            if cap not in effective_caps:
                effective_caps.append(cap)

        # Required/preferred capabilities. Missing caps are not hard-failures
        # because many locally loaded endpoints still register only "chat",
        # but matching caps are a strong positive routing signal.
        endpoint_caps = endpoint_effective_capabilities(endpoint)
        if effective_caps:
            for cap in effective_caps:
                if cap in endpoint_caps:
                    cap_score += 2.0

        # Keyword inference
        task_lower = task_desc.lower()
        for capability, keywords in _KEYWORD_MAP.items():
            if any(kw in task_lower for kw in keywords):
                if capability in endpoint_caps:
                    kw_score += 1.5

        # NLI task type classification (Round 6, fail-open). A task plan that
        # already supplies type/tier/capabilities is explicitly classified;
        # loading NLI again adds a multi-second cold start without changing
        # the routing decision. Keep NLI for genuinely free-form routing.
        explicit_routing_hints = bool(task_type or model_tier or capabilities)
        if not explicit_routing_hints:
            try:
                nli = self._get_nli_if_ready()
                if nli and nli.available:
                    nli_result = nli.classify_task_type(task_desc)
                    best_cap = nli_result.get("task_type", "chat")
                    nli_scores = nli_result.get("scores", {})
                    if best_cap in endpoint_caps:
                        # Weight by the NLI confidence
                        best_confidence = max(nli_scores.values()) if nli_scores else 0.5
                        nli_score = 1.5 * best_confidence
                        log.debug("NLI fleet routing: task_type=%s confidence=%.3f matched port=%d",
                                  best_cap, best_confidence, endpoint.port)
                    else:
                        # Check if any NLI-detected capability matches
                        for cap_label, cap_score_val in nli_scores.items():
                            # Map NLI label back to capability name
                            nli_cap_map = {
                                "coding and programming": "code",
                                "reasoning and analysis": "reasoning",
                                "quick simple response": "fast",
                                "tool execution and commands": "tool_calling",
                                "vision and image analysis": "vision",
                            }
                            mapped_cap = nli_cap_map.get(cap_label, "")
                            if mapped_cap in endpoint_caps and cap_score_val > 0.2:
                                nli_score = max(nli_score, 1.0 * cap_score_val)
            except Exception as e:
                log.debug("NLI fleet routing failed: %s", e)

        # Use the better of keyword and NLI scores
        task_score = max(kw_score, nli_score)

        # Phase 6.6: VRAM headroom across ALL GPUs the endpoint holds,
        # not just the primary. Previously only `endpoint.gpu_id` counted,
        # which underweighted multi-GPU tensor-parallel endpoints (their
        # free-VRAM was scored as though they only used one card).
        gpus = self._get_cached_gpus()
        endpoint_gpus = set(getattr(endpoint, "gpu_ids", None) or [endpoint.gpu_id])
        relevant = [g for g in gpus if g["id"] in endpoint_gpus]
        if relevant:
            total_free = sum(g["vram_total"] - g["vram_used"] for g in relevant)
            total_cap = sum(g["vram_total"] for g in relevant)
            free_pct = total_free / max(total_cap, 1)
            vram_score = free_pct * 0.5

        # Context preference must use what one request can consume. A
        # llama.cpp 64K launch split four ways is a 16K worker endpoint, not a
        # 64K long-context endpoint.
        request_context = endpoint_request_context(endpoint)
        if len(task_desc) > 500 and request_context > 16384:
            ctx_score = 0.5

        tier_score = 0.0
        slots = self._load_slots(endpoint)
        size_b = self._model_size_b(endpoint.model_name)
        name_l = (endpoint.model_name or "").lower()
        # Grow routing credit logarithmically with the endpoint's advertised
        # context instead of saturating at the old 64K/128K workstation tiers.
        # This distinguishes 272K, 500K, 1M, and larger endpoints without
        # letting context size alone dominate model quality and task fit.
        context_scale = math.log2(
            1.0 + max(0, int(request_context or 0)) / 16384.0
        )
        if model_tier in {"strong", "planner", "integrator", "long_context"}:
            tier_score += context_scale * 0.35
            tier_score += min(size_b / 30.0, 1.5) * 0.7
            if any(tok in name_l for tok in ("coder", "qwen", "deepseek", "mixtral")):
                tier_score += 0.4
        elif model_tier in {"fast", "cheap", "small", "worker", "many_slots"}:
            tier_score += min(slots / 8.0, 2.0) * 0.8
            if size_b and size_b <= 14:
                tier_score += 0.5
            if "fast" in endpoint.capabilities:
                tier_score += 0.5
        elif model_tier in {"balanced", "medium"}:
            tier_score += min(slots / 4.0, 1.0) * 0.3
            tier_score += context_scale * 0.15

        score += cap_score + task_score + vram_score + ctx_score + tier_score

        # Penalize error status
        if endpoint.status == "error":
            score *= 0.1

        log.debug("FLEET SCORE port=%d model=%s score=%.2f "
                  "(cap=%.1f kw=%.1f nli=%.1f task=%.1f vram=%.1f ctx=%.1f tier=%.1f)",
                  endpoint.port, endpoint.model_name, score,
                  cap_score, kw_score, nli_score, task_score, vram_score,
                  ctx_score, tier_score)
        return score


# ── Fleet Controller Delegation Helpers ────────────────────────

import re as _re


# CO-5: a model_tier should change BEHAVIOR, not just which endpoint is
# scored highest — otherwise on a single-endpoint fleet (the common case)
# tiering is inert. Map the tier to a sampling temperature so a "strong"
# task runs more deliberately (low temp) and a "fast" task more loosely.
_TIER_STRONG = {"strong", "planner", "integrator", "long_context", "reasoning"}
_TIER_FAST = {"fast", "cheap", "small", "worker", "many_slots", "quick"}
_TIER_BALANCED = {"balanced", "medium"}


def tier_behavior(model_tier):
    """Return behavioral knobs for a model_tier (CO-5). Currently a sampling
    ``temperature`` hint — strong→0.2 (deliberate), fast→0.55 (looser),
    balanced→0.4. Returns ``{}`` for empty/unknown so callers leave the
    Agent's own default untouched."""
    t = (model_tier or "").strip().lower()
    if t in _TIER_STRONG:
        return {"temperature": 0.2}
    if t in _TIER_FAST:
        return {"temperature": 0.55}
    if t in _TIER_BALANCED:
        return {"temperature": 0.4}
    return {}


def _extract_known_flags(args):
    """Extract fleet_controller-native parameters from a raw args string.

    Returns dict with optional keys: kv_cache_dtype, ctx_size,
    gpu_memory_utilization, max_num_seqs, plus always 'extra_args'
    containing the remainder after stripping matched flags.
    """
    result = {}
    remaining = args or ""

    # --cache-type-k and --cache-type-v → kv_cache_dtype
    k_match = _re.search(r'--cache-type-k\s+(\S+)', remaining)
    v_match = _re.search(r'--cache-type-v\s+(\S+)', remaining)
    if k_match or v_match:
        k_val = k_match.group(1) if k_match else None
        v_val = v_match.group(1) if v_match else None
        if k_val and v_val and k_val != v_val:
            result["kv_cache_dtype"] = f"K:{k_val},V:{v_val}"
        else:
            result["kv_cache_dtype"] = k_val or v_val
        # Strip matched flags from remaining (reverse order to preserve indices)
        for m in sorted([x for x in (v_match, k_match) if x],
                        key=lambda x: x.start(), reverse=True):
            remaining = remaining[:m.start()] + remaining[m.end():]

    # --ctx-size (llamacpp) or --max-model-len (vllm) → ctx_size
    for pat in (r'--ctx-size\s+(\d+)', r'--max-model-len\s+(\d+)'):
        m = _re.search(pat, remaining)
        if m:
            result["ctx_size"] = int(m.group(1))
            remaining = remaining[:m.start()] + remaining[m.end():]
            break

    # --gpu-memory-utilization → gpu_memory_utilization
    m = _re.search(r'--gpu-memory-utilization\s+([\d.]+)', remaining)
    if m:
        result["gpu_memory_utilization"] = float(m.group(1))
        remaining = remaining[:m.start()] + remaining[m.end():]

    # --parallel (llamacpp) or --max-num-seqs (vllm) → max_num_seqs
    for pat in (r'--parallel\s+(\d+)', r'--max-num-seqs\s+(\d+)'):
        m = _re.search(pat, remaining)
        if m:
            result["max_num_seqs"] = int(m.group(1))
            remaining = remaining[:m.start()] + remaining[m.end():]
            break

    result["extra_args"] = remaining.strip()
    return result


# ── Fleet Presets ─────────────────────────────────────────────

def _presets_path():
    # Use app root so fleet presets and UI presets share the same file
    return os.path.join(_APP_DIR, "presets.json")


def _read_presets():
    path = _presets_path()
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_presets(data):
    atomic_write_json(_presets_path(), data)


def _safe_int(value, default=None):
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value, default=None):
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _listify(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [v for v in value if v not in (None, "")]
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return [value]


def _canonical_capability(value):
    raw = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "coding": "code",
        "coder": "code",
        "programming": "code",
        "parallel_worker": "worker",
        "parallel_workers": "worker",
        "workers": "worker",
        "worker_capacity": "worker",
        "concurrency": "worker",
        "concurrent": "worker",
        "multimodal": "vision",
        "image": "vision",
        "images": "vision",
        "screenshot": "vision",
        "screenshots": "vision",
        "visual": "vision",
        "tool_calls": "tool_calling",
        "tools": "tool_calling",
        "function_calling": "tool_calling",
        "long_context": "long_context",
        "large_context": "long_context",
        "large_codebase": "long_context",
    }
    return aliases.get(raw, raw)


def _gpu_ids_from(value):
    out = []
    for part in _listify(value):
        for token in str(part).split(","):
            token = token.strip()
            if token.isdigit():
                out.append(int(token))
    return out


def _kv_cache_from_ui(k_type, v_type):
    k = str(k_type or "").strip()
    v = str(v_type or "").strip()
    if not k and not v:
        return ""
    if k and v and k.lower() != v.lower():
        return f"K:{k},V:{v}"
    return k or v


def _derive_capabilities(model, config=None):
    config = config or {}
    caps = {
        str(c).strip()
        for c in _listify(config.get("capabilities"))
        if str(c).strip()
    }
    caps.add("chat")
    text = " ".join(str(x or "") for x in (
        model,
        config.get("mmproj"),
        config.get("tool_parser"),
        config.get("extra_args"),
        config.get("args"),
    )).lower()
    if any(tok in text for tok in (
        "coder", "codestral", "deepseek-coder", "qwen", "granite", "code"
    )):
        caps.add("code")
    if any(tok in text for tok in (
        "vision", "vl", "llava", "mmproj", "gemma-3", "gemma3", "pixtral"
    )):
        caps.add("vision")
    if config.get("tool_parser") or config.get("uses_jinja"):
        caps.add("tool_calling")
    if _safe_int(config.get("max_num_seqs"), 1) >= 4:
        caps.add("many_slots")
        caps.add("worker")
    ctx = endpoint_request_context(config)
    if ctx and ctx >= 32768:
        caps.add("long_context")
    return sorted(normalize_endpoint_capabilities(
        config.get("engine"),
        caps,
        tool_parser=config.get("tool_parser"),
        uses_jinja=config.get("uses_jinja"),
    ))


def _normalize_model_config(model_cfg, *, name="", source=""):
    if not isinstance(model_cfg, dict):
        return None
    model = model_cfg.get("model") or model_cfg.get("model_name") or model_cfg.get("path")
    if not model:
        return None
    gpu_ids = _gpu_ids_from(model_cfg.get("gpu_ids") or model_cfg.get("gpu"))
    ctx_size = _safe_int(
        model_cfg.get("ctx_size")
        or model_cfg.get("context_length")
        or model_cfg.get("max_model_len"),
        8192,
    )
    max_num_seqs = _safe_int(
        model_cfg.get("max_num_seqs")
        or model_cfg.get("np")
        or model_cfg.get("parallel"),
        None,
    )
    out = {
        "name": name,
        "source": source,
        "engine": model_cfg.get("engine", "llamacpp"),
        "model": model,
        "port": _safe_int(model_cfg.get("port"), None),
        "gpu": ",".join(str(g) for g in gpu_ids) if gpu_ids else model_cfg.get("gpu", ""),
        "gpu_ids": gpu_ids,
        "ctx_size": ctx_size,
        "max_num_seqs": max_num_seqs,
        "kv_cache_dtype": model_cfg.get("kv_cache_dtype") or model_cfg.get("cache_dtype") or "",
        "gpu_memory_utilization": _safe_float(model_cfg.get("gpu_memory_utilization"), None),
        "mmproj": model_cfg.get("mmproj") or "",
        "tool_parser": model_cfg.get("tool_parser") or "",
        "args": model_cfg.get("args") or model_cfg.get("extra_args") or "",
        "responsibility_class": normalize_model_responsibility(
            model_cfg.get("responsibility_class")
        ),
    }
    for key in (
        "enforce_eager",
        "mm_processor_kwargs",
        "limit_mm_per_prompt",
        "reasoning",
        "trust_remote_code",
        "quantization",
        "prefix_caching",
        "host_memory_floor_mb",
        "stack",
    ):
        if key in model_cfg:
            out[key] = model_cfg[key]
    out["capabilities"] = _derive_capabilities(model, {**model_cfg, **out})
    return out


def _normalize_ui_llamacpp_preset(name, cfg):
    if not isinstance(cfg, dict):
        return None
    model = cfg.get("lc-model")
    if not model:
        return None
    return _normalize_model_config({
        "engine": "llamacpp",
        "model": model,
        "port": cfg.get("lc-port"),
        "gpu": cfg.get("lc-gpu"),
        "ctx_size": cfg.get("lc-ctx"),
        "max_num_seqs": cfg.get("lc-np"),
        "kv_cache_dtype": _kv_cache_from_ui(cfg.get("lc-cache-k"), cfg.get("lc-cache-v")),
        "args": cfg.get("lc-extra") or "",
        "tool_parser": "llamacpp-jinja" if cfg.get("lc-tool-parser") else "",
        "mmproj": cfg.get("lc-mmproj") or "",
        "responsibility_class": cfg.get("lc-responsibility") or "auxiliary",
    }, name=name, source="ui:llamacpp")


def _normalize_ui_vllm_preset(name, cfg):
    if not isinstance(cfg, dict):
        return None
    model = cfg.get("model") or cfg.get("vl-model")
    if not model:
        return None
    return _normalize_model_config({
        "engine": "vllm",
        "model": model,
        "port": cfg.get("port") or cfg.get("vl-port"),
        "gpu": cfg.get("gpu") or cfg.get("vl-gpu"),
        "ctx_size": cfg.get("max-len") or cfg.get("ctx") or cfg.get("vl-max-len"),
        "max_num_seqs": cfg.get("max-seqs") or cfg.get("np") or cfg.get("vl-max-seqs"),
        "kv_cache_dtype": cfg.get("cache-dtype") or cfg.get("vl-cache-dtype"),
        "gpu_memory_utilization": cfg.get("gpu-mem") or cfg.get("vl-gpu-mem"),
        "tool_parser": cfg.get("tool-parser") or cfg.get("vl-tool-parser") or "",
        "args": cfg.get("extra") or cfg.get("vl-extra") or "",
        "mmproj": cfg.get("mmproj") or "",
        "responsibility_class": cfg.get("vl-responsibility") or "auxiliary",
    }, name=name, source="ui:vllm")


def _preset_record(name, models, *, source, roles=None, raw=None):
    models = [m for m in models if m]
    caps = sorted({cap for m in models for cap in m.get("capabilities", [])})
    return {
        "name": name,
        "source": source,
        "type": "fleet" if len(models) > 1 or roles else "single",
        "roles": roles or {},
        "capabilities": caps,
        "models": models,
        "raw": raw or {},
    }


def _read_db_presets():
    try:
        from agent.agent_memory import store
        return store.preset_list()
    except Exception as e:
        log.debug("fleet preset DB read skipped: %s", e)
        return []


def list_fleet_presets():
    """Return all known presets in a normalized model/role shape."""
    records = []
    data = _read_presets()
    if isinstance(data, dict):
        for group, group_presets in data.items():
            if group in {"llamacpp", "vllm"} and isinstance(group_presets, dict):
                for name, cfg in group_presets.items():
                    model = (
                        _normalize_ui_llamacpp_preset(name, cfg)
                        if group == "llamacpp"
                        else _normalize_ui_vllm_preset(name, cfg)
                    )
                    if model:
                        records.append(_preset_record(name, [model], source=f"ui:{group}", raw=cfg))
                continue
            if isinstance(group_presets, dict) and isinstance(group_presets.get("models"), list):
                norm = [
                    _normalize_model_config(m, name=str(group), source="app:fleet")
                    for m in group_presets.get("models", [])
                ]
                records.append(_preset_record(
                    str(group), norm, source="app:fleet",
                    roles=group_presets.get("roles") or {},
                    raw=group_presets,
                ))

    for row in _read_db_presets():
        name = str(row.get("name") or "").strip()
        cfg = row.get("config") or {}
        if not name or not isinstance(cfg, dict):
            continue
        if isinstance(cfg.get("models"), list):
            models = [
                _normalize_model_config(m, name=name, source="db:fleet")
                for m in cfg.get("models", [])
            ]
            records.append(_preset_record(
                name, models, source="db:fleet",
                roles=cfg.get("roles") or {},
                raw=cfg,
            ))
        else:
            model = _normalize_model_config(cfg, name=name, source="db:single")
            if model:
                records.append(_preset_record(name, [model], source="db:single", raw=cfg))
    return records


def _find_fleet_preset(name):
    wanted = str(name or "").strip()
    records = list_fleet_presets()
    for rec in records:
        if rec["name"] == wanted:
            return rec
    for rec in records:
        if f"{rec['source']}:{rec['name']}" == wanted:
            return rec
    return None


def _persist_db_preset_port_remap(preset, port_remap):
    if not port_remap or preset.get("source") != "db:fleet":
        return False
    raw = dict(preset.get("raw") or {})
    models = raw.get("models")
    if not isinstance(models, list):
        return False
    changed = False
    new_models = []
    for model in models:
        if not isinstance(model, dict):
            new_models.append(model)
            continue
        updated = dict(model)
        mapped = port_remap.get(str(updated.get("port")))
        if mapped is not None:
            updated["port"] = mapped
            changed = True
        new_models.append(updated)
    raw["models"] = new_models
    roles = raw.get("roles")
    if isinstance(roles, dict):
        new_roles = dict(roles)
        for role, role_port in list(new_roles.items()):
            mapped = port_remap.get(str(role_port))
            if mapped is not None:
                new_roles[role] = mapped
                changed = True
        raw["roles"] = new_roles
    if not changed:
        return False
    try:
        from agent.agent_memory import store
        store.preset_save(preset["name"], raw)
        log.info(
            "FLEET PRESET LOAD persisted port remap name=%s remap=%s",
            preset["name"], port_remap,
        )
        return True
    except Exception as e:  # noqa: BLE001
        log.warning(
            "FLEET PRESET LOAD could not persist port remap name=%s: %s",
            preset.get("name"), e,
        )
        return False


def select_fleet_preset(task_description="", required_capabilities=None,
                        required_roles=None):
    required = {
        _canonical_capability(c)
        for c in _listify(required_capabilities)
        if str(c).strip()
    }
    roles = {
        str(r).strip().lower()
        for r in _listify(required_roles)
        if str(r).strip()
    }
    text = str(task_description or "").lower()
    if any(tok in text for tok in ("vision", "image", "screenshot", "visual", "mmproj", "multimodal")):
        required.add("vision")
    if any(tok in text for tok in ("code", "coder", "coding", "program", "website", "files")):
        required.add("code")
    if any(tok in text for tok in ("parallel", "concurrent", "subagent", "workers", "fleet")):
        required.add("worker")
    if any(tok in text for tok in ("long context", "large repo", "large codebase")):
        required.add("long_context")

    best = None
    best_score = -1
    best_eligible = None
    best_eligible_score = -1
    candidates = []
    for rec in list_fleet_presets():
        caps = {_canonical_capability(c) for c in rec.get("capabilities", [])}
        rec_roles = {str(r).lower() for r in (rec.get("roles") or {}).keys()}
        missing_caps = sorted(required - caps)
        missing_roles = sorted(roles - rec_roles)
        eligible = not missing_caps and not missing_roles
        score = 10 * len(required & caps) + 8 * len(roles & rec_roles)
        if required and not missing_caps:
            score += 25
        if roles and not missing_roles:
            score += 20
        score += min(len(rec.get("models") or []), 4)
        candidates.append({
            "name": rec.get("name"),
            "source": rec.get("source"),
            "score": score,
            "eligible": eligible,
            "missing_capabilities": missing_caps,
            "missing_roles": missing_roles,
            "capabilities": sorted(caps),
            "roles": sorted(rec_roles),
        })
        if score > best_score:
            best_score = score
            best = rec
        if eligible and score > best_eligible_score:
            best_eligible_score = score
            best_eligible = rec
    recommended = best_eligible if (required or roles) else best
    status = "ok" if recommended else ("no_match" if best else "empty")
    return {
        "status": status,
        "recommended": recommended,
        "score": best_eligible_score if recommended is best_eligible else best_score,
        "best_candidate": best,
        "best_candidate_score": best_score,
        "required_capabilities": sorted(required),
        "required_roles": sorted(roles),
        "candidates": sorted(
            candidates,
            key=lambda item: (item["eligible"], item["score"]),
            reverse=True,
        )[:10],
    }


def load_fleet_preset(name):
    """Load a fleet preset: start all models via fleet_controller.load_model().

    Delegates to the fleet controller so every model gets the full set of
    safety guards (VRAM preflight, port TOCTOU protection, GPU UUID resolution,
    command sanitization, rotor coherence probe, etc.).
    """
    log.info("FLEET PRESET LOAD name=%s", name)
    t0 = time.perf_counter()

    preset = _find_fleet_preset(name)
    if not preset:
        return {"status": "error", "message": f"Fleet preset '{name}' not found"}

    models = preset.get("models", [])
    if not models:
        return {"status": "error", "message": "Preset has no models"}

    from shared import fleet_controller as fc
    from shared.ports import FLEET_PORT_MAX, FLEET_PORT_MIN

    results = {"started": 0, "ready": 0, "loading": 0, "errors": 0, "models": []}
    port_remap = {}

    for m in models:
        engine = m.get("engine", "llamacpp")
        model = m.get("model", "")
        requested_port = _safe_int(m.get("port"), None)
        port = requested_port
        if requested_port is not None and not (FLEET_PORT_MIN <= requested_port <= FLEET_PORT_MAX):
            log.warning(
                "FLEET PRESET LOAD port %s outside active fleet range %s-%s; "
                "auto-allocating a valid port",
                requested_port, FLEET_PORT_MIN, FLEET_PORT_MAX,
            )
            port = None
        # Prefer gpu_ids list (new format), fall back to gpu (old format)
        gpu = m.get("gpu_ids") or m.get("gpu", 0)
        args = m.get("args", "")
        caps = m.get("capabilities", ["chat"])

        # Extract structured flags from args string; prefer explicit preset
        # fields (new format) over flags embedded in args (old format).
        extracted = _extract_known_flags(args)

        log.info("FLEET PRESET LOAD starting %s engine=%s port=%s gpu=%s",
                 model, engine, port, gpu)

        try:
            r = fc.load_model(
                model=model,
                engine=engine,
                gpu=gpu,
                port=port,
                capabilities=caps,
                ctx_size=m.get("ctx_size", extracted.get("ctx_size", 8192)),
                kv_cache_dtype=m.get("kv_cache_dtype") or extracted.get("kv_cache_dtype"),
                runtime_build=m.get("runtime_build", "auto"),
                enforce_eager=bool(m.get("enforce_eager", False)),
                gpu_memory_utilization=(
                    m.get("gpu_memory_utilization")
                    if m.get("gpu_memory_utilization") is not None
                    else extracted.get("gpu_memory_utilization", 0.90)
                ),
                max_num_seqs=(
                    m.get("max_num_seqs")
                    if m.get("max_num_seqs") is not None
                    else extracted.get("max_num_seqs")
                ),
                mmproj=m.get("mmproj") or None,
                mm_processor_kwargs=m.get("mm_processor_kwargs"),
                limit_mm_per_prompt=m.get("limit_mm_per_prompt"),
                extra_args=extracted["extra_args"],
                tool_parser=m.get("tool_parser") or None,
                reasoning=m.get("reasoning", "auto"),
                trust_remote_code=bool(m.get("trust_remote_code", False)),
                quantization=m.get("quantization"),
                prefix_caching=bool(m.get("prefix_caching", False)),
                host_memory_floor_mb=m.get("host_memory_floor_mb"),
                stack=bool(m.get("stack", False)),
                responsibility_class=m.get("responsibility_class", "auxiliary"),
                wait_health=True,
            )
        except fc.FleetLoadError as e:
            log.error("FLEET PRESET LOAD failed model=%s: %s", model, e)
            results["errors"] += 1
            results["models"].append({
                "port": port, "model": model,
                "status": "error", "error": str(e),
            })
            continue
        except Exception as e:
            log.error("FLEET PRESET LOAD unexpected model=%s: %s", model, e, exc_info=True)
            results["errors"] += 1
            results["models"].append({
                "port": port, "model": model,
                "status": "error", "error": str(e),
            })
            continue

        results["started"] += 1
        status = r.get("status", "loading")
        actual_port = r.get("port", port)
        if requested_port is not None and actual_port != requested_port:
            port_remap[str(requested_port)] = actual_port
        if status == "ready":
            results["ready"] += 1
            log.info("FLEET PRESET LOAD model ready port=%s", actual_port)
        else:
            results["loading"] += 1
            log.warning("FLEET PRESET LOAD health timeout port=%s", actual_port)
        results["models"].append({
            "port": actual_port,
            "requested_port": requested_port,
            "model": r.get("model", model),
            "status": status,
        })

    elapsed = (time.perf_counter() - t0) * 1000
    log.info("FLEET PRESET LOAD complete name=%s models=%d ready=%d errors=%d [%.0fms]",
             name, len(models), results["ready"], results["errors"], elapsed)
    if results["errors"] and not results["started"]:
        results["status"] = "error"
        results["ok"] = False
        errors = [m.get("error") for m in results["models"] if m.get("error")]
        results["error"] = errors[0] if errors else "Preset load failed"
    elif results["errors"]:
        results["status"] = "partial"
        results["ok"] = False
        errors = [m.get("error") for m in results["models"] if m.get("error")]
        results["error"] = errors[0] if errors else "One or more preset models failed"
    elif results["loading"]:
        results["status"] = "loading"
        results["ok"] = True
    else:
        results["status"] = "ok"
        results["ok"] = True
    roles = dict(preset.get("roles") or {})
    if port_remap:
        for role, role_port in list(roles.items()):
            mapped = port_remap.get(str(role_port))
            if mapped is not None:
                roles[role] = mapped
        results["port_remap"] = port_remap
        results["port_remap_persisted"] = _persist_db_preset_port_remap(preset, port_remap)
    results["roles"] = roles
    results["source"] = preset.get("source")
    return results


def save_fleet_preset(name, models=None):
    """Save current fleet as a preset. If models not provided, uses current fleet state."""
    if models is None:
        endpoints = fleet.list_active()
        models = []
        for ep in endpoints:
            ep_gpus = list(ep.gpu_ids) if ep.gpu_ids else [ep.gpu_id]
            cfg = dict(ep.load_config or {})
            cfg.update({
                "engine": ep.engine, "model": ep.model_name,
                "port": ep.port,
                "gpu": ",".join(str(g) for g in ep_gpus),
                "gpu_ids": ep_gpus,
                "ctx_size": cfg.get("ctx_size", ep.context_length),
                "kv_cache_dtype": cfg.get("kv_cache_dtype", ep.kv_cache_dtype),
                "tool_parser": cfg.get("tool_parser", ep.tool_parser),
                "uses_jinja": cfg.get("uses_jinja", ep.uses_jinja),
            })
            caps = set(ep.capabilities or [])
            caps.update(_derive_capabilities(ep.model_name, cfg))
            cfg["capabilities"] = sorted(caps)
            models.append(cfg)

    log.info("FLEET PRESET SAVE name=%s models=%d", name, len(models))
    presets = _read_presets()
    presets[name] = {"type": "fleet", "models": models}
    _write_presets(presets)
    return {"status": "ok", "message": f"Fleet preset '{name}' saved ({len(models)} models)"}


def unload_fleet():
    """Stop all fleet services and clear registry.

    Delegates to fleet_controller.unload_model() per endpoint so each gets
    fuser -k port cleanup and _wait_port_free() for clean reloads.
    """
    endpoints = fleet.list_active()
    log.info("FLEET UNLOAD starting endpoints=%d", len(endpoints))

    from shared import fleet_controller as fc
    for ep in endpoints:
        try:
            fc.unload_model(port=ep.port)
            log.info("FLEET UNLOAD stopped port=%d model=%s", ep.port, ep.model_name)
        except Exception as e:
            log.error("FLEET UNLOAD failed port=%d: %s", ep.port, e)

    log.info("FLEET UNLOAD complete")
    return {"status": "ok"}


# ── Singleton ─────────────────────────────────────────────────

fleet = FleetRegistry()


# ── Tool Registration ─────────────────────────────────────────

from agent.agent_tools import register_tool  # noqa: E402


@register_tool(
    "fleet_status",
    "List all loaded models in the fleet with their capabilities, GPU, VRAM, "
    "context length, and health status.",
    category="fleet",
)
def _fleet_status() -> str:
    endpoints = fleet.list_active()
    if not endpoints:
        return "No models loaded in the fleet. Use fleet_load_model or fleet_load_preset."
    lines = []
    for ep in endpoints:
        cfg = getattr(ep, "load_config", None) or {}
        context_contract = endpoint_context_contract(ep)
        slots = int(context_contract["sequences"] or 1)
        total_ctx = int(context_contract["total_context"] or 0)
        per_slot_ctx = int(context_contract["per_request_context"] or 0)
        advertised_request_ctx = int(
            context_contract.get("advertised_per_request_context")
            or per_slot_ctx
        )
        transport_ctx_cap = int(
            context_contract.get("transport_context_limit") or 0
        )
        vram_mb = _safe_int(getattr(ep, "vram_mb", 0), 0) or 0
        vram_text = f"{vram_mb}MB" if vram_mb > 0 else "unknown"
        base_url = _endpoint_base_url(ep, ep.engine)
        openai_base_url = (
            base_url if base_url.rstrip("/").endswith("/v1")
            else base_url.rstrip("/") + "/v1"
        )
        mmproj = str(cfg.get("mmproj") or getattr(ep, "mmproj", "") or "")
        tool_parser = (
            str(getattr(ep, "tool_parser", "") or "")
            or str(cfg.get("tool_parser") or "")
        )
        context_semantics = str(context_contract["semantics"] or "unknown")
        lines.append(f"  port={ep.port} engine={ep.engine} model={ep.model_name} "
                     f"base_url={base_url} openai_base_url={openai_base_url} "
                     f"status={ep.status} gpu={ep.gpu_id} vram={vram_text} "
                     f"total_ctx={total_ctx} slots={slots} "
                     f"advertised_request_ctx={advertised_request_ctx} "
                     f"per_slot_ctx={per_slot_ctx} "
                     f"transport_ctx_cap={transport_ctx_cap} "
                     f"context_semantics={context_semantics} "
                     f"ctx={total_ctx} mmproj={bool(mmproj)} "
                     f"mmproj_path={mmproj or 'none'} "
                     f"tool_parser={tool_parser or 'none'} caps={ep.capabilities}")
    return f"{len(endpoints)} model(s) in fleet:\n" + "\n".join(lines)


@register_tool(
    "fleet_load_model",
    "Load a model into the fleet. The orchestrator must make every decision "
    "explicitly — the bridge does not auto-pick GPUs or auto-detect tool "
    "formats. "
    "engine: 'llamacpp' or 'vllm'. "
    "model: filename (GGUF) or HF model name. port: inference port. "
    "gpu: REQUIRED. GPU index as string — '0' for single GPU, '0,1' for "
    "multi-GPU tensor-parallel (both engines). "
    "args: extra engine arguments (e.g. '--cache-type-k q4_0 --n-predict 512'). "
    "capabilities: comma-separated (chat,code,reasoning,fast,tool_calling,vision). "
    "mmproj: optional path to a multimodal projection file for vision models "
    "(llama.cpp only). "
    "tool_parser: OPTIONAL. For vLLM this is the --tool-call-parser value "
    "(e.g. 'hermes', 'qwen3_coder', 'llama3_json', 'mistral'). For llama.cpp, "
    "any non-empty value enables --jinja --reasoning auto. Omit or pass "
    "empty string to load without tool-calling flags. "
    "runtime_build: llama.cpp binary selector (auto, stock, buun, rotor, "
    "or prism). Use prism for Prism Bonsai ternary GGUFs.",
    category="fleet",
    parallel_safe=False,
)
def _fleet_load_model(engine: str, model: str, port: int = 8080,
                      gpu: str = "", args: str = "",
                      capabilities: str = "chat",
                      mmproj: str = "",
                      tool_parser: str = "",
                      runtime_build: str = "auto") -> str:
    """Delegate to fleet_controller.load_model() which provides VRAM preflight,
    port TOCTOU protection, GPU UUID resolution, command sanitization, rotor
    coherence probing, and all other safety guards."""
    # Explicit GPU required — back-compat with int form for agents that
    # remember the old int type, but no default auto-pick.
    if isinstance(gpu, int):
        gpu = str(gpu)
    parts = [p.strip() for p in str(gpu).split(",") if p.strip()] if isinstance(gpu, str) else []
    if not parts or not all(p.isdigit() for p in parts):
        return json.dumps({
            "status": "error",
            "message": (
                f"gpu must be explicitly specified as int or string like "
                f"'0' or '0,1' — got {gpu!r}. The bridge does not auto-pick."
            ),
        })
    # Canonicalize for fleet_controller
    gpu = ",".join(p.strip() for p in parts)
    caps = [c.strip() for c in capabilities.split(",") if c.strip()]
    log.info("FLEET_LOAD engine=%s model=%s port=%d gpu=%s caps=%s mmproj=%s tool_parser=%s",
             engine, model, port, gpu, caps, mmproj or "(none)",
             tool_parser or "(none)")

    # Extract structured parameters from args string
    extracted = _extract_known_flags(args)

    from shared import fleet_controller as fc
    try:
        result = fc.load_model(
            model=model,
            engine=engine,
            gpu=gpu,
            port=port,
            capabilities=caps,
            ctx_size=extracted.get("ctx_size", 8192),
            kv_cache_dtype=extracted.get("kv_cache_dtype"),
            gpu_memory_utilization=extracted.get("gpu_memory_utilization", 0.90),
            max_num_seqs=extracted.get("max_num_seqs"),
            mmproj=mmproj or None,
            extra_args=extracted["extra_args"],
            tool_parser=tool_parser or None,
            runtime_build=runtime_build,
            wait_health=True,
        )
    except fc.FleetLoadError as e:
        return json.dumps({"status": "error", "message": str(e)})
    except Exception as e:
        log.error("FLEET_LOAD unexpected: %s", e, exc_info=True)
        return json.dumps({"status": "error", "message": f"internal: {e}"})

    health = "ready" if result.get("status") == "ready" else "loading (timeout)"
    return json.dumps({
        "status": "ok",
        "port": result.get("port", port),
        "model": result.get("model", model),
        "health": health,
        "engine": result.get("engine", engine),
        "gpu": result.get("gpu"),
    })


@register_tool(
    "fleet_unload_model",
    "Stop a model and remove it from the fleet by port number.",
    category="fleet",
    parallel_safe=False,
)
def _fleet_unload_model(port: int) -> str:
    """Delegate to fleet_controller.unload_model() for proper port cleanup
    (fuser -k, _wait_port_free) and VRAM drain."""
    log.info("FLEET_UNLOAD port=%d", port)
    from shared import fleet_controller as fc
    try:
        fc.unload_model(port=port)
        return f"Model on port {port} unloaded from fleet."
    except fc.FleetLoadError as e:
        return f"Unload failed for port {port}: {e}"
    except Exception as e:
        log.warning("FLEET_UNLOAD unexpected port=%d: %s", port, e)
        return f"Port {port} unload encountered an error: {e}"


@register_tool(
    "fleet_list_presets",
    "List saved model/fleet presets from both preset stores. Returns normalized "
    "models, roles, capabilities, ports, context length, and sequence counts so "
    "the orchestrator can decide whether a task needs a vision, worker, strong, "
    "or long-context fleet.",
    category="fleet",
)
def _fleet_list_presets() -> str:
    return json.dumps({"presets": list_fleet_presets()})


@register_tool(
    "fleet_select_preset",
    "Select the best saved preset for a task without loading it. The agent can "
    "pass a task description plus optional comma-separated required_capabilities "
    "or required_roles. Returns the recommended preset record.",
    category="fleet",
)
def _fleet_select_preset(task_description: str = "",
                         required_capabilities: str = "",
                         required_roles: str = "") -> str:
    return json.dumps(select_fleet_preset(
        task_description=task_description,
        required_capabilities=required_capabilities,
        required_roles=required_roles,
    ))


@register_tool(
    "fleet_load_preset",
    "Load a saved fleet preset (starts all models defined in it). "
    "Use fleet_list_presets or fleet_select_preset first so the orchestrator "
    "loads a named preset instead of manually choosing raw models.",
    category="fleet",
    parallel_safe=False,
)
def _fleet_load_preset(name: str) -> str:
    result = load_fleet_preset(name)
    return json.dumps(result)


@register_tool(
    "fleet_save_preset",
    "Save the current fleet configuration as a named preset for future use.",
    category="fleet",
    parallel_safe=False,
)
def _fleet_save_preset(name: str) -> str:
    result = save_fleet_preset(name)
    return json.dumps(result)


_model_router = None
_model_router_lock = threading.Lock()


def _get_model_router():
    global _model_router
    if _model_router is None:
        with _model_router_lock:
            if _model_router is None:
                _model_router = ModelRouter(fleet)
    return _model_router


@register_tool(
    "fleet_route",
    "Ask the router which model is best for a given task. "
    "Returns the recommended port and model name.",
    category="fleet",
)
def _fleet_route(task_description: str) -> str:
    endpoints = fleet.list_active()
    if not endpoints:
        return "No models in fleet. Load models first."
    router = _get_model_router()
    client = router.route(task_description)
    # RM-03: parse the port robustly. The naive ``split(":")[-1]`` crashed with
    # ValueError on a remote-engine proxy URL like
    # ``http://localhost:10090/api/remote/proxy/9100`` (the trailing path after
    # the netloc port). Prefer the remote proxy vport from the path; otherwise
    # use the netloc port.
    import re as _re
    from urllib.parse import urlparse as _urlparse
    base_url = getattr(client, "base_url", "") or ""
    port = None
    m = _re.search(r"/api/remote/proxy/(\d+)", base_url)
    if m:
        port = int(m.group(1))
    else:
        try:
            port = _urlparse(base_url).port
        except (ValueError, TypeError):
            port = None
    if port is None:
        return f"Recommended endpoint: {base_url} (could not parse a fleet port)"
    ep = fleet.get(port)
    if ep:
        return (f"Recommended: port={port} model={ep.model_name} "
                f"engine={ep.engine} caps={ep.capabilities}")
    return f"Recommended: port={port} (no fleet info available)"


# ── Model Discovery ─────────────────────────────────────────

def _normalize_model_path(value):
    return str(value or "").strip().rstrip("/")


def _model_basename(path):
    path = _normalize_model_path(path)
    return os.path.basename(path) if path else ""


def _looks_like_mmproj(path):
    name = _model_basename(path).lower()
    return "mmproj" in name or "projector" in name


def _loaded_model_index():
    """Index active fleet endpoints by full path and basename."""
    by_path = {}
    by_name = {}
    for ep in fleet.list_active():
        cfg = getattr(ep, "load_config", {}) or {}
        path = _normalize_model_path(cfg.get("model") or ep.model_name)
        name = _model_basename(path) or ep.model_name
        record = {
            "filename": name,
            "path": path,
            "size_gb": 0.0,
            "engine": ep.engine,
            "type": "loaded",
            "loaded": True,
            "loadable": True,
            "port": ep.port,
            "status": ep.status,
            "capabilities": list(getattr(ep, "capabilities", []) or []),
            "context_length": getattr(ep, "context_length", 0),
        }
        if path:
            by_path[path] = record
        if name:
            by_name[name] = record
    return by_path, by_name


def _model_record(path, engine, loaded_by_path, loaded_by_name):
    path = _normalize_model_path(path)
    name = _model_basename(path)
    ext = os.path.splitext(name)[1].lower()
    is_mmproj = engine == "llamacpp" and ext == ".gguf" and _looks_like_mmproj(path)
    loaded_record = loaded_by_path.get(path) or loaded_by_name.get(name)
    if loaded_record:
        record = dict(loaded_record)
        record.update({
            "filename": name or record.get("filename", ""),
            "path": path or record.get("path", ""),
            "engine": engine,
            "loaded": True,
        })
        return record
    if engine == "llamacpp":
        model_type = "mmproj" if is_mmproj else "gguf"
        engine_hint = "llamacpp-mmproj" if is_mmproj else "llamacpp"
        loadable = not is_mmproj
    else:
        model_type = "safetensors-dir"
        engine_hint = "vllm"
        loadable = True
    return {
        "filename": name + ("/" if engine == "vllm" and name and not name.endswith("/") else ""),
        "path": path,
        "size_gb": 0.0,
        "engine": engine_hint,
        "type": model_type,
        "loaded": False,
        "loadable": loadable,
    }


def discover_available_models():
    """Discover local models using the same WSL-aware scanners as the UI."""
    loaded_by_path, loaded_by_name = _loaded_model_index()
    results_by_key = {}

    def add(record):
        key = record.get("path") or record.get("filename")
        if not key:
            return
        existing = results_by_key.get(key)
        if existing and existing.get("loaded") and not record.get("loaded"):
            return
        results_by_key[key] = record

    try:
        from llama.models import list_models as list_llama_models
        for path in list_llama_models():
            add(_model_record(path, "llamacpp", loaded_by_path, loaded_by_name))
    except Exception as e:  # noqa: BLE001 - discovery must degrade gracefully
        log.warning("llama model discovery failed: %s", e)

    try:
        from vllm_services.models import list_models as list_vllm_models
        for path in list_vllm_models():
            add(_model_record(path, "vllm", loaded_by_path, loaded_by_name))
    except Exception as e:  # noqa: BLE001 - discovery must degrade gracefully
        log.warning("vLLM model discovery failed: %s", e)

    for record in loaded_by_path.values():
        add(record)

    results = list(results_by_key.values())
    results.sort(key=lambda m: (
        0 if m.get("loaded") else 1,
        str(m.get("engine", "")),
        str(m.get("filename", "")).lower(),
        str(m.get("path", "")).lower(),
    ))
    return results


@register_tool(
    "discover_models",
    "Scan the models directory to see what models are available to load. "
    "Shows filename, size, recommended engine (llamacpp/vllm), and whether "
    "each model is already loaded. Use fleet_load_model to load one.",
    category="fleet",
)
def _discover_models() -> str:
    models = discover_available_models()
    if not models:
        return "No model files found in the models directory."

    loaded_count = sum(1 for m in models if m["loaded"])
    lines = [f"{len(models)} model(s) found ({loaded_count} loaded):"]
    for m in models:
        status = " [LOADED]" if m["loaded"] else ""
        blocked = "" if m.get("loadable", True) else " [PROJECTOR: use as mmproj]"
        path = m.get("path") or m["filename"]
        lines.append(
            f"  {m['filename']} ({m['size_gb']}GB, engine={m['engine']})"
            f"{status}{blocked} path={path}"
        )

    # Show GPU info for informed loading decisions
    try:
        from bridge_common import detect_gpus
        gpus = detect_gpus()
        if gpus:
            lines.append("\nGPU VRAM:")
            for g in gpus:
                free = g["vram_total"] - g["vram_used"]
                lines.append(f"  GPU {g['id']}: {g['name']} — "
                             f"{free}MB free / {g['vram_total']}MB total")
    except Exception:
        pass

    return "\n".join(lines)
