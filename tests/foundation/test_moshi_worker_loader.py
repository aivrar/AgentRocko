"""Model-free regressions for the qualified Moshi API and load-state boundary."""

from __future__ import annotations

import ast
import logging
from pathlib import Path
import sys
import threading
import traceback
from types import ModuleType

import pytest


WORKER = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"


@pytest.fixture
def worker(tmp_path, monkeypatch):
    # Execute the real loader/state transition without bootstrapping the HTTP
    # worker or importing optional Torch/model packages into the test process.
    tree = ast.parse(WORKER.read_text(encoding="utf-8"))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in {"_clear_failed_load_frames", "_load_moshi", "_load_model"}]
    namespace = {
        "MODELS_DIR": tmp_path, "_variant_weights_dir": None,
        "omni_weights_path": lambda _model_id, name: tmp_path / "omni" / name,
        "logger": logging.getLogger(__name__), "traceback": traceback,
        "_validate_loaded_placement": lambda candidate: {"ok": True},
        "_release_loaded_model_state": lambda: None,
        "_loaded_placement": None,
        "_model_obj": None, "_loaded": False, "_load_lock": threading.Lock(),
        "_model_name": "moshi", "_device": "cpu",
    }
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(WORKER), "exec"), namespace)
    namespace["_LOADERS"] = {"moshi": namespace["_load_moshi"]}
    (tmp_path / "omni/moshi").mkdir(parents=True)
    modules = {name: ModuleType(name) for name in (
        "moshi", "moshi.models", "moshi.models.loaders", "moshi.models.lm",
    )}
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    # The retained 0.2.13+agentrocko.2 API exports LMGen from models.lm;
    # models.lm_gen does not exist. Its constructor's first arg is lm_model.
    monkeypatch.setitem(sys.modules, "moshi.models.lm_gen", None)
    calls = []
    mimi, lm = object(), object()

    def get_mimi(filename, *, device):
        calls.append(("mimi", Path(filename).name, device))
        return mimi

    def get_moshi_lm(filename, *, device):
        calls.append(("lm", Path(filename).name, device))
        return lm

    class LMGen:
        def __init__(self, lm_model):
            calls.append(("generator", lm_model))
            self.lm_model = lm_model

    modules["moshi.models.loaders"].get_mimi = get_mimi
    modules["moshi.models.loaders"].get_moshi_lm = get_moshi_lm
    modules["moshi.models.lm"].LMGen = LMGen
    return namespace, modules["moshi.models.lm"], calls, mimi, lm


def test_load_constructs_generator_from_qualified_api(worker):
    state, _, calls, mimi, lm = worker
    assert calls == []  # Optional model API is lazy.
    state["_load_model"]()
    assert state["_loaded"] is True
    assert state["_model_obj"]["mimi"] is mimi
    assert state["_model_obj"]["lm"] is lm
    assert state["_model_obj"]["lm_gen"].lm_model is lm
    assert calls == [
        ("mimi", "tokenizer-e351c8d8-checkpoint125.safetensors", "cpu"),
        ("lm", "model.safetensors", "cpu"), ("generator", lm),
    ]


def test_missing_generator_api_fails_before_allocating_models(worker):
    state, module, calls, _, _ = worker
    del module.LMGen
    with pytest.raises(RuntimeError, match="Moshi runtime API is unavailable") as caught:
        state["_load_model"]()
    assert isinstance(caught.value.__cause__, ImportError)
    assert calls == []
    assert state["_loaded"] is False
    assert state["_model_obj"] is None


def test_failed_generator_never_reports_loaded(worker):
    state, module, calls, _, _ = worker
    failure = RuntimeError("incompatible generator configuration")

    def failed_generator(lm_model):
        raise failure

    module.LMGen = failed_generator
    with pytest.raises(RuntimeError) as caught:
        state["_load_model"]()
    assert caught.value is failure
    assert len(calls) == 2
    assert state["_loaded"] is False
    assert state["_model_obj"] is None
