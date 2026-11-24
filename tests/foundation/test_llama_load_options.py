"""Typed donor load options preserve reviewed identity and bounded resources."""

from dataclasses import replace
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_contracts import (
    InferenceModelContractError, InferenceModelLaunchConfiguration, LlamaCppEngineOptions,
    compile_inference_engine_launch,
)
from agent_rocko.inference_model_resolution import InferenceModelUnavailable, validate_inference_load_memory

from .test_inference_model_contracts import GPU_0, GPU_1, _cache, _llama_config, _model, _runtime
from .test_inference_model_fleet import _composition, _manager


def _compile(tmp_path, config):
    runtime = _runtime(tmp_path, engine="llama_cpp", build=config.runtime_build, component_id=config.required_component_id)
    return compile_inference_engine_launch(config, runtime, _model(tmp_path, config), cache_root=_cache(tmp_path, "llama_cpp"))


def test_new_default_fields_preserve_exact_saved_configuration_identity():
    config = _llama_config()
    saved = config.as_dict()
    assert not ({"flash_attention", "ubatch_size", "mmap", "mlock", "split_mode", "main_gpu_uuid"}
                & saved["engine_options"].keys())
    assert InferenceModelLaunchConfiguration.from_dict(saved).semantic_sha256 == config.semantic_sha256


def test_explicit_options_compile_once_and_main_gpu_tracks_visible_uuid_order(tmp_path):
    options = LlamaCppEngineOptions(batch_size=512, ubatch_size=128, flash_attention="off", mmap=False,
                                    mlock=True, split_mode="row", main_gpu_uuid=GPU_0, tensor_split=(2, 1))
    config = _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun",
                           gpu_uuids=(GPU_1, GPU_0), options=options)
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict()) == config
    launch = _compile(tmp_path, config)
    for flag, value in {"--ubatch-size": "128", "--flash-attn": "off", "--split-mode": "row",
                        "--main-gpu": "1", "--tensor-split": "2,1", "--cache-ram": "0", "-fit": "off"}.items():
        assert launch.argv.count(flag) == 1
        assert launch.argv[launch.argv.index(flag) + 1] == value
    assert "--mlock" in launch.argv and "--no-mmap" in launch.argv and "--no-cache-idle-slots" in launch.argv
    assert launch.environment["CUDA_VISIBLE_DEVICES"] == f"{GPU_1},{GPU_0}"
    assert "shell" not in launch.environment


@pytest.mark.parametrize("attention", ["auto", "on", "off"])
def test_f16_attention_controls_keep_engine_default_or_exact_choice(tmp_path, attention):
    argv = _compile(tmp_path, _llama_config(options=LlamaCppEngineOptions(gpu_layers=0, flash_attention=attention))).argv
    if attention == "auto":
        assert "--flash-attn" not in argv
    else:
        assert argv[argv.index("--flash-attn") + 1] == attention


@pytest.mark.parametrize("fields", [
    {"ubatch_size": 0}, {"ubatch_size": True}, {"batch_size": 64, "ubatch_size": 128},
    {"flash_attention": "on --unsafe"}, {"split_mode": "tensor"}, {"split_mode": "row --foo"},
    {"mmap": "yes"}, {"mlock": 1}, {"main_gpu_uuid": GPU_0},
    {"flash_attention": "off", "kv_cache_dtype": "q8_0"},
    {"flash_attention": "off", "kv_cache_dtype_v": "turbo4"},
])
def test_option_bounds_and_compressed_cache_attention_fail_before_launch(fields):
    with pytest.raises(InferenceModelContractError):
        LlamaCppEngineOptions(**fields)


@pytest.mark.parametrize("gpus, options", [
    ((GPU_0, GPU_1), LlamaCppEngineOptions(split_mode="none", tensor_split=(1, 1))),
    ((GPU_0,), LlamaCppEngineOptions(split_mode="row")),
    ((GPU_0, GPU_1), LlamaCppEngineOptions(split_mode="row", tensor_split=(1, 1), main_gpu_uuid="GPU-missing")),
    ((GPU_0, GPU_1), LlamaCppEngineOptions(split_mode="row", tensor_split=(1, 1), kv_cache_dtype="turbo4")),
])
def test_gpu_placement_modes_never_bypass_selected_devices_or_compressed_cache_bound(gpus, options):
    with pytest.raises(InferenceModelContractError):
        _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun", gpu_uuids=gpus, options=options)


def test_memlock_uses_page_rounded_inherited_limit_without_changing_it(tmp_path, monkeypatch):
    config = _llama_config(options=LlamaCppEngineOptions(gpu_layers=0, mlock=True))
    model = replace(_model(tmp_path, config), size_bytes=8193)
    limit = {"value": 8192}
    monkeypatch.setitem(sys.modules, "resource", SimpleNamespace(
        RLIMIT_MEMLOCK=8, RLIM_INFINITY=-1, getrlimit=lambda kind: (limit["value"], limit["value"])))
    monkeypatch.setattr("agent_rocko.inference_model_resolution.os.sysconf", lambda _key: 4096, raising=False)
    with pytest.raises(InferenceModelUnavailable, match="12288 bytes.*8192 bytes"):
        validate_inference_load_memory(config, model)
    limit["value"] = 12288
    validate_inference_load_memory(config, model)
    limit["value"] = -1
    validate_inference_load_memory(config, model)
    too_small = replace(config, resource_request=replace(config.resource_request, ram_bytes=model.size_bytes))
    with pytest.raises(InferenceModelContractError, match="more RAM than the full model"):
        validate_inference_load_memory(too_small, model)


@pytest.mark.parametrize("options", [LlamaCppEngineOptions(gpu_layers=0, mlock=True),
                                     LlamaCppEngineOptions(gpu_layers=0, mmap=False)])
def test_compilation_rejects_insufficient_ram_even_without_fleet_planner(tmp_path, options):
    config = _llama_config(options=options)
    config = replace(config, resource_request=replace(config.resource_request, ram_bytes=4))
    with pytest.raises(InferenceModelContractError, match="more RAM than the full model"):
        _compile(tmp_path, config)


def test_reviewed_fleet_plan_preserves_options_and_checks_memlock_before_admission(tmp_path, monkeypatch):
    manager = _manager(tmp_path, _composition(tmp_path))
    config = _llama_config(options=LlamaCppEngineOptions(gpu_layers=0, mlock=True, ubatch_size=128))
    runtime = _runtime(tmp_path, engine="llama_cpp", build="stock", component_id=config.required_component_id)
    model = _model(tmp_path, config)
    monkeypatch.setattr(manager.runtime_resolver, "resolve", lambda _config: runtime)
    monkeypatch.setattr(manager.model_resolver, "resolve", lambda _config: model)
    limit = {"value": 0}
    monkeypatch.setitem(sys.modules, "resource", SimpleNamespace(
        RLIMIT_MEMLOCK=8, RLIM_INFINITY=-1, getrlimit=lambda _kind: (limit["value"], limit["value"])))
    monkeypatch.setattr("agent_rocko.inference_model_resolution.os.sysconf", lambda _key: 4096, raising=False)
    monkeypatch.setattr(manager.resource_broker, "admit", lambda *a, **k: pytest.fail("Planning admitted resources"))
    with pytest.raises(InferenceModelUnavailable, match="current allowance is 0"):
        manager.plan_load(config)
    limit["value"] = 4096
    plan = manager.plan_load(config)
    assert plan["configuration"]["engine_options"]["mlock"] is True
    assert plan["configuration"]["engine_options"]["ubatch_size"] == 128
    assert plan["configuration_sha256"] == config.semantic_sha256 and not plan["executes_effects"]
