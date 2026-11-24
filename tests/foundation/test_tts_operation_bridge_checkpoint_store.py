"""Focused safety and restart-boundary tests for the checkpoint store."""
import dataclasses
import json
import os
from pathlib import Path

import pytest

import agent_rocko.tts_operation_bridge_checkpoint_store as checkpoint_store
from agent_rocko.legacy_api import (
    ConnectionCursor,
    ConnectionEvent,
    ConnectionSnapshot,
    OperationAuthorityState,
    OperationIdentity,
    SessionIdentity,
    SharedIngressTtsRestartRequest,
    TtsOperationBridgeCheckpointError,
    TtsOperationBridgeCheckpointStore,
    TtsOperationBridgeCommand,
    TtsOperationBridgeResult,
)
from agent_rocko.connection_authority import ConnectionUpdate
from agent_rocko.tts_artifact_workflow import TtsArtifactWorkflowOutcome
from agent_rocko.tts_restart_dispatcher import TtsRestartDispatchOutcome


def _command() -> TtsOperationBridgeCommand:
    operation = OperationIdentity(1, "tts", "build", "instance", "session", "operation")
    session = SessionIdentity(1, "tts", "build", "instance", "session")
    return TtsOperationBridgeCommand(
        request=SharedIngressTtsRestartRequest(
            "checkpoint.json", 4096, {"text": "hi"}, "artifact", 4096, 1.0, 0.1, 1
        ),
        operation_state=OperationAuthorityState(operation, status="ready"),
        connection_snapshot=ConnectionSnapshot(1, session, ConnectionCursor(1, 1, 0), {"status": "ready"}),
        connection_event=ConnectionEvent(
            1, session, ConnectionCursor(1, 1, 1), "tts.restart", {"status": "running"}, ()
        ),
    )


def _result() -> TtsOperationBridgeResult:
    command = _command()
    return TtsOperationBridgeResult(
        dispatch_outcome=None,
        operation_state=command.operation_state,
        connection_update=ConnectionUpdate("duplicate", command.connection_snapshot, "checkpoint", 0),
    )


def test_root_import_contract_and_round_trip_fresh_instance(tmp_path):
    path = tmp_path / "checkpoint.json"
    command = _command()
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(command)
    restored = TtsOperationBridgeCheckpointStore(path, 4096).load()
    assert restored == command
    assert set(TtsOperationBridgeCheckpointStore.__dict__) >= {"save", "load"}


def test_missing_and_oversized_are_bounded(tmp_path):
    path = tmp_path / "checkpoint"
    assert TtsOperationBridgeCheckpointStore(path, 32).load() is None
    path.write_bytes(b"x" * 33)
    with pytest.raises(TtsOperationBridgeCheckpointError):
        TtsOperationBridgeCheckpointStore(path, 32).load()


@pytest.mark.parametrize(
    "raw",
    [
        b"{\"schema_version\":1,\"record_kind\":\"command\",\"projection\":{}}",
        b"{\"schema_version\":1,\"record_kind\":\"command\",\"record_kind\":\"result\",\"projection\":{}}",
        b"not-json",
        b"\xff",
    ],
)
def test_invalid_records_rejected(tmp_path, raw):
    path = tmp_path / "checkpoint"
    path.write_bytes(raw)
    with pytest.raises(TtsOperationBridgeCheckpointError):
        TtsOperationBridgeCheckpointStore(path, 4096).load()


def test_bool_and_nonpositive_limits_rejected(tmp_path):
    for limit in (True, False, 0, -1, 1.5):
        with pytest.raises(ValueError):
            TtsOperationBridgeCheckpointStore(tmp_path / "x", limit)


def test_failed_save_preserves_existing_checkpoint(tmp_path):
    path = tmp_path / "checkpoint"
    command = _command()
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(command)
    original = path.read_bytes()
    with pytest.raises((TypeError, TtsOperationBridgeCheckpointError)):
        store.save(object())
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(f".{path.name}.*"))


def test_replace_failure_preserves_existing_checkpoint_and_cleans_temp(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint"
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(_command())
    original = path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(TtsOperationBridgeCheckpointError):
        store.save(_command())
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(f".{path.name}.*"))


def test_save_fsyncs_parent_directory_after_replace(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint"
    calls = []

    def recording_replace(source, destination):
        calls.append(("replace", Path(source), Path(destination)))

    def recording_fsync_directory(parent):
        calls.append(("fsync_directory", Path(parent)))

    monkeypatch.setattr(checkpoint_store.os, "replace", recording_replace)
    monkeypatch.setattr(checkpoint_store, "_fsync_directory", recording_fsync_directory)
    TtsOperationBridgeCheckpointStore(path, 4096).save(_command())
    assert [call[0] for call in calls] == ["replace", "fsync_directory"]
    assert calls[0][2] == path
    assert calls[1][1] == path.parent


def test_load_rejects_checkpoint_replaced_between_validation_and_open(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint"
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(_command())
    replacement = tmp_path / "replacement"
    replacement.write_bytes(path.read_bytes())
    real_open = os.open
    replaced = False

    def replace_before_open(name, flags, *args):
        nonlocal replaced
        if not replaced and os.fspath(name) == os.fspath(path):
            replaced = True
            os.replace(replacement, path)
        return real_open(name, flags, *args)

    monkeypatch.setattr(os, "open", replace_before_open)
    with pytest.raises(TtsOperationBridgeCheckpointError, match="changed while opening"):
        store.load()


def test_result_projection_is_supported(tmp_path):
    path = tmp_path / "result"
    result = _result()
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save_result(result)
    assert store.load_result() == result


def test_result_projection_preserves_existing_durable_outcome_codec(tmp_path):
    path = tmp_path / "result"
    result = dataclasses.replace(
        _result(),
        dispatch_outcome=TtsRestartDispatchOutcome(
            "fresh_submission", TtsArtifactWorkflowOutcome("ok")
        ),
    )
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save_result(result)

    assert store.load_result() == result


def test_result_durable_mapping_cannot_collide_with_command_byte_tag(tmp_path):
    path = tmp_path / "result"
    result = dataclasses.replace(
        _result(),
        dispatch_outcome=TtsRestartDispatchOutcome(
            "fresh_submission", {"__tts_checkpoint_bytes__": "ordinary value"}
        ),
    )
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save_result(result)

    assert store.load_result() == result


def test_mapping_and_any_payloads_restore_nested_bytes(tmp_path):
    path = tmp_path / "checkpoint"
    command = _command()
    command = dataclasses.replace(
        command,
        request=dataclasses.replace(
            command.request,
            synthesis_request={"audio": b"\x00\xff", "segments": [b"one", {"tail": b"two"}]},
        ),
    )
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(command)

    assert store.load_command() == command


def test_scalar_mapping_projection_is_rejected(tmp_path):
    path = tmp_path / "checkpoint"
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(_command())
    payload = json.loads(path.read_text())
    payload["projection"]["connection_snapshot"]["state"] = "not-a-mapping"
    path.write_text(json.dumps(payload))

    with pytest.raises(TtsOperationBridgeCheckpointError, match="invalid projection"):
        store.load_command()


def test_deep_projection_is_rejected_before_recursive_decode(tmp_path):
    path = tmp_path / "checkpoint"
    store = TtsOperationBridgeCheckpointStore(path, 8192)
    store.save(_command())
    payload = json.loads(path.read_text())
    nested = "leaf"
    for _ in range(checkpoint_store.MAX_CHECKPOINT_DEPTH + 1):
        nested = [nested]
    payload["projection"]["request"]["synthesis_request"] = nested
    path.write_text(json.dumps(payload))

    with pytest.raises(TtsOperationBridgeCheckpointError, match="maximum depth"):
        store.load_command()


def test_deep_projection_is_rejected_before_write(tmp_path):
    path = tmp_path / "checkpoint"
    nested = "leaf"
    for _ in range(checkpoint_store.MAX_CHECKPOINT_DEPTH + 1):
        nested = [nested]
    command = _command()
    command = dataclasses.replace(
        command,
        request=dataclasses.replace(command.request, synthesis_request=nested),
    )

    with pytest.raises(TtsOperationBridgeCheckpointError, match="maximum depth"):
        TtsOperationBridgeCheckpointStore(path, 8192).save(command)
    assert not path.exists()


def test_boolean_schema_version_is_rejected(tmp_path):
    path = tmp_path / "checkpoint"
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(_command())
    payload = json.loads(path.read_text())
    payload["schema_version"] = True
    path.write_text(json.dumps(payload))

    with pytest.raises(TtsOperationBridgeCheckpointError, match="unsupported checkpoint schema"):
        store.load_command()


def test_json_parser_recursion_error_is_wrapped(tmp_path):
    path = tmp_path / "checkpoint"
    path.write_text("[" * 1200 + "0" + "]" * 1200)

    with pytest.raises(TtsOperationBridgeCheckpointError):
        TtsOperationBridgeCheckpointStore(path, 4096).load()


@pytest.mark.parametrize("field", ("request", "operation_state"))
def test_scalar_nested_command_projection_is_rejected(tmp_path, field):
    path = tmp_path / "checkpoint"
    store = TtsOperationBridgeCheckpointStore(path, 4096)
    store.save(_command())
    payload = json.loads(path.read_text())
    payload["projection"][field] = "not-a-mapping"
    path.write_text(json.dumps(payload))

    with pytest.raises(TtsOperationBridgeCheckpointError, match="invalid projection"):
        store.load_command()


def test_non_regular_file_rejected(tmp_path):
    path = tmp_path / "directory"
    path.mkdir()
    with pytest.raises(TtsOperationBridgeCheckpointError):
        TtsOperationBridgeCheckpointStore(path, 1024).load()
