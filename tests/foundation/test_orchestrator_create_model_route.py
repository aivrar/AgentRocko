"""Fixed route creation regressions; fake execution is not live provider evidence."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.mediated_orchestrator_tools import ORCHESTRATOR_TYPED_REQUESTS
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelExecutionResult, ModelRoute
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import (
    build_orchestrator_application_service_bindings,
)
from agent_rocko.orchestrator_fabric import (
    ModelRouteExecutionUnavailable,
    OrchestratorFabric,
)


ROOT = Path(__file__).resolve().parents[2]
FIXED_REFS = ("model-route:worker", "model-route:reviewer")
OMITTED = object()


class _Executor:
    def __init__(self, provider_id: str, model: str, output: str, port: int) -> None:
        self.route = ModelRoute(provider_id, f"http://127.0.0.1:{port}/v1", model)
        self.output = output
        self.requests = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=self.output,
            finish_reason="stop",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=None,
            stream_event_count=0,
            response_sha256=hashlib.sha256(self.output.encode()).hexdigest(),
        )


class _ModelRouteResolver:

    def configured_model_routes(self):
        return [{"route_ref": ref} for ref in self.executors]
    def __init__(self, executors) -> None:
        self.executors = dict(executors)
        self.failure_codes = {}
        self.resolutions = []

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        self.resolutions.append((model_route_ref, capsule_id, dispatch_id))
        failure_code = self.failure_codes.get(model_route_ref)
        if failure_code is not None:
            raise ModelRouteExecutionUnavailable(failure_code, "Exact route unavailable")
        try:
            return self.executors[model_route_ref]
        except KeyError as exc:
            raise ModelRouteExecutionUnavailable("route_missing", "Exact route missing") from exc


class _UnexpectedResolver:
    def resolve(self, *args, **kwargs):
        pytest.fail("Creation must not resolve routes or enter fleet resolution")


@pytest.mark.parametrize("route", ["endpoint:small", "model-route:lmstudio/ar-lms-owned", "local.fleet-route"])
def test_dynamic_route_creation_checks_catalog_without_loading_or_inference(tmp_path, route):
    fabric, registry, context, worker, reviewer, resolver = _setup(tmp_path)
    resolver.executors[route] = worker
    response = _invoke(registry, context, _request(route))
    assert response.status == 200
    assert fabric.capsule("child")["capsule"]["model_route_ref"] == route
    assert resolver.resolutions == worker.requests == reviewer.requests == []


def _setup(tmp_path, *, enabled=True, configuration="valid", selected_role="worker"):
    state = tmp_path / "state"
    worker = _Executor("worker.test", "worker-model", "default worker marker", 18001)
    reviewer = _Executor("reviewer.test", "reviewer-model", "selected reviewer marker", 18002)
    resolver = _ModelRouteResolver(dict(zip(FIXED_REFS, (worker, reviewer))))
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=state / "harness" / "artifacts",
    )
    harness = HarnessBootstrap(runtime, ROOT)
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="test",
        instance_id="test",
        resource_broker=None,
        harness=harness,
        model_route_execution_resolver=resolver,
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    fabric.reconcile_capabilities(registry, refresh_source=False)
    principal = ApplicationPrincipal.internal("user", ("orchestrators:manage", "orchestrators:read", "orchestrators:chat"))
    context = ApplicationServiceContext("request-test", principal)

    # Initialize real stores and service bindings before injecting unavailable
    # configuration, so these cases exercise create validation itself.
    if not enabled:
        fabric.harness = None
    if configuration == "resolver_absent":
        resolver = None
        fabric.model_route_execution_resolver = resolver
    elif configuration == "resolver_invalid":
        resolver = SimpleNamespace(resolve=None)
        fabric.model_route_execution_resolver = resolver
    elif configuration != "valid":
        if configuration == "runtime_absent":
            fabric.harness = SimpleNamespace()
        else:
            selected = worker if selected_role == "worker" else reviewer
            invalid = {
                "executor_absent": None,
                "route_absent": SimpleNamespace(execute=lambda request: pytest.fail("execute")),
                "route_invalid": SimpleNamespace(route="model", execute=lambda request: pytest.fail("execute")),
                "execute_absent": SimpleNamespace(route=selected.route),
                "execute_invalid": SimpleNamespace(route=selected.route, execute=False),
            }[configuration]
            configured = {
                "store": runtime.store,
                "artifacts": runtime.artifacts,
                "worker": worker,
                "reviewer": reviewer,
            }
            configured[selected_role] = invalid
            fabric.harness = SimpleNamespace(runtime=SimpleNamespace(**configured))
        resolver = _UnexpectedResolver()
        fabric.model_route_execution_resolver = resolver
    return fabric, registry, context, worker, reviewer, resolver


def _request(route=OMITTED, *, capsule_id="child", **changes):
    request = {
        "capsule_id": capsule_id,
        "parent_capsule_id": "rocko",
        "capsule_kind": "worker",
        "name": "Bounded child",
        "objective": "Return the supplied unit test marker",
        "capability_ids": [],
        "command_id": f"create-{capsule_id}",
    }
    if route is not OMITTED:
        request["model_route_ref"] = route
    request.update(changes)
    return request


def _invoke(registry, context, request):
    tool = ORCHESTRATOR_TYPED_REQUESTS["application.orchestrators.create"]
    payload = {**tool["defaults"], **request, "action": tool["action"]}
    return registry.invoke("orchestrators.manage", context, payload)


def _validator():
    return Draft202012Validator(ORCHESTRATOR_TYPED_REQUESTS["application.orchestrators.create"]["schema"])


@pytest.mark.parametrize("route", [OMITTED, None])
@pytest.mark.parametrize("enabled", [False, True])
def test_missing_and_null_preserve_default(tmp_path, route, enabled):

    fabric, registry, context, worker, reviewer, resolver = _setup(tmp_path, enabled=enabled)

    request = _request(route)

    validator = _validator()
    if "model_route_ref" in request:
        assert request["model_route_ref"] is None
        errors = list(validator.iter_errors(request))
        assert any(
            list(error.path) == ["model_route_ref"] and error.validator == "type"
            for error in errors
        )
    else:
        validator.validate(request)

    response = _invoke(registry, context, request)
    assert response.status == 200
    assert fabric.capsule("child")["capsule"]["model_route_ref"] is None
    assert worker.requests == reviewer.requests == resolver.resolutions == []


@pytest.mark.parametrize("route", FIXED_REFS)
def test_fixed_refs_are_optional_schema_choices_and_persist_without_execution(tmp_path, route):
    fabric, registry, context, worker, reviewer, resolver = _setup(tmp_path)
    tool = ORCHESTRATOR_TYPED_REQUESTS["application.orchestrators.create"]
    schema = tool["schema"]
    Draft202012Validator.check_schema(schema)
    assert "model_route_ref" not in schema["required"]
    assert "model_route_ref" not in tool["defaults"]
    assert schema["properties"]["model_route_ref"]["type"] == "string"
    assert schema["properties"]["model_route_ref"]["maxLength"] == 256
    null_errors = list(Draft202012Validator(schema).iter_errors(_request(None)))
    assert any(
        list(error.path) == ["model_route_ref"] and error.validator == "type"
        for error in null_errors
    )
    request = _request(route)
    _validator().validate(request)
    response = _invoke(registry, context, request)
    assert response.status == 200
    assert fabric.capsule("child")["capsule"]["model_route_ref"] == route
    assert worker.requests == reviewer.requests == resolver.resolutions == []


@pytest.mark.parametrize("route", [
    "", "model-route:unknown", "model-route:local", "model-route:Worker",
    " model-route:worker", "model-route:reviewer ", "grok", "http://localhost:1234/v1",
    0, True, [], {}, ["model-route:worker"],
])
def test_schema_and_api_reject_other_values_without_graph_change(tmp_path, route):
    fabric, registry, context, worker, reviewer, resolver = _setup(tmp_path)
    request = _request(route)
    if not isinstance(route, str) or not route:
        assert not _validator().is_valid(request)
    before = fabric.agent_graph.snapshot()
    response = _invoke(registry, context, request)
    assert response.status == 400
    assert response.error_code == "orchestrators.invalid_request"
    assert fabric.agent_graph.snapshot() == before
    assert worker.requests == reviewer.requests == resolver.resolutions == []


@pytest.mark.parametrize("route", FIXED_REFS)
@pytest.mark.parametrize("configuration", [
    "harness_absent", "resolver_absent", "resolver_invalid", "runtime_absent",
    "executor_absent", "route_absent", "route_invalid", "execute_absent", "execute_invalid",
])
def test_unavailable_fixed_configuration_fails_before_creation(tmp_path, route, configuration):
    fabric, registry, context, worker, reviewer, resolver = _setup(
        tmp_path,
        enabled=configuration != "harness_absent",
        configuration="valid" if configuration == "harness_absent" else configuration,
        selected_role=route.removeprefix("model-route:"),
    )
    before = fabric.agent_graph.snapshot()
    response = _invoke(registry, context, _request(route))
    assert response.status == 409
    assert response.error_code == "orchestrators.model_route_unavailable"
    assert fabric.agent_graph.snapshot() == before
    assert worker.requests == reviewer.requests == []
    if isinstance(resolver, _ModelRouteResolver):
        assert resolver.resolutions == []


def test_reviewer_route_executes_worker_chat_through_existing_fabric_resolver(tmp_path):
    fabric, registry, context, worker, reviewer, resolver = _setup(tmp_path)
    response = _invoke(
        registry, context,
        _request("model-route:reviewer", capsule_kind="sub_orchestrator"),
    )
    assert response.status == 200
    assert worker.requests == reviewer.requests == resolver.resolutions == []
    chat = fabric.chat(capsule_id="child", request_id="chat-selected-route", prompt="Return your marker")
    assert chat["result"]["content"] == reviewer.output
    assert len(reviewer.requests) == 1
    assert worker.requests == []
    assert resolver.resolutions
    assert all(ref == "model-route:reviewer" and capsule == "child" and dispatch
               for ref, capsule, dispatch in resolver.resolutions)


@pytest.mark.parametrize("route", FIXED_REFS)
def test_explicit_route_does_not_authorize_creation_in_another_principals_branch(tmp_path, route):
    fabric, registry, context, worker, reviewer, resolver = _setup(tmp_path)
    for capsule_id in ("left", "right"):
        response = _invoke(
            registry, context,
            _request(
                capsule_id=capsule_id,
                capsule_kind="sub_orchestrator",
                capability_ids=["orchestrators.manage"],
                can_create_children=True,
                max_descendant_depth=1,
            ),
        )
        assert response.status == 200

    left_context = ApplicationServiceContext(
        "request-left",
        ApplicationPrincipal.internal("capsule/left", ("orchestrators:manage",)),
    )
    # Establish that this principal can perform the same action in its own branch.
    own_request = _request(
        route, capsule_id="left-child", parent_capsule_id="left",
    )
    _validator().validate(own_request)
    assert _invoke(registry, left_context, own_request).status == 200
    assert fabric.capsule("left-child")["capsule"]["model_route_ref"] == route

    other_request = _request(
        route, capsule_id="right-child", parent_capsule_id="right",
    )
    _validator().validate(other_request)
    before = fabric.agent_graph.snapshot()
    response = _invoke(registry, left_context, other_request)
    assert response.status == 403
    assert fabric.agent_graph.snapshot() == before
    assert worker.requests == reviewer.requests == resolver.resolutions == []


@pytest.mark.parametrize("route", FIXED_REFS)
@pytest.mark.parametrize("violation, expected_status", [
    ("capability", 403), ("project", 403), ("depth", 400), ("branch", 403),
])
def test_explicit_route_preserves_parent_scope_and_branch_limits(tmp_path, route, violation, expected_status):
    fabric, registry, context, worker, reviewer, resolver = _setup(tmp_path)
    parent = _request(
        capsule_id="parent",
        capsule_kind="sub_orchestrator",
        capability_ids=["history.read"] if violation == "capability" else [],
        project_ids=["parent-project"] if violation == "project" else [],
        can_create_children=violation != "branch",
        max_descendant_depth=0 if violation == "branch" else 1,
    )
    assert _invoke(registry, context, parent).status == 200
    changes = {"parent_capsule_id": "parent"}
    if violation == "capability":
        changes["capability_ids"] = ["orchestrators.read"]
    elif violation == "project":
        changes["project_ids"] = ["outside-project"]
    elif violation == "depth":
        changes.update(can_create_children=True, max_descendant_depth=1)
    request = _request(route, **changes)
    _validator().validate(request)
    before = fabric.agent_graph.snapshot()
    response = _invoke(registry, context, request)
    assert response.status == expected_status
    assert fabric.agent_graph.snapshot() == before
    assert worker.requests == reviewer.requests == resolver.resolutions == []
