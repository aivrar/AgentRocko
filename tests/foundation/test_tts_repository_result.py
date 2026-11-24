"""Focused composition tests for accepted TTS repository results."""

from __future__ import annotations

from agent_rocko.legacy_api import (
    ARTIFACT_IDENTITY_SCHEMA_VERSION,
    OPERATION_IDENTITY_SCHEMA_VERSION,
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    SESSION_IDENTITY_SCHEMA_VERSION,
    ArtifactIdentity,
    ConnectionUpdate,
    OperationAuthorityState,
    OperationIdentity,
    RepositoryVerticalSlice,
    RepositoryVerticalSliceOperation,
    ReceiptIdentity,
    SessionIdentity,
    TTS_OPERATION_BRIDGE_EXECUTION_INDETERMINATE_PRIOR_ATTEMPT,
    TtsOperationBridgeExecutionOutcome,
    TtsOperationBridgeResult,
    TtsRestartDispatchOutcome,
    record_tts_repository_result,
)


def _session(session_id: str = "session") -> SessionIdentity:
    return SessionIdentity(SESSION_IDENTITY_SCHEMA_VERSION, "tts", "build", "instance", session_id)


def _operation(session: SessionIdentity, operation_id: str = "operation") -> OperationIdentity:
    return OperationIdentity(**{**session.as_dict(), "schema_version": OPERATION_IDENTITY_SCHEMA_VERSION, "operation_id": operation_id})


def _artifact(session: SessionIdentity, operation_id: str = "operation") -> ArtifactIdentity:
    return ArtifactIdentity(**{**session.as_dict(), "schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION, "operation_id": operation_id, "job_id": "job", "artifact_id": "result"})


def _driver(tmp_path, session: SessionIdentity) -> RepositoryVerticalSliceOperation:
    driver = RepositoryVerticalSliceOperation.create(tmp_path / "slice.json", session, repository_root="repo")
    inspection = _artifact(session)
    inspection = ArtifactIdentity(**{**inspection.as_dict(), "artifact_id": "inspection"})
    driver = driver.transition(lambda state: state.record_repository_inspection(("src",), inspection))
    return driver.transition(lambda state: state.delegate_assignment(
        operation=_operation(session), claim={"assignment_id": "work", "role": "worker", "owned_paths": ["src"]},
        worker_identity="worker", parent_agent_id="parent", created_at_ms=1, deadline_at_ms=100,
    ))


def _result(session: SessionIdentity, *, accepted: bool = True, status: str = "completed", operation_id: str = "operation") -> TtsOperationBridgeResult:
    outcome = TtsRestartDispatchOutcome("fresh_submission", object()) if accepted else None
    operation = _operation(session, operation_id)
    receipt = None
    if status == "completed":
        receipt = ReceiptIdentity(**{**operation.as_dict(), "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION, "job_id": "job", "receipt_id": "receipt"})
    return TtsOperationBridgeResult(outcome, OperationAuthorityState(operation, status=status, completion_receipt=receipt), ConnectionUpdate("applied", None, "ok", 0))


def _outcome(
    session: SessionIdentity,
    *,
    accepted: bool = True,
    result_status: str = "completed",
    operation_id: str = "operation",
    status: str = "completed",
) -> TtsOperationBridgeExecutionOutcome:
    result = _result(
        session,
        accepted=accepted,
        status=result_status,
        operation_id=operation_id,
    )
    return TtsOperationBridgeExecutionOutcome(status, result=result)


def _call(driver, outcome, artifact):
    return record_tts_repository_result(driver, outcome, artifact, evidence_id="evidence", watch_paths=("src",), creating_receipt_id="receipt", observed_at_ms=2)


def test_accepted_matching_result_transitions_and_records_once(tmp_path, monkeypatch):
    session = _session()
    driver = _driver(tmp_path, session)
    transitions, records = [], []
    original_transition = RepositoryVerticalSliceOperation.transition
    original_record = RepositoryVerticalSlice.record_worker_result
    def transition_spy(self, callback):
        transitions.append((self, callback))
        return original_transition(self, callback)
    def record_spy(self, **kwargs):
        records.append((self, kwargs))
        return original_record(self, **kwargs)
    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", transition_spy)
    monkeypatch.setattr(RepositoryVerticalSlice, "record_worker_result", record_spy)

    updated = _call(driver, _outcome(session), _artifact(session))

    assert updated is not driver
    assert updated.state.artifacts[-1] == _artifact(session)
    assert len(transitions) == 1
    assert len(records) == 1
    assert RepositoryVerticalSliceOperation.reconstruct(driver.checkpoint_path) == updated


def test_failed_indeterminate_rejected_missing_and_invalid_preserve_checkpoint(tmp_path, monkeypatch):
    session = _session()
    driver = _driver(tmp_path, session)
    checkpoint = driver.checkpoint_path.read_bytes()
    transitions, records = [], []
    original_transition = RepositoryVerticalSliceOperation.transition
    original_record = RepositoryVerticalSlice.record_worker_result
    def transition_spy(self, callback):
        transitions.append((self, callback))
        return original_transition(self, callback)
    def record_spy(self, **kwargs):
        records.append((self, kwargs))
        return original_record(self, **kwargs)
    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", transition_spy)
    monkeypatch.setattr(RepositoryVerticalSlice, "record_worker_result", record_spy)

    for outcome, artifact in (
        (TtsOperationBridgeExecutionOutcome("bridge_failed"), _artifact(session)),
        (TtsOperationBridgeExecutionOutcome(TTS_OPERATION_BRIDGE_EXECUTION_INDETERMINATE_PRIOR_ATTEMPT), _artifact(session)),
        (_outcome(session, accepted=False), _artifact(session)),
        (_outcome(session, result_status="running"), _artifact(session)),
        (TtsOperationBridgeExecutionOutcome("completed"), _artifact(session)),
        (None, _artifact(session)),
        (_result(session), _artifact(session)),
        (_outcome(session), None),
    ):
        assert _call(driver, outcome, artifact) is driver
    assert record_tts_repository_result(driver, _outcome(session), _artifact(session), evidence_id="", watch_paths=("src",), creating_receipt_id="receipt", observed_at_ms=2) is driver

    assert not transitions
    assert not records
    assert driver.checkpoint_path.read_bytes() == checkpoint


def test_session_and_operation_mismatches_preserve_checkpoint(tmp_path, monkeypatch):
    session = _session()
    driver = _driver(tmp_path, session)
    checkpoint = driver.checkpoint_path.read_bytes()
    transitions, records = [], []
    original_transition = RepositoryVerticalSliceOperation.transition
    original_record = RepositoryVerticalSlice.record_worker_result
    def transition_spy(self, callback):
        transitions.append((self, callback))
        return original_transition(self, callback)
    def record_spy(self, **kwargs):
        records.append((self, kwargs))
        return original_record(self, **kwargs)
    monkeypatch.setattr(RepositoryVerticalSliceOperation, "transition", transition_spy)
    monkeypatch.setattr(RepositoryVerticalSlice, "record_worker_result", record_spy)

    assert _call(driver, _outcome(_session("other")), _artifact(session)) is driver
    assert _call(driver, _outcome(session, operation_id="other"), _artifact(session)) is driver
    assert _call(driver, _outcome(session), _artifact(session, operation_id="other")) is driver

    same_session_id_wrong_instance = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "omni",
        "other-build",
        "other-instance",
        session.session_id,
    )
    assert (
        _call(driver, _outcome(same_session_id_wrong_instance), _artifact(session))
        is driver
    )

    assert not transitions
    assert not records
    assert driver.checkpoint_path.read_bytes() == checkpoint
