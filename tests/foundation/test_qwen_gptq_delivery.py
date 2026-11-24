"""The normal worker and delivery plan must select the qualified backend."""
import ast
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.omni_private_worker import OmniPrivateWorkerSupervisor
from agent_rocko.omni_engine_catalog import load_omni_engine_catalog
from agent_rocko.shared_dependency_graph import SharedPythonGraph
from agent_rocko.component_packs import load_component_pack_locks

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('engine,variant,disabled', [
    ('qwen_omni_7b','gptq-int4','1'), ('qwen_omni_7b','base','0'),
    ('qwen_omni_7b','awq','0'), ('qwen_omni_3b','base','0'),
])
def test_selected_worker_pins_eager_loading_before_import(tmp_path, monkeypatch, engine, variant, disabled):
    monkeypatch.setenv('TORCH_COMPILE_DISABLE','0')
    monkeypatch.setenv('HF_DEACTIVATE_ASYNC_LOAD','0')
    worker = SimpleNamespace(configuration=SimpleNamespace(engine_id=engine,variant_id=variant,
        gpu_uuids=('GPU-selected',),placement_plan={},trust_remote_code=False),
        _token='test',worker_id='omni-worker-test',state_root=tmp_path,cache_root=tmp_path,worker_run_root=tmp_path,run_root=tmp_path)
    environment = OmniPrivateWorkerSupervisor._environment(worker)
    assert environment['TORCH_COMPILE_DISABLE'] == disabled
    assert environment['HF_DEACTIVATE_ASYNC_LOAD'] == disabled
    assert os.environ['TORCH_COMPILE_DISABLE'] == '0'
    assert environment['CUDA_VISIBLE_DEVICES'] == 'GPU-selected'
    assert environment['AR_OMNI_WORKER_ID'] == 'omni-worker-test'  # red1: the worker's own ID reaches its process.


def test_checkpoint_auto_backend_cannot_select_an_unqualified_kernel(tmp_path):
    source = ROOT/'engines/omni/server/omni_worker.py'
    tree = ast.parse(source.read_bytes())
    function = next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_qwen_gptq_options')
    namespace={'Path':Path,'json':json}
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),namespace)
    original={'quantization_config':{'quant_method':'gptq','bits':4,'group_size':128,'backend':'auto'}}
    (tmp_path/'config.json').write_text(json.dumps(original))
    options=namespace['_qwen_gptq_options'](tmp_path,'qwen-omni-7b-gptq-int4')
    assert options['backend']=='torch'
    assert options['block_name_to_quantize']=='thinker.model.layers'
    assert options['bits']==4 and options['group_size']==128
    assert json.loads((tmp_path/'config.json').read_bytes())==original


def test_default_qwen_pack_and_dependency_plan_are_exact_and_self_contained():
    graph=SharedPythonGraph()
    plan=graph.plan(['python.qwen-gptq-runtime'])
    assert plan['execution_ready']
    assert len(graph.verified_wheel_paths(plan))==7
    pack=load_component_pack_locks()['omni.qwen-omni-7b']
    engine=load_omni_engine_catalog().require('qwen_omni_7b')
    assert engine.variant(None).variant_id=='gptq-int4'
    model_files=[r for r in pack['files'] if r['role']=='model']
    assert len(model_files)==5  # Four checkpoint shards and the included speaker dictionary.
    assert all(r['relative_path'].startswith('qwen-omni-7b-gptq-int4/') for r in model_files)
    assert not any(r.startswith(('autopep8==', 'maturin==')) for r in plan['requirements'])
