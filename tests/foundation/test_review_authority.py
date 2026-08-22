"""Focused contracts for independent immutable review verdicts."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agent_rocko.review_authority import (
    ReviewAuthorityState, ReviewBinding, ReviewVerdict, record_review_verdict,
)


def _binding() -> ReviewBinding:
    return ReviewBinding("worker-a", "assignment-a", "verification-a", ("evidence-b", "evidence-a"))


def _verdict(**changes: str) -> ReviewVerdict:
    values = dict(reviewer_identity="reviewer-b", worker_identity="worker-a", assignment_id="assignment-a", verification_receipt_id="verification-a", verdict="approved", evidence_ids=("evidence-a", "evidence-b"))
    values.update(changes)
    return ReviewVerdict(**values)


def test_approval_is_bound_and_serializable() -> None:
    state, rejection = record_review_verdict(ReviewAuthorityState(), _verdict(), _binding())
    assert rejection is None and state is not None and state.approved
    assert ReviewAuthorityState.from_json(state.to_json()) == state


def test_verdict_is_immutable() -> None:
    state, _ = record_review_verdict(ReviewAuthorityState(), _verdict(), _binding())
    next_state, rejection = record_review_verdict(state, _verdict(verdict="rejected"), _binding())
    assert next_state is None
    assert rejection is not None and "immutable" in rejection.issues[0]


def test_self_review_is_rejected() -> None:
    state, rejection = record_review_verdict(ReviewAuthorityState(), _verdict(reviewer_identity="worker-a"), _binding())
    assert state is None
    assert rejection is not None and "cannot review their own work" in rejection.issues[0]


def test_stale_or_mismatched_bindings_are_rejected() -> None:
    state, rejection = record_review_verdict(ReviewAuthorityState(), _verdict(verification_receipt_id="old-verification"), _binding())
    assert state is None
    assert rejection is not None and "verification_receipt_id" in rejection.issues[0]
    state, rejection = record_review_verdict(ReviewAuthorityState(), _verdict(evidence_ids=("evidence-a",)), _binding())
    assert state is None
    assert rejection is not None and "evidence_ids" in rejection.issues[0]
