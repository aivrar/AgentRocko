"""Public runner checks for the one repository/UI checkpoint family."""

from __future__ import annotations

import json

import pytest

from agent_rocko.contract_spine import (
    ARTIFACT_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    ArtifactIdentity,
    ReceiptIdentity,
)
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.repository_operation_runner import run_repository_operation
from agent_rocko.checkpoint_status import create_status_adapter
from agent_rocko.served_ui import make_server_from_checkpoint


def test_public_runner_checkpoint_is_the_ui_checkpoint(tmp_path):
    checkpoint = tmp_path / "repository.json"
    result = run_repository_operation(checkpoint, allow_synthetic_demo=True)

    assert result["status"] == "completed"
    assert result["generation"] == 1
    operation = RepositoryVerticalSliceOperation.reconstruct(checkpoint)
    assert operation.state.path.operation_status == "completed"

    status = create_status_adapter(checkpoint)
    assert status.operation_type == "repository-vertical-slice"
    assert status.status == "completed"
    assert status.repository_operation.state == operation.state

    server = make_server_from_checkpoint(checkpoint, port=0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


def test_runner_requires_external_authority_inputs_without_demo_switch(tmp_path):
    checkpoint = tmp_path / "repository.json"
    with pytest.raises(ValueError, match="inspection artifact is required"):
        run_repository_operation(checkpoint)

    operation = RepositoryVerticalSliceOperation.reconstruct(checkpoint)
    assert operation.state.path.operation_status != "completed"
    assert operation.state.path.inspection_paths == ()


def test_restart_resume_uses_same_checkpoint_and_advances_generation(tmp_path):
    checkpoint = tmp_path / "repository.json"
    with pytest.raises(InterruptedError, match="worker_result"):
        run_repository_operation(
            checkpoint,
            allow_synthetic_demo=True,
            interrupt_after="worker_result",
        )
    interrupted = RepositoryVerticalSliceOperation.reconstruct(checkpoint)
    assert interrupted.state.connection.cursor.generation == 1
    assert interrupted.state.path.evidence.evidence_records

    result = run_repository_operation(
        checkpoint,
        resume_after_restart=True,
        allow_synthetic_demo=True,
    )
    assert result["status"] == "completed"
    assert result["generation"] == 2


def test_explicit_external_result_verification_and_review_complete(tmp_path):
    checkpoint = tmp_path / "repository.json"
    with pytest.raises(InterruptedError, match="assignment"):
        run_repository_operation(
            checkpoint,
            allow_synthetic_demo=True,
            interrupt_after="assignment",
        )
    driver = RepositoryVerticalSliceOperation.reconstruct(checkpoint)
    session = driver.state.session
    operation_id = driver.state.path.work.operation.operation_id
    result_artifact = ArtifactIdentity(
        **{
            **session.as_dict(),
            "schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION,
            "operation_id": operation_id,
            "job_id": "external-worker-job",
            "artifact_id": "external-worker-result",
        }
    )
    receipt = ReceiptIdentity(
        **{
            **session.as_dict(),
            "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION,
            "operation_id": operation_id,
            "job_id": "verification-job",
            "receipt_id": "verification-receipt",
        }
    )
    verification = {
        "receipt": receipt.as_dict(),
        "command": "python -m pytest",
        "exit_code": 0,
        "watched_paths": ["src"],
        "owned_paths": ["src"],
    }
    review = {
        "schema_version": 1,
        "reviewer_identity": "reviewer:external",
        "worker_identity": "worker:repository-operation",
        "assignment_id": "repository-assignment",
        "verification_receipt_id": "verification-receipt",
        "verdict": "approved",
        "evidence_ids": ["repository-evidence"],
    }

    completed = run_repository_operation(
        checkpoint,
        worker_result_artifact=result_artifact,
        verification=verification,
        review_verdict=review,
    )
    assert completed["status"] == "completed"
    assert json.loads(checkpoint.read_text(encoding="utf-8"))["path"][
        "operation_status"
    ] == "completed"
