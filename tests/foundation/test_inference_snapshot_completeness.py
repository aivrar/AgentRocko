"""Reject partial checkpoints before a resource reservation or long startup."""
import json

import pytest

from agent_rocko.inference_model_resolution import InferenceModelResolver, InferenceModelUnavailable
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_inference_model_resolution import _snapshot, _vllm_configuration


def setup_snapshot(tmp_path):
    hub = tmp_path / "hub"
    snapshot = _snapshot(hub)
    resolver = InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path / "artifacts"), huggingface_hub_root=hub)
    return snapshot, resolver


def test_config_only_download_is_not_a_loadable_checkpoint(tmp_path):
    snapshot, resolver = setup_snapshot(tmp_path)
    (snapshot / "model.safetensors").unlink()
    (snapshot / "tokenizer.json").write_text("{}", encoding="utf-8")
    with pytest.raises(InferenceModelUnavailable, match="no model weights"):
        resolver.resolve(_vllm_configuration())


@pytest.mark.parametrize("index", [
    {"weight_map": {"layer1": "model.safetensors", "layer2": "missing.safetensors"}},
    {"weight_map": {"layer1": "../outside.safetensors"}},
    {"weight_map": {"layer1": 1}},
    {"weight_map": {}},
    [],
])
def test_incomplete_or_invalid_weight_index_is_refused(tmp_path, index):
    snapshot, resolver = setup_snapshot(tmp_path)
    (snapshot / "model.safetensors.index.json").write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(InferenceModelUnavailable, match="incomplete weight index"):
        resolver.resolve(_vllm_configuration())


def test_complete_sharded_checkpoint_is_accepted(tmp_path):
    snapshot, resolver = setup_snapshot(tmp_path)
    (snapshot / "second.safetensors").write_bytes(b"second-local-shard")
    (snapshot / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {
        "layer1": "model.safetensors", "layer2": "second.safetensors"}}), encoding="utf-8")
    assert resolver.resolve(_vllm_configuration()).private_path == snapshot.resolve()


def test_unindexed_pytorch_checkpoint_remains_supported(tmp_path):
    snapshot, resolver = setup_snapshot(tmp_path)
    (snapshot / "model.safetensors").rename(snapshot / "pytorch_model.bin")
    assert resolver.resolve(_vllm_configuration()).private_path == snapshot.resolve()
