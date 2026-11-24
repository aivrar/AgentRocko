"""Deterministic durable-operation authority.

This module is intentionally pure: all transitions are deterministic and
side-effect free. It models a durable-operation lifecycle for
``OperationIdentity`` and returns structured rejections containing spine
``ErrorIdentity`` values.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .contract_spine import (
    ErrorIdentity,
    EventIdentity,
    OperationIdentity,
    ReceiptIdentity,
    validate_event_identity,
    validate_operation_identity,
    validate_receipt_identity,
)

OPERATION_STATES = (
    "planning",
    "ready",
    "running",
    "paused",
    "reviewing",
    "completed",
    "stopped",
)

OperationAction = {
    "plan",
    "ready",
    "run",
    "pause",
    "resume",
    "review",
    "complete",
    "stop",
}

TRANSITION_SUCCESSOR: dict[str, dict[str, str]] = {
    "plan": {
        "planning": "planning",
        "ready": "planning",
    },
    "ready": {
        "planning": "ready",
    },
    "run": {
        "ready": "running",
    },
    "pause": {
        "running": "paused",
        "reviewing": "paused",
    },
    "resume": {
        "paused": "running",
    },
    "review": {
        "paused": "reviewing",
        "running": "reviewing",
    },
    "complete": {
        "running": "completed",
        "reviewing": "completed",
        "paused": "completed",
    },
    "stop": {
        "planning": "stopped",
        "ready": "stopped",
        "running": "stopped",
        "paused": "stopped",
        "reviewing": "stopped",
    },
}

_ACTION_ALIAS = {
    "plan": "plan",
    "initialize": "plan",
    "init": "plan",
    "prepare": "plan",
    "ready": "ready",
    "set_ready": "ready",
    "set_ready_state": "ready",
    "run": "run",
    "start": "run",
    "begin": "run",
    "pause": "pause",
    "hold": "pause",
    "suspend": "pause",
    "resume": "resume",
    "unpause": "resume",
    "review": "review",
    "reviewing": "review",
    "complete": "complete",
    "finish": "complete",
    "done": "complete",
    "stop": "stop",
    "halt": "stop",
    "abort": "stop",
    "cancel": "stop",
}

_ILLEGAL_TRANSITION_ERROR = 200
_INVALID_EVENT_ERROR = 201
_INVALID_STATE_ERROR = 202


@dataclass(frozen=True)
class OperationAuthorityState:
    """Pure immutable state for durable-operation authority."""

    operation: OperationIdentity
    status: str = "planning"
    version: int = 1
    steps: int = 0
    completion_receipt: ReceiptIdentity | None = None

    def __post_init__(self) -> None:
        issues = validate_operation_identity(self.operation)
        if issues:
            raise ValueError("; ".join(issues))
        if self.status not in OPERATION_STATES:
            raise ValueError(f"status: unknown operation state {self.status}")
        if not isinstance(self.version, int) or self.version < 1:
            raise ValueError("version: must be a positive integer")
        if not isinstance(self.steps, int) or self.steps < 0:
            raise ValueError("steps: must be a non-negative integer")
        if self.completion_receipt is not None:
            receipt_issues = validate_receipt_identity(self.completion_receipt)
            if receipt_issues:
                raise ValueError("; ".join(receipt_issues))
            _require_matching_receipt_context(self.operation, self.completion_receipt)
        if self.status == "completed" and self.completion_receipt is None:
            raise ValueError("completion_receipt: required when status is completed")
        if self.status != "completed" and self.completion_receipt is not None:
            raise ValueError(
                "completion_receipt: allowed only when status is completed"
            )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "operation": self.operation.as_dict(),
            "status": self.status,
            "version": self.version,
            "steps": self.steps,
        }
        if self.completion_receipt is not None:
            payload["completion_receipt"] = self.completion_receipt.as_dict()
        return payload

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | "OperationAuthorityState"
    ) -> "OperationAuthorityState":
        if isinstance(value, OperationAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be an OperationAuthorityState or mapping")

        issues = validate_operation_identity(value.get("operation"))
        if issues:
            raise TypeError(f"operation: {'; '.join(issues)}")

        operation = OperationIdentity(**value["operation"])
        status = value.get("status", "planning")
        if status not in OPERATION_STATES:
            raise ValueError(f"status: unknown operation state {status}")

        payload_receipt = value.get("completion_receipt")
        if payload_receipt is not None:
            issues = validate_receipt_identity(payload_receipt)
            if issues:
                raise TypeError(f"completion_receipt: {'; '.join(issues)}")
            completion_receipt = ReceiptIdentity(**payload_receipt)
        else:
            completion_receipt = None

        return cls(
            operation=operation,
            status=status,
            version=value.get("version", 1),
            steps=value.get("steps", 0),
            completion_receipt=completion_receipt,
        )


@dataclass(frozen=True)
class OperationAuthorityRejection:
    """Structured rejection for deterministic illegal transitions."""

    state: OperationAuthorityState
    error: ErrorIdentity
    issues: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "state": self.state.to_dict(),
            "error": self.error.to_dict(),
            "issues": list(self.issues),
        }


def _coerce_state(
    value: OperationAuthorityState | Mapping[str, Any]
) -> OperationAuthorityState:
    if isinstance(value, OperationAuthorityState):
        return value
    return OperationAuthorityState.from_dict(value)


def _coerce_event(
    value: EventIdentity | Mapping[str, Any] | str
) -> str:
    """Return normalized operation action from event identity or event id."""
    if isinstance(value, str):
        event_id = value
    elif isinstance(value, EventIdentity):
        event_id = value.event_id
    elif isinstance(value, Mapping):
        event_payload = value
        issues = validate_event_identity(event_payload)
        if issues:
            raise ValueError("; ".join(issues))
        event_id = str(event_payload.get("event_id"))
    else:
        raise TypeError("event must be an EventIdentity, event-id string, or mapping")

    normalized = _ACTION_ALIAS.get(event_id)
    if normalized is None:
        raise ValueError(f"event_id: unknown event '{event_id}'")
    return normalized


def _coerce_receipt(
    value: ReceiptIdentity | Mapping[str, Any]
) -> ReceiptIdentity:
    if isinstance(value, ReceiptIdentity):
        payload = value.as_dict()
    elif isinstance(value, Mapping):
        payload = ReceiptIdentity(**dict(value)).as_dict()
    else:
        raise TypeError("receipt must be a ReceiptIdentity or mapping")
    issues = validate_receipt_identity(payload)
    if issues:
        raise ValueError("; ".join(issues))
    return ReceiptIdentity(**payload)


def _require_matching_receipt_context(
    operation: OperationIdentity,
    receipt: ReceiptIdentity,
) -> None:
    """Require a receipt to belong to the exact operation identity context."""
    fields = ("service_id", "build_id", "instance_id", "session_id", "operation_id")
    mismatched = [
        field
        for field in fields
        if getattr(receipt, field) != getattr(operation, field)
    ]
    if mismatched:
        raise ValueError(
            "receipt context does not match authority operation: "
            + ", ".join(mismatched)
        )


def _require_matching_operation_context(
    state: OperationAuthorityState, event: EventIdentity | Mapping[str, Any] | str
) -> None:
    if not isinstance(event, (EventIdentity, Mapping)):
        return
    if isinstance(event, EventIdentity):
        if event.operation_id != state.operation.operation_id:
            raise ValueError("event operation_id does not match authority operation")
        return
    event_operation_id = event.get("operation_id")
    if event_operation_id is not None and event_operation_id != state.operation.operation_id:
        raise ValueError("event operation_id does not match authority operation")


def _error(
    *,
    state: OperationAuthorityState,
    code: int,
    issues: Sequence[str],
) -> OperationAuthorityRejection:
    return OperationAuthorityRejection(
        state=state,
        error=ErrorIdentity(
            service_id=state.operation.service_id,
            error_code=code,
            context_id=state.operation.operation_id,
        ),
        issues=tuple(issues),
    )

def apply_operation_event(
    state: OperationAuthorityState | Mapping[str, Any],
    event: EventIdentity | Mapping[str, Any] | str,
    *,
    completion_receipt: ReceiptIdentity | Mapping[str, Any] | None = None,
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Return the next state for a legal event or a structured rejection."""
    normalized_state = _coerce_state(state)

    try:
        _require_matching_operation_context(normalized_state, event)
        action = _coerce_event(event)
    except (TypeError, ValueError) as exc:
        return None, _error(
            state=normalized_state,
            code=_INVALID_EVENT_ERROR,
            issues=(str(exc),),
        )

    next_status = TRANSITION_SUCCESSOR.get(action, {}).get(normalized_state.status)
    if next_status is None:
        return None, _error(
            state=normalized_state,
            code=_ILLEGAL_TRANSITION_ERROR,
            issues=(
                f"status={normalized_state.status}",
                f"action={action}",
                "transition_not_allowed",
            ),
        )

    if normalized_state.status in {"completed", "stopped"}:
        return None, _error(
            state=normalized_state,
            code=_INVALID_STATE_ERROR,
            issues=(f"status={normalized_state.status}", "terminal_state_immutable",),
        )

    next_receipt = normalized_state.completion_receipt
    if action == "complete":
        if completion_receipt is None:
            return None, _error(
                state=normalized_state,
                code=_INVALID_EVENT_ERROR,
                issues=("completion_receipt: required for complete",),
            )
        try:
            next_receipt = _coerce_receipt(completion_receipt)
        except (TypeError, ValueError) as exc:
            return None, _error(
                state=normalized_state,
                code=_INVALID_EVENT_ERROR,
                issues=(str(exc),),
            )
        try:
            _require_matching_receipt_context(
                normalized_state.operation,
                next_receipt,
            )
        except ValueError as exc:
            return None, _error(
                state=normalized_state,
                code=_INVALID_EVENT_ERROR,
                issues=(str(exc),),
            )

    next_state = OperationAuthorityState(
        operation=normalized_state.operation,
        status=next_status,
        version=normalized_state.version,
        steps=normalized_state.steps + 1,
        completion_receipt=next_receipt,
    )
    return next_state, None


def plan(
    state: OperationAuthorityState | Mapping[str, Any]
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Move or return to planning."""
    return apply_operation_event(state, "plan")


def ready(
    state: OperationAuthorityState | Mapping[str, Any]
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Move from planning to ready."""
    return apply_operation_event(state, "ready")


def run(
    state: OperationAuthorityState | Mapping[str, Any]
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Move from ready to running."""
    return apply_operation_event(state, "run")


def pause(
    state: OperationAuthorityState | Mapping[str, Any]
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Pause a running or reviewing operation."""
    return apply_operation_event(state, "pause")


def resume(
    state: OperationAuthorityState | Mapping[str, Any]
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Resume a paused operation."""
    return apply_operation_event(state, "resume")


def review(
    state: OperationAuthorityState | Mapping[str, Any]
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Move into review state."""
    return apply_operation_event(state, "review")


def complete(
    state: OperationAuthorityState | Mapping[str, Any],
    receipt: ReceiptIdentity | Mapping[str, Any] | None = None,
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Complete a running, reviewing, or paused operation."""
    return apply_operation_event(
        state,
        "complete",
        completion_receipt=receipt,
    )


def stop(
    state: OperationAuthorityState | Mapping[str, Any]
) -> tuple[OperationAuthorityState, None] | tuple[None, OperationAuthorityRejection]:
    """Stop any non-terminal operation."""
    return apply_operation_event(state, "stop")
