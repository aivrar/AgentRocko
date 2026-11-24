"""Focused checks for receipt-backed TTS repository verification."""

from __future__ import annotations

import socket
import subprocess

from agent_rocko.legacy_api import (
    ARTIFACT_IDENTITY_SCHEMA_VERSION,
    OPERATION_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    SESSION_IDENTITY_SCHEMA_VERSION,
    ArtifactIdentity,
    ConnectionUpdate,
    OperationAuthorityState,
    OperationIdentity,
    RepositoryVerticalSliceOperation,
    ReceiptIdentity,
    SessionIdentity,
    TtsOperationBridgeExecutionOutcome,
    TtsOperationBridgeResult,
    TtsRestartDispatchOutcome,
    compose_tts_repository_verification,
    record_tts_repository_result,
    record_tts_repository_verification,
)


def _session(session_id: str = "session") -> SessionIdentity:
    return SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "tts",
        "build",
        "instance",
        session_id,
    )


def _operation_identity(
    session: SessionIdentity, operation_id: str = "operation"
) -> OperationIdentity:
    return OperationIdentity(
        **{
            **session.as_dict(),
            "schema_version": OPERATION_IDENTITY_SCHEMA_VERSION,
            "operation_id": operation_id,
        }
    )


def _receipt(
    session: SessionIdentity, operation_id: str = "operation"
) -> ReceiptIdentity:
    operation = _operation_identity(session, operation_id)
    return ReceiptIdentity(
        **{
            **operation.as_dict(),
            "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION,
            "job_id": "job",
            "receipt_id": "receipt",
        }
    )


def _artifact(
    session: SessionIdentity,
    operation_id: str = "operation",
    artifact_id: str = "result",
    job_id: str = "job",
) -> ArtifactIdentity:
    operation = _operation_identity(session, operation_id)
    return ArtifactIdentity(
        **{
            **operation.as_dict(),
            "schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION,
            "job_id": job_id,
            "artifact_id": artifact_id,
        }
    )


def _bridge_result(
    session: SessionIdentity,
    *,
    operation_id: str = "operation",
    accepted: bool = True,
    status: str = "completed",
) -> TtsOperationBridgeResult:
    dispatch = (
        TtsRestartDispatchOutcome("fresh_submission", {"job_id": "job"})
        if accepted
        else None
    )
    receipt = _receipt(session, operation_id) if status == "completed" else None
    return TtsOperationBridgeResult(
        dispatch,
        OperationAuthorityState(
            _operation_identity(session, operation_id),
            status=status,
            completion_receipt=receipt,
        ),
        ConnectionUpdate("applied", None, "ok", 0),
    )


def _delegated_driver(tmp_path, session: SessionIdentity):
    driver = RepositoryVerticalSliceOperation.create(
        tmp_path / "slice.json", session, repository_root="repo"
    )
    inspection = _artifact(session, artifact_id="inspection")
    driver = driver.transition(
        lambda state: state.record_repository_inspection(("src",), inspection)
    )
    return driver.transition(
        lambda state: state.delegate_assignment(
            operation=_operation_identity(session),
            claim={
                "assignment_id": "work",
                "role": "worker",
                "owned_paths": ["src"],
            },
            worker_identity="worker",
            parent_agent_id="parent",
            created_at_ms=1,
            deadline_at_ms=100,
        )
    )


def _recorded_driver(
    tmp_path,
    session: SessionIdentity,
    *,
    creating_receipt_id: str = "receipt",
    artifact_job_id: str = "job",
):
    driver = _delegated_driver(tmp_path, session)
    result = _bridge_result(session)
    artifact = _artifact(session, job_id=artifact_job_id)
    outcome = TtsOperationBridgeExecutionOutcome("completed", result=result)
    recorded = record_tts_repository_result(
        driver,
        outcome,
        artifact,
        evidence_id="evidence",
        watch_paths=("src",),
        creating_receipt_id=creating_receipt_id,
        observed_at_ms=2,
    )
    return recorded, result, artifact


def _observation(session: SessionIdentity) -> dict[str, object]:
    return {
        "schema_version": 1,
        "receipt": _receipt(session).as_dict(),
        "command": (
            "python -m pytest "
            "tests/foundation/test_tts_repository_verification.py"
        ),
        "exit_code": 0,
        "watched_paths": ["src"],
        "owned_paths": ["src"],
    }


def _call(driver, result, artifact, observation):
    return record_tts_repository_verification(
        driver,
        result,
        artifact,
        observation,
        evidence_id="evidence",
    )


def test_exact_match_transitions_once_and_reconstructs(tmp_path, monkeypatch):
    session = _session()
    driver, result, artifact = _recorded_driver(tmp_path, session)
    transitions = []
    original_transition = RepositoryVerticalSliceOperation.transition

    def transition_spy(self, callback):
        transitions.append((self, callback))
        return original_transition(self, callback)

    monkeypatch.setattr(
        RepositoryVerticalSliceOperation, "transition", transition_spy
    )
    updated = _call(driver, result, artifact, _observation(session))

    assert updated is not driver
    assert len(transitions) == 1
    assert updated.state.path.verification is not None
    assert updated.state.path.verification.receipt == _receipt(session)
    assert RepositoryVerticalSliceOperation.reconstruct(driver.checkpoint_path) == updated
    assert compose_tts_repository_verification is record_tts_repository_verification


def test_rejections_preserve_checkpoint_bytes_and_never_transition(
    tmp_path, monkeypatch
):
    session = _session()
    calls = []
    original_transition = RepositoryVerticalSliceOperation.transition

    def transition_spy(self, callback):
        calls.append((self, callback))
        return original_transition(self, callback)

    monkeypatch.setattr(
        RepositoryVerticalSliceOperation, "transition", transition_spy
    )

    cases = []
    driver, result, artifact = _recorded_driver(
        tmp_path / "missing-result", session
    )
    cases.append((driver, None, artifact, _observation(session), "evidence"))

    driver, _, artifact = _recorded_driver(
        tmp_path / "rejected-result", session
    )
    cases.append(
        (
            driver,
            _bridge_result(session, accepted=False),
            artifact,
            _observation(session),
            "evidence",
        )
    )

    driver, _, artifact = _recorded_driver(
        tmp_path / "running-result", session
    )
    cases.append(
        (
            driver,
            _bridge_result(session, status="running"),
            artifact,
            _observation(session),
            "evidence",
        )
    )

    driver = _delegated_driver(tmp_path / "worker-running", session)
    cases.append(
        (
            driver,
            _bridge_result(session),
            _artifact(session),
            _observation(session),
            "evidence",
        )
    )

    driver, result, artifact = _recorded_driver(
        tmp_path / "bad-receipt", session
    )
    cases.append(
        (driver, result, artifact, _observation(_session("other")), "evidence")
    )

    driver, _, artifact = _recorded_driver(
        tmp_path / "bad-operation", session
    )
    cases.append(
        (
            driver,
            _bridge_result(session, operation_id="other"),
            artifact,
            _observation(session),
            "evidence",
        )
    )

    driver, result, _ = _recorded_driver(tmp_path / "bad-artifact", session)
    cases.append(
        (
            driver,
            result,
            _artifact(session, artifact_id="unrecorded"),
            _observation(session),
            "evidence",
        )
    )

    driver, result, artifact = _recorded_driver(tmp_path / "bad-path", session)
    bad_path = _observation(session)
    bad_path["watched_paths"] = ["tests"]
    cases.append((driver, result, artifact, bad_path, "evidence"))

    driver, result, artifact = _recorded_driver(tmp_path / "malformed", session)
    cases.append((driver, result, artifact, {"receipt": "bad"}, "evidence"))

    driver, result, artifact = _recorded_driver(
        tmp_path / "missing-evidence", session
    )
    cases.append((driver, result, artifact, _observation(session), "missing"))

    driver, result, artifact = _recorded_driver(
        tmp_path / "bad-creating-receipt",
        session,
        creating_receipt_id="other-receipt",
    )
    cases.append((driver, result, artifact, _observation(session), "evidence"))

    driver, result, artifact = _recorded_driver(
        tmp_path / "bad-artifact-job",
        session,
        artifact_job_id="other-job",
    )
    cases.append((driver, result, artifact, _observation(session), "evidence"))

    driver, result, artifact = _recorded_driver(
        tmp_path / "bad-owned-path", session
    )
    bad_owned_path = _observation(session)
    bad_owned_path["owned_paths"] = ["tests"]
    cases.append((driver, result, artifact, bad_owned_path, "evidence"))

    for driver, result, artifact, observation, evidence_id in cases:
        before = driver.checkpoint_path.read_bytes()
        prior_calls = len(calls)
        returned = record_tts_repository_verification(
            driver,
            result,
            artifact,
            observation,
            evidence_id=evidence_id,
        )
        assert returned is driver
        assert len(calls) == prior_calls
        assert driver.checkpoint_path.read_bytes() == before


def test_duplicate_after_reload_preserves_checkpoint(tmp_path, monkeypatch):
    session = _session()
    driver, result, artifact = _recorded_driver(tmp_path, session)
    updated = _call(driver, result, artifact, _observation(session))
    restored = RepositoryVerticalSliceOperation.reconstruct(updated.checkpoint_path)
    before = restored.checkpoint_path.read_bytes()
    calls = []
    original_transition = RepositoryVerticalSliceOperation.transition

    def transition_spy(self, callback):
        calls.append((self, callback))
        return original_transition(self, callback)

    monkeypatch.setattr(
        RepositoryVerticalSliceOperation, "transition", transition_spy
    )
    assert _call(restored, result, artifact, _observation(session)) is restored
    assert not calls
    assert restored.checkpoint_path.read_bytes() == before


def test_composer_opens_no_process_or_network_boundary(tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("execution boundary opened")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)

    session = _session()
    driver, result, artifact = _recorded_driver(tmp_path, session)
    updated = _call(driver, result, artifact, _observation(session))
    assert updated.state.path.verification is not None
