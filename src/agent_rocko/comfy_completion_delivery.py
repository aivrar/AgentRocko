"""Collect accepted native Comfy jobs and publish owned, durable media receipts."""
from collections import deque
from collections.abc import Mapping
import hashlib
import json
import re
import threading

from .media_type_compatibility import same_verified_media_type
from .comfy_api import ComfyPrivateApiClient
from .comfy_workflow_runtime import COMFY_OPERATION_DOCUMENT_SCHEMA, _validate_comfy_document
from .contract_spine.json_value import thaw_json_value
from .harness_event_store import HarnessEventSpec, HarnessExecutionLeaseUnavailable, session_stream_id
from .job_document_store import JobDocumentConflict, JobDocumentIntegrityError
from .render_completion_delivery import MEDIA_EVENT, validate_render_origin
from .workflow_delivery_origin import resolve_workflow_continuation
from .model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from .log_failure_note import note_failure

_STATES = {'completed', 'failed', 'cancelled'}
_HASH = re.compile(r'[0-9a-f]{64}\Z')
_ARTIFACT = re.compile(r'sha256:[0-9a-f]{64}\Z')


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _refusal_fingerprint(document):
    if not isinstance(document, Mapping):
        return None
    try:
        cleaned = thaw_json_value(document)
        provenance = cleaned.get('donor_provenance')
        if isinstance(provenance, dict):
            provenance.pop('chat_delivery_refusal', None)
        return hashlib.sha256(_canonical(cleaned).encode()).hexdigest()
    except (TypeError, ValueError):
        return None


def _has_matching_refusal(document):
    if not isinstance(document, Mapping):
        return False
    provenance = document.get('donor_provenance')
    if not isinstance(provenance, Mapping):
        return False
    marker = provenance.get('chat_delivery_refusal')
    if not isinstance(marker, Mapping):
        return False
    sha = marker.get('document_sha256')
    return isinstance(sha, str) and bool(_HASH.fullmatch(sha)) and sha == _refusal_fingerprint(document)


def validate_comfy_media_notice(content):
    if not isinstance(content, str) or len(content.encode()) > 4096:
        raise ValueError('Comfy media notice exceeds its bound')
    value = json.loads(content)
    fields = {'schema_version', 'kind', 'operation_id', 'state', 'worker_generation', 'prompt_id',
              'workflow_sha256', 'output_artifact_id', 'artifact_ids', 'output_count', 'failure_code',
              'instruction_authority', 'review_status'}
    if (not isinstance(value, dict) or set(value) != fields or type(value['schema_version']) is not int
            or value['schema_version'] != 1 or value['kind'] != 'comfy.workflow'
            or not isinstance(value['state'], str) or value['state'] not in _STATES
            or value['instruction_authority'] is not False
            or value['review_status'] != 'not_verified_by_this_notice'
            or type(value['worker_generation']) is not int or value['worker_generation'] < 1
            or not isinstance(value['operation_id'], str)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,159}', value['operation_id'])
            or not isinstance(value['workflow_sha256'], str) or not _HASH.fullmatch(value['workflow_sha256'])
            or (value['prompt_id'] is not None and (not isinstance(value['prompt_id'], str)
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', value['prompt_id'])))):
        raise ValueError('Comfy media notice has invalid provenance')
    ids = value['artifact_ids']
    if (not isinstance(ids, list) or len(ids) > 8
            or any(not isinstance(item, str) or not _ARTIFACT.fullmatch(item) for item in ids)
            or len(ids) != len(set(ids)) or type(value['output_count']) is not int
            or not len(ids) <= value['output_count'] <= 256
            or len(ids) != min(value['output_count'], 8)
            or value['output_artifact_id'] != (ids[0] if ids else None)
            or (value['state'] != 'completed' and value['output_count'] != 0)):
        raise ValueError('Comfy media notice has inconsistent outputs')
    if value['failure_code'] is not None and (not isinstance(value['failure_code'], str)
            or not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', value['failure_code'])):
        raise ValueError('Comfy media notice has an invalid failure code')
    return value


class ComfyCompletionDelivery:
    """One bounded scan on the existing delivery owner, with no generation/restart."""
    def __init__(self, workflow_runtime, comfy_runtime):
        self.workflow, self.comfy = workflow_runtime, comfy_runtime
        self.fabric = workflow_runtime.controller.fabric
        self._lock, self._scan_lock = threading.Lock(), threading.Lock()
        self._pending, self._cursor = {}, None
        # Delivered and verified: document id to revision. Process-local, never authority; a new revision is checked again.
        self._settled = {}
        self.failures = deque(maxlen=16)
        self._damaged_noted = set()  # Damaged records already noted by this scanner: one note each.

    def origin(self, context):
        if not context.principal.authenticated:
            raise PermissionError('Comfy origin requires an authenticated caller')
        actor = context.principal.principal_id
        if not actor.startswith('capsule/'):
            return None
        # imgfix6 (A): only a chat capsule's image is delivered to a chat. A worker job's image has no chat to land in;
        # it reaches the project through the job's own capture. Decided by the capsule's kind, never by an error.
        from .orchestrator_fabric import _CHAT_CAPSULE_KINDS
        if self.fabric._retained_capsule(actor.removeprefix('capsule/')).capsule_kind not in _CHAT_CAPSULE_KINDS:
            return None
        continuation = resolve_workflow_continuation(self.workflow, context,
            owner_capsule_id=actor.removeprefix('capsule/'), command_id=context.request_id)
        source = continuation.get('origin')
        if source is None:
            source = self.workflow.delivery.journal.root(continuation['root_id'])['origin']
        if source['kind'] != 'user_message':
            return None
        event = self.fabric.event_store.read_event(source['stream_id'], source['event_id'])
        if event is None or event.event_hash != source['event_hash']:
            raise PermissionError('Comfy origin source is missing or changed')
        return validate_render_origin(dict(capsule_id=source['capsule_id'], request_id=event.correlation_id,
            stream_id=event.stream_id, event_id=event.event_id, event_hash=event.event_hash), actor)

    def _admit_locked(self, operation_id):
        # Callers hold _lock. Hints may be evicted while collection is in flight;
        # retry admission must enforce the same cap as tracking and discovery.
        self._pending.pop(operation_id, None)
        while len(self._pending) >= 128:
            self._pending.pop(next(iter(self._pending)))
        self._pending[operation_id] = None

    def track(self, operation_id):
        row = self.comfy.operation_store.load(operation_id)
        if 'chat_delivery_origin' not in row.document['donor_provenance'] or _has_matching_refusal(row.document):
            return
        with self._lock:
            self._admit_locked(operation_id)
        self.workflow.delivery.wake()

    def _record_refusal(self, row, error):
        if (row is None or not isinstance(getattr(row, 'revision', None), int)
                or not isinstance(row.document, Mapping)
                or not isinstance(row.document.get('donor_provenance'), Mapping)):
            return None if row is None else getattr(row, 'revision', None)
        fingerprint = _refusal_fingerprint(row.document)
        if fingerprint is None:
            return row.revision
        saved = thaw_json_value(row.document)
        saved['donor_provenance']['chat_delivery_refusal'] = dict(
            reason=type(error).__name__,
            document_sha256=fingerprint,
        )
        try:
            updated = self.comfy.operation_store.save(
                row.document_id,
                saved,
                expected_revision=row.revision,
                command_id='comfy-notice-refused-' + fingerprint,
            )
            return updated.revision
        except JobDocumentConflict:
            return None
        except Exception:
            return row.revision

    def _check_active(self):
        if self.workflow.delivery._stop.is_set():
            raise RuntimeError('Comfy delivery owner is stopping')

    def _notice(self, row):
        doc, failure, _ = _validate_comfy_document(row)
        ids = []
        if doc['state'] == 'completed':
            receipt = doc['final_receipt']
            if (not isinstance(receipt, Mapping) or receipt.get('prompt_id') != doc['prompt_id']
                    or thaw_json_value(receipt.get('artifact_ids')) != doc['artifact_ids']
                    or receipt.get('technical_validation') != 'media_signature_verified'):
                raise ValueError('Comfy completion lacks its native output receipt')
            outputs = receipt.get('outputs')
            if not isinstance(outputs, (tuple, list)):
                raise ValueError('Comfy completion output receipts are missing')
            for output in outputs:
                if not isinstance(output, Mapping):
                    raise ValueError('Comfy completion output receipt is malformed')
                artifact_id = output.get('artifact_id')
                sha256 = output.get('sha256')
                size_bytes = output.get('size_bytes')
                media_type = output.get('media_type')
                if (not isinstance(artifact_id, str) or not artifact_id
                        or not isinstance(sha256, str)
                        or type(size_bytes) is not int
                        or not isinstance(media_type, str)):
                    raise ValueError('Comfy completion output receipt is malformed')
                manifest = self.comfy.artifact_store.get(artifact_id)
                if (manifest is None or manifest.sha256 != sha256
                        or manifest.size_bytes != size_bytes or not same_verified_media_type(manifest.media_type, media_type)):
                    raise ValueError('Comfy completion output differs from its artifact')
                if manifest.artifact_id not in ids:
                    ids.append(manifest.artifact_id)
            if ids != doc['artifact_ids']:
                raise ValueError('Comfy completion artifact list differs from its receipts')
        content = _canonical(dict(schema_version=1, kind='comfy.workflow', operation_id=doc['operation_id'],
            state=doc['state'], worker_generation=doc['worker_generation'], prompt_id=doc['prompt_id'],
            workflow_sha256=doc['workflow_sha256'], output_artifact_id=ids[0] if ids else None,
            artifact_ids=ids[:8], output_count=len(ids), failure_code=None if failure is None else failure.code,
            instruction_authority=False, review_status='not_verified_by_this_notice'))
        validate_comfy_media_notice(content)
        return content

    def _deliver(self, row, *, control=None):
        def check_active():
            self._check_active()
            if control is not None:
                control.check()
        check_active()
        if _has_matching_refusal(row.document):
            return True
        doc, _, _ = _validate_comfy_document(row)
        origin = validate_render_origin(doc['donor_provenance']['chat_delivery_origin'], doc['owner_id'])
        # Validate canonical ownership before any automatic collection side effect.
        capsule = self.fabric._chat_capsule(origin['capsule_id'])
        stream = session_stream_id(capsule.session)
        source = self.fabric.event_store.read_event(stream, origin['event_id'])
        if (stream != origin['stream_id'] or source is None or source.event_hash != origin['event_hash']
                or source.correlation_id != origin['request_id'] or source.event_type != 'chat.user.message'):
            raise PermissionError('Comfy completion lacks its exact canonical origin')
        marker = doc['donor_provenance'].get('chat_delivery_receipt')
        if isinstance(marker, Mapping):
            event = self.fabric.event_store.read_event(stream, marker.get('event_id'))
            if (event is not None and event.event_type == MEDIA_EVENT and event.event_hash == marker.get('event_hash')
                    and event.correlation_id == origin['request_id']):
                value = validate_comfy_media_notice(event.payload.get('content'))
                digest = hashlib.sha256((row.document_id+'\0'+_canonical(origin)+'\0'+event.payload['content']).encode()).hexdigest()
                if (marker.get('notice_sha256') == digest and value['state'] == doc['state']
                        and value['operation_id'] == doc['operation_id']
                        and value['worker_generation'] == doc['worker_generation']
                        and value['workflow_sha256'] == doc['workflow_sha256']
                        and value['prompt_id'] == doc['prompt_id']
                        and (doc['state'] != 'completed' or (
                            value['output_count'] == len(doc['artifact_ids'])
                            and value['artifact_ids'] == doc['artifact_ids'][:8]))):
                    return True  # User cleanup may legitimately delete media after delivery.
        if doc['state'] not in _STATES or doc['cleanup_truth'] != 'known':
            # Existing accepted prompt only: no resubmission or engine startup.
            self.comfy.refresh(row.document_id, check_active=check_active, nonblocking=True,
                client_factory=lambda instance: ComfyPrivateApiClient(instance, timeout_seconds=5,
                    operation_log=self.comfy.operation_log, execution_control=control))
            row = self.comfy.operation_store.load(row.document_id)
            doc, _, _ = _validate_comfy_document(row)
        if doc['state'] not in _STATES or doc['cleanup_truth'] != 'known':
            return False
        check_active()
        content = self._notice(row)
        digest = hashlib.sha256((row.document_id+'\0'+_canonical(origin)+'\0'+content).encode()).hexdigest()
        with self.fabric.event_store.acquire_execution_lease(stream):
            check_active()
            events = self.fabric.event_store.read_correlation(stream, origin['request_id'])
            if not any(event.event_type in {'model.execution.completed', 'model.execution.failed',
                                          'model.execution.cancelled'} for event in events):
                return False
            recorded = self.fabric.event_store.append_command(command_id='comfy-notice-'+digest,
                command={'origin':origin, 'content':content}, stream_id=stream, stream_kind='session',
                session=capsule.session, operation_id=None, correlation_id=origin['request_id'],
                events=(HarnessEventSpec(MEDIA_EVENT, {'content':content}),))[0]
        saved = thaw_json_value(doc)
        saved['donor_provenance'].pop('chat_delivery_refusal', None)
        saved['donor_provenance']['chat_delivery_receipt'] = dict(notice_sha256=digest,
            event_id=recorded.event_id, event_hash=recorded.event_hash)
        self.comfy.operation_store.save(row.document_id, saved, expected_revision=row.revision,
            command_id='comfy-notice-recorded-'+digest)
        return True

    def scan_page(self):
        if not self._scan_lock.acquire(blocking=False):
            return False
        try:
            # Revisit bounded durable pages, including insertions behind the cursor.
            page = self.comfy.operation_store.enumerate_current_checked(after_document_id=self._cursor,
                document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA, limit=8)
            with self._lock:
                for checked in page:
                    row = checked.snapshot
                    if row is None:
                        # Never admitted: no notice is sent for it and nothing is marked delivered.
                        if checked.document_id not in self._damaged_noted and len(self._damaged_noted) < 1024:
                            self._damaged_noted.add(checked.document_id)
                            try:
                                raise checked.error
                            except JobDocumentIntegrityError as error:
                                note_failure("job_document.saved_record_damaged",
                                             "A saved record failed its integrity check; it was left as saved and not used.",
                                             component="comfy_completion_delivery", error=error,
                                             code="job_document.saved_record_damaged",
                                             correlation={"document_id": checked.document_id},
                                             collection=COMFY_OPERATION_DOCUMENT_SCHEMA)
                        continue
                    revision = getattr(row, 'revision', None)
                    if ('chat_delivery_origin' in row.document.get('donor_provenance', {})
                            and row.document_id not in self._pending
                            and not _has_matching_refusal(row.document)
                            and (revision is None or self._settled.get(row.document_id) != revision)):
                        self._admit_locked(row.document_id)
                self._cursor = page[-1].cursor if len(page) == 8 else None
                selected = tuple(self._pending)[:8]
            # One page has one absolute I/O deadline; slow output cannot monopolize
            # the existing shared dispatch owner. Large jobs remain retryable.
            with HTTPExecutionControl(30, self.workflow.delivery._stop) as control:
                for operation_id in selected:
                    control.check()
                    row = None
                    try:
                        row = self.comfy.operation_store.load(operation_id)
                        done = self._deliver(row, control=control)
                        if done and isinstance(getattr(row, 'revision', None), int):
                            with self._lock:
                                if len(self._settled) < 4096:
                                    self._settled[operation_id] = row.revision
                    except KeyError as note_error:
                        note_failure("comfy.ready_notice_dropped",
                                     "The job record for a finished picture was not found, so its picture-ready chat notice was dropped.",
                                     component="comfy_completion_delivery", error=note_error,
                                     code="comfy.ready_notice_record_missing", correlation={"operation_id": operation_id})
                        done = True
                    except (PermissionError, ValueError, TypeError) as error:
                        settled_revision = self._record_refusal(row, error)
                        if settled_revision is None and row is not None and isinstance(getattr(row, 'revision', None), int):
                            done = False
                        else:
                            note_failure("comfy.ready_notice_given_up",
                                         "A picture-ready chat notice was given up because its delivery was refused or its record was invalid.",
                                         component="comfy_completion_delivery", error=error,
                                         code="comfy.ready_notice_refused", correlation={"operation_id": operation_id})
                            self.failures.append((operation_id, type(error).__name__))
                            if isinstance(settled_revision, int):
                                with self._lock:
                                    if len(self._settled) < 4096:
                                        self._settled[operation_id] = settled_revision
                            done = True
                    except HTTPExecutionStopped:
                        # Rotate the interrupted job before yielding to other deliveries.
                        with self._lock:
                            self._admit_locked(operation_id)
                        raise
                    except Exception as error:
                        if not isinstance(error, HarnessExecutionLeaseUnavailable):  # A busy chat: retried, not a failure.
                            note_failure("comfy.ready_notice_failed",
                                         "A picture-ready chat notice could not be delivered; it will be tried again.",
                                         component="comfy_completion_delivery", error=error,
                                         code="comfy.ready_notice_delivery_failed",
                                         correlation={"operation_id": operation_id})
                        self.failures.append((operation_id, type(error).__name__))
                        done = False
                    with self._lock:
                        if done:
                            self._pending.pop(operation_id, None)
                        else:
                            self._admit_locked(operation_id)
            return len(page) == 8
        except Exception as error:
            if not isinstance(error, (HarnessExecutionLeaseUnavailable, HTTPExecutionStopped)):  # Busy, or stopped.
                note_failure("comfy.ready_scan_failed",
                             "The scan for picture-ready chat notices did not finish; it will be tried again on the next pass.",
                             component="comfy_completion_delivery", error=error, code="comfy.ready_scan_failed")
            self.failures.append(('scan', type(error).__name__))
            return False
        finally:
            self._scan_lock.release()
