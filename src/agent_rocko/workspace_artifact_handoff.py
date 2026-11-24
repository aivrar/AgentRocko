"""Immutable publication from an exact owned workspace copy, without promotion."""

from contextlib import contextmanager
from pathlib import Path

from .workspace_commands import _binding, _execution
from .workspace_experiments import WorkspaceExperimentAuthority, WorkspaceExperimentConflict, _identifier
from .workspace_materialization import _root, _token
from .workspace_session_bindings import bound_workspace_root


@contextmanager
def owned_copy_workspace(authority, fabric, experiment_id, *, principal_id):
    """Hold the normal copy owner while reviewing or capturing current bytes."""
    experiment_id = _identifier(experiment_id, "experiment_id")
    # Check composition/permission before entering the execution owner. Recheck
    # the binding under that owner, excluding edits, tests and copy release.
    try:
        _binding(authority, fabric, experiment_id, principal_id)
        with _execution(fabric, experiment_id):
            binding = _binding(authority, fabric, experiment_id, principal_id)
            root = bound_workspace_root(authority, binding)
            yield WorkspaceExperimentAuthority(
                authority.database_path,
                workspace_root=root,
                artifact_store=authority.artifact_store,
            )
    except FileNotFoundError as exc:
        # Only the exact missing copy directory is an availability conflict;
        # missing state or artifact files keep their existing storage errors.
        if exc.filename is None:
            raise
        copy_root = _root(authority) / _token(experiment_id) / "files"
        if Path(exc.filename) != copy_root:
            raise
        raise WorkspaceExperimentConflict("Workspace copy files are unavailable") from exc
