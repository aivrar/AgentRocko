"""Focused tests for the durable operation authority contract."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import (
    OPERATION_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    OperationIdentity,
    ReceiptIdentity,
)
from agent_rocko.operation_authority import (
    OperationAuthorityRejection,
    OperationAuthorityState,
    apply_operation_event,
)
from agent_rocko.operation_authority import complete as complete_operation
from agent_rocko.operation_authority import pause as pause_operation
from agent_rocko.operation_authority import ready as ready_operation
from agent_rocko.operation_authority import resume as resume_operation
from agent_rocko.operation_authority import review as review_operation
from agent_rocko.operation_authority import run as run_operation
from agent_rocko.operation_authority import stop as stop_operation
from agent_rocko.operation_authority import plan as plan_operation

import agent_rocko.operation_authority as operation_authority


def _operation() -> OperationIdentity:
    return OperationIdentity(
        schema_version=OPERATION_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id="operation-1",
    )


def _state(*, status: str = "planning") -> OperationAuthorityState:
    return OperationAuthorityState(
        operation=_operation(),
        status=status,
        completion_receipt=_receipt() if status == "completed" else None,
    )


def _receipt() -> ReceiptIdentity:
    return ReceiptIdentity(
        schema_version=RECEIPT_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id="operation-1",
        job_id="job-1",
        receipt_id="receipt-1",
    )


@pytest.mark.parametrize(
    ("start", "event", "target"),
    [
        ("planning", "initialize", "planning"),
        ("planning", "ready", "ready"),
        ("ready", "start", "running"),
        ("running", "pause", "paused"),
        ("reviewing", "pause", "paused"),
        ("paused", "resume", "running"),
        ("running", "review", "reviewing"),
        ("ready", "stop", "stopped"),
        ("running", "hold", "paused"),
        ("paused", "unpause", "running"),
    ],
)
def test_legal_durable_operation_transition(start: str, event: str, target: str):
    state = _state(status=start)
    if event == "initialize":
        next_state, rejection = plan_operation(state)
    elif event == "ready":
        next_state, rejection = ready_operation(state)
    elif event == "start":
        next_state, rejection = run_operation(state)
    elif event in {"pause", "hold"}:
        next_state, rejection = pause_operation(state)
    elif event in {"resume", "unpause"}:
        next_state, rejection = resume_operation(state)
    elif event == "review":
        next_state, rejection = review_operation(state)
    elif event == "stop":
        next_state, rejection = stop_operation(state)
    else:
        next_state, rejection = apply_operation_event(state, event)

    assert rejection is None
    assert next_state is not None
    assert next_state.status == target
    assert next_state.operation == state.operation
    assert next_state.version == state.version
    assert next_state.steps == state.steps + 1


@pytest.mark.parametrize(
    ("start", "event"),
    [
        ("planning", "run"),
        ("ready", "pause"),
        ("running", "ready"),
        ("planning", "review"),
        ("reviewing", "start"),
        ("running", "plan"),
        ("completed", "run"),
    ],
)
def test_illegal_transition_is_rejected_without_mutating_prior_state(start: str, event: str):
    state = _state(status=start)
    next_state, rejection = apply_operation_event(state, event)

    assert next_state is None
    assert isinstance(rejection, OperationAuthorityRejection)
    assert rejection.state == state
    assert rejection.state.steps == state.steps
    assert "transition_not_allowed" in rejection.issues or "terminal_state_immutable" in rejection.issues
    assert rejection.error.error_code in {
        operation_authority._ILLEGAL_TRANSITION_ERROR,
        operation_authority._INVALID_STATE_ERROR,
    }


def test_complete_requires_completion_receipt():
    state = _state(status="running")

    next_state, rejection = complete_operation(state)

    assert next_state is None
    assert isinstance(rejection, OperationAuthorityRejection)
    assert rejection.state == state
    assert rejection.error.error_code == operation_authority._INVALID_EVENT_ERROR
    assert "completion_receipt: required for complete" in rejection.issues


@pytest.mark.parametrize("status", ["running", "reviewing", "paused"])
def test_complete_with_receipt_is_legal(status: str):
    state = _state(status=status)
    receipt = _receipt()

    next_state, rejection = complete_operation(state, receipt)

    assert rejection is None
    assert next_state is not None
    assert next_state.status == "completed"
    assert next_state.completion_receipt == receipt
    assert next_state.operation == state.operation
    assert next_state.steps == state.steps + 1
    completion_receipt_dict = next_state.to_dict()["completion_receipt"]
    assert completion_receipt_dict == receipt.as_dict()


def test_completed_state_cannot_be_constructed_without_receipt():
    with pytest.raises(ValueError, match="required when status is completed"):
        OperationAuthorityState(operation=_operation(), status="completed")


def test_completion_rejects_receipt_from_different_identity_context():
    state = _state(status="reviewing")
    mismatched = ReceiptIdentity(
        schema_version=RECEIPT_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="different-session",
        operation_id="operation-1",
        job_id="job-1",
        receipt_id="receipt-1",
    )

    next_state, rejection = complete_operation(state, mismatched)

    assert next_state is None
    assert rejection is not None
    assert "receipt context does not match" in rejection.issues[0]


@pytest.mark.parametrize(
    "event",
    [
        "user_message",
        "assistant_message",
        "open",
        "close",
        "fail",
    ],
)
def test_ordinary_chat_events_are_not_accepted_for_operation_authority(event: str):
    state = _state(status="ready")
    next_state, rejection = apply_operation_event(state, event)

    assert next_state is None
    assert isinstance(rejection, OperationAuthorityRejection)
    assert rejection.state == state
    assert rejection.state.steps == state.steps
    assert rejection.error.error_code == operation_authority._INVALID_EVENT_ERROR
    assert rejection.issues == (f"event_id: unknown event '{event}'",)


def test_interleaving_rejected_calls_leaves_state_unchanged_and_recoverable():
    state = _state(status="ready")

    rejected, rejection = apply_operation_event(state, "user_message")
    assert rejected is None
    assert rejection is not None
    assert rejection.state == state

    running, rejection = run_operation(state)
    assert rejection is None
    assert running is not None
    assert running.status == "running"
    assert running.steps == state.steps + 1
