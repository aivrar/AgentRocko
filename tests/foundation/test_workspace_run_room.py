"""A full run history makes room for itself, and only ever gives up an old passing run of the same copy."""
from dataclasses import replace
import json

from agent_rocko import workspace_commands as commands
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from .test_workspace_history_cleanup import rows, run, second_copy, setup


def fill(env, count, *, state='completed', returncode=0, source='older-source', experiment='project-copy',
         origin=None, log=None, label='saved'):
    template = rows(env)['run']
    with env.authority._connect() as db:
        for number in range(count):
            ident = f'{label}-{number}'
            request = {**json.loads(template['request_json']), 'run_id': ident}
            if origin is not None:
                request['host_test_origin'] = origin
            result = {**json.loads(template['result_json']), 'run_id': ident, 'state': state,
                      'returncode': returncode, 'source_sha256': source}
            db.execute('INSERT INTO workspace_command_runs VALUES(?,?,?,?,?)',
                       (ident, experiment, json.dumps(request).encode(), json.dumps(result).encode(), log))


def test_the_oldest_old_passing_run_and_its_log_make_room(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    log = env.native.log_root / 'old.log'
    log.write_bytes(b'old output')
    fill(env, 1, log='old.log', label='oldest')
    fill(env, 1, label='next')
    fill(env, commands.MAX_RETAINED_RUNS - 3, state='failed', returncode=1, label='failed')
    fresh = run(env.services, env.context, ident='fresh')
    assert fresh.ok and fresh.result['replaced_old_run'] == 'oldest-0'
    kept = rows(env)
    assert len(kept) == commands.MAX_RETAINED_RUNS
    assert 'oldest-0' not in kept and 'next-0' in kept and 'run' in kept and 'fresh' in kept
    assert all(f'failed-{n}' in kept for n in range(commands.MAX_RETAINED_RUNS - 3))
    assert not log.exists()


def test_failed_runs_stay_and_the_refusal_is_unchanged(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    fill(env, commands.MAX_RETAINED_RUNS - 1, state='failed', returncode=1)
    before = rows(env)
    refused = run(env.services, env.context, ident='fresh')
    assert refused.status == 409 and 'history is full' in refused.error_message
    assert rows(env) == before and len(env.native.calls) == 1


def test_a_passing_run_on_the_current_source_stays(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    current = json.loads(rows(env)['run']['result_json'])['source_sha256']
    fill(env, commands.MAX_RETAINED_RUNS - 1, source=current)
    before = rows(env)
    assert run(env.services, env.context, ident='fresh').status == 409
    assert rows(env) == before


def test_a_workflow_test_run_stays(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    fill(env, commands.MAX_RETAINED_RUNS - 1, origin={'operation_id': 'plan', 'workload_id': 'tests'})
    before = rows(env)
    assert run(env.services, env.context, ident='fresh').status == 409
    assert rows(env) == before


def test_a_full_copy_does_not_stop_another(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    second_copy(env)
    fill(env, commands.MAX_RETAINED_RUNS, experiment='other-copy')
    before = rows(env)
    fresh = run(env.services, env.context, ident='fresh')
    assert fresh.ok and 'replaced_old_run' not in fresh.result
    kept = rows(env)
    assert all(kept[key] == row for key, row in before.items())


def test_another_copys_old_run_is_never_taken(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    second_copy(env)
    fill(env, 1, experiment='other-copy', label='other')  # First, so a scan of any copy would reach it.
    fill(env, commands.MAX_RETAINED_RUNS - 1, state='failed', returncode=1, label='failed')
    before = rows(env)
    assert run(env.services, env.context, ident='fresh').status == 409
    assert rows(env) == before


def test_a_refused_admission_puts_the_run_and_its_log_back(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    assert run(env.services, env.context).ok
    log = env.native.log_root / 'old.log'
    log.write_bytes(b'old output')
    fill(env, 1, log='old.log', label='oldest')
    fill(env, commands.MAX_RETAINED_RUNS - 2, state='failed', returncode=1, label='failed')
    before = rows(env)

    def refuse():
        raise WorkspaceExperimentConflict('task attempt limit reached')

    context = replace(env.context, operation_id='fixture-operation', mediated_workload_id='fixture-workload',
                      mediated_lease_id='fixture-lease', mediated_fencing_token=1, admit_workspace_run=refuse)
    refused = run(env.services, context, ident='fresh')
    assert refused.status == 409 and 'attempt limit' in refused.error_message
    assert rows(env) == before and log.exists()
