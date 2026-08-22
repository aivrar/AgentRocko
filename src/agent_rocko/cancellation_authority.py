"""Deterministic cancellation authority with immutable state transitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

CANCELLATION_STATES = (
    "active",
    "running",
    "reviewing",
    "paused",
    "completed",
    "cancelled",
)

TERMINAL_STATES = ("completed", "cancelled")


@dataclass(frozen=True)
class CancellationAuthorityState:
    """Pure immutable cancellation lifecycle state."""

    status: str = "active"

    def __post_init__(self) -> None:
        if self.status not in CANCELLATION_STATES:
            raise ValueError(f"status: unknown cancellation state {self.status}")

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status}

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | "CancellationAuthorityState"
    ) -> "CancellationAuthorityState":
        if isinstance(value, CancellationAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be a CancellationAuthorityState or mapping")
        status = value.get("status", "active")
        return cls(status=status)


@dataclass(frozen=True)
class CancellationAuthorityRejection:
    """Structured rejection object for illegal cancellation transitions."""

    state: CancellationAuthorityState
    issues: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "state": self.state.to_dict(),
            "issues": list(self.issues),
        }


def to_dict(
    value: CancellationAuthorityState | Mapping[str, Any],
) -> dict[str, Any]:
    return _coerce_state(value).to_dict()


def from_dict(
    value: Mapping[str, Any] | CancellationAuthorityState,
) -> CancellationAuthorityState:
    return CancellationAuthorityState.from_dict(value)


def cancel(
    state: CancellationAuthorityState | Mapping[str, Any],
    action: str = "cancel",
) -> tuple[CancellationAuthorityState, None] | tuple[None, CancellationAuthorityRejection]:
    """Cancel from running, reviewing, or paused states."""
    normalized = _coerce_state(state)
    try:
        normalized_action = _coerce_cancel_action(action)
    except (TypeError, ValueError) as exc:
        return None, CancellationAuthorityRejection(
            state=normalized,
            issues=(str(exc),),
        )

    if normalized_action not in {"cancel"}:
        return None, CancellationAuthorityRejection(
            state=normalized,
            issues=(f"action={normalized_action}", "unknown_cancel_action"),
        )

    if normalized.status in TERMINAL_STATES:
        return None, CancellationAuthorityRejection(
            state=normalized,
            issues=(
                f"status={normalized.status}",
                "terminal_state_immutable",
            ),
        )

    if normalized.status not in {"running", "reviewing", "paused"}:
        return None, CancellationAuthorityRejection(
            state=normalized,
            issues=(
                f"status={normalized.status}",
                "transition_not_allowed",
                f"action={normalized_action}",
            ),
        )

    return CancellationAuthorityState(status="cancelled"), None


def complete(
    state: CancellationAuthorityState | Mapping[str, Any]
) -> tuple[CancellationAuthorityState, None] | tuple[None, CancellationAuthorityRejection]:
    """Complete a running, reviewing, or paused state."""
    normalized = _coerce_state(state)

    if normalized.status == "cancelled":
        return None, CancellationAuthorityRejection(
            state=normalized,
            issues=("status=cancelled", "terminal_state_immutable"),
        )

    if normalized.status not in {"running", "reviewing", "paused"}:
        return None, CancellationAuthorityRejection(
            state=normalized,
            issues=(
                f"status={normalized.status}",
                "transition_not_allowed",
            ),
        )

    return CancellationAuthorityState(status="completed"), None


def _coerce_state(
    value: CancellationAuthorityState | Mapping[str, Any]
) -> CancellationAuthorityState:
    if isinstance(value, CancellationAuthorityState):
        return value
    return CancellationAuthorityState.from_dict(value)


def _coerce_cancel_action(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("action: must be a string")
    normalized = value.strip().lower()
    if normalized not in {"cancel", "abort", "stop"}:
        raise ValueError(f"action: unknown cancel action '{value}'")
    return "cancel"
