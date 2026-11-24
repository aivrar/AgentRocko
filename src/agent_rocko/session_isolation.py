"""Small private file views; model services and host authorities stay shared.

These directories are a mediated-tool boundary, not an OS sandbox. Executed
project code must still go through the existing offline bubblewrap runner.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import stat

from .workspace_experiments import WorkspaceExperimentConflict, _is_link_or_reparse


def private_workspace(fabric, capsule_id):
    # The graph, not model-provided paths, owns the identity and storage location.
    fabric._retained_capsule(capsule_id)
    token = hashlib.sha256(capsule_id.encode('utf-8')).hexdigest()
    root = Path(fabric.state_root)
    for name in ('harness', 'private-workspaces', token):
        metadata = root.lstat()
        if _is_link_or_reparse(metadata) or not stat.S_ISDIR(metadata.st_mode):
            raise WorkspaceExperimentConflict('Private workspace storage is not a real directory')
        root = root / name
        root.mkdir(mode=0o700, exist_ok=True)
    metadata = root.lstat()
    if _is_link_or_reparse(metadata) or not stat.S_ISDIR(metadata.st_mode):
        raise WorkspaceExperimentConflict('Private workspace storage is not a real directory')
    return root


def isolation_status(fabric, capsule_id):
    """No filesystem creation, probes, model loading or permissions added."""
    from .workspace_session_bindings import _capsule_workspace_binding, reads_product_source
    capsule = fabric._retained_capsule(capsule_id)
    binding = _capsule_workspace_binding(fabric, capsule_id)
    return {
        'schema_version': 1,
        'session_state': 'private',
        'workspace': ('managed_project' if binding is not None else
                      'application_source' if reads_product_source(capsule) else 'private'),
        'workspace_owner': binding['capsule_id'] if binding is not None else capsule_id,
        'experiment_id': binding['experiment_id'] if binding is not None else None,
        'model_services': 'shared_admitted_pool',
        'concurrent_work': (
            'Use create_workflow and run_workflow for background work and automatic resource waits. '
            'Foreground chats can be serialized by their reserved capacity; do not poll or repeatedly '
            'resume legacy operations to obtain background concurrency.'),
        'project_collaboration': (
            'Give independent coding coordinators their own fork_experiment or new_project. '
            'Workers and reviewers may share their explicitly assigned project. '
            'Hand off exact artifacts and reviewed changes; parent files are not inherited by a fresh coordinator.'),
        'account_access': 'exact_principal_grants',
        'messages': 'sender_bound_explicit_recipient_grants',
        'message_content': 'evidence_only_never_permission_or_host_control',
        'execution': 'offline_commands_require_linux_sandbox',
        'full_process_sandbox': False,
        'cli_native_tools': 'provider_managed_not_a_full_ar_os_sandbox',
    }
