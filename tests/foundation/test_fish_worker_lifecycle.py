"""Fish load ownership and truthful unload at the worker/library boundary."""
from __future__ import annotations

import ast
import contextlib
import functools
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import numpy as np


@pytest.fixture
def worker(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[2] / "engines/tts_server/server/tts_worker.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    # The worker's own decorators are kept: load_model holds the worker's use lock and books its memory
    # (_resources is None here, so no booking), unload_model is serialized the same way.
    names = {"load_model", "_resolve_precision", "_teardown_model_obj", "unload_model",
             "_allocated_model_load", "_serialized_worker", "_release_model_resources"}
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    torch = SimpleNamespace(float16=object(), bfloat16=object(), float32=object(),
                            cuda=SimpleNamespace(empty_cache=Mock()))
    queue = SimpleNamespace(close=Mock())
    engine = Mock(side_effect=lambda **kw: SimpleNamespace(**kw))
    codec = Mock(return_value=object())
    namespace = {
        "_model_name": "fish", "_model_obj": None, "_loaded": False,
        "_device": "cpu", "_precision": None, "MODELS_DIR": tmp_path,
        "_resolve_device": lambda value: value,
        "require_observed_runtime_content": Mock(), "logger": Mock(), "time": time,
        "_load_lock": threading.Lock(), "gc": SimpleNamespace(collect=Mock()),
        "functools": functools, "contextlib": contextlib, "_worker_use_lock": threading.RLock(), "_resources": None,
        # No registry adapter: this engine keeps load_model's own branch (speech_adapters.get_adapter is None).
        "get_adapter": lambda model: None, "_adapter": None, "_adapter_ctx": None,
        "_vibevoice_reference_cache": {}, "_vibevoice_prepared_reference_cache": {},
    }

    def launch(**kw):
        # A constructor failure can never leave a thread outside its owner.
        assert namespace["_model_obj"] is not None
        assert namespace["_model_obj"].precision is kw["precision"]
        return queue

    launch_queue = Mock(side_effect=launch)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "fish_speech.models.text2semantic.inference",
                        SimpleNamespace(launch_thread_safe_queue=launch_queue))
    monkeypatch.setitem(sys.modules, "fish_speech.models.dac.inference",
                        SimpleNamespace(load_model=codec))
    monkeypatch.setitem(sys.modules, "fish_speech.inference_engine",
                        SimpleNamespace(TTSInferenceEngine=engine))
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), namespace)
    path = tmp_path / "fish-speech" / "codec.pth"
    path.parent.mkdir()
    path.write_bytes(b"test boundary; codec loader is substituted")
    return SimpleNamespace(state=namespace, torch=torch, queue=queue, engine=engine,
                           codec=codec, launch=launch_queue, checkpoint=path)


@pytest.mark.parametrize(("device", "precision", "dtype"), [
    ("cpu", None, "float32"), ("cuda:0", None, "bfloat16"),
    ("cuda:0", "fp16", "float16"), ("cpu", "fp32", "float32"),
])
def test_engine_and_thread_receive_resolved_precision(worker, device, precision, dtype):
    worker.state.update(_device=device, _precision=precision)
    worker.state["load_model"]()
    assert worker.state["_loaded"] is True
    assert worker.state["_model_obj"].precision is getattr(worker.torch, dtype)
    worker.state["unload_model"]()
    worker.queue.close.assert_called_once_with()
    assert worker.state["_model_obj"] is None
    assert worker.state["_loaded"] is False


@pytest.mark.parametrize("failure", ["missing_codec", "codec_load", "constructor", "thread_start"])
def test_failed_load_leaves_no_unowned_thread(worker, failure):
    error = RuntimeError("deliberate boundary failure")
    if failure == "missing_codec":
        worker.checkpoint.unlink()
    elif failure == "codec_load":
        worker.codec.side_effect = error
    elif failure == "constructor":
        worker.engine.side_effect = error
    else:
        worker.launch.side_effect = error
    with pytest.raises((FileNotFoundError, RuntimeError)):
        worker.state["load_model"]()
    if failure == "thread_start":
        # Startup propagation/join are qualified on the real Fish queue in Linux.
        assert worker.state["_model_obj"].llama_queue is None
    else:
        worker.launch.assert_not_called()
    worker.state["_teardown_model_obj"]()
    assert worker.state["_model_obj"] is None
    assert worker.state["_loaded"] is False


def test_failed_close_retains_owner_and_blocks_replacement_until_cleanup(worker):
    worker.state["load_model"]()
    owner = worker.state["_model_obj"]
    worker.queue.close.side_effect = RuntimeError("thread has not stopped")
    with pytest.raises(RuntimeError, match="not stopped"):
        worker.state["unload_model"]()
    assert worker.state["_model_obj"] is owner
    assert worker.state["_loaded"] is False
    worker.torch.cuda.empty_cache.assert_not_called()
    with pytest.raises(RuntimeError, match="not stopped"):
        worker.state["load_model"]()
    assert worker.launch.call_count == 1
    worker.queue.close.side_effect = None
    worker.state["unload_model"]()
    assert worker.state["_model_obj"] is None
    worker.torch.cuda.empty_cache.assert_called_once_with()


@pytest.mark.parametrize(("model", "folder"), [("fish", "fish-speech"), ("outetts", "outetts")])
def test_old_source_tree_cannot_shadow_qualified_shared_wheel(tmp_path, model, folder):
    source = Path(__file__).resolve().parents[2] / "engines/tts_server/server/tts_worker.py"
    function = next(node for node in ast.parse(source.read_text(encoding="utf-8")).body
                    if isinstance(node, ast.FunctionDef) and node.name == "_activate_ar_runtime")
    (tmp_path / folder).mkdir()
    runtime = SimpleNamespace(prefix="direct", base_prefix="direct", path=["shared-packages"])
    environment = {}
    namespace = {"sys": runtime, "os": SimpleNamespace(environ=environment, pathsep=";"),
                 "Path": Path, "REPOS_DIR": tmp_path, "MODEL_OVERRIDE_MAP": {}, "logger": Mock()}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
    namespace["_activate_ar_runtime"](model)
    assert runtime.path == ["shared-packages"]
    assert environment == {}


@pytest.mark.parametrize("rates", [(44100, 44100), (24000, 24000), (44100, 24000)])
def test_fish_audio_keeps_codec_rate_and_rejects_mixed_rates(monkeypatch, rates):
    source = Path(__file__).resolve().parents[2] / "engines/tts_server/server/tts_worker.py"
    function = next(node for node in ast.parse(source.read_text(encoding="utf-8")).body
                    if isinstance(node, ast.FunctionDef) and node.name == "_infer_fish")
    audio = np.array([0.25, -0.25], dtype=np.float32)
    results = [SimpleNamespace(code="final", audio=(rate, audio), error=None) for rate in rates]
    namespace = {"_model_obj": SimpleNamespace(inference=lambda request: iter(results))}
    monkeypatch.setitem(sys.modules, "fish_speech.utils.schema", SimpleNamespace(
        ServeTTSRequest=SimpleNamespace, ServeReferenceAudio=SimpleNamespace))
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
    if rates[0] != rates[1]:
        with pytest.raises(RuntimeError, match="sample rates"):
            namespace["_infer_fish"]("A short sentence.", {})
    else:
        result, sample_rate = namespace["_infer_fish"]("A short sentence.", {})
        assert sample_rate == rates[0]
        np.testing.assert_array_equal(result, np.concatenate([audio, audio]))
