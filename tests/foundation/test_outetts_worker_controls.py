from __future__ import annotations

import ast
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.mark.parametrize(
    ("params", "expected"),
    [({}, (0.4, 40)), ({"temperature": None, "top_k": None}, (0.4, 40)),
     ({"temperature": 0, "top_k": 0}, (0.0, 0))],
)
def test_outetts_worker_preserves_zero_sampling_controls(monkeypatch, params, expected):
    worker = Path(__file__).resolve().parents[2] / "engines/tts_server/server/tts_worker.py"
    tree = ast.parse(worker.read_text(encoding="utf-8"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == "_infer_outetts")
    captured = []
    waveform = np.array([0.1, -0.1], dtype=np.float32)

    def generate(*, config):
        captured.append(config)
        return SimpleNamespace(audio=SimpleNamespace(numpy=lambda: waveform), sr=44100)

    model = SimpleNamespace(load_default_speaker=lambda voice: {"voice": voice}, generate=generate)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "outetts", SimpleNamespace(
        GenerationConfig=SimpleNamespace, SamplerConfig=SimpleNamespace))
    namespace = {"_model_obj": model}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(worker), "exec"), namespace)
    data, sample_rate = namespace["_infer_outetts"]("hello", params)
    sampler = captured[0].sampler_config
    assert (sampler.temperature, sampler.top_k) == expected
    assert np.array_equal(data, waveform) and sample_rate == 44100
