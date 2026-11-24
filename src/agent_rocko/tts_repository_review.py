"""Compose a verified TTS repository result into independent review authority."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contract_spine import ArtifactIdentity
from .repository_vertical_slice import RepositoryVerticalSliceOperation
from .review_authority import ReviewBinding, ReviewVerdict, record_review_verdict
from .tts_operation_bridge import TtsOperationBridgeResult


def record_tts_repository_review(
    operation: RepositoryVerticalSliceOperation,
    result: TtsOperationBridgeResult | None,
    artifact: ArtifactIdentity | None,
    verdict: ReviewVerdict | Mapping[str, Any] | None,
) -> RepositoryVerticalSliceOperation:
    """Record one preflighted independent verdict for a reviewed TTS result.

    The repository path, rather than this composer, enters ``reviewing`` when
    verification is recorded.  Every condition is checked before the sole
    checkpoint transition so rejected inputs retain the original driver and
    checkpoint bytes.
    """

    normalized = _can_record(operation, result, artifact, verdict)
    if normalized is None:
        return operation
    return operation.transition(
        lambda state: state.record_independent_review(normalized)
    )


def _can_record(
    operation: object,
    result: object,
    artifact: object,
    verdict: object,
) -> ReviewVerdict | None:
    if not isinstance(operation, RepositoryVerticalSliceOperation):
        return None
    if not isinstance(result, TtsOperationBridgeResult) or not result.accepted:
        return None
    if not isinstance(artifact, ArtifactIdentity):
        return None
    try:
        normalized = ReviewVerdict.from_dict(verdict)
    except (TypeError, ValueError):
        return None

    state = operation.state
    path = state.path
    work = path.work
    if (
        work is None
        or work.status != "reviewing"
        or path.verification is None
        or path.review_authority.verdict is not None
        or path.worker_identity is None
        or artifact not in state.artifacts
    ):
        return None

    bridge_state = result.operation_state
    receipt = bridge_state.completion_receipt
    if (
        bridge_state.status != "completed"
        or receipt is None
        or bridge_state.operation != work.operation
        or path.verification.receipt != receipt
    ):
        return None
    if (
        artifact.service_id,
        artifact.build_id,
        artifact.instance_id,
        artifact.session_id,
        artifact.operation_id,
        artifact.job_id,
    ) != (
        receipt.service_id,
        receipt.build_id,
        receipt.instance_id,
        receipt.session_id,
        receipt.operation_id,
        receipt.job_id,
    ):
        return None

    claims = tuple(path.assignment.claims.values())
    evidence = path.evidence.evidence_records
    if len(claims) != 1 or not evidence or any(record.stale for record in evidence.values()):
        return None
    try:
        binding = ReviewBinding(
            worker_identity=path.worker_identity,
            assignment_id=claims[0].assignment_id,
            verification_receipt_id=path.verification.receipt.receipt_id,
            evidence_ids=tuple(evidence),
        )
    except (TypeError, ValueError):
        return None

    # Preflight the immutable review authority before touching the checkpoint.
    authority, rejection = record_review_verdict(
        path.review_authority, normalized, binding
    )
    if rejection is not None or authority is None:
        return None
    return normalized


compose_tts_repository_review = record_tts_repository_review


__all__ = [
    "compose_tts_repository_review",
    "record_tts_repository_review",
]
