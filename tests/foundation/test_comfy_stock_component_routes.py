"""Stock Comfy routing must own its weights and leave the loader untouched."""
import copy
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def _routes():
    path = Path(__file__).resolve().parents[2] / 'engines/comfy/preserved/omni_bridge/nodes/omni_multigpu.py'
    spec = importlib.util.spec_from_file_location('stock_component_routes', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Weight:
    def __init__(self):
        self.device = SimpleNamespace(type='cpu')
        self.values = [1.0]

    def data_ptr(self):
        return id(self.values)


class Model:
    def __init__(self):
        self.weight = Weight()
        self.model_loaded_weight_memory = 0
        self.model_lowvram = False
        self.current_weight_patches_uuid = None

    def parameters(self):
        return iter((self.weight,))

    def buffers(self):
        return iter(())


class StockPatcher:
    def __init__(self):
        self.model = Model()
        self.load_device = SimpleNamespace(type='cuda', index=0)
        self.offload_device = SimpleNamespace(type='cpu')
        self.patches = {}
        self.model_options = {'transformer_options': {}}

    def is_dynamic(self):
        return False

    def clone(self, disable_dynamic=False, model_override=None):
        clone = copy.copy(self)
        if model_override is not None:
            clone.model = model_override[0]
            clone.backup, clone.backup_buffers, clone.object_patches_backup, clone.pinned = model_override[1]
        return clone


@pytest.mark.parametrize('kind', ['vae', 'clip'])
def test_stock_component_routing_owns_weights_and_aligns_wrapper(kind, monkeypatch):
    routes = _routes()
    target = SimpleNamespace(type='cuda', index=1)
    monkeypatch.setattr(routes, '_resolve_device', lambda _value: target)
    patcher = StockPatcher()
    original = SimpleNamespace(patcher=patcher, first_stage_model=patcher.model, cond_stage_model=patcher.model)
    original.clone = lambda: copy.copy(original)
    node = routes.OmniRouteVAE() if kind == 'vae' else routes.OmniRouteCLIP()
    routed, = node.route(original, 'auxiliary:1')
    assert routed.patcher.model is not patcher.model
    routed.patcher.model.weight.values[0] = 7
    assert patcher.model.weight.values == [1.0]
    assert patcher.load_device.index == 0
    assert routed.patcher.load_device == target
    assert routed.patcher.offload_device == patcher.offload_device
    assert getattr(routed, 'first_stage_model' if kind == 'vae' else 'cond_stage_model') is routed.patcher.model
    assert routed.patcher.backup == {} and routed.patcher.pinned == set()


@pytest.mark.parametrize('unsafe', ['resident', 'patched', 'dynamic', 'shared_copy'])
def test_stock_fallback_refuses_unsafe_components(unsafe, monkeypatch):
    routes = _routes()
    target = SimpleNamespace(type='cuda', index=1)
    monkeypatch.setattr(routes, '_resolve_device', lambda _value: target)
    patcher = StockPatcher()
    if unsafe == 'resident':
        patcher.model.weight.device = SimpleNamespace(type='cuda')
    elif unsafe == 'patched':
        patcher.patches = {'weight': [object()]}
    elif unsafe == 'dynamic':
        patcher.is_dynamic = lambda: True
    else:
        patcher.model.__class__ = type('SharedModel', (Model,), {'__deepcopy__': lambda self, memo: self})
    with pytest.raises(RuntimeError):
        routes.OmniRouteVAE().route(SimpleNamespace(patcher=patcher), 'auxiliary:1')
    assert patcher.load_device.index == 0


def test_same_device_route_preserves_identity_and_fork_reload_remains_supported():
    routes = _routes()
    patcher = StockPatcher()
    assert routes._route_patcher(patcher, patcher.load_device) is patcher
    target = SimpleNamespace(type='cuda', index=1)
    expected = StockPatcher()
    patcher.deepclone_multigpu = lambda *, new_load_device: expected
    assert routes._route_patcher(patcher, target) is expected
    assert expected.load_device == target


def test_diffusion_without_reload_api_does_not_use_component_fallback():
    patcher = StockPatcher()
    with pytest.raises(RuntimeError, match='safe multi-GPU reload'):
        _routes()._route_patcher(patcher, SimpleNamespace(type='cuda', index=1))


def test_builtin_clip_cast_is_preserved_but_other_object_patches_refused(monkeypatch):
    class Dtype:
        pass

    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(dtype=Dtype))
    routes = _routes()
    patcher = StockPatcher()
    patcher.is_clip = True
    patcher.object_patches = {'manual_cast_dtype': Dtype()}
    target = SimpleNamespace(type='cuda', index=1)
    routed = routes._route_patcher(patcher, target, stock_component=True)
    assert routed.object_patches == patcher.object_patches
    patcher.object_patches['other_property'] = object()
    with pytest.raises(RuntimeError):
        routes._route_patcher(patcher, target, stock_component=True)
