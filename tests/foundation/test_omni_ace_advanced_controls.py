"""ACE advanced requests reach the effective worker without overriding defaults."""
import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_rocko.omni_generic_generation import (
    generic_omni_public_schema, prepare_generic_omni_invocation, prepare_audio_lab_ranked_request, audio_lab_ranked_public_schema,
)
from agent_rocko.product_artifacts import ProductArtifactStore


def overrides():
    path = Path("engines/omni/server/ace_step_loaders.py")
    names = {"_is_turbo_model", "_resolve_shift", "_resolve_sampler_mode", "_v15_request_overrides"}
    nodes = [n for n in ast.parse(path.read_text(encoding="utf-8")).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = dict(Any=Any, _AceStepState=object, get_ace_step_model=lambda _: None)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), ns)
    return ns["_v15_request_overrides"]


def test_advanced_flags_zero_values_and_lm_controls_reach_effective_worker(tmp_path):
    request = dict(prompt="Song", infer_method="sde", use_adg=True, dcw_enabled=False,
                   dcw_mode="double", dcw_scaler=0, dcw_high_scaler=0.3, dcw_wavelet="haar",
                   thinking=False, use_cot_caption=True, use_cot_metas=True, use_cot_language=False,
                   use_cot_lyrics=False, vocal_language="es", lm_temperature=0, lm_cfg_scale=1,
                   lm_top_k=0, lm_top_p=0.9, use_constrained_decoding=False)
    store = ProductArtifactStore(tmp_path / "artifacts")
    for mode in ("generate", "lyric2vocal", "text2samples"):
        prepared = prepare_generic_omni_invocation(engine_id="ace_step", mode=mode, request=request,
                                                 artifact_store=store, materialize_artifacts=False)
        assert dict(prepared.worker_payload) == request
    # All inherited generation modes expose the same typed controls.
    for mode in ("audio_to_audio", "cover", "edit", "extend", "extract", "lego", "repaint", "complete"):
        schema = generic_omni_public_schema("ace_step", mode)
        assert all(key in schema["properties"] for key in request)
    ranked = prepare_audio_lab_ranked_request({**request, "score_worker_id": "omni.audio_lab.score"}, "ace_step")
    assert dict(ranked.generation_payload) == request
    effective = overrides()(SimpleNamespace(model_variant="ace-1.5", model_default_cfg=1, model_profile={}), request)
    for key in ("infer_method", "use_adg", "dcw_enabled", "dcw_mode", "dcw_scaler", "dcw_high_scaler",
                "dcw_wavelet", "vocal_language", "lm_temperature", "lm_cfg_scale", "lm_top_k", "lm_top_p",
                "use_constrained_decoding", "use_cot_lyrics"):
        assert effective[key] == request[key]
    assert overrides()(SimpleNamespace(model_variant="ace-1.5", model_default_cfg=1, model_profile={}), {})["dcw_enabled"] is True
    assert overrides()(SimpleNamespace(model_variant="ace-1.5-sft", model_default_cfg=4, model_profile={}), {})["dcw_enabled"] is False


def test_precision_is_a_worker_load_choice_not_a_generation_field(tmp_path):
    for mode in ("generate", "cover", "repaint", "simple", "generate_ranked"):
        schema = (audio_lab_ranked_public_schema("ace_step") if mode == "generate_ranked"
                  else generic_omni_public_schema("ace_step", mode))
        assert "bf16" not in schema["properties"]
    with pytest.raises((TypeError, ValueError), match="bf16|unsupported|unknown"):
        prepare_generic_omni_invocation(engine_id="ace_step", mode="generate", request={"prompt":"Song", "bf16":False},
                                       artifact_store=ProductArtifactStore(tmp_path/"artifacts"),materialize_artifacts=False)


@pytest.mark.parametrize("field,value", [("lm_temperature", 2.01), ("lm_top_k", 201), ("dcw_scaler", -0.1),
                                        ("infer_method", "unknown"), ("thinking", "false"), ("vocal_language", "x" * 17)])
def test_invalid_advanced_values_reject_before_inference(tmp_path, field, value):
    with pytest.raises((TypeError, ValueError)):
        prepare_generic_omni_invocation(engine_id="ace_step", mode="generate",
                                       request={"prompt": "Song", field: value},
                                       artifact_store=ProductArtifactStore(tmp_path / "artifacts"), materialize_artifacts=False)
