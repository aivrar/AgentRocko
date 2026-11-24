"""Missing participants produce specific diagnostics without changing effect authority."""
from dataclasses import replace
import json

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_fabric import MissingWorkloadCapsuleError
from .test_capsule_creation_admission import ORIGIN
from .test_management_capabilities_projection import _registry as _tools
from .test_mediated_tool_execution import _executor
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _context, _create, _invoke, _registry
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_orchestrator_tool_preflight import approval, environment
from .test_workflow_settled_read_recovery import _safe_failure


MANAGE = "orchestrators.manage"
LEGACY_MESSAGE = "Requested durable object was not found"


def _missing(scenario, *, longest=False):
    payload = _create(scenario)
    worker = next(row for row in payload["workloads"] if row["workload_id"] == "wa")
    worker["capsule_id"] = "missing-worker" if not longest else "c" * 192
    if longest:
        worker["workload_id"] = "w" * 192
        for row in payload["workloads"]:
            row["depends_on"] = [worker["workload_id"] if key == "wa" else key
                                 for key in row["depends_on"]]
    return payload, worker


def _branch(scenario):
    scenario.fabric.create_capsule(
        capsule_id="branch", parent_capsule_id="rocko", capsule_kind="sub_orchestrator",
        origin="delegated", name="Branch", objective="Manage this subtree only.",
        isolation_level="logical", project_ids=(), capability_ids=(MANAGE,),
        can_create_children=True, max_descendant_depth=2, command_id="create-branch",
    )


@pytest.mark.parametrize("longest", [False, True], ids=["ordinary", "maximum-identifiers"])
def test_missing_participant_is_bounded_before_reservation_and_correctable(tmp_path, monkeypatch, longest):
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    services = _registry(scenario, runtime)
    monkeypatch.setattr("agent_rocko.orchestrator_application_services.resolve_workflow_continuation",
                        lambda *args, **kwargs: {"origin": ORIGIN})
    payload, worker = _missing(scenario, longest=longest)
    payload["notify_owner"] = True
    before = scenario.fabric.agent_graph.snapshot()
    response = _invoke(services, MANAGE, payload)
    assert response.status == 404 and response.error_code == "orchestrators.manage.not_found"
    assert worker["workload_id"] in response.error_message
    assert worker["capsule_id"] in response.error_message
    assert "existing child capsules" in response.error_message
    assert "authorized child" in response.error_message
    assert "application." not in response.error_message
    assert len(response.error_message.encode("utf-8")) < 1024
    assert scenario.fabric.agent_graph.snapshot() == before
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert not runtime.delivery.journal._events("root", runtime.delivery.journal.root_id(ORIGIN))
    assert not scenario.counts() and runtime.snapshot()["active_count"] == 0
    # The diagnostic neither creates a child nor consumes this workflow identity.
    # Keep the maximal-ID case focused on the service's actual accepted bounds.
    if not longest:
        _create_route_bound_capsule(scenario.fabric, capsule_id=worker["capsule_id"],
                                   capsule_kind="worker", model_route_ref="model-route:worker")
        response = _invoke(services, MANAGE, {**payload, "notify_owner": False})
        assert response.ok, response.error_message
        assert response.result["dispatch"] == {"state": "prepared", "active": False}
        assert not scenario.counts()


@pytest.mark.parametrize("boundary", ["scope", "caller-kind", "owner-subtree", "owner-read"])
def test_existing_authority_rejections_precede_missing_participant_lookup(tmp_path, monkeypatch, boundary):
    scenario = _Scenario(tmp_path, mode="approved")
    _branch(scenario)
    services = _registry(scenario)
    payload, _ = _missing(scenario)
    context = _context()
    if boundary == "scope":
        context = replace(context, principal=ApplicationPrincipal.internal("user", ()))
    elif boundary == "caller-kind":
        context = _context(principal="capsule/workflow-wa")
    elif boundary == "owner-subtree":
        context = _context(principal="capsule/branch")
    else:
        def deny(**kwargs):
            assert kwargs == {"principal_id": "user", "capsule_id": "rocko", "permission": "read_content"}
            raise PermissionError("Owner content permission denied")
        monkeypatch.setattr(scenario.fabric, "require_capsule_permission", deny)
    def forbidden(*args, **kwargs):
        pytest.fail("Denied authority reached the participant lookup")
    monkeypatch.setattr(scenario.fabric, "_validated_operation_capsules", forbidden)
    response = _invoke(services, MANAGE, payload, context)
    assert response.status == 403
    assert "missing-worker" not in response.error_message


def test_existing_foreign_participant_still_denies_subtree_authority(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    _branch(scenario)
    services = _registry(scenario)
    response = _invoke(services, MANAGE, _create(scenario, owner_capsule_id="branch", notify_owner=False),
                       _context(principal="capsule/branch"))
    assert response.status == 403 and response.error_code == "orchestrators.manage.permission_denied"
    assert response.error_message == "operation workload is outside the owner orchestrator subtree"
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert not scenario.counts()


def test_unrelated_missing_workflow_keeps_generic_not_found(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    response = _invoke(_registry(scenario), MANAGE,
                       {"action": "run_workflow", "workflow_id": "absent", "run_id": "run-absent"})
    assert response.status == 404 and response.error_code == "orchestrators.manage.not_found"
    assert response.error_message == LEGACY_MESSAGE
    assert not scenario.counts()


@pytest.mark.parametrize("generic", [False, True], ids=["typed", "generic"])
def test_saved_failure_replays_original_text_and_fresh_failure_remains_prepared(tmp_path, monkeypatch, generic):
    scenario = _Scenario(tmp_path / "service", mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    services = _registry(scenario, runtime)
    monkeypatch.setattr("agent_rocko.orchestrator_application_services.resolve_workflow_continuation",
                        lambda *args, **kwargs: {"origin": ORIGIN})
    payload, worker = _missing(scenario)
    tools = _tools(services, discovery=45, allowed=(MANAGE,))
    env = environment(tmp_path / "executor")
    executor = _executor(env, tools)
    def invocation(name):
        if generic:
            return env.invocation(name, tool_id="application.orchestrators.manage", tool_version="1.3.0",
                                  arguments={"payload_json": json.dumps(payload)})
        return env.invocation(name, tool_id="application.orchestrators.create_workflow",
                              arguments={key: value for key, value in payload.items()
                                         if key not in {"action", "owner_capsule_id"}})
    call = invocation("saved-missing-capsule")
    if generic:
        executor.approve(call, env.binding, approval(env, call))
    original = scenario.fabric._validated_operation_capsules
    calls = []
    def historical(*args, **kwargs):
        calls.append(True)
        try:
            return original(*args, **kwargs)
        except MissingWorkloadCapsuleError as error:
            raise KeyError(error.capsule_id) from None
    with monkeypatch.context() as legacy:
        legacy.setattr(scenario.fabric, "_validated_operation_capsules", historical)
        with pytest.raises(MediatedToolExecutionError) as saved:
            executor.execute(call, env.binding)
    assert saved.value.code == "handler_failed"
    assert LEGACY_MESSAGE in saved.value.failure_detail
    assert saved.value.receipt.prepared_event_hash is not None
    reconstructed = _tools(services, discovery=45, allowed=(MANAGE,))
    assert reconstructed.catalog_sha256 == tools.catalog_sha256
    executor = _executor(env, reconstructed)
    with pytest.raises(MediatedToolExecutionError) as replay:
        executor.execute(call, env.binding)
    assert replay.value.receipt.replayed
    assert replay.value.receipt.terminal_event_hash == saved.value.receipt.terminal_event_hash
    assert replay.value.failure_detail == saved.value.failure_detail
    assert calls == [True]
    fresh = invocation("fresh-missing-capsule")
    if generic:
        executor.approve(fresh, env.binding, replace(approval(env, fresh), approval_id="fresh-exact-approval"))
    with pytest.raises(MediatedToolExecutionError) as failure:
        executor.execute(fresh, env.binding)
    assert failure.value.code == "handler_failed"
    assert worker["capsule_id"] in failure.value.failure_detail
    assert failure.value.receipt.prepared_event_hash is not None
    assert failure.value.receipt.decision == ("require_approval" if generic else "allow")
    assert failure.value.receipt.approval_id == ("fresh-exact-approval" if generic else None)
    events = list(env.event_store.read_stream(env.graph.stream_id))
    with pytest.raises(ValueError, match="prior_tool_effect_prevents_replay"):
        _safe_failure(monkeypatch, env, reconstructed, fresh, events)
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert not runtime.delivery.journal._events("root", runtime.delivery.journal.root_id(ORIGIN))
    assert not scenario.counts()
