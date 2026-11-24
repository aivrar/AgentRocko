"""A returned loader object is not ready until its placement is admitted."""
import ast
import json
import logging
import re
import threading
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

WORKER = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"


def worker(model, *, cpu_mb=0, gpu_mb=8, requested="auto"):
    tree = ast.parse(WORKER.read_text(encoding="utf-8-sig"))
    names = {"_validate_loaded_placement", "_placement_cpu_backing", "_placement_quant_tensors", "_load_model", "health",
             "_clear_failed_load_frames"}  # red1: _load_model clears a failed load's frames through it.
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    for node in nodes:
        node.decorator_list = []
    limits = {"cuda:0": gpu_mb}
    if cpu_mb:
        limits["cpu"] = cpu_mb
    namespace = dict(
        re=re, json=json, traceback=traceback, logger=logging.getLogger(__name__),
        _load_lock=threading.Lock(), _INFER_LOCK=threading.Lock(),
        _loaded=False, _model_obj=None, _loaded_placement=None,
        _model_name="fixture", _device="cuda:0", _variant_id="base", _lora_path=None,
        _gpu_memory_snapshot=lambda: [],
        _release_loaded_model_state=lambda: None,
        _LOADERS={"fixture": lambda device: {"model": model}},
        _placement_config={"placement_family": "standalone_sharding", "mode": "auto",
                           "logical_max_memory_mb": limits, "hf_device_map": requested,
                           "allow_cpu": bool(cpu_mb)},
    )
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(WORKER), "exec"), namespace)
    return namespace


def fake_tensor(device, size=1024, element_size=2):
    return SimpleNamespace(device=device, shape=(size,), dtype='fixture',
                           numel=lambda: size, element_size=lambda: element_size)


def model(device, *, resident=None, size=1024, mapping=None, parameters=None):
    tensor = fake_tensor(resident or device, size)
    m = SimpleNamespace(hf_device_map={"": device} if mapping is None else mapping,
                        named_parameters=lambda **kwargs: parameters or [("layer.weight", tensor)],
                        named_buffers=lambda **kwargs: [])
    if resident == 'meta' and device == 'cpu':
        Hook = type('AlignDevicesHook', (), {'__module__': 'accelerate.hooks'})
        m._hf_hook = Hook()
        m._hf_hook.offload = True
        m._hf_hook.execution_device = 'cuda:0'
        m._hf_hook.weights_map = {'layer.weight': fake_tensor('cpu', size)}
        m.get_submodule = lambda name: SimpleNamespace()
    return m


@pytest.mark.parametrize("device", ["cpu", "disk", "cuda:7", True])
def test_unadmitted_map_never_becomes_ready(device):
    w = worker(model(device))
    with pytest.raises(RuntimeError, match="admitted|invalid"):
        w["_load_model"]()
    assert w["_loaded"] is False
    assert w["_model_obj"] is None
    assert w["health"]()["actual_placement"] is None


def test_valid_gpu_assignment_is_measured_and_separate_from_requested_mode():
    w = worker(model(0, resident="cuda:0"))
    w["_load_model"]()
    assert w["_loaded"] is True
    health = w["health"]()
    assert health["placement_mode"] == "auto"
    actual = health["actual_placement"]
    assert actual["module_map"] == [{"module": "", "device": "cuda:0"}]
    assert actual["weight_bytes_by_device"] == {"cuda:0": 2048}
    assert actual["assignment_count"] == 1
    assert len(actual["map_sha256"]) == 64


def test_allowed_cpu_offload_checks_meta_weight_size_against_its_own_budget():
    w = worker(model("cpu", resident="meta"), cpu_mb=1)
    w["_load_model"]()
    assert w["health"]()["actual_placement"]["weight_bytes_by_device"] == {"cpu": 2048}
    w = worker(model("cpu", resident="meta", size=1024**2), cpu_mb=1)
    with pytest.raises(RuntimeError, match="exceed"):
        w["_load_model"]()
    assert w["_loaded"] is False


@pytest.mark.parametrize("resident", ["cpu", "cuda:7", "meta"])
def test_a_plausible_map_does_not_hide_unexpected_tensor_residency(resident):
    w = worker(model("cuda:0", resident=resident))
    with pytest.raises(RuntimeError):
        w["_load_model"]()
    assert w["_loaded"] is False


def test_explicit_module_map_and_gpu_weight_budget_are_enforced():
    w = worker(model("cuda:0"), cpu_mb=1, requested={"": "cpu"})
    with pytest.raises(RuntimeError, match="explicit module"):
        w["_load_model"]()
    w = worker(model("cuda:0", size=1024**2), gpu_mb=1)
    with pytest.raises(RuntimeError, match="exceed"):
        w["_load_model"]()


def test_missing_device_map_is_not_silently_qualified():
    w = worker(SimpleNamespace())
    with pytest.raises(RuntimeError, match="verifiable device map"):
        w["_load_model"]()
    assert w["_loaded"] is False


@pytest.mark.parametrize("gpu_mb,buffer_device,accepted", [(1, "cuda:0", True),
                                                           (0, "cuda:0", False),
                                                           (1, "cuda:7", False)])
def test_cpu_offload_buffers_use_only_admitted_execution_memory(gpu_mb, buffer_device, accepted):
    m = model("cpu", resident="meta")
    buffer = SimpleNamespace(device=buffer_device, numel=lambda: 64, element_size=lambda: 4)
    m.named_buffers = lambda **kwargs: [("layer.buffer", buffer)]
    w = worker(m, cpu_mb=1, gpu_mb=gpu_mb)
    if accepted:
        w["_load_model"]()
        assert w["health"]()["actual_placement"]["weight_bytes_by_device"] == {"cpu": 2048, "cuda:0": 256}
    else:
        with pytest.raises(RuntimeError):
            w["_load_model"]()
        assert w["_loaded"] is False


@pytest.mark.parametrize("resident,accepted", [("cuda:0", True), ("cpu", False),
                                              ("cuda:7", False), ("meta", False)])
def test_mapless_direct_loading_checks_real_tensors(resident, accepted):
    m = model(resident)
    del m.hf_device_map
    w = worker(m)
    if accepted:
        w["_load_model"]()
        actual = w["health"]()["actual_placement"]
        assert actual["map_source"] == "tensor_residency"
        assert actual["module_map"] == [{"module": "", "device": "cuda:0"}]
        assert actual["weight_bytes_by_device"] == {"cuda:0": 2048}
    else:
        with pytest.raises(RuntimeError):
            w["_load_model"]()
        assert w["_loaded"] is False


def test_verified_root_assignment_passes_the_real_private_health_client(monkeypatch):
    import io
    import agent_rocko.omni_private_worker as transport
    w = worker(model("cuda:0"))
    w["_load_model"]()
    encoded = json.dumps(w["health"]()).encode()
    response = io.BytesIO(encoded)
    response.headers = {"Content-Length": str(len(encoded))}
    monkeypatch.setattr(transport.urllib.request, "urlopen", lambda *args, **kwargs: response)
    health = transport.OmniPrivateWorkerClient(18400, "test-token-" * 5).health()
    assert health["loaded"] is True
    assert health["actual_placement"]["module_map"] == [{"module": "", "device": "cuda:0"}]


def test_gpu_health_identity_survives_sorted_plan_serialization():
    from agent_rocko.omni_placement import analyze_omni_placement
    plan = analyze_omni_placement(model="qwen_omni_3b", variant="base",
        placement_family="standalone_sharding", estimated_vram_mb=14336, legacy_device=None,
        placement={"mode":"auto", "primary_device":"GPU-3090", "require_all":True},
        devices=[{"id":"cuda:0", "uuid":"GPU-3060", "vram_free_mb":10000},
                 {"id":"cuda:1", "uuid":"GPU-3090", "vram_free_mb":22000}], managed_pids=set())
    assert plan["valid"] is True
    tree = ast.parse(WORKER.read_text(encoding="utf-8-sig"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_gpu_memory_snapshot")
    ns = {"_placement_config":json.loads(json.dumps(plan,sort_keys=True)), "_device":"cuda:0",
          "_get_vram_info":lambda device:(1000, 24576 if device=="cuda:0" else 12288)}
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(WORKER),"exec"),ns)
    by_uuid = {row["uuid"]:row for row in ns["_gpu_memory_snapshot"]()}
    assert by_uuid["GPU-3090"]["logical_device"] == "cuda:0"
    assert by_uuid["GPU-3090"]["physical_device"] == "cuda:1"
    assert by_uuid["GPU-3090"]["vram_total_mb"] == 24576
    assert by_uuid["GPU-3060"]["logical_device"] == "cuda:1"
    assert by_uuid["GPU-3060"]["vram_total_mb"] == 12288


def test_qwen_catalog_does_not_admit_less_than_its_observed_weight_size():
    from agent_rocko.omni_engine_catalog import load_omni_engine_catalog
    from agent_rocko.omni_placement import analyze_omni_placement
    engine = load_omni_engine_catalog().require("qwen_omni_3b")
    for free, valid in [(9000,False), (24576,True)]:
        plan = analyze_omni_placement(model=engine.engine_id, variant="base",
            placement_family=engine.placement_family,
            estimated_vram_mb=engine.variant("base").estimated_vram_mb, legacy_device=None,
            placement={"mode":"single", "reserve_mb":1024},
            devices=[{"id":"cuda:0", "uuid":"GPU-test", "vram_free_mb":free}], managed_pids=set())
        assert plan["valid"] is valid


@pytest.mark.parametrize('mapless', [False, True])
def test_manual_descendant_is_checked_for_each_tensor(mapless):
    m = model('cuda:0')
    if mapless:
        del m.hf_device_map
    w = worker(m, requested={'': 'cuda:0', 'layer': 'cuda:1'})
    w['_placement_config']['logical_max_memory_mb']['cuda:1'] = 8
    with pytest.raises(RuntimeError, match='explicit module'):
        w['_load_model']()


def test_equivalent_collapsed_manual_map_and_large_uniform_mapless_model():
    w = worker(model('cuda:0'), requested={'layer': 'cuda:0'})
    w['_load_model']()
    assert w['_loaded'] is True
    tensors = [(f'layer{i}.weight', fake_tensor('cuda:0', 1)) for i in range(4097)]
    m = model('cuda:0', parameters=tensors)
    del m.hf_device_map
    w = worker(m, gpu_mb=1)
    w['_load_model']()
    assert w['_loaded_placement']['assignment_count'] == 1
    assert w['_loaded_placement']['weight_bytes_by_device']['cuda:0'] == 8194


@pytest.mark.parametrize('defect', ['missing', 'wrong_device', 'wrong_size', 'lazy_disk'])
def test_cpu_placeholder_requires_matching_in_memory_backing(defect):
    m = model('cpu', resident='meta')
    if defect == 'missing':
        del m._hf_hook
    elif defect == 'wrong_device':
        m._hf_hook.weights_map['layer.weight'].device = 'cuda:7'
    elif defect == 'wrong_size':
        m._hf_hook.weights_map['layer.weight'] = fake_tensor('cpu', 1024**2)
    else:
        class Lazy:
            def __getitem__(self, key):
                pytest.fail('Placement check must never materialize lazy disk backing')
        m._hf_hook.weights_map = Lazy()
    w = worker(m, cpu_mb=1)
    with pytest.raises(RuntimeError, match='backing'):
        w['_load_model']()
    assert w['_loaded'] is False


@pytest.mark.parametrize('defect', ['over_budget', 'wrong_device', 'nested_cpu', 'unknown'])
def test_quantized_weight_persistent_state_is_not_omitted(defect):
    weight = fake_tensor('cuda:0', 1040000, element_size=1)
    QuantState = type('QuantState', (), {'__module__': 'bitsandbytes.functional'})
    state = QuantState()
    state.absmax = fake_tensor('cuda:0', 32500, element_size=4)
    state.code = fake_tensor('cuda:0', 16, element_size=4)
    state.offset = None
    state.state2 = None
    weight.quant_state = state
    if defect == 'wrong_device':
        state.code.device = 'cuda:7'
    elif defect == 'nested_cpu':
        state.state2 = QuantState()
        state.state2.absmax = fake_tensor('cpu', 16)
    elif defect == 'unknown':
        state.new_scales = fake_tensor('cuda:0', 4)
    w = worker(model('cuda:0', parameters=[('layer.weight', weight)]),
               gpu_mb=1 if defect == 'over_budget' else 8)
    with pytest.raises(RuntimeError):
        w['_load_model']()
    assert w['_loaded'] is False


def test_persistent_state_counts_unique_storage_but_still_checks_alias_placement():
    weight = fake_tensor('cuda:0', 10)
    alias = fake_tensor('cuda:0', 10)
    for tensor in (weight, alias):
        tensor.untyped_storage = lambda: SimpleNamespace(nbytes=lambda: 40, data_ptr=lambda: 123)
    w = worker(model('cuda:0', parameters=[('layer.weight', weight), ('other.weight', alias)]))
    w['_load_model']()
    assert w['_loaded_placement']['weight_bytes_by_device'] == {'cuda:0': 40}
    w = worker(model('cuda:0', parameters=[('layer.weight', weight), ('other.weight', alias)]),
               requested={'layer': 'cuda:0', 'other': 'cpu'}, cpu_mb=1)
    with pytest.raises(RuntimeError, match='explicit module'):
        w['_load_model']()
