"""Production composition for exact capsule-bound model-route execution."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .harness_bootstrap import HarnessBootstrap
from .inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetError,
    InferenceModelFleetExecutionBinding,
    InferenceModelFleetGenerationChanged,
    InferenceModelFleetManager,
    InferenceModelFleetRouteNotFound,
    InferenceModelFleetUnhealthy,
)
from .log_failure_note import note_failure
from .model_harness_runtime import ModelExecutor
from .lm_studio_lifecycle import LMStudioLifecycleBusy
from .model_provider import (
    CancellationSignal,
    ModelExecutionResult,
    ModelProviderError,
    ModelRouteBusy,
    ModelRequest,
    ModelRoute,
    ModelStreamEvent,
)
from .orchestrator_fabric import (
    ModelRouteExecutionResolver,
    ModelRouteExecutionUnavailable,
)


_FIXED_HARNESS_ROUTE_ROLES = {
    "model-route:worker": "worker",
    "model-route:reviewer": "reviewer",
}


def _fleet_unavailable(
    error: InferenceModelFleetError,
) -> ModelRouteExecutionUnavailable:
    if isinstance(error, InferenceModelFleetBusy):
        return ModelRouteExecutionUnavailable(
            "capacity_exhausted",
            "the exact local model route has no immediately available capacity: " + str(error)[:512],
        )
    if isinstance(error, InferenceModelFleetGenerationChanged):
        return ModelRouteExecutionUnavailable(
            "generation_changed",
            "the exact local model route generation changed",
        )
    if isinstance(error, InferenceModelFleetUnhealthy):
        return ModelRouteExecutionUnavailable(
            "route_unhealthy",
            "the exact local model route is not actively healthy",
        )
    if isinstance(error, InferenceModelFleetRouteNotFound):
        return ModelRouteExecutionUnavailable(
            "route_missing",
            "the exact local model route is missing",
        )
    return ModelRouteExecutionUnavailable(
        "resolution_failed",
        "the exact local model route authority failed closed",
    )


def _executor(value: Any) -> ModelExecutor:
    if (
        not hasattr(value, "route")
        or not isinstance(value.route, ModelRoute)
        or not callable(getattr(value, "execute", None))
    ):
        raise ModelRouteExecutionUnavailable(
            "invalid_resolution",
            "the configured fixed model route executor is invalid",
        )
    return value


@dataclass(frozen=True)
class _FleetModelExecutor:
    host_only_exchange = True

    manager: InferenceModelFleetManager
    binding: InferenceModelFleetExecutionBinding
    capsule_id: str
    dispatch_id: str

    @property
    def route(self) -> ModelRoute:
        return self.binding.route

    @property
    def context_tokens(self) -> int:
        return self.binding.context_tokens

    @property
    def native_tool_owner(self) -> bool:
        return False

    @property
    def thinking_forms(self):
        """thinkfit1: the request thinking levels this engine's start probe found it honours, or None."""
        try:
            from .model_request_context import _limits_root
            from .model_thinking import forms_from_verdict
            from .route_tools import local_tools_key, thinking_verdict
            verdict = thinking_verdict(_limits_root(), local_tools_key(self.binding.configuration_sha256))
            return None if verdict is None else forms_from_verdict(verdict)
        except Exception as noted:
            note_failure("model_route_execution.thinking_probe_read_failed",
                         "A local route's thinking-probe result could not be read or used; "
                         "the route was taken as honouring no thinking form.",
                         component="model_route_execution", error=noted, code="thinking_verdict_unusable")
            return None

    @property
    def prompt_counter_identity(self):
        return (self.binding.route_ref, self.binding.worker_generation,
                self.binding.configuration_sha256, self.binding.route.model_key)

    @property
    def supports_prompt_token_count(self):
        method = getattr(self.manager, 'supports_prompt_token_count', None)
        return callable(method) and method(self.binding)

    def measure_prompt_tokens(self, request, **kwargs):
        return self.manager.measure_prompt_tokens(self.binding, request, **kwargs)

    def _idempotency_scope(self) -> str:
        digest = hashlib.sha256(
            b"\0".join(
                (
                    self.binding.route_ref.encode("utf-8"),
                    self.capsule_id.encode("utf-8"),
                    self.dispatch_id.encode("utf-8"),
                )
            )
        ).hexdigest()
        return f"capsule-route-dispatch/{digest}"

    def execute(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult:
        try:
            invocation = self.manager.infer(
                self.binding.route_ref,
                request,
                idempotency_scope=self._idempotency_scope(),
                expected_worker_generation=self.binding.worker_generation,
                expected_configuration_sha256=self.binding.configuration_sha256,
                wait_for_recovery_capacity=True,
                cancellation=cancellation,
                on_stream_event=on_stream_event,
            )
        except InferenceModelFleetError as error:
            raise _fleet_unavailable(error) from error
        return invocation.result


class _ExternalModelExecutor:
    native_tool_owner = False

    @property
    def host_only_exchange(self):
        return getattr(self.delegate, "host_only_exchange", False) is True

    @property
    def retries_allowed(self):
        return getattr(self.delegate, "retries_allowed", True) is not False

    def __init__(self, delegate):
        self.delegate = delegate
        self.route = delegate.route

    @property
    def context_tokens(self):
        return self.delegate.context_tokens

    @property
    def model_context_tokens(self):
        return getattr(self.delegate, "model_context_tokens", None)

    @property
    def model_output_tokens(self):
        return getattr(self.delegate, "model_output_tokens", None)

    @property
    def reasoning_output_reserve(self):  # Source276: reply sizing (model_harness_runtime.reply_token_target).
        return getattr(self.delegate, "reasoning_output_reserve", 0)

    @property
    def reasoning_effort(self):
        return getattr(self.delegate, "reasoning_effort", None)

    @property
    def thinking_forms(self):
        return getattr(self.delegate, "thinking_forms", None)

    @property
    def limits_scope(self):  # Source273: learned windows per login.
        return getattr(self.delegate, "limits_scope", None)

    @property
    def context_budget_source(self):
        return getattr(self.delegate, "context_budget_source", "connection_setting")

    @property
    def supports_prompt_token_count(self):
        return getattr(self.delegate, "supports_prompt_token_count", False)

    @property
    def prompt_counter_identity(self):
        return getattr(self.delegate, 'prompt_counter_identity', None)

    def measure_prompt_tokens(self, request, **kwargs):
        return self._invoke(self.delegate.measure_prompt_tokens, request, **kwargs)

    def ensure_model_loaded(self, **kwargs):
        prepare = getattr(self.delegate, 'ensure_model_loaded', None)
        return self._invoke(prepare, **kwargs) if callable(prepare) else None

    def execute(self, request, **kwargs):
        return self._invoke(self.delegate.execute, request, **kwargs)

    def _invoke(self, call, *args, **kwargs):
        try:
            return call(*args, **kwargs)
        except LMStudioLifecycleBusy as exc:
            raise ModelRouteExecutionUnavailable(exc.code, str(exc)) from exc
        except ModelRouteBusy as exc:
            raise ModelRouteExecutionUnavailable("capacity_exhausted", str(exc)) from exc
        except ModelProviderError as exc:
            if exc.code == "route_missing":
                raise ModelRouteExecutionUnavailable("route_missing", str(exc)) from exc
            if exc.code in {"model_unloaded", "model_configuration_changed", "route_unhealthy"}:
                raise ModelRouteExecutionUnavailable("route_unhealthy", str(exc)) from exc
            raise


class ProductionModelRouteExecutionResolver(ModelRouteExecutionResolver):
    """Resolve canonical harness routes or one existing owned local fleet route.

    Fixed route references are projections of the already configured H1 worker and
    reviewer. Every other route is resolved directly by the singular fleet owner;
    no parallel route registry or substitute-provider search exists here. Dynamic
    binding is generation/configuration exact; its one active-health check and
    nonblocking capacity fence occur when the returned executor is called.
    """

    def __init__(
        self,
        harness: HarnessBootstrap | None,
        model_fleet: InferenceModelFleetManager | None,
    ) -> None:
        self.harness = harness
        self.model_fleet = model_fleet
        self.endpoint_pool = None
        self.lm_studio_manager = None
        self.cli_routes = None
        self.on_demand = None

    def master_model_routes(self):
        return self.configured_model_routes(include_refused=True)

    def configured_model_routes(self, *, include_refused=False, _cli_routes=None):
        """`_cli_routes`: the CLI owner's configured rows when the caller already built them (W19.5, route_statuses)."""
        from .endpoint_model_pool import POOL_ROLES

        routes = []
        if self.harness is not None:
            for ref, role in _FIXED_HARNESS_ROUTE_ROLES.items():
                participant = getattr(getattr(self.harness, "runtime", None), role, None)
                route = getattr(participant, "route", None)
                if isinstance(route, ModelRoute) and callable(getattr(participant, "execute", None)):
                    available = getattr(self.cli_routes, "harness_available", None)
                    if (self._catalog_alias(ref) or (available is not None and
                            not available(participant, recheck=include_refused))):
                        continue
                    routes.append({"route_ref": ref, "provider_id": route.provider_id, "model": route.model,
                                   "privacy": route.privacy, "transport": type(participant).__name__,
                                   "supported_roles": list(POOL_ROLES), "capacity": getattr(self.harness, role + "_capacity", 1),
                                   "context_tokens": getattr(participant, "context_tokens", None)})
        for owner in (self.model_fleet, self.endpoint_pool, self.lm_studio_manager, self.cli_routes, self.on_demand):
            if owner is None:
                continue
            if owner is self.cli_routes and _cli_routes is not None and not include_refused:
                routes.extend(_cli_routes)
            else:
                routes.extend(owner.configured_model_routes(include_refused=True)
                              if include_refused and owner is self.cli_routes else owner.configured_model_routes())
        refs = [row["route_ref"] for row in routes]
        if len(refs) != len(set(refs)):
            raise ValueError("Configured model route references conflict")
        return routes

    def model_route_display_metadata(self):
        """Read configured UI labels without changing the strict route inventory."""
        result = {}
        if self.harness is not None:
            runtime = getattr(self.harness, "runtime", None)
            for ref, role in _FIXED_HARNESS_ROUTE_ROLES.items():
                participant = getattr(runtime, role, None)
                if participant is not None:
                    result[ref] = {"context_budget_source": "harness_setting"}
                    effort = getattr(participant, "effort_sent", getattr(participant, "reasoning_effort", None))
                    if getattr(getattr(participant, "route", None), "native_cli", False) and effort:
                        result[ref]["reasoning_effort"] = effort
        for owner in (self.model_fleet, self.endpoint_pool, self.lm_studio_manager, self.cli_routes, self.on_demand):
            reader = getattr(owner, "model_route_display_metadata", None)
            if callable(reader):
                result.update(reader())
        return result

    def _catalog_alias(self, ref):
        lookup = getattr(self.cli_routes, "harness_catalog_ref", None)
        role = _FIXED_HARNESS_ROUTE_ROLES.get(ref)
        if not role or not callable(lookup):
            return None
        return lookup(getattr(getattr(self.harness, "runtime", None), role, None))

    def selection_alias(self, ref):
        if ref and ref.startswith("model-route:cli/"):
            lookup = getattr(self.cli_routes, "catalog_alias", None)
            return lookup(ref) if callable(lookup) else None
        return self._catalog_alias(ref)

    def _fixed_executor(self, model_route_ref: str) -> ModelExecutor | None:
        role = _FIXED_HARNESS_ROUTE_ROLES.get(model_route_ref)
        if role is None or self.harness is None:
            return None
        runtime = getattr(self.harness, "runtime", None)
        participant = getattr(runtime, role, None)
        return None if participant is None else _executor(participant)

    def lmstudio_recorded_route(self, model_route_ref):
        """Source308a: an LM Studio route's ModelRoute from its manager's records, with no SDK call; None if unknown."""
        if not model_route_ref.startswith("model-route:lmstudio/") or self.lm_studio_manager is None:
            return None
        return self.lm_studio_manager.recorded_route(model_route_ref.split("/", 1)[1], privacy="local_only")

    def chat_window_executor(self, row, capsule_id):
        """Read routing metadata without loading a model for the picker."""
        from types import SimpleNamespace
        ref = row["route_ref"]
        if ref.startswith("model-route:cli/") and self.cli_routes is not None:
            return self.cli_routes.budget_preview(ref)
        if ref.startswith("model-route:lmstudio/"):
            route = self.lmstudio_recorded_route(ref)
            if route is None:
                return None
            # Ready LM Studio adapters support qualified local counting. Inspecting the
            # live SDK instance here would block the picker; its owner already recorded it.
            return SimpleNamespace(route=route, context_tokens=row.get("context_tokens"), supports_prompt_token_count=True)
        try:
            return self.resolve(ref, capsule_id=capsule_id, dispatch_id="chat-window-preview")
        except ModelRouteExecutionUnavailable:
            return None

    def route_statuses(self):
        """Combine owner snapshots without executing models or probing endpoints."""
        rows = []
        fixed = getattr(self.harness, "fixed_route_statuses", None)
        if callable(fixed):
            rows.extend(dict(row) for row in fixed() if not self._catalog_alias(row["route_ref"]))
        if self.model_fleet is not None:
            rows.extend(dict(row) for row in self.model_fleet.list_status(probe_health=False))
        if self.endpoint_pool is not None:
            rows.extend(self.endpoint_pool.route_statuses())
        if self.lm_studio_manager is not None:
            rows.extend(self.lm_studio_manager.route_statuses())
        cli_configured = None
        if self.cli_routes is not None:
            cli_rows = self.cli_routes.route_statuses()
            rows.extend(cli_rows)
            built = getattr(self.cli_routes, "configured_from_statuses", None)
            if callable(built):
                cli_configured = built(cli_rows)  # Before the rows below gain their calibration fields.
        if self.on_demand is not None:
            rows.extend(self.on_demand.route_statuses())
        refs = [row["route_ref"] for row in rows]
        if len(refs) != len(set(refs)):
            raise ValueError("Model route status references conflict")
        from .model_request_context import prompt_calibration_metadata
        from .model_route_cooling import overlay
        from .endpoint_model_pool import route_host
        for row in rows:
            ref = row["route_ref"]
            executor = self._fixed_executor(ref)
            if executor is None and ref.startswith("endpoint:"):
                reader = getattr(self.endpoint_pool, "executor", None)
                executor = reader(ref) if callable(reader) else None
            if executor is not None:
                row.update(prompt_calibration_metadata(executor.route, getattr(executor, "limits_scope", None)))
            elif "instance_id" in row:
                reader = getattr(self.model_fleet, "recorded_route", None)
                if callable(reader):
                    row.update(prompt_calibration_metadata(reader(ref)))
        configured = self.configured_model_routes
        if (cli_configured is not None and
                getattr(configured, "__func__", None) is ProductionModelRouteExecutionResolver.configured_model_routes):
            # W19.5 (Shard 4 M4): the overlay's route list reuses the CLI rows built above; building them again took
            # the gateway lock, re-read each CLI's install record and stat'ed every login's notes a second time.
            configured = lambda: self.configured_model_routes(_cli_routes=cli_configured)
        return overlay(rows, configured, lambda ref: route_host(self, ref))  # Second review Q1.

    def resolve(
        self,
        model_route_ref: str,
        *,
        capsule_id: str,
        dispatch_id: str,
    ) -> ModelExecutor:
        if model_route_ref.startswith("model-route:on-demand/") and self.on_demand is not None:
            try:
                return _ExternalModelExecutor(self.on_demand.executor(model_route_ref, capsule_id, dispatch_id))
            except ModelProviderError as exc:
                raise ModelRouteExecutionUnavailable(exc.code, str(exc)) from exc
        if model_route_ref.startswith("model-route:on-demand/"):
            # No on-demand owner in this run (its saved store did not open, or none is configured).
            raise ModelRouteExecutionUnavailable(
                "route_missing", "On-demand model setups are unavailable in this run; check the app log")
        if model_route_ref in _FIXED_HARNESS_ROUTE_ROLES and self.harness is None:
            raise ModelRouteExecutionUnavailable(
                "route_missing",
                "the exact canonical harness model route has no configured owner",
            )
        fixed = self._fixed_executor(model_route_ref)
        if fixed is not None:
            return fixed
        if model_route_ref in _FIXED_HARNESS_ROUTE_ROLES:
            raise ModelRouteExecutionUnavailable("route_missing", "The exact canonical harness model route is not configured")
        if model_route_ref.startswith("model-route:cli/") and self.cli_routes is not None:
            try:
                return self.cli_routes.executor(model_route_ref, owner=capsule_id)
            except LookupError as exc:
                raise ModelRouteExecutionUnavailable("route_missing", str(exc)) from exc
        if model_route_ref.startswith("endpoint:") and self.endpoint_pool is not None:
            try:
                return _ExternalModelExecutor(self.endpoint_pool.executor(model_route_ref))
            except LookupError as exc:
                raise ModelRouteExecutionUnavailable("route_missing", str(exc)) from exc
        if model_route_ref.startswith("model-route:lmstudio/") and self.lm_studio_manager is not None:
            try:
                # The owner checks current instance/configuration identity; SDK
                # inspection never implicitly loads a missing instance.
                return _ExternalModelExecutor(self.lm_studio_manager.executor(model_route_ref.split("/", 1)[1], privacy="local_only"))
            except (LookupError, RuntimeError) as exc:
                raise ModelRouteExecutionUnavailable("route_unhealthy", str(exc)) from exc
        if self.model_fleet is None:
            raise ModelRouteExecutionUnavailable(
                "route_missing",
                "the exact model route has no configured owner",
            )
        try:
            binding = self.model_fleet.execution_binding(model_route_ref)
        except InferenceModelFleetError as error:
            raise _fleet_unavailable(error) from error
        return _FleetModelExecutor(
            self.model_fleet,
            binding,
            capsule_id,
            dispatch_id,
        )


def build_model_route_execution_resolver(
    harness: HarnessBootstrap | None,
    model_fleet: InferenceModelFleetManager | None,
    *, allow_empty: bool = False,
) -> ProductionModelRouteExecutionResolver | None:
    if harness is None and model_fleet is None and not allow_empty:
        return None
    return ProductionModelRouteExecutionResolver(harness, model_fleet)


__all__ = [
    "ProductionModelRouteExecutionResolver",
    "build_model_route_execution_resolver",
]
