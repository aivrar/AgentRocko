"""Only a real direct-CUDA plan omits a second complete CPU tensor copy."""
import ast
import json
from pathlib import Path

import pytest

from agent_rocko.omni_cold_memory import standalone_cold_memory_estimate
from agent_rocko.omni_placement import analyze_omni_placement
from agent_rocko.omni_private_worker import OmniWorkerLaunchConfiguration
from tests.foundation.test_omni_cold_memory import model_root, prepared, configuration, GIB


def estimate(root, direct, minimum=2048):
    return standalone_cold_memory_estimate(root, precision='bf16', device='cuda:0',
        minimum_cpu_memory_mb=minimum, direct_gpu=direct)


def test_direct_load_keeps_checkpoint_pages_workspace_and_explicit_floor(tmp_path, monkeypatch):
    root = model_root(tmp_path, monkeypatch)
    config = root / 'config.json'
    config.write_text(json.dumps({'model_type': 'llama', 'torch_dtype': 'float32'}))
    direct, offload = estimate(root, True), estimate(root, False)
    assert direct['direct_gpu'] is True
    assert direct['checkpoint_bytes'] == 26 * GIB
    assert direct['host_tensor_bytes_estimate'] == 0
    assert offload['host_tensor_bytes_estimate'] == direct['selected_dtype_bytes_estimate']
    assert direct['cpu_memory_mb'] * 1024**2 >= 26 * GIB + direct['workspace_bytes_estimate']
    assert direct['cpu_memory_mb'] < offload['cpu_memory_mb']
    assert estimate(root, True, minimum=60000)['cpu_memory_mb'] >= 26 * 1024 + 60000
    config.write_text(json.dumps({'model_type': 'llama', 'torch_dtype': 'float64'}))
    assert estimate(root, True)['cpu_memory_mb'] == direct['cpu_memory_mb'], 'declared dtype cannot grant a discount'


@pytest.mark.parametrize('extra', [{'quantization_config': {'bits': 4}}, {'auto_map': {'AutoModel': 'remote.Model'}},
                                 {'model_type': 'unknown'}])
def test_unqualified_loader_paths_retain_complete_host_tensor_estimate(tmp_path, monkeypatch, extra):
    root = model_root(tmp_path, monkeypatch)
    (root / 'config.json').write_text(json.dumps({'model_type': 'llama', **extra}))
    assert estimate(root, True) == estimate(root, False)


@pytest.mark.parametrize('mode,allow_cpu', [('single', False), ('auto', False), ('auto', True)])
def test_manager_decision_matches_native_hf_placement_and_keeps_lease(tmp_path, mode, allow_cpu):
    manager, root, manifest, broker = prepared(tmp_path)
    encoded = json.dumps({'model_type': 'llama'}).encode()
    (root / 'config.json').write_bytes(encoded)
    manifest['files'][0]['size_bytes'] = len(encoded)
    (root.parent / 'pack-manifest.json').write_text(json.dumps(manifest))
    base = configuration()
    plan = analyze_omni_placement(model='anygpt', variant='chat', placement_family=base.placement_plan['placement_family'],
        estimated_vram_mb=14000, legacy_device=None,
        placement={'mode': mode, 'primary_device': 'GPU-test', 'allow_cpu': allow_cpu, 'cpu_memory_mb': 4096},
        devices=[{'id': 'cuda:0', 'uuid': 'GPU-test', 'vram_free_mb': 24000}], available_worker_memory_mb=64000)
    config = OmniWorkerLaunchConfiguration(instance_id='direct', engine_id='anygpt', variant_id='chat',
        port=base.port, placement_plan=plan, precision='bf16')
    worker = manager._supervisor(config)
    assert worker._cold_memory_estimate['direct_gpu'] == (mode == 'single' and not allow_cpu)
    assert config.cpu_memory_mb == max(2048, plan['cpu_memory_mb'])
    native = Path(__file__).resolve().parents[2] / 'engines/omni/server/omni_worker.py'
    tree = ast.parse(native.read_bytes())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_hf_load_kwargs')
    namespace = {'_placement_config': plan, '_worker_offload_dir': lambda: tmp_path / 'offload'}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(native), 'exec'), namespace)
    kwargs = namespace['_hf_load_kwargs']('bf16', config.worker_device)
    if worker._cold_memory_estimate['direct_gpu']:
        assert kwargs['device_map'] == 'cuda:0' and 'offload_state_dict' not in kwargs
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize("budget", [0, 27999, 28000, 32000])
def test_qwen7_estimate_agrees_with_actual_dynamic_nf4_policy(tmp_path, monkeypatch, budget):
    from tests.foundation.test_omni_private_worker import _manager
    from tests.foundation.test_omni_family_content_preflight import publish
    from tests.foundation.test_omni_loader_placement import _loader
    manager, _, _, _ = _manager(tmp_path)
    root, manifest = publish(manager, 'qwen_omni_7b', 'base')
    encoded = json.dumps({'model_type': 'qwen2_5_omni'}).encode()
    (root / 'config.json').write_bytes(encoded)
    manifest['files'][0]['size_bytes'] = len(encoded)
    (root.parent / 'pack-manifest.json').write_text(json.dumps(manifest))
    plan = analyze_omni_placement(model='qwen_omni_7b', variant='base', placement_family='standalone_sharding',
        estimated_vram_mb=18000, legacy_device=None,
        placement={'mode': 'single', 'primary_device': 'GPU-test', 'allow_cpu': False, 'reserve_mb': 0},
        devices=[{'id': 'cuda:0', 'uuid': 'GPU-test', 'vram_free_mb': max(budget, 24000)}],
        available_worker_memory_mb=64000)
    # Empty budgets use the native live-VRAM fallback; planning cannot claim nonquantized.
    plan['logical_max_memory_mb'] = {'cuda:0': budget} if budget else {}
    config = OmniWorkerLaunchConfiguration(instance_id='nf4-scope', engine_id='qwen_omni_7b', variant_id='base',
        port=configuration().port, placement_plan=plan, precision='bf16')
    worker = manager._supervisor(config)
    native, calls = _loader(monkeypatch, root, plan)
    native['_load_qwen_omni']('cuda:0', '7b')
    quantized = 'quantization_config' in calls[0][1]
    assert quantized == (budget < 28000)
    assert worker._cold_memory_estimate['direct_gpu'] == (not quantized)
    assert bool(worker._cold_memory_estimate['host_tensor_bytes_estimate']) == quantized
