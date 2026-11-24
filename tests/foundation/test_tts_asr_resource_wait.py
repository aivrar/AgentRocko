"""Retained ASR honors exact no-effect pressure replies; ambiguity never retries."""
import ast
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from agent_rocko import speech_effect_wait as waiting
from .test_tts_transcription_gateway import runtime as runtime, upload
from .test_tts_transcription_receipts import TOKEN, NAMESPACE, binding
from .test_tts_transcription_recovery import setup as setup, recover
from .test_tts_transcription_receipts import receipts as receipts
from .test_tts_application_services import _context
from agent_rocko.tts_private_api import TtsPrivateApiError


def transport(runtime, monkeypatch, answer):
    ns, module, store, registry, worker, calls = runtime
    clock = SimpleNamespace(value=0.0)
    clock.monotonic = lambda: clock.value
    async def sleep(seconds):
        clock.value += seconds
    monkeypatch.setattr(waiting, "time", clock)
    monkeypatch.setattr(waiting.asyncio, "sleep", sleep)
    def handle(request):
        payload = json.loads(request.content)
        calls.append(payload)
        return answer(len(calls), request, worker)
    real_client = httpx.AsyncClient
    ns["httpx"] = SimpleNamespace(Response=httpx.Response, Request=httpx.Request,
        AsyncClient=lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs))
    if os.environ.get("AR_ASR_BASELINE"):
        source = Path(os.environ["AR_ASR_BASELINE"])
        node = next(n for n in ast.parse(source.read_bytes()).body
                    if isinstance(n, ast.AsyncFunctionDef) and n.name == "_asr_infer")
        exec(compile(ast.Module([node], []), str(source), "exec"), ns)
    return ns, module, store, registry, worker, calls, clock


def deferred(worker, **overrides):
    return {"detail": {"code": "speech_resource_deferred", "native_effect_started": False,
                       "worker_id": worker.worker_id, "reason": "host_pressure_cpu: busy", **overrides}}


def submit(ns, module):
    return ns["transcribe_upload"](upload(), submission_id=TOKEN,
                                  binding_json=json.dumps(binding(module)))


def test_explicit_deferral_waits_then_completes_original_asr(runtime, monkeypatch):
    def answer(count, request, worker):
        assert worker.status == "busy" and worker.current_job == TOKEN
        return httpx.Response(503, json=deferred(worker)) if count < 3 else httpx.Response(200, json={"text": "A light."})
    ns, module, store, registry, worker, calls, clock = transport(runtime, monkeypatch, answer)
    result = asyncio.run(submit(ns, module))
    assert result["state"] == "completed" and result["result"]["text"] == "A light."
    assert len(calls) == 3 and calls[0] == calls[1] == calls[2]
    assert worker.status == "ready" and worker.current_job is None
    assert not (store.root / (TOKEN + ".wav")).exists()
    assert clock.value == 0.75


def test_exhausted_no_effect_wait_durably_refuses_and_releases(runtime, monkeypatch):
    ns, module, store, registry, worker, calls, clock = transport(runtime, monkeypatch,
        lambda count, request, worker: httpx.Response(503, json=deferred(worker)))
    result = asyncio.run(submit(ns, module))
    assert result["state"] == "failed" and result["reason_code"] == "asr.worker_deferred"
    assert result["worker_identity_sha256"] and not result["result_retained"]
    assert clock.value == 30.0 and 10 < len(calls) < 20
    assert worker.status == "ready" and worker.current_job is None
    assert not (store.root / (TOKEN + ".wav")).exists()
    before = len(calls)
    assert asyncio.run(submit(ns, module)) == result
    assert len(calls) == before


def test_capacity_refusal_settles_immediately_without_retries(runtime, monkeypatch):
    ns, module, store, registry, worker, calls, clock = transport(runtime, monkeypatch,
        lambda count, request, worker: httpx.Response(503, json=deferred(worker,
            reason='Speech is waiting for resources: insufficient_resources')))
    result = asyncio.run(submit(ns, module))
    assert result['state'] == 'failed' and result['reason_code'] == 'asr.worker_deferred'
    assert result['worker_identity_sha256'] and not result['result_retained']
    assert len(calls) == 1 and clock.value == 0
    assert worker.status == 'ready' and worker.current_job is None
    assert not (store.root / (TOKEN + '.wav')).exists()
    assert asyncio.run(submit(ns, module)) == result and len(calls) == 1


@pytest.mark.parametrize("variant", ["500", "generic", "started", "wrong_worker", "missing_code", "numeric_false"])
def test_nonproof_responses_remain_unknown_without_retry(runtime, monkeypatch, variant):
    def answer(count, request, worker):
        payload = deferred(worker)
        if variant == "generic":
            payload = {"detail": "temporarily unavailable"}
        if variant == "started":
            payload["detail"]["native_effect_started"] = True
        if variant == "wrong_worker":
            payload["detail"]["worker_id"] = "other"
        if variant == "missing_code":
            payload["detail"].pop("code")
        if variant == "numeric_false":
            payload["detail"]["native_effect_started"] = 0
        return httpx.Response(500 if variant == "500" else 503, json=payload)
    ns, module, store, registry, worker, calls, clock = transport(runtime, monkeypatch, answer)
    with pytest.raises((waiting.SpeechResourceWaitError, HTTPException)):
        asyncio.run(submit(ns, module))
    assert len(calls) == 1 and store.observe(TOKEN, NAMESPACE)["state"] == "unknown"
    assert worker.status == "busy" and (store.root / (TOKEN + ".wav")).exists()


@pytest.mark.parametrize("change", ["cancel", "owner"])
def test_wait_cancellation_or_worker_reassignment_does_not_redispatch(runtime, monkeypatch, change):
    ns, module, store, registry, worker, calls, clock = transport(runtime, monkeypatch,
        lambda count, request, worker: httpx.Response(503, json=deferred(worker)))
    async def changed(seconds):
        if change == "cancel":
            raise asyncio.CancelledError()
        worker.current_job = "replacement"
    monkeypatch.setattr(waiting.asyncio, "sleep", changed)
    with pytest.raises((asyncio.CancelledError, HTTPException)):
        asyncio.run(submit(ns, module))
    assert len(calls) == 1 and store.observe(TOKEN, NAMESPACE)["state"] == "unknown"
    assert worker.status == "busy"


def test_refusal_cannot_rewrite_unknown_or_another_worker(runtime):
    _, module, store, _, _, _ = runtime
    store.admit(TOKEN, binding(module))
    store.dispatch(TOKEN, NAMESPACE, "a" * 64)
    with pytest.raises(module.ReceiptError):
        store.defer_execution(TOKEN, NAMESPACE, "b" * 64)
    store.unsettled(TOKEN, NAMESPACE, before_dispatch=False)
    with pytest.raises(module.ReceiptError):
        store.defer_execution(TOKEN, NAMESPACE, "a" * 64)
    assert store.observe(TOKEN, NAMESPACE)["state"] == "unknown"



@pytest.mark.parametrize("lost_response", [False, True])
def test_durable_no_effect_refusal_releases_host_fence_without_an_automatic_retry(setup, monkeypatch, lost_response):
    registry, artifacts, operations, private, payload, state = setup
    def refused_upload(client, path, *, fields, chunks, **kwargs):
        state.posts += 1
        bound = json.loads(fields["binding_json"])
        token, namespace = fields["submission_id"], bound["authority_namespace"]
        assert private.admit(token, bound)
        private.dispatch(token, namespace, "d" * 64)
        private.defer_execution(token, namespace, "d" * 64)
        private.release_input(token, namespace)
        if lost_response:
            raise TtsPrivateApiError("lost response", ambiguous=True)
        return private.observe(token, namespace, include_result=True)
    monkeypatch.setattr("agent_rocko.tts_private_api.TtsPrivateApiClient.upload_audio_artifact", refused_upload)
    result = registry.invoke("tts.transcribe", _context(), payload)
    assert not result.ok and state.posts == 1
    original = operations.load("tts:original-asr")
    assert original.document["state"] == ("indeterminate" if lost_response else "rejected")
    recovered = recover(registry)
    assert recovered.ok and recovered.result["recovery"]["status"] == "known_rejected"
    assert operations.load("tts:original-asr").document["state"] == "rejected"
    assert state.posts == 1
    # Replaying the rejected request must never run again; explicit new identity may.
    registry.invoke("tts.transcribe", _context(), payload)
    assert state.posts == 1
    fresh = {**payload, "operation_id": "explicit-new-request", "idempotency_key": "explicit-new-request"}
    result = registry.invoke("tts.transcribe", _context(), fresh)
    assert result.error_code != "tts.transcription_pending" and state.posts == 2
