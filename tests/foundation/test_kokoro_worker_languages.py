"""Voice language changes reuse one speech model and preserve failure ownership."""
import ast
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest


@pytest.fixture
def worker(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[2] / "engines/tts_server/server/tts_worker.py"
    function = next(node for node in ast.parse(source.read_text(encoding="utf-8")).body
                    if isinstance(node, ast.FunctionDef) and node.name == "_infer_kokoro")
    audio = np.array([0.2, -0.2], dtype=np.float32)

    class Pipeline:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            self.calls = []

        def __call__(self, text, **kwargs):
            self.calls.append((text, kwargs))
            return iter([(text, "phonemes", audio)])

    original = Pipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M", model=object())
    constructor = Mock(side_effect=Pipeline)
    monkeypatch.setitem(sys.modules, "kokoro", SimpleNamespace(KPipeline=constructor))
    voice_path = Mock(side_effect=lambda name: tmp_path / f"{name}.pt")
    namespace = {"_model_obj": original, "kokoro_voice_path": voice_path,
                 "owned_model_file": lambda relative: tmp_path / relative}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
    return SimpleNamespace(state=namespace, original=original, constructor=constructor,
                           voice_path=voice_path, root=tmp_path, audio=audio)


@pytest.mark.parametrize("voice", ["af_heart", "bf_emma", "ef_dora", "jf_alpha", "zf_xiaobei"])
def test_voice_selects_its_language_without_loading_a_second_model(worker, voice):
    data, rate = worker.state["_infer_kokoro"]("Example.", {"voice": voice, "speed": 1.5})
    pipeline = worker.state["_model_obj"]
    assert pipeline.lang_code == voice[0]
    assert pipeline.model is worker.original.model
    assert pipeline.calls == [("Example.", {"voice": str(worker.root / f"{voice}.pt")})]
    # The gateway owns speed adjustment, so inference is not accelerated twice.
    np.testing.assert_array_equal(data, worker.audio)
    assert rate == 24000
    if voice.startswith("a"):
        worker.constructor.assert_not_called()
    else:
        assert worker.constructor.call_count == 1
        assert pipeline.en_model == (str(worker.root / "kokoro-en") if voice.startswith("b") else None)
        worker.state["_infer_kokoro"]("Another chunk.", {"voice": voice})
        assert worker.constructor.call_count == 1


def test_language_initialization_failure_preserves_the_existing_model(worker):
    worker.constructor.side_effect = RuntimeError("language data missing")
    with pytest.raises(RuntimeError, match="language data"):
        worker.state["_infer_kokoro"]("Example.", {"voice": "bf_emma"})
    assert worker.state["_model_obj"] is worker.original


def test_unmanaged_voice_fails_before_language_initialization(worker):
    worker.voice_path.side_effect = ValueError("voice is not managed")
    with pytest.raises(ValueError, match="not managed"):
        worker.state["_infer_kokoro"]("Example.", {"voice": "bf_emma"})
    worker.constructor.assert_not_called()
