"""A loaded ACE checkpoint keeps its reviewed capabilities until a real reload."""
import importlib.util
import sys
from unittest.mock import Mock

import pytest

from .test_ace_registered_variant_profile import registered  # noqa: F401


@pytest.fixture
def loaded(request, monkeypatch):
    config, publish, root = request.getfixturevalue("registered")
    path = publish()
    monkeypatch.setitem(sys.modules, "config", config)
    name = "ace_loaded_profile_test"
    spec = importlib.util.spec_from_file_location(name, root / "engines/omni/server/ace_step_loaders.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_cuda_cleanup", lambda state: None)
    monkeypatch.setattr(module, "_mode_lora_ready", lambda *args: False)
    def native(state, *args, **kwargs):
        state.model_pipe = object()
    monkeypatch.setattr(module, "_load_model_native", native)
    state = module._AceStepState(device="cpu")
    module.load_model(state, "custom:base-for-editing")
    return module, state, config, path


def test_receipt_change_does_not_relabel_loaded_base_and_requires_reload(loaded):
    import hashlib
    import json
    module, state, config, path = loaded
    before = module.current_state(state)
    assert "extract" in before["model_supported_tasks"]
    receipt = path / ".agent-rocko-asset.json"
    row = json.loads(receipt.read_bytes())
    for item in row["files"]:
        item["source"]["repository_id"] = "ACE-Step/acestep-v15-sft"
    body = {k: v for k, v in row.items() if k != "sha256"}
    row["sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    receipt.write_text(json.dumps(row))
    assert "extract" not in config.get_ace_step_model(state.model_variant)["supported_tasks"]
    assert module.current_state(state)["model_supported_tasks"] == before["model_supported_tasks"]
    with pytest.raises(ValueError, match="changed.*reload"):
        module._require_model_loaded(state)
    state.vae_needs_reload = True
    pipe = state.model_pipe
    with pytest.raises(ValueError, match="changed.*reload"):
        module._honor_vae_reload(state)
    assert state.model_pipe is pipe
    module.load_model(state, state.model_variant)
    assert "extract" not in module.current_state(state)["model_supported_tasks"]
    module._require_model_loaded(state)


def test_defaults_and_state_are_copies_of_successfully_loaded_profile(loaded, monkeypatch):
    module, state, config, _ = loaded
    profile = dict(config.get_ace_step_model(state.model_variant), shift_default=1.25)
    monkeypatch.setattr(module, "_resolve_model_variant", lambda name: (profile, object(), "native"))
    module.load_model(state, state.model_variant)
    profile["supported_tasks"].clear()
    profile["shift_default"] = 99
    assert module._resolve_shift(state, {}) == 1.25
    result = module.current_state(state)
    result["model_supported_tasks"].clear()
    assert "extract" in module.current_state(state)["model_supported_tasks"]
    assert state.model_profile["repository_revision"] == "a" * 40
    assert len(state.model_profile["receipt_sha256"]) == 64


@pytest.mark.parametrize("action", ["unload", "failed-load", "vae-reload"])
def test_profile_lifecycle_matches_actual_pipe(loaded, monkeypatch, action):
    module, state, _, _ = loaded
    previous = dict(state.model_profile)
    if action == "vae-reload":
        old = state.model_pipe
        state.vae_needs_reload = True
        module._honor_vae_reload(state)
        assert state.model_pipe is not old
        assert state.model_profile == previous and not state.vae_needs_reload
    else:
        if action == "failed-load":
            monkeypatch.setattr(module, "_load_model_native", Mock(side_effect=RuntimeError("fixture load failed")))
            with pytest.raises(RuntimeError, match="fixture load failed"):
                module.load_model(state, state.model_variant)
        else:
            module._free_model(state)
        assert state.model_pipe is None and state.model_profile == {}
        assert module.current_state(state)["model_supported_tasks"] == []
