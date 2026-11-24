"""Narration normalization reaches real timeline clips without changing old plans."""
import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError

from agent_rocko.vme_production import build_vme_production_project
from .test_creator_production import production, finish
from .test_vme_production import _runtime, _plan


def test_published_production_schema_accepts_normalized_audio(tmp_path):
    _projects, artifacts, _binding, _context = _runtime(tmp_path)
    plan = _plan(artifacts)
    contract = Path(__file__).resolve().parents[2] / "contracts/product/vme-production.schema.json"
    validator = Draft202012Validator(json.loads(contract.read_text(encoding="utf-8")))
    validator.validate(plan)
    plan["audio_tracks"][0]["normalize"] = True
    validator.validate(plan)
    plan["audio_tracks"][0]["normalize"] = "true"
    with pytest.raises(ValidationError):
        validator.validate(plan)


def test_compact_production_normalization_is_opt_in_and_strict(tmp_path):
    _projects, artifacts, _binding, _context = _runtime(tmp_path)
    plan = _plan(artifacts)
    legacy = build_vme_production_project(artifacts, plan, project_name="Film")
    audio = next(c for c in legacy["project"]["timeline"]["clips"] if c["type"] == "audio")
    assert audio["normalize_audio"] is False
    plan["audio_tracks"][0]["normalize"] = True
    built = build_vme_production_project(artifacts, plan, project_name="Film")
    audio = next(c for c in built["project"]["timeline"]["clips"] if c["type"] == "audio")
    assert audio["normalize_audio"] is True
    plan["audio_tracks"][0]["normalize"] = "true"
    with pytest.raises(ValueError, match="normalize must be boolean"):
        build_vme_production_project(artifacts, plan, project_name="Film")


def test_background_recipe_places_normalized_audio_and_preserves_legacy_preview(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    try:
        legacy = runtime.preview(context, request)
        assert "normalize_audio" not in legacy["speech_options"]["placement"]
        request["plan"]["normalize_narration"] = True
        preview = runtime.preview(context, request)
        assert preview["speech_options"]["placement"]["normalize_audio"] is True
        invalid = copy.deepcopy(request)
        invalid["plan"]["normalize_narration"] = 1
        with pytest.raises(ValueError, match="normalize_narration must be boolean"):
            runtime.preview(context, invalid)
        assert not provider.jobs and not render.calls
        runtime.start(context, request)
        result = finish(runtime, context)
        assert result["state"] == "awaiting_review", result
        document = runtime.authority.load(result["project"])["project"]
        audio = [c for c in document["timeline"]["clips"] if c["type"] == "audio"]
        assert len(audio) == 2 and all(c["normalize_audio"] is True for c in audio)
        assert not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
