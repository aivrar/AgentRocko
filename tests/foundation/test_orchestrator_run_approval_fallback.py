"""Generic workflow Run remains an exact approved effect in discovery 49."""

from dataclasses import replace
import json

import pytest

from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApproval, MediatedToolApprovalRequired, MediatedToolExecutionError,
    MediatedToolPermissionDenied, _canonical_json,
)
from agent_rocko.mediated_tool_control import MediatedToolControlAuthority
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _executor
from .test_orchestrator_tool_preflight import environment, registry_for


TOOL = "application.orchestrators.manage"
TYPED_RUN = "application.orchestrators.run_workflow"
RUN = {"action": "run_workflow", "workflow_id": "saved-prior-workflow", "run_id": "exact-run-id"}


def service_registry(calls):
    services = ApplicationServiceRegistry()

    def record(context, payload):
        request = json.loads(_canonical_json(payload, name="recorded service request"))
        calls.append((context, request))
        return {"request": request}

    for capability in ("orchestrators.manage", "orchestrators.chat"):
        services.declare(ApplicationServiceDefinition(
            capability, "Offline workflow approval boundary.", required_scopes=("orchestrators:manage",)))
        services.bind(capability, record, lambda capability=capability: _status(capability))
    services.freeze()
    return services


@pytest.fixture
def scenario(tmp_path):
    env, calls = environment(tmp_path), []
    services = service_registry(calls)
    registry = registry_for(49, calls, services=services)
    executor = _executor(env, registry)
    control = MediatedToolControlAuthority(executor, env.binding)
    call = env.invocation("approved-generic-run", tool_id=TOOL, tool_version="1.5.0",
                          arguments={"payload_json": json.dumps(RUN)})
    return env, calls, services, registry, executor, control, call


def require_pending(scenario):
    env, calls, _services, registry, executor, control, call = scenario
    generic = registry.resolve(TOOL, "1.5.0").definition
    assert generic.effect == "external_effect" and generic.approval_required
    assert registry._entries[TYPED_RUN].definition.effect == "coordination"
    assert "application.orchestrators.chat" not in registry._entries
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert not calls
    pending, = control.pending()
    assert pending.invocation == call
    assert pending.definition_sha256 == generic.definition_sha256
    assert pending.catalog_sha256 == registry.catalog_sha256
    assert control.status(call.invocation_id)["state"] == "approval_required"
    assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == [
        "mediated_tool.approval_required"]


def approve(scenario, *, duration_ns=10**12):
    env, _calls, _services, _registry, _executor, control, call = scenario
    return control.approve(call.invocation_id,
        expected_invocation_sha256=call.invocation_sha256,
        approval_id="host-exact-run-approval", approved_by="local-operator",
        expires_at_ns=env.now_ns + duration_ns)


def test_generic_run_pauses_then_exact_host_approval_dispatches_once_and_replays(scenario):
    require_pending(scenario)
    env, calls, services, registry, executor, control, call = scenario
    approved = approve(scenario)
    assert approved["invocation"] == call.as_dict()
    assert not calls and control.status(call.invocation_id)["state"] == "approved"
    result = executor.execute(call, env.binding)
    assert result.receipt.decision == "require_approval"
    assert result.receipt.approval_id == "host-exact-run-approval"
    assert len(calls) == 1 and calls[0][1] == RUN
    assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == [
        "mediated_tool.approval_required", "mediated_tool.approved",
        "mediated_tool.prepared", "mediated_tool.succeeded"]
    assert control.pending() == ()
    reconstructed_registry = registry_for(49, calls, services=services)
    assert reconstructed_registry.catalog_sha256 == registry.catalog_sha256
    replay = _executor(env, reconstructed_registry).execute(call, env.binding)
    assert replay.receipt.replayed and replay.result == result.result and len(calls) == 1
    assert replay.receipt.terminal_event_hash == result.receipt.terminal_event_hash


def test_approved_generic_run_preserves_capsule_fence_and_does_not_gain_coordination(scenario):
    require_pending(scenario)
    env, calls, _services, _registry, executor, _control, call = scenario
    approve(scenario)
    executor.execute(call, env.binding)
    context, payload = calls[0]
    assert payload == RUN
    assert context.principal.principal_id == "capsule/rocko"
    assert context.principal.authenticated and context.principal.transport == "internal"
    assert not context.principal.remote and context.coordination_action is None
    assert context.request_id == "tool/" + call.invocation_id
    assert (context.operation_id, context.mediated_workload_id,
            context.mediated_lease_id, context.mediated_fencing_token) == (
                call.operation_id, call.workload_id, call.lease_id, call.fencing_token)


@pytest.mark.parametrize("change", ["workflow_id", "run_id", "json_bytes"])
def test_exact_approval_cannot_authorize_changed_target_run_or_argument_bytes(scenario, change):
    require_pending(scenario)
    env, calls, _services, _registry, executor, _control, call = scenario
    request = dict(RUN)
    if change != "json_bytes":
        request[change] = "different-identity"
    altered = replace(call, arguments={"payload_json": json.dumps(request, separators=(",", ":"))})
    assert altered.invocation_sha256 != call.invocation_sha256
    original_approval = MediatedToolApproval("original-only", call.invocation_sha256,
        "local-operator", env.now_ns, env.now_ns + 10**12)
    with pytest.raises(MediatedToolPermissionDenied, match="another invocation"):
        executor.approve(altered, env.binding, original_approval)
    assert not calls
    assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == [
        "mediated_tool.approval_required"]


def test_control_rejects_wrong_expected_hash_without_consuming_pending_request(scenario):
    require_pending(scenario)
    env, calls, _services, _registry, _executor, control, call = scenario
    with pytest.raises(ValueError, match="expected invocation hash"):
        control.approve(call.invocation_id, expected_invocation_sha256="0" * 64,
            approval_id="wrong-run-approval", approved_by="local-operator",
            expires_at_ns=env.now_ns + 10**9)
    assert control.status(call.invocation_id)["state"] == "approval_required" and not calls


def test_approved_run_cannot_dispatch_after_approval_expires(scenario):
    require_pending(scenario)
    env, calls, _services, _registry, executor, _control, call = scenario
    approve(scenario, duration_ns=10**9)
    executor.clock_ns = lambda: env.now_ns + 10**9
    with pytest.raises(MediatedToolPermissionDenied, match="expired"):
        executor.execute(call, env.binding)
    assert not calls
    assert not any(event.event_type == "mediated_tool.prepared"
                   for event in executor.events_for_invocation(call.invocation_id))


def test_generic_fallback_cannot_expand_missing_role_authority(scenario):
    env, calls, _services, registry, _executor_instance, _control, _call = scenario
    restricted = replace(env, binding=replace(env.binding, role=replace(env.binding.role,
        authorities=tuple(item for item in env.binding.role.authorities if item != "application.service.invoke"))))
    call = restricted.invocation("denied-generic-run", tool_id=TOOL, tool_version="1.5.0",
                                arguments={"payload_json": json.dumps(RUN)})
    executor = _executor(restricted, registry)
    with pytest.raises(MediatedToolPermissionDenied, match="authority ceiling"):
        executor.execute(call, restricted.binding)
    exact = MediatedToolApproval("no-authority", call.invocation_sha256, "local-operator",
                                env.now_ns, env.now_ns + 10**12)
    with pytest.raises(MediatedToolPermissionDenied, match="authority ceiling"):
        executor.approve(call, restricted.binding, exact)
    assert executor.events_for_invocation(call.invocation_id) == () and not calls


@pytest.mark.parametrize("identity", ["lease_id", "fencing_token"])
def test_stale_lease_or_fencing_token_is_rejected_before_approval_or_dispatch(scenario, identity):
    env, calls, _services, _registry, executor, _control, call = scenario
    stale = replace(call, **{identity: "different-lease" if identity == "lease_id" else call.fencing_token + 1})
    with pytest.raises(MediatedToolPermissionDenied, match="fence differs"):
        executor.execute(stale, env.binding)
    exact = MediatedToolApproval("stale-authority", stale.invocation_sha256, "local-operator",
                                env.now_ns, env.now_ns + 10**12)
    with pytest.raises(MediatedToolPermissionDenied, match="fence differs"):
        executor.approve(stale, env.binding, exact)
    assert executor.events_for_invocation(call.invocation_id) == () and not calls


def test_valid_approval_does_not_survive_resource_lease_release(scenario):
    require_pending(scenario)
    env, calls, _services, _registry, executor, _control, call = scenario
    approve(scenario)
    lease = env.broker.lease_view(call.lease_id).receipt
    env.broker.release(lease_id=call.lease_id, fencing_token=call.fencing_token,
        owner_instance_id=lease.request.owner_instance_id, operation_id=call.operation_id,
        now_ns=env.now_ns + 1, reason="offline approval regression released exact workload")
    with pytest.raises(MediatedToolPermissionDenied, match="lease is not active"):
        executor.execute(call, env.binding)
    assert not calls
    assert not any(event.event_type == "mediated_tool.prepared"
                   for event in executor.events_for_invocation(call.invocation_id))


@pytest.mark.parametrize("field,value", [
    ("approved_by", "user"), ("approval", True), ("coordination_action", "run_workflow"),
    ("principal_id", "user"), ("fencing_token", 999),
])
def test_argument_envelope_cannot_supply_host_approval_or_execution_identity(scenario, field, value):
    env, calls, _services, _registry, executor, _control, call = scenario
    forged = replace(call, arguments={**call.arguments, field: value})
    with pytest.raises(MediatedToolExecutionError) as invalid:
        executor.execute(forged, env.binding)
    assert invalid.value.code == "invalid_arguments"
    assert invalid.value.receipt.approval_id is None
    assert invalid.value.receipt.prepared_event_hash is None and not calls


def test_fallback_does_not_expose_approval_as_a_generic_management_action(scenario):
    env, calls, _services, _registry, executor, _control, call = scenario
    forged = replace(call, arguments={"payload_json": json.dumps({
        "action": "approve", "approved_by": "user", "workflow_id": RUN["workflow_id"]})})
    with pytest.raises(MediatedToolExecutionError) as invalid:
        executor.execute(forged, env.binding)
    assert invalid.value.code == "invalid_arguments"
    assert invalid.value.receipt.approval_id is None and not calls


def test_discovery49_changes_only_generic_definition_without_expanding_authority(scenario):
    _env, calls, services, current, _executor_instance, _control, _call = scenario
    previous = registry_for(48, calls, services=services)
    assert set(previous._entries) == set(current._entries)
    changed = [tool_id for tool_id in previous._entries
               if previous._entries[tool_id].definition.as_dict() != current._entries[tool_id].definition.as_dict()]
    assert changed == [TOOL]
    old = previous.resolve(TOOL, "1.4.0").definition
    new = current.resolve(TOOL, "1.5.0").definition
    assert old.as_dict()["argument_schema"] == new.as_dict()["argument_schema"]
    assert old.effect == new.effect == "external_effect"
    assert old.approval_required is new.approval_required is True
    assert old.required_authorities == new.required_authorities
    assert old.required_skill_ids == new.required_skill_ids
    assert old.implementation_sha256 != new.implementation_sha256
    assert previous._entries[TYPED_RUN].definition.as_dict() == current._entries[TYPED_RUN].definition.as_dict()
    assert not calls


@pytest.mark.parametrize("version", [47, 48])
def test_discovery47_and48_keep_generic_run_rejection_before_approval(scenario, version):
    env, calls, services, _registry, _executor_instance, _control, call = scenario
    previous = registry_for(version, calls, services=services)
    executor = _executor(env, previous)
    historical = replace(call, tool_version="1.4.0")
    with pytest.raises(MediatedToolExecutionError) as rejected:
        executor.execute(historical, env.binding)
    assert rejected.value.code == "invalid_arguments"
    assert rejected.value.receipt.decision == "deny"
    assert rejected.value.receipt.prepared_event_hash is None
    assert rejected.value.receipt.approval_id is None
    assert TYPED_RUN in rejected.value.failure_detail and not calls
    assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == [
        "mediated_tool.failed"]
