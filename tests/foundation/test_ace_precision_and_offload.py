"""Requested memory controls must not become silent higher-memory loads."""
import ast
import math
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


SOURCE = Path(__file__).resolve().parents[2] / "engines/omni/server/ace_step_loaders.py"


@pytest.fixture
def loader(tmp_path, monkeypatch):
    state = SimpleNamespace(lock=threading.RLock(), model_pipe=object(), device="cuda:0")
    released = []
    def free(current):
        released.append(current.model_pipe)
        current.model_pipe = None
    namespace = {"_AceStepState": object, "Path": Path, "math": math, "ACE_STEP_ROOT": tmp_path,
                 "_resolve_model_variant": lambda variant: ({}, tmp_path, "native"),
                 "_prepare_v15_checkpoints": lambda *args: (tmp_path, "tiny", None),
                 "_free_model": free, "current_state": lambda current: current,
                 "_trust_remote_code": lambda: False}
    names = {"load_model", "_load_model_native", "_load_model_diffusers",
             "_require_int8_runtime", "_maybe_int8_quantize",
             "_is_native_ace_handler", "_generate_common"}
    nodes = [n for n in ast.parse(SOURCE.read_text(encoding="utf-8")).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), namespace)
    config = object()
    quantize = Mock()
    monkeypatch.setitem(sys.modules, "torchao.quantization", SimpleNamespace(
        Int8WeightOnlyConfig=lambda: config, quantize_=quantize))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(bfloat16=object(), float32=object()))
    return SimpleNamespace(ns=namespace, state=state, released=released, config=config, quantize=quantize)


def test_missing_int8_runtime_preserves_the_existing_model(loader, monkeypatch):
    old = loader.state.model_pipe
    monkeypatch.setitem(sys.modules, "torchao.quantization", None)
    with pytest.raises(RuntimeError, match="compatible TorchAO"):
        loader.ns["load_model"](loader.state, "model", int8=True)
    assert loader.state.model_pipe is old and not loader.released


@pytest.mark.parametrize("failure", ["initialize", "ignored-int8"])
def test_native_partial_owner_reaches_cleanup(loader, monkeypatch, failure):
    created = []
    class Handler:
        def __init__(self):
            self.quantization = None
            self.initialize_service = Mock(
                return_value=("initialization failed", failure != "initialize")
            )
            created.append(self)
    monkeypatch.setitem(sys.modules, "acestep.handler", SimpleNamespace(AceStepHandler=Handler))
    with pytest.raises(RuntimeError, match="initialization failed|did not apply"):
        loader.ns["load_model"](loader.state, "model", int8=True)
    assert loader.released[-1] is created[0] and loader.state.model_pipe is None
    assert loader.state.model_load_kwargs == {}


@pytest.mark.parametrize(("bf16", "expected"), [(True, "bfloat16"), (False, "float32")])
def test_native_precision_choice_reaches_the_handler(loader, monkeypatch, bf16, expected):
    class Handler:
        def __init__(self):
            self.initialize_service = Mock(return_value=("ready", True))
    monkeypatch.setitem(sys.modules, "acestep.handler", SimpleNamespace(AceStepHandler=Handler))
    loader.ns["load_model"](loader.state, "model", bf16=bf16)
    handler = loader.state.model_pipe
    assert isinstance(handler, Handler)
    assert handler.initialize_service.call_args.kwargs["dtype"] == expected
    assert loader.state.model_load_kwargs["bf16"] is bf16


def test_native_bf16_autocast_enters_the_generation_thread(loader, monkeypatch):
    local = threading.local()
    entered = []
    torch = sys.modules["torch"]
    def autocast(*, device_type, dtype):
        assert device_type == "cuda" and dtype is torch.bfloat16
        class Context:
            def __enter__(self):
                local.active = True
                entered.append(threading.current_thread().name)
            def __exit__(self, *_args):
                local.active = False
        return Context()
    monkeypatch.setattr(torch, "autocast", autocast, raising=False)
    class Handler:
        def initialize_service(self, **_kwargs):
            return "ready", True
        def service_generate(self):
            assert local.active is True
            return "audio"
    monkeypatch.setitem(sys.modules, "acestep.handler", SimpleNamespace(AceStepHandler=Handler))
    loader.ns["load_model"](loader.state, "model", bf16=True)
    result = []
    thread = threading.Thread(
        target=lambda: result.append(loader.state.model_pipe.service_generate()),
        name="service-generate",
    )
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert result == ["audio"] and entered == ["service-generate"]


def test_native_bf16_handler_keeps_the_native_generation_route(loader, monkeypatch):
    class Handler:
        def initialize_service(self, **_kwargs):
            return "ready", True

    monkeypatch.setitem(sys.modules, "acestep.handler", SimpleNamespace(AceStepHandler=Handler))
    loader.ns["load_model"](loader.state, "model", bf16=True)
    calls = []
    loader.ns["_require_model_loaded"] = lambda _state: None
    loader.ns["_generate_v15_common"] = lambda state, request, **options: (
        calls.append((state, request, options)), "native-result"
    )[1]

    result = loader.ns["_generate_common"](
        loader.state, {"prompt": "short guitar phrase"}, mode="generate"
    )

    assert result == "native-result"
    assert calls == [(loader.state, {"prompt": "short guitar phrase"},
                      {"mode": "generate", "extra_kwargs": None})]


def test_int8_quantizes_the_model_with_weight_only_config(loader):
    transformer = object()
    loader.ns["_maybe_int8_quantize"](SimpleNamespace(transformer=transformer))
    loader.quantize.assert_called_once_with(transformer, loader.config)


def test_missing_quantization_target_fails_explicitly(loader):
    with pytest.raises(RuntimeError, match="no supported INT8"):
        loader.ns["_maybe_int8_quantize"](SimpleNamespace())
    loader.quantize.assert_not_called()


@pytest.mark.parametrize("failure", ["missing-offload", "failed-offload", "failed-quantization"])
def test_diffusers_failed_memory_control_cleans_its_partial_owner(loader, monkeypatch, failure):
    pipe = SimpleNamespace(transformer=object(), to=Mock())
    if failure == "failed-offload":
        pipe.enable_sequential_cpu_offload = Mock(side_effect=RuntimeError("offload setup failed"))
    if failure == "failed-quantization":
        loader.quantize.side_effect = RuntimeError("quantization failed")
    monkeypatch.setitem(sys.modules, "diffusers", SimpleNamespace(
        DiffusionPipeline=SimpleNamespace(from_pretrained=Mock(return_value=pipe))))
    loader.ns["_resolve_model_variant"] = lambda variant: ({}, SOURCE.parent, "diffusers")
    with pytest.raises(RuntimeError, match="CPU offload|offload setup failed|quantization failed"):
        loader.ns["load_model"](loader.state, "model", cpu_offload=True,
                                 int8=failure == "failed-quantization")
    assert loader.released[-1] is pipe and loader.state.model_pipe is None
    pipe.to.assert_not_called()


def test_generation_rejects_ineffective_precision_override():
    from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

    worker = SOURCE.with_name("omni_worker.py")
    model = next(node for node in ast.parse(worker.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.ClassDef) and node.name == "_AceStepGenRequest")
    namespace = {"__name__": "ace_generation_contract", "BaseModel": BaseModel,
                 "ConfigDict": ConfigDict, "Field": Field, "model_validator": model_validator,
                 "INFER_MAX_TEXT_CHARS": 4096}
    exec(compile(ast.Module(body=[model], type_ignores=[]), str(worker), "exec"), namespace)
    request = namespace["_AceStepGenRequest"]

    assert request.model_validate({"prompt": "short piano phrase"}).prompt == "short piano phrase"
    assert "bf16" not in request.model_json_schema()["properties"]
    for precision in (True, False):
        with pytest.raises(ValidationError, match="precision is selected when loading"):
            request.model_validate({"prompt": "short piano phrase", "bf16": precision})
