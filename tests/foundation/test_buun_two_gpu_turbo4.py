"""Exact two-device fixed TurboQuant qualification does not authorize other cache paths."""
from dataclasses import replace
import pytest
from agent_rocko import inference_model_resolution as resolution
from agent_rocko.inference_model_contracts import InferenceModelContractError, LlamaCppEngineOptions, compile_inference_engine_launch
from agent_rocko.qualified_native_component import resolve_qualified_native_component_lock
from .test_inference_model_contracts import GPU_0, GPU_1, _llama_config, _runtime, _model, _cache
from .test_native_fork_option_support import setup_runtime


def configuration(**options):
    return _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun", gpu_uuids=(GPU_1,GPU_0),
        options=LlamaCppEngineOptions(**{'kv_cache_dtype':'turbo4','tensor_split':(3,1),'split_mode':'layer',**options}))


def test_two_gpu_fixed_turbo4_compiles_exact_device_order_and_cache(tmp_path):
    cfg=configuration()
    runtime=_runtime(tmp_path,engine='llama_cpp',build='buun',component_id=cfg.required_component_id)
    launch=compile_inference_engine_launch(cfg,runtime,_model(tmp_path,cfg),cache_root=_cache(tmp_path,'llama_cpp'))
    assert launch.environment['CUDA_VISIBLE_DEVICES']==f'{GPU_1},{GPU_0}'
    for key,value in (('--cache-type-k','turbo4'),('--cache-type-v','turbo4'),('--split-mode','layer'),('--tensor-split','3,1')):
        assert launch.argv[launch.argv.index(key)+1]==value


@pytest.mark.parametrize('options',[
    {'split_mode':'row'}, {'kv_cache_dtype':'turbo3'}, {'kv_cache_dtype_v':'turbo3_tcq'},
    {'kv_cache_dtype':'q8_0','kv_cache_dtype_v':'turbo4'}, {'gpu_layers':0},
])
def test_other_quantized_multi_gpu_paths_stay_refused(options):
    with pytest.raises(InferenceModelContractError,match='one selected GPU'):
        configuration(**options)


def test_exact_buun_lock_is_the_qualified_multi_gpu_runtime():
    lock=resolve_qualified_native_component_lock('config/product/component-locks/inference.llama-cpp.buun-linux-x86_64.json')[1]
    assert lock.lock_sha256 in resolution.BUUN_TWO_GPU_TURBO4_LOCKS


def test_runtime_gate_checks_installed_lock_not_only_current_offer(tmp_path,monkeypatch):
    resolver,_,root=setup_runtime(tmp_path,monkeypatch,None)
    selected=resolution.resolve_qualified_native_component_lock('unused')[1]
    cfg=configuration()
    with pytest.raises(resolution.InferenceRuntimeUnavailable,match='two-GPU TurboQuant'):
        resolver.resolve(cfg)
    # Qualify only this synthetic exact tree for the positive fixture.
    monkeypatch.setattr(resolution,'BUUN_TWO_GPU_TURBO4_LOCKS',frozenset({selected.lock_sha256}))
    assert resolver.resolve(cfg).runtime_build=='buun'
    # Same version/ref but different payload metadata is not interchangeable.
    changed=replace(selected,artifact_sha256='0'*64)
    # The resolver keeps the lock source it was built with, so the changed lock is given to it, not the module.
    monkeypatch.setattr(resolver,'native_lock_resolver',lambda source:(tmp_path/'lock',changed))
    with pytest.raises(resolution.InferenceRuntimeUnavailable,match='two-GPU TurboQuant'):
        resolver.resolve(cfg)
