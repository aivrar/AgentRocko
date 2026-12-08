"""Native Higgs boundaries: offline loads, sampling, context and reference cleanup."""
import ast
import contextlib
from contextlib import nullcontext
import functools
import json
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


def _functions(names, namespace):
    functions = [node for node in ast.parse(SOURCE.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), "exec"), namespace)


@pytest.fixture
def inference(tmp_path, monkeypatch):
    class Inputs(dict):
        def to(self, device):
            return self

    inputs = Inputs(input_ids=SimpleNamespace(shape=(1, 100)))
    tensor = SimpleNamespace()
    tensor.detach = tensor.float = tensor.cpu = lambda: tensor
    tensor.numpy = lambda: np.array([0.1, -0.1], dtype=np.float32)
    processor = SimpleNamespace(feature_extractor=SimpleNamespace(sampling_rate=24000),
        apply_chat_template=Mock(return_value=inputs), decode=Mock(return_value=tensor))
    model = SimpleNamespace(device=SimpleNamespace(type="cpu"),
        config=SimpleNamespace(max_position_embeddings=128, num_codebooks=8), generate=Mock())
    torch = SimpleNamespace(inference_mode=nullcontext, manual_seed=Mock(),
                            random=SimpleNamespace(fork_rng=Mock(side_effect=lambda **kw: nullcontext())))
    monkeypatch.setitem(sys.modules, "torch", torch)
    trimmed = tmp_path / "trimmed.wav"

    def trim(path, **kw):
        trimmed.write_bytes(b"owned reference boundary")
        return str(trimmed), True

    namespace = {"_model_obj": (model, processor), "os": os,
        "_resolve_reference_audio_path": Mock(return_value=str(tmp_path / "original.wav")),
        "_trim_ref_audio_path": Mock(side_effect=trim)}
    _functions({"_infer_higgs"}, namespace)
    return SimpleNamespace(state=namespace, processor=processor, model=model, torch=torch,
                           tensor=tensor, trimmed=trimmed, inputs=inputs)


@pytest.mark.parametrize("temperature", [0, 0.3])
def test_sampling_and_context_budget_are_preserved(inference, temperature):
    audio, rate = inference.state["_infer_higgs"]("Hello.", {
        "temperature": temperature, "top_k": 0, "top_p": 0.9, "seed": 42})
    kwargs = inference.model.generate.call_args.kwargs
    assert kwargs["use_cache"] is True and kwargs["max_new_tokens"] == 28
    assert kwargs["do_sample"] is (temperature > 0)
    if temperature:
        assert kwargs["top_k"] == 0 and kwargs["top_p"] == 0.9
    else:
        assert "temperature" not in kwargs and "top_k" not in kwargs
    inference.torch.manual_seed.assert_called_once_with(42)
    inference.torch.random.fork_rng.assert_called_once_with(devices=[])
    assert audio.shape == (2,) and rate == 24000


def test_full_context_refuses_before_generation(inference):
    inference.inputs["input_ids"].shape = (1, 120)
    with pytest.raises(ValueError, match="context is full"):
        inference.state["_infer_higgs"]("Hello.", {})
    inference.model.generate.assert_not_called()


@pytest.mark.parametrize("phase", ["success", "processor", "generate", "invalid_audio"])
def test_reference_cleanup_and_messages_survive_all_inference_outcomes(inference, phase):
    if phase == "processor":
        inference.processor.apply_chat_template.side_effect = RuntimeError("processor failed")
    elif phase == "generate":
        inference.model.generate.side_effect = RuntimeError("generation failed")
    elif phase == "invalid_audio":
        inference.tensor.numpy = lambda: np.array([np.nan])
    params = {"reference_audio": "saved-reference", "reference_text": "A sample.",
              "voice_description": "<|scene_desc_start|> Warm voice. <|scene_desc_end|>"}
    if phase == "success":
        inference.state["_infer_higgs"]("Hello.", params)
    else:
        with pytest.raises(RuntimeError):
            inference.state["_infer_higgs"]("Hello.", params)
    assert not inference.trimmed.exists()
    messages = inference.processor.apply_chat_template.call_args.args[0]
    assert messages[1]["content"] == [{"type": "text", "text": "Warm voice."}]
    assert messages[2]["content"] == [{"type": "text", "text": "A sample."}]
    assert messages[3]["content"] == [{"type": "audio", "path": str(inference.trimmed)}]


def test_requested_missing_reference_is_not_silently_ignored(inference):
    inference.state["_resolve_reference_audio_path"].return_value = None
    with pytest.raises(ValueError, match="reference audio is unavailable"):
        inference.state["_infer_higgs"]("Hello.", {"reference_audio": "missing"})
    inference.processor.apply_chat_template.assert_not_called()


@pytest.mark.parametrize(("device", "precision", "dtype"), [
    ("cpu", None, "float32"), ("cuda:0", None, "bfloat16"), ("cuda:0", "fp16", "float16"),
])
def test_loader_uses_only_owned_assets_and_requested_device(tmp_path, monkeypatch, device, precision, dtype):
    torch = SimpleNamespace(float32=object(), float16=object(), bfloat16=object())
    model = SimpleNamespace()
    model.eval = lambda: model
    tokenizer_loader = Mock(return_value=object())
    codec_loader = Mock(return_value=object())
    model_loader = Mock(return_value=model)
    processor_factory = Mock(side_effect=lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoTokenizer=SimpleNamespace(from_pretrained=tokenizer_loader),
        HiggsAudioV2TokenizerModel=SimpleNamespace(from_pretrained=codec_loader),
        HiggsAudioV2ForConditionalGeneration=SimpleNamespace(from_pretrained=model_loader),
        HiggsAudioV2Processor=processor_factory,
        DacFeatureExtractor=SimpleNamespace(from_dict=lambda value: value)))
    directory = tmp_path / "higgs-audio"
    directory.mkdir()
    processor_config = {name: name for name in (
        "audio_bos_token", "audio_delay_token", "audio_eos_token", "audio_token",
        "audio_stream_bos_id", "audio_stream_eos_id")}
    processor_config.update(feature_extractor={"sampling_rate": 24000},
                            audio_tokenizer={"audio_tokenizer_name_or_path": "untrusted/remote-repo"})
    (directory / "processor_config.json").write_text(json.dumps(processor_config))
    (directory / "chat_template.jinja").write_text("owned template")
    namespace = {"_model_name": "higgs", "_loaded": False, "_model_obj": None,
        "_device": device, "_precision": precision, "MODELS_DIR": tmp_path,
        "_resolve_device": lambda value: value, "owned_model_file": lambda relative: tmp_path / relative,
        "require_observed_runtime_content": Mock(), "logger": Mock(), "time": time,
        # load_model keeps its own decorator: the worker's use lock; no memory booking (_resources is None).
        "functools": functools, "contextlib": contextlib, "_worker_use_lock": threading.RLock(), "_resources": None,
        # No registry adapter: this engine keeps load_model's own branch (speech_adapters.get_adapter is None).
        "get_adapter": lambda model: None}
    _functions({"load_model", "_resolve_precision", "_allocated_model_load"}, namespace)
    namespace["load_model"]()
    assert namespace["_loaded"] is True and namespace["_model_obj"][0] is model
    for loader, expected in ((tokenizer_loader, directory), (codec_loader, tmp_path / "higgs-audio-tokenizer"),
                             (model_loader, directory)):
        assert loader.call_args.args == (str(expected),)
        assert loader.call_args.kwargs["local_files_only"] is True
    assert codec_loader.call_args.kwargs["device_map"] == {"": device}
    assert codec_loader.call_args.kwargs["dtype"] is torch.float32
    assert model_loader.call_args.kwargs["device_map"] == {"": device}
    assert model_loader.call_args.kwargs["dtype"] is getattr(torch, dtype)
    assert model_loader.call_args.kwargs["use_text_head"] is False
    assert processor_factory.call_args.kwargs["audio_tokenizer"] is codec_loader.return_value
