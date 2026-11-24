"""Typed composition of TTS submission, bounded waiting, and artifact read."""

from __future__ import annotations

import math
from dataclasses import dataclass
from time import monotonic as _monotonic, sleep as _sleep
from typing import Any, Callable, Optional

from .shared_ingress import SharedIngressGateway
from .tts_job_lifecycle import (
    TTS_JOB_ARTIFACT_SUCCESS,
    TTS_JOB_START_SUCCESS,
    TTS_JOB_WAIT_SUCCESS,
    TtsJobArtifactOutcome,
    TtsJobLifecycleHandle,
    TtsJobStartOutcome,
    TtsJobWaitOutcome,
    get_tts_job_artifact,
    start_tts_job,
    wait_for_tts_job,
)
from .tts_job_lifecycle_checkpoint_store import (
    TtsJobLifecycleCheckpointError,
    TtsJobLifecycleCheckpointStore,
)
from .tts_artifact_delivery_commit import (
    commit_tts_artifact_delivery,
    validate_tts_artifact_delivery_target,
)


TTS_ARTIFACT_WORKFLOW_SUCCESS = "tts_artifact_workflow_success"
TTS_ARTIFACT_WORKFLOW_INVALID = "tts_artifact_workflow_invalid"
TTS_ARTIFACT_WORKFLOW_START_FAILED = "tts_artifact_workflow_start_failed"
TTS_ARTIFACT_WORKFLOW_CHECKPOINT_FAILED = "tts_artifact_workflow_checkpoint_failed"
TTS_ARTIFACT_WORKFLOW_WAIT_FAILED = "tts_artifact_workflow_wait_failed"
TTS_ARTIFACT_WORKFLOW_ARTIFACT_FAILED = "tts_artifact_workflow_artifact_failed"


def _caller_bound_error(
    artifact_id: object,
    max_bytes: object,
    timeout: object,
    polling_interval: object,
) -> Optional[str]:
    """Return the first invalid caller bound or None when all are acceptable.

    The workflow rejects these at entry, before any stage boundary is invoked,
    so every failure path below depends on caller bounds that were validated
    here and are forwarded unchanged to the exact stage boundaries. ``timeout``
    is a non-negative finite number (``0`` is valid); ``polling_interval`` is a
    positive finite number. Booleans are rejected everywhere, and non-finite
    floats fail the finite-number rule rather than slipping through ordering
    comparisons. ``now`` is a required keyword supplied by the caller and is not
    a caller-bound validation target.
    """
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        return "artifact_id"
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        return "max_bytes"
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        return "timeout"
    if isinstance(polling_interval, bool) or not isinstance(polling_interval, (int, float)):
        return "polling_interval"
    if isinstance(timeout, float) and not math.isfinite(timeout):
        return "timeout"
    if isinstance(polling_interval, float) and not math.isfinite(polling_interval):
        return "polling_interval"
    if timeout < 0:
        return "timeout"
    if polling_interval <= 0:
        return "polling_interval"
    return None


@dataclass(frozen=True)
class TtsArtifactWorkflowOutcome:
    """Immutable result retaining the exact typed outcome of every reached stage."""

    status: str
    handle: Optional[TtsJobLifecycleHandle] = None
    start: Optional[TtsJobStartOutcome] = None
    wait: Optional[TtsJobWaitOutcome] = None
    artifact: Optional[TtsJobArtifactOutcome] = None
    error: Optional[Exception] = None


def run_tts_artifact_workflow(
    gateway: SharedIngressGateway,
    request: Any,
    *,
    artifact_id: str,
    max_bytes: int,
    timeout: float,
    polling_interval: float,
    submission_transport: Any,
    status_transport: Any,
    artifact_transport: Any,
    checkpoint_store: Optional[TtsJobLifecycleCheckpointStore] = None,
    start: Callable[..., TtsJobStartOutcome] = start_tts_job,
    wait: Callable[..., TtsJobWaitOutcome] = wait_for_tts_job,
    retrieve: Callable[..., TtsJobArtifactOutcome] = get_tts_job_artifact,
    sleeper: Callable[[float], None] = _sleep,
    monotonic: Callable[[], float] = _monotonic,
    now_provider: Optional[Callable[[], int]] = None,
    now: int,
    artifact_path: Optional[str] = None,
    receipt_path: Optional[str] = None,
) -> TtsArtifactWorkflowOutcome:
    """Submit one exact job, wait within caller bounds, then read one artifact.

    A stage is entered only after its predecessor succeeds. When configured, the
    lifecycle checkpoint is saved after successful submission and before the
    wait stage is entered. Timeout and terminal
    failure are returned unchanged as wait failures; this workflow never
    retries or cancels implicitly. Caller bounds (``artifact_id``, ``max_bytes``,
    ``timeout``, ``polling_interval``) are validated before start is ever
    invoked; invalid bounds short-circuit with a deterministic typed failure and
    touch no stage boundary. ``now`` is a required keyword forwarded unchanged
    to every stage.
    """
    if _caller_bound_error(artifact_id, max_bytes, timeout, polling_interval) is not None:
        return TtsArtifactWorkflowOutcome(TTS_ARTIFACT_WORKFLOW_INVALID)
    if (artifact_path is None) != (receipt_path is None):
        return TtsArtifactWorkflowOutcome(TTS_ARTIFACT_WORKFLOW_INVALID)
    if artifact_path is not None:
        try:
            validate_tts_artifact_delivery_target(
                artifact_path, receipt_path, checkpoint_store, max_bytes,
                require_empty=True,
            )
        except (AttributeError, TypeError, ValueError, OSError):
            return TtsArtifactWorkflowOutcome(TTS_ARTIFACT_WORKFLOW_INVALID)

    started = start(gateway=gateway, request=request, now=now, transport=submission_transport)
    if started.status != TTS_JOB_START_SUCCESS or started.handle is None:
        return TtsArtifactWorkflowOutcome(TTS_ARTIFACT_WORKFLOW_START_FAILED, start=started)

    handle = started.handle
    if checkpoint_store is not None:
        try:
            checkpoint_store.save(
                handle, artifact_id=artifact_id, max_bytes=max_bytes
            )
        except TypeError:
            # An older store interface cannot safely write an intentless
            # checkpoint after submission, so retain the typed checkpoint
            # failure boundary without falling back to a handle-only save.
            return TtsArtifactWorkflowOutcome(
                TTS_ARTIFACT_WORKFLOW_CHECKPOINT_FAILED,
                handle=handle,
                start=started,
                error=TtsJobLifecycleCheckpointError(
                    "checkpoint store cannot persist artifact intent"
                ),
            )
        except (TtsJobLifecycleCheckpointError, OSError, ValueError) as exc:
            return TtsArtifactWorkflowOutcome(
                TTS_ARTIFACT_WORKFLOW_CHECKPOINT_FAILED,
                handle=handle,
                start=started,
                error=exc,
            )

    waited = wait(
        handle,
        timeout=timeout,
        polling_interval=polling_interval,
        gateway=gateway,
        now=now,
        transport=status_transport,
        sleeper=sleeper,
        monotonic=monotonic,
        now_provider=now_provider,
    )
    if waited.status != TTS_JOB_WAIT_SUCCESS:
        return TtsArtifactWorkflowOutcome(
            TTS_ARTIFACT_WORKFLOW_WAIT_FAILED, handle=handle, start=started, wait=waited
        )

    artifact = retrieve(
        handle,
        gateway,
        artifact_id=artifact_id,
        max_bytes=max_bytes,
        now=now,
        transport=artifact_transport,
    )
    if artifact_path is not None and artifact.status == TTS_JOB_ARTIFACT_SUCCESS:
        try:
            value = artifact.result
            data = value.content
            content_type = value.metadata.media_type
            commit_tts_artifact_delivery(handle, artifact_id, data, content_type, artifact_path, receipt_path, checkpoint_store, max_bytes)
        except (AttributeError, TypeError, ValueError, OSError):
            return TtsArtifactWorkflowOutcome(TTS_ARTIFACT_WORKFLOW_ARTIFACT_FAILED, handle=handle, start=started, wait=waited, artifact=artifact)
    status = (
        TTS_ARTIFACT_WORKFLOW_SUCCESS
        if artifact.status == TTS_JOB_ARTIFACT_SUCCESS
        else TTS_ARTIFACT_WORKFLOW_ARTIFACT_FAILED
    )
    return TtsArtifactWorkflowOutcome(
        status, handle=handle, start=started, wait=waited, artifact=artifact
    )
