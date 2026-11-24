"""Finish an owner's unchanged status loop with a truthful host notice."""
import hashlib
import json
import re
from collections.abc import Mapping

from .mediated_tool_contracts import _canonical_json
from .model_provider import ModelExecutionResult


def _read_arguments(call, *, limit):
    arguments = call.arguments
    if 'payload' in arguments:
        from .structured_application_inputs import legacy_arguments
        arguments = legacy_arguments(arguments, limit=limit)
    if set(arguments) - {'payload_json', 'deadline_seconds'}:
        raise ValueError('Unknown observation envelope')
    return json.loads(arguments['payload_json'])


def pending_workflow_read(tool_id, call, outcome):
    """Only the real orchestrator read tool can supply this scheduling evidence."""
    if tool_id != 'application.orchestrators.read' or outcome.receipt.status != 'succeeded':
        return None
    try:
        arguments = _read_arguments(call, limit=32768)
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(arguments, dict) or set(arguments) != {'action', 'workflow_id'} or arguments['action'] != 'workflow':
        return None
    response = outcome.result
    if not isinstance(response, Mapping) or response.get('ok') is not True:
        return None
    value = response.get('result', {})
    if not isinstance(value, Mapping):
        return None
    follow_up = value.get('follow_up', {})
    workflow = value.get('workflow', {})
    if not isinstance(follow_up, Mapping) or not isinstance(workflow, Mapping):
        return None
    workflow_id = workflow.get('workflow_id')
    if (follow_up.get('action') != 'await_notification' or value.get('completion') is not None
            or not isinstance(workflow_id, str)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', workflow_id)
            or workflow_id != arguments['workflow_id']):
        return None
    # This is the complete fresh workflow snapshot, not transient delivery timestamps.
    digest = hashlib.sha256(_canonical_json(workflow, name='workflow wait snapshot')).hexdigest()
    return workflow_id, digest


def pending_production_read(tool_id, call, outcome):
    """A production status handler supplies owned, current delivery evidence."""
    if tool_id not in {'application.vme.production', 'application.vme.production.observe'} or outcome.receipt.status != 'succeeded':
        return None
    try:
        arguments = _read_arguments(call, limit=4096)
    except (KeyError, TypeError, ValueError):
        return None
    if (not isinstance(arguments, dict) or set(arguments) - {'action', 'production_id', 'summary', 'wait_seconds'}
            or arguments.get('action') != 'status'):
        return None
    response = outcome.result
    if not isinstance(response, Mapping) or response.get('ok') is not True:
        return None
    value = response.get('result')
    if not isinstance(value, Mapping):
        return None
    follow_up = value.get('follow_up')
    continuation = value.get('automatic_continuation')
    if not isinstance(follow_up, Mapping) or not isinstance(continuation, Mapping):
        return None
    ident, root = value.get('production_id'), follow_up.get('root_id')
    if (not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', ident)
            or not isinstance(root, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}', root)
            or ident != arguments.get('production_id') or ident != follow_up.get('production_id')
            or follow_up.get('action') != 'await_notification' or value.get('active') is not True
            or not isinstance(value.get('state'), str)
            or value.get('state') not in {'pending', 'running'}
            or continuation.get('enrolled') is not True or continuation.get('stop_requested') is not False):
        return None
    return ident, hashlib.sha256(_canonical_json(value, name='production wait snapshot')).hexdigest()


def production_waiting_result(request_id, production_id, completed_at_ns, *, saved_reads=False):
    content = (
        f'Rocko paused repeated status checks for production {production_id}. '
        'The last two fresh checks showed no new production evidence and an active '
        'automatic checkpoint notification. Background work continues. '
        'The task is not yet confirmed complete; its next checkpoint can resume this conversation. '
        'You can still ask for a fresh status update or change production controls.'
    )
    if saved_reads:
        content = (
            f'Rocko reconstructed a paused status loop for production {production_id}. '
            'The last two saved checks showed no new production evidence; '
            'current execution and notification status are unconfirmed. '
            'The task is not yet confirmed complete. '
            'You can ask for a fresh status update or change production controls.'
        )
    return ModelExecutionResult(
        request_id=request_id, provider_id='agent-rocko', endpoint_origin='http://127.0.0.1',
        requested_model='production-wait', observed_model=None, privacy='local_only',
        content=content, finish_reason='production_wait', usage=None,
        started_at_ns=completed_at_ns, completed_at_ns=completed_at_ns,
        latency_ms=0, time_to_first_token_ms=None, stream_event_count=0,
        response_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


def waiting_result(request_id, workflow_id, completed_at_ns):
    content = (
        f'Rocko paused repeated status checks for workflow {workflow_id}. '
        'The last two checks showed no new workflow evidence. Background work continues, '
        'and its completion notification will resume this conversation. '
        'The task is not yet confirmed complete; further agent work remains pending. '
        'You can still request a fresh status update or change workflow controls.'
    )
    return ModelExecutionResult(
        request_id=request_id, provider_id='agent-rocko', endpoint_origin='http://127.0.0.1',
        requested_model='workflow-wait', observed_model=None, privacy='local_only',
        content=content, finish_reason='workflow_wait', usage=None,
        started_at_ns=completed_at_ns, completed_at_ns=completed_at_ns,
        latency_ms=0, time_to_first_token_ms=None, stream_event_count=0,
        response_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )
