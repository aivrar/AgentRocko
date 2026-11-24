"""Standalone Omni weights resolve only an atomically published managed view."""

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "engines/omni/server/config.py"


def _config(tmp_path):
    spec = importlib.util.spec_from_file_location("omni_weight_view_config_test", SOURCE)
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    config.MODELS_DIR = tmp_path / "legacy"
    config.COMPONENT_PACK_VIEW_ROOT = tmp_path / "views"
    return config


def test_published_view_wins_and_partial_stage_falls_back(tmp_path):
    config = _config(tmp_path)
    legacy = config.MODELS_DIR / "omni" / "qwen-omni-7b"
    view = config.COMPONENT_PACK_VIEW_ROOT / "omni.qwen-omni-7b"

    assert config.omni_weights_path("qwen_omni_7b", "qwen-omni-7b") == legacy
    (view / "qwen-omni-7b").mkdir(parents=True)
    assert config.omni_weights_path("qwen_omni_7b", "qwen-omni-7b") == legacy, "No manifest yet"

    (view / "pack-manifest.json").write_text('{"entry_id":"omni.qwen-omni-7b"}', encoding="utf-8")
    assert config.omni_weights_path("qwen_omni_7b", "qwen-omni-7b") == view / "qwen-omni-7b"
    assert config.omni_weights_path("qwen_omni_3b", "qwen-omni-3b") == (
        config.MODELS_DIR / "omni" / "qwen-omni-3b"
    ), "Another component's view is never borrowed"


def test_every_standalone_engine_has_a_distinct_component(tmp_path):
    config = _config(tmp_path)
    components = config.OMNI_WEIGHT_COMPONENTS
    assert set(components) == {
        "qwen_omni_3b", "qwen_omni_7b", "minicpm_o", "moshi", "anygpt",
        "qwen3_omni", "nemotron_nano_omni", "moss_tts", "moss_sfx",
    }
    assert len(set(components.values())) == len(components)
    assert all(value.startswith("omni.") for value in components.values())


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "../x", "/abs"])
def test_weights_directory_must_be_one_plain_name(tmp_path, name):
    config = _config(tmp_path)
    with pytest.raises(ValueError):
        config.omni_weights_path("moshi", name)


def test_worker_and_moss_loaders_use_the_resolver():
    worker = (ROOT / "engines/omni/server/omni_worker.py").read_text(encoding="utf-8")
    moss = (ROOT / "engines/omni/server/moss_tts_loaders.py").read_text(encoding="utf-8")
    assert 'MODELS_DIR / "omni"' not in worker
    assert 'MODELS_DIR / "omni"' not in moss
    assert worker.count("omni_weights_path(") == 6
    assert moss.count("omni_weights_path(") == 3


def test_audio_lab_and_minimax_use_only_published_subdirectories(tmp_path):
    config = _config(tmp_path)
    config.AUDIO_LAB_ROOT = tmp_path / "legacy" / "audio_lab"
    config.MINIMAX_MUSIC3_ROOT = tmp_path / "legacy" / "minimax_music3"
    lab = config.COMPONENT_PACK_VIEW_ROOT / config.AUDIO_LAB_COMPONENT
    music = config.COMPONENT_PACK_VIEW_ROOT / config.MINIMAX_MUSIC3_COMPONENT

    assert config.audio_lab_weights_path("sao-open-1.0") == config.AUDIO_LAB_ROOT / "sao-open-1.0"
    (lab / "sao-open-1.0").mkdir(parents=True)
    (lab / "clap/larger_clap_general").mkdir(parents=True)
    assert config.audio_lab_weights_path("sao-open-1.0") == config.AUDIO_LAB_ROOT / "sao-open-1.0"
    (lab / "pack-manifest.json").write_text("{}", encoding="utf-8")
    assert config.audio_lab_weights_path("sao-open-1.0") == lab / "sao-open-1.0"
    assert config.clap_weights_path("larger-clap-general") == lab / "clap/larger_clap_general"
    assert config.audio_lab_weights_path("sao-open-small") == config.AUDIO_LAB_ROOT / "sao-open-small", (
        "A variant absent from the published pack keeps its legacy location"
    )

    (music / "models/official-diffusers").mkdir(parents=True)
    assert config.minimax_music3_model_path("official-diffusers") == (
        config.MINIMAX_MUSIC3_ROOT / "models/official-diffusers"
    )
    (music / "pack-manifest.json").write_text("{}", encoding="utf-8")
    assert config.minimax_music3_model_path("official-diffusers") == music / "models/official-diffusers"
