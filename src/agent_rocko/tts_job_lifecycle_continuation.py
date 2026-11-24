"""One-shot continuation for a persisted TTS job lifecycle."""

from __future__ import annotations

from pathlib import Path
from typing import Union

from .adapters import GetTransport
from .shared_ingress import SharedIngressGateway
from .tts_job_lifecycle import TtsJobStatusOutcome, advance_tts_job_status
from .tts_job_lifecycle_checkpoint_store import TtsJobLifecycleCheckpointStore


def continue_tts_job_lifecycle(
    checkpoint_path: Union[str, Path],
    *,
    max_size: int,
    gateway: SharedIngressGateway,
    now: int,
    transport: GetTransport,
) -> TtsJobStatusOutcome:
    """Load one lifecycle checkpoint and advance its status exactly once."""
    handle = TtsJobLifecycleCheckpointStore(
        checkpoint_path, max_size=max_size
    ).load()
    return advance_tts_job_status(handle, gateway=gateway, now=now, transport=transport)


__all__ = ["continue_tts_job_lifecycle"]
