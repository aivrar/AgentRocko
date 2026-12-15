"""Host receipts for background updates on the existing delivery loop."""
from collections import deque
from collections.abc import Mapping
import hashlib
import json
import re
import time

from .contract_spine.json_value import thaw_json_value
from .harness_event_store import HarnessEventSpec, HarnessExecutionLeaseUnavailable, session_stream_id
from .job_document_store import JobDocumentConflict
from .model_http_control import HTTPExecutionStopped
from .render_completion_delivery import validate_render_origin
from .workflow_delivery_origin import resolve_workflow_continuation
from .log_failure_note import note_failure

EVENT = 'chat.runtime.result'
_STATES = {'completed', 'failed', 'cancelled', 'interrupted', 'deferred'}
_HASH = re.compile(r'[0-9a-f]{64}\Z')


def _refusal_fingerprint(document):
    if not isinstance(document, Mapping):
        return None
    try:
        cleaned = thaw_json_value(document)
        cleaned.pop('chat_delivery_refusal', None)
        encoded = json.dumps(cleaned, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(encoded.encode()).hexdigest()
    except (TypeError, ValueError):
        return None


def _has_matching_refusal(document):
    if not isinstance(document, Mapping):
        return False
    marker = document.get('chat_delivery_refusal')
    if not isinstance(marker, Mapping):
        return False
    sha = marker.get('document_sha256')
    return isinstance(sha, str) and bool(_HASH.fullmatch(sha)) and sha == _refusal_fingerprint(document)


class PermanentDeliveryError(ValueError):
    """A runtime notice whose saved origin or receipt can never be satisfied on retry."""
_CLI_SIGN_IN_COMPONENTS = {
    'codex_cli': 'cli.codex',
    'grok_cli': 'cli.grok',
    'claude_agent_sdk': 'cli.claude',
    'antigravity_cli': 'cli.antigravity',
}


_FIELDS = {'schema_version', 'kind', 'job_id', 'state', 'component_ids', 'cleanup_required', 'instruction_authority',
           'permissions_changed'}


def validate_runtime_notice(content):
    if not isinstance(content, str) or len(content.encode()) > 4096:
        raise ValueError('Runtime notice exceeds its bound')
    value = json.loads(content)
    # Source295: a finished workflow whose result couldn't be delivered tells its chat, with a short reason.
    if isinstance(value, dict) and value.get('kind') == 'workflow.delivery':
        if (set(value) != _FIELDS | {'reason'} or type(value['schema_version']) is not int
                or value['schema_version'] != 1 or value['state'] not in {'failed', 'undecided', 'decided'}
                or value['component_ids'] != []
                or value['cleanup_required'] is not False or value['instruction_authority'] is not False
                or value['permissions_changed'] is not False
                or not isinstance(value['job_id'], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', value['job_id'])
                or not isinstance(value['reason'], str)
                or not 0 < len(value['reason']) <= {'failed': 200, 'decided': 3000}.get(value['state'], 1024)):
            raise ValueError('Workflow delivery notice has invalid fields')
        return value
    if isinstance(value, dict) and value.get('kind') == 'cli.sign_in':
        transport = value.get('transport')
        component = _CLI_SIGN_IN_COMPONENTS.get(transport)
        if (set(value) != _FIELDS | {'transport', 'role', 'already_signed_in'}
                or type(value['schema_version']) is not int or value['schema_version'] != 1
                or value['state'] != 'ready'
                or component is None or value.get('role') not in {'worker', 'reviewer'}
                or type(value.get('already_signed_in')) is not bool
                or value['component_ids'] != [component]
                or value['cleanup_required'] is not False or value['instruction_authority'] is not False
                or value['permissions_changed'] is not False
                or not isinstance(value['job_id'], str)
                or not re.fullmatch(r'cli-sign-in-[0-9a-f]{32}', value['job_id'])):
            raise ValueError('CLI sign-in notice has invalid fields')
        return value
    if (not isinstance(value, dict) or set(value) != _FIELDS
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or not isinstance(value['kind'], str) or value['kind'] not in {'runtime.update', 'component.setup'}
            or not isinstance(value['state'], str) or value['state'] not in _STATES
            or value['instruction_authority'] is not False or value['permissions_changed'] is not False
            or type(value['cleanup_required']) is not bool
            or not isinstance(value['job_id'], str) or len(value['job_id']) > 80
            or not isinstance(value['component_ids'], list) or len(value['component_ids']) > 64
            or any(not isinstance(item, str) or not re.fullmatch(r'[a-z][a-z0-9._-]{0,191}', item)
                   for item in value['component_ids'])):
        raise ValueError('Runtime notice has invalid provenance or fields')
    pattern = r'runtime-update-[0-9a-f]{40}' if value['kind'] == 'runtime.update' else r'component-setup-[0-9a-f]{40}'
    if not re.fullmatch(pattern, value['job_id']):
        raise ValueError('Runtime notice has an invalid job identity')
    return value


class RuntimeUpdateDelivery:
    def __init__(self, workflow, runtime_jobs, setup_jobs):
        self.workflow = workflow
        self.fabric = workflow.controller.fabric
        self.jobs = runtime_jobs
        self.setup = setup_jobs
        self._cursor = 0
        self._seen = {}
        self._given_up = {}
        self.failures = deque(maxlen=16)
        self._damaged_noted = set()  # Damaged records already noted by this scanner: one note each.

    def origin(self, context):
        actor = context.principal.principal_id
        if not context.principal.authenticated or not actor.startswith('capsule/'):
            return None
        continuation = resolve_workflow_continuation(self.workflow, context,
            owner_capsule_id=actor.removeprefix('capsule/'), command_id=context.request_id)
        source = continuation.get('origin')
        if source is None:
            source = self.workflow.delivery.journal.root(continuation['root_id'])['origin']
        if source['kind'] != 'user_message':
            return None
        if source['capsule_id'] != actor.removeprefix('capsule/'):
            return None  # A delegated worker does not enroll its owner's conversation.
        event = self.fabric.event_store.read_event(source['stream_id'], source['event_id'])
        if event is None or event.event_hash != source['event_hash']:
            raise PermissionError('Background update origin is missing or changed')
        return validate_render_origin({'capsule_id': source['capsule_id'], 'request_id': event.correlation_id,
            'stream_id': event.stream_id, 'event_id': event.event_id, 'event_hash': event.event_hash}, actor)

    def scan_page(self):
        sources = [(self.jobs, 'components.runtime-update'), (self.setup, 'components.setup')]
        rows = []
        for controller, schema in sources:
            if controller is None:
                continue
            for checked in controller.store.enumerate_current_checked(document_schema=schema, limit=32):
                if checked.snapshot is not None:
                    rows.append((controller, checked.snapshot))
                elif checked.document_id not in self._damaged_noted and len(self._damaged_noted) < 1024:
                    # Skipped: no notice is sent for it and it is never marked seen.
                    self._damaged_noted.add(checked.document_id)
                    note_failure('job_document.saved_record_damaged',
                                 'A saved record failed its integrity check; it was left as saved and not used.',
                                 component='runtime_update_delivery', error=checked.error,
                                 code='job_document.saved_record_damaged',
                                 correlation={'document_id': checked.document_id}, collection=schema)
        for _ in range(min(8, len(rows))):
            controller, row = rows[self._cursor % len(rows)]
            self._cursor = (self._cursor + 1) % len(rows)
            doc = row.document
            key = (row.document_schema, row.document_id)
            if (not doc.get('chat_delivery_origin') or _has_matching_refusal(doc)
                    or self._seen.get(key) == row.revision
                    or self._given_up.get(key) == row.revision):
                continue
            try:
                if doc['state'] not in _STATES:
                    if controller is not self.jobs:
                        continue
                    status = controller.status(row.document_id)
                    if (status['active'] or status['revision'] != row.revision
                            or status['state'] not in _STATES):
                        continue
                    saved = thaw_json_value(doc)
                    saved.update(state=status['state'], result=status['result'],
                                 message=status['message'], updated_at_ns=time.time_ns())
                    digest = hashlib.sha256(f'{row.document_id}:{row.revision}'.encode()).hexdigest()
                    row = controller.store.save(row.document_id, saved, expected_revision=row.revision,
                                                command_id='runtime-notice-recover-' + digest)
                if self._deliver(controller, row):
                    self._seen[key] = row.revision
                    if len(self._seen) > 64:
                        self._seen.pop(next(iter(self._seen)))
            except PermanentDeliveryError as error:
                settled_revision = self._record_refusal(controller, row, error)
                if settled_revision is None:
                    continue
                self._given_up[key] = settled_revision
                if len(self._given_up) > 512:
                    self._given_up.pop(next(iter(self._given_up)))
                note_failure('runtime_update.delivery_given_up',
                             'The update-finished chat notice could not be delivered because its saved chat origin '
                             'or receipt is no longer valid; it will not be retried while unchanged.',
                             component='runtime_update_delivery', error=error, kind='input',
                             code='runtime_update.notice_undeliverable', correlation={'job_id': row.document_id})
                self.failures.append((row.document_id, type(error).__name__))
            except Exception as error:
                # A damaged record cannot stop unrelated deliveries. Busy chat
                # leases fail immediately and are retried by the existing scan.
                if not isinstance(error, (HarnessExecutionLeaseUnavailable, HTTPExecutionStopped)):  # Busy, or stopped.
                    note_failure('runtime_update.delivery_failed',
                                 'The update-finished chat notice could not be delivered; it is tried again on the '
                                 'next scan.',
                                 component='runtime_update_delivery', error=error,
                                 code='runtime_update.notice_not_delivered', correlation={'job_id': row.document_id})
                self.failures.append((row.document_id, type(error).__name__))
        return False

    def _record_refusal(self, controller, row, error):
        fingerprint = _refusal_fingerprint(row.document)
        if fingerprint is None or not isinstance(getattr(row, 'revision', None), int):
            return getattr(row, 'revision', None)
        saved = thaw_json_value(row.document)
        saved['chat_delivery_refusal'] = {
            'reason': type(error).__name__,
            'document_sha256': fingerprint,
        }
        try:
            updated = controller.store.save(
                row.document_id,
                saved,
                expected_revision=row.revision,
                command_id='runtime-notice-refused-' + fingerprint,
            )
            return updated.revision
        except JobDocumentConflict:
            return None
        except Exception:
            return row.revision

    def _deliver(self, controller, row):
        doc = row.document
        if _has_matching_refusal(doc):
            return True
        if controller.status(row.document_id)['active']:
            return False
        try:
            origin = validate_render_origin(doc['chat_delivery_origin'], doc['owner_id'])
        except (ValueError, PermissionError) as error:
            raise PermanentDeliveryError(str(error)) from error
        marker = doc.get('chat_delivery_receipt')
        if marker:
            prior = self.fabric.event_store.read_event(origin['stream_id'], marker.get('event_id'))
            if (prior is None or prior.event_type != EVENT or prior.correlation_id != origin['request_id']
                    or prior.event_hash != marker.get('event_hash')):
                raise PermanentDeliveryError('Runtime delivery receipt is missing or changed')
            notice = validate_runtime_notice(prior.payload.get('content'))
            if notice['job_id'] != row.document_id or notice['state'] != doc['state']:
                raise PermanentDeliveryError('Runtime delivery receipt belongs to another outcome')
            return True
        setup = controller is self.setup
        components = list(doc['component_ids']) if setup else list(doc['request']['component_ids'])
        if not setup and doc['request']['action'] == 'native_install':
            components = [doc['request']['component_id']]
        cleanup = controller._cleanup(doc)['required'] if setup else bool(doc.get('inspection_required'))
        content = json.dumps({'schema_version': 1, 'kind': 'component.setup' if setup else 'runtime.update',
            'job_id': row.document_id, 'state': doc['state'], 'component_ids': components,
            'cleanup_required': cleanup, 'instruction_authority': False, 'permissions_changed': False}, sort_keys=True)
        validate_runtime_notice(content)
        digest = hashlib.sha256((row.document_id + '\0' + json.dumps(thaw_json_value(origin), sort_keys=True)
                                 + '\0' + content).encode()).hexdigest()
        capsule = self.fabric._chat_capsule(origin['capsule_id'])
        stream = session_stream_id(capsule.session)
        if stream != origin['stream_id']:
            raise PermanentDeliveryError('Background result destination changed')
        with self.fabric.event_store.acquire_execution_lease(stream):
            source = self.fabric.event_store.read_event(stream, origin['event_id'])
            if (source is None or source.event_type != 'chat.user.message' or source.event_hash != origin['event_hash']
                    or source.correlation_id != origin['request_id']):
                raise PermanentDeliveryError('Background result lacks its canonical initiating user message')
            events = self.fabric.event_store.read_correlation(stream, origin['request_id'])
            if not any(event.event_type in {'model.execution.completed', 'model.execution.failed',
                    'model.execution.cancelled', 'chat.turn.cancelled'} for event in events):
                return False
            recorded = self.fabric.event_store.append_command(command_id='runtime-notice-' + digest,
                command={'origin': origin, 'content': content}, stream_id=stream, stream_kind='session',
                session=capsule.session, operation_id=None, correlation_id=origin['request_id'],
                events=(HarnessEventSpec(EVENT, {'content': content}),))[0]
        saved = thaw_json_value(doc)
        saved.pop('chat_delivery_refusal', None)
        saved['chat_delivery_receipt'] = {'event_id': recorded.event_id, 'event_hash': recorded.event_hash}
        controller.store.save(row.document_id, saved, expected_revision=row.revision,
                              command_id='runtime-notice-recorded-' + digest)
        return True
