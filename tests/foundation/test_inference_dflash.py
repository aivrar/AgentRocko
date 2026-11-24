from dataclasses import replace
import json
import os
from types import SimpleNamespace

import pytest

import agent_rocko.inference_model_contracts as contracts
import agent_rocko.inference_model_resolution as resolution
from agent_rocko.inference_model_contracts import (
    HuggingFaceSnapshotBinding, InferenceModelContractError,
    InferenceModelLaunchConfiguration, InferenceResolvedModel, VllmEngineOptions,
    compile_inference_engine_launch, validate_inference_memory_request,
)
from agent_rocko.inference_model_fleet import InferenceModelFleetConflict
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_inference_model_contracts import _vllm_config, _llama_config, _model, _runtime, _cache
from .test_inference_model_resolution import _snapshot, _vllm_configuration
from .test_inference_model_fleet import _composition, _configuration, _manager, _port


DRAFT = HuggingFaceSnapshotBinding(repository_id="Test/Draft", revision="8" * 40)


def _paired(configuration=None, **options):
    config = configuration or _vllm_config()
    return replace(config, draft_model_binding=DRAFT,
                   engine_options=replace(config.engine_options, dflash_tokens=8, **options))


def _draft(hub, *, block=16):
    path = hub / "models--Test--Draft" / "snapshots" / DRAFT.revision
    path.mkdir(parents=True)
    (path / "config.json").write_text(json.dumps({
        "architectures": ["DFlashDraftModel"], "dflash_config": {"block_size": block},
        "auto_map": {"AutoModel": "dflash.DFlashDraftModel"},
    }), encoding="utf-8")
    (path / "model.safetensors").write_bytes(b"native-draft-weights")
    return path


def test_dflash_optional_configuration_roundtrip_and_strict_pairing():
    plain = _vllm_config()
    assert "draft_model_binding" not in plain.as_dict()
    assert not {"dflash_tokens", "wsl_pin_memory"} & plain.as_dict()["engine_options"].keys()
    paired = _paired(wsl_pin_memory=True)
    assert InferenceModelLaunchConfiguration.from_dict(paired.as_dict()) == paired
    assert paired.semantic_sha256 != plain.semantic_sha256
    with pytest.raises(InferenceModelContractError, match="together"):
        replace(plain, draft_model_binding=DRAFT)
    with pytest.raises(InferenceModelContractError, match="together"):
        replace(plain, engine_options=VllmEngineOptions(dflash_tokens=8))
    with pytest.raises(InferenceModelContractError, match="distinct"):
        replace(paired, draft_model_binding=paired.model_binding)
    with pytest.raises(InferenceModelContractError, match="vLLM"):
        replace(_llama_config(), draft_model_binding=DRAFT)


@pytest.mark.parametrize("tokens", [True, 0, 17, "8", 1.5])
def test_dflash_refuses_unbounded_or_untyped_speculation(tokens):
    with pytest.raises((InferenceModelContractError, TypeError)):
        VllmEngineOptions(dflash_tokens=tokens)


def test_dflash_never_enables_remote_code_or_unrelated_pinned_memory():
    with pytest.raises(InferenceModelContractError, match="native"):
        VllmEngineOptions(dflash_tokens=8, trust_remote_code=True,
                          trust_remote_code_review_sha256="a" * 64)
    with pytest.raises(InferenceModelContractError, match="requires DFlash"):
        VllmEngineOptions(wsl_pin_memory=True)


def test_compiled_dflash_uses_exact_draft_and_keeps_target_identity(tmp_path, monkeypatch):
    configuration = _paired(wsl_pin_memory=True)
    target = _model(tmp_path, configuration)
    path = tmp_path / "draft with spaces"
    path.mkdir()
    draft = InferenceResolvedModel(binding=DRAFT, private_path=path,
                                    size_bytes=300, content_identity_sha256="9" * 64)
    model = replace(target, draft=draft)
    runtime = _runtime(tmp_path, engine="vllm", build="vllm", component_id="inference.vllm")
    cache = _cache(tmp_path, "vllm")
    monkeypatch.setattr(contracts.platform, "system", lambda: "Linux")
    monkeypatch.setattr(contracts.platform, "release", lambda: "microsoft-standard-WSL2")
    launch = compile_inference_engine_launch(configuration=configuration, runtime=runtime,
                                             model=model, cache_root=cache)
    spec = json.loads(launch.argv[launch.argv.index("--speculative-config") + 1])
    assert spec == {"method": "dflash", "model": str(path.resolve()), "num_speculative_tokens": 8}
    assert launch.environment["VLLM_USE_V2_MODEL_RUNNER"] == "1"
    assert launch.environment["VLLM_WSL2_ENABLE_PIN_MEMORY"] == "1"
    assert launch.environment["VLLM_PLUGINS"] == ""
    assert launch.environment["HF_HUB_OFFLINE"] == "1"
    assert "--trust-remote-code" not in launch.argv
    assert model.content_identity_sha256 == target.content_identity_sha256
    assert model.total_size_bytes == target.size_bytes + draft.size_bytes
    with pytest.raises(InferenceModelContractError, match="pinned-memory"):
        validate_inference_memory_request(_paired(), model)
    too_small = replace(configuration, resource_request=replace(
        configuration.resource_request, ram_bytes=model.total_size_bytes))
    with pytest.raises(InferenceModelContractError, match="combined target and draft"):
        validate_inference_memory_request(too_small, model)
    with pytest.raises(InferenceModelContractError, match="resolved draft"):
        compile_inference_engine_launch(configuration=configuration, runtime=runtime,
                                         model=target, cache_root=cache)


def test_resolver_verifies_draft_contents_and_bounds_metadata(tmp_path):
    hub = tmp_path / "hub"
    _snapshot(hub)
    draft_path = _draft(hub)
    resolver = resolution.InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
                                                huggingface_hub_root=hub)
    plain = _vllm_configuration()
    target = resolver.resolve(plain)
    first = resolver.resolve(_paired(plain))
    assert first.content_identity_sha256 == target.content_identity_sha256
    assert first.draft.binding == DRAFT
    assert first.total_size_bytes == first.size_bytes + first.draft.size_bytes
    # A same-length rewrite must alter the draft proof, including after a plan.
    weights = draft_path / "model.safetensors"
    weights.write_bytes(b"NATIVE-draft-weights")
    second = resolver.resolve(_paired(plain))
    assert second.draft.content_identity_sha256 != first.draft.content_identity_sha256
    assert second.content_identity_sha256 == first.content_identity_sha256
    (draft_path / "config.json").write_text(json.dumps({"architectures": ["DFlashDraftModel"],
                                                       "dflash_config": {"block_size": 4}}))
    with pytest.raises(resolution.InferenceModelUnavailable, match="block_size"):
        resolver.resolve(_paired(plain))


def test_paired_snapshot_cache_is_bounded_and_retains_metadata_checks(tmp_path, monkeypatch):
    hub = tmp_path / "hub"
    _snapshot(hub)
    draft = _draft(hub)
    resolver = resolution.InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
                                                huggingface_hub_root=hub)
    # Exercise the POSIX cache branch without changing pathlib's OS selection.
    # This checks cache mechanics; it does not claim Windows ctime has POSIX semantics.
    monkeypatch.setattr(resolution, "os", SimpleNamespace(**{**vars(os), "name": "posix"}))
    checked = []
    verify = resolver._verify_huggingface_snapshot
    def count(binding):
        checked.append(binding)
        # File proof uses the actual platform's stat/fstat semantics.
        with monkeypatch.context() as native:
            native.setattr(resolution, "os", os)
            return verify(binding)
    monkeypatch.setattr(resolver, "_verify_huggingface_snapshot", count)
    config = _paired(_vllm_configuration())
    resolver.resolve(config)
    resolver.resolve(config)
    assert checked == [config.model_binding, DRAFT]
    (draft / "model.safetensors").write_bytes(b"different size, forces renewed content proof")
    resolver.resolve(config)
    assert checked == [config.model_binding, DRAFT, DRAFT]
    assert len(resolver._verified_snapshots) == 2


def test_load_plan_binds_draft_proof_and_rejects_changed_draft_before_effects(tmp_path):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _paired(_configuration(_port()), wsl_pin_memory=True)
    draft = _draft(composition[5].huggingface_hub_root)
    plan = manager.plan_load(config)
    assert plan["model"]["draft"]["binding"] == DRAFT.as_dict()
    assert plan["model"]["total_size_bytes"] == plan["model"]["size_bytes"] + plan["model"]["draft"]["size_bytes"]
    assert any("experimental" in text for text in plan["qualification_warnings"])
    (draft / "model.safetensors").write_bytes(b"changed draft after review")
    with pytest.raises(InferenceModelFleetConflict, match="stale"):
        manager.load(config, reviewed_plan_sha256=plan["plan_sha256"], idempotency_key="draft-stale",
                     principal_id="operator-local", operation_id="draft-stale", confirmed=True)
    assert manager.list_status() == ()
    assert composition[1].active() == ()
    assert composition[3].snapshot()["active_count"] == 0
