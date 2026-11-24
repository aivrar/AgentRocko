"""Fail-closed completion of an approved TTS repository vertical slice."""

from __future__ import annotations

from .contract_spine import ArtifactIdentity
from .repository_vertical_slice import RepositoryVerticalSliceOperation
from .tts_operation_bridge import TtsOperationBridgeResult


def record_tts_repository_completion(
    operation: RepositoryVerticalSliceOperation,
    result: TtsOperationBridgeResult | None,
    artifact: ArtifactIdentity | None,
    *,
    observed_at_ms: int,
) -> RepositoryVerticalSliceOperation:
    """Complete one fully verified and independently reviewed TTS result.

    This seam owns only admission.  It deliberately returns the exact original
    checkpoint driver for every rejected input, before ``transition`` can
    persist any bytes.
    """

    receipt = _can_complete(operation, result, artifact, observed_at_ms)
    if receipt is None:
        return operation
    return operation.transition(
        lambda state: state.complete(receipt, observed_at_ms=observed_at_ms)
    )


def _can_complete(
    operation: object,
    result: object,
    artifact: object,
    observed_at_ms: object,
):
    if not isinstance(operation, RepositoryVerticalSliceOperation):
        return None
    if (
        not isinstance(result, TtsOperationBridgeResult)
        or not result.accepted
        or result.operation_rejection is not None
    ):
        return None
    if not isinstance(artifact, ArtifactIdentity):
        return None
    if isinstance(observed_at_ms, bool) or not isinstance(observed_at_ms, int):
        return None

    state = operation.state
    path = state.path
    work = path.work
    worker = state.worker
    bridge_state = result.operation_state
    receipt = bridge_state.completion_receipt
    verification = path.verification
    verdict = path.review_authority.verdict

    # Require the current, uncompleted repository state.  This excludes stale
    # bridge results and makes a second completion a no-op instead of relying
    # on the downstream lifecycle rejection.
    if (
        work is None
        or work.status != "reviewing"
        or bridge_state.status != "completed"
        or receipt is None
        or bridge_state.operation != work.operation
        or path.completion_receipt is not None
        or worker is None
        or worker.status != "completed"
        or path.worker_identity is None
        or worker.agent_id != path.worker_identity
        or verification is None
        or verification.receipt != receipt
        or verdict is None
        or verdict.verdict != "approved"
        or not path.can_complete
    ):
        return None

    # ArtifactIdentity and ReceiptIdentity are durable value identities.  A
    # legitimate restart reconstructs them from checkpoint bytes, so Python
    # object identity is neither stable nor an authority boundary.  Require
    # one exact canonical identity already admitted by repository state.
    if state.artifacts.count(artifact) != 1:
        return None

    # The receipt must select the already admitted successful authority
    # record.  The authority owns admission; canonical reconstruction of the
    # selected identity after restart is expected and remains fail-closed.
    records = tuple(
        record for record in path.receipt_authority.records if record.receipt == receipt
    )
    if len(records) != 1 or records[0].exit_code != 0:
        return None

    claims = tuple(path.assignment.claims.values())
    if len(claims) != 1 or tuple(records[0].owned_paths) != tuple(claims[0].owned_paths):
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
    if (
        verdict.worker_identity != path.worker_identity
        or verdict.assignment_id != claims[0].assignment_id
        or verdict.verification_receipt_id != receipt.receipt_id
        or verdict.evidence_ids != tuple(sorted(path.evidence.evidence_records))
    ):
        return None
    return receipt


compose_tts_repository_completion = record_tts_repository_completion


__all__ = [
    "compose_tts_repository_completion",
    "record_tts_repository_completion",
]
