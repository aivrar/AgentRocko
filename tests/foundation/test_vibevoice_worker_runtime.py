"""VibeVoice worker boundaries for managed assets, context, precision and cleanup."""
import ast
import contextlib
import functools
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

SOURCE = Path(__file__).resolve().parents[2] / "engines/tts_server/server/tts_worker.py"


def functions(names, namespace):
    nodes = [n for n in ast.parse(SOURCE.read_text(encoding="utf-8")).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), namespace)


@pytest.mark.parametrize(("device", "precision", "dtype"), [
    ("cpu", None, "float32"), ("cuda:0", None, "bfloat16"), ("cuda:0", "fp16", "float16"),
])
def test_loader_uses_owned_tokenizer_and_selected_precision(tmp_path, monkeypatch, device, precision, dtype):
    torch = SimpleNamespace(float32=object(), float16=object(), bfloat16=object())
    monkeypatch.setitem(sys.modules, "torch", torch)
    model = SimpleNamespace(eval=Mock(), set_ddpm_inference_steps=Mock())
    model_load, processor_load = Mock(return_value=model), Mock(return_value=object())
    monkeypatch.setitem(sys.modules, "vibevoice.modular.modeling_vibevoice_inference", SimpleNamespace(
        VibeVoiceForConditionalGenerationInference=SimpleNamespace(from_pretrained=model_load)))
    monkeypatch.setitem(sys.modules, "vibevoice.processor.vibevoice_processor", SimpleNamespace(
        VibeVoiceProcessor=SimpleNamespace(from_pretrained=processor_load)))
    (tmp_path / "vibevoice").mkdir()
    (tmp_path / "vibevoice/config.json").write_text("{}")
    ns = {"_model_name": "vibevoice", "_loaded": False, "_model_obj": None,
          "_device": device, "_precision": precision, "MODELS_DIR": tmp_path,
          "_resolve_device": lambda x: x, "require_observed_runtime_content": Mock(),
          "logger": Mock(), "time": time,
          # load_model keeps its own decorator: the use lock and the memory booking (_resources None: none booked).
          "functools": functools, "contextlib": contextlib, "_worker_use_lock": threading.RLock(), "_resources": None,
          "get_adapter": lambda model: None}  # No registry adapter: VibeVoice keeps load_model's own branch.
    functions({"load_model", "_resolve_precision", "_allocated_model_load"}, ns)
    ns["load_model"]()
    assert ns["_model_obj"][0] is model and ns["_loaded"]
    assert model_load.call_args.kwargs["dtype"] is getattr(torch, dtype)
    assert model_load.call_args.kwargs["device_map"] == device
    for loader in (model_load, processor_load):
        assert loader.call_args.args == (str(tmp_path / "vibevoice"),)
        assert loader.call_args.kwargs["local_files_only"] is True
    assert processor_load.call_args.kwargs["language_model_pretrained_name"] == str(tmp_path / "vibevoice-qwen-tokenizer")


@pytest.fixture
def inference(tmp_path, monkeypatch):
    torch = SimpleNamespace(is_tensor=lambda x: False)
    monkeypatch.setitem(sys.modules, "torch", torch)
    inputs = {"input_ids": SimpleNamespace(shape=(1, 100))}
    process = Mock(return_value=inputs)
    class Processor:
        audio_processor = SimpleNamespace(sampling_rate=16000)
        tokenizer = object()
        def __call__(self, **kwargs):
            return process(**kwargs)
    model = SimpleNamespace(device="cpu", config=SimpleNamespace(
        decoder_config=SimpleNamespace(max_position_embeddings=128)), generate=Mock(
            return_value=SimpleNamespace(speech_outputs=[np.array([.1, -.1], dtype=np.float32)])))
    trimmed = tmp_path / "trimmed.wav"
    def trim(path, **kwargs):
        trimmed.write_bytes(b"owned reference")
        return str(trimmed), True
    ns = {"_model_obj": (model, Processor()), "os": os, "VibeVoiceReferenceError": ValueError,
          "_resolve_reference_audio_path": Mock(return_value=str(tmp_path / "reference.wav")),
          "_trim_ref_audio_path": trim}
    functions({"_infer_vibevoice"}, ns)
    return SimpleNamespace(ns=ns, model=model, process=process, trimmed=trimmed, inputs=inputs)


def test_context_reference_cfg_zero_and_actual_audio_rate(inference):
    audio, rate = inference.ns["_infer_vibevoice"]("hello", {"reference_audio": "voice", "cfg_scale": 0})
    assert audio.tolist() == pytest.approx([.1, -.1]) and rate == 16000
    assert inference.model.generate.call_args.kwargs["max_new_tokens"] == 28
    assert inference.model.generate.call_args.kwargs["cfg_scale"] == 0
    assert inference.process.call_args.kwargs["text"] == ["Speaker 1: hello"]
    assert inference.process.call_args.kwargs["voice_samples"] == [[str(inference.trimmed)]]
    assert not inference.trimmed.exists()


@pytest.mark.parametrize("failure", ["context", "processor", "generate", "none", "empty", "nonfinite"])
def test_failures_release_owned_reference_and_reject_invalid_output(inference, failure):
    if failure == "context":
        inference.inputs["input_ids"].shape = (1, 128)
    elif failure == "processor":
        inference.process.side_effect = RuntimeError("decode failed")
    elif failure == "generate":
        inference.model.generate.side_effect = RuntimeError("generation failed")
    else:
        inference.model.generate.return_value.speech_outputs = [{
            "none": None, "empty": np.array([]), "nonfinite": np.array([np.nan])}[failure]]
    with pytest.raises((RuntimeError, ValueError)):
        inference.ns["_infer_vibevoice"]("hello", {"reference_audio": "voice"})
    assert not inference.trimmed.exists()
    if failure in ("context", "processor"):
        inference.model.generate.assert_not_called()
