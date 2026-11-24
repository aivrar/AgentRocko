"""Large render receipts retain bounded exact delivery facts, never approval."""
from copy import deepcopy
import json

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    CURRENT_CONTEXT_VERSION, create_projection, digest, encoded, media_type,
    read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message


def _response(state='completed'):
    artifact = dict(artifact_id='sha256:' + 'a' * 64, sha256='a' * 64,
        size_bytes=14773776, media_type='video/mp4', producer='agent-rocko.vme.render',
        operation_id='render-1', job_id='vme-render:render-1')
    operation = dict(schema_version=1, capability_id='vme.render', action='render',
        operation_id='render-1', state=state, project_revision=4, project_sha256='b' * 64,
        revision=6, updated_at_ns=12345, result=None, plan_descriptor={'details': 'x' * 12000})
    if state == 'completed':
        operation['result'] = dict(operation_id='render-1', output_artifact=artifact,
            project=dict(revision=4, sha256='b' * 64), technical_validation={'valid': True},
            perceptual_review={'status': 'not_run'}, processing_receipt_artifact_id='sha256:' + 'c' * 64)
    return dict(ok=True, status=200, capability_id='vme.render', result={'operation': operation})


def _project(tmp_path, responses, *, version=None, names=None, status='succeeded', budget=4500):
    messages = [ModelMessage('system', 'Exact owner constraints ' + 'x' * 1000)]
    for index, response in enumerate(responses):
        call = ModelToolCall('render-' + str(index),
            names[index] if names else 'application_vme_render_observe', {})
        messages.extend([ModelMessage('assistant', '', (call,)), _message(call, response, status=status)])
    latest = ModelToolCall('latest', 'fixture_read', {})
    messages.extend([ModelMessage('assistant', '', (latest,)), _message(latest, {'text': 'latest exact read'})])
    version = CURRENT_CONTEXT_VERSION if version is None else version
    store = ImmutableHarnessArtifactStore(tmp_path)
    projection = create_projection(store, messages, 1, budget, version=version)
    result = validate_projection(store, projection, messages=messages, base_count=1, version=version)
    receipts = [r for m in result if m.role == 'assistant' and not m.tool_calls
                for r in json.loads(m.content).get('archived_tool_exchange', [])]
    return store, projection, messages, result, receipts


def test_render_delivery_survives_rollover_without_recalling_plan_or_claiming_review(tmp_path):
    store, saved, source, result, receipts = _project(tmp_path, [_response()])
    observed = receipts[0]['observed_completion']
    assert observed['state'] == 'completed' and observed['project_revision'] == 4
    assert observed['result']['output_artifact']['artifact_id'] == 'sha256:' + 'a' * 64
    assert observed['result']['technical_validation'] == {'valid': True}
    assert observed['result']['perceptual_review'] == {'status': 'not_run'}
    assert 'plan_descriptor' not in observed and len(encoded(observed)) <= 2048
    assert result[:1] == source[:1] and result[-2:] == source[-2:]
    assert len(encoded([m.as_dict() for m in result])) <= 4500
    archived = validate_projection(store, saved, version=CURRENT_CONTEXT_VERSION)
    reference, exact = archived[1]
    assert json.loads(read_artifact(store, reference, version=CURRENT_CONTEXT_VERSION)) == exact
    assert json.loads(exact['content'])['tool_result'] == source[2].as_dict()


@pytest.mark.parametrize('problem', ['wrong_tool', 'wrong_capability', 'failed_call', 'wrong_operation',
    'wrong_producer', 'wrong_digest', 'wrong_revision', 'bad_validation', 'oversized_id'])
def test_unknown_or_inconsistent_results_never_gain_delivery_observations(tmp_path, problem):
    response = _response()
    operation = response['result']['operation']
    names, status = None, 'succeeded'
    if problem == 'wrong_tool':
        names = ['fixture_read']
    elif problem == 'wrong_capability':
        response['capability_id'] = 'other.read'
    elif problem == 'failed_call':
        status = 'failed'
    elif problem == 'wrong_operation':
        operation['result']['operation_id'] = 'someone-else'
    elif problem == 'wrong_producer':
        operation['result']['output_artifact']['producer'] = 'other'
    elif problem == 'wrong_digest':
        operation['result']['output_artifact']['artifact_id'] = 'sha256:' + 'd' * 64
    elif problem == 'wrong_revision':
        operation['result']['project']['revision'] = 3
    elif problem == 'bad_validation':
        operation['result']['technical_validation']['valid'] = 'yes'
    elif problem == 'oversized_id':
        operation['operation_id'] = 'x' * 257
    _, _, _, _, receipts = _project(tmp_path, [response], names=names, status=status)
    assert all('observed_completion' not in receipt for receipt in receipts)


def test_only_latest_exact_state_for_the_same_render_is_retained(tmp_path):
    _, _, _, _, receipts = _project(tmp_path, [_response('reserved'), _response()])
    observations = [r['observed_completion'] for r in receipts if 'observed_completion' in r]
    assert len(observations) == 1 and observations[0]['state'] == 'completed'
    _, _, _, _, pending = _project(tmp_path / 'pending', [_response('reserved')])
    assert pending[0]['observed_completion']['state'] == 'reserved'
    assert 'result' not in pending[0]['observed_completion']


def test_tampered_compact_output_is_rejected_even_when_rehashed(tmp_path):
    store, saved, source, _, _ = _project(tmp_path, [_response()])
    version = CURRENT_CONTEXT_VERSION
    rows = json.loads(read_artifact(store, saved['projection_artifact'], version=version))
    for row in rows:
        if row['role'] == 'assistant' and not row.get('tool_calls'):
            payload = json.loads(row['content'])
            for receipt in payload.get('archived_tool_exchange', []):
                if 'observed_completion' in receipt:
                    receipt['observed_completion']['result']['perceptual_review']['status'] = 'approved'
            row['content'] = encoded(payload).decode()
    changed = {**saved, 'projection_artifact': store.put_bytes(encoded(rows), media_type=media_type(version)).as_dict(),
               'projection_sha256': digest(rows)}
    with pytest.raises(ValueError, match='exact allowed replacements'):
        validate_projection(store, changed, messages=source, version=version)


def test_previous_context_versions_keep_render_results_archived_without_new_fields(tmp_path):
    for version in (16, 18, 19, 20, 21):
        _, _, _, _, receipts = _project(tmp_path / str(version), [deepcopy(_response())], version=version)
        assert all('observed_completion' not in r for r in receipts)


def test_short_root_render_log_stays_in_exact_archive_and_out_of_compact_facts(tmp_path):
    response = _response()
    response['result']['log_tail'] = 'Short synthetic process log: command/example/path'
    store, saved, source, _, receipts = _project(tmp_path, [response])
    assert 'log_tail' not in receipts[0]['observed_completion']
    reference, exact = validate_projection(store, saved, version=CURRENT_CONTEXT_VERSION)[1]
    assert json.loads(read_artifact(store, reference, version=CURRENT_CONTEXT_VERSION)) == exact
    assert json.loads(exact['content'])['tool_result'] == source[2].as_dict()


def test_current_profile_keeps_the_existing_short_workspace_test_log(tmp_path):
    from .test_context_completion_observations import _project as project_workspace, _receipts, _source
    messages, facts = _source()
    _, _, projected = project_workspace(tmp_path, messages, 8500, version=CURRENT_CONTEXT_VERSION)
    observation = next(r['observed_completion'] for r in _receipts(projected)
                       if r.get('observed_completion', {}).get('run_id') == 'run')
    assert observation == facts
