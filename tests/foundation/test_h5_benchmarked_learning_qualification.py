from __future__ import annotations

import hashlib
import json
from pathlib import Path

from agent_rocko.benchmarked_learning import BenchmarkedLearningAuthority
from agent_rocko.historical_failure_curriculum import (
    HistoricalFailureCase,
    HistoricalFailureCurriculum,
    HistoricalFailureReplay,
)
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority
from agent_rocko.learning_trajectory import (
    LearningTrajectoryNormalizer,
    LearningTrajectoryStep,
    LearningTrajectoryStore,
)
from agent_rocko.offline_policy_simulator import (
    OfflinePlannerPolicy,
    OfflinePlannerSimulator,
    OfflinePlanningCase,
    OfflinePlanningFixture,
)
from agent_rocko.policy_evaluation import (
    HeldOutPolicyEvaluator,
    HeldOutPolicyGate,
    PolicyGateReview,
    held_out_case_manifest_sha256,
    policy_result_manifest_sha256,
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def test_h5_benchmarked_shadow_canary_promotion_and_rollback(tmp_path: Path):
    repository_root = Path(__file__).resolve().parents[2]
    fixture = OfflinePlanningFixture.from_content(
        (
            repository_root
            / "config/product/offline-planner-heldout-v1.json"
        ).read_bytes()
    )
    assert fixture.split == "held_out"
    assert len(fixture.cases) == 20

    baseline_policy_content = b'{"strategy":"fifo"}'
    candidate_policy_content = b'{"strategy":"required_critical_path"}'
    baseline_policy = OfflinePlannerPolicy.from_content(
        "planner-baseline", baseline_policy_content
    )
    candidate_policy = OfflinePlannerPolicy.from_content(
        "planner-candidate", candidate_policy_content
    )

    artifacts = LearnedArtifactAuthority(tmp_path)
    curriculum = HistoricalFailureCurriculum(tmp_path)
    learning = BenchmarkedLearningAuthority(artifacts, curriculum)
    baseline_record, _ = artifacts.propose(
        artifact_id=baseline_policy.artifact_id,
        artifact_type="planner_policy",
        scope_id="global",
        version=1,
        content=baseline_policy_content,
        proposer_id="bootstrap",
        provenance_sha256=(_hash("baseline-source"),),
        baseline_artifact_id=None,
        created_at_ns=1,
    )
    artifacts.bootstrap_active(baseline_record.candidate.artifact_id, observed_at_ns=2)

    historical_case_ids = []
    for index, planning_case in enumerate(fixture.cases[:3]):
        replay_fixture = _canonical(planning_case.as_dict())
        historical_case = HistoricalFailureCase(
            1,
            f"historical-{index}",
            "held_out",
            _hash(f"failed-trajectory-{index}"),
            (_hash(f"failure-evidence-{index}"),),
            _hash(f"repair-evidence-{index}"),
            hashlib.sha256(replay_fixture).hexdigest(),
            10 + index,
        )
        curriculum.admit(historical_case, replay_fixture)
        historical_case_ids.append(historical_case.case_id)

    candidate_record, _ = learning.propose_candidate(
        artifact_id=candidate_policy.artifact_id,
        artifact_type="planner_policy",
        scope_id="global",
        version=2,
        content=candidate_policy_content,
        proposer_id="proposer",
        provenance_sha256=(_hash("development-trajectory"),),
        baseline_artifact_id=baseline_policy.artifact_id,
        created_at_ns=20,
    )
    assert candidate_record.status == "shadow"
    assert artifacts.resolve("planner_policy", "global") == baseline_record.candidate

    gate = HeldOutPolicyGate(
        1,
        "offline-planner-gate-v1",
        "planner_policy",
        baseline_policy.artifact_id,
        candidate_policy.artifact_id,
        "proposer",
        "independent-evaluator",
        "independent-reviewer",
        tuple(item.case_id for item in fixture.cases),
        held_out_case_manifest_sha256(
            tuple(item.case_id for item in fixture.cases)
        ),
        fixture.sha256(),
        20,
        50_000,
        0,
        100_000,
        0,
        30,
    )
    baseline_results = tuple(
        OfflinePlannerSimulator.evaluate_case(
            gate_id=gate.gate_id,
            evaluator_id=gate.evaluator_id,
            case=case,
            policy=baseline_policy,
            observed_at_ns=40 + index,
        )
        for index, case in enumerate(fixture.cases)
    )
    candidate_results = tuple(
        OfflinePlannerSimulator.evaluate_case(
            gate_id=gate.gate_id,
            evaluator_id=gate.evaluator_id,
            case=case,
            policy=candidate_policy,
            observed_at_ns=70 + index,
        )
        for index, case in enumerate(fixture.cases)
    )
    review = PolicyGateReview(
        1,
        gate.gate_id,
        candidate_policy.artifact_id,
        gate.reviewer_id,
        True,
        policy_result_manifest_sha256(baseline_results),
        policy_result_manifest_sha256(candidate_results),
        _hash("independent-review-report"),
        100,
    )
    outcome = HeldOutPolicyEvaluator.evaluate(
        gate,
        baseline_results,
        candidate_results,
        review,
        completed_at_ns=101,
    )
    assert outcome.passed is True
    assert (outcome.wins, outcome.losses, outcome.ties) == (20, 0, 0)
    assert outcome.acceptance_regressions == 0
    assert outcome.quality_regressions == 0

    trajectory_step = LearningTrajectoryStep(
        1,
        "simulate-candidate",
        1,
        "planner.simulate",
        hashlib.sha256(candidate_policy_content).hexdigest(),
        "completed",
        candidate_results[0].evidence_sha256,
        candidate_results[0].elapsed_us,
        0,
        candidate_results[0].peak_memory_bytes,
        0,
        0,
        0,
        False,
        0,
    )
    trajectory = LearningTrajectoryNormalizer.normalize(
        trajectory_id="trajectory-heldout-planner-candidate",
        fixture_id=fixture.fixture_id,
        split="held_out",
        workload_kind="offline_planner",
        session_id="qualification-session",
        operation_id="qualification-operation",
        capsule_id="independent-evaluator",
        build_id="h5-build",
        policy_artifact_id=candidate_policy.artifact_id,
        policy_revision=2,
        source_event_sha256=(_hash("qualification-start"),),
        artifact_sha256=(candidate_record.candidate.content_sha256,),
        steps=(trajectory_step,),
        outcome="completed",
        accepted=True,
        quality_micros=candidate_results[0].quality_micros,
        elapsed_us=candidate_results[0].elapsed_us,
        user_acceptance="not_observed",
        reviewer_ids=(gate.reviewer_id,),
        started_at_ns=102,
        completed_at_ns=103,
    )
    trajectory_store = LearningTrajectoryStore(
        tmp_path / "learning" / "trajectories.sqlite3"
    )
    trajectory_store.record(trajectory)
    assert trajectory_store.integrity_check() == {"trajectory_count": 1}

    for index, case_id in enumerate(historical_case_ids):
        historical_case, replay_content = curriculum.load_fixture(
            case_id,
            purpose="evaluation",
            consumer_id=gate.evaluator_id,
            observed_at_ns=110 + index,
        )
        replay_case = OfflinePlanningCase.from_dict(json.loads(replay_content))
        replay_result = OfflinePlannerSimulator.evaluate_case(
            gate_id=gate.gate_id,
            evaluator_id=gate.evaluator_id,
            case=replay_case,
            policy=candidate_policy,
            observed_at_ns=120 + index,
        )
        curriculum.record_replay(
            HistoricalFailureReplay(
                1,
                f"historical-replay-{index}",
                historical_case.case_id,
                candidate_policy.artifact_id,
                gate.evaluator_id,
                replay_result.accepted,
                replay_result.evidence_sha256,
                130 + index,
            )
        )

    receipt = learning.qualify_candidate(
        candidate_policy.artifact_id,
        gate,
        outcome,
        required_failure_case_ids=historical_case_ids,
        observed_at_ns=140,
    )
    assert receipt.artifact.status == "qualified"
    evaluation = artifacts.evaluation_snapshot(candidate_policy.artifact_id)
    assert len(evaluation["regression"]["replays"]) == 3
    assert evaluation["outcome"]["passed"] is True

    canary_assignments = ("canary-operation-a", "canary-operation-b", "canary-operation-c")
    artifacts.begin_canary(
        candidate_policy.artifact_id,
        canary_assignments,
        observed_at_ns=150,
    )
    assert (
        artifacts.resolve(
            "planner_policy", "global", assignment_id="ordinary-operation"
        )
        == baseline_record.candidate
    )
    assert (
        artifacts.resolve(
            "planner_policy", "global", assignment_id=canary_assignments[0]
        )
        == candidate_record.candidate
    )
    for index, assignment_id in enumerate(canary_assignments):
        artifacts.record_canary_result(
            candidate_policy.artifact_id,
            assignment_id,
            passed=True,
            evidence_sha256=_hash(f"canary-pass-{index}"),
            observed_at_ns=160 + index,
        )
    artifacts.activate(candidate_policy.artifact_id, observed_at_ns=170)

    restarted = LearnedArtifactAuthority(tmp_path)
    assert restarted.resolve("planner_policy", "global") == candidate_record.candidate
    restarted.rollback(
        candidate_policy.artifact_id,
        evidence_sha256=_hash("forced-production-regression"),
        observed_at_ns=180,
    )
    assert restarted.resolve("planner_policy", "global") == baseline_record.candidate
