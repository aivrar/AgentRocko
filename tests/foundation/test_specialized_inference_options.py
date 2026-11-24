"""Specialized options must stay within their format and resource boundaries."""
from dataclasses import replace
import importlib.util
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_contracts import (
    ExllamaV3EngineOptions, HuggingFaceFileBinding, InferenceModelContractError,
    InferenceModelLaunchConfiguration, NinferEngineOptions, VllmEngineOptions,
    compile_inference_engine_launch,
)
from agent_rocko.inference_model_resolution import InferenceModelResolver, InferenceModelUnavailable
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_inference_model_contracts import _vllm_config, _model, _runtime, _cache
from .test_inference_model_resolution import _snapshot


def specialized(kind):
    base = _vllm_config()
    options = {'exllamav3': ExllamaV3EngineOptions(), 'ninfer': NinferEngineOptions(),
               'hyperqwen': VllmEngineOptions(dtype='bfloat16', kv_cache_dtype='bfloat16',
                   tool_parser='qwen3_coder', reasoning_parser='qwen3', enforce_eager=True,
                   prefix_caching=True)}[kind]
    return replace(base, preset_ref='local.' + ('ninfer-3090' if kind == 'ninfer' else kind),
        engine='vllm' if kind == 'hyperqwen' else kind, runtime_build=kind,
        capacity=2, context_tokens=16384, engine_options=options,
        resource_request=replace(base.resource_request, ram_bytes=32*1024**3),
        model_binding=HuggingFaceFileBinding('Test/Model', '1'*40, 'model.ninfer', '3'*64)
            if kind == 'ninfer' else base.model_binding)


@pytest.mark.parametrize('kind', ['exllamav3', 'ninfer', 'hyperqwen'])
def test_specialized_profile_compiles_and_roundtrips(tmp_path, kind):
    config = specialized(kind)
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict()) == config
    runtime = _runtime(tmp_path, engine=config.engine, build=kind, component_id=config.required_component_id)
    model = _model(tmp_path, config)
    if kind == 'ninfer':
        binding=replace(config.model_binding,sha256='7f2a0086a071ee932c66106e1552d118a85cfec8ddef13c67a54cd64abb39706')
        config=replace(config,model_binding=binding,resource_request=replace(config.resource_request,
            vram_bytes_by_device={config.gpu_uuids[0]:20*1024**3}))
        model=replace(model,binding=binding,content_identity_sha256=binding.sha256)
    launch = compile_inference_engine_launch(config, runtime, model, cache_root=_cache(tmp_path, config.engine))
    argv = list(launch.argv)
    assert launch.environment['CUDA_VISIBLE_DEVICES'] == config.gpu_uuids[0]
    if kind == 'exllamav3':
        assert argv[argv.index('--cache-dtype')+1] == 'Q8'
        assert int(argv[argv.index('--vram-budget-mib')+1]) * 1024**2 <= next(iter(config.resource_request.vram_bytes_by_device.values()))
    elif kind == 'ninfer':
        assert argv[argv.index('--kv-capacity')+1] == '32768'
        assert argv[argv.index('--max-context')+1] == '16384'
        # Reserve the requested completion before admitting; cache pressure must
        # not silently truncate a valid active tool call below its token cap.
        assert argv[argv.index('--output-reservation-tokens')+1] == '0'
        assert argv[-1] == '--greedy'
    else:
        assert '--enforce-eager' in argv and '--source-identity' in argv
        assert launch.environment['VLLM_PLUGINS'] == ''


@pytest.mark.parametrize('kind', ['exllamav3', 'ninfer', 'hyperqwen'])
def test_specialized_profiles_refuse_multiple_gpu_reservations(kind):
    config = specialized(kind); second='GPU-bbbbbbbb-cccc-dddd-eeee-ffffffffffff'
    with pytest.raises(InferenceModelContractError, match='one selected GPU'):
        replace(config, gpu_uuids=(*config.gpu_uuids, second), resource_request=replace(config.resource_request,
            vram_bytes_by_device={**config.resource_request.vram_bytes_by_device, second:1024**3}))


def test_ninfer_requires_prepared_format_and_real_context():
    config = specialized('ninfer')
    with pytest.raises(InferenceModelContractError):
        replace(config, model_binding=_vllm_config().model_binding)
    with pytest.raises(InferenceModelContractError, match='2048'):
        replace(config, context_tokens=512)
    with pytest.raises(InferenceModelContractError):
        NinferEngineOptions(greedy=False)


def test_hyper_preparation_requires_working_memory(tmp_path):
    config = specialized('hyperqwen')
    config = replace(config, resource_request=replace(config.resource_request, ram_bytes=8*1024**3))
    with pytest.raises(InferenceModelContractError, match='preparation requires reserved RAM'):
        compile_inference_engine_launch(config,
            _runtime(tmp_path, engine='vllm', build='hyperqwen', component_id=config.required_component_id),
            _model(tmp_path, config), cache_root=_cache(tmp_path, 'vllm'))


@pytest.mark.parametrize('change', ['small_gpu','large_context','large_capacity','large_prefill','wrong_model','small_ram'])
def test_ninfer_refuses_unqualified_memory_envelopes_before_spawn(tmp_path,change):
    from agent_rocko.inference_model_contracts import validate_inference_memory_request
    config=specialized('ninfer');model=_model(tmp_path,config)
    binding=replace(config.model_binding,sha256='7f2a0086a071ee932c66106e1552d118a85cfec8ddef13c67a54cd64abb39706')
    config=replace(config,model_binding=binding,resource_request=replace(config.resource_request,
        vram_bytes_by_device={config.gpu_uuids[0]:20*1024**3}))
    model=replace(model,binding=binding,content_identity_sha256=binding.sha256)
    validate_inference_memory_request(config,model)
    if change=='small_gpu':config=replace(config,resource_request=replace(config.resource_request,vram_bytes_by_device={config.gpu_uuids[0]:1024**3}))
    elif change=='large_context':config=replace(config,context_tokens=32768)
    elif change=='large_capacity':config=replace(config,capacity=3)
    elif change=='large_prefill':config=replace(config,engine_options=NinferEngineOptions(prefill_chunk=512))
    elif change=='small_ram':config=replace(config,resource_request=replace(config.resource_request,ram_bytes=8*1024**3))
    else:
        binding=replace(binding,sha256='4'*64)
        config=replace(config,model_binding=binding);model=replace(model,binding=binding,content_identity_sha256=binding.sha256)
    with pytest.raises(InferenceModelContractError,match='NInfer'):
        validate_inference_memory_request(config,model)


def test_exl_model_format_is_checked_before_launch(tmp_path):
    hub=tmp_path/'hub';snapshot=_snapshot(hub)
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'), huggingface_hub_root=hub)
    config=replace(specialized('exllamav3'),model_binding=_vllm_config().model_binding)
    # Match the helper's Test/Model fixture, not an unregistered absolute path.
    from agent_rocko.inference_model_contracts import HuggingFaceSnapshotBinding
    config=replace(config,model_binding=HuggingFaceSnapshotBinding('Test/Model','1'*40))
    with pytest.raises(InferenceModelUnavailable, match='format'):
        resolver.resolve(config)
    (snapshot/'config.json').write_text(json.dumps({'model_type':'qwen3_5','quantization_config':{'quant_method':'exl3'}}))
    assert resolver.resolve(config).private_path == snapshot.resolve()


@pytest.mark.parametrize('bad', ['method','bits','group','symmetric','activations'])
def test_hyper_refuses_incompatible_quantization_before_preparation(tmp_path,bad):
    import copy
    from agent_rocko.inference_model_contracts import HuggingFaceSnapshotBinding
    hub=tmp_path/'hub';snapshot=_snapshot(hub)
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'),huggingface_hub_root=hub)
    config=replace(specialized('hyperqwen'),model_binding=HuggingFaceSnapshotBinding('Test/Model','1'*40))
    metadata={'model_type':'qwen3_5','quantization_config':{'quant_method':'compressed-tensors',
        'config_groups':{'main':{'weights':{'num_bits':4,'type':'int','group_size':128,'symmetric':True},'input_activations':None}}}}
    (snapshot/'config.json').write_text(json.dumps(metadata))
    assert resolver.resolve(config).private_path==snapshot.resolve()
    broken=copy.deepcopy(metadata);quant=broken['quantization_config'];group=quant['config_groups']['main']
    if bad=='method':quant['quant_method']='gptq'
    elif bad=='bits':group['weights']['num_bits']=8
    elif bad=='group':group['weights']['group_size']=64
    elif bad=='symmetric':group['weights']['symmetric']=False
    else:group['input_activations']={'num_bits':8}
    (snapshot/'config.json').write_text(json.dumps(broken))
    with pytest.raises(InferenceModelUnavailable,match='format'):
        resolver.resolve(config)


def test_ninfer_file_header_and_content_identity_are_both_checked(tmp_path):
    hub=tmp_path/'hub';snapshot=_snapshot(hub);path=snapshot/'model.ninfer'
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'),huggingface_hub_root=hub)
    path.write_bytes(b'GGUF-not-ninfer')
    config=replace(specialized('ninfer'),model_binding=HuggingFaceFileBinding('Test/Model','1'*40,'model.ninfer',hashlib.sha256(path.read_bytes()).hexdigest()))
    with pytest.raises(InferenceModelUnavailable,match='ninfer identity'):resolver.resolve(config)
    path.write_bytes(b'NINFER\x00\x03fixture')
    config=replace(config,model_binding=replace(config.model_binding,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    assert resolver.resolve(config).private_path==path.resolve()
    path.write_bytes(b'NINFER\x00\x03changed')
    with pytest.raises(InferenceModelUnavailable):resolver.resolve(config)


def test_exl_bridge_alias_and_budget_do_not_change_source(tmp_path):
    bridge_path=Path(__file__).resolve().parents[2]/'packaging/linux/exllamav3-launcher.py'
    spec=importlib.util.spec_from_file_location('exl_bridge_test',bridge_path)
    bridge=importlib.util.module_from_spec(spec);spec.loader.exec_module(bridge)
    model=tmp_path/'snapshot';model.mkdir()
    args=SimpleNamespace(model=str(model),gpu_reserve_mib=2048,vram_budget_mib=12288,
        port=18500,context=16384,capacity=2,chunk_size=512,model_id='user-selected-name')
    config=bridge.configuration(args,total_vram_bytes=24*1024**3)
    assert config['model']['autosplit_reserve']==[12288]
    assert config['model']['dummy_model_names']==['user-selected-name']
    assert config['model']['inline_model_loading'] is False
    assert config['model']['cache_size']==32768
    assert list(model.iterdir())==[]


@pytest.mark.parametrize('kind,healthy', [('exllamav3','healthy'),('ninfer','ok')])
def test_specialized_health_must_pass_before_advertised_model_is_accepted(monkeypatch,kind,healthy):
    from agent_rocko.inference_model_worker import InferencePrivateClient, InferenceModelWorkerProtocolError
    client=InferencePrivateClient(port=18501,served_model_id='alias',specialized_health=kind)
    health={'status':'loading'};calls=[]
    def get(path,**kwargs):
        calls.append(path)
        return health if path=='/health' else {'data':[{'id':'alias'}]}
    monkeypatch.setattr(client,'_get_json',get)
    with pytest.raises(InferenceModelWorkerProtocolError,match='healthy model startup'):
        client.models()
    assert calls==['/health']
    health.update(status=healthy,issues=[])
    assert client.models()['model_ids']==('alias',)
    health['issues']=['load failed']
    with pytest.raises(InferenceModelWorkerProtocolError):client.models()
