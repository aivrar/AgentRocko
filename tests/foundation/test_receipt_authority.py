"""Focused tests for the durable receipt authority slice."""

from __future__ import annotations

import sys
from pathlib import Path

from dataclasses import FrozenInstanceError
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.receipt_authority import (
    RECEIPT_AUTHORITY_SCHEMA_VERSION,
    RECEIPT_LOOKUP_FAILED,
    RECEIPT_LOOKUP_MISSING,
    RECEIPT_LOOKUP_SUCCESS,
    admit_receipt,
    from_dict as receipt_authority_from_dict,
    to_dict as receipt_authority_to_dict,
    lookup_receipt,
    validate_receipt_authority_record,
)
from agent_rocko.contract_spine import RECEIPT_IDENTITY_SCHEMA_VERSION, ReceiptIdentity


def _receipt(receipt_id: str) -> ReceiptIdentity:
    return ReceiptIdentity(
        schema_version=RECEIPT_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id="operation-1",
        job_id="job-1",
        receipt_id=receipt_id,
    )


def _record(
    *,
    receipt: ReceiptIdentity,
    command: str = "python -m pytest tests/foundation -q",
    exit_code: int = 0,
    watched_paths=(
        "src/agent_rocko/verification_authority.py",
        "src/agent_rocko/work_path.py",
        "src/agent_rocko/verification_authority.py",
    ),
    owned_paths=("src/agent_rocko", "src/agent_rocko"),
) -> dict[str, object]:
    return {
        "schema_version": RECEIPT_AUTHORITY_SCHEMA_VERSION,
        "receipt": receipt.as_dict(),
        "command": command,
        "exit_code": exit_code,
        "watched_paths": list(watched_paths),
        "owned_paths": list(owned_paths),
    }


def test_admit_receipt_canonicalizes_and_deduplicates_paths():
    state, rejection = admit_receipt({}, _record(receipt=_receipt("receipt-1")))

    assert rejection is None
    assert state is not None
    record = state.records[0]
    assert record.watched_paths == (
        "src/agent_rocko/verification_authority.py",
        "src/agent_rocko/work_path.py",
    )
    assert record.owned_paths == ("src/agent_rocko",)


def test_receipt_authority_state_is_immutable():
    state, rejection = admit_receipt({}, _record(receipt=_receipt("receipt-immutability")))

    assert rejection is None
    assert state is not None
    with pytest.raises(FrozenInstanceError):
        state.records = ()  # type: ignore[misc]


def test_conflicting_receipt_reuse_rejected_without_state_mutation():
    base_state, _ = admit_receipt({}, _record(receipt=_receipt("receipt-2")))
    before = receipt_authority_to_dict(base_state)

    next_state, rejection = admit_receipt(
        base_state,
        _record(receipt=_receipt("receipt-2"), command="different"),
    )
    assert next_state is None
    assert rejection is not None
    assert rejection.state == base_state
    assert "already exists" in rejection.issues[0]
    assert receipt_authority_to_dict(base_state) == before


def test_admit_receipt_requires_nonempty_watched_paths():
    state, rejection = admit_receipt(
        {},
        _record(
            receipt=_receipt("receipt-empty-watch"),
            watched_paths=(),
            owned_paths=("src/agent_rocko",),
        ),
    )

    assert state is None
    assert rejection is not None
    assert any("watched_paths: must not be empty" in issue for issue in rejection.issues)


def test_admit_receipt_rejects_out_of_scope_paths():
    state, rejection = admit_receipt(
        {},
        _record(
            receipt=_receipt("receipt-out-of-scope"),
            watched_paths=("tests/foundation/test_receipt_authority.py",),
            owned_paths=("src/agent_rocko",),
        ),
    )

    assert state is None
    assert rejection is not None
    assert "outside ownership scope" in rejection.issues[0]


def test_lookup_distinguishes_receipt_outcomes():
    state, _ = admit_receipt({}, _record(receipt=_receipt("receipt-ok"), exit_code=0))
    state, _ = admit_receipt(
        state,
        _record(receipt=_receipt("receipt-fail"), exit_code=1),
    )

    assert lookup_receipt(state, _receipt("receipt-ok")) == RECEIPT_LOOKUP_SUCCESS
    assert lookup_receipt(state, _receipt("receipt-fail")) == RECEIPT_LOOKUP_FAILED
    assert (
        lookup_receipt(state, _receipt("receipt-missing")) == RECEIPT_LOOKUP_MISSING
    )


def test_validate_record_and_state_round_trip() -> None:
    payload = _record(receipt=_receipt("receipt-roundtrip"))
    issues = validate_receipt_authority_record(payload)
    assert issues == ()
    state, rejection = admit_receipt({}, payload)

    assert rejection is None
    assert state is not None
    serialized = receipt_authority_to_dict(state)
    restored = receipt_authority_from_dict(serialized)
    assert restored == state
    assert restored.to_json() == state.to_json()
