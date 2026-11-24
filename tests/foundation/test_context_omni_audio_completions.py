"""Exact neural audio delivery under context pressure, without false qualification."""
from copy import deepcopy
import json

import pytest

from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION, encoded, read_artifact, validate_projection
from .test_context_creative_completions import _project


def _response():
    sha = 'a' * 64
    result = dict(schema_version=1, operation_id='wind-1', job_id='aromni_1',
        engine_id='audio_lab', worker_id='omni.audio_lab.wind-1', mode='generate',
        private_fields_redacted=True, weighted_runtime_qualified=False,
        output=dict(audio_artifact_id='sha256:'+sha, duration_s=3.0, sample_rate=44100),
        artifacts=[dict(schema_version=1, artifact_id='sha256:'+sha, sha256=sha,
            size_bytes=529244, media_type='audio/wav', producer='agent-rocko.omni.audio_lab',
            operation_id='wind-1', job_id='omni:aromni_1',
            provenance=dict(engine_id='audio_lab', worker_id='omni.audio_lab.wind-1', mode='generate'),
            metadata=dict(artifact_kind='generated_audio', technical_validation='wave_header_parsed',
                          duration_seconds=3.0, sample_rate_hz=44100, channels=2))],
        details='x' * 12000)
    return dict(ok=True, status=200, capability_id='omni.generate', result=result)


@pytest.mark.parametrize('operation_read', (False, True))
def test_neural_audio_keeps_real_media_id_when_full_result_is_archived(tmp_path, operation_read):
    response = _response()
    if operation_read:
        result = response['result']
        response['result'] = dict(schema_version=1, capability_id='omni.generate', action='generate',
            state='completed', result=result, **{key:result[key] for key in
                ('operation_id','engine_id','job_id','worker_id','mode')})
    store, saved, source, projected, receipts = _project(tmp_path,[response],names=['application_omni_generate'])
    observed = receipts[0]['observed_completion']
    assert observed['artifact']['artifact_id']=='sha256:'+'a'*64
    assert observed['operation_id']=='wind-1' and observed['state']=='completed'
    assert observed['audio']==dict(duration_seconds=3.0,sample_rate_hz=44100,channels=2)
    assert observed['weighted_runtime_qualified'] is False
    assert observed['technical_validation']=='wave_header_parsed'
    assert 'perceptual_review' not in observed and 'details' not in str(observed)
    assert len(encoded([m.as_dict() for m in projected]))<=4500
    assert projected[:1]==source[:1] and projected[-2:]==source[-2:]
    exact = validate_projection(store,saved,version=CURRENT_CONTEXT_VERSION)[1]
    assert json.loads(read_artifact(store,exact[0],version=CURRENT_CONTEXT_VERSION))==exact[1]


@pytest.mark.parametrize('problem', ('tool','capability','failed','operation','job','producer','digest',
    'worker','mode','validation','duration','rate','ambiguous','nonterminal','boolean_schema'))
def test_wrong_or_inconsistent_neural_audio_never_becomes_a_completion(tmp_path, problem):
    response = _response()
    body = response['result']
    artifact = body['artifacts'][0]
    names,status = ['application_omni_generate'],'succeeded'
    if problem=='tool':
        names=['fixture_read']
    elif problem=='capability':
        response['capability_id']='other.read'
    elif problem=='failed':
        status='failed'
    elif problem=='operation':
        artifact['operation_id']='other-job'
    elif problem=='job':
        artifact['job_id']='omni:other-job'
    elif problem=='producer':
        artifact['producer']='agent-rocko.vme.audiogen'
    elif problem=='digest':
        artifact['artifact_id']='sha256:'+'b'*64
    elif problem=='worker':
        artifact['provenance']['worker_id']='other-worker'
    elif problem=='mode':
        artifact['provenance']['mode']='unconditional'
    elif problem=='validation':
        artifact['metadata']['technical_validation']='not_run'
    elif problem=='duration':
        body['output']['duration_s']=True
    elif problem=='rate':
        body['output']['sample_rate']=48000
    elif problem=='ambiguous':
        body['artifacts'].append(deepcopy(artifact))
    elif problem=='boolean_schema':
        body['schema_version']=True
    elif problem=='nonterminal':
        response['result']=dict(capability_id='omni.generate',schema_version=1,action='generate',
            state='indeterminate',result=body,**{key:body[key] for key in
                ('operation_id','engine_id','job_id','worker_id','mode')})
    _,_,_,_,receipts=_project(tmp_path,[response],names=names,status=status)
    assert all('observed_completion' not in r for r in receipts)


def test_saved_v24_neural_audio_projection_is_not_reinterpreted(tmp_path):
    _,_,_,_,receipts=_project(tmp_path,[_response()],names=['application_omni_generate'],version=24)
    assert all('observed_completion' not in r for r in receipts)


def test_neural_audio_projection_tampering_fails_even_with_rehashed_envelope(tmp_path):
    from agent_rocko.mediated_context_rollover import digest, media_type
    store,saved,source,_,_=_project(tmp_path,[_response()],names=['application_omni_generate'])
    rows=json.loads(read_artifact(store,saved['projection_artifact'],version=CURRENT_CONTEXT_VERSION))
    for row in rows:
        if row['role']=='assistant' and not row.get('tool_calls'):
            content=json.loads(row['content'])
            for receipt in content.get('archived_tool_exchange',[]):
                if 'observed_completion' in receipt:
                    receipt['observed_completion']['artifact']['artifact_id']='sha256:'+'b'*64
            row['content']=encoded(content).decode()
    changed=dict(saved,projection_artifact=store.put_bytes(encoded(rows),
        media_type=media_type(CURRENT_CONTEXT_VERSION)).as_dict(),projection_sha256=digest(rows))
    with pytest.raises(ValueError,match='exact allowed replacements'):
        validate_projection(store,changed,messages=source,version=CURRENT_CONTEXT_VERSION)


@pytest.mark.parametrize('mode', ([], {}), ids=('array', 'object'))
@pytest.mark.parametrize('operation_read', (False, True))
@pytest.mark.parametrize('tool_name', ('application_omni_generate', 'fixture_read'))
def test_malformed_omni_audio_mode_keeps_exact_recall_without_completion(
        tmp_path, mode, operation_read, tool_name):
    response = _response()
    body = response['result']
    body['mode'] = deepcopy(mode)
    body['artifacts'][0]['provenance']['mode'] = deepcopy(mode)
    if operation_read:
        response['result'] = dict(schema_version=1, capability_id='omni.generate',
            action='generate', state='completed', result=body,
            **{key: body[key] for key in ('operation_id', 'engine_id', 'job_id', 'worker_id', 'mode')})
    store, saved, source, projected, receipts = _project(tmp_path, [response], names=[tool_name])
    assert all('observed_completion' not in receipt for receipt in receipts)
    assert projected[:1] == source[:1] and projected[-2:] == source[-2:]
    reference, exact = validate_projection(store, saved, version=CURRENT_CONTEXT_VERSION)[1]
    assert json.loads(read_artifact(store, reference, version=CURRENT_CONTEXT_VERSION)) == exact
    assert json.loads(exact['content'])['tool_result'] == source[2].as_dict()
