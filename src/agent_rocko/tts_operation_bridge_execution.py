"""Durable single-caller execution guard for the TTS operation bridge."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .tts_operation_bridge import (
    TtsOperationBridgeCommand,
    TtsOperationBridgeResult,
    bridge_tts_operation,
)
from .tts_operation_bridge_checkpoint_store import TtsOperationBridgeCheckpointStore

TTS_OPERATION_BRIDGE_EXECUTION_COMPLETED = "completed"
TTS_OPERATION_BRIDGE_EXECUTION_INDETERMINATE_PRIOR_ATTEMPT = "indeterminate_prior_attempt"
TTS_OPERATION_BRIDGE_EXECUTION_CHECKPOINT_INVALID = "checkpoint_invalid"
TTS_OPERATION_BRIDGE_EXECUTION_COMMAND_SAVE_FAILED = "command_save_failed"
TTS_OPERATION_BRIDGE_EXECUTION_BRIDGE_FAILED = "bridge_failed"
TTS_OPERATION_BRIDGE_EXECUTION_RESULT_SAVE_FAILED = "result_save_failed"


@dataclass(frozen=True)
class TtsOperationBridgeExecutionOutcome:
    """Immutable, typed receipt of a guarded bridge attempt."""

    status: str
    result: TtsOperationBridgeResult | None = None
    error: str | None = None

    @property
    def completed(self) -> bool:
        return self.status == TTS_OPERATION_BRIDGE_EXECUTION_COMPLETED

    @property
    def outcome(self) -> TtsOperationBridgeResult | None:
        """Compatibility spelling for callers that call receipts outcomes."""
        return self.result


def execute_tts_operation_bridge(
    checkpoint_store: TtsOperationBridgeCheckpointStore,
    command: TtsOperationBridgeCommand,
    gateway: Any,
    *,
    submission_transport: Any,
    status_transport: Any,
    artifact_transport: Any,
    bridge: Callable[..., TtsOperationBridgeResult] = bridge_tts_operation,
    **bridge_dependencies: Any,
) -> TtsOperationBridgeExecutionOutcome:
    """Execute exactly once, using a command checkpoint as the replay barrier.

    A command is deliberately retained when anything after command persistence
    fails.  Consequently uncertainty is reported rather than risking replay.
    """
    if type(command) is not TtsOperationBridgeCommand:
        return TtsOperationBridgeExecutionOutcome(
            TTS_OPERATION_BRIDGE_EXECUTION_CHECKPOINT_INVALID,
            error="command must be exactly TtsOperationBridgeCommand",
        )
    try:
        persisted = checkpoint_store.load()
    except Exception as exc:  # checkpoint I/O is a fail-closed boundary
        return TtsOperationBridgeExecutionOutcome(
            TTS_OPERATION_BRIDGE_EXECUTION_CHECKPOINT_INVALID, error=str(exc)
        )
    if persisted is not None:
        if isinstance(persisted, TtsOperationBridgeResult):
            return TtsOperationBridgeExecutionOutcome(
                TTS_OPERATION_BRIDGE_EXECUTION_COMPLETED, result=persisted
            )
        if not isinstance(persisted, TtsOperationBridgeCommand):
            return TtsOperationBridgeExecutionOutcome(
                TTS_OPERATION_BRIDGE_EXECUTION_CHECKPOINT_INVALID,
                error="checkpoint is not a command or result",
            )
        return TtsOperationBridgeExecutionOutcome(
            TTS_OPERATION_BRIDGE_EXECUTION_INDETERMINATE_PRIOR_ATTEMPT,
            error=("checkpoint command matches supplied command"
                   if persisted == command else "checkpoint command conflicts with supplied command"),
        )

    try:
        checkpoint_store.save_command(command)
    except Exception as exc:
        return TtsOperationBridgeExecutionOutcome(
            TTS_OPERATION_BRIDGE_EXECUTION_COMMAND_SAVE_FAILED, error=str(exc)
        )
    try:
        result = bridge(
            gateway,
            command,
            submission_transport=submission_transport,
            status_transport=status_transport,
            artifact_transport=artifact_transport,
            **bridge_dependencies,
        )
    except Exception as exc:
        return TtsOperationBridgeExecutionOutcome(
            TTS_OPERATION_BRIDGE_EXECUTION_BRIDGE_FAILED, error=str(exc)
        )
    if type(result) is not TtsOperationBridgeResult:
        return TtsOperationBridgeExecutionOutcome(
            TTS_OPERATION_BRIDGE_EXECUTION_BRIDGE_FAILED,
            error="bridge returned an invalid result",
        )
    try:
        checkpoint_store.save_result(result)
    except Exception as exc:
        return TtsOperationBridgeExecutionOutcome(
            TTS_OPERATION_BRIDGE_EXECUTION_RESULT_SAVE_FAILED, error=str(exc)
        )
    return TtsOperationBridgeExecutionOutcome(
        TTS_OPERATION_BRIDGE_EXECUTION_COMPLETED, result=result
    )


# A concise alias for callers that use the operation's noun as the verb.
run_tts_operation_bridge = execute_tts_operation_bridge
TtsOperationBridgeOutcome = TtsOperationBridgeExecutionOutcome

__all__ = [
    "TTS_OPERATION_BRIDGE_EXECUTION_COMPLETED",
    "TTS_OPERATION_BRIDGE_EXECUTION_INDETERMINATE_PRIOR_ATTEMPT",
    "TTS_OPERATION_BRIDGE_EXECUTION_CHECKPOINT_INVALID",
    "TTS_OPERATION_BRIDGE_EXECUTION_COMMAND_SAVE_FAILED",
    "TTS_OPERATION_BRIDGE_EXECUTION_BRIDGE_FAILED",
    "TTS_OPERATION_BRIDGE_EXECUTION_RESULT_SAVE_FAILED",
    "TtsOperationBridgeExecutionOutcome",
    "TtsOperationBridgeOutcome",
    "execute_tts_operation_bridge",
    "run_tts_operation_bridge",
]
