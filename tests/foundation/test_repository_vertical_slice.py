"""End-to-end checks for the restartable repository-work composition."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
import sys

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_rocko.contract_spine import (
    ARTIFACT_IDENTITY_SCHEMA_VERSION,
    OPERATION_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    SESSION_IDENTITY_SCHEMA_VERSION,
    ArtifactIdentity,
    OperationIdentity,
    ReceiptIdentity,
    SessionIdentity,
)
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.review_authority import ReviewVerdict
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
from agent_rocko.work_path import SupervisionAuthorityState


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "contracts" / "spine"


def _schema_registry() -> Registry:
    filenames = (
        "agent-mailbox-message.schema.json",
        "agent-mailbox-snapshot.schema.json",
        "artifact-identity.schema.json",
        "connection-snapshot.schema.json",
        "control-workspace-entry.schema.json",
        "control-workspace-snapshot.schema.json",
        "retained-agent-handle.schema.json",
    )
    return Registry().with_resources(
        [
            (
                filename,
                Resource.from_contents(
                    json.loads((SCHEMA_ROOT / filename).read_text(encoding="utf-8")),
                    default_specification=DRAFT202012,
                ),
            )
            for filename in filenames
        ]
    )


def _session() -> SessionIdentity:
    return SessionIdentity(
        schema_version=SESSION_IDENTITY_SCHEMA_VERSION,
        service_id="tq",
        build_id="rocko-build",
        instance_id="rocko-instance",
        session_id="repository-session",
    )


def _operation(session: SessionIdentity) -> OperationIdentity:
    return OperationIdentity(
        **{
            **session.as_dict(),
            "schema_version": OPERATION_IDENTITY_SCHEMA_VERSION,
            "operation_id": "repository-operation",
        }
    )


def _artifact(
    session: SessionIdentity, artifact_id: str, job_id: str
) -> ArtifactIdentity:
    return ArtifactIdentity(
        **{
            **session.as_dict(),
            "schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION,
            "operation_id": "repository-operation",
            "job_id": job_id,
            "artifact_id": artifact_id,
        }
    )


def _receipt(session: SessionIdentity) -> ReceiptIdentity:
    return ReceiptIdentity(
        **{
            **session.as_dict(),
            "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION,
            "operation_id": "repository-operation",
            "job_id": "verification-job",
            "receipt_id": "verification-receipt",
        }
    )


def _delegate(
    driver: RepositoryVerticalSliceOperation,
    session: SessionIdentity,
) -> RepositoryVerticalSliceOperation:
    inspection = _artifact(session, "repository-inspection", "inspection-job")
    driver = driver.transition(
        lambda state: state.record_repository_inspection(("src",), inspection)
    )
    return driver.transition(
        lambda state: state.delegate_assignment(
            operation=_operation(session),
            claim={
                "assignment_id": "implementation",
                "role": "worker",
                "owned_paths": ["src"],
            },
            worker_identity="worker:implementation",
            parent_agent_id="orchestrator:primary",
            created_at_ms=100,
            deadline_at_ms=10_000,
            resource_lease_ids=("lease:worker",),
        )
    )


def _record_result_and_verification(
    driver: RepositoryVerticalSliceOperation,
    session: SessionIdentity,
) -> tuple[RepositoryVerticalSliceOperation, ReceiptIdentity]:
    result = _artifact(session, "implementation-result", "worker-job")
    driver = driver.transition(
        lambda state: state.record_worker_result(
            artifact=result,
            evidence_id="implementation-evidence",
            watch_paths=("src",),
            creating_receipt_id="verification-receipt",
            observed_at_ms=300,
        )
    )
    receipt = _receipt(session)
    observation = {
        "receipt": receipt.as_dict(),
        "command": "python -m pytest tests/foundation",
        "exit_code": 0,
        "watched_paths": ["src"],
        "owned_paths": ["src"],
    }
    driver = driver.transition(
        lambda state: state.record_verification(observation)
    )
    return driver, receipt


def _approved_verdict() -> ReviewVerdict:
    return ReviewVerdict(
        reviewer_identity="reviewer:independent",
        worker_identity="worker:implementation",
        assignment_id="implementation",
        verification_receipt_id="verification-receipt",
        verdict="approved",
        evidence_ids=("implementation-evidence",),
    )


def _ready_supervision_driver(
    tmp_path: Path,
) -> tuple[RepositoryVerticalSliceOperation, ReadinessObservation]:
    checkpoint = tmp_path / "ready-supervision.json"
    session = _session()
    driver = _delegate(
        RepositoryVerticalSliceOperation.create(
            checkpoint, session, repository_root="E:/AgentRocko"
        ),
        session,
    )
    target = ProcessTarget(
        schema_version=PROCESS_TARGET_SCHEMA_VERSION,
        capsule=CapsuleIdentity(
            schema_version=CAPSULE_IDENTITY_SCHEMA_VERSION,
            service_id=session.service_id,
            build_id=session.build_id,
            instance_id="repository-worker",
        ),
        pid=123,
    )
    lease = LeaseIdentity(
        schema_version=1,
        service_id=session.service_id,
        build_id=session.build_id,
        instance_id=session.instance_id,
        session_id=session.session_id,
        lease_id="lease:supervision",
    )
    command = LifecycleCommand(
        schema_version=LIFECYCLE_COMMAND_SCHEMA_VERSION,
        command_id="start-repository-worker",
        operation="start",
        target=target,
        lease=lease,
    )
    path, rejection = driver.state.path.apply_lifecycle_command(command)
    assert rejection is None
    observation = ReadinessObservation(
        schema_version=READINESS_OBSERVATION_SCHEMA_VERSION,
        target=target,
        state="ready",
        lease=lease,
        error=ErrorIdentity(
            service_id=session.service_id, error_code=404, context_id="ctx-1"
        ),
        event=EventIdentity(
            schema_version=1,
            service_id=session.service_id,
            build_id=session.build_id,
            instance_id=session.instance_id,
            session_id=session.session_id,
            operation_id="repository-operation",
            job_id="supervision-job",
            event_id="supervision-event",
        ),
        receipt=_receipt(session),
    )
    path, rejection = path.observe_readiness(observation)
    assert rejection is None
    target_id = next(iter(path.supervision.targets))
    path = replace(
        path,
        supervision=SupervisionAuthorityState(
            targets={target_id: "ready"}, readiness_map={target_id: "ready"}
        ),
    )
    return driver.transition(lambda state: state._advance(path=path)), observation


def test_restart_recovery_propagates_exact_supervision_evidence_atomically(
    tmp_path: Path,
) -> None:
    driver, observation = _ready_supervision_driver(tmp_path)
    conservative = driver.state.recover_after_restart(
        observed_at_ms=200, checkpoint_id="checkpoint:empty"
    )
    assert not conservative.path.can_continue_after_reload
    recovered = RepositoryVerticalSliceOperation.recover_after_restart(
        driver.checkpoint_path,
        observed_at_ms=200,
        checkpoint_id="checkpoint:ready",
        current_supervision_evidence={"observations": [observation.as_dict()]},
        supervision_now=10,
    )

    assert recovered.state.path.can_continue_after_reload
    assert recovered.state.connection.as_dict()["state"]["can_continue_after_reload"]
    restored = RepositoryVerticalSliceOperation.reconstruct(driver.checkpoint_path)
    assert restored.state.to_dict() == recovered.state.to_dict()


@pytest.mark.parametrize(
    "evidence, now",
    (
        (lambda observation: {"observations": [{"observation": observation.as_dict(), "expires_at": 9}]}, 10),
        (lambda observation: {"observations": [{"observation": observation.as_dict(), "expires_at": 10}]}, 10),
        (lambda observation: {"observations": "malformed"}, 10),
        (lambda observation: [observation.as_dict(), {**observation.as_dict(), "state": "degraded"}], 10),
        (lambda observation: [{**observation.as_dict(), "target": {**observation.as_dict()["target"], "pid": 999}}], 10),
    ),
    ids=("stale", "expiry-boundary", "malformed", "contradictory", "identity-mismatched"),
)
def test_restart_recovery_fails_closed_for_noncurrent_supervision_evidence(
    tmp_path: Path,
    evidence: object,
    now: float,
) -> None:
    driver, observation = _ready_supervision_driver(tmp_path)
    recovered = RepositoryVerticalSliceOperation.recover_after_restart(
        driver.checkpoint_path,
        observed_at_ms=200,
        checkpoint_id="checkpoint:degraded",
        current_supervision_evidence=evidence(observation),
        supervision_now=now,
    )

    assert not recovered.state.path.can_continue_after_reload
    target_id = next(iter(recovered.state.path.supervision.targets))
    assert recovered.state.path.supervision.targets[target_id] == "degraded"
    assert recovered.state.path.supervision.readiness_map[target_id] == "unknown"


def test_complete_vertical_slice_survives_restart_without_stale_projection(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "repository-slice.json"
    session = _session()
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, session, repository_root="E:/AgentRocko"
    )
    driver = _delegate(driver, session)
    prior_projection = driver.state.connection

    recovered = RepositoryVerticalSliceOperation.recover_after_restart(
        checkpoint, observed_at_ms=200, checkpoint_id="checkpoint:restart-1"
    )
    assert recovered.state.connection.cursor.generation == 2
    assert recovered.state.connection.cursor.sequence == 0
    assert recovered.state.worker is not None
    assert recovered.state.worker.status == "waiting"
    replacement = recovered.replacement_snapshot_for(prior_projection)
    assert replacement.as_dict()["state"]["worker"]["status"] == "waiting"

    driver = recovered.transition(
        lambda state: state.resume_worker(observed_at_ms=201)
    )
    driver, receipt = _record_result_and_verification(driver, session)
    driver = driver.transition(
        lambda state: state.record_independent_review(_approved_verdict())
    )
    driver = driver.transition(
        lambda state: state.complete(receipt, observed_at_ms=400)
    )

    assert driver.state.path.operation_status == "completed"
    assert driver.state.worker is not None
    assert driver.state.worker.status == "released"
    assert driver.state.connection.as_dict()["state"] == {
        **driver.state.connection.as_dict()["state"],
        "operation_status": "completed",
        "completion_receipt_id": "verification-receipt",
        "review_verdict": "approved",
    }
    restored = RepositoryVerticalSliceOperation.reconstruct(checkpoint)
    assert restored.state.to_dict() == driver.state.to_dict()
    assert [item.artifact_id for item in restored.state.artifacts] == [
        "repository-inspection",
        "implementation-result",
    ]
    schema = json.loads(
        (SCHEMA_ROOT / "repository-vertical-slice.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, registry=_schema_registry())
    assert validator.is_valid(restored.state.to_dict())


def test_independent_review_failure_does_not_mutate_checkpoint(tmp_path: Path) -> None:
    checkpoint = tmp_path / "self-review.json"
    session = _session()
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, session, repository_root="E:/AgentRocko"
    )
    driver = _delegate(driver, session)
    driver, _ = _record_result_and_verification(driver, session)
    before = checkpoint.read_bytes()
    self_review = ReviewVerdict(
        reviewer_identity="worker:implementation",
        worker_identity="worker:implementation",
        assignment_id="implementation",
        verification_receipt_id="verification-receipt",
        verdict="approved",
        evidence_ids=("implementation-evidence",),
    )
    with pytest.raises(ValueError, match="cannot review their own work"):
        driver.transition(
            lambda state: state.record_independent_review(self_review)
        )
    assert checkpoint.read_bytes() == before


def test_completion_is_locked_before_independent_review(tmp_path: Path) -> None:
    checkpoint = tmp_path / "premature-completion.json"
    session = _session()
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, session, repository_root="E:/AgentRocko"
    )
    driver = _delegate(driver, session)
    driver, receipt = _record_result_and_verification(driver, session)
    before = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="reviewed work"):
        driver.transition(
            lambda state: state.complete(receipt, observed_at_ms=400)
        )
    assert checkpoint.read_bytes() == before


def test_recovery_after_worker_deadline_is_rejected_atomically(tmp_path: Path) -> None:
    checkpoint = tmp_path / "expired-recovery.json"
    session = _session()
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, session, repository_root="E:/AgentRocko"
    )
    driver = _delegate(driver, session)
    before = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="deadline_elapsed"):
        RepositoryVerticalSliceOperation.recover_after_restart(
            checkpoint,
            observed_at_ms=10_001,
            checkpoint_id="checkpoint:too-late",
        )
    assert checkpoint.read_bytes() == before


def test_tampered_client_projection_is_rejected_on_reconstruct(tmp_path: Path) -> None:
    checkpoint = tmp_path / "stale-projection.json"
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, _session(), repository_root="E:/AgentRocko"
    )
    payload = driver.state.to_dict()
    payload["connection"]["state"]["operation_status"] = "completed"
    checkpoint.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    with pytest.raises(ValueError, match="projection is stale"):
        RepositoryVerticalSliceOperation.reconstruct(checkpoint)


def test_artifact_from_another_operation_is_rejected_before_delegation(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "foreign-artifact.json"
    session = _session()
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, session, repository_root="E:/AgentRocko"
    )
    foreign = ArtifactIdentity(
        **{
            **session.as_dict(),
            "schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION,
            "operation_id": "foreign-operation",
            "job_id": "inspection-job",
            "artifact_id": "foreign-inspection",
        }
    )
    driver = driver.transition(
        lambda state: state.record_repository_inspection(("src",), foreign)
    )
    before = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="artifact operation_id"):
        driver.transition(
            lambda state: state.delegate_assignment(
                operation=_operation(session),
                claim={
                    "assignment_id": "implementation",
                    "role": "worker",
                    "owned_paths": ["src"],
                },
                worker_identity="worker:implementation",
                parent_agent_id="orchestrator:primary",
                created_at_ms=100,
                deadline_at_ms=10_000,
            )
        )
    assert checkpoint.read_bytes() == before


def test_half_composed_worker_checkpoint_is_rejected(tmp_path: Path) -> None:
    checkpoint = tmp_path / "missing-worker.json"
    session = _session()
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, session, repository_root="E:/AgentRocko"
    )
    driver = _delegate(driver, session)
    payload = driver.state.to_dict()
    payload["worker"] = None
    payload["mailbox"] = None
    checkpoint.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    with pytest.raises(ValueError, match="work path and retained worker"):
        RepositoryVerticalSliceOperation.reconstruct(checkpoint)


def test_missing_lifecycle_workspace_entry_is_rejected(tmp_path: Path) -> None:
    checkpoint = tmp_path / "missing-workspace-entry.json"
    session = _session()
    driver = RepositoryVerticalSliceOperation.create(
        checkpoint, session, repository_root="E:/AgentRocko"
    )
    driver = _delegate(driver, session)
    payload = driver.state.to_dict()
    entries = payload["workspace"]["entries"]
    payload["workspace"]["entries"] = [
        entry for entry in entries if entry["key"] != "assignment.claim"
    ]
    checkpoint.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    with pytest.raises(ValueError, match="assignment.claim"):
        RepositoryVerticalSliceOperation.reconstruct(checkpoint)
