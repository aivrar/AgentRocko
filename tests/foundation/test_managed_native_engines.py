"""Native optional engines keep exact bindings, cache roots and reservations."""

from dataclasses import replace
import hashlib
import struct

import pytest

from agent_rocko.inference_model_contracts import (
    HuggingFaceFileBinding,
    InferenceModelContractError,
    InferenceModelLaunchConfiguration,
    TqllmEngineOptions,
    MagnitudeEngineOptions,
    compile_inference_engine_launch,
)
from agent_rocko.inference_model_resolution import (
    InferenceModelResolver,
    InferenceModelUnavailable,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_inference_model_contracts import _vllm_config, _runtime, _cache


def native_config(engine="tqllm", **changes):
    base = _vllm_config()
    binding = HuggingFaceFileBinding("Test/Qwen", "1" * 40, "model.gguf", "3" * 64)
    configuration = replace(
        base,
        preset_ref="local." + engine,
        engine=engine,
        runtime_build=engine,
        model_binding=binding,
        capacity=1,
        context_tokens=16384,
        resource_request=replace(base.resource_request, process_slots=4),
        served_model_id="local-qwen"
        if engine == "tqllm"
        else "hf:Test/Qwen/model.gguf",
        engine_options=TqllmEngineOptions()
        if engine == "tqllm"
        else MagnitudeEngineOptions(),
    )
    return replace(configuration, **changes)


def _minimal_gguf(architecture="qwen35moe"):
    key = b"general.architecture"
    val = architecture.encode("utf-8")
    return (
        b"GGUF"
        + struct.pack("<IQQ", 3, 0, 1)
        + struct.pack("<Q", len(key))
        + key
        + struct.pack("<IQ", 8, len(val))
        + val
    )


def local_files(
    tmp_path,
    config,
    *,
    vocab=b"llama-mtp-vocab-v1 100 4\n0\n1\n2\n99\n",
    target_bytes=None,
):
    root = tmp_path / "hub/models--Test--Qwen/snapshots" / ("1" * 40)
    root.mkdir(parents=True)
    bindings = []
    for name, data in (
        ("model.gguf", _minimal_gguf("qwen35moe") if target_bytes is None else target_bytes),
        ("draft.gguf", b"GGUF-draft"),
        ("vocab.txt", vocab),
    ):
        (root / name).write_bytes(data)
        bindings.append(
            HuggingFaceFileBinding(
                "Test/Qwen", "1" * 40, name, hashlib.sha256(data).hexdigest()
            )
        )
    configuration = replace(
        config,
        model_binding=bindings[0],
        draft_model_binding=bindings[1] if config.engine == "tqllm" else None,
        companion_model_binding=bindings[2] if config.engine == "tqllm" else None,
    )
    resolver = InferenceModelResolver(
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        huggingface_hub_root=tmp_path / "hub",
    )
    return configuration, resolver


@pytest.mark.parametrize("engine", ["tqllm", "magnitude"])
def test_native_engine_roundtrip_compiles_exact_model_and_reservation(tmp_path, engine):
    configuration, resolver = local_files(tmp_path, native_config(engine))
    model = resolver.resolve(configuration)
    runtime = _runtime(
        tmp_path, engine=engine, build=engine, component_id="inference." + engine
    )
    launch = compile_inference_engine_launch(
        configuration, runtime, model, cache_root=_cache(tmp_path, engine)
    )
    assert (
        InferenceModelLaunchConfiguration.from_dict(configuration.as_dict())
        == configuration
    )
    argv = list(launch.argv)
    assert argv[argv.index("--model") + 1] == str(model.private_path)
    assert argv[argv.index("--vram-budget-mib") + 1] == "8192"
    if engine == "tqllm":
        assert argv[argv.index("--draft") + 1] == str(model.draft.private_path)
        assert argv[argv.index("--vocabulary") + 1] == str(model.companion.private_path)
        assert model.content_identity_sha256 == configuration.model_binding.sha256
    else:
        view = argv[argv.index("--model-view-root") + 1]
        assert "inference/vllm/huggingface/agent-rocko-views/magnitude" in view.replace(
            "\\", "/"
        )


def test_tq_context_is_shared_and_single_slot_cache_cannot_mask_concurrency():
    config = native_config()
    with pytest.raises(InferenceModelContractError, match="one slot"):
        replace(config, capacity=2)
    two = replace(
        config,
        capacity=2,
        context_tokens=32768,
        engine_options=replace(config.engine_options, prompt_caching=False),
    )
    assert two.request_context_tokens == 16384


@pytest.mark.parametrize("engine", ["tqllm", "magnitude"])
def test_native_limits_reject_missing_gpu_or_insufficient_process_slots(engine):
    config = native_config(engine)
    with pytest.raises(InferenceModelContractError):
        replace(
            config, resource_request=replace(config.resource_request, process_slots=1)
        )
    with pytest.raises(InferenceModelContractError):
        replace(
            config,
            gpu_uuids=(),
            resource_request=replace(config.resource_request, vram_bytes_by_device={}),
        )


@pytest.mark.parametrize(
    "vocab",
    [b"0\n1\n", b"llama-mtp-vocab-v1 3 2\n1\n1\n", b"llama-mtp-vocab-v1 3 2\n1\n3\n"],
)
def test_tq_vocabulary_requires_its_real_header_count_and_range(tmp_path, vocab):
    config, resolver = local_files(tmp_path, native_config(), vocab=vocab)
    with pytest.raises(InferenceModelUnavailable, match="vocabulary"):
        resolver.resolve(config)


@pytest.mark.parametrize("arch,allowed", [("qwen35", True), ("qwen35moe", True), ("llama", False)])
def test_tq_preflight_requires_qwen35_architecture_before_hashing(tmp_path, monkeypatch, arch, allowed):
    from agent_rocko import inference_model_resolution

    config, resolver = local_files(tmp_path, native_config(), target_bytes=_minimal_gguf(arch))
    if not allowed:
        monkeypatch.setattr(
            inference_model_resolution,
            "_hash_file",
            lambda *a, **k: pytest.fail("incompatible GGUF must fail before hashing"),
        )
        with pytest.raises(InferenceModelUnavailable, match="qwen35"):
            resolver.resolve(config)
    else:
        resolved = resolver.resolve(config)
        assert resolved.content_identity_sha256 == config.model_binding.sha256


def test_tq_draft_and_vocabulary_are_both_verified_without_changing_target_identity(
    tmp_path,
):
    config, resolver = local_files(tmp_path, native_config())
    first = resolver.resolve(config)
    first.companion.private_path.write_bytes(b"llama-mtp-vocab-v1 100 4\n0\n1\n2\n98\n")
    with pytest.raises(InferenceModelUnavailable, match="SHA-256"):
        resolver.resolve(config)
    newer = replace(
        config,
        companion_model_binding=replace(
            config.companion_model_binding,
            sha256=hashlib.sha256(
                first.companion.private_path.read_bytes()
            ).hexdigest(),
        ),
    )
    assert (
        resolver.resolve(newer).content_identity_sha256 == first.content_identity_sha256
    )


def test_magnitude_cannot_publish_an_unrelated_alias_or_unqualified_capacity():
    config = native_config("magnitude")
    with pytest.raises(InferenceModelContractError, match="served_model_id"):
        replace(config, served_model_id="another-model")
    with pytest.raises(InferenceModelContractError, match="at most two"):
        replace(config, capacity=3)


def test_magnitude_readback_is_generation_bound_and_limits_execution(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace
    from agent_rocko.inference_model_worker import (
        InferenceModelWorkerSupervisor,
        InferenceModelWorkerProtocolError,
    )
    from agent_rocko.inference_model_fleet import (
        InferenceModelFleetError,
        InferenceModelFleetGenerationChanged,
    )
    from .test_inference_model_fleet import _manager, _composition, _ready_record

    config = native_config("magnitude")
    allocation = {
        "contextWindowTokens": 8192,
        "memoryDomains": [
            {
                "memoryDomainId": "cuda:" + config.gpu_uuids[0].removeprefix("GPU-"),
                "modelBytes": 1024,
                "contextBytes": 2048,
                "computeBytes": 512,
                "auxiliaryBytes": 0,
            }
        ],
    }
    instances = {
        "instances": [
            {
                "modelId": config.served_model_id,
                "lifecycle": {"_tag": "Ready", "allocation": allocation},
            }
        ]
    }
    owner = object.__new__(InferenceModelWorkerSupervisor)
    owner.configuration = config
    owner._context_readback = None
    owner._client = SimpleNamespace(_get_json=lambda *a, **k: instances)
    owner._read_context(4)
    assert owner.context_status(generation=3) is None
    observed = owner.context_status(generation=4)
    assert observed["request_context_tokens"] == 8192
    assert observed["runtime_total_token_pool"] is None
    assert observed["capacity_source"] == "host_admission_limit"
    manager = _manager(tmp_path, _composition(tmp_path))
    monkeypatch.setattr(manager, "_record_for_route", lambda _: _ready_record(config))
    status = {"published": True, "worker_generation": 4, "request_context_tokens": 8192}
    monkeypatch.setattr(manager, "status", lambda *a, **k: status)
    assert manager.execution_binding(config.route_ref).context_tokens == 8192
    status["request_context_tokens"] = None
    with pytest.raises(InferenceModelFleetError, match="context readback"):
        manager.execution_binding(config.route_ref)
    status["published"] = False
    with pytest.raises(InferenceModelFleetGenerationChanged):
        manager.execution_binding(config.route_ref)
    allocation["memoryDomains"][0]["modelBytes"] = -1
    with pytest.raises(InferenceModelWorkerProtocolError):
        owner._read_context(5)
    assert owner.context_status(generation=5) is None
