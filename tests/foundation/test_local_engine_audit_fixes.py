"""Regression coverage for the independent C421-C425 engine audit."""
import hashlib
import json
import os
import sys
from dataclasses import replace

import pytest

from agent_rocko import inference_model_resolution as resolution
from agent_rocko.inference_model_contracts import (
    InferenceModelContractError, VllmEngineOptions, compile_inference_engine_launch,
)
from agent_rocko.model_provider import ModelRoute, review_identities_conflict
from agent_rocko.preinstalled_vllm import PreinstalledVllmError, _verify_console_wrapper
from .test_inference_model_contracts import _cache, _model, _runtime, _vllm_config
from .test_inference_model_fleet import GIB, GPU_UUID, _configuration, _composition, _manager
from .test_inference_model_resolution import _vllm_configuration
from .test_inference_snapshot_completeness import setup_snapshot


def write_receipt(snapshot, path, binding):
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    value = dict(schema_version=1, repository_id=binding.repository_id,
        revision=binding.revision, filename=path.relative_to(snapshot).as_posix(),
        size_bytes=len(data), sha256=digest, completed_at_ns=1,
        single_copy_shared_cache=True)
    value['binding'] = dict(kind='huggingface_file', repository_id=value['repository_id'],
        revision=value['revision'], filename=value['filename'], sha256=digest)
    receipt = path.with_name(path.name + '.agent-rocko-model.json')
    receipt.write_text(json.dumps(value), encoding='utf-8')
    return receipt, value


def test_inference_excludes_all_vllm_plugins_and_new_loads_cache_prefixes(tmp_path, monkeypatch):
    monkeypatch.setenv('VLLM_PLUGINS', 'vllm_omni_register_models')
    config = _vllm_config()
    runtime = _runtime(tmp_path, engine='vllm', build='vllm', component_id='inference.vllm')
    cache = _cache(tmp_path, 'vllm')
    model = _model(tmp_path, config)
    launch = compile_inference_engine_launch(config, runtime, model, cache_root=cache)
    assert launch.environment['VLLM_PLUGINS'] == ''
    assert '--enable-prefix-caching' in launch.argv
    config = replace(config, engine_options=VllmEngineOptions(prefix_caching=False))
    config = type(config).from_dict(config.as_dict())
    launch = compile_inference_engine_launch(config, runtime, model, cache_root=cache)
    assert '--no-enable-prefix-caching' in launch.argv


@pytest.mark.parametrize('basis_points', [1666, 1667, 9000])
def test_vllm_allocation_is_checked_before_resolution_or_any_effect(tmp_path, monkeypatch, basis_points):
    manager = _manager(tmp_path, _composition(tmp_path))
    config = replace(_configuration(18531), engine_options=VllmEngineOptions(
        gpu_memory_utilization_basis_points=basis_points))
    before = manager.resource_broker.active_leases()
    if basis_points == 1666:
        assert manager.plan_load(config)['status'] == 'review_ready'
    else:
        monkeypatch.setattr(manager.runtime_resolver, 'resolve', lambda _: pytest.fail('must refuse before runtime resolution'))
        with pytest.raises(InferenceModelContractError, match='VRAM reservation'):
            manager.plan_load(config)
    assert manager.resource_broker.active_leases() == before


def test_vllm_checks_each_gpu_individually_and_reports_experimental_options(tmp_path):
    manager = _manager(tmp_path, _composition(tmp_path))
    config = _configuration(18531)
    other = 'GPU-22222222-2222-3333-4444-555555555555'
    config = replace(config, gpu_uuids=(GPU_UUID, other), resource_request=replace(
        config.resource_request, vram_bytes_by_device={GPU_UUID: 4 * GIB, other: 4 * GIB}))
    with pytest.raises(InferenceModelContractError, match='unknown_vram_device'):
        manager.plan_load(config)
    config = replace(_configuration(18531), engine_options=VllmEngineOptions(
        gpu_memory_utilization_basis_points=1000, kv_cache_dtype='turboquant_4bit_nc'))
    plan = manager.plan_load(config)
    assert any('experimental' in warning for warning in plan['qualification_warnings'])
    assert any('prefix caching' in warning for warning in plan['qualification_warnings'])


def test_a_smaller_policy_budget_cannot_hide_physical_gpu_allocation(tmp_path):
    manager = _manager(tmp_path, _composition(tmp_path))
    manager._gpu_inventory_provider = lambda: [{'uuid': GPU_UUID, 'vram_total_mb': 48 * 1024}]
    config = replace(_configuration(18531), engine_options=VllmEngineOptions(
        gpu_memory_utilization_basis_points=1000))
    with pytest.raises(InferenceModelContractError, match='VRAM reservation'):
        manager.plan_load(config)


def test_snapshot_check_is_reused_but_same_size_changes_and_receipt_changes_reverify(tmp_path, monkeypatch):
    snapshot, resolver = setup_snapshot(tmp_path)
    config = _vllm_configuration()
    path = snapshot / 'model.safetensors'
    receipt, body = write_receipt(snapshot, path, config.model_binding)
    real_hash = resolution._hash_file
    calls = []
    def counted(path, **kwargs):
        calls.append(path)
        return real_hash(path, **kwargs)
    monkeypatch.setattr(resolution, '_hash_file', counted)
    first = resolver.resolve(config)
    before = len(calls)
    assert resolver.resolve(config) == first
    assert len(calls) == before if os.name == 'posix' else len(calls) > before
    body['completed_at_ns'] = 2
    receipt.write_text(json.dumps(body), encoding='utf-8')
    assert resolver.resolve(config).content_identity_sha256 == first.content_identity_sha256
    assert len(calls) > before
    stamp = path.stat().st_mtime_ns
    path.write_bytes(b'x' * path.stat().st_size)
    os.utime(path, ns=(path.stat().st_atime_ns, stamp))
    with pytest.raises(resolution.InferenceModelUnavailable, match='receipt failed'):
        resolver.resolve(config)


@pytest.mark.skipif(os.name != 'posix', reason='Windows always hashes: ctime is creation time')
def test_snapshot_cache_expires_and_added_model_payload_is_not_hidden(tmp_path, monkeypatch):
    snapshot, resolver = setup_snapshot(tmp_path)
    config = _vllm_configuration()
    first = resolver.resolve(config)
    expires = resolver._verified_snapshots[(config.model_binding.repository_id, config.model_binding.revision)][1]
    monkeypatch.setattr(resolution.time, 'monotonic', lambda: expires + 1)
    real_verify = resolver._verify_huggingface_snapshot
    calls = []
    def counted(binding):
        calls.append(binding)
        return real_verify(binding)
    monkeypatch.setattr(resolver, '_verify_huggingface_snapshot', counted)
    assert resolver.resolve(config) == first and len(calls) == 1
    (snapshot / 'tokenizer.json').write_bytes(b'{}')
    assert resolver.resolve(config).content_identity_sha256 != first.content_identity_sha256


def test_partials_and_receipt_metadata_are_not_model_identity(tmp_path):
    snapshot, resolver = setup_snapshot(tmp_path)
    config = _vllm_configuration()
    first = resolver.resolve(config)
    write_receipt(snapshot, snapshot / 'model.safetensors', config.model_binding)
    (snapshot / 'unfinished.safetensors.part').write_bytes(b'unfinished')
    second = resolver.resolve(config)
    assert first == second


@pytest.mark.parametrize('format', ['safetensors', 'bin'])
def test_unindexed_shards_must_all_be_present(tmp_path, format):
    snapshot, resolver = setup_snapshot(tmp_path)
    (snapshot / 'model.safetensors').unlink()
    prefix = 'model' if format == 'safetensors' else 'pytorch_model'
    (snapshot / f'{prefix}-00001-of-00003.{format}').write_bytes(b'one')
    with pytest.raises(resolution.InferenceModelUnavailable, match='incomplete model shards'):
        resolver.resolve(_vllm_configuration())
    for ordinal in (2, 3):
        (snapshot / f'{prefix}-{ordinal:05d}-of-00003.{format}').write_bytes(b'shard')
    assert resolver.resolve(_vllm_configuration()).private_path == snapshot.resolve()


def test_safetensors_do_not_require_the_unused_pytorch_index(tmp_path):
    snapshot, resolver = setup_snapshot(tmp_path)
    (snapshot / 'pytorch_model.bin.index.json').write_text(json.dumps(
        {'weight_map': {'layer': 'pytorch_model-00001-of-00003.bin'}}), encoding='utf-8')
    assert resolver.resolve(_vllm_configuration()).private_path == snapshot.resolve()


@pytest.mark.parametrize('config', [
    {'attn_layer_period': 6, 'mamba_d_state': 16},
    {'layers_block_type': ['mamba', 'hybrid']}, {'mamba_n_heads': 4},
    {'mamba_d_ssm': 64}, {'attn_type_list': [0, 1]},
    {'layer_types': ['conv', 'full_attention']}, {'block_types': ['recurrent', 'attention']},
])
def test_other_hybrid_configs_remain_unqualified_for_turboquant(tmp_path, config):
    snapshot, resolver = setup_snapshot(tmp_path)
    (snapshot / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    with pytest.raises(resolution.InferenceModelUnavailable, match='hybrid/recurrent'):
        resolver.resolve(_vllm_configuration(options=VllmEngineOptions(kv_cache_dtype='turboquant_4bit_nc')))
    assert resolver.resolve(_vllm_configuration()).private_path == snapshot.resolve()


def test_native_generic_alias_and_same_weights_on_another_port_cannot_review(tmp_path):
    native = ModelRoute('agent-rocko-local', 'http://127.0.0.1:18531/v1', 'worker', model_key='a' * 64)
    generic = ModelRoute('openai-compatible', native.endpoint, native.model)
    alias = replace(native, endpoint='http://127.0.0.1:18532', model='renamed')
    distinct = replace(alias, model_key='b' * 64)
    assert review_identities_conflict(native.review_identity, generic.review_identity)
    assert review_identities_conflict(native.review_identity, alias.review_identity)
    assert not review_identities_conflict(native.review_identity, distinct.review_identity)


@pytest.mark.parametrize('body', [
    "import os\nos.system('anything')\n",
    "import sys\nfrom other_module import main\nif __name__ == '__main__':\n    sys.exit(main())\n",
])
def test_console_hash_alone_cannot_qualify_an_arbitrary_wrapper(tmp_path, body):
    wrapper = tmp_path / 'vllm'
    wrapper.write_text(f'#!{sys.executable}\n' + body, encoding='utf-8')
    with pytest.raises(PreinstalledVllmError, match='wrapper'):
        _verify_console_wrapper(wrapper)
