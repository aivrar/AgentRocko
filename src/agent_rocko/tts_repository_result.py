"""Compose an accepted TTS bridge result into repository-work evidence."""

from __future__ import annotations

from collections.abc import Sequence

from .contract_spine import ArtifactIdentity
from .repository_vertical_slice import RepositoryVerticalSliceOperation
from .tts_operation_bridge import TtsOperationBridgeResult
from .tts_operation_bridge_execution import TtsOperationBridgeExecutionOutcome


def record_tts_repository_result(
    operation: RepositoryVerticalSliceOperation,
    outcome: TtsOperationBridgeExecutionOutcome | None,
    artifact: ArtifactIdentity | None,
    *,
    evidence_id: str,
    watch_paths: Sequence[str],
    creating_receipt_id: str,
    observed_at_ms: int,
    assignment_message_id: str = "assignment-1",
) -> RepositoryVerticalSliceOperation:
    """Record one accepted, completed TTS execution outcome through this seam.

    Rejected, incomplete, malformed, or context-mismatched inputs deliberately
    return the original checkpoint driver without invoking a transition.
    """

    if not _can_record(
        operation,
        outcome,
        artifact,
        evidence_id=evidence_id,
        watch_paths=watch_paths,
        creating_receipt_id=creating_receipt_id,
        observed_at_ms=observed_at_ms,
        assignment_message_id=assignment_message_id,
    ):
        return operation

    return operation.transition(
        lambda state: state.record_worker_result(
            artifact=artifact,
            evidence_id=evidence_id,
            watch_paths=watch_paths,
            creating_receipt_id=creating_receipt_id,
            assignment_message_id=assignment_message_id,
            observed_at_ms=observed_at_ms,
        )
    )


def _can_record(
    operation: object,
    outcome: object,
    artifact: object,
    *,
    evidence_id: object,
    watch_paths: object,
    creating_receipt_id: object,
    observed_at_ms: object,
    assignment_message_id: object,
) -> bool:
    if not isinstance(operation, RepositoryVerticalSliceOperation):
        return False
    if not isinstance(outcome, TtsOperationBridgeExecutionOutcome):
        return False
    if not outcome.completed or outcome.result is None:
        return False
    result = outcome.result
    if not isinstance(result, TtsOperationBridgeResult):
        return False
    if not isinstance(artifact, ArtifactIdentity):
        return False
    if not result.accepted or result.dispatch_outcome is None:
        return False
    if result.operation_state.status != "completed":
        return False
    if not isinstance(evidence_id, str) or not evidence_id:
        return False
    if not isinstance(creating_receipt_id, str) or not creating_receipt_id:
        return False
    if not isinstance(assignment_message_id, str) or not assignment_message_id:
        return False
    if isinstance(observed_at_ms, bool) or not isinstance(observed_at_ms, int):
        return False
    if isinstance(watch_paths, str) or not isinstance(watch_paths, Sequence):
        return False
    if not watch_paths or any(not isinstance(path, str) or not path.strip() for path in watch_paths):
        return False

    state = operation.state
    work = state.path.work
    worker = state.worker
    mailbox = state.mailbox
    if work is None or work.status != "running" or worker is None or mailbox is None:
        return False
    if worker.status != "running":
        return False
    if any(item.artifact_id == artifact.artifact_id for item in state.artifacts):
        return False
    if not any(
        message.message_id == assignment_message_id
        and message.message_type == "assignment"
        and message.state == "delivered"
        for message in mailbox.messages
    ):
        return False

    bridge_operation = result.operation_state.operation
    current_operation = work.operation
    return bridge_operation == current_operation and (
        artifact.service_id,
        artifact.build_id,
        artifact.instance_id,
        artifact.session_id,
        artifact.operation_id,
    ) == (
        current_operation.service_id,
        current_operation.build_id,
        current_operation.instance_id,
        current_operation.session_id,
        current_operation.operation_id,
    )


# ``compose`` names the integration boundary while retaining the action-oriented
# public spelling used by repository-work callers.
compose_tts_repository_result = record_tts_repository_result


__all__ = [
    "compose_tts_repository_result",
    "record_tts_repository_result",
]
