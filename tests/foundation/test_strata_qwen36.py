"""Own-path Strata family preserves model identity and normal launch boundaries."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import threading

import pytest

from agent_rocko.inference_model_contracts import (
    InferenceModelContractError, InferenceModelLaunchConfiguration,
    InferenceResolvedModel, StrataQwen36EngineOptions, compile_inference_engine_launch,
)
from agent_rocko import strata_qwen36_runtime_support as support
from agent_rocko.inference_model_resolution import InferenceModelResolver, InferenceRuntimeResolver, InferenceRuntimeUnavailable
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_strata_inference import strata_config
from .test_inference_model_contracts import _runtime


def configuration(**changes):
    old = strata_config()
    value = replace(old, preset_ref='local.strata-qwen36',
        model_binding=replace(old.model_binding, filename='Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf'),
        companion_model_binding=None, draft_model_binding=None,
        engine_options=StrataQwen36EngineOptions())
    return replace(value, **changes)


def resolved_model(tmp_path, config):
    path = tmp_path/'target.gguf'; path.write_bytes(b'GGUFfixture')
    return InferenceResolvedModel(binding=config.model_binding, private_path=path,
        size_bytes=path.stat().st_size, content_identity_sha256=config.model_binding.sha256)


def test_single_file_roundtrip_and_read_only_compile_bind_trusted_launcher(tmp_path):
    config = configuration()
    assert InferenceModelLaunchConfiguration.from_dict(config.as_dict()) == config
    runtime = replace(_runtime(tmp_path, engine='strata', build='strata', component_id='inference.strata'),
                      strata_qwen36_support=support.support_snapshot()[0])
    cache = tmp_path/'unprovisioned-cache'
    launch = compile_inference_engine_launch(config, runtime, resolved_model(tmp_path, config),
        cache_root=cache, require_provisioned_cache=False)
    assert not cache.exists()
    assert '--companion' not in launch.argv and '--draft' not in launch.argv
    assert launch.argv[1:3] == ('-I', '-B')
    assert support.support_snapshot()[1] in launch.argv[3]
    assert launch.support_script == Path(launch.argv[3])
    assert launch.argv[launch.argv.index('--ram-budget-bytes')+1] == str(config.resource_request.ram_bytes)
    assert launch.argv[launch.argv.index('--mtp')+1] == '0'
    assert launch.environment['STRATA_KEEP_LEFTOVERS'] == '1'
    assert 'ple_io' not in config.engine_options.as_dict()
    changed = replace(runtime, strata_qwen36_support=b'different accepted source')
    other = compile_inference_engine_launch(config, changed, resolved_model(tmp_path, config),
        cache_root=cache, require_provisioned_cache=False)
    assert launch.contract_sha256 != other.contract_sha256


def test_expert_pool_counts_physical_cores_and_leaves_a_host_thread(tmp_path):
    for cpu in range(12):
        directory=tmp_path/f'cpu{cpu}/topology'; directory.mkdir(parents=True)
        (directory/'physical_package_id').write_text('0')
        (directory/'core_id').write_text(str(cpu%6))
    assert support.pool_workers(8,affinity=range(12),topology=tmp_path)==5
    assert support.pool_workers(5,affinity=range(12),topology=tmp_path)==4
    assert support.pool_workers(1,affinity=range(12),topology=tmp_path)==1
    assert support.pool_workers(8,affinity=range(12),topology=tmp_path/'missing')==1


def test_q4_process_reservation_keeps_model_size_headroom_and_exact_bytes(tmp_path):
    config=configuration()
    config=replace(config,resource_request=replace(config.resource_request,ram_bytes=48*1024**3))
    model=replace(resolved_model(tmp_path,config),size_bytes=22_853_663_008)
    runtime=replace(_runtime(tmp_path,engine='strata',build='strata',component_id='inference.strata'),
                    strata_qwen36_support=support.support_snapshot()[0])
    launch=compile_inference_engine_launch(config,runtime,model,
        cache_root=tmp_path/'cache',require_provisioned_cache=False)
    assert launch.argv[launch.argv.index('--ram-budget-bytes')+1]==str(48*1024**3)
    assert support.required_process_ram_bytes(model.total_size_bytes)>44*1024**3
    with pytest.raises(InferenceModelContractError):
        compile_inference_engine_launch(replace(config,resource_request=replace(config.resource_request,ram_bytes=30*1024**3)),
            runtime,model,cache_root=tmp_path/'cache',require_provisioned_cache=False)
    exact=support.required_process_ram_bytes(model.total_size_bytes)
    config=replace(config,resource_request=replace(config.resource_request,ram_bytes=exact))
    launch=compile_inference_engine_launch(config,runtime,model,cache_root=tmp_path/'cache',require_provisioned_cache=False)
    assert launch.argv[launch.argv.index('--ram-budget-bytes')+1]==str(exact)
    with pytest.raises(InferenceModelContractError):
        compile_inference_engine_launch(replace(config,resource_request=replace(config.resource_request,ram_bytes=exact-1)),
            runtime,model,cache_root=tmp_path/'cache',require_provisioned_cache=False)


def test_single_file_model_resolution_never_resolves_a_companion(tmp_path):
    config=configuration()
    payload=b'GGUF'+b'single-file-model'*8
    config=replace(config,model_binding=replace(config.model_binding,sha256=hashlib.sha256(payload).hexdigest()))
    hub=tmp_path/'hub'
    path=hub/'models--Test--Strata'/'snapshots'/config.model_binding.revision/config.model_binding.filename
    path.parent.mkdir(parents=True);path.write_bytes(payload)
    resolver=InferenceModelResolver(artifact_store=ProductArtifactStore(tmp_path/'artifacts'),huggingface_hub_root=hub)
    model=resolver.resolve(config)
    assert model.private_path==path.resolve()
    assert model.content_identity_sha256==config.model_binding.sha256
    assert model.companion is None and model.draft is None
    assert model.total_size_bytes==len(payload)
    # Exercise the complete read-only plan path, rather than compiling an
    # already-resolved stub and missing an engine-family assumption upstream.
    from .test_inference_model_fleet import _composition, _manager
    composition=_composition(tmp_path)
    manager=_manager(tmp_path,composition)
    runtime=replace(_runtime(tmp_path,engine='strata',build='strata',component_id='inference.strata'),
                    strata_qwen36_support=support.support_snapshot()[0])
    manager.runtime_resolver=SimpleNamespace(resolve=lambda _:runtime)
    manager.model_resolver=resolver
    plan=manager.plan_load(config)
    assert plan['status']=='review_ready' and plan['executes_effects'] is False
    assert 'companion' not in plan['model'] and 'draft' not in plan['model']
    assert not any('7 GiB' in line or 'GSQ/RCO' in line for line in plan['qualification_warnings'])
    assert manager.resource_broker.snapshot()['active_count']==0


def test_expert_cache_leaves_dense_and_session_headroom_inside_reviewed_gpu_budget():
    budget=22*1024
    experts=support.expert_budget_mib(budget,24*1024,2048,16384,1)
    assert budget-experts>=6*1024
    assert experts+4506+800+512<=budget
    assert support.expert_budget_mib(budget,24*1024,4096,16384,1)<experts
    assert support.expert_budget_mib(budget,24*1024,2048,131072,1)<experts
    with pytest.raises(ValueError,match='insufficient'):
        support.expert_budget_mib(8192,24*1024,2048,131072,1)


@pytest.mark.parametrize('invalid', ['shard', 'companion', 'draft', 'context', 'table_option'])
def test_wrong_family_combinations_are_rejected(invalid):
    config = configuration()
    with pytest.raises(InferenceModelContractError):
        if invalid == 'shard': replace(config, model_binding=replace(config.model_binding, filename='model-00001-of-00002.gguf'))
        elif invalid == 'companion': replace(config, companion_model_binding=config.model_binding)
        elif invalid == 'draft': replace(config, draft_model_binding=config.model_binding)
        elif invalid == 'context': replace(config, context_tokens=262144)
        else: StrataQwen36EngineOptions.from_dict({'ple_io':'mmap'})


@pytest.mark.parametrize('resource', ['ram', 'vram', 'processes', 'large_model'])
def test_fit_failure_precedes_materialization(tmp_path, resource):
    config = configuration()
    model = resolved_model(tmp_path, config)
    request = config.resource_request
    if resource == 'ram': request = replace(request, ram_bytes=support.required_process_ram_bytes(model.total_size_bytes)-1)
    elif resource == 'vram': request = replace(request, vram_bytes_by_device={config.gpu_uuids[0]:7*1024**3})
    elif resource == 'processes': request = replace(request, process_slots=3)
    else: model = replace(model, size_bytes=69*1024**3)
    config = replace(config, resource_request=request)
    runtime = replace(_runtime(tmp_path, engine='strata', build='strata', component_id='inference.strata'),
                      strata_qwen36_support=support.support_snapshot()[0])
    cache = tmp_path/'cache'
    with pytest.raises(InferenceModelContractError):
        compile_inference_engine_launch(config, runtime, model, cache_root=cache, require_provisioned_cache=False)
    assert not cache.exists()


def test_support_publication_reuses_only_matching_read_only_bytes(tmp_path):
    payload, identity = support.support_snapshot()
    path = support.publish_support(tmp_path/'support', payload, identity)
    assert support.publish_support(path.parent, payload, identity) == path
    path.chmod(0o600)
    path.write_bytes(b'tampered')
    with pytest.raises(ValueError, match='verification'):
        support.publish_support(path.parent, payload, identity)


def test_selected_isolated_runtime_reuses_verified_interpreter_and_binds_helper(tmp_path, monkeypatch):
    from agent_rocko import isolated_python_runtime as isolated
    component = {'id':'inference.strata', 'target':{'version':'0.1.48','ref':'1'*40},
                 'compatibility':{'python':'3.12.13'}}
    root = tmp_path/'component-runtime'; target = root/'components/inference.strata'
    launcher = target/'bin/strata'; launcher.parent.mkdir(parents=True); launcher.write_bytes(b'launcher')
    interpreter = target/'runtime/python/bin/python3.12'; interpreter.parent.mkdir(parents=True); interpreter.write_bytes(b'python')
    lock = {'activation':'isolated_python_runtime', 'version':'0.1.48','ref':'1'*40,
            'python':{'version':'3.12.13'},'isolated_runtime':{'engine':'strata'},
            'files':[{'relative_path':'bin/strata','executable':True,'size_bytes':8,
                      'sha256':hashlib.sha256(b'launcher').hexdigest()}]}
    identities = {name: (('verified-stat',), str(index)*64) for index,name in enumerate((
        'python/bin/python3.12','strata/native/strata',
        'strata/source/tools/strata_tokenizer.py','strata/source/serve/server.py'),1)}
    proof = {'lock_sha256':'1'*64,'manifest_sha256':'2'*64}
    verified=[]
    monkeypatch.setattr(isolated,'read_assembly_proof',lambda root,lock:proof)
    def verify(path, selected, **kw):
        assert path == target and selected is lock and kw['expected_manifest_sha256']==proof['manifest_sha256']
        verified.append(path)
        return {'manifest_sha256':proof['manifest_sha256']}, identities
    monkeypatch.setattr(isolated,'verify_runtime',verify)
    resolver=object.__new__(InferenceRuntimeResolver)
    resolver.python_pack_manager=SimpleNamespace(locks={'inference.strata':lock},install_root=root)
    resolver._python_runtime_lock=threading.RLock(); resolver._python_runtime_cache={}
    runtime=resolver._resolve_isolated_python(configuration(),component)
    assert verified == [target]
    assert runtime.executable==interpreter and runtime.native_component_root==root
    assert runtime.working_directory==target and runtime.strata_qwen36_support==support.support_snapshot()[0]
    monkeypatch.setattr(support,'support_snapshot',lambda:(b'new accepted source',hashlib.sha256(b'new accepted source').hexdigest()))
    changed=resolver._resolve_isolated_python(configuration(),component)
    assert changed.runtime_identity_sha256 != runtime.runtime_identity_sha256
    identities.pop('strata/native/strata')
    with pytest.raises(InferenceRuntimeUnavailable): resolver._resolve_isolated_python(configuration(),component)


@pytest.mark.skipif(os.name != 'posix', reason='fcntl and no-follow ownership are Linux contracts')
def test_tokenizer_only_preparation_reuse_tamper_and_interrupted_cleanup(tmp_path):
    model = tmp_path/'model.gguf'; model.write_bytes(b'GGUFsmall')
    source = tmp_path/'source'; (source/'tools').mkdir(parents=True)
    (source/'tools/strata_tokenizer.py').write_text('fixture')
    calls = []
    def tokenize(argv, **kwargs):
        calls.append(argv)
        assert kwargs['timeout'] == 120 and kwargs['env']['HF_HUB_OFFLINE'] == '1'
        assert kwargs['pass_fds']
        stage = Path(argv[argv.index('--out')+1])
        (stage/'tokenizer').mkdir()
        (stage/'tokenizer/vocab.json').write_text('{"hello": 1}')
    cache = tmp_path/'cache'
    prepared = support.prepare_tokenizer(model, cache, source, '1'*64, '2'*64, run=tokenize)
    assert support.prepare_tokenizer(model, cache, source, '1'*64, '2'*64, run=tokenize) == prepared
    assert len(calls) == 1
    assert model.read_bytes() == b'GGUFsmall'
    (prepared/'tokenizer/vocab.json').write_text('tampered')
    with pytest.raises(ValueError, match='completion record'):
        support.prepare_tokenizer(model, cache, source, '1'*64, '2'*64, run=tokenize)
    def fail(argv, **kwargs):
        raise InterruptedError('cancel')
    with pytest.raises(InterruptedError):
        support.prepare_tokenizer(model, cache, source, '1'*64, '3'*64, run=fail)
    assert not list(cache.glob('*.preparing'))


@pytest.mark.skipif(os.name != 'posix', reason='Linux symlink ownership boundary')
def test_tokenizer_refuses_linked_lock_without_touching_destination(tmp_path):
    model = tmp_path/'model'; model.write_bytes(b'GGUFfixture')
    source = tmp_path/'source'; (source/'tools').mkdir(parents=True)
    (source/'tools/strata_tokenizer.py').write_text('fixture')
    cache = tmp_path/'cache'; cache.mkdir()
    def fail(argv, **kwargs): raise InterruptedError('cancel')
    with pytest.raises(InterruptedError): support.prepare_tokenizer(model, cache, source, '1'*64, '2'*64, run=fail)
    lock = next(cache.glob('*.lock')); lock.unlink()
    destination = tmp_path/'unrelated'; destination.write_bytes(b'preserve')
    lock.symlink_to(destination)
    with pytest.raises(OSError): support.prepare_tokenizer(model, cache, source, '1'*64, '2'*64, run=fail)
    assert destination.read_bytes() == b'preserve'
