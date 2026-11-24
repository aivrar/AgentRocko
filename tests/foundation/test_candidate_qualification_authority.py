"""Tests for candidate evaluation, review, deployment, and rollback authority."""

from __future__ import annotations

from agent_rocko.candidate_qualification_authority import (
    CANDIDATE_APPLIED,
    CANDIDATE_DUPLICATE,
    CANDIDATE_REJECTED,
    CANDIDATE_STALE,
    activate_candidate,
    create_candidate_qualification,
    disable_candidate,
    record_candidate_evaluation,
    record_candidate_review,
    rollback_candidate,
    supersede_candidate,
)
from agent_rocko.contract_spine import CandidateDelta, candidate_content_hash


PAYLOAD = {"rules": ["bounded", "reviewed"]}
DELTA = {
    "schema_version": 1,
    "candidate_id": "candidate-1",
    "candidate_type": "routing_policy",
    "base_version": "routing-1",
    "candidate_version": "routing-2",
    "proposer_id": "worker-1",
    "created_at_ms": 1_000,
    "content_hash": candidate_content_hash(PAYLOAD),
    "payload": PAYLOAD,
    "provenance_ids": ["event-1"],
}
EVALUATION = {
    "schema_version": 1,
    "evaluation_id": "evaluation-1",
    "candidate_id": "candidate-1",
    "evaluator_id": "verifier-1",
    "passed": True,
    "case_ids": ["case-success", "case-failure"],
    "evidence_ids": ["evidence-1"],
    "observed_at_ms": 1_100,
}
REVIEW = {
    "schema_version": 1,
    "review_id": "review-1",
    "candidate_id": "candidate-1",
    "reviewer_id": "reviewer-1",
    "verdict": "approved",
    "evidence_ids": ["evidence-1"],
    "observed_at_ms": 1_200,
}


def _qualification():
    return create_candidate_qualification(DELTA)


def _qualified():
    proposed = _qualification()
    evaluated = record_candidate_evaluation(
        proposed, EVALUATION, expected_revision=0
    )
    reviewed = record_candidate_review(
        evaluated.qualification, REVIEW, expected_revision=1
    )
    return reviewed.qualification


def test_creation_preserves_immutable_hash_bound_delta():
    qualification = _qualification()
    assert qualification.status == "proposed"
    assert qualification.revision == 0
    assert isinstance(qualification.delta, CandidateDelta)
    assert qualification.delta.content_hash == candidate_content_hash(PAYLOAD)


def test_passing_evaluation_then_independent_review_qualifies_candidate():
    proposed = _qualification()
    evaluated = record_candidate_evaluation(
        proposed, EVALUATION, expected_revision=0
    )
    reviewed = record_candidate_review(
        evaluated.qualification, REVIEW, expected_revision=1
    )
    assert evaluated.status == CANDIDATE_APPLIED
    assert evaluated.qualification.status == "evaluating"
    assert reviewed.status == CANDIDATE_APPLIED
    assert reviewed.qualification.status == "qualified"


def test_proposer_cannot_evaluate_and_evaluator_cannot_review():
    proposed = _qualification()
    self_evaluation = record_candidate_evaluation(
        proposed,
        {**EVALUATION, "evaluator_id": "worker-1"},
        expected_revision=0,
    )
    evaluated = record_candidate_evaluation(
        proposed, EVALUATION, expected_revision=0
    )
    self_review = record_candidate_review(
        evaluated.qualification,
        {**REVIEW, "reviewer_id": "verifier-1"},
        expected_revision=1,
    )
    assert self_evaluation.reason == "proposer_cannot_evaluate"
    assert self_review.reason == "independent_reviewer_required"


def test_capsule_principal_alias_cannot_review_its_own_proposal():
    proposed = create_candidate_qualification(
        {**DELTA, "proposer_id": "rocko"}
    )
    evaluated = record_candidate_evaluation(
        proposed, EVALUATION, expected_revision=0
    )
    self_review = record_candidate_review(
        evaluated.qualification,
        {**REVIEW, "reviewer_id": "capsule/rocko"},
        expected_revision=1,
    )
    assert self_review.status == CANDIDATE_REJECTED
    assert self_review.reason == "independent_reviewer_required"


def test_failed_evaluation_or_rejected_review_closes_candidate():
    failed = record_candidate_evaluation(
        _qualification(), {**EVALUATION, "passed": False}, expected_revision=0
    )
    assert failed.qualification.status == "rejected"

    evaluated = record_candidate_evaluation(
        _qualification(), EVALUATION, expected_revision=0
    )
    rejected = record_candidate_review(
        evaluated.qualification,
        {**REVIEW, "verdict": "rejected"},
        expected_revision=1,
    )
    assert rejected.qualification.status == "rejected"


def test_failed_evaluation_accepts_independent_rejection_without_reopening_candidate():
    failed = record_candidate_evaluation(
        _qualification(), {**EVALUATION, "passed": False}, expected_revision=0
    ).qualification
    reviewed = record_candidate_review(failed, {**REVIEW, "verdict": "rejected"}, expected_revision=1)
    assert reviewed.status == CANDIDATE_APPLIED
    assert reviewed.qualification.status == "rejected"
    assert reviewed.qualification.review.verdict == "rejected"
    assert reviewed.qualification.evaluations == failed.evaluations
    assert activate_candidate(reviewed.qualification, expected_revision=2,
                              prior_active_candidate_id=None).status == CANDIDATE_REJECTED
    assert record_candidate_review(reviewed.qualification, REVIEW, expected_revision=2).status == CANDIDATE_REJECTED


def test_failed_evaluation_cannot_be_approved_or_self_reviewed():
    failed = record_candidate_evaluation(
        _qualification(), {**EVALUATION, "passed": False}, expected_revision=0
    ).qualification
    assert record_candidate_review(failed, REVIEW, expected_revision=1).status == CANDIDATE_REJECTED
    for actor in ("worker-1", "capsule/worker-1", "verifier-1", "capsule/verifier-1"):
        rejected = record_candidate_review(failed,
            {**REVIEW, "verdict": "rejected", "reviewer_id": actor}, expected_revision=1)
        assert rejected.reason == "independent_reviewer_required"
        assert rejected.qualification == failed
    assert record_candidate_review(failed, {**REVIEW, "verdict": "rejected"},
                                   expected_revision=0).status == CANDIDATE_STALE


def test_evaluation_is_idempotent_and_collision_safe():
    evaluated = record_candidate_evaluation(
        _qualification(), EVALUATION, expected_revision=0
    )
    duplicate = record_candidate_evaluation(
        evaluated.qualification, EVALUATION, expected_revision=1
    )
    collision = record_candidate_evaluation(
        evaluated.qualification,
        {**EVALUATION, "passed": False},
        expected_revision=1,
    )
    assert duplicate.status == CANDIDATE_DUPLICATE
    assert collision.reason == "evaluation_id_collision"


def test_revision_and_candidate_bindings_are_enforced():
    proposed = _qualification()
    stale = record_candidate_evaluation(proposed, EVALUATION, expected_revision=1)
    mismatch = record_candidate_evaluation(
        proposed, {**EVALUATION, "candidate_id": "other"}, expected_revision=0
    )
    assert stale.status == CANDIDATE_STALE
    assert mismatch.reason == "candidate_id_mismatch"


def test_only_qualified_candidate_can_activate():
    rejected = activate_candidate(
        _qualification(), expected_revision=0, prior_active_candidate_id=None
    )
    activated = activate_candidate(
        _qualified(), expected_revision=2, prior_active_candidate_id="candidate-0"
    )
    assert rejected.status == CANDIDATE_REJECTED
    assert activated.status == CANDIDATE_APPLIED
    assert activated.qualification.status == "active"
    assert activated.qualification.prior_active_candidate_id == "candidate-0"


def test_disable_and_rollback_return_exact_restore_target():
    active = activate_candidate(
        _qualified(), expected_revision=2, prior_active_candidate_id="candidate-0"
    )
    disabled = disable_candidate(active.qualification, expected_revision=3)
    rolled_back = rollback_candidate(disabled.qualification, expected_revision=4)
    assert disabled.qualification.status == "disabled"
    assert rolled_back.qualification.status == "rolled_back"
    assert rolled_back.restore_candidate_id == "candidate-0"


def test_rollback_without_prior_candidate_is_rejected():
    active = activate_candidate(
        _qualified(), expected_revision=2, prior_active_candidate_id=None
    )
    rollback = rollback_candidate(active.qualification, expected_revision=3)
    assert rollback.reason == "no_prior_candidate_to_restore"


def test_supersession_names_replacement_without_mutating_it():
    active = activate_candidate(
        _qualified(), expected_revision=2, prior_active_candidate_id="candidate-0"
    )
    superseded = supersede_candidate(
        active.qualification, "candidate-2", expected_revision=3
    )
    assert superseded.qualification.status == "superseded"
    assert superseded.qualification.replacement_candidate_id == "candidate-2"
    assert superseded.restore_candidate_id == "candidate-2"


def test_serialized_qualification_recovers_without_losing_gates():
    qualified = _qualified()
    active = activate_candidate(
        qualified.as_dict(),
        expected_revision=2,
        prior_active_candidate_id="candidate-0",
    )
    assert active.status == CANDIDATE_APPLIED
    assert active.qualification.review is not None
