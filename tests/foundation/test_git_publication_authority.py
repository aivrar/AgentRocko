from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent_rocko.git_publication_authority import (
    GitPublicationAuthorityConflict,
    ReviewedGitPublicationAuthority,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.model_provider import ModelRoute
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority


HEAD = "1" * 40


def _vector(cpu=0, ram=0, processes=0, read=0, write=0, receive=0, send=0):
    return ResourceVector(cpu, ram, processes, read, write, {}, receive, send, {})


def _setup(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / ".git" / "refs" / "heads").mkdir(parents=True)
    (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
    (workspace / ".git" / "refs" / "heads" / "main").write_text(
        HEAD + "\n", encoding="ascii"
    )
    remote = tmp_path / "remote.git"
    remote.mkdir()
    (workspace / ".git" / "config").write_text(
        '[core]\n\trepositoryformatversion = 0\n[remote "origin"]\n'
        f"\turl = {remote}\n",
        encoding="utf-8",
    )
    path = workspace / "file.txt"
    path.write_text("base", encoding="utf-8")
    experiments = WorkspaceExperimentAuthority(
        tmp_path / "experiments.sqlite3",
        workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        clock_ns=lambda: 100,
    )
    checkpoint = experiments.capture_checkpoint(["file.txt"], created_by="worker")
    path.write_text("next", encoding="utf-8")
    prepared = experiments.prepare_promotion(
        checkpoint["snapshot_id"], created_by="worker"
    )
    candidate = prepared["candidate"]
    comparison = prepared["comparison"]
    review = experiments.review_promotion(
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
    return authority, candidate, review


def test_publication_plan_requires_approved_candidate_and_independent_review(tmp_path: Path):
    authority, candidate, candidate_review = _setup(tmp_path)
    draft = authority.prepare(
        candidate_id=candidate["snapshot_id"],
        candidate_review_id=candidate_review["review_id"],
        remote="origin",
        commit_subject="Publish exact file",
        commit_body="Reviewed body",
        created_by="capsule/rocko",
    )
    assert draft["files"] == ["file.txt"]
    assert draft["base_head"] == HEAD
    assert draft["branch"] == "main"
    assert draft["publication_performed"] is False
    assert draft["created"] is True

    with pytest.raises(ValueError, match="independent"):
        authority.review(
            draft["draft_id"],
            publication_id="publication-one",
            expected_draft_sha256=draft["draft_sha256"],
            reviewed_by="capsule/rocko",
        )
    plan = authority.review(
        draft["draft_id"],
        publication_id="publication-one",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="operator",
    )
    assert len(plan["publication_sha256"]) == 64
    assert plan["plan"]["publication_id"] == "publication-one"
    assert plan["publication_performed"] is False


def test_reviewed_catalog_and_backend_are_production_composable(tmp_path: Path):
    authority, candidate, candidate_review = _setup(tmp_path)
    draft = authority.prepare(
        candidate_id=candidate["snapshot_id"],
        candidate_review_id=candidate_review["review_id"],
        remote="origin",
        commit_subject="Publish exact file",
        commit_body="",
        created_by="capsule/rocko",
    )
    first = authority.review(
        draft["draft_id"],
        publication_id="publication-one",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="operator",
    )
    second = authority.review(
        draft["draft_id"],
        publication_id="publication-one",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="operator",
    )
    assert first["created"] is True
    assert second["created"] is False
    assert first["publication_sha256"] == second["publication_sha256"]

    catalog = authority.catalog()
    assert catalog["plan_count"] == 1
    assert catalog["plans"][0]["publication_id"] == "publication-one"
    assert catalog["generic_shell_available"] is False
    assert authority.integrity_check()["status"] == "ok"

    git = shutil.which("git")
    if git is None:
        pytest.skip("Git executable is unavailable")
    broker = GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(
            total=_vector(
                cpu=4000,
                ram=4 * 1024**3,
                processes=16,
                read=64 * 1024**2,
                write=64 * 1024**2,
                receive=64 * 1024**2,
                send=64 * 1024**2,
            ),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        ),
    )
    backend = authority.backend_catalog(
        ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs"), git
    )
    assert backend is not None
    assert [item.definition.tool_id for item in backend.bindings] == [
        "publication.commit_reviewed",
        "publication.push_reviewed",
        "publication.verify_reviewed",
    ]
    routing = default_harness_routing_policy().bind(
        "chat",
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "model"),
        core_system_prompt="core",
    )
    manifest = default_mediated_tool_registry(
        backend_tool_catalog=backend,
        include_model_discovery=True,
    ).manifest(routing)
    assert {
        item["tool_id"] for item in manifest["tools"] if item["category"] == "publication"
    } == {
        "publication.commit_reviewed",
        "publication.push_reviewed",
        "publication.verify_reviewed",
    }
    assert all(
        item["approval_required"] is True
        for item in manifest["tools"]
        if item["category"] == "publication"
    )


def test_publication_review_conflicts_and_deleted_paths_fail_closed(tmp_path: Path):
    authority, candidate, candidate_review = _setup(tmp_path)
    draft = authority.prepare(
        candidate_id=candidate["snapshot_id"],
        candidate_review_id=candidate_review["review_id"],
        remote="origin",
        commit_subject="Publish exact file",
        commit_body="",
        created_by="author",
    )
    authority.review(
        draft["draft_id"],
        publication_id="publication-one",
        expected_draft_sha256=draft["draft_sha256"],
        reviewed_by="reviewer",
    )
    with pytest.raises(GitPublicationAuthorityConflict, match="another reviewed plan"):
        authority.review(
            draft["draft_id"],
            publication_id="publication-two",
            expected_draft_sha256=draft["draft_sha256"],
            reviewed_by="reviewer-two",
        )
