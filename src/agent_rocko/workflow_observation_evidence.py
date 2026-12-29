"""Output-bound, selected host observations for an authorized reviewer dependency.

Never fetch live data or follow references supplied in the worker's answer.
Arbitrary tool bodies and CLI-internal actions are deliberately not published.
"""
from collections.abc import Mapping
import hashlib
import json

from .execution_archive_sources import ExecutionSourceReader
from .harness_artifacts import ImmutableHarnessArtifact
from .mediated_model_tools import MediatedModelToolTurnOutcome
from .recorded_model_identity import _output_record
from .workflow_evidence_verification import mediated_turn, require

EVIDENCE_LIMIT = 128 * 1024
_TOOLS = frozenset({('application.resources.read', '1.1.1')})
_SKILL_TOOL = 'application.orchestrators.read'
_SKILL_TOOLS = frozenset({_SKILL_TOOL, 'application.orchestrators.read.review-observe'})
_SKILL_ACTIONS = frozenset({'skill_suite_run', 'skill_artifact_state', 'skill_candidate'})
# Exact copy of learned_artifact_authority.LEARNED_ARTIFACT_STATUSES.
_STATUSES = frozenset({'shadow', 'qualified', 'canary', 'active', 'inactive', 'rejected', 'rolled_back'})
_SUITE_KEYS = frozenset({'found', 'action', 'run_id', 'artifact_id', 'model_route_ref', 'content_sha256',
                         'run_sha256', 'gate', 'evaluation', 'cases'})
_STATE_KEYS = frozenset({'found', 'action', 'artifact_id', 'status', 'baseline_artifact_id', 'proposer_id',
                         'content_sha256', 'evaluation_sha256', 'qualification', 'canary', 'current_publication'})
_LIST_KEYS = frozenset({'schema_version', 'candidates', 'next_after_package_id', 'pending_cleanup_count',
                        'retained_count', 'retained_limit', 'legacy_index_complete', 'query',
                        'instructions_included', 'retention'})
_DELETED_KEYS = frozenset({'schema_version', 'candidates', 'deleted', 'cleanup_complete', 'package_id',
                           'package_sha256'})
_ENTRY_KEYS = frozenset({'package_id', 'package_sha256', 'name', 'description', 'archived',
                         'qualification_performed', 'activation_performed', 'content_verified'})
_INSPECT_KEYS = _ENTRY_KEYS | {'instructions', 'metadata_json', 'files'}
_PENDING_KEYS = frozenset({'package_id', 'archived', 'name', 'description', 'package_sha256', 'cleanup_pending'})


class _UnsupportedShape(ValueError):
    pass


def _shape(condition):
    if not condition:
        raise _UnsupportedShape('Unsupported saved GPU observation shape')


_FAILED = 'Workflow observation evidence failed verification'


def _require(condition):
    require(condition, _FAILED)


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def _gpu(value):
    """Project only the existing hardware reader's bounded GPU capacity fields."""
    from .hardware_setup import MAX_DEVICES
    _shape(type(value) is dict and set(value) == {
                 'state', 'source', 'scope', 'observed_at_ns', 'reason', 'devices'}
             and value.get('state') in {'available', 'unavailable'}
             and value.get('source') == 'nvidia-smi'
             and value.get('scope') == 'visible_nvidia_devices'
             and type(value.get('devices')) is list and len(value['devices']) <= MAX_DEVICES)
    observed = value.get('observed_at_ns')
    _shape(observed is None or type(observed) is int and observed > 0)
    _shape((value['state'] == 'available' and observed is not None)
             or (value['state'] == 'unavailable' and not value['devices']))
    result = {key: value[key] for key in ('state', 'source', 'scope', 'observed_at_ns')}
    result['devices'] = []
    for row in value['devices']:
        _shape(type(row) is dict and set(row) == {'id', 'name', 'vram_free_bytes', 'vram_total_bytes'})
        item = {key: row.get(key) for key in ('id', 'name', 'vram_free_bytes', 'vram_total_bytes')}
        _shape(all(type(item[key]) is str and 0 < len(item[key].encode('utf-8')) <= 256
                     for key in ('id', 'name'))
                 and type(item['vram_free_bytes']) is int
                 and type(item['vram_total_bytes']) is int
                 and 0 <= item['vram_free_bytes'] <= item['vram_total_bytes'] <= 2**53 - 1)
        result['devices'].append(item)
    _shape(len({row['id'] for row in result['devices']}) == len(result['devices']))
    return result


def _skill_action(invocation):
    """The published skill action name, or None; payload fields stay unpublished."""
    arguments = invocation.arguments
    if invocation.tool_id not in _SKILL_TOOLS or not isinstance(arguments, Mapping):
        return None
    if set(arguments) - {'payload', 'deadline_seconds'}:
        return None
    payload = arguments.get('payload')
    action = payload.get('action') if isinstance(payload, Mapping) else None
    return action if isinstance(action, str) and action in _SKILL_ACTIONS else None


def _skill_status(value):
    _shape(isinstance(value, str) and value in _STATUSES)


def _skill_entry(row):
    _shape(type(row) is dict and set(row) in (_ENTRY_KEYS, _INSPECT_KEYS, _PENDING_KEYS))
    _shape(isinstance(row['description'], str) and len(row['description']) <= 1024)
    if 'instructions' in row:
        _shape(isinstance(row['instructions'], str) and len(row['instructions']) <= 16384
               and isinstance(row['metadata_json'], str))
        try:
            size = len(row['metadata_json'].encode('utf-8'))
        except UnicodeEncodeError:
            raise _UnsupportedShape('Unsupported saved skill observation shape') from None
        _shape(size <= 16384)


def _skill(action, body):
    """Validate one skill host-truth body; nothing from it is published."""
    _shape(type(body) is dict)
    if action == 'skill_candidate':
        _shape(set(body) in (_LIST_KEYS, _DELETED_KEYS) and type(body['schema_version']) is int
               and type(body['candidates']) is list and len(body['candidates']) <= 16)
        for row in body['candidates']:
            _skill_entry(row)
        return
    if body.get('found') is False:
        _shape(set(body) == {'found', 'status'} and body['status'] == 'not_found')
        return
    _shape(body.get('found') is True)
    if 'status' in body:
        _skill_status(body['status'])
    _shape(set(body) == (_SUITE_KEYS if action == 'skill_suite_run' else _STATE_KEYS)
           and body['action'] == action)


def _hardware_arguments(arguments):
    from .mediated_application_services import MAX_APPLICATION_SERVICE_TOOL_DEADLINE_SECONDS
    if (not isinstance(arguments, Mapping) or set(arguments) - {'payload', 'deadline_seconds'}
            or arguments.get('payload') != {'action': 'hardware'}):
        return False
    deadline = arguments.get('deadline_seconds')
    return ('deadline_seconds' not in arguments or type(deadline) is int
            and 1 <= deadline <= MAX_APPLICATION_SERVICE_TOOL_DEADLINE_SECONDS)


def observation_evidence(fabric, receipt, *, observed_outputs=None, include_execution_deadline=False):
    """Caller must first authorize this exact completed workflow dependency."""
    _require(receipt.get('role') == 'worker' and 'nested_return' not in receipt
             and receipt.get('routing_phase') != 'operation.public-research.worker')
    _, completed, completion = _output_record(fabric, receipt, observed_outputs=observed_outputs)
    start, end = completed.get('started_at_ns'), completed.get('completed_at_ns')
    _require(type(start) is int and type(end) is int and 0 < start <= end)
    request_id = completed['request_id']
    value = {
        'schema_version': 1, 'instruction_authority': False,
        'binding': {key: receipt[key] for key in (
            'operation_id', 'workload_id', 'capsule_id', 'attempt', 'model_result_sha256')},
        'output_artifact_sha256': receipt['artifact']['sha256'],
        'final_model_request_interval': {
            'started_at_ns': start, 'completed_at_ns': end,
            'basis': 'host_observed_final_model_request_only',
            'completion_event_hash': completion.event_hash,
        },
        'coverage': 'no_ar_mediated_outcome', 'tool_receipt_count': 0,
        'eligible_receipt_count': 0, 'unpublished_tool_receipt_count': 0, 'observations': [],
    }
    stream = fabric._operation_authority(receipt['operation_id']).stream_id
    rows = fabric.event_store.read_correlation(stream, 'model-tools/' + request_id, limit=512)
    final, coverage = mediated_turn(rows, _FAILED)
    if final is None:
        value['coverage'] = coverage
    else:
        reference = ImmutableHarnessArtifact(**final.payload['outcome_artifact'])
        _require(reference.size_bytes <= 1024 * 1024)
        raw = fabric.artifact_store.read(reference)
        _require(hashlib.sha256(raw).hexdigest() == reference.sha256 == final.payload['outcome_sha256'])
        outcome = MediatedModelToolTurnOutcome.from_dict(json.loads(raw))
        _require(outcome.run_id == request_id and completed == {
            **outcome.final_result.as_dict(), 'request_id': request_id})
        value.update(coverage='selected_allowlisted_host_observations',
                     outcome_sha256=reference.sha256, tool_receipt_count=len(outcome.tool_receipts))
        for actual in outcome.tool_receipts:
            terminal = fabric.event_store.read_event_by_hash(stream, actual.terminal_event_hash)
            _require(terminal is not None and terminal.sequence < final.sequence
                     and actual.operation_id == receipt['operation_id']
                     and actual.workload_id == receipt['workload_id']
                     and actual.workload_attempt == receipt['attempt'])
            # Match nested_workflow_evidence and workflow_public_source_evidence: bound each
            # invocation lookup independently (at most 8 events) so workers with >16 mediated
            # tool receipts do not exhaust a single shared ExecutionReadBudget.
            reader = ExecutionSourceReader(fabric.event_store, fabric.artifact_store)
            # Input rejections before approval_required have a single terminal event
            # and no prepared invocation; denied approval_required calls carry two
            # events (approval_required + failed) verified by reader._tool(terminal).
            if (actual.prepared_event_hash is None
                    and terminal.payload.get('decision') == 'deny'
                    and len(reader._correlation(terminal)) == 1):
                checked = reader._input_rejection(terminal)
                _require({**checked.as_dict(), 'replayed': actual.replayed} == actual.as_dict())
                value['unpublished_tool_receipt_count'] += 1
                continue
            _, invocation, checked = reader._tool(terminal)
            _require(checked is not None
                     and {**checked.as_dict(), 'replayed': actual.replayed} == actual.as_dict()
                     and invocation.operation_id == actual.operation_id == receipt['operation_id']
                     and invocation.workload_id == actual.workload_id == receipt['workload_id']
                     and invocation.workload_attempt == actual.workload_attempt == receipt['attempt'])
            # The saved invocation has already passed its tool schema. An
            # optional execution deadline does not change the observed action.
            # Keep unknown envelope fields and every other payload unpublished.
            skill = _skill_action(invocation)
            if skill is None and ((invocation.tool_id, invocation.tool_version) not in _TOOLS
                    or not (_hardware_arguments(invocation.arguments) if include_execution_deadline
                            else invocation.arguments == {'payload': {'action': 'hardware'}})):
                value['unpublished_tool_receipt_count'] += 1
                continue
            observation = {
                'tool_id': invocation.tool_id, 'tool_version': invocation.tool_version,
                'invocation_sha256': actual.invocation_sha256,
                'terminal_event_hash': actual.terminal_event_hash,
                'terminal_sequence': terminal.sequence,
                'observed_at_ns': terminal.occurred_at_ns,
                'status': actual.status, 'error_code': actual.error_code,
            }
            value['eligible_receipt_count'] += 1
            if actual.status != 'succeeded':
                value['observations'].append(observation)
                continue
            artifact = actual.result_artifact
            _require(artifact is not None and artifact.size_bytes <= 64 * 1024)
            raw = fabric.artifact_store.read(artifact)
            _require(hashlib.sha256(raw).hexdigest() == artifact.sha256)
            result = json.loads(raw)
            if skill is not None:
                observation['result_artifact_sha256'] = artifact.sha256
                observation['action'] = skill
                # The mediator records a completed call even when it refuses the reply for size.
                if (type(result) is dict and set(result) == {'ok', 'status', 'error'}
                        and result['ok'] is False and result['status'] == 413
                        and type(result['error']) is dict
                        and result['error'].get('code') == 'tool.response_too_large'):
                    observation['projection'] = 'result_too_large'
                    value['observations'].append(observation)
                    continue
                _require(type(result) is dict and result.get('capability_id') == 'orchestrators.read'
                         and result.get('ok') is True)
                try:
                    _skill(skill, result.get('result'))
                except _UnsupportedShape:
                    observation['projection'] = 'unsupported_shape'
                else:
                    observation['projection'] = 'skill_host_truth_only'
                value['observations'].append(observation)
                continue
            _require(result.get('capability_id') == 'resources.read' and result.get('ok') is True
                     and type(result.get('result')) is dict)
            observation['result_artifact_sha256'] = artifact.sha256
            try:
                gpu = _gpu(result['result'].get('gpu'))
            except _UnsupportedShape:
                observation['projection'] = 'unsupported_shape'
            else:
                observation.update(projection='gpu_capacity_only', gpu=gpu)
            value['observations'].append(observation)
        value['observations'].sort(key=lambda item: item['terminal_sequence'])
    raw = _canonical(value)
    if len(raw) > EVIDENCE_LIMIT:
        from .harness_reportable_errors import HarnessReportableError  # Source281
        raise HarnessReportableError('observation_evidence_over_bound', bytes=len(raw), limit=EVIDENCE_LIMIT)
    artifact = fabric.artifact_store.put_bytes(raw, media_type='application/json')
    return artifact.sha256, value
