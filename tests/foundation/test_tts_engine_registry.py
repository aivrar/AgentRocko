"""The speech engine registry is the single per-engine authority."""

from agent_rocko import tts_capacity_preflight, tts_precision, tts_static_planning
from agent_rocko.tts_engine_registry import (
    ENGINE_IDS,
    SYNTHESIS_ENGINE,
    SYNTHESIS_ENGINE_IDS,
    TTS_ENGINES,
    engine_table,
    engines_with,
)


def test_every_synthesis_engine_is_planned_and_sized():
    assert set(SYNTHESIS_ENGINE_IDS) == set(tts_static_planning.TTS_STATIC_MODELS)
    assert set(ENGINE_IDS) == set(tts_capacity_preflight.TTS_MODEL_VRAM_ESTIMATE_GB)
    for model in SYNTHESIS_ENGINE_IDS:
        entry = TTS_ENGINES[model]
        assert entry["kind"] == SYNTHESIS_ENGINE
        assert entry["text_limit"] > 0
        assert entry["infer_timeout_sec"] > 0
        assert entry["audio_profile"]["sample_rate"] > 0
        assert tts_static_planning.TTS_TEXT_LIMITS[model] == entry["text_limit"]


def test_views_are_independent_copies():
    table = engine_table("defaults", synthesis_only=True)
    table["xtts"]["temperature"] = 99.0
    assert TTS_ENGINES["xtts"]["defaults"]["temperature"] != 99.0


def test_flags_project_policy_tables():
    assert tts_precision.EXPLICIT_PRECISION_MODELS == engines_with("explicit_precision")
    assert tts_static_planning.TTS_NETWORK_BACKED_MODELS == engines_with("network_backed")
