"""Durable session ownership of restored workspaces; no source-root fallback.

A binding is reserved before publishing the capsule. An interrupted creation
retains its reservation for exact retry, protecting files from cleanup while
the event and agent-graph stores complete their recoverable publication.
"""
from __future__ import annotations

import re
import hashlib
from collections.abc import Mapping

from .workspace_experiments import WorkspaceExperimentConflict, _identifier
from .workspace_materialization import experiment_root, read_experiment

_SHA = re.compile('[a-f0-9]{64}')
MAX_PROJECT_AGENTS = 32
MAX_PROJECT_MATCHES = 8
# A1 fix 4: a project whose copy AR cleared stays listed (the person knows it by name) and is marked, so no new task is
# sent to it.
CLEARED_USE = ("A project with copy_cleared had its files cleared after that many days without use: its agents can't "
               "work on it any more. Work on it starts a new project from the same folder; its conversation is kept.")


def _cleared(release_json):
    """{'after_days': N} when AR cleared this project's copy (workspace_copy_retirement), else None."""
    if release_json is None:
        return None
    from .workspace_copy_retirement import cleared_after_days
    days = cleared_after_days(release_json)
    return None if days is None else {'after_days': days}


def _words(text):
    return set(re.findall('[a-z0-9]+', str(text).lower()))


def _project_matches(fabric, text, *, principal_id):
    """The caller's own projects whose owner name or ID holds every word of text, newest first."""
    words = _words(text)
    if not words:
        return [], []
    listed = _owned_project_rows(fabric, principal_id=principal_id)
    return [row for row in listed if words <= _words(f"{row['name']} {row['owner_capsule_id']}")], listed


def _checked_binding(authority, connection, *, capsule_id, experiment_id, request_sha256, created_by,
                     seeded_project=False):
    capsule_id = _identifier(capsule_id, 'capsule_id')
    experiment_id = _identifier(experiment_id, 'experiment_id')
    created_by = _identifier(created_by, 'created_by')
    if not isinstance(request_sha256, str) or not _SHA.fullmatch(request_sha256):
        raise ValueError('Session workspace requires an exact creation identity')
    if connection.execute('SELECT 1 FROM workspace_session_releases WHERE capsule_id=?',
                          (capsule_id,)).fetchone() is not None:
        raise WorkspaceExperimentConflict('Session workspace was released; create a new session and copy')
    receipt = read_experiment(authority, experiment_id)
    expected = {'capsule_id': capsule_id, 'experiment_id': experiment_id,
                'request_sha256': request_sha256, 'receipt_sha256': receipt['receipt_sha256'],
                'checkpoint_sha256': receipt['checkpoint_sha256'], 'created_by': created_by}
    previous = connection.execute(
        'SELECT * FROM workspace_session_bindings WHERE capsule_id=? OR experiment_id=?',
        (capsule_id, experiment_id)).fetchall()
    if previous and (len(previous) != 1 or dict(previous[0]) != expected):
        raise WorkspaceExperimentConflict('Experiment or session already has a different workspace owner')
    # Existing exact reservations own the copy, independent of the source path.
    # Relocation may recover that reservation; it must not authorize a new one.
    source_identity = 'sha256:' + hashlib.sha256(str(authority.workspace_root).encode('utf-8')).hexdigest()
    # Source180 (P179L): a project the host just made from the agent's own capture of a listed folder carries that
    # folder's identity. `prepare` checked the capture; only this request's host-assigned copy is let through.
    own_project = seeded_project and experiment_id == 'new-project-' + request_sha256[:40]
    if not previous and not own_project and receipt.get('source_workspace_id') != source_identity:
        raise WorkspaceExperimentConflict(
            'Experiment belongs to another source workspace. Existing bound copies can resume; '
            'a new conversation requires a checkpoint from the current workspace.'
        )
    return expected, bool(previous)


def validate_session_binding(authority, **request):
    """Read-only preflight; bind_session repeats it atomically before reservation."""
    connection = authority._connect()
    try:
        expected, _ = _checked_binding(authority, connection, **request)
        return expected
    finally:
        connection.close()


def bind_session(authority, *, capsule_id, experiment_id, request_sha256, created_by, seeded_project=False):
    connection = authority._connect()
    try:
        connection.execute('BEGIN IMMEDIATE')
        expected, previous = _checked_binding(authority, connection, capsule_id=capsule_id,
            experiment_id=experiment_id, request_sha256=request_sha256, created_by=created_by,
            seeded_project=seeded_project)
        if not previous:
            connection.execute(
                'INSERT INTO workspace_session_bindings VALUES(?,?,?,?,?,?)', tuple(expected.values()))
        connection.execute('COMMIT')
        return expected
    except BaseException:
        if connection.in_transaction:
            connection.execute('ROLLBACK')
        raise
    finally:
        connection.close()


def session_binding(authority, capsule_id):
    connection = authority._connect()
    try:
        row = connection.execute('SELECT * FROM workspace_session_bindings WHERE capsule_id=?',
                                 (_identifier(capsule_id, 'capsule_id'),)).fetchone()
        return None if row is None else dict(row)
    finally:
        connection.close()


def bound_workspace_root(authority, binding):
    connection = authority._connect()
    try:
        released = connection.execute('SELECT release_json FROM workspace_session_releases WHERE capsule_id=?',
                                      (binding['capsule_id'],)).fetchone()
    finally:
        connection.close()
    if released is not None:
        # A1: a copy AR cleared after the setting's days says so, with its kept patch and how to continue.
        from .workspace_copy_retirement import cleared_words
        raise WorkspaceExperimentConflict(cleared_words(authority, binding, released['release_json'])
                                          or 'Session workspace was released')
    current = session_binding(authority, binding['capsule_id'])
    if current != binding:
        raise WorkspaceExperimentConflict('Session workspace ownership changed')
    receipt = read_experiment(authority, binding['experiment_id'])
    if (receipt['receipt_sha256'] != binding['receipt_sha256']
            or receipt['checkpoint_sha256'] != binding['checkpoint_sha256']):
        raise WorkspaceExperimentConflict('Session workspace receipt changed')
    return experiment_root(authority, binding['experiment_id'])


def _agent_row(capsule):
    return {'capsule_id': capsule.capsule_id, 'capsule_kind': capsule.capsule_kind, 'status': capsule.status,
            'parent_capsule_id': capsule.parent_capsule_id, 'capability_ids': list(capsule.capability_ids),
            'model_route_ref': capsule.model_route_ref}


def project_agents(fabric, experiment_id, *, principal_id):
    """Who works on a project: its owner and the agents under it that this reader may see.

    One session row owns a project, and the workers and reviewers under it share its files, the same walk as
    `_capsule_workspace_binding`. This read grants nothing: workflow and write checks still apply.
    """
    try:
        experiment_id = _identifier(experiment_id, 'experiment_id')
    except ValueError:
        # Not an ID, but a project's name may hold spaces ("blog sitemap"): it is matched by name below.
        if not (isinstance(experiment_id, str) and 0 < len(experiment_id) <= 256 and experiment_id.isprintable()):
            raise
    if fabric.workspace_experiments is None:
        raise WorkspaceExperimentConflict('Session workspace authority is unavailable')
    connection = fabric.workspace_experiments._connect()
    try:
        row = connection.execute(
            'SELECT b.capsule_id, b.created_by, r.release_json FROM workspace_session_bindings b '
            'LEFT JOIN workspace_session_releases r ON r.capsule_id=b.capsule_id WHERE b.experiment_id=?',
            (experiment_id,)).fetchone()
    finally:
        connection.close()
    capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    if row is None or row['capsule_id'] not in capsules:
        # The user names a project ("bloggen"); a model may send that name where the ID goes.
        matches, listed = _project_matches(fabric, experiment_id, principal_id=principal_id)
        if len(matches) == 1:
            return project_agents(fabric, matches[0]['experiment_id'], principal_id=principal_id)
        if matches:
            return {'experiment_id': None, 'matches': matches[:MAX_PROJECT_MATCHES],
                    'more_matches': len(matches) > MAX_PROJECT_MATCHES,
                    'use': f'Several of your projects match {experiment_id!r}, newest first. Read project_agents '
                           'again with the experiment_id of the one the user means; ask only if it is unclear.'}
        known = '; '.join(f"{item['name']} = {item['experiment_id']}" for item in listed[:5])
        raise ValueError(f'No agent owns project {experiment_id}. '
                         + (f'Your newest projects (name = experiment_id): {known}.' if known else
                            'Copy the exact project ID from a workflow or workspace read.'))
    owner = capsules[row['capsule_id']]
    # The agent that made the project placed this team, and the rows hold names and kinds, no content.
    made_it = row['created_by'] == principal_id
    if not made_it:
        fabric.require_capsule_permission(principal_id=principal_id, capsule_id=owner.capsule_id, permission='read_content')

    def under_owner(capsule):
        seen = set()
        while capsule is not None and capsule.capsule_id not in seen:
            seen.add(capsule.capsule_id)
            if capsule.capsule_id == owner.capsule_id:
                return True
            if capsule.capsule_kind == 'sub_orchestrator':
                return False
            capsule = capsules.get(capsule.parent_capsule_id)
        return False

    found = sorted((item for item in capsules.values() if item is not owner and under_owner(item)),
                   key=lambda item: (-item.created_at_ns, item.capsule_id))
    cleared = _cleared(row['release_json'])
    return {'experiment_id': experiment_id, 'owner': _agent_row(owner),
            'agents': [_agent_row(item) for item in found[:MAX_PROJECT_AGENTS] if made_it or fabric.capsule_permission_allowed(
                principal_id=principal_id, capsule_id=item.capsule_id, permission='read_content')],
            'more_agents': len(found) > MAX_PROJECT_AGENTS,
            **({'copy_cleared': cleared} if cleared else {}),
            'use': CLEARED_USE if cleared else
                   "Reuse a worker and reviewer listed here in a new workflow, or create a child with parent_capsule_id "
                   "set to the owner's capsule_id and capability_ids from the owner's list."}


def _owned_project_rows(fabric, *, principal_id):
    if fabric.workspace_experiments is None:
        raise WorkspaceExperimentConflict('Session workspace authority is unavailable')
    connection = fabric.workspace_experiments._connect()
    try:
        rows = connection.execute(
            'SELECT b.capsule_id, b.experiment_id, r.release_json FROM workspace_session_bindings b '
            'LEFT JOIN workspace_session_releases r ON r.capsule_id=b.capsule_id WHERE b.created_by=?',
            (principal_id,)).fetchall()
    finally:
        connection.close()
    capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    found = sorted(((capsules[row['capsule_id']], row['experiment_id'], _cleared(row['release_json']))
                    for row in rows if row['capsule_id'] in capsules),
                   key=lambda item: (-item[0].created_at_ns, item[0].capsule_id))
    return [{'experiment_id': project, 'owner_capsule_id': owner.capsule_id, 'name': owner.name,
             'status': owner.status, 'created_at_ns': str(owner.created_at_ns),
             **({'copy_cleared': cleared} if cleared else {})}
            for owner, project, cleared in found]


def own_projects(fabric, *, principal_id):
    """The projects this caller made, newest first. A new chat knows a project by name and needs its ID.

    It shows only rows the caller created and holds no file content, and it grants nothing.
    """
    found = _owned_project_rows(fabric, principal_id=principal_id)
    listed = found[:MAX_PROJECT_AGENTS]
    return {'projects': listed,
            'more_projects': len(found) > MAX_PROJECT_AGENTS,
            'use': 'Read project_agents with an experiment_id here for its team, and workflows for its recent work.'
                   + (' ' + CLEARED_USE if any('copy_cleared' in project for project in listed) else '')}


def _capsule_workspace_binding(fabric, capsule_id):
    from .conversation_branches import branch_metadata

    capsules = {row.capsule_id: row for row in fabric.agent_graph.snapshot().capsules}
    seen = set()
    while capsule_id is not None:
        if capsule_id in seen or len(seen) >= 32 or capsule_id not in capsules:
            raise WorkspaceExperimentConflict('Session workspace lineage is unavailable')
        seen.add(capsule_id)
        metadata = branch_metadata(fabric, capsule_id)
        if metadata is not None and metadata.get('mode') in {'fork_experiment', 'new_project'}:
            if fabric.workspace_experiments is None:
                raise WorkspaceExperimentConflict('Session workspace authority is unavailable')
            binding = metadata.get('workspace')
            if not isinstance(binding, Mapping):
                raise WorkspaceExperimentConflict('Session workspace binding is unavailable')
            binding = dict(binding)
            return binding
        # A separate coordinator starts a separate file view. Conversation
        # forks copy historical text only; they do not inherit parent files.
        # Workers/reviewers within an explicitly bound project retain that
        # project view; existing task/file grants still govern every write.
        if capsules[capsule_id].capsule_kind == 'sub_orchestrator':
            return None
        capsule_id = capsules[capsule_id].parent_capsule_id
    return None


def reads_product_source(capsule):
    """Main Rocko, or an unbound child that self-builds: it reads the product source to propose exact patches,
    and writes only through self-build's own isolated candidate copy (Source137)."""
    return capsule.parent_capsule_id is None or any(
        value.startswith('self_build.') for value in capsule.capability_ids)


def _capsule_workspace(fabric, capsule_id):
    binding = _capsule_workspace_binding(fabric, capsule_id)
    if binding is None:
        capsule = fabric._retained_capsule(capsule_id)
        if reads_product_source(capsule):
            return fabric.source_root, None
        from .session_isolation import private_workspace
        return private_workspace(fabric, capsule_id), None
    return bound_workspace_root(fabric.workspace_experiments, binding), binding


def capsule_workspace_reference(fabric, capsule_id):
    """Immutable copy identity for chat replay; not file availability or access."""
    binding = _capsule_workspace_binding(fabric, capsule_id)
    return None if binding is None else {'experiment_id': binding['experiment_id']}


def capsule_workspace_root(fabric, capsule_id):
    return _capsule_workspace(fabric, capsule_id)[0]


def capsule_workspace_context(fabric, capsule_id):
    """Only the exact inherited copy ID, never paths or additional permission."""
    _, binding = _capsule_workspace(fabric, capsule_id)
    return None if binding is None else {'experiment_id': binding['experiment_id']}
