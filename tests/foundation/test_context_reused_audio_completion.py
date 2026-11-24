"""Current-operation delivery survives reuse of an immutable older manifest."""
import base64
from copy import deepcopy

import pytest

from agent_rocko.omni_generic_generation import import_generic_omni_result
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_context_creative_completions import _project
from .test_omni_application_services import _wav_bytes


def _reused(tmp_path, media_type='audio/x-wav'):
    store = ProductArtifactStore(tmp_path/'products')
    original = store.put_bytes(_wav_bytes(), media_type=media_type, producer='uploaded-voice')
    result = import_generic_omni_result(artifact_store=store,
        private_result={'audio_base64': base64.b64encode(_wav_bytes()).decode()},
        operation_id='new-variation', job_id='new-job', engine_id='audio_lab',
        worker_id='omni.audio_lab.current', mode='audio_to_audio',
        input_artifact_ids=(original.artifact_id,), created_at_ns=100)
    facts = result['artifact_technical_facts'][original.artifact_id]
    result['output'].update(duration_s=facts['duration_seconds'], sample_rate=facts['sample_rate_hz'])
    result['details'] = 'x' * 12000
    assert store.verify(original.artifact_id) == original
    return dict(ok=True, status=200, capability_id='omni.generate', result=result)


@pytest.mark.parametrize('media_type', ['audio/wav', 'audio/x-wav'])
def test_reused_audio_delivery_uses_current_reference_and_verified_facts(tmp_path, media_type):
    response = _reused(tmp_path, media_type)
    _, _, _, _, receipts = _project(tmp_path/'history', [response], names=['application_omni_generate'])
    observation = receipts[0]['observed_completion']
    assert observation['operation_id'] == 'new-variation'
    assert observation['artifact']['artifact_id'] == response['result']['output']['audio_artifact_id']
    assert observation['audio']['sample_rate_hz'] == 16000
    assert observation['weighted_runtime_qualified'] is False
    assert 'perceptual_review' not in observation


@pytest.mark.parametrize('problem', ['owner', 'purpose', 'artifact', 'reference', 'facts', 'duration', 'mime'])
def test_inconsistent_reuse_proof_keeps_exact_recall_without_completion(tmp_path, problem):
    response = deepcopy(_reused(tmp_path))
    result = response['result']
    reference = result['artifact_references'][0]
    facts = result['artifact_technical_facts'][result['output']['audio_artifact_id']]
    if problem == 'owner':
        reference['owner_id'] = 'another-operation'
    elif problem == 'purpose':
        reference['purpose'] = 'omni-input'
    elif problem == 'artifact':
        reference['artifact_id'] = 'sha256:' + 'b'*64
    elif problem == 'reference':
        reference['reference_id'] = 'omni:old-operation:output:1'
    elif problem == 'facts':
        facts['technical_validation'] = 'not_run'
    elif problem == 'duration':
        result['output']['duration_s'] = True
    elif problem == 'mime':
        result['artifacts'][0]['media_type'] = 'image/png'
    _, _, _, _, receipts = _project(tmp_path/'history', [response], names=['application_omni_generate'])
    assert all('observed_completion' not in row for row in receipts)


def test_saved_v28_projection_does_not_reinterpret_reuse(tmp_path):
    _, _, _, _, receipts = _project(tmp_path/'history', [_reused(tmp_path)],
        names=['application_omni_generate'], version=28)
    assert all('observed_completion' not in row for row in receipts)
