"""Exercise the real adapters without importing/loading optional model weights."""
import ast
import base64
import contextlib
import json
import logging
import queue
import sys
import tempfile
import threading
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


WORKER = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"


def _adapters(model, tmp_path):
    names = {"_minicpm_chat_args", "_minicpm_response_text", "_infer_minicpm",
             "_infer_minicpm_tts_audio", "_infer_minicpm_stream", "_hf_stream_generate"}
    tree = ast.parse(WORKER.read_text(encoding="utf-8"))
    obj = {"model": model, "tokenizer": SimpleNamespace(convert_tokens_to_ids=lambda s: 2), "tts_ready": True}
    namespace = dict(threading=threading, Mapping=Mapping, Path=Path, tempfile=tempfile,
                     base64=base64, CACHE_DIR=tmp_path, INFER_MAX_TEXT_CHARS=32768,
                     HTTPException=HTTPException, logger=logging.getLogger(__name__),
                     _get_loaded_model_obj=lambda: obj,
                     _ensure_minicpm_tts_hidden_states_compat=lambda _: None,
                     _ensure_minicpm_tts_cache_compat=lambda _: None)
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                 and n.name in names], type_ignores=[]), str(WORKER), "exec"), namespace)
    return namespace


def test_structured_tts_exports_only_plain_text_and_wav(tmp_path):
    def chat(**kwargs):
        Path(kwargs["output_audio_path"]).write_bytes(b"wavefixture" * 10)
        return {"text": "Welcome.", "audio_wav": object(), "sampling_rate": 24000}
    ns = _adapters(SimpleNamespace(chat=chat), tmp_path)
    result = ns["_infer_minicpm_tts_audio"]({"text": "Welcome."})
    assert result["text"] == "Welcome."
    json.dumps(result)
    assert base64.b64decode(result["audio_base64"]) == b"wavefixture" * 10
    assert not list((tmp_path / "tmp").iterdir())


@pytest.mark.parametrize("response", [object(), {"text": object()}, {"text": "x" * 32769}, ()])
def test_malformed_text_is_refused_and_tts_temp_removed(tmp_path, response):
    def chat(**kwargs):
        Path(kwargs["output_audio_path"]).write_bytes(b"x" * 100)
        return response
    ns = _adapters(SimpleNamespace(chat=chat), tmp_path)
    with pytest.raises(RuntimeError, match="text"):
        ns["_infer_minicpm_tts_audio"]({"text": "hello"})
    assert not list((tmp_path / "tmp").iterdir())


@pytest.fixture
def stream_model(monkeypatch):
    class Streamer:
        def __init__(self, tokenizer=None, **kwargs):
            self.text_queue = queue.Queue()
            self.stop_signal = object()
        def __iter__(self):
            return self
        def __next__(self):
            value = self.text_queue.get(timeout=3)
            if value is self.stop_signal:
                raise StopIteration
            return value
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        TextIteratorStreamer=Streamer, StoppingCriteria=object, StoppingCriteriaList=list))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(no_grad=contextlib.nullcontext))
    class Model:
        terminators = ["<end>"]
        def __init__(self):
            self.llm = self
            self.threads = []
            self.calls = 0
            self.emergency = threading.Event()
            self.fail = False
            self.finish = False
        def generate(self, *, streamer, stopping_criteria=(), **kwargs):
            self.threads.append(threading.current_thread())
            try:
                if self.fail:
                    raise ValueError("owned producer failed")
                streamer.text_queue.put("first")
                if not self.finish:
                    while not self.emergency.wait(.005):
                        if any(c(None, None) for c in stopping_criteria):
                            break
            finally:
                streamer.text_queue.put(streamer.stop_signal)
        def _decode_stream(self, inputs_embeds, tokenizer, **kwargs):
            # Pinned MiniCPM ABI starts a producer and returns only its streamer.
            streamer = Streamer(tokenizer)
            thread = threading.Thread(target=self.generate, kwargs={"streamer": streamer})
            thread.start()
            return streamer
        def chat(self, *, stream=False, sampling=True, tokenizer, **kwargs):
            self.calls += 1
            assert sampling or not stream
            if not stream:
                return "deterministic"
            source = self._decode_stream("embedded-input", tokenizer, max_new_tokens=32)
            return (piece.replace("<end>", "") for piece in source)
    model = Model()
    yield model
    model.emergency.set()
    for thread in model.threads:
        thread.join(timeout=3)
        assert not thread.is_alive()


def test_preabort_never_calls_model(tmp_path, stream_model):
    ns = _adapters(stream_model, tmp_path)
    flag = threading.Event()
    flag.set()
    assert list(ns["_infer_minicpm_stream"]({"text": "hello"}, flag)) == []
    assert stream_model.calls == 0


def test_zero_temperature_stream_refused_before_call_but_one_shot_works(tmp_path, stream_model):
    ns = _adapters(stream_model, tmp_path)
    with pytest.raises(HTTPException) as error:
        list(ns["_infer_minicpm_stream"]({"temperature": 0}, threading.Event()))
    assert error.value.status_code == 400
    assert "temperature" in error.value.detail
    assert stream_model.calls == 0
    assert ns["_infer_minicpm"]({"temperature": 0}) == {"text": "deterministic"}


@pytest.mark.parametrize("finish", ["abort", "close", "normal", "failure"])
def test_stream_settles_producer_before_return_and_restores_decoder(tmp_path, stream_model, finish):
    ns = _adapters(stream_model, tmp_path)
    flag = threading.Event()
    stream_model.finish = finish == "normal"
    stream_model.fail = finish == "failure"
    original = stream_model._decode_stream
    iterator = ns["_infer_minicpm_stream"]({"temperature": .7}, flag)
    if finish == "failure":
        with pytest.raises(ValueError, match="owned producer failed"):
            list(iterator)
    else:
        assert next(iterator) == "first"
        if finish == "abort":
            flag.set()
        if finish == "close":
            iterator.close()
        else:
            assert list(iterator) == []
    assert len(stream_model.threads) == 1
    assert not stream_model.threads[0].is_alive()
    assert stream_model._decode_stream == original
    assert "_decode_stream" not in stream_model.__dict__


def test_chat_failure_after_start_is_not_replayed_and_joins(tmp_path, stream_model):
    ns = _adapters(stream_model, tmp_path)
    original_chat = stream_model.chat
    original_decoder = stream_model._decode_stream
    def broken_chat(**kwargs):
        gen = original_chat(**kwargs)
        assert next(gen) == "first"
        raise TypeError("failed after producer started")
    stream_model.chat = broken_chat
    with pytest.raises(TypeError, match="failed after producer started"):
        list(ns["_infer_minicpm_stream"]({}, threading.Event()))
    assert stream_model.calls == 1
    assert not stream_model.threads[0].is_alive()
    assert stream_model._decode_stream == original_decoder


def test_cancel_during_chat_preprocessing_does_not_start_producer(tmp_path, stream_model):
    ns = _adapters(stream_model, tmp_path)
    original_chat = stream_model.chat
    flag = threading.Event()
    def cancelled_chat(**kwargs):
        flag.set()
        return original_chat(**kwargs)
    stream_model.chat = cancelled_chat
    assert list(ns["_infer_minicpm_stream"]({}, flag)) == []
    assert stream_model.threads == []


def test_public_dry_run_rejects_zero_stream_without_invocation(tmp_path):
    from .test_omni_application_services import _generic_system, _context
    registry, manager, _, _, _ = _generic_system(tmp_path)
    manager.status = lambda worker_id: {"engine_id": "minicpm_o", "worker_id": worker_id,
                                      "state": "loaded", "loaded": True}
    payload = {"action": "dry_run", "engine_id": "minicpm_o", "worker_id": manager.worker_id,
               "mode": "chat", "streaming": True, "request": {"text": "hello", "temperature": 0}}
    result = registry.invoke("omni.generate", _context(), payload)
    assert not result.ok and result.error_code == "omni.mode_unsupported"
    assert manager.invoke_count == 0
    payload["request"]["temperature"] = .7
    assert registry.invoke("omni.generate", _context(), payload).ok
    payload["request"]["temperature"] = 0
    payload["streaming"] = False
    assert registry.invoke("omni.generate", _context(), payload).ok
    assert manager.invoke_count == 0
