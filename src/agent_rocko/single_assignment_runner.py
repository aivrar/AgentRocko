"""Small restartable runner for the frozen single-assignment lifecycle."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from .assignment_authority import AssignmentClaim
from .contract_spine import (
    AGENT_ROCKO_SERVICE_ID,
    OPERATION_IDENTITY_SCHEMA_VERSION, RECEIPT_IDENTITY_SCHEMA_VERSION,
    SESSION_IDENTITY_SCHEMA_VERSION, OperationIdentity, ReceiptIdentity,
    SessionIdentity,
)
from .receipt_authority import ReceiptAuthorityState, admit_receipt
from .review_authority import ReviewVerdict
from .single_assignment_operation import SingleAssignmentOperation


def _identity(value: Any, cls: type[Any], defaults: Mapping[str, Any]) -> Any:
    return value if isinstance(value, cls) else cls(**{**defaults, **(dict(value) if value else {})})


def run_operation(
    checkpoint_path: str | Path,
    *,
    inspection_paths: Sequence[str] = ("src",),
    session: SessionIdentity | Mapping[str, Any] | None = None,
    operation: OperationIdentity | Mapping[str, Any] | None = None,
    claim: AssignmentClaim | Mapping[str, Any] | None = None,
    worker_identity: str = "worker:single-assignment",
    evidence: Sequence[Mapping[str, Any]] | None = None,
    verification: Mapping[str, Any] | None = None,
    review_verdict: ReviewVerdict | Mapping[str, Any] | None = None,
    receipt: ReceiptIdentity | Mapping[str, Any] | None = None,
    interrupt_after: str | None = None,
    allow_synthetic_demo: bool = False,
) -> dict[str, Any]:
    """Run or resume one operation, returning its stable completion receipt.

    Inputs are deliberately data-shaped so callers can persist and replay the
    same request.  ``interrupt_after`` is a test/fault-injection hook.
    """
    checkpoint = Path(checkpoint_path)
    driver = (SingleAssignmentOperation.reconstruct(checkpoint)
              if checkpoint.exists() else SingleAssignmentOperation.create(checkpoint))
    session = _identity(session, SessionIdentity, dict(schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id=AGENT_ROCKO_SERVICE_ID, build_id="build-1", instance_id="runner", session_id="single-assignment"))
    operation = _identity(operation, OperationIdentity, {**session.__dict__, "schema_version": OPERATION_IDENTITY_SCHEMA_VERSION, "operation_id": "single-assignment-operation"})
    supplied_claim = claim is not None
    claim = claim if isinstance(claim, AssignmentClaim) else AssignmentClaim.from_dict(claim) if claim else AssignmentClaim("single-assignment", "worker", tuple(inspection_paths))
    receipt = _identity(receipt, ReceiptIdentity, {**operation.__dict__, "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION, "job_id": "verification-job", "receipt_id": "completion-receipt"})
    review_verdict = (
        review_verdict.as_dict()
        if isinstance(review_verdict, ReviewVerdict)
        else review_verdict
    )
    def step(name: str, transition: Any) -> None:
        nonlocal driver
        if interrupt_after == name:
            raise InterruptedError(name)
        next_driver, rejection = driver.transition(transition)
        if rejection is not None:
            raise ValueError(f"{name}: {'; '.join(map(str, rejection.issues))}")
        if next_driver is None:
            raise RuntimeError(f"{name}: accepted transition returned no operation")
        driver = next_driver

    path = driver.path
    if path.chat is None:
        step("inspection", lambda p: p.walk_chat(session))
        step("inspection", lambda p: p.record_inspection(inspection_paths))
    if path.work is None:
        step("assignment", lambda p: p.start_operation(operation))
        step("assignment", lambda p: p.run_operation())
    if not driver.path.assignment.claims:
        step("assignment", lambda p: p.claim_owned_assignment(claim, worker_identity))
    elif supplied_claim:
        existing_claim = next(iter(driver.path.assignment.claims.values()))
        if existing_claim != claim or driver.path.worker_identity != worker_identity:
            raise ValueError("assignment: already owns one assignment")
    if not driver.path.evidence.evidence_records:
        if evidence is None:
            if not allow_synthetic_demo:
                raise ValueError(
                    "external worker evidence is required; synthetic demo evidence "
                    "requires allow_synthetic_demo=True"
                )
            evidence = (
                {
                    "evidence_id": "worker-result",
                    "watch_paths": ("src",),
                    "creating_receipt_id": "verification-receipt",
                },
            )
        for item in evidence:
            step("worker_result", lambda p, item=item: p.record_evidence(item["evidence_id"], item["watch_paths"], item.get("creating_receipt_id", "verification-receipt")))
    stale_evidence = tuple(
        record.evidence_id
        for record in driver.path.evidence.evidence_records.values()
        if record.stale
    )
    if stale_evidence:
        raise ValueError(
            "evidence: stale evidence cannot enter verification or independent review: "
            + ", ".join(stale_evidence)
        )
    if driver.path.verification is None:
        if verification is None and not allow_synthetic_demo:
            raise ValueError(
                "external verification observation is required; synthetic demo "
                "verification requires allow_synthetic_demo=True"
            )
        observation = dict(verification or {
            "receipt": receipt.as_dict(),
            "command": "agent-rocko operation run --allow-synthetic-demo",
            "exit_code": 0,
            "watched_paths": list(inspection_paths),
            "owned_paths": list(claim.owned_paths),
        })
        if not driver.path.receipt_authority.records:
            authority, rejection = admit_receipt(ReceiptAuthorityState(), observation)
            if rejection is not None:
                raise ValueError(f"evidence: {'; '.join(rejection.issues)}")
            step("evidence", lambda p: (replace(p, receipt_authority=authority), None))
        step("verification", lambda p: p.record_verification(observation))
    if driver.path.work is not None and driver.path.work.status == "running":
        step("independent_review", lambda p: p.review())
    if driver.path.review_authority.verdict is None:
        if review_verdict is None:
            # Review is an external gate.  Persisted review state remains
            # resumable, but this runner must never invent approval.
            raise ValueError("independent review verdict is required")
        step("independent_review", lambda p: p.record_review_verdict(review_verdict))
    if driver.path.work is not None and driver.path.work.status != "completed":
        step("completion", lambda p: p.complete(receipt))
    return {"status": "completed", "receipt": driver.path.completion_receipt.as_dict() if driver.path.completion_receipt else None}


run = run_operation

__all__ = ["run", "run_operation"]
