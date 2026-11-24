"""A staged VAE must work with both the bundled core and donor reload hooks."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest


@pytest.mark.parametrize("reload_factory", [False, True])
def test_disk_vae_keeps_native_loading_when_donor_reload_factory_is_absent(monkeypatch, reload_factory):
    root = Path(__file__).resolve().parents[2] / "engines/comfy/preserved/omni_bridge/nodes"
    package = ModuleType("staged_vae_test_nodes")
    package.__path__ = [str(root)]
    monkeypatch.setitem(sys.modules, package.__name__, package)
    spec = importlib.util.spec_from_file_location(package.__name__ + ".omni_staged_h3", root / "omni_staged_h3.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_resolve_device", lambda value: value)
    patcher = SimpleNamespace(load_device="cpu", cached_patcher_init=None)
    calls = []
    def vae(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(patcher=patcher, throw_exception_if_invalid=lambda: calls.append("validated"))
    sd = ModuleType("comfy.sd"); sd.VAE = vae
    utils = ModuleType("comfy.utils")
    utils.load_torch_file = lambda path, return_metadata: ({"weights": 1}, {"source": "test"})
    comfy = ModuleType("comfy"); comfy.sd = sd; comfy.utils = utils
    folders = ModuleType("folder_paths")
    folders.get_full_path_or_raise = lambda category, name: f"/models/{category}/{name}"
    for name, value in (("comfy", comfy), ("comfy.sd", sd), ("comfy.utils", utils), ("folder_paths", folders)):
        monkeypatch.setitem(sys.modules, name, value)
    if reload_factory:
        sd.load_vae_patcher = lambda *args: patcher
    result, path = module._load_disk_vae("exact.safetensors", "cpu")
    assert result.patcher is patcher and path == "/models/vae/exact.safetensors"
    assert calls == [{"sd": {"weights": 1}, "metadata": {"source": "test"}, "device": "cpu"}, "validated"]
    assert patcher.cached_patcher_init == ((sd.load_vae_patcher, (path, {"source": "test"}, "cpu")) if reload_factory else None)
