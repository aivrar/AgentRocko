"""Native vLLM cache choices fail early on unqualified recurrent models."""
import json

import pytest

from agent_rocko.inference_model_contracts import (
    InferenceModelContractError,
    VllmEngineOptions,
    VLLM_TURBOQUANT_KV_DTYPES,
    compile_inference_engine_launch,
)
from agent_rocko.inference_model_resolution import InferenceModelResolver, InferenceModelUnavailable
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_inference_model_contracts import _cache, _model, _runtime, _vllm_config
from .test_inference_model_resolution import _snapshot, _vllm_configuration


@pytest.mark.parametrize("dtype", sorted(VLLM_TURBOQUANT_KV_DTYPES) + ["float16", "bfloat16"])
def test_native_cache_names_compile_without_legacy_metadata(tmp_path, dtype):
    config = _vllm_config(options=VllmEngineOptions(kv_cache_dtype=dtype, prefix_caching=False))
    rebuilt = type(config).from_dict(config.as_dict())
    runtime = _runtime(tmp_path, engine="vllm", build="vllm", component_id="inference.vllm")
    argv = compile_inference_engine_launch(rebuilt, runtime, _model(tmp_path, rebuilt), cache_root=_cache(tmp_path, "vllm")).argv
    assert argv[argv.index("--kv-cache-dtype") + 1] == dtype
    assert "--no-enable-prefix-caching" in argv
    assert "--enable-prefix-caching" not in argv


@pytest.mark.parametrize("dtype", ["turboquant25", "turboquant35", "turboquant_2bit_nc"])
def test_unregistered_recipes_remain_refused(dtype):
    with pytest.raises(InferenceModelContractError):
        VllmEngineOptions(kv_cache_dtype=dtype)


@pytest.mark.parametrize("config", [
    {"mamba_ssm_dtype": "float32"},
    {"text_config": {"ssm_state_size": 128}},
    {"layer_types": ["full_attention", "mamba"]},
    {"text_config": {"layer_types": ["full_attention", "linear_attention"]}},
])
def test_hybrid_turboquant_refused_during_resolution_before_loading(tmp_path, config):
    hub = tmp_path / "hub"
    snapshot = _snapshot(hub)
    (snapshot / "config.json").write_text(json.dumps(config), encoding="utf-8")
    resolver = InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"), huggingface_hub_root=hub)
    with pytest.raises(InferenceModelUnavailable, match="hybrid/recurrent"):
        resolver.resolve(_vllm_configuration(options=VllmEngineOptions(kv_cache_dtype="turboquant_4bit_nc")))
    # The same valid model is still selectable with a conventional cache.
    assert resolver.resolve(_vllm_configuration(options=VllmEngineOptions(kv_cache_dtype="auto"))).private_path == snapshot.resolve()


def test_plain_decoder_native_turboquant_resolves(tmp_path):
    hub = tmp_path / "hub"
    snapshot = _snapshot(hub)
    (snapshot / "config.json").write_text('{"layer_types":["full_attention"],"mamba_ssm_dtype":null}', encoding="utf-8")
    resolver = InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"), huggingface_hub_root=hub)
    assert resolver.resolve(_vllm_configuration(options=VllmEngineOptions(kv_cache_dtype="turboquant_3bit_nc"))).private_path == snapshot.resolve()


@pytest.mark.parametrize("bad_config", ["[]", "{", '"' + "x" * (1024 * 1024) + '"'], ids=["array", "invalid-json", "over-size-bound"])
def test_native_turboquant_config_probe_is_bounded_and_explicit(tmp_path, bad_config):
    hub = tmp_path / "hub"
    snapshot = _snapshot(hub)
    (snapshot / "config.json").write_text(bad_config, encoding="utf-8")
    resolver = InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"), huggingface_hub_root=hub)
    with pytest.raises(InferenceModelUnavailable, match="TurboQuant"):
        resolver.resolve(_vllm_configuration(options=VllmEngineOptions(kv_cache_dtype="turboquant_4bit_nc")))
