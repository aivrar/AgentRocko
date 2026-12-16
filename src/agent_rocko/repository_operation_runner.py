"""Public runner for the authoritative repository vertical-slice checkpoint."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from .assignment_authority import AssignmentClaim
from .contract_spine import (
    ARTIFACT_IDENTITY_SCHEMA_VERSION,
    OPERATION_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    SESSION_IDENTITY_SCHEMA_VERSION,
    ArtifactIdentity,
    OperationIdentity,
    ReceiptIdentity,
    SessionIdentity,
)
from .contract_spine.identity import AGENT_ROCKO_SERVICE_ID
from .repository_vertical_slice import RepositoryVerticalSliceOperation
from .review_authority import ReviewVerdict


def _identity(
    value: Any, identity_type: type[Any], defaults: Mapping[str, Any]
) -> Any:
    if isinstance(value, identity_type):
        return value
    fields = {} if value is None else dict(value)
    return identity_type(**{**defaults, **fields})


def _artifact(
    value: ArtifactIdentity | Mapping[str, Any] | None,
    *,
    session: SessionIdentity,
    operation_id: str,
    artifact_id: str,
    job_id: str,
    allow_synthetic_demo: bool,
    label: str,
) -> ArtifactIdentity:
    if value is not None:
        return value if isinstance(value, ArtifactIdentity) else ArtifactIdentity(**dict(value))
    if not allow_synthetic_demo:
        raise ValueError(
            f"external {label} is required; synthetic demo input requires "
            "allow_synthetic_demo=True"
        )
    return ArtifactIdentity(
        **{
            **session.as_dict(),
            "schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION,
            "operation_id": operation_id,
            "job_id": job_id,
            "artifact_id": artifact_id,
        }
    )


def _default_verification(
    *,
    receipt: ReceiptIdentity,
    watch_paths: Sequence[str],
) -> dict[str, Any]:
    return {
        "receipt": receipt.as_dict(),
        "command": "python -m pytest",
        "exit_code": 0,
        "watched_paths": list(watch_paths),
        "owned_paths": list(watch_paths),
    }


def _result(driver: RepositoryVerticalSliceOperation) -> dict[str, Any]:
    state = driver.state
    projection = state.connection.as_dict()["state"]
    return {
        "status": state.path.operation_status,
        "checkpoint": str(driver.checkpoint_path),
        "session_id": state.session.session_id,
        "operation_id": projection["operation_id"],
        "generation": state.connection.cursor.generation,
        "sequence": state.connection.cursor.sequence,
        "completion_receipt_id": projection["completion_receipt_id"],
    }


def run_repository_operation(
    checkpoint_path: str | Path,
    *,
    repository_root: str | None = None,
    inspection_paths: Sequence[str] = ("src",),
    session: SessionIdentity | Mapping[str, Any] | None = None,
    operation: OperationIdentity | Mapping[str, Any] | None = None,
    claim: AssignmentClaim | Mapping[str, Any] | None = None,
    worker_identity: str = "worker:repository-operation",
    parent_agent_id: str = "orchestrator:agent-rocko",
    inspection_artifact: ArtifactIdentity | Mapping[str, Any] | None = None,
    worker_result_artifact: ArtifactIdentity | Mapping[str, Any] | None = None,
    verification: Mapping[str, Any] | None = None,
    review_verdict: ReviewVerdict | Mapping[str, Any] | None = None,
    completion_receipt: ReceiptIdentity | Mapping[str, Any] | None = None,
    evidence_id: str = "repository-evidence",
    creating_receipt_id: str = "verification-receipt",
    created_at_ms: int = 100,
    deadline_at_ms: int = 10_000,
    result_observed_at_ms: int = 300,
    completion_observed_at_ms: int = 400,
    resume_after_restart: bool = False,
    checkpoint_id: str = "repository-resume",
    current_supervision_evidence: Any = (),
    supervision_now: float | None = None,
    interrupt_after: str | None = None,
    allow_synthetic_demo: bool = False,
) -> dict[str, Any]:
    """Create or resume one repository operation on the checkpoint used by UI.

    No harness/provider execution is implied. Production callers supply the
    inspection, worker result, verification observation, and independent review
    produced by those authorities. Synthetic values exist only behind the
    explicit foundation-demo switch.
    """

    checkpoint = Path(checkpoint_path)
    if checkpoint.exists():
        driver = RepositoryVerticalSliceOperation.reconstruct(checkpoint)
        normalized_session = driver.state.session
    else:
        normalized_session = _identity(
            session,
            SessionIdentity,
            {
                "schema_version": SESSION_IDENTITY_SCHEMA_VERSION,
                "service_id": AGENT_ROCKO_SERVICE_ID,
                "build_id": "agent-rocko-build",
                "instance_id": "agent-rocko",
                "session_id": "repository-session",
            },
        )
        root = str(Path.cwd()) if repository_root is None else repository_root
        driver = RepositoryVerticalSliceOperation.create(
            checkpoint,
            normalized_session,
            repository_root=root,
        )

    def transition(name: str, action: Any) -> None:
        nonlocal driver
        driver = driver.transition(action)
        if interrupt_after == name:
            raise InterruptedError(name)

    if resume_after_restart and driver.state.path.operation_status != "completed":
        driver = RepositoryVerticalSliceOperation.recover_after_restart(
            checkpoint,
            observed_at_ms=result_observed_at_ms,
            checkpoint_id=checkpoint_id,
            current_supervision_evidence=current_supervision_evidence,
            supervision_now=supervision_now,
        )
        if interrupt_after == "restart_recovery":
            raise InterruptedError("restart_recovery")

    state = driver.state
    operation_id = (
        state.path.work.operation.operation_id
        if state.path.work is not None
        else "repository-operation"
    )
    if not state.path.inspection_paths:
        inspection = _artifact(
            inspection_artifact,
            session=normalized_session,
            operation_id=operation_id,
            artifact_id="repository-inspection",
            job_id="inspection-job",
            allow_synthetic_demo=allow_synthetic_demo,
            label="repository inspection artifact",
        )
        transition(
            "inspection",
            lambda current: current.record_repository_inspection(
                tuple(inspection_paths), inspection
            ),
        )
    elif resume_after_restart and tuple(inspection_paths) == ("src",):
        inspection_paths = (
            next(iter(state.path.assignment.claims.values())).owned_paths
            if state.worker is not None
            else state.path.inspection_paths
        )

    if driver.state.worker is None:
        normalized_operation = _identity(
            operation,
            OperationIdentity,
            {
                **normalized_session.as_dict(),
                "schema_version": OPERATION_IDENTITY_SCHEMA_VERSION,
                "operation_id": operation_id,
            },
        )
        normalized_claim = (
            claim
            if isinstance(claim, AssignmentClaim)
            else AssignmentClaim.from_dict(claim)
            if claim is not None
            else AssignmentClaim(
                "repository-assignment", "worker", tuple(inspection_paths)
            )
        )
        transition(
            "assignment",
            lambda current: current.delegate_assignment(
                operation=normalized_operation,
                claim=normalized_claim,
                worker_identity=worker_identity,
                parent_agent_id=parent_agent_id,
                created_at_ms=created_at_ms,
                deadline_at_ms=deadline_at_ms,
            ),
        )

    if driver.state.worker is not None and driver.state.worker.status == "waiting":
        transition(
            "worker_resume",
            lambda current: current.resume_worker(
                observed_at_ms=result_observed_at_ms
            ),
        )

    path = driver.state.path
    if not path.evidence.evidence_records:
        worker_result = _artifact(
            worker_result_artifact,
            session=normalized_session,
            operation_id=path.work.operation.operation_id,
            artifact_id="repository-result",
            job_id="worker-job",
            allow_synthetic_demo=allow_synthetic_demo,
            label="worker result artifact",
        )
        transition(
            "worker_result",
            lambda current: current.record_worker_result(
                artifact=worker_result,
                evidence_id=evidence_id,
                watch_paths=tuple(inspection_paths),
                creating_receipt_id=creating_receipt_id,
                observed_at_ms=result_observed_at_ms,
            ),
        )

    if driver.state.path.verification is None:
        if completion_receipt is None:
            receipt = ReceiptIdentity(
                **{
                    **normalized_session.as_dict(),
                    "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION,
                    "operation_id": driver.state.path.work.operation.operation_id,
                    "job_id": "verification-job",
                    "receipt_id": creating_receipt_id,
                }
            )
        else:
            receipt = (
                completion_receipt
                if isinstance(completion_receipt, ReceiptIdentity)
                else ReceiptIdentity(**dict(completion_receipt))
            )
        if verification is None:
            if not allow_synthetic_demo:
                raise ValueError(
                    "external verification observation is required; synthetic "
                    "demo input requires allow_synthetic_demo=True"
                )
            verification = _default_verification(
                receipt=receipt, watch_paths=inspection_paths
            )
        transition(
            "verification",
            lambda current: current.record_verification(verification),
        )

    if driver.state.path.review_authority.verdict is None:
        normalized_review: ReviewVerdict
        if review_verdict is None:
            if not allow_synthetic_demo:
                raise ValueError("independent review verdict is required")
            claim_state = next(iter(driver.state.path.assignment.claims.values()))
            normalized_review = ReviewVerdict(
                reviewer_identity="reviewer:synthetic-demo",
                worker_identity=driver.state.path.worker_identity,
                assignment_id=claim_state.assignment_id,
                verification_receipt_id=driver.state.path.verification.receipt.receipt_id,
                verdict="approved",
                evidence_ids=tuple(driver.state.path.evidence.evidence_records),
            )
        else:
            normalized_review = (
                review_verdict
                if isinstance(review_verdict, ReviewVerdict)
                else ReviewVerdict.from_dict(review_verdict)
            )
        transition(
            "independent_review",
            lambda current: current.record_independent_review(normalized_review),
        )

    if driver.state.path.operation_status != "completed":
        receipt = driver.state.path.verification.receipt
        transition(
            "completion",
            lambda current: current.complete(
                receipt, observed_at_ms=completion_observed_at_ms
            ),
        )

    return _result(driver)


__all__ = ["run_repository_operation"]
