import hashlib
import json
import threading
from dataclasses import replace

import pytest

from agent_rocko.model_hub import ModelHubDownloadManager, ModelHubConflict
from agent_rocko.omni_model_assets import OmniModelAssets
from agent_rocko.omni_private_worker import OmniPrivateWorkerConflict, OmniWorkerLaunchConfiguration
from agent_rocko.omni_application_services import build_omni_management_application_service_binding
from .test_omni_private_worker import _manager, _configuration, _ace_configuration
from .test_omni_application_services import _manage_context


def downloaded(hub, filename, content, *, revision="a" * 40):
    source = {"kind": "huggingface_file", "repository_id": "Test/Assets", "revision": revision,
              "filename": filename, "sha256": hashlib.sha256(content).hexdigest()}
    path = hub._destination(source["repository_id"], revision, filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    receipt = {**{key: source[key] for key in ("repository_id", "revision", "filename", "sha256")},
               "binding": source, "size_bytes": len(content)}
    path.with_name(path.name + ".agent-rocko-model.json").write_text(json.dumps(receipt), encoding="utf-8")
    return source, path


@pytest.fixture
def assets(tmp_path):
    hub = ModelHubDownloadManager(tmp_path / "hub")
    config, config_path = downloaded(hub, "dit/config.json", b'{"model_type":"ace"}')
    weight, path = downloaded(hub, "dit/model.safetensors", b"test weights" * 1024)
    return OmniModelAssets(tmp_path / "state", hub), [config, weight], [config_path, path]


def register(store, files, **kwargs):
    return store.register("ace_step", "model", "example", files, subfolder="dit", estimated_vram_mb=8192, **kwargs)


def test_snapshot_review_publish_restore_remove_is_single_copy(assets):
    store, files, originals = assets
    assert register(store, files)["status"] == "planned"
    assert not store.models.exists()
    result = register(store, files, dry_run=False)
    assert result["status"] == "registered"
    target = store.models / "ace_step/custom/model/example"
    assert (target / "model.safetensors").samefile(originals[1])
    assert register(store, files, dry_run=False) == result
    restored = OmniModelAssets(store.models.parent, store.hub)
    assert restored.inventory("ace_step")["assets"][0]["present"]
    assert restored.require("ace_step", "model", "custom:example") == result["asset"]
    assert restored.remove("ace_step", "model", "example")["downloaded_files_retained"]
    assert not target.exists() and all(path.exists() for path in originals)


@pytest.mark.parametrize("fault", ["mixed_revision", "bad_hash", "missing_config", "traversal"])
def test_bad_snapshots_fail_without_publication(assets, fault):
    store, files, originals = assets
    if fault == "mixed_revision":
        files[1], _ = downloaded(store.hub, "dit/model.safetensors", b"other", revision="b" * 40)
    elif fault == "bad_hash":
        originals[1].write_bytes(b"x" * originals[1].stat().st_size)
    elif fault == "missing_config":
        files = files[1:]
    else:
        files[0] = {**files[0], "filename": "../config.json"}
    with pytest.raises((ValueError, ModelHubConflict)):
        register(store, files, dry_run=False)
    assert not store.models.exists()


def test_cancellation_and_link_failure_leave_no_partial_registration(assets, monkeypatch):
    store, files, _ = assets
    def cancel():
        raise InterruptedError("cancelled")
    with pytest.raises(InterruptedError):
        register(store, files, dry_run=False, check_active=cancel)
    assert not store.models.exists()
    import agent_rocko.omni_model_assets as module
    real_link = module.os.link
    def fail_second(source, target, **kwargs):
        if str(target).endswith(".safetensors"):
            raise OSError("cannot link")
        return real_link(source, target, **kwargs)
    monkeypatch.setattr(module.os, "link", fail_second)
    with pytest.raises(ValueError, match="hard links"):
        register(store, files, dry_run=False)
    assert not list(store.models.rglob("*.safetensors"))
    assert not list(store.models.rglob(".register-*"))


def test_removal_keeps_unregistered_files_and_changed_links(assets):
    store, files, _ = assets
    register(store, files, dry_run=False)
    target = store.models / "ace_step/custom/model/example"
    unrelated = target / "notes.txt"
    unrelated.write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="unregistered"):
        store.remove("ace_step", "model", "example")
    assert unrelated.read_text() == "keep" and (target / "model.safetensors").exists()
    unrelated.unlink()
    weight = target / "model.safetensors"
    data = weight.read_bytes()
    weight.unlink()
    weight.write_bytes(data)
    with pytest.raises(ValueError, match="files changed"):
        store.remove("ace_step", "model", "example")
    assert weight.exists()


def test_registration_excludes_same_engine_start_without_blocking_status(tmp_path):
    manager, *_ = _manager(tmp_path)
    configuration = _configuration()
    with manager.asset_mutation(configuration.engine_id):
        with pytest.raises(OmniPrivateWorkerConflict, match="asset change"):
            manager.start(configuration)
        result = []
        thread = threading.Thread(target=lambda: result.append(manager.list()))
        thread.start()
        thread.join(2)
        assert not thread.is_alive() and result == [()]
    manager._pending[configuration.worker_id] = configuration
    with pytest.raises(OmniPrivateWorkerConflict, match="Stop"):
        with manager.asset_mutation(configuration.engine_id):
            pytest.fail("active engine allowed asset removal")
    manager._pending.clear()


def test_custom_variant_and_standalone_lora_configuration_reaches_worker(tmp_path, assets):
    manager, *_ = _manager(tmp_path)
    store, files, _ = assets
    register(store, files, dry_run=False)
    manager.model_assets = store
    original = _ace_configuration()
    configuration = replace(original, variant_id="custom:example", placement_plan={**original.as_dict()["placement_plan"], "variant": "custom:example"})
    assert OmniWorkerLaunchConfiguration.from_dict(configuration.as_dict()) == configuration
    command = manager._supervisor(configuration)._command()
    assert command[command.index("--variant") + 1] == "custom:example"
    assert "--variant-weights-dir" not in command
    base = _configuration()
    lora = replace(base, lora_asset="custom:adapter", placement_plan=base.as_dict()["placement_plan"])
    assert OmniWorkerLaunchConfiguration.from_dict(lora.as_dict()) == lora
    command = manager._supervisor(lora)._command()
    assert command[command.index("--lora") + 1].replace("\\", "/").endswith("qwen_omni_3b/custom/lora/adapter")
    with pytest.raises(OSError):
        manager.start(lora)  # unregistered adapter rejected before process spawn
    assert manager.list() == ()


def test_management_registration_catalog_and_analysis_use_registered_estimate(tmp_path, assets):
    manager, *_ = _manager(tmp_path)
    store, files, _ = assets
    binding = build_omni_management_application_service_binding(generic_manager=manager, model_hub=store.hub,
        device_provider=lambda: [], memory_provider=lambda: 65536)
    context = _manage_context()
    request = {"action": "asset_register", "engine_id": "ace_step", "kind": "model", "name": "example",
               "files": files, "subfolder": "dit", "estimated_vram_mb": 9216}
    assert binding.handler(context, request)["status"] == "planned"
    binding.handler(context, {**request, "dry_run": False, "confirmation": "register-asset:ace_step:model:example"})
    engine = binding.handler(context, {"action": "engine", "engine_id": "ace_step"})
    assert engine["definition"]["variants"][-1]["variant_id"] == "custom:example"
    analysis = binding.handler(context, {"action": "analyze", "engine_id": "ace_step", "variant_id": "custom:example"})
    assert analysis["variant"]["estimated_vram_mb"] == 9216
    assert not analysis["loads_weights"]


def test_removal_resumes_missing_owned_files_but_preserves_unknown_directory(assets):
    store, files, _ = assets
    register(store, files, dry_run=False)
    target = store.models / "ace_step/custom/model/example"
    unknown = target / "extra"
    unknown.mkdir()
    with pytest.raises(ValueError, match="unregistered directories"):
        store.remove("ace_step", "model", "example")
    assert (target / "config.json").exists()
    unknown.rmdir()
    (target / "config.json").unlink()  # interrupted removal
    assert store.remove("ace_step", "model", "example")["removed"]
    assert store.remove("ace_step", "model", "example")["removed"]


def test_actual_worker_custom_vae_lookup_resolves_registered_layout(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "engines/omni/server"
    monkeypatch.syspath_prepend(str(root))
    spec = importlib.util.spec_from_file_location("omni_asset_config_test", root / "config.py")
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    monkeypatch.setattr(config, "ACE_STEP_ROOT", tmp_path)
    target = tmp_path / "custom/vae/example"
    target.mkdir(parents=True)
    (target / "vae.safetensors").write_bytes(b"test weights")
    assert config.get_ace_step_vae("custom:example")["weights_dir"] == "custom/vae/example"
    assert config.ace_step_vae_path("custom:example") == target
    assert config.is_ace_step_vae_installed("custom:example")
    with pytest.raises(ValueError):
        config.get_ace_step_vae("custom:../../outside")


def test_registered_custom_model_and_vae_pass_actual_supervisor_boundary(tmp_path, assets):
    manager, *_ = _manager(tmp_path)
    store, files, _ = assets
    register(store, files, dry_run=False)
    store.register("ace_step", "vae", "vae-example", files, subfolder="dit", dry_run=False)
    manager.model_assets = store
    base = _ace_configuration()
    configuration = replace(base, variant_id="custom:example",
        placement_plan={**base.as_dict()["placement_plan"], "variant": "custom:example"})
    try:
        started = manager.start(configuration)
        assert started["variant_id"] == "custom:example"
        loaded = manager.load(configuration.worker_id, {"vae_variant": "custom:vae-example"})
        assert loaded["loaded"]
        with pytest.raises(OmniPrivateWorkerConflict, match="Stop"):
            with manager.asset_mutation("ace_step"):
                pytest.fail("loaded model allowed asset removal")
    finally:
        manager.stop_all()
