"""Blank managed projects and finite effects derived from a real Full auto task.

The host creates an empty copy and records its origin and finite file/command
allowlists in the immutable branch. New policy47 requests can continue their own
AR-created copy under fresh bounded authority; restored/arbitrary repositories
remain excluded. Existing explicit task grants take precedence, including denials.
"""
import hashlib
import json
import time

from .harness_event_store import HarnessEventSpec, session_stream_id
from .mediated_tool_contracts import (MediatedToolActionLimitReached, MediatedToolApproval, MediatedToolInvalidArguments,
                                      MediatedToolPermissionDenied)
from .task_execution_authorization import _RESERVE, _REVOKE, _hash, _refuse, _require, _running_switches
from .task_workspace_authorization import MAX_TASK_RUNS, MAX_TASK_WRITES
from .task_workspace_authorization import canonical_task_path, validate_workspace_task, WorkspaceTaskAttemptLimitReached
from .workspace_file_edits import _path
from .workspace_session_bindings import bound_workspace_root


_REVOKED = 'Project execution grant revoked'
_EXPIRED = 'Project execution grant expired'


def execution_source(fabric, origin):
    """Resolve only canonical host lineage, never a model-provided grant."""
    _require(origin.get('kind') == 'user_message', 'A new project needs its original user task')
    authority = fabric.task_execution_authority
    _require(authority is not None, 'Execution task authority unavailable')
    owner = fabric._chat_capsule(origin['capsule_id'])
    event = fabric.event_store.read_event(origin['stream_id'], origin['event_id'])
    _require(event is not None and event.event_type == 'chat.user.message'
        and event.event_hash == origin['event_hash']
        and event.stream_id == session_stream_id(owner.session), 'Project user origin changed')
    rows = authority._records(owner, event.correlation_id)
    _require(bool(rows), 'A new project needs a fresh Full auto request or explicit workspace permission')
    value = rows[0].payload
    _require(value['policy_version'] >= 43 and value['options']['mode'] == 'full_auto',
        'This saved request does not authorize automatic new projects; use a fresh Full auto request')
    _require(rows[0].sequence < event.sequence and value['prompt_sha256'] ==
        hashlib.sha256(event.payload['content'].encode()).hexdigest(), 'Project grant differs from user task')
    _refuse(not any(row.event_type == _REVOKE for row in rows), _REVOKED)  # B2: grant decisions, answered as refusals.
    _refuse(value['granted_at_ns'] <= time.time_ns() < authority.expiry_of(value, origin), _EXPIRED)  # Source309c
    # An explicit workspace grant (even revoked) must never be replaced by a
    # derived new-project permission on the same original request.
    _require(not fabric.task_workspace_authority._request_authority(owner, event.correlation_id)[0],
        'This task already has explicit workspace authority')
    return authority, owner, event, rows


def validate_prepare(fabric, *, creation, config, principal_id, request_hash, context):
    """Validate new_project authority, task options, and seed checkpoint without disk materialization."""
    from .workflow_delivery_origin import resolve_workflow_continuation
    parent = creation['parent_capsule_id']
    fabric.require_capsule_permission(principal_id=principal_id, capsule_id=parent, permission='read_content')
    from .workspace_session_bindings import _capsule_workspace_binding
    _require(_capsule_workspace_binding(fabric, parent) is None,
        'Create a new project from an independent session, not inside another project')
    origin = None
    if principal_id.startswith('capsule/'):
        _require(context is not None and context.coordination_action == 'create',
            'Automatic project creation requires a task-scoped coordination call')
        _require(principal_id == 'capsule/' + parent, 'Project creator must be its parent')
        lineage = resolve_workflow_continuation(fabric.task_workspace_authority.runtime, context,
            owner_capsule_id=parent, command_id=creation['command_id'], include_worker_origin=True)
        root = None if 'origin' in lineage else fabric.task_workspace_authority.runtime.delivery.journal.root(lineage['root_id'])
        origin = lineage['origin'] if root is None else root['origin']
        execution_source(fabric, origin)
    else:
        _require(context is not None and context.principal.authenticated and not context.principal.remote
            and (principal_id == 'user' or principal_id.startswith('first-party-ui:')),
            'Manual project creation requires the local operator')
    experiment_id = 'new-project-' + request_hash[:40]
    options = validate_workspace_task({'experiment_id': experiment_id, **config['project_task']})
    _require(options['experiment_id'] == experiment_id, 'Project identity is host assigned')
    seed = config.get('seed_checkpoint_id')
    if seed is not None:
        # Source178: start from the agent's own capture (secrets and dependency folders already left out, Source177).
        _require(principal_id.startswith('capsule/'), "Only an agent's Full auto project starts from a capture")
        try:
            snapshot = fabric.workspace_experiments.get_snapshot(seed)
        except KeyError:
            raise ValueError('seed_checkpoint_id was not found; capture the files first with workspaces.manage '
                             'checkpoint_capture') from None
        _require(snapshot['snapshot_kind'] == 'checkpoint' and snapshot['created_by'] == principal_id,
            'seed_checkpoint_id must be a checkpoint this agent captured itself')
    return experiment_id, options, origin, seed


def materialize_prepared(fabric, *, experiment_id, seed, principal_id, context):
    """Materialize the validated project workspace on disk (safe to run outside agent_graph._mutation_lease)."""
    from .workspace_materialization import materialize_checkpoint
    cancel = None if context is None else context.cancelled
    if seed is None:
        seed = fabric.workspace_experiments.create_empty_checkpoint(
            created_by=principal_id, cancel_check=cancel)['snapshot_id']
    materialize_checkpoint(fabric.workspace_experiments, seed,
        experiment_id=experiment_id, created_by=principal_id, cancel_check=cancel)


def prepare(fabric, *, creation, config, principal_id, request_hash, context):
    experiment_id, options, origin, seed = validate_prepare(
        fabric, creation=creation, config=config, principal_id=principal_id,
        request_hash=request_hash, context=context)
    materialize_prepared(fabric, experiment_id=experiment_id, seed=seed,
        principal_id=principal_id, context=context)
    return experiment_id, options, origin


def assignment(fabric, capsule_id, origin):
    """Read the exact owning branch; task history grants no new permission."""
    from .conversation_branches import branch_metadata
    from .workspace_session_bindings import _capsule_workspace_binding
    binding = _capsule_workspace_binding(fabric, capsule_id)
    if binding is None:
        return None
    metadata = branch_metadata(fabric, binding['capsule_id'])
    if not metadata or metadata.get('mode') != 'new_project':
        return _switched_copy(fabric, binding, origin)  # Source219
    if metadata.get('project_origin') != origin:
        # A new user message is new authority, never a replay or renewal of the
        # failed attempt. Only AR-created empty projects are eligible; restored
        # repositories and manually created copies keep explicit task grants.
        previous = metadata.get('project_origin')
        if not isinstance(previous, dict) or not binding['created_by'].startswith('capsule/'):
            return _switched_copy(fabric, binding, origin)  # Source219
        if origin['capsule_id'] not in {previous['capsule_id'], binding['capsule_id']}:
            return None
        # Ordinary approval-guided/read-only tasks do not acquire project write
        # authority, and must not fail merely because a project is present.
        current = fabric.task_execution_authority
        if current is None:
            return None
        owner = fabric._chat_capsule(origin['capsule_id'])
        event = fabric.event_store.read_event(origin['stream_id'], origin['event_id'])
        rows = () if event is None else current._records(owner, event.correlation_id)
        if (
            not rows
            or rows[0].payload['policy_version'] < 47
            or rows[0].payload.get('options', {}).get('mode') != 'full_auto'
        ):
            return None
        authority, owner, event, rows = execution_source(fabric, origin)
        project = fabric._retained_capsule(binding['capsule_id'])
        _require(binding['created_by'] == 'capsule/' + project.parent_capsule_id,
            'Project creation owner changed')
        fabric.require_capsule_permission(principal_id='capsule/' + owner.capsule_id,
            capsule_id=binding['capsule_id'], permission='read_content')
    options = validate_workspace_task(metadata['project_task'])
    _require(options['experiment_id'] == binding['experiment_id']
        and metadata.get('workspace') == binding, 'New project binding changed')
    authority, owner, event, rows = execution_source(fabric, origin)
    _require(rows[0].sequence < event.sequence, 'New project task is not canonical')
    # Only a project an agent made reaches here. Restored repositories and manual copies returned None above.
    return {'state': 'active', 'options': options, 'binding': binding, 'open': True}


def _switched_copy(fabric, binding, origin):
    """Source219 (the user, 2026-11-05): with "Full auto editing your repo copies" on, a Full auto message's workers
    edit and test the person's copy as they would a project Rocko made. The message's grant must have recorded the
    switch and it must still be on since the last start; an explicit workspace grant still takes precedence."""
    authority = fabric.task_execution_authority
    if authority is None or origin.get('kind') != 'user_message':
        return None
    owner = fabric._chat_capsule(origin['capsule_id'])
    event = fabric.event_store.read_event(origin['stream_id'], origin['event_id'])
    rows = () if event is None else authority._records(owner, event.correlation_id)
    if (not rows or rows[0].payload['options']['mode'] != 'full_auto'
            or 'workspace_edits' not in _running_switches(rows[0].payload)):
        return None
    execution_source(fabric, origin)  # The exact message, revocation, expiry, and no explicit workspace grant.
    fabric.require_capsule_permission(principal_id='capsule/' + owner.capsule_id,
        capsule_id=binding['capsule_id'], permission='read_content')
    options = {'experiment_id': binding['experiment_id'], 'editable_paths': [], 'commands': [],
               'max_writes': MAX_TASK_WRITES, 'max_runs': MAX_TASK_RUNS}
    return {'state': 'active', 'options': options, 'binding': binding, 'open': True}


def _switched(fabric, binding, origin):
    """perm-levels: True when assignment() answered with _switched_copy (the person's own copy), by the same tests."""
    from .conversation_branches import branch_metadata
    metadata = branch_metadata(fabric, binding['capsule_id'])
    if not metadata or metadata.get('mode') != 'new_project':
        return True
    previous = metadata.get('project_origin')
    return previous != origin and (not isinstance(previous, dict) or not binding['created_by'].startswith('capsule/'))


def path_granted(grant, path):
    """A project AR made itself may add any canonical file under Full auto. Every other grant stays an exact list."""
    return canonical_task_path(path) if grant.get('open') else path in grant['options']['editable_paths']


def command_granted(grant, command):
    """The offline sandbox and the limits in `workspace_commands` hold either way."""
    return bool(grant.get('open')) or any(_hash(command) == _hash(c) for c in grant['options']['commands'])


def _is_owned_sub_orchestrator(fabric, *, caller_id, parent_id):
    """True when parent_id is an active sub_orchestrator descendant of caller_id allowed to have children."""
    graph = getattr(fabric, 'agent_graph', None)
    snapshot_fn = getattr(graph, 'snapshot', None)
    if not callable(snapshot_fn):
        return False
    snapshot = snapshot_fn()
    capsules = {item.capsule_id: item for item in getattr(snapshot, 'capsules', ())}
    parent = capsules.get(parent_id)
    if (parent is None or parent.status != 'active' or parent.capsule_kind != 'sub_orchestrator'
            or not parent.can_create_children):
        return False
    cursor = capsules.get(parent.parent_capsule_id) if parent.parent_capsule_id else None
    seen = {parent_id}
    while cursor is not None and cursor.capsule_id not in seen:
        if cursor.capsule_id == caller_id:
            return True
        seen.add(cursor.capsule_id)
        cursor = capsules.get(cursor.parent_capsule_id) if cursor.parent_capsule_id else None
    return False


def place_under_owner(fabric, *, parent_id, principal_id, command_id, context):
    """A Full auto task may put a child straight under a project its agent made, or under an active sub-orchestrator
    descendant the caller owns.

    A later Full auto message counts, by the new-message rule in `assignment`. Anything else keeps the generic approval
    route. Graph checks on the parent's authority still apply.
    """
    from .workflow_delivery_origin import resolve_workflow_continuation
    _require(principal_id.startswith('capsule/'), 'Only an agent places a child this way')
    caller_id = principal_id.removeprefix('capsule/')
    runtime = fabric.task_workspace_authority.runtime
    lineage = resolve_workflow_continuation(runtime, context, owner_capsule_id=caller_id,
        command_id=command_id, include_worker_origin=True)
    origin = lineage['origin'] if 'origin' in lineage else runtime.delivery.journal.root(lineage['root_id'])['origin']
    execution_source(fabric, origin)
    if _is_owned_sub_orchestrator(fabric, caller_id=caller_id, parent_id=parent_id):
        return
    selected = assignment(fabric, parent_id, origin)
    _require(selected is not None and selected['binding']['capsule_id'] == parent_id
        and selected['binding']['created_by'] == principal_id,
        'parent_capsule_id must be the owner of a project this agent created. For a project\'s owner, read '
        'orchestrators.read {"action":"project_agents","experiment_id":"<project ID>"}')


def continues_own_work(fabric, caller, workflow, origin, root):
    """A new Full auto message may run a workflow the same agent made under an earlier message.

    Its workers still write under that earlier message, so a plan whose permission has ended is refused here,
    in plain words, rather than at a worker's first write. Any other kind of plan takes the exact-approval route.
    """
    if workflow.get('owner_capsule_id') != caller:
        return False
    try:
        execution_source(fabric, origin)
    except MediatedToolPermissionDenied:
        return False
    reason = 'its task has expired' if time.time_ns() >= root['expires_at_ns'] else None
    if reason is None:
        try:
            execution_source(fabric, root['origin'])
        except MediatedToolPermissionDenied as error:
            if str(error) not in {_REVOKED, _EXPIRED}:
                return False
            reason = str(error)
    if reason is not None:
        raise PermissionError('This workflow was made under an earlier message and its permission has ended: '
                              f'{reason}. Nothing ran. Create a new workflow from this plan.')
    return True


def authorize(workspace_authority, invocation, *, origin, root, previous, reserve_run, level=None):
    """Use the original shared action cap and finite per-project write/test caps."""
    fabric = workspace_authority.fabric
    snapshot = fabric._operation_authority(invocation.operation_id).snapshot()
    workload = next((w for w in snapshot.workloads if w.workload_id == invocation.workload_id), None)
    _require(workload is not None and workload.attempt == invocation.workload_attempt,
        'New project workload changed')
    selected = assignment(fabric, workload.owner_capsule_id, origin)
    if selected is None:
        _require(previous is None, 'Saved project approval has no project')
        return None
    if level == 'ask_risky' and _switched(fabric, selected['binding'], origin):
        # perm-levels: Ask only for risky actions keeps the "editing your repo copies" stop asking.
        _refuse(previous is None, 'This orchestrator is on Ask only for risky actions; editing a repository copy asks')
        return None
    execution, owner, event, _ = execution_source(fabric, origin)
    correlation = execution._correlation(owner.capsule_id, event.correlation_id)
    with execution._effect_lease(correlation):
        _, _, _, rows = execution_source(fabric, origin)
        selected = assignment(fabric, workload.owner_capsule_id, origin)
        _require(selected is not None, 'Caller does not own a new project for this user task')
        options, binding = selected['options'], selected['binding']
        project_root = bound_workspace_root(fabric.workspace_experiments, binding)
        _refuse(root is None or time.time_ns() < root['expires_at_ns'], 'Project task expired')
        payload = invocation.arguments
        if payload.get('experiment_id') != options['experiment_id']:
            raise MediatedToolInvalidArguments(f"Different new project. Use experiment_id {options['experiment_id']}.")
        effect = 'run' if invocation.tool_id == 'application.workspaces.run_tests' else 'write'
        if effect == 'write':
            from .workflow_workspace_scopes import operation_scope
            scope = operation_scope(fabric, invocation.operation_id, invocation.workload_id)
            # The model can correct these, so it hears why and keeps its step.
            path = payload.get('path')
            if scope is not None and path not in scope:
                from .workflow_workspace_scopes import generated_by, generated_refusal
                stage = generated_by(fabric, invocation.operation_id, path)
                if stage is not None:  # Source258
                    raise MediatedToolInvalidArguments(generated_refusal(stage, path))
                raise MediatedToolInvalidArguments("Write outside this worker's file scope. Allowed paths: " + ", ".join(sorted(scope)))
            if not path_granted(selected, path):
                if selected.get('open'):
                    raise MediatedToolInvalidArguments(f'Write outside the project: {path!r} is not a usable path. '
                                                       'Use a relative path with no "..", ":" or backslash, and not under .git.')
                raise MediatedToolInvalidArguments('Write outside new project assignment. Allowed paths: '
                                                   + ', '.join(options['editable_paths']))
            if (invocation.tool_id == 'application.workspaces.delete_file'
                    and payload.get('path') not in options.get('deletable_paths', ())
                    # Source223: in scope, by the check above. No scope arises only off a workflow (fresh editing
                    # workflows must declare file_scopes); there an open permission deletes nothing (Source226).
                    and not (selected.get('open') and scope is not None)):
                raise MediatedToolInvalidArguments('File deletion was not included in this project permission. '
                    'A worker may delete only a file in its own assigned file scope.')
            _path(project_root, payload['path'])
        else:
            command = {k: payload.get(k) for k in ('runtime', 'arguments', 'timeout_seconds')}
            if not command_granted(selected, command):
                raise MediatedToolInvalidArguments('Test command outside new project permission. Allowed: '
                                                   + json.dumps(options['commands']))
        grant = rows[0]
        value = grant.payload
        reference = {k: getattr(grant, k) for k in ('stream_id', 'event_id', 'event_hash')}
        approval = MediatedToolApproval('project-approval-' + _hash([reference, invocation.invocation_sha256]),
            invocation.invocation_sha256, value['granted_by'], value['granted_at_ns'], value['expires_at_ns'],
            task_grant=reference)
        _require(previous is None or previous == approval, 'Saved project approval changed')
        marker = {'experiment_id': options['experiment_id'], 'effect': effect}
        reserved = [r for r in rows[1:] if r.event_type == _RESERVE]
        existing = next((r for r in reserved if r.payload['invocation_sha256'] == invocation.invocation_sha256), None)
        if existing is not None:
            _require(existing.payload.get('project_effect') == marker, 'Project reservation changed')
            return approval
        _require(previous is None or effect == 'run', 'Saved project reservation missing')
        used = sum(r.payload.get('project_effect') == marker for r in reserved)
        if used >= options['max_runs' if effect == 'run' else 'max_writes']:
            raise WorkspaceTaskAttemptLimitReached(effect)
        if len(reserved) >= value['options']['max_effects']:  # B2: typed, so the call is refused, not the turn.
            raise MediatedToolActionLimitReached(
                'Automatic action limit reached. This call was not approved or run. Finish with what you have, '
                'or ask the person for a new message with a larger action limit.')
        # Test admission retains the existing history-capacity check before
        # spending an attempt. An authorization read never consumes a run.
        if effect == 'run' and not reserve_run:
            return approval
        reservation = {'invocation_sha256': invocation.invocation_sha256, 'project_effect': marker}
        execution.store.append_command(command_id=correlation + '/' + invocation.invocation_sha256,
            command=reservation, stream_id=grant.stream_id, stream_kind='session', session=owner.session,
            operation_id=None, correlation_id=correlation, events=(HarnessEventSpec(_RESERVE, reservation),))
        return approval
