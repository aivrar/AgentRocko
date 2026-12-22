from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.agent_skill_packages import (
    AgentSkillPackageAuthority,
    AgentSkillPackageError,
    SkillPublicationReview,
)
from agent_rocko.benchmarked_learning import BenchmarkedLearningAuthority
from agent_rocko.harness_routing import (
    HarnessPhaseRoute,
    HarnessRoleProfile,
    HarnessRoutingPolicy,
)
from agent_rocko.historical_failure_curriculum import (
    HistoricalFailureCase,
    HistoricalFailureCurriculum,
    HistoricalFailureReplay,
)
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority, LearnedArtifactError
from agent_rocko.policy_evaluation import (
    HeldOutPolicyEvaluator,
    HeldOutPolicyGate,
    PolicyCaseResult,
    PolicyGateReview,
    held_out_case_manifest_sha256,
    policy_result_manifest_sha256,
)


CASES = tuple(f"skill-heldout-{index:02d}" for index in range(20))


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _write_skill(root: Path, *, aliases: bool = False) -> Path:
    package = root / "exact-verification"
    (package / "scripts").mkdir(parents=True)
    (package / "references").mkdir()
    metadata = "metadata: &meta\n  version: '1.0'\ncopy: *meta\n" if aliases else (
        "metadata:\n  author: agent-rocko-test\n  version: '1.0'\n"
    )
    (package / "SKILL.md").write_text(
        "---\n"
        "name: exact-verification\n"
        "description: Run one bounded verification and preserve exact evidence.\n"
        "license: Apache-2.0\n"
        "compatibility: Agent Rocko direct Python; no network required.\n"
        f"{metadata}"
        "allowed-tools: read_file verify_result\n"
        "---\n"
        "Run the supplied check exactly once. Never invent a pass or retry.\n",
        encoding="utf-8",
    )
    (package / "scripts" / "must-not-run.py").write_text(
        "from pathlib import Path\nPath('executed').write_text('bad')\n",
        encoding="utf-8",
    )
    (package / "references" / "FORMAT.md").write_text(
        "Return exact command, exit code, evidence hashes, and limitations.\n",
        encoding="utf-8",
    )
    return package


def _case_results(
    gate_id: str,
    artifact_id: str,
    evaluator_id: str,
    elapsed_us: int,
) -> tuple[PolicyCaseResult, ...]:
    return tuple(
        PolicyCaseResult(
            1,
            gate_id,
            case_id,
            artifact_id,
            evaluator_id,
            True,
            1_000_000,
            elapsed_us,
            0,
            4096,
            (_hash(f"{artifact_id}:{case_id}"),),
            20,
        )
        for case_id in CASES
    )


def test_agent_skill_import_is_inert_content_addressed_and_restartable(tmp_path: Path):
    import_root = tmp_path / "imports"
    package_path = _write_skill(import_root)
    artifacts = LearnedArtifactAuthority(tmp_path / "state")
    authority = AgentSkillPackageAuthority(tmp_path / "state", artifacts)
    package, replay = authority.import_package(
        package_path,
        allowed_root=import_root,
        importer_id="operator.importer",
        imported_at_ns=1,
    )
    assert replay is False
    assert package.skill_name == "exact-verification"
    assert package.requested_tools == ("read_file", "verify_result")
    assert json.loads(package.metadata_json)["version"] == "1.0"
    assert len(package.files) == 3
    assert not (tmp_path / "executed").exists()
    assert authority.resolve_published(package.skill_name) is None

    restarted = AgentSkillPackageAuthority(tmp_path / "state", artifacts)
    assert restarted.load(package.package_id) == package
    observed, replay = restarted.import_package(
        package_path,
        allowed_root=import_root,
        importer_id="another.importer",
        imported_at_ns=2,
    )
    assert replay is True
    assert observed == package

    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/agent-skill-package.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(package.as_dict())


def test_skill_import_rejects_yaml_execution_features_secrets_and_links(tmp_path: Path):
    alias_root = tmp_path / "alias-imports"
    alias_package = _write_skill(alias_root, aliases=True)
    authority = AgentSkillPackageAuthority(
        tmp_path / "state", LearnedArtifactAuthority(tmp_path / "state")
    )
    with pytest.raises(ValueError, match="aliases, anchors, or tags"):
        authority.import_package(
            alias_package,
            allowed_root=alias_root,
            importer_id="operator",
            imported_at_ns=1,
        )

    secret_root = tmp_path / "secret-imports"
    secret_package = _write_skill(secret_root)
    (secret_package / ".env").write_text("TOKEN=secret", encoding="utf-8")
    with pytest.raises(AgentSkillPackageError, match="secret-shaped"):
        authority.import_package(
            secret_package,
            allowed_root=secret_root,
            importer_id="operator",
            imported_at_ns=2,
        )

    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(AgentSkillPackageError, match="outside"):
        authority.import_package(
            outside,
            allowed_root=secret_root,
            importer_id="operator",
            imported_at_ns=3,
        )

    link_root = tmp_path / "link-imports"
    link_package = _write_skill(link_root)
    target = tmp_path / "linked.txt"
    target.write_text("outside", encoding="utf-8")
    link = link_package / "references" / "linked.txt"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this platform")
    with pytest.raises(AgentSkillPackageError, match="link"):
        authority.import_package(
            link_package,
            allowed_root=link_root,
            importer_id="operator",
            imported_at_ns=4,
        )


def test_stored_skill_package_and_publication_records_fail_closed_on_tamper(
    tmp_path: Path,
):
    import_root = tmp_path / "imports"
    package_path = _write_skill(import_root)
    artifacts = LearnedArtifactAuthority(tmp_path / "state")
    authority = AgentSkillPackageAuthority(tmp_path / "state", artifacts)
    package, _ = authority.import_package(
        package_path,
        allowed_root=import_root,
        importer_id="operator",
        imported_at_ns=1,
    )
    stored = Path(package.immutable_root) / "SKILL.md"
    os.chmod(stored, stat.S_IREAD | stat.S_IWRITE)
    stored.write_text("mutated", encoding="utf-8")
    with pytest.raises(AgentSkillPackageError, match="manifest mismatch"):
        authority.load(package.package_id)

    clean_root = tmp_path / "clean"
    clean_imports = clean_root / "imports"
    clean_package_path = _write_skill(clean_imports)
    clean_artifacts = LearnedArtifactAuthority(clean_root / "state")
    clean = AgentSkillPackageAuthority(clean_root / "state", clean_artifacts)
    clean_package, _ = clean.import_package(
        clean_package_path,
        allowed_root=clean_imports,
        importer_id="operator",
        imported_at_ns=1,
    )
    with closing(sqlite3.connect(clean.database_path)) as connection:
        connection.execute(
            "UPDATE skill_packages SET package_json=? WHERE package_id=?",
            (b"{}", clean_package.package_id),
        )
        connection.commit()
    with pytest.raises(AgentSkillPackageError, match="record hash mismatch"):
        clean.load(clean_package.package_id)


@contextmanager
def _legacy_evaluation_without_replays(artifacts, artifact_id):
    """An old hash-consistent evaluation could legitimately contain no replays."""
    with closing(sqlite3.connect(artifacts.database_path)) as connection:
        original = connection.execute(
            "SELECT regression_json,regression_sha256 FROM learned_evaluations WHERE artifact_id=?",
            (artifact_id,)).fetchone()
        raw = b'{"replays":[]}'
        connection.execute("UPDATE learned_evaluations SET regression_json=?,regression_sha256=? WHERE artifact_id=?",
                           (raw, hashlib.sha256(raw).hexdigest(), artifact_id))
        connection.commit()
    try:
        yield
    finally:
        with closing(sqlite3.connect(artifacts.database_path)) as connection:
            connection.execute("UPDATE learned_evaluations SET regression_json=?,regression_sha256=? WHERE artifact_id=?",
                               (*original, artifact_id))
            connection.commit()


def test_h5_qualified_skill_publication_routes_then_disappears_on_rollback(
    tmp_path: Path,
):
    state_root = tmp_path / "state"
    import_root = tmp_path / "imports"
    package_path = _write_skill(import_root)
    artifacts = LearnedArtifactAuthority(state_root)
    curriculum = HistoricalFailureCurriculum(state_root)
    learning = BenchmarkedLearningAuthority(artifacts, curriculum)
    packages = AgentSkillPackageAuthority(state_root, artifacts)
    package, _ = packages.import_package(
        package_path,
        allowed_root=import_root,
        importer_id="operator.importer",
        imported_at_ns=1,
    )
    baseline_id = packages.ensure_absent_baseline(
        package.skill_name,
        proposer_id="system.bootstrap",
        observed_at_ns=2,
    )

    failure_fixture = b'{"historical":"exact-verification"}'
    failure = HistoricalFailureCase(
        1,
        "historical-skill-verification",
        "held_out",
        _hash("failed-skill-trajectory"),
        (_hash("failed-skill-evidence"),),
        _hash("skill-repair-evidence"),
        hashlib.sha256(failure_fixture).hexdigest(),
        3,
    )
    curriculum.admit(failure, failure_fixture)
    artifact_id = packages.propose_for_qualification(
        package.package_id,
        learning,
        proposer_id="skill.proposer",
        version=2,
        created_at_ns=4,
    )
    assert artifacts.resolve("skill", package.skill_name).artifact_id == baseline_id
    premature_review = SkillPublicationReview(
        1,
        package.package_id,
        artifact_id,
        "skill.reviewer",
        True,
        ("worker.repository-analysis",),
        ("repository.read",),
        ("read_file",),
        (_hash("premature-review"),),
        5,
    )
    with pytest.raises(AgentSkillPackageError, match="not active"):
        packages.publish_active(package.package_id, premature_review)

    gate = HeldOutPolicyGate(
        1,
        "skill-publication-gate",
        "skill",
        baseline_id,
        artifact_id,
        "skill.proposer",
        "skill.evaluator",
        "skill.reviewer",
        CASES,
        held_out_case_manifest_sha256(CASES),
        _hash("skill-heldout-fixture"),
        20,
        50_000,
        0,
        100_000,
        0,
        5,
    )
    baseline_results = _case_results(gate.gate_id, baseline_id, gate.evaluator_id, 1000)
    candidate_results = _case_results(gate.gate_id, artifact_id, gate.evaluator_id, 700)
    gate_review = PolicyGateReview(
        1,
        gate.gate_id,
        artifact_id,
        gate.reviewer_id,
        True,
        policy_result_manifest_sha256(baseline_results),
        policy_result_manifest_sha256(candidate_results),
        _hash("skill-gate-review"),
        6,
    )
    outcome = HeldOutPolicyEvaluator.evaluate(
        gate,
        baseline_results,
        candidate_results,
        gate_review,
        completed_at_ns=7,
    )
    curriculum.load_fixture(
        failure.case_id,
        purpose="evaluation",
        consumer_id=gate.evaluator_id,
        observed_at_ns=8,
    )
    curriculum.record_replay(
        HistoricalFailureReplay(
            1,
            "skill-historical-replay",
            failure.case_id,
            artifact_id,
            gate.evaluator_id,
            True,
            (_hash("skill-replay-result"),),
            9,
        )
    )
    learning.qualify_candidate(
        artifact_id,
        gate,
        outcome,
        required_failure_case_ids=(failure.case_id,),
        observed_at_ns=10,
    )
    assignments = ("skill-canary-a", "skill-canary-b", "skill-canary-c")
    artifacts.begin_canary(artifact_id, assignments, observed_at_ns=11)
    for index, assignment in enumerate(assignments):
        artifacts.record_canary_result(
            artifact_id,
            assignment,
            passed=True,
            evidence_sha256=_hash(f"skill-canary-{index}"),
            observed_at_ns=12 + index,
        )
    artifacts.activate(artifact_id, observed_at_ns=20)
    publication_review = SkillPublicationReview(
        1,
        package.package_id,
        artifact_id,
        gate.reviewer_id,
        True,
        ("worker.repository-analysis",),
        ("repository.read",),
        ("read_file", "verify_result"),
        (_hash("publication-review"),),
        21,
    )
    with _legacy_evaluation_without_replays(artifacts, artifact_id):
        with pytest.raises(LearnedArtifactError, match="historical replay evidence"):
            packages.publish_active(package.package_id, publication_review)
    skill, replay = packages.publish_active(package.package_id, publication_review)
    with _legacy_evaluation_without_replays(artifacts, artifact_id):
        for resolve in (
            lambda: packages.resolve_published(package.skill_name),
            lambda: packages.resolve_published_metadata(package.skill_name),
            lambda: packages.search_published("verification", role_id="worker.repository-analysis",
                                             role_authorities=("repository.read",)),
        ):
            with pytest.raises(LearnedArtifactError, match="historical replay evidence"):
                resolve()
    assert replay is False
    assert packages.resolve_published(package.skill_name) == skill
    metadata = packages.resolve_published_metadata(package.skill_name)
    assert metadata is not None
    assert metadata.skill_id == skill.skill_id
    assert metadata.package_manifest_sha256 == package.package_manifest_sha256
    assert metadata.approved_tools == publication_review.approved_tools
    search = packages.search_published(
        "exact verification",
        role_id="worker.repository-analysis",
        role_authorities=("repository.read",),
        limit=4,
    )
    assert search["returned_count"] == search["matched_count"] == 1
    assert search["qualification_filter"] == (
        "active_h5_qualified_publications_only"
    )
    assert search["instructions_included"] is False
    assert search["generic_execution_exposed"] is False
    assert search["entries"][0]["skill_id"] == "exact-verification"
    assert search["entries"][0]["qualification_state"] == "active_h5_qualified"
    assert "Run the supplied check" not in json.dumps(search, sort_keys=True)
    assert packages.search_published(
        "verification",
        role_id="reviewer.independent",
        role_authorities=("repository.read",),
    )["returned_count"] == 0
    assert packages.search_published(
        "verification",
        role_id="worker.repository-analysis",
        role_authorities=(),
    )["returned_count"] == 0

    policy = HarnessRoutingPolicy(
        "test.imported-skill-policy",
        "1.0.0",
        (
            HarnessRoleProfile(
                "worker.repository-analysis",
                "1.0.0",
                "Perform bounded repository verification.",
                ("repository.read",),
                (skill.skill_id,),
            ),
        ),
        (skill,),
        (
            HarnessPhaseRoute(
                "operation.imported-skill.worker",
                "worker.repository-analysis",
                (skill.skill_id,),
            ),
        ),
    )
    assert policy.skill_map[skill.skill_id].instruction_sha256 == skill.instruction_sha256

    restarted = AgentSkillPackageAuthority(state_root, LearnedArtifactAuthority(state_root))
    assert restarted.resolve_published(package.skill_name) == skill
    with closing(sqlite3.connect(restarted.database_path)) as connection:
        row = connection.execute(
            "SELECT skill_json FROM published_skills WHERE package_id=?",
            (package.package_id,),
        ).fetchone()
        original_skill_json = bytes(row[0])
        connection.execute(
            "UPDATE published_skills SET skill_json=? WHERE package_id=?",
            (b"{}", package.package_id),
        )
        connection.commit()
    with pytest.raises(AgentSkillPackageError, match="skill hash mismatch"):
        restarted.resolve_published(package.skill_name)
    with closing(sqlite3.connect(restarted.database_path)) as connection:
        connection.execute(
            "UPDATE published_skills SET skill_json=? WHERE package_id=?",
            (original_skill_json, package.package_id),
        )
        connection.commit()
    restarted.learned_artifacts.rollback(
        artifact_id,
        evidence_sha256=_hash("skill-production-regression"),
        observed_at_ns=22,
    )
    assert restarted.resolve_published(package.skill_name) is None
    Draft202012Validator(
        json.loads(
            (
                Path(__file__).resolve().parents[2]
                / "contracts/product/agent-skill-package.schema.json"
            ).read_text()
        )
    ).validate(publication_review.as_dict())


def test_ensure_absent_baseline_resumes_interrupted_shadow_retry(tmp_path: Path, monkeypatch):
    artifacts = LearnedArtifactAuthority(tmp_path / "state")
    authority = AgentSkillPackageAuthority(tmp_path / "state", artifacts)

    def fail_once(*_args, **_kwargs):
        raise RuntimeError("simulated interruption before bootstrap commit")

    with monkeypatch.context() as patch:
        patch.setattr(artifacts, "bootstrap_active", fail_once)
        with pytest.raises(RuntimeError, match="simulated interruption"):
            authority.ensure_absent_baseline("retry-skill", proposer_id="operator", observed_at_ns=100)

    assert artifacts.state("skill.retry-skill.absent").status == "shadow"
    baseline_id = authority.ensure_absent_baseline(
        "retry-skill", proposer_id="operator", observed_at_ns=200
    )
    assert baseline_id == "skill.retry-skill.absent"
    assert artifacts.resolve("skill", "retry-skill").artifact_id == baseline_id
