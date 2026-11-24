"""Blank projects reuse owned-copy publication without reading the app source."""
import pytest

from agent_rocko.workspace_experiments import WorkspaceExperimentCancellationError
from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint
from .test_workspace_experiments import _authority


def test_blank_project_is_empty_replayable_and_independent_without_source_scan(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    secret = authority.workspace_root / 'private-source.txt'
    secret.write_text('never copy this into a fresh project', encoding='utf-8')
    monkeypatch.setattr(authority, '_scan', lambda *args, **kwargs: pytest.fail('Empty project scanned source'))
    checkpoint = authority.create_empty_checkpoint(created_by='user')
    assert checkpoint['files'] == checkpoint['selected_paths'] == []
    assert checkpoint['file_count'] == checkpoint['total_bytes'] == 0
    assert checkpoint['content_restorable'] is True
    assert authority.create_empty_checkpoint(created_by='user')['snapshot_id'] == checkpoint['snapshot_id']
    for name in ('project-a', 'project-b'):
        receipt = materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id=name, created_by='user')
        assert receipt['created'] and receipt['file_count'] == 0 and not receipt['source_modified']
        assert list(experiment_root(authority, name).iterdir()) == []
    new_file = experiment_root(authority, 'project-a') / 'index.html'
    new_file.write_text('<p>new work</p>', encoding='utf-8')
    assert not materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='project-a', created_by='user')['created']
    assert new_file.read_text() == '<p>new work</p>'
    assert list(experiment_root(authority, 'project-b').iterdir()) == []
    assert secret.read_text() == 'never copy this into a fresh project'


def test_blank_project_cancellation_and_existing_checkpoint_selection_stay_strict(tmp_path):
    authority = _authority(tmp_path)
    with pytest.raises(WorkspaceExperimentCancellationError):
        authority.create_empty_checkpoint(created_by='user', cancel_check=lambda: True)
    with pytest.raises(ValueError, match='selected_paths'):
        authority.capture_checkpoint([], created_by='user')


def test_empty_manifest_cannot_smuggle_a_source_selection(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    checkpoint = authority.create_empty_checkpoint(created_by='user')
    monkeypatch.setattr(authority, 'get_snapshot', lambda identity: {**checkpoint, 'selected_paths': ['private-source.txt']})
    with pytest.raises(ValueError, match='empty project baseline'):
        materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='rejected', created_by='user')
