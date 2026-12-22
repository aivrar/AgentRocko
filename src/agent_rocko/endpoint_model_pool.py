"""Explicit API routes for the shared harness; no scheduler or fallback policy."""

from __future__ import annotations

from contextlib import contextmanager
from copy import copy
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit
import ipaddress
import threading
import math
import time

from .bounded_json import loads_bounded_json
from .endpoint_configuration import normalize_endpoint_configurations, normalize_endpoint_transport
from .lm_studio_transport import LMStudioWindowsBridge
from .log_failure_note import note_failure
from .route_call_line import RouteCallLine
from .model_provider import ModelProviderError, ModelRoute, ModelRouteBusy, OpenAICompatibleModelAdapter


POOL_ROLES = ["orchestrator", "planner", "worker", "coder", "researcher", "reviewer",
              "browser", "media", "auxiliary", "verification"]


class _EndpointTransport:
    def __init__(self, route, configuration):
        self.configuration = normalize_endpoint_transport(configuration, route)
        self.port = urlsplit(route.endpoint).port or 80
        self._lock = threading.RLock()
        self._bridge = None
        self._closed = False

    def endpoint(self):
        return self.endpoint_with_control(check_active=lambda: None, deadline=float("inf"))

    def endpoint_with_control(self, *, check_active, deadline):
        while True:
            check_active()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ModelProviderError("timeout", "Endpoint bridge deadline expired")
            if self._lock.acquire(timeout=min(0.05, remaining)):
                break
        start_failure = None
        try:
            check_active()
            if self._closed:
                raise ModelProviderError("transport_error", "Endpoint transport has stopped")
            if self._bridge is None:
                try:
                    self._bridge = LMStudioWindowsBridge(self.configuration["windows_python"], self.port)
                except (OSError, RuntimeError, ValueError) as noted:
                    start_failure = noted
                    raise ModelProviderError("transport_error", "Windows loopback bridge is unavailable; check its local setup") from None
            bridge = self._bridge
        finally:
            self._lock.release()
            if start_failure is not None:
                note_failure("endpoint_model_pool.bridge_start_failed",
                             "The Windows loopback bridge could not be started; the model call failed as a transport error.",
                             component="endpoint_model_pool",
                             error=start_failure, code="bridge_unavailable", kind="network")
        try:
            endpoint = bridge.endpoint_with_control(check_active=check_active, deadline=deadline)
        except (OSError, RuntimeError, ValueError) as noted:
            check_active()
            if time.monotonic() < deadline:  # The caller's own deadline running out is not a bridge failure.
                note_failure("endpoint_model_pool.bridge_ready_failed",
                             "The Windows loopback bridge did not become ready; the model call failed as a transport error.",
                             component="endpoint_model_pool",
                             error=noted, code="bridge_not_ready", kind="network")
            raise ModelProviderError("transport_error", "Windows loopback bridge could not become ready") from None
        check_active()
        parsed = urlsplit(endpoint)
        try:
            address = ipaddress.ip_address(parsed.hostname or "")
            valid = (parsed.scheme == "http" and address.is_private and not address.is_unspecified
                     and not address.is_multicast and not parsed.username and not parsed.password
                     and parsed.path in {"", "/"} and not parsed.query and not parsed.fragment
                     and parsed.port is not None)
        except ValueError:
            valid = False
        if not valid:
            raise ModelProviderError("privacy_violation", "Windows loopback bridge binding is invalid")
        return endpoint

    def stop(self):
        with self._lock:
            self._closed = True
            if self._bridge is not None:
                self._bridge.stop()
                self._bridge = None


class EndpointTransportOwner:
    """Own API relays only; never acquire or unload a model residency lease."""
    participant_id = "model-provider-endpoint-transports"

    def __init__(self):
        self._lock = threading.RLock()
        self._discovery = threading.Lock()
        self._transports = set()
        self._closed = False

    def create(self, route, configuration):
        transport = _EndpointTransport(route, configuration)
        with self._lock:
            if self._closed:
                raise RuntimeError("Endpoint transports are stopping")
            # At most 32 saved routes plus one explicit discovery request.
            if len(self._transports) >= 33:
                raise ModelProviderError("capacity_exhausted", "Endpoint transport ownership is at capacity")
            self._transports.add(transport)
        return transport

    def release(self, transport):
        with self._lock:
            if transport not in self._transports:
                return
        # A potentially slow exact-child stop must not block new admission checks.
        transport.stop()
        with self._lock:
            self._transports.discard(transport)

    @contextmanager
    def one_request(self, route, configuration):
        if not self._discovery.acquire(blocking=False):
            raise ModelProviderError("capacity_exhausted", "A Windows endpoint discovery request is already active")
        transport = None
        try:
            transport = self.create(route, configuration)
            yield transport
        finally:
            try:
                if transport is not None:
                    self.release(transport)
            finally:
                self._discovery.release()

    def stop(self):
        with self._lock:
            self._closed = True
            pending = tuple(self._transports)
        failed = False
        for position, transport in enumerate(pending):
            try:
                self.release(transport)
            except Exception as noted:
                note_failure("endpoint_model_pool.bridge_stop_failed",
                             "One endpoint bridge could not be stopped; the other bridges were still stopped and the shutdown reported that cleanup is needed.",
                             component="endpoint_model_pool", error=noted, code="bridge_stop_failed",
                             correlation={"bridge": str(position)})
                failed = True
        if failed:
            raise RuntimeError("Endpoint bridge shutdown requires cleanup")
        return {"stopped": True, "owned_helpers": 0}


def _endpoint_route_tools(config):
    """localtools1: what this endpoint's own model list advertised of the model's tool calling (kept by
    endpoint_model_discovery), as route row fields; nothing when it advertised nothing. Never fails a route listing."""
    if config is None:
        return {}
    try:
        from .model_request_context import _limits_root
        from .route_tools import endpoint_tools_key, tools_verdict
        route = ModelRoute(config.get("provider_id"), config.get("endpoint"), config.get("model"), config.get("privacy"))
        # The full normalized endpoint (base path included), as discovery keeps it.
        kept = tools_verdict(_limits_root(), endpoint_tools_key(route.provider_id, route.endpoint, route.model))
    except Exception as noted:
        note_failure("endpoint_model_pool.route_tools_read_failed",
                     "An endpoint route's kept tool-calling answer could not be read; the route is listed without it.",
                     component="endpoint_model_pool", error=noted, code="route_tools_unreadable",
                     correlation={"route_ref": config.get("route_ref") if isinstance(config, dict) else None})
        return {}
    return {} if kept is None else {"agent_tools": kept["agent_tools"], "agent_tools_reason": kept["reason"]}


class EndpointModelPool:
    def __init__(self, configurations, credentials, *, provider_limits, adapter_factory=OpenAICompatibleModelAdapter, timeout_ceilings=None, transport_owner=None):
        configurations = normalize_endpoint_configurations(configurations)
        ceilings = {} if timeout_ceilings is None else dict(timeout_ceilings)
        for seconds in ceilings.values():
            if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
                    or not math.isfinite(seconds) or not 0.1 <= seconds <= 3600):
                raise ValueError("Endpoint timeout ceiling must be between 0.1 and 3600 seconds")
        self.transports = transport_owner if transport_owner is not None else EndpointTransportOwner()
        self._staging_lock = threading.Lock()
        self._publication_lock = threading.Lock()
        self._adapter_factory = adapter_factory
        self._configurations = configurations
        self._executors = {}
        self._catalog = []
        created_transports = []
        try:
            for config in configurations:
                ref = config["route_ref"]
                route = ModelRoute(config.get("provider_id"), config.get("endpoint"), config.get("model"), config.get("privacy"))
                if provider_limits.get(route.provider_id, 0) < 1:
                    raise ValueError(f"Endpoint provider {route.provider_id} has no configured H2 admission limit")
                context = config.get("context_tokens")
                capacity = config.get("capacity", 1)
                reference = config.get("credential_ref")
                key = None
                if reference is not None:
                    key = credentials.get_for_endpoint(
                        reference, provider=route.provider_id, base_url=route.endpoint)
                    if not key:
                        raise ValueError("A configured endpoint credential is unavailable")
                options = {}
                if config.get('usage_policy') in ('free_tier', 'trial'):
                    options['max_rate_limit_retries'] = 0
                if "transport" in config:
                    transport = self.transports.create(route, config["transport"])
                    created_transports.append(transport)
                    options["local_transport"] = transport
                if 'reasoning_effort' in config:
                    options['reasoning_effort'] = config['reasoning_effort']
                adapter = adapter_factory(route, api_key=key, context_tokens=context,
                                          timeout_seconds=min(config["timeout_seconds"], ceilings.get(ref, config["timeout_seconds"])), **options)
                try:  # The configured route, so its call watch learns per endpoint (model_call_record.route_identity).
                    adapter.route_ref = ref
                except Exception:
                    pass
                self._executors[ref] = _PoolExecutor(adapter, capacity, config.get("max_output_tokens"))
                self._catalog.append({"route_ref": ref, "provider_id": route.provider_id, "model": route.model,
                                      "privacy": route.privacy, "transport": "openai_compatible",
                                      "supported_roles": list(POOL_ROLES), "capacity": capacity,
                                      "context_tokens": context,
                                      **({'usage_policy': config['usage_policy']} if 'usage_policy' in config else {}),
                                      **({'reasoning_effort':config['reasoning_effort']} if 'reasoning_effort' in config else {})})
        except Exception:
            self._release_transports(created_transports)
            raise
        self._owned_transports = tuple(created_transports)

    def _release_transports(self, transports):
        for transport in reversed(transports):
            try:
                self.transports.release(transport)
            except Exception as noted:
                note_failure("endpoint_model_pool.bridge_rollback_failed",
                             "A staged endpoint bridge could not be released after a failed configuration change.",
                             component="endpoint_model_pool", error=noted, code="bridge_rollback_failed")

    def append_remote_routes(self, additions, credentials, *, provider_limits, before_publish=None):
        """Publish new remote routes; existing executor identities never change."""
        additions = normalize_endpoint_configurations(additions)
        if any(row["privacy"] != "remote_allowed" or "transport" in row
               or not row["endpoint"].startswith("https://") for row in additions):
            raise ValueError("Live additions require direct remote HTTPS routes")
        self._append_routes(additions, credentials, provider_limits, before_publish)

    def append_primary(self, row, credentials, provider_limits, timeout, *, before_publish=None, position=None):
        """The selected saved route may use an explicitly configured, lazily started local bridge."""
        self._append_routes([row], credentials, provider_limits, before_publish, {row["route_ref"]: timeout}, position)

    def update_primary_model(self, row, timeout, *, before_publish=None):
        """Publish a model-only change. Already-issued handles retain their adapter and share admission."""
        ref = row["route_ref"]
        with self._staging_lock, self._publication_lock:
            old = self.executor(ref)
            adapter = copy(old.adapter)
            adapter.route = replace(old.route, model=row["model"])
            adapter.context_tokens = row["context_tokens"]
            adapter.reasoning_effort = row.get("reasoning_effort")
            adapter.timeout_seconds = min(row["timeout_seconds"], timeout)
            executor = _PoolExecutor(adapter, row["capacity"], row.get("max_output_tokens"), permits=old._permits)
            if before_publish is not None:
                before_publish()
            self._executors = {**self._executors, ref: executor}
            self._configurations = [row if item["route_ref"] == ref else item for item in self._configurations]
            catalog = []
            for item in self._catalog:
                if item["route_ref"] == ref:
                    item = {**item, "model": row["model"], "context_tokens": row["context_tokens"]}
                    if adapter.reasoning_effort:
                        item["reasoning_effort"] = adapter.reasoning_effort
                    else:
                        item.pop("reasoning_effort", None)
                catalog.append(item)
            self._catalog = catalog
            return executor

    def replace_primary(self, row, credentials, provider_limits, timeout, *, before_publish=None):
        """Rebuild the selected direct route from its saved row and current key (a new address or API key).
        Already-issued handles retain their adapter and share admission."""
        ref = row["route_ref"]
        with self._staging_lock:
            with self._publication_lock:
                old = self.executor(ref)
            if "transport" in row or getattr(old.adapter, "local_transport", None) is not None:
                raise ValueError("A bridged route keeps its bridge until restart")
            staged = type(self)([row], credentials, provider_limits=provider_limits, adapter_factory=self._adapter_factory,
                                transport_owner=self.transports, timeout_ceilings={ref: timeout})
            built = staged._executors[ref]
            executor = _PoolExecutor(built.adapter, built._capacity, built.model_output_tokens, permits=old._permits)
            with self._publication_lock:
                if before_publish is not None:
                    before_publish()
                self._executors = {**self._executors, ref: executor}
                self._configurations = [row if item["route_ref"] == ref else item for item in self._configurations]
                self._catalog = [staged._catalog[0] if item["route_ref"] == ref else item for item in self._catalog]
            return executor

    def _append_routes(self, additions, credentials, provider_limits, before_publish, ceilings=None, position=None):
        with self._staging_lock:
            with self._publication_lock:
                base_configs = list(self._configurations)
                index = len(base_configs) if position is None else position
            # Validate the merged count, bytes and uniqueness before constructing
            # anything. The staged pool makes no requests and owns no new bridge.
            merged = normalize_endpoint_configurations(base_configs[:index] + additions + base_configs[index:])
            staged = type(self)(additions, credentials, provider_limits=provider_limits,
                adapter_factory=self._adapter_factory, transport_owner=self.transports, timeout_ceilings=ceilings)
            try:
                with self._publication_lock:
                    executors = {**self._executors, **staged._executors}
                    catalog = self._catalog[:index] + staged._catalog + self._catalog[index:]
                    if before_publish is not None:
                        before_publish()
                    # Readers may retain either list. Publish its complete backing map first.
                    self._executors = executors
                    self._catalog = catalog
                    self._configurations = merged
                    self._owned_transports = (*self._owned_transports, *staged._owned_transports)
            except Exception:
                self._release_transports(staged._owned_transports)
                raise

    @classmethod
    def from_file(cls, path, credentials, *, provider_limits, transport_owner=None):
        path = Path(path)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
            raise ValueError("Endpoint pool configuration must be a regular file up to 128 KiB")
        with path.open("rb") as source:
            data = source.read(128 * 1024 + 1)
        if len(data) > 128 * 1024:
            raise ValueError("Endpoint pool configuration exceeded its limit")
        return cls(loads_bounded_json(data, max_bytes=128 * 1024), credentials, provider_limits=provider_limits, transport_owner=transport_owner)

    def stop(self):
        return self.transports.stop()

    def configured_model_routes(self):
        with self._publication_lock:
            configurations, catalog = self._configurations, self._catalog
        configs = {config["route_ref"]: config for config in configurations}
        return [{**row, "supported_roles": list(row["supported_roles"]),
                 **_endpoint_route_tools(configs.get(row["route_ref"]))} for row in catalog]

    def model_route_display_metadata(self):
        # Saved limits can originate in discovery or a deliberate user cap.
        # Without persisted provenance, do not label them provider-advertised.
        return {row["route_ref"]: {"context_budget_source": "endpoint_setting"}
                for row in self._catalog}

    def executor(self, route_ref):
        try:
            return self._executors[route_ref]
        except KeyError:
            raise LookupError("The exact endpoint route is not configured") from None

    def route_statuses(self):
        """Read exact owned permits; endpoint health is deliberately unprobed."""
        with self._publication_lock:
            catalog, executors = self._catalog, self._executors
        return [executors[row["route_ref"]].status(row["route_ref"]) for row in catalog]


def route_host(resolver, route_ref):
    """Second review Q1: an endpoint route's host, from the pool that runs it; None for any other route or one it
    doesn't know. The route rows keep their exact fields (team plans and fleet status check them strictly), so a
    look by row asks here for the host."""
    try:
        return resolver.endpoint_pool.executor(route_ref).route.endpoint_origin
    except (AttributeError, LookupError):
        return None


def _account_note(provider_id):
    """Source332a: the saved balance or limit facts for this route's account, in plain words (account_facts)."""
    from .account_facts import note
    found = note(provider_id) if provider_id else None
    return {'account_note': found} if found else {}


def _rate_limit_wait(observed):
    """Limits O7: this route's in-memory hold after a 429, on the same terms as the saved cooling mark: the provider's
    own reset (Retry-After, else the reset of what ran out; endpoint_quota.reset_seconds, the number the adapter gives
    the mark), else the rate_wait_first_seconds setting; never past the reset_cap_days setting."""
    from .endpoint_quota import reset_seconds
    from .model_route_cooling import setting
    try:
        wait = reset_seconds(observed)
    except Exception:  # An odd header never turns a 429 into another failure.
        wait = None
    if wait is None or not wait > 0:
        wait = setting("rate_wait_first_seconds")
    return min(float(wait), float(setting("reset_cap_days") * 86400))


class _EndpointPermits:
    def __init__(self):
        self.active = 0
        self.cooldown_until = 0.0
        self.lock = threading.Lock()
        self.line = RouteCallLine()


class _PoolExecutor:
    native_tool_owner = False

    @property
    def host_only_exchange(self):
        return getattr(self.adapter, "host_only_exchange", False) is True

    @property
    def reasoning_output_reserve(self):  # Source276: reply sizing (model_harness_runtime.reply_token_target).
        return getattr(self.adapter, "reasoning_output_reserve", 0)

    @property
    def retries_allowed(self):
        # Free and trial routes back up instead. Building them turns the adapter's own retries off.
        return getattr(self.adapter, "max_rate_limit_retries", None) != 0

    def __init__(self, adapter, capacity, model_output_tokens=None, *, permits=None):
        self.model_output_tokens = model_output_tokens
        self.adapter = adapter
        self.route = adapter.route
        self.context_tokens = adapter.context_tokens
        self.reasoning_effort = getattr(adapter, 'reasoning_effort', None)
        self._capacity = capacity
        self._permits = permits or _EndpointPermits()

    def with_timeout(self, seconds):
        if self.adapter.timeout_seconds <= seconds:
            return self
        adapter = copy(self.adapter)
        adapter.timeout_seconds = seconds
        return _PoolExecutor(adapter, self._capacity, self.model_output_tokens, permits=self._permits)

    def status(self, route_ref):
        with self._permits.lock:
            active = self._permits.active
            cooldown = max(0.0, self._permits.cooldown_until - time.monotonic())
        available = 0 if cooldown else self._capacity - active
        return {"route_ref": route_ref, "status_kind": "endpoint_pool",
                "state": "ready", "published": True, "active_health": None,
                "worker_generation": None, "capacity": self._capacity,
                "active_invocation_count": active, "available_capacity": available,
                "queued_invocation_count": self._permits.line.waiting(), "queueing_enabled": True,
                "capacity_state": "available" if available else "saturated",
                **({'rate_limits': dict(self.adapter.rate_limit_observation)}
                   if hasattr(self.adapter, 'rate_limit_observation') else {}),
                **({'cooldown_seconds': round(cooldown, 3), 'cooldown_scope': 'this_route',
                    'cooldown_note': 'The provider\'s reset when it named one, otherwise the first wait after a rate limit setting.'}
                   if cooldown else {}),
                **_account_note(getattr(self.route, 'provider_id', None))}

    def execute(self, request, **kwargs):
        from .host_network_wait import call_through_outage
        # Source253: a call that failed before anything arrived while the host's network is down waits for the
        # network and goes again here, after leaving its slot, instead of failing over to another route.
        return call_through_outage(lambda: self._permits.line.attempt(cancellation=kwargs.get('cancellation'), busy=ModelRouteBusy,
            ready=lambda: not self._cooldown_left(),
            cooldown_left=self._cooldown_left,
            call_timeout_seconds=getattr(self.adapter, 'timeout_seconds', None),
            call=lambda entered: self._enter(entered, request, kwargs)),
            provider_id=getattr(self.route, 'provider_id', None), origin=getattr(self.route, 'endpoint_origin', None),
            cancellation=kwargs.get('cancellation'))

    def _cooldown_left(self):
        with self._permits.lock:
            return max(0.0, self._permits.cooldown_until - time.monotonic())

    def _enter(self, entered, request, kwargs):
        with self._permits.lock:
            if time.monotonic() < self._permits.cooldown_until:
                raise ModelProviderError('upstream_status', 'This route is cooling down after HTTP 429; use an authorized backup or wait.', status_code=429)
            if self._permits.active == self._capacity:
                raise ModelRouteBusy("The selected endpoint route is at capacity")
            self._permits.active += 1
        entered()
        try:
            return self.adapter.execute(request, **kwargs)
        except ModelProviderError as error:
            if error.status_code == 429:
                observed = getattr(error, 'rate_limit_observation', None)
                if observed is None:
                    observed = getattr(self.adapter, 'rate_limit_observation', {})
                delay = _rate_limit_wait(observed)
                with self._permits.lock:
                    self._permits.cooldown_until = max(self._permits.cooldown_until, time.monotonic() + delay)
                limits = ', '.join(f'{key}={observed[key]}' for key in sorted(observed)
                                   if key.startswith(('limit_', 'remaining_', 'reset_', 'retry_after')))
                if limits:
                    error.args = (f'{error}; route reported {limits}',)
            raise
        finally:
            with self._permits.lock:
                self._permits.active -= 1
            self._permits.line.released()
