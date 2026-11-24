"""Voxtral must retain failed cleanup ownership and preserve explicit controls."""
import ast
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
    # These tests isolate loader/teardown behavior. Resource decorators have
    # their own broker tests and require a real managed worker environment.
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), namespace)


def test_loader_limits_private_worker_batch_and_uses_owned_model(tmp_path, monkeypatch):
    engine, tokenizer = object(), object()
    load_engine, load_tokenizer = Mock(return_value=engine), Mock(return_value=tokenizer)
    monkeypatch.setitem(sys.modules, "vllm_omni.entrypoints.omni", SimpleNamespace(Omni=load_engine))
    monkeypatch.setitem(sys.modules, "mistral_common.tokens.tokenizers.mistral", SimpleNamespace(
        MistralTokenizer=SimpleNamespace(from_file=load_tokenizer)))
    monkeypatch.delenv("VLLM_USE_FLASHINFER_SAMPLER", raising=False)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(
        get_device_properties=lambda _: SimpleNamespace(total_memory=24 * 1024**3))))
    from agent_rocko.speech_worker_resources import model_memory_estimate
    ns = {"_model_name": "voxtral", "_loaded": False, "_model_obj": None,
          "_device": "cuda:0", "_precision": "fp16", "MODELS_DIR": tmp_path,
          "_resolve_device": lambda value: value, "require_observed_runtime_content": Mock(),
          "logger": Mock(), "time": time, "os": os, "get_adapter": lambda _: None,
          "model_memory_estimate": model_memory_estimate, "MODEL_VRAM_ESTIMATE_GB": {"voxtral": 20}}
    functions({"load_model"}, ns)
    ns["load_model"]()
    assert ns["_loaded"] and ns["_model_obj"] == (engine, tokenizer)
    load_tokenizer.assert_called_once_with(str(tmp_path / "voxtral-4b-tts/tekken.json"))
    load_engine.assert_called_once_with(model=str(tmp_path / "voxtral-4b-tts"),
                                        dtype="float16", enforce_eager=True, max_num_seqs=1,
                                        stage_0_gpu_memory_utilization=2/3,
                                        stage_1_gpu_memory_utilization=1/12)


def test_failed_shutdown_retains_owner_blocks_reload_and_allows_cleanup_retry(monkeypatch):
    engine = SimpleNamespace(shutdown=Mock(side_effect=RuntimeError("stage still alive")))
    owner = (engine, object())
    torch = SimpleNamespace(cuda=SimpleNamespace(empty_cache=Mock()))
    monkeypatch.setitem(sys.modules, "torch", torch)
    ns = {"_model_name": "voxtral", "_model_obj": owner, "_loaded": True,
          "_load_lock": threading.Lock(), "gc": SimpleNamespace(collect=Mock()),
          "require_observed_runtime_content": Mock(),
          "logger": Mock(), "_vibevoice_reference_cache": {}, "_vibevoice_prepared_reference_cache": {}}
    ns.update(_adapter=None, _adapter_ctx=None, _release_model_resources=Mock())
    functions({"load_model", "_teardown_model_obj", "unload_model"}, ns)
    with pytest.raises(RuntimeError, match="stage still alive"):
        ns["unload_model"]()
    assert ns["_model_obj"] is owner and ns["_loaded"] is False
    with pytest.raises(RuntimeError, match="stage still alive"):
        ns["load_model"]()
    torch.cuda.empty_cache.assert_not_called()
    engine.shutdown.side_effect = None
    ns["unload_model"]()
    assert ns["_model_obj"] is None and ns["_loaded"] is False
    torch.cuda.empty_cache.assert_called_once_with()


@pytest.fixture
def inference(tmp_path, monkeypatch):
    class Tensor:
        def __init__(self, data):
            self.data = np.asarray(data)
        def detach(self): return self
        def reshape(self, *shape): return Tensor(self.data.reshape(*shape))
        def numel(self): return self.data.size
        def float(self): return self
        def cpu(self): return self
        def numpy(self): return self.data
    torch = SimpleNamespace(is_tensor=lambda value: isinstance(value, Tensor),
                            from_numpy=Tensor, cat=lambda chunks: Tensor(np.concatenate([v.data for v in chunks])))
    monkeypatch.setitem(sys.modules, "torch", torch)
    sampling = Mock(side_effect=lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setitem(sys.modules, "vllm", SimpleNamespace(SamplingParams=sampling))
    for module, name in (("mistral_common.protocol.instruct.chunk", "TextChunk"),
                         ("mistral_common.protocol.speech.request", "SpeechRequest")):
        monkeypatch.setitem(sys.modules, module, SimpleNamespace(**{name: lambda **kw: SimpleNamespace(**kw)}))
    result = SimpleNamespace(multimodal_output={"audio": np.array([.1, -.1])})
    engine = SimpleNamespace(generate=Mock(return_value=[result]))
    encode = Mock(return_value=SimpleNamespace(tokens=[1, 2, 3], audios=[
        SimpleNamespace(audio_array=np.zeros(8), sampling_rate=24000)]))
    tokenizer = SimpleNamespace(instruct_tokenizer=SimpleNamespace(encode_speech_request=encode))
    trimmed = tmp_path / "trimmed.wav"
    def trim(path, **kwargs):
        trimmed.write_bytes(b"owned reference boundary")
        return str(trimmed), True
    ns = {"_model_obj": (engine, tokenizer), "os": os,
          "_resolve_reference_audio_path": Mock(return_value=None), "_trim_ref_audio_path": trim}
    functions({"_infer_voxtral"}, ns)
    return SimpleNamespace(ns=ns, engine=engine, result=result, encode=encode, sampling=sampling, trimmed=trimmed)


@pytest.mark.parametrize(("seed", "expected"), [(0, 0), (None, 42)])
def test_sampling_preserves_zero_seed_and_nondefault_guidance(inference, seed, expected):
    audio, rate = inference.ns["_infer_voxtral"]("hello", {"seed": seed, "cfg_alpha": .75})
    assert audio.tolist() == pytest.approx([.1, -.1]) and rate == 24000
    assert inference.sampling.call_args.kwargs["seed"] == expected
    assert inference.sampling.call_args.kwargs["extra_args"] == {"cfg_alpha": .75}


@pytest.mark.parametrize("failure", ["generate", "empty", "nonfinite"])
def test_invalid_output_or_failure_still_releases_owned_reference(inference, failure):
    inference.ns["_resolve_reference_audio_path"].return_value = "owned-voice.wav"
    if failure == "generate":
        inference.engine.generate.side_effect = RuntimeError("failed generation")
    else:
        inference.result.multimodal_output["audio"] = np.array([] if failure == "empty" else [np.nan])
    with pytest.raises(RuntimeError):
        inference.ns["_infer_voxtral"]("hello", {"reference_audio": "voice"})
    assert not inference.trimmed.exists()
