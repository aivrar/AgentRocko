"""Focused tests for bounded durable TTS lifecycle checkpoints."""

import json
import os

import pytest

from agent_rocko.contract_spine import CapabilityRegistration
from agent_rocko.tts_job_lifecycle import TtsJobLifecycleHandle
from agent_rocko.tts_job_lifecycle_checkpoint_store import (
    TtsJobLifecycleCheckpointError,
    TtsJobLifecycleCheckpointStore,
    TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED,
    TTS_JOB_LIFECYCLE_CHECKPOINT_NEWLY_RETIRED,
    TTS_JOB_LIFECYCLE_CHECKPOINT_ABSENT,
    TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE,
    TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING,
    TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED,
)


def _handle(job_id: str = "job-1") -> TtsJobLifecycleHandle:
    registration = CapabilityRegistration(
        1, "tts", "build-1", "instance-1", "cap-1", 7, 100,
        {"host": "127.0.0.1", "port": 18443},
    )
    return TtsJobLifecycleHandle("build-1", "instance-1", "cap-1", "model-x", job_id, registration)


def test_round_trip_and_overwrite(tmp_path):
    path = tmp_path / "nested" / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())
    assert store.load() == _handle()
    store.save(_handle("job-2"))
    assert store.load().job_id == "job-2"


def test_artifact_intent_checkpoint_round_trips_while_legacy_has_no_intent(tmp_path):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)

    store.save(_handle(), artifact_id="audio", max_bytes=1024)
    checkpoint = store.load_checkpoint()
    assert checkpoint.handle == _handle()
    assert checkpoint.artifact_id == "audio"
    assert checkpoint.max_bytes == 1024
    assert store.inspect().artifact_id == "audio"
    assert store.inspect().max_bytes == 1024

    store.save(_handle("legacy"))
    legacy = store.load_checkpoint()
    assert legacy.handle == _handle("legacy")
    assert legacy.artifact_id is None
    assert legacy.max_bytes is None
    assert store.inspect().artifact_id is None
    assert store.inspect().max_bytes is None


def test_artifact_intent_envelope_rejects_duplicate_json_keys(tmp_path):
    path = tmp_path / "job.json"
    path.write_text(
        "{\"schema_version\":1,\"handle\":"
        + json.dumps(_handle().as_dict())
        + ",\"artifact_id\":\"audio\",\"artifact_id\":\"other\",\"max_bytes\":16}",
        encoding="utf-8",
    )

    with pytest.raises(TtsJobLifecycleCheckpointError):
        TtsJobLifecycleCheckpointStore(path, max_size=4096).load_checkpoint()


@pytest.mark.parametrize(
    "envelope",
    [
        {"schema_version": 1, "handle": _handle().as_dict(), "artifact_id": "audio"},
        {"schema_version": 1, "handle": _handle().as_dict(), "max_bytes": 16},
        {"schema_version": 1, "handle": _handle().as_dict(), "artifact_id": " ", "max_bytes": 16},
        {"schema_version": 1, "handle": _handle().as_dict(), "artifact_id": "audio", "max_bytes": 0},
        {"schema_version": 1, "handle": _handle().as_dict(), "artifact_id": "audio", "max_bytes": True},
    ],
)
def test_partial_or_invalid_artifact_intent_envelope_fails_closed(tmp_path, envelope):
    path = tmp_path / "job.json"
    path.write_text(json.dumps(envelope), encoding="utf-8")

    with pytest.raises(TtsJobLifecycleCheckpointError):
        TtsJobLifecycleCheckpointStore(path, max_size=4096).load_checkpoint()


@pytest.mark.parametrize("artifact_id,max_bytes", [(None, 1), ("audio", None), ("", 1), ("audio", 0), ("audio", True)])
def test_save_rejects_partial_or_invalid_artifact_intent(tmp_path, artifact_id, max_bytes):
    store = TtsJobLifecycleCheckpointStore(tmp_path / "job.json", max_size=4096)

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.save(_handle(), artifact_id=artifact_id, max_bytes=max_bytes)


@pytest.mark.parametrize("state_name", ["active", "retiring", "retired"])
def test_inspect_classifies_each_durable_checkpoint_state(tmp_path, state_name):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle(state_name))
    if state_name != "active":
        os.replace(path, tmp_path / f".job.json.{state_name}")

    state = store.inspect()
    expected = {
        "active": TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE,
        "retiring": TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING,
        "retired": TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED,
    }[state_name]
    assert state.state == expected
    assert state.handle == _handle(state_name)


def test_inspect_classifies_clean_absence(tmp_path):
    state = TtsJobLifecycleCheckpointStore(
        tmp_path / "job.json", max_size=4096
    ).inspect()
    assert state.state == TTS_JOB_LIFECYCLE_CHECKPOINT_ABSENT


def test_oversized_read_is_bounded_and_rejected(tmp_path):
    path = tmp_path / "job.json"
    path.write_bytes(b"x" * 11)
    store = TtsJobLifecycleCheckpointStore(path, max_size=10)
    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.load()


@pytest.mark.parametrize("kind", ["missing", "directory", "malformed", "schema", "identity"])
def test_invalid_inputs_fail_closed(tmp_path, kind):
    path = tmp_path / "job.json"
    if kind == "directory":
        path.mkdir()
    elif kind == "malformed":
        path.write_bytes(b"not-json")
    elif kind == "schema":
        payload = _handle().as_dict()
        payload["schema_version"] = 99
        path.write_text(__import__("json").dumps(payload), encoding="utf-8")
    elif kind == "identity":
        payload = _handle().as_dict()
        payload["registration"]["build_id"] = "other"
        path.write_text(__import__("json").dumps(payload), encoding="utf-8")
    with pytest.raises(TtsJobLifecycleCheckpointError):
        TtsJobLifecycleCheckpointStore(path, max_size=4096).load()


@pytest.mark.parametrize("maximum", [0, -1, True, 1.5, "10"])
def test_invalid_maximum_is_rejected(tmp_path, maximum):
    with pytest.raises(ValueError):
        TtsJobLifecycleCheckpointStore(tmp_path / "job.json", max_size=maximum)


def test_failed_replace_preserves_last_valid_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle("old"))

    def fail_replace(*args):
        raise OSError("injected pre-replace failure")

    monkeypatch.setattr("agent_rocko.tts_job_lifecycle_checkpoint_store.os.replace", fail_replace)
    with pytest.raises(OSError):
        store.save(_handle("new"))
    assert store.load().job_id == "old"
    assert not list(tmp_path.glob(".*.tmp"))


def test_failed_directory_fsync_restores_last_valid_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle("old"))

    def fail_directory_fsync(directory):
        raise OSError("injected post-replace directory-fsync failure")

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store._fsync_directory",
        fail_directory_fsync,
    )
    with pytest.raises(OSError, match="post-replace"):
        store.save(_handle("new"))

    assert store.load().job_id == "old"
    assert not list(tmp_path.glob(".*.tmp"))
    assert not list(tmp_path.glob(".*.restore.*"))


def test_explicit_retirement_is_typed_and_idempotent(tmp_path):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())

    first = store.retire(_handle())
    assert first.status == TTS_JOB_LIFECYCLE_CHECKPOINT_NEWLY_RETIRED
    assert not path.exists()
    second = store.retire(_handle())
    assert second.status == TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED


def test_retirement_resume_reasserts_directory_durability(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    retired = tmp_path / ".job.json.retired"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())
    os.replace(path, retired)
    synced = []

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store._fsync_directory",
        synced.append,
    )
    result = store.retire(_handle())

    assert result.status == TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED
    assert synced == [tmp_path]


def test_retirement_resume_rejects_concurrent_retired_tombstone(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    retiring = tmp_path / ".job.json.retiring"
    retired = tmp_path / ".job.json.retired"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle("retiring"))
    os.replace(path, retiring)
    tombstone = _handle("already-retired").to_json()
    real_read_checkpoint = __import__(
        "agent_rocko.tts_job_lifecycle_checkpoint_store",
        fromlist=["_read_checkpoint"],
    )._read_checkpoint

    def read_then_create_tombstone(candidate, max_size):
        raw = real_read_checkpoint(candidate, max_size)
        if candidate == retiring:
            retired.write_bytes(tombstone)
        return raw

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store._read_checkpoint",
        read_then_create_tombstone,
    )
    with pytest.raises(TtsJobLifecycleCheckpointError, match="conflicting"):
        store.retire(_handle("retiring"))

    assert retired.read_bytes() == tombstone
    assert retiring.read_bytes() == _handle("retiring").to_json()


def test_retirement_resume_rejects_existing_retiring_retired_conflict(tmp_path):
    path = tmp_path / "job.json"
    retiring = tmp_path / ".job.json.retiring"
    retired = tmp_path / ".job.json.retired"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    retiring.write_bytes(_handle("retiring").to_json())
    tombstone = _handle("already-retired").to_json()
    retired.write_bytes(tombstone)

    with pytest.raises(TtsJobLifecycleCheckpointError, match="conflicting"):
        store.retire(_handle("retiring"))

    assert retired.read_bytes() == tombstone
    assert retiring.read_bytes() == _handle("retiring").to_json()


def test_retirement_resume_completes_interrupted_no_clobber_commit(tmp_path):
    path = tmp_path / "job.json"
    retiring = tmp_path / ".job.json.retiring"
    retired = tmp_path / ".job.json.retired"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    handle = _handle("retiring")
    retiring.write_bytes(handle.to_json())
    os.link(retiring, retired)

    result = store.retire(handle)

    assert result.status == TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED
    assert not retiring.exists()
    assert retired.read_bytes() == handle.to_json()


def test_retirement_resume_rejects_distinct_equal_marker_files(tmp_path):
    path = tmp_path / "job.json"
    retiring = tmp_path / ".job.json.retiring"
    retired = tmp_path / ".job.json.retired"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    payload = _handle("same-bytes").to_json()
    retiring.write_bytes(payload)
    retired.write_bytes(payload)

    with pytest.raises(TtsJobLifecycleCheckpointError, match="conflicting"):
        store.retire(_handle("same-bytes"))

    assert retiring.read_bytes() == payload
    assert retired.read_bytes() == payload


def test_retirement_rejects_mismatch_and_invalid_without_removing(tmp_path):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())
    original = path.read_bytes()
    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.retire(_handle("other"))
    assert path.read_bytes() == original
    path.write_bytes(b"malformed")
    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.retire(_handle())
    assert path.read_bytes() == b"malformed"


def test_retirement_rejects_oversized_checkpoint_without_removing(tmp_path):
    path = tmp_path / "job.json"
    original = b"x" * 11
    path.write_bytes(original)
    store = TtsJobLifecycleCheckpointStore(path, max_size=10)

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.retire(_handle())

    assert path.exists()
    assert path.read_bytes() == original


def test_retirement_rejects_non_regular_checkpoint_without_removing(tmp_path):
    path = tmp_path / "job.json"
    path.mkdir()
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.retire(_handle())

    assert path.exists()
    assert path.is_dir()


def test_retirement_read_permission_failure_preserves_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())
    original = path.read_bytes()
    path_open = type(path).open

    def deny_checkpoint_read(candidate, *args, **kwargs):
        if candidate.name == ".job.json.retiring":
            raise PermissionError("injected checkpoint read denial")
        return path_open(candidate, *args, **kwargs)

    # A mocked permission boundary is deterministic even when tests run as root.
    with monkeypatch.context() as context:
        context.setattr(type(path), "open", deny_checkpoint_read)
        with pytest.raises(TtsJobLifecycleCheckpointError):
            store.retire(_handle())

    assert path.exists()
    assert path.read_bytes() == original


def test_retirement_directory_fsync_failure_restores_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())
    original = path.read_bytes()

    calls = []

    def fail_first_directory_fsync(directory):
        calls.append(directory)
        if len(calls) == 1:
            raise OSError("post-remove fsync")

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store._fsync_directory",
        fail_first_directory_fsync,
    )
    with pytest.raises(OSError, match="post-remove"):
        store.retire(_handle())
    assert path.read_bytes() == original


def test_retirement_failure_before_atomic_move_preserves_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())
    original = path.read_bytes()
    real_replace = os.replace

    def fail_initial_move(source, destination):
        if source == path and destination.name == ".job.json.retiring":
            raise OSError("injected pre-move failure")
        return real_replace(source, destination)

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.os.replace",
        fail_initial_move,
    )
    with pytest.raises(TtsJobLifecycleCheckpointError, match="cannot be retired"):
        store.retire(_handle())
    assert path.read_bytes() == original


def test_retirement_never_removes_a_concurrent_replacement(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    acknowledged = _handle("acknowledged")
    replacement = _handle("replacement")
    store.save(acknowledged)
    original = path.read_bytes()
    real_replace = os.replace

    def move_then_replace(source, destination):
        result = real_replace(source, destination)
        if source == path and destination.name == ".job.json.retiring":
            path.write_bytes(replacement.to_json())
        return result

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.os.replace",
        move_then_replace,
    )
    result = store.retire(acknowledged)

    assert result.status == TTS_JOB_LIFECYCLE_CHECKPOINT_NEWLY_RETIRED
    assert store.load() == replacement
    assert (tmp_path / ".job.json.retired").read_bytes() == original


def test_retirement_restore_failure_keeps_recovery_bytes(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(_handle())
    original = path.read_bytes()

    def fail_directory_fsync(directory):
        raise OSError("injected directory fsync failure")

    def fail_restore_link(source, target, *, follow_symlinks=True):
        raise OSError("injected restore failure")

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store._fsync_directory",
        fail_directory_fsync,
    )
    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.os.link",
        fail_restore_link,
    )
    with pytest.raises(TtsJobLifecycleCheckpointError, match="is preserved"):
        store.retire(_handle())

    recovery = tmp_path / ".job.json.retiring"
    assert not path.exists()
    assert recovery.read_bytes() == original
