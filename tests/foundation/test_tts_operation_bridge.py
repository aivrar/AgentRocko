"""Focused contract tests for the transport-neutral TTS operation bridge."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from agent_rocko import legacy_api as agent_rocko
from agent_rocko.legacy_api import (
    ConnectionCursor, ConnectionEvent, ConnectionSnapshot, OperationAuthorityState,
    OperationIdentity, SessionIdentity, SharedIngressTtsRestartRequest,
    TtsArtifactBytesResult, TtsArtifactContent, TtsArtifactWorkflowOutcome,
    TtsJobArtifactOutcome, TtsJobLifecycleHandle, TtsJobStartOutcome,
    TtsOperationBridgeCommand, TtsOperationBridgeResult, TtsRestartDispatchOutcome,
    dispatch_tts_restart_operation,
)
from agent_rocko.contract_spine import CapabilityRegistration


def _command(**changes):
    operation = OperationIdentity(1, "tts", "build", "instance", "session", "operation")
    session = SessionIdentity(1, "tts", "build", "instance", "session")
    values = {
        "request": SharedIngressTtsRestartRequest("checkpoint.json", 4096, {"text": "hi"}, "artifact", 4096, 1.0, .1, 1),
        "operation_state": OperationAuthorityState(operation, status="ready"),
        "connection_snapshot": ConnectionSnapshot(1, session, ConnectionCursor(1, 1, 0), {"status": "ready"}),
        "connection_event": ConnectionEvent(1, session, ConnectionCursor(1, 1, 1), "tts.restart", {"status": "running"}, ()),
        "operation_event": "run",
    }
    values.update(changes)
    return TtsOperationBridgeCommand(**values)


def _dispatch(kind="fresh_submission"):
    return Mock(return_value=TtsRestartDispatchOutcome(kind, Mock(status="ok")))


def test_accepted_command_dispatches_exactly_once_and_returns_authority_projection():
    dispatch = _dispatch()
    result = dispatch_tts_restart_operation(object(), _command(), submission_transport=object(), status_transport=object(), artifact_transport=object(), dispatch=dispatch)
    assert result.accepted
    assert result.operation_state.status == "running"
    assert result.connection_update.snapshot.cursor.sequence == 1
    dispatch.assert_called_once()


def test_stale_connection_and_illegal_operation_reject_without_dispatch():
    stale = _command(connection_event=ConnectionEvent(1, _command().connection_snapshot.session, ConnectionCursor(1, 1, 0), "x", {}, ()))
    dispatch = _dispatch()
    result = dispatch_tts_restart_operation(object(), stale, submission_transport=object(), status_transport=object(), artifact_transport=object(), dispatch=dispatch)
    assert result.dispatch_outcome is None
    assert result.connection_update.status == agent_rocko.CONNECTION_DUPLICATE
    assert result.operation_state == stale.operation_state
    dispatch.assert_not_called()

    illegal = _command(operation_state=OperationAuthorityState(_command().operation_state.operation, status="planning"))
    result = dispatch_tts_restart_operation(object(), illegal, submission_transport=object(), status_transport=object(), artifact_transport=object(), dispatch=dispatch)
    assert result.operation_rejection is not None
    assert result.operation_state == illegal.operation_state
    assert result.connection_update.snapshot == illegal.connection_snapshot
    dispatch.assert_not_called()


def test_mismatched_operation_and_connection_context_rejects_without_dispatch():
    command = _command()
    other = SessionIdentity(1, "tts", "build", "other-instance", "session")
    mismatched = _command(
        connection_snapshot=ConnectionSnapshot(
            1, other, command.connection_snapshot.cursor, {"status": "ready"}
        ),
        connection_event=ConnectionEvent(
            1, other, command.connection_event.cursor, "tts.restart",
            {"status": "running"}, (),
        ),
    )
    dispatch = _dispatch()
    result = dispatch_tts_restart_operation(
        object(), mismatched, submission_transport=object(),
        status_transport=object(), artifact_transport=object(), dispatch=dispatch,
    )
    assert not result.accepted
    assert result.connection_update.reason == "operation_context_mismatch"
    assert result.connection_update.snapshot == mismatched.connection_snapshot
    dispatch.assert_not_called()


def test_all_restart_branches_are_deterministic_and_failure_preserves_operation():
    for kind in ("fresh_submission", "checkpoint_continuation", "already_delivered"):
        result = dispatch_tts_restart_operation(object(), _command(), submission_transport=object(), status_transport=object(), artifact_transport=object(), dispatch=_dispatch(kind))
        assert result.dispatch_outcome.kind == kind
        assert result.operation_state.status == "running"
    failed = dispatch_tts_restart_operation(object(), _command(), submission_transport=object(), status_transport=object(), artifact_transport=object(), dispatch=_dispatch("invalid"))
    assert failed.dispatch_outcome.kind == "invalid"
    assert failed.operation_state.status == "ready"


def test_command_json_mapping_round_trip_and_root_exports():
    command = _command()
    rebuilt = TtsOperationBridgeCommand.from_dict(command.to_dict())
    assert rebuilt == command
    assert agent_rocko.TtsOperationBridgeCommand is TtsOperationBridgeCommand
    assert agent_rocko.dispatch_tts_restart_operation is dispatch_tts_restart_operation


def _lifecycle_handle():
    registration = CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 2, 100,
        {"host": "127.0.0.1", "port": 18080},
    )
    return TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "job", registration,
    )


def test_result_round_trip_preserves_handle_artifact_bytes_and_authorities():
    handle = _lifecycle_handle()
    artifact = TtsJobArtifactOutcome(
        "tts_job_artifact_success",
        result=TtsArtifactBytesResult(
            "artifact", b"RIFF-data", TtsArtifactContent("audio/wav", 9)
        ),
    )
    workflow = TtsArtifactWorkflowOutcome(
        "tts_artifact_workflow_success", handle=handle,
        start=TtsJobStartOutcome("tts_job_start_success", handle=handle),
        artifact=artifact,
    )
    dispatch = Mock(return_value=TtsRestartDispatchOutcome("fresh_submission", workflow))
    result = dispatch_tts_restart_operation(
        object(), _command(), submission_transport=object(),
        status_transport=object(), artifact_transport=object(), dispatch=dispatch,
    )
    encoded = result.to_dict()
    restored = TtsOperationBridgeResult.from_dict(encoded)

    assert restored == result
    assert restored.dispatch_outcome.outcome.artifact.result.content == b"RIFF-data"
    assert restored.dispatch_outcome.outcome.handle.registration == handle.registration
    dispatch.assert_called_once()


def test_rejected_result_round_trip_preserves_rejection_without_dispatch():
    command = _command(
        operation_state=OperationAuthorityState(
            _command().operation_state.operation, status="planning"
        )
    )
    dispatch = _dispatch()
    result = dispatch_tts_restart_operation(
        object(), command, submission_transport=object(),
        status_transport=object(), artifact_transport=object(), dispatch=dispatch,
    )
    restored = TtsOperationBridgeResult.from_dict(result.to_dict())
    assert restored == result
    assert restored.operation_rejection is not None
    dispatch.assert_not_called()


def test_result_codec_rejects_unknown_tags_fields_and_non_boolean_acceptance():
    command = _command(
        operation_state=OperationAuthorityState(
            _command().operation_state.operation, status="planning"
        )
    )
    result = dispatch_tts_restart_operation(
        object(), command, submission_transport=object(),
        status_transport=object(), artifact_transport=object(), dispatch=_dispatch(),
    )
    payload = result.to_dict()
    payload["accepted"] = "false"
    with pytest.raises(TypeError, match="accepted"):
        TtsOperationBridgeResult.from_dict(payload)

    accepted = dispatch_tts_restart_operation(
        object(), _command(), submission_transport=object(),
        status_transport=object(), artifact_transport=object(),
        dispatch=Mock(return_value=TtsRestartDispatchOutcome(
            "fresh_submission", TtsArtifactWorkflowOutcome("ok")
        )),
    ).to_dict()
    unknown = deepcopy(accepted)
    unknown["dispatch_outcome"]["outcome"] = {"tag": "Unknown", "fields": {}}
    with pytest.raises(ValueError, match="unsupported durable outcome tag"):
        TtsOperationBridgeResult.from_dict(unknown)
    extra = deepcopy(accepted)
    extra["dispatch_outcome"]["outcome"]["extra"] = True
    with pytest.raises(ValueError, match="unsupported durable outcome tag"):
        TtsOperationBridgeResult.from_dict(extra)
