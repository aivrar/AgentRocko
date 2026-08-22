"""Tests for immutable cancellation authority transitions."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import agent_rocko.cancellation_authority as cancellation_authority


def _state(*, status: str = "active") -> cancellation_authority.CancellationAuthorityState:
    return cancellation_authority.CancellationAuthorityState(status=status)


def test_cancel_from_running_is_legal():
    state = _state(status="running")

    next_state, rejection = cancellation_authority.cancel(state)

    assert rejection is None
    assert next_state is not None
    assert next_state.status == "cancelled"


def test_rejected_complete_after_cancel_is_terminal_and_preserves_state():
    cancelled, _ = cancellation_authority.cancel(_state(status="running"))
    assert cancelled is not None

    completed, rejection = cancellation_authority.complete(cancelled)

    assert completed is None
    assert isinstance(rejection, cancellation_authority.CancellationAuthorityRejection)
    assert rejection.state == cancelled
    assert "terminal_state_immutable" in rejection.issues


def test_illegal_cancel_leaves_state_unchanged():
    state = _state(status="active")

    next_state, rejection = cancellation_authority.cancel(state)

    assert next_state is None
    assert isinstance(rejection, cancellation_authority.CancellationAuthorityRejection)
    assert rejection.state == state
    assert rejection.state.status == "active"
    assert "transition_not_allowed" in rejection.issues
