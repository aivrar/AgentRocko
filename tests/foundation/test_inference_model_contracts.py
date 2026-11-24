from __future__ import annotations

from pathlib import Path
import json

import pytest

from agent_rocko.inference_model_contracts import (
    INFERENCE_PRIVATE_HOST,
    HuggingFaceFileBinding,
    HuggingFaceSnapshotBinding,
    InferenceModelContractError,
    InferenceModelLaunchConfiguration,
    InferenceResolvedModel,
    InferenceResolvedRuntime,
    LlamaCppEngineOptions,
    BuunVbrOptions,
    ProductArtifactBinding,
    VllmEngineOptions,
    compile_inference_engine_launch,
)
from agent_rocko.resource_contracts import ResourceVector


HF_REVISION = "1" * 40
HF_CONTENT_IDENTITY = "2" * 64
GGUF_IDENTITY = "3" * 64
RUNTIME_IDENTITY = "4" * 64
GPU_0 = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
GPU_1 = "GPU-11111111-2222-3333-4444-555555555555"


def _resources(*gpu_uuids: str) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=2_000,
        ram_bytes=16 * 1024**3,
        process_slots=1,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={item: 8 * 1024**3 for item in gpu_uuids},
    )


def _vllm_config(
    *,
    gpu_uuids: tuple[str, ...] = (GPU_0,),
    options: VllmEngineOptions | None = None,
) -> InferenceModelLaunchConfiguration:
    return InferenceModelLaunchConfiguration(
        instance_id="coder-a",
        preset_ref="local.vllm-throughput",
        engine="vllm",
        runtime_build="vllm",
        port=18_500,
        served_model_id="qwen/coder",
        model_binding=HuggingFaceSnapshotBinding(
            repository_id="Qwen/Qwen-Coder",
            revision=HF_REVISION,
        ),
        supported_roles=("worker", "coder"),
        capacity=8,
        context_tokens=32_768,
        resource_request=_resources(*gpu_uuids),
        gpu_uuids=gpu_uuids,
        engine_options=options or VllmEngineOptions(),
    )


def _llama_config(
    *,
    preset_ref: str = "local.llama-cpp-stock",
    runtime_build: str = "stock",
    gpu_uuids: tuple[str, ...] = (),
    options: LlamaCppEngineOptions | None = None,
) -> InferenceModelLaunchConfiguration:
    selected_options = options or LlamaCppEngineOptions(
        gpu_layers=0 if preset_ref == "local.llama-cpp-stock" else "all"
    )
    return InferenceModelLaunchConfiguration(
        instance_id="reviewer-a",
        preset_ref=preset_ref,
        engine="llama_cpp",
        runtime_build=runtime_build,  # type: ignore[arg-type]
        port=18_501,
        served_model_id="local-reviewer",
        model_binding=ProductArtifactBinding(artifact_id=f"sha256:{GGUF_IDENTITY}"),
        supported_roles=("reviewer",),
        capacity=4,
        context_tokens=16_384,
        resource_request=_resources(*gpu_uuids),
        gpu_uuids=gpu_uuids,
        engine_options=selected_options,
    )


def _runtime(
    tmp_path: Path,
    *,
    engine: str,
    build: str,
    component_id: str,
) -> InferenceResolvedRuntime:
    executable = tmp_path / "runtime bin" / (
        "vllm" if engine == "vllm" else "llama-server"
    )
    executable.parent.mkdir()
    executable.write_bytes(b"qualified-test-runtime")
    return InferenceResolvedRuntime(
        component_id=component_id,
        engine=engine,  # type: ignore[arg-type]
        runtime_build=build,  # type: ignore[arg-type]
        executable=executable,
        version_ref="0.28.0" if engine == "vllm" else "b123456",
        runtime_identity_sha256=RUNTIME_IDENTITY,
        working_directory=executable.parent,
    )


def _model(tmp_path: Path, configuration: InferenceModelLaunchConfiguration):
    if isinstance(configuration.model_binding, HuggingFaceSnapshotBinding):
        path = tmp_path / "model snapshots" / HF_REVISION
        path.mkdir(parents=True)
        return InferenceResolvedModel(
            binding=configuration.model_binding,
            private_path=path,
            size_bytes=123,
            content_identity_sha256=HF_CONTENT_IDENTITY,
        )
    path = tmp_path / "model artifacts" / "reviewer model.gguf"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"gguf")
    return InferenceResolvedModel(
        binding=configuration.model_binding,
        private_path=path,
        size_bytes=4,
        content_identity_sha256=GGUF_IDENTITY,
    )


def _cache(tmp_path: Path, engine: str) -> Path:
    root = tmp_path / "cache"
    (root / "inference" / engine).mkdir(parents=True)
    return root


def test_vllm_configuration_round_trips_and_compiles_exact_argv(tmp_path: Path):
    configuration = _vllm_config(
        options=VllmEngineOptions(
            dtype="bfloat16",
            quantization="modelopt",
            kv_cache_dtype="fp8_e4m3",
            tool_parser="hermes",
            trust_remote_code=True,
            trust_remote_code_review_sha256="6" * 64,
            enforce_eager=True,
            prefix_caching=True,
            gpu_memory_utilization_basis_points=8_750,
        )
    )
    rebuilt = InferenceModelLaunchConfiguration.from_dict(configuration.as_dict())
    assert rebuilt == configuration

    runtime = _runtime(
        tmp_path,
        engine="vllm",
        build="vllm",
        component_id="inference.vllm",
    )
    model = _model(tmp_path, configuration)
    launch = compile_inference_engine_launch(
        configuration,
        runtime,
        model,
        cache_root=_cache(tmp_path, "vllm"),
    )

    assert launch.argv[:3] == (
        str(runtime.executable),
        "serve",
        str(model.private_path),
    )
    assert launch.argv[launch.argv.index("--host") + 1] == INFERENCE_PRIVATE_HOST
    assert launch.argv[launch.argv.index("--gpu-memory-utilization") + 1] == "0.875"
    assert launch.argv[launch.argv.index("--tensor-parallel-size") + 1] == "1"
    assert "--trust-remote-code" in launch.argv
    assert "--enable-prefix-caching" in launch.argv
    assert launch.environment["HF_HUB_OFFLINE"] == "1"
    assert launch.environment["TRANSFORMERS_OFFLINE"] == "1"
    assert launch.environment["CUDA_VISIBLE_DEVICES"] == GPU_0
    projection = launch.audit_projection()
    assert projection["shell"] is False
    assert str(runtime.executable) not in str(projection)
    assert str(model.private_path) not in str(projection)


def test_vllm_multi_gpu_uses_stable_uuid_order_and_tensor_parallel_size(
    tmp_path: Path,
):
    configuration = _vllm_config(gpu_uuids=(GPU_1, GPU_0))
    runtime = _runtime(
        tmp_path,
        engine="vllm",
        build="vllm",
        component_id="inference.vllm",
    )
    launch = compile_inference_engine_launch(
        configuration,
        runtime,
        _model(tmp_path, configuration),
        cache_root=_cache(tmp_path, "vllm"),
    )
    assert launch.environment["CUDA_VISIBLE_DEVICES"] == f"{GPU_1},{GPU_0}"
    assert launch.argv[launch.argv.index("--tensor-parallel-size") + 1] == "2"


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("tool_parser", "hermes --trust-remote-code"),
        ("kv_cache_dtype", "fp8 --enforce-eager"),
        ("quantization", "modelopt --enforce-eager"),
    ),
)
def test_vllm_options_reject_flag_injection(field: str, value: str):
    values = VllmEngineOptions().as_dict()
    values[field] = value
    with pytest.raises(InferenceModelContractError):
        VllmEngineOptions.from_dict(values)


def test_vllm_options_reject_unknown_fields_and_unsafe_utilization():
    values = VllmEngineOptions().as_dict()
    values["extra_args"] = "--trust-remote-code"
    with pytest.raises(InferenceModelContractError, match="unknown field"):
        VllmEngineOptions.from_dict(values)
    with pytest.raises(InferenceModelContractError, match="between 1 and 9500"):
        VllmEngineOptions(gpu_memory_utilization_basis_points=9_501)
    with pytest.raises(InferenceModelContractError, match="exact review SHA"):
        VllmEngineOptions(trust_remote_code=True)


@pytest.mark.parametrize("preset", ["local.llama-cpp-stock", "local.llama-cpp-stock-cuda"])
def test_llama_compiler_preserves_stable_cache_and_typed_kv_flags(tmp_path: Path, preset):
    configuration = _llama_config(
        preset_ref=preset,
        options=LlamaCppEngineOptions(
            kv_cache_dtype="q4_0",
            threads=2,
            batch_size=512,
            gpu_layers=0,
        )
    )
    runtime = _runtime(
        tmp_path,
        engine="llama_cpp",
        build="stock",
        component_id=configuration.required_component_id,
    )
    model = _model(tmp_path, configuration)
    launch = compile_inference_engine_launch(
        configuration,
        runtime,
        model,
        cache_root=_cache(tmp_path, "llama_cpp"),
    )
    assert launch.argv[launch.argv.index("--model") + 1] == str(model.private_path)
    assert "--no-cache-idle-slots" in launch.argv
    assert launch.argv[launch.argv.index("--cache-ram") + 1] == "0"
    assert launch.argv[launch.argv.index("-fit") + 1] == "off"
    assert launch.argv[launch.argv.index("--cache-type-k") + 1] == "q4_0"
    assert launch.argv[launch.argv.index("--cache-type-v") + 1] == "q4_0"
    assert launch.argv[launch.argv.index("--flash-attn") + 1] == "on"
    assert launch.argv[launch.argv.index("--threads") + 1] == "2"
    assert launch.argv[launch.argv.index("--batch-size") + 1] == "512"
    assert str(model.private_path) is launch.argv[2] or launch.argv[2] == str(
        model.private_path
    )


@pytest.mark.parametrize("cache_k,cache_v,vbr", [
    (None, None, None),
    ("turbo4", "turbo3_tcq", None),
    ("vbr", "vbr", BuunVbrOptions(vram_mib=1024)),
    ("q8_0", "vbr", BuunVbrOptions(vram_mib=512, floor_bpv=3.25)),
])
def test_buun_compiles_explicit_cache_policy(tmp_path, cache_k, cache_v, vbr):
    config = _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun",
        gpu_uuids=(GPU_0,), options=LlamaCppEngineOptions(
            kv_cache_dtype=cache_k, kv_cache_dtype_v=cache_v, buun_vbr=vbr))
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict()) == config
    runtime = _runtime(tmp_path, engine="llama_cpp", build="buun", component_id=config.required_component_id)
    launch = compile_inference_engine_launch(config, runtime, _model(tmp_path, config), cache_root=_cache(tmp_path, "llama_cpp"))
    argv = launch.argv
    assert argv[argv.index("--cache-type-k") + 1] == (cache_k or "f16")
    assert argv[argv.index("--cache-type-v") + 1] == (cache_v or cache_k or "f16")
    assert ("--vbr-vram" in argv) == (vbr is not None)
    if vbr:
        assert argv[argv.index("--vbr-vram") + 1] == f"{vbr.vram_mib}M"
        assert argv[argv.index("--vbr-floor") + 1] == str(vbr.floor_bpv)
        assert argv[argv.index("--vbr-reclaim-floor") + 1] == "8.125"
        assert argv[argv.index("--vbr-reset-keep-frac") + 1] == "0.25"
        assert argv[argv.index("--flash-attn") + 1] == "on"
        assert "--no-context-shift" in argv
    assert "--vbr-codec" not in argv and "--vbr-entry" not in argv


@pytest.mark.parametrize("field,value", [
    ("vram_mib", 63), ("vram_mib", 1_048_577), ("vram_mib", True),
    ("floor_bpv", 1.0), ("floor_bpv", 17), ("floor_bpv", float("nan")),
    ("reclaim_floor_bpv", -1), ("reclaim_floor_bpv", float("inf")),
    ("reset_keep_fraction", 1.1), ("reset_keep_fraction", True),
])
def test_buun_vbr_limits_reject_invalid_numbers(field, value):
    fields = BuunVbrOptions(vram_mib=1024).as_dict()
    fields[field] = value
    with pytest.raises(InferenceModelContractError):
        BuunVbrOptions.from_dict(fields)


def test_buun_limits_require_vbr_and_reject_unknown_controls():
    with pytest.raises(InferenceModelContractError, match="VBR cache requires"):
        LlamaCppEngineOptions(kv_cache_dtype="vbr")
    with pytest.raises(InferenceModelContractError, match="VBR cache requires"):
        LlamaCppEngineOptions(buun_vbr=BuunVbrOptions(vram_mib=1024))
    with pytest.raises(InferenceModelContractError, match="unknown"):
        BuunVbrOptions.from_dict({**BuunVbrOptions(vram_mib=1024).as_dict(), "unknown_control": "auto"})
    legacy = LlamaCppEngineOptions().as_dict()
    assert "kv_cache_dtype_v" not in legacy and "buun_vbr" not in legacy
    assert LlamaCppEngineOptions.from_dict(legacy).as_dict() == legacy


@pytest.mark.parametrize("gpus,layers", [((), 0), ((GPU_0, GPU_1), "all"), ((GPU_0,), 0)])
def test_buun_unqualified_quantized_cache_requires_single_gpu(gpus, layers):
    with pytest.raises(InferenceModelContractError, match="one selected GPU"):
        _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun", gpu_uuids=gpus,
            options=LlamaCppEngineOptions(kv_cache_dtype="turbo3", gpu_layers=layers))


def test_buun_cache_policy_cannot_cross_runtime_or_reservation_boundary():
    with pytest.raises(InferenceModelContractError, match="require the qualified Buun"):
        _llama_config(options=LlamaCppEngineOptions(kv_cache_dtype_v="turbo4", gpu_layers=0))
    with pytest.raises(InferenceModelContractError, match="leave reserved VRAM"):
        _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun", gpu_uuids=(GPU_0,),
            options=LlamaCppEngineOptions(kv_cache_dtype="vbr", buun_vbr=BuunVbrOptions(vram_mib=8192)))


def test_llama_accepts_exact_single_copy_huggingface_file_binding():
    configuration = _llama_config()
    value = configuration.as_dict()
    value["model_binding"] = HuggingFaceFileBinding(
        repository_id="Test/Model-GGUF",
        revision=HF_REVISION,
        filename="Model-Q4_K_M.gguf",
        sha256=GGUF_IDENTITY,
    ).as_dict()
    rebuilt = InferenceModelLaunchConfiguration.from_dict(value)
    assert isinstance(rebuilt.model_binding, HuggingFaceFileBinding)
    assert rebuilt.model_binding.filename == "Model-Q4_K_M.gguf"
    invalid = rebuilt.model_binding.as_dict()
    invalid["filename"] = "../escape.gguf"
    with pytest.raises(InferenceModelContractError):
        HuggingFaceFileBinding.from_dict(invalid)


def test_llama_thread_and_batch_controls_are_bounded_and_round_trip():
    options = LlamaCppEngineOptions(threads=3, batch_size=768)
    assert LlamaCppEngineOptions.from_dict(options.as_dict()) == options
    with pytest.raises(InferenceModelContractError, match="threads"):
        LlamaCppEngineOptions(threads=0)
    with pytest.raises(InferenceModelContractError, match="batch_size"):
        LlamaCppEngineOptions(batch_size=0)


@pytest.mark.parametrize("capacity, expected", [(1, 16384), (4, 4096), (3, 5461), (64, 256)])
def test_llama_context_budget_is_per_slot_without_changing_saved_allocation(capacity, expected):
    value = _llama_config().as_dict()
    value["capacity"] = capacity
    configuration = InferenceModelLaunchConfiguration.from_dict(value)
    assert configuration.request_context_tokens == expected
    assert configuration.context_tokens == 16384
    assert configuration.as_dict() == value
    vllm = _vllm_config()
    assert vllm.request_context_tokens == vllm.context_tokens == 32768


def test_llama_launch_rejects_unusable_slot_context_before_process_start(tmp_path):
    value = _llama_config().as_dict()
    value.update(capacity=64, context_tokens=16384)
    configuration = InferenceModelLaunchConfiguration.from_dict(value)
    runtime = _runtime(tmp_path, engine="llama_cpp", build="stock", component_id="inference.llama-cpp.stock")
    with pytest.raises(InferenceModelContractError, match="512 tokens per concurrent slot"):
        compile_inference_engine_launch(configuration, runtime, _model(tmp_path, configuration), cache_root=_cache(tmp_path, "llama_cpp"))


def test_llama_multi_gpu_requires_exact_split_and_compiles_it(tmp_path: Path):
    with pytest.raises(InferenceModelContractError, match="one tensor split"):
        _llama_config(
            preset_ref="local.llama-cpp-buun",
            runtime_build="buun",
            gpu_uuids=(GPU_0, GPU_1),
        )
    configuration = _llama_config(
        preset_ref="local.llama-cpp-buun",
        runtime_build="buun",
        gpu_uuids=(GPU_0, GPU_1),
        options=LlamaCppEngineOptions(tensor_split=(10, 20)),
    )
    runtime = _runtime(
        tmp_path,
        engine="llama_cpp",
        build="buun",
        component_id="inference.llama-cpp.buun",
    )
    launch = compile_inference_engine_launch(
        configuration,
        runtime,
        _model(tmp_path, configuration),
        cache_root=_cache(tmp_path, "llama_cpp"),
    )
    assert launch.argv[launch.argv.index("--split-mode") + 1] == "layer"
    assert launch.argv[launch.argv.index("--tensor-split") + 1] == "10,20"


def test_llama_tool_and_reasoning_controls_are_explicit(tmp_path: Path):
    with pytest.raises(InferenceModelContractError, match="require"):
        LlamaCppEngineOptions(reasoning="on")
    configuration = _llama_config(
        options=LlamaCppEngineOptions(
            tool_template=True,
            reasoning="on",
            reasoning_budget=1_024,
            gpu_layers=0,
        )
    )
    runtime = _runtime(
        tmp_path,
        engine="llama_cpp",
        build="stock",
        component_id="inference.llama-cpp.stock",
    )
    launch = compile_inference_engine_launch(
        configuration,
        runtime,
        _model(tmp_path, configuration),
        cache_root=_cache(tmp_path, "llama_cpp"),
    )
    assert "--jinja" in launch.argv
    assert launch.argv[launch.argv.index("--reasoning") + 1] == "on"
    assert launch.argv[launch.argv.index("--reasoning-budget") + 1] == "1024"


def test_cpu_only_llama_requires_zero_gpu_layers_and_no_visibility(tmp_path: Path):
    with pytest.raises(InferenceModelContractError, match="stock llama.cpp runtime is CPU-only"):
        _llama_config(options=LlamaCppEngineOptions())
    with pytest.raises(InferenceModelContractError, match="stock llama.cpp runtime is CPU-only"):
        _llama_config(
            gpu_uuids=(GPU_0,),
            options=LlamaCppEngineOptions(gpu_layers=0),
        )
    configuration = _llama_config(
        gpu_uuids=(),
        options=LlamaCppEngineOptions(gpu_layers=0),
    )
    runtime = _runtime(
        tmp_path,
        engine="llama_cpp",
        build="stock",
        component_id="inference.llama-cpp.stock",
    )
    launch = compile_inference_engine_launch(
        configuration,
        runtime,
        _model(tmp_path, configuration),
        cache_root=_cache(tmp_path, "llama_cpp"),
    )
    assert launch.environment["CUDA_VISIBLE_DEVICES"] == ""
    assert launch.argv[launch.argv.index("--n-gpu-layers") + 1] == "0"


def test_configuration_rejects_ambiguous_runtime_model_and_resource_identity():
    values = _vllm_config().as_dict()
    values["runtime_build"] = "stock"
    with pytest.raises(InferenceModelContractError, match="selected preset"):
        InferenceModelLaunchConfiguration.from_dict(values)

    values = _vllm_config().as_dict()
    values["model_binding"] = {
        "kind": "product_artifact",
        "artifact_id": f"sha256:{GGUF_IDENTITY}",
    }
    with pytest.raises(InferenceModelContractError, match="snapshot binding"):
        InferenceModelLaunchConfiguration.from_dict(values)

    values = _vllm_config().as_dict()
    values["gpu_uuids"] = [GPU_1]
    with pytest.raises(InferenceModelContractError, match="exactly match"):
        InferenceModelLaunchConfiguration.from_dict(values)


def test_resolved_artifact_and_compiler_require_exact_identity(tmp_path: Path):
    configuration = _llama_config()
    model_path = tmp_path / "model.gguf"
    model_path.write_bytes(b"gguf")
    with pytest.raises(InferenceModelContractError, match="artifact_id"):
        InferenceResolvedModel(
            binding=configuration.model_binding,
            private_path=model_path,
            size_bytes=4,
            content_identity_sha256="5" * 64,
        )

    runtime = _runtime(
        tmp_path,
        engine="llama_cpp",
        build="stock",
        component_id="inference.llama-cpp.buun",
    )
    with pytest.raises(InferenceModelContractError, match="selected preset"):
        compile_inference_engine_launch(
            configuration,
            runtime,
            _model(tmp_path, configuration),
            cache_root=_cache(tmp_path, "llama_cpp"),
        )


def test_vllm_multimodal_controls_are_immutable_and_exact_launch_arguments(tmp_path):
    processor = {"max_pixels": 200704, "size": {"height": 448, "width": 448}}
    limits = {"image": 2, "audio": 0}
    options = VllmEngineOptions(mm_processor_kwargs=processor, limit_mm_per_prompt=limits)
    processor["size"]["height"] = 999
    limits["audio"] = 99
    configuration = _vllm_config(options=options)
    restored = InferenceModelLaunchConfiguration.from_dict(configuration.as_dict())
    assert restored == configuration
    launch = compile_inference_engine_launch(
        restored,
        _runtime(tmp_path, engine="vllm", build="vllm", component_id="inference.vllm"),
        _model(tmp_path, restored), cache_root=_cache(tmp_path, "vllm"),
    )
    assert json.loads(launch.argv[launch.argv.index("--mm-processor-kwargs") + 1]) == {
        "max_pixels": 200704, "size": {"height": 448, "width": 448},
    }
    assert json.loads(launch.argv[launch.argv.index("--limit-mm-per-prompt") + 1]) == {"image": 2, "audio": 0}
    assert launch.audit_projection()["shell"] is False
    assert VllmEngineOptions(mm_processor_kwargs={}, limit_mm_per_prompt={}) == VllmEngineOptions()
    assert "mm_processor_kwargs" not in VllmEngineOptions().as_dict()
    assert "limit_mm_per_prompt" not in VllmEngineOptions().as_dict()


@pytest.mark.parametrize("options", [
    {"limit_mm_per_prompt": {"image": True}},
    {"limit_mm_per_prompt": {"image": 65}},
    {"limit_mm_per_prompt": {"image": -1}},
    {"limit_mm_per_prompt": {"text": 1}},
    {"mm_processor_kwargs": {"nested": {"trust_remote_code": True}}},
    {"mm_processor_kwargs": {"max_pixels": float("nan")}},
    {"mm_processor_kwargs": {"size": [[[[[1]]]]]}},
    {"mm_processor_kwargs": {"crops": [1] * 65}},
    {"mm_processor_kwargs": {"text": "x" * 257}},
])
def test_vllm_multimodal_controls_reject_invalid_bounds_and_authority_overrides(options):
    with pytest.raises(InferenceModelContractError):
        VllmEngineOptions(**options)


def test_vllm_reasoning_parser_is_reviewed_and_legacy_omission_is_stable(tmp_path):
    legacy = _vllm_config()
    legacy_document = legacy.as_dict()
    assert "reasoning_parser" not in legacy_document["engine_options"]
    assert InferenceModelLaunchConfiguration.from_dict(legacy_document).semantic_sha256 == legacy.semantic_sha256
    selected = _vllm_config(options=VllmEngineOptions(reasoning_parser="qwen3"))
    assert selected.semantic_sha256 != legacy.semantic_sha256
    assert InferenceModelLaunchConfiguration.from_dict(selected.as_dict()) == selected
    runtime = _runtime(tmp_path, engine="vllm", build="vllm", component_id="inference.vllm")
    cache = _cache(tmp_path, "vllm")
    model = _model(tmp_path, selected)
    previous = compile_inference_engine_launch(legacy, runtime, model, cache_root=cache)
    launch = compile_inference_engine_launch(selected, runtime, model, cache_root=cache)
    assert launch.argv == previous.argv + ("--reasoning-parser", "qwen3")
    assert launch.environment == previous.environment
    assert launch.environment["VLLM_PLUGINS"] == ""
    assert "--trust-remote-code" not in launch.argv


@pytest.mark.parametrize("parser", ["", "qwen3 --trust-remote-code", "../custom", "file.py", 42, True])
def test_vllm_reasoning_parser_refuses_flags_paths_and_wrong_types(parser):
    values = VllmEngineOptions().as_dict()
    values["reasoning_parser"] = parser
    with pytest.raises(ValueError):
        VllmEngineOptions.from_dict(values)


def test_rotor_uses_its_supported_cache_limit_without_newer_stock_idle_flag(tmp_path):
    config = _llama_config(preset_ref="local.llama-cpp-rotor", runtime_build="rotor",
        gpu_uuids=(GPU_0,), options=LlamaCppEngineOptions(kv_cache_dtype="planar4"))
    runtime = _runtime(tmp_path, engine="llama_cpp", build="rotor", component_id=config.required_component_id)
    launch = compile_inference_engine_launch(config, runtime, _model(tmp_path, config),
        cache_root=_cache(tmp_path, "llama_cpp"))
    assert "--no-cache-idle-slots" not in launch.argv
    assert launch.argv[launch.argv.index("--cache-ram") + 1] == "0"
    assert launch.argv[launch.argv.index("-fit") + 1] == "off"
    assert launch.argv[launch.argv.index("--cache-type-k") + 1] == "planar4"
    assert launch.argv[launch.argv.index("--cache-type-v") + 1] == "planar4"


@pytest.mark.parametrize('mmap,mlock,modern,expected', [
    (False,False,True,('--load-mode','none')),
    (True,True,True,('--load-mode','mmap+mlock')),
    (False,True,True,('--load-mode','mlock')),
    (False,False,False,('--no-mmap',)),
    (True,True,False,('--mlock',)),
    (False,True,False,('--no-mmap','--mlock')),
])
def test_llama_memory_controls_compile_for_verified_runtime_syntax(tmp_path,mmap,mlock,modern,expected):
    from dataclasses import replace
    config=_llama_config(options=LlamaCppEngineOptions(gpu_layers=0,mmap=mmap,mlock=mlock))
    runtime=replace(_runtime(tmp_path,engine='llama_cpp',build='stock',component_id=config.required_component_id),llama_load_mode=modern)
    launch=compile_inference_engine_launch(config,runtime,_model(tmp_path,config),cache_root=_cache(tmp_path,'llama_cpp'))
    flags=('--load-mode','none','mlock','mmap+mlock','--no-mmap','--mlock')
    assert tuple(value for value in launch.argv if value in flags)==expected
