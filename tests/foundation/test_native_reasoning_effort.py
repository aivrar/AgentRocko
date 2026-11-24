"""Native template effort is explicit, qualified, and separate from token limits."""
from dataclasses import replace

import pytest

from agent_rocko.inference_model_contracts import (
    InferenceModelContractError, InferenceModelLaunchConfiguration,
    LlamaCppEngineOptions, compile_inference_engine_launch,
)
from .test_inference_model_contracts import GPU_0, _cache, _llama_config, _model, _runtime
from .test_model_route_discovery_view import setup
from .test_component_application_services import _context


@pytest.mark.parametrize("effort", [None, "low", "medium", "xhigh"])
def test_native_effort_roundtrip_and_exact_launch_preserve_budget(tmp_path, effort):
    options = LlamaCppEngineOptions(tool_template=True, reasoning="on",
                                   reasoning_budget=1024, reasoning_effort=effort)
    configuration = _llama_config(preset_ref="local.llama-cpp-stock-next",
                                  gpu_uuids=(GPU_0,), options=options)
    payload = configuration.as_dict()
    assert InferenceModelLaunchConfiguration.from_dict(payload) == configuration
    if effort is None:
        assert "reasoning_effort" not in payload["engine_options"]
    else:
        assert payload["engine_options"]["reasoning_effort"] == effort
        assert payload != replace(configuration, engine_options=replace(options, reasoning_effort=None)).as_dict()
    runtime = _runtime(tmp_path, engine="llama_cpp", build="stock",
                       component_id="inference.llama-cpp.stock-next")
    launch = compile_inference_engine_launch(configuration, runtime,
        _model(tmp_path, configuration), cache_root=_cache(tmp_path, "llama_cpp"))
    assert launch.argv[launch.argv.index("--reasoning-budget") + 1] == "1024"
    if effort is None:
        assert "--reasoning-effort" not in launch.argv
    else:
        assert launch.argv[launch.argv.index("--reasoning-effort") + 1] == effort
        assert launch.argv.count("--reasoning-effort") == 1


def test_legacy_options_keep_exact_serialized_shape():
    legacy = {"kv_cache_dtype": None, "tool_template": False, "reasoning": "auto",
              "reasoning_budget": None, "threads": None, "batch_size": 512,
              "gpu_layers": "all", "tensor_split": []}
    assert LlamaCppEngineOptions.from_dict(legacy).as_dict() == legacy


@pytest.mark.parametrize("fields", [
    {"reasoning_effort": "medium"},
    {"tool_template": True, "reasoning": "off", "reasoning_effort": "medium"},
    {"tool_template": True, "reasoning_effort": "medium --other"},
    {"tool_template": True, "reasoning_effort": 3},
])
def test_invalid_or_disabled_effort_refuses_before_launch(fields):
    with pytest.raises(InferenceModelContractError):
        LlamaCppEngineOptions(**fields)


@pytest.mark.parametrize("preset,build,gpus,layers", [
    ("local.llama-cpp-stock", "stock", (), 0),
    ("local.llama-cpp-stock-cuda", "stock", (GPU_0,), "all"),
    ("local.llama-cpp-buun", "buun", (GPU_0,), "all"),
])
def test_effort_not_sent_to_unqualified_runtimes(preset, build, gpus, layers):
    with pytest.raises(InferenceModelContractError, match="qualified stock-next"):
        _llama_config(preset_ref=preset, runtime_build=build, gpu_uuids=gpus,
            options=LlamaCppEngineOptions(tool_template=True, reasoning_effort="medium", gpu_layers=layers))


def test_capabilities_explain_native_effort_without_observing_or_loading_routes(tmp_path):
    binding, _, _, calls = setup(tmp_path)
    result = binding.handler(_context("models:read"), {"action": "capabilities"})
    control = result["native_reasoning_effort"]
    assert control["preset_refs"] == ["local.llama-cpp-stock-next"]
    assert control["configuration_field"] == "engine_options.reasoning_effort"
    assert control["optional"] is True
    assert set(control["engine_levels"]) == {"minimal", "low", "medium", "high", "xhigh", "max"}
    assert "model template" in control["guidance"] and "token cap" in control["guidance"]
    assert calls == []
