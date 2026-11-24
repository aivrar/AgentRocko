"""Published family content does not authorize absent alternate model variants."""
import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.omni_application_services import build_omni_management_application_service_binding
from tests.foundation.test_omni_engine_catalog import _context, _installed_core_state
from tests.foundation.test_omni_private_worker import _manager


FAMILIES = [
    ("anygpt", "chat", "base"),
    ("qwen_omni_7b", "base", "awq"),
    ("qwen3_omni", "instruct", "thinking"),
    ("nemotron_nano_omni", "bf16", "fp8"),
]


def publish(manager, engine, variant):
    manager.variant_content(engine, variant)
    config = manager._audio_lab_config
    info = config.get_variant(engine, variant)
    view = manager.state_root / "component-pack-views/components" / config.OMNI_WEIGHT_COMPONENTS[engine]
    model = view / info["weights_dir"]
    model.mkdir(parents=True)
    rows = []
    for name, body in [("config.json", b"{}"), ("model.safetensors", b"test-only weights")]:
        (model / name).write_bytes(body)
        rows.append({"relative_path": info["weights_dir"] + "/" + name, "size_bytes": len(body)})
    manifest = {"entry_id": view.name, "files": rows}
    (view / "pack-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return model, manifest


@pytest.mark.parametrize("engine,default,alternate", FAMILIES)
def test_public_preview_and_start_refuse_unpublished_alternate(tmp_path, engine, default, alternate):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    model, _ = publish(manager, engine, default)
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path), generic_manager=manager,
        device_provider=lambda: [{"id": "cuda:0", "uuid": "GPU-test", "vram_free_mb": 100000}],
        memory_provider=lambda: 100000,
    )
    request = {"action": "analyze", "engine_id": engine, "variant_id": alternate,
               "placement": {"mode": "single", "primary_device": "GPU-test"}}
    result = binding.handler(_context(), request)
    assert result["component_status"] == "installed"
    assert result["placement_plan"]["valid"]
    assert not result["worker_start_ready"]
    assert "omni.variant_content_missing:" + alternate in result["worker_start_blockers"]
    with pytest.raises(ApplicationServiceError, match="variant_content_missing"):
        binding.handler(_context(), {**request, "action": "worker_start", "instance_id": "absent"})
    record = binding.handler(_context(), {"action": "engine", "engine_id": engine})
    content = {row["variant_id"]: row["content_present"] for row in record["variant_content"]}
    assert content[default] and not content[alternate]
    assert binding.handler(_context(), {**request, "variant_id": default})["worker_start_ready"]
    (model / "model.safetensors").unlink()
    assert not binding.handler(_context(), {**request, "variant_id": default})["worker_start_ready"]
    assert manager.list() == () and containment.active() == ()
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("fault", ["size", "duplicate", "wrong_owner", "escape", "unpublished_file"])
def test_published_content_checks_authority_and_bounds(tmp_path, fault):
    manager, _, _, _ = _manager(tmp_path)
    model, manifest = publish(manager, "anygpt", "chat")
    if fault == "size":
        manifest["files"][1]["size_bytes"] += 1
    elif fault == "duplicate":
        manifest["files"].append(manifest["files"][0])
    elif fault == "wrong_owner":
        manifest["entry_id"] = "omni.other"
    elif fault == "escape":
        manifest["files"][1]["relative_path"] = "anygpt/../../escape.safetensors"
    else:
        manifest["files"] = manifest["files"][:1]
    (model.parent / "pack-manifest.json").write_text(json.dumps(manifest))
    if fault == "wrong_owner":
        with pytest.raises(RuntimeError, match="publication identity"):
            manager.variant_content("anygpt", "chat")
    else:
        assert not manager.variant_content("anygpt", "chat")["content_present"]


def test_legacy_override_and_managed_precedence_match_native_resolution(tmp_path, monkeypatch):
    manager, _, _, _ = _manager(tmp_path)
    manager.variant_content("anygpt", "base")
    config = manager._audio_lab_config
    conf = tmp_path / "env.conf"
    conf.write_text(f"MODELS_DIR={tmp_path / 'override'}\n")
    monkeypatch.setattr(config, "_ENV_CONF", conf)
    path = tmp_path / "override/omni/anygpt-base"
    path.mkdir(parents=True)
    (path / "config.json").write_text("{}")
    (path / "model.bin").write_bytes(b"legacy fixture")
    assert manager.variant_content("anygpt", "base")["content_present"]
    publish(manager, "anygpt", "chat")
    assert not manager.variant_content("anygpt", "base")["content_present"]
