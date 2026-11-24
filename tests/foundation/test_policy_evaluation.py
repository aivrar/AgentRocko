from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.policy_evaluation import (
    HeldOutPolicyEvaluator,
    HeldOutPolicyGate,
    PolicyCaseResult,
    PolicyEvaluationError,
    PolicyGateReview,
    held_out_case_manifest_sha256,
    policy_result_manifest_sha256,
)


CASES = tuple(f"held-out-{index:02d}" for index in range(20))


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _gate(**changes) -> HeldOutPolicyGate:
    values = {
        "schema_version": 1,
        "gate_id": "gate-1",
        "artifact_type": "planner_policy",
        "baseline_artifact_id": "policy-baseline",
        "candidate_artifact_id": "policy-candidate",
        "proposer_id": "proposer",
        "evaluator_id": "evaluator",
        "reviewer_id": "reviewer",
        "case_ids": CASES,
        "case_manifest_sha256": held_out_case_manifest_sha256(CASES),
        "held_out_fixture_sha256": _hash("frozen-fixture"),
        "minimum_non_tied_pairs": 20,
        "alpha_millionths": 50_000,
        "quality_regression_tolerance_micros": 0,
        "minimum_speed_improvement_millionths": 100_000,
        "minimum_cost_improvement_millionths": 100_000,
        "created_at_ns": 1,
    }
    values.update(changes)
    return HeldOutPolicyGate(**values)


def _results(policy: str, *, elapsed: int, quality: int = 900_000, cost: int = 100):
    return tuple(
        PolicyCaseResult(
            1,
            "gate-1",
            case_id,
            policy,
            "evaluator",
            True,
            quality,
            elapsed,
            cost,
            4096,
            (_hash(f"{policy}-{case_id}"),),
            2,
        )
        for case_id in CASES
    )


def _review(
    *,
    approved: bool = True,
    candidate_elapsed: int = 800,
    candidate_results=None,
) -> PolicyGateReview:
    if candidate_results is None:
        candidate_results = _results("policy-candidate", elapsed=candidate_elapsed)
    return PolicyGateReview(
        1,
        "gate-1",
        "policy-candidate",
        "reviewer",
        approved,
        policy_result_manifest_sha256(_results("policy-baseline", elapsed=1000)),
        policy_result_manifest_sha256(candidate_results),
        _hash("review"),
        3,
    )


def test_paired_sign_gate_accepts_quality_equal_credible_speed_benefit():
    gate = _gate()
    outcome = HeldOutPolicyEvaluator.evaluate(
        gate,
        _results("policy-baseline", elapsed=1000),
        _results("policy-candidate", elapsed=800),
        _review(),
        completed_at_ns=4,
    )

    assert outcome.passed is True
    assert outcome.reason == "held_out_gate_passed"
    assert (outcome.wins, outcome.losses, outcome.ties) == (20, 0, 0)
    assert outcome.one_sided_sign_p_millionths == 1
    assert len(outcome.case_evidence_sha256) == 2

    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/policy-evaluation.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    for value in (gate.as_dict(), _results("policy-baseline", elapsed=1000)[0].as_dict(), _review().as_dict(), outcome.as_dict()):
        validator.validate(value)


def test_one_quality_regression_blocks_faster_candidate():
    baseline = _results("policy-baseline", elapsed=1000)
    candidate = list(_results("policy-candidate", elapsed=500))
    candidate[0] = PolicyCaseResult(
        **{**candidate[0].__dict__, "quality_micros": 899_999}
    )
    outcome = HeldOutPolicyEvaluator.evaluate(
        _gate(), baseline, candidate, _review(candidate_results=candidate), completed_at_ns=4
    )
    assert outcome.passed is False
    assert outcome.reason == "quality_regression"
    assert outcome.quality_regressions == 1


def test_rejected_review_and_insufficient_pairs_fail_closed():
    baseline = _results("policy-baseline", elapsed=1000)
    candidate = _results("policy-candidate", elapsed=800)
    rejected = HeldOutPolicyEvaluator.evaluate(
        _gate(), baseline, candidate, _review(approved=False), completed_at_ns=4
    )
    assert rejected.reason == "independent_review_rejected"

    tied = HeldOutPolicyEvaluator.evaluate(
        _gate(),
        baseline,
        _results("policy-candidate", elapsed=1000),
        _review(candidate_elapsed=1000),
        completed_at_ns=4,
    )
    assert tied.reason == "insufficient_non_tied_pairs"


def test_frozen_case_and_independent_identity_constraints_are_exact():
    with pytest.raises(ValueError, match="independent"):
        _gate(reviewer_id="proposer")
    with pytest.raises(ValueError, match="manifest hash"):
        _gate(case_manifest_sha256="0" * 64)

    with pytest.raises(PolicyEvaluationError, match="frozen case set"):
        HeldOutPolicyEvaluator.evaluate(
            _gate(),
            _results("policy-baseline", elapsed=1000)[:-1],
            _results("policy-candidate", elapsed=800),
            _review(),
            completed_at_ns=4,
        )


def test_faster_failure_is_not_counted_as_a_policy_win():
    baseline = list(_results("policy-baseline", elapsed=1000))
    candidate = list(_results("policy-candidate", elapsed=1))
    for index in range(len(CASES)):
        baseline[index] = PolicyCaseResult(
            **{**baseline[index].__dict__, "accepted": False, "quality_micros": 0}
        )
        candidate[index] = PolicyCaseResult(
            **{**candidate[index].__dict__, "accepted": False, "quality_micros": 0}
        )
    review = PolicyGateReview(
        1,
        "gate-1",
        "policy-candidate",
        "reviewer",
        True,
        policy_result_manifest_sha256(baseline),
        policy_result_manifest_sha256(candidate),
        _hash("review-failures"),
        3,
    )
    outcome = HeldOutPolicyEvaluator.evaluate(
        _gate(), baseline, candidate, review, completed_at_ns=4
    )
    assert (outcome.wins, outcome.losses, outcome.ties) == (0, 0, 20)
    assert outcome.reason == "insufficient_non_tied_pairs"


@pytest.mark.parametrize(
    "speed_floor,cost_floor,elapsed,cost,counts,reason",
    [
        (0, 100_000, 1000, 100, (0, 0, 20), "insufficient_non_tied_pairs"),
        (0, 100_000, 1200, 100, (0, 0, 20), "insufficient_non_tied_pairs"),
        (0, 100_000, 1000, 120, (0, 20, 0), "candidate_not_better"),
        (0, 100_000, 800, 100, (0, 0, 20), "insufficient_non_tied_pairs"),
        (0, 100_000, 1000, 95, (0, 0, 20), "insufficient_non_tied_pairs"),
        (0, 100_000, 1000, 90, (20, 0, 0), "held_out_gate_passed"),
        (100_000, 0, 1000, 100, (0, 0, 20), "insufficient_non_tied_pairs"),
        (100_000, 0, 1050, 100, (0, 0, 20), "insufficient_non_tied_pairs"),
        (100_000, 0, 1200, 100, (0, 20, 0), "candidate_not_better"),
        (100_000, 0, 1000, 120, (0, 0, 20), "insufficient_non_tied_pairs"),
        (100_000, 0, 1000, 80, (0, 0, 20), "insufficient_non_tied_pairs"),
        (100_000, 0, 950, 100, (0, 0, 20), "insufficient_non_tied_pairs"),
        (100_000, 0, 900, 100, (20, 0, 0), "held_out_gate_passed"),
    ],
    ids=[
        "cost-only-unchanged", "cost-only-slower", "cost-only-more-expensive",
        "cost-only-faster-without-cost-gain", "cost-only-below-floor",
        "cost-only-at-floor", "speed-only-unchanged", "speed-only-slightly-slower",
        "speed-only-slower", "speed-only-more-expensive", "speed-only-cheaper",
        "speed-only-below-floor", "speed-only-at-floor",
    ],
)
def test_zero_performance_floor_scores_only_the_active_dimension(
    speed_floor, cost_floor, elapsed, cost, counts, reason,
):
    candidate = _results("policy-candidate", elapsed=elapsed, cost=cost)
    outcome = HeldOutPolicyEvaluator.evaluate(
        _gate(
            minimum_speed_improvement_millionths=speed_floor,
            minimum_cost_improvement_millionths=cost_floor,
        ),
        _results("policy-baseline", elapsed=1000),
        candidate,
        _review(candidate_results=candidate),
        completed_at_ns=4,
    )
    assert (outcome.wins, outcome.losses, outcome.ties) == counts
    assert outcome.reason == reason
    assert outcome.passed is (reason == "held_out_gate_passed")


@pytest.mark.parametrize("speed_floor,cost_floor", [(0, 100_000), (100_000, 0)])
def test_quality_gain_still_precedes_performance_with_one_zero_floor(speed_floor, cost_floor):
    candidate = _results("policy-candidate", elapsed=1200, quality=950_000, cost=120)
    outcome = HeldOutPolicyEvaluator.evaluate(
        _gate(
            minimum_speed_improvement_millionths=speed_floor,
            minimum_cost_improvement_millionths=cost_floor,
        ),
        _results("policy-baseline", elapsed=1000),
        candidate,
        _review(candidate_results=candidate),
        completed_at_ns=4,
    )
    assert outcome.passed is True
    assert outcome.reason == "held_out_gate_passed"
    assert (outcome.wins, outcome.losses, outcome.ties) == (20, 0, 0)
