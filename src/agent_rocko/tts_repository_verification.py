"""Compose accepted TTS evidence into repository verification authority."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contract_spine import ArtifactIdentity
from .receipt_authority import ReceiptAuthorityRecord, admit_receipt
from .repository_vertical_slice import RepositoryVerticalSliceOperation
from .tts_operation_bridge import TtsOperationBridgeResult
from .verification_authority import verify_observation


def record_tts_repository_verification(
    operation: RepositoryVerticalSliceOperation,
    result: TtsOperationBridgeResult | None,
    artifact: ArtifactIdentity | None,
    observation: Mapping[str, Any] | None,
    *,
    evidence_id: str,
) -> RepositoryVerticalSliceOperation:
    """Record one receipt-backed verification through the repository seam.

    This composer opens no execution boundary. It only admits an observation
    when the already-recorded repository result, bridge result, receipt,
    artifact, assignment, and evidence paths all describe the same operation.
    Every rejected input returns the identical checkpoint driver without
    invoking ``transition``.
    """

    if not _can_record(operation, result, artifact, observation, evidence_id):
        return operation
    return operation.transition(
        lambda state: state.record_verification(observation)
    )


def _can_record(
    operation: object,
    result: object,
    artifact: object,
    observation: object,
    evidence_id: object,
) -> bool:
    if not isinstance(operation, RepositoryVerticalSliceOperation):
        return False
    if not isinstance(result, TtsOperationBridgeResult) or not result.accepted:
        return False
    if not isinstance(artifact, ArtifactIdentity):
        return False
    if not isinstance(observation, Mapping):
        return False
    if not isinstance(evidence_id, str) or not evidence_id:
        return False

    state = operation.state
    path = state.path
    work = path.work
    worker = state.worker
    if (
        work is None
        or work.status != "running"
        or worker is None
        or worker.status != "completed"
        or path.verification is not None
    ):
        return False

    bridge_state = result.operation_state
    receipt = bridge_state.completion_receipt
    if bridge_state.status != "completed" or receipt is None:
        return False
    if bridge_state.operation != work.operation:
        return False

    # The result artifact must already be part of this durable repository
    # checkpoint, and its complete job context must match the bridge receipt.
    if artifact not in state.artifacts:
        return False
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
        return False

    claims = tuple(path.assignment.claims.values())
    if len(claims) != 1:
        return False
    evidence = path.evidence.evidence_records.get(evidence_id)
    if evidence is None or evidence.stale:
        return False
    if evidence.creating_receipt_id != receipt.receipt_id:
        return False

    try:
        observed = ReceiptAuthorityRecord.from_dict(observation)
    except (TypeError, ValueError):
        return False
    if observed.receipt != receipt or observed.exit_code != 0:
        return False
    if observed.watched_paths != evidence.watch_paths:
        return False
    if observed.owned_paths != claims[0].owned_paths:
        return False

    # Preflight the existing authorities so malformed or duplicate evidence
    # never reaches the checkpoint transition. Both functions are pure.
    receipt_authority, receipt_rejection = admit_receipt(
        path.receipt_authority, observed
    )
    if receipt_rejection is not None or receipt_authority is None:
        return False
    verification, verification_rejection = verify_observation(
        observation,
        receipt_authority=receipt_authority,
        operation=work.operation,
    )
    return verification_rejection is None and verification is not None


compose_tts_repository_verification = record_tts_repository_verification

__all__ = [
    "record_tts_repository_verification",
    "compose_tts_repository_verification",
]
