"""Immutable, bounded evidence for reviewers of a completed nested assignment.

The nested runtime validates the join before calling this projector. This module
adds no authority, dispatch, queue, mutable cache, or reconstructed model history.
"""
import hashlib
import json

from .execution_archive_sources import ExecutionSourceReader
from .harness_artifacts import ImmutableHarnessArtifact
from .mediated_model_tools import read_chat_outcome
from .model_provider import ModelExecutionResult
from .workflow_evidence_verification import mediated_turn, require

EVIDENCE_LIMIT = 128 * 1024
_IDENTITY = ('operation_id', 'workload_id', 'capsule_id', 'role', 'routing_phase', 'attempt')
_RETURN = ('suspension_evidence_sha256', 'child_completion', 'continuation_completed',
           'continuation_operation_id')
_OPTIONS = ('capsule_id', 'capsule_kind', 'parent_capsule_id', 'model_route_ref',
            'capability_ids', 'can_create_children', 'max_descendant_depth',
            'workflow_id', 'owner_capsule_id', 'run_id', 'command_id', 'policy')


_FAILED = 'Nested lifecycle evidence failed verification'


def _require(condition):
    require(condition, _FAILED)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False).encode('utf-8')


def _reference(event):
    return {key: getattr(event, key) for key in ('stream_id', 'event_id', 'event_hash')}


def receipt_binding(receipt):
    return {**{key: receipt[key] for key in _IDENTITY},
            'output_sha256': receipt['artifact']['sha256'],
            'nested_return': {key: receipt['nested_return'][key] for key in _RETURN}}


def read_lifecycle_evidence(receipt, read_artifact):
    """Verify the new evidence artifact and exact output binding; legacy is absent."""
    nested = receipt.get('nested_return')
    if not isinstance(nested, dict) or 'evidence' not in nested:
        return None
    artifact = ImmutableHarnessArtifact(**nested['evidence'])
    _require(0 < artifact.size_bytes <= EVIDENCE_LIMIT)
    raw = read_artifact(artifact.as_dict()).encode('utf-8')
    _require(len(raw) == artifact.size_bytes and hashlib.sha256(raw).hexdigest() == artifact.sha256)
    value = json.loads(raw)
    _require(type(value) is dict and set(value) == {
        'schema_version', 'instruction_authority', 'binding', 'first_segment', 'wait',
        'child_workflow', 'continuation', 'coverage'})
    _require(type(value['schema_version']) is int and value['schema_version'] == 1
             and value['instruction_authority'] is False
             and value['binding'] == receipt_binding(receipt) and _canonical(value) == raw)
    return artifact.sha256, value


def _model_trace(fabric, operation_id, workload_id, attempt, request_id, completed, original_digest=None):
    """Follow one outcome's indexed receipt hashes; never scan sibling workloads."""
    stream = fabric._operation_authority(operation_id).stream_id
    rows = fabric.event_store.read_correlation(stream, 'model-tools/' + request_id, limit=512)
    final, coverage = mediated_turn(rows, _FAILED)
    if final is None:
        return {'coverage': coverage, 'calls': []}
    outcome = read_chat_outcome(final, fabric.artifact_store, fabric.event_store, legacy_bound=1024 * 1024)
    source = {**outcome.final_result.as_dict(), 'request_id': request_id}
    _require(outcome.run_id == request_id and completed.request_id == request_id)
    if original_digest is None:
        _require(completed.as_dict() == source)
    else:
        _require(original_digest == hashlib.sha256(_canonical(source)).hexdigest()
                 and completed.as_dict() == {**source, 'content': completed.content})
    calls = []
    for receipt in outcome.tool_receipts:
        terminal = fabric.event_store.read_event_by_hash(stream, receipt.terminal_event_hash)
        _require(terminal is not None)
        # Reuse the archive's exact preparation/terminal validation. Each lookup
        # is bounded to one invocation (at most eight events), at most 64 calls.
        reader = ExecutionSourceReader(fabric.event_store, fabric.artifact_store)
        if terminal.payload.get('decision') == 'deny' and len(reader._correlation(terminal)) == 1:
            actual = reader._input_rejection(terminal)
            _require({**actual.as_dict(), 'replayed': receipt.replayed} == receipt.as_dict()
                     and actual.operation_id == operation_id
                     and actual.workload_id == workload_id and actual.workload_attempt == attempt
                     and terminal.sequence < final.sequence)
            calls.append({'tool_id': None, 'status': actual.status,
                          'error_code': actual.error_code, 'coordination_options': {},
                          'invocation_sha256': actual.invocation_sha256,
                          'prepared': None, 'terminal': _reference(terminal)})
            continue
        prepared, invocation, actual = reader._tool(terminal)
        _require(actual is not None and
                 {**actual.as_dict(), 'replayed': receipt.replayed} == receipt.as_dict()
                 and invocation.operation_id == operation_id
                 and invocation.workload_id == workload_id and invocation.workload_attempt == attempt
                 and terminal.sequence < final.sequence)
        options = {key: value for key, value in invocation.as_dict()['arguments'].items()
                   if key in _OPTIONS} if invocation.tool_id.startswith('application.orchestrators.') else {}
        calls.append({'tool_id': invocation.tool_id, 'status': actual.status,
                      'error_code': actual.error_code, 'coordination_options': options,
                      'invocation_sha256': actual.invocation_sha256,
                      'prepared': _reference(prepared), 'terminal': _reference(terminal)})
    return {'coverage': 'complete_ar_mediated_outcome', 'outcome': _reference(final),
            'outcome_sha256': final.payload['outcome_sha256'], 'calls': calls}


def build_lifecycle_evidence(nested, child, wait, notice, completed, task, receipt):
    """Package facts only after resolve_wait has verified ownership and cleanup."""
    fabric = nested.fabric
    original_ref = wait.payload['original_model_completed']
    original = fabric.event_store.read_event(original_ref['stream_id'], original_ref['event_id'])
    _require(original is not None and _reference(original) == original_ref)
    original_result = ModelExecutionResult.from_dict(original.payload['result'])
    continuation_result = ModelExecutionResult.from_dict(completed.payload['result'])
    authority = fabric._operation_authority(receipt['operation_id'])
    transitions = fabric.event_store.read_stream_events_by_type(
        authority.stream_id, 'operation_graph.workload_transitioned',
        after_sequence=wait.sequence, limit=1000)
    suspended = [event for event in transitions if event.payload.get('workload_id') == receipt['workload_id']
                 and event.payload.get('expected_workload_attempt') == receipt['attempt']
                 and event.payload.get('state') == 'waiting_children'
                 and event.payload.get('suspension_evidence_sha256') == wait.event_hash]
    _require(len(suspended) == 1 and wait.sequence < suspended[0].sequence)
    continuation_id = receipt['nested_return']['continuation_operation_id']
    continuation = fabric._operation_authority(continuation_id).snapshot()
    work, = continuation.workloads
    child_operation = notice.as_dict()['completion']['current_operation_id']
    repetitions = []
    if 'repeat' in child:
        series = nested.controller._journal(child['workflow_id']).snapshot()
        for run in nested.runtime.repetitions.children(series):
            completion = nested.runtime.completion(run['workflow_id'])
            _require(completion is not None and completion['status'] == 'accepted'
                     and nested.runtime.completion_owner_released(run['workflow_id']))
            repetitions.append({'workflow_id': run['workflow_id'], 'completion': completion,
                'outputs': fabric._operation_outputs(completion['current_operation_id'])})
        _require(len(repetitions) == child['repeat']['count'])
        child_outputs = {}
    else:
        child_outputs = fabric._operation_outputs(child_operation)
    value = {
        'schema_version': 1, 'instruction_authority': False, 'binding': receipt_binding(receipt),
        'coverage': 'Canonical host handoff and AR-mediated calls. Coordination options only; '
                    'CLI-internal actions are not observed by this record.',
        'first_segment': {'completed': original_ref, 'content': original_result.content,
                          'provider_id': original_result.provider_id,
                          'observed_model': original_result.observed_model,
                          'tools': _model_trace(fabric, receipt['operation_id'], receipt['workload_id'],
                                               receipt['attempt'], original_result.request_id, original_result,
                                               original.payload.get("original_result_sha256"))},
        'wait': {'prepared': _reference(wait), 'suspended': _reference(suspended[0]),
                 'original_request_sha256': task.original_request_sha256,
                 'task_continuation_sha256': task.sha256()},
        'child_workflow': {'workflow_id': child['workflow_id'], 'owner_capsule_id': child['owner_capsule_id'],
                           'policy': child['policy'], 'original_workloads': child['original_workloads'],
                           'completion': notice.as_dict(), 'outputs': child_outputs,
                           **({'repetitions': repetitions} if repetitions else {})},
        'continuation': {'completed': _reference(completed), 'request_id': continuation_result.request_id,
                         'task_continuation_sha256': task.sha256(),
                         'tools': _model_trace(fabric, continuation_id, work.workload_id, work.attempt,
                                              continuation_result.request_id, continuation_result,
                                              completed.payload.get("original_result_sha256"))},
    }
    raw = _canonical(value)
    _require(len(raw) <= EVIDENCE_LIMIT)
    return fabric.artifact_store.put_bytes(raw, media_type='application/json').as_dict()
