"""Finite local-preview and opt-in unrestricted browser authority, tied to the owning task or wake."""
from collections.abc import Mapping
import hashlib
import json
import uuid
from dataclasses import replace

from .application_services import ApplicationPrincipal
from .browser_control import BrowserControlError, normalize_preview_origins
from .execution_archive_sources import ExecutionSourceReader
from .harness_settings import unrestricted_browser_enabled


ACTIONS = frozenset({'session.open', 'session.close', 'navigate', 'snapshot',
                     'screenshot', 'video.export', 'interact', 'journal'})
UNRESTRICTED_ACTIONS = frozenset({
    'session.open', 'session.close', 'navigate', 'snapshot',
    'screenshot', 'video.export', 'interact', 'download', 'extract_html', 'journal',
})


def unrestricted_enabled(fabric) -> bool:
    """Return True only when the persisted user-controlled unrestricted_browser flag is live."""
    try:
        from . import orchestrator_levels as _levels
        current = _levels.read_store(fabric)
        settings = current.get('settings') if isinstance(current, dict) else None
        return unrestricted_browser_enabled(settings)
    except Exception:
        return False


def _verify_session_lineage(fabric, context, payload, reserved_hashes, *, require_mode=None, require_origins=None):
    registry = fabric._application_services
    if registry is None:
        return False
    # Each permission revalidation is a distinct observational request, not
    # a replay of the effect or a reused observability event identity.
    read_context = replace(
        context,
        request_id='browser-grant-check-' + uuid.uuid4().hex,
        principal=ApplicationPrincipal.internal(context.principal.principal_id, ('browser:control',)),
    )
    result = registry.invoke('browser.control', read_context, {'action': 'session.list'})
    if not result.ok or not isinstance(result.result, Mapping):
        return False
    sessions = result.result.get('sessions')
    if not isinstance(sessions, (list, tuple)):
        return False
    session = next(
        (
            s
            for s in sessions
            if isinstance(s, Mapping) and s.get('session_id') == payload.get('session_id')
        ),
        None,
    )
    if session is None:
        return False
    if require_origins is not None and tuple(session.get('preview_origins', ())) != tuple(require_origins):
        return False
    if require_mode is not None and session.get('mode') != require_mode:
        return False
    operation, request = session.get('created_operation_id'), session.get('created_request_id')
    if not operation or not request or not request.startswith('tool/'):
        return False
    stream = fabric._operation_authority(operation).stream_id
    events = fabric.event_store.read_correlation(stream, request, limit=16)
    completed = [e for e in events if e.event_type == 'mediated_tool.succeeded']
    if len(completed) != 1:
        return False
    try:
        _, invocation, receipt = ExecutionSourceReader(fabric.event_store, fabric.artifact_store)._tool(completed[0])
        arguments = invocation.arguments
        if 'payload' in arguments:
            from .structured_application_inputs import legacy_arguments
            arguments = legacy_arguments(arguments, limit=4096)
        if (
            receipt is None
            or invocation.tool_id != 'application.browser.control.effects'
            or invocation.invocation_sha256 not in reserved_hashes
        ):
            return False
        open_payload = json.loads(arguments['payload_json'])
        if not isinstance(open_payload, dict) or open_payload.get('action') != 'session.open':
            return False
        if require_mode == 'unrestricted' and open_payload.get('policy') != 'unrestricted':
            return False
        artifact = receipt.result_artifact
        if artifact is None or artifact.size_bytes > 32 * 1024:
            return False
        raw = fabric.artifact_store.read(artifact)
        if hashlib.sha256(raw).hexdigest() != artifact.sha256:
            return False
        saved = json.loads(raw)
        if not isinstance(saved, dict):
            return False
        saved_result = saved.get('result')
        if not isinstance(saved_result, dict):
            return False
        return (
            saved.get('ok') is True
            and saved_result.get('session_id') == session['session_id']
            and saved_result.get('created_request_id') == request
        )
    except (KeyError, TypeError, ValueError, RecursionError, AttributeError):
        return False


def permits(fabric, context, payload, options, reserved_hashes):
    origins = options.get('browser_origins')
    if not origins or payload.get('action') not in ACTIONS:
        return False
    if payload['action'] == 'session.open':
        if 'preview_origins' not in payload or 'policy' in payload:
            return False
        try:
            return normalize_preview_origins(payload['preview_origins']) == tuple(origins)
        except (ValueError, BrowserControlError):
            return False
    return _verify_session_lineage(
        fabric, context, payload, reserved_hashes, require_origins=origins
    )


def permits_unrestricted(fabric, context, payload, reserved_hashes):
    """Authorize full browser actions when the user has explicitly enabled unrestricted_browser."""
    if not unrestricted_enabled(fabric):
        return False
    action = payload.get('action')
    if action not in UNRESTRICTED_ACTIONS:
        return False
    if action == 'session.open':
        return payload.get('policy') == 'unrestricted' and 'preview_origins' not in payload
    if action == 'navigate':
        nav_policy = payload.get('navigation_policy', payload.get('policy'))
        if nav_policy is not None and nav_policy != 'unrestricted':
            return False
    return _verify_session_lineage(
        fabric, context, payload, reserved_hashes, require_mode='unrestricted'
    )
