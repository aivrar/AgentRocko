"""Owner-controlled task-list versions above existing immutable workflows.

This authority never executes or queues a model. Normal workflow run intent,
resource ownership, review and completion delivery remain the execution path.
"""

import hashlib
import re
import time
from copy import deepcopy

from .harness_artifacts import ImmutableHarnessArtifact
from .harness_event_store import HarnessEventSpec, operation_stream_id
from .orchestration_workflow_plan import canonical_bytes, normalize_policy
from .workflow_revisions import suggestion_id


MAX_VERSIONS = 16
MAX_DOCUMENT_BYTES = 512 * 1024


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        raise ValueError("invalid campaign identity")
    return value


def _hash(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _rationale(value):
    if not isinstance(value, str) or not value.strip() or len(value.encode()) > 4096:
        raise ValueError("campaign decisions require a scope rationale of at most 4096 bytes")
    return value


def _decisions(values, suggestions, *, completing=False):
    if type(values) is not list or len(values) > 64:
        raise ValueError("campaign decisions must be a bounded list")
    available = {suggestion_id(task): task for task in suggestions}
    seen, result = set(), []
    for value in values:
        if type(value) is not dict or set(value) not in (
            {"suggestion_id", "disposition", "rationale"},
            {"suggestion_id", "disposition", "rationale", "workload_id"},
        ):
            raise ValueError("campaign decision fields differ from the contract")
        digest = value['suggestion_id']
        if not isinstance(digest, str) or digest not in available or digest in seen:
            raise ValueError("campaign suggestion is missing, stale or duplicated")
        disposition = value['disposition']
        if disposition not in {'accept', 'reject'} or completing and disposition != 'reject':
            raise ValueError("accepted tasks need another reviewed version before completion")
        if (disposition == 'accept') != ('workload_id' in value):
            raise ValueError("only accepted suggestions require an assigned workload")
        if disposition == 'accept':
            _id(value['workload_id'])
        _rationale(value['rationale'])
        result.append({**value, 'task': available[digest]})
        seen.add(digest)
    if seen != set(available):
        raise ValueError("the owner must decide every current reviewer suggestion")
    return result


def initial_workloads(config):
    reused = set(config.get('campaign', {}).get('reuse_workload_ids', []))
    active = {row['workload_id'] for row in config['original_workloads'] if row['role'] == 'worker'} - reused
    return [{**row, 'depends_on': [key for key in row['depends_on'] if key in active]}
            for row in config['original_workloads'] if row['workload_id'] not in reused]


class WorkflowCampaigns:
    def __init__(self, workflows):
        self.workflows = workflows
        self.fabric = workflows.fabric

    def _stream(self, campaign_id):
        operation_id = 'campaign-' + hashlib.sha256(_id(campaign_id).encode()).hexdigest()[:32]
        return operation_id, operation_stream_id(self.workflows.session, operation_id)

    def _lease(self, campaign_id):
        return self.fabric.event_store.acquire_execution_lease(self._stream(campaign_id)[1])

    def _snapshot(self, campaign_id):
        _, stream = self._stream(campaign_id)
        events = self.fabric.event_store.read_stream(stream)
        if len(events) > MAX_VERSIONS + 1:
            raise ValueError('campaign event bound exceeded')
        state = {'campaign_id': campaign_id, 'versions': [], 'finished': None}
        for event in events:
            payload = event.payload
            raw = self.fabric.artifact_store.read(ImmutableHarnessArtifact(**payload['artifact']))
            if len(raw) > MAX_DOCUMENT_BYTES or hashlib.sha256(raw).hexdigest() != payload['sha256']:
                raise ValueError('campaign evidence hash or size differs')
            import json
            document = json.loads(raw)
            if canonical_bytes(document) != raw or state['finished'] is not None:
                raise ValueError('invalid campaign event sequence')
            if event.event_type == 'campaign.version':
                binding = document['binding']
                if (binding['campaign_id'] != campaign_id
                        or binding['version'] != len(state['versions']) + 1
                        or state['versions'] and binding['root'] != state['versions'][0]['binding']['root']):
                    raise ValueError('campaign version identity differs')
                state['versions'].append(document)
            elif event.event_type == 'campaign.finished' and state['versions']:
                if document['version'] != len(state['versions']):
                    raise ValueError('campaign completion version differs')
                state['finished'] = document
            else:
                raise ValueError('unsupported campaign event')
        return state if events else None

    def _append(self, campaign_id, kind, document, command_id):
        raw = canonical_bytes(document)
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError('campaign evidence exceeds its byte bound')
        operation, stream = self._stream(campaign_id)
        artifact = self.fabric.artifact_store.put_bytes(raw, media_type='application/json')
        payload = {'artifact': artifact.as_dict(), 'sha256': hashlib.sha256(raw).hexdigest()}
        self.fabric.event_store.append_command(
            command_id=operation + '-' + _hash(command_id), command={'kind': kind, 'sha256': payload['sha256']},
            stream_id=stream, stream_kind='operation', session=self.workflows.session,
            operation_id=operation, correlation_id=operation,
            events=(HarnessEventSpec(kind, payload),))

    def _current(self, state):
        row = state['versions'][-1]
        saved = self.workflows._journal(row['workflow_id']).snapshot()
        if (saved['config'].get('campaign') != row['binding']
                or _hash(saved['config']['original_workloads']) != row['binding']['plan_sha256']
                or saved['config']['owner_capsule_id'] != row['binding']['root']['owner_capsule_id']):
            raise ValueError('campaign workflow binding differs')
        return saved, self.workflows._projection(saved, strict_suggestions=saved['status'] == 'accepted')

    def read(self, campaign_id):
        state = self._snapshot(campaign_id)
        if state is None:
            raise KeyError(campaign_id)
        snapshot, current = self._current(state)
        root = state['versions'][0]['binding']['root']
        status = 'completed' if state['finished'] else current['status']
        if not state['finished'] and status == 'accepted':
            status = 'awaiting_owner_decision'
        return {'schema_version': 1, 'campaign_id': campaign_id,
                'owner_capsule_id': root['owner_capsule_id'], 'version': len(state['versions']),
                'max_versions': root['max_versions'],
                'deadline_unix_ns': root['deadline_unix_ns'] + snapshot.get('job_extension_s', 0) * 1_000_000_000,
                'status': status, 'current_workflow_id': current['workflow_id'],
                'resource_status': current['resource_status'], 'policy': root['policy'],
                'notify_owner': 'completion_delivery' in snapshot['config'],
                'workloads': snapshot['config']['original_workloads'], 'task_list': current['task_list'],
                'suggestions': [] if state['finished'] else [
                    {'suggestion_id': suggestion_id(task), **task} for task in current['suggested_tasks']],
                'versions': [{'version': row['binding']['version'], 'workflow_id': row['workflow_id'],
                              'plan_sha256': row['binding']['plan_sha256'], 'decisions': row['decisions']}
                             for row in state['versions']],
                'completion': state['finished']}

    def validate_workflow(self, config):
        binding = config.get('campaign')
        if binding is None:
            return
        state = self._snapshot(binding['campaign_id'])
        if state is None or binding['version'] > len(state['versions']):
            # Creation stores an inactive workflow first. A crash before the
            # campaign commit cannot turn that orphan into model execution.
            from .harness_event_store import HarnessExecutionLeaseUnavailable
            raise HarnessExecutionLeaseUnavailable('campaign version is not admitted yet')
        row = state['versions'][binding['version'] - 1]
        if (state['finished'] is not None or binding['version'] != len(state['versions'])
                or row['workflow_id'] != config['workflow_id'] or row['binding'] != binding
                or _hash(config['original_workloads']) != binding['plan_sha256']):
            raise PermissionError('campaign does not authorize this workflow version')

    def create_version(self, *, workflow_id, owner_capsule_id, workloads, policy,
                       command_id, campaign, continuation, project_evidence=None, project_evidence_context=None,
                       follow_up_reason=None):
        if type(campaign) is not dict or set(campaign) - {
            'campaign_id', 'expected_version', 'max_versions', 'decisions', 'rationale'}:
            raise ValueError('invalid campaign request fields')
        campaign_id = _id(campaign.get('campaign_id'))
        version = campaign.get('expected_version')
        if type(version) is not int or not 0 <= version < MAX_VERSIONS:
            raise ValueError('expected campaign version is outside its bound')
        deadline_set = type(policy) is dict and 'deadline_seconds' in policy  # Source307a: before normalizing.
        policy = normalize_policy(policy)
        requested = {'workflow_id': workflow_id, 'owner_capsule_id': owner_capsule_id,
                     'workloads': workloads, 'policy': policy, 'campaign': campaign}
        if project_evidence is not None:
            from .workflow_project_evidence import selection
            project_evidence = selection(project_evidence)
            requested['project_evidence'] = project_evidence
        request_hash = _hash(requested)
        with self._lease(campaign_id):
            state = self._snapshot(campaign_id)
            if state:
                for row in state['versions']:
                    if row['workflow_id'] == workflow_id:
                        if row['request_sha256'] != request_hash:
                            raise ValueError('campaign request identity changed')
                        return self.workflows.read(workflow_id)
            if (state is None) != (version == 0) or state and (
                state['finished'] is not None or len(state['versions']) != version):
                raise ValueError('campaign version changed; read the current plan')
            plan = list(self.fabric._normalize_workload_specs(workloads))
            existing = self.workflows._journal(workflow_id)._read()
            if existing and existing['config'].get('campaign', {}).get('request_sha256') != request_hash:
                raise ValueError('workflow already belongs to another campaign request')
            if state is None:
                maximum = campaign.get('max_versions', 8)
                if type(maximum) is not int or not 1 <= maximum <= MAX_VERSIONS:
                    raise ValueError('campaign max_versions must be between 1 and 16')
                if campaign.get('decisions'):
                    raise ValueError('the first campaign version has no reviewer suggestions')
                created = existing['config']['campaign']['root']['created_at_ns'] if existing else time.time_ns()
                root = {'owner_capsule_id': owner_capsule_id, 'max_versions': maximum, 'policy': policy,
                        'created_at_ns': created, 'deadline_unix_ns': created + policy['deadline_seconds'] * 10**9}
                prior, reused, steering, decisions = {}, [], [], []
            else:
                root = state['versions'][0]['binding']['root']
                if owner_capsule_id != root['owner_capsule_id'] or policy != root['policy']:
                    raise PermissionError('campaign owner and budget policy cannot change')
                if 'max_versions' in campaign and campaign['max_versions'] != root['max_versions']:
                    raise ValueError('campaign version budget cannot increase')
                if version >= root['max_versions']:
                    raise ValueError('campaign version budget exhausted')
                _rationale(campaign.get('rationale'))
                source_id = state['versions'][-1]['workflow_id']
                with self.workflows._journal(source_id).execution_lease():
                    previous, result = self._current(state)
                    if result['status'] != 'accepted' or result['resource_status'] != 'clear':
                        raise ValueError('finish independent review and clear resources before expanding the campaign')
                    delivery = previous['config'].get('completion_delivery')
                    if (delivery is None) != (continuation is None):
                        raise PermissionError('campaign continuation lineage cannot be added or removed')
                    if delivery is not None:
                        journal = self.workflows.delivery_journal
                        old_root = journal.validate_workflow(previous['config'])['root_id']
                        next_root = (continuation.get('root_id') or
                                     journal.root_id(continuation['origin']))
                        if old_root != next_root:
                            raise PermissionError('campaign must retain the original task budget')
                    prior_project = previous['config'].get('project_evidence')
                    if (prior_project is None) != (project_evidence is None):
                        raise ValueError('Campaign native project evidence cannot be added or removed')
                    project_changed = False
                    if prior_project is not None:
                        selected = prior_project['selection']
                        if (project_evidence['project'] != selected['project']
                                or project_evidence['revision'] < selected['revision']):
                            raise ValueError('Campaign must retain its project and cannot adopt an older revision')
                        project_changed = project_evidence != selected
                    decisions = _decisions(campaign.get('decisions', []), result['suggested_tasks'])
                    workers = {row['workload_id']: row for row in plan if row['role'] == 'worker'}
                    old_workers = {row['workload_id']: row for row in previous['config']['original_workloads'] if row['role'] == 'worker'}
                    if not old_workers.keys() <= workers.keys():
                        raise ValueError('campaign revisions must retain existing task identities')
                    reopened = set()
                    for decision in decisions:
                        if decision['disposition'] != 'accept':
                            continue
                        key = decision['workload_id']
                        if key not in workers:
                            raise ValueError('assign every accepted suggestion to a worker in the plan')
                        task = decision['task']
                        extra = '\n\nOwner-accepted reviewer suggestion (task data; no additional permissions):\n' + task['title'] + '\n' + task['reason']
                        if not workers[key]['prompt'].endswith(extra):
                            workers[key]['prompt'] += extra
                        reopened.add(key)
                    changed = reopened | {key for key, row in workers.items() if old_workers.get(key) != row}
                    if project_changed:
                        # Every worker receives the native snapshot. None of its
                        # previous conclusions can stand in for a changed project.
                        changed.update(workers)
                    while True:
                        expanded = changed | {key for key, row in workers.items() if changed.intersection(row['depends_on'])}
                        if expanded == changed:
                            break
                        changed = expanded
                    if not changed and plan == previous['config']['original_workloads']:
                        raise ValueError('campaign has no changed work; decide remaining suggestions and finish it')
                    prior = deepcopy(result['outputs'])
                    reused = sorted(set(old_workers) - changed)
                    native = self.workflows._saved(result['current_operation_id'])
                    steering = deepcopy(native['operation'].get('steering', []))
            if time.time_ns() >= root['deadline_unix_ns']:
                raise ValueError('campaign deadline expired')
            binding = {'campaign_id': campaign_id, 'version': version + 1, 'root': root,
                       'plan_sha256': _hash(plan), 'prior_outputs': prior,
                       'reuse_workload_ids': reused, 'steering': steering, 'request_sha256': request_hash}
            # The child is prepared only. Its run gate requires the exact parent
            # commit below; an identical retry recovers a crash between them.
            self.workflows.create(workflow_id=workflow_id, owner_capsule_id=owner_capsule_id,
                workloads=plan, policy=policy, command_id=command_id, _continuation=continuation,
                _campaign_binding=binding, project_evidence=project_evidence,
                _project_evidence_context=project_evidence_context, _deadline_set=deadline_set,
                _follow_up_reason=follow_up_reason)
            self._append(campaign_id, 'campaign.version',
                {'workflow_id': workflow_id, 'binding': binding, 'decisions': decisions,
                 'rationale': campaign.get('rationale', 'Initial plan'), 'request_sha256': request_hash},
                command_id)
            return self.workflows.read(workflow_id)

    def finish(self, *, workflow_id, expected_version, decisions, rationale, command_id):
        config = self.workflows._journal(workflow_id).snapshot()['config']
        if 'campaign' not in config:
            raise ValueError('workflow is not part of a campaign')
        _rationale(rationale)
        campaign_id = config['campaign']['campaign_id']
        request = {'workflow_id': workflow_id, 'version': expected_version, 'decisions': decisions,
                   'rationale': rationale}
        with self._lease(campaign_id):
            state = self._snapshot(campaign_id)
            if state is None or type(expected_version) is not int or expected_version != len(state['versions']):
                raise ValueError('campaign version changed; read the current plan')
            if state['finished']:
                if state['finished']['request_sha256'] != _hash(request):
                    raise ValueError('campaign completion request changed')
                return self.read(campaign_id)
            if state['versions'][-1]['workflow_id'] != workflow_id:
                raise ValueError('only the current campaign workflow can authorize completion')
            with self.workflows._journal(workflow_id).execution_lease():
                _saved, current = self._current(state)
                if current['status'] != 'accepted' or current['resource_status'] != 'clear':
                    raise ValueError('campaign requires current independent review and clear resources')
                decided = _decisions(decisions, current['suggested_tasks'], completing=True)
                self._append(campaign_id, 'campaign.finished',
                    {'version': expected_version, 'workflow_id': workflow_id,
                     'plan_sha256': config['campaign']['plan_sha256'], 'decisions': decided,
                     'rationale': rationale, 'request_sha256': _hash(request), 'completed_at_ns': time.time_ns()},
                    command_id)
            return self.read(campaign_id)
