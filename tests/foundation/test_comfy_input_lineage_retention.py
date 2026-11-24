"""Retain operation input evidence when output bytes already exist in the CAS."""
import copy
import hashlib
from contextlib import contextmanager
from dataclasses import replace

import pytest

import agent_rocko.comfy_workflow_runtime as module
from agent_rocko.comfy_api import ComfyPrivateApiClient, _verify_media_signature
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict
from agent_rocko.product_artifacts import ProductArtifactReference

from .test_comfy_api import PNG, _server
from .test_comfy_media_inputs import MediaStaging, schema
from .test_comfy_workflow_runtime import _runtime


@contextmanager
def submitted(tmp_path, monkeypatch, *, identity=False):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port, input_staging=MediaStaging())
        old_parent = runtime.artifact_store.put_bytes(b'original source', media_type='text/plain', producer='fixture')
        output = runtime.artifact_store.put_bytes(PNG, media_type='image/png', producer='earlier-producer',
            parent_artifact_ids=(old_parent.artifact_id,))
        source = output if identity else runtime.artifact_store.put_bytes(
            b'\xff\xd8\xff\xe0fixture\xff\xd9', media_type='image/jpeg', producer='fixture')
        unrelated = ProductArtifactReference(reference_id='unrelated-pin', artifact_id=source.artifact_id,
            owner_kind='operation', owner_id='other-operation', purpose='test.keep', created_at_ns=1, retain_until_ns=None)
        runtime.artifact_store.ensure_reference(unrelated)
        nodes = schema('LoadImage', 'image', 'IMAGE')
        monkeypatch.setattr(ComfyPrivateApiClient, 'object_info', lambda _: nodes)
        graph = {'1': {'class_type': 'LoadImage', 'inputs': {'image': source.artifact_id}},
                 '2': {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0]}},
                 '3': {'class_type': 'LoadImage', 'inputs': {'image': source.artifact_id}}}
        bindings = [dict(artifact_id=source.artifact_id, node_id=n, input_name='image') for n in ('1', '3')]
        state.expected_prompt = copy.deepcopy(graph)
        suffix = '.png' if identity else '.jpg'
        for n in ('1', '3'):
            state.expected_prompt[n]['inputs']['image'] = runtime.input_staging.relative_input_name(
                'retained-input', source.sha256, suffix=suffix)
        runtime.submit(graph, operation_id='retained-input', owner_id='operator-one',
            idempotency_key='retained-input', input_artifacts=bindings)
        state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {'2': {'images': [
            {'filename': f'output-{i}.png', 'subfolder': '', 'type': 'output'} for i in range(2)]}}}
        yield runtime, source, output, unrelated


@pytest.mark.parametrize('identity', [False, True])
@pytest.mark.parametrize('lost_response', [False, True])
def test_reused_bytes_keep_original_manifest_and_operation_inputs_after_replay(
        tmp_path, monkeypatch, identity, lost_response):
    with submitted(tmp_path, monkeypatch, identity=identity) as (runtime, source, output, unrelated):
        save = runtime.operation_store.save
        lost = False
        def response_loss(*args, **kwargs):
            nonlocal lost
            result = save(*args, **kwargs)
            if lost_response and not lost and kwargs.get('command_id', '').startswith('comfy-complete-'):
                lost = True
                raise OSError('lost committed response')
            return result
        monkeypatch.setattr(runtime.operation_store, 'save', response_loss)
        done = runtime.refresh('retained-input')
        assert done.state == 'completed'
        assert lost == lost_response
        assert runtime.artifact_store.verify(output.artifact_id) == output
        refs = runtime.artifact_store.references(source.artifact_id)
        assert unrelated in refs
        assert not any(r.purpose == 'comfy.input' for r in refs)
        lineage = [r for r in refs if r.purpose == 'comfy.input_lineage']
        assert len(lineage) == (0 if identity else 1)
        assert done.final_receipt['input_lineage_references'] == [
            {'artifact_id': r.artifact_id, 'reference_id': r.reference_id} for r in lineage]
        assert len(done.final_receipt['input_artifacts']) == 2
        assert len(done.final_receipt['outputs']) == 2
        assert not runtime.input_staging.files
        # Settled reads don't create further pins or rewrite immutable provenance.
        assert runtime.refresh('retained-input').final_receipt == done.final_receipt
        assert runtime.artifact_store.references(source.artifact_id) == refs
        assert runtime.artifact_store.verify(output.artifact_id) == output


@pytest.mark.parametrize('failure', ['second_output_reference', 'completion_save'])
def test_failed_publication_rolls_back_only_new_lineage_pins_and_retry_recovers(tmp_path, monkeypatch, failure):
    with submitted(tmp_path, monkeypatch) as (runtime, source, output, unrelated):
        refs_before = runtime.artifact_store.references(source.artifact_id)
        if failure == 'completion_save':
            target, name = runtime.operation_store, 'save'
            original = getattr(target, name)
            def fail(*args, **kwargs):
                if kwargs.get('command_id', '').startswith('comfy-complete-'):
                    raise OSError('injected publication failure')
                return original(*args, **kwargs)
        else:
            target, name = runtime.artifact_store, 'ensure_reference'
            original = getattr(target, name)
            second_id = 'comfy-ref-' + hashlib.sha256(
                f'retained-input\0{output.artifact_id}\x001'.encode()).hexdigest()[:32]
            def fail(reference):
                if reference.reference_id == second_id:
                    raise OSError('injected publication failure')
                return original(reference)
        monkeypatch.setattr(target, name, fail)
        with pytest.raises(OSError, match='injected publication failure'):
            runtime.refresh('retained-input')
        assert runtime.artifact_store.references(source.artifact_id) == refs_before
        assert unrelated in refs_before
        assert runtime.artifact_store.references(output.artifact_id) == ()
        assert runtime.artifact_store.verify(output.artifact_id) == output
        monkeypatch.setattr(target, name, original)
        assert runtime.refresh('retained-input').state == 'completed'
        assert len([r for r in runtime.artifact_store.references(source.artifact_id)
                    if r.purpose == 'comfy.input_lineage']) == 1


@pytest.mark.parametrize('over', [False, True])
def test_staging_budget_counts_unique_inputs_and_refuses_before_external_effects(tmp_path, monkeypatch, over):
    runtime, _ = _runtime(tmp_path, 1, input_staging=MediaStaging())
    sources = [runtime.artifact_store.put_bytes(bytes([n]), media_type='image/jpeg', producer='fixture') for n in (1, 2)]
    sizes = (1024**3, 1024**3 + int(over))
    facts = {m.artifact_id: replace(m, size_bytes=s) for m, s in zip(sources, sizes)}
    qualified = []
    def qualify(_store, identity):
        qualified.append(identity)
        return facts[identity]
    monkeypatch.setattr(module, '_qualify_input_media', qualify)
    class ReachedInstance(Exception):
        pass
    def resolve(_):
        raise ReachedInstance
    monkeypatch.setattr(runtime.instances, 'resolve', resolve)
    graph = {str(i): {'class_type': 'LoadImage', 'inputs': {'image': sources[n].artifact_id}}
             for i, n in enumerate((0, 0, 1), 1)}
    bindings = [dict(artifact_id=row['inputs']['image'], node_id=n, input_name='image') for n, row in graph.items()]
    with pytest.raises(ComfyWorkflowConflict if over else ReachedInstance) as caught:
        runtime.submit(graph, operation_id='bounded-input', owner_id='operator-one',
            idempotency_key='bounded-input', input_artifacts=bindings)
    if over:
        assert '2 GiB' in str(caught.value)
    assert qualified == [m.artifact_id for m in sources]
    assert not runtime.input_staging.files
    assert all(runtime.artifact_store.references(m.artifact_id) == () for m in sources)
    with pytest.raises(KeyError):
        runtime.operation_store.load('bounded-input')


def test_mp3_signature_accepts_layer_three_variants_and_rejects_reserved_short_headers():
    for second in (0xFB, 0xFA, 0xF3, 0xF2, 0xE3, 0xE2):
        _verify_media_signature(bytes([0xFF, second]), 'audio/mpeg')
    _verify_media_signature(b'ID3', 'audio/mpeg')
    for header in (b'', b'\xff', b'ID', b'\xff\xeb', b'\xff\xff', b'\xff\xf9', b'\x00\xfb'):
        with pytest.raises(ValueError, match='signature'):
            _verify_media_signature(header, 'audio/mpeg')
