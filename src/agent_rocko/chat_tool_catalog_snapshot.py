"""Keep one chat request's tool membership stable across service readiness changes.

Only capability IDs and the exact catalog hash are saved. Implementations and
handlers still come from the installed registry; an actual definition change
must fail verification rather than inherit an old approval.
"""
from collections.abc import Mapping
import json
import re

from .harness_event_store import HarnessEventSpec
from .mediated_tool_builtin import tool_discovery_version_for_binding
from .mediated_tool_contracts import MediatedToolIndeterminate, _routing_sha256

_EVENT = 'chat.tool_catalog.frozen'
_CORRELATION = 'chat-tool-catalog'
_FIELDS = frozenset({'schema_version', 'capsule_id', 'request_id',
                     'principal_id', 'discovery_version', 'routing_receipt_sha256',
                     'catalog_sha256', 'capability_ids'})
_MAX_BYTES = 128 * 1024  # Covers all 512 maximum-length registered capability IDs.


def read_chat_catalog(fabric, capsule, request_id, binding):
    operation_id, _, _ = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
    authority = fabric._operation_authority(operation_id)
    events = fabric.event_store.read_correlation(authority.stream_id, _CORRELATION, limit=2)
    if not events:
        return None
    if len(events) != 1 or events[0].event_type != _EVENT:
        raise MediatedToolIndeterminate('chat tool catalog snapshot is ambiguous')
    value = events[0].payload
    if (not isinstance(value, Mapping) or set(value) != _FIELDS
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or value['capsule_id'] != capsule.capsule_id or value['request_id'] != request_id
            or value['principal_id'] != 'capsule/' + capsule.capsule_id
            or type(value['discovery_version']) is not int
            or value['discovery_version'] != tool_discovery_version_for_binding(binding)
            or value['routing_receipt_sha256'] != _routing_sha256(binding)
            or not isinstance(value['catalog_sha256'], str)
            or re.fullmatch('[0-9a-f]{64}', value['catalog_sha256']) is None):
        raise MediatedToolIndeterminate('chat tool catalog snapshot differs from its request authority')
    ids = value['capability_ids']
    if (not isinstance(ids, (list, tuple)) or len(ids) > 512
            or any(not isinstance(item, str) or re.fullmatch('[a-z][a-z0-9_.-]{0,127}', item) is None for item in ids)
            or list(ids) != sorted(set(ids))):
        raise MediatedToolIndeterminate('chat tool catalog capability IDs are invalid')
    if len(json.dumps({**value, 'capability_ids': list(ids)}, separators=(',', ':')).encode('utf-8')) > _MAX_BYTES:
        raise MediatedToolIndeterminate('chat tool catalog snapshot exceeds its byte bound')
    return value


class ExpiredTurnCatalogChanged(MediatedToolIndeterminate):
    """A pre-update turn's saved tool catalog no longer matches the installed registry."""


def _changed_tools():
    return ExpiredTurnCatalogChanged(
        "This turn's tools changed (definition or permission) since it started; "
        "cancel and resend. The saved exact catalog was not replaced.")


def application_snapshot(frozen, services):
    if frozen is None:
        return None
    if any(services.definition(item) is None for item in frozen['capability_ids']):
        raise _changed_tools()
    return {'capabilities': [{'capability_id': item, 'status': {'accepts_requests': True}}
                             for item in frozen['capability_ids']]}


def verify_chat_catalog(registry, frozen):
    if frozen is not None and registry.catalog_sha256 != frozen['catalog_sha256']:
        raise _changed_tools()


def save_chat_catalog(fabric, capsule, request_id, binding, authority, application_catalog, registry):
    # Never retrofit a snapshot onto an already-started legacy request.
    # The runner stores every generation's receipts in this exact correlation,
    # including legacy runs that predate context-policy and budget markers.
    # Unknown or incomplete old receipts are not permission to retrofit a run.
    if fabric.event_store.read_correlation(authority.stream_id, f'model-tools/{request_id}'):
        return
    value = {'schema_version': 1, 'capsule_id': capsule.capsule_id, 'request_id': request_id,
             'principal_id': 'capsule/' + capsule.capsule_id,
             'discovery_version': tool_discovery_version_for_binding(binding),
             'routing_receipt_sha256': _routing_sha256(binding),
             'catalog_sha256': registry.catalog_sha256,
             'capability_ids': sorted(entry['capability_id'] for entry in application_catalog.entries())}
    if len(json.dumps(value, separators=(',', ':')).encode('utf-8')) > _MAX_BYTES:
        raise MediatedToolIndeterminate('chat tool catalog snapshot exceeds its byte bound')
    fabric.event_store.append_command(
        command_id=authority.operation_id + ':chat-tool-catalog', command=value,
        stream_id=authority.stream_id, stream_kind='operation', session=authority.session,
        operation_id=authority.operation_id, correlation_id=_CORRELATION,
        events=(HarnessEventSpec(_EVENT, value),))
