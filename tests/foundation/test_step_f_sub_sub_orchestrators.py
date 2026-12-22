"""Step F tests: Sub-Sub-Orchestrators & Their Subagents
(Master -> Sub-Orq -> Sub-Sub-Orq -> Workers, isolated per-capsule event + memory DBs,
ancestor model route inheritance, strict depth narrowing, nesting guard, user-private sub-orqs,
and whole-subtree retirement & purge)."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestrator_fabric import _fabric


def test_master_sub_subsub_worker_hierarchy_isolated_dbs_and_subtree_retire(tmp_path: Path):
    fabric = _fabric(tmp_path)
    # Master (depth 32 default) -> Sub-Orq (depth 3) -> Sub-Sub-Orq (depth 1) -> Worker (depth 0)
    fabric.create_capsule(
        capsule_id="github-orq",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="GitHub Sub-Orchestrator",
        objective="Manage all GitHub repositories.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=True,
        max_descendant_depth=3,
        model_route_ref="model-route:github-lead",
        command_id="create-github-orq",
    )
    fabric.create_capsule(
        capsule_id="repo-game-subsub",
        parent_capsule_id="github-orq",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="Game Repo Sub-Sub-Orchestrator",
        objective="Own the game repository.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=True,
        max_descendant_depth=1,
        model_route_ref=None,  # Inherits from github-orq!
        command_id="create-repo-game-subsub",
    )
    fabric.create_capsule(
        capsule_id="game-worker-1",
        parent_capsule_id="repo-game-subsub",
        capsule_kind="worker",
        origin="delegated",
        name="Game Worker 1",
        objective="Implement level physics.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=("history.read",),
        can_create_children=False,
        max_descendant_depth=0,
        model_route_ref=None,  # Inherits through repo-game-subsub -> github-orq!
        command_id="create-game-worker-1",
    )

    snap = fabric.agent_graph.snapshot()
    # 1. Master stays in core (None); every non-master capsule at EVERY depth has its own distinct branch DB!
    b_master = fabric._branch_id_for_capsule(snap, "rocko")
    b_sub = fabric._branch_id_for_capsule(snap, "github-orq")
    b_subsub = fabric._branch_id_for_capsule(snap, "repo-game-subsub")
    b_worker = fabric._branch_id_for_capsule(snap, "game-worker-1")
    assert b_master is None
    assert b_sub is not None and b_subsub is not None and b_worker is not None
    assert len({b_sub, b_subsub, b_worker}) == 3

    # 2. Each capsule at every depth ALSO gets its own isolated memory SQLite DB!
    for cid in ("github-orq", "repo-game-subsub", "game-worker-1"):
        fabric.memory.save(
            capsule_id=cid,
            memory_id=f"note-{cid}",
            expected_revision=0,
            kind="episode",
            title=f"Lesson for {cid}",
            content=f"Isolated summary for {cid}",
            tags=("workflow",),
            source="step-f-test",
            outcome="succeeded",
            archived=False,
            command_id=f"mem-{cid}",
            actor="user",
            check=lambda: None,
        )
    assert len(fabric.memory.list_capsule_dbs()) >= 3

    # 3. Ancestor model route inheritance (and explicit override)
    assert fabric.resolve_inherited_model_route_ref(fabric._retained_capsule("github-orq")) == "model-route:github-lead"
    assert fabric.resolve_inherited_model_route_ref(fabric._retained_capsule("repo-game-subsub")) == "model-route:github-lead"
    assert fabric.resolve_inherited_model_route_ref(fabric._retained_capsule("game-worker-1")) == "model-route:github-lead"

    # Explicit route on sibling worker overrides ancestor
    fabric.create_capsule(
        capsule_id="game-worker-override",
        parent_capsule_id="repo-game-subsub",
        capsule_kind="worker",
        origin="delegated",
        name="Game Worker Override",
        objective="Use custom route.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=("history.read",),
        can_create_children=False,
        max_descendant_depth=0,
        model_route_ref="model-route:fast-local",
        command_id="create-game-worker-override",
    )
    assert fabric.resolve_inherited_model_route_ref(fabric._retained_capsule("game-worker-override")) == "model-route:fast-local"

    # 4. Retiring github-orq retires its entire subtree (github-orq, repo-game-subsub, both workers)!
    retire = fabric.retire_capsules(
        principal_id="user",
        capsule_ids=("github-orq",),
        command_id="retire-github-tree",
    )
    retired_ids = set(retire["retired"])
    assert {"github-orq", "repo-game-subsub", "game-worker-1", "game-worker-override"}.issubset(retired_ids)


def test_nesting_guards_depth_narrowing_and_replay_idempotence(tmp_path: Path):
    fabric = _fabric(tmp_path)
    fabric.create_capsule(
        capsule_id="sub-depth-2",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="Sub Depth 2",
        objective="Lead.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=True,
        max_descendant_depth=2,
        command_id="create-sub-d2",
    )
    # Equal depth refused (2 >= 2)
    with pytest.raises(ValueError, match="narrower than parent"):
        fabric.create_capsule(
            capsule_id="bad-same-depth",
            parent_capsule_id="sub-depth-2",
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name="Bad",
            objective="Fail.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=True,
            max_descendant_depth=2,
            command_id="bad-depth-1",
        )
    # Worker profile with can_create_children=True refused by agent_profiles.validate_profile
    from agent_rocko.agent_profiles import validate_profile
    with pytest.raises(ValueError, match="Only an orchestrator"):
        validate_profile({
            "profile_id": "bad-worker-parent",
            "description": "Invalid worker profile",
            "template": {
                "name": "Bad Worker",
                "objective": "Fail.",
                "capsule_kind": "worker",
                "project_ids": [],
                "capability_ids": [],
                "can_create_children": True,
                "max_descendant_depth": 1,
                "model_route_ref": None,
            },
        })
    # Replay of same command_id is idempotent
    first = fabric.create_capsule(
        capsule_id="subsub-ok",
        parent_capsule_id="sub-depth-2",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="SubSub OK",
        objective="Nested.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=True,
        max_descendant_depth=1,
        command_id="create-subsub-ok",
    )
    second = fabric.create_capsule(
        capsule_id="subsub-ok",
        parent_capsule_id="sub-depth-2",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="SubSub OK",
        objective="Nested.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=True,
        max_descendant_depth=1,
        command_id="create-subsub-ok",
    )
    assert first["capsule"]["capsule_id"] == second["capsule"]["capsule_id"] == "subsub-ok"


def test_user_private_sub_orchestrator_has_only_user_grants(tmp_path: Path):
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(registry, refresh_source=False)

    ui_ctx = ApplicationServiceContext(
        "req-ui",
        ApplicationPrincipal.internal("first-party-ui:local", ("orchestrators:manage", "orchestrators:read")),
    )
    model_ctx = ApplicationServiceContext(
        "req-rocko",
        ApplicationPrincipal.internal("capsule/rocko", ("orchestrators:manage",)),
        operation_id="op-1",
        mediated_workload_id="w-1",
        mediated_lease_id="l-1",
        mediated_fencing_token=1,
        mediated_tool_call=True,
    )

    # Model CANNOT create a private_to_user sub-orchestrator
    denied = registry.invoke(
        "orchestrators.manage",
        model_ctx,
        {
            "action": "create",
            "capsule_id": "model-private-try",
            "parent_capsule_id": "rocko",
            "capsule_kind": "sub_orchestrator",
            "origin": "delegated",
            "name": "Denied",
            "objective": "Denied.",
            "isolation_level": "logical",
            "project_ids": [],
            "capability_ids": [],
            "can_create_children": True,
            "max_descendant_depth": 1,
            "private_to_user": True,
            "command_id": "model-priv-1",
        },
    )
    assert denied.status == 403

    # Local person creates a private sub-orchestrator that Master Rocko has NO visibility grant to
    created = registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "create",
            "capsule_id": "my-private-orq",
            "parent_capsule_id": "rocko",
            "capsule_kind": "sub_orchestrator",
            "origin": "delegated",
            "name": "My Private Sub-Orq",
            "objective": "Personal project independent of Master Rocko.",
            "isolation_level": "logical",
            "project_ids": [],
            "capability_ids": [],
            "can_create_children": True,
            "max_descendant_depth": 2,
            "private_to_user": True,
            "command_id": "user-priv-1",
        },
    )
    assert created.status == 200, created
    snap = fabric.agent_graph.snapshot()
    grants = [g for g in snap.grants if g.active and g.subject_capsule_id == "my-private-orq"]
    assert len(grants) == 1
    assert grants[0].grantee_kind == "user" and grants[0].grantee_id == "user"
    # Master Rocko has NO read_content or send_messages grant on the user-private sub-orq
    assert not fabric.capsule_permission_allowed(principal_id="capsule/rocko", capsule_id="my-private-orq", permission="read_content")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/rocko", capsule_id="my-private-orq", permission="send_messages")
    # The user DOES have full read_content & send_messages access to their private sub-orq
    assert fabric.capsule_permission_allowed(principal_id="first-party-ui:local", capsule_id="my-private-orq", permission="read_content")
