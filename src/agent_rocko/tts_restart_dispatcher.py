"""Bounded choice between first submission and persisted TTS continuation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic as _monotonic, sleep as _sleep
from typing import Any, Callable, Optional, Union

from .shared_ingress import SharedIngressGateway
from .tts_artifact_workflow import (
    TtsArtifactWorkflowOutcome,
    run_tts_artifact_workflow,
)
from .tts_job_artifact_continuation import (
    TTS_JOB_ARTIFACT_CONTINUATION_INVALID,
    TtsJobArtifactContinuationOutcome,
    _continue_tts_job_artifact,
    continue_tts_job_artifact,
)
from .tts_job_lifecycle import (
    TTS_JOB_ARTIFACT_INVALID,
    TtsJobArtifactOutcome,
    TtsJobStartOutcome,
    TtsJobWaitOutcome,
    get_tts_job_artifact,
    start_tts_job,
    wait_for_tts_job,
)
from .tts_job_lifecycle_checkpoint_store import (
    TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE,
    TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING,
    TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED,
    TtsJobLifecycleCheckpointStore,
)
from .tts_artifact_delivery_commit import (
    TtsArtifactDeliveryError,
    recover_tts_artifact_delivery,
)


TTS_JOB_ARTIFACT_CONTINUATION_ALREADY_DELIVERED = (
    "tts_job_artifact_continuation_already_delivered"
)


@dataclass(frozen=True)
class TtsRestartDispatchOutcome:
    """Immutable result identifying the restart dispatch branch and outcome."""

    kind: str
    outcome: Union[TtsArtifactWorkflowOutcome, TtsJobArtifactContinuationOutcome]


def dispatch_tts_restart(
    checkpoint_path: Union[str, Path],
    *,
    max_size: int,
    request: Any,
    artifact_id: str,
    max_bytes: int,
    timeout: float,
    polling_interval: float,
    gateway: SharedIngressGateway,
    now: int,
    submission_transport: Any,
    status_transport: Any,
    artifact_transport: Any,
    checkpoint_store: Optional[TtsJobLifecycleCheckpointStore] = None,
    submit: Callable[..., Any] = run_tts_artifact_workflow,
    continue_job: Callable[..., Any] = continue_tts_job_artifact,
    start: Callable[..., TtsJobStartOutcome] = start_tts_job,
    wait: Callable[..., TtsJobWaitOutcome] = wait_for_tts_job,
    retrieve: Callable[..., TtsJobArtifactOutcome] = get_tts_job_artifact,
    sleeper: Callable[[float], None] = _sleep,
    monotonic: Callable[[], float] = _monotonic,
    now_provider: Optional[Callable[[], int]] = None,
    artifact_path: Optional[Union[str, Path]] = None,
    receipt_path: Optional[Union[str, Path]] = None,
) -> TtsRestartDispatchOutcome:
    """Dispatch one TTS job without ever resubmitting an existing checkpoint.

    The complete checkpoint family is inspected before any transport call.
    """
    if (artifact_path is None) != (receipt_path is None):
        raise ValueError("artifact_path and receipt_path must be supplied together")
    intent_error = _validate_restart_artifact_intent(artifact_id, max_bytes)
    if intent_error is not None:
        return TtsRestartDispatchOutcome("invalid", _invalid_continuation(intent_error))

    path = Path(checkpoint_path)
    store = checkpoint_store or TtsJobLifecycleCheckpointStore(path, max_size=max_size)
    state = store.inspect(path)
    if (
        state.artifact_id is not None
        and (
            state.artifact_id != artifact_id
            or state.max_bytes != max_bytes
        )
    ):
        return TtsRestartDispatchOutcome(
            "invalid",
            _invalid_continuation(
                ValueError("checkpoint artifact intent does not match restart request"),
                handle=state.handle,
            ),
        )
    if artifact_path is not None and state.handle is not None:
        if recover_tts_artifact_delivery(
            state.handle, artifact_id, artifact_path, receipt_path, store,
            max_bytes,
        ):
            outcome = TtsJobArtifactContinuationOutcome(
                TTS_JOB_ARTIFACT_CONTINUATION_ALREADY_DELIVERED,
                handle=state.handle,
            )
            return TtsRestartDispatchOutcome("already_delivered", outcome)
        if state.state in (
            TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING,
            TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED,
        ):
            raise TtsArtifactDeliveryError(
                "terminal checkpoint is missing its durable artifact delivery"
            )
    if state.state in (TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING,
                       TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED):
        if state.state == TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING:
            store.retire(state.handle, path)
        outcome = TtsJobArtifactContinuationOutcome(
            TTS_JOB_ARTIFACT_CONTINUATION_ALREADY_DELIVERED,
            handle=state.handle,
        )
        return TtsRestartDispatchOutcome("already_delivered", outcome)

    if state.state == TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE:
        continuation_kwargs = dict(
            max_size=max_size,
            artifact_id=artifact_id,
            max_bytes=max_bytes,
            timeout=timeout,
            polling_interval=polling_interval,
            gateway=gateway,
            now=now,
            status_transport=status_transport,
            artifact_transport=artifact_transport,
            wait=wait,
            retrieve=retrieve,
            sleeper=sleeper,
            monotonic=monotonic,
            now_provider=now_provider,
            artifact_path=artifact_path,
            receipt_path=receipt_path,
            checkpoint_store=store,
        )
        if continue_job is continue_tts_job_artifact:
            outcome = _continue_tts_job_artifact(
                path,
                **continuation_kwargs,
                checkpoint_state=state,
            )
        else:
            outcome = continue_job(path, **continuation_kwargs)
        return TtsRestartDispatchOutcome("checkpoint_continuation", outcome)

    outcome = submit(
        gateway,
        request,
        artifact_id=artifact_id,
        max_bytes=max_bytes,
        timeout=timeout,
        polling_interval=polling_interval,
        submission_transport=submission_transport,
        status_transport=status_transport,
        artifact_transport=artifact_transport,
        checkpoint_store=store,
        start=start,
        wait=wait,
        retrieve=retrieve,
        sleeper=sleeper,
        monotonic=monotonic,
        now_provider=now_provider,
        now=now,
        artifact_path=artifact_path,
        receipt_path=receipt_path,
    )
    return TtsRestartDispatchOutcome("fresh_submission", outcome)


def _validate_restart_artifact_intent(
    artifact_id: object, max_bytes: object
) -> Optional[ValueError]:
    """Reject invalid caller artifact intent before checkpoint recovery."""
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        return ValueError("artifact_id must be a non-empty string")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        return ValueError("max_bytes must be a positive integer")
    return None


def _invalid_continuation(
    error: Exception, *, handle: Optional[object] = None
) -> TtsJobArtifactContinuationOutcome:
    """Produce the continuation-shaped invalid result used by restart guards."""
    return TtsJobArtifactContinuationOutcome(
        TTS_JOB_ARTIFACT_CONTINUATION_INVALID,
        handle=handle,
        artifact=TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_INVALID, error=error),
    )


__all__ = [
    "TTS_JOB_ARTIFACT_CONTINUATION_ALREADY_DELIVERED",
    "TtsRestartDispatchOutcome",
    "dispatch_tts_restart",
]
