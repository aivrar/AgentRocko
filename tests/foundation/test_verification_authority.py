"""Focused direct tests for deterministic verification authority records."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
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
from agent_rocko.receipt_authority import (
    RECEIPT_AUTHORITY_SCHEMA_VERSION,
    ReceiptAuthorityState,
    admit_receipt,
)
from agent_rocko.verification_authority import (
    VerificationAuthorityState,
    from_dict,
    to_dict,
    validate_verification_record,
    verify_observation,
)


def _receipt(operation_id: str = "operation-1", receipt_id: str = "receipt-1") -> ReceiptIdentity:
    return ReceiptIdentity(
        schema_version=RECEIPT_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id=operation_id,
        job_id="job-1",
        receipt_id=receipt_id,
    )


def _operation(operation_id: str = "operation-1") -> OperationIdentity:
    return OperationIdentity(
        schema_version=OPERATION_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id=operation_id,
    )


def _observation(
    *,
    command: str = "python -m pytest tests/foundation -q",
    exit_code: int | None = 0,
    watched_paths: tuple[str, ...] | list[str] = ("src/agent_rocko/work_path.py",),
    owned_paths: tuple[str, ...] | list[str] = ("src/agent_rocko",),
    receipt_id: str = "receipt-1",
    operation_id: str = "operation-1",
) -> dict[str, object]:
    return {
        "receipt": _receipt(receipt_id=receipt_id, operation_id=operation_id).as_dict(),
        "command": command,
        "exit_code": exit_code,
        "watched_paths": list(watched_paths),
        "owned_paths": list(owned_paths),
    }


def _receipt_record(
    *,
    receipt: ReceiptIdentity,
    command: str = "python -m pytest tests/foundation -q",
    exit_code: int = 0,
    watched_paths: tuple[str, ...] = ("src/agent_rocko/work_path.py",),
    owned_paths: tuple[str, ...] = ("src/agent_rocko",),
) -> dict[str, object]:
    return {
        "schema_version": RECEIPT_AUTHORITY_SCHEMA_VERSION,
        "receipt": receipt.as_dict(),
        "command": command,
        "exit_code": exit_code,
        "watched_paths": list(watched_paths),
        "owned_paths": list(owned_paths),
    }


def _receipt_authority_state(*, receipt: ReceiptIdentity, **overrides: object) -> ReceiptAuthorityState:
    state, rejection = admit_receipt({}, _receipt_record(receipt=receipt, **overrides))
    assert rejection is None
    assert state is not None
    return state


def test_verify_observation_accepts_authoritative_success_and_strips_ephemeral_fields() -> None:
    receipt = _receipt()
    authority_state = _receipt_authority_state(
        receipt=receipt,
        watched_paths=(
            "src/agent_rocko/verification_authority.py",
            "src/agent_rocko/work_path.py",
        ),
        owned_paths=("src/agent_rocko",),
    )

    state, rejection = verify_observation(
        _observation(
            watched_paths=[
                "src/agent_rocko/verification_authority.py",
                "src/agent_rocko/work_path.py",
                "src/agent_rocko/work_path.py",
            ],
        ),
        receipt_authority=authority_state,
        operation=_operation(),
    )

    assert rejection is None
    assert state is not None
    assert state.receipt == receipt
    assert state.to_dict() == {
        "schema_version": 1,
        "receipt": receipt.as_dict(),
    }
    assert from_dict(state.to_dict()) == state
    assert VerificationAuthorityState.from_json(state.to_json()) == state


def test_verify_observation_rejects_missing_receipt() -> None:
    state, rejection = verify_observation(
        _observation(),
        receipt_authority=ReceiptAuthorityState(),
    )

    assert state is None
    assert rejection is not None
    assert any(
        "does not reference a known receipt" in issue for issue in rejection.issues
    )


def test_verify_observation_rejects_forged_success_and_unobserved_outcome() -> None:
    authoritative = _receipt_authority_state(
        receipt=_receipt(receipt_id="receipt-success"),
        exit_code=0,
    )
    state, rejection = verify_observation(
        _observation(exit_code=7, receipt_id="receipt-success"),
        receipt_authority=authoritative,
    )

    assert state is None
    assert rejection is not None
    assert any(
        "must match authoritative receipt exit outcome" in issue
        for issue in rejection.issues
    )

    state, rejection = verify_observation(
        _observation(exit_code=None, receipt_id="receipt-success"),
        receipt_authority=authoritative,
    )

    assert state is None
    assert rejection is not None
    assert any(
        "must match authoritative receipt exit outcome" in issue
        for issue in rejection.issues
    )


def test_verify_observation_rejects_authority_failure() -> None:
    authoritative = _receipt_authority_state(
        receipt=_receipt(receipt_id="receipt-failed"),
        exit_code=11,
    )
    state, rejection = verify_observation(
        _observation(
            exit_code=11,
            receipt_id="receipt-failed",
            command="python -m pytest tests/foundation -q",
        ),
        receipt_authority=authoritative,
    )

    assert state is None
    assert rejection is not None
    assert any("non-zero outcome" in issue for issue in rejection.issues)


def test_verify_observation_rejects_operation_context_mismatch() -> None:
    authority_state = _receipt_authority_state(receipt=_receipt())

    state, rejection = verify_observation(
        _observation(),
        receipt_authority=authority_state,
        operation=_operation("operation-foreign"),
    )

    assert state is None
    assert rejection is not None
    assert any("operation: receipt context does not match" in issue for issue in rejection.issues)


def test_verify_observation_rejects_ownership_mismatch() -> None:
    authority_state = _receipt_authority_state(
        receipt=_receipt(),
        watched_paths=("src/agent_rocko/work_path.py",),
        owned_paths=("src/agent_rocko",),
    )

    state, rejection = verify_observation(
        _observation(
            watched_paths=("src/agent_rocko/work_path.py",),
            owned_paths=("tests/foundation",),
        ),
        receipt_authority=authority_state,
    )

    assert state is None
    assert rejection is not None
    assert any(
        "ownership scope" in issue or "outside ownership scope" in issue
        for issue in rejection.issues
    )


@pytest.mark.parametrize(
    ("observation", "expected_issue"),
    [
        (None, "observation must be a VerificationAuthorityState or mapping"),
        (_observation(command=""), "$.command: must be a nonempty string"),
        (_observation(exit_code=True), "$.exit_code: must be an integer or null"),
        (_observation(watched_paths=()), "$.watched_paths: must not be empty"),
        (
            _observation(owned_paths=()),
            "$.owned_paths: must not be empty",
        ),
    ],
)
def test_verify_observation_rejects_invalid_inputs(
    observation: object, expected_issue: str
) -> None:
    state, rejection = verify_observation(
        observation,  # type: ignore[arg-type]
        receipt_authority=ReceiptAuthorityState(),
    )

    assert state is None
    assert rejection is not None
    assert expected_issue in rejection.issues


def test_accepted_state_is_immutable() -> None:
    authority_state = _receipt_authority_state(receipt=_receipt())
    state, rejection = verify_observation(
        _observation(),
        receipt_authority=authority_state,
    )

    assert rejection is None
    assert state is not None
    with pytest.raises(FrozenInstanceError):
        state.receipt = _receipt(receipt_id="receipt-blocked")  # type: ignore[misc]


def test_verification_serialization_has_no_duplicate_receipt_facts() -> None:
    authority_state = _receipt_authority_state(receipt=_receipt())
    state, rejection = verify_observation(
        _observation(),
        receipt_authority=authority_state,
    )

    assert rejection is None
    assert state is not None
    payload = to_dict(state)
    assert set(payload) == {"schema_version", "receipt"}
    assert payload["receipt"] == _receipt().as_dict()
    round_tripped = from_dict(payload)
    assert round_tripped == state
    assert "command" not in payload
    assert "exit_code" not in payload
    assert "watched_paths" not in payload
    assert "owned_paths" not in payload
    assert validate_verification_record(payload)
