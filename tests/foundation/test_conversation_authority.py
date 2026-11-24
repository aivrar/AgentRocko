"""Focused tests for the ordinary-chat session authority contract."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.conversation_authority import (
    ConversationAuthorityState,
    ConversationAuthorityRejection,
)
from agent_rocko.conversation_authority import apply_session_event

import agent_rocko.conversation_authority as conversation_authority
from agent_rocko.conversation_authority import _ILLEGAL_TRANSITION_ERROR


def _session() -> SessionIdentity:
    return SessionIdentity(
        schema_version=1,
        service_id="tq",
        build_id="build",
        instance_id="inst",
        session_id="session-1",
    )


def _state(*, status: str) -> ConversationAuthorityState:
    return ConversationAuthorityState(session=_session(), status=status)


# ---------------------------------------------------------------------------
# Legal transitions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "event", "target"),
    [
        ("idle", "start", "active"),
        ("idle", "open", "active"),
        ("active", "user_message", "awaiting_reply"),
        ("awaiting_reply", "assistant_message", "active"),
        ("active", "end", "ended"),
        ("awaiting_reply", "close", "ended"),
        ("active", "fail", "failed"),
        ("awaiting_reply", "error", "failed"),
        ("idle", "fail", "failed"),
    ],
)
def test_legal_transition_updates_state(start: str, event: str, target: str):
    state = _state(status=start)
    next_state, rejection = apply_session_event(state, event)

    assert rejection is None
    assert next_state is not None
    assert next_state.status == target
    assert next_state.session == state.session
    assert next_state.version == state.version
    assert next_state.steps == state.steps + 1


def test_session_event_aliases_are_normalized():
    started, rejection = conversation_authority.start_session(_state(status="idle"))
    assert rejection is None
    assert started is not None
    assert started.status == "active"

    awaiting, rejection = conversation_authority.user_message(started)
    assert rejection is None
    assert awaiting is not None
    assert awaiting.status == "awaiting_reply"

    resumed, rejection = conversation_authority.assistant_message(awaiting)
    assert rejection is None
    assert resumed is not None
    assert resumed.status == "active"


# ---------------------------------------------------------------------------
# Illegal transition rejection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "event"),
    [
        ("idle", "assistant_message"),
        ("idle", "user_message"),
        ("active", "start"),
        ("awaiting_reply", "user_message"),
        ("ended", "assistant_message"),
        ("failed", "fail"),
    ],
)
def test_illegal_transition_is_rejected(start: str, event: str):
    state = _state(status=start)
    next_state, rejection = apply_session_event(state, event)

    assert next_state is None
    assert isinstance(rejection, ConversationAuthorityRejection)
    assert rejection.state == state
    assert rejection.state.steps == state.steps
    assert "transition_not_allowed" in rejection.issues
    assert rejection.error.error_code == _ILLEGAL_TRANSITION_ERROR


def test_terminal_state_fail_transition_is_rejected():
    terminal, rejection = apply_session_event(_state(status="failed"), "fail")
    assert terminal is None
    assert rejection is not None
    assert "transition_not_allowed" in rejection.issues
    assert rejection.error.error_code == _ILLEGAL_TRANSITION_ERROR


# ---------------------------------------------------------------------------
# No durable-operation leakage
# ---------------------------------------------------------------------------


def test_rejected_transition_causes_no_state_side_effect():
    started, _ = conversation_authority.start_session(_state(status="idle"))
    rejected, failure = apply_session_event(started, "start")
    assert rejected is None
    assert failure is not None
    assert failure.state == started
    assert failure.state.steps == started.steps
    assert failure.state.status == "active"

    resumed, rejection = conversation_authority.user_message(started)
    assert rejection is None
    assert resumed is not None
    assert resumed.status == "awaiting_reply"
    assert resumed.steps == started.steps + 1


def test_interleaving_rejected_calls_ignores_no_durable_append():
    state = _state(status="idle")
    state, rejection = conversation_authority.start_session(state)
    assert rejection is None
    assert state is not None

    before = state
    reject_state, rejection = apply_session_event(state, "assistant_message")
    assert reject_state is None
    assert rejection is not None
    assert reject_state is None
    assert rejection.state == before

    state, rejection = conversation_authority.end_session(state)
    assert rejection is None
    assert state.status == "ended"
    assert state.steps == before.steps + 1
