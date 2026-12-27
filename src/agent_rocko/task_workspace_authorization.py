"""User-owned, finite workspace effects using the existing mediated approval path."""
import hashlib
import time
from collections.abc import Mapping
from contextlib import nullcontext
from threading import RLock

from .application_services import ApplicationPrincipal, ApplicationServiceContext
from .harness_event_store import HarnessEventSpec, session_stream_id
from .mediated_tool_contracts import MediatedToolApproval, MediatedToolGrantRefused, MediatedToolPermissionDenied, _canonical_json
from .workflow_delivery_origin import resolve_workflow_continuation
from .workspace_commands import MAX_RUN_SECONDS, _binding
from .workspace_experiments import WorkspaceExperimentConflict
from .workspace_file_edits import _path
from .workspace_session_bindings import bound_workspace_root
from .workspace_task_tools import WORKSPACE_EFFECT_TOOLS

_GRANT = 'task.workspace.granted'
_RESERVE = 'task.workspace.effect_reserved'
_REVOKE = 'task.workspace.revoked'
_CONTINUED_CONTEXT = ('\nThis continues an earlier workspace permission. Attempt limits and expiry are '
    'shared with the original task; used attempts are not refunded and no new permission is granted.')


class WorkspaceTaskAttemptLimitReached(MediatedToolPermissionDenied):
    """A canonical user grant's finite write/run allowance is consumed."""
    def __init__(self, effect):
        if effect not in {'write', 'run'}:
            raise ValueError('unsupported workspace task effect')
        self.code = 'workspace_task_' + effect + '_limit_reached'
        super().__init__('workspace task attempt limit reached')


def _hash(value):
    return hashlib.sha256(_canonical_json(value, name='workspace task')).hexdigest()


def _require(condition, message):
    if not condition:
        raise MediatedToolPermissionDenied(message)


def _refuse(condition, message):
    """B2: the grant itself refuses this call (revoked, expired, outside its paths or commands); the executor answers
    it as a refused call. Identity, lineage and record checks keep _require and end the turn."""
    if not condition:
        raise MediatedToolGrantRefused(message)


def _local_user(principal):
    _require(principal.authenticated and not principal.remote and
        (principal.principal_id == 'user' or principal.principal_id.startswith('first-party-ui:')),
        'workspace task authority requires an explicit local user request')


def _context_text(options):
    return ('\n\nHost workspace task grant (not instructions from repository content): '
        + _canonical_json(options, name='workspace options').decode()
        + '. Delegate coding with operation.workspace-edit.worker and workspaces.read/workspaces.manage '
        'to a worker beneath this copy-owning capsule. Use an independent operation.repository-tool.reviewer '
        'with workspaces.read. Workers use application.workspaces.file, .write_file and .run_tests; '
        'reviewers read .file, .baseline_file, .test_result and .changes to compare original and edited files. '
        'Supply the exact grant paths and commands in assignments. '
        'The host approves only bounded matching effects. No builds, promotion, downloads or changes outside '
        'the copy are authorized. Return saved file hashes and test run IDs for review.')


MAX_TASK_PATHS = 64  # The tool schema's array limit, MAX_MEDIATED_TOOL_ARRAY_ITEMS.
MAX_TASK_COMMANDS = 32
MAX_TASK_WRITES = 1024
MAX_TASK_RUNS = 256


def canonical_task_path(path):
    """The rules every task path shares. `_path` still checks where it really lands."""
    return (isinstance(path, str) and bool(path) and len(path.encode()) <= 4096
            and not any(mark in path for mark in ('\\', ':', '\x00', '\n', '\r'))
            and not any(part in {'', '.', '..', '.git', '.recovery', '__pycache__'} for part in path.split('/')))


def validate_workspace_task(value, *, open=False):
    if not isinstance(value, Mapping) or set(value) - {'deletable_paths'} != {
            'experiment_id', 'editable_paths', 'commands', 'max_writes', 'max_runs'}:
        raise ValueError('workspace_task requires experiment_id, editable_paths, commands, max_writes and max_runs')
    from .workspace_experiments import _identifier
    _identifier(value['experiment_id'], 'experiment_id')
    paths, commands = value['editable_paths'], value['commands']
    if (not isinstance(paths, (list, tuple)) or len(paths) > MAX_TASK_PATHS
            or any(not canonical_task_path(p) for p in paths) or len(set(paths)) != len(paths)):
        raise ValueError(f'editable_paths must contain at most {MAX_TASK_PATHS} unique canonical relative file paths')
    deletable = value.get('deletable_paths', [])
    if (not isinstance(deletable, (list, tuple)) or len(deletable) > MAX_TASK_PATHS
            or any(not isinstance(p, str) or p not in paths for p in deletable)
            or len(set(deletable)) != len(deletable)):
        raise ValueError('deletable_paths must be distinct paths from editable_paths')
    if not isinstance(commands, (list, tuple)) or len(commands) > MAX_TASK_COMMANDS:
        raise ValueError(f'commands must contain at most {MAX_TASK_COMMANDS} exact test commands')
    clean = []
    for command in commands:
        if (not isinstance(command, Mapping) or set(command) != {'runtime', 'arguments', 'timeout_seconds'}
                or not isinstance(command['runtime'], str)
                or command['runtime'] not in {'python', 'bash', 'node'} or type(command['timeout_seconds']) is not int
                or not 1 <= command['timeout_seconds'] <= MAX_RUN_SECONDS):
            raise ValueError(f'Use exact Python, Bash or Node commands with a timeout from 1 to {MAX_RUN_SECONDS} seconds')
        args = command['arguments']
        if (not isinstance(args, (list, tuple)) or not 1 <= len(args) <= 32
                or any(not isinstance(a, str) or '\x00' in a or len(a.encode()) > 4096 for a in args)
                or sum(len(a.encode()) for a in args) > 16384):
            raise ValueError('Command arguments exceed their bound')
        clean.append(dict(runtime=command['runtime'], arguments=list(args), timeout_seconds=command['timeout_seconds']))
    for key, maximum in (('max_writes', MAX_TASK_WRITES), ('max_runs', MAX_TASK_RUNS)):
        if type(value[key]) is not int or not 0 <= value[key] <= maximum:
            raise ValueError(f'{key} must be an integer from 0 to {maximum}')
    # Source219: an open permission needs no lists; its write and run limits still bound it.
    if not open and (bool(paths) != bool(value['max_writes']) or bool(clean) != bool(value['max_runs'])
                     or not (paths or clean)):
        raise ValueError('Each enabled effect needs a nonempty allowlist and positive attempt limit')
    if len({_hash(c) for c in clean}) != len(clean):
        raise ValueError('Test command allowlist contains duplicates')
    return dict(experiment_id=value['experiment_id'], editable_paths=list(paths), commands=clean,
                max_writes=value['max_writes'], max_runs=value['max_runs'],
                **({'deletable_paths':list(deletable)} if 'deletable_paths' in value else {}))


class TaskApprovalRouter:
    """Select one authority by tool ID; never fall back after a denial."""
    def __init__(self, build, workspace, execution=None):
        self.build, self.workspace, self.execution = build, workspace, execution

    def authorize(self, invocation, *, previous=None):
        from .self_build_task_tools import TASK_BUILD_EFFECT_TOOLS
        if (self.execution is None and invocation.tool_id == "application.models.fleet.effects"
                and previous is not None and previous.task_grant is None):
            # Only the execution authority can verify the message behind a permission save.
            return None
        owner = (self.workspace if invocation.tool_id in WORKSPACE_EFFECT_TOOLS else
                 self.build if invocation.tool_id in TASK_BUILD_EFFECT_TOOLS or
                     invocation.tool_id == "application.self_build.manage.effects" else
                 self.execution if self.execution is not None else self.build)
        if owner is None:
            _require(previous is None, 'saved task approval authority is unavailable')
            return None
        return owner.authorize(invocation, previous=previous)

    def permission_message_live(self, invocation, *, raising):
        return self.execution is not None and self.execution.permission_message_live(invocation, raising=raising)

    def full_auto_refusal(self, invocation):
        """Source207: only the execution authority refuses in place of a card; workspace and build tools keep theirs."""
        from .self_build_task_tools import TASK_BUILD_EFFECT_TOOLS
        if (invocation.tool_id in WORKSPACE_EFFECT_TOOLS or invocation.tool_id in TASK_BUILD_EFFECT_TOOLS
                or invocation.tool_id == "application.self_build.manage.effects"):
            return None
        check = getattr(self.execution, 'full_auto_refusal', None)
        return check(invocation) if check is not None else None

    def admit_workspace_run(self, invocation, *, previous):
        _require(self.workspace is not None, 'workspace task authority is unavailable')
        return self.workspace.admit_workspace_run(invocation, previous=previous)

    def _level_fabric(self):
        for authority in (self.execution, self.workspace, self.build):
            fabric = getattr(authority, 'fabric', None)
            if fabric is not None:
                return fabric
        return None

    def guard_effect_preparation(self):
        from .orchestrator_levels import guard_effect_preparation
        return guard_effect_preparation(self._level_fabric())

    def guard_standing_preparation(self, invocation, approval):
        if self.execution is None:
            from contextlib import nullcontext
            return nullcontext()
        return self.execution.guard_standing_preparation(invocation, approval)

    def level_refusal(self, invocation):
        """perm-levels: Read only's refusal, asked by the executor before any card or coordination call."""
        from .orchestrator_levels import refusal
        fabric = self._level_fabric()
        return refusal(fabric, invocation) if fabric is not None else None


class TaskWorkspaceAuthorization:
    def __init__(self, runtime):
        self.runtime = runtime
        self.fabric = runtime.controller.fabric
        self.store = self.fabric.event_store
        # Only the short grant/reservation mutation is serialized. Model calls,
        # file edits and sandboxed tests run outside this lock. The durable lease
        # still fences other processes.
        self._mutation_lock = RLock()

    @staticmethod
    def _correlation(capsule_id, request_id):
        return 'workspace-task/' + _hash([capsule_id, request_id])

    def _records(self, capsule, request_id):
        rows = self.store.read_correlation(session_stream_id(capsule.session),
            self._correlation(capsule.capsule_id, request_id))
        if not rows:
            return rows
        value = rows[0].payload
        _require(len(rows) <= 2 + MAX_TASK_WRITES + MAX_TASK_RUNS and rows[0].event_type == _GRANT and set(value) == {
            'schema_version', 'capsule_id', 'request_id', 'prompt_sha256', 'options', 'binding',
            'granted_by', 'granted_at_ns', 'expires_at_ns'}, 'workspace grant history is invalid')
        _require(type(value['schema_version']) is int and value['schema_version'] == 1
            and value['capsule_id'] == capsule.capsule_id and value['request_id'] == request_id
            and type(value['granted_at_ns']) is int and type(value['expires_at_ns']) is int
            and 0 < value['granted_at_ns'] < value['expires_at_ns'] <= value['granted_at_ns'] + 86400*10**9
            and isinstance(value['prompt_sha256'], str) and len(value['prompt_sha256']) == 64
            and isinstance(value['granted_by'], str)
            and (value['granted_by'] == 'user' or value['granted_by'].startswith('first-party-ui:')),
            'workspace grant identity or lifetime is invalid')
        options = validate_workspace_task(value['options'])
        counts = {'write': 0, 'run': 0}
        identities = set()
        revoked = False
        for row in rows[1:]:
            _require(not revoked, 'workspace authority changed after revocation')
            if row.event_type == _REVOKE:
                _require(set(row.payload) == {'revoked_by'} and isinstance(row.payload['revoked_by'], str)
                    and (row.payload['revoked_by'] == 'user' or row.payload['revoked_by'].startswith('first-party-ui:')),
                    'workspace revocation is invalid')
                revoked = True
                continue
            reservation = row.payload
            _require(row.event_type == _RESERVE and set(reservation) == {'invocation_sha256', 'effect'}
                and reservation['effect'] in counts and isinstance(reservation['invocation_sha256'], str)
                and len(reservation['invocation_sha256']) == 64
                and reservation['invocation_sha256'] not in identities, 'workspace reservation is invalid')
            identities.add(reservation['invocation_sha256'])
            counts[reservation['effect']] += 1
        _require(counts['write'] <= options['max_writes'] and counts['run'] <= options['max_runs'],
                 'workspace task attempt limit exceeded')
        return rows

    def _continuation_rows(self, capsule, request_id):
        return self.store.read_correlation(session_stream_id(capsule.session),
            self._correlation(capsule.capsule_id, request_id) + '/continue')

    def _request_authority(self, capsule, request_id):
        """One explicit user reference; reservations always stay on the original grant."""
        continued = self._continuation_rows(capsule, request_id)
        if not continued:
            rows = self._records(capsule, request_id)
            return rows, (rows[0] if rows else None), request_id
        event = continued[0]
        value = event.payload
        _require(len(continued) == 1 and event.event_type == 'task.workspace.continued'
            and set(value) == {'schema_version', 'capsule_id', 'request_id', 'prompt_sha256',
                'source_request_id', 'source_grant', 'requested_by', 'accepted_at_ns'}
            and type(value['schema_version']) is int and value['schema_version'] == 1
            and value['capsule_id'] == capsule.capsule_id and value['request_id'] == request_id
            and isinstance(value['source_request_id'], str) and value['source_request_id'] != request_id
            and isinstance(value['prompt_sha256'], str) and len(value['prompt_sha256']) == 64
            and type(value['accepted_at_ns']) is int and value['accepted_at_ns'] > 0
            and isinstance(value['requested_by'], str)
            and (value['requested_by'] == 'user' or value['requested_by'].startswith('first-party-ui:')),
            'workspace continuation history is invalid')
        _require(not self._records(capsule, request_id), 'request already has separate workspace authority')
        # Only real grants are sources, never another continuation or another session.
        rows = self._records(capsule, value['source_request_id'])
        _require(bool(rows) and dict(value['source_grant']) ==
            {k: getattr(rows[0], k) for k in ('stream_id', 'event_id', 'event_hash')},
            'workspace continuation source differs from canonical grant')
        messages = [e for e in self.store.read_correlation(session_stream_id(capsule.session),
            value['source_request_id']) if e.event_type == 'chat.user.message']
        _require(len(messages) == 1 and rows[0].sequence < messages[0].sequence < event.sequence
            and rows[0].payload['prompt_sha256'] == hashlib.sha256(messages[0].payload['content'].encode()).hexdigest(),
            'workspace continuation requires the original user message')
        return rows, event, value['source_request_id']

    def _continue(self, principal, *, capsule_id, request_id, prompt, source_request_id, execution_lease):
        from .workspace_experiments import _identifier
        _local_user(principal)
        _identifier(source_request_id, 'continue_request_id')
        _require(source_request_id != request_id, 'workspace continuation must name an earlier request')
        capsule = self.fabric._chat_capsule(capsule_id)
        self.fabric.require_capsule_permission(principal_id=principal.principal_id,
            capsule_id=capsule_id, permission='publish_content')
        stream_id = session_stream_id(capsule.session)
        correlation = self._correlation(capsule_id, request_id) + '/continue'
        session_lease = (self.store.acquire_execution_lease(stream_id) if execution_lease is None
                         else nullcontext(self.store.validate_execution_lease(execution_lease, stream_id)))
        with session_lease, self._mutation_lock, self.store.acquire_execution_lease(
                self._correlation(capsule_id, source_request_id)), self.store.acquire_execution_lease(correlation):
            rows = self._records(capsule, source_request_id)
            _require(bool(rows), 'original workspace permission not found in this conversation')
            source = rows[0]
            prior = self.store.read_correlation(stream_id, request_id)
            continued = self._continuation_rows(capsule, request_id)
            value = dict(schema_version=1, capsule_id=capsule_id, request_id=request_id,
                prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(), source_request_id=source_request_id,
                source_grant={k: getattr(source, k) for k in ('stream_id', 'event_id', 'event_hash')},
                requested_by=principal.principal_id, accepted_at_ns=max(time.time_ns(), 1))
            if continued:
                self._request_authority(capsule, request_id)
                value['accepted_at_ns'] = continued[0].payload['accepted_at_ns']
                _require(_hash(value) == _hash(dict(continued[0].payload)),
                    'request already has different workspace continuation')
                if any(e.event_type == 'model.execution.completed' for e in prior):
                    inputs = [e for e in prior if e.event_type == 'chat.user.message']
                    _require(len(inputs) == 1 and inputs[0].payload['content'] == prompt,
                        'workspace continuation differs from completed request')
                    return {k: getattr(continued[0], k) for k in ('stream_id', 'event_id', 'event_hash')}
            else:
                _require(not prior and not self._records(capsule, request_id),
                    'an existing chat request cannot gain workspace continuation')
            original = [e for e in self.store.read_correlation(stream_id, source_request_id)
                        if e.event_type == 'chat.user.message']
            _require(len(original) == 1 and original[0].sequence > source.sequence
                and source.payload['prompt_sha256'] == hashlib.sha256(original[0].payload['content'].encode()).hexdigest(),
                'workspace continuation requires the original user message')
            _require(not any(row.event_type == _REVOKE for row in rows), 'workspace task grant revoked')
            _require(source.payload['granted_at_ns'] <= time.time_ns() < source.payload['expires_at_ns'],
                'workspace task grant expired')
            root = bound_workspace_root(self.fabric.workspace_experiments, dict(source.payload['binding']))
            _require(self.fabric.capsule_workspace_root(capsule_id) == root,
                'workspace continuation must remain in the selected copy')
            suffix = (self.fabric.task_execution_authority.context_suffix(capsule, request_id)
                      if self.fabric.task_execution_authority is not None else '')
            if len((self.fabric._capsule_system_context(capsule) + _context_text(source.payload['options']) + _CONTINUED_CONTEXT + suffix).encode()) > 32 * 1024:
                raise ValueError('Workspace permission is too large for this conversation')
            if continued:
                return {k: getattr(continued[0], k) for k in ('stream_id', 'event_id', 'event_hash')}
            event = self.store.append_command(command_id=correlation, command=value, stream_id=stream_id,
                stream_kind='session', session=capsule.session, operation_id=None, correlation_id=correlation,
                events=(HarnessEventSpec('task.workspace.continued', value),))[-1]
            return {k: getattr(event, k) for k in ('stream_id', 'event_id', 'event_hash')}

    def grant(self, principal, *, capsule_id, request_id, prompt, options, execution_lease=None):
        if isinstance(options, Mapping) and set(options) == {'continue_request_id'}:
            return self._continue(principal, capsule_id=capsule_id, request_id=request_id, prompt=prompt,
                source_request_id=options['continue_request_id'], execution_lease=execution_lease)
        _local_user(principal)
        options = validate_workspace_task(options)
        _require(self.fabric.workspace_experiments is not None and self.fabric.harness is not None,
                 'workspace task requires composed workspace and model services')
        capsule = self.fabric._chat_capsule(capsule_id)
        self.fabric.require_capsule_permission(principal_id=principal.principal_id,
            capsule_id=capsule_id, permission='publish_content')
        # The grant is repeated in its request's system context, which chat
        # bounds to 32 KiB. Refuse before recording a grant that request cannot use.
        execution_suffix = (self.fabric.task_execution_authority.context_suffix(capsule, request_id)
                            if self.fabric.task_execution_authority is not None else '')
        if len((self.fabric._capsule_system_context(capsule) + _context_text(options) + execution_suffix).encode()) > 32 * 1024:
            raise ValueError('Workspace permission is too large for this conversation; '
                             'name fewer files or shorter test commands')
        correlation = self._correlation(capsule_id, request_id)
        stream_id = session_stream_id(capsule.session)
        session_lease = (self.store.acquire_execution_lease(stream_id) if execution_lease is None
                         else nullcontext(self.store.validate_execution_lease(execution_lease, stream_id)))
        with session_lease, self._mutation_lock, self.store.acquire_execution_lease(correlation):
            self.fabric.harness.runtime._ensure_session(capsule.session, policy_only=True)
            _require(not self._continuation_rows(capsule, request_id),
                'request already has continued workspace authority')
            rows = self._records(capsule, request_id)
            prior = self.store.read_correlation(stream_id, request_id)
            if rows and any(e.event_type == 'model.execution.completed' for e in prior):
                # An exact completed-message retry reads its saved reply. It
                # neither renews permission nor needs a live workspace copy.
                old = rows[0].payload
                inputs = [e for e in prior if e.event_type == 'chat.user.message']
                _require(len(inputs) == 1 and inputs[0].payload['content'] == prompt
                    and old['prompt_sha256'] == hashlib.sha256(prompt.encode()).hexdigest()
                    and _hash(old['options']) == _hash(options)
                    and old['granted_by'] == principal.principal_id,
                    'request already has different workspace authority')
                return {k: getattr(rows[0], k) for k in ('stream_id', 'event_id', 'event_hash')}
            binding = _binding(self.fabric.workspace_experiments, self.fabric, options['experiment_id'],
                               principal.principal_id, live=True)
            root = bound_workspace_root(self.fabric.workspace_experiments, binding)
            _require(self.fabric.capsule_workspace_root(capsule_id) == root,
                     'workspace task must start in the selected copy')
            for path in options['editable_paths']:
                _path(root, path)
            now = max(time.time_ns(), 1)
            value = dict(schema_version=1, capsule_id=capsule_id, request_id=request_id,
                prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(), options=options, binding=binding,
                granted_by=principal.principal_id, granted_at_ns=now,
                expires_at_ns=now + min(86400, self.runtime.delivery.journal.limits.lifetime_seconds)*10**9)
            if rows:
                value.update(granted_at_ns=rows[0].payload['granted_at_ns'], expires_at_ns=rows[0].payload['expires_at_ns'])
                _require(_hash(value) == _hash(dict(rows[0].payload)), 'request already has different workspace authority')
                _require(not any(row.event_type == _REVOKE for row in rows), 'workspace task grant revoked')
                _require(now < value['expires_at_ns'], 'workspace task grant expired')
                return {k: getattr(rows[0], k) for k in ('stream_id', 'event_id', 'event_hash')}
            _require(not prior,
                     'an existing chat request cannot gain workspace authority')
            event = self.store.append_command(command_id=correlation, command=value,
                stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
                operation_id=None, correlation_id=correlation, events=(HarnessEventSpec(_GRANT, value),))[-1]
            return {k: getattr(event, k) for k in ('stream_id', 'event_id', 'event_hash')}

    def revoke(self, principal, *, capsule_id, request_id):
        _local_user(principal)
        capsule = self.fabric._chat_capsule(capsule_id)
        self.fabric.require_capsule_permission(principal_id=principal.principal_id,
            capsule_id=capsule_id, permission='publish_content')
        correlation = self._correlation(capsule_id, request_id)
        with self._mutation_lock, self.store.acquire_execution_lease(correlation):
            rows = self._records(capsule, request_id)
            _require(bool(rows), 'workspace task grant not found')
            if not any(row.event_type == _REVOKE for row in rows):
                value = {'revoked_by': principal.principal_id}
                self.store.append_command(command_id=correlation+'/revoke', command=value,
                    stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
                    operation_id=None, correlation_id=correlation, events=(HarnessEventSpec(_REVOKE, value),))
        return {'revoked': True, 'capsule_id': capsule_id, 'request_id': request_id}

    def status(self, principal, *, capsule_id, before_sequence=None):
        """Bounded durable grant page for the first-party permission controls."""
        _local_user(principal)
        capsule = self.fabric._chat_capsule(capsule_id)
        self.fabric.require_capsule_permission(principal_id=principal.principal_id,
            capsule_id=capsule_id, permission='read_content')
        from .workspace_session_bindings import session_binding
        experiment_id = None
        current = capsule
        if self.fabric.workspace_experiments is not None:
            for _ in range(32):
                binding = session_binding(self.fabric.workspace_experiments, current.capsule_id)
                if binding is not None:
                    # A released/changed binding is not a usable copy, but its
                    # saved grants remain inspectable and revocable.
                    try:
                        bound_workspace_root(self.fabric.workspace_experiments, binding)
                        experiment_id = binding['experiment_id']
                    except WorkspaceExperimentConflict:
                        pass
                    break
                if current.parent_capsule_id is None:
                    break
                current = self.fabric._retained_capsule(current.parent_capsule_id)
        page = tuple(reversed(self.store.read_stream_events_by_type(session_stream_id(capsule.session), _GRANT,
            before_sequence=before_sequence, newest=True, limit=17)))
        now = time.time_ns()
        grants = []
        for event in page[:16]:
            rows = self._records(capsule, event.payload['request_id'])
            value = rows[0].payload
            used = {effect: sum(r.event_type == _RESERVE and r.payload['effect'] == effect
                               for r in rows[1:]) for effect in ('write', 'run')}
            state = ('revoked' if any(r.event_type == _REVOKE for r in rows)
                     else 'expired' if now >= value['expires_at_ns']
                     else 'active' if any(e.event_type == 'chat.user.message' for e in
                         self.store.read_correlation(session_stream_id(capsule.session), value['request_id']))
                     else 'pending_message')
            grants.append({'request_id': value['request_id'], 'state': state,
                'options': value['options'], 'expires_at_ms': value['expires_at_ns'] // 1_000_000,
                'writes_used': used['write'], 'runs_used': used['run']})
        return {'capsule_id': capsule_id, 'experiment_id': experiment_id, 'grants': grants,
                'next_before_sequence': page[15].sequence if len(page) > 16 else None}

    def context_suffix(self, capsule, request_id):
        rows, binding, _ = self._request_authority(capsule, request_id)
        if not rows:
            return ''
        return _context_text(rows[0].payload['options']) + (
            _CONTINUED_CONTEXT if binding.event_type == 'task.workspace.continued' else '')

    def workflow_continuation_context(self, capsule, request_id, workflow_id):
        """Project immutable original guidance; live effects still check authority."""
        notice = self.runtime.completion_notice(workflow_id)
        _require(notice is not None and notice.request_id == request_id,
            'workspace continuation differs from canonical completion')
        config = self.runtime.controller._journal(workflow_id).snapshot()['config']
        _require(config['owner_capsule_id'] == capsule.capsule_id,
            'workspace continuation belongs to another owner')
        if ('completion_delivery' not in config
                or notice.as_dict()['completion']['status'] == 'cancelled'):
            return ''
        root = self.runtime.delivery.journal.validate_workflow(config)
        _require(root['turns'].get(workflow_id) == request_id,
            'workspace continuation lacks its reserved notification turn')
        origin = root['origin']
        if origin.get('kind') != 'user_message':
            return ''
        _require(origin['capsule_id'] == capsule.capsule_id,
            'workspace continuation task belongs to another owner')
        event = self.store.read_event(origin['stream_id'], origin['event_id'])
        _require(event is not None and event.event_hash == origin['event_hash']
            and event.event_type == 'chat.user.message'
            and event.stream_id == session_stream_id(capsule.session),
            'workspace continuation origin differs from canonical user input')
        rows, binding, _ = self._request_authority(capsule, event.correlation_id)
        if not rows:
            return ''
        _require(binding.sequence < event.sequence and binding.payload['prompt_sha256']
            == hashlib.sha256(event.payload['content'].encode('utf-8')).hexdigest(),
            'workspace continuation grant differs from original request')
        # Do not resolve the mutable copy or include counters/expiry state here:
        # an accepted notification must reconstruct exactly after later effects.
        return ('\n\nOriginal workspace task guidance for this completion:'
            + _context_text(rows[0].payload['options'])
            + '\nThese are the original ceilings, not remaining attempts. This card renews nothing; '
            'live ownership, copy state, expiry, revocation and shared attempt limits still apply. '
            'When the original task has unfinished verification, preserve completed files and '
            'delegate only the remaining work; do not guess commands, timeout or working directory. '
            'Use available task-scoped application.orchestrators.create_workflow and '
            'application.orchestrators.run_workflow for this same task. Generic '
            'application.orchestrators.manage is the explicit-approval path, not a substitute '
            'for scoped coordination. If a typed schema is absent, discover it first. '
            'Report a missing or exhausted permission instead of replacing its command.')

    def assignment_context(self, capsule_id, original_request):
        """Project the canonical grant for this copy; never approve or reserve an effect."""
        if original_request is None:
            return None
        from .workflow_task_requirements import _canonical_task, validate_task_request
        reference = validate_task_request(original_request)
        prompt = _canonical_task(self.fabric, reference['origin'])
        origin = reference['origin']
        owner = self.fabric._chat_capsule(origin['capsule_id'])
        event = self.store.read_event(origin['stream_id'], origin['event_id'])
        rows, binding, _ = self._request_authority(owner, event.correlation_id)
        if not rows:
            from .task_new_projects import assignment
            selected = assignment(self.fabric, capsule_id, origin)
            return None if selected is None else {k: selected[k] for k in ('state', 'options', 'open')}
        grant, now = rows[0], time.time_ns()
        value = grant.payload
        _require(binding.sequence < event.sequence
            and binding.payload['prompt_sha256'] == hashlib.sha256(prompt.encode('utf-8')).hexdigest(),
            'workspace grant differs from exact original request')
        selected_root = bound_workspace_root(self.fabric.workspace_experiments, dict(value['binding']))
        if self.fabric.capsule_workspace_root(capsule_id) != selected_root:
            return None  # Other assigned copies do not inherit this task's grant.
        state = ('revoked' if any(row.event_type == _REVOKE for row in rows)
                 else 'active' if value['granted_at_ns'] <= now < value['expires_at_ns']
                 else 'expired')
        return {'state': state, 'options': validate_workspace_task(value['options'])}

    def reserve_capture(self, capsule_id, original_request, experiment_id, capture_id, paths):
        """Reserve the entire capture under the same durable lease and ledger as mediated writes."""
        from .task_new_projects import execution_source
        from .task_execution_authorization import _RESERVE as execution_reserve
        origin = original_request['origin']
        owner = self.fabric._chat_capsule(origin['capsule_id'])
        event = self.store.read_event(origin['stream_id'], origin['event_id'])
        if event is None or event.event_hash != origin.get('event_hash'):
            raise ValueError("Nothing published. The original write grant could not be verified for: " + ", ".join(paths))
        rows, _, source = self._request_authority(owner, event.correlation_id)
        authority = self if rows else execution_source(self.fabric, origin)[0]
        correlation = authority._correlation(owner.capsule_id, source if rows else event.correlation_id)
        with self._mutation_lock, (self.store.acquire_execution_lease(correlation) if rows else authority._effect_lease(correlation)):
            from .orchestrator_levels import ASK, READ_ONLY, configured, governing, level_in, saved_settings
            settings = saved_settings(self.fabric)
            if configured(settings) and level_in(settings, governing(self.fabric, capsule_id)) in (ASK, READ_ONLY):
                raise ValueError("Nothing published. The current permission level does not allow automatic writes: "
                                 + ", ".join(paths))
            task = self.assignment_context(capsule_id, original_request)
            if not task or task['state'] != 'active' or task['options']['experiment_id'] != experiment_id:
                raise ValueError("Nothing published. The workspace write grant is no longer active for: " + ", ".join(paths))
            options = task['options']
            if not task.get('open') and set(paths) - set(options['editable_paths']):
                raise ValueError("Files outside the current write grant: " + ", ".join(sorted(set(paths) - set(options['editable_paths']))))
            marker = {'effect': 'write'}
            if authority is self:
                rows = self._records(owner, source)
                kind = _RESERVE
            else:
                _, _, _, rows = execution_source(self.fabric, origin)
                kind = execution_reserve
                marker = {'project_effect': {'experiment_id': experiment_id, 'effect': 'write'}}
            reserved = [r.payload for r in rows if r.event_type == kind]
            remaining = options['max_writes'] - sum(all(r.get(k) == v for k, v in marker.items()) for r in reserved)
            known = {r['invocation_sha256'] for r in reserved}
            ids = [_hash(['native-capture', capture_id, path]) for path in sorted(paths)]
            fresh = [key for key in ids if key not in known]
            if len(fresh) > remaining:
                raise ValueError(f"Nothing published. max_writes is {options['max_writes']} with {remaining} left for: " + ", ".join(sorted(paths)))
            if authority is not self:
                maximum = rows[0].payload['options']['max_effects']
                if len(reserved) + len(fresh) > maximum:
                    raise ValueError(f"Nothing published. The shared limit is {maximum} actions, "
                                     f"with {maximum - len(reserved)} left for: " + ", ".join(sorted(paths)))
            # Keep the grant lease across journal batches. On restart only the missing files
            # need reservations, and capture cannot publish before all batches have committed.
            from .harness_event_store import MAX_HARNESS_EVENTS_PER_COMMAND
            for offset in range(0, len(fresh), MAX_HARNESS_EVENTS_PER_COMMAND):
                batch = fresh[offset:offset + MAX_HARNESS_EVENTS_PER_COMMAND]
                events = tuple(HarnessEventSpec(kind, {'invocation_sha256': key, **marker}) for key in batch)
                self.store.append_command(command_id=correlation+'/capture-'+_hash(batch), command={'writes': batch},
                    stream_id=rows[0].stream_id, stream_kind='session', session=owner.session, operation_id=None,
                    correlation_id=correlation, events=events)

    def authorize(self, invocation, *, previous=None):
        return self._authorize(invocation, previous=previous, reserve_run=False)

    def admit_workspace_run(self, invocation, *, previous):
        """Spend an attempt only after the command service admits history capacity."""
        _require(invocation.tool_id == 'application.workspaces.run_tests' and previous is not None,
                 'workspace run admission requires its exact task approval')
        return self._authorize(invocation, previous=previous, reserve_run=True)

    def _authorize(self, invocation, *, previous, reserve_run):
        if invocation.tool_id not in WORKSPACE_EFFECT_TOOLS:
            _require(previous is None, 'workspace grant cannot authorize this tool')
            return None
        from .orchestrator_levels import ASK, gate
        level = gate(self.fabric, invocation, previous)  # perm-levels: the caller's orchestrator's own level.
        if level == ASK:
            return None
        snapshot = self.fabric._operation_authority(invocation.operation_id).snapshot()
        _require(snapshot is not None, 'workspace task has no owned operation')
        workload = next((w for w in snapshot.workloads if w.workload_id == invocation.workload_id), None)
        _require(workload is not None and workload.attempt == invocation.workload_attempt,
                 'workspace task workload attempt changed')
        caller = workload.owner_capsule_id
        capsule = self.fabric._retained_capsule(caller)
        _require(capsule.capsule_kind != 'reviewer' and invocation.role_id == 'worker.workspace-edit',
                 'workspace effects require the delegated editing worker role')
        context = ApplicationServiceContext(invocation.invocation_id,
            ApplicationPrincipal.internal('capsule/'+caller, ('workspaces:manage',)),
            operation_id=invocation.operation_id, mediated_workload_id=invocation.workload_id,
            mediated_lease_id=invocation.lease_id, mediated_fencing_token=invocation.fencing_token)
        lineage = resolve_workflow_continuation(self.runtime, context, owner_capsule_id=caller,
            command_id=invocation.invocation_id, include_worker_origin=True)
        root = None if 'origin' in lineage else self.runtime.delivery.journal.root(lineage['root_id'])
        origin = lineage['origin'] if root is None else root['origin']
        if origin.get('kind') != 'user_message':
            _require(previous is None, 'workspace approval lost its user origin')
            return None
        owner = self.fabric._chat_capsule(origin['capsule_id'])
        event = self.store.read_event(origin['stream_id'], origin['event_id'])
        _require(event is not None and event.event_hash == origin['event_hash']
            and event.event_type == 'chat.user.message' and event.stream_id == session_stream_id(owner.session),
            'workspace task origin differs from canonical user input')
        _, _, source_request_id = self._request_authority(owner, event.correlation_id)
        correlation = self._correlation(owner.capsule_id, source_request_id)
        with self._mutation_lock, self.store.acquire_execution_lease(correlation):
            rows, binding, checked_source = self._request_authority(owner, event.correlation_id)
            _require(checked_source == source_request_id, 'workspace continuation source changed')
            if not rows:
                from .task_new_projects import authorize
                return authorize(self, invocation, origin=origin, root=root,
                    previous=previous, reserve_run=reserve_run, level=level)
            grant = rows[0]
            value = grant.payload
            options = value['options']
            now = time.time_ns()
            _refuse(not any(row.event_type == _REVOKE for row in rows), 'workspace task grant revoked')
            _require(binding.sequence < event.sequence and binding.payload['prompt_sha256'] == hashlib.sha256(event.payload['content'].encode()).hexdigest(),
                     'workspace grant differs from exact original request')
            _refuse(value['granted_at_ns'] <= now < value['expires_at_ns']
                and (root is None or now < root['expires_at_ns']), 'workspace task grant expired')
            selected_root = bound_workspace_root(self.fabric.workspace_experiments, dict(value['binding']))
            _require(self.fabric.capsule_workspace_root(caller) == selected_root,
                     'caller is outside the authorized workspace copy')
            payload = invocation.arguments
            _refuse(payload.get('experiment_id') == options['experiment_id'], 'different workspace experiment')
            effect = 'run' if invocation.tool_id == 'application.workspaces.run_tests' else 'write'
            if effect == 'write':
                from .workflow_workspace_scopes import operation_scope
                scope = operation_scope(self.fabric, invocation.operation_id, invocation.workload_id)
                if scope is not None and payload.get('path') not in scope:
                    from .workflow_workspace_scopes import generated_by, generated_refusal
                    stage = generated_by(self.fabric, invocation.operation_id, payload.get('path'))
                    if stage is not None:  # Source258: the editor can correct this, so it hears why.
                        from .mediated_tool_contracts import MediatedToolInvalidArguments
                        raise MediatedToolInvalidArguments(generated_refusal(stage, payload.get('path')))
                    _refuse(False, 'file write is outside this worker assignment scope')
            if invocation.tool_id == 'application.workspaces.replace_text':
                _refuse(set(payload) == {'experiment_id', 'path', 'expected_sha256', 'find', 'replacement'}
                    and payload['path'] in options['editable_paths']
                    and isinstance(payload['expected_sha256'], str)
                    and len(payload['expected_sha256']) == 64
                    and isinstance(payload['find'], str) and bool(payload['find'])
                    and isinstance(payload['replacement'], str)
                    and len(payload['find'].encode()) <= 32768
                    and len(payload['replacement'].encode()) <= 32768,
                    'text replacement is outside the workspace task grant')
                _path(selected_root, payload['path'])
            elif invocation.tool_id == 'application.workspaces.append_text':
                _refuse(set(payload) == {'experiment_id', 'path', 'expected_sha256', 'content'}
                    and payload['path'] in options['editable_paths']
                    and isinstance(payload['expected_sha256'], str)
                    and len(payload['expected_sha256']) == 64
                    and isinstance(payload['content'], str) and bool(payload['content'])
                    and len(payload['content'].encode()) <= 32768,
                    'text append is outside the workspace task grant')
                _path(selected_root, payload['path'])
            elif invocation.tool_id == 'application.workspaces.delete_file':
                _refuse(set(payload) == {'experiment_id', 'path', 'expected_sha256'}
                    and payload['path'] in options['editable_paths']
                    and payload['path'] in options.get('deletable_paths', ())
                    and isinstance(payload['expected_sha256'], str)
                    and len(payload['expected_sha256']) == 64
                    and all(c in '0123456789abcdef' for c in payload['expected_sha256']),
                    'file deletion is outside the workspace task grant')
                _path(selected_root, payload['path'])
            elif effect == 'write':
                payload = {'expected_sha256': None, **payload}
                expected = payload['expected_sha256']
                _refuse(set(payload) == {'experiment_id', 'path', 'expected_sha256', 'content'}
                    and payload['path'] in options['editable_paths']
                    and (expected is None or (isinstance(expected, str) and len(expected) == 64
                         and all(c in '0123456789abcdef' for c in expected)))
                    and isinstance(payload['content'], str)
                    and len(payload['content'].encode()) <= 32768, 'file write is outside the workspace task grant')
                _path(selected_root, payload['path'])
            else:
                _refuse(set(payload) == {'experiment_id', 'run_id', 'runtime', 'arguments', 'timeout_seconds'},
                         'test request fields differ from grant')
                command = {k: payload[k] for k in ('runtime', 'arguments', 'timeout_seconds')}
                _refuse(any(_hash(command) == _hash(dict(c)) for c in options['commands']),
                         'test command is outside the workspace task grant')
            reference = {k: getattr(grant, k) for k in ('stream_id', 'event_id', 'event_hash')}
            approval = MediatedToolApproval('workspace-approval-'+_hash([reference, invocation.invocation_sha256]),
                invocation.invocation_sha256, value['granted_by'], value['granted_at_ns'], value['expires_at_ns'],
                task_grant=reference)
            if previous is not None:
                _require(approval == previous, 'saved approval differs from exact workspace authority')
            reservation = {'invocation_sha256': invocation.invocation_sha256, 'effect': effect}
            existing = [r for r in rows[1:] if r.event_type == _RESERVE and r.payload['invocation_sha256'] == invocation.invocation_sha256]
            if existing:
                _require(dict(existing[0].payload) == reservation, 'workspace effect reservation changed')
            else:
                _require(previous is None or effect == 'run', 'saved workspace approval lacks its reservation')
                if sum(r.event_type == _RESERVE and r.payload['effect'] == effect for r in rows[1:]) >= options['max_writes' if effect == 'write' else 'max_runs']:
                    raise WorkspaceTaskAttemptLimitReached(effect)
                # Approval alone does not consume a test attempt. The run service
                # calls admission under its capacity transaction, before any
                # process can start. Writes retain their existing reservation.
                if effect == 'run' and not reserve_run:
                    return approval
                self.store.append_command(command_id=correlation+'/'+invocation.invocation_sha256, command=reservation,
                    stream_id=grant.stream_id, stream_kind='session', session=owner.session, operation_id=None,
                    correlation_id=correlation, events=(HarnessEventSpec(_RESERVE, reservation),))
            return approval
