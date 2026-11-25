"""Explicit no-effect pressure waits without spending generation-quality retries."""
import ast
import base64
import builtins
import io
import logging
from pathlib import Path
import sys
from types import SimpleNamespace
import threading
import uuid

import httpx
import pytest

from agent_rocko import speech_effect_wait as waiting
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from agent_rocko.speech_worker_resources import SpeechEffectDeferred, SpeechWorkerResources
from tests.foundation.test_creative_resource_backpressure import chunk_harness


def _clock(monkeypatch):
    clock = SimpleNamespace(value=0.0)
    clock.monotonic = lambda: clock.value
    clock.time = clock.monotonic
    clock.sleep = lambda n: setattr(clock, "value", clock.value + n)
    monkeypatch.setattr(waiting, "time", clock)
    return clock


def _response(status=503, detail=None):
    if detail is None:
        detail = SpeechEffectDeferred("worker-1", "host_pressure_ram: busy").as_detail()
    return httpx.Response(status, json={"detail": detail})


@pytest.mark.parametrize("asynchronous", [False, True])
def test_busy_no_effect_refusal_retries_only_same_worker_then_returns_success(monkeypatch, asynchronous):
    import asyncio
    clock = _clock(monkeypatch)
    calls = []
    def post():
        calls.append(True)
        return _response(detail=SpeechEffectDeferred("worker-1", "broker_busy").as_detail()) if len(calls) < 3 else _response(200)
    if asynchronous:
        async def pause(seconds):
            clock.value += seconds
        async def async_post():
            return post()
        monkeypatch.setattr(waiting, "asyncio", SimpleNamespace(sleep=pause))
        response = asyncio.run(waiting.async_post_with_resource_wait(async_post,
            worker_id="worker-1", is_current=lambda: True))
    else:
        response = waiting.post_with_resource_wait(post, worker_id="worker-1",
            cancelled=lambda: False, is_current=lambda: True)
    assert response.status_code == 200 and len(calls) == 3 and clock.value < 1
    with pytest.raises(waiting.SpeechResourceWaitError, match="another worker"):
        waiting._is_resource_refusal(_response(detail=SpeechEffectDeferred("worker-2", "broker_busy").as_detail()), "worker-1")


def _definitions(path, names, namespace):
    nodes = [n for n in ast.parse(Path(path).read_bytes()).body
             if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
    assert len(nodes) == len(names)
    for node in nodes:
        if isinstance(node, ast.FunctionDef):
            node.decorator_list = []
    import __future__
    exec(compile(ast.Module(nodes, []), path, "exec",
                 flags=__future__.annotations.compiler_flag), namespace)
    return namespace


def test_pre_effect_refusal_is_typed_only_after_exact_owner_recheck():
    resource = SpeechWorkerResources.__new__(SpeechWorkerResources)
    resource._lock = threading.RLock()
    resource.worker_id = "worker-1"
    resource.base = object()
    checks = []
    resource._check_allocations = lambda: checks.append(1)
    resource.broker = SimpleNamespace(effect_headroom=lambda _: "host_pressure_cpu: busy")
    with pytest.raises(SpeechEffectDeferred) as error:
        resource.before_effect()
    assert len(checks) == 2 and error.value.as_detail()["native_effect_started"] is False

    def expired():
        checks.append(1)
        if len(checks) == 2:
            raise GlobalResourceLeaseRejected("expired")
    checks.clear()
    resource._check_allocations = expired
    with pytest.raises(GlobalResourceLeaseRejected) as error:
        resource.before_effect()
    assert not isinstance(error.value, SpeechEffectDeferred)


@pytest.mark.parametrize("action", ["infer", "transcribe"])
def test_worker_returns_structured_no_effect_refusal_without_native_call(tmp_path, action):
    imports = []
    def importer(name, *args, **kwargs):
        imports.append(name)
        if name == "numpy":
            return SimpleNamespace()
        if name == "torch":
            return SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
        return builtins.__import__(name, *args, **kwargs)
    def refused(*args):
        raise SpeechEffectDeferred("worker-1", "host_pressure_loading: busy")
    class HttpError(Exception):
        def __init__(self, status_code, detail):
            self.status_code, self.detail = status_code, detail
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"unused")
    namespace = dict(__builtins__={**vars(builtins), "__import__": importer},
        SpeechEffectDeferred=SpeechEffectDeferred, HTTPException=HttpError,
        SpeechGenerationLimitError=waiting.SpeechGenerationLimitError,
        VibeVoiceReferenceError=type("VibeVoiceReferenceError", (Exception,), {}),
        TtsRuntimeContentError=type("TtsRuntimeContentError", (Exception,), {}),
        require_observed_runtime_content=lambda _: None, _model_name="whisper" if action == "transcribe" else "kokoro",
        _loaded=True, _load_lock=threading.RLock(), infer=refused, transcribe=refused,
        logger=logging.getLogger(__name__), time=SimpleNamespace(time=lambda: 1),
        gc=SimpleNamespace(collect=lambda: None), Path=Path, OUTPUT_DIR=tmp_path,
        VOICE_DIR=tmp_path, PROJECTS_OUTPUT=tmp_path)
    name = "api_" + action
    _definitions("engines/tts_server/server/tts_worker.py", {name}, namespace)
    req = SimpleNamespace(text="hello", params={}, audio_path=str(audio), size="base",
                          word_timestamps=True, language="en", task="transcribe", initial_prompt=None)
    with pytest.raises(HttpError) as error:
        namespace[name](req)
    assert error.value.status_code == 503
    assert error.value.detail == SpeechEffectDeferred("worker-1", "host_pressure_loading: busy").as_detail()
    assert set(imports) <= {"numpy", "torch", "agent_rocko.speech_verification"}
    # The pure recognizer validator may run before admission; no engine imports.


@pytest.mark.parametrize("change", ["cancel", "owner", "timeout"])
def test_wait_ends_without_dispatch_after_cancel_owner_change_or_deadline(monkeypatch, change):
    clock = _clock(monkeypatch)
    calls = []
    def post():
        calls.append(1)
        return _response()
    with pytest.raises(waiting.SpeechResourceWaitError):
        waiting.post_with_resource_wait(post, worker_id="worker-1",
            cancelled=lambda: change == "cancel" and bool(calls),
            is_current=lambda: change != "owner" or not calls)
    assert len(calls) == 1 if change != "timeout" else 10 <= len(calls) <= 20
    assert clock.value <= 30.001


@pytest.mark.parametrize("response", [_response(500), _response(503, "generic failure"),
    _response(503, {**SpeechEffectDeferred("worker-1", "host_pressure_ram").as_detail(), "native_effect_started": True})])
def test_unknown_or_native_failures_are_never_pressure_retried(monkeypatch, response):
    _clock(monkeypatch)
    calls = []
    result = waiting.post_with_resource_wait(lambda: (calls.append(1), response)[1],
        worker_id="worker-1", cancelled=lambda: False, is_current=lambda: True)
    assert result is response and len(calls) == 1


def test_synthesis_gateway_keeps_one_exact_reservation_through_pressure(monkeypatch):
    clock = _clock(monkeypatch)
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace(load=lambda *args, **kwargs: [0.1]))
    worker = SimpleNamespace(worker_id="worker-1", port=1111, status="busy", current_job="job",
                             process=SimpleNamespace(pid=123), process_start_token="birth-1")
    calls, assigned, released, finalized = [], [], [], []
    def post(url, **kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            return _response()
        return httpx.Response(200, json={"audio_b64": base64.b64encode(b"fake-array").decode(), "sample_rate": 24000})
    namespace = dict(httpx=httpx, time=clock, logging=logging, logger=logging.getLogger(__name__),
        _ts=lambda: "test", require_observed_runtime_content=lambda _: None,
        MODEL_INFER_TIMEOUT={}, DEFAULT_INFER_TIMEOUT=30,
        _reserve_worker=lambda *args: worker, _finalize_worker=lambda *args, **kwargs: finalized.append(args),
        registry=SimpleNamespace(get=lambda _: worker,
            release_exact_reservation=lambda *args: setattr(worker, "status", "ready")),
        job_manager=SimpleNamespace(is_cancelled=lambda _: False,
            record_worker_assignment=lambda *a, **k: assigned.append(k),
            record_worker_release=lambda *a, **k: released.append(k)),
        io=io, base64=base64)
    _definitions("engines/tts_server/server/tts_api_server.py", {"_infer_via_worker"}, namespace)
    assert namespace["_infer_via_worker"]("kokoro", "hello", {}, "job", SimpleNamespace(post=post)) == ([0.1], 24000)
    assert len(calls) == 3 and calls[0] == calls[1] == calls[2]
    assert assigned == released and len(assigned) == 1 and not finalized


def test_verification_pressure_timeout_never_regenerates_the_chunk(tmp_path):
    def verify(*args):
        raise waiting.SpeechResourceWaitError("resource wait timed out")
    result, generated, verified, _, _ = chunk_harness(tmp_path, verify)
    assert result["error"] == "resource_unavailable"
    assert len(generated) == len(verified) == 1

@pytest.mark.parametrize("mode", ["synthesis", "verification"])
def test_reassigned_reservation_is_not_dispatched_or_released(monkeypatch, mode):
    from agent_rocko import process_identity
    monkeypatch.setitem(sys.modules, "numpy", None)
    monkeypatch.setattr(process_identity, "observe_unreaped_child_exit", lambda _: None)
    clock = _clock(monkeypatch)
    registry_ns = _definitions("engines/tts_server/server/worker_registry.py", {"WorkerRegistry"},
                               dict(threading=threading, logger=logging.getLogger(__name__)))
    registry = registry_ns["WorkerRegistry"]()
    worker = SimpleNamespace(worker_id="worker-1", model="kokoro", port=1111, status="ready",
        current_job=None, process=SimpleNamespace(pid=123), process_start_token="birth-1", device="cpu")
    registry.register(worker)
    calls, releases = [], []
    def reserve(model, job, *args):
        registry.mark_busy(worker.worker_id, job)
        return worker
    def post(*args, **kwargs):
        calls.append(1)
        # Another reservation takes over while the first request is deferred.
        registry.mark_busy(worker.worker_id, "other-job")
        return _response()
    class Client:
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
    Client.post = staticmethod(post)
    namespace = dict(httpx=SimpleNamespace(Client=Client), uuid=uuid, time=clock,
        logger=logging.getLogger(__name__), _ts=lambda: "test", registry=registry,
        require_observed_runtime_content=lambda _: None, MODEL_INFER_TIMEOUT={}, DEFAULT_INFER_TIMEOUT=30,
        _reserve_worker=reserve, _ensure_pipeline_worker_ready_sync=lambda *args: None,
        _finalize_worker=lambda *args, **kwargs: pytest.fail("must not finalize a later reservation"),
        job_manager=SimpleNamespace(is_cancelled=lambda _: False,
            record_worker_assignment=lambda *a, **k: None,
            record_worker_release=lambda *a, **k: releases.append(k)))
    name = "_infer_via_worker" if mode == "synthesis" else "_verify_whisper_via_worker"
    _definitions("engines/tts_server/server/tts_api_server.py", {name}, namespace)
    with pytest.raises(waiting.SpeechResourceWaitError, match="ownership changed"):
        if mode == "synthesis":
            namespace[name]("kokoro", "hello", {}, "job", SimpleNamespace(post=post))
        else:
            namespace[name]("audio.wav", "hello", "en", 90, "base", job_id="job")
    assert calls == [1]
    assert worker.status == "busy" and worker.current_job == "other-job"
    assert len(releases) == (1 if mode == "synthesis" else 0)
