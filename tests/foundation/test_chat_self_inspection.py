"""Versioned read-only self-inspection discovery, without live providers."""
from dataclasses import replace
import json

import pytest

from agent_rocko.application_services import (
    ApplicationServiceRegistry, build_application_service_registry, declare_application_service_catalog,
)
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import TOOL_DISCOVERY_SCHEMA_VERSIONS
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_chat_tool_preferences import compose
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor


def catalog(include_self, version):
    services = ApplicationServiceRegistry()
    definitions = declare_application_service_catalog(services)
    services.freeze()
    snapshot = {"capabilities": [
        {"capability_id": definition.capability_id, "status": {"accepts_requests": True}}
        for definition in definitions
        if include_self or definition.capability_id != "implementation.read"
    ]}
    return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko", discovery_version=version, catalog_snapshot=snapshot),
        discovery_version=version, include_model_discovery=True)


DISCOVERY_BY_POLICY = {
    "2.60.0": 44, "2.61.0": 45, "2.62.0": 46, "2.63.0": 46, "2.64.0": 47, "2.65.0": 47,
    "2.66.0": 48, "2.67.0": 49, "2.68.0": 50, "2.69.0": 51, "2.70.0": 52,
    "2.77.0": 57, "2.78.0": 58, "2.158.0": 133, "2.159.0": 134,
}


@pytest.mark.parametrize("context_tokens", [8192, 32768])
@pytest.mark.parametrize("policy_version,authorized", [("2.159.0", True), ("2.159.0", False),
    ("2.158.0", True), ("2.78.0", True), ("2.77.0", True), ("2.70.0", True), ("2.70.0", False), ("2.69.0", True), ("2.69.0", False), ("2.68.0", True), ("2.68.0", False), ("2.67.0", True), ("2.67.0", False), ("2.66.0", True), ("2.65.0", True), ("2.64.0", True), ("2.63.0", True), ("2.62.0", True), ("2.61.0", True), ("2.60.0", True), ("2.65.0", False), ("2.66.0", False)])
def test_bootstrap_read_is_authorized_optional_and_does_not_expand_recent_page(tmp_path, context_tokens, policy_version, authorized):
    env = _environment(tmp_path)
    binding = default_harness_routing_policy().bind("chat", env.binding.route, core_system_prompt="Core")
    env = replace(env, binding=replace(binding, policy_version=policy_version))
    provider = _ScriptedProvider(env.binding.route, [("Done.", ())])
    provider.context_tokens = context_tokens
    discovery = DISCOVERY_BY_POLICY[policy_version]
    # Exercise the real local catalog before the companion piece adds discovery 134.
    if policy_version == "2.159.0" and discovery not in TOOL_DISCOVERY_SCHEMA_VERSIONS:
        discovery = max(TOOL_DISCOVERY_SCHEMA_VERSIONS)
    runner = compose(env, provider, catalog(authorized, discovery), lambda: ()).runner
    request = ModelRequest("self-inspection", (ModelMessage("user", "Hello."),), max_output_tokens=1024)
    runner.run(request)
    policy = next(event for event in runner._events(request.request_id) if event.event_type == POLICY_EVENT)
    enabled = policy_version not in {"2.60.0", "2.78.0", "2.158.0"} and authorized
    assert (policy.payload.get("self_inspection_schema_version") == 1) is enabled
    assert policy.payload["preferred_tool_ids"] == []
    assert policy.payload["recent_schema_page_bytes"] == 24576
    sent = provider.requests[0]
    names = {tool.name for tool in sent.tools}
    if enabled:
        assert "application_implementation_read" in names
    if not authorized:
        assert "application_implementation_read" not in names
    assert {"tool_schema", "tool_catalog_page"} <= names
    assert len(sent.tools) <= runner._context_tool_limit(context_tokens)
    assert runner.last_tool_visibility["optional_schema_target_bytes"] <= (24576 if enabled else 32768)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= context_tokens
    assert len(provider.requests) == 1


def test_interrupted_2158_run_resumes_with_the_same_ordered_tool_schemas(tmp_path, monkeypatch):
    def legacy_env(root):
        env = _environment(root)
        policy = replace(default_harness_routing_policy(), version="2.158.0")
        return replace(env, binding=policy.bind("chat", env.binding.route, core_system_prompt="Core"))

    def runner_for(env):
        provider = _ScriptedProvider(env.binding.route, [("Done.", ())])
        provider.context_tokens = 8192
        runner = compose(env, provider, catalog(True, DISCOVERY_BY_POLICY["2.158.0"]), lambda: ()).runner
        return runner, provider

    request = ModelRequest("legacy-policy", (ModelMessage("user", "Hello."),), max_output_tokens=1024)
    reference, reference_provider = runner_for(legacy_env(tmp_path / "reference"))
    reference.run(request)
    expected = reference_provider.requests[0].tools

    env = legacy_env(tmp_path / "saved")
    saved, saved_provider = runner_for(env)

    def interrupt(*args, **kwargs):
        raise RuntimeError("interrupted after policy was saved")

    monkeypatch.setattr(saved, "_load_task_budget", interrupt)
    with pytest.raises(RuntimeError, match="interrupted after policy was saved"):
        saved.run(request)
    assert not saved_provider.requests
    policy = next(event for event in saved._events(request.request_id) if event.event_type == POLICY_EVENT)
    assert "self_inspection_schema_version" not in policy.payload

    resumed, provider = runner_for(env)
    result = resumed.run(request)
    assert not result.replayed
    assert len(provider.requests) == 1
    assert provider.requests[0].tools == expected


def test_live_self_model_tool_receipt_exposes_primary_and_absent_fixed_reviewer(tmp_path):
    worker = _ToolExecutor([
        ("", (ModelToolCall("inspect", "application_implementation_read",
                             {"payload": {"action": "self_model"}}),)),
        ("Primary inspected; no fixed reviewer configured.", ()),
        ("Primary inspected; no fixed reviewer configured.", ()),  # Source313a: a look-only turn is told once, so the answer is sent again.
    ])
    worker.context_tokens = 65536
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    fabric.harness.runtime.reviewer = None
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(services, refresh_source=False)
    answer = fabric.chat(capsule_id="rocko", request_id="inspect-first-connection",
        prompt="Inspect your current model and reviewer using read-only tools.")
    assert answer["result"]["content"] == (
        "Primary inspected; no fixed reviewer configured.\n\n"
        "Host record for this turn: no workflow was started and no file changed.")
    assert "application_implementation_read" in {tool.name for tool in worker.requests[0].tools}
    tool_messages = [message for message in worker.requests[1].messages if message.role == "tool"]
    assert len(tool_messages) == 1
    body = json.loads(tool_messages[0].content)
    assert body["status"] == "succeeded", body
    routing = body["result"]["result"]["durable_state"]["harness_routing"]
    assert routing["worker_route"]["model"] == worker.route.model
    assert routing["reviewer_route"] is None
    assert broker.snapshot()["active_count"] == 0
