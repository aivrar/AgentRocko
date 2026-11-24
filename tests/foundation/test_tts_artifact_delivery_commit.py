import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from unittest.mock import Mock

import pytest

from agent_rocko.contract_spine import CapabilityRegistration
import agent_rocko.tts_artifact_delivery_commit as delivery
from agent_rocko.tts_artifact_delivery_commit import (
    TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES,
    commit_tts_artifact_delivery,
    recover_tts_artifact_delivery,
    verify_tts_artifact_delivery,
)
from agent_rocko.tts_job_lifecycle import TtsJobLifecycleHandle


def _handle():
    registration = CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    return TtsJobLifecycleHandle("build", "instance", "capability", "model", "job", registration)


def _commit(tmp_path, store=None):
    store = store or Mock()
    artifact = tmp_path / "audio"
    receipt = tmp_path / "audio.json"
    value = commit_tts_artifact_delivery(
        _handle(), "audio", b"wave", "audio/wav", artifact, receipt, store, 16
    )
    return value, artifact, receipt, store


def test_commit_publishes_canonical_pair_and_retires_after_durability(tmp_path):
    receipt_raw, artifact, receipt, store = _commit(tmp_path)
    value = json.loads(receipt_raw)
    assert value["sha256"] == hashlib.sha256(b"wave").hexdigest()
    assert value["byte_size"] == 4
    assert artifact.read_bytes() == b"wave"
    assert receipt.read_bytes() == receipt_raw
    assert verify_tts_artifact_delivery(_handle(), "audio", artifact, receipt, 16, "audio/wav")
    store.retire.assert_called_once_with(_handle())


def test_exact_pair_is_idempotent_and_only_retires_again(tmp_path):
    receipt_raw, artifact, receipt, store = _commit(tmp_path)
    before = (artifact.stat().st_ino, receipt.stat().st_ino)
    assert commit_tts_artifact_delivery(
        _handle(), "audio", b"wave", "audio/wav", artifact, receipt, store, 16
    ) == receipt_raw
    assert (artifact.stat().st_ino, receipt.stat().st_ino) == before
    assert store.retire.call_count == 2


@pytest.mark.parametrize("which", ["artifact", "receipt"])
def test_differing_existing_member_fails_closed(tmp_path, which):
    artifact, receipt = tmp_path / "audio", tmp_path / "audio.json"
    (artifact if which == "artifact" else receipt).write_bytes(b"other")
    with pytest.raises(ValueError, match="differing"):
        commit_tts_artifact_delivery(
            _handle(), "audio", b"wave", "audio/wav", artifact, receipt, Mock(), 16
        )
    assert not (receipt if which == "artifact" else artifact).exists()


def test_oversized_existing_artifact_or_receipt_fails_closed(tmp_path):
    artifact, receipt = tmp_path / "audio", tmp_path / "audio.json"
    artifact.write_bytes(b"x" * 17)
    with pytest.raises(ValueError, match="size limit"):
        commit_tts_artifact_delivery(
            _handle(), "audio", b"wave", "audio/wav", artifact, receipt, Mock(), 16
        )
    artifact.unlink()
    receipt.write_bytes(b"x" * (TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES + 1))
    with pytest.raises(ValueError, match="size limit"):
        commit_tts_artifact_delivery(
            _handle(), "audio", b"wave", "audio/wav", artifact, receipt, Mock(), 16
        )


@pytest.mark.parametrize("content_type", ["audio/", "/wav", "audio"])
def test_malformed_media_type_fails_before_filesystem_mutation(tmp_path, content_type):
    with pytest.raises(ValueError, match="media type"):
        commit_tts_artifact_delivery(
            _handle(), "audio", b"wave", content_type,
            tmp_path / "missing" / "audio", tmp_path / "missing" / "audio.json",
            Mock(), 16,
        )
    assert not (tmp_path / "missing").exists()


def test_unbound_checkpoint_store_fails_before_filesystem_mutation(tmp_path):
    from agent_rocko.tts_job_lifecycle_checkpoint_store import TtsJobLifecycleCheckpointStore

    store = TtsJobLifecycleCheckpointStore(max_size=4096)
    with pytest.raises(ValueError, match="bound"):
        commit_tts_artifact_delivery(
            _handle(), "audio", b"wave", "audio/wav",
            tmp_path / "missing" / "audio", tmp_path / "missing" / "audio.json",
            store, 16,
        )
    assert not (tmp_path / "missing").exists()


def test_differing_or_oversized_leftover_stage_fails_closed(tmp_path):
    (tmp_path / ".audio.old.stage").write_bytes(b"wrong")
    with pytest.raises(ValueError, match="staged"):
        _commit(tmp_path)
    (tmp_path / ".audio.old.stage").write_bytes(b"x" * 17)
    with pytest.raises(ValueError, match="size limit"):
        _commit(tmp_path)


def test_resolved_alias_is_rejected_before_creating_directories(tmp_path):
    nested = tmp_path / "not-created"
    with pytest.raises(ValueError, match="same path"):
        commit_tts_artifact_delivery(
            _handle(), "audio", b"wave", "audio/wav",
            nested / ".." / "same", tmp_path / "same", Mock(), 16,
        )
    assert not nested.exists()


def test_target_and_parent_symlinks_are_rejected_without_replacement(tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"keep")
    target_link = tmp_path / "audio"
    parent_link = tmp_path / "linked-parent"
    try:
        target_link.symlink_to(target)
        parent_link.symlink_to(tmp_path, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("symlinks are unavailable")
    for artifact in (target_link, parent_link / "other"):
        with pytest.raises(ValueError, match="symlink"):
            commit_tts_artifact_delivery(
                _handle(), "audio", b"wave", "audio/wav",
                artifact, tmp_path / f"{artifact.name}.json", Mock(), 16,
            )
    assert target.read_bytes() == b"keep"
    assert target_link.is_symlink()


def test_hardlinked_artifact_and_receipt_are_rejected(tmp_path):
    artifact, receipt = tmp_path / "audio", tmp_path / "audio.json"
    artifact.write_bytes(b"wave")
    try:
        os.link(artifact, receipt)
    except OSError:
        pytest.skip("hard links are unavailable")
    with pytest.raises(ValueError, match="same file"):
        commit_tts_artifact_delivery(
            _handle(), "audio", b"wave", "audio/wav", artifact, receipt, Mock(), 16
        )


def test_fault_before_publish_leaves_no_final_files(tmp_path, monkeypatch):
    def fail(name):
        if name == "before_artifact_publish":
            raise RuntimeError("power loss")

    monkeypatch.setattr(delivery, "_fault_point", fail)
    with pytest.raises(RuntimeError, match="power loss"):
        _commit(tmp_path)
    assert not (tmp_path / "audio").exists()
    assert not (tmp_path / "audio.json").exists()
    assert not tuple(tmp_path.glob("*.stage"))


def test_fault_after_artifact_publish_is_completed_by_retry(tmp_path, monkeypatch):
    store = Mock()

    def fail(name):
        if name == "after_artifact_publish":
            raise RuntimeError("power loss")

    monkeypatch.setattr(delivery, "_fault_point", fail)
    with pytest.raises(RuntimeError, match="power loss"):
        _commit(tmp_path, store)
    assert (tmp_path / "audio").read_bytes() == b"wave"
    assert not (tmp_path / "audio.json").exists()
    assert tuple(tmp_path.glob(".*.stage"))
    monkeypatch.setattr(delivery, "_fault_point", lambda _name: None)
    assert recover_tts_artifact_delivery(
        _handle(), "audio", tmp_path / "audio", tmp_path / "audio.json",
        store, 16,
    )
    assert verify_tts_artifact_delivery(
        _handle(), "audio", tmp_path / "audio", tmp_path / "audio.json", 16, "audio/wav"
    )
    store.retire.assert_called_once_with(_handle())
    assert not tuple(tmp_path.glob(".*.stage"))


def test_recovery_rejects_incomplete_or_malformed_evidence(tmp_path):
    artifact, receipt = tmp_path / "audio", tmp_path / "audio.json"
    artifact.write_bytes(b"wave")
    with pytest.raises(ValueError, match="incomplete"):
        recover_tts_artifact_delivery(
            _handle(), "audio", artifact, receipt, Mock(), 16
        )
    receipt.write_bytes(b"not-json")
    with pytest.raises(ValueError, match="invalid"):
        recover_tts_artifact_delivery(
            _handle(), "audio", artifact, receipt, Mock(), 16
        )


def test_fault_before_retirement_keeps_pair_and_retry_retires(tmp_path, monkeypatch):
    def fail(name):
        if name == "before_retirement":
            raise RuntimeError("power loss")

    store = Mock()
    monkeypatch.setattr(delivery, "_fault_point", fail)
    with pytest.raises(RuntimeError, match="power loss"):
        _commit(tmp_path, store)
    assert verify_tts_artifact_delivery(
        _handle(), "audio", tmp_path / "audio", tmp_path / "audio.json", 16, "audio/wav"
    )
    store.retire.assert_not_called()
    monkeypatch.setattr(delivery, "_fault_point", lambda _name: None)
    _commit(tmp_path, store)
    store.retire.assert_called_once_with(_handle())


def test_retirement_failure_after_side_effect_is_recoverable(tmp_path):
    class Store:
        def __init__(self):
            self.calls = 0

        def retire(self, _handle):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("stopped during retirement")

    store = Store()
    with pytest.raises(RuntimeError, match="during retirement"):
        _commit(tmp_path, store)
    assert verify_tts_artifact_delivery(
        _handle(), "audio", tmp_path / "audio", tmp_path / "audio.json", 16, "audio/wav"
    )
    _commit(tmp_path, store)
    assert store.calls == 2


def test_fault_after_retirement_is_an_idempotent_exact_pair_retry(tmp_path, monkeypatch):
    store = Mock()

    def fail(name):
        if name == "after_retirement":
            raise RuntimeError("power loss")

    monkeypatch.setattr(delivery, "_fault_point", fail)
    with pytest.raises(RuntimeError, match="power loss"):
        _commit(tmp_path, store)
    monkeypatch.setattr(delivery, "_fault_point", lambda _name: None)
    _commit(tmp_path, store)
    assert store.retire.call_count == 2


def test_concurrent_exact_commits_publish_one_identical_pair(tmp_path, monkeypatch):
    barrier = Barrier(2)

    class Store:
        def __init__(self):
            self.calls = 0
            self.lock = Lock()

        def retire(self, _handle):
            with self.lock:
                self.calls += 1

    store = Store()

    def synchronize(name):
        if name == "before_artifact_publish":
            barrier.wait(timeout=2)

    monkeypatch.setattr(delivery, "_fault_point", synchronize)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _commit(tmp_path, store)[0], range(2)))
    assert results[0] == results[1]
    assert verify_tts_artifact_delivery(
        _handle(), "audio", tmp_path / "audio", tmp_path / "audio.json", 16,
        "audio/wav",
    )
    assert store.calls == 2
