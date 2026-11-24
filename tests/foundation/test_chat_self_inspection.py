"""Versioned read-only self-inspection discovery, without live providers."""
from dataclasses import replace
import json

import pytest

from agent_rocko.application_services import ApplicationServiceRegistry, build_application_service_registry
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_chat_tool_preferences import compose
from .test_mediated_application_services import _specialist_service, _status
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor


def catalog(include_self=True, version=46):
    services = ApplicationServiceRegistry()
    capabilities = ["components.manage", "models.fleet", "orchestrators.manage", "resources.read"]
    if include_self:
        capabilities.append("implementation.read")
    for capability in capabilities:
        services.declare(_specialist_service(capability, []).definition(capability))
        services.bind(capability, lambda _context, payload: payload,
                      lambda cap=capability: _status(cap))
    services.freeze()
    return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko", discovery_version=version), discovery_version=version, include_model_discovery=True)


@pytest.mark.parametrize("context_tokens", [8192, 32768])
@pytest.mark.parametrize("policy_version,authorized", [("2.70.0", True), ("2.70.0", False), ("2.69.0", True), ("2.69.0", False), ("2.68.0", True), ("2.68.0", False), ("2.67.0", True), ("2.67.0", False), ("2.66.0", True), ("2.65.0", True), ("2.64.0", True), ("2.63.0", True), ("2.62.0", True), ("2.61.0", True), ("2.60.0", True), ("2.65.0", False), ("2.66.0", False)])
def test_bootstrap_read_is_authorized_optional_and_does_not_expand_recent_page(tmp_path, context_tokens, policy_version, authorized):
    env = _environment(tmp_path)
    binding = default_harness_routing_policy().bind("chat", env.binding.route, core_system_prompt="Core")
    env = replace(env, binding=replace(binding, policy_version=policy_version))
    provider = _ScriptedProvider(env.binding.route, [("Done.", ())])
    provider.context_tokens = context_tokens
    runner = compose(env, provider, catalog(authorized, 52 if policy_version == "2.70.0" else 51 if policy_version == "2.69.0" else 50 if policy_version == "2.68.0" else 49 if policy_version == "2.67.0" else 48 if policy_version == "2.66.0" else 47 if policy_version in {"2.64.0", "2.65.0"} else 46 if policy_version in {"2.62.0", "2.63.0"} else 45), lambda: ()).runner
    request = ModelRequest("self-inspection", (ModelMessage("user",
        "Tell me your current primary model. Do not create agents, run commands or download anything."),),
        max_output_tokens=1024)
    runner.run(request)
    policy = next(event for event in runner._events(request.request_id) if event.event_type == POLICY_EVENT)
    enabled = policy_version in {"2.61.0", "2.62.0", "2.63.0", "2.64.0", "2.65.0", "2.66.0", "2.67.0", "2.68.0", "2.69.0", "2.70.0"} and authorized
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
    assert runner.run(request).replayed
    assert len(provider.requests) == 1


def test_existing_policy_marker_keeps_old_selection_even_under_new_role(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        "chat", env.binding.route, core_system_prompt="Core"))
    provider = _ScriptedProvider(env.binding.route, [("Done.", ())])
    provider.context_tokens = 8192
    runner = compose(env, provider, catalog(), lambda: ()).runner
    append = runner._append
    def old_marker(*args, **kwargs):
        if kwargs.get("event_type") == POLICY_EVENT:
            kwargs["payload"].pop("self_inspection_schema_version", None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, "_append", old_marker)
    seen = []
    select = runner._turn_catalog
    def selection(*args, **kwargs):
        seen.append(kwargs["initial_self_inspection"])
        return select(*args, **kwargs)
    monkeypatch.setattr(runner, "_turn_catalog", selection)
    request = ModelRequest("legacy-policy", (ModelMessage("user", "Read configuration."),), max_output_tokens=512)
    runner.run(request)
    assert seen == [False]
    assert runner.run(request).replayed
    assert len(provider.requests) == 1


def test_live_self_model_tool_receipt_exposes_primary_and_absent_fixed_reviewer(tmp_path, monkeypatch):
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
    selected = []
    original = MediatedModelToolTurnRunner._turn_catalog
    def inspect_selection(self, *args, **kwargs):
        selected.append(kwargs.get("initial_self_inspection", False))
        return original(self, *args, **kwargs)
    monkeypatch.setattr(MediatedModelToolTurnRunner, "_turn_catalog", inspect_selection)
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
    assert len(selected) >= 2 and not any(selected)  # The bootstrap ended with policy 2.77 (`mediated_model_tools.py:953`).
    assert broker.snapshot()["active_count"] == 0
