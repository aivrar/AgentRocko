"""Pure qualification and deployment-state authority for candidate deltas."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .contract_spine.candidate_delta import (
    CANDIDATE_DELTA_SCHEMA_VERSION,
    CandidateDelta,
    CandidateEvaluation,
    CandidateQualification,
    CandidateReview,
)


CANDIDATE_APPLIED = "applied"
CANDIDATE_DUPLICATE = "duplicate"
CANDIDATE_REJECTED = "rejected"
CANDIDATE_STALE = "stale"


def _actor_aliases(value: str) -> frozenset[str]:
    """Return fail-closed aliases for legacy raw and canonical capsule actors."""

    aliases = {value}
    cursor = value
    while cursor.startswith("capsule/"):
        cursor = cursor.removeprefix("capsule/")
        aliases.add(cursor)
    return frozenset(aliases)


def _same_actor(left: str, right: str) -> bool:
    return not _actor_aliases(left).isdisjoint(_actor_aliases(right))


@dataclass(frozen=True)
class CandidateQualificationUpdate:
    status: str
    qualification: CandidateQualification
    reason: str
    restore_candidate_id: str | None = None


def _revision(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _current(
    value: CandidateQualification | Mapping[str, Any]
) -> CandidateQualification:
    return CandidateQualification.from_dict(value)


def _precondition(
    current: CandidateQualification | Mapping[str, Any], expected_revision: int
) -> tuple[CandidateQualification, CandidateQualificationUpdate | None]:
    qualification = _current(current)
    revision = _revision(expected_revision)
    if revision is None:
        return qualification, CandidateQualificationUpdate(
            CANDIDATE_REJECTED,
            qualification,
            "expected_revision_must_be_nonnegative",
        )
    if revision != qualification.revision:
        return qualification, CandidateQualificationUpdate(
            CANDIDATE_STALE, qualification, "revision_mismatch"
        )
    return qualification, None


def create_candidate_qualification(
    delta: CandidateDelta | Mapping[str, Any],
) -> CandidateQualification:
    return CandidateQualification(
        schema_version=CANDIDATE_DELTA_SCHEMA_VERSION,
        delta=CandidateDelta.from_dict(delta),
        status="proposed",
        revision=0,
        evaluations=(),
        review=None,
        prior_active_candidate_id=None,
        replacement_candidate_id=None,
    )


def record_candidate_evaluation(
    current: CandidateQualification | Mapping[str, Any],
    evaluation: CandidateEvaluation | Mapping[str, Any],
    *,
    expected_revision: int,
) -> CandidateQualificationUpdate:
    qualification, rejection = _precondition(current, expected_revision)
    if rejection is not None:
        return rejection
    if qualification.status not in ("proposed", "evaluating"):
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "evaluation_window_closed"
        )
    try:
        result = CandidateEvaluation.from_dict(evaluation)
    except (TypeError, ValueError) as exc:
        return CandidateQualificationUpdate(CANDIDATE_REJECTED, qualification, str(exc))
    if result.candidate_id != qualification.delta.candidate_id:
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "candidate_id_mismatch"
        )
    if _same_actor(result.evaluator_id, qualification.delta.proposer_id):
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "proposer_cannot_evaluate"
        )
    existing = next(
        (
            item
            for item in qualification.evaluations
            if item.evaluation_id == result.evaluation_id
        ),
        None,
    )
    if existing is not None:
        if existing == result:
            return CandidateQualificationUpdate(
                CANDIDATE_DUPLICATE, qualification, "evaluation_unchanged"
            )
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "evaluation_id_collision"
        )
    status = "evaluating" if result.passed else "rejected"
    updated = CandidateQualification(
        schema_version=qualification.schema_version,
        delta=qualification.delta,
        status=status,
        revision=qualification.revision + 1,
        evaluations=(*qualification.evaluations, result),
        review=None,
        prior_active_candidate_id=None,
        replacement_candidate_id=None,
    )
    return CandidateQualificationUpdate(
        CANDIDATE_APPLIED, updated, "evaluation_recorded"
    )


def record_candidate_review(
    current: CandidateQualification | Mapping[str, Any],
    review: CandidateReview | Mapping[str, Any],
    *,
    expected_revision: int,
) -> CandidateQualificationUpdate:
    qualification, rejection = _precondition(current, expected_revision)
    if rejection is not None:
        return rejection
    if not qualification.evaluations or qualification.review is not None:
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "passing_evaluation_required"
        )
    try:
        verdict = CandidateReview.from_dict(review)
    except (TypeError, ValueError) as exc:
        return CandidateQualificationUpdate(CANDIDATE_REJECTED, qualification, str(exc))
    if qualification.status != "evaluating" and not (
        qualification.status == "rejected" and verdict.verdict == "rejected"
        and any(not item.passed for item in qualification.evaluations)
    ):
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "passing_evaluation_required"
        )
    if verdict.candidate_id != qualification.delta.candidate_id:
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "candidate_id_mismatch"
        )
    disallowed_reviewers = (
        qualification.delta.proposer_id,
        *(item.evaluator_id for item in qualification.evaluations),
    )
    if any(
        _same_actor(verdict.reviewer_id, actor_id)
        for actor_id in disallowed_reviewers
    ):
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "independent_reviewer_required"
        )
    status = "qualified" if verdict.verdict == "approved" else "rejected"
    updated = CandidateQualification(
        schema_version=qualification.schema_version,
        delta=qualification.delta,
        status=status,
        revision=qualification.revision + 1,
        evaluations=qualification.evaluations,
        review=verdict,
        prior_active_candidate_id=None,
        replacement_candidate_id=None,
    )
    return CandidateQualificationUpdate(CANDIDATE_APPLIED, updated, "review_recorded")


def activate_candidate(
    current: CandidateQualification | Mapping[str, Any],
    *,
    expected_revision: int,
    prior_active_candidate_id: str | None,
) -> CandidateQualificationUpdate:
    qualification, rejection = _precondition(current, expected_revision)
    if rejection is not None:
        return rejection
    if qualification.status == "active":
        if prior_active_candidate_id != qualification.prior_active_candidate_id:
            return CandidateQualificationUpdate(
                CANDIDATE_REJECTED,
                qualification,
                "prior_active_candidate_id_mismatch",
            )
        return CandidateQualificationUpdate(
            CANDIDATE_DUPLICATE, qualification, "candidate_already_active"
        )
    if qualification.status != "qualified":
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "candidate_not_qualified"
        )
    try:
        updated = CandidateQualification(
            **{
                **qualification.as_dict(),
                "status": "active",
                "revision": qualification.revision + 1,
                "prior_active_candidate_id": prior_active_candidate_id,
            }
        )
    except ValueError as exc:
        return CandidateQualificationUpdate(CANDIDATE_REJECTED, qualification, str(exc))
    return CandidateQualificationUpdate(CANDIDATE_APPLIED, updated, "candidate_activated")


def disable_candidate(
    current: CandidateQualification | Mapping[str, Any],
    *,
    expected_revision: int,
) -> CandidateQualificationUpdate:
    qualification, rejection = _precondition(current, expected_revision)
    if rejection is not None:
        return rejection
    if qualification.status == "disabled":
        return CandidateQualificationUpdate(
            CANDIDATE_DUPLICATE, qualification, "candidate_already_disabled"
        )
    if qualification.status != "active":
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "only_active_candidate_can_be_disabled"
        )
    updated = CandidateQualification(
        **{
            **qualification.as_dict(),
            "status": "disabled",
            "revision": qualification.revision + 1,
        }
    )
    return CandidateQualificationUpdate(CANDIDATE_APPLIED, updated, "candidate_disabled")


def supersede_candidate(
    current: CandidateQualification | Mapping[str, Any],
    replacement_candidate_id: str,
    *,
    expected_revision: int,
) -> CandidateQualificationUpdate:
    qualification, rejection = _precondition(current, expected_revision)
    if rejection is not None:
        return rejection
    if qualification.status != "active":
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "only_active_candidate_can_be_superseded"
        )
    if (
        not isinstance(replacement_candidate_id, str)
        or not replacement_candidate_id
        or replacement_candidate_id == qualification.delta.candidate_id
    ):
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "invalid_replacement_candidate_id"
        )
    try:
        updated = CandidateQualification(
            **{
                **qualification.as_dict(),
                "status": "superseded",
                "revision": qualification.revision + 1,
                "replacement_candidate_id": replacement_candidate_id,
            }
        )
    except ValueError as exc:
        return CandidateQualificationUpdate(CANDIDATE_REJECTED, qualification, str(exc))
    return CandidateQualificationUpdate(
        CANDIDATE_APPLIED,
        updated,
        "candidate_superseded",
        restore_candidate_id=replacement_candidate_id,
    )


def rollback_candidate(
    current: CandidateQualification | Mapping[str, Any],
    *,
    expected_revision: int,
) -> CandidateQualificationUpdate:
    qualification, rejection = _precondition(current, expected_revision)
    if rejection is not None:
        return rejection
    if qualification.status not in ("active", "disabled"):
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "candidate_not_deployed"
        )
    if qualification.prior_active_candidate_id is None:
        return CandidateQualificationUpdate(
            CANDIDATE_REJECTED, qualification, "no_prior_candidate_to_restore"
        )
    updated = CandidateQualification(
        **{
            **qualification.as_dict(),
            "status": "rolled_back",
            "revision": qualification.revision + 1,
        }
    )
    return CandidateQualificationUpdate(
        CANDIDATE_APPLIED,
        updated,
        "candidate_rolled_back",
        restore_candidate_id=qualification.prior_active_candidate_id,
    )


__all__ = [
    "CANDIDATE_APPLIED",
    "CANDIDATE_DUPLICATE",
    "CANDIDATE_REJECTED",
    "CANDIDATE_STALE",
    "CandidateQualificationUpdate",
    "activate_candidate",
    "create_candidate_qualification",
    "disable_candidate",
    "record_candidate_evaluation",
    "record_candidate_review",
    "rollback_candidate",
    "supersede_candidate",
]
