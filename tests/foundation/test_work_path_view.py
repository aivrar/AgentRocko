"""Tests for rendering frozen work-path state in view format."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import OPERATION_IDENTITY_SCHEMA_VERSION
from agent_rocko.receipt_authority import RECEIPT_AUTHORITY_SCHEMA_VERSION
from agent_rocko.contract_spine import RECEIPT_IDENTITY_SCHEMA_VERSION
from agent_rocko.receipt_authority import ReceiptAuthorityState
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION
from agent_rocko.contract_spine import OperationIdentity
from agent_rocko.contract_spine import ReceiptIdentity
from agent_rocko.review_authority import ReviewVerdict
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.receipt_authority import admit_receipt
from agent_rocko.assignment_authority import AssignmentClaim

import agent_rocko.work_path as work_path
import agent_rocko.work_path_view as work_path_view


def _session() -> SessionIdentity:
    return SessionIdentity(
        schema_version=SESSION_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
    )


def _operation() -> OperationIdentity:
    return OperationIdentity(
        schema_version=OPERATION_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id="operation-1",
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


def _successful_verification() -> dict[str, object]:
    return {
        "receipt": _receipt().as_dict(),
        "command": "python -m pytest -q",
        "exit_code": 0,
        "watched_paths": ["src/agent_rocko/work_path.py"],
        "owned_paths": ["src/agent_rocko"],
    }


def _receipt_record() -> dict[str, object]:
    return {
        "schema_version": RECEIPT_AUTHORITY_SCHEMA_VERSION,
        "receipt": _receipt().as_dict(),
        "command": "python -m pytest -q",
        "exit_code": 0,
        "watched_paths": ["src/agent_rocko/work_path.py"],
        "owned_paths": ["src/agent_rocko"],
    }


def _receipt_authority_state() -> ReceiptAuthorityState:
    state, rejection = admit_receipt(ReceiptAuthorityState(), _receipt_record())
    assert rejection is None
    assert state is not None
    return state


def _completed_path() -> work_path.FrozenWorkPath:
    path = work_path.FrozenWorkPath(receipt_authority=_receipt_authority_state())
    path, rejection = path.walk_chat(_session())
    assert rejection is None

    inspection_paths = ("tests/foundation", "src/agent_rocko")
    path, rejection = path.walk_inspect(inspection_paths)
    assert rejection is None

    path, rejection = path.walk_work(_operation())
    assert rejection is None

    path, rejection = path.run_operation()
    assert rejection is None

    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(
            assignment_id="assignment-1",
            role="worker",
            owned_paths=("src/agent_rocko",),
        )
    )
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-1", ("src/agent_rocko/work_path.py",), "evidence-receipt-1"
    )
    assert rejection is None
    path, rejection = path.record_verification(_successful_verification())
    assert rejection is None
    path, rejection = path.review()
    assert rejection is None
    assert path.worker_identity is not None
    assert path.assignment.claims
    assert path.verification is not None
    path, rejection = path.record_review_verdict(
        ReviewVerdict(
            reviewer_identity="reviewer:independent-1",
            worker_identity=path.worker_identity,
            assignment_id=next(iter(path.assignment.claims.values())).assignment_id,
            verification_receipt_id=path.verification.receipt.receipt_id,
            verdict="approved",
            evidence_ids=tuple(path.evidence.evidence_records),
        )
    )
    assert rejection is None

    path, rejection = path.walk_receipt(_receipt())
    assert rejection is None

    return path


def _completed_render() -> dict[str, object]:
    return work_path_view.render(_completed_path().to_dict())


def test_render_completed_path_exposes_session_status_inspection_paths_and_receipt_ids():
    rendered = _completed_render()

    assert rendered["session"] == _session().as_dict()
    assert rendered["operation_status"] == "completed"
    assert rendered["inspection_paths"] == ["tests/foundation", "src/agent_rocko"]
    assert rendered["receipt_ids"] == [_receipt().receipt_id]


def test_render_reloaded_path_preserves_receipt_ids():
    rendered_original = _completed_render()
    dump = work_path.to_dict(_completed_path())
    reloaded = work_path.from_dict(dump)
    rendered_reloaded = work_path_view.render(work_path.to_dict(reloaded))

    assert rendered_reloaded["receipt_ids"] == rendered_original["receipt_ids"]


def test_render_from_verification_dict_prefers_authoritative_receipt_id():
    completed = _completed_path()
    payload = completed.to_dict()
    payload.pop("receipt_ids", None)
    payload.pop("completion_receipt", None)

    rendered = work_path_view.render(payload)

    assert rendered["receipt_ids"] == [_receipt().receipt_id]


def test_render_incomplete_object_does_not_treat_complete_method_as_state():
    rendered = work_path_view.render(work_path.FrozenWorkPath())

    assert rendered["operation_status"] == "idle"
    assert rendered["receipt_ids"] is None
    assert rendered["can_continue_after_reload"]


def test_render_completed_object_reads_nested_session_assignment_and_receipt():
    completed = _completed_path()

    rendered = work_path_view.render(completed)

    assert rendered["session"] == _session().as_dict()
    assert rendered["operation_status"] == "completed"
    assert rendered["assignment"] == completed.assignment.to_dict()
    assert rendered["receipt_ids"] == ["receipt-1"]
    assert not rendered["can_continue_after_reload"]
