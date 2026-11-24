"""The exact delivered GPTQ path can use the proven direct-CUDA cold estimate."""
import json
import importlib.metadata
import pytest
from agent_rocko.omni_placement import analyze_omni_placement
from agent_rocko.omni_private_worker import OmniWorkerLaunchConfiguration
from tests.foundation.test_omni_private_worker import _manager, _free_managed_port
from tests.foundation.test_omni_family_content_preflight import publish

VERSIONS = {'gptqmodel':'4.2.5+agentrocko.1','optimum':'2.0.0+agentrocko.1',
            'torch':'2.13.0','transformers':'5.15.1','accelerate':'1.14.0'}

@pytest.mark.parametrize('case,expected', [('qualified', True), ('bf16',False), ('fp32',False),
    ('offload',False),('auto',False),('remote',False),('unknown_backend',False),
    ('wrong_bits',False),('wrong_format',False),('missing_dependency',False),('binary_checkpoint',False),
    ('unknown_publication',False)])
def test_qwen_gptq_direct_cold_scope(tmp_path,monkeypatch,case,expected):
    # This file isolates estimate/config/version scope; publication identity has
    # its own real metadata tests. The unqualified integration case is unmocked.
    if case != 'unknown_publication':
        import agent_rocko.omni_private_worker as worker_module
        monkeypatch.setattr(worker_module, "qwen_gptq_publication_qualified",
                            lambda **kwargs: True, raising=False)
    manager,_,_,broker=_manager(tmp_path)
    root,manifest=publish(manager,'qwen_omni_7b','gptq-int4')
    configuration={'model_type':'qwen2_5_omni','quantization_config':
        {'quant_method':'gptq','bits':4,'group_size':128,'desc_act':True,'sym':True,'checkpoint_format':'gptq'}}
    if case=='remote':
        configuration['auto_map']={'AutoModel':'remote.Model'}
    if case=='wrong_bits':
        configuration['quantization_config']['bits']=8
    if case=='wrong_format':
        configuration['quantization_config']['checkpoint_format']='gptq_v2'
    raw=json.dumps(configuration).encode()
    (root/'config.json').write_bytes(raw)
    manifest['files'][0]['size_bytes']=len(raw)
    if case=='binary_checkpoint':
        (root/'model.safetensors').rename(root/'pytorch_model.bin')
        manifest['files'][1]['relative_path']=manifest['files'][1]['relative_path'].replace('model.safetensors','pytorch_model.bin')
    (root.parent/'pack-manifest.json').write_text(json.dumps(manifest))
    def version(name):
        if case=='missing_dependency':
            raise importlib.metadata.PackageNotFoundError(name)
        return '4.2.5' if case=='unknown_backend' and name=='gptqmodel' else VERSIONS[name]
    monkeypatch.setattr(importlib.metadata,'version',version)
    plan=analyze_omni_placement(model='qwen_omni_7b',variant='gptq-int4',placement_family='standalone_sharding',
        estimated_vram_mb=10240,legacy_device=None,
        placement={'mode':'auto' if case in {'auto','offload'} else 'single','primary_device':'GPU-test',
                   'allow_cpu':case=='offload','cpu_memory_mb':4096,'reserve_mb':6144},
        devices=[{'id':'cuda:0','uuid':'GPU-test','vram_free_mb':24000}],available_worker_memory_mb=64000)
    config=OmniWorkerLaunchConfiguration(instance_id='gptq-scope',engine_id='qwen_omni_7b',variant_id='gptq-int4',
        port=_free_managed_port(),placement_plan=plan,precision=case if case in {'bf16','fp32'} else 'fp16')
    worker=manager._supervisor(config)
    estimate=worker._cold_memory_estimate
    assert estimate['direct_gpu'] is expected
    assert (estimate['host_tensor_bytes_estimate']==0) is expected
    assert estimate['cpu_memory_mb']*1024**2 >= estimate['checkpoint_bytes']+max(4096*1024**2,estimate['workspace_bytes_estimate'])
    assert config.cpu_memory_mb==4096
    assert broker.snapshot()['active_count']==0
