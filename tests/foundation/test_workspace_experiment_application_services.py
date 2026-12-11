from __future__ import annotations

from pathlib import Path
from threading import Event

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiment_application_services import (
    build_workspace_experiment_application_service_bindings,
)
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority


def _context(principal: str, scopes: tuple[str, ...]) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id="request-one",
        principal=ApplicationPrincipal(principal, "internal", scopes, True, False),
    )


def test_cancelled_workspace_capture_has_a_typed_response_and_no_snapshot(tmp_path):
    workspace = tmp_path / 'workspace'; workspace.mkdir()
    (workspace / 'file.txt').write_text('bounded', encoding='utf-8')
    authority = WorkspaceExperimentAuthority(tmp_path / 'workspace.sqlite3', workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / 'artifacts'))
    registry = build_application_service_registry(build_workspace_experiment_application_service_bindings(authority))
    cancelled = Event(); cancelled.set()
    context = ApplicationServiceContext(request_id='cancelled',
        principal=ApplicationPrincipal('worker', 'internal', ('workspaces:manage',), True, False), cancel_event=cancelled)
    result = registry.invoke('workspaces.manage', context, {'action':'checkpoint_capture', 'selected_paths':['file.txt']})
    assert result.status == 409 and result.error_code == 'capability.cancelled'
    assert authority.list_snapshots()['snapshots'] == []


def test_workspace_services_cover_remote_read_manage_and_independent_review(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "file.txt").write_text("base", encoding="utf-8")
    authority = WorkspaceExperimentAuthority(
        tmp_path / "state.sqlite3",
        workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        clock_ns=lambda: 100,
    )
    registry = build_application_service_registry(
        build_workspace_experiment_application_service_bindings(authority)
    )
    worker = _context("worker", ("workspaces:read", "workspaces:manage"))
    reviewer = _context("reviewer", ("workspaces:read", "workspaces:manage"))

    checkpoint_result = registry.invoke(
        "workspaces.manage",
        worker,
        {"action": "checkpoint_capture", "selected_paths": ["file.txt"]},
    )
    assert checkpoint_result.ok
    checkpoint = checkpoint_result.result
    (workspace / "file.txt").write_text("next", encoding="utf-8")
    prepared = registry.invoke(
        "workspaces.manage",
        worker,
        {"action": "promotion_prepare", "checkpoint_id": checkpoint["snapshot_id"]},
    )
    assert prepared.ok
    candidate = prepared.result["candidate"]
    comparison = prepared.result["comparison"]
    review = registry.invoke(
        "workspaces.manage",
        reviewer,
        {
            "action": "promotion_review",
            "candidate_id": candidate["snapshot_id"],
            "expected_candidate_sha256": candidate["snapshot_sha256"],
            "expected_comparison_sha256": comparison["comparison_sha256"],
            "review_id": "review-one",
            "decision": "approved",
            "reason": "reviewed",
        },
    )
    assert review.ok
    assert review.result["promotion_performed"] is False
    assert registry.invoke(
        "workspaces.read",
        reviewer,
        {"action": "promotion_review", "review_id": "review-one"},
    ).result["decision"] == "approved"

    forbidden = registry.invoke(
        "workspaces.manage",
        _context("other", ("workspaces:read",)),
        {"action": "checkpoint_capture", "selected_paths": ["file.txt"]},
    )
    assert forbidden.status == 403


def test_workspace_read_namespace_stays_separate_from_manage(tmp_path):
    workspace = tmp_path / 'workspace'; workspace.mkdir()
    authority = WorkspaceExperimentAuthority(tmp_path / 'state.sqlite3', workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / 'artifacts'))
    registry = build_application_service_registry(build_workspace_experiment_application_service_bindings(authority))
    context = _context('worker', ('workspaces:read', 'workspaces:manage'))
    for action in ('list', 'experiments'):
        result = registry.invoke('workspaces.read', context, {'action':action})
        assert result.ok, (action, result)
    for action in ('create_file', 'list', []):
        result = registry.invoke('workspaces.manage', context, {'action':action})
        assert result.status == 400 and result.error_code == 'workspaces.invalid_request'
    assert authority.list_snapshots()['snapshots'] == []


def test_workspace_read_capabilities_and_actionable_unsupported_action(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    authority = WorkspaceExperimentAuthority(
        tmp_path / "state.sqlite3",
        workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
    )
    registry = build_application_service_registry(
        build_workspace_experiment_application_service_bindings(authority)
    )
    ctx = _context("worker", ("workspaces:read",))
    caps = registry.invoke("workspaces.read", ctx, {"action": "capabilities"})
    assert caps.ok and caps.status == 200
    assert {"capabilities", "experiments", "list", "integrity", "snapshot"} <= set(caps.result["actions"])

    bad = registry.invoke("workspaces.read", ctx, {"action": "not_an_action"})
    assert bad.status == 400 and bad.error_code == "workspaces.invalid_request"
    assert "Supported actions:" in (bad.error_message or "")
    assert "experiments" in (bad.error_message or "") and "list" in (bad.error_message or "")


def test_workspace_list_clears_next_snapshot_id_when_exhausted(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("one", encoding="utf-8")
    authority = WorkspaceExperimentAuthority(
        tmp_path / "state.sqlite3",
        workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
    )
    registry = build_application_service_registry(
        build_workspace_experiment_application_service_bindings(authority)
    )
    ctx = _context("worker", ("workspaces:read", "workspaces:manage"))
    s1 = registry.invoke(
        "workspaces.manage",
        ctx,
        {"action": "checkpoint_capture", "selected_paths": ["a.txt"]},
    )
    assert s1.ok
    (workspace / "a.txt").write_text("two", encoding="utf-8")
    s2 = registry.invoke(
        "workspaces.manage",
        ctx,
        {"action": "checkpoint_capture", "selected_paths": ["a.txt"]},
    )
    assert s2.ok

    page1 = registry.invoke("workspaces.read", ctx, {"action": "list", "limit": 1})
    assert page1.ok and page1.result["has_more"] is True
    assert page1.result["next_snapshot_id"] == page1.result["snapshots"][0]["snapshot_id"]

    page2 = registry.invoke(
        "workspaces.read",
        ctx,
        {"action": "list", "limit": 1, "after_snapshot_id": page1.result["next_snapshot_id"]},
    )
    assert page2.ok and page2.result["has_more"] is False
    assert page2.result["next_snapshot_id"] is None

    full = registry.invoke("workspaces.read", ctx, {"action": "list", "limit": 10})
    assert full.ok and full.result["has_more"] is False
    assert full.result["next_snapshot_id"] is None
