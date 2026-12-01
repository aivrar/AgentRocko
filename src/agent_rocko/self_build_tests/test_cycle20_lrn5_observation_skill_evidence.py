"""LRN5: observation_evidence publishes only the mediated skill orchestrators.read actions, strictly shaped.

No network, no model: the saved-receipt readers are replaced by small in-memory fakes and the PUBLIC
observation_evidence function is called directly.
"""
import hashlib
import json
from types import SimpleNamespace as NS
from unittest import mock

from agent_rocko import workflow_observation_evidence as mod

SUITE, STATE, CAND = 'skill_suite_run', 'skill_artifact_state', 'skill_candidate'
NOT_FOUND = {'found': False, 'status': 'not_found'}
SHA = 'a' * 64
SUITE_BODY = {'found': True, 'action': SUITE, 'run_id': 'r', 'artifact_id': 'a', 'model_route_ref': 'm',
              'content_sha256': SHA, 'run_sha256': SHA, 'gate': {}, 'evaluation': {}, 'cases': []}
STATE_BODY = {'found': True, 'action': STATE, 'artifact_id': 'a', 'status': 'shadow',
              'baseline_artifact_id': 'b', 'proposer_id': 'p', 'content_sha256': SHA,
              'evaluation_sha256': None, 'qualification': None, 'canary': {}, 'current_publication': None}
ENTRY = {'package_id': 'p', 'package_sha256': SHA, 'name': 'n', 'description': 'd', 'archived': False,
         'qualification_performed': False, 'activation_performed': False, 'content_verified': True}


def _inspect(**changes):
    return {**ENTRY, 'instructions': 'x', 'metadata_json': '{}', 'files': [], **changes}


def _candidate(*entries, **changes):
    return {'schema_version': 1, 'candidates': list(entries), 'next_after_package_id': None,
            'pending_cleanup_count': 0, 'retained_count': 1, 'retained_limit': 128,
            'legacy_index_complete': True, 'query': '', 'instructions_included': True,
            'retention': 'r', **changes}


GPU_BODY = {'state': 'unavailable', 'source': 'nvidia-smi', 'scope': 'visible_nvidia_devices',
            'observed_at_ns': None, 'reason': 'none', 'devices': []}


def _run(tool_id, version, arguments, envelope):
    store = {}

    def put(raw):
        digest = hashlib.sha256(raw).hexdigest()
        store[digest] = raw
        return NS(sha256=digest, size_bytes=len(raw))

    outcome_ref = put(b'{}')
    result_ref = put(json.dumps(envelope).encode())
    final_result = {'model': 'm', 'started_at_ns': 1, 'completed_at_ns': 2}
    completed = {**final_result, 'request_id': 'req'}
    invocation = NS(tool_id=tool_id, tool_version=version, arguments=arguments, operation_id='op',
                    workload_id='w', workload_attempt=1)
    checked = NS(as_dict=lambda: {'x': 1})
    actual = NS(terminal_event_hash='t', operation_id='op', workload_id='w', workload_attempt=1,
                prepared_event_hash='p', replayed=False, invocation_sha256='i', status='succeeded',
                error_code=None, result_artifact=result_ref,
                as_dict=lambda: {'x': 1, 'replayed': False})
    outcome = NS(run_id='req', final_result=NS(as_dict=lambda: final_result), tool_receipts=[actual])
    final = NS(sequence=2, payload={'outcome_artifact': {}, 'outcome_sha256': outcome_ref.sha256})
    fabric = NS(
        _operation_authority=lambda _op: NS(stream_id='s'),
        event_store=NS(read_correlation=lambda *a, **k: [],
                       read_event_by_hash=lambda *a: NS(sequence=1, occurred_at_ns=5)),
        artifact_store=NS(read=lambda ref: store[ref.sha256], put_bytes=lambda raw, media_type: put(raw)))
    reader = NS(_tool=lambda terminal: (None, invocation, checked))
    receipt = {'role': 'worker', 'operation_id': 'op', 'workload_id': 'w', 'capsule_id': 'c', 'attempt': 1,
               'model_result_sha256': SHA, 'artifact': {'sha256': SHA}}
    with mock.patch.object(mod, '_output_record', lambda *a, **k: (None, completed, NS(event_hash='e'))), \
            mock.patch.object(mod, 'mediated_turn', lambda rows, msg: (final, 'x')), \
            mock.patch.object(mod, 'ImmutableHarnessArtifact', lambda **kw: outcome_ref), \
            mock.patch.object(mod.MediatedModelToolTurnOutcome, 'from_dict', lambda raw: outcome), \
            mock.patch.object(mod, 'ExecutionSourceReader', lambda *a: reader):
        return mod.observation_evidence(fabric, receipt)[1]


def _skill(action, body, **arguments):
    payload = {'action': action, 'capsule_id': 'c', **arguments}
    value = _run('application.orchestrators.read', '1.0.0', {'payload': payload},
                 {'capability_id': 'orchestrators.read', 'ok': True, 'result': body})
    return value


def _projection(action, body):
    value = _skill(action, body)
    assert value['eligible_receipt_count'] == 1 and value['unpublished_tool_receipt_count'] == 0
    return value['observations'][0]['projection']


def test_published_skill_actions():
    assert _projection(SUITE, SUITE_BODY) == 'skill_host_truth_only'
    assert _projection(STATE, STATE_BODY) == 'skill_host_truth_only'
    assert _projection(CAND, _candidate(ENTRY)) == 'skill_host_truth_only'
    assert _projection(CAND, _candidate(_inspect(), instructions_included=True)) == 'skill_host_truth_only'
    for status in sorted(mod._STATUSES):
        assert _projection(STATE, {**STATE_BODY, 'status': status}) == 'skill_host_truth_only'


def test_other_orchestrator_action_unpublished():
    value = _run('application.orchestrators.read', '1.0.0', {'payload': {'action': 'workflows'}},
                 {'capability_id': 'orchestrators.read', 'ok': True, 'result': {}})
    assert value['eligible_receipt_count'] == 0 and value['unpublished_tool_receipt_count'] == 1
    assert value['observations'] == []


def test_gpu_receipt_unchanged():
    value = _run('application.resources.read', '1.1.1', {'payload': {'action': 'hardware'}},
                 {'capability_id': 'resources.read', 'ok': True, 'result': {'gpu': GPU_BODY}})
    observation = value['observations'][0]
    assert observation['projection'] == 'gpu_capacity_only'
    assert observation['gpu'] == {'state': 'unavailable', 'source': 'nvidia-smi',
                                  'scope': 'visible_nvidia_devices', 'observed_at_ns': None, 'devices': []}
    assert 'action' not in observation


def test_non_dict_bodies_are_unsupported_shape():
    for action in (SUITE, STATE, CAND):
        for body in ([], [1], 'text', None, 7):
            assert _projection(action, body) == 'unsupported_shape'


def test_status_is_exact_allowlist():
    for status in ('confidential', 'Shadow', 'not_found', '', ['shadow'], {'a': 1}, None, 1):
        assert _projection(STATE, {**STATE_BODY, 'status': status}) == 'unsupported_shape'
        assert _projection(SUITE, {**SUITE_BODY, 'status': status}) == 'unsupported_shape'
    assert _projection(SUITE, {**SUITE_BODY, 'status': 'shadow'}) == 'unsupported_shape'  # unknown key
    assert mod._STATUSES == frozenset({'shadow', 'qualified', 'canary', 'active', 'inactive', 'rejected',
                                       'rolled_back'})


def test_not_found_branch_is_strict():
    for action in (SUITE, STATE):
        assert _projection(action, NOT_FOUND) == 'skill_host_truth_only'
        for found in (0, 1, 'false', None, 'False'):
            assert _projection(action, {'found': found, 'status': 'not_found'}) == 'unsupported_shape'
        assert _projection(action, {'found': False, 'status': 'shadow'}) == 'unsupported_shape'
        assert _projection(action, {'found': False, 'status': 'not_found', 'x': 1}) == 'unsupported_shape'
        assert _projection(action, {'found': False}) == 'unsupported_shape'


def test_found_bodies_need_exact_keys():
    for action, body in ((SUITE, SUITE_BODY), (STATE, STATE_BODY)):
        assert _projection(action, {**body, 'found': 1}) == 'unsupported_shape'
        assert _projection(action, {**body, 'extra': 1}) == 'unsupported_shape'
        assert _projection(action, {k: v for k, v in body.items() if k != 'cases' and k != 'canary'}) \
            == 'unsupported_shape'
    assert _projection(SUITE, {**SUITE_BODY, 'status': 'confidential'}) == 'unsupported_shape'
    assert _projection(CAND, _candidate(ENTRY, extra=1)) == 'unsupported_shape'


def test_schema_version_is_an_exact_int():
    for version in (True, 1.0, '1', None):
        assert _projection(CAND, _candidate(ENTRY, schema_version=version)) == 'unsupported_shape'


def test_private_fields_are_bounded():
    assert _projection(CAND, _candidate(_inspect(instructions='x' * 300))) == 'skill_host_truth_only'
    assert _projection(CAND, _candidate(_inspect(instructions='x' * 16385))) == 'unsupported_shape'
    assert _projection(CAND, _candidate(ENTRY | {'description': 'd' * 1024})) == 'skill_host_truth_only'
    assert _projection(CAND, _candidate(ENTRY | {'description': 'd' * 1025})) == 'unsupported_shape'
    assert _projection(CAND, _candidate(ENTRY | {'description': 5})) == 'unsupported_shape'
    for metadata in ({}, [], None, 5):
        assert _projection(CAND, _candidate(_inspect(metadata_json=metadata))) == 'unsupported_shape'
    exact = 'é' * 8191 + 'ab'  # 2 * 8191 + 2 == 16384 UTF-8 bytes
    assert len(exact.encode('utf-8')) == 16384
    assert _projection(CAND, _candidate(_inspect(metadata_json=exact))) == 'skill_host_truth_only'
    assert _projection(CAND, _candidate(_inspect(metadata_json=exact + 'c'))) == 'unsupported_shape'
    over = 'é' * 8192 + 'a'  # 16385 bytes
    assert len(over.encode('utf-8')) == 16385
    assert _projection(CAND, _candidate(_inspect(metadata_json=over))) == 'unsupported_shape'
    assert _projection(CAND, _candidate(_inspect(metadata_json='\ud800'))) == 'unsupported_shape'


def test_private_fields_never_published():
    body = _candidate(_inspect(description='SECRET-D', instructions='SECRET-I', metadata_json='SECRET-M'))
    text = json.dumps(_skill(CAND, body), sort_keys=True)
    assert 'SECRET' not in text
