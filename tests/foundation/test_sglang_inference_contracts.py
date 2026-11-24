"""SGLang stays within the fleet's model, resource and launch boundaries."""
from dataclasses import replace

import pytest

from agent_rocko.inference_model_contracts import (
    InferenceModelContractError,
    InferenceModelLaunchConfiguration,
    ProductArtifactBinding,
    SglangEngineOptions,
    compile_inference_engine_launch,
)
from .test_inference_model_contracts import (
    GPU_0, GPU_1, _cache, _model, _runtime, _vllm_config,
)
from .test_inference_model_fleet import _composition, _configuration, _manager


def _sglang_config(*, gpus=(GPU_0,), options=None):
    return replace(
        _vllm_config(gpu_uuids=gpus),
        preset_ref="local.sglang-throughput", engine="sglang", runtime_build="sglang",
        engine_options=options or SglangEngineOptions(),
    )


def test_sglang_uses_per_request_context_and_exact_gpu_order(tmp_path):
    options = SglangEngineOptions(
        quantization="compressed-tensors", tool_parser="qwen3_coder",
        reasoning_parser="qwen3", attention_backend="triton",
        linear_attention_backend="triton", prefix_caching=False,
        enforce_eager=True, max_total_tokens=65536,
    )
    config = _sglang_config(gpus=(GPU_1, GPU_0), options=options)
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict()) == config
    assert config.request_context_tokens == 32768
    runtime = _runtime(tmp_path, engine="sglang", build="sglang", component_id="inference.sglang")
    model = _model(tmp_path, config)
    launch = compile_inference_engine_launch(config, runtime, model, cache_root=_cache(tmp_path, "sglang"))
    argv = list(launch.argv)
    # The managed executable already runs `python -m sglang.launch_server`;
    # it is the server entry point, not the upstream top-level CLI dispatcher.
    assert argv[:3] == [str(runtime.executable), "--model-path", str(model.private_path)]
    assert "serve" not in argv
    for key, value in {
        "--host": "127.0.0.1", "--tp-size": "2", "--context-length": "32768",
        "--max-running-requests": "8", "--max-queued-requests": "8",
        "--max-total-tokens": "65536", "--mem-fraction-static": "0.8",
        "--tool-call-parser": "qwen3_coder", "--reasoning-parser": "qwen3",
        "--attention-backend": "triton", "--linear-attn-backend": "triton",
        "--cuda-graph-backend-decode": "disabled", "--cuda-graph-backend-prefill": "disabled",
    }.items():
        assert argv[argv.index(key) + 1] == value
    assert "--disable-radix-cache" in argv
    assert "--trust-remote-code" not in argv
    assert launch.environment["CUDA_VISIBLE_DEVICES"] == f"{GPU_1},{GPU_0}"
    assert launch.environment["VLLM_PLUGINS"] == ""
    assert launch.environment["PYTHONPATH"] == ""
    assert launch.environment["HF_HUB_OFFLINE"] == "1"
    assert launch.environment["MAX_JOBS"] == "2"
    assert launch.environment["SGLANG_JIT_CACHE_DIR"].endswith("sglang-jit")


@pytest.mark.parametrize("field,value", [
    ("tool_parser", "qwen --trust-remote-code"),
    ("attention_backend", "../../other"),
    ("reasoning_parser", "x\ncommand"),
    ("linear_attention_backend", "--help"),
    ("quantization", "unknown"),
    ("kv_cache_dtype", "turboquant_4bit_nc"),
    ("gpu_memory_utilization_basis_points", 9501),
    ("gpu_memory_utilization_basis_points", True),
    ("chunked_prefill_size", 129),
    ("prefix_caching", 1),
])
def test_sglang_rejects_invalid_native_options(field, value):
    with pytest.raises(InferenceModelContractError):
        SglangEngineOptions(**{field: value})


def test_sglang_refuses_authority_overrides_and_wrong_runtime_bindings():
    with pytest.raises(InferenceModelContractError):
        SglangEngineOptions.from_dict({**SglangEngineOptions().as_dict(), "trust_remote_code": True})
    with pytest.raises(InferenceModelContractError, match="snapshot binding"):
        replace(_sglang_config(), model_binding=ProductArtifactBinding("sha256:" + "a" * 64))
    with pytest.raises(InferenceModelContractError, match="at least one GPU"):
        _sglang_config(gpus=())
    with pytest.raises(InferenceModelContractError, match="differ from"):
        replace(_sglang_config(), runtime_build="vllm")


@pytest.mark.parametrize("pool", [16384, 32768 * 8 + 1])
def test_sglang_token_pool_cannot_misstate_request_capacity(pool):
    with pytest.raises(InferenceModelContractError, match="token pool"):
        _sglang_config(options=SglangEngineOptions(max_total_tokens=pool))


def test_sglang_gpu_fraction_cannot_exceed_reserved_vram(tmp_path, monkeypatch):
    manager = _manager(tmp_path, _composition(tmp_path))
    config = replace(
        _configuration(18531), preset_ref="local.sglang-throughput",
        engine="sglang", runtime_build="sglang",
        engine_options=SglangEngineOptions(gpu_memory_utilization_basis_points=9000),
    )
    monkeypatch.setattr(manager.runtime_resolver, "resolve", lambda _: pytest.fail("unsafe plan reached runtime resolution"))
    before = manager.resource_broker.active_leases()
    with pytest.raises(InferenceModelContractError, match="SGLang.*VRAM reservation"):
        manager.plan_load(config)
    assert manager.resource_broker.active_leases() == before
