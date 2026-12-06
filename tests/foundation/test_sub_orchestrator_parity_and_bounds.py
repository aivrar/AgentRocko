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
