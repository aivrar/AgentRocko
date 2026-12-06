"""Cold kernel compilation can use an explicit bounded engine watchdog."""
import pytest

from agent_rocko.inference_model_contracts import InferenceModelContractError, SglangEngineOptions, compile_inference_engine_launch
from .test_sglang_inference_contracts import _sglang_config
from .test_inference_model_contracts import _cache, _model, _runtime


def test_optional_watchdog_preserves_existing_configuration_identity(tmp_path):
    # Exercise a literal old shape as well as today's default serializer.
    old={'dtype':'bfloat16','quantization':None,'kv_cache_dtype':'auto','tool_parser':None,
        'reasoning_parser':None,'attention_backend':None,'linear_attention_backend':None,
        'prefix_caching':True,'enforce_eager':False,'gpu_memory_utilization_basis_points':8000,
        'chunked_prefill_size':2048,'max_total_tokens':None}
    assert SglangEngineOptions.from_dict(old).as_dict()==old
    assert SglangEngineOptions().as_dict()==old
    configured={**old,'watchdog_timeout_seconds':900}
    assert SglangEngineOptions.from_dict(configured).as_dict()==configured
    config=_sglang_config(options=SglangEngineOptions.from_dict(configured))
    runtime=_runtime(tmp_path,engine='sglang',build='sglang',component_id='inference.sglang')
    launch=compile_inference_engine_launch(config,runtime,_model(tmp_path,config),cache_root=_cache(tmp_path,'sglang'))
    assert launch.argv[launch.argv.index('--watchdog-timeout')+1]=='900'
    assert launch.environment['SGLANG_ENABLE_HEALTH_ENDPOINT_GENERATION']=='0'
    assert launch.environment['SGLANG_WARMUP_TIMEOUT']=='900'
    default_config=_sglang_config()
    default_launch=compile_inference_engine_launch(default_config,runtime,_model(tmp_path / 'default',default_config),cache_root=_cache(tmp_path,'sglang-default'))
    assert 'SGLANG_WARMUP_TIMEOUT' not in default_launch.environment


@pytest.mark.parametrize('value', [0, -1, 29, 1801, True, '900', 900.5])
def test_watchdog_cannot_be_disabled_or_unbounded(value):
    with pytest.raises(InferenceModelContractError):
        SglangEngineOptions(watchdog_timeout_seconds=value)


def test_skip_server_warmup_for_cold_ampere_jit_preserves_default_identity(tmp_path):
    default_options = SglangEngineOptions()
    assert 'skip_server_warmup' not in default_options.as_dict()
    cold_jit = SglangEngineOptions(watchdog_timeout_seconds=1800, skip_server_warmup=True)
    assert SglangEngineOptions.from_dict(cold_jit.as_dict()) == cold_jit
    config = _sglang_config(options=cold_jit)
    runtime = _runtime(tmp_path, engine='sglang', build='sglang', component_id='inference.sglang')
    launch = compile_inference_engine_launch(config, runtime, _model(tmp_path, config), cache_root=_cache(tmp_path, 'sglang'))
    assert '--skip-server-warmup' in launch.argv
    assert launch.argv[launch.argv.index('--watchdog-timeout') + 1] == '1800'
    assert launch.environment['SGLANG_WARMUP_TIMEOUT'] == '1800'

