"""One exact owned native project snapshot; never a path or general CAS reader."""

import hashlib
import json
import re
import time

from .harness_event_store import operation_stream_id
from .mediated_tool_contracts import MediatedToolInvocation
from .mediated_tool_execution import MediatedToolExecutor
from .orchestration_workflow_plan import canonical_bytes

LIMIT = 32768
_HASH = re.compile(r'[0-9a-f]{64}')


def selection(value):
    if (type(value) is not dict or set(value) != {'project', 'revision', 'change_token'}
            or type(value['project']) is not dict or not value['project']
            or len(canonical_bytes(value['project'])) > 1024
            or type(value['revision']) is not int or value['revision'] < 1
            or type(value['change_token']) is not str
            or not 1 <= len(value['change_token'].encode()) <= 256):
        raise ValueError('Project evidence needs the exact loaded selector, revision and change_token')
    return json.loads(canonical_bytes(value))


def validate_reference(value):
    fields = {'selection', 'owner_capsule_id', 'operation_id', 'workload_id',
              'prepared', 'succeeded', 'artifact'}
    if type(value) is not dict or set(value) != fields:
        raise ValueError('Native project evidence reference fields changed')
    selection(value['selection'])
    for key in ('owner_capsule_id', 'operation_id', 'workload_id'):
        if type(value[key]) is not str or not 1 <= len(value[key].encode()) <= 256:
            raise ValueError('Native project evidence identity is invalid')
    for key in ('prepared', 'succeeded'):
        source = value[key]
        if (type(source) is not dict or set(source) != {'stream_id', 'event_id', 'event_hash'}
                or any(type(source[k]) is not str or not 1 <= len(source[k].encode()) <= 256
                       for k in ('stream_id', 'event_id'))
                or type(source['event_hash']) is not str or not _HASH.fullmatch(source['event_hash'])):
            raise ValueError('Native project evidence source event is invalid')
    ref = value['artifact']
    if (type(ref) is not dict or set(ref) != {'artifact_id', 'sha256', 'size_bytes', 'media_type', 'relative_path'}
            or type(ref['sha256']) is not str or not _HASH.fullmatch(ref['sha256'])
            or ref['media_type'] != 'application/vnd.agent-rocko.mediated-tool-result+json'
            or type(ref['size_bytes']) is not int or not 1 <= ref['size_bytes'] <= LIMIT):
        raise ValueError('Native project evidence must fit exactly in 32 KiB; it is never truncated')
    digest = ref['sha256']
    if (ref['artifact_id'] != 'sha256:' + digest
            or ref['relative_path'] != f'blobs/sha256/{digest[:2]}/{digest}'):
        raise ValueError('Native project evidence artifact identity changed')
    return json.loads(canonical_bytes(value))


def _derive(controller, owner, requested, prepared, succeeded):
    if (prepared.event_type != 'mediated_tool.prepared'
            or succeeded.event_type != 'mediated_tool.succeeded'
            or prepared.stream_id != succeeded.stream_id
            or prepared.correlation_id != succeeded.correlation_id
            or prepared.sequence >= succeeded.sequence):
        raise ValueError('Native project evidence lacks its exact successful invocation')
    body = dict(prepared.payload)
    invocation = dict(body['invocation'])
    invocation['selected_skill_ids'] = tuple(invocation['selected_skill_ids'])
    inv = MediatedToolInvocation(**invocation)
    authority = controller.fabric._operation_authority(inv.operation_id)
    graph = authority.snapshot()
    workload = next((w for w in graph.workloads if w.workload_id == inv.workload_id), None) if graph else None
    if (prepared.stream_id != operation_stream_id(authority.session, inv.operation_id)
            or prepared.correlation_id != MediatedToolExecutor._correlation_id(inv.invocation_id)
            or workload is None or workload.owner_capsule_id != owner
            or workload.attempt < inv.workload_attempt):
        raise PermissionError('Native project evidence source is not this owner\'s canonical task')
    if inv.tool_id != 'application.vme.projects.observe' or inv.tool_version != '1.0.0':
        raise ValueError('Project evidence requires the qualified native read-only project load')
    args = json.loads(inv.arguments['payload_json'])
    if args.get('action') != 'load' or args.get('project') != requested['project']:
        raise ValueError('Native project evidence action or selector differs')
    if (set(body) != {'approval_id', 'catalog_sha256', 'decision', 'definition_sha256',
                     'invocation', 'invocation_sha256', 'routing_receipt_sha256', 'schema_version'}
            or body.get('decision') != 'allow' or body.get('approval_id') is not None
            or body.get('invocation_sha256') != inv.invocation_sha256
            or body.get('routing_receipt_sha256') != inv.routing_receipt_sha256
            or body.get('schema_version') != inv.schema_version):
        raise ValueError('Native project evidence prepared binding differs')
    receipt = MediatedToolExecutor._receipt_from_terminal(succeeded, replayed=True)
    expected = {key: body[key] for key in ('catalog_sha256', 'definition_sha256', 'routing_receipt_sha256')}
    expected.update(invocation_sha256=inv.invocation_sha256, operation_id=inv.operation_id,
        workload_id=inv.workload_id, workload_attempt=inv.workload_attempt, lease_id=inv.lease_id,
        fencing_token=inv.fencing_token, prepared_event_hash=prepared.event_hash,
        status='succeeded', decision='allow', error_code=None, approval_id=None)
    if any(getattr(receipt, key) != value for key, value in expected.items()):
        raise ValueError('Native project evidence result differs from its prepared invocation')
    if receipt.result_artifact is None:
        raise ValueError('Native project evidence has no saved result')
    for key in ('catalog_sha256', 'definition_sha256', 'routing_receipt_sha256'):
        if not _HASH.fullmatch(expected[key]):
            raise ValueError('Native project evidence recorded definition identity is invalid')
    def source(event):
        return dict(stream_id=event.stream_id, event_id=event.event_id, event_hash=event.event_hash)
    reference = validate_reference(dict(selection=requested, owner_capsule_id=owner,
        operation_id=inv.operation_id, workload_id=inv.workload_id,
        prepared=source(prepared), succeeded=source(succeeded), artifact=receipt.result_artifact.as_dict()))
    result = read_result(reference, controller._text_artifact)
    return reference, result


def read_result(reference, read_artifact):
    reference = validate_reference(reference)
    raw = read_artifact(reference['artifact'])
    if type(raw) is not str or len(raw.encode()) != reference['artifact']['size_bytes']:
        raise ValueError('Native project evidence exact size changed')
    if hashlib.sha256(raw.encode()).hexdigest() != reference['artifact']['sha256']:
        raise ValueError('Native project evidence exact hash changed')
    envelope = json.loads(raw)
    expected = reference['selection']
    result = envelope.get('result')
    if (envelope.get('ok') is not True or envelope.get('status') != 200
            or envelope.get('capability_id') != 'vme.projects' or type(result) is not dict
            or type(result.get('project')) is not dict
            or type(result.get('revision')) is not int or result['revision'] != expected['revision']
            or result.get('change_token') != expected['change_token']):
        raise ValueError('Native project snapshot differs; load the selected current project again')
    return envelope


def capture(controller, *, owner, requested, context):
    requested = selection(requested)
    if (context is None or context.principal.principal_id != 'capsule/'+owner
            or context.operation_id is None or context.mediated_workload_id is None):
        raise PermissionError('Project evidence requires this owner\'s admitted calling task')
    authority = controller.fabric._operation_authority(context.operation_id)
    graph = authority.snapshot()
    workload = next((w for w in graph.workloads if w.workload_id == context.mediated_workload_id), None) if graph else None
    if (graph is None or graph.status != 'active' or workload is None
            or workload.state not in {'running', 'verifying'} or workload.owner_capsule_id != owner
            or workload.lease_id != context.mediated_lease_id
            or workload.fencing_token != context.mediated_fencing_token):
        raise PermissionError('Project evidence calling task or execution fence changed')
    lease = controller.fabric.resource_broker.lease_view(workload.lease_id)
    if (lease.status != 'active' or time.time_ns() >= lease.receipt.expires_at_ns
            or lease.receipt.fencing_token != workload.fencing_token
            or lease.receipt.request.operation_id != context.operation_id
            or lease.receipt.request.workload_id != workload.workload_id
            or lease.receipt.request.owner_instance_id != owner):
        raise PermissionError('Project evidence calling resource lease changed')
    store = controller.fabric.event_store
    stream = operation_stream_id(authority.session, context.operation_id)
    before_sequence = None
    while True:
        page = store.read_stream_events_by_type(
            stream, 'mediated_tool.prepared', before_sequence=before_sequence, limit=64, newest=True)
        for event in reversed(page):
            inv = event.payload.get('invocation', {})
            if (inv.get('tool_id') != 'application.vme.projects.observe'
                    or inv.get('workload_id') != workload.workload_id
                    or inv.get('workload_attempt') != workload.attempt
                    or inv.get('lease_id') != workload.lease_id
                    or inv.get('fencing_token') != workload.fencing_token):
                continue
            args = json.loads(inv['arguments']['payload_json'])
            if args.get('action') != 'load' or args.get('project') != requested['project']:
                continue
            events = store.read_correlation(stream, event.correlation_id)
            terminals = [e for e in events if e.event_type in {'mediated_tool.succeeded', 'mediated_tool.failed', 'mediated_tool.indeterminate'}]
            if len(terminals) != 1 or terminals[0].event_type != 'mediated_tool.succeeded':
                raise ValueError('The selected native project read did not succeed; load it again')
            return _derive(controller, owner, requested, event, terminals[0])[0]
        if len(page) < 64:
            break
        before_sequence = page[0].sequence
    raise ValueError('No successful selected project load in this calling task; load it first')


def verify(controller, *, owner, reference):
    reference = validate_reference(reference)
    if reference['owner_capsule_id'] != owner:
        raise PermissionError('Native project evidence crosses its owner')
    store = controller.fabric.event_store
    events = [store.read_event(source['stream_id'], source['event_id']) for source in
              (reference['prepared'], reference['succeeded'])]
    if any(event is None or event.event_hash != source['event_hash']
           for event, source in zip(events, (reference['prepared'], reference['succeeded']))):
        raise ValueError('Native project evidence canonical source changed')
    captured, _ = _derive(controller, owner, reference['selection'], *events)
    if captured != reference:
        raise ValueError('Native project evidence receipt changed')
    return reference


def bind(controller, *, owner, requested, context, continuation, existing=None):
    """Resolve only host-recorded reads; an exact retry reuses its saved reference."""
    requested = selection(requested)
    if existing is not None:
        reference = existing['config'].get('project_evidence')
        if reference is None or reference['selection'] != requested:
            raise ValueError('Existing workflow project evidence differs')
        return verify(controller, owner=owner, reference=reference)
    if continuation is None:
        raise PermissionError('Project evidence requires the caller\'s owned task continuation')
    return capture(controller, owner=owner, requested=requested, context=context)
