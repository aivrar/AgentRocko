"""Focused tests for the Agent-Rocko work-path checkpoint contract."""

from __future__ import annotations

from dataclasses import replace
import sys
from pathlib import Path

import pytest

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
from agent_rocko.receipt_authority import admit_receipt
from agent_rocko.contract_spine import ReceiptIdentity
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.assignment_authority import AssignmentClaim
from agent_rocko.contract_spine import (
    CAPSULE_IDENTITY_SCHEMA_VERSION,
    LIFECYCLE_COMMAND_SCHEMA_VERSION,
    PROCESS_TARGET_SCHEMA_VERSION,
    READINESS_OBSERVATION_SCHEMA_VERSION,
    CapsuleIdentity,
    ErrorIdentity,
    EventIdentity,
    LeaseIdentity,
    LifecycleCommand,
    ProcessTarget,
    ReadinessObservation,
)
from agent_rocko.review_authority import ReviewVerdict

import agent_rocko.work_path as work_path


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


def _receipt_record(
    *,
    receipt: ReceiptIdentity | None = None,
    command: str = "python -m pytest -q",
    exit_code: int = 0,
    watched_paths=(
        "src/agent_rocko/work_path.py",
    ),
    owned_paths=("src/agent_rocko",),
) -> dict[str, object]:
    return {
        "schema_version": RECEIPT_AUTHORITY_SCHEMA_VERSION,
        "receipt": (receipt or _receipt()).as_dict(),
        "command": command,
        "exit_code": exit_code,
        "watched_paths": list(watched_paths),
        "owned_paths": list(owned_paths),
    }


def _verification_observation(
    *,
    receipt: ReceiptIdentity | None = None,
    command: str = "python -m pytest -q",
    exit_code: int = 0,
    watched_paths=(
        "src/agent_rocko/work_path.py",
    ),
    owned_paths=("src/agent_rocko",),
) -> dict[str, object]:
    record = _receipt_record(
        receipt=receipt,
        command=command,
        exit_code=exit_code,
        watched_paths=watched_paths,
        owned_paths=owned_paths,
    )
    return {
        "receipt": record["receipt"],
        "command": record["command"],
        "exit_code": record["exit_code"],
        "watched_paths": record["watched_paths"],
        "owned_paths": record["owned_paths"],
    }


def _receipt_authority_state(
    *records: dict[str, object],
) -> ReceiptAuthorityState:
    state = ReceiptAuthorityState()
    for item in records:
        state, rejection = admit_receipt(state, item)
        assert rejection is None
        assert state is not None
    return state


def _successful_receipt_authority() -> ReceiptAuthorityState:
    return _receipt_authority_state(_receipt_record())


def _successful_verification_state() -> dict[str, object]:
    return {"schema_version": 1, "receipt": _receipt().as_dict()}


def _foreign_verification() -> dict[str, object]:
    return _verification_observation(
        receipt=ReceiptIdentity(
            schema_version=RECEIPT_IDENTITY_SCHEMA_VERSION,
            service_id="tq",
            build_id="build-1",
            instance_id="instance-1",
            session_id="session-1",
            operation_id="operation-foreign",
            job_id="job-1",
            receipt_id="receipt-1",
        )
    )


def _foreign_verification_payload() -> dict[str, object]:
    foreign_receipt = _receipt().as_dict()
    foreign_receipt["operation_id"] = "operation-foreign"
    return {
        "schema_version": 1,
        "receipt": foreign_receipt,
    }


def _foreign_receipt_authority() -> ReceiptAuthorityState:
    foreign_receipt = _receipt().as_dict()
    foreign_receipt["operation_id"] = "operation-foreign"
    return _receipt_authority_state(
        _receipt_record(
            receipt=ReceiptIdentity(**foreign_receipt),
            command="python -m pytest -q",
            exit_code=0,
            watched_paths=("tests/foundation/test_work_path.py",),
            owned_paths=("tests/foundation",),
        )
    )


def _empty_watch_receipt_authority() -> ReceiptAuthorityState:
    return _receipt_authority_state(
        _receipt_record(
            watched_paths=(),
            owned_paths=("tests/foundation",),
        )
    )

def _empty_watch_observation(
    *,
    receipt: ReceiptIdentity | None = None,
) -> dict[str, object]:
    return _verification_observation(receipt=receipt, watched_paths=())


def _failed_verification_authority() -> ReceiptAuthorityState:
    return _receipt_authority_state(
        _receipt_record(
            command="python -m pytest -q",
            exit_code=1,
            watched_paths=("tests/foundation/test_work_path.py",),
            owned_paths=("tests/foundation",),
        )
    )


def _review_gate_receipt_authority(
    *,
    receipt: ReceiptIdentity | None = None,
    watched_paths=("tests/foundation/test_work_path.py",),
    owned_paths=("tests/foundation",),
    exit_code: int = 0,
) -> ReceiptAuthorityState:
    return _receipt_authority_state(
        _receipt_record(
            receipt=receipt,
            watched_paths=watched_paths,
            owned_paths=owned_paths,
            exit_code=exit_code,
        )
    )


def _owned_paths_for_authority(authority: ReceiptAuthorityState) -> tuple[str, ...]:
    if not authority.records:
        return ()
    return authority.records[0].owned_paths


def _successful_verification() -> dict[str, object]:
    return _verification_observation()


def _supervision_target() -> ProcessTarget:
    return ProcessTarget(
        schema_version=PROCESS_TARGET_SCHEMA_VERSION,
        capsule=CapsuleIdentity(
            schema_version=CAPSULE_IDENTITY_SCHEMA_VERSION,
            service_id="tq",
            build_id="build-1",
            instance_id="instance-1-worker",
        ),
        pid=123,
    )


def _supervision_lease() -> LeaseIdentity:
    return LeaseIdentity(
        schema_version=1,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        lease_id="lease-1",
    )


def _lifecycle_command(operation: str, target: ProcessTarget) -> LifecycleCommand:
    return LifecycleCommand(
        schema_version=LIFECYCLE_COMMAND_SCHEMA_VERSION,
        command_id=f"{operation}-worker",
        operation=operation,
        target=target,
        lease=_supervision_lease(),
    )


def _readiness_observation(state: str, target: ProcessTarget) -> ReadinessObservation:
    return ReadinessObservation(
        schema_version=READINESS_OBSERVATION_SCHEMA_VERSION,
        target=target,
        state=state,
        lease=_supervision_lease(),
        error=ErrorIdentity(service_id="tq", error_code=404, context_id="ctx-1"),
        event=EventIdentity(
            schema_version=1,
            service_id="tq",
            build_id="build-1",
            instance_id="instance-1",
            session_id="session-1",
            operation_id="operation-1",
            job_id="job-1",
            event_id="event-1",
        ),
        receipt=_receipt(),
    )


def _assert_full_receipt(receipt: ReceiptIdentity, expected: ReceiptIdentity) -> None:
    receipt_dict = receipt.as_dict()

    assert set(receipt_dict) == {
        "schema_version",
        "service_id",
        "build_id",
        "instance_id",
        "session_id",
        "operation_id",
        "job_id",
        "receipt_id",
    }
    assert all(receipt_dict.values())
    assert receipt == expected


def _advance_to_review(path: work_path.FrozenWorkPath) -> work_path.FrozenWorkPath:
    owned_paths = _owned_paths_for_authority(path.receipt_authority)
    if path.receipt_authority is None or not path.receipt_authority.records:
        path = work_path.FrozenWorkPath(
            chat=path.chat,
            inspection_paths=path.inspection_paths,
            work=path.work,
            assignment=path.assignment,
            evidence=path.evidence,
            steering=path.steering,
            cancellation=path.cancellation,
            supervision=path.supervision,
            verification=path.verification,
            receipt_authority=_successful_receipt_authority(),
        )
        owned_paths = _owned_paths_for_authority(path.receipt_authority)
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(
            assignment_id="assignment-1",
            role="worker",
            owned_paths=owned_paths or ("src/agent_rocko",),
        )
    )

    assert rejection is None
    evidence_path = ("tests/foundation/test_work_path.py",)
    if owned_paths:
        evidence_path = (f"{owned_paths[0]}/work_path.py",)
    path, rejection = path.record_evidence(
        "evidence-1", evidence_path, "evidence-receipt-1"
    )
    assert rejection is None
    path, rejection = path.record_verification(_successful_verification())
    assert rejection is None
    path, rejection = path.review()
    assert rejection is None
    return path


def _path_at_review_gate() -> work_path.FrozenWorkPath:
    path = work_path.FrozenWorkPath(receipt_authority=_successful_receipt_authority())
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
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
    return path


def _approve_current_review(path: work_path.FrozenWorkPath) -> work_path.FrozenWorkPath:
    """Bind an independent approval to the path's current completion inputs."""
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
    return path


def test_work_path_walks_chat_inspect_work_and_receipt_with_roundtrip_continuation():
    path = work_path.FrozenWorkPath()

    path, rejection = path.walk_chat(_session())
    assert rejection is None

    path, rejection = path.walk_inspect(("tests/foundation", "src/agent_rocko"))
    assert rejection is None
    assert path.inspection_paths == ("tests/foundation", "src/agent_rocko")

    path, rejection = path.walk_work(_operation())
    assert rejection is None

    path, rejection = path.run_operation()
    assert rejection is None
    assert path.operation_status == "running"

    pre_completion_dump = path.to_dict()
    resumed_from_dump = work_path.from_dict(pre_completion_dump)
    assert resumed_from_dump.operation_status == "running"
    assert resumed_from_dump.work is not None
    assert resumed_from_dump.work.operation == path.work.operation

    resumed_from_dump = _approve_current_review(_advance_to_review(resumed_from_dump))
    completed, rejection = resumed_from_dump.walk_receipt(_receipt())
    assert rejection is None
    assert completed.completion_receipt is not None
    _assert_full_receipt(completed.completion_receipt, _receipt())
    assert completed.operation_status == "completed"

    final_dump = work_path.to_dict(completed)
    continued = work_path.from_dict(final_dump)
    assert continued.completion_receipt == _receipt()
    assert continued.operation_status == "completed"


def test_work_path_requires_verification_before_review():
    path = _path_at_review_gate()

    next_path, rejection = path.review()

    assert next_path is None
    assert rejection is not None
    assert "successful ownership-scoped verification is required" in rejection.issues[0]


def test_work_path_rejects_verification_before_evidence():
    path = work_path.FrozenWorkPath()
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(assignment_id="assignment-1", role="worker", owned_paths=("tests/foundation",))
    )
    assert rejection is None

    next_path, rejection = path.record_verification(_successful_verification())

    assert next_path is None
    assert rejection is not None
    assert "evidence is required before verification" in rejection.issues[0]


def test_work_path_rejects_failed_verification_before_review():
    failed_authority = _failed_verification_authority()
    path = work_path.FrozenWorkPath(receipt_authority=failed_authority)
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(assignment_id="assignment-1", role="worker", owned_paths=("src/agent_rocko",))
    )
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-1", ("src/agent_rocko/work_path.py",), "evidence-receipt-1"
    )
    assert rejection is None

    next_path, rejection = path.record_verification(_successful_verification())

    assert next_path is None
    assert rejection is not None
    assert "non-zero outcome" in rejection.issues[0]


def test_work_path_rejects_missing_receipt_verification():
    path = work_path.FrozenWorkPath(receipt_authority=_successful_receipt_authority())
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(assignment_id="assignment-1", role="worker", owned_paths=("src/agent_rocko",))
    )
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-1", ("src/agent_rocko/work_path.py",), "evidence-receipt-1"
    )
    assert rejection is None

    missing_receipt = _receipt().as_dict()
    missing_receipt["receipt_id"] = "missing-receipt"
    next_path, rejection = path.record_verification(
        _verification_observation(
            receipt=ReceiptIdentity(**missing_receipt),
            command="python -m pytest -q",
            watched_paths=("tests/foundation/test_work_path.py",),
            owned_paths=("tests/foundation",),
        )
    )

    assert next_path is None
    assert rejection is not None
    assert "does not reference a known receipt" in rejection.issues[0]


def test_work_path_rejects_empty_watch_verification():
    path = work_path.FrozenWorkPath(receipt_authority=_successful_receipt_authority())
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(assignment_id="assignment-1", role="worker", owned_paths=("src/agent_rocko",))
    )
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-1", ("src/agent_rocko/work_path.py",), "evidence-receipt-1"
    )
    assert rejection is None

    next_path, rejection = path.record_verification(_empty_watch_observation(receipt=_receipt()))

    assert next_path is None
    assert rejection is not None
    assert "must not be empty" in rejection.issues[0]


def test_work_path_rejects_forged_success_verification():
    forged_authority = _receipt_authority_state(
        _receipt_record(command="different", exit_code=0)
    )
    path = work_path.FrozenWorkPath(receipt_authority=forged_authority)
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(assignment_id="assignment-1", role="worker", owned_paths=("src/agent_rocko",))
    )
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-1", ("src/agent_rocko/work_path.py",), "evidence-receipt-1"
    )
    assert rejection is None

    next_path, rejection = path.record_verification(
        _verification_observation(command="python -m pytest -q")
    )
    assert next_path is None
    assert rejection is not None
    assert (
        "must match authoritative receipt command" in rejection.issues[0]
        or "must match authoritative receipt exit outcome" in rejection.issues[0]
    )


def test_work_path_rejects_verification_with_mismatched_ownership_scope():
    authority = _review_gate_receipt_authority(
        watched_paths=("src/agent_rocko/work_path.py",),
        owned_paths=("src/agent_rocko",),
    )
    path = work_path.FrozenWorkPath(receipt_authority=authority)
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(assignment_id="assignment-1", role="worker", owned_paths=("src/agent_rocko",))
    )
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-1", ("src/agent_rocko/work_path.py",), "evidence-receipt-1"
    )
    assert rejection is None

    next_path, rejection = path.record_verification(
        _verification_observation(owned_paths=("src/other",), watched_paths=("src/other/file.py",))
    )

    assert next_path is None
    assert rejection is not None
    assert any(
        "must match authoritative receipt watched paths" in issue
        or "must match authoritative receipt ownership scope" in issue
        or "outside ownership scope" in issue
        for issue in rejection.issues
    )


def test_work_path_rejects_verification_from_another_operation():
    path = work_path.FrozenWorkPath(receipt_authority=_foreign_receipt_authority())
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path, rejection = path.claim_owned_assignment(
        AssignmentClaim(assignment_id="assignment-1", role="worker", owned_paths=("src/agent_rocko",))
    )
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-1", ("src/agent_rocko/work_path.py",), "evidence-receipt-1"
    )
    assert rejection is None

    next_path, rejection = path.record_verification(_foreign_verification())

    assert next_path is None
    assert rejection is not None
    assert any(
        "operation context does not match" in issue or "does not match the supplied operation context" in issue
        for issue in rejection.issues
    )


def test_work_path_rejects_reviewing_snapshot_reconstruction_with_foreign_verification_receipt():
    path = work_path.FrozenWorkPath(receipt_authority=_successful_receipt_authority())
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("tests/foundation",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path = _advance_to_review(path)
    assert path.operation_status == "reviewing"
    assert path.verification is not None

    snapshot = path.to_dict()
    snapshot["verification"] = _foreign_verification_payload()
    snapshot["verification_authority"] = snapshot["verification"]

    import pytest

    with pytest.raises(
        ValueError, match="verification receipt identity does not match operation"
    ):
        work_path.from_dict(snapshot)


def test_work_path_rejects_completed_snapshot_reconstruction_with_foreign_verification_receipt():
    path = work_path.FrozenWorkPath(receipt_authority=_successful_receipt_authority())
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("tests/foundation",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    path = _approve_current_review(_advance_to_review(path))
    completed, rejection = path.walk_receipt(_receipt())
    assert rejection is None
    assert completed.operation_status == "completed"
    assert completed.verification is not None

    snapshot = completed.to_dict()
    snapshot["verification"] = _foreign_verification_payload()
    snapshot["verification_authority"] = snapshot["verification"]

    import pytest

    with pytest.raises(
        ValueError, match="verification receipt identity does not match operation"
    ):
        work_path.from_dict(snapshot)


def test_subsequent_evidence_invalidates_verification():
    path = _path_at_review_gate()
    path, rejection = path.record_verification(_successful_verification())
    assert rejection is None
    path, rejection = path.record_evidence(
        "evidence-2", ("src/agent_rocko/work_path.py",), "evidence-receipt-2"
    )
    assert rejection is None

    next_path, rejection = path.review()

    assert next_path is None
    assert rejection is not None
    assert "successful ownership-scoped verification is required" in rejection.issues[0]


def test_work_path_rejects_skipping_required_authorities():
    path = work_path.FrozenWorkPath()

    next_path, rejection = path.walk_inspect(("src",))
    assert next_path is None
    assert "active chat is required" in rejection.issues[0]

    path, rejection = path.walk_chat(_session())
    assert rejection is None
    next_path, rejection = path.walk_work(_operation())
    assert next_path is None
    assert "inspection is required" in rejection.issues[0]

    path, rejection = path.walk_inspect(("src",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    next_path, rejection = path.walk_receipt(_receipt())
    assert next_path is None
    assert "reviewed work" in rejection.issues[0]


def test_work_path_rejects_identity_mismatch_and_operation_overwrite():
    path = work_path.FrozenWorkPath()
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src",))
    assert rejection is None

    mismatched = OperationIdentity(
        schema_version=OPERATION_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="different-session",
        operation_id="operation-1",
    )
    next_path, rejection = path.walk_work(mismatched)
    assert next_path is None
    assert "identity contexts must match" in rejection.issues[0]

    path, rejection = path.walk_work(_operation())
    assert rejection is None
    next_path, rejection = path.walk_work(_operation())
    assert next_path is None
    assert "already established" in rejection.issues[0]


def test_cancel_stops_operation_and_cancellation_together():
    path = work_path.FrozenWorkPath()
    path, _ = path.walk_chat(_session())
    path, _ = path.walk_inspect(("src",))
    path, _ = path.walk_work(_operation())
    path, _ = path.run_operation()

    cancelled, rejection = path.cancel()

    assert rejection is None
    assert cancelled.operation_status == "stopped"
    assert cancelled.cancellation.status == "cancelled"
    assert not cancelled.to_dict()["can_continue_after_reload"]


def test_default_work_path_preserves_legacy_reload_continuation():
    path = work_path.FrozenWorkPath()

    assert path.can_continue_after_reload
    assert path.to_dict()["can_continue_after_reload"] is True


def test_restart_reconstruction_fails_closed_for_contradictory_supervision_maps():
    payload = work_path.FrozenWorkPath().to_dict()
    payload["supervision"]["readiness_map"]["unexpected-target"] = "ready"

    with pytest.raises(ValueError, match="identical keys"):
        work_path.from_dict(payload)


def test_snapshot_with_multiple_assignments_is_rejected_without_truncation():
    payload = work_path.FrozenWorkPath().to_dict()
    payload["assignment"] = {
        "claims": {
            "a": {
                "assignment_id": "a",
                "role": "worker",
                "owned_paths": ["src/a"],
            },
            "b": {
                "assignment_id": "b",
                "role": "worker",
                "owned_paths": ["src/b"],
            },
        }
    }

    import pytest

    with pytest.raises(ValueError, match="multiple owned assignments"):
        work_path.from_dict(payload)


def test_work_path_composes_lifecycle_command_and_readiness_observation():
    path = work_path.FrozenWorkPath()
    target = _supervision_target()

    path, rejection = path.apply_lifecycle_command(_lifecycle_command("start", target))
    assert rejection is None
    assert "starting" in path.supervision.targets.values()
    assert "starting" in path.supervision.readiness_map.values()

    path, rejection = path.observe_readiness(_readiness_observation("starting", target))
    assert rejection is None
    assert "starting" in path.supervision.readiness_map.values()

    path, rejection = path.observe_readiness(_readiness_observation("ready", target))
    assert rejection is None
    assert "ready" in path.supervision.readiness_map.values()
    assert path.operation_status == "idle"


def test_rejected_supervision_transitions_preserve_the_original_snapshot():
    path = work_path.FrozenWorkPath()
    original_snapshot = path.to_dict()

    next_path, rejection = path.observe_readiness(
        _readiness_observation("ready", _supervision_target())
    )
    assert next_path is None
    assert rejection is not None
    assert rejection.state.to_dict() == original_snapshot
    assert path.to_dict() == original_snapshot

    path, rejection = path.apply_lifecycle_command(
        _lifecycle_command("start", _supervision_target())
    )
    assert rejection is None
    started_snapshot = path.to_dict()

    next_path, rejection = path.apply_lifecycle_command(
        _lifecycle_command("start", _supervision_target())
    )
    assert next_path is None
    assert rejection is not None
    assert rejection.state.to_dict() == started_snapshot
    assert path.to_dict() == started_snapshot


def test_current_snapshot_roundtrip_and_legacy_absent_authorities_reconstruction():
    path = work_path.FrozenWorkPath(receipt_authority=_successful_receipt_authority())
    path, _ = path.walk_chat(_session())
    path, _ = path.walk_inspect(("tests/foundation", "src/agent_rocko"))
    path, _ = path.walk_work(_operation())
    path, _ = path.run_operation()
    path, rejection = path.apply_lifecycle_command(
        _lifecycle_command("start", _supervision_target())
    )
    assert rejection is None
    path, rejection = path.observe_readiness(
        _readiness_observation("ready", _supervision_target())
    )
    assert rejection is None
    path = _advance_to_review(path)

    snapshot = path.to_dict()
    restored = work_path.from_dict(snapshot)
    assert snapshot["verification"] == _successful_verification_state()
    assert snapshot["verification_authority"] == snapshot["verification"]
    assert restored.to_dict() == snapshot
    assert restored.operation_status == path.operation_status
    assert restored.supervision == path.supervision
    assert restored.verification == path.verification

    legacy_snapshot = dict(snapshot)
    legacy_snapshot.pop("supervision")
    legacy_snapshot.pop("supervision_authority")
    legacy_snapshot.pop("verification")
    legacy_snapshot.pop("verification_authority")
    legacy_snapshot["operation_status"] = "running"
    legacy_snapshot["work"] = dict(legacy_snapshot["work"])
    legacy_snapshot["work"]["status"] = "running"
    legacy_snapshot["check"] = dict(legacy_snapshot["check"])
    legacy_snapshot["check"]["cancellation"] = dict(
        legacy_snapshot["check"]["cancellation"]
    )
    legacy_snapshot["check"]["cancellation"]["status"] = "running"
    legacy = work_path.from_dict(legacy_snapshot)
    assert legacy.supervision == work_path.SupervisionAuthorityState()
    assert legacy.verification is None
    assert legacy.operation_status == "running"
    assert legacy.chat == path.chat
    assert legacy.inspection_paths == path.inspection_paths
    assert legacy.work is not None
    assert legacy.work.status == "running"
    assert legacy.assignment == path.assignment
    assert legacy.evidence == path.evidence
    assert legacy.cancellation.status == "running"

    reviewed_legacy_snapshot = dict(snapshot)
    reviewed_legacy_snapshot.pop("verification")
    reviewed_legacy_snapshot.pop("verification_authority")
    with pytest.raises(
        ValueError,
        match="reviewed work requires successful ownership-scoped verification",
    ):
        work_path.from_dict(reviewed_legacy_snapshot)


def _path_with_ready_supervision() -> tuple[work_path.FrozenWorkPath, ReadinessObservation]:
    path = work_path.FrozenWorkPath()
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None
    target = _supervision_target()
    path, rejection = path.apply_lifecycle_command(_lifecycle_command("start", target))
    assert rejection is None
    observation = _readiness_observation("ready", target)
    path, rejection = path.observe_readiness(observation)
    assert rejection is None
    target_id = next(iter(path.supervision.targets))
    path = replace(
        path,
        supervision=work_path.SupervisionAuthorityState(
            targets={target_id: "ready"},
            readiness_map={target_id: "ready"},
        ),
    )
    return path, observation


def test_recover_after_restart_requires_exact_current_ready_supervision_evidence():
    path, observation = _path_with_ready_supervision()
    recovered = path.recover_after_restart(
        path.to_dict(), {"observations": [observation.as_dict()], "now": 10}
    )
    assert recovered.can_continue_after_reload
    assert recovered.to_dict() == work_path.from_dict(recovered.to_dict()).to_dict()

    stale = path.recover_after_restart(
        path.to_dict(),
        {"observations": [{"observation": observation.as_dict(), "expires_at": 10}], "now": 10},
    )
    assert not stale.can_continue_after_reload

    mismatched = _readiness_observation("degraded", _supervision_target())
    rejected = path.recover_after_restart(path.to_dict(), [mismatched.as_dict()])
    assert not rejected.can_continue_after_reload


def test_recover_after_restart_fails_closed_for_absent_and_malformed_evidence():
    path, _ = _path_with_ready_supervision()

    assert not path.recover_after_restart(path.to_dict()).can_continue_after_reload
    assert not path.recover_after_restart(path.to_dict(), {"observations": "bad"}).can_continue_after_reload
    assert not path.recover_after_restart(path.to_dict(), [{"observation": {"state": "ready"}}]).can_continue_after_reload


def test_recover_after_restart_fails_closed_for_contradictory_evidence():
    path, observation = _path_with_ready_supervision()
    contradictory = _readiness_observation("degraded", _supervision_target())

    recovered = path.recover_after_restart(
        path.to_dict(), [observation.as_dict(), contradictory.as_dict()]
    )

    assert not recovered.can_continue_after_reload


def test_recover_after_restart_preserves_empty_supervision_and_unrelated_state():
    path = work_path.FrozenWorkPath()
    path, rejection = path.walk_chat(_session())
    assert rejection is None
    path, rejection = path.walk_inspect(("src/agent_rocko",))
    assert rejection is None
    path, rejection = path.walk_work(_operation())
    assert rejection is None
    path, rejection = path.run_operation()
    assert rejection is None

    recovered = path.recover_after_restart(path.to_dict())
    assert recovered.can_continue_after_reload
    assert recovered.chat == path.chat
    assert recovered.work == path.work
    assert recovered.inspection_paths == path.inspection_paths
    assert recovered.supervision == path.supervision
