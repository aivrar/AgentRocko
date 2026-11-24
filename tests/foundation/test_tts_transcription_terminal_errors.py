"""Known rejection converges; post-dispatch validation never releases the host fence."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from agent_rocko.tts_private_api import TtsPrivateApiError
from .test_tts_application_services import _context
from .test_tts_transcription_recovery import setup as setup, recover
from .test_tts_transcription_receipts import receipts as receipts
from .test_tts_transcription_gateway import runtime as runtime, upload


def test_repeated_known_rejection_has_no_new_inference_or_poisoned_recovery_command(setup):
    registry, artifacts, operations, private, payload, state = setup
    state.fail_before_dispatch = True
    assert not registry.invoke("tts.transcribe", _context(), payload).ok
    first = recover(registry, "recover-first")
    assert first.ok
    original = operations.load("tts:original-asr")
    second = recover(registry, "recover-second")
    assert second.ok, second.error_message
    assert second.result == first.result
    assert operations.load("tts:original-asr") == original
    assert operations.load("tts:recover-second").document["state"] == "completed"
    calls = list(state.calls)
    assert recover(registry, "recover-second").result == second.result
    assert state.calls == calls and state.posts == 1


@pytest.mark.parametrize("failure", [422, 413, 409, "json"])
def test_actual_private_dispatch_failure_keeps_both_states_unresolved_and_blocks_renamed_upload(
    setup, monkeypatch, receipts, failure,
):
    registry, artifacts, operations, private, payload, state = setup
    workers = []

    async def acquire(token):
        worker = SimpleNamespace(token=token, identity="d" * 64)
        workers.append(worker)
        return worker

    async def infer(worker, path, settings):
        if failure == "json":
            raise json.JSONDecodeError("invalid worker JSON", "x", 0)
        return {"text": "A light."}

    def release(*args):
        raise AssertionError("unsettled worker was released")

    if failure != "json":
        def refused_completion(*args):
            raise receipts.ReceiptError("asr.invalid_result", failure)
        monkeypatch.setattr(private, "complete", refused_completion)

    gateway = receipts.RetainedTranscriptionGateway(private, acquire,
        lambda worker, token: worker.identity, infer, release)

    def upload(client, path, *, fields, chunks, **kwargs):
        state.posts += 1
        token, bound = fields["submission_id"], json.loads(fields["binding_json"])

        async def pages():
            for page in chunks:
                yield page

        try:
            return asyncio.run(gateway.submit(token, bound, ".wav", pages()))
        except receipts.ReceiptError as exc:
            # The real HTTP adapter forwards this private code/status unchanged.
            raise TtsPrivateApiError(exc.code, status=exc.status) from exc

    monkeypatch.setattr("agent_rocko.tts_private_api.TtsPrivateApiClient.upload_audio_artifact", upload)
    reply = registry.invoke("tts.transcribe", _context(), payload)
    assert not reply.ok
    original = operations.load("tts:original-asr")
    assert original.document["state"] == "indeterminate"
    attempt = original.document["private_transcription_attempt"]
    observed = private.observe(attempt["submission_id"], attempt["binding"]["authority_namespace"])
    assert observed["state"] == "unknown" and observed["worker_identity_sha256"] == "d" * 64
    assert (private.root / (attempt["submission_id"] + ".wav")).exists()
    renamed = {**payload, "operation_id": "renamed-asr", "idempotency_key": "renamed-asr"}
    assert registry.invoke("tts.transcribe", _context(), renamed).error_code == "tts.transcription_pending"
    assert len(workers) == 1 and state.posts == 1


def test_malformed_worker_json_crosses_real_gateway_http_boundary_as_unknown(runtime):
    from .test_tts_transcription_receipts import TOKEN, NAMESPACE, binding
    from fastapi import HTTPException
    ns, module, store, registry, worker, calls = runtime
    ns["result_bytes"] = b"{"
    with pytest.raises(HTTPException) as caught:
        asyncio.run(ns["transcribe_upload"](upload(), submission_id=TOKEN,
                                            binding_json=json.dumps(binding(module))))
    assert caught.value.status_code == 502
    assert caught.value.detail == "asr.outcome_unknown"
    assert store.observe(TOKEN, NAMESPACE)["state"] == "unknown"
    assert worker.status == "busy" and worker.current_job == TOKEN
    assert len(calls) == 1
