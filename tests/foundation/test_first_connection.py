"""First-connection behavior through existing authorities; all providers offline."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading

import pytest

from agent_rocko.application_services import ApplicationServiceError, build_application_service_registry
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.harness_application_services import build_harness_application_service_bindings
from agent_rocko.harness_bootstrap import HarnessBootstrap, model_harness_from_environment
from agent_rocko.harness_event_store import HarnessEventStore, operation_stream_id
from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from .test_endpoint_configuration_service import manager, context, route, save
from .test_endpoint_credentials import ui
from .test_harness_application_services import _context
from .test_harness_bootstrap import _configure
from .test_model_harness_runtime import FakeExecutor, _session, _runtime, _operation_arguments


def select(m, settings, revision=0, command="select-primary"):
    return handle_endpoint_configuration(m, context(), {"action": "endpoints.harness_save",
        "settings": settings, "expected_revision": revision, "command_id": command})["saved"]


def chat_route(**changes):
    # A 16K endpoint has room for the first chat's instructions, tools and reply.
    return route(context_tokens=16384, **changes)


def clean_roles(monkeypatch):
    for key in tuple(os.environ):
        if key.startswith(("AR_HARNESS_WORKER_", "AR_HARNESS_REVIEWER_")) or key == "AR_HARNESS_PRIMARY_ROUTE_REF":
            monkeypatch.delenv(key)


def test_fresh_settings_are_available_without_model_calls_or_a_primary(tmp_path):
    m = manager(tmp_path)
    assert m.load_pool().configured_model_routes() == []
    status = handle_endpoint_configuration(m, context(), {"action": "endpoints.status"})
    assert status["available"] and status["saved"]["revision"] == 0
    assert status["harness"]["primary"] == {
        "configured_route_ref": None, "loaded_route_ref": None,
        "configured_cli_transport": None, "loaded_transport": None}
    assert "AR_ENABLE_MODEL_HARNESS" not in startup_environment(status["harness"]["saved"], {})


@pytest.mark.parametrize("local", [False, True])
def test_one_saved_endpoint_is_the_explicit_primary_after_restart(tmp_path, monkeypatch, local):
    m = manager(tmp_path)
    old_pool = m.load_pool()
    selected = chat_route(timeout_seconds=240, **({"endpoint": "http://127.0.0.1:1234/v1", "privacy": "local_only"} if local else {}))
    save(m, [selected])
    settings = {**defaults(), "primary_route_ref": selected["route_ref"], "provider_limits": {"example": 2}, "model_timeout_seconds": 90}
    saved = select(m, settings)
    assert old_pool.configured_model_routes() == []
    assert m.status()["harness"]["restart_required"]
    exported = startup_environment(saved, {}, endpoint_routes=m.store.snapshot()["routes"])
    assert exported["AR_ENABLE_MODEL_HARNESS"] == "1"
    assert exported["AR_HARNESS_PRIMARY_ROUTE_REF"] == selected["route_ref"]
    assert exported["AR_HARNESS_WORKER_ENDPOINT"] == selected["endpoint"]
    assert not any(key.startswith("AR_HARNESS_REVIEWER_") for key in exported)
    _configure(monkeypatch, tmp_path)
    clean_roles(monkeypatch)
    for key, value in exported.items():
        monkeypatch.setenv(key, value)
    restarted = manager(tmp_path)
    pool = restarted.load_pool()
    primary = pool.executor(selected["route_ref"])
    assert primary.adapter.timeout_seconds == 90  # one shared owner retains the global primary timeout
    bootstrap = model_harness_from_environment(worker_executor=primary)
    resolver = ProductionModelRouteExecutionResolver(bootstrap, None)
    resolver.endpoint_pool = pool
    assert bootstrap.runtime.worker is primary and bootstrap.runtime.reviewer is None
    assert resolver.resolve("model-route:worker", capsule_id="rocko", dispatch_id="one") is primary
    assert resolver.resolve(selected["route_ref"], capsule_id="rocko", dispatch_id="two").delegate is primary
    assert restarted.status()["harness"]["primary"]["loaded_route_ref"] == selected["route_ref"]
    assert not restarted.status()["harness"]["restart_required"]


def test_small_endpoint_primary_refusal_matches_chat_admission(tmp_path):
    m = manager(tmp_path)
    selected = route(context_tokens=8192)
    save(m, [selected])
    worker = m.load_pool().executor(selected["route_ref"])
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path / "events.sqlite3"), worker)
    output = runtime._chat_output_ceiling(worker, system_context=None, retained_events=())
    with pytest.raises(ModelProviderError) as admission:
        runtime._chat_context_projector(worker, phase="chat", system_context=None, max_output_tokens=output)
    assert admission.value.code == "context_budget_exhausted"
    before = m.harness_settings.snapshot()
    with pytest.raises(ApplicationServiceError, match="has 8,192 tokens, chat needs about") as refused:
        select(m, {**defaults(), "primary_route_ref": selected["route_ref"]})
    from agent_rocko.chat_history_budget import chat_window_status
    assert refused.value.code == "models.endpoints.chat_window"
    assert str(refused.value) == chat_window_status(worker, configured=output, master=True)["chat_window_message"]
    assert "has 8,192 tokens, chat needs about" in admission.value.chat_window_message
    assert m.harness_settings.snapshot() == before


def test_primary_alias_and_explicit_endpoint_share_one_capacity_permit(tmp_path, monkeypatch):
    m = manager(tmp_path)
    save(m, [route(capacity=1)])
    pool = m.load_pool()
    primary = pool.executor("endpoint:example")
    bootstrap = HarnessBootstrap(ModelHarnessRuntime(HarnessEventStore(tmp_path / "events.sqlite3"), primary), tmp_path)
    resolver = ProductionModelRouteExecutionResolver(bootstrap, None)
    resolver.endpoint_pool = pool
    entered, release = threading.Event(), threading.Event()
    def blocked(request, **kwargs):
        entered.set()
        assert release.wait(5)
        return "finished"
    monkeypatch.setattr(primary.adapter, "execute", blocked)
    request = ModelRequest("primary-capacity", (ModelMessage("user", "hello"),))
    with ThreadPoolExecutor(max_workers=1) as threads:
        work = threads.submit(bootstrap.runtime.worker.execute, request)
        try:
            assert entered.wait(5)
            with pytest.raises(ModelRouteExecutionUnavailable) as rejected:
                resolver.resolve("endpoint:example", capsule_id="rocko", dispatch_id="two").execute(request)
            assert rejected.value.code == "capacity_exhausted"
        finally:
            release.set()
        assert work.result() == "finished"
    assert pool.route_statuses()[0]["active_invocation_count"] == 0


@pytest.mark.parametrize("transport", ["codex_cli", "grok_cli", "claude_agent_sdk"])
def test_one_cli_primary_bootstraps_without_reviewer(tmp_path, monkeypatch, transport):
    _configure(monkeypatch, tmp_path)
    clean_roles(monkeypatch)
    settings = {**defaults(), "cli": {"worker": {"transport": transport, "model": "primary-model",
        "reasoning_effort": "medium", "context_tokens": 8192, "capacity": 1}}}
    for key, value in startup_environment({"revision": 1, "sha256": "a" * 64, "settings": settings}, {}).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AR_HARNESS_WORKER_EXECUTABLE", sys.executable)
    bootstrap = model_harness_from_environment()
    assert bootstrap.runtime.reviewer is None
    assert [item["route_ref"] for item in bootstrap.fixed_route_statuses()] == ["model-route:worker"]


def test_explicit_partial_reviewer_still_fails_bootstrap(tmp_path, monkeypatch):
    _configure(monkeypatch, tmp_path)
    monkeypatch.delenv("AR_HARNESS_REVIEWER_ENDPOINT")
    with pytest.raises(ValueError, match="AR_HARNESS_REVIEWER_ENDPOINT"):
        model_harness_from_environment()


def test_primary_does_not_mix_with_explicit_worker_launch_or_saved_worker_cli():
    settings = {**defaults(), "primary_route_ref": "endpoint:example"}
    snapshot = {"revision": 1, "sha256": "a" * 64, "settings": settings}
    exported = startup_environment(snapshot, {"AR_HARNESS_WORKER_ENDPOINT": "http://127.0.0.1:1234/v1"})
    assert "AR_HARNESS_PRIMARY_ROUTE_REF" not in exported
    assert not any(key.startswith("AR_HARNESS_WORKER_") for key in exported)
    settings["cli"]["worker"] = {"transport": "codex_cli", "model": "a", "reasoning_effort": "medium", "context_tokens": 8192, "capacity": 1}
    with pytest.raises(ValueError, match="either"):
        normalize_settings(settings)


def test_selected_endpoint_and_credential_cannot_be_removed_until_cleared(tmp_path):
    m = manager(tmp_path)
    metadata = m.credentials.save("example", "primary", "synthetic-offline-key", base_url="https://example.test/v1")
    save(m, [chat_route(credential_ref="example:primary")])
    settings = {**defaults(), "primary_route_ref": "endpoint:example"}
    select(m, settings)
    remove_route = {"action": "endpoints.remove", "route_ref": "endpoint:example", "expected_revision": 1, "command_id": "remove"}
    remove_key = {"action": "endpoints.credential_remove", "credential_ref": "example:primary", "expected_version": metadata["version"]}
    for ctx, payload in ((context(), remove_route), (ui(), remove_key)):
        with pytest.raises(ApplicationServiceError, match="primary") as rejected:
            handle_endpoint_configuration(m, ctx, payload)
        assert rejected.value.code == "models.endpoints.invalid_request"
    assert m.store.snapshot()["revision"] == 1 and m.credentials.list()
    select(m, {**settings, "primary_route_ref": None}, revision=1, command="clear")
    assert handle_endpoint_configuration(m, ui(), remove_key)["removed"]
    assert handle_endpoint_configuration(m, context(), remove_route)["saved"]["routes"] == []


def test_missing_primary_or_missing_primary_key_cannot_be_selected(tmp_path):
    m = manager(tmp_path)
    settings = {**defaults(), "primary_route_ref": "endpoint:example"}
    with pytest.raises(ApplicationServiceError, match="primary endpoint is missing"):
        select(m, settings)
    m.credentials.save("example", "primary", "synthetic-offline-key", base_url="https://example.test/v1")
    save(m, [chat_route(credential_ref="example:primary")])
    m.credentials.delete("example:primary")
    with pytest.raises(ApplicationServiceError, match="credential is unavailable"):
        select(m, settings)
    assert m.harness_settings.snapshot()["revision"] == 0


def test_damaged_primary_dependency_remains_repairable_through_saved_settings(tmp_path, monkeypatch):
    m = manager(tmp_path)
    m.credentials.save("example", "primary", "synthetic-offline-key", base_url="https://example.test/v1")
    save(m, [chat_route(credential_ref="example:primary")])
    saved = select(m, {**defaults(), "primary_route_ref": "endpoint:example"})
    exported = startup_environment(saved, {}, endpoint_routes=m.store.snapshot()["routes"])
    # Simulate external credential loss, not the guarded application remove action.
    m.credentials.delete("example:primary")
    clean_roles(monkeypatch)
    for key, value in exported.items():
        monkeypatch.setenv(key, value)
    restarted = manager(tmp_path)
    with pytest.raises(ValueError, match="credential is unavailable"):
        restarted.load_pool()
    restarted.load_error = "API route configuration failed (ValueError). Check Connections."
    status = restarted.status()
    assert status["available"] and status["harness"]["error"] and status["load_error"]
    cleared = select(restarted, {**saved["settings"], "primary_route_ref": None}, revision=1, command="repair")
    assert cleared["settings"]["primary_route_ref"] is None


def test_chat_catalog_and_review_failure_need_no_fake_reviewer(tmp_path):
    worker = FakeExecutor("one", "primary", ["Ready to help connect another model."], port=1234)
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path / "events.sqlite3"), worker)
    bootstrap = HarnessBootstrap(runtime, tmp_path)
    resolver = ProductionModelRouteExecutionResolver(bootstrap, None)
    registry = build_application_service_registry(build_harness_application_service_bindings(
        bootstrap, build_id="test", instance_id="test", model_route_resolver=resolver))
    answer = registry.invoke("harness.chat", _context(), {"session_id": "first", "request_id": "hello", "prompt": "Help me get started"})
    assert answer.ok and answer.result["result"]["content"] == "Ready to help connect another model."
    assert registry.invoke("models.manage", _context(), {"action": "status"}).result["reviewer"] is None
    models = registry.invoke("models.catalog", _context(), {}).result["models"]
    assert not any(row.get("route_ref") == "model-route:reviewer" for row in models)
    with pytest.raises(ModelRouteExecutionUnavailable) as missing:
        resolver.resolve("model-route:reviewer", capsule_id="review", dispatch_id="one")
    assert missing.value.code == "route_missing"
    with pytest.raises(ModelProviderError) as rejected:
        runtime.analyze_repository(_session(), **_operation_arguments(tmp_path), start=True)
    assert rejected.value.code == "reviewer_unavailable"
    assert not runtime.store.read_stream(operation_stream_id(_session(), "operation-1"))
    assert len(worker.requests) == 1


def test_rocko_self_awareness_and_chat_work_without_reviewer(tmp_path):
    from .test_orchestrator_fabric import _capacity_fabric
    fabric, worker = _capacity_fabric(tmp_path)
    fabric.harness.runtime.reviewer = None
    answer = fabric.chat(capsule_id="rocko", request_id="hello", prompt="What can you help configure?")
    assert answer["result"]["content"] == "capacity replay marker"
    assert fabric.self_model()["durable_state"]["harness_routing"]["reviewer_route"] is None
    assert len(worker.requests) == 1


def test_product_state_and_component_fallback_catalog_omit_absent_reviewer(tmp_path):
    from agent_rocko.product_state_domain_providers import ModelRouteStateProvider
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_component_application_services import _catalog, _context as component_context
    worker = FakeExecutor("one", "primary", [], port=1234)
    bootstrap = HarnessBootstrap(ModelHarnessRuntime(HarnessEventStore(tmp_path / "events.sqlite3"), worker), tmp_path)
    section = ModelRouteStateProvider(bootstrap).read_supplemental(after_item_id=None, limit=10, observed_at_ns=100)
    assert [item.role for item in section.items] == ["worker"]
    authority = OptionalComponentStateAuthority(tmp_path / "components", catalog=_catalog())
    fleet = {binding.capability_id: binding for binding in build_component_application_service_bindings(
        authority, model_harness=bootstrap)}["models.fleet"]
    result = fleet.handler(component_context("models:read"), {"action": "routes"})
    assert [row["route_ref"] for row in result["configured_routes"]] == ["model-route:worker"]


def test_saved_reviewed_operation_refuses_before_any_worker_after_reviewer_removed(tmp_path):
    from .test_orchestration_workflow import _Scenario
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.fabric.create_operation(operation_id="saved", owner_capsule_id="rocko",
        workloads=scenario.workloads, attached_client_ids=[], command_id="saved-create")
    scenario.fabric.harness.runtime.reviewer = None
    with pytest.raises(ModelRouteExecutionUnavailable) as rejected:
        scenario.fabric.run_operation(operation_id="saved", run_id="saved-run", max_workers=2)
    assert rejected.value.code == "route_missing"
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()["active_count"] == 0


def test_a_reviewer_moved_to_a_pool_route_runs_without_the_default_reviewer(tmp_path):
    # Source114's guard: the default reviewer's absence stops only a review that still uses it.
    from dataclasses import replace
    from .test_orchestration_workflow import _Scenario
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.fabric.create_operation(operation_id="moved", owner_capsule_id="rocko",
        workloads=scenario.workloads, attached_client_ids=[], command_id="moved-create")
    scenario.fabric.harness.runtime.reviewer = None
    def moved(capsules, spec):
        capsule = capsules[str(spec["capsule_id"])]
        return replace(capsule, model_route_ref="model-route:pool-test") if spec["role"] == "reviewer" else capsule
    scenario.fabric._workload_capsule = moved
    try:
        scenario.fabric.run_operation(operation_id="moved", run_id="moved-run", max_workers=2)
    except Exception as error:  # The made-up pool route may fail later; the missing-reviewer stop must not.
        assert "Add an independent reviewer in Connections" not in str(error)


def test_new_reviewed_operation_cannot_publish_without_a_review_route(tmp_path):
    from .test_orchestration_workflow import _Scenario
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.fabric.harness.runtime.reviewer = None
    scenario.fabric.model_route_execution_resolver = ProductionModelRouteExecutionResolver(scenario.fabric.harness, None)
    with pytest.raises(ModelRouteExecutionUnavailable) as rejected:
        scenario.fabric.create_operation(operation_id="absent-review", owner_capsule_id="rocko",
            workloads=scenario.workloads, attached_client_ids=[], command_id="no-review-create")
    assert rejected.value.code == "route_missing"
    assert scenario.fabric._operation_authority("absent-review").snapshot() is None
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()["active_count"] == 0


def test_completed_reviewed_operation_replays_after_fixed_reviewer_removed(tmp_path):
    runtime, worker, reviewer = _runtime(tmp_path, ["Inspected evidence."])
    (tmp_path / "sample.txt").write_text("evidence")
    args = _operation_arguments(tmp_path)
    first = runtime.analyze_repository(_session(), **args, start=True)
    runtime.reviewer = None
    replay = runtime.analyze_repository(_session(), **args, start=True)
    assert replay.replayed and replay.result == first.result
    assert len(worker.requests) == len(reviewer.requests) == 1


def test_explicit_independent_pool_reviewers_work_without_fixed_reviewer(tmp_path):
    from agent_rocko.endpoint_model_pool import EndpointModelPool
    from .test_orchestration_workflow import _Scenario
    from .test_orchestrator_fabric import _create_route_bound_capsule
    scenario = _Scenario(tmp_path, mode="approved", create_capsules=False)
    adapters = {"resolved.worker": scenario.worker, "resolved.reviewer": scenario.reviewer}
    configurations = [
        {"route_ref": "endpoint:" + role, "provider_id": adapter.route.provider_id,
         "endpoint": adapter.route.endpoint, "model": adapter.route.model,
         "privacy": adapter.route.privacy, "context_tokens": 8192, "capacity": 2}
        for role, adapter in (("worker", scenario.worker), ("reviewer", scenario.reviewer))
    ]
    def adapter_factory(model_route, **kwargs):
        adapter = adapters[model_route.provider_id]
        adapter.context_tokens = kwargs["context_tokens"]
        return adapter
    pool = EndpointModelPool(configurations, None,
        provider_limits={provider: 2 for provider in adapters}, adapter_factory=adapter_factory)
    scenario.fabric.harness.runtime.worker = pool.executor("endpoint:worker")
    scenario.fabric.harness.runtime.reviewer = None
    resolver = ProductionModelRouteExecutionResolver(scenario.fabric.harness, None)
    resolver.endpoint_pool = pool
    scenario.fabric.model_route_execution_resolver = resolver
    for spec in scenario.workloads:
        _create_route_bound_capsule(scenario.fabric, capsule_id=spec["capsule_id"],
            capsule_kind=spec["role"], model_route_ref="endpoint:" + spec["role"])
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "accepted"
    assert len(scenario.worker.requests) == len(scenario.reviewer.requests) == 2
    assert not scenario.bootstrap_worker.requests and not scenario.bootstrap_reviewer.requests
    scenario.assert_persisted(outcome)
    assert all(row["active_invocation_count"] == 0 for row in pool.route_statuses())
