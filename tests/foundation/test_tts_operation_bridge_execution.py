"""Focused execution-guard tests for the public TTS operation bridge API."""

from unittest.mock import Mock

import pytest

from agent_rocko import legacy_api as agent_rocko
from agent_rocko.legacy_api import (
    ConnectionCursor, ConnectionEvent, ConnectionSnapshot, OperationAuthorityState,
    OperationIdentity, SessionIdentity, SharedIngressTtsRestartRequest,
    TtsOperationBridgeCheckpointStore, TtsOperationBridgeCommand,
    TtsOperationBridgeOutcome, TtsOperationBridgeResult,
    execute_tts_operation_bridge,
)
from agent_rocko.connection_authority import ConnectionUpdate


def _command(suffix=""):
    operation = OperationIdentity(1, "tts", "build", "instance", "session", f"operation{suffix}")
    session = SessionIdentity(1, "tts", "build", "instance", "session")
    return TtsOperationBridgeCommand(
        SharedIngressTtsRestartRequest("checkpoint.json", 4096, {"text": "hi"}, "artifact", 4096, 1.0, 0.1, 1),
        OperationAuthorityState(operation, status="ready"),
        ConnectionSnapshot(1, session, ConnectionCursor(1, 1, 0), {"status": "ready"}),
        ConnectionEvent(1, session, ConnectionCursor(1, 1, 1), "tts.restart", {"status": "running"}, ()),
    )


def _result(command):
    return TtsOperationBridgeResult(
        None, command.operation_state,
        ConnectionUpdate("duplicate", command.connection_snapshot, "checkpoint", 0),
    )


def _invoke(store, command, bridge):
    return execute_tts_operation_bridge(
        store, command, object(), submission_transport=object(),
        status_transport=object(), artifact_transport=object(), bridge=bridge,
    )


@pytest.fixture
def command():
    return _command()


@pytest.fixture
def store(tmp_path):
    return TtsOperationBridgeCheckpointStore(tmp_path / "tts-operation-bridge.checkpoint", 8192)


def test_root_import_contract_is_available():
    assert agent_rocko.TtsOperationBridgeOutcome is TtsOperationBridgeOutcome
    assert agent_rocko.execute_tts_operation_bridge is execute_tts_operation_bridge


def test_fresh_saves_command_before_one_bridge_and_exact_result(store, command):
    expected = _result(command)
    gateway = object()
    submission_transport = object()
    status_transport = object()
    artifact_transport = object()
    execution_token = object()
    recovery_policy = object()
    events = []
    original_save_command = store.save_command

    def save_command(value):
        result = original_save_command(value)
        events.append("command_saved")
        return result

    def bridge_call(*args, **kwargs):
        assert events == ["command_saved"]
        return expected

    store.save_command = save_command
    bridge = Mock(side_effect=bridge_call)
    outcome = execute_tts_operation_bridge(
        store, command, gateway,
        submission_transport=submission_transport,
        status_transport=status_transport,
        artifact_transport=artifact_transport,
        execution_token=execution_token,
        recovery_policy=recovery_policy,
        bridge=bridge,
    )
    assert isinstance(outcome, TtsOperationBridgeOutcome)
    assert outcome.completed and outcome.result is expected
    assert store.load() == expected
    bridge.assert_called_once_with(
        gateway, command,
        submission_transport=submission_transport,
        status_transport=status_transport,
        artifact_transport=artifact_transport,
        execution_token=execution_token,
        recovery_policy=recovery_policy,
    )


def test_restart_returns_persisted_result_without_work(store, command):
    first = _invoke(store, command, Mock(return_value=_result(command)))
    bridge = Mock(side_effect=AssertionError("restart replay"))
    second = _invoke(store, command, bridge)
    assert second == first
    bridge.assert_not_called()


@pytest.mark.parametrize("conflict", [False, True], ids=["equal", "conflicting"])
def test_persisted_command_barrier_is_indeterminate_and_not_replayed(store, command, conflict):
    store.save_command(command)
    bridge = Mock(side_effect=AssertionError("persisted command reached bridge"))
    outcome = _invoke(store, _command("-conflict") if conflict else command, bridge)
    assert outcome.status == "indeterminate_prior_attempt"
    bridge.assert_not_called()


def test_persistence_and_bridge_failures_retain_recovery_barrier(store, command):
    store.save_command = Mock(side_effect=OSError("cannot save command"))
    bridge = Mock()
    assert _invoke(store, command, bridge).status == "command_save_failed"
    bridge.assert_not_called()

    store = TtsOperationBridgeCheckpointStore(store.path, store.max_bytes)
    assert _invoke(store, command, Mock(side_effect=RuntimeError("failed"))).status == "bridge_failed"
    retry = Mock(side_effect=AssertionError("replay"))
    assert _invoke(store, command, retry).status == "indeterminate_prior_attempt"
    retry.assert_not_called()


def test_result_save_failure_retains_barrier(store, command):
    store.save_result = Mock(side_effect=OSError("cannot save result"))
    assert _invoke(store, command, Mock(return_value=_result(command))).status == "result_save_failed"
    retry = Mock(side_effect=AssertionError("replay"))
    assert _invoke(store, command, retry).status == "indeterminate_prior_attempt"
    retry.assert_not_called()


@pytest.mark.parametrize("payload", [
    b"not-json", b"{}", b"[]", b'{"unknown": 1}',
    b'{"schema_version":999,"record_kind":"command","projection":{}}',
    b'{"schema_version":1,"record_kind":"wrong","projection":{}}',
    b'{"schema_version":1,"record_kind":"command","record_kind":"result","projection":{}}',
])
def test_invalid_stored_data_fails_closed_before_bridge(store, command, payload):
    store.path.write_bytes(payload)
    bridge = Mock(side_effect=AssertionError("invalid checkpoint reached bridge"))
    assert _invoke(store, command, bridge).status == "checkpoint_invalid"
    bridge.assert_not_called()


def test_oversized_and_projection_invalid_data_fail_closed_before_bridge(store, command):
    store.path.write_bytes(b"x" * (store.max_bytes + 1))
    bridge = Mock(side_effect=AssertionError("oversized checkpoint reached bridge"))
    assert _invoke(store, command, bridge).status == "checkpoint_invalid"
    bridge.assert_not_called()

    store.path.write_text('{"schema_version":1,"record_kind":"command","projection":{"operation_state":[]}}')
    assert _invoke(store, command, bridge).status == "checkpoint_invalid"
    bridge.assert_not_called()
