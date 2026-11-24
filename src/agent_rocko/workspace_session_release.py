"""Reviewed release of terminal session ownership, preserving a retry tombstone."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json

from .harness_event_store import HarnessExecutionLeaseUnavailable, session_stream_id
from .workspace_experiments import WorkspaceExperimentConflict, _canonical_bytes, _identifier


def _descendants(fabric, owner):
    capsules = {c.capsule_id: c for c in fabric.agent_graph.snapshot().capsules}
    selected = {owner}
    for _ in range(32):
        expanded = selected | {c.capsule_id for c in capsules.values() if c.parent_capsule_id in selected}
        if expanded == selected:
            return [capsules[key] for key in sorted(selected) if key in capsules]
        selected = expanded
    raise WorkspaceExperimentConflict('Workspace session lineage exceeds its bound')


def release_session_workspace(authority, fabric, experiment_id, *, principal_id,
                              review_sha256=None, cancel_check=None):
    """Omit review_sha256 to inspect. Apply rechecks under the same OS leases.

    A reservation without a graph capsule is an interrupted publication. The
    creator's stream lease serializes release against exact creation recovery.
    Released reservations remain durable and can never be rebound.
    """
    if fabric is None or fabric.workspace_experiments is not authority or fabric.resource_broker is None:
        raise WorkspaceExperimentConflict('Session release requires the composed workspace and resource owners')
    experiment_id = _identifier(experiment_id, 'experiment_id')
    actor = 'user' if principal_id.startswith('first-party-ui:') else _identifier(principal_id, 'principal_id')
    if review_sha256 is not None and (not isinstance(review_sha256, str) or len(review_sha256) != 64):
        raise ValueError('Exact session release review is required')
    connection = authority._connect()
    try:
        row = connection.execute('SELECT * FROM workspace_session_bindings WHERE experiment_id=?',
                                 (experiment_id,)).fetchone()
        if row is None:
            raise WorkspaceExperimentConflict('Experiment is not retained by a conversation')
        binding = dict(row)
        owner = binding['capsule_id']
        capsules = _descendants(fabric, owner)
        if capsules:
            fabric.require_capsule_permission(principal_id=principal_id, capsule_id=owner,
                                              permission='read_content')
        elif actor != binding['created_by'] and not principal_id.startswith('first-party-ui:'):
            raise PermissionError('Only the creator or desktop operator can release interrupted creation')
        with ExitStack() as leases:
            leases.enter_context(fabric.event_store.acquire_execution_lease(
                'workspace-experiment:' + hashlib.sha256(experiment_id.encode()).hexdigest()))
            for ident in sorted({owner, *(c.capsule_id for c in capsules)}):
                leases.enter_context(fabric.event_store.acquire_execution_lease(
                    session_stream_id(fabric._capsule_session(ident))))
            connection.execute('BEGIN IMMEDIATE')
            current = connection.execute('SELECT * FROM workspace_session_bindings WHERE capsule_id=?',
                                         (owner,)).fetchone()
            if current is None or dict(current) != binding:
                raise WorkspaceExperimentConflict('Workspace ownership changed; inspect again')
            previous = connection.execute('SELECT * FROM workspace_session_releases WHERE capsule_id=?',
                                          (owner,)).fetchone()
            if previous is not None:
                if review_sha256 is not None and previous['review_sha256'] != review_sha256:
                    raise WorkspaceExperimentConflict('Workspace was released with a different review')
                result = json.loads(previous['release_json'])
                return {**result, 'replayed': True}
            observed = _descendants(fabric, owner)
            if [(c.capsule_id, c.revision) for c in observed] != [(c.capsule_id, c.revision) for c in capsules]:
                raise WorkspaceExperimentConflict('Conversation tree changed; inspect again')
            if any(c.status != 'archived' for c in observed):
                raise WorkspaceExperimentConflict('Archive this conversation and all descendants before releasing its workspace')
            owned = {owner, *(c.capsule_id for c in observed)}
            if any(v.receipt.request.owner_instance_id in owned for v in fabric.resource_broker.active_leases()):
                raise WorkspaceExperimentConflict('Conversation still owns active resource leases')
            material = {'binding': binding, 'capsules': [[c.capsule_id, c.revision] for c in observed]}
            digest = hashlib.sha256(_canonical_bytes(material)).hexdigest()
            result = {'schema_version': 1, 'experiment_id': experiment_id, 'capsule_id': owner,
                      'review_sha256': digest, 'conversation_count': len(observed),
                      'interrupted_creation': not bool(observed), 'files_preserved': True,
                      'checkpoint_preserved': True, 'released': False, 'mutates': False}
            if review_sha256 is None:
                return result
            if digest != review_sha256:
                raise WorkspaceExperimentConflict('Session release review changed; inspect again')
            if cancel_check is not None and cancel_check():
                from .workspace_experiments import WorkspaceExperimentCancellationError
                raise WorkspaceExperimentCancellationError('Workspace release cancelled')
            result.update(released=True, mutates=True, released_by=actor)
            connection.execute('INSERT INTO workspace_session_releases VALUES(?,?,?)',
                               (owner, digest, _canonical_bytes(result)))
            connection.execute('COMMIT')
            return {**result, 'replayed': False}
    except HarnessExecutionLeaseUnavailable as exc:
        raise WorkspaceExperimentConflict('Conversation execution or creation is still active') from exc
    finally:
        if connection.in_transaction:
            connection.execute('ROLLBACK')
        connection.close()
