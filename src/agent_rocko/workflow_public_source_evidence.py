"""Bounded public evidence from a dependency's canonical tool receipts.

No live fetch, history search, worker-supplied reference, or additional authority.
Call only for an already authorized workflow dependency.
"""
import hashlib
import json

from .execution_archive_sources import ExecutionSourceReader
from .harness_artifacts import ImmutableHarnessArtifact
from .mediated_model_tools import MediatedModelToolTurnOutcome
from .mediated_tool_contracts import MediatedToolReceipt
from .recorded_model_identity import _output_record

EVIDENCE_LIMIT = 128 * 1024
_TOOLS = {('web.read_page', '1.0.0'), ('web.search', '1.1.0')}


def _require(condition):
    if not condition:
        raise ValueError('Public source evidence failed verification')


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def public_source_evidence(fabric, receipt, *, include_failure_details=False,
                           workflow_context=None, owner_capsule_id=None):
    """Bind the exact answer and its observed public results in one citation."""
    if workflow_context is not None:
        from .workflow_public_repair_evidence import repair_source_evidence
        return repair_source_evidence(fabric, receipt, workflow_context, owner_capsule_id)
    _require(receipt['role'] == 'worker'
             and receipt['routing_phase'] == 'operation.public-research.worker'
             and 'nested_return' not in receipt)
    _, completed, completion = _output_record(fabric, receipt)
    request_id = completed['request_id']
    stream = fabric._operation_authority(receipt['operation_id']).stream_id
    rows = fabric.event_store.read_correlation(stream, 'model-tools/' + request_id, limit=512)
    finals = [event for event in rows if event.event_type == 'mediated_model_turn.completed']
    value = {
        'schema_version': 2 if include_failure_details else 1, 'instruction_authority': False,
        'binding': {key: receipt[key] for key in (
            'operation_id', 'workload_id', 'capsule_id', 'attempt', 'model_result_sha256')},
        'output_artifact_sha256': receipt['artifact']['sha256'],
        'coverage': 'no_ar_mediated_outcome', 'sources': [],
    }
    if not finals:
        _require(not rows)
    else:
        _require(len(finals) == 1)
        final = finals[0]
        reference = ImmutableHarnessArtifact(**final.payload['outcome_artifact'])
        _require(reference.size_bytes <= 1024 * 1024)
        raw = fabric.artifact_store.read(reference)
        _require(hashlib.sha256(raw).hexdigest() == final.payload['outcome_sha256'])
        outcome = MediatedModelToolTurnOutcome.from_dict(json.loads(raw))
        _require(outcome.run_id == request_id and completed == {
            **outcome.final_result.as_dict(), 'request_id': request_id})
        value.update(coverage='complete_ar_public_tool_receipts', outcome_sha256=reference.sha256)
        for tool_receipt in outcome.tool_receipts:
            terminal = fabric.event_store.read_event_by_hash(stream, tool_receipt.terminal_event_hash)
            _require(terminal is not None and terminal.sequence < final.sequence)
            reader = ExecutionSourceReader(fabric.event_store, fabric.artifact_store)
            _require(tool_receipt.operation_id == receipt['operation_id']
                     and tool_receipt.workload_id == receipt['workload_id']
                     and tool_receipt.workload_attempt == receipt['attempt'])
            if tool_receipt.decision == 'deny' and tool_receipt.prepared_event_hash is None:
                payload = dict(terminal.payload)
                payload.pop('failure_detail', None)
                actual = MediatedToolReceipt(**payload, terminal_event_hash=terminal.event_hash)
                _require(terminal.event_type == 'mediated_tool.failed'
                         and terminal.operation_id == receipt['operation_id']
                         and actual.result_artifact is None
                         and {**actual.as_dict(), 'replayed': tool_receipt.replayed} == tool_receipt.as_dict())
                continue  # No request ran, so there can be no source evidence.
            _, invocation, actual = reader._tool(terminal)
            _require(actual is not None
                     and {**actual.as_dict(), 'replayed': tool_receipt.replayed} == tool_receipt.as_dict()
                     and invocation.operation_id == receipt['operation_id']
                     and invocation.workload_id == receipt['workload_id']
                     and invocation.workload_attempt == receipt['attempt'])
            if (invocation.tool_id, invocation.tool_version) not in _TOOLS:
                continue
            source = dict(tool_id=invocation.tool_id, tool_version=invocation.tool_version,
                          status=actual.status, error_code=actual.error_code,
                          invocation_sha256=actual.invocation_sha256,
                          terminal_event_hash=actual.terminal_event_hash)
            if actual.status == 'succeeded':
                artifact = actual.result_artifact
                _require(artifact is not None and artifact.size_bytes <= 64 * 1024)
                raw = fabric.artifact_store.read(artifact)
                _require(hashlib.sha256(raw).hexdigest() == artifact.sha256)
                result = json.loads(raw)
                _require(result['tool_id'] == invocation.tool_id
                         and result['host_injected_backend'] is True
                         and result['provider_defined_backend'] is False
                         and result['result']['untrusted_external_content'] is True)
                source.update(result_artifact_sha256=artifact.sha256, result=result['result'])
            if include_failure_details and actual.status == 'failed':
                # Already redacted by the execution journal; preserve the exact
                # worker-visible diagnostic, never infer it from answer text.
                detail = terminal.payload.get('failure_detail')
                if detail is not None:
                    _require(type(detail) is str and len(detail.encode('utf-8')) <= 6000)
                    source['failure_detail'] = detail
            value['sources'].append(source)
            size = len(_canonical(value))
            if size > EVIDENCE_LIMIT:
                from .harness_reportable_errors import HarnessReportableError  # Source281
                raise HarnessReportableError('public_evidence_over_bound', bytes=size,
                                             sources=len(value['sources']), limit=EVIDENCE_LIMIT)
    raw = _canonical(value)
    artifact = fabric.artifact_store.put_bytes(raw, media_type='application/json')
    return artifact.sha256, value
