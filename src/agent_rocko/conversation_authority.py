"""Deterministic ordinary-chat session authority.

This module is intentionally pure: all transitions are deterministic and side-effect
free. It models a small conversational lifecycle for ``SessionIdentity`` and
returns structured rejections containing spine ``ErrorIdentity`` values.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .contract_spine import (
    ErrorIdentity,
    EventIdentity,
    SessionIdentity,
    validate_event_identity,
    validate_session_identity,
)

CONVERSATION_SESSION_STATES = ("idle", "active", "awaiting_reply", "ended", "failed")

ConversationAction = {
    "start",
    "user_message",
    "notification_message",
    "assistant_message",
    "turn_cancelled",
    "turn_failed",
    "close",
    "fail",
}

TRANSITION_SUCCESSOR: dict[str, dict[str, str]] = {
    "start": {
        "idle": "active",
    },
    "user_message": {
        "active": "awaiting_reply",
    },
    "notification_message": {
        "active": "awaiting_reply",
    },
    "assistant_message": {
        "awaiting_reply": "active",
    },
    "turn_cancelled": {
        "awaiting_reply": "active",
    },
    "turn_failed": {
        "awaiting_reply": "active",
    },
    "close": {
        "active": "ended",
        "awaiting_reply": "ended",
    },
    "fail": {
        "active": "failed",
        "awaiting_reply": "failed",
        "idle": "failed",
    },
}


_EVENT_ALIAS = {
    "start": "start",
    "open": "start",
    "begin": "start",
    "user_message": "user_message",
    "notification_message": "notification_message",
    "user": "user_message",
    "message": "user_message",
    "user_turn": "user_message",
    "assistant_message": "assistant_message",
    "assistant": "assistant_message",
    "assistant_turn": "assistant_message",
    "assistant_reply": "assistant_message",
    "turn_cancelled": "turn_cancelled",
    "cancel_reply": "turn_cancelled",
    "reply_cancelled": "turn_cancelled",
    "turn_failed": "turn_failed",
    "reply_failed": "turn_failed",
    "assistant_error": "turn_failed",
    "close": "close",
    "end": "close",
    "done": "close",
    "close_session": "close",
    "finish": "close",
    "fail": "fail",
    "error": "fail",
    "abort": "fail",
    "cancel": "fail",
}


_ILLEGAL_TRANSITION_ERROR = 100
_INVALID_EVENT_ERROR = 101
_INVALID_STATE_ERROR = 102


@dataclass(frozen=True)
class ConversationAuthorityState:
    """Pure immutable state for ordinary-chat session authority."""

    session: SessionIdentity
    status: str = "idle"
    version: int = 1
    steps: int = 0

    def __post_init__(self) -> None:
        issues = validate_session_identity(self.session)
        if issues:
            raise ValueError("; ".join(issues))
        if self.status not in CONVERSATION_SESSION_STATES:
            raise ValueError(f"status: unknown conversation state {self.status}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "session": self.session.as_dict(),
            "status": self.status,
            "version": self.version,
            "steps": self.steps,
        }

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any] | ConversationAuthorityState
    ) -> "ConversationAuthorityState":
        if isinstance(value, ConversationAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be a ConversationAuthorityState or mapping")

        issues = validate_session_identity(value.get("session"))
        if issues:
            raise TypeError(f"session: {'; '.join(issues)}")

        status = value.get("status", "idle")
        if status not in CONVERSATION_SESSION_STATES:
            raise ValueError(f"status: unknown conversation state {status}")

        session = SessionIdentity(**value["session"])
        return cls(
            session=session,
            status=status,
            version=value.get("version", 1),
            steps=value.get("steps", 0),
        )


@dataclass(frozen=True)
class ConversationAuthorityRejection:
    """Structured rejection for deterministic illegal transitions."""

    state: ConversationAuthorityState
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
    value: ConversationAuthorityState | Mapping[str, Any]
) -> ConversationAuthorityState:
    if isinstance(value, ConversationAuthorityState):
        return value
    return ConversationAuthorityState.from_dict(value)


def _coerce_event(
    value: EventIdentity | Mapping[str, Any] | str,
) -> str:
    """Return the normalized action key from event input."""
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
    normalized = _EVENT_ALIAS.get(event_id)
    if normalized is None:
        raise ValueError(f"event_id: unknown event '{event_id}'")
    return normalized


def _error(
    *,
    state: ConversationAuthorityState,
    code: int,
    issues: Sequence[str],
) -> ConversationAuthorityRejection:
    return ConversationAuthorityRejection(
        state=state,
        error=ErrorIdentity(
            service_id=state.session.service_id,
            error_code=code,
            context_id=state.session.session_id,
        ),
        issues=tuple(issues),
    )


def apply_session_event(
    state: ConversationAuthorityState | Mapping[str, Any],
    event: EventIdentity | Mapping[str, Any] | str,
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Return the next state for a legal event or a structured rejection."""
    normalized_state = _coerce_state(state)
    try:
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

    if action == "fail" and normalized_state.status in {"ended", "failed"}:
        return None, _error(
            state=normalized_state,
            code=_INVALID_STATE_ERROR,
            issues=(f"status={normalized_state.status}", "terminal_state_immutable"),
        )

    next_state = ConversationAuthorityState(
        session=normalized_state.session,
        status=next_status,
        version=normalized_state.version,
        steps=normalized_state.steps + 1,
    )
    return next_state, None


def start_session(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Start an ordinary-chat session."""
    return apply_session_event(state, "start")


def user_message(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Record a user message and move to waiting for assistant reply."""
    return apply_session_event(state, "user_message")


def notification_message(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Begin a reply to a completion notification without recording a user action."""
    return apply_session_event(state, "notification_message")


def assistant_message(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Record assistant response completion."""
    return apply_session_event(state, "assistant_message")


def cancel_turn(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Return an interrupted assistant turn to the active session state."""
    return apply_session_event(state, "turn_cancelled")


def fail_turn(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Return a failed assistant turn to active without killing the session."""
    return apply_session_event(state, "turn_failed")


def end_session(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """End an active chat session."""
    return apply_session_event(state, "close")


def fail_session(
    state: ConversationAuthorityState | Mapping[str, Any]
) -> tuple[ConversationAuthorityState, None] | tuple[None, ConversationAuthorityRejection]:
    """Force a terminal failure transition."""
    return apply_session_event(state, "fail")
