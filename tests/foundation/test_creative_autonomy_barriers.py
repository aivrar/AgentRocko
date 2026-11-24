"""Creative observations and example misses must not burn effect approvals."""
import json
import time

import pytest

from agent_rocko.api_contracts import build_api_contract_application_service_binding, load_api_examples
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    load_application_service_catalog,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.mediated_application_services import _all_tool_projections, application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_api_contracts import _context
from .test_comfy_wait import start
from .test_comfy_workflow_runtime import _runtime, _server
from .test_mediated_application_services import _chat_binding, _specialist_service


def context(tmp_path):
    return MediatedToolContext(workspace_root=tmp_path, operation_id="observe-op", workload_id="observe-work",
        invocation_id="observe-call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns())


@pytest.mark.parametrize("action", ["wait", "preview"])
def test_new_comfy_observation_tool_is_read_only_and_still_refuses_effects(tmp_path, action):
    calls = []
    services = _specialist_service("comfy.workflows", calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko", discovery_version=60))
    tool = registry.resolve("application.comfy.workflows.observe", "1.1.0")
    assert tool.definition.effect == "read_only" and not tool.definition.approval_required
    assert tool.definition.tool_id in {row["tool_id"] for row in registry.manifest(_chat_binding())["tools"]}
    tool.handler(context(tmp_path), {"payload_json": json.dumps({"action": action})})
    assert len(calls) == 1
    for effect in ("submit", "cancel", "status"):
        with pytest.raises(Exception, match="action|unsupported|allowed|scope"):
            tool.handler(context(tmp_path), {"payload_json": json.dumps({"action": effect, "refresh": True})})
    assert len(calls) == 1


def test_old_comfy_projection_cannot_observe_wait_or_preview(tmp_path):
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("comfy.workflows", calls), principal_id="capsule/rocko", discovery_version=59))
    old = registry.resolve("application.comfy.workflows.observe", "1.0.0")
    for action in ("wait", "preview"):
        with pytest.raises(Exception, match="action|unsupported|allowed|scope"):
            old.handler(context(tmp_path), {"payload_json": json.dumps({"action": action})})
    assert not calls


def test_wait_requires_exact_owner_before_private_http_and_makes_no_durable_change(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        start(runtime)
        before = runtime.operation_store.load("wait-owned")
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        def wait(owner):
            return registry.invoke("comfy.workflows", ApplicationServiceContext("wait-request",
                ApplicationPrincipal.internal(owner, ("comfy:invoke",))),
                {"action": "wait", "operation_id": "wait-owned"})
        original = runtime._client
        monkeypatch.setattr(runtime, "_client", lambda *args: pytest.fail("Foreign owner must not reach Comfy"))
        rejected = wait("other-owner")
        assert not rejected.ok and rejected.status == 404
        monkeypatch.setattr(runtime, "_client", original)
        state.job = {"status": "completed"}
        assert wait("operator-one").ok
        assert runtime.operation_store.load("wait-owned") == before
        assert not runtime.artifact_store.enumerate_manifests()
        assert state.prompt_count == 1


@pytest.mark.parametrize("alias", ["comfy.workflows.observe", "application.comfy.workflows.observe",
                                   "media.finish.observe"])
def test_known_observation_alias_resolves_only_examples_not_authority(alias):
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    response = registry.invoke("contracts.read", _context("contracts:read"),
        {"action": "examples", "capability_id": alias, "example_action": "absent-action"})
    assert response.ok and not response.result["examples"]
    assert response.result["available_example_count"] >= len(response.result["available_examples"])
    assert len(response.result["available_examples"]) <= 16
    assert all(row["capability_id"] == alias.removeprefix("application.").removesuffix(".observe")
               for row in response.result["available_examples"])
    assert "schema" in response.result["guidance"]


def test_example_miss_is_bounded_and_does_not_change_success_or_unfiltered_document():
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    def read(**filters):
        return registry.invoke("contracts.read", _context("contracts:read"), {"action": "examples", **filters})
    assert read().as_dict()["result"] == load_api_examples()
    missing = read(example_id="unknown-example")
    assert missing.ok and not missing.result["examples"]
    assert len(missing.result["available_examples"]) <= 16
    assert len(json.dumps(missing.as_dict()["result"])) < 6000
    for bad in ("not-a-service.observe", "application.orchestrators.create"):
        assert read(capability_id=bad).status == 400


def test_new_discovery_changes_only_observe_and_contract_projection():
    for definition in load_application_service_catalog():
        before = [tool.as_dict() for tool, _, _ in _all_tool_projections(definition, discovery_version=59)]
        after = [tool.as_dict() for tool, _, _ in _all_tool_projections(definition, discovery_version=60)]
        if definition.capability_id not in {"comfy.workflows", "contracts.read"}:
            assert before == after, definition.capability_id
