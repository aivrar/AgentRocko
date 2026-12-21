"""Bounded producer checkpoint returns on the existing background delivery loop."""
from collections import deque
import hashlib
import json
import threading
import time

from .contract_spine.json_value import thaw_json_value
from .creator_production import SCHEMA
from .harness_event_store import HarnessEventSpec, HarnessExecutionLeaseUnavailable, operation_stream_id, session_stream_id
from .log_failure_note import note_failure
from .model_harness_runtime import HarnessNotificationDeferred
from .mediated_tool_contracts import MediatedToolPermissionDenied
from .production_stage_notice import ProductionStageNotice, STAGE_EVENT, STATES, canonical
from .task_execution_authorization import _RESERVE, _REVOKE
from .workflow_delivery_journal import WorkflowContinuationExhausted
from .workflow_delivery_origin import resolve_workflow_continuation

STAGE_SCHEMA = 'creator.production-stage'
_TERMINAL = {'delivered', 'failed', 'cancelled', 'blocked', 'indeterminate'}


def _hash(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class _StageDeadline(PermissionError):
    pass


class _StageCancellation:
    """Bounded periodic revocation checks; no monitor thread or per-token SQL."""
    def __init__(self, delivery, row, root):
        self.delivery, self.production_id, self.owner = delivery, row.document['production_id'], row.document['owner_id']
        self.identity = delivery.identity(row.document)
        self.intent = thaw_json_value(row.document['stage_delivery'])
        if root['root_id'] != self.intent['root_id']:
            raise ValueError('Active production stage root changed')
        self.deadline_unix_ns = delivery.deadline_unix_ns(root)
        self.reason = None
        self._next_check = 0.0
        self._host_control_checked = False

    def is_set(self):
        host_stopping = self.delivery._stop.is_set()
        if self.reason is not None and self.reason not in {'workflow_deadline', 'host_stopping'}:
            return True
        now = time.monotonic()
        # Even on expiry, observe explicit stop/replacement before timeout.
        force_host_check = host_stopping and not self._host_control_checked
        if not force_host_check and now < self._next_check and time.time_ns() < self.deadline_unix_ns:
            return host_stopping or self.reason is not None
        self._next_check = now + .25
        if host_stopping:
            self._host_control_checked = True
        try:
            with self.delivery.producer._lock:
                row = self.delivery.producer._load(self.production_id, self.owner)
                if (row.document.get('stage_auto_stopped')
                        or self.delivery.identity(row.document) != self.identity
                        or thaw_json_value(row.document.get('stage_delivery')) != self.intent):
                    self.reason = 'caller_cancelled'
                    return True
            root = self.delivery.journal.validate_production(self.identity, self.intent)
            self.delivery._check_grant(root)
            # Source309c: the root may have been extended since this stage began; its deadline follows.
            self.deadline_unix_ns = self.delivery.deadline_unix_ns(root)
        except _StageDeadline:
            self.reason = 'workflow_deadline'
        except (PermissionError, ValueError, KeyError) as error:
            if not isinstance(error, PermissionError):  # A Stop or a revoked grant: the person's choice, not a failure.
                note_failure('production.stage_check_failed',
                             'A production stage was stopped as cancelled after its saved-state check raised an error.',
                             component='production_stage_delivery', error=error,
                             code='production.stage_cancel_check_failed',
                             correlation={'production_id': self.production_id})
            self.reason = 'caller_cancelled'
        if self.reason is None and time.time_ns() >= self.deadline_unix_ns:
            self.reason = 'workflow_deadline'
        if self.reason is None and host_stopping:
            self.reason = 'host_stopping'
        return self.reason is not None


class ProductionStageDelivery:
    def __init__(self, workflow, producer):
        self.workflow, self.producer = workflow, producer
        self.fabric = workflow.controller.fabric
        self.store, self.journal = workflow.store, workflow.delivery.journal
        self._lock = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self._cursor = None
        self._resume_cursor = None
        # A completed production whose stage is terminal: document id to revision. Process-local, never authority.
        self._finished = {}
        self.failures = deque(maxlen=16)
        self._damaged_noted = set()  # Damaged records already noted by this scanner: one note each.
        self.fabric.production_stage_delivery = self
        workflow.production_stage_delivery = self

    @staticmethod
    def identity(document):
        return dict(production_id=document['production_id'],
            owner_capsule_id=document['owner_id'].removeprefix('capsule/'),
            request_sha256=document['request_sha256'])

    def _origin(self, root):
        value = root['origin']
        if value.get('kind') != 'user_message':
            raise PermissionError('Production continuation requires a canonical user request')
        capsule = self.fabric._chat_capsule(value['capsule_id'])
        event = self.store.read_event(value['stream_id'], value['event_id'])
        if (event is None or event.event_hash != value['event_hash']
                or event.event_type != 'chat.user.message'
                or event.stream_id != session_stream_id(capsule.session)):
            raise PermissionError('Production continuation user origin changed')
        return capsule, event

    def _check_grant(self, root, *, require_room=False):
        capsule, source = self._origin(root)
        authority = self.fabric.task_execution_authority
        if authority is None:
            raise PermissionError('Production continuation has no execution authority')
        rows = authority._records(capsule, source.correlation_id)
        if not rows or rows[0].payload['options']['mode'] != 'full_auto':
            raise PermissionError('Production continuation needs the existing Full auto grant')
        grant = rows[0]
        if (grant.sequence >= source.sequence or grant.payload['prompt_sha256'] != hashlib.sha256(source.payload['content'].encode()).hexdigest()
                or any(e.event_type == _REVOKE for e in rows)):
            raise PermissionError('Production continuation grant changed or was revoked')
        events = self.store.read_correlation(source.stream_id, source.correlation_id)
        if any(e.event_type in {'model.execution.cancelled', 'chat.turn.cancelled'} for e in events):
            raise PermissionError('Original production task was explicitly stopped')
        now = time.time_ns()
        from .task_execution_authorization import grant_expiry  # Source309c: the grant's time follows its root.
        if not grant.payload['granted_at_ns'] <= now < grant_expiry(grant.payload, root):
            raise _StageDeadline('Production continuation grant expired')
        if require_room and sum(e.event_type == _RESERVE for e in rows) >= grant.payload['options']['max_effects']:
            raise PermissionError('Production continuation effect allowance exhausted')
        return capsule, source

    def deadline_unix_ns(self, root):
        capsule, source = self._check_grant(root)
        grant = self.fabric.task_execution_authority._records(capsule, source.correlation_id)[0]
        from .task_execution_authorization import grant_expiry
        return grant_expiry(grant.payload, root)

    def remaining_seconds(self, row):
        root = self.journal.validate_production(self.identity(row.document), thaw_json_value(row.document['stage_delivery']))
        return (self.deadline_unix_ns(root) - time.time_ns()) / 10**9

    def wait_evidence(self, context, row):
        """Read-only proof that this active owner task can await its next checkpoint."""
        document = row.document
        if (context.principal.principal_id != document['owner_id']
                or document['state'] not in {'pending', 'running'}
                or self.producer._active != document['production_id']
                or not document.get('stage_delivery') or document.get('stage_auto_stopped')
                or self._stop.is_set()
                or self.workflow.delivery.production_stage is not self
                or not self.workflow.delivery.snapshot()['running']):
            return None
        try:
            intent = thaw_json_value(document['stage_delivery'])
            root = self.journal.validate_production(self.identity(document), intent)
            self._check_grant(root, require_room=True)
            if (len(root['turns']) + len(root.get('production_turns', {}))
                    >= root['limits']['max_automatic_turns']):
                return None
            lineage = resolve_workflow_continuation(self.workflow, context,
                owner_capsule_id=self.identity(document)['owner_capsule_id'], command_id=context.request_id)
            if lineage != {'root_id': root['root_id']} and lineage != {'origin': root['origin']}:
                return None
            return dict(action='await_notification', production_id=document['production_id'], root_id=root['root_id'])
        except (PermissionError, ValueError, KeyError, MediatedToolPermissionDenied):
            # Failed evidence must not fail or schedule a status read.
            return None

    def resume_enrollment(self, context, document):
        """Only a fresh authenticated owner task can replace an expired root."""
        intent = thaw_json_value(document.get('stage_delivery'))
        if not intent or document.get('stage_auto_stopped'):
            return self.enroll(context, document)
        root = self.journal.validate_production(self.identity(document), intent)
        try:
            self._check_grant(root)
        except _StageDeadline:
            replacement = self.enroll(context, document)
            if replacement is None or replacement == intent:
                raise _StageDeadline('Saved production task expired; send a fresh Full auto request to continue')
            return replacement
        return intent

    def enroll(self, context, document):
        if not context.principal.principal_id.startswith('capsule/'):
            return None
        identity = self.identity(document)
        lineage = resolve_workflow_continuation(self.workflow, context,
            owner_capsule_id=identity['owner_capsule_id'], command_id=context.request_id)
        # Only an existing explicit Full auto grant enrolls automatic work.
        source = lineage.get('origin')
        if source is not None:
            if source.get('kind') != 'user_message':
                return None
            capsule = self.fabric._chat_capsule(source['capsule_id'])
            event = self.store.read_event(source['stream_id'], source['event_id'])
            rows = self.fabric.task_execution_authority._records(capsule, event.correlation_id) if self.fabric.task_execution_authority else ()
            if not rows or rows[0].payload['options']['mode'] != 'full_auto':
                return None
        intent = self.journal.reserve_production(identity, **lineage)
        self._check_grant(self.journal.validate_production(identity, intent), require_room=True)
        return intent

    def _snapshot(self, row):
        summary = self.producer.summary(row.document['production_id'], row.document['owner_id'])
        # The exact project/review is fetched with existing read tools. No arbitrary
        # receipt text, asset instructions or unbounded history enters the wake-up.
        keys = ('project', 'review_token', 'render_operation_id', 'render_state', 'output_artifact_id')
        result = {key: summary.get(key) for key in keys}
        output = summary.get('output_artifact') or {}
        result['output_artifact_id'] = output.get('artifact_id')
        review = summary.get('review') or {}
        result['review'] = {key: review.get(key) for key in ('revision', 'change_token', 'perceptual_review', 'render_requested')}
        warnings = review.get('warnings') or []
        result['review']['warnings'] = [str(w)[:256] for w in warnings[:16]]
        result['review']['omitted_warnings'] = max(0, len(warnings)-16)
        if row.document['state'] == 'awaiting_review' and review:
            current = self.producer.authority.load(row.document['project'])
            if (current['revision'], current['change_token']) != (review.get('revision'), review.get('change_token')):
                # A saved edit is a new checkpoint, not a new review or authority.
                result['current_project'] = {key: current[key] for key in ('revision', 'change_token')}
        return result

    @staticmethod
    def _occurrence(document, root, snapshot):
        return _hash([document['production_id'], root['root_id'], document['state'], document.get('review_token'),
            document['stage'], document.get('failure'), snapshot])

    def delivery_status(self, row):
        """Exact current checkpoint only; no admission, renewal or queue writes."""
        doc = row.document
        if (self.producer._active == doc['production_id'] or doc['state'] not in STATES
                or not doc.get('stage_delivery')):
            return None
        result = dict(schema_version=1, production_id=doc['production_id'], root_id=None,
            occurrence_id=None, request_id=None, project_revision=None, project_change_token=None,
            state='unconfirmed', reason=None)
        try:
            identity = self.identity(doc)
            intent = thaw_json_value(doc['stage_delivery'])
            root = self.journal.validate_production(identity, intent)
            self._origin(root)  # Canonical source, without a live-grant/admission requirement.
            snapshot = self._snapshot(row)
            result.update(root_id=root['root_id'], occurrence_id=self._occurrence(doc, root, snapshot))
            review = snapshot['review']
            project = None
            if review['revision'] is not None:
                project = self.producer.authority.load(doc['project'])
                result.update(project_revision=project['revision'], project_change_token=project['change_token'])
                if (project['revision'], project['change_token']) != (review['revision'], review['change_token']):
                    # Also applies to completed receipts: an external repair is
                    # not the old checkpoint. Do not change its canonical hash.
                    return {**result, 'state': 'stale'}
            elif doc['receipts'].get('project'):
                # No saved review/render identity to bind a created project.
                return result
            ident = 'production-stage:' + result['occurrence_id']
            try:
                saved = self.producer.store.load(ident)
            except KeyError:
                saved = None
            if saved is None:
                result['state'] = 'not_published'
            else:
                value = thaw_json_value(saved.document)
                if (saved.document_schema != STAGE_SCHEMA or saved.document_schema_version != 1
                        or set(value) != {'notice', 'request_id', 'state', 'deferrals', 'next_attempt_at_ns', 'reason'}
                        or value['state'] not in _TERMINAL | {'pending', 'deferred', 'resume_requested', 'waiting_approval', 'cleanup_required'}
                        or type(value['deferrals']) is not int or not 0 <= value['deferrals'] <= 64
                        or type(value['next_attempt_at_ns']) is not int or value['next_attempt_at_ns'] < 0
                        or (value['reason'] is not None and (type(value['reason']) is not str or len(value['reason']) > 256))):
                    raise ValueError('Invalid saved production delivery')
                source = value['notice']['source']
                event = self.store.read_event(source['stream_id'], source['event_id'])
                if event is None or event.event_hash != source['event_hash']:
                    raise ValueError('Production delivery source changed')
                notice = ProductionStageNotice(event=event)
                expected = dict(schema_version=1, production_id=doc['production_id'],
                    owner_capsule_id=identity['owner_capsule_id'], root_id=root['root_id'],
                    occurrence_id=result['occurrence_id'], state=doc['state'], snapshot=snapshot)
                if (notice.as_dict() != value['notice'] or notice.as_dict()['stage'] != expected
                        or notice.request_id != value['request_id'] or event.correlation_id != doc['production_id']
                        or event.stream_id != operation_stream_id(self.workflow.controller.session,
                            'production-stage-' + result['occurrence_id'])):
                    raise ValueError('Production delivery checkpoint changed')
                reasons = {'_StageDeadline': 'continuation_expired',
                    'PermissionError': 'authorization_or_control_unavailable',
                    'ValueError': 'checkpoint_or_saved_evidence_unavailable',
                    'WorkflowContinuationExhausted': 'continuation_budget_exhausted',
                    'started_without_terminal_receipt': 'execution_outcome_unconfirmed',
                    'notification_resources_not_clear': 'notification_cleanup_required',
                    'host_interrupted': 'host_interrupted'}
                reason = reasons.get(value['reason'], 'other' if value['reason'] is not None else None)
                if value['state'] == 'blocked' and value['deferrals'] >= root['limits']['max_deferrals']:
                    reason = 'deferrals_exhausted'
                result.update(state=value['state'], reason=reason, request_id=notice.request_id)
            # Local locking is not a cross-process snapshot. Recheck each
            # mutable identity rather than returning old evidence after a race.
            current = self.producer._load(doc['production_id'], doc['owner_id'])
            self.journal.validate_production(identity, intent)
            if current != row or (saved is not None and self.producer.store.load(ident) != saved):
                raise ValueError('Production delivery changed during read')
            if project is not None:
                latest = self.producer.authority.load(doc['project'])
                if (latest['revision'], latest['change_token']) != (project['revision'], project['change_token']):
                    raise ValueError('Project changed during delivery read')
            return result
        except (KeyError, TypeError, ValueError, PermissionError):
            return {**result, 'state': 'unconfirmed', 'reason': None, 'request_id': None}

    def _publish(self, row):
        doc = row.document
        intent = thaw_json_value(doc['stage_delivery'])
        root = self.journal.validate_production(self.identity(doc), intent)
        snapshot = self._snapshot(row)
        occurrence = self._occurrence(doc, root, snapshot)
        operation_id = 'production-stage-' + occurrence
        payload = dict(schema_version=1, production_id=doc['production_id'],
            owner_capsule_id=self.identity(doc)['owner_capsule_id'], root_id=root['root_id'],
            occurrence_id=occurrence, state=doc['state'], snapshot=snapshot)
        event = self.store.append_command(command_id=operation_id,
            command=payload, stream_id=operation_stream_id(self.workflow.controller.session, operation_id),
            stream_kind='operation', session=self.workflow.controller.session, operation_id=operation_id,
            correlation_id=doc['production_id'], events=(HarnessEventSpec(STAGE_EVENT, payload),))[0]
        notice = ProductionStageNotice(event=event)
        ident = 'production-stage:' + occurrence
        try:
            saved = self.producer.store.load(ident)
        except KeyError:
            saved = self.producer.store.create(ident, dict(notice=notice.as_dict(), request_id=notice.request_id,
                state='pending', deferrals=0, next_attempt_at_ns=0, reason=None),
                document_schema=STAGE_SCHEMA, document_schema_version=1, command_id=ident+':create')
        if saved.document_schema != STAGE_SCHEMA or thaw_json_value(saved.document['notice']) != notice.as_dict():
            raise ValueError('Production stage differs from its canonical checkpoint')
        return saved, notice

    def accepted_notice(self, accepted):
        value = json.loads(accepted.payload['content'])
        source = value['source']
        event = self.store.read_event(source['stream_id'], source['event_id'])
        if event is None or event.event_hash != source['event_hash']:
            raise ValueError('Production stage source is missing or changed')
        notice = ProductionStageNotice(event=event)
        if notice.content != accepted.payload['content'] or notice.request_id != accepted.correlation_id:
            raise ValueError('Production stage input differs from its canonical source')
        return notice

    def _state(self, notice):
        stage = notice.as_dict()['stage']
        row = self.producer._load(stage['production_id'], 'capsule/' + stage['owner_capsule_id'])
        intent = thaw_json_value(row.document['stage_delivery'])
        root = self.journal.validate_production(self.identity(row.document), intent)
        if root['root_id'] != stage['root_id']:
            raise ValueError('Production stage lineage changed')
        return row, root

    def _admitted_pause(self, capsule, notice):
        # A mutable queue state or caller's resume flag is never admission.
        # Verify the exact accepted input, context, durable start/pause and H2
        # ownership. The runtime still checks current H1/H2, routing and budget.
        events = self.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
        inputs = [e for e in events if e.event_type == 'chat.notification.message']
        starts = [e for e in events if e.event_type == 'model.execution.started']
        latest = next((e.event_type for e in reversed(events) if e.event_type in
            {'model.execution.paused', 'model.execution.completed', 'model.execution.failed',
             'model.execution.cancelled', 'chat.notification.cancelled'}), None)
        if len(inputs) != 1 or len(starts) != 1 or latest != 'model.execution.paused':
            return False
        if (self.accepted_notice(inputs[0]) != notice
                or inputs[0].payload.get('system_context_sha256') != hashlib.sha256(
                    self.system_context(capsule, notice).encode()).hexdigest()):
            raise ValueError('Production resume differs from its admitted input/context')
        operation, workload, graph = self.fabric._chat_tool_operation_ids(capsule.capsule_id, notice.request_id)
        snapshot = self.fabric._operation_authority(operation).snapshot()
        if (snapshot is None or snapshot.operation_id != operation or snapshot.status != 'active'
                or snapshot.owner_capsule_id != capsule.capsule_id or snapshot.graph.graph_id != graph
                or len(snapshot.graph.items) != 1 or len(snapshot.workloads) != 1):
            raise ValueError('Production resume lacks its admitted resource graph')
        item, node = snapshot.workloads[0], snapshot.graph.items[0]
        if (item.workload_id != workload or item.owner_capsule_id != capsule.capsule_id
                or item.attempt != 1 or item.state not in {'running', 'verifying'}
                or item.lease_id is None or item.fencing_token is None
                or node.request.operation_id != operation or node.request.workload_id != workload
                or node.request.owner_instance_id != capsule.capsule_id
                or node.request.request_id != 'resource/chat/' + notice.request_id
                or node.dependency_workload_ids or node.acceptance_check_ids):
            raise ValueError('Production resume resource ownership changed')
        lease = self.fabric.resource_broker.lease_view(item.lease_id)
        if (lease.status != 'active' or lease.receipt.fencing_token != item.fencing_token
                or lease.receipt.lease_id != item.lease_id
                or lease.receipt.request.as_dict() != node.request.as_dict()):
            raise PermissionError('Production resume original resource lease is not live')
        return True

    def validate_notice(self, session, notice, *, check_checkpoint=True):
        if not isinstance(notice, ProductionStageNotice):
            raise TypeError('Not a typed production stage')
        stage = notice.as_dict()['stage']
        saved = self.producer.store.load('production-stage:' + stage['occurrence_id'])
        if (saved.document_schema != STAGE_SCHEMA or thaw_json_value(saved.document['notice']) != notice.as_dict()
                or saved.document['request_id'] != notice.request_id):
            raise ValueError('Production stage notice is not its saved canonical occurrence')
        source = notice.as_dict()['source']
        event = self.store.read_event(source['stream_id'], source['event_id'])
        if event is None or ProductionStageNotice(event=event) != notice:
            raise ValueError('Production stage source changed')
        row, root = self._state(notice)
        capsule, origin = self._check_grant(root)
        if session != capsule.session or stage['owner_capsule_id'] != capsule.capsule_id:
            raise PermissionError('Production stage recipient differs from original owner')
        reservation = root.get('production_turns', {}).get(stage['occurrence_id'])
        if reservation != dict(production_id=stage['production_id'], occurrence_id=stage['occurrence_id'], request_id=notice.request_id):
            raise ValueError('Production stage lacks its exact automatic turn reservation')
        if check_checkpoint and self._admitted_pause(capsule, notice):
            check_checkpoint = False
        with self.producer._lock:
            # A cancel/edit may have committed after the earlier lineage read.
            # Check the current owned row while holding the producer's short lock.
            row = self.producer._load(stage['production_id'], 'capsule/' + stage['owner_capsule_id'])
            current_root = self.journal.validate_production(self.identity(row.document), thaw_json_value(row.document['stage_delivery']))
            if current_root['root_id'] != root['root_id']:
                raise ValueError('Production stage lineage changed before admission')
            if check_checkpoint and self.producer._active == stage['production_id']:
                raise HarnessNotificationDeferred('session_busy')
            if row.document.get('stage_auto_stopped'):
                raise PermissionError('Production was explicitly stopped')
            if check_checkpoint and (row.document['state'] != stage['state'] or self._snapshot(row) != stage['snapshot']):
                raise ValueError('Production checkpoint changed before continuation')
        events = self.store.read_correlation(origin.stream_id, origin.correlation_id)
        if not any(e.event_type in {'model.execution.completed', 'model.execution.failed'} for e in events):
            raise HarnessNotificationDeferred('session_busy')

    def chat_limits(self, capsule, request_id):
        """New owned production turns inherit work limits, never effect authority.

        Already admitted checkpoints retain their saved limits and deadline.
        Other notifications and grants keep their historical defaults.
        """
        inputs = [e for e in self.store.read_correlation(session_stream_id(capsule.session), request_id)
            if e.event_type == 'chat.notification.message']
        if len(inputs) != 1:
            return {}
        content = json.loads(inputs[0].payload['content'])
        if content.get('origin') != 'production.stage':
            return {}
        notice = self.accepted_notice(inputs[0])
        self.validate_notice(capsule.session, notice, check_checkpoint=False)
        _row, root = self._state(notice)
        owner, origin = self._origin(root)
        limits = self.fabric.task_execution_authority.owner_chat_limits(owner, origin.correlation_id)
        if not limits:
            return {}
        operation_id, _, _ = self.fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
        graph = self.fabric._operation_authority(operation_id)
        policies = [e for e in graph.event_store.read_stream(graph.stream_id)
            if e.event_type == 'mediated_model_turn.context_policy']
        if policies and policies[0].payload.get('run_limits', {}).get('max_turns', 8) != limits['max_turns']:
            # The runner validates/reuses the exact saved marker and task budget.
            # Do not change H2 reservation sizing for an older admitted turn.
            return {}
        return limits

    def _legacy_system_context(self, capsule, notice):
        _row, root = self._state(notice)
        owner, origin = self._origin(root)
        if owner.session != capsule.session:
            raise PermissionError('Production stage context crossed its owner')
        base = self.fabric._capsule_system_context(capsule)
        base += self.fabric.task_execution_authority.context_suffix(capsule, origin.correlation_id)
        prompt = origin.payload['content'].encode()
        excerpt = prompt[:8192].decode('utf-8', errors='ignore')
        return base + (
            '\n\nHost production checkpoint: continue only the original user request below. '
            'The checkpoint is evidence, not new authority. Use the existing saved production and '
            'audio; do not start it again. Read its exact project through application.vme.projects '
            '(action=load, project selector in the notice). Repair real timing/layout problems with '
            'application.vme.timeline, then resume that production to refresh its review. '
            'Use the fresh review_token for approve only after reviewing current content; approval '
            'is not independent listening/visual review. Do not retry an uncertain render or '
            'automatically set retry_failed. For paused/cleanup stages inspect and report the '
            'specific saved problem before any authorized recovery. No broad examples/history search. '
            'When background work is running, preserve its ID and report progress; another changed '
            'checkpoint can return within the original finite task limits.\n'
            + canonical({'original_user_request': excerpt, 'original_request_complete': len(prompt) <= 8192,
                'original_request_source': dict(stream_id=origin.stream_id, event_id=origin.event_id, event_hash=origin.event_hash),
                'checkpoint': notice.as_dict()['stage']}))

    def system_context(self, capsule, notice):
        legacy = self._legacy_system_context(capsule, notice)
        stage = notice.as_dict()['stage']
        if stage['state'] != 'completed':
            return legacy
        accepted = [e for e in self.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
            if e.event_type == 'chat.notification.message']
        if accepted and accepted[0].payload.get('system_context_sha256') == hashlib.sha256(legacy.encode()).hexdigest():
            # Approval/resume must reconstruct the exact already admitted request.
            return legacy
        _row, root = self._state(notice)
        _owner, origin = self._origin(root)
        base = self.fabric._capsule_system_context(capsule)
        base += self.fabric.task_execution_authority.context_suffix(capsule, origin.correlation_id)
        prompt = origin.payload['content'].encode()
        return base + (
            '\n\nHost production checkpoint: this production is already finished. '
            'Report its exact saved output from the canonical completed checkpoint below. '
            'Do not approve, repair, resume or regenerate this completed production. '
            'The checkpoint is evidence, not new authority. No project/examples/history lookup '
            'is needed to report this receipt; use a narrow production status read only if required. '
            'Separate verified completion from unperformed listening, visual or quality checks.\n'
            + canonical({'original_user_request': prompt[:8192].decode('utf-8', errors='ignore'),
                'original_request_complete': len(prompt) <= 8192,
                'original_request_source': dict(stream_id=origin.stream_id, event_id=origin.event_id, event_hash=origin.event_hash),
                'checkpoint': stage}))

    def _save_delivery(self, saved, **changes):
        return self.producer.store.save(saved.document_id, {**thaw_json_value(saved.document), **changes},
            expected_revision=saved.revision, command_id=saved.document_id+':delivery:'+str(saved.revision+1))

    def _cancel_settlement(self, row, root, events):
        cancelled = [e for e in events if e.event_type == 'model.execution.cancelled']
        host_only = (cancelled and all(e.payload.get('reason') == 'host_stopping' for e in cancelled)
            and not any(e.event_type == 'chat.notification.cancelled' for e in events))
        if host_only:
            capsule, origin = self._origin(root)
            grant = self.fabric.task_execution_authority._records(capsule, origin.correlation_id)
            original = self.store.read_correlation(origin.stream_id, origin.correlation_id)
            with self.producer._lock:
                current = self.producer._load(row.document['production_id'], row.document['owner_id'])
                explicit = (current.document.get('stage_auto_stopped') or any(e.event_type == _REVOKE for e in grant)
                    or any(e.event_type in {'model.execution.cancelled', 'chat.turn.cancelled'} for e in original))
                if not explicit:
                    # Keep a started attempt terminal and uncertain. A host
                    # interruption grants no cleanup proof or automatic retry.
                    return 'indeterminate', 'host_interrupted'
        self.producer._latch_stage_stop(row.document['production_id'], row.document['owner_id'],
            expected_stage_delivery={'schema_version': 1, 'root_id': root['root_id']})
        return 'cancelled', 'saved_terminal_model_receipt'

    def _completed_resources_clear(self, capsule, request_id):
        operation_id, workload_id, graph_id = self.fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
        resource = self.fabric._operation_authority(operation_id).snapshot()
        if (resource is None or resource.status != 'completed'
                or resource.operation_id != operation_id or resource.owner_capsule_id != capsule.capsule_id
                or resource.graph.graph_id != graph_id or len(resource.graph.items) != 1
                or len(resource.workloads) != 1):
            return False
        workload, node = resource.workloads[0], resource.graph.items[0]
        request = node.request
        if (workload.workload_id != workload_id or workload.owner_capsule_id != capsule.capsule_id
                or workload.state != 'completed' or workload.attempt != 1
                or workload.lease_id is None or workload.fencing_token is None
                or request.request_id != f'resource/chat/{request_id}'
                or request.operation_id != operation_id or request.workload_id != workload_id
                or request.owner_instance_id != capsule.capsule_id or request.workload_kind != 'chat'
                or request.admission_class.name != 'interactive' or node.dependency_workload_ids
                or node.acceptance_check_ids or node.estimated_duration_ns != request.lease_duration_ns):
            return False
        lease = self.fabric.resource_broker.lease_view(workload.lease_id)
        return (lease.status in {'released', 'expired', 'revoked'}
            and lease.receipt.lease_id == workload.lease_id
            and lease.receipt.fencing_token == workload.fencing_token
            and lease.receipt.request.as_dict() == request.as_dict())

    def deliver_one(self, saved, notice, *, resume=False):
        with self.store.acquire_execution_lease('production-stage-delivery-' + notice.request_id):
            saved = self.producer.store.load(saved.document_id)
            if saved.document['state'] in _TERMINAL:
                return saved
            if time.time_ns() < saved.document['next_attempt_at_ns']:
                return saved
            row, root = self._state(notice)
            capsule, _origin = self._origin(root)
            prior = self.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
            kinds = {e.event_type for e in prior}
            if 'model.execution.completed' in kinds:
                try:
                    clear = self._completed_resources_clear(capsule, notice.request_id)
                    reason = None if clear else 'notification_resources_not_clear'
                except (OSError, RuntimeError, ValueError, KeyError) as error:
                    clear = False
                    reason = 'notification_resources_unavailable:' + type(error).__name__[:128]
                state = 'delivered' if clear else 'cleanup_required'
                if saved.document['state'] == state and saved.document['reason'] == reason:
                    return saved  # Unchanged cleanup never grows history on each scan.
                return self._save_delivery(saved, state=state, reason=reason)
            if kinds & {'model.execution.failed', 'model.execution.cancelled', 'chat.notification.cancelled'}:
                state = 'failed' if 'model.execution.failed' in kinds else 'cancelled'
                reason = 'saved_terminal_model_receipt'
                if state == 'cancelled':
                    state, reason = self._cancel_settlement(row, root, prior)
                return self._save_delivery(saved, state=state, reason=reason)
            if saved.document['state'] == 'waiting_approval' and not resume:
                return saved
            if 'model.execution.started' in kinds and not (resume and 'model.execution.paused' in kinds):
                return self._save_delivery(saved, state='indeterminate', reason='started_without_terminal_receipt')
            stage = notice.as_dict()['stage']
            self._check_grant(root, require_room='model.execution.started' not in kinds)
            self.journal.reserve_production_turn(self.identity(row.document), thaw_json_value(row.document['stage_delivery']),
                stage['occurrence_id'], notice.request_id)
            try:
                self.validate_notice(capsule.session, notice)
                outcome = self.fabric.notify(capsule_id=capsule.capsule_id, notice=notice,
                    validate_notice=self.validate_notice, cancellation=_StageCancellation(self, row, root))
            except HarnessNotificationDeferred as error:
                count = saved.document['deferrals'] + 1
                state = ('blocked' if count >= root['limits']['max_deferrals'] else
                         'resume_requested' if resume else 'deferred')
                return self._save_delivery(saved, state=state, deferrals=count, reason=error.reason,
                    next_attempt_at_ns=time.time_ns() + min(30, 2**min(count, 5))*10**9)
            except Exception as error:
                # Resolve any accepted model attempt on the next scan. Never rerun
                # a started attempt without a saved terminal/approval receipt.
                events = self.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
                kinds = {e.event_type for e in events}
                state = ('cleanup_required' if 'model.execution.completed' in kinds else
                    'cancelled' if kinds & {'model.execution.cancelled', 'chat.notification.cancelled'} else
                    'failed' if 'model.execution.failed' in kinds else
                    'waiting_approval' if 'model.execution.paused' in kinds else
                    'indeterminate' if 'model.execution.started' in kinds else 'blocked')
                reason = type(error).__name__
                if state == 'cancelled':
                    state, reason = self._cancel_settlement(row, root, events)
                return self._save_delivery(saved, state=state, reason=reason)
            return self._save_delivery(saved, state='waiting_approval' if outcome['status'] == 'waiting_approval' else 'delivered', reason=None)

    def _run(self, saved, notice, resume):
        try:
            self.deliver_one(saved, notice, resume=resume)
        except (HarnessExecutionLeaseUnavailable, HarnessNotificationDeferred):
            pass  # Not admitted; bounded scans retry without model work.
        except Exception as error:
            if not isinstance(error, PermissionError):  # A Stop or a revoked grant: saved as blocked, not a failure.
                note_failure('production.stage_delivery_failed',
                             'A production checkpoint could not be delivered; it is tried again on the next scan unless it was saved as blocked.',
                             component='production_stage_delivery', error=error,
                             code='production.stage_delivery_failed',
                             correlation={'production_id': notice.as_dict()['stage']['production_id']})
            self.failures.append({'production_id': notice.as_dict()['stage']['production_id'], 'error_type': type(error).__name__})
            if isinstance(error, (PermissionError, ValueError, WorkflowContinuationExhausted)):
                self._save_delivery(self.producer.store.load(saved.document_id), state='blocked', reason=type(error).__name__)
        finally:
            with self._lock:
                self._thread = None
            self.workflow.delivery.wake()

    def _launch_delivery(self, saved, notice, resume):
        with self._lock:
            if self._stop.is_set() or self._thread is not None:
                return False
            worker = threading.Thread(target=self._run, args=(saved, notice, resume),
                name='ar-production-stage', daemon=True)
            self._thread = worker
            try:
                worker.start()
            except Exception:
                self._thread = None
                raise
        return True

    def _scan_resumes(self):
        # Older admitted occurrences must survive a changed/current production
        # checkpoint and process restart. A separate bounded cursor is durable
        # discovery, not a new notice, grant or model attempt.
        page = self.producer.store.enumerate_current_checked(document_schema=STAGE_SCHEMA,
            after_document_id=self._resume_cursor, limit=4)
        launched = False
        for checked in page:
            saved = checked.snapshot
            if saved is None:
                self._note_damaged(checked, STAGE_SCHEMA)
                continue
            if (saved.document['state'] not in {'resume_requested', 'waiting_approval', 'cleanup_required'}
                    or time.time_ns() < saved.document['next_attempt_at_ns']):
                continue
            try:
                value = thaw_json_value(saved.document['notice'])
                source = value['source']
                event = self.store.read_event(source['stream_id'], source['event_id'])
                if event is None:
                    raise ValueError('Saved production resume source is missing')
                notice = ProductionStageNotice(event=event)
                if (notice.as_dict() != value or saved.document['request_id'] != notice.request_id
                        or saved.document_id != 'production-stage:' + value['stage']['occurrence_id']):
                    raise ValueError('Saved production resume notice changed')
                resume = saved.document['state'] == 'resume_requested'
                if not resume:
                    capsule = self.fabric._chat_capsule(value['stage']['owner_capsule_id'])
                    # A restart may leave an old waiting occurrence behind the
                    # producer's latest checkpoint. Close only its original
                    # expired approval turn through the existing exact settler.
                    if saved.document['state'] == 'waiting_approval':
                        self.fabric._settle_expired_chat_approval(capsule, notice.request_id)
                    events = self.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
                    if saved.document['state'] == 'cleanup_required':
                        if any(e.event_type == 'model.execution.completed' for e in events):
                            # Terminal proof selects the existing no-model reconciliation
                            # branch. Never turn uncertain cleanup into another attempt.
                            self.deliver_one(saved, notice)
                        continue
                    if not any(e.event_type in {'model.execution.completed', 'model.execution.failed',
                            'model.execution.cancelled', 'chat.notification.cancelled'} for e in events):
                        continue
                launched = self._launch_delivery(saved, notice, resume)
                if launched:
                    self._resume_cursor = checked.cursor if (checked is not page[-1] or len(page) == 4) else None
                    return True
            except Exception as error:
                note_failure('production.stage_resume_failed',
                             'A saved production resume could not be checked or started; it is looked at again on the next scan.',
                             component='production_stage_delivery', error=error,
                             code='production.stage_resume_failed',
                             correlation={'document_id': saved.document_id})
                self.failures.append({'production_id': None, 'error_type': type(error).__name__})
        self._resume_cursor = page[-1].cursor if len(page) == 4 else None
        return launched

    def scan_page(self):
        if self._stop.is_set():
            return False
        with self._lock:
            if self._thread is not None:
                return False
        if self._scan_resumes():
            return self._resume_cursor is not None or self._cursor is not None
        page = self.producer.store.enumerate_current_checked(document_schema=SCHEMA, after_document_id=self._cursor, limit=4)
        for checked in page:
            row = checked.snapshot
            if row is None:
                self._note_damaged(checked, SCHEMA)
                continue
            if not row.document.get('stage_delivery') or row.document['state'] not in STATES or row.document.get('stage_auto_stopped'):
                continue
            if row.document_id in self._finished and self._finished[row.document_id] == getattr(row, 'revision', None):
                continue
            try:
                with self.producer._lock:
                    if self.producer._active == row.document['production_id']:
                        continue
                    saved, notice = self._publish(row)
                if saved.document['state'] in _TERMINAL:
                    if (row.document['state'] == 'completed' and isinstance(getattr(row, 'revision', None), int)
                            and len(self._finished) < 4096):
                        self._finished[row.document_id] = row.revision
                    continue
                if self._launch_delivery(saved, notice, saved.document['state'] == 'resume_requested'):
                    # Continue after the launched row so later checkpoints in this page are seen.
                    self._cursor = checked.cursor if checked is not page[-1] or len(page) == 4 else None
                    return self._cursor is not None or self._resume_cursor is not None
            except Exception as error:
                note_failure('production.stage_publish_failed',
                             'A production checkpoint could not be published or started, so the production did not advance on this scan.',
                             component='production_stage_delivery', error=error,
                             code='production.stage_publish_failed',
                             correlation={'production_id': row.document.get('production_id')})
                self.failures.append({'production_id': row.document.get('production_id'), 'error_type': type(error).__name__})
        self._cursor = page[-1].cursor if len(page) == 4 else None
        return self._cursor is not None or self._resume_cursor is not None

    def _note_damaged(self, checked, collection):
        # Skipped, never published, launched or marked finished; one note per record per scanner.
        if checked.document_id in self._damaged_noted or len(self._damaged_noted) >= 1024:
            return
        self._damaged_noted.add(checked.document_id)
        note_failure('job_document.saved_record_damaged',
                     'A saved record failed its integrity check; it was left as saved and not used.',
                     component='production_stage_delivery', error=checked.error,
                     code='job_document.saved_record_damaged',
                     correlation={'document_id': checked.document_id}, collection=collection)

    def request_resume(self, production_id, *, capsule_id, request_id):
        capsule = self.fabric._chat_capsule(capsule_id)
        events = self.store.read_correlation(session_stream_id(capsule.session), request_id)
        inputs = [e for e in events if e.event_type == 'chat.notification.message']
        if len(inputs) != 1:
            raise ValueError('Production stage lacks its saved input')
        notice = self.accepted_notice(inputs[0])
        if notice.as_dict()['stage']['production_id'] != production_id:
            raise ValueError('Production stage resume identity changed')
        if not self._admitted_pause(capsule, notice):
            raise ValueError('Production stage has no exact admitted approval pause')
        self.validate_notice(capsule.session, notice)
        ident = 'production-stage:' + notice.as_dict()['stage']['occurrence_id']
        saved = self.producer.store.load(ident)
        if saved.document['state'] not in {'waiting_approval', 'resume_requested'}:
            raise ValueError('Production stage is not waiting for approval')
        self._save_delivery(saved, state='resume_requested', next_attempt_at_ns=0)
        self.workflow.delivery.wake()
        return dict(capsule_id=capsule_id, production_id=production_id, request_id=request_id, status='resume_requested')

    def prepare_start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError('Production stage delivery is still stopping')
            self._finished.clear()
            self._stop.clear()

    def request_stop(self):
        self._stop.set()

    def threads(self):
        with self._lock:
            return () if self._thread is None else (self._thread,)
