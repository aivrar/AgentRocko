"""Native audio delivery remains available as exact facts under context pressure."""
from copy import deepcopy
import json

import pytest

from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION, encoded, read_artifact, validate_projection
from .test_context_creative_completions import _project


def _audio_response():
    sha = 'a' * 64
    return dict(ok=True, status=200, capability_id='vme.audio', result=dict(
        operation_id='breeze-1',
        artifact=dict(artifact_id='sha256:' + sha, sha256=sha, size_bytes=529244,
                      producer='agent-rocko.vme.audiogen', operation_id='breeze-1', media_type='audio/wav'),
        plan=dict(backend='numpy', style_id='ambient_wind', duration_s=3, details='x' * 12000),
        technical_validation=dict(valid=True, sha256=sha, size_bytes=529244),
        perceptual_review=dict(status='not_run'), log_tail='Never copy process details into completion facts',
    ))


@pytest.mark.parametrize('operation_read', [False, True])
def test_audio_artifact_survives_rollover_without_a_result_recall_or_quality_claim(tmp_path, operation_read):
    response = _audio_response()
    if operation_read:
        response['result'] = dict(schema_version=1, capability_id='vme.audio', action='generate',
            operation_id='breeze-1', state='completed', result=response['result'])
    name = 'application_vme_audio_observe' if operation_read else 'application_vme_audio'
    store, saved, source, projected, receipts = _project(tmp_path, [response], names=[name])
    observed = receipts[0]['observed_completion']
    assert observed['artifact']['artifact_id'] == 'sha256:' + 'a' * 64
    assert observed['operation_id'] == 'breeze-1' and observed['state'] == 'completed'
    assert observed['plan'] == dict(backend='numpy', style_id='ambient_wind', duration_s=3)
    assert observed['technical_validation'] == {'valid': True}
    assert observed['perceptual_review'] == {'status': 'not_run'}
    assert 'details' not in str(observed) and 'log_tail' not in observed
    assert len(encoded([m.as_dict() for m in projected])) <= 4500
    assert projected[:1] == source[:1] and projected[-2:] == source[-2:]
    reference, exact = validate_projection(store, saved, version=CURRENT_CONTEXT_VERSION)[1]
    assert json.loads(read_artifact(store, reference, version=CURRENT_CONTEXT_VERSION)) == exact
    assert json.loads(exact['content'])['tool_result'] == source[2].as_dict()


@pytest.mark.parametrize('problem', [
    'wrong_tool', 'wrong_capability', 'failed_call', 'wrong_operation', 'wrong_producer',
    'wrong_digest', 'wrong_validation_size', 'false_validation', 'nonterminal_operation',
    'boolean_schema', 'invalid_duration', 'invalid_operation',
])
def test_inconsistent_audio_or_unrelated_tools_never_gain_delivery_facts(tmp_path, problem):
    response = _audio_response()
    names, status = ['application_vme_audio'], 'succeeded'
    body = response['result']
    if problem == 'wrong_tool':
        names = ['fixture_read']
    elif problem == 'wrong_capability':
        response['capability_id'] = 'other.read'
    elif problem == 'failed_call':
        status = 'failed'
    elif problem == 'wrong_operation':
        body['artifact']['operation_id'] = 'other-job'
    elif problem == 'wrong_producer':
        body['artifact']['producer'] = 'arbitrary-producer'
    elif problem == 'wrong_digest':
        body['artifact']['artifact_id'] = 'sha256:' + 'b' * 64
    elif problem == 'wrong_validation_size':
        body['technical_validation']['size_bytes'] = 42
    elif problem == 'false_validation':
        body['technical_validation']['valid'] = False
    elif problem == 'nonterminal_operation':
        response['result'] = dict(schema_version=1, capability_id='vme.audio', action='generate',
            operation_id='breeze-1', state='failed', result=body)
    elif problem == 'boolean_schema':
        response['result'] = dict(schema_version=True, capability_id='vme.audio', action='generate',
            operation_id='breeze-1', state='completed', result=body)
    elif problem == 'invalid_duration':
        body['plan']['duration_s'] = 0
    elif problem == 'invalid_operation':
        body['operation_id'] = body['artifact']['operation_id'] = '../breeze'
    _, _, _, _, receipts = _project(tmp_path, [response], names=names, status=status)
    assert all('observed_completion' not in r for r in receipts)


def test_audio_observation_does_not_change_saved_context_versions(tmp_path):
    for version in (22, 23):
        _, _, _, _, receipts = _project(tmp_path / str(version), [deepcopy(_audio_response())],
            names=['application_vme_audio'], version=version)
        assert all('observed_completion' not in r for r in receipts)


def test_tampered_audio_delivery_is_rejected_even_with_new_projection_hash(tmp_path):
    from agent_rocko.mediated_context_rollover import digest, media_type
    store, saved, source, _, _ = _project(tmp_path, [_audio_response()], names=['application_vme_audio'])
    rows = json.loads(read_artifact(store, saved['projection_artifact'], version=CURRENT_CONTEXT_VERSION))
    for row in rows:
        if row['role'] == 'assistant' and not row.get('tool_calls'):
            content = json.loads(row['content'])
            for receipt in content.get('archived_tool_exchange', []):
                if 'observed_completion' in receipt:
                    receipt['observed_completion']['artifact']['artifact_id'] = 'sha256:' + 'b' * 64
            row['content'] = encoded(content).decode()
    changed = dict(saved, projection_artifact=store.put_bytes(encoded(rows),
        media_type=media_type(CURRENT_CONTEXT_VERSION)).as_dict(), projection_sha256=digest(rows))
    with pytest.raises(ValueError, match='exact allowed replacements'):
        validate_projection(store, changed, messages=source, version=CURRENT_CONTEXT_VERSION)


@pytest.mark.parametrize('backend', ([], {}), ids=('array', 'object'))
@pytest.mark.parametrize('operation_read', (False, True))
def test_malformed_procedural_audio_backend_keeps_exact_recall_without_completion(
        tmp_path, backend, operation_read):
    response = _audio_response()
    response['result']['plan']['backend'] = deepcopy(backend)
    if operation_read:
        response['result'] = dict(schema_version=1, capability_id='vme.audio', action='generate',
            operation_id='breeze-1', state='completed', result=response['result'])
    name = 'application_vme_audio_observe' if operation_read else 'application_vme_audio'
    store, saved, source, projected, receipts = _project(tmp_path, [response], names=[name])
    assert all('observed_completion' not in receipt for receipt in receipts)
    assert projected[:1] == source[:1] and projected[-2:] == source[-2:]
    reference, exact = validate_projection(store, saved, version=CURRENT_CONTEXT_VERSION)[1]
    assert json.loads(read_artifact(store, reference, version=CURRENT_CONTEXT_VERSION)) == exact
    assert json.loads(exact['content'])['tool_result'] == source[2].as_dict()
