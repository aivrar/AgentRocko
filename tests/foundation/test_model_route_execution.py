from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetExecutionBinding,
    InferenceModelFleetGenerationChanged,
    InferenceModelFleetInvocation,
    InferenceModelFleetRouteNotFound,
    InferenceModelFleetUnhealthy,
)
from agent_rocko.model_provider import (
    ModelExecutionResult,
    ModelMessage,
    ModelRequest,
    ModelRoute,
)
from agent_rocko.model_route_execution import (
    ProductionModelRouteExecutionResolver,
    build_model_route_execution_resolver,
)
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable


class _Executor:
    def __init__(self, provider_id: str, port: int) -> None:
        self.route = ModelRoute(
            provider_id,
            f"http://127.0.0.1:{port}/v1",
            f"{provider_id}-model",
        )

    def execute(self, _request, *, cancellation=None, on_stream_event=None):
        raise AssertionError("fixed executor identity test must not execute")


def _result(request: ModelRequest) -> ModelExecutionResult:
    content = "fleet response"
    return ModelExecutionResult(
        request_id=request.request_id,
        provider_id="agent-rocko-local",
        endpoint_origin="http://127.0.0.1:18201",
        requested_model="fleet-model",
        observed_model="fleet-model",
        privacy="local_only",
        content=content,
        finish_reason="stop",
        usage=None,
        started_at_ns=1,
        completed_at_ns=2,
        latency_ms=1,
        time_to_first_token_ms=None,
        stream_event_count=0,
        response_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


class _Fleet:
    def __init__(self) -> None:
        self.binding = InferenceModelFleetExecutionBinding(
            route_ref="local.fleet-one",
            instance_id="fleet-one",
            worker_generation=7,
            configuration_sha256="a" * 64,
            route=ModelRoute(
                "agent-rocko-local",
                "http://127.0.0.1:18201/v1",
                "fleet-model",
            ),
        )
        self.binding_error = None
        self.infer_error = None
        self.calls = []
        self.binding_calls = []
        self.configured_route_calls = 0

    def configured_model_routes(self):
        self.configured_route_calls += 1
        raise AssertionError("fixed route resolution must not scan the local fleet")

    def execution_binding(self, route_ref):
        self.binding_calls.append(route_ref)
        if self.binding_error is not None:
            raise self.binding_error
        if route_ref != self.binding.route_ref:
            raise InferenceModelFleetRouteNotFound("missing")
        return self.binding

    def infer(self, route_ref, request, **kwargs):
        self.calls.append((route_ref, request, dict(kwargs)))
        if self.infer_error is not None:
            raise self.infer_error
        return InferenceModelFleetInvocation(_result(request), replayed=False)


def test_picker_context_metadata_reads_owners_without_resolving_or_executing():
    worker = _Executor("fixed.worker",18211)
    resolver = ProductionModelRouteExecutionResolver(SimpleNamespace(runtime=SimpleNamespace(worker=worker)), None)
    def forbidden():
        pytest.fail("display metadata must not resolve or execute a model")
    for name, ref, source in (("model_fleet","local:one","loaded_per_sequence"),
                              ("endpoint_pool","endpoint:one","endpoint_setting"),
                              ("lm_studio_manager","lm:one","lmstudio_per_prediction"),
                              ("cli_routes","cli:one","cli_setting")):
        setattr(resolver,name,SimpleNamespace(configured_model_routes=forbidden,
            model_route_display_metadata=lambda ref=ref, source=source: {ref:{"context_budget_source":source}}))
    before = worker.__dict__.copy()
    result = resolver.model_route_display_metadata()
    assert result["model-route:worker"] == {"context_budget_source":"harness_setting"}
    assert result["local:one"]["context_budget_source"] == "loaded_per_sequence"
    assert result["endpoint:one"]["context_budget_source"] == "endpoint_setting"
    assert result["lm:one"]["context_budget_source"] == "lmstudio_per_prediction"
    assert result["cli:one"]["context_budget_source"] == "cli_setting"
    assert worker.__dict__ == before


def test_fixed_routes_are_exact_harness_executors_without_a_fleet_scan():
    worker = _Executor("fixed.worker", 18211)
    reviewer = _Executor("fixed.reviewer", 18212)
    harness = SimpleNamespace(runtime=SimpleNamespace(worker=worker, reviewer=reviewer))
    fleet = _Fleet()
    resolver = ProductionModelRouteExecutionResolver(harness, fleet)

    assert (
        resolver.resolve(
            "model-route:worker",
            capsule_id="worker-capsule",
            dispatch_id="dispatch-one",
        )
        is worker
    )
    assert (
        resolver.resolve(
            "model-route:reviewer",
            capsule_id="reviewer-capsule",
            dispatch_id="dispatch-two",
        )
        is reviewer
    )
    assert fleet.configured_route_calls == 0


def test_fixed_route_names_never_fall_through_to_the_dynamic_fleet():
    fleet = _Fleet()
    fleet.binding = InferenceModelFleetExecutionBinding(
        route_ref="model-route:worker",
        instance_id="fleet-one",
        worker_generation=7,
        configuration_sha256="a" * 64,
        route=ModelRoute(
            "agent-rocko-local",
            "http://127.0.0.1:18201/v1",
            "fleet-model",
        ),
    )
    resolver = ProductionModelRouteExecutionResolver(None, fleet)

    with pytest.raises(ModelRouteExecutionUnavailable) as error:
        resolver.resolve(
            "model-route:worker",
            capsule_id="worker-capsule",
            dispatch_id="dispatch-one",
        )

    assert error.value.code == "route_missing"
    assert fleet.binding_calls == []


def test_dynamic_route_executes_through_fleet_with_exact_generation_and_identity():
    fleet = _Fleet()
    resolver = ProductionModelRouteExecutionResolver(None, fleet)
    executor = resolver.resolve(
        "local.fleet-one",
        capsule_id="fleet-capsule",
        dispatch_id="dispatch-one",
    )
    request = ModelRequest(
        "fleet-request",
        (ModelMessage("user", "private prompt content"),),
        stream=False,
    )

    result = executor.execute(request)

    assert result.content == "fleet response"
    route_ref, observed_request, kwargs = fleet.calls[0]
    assert route_ref == "local.fleet-one"
    assert observed_request is request
    assert kwargs["expected_worker_generation"] == 7
    assert kwargs["expected_configuration_sha256"] == "a" * 64
    assert kwargs["idempotency_scope"].startswith("capsule-route-dispatch/")
    assert "private" not in kwargs["idempotency_scope"]
    assert len(kwargs["idempotency_scope"]) == len("capsule-route-dispatch/") + 64
    changed_request = ModelRequest(
        "fleet-request",
        (ModelMessage("user", "changed content"),),
        stream=False,
    )
    executor.execute(changed_request)
    assert fleet.calls[1][2]["idempotency_scope"] == kwargs["idempotency_scope"]

    fleet.infer_error = InferenceModelFleetBusy("busy")
    with pytest.raises(ModelRouteExecutionUnavailable) as error:
        executor.execute(request)
    assert error.value.code == "capacity_exhausted"


@pytest.mark.parametrize(
    ("fleet_error", "failure_code"),
    (
        (InferenceModelFleetRouteNotFound("missing"), "route_missing"),
        (InferenceModelFleetGenerationChanged("changed"), "generation_changed"),
        (InferenceModelFleetUnhealthy("unhealthy"), "route_unhealthy"),
    ),
)
def test_dynamic_resolution_maps_owner_truth_without_fallback(
    fleet_error,
    failure_code: str,
):
    fleet = _Fleet()
    fleet.binding_error = fleet_error
    resolver = ProductionModelRouteExecutionResolver(None, fleet)

    with pytest.raises(ModelRouteExecutionUnavailable) as error:
        resolver.resolve(
            "local.fleet-one",
            capsule_id="fleet-capsule",
            dispatch_id="dispatch-one",
        )

    assert error.value.code == failure_code
    assert fleet.calls == []


@pytest.mark.parametrize(
    ("fleet_error", "failure_code"),
    (
        (InferenceModelFleetRouteNotFound("missing"), "route_missing"),
        (InferenceModelFleetGenerationChanged("changed"), "generation_changed"),
        (InferenceModelFleetUnhealthy("unhealthy"), "route_unhealthy"),
    ),
)
def test_dynamic_execute_rechecks_owner_truth_without_fallback(
    fleet_error,
    failure_code: str,
):
    fleet = _Fleet()
    resolver = ProductionModelRouteExecutionResolver(None, fleet)
    executor = resolver.resolve(
        "local.fleet-one",
        capsule_id="fleet-capsule",
        dispatch_id="dispatch-one",
    )
    fleet.infer_error = fleet_error
    request = ModelRequest(
        "fleet-request",
        (ModelMessage("user", "respond"),),
        stream=False,
    )

    with pytest.raises(ModelRouteExecutionUnavailable) as error:
        executor.execute(request)

    assert error.value.code == failure_code


def test_production_builder_is_absent_only_when_both_route_owners_are_absent():
    assert build_model_route_execution_resolver(None, None) is None
    fleet = _Fleet()
    assert isinstance(
        build_model_route_execution_resolver(None, fleet),
        ProductionModelRouteExecutionResolver,
    )


def test_route_statuses_compose_all_exact_owners_without_health_probes():
    calls = []

    def fleet_status(*, probe_health):
        calls.append(probe_health)
        return [{"route_ref": "local.fleet-test"}]

    resolver = ProductionModelRouteExecutionResolver(
        SimpleNamespace(fixed_route_statuses=lambda: [{"route_ref": "model-route:worker"}]),
        SimpleNamespace(list_status=fleet_status),
    )
    resolver.endpoint_pool = SimpleNamespace(route_statuses=lambda: [{"route_ref": "endpoint:test"}])
    resolver.lm_studio_manager = SimpleNamespace(
        route_statuses=lambda: [{"route_ref": "model-route:lmstudio/ar-lms-test", "status_kind": "lmstudio_owned"}])
    rows = resolver.route_statuses()
    assert [row["route_ref"] for row in rows] == [
        "model-route:worker", "local.fleet-test", "endpoint:test", "model-route:lmstudio/ar-lms-test"]
    assert calls == [False]
    assert rows[-1]["status_kind"] == "lmstudio_owned"
    resolver.lm_studio_manager = SimpleNamespace(
        route_statuses=lambda: [{"route_ref": "endpoint:test"}])
    with pytest.raises(ValueError, match="references conflict"):
        resolver.route_statuses()
