"""Verify public parameter values at the real optional-engine call boundary."""
import ast
import copy
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.tts_static_planning import validate_f5_reference_text


@pytest.mark.parametrize("model", ["f5", "chatterbox", "xtts", "parler"])
@pytest.mark.parametrize("setting", ["omitted", "null", "zero", "custom"])
def test_speech_inference_preserves_zero_and_defaults_only_missing_values(model, setting):
    tree = ast.parse(Path("engines/tts_server/server/tts_worker.py").read_text(encoding="utf-8"))
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == f"_infer_{model}")
    defaults = {
        "f5": {"cfg_scale": 2.0},
        "chatterbox": {"exaggeration": 0.5, "cfg_weight": 0.5,
                       "temperature": 0.8, "repetition_penalty": 1.2},
        "xtts": {"temperature": 0.65, "repetition_penalty": 2.0},
        "parler": {"temperature": 1.0},
    }[model]
    values = {} if setting == "omitted" else dict.fromkeys(
        defaults, {"null": None, "zero": 0, "custom": 0.3}[setting])
    params = {"voice": "reference.wav", "reference_text": "An exact transcript.", **values}
    if model == "f5":
        params.update(nfe_step=16, seed=7)
    before = copy.deepcopy(params)
    calls = []

    def infer(**options):
        calls.append(options)
        return [0.25, -0.25], 24000, None

    def generate(text, **options):
        calls.append({"text": text, **options})
        return [0.25, -0.25]

    def tts(**options):
        calls.append(options)
        return [0.25, -0.25]

    engine = SimpleNamespace(infer=infer, generate=generate, tts=tts, sr=24000,
                             synthesizer=SimpleNamespace(output_sample_rate=24000))
    if model == "parler":
        import numpy as np

        def tokenize(text, **_):
            batch = SimpleNamespace(input_ids=text, attention_mask="mask")
            batch.to = lambda _: batch
            return batch

        def generate_parler(**options):
            calls.append(options)
            tensor = SimpleNamespace(numpy=lambda: np.array([0.25, -0.25]))
            tensor.cpu = lambda: tensor
            return tensor

        engine = (SimpleNamespace(generate=generate_parler,
                                  config=SimpleNamespace(sampling_rate=24000)),
                  tokenize, tokenize)

    namespace = {
        "_model_obj": engine,
        "_device": "cpu",
        "_resolve_reference_audio_path": lambda voice: voice,
        "_trim_ref_audio_path": lambda path, **_: (path, False),
        "validate_f5_reference_text": validate_f5_reference_text,
        "logger": logging.getLogger(__name__),
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), "tts-inference", "exec"), namespace)
    audio, rate = namespace[function.name]("New speech.", params)
    assert rate == 24000 and audio.tolist() == [0.25, -0.25]
    assert params == before and len(calls) == 1
    for name, default in defaults.items():
        key = "cfg_strength" if name == "cfg_scale" else name
        assert calls[0][key] == (default if setting in {"omitted", "null"} else values[name])
    if model == "f5":
        assert calls[0]["nfe_step"] == 16 and calls[0]["seed"] == 7
        assert calls[0]["ref_file"] == "reference.wav"
        assert calls[0]["ref_text"] == params["reference_text"]
    elif model == "chatterbox":
        assert calls[0]["audio_prompt_path"] == "reference.wav"
    elif model == "xtts":
        assert calls[0]["speaker_wav"] == "reference.wav"
    else:
        assert calls[0]["prompt_input_ids"] == "New speech."
        assert calls[0]["max_new_tokens"] == 256
