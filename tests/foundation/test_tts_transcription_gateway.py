"""Execute actual private ASR routes with isolated stores and exact worker fixtures."""
import ast
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Optional

from fastapi import Form, HTTPException, Request, UploadFile
import httpx
import pytest

from .test_tts_transcription_receipts import AUDIO, GEN, NAMESPACE, TOKEN, binding


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    folder = Path("engines/tts_server/server")
    modules = []
    for name, filename in (("isolated_asr_receipts", "transcription_receipts.py"),
                           ("isolated_asr_registry", "worker_registry.py")):
        spec = importlib.util.spec_from_file_location(name, folder / filename)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        modules.append(module)
    receipt_module, worker_module = modules
    monkeypatch.setitem(sys.modules, "transcription_receipts", receipt_module)
    store = receipt_module.TranscriptionReceiptStore(tmp_path, GEN)
    registry = worker_module.WorkerRegistry(19000, 19001)
    process = SimpleNamespace(pid=42, poll=lambda: None)
    monkeypatch.setattr("agent_rocko.process_identity.observe_unreaped_child_exit", lambda p: p.poll())
    worker = worker_module.WorkerInfo("whisper-1", "whisper", 19000, "cpu",
        process=process, process_start_token="start:42", status="ready")
    registry.register(worker)
    monkeypatch.setattr("agent_rocko.process_identity.observe_process_identity",
        lambda pid, **kwargs: SimpleNamespace(state="running", process_start_token="start:42"))
    calls = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        async def aiter_bytes(self, **kwargs):
            if namespace.get("raise_transport"):
                raise httpx.ReadTimeout("fixture response lost")
            if namespace.get("replace_worker"):
                worker.process_start_token = "start:replacement"
            if namespace.get("replace_port"):
                worker.port += 1
            yield namespace.get("result_bytes", b'{"text":"A firefly glows."}')

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def json(self):
            return {"text": "legacy result"}

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["timeout"] == 600.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, *, json):
            calls.append((method, url, dict(json)))
            assert Path(json["audio_path"]).read_bytes() == AUDIO
            return Response()

        async def post(self, url, *, json):
            calls.append(("POST", url, dict(json)))
            assert Path(json["audio_path"]).read_bytes() == AUDIO
            return Response()

    async def acquire(**kwargs):
        return registry.atomic_pick_and_mark_busy("whisper", kwargs.get("job_id", "transcribe"))

    namespace = dict(_asr_receipts=store, registry=registry, time=__import__("time"),
        json=json, Path=Path, Optional=Optional, Form=Form, Request=Request, UploadFile=UploadFile,
        HTTPException=HTTPException, _ensure_whisper_worker_ready=acquire,
        _require_runtime_content_http=lambda model: None,
        asyncio=asyncio, httpx=SimpleNamespace(AsyncClient=Client, Response=httpx.Response, Request=httpx.Request), ReceiptError=receipt_module.ReceiptError,
        RetainedTranscriptionGateway=receipt_module.RetainedTranscriptionGateway,
        receipt_digest=receipt_module.digest, canonical_receipt_json=receipt_module.canonical_json,
        MAX_ASR_INPUT_BYTES=receipt_module.MAX_INPUT_BYTES, MAX_ASR_RESULT_BYTES=receipt_module.MAX_RESULT_BYTES,
        OUTPUT_DIR=tmp_path, _AUDIO_EXTS={".wav"}, _MAX_REFERENCE_AUDIO_BYTES=receipt_module.MAX_INPUT_BYTES,
        uuid=__import__("uuid"))
    names = {"_validate_transcription_choice", "_asr_store", "_asr_reservation_identity", "_asr_worker_identity", "_asr_infer", "_asr_release",
             "transcription_receipt_protocol", "transcription_attempt", "acknowledge_transcription",
             "_retained_transcription_upload", "transcribe_upload"}
    source = folder / "tts_api_server.py"
    nodes = [node for node in ast.parse(source.read_text()).body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    assert {node.name for node in nodes} == names
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), namespace)
    return namespace, receipt_module, store, registry, worker, calls


def upload(audio=AUDIO):
    stream = __import__("io").BytesIO(audio)
    return UploadFile(filename="soundtrack.wav", file=stream)


def test_opt_in_upload_dispatches_once_and_read_routes_never_run_or_change_state(runtime):
    ns, module, store, registry, worker, calls = runtime
    payload = json.dumps(binding(module))

    async def run():
        result = await ns["transcribe_upload"](upload(), submission_id=TOKEN, binding_json=payload)
        assert result["state"] == "completed" and worker.status == "ready" and worker.current_job is None
        saved = store.path.read_bytes()
        protocol = await ns["transcription_receipt_protocol"]()
        assert protocol["protocol_version"] == 1 and protocol["gateway_generation"] == GEN
        request = SimpleNamespace(headers={"X-AR-ASR-Namespace": NAMESPACE})
        observed = await ns["transcription_attempt"](TOKEN, request, include_result=True)
        assert result == observed and store.path.read_bytes() == saved
        repeated = await ns["transcribe_upload"](upload(), submission_id=TOKEN, binding_json=payload)
        assert repeated == result and len(calls) == 1
        assert registry.get(worker.worker_id) is worker

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["transport", "replacement", "port_replacement", "oversized"])
def test_failed_worker_response_keeps_reserved_worker_and_uncertainty(runtime, failure):
    ns, module, store, registry, worker, calls = runtime
    if failure == "transport":
        ns["raise_transport"] = True
    elif failure == "replacement":
        ns["replace_worker"] = True
    elif failure == "port_replacement":
        ns["replace_port"] = True
    else:
        ns["result_bytes"] = b"x" * (module.MAX_RESULT_BYTES + 1)
    with pytest.raises((httpx.ReadTimeout, HTTPException)):
        asyncio.run(ns["transcribe_upload"](upload(), submission_id=TOKEN, binding_json=json.dumps(binding(module))))
    assert len(calls) == 1 and store.observe(TOKEN, NAMESPACE)["state"] == "unknown"
    assert worker.status == "busy" and worker.current_job == TOKEN
    assert (store.root / (TOKEN + ".wav")).read_bytes() == AUDIO


@pytest.mark.parametrize("field", ["submission_id", "binding_json"])
def test_incomplete_receipt_upload_cannot_fall_back_to_legacy_inference(runtime, field):
    ns, module, store, registry, worker, calls = runtime
    kwargs = dict(submission_id=TOKEN, binding_json=json.dumps(binding(module)))
    kwargs[field] = None
    with pytest.raises(HTTPException) as error:
        asyncio.run(ns["transcribe_upload"](upload(), **kwargs))
    assert error.value.status_code == 422 and not calls and worker.status == "ready"


def test_observation_hides_other_namespace_and_acknowledges_only_matching_retained_result(runtime):
    ns, module, store, registry, worker, calls = runtime

    async def run():
        result = await ns["transcribe_upload"](upload(), submission_id=TOKEN, binding_json=json.dumps(binding(module)))
        with pytest.raises(HTTPException) as error:
            await ns["transcription_attempt"](TOKEN, SimpleNamespace(headers={"X-AR-ASR-Namespace": "e" * 64}))
        assert error.value.status_code == 404

        class Ack:
            headers = {"X-AR-ASR-Namespace": NAMESPACE}

            async def stream(self):
                yield json.dumps({"result_sha256": result["result_sha256"], "artifact_id": "sha256:" + "f" * 64}).encode()

        assert (await ns["acknowledge_transcription"](TOKEN, Ack()))["acknowledged"]
        assert not store.observe(TOKEN, NAMESPACE)["result_retained"] and len(calls) == 1

    asyncio.run(run())


def test_exact_reservation_release_refuses_replaced_pid_job_or_worker(runtime):
    ns, module, store, registry, worker, calls = runtime
    registry.atomic_pick_and_mark_busy("whisper", TOKEN)
    assert not registry.release_exact_reservation(worker, "other", 42, "start:42")
    assert not registry.release_exact_reservation(worker, TOKEN, 43, "start:42")
    assert not registry.release_exact_reservation(worker, TOKEN, 42, "other-start")
    assert worker.status == "busy"
    old = worker
    replacement = type(worker)(worker.worker_id, "whisper", 19000, "cpu", process=worker.process,
                               process_start_token="start:42", status="busy", current_job=TOKEN)
    registry.register(replacement)
    assert not registry.release_exact_reservation(old, TOKEN, 42, "start:42")
    assert replacement.status == "busy"


def test_legacy_upload_still_returns_raw_transcript_and_releases_its_worker(runtime):
    ns, module, store, registry, worker, calls = runtime
    result = asyncio.run(ns["transcribe_upload"](upload(), submission_id=None, binding_json=None,
        size="base", word_timestamps=False, language=None, task="transcribe"))
    assert result == {"text": "legacy result"} and len(calls) == 1
    assert worker.status == "ready" and worker.current_job is None
    assert not list(store.root.glob("transcribe_*.wav"))
    with pytest.raises(module.ReceiptError, match="attempt_unavailable"):
        store.observe(TOKEN, NAMESPACE)
