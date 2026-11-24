"""Finite local-preview authority, tied to the task that opened the session."""
import hashlib
import json
import uuid
from dataclasses import replace

from .application_services import ApplicationPrincipal
from .browser_control import normalize_preview_origins
from .execution_archive_sources import ExecutionSourceReader


ACTIONS = frozenset({'session.open', 'session.close', 'navigate', 'snapshot',
                     'screenshot', 'interact', 'journal'})


def permits(fabric, context, payload, options, reserved_hashes):
    origins = options.get('browser_origins')
    if not origins or payload['action'] not in ACTIONS:
        return False
    if payload['action'] == 'session.open':
        return ('preview_origins' in payload and normalize_preview_origins(payload['preview_origins'])
                == tuple(origins))
    registry = fabric._application_services
    if registry is None:
        return False
    # Each permission revalidation is a distinct observational request, not
    # a replay of the effect or a reused observability event identity.
    read_context = replace(context, request_id='browser-grant-check-' + uuid.uuid4().hex,
        principal=ApplicationPrincipal.internal(context.principal.principal_id, ('browser:control',)))
    result = registry.invoke('browser.control', read_context, {'action': 'session.list'})
    if not result.ok:
        return False
    session = next((s for s in result.result['sessions']
                    if s['session_id'] == payload.get('session_id')), None)
    if session is None or tuple(session.get('preview_origins', ())) != tuple(origins):
        return False
    operation, request = session.get('created_operation_id'), session.get('created_request_id')
    if not operation or not request or not request.startswith('tool/'):
        return False
    stream = fabric._operation_authority(operation).stream_id
    events = fabric.event_store.read_correlation(stream, request, limit=16)
    completed = [e for e in events if e.event_type == 'mediated_tool.succeeded']
    if len(completed) != 1:
        return False
    _, invocation, receipt = ExecutionSourceReader(fabric.event_store, fabric.artifact_store)._tool(completed[0])
    arguments = invocation.arguments
    if 'payload' in arguments:
        from .structured_application_inputs import legacy_arguments
        arguments = legacy_arguments(arguments, limit=4096)
    if (receipt is None or invocation.tool_id != 'application.browser.control.effects'
            or invocation.invocation_sha256 not in reserved_hashes
            or json.loads(arguments['payload_json']).get('action') != 'session.open'):
        return False
    artifact = receipt.result_artifact
    if artifact is None or artifact.size_bytes > 32 * 1024:
        return False
    raw = fabric.artifact_store.read(artifact)
    if hashlib.sha256(raw).hexdigest() != artifact.sha256:
        return False
    saved = json.loads(raw)
    return (saved.get('ok') is True
            and saved.get('result', {}).get('session_id') == session['session_id']
            and saved['result'].get('created_request_id') == request)
