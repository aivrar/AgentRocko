"""Report the pinned Rotor fork's extra key buffers before model startup."""
from dataclasses import replace

import pytest

from agent_rocko.inference_model_contracts import LlamaCppEngineOptions
from .test_inference_model_contracts import _llama_config, _model
from .test_inference_model_fleet import GPU_UUID, _composition, _manager


@pytest.mark.parametrize("key_cache,value_cache,expected", [
    ("planar3", None, True), ("planar4", None, True),
    ("iso3", None, True), ("iso4", None, True),
    ("q8_0", None, False), ("q8_0", "planar4", False),
])
def test_preview_explains_rotor_deferred_key_memory_before_effects(
        tmp_path, monkeypatch, key_cache, value_cache, expected):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _llama_config(preset_ref="local.llama-cpp-rotor", runtime_build="rotor",
        gpu_uuids=(GPU_UUID,), options=LlamaCppEngineOptions(
            gpu_layers="all", kv_cache_dtype=key_cache, kv_cache_dtype_v=value_cache))
    model = _model(tmp_path, config)
    runtime = replace(composition[4].resolve(config), engine="llama_cpp",
        runtime_build="rotor", component_id="inference.llama-cpp.rotor")
    monkeypatch.setattr(manager.model_resolver, "resolve", lambda selected: model)
    monkeypatch.setattr(manager.runtime_resolver, "resolve", lambda selected: runtime)
    plan = manager.plan_load(config)
    warnings = plan["qualification_warnings"]
    assert any("full-precision keys" in text and "compressed keys" in text
               and "peak" in text for text in warnings) is expected
    assert plan["configuration"] == config.as_dict()
    assert plan["executes_effects"] is False
    assert composition[1].active() == ()
    assert not composition[3].active_leases()
