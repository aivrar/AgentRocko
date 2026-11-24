"""User and agent reviews share frozen releases while bundled replay remains."""
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.optional_components import OptionalComponentStateAuthority
from .test_component_application_services import _NativeManager
from .test_optional_native_releases import service


def test_current_native_review_defaults_latest_and_bundled_is_explicit(tmp_path):
    releases, resolver, values = service(tmp_path)
    state = OptionalComponentStateAuthority(tmp_path / "base-state")
    native = _NativeManager()
    jobs = SimpleNamespace(latest_releases=releases)
    handler = {row.capability_id: row for row in build_component_application_service_bindings(
        state, native_manager=native, runtime_updates=jobs)}["components.manage"].handler
    context = ApplicationServiceContext("review-one", ApplicationPrincipal.internal("first-party-ui:test", ("components:manage",)))
    payload = {"action": "native_review", "component_id": values[0]["component_id"], "confirm_expensive": True}
    bundle = handler(context, payload)
    assert bundle["schema_version"] == 3 and not bundle["executes_commands"]
    assert bundle["upstream_review"]["source_revision"] == values[0]["revision"]
    assert releases.validate_bundle(bundle, values[0]["component_id"], owner_id="user")
    assert handler(context, payload) == bundle
    assert resolver.calls == 1 and native.calls == []
    bundled = handler(context, {**payload, "release_target": "bundled"})
    assert bundled["executes_commands"] is False
    assert native.calls == [("plan", values[0]["component_id"], True)]
    for wrong in ({}, "unknown"):
        with pytest.raises(ApplicationServiceError) as error:
            handler(context, {**payload, "release_target": wrong})
        assert error.value.status == 409


def test_expensive_review_requires_authorization_before_upstream_lookup(tmp_path):
    releases, resolver, values = service(tmp_path)
    state = OptionalComponentStateAuthority(tmp_path / "base-state")
    handler = {row.capability_id: row for row in build_component_application_service_bindings(
        state, native_manager=_NativeManager(), runtime_updates=SimpleNamespace(latest_releases=releases))}["components.manage"].handler
    context = ApplicationServiceContext("unconfirmed", ApplicationPrincipal.internal("worker", ("components:manage",)))
    with pytest.raises(ApplicationServiceError, match="Confirm"):
        handler(context, {"action": "native_review", "component_id": values[0]["component_id"]})
    assert resolver.calls == 0


def test_generic_current_install_returns_a_durable_job_and_never_uses_bundled_installer(tmp_path):
    from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
    from .test_runtime_update_controls import finish
    releases, _, values = service(tmp_path)
    state = OptionalComponentStateAuthority(tmp_path / "base-state")
    native = _NativeManager()
    native.install_root = tmp_path / "base-runtime"
    jobs = RuntimeUpdateJobs(tmp_path / "runtime-jobs", inventory=None, cli_updates=None,
        native_manager=native, latest_releases=releases,
        native_runner=lambda *args: {"components": [{"component_id": values[0]["component_id"], "update_phase": "deferred"}]})
    handler = {row.capability_id: row for row in build_component_application_service_bindings(
        state, native_manager=native, runtime_updates=jobs)}["components.manage"].handler
    context = ApplicationServiceContext("review-one", ApplicationPrincipal.internal("worker", ("components:manage",)))
    try:
        review = handler(context, {"action": "native_review", "component_id": values[0]["component_id"], "confirm_expensive": True})
        assert isinstance(review["upstream_review"]["checked_at_ns"], str)
        assert isinstance(releases.read(review["upstream_review"]["review_reference"], owner_id="worker")["preparation"]["release"]["checked_at_ns"], int)
        job = handler(context, {"action": "native_install", "component_id": values[0]["component_id"],
            "reviewed_bundle": review, "confirmed": True, "operation_id": "one", "timeout_seconds": 30})
        assert job["job_id"].startswith("runtime-update-")
        assert finish(jobs, job["job_id"])["state"] == "deferred"
        assert native.calls == []
    finally:
        jobs.stop()


def test_bundled_requests_cannot_succeed_without_switching_selected_runtime(tmp_path):
    from .test_optional_release_scopes import install_scope
    from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
    releases, _, values = service(tmp_path)
    scope = install_scope(tmp_path / "fixture-install", releases.scopes, *values)
    releases.scopes.activate(scope, expected_revision=0)
    state = OptionalComponentStateAuthority(tmp_path / "base-state")
    native = _NativeManager()
    native.install_root = tmp_path / "base-runtime"
    jobs = RuntimeUpdateJobs(tmp_path / "runtime-jobs", inventory=None, cli_updates=None,
        native_manager=native, native_runner=lambda *a: None, latest_releases=releases)
    handler = {row.capability_id: row for row in build_component_application_service_bindings(
        state, native_manager=native, runtime_updates=jobs)}["components.manage"].handler
    context = ApplicationServiceContext("bundled", ApplicationPrincipal.internal("user", ("components:manage",)))
    component = values[0]["component_id"]
    before = state.observe()
    try:
        with pytest.raises(ApplicationServiceError, match="would not switch"):
            handler(context, {"action": "native_review", "component_id": component,
                "confirm_expensive": True, "release_target": "bundled"})
        with pytest.raises(ApplicationServiceError, match="would not switch"):
            handler(context, {"action": "native_install", "component_id": component,
                "reviewed_bundle": {}, "confirmed": True, "operation_id": "bundled", "timeout_seconds": 30})
        with pytest.raises(ValueError, match="would not switch"):
            jobs.submit("native_install", owner_id="user", operation_id="bundled", component_id=component,
                reviewed_bundle={}, confirmed=True, timeout_seconds=30)
        assert jobs.list()["jobs"] == [] and native.calls == []
        assert scopes_current(releases, component) == scope
        assert state.observe() == before
    finally:
        jobs.stop()


def scopes_current(releases, component):
    return releases.scopes.selected(component)["scope_id"]


def test_capabilities_advertise_only_current_native_recipes_that_are_composed(tmp_path):
    releases, _, values = service(tmp_path)
    state = OptionalComponentStateAuthority(tmp_path / "base-state")
    context = ApplicationServiceContext("capabilities", ApplicationPrincipal.internal("user", ("components:read",)))
    def capabilities(jobs):
        return {row.capability_id: row for row in build_component_application_service_bindings(
            state, native_manager=_NativeManager(), runtime_updates=jobs)}["components.read"].handler(context, {"action": "capabilities"})
    assert capabilities(None)["current_native_component_ids"] == []
    ids = capabilities(SimpleNamespace(latest_releases=releases))["current_native_component_ids"]
    assert values[0]["component_id"] in ids
    assert "inference.ninfer-3090" in ids and "inference.vllm" not in ids  # red1: NInfer's recipe is composed now
    assert all(releases.supports(component) for component in ids)
