"""Malformed results cannot retain partial outputs; shared media stays intact."""
import base64
import hashlib
import struct

import pytest

from agent_rocko.omni_generic_generation import MAX_GENERIC_OMNI_PUBLIC_RESULT_BYTES, import_generic_omni_result
from agent_rocko.omni_private_worker import OmniPrivateWorkerProtocolError
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore
from .test_omni_application_services import _wav_bytes


def publish(store, result):
    return import_generic_omni_result(artifact_store=store, private_result=result,
        operation_id='publication-test', job_id='publication-test', engine_id='audio_lab',
        worker_id='omni.audio_lab.test', mode='generate', input_artifact_ids=(), created_at_ns=100)


def encoded(content):
    return base64.b64encode(content).decode()


@pytest.mark.parametrize('fault', ['unsupported', 'nonfinite', 'oversized'])
def test_invalid_later_result_publishes_no_partial_output(tmp_path, fault):
    store = ProductArtifactStore(tmp_path / 'artifacts')
    tail = {'unsupported_base64': 'AA=='} if fault == 'unsupported' else {
        'value': float('nan') if fault == 'nonfinite' else 'x' * (MAX_GENERIC_OMNI_PUBLIC_RESULT_BYTES + 1)}
    with pytest.raises(OmniPrivateWorkerProtocolError):
        publish(store, {'first': {'audio_base64': encoded(_wav_bytes(240))}, 'second': tail})
    assert store.get_reference('omni:publication-test:output:1') is None
    assert store.get('sha256:' + hashlib.sha256(_wav_bytes(240)).hexdigest()) is None


@pytest.mark.parametrize('fault', ['header_only', 'short_payload', 'zero_frames', 'misaligned'])
def test_invalid_pcm_never_becomes_generated_media(tmp_path, fault):
    content = _wav_bytes(240)
    if fault == 'header_only':
        content = content[:44]
    elif fault == 'short_payload':
        content = content[:-2]
    elif fault == 'zero_frames':
        content = _wav_bytes(0)
    else:
        content = bytearray(content[:-1])
        struct.pack_into('<I', content, 4, len(content) - 8)
        struct.pack_into('<I', content, 40, len(content) - 44)
        content = bytes(content)
    store = ProductArtifactStore(tmp_path / 'artifacts')
    with pytest.raises(OmniPrivateWorkerProtocolError):
        publish(store, {'audio_base64': encoded(content)})
    assert store.get_reference('omni:publication-test:output:1') is None


@pytest.mark.parametrize('lost_response', [False, True])
def test_later_write_failure_preserves_shared_bytes_and_exact_existing_reference(tmp_path, monkeypatch, lost_response):
    store = ProductArtifactStore(tmp_path / 'artifacts')
    saved = publish(store, {'audio_base64': encoded(_wav_bytes(240))})
    shared = store.verify(saved['output']['audio_artifact_id'])
    store.remove_reference('omni:publication-test:output:1', expected_artifact_id=shared.artifact_id)
    ref = ProductArtifactReference(reference_id='shared-reference', artifact_id=shared.artifact_id,
        owner_kind='operation', owner_id='other-operation', purpose='keep', created_at_ns=1, retain_until_ns=None)
    store.ensure_reference(ref)
    original = store.ensure_reference

    def fail_second(reference):
        if reference.reference_id.endswith(':output:2'):
            if lost_response:
                original(reference)
            raise OSError('Injected reference write failure')
        return original(reference)

    monkeypatch.setattr(store, 'ensure_reference', fail_second)
    with pytest.raises(OSError):
        publish(store, {'first': {'audio_base64': encoded(_wav_bytes(240))},
            'second': {'audio_base64': encoded(_wav_bytes(241))}})
    assert store.get_reference('omni:publication-test:output:1') is None
    assert store.get_reference('shared-reference') == ref
    assert store.verify(shared.artifact_id) == shared
    assert store.get_reference('omni:publication-test:output:2') is None
    assert store.get('sha256:' + hashlib.sha256(_wav_bytes(241)).hexdigest()) is None
    monkeypatch.setattr(store, 'ensure_reference', original)
    recovered = publish(store, {'first': {'audio_base64': encoded(_wav_bytes(240))},
        'second': {'audio_base64': encoded(_wav_bytes(241))}})
    assert len(recovered['artifacts']) == 2
    assert store.get_reference('shared-reference') == ref


def test_valid_audio_publication_replay_keeps_exact_receipt(tmp_path):
    store = ProductArtifactStore(tmp_path / 'artifacts')
    request = {'audio_base64': encoded(_wav_bytes(240))}
    first = publish(store, request)
    assert publish(store, request) == first
    assert first['artifacts'][0]['metadata']['duration_seconds'] == pytest.approx(240 / 16000)
