"""Focused persistence checks for the single-assignment operation driver."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import agent_rocko.single_assignment_operation as operation_module
from agent_rocko.single_assignment_operation import SingleAssignmentOperation
from agent_rocko.assignment_authority import AssignmentClaim
from agent_rocko.contract_spine import (
    OPERATION_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    SESSION_IDENTITY_SCHEMA_VERSION,
    OperationIdentity,
    ReceiptIdentity,
    SessionIdentity,
)
from agent_rocko.receipt_authority import ReceiptAuthorityState, admit_receipt
from agent_rocko.review_authority import ReviewVerdict
from agent_rocko.work_path import FrozenWorkPath


def test_directory_fsync_is_skipped_on_windows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(operation_module.sys, "platform", "win32")

    def unexpected_open(*args: object, **kwargs: object) -> int:
        raise AssertionError("Windows directory handles must not be opened with os.open")

    monkeypatch.setattr(operation_module.os, "open", unexpected_open)
    operation_module._fsync_directory(tmp_path)


def test_directory_fsync_errors_remain_visible_on_posix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(operation_module.sys, "platform", "linux")

    def denied_open(*args: object, **kwargs: object) -> int:
        raise PermissionError("directory sync denied")

    monkeypatch.setattr(operation_module.os, "open", denied_open)
    with pytest.raises(PermissionError, match="directory sync denied"):
        operation_module._fsync_directory(tmp_path)


def _running_driver(checkpoint: Path) -> SingleAssignmentOperation:
    driver = SingleAssignmentOperation.create(checkpoint)
    path, rejection = driver.path.walk_chat(
        SessionIdentity(
            schema_version=SESSION_IDENTITY_SCHEMA_VERSION,
            service_id="tq",
            build_id="build-1",
            instance_id="instance-1",
            session_id="session-1",
        )
    )
    assert rejection is None and path is not None
    driver, rejection = driver.transition(lambda _: (path, None))
    assert rejection is None and driver is not None
    driver, rejection = driver.transition(
        lambda current: current.record_inspection(("tests/foundation",))
    )
    assert rejection is None and driver is not None
    return driver


def _claimed_worker_driver(
    checkpoint: Path,
    claim: AssignmentClaim,
    worker_identity: str,
) -> SingleAssignmentOperation:
    driver = _running_driver(checkpoint)
    operation = OperationIdentity(
        schema_version=OPERATION_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id="operation-1",
    )
    driver, rejection = driver.transition(
        lambda path: path.start_operation(operation)
    )
    assert rejection is None and driver is not None
    driver, rejection = driver.transition(lambda path: path.run_operation())
    assert rejection is None and driver is not None
    driver, rejection = driver.transition(
        lambda path: path.claim_owned_assignment(claim, worker_identity)
    )
    assert rejection is None and driver is not None
    return driver


def _reviewed_worker_driver(
    checkpoint: Path,
    claim: AssignmentClaim,
    worker_identity: str,
) -> SingleAssignmentOperation:
    """Drive one claimed worker through evidence, verification, and approval."""
    receipt = ReceiptIdentity(
        schema_version=RECEIPT_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="build-1",
        instance_id="instance-1",
        session_id="session-1",
        operation_id="operation-1",
        job_id="verification-job-1",
        receipt_id="authoritative-verification-receipt-1",
    )
    receipt_authority, rejection = admit_receipt(
        ReceiptAuthorityState(),
        {
            "receipt": receipt.as_dict(),
            "command": "python -B -m pytest -q tests/foundation/test_single_assignment_operation.py",
            "exit_code": 0,
            "watched_paths": list(claim.owned_paths),
            "owned_paths": list(claim.owned_paths),
        },
    )
    assert rejection is None and receipt_authority is not None

    driver = _claimed_worker_driver(checkpoint, claim, worker_identity)
    driver, rejection = driver.transition(
        lambda path: (replace(path, receipt_authority=receipt_authority), None)
    )
    assert rejection is None and driver is not None
    for evidence_id in ("reviewed-evidence-alpha", "reviewed-evidence-beta"):
        driver, rejection = driver.transition(
            lambda path, evidence_id=evidence_id: path.record_evidence(
                evidence_id, claim.owned_paths, f"evidence-receipt:{evidence_id}"
            )
        )
        assert rejection is None and driver is not None
    driver, rejection = driver.transition(
        lambda path: path.record_verification(
            {
                "receipt": receipt.as_dict(),
                "command": "python -B -m pytest -q tests/foundation/test_single_assignment_operation.py",
                "exit_code": 0,
                "watched_paths": list(claim.owned_paths),
                "owned_paths": list(claim.owned_paths),
            }
        )
    )
    assert rejection is None and driver is not None
    driver, rejection = driver.transition(lambda path: path.review())
    assert rejection is None and driver is not None
    driver, rejection = driver.transition(
        lambda path: path.record_review_verdict(
            ReviewVerdict(
                reviewer_identity="reviewer:independent-1",
                worker_identity=worker_identity,
                assignment_id=claim.assignment_id,
                verification_receipt_id=receipt.receipt_id,
                verdict="approved",
                evidence_ids=("reviewed-evidence-alpha", "reviewed-evidence-beta"),
            )
        )
    )
    assert rejection is None and driver is not None
    return driver


def test_create_persists_and_reconstructs_complete_path(tmp_path: Path) -> None:
    checkpoint = tmp_path / "single-assignment.json"
    driver = SingleAssignmentOperation.create(checkpoint)
    assert checkpoint.is_file()
    restored = SingleAssignmentOperation.reconstruct(checkpoint)
    assert restored.path == FrozenWorkPath()
    assert restored.path.to_dict() == driver.path.to_dict()


def test_reconstruct_rejects_duplicate_checkpoint_keys(tmp_path: Path) -> None:
    checkpoint = tmp_path / "duplicate.json"
    SingleAssignmentOperation.create(checkpoint)
    original = checkpoint.read_text(encoding="utf-8")
    checkpoint.write_text('{"chat":null,' + original[1:], encoding="utf-8")

    with pytest.raises(ValueError, match="checkpoint is not valid JSON"):
        SingleAssignmentOperation.reconstruct(checkpoint)


def test_transition_checkpoints_each_success(tmp_path: Path) -> None:
    driver = SingleAssignmentOperation.create(tmp_path / "state.json")
    next_driver, rejection = driver.transition(lambda path: (path, None))
    assert rejection is None and next_driver is not None
    assert SingleAssignmentOperation.reconstruct(next_driver.checkpoint_path).path == next_driver.path


def test_claimed_worker_identity_and_assignment_survive_checkpoint_round_trip(
    tmp_path: Path,
) -> None:
    claim = AssignmentClaim(
        assignment_id="repair-cover-single-assignment-worker-reconstruction-v1",
        role="worker",
        owned_paths=("tests/foundation/test_single_assignment_operation.py",),
    )
    claimed = _claimed_worker_driver(
        tmp_path / "claimed.json", claim, "worker-reconstruction-stable"
    )
    restored = SingleAssignmentOperation.reconstruct(claimed.checkpoint_path)
    restored_claim = next(iter(restored.path.assignment.claims.values()))
    assert restored.path.worker_identity == "worker-reconstruction-stable"
    assert tuple(restored.path.assignment.claims) == (claim.assignment_id,)
    assert restored_claim == claim


def test_reconstructed_operation_rejects_different_worker_claim(tmp_path: Path) -> None:
    original = AssignmentClaim(
        assignment_id="assignment-original",
        role="worker",
        owned_paths=("tests/foundation/test_single_assignment_operation.py",),
    )
    claimed = _claimed_worker_driver(
        tmp_path / "claimed.json", original, "worker-original"
    )

    restored = SingleAssignmentOperation.reconstruct(claimed.checkpoint_path)
    different = AssignmentClaim(
        assignment_id="assignment-different",
        role="worker",
        owned_paths=("tests/foundation/test_single_assignment_operation.py",),
    )
    replacement, rejection = restored.transition(
        lambda path: path.claim_owned_assignment(
            different, worker_identity="worker-different"
        )
    )

    assert replacement is None
    assert rejection is not None
    unchanged = SingleAssignmentOperation.reconstruct(restored.checkpoint_path)
    assert unchanged.path.worker_identity == "worker-original"
    assert tuple(unchanged.path.assignment.claims) == ("assignment-original",)


def test_reconstructed_operation_rejects_replayed_worker_dispatch(
    tmp_path: Path,
) -> None:
    claim = AssignmentClaim(
        assignment_id="assignment-original",
        role="worker",
        owned_paths=("tests/foundation/test_single_assignment_operation.py",),
    )
    claimed = _claimed_worker_driver(
        tmp_path / "claimed.json", claim, "worker-original"
    )

    restored = SingleAssignmentOperation.reconstruct(claimed.checkpoint_path)
    replay, rejection = restored.transition(
        lambda path: path.claim_owned_assignment(claim, "worker-replayed")
    )

    assert replay is None
    assert rejection is not None
    assert rejection.issues == ("already owns one assignment",)
    unchanged = SingleAssignmentOperation.reconstruct(restored.checkpoint_path)
    assert unchanged.path.worker_identity == "worker-original"
    assert tuple(unchanged.path.assignment.claims) == (claim.assignment_id,)
    assert next(iter(unchanged.path.assignment.claims.values())) == claim


def test_reconstruction_preserves_review_bindings_and_rejects_worker_replacement(
    tmp_path: Path,
) -> None:
    claim = AssignmentClaim(
        assignment_id="assignment-reviewed-worker",
        role="worker",
        owned_paths=("tests/foundation/test_single_assignment_operation.py",),
    )
    reviewed = _reviewed_worker_driver(
        tmp_path / "reviewed.json", claim, "worker:claimed-1"
    )

    restored = SingleAssignmentOperation.reconstruct(reviewed.checkpoint_path)
    verdict = restored.path.review_authority.verdict
    assert restored.path.worker_identity == "worker:claimed-1"
    assert tuple(restored.path.assignment.claims) == (claim.assignment_id,)
    assert restored.path.verification is not None
    assert restored.path.verification.receipt.receipt_id == "authoritative-verification-receipt-1"
    assert tuple(restored.path.evidence.evidence_records) == (
        "reviewed-evidence-alpha",
        "reviewed-evidence-beta",
    )
    assert verdict is not None
    assert verdict.reviewer_identity == "reviewer:independent-1"
    assert verdict.worker_identity == "worker:claimed-1"
    assert verdict.assignment_id == claim.assignment_id
    assert verdict.verification_receipt_id == "authoritative-verification-receipt-1"
    assert verdict.evidence_ids == ("reviewed-evidence-alpha", "reviewed-evidence-beta")

    replacement, replacement_rejection = restored.transition(
        lambda path: path.claim_owned_assignment(
            AssignmentClaim(
                assignment_id="assignment-replacement-worker",
                role="worker",
                owned_paths=claim.owned_paths,
            ),
            "worker:replacement",
        )
    )
    replay, replay_rejection = restored.transition(
        lambda path: path.claim_owned_assignment(claim, "worker:redispatched")
    )

    assert replacement is None and replacement_rejection is not None
    assert replay is None and replay_rejection is not None
    assert replacement_rejection.issues == ("already owns one assignment",)
    assert replay_rejection.issues == ("already owns one assignment",)
    unchanged = SingleAssignmentOperation.reconstruct(restored.checkpoint_path)
    assert unchanged.path.worker_identity == "worker:claimed-1"
    assert tuple(unchanged.path.assignment.claims) == (claim.assignment_id,)
