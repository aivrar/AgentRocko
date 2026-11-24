"""Generic management rejects impossible actions before requesting effect approval."""
from dataclasses import replace
import importlib
import json

import pytest

from agent_rocko.corrective_tool_schema import corrective_tool_id
from agent_rocko.mediated_application_services import (
    _ORCHESTRATOR_MANAGEMENT_ACTIONS_V43, application_service_tool_catalog,
)
from agent_rocko.mediated_model_tools import POLICY_EVENT
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApprovalRequired, MediatedToolExecutionError, MediatedToolPermissionDenied,
)
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.orchestrator_application_services import ORCHESTRATOR_MANAGEMENT_ACTIONS
from .test_mediated_application_services import _specialist_service
from .test_mediated_tool_execution import _executor, _turn_runner, _ScriptedProvider
from .test_orchestrator_creation_envelope import CREATE, WORKFLOW
from .test_orchestrator_tool_preflight import environment, invocation, approval, TOOL


def registry_for(discovery, calls):
    # Explicit application catalog: independent of the default discovery version
    # and of unrelated built-in catalog/search projections.
    catalog = application_service_tool_catalog(
        _specialist_service("orchestrators.manage", calls),
        principal_id="capsule/rocko", discovery_version=discovery,
    )
    registry = MediatedToolRegistry()
    catalog.register_into(registry)
    registry.seal()
    return registry


@pytest.mark.parametrize("action", ["examples", "unsupported", " ", "\x00", "x" * 32, "é" * 16])
def test_unsupported_action_rejects_before_approval_or_effects_and_replays(tmp_path, action):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(43, calls))
    call = invocation(env, json.dumps({"action": action, "capability_id": "orchestrators.manage"}), version="1.3.0")
    before_activity = env.broker.snapshot()["active_activity_count"]
    for validate in (lambda: executor.validate_invocation_authority(call, env.binding),
                     lambda: executor.approve(call, env.binding, approval(env, call))):
        with pytest.raises(ValueError, match="management action is unsupported"):
            validate()
        assert executor.events_for_invocation(call.invocation_id) == ()
    hashes = []
    for replayed in (False, True):
        with pytest.raises(MediatedToolExecutionError) as caught:
            executor.execute(call, env.binding)
        error, receipt = caught.value, caught.value.receipt
        assert error.code == "invalid_arguments"
        assert receipt.replayed is replayed and receipt.decision == "deny"
        assert receipt.approval_id is None and receipt.prepared_event_hash is None
        assert receipt.result_artifact is None
        message = json.loads(error.failure_detail)["message"]
        assert "application.contracts.read" not in message
        listed = message.split("Supported actions: ", 1)[1].split(". Use ", 1)[0]
        assert tuple(listed.split(", ")) == _ORCHESTRATOR_MANAGEMENT_ACTIONS_V43
        assert len(message.encode("utf-8")) <= 1024
        hashes.append(receipt.terminal_event_hash)
    assert hashes[0] == hashes[1]
    assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == ["mediated_tool.failed"]
    assert calls == [] and env.broker.snapshot()["active_activity_count"] == before_activity


def test_supported_legacy_action_retains_exact_approval_and_once_only_dispatch(tmp_path):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(43, calls))
    payload = {"action": "reconcile", "reason": "Explicit fixture request"}
    call = invocation(env, json.dumps(payload), version="1.3.0")
    assert executor.validate_invocation_authority(call, env.binding).approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert calls == []
    exact = approval(env, call)
    with pytest.raises(MediatedToolPermissionDenied, match="another invocation"):
        executor.approve(call, env.binding, replace(exact, invocation_sha256="0" * 64))
    executor.approve(call, env.binding, exact)
    outcome = executor.execute(call, env.binding)
    replayed = _executor(env, registry_for(43, calls)).execute(call, env.binding)
    assert outcome.receipt.approval_id == exact.approval_id
    assert replayed.receipt.replayed and replayed.result == outcome.result
    assert calls == [{"principal_id": "capsule/rocko", "payload": payload}]


def test_recognized_action_still_requires_service_management_authority_after_approval(tmp_path):
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_services import _registry

    scenario = _Scenario(tmp_path / "service", mode="approved")
    catalog = application_service_tool_catalog(
        _registry(scenario), principal_id="capsule/workflow-wa",
        allowed_capability_ids=("orchestrators.manage",), discovery_version=43,
    )
    registry = MediatedToolRegistry()
    catalog.register_into(registry)
    registry.seal()
    env = environment(tmp_path / "executor")
    executor = _executor(env, registry)
    call = invocation(env, '{"action":"reconcile","reason":"Authority fixture"}', version="1.3.0")
    assert executor.validate_invocation_authority(call, env.binding).approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    executor.approve(call, env.binding, approval(env, call))
    with pytest.raises(MediatedToolExecutionError) as caught:
        executor.execute(call, env.binding)
    assert caught.value.code == "handler_failed"
    assert "management caller must be an orchestrator capsule" in caught.value.failure_detail
    assert caught.value.receipt.approval_id is not None
    assert caught.value.receipt.prepared_event_hash is not None
    assert not scenario.counts()


def test_service_advertises_current_actions_while_saved_generic_catalog_stays_exact(tmp_path):
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_services import _registry, _invoke, _ok, MANAGE

    scenario = _Scenario(tmp_path, mode="approved")
    published = _ok(_invoke(_registry(scenario), MANAGE, {"action": "capabilities"}))["actions"]
    assert tuple(published) == ORCHESTRATOR_MANAGEMENT_ACTIONS
    entry = registry_for(43, []).resolve(TOOL, "1.3.0")
    for action in _ORCHESTRATOR_MANAGEMENT_ACTIONS_V43:
        payload = {"create": CREATE, "create_workflow": WORKFLOW}.get(action, {"action": action})
        arguments = {"payload_json": json.dumps(payload)}
        assert entry.validate_arguments(arguments) == arguments
    for action in set(published) - set(_ORCHESTRATOR_MANAGEMENT_ACTIONS_V43):
        with pytest.raises(ValueError, match="management action is unsupported"):
            entry.validate_arguments({"payload_json": json.dumps({"action": action})})
    assert not scenario.counts()


@pytest.mark.parametrize("discovery,version,digest", [
    (41, "1.1.0", "a6b6e1cd3329c57cca5a45f415ed397c2c4143951304796e40e06124b871efd5"),
    (42, "1.2.0", "35d124ff9bade94fe5cd2c04f1e47d6b264f17f9d7809c73f3f5692b54636caa"),
])
def test_saved_41_42_definitions_and_unsupported_action_approval_remain_exact(tmp_path, discovery, version, digest):
    env, calls = environment(tmp_path), []
    registry = registry_for(discovery, calls)
    entry = registry.resolve(TOOL, version)
    assert entry.definition.definition_sha256 == digest
    call = invocation(env, '{"action":"examples","capability_id":"orchestrators.manage"}', version=version)
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, registry).execute(call, env.binding)
    assert calls == []


def test_only_generic_manage_changes_when_v43_action_validation_is_introduced():
    old, new = registry_for(42, []), registry_for(43, [])
    assert [key for key in old._entries if old._entries[key].definition.as_dict() !=
            new._entries[key].definition.as_dict()] == [TOOL]
    before = new.resolve(TOOL, "1.3.0").definition
    assert before.as_dict()["argument_schema"] == old.resolve(TOOL, "1.2.0").definition.as_dict()["argument_schema"]


@pytest.mark.parametrize("discovery,digest", [
    (43, "28c781b6565be219dacbe0e1d9c2f7b7cee1c9b1a9d1f1cf2afd45bf49fa419e"),
    (44, "7f8aec6305e28401d4421c6d2bfd0a4ec46eb48034141525f71f1244b6c364c4"),
    (45, "f2fc8d9c718aab903858d2e26b94de4829986d565b869ef55b6819ebf2496810"),
])
@pytest.mark.parametrize("check", ["fingerprint", "preflight"])
def test_saved_management_generations_ignore_later_service_actions(monkeypatch, discovery, digest, check):
    import agent_rocko.mediated_application_services as projections
    import agent_rocko.orchestrator_application_services as services

    before = registry_for(discovery, [])
    assert before.resolve(TOOL, "1.3.0").definition.definition_sha256 == digest
    original_actions = services.ORCHESTRATOR_MANAGEMENT_ACTIONS
    try:
        with monkeypatch.context() as future:
            future.setattr(services, "ORCHESTRATOR_MANAGEMENT_ACTIONS", (*original_actions, "future_action"))
            # Simulate source evolution before reconstruction, not just mutation
            # after a module copied the current service tuple during import.
            importlib.reload(projections)
            after = registry_for(discovery, [])
            entry = after.resolve(TOOL, "1.3.0")
            if check == "fingerprint":
                assert entry.definition.definition_sha256 == digest
                assert after.catalog_sha256 == before.catalog_sha256
            else:
                for action in _ORCHESTRATOR_MANAGEMENT_ACTIONS_V43:
                    payload = {"create": CREATE, "create_workflow": WORKFLOW}.get(action, {"action": action})
                    arguments = {"payload_json": json.dumps(payload)}
                    assert entry.validate_arguments(arguments) == arguments
                for new_action in (set(original_actions) - set(_ORCHESTRATOR_MANAGEMENT_ACTIONS_V43)) | {"future_action"}:
                    with pytest.raises(ValueError, match="management action is unsupported"):
                        entry.validate_arguments({"payload_json": json.dumps({"action": new_action})})
    finally:
        importlib.reload(projections)


@pytest.mark.parametrize("discovery,version", [(42, "1.2.0"), (43, "1.3.0"), (48, "1.4.0"), (49, "1.5.0"), (50, "1.6.0"), (51, "1.6.0")])
@pytest.mark.parametrize("action", ["create", "create_workflow"])
def test_creation_correction_remains_eligible_for_old_and_new_generic_tools(tmp_path, discovery, version, action):
    env, calls = environment(tmp_path), []
    registry = registry_for(discovery, calls)
    target = "application.orchestrators." + action
    arguments = {"payload_json": json.dumps({"action": action})}
    call = invocation(env, arguments["payload_json"], version=version)
    executor = _executor(env, registry)
    with pytest.raises(MediatedToolExecutionError) as caught:
        executor.execute(call, env.binding)
    assert corrective_tool_id(TOOL, version, arguments, caught.value.receipt, {target}) == target
    assert corrective_tool_id(TOOL, version, arguments, caught.value.receipt, set()) is None
    runner, _ = _turn_runner(env, _ScriptedProvider(env.binding.route, []), registry)
    runner._initialize_context_policy("correction-eligibility", "1" * 64)
    policy = next(event for event in runner._events("correction-eligibility") if event.event_type == POLICY_EVENT)
    assert policy.payload["corrective_tool_schema"] == 1
    assert calls == []
