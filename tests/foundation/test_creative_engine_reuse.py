"""Cross-operation media reuse preserves first provenance and verified facts."""
import base64
import hashlib

import pytest

from agent_rocko.omni_application_services import _audio_lab_candidate_from_import
from agent_rocko.omni_generic_generation import import_generic_omni_result
from agent_rocko.omni_private_worker import OmniPrivateWorkerProtocolError
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_omni_application_services import _wav_bytes
from .test_tts_application_services import (
    _context as tts_context, _registry, _Runtime, tts_server as _tts_server_fixture,
)
from .test_vme_application_services import _runtime

tts_server = _tts_server_fixture


def publish(store, operation, *, parents=()):
    return import_generic_omni_result(
        artifact_store=store, private_result={'audio_base64': base64.b64encode(_wav_bytes()).decode(), 'error': None},
        operation_id=operation, job_id=operation, engine_id='audio_lab',
        worker_id='omni.audio_lab.reuse', mode='generate', input_artifact_ids=parents,
        created_at_ns=100,
    )


def test_two_operations_reuse_exact_content_without_rewriting_first_manifest(tmp_path):
    store = ProductArtifactStore(tmp_path/'artifacts')
    first = publish(store, 'first')
    second = publish(store, 'second')
    aid = first['output']['audio_artifact_id']
    assert second['artifacts'] == first['artifacts']
    assert {r.owner_id for r in store.references(aid)} == {'first', 'second'}
    assert second['output']['error'] is None
    assert publish(store, 'second') == second


@pytest.mark.parametrize('label', ['audio/wav', 'audio/x-wav'])
def test_reused_wave_keeps_original_metadata_and_new_inputs_and_rank_facts(tmp_path, label):
    store = ProductArtifactStore(tmp_path/'artifacts')
    prior = store.put_bytes(_wav_bytes(), media_type=label, producer='voice-import')
    source = store.put_bytes(b'other input', media_type='text/plain', producer='fixture')
    result = publish(store, 'remix', parents=(prior.artifact_id, source.artifact_id))
    assert store.verify(prior.artifact_id) == prior
    assert result['artifacts'][0]['metadata'] == {}
    assert {r['artifact_id'] for r in result['input_artifact_references']} == {prior.artifact_id, source.artifact_id}
    assert len(result['artifact_references']) == 1
    candidate = _audio_lab_candidate_from_import(result, candidate_index=1, seed=7)
    assert candidate['technical']['sample_rate_hz'] == 16000
    assert candidate['technical']['duration_seconds'] > 0
    assert candidate['artifact']['media_type'] == label
    assert publish(store, 'remix', parents=(prior.artifact_id, source.artifact_id)) == result


def test_reuse_refuses_unrelated_mime_without_attaching_references(tmp_path):
    store = ProductArtifactStore(tmp_path/'artifacts')
    prior = store.put_bytes(_wav_bytes(), media_type='image/png', producer='bad-label')
    with pytest.raises(OmniPrivateWorkerProtocolError, match='metadata'):
        publish(store, 'new')
    assert store.verify(prior.artifact_id) == prior
    assert not store.references(prior.artifact_id)


def test_failed_new_reference_rolls_back_only_new_operation_lineage(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path/'artifacts')
    prior = store.put_bytes(_wav_bytes(), media_type='audio/x-wav', producer='voice')
    publish(store, 'first')
    source = store.put_bytes(b'new input', media_type='text/plain', producer='fixture')
    original = store.ensure_reference
    def lost_response(reference):
        result = original(reference)
        if reference.reference_id == 'omni:second:output:1':
            raise OSError('lost acknowledgement')
        return result
    monkeypatch.setattr(store, 'ensure_reference', lost_response)
    with pytest.raises(OSError, match='lost acknowledgement'):
        publish(store, 'second', parents=(source.artifact_id,))
    assert store.verify(prior.artifact_id) == prior
    assert {r.owner_id for r in store.references(prior.artifact_id)} == {'first'}
    assert not store.references(source.artifact_id)


def test_ranked_recovery_reads_actual_alias_bytes_without_old_manifest_facts(tmp_path):
    from .test_omni_ace_ranked import system
    from .test_omni_application_services import _context
    registry, manager, body = system(tmp_path)
    store = ProductArtifactStore(tmp_path/'artifacts')
    prior = store.put_bytes(manager.output_audio, media_type='audio/x-wav', producer='prior-output')
    manager.raise_on_call = 4
    failed = registry.invoke('omni.generate', _context(), body)
    assert failed.status == 503
    assert manager.invoke_count == 4
    recovered = registry.invoke('omni.generate', _context(), {
        'action':'recover','operation_id':body['operation_id'],
    })
    assert recovered.ok, (recovered.error_code,recovered.error_message)
    candidates = recovered.result['result']['candidates']
    assert len(candidates) == 3
    assert all(c['technical']['sample_rate_hz'] == 16000 for c in candidates)
    assert store.verify(prior.artifact_id) == prior
    assert manager.invoke_count == 4


def test_tts_voice_export_reuses_verified_wav_alias(tmp_path, tts_server):
    registry, store, _ = _registry(tmp_path, _Runtime(tts_server.server_port))
    from .test_tts_application_services import _wav_bytes as voice_bytes
    prior = store.put_bytes(voice_bytes(80), media_type='audio/x-wav', producer='uploaded-voice')
    result = registry.invoke('tts.manage', tts_context(), {
        'action':'voice_audio_import', 'filename':'voice.wav', 'operation_id':'voice-roundtrip',
    })
    assert result.ok, (result.error_code, result.error_message)
    assert result.result['artifact']['artifact_id'] == prior.artifact_id
    assert result.result['artifact']['media_type'] == 'audio/x-wav'
    assert store.verify(prior.artifact_id) == prior


@pytest.mark.parametrize('stored,incoming', [('audio/x-wav', 'audio/wav'), ('audio/wav', 'audio/x-wav')])
def test_media_upload_reuses_verified_alias_in_either_direction(tmp_path, stored, incoming):
    _, store, _, bindings, context = _runtime(tmp_path)
    content = _wav_bytes()
    prior = store.put_bytes(content, media_type=stored, producer='voice')
    upload = bindings['vme.media_upload'].handler
    identity = 'vme-upload-'+'e'*32
    upload(context, {'action':'begin','upload_id':identity,'media_type':incoming,'size_bytes':len(content)})
    upload(context, {'action':'chunk','upload_id':identity,'offset':0,
        'content':base64.b64encode(content).decode(),'sha256':hashlib.sha256(content).hexdigest()})
    result = upload(context, {'action':'finish','upload_id':identity})
    assert result['artifact_id'] == prior.artifact_id
    assert store.verify(prior.artifact_id) == prior
