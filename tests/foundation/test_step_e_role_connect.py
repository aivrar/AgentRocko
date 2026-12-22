"""Step E tests: Role Isolation 10/10 and atomic two-way inter-role communication
(connect_roles, disconnect_roles, role_links, least privilege, no transitivity,
preserving parent/child reciprocal & user grants, approval-card enforcement)."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.role_links import connect_grant_id, ordered_pair
from .test_orchestrator_fabric import _fabric


def _setup_roles(tmp_path: Path):
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(registry, refresh_source=False)
    ui_ctx = ApplicationServiceContext(
        "req-ui",
        ApplicationPrincipal.internal("first-party-ui:local", ("orchestrators:manage", "orchestrators:read")),
    )
    for cid, kind, parent, depth in (
        ("sub-1", "sub_orchestrator", "rocko", 1),
        ("role-a", "worker", "sub-1", 0),
        ("role-b", "worker", "sub-1", 0),
        ("role-c", "worker", "rocko", 0),
    ):
        res = registry.invoke(
            "orchestrators.manage",
            ui_ctx,
            {
                "action": "create",
                "capsule_id": cid,
                "parent_capsule_id": parent,
                "capsule_kind": kind,
                "origin": "delegated",
                "name": cid,
                "objective": f"Role {cid}",
                "isolation_level": "logical",
                "project_ids": [],
                "can_create_children": depth > 0,
                "max_descendant_depth": depth,
                "command_id": f"create-{cid}",
            },
        )
        assert res.status == 200, res
    return fabric, registry, ui_ctx


def test_connect_default_message_only_least_privilege_and_disconnect(tmp_path: Path):
    fabric, registry, ui_ctx = _setup_roles(tmp_path)

    # Order-independent deterministic grant IDs
    assert ordered_pair("role-b", "role-a") == ("role-a", "role-b")
    g1 = connect_grant_id("role-a", "role-b", subject_capsule_id="role-b", grantee_id="role-a", preset="message")
    g2 = connect_grant_id("role-b", "role-a", subject_capsule_id="role-b", grantee_id="role-a", preset="message")
    assert g1 == g2 and g1.startswith("connect-")

    # Connect role-a <-> role-b with message only (default)
    conn = registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "connect_roles",
            "capsule_a": "role-a",
            "capsule_b": "role-b",
            "preset": "message",
            "command_id": "conn-ab-1",
        },
    )
    assert conn.status == 200, conn
    assert list(conn.result["pair"]) == ["role-a", "role-b"]
    assert conn.result["preset"] == "message"
    assert len(conn.result["grants"]) == 2

    # Both can send_messages to each other, NEITHER gets read_content or publish_content!
    assert fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="send_messages")
    assert fabric.capsule_permission_allowed(principal_id="capsule/role-b", capsule_id="role-a", permission="send_messages")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="read_content")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-b", capsule_id="role-a", permission="read_content")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="publish_content")

    # Isolated third party role-c gets NOTHING
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-c", capsule_id="role-a", permission="send_messages")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-c", capsule_id="role-b", permission="send_messages")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-c", capsule_id="role-a", permission="read_content")

    # role_links read projection reports two_way and never exposes message content
    links = registry.invoke("orchestrators.read", ui_ctx, {"action": "role_links"})
    assert links.status == 200
    assert len(links.result["links"]) == 1
    assert links.result["links"][0]["direction"] == "two_way"
    assert links.result["links"][0]["preset"] == "message"
    assert links.result["links"][0]["managed_by_connect"] is True

    # Upgrade atomically from message -> message_read (replaces both legs in ONE batch event!)
    up = registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "connect_roles",
            "capsule_a": "role-a",
            "capsule_b": "role-b",
            "preset": "message_read",
            "command_id": "conn-ab-upgrade",
        },
    )
    assert up.status == 200
    assert fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="read_content")
    assert fabric.capsule_permission_allowed(principal_id="capsule/role-b", capsule_id="role-a", permission="read_content")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="archive_export")
    # Exactly 2 active connect grants (no stale leftovers)
    active_connect = [g for g in fabric.agent_graph.snapshot().grants if g.active and g.grant_id.startswith("connect-")]
    assert len(active_connect) == 2

    # Disconnect revokes both legs atomically
    disc = registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "disconnect_roles",
            "capsule_a": "role-a",
            "capsule_b": "role-b",
            "command_id": "disc-ab-1",
        },
    )
    assert disc.status == 200
    assert len(disc.result["revoked_grant_ids"]) == 2
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="send_messages")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-b", capsule_id="role-a", permission="send_messages")


def test_no_transitivity_and_preserves_non_connect_grants(tmp_path: Path):
    fabric, registry, ui_ctx = _setup_roles(tmp_path)

    # Create an explicit non-connect user grant on role-a
    manual_grant = registry.invoke(
        "orchestrators.manage",
        ui_ctx,
        {
            "action": "grant",
            "grant_id": "manual-sub1-reads-a",
            "subject_capsule_id": "role-a",
            "grantee_kind": "capsule",
            "grantee_id": "role-b",
            "scope_kind": "capsule",
            "scope_id": "role-a",
            "permissions": ["read_content"],
            "command_id": "manual-g-1",
        },
    )
    assert manual_grant.status == 200

    # Connect A-B and B-C
    assert registry.invoke(
        "orchestrators.manage", ui_ctx,
        {"action": "connect_roles", "capsule_a": "role-a", "capsule_b": "role-b", "preset": "message", "command_id": "c-ab"},
    ).status == 200
    assert registry.invoke(
        "orchestrators.manage", ui_ctx,
        {"action": "connect_roles", "capsule_a": "role-b", "capsule_b": "role-c", "preset": "message", "command_id": "c-bc"},
    ).status == 200

    # NO transitivity: A still CANNOT message C!
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-c", permission="send_messages")
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-c", capsule_id="role-a", permission="send_messages")

    # Disconnect A-B: manual non-connect grant survives untouched!
    assert registry.invoke(
        "orchestrators.manage", ui_ctx,
        {"action": "disconnect_roles", "capsule_a": "role-a", "capsule_b": "role-b", "command_id": "d-ab"},
    ).status == 200
    assert not fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="send_messages")
    assert fabric.capsule_permission_allowed(principal_id="capsule/role-b", capsule_id="role-a", permission="read_content")


def test_authority_approval_card_and_validation_boundaries(tmp_path: Path):
    fabric, registry, ui_ctx = _setup_roles(tmp_path)

    # Worker cannot call connect_roles
    worker_ctx = ApplicationServiceContext(
        "req-w", ApplicationPrincipal.internal("capsule/role-a", ("orchestrators:manage",))
    )
    assert registry.invoke(
        "orchestrators.manage", worker_ctx,
        {"action": "connect_roles", "capsule_a": "role-a", "capsule_b": "role-b", "preset": "message", "command_id": "w-try"},
    ).status == 403

    # Unapproved Master capsule call without approval card is refused
    unapproved_rocko = ApplicationServiceContext(
        "req-r-no",
        ApplicationPrincipal.internal("capsule/rocko", ("orchestrators:manage",)),
        operation_id="op-1",
        mediated_workload_id="w-1",
        mediated_lease_id="l-1",
        mediated_fencing_token=1,
        mediated_tool_call=False,
    )
    assert registry.invoke(
        "orchestrators.manage", unapproved_rocko,
        {"action": "connect_roles", "capsule_a": "role-a", "capsule_b": "role-b", "preset": "message", "command_id": "r-no"},
    ).status == 403

    # Sub-orchestrator CANNOT connect a role outside its branch (role-c is under rocko, not sub-1)
    sub1_approved = ApplicationServiceContext(
        "req-sub1",
        ApplicationPrincipal.internal("capsule/sub-1", ("orchestrators:manage",)),
        operation_id="op-sub",
        mediated_workload_id="w-sub",
        mediated_lease_id="l-sub",
        mediated_fencing_token=1,
        mediated_tool_call=True,
    )
    assert registry.invoke(
        "orchestrators.manage", sub1_approved,
        {"action": "connect_roles", "capsule_a": "role-a", "capsule_b": "role-c", "preset": "message", "command_id": "sub-out"},
    ).status == 403

    # Sub-orchestrator WITH approved card CAN connect two roles inside its own branch (role-a & role-b)!
    assert registry.invoke(
        "orchestrators.manage", sub1_approved,
        {"action": "connect_roles", "capsule_a": "role-a", "capsule_b": "role-b", "preset": "message_read_archive", "command_id": "sub-in"},
    ).status == 200
    assert fabric.capsule_permission_allowed(principal_id="capsule/role-a", capsule_id="role-b", permission="archive_export")

    # Self-link and bad preset refused
    assert registry.invoke(
        "orchestrators.manage", ui_ctx,
        {"action": "connect_roles", "capsule_a": "role-a", "capsule_b": "role-a", "preset": "message", "command_id": "self"},
    ).status == 400
    assert registry.invoke(
        "orchestrators.manage", ui_ctx,
        {"action": "connect_roles", "capsule_a": "role-a", "capsule_b": "role-b", "preset": "god_mode", "command_id": "badp"},
    ).status == 400


def test_atomic_batch_failure_leaves_zero_partial_grants(tmp_path: Path):
    fabric, _, _ = _setup_roles(tmp_path)
    from agent_rocko.agent_graph_contracts import AGENT_GRAPH_SCHEMA_VERSION, AgentVisibilityGrant

    snap = fabric.agent_graph.snapshot()
    before_rev = snap.revision
    graph_id = snap.graph_id
    g_valid = AgentVisibilityGrant(
        AGENT_GRAPH_SCHEMA_VERSION, graph_id, "connect-leg-1",
        "role-b", "capsule", "role-a", "capsule", "role-b", ("send_messages",), 1, None, None, 0,
    )
    g_invalid = AgentVisibilityGrant(
        AGENT_GRAPH_SCHEMA_VERSION, graph_id, "connect-leg-2",
        "missing-capsule", "capsule", "role-b", "capsule", "missing-capsule", ("send_messages",), 1, None, None, 0,
    )
    with pytest.raises(DurableAgentGraphConflict):
        fabric.agent_graph.create_visibility_grants_atomic(
            (g_valid, g_invalid), expected_graph_revision=before_rev, command_id="atomic-fail-1",
        )
    assert fabric.agent_graph.snapshot().revision == before_rev
    assert not any(g.grant_id == "connect-leg-1" for g in fabric.agent_graph.snapshot().grants)
