from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.mediated_git_publication import (
    MEDIATED_GIT_PUBLICATION_BACKEND_VERSION,
    MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
    MediatedGitPublicationError,
    MediatedGitPublicationRunner,
    ReviewedGitPublication,
    ReviewedGitPublicationCatalog,
)
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)


ROOT = Path(__file__).resolve().parents[2]


def _git(repository: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _vector(*, network: int = 1000) -> ResourceVector:
    return ResourceVector(
        1000,
        64 * 1024 * 1024,
        8,
        1024,
        1024,
        {},
        network,
        network,
    )


def _validator(name: str) -> Draft202012Validator:
    resources = {}
    schemas = {}
    for path in (ROOT / "contracts" / "product").glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        resource = Resource.from_contents(schema, default_specification=DRAFT202012)
        resources[path.name] = resource
        resources[schema["$id"]] = resource
        schemas[path.name] = schema
    return Draft202012Validator(
        schemas[name],
        registry=Registry().with_resources(resources.items()),
    )


@pytest.fixture()
def publication(tmp_path: Path):
    git_executable = shutil.which("git")
    if git_executable is None:
        pytest.skip("Git is unavailable")
    repository = tmp_path / "repository"
    remote = tmp_path / "remote.git"
    repository.mkdir()
    subprocess.run(
        [git_executable, "init", "--bare", str(remote)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [git_executable, "init", "-b", "main", str(repository)],
        check=True,
        capture_output=True,
    )
    _git(repository, "config", "user.name", "Agent Rocko Test")
    _git(repository, "config", "user.email", "rocko@example.invalid")
    (repository / "first.txt").write_text("before\n", encoding="utf-8")
    (repository / "second.txt").write_text("before two\n", encoding="utf-8")
    (repository / "unrelated.txt").write_text("leave me alone\n", encoding="utf-8")
    _git(repository, "add", "--", "first.txt", "second.txt", "unrelated.txt")
    _git(repository, "commit", "-m", "base")
    base_head = _git(repository, "rev-parse", "HEAD").casefold()
    _git(repository, "switch", "-c", "release/reviewed")
    _git(repository, "remote", "add", "origin", str(remote))
    (repository / "first.txt").write_text("reviewed first\n", encoding="utf-8")
    (repository / "second.txt").write_text("reviewed second\n", encoding="utf-8")
    files = ("first.txt", "second.txt")
    hashes = {
        path: hashlib.sha256((repository / path).read_bytes()).hexdigest()
        for path in files
    }
    plan = ReviewedGitPublication(
        MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
        "publication-test-1",
        "1.0.0",
        str(repository),
        base_head,
        "release/reviewed",
        "origin",
        str(remote),
        files,
        hashes,
        "Publish reviewed files",
        "Exact operator-reviewed publication.",
        _vector(),
        10,
    )
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "broker.sqlite3",
        ResourceBudget(_vector(network=10_000), zero, zero),
    )
    now_ns = time.time_ns()
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-publication-1",
        "operation-publication-1",
        "workload-publication-1",
        "tool",
        "capsule-publication-1",
        AdmissionClass("batch"),
        _vector(),
        now_ns,
        300 * 1_000_000_000,
        100,
        True,
    )
    outcome = broker.admit(request, now_ns=now_ns)
    assert outcome.receipt is not None
    receipt = outcome.receipt
    native = ResourceGovernedNativeProcessRunner(broker, tmp_path / "native-logs")
    runner = MediatedGitPublicationRunner(
        native,
        ReviewedGitPublicationCatalog((plan,)),
        git_executable,
    )

    def context(invocation: str) -> MediatedToolContext:
        return MediatedToolContext(
            repository,
            request.operation_id,
            request.workload_id,
            invocation,
            receipt.lease_id,
            receipt.fencing_token,
            now_ns + 1,
        )

    return runner, plan, repository, remote, broker, receipt, context


def _arguments(plan: ReviewedGitPublication) -> dict[str, str]:
    return {
        "publication_id": plan.publication_id,
        "expected_publication_sha256": plan.sha256,
    }


def test_git_publication_catalog_and_backend_bindings_are_exact_and_valid(publication):
    runner, plan, _repository, _remote, _broker, _receipt, _context = publication
    validator = _validator("mediated-git-publication.schema.json")
    validator.validate(plan.as_dict())
    validator.validate(runner.catalog.as_dict())
    bindings = runner.backend_bindings()
    backend_validator = _validator("mediated-backend-tool-binding.schema.json")
    for binding in bindings:
        backend_validator.validate(binding.as_dict())
        assert binding.definition.implementation_sha256 == runner.configuration_sha256
    registry = default_mediated_tool_registry(
        backend_tool_catalog=MediatedBackendToolCatalog(bindings)
    )
    assert [binding.definition.tool_id for binding in bindings] == [
        "publication.commit_reviewed",
        "publication.push_reviewed",
        "publication.verify_reviewed",
    ]
    assert registry.resolve(
        "publication.push_reviewed", MEDIATED_GIT_PUBLICATION_BACKEND_VERSION
    ).definition.approval_required


def test_git_publication_commits_pushes_verifies_and_leaves_no_processes(publication):
    runner, plan, repository, remote, broker, receipt, context = publication
    arguments = _arguments(plan)

    committed = runner.execute("commit", context("invocation-commit"), arguments)
    reused = runner.execute("commit", context("invocation-commit-reuse"), arguments)
    pushed = runner.execute("push", context("invocation-push"), arguments)
    verified = runner.execute("verify", context("invocation-verify"), arguments)

    assert committed["action"] == "commit"
    assert committed["reused"] is False
    assert reused["reused"] is True
    assert pushed["commit_sha"] == committed["commit_sha"]
    assert verified["commit_sha"] == committed["commit_sha"]
    assert (
        _git(remote, "rev-parse", "refs/heads/release/reviewed").casefold()
        == committed["commit_sha"]
    )
    assert _git(repository, "status", "--porcelain", "--", *plan.files) == ""
    assert (repository / "unrelated.txt").read_text() == "leave me alone\n"
    assert all(
        result["generic_shell_used"] is False
        for result in (committed, pushed, verified)
    )
    for result in (committed, pushed, verified):
        _validator("mediated-git-publication.schema.json").validate(result)
    assert broker.process_bindings(active_only=True) == ()
    assert all(binding.status == "stopped" for binding in broker.process_bindings())
    assert broker.lease_view(receipt.lease_id).status == "active"


def test_git_publication_rejects_hash_drift_and_wrong_workspace_before_process(
    publication,
):
    runner, plan, repository, _remote, broker, _receipt, context = publication
    with pytest.raises(MediatedGitPublicationError, match="hash differs"):
        runner.execute(
            "commit",
            context("invocation-wrong-hash"),
            {
                "publication_id": plan.publication_id,
                "expected_publication_sha256": "0" * 64,
            },
        )
    with pytest.raises(MediatedGitPublicationError, match="assigned workspace"):
        runner.execute(
            "commit",
            replace(
                context("invocation-wrong-workspace"), workspace_root=repository.parent
            ),
            _arguments(plan),
        )
    assert broker.process_bindings() == ()


def test_git_publication_rejects_changed_reviewed_file_before_git(publication):
    runner, plan, repository, _remote, broker, _receipt, context = publication
    (repository / "first.txt").write_text("unreviewed drift\n", encoding="utf-8")
    with pytest.raises(MediatedGitPublicationError, match="file changed"):
        runner.execute("commit", context("invocation-file-drift"), _arguments(plan))
    assert broker.process_bindings() == ()


def test_git_publication_rejects_unrelated_staged_path(publication):
    runner, plan, repository, _remote, broker, _receipt, context = publication
    (repository / "unrelated.txt").write_text("dirty unrelated\n", encoding="utf-8")
    _git(repository, "add", "--", "unrelated.txt")
    with pytest.raises(MediatedGitPublicationError, match="staged paths"):
        runner.execute("commit", context("invocation-staged"), _arguments(plan))
    assert _git(repository, "diff", "--cached", "--name-only") == "unrelated.txt"
    assert broker.process_bindings(active_only=True) == ()


def test_git_publication_rejects_content_filters_before_staging(publication):
    runner, plan, repository, _remote, broker, _receipt, context = publication
    (repository / ".gitattributes").write_text(
        "first.txt filter=unreviewed\n", encoding="utf-8"
    )
    with pytest.raises(MediatedGitPublicationError, match="content filters"):
        runner.execute("commit", context("invocation-filter"), _arguments(plan))
    assert _git(repository, "diff", "--cached", "--name-only") == ""
    assert broker.process_bindings(active_only=True) == ()


def test_git_publication_cleans_exact_index_paths_after_staging_failure(
    publication, monkeypatch
):
    runner, plan, repository, _remote, broker, _receipt, context = publication
    original_git = runner._git

    def fail_after_staging(*args, **kwargs):
        step = args[4]
        if step == "commit-diff-check":
            raise MediatedGitPublicationError("forced post-staging failure")
        return original_git(*args, **kwargs)

    monkeypatch.setattr(runner, "_git", fail_after_staging)
    with pytest.raises(MediatedGitPublicationError, match="forced post-staging"):
        runner.execute("commit", context("invocation-cleanup"), _arguments(plan))
    assert _git(repository, "diff", "--cached", "--name-only") == ""
    assert broker.process_bindings(active_only=True) == ()


def test_git_publication_serializes_exact_repository_across_runner_instances(
    publication,
):
    runner, plan, repository, _remote, _broker, _receipt, context = publication
    second_runner = MediatedGitPublicationRunner(
        runner.native_runner,
        runner.catalog,
        runner.git_path,
    )
    first_entered = threading.Event()
    release_first = threading.Event()
    second_entered = threading.Event()
    failures: list[BaseException] = []

    def first_transaction() -> None:
        try:
            with runner._repository_transaction(
                repository,
                context("invocation-lock-first"),
                plan,
            ):
                first_entered.set()
                if not release_first.wait(timeout=5):
                    raise AssertionError("repository lock test release timed out")
        except BaseException as error:
            failures.append(error)

    def second_transaction() -> None:
        try:
            with second_runner._repository_transaction(
                repository,
                context("invocation-lock-second"),
                plan,
            ):
                second_entered.set()
        except BaseException as error:
            failures.append(error)

    first = threading.Thread(target=first_transaction)
    second = threading.Thread(target=second_transaction)
    first.start()
    try:
        assert first_entered.wait(timeout=5)
        second.start()
        assert not second_entered.wait(timeout=0.1)
    finally:
        release_first.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert not first.is_alive() and not second.is_alive()
    assert failures == []
    assert second_entered.is_set()


def test_git_publication_push_requires_durable_commit_receipt_before_dispatch(
    publication, monkeypatch
):
    runner, plan, _repository, _remote, broker, _receipt, context = publication
    dispatched = False

    def forbidden_dispatch(*_args, **_kwargs):
        nonlocal dispatched
        dispatched = True
        raise AssertionError("push dispatch must not run without a commit receipt")

    monkeypatch.setattr(runner, "_push_or_verify", forbidden_dispatch)
    with pytest.raises(MediatedGitPublicationError, match="durable reviewed commit receipt"):
        runner.execute("push", context("invocation-push-without-commit"), _arguments(plan))

    assert dispatched is False
    assert broker.process_bindings() == ()


def test_git_publication_commit_receipt_is_exact_durable_and_allows_push_dispatch(
    publication, monkeypatch
):
    runner, plan, repository, _remote, _broker, _receipt, context = publication
    committed = runner.execute(
        "commit",
        context("invocation-durable-commit"),
        _arguments(plan),
    )
    receipt_path = (
        repository
        / ".git"
        / "agent-rocko-mediated-publication"
        / "commit-receipt.json"
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

    assert receipt["receipt_kind"] == "reviewed_git_commit"
    assert receipt["operation_id"] == context("receipt-check").operation_id
    assert receipt["workload_id"] == context("receipt-check").workload_id
    assert receipt["publication_sha256"] == plan.sha256
    assert receipt["commit_sha"] == committed["commit_sha"]

    calls = []

    def reviewed_push(
        action,
        _context,
        _resource_receipt,
        _repository,
        selected_plan,
        _evidence,
        *,
        required_commit_sha=None,
    ):
        calls.append((action, required_commit_sha))
        return required_commit_sha, selected_plan.remote_url

    monkeypatch.setattr(runner, "_push_or_verify", reviewed_push)
    receipt_path.write_text(
        json.dumps({**receipt, "receipt_sha256": "0" * 64}),
        encoding="utf-8",
    )
    with pytest.raises(MediatedGitPublicationError, match="differs from this publication"):
        runner.execute(
            "push",
            context("invocation-tampered-receipt"),
            _arguments(plan),
        )
    assert calls == []
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    pushed = runner.execute(
        "push",
        context("invocation-reviewed-push"),
        _arguments(plan),
    )

    assert calls == [("push", committed["commit_sha"])]
    assert pushed["commit_sha"] == committed["commit_sha"]


def test_git_publication_plan_rejects_credentials_paths_and_force_shape(publication):
    _runner, plan, _repository, _remote, _broker, _receipt, _context = publication
    with pytest.raises(ValueError, match="embed credentials"):
        replace(plan, remote_url="https://token@example.test/owner/repo.git")
    with pytest.raises(ValueError, match="repository-relative"):
        replace(plan, files=("../escape.txt",), file_sha256={"../escape.txt": "a" * 64})
    with pytest.raises(ValueError, match="branch"):
        replace(plan, branch="bad..branch")
