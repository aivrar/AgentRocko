"""Creation preflight shares the public service envelope without executing its semantics."""
from copy import deepcopy
import json

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
from agent_rocko.orchestrator_application_services import decode_orchestrator_creation_envelope
from .test_mediated_tool_execution import _executor
from .test_orchestrator_tool_preflight import environment, registry_for, invocation, approval, TOOL


CREATE = {"action": "create", "capsule_id": "child", "parent_capsule_id": "rocko",
          "capsule_kind": "worker", "origin": "delegated", "name": "Child",
          "objective": "Bounded task", "command_id": "create-child"}
WORKFLOW = {"action": "create_workflow", "workflow_id": "small-check", "owner_capsule_id": "rocko",
            "workloads": [{}, {}], "command_id": "create-check"}
# Exact payload saved at event-1e49cdd20d6440f5a2db0cb713efce3a, sequence8.
SAVED_INVALID = {"action": "create_workflow", "name": "List RX Codes",
    "description": "Extract RX codes from given codes RX-104, QZ-208, RX-309.",
    "policy": {"review": {"independent": True, "model": "review-v2", "routes": ["coding", "review"]}},
    "tasks": [{"role": "worker", "name": "Extract RX Codes",
               "instructions": "From RX-104, QZ-208, RX-309, list just the RX codes in their original order.",
               "model": "coding"}]}


def reject_before_approval(tmp_path, payload):
    env, calls = environment(tmp_path), []
    registry = registry_for(42, calls)
    executor = _executor(env, registry)
    call = invocation(env, json.dumps(payload), version="1.2.0")
    activity_count = env.broker.snapshot()["active_activity_count"]
    for validate in (lambda: executor.validate_invocation_authority(call, env.binding),
                     lambda: executor.approve(call, env.binding, approval(env, call))):
        with pytest.raises(ValueError, match="tool.schema"):
            validate()
        assert executor.events_for_invocation(call.invocation_id) == ()
    with pytest.raises(MediatedToolExecutionError) as caught:
        executor.execute(call, env.binding)
    error = caught.value
    assert error.code == "invalid_arguments" and error.receipt.decision == "deny"
    assert error.receipt.prepared_event_hash is None and error.receipt.approval_id is None
    assert [e.event_type for e in executor.events_for_invocation(call.invocation_id)] == ["mediated_tool.failed"]
    assert calls == [] and env.broker.snapshot()["active_activity_count"] == activity_count
    return json.loads(error.failure_detail)["message"]


def test_saved_invalid_creation_is_rejected_before_approval_or_activity(tmp_path):
    message = reject_before_approval(tmp_path, SAVED_INVALID)
    assert "description, name, tasks" in message
    assert "application.orchestrators.create_workflow" in message


@pytest.mark.parametrize("payload,field", [
    *[(CREATE, name) for name in ("capsule_id", "parent_capsule_id", "capsule_kind", "origin", "name", "objective", "command_id")],
    *[(WORKFLOW, name) for name in ("workflow_id", "owner_capsule_id", "workloads", "command_id")],
])
def test_missing_actual_mandatory_fields_reject_before_approval(tmp_path, payload, field):
    malformed = {key: value for key, value in payload.items() if key != field}
    assert field in reject_before_approval(tmp_path, malformed)


@pytest.mark.parametrize("payload", [CREATE, WORKFLOW])
def test_valid_envelope_preserves_approval_and_does_not_evaluate_state(tmp_path, payload):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(42, calls))
    # The fixture has no capsules, route resolver, workflow controller or continuation slots.
    # Empty workload objects deliberately require later execution-time semantic validation.
    call = invocation(env, json.dumps(payload), version="1.2.0")
    assert executor.validate_invocation_authority(call, env.binding).approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert calls == []


def test_actual_service_defaults_and_optional_fields_are_preserved():
    payload = {**CREATE, "objective": "x" * 16384, "max_descendant_depth": "0",
               "can_create_children": None, "model_route_ref": None, "share_with_creator": True,
               "conversation": {"mode": "fresh"}}
    original = deepcopy(payload)
    decoded = decode_orchestrator_creation_envelope(payload)
    assert payload == original
    assert decoded["objective"] == "x" * 16384
    assert decoded["can_create_children"] is False and decoded["max_descendant_depth"] == 0
    assert decoded["project_ids"] == () and decoded["capability_ids"] == ()
    assert decoded["isolation_level"] == "logical"
    workflow = {**WORKFLOW, "notify_owner": False, "repeat": {"count": 2, "interval_seconds": 1},
                "revision_source": {}, "campaign": {}}
    assert decode_orchestrator_creation_envelope(workflow)["policy"] == {}
    # These options are allowed envelope fields, while their state/semantic combinations
    # remain the controller's execution-time responsibility.
    for request in ({**payload, "objective": CREATE["objective"]}, workflow):
        entry = registry_for(42, []).resolve(TOOL, "1.2.0")
        arguments = {"payload_json": json.dumps(request)}
        assert entry.validate_arguments(arguments) == arguments


@pytest.mark.parametrize("fields,message", [
    ({"workloads": "invented"}, "workloads must be an array"),
    ({"workloads": [1]}, "Each workload must be an object"),
    ({"policy": []}, "policy must be an object"),
    ({"repeat": None}, "repeat cannot be null"),
])
def test_existing_basic_service_shape_checks_run_before_approval(tmp_path, fields, message):
    assert message in reject_before_approval(tmp_path, {**WORKFLOW, **fields})


@pytest.mark.parametrize("version,tool_version,expected", [
    # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
    (40, "1.0.0", "cae6331ae51ef7d6fe25c09db8705c1825df95bdd7c5abacc3aaac7eefa9d2a6"),
    # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
    (41, "1.1.0", "26e195fcdf6c49b31d68ea74aa4d9fd28e968d6cb1fd4c7d0813befae5cdc8e0"),
])
def test_old_catalogs_and_saved_creation_preflight_remain_exact(tmp_path, version, tool_version, expected):
    env, calls = environment(tmp_path), []
    registry = registry_for(version, calls)
    assert registry.catalog_sha256 == expected
    call = invocation(env, json.dumps(SAVED_INVALID), version=tool_version)
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, registry).execute(call, env.binding)
    assert calls == []


def test_only_generic_definition_changes_in_new_discovery():
    old, new = registry_for(41, []), registry_for(42, [])
    assert [key for key in old._entries if old._entries[key].definition.as_dict() !=
            new._entries[key].definition.as_dict()] == [TOOL]


def test_real_service_creation_uses_shared_decoder_without_running_workers(tmp_path, monkeypatch):
    import agent_rocko.orchestrator_application_services as services
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_services import _registry, _invoke, _create, MANAGE
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    observed = []
    decoder = services.decode_orchestrator_creation_envelope
    def record(payload):
        observed.append(payload["action"])
        return decoder(payload)
    monkeypatch.setattr(services, "decode_orchestrator_creation_envelope", record)
    before = scenario.fabric.agent_graph.snapshot().revision
    rejected = _invoke(registry, MANAGE, SAVED_INVALID)
    assert rejected.status == 400
    assert scenario.fabric.agent_graph.snapshot().revision == before
    assert _invoke(registry, MANAGE, CREATE).ok
    assert _invoke(registry, MANAGE, _create(scenario)).ok
    assert observed == ["create_workflow", "create", "create_workflow"]
    assert not scenario.counts() and runtime.snapshot()["active_count"] == 0
