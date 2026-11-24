"""Explicit compact configuration facts without weakening full inspection."""
from dataclasses import replace
import json

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.model_provider import ModelRoute
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestrator_fabric import _fabric, _mediated_chat_fabric, _ToolExecutor


def _registry(fabric):
    return build_application_service_registry(build_orchestrator_application_service_bindings(fabric))


@pytest.mark.parametrize("enabled", [True, False])
def test_compact_view_reports_exact_defaults_and_keeps_full_view(tmp_path, enabled):
    if enabled:
        fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor((("Done", ()),)))
        fabric.harness.runtime.reviewer = None
    else:
        fabric = _fabric(tmp_path)
    registry = _registry(fabric)
    context = ApplicationServiceContext("compact", ApplicationPrincipal.internal("user", ("implementation:read",)))
    full = registry.invoke("implementation.read", context, {"action": "self_model"})
    compact = registry.invoke("implementation.read", context, {"action": "self_model", "view": "harness"})
    assert full.status == compact.status == 200
    assert compact.result["scope"] == "configured_defaults_not_current_call"
    assert compact.result["model_harness_enabled"] is enabled
    routing = full.result["durable_state"]["harness_routing"]
    expected = None if routing is None else {key: routing[key] for key in (
        "policy_id", "policy_version", "policy_sha256", "worker_route", "reviewer_route")}
    assert compact.result["harness_routing"] == expected
    assert compact.result["observed_at_ns"] > 0
    assert len(json.dumps(compact.as_dict()["result"]).encode()) < 2048
    assert "durable_state" in full.result and "sources" in full.result


@pytest.mark.parametrize("payload", [
    {"action": "self_model", "view": "unknown"},
    {"action": "self_model", "view": []},
    {"action": "verify_donor_sources", "view": "harness"},
])
def test_invalid_view_is_refused_before_inspection(tmp_path, monkeypatch, payload):
    fabric = _fabric(tmp_path)
    def unexpected(**kwargs):
        pytest.fail("invalid view must not inspect any state")
    monkeypatch.setattr(fabric, "self_model", unexpected)
    context = ApplicationServiceContext("invalid", ApplicationPrincipal.internal("user", ("implementation:read",)))
    outcome = _registry(fabric).invoke("implementation.read", context, payload)
    assert outcome.status == 400


def test_compact_view_retains_read_permission(tmp_path):
    fabric = _fabric(tmp_path)
    context = ApplicationServiceContext("denied", ApplicationPrincipal.internal("user", ()))
    outcome = _registry(fabric).invoke("implementation.read", context, {"action": "self_model", "view": "harness"})
    assert outcome.status == 403


def test_new_guidance_uses_same_discovery_and_explicit_default_scope():
    policy = default_harness_routing_policy()
    binding = policy.bind("chat", ModelRoute("test", "http://127.0.0.1:1234/v1", "test"), core_system_prompt="Core")
    # Source191: at least the versions that brought this guidance; the current ones move with every policy change.
    assert tuple(map(int, policy.version.split('.'))) >= (2, 76, 0)
    assert tuple(map(int, binding.role.version.split('.'))) >= (1, 13, 0)
    assert '{"action":"self_model","view":"harness"}' in binding.role.instructions
    assert "not this call's model" in binding.role.instructions
    assert "check is a self-check, not independent review" in binding.role.instructions
    assert "A missing fixed reviewer does not prove there are no reviewer choices" in binding.role.instructions
    assert "CLI subscriptions as well as APIs" in binding.role.instructions
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.75.0")) == 56
    assert tool_discovery_version_for_binding(binding) >= 56
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.74.0")) == 56


def test_compact_tool_result_stays_inline_for_16k_model(tmp_path):
    from agent_rocko.model_tool_contracts import ModelToolCall
    # Source191: a 16k model's first turn carries only coordination plus the catalog and schema tools, so it reads
    # the tool's schema first (the real discovery path), then calls it.
    worker = _ToolExecutor([
        ("", (ModelToolCall("schema", "tool_schema", {"tool_id": "application.implementation.read"}),)),
        ("", (ModelToolCall("inspect", "application_implementation_read", {
            "payload": {"action": "self_model", "view": "harness"},  # Source191: the current argument shape.
        }),)),
        ("Configured primary inspected; choose the desired coding task first.", ()),
        ("Configured primary inspected; choose the desired coding task first.", ()),  # Source313a: a look-only turn is told once, so the answer is sent again.
    ])
    worker.context_tokens = 16384
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    registry = _registry(fabric)
    fabric.reconcile_capabilities(registry, refresh_source=False)
    answer = fabric.chat(capsule_id="rocko", request_id="compact-chat", prompt="Which primary is configured?")
    assert answer["result"]["content"].startswith("Configured primary inspected")
    assert len(worker.requests) == 4
    messages = [message for message in worker.requests[2].messages if message.role == "tool"]
    assert len(messages) == 2
    receipt = json.loads(messages[-1].content)
    assert receipt["status"] == "succeeded"
    assert receipt["result"]["result"]["scope"] == "configured_defaults_not_current_call"
    assert broker.snapshot()["active_count"] == 0
