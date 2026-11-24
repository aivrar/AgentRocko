from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import hashlib
import threading

import pytest

from agent_rocko import verification_read_cache as cache
from agent_rocko import inference_model_resolution as models
from agent_rocko import isolated_python_runtime as runtimes
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.inference_model_contracts import compile_inference_engine_launch, LlamaCppEngineOptions
from agent_rocko.resource_planning_advice import reservation_accounting, inference_resource_advice
from agent_rocko.product_resource_policy import ProductHostCapacity, build_default_product_resource_configuration
from .test_global_resource_broker import _budget, _request, _vector
from .test_inference_model_contracts import _llama_config, _vllm_config, _runtime, _model, _cache


def test_accounting_uses_partition_reservations_not_total_use_twice(tmp_path):
    broker=GlobalResourceBroker(tmp_path/'broker.sqlite',_budget())
    assert broker.admit(_request('chat', admission_class='interactive', resources=_vector(cpu=100,ram=1000)),now_ns=100).admitted
    assert broker.admit(_request('load',resources=_vector(cpu=300,ram=4000)),now_ns=100).admitted
    before=broker.snapshot()
    rows={row['resource']:row for row in reservation_accounting(broker)['dimensions']}
    assert rows['ram_bytes']['batch_limit']==7000
    assert rows['ram_bytes']['all_reserved']==5000
    assert rows['ram_bytes']['batch_remaining']==3000  # not 2000: chat has its own pool
    assert rows['cpu_millicores']['batch_remaining']==400
    assert broker.snapshot()==before


@pytest.mark.parametrize('cpu,ram',[(1000,2),(8000,16),(128000,1024)])
def test_small_and_large_defaults_have_explicit_nonnegative_partitions(tmp_path,cpu,ram):
    configuration=build_default_product_resource_configuration(ProductHostCapacity(cpu,ram*1024**3,256))
    broker=GlobalResourceBroker(tmp_path/'broker.sqlite',configuration.budget)
    for row in reservation_accounting(broker)['dimensions']:
        assert row['batch_remaining']>0
        assert row['batch_remaining']+row['interactive_reserve']+row['recovery_reserve']==row['configured_total']


@pytest.mark.parametrize('threads,cpu,expected',[(None,500,1),(None,2000,2),(None,64000,64),(None,128000,128),(3,2000,3)])
def test_generation_and_prefill_threads_follow_cpu_budget_or_explicit_choice(tmp_path,threads,cpu,expected):
    cfg=_llama_config(options=LlamaCppEngineOptions(threads=threads,gpu_layers=0))
    cfg=replace(cfg,resource_request=replace(cfg.resource_request,cpu_millicores=cpu))
    runtime=_runtime(tmp_path,engine=cfg.engine,build=cfg.runtime_build,component_id=cfg.required_component_id)
    model=_model(tmp_path,cfg)
    launch=compile_inference_engine_launch(cfg,runtime,model,cache_root=_cache(tmp_path,cfg.engine))
    for flag in ('--threads','--threads-batch'):
        assert launch.argv[launch.argv.index(flag)+1]==str(expected)
    assert launch.environment['OMP_NUM_THREADS']==str(max(1,cpu//1000))
    assert launch.environment['NUMEXPR_NUM_THREADS']==launch.environment['NUMEXPR_MAX_THREADS']==str(min(64,max(1,cpu//1000)))
    advice=inference_resource_advice(cfg,model)
    assert advice['cpu_thread_budget']==expected
    assert advice['memory_peak_estimate'] is None
    assert advice['configured_token_slots']==cfg.request_context_tokens*cfg.capacity


def test_torch_backend_threads_follow_same_reservation(tmp_path):
    cfg=_vllm_config()
    runtime=_runtime(tmp_path,engine=cfg.engine,build=cfg.runtime_build,component_id=cfg.required_component_id)
    launch=compile_inference_engine_launch(cfg,runtime,_model(tmp_path,cfg),cache_root=_cache(tmp_path,cfg.engine))
    for name in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','NUMEXPR_NUM_THREADS',
                 'MAX_JOBS','TORCHINDUCTOR_COMPILE_THREADS'):
        assert launch.environment[name]=='2'


def test_concurrent_verifiers_cannot_both_spend_the_same_spare_memory():
    barrier=threading.Barrier(2)
    block=cache.READ_CACHE_CHUNK_BYTES
    def verify(_):
        with cache.verification_cache_scope(block):
            cache.record_verification_headroom(2*block,block)
            barrier.wait(timeout=5)
            result=cache.retire_verified_file_cache(block)
            barrier.wait(timeout=5)
            return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(verify,[0,1]))==[False,True]
    with cache.verification_cache_scope(block):
        cache.record_verification_headroom(2*block,block)
        assert not cache.retire_verified_file_cache(block)  # ownership released


def test_failed_verification_releases_retention_owner(tmp_path):
    with pytest.raises(models.InferenceModelResolutionError):
        with cache.verification_cache_scope(1):
            cache.record_verification_headroom(1024,1)
            models._hash_file(tmp_path)  # non-regular file fails before reading
    with cache.verification_cache_scope(1):
        cache.record_verification_headroom(16384,1)
        assert not cache.retire_verified_file_cache(1)


def test_retention_uses_remaining_lifetime_of_the_admission_sample(monkeypatch):
    from agent_rocko import host_resource_pressure as pressure
    from .test_host_pressure_admission import heavy_request,sample
    clock=[10.0]
    monkeypatch.setattr(cache.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(pressure,'_REFUSAL_HOLD',None)
    observed=sample();observed['collection_started_monotonic']=7.5
    request=heavy_request()
    guard=pressure.HostResourcePressureGuard(host_observer=lambda:observed)
    with cache.verification_cache_scope(request.requested.ram_bytes):
        assert guard(request) is None
        assert not cache.retire_verified_file_cache(8192)
        clock[0]=10.6  # sample >3s old, even though the grant was 0.6s ago
        assert cache.expire_retained_file_cache(8192)


@pytest.mark.parametrize('reader',['model','runtime'])
def test_slow_hash_retires_consumed_prefix_after_headroom_expires(tmp_path,monkeypatch,reader):
    path=tmp_path/'weights';payload=b'x'*(10*1024**2);path.write_bytes(payload)
    expected=hashlib.sha256(payload).hexdigest()
    real_sha=hashlib.sha256
    clock=[1.0];calls=[]
    monkeypatch.setattr(cache.time,'monotonic',lambda:clock[0])
    class SlowHash:
        def __init__(self):self.digest=real_sha()
        def update(self,chunk):self.digest.update(chunk);clock[0]+=1
        def hexdigest(self):return self.digest.hexdigest()
    monkeypatch.setattr(hashlib,'sha256',SlowHash)
    monkeypatch.setattr(cache.os,'posix_fadvise',lambda *args:calls.append(args),raising=False)
    monkeypatch.setattr(cache.os,'POSIX_FADV_DONTNEED',4,raising=False)
    with cache.verification_cache_scope(1024**2):
        cache.record_verification_headroom(32*1024**2,1024**2)
        digest=models._hash_file(path)[1] if reader=='model' else runtimes._digest_file(path)
        assert digest==expected
        assert calls and calls[0][1:3]==(0,8*1024**2)
        summary=cache.verification_cache_observation()
        assert summary['retained_bytes']==0 and summary['retired_bytes']==len(payload)
    assert path.read_bytes()==payload


@pytest.mark.parametrize('engine,capacity,context,per_request,aggregate', [
    ('llama_cpp', 4, 65536, 16384, 65536),
    ('llama_cpp', 1, 65536, 65536, 65536),
    ('llama_cpp', 3, 65536, 21845, 65535),
    ('vllm', 4, 65536, 65536, 262144),
])
def test_capacity_advice_matches_the_actual_engine_context_contract(
        tmp_path, engine, capacity, context, per_request, aggregate):
    cfg = replace(_llama_config() if engine == 'llama_cpp' else _vllm_config(),
                  capacity=capacity, context_tokens=context)
    original = cfg.as_dict()
    runtime = _runtime(tmp_path, engine=engine, build=cfg.runtime_build,
                       component_id=cfg.required_component_id)
    model = _model(tmp_path, cfg)
    launch = compile_inference_engine_launch(cfg, runtime, model,
                                             cache_root=_cache(tmp_path, engine))
    context_flag = '--ctx-size' if engine == 'llama_cpp' else '--max-model-len'
    assert launch.argv[launch.argv.index(context_flag) + 1] == str(context)
    advice = inference_resource_advice(cfg, model)
    assert advice['request_context_tokens'] == per_request
    assert advice['configured_token_slots'] == aggregate
    assert advice['context_tokens'] == context
    assert advice['sequence_capacity'] == capacity
    assert advice['memory_peak_estimate'] is None
    assert cfg.as_dict() == original  # advice never changes the actual load
