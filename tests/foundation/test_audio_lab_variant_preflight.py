"""Actual loader metadata rejects missing variants before worker/resource admission."""
import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.omni_application_services import build_omni_management_application_service_binding
from agent_rocko.omni_private_worker import OmniPrivateWorkerUnavailable
from tests.foundation.test_omni_engine_catalog import _context, _installed_core_state
from tests.foundation.test_omni_private_worker import _audio_lab_configuration, _manager


def _binding(tmp_path, manager):
    return build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path), generic_manager=manager,
        device_provider=lambda: [], memory_provider=lambda: 32768,
    )


def _request():
    return {"action": "analyze", "engine_id": "audio_lab", "variant_id": "sao-open-small",
            "placement": {"mode": "single", "primary_device": "cpu", "cpu_memory_mb": 8192}}


@pytest.mark.parametrize("missing", ["weights", "config", "both"])
def test_missing_variant_refused_before_any_worker_or_reservation(tmp_path, missing):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    root = manager.state_root / "models/audio_lab/sao-open-small"
    if missing in {"weights", "both"}:
        (root / "model.safetensors").unlink()
    if missing in {"config", "both"}:
        (root / "model_config.json").unlink()
    binding = _binding(tmp_path, manager)
    result = binding.handler(_context(), _request())
    assert result["component_status"] == "installed"
    assert result["worker_start_ready"] is False
    assert "omni.variant_content_missing:sao-open-small" in result["worker_start_blockers"]
    with pytest.raises(ApplicationServiceError, match="variant_content_missing"):
        binding.handler(_context(), {**_request(), "action": "worker_start", "instance_id": "absent"})
    configuration = _audio_lab_configuration()
    with pytest.raises(OmniPrivateWorkerUnavailable, match="no loader-ready model files"):
        manager.start(configuration)
    assert manager.list() == () and manager._pending == {}
    assert lifecycle.get(configuration.worker_id) is None
    assert containment.active() == ()
    assert broker.snapshot()["active_count"] == 0


def test_start_rechecks_files_after_successful_analysis(tmp_path):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    binding = _binding(tmp_path, manager)
    assert binding.handler(_context(), _request())["worker_start_ready"] is True
    (manager.state_root / "models/audio_lab/sao-open-small/model.safetensors").unlink()
    config = _audio_lab_configuration()
    with pytest.raises(OmniPrivateWorkerUnavailable, match="no loader-ready model files"):
        manager.start(config)
    assert lifecycle.get(config.worker_id) is None
    assert broker.snapshot()["active_count"] == 0 and containment.active() == ()


@pytest.mark.parametrize("published", [False, True])
def test_catalog_content_follows_actual_published_view_and_legacy_fallback(tmp_path, published):
    manager, _, _, broker = _manager(tmp_path)
    view = manager.state_root / "component-pack-views/components/omni.audio-lab"
    variant = view / "sao-open-1.0"
    variant.mkdir(parents=True)
    (variant / "model.safetensors").write_bytes(b"isolated dummy weights")
    (variant / "model_index.json").write_text("{}")
    if published:
        (view / "pack-manifest.json").write_text("{}")
    record = _binding(tmp_path, manager).handler(_context(), {"action": "engine", "engine_id": "audio_lab"})
    content = {item["variant_id"]: item for item in record["variant_content"]}
    assert content["sao-open-1.0"]["content_present"] is published
    assert content["sao-open-1.0"]["loader_format"] == "diffusers"
    assert content["sao-open-small"]["content_present"] is True
    assert content["sao-open-small"]["loader_format"] == "native"
    assert all(item["validation"] == "loader_files_present" for item in content.values())
    assert record["weighted_runtime_qualified"] is False
    assert manager.list() == () and broker.snapshot()["active_count"] == 0
    assert all("path" not in item for item in content.values())


def test_explicit_model_root_matches_worker_env_conf_override(tmp_path, monkeypatch):
    manager, _, _, _ = _manager(tmp_path)
    assert manager.variant_content("audio_lab", "sao-open-small")["content_present"] is True
    config = manager._audio_lab_config
    conf = tmp_path / "omni.env"
    conf.write_text(f"MODELS_DIR={tmp_path / 'override'}\n")
    monkeypatch.setattr(config, "_ENV_CONF", conf)
    assert manager.variant_content("audio_lab", "sao-open-small")["content_present"] is False
    target = tmp_path / "override/audio_lab/sao-open-small"
    target.mkdir(parents=True)
    (target / "model.safetensors").write_bytes(b"isolated override dummy")
    (target / "model_config.json").write_text("{}")
    assert manager.variant_content("audio_lab", "sao-open-small")["content_present"] is True


def test_other_engines_and_custom_registry_are_not_reinterpreted(tmp_path):
    manager, _, _, _ = _manager(tmp_path)
    assert manager.variant_content("qwen_omni_3b", "base") is None
    assert manager.variant_content("audio_lab", "custom:test") is None
    assert manager._audio_lab_config is None
