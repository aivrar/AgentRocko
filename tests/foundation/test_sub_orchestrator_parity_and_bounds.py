"""Regression tests for master vs. sub-orchestrator parity and upward-control bounds."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent_rocko import orchestrator_levels as levels
from agent_rocko.harness_settings import defaults
from agent_rocko.mediated_tool_contracts import MediatedToolGrantRefused
from agent_rocko.model_route_switching import _selection_routes
from .test_orchestrator_fabric import _fabric


def _add(fabric, capsule_id, *, kind="sub_orchestrator", parent="rocko", capabilities=(), projects=(), depth=0):
    fabric.create_capsule(
        capsule_id=capsule_id,
        parent_capsule_id=parent,
        capsule_kind=kind,
        origin="delegated",
        name=capsule_id,
        objective="Coordinate bounded work.",
        isolation_level="logical",
        project_ids=projects,
        capability_ids=capabilities,
        can_create_children=depth > 0,
        max_descendant_depth=depth,
        command_id=f"create-{capsule_id}",
    )
    return fabric._retained_capsule(capsule_id)


def test_wide_sub_orchestrator_can_create_capable_children_and_projects_while_narrow_stays_bounded(tmp_path):
    fabric = _fabric(tmp_path)
    _add(fabric, "wide-sub", kind="sub_orchestrator", parent="rocko", capabilities=(), projects=(), depth=2)
    _add(fabric, "narrow-sub", kind="sub_orchestrator", parent="rocko", capabilities=("workspaces.read",), projects=("proj-a",), depth=2)

    # Wide sub-orchestrator (parity-1 empty capabilities & projects) can create workers with any capability and project.
    worker = _add(
        fabric,
        "wide-worker",
        kind="worker",
        parent="wide-sub",
        capabilities=("workspaces.read", "comfy.workflows", "vme.projects"),
        projects=("proj-alpha",),
        depth=0,
    )
    assert worker.parent_capsule_id == "wide-sub"
    assert set(worker.capability_ids) == {"workspaces.read", "comfy.workflows", "vme.projects"}
    assert worker.project_ids == ("proj-alpha",)

    # Wide sub-orchestrator can also manage teams with projects inside its subtree.
    fabric.require_orchestrator_management_authority(
        principal_id="capsule/wide-sub",
        action="create_team",
        payload={
            "coordinator_capsule_id": "wide-sub",
            "member_capsule_ids": ["wide-sub", "wide-worker"],
            "project_ids": ["proj-alpha"],
        },
    )

    # Narrowed sub-orchestrator still cannot exceed its explicit capabilities or projects.
    with pytest.raises(PermissionError, match="child capability authority exceeds its parent"):
        _add(fabric, "bad-cap-worker", kind="worker", parent="narrow-sub", capabilities=("comfy.workflows",), projects=("proj-a",))
    with pytest.raises(PermissionError, match="child project authority exceeds its parent"):
        _add(fabric, "bad-proj-worker", kind="worker", parent="narrow-sub", capabilities=("workspaces.read",), projects=("proj-b",))


def test_sub_orchestrator_can_grant_and_revoke_artifact_scope_in_subtree_but_never_on_master_or_sibling(tmp_path):
    fabric = _fabric(tmp_path)
    _add(fabric, "sub-a", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=2)
    _add(fabric, "worker-a", kind="worker", parent="sub-a", capabilities=("workspaces.read",), depth=0)
    _add(fabric, "sub-b", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=1)

    # Subtree artifact grant is permitted.
    fabric.require_orchestrator_management_authority(
        principal_id="capsule/sub-a",
        action="grant",
        payload={
            "subject_capsule_id": "worker-a",
            "grantee_kind": "capsule",
            "grantee_id": "sub-a",
            "scope_kind": "artifact",
            "scope_id": "artifact-1",
        },
    )

    # Artifact grant targeting master (rocko) or a sibling branch is refused.
    with pytest.raises(PermissionError, match="outside the caller subtree"):
        fabric.require_orchestrator_management_authority(
            principal_id="capsule/sub-a",
            action="grant",
            payload={
                "subject_capsule_id": "rocko",
                "grantee_kind": "capsule",
                "grantee_id": "sub-a",
                "scope_kind": "artifact",
                "scope_id": "artifact-1",
            },
        )
    with pytest.raises(PermissionError, match="outside the caller subtree"):
        fabric.require_orchestrator_management_authority(
            principal_id="capsule/sub-a",
            action="grant",
            payload={
                "subject_capsule_id": "worker-a",
                "grantee_kind": "capsule",
                "grantee_id": "sub-b",
                "scope_kind": "artifact",
                "scope_id": "artifact-1",
            },
        )


def test_sub_orchestrator_cannot_modify_master_sibling_or_global_permission_levels(tmp_path):
    fabric = _fabric(tmp_path)
    _add(fabric, "sub-a", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=2)
    _add(fabric, "sub-a-child", kind="sub_orchestrator", parent="sub-a", capabilities=(), depth=1)
    _add(fabric, "sub-b", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=1)

    base = {
        **defaults(),
        "orchestrator_levels": {"rocko": "full_auto", "sub-a": "full_auto", "sub-a-child": "ask", "sub-b": "ask"},
        "orchestrator_level_default": "ask",
        "ask_before_raising_level": True,
        "full_auto_skip_stops": ["research"],
    }
    current = {"revision": 1, "settings": base}

    def inv(settings):
        payload = {"action": "endpoints.harness_save", "settings": settings, "expected_revision": 1, "command_id": "cmd-1"}
        return SimpleNamespace(
            tool_id="application.models.fleet.effects",
            arguments={"payload_json": json.dumps(payload)},
            operation_id=None,
        )

    # Sub-orchestrator CANNOT demote master (rocko) even though lowering would normally auto-approve.
    with pytest.raises(MediatedToolGrantRefused, match="cannot change permission levels for Rocko"):
        levels.save_decision(
            fabric,
            inv({**base, "orchestrator_levels": {**base["orchestrator_levels"], "rocko": "read_only"}}),
            levels.FULL_AUTO,
            "sub-a",
            None,
            current,
        )

    # Sub-orchestrator CANNOT touch a sibling branch's level.
    with pytest.raises(MediatedToolGrantRefused, match="outside its own branch"):
        levels.save_decision(
            fabric,
            inv({**base, "orchestrator_levels": {**base["orchestrator_levels"], "sub-b": "read_only"}}),
            levels.FULL_AUTO,
            "sub-a",
            None,
            current,
        )

    # Sub-orchestrator CANNOT change global default, confirmation toggle, or Full auto skip stops.
    with pytest.raises(MediatedToolGrantRefused, match="global default"):
        levels.save_decision(
            fabric,
            inv({**base, "orchestrator_level_default": "read_only"}),
            levels.FULL_AUTO,
            "sub-a",
            None,
            current,
        )
    with pytest.raises(MediatedToolGrantRefused, match="Full auto stop"):
        levels.save_decision(
            fabric,
            inv({**base, "full_auto_skip_stops": []}),
            levels.FULL_AUTO,
            "sub-a",
            None,
            current,
        )

    # Mixed harness save (changing rocko's level + another setting) is ALSO refused by check_harness_save_scope.
    mixed = {**base, "orchestrator_levels": {**base["orchestrator_levels"], "rocko": "read_only"}, "chat_max_output_tokens": 2048}
    with pytest.raises(MediatedToolGrantRefused, match="cannot change permission levels for Rocko"):
        levels.check_harness_save_scope(fabric, inv(mixed), "sub-a", current)

    # Sub-orchestrator CAN lower its own level and raise/lower a descendant sub-orchestrator inside its own branch.
    assert (
        levels.save_decision(
            fabric,
            inv({**base, "orchestrator_levels": {**base["orchestrator_levels"], "sub-a": "ask"}}),
            levels.FULL_AUTO,
            "sub-a",
            None,
            current,
        )
        == "lower"
    )
    assert (
        levels.save_decision(
            fabric,
            inv({**base, "orchestrator_levels": {**base["orchestrator_levels"], "sub-a-child": "read_only"}}),
            levels.FULL_AUTO,
            "sub-a",
            None,
            current,
        )
        == "lower"
    )
    assert (
        levels.save_decision(
            fabric,
            inv({**base, "orchestrator_levels": {**base["orchestrator_levels"], "sub-a-child": "full_auto"}}),
            levels.FULL_AUTO,
            "sub-a",
            None,
            current,
        )
        == "card"
    )

    # Master (rocko) retains full authority over itself, sub-orchestrators, default, and stops.
    assert (
        levels.save_decision(
            fabric,
            inv({**base, "orchestrator_levels": {**base["orchestrator_levels"], "sub-a": "read_only"}}),
            levels.FULL_AUTO,
            "rocko",
            None,
            current,
        )
        == "lower"
    )


def test_sub_orchestrator_gets_master_model_route_selection_parity():
    master_routes = [{"route_ref": "model-route:local/a"}, {"route_ref": "model-route:cli/refused", "refused": True}]
    worker_routes = [{"route_ref": "model-route:local/a"}]
    resolver = SimpleNamespace(
        master_model_routes=lambda: master_routes,
        configured_model_routes=lambda: worker_routes,
    )
    master = SimpleNamespace(capsule_kind="master_orchestrator", model_route_ref=None)
    sub = SimpleNamespace(capsule_kind="sub_orchestrator", model_route_ref=None)
    worker = SimpleNamespace(capsule_kind="worker", model_route_ref=None)

    assert _selection_routes(resolver, master) == master_routes
    assert _selection_routes(resolver, sub) == master_routes
    assert _selection_routes(resolver, worker) == worker_routes


def test_only_master_or_user_can_restart_while_sub_orchestrator_can_still_repair(tmp_path):
    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        build_application_service_registry,
    )
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.orchestrator_fabric import capsule_has_capability

    fabric = _fabric(tmp_path)
    sub = _add(fabric, "repair-sub", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=1)
    assert capsule_has_capability(fabric, sub, "self_build.manage")
    assert "only the master orchestrator (Rocko) can apply updates or restart Agent Rocko" in (
        fabric._capsule_system_context(sub)
    )

    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    asked = []
    fabric.application_restart = SimpleNamespace(
        request=lambda check=False, asked_by=None: asked.append((asked_by, check)) or {"state": "waiting-for-idle"}
    )

    # Sub-orchestrator cannot trigger a plain restart or apply-and-restart, but can still read update status.
    sub_ctx = ApplicationServiceContext(
        "sub-restart",
        ApplicationPrincipal.internal("capsule/repair-sub", ("self-build:manage",)),
    )
    for payload in ({"action": "restart"}, {"action": "restart", "check": True}):
        res = services.invoke("self_build.application_update", sub_ctx, payload)
        assert res.status == 403
        assert "Only the user or main Rocko can request an application restart" in (res.error_message or "")
    apply_res = services.invoke(
        "self_build.application_update",
        sub_ctx,
        {"action": "apply", "candidate_id": "cand-1", "checkpoint_id": "chk-1"},
    )
    assert apply_res.status == 403
    assert "Only the user or main Rocko can request an application restart" in (apply_res.error_message or "")
    status_res = services.invoke("self_build.application_update", sub_ctx, {"action": "status"})
    assert status_res.status == 200
    assert asked == []

    # Master (rocko), user, and first-party UI can still request a restart cleanly.
    for principal in ("capsule/rocko", "user", "first-party-ui:session-1"):
        ctx = ApplicationServiceContext(
            "ok-restart",
            ApplicationPrincipal.internal(principal, ("self-build:manage",)),
        )
        res = services.invoke("self_build.application_update", ctx, {"action": "restart"})
        assert res.status == 200
    assert asked == [("rocko", False), (None, False), (None, False)]


def test_task_authorization_refuses_restart_and_apply_for_sub_orchestrator_before_card(tmp_path):
    from agent_rocko.task_execution_authorization import (
        TaskExecutionAuthorization,
        _APPLICATION_RESTART,
        _APPLICATION_UPDATE,
    )

    fabric = _fabric(tmp_path)
    _add(fabric, "repair-sub", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=1)
    auth = TaskExecutionAuthorization(SimpleNamespace(controller=SimpleNamespace(fabric=fabric)))
    workload = SimpleNamespace(workload_id="w-1", attempt=1, owner_capsule_id="repair-sub")
    op_auth = SimpleNamespace(snapshot=lambda: SimpleNamespace(workloads=(workload,)))
    fabric._operation_authority = lambda _op_id: op_auth

    for tool_id, arguments in (
        (_APPLICATION_RESTART, {}),
        (_APPLICATION_UPDATE, {"candidate_id": "cand-1", "checkpoint_id": "chk-1"}),
    ):
        inv = SimpleNamespace(
            tool_id=tool_id,
            arguments=arguments,
            operation_id="op-sub-1",
            workload_id="w-1",
            workload_attempt=1,
        )
        with pytest.raises(MediatedToolGrantRefused, match="Only the user or main Rocko"):
            auth.authorize(inv)


def test_place_under_owner_allows_descendant_sub_orchestrator_but_blocks_upward_or_sibling(tmp_path, monkeypatch):
    from agent_rocko import task_new_projects as projects

    fabric = _fabric(tmp_path)
    _add(fabric, "exec-a", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=2)
    _add(fabric, "exec-b", kind="sub_orchestrator", parent="rocko", capabilities=(), depth=2)
    _add(fabric, "exec-a-sub", kind="sub_orchestrator", parent="exec-a", capabilities=(), depth=1)
    _add(fabric, "leaf-w", kind="worker", parent="rocko", capabilities=(), depth=0)

    monkeypatch.setattr("agent_rocko.workflow_delivery_origin.resolve_workflow_continuation", lambda *a, **k: {"origin": {}})
    monkeypatch.setattr(projects, "execution_source", lambda *args: None)
    monkeypatch.setattr(projects, "assignment", lambda *args: None)
    fabric.task_workspace_authority = SimpleNamespace(runtime=None)

    # Master rocko can seed children directly under its own active sub-orchestrators (and grandchildren) without a project.
    projects.place_under_owner(fabric, parent_id="exec-a", principal_id="capsule/rocko", command_id="c1", context=None)
    projects.place_under_owner(fabric, parent_id="exec-a-sub", principal_id="capsule/rocko", command_id="c2", context=None)

    # A sub-orchestrator can place children under its own descendant sub-orchestrator.
    projects.place_under_owner(fabric, parent_id="exec-a-sub", principal_id="capsule/exec-a", command_id="c3", context=None)

    # Upward (rocko), sibling (exec-b), and non-sub-orchestrator leaf worker targets are still refused.
    from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied

    for principal, target in (
        ("capsule/exec-a", "rocko"),
        ("capsule/exec-a", "exec-b"),
        ("capsule/exec-a-sub", "exec-a"),
        ("capsule/rocko", "leaf-w"),
    ):
        with pytest.raises(MediatedToolPermissionDenied, match="must be the owner of a project"):
            projects.place_under_owner(fabric, parent_id=target, principal_id=principal, command_id="bad", context=None)
