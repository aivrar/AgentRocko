from __future__ import annotations

from pathlib import Path

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.git_publication_application_services import (
    build_git_publication_application_service_bindings,
)
from agent_rocko.git_publication_authority import ReviewedGitPublicationAuthority
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority


def _context(principal_id: str, scopes: tuple[str, ...]) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id="request-one",
        principal=ApplicationPrincipal(principal_id, "internal", scopes, True, False),
    )


def test_publication_services_prepare_review_and_project_without_execution(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / ".git" / "refs" / "heads").mkdir(parents=True)
    (workspace / ".git" / "HEAD").write_text(
        "ref: refs/heads/main\n", encoding="ascii"
    )
    (workspace / ".git" / "refs" / "heads" / "main").write_text(
        "1" * 40 + "\n", encoding="ascii"
    )
    remote = tmp_path / "remote.git"
    remote.mkdir()
    (workspace / ".git" / "config").write_text(
        f'[remote "origin"]\n\turl = {remote}\n', encoding="utf-8"
    )
    target = workspace / "file.txt"
    target.write_text("base", encoding="utf-8")
    experiments = WorkspaceExperimentAuthority(
        tmp_path / "experiments.sqlite3",
        workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        clock_ns=lambda: 100,
    )
    checkpoint = experiments.capture_checkpoint(["file.txt"], created_by="worker")
    target.write_text("next", encoding="utf-8")
    prepared_candidate = experiments.prepare_promotion(
        checkpoint["snapshot_id"], created_by="worker"
    )
    candidate = prepared_candidate["candidate"]
    comparison = prepared_candidate["comparison"]
    candidate_review = experiments.review_promotion(
        candidate["snapshot_id"],
        expected_candidate_sha256=candidate["snapshot_sha256"],
        expected_comparison_sha256=comparison["comparison_sha256"],
        review_id="candidate-review",
        reviewer_id="candidate-reviewer",
        decision="approved",
        reason="candidate approved",
    )
    authority = ReviewedGitPublicationAuthority(
        tmp_path / "publications.sqlite3",
        repository_root=workspace,
        workspace_experiments=experiments,
        clock_ns=lambda: 200,
    )
    registry = build_application_service_registry(
        build_git_publication_application_service_bindings(authority)
    )
    author = _context(
        "capsule/rocko", ("publications:read", "publications:manage")
    )
    reviewer = _context(
        "operator", ("publications:read", "publications:manage")
    )
    draft_result = registry.invoke(
        "publications.manage",
        author,
        {
            "action": "prepare",
            "candidate_id": candidate["snapshot_id"],
            "candidate_review_id": candidate_review["review_id"],
            "remote": "origin",
            "commit_subject": "Publish exact file",
            "commit_body": "",
        },
    )
    assert draft_result.ok
    draft = draft_result.result
    plan_result = registry.invoke(
        "publications.manage",
        reviewer,
        {
            "action": "review",
            "draft_id": draft["draft_id"],
            "publication_id": "publication-one",
            "expected_draft_sha256": draft["draft_sha256"],
        },
    )
    assert plan_result.ok
    assert plan_result.result["publication_performed"] is False
    catalog = registry.invoke(
        "publications.read", reviewer, {"action": "catalog"}
    )
    assert catalog.ok and catalog.result["plan_count"] == 1
    assert catalog.result["generic_shell_available"] is False

    denied = registry.invoke(
        "publications.manage",
        _context("reader", ("publications:read",)),
        {
            "action": "review",
            "draft_id": draft["draft_id"],
            "publication_id": "publication-two",
            "expected_draft_sha256": draft["draft_sha256"],
        },
    )
    assert denied.status == 403
