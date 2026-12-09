from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.learned_artifact_authority import (
    LearnedArtifactAuthority,
    LearnedArtifactConflict,
    LearnedArtifactError,
)
from agent_rocko.policy_evaluation import (
    HeldOutPolicyEvaluator,
    HeldOutPolicyGate,
    PolicyCaseResult,
    PolicyGateReview,
    held_out_case_manifest_sha256,
    policy_result_manifest_sha256,
)


CASES = tuple(f"held-out-{index:02d}" for index in range(20))


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _results(policy: str, elapsed_us: int) -> tuple[PolicyCaseResult, ...]:
    return tuple(
        PolicyCaseResult(
            1,
            "gate-planner-1",
            case_id,
            policy,
            "eval-independent",
            True,
            900_000,
            elapsed_us,
            100,
            4096,
            (_hash(f"{policy}:{case_id}"),),
            30,
        )
        for case_id in CASES
    )


def _evidence(artifact_type="planner_policy"):
    """The gate and its outcome, evaluated against that same gate so the outcome's frozen gate binding holds."""
    baseline = _results("planner-baseline", 1000)
    candidate = _results("planner-candidate", 700)
    gate = HeldOutPolicyGate(
        1,
        "gate-planner-1",
        artifact_type,
        "planner-baseline",
        "planner-candidate",
        "proposer",
        "eval-independent",
        "review-independent",
        CASES,
        held_out_case_manifest_sha256(CASES),
        _hash("frozen-held-out-fixture"),
        20,
        50_000,
        0,
        100_000,
        100_000,
        20,
    )
    review = PolicyGateReview(
        1,
        gate.gate_id,
        gate.candidate_artifact_id,
        gate.reviewer_id,
        True,
        policy_result_manifest_sha256(baseline),
        policy_result_manifest_sha256(candidate),
        _hash("independent-review"),
        40,
    )
    outcome = HeldOutPolicyEvaluator.evaluate(
        gate, baseline, candidate, review, completed_at_ns=50
    )
    return gate, outcome


def _authority_with_candidates(tmp_path: Path):
    authority = LearnedArtifactAuthority(tmp_path)
    baseline, _ = authority.propose(
        artifact_id="planner-baseline",
        artifact_type="planner_policy",
        scope_id="global",
        version=1,
        content=b'{"strategy":"fifo"}',
        proposer_id="bootstrap",
        provenance_sha256=(_hash("baseline-source"),),
        baseline_artifact_id=None,
        created_at_ns=1,
    )
    authority.bootstrap_active(baseline.candidate.artifact_id, observed_at_ns=2)
    candidate, _ = authority.propose(
        artifact_id="planner-candidate",
        artifact_type="planner_policy",
        scope_id="global",
        version=2,
        content=b'{"strategy":"required_critical_path"}',
        proposer_id="proposer",
        provenance_sha256=(_hash("trajectory"), _hash("repair")),
        baseline_artifact_id=baseline.candidate.artifact_id,
        created_at_ns=3,
    )
    return authority, baseline, candidate


def test_shadow_canary_activation_restart_and_exact_rollback(tmp_path: Path):
    authority, baseline, candidate = _authority_with_candidates(tmp_path)
    assert authority.resolve("planner_policy", "global") == baseline.candidate
    assert candidate.status == "shadow"

    gate, outcome = _evidence()
    qualified = authority.qualify(
        candidate.candidate.artifact_id, gate, outcome, observed_at_ns=60
    )
    assert qualified.status == "qualified"
    snapshot = authority.evaluation_snapshot(candidate.candidate.artifact_id)
    assert snapshot["outcome_sha256"] == outcome.sha256()
    assert snapshot["outcome"]["passed"] is True

    assignments = ("operation-a", "operation-b", "operation-c")
    authority.begin_canary(
        candidate.candidate.artifact_id, assignments, observed_at_ns=70
    )
    assert (
        authority.resolve("planner_policy", "global", assignment_id="ordinary")
        == baseline.candidate
    )
    assert (
        authority.resolve("planner_policy", "global", assignment_id="operation-a")
        == candidate.candidate
    )
    for index, assignment in enumerate(assignments, start=1):
        authority.record_canary_result(
            candidate.candidate.artifact_id,
            assignment,
            passed=True,
            evidence_sha256=_hash(f"canary:{assignment}"),
            observed_at_ns=70 + index,
        )
    authority.activate(candidate.candidate.artifact_id, observed_at_ns=80)

    restarted = LearnedArtifactAuthority(tmp_path)
    assert restarted.resolve("planner_policy", "global") == candidate.candidate
    rolled_back = restarted.rollback(
        candidate.candidate.artifact_id,
        evidence_sha256=_hash("production-regression"),
        observed_at_ns=90,
    )
    assert rolled_back.status == "rolled_back"
    assert restarted.resolve("planner_policy", "global") == baseline.candidate
    transition_statuses = [
        item["to_status"]
        for item in restarted.transition_snapshot(candidate.candidate.artifact_id)
    ]
    assert transition_statuses == [
        "shadow",
        "qualified",
        "canary",
        "active",
        "rolled_back",
    ]

    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/learned-artifact.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(rolled_back.as_dict())


def test_failed_canary_never_becomes_active(tmp_path: Path):
    authority, baseline, candidate = _authority_with_candidates(tmp_path)
    gate, outcome = _evidence()
    authority.qualify(candidate.candidate.artifact_id, gate, outcome, observed_at_ns=60)
    authority.begin_canary(
        candidate.candidate.artifact_id,
        ("operation-a", "operation-b", "operation-c"),
        observed_at_ns=70,
    )
    rejected = authority.record_canary_result(
        candidate.candidate.artifact_id,
        "operation-a",
        passed=False,
        evidence_sha256=_hash("canary-failure"),
        observed_at_ns=71,
    )
    assert rejected.status == "rejected"
    assert authority.resolve("planner_policy", "global") == baseline.candidate
    with pytest.raises(LearnedArtifactError, match="passing canary"):
        authority.activate(candidate.candidate.artifact_id, observed_at_ns=80)


def test_content_path_and_evaluation_tampering_fail_closed(tmp_path: Path):
    authority, _, candidate = _authority_with_candidates(tmp_path)
    gate, outcome = _evidence()
    authority.qualify(candidate.candidate.artifact_id, gate, outcome, observed_at_ns=60)

    with closing(sqlite3.connect(authority.database_path)) as connection:
        row = connection.execute(
            "SELECT candidate_json FROM learned_artifacts WHERE artifact_id=?",
            (candidate.candidate.artifact_id,),
        ).fetchone()
        value = json.loads(bytes(row[0]))
        value["immutable_path"] = str(tmp_path / candidate.candidate.content_sha256)
        connection.execute(
            "UPDATE learned_artifacts SET candidate_json=? WHERE artifact_id=?",
            (
                json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
                candidate.candidate.artifact_id,
            ),
        )
        connection.commit()
    with pytest.raises(LearnedArtifactError, match="escaped"):
        authority.state(candidate.candidate.artifact_id)

    with closing(sqlite3.connect(authority.database_path)) as connection:
        connection.execute(
            "UPDATE learned_evaluations SET outcome_json=? WHERE artifact_id=?",
            (b"{}", candidate.candidate.artifact_id),
        )
        connection.commit()
    with pytest.raises(LearnedArtifactError, match="hash mismatch"):
        authority.evaluation_snapshot(candidate.candidate.artifact_id)


def test_replay_collision_and_content_mutation_are_detected(tmp_path: Path):
    authority, _, candidate = _authority_with_candidates(tmp_path)
    with pytest.raises(LearnedArtifactConflict):
        authority.propose(
            artifact_id=candidate.candidate.artifact_id,
            artifact_type="planner_policy",
            scope_id="global",
            version=2,
            content=b'{"strategy":"different"}',
            proposer_id="proposer",
            provenance_sha256=(_hash("trajectory"),),
            baseline_artifact_id="planner-baseline",
            created_at_ns=3,
        )

    path = Path(candidate.candidate.immutable_path)
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    path.write_bytes(b"corrupt")
    with pytest.raises(LearnedArtifactError, match="hash mismatch"):
        authority.state(candidate.candidate.artifact_id)
