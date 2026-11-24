"""Browser interaction input is checked before exact approval or dispatch."""
from dataclasses import replace
import hashlib
import json

import pytest

from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry, ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError, MediatedToolPermissionDenied
from .test_browser_control import _context, _runtime
from .test_mediated_application_services import _specialist_service, _status
from .test_mediated_tool_execution import _executor
from .test_orchestrator_tool_preflight import environment, approval


TOOL = "application.browser.control.effects"
VALID = {"action": "interact", "session_id": "browser-" + "a" * 32,
         "ref": "s1-n1", "interaction": "click", "confirm": True}


def registry_for(discovery, calls, *, contracts=False):
    services = _specialist_service("browser.control", calls)
    if contracts:
        services = ApplicationServiceRegistry()
        for name in ("browser.control", "contracts.read"):
            services.declare(ApplicationServiceDefinition(name, "Fixture"))
            services.bind(name, lambda _c, _p: {}, lambda n=name: _status(n))
        services.freeze()
    return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko", discovery_version=discovery), discovery_version=discovery)


INVALID = [
    {"action": "interact", "session_id": VALID["session_id"]},
    *[{k: v for k, v in VALID.items() if k != field} for field in ("session_id", "ref", "interaction", "confirm")],
    {**VALID, "arguments": {"text": "bad nesting"}},
    {**VALID, "interaction": "fill"},
    {**VALID, "interaction": "select_option"},
    {**VALID, "interaction": "press"},
    {**VALID, "interaction": "press", "key": []},
    {**VALID, "interaction": []},
    {**VALID, "confirm": 1},
    {**VALID, "timeout_seconds": True},
    {**VALID, "interaction": "click", "text": "not a click field"},
]


@pytest.mark.parametrize("payload", INVALID)
def test_malformed_interaction_never_asks_approval_or_executes(tmp_path, payload):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(52, calls))
    call = env.invocation("invalid-browser", tool_id=TOOL, tool_version="1.1.0",
                          arguments={"payload_json": json.dumps(payload)})
    for preflight in (lambda: executor.validate_invocation_authority(call, env.binding),
                      lambda: executor.approve(call, env.binding, approval(env, call))):
        with pytest.raises(ValueError, match="TOP LEVEL"):
            preflight()
        assert executor.events_for_invocation(call.invocation_id) == ()
    with pytest.raises(MediatedToolExecutionError) as rejected:
        executor.execute(call, env.binding)
    assert rejected.value.code == "invalid_arguments"
    assert "confirm" in rejected.value.failure_detail and "fresh snapshot ref" in rejected.value.failure_detail
    receipt = rejected.value.receipt
    assert receipt.decision == "deny" and receipt.approval_id is None
    assert receipt.prepared_event_hash is None and receipt.result_artifact is None
    assert [e.event_type for e in executor.events_for_invocation(call.invocation_id)] == ["mediated_tool.failed"]
    assert calls == []


def test_valid_interaction_keeps_exact_approval_and_single_execution(tmp_path):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(52, calls))
    call = env.invocation("valid-browser", tool_id=TOOL, tool_version="1.1.0",
                          arguments={"payload_json": json.dumps(VALID)})
    assert executor.validate_invocation_authority(call, env.binding).approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert calls == []
    exact = approval(env, call)
    with pytest.raises(MediatedToolPermissionDenied, match="another invocation"):
        executor.approve(call, env.binding, replace(exact, invocation_sha256="0" * 64))
    executor.approve(call, env.binding, exact)
    result = executor.execute(call, env.binding)
    replayed = executor.execute(call, env.binding)
    assert result.receipt.approval_id == exact.approval_id
    assert replayed.receipt.replayed and replayed.result == result.result
    assert calls == [{"principal_id": "capsule/rocko", "payload": VALID}]


def test_old_pending_interaction_preserves_its_approval_semantics(tmp_path):
    env, calls = environment(tmp_path), []
    registry = registry_for(51, calls)
    assert registry.resolve(TOOL, "1.0.0").argument_validator is None
    call = env.invocation("old-browser", tool_id=TOOL, tool_version="1.0.0",
                          arguments={"payload_json": json.dumps(INVALID[0])})
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, registry).execute(call, env.binding)
    assert calls == []


@pytest.mark.parametrize("interaction,arguments", [
    ("click", {}), ("fill", {"text": "Player"}), ("select_option", {"option": "easy"}),
    ("check", {}), ("uncheck", {}), ("hover", {}), ("press", {"key": "Enter"}),
])
def test_shared_handler_and_preapproval_accept_identical_action_fields(tmp_path, interaction, arguments):
    runtime = _runtime(tmp_path)
    binding, context = build_browser_control_application_service_binding(runtime), _context()
    try:
        opened = binding.handler(context, {"action": "session.open"})
        snapshot = binding.handler(context, {"action": "snapshot", "session_id": opened["session_id"]})
        payload = {**VALID, "session_id": opened["session_id"], "ref": snapshot["nodes"][0]["ref"],
                   "interaction": interaction, **arguments}
        entry = registry_for(52, []).resolve(TOOL, "1.1.0")
        envelope = {"payload_json": json.dumps(payload)}
        assert entry.validate_arguments(envelope) == envelope
        result = binding.handler(context, payload)
        assert result["refs_invalidated"] is True
        assert runtime.driver_factory.drivers[0].actions[0][1:] == (interaction, arguments)
        with pytest.raises(ApplicationServiceError) as stale:
            binding.handler(context, payload)
        assert stale.value.code == "browser.stale_reference"
    finally:
        runtime.stop_all()


@pytest.mark.parametrize("payload", INVALID)
def test_actual_handler_rejects_same_malformed_fields_without_dispatch(tmp_path, payload):
    runtime = _runtime(tmp_path)
    binding = build_browser_control_application_service_binding(runtime)
    try:
        with pytest.raises(ApplicationServiceError) as rejected:
            binding.handler(_context(), payload)
        assert rejected.value.code in {"browser.invalid_request", "browser.forbidden"}
        assert runtime.driver_factory.drivers == []
    finally:
        runtime.stop_all()


def test_real_legacy_browser_catalogs_match_before_edit_and_specialist_is_unchanged():
    # Recorded before editing: 102 catalogs with three actual browser tools,
    # both with and without contracts.read, not an unavailable-capability scan.
    rows = []
    for contracts in (False, True):
        for discovery in range(1, 52):
            registry = registry_for(discovery, [], contracts=contracts)
            assert registry.resolve(TOOL, "1.0.0")
            rows.append((contracts, discovery, registry.catalog_sha256))
    digest = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
    assert digest == "2bd082dc5755e8f4175618757e991f7d7f6ca2fac0c82d690cd8f3c6d55a6496"
    before, after = registry_for(51, []), registry_for(52, [])
    assert set(before._entries) == set(after._entries)
    differences = [key for key in before._entries
                   if before._entries[key].definition.as_dict() != after._entries[key].definition.as_dict()]
    assert differences == [TOOL]
    specialist = after.resolve("application.browser.control.observe", "1.0.0").definition
    assert specialist.as_dict() == before.resolve(specialist.tool_id, "1.0.0").definition.as_dict()
    assert specialist.effect == "read_only" and not specialist.approval_required
    new = after.resolve(TOOL, "1.1.0").definition
    old = before.resolve(TOOL, "1.0.0").definition
    assert new.argument_schema == old.argument_schema
    assert new.required_authorities == old.required_authorities
    assert new.required_skill_ids == old.required_skill_ids
    assert new.effect == old.effect == "external_effect"
    assert new.approval_required and new.implementation_sha256 != old.implementation_sha256


@pytest.mark.parametrize("contracts", [False, True])
def test_new_effect_help_has_exact_fields_and_never_points_to_missing_tool(contracts):
    description = registry_for(52, [], contracts=contracts).resolve(TOOL, "1.1.0").definition.description
    assert "TOP LEVEL" in description and '"confirm":true' in description
    assert '"ref":"<fresh snapshot ref>"' in description
    assert "only press adds key" in description
    assert ("application.contracts.read" in description) is contracts


def test_only_new_policy_enrolls_browser_preapproval():
    env_policy = default_harness_routing_policy()
    from agent_rocko.model_provider import ModelRoute
    binding = env_policy.bind("chat", ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "model"),
                              core_system_prompt="Core")
    binding = replace(binding, policy_version="2.70.0")
    assert binding.policy_version == "2.70.0"
    assert tool_discovery_version_for_binding(binding) == 52
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.69.0")) == 51
