"""Restartable continuation for a persisted TTS job artifact."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Union

from .adapters import BinaryGetTransport, GetTransport
from .shared_ingress import SharedIngressGateway
from .tts_job_lifecycle import (
    TTS_JOB_ARTIFACT_SUCCESS,
    TTS_JOB_ARTIFACT_INVALID,
    TTS_JOB_WAIT_SUCCESS,
    TtsJobArtifactOutcome,
    TtsJobLifecycleHandle,
    TtsJobWaitOutcome,
    get_tts_job_artifact,
    wait_for_tts_job,
    _validate_wait_timing,
)
from .tts_job_lifecycle_checkpoint_store import (
    TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE,
    TtsJobLifecycleCheckpointError,
    TtsJobLifecycleCheckpointStore,
    TtsJobLifecycleCheckpointState,
)
from .tts_artifact_delivery_commit import (
    commit_tts_artifact_delivery,
    recover_tts_artifact_delivery,
)


TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS = "tts_job_artifact_continuation_success"
TTS_JOB_ARTIFACT_CONTINUATION_INVALID = "tts_job_artifact_continuation_invalid"
TTS_JOB_ARTIFACT_CONTINUATION_WAIT_FAILED = "tts_job_artifact_continuation_wait_failed"
TTS_JOB_ARTIFACT_CONTINUATION_ARTIFACT_FAILED = "tts_job_artifact_continuation_artifact_failed"


@dataclass(frozen=True)
class TtsJobArtifactContinuationOutcome:
    """Typed result retaining the loaded handle and reached lifecycle stages."""

    status: str
    handle: Optional[TtsJobLifecycleHandle] = None
    wait: Optional[TtsJobWaitOutcome] = None
    artifact: Optional[TtsJobArtifactOutcome] = None


def continue_tts_job_artifact(
    checkpoint_path: Union[str, Path],
    *,
    max_size: int,
    artifact_id: str,
    max_bytes: int,
    timeout: float,
    polling_interval: float,
    gateway: SharedIngressGateway,
    now: int,
    status_transport: GetTransport,
    artifact_transport: BinaryGetTransport,
    wait: Optional[Callable[..., TtsJobWaitOutcome]] = None,
    retrieve: Optional[Callable[..., TtsJobArtifactOutcome]] = None,
    sleeper: Optional[Callable[[float], None]] = None,
    monotonic: Optional[Callable[[], float]] = None,
    now_provider: Optional[Callable[[], int]] = None,
    artifact_path: Optional[Union[str, Path]] = None,
    receipt_path: Optional[Union[str, Path]] = None,
    checkpoint_store: Optional[TtsJobLifecycleCheckpointStore] = None,
) -> TtsJobArtifactContinuationOutcome:
    """Load a job checkpoint, wait for completion, then retrieve its artifact.

    This continuation has deliberately no submission or resubmission stage.
    Checkpoint and artifact bounds are enforced by the existing bounded
    contracts before a byte transport can consume the artifact.
    """
    return _continue_tts_job_artifact(
        checkpoint_path,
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
        checkpoint_store=checkpoint_store,
    )


def _continue_tts_job_artifact(
    checkpoint_path: Union[str, Path],
    *,
    max_size: int,
    artifact_id: str,
    max_bytes: int,
    timeout: float,
    polling_interval: float,
    gateway: SharedIngressGateway,
    now: int,
    status_transport: GetTransport,
    artifact_transport: BinaryGetTransport,
    wait: Optional[Callable[..., TtsJobWaitOutcome]] = None,
    retrieve: Optional[Callable[..., TtsJobArtifactOutcome]] = None,
    sleeper: Optional[Callable[[float], None]] = None,
    monotonic: Optional[Callable[[], float]] = None,
    now_provider: Optional[Callable[[], int]] = None,
    artifact_path: Optional[Union[str, Path]] = None,
    receipt_path: Optional[Union[str, Path]] = None,
    checkpoint_store: Optional[TtsJobLifecycleCheckpointStore] = None,
    checkpoint_state: Optional[TtsJobLifecycleCheckpointState] = None,
) -> TtsJobArtifactContinuationOutcome:
    """Continue from one authoritative active-checkpoint inspection.

    ``checkpoint_state`` is an internal dispatcher handoff.  It preserves the
    exact active checkpoint that the dispatcher already inspected, avoiding a
    second read (and a gap between intent validation and continuation).
    """
    # Validate every caller-controlled boundary before constructing or loading
    # the checkpoint store.  In particular, a bad gateway/clock/transport must
    # not turn into a checkpoint read followed by a later status failure.
    error = _validate_continuation_inputs(
        checkpoint_path,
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
        artifact_path=artifact_path,
        receipt_path=receipt_path,
    )
    if error is not None:
        return TtsJobArtifactContinuationOutcome(
            TTS_JOB_ARTIFACT_CONTINUATION_INVALID,
            artifact=TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_INVALID, error=error),
        )

    store = checkpoint_store or TtsJobLifecycleCheckpointStore(
        checkpoint_path, max_size=max_size
    )
    try:
        state = checkpoint_state or store.inspect(checkpoint_path)
    except TtsJobLifecycleCheckpointError as error:
        return _invalid_continuation(error)
    if state.state != TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE or state.handle is None:
        return _invalid_continuation(
            ValueError("checkpoint is not active"), handle=state.handle
        )
    handle = state.handle
    if (
        state.artifact_id is not None
        and (state.artifact_id != artifact_id or state.max_bytes != max_bytes)
    ):
        return _invalid_continuation(
            ValueError("checkpoint artifact intent does not match restart request"),
            handle=handle,
        )
    if artifact_path is not None:
        try:
            recovered = recover_tts_artifact_delivery(
                handle, artifact_id, artifact_path, receipt_path, store, max_bytes
            )
        except (AttributeError, TypeError, ValueError, OSError) as error:
            return TtsJobArtifactContinuationOutcome(
                TTS_JOB_ARTIFACT_CONTINUATION_ARTIFACT_FAILED,
                handle=handle,
                artifact=TtsJobArtifactOutcome(
                    TTS_JOB_ARTIFACT_INVALID, error=error
                ),
            )
        if recovered:
            return TtsJobArtifactContinuationOutcome(
                TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS, handle=handle
            )
    wait_kwargs = dict(
        timeout=timeout,
        polling_interval=polling_interval,
        gateway=gateway,
        now=now,
        transport=status_transport,
    )
    if sleeper is not None:
        wait_kwargs["sleeper"] = sleeper
    if monotonic is not None:
        wait_kwargs["monotonic"] = monotonic
    if now_provider is not None:
        wait_kwargs["now_provider"] = now_provider
    waited = (wait_for_tts_job if wait is None else wait)(handle, **wait_kwargs)
    if waited.status != TTS_JOB_WAIT_SUCCESS:
        return TtsJobArtifactContinuationOutcome(
            TTS_JOB_ARTIFACT_CONTINUATION_WAIT_FAILED,
            handle=handle,
            wait=waited,
        )

    artifact = (get_tts_job_artifact if retrieve is None else retrieve)(
        handle,
        gateway,
        artifact_id=artifact_id,
        max_bytes=max_bytes,
        now=now,
        transport=artifact_transport,
    )
    if (artifact_path is None) != (receipt_path is None):
        return TtsJobArtifactContinuationOutcome(TTS_JOB_ARTIFACT_CONTINUATION_INVALID, handle=handle, wait=waited, artifact=artifact)
    if artifact_path is not None and artifact.status == TTS_JOB_ARTIFACT_SUCCESS:
        try:
            value = artifact.result
            commit_tts_artifact_delivery(handle, artifact_id, value.content, value.metadata.media_type,
                                         artifact_path, receipt_path,
                                         checkpoint_store or TtsJobLifecycleCheckpointStore(checkpoint_path, max_size=max_size), max_bytes)
        except (AttributeError, TypeError, ValueError, OSError):
            return TtsJobArtifactContinuationOutcome(TTS_JOB_ARTIFACT_CONTINUATION_ARTIFACT_FAILED, handle=handle, wait=waited, artifact=artifact)
    status = (
        TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS
        if artifact.status == TTS_JOB_ARTIFACT_SUCCESS
        else TTS_JOB_ARTIFACT_CONTINUATION_ARTIFACT_FAILED
    )
    return TtsJobArtifactContinuationOutcome(
        status,
        handle=handle,
        wait=waited,
        artifact=artifact,
    )


def _invalid_continuation(
    error: Exception, *, handle: Optional[TtsJobLifecycleHandle] = None
) -> TtsJobArtifactContinuationOutcome:
    """Return a bounded invalid result before continuation side effects."""
    return TtsJobArtifactContinuationOutcome(
        TTS_JOB_ARTIFACT_CONTINUATION_INVALID,
        handle=handle,
        artifact=TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_INVALID, error=error),
    )


def _validate_continuation_inputs(
    checkpoint_path: Union[str, Path],
    *,
    max_size: object,
    artifact_id: object,
    max_bytes: object,
    timeout: object,
    polling_interval: object,
    gateway: object,
    now: object,
    status_transport: object,
    artifact_transport: object,
    wait: object,
    retrieve: object,
    sleeper: object,
    monotonic: object,
    artifact_path: object = None,
    receipt_path: object = None,
) -> Optional[ValueError]:
    """Check all continuation bounds before durable or network I/O."""
    if not isinstance(checkpoint_path, (str, Path)) or not str(checkpoint_path):
        return ValueError("checkpoint_path must be a non-empty path")
    if isinstance(max_size, bool) or not isinstance(max_size, int) or max_size <= 0:
        return ValueError("max_size must be a positive integer")
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        return ValueError("artifact_id must be a non-empty string")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        return ValueError("max_bytes must be a positive integer")
    if (artifact_path is None) != (receipt_path is None):
        return ValueError("artifact_path and receipt_path must be supplied together")
    timing_error = _validate_wait_timing(timeout, polling_interval)
    if timing_error is not None:
        return timing_error
    if not isinstance(gateway, SharedIngressGateway):
        return ValueError("gateway must be a SharedIngressGateway")
    if type(now) is not int or now < 0:
        return ValueError("now must be a non-negative integer")
    for value, name in (
        (status_transport, "status_transport"),
        (artifact_transport, "artifact_transport"),
    ):
        if not callable(getattr(value, "get", None)):
            return ValueError(f"{name} must provide get(url)")
    for value, name in ((wait, "wait"), (retrieve, "retrieve"), (sleeper, "sleeper"), (monotonic, "monotonic")):
        if value is not None and not callable(value):
            return ValueError(f"{name} must be callable")
    return None


__all__ = [
    "TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS",
    "TTS_JOB_ARTIFACT_CONTINUATION_INVALID",
    "TTS_JOB_ARTIFACT_CONTINUATION_WAIT_FAILED",
    "TTS_JOB_ARTIFACT_CONTINUATION_ARTIFACT_FAILED",
    "TtsJobArtifactContinuationOutcome",
    "continue_tts_job_artifact",
]
