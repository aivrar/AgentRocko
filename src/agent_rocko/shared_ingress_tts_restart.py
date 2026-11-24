"""Typed shared-ingress composition for one durable TTS restart dispatch."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic as _monotonic, sleep as _sleep
from typing import Any, Callable, Optional, Union

from .shared_ingress import SharedIngressGateway
from .tts_artifact_workflow import run_tts_artifact_workflow
from .tts_job_artifact_continuation import continue_tts_job_artifact
from .tts_job_lifecycle import (
    TtsJobArtifactOutcome,
    TtsJobStartOutcome,
    TtsJobWaitOutcome,
    get_tts_job_artifact,
    start_tts_job,
    wait_for_tts_job,
)
from .tts_job_lifecycle_checkpoint_store import TtsJobLifecycleCheckpointStore
from .tts_restart_dispatcher import TtsRestartDispatchOutcome, dispatch_tts_restart


@dataclass(frozen=True)
class SharedIngressTtsRestartRequest:
    """All durable inputs for exactly one TTS restart/fresh-dispatch choice."""

    checkpoint_path: Union[str, Path]
    checkpoint_max_size: int
    synthesis_request: Any
    artifact_id: str
    max_bytes: int
    timeout: float
    polling_interval: float
    now: int
    artifact_path: Optional[Union[str, Path]] = None
    receipt_path: Optional[Union[str, Path]] = None


def dispatch_tts_restart_through_ingress(
    gateway: SharedIngressGateway,
    request: SharedIngressTtsRestartRequest,
    *,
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
) -> TtsRestartDispatchOutcome:
    """Delegate once after fail-closed request-shape and durable-target checks.

    This is deliberately only a composition boundary.  Dispatch owns all
    restart recovery, continuation, delivery, and transport behavior.
    """
    if type(request) is not SharedIngressTtsRestartRequest:
        raise TypeError("request must be exactly SharedIngressTtsRestartRequest")
    _validate_request(request)
    return dispatch_tts_restart(
        request.checkpoint_path,
        max_size=request.checkpoint_max_size,
        request=request.synthesis_request,
        artifact_id=request.artifact_id,
        max_bytes=request.max_bytes,
        timeout=request.timeout,
        polling_interval=request.polling_interval,
        gateway=gateway,
        now=request.now,
        submission_transport=submission_transport,
        status_transport=status_transport,
        artifact_transport=artifact_transport,
        checkpoint_store=checkpoint_store,
        submit=submit,
        continue_job=continue_job,
        start=start,
        wait=wait,
        retrieve=retrieve,
        sleeper=sleeper,
        monotonic=monotonic,
        now_provider=now_provider,
        artifact_path=request.artifact_path,
        receipt_path=request.receipt_path,
    )


def _validate_request(request: SharedIngressTtsRestartRequest) -> None:
    """Reject wrapper-owned bounds and durable-delivery pairing before dispatch."""
    if isinstance(request.checkpoint_max_size, bool) or not isinstance(
        request.checkpoint_max_size, int
    ) or request.checkpoint_max_size <= 0:
        raise ValueError("checkpoint_max_size must be a positive integer")
    if isinstance(request.max_bytes, bool) or not isinstance(request.max_bytes, int) or request.max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    if (request.artifact_path is None) != (request.receipt_path is None):
        raise ValueError("artifact_path and receipt_path must be supplied together")


__all__ = [
    "SharedIngressTtsRestartRequest",
    "dispatch_tts_restart_through_ingress",
]
