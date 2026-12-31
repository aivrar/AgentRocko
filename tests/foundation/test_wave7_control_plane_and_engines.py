"""Wave 7 regression tests for control-plane, self-build, vLLM/SGLang, and TTS/Whisper fixes."""

from __future__ import annotations

import ast
import asyncio
from contextlib import nullcontext
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
from typing import Optional

from fastapi import HTTPException
import httpx
import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.application_source_update import ApplicationSourceUpdates
from agent_rocko.component_application_services import (
    build_component_application_service_bindings,
)
from agent_rocko.durable_agent_graph import (
    GRAPH_REVISION_MISMATCH,
    DurableAgentGraphConflict,
)
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.inference_model_fleet import InferenceModelFleetError
from agent_rocko.inference_model_resolution import InferenceRuntimeResolver
from agent_rocko.mediated_application_services import (
    MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES,
)
from agent_rocko.mediated_self_build import MediatedSelfBuildCandidatePreparer
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
)
from agent_rocko.orchestrator_application_services import (
    build_orchestrator_application_service_bindings,
)
from agent_rocko.self_build_behavioral_qualification import changed_candidate_tests
from agent_rocko.self_build_regression_checks import _candidate_test_files
from agent_rocko.self_build_workspace import (
    SelfBuildEffectPolicy,
    SelfBuildWorkspaceAssembler,
)

from .test_canvas_managed_preview import publish_and_open
from .test_inference_model_resolution import _vllm_configuration
from .test_isolated_python_runtime import install as install_isolated_runtime
from .test_isolated_python_runtime import runtime_fixture
from .test_native_component_runtime_use import _native_fleet
from .test_orchestrator_fabric import _fabric


# ---------------------------------------------------------------------------
# Defect 1: Expired goal.deadline_at_ns does not crash schedule dispatch
# ---------------------------------------------------------------------------


def test_expired_goal_deadline_schedule_auto_disables_without_crashing(tmp_path: Path):
    fabric = _fabric(tmp_path)
    base_ns = time.time_ns()
    fabric.create_goal(
        goal_id="goal-expiring",
        owner_capsule_id="rocko",
        parent_goal_id=None,
        objective="Check expired deadline handling cleanly.",
        acceptance_check_ids=("check-deadline",),
        deadline_at_ns=base_ns + 5_000_000_000,
        command_id="create-goal-expiring",
    )
    fabric.transition_goal(
        goal_id="goal-expiring",
        state="active",
        command_id="activate-goal-expiring",
    )
    # Create an interval schedule that becomes due after the goal's deadline.
    fabric.create_schedule(
        schedule_id="sched-expiring-interval",
        owner_capsule_id="rocko",
        goal_id="goal-expiring",
        schedule_kind="interval",
        interval_ns=1_000_000_000,
        next_due_at_ns=base_ns + 1_000_000_000,
        enabled=True,
        command_id="create-sched-expiring",
    )
    # Dispatch well past the goal's deadline: must NOT raise ValueError or fail-loop.
    observed = base_ns + 20_000_000_000
    first = fabric.dispatch_due_schedules(observed_at_ns=observed, max_dispatches=4)
    assert first["receipts"] == []
    assert "sched-expiring-interval" in first["auto_disabled_schedule_ids"]
    assert first["remaining_due_schedule_ids"] == []
    sched = next(
        item
        for item in fabric.agent_graph.snapshot().schedules
        if item.schedule_id == "sched-expiring-interval"
    )
    assert sched.enabled is False
    mailbox = fabric.capsule("rocko")["mailbox"]
    assert mailbox["messages"] == []

    # Subsequent tick remains cleanly idle.
    second = fabric.dispatch_due_schedules(
        observed_at_ns=observed + 5_000_000_000, max_dispatches=4
    )
    assert second["receipts"] == []
    assert second["auto_disabled_schedule_ids"] == []


def test_enqueue_message_rejects_expired_deadline_as_conflict_not_value_error(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    snapshot = fabric.agent_graph.snapshot()
    mailbox = next(
        item for item in snapshot.mailboxes if item.owner_agent_id == "rocko"
    )
    with pytest.raises(DurableAgentGraphConflict, match="deadline"):
        fabric.agent_graph.enqueue_message(
            expected_graph_revision=snapshot.revision,
            expected_mailbox_revision=mailbox.revision,
            message_id="msg-expired-deadline",
            sender_agent_id="user",
            recipient_agent_id="rocko",
            message_type="assignment",
            visibility="private",
            created_at_ns=10_000_000_000,
            deadline_at_ns=10_000_000_000,
            payload={"note": "expired"},
            command_id="cmd-expired-deadline",
            _reserve_transition_headroom=True,
        )


# ---------------------------------------------------------------------------
# Defect 2: Completed/cancelled goals & non-active capsules fence schedules
# ---------------------------------------------------------------------------


def test_terminal_goal_rejects_enabled_schedule_and_auto_disables_existing_schedules(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    now_ns = time.time_ns()
    fabric.create_goal(
        goal_id="goal-done",
        owner_capsule_id="rocko",
        parent_goal_id=None,
        objective="Complete and disable linked schedule.",
        acceptance_check_ids=("check-done",),
        deadline_at_ns=now_ns + 60_000_000_000,
        command_id="create-goal-done",
    )
    fabric.transition_goal(
        goal_id="goal-done", state="active", command_id="activate-goal-done"
    )
    fabric.create_schedule(
        schedule_id="sched-done",
        owner_capsule_id="rocko",
        goal_id="goal-done",
        schedule_kind="interval",
        interval_ns=5_000_000_000,
        next_due_at_ns=now_ns,
        enabled=True,
        command_id="create-sched-done",
    )
    # Transitioning goal to completed auto-disables linked schedules immediately.
    fabric.transition_goal(
        goal_id="goal-done", state="completed", command_id="complete-goal-done"
    )
    sched = next(
        item
        for item in fabric.agent_graph.snapshot().schedules
        if item.schedule_id == "sched-done"
    )
    assert sched.enabled is False

    # Creating a new enabled schedule or re-enabling one for a terminal goal is rejected.
    with pytest.raises(DurableAgentGraphConflict, match="completed or cancelled"):
        fabric.create_schedule(
            schedule_id="sched-after-complete",
            owner_capsule_id="rocko",
            goal_id="goal-done",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns,
            enabled=True,
            command_id="create-sched-after-complete",
        )
    with pytest.raises(DurableAgentGraphConflict, match="completed or cancelled"):
        fabric.update_schedule(
            schedule_id="sched-done",
            interval_ns=5_000_000_000,
            next_due_at_ns=now_ns + 1_000_000_000,
            enabled=True,
            command_id="reenable-sched-done",
        )

    # Even if a goal was transitioned directly on the graph authority, dispatch auto-disables.
    fabric.create_goal(
        goal_id="goal-direct-cancel",
        owner_capsule_id="rocko",
        parent_goal_id=None,
        objective="Cancelled directly on graph.",
        acceptance_check_ids=("check-cancel",),
        deadline_at_ns=now_ns + 60_000_000_000,
        command_id="create-goal-direct-cancel",
    )
    fabric.create_schedule(
        schedule_id="sched-direct-cancel",
        owner_capsule_id="rocko",
        goal_id="goal-direct-cancel",
        schedule_kind="once",
        interval_ns=None,
        next_due_at_ns=now_ns,
        enabled=True,
        command_id="create-sched-direct-cancel",
    )
    snap = fabric.agent_graph.snapshot()
    goal_obj = next(g for g in snap.goals if g.goal_id == "goal-direct-cancel")
    fabric.agent_graph.transition_goal(
        "goal-direct-cancel",
        "cancelled",
        expected_graph_revision=snap.revision,
        expected_goal_revision=goal_obj.revision,
        command_id="direct-cancel-goal",
    )
    dispatched = fabric.dispatch_due_schedules(
        observed_at_ns=now_ns + 1_000_000, max_dispatches=4
    )
    assert dispatched["receipts"] == []
    assert "sched-direct-cancel" in dispatched["auto_disabled_schedule_ids"]
    assert fabric.capsule("rocko")["mailbox"]["messages"] == []


def test_non_active_owner_capsules_are_fenced_during_schedule_dispatch(tmp_path: Path):
    fabric = _fabric(tmp_path)
    wakes: list[str] = []
    fabric.mailbox_wake_delivery = SimpleNamespace(wake=lambda cid: wakes.append(cid))

    for cid in ("paused-worker", "completed-worker"):
        fabric.create_capsule(
            capsule_id=cid,
            parent_capsule_id="rocko",
            capsule_kind="worker",
            origin="delegated",
            name=cid,
            objective="Test schedule fencing.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=False,
            max_descendant_depth=0,
            command_id=f"create-{cid}",
        )
        now_ns = time.time_ns()
        fabric.create_goal(
            goal_id=f"goal-{cid}",
            owner_capsule_id=cid,
            parent_goal_id=None,
            objective="Due work for non-active capsule.",
            acceptance_check_ids=("check-work",),
            deadline_at_ns=now_ns + 120_000_000_000,
            command_id=f"create-goal-{cid}",
        )
        fabric.transition_goal(
            goal_id=f"goal-{cid}", state="active", command_id=f"activate-goal-{cid}"
        )
        fabric.create_schedule(
            schedule_id=f"sched-{cid}",
            owner_capsule_id=cid,
            goal_id=f"goal-{cid}",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns,
            enabled=True,
            command_id=f"create-sched-{cid}",
        )

    fabric.transition_capsule(
        capsule_id="paused-worker",
        status="paused",
        checkpoint_id=None,
        command_id="pause-worker",
    )
    fabric.transition_capsule(
        capsule_id="completed-worker",
        status="completed",
        checkpoint_id=None,
        command_id="complete-worker",
    )

    observed = time.time_ns() + 1_000_000_000
    first = fabric.dispatch_due_schedules(observed_at_ns=observed, max_dispatches=4)
    assert first["receipts"] == []
    assert wakes == []
    assert fabric.capsule("paused-worker")["mailbox"]["messages"] == []
    assert fabric.capsule("completed-worker")["mailbox"]["messages"] == []

    scheds = {item.schedule_id: item for item in fabric.agent_graph.snapshot().schedules}
    assert scheds["sched-paused-worker"].enabled is True
    assert scheds["sched-completed-worker"].enabled is False
    assert "sched-completed-worker" in first["auto_disabled_schedule_ids"]

    # Resuming the paused capsule allows its retained schedule to dispatch normally.
    fabric.transition_capsule(
        capsule_id="paused-worker",
        status="active",
        checkpoint_id=None,
        command_id="resume-worker",
    )
    resumed = fabric.dispatch_due_schedules(
        observed_at_ns=observed + 1_000_000_000, max_dispatches=4
    )
    assert [item["status"] for item in resumed["receipts"]] == ["succeeded"]
    assert wakes == ["paused-worker"]
    assert len(fabric.capsule("paused-worker")["mailbox"]["messages"]) == 1


# ---------------------------------------------------------------------------
# Defect 3: Retry on GRAPH_REVISION_MISMATCH, forbid terminal goal mutation,
#           and align acceptance_check_ids cap to 256
# ---------------------------------------------------------------------------


def test_goal_and_schedule_mutations_retry_on_graph_revision_mismatch(
    tmp_path: Path, monkeypatch
):
    fabric = _fabric(tmp_path)
    now_ns = time.time_ns()
    attempts: dict[str, int] = {}

    def _inject_single_mismatch(method_name: str):
        original = getattr(fabric.agent_graph, method_name)

        def wrapped(*args, **kwargs):
            attempts[method_name] = attempts.get(method_name, 0) + 1
            if attempts[method_name] == 1:
                raise DurableAgentGraphConflict(GRAPH_REVISION_MISMATCH)
            return original(*args, **kwargs)

        monkeypatch.setattr(fabric.agent_graph, method_name, wrapped)

    for name in (
        "create_goal",
        "update_goal",
        "transition_goal",
        "create_schedule",
        "update_schedule",
    ):
        _inject_single_mismatch(name)

    created = fabric.create_goal(
        goal_id="goal-retry",
        owner_capsule_id="rocko",
        parent_goal_id=None,
        objective="Initial objective",
        acceptance_check_ids=("check-1",),
        deadline_at_ns=now_ns + 60_000_000_000,
        command_id="cmd-create-goal-retry",
    )
    assert created["goal_id"] == "goal-retry"
    updated = fabric.update_goal(
        goal_id="goal-retry",
        objective="Updated objective",
        acceptance_check_ids=("check-1", "check-2"),
        deadline_at_ns=now_ns + 90_000_000_000,
        command_id="cmd-update-goal-retry",
    )
    assert updated["objective"] == "Updated objective"
    active = fabric.transition_goal(
        goal_id="goal-retry", state="active", command_id="cmd-transition-goal-retry"
    )
    assert active["state"] == "active"
    sched = fabric.create_schedule(
        schedule_id="sched-retry",
        owner_capsule_id="rocko",
        goal_id="goal-retry",
        schedule_kind="interval",
        interval_ns=5_000_000_000,
        next_due_at_ns=now_ns + 5_000_000_000,
        enabled=True,
        command_id="cmd-create-sched-retry",
    )
    assert sched["schedule_id"] == "sched-retry"
    updated_sched = fabric.update_schedule(
        schedule_id="sched-retry",
        interval_ns=10_000_000_000,
        next_due_at_ns=now_ns + 10_000_000_000,
        enabled=False,
        command_id="cmd-update-sched-retry",
    )
    assert updated_sched["enabled"] is False
    assert attempts == {
        "create_goal": 2,
        "update_goal": 2,
        "transition_goal": 2,
        "create_schedule": 2,
        "update_schedule": 2,
    }


def test_update_goal_forbids_mutating_completed_or_cancelled_goals(tmp_path: Path):
    fabric = _fabric(tmp_path)
    for goal_id, target_state in (
        ("goal-completed", "completed"),
        ("goal-cancelled", "cancelled"),
    ):
        fabric.create_goal(
            goal_id=goal_id,
            owner_capsule_id="rocko",
            parent_goal_id=None,
            objective="Will become terminal",
            acceptance_check_ids=("check-a",),
            deadline_at_ns=None,
            command_id=f"create-{goal_id}",
        )
        if target_state == "completed":
            fabric.transition_goal(
                goal_id=goal_id, state="active", command_id=f"activate-{goal_id}"
            )
        fabric.transition_goal(
            goal_id=goal_id, state=target_state, command_id=f"finish-{goal_id}"
        )
        with pytest.raises(DurableAgentGraphConflict, match="completed or cancelled"):
            fabric.update_goal(
                goal_id=goal_id,
                objective="Mutated after terminal",
                acceptance_check_ids=("check-a",),
                deadline_at_ns=None,
                command_id=f"mutate-{goal_id}",
            )
        snap = fabric.agent_graph.snapshot()
        current = next(g for g in snap.goals if g.goal_id == goal_id)
        with pytest.raises(DurableAgentGraphConflict, match="completed or cancelled"):
            fabric.agent_graph.update_goal(
                replace(current, objective="Direct mutation", revision=current.revision + 1),
                expected_graph_revision=snap.revision,
                expected_goal_revision=current.revision,
                command_id=f"direct-mutate-{goal_id}",
            )


def test_http_goal_acceptance_check_ids_cap_matches_256(tmp_path: Path):
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "req-goal-cap",
        ApplicationPrincipal.internal("user", ("orchestrators:manage", "orchestrators:read")),
    )
    too_many = [f"check-{i:03d}" for i in range(257)]
    rejected_create = registry.invoke(
        "orchestrators.manage",
        context,
        {
            "action": "create_goal",
            "goal_id": "goal-too-many",
            "owner_capsule_id": "rocko",
            "parent_goal_id": None,
            "objective": "Too many checks",
            "acceptance_check_ids": too_many,
            "deadline_at_ns": None,
            "command_id": "cmd-too-many-create",
        },
    )
    assert not rejected_create.ok and rejected_create.status == 400

    valid_checks = [f"check-{i:03d}" for i in range(256)]
    created = registry.invoke(
        "orchestrators.manage",
        context,
        {
            "action": "create_goal",
            "goal_id": "goal-exact-256",
            "owner_capsule_id": "rocko",
            "parent_goal_id": None,
            "objective": "Exact cap",
            "acceptance_check_ids": valid_checks,
            "deadline_at_ns": None,
            "command_id": "cmd-256-create",
        },
    )
    assert created.ok, created.as_dict()

    rejected_update = registry.invoke(
        "orchestrators.manage",
        context,
        {
            "action": "update_goal",
            "goal_id": "goal-exact-256",
            "objective": "Still too many checks",
            "acceptance_check_ids": too_many,
            "deadline_at_ns": None,
            "command_id": "cmd-too-many-update",
        },
    )
    assert not rejected_update.ok and rejected_update.status == 400


# ---------------------------------------------------------------------------
# Defect 4: Canvas deletion/node removal closes previews + cleans canvas_groups
# ---------------------------------------------------------------------------


def test_deleting_canvas_closes_preview_allows_close_and_cleans_canvas_groups(
    tmp_path: Path,
):
    values, identity = publish_and_open(tmp_path)
    _workspace, _root, canvas, context, browser, previews, services, _payload, factory = values
    try:
        snap = canvas.read("result", principal_id="user")
        node_id = snap.nodes[0].node_id
        grouped = services.invoke(
            "canvases.manage",
            context,
            {
                "action": "apply",
                "canvas_id": "result",
                "expected_revision": snap.revision,
                "expected_change_token": snap.change_token,
                "command_id": "add-group-before-delete",
                "upsert_groups": [
                    {
                        "schema_version": 1,
                        "group_id": "grp-1",
                        "label": "Preview Group",
                        "node_ids": [node_id],
                        "collapsed": False,
                    }
                ],
            },
        )
        assert grouped.ok, grouped.as_dict()
        assert len(previews._sessions) == 1
        preview_obj = next(iter(previews._sessions.values()))

        # Delete the canvas via canvases.manage transition.
        deleted = services.invoke(
            "canvases.manage",
            context,
            {
                "action": "transition",
                "canvas_id": "result",
                "lifecycle": "deleted",
                "expected_revision": grouped.result["revision"],
                "expected_change_token": grouped.result["change_token"],
                "command_id": "delete-canvas-with-preview",
                "confirmation": "delete:result",
            },
        )
        assert deleted.ok, deleted.as_dict()

        # Preview HTTP server & browser session must be closed immediately (no leak).
        assert previews._sessions == {}
        assert factory.drivers[0].closed is True
        assert not preview_obj.thread.is_alive()

        # canvas_groups rows must be deleted along with canvas_nodes (no orphan groups).
        with sqlite3.connect(canvas.database_path) as conn:
            remaining_groups = conn.execute(
                "SELECT COUNT(*) FROM canvas_groups WHERE canvas_id=?", ("result",)
            ).fetchone()[0]
        assert remaining_groups == 0

        # Calling preview.close as authorized owner after deletion must NOT return 403.
        closed_again = services.invoke(
            "canvases.manage", context, {"action": "preview.close", **identity}
        )
        assert closed_again.ok and closed_again.result["closed"] is True

        # Unauthorized intruder calling preview.close STILL gets 403.
        intruder = replace(
            context,
            principal=ApplicationPrincipal.internal("intruder", context.principal.scopes),
        )
        denied = services.invoke(
            "canvases.manage", intruder, {"action": "preview.close", **identity}
        )
        assert denied.status == 403
    finally:
        previews.stop_all()
        browser.stop_all()


def test_removing_preview_node_and_direct_authority_delete_close_previews(tmp_path: Path):
    # Case A: removing the preview node via canvases.manage apply eagerly closes preview.
    values_a, _identity_a = publish_and_open(tmp_path / "case_a")
    _ws, _root, canvas_a, ctx_a, browser_a, previews_a, services_a, _pl, factory_a = values_a
    try:
        snap = canvas_a.read("result", principal_id="user")
        removed = services_a.invoke(
            "canvases.manage",
            ctx_a,
            {
                "action": "apply",
                "canvas_id": "result",
                "expected_revision": snap.revision,
                "expected_change_token": snap.change_token,
                "command_id": "remove-preview-node",
                "remove_node_ids": [snap.nodes[0].node_id],
            },
        )
        assert removed.ok, removed.as_dict()
        assert previews_a._sessions == {}
        assert factory_a.drivers[0].closed is True
    finally:
        previews_a.stop_all()
        browser_a.stop_all()

    # Case B: direct authority delete leaves session open, then preview.close succeeds (no 403).
    values_b, identity_b = publish_and_open(tmp_path / "case_b")
    _ws, _root, canvas_b, ctx_b, browser_b, previews_b, services_b, _pl, factory_b = values_b
    try:
        snap = canvas_b.read("result", principal_id="user")
        canvas_b.transition_lifecycle(
            "result",
            lifecycle="deleted",
            expected_revision=snap.revision,
            expected_change_token=snap.change_token,
            command_id="direct-delete",
            principal_id="user",
            confirmation="delete:result",
        )
        assert len(previews_b._sessions) == 1
        closed = services_b.invoke(
            "canvases.manage", ctx_b, {"action": "preview.close", **identity_b}
        )
        assert closed.ok and closed.result["closed"] is True
        assert previews_b._sessions == {}
        assert factory_b.drivers[0].closed is True
    finally:
        previews_b.stop_all()
        browser_b.stop_all()


# ---------------------------------------------------------------------------
# Defect 5: .stat-cache.json seeds once files mature even on in-process cache hit
# ---------------------------------------------------------------------------


def test_stat_cache_seeds_on_warm_resolver_hit_once_files_mature_and_cached_empty_stays_fail_closed(
    tmp_path: Path, monkeypatch
):
    from agent_rocko import isolated_python_runtime as ipr

    manager, authority, lock, _ = runtime_fixture(tmp_path)
    install_isolated_runtime(manager)
    target = manager.install_root / "components/inference.vllm"
    cache_path = ipr._runtime_stat_cache_path(target, lock["entry_id"])
    assert cache_path is not None

    # Enable POSIX stat-cache path deterministically across OSes.
    monkeypatch.setattr(ipr, "_use_stat_identity_cache", lambda: True)
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    ipr._RUNTIME_STAT_CACHE_PERSISTED.clear()
    cache_path.unlink(missing_ok=True)

    sample_stat = (target / "runtime/sample.py").lstat()
    fresh_now_ns = max(sample_stat.st_mtime_ns, sample_stat.st_ctime_ns) + 500_000_000
    monkeypatch.setattr(ipr.time, "time_ns", lambda: fresh_now_ns)

    resolver = InferenceRuntimeResolver(
        authority,
        shared_python_graph=SimpleNamespace(observe=lambda *a: None),
        component_root=tmp_path / "native",
        python_pack_manager=manager,
        distribution_provider=None,
    )
    # First resolve while files are < 2s old populates in-process cache but cannot seed sidecar yet.
    resolver.resolve(_vllm_configuration())
    assert len(resolver._python_runtime_cache) == 1
    assert not cache_path.exists()

    # Advance past maturity (>= 2s old): second resolve hits self._python_runtime_cache
    # and MUST persist .stat-cache.json cleanly!
    mature_now_ns = fresh_now_ns + 10_000_000_000
    monkeypatch.setattr(ipr.time, "time_ns", lambda: mature_now_ns)
    resolver.resolve(_vllm_configuration())
    assert cache_path.is_file()
    persisted = json.loads(cache_path.read_text(encoding="utf-8"))
    assert "sample.py" in persisted["files"]

    # Simulate cold process restart: verify_runtime loads .stat-cache.json and skips hashing sample.py.
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    ipr._RUNTIME_STAT_CACHE_PERSISTED.clear()
    hashed: list[str] = []
    real_digest = ipr._digest_file

    def counting_digest(path: Path, **kwargs):
        hashed.append(path.name)
        return real_digest(path, **kwargs)

    monkeypatch.setattr(ipr, "_digest_file", counting_digest)
    ipr.verify_runtime(target, lock)
    assert "sample.py" not in hashed

    # Install/recovery cached={} remains 100% fail-closed full-byte hashing.
    hashed.clear()
    ipr.verify_runtime(target, lock, cached={})
    assert "sample.py" in hashed


def test_stat_cache_resumable_partial_checkpoint_on_cancel_and_fail_closed_on_tamper(
    tmp_path: Path, monkeypatch
):
    from agent_rocko import isolated_python_runtime as ipr

    manager, _authority, lock, _ = runtime_fixture(tmp_path)
    install_isolated_runtime(manager)
    target = manager.install_root / "components/inference.vllm"
    runtime_root = target / "runtime"
    # Add two extra files and refresh the signed manifest + assembly proof so
    # tree_manifest hashes 3 regular files and can be cancelled mid-verification.
    (runtime_root / "extra_a.py").write_text("VALUE = 'alpha'\n", encoding="utf-8")
    (runtime_root / "extra_b.py").write_text("VALUE = 'beta'\n", encoding="utf-8")
    tree, _ = ipr.tree_manifest(runtime_root, lock["isolated_runtime"], cached={})
    manifest_path = runtime_root / "runtime-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["tree"] = tree
    manifest_bytes = (json.dumps(manifest, sort_keys=True) + "\n").encode("utf-8")
    manifest_path.write_bytes(manifest_bytes)
    new_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    ipr._publish_assembly_proof(
        manager.install_root, lock, {"manifest_sha256": new_manifest_sha}
    )

    cache_path = ipr._runtime_stat_cache_path(target, lock["entry_id"])
    assert cache_path is not None

    monkeypatch.setattr(ipr, "_use_stat_identity_cache", lambda: True)
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    ipr._RUNTIME_STAT_CACHE_PERSISTED.clear()
    cache_path.unlink(missing_ok=True)

    # Ensure all runtime files are mature (>= 2s old).
    newest_ns = max(
        max(p.lstat().st_mtime_ns, p.lstat().st_ctime_ns)
        for p in (
            runtime_root / "sample.py",
            runtime_root / "extra_a.py",
            runtime_root / "extra_b.py",
        )
    )
    mature_now_ns = newest_ns + 10_000_000_000
    monkeypatch.setattr(ipr.time, "time_ns", lambda: mature_now_ns)
    # Run single-threaded hashing deterministically to trigger cancel after 1 of 3 files.
    monkeypatch.setattr(ipr, "_hash_workers", lambda: 1)

    cancel_flag = threading.Event()
    hashed_run1: list[str] = []
    real_digest = ipr._digest_file

    def cancel_after_first(path: Path, **kwargs):
        digest = real_digest(path, **kwargs)
        if path.name != "runtime-manifest.json":
            hashed_run1.append(path.name)
            cancel_flag.set()
        return digest

    monkeypatch.setattr(ipr, "_digest_file", cancel_after_first)
    with pytest.raises(ipr.ComponentDriverError, match="cancelled"):
        ipr.verify_runtime(target, lock, cancellation_requested=cancel_flag.is_set)

    # Partial checkpoint MUST be saved for the 1 verified file, and NEVER for unhashed files.
    assert len(hashed_run1) == 1
    assert cache_path.is_file()
    partial = json.loads(cache_path.read_text(encoding="utf-8"))
    assert len(partial["files"]) == 1
    checkpointed_name = Path(next(iter(partial["files"]))).name
    assert checkpointed_name == hashed_run1[0]

    # Resume on a fresh process: checkpointed file is skipped while remaining 2 files hash cleanly!
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    ipr._RUNTIME_STAT_CACHE_PERSISTED.clear()
    hashed_run2: list[str] = []

    def count_run2(path: Path, **kwargs):
        if path.name != "runtime-manifest.json":
            hashed_run2.append(path.name)
        return real_digest(path, **kwargs)

    monkeypatch.setattr(ipr, "_digest_file", count_run2)
    ipr.verify_runtime(target, lock)
    assert checkpointed_name not in hashed_run2
    assert len(hashed_run2) == 2
    full = json.loads(cache_path.read_text(encoding="utf-8"))
    assert len(full["files"]) == 3

    # Fail-closed tamper check: if a tampered file is observed before cancel, delete cache!
    ipr._RUNTIME_IDENTITIES_CACHE.clear()
    ipr._RUNTIME_STAT_CACHE_PERSISTED.clear()
    tampered = runtime_root / "sample.py"
    tampered.write_bytes(tampered.read_bytes() + b"\n# tampered\n")
    tamper_cancel = threading.Event()

    def cancel_after_tamper(path: Path, **kwargs):
        digest = real_digest(path, **kwargs)
        if path.name == "sample.py":
            tamper_cancel.set()
        return digest

    monkeypatch.setattr(ipr, "_digest_file", cancel_after_tamper)
    with pytest.raises(ipr.ComponentDriverError):
        ipr.verify_runtime(target, lock, cancellation_requested=tamper_cancel.is_set)
    assert not cache_path.exists()


# ---------------------------------------------------------------------------
# Defect 6: pack_verify cancel_check + _claim_native_runtime_use lock release
# ---------------------------------------------------------------------------


def test_components_manage_pack_verify_threads_cancel_check(tmp_path: Path):
    seen_cancel_checks: list[object] = []

    class FakePackManager:
        qualified_pack_ids = ("inference.vllm",)
        acquisition_available = False

        def review(self, *args, **kwargs):
            return {}

        def acquire(self, *args, **kwargs):
            return {}

        def install(self, *args, **kwargs):
            return {}

        def recover(self, *args, **kwargs):
            return []

        def set_enabled(self, *args, **kwargs):
            return {}

        def release(self, *args, **kwargs):
            return {}

        def verify(self, component_id: str, *, cancel_check=None):
            seen_cancel_checks.append(cancel_check)
            if cancel_check is not None and cancel_check():
                raise RuntimeError("cancelled during verify")
            return {"component_id": component_id, "integrity": "verified"}

    authority = OptionalComponentStateAuthority(
        tmp_path / "state",
        catalog=load_optional_component_catalog(),
        operation_log=OperationDebugLog(tmp_path / "state-log"),
    )
    registry = build_application_service_registry(
        build_component_application_service_bindings(
            authority, pack_manager=FakePackManager()
        )
    )
    principal = ApplicationPrincipal.internal(
        "user", ("components:read", "components:manage")
    )
    ok_ctx = ApplicationServiceContext("req-verify-ok", principal)
    ok_res = registry.invoke(
        "components.manage",
        ok_ctx,
        {"action": "pack_verify", "component_id": "inference.vllm"},
    )
    assert ok_res.ok, ok_res.as_dict()
    assert len(seen_cancel_checks) == 1 and callable(seen_cancel_checks[0])

    # Pre-cancelled context aborts before calling verify with 409 components.cancelled.
    cancel_flag = threading.Event()
    cancel_flag.set()
    cancelled_ctx = ApplicationServiceContext(
        "req-verify-cancelled", principal, cancel_event=cancel_flag
    )
    cancelled_res = registry.invoke(
        "components.manage",
        cancelled_ctx,
        {"action": "pack_verify", "component_id": "inference.vllm"},
    )
    assert not cancelled_res.ok and cancelled_res.status == 409
    assert cancelled_res.error_code in {"components.cancelled", "capability.cancelled"}
    assert len(seen_cancel_checks) == 1

    # Also test mid-verify cancellation: cancel_event trips AFTER entering verify().
    mid_flag = threading.Event()
    mid_ctx = ApplicationServiceContext(
        "req-verify-mid-cancel", principal, cancel_event=mid_flag
    )
    orig_verify = FakePackManager.verify

    def cancel_inside_verify(self, component_id: str, *, cancel_check=None):
        assert callable(cancel_check) and cancel_check() is False
        mid_flag.set()
        assert cancel_check() is True
        return orig_verify(self, component_id, cancel_check=cancel_check)

    FakePackManager.verify = cancel_inside_verify  # type: ignore[method-assign]
    mid_res = registry.invoke(
        "components.manage",
        mid_ctx,
        {"action": "pack_verify", "component_id": "inference.vllm"},
    )
    assert not mid_res.ok and mid_res.status == 409
    assert mid_res.error_code == "components.cancelled"


def test_fleet_load_claim_native_runtime_use_releases_fleet_locks_and_respects_cancel(
    tmp_path: Path, monkeypatch
):
    config, runtime, manager, _composition = _native_fleet(tmp_path)
    model = SimpleNamespace(content_identity_sha256="3" * 64, draft=None)
    plan_sha = "a" * 64
    monkeypatch.setattr(
        manager,
        "_resolved_plan",
        lambda _config, **_kw: (
            {"plan_sha256": plan_sha, "launch_contract_sha256": "c" * 64},
            runtime,
            model,
        ),
    )
    monkeypatch.setattr(manager, "_artifact_references", lambda *a, **k: [])
    monkeypatch.setattr(manager, "_add_artifact_reference", lambda *a, **k: None)
    monkeypatch.setattr(
        manager,
        "_supervisor",
        lambda *a: SimpleNamespace(
            start=lambda **kw: {"state": "loaded", "healthy": True, "generation": 1},
            stop=lambda **kw: None,
        ),
    )
    entered_claim = threading.Event()
    release_claim = threading.Event()
    cancel_requested = threading.Event()
    captured_cancel_checks: list[object] = []

    def slow_resolve(configuration, *, cancel_check=None):
        captured_cancel_checks.append(cancel_check)
        entered_claim.set()
        assert release_claim.wait(5)
        if cancel_check is not None and cancel_check():
            raise InferenceModelFleetError("cancelled inside resolver")
        return runtime

    manager.runtime_resolver = SimpleNamespace(resolve=slow_resolve)
    errors: list[BaseException] = []

    def run_load():
        try:
            manager.load(
                config,
                reviewed_plan_sha256=plan_sha,
                idempotency_key="idem-claim-cancel",
                principal_id="user",
                operation_id="op-claim-cancel",
                confirmed=True,
                cancellation_requested=cancel_requested.is_set,
            )
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=run_load)
    worker.start()
    try:
        assert entered_claim.wait(5)
        # Global fleet lock must NOT be held while claim_native_runtime_use resolves!
        acquired = manager._lock.acquire(blocking=False)
        assert acquired, "fleet self._lock was held across slow native runtime claim"
        manager._lock.release()
        assert isinstance(manager.list_status(probe_health=False), (list, tuple))

        # Cancel the load and release the blocked resolver: cancel_check must be threaded & True.
        assert len(captured_cancel_checks) == 1 and callable(captured_cancel_checks[0])
        assert captured_cancel_checks[0]() is False
        cancel_requested.set()
        assert captured_cancel_checks[0]() is True
        release_claim.set()
        worker.join(timeout=5)
        assert not worker.is_alive()
        assert errors and isinstance(errors[0], InferenceModelFleetError)
        assert manager._get_record(config.instance_id)["state"] == "start_failed"
    finally:
        release_claim.set()
        worker.join(timeout=5)


# ---------------------------------------------------------------------------
# Defect 7: Self-build None registry guards, dynamic master_capsule_id,
#           repository_root, mixed capabilities, and 1024 test-file cap
# ---------------------------------------------------------------------------


def test_application_source_update_none_registry_and_custom_master_capsule_id(
    tmp_path: Path, monkeypatch
):
    host = tmp_path / "source-update-host"
    host.mkdir()
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", str(host))

    events = HarnessEventStore(tmp_path / "events.sqlite3")
    fabric = SimpleNamespace(
        master_capsule_id="custom-rocko",
        self_build=SimpleNamespace(state_root=tmp_path),
        build_id="build-1",
        event_store=events,
        _application_services=None,
        _active_chat_cancellations={},
        resource_broker=SimpleNamespace(
            snapshot=lambda: {
                "active_count": 0,
                "active_process_count": 0,
                "active_activity_count": 0,
                "cleanup_required_count": 0,
            }
        ),
        operation_log=OperationDebugLog(tmp_path / "op-log"),
    )
    delivery = SimpleNamespace(
        maintenance_holder=lambda: ("delivery_busy", None),
        wake=lambda: None,
    )
    workflow = SimpleNamespace(
        controller=SimpleNamespace(fabric=fabric),
        delivery=delivery,
        snapshot=lambda: {"active_count": 0, "pending_count": 0, "cleanup_workflows": []},
    )
    owner = ApplicationSourceUpdates(workflow)

    # _commit_pending_guard failure path with _application_services=None must NOT crash.
    assert owner._commit_pending_guard(host, SimpleNamespace(atomic=lambda *a: None), "req") is False

    # Stale queued timeout path in scan_page with _application_services=None must NOT crash.
    from tests.packaging.test_application_source_update import update as update_helper

    monkeypatch.setattr(
        owner,
        "_helper",
        lambda: (
            host,
            SimpleNamespace(
                atomic=update_helper.atomic,
                encoded=update_helper.encoded,
                read_json=update_helper.read_json,
            ),
        ),
    )
    owner._save(
        {
            "request_id": "source-update-" + "a" * 40,
            "state": "queued",
            "created_at_ns": 1,
            "origin": None,
            "notice_settled": True,
        }
    )
    assert owner.scan_page() is False
    assert owner._load()["state"] == "cancelled"

    # Hardcoded 'capsule/rocko' must be rejected when master_capsule_id is 'custom-rocko'.
    wrong_ctx = ApplicationServiceContext(
        "req-wrong-master",
        ApplicationPrincipal.internal("capsule/rocko", ("self-build:manage",)),
    )
    with pytest.raises(PermissionError, match="main Rocko"):
        owner.request(wrong_ctx, "candidate-1", "checkpoint-1")

    # Custom master capsule passes the actor check (fails later on workflow lineage, not actor check).
    custom_ctx = ApplicationServiceContext(
        "req-custom-master",
        ApplicationPrincipal.internal("capsule/custom-rocko", ("self-build:manage",)),
    )
    with pytest.raises(Exception) as caught:
        owner.request(custom_ctx, "candidate-1", "checkpoint-1")
    assert not isinstance(caught.value, PermissionError) or "main Rocko" not in str(caught.value)


def test_mediated_self_build_validate_plan_uses_repository_root(tmp_path: Path):
    from agent_rocko.self_build_workspace import SelfBuildSbom

    repo = tmp_path / "repo"
    (repo / "src/agent_rocko").mkdir(parents=True)
    (repo / "src/agent_rocko/existing.py").write_text("VALUE = 1\n", encoding="utf-8")
    # Create an empty directory on disk at repository_root (absent from observed_base.files
    # and base_dirs), so only checking self.assembler.repository_root catches the add collision!
    (repo / "src/agent_rocko/empty_existing_dir").mkdir()
    policy = SelfBuildEffectPolicy(
        schema_version=1,
        policy_id="test-policy",
        source_paths=("src/agent_rocko",),
        allowed_effects=("candidate.read", "candidate.write"),
        allowed_executable_ids=(),
        network_allowed=False,
        max_files=128,
        max_total_bytes=1024 * 1024,
        max_file_bytes=64 * 1024,
    )
    assembler = SelfBuildWorkspaceAssembler(repo, tmp_path / "candidates", policy=policy)
    base = assembler.inspect_base()
    assert all(
        path != "src/agent_rocko/empty_existing_dir" for path, _, _ in base.files
    )
    sbom = SelfBuildSbom(1, "sbom-1", "a" * 64, ())
    preparer = MediatedSelfBuildCandidatePreparer(
        assembler=assembler,
        proposer_capsule_id="rocko",
        base_build_id="build-1",
        gap_assessment_sha256="b" * 64,
        sbom=sbom,
        required_check_ids=("check-unit",),
    )
    with pytest.raises(ValueError, match="add target already exists"):
        preparer.validate_plan_arguments(
            {
                "expected_base_tree_sha256": base.tree_sha256,
                "changes": [
                    {
                        "action": "add",
                        "path": "src/agent_rocko/empty_existing_dir",
                        "after_content": "NEW=2\n",
                        "expected_after_sha256": hashlib.sha256(b"NEW=2\n").hexdigest(),
                    }
                ],
                "qualification_checks": [
                    {
                        "check_id": "check-unit",
                        "template_id": "tpl-unit",
                        "depends_on_check_ids": [],
                    }
                ],
            }
        )


def test_self_build_manage_mixed_capabilities_and_1024_test_cap(tmp_path: Path):
    sb_reads = MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES["self_build.manage"][
        "read_only"
    ]
    assert {"review_summary", "candidate_provenance", "baseline"} <= sb_reads

    # Verify >256 candidate regression test files (e.g. 300) are accepted by both checks.
    candidate_root = tmp_path / "candidate"
    tests_dir = candidate_root / "src/agent_rocko/self_build_tests"
    tests_dir.mkdir(parents=True)
    for idx in range(300):
        (tests_dir / f"test_wave7_mod_{idx:03d}.py").write_text(
            "def test_ok():\n    assert True\n", encoding="utf-8"
        )
    discovered = _candidate_test_files(tests_dir)
    assert len(discovered) == 300
    changed = changed_candidate_tests(candidate_root)
    assert len(changed) == 300


# ---------------------------------------------------------------------------
# Defect 8: AR_TTS_WORKER_TOKEN / AR_WORKER_TOKEN propagation in TTS/Whisper
# ---------------------------------------------------------------------------


def _extract_tts_api_functions(names: set[str], extra_ns: dict) -> dict:
    path = Path("engines/tts_server/server/tts_api_server.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in names
    ]
    for node in nodes:
        node.decorator_list = []
    ns = dict(extra_ns)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), ns)
    return ns


def test_tts_worker_auth_headers_propagate_across_worker_manager_and_api_server(
    tmp_path: Path, monkeypatch
):
    server_dir = str(Path("engines/tts_server/server").resolve())
    if server_dir not in sys.path:
        sys.path.insert(0, server_dir)
    import worker_manager as wm

    # 1. Verify _worker_auth_headers precedence in worker_manager.
    monkeypatch.delenv("AR_TTS_WORKER_TOKEN", raising=False)
    monkeypatch.delenv("AR_WORKER_TOKEN", raising=False)
    assert wm._worker_auth_headers() == {}

    monkeypatch.setenv("AR_WORKER_TOKEN", "fallback-worker-tok")
    assert wm._worker_auth_headers() == {"X-AR-Worker-Token": "fallback-worker-tok"}

    monkeypatch.setenv("AR_TTS_WORKER_TOKEN", "primary-tts-tok")
    assert wm._worker_auth_headers() == {"X-AR-Worker-Token": "primary-tts-tok"}

    # 2. Verify worker_manager HTTP calls (/health, /load, /unload) attach X-AR-Worker-Token.
    wm_calls: list[tuple[str, str, dict | None]] = []

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url, *, headers=None, **kwargs):
            wm_calls.append(("GET", url, headers))
            return SimpleNamespace(
                status_code=200,
                text="",
                content=b"{}",
                json=lambda: {
                    "model": "kokoro",
                    "pid": 4242,
                    "vram_used_mb": 100,
                    "vram_total_mb": 1000,
                    "loaded_sizes": ["base"],
                },
                raise_for_status=lambda: None,
            )

        async def post(self, url, *, headers=None, **kwargs):
            wm_calls.append(("POST", url, headers))
            return SimpleNamespace(
                status_code=200,
                text="",
                content=b"{}",
                json=lambda: {"status": "loaded", "size": "base"},
                raise_for_status=lambda: None,
            )

    monkeypatch.setattr(wm.httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(wm, "observe_unreaped_child_exit", lambda _p: None)
    monkeypatch.setattr(wm, "WORKER_LOG_DIR", tmp_path / "logs")
    manager = wm.WorkerManager()
    worker = wm.WorkerInfo(
        "kokoro-1",
        "kokoro",
        19123,
        "cpu",
        process=SimpleNamespace(pid=4242),
        status="starting",
    )
    manager.registry.register(worker)

    async def _run_wm():
        await manager._wait_for_healthy(worker)
        await manager._load_model(worker)
        monkeypatch.setattr(manager, "_force_kill", lambda _w: asyncio.sleep(0))
        monkeypatch.setattr(manager, "_mapped_app_files", lambda _p: set())
        monkeypatch.setattr(manager, "reclaim_model_file_cache", lambda *a: {})
        monkeypatch.setattr(manager, "_reclaim_memory", lambda: None)
        monkeypatch.setattr(wm, "release_empty_workload_cache", lambda: None)
        await manager.kill_worker("kokoro-1")

    asyncio.run(_run_wm())
    assert [
        (method, url.rsplit("/", 1)[-1], hdrs) for method, url, hdrs in wm_calls
    ] == [
        ("GET", "health", {"X-AR-Worker-Token": "primary-tts-tok"}),
        ("POST", "load", {"X-AR-Worker-Token": "primary-tts-tok"}),
        ("GET", "health", {"X-AR-Worker-Token": "primary-tts-tok"}),
        ("POST", "unload", {"X-AR-Worker-Token": "primary-tts-tok"}),
    ]

    # 3. Verify tts_api_server worker calls attach X-AR-Worker-Token via _worker_auth_headers.
    api_calls: list[tuple[str, str, dict | None]] = []

    class FakeApiAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url, *, headers=None, **kwargs):
            api_calls.append(("GET", url, headers))
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"loaded_sizes": ["base"]},
                raise_for_status=lambda: None,
            )

        async def post(self, url, *, headers=None, **kwargs):
            api_calls.append(("POST", url, headers))
            return SimpleNamespace(
                status_code=200,
                content=b'{"status":"loaded","size":"base"}',
                json=lambda: {"status": "loaded", "size": "base"},
                raise_for_status=lambda: None,
            )

        def stream(self, method, url, *, headers=None, **kwargs):
            api_calls.append((f"STREAM:{method}", url, headers))

            class _Resp:
                status_code = 200

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    pass

                async def aiter_bytes(self, chunk_size=65536):
                    yield b'{"text":"hello"}'

            return _Resp()

    whisper_worker = SimpleNamespace(
        worker_id="whisper-1",
        model="whisper",
        port=19200,
        device="cpu",
        status="ready",
        current_job="sub-1",
        process=SimpleNamespace(pid=5151),
        process_start_token="tok-5151",
    )
    fake_registry = SimpleNamespace(
        get=lambda wid: whisper_worker if wid == "whisper-1" else None,
        begin_unload=lambda wid: "ready",
        workers_for_model=lambda m: [whisper_worker] if m == "whisper" else [],
        atomic_pick_and_mark_busy=lambda *a, **k: whisper_worker,
        mark_ready=lambda wid: None,
    )
    ns = _extract_tts_api_functions(
        {
            "_worker_auth_headers",
            "unload_worker",
            "whisper_info",
            "_whisper_size_action",
            "_asr_infer",
        },
        {
            "os": os,
            "asyncio": asyncio,
            "Optional": Optional,
            "HTTPException": HTTPException,
            "registry": fake_registry,
            "httpx": SimpleNamespace(
                AsyncClient=FakeApiAsyncClient,
                HTTPError=httpx.HTTPError,
                Response=httpx.Response,
                Request=httpx.Request,
            ),
            "WHISPER_AVAILABLE_MODELS": {"tiny": {}, "base": {}},
            "WHISPER_MODEL_SIZE": "base",
            "WHISPER_ENABLED": True,
            "MAX_ASR_RESULT_BYTES": 1024 * 1024,
            "TtsRuntimeContentError": RuntimeError,
            "whisper_model_path": lambda size: tmp_path / f"{size}.pt",
            "_require_runtime_content_http": lambda _m: None,
            "_asr_worker_identity": lambda _w, _s: "sha-identity",
        },
    )
    assert ns["_worker_auth_headers"]() == {"X-AR-Worker-Token": "primary-tts-tok"}

    async def _run_api():
        await ns["unload_worker"]("whisper-1")
        await ns["whisper_info"]()
        await ns["_whisper_size_action"]("base", "load", "whisper-1")
        res = await ns["_asr_infer"](whisper_worker, tmp_path / "audio.wav", {"size": "base"})
        assert res == {"text": "hello"}

    asyncio.run(_run_api())
    assert [
        (kind, url.split(":19200", 1)[1], hdrs) for kind, url, hdrs in api_calls
    ] == [
        ("POST", "/unload", {"X-AR-Worker-Token": "primary-tts-tok"}),
        ("GET", "/health", {"X-AR-Worker-Token": "primary-tts-tok"}),
        ("POST", "/whisper/base/load", {"X-AR-Worker-Token": "primary-tts-tok"}),
        ("STREAM:POST", "/transcribe", {"X-AR-Worker-Token": "primary-tts-tok"}),
    ]

    # Verify fallback to AR_WORKER_TOKEN when AR_TTS_WORKER_TOKEN is unset.
    monkeypatch.delenv("AR_TTS_WORKER_TOKEN", raising=False)
    monkeypatch.setenv("AR_WORKER_TOKEN", "only-generic-worker-tok")
    assert ns["_worker_auth_headers"]() == {
        "X-AR-Worker-Token": "only-generic-worker-tok"
    }
