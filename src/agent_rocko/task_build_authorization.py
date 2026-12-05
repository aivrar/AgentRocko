"""User-request authority for bounded isolated builds in the existing harness.

Grants and candidate reservations use H1. Exact actions still use the existing
mediated approval and H4 qualification/review paths. This grants no promotion,
network, shell, installed-source write, or unrelated-task authority.
"""
import hashlib
import json
import re
import time
from collections.abc import Mapping
from contextlib import nullcontext

from .application_services import ApplicationPrincipal, ApplicationServiceContext
from .harness_event_store import HarnessEventSpec, session_stream_id
from .mediated_tool_contracts import (
    MediatedToolApproval, MediatedToolGrantRefused, MediatedToolInvalidArguments, MediatedToolPermissionDenied,
    _canonical_json as _canonical_tool_json,
)
from .workflow_delivery_origin import resolve_workflow_continuation
from .self_build_task_tools import TASK_BUILD_EFFECT_TOOLS, TASK_BUILD_TYPED_REQUESTS
from .self_build_workspace import (
    SelfBuildAssessmentRefused, SelfBuildCandidateNotFound, SelfBuildInvalidCandidateId,
    SelfBuildProposalReferenceError,
)

_GRANTED = 'task.isolated_build.granted'
_RESERVED = 'task.isolated_build.candidate_reserved'
_TOOL = 'application.self_build.manage.effects'
_ACTIONS = {'assess', 'propose', 'prepare', 'prepare_saved', 'qualify', 'review', 'baseline'}


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def _require(condition, message):
    if not condition:
        raise MediatedToolPermissionDenied(message)


def _refuse(condition, message):
    """B2: the build grant itself refuses this call; the executor answers it as a refused call. Identity, lineage and
    record checks keep _require and end the turn."""
    if not condition:
        raise MediatedToolGrantRefused(message)


def _reference(event):
    return {key: getattr(event, key) for key in ('stream_id', 'event_id', 'event_hash')}


def validate_build_options(value):
    if (not isinstance(value, Mapping) or not {'max_candidates'} <= set(value)
            or not set(value) <= {'max_candidates', 'review_candidate_ids', 'qualify_candidate_ids', 'full_auto'}
            or type(value['max_candidates']) is not int or not 0 <= value['max_candidates'] <= 8
            or value.get('full_auto', True) is not True):
        raise ValueError('isolated_builds requires max_candidates between 0 and 8')
    result = dict(value)
    for field in ('review_candidate_ids', 'qualify_candidate_ids'):
        if field not in value:
            continue
        candidates = value[field]
        if (not isinstance(candidates, (list, tuple)) or len(candidates) > 8
                or any(not isinstance(item, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}', item) is None for item in candidates)
                or len(set(candidates)) != len(candidates)):
            raise ValueError(f'{field} requires up to8 unique candidate IDs')
        result[field] = list(candidates)
    return result


class TaskBuildAuthorization:
    def __init__(self, runtime):
        self.runtime = runtime
        self.fabric = runtime.controller.fabric
        self.store = self.fabric.event_store

    @staticmethod
    def _correlation(capsule_id, request_id):
        return 'task-build/' + _hash([capsule_id, request_id])

    def _records(self, capsule, request_id):
        records = self.store.read_correlation(session_stream_id(capsule.session),
            self._correlation(capsule.capsule_id, request_id))
        _require(len(records) <= 9, 'isolated-build authority history exceeds its bound')
        if records:
            _require(records[0].event_type == _GRANTED and
                all(e.event_type == _RESERVED for e in records[1:]),
                'isolated-build authority history is invalid')
            value = records[0].payload
            version = value.get('schema_version')
            source_fields = ({'prompt_sha256'} if version == 1 else
                             {'workflow_id', 'workflow_config_sha256', 'root_id'})
            _require(set(value) == {'schema_version', 'capsule_id', 'request_id',
                'options', 'granted_by', 'granted_at_ns', 'expires_at_ns'} | source_fields
                and type(version) is int and version in {1, 2}
                and value['capsule_id'] == capsule.capsule_id and value['request_id'] == request_id,
                'isolated-build grant identity is invalid')
            validate_build_options(value['options'])
            digest = value['prompt_sha256'] if version == 1 else value['workflow_config_sha256']
            _require(isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest) is not None
                and isinstance(value['granted_by'], str)
                and (value['granted_by'] == 'user' or value['granted_by'].startswith('first-party-ui:'))
                and type(value['granted_at_ns']) is int and type(value['expires_at_ns']) is int
                and 0 < value['granted_at_ns'] < value['expires_at_ns']
                and value['expires_at_ns'] - value['granted_at_ns'] <= 86400 * 1_000_000_000,
                'isolated-build grant bounds are invalid')
            if version == 2:
                _require(isinstance(value['workflow_id'], str)
                    and request_id == self._workflow_request(value['workflow_id'])
                    and isinstance(value['root_id'], str)
                    and re.fullmatch('workflow-root-[0-9a-f]{64}', value['root_id']) is not None,
                    'manual workflow grant source is invalid')
            for event in records[1:]:
                reservation = event.payload
                _require(set(reservation) == {'request_sha256', 'proposer_capsule_id'}
                    and isinstance(reservation['request_sha256'], str)
                    and re.fullmatch('[0-9a-f]{64}', reservation['request_sha256']) is not None
                    and isinstance(reservation['proposer_capsule_id'], str)
                    and 1 <= len(reservation['proposer_capsule_id']) <= 128,
                    'isolated-build reservation is invalid')
            _require(len(records) - 1 <= value['options']['max_candidates'],
                'isolated-build reservations exceed the user limit')
        return records

    def grant(self, principal, *, capsule_id, request_id, prompt, options, execution_lease=None):
        options = validate_build_options(options)
        _require(principal.authenticated and not principal.remote and
            (principal.principal_id == 'user' or principal.principal_id.startswith('first-party-ui:')),
            'isolated builds require an explicit local user request')
        capsule = self.fabric._chat_capsule(capsule_id)
        correlation = self._correlation(capsule_id, request_id)
        _require(self.fabric.harness is not None, 'isolated builds require the active model harness')
        stream_id = session_stream_id(capsule.session)
        session_lease = (self.store.acquire_execution_lease(stream_id) if execution_lease is None
                         else nullcontext(self.store.validate_execution_lease(execution_lease, stream_id)))
        with session_lease, self.store.acquire_execution_lease(correlation):
            # Initialize the canonical session through its existing owner before
            # writing task metadata. A grant must not become its first record.
            self.fabric.harness.runtime._ensure_session(capsule.session, policy_only=True)
            records = self._records(capsule, request_id)
            now = max(time.time_ns(), 1)
            grant = dict(schema_version=1, capsule_id=capsule_id, request_id=request_id,
                prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(), options=options,
                granted_by=principal.principal_id, granted_at_ns=now,
                expires_at_ns=now + self.runtime.delivery.journal.limits.lifetime_seconds * 1_000_000_000)
            if records:
                old = dict(records[0].payload)
                old['options'] = validate_build_options(old['options'])
                grant.update(granted_at_ns=old['granted_at_ns'], expires_at_ns=old['expires_at_ns'])
                _require(grant == old, 'request already has different isolated-build authority')
            prior = self.store.read_correlation(stream_id, request_id)
            if records and any(e.event_type == 'model.execution.completed' for e in prior):
                messages = [e for e in prior if e.event_type == 'chat.user.message']
                _require(len(messages) == 1 and messages[0].payload.get('content') == prompt,
                    'completed request differs from its canonical user message')
                # Exact saved reply only; no renewed grant or candidate action.
                return _reference(records[0])
            for candidate_id in set(options.get('review_candidate_ids', ())) | set(options.get('qualify_candidate_ids', ())):
                self.fabric.self_build.candidate(candidate_id)
            if records:
                return _reference(records[0])
            _require(not prior, 'an existing chat request cannot gain isolated-build authority')
            events = self.store.append_command(command_id=correlation, command=grant,
                stream_id=session_stream_id(capsule.session), stream_kind='session',
                session=capsule.session, operation_id=None, correlation_id=correlation,
                events=(HarnessEventSpec(_GRANTED, grant),))
            return _reference(events[-1])

    @staticmethod
    def _workflow_request(workflow_id):
        return 'workflow-build/' + _hash(workflow_id)

    @staticmethod
    def _local_user(principal):
        if not (principal.authenticated and not principal.remote and
                (principal.principal_id == 'user' or principal.principal_id.startswith('first-party-ui:'))):
            raise PermissionError('isolated builds require an explicit local user request')

    def _manual_origin(self, root):
        origin = root['origin']
        _require(set(origin) == {'kind', 'principal_id', 'session_stream_id',
            'owner_capsule_id', 'command_id', 'workflow_id'}
            and origin['kind'] == 'manual_workflow' and origin['principal_id'] == 'user'
            and origin['session_stream_id'] == session_stream_id(self.runtime.controller.session)
            and isinstance(origin['workflow_id'], str),
            'build permission requires a new manual workflow with Return results to agent enabled')
        return origin

    def grant_workflow(self, principal, *, workflow_id, options, approved_model_call=False):
        """Authorize an exact prepared manual plan before any run can be accepted.

        parity-1: approved_model_call is True only when the orchestrator service saw a model's own effect call that
        the mediated executor approved (application_services.approved_model_call); the plan must still be the
        person's own manual workflow, and the grant is recorded as the person's, as the page's is."""
        if approved_model_call is not True:
            self._local_user(principal)
        options = validate_build_options(options)
        for candidate_id in set(options.get('review_candidate_ids', ())) | set(options.get('qualify_candidate_ids', ())):
            self.fabric.self_build.candidate(candidate_id)
        journal = self.runtime.controller._journal(workflow_id)
        # Match the runner's driver -> journal lock order. request_run also uses
        # the journal mutation lease, so it cannot race a new grant into a run.
        with journal.execution_lease(), journal._mutation():
            snapshot = journal.snapshot()
            config = snapshot['config']
            self.fabric.require_capsule_permission(principal_id=principal.principal_id,
                capsule_id=config['owner_capsule_id'], permission='read_content')
            _require('completion_delivery' in config,
                'build permission requires Return results to agent when saving the workflow')
            root = self.runtime.delivery.journal.validate_workflow(config)
            origin = self._manual_origin(root)
            _require(origin['workflow_id'] == workflow_id
                and origin['owner_capsule_id'] == config['owner_capsule_id'],
                'only the original manual workflow can receive build permission')
            owner = self.fabric._chat_capsule(config['owner_capsule_id'])
            request_id = self._workflow_request(workflow_id)
            correlation = self._correlation(owner.capsule_id, request_id)
            with self.store.acquire_execution_lease(session_stream_id(owner.session)), \
                    self.store.acquire_execution_lease(correlation):
                records = self._records(owner, request_id)
                now = max(time.time_ns(), 1)
                grant = dict(schema_version=2, capsule_id=owner.capsule_id, request_id=request_id,
                    workflow_id=workflow_id, workflow_config_sha256=_hash(config), root_id=root['root_id'],
                    options=options, granted_by='user', granted_at_ns=now,
                    expires_at_ns=min(root['expires_at_ns'], now +
                        self.runtime.delivery.journal.limits.lifetime_seconds * 1_000_000_000))
                if records:
                    old = dict(records[0].payload)
                    old['options'] = validate_build_options(old['options'])
                    grant.update(granted_at_ns=old['granted_at_ns'], expires_at_ns=old['expires_at_ns'])
                    _require(grant == old, 'workflow already has different isolated-build authority')
                    return _reference(records[0])
                _require(snapshot['status'] == 'ready' and snapshot['desired_control'] == 'active'
                    and not snapshot['run_requests'] and not snapshot['rounds']
                    and set(root['workflows']) == {workflow_id} and not root['turns'],
                    'build permission must be granted before the manual workflow or its continuations run')
                _require(now < grant['expires_at_ns'], 'manual workflow continuation expired')
                _require(self.fabric.harness is not None, 'isolated builds require the active model harness')
                self.fabric.harness.runtime._ensure_session(owner.session, policy_only=True)
                events = self.store.append_command(command_id=correlation, command=grant,
                    stream_id=session_stream_id(owner.session), stream_kind='session',
                    session=owner.session, operation_id=None, correlation_id=correlation,
                    events=(HarnessEventSpec(_GRANTED, grant),))
                return _reference(events[-1])

    def _manual_records(self, root):
        origin = self._manual_origin(root)
        owner = self.fabric._chat_capsule(origin['owner_capsule_id'])
        request_id = self._workflow_request(origin['workflow_id'])
        records = self._records(owner, request_id)
        if records:
            value = records[0].payload
            config = self.runtime.controller._journal(origin['workflow_id']).snapshot()['config']
            _require(value['schema_version'] == 2 and value['root_id'] == root['root_id']
                and value['workflow_id'] == origin['workflow_id']
                and value['workflow_config_sha256'] == _hash(config)
                and config['owner_capsule_id'] == owner.capsule_id
                and config['completion_delivery']['root_id'] == root['root_id'],
                'manual build grant differs from its exact workflow')
        return owner, request_id, records

    def _manual_task(self, root, caller):
        if root is None or 'workflow_id' not in root['origin']:
            return None
        owner, request_id, records = self._manual_records(root)
        if not records:
            return None
        grant = records[0]
        now = time.time_ns()
        _refuse(grant.payload['granted_at_ns'] <= now < grant.payload['expires_at_ns'],
                 'isolated-build grant expired')
        _refuse(now < root['expires_at_ns'], 'isolated-build continuation expired')
        return owner, request_id, grant, caller

    def workflow_status(self, workflow_id):
        """Explicit read for the permission panel; no extra polling on workflow reads."""
        snapshot = self.runtime.controller._journal(workflow_id).snapshot()
        config = snapshot['config']
        unavailable = {'state': 'unavailable', 'max_candidates': None, 'reserved_candidates': 0}
        if 'completion_delivery' not in config:
            return unavailable
        root = self.runtime.delivery.journal.validate_workflow(config)
        if root['origin'].get('kind') != 'manual_workflow' or 'workflow_id' not in root['origin']:
            return unavailable
        _, _, records = self._manual_records(root)
        if records:
            value = records[0].payload
            return {'state': 'granted' if time.time_ns() < min(value['expires_at_ns'], root['expires_at_ns']) else 'expired',
                    'max_candidates': value['options']['max_candidates'], 'reserved_candidates': len(records)-1,
                    **{key: list(value['options'][key]) for key in ('review_candidate_ids', 'qualify_candidate_ids')
                       if value['options'].get(key)}}
        ready = (snapshot['status'] == 'ready' and snapshot['desired_control'] == 'active'
                 and not snapshot['run_requests'] and not snapshot['rounds']
                 and root['origin']['workflow_id'] == workflow_id
                 and set(root['workflows']) == {workflow_id} and not root['turns']
                 and time.time_ns() < root['expires_at_ns'])
        return {**unavailable, 'state': 'available' if ready else 'unavailable'}

    def context_suffix(self, capsule, request_id):
        records = self._records(capsule, request_id)
        if not records:
            return ''
        _require(records[0].payload['schema_version'] == 1,
                 'manual workflow permission cannot authorize a chat request')
        full_auto = records[0].payload['options'].get('full_auto') is True
        return (('\n\nHost task authorization: Full auto also lets you change Agent Rocko\u2019s own source as '
            'isolated self-build candidates for this request and its owned workflows '
            f'(up to {records[0].payload["options"]["max_candidates"]} candidates). Use it only when the user asks to '
            'change Agent Rocko itself. Each candidate is built in an isolated copy, qualified in the sandbox and '
            'independently reviewed; it never edits the installed app. ' if full_auto else
            '\n\nHost task authorization: the user permits only the candidate actions specified below for this request '
            f'and its owned workflows (up to {records[0].payload["options"]["max_candidates"]} candidates). ')
            + 'The host records exact approvals for eligible self_build.manage actions. '
            'max_output_tokens limits each model exchange, including reasoning and tool-call JSON, '
            'not just its final handoff. Reserve adequate working output within the route context; '
            'a short candidate_id reply does not imply a small reasoning/tool budget. '
            'Create the permitted capsules, call create_workflow with concrete assignments, '
            'call run_workflow, then return so the children can run. '
            'Installed promotion and other effects still require their separate authorization.'
            + (' For new candidate work, use three separate stages: a sub-orchestrator author with '
            'operation.repository-author.worker, a worker with operation.repository-validation.worker '
            'depending on that author, and an independent reviewer with '
            'operation.repository-analysis.reviewer depending directly on BOTH workers. '
            'Assign self_build.manage to all three capsules. Each stage has its own existing task '
            'budget inside the unchanged overall workflow deadline; choose an adequate finite '
            'workflow deadline for the planned stages. Do not reset deadlines or redraft saved code. '
            'The author workload role is worker, but its capsule_kind must be sub_orchestrator. '
            'Each owned-workflow worker and reviewer also receives the complete host-verified original '
            'user request in original_request.content, separately from the bounded assignment. '
            'Reference supplied code and data there instead of copying large bodies into the assignment '
            'or requiring a candidate-read tool that the author does not have. '
            'Typed author tools are exposed in the child coding phase, not in this coordinator catalog; delegate those calls rather '
            'than searching this catalog or source code for the child schemas. '
            'The author uses application.self_build.assess, .propose, and .prepare_saved, then ends '
            'with only JSON containing candidate_id from preparation. The validation worker reads '
            'that saved dependency, calls .baseline when regression evidence is needed and .qualify, '
            'then returns only JSON containing the same candidate_id. The host verifies these handoffs. '
            'Qualification failure is evidence for reviewer-directed repair, never approval. '
            'The typed schemas contain the exact fields without source-code searches. '
            'The typed propose tool binds the worker capsule as proposer on the host. Do not instruct '
            'a delegated author to use this parent capsule as proposer. Pass the returned proposal_ref '
            'to prepare_saved; the host retrieves the exact saved proposal. Reviewers read candidate evidence '
            'and record review.' if records[0].payload['options']['max_candidates'] > 0 else '')
            + (' Saved candidates explicitly authorized for independent review only: '
               + ', '.join(records[0].payload['options']['review_candidate_ids'])
               + '. Evidence-only workers reading these candidates also require '
               'operation.repository-self-build.worker with capsule_kind=sub_orchestrator, '
               'workload role=worker, self_build.manage, can_create_children=false and '
               'max_descendant_depth=0; operation.repository-analysis.worker '
               'does not expose candidate-read tools. Their final response must be exactly '
               '{"candidate_id":"<the saved candidate ID>"}; do not add a prose summary, '
               'tree, changed paths or check results to this handoff. The independent reviewer '
               'reads those details from the saved host evidence. Use operation.repository-analysis.reviewer '
               'for the independent reviewer. These review grants do not authorize rebuilding, '
               'baseline execution or qualification of those saved candidates.'
               if records[0].payload['options'].get('review_candidate_ids') else '')
            + (' Saved candidates explicitly authorized for fixed qualification and baseline checks: '
               + ', '.join(records[0].payload['options']['qualify_candidate_ids'])
               + '. For recovery, preserve the candidate. Create the checking capsule with '
               'capsule_kind=sub_orchestrator, self_build.manage, can_create_children=false and '
               'max_descendant_depth=0; assign workload role=worker and '
               'routing_phase=operation.repository-self-build.worker. This capsule kind is required '
               'even for checks only; it does not authorize new authoring or descendant creation. '
               'No author stage or author dependency is needed. '
               'Pass the exact saved candidate_id in its assignment and return only that candidate_id JSON. '
               'Read saved check status first; run missing qualification once, not completed checks again. '
               'Use an independent reviewer with operation.repository-analysis.reviewer depending on the validator; '
               'review also requires that candidate in review_candidate_ids. These check grants do not authorize '
               'new candidate preparation, changes to saved candidate bytes or installation.'
               if records[0].payload['options'].get('qualify_candidate_ids') else '')
            + (' Zero new candidates are allowed. Do not create an author or assess/propose/prepare new work.'
               if records[0].payload['options']['max_candidates'] == 0 else ''))

    def _task(self, invocation):
        snapshot = self.fabric._operation_authority(invocation.operation_id).snapshot()
        _require(snapshot is not None, 'isolated build has no owned operation')
        workload = next((w for w in snapshot.workloads if w.workload_id == invocation.workload_id), None)
        _require(workload is not None, 'isolated build has no owned workload')
        capsule_id = workload.owner_capsule_id
        context = ApplicationServiceContext(invocation.invocation_id,
            ApplicationPrincipal.internal('capsule/' + capsule_id, ('self-build:manage',)),
            operation_id=invocation.operation_id, mediated_workload_id=invocation.workload_id,
            mediated_lease_id=invocation.lease_id, mediated_fencing_token=invocation.fencing_token)
        lineage = resolve_workflow_continuation(self.runtime, context,
            owner_capsule_id=capsule_id, command_id=invocation.invocation_id, include_worker_origin=True)
        root = None if 'origin' in lineage else self.runtime.delivery.journal.root(lineage['root_id'])
        origin = lineage.get('origin') if root is None else root['origin']
        if origin.get('kind') == 'manual_workflow':
            return self._manual_task(root, capsule_id)
        if origin.get('kind') != 'user_message':
            return None
        owner = self.fabric._chat_capsule(origin['capsule_id'])
        event = self.store.read_event(origin['stream_id'], origin['event_id'])
        _require(event is not None and event.event_hash == origin['event_hash']
            and event.event_type == 'chat.user.message' and event.stream_id == session_stream_id(owner.session),
            'isolated-build origin differs from canonical user input')
        records = self._records(owner, event.correlation_id)
        if not records:
            return None
        grant = records[0]
        value = grant.payload
        now = time.time_ns()
        _require(value['schema_version'] == 1 and grant.sequence < event.sequence and value['capsule_id'] == owner.capsule_id
            and value['request_id'] == event.correlation_id
            and value['prompt_sha256'] == hashlib.sha256(event.payload['content'].encode()).hexdigest(),
            'isolated-build grant differs from its exact user request')
        _refuse(value['granted_at_ns'] <= now < value['expires_at_ns'], 'isolated-build grant expired')
        if root is not None:
            _refuse(now < root['expires_at_ns'], 'isolated-build continuation expired')
        return owner, event.correlation_id, grant, capsule_id

    def authorize(self, invocation, *, previous=None):
        if invocation.tool_id not in {_TOOL, *TASK_BUILD_EFFECT_TOOLS}:
            _require(previous is None, 'task grant cannot authorize this tool')
            return None
        typed = TASK_BUILD_TYPED_REQUESTS.get(invocation.tool_id)
        try:
            arguments = invocation.arguments
            if typed is None and 'payload' in arguments:
                from .structured_application_inputs import legacy_arguments, structured_payload_limit
                arguments = legacy_arguments(arguments,
                    limit=structured_payload_limit('self_build.manage', 'external_effect'))
            payload = (json.loads(arguments.get('payload_json')) if typed is None else
                       {**json.loads(_canonical_tool_json(invocation.arguments, name='typed task request')),
                        'action': typed['action']})
            _canonical_tool_json(payload, name='task payload')
            if not isinstance(payload, dict) or not isinstance(payload.get('action'), str):
                raise ValueError('task payload requires an object with an action string')
        except (ValueError, TypeError, RecursionError) as error:
            _require(previous is None, 'saved task approval has invalid arguments')
            raise MediatedToolInvalidArguments(
                'payload must contain a request object, or payload_json must contain complete finite JSON. Nothing was approved or executed. '
                'For candidate preparation, use application.self_build.prepare with the exact '
                'proposal and request_sha256 returned by propose; do not copy the receipt wrapper '
                'or abbreviate its contents.') from error
        if (invocation.tool_id == 'application.self_build.author'
                and payload['action'] not in {'assess', 'propose', 'prepare'}):
            _require(previous is None, 'saved task approval has an invalid author action')
            raise MediatedToolInvalidArguments(
                'application.self_build.author supports only assess, propose or prepare. '
                'Nothing was approved or executed. To read a saved candidate, use '
                'application.self_build.author_state with payload_json containing action candidate '
                'and candidate_id. To run authorized fixed checks, use application.self_build.qualify '
                'with candidate_id. Discover the exact schema when absent; do not request approval '
                'for an action this tool cannot perform.')
        # perm-levels: the caller's orchestrator's own level, after the call's own argument checks.
        from .orchestrator_levels import ASK, gate
        if getattr(self, 'fabric', None) is not None and gate(self.fabric, invocation, previous) == ASK:
            return None
        if not isinstance(payload, dict) or payload.get('action') not in _ACTIONS:
            _require(previous is None, 'task grant cannot authorize this action')
            return None
        task = self._task(invocation)
        if task is None:
            _require(previous is None, 'saved task approval has no user grant')
            return None
        owner, request_id, grant, caller = task
        if invocation.tool_id == 'application.self_build.propose':
            _require('proposer_capsule_id' not in invocation.arguments,
                'typed candidate proposer is fixed to the calling author')
            payload['proposer_capsule_id'] = caller
        reference = _reference(grant)
        if previous is not None:
            _require(dict(previous.task_grant) == reference, 'saved approval names a different task grant')
        action = payload['action']
        capsule = self.fabric._retained_capsule(caller)
        if action in {'assess', 'propose', 'prepare', 'prepare_saved'}:
            _refuse(grant.payload['options']['max_candidates'] > 0, 'this task permits no new candidates')
            _require(capsule.capsule_kind in {'master_orchestrator', 'sub_orchestrator'},
                'candidate authorship requires a calling orchestrator')
        if action == 'propose':
            _require(payload.get('proposer_capsule_id') == caller, 'candidate proposer differs from caller')
        correlation = self._correlation(owner.capsule_id, request_id)
        if action == 'prepare_saved':
            try:
                proposal = self.fabric.self_build.saved_proposal(payload.get('proposal_ref'),
                    request_operation_id=invocation.operation_id, request_workload_id=invocation.workload_id,
                    proposer_capsule_id=caller)
            except SelfBuildProposalReferenceError as error:
                _require(previous is None, 'saved task approval references an unavailable proposal')
                raise MediatedToolInvalidArguments(
                    'proposal_ref does not identify a saved proposal for this author and workload. '
                    'Nothing was approved or executed. Call application.self_build.propose, then copy '
                    'its returned proposal_ref into application.self_build.prepare_saved.') from error
            payload = {**payload, 'proposal': proposal, 'expected_request_sha256': payload['proposal_ref']}
        if action in {'prepare', 'prepare_saved'}:
            proposal = payload.get('proposal')
            _require(isinstance(proposal, dict) and proposal.get('proposer_capsule_id') == caller,
                'candidate preparation differs from calling author')
            request_hash = _hash(proposal)
            if payload.get('expected_request_sha256') != request_hash:
                _require(previous is None, 'saved candidate preparation differs from exact proposal')
                raise MediatedToolInvalidArguments(
                    'expected_request_sha256 does not match the supplied proposal. Nothing was approved '
                    'or executed. Copy the complete proposal and matching request_sha256 returned by '
                    'application.self_build.propose; do not edit, abbreviate or re-create its fields.')
            reservation = dict(request_sha256=request_hash, proposer_capsule_id=caller)
            with self.store.acquire_execution_lease(correlation):
                records = self._records(owner, request_id)
                existing = [e for e in records[1:] if e.payload.get('request_sha256') == request_hash]
                if existing:
                    _require(len(existing) == 1 and dict(existing[0].payload) == reservation,
                        'candidate reservation differs from this author')
                else:
                    _require(previous is None, 'saved approval lacks its candidate reservation')
                    _require(len(records) - 1 < grant.payload['options']['max_candidates'],
                        'isolated-build candidate limit reached')
                    try:
                        self.fabric.self_build.require_current_gap(proposal.get('gap_assessment_sha256'))
                    except SelfBuildAssessmentRefused as error:
                        raise MediatedToolGrantRefused(str(error)) from error
                    self.store.append_command(command_id=correlation + '/' + request_hash,
                        command=reservation, stream_id=grant.stream_id, stream_kind='session',
                        session=owner.session, operation_id=None, correlation_id=correlation,
                        events=(HarnessEventSpec(_RESERVED, reservation),))
        elif action in {'qualify', 'review', 'baseline'}:
            try:
                journal = self.fabric.self_build.candidate(payload.get('candidate_id'))
            except (SelfBuildCandidateNotFound, SelfBuildInvalidCandidateId) as error:
                _require(previous is None, 'saved task approval references an unavailable candidate')
                raise MediatedToolInvalidArguments(
                    'candidate_id does not identify a prepared candidate. Nothing was approved or executed. '
                    'Use application.self_build.prepare_saved with proposal_ref returned by propose '
                    '(or legacy prepare with the exact full proposal), then copy candidate_id from the successful preparation result. '
                    'Assessment and request hashes are not candidate IDs.'
                ) from error
            matches = [e for e in self._records(owner, request_id)[1:]
                       if e.payload.get('request_sha256') == journal['request_sha256']]
            saved_review = (action == 'review' and payload.get('candidate_id') in
                            grant.payload['options'].get('review_candidate_ids', ()))
            saved_checks = (action in {'qualify', 'baseline'} and payload.get('candidate_id') in
                            grant.payload['options'].get('qualify_candidate_ids', ()))
            _refuse(len(matches) == 1 or saved_review or saved_checks, 'candidate is outside this task grant')
            if action == 'review':
                proposer = (matches[0].payload['proposer_capsule_id'] if len(matches) == 1 else
                            journal['candidate_qualification']['delta']['proposer_id'])
                _require(capsule.capsule_kind == 'reviewer'
                    and isinstance(proposer, str) and proposer not in {caller, 'capsule/' + caller},
                    'candidate requires an independent reviewer')
        approval = MediatedToolApproval('task-approval-' + _hash([reference, invocation.invocation_sha256]),
            invocation.invocation_sha256, grant.payload['granted_by'],
            grant.payload['granted_at_ns'], grant.payload['expires_at_ns'], task_grant=reference)
        if previous is not None:
            _require(approval == previous, 'saved approval differs from exact task authority')
        return approval
