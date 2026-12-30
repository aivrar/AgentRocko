"""Passing profiles compile to the measured controls, with old requests stable."""
from dataclasses import replace

import pytest

from agent_rocko.inference_model_contracts import (
    InferenceModelContractError,
    InferenceModelLaunchConfiguration,
    LlamaCppEngineOptions,
    compile_inference_engine_launch,
)
from .test_inference_model_contracts import GPU_0, _llama_config, _runtime, _model


@pytest.mark.parametrize('preset,build,extra,expected', [
    ('local.llamampere', 'llamampere', dict(kv_cache_dtype='sjkvarn4', kv_tail_tokens=1024), ['--sjkvarn-tail', '1024', '--sjkvarn-tail-max', '1024']),
    ('local.beellama', 'beellama', dict(kv_cache_dtype='kvarn5', kv_cache_dtype_v='kvarn4', kv_tail_tokens=1024), ['--kv-tail-tokens', '1024']),
    ('local.ik-llama', 'ik', {}, ['--n-gpu-layers', '999']),
    ('local.llama-cpp-expert-cache', 'expert-cache', dict(cpu_expert_cache=8), ['--cpu-moe', '--moe-expert-cache', '8', '--moe-expert-cache-inserts', '4']),
    ('local.llama-cpp-stock-next', 'stock', dict(speculation='mtp'), ['--spec-type', 'draft-mtp', '--spec-draft-n-max', '3']),
    ('local.llama-cpp-stock-next', 'stock', dict(speculation='prompt_lookup'), ['--spec-type', 'ngram-simple', '--spec-ngram-simple-size-n', '8']),
])
def test_profile_compiles_measured_flags(tmp_path, preset, build, extra, expected):
    config = _llama_config(preset_ref=preset, runtime_build=build, gpu_uuids=(GPU_0,),
        options=LlamaCppEngineOptions(tool_template=True, threads=2, **extra))
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict()) == config
    runtime = _runtime(tmp_path, engine='llama_cpp', build=build, component_id=config.required_component_id)
    model = _model(tmp_path, config)
    cache = tmp_path/'cache'; (cache/'inference/llama_cpp').mkdir(parents=True)
    launch = compile_inference_engine_launch(config, runtime, model, cache_root=cache)
    argv = list(launch.argv)
    assert argv[argv.index(expected[0]):argv.index(expected[0])+len(expected)] == expected
    if build == 'ik':
        assert '-fit' not in argv and '--no-cache-idle-slots' not in argv
        assert '--log-disable' in argv
        assert launch.cwd == (cache / 'inference/llama_cpp').resolve()
        assert launch.cwd != runtime.working_directory
    if build == 'llamampere':
        assert argv[argv.index('--spec-type')+1] == 'none'
        assert '--no-cache-disk' in argv


@pytest.mark.parametrize('options', [
    dict(speculation='mtp'), dict(cpu_expert_cache=8),
    dict(kv_cache_dtype='sjkvarn4', kv_tail_tokens=1024),
    dict(kv_cache_dtype='kvarn5', kv_tail_tokens=1024),
    dict(kv_tail_tokens=1024),
])
def test_new_controls_do_not_change_old_stock(options):
    with pytest.raises(InferenceModelContractError):
        _llama_config(options=LlamaCppEngineOptions(gpu_layers=0, **options))


@pytest.mark.parametrize('value', [0, True, '1024; echo wrong', 129, 131073])
def test_tail_refuses_invalid_or_command_text(value):
    with pytest.raises(InferenceModelContractError):
        LlamaCppEngineOptions(kv_cache_dtype='sjkvarn4', kv_tail_tokens=value)


def test_tail_requires_room_and_new_profiles_require_gpu():
    config = _llama_config(preset_ref='local.llamampere', runtime_build='llamampere',
        gpu_uuids=(GPU_0,), options=LlamaCppEngineOptions(kv_cache_dtype='sjkvarn4', kv_tail_tokens=1024))
    with pytest.raises(InferenceModelContractError, match='smaller than each slot'):
        replace(config, context_tokens=4096)
    with pytest.raises(InferenceModelContractError, match='one GPU'):
        _llama_config(preset_ref='local.ik-llama', runtime_build='ik', options=LlamaCppEngineOptions(gpu_layers=0))


def test_old_option_serialization_has_no_new_fields():
    options = LlamaCppEngineOptions(gpu_layers=0)
    assert not {'kv_tail_tokens', 'speculation', 'cpu_expert_cache'} & options.as_dict().keys()
    assert LlamaCppEngineOptions.from_dict(options.as_dict()) == options
