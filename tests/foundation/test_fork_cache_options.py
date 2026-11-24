"""Fork-specific cache controls cannot leak into incompatible runtime launches."""
import pytest

from agent_rocko.inference_model_contracts import (
    BuunVbrOptions, InferenceModelContractError, InferenceModelLaunchConfiguration,
    LlamaCppEngineOptions, compile_inference_engine_launch,
)
from .test_inference_model_contracts import GPU_0, _cache, _llama_config, _model, _runtime


@pytest.mark.parametrize("key,value", [("planar3", "planar4"), ("iso4", "iso3"), ("turbo4", "turbo2")])
def test_rotor_cache_configuration_roundtrips_to_exact_native_arguments(tmp_path, key, value):
    config = _llama_config(preset_ref="local.llama-cpp-rotor", runtime_build="rotor", gpu_uuids=(GPU_0,),
        options=LlamaCppEngineOptions(kv_cache_dtype=key, kv_cache_dtype_v=value))
    restored = InferenceModelLaunchConfiguration.from_dict(config.as_dict())
    runtime = _runtime(tmp_path, engine="llama_cpp", build="rotor", component_id=config.required_component_id)
    launch = compile_inference_engine_launch(restored, runtime, _model(tmp_path, config), cache_root=_cache(tmp_path, "llama_cpp"))
    assert launch.argv[launch.argv.index("--cache-type-k") + 1] == key
    assert launch.argv[launch.argv.index("--cache-type-v") + 1] == value
    assert launch.argv[launch.argv.index("--flash-attn") + 1] == "on"


@pytest.mark.parametrize("build,cache", [("stock", "planar3"), ("buun", "iso4"), ("rotor", "turbo3_tcq")])
def test_cache_methods_require_the_runtime_that_implements_them(build, cache):
    with pytest.raises(InferenceModelContractError, match="runtime that implements"):
        _llama_config(preset_ref="local.llama-cpp-" + build, runtime_build=build, gpu_uuids=(GPU_0,),
            options=LlamaCppEngineOptions(kv_cache_dtype=cache))


def test_explicit_vbr_codec_entry_reach_native_launch_without_changing_saved_defaults(tmp_path):
    old = {"vram_mib": 1024, "floor_bpv": 4.125, "reclaim_floor_bpv": 8.125, "reset_keep_fraction": 0.25}
    assert BuunVbrOptions.from_dict(old).as_dict() == old
    options = BuunVbrOptions(vram_mib=1024, codec="turbo", entry="turbo8")
    config = _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun", gpu_uuids=(GPU_0,),
        options=LlamaCppEngineOptions(kv_cache_dtype="vbr", buun_vbr=options))
    config = InferenceModelLaunchConfiguration.from_dict(config.as_dict())
    runtime = _runtime(tmp_path, engine="llama_cpp", build="buun", component_id=config.required_component_id)
    launch = compile_inference_engine_launch(config, runtime, _model(tmp_path, config), cache_root=_cache(tmp_path, "llama_cpp"))
    assert launch.argv[launch.argv.index("--vbr-codec") + 1] == "turbo"
    assert launch.argv[launch.argv.index("--vbr-entry") + 1] == "turbo8"
    with pytest.raises(InferenceModelContractError, match="classic codec"):
        BuunVbrOptions(vram_mib=1024, codec="turbo", entry="q8_0")
    with pytest.raises(InferenceModelContractError, match="requires an F16"):
        BuunVbrOptions(vram_mib=1024, codec="classic", entry="turbo4")
