"""Owner-scoped canonical result recovery uses GET/import, never another ASR."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import _clone_json
from agent_rocko.tts_application_services import TtsApplicationOperationAuthority
from agent_rocko.tts_private_api import TtsPrivateApiError

from .test_tts_application_services import _context, _registry, _Runtime, _wav_bytes
from .test_tts_transcription_receipts import GEN, receipts as receipts


@pytest.fixture
def setup(tmp_path, monkeypatch, receipts):
    registry, artifacts, operations = _registry(tmp_path / "app", _Runtime(18190))
    private = receipts.TranscriptionReceiptStore(tmp_path / "private", GEN)
    audio = artifacts.put_bytes(_wav_bytes(320), media_type="audio/wav", producer="fixture")
    payload = dict(action="transcribe", operation_id="original-asr", idempotency_key="original-asr",
                   input_artifact_id=audio.artifact_id, word_timestamps=True)
    state = SimpleNamespace(lose_response=True, fail_before_dispatch=False, get_error=None,
        mutate=lambda value: value, acknowledgment_fails=False, barrier=None, posts=0, calls=[])

    def upload(client, path, *, fields, chunks, **kwargs):
        assert path == "/api/transcribe/upload"
        state.posts += 1
        binding = json.loads(fields["binding_json"])
        token = fields["submission_id"]
        # The correlation must already be durable before any upload headers/effect.
        saved = operations.load("tts:original-asr").document["private_transcription_attempt"]
        assert saved["submission_id"] == token and saved["binding"] == binding
        data = b"".join(chunks)
        assert hashlib.sha256(data).hexdigest() == binding["input_sha256"]
        assert private.admit(token, binding)
        namespace = binding["authority_namespace"]
        if state.fail_before_dispatch:
            private.unsettled(token, namespace, before_dispatch=True)
        else:
            private.dispatch(token, namespace, "d" * 64)
            private.complete(token, namespace, "d" * 64,
                {"text": "Luciferin makes light.", "words": [{"word": "light", "start": 1.0, "end": 2.0}]})
        private.release_input(token, namespace)
        if getattr(state, "before_upload_return", None) is not None:
            state.before_upload_return()
        if state.lose_response:
            raise TtsPrivateApiError("fixture response lost", ambiguous=True)
        return private.observe(token, namespace, include_result=True)

    def request(client, method, path, *, payload=None, maximum=None):
        state.calls.append((method, path))
        if path == "/api/transcribe/attempts/protocol":
            return dict(protocol_version=1, gateway_generation=GEN,
                        max_input_bytes=receipts.MAX_INPUT_BYTES, max_result_bytes=receipts.MAX_RESULT_BYTES)
        token = path.split("/attempts/", 1)[1].split("?", 1)[0].split("/", 1)[0]
        namespace = client.headers["X-AR-ASR-Namespace"]
        if method == "GET":
            if getattr(state, "advance_get", None) is not None:
                state.advance_get()
            if state.get_error:
                raise TtsPrivateApiError("fixture unavailable", status=state.get_error)
            if state.barrier is not None and "include_result=true" in path:
                state.barrier.wait(5)
            result = private.observe(token, namespace, include_result="include_result=true" in path)
            return state.mutate(result)
        assert method == "POST" and path.endswith("/acknowledge")
        if state.acknowledgment_fails:
            raise TtsPrivateApiError("fixture acknowledgment unavailable", status=503)
        private.acknowledge(token, namespace, payload["result_sha256"], payload["artifact_id"])
        return {"acknowledged": True}

    monkeypatch.setattr("agent_rocko.tts_private_api.TtsPrivateApiClient.upload_audio_artifact", upload)
    monkeypatch.setattr("agent_rocko.tts_private_api.TtsPrivateApiClient.request_json", request)
    return registry, artifacts, operations, private, payload, state


def recover(registry, command="recover-1", context=None):
    return registry.invoke("tts.transcribe", context or _context(), dict(action="recover_result",
        operation_id=command, idempotency_key=command, target_operation_id="original-asr"))


def test_lost_response_recovery_imports_exact_original_lineage_and_replays_without_any_call(setup):
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    assert operations.load("tts:original-asr").document["state"] == "indeterminate"
    renamed = {**payload, "operation_id": "renamed-asr", "idempotency_key": "renamed-asr"}
    assert registry.invoke("tts.transcribe", _context(), renamed).error_code == "tts.transcription_pending"
    first = recover(registry)
    assert first.ok, first.error_message
    result = first.result
    manifest = artifacts.verify(result["transcript_artifact"]["artifact_id"])
    assert manifest.operation_id == "original-asr" and manifest.job_id == "tts:original-asr"
    assert manifest.parent_artifact_ids == (payload["input_artifact_id"],)
    raw = b"".join(artifacts.iter_range(manifest.artifact_id))
    assert json.loads(raw)["_agent_rocko_operation_id"] == "original-asr"
    assert result["retained_result"]["recovered_after_response_loss"]
    assert result["recovery_operation_id"] == "recover-1" and state.posts == 1
    states = [operations.load("tts:original-asr", revision=entry.revision).document["state"] for entry in operations.history("tts:original-asr")]
    assert states == ["reserved", "reserved", "indeterminate", "completed"]
    prior_calls = list(state.calls)
    assert recover(registry).result == result
    assert registry.invoke("tts.transcribe", _context(), payload).result == result
    assert state.calls == prior_calls and state.posts == 1


def test_fresh_success_and_acknowledgment_failure_keep_exact_replay_known(setup):
    registry, artifacts, operations, private, payload, state = setup
    state.lose_response = False
    state.acknowledgment_fails = True
    first = registry.invoke("tts.transcribe", _context(), payload)
    assert first.ok and not first.result["retained_result"]["recovered_after_response_loss"]
    snapshot = operations.load("tts:original-asr")
    attempt = snapshot.document["private_transcription_attempt"]
    assert private.observe(attempt["submission_id"], attempt["binding"]["authority_namespace"])["result_retained"]
    prior = list(state.calls)
    assert registry.invoke("tts.transcribe", _context(), payload).result == first.result
    assert state.calls == prior and state.posts == 1


def test_read_status_never_imports_acknowledges_or_updates_app_state(setup):
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    before = operations.load("tts:original-asr")
    private_before = private.path.read_bytes()
    state.calls.clear()
    result = registry.invoke("tts.manage", _context(), {"action": "transcription_status", "operation_id": "original-asr"})
    assert result.ok and result.result["private_state"] == "completed"
    assert result.result["state"] == "indeterminate" and result.result["result_retained"]
    assert result.result["new_inference"] is False
    assert all(method == "GET" for method, path in state.calls)
    assert operations.load("tts:original-asr") == before and private.path.read_bytes() == private_before
    assert state.posts == 1


@pytest.mark.parametrize("field", ["submission_id", "origin_generation", "binding", "result_sha256", "result"])
def test_transplanted_or_changed_private_receipt_cannot_import_or_complete_target(setup, field):
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok

    def mutate(value):
        value = json.loads(json.dumps(value))
        if field == "binding":
            value[field]["operation_id"] = "another-operation"
        elif field == "result":
            value[field]["text"] = "modified"
        else:
            value[field] = "f" * 64
        return value

    state.mutate = mutate
    result = recover(registry)
    assert not result.ok
    assert operations.load("tts:original-asr").document["state"] == "indeterminate"
    assert state.posts == 1 and not any(path.endswith("/acknowledge") for method, path in state.calls)


def test_wrong_owner_and_non_transcription_target_are_refused_before_private_calls(setup):
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    before = list(state.calls)
    other = replace(_context(), principal=replace(_context().principal, principal_id="another-owner"))
    assert not recover(registry, context=other).ok
    assert not registry.invoke("tts.manage", other, {"action": "transcription_status", "operation_id": "original-asr"}).ok
    assert state.calls == before and state.posts == 1
    with pytest.raises(KeyError):
        operations.load("tts:recover-1")


@pytest.mark.parametrize("status", [404, 405])
def test_absent_or_unsupported_private_receipt_stays_unknown_without_fallback_upload(setup, status):
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    state.get_error = status
    result = recover(registry)
    assert result.ok and result.result["recovery"]["status"] == "unresolved"
    assert result.result["recovery"]["new_inference"] is False
    assert operations.load("tts:original-asr").document["state"] == "indeterminate"
    assert state.posts == 1


def test_legacy_unknown_is_not_given_a_new_token_or_any_private_recovery_call(setup):
    registry, artifacts, operations, private, payload, state = setup
    authority = TtsApplicationOperationAuthority(operations)
    original, _ = authority.reserve(operation_id="original-asr", owner_id=_context().principal.principal_id,
        idempotency_key="original-asr", capability_id="tts.transcribe", action="transcribe", request=payload,
        model="whisper")
    original = authority.transition(original, "indeterminate", failure_code="tts.private_outcome_unknown")
    result = recover(registry)
    assert result.ok and result.result["recovery"]["private_state"] == "unavailable"
    assert operations.load("tts:original-asr") == original
    assert not state.calls and state.posts == 0


def test_known_private_no_dispatch_rejection_releases_only_the_original_pending_fence(setup):
    registry, artifacts, operations, private, payload, state = setup
    state.fail_before_dispatch = True
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    result = recover(registry)
    assert result.ok and result.result["recovery"]["status"] == "known_rejected"
    original = operations.load("tts:original-asr")
    assert original.document["state"] == "rejected" and original.document["failure_code"] == "tts.private_not_dispatched"
    assert state.posts == 1


def test_two_recovery_commands_converge_on_one_original_artifact_and_terminal_transition(setup):
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    state.barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda command: recover(registry, command), ["recover-a", "recover-b"]))
    assert all(result.ok for result in results), [result.error_message for result in results]
    assert results[0].result["transcript_artifact"]["artifact_id"] == results[1].result["transcript_artifact"]["artifact_id"]
    assert state.posts == 1
    states = [operations.load("tts:original-asr", revision=entry.revision).document["state"] for entry in operations.history("tts:original-asr")]
    assert states.count("completed") == 1 and states.count("indeterminate") == 1


def test_moving_app_state_preserves_original_private_authority_namespace(setup, tmp_path):
    import shutil
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    prior_namespace = operations.load("tts:original-asr").document["private_transcription_attempt"]["binding"]["authority_namespace"]
    # Copy after all fixture writes/reads have closed; no live SQLite process.
    original_root = Path(operations.database_path).parent
    moved = tmp_path / "moved-app"
    shutil.copytree(original_root, moved)
    moved_registry, moved_artifacts, moved_operations = _registry(moved, _Runtime(18190))
    recovered = recover(moved_registry)
    assert recovered.ok and state.posts == 1
    assert moved_operations.load("tts:original-asr").document["private_transcription_attempt"]["binding"]["authority_namespace"] == prior_namespace


@pytest.mark.parametrize("unavailable", [False, True])
def test_recovery_uses_its_current_deadline_even_when_private_result_is_unavailable(setup, monkeypatch, unavailable):
    import time
    registry, artifacts, operations, private, payload, state = setup
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    clock = {"now": time.monotonic_ns()}
    monkeypatch.setattr(time, "monotonic_ns", lambda: clock["now"])
    state.advance_get = lambda: clock.update(now=clock["now"] + 3 * 10**9)
    state.get_error = 404 if unavailable else None
    context = replace(_context(), deadline_monotonic_ns=clock["now"] + 2 * 10**9)
    before = operations.load("tts:original-asr")
    result = recover(registry, context=context)
    assert not result.ok and operations.load("tts:original-asr") == before
    assert operations.load("tts:recover-1").document["state"] == "indeterminate"
    assert state.posts == 1


def test_original_late_failure_cannot_overwrite_a_separately_recovered_completion(setup):
    registry, artifacts, operations, private, payload, state = setup
    recovered = []
    state.before_upload_return = lambda: recovered.append(recover(registry))
    original_result = registry.invoke("tts.transcribe", _context(), payload)
    assert not original_result.ok and recovered[0].ok
    saved = operations.load("tts:original-asr")
    assert saved.document["state"] == "completed"
    assert saved.document["result"] == _clone_json(recovered[0].result)
    assert saved.document["result"]["recovery_operation_id"] == "recover-1"
    assert state.posts == 1
