"""Reviewed copy removal reclaims only its retained test records and logs."""
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from agent_rocko import workspace_commands as commands
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.workspace_experiment_application_services import build_workspace_experiment_application_service_bindings
from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint, read_experiment
from .test_conversation_branches import invoke
from .test_workspace_commands import NativeFixture, run
from .test_workspace_session_release import _fork_fixture, archive, release


def setup(tmp_path, monkeypatch):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    native = NativeFixture(tmp_path)
    monkeypatch.setattr(commands, 'sandbox_available', lambda runner: True)
    services = build_application_service_registry(build_workspace_experiment_application_service_bindings(
        fabric.workspace_experiments, fabric=fabric, native_runner=native))
    # The actual workspace services require their own capability scopes.
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    caller = ApplicationServiceContext('cleanup-test', ApplicationPrincipal.internal(
        'user', ('workspaces:read', 'workspaces:manage')))
    return SimpleNamespace(fabric=fabric, registry=registry, agent_context=context, payload=payload,
                           services=services, context=caller, native=native, authority=fabric.workspace_experiments)


def rows(env):
    with env.authority._connect() as db:
        return {r['run_id']: dict(r) for r in db.execute('SELECT * FROM workspace_command_runs')}


def released(env):
    archive(env.fabric, 'branch')
    review = release(env.fabric)
    return release(env.fabric, review_sha256=review['review_sha256'])


def review(env, *, pending=False):
    result = env.services.invoke('workspaces.read', env.context, {
        'action': 'experiment_cleanup_review', 'experiment_id': 'project-copy', 'pending': pending})
    assert result.ok, result
    return result.result


def remove(env, checked):
    return env.services.invoke('workspaces.manage', env.context, {
        'action': 'experiment_remove', 'experiment_id': 'project-copy', 'pending': checked['pending'],
        'review_sha256': checked['review_sha256']})


def second_copy(env):
    checkpoint = read_experiment(env.authority, 'project-copy')['checkpoint_id']
    materialize_checkpoint(env.authority, checkpoint, experiment_id='other-copy', created_by='user')
    payload = {**env.payload, 'capsule_id': 'other-branch', 'command_id': 'other-create',
               'conversation': {**env.payload['conversation'], 'experiment_id': 'other-copy'}}
    invoke(env.registry, env.agent_context, payload)


def test_reviewed_copy_cleanup_removes_only_its_own_runs_and_preserves_other_copy(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    second_copy(env)
    assert run(env.services, env.context, ident='other', experiment_id='other-copy').ok
    original = rows(env)['run']
    with env.authority._connect() as db:
        for number in range(commands.MAX_RETAINED_RUNS - 2):
            ident = f'saved-{number}'
            request = {**json.loads(original['request_json']), 'run_id': ident}
            result = {**json.loads(original['result_json']), 'run_id': ident}
            db.execute('INSERT INTO workspace_command_runs VALUES(?,?,?,?,NULL)',
                       (ident, 'project-copy', json.dumps(request).encode(), json.dumps(result).encode()))
    before = rows(env)
    assert len(before) == 128
    assert len(env.native.calls) == 2
    # A live owner's copy remains protected, however long its history.
    protected = env.services.invoke('workspaces.read', env.context, {
        'action': 'experiment_cleanup_review', 'experiment_id': 'project-copy', 'pending': False})
    assert protected.status == 409 and 'retained' in protected.error_message
    released(env)
    own_log, other_log = env.native.log_root / '1.log', env.native.log_root / '2.log'
    other_bytes = other_log.read_bytes()
    checked = review(env)
    own_log_bytes = own_log.stat().st_size
    result = remove(env, checked)
    assert result.ok, result
    assert rows(env) == {'other': before['other']}
    assert result.result['removed_test_runs'] == checked['test_run_count'] == 127
    assert checked['test_log_bytes'] == own_log_bytes
    assert result.result['freed_bytes'] == checked['reclaimable_bytes']
    assert not own_log.exists() and other_log.read_bytes() == other_bytes
    assert experiment_root(env.authority, 'other-copy').is_dir()
    assert run(env.services, env.context, ident='new-other', experiment_id='other-copy').ok
    assert len(env.native.calls) == 3 and len(rows(env)) == 2


@pytest.mark.parametrize('change', ['record', 'log'])
def test_changed_run_or_log_requires_a_new_cleanup_review(tmp_path, monkeypatch, change):
    env = setup(tmp_path, monkeypatch)
    saved = run(env.services, env.context).result
    root = experiment_root(env.authority, 'project-copy')
    released(env)
    checked = review(env)
    if change == 'record':
        commands.remove_command(env.authority, env.fabric, env.native, 'project-copy', 'run',
                                principal_id='user', record_sha256=saved['record_sha256'])
    else:
        with (env.native.log_root / '1.log').open('ab') as stream:
            stream.write(b'changed')
    result = remove(env, checked)
    assert result.status == 409 and 'changed' in result.error_message
    assert (root / 'pyproject.toml').is_file()
    assert remove(env, review(env)).ok


def test_partial_log_cleanup_keeps_receipt_and_can_be_reviewed_after_reopen(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context, ident='a').ok
    assert run(env.services, env.context, ident='b').ok
    root = experiment_root(env.authority, 'project-copy').parent
    released(env)
    checked = review(env)
    saved = rows(env)
    unlink = Path.unlink
    def interrupted(path, *args, **kwargs):
        if path == env.native.log_root / '2.log':
            raise OSError('simulated interrupted log cleanup')
        return unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', interrupted)
        assert remove(env, checked).status == 500
    assert (root / 'receipt.json').is_file() and rows(env) == saved
    assert not (env.native.log_root / '1.log').exists()
    # Reopen the durable authority; no in-memory cleanup progress is required.
    from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority
    from agent_rocko.workspace_materialization import experiment_cleanup_review, remove_experiment
    reopened = WorkspaceExperimentAuthority(env.authority.database_path,
        workspace_root=env.authority.workspace_root, artifact_store=env.authority.artifact_store)
    remaining = experiment_cleanup_review(reopened, 'project-copy', native_runner=env.native)
    assert remaining['test_run_count'] == 2 and remaining['reclaimable_bytes'] < checked['reclaimable_bytes']
    remove_experiment(reopened, 'project-copy', native_runner=env.native, review_sha256=remaining['review_sha256'])
    assert not root.exists() and not rows(env) and not list(env.native.log_root.iterdir())


@pytest.mark.parametrize('bad_log', ['../outside.log', 'directory.log', 'shared.log'])
def test_cleanup_refuses_unowned_or_nonregular_logs_without_touching_copy(tmp_path, monkeypatch, bad_log):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    root = experiment_root(env.authority, 'project-copy')
    released(env)
    outside = tmp_path / 'outside.log'
    outside.write_bytes(b'preserve me')
    (env.native.log_root / 'directory.log').mkdir()
    (env.native.log_root / 'shared.log').write_bytes(b'other evidence')
    with env.authority._connect() as db:
        db.execute('UPDATE workspace_command_runs SET log_name=? WHERE run_id=?', (bad_log, 'run'))
        if bad_log == 'shared.log':
            original = db.execute('SELECT * FROM workspace_command_runs WHERE run_id=?', ('run',)).fetchone()
            db.execute('INSERT INTO workspace_command_runs VALUES(?,?,?,?,?)',
                       ('foreign', 'another-copy', original['request_json'], original['result_json'], bad_log))
    saved = rows(env)
    result = env.services.invoke('workspaces.read', env.context, {
        'action': 'experiment_cleanup_review', 'experiment_id': 'project-copy', 'pending': False})
    assert not result.ok
    assert rows(env) == saved and (root / 'pyproject.toml').is_file()
    assert outside.read_bytes() == b'preserve me'
    assert (env.native.log_root / 'shared.log').read_bytes() == b'other evidence'


def test_pending_directory_cleanup_does_not_reclaim_final_copy_evidence(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    root = experiment_root(env.authority, 'project-copy').parent
    released(env)
    pending = root.with_name(root.name + '.pending')
    shutil.copytree(root, pending)
    saved = rows(env)
    checked = review(env, pending=True)
    assert checked['test_run_count'] == checked['test_log_bytes'] == 0
    assert remove(env, checked).ok
    assert not pending.exists() and root.is_dir() and rows(env) == saved
    assert (env.native.log_root / '1.log').is_file()
