"""The ACE core bundle resolves only an atomically published managed view."""

import importlib.util
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[2] / "engines/omni/server/config.py"


def test_core_bundle_uses_managed_view_and_rejects_partial_weights(tmp_path):
    spec = importlib.util.spec_from_file_location("ace_pack_config_test", SOURCE)
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    config.ACE_STEP_ROOT = tmp_path / "manual" / "ace_step"
    config.ACE_STEP_PACK_ROOT = tmp_path / "views" / "omni.ace-step"
    config.ACE_STEP_PACK_MODEL_ROOT = config.ACE_STEP_PACK_ROOT / "models" / "ace-1.5"

    assert config.ace_step_model_path("ace-1.5") == config.ACE_STEP_ROOT / "models" / "ace-1.5"
    assert not config.is_ace_step_model_installed("ace-1.5")
    files = (
        "acestep-v15-turbo/model.safetensors",
        "Qwen3-Embedding-0.6B/model.safetensors",
        "acestep-5Hz-lm-1.7B/model.safetensors",
        "vae/diffusion_pytorch_model.safetensors",
    )
    for relative in files:
        target = config.ACE_STEP_PACK_MODEL_ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"sentinel")
    assert not config.is_ace_step_model_installed("ace-1.5"), "Partial stage lacks a published manifest"

    manifest = config.ACE_STEP_PACK_ROOT / "pack-manifest.json"
    manifest.write_text('{"entry_id":"omni.ace-step"}', encoding="utf-8")
    assert config.ace_step_model_path("ace-1.5") == config.ACE_STEP_PACK_MODEL_ROOT
    assert config.is_ace_step_model_installed("ace-1.5")
    assert config.ace_step_core_component_path("Qwen3-Embedding-0.6B") == (
        config.ACE_STEP_PACK_MODEL_ROOT / "Qwen3-Embedding-0.6B"
    )
    assert config.ace_step_lm_available_path("ace-lm-1.7b") == (
        config.ACE_STEP_PACK_MODEL_ROOT / "acestep-5Hz-lm-1.7B"
    )
    (config.ACE_STEP_PACK_MODEL_ROOT / files[0]).unlink()
    assert not config.is_ace_step_model_installed("ace-1.5"), "Other weights cannot mask a missing DiT"
