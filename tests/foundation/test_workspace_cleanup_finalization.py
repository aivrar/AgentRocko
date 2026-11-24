"""Recover the precise final cleanup tail without accepting receipt-less paths."""
from pathlib import Path
import os
import shutil

import pytest

from agent_rocko.workspace_experiments import (
    WorkspaceExperimentAuthority, WorkspaceExperimentConflict, WorkspaceExperimentIntegrityError,
)
from agent_rocko.workspace_materialization import (
    experiment_cleanup_review, experiment_root, list_experiments, materialize_checkpoint,
    read_experiment, remove_experiment,
)
from .test_workspace_history_cleanup import setup, run, released, review, remove, rows, second_copy


def reopened(env):
    return WorkspaceExperimentAuthority(env.authority.database_path,
        workspace_root=env.authority.workspace_root, artifact_store=env.authority.artifact_store)


@pytest.mark.parametrize('pending', [False, True])
def test_failed_final_directory_removal_is_reviewable_after_restart(tmp_path, monkeypatch, pending):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    root = experiment_root(env.authority, 'project-copy').parent
    released(env)
    checkpoint = read_experiment(env.authority, 'project-copy')['checkpoint_id']
    if pending:
        target = root.with_name(root.name + '.pending')
        shutil.copytree(root, target)
    else:
        target = root
    before_rows = rows(env)
    checked = review(env, pending=pending)
    real_rmdir = Path.rmdir
    def fail_final(path):
        if path == target:
            raise OSError('injected final directory removal failure')
        return real_rmdir(path)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'rmdir', fail_final)
        assert remove(env, checked).status == 500
    authority = reopened(env)
    fresh = experiment_cleanup_review(authority, 'project-copy', pending=pending, native_runner=env.native)
    assert fresh['file_count'] == 1 and fresh['test_run_count'] == 0
    assert fresh['review_sha256'] != checked['review_sha256']
    assert target.is_dir() and not list(target.iterdir())
    listing = list_experiments(authority)
    key = 'pending_experiments' if pending else 'experiments'
    assert [r['experiment_id'] for r in listing[key]] == ['project-copy']
    with pytest.raises(WorkspaceExperimentConflict, match='pending'):
        materialize_checkpoint(authority, checkpoint, experiment_id='project-copy', created_by='user')
    with pytest.raises(WorkspaceExperimentConflict, match='changed'):
        remove_experiment(authority, 'project-copy', pending=pending, native_runner=env.native,
                          review_sha256=checked['review_sha256'])
    result = remove_experiment(authority, 'project-copy', pending=pending, native_runner=env.native,
                               review_sha256=fresh['review_sha256'])
    assert result['removed'] and not target.exists()
    assert not any(p.name.endswith('.cleanup-receipt') for p in root.parent.iterdir())
    assert rows(env) == (before_rows if pending else {})
    assert authority.get_snapshot(checkpoint)['snapshot_id'] == checkpoint
    if pending:
        assert root.is_dir() and (env.native.log_root / '1.log').is_file()


def test_marker_only_recovery_preserves_other_copy_and_refuses_id_reuse(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    second_copy(env)
    assert run(env.services, env.context, ident='other', experiment_id='other-copy').ok
    before = rows(env)['other']
    other_log = (env.native.log_root / '2.log').read_bytes()
    root = experiment_root(env.authority, 'project-copy').parent
    checkpoint = read_experiment(env.authority, 'project-copy')['checkpoint_id']
    released(env)
    checked = review(env)
    real_unlink = Path.unlink
    def fail_marker(path, *args, **kwargs):
        if path.name.endswith('.cleanup-receipt'):
            raise OSError('injected final marker unlink failure')
        return real_unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', fail_marker)
        assert remove(env, checked).status == 500
    assert not root.exists()
    authority = reopened(env)
    assert 'project-copy' in [r['experiment_id'] for r in list_experiments(authority)['experiments']]
    with pytest.raises(WorkspaceExperimentConflict, match='pending'):
        materialize_checkpoint(authority, checkpoint, experiment_id='project-copy', created_by='user')
    fresh = experiment_cleanup_review(authority, 'project-copy', native_runner=env.native)
    assert fresh['file_count'] == 1 and fresh['test_run_count'] == 0
    marker = root.with_name('.' + root.name + '.cleanup-receipt')
    metadata = marker.stat()
    os.utime(marker, ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1_000_000_000))
    with pytest.raises(WorkspaceExperimentConflict, match='changed'):
        remove_experiment(authority, 'project-copy', native_runner=env.native,
                          review_sha256=fresh['review_sha256'])
    fresh = experiment_cleanup_review(authority, 'project-copy', native_runner=env.native)
    assert remove_experiment(authority, 'project-copy', native_runner=env.native,
                             review_sha256=fresh['review_sha256'])['removed']
    assert rows(env) == {'other': before}
    assert (env.native.log_root / '2.log').read_bytes() == other_log
    assert [r['experiment_id'] for r in list_experiments(authority)['experiments']] == ['other-copy']


@pytest.mark.parametrize('renamed', [False, True])
def test_receipt_promotion_failure_keeps_exact_recoverable_ownership(tmp_path, monkeypatch, renamed):
    env = setup(tmp_path, monkeypatch)
    root = experiment_root(env.authority, 'project-copy').parent
    released(env)
    checked = review(env)
    real_rename = Path.rename
    def fail_rename(path, destination):
        if path == root / 'receipt.json':
            if renamed:
                real_rename(path, destination)
            raise OSError('injected receipt promotion failure')
        return real_rename(path, destination)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'rename', fail_rename)
        assert remove(env, checked).status == 500
    authority = reopened(env)
    fresh = experiment_cleanup_review(authority, 'project-copy', native_runner=env.native)
    assert remove_experiment(authority, 'project-copy', native_runner=env.native,
                             review_sha256=fresh['review_sha256'])['removed']
    assert not root.exists() and not list(root.parent.iterdir())


@pytest.mark.parametrize('committed', [False, True])
def test_commit_failure_preserves_receipt_and_recovers_with_fresh_review(tmp_path, monkeypatch, committed):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    root = experiment_root(env.authority, 'project-copy').parent
    released(env)
    checked = review(env)
    connect = env.authority._connect
    class Connection:
        def __init__(self):
            self.db = connect()
        def __getattr__(self, name):
            return getattr(self.db, name)
        def execute(self, sql, *args):
            if sql == 'COMMIT':
                if committed:
                    self.db.execute(sql, *args)
                raise OSError('injected commit response failure')
            return self.db.execute(sql, *args)
    with monkeypatch.context() as patch:
        patch.setattr(env.authority, '_connect', Connection)
        assert remove(env, checked).status == 500
    assert (root / 'receipt.json').is_file()
    assert len(rows(env)) == (0 if committed else 1)
    authority = reopened(env)
    fresh = experiment_cleanup_review(authority, 'project-copy', native_runner=env.native)
    assert fresh['test_run_count'] == (0 if committed else 1) and fresh['test_log_bytes'] == 0
    assert remove_experiment(authority, 'project-copy', native_runner=env.native,
                             review_sha256=fresh['review_sha256'])['removed']
    assert not root.exists() and not rows(env)


@pytest.mark.parametrize('damage', ['wrong_receipt', 'foreign_entry', 'no_receipt'])
def test_finalization_rejects_unowned_or_changed_remainders(tmp_path, monkeypatch, damage):
    env = setup(tmp_path, monkeypatch)
    root = experiment_root(env.authority, 'project-copy').parent
    second_copy(env)
    foreign = experiment_root(env.authority, 'other-copy').parent
    released(env)
    marker = root.with_name('.' + root.name + '.cleanup-receipt')
    shutil.rmtree(root / 'files')
    if damage == 'no_receipt':
        (root / 'receipt.json').unlink()
    else:
        (root / 'receipt.json').rename(marker)
        if damage == 'wrong_receipt':
            marker.write_bytes((foreign / 'receipt.json').read_bytes())
        else:
            (root / 'foreign.txt').write_text('preserve')
    with pytest.raises((FileNotFoundError, ValueError, WorkspaceExperimentConflict, WorkspaceExperimentIntegrityError)):
        experiment_cleanup_review(reopened(env), 'project-copy', native_runner=env.native)
    assert root.is_dir() and foreign.is_dir()
    if damage == 'foreign_entry':
        assert (root / 'foreign.txt').read_text() == 'preserve'
