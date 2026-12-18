"""Strata must retain exact file identity and the normal admission boundaries."""
from dataclasses import replace
import hashlib
import json
import sys

import pytest

from agent_rocko.inference_model_contracts import (
    HuggingFaceFileBinding, InferenceModelContractError,
    InferenceModelLaunchConfiguration, StrataEngineOptions,
    compile_inference_engine_launch,
)
from agent_rocko.inference_model_resolution import InferenceModelResolver, InferenceModelUnavailable
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_inference_model_contracts import _vllm_config, _runtime, _cache


def strata_config(**changes):
    base = _vllm_config()
    first = HuggingFaceFileBinding('Test/Strata', '1'*40, 'IQ2_XS/model-00001-of-00002.gguf', '3'*64)
    second = replace(first, filename='IQ2_XS/model-00002-of-00002.gguf', sha256='4'*64)
    config = replace(base, engine='strata', runtime_build='strata', preset_ref='local.strata',
        model_binding=first, companion_model_binding=second, capacity=1, context_tokens=16384,
        resource_request=replace(base.resource_request, process_slots=8, ram_bytes=32*1024**3),
        engine_options=StrataEngineOptions(speculation_tokens=0))
    return replace(config, **changes)


def test_current_strata_adapter_routes_the_reviewed_read_mode_without_changing_budgets(tmp_path):
    pytest.importorskip("fcntl", reason="installed Strata launcher uses Linux file locking")
    from argparse import Namespace
    from agent_rocko import strata_runtime_support as adapter
    args=Namespace(gpu_reserve_mib=2048,vram_budget_mib=22*1024,ram_budget_mib=28*1024,
        native_name='model-00001-of-00002.gguf',prefill=0,speculation=0,context=16384,threads=4,draft=None)
    direct=adapter.engine_arguments(args,tmp_path/'prepared',tmp_path/'source',total_vram_mib=24*1024)
    args.ple_io='mmap'
    cached=adapter.engine_arguments(args,tmp_path/'prepared',tmp_path/'source',total_vram_mib=24*1024)
    assert direct[direct.index('--ple-io')+1]=='direct'
    assert cached[cached.index('--ple-io')+1]=='mmap'
    assert cached[cached.index('--resident-budget-gib')+1]=='22'
    assert cached[cached.index('--vram-reserve-mib')+1]=='2048'


def local_model(tmp_path, config):
    hub = tmp_path/'hub'; root = hub/'models--Test--Strata'/'snapshots'/('1'*40)
    root.mkdir(parents=True)
    bindings=[]
    for index,binding in enumerate((config.model_binding, config.companion_model_binding)):
        path=root/binding.filename;path.parent.mkdir(exist_ok=True)
        data=b'GGUF'+bytes([index+1])*64;path.write_bytes(data)
        bindings.append(replace(binding, sha256=hashlib.sha256(data).hexdigest()))
    config=replace(config, model_binding=bindings[0], companion_model_binding=bindings[1])
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'),huggingface_hub_root=hub)
    return config,resolver


def test_strata_both_shards_are_verified_and_change_target_identity(tmp_path):
    config,resolver=local_model(tmp_path,strata_config())
    first=resolver.resolve(config)
    assert first.companion is not None and first.total_size_bytes==136
    assert first.content_identity_sha256!=config.model_binding.sha256
    first.companion.private_path.write_bytes(b'GGUF'+b'x'*64)
    with pytest.raises(InferenceModelUnavailable,match='SHA-256'):
        resolver.resolve(config)
    changed=replace(config,companion_model_binding=replace(config.companion_model_binding,
        sha256=hashlib.sha256(first.companion.private_path.read_bytes()).hexdigest()))
    assert resolver.resolve(changed).content_identity_sha256!=first.content_identity_sha256


def test_strata_compile_uses_admitted_limits_and_external_model_cache(tmp_path):
    config,resolver=local_model(tmp_path,strata_config())
    runtime=_runtime(tmp_path,engine='strata',build='strata',component_id='inference.strata')
    model=resolver.resolve(config)
    launch=compile_inference_engine_launch(config,runtime,model,cache_root=_cache(tmp_path,'strata'))
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict())==config
    argv=list(launch.argv)
    assert argv[argv.index('--companion')+1]==str(model.companion.private_path)
    assert argv[argv.index('--ram-budget-mib')+1]=='32768'
    assert argv[argv.index('--vram-budget-mib')+1]=='8192'
    assert '/vllm/huggingface/agent-rocko-prepared/strata' in argv[argv.index('--prepared-cache')+1].replace('\\','/')
    assert launch.environment['STRATA_RESIDENT_PIN']=='0'
    assert launch.environment['STRATA_ROUTE_TAIL_SKIP']=='0'
    assert launch.environment['STRATA_UNBUFFERED_LOAD']=='1'
    assert launch.environment['STRATA_EVICT_VRAM_PAGE_CACHE']=='1'
    assert '--ple-io' not in argv  # Existing default packs need no new flag.
    assert '--parallel' not in argv
    parallel=replace(config,capacity=4)
    parallel_launch=compile_inference_engine_launch(parallel,runtime,model,cache_root=_cache(tmp_path,'parallel'))
    assert parallel_launch.argv[parallel_launch.argv.index('--parallel')+1]=='4'
    cached=replace(config,engine_options=replace(config.engine_options,ple_io='mmap'))
    other=compile_inference_engine_launch(cached,runtime,model,cache_root=_cache(tmp_path,'cached'))
    assert other.argv[other.argv.index('--ple-io')+1]=='mmap'
    assert other.environment['STRATA_UNBUFFERED_LOAD']=='0'
    assert 'ple_io' not in StrataEngineOptions().as_dict()
    assert StrataEngineOptions.from_dict(cached.engine_options.as_dict()).ple_io=='mmap'
    ram_ple=replace(config,engine_options=replace(config.engine_options,ple_io='ram'))
    ram_launch=compile_inference_engine_launch(ram_ple,runtime,model,cache_root=_cache(tmp_path,'ram'))
    assert ram_launch.argv[ram_launch.argv.index('--ple-io')+1]=='ram'
    assert ram_launch.environment['STRATA_UNBUFFERED_LOAD']=='0'
    assert StrataEngineOptions.from_dict(ram_ple.engine_options.as_dict()).ple_io=='ram'
    with pytest.raises(InferenceModelContractError):StrataEngineOptions(ple_io='invalid')


def test_strata_health_waits_for_loaded_and_context_matches_served_model(monkeypatch):
    from agent_rocko.inference_model_worker import InferencePrivateClient, InferenceModelWorkerSupervisor, InferenceModelWorkerProtocolError
    client=InferencePrivateClient(port=18500,served_model_id='model',specialized_health='strata')
    health={'status':'ok','loaded':False,'model':'model','max_context':16384}
    monkeypatch.setattr(client,'_get_json',lambda path,**kw: health if path=='/health' else ({'total_slots':4} if path=='/props' else {'data':[{'id':'model'}]}))
    with pytest.raises(InferenceModelWorkerProtocolError):client.models()
    health['loaded']=True
    assert client.models()['model_ids']==('model',)
    owner=object.__new__(InferenceModelWorkerSupervisor)
    owner.configuration=replace(strata_config(),served_model_id='model');owner._client=client
    rows=[];owner._context_row_generation=None;owner._emit=lambda **row:rows.append(row)  # red1: ctxfit1 row
    owner._read_context(1)
    assert owner.context_status(generation=1)['request_context_tokens']==16384
    assert owner.context_status(generation=1)['runtime_capacity']==4
    assert [(r['event_type'],r['details']['request_context_tokens'],r['details']['generation']) for r in rows]==[('inference.worker.context_read',16384,1)]
    health['model']='another'
    with pytest.raises(InferenceModelWorkerProtocolError):owner._read_context(2)


def test_published_strata_recipe_matches_optional_component_and_backend_contract():
    from pathlib import Path
    from agent_rocko.component_packs import validate_component_pack_lock
    root=Path(__file__).resolve().parents[2]
    examples=json.loads((root/'config/product/api-examples-v1.json').read_bytes())['examples']
    example=next(row for row in examples if row['id']=='inference-strata-load-plan')
    config=InferenceModelLaunchConfiguration.from_dict(example['payload']['configuration'])
    lock=validate_component_pack_lock(json.loads((root/'config/product/component-packs/inference.strata-linux-x86_64.json').read_bytes()))
    assert lock['entry_id']==config.required_component_id
    assert lock['isolated_runtime']['engine']==config.engine
    assert config.companion_model_binding.repository_id==config.model_binding.repository_id
    assert config.draft_model_binding.repository_id!=config.model_binding.repository_id
    assert config.capacity==1 and config.request_context_tokens==16384


def test_load_budget_preflight_preserves_broker_and_accounts_for_reserved_headroom(tmp_path):
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.inference_model_fleet import InferenceModelFleetManager
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    config=strata_config()
    total=replace(config.resource_request,cpu_millicores=8000,ram_bytes=40*1024**3,process_slots=256)
    reserve=ResourceVector(0,6*1024**3,0,0,0,{},0,0,{})
    broker=GlobalResourceBroker(tmp_path/'resources.sqlite3',ResourceBudget(total,reserve,reserve))
    owner=object.__new__(InferenceModelFleetManager);owner.resource_broker=broker
    before=broker.snapshot()
    with pytest.raises(InferenceModelContractError,match='batch resource budget before model verification'):
        owner._preflight_load_pressure(config)
    owner._preflight_load_pressure(replace(config,resource_request=replace(config.resource_request,ram_bytes=28*1024**3)))
    assert broker.snapshot()==before


@pytest.mark.parametrize('change', ['missing_companion','wrong_revision','swapped','too_many_sequences','multiple_gpu','missing_draft','wrong_draft_type'])
def test_strata_invalid_combinations_fail_before_spawn(change):
    config=strata_config()
    with pytest.raises((InferenceModelContractError,TypeError)):
        if change=='missing_companion':replace(config,companion_model_binding=None)
        elif change=='wrong_revision':replace(config,companion_model_binding=replace(config.companion_model_binding,revision='2'*40))
        elif change=='swapped':replace(config,model_binding=config.companion_model_binding,companion_model_binding=config.model_binding)
        elif change=='too_many_sequences':replace(config,capacity=9)
        elif change=='multiple_gpu':
            second='GPU-another-device';replace(config,gpu_uuids=(*config.gpu_uuids,second),resource_request=replace(config.resource_request,
                vram_bytes_by_device={**config.resource_request.vram_bytes_by_device,second:8*1024**3}))
        elif change=='missing_draft':replace(config,engine_options=StrataEngineOptions())
        else:replace(config,draft_model_binding=_vllm_config().model_binding,engine_options=StrataEngineOptions())


def test_strata_minimum_working_resources_are_not_hidden_by_auto_cache(tmp_path):
    config,resolver=local_model(tmp_path,strata_config())
    runtime=_runtime(tmp_path,engine='strata',build='strata',component_id='inference.strata')
    for request in (replace(config.resource_request,ram_bytes=7*1024**3),
                    replace(config.resource_request,process_slots=1),
                    replace(config.resource_request,vram_bytes_by_device={config.gpu_uuids[0]:5*1024**3})):
        with pytest.raises(InferenceModelContractError):
            compile_inference_engine_launch(replace(config,resource_request=request),runtime,resolver.resolve(config),cache_root=tmp_path,require_provisioned_cache=False)


def test_existing_configurations_keep_exact_serialization():
    legacy=_vllm_config();serialized=legacy.as_dict()
    assert 'companion_model_binding' not in serialized
    assert 'draft_model_binding' not in serialized
    assert InferenceModelLaunchConfiguration.from_dict(json.loads(json.dumps(serialized)))==legacy


@pytest.mark.skipif(sys.platform != 'linux', reason='strata_runtime_support imports fcntl on Linux')
def test_strata_runtime_support_uses_split_qwen4_trunk_and_ranks_on_unified_strata(tmp_path):
    from argparse import Namespace
    import agent_rocko.strata_runtime_support as support

    prepared=tmp_path/'prepared'
    (prepared/'inputs').mkdir(parents=True)
    (prepared/'trunk').mkdir(parents=True)
    (prepared/'inputs/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf').write_bytes(b'GGUF')
    (prepared/'inputs/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf').write_bytes(b'per_layer_token_embd.weight')
    trunk=prepared/'trunk/model-trunk40.gguf'
    trunk.write_bytes(b'GGUF-TRUNK')
    source=tmp_path/'source'
    (source/'data').mkdir(parents=True)
    ranks=source/'data/qwen4_strp_ranks.bin'
    ranks.write_bytes(b'STRP')
    args=Namespace(gpu_reserve_mib=2048,vram_budget_mib=22*1024,ram_budget_mib=10*1024,
        native_name='Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf',prefill=0,speculation=0,
        context=65536,threads=4,draft=None,ple_io='mmap')
    argv=support.engine_arguments(args,prepared,source,total_vram_mib=24*1024,q4_lite=False)
    assert argv[argv.index('--native')+1]==str(trunk)
    assert argv[argv.index('--native-dense-gguf')+1]==str(trunk)
    assert argv[argv.index('--expert-profile')+1]==str(ranks)
    assert argv[argv.index('--ple-gguf')+1].endswith('00002-of-00002.gguf')
    assert argv[argv.index('--spec')+1]=='2'
    assert argv[argv.index('--prefill')+1]=='4096'
    assert argv[argv.index('--conversation-cache-mib')+1]=='512'
    assert argv[argv.index('--kv-resident')+1]=='32768'
    par4_args=Namespace(**{**vars(args),'parallel':4})
    assert '--kv-resident' not in support.engine_arguments(par4_args,prepared,source,total_vram_mib=24*1024,q4_lite=False)
    ctx32k_args=Namespace(**{**vars(args),'context':32768,'parallel':1})
    assert '--kv-resident' not in support.engine_arguments(ctx32k_args,prepared,source,total_vram_mib=24*1024,q4_lite=False)
    root=tmp_path/'root'
    (root/'native').mkdir(parents=True)
    (root/'native/engine-component.json').write_text(json.dumps({'id':'strata-q4-lite','shape':'q4_lite'}),encoding='utf-8')
    assert support._use_q4_lite(args,prepared,root) is True


@pytest.mark.skipif(sys.platform != 'linux', reason='strata_runtime_support uses Linux fcntl locks')
def test_strata_runtime_support_cleans_stage_children_before_owner_marker(tmp_path):
    import agent_rocko.strata_runtime_support as support

    source=tmp_path/'source'
    (source/'tools').mkdir(parents=True)
    (source/'data').mkdir(parents=True)
    for rel in ('tools/iq_pack.py','tools/mtp_rt.py','data/draft_vocab.bin'):
        (source/rel).write_bytes(b'x')
    n1=tmp_path/'m-00001-of-00002.gguf'; n1.write_bytes(b'1')
    n2=tmp_path/'m-00002-of-00002.gguf'; n2.write_bytes(b'2')
    cache=tmp_path/'cache'
    def interrupted_run(*_a, **_k):
        raise KeyboardInterrupt('stop mid-prepare')
    with pytest.raises(KeyboardInterrupt):
        support.prepare(n1,n2,None,n1.name,cache,'a'*64,None,source,run=interrupted_run)
    assert list(cache.glob('*.preparing'))==[]
