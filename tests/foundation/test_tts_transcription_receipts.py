"""Retained ASR response recovery never redispatches unresolved/private work."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest


@pytest.fixture
def receipts():
    path = Path("engines/tts_server/server/transcription_receipts.py")
    spec = importlib.util.spec_from_file_location("test_asr_receipts", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GEN = "a" * 32
TOKEN = "asr-" + GEN + "-" + "b" * 32
NAMESPACE = "c" * 64
AUDIO = b"RIFF-small-audio-fixture"


def binding(module, audio=AUDIO):
    identity = dict(schema_version=1, input_artifact_id="sha256:" + module.digest(audio),
                    input_sha256=module.digest(audio), size_bytes=len(audio), media_type="audio/wav",
                    settings=dict(size="base", task="transcribe", word_timestamps=True, language=""))
    identity["semantic_sha256"] = module.digest(module.canonical_json(identity, 4096))
    identity.pop("schema_version")
    return dict(authority_namespace=NAMESPACE, operation_id="soundtrack-1", **identity)


async def pages(audio=AUDIO):
    yield audio


def gateway(module, store, *, infer_override=None, release_override=None):
    events = []

    async def acquire(token):
        events.append(("acquire", token))
        return SimpleNamespace(identity="d" * 64)

    async def infer(worker, path, settings):
        events.append(("infer", path.read_bytes(), dict(settings)))
        assert store.observe(TOKEN, NAMESPACE)["state"] == "dispatched"
        return {"text": "The firefly makes light.", "segments": [{"start": 1.0, "end": 2.0}]}

    def release(worker, token, identity):
        events.append(("release", token, identity))
        assert store.observe(token, NAMESPACE)["state"] == "completed"
        return True

    return module.RetainedTranscriptionGateway(store, acquire, lambda worker, token: worker.identity,
        infer_override or infer, release_override or release), events


def test_lost_response_recovers_exact_committed_result_after_gateway_restart_without_inference(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    service, events = gateway(receipts, store)
    result = asyncio.run(service.submit(TOKEN, binding(receipts), ".wav", pages()))
    assert result["state"] == "completed" and result["result_retained"]
    assert result["result_sha256"] == receipts.digest(receipts.canonical_json(result["result"], receipts.MAX_RESULT_BYTES))
    assert not (tmp_path / (TOKEN + ".wav")).exists()
    before = (tmp_path / "receipts.sqlite3").read_bytes()
    # The client lost this response; observation itself never writes or runs a worker.
    assert store.observe(TOKEN, NAMESPACE, include_result=True) == result
    assert (tmp_path / "receipts.sqlite3").read_bytes() == before
    restarted = receipts.TranscriptionReceiptStore(tmp_path, "e" * 32)
    assert restarted.observe(TOKEN, NAMESPACE, include_result=True) == result
    replay_service, replay_events = gateway(receipts, restarted)
    assert asyncio.run(replay_service.submit(TOKEN, binding(receipts), ".wav", pages())) == result
    assert not replay_events and [event[0] for event in events] == ["acquire", "infer", "release"]


def test_concurrent_same_token_has_one_dispatch_and_changed_input_conflicts(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def infer(worker, path, settings):
        calls.append(path.read_bytes())
        entered.set()
        await finish.wait()
        return {"text": "one result"}

    service, _ = gateway(receipts, store, infer_override=infer)

    async def run():
        first = asyncio.create_task(service.submit(TOKEN, binding(receipts), ".wav", pages()))
        await entered.wait()
        duplicate = await service.submit(TOKEN, binding(receipts), ".wav", pages())
        assert duplicate["state"] == "dispatched" and "result" not in duplicate
        with pytest.raises(receipts.ReceiptError, match="identity_conflict"):
            await service.submit(TOKEN, binding(receipts, b"other audio"), ".wav", pages(b"other audio"))
        finish.set()
        assert (await first)["state"] == "completed"

    asyncio.run(run())
    assert calls == [AUDIO]


def test_two_store_authorities_commit_only_one_admission(tmp_path, receipts):
    stores = [receipts.TranscriptionReceiptStore(tmp_path, GEN) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        admitted = list(pool.map(lambda store: store.admit(TOKEN, binding(receipts)), stores))
    assert sorted(admitted) == [False, True]


@pytest.mark.parametrize("failure", ["timeout", "cancel", "identity", "invalid_result"])
def test_uncertain_execution_keeps_worker_and_input_owned_and_never_replays(tmp_path, receipts, failure):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    release_calls = []

    async def infer(worker, path, settings):
        if failure == "timeout":
            raise TimeoutError("lost worker response")
        if failure == "cancel":
            raise asyncio.CancelledError()
        if failure == "identity":
            worker.identity = "f" * 64
            return {"text": "unbound"}
        return {"text": float("nan")}

    service, _ = gateway(receipts, store, infer_override=infer,
        release_override=lambda *args: release_calls.append(args))
    with pytest.raises((TimeoutError, asyncio.CancelledError, receipts.ReceiptError)):
        asyncio.run(service.submit(TOKEN, binding(receipts), ".wav", pages()))
    observation = store.observe(TOKEN, NAMESPACE)
    assert observation["state"] == "unknown" and not observation["result_retained"]
    assert (tmp_path / (TOKEN + ".wav")).read_bytes() == AUDIO and not release_calls
    restarted = receipts.TranscriptionReceiptStore(tmp_path, "e" * 32)
    replay, events = gateway(receipts, restarted)
    assert asyncio.run(replay.submit(TOKEN, binding(receipts), ".wav", pages())) == observation
    assert not events


def test_bad_actual_audio_is_rejected_before_worker_and_preexisting_file_is_not_deleted(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    service, events = gateway(receipts, store)
    with pytest.raises(receipts.ReceiptError, match="audio_identity_mismatch"):
        asyncio.run(service.submit(TOKEN, binding(receipts), ".wav", pages(b"wrong")))
    assert not events and store.observe(TOKEN, NAMESPACE)["state"] == "failed"
    assert not (tmp_path / (TOKEN + ".wav")).exists()
    token = "asr-" + GEN + "-" + "d" * 32
    collision = tmp_path / (token + ".wav")
    collision.write_bytes(b"foreign staged file")
    with pytest.raises(FileExistsError):
        asyncio.run(service.submit(token, binding(receipts), ".wav", pages()))
    assert collision.read_bytes() == b"foreign staged file" and not events


def test_capacity_refuses_before_worker_and_unknown_cannot_be_pruned(tmp_path, receipts, monkeypatch):
    monkeypatch.setattr(receipts, "MAX_PENDING", 1)
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    assert store.admit(TOKEN, binding(receipts))
    restarted = receipts.TranscriptionReceiptStore(tmp_path, "e" * 32)
    service, events = gateway(receipts, restarted)
    new_token = "asr-" + "e" * 32 + "-" + "f" * 32
    with pytest.raises(receipts.ReceiptError, match="receipt_capacity"):
        asyncio.run(service.submit(new_token, binding(receipts), ".wav", pages()))
    assert not events and store.observe(TOKEN, NAMESPACE)["state"] == "accepted"
    with pytest.raises(receipts.ReceiptError, match="attempt_unavailable"):
        store.observe(new_token, NAMESPACE)


@pytest.mark.parametrize("limit", ["MAX_ATTEMPTS", "MAX_STAGED_BYTES", "MAX_RETAINED_RESULT_BYTES"])
def test_other_capacity_bounds_refuse_admission_atomically(tmp_path, receipts, monkeypatch, limit):
    monkeypatch.setattr(receipts, limit, 0)
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    with pytest.raises(receipts.ReceiptError, match="receipt_capacity"):
        store.admit(TOKEN, binding(receipts))
    with pytest.raises(receipts.ReceiptError, match="attempt_unavailable"):
        store.observe(TOKEN, NAMESPACE)


def test_acknowledgment_checks_owner_digest_and_artifact_before_retiring_bytes(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    service, _ = gateway(receipts, store)
    result = asyncio.run(service.submit(TOKEN, binding(receipts), ".wav", pages()))
    artifact_id = "sha256:" + "f" * 64
    for namespace, sha in (("e" * 64, result["result_sha256"]), (NAMESPACE, "e" * 64)):
        with pytest.raises(receipts.ReceiptError):
            store.acknowledge(TOKEN, namespace, sha, artifact_id)
    store.acknowledge(TOKEN, NAMESPACE, result["result_sha256"], artifact_id)
    store.acknowledge(TOKEN, NAMESPACE, result["result_sha256"], artifact_id)
    retired = store.observe(TOKEN, NAMESPACE, include_result=True)
    assert not retired["result_retained"] and "result" not in retired
    assert retired["result_sha256"] == result["result_sha256"]
    assert retired["result_size_bytes"] == result["result_size_bytes"]
    # A later gateway can prune this acknowledged record, but cannot recreate its ID.
    restarted = receipts.TranscriptionReceiptStore(tmp_path, "e" * 32)
    new_token = "asr-" + "e" * 32 + "-" + "d" * 32
    assert restarted.admit(new_token, binding(receipts))
    with pytest.raises(receipts.ReceiptError, match="origin_unavailable"):
        restarted.admit(TOKEN, binding(receipts))


@pytest.mark.parametrize("damage", ["binding", "result"])
def test_corrupt_retained_bytes_never_return_a_result(tmp_path, receipts, damage):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    service, _ = gateway(receipts, store)
    asyncio.run(service.submit(TOKEN, binding(receipts), ".wav", pages()))
    with sqlite3.connect(store.path) as connection:
        connection.execute(f"UPDATE attempts SET {damage}=? WHERE submission_id=?", (b'{}', TOKEN))
    with pytest.raises(receipts.ReceiptError, match="receipt_corrupt"):
        store.observe(TOKEN, NAMESPACE, include_result=True)


def test_result_bound_and_cleanup_failure_do_not_fabricate_success_or_hide_committed_result(tmp_path, receipts, monkeypatch):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    monkeypatch.setattr(receipts, "MAX_RESULT_BYTES", 20)

    async def too_large(*args):
        return {"text": "x" * 30}

    service, _ = gateway(receipts, store, infer_override=too_large)
    with pytest.raises(receipts.ReceiptError, match="asr.outcome_unknown"):
        asyncio.run(service.submit(TOKEN, binding(receipts), ".wav", pages()))
    assert store.observe(TOKEN, NAMESPACE)["state"] == "unknown"


def test_worker_release_failure_keeps_the_known_committed_result_fetchable(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)

    def release(*args):
        raise OSError("cleanup failed")

    service, _ = gateway(receipts, store, release_override=release)
    result = asyncio.run(service.submit(TOKEN, binding(receipts), ".wav", pages()))
    assert result["state"] == "completed"
    assert store.observe(TOKEN, NAMESPACE, include_result=True) == result


@pytest.mark.parametrize("field,value", [("size_bytes", True), ("media_type", []),
    ("input_sha256", "e" * 64), ("semantic_sha256", "e" * 64)])
def test_invalid_bindings_never_admit(tmp_path, receipts, field, value):
    value_binding = binding(receipts)
    value_binding[field] = value
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    with pytest.raises(receipts.ReceiptError):
        store.admit(TOKEN, value_binding)
    with pytest.raises(receipts.ReceiptError, match="attempt_unavailable"):
        store.observe(TOKEN, NAMESPACE)


def test_observation_and_replay_are_namespace_private(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    store.admit(TOKEN, binding(receipts))
    other = {**binding(receipts), "authority_namespace": "e" * 64}
    with pytest.raises(receipts.ReceiptError, match="attempt_unavailable"):
        store.admit(TOKEN, other)
    with pytest.raises(receipts.ReceiptError, match="attempt_unavailable"):
        store.observe(TOKEN, "e" * 64, include_result=True)


def test_crash_before_dispatch_remains_unresolved_after_restart(tmp_path, receipts):
    store = receipts.TranscriptionReceiptStore(tmp_path, GEN)
    store.admit(TOKEN, binding(receipts))
    restarted = receipts.TranscriptionReceiptStore(tmp_path, "e" * 32)
    replay, events = gateway(receipts, restarted)
    result = asyncio.run(replay.submit(TOKEN, binding(receipts), ".wav", pages()))
    assert result["state"] == "accepted" and not events
