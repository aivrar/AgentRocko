"""Capacity, grant accounting and execution concurrency cross real service boundaries."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from threading import Barrier

from agent_rocko import workspace_commands as commands
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.conversation_branches import create_conversation
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.task_workspace_authorization import TaskWorkspaceAuthorization
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority, WorkspaceExperimentConflict
from agent_rocko.workspace_materialization import materialize_checkpoint
from .test_orchestration_workflow_runtime import _clear
from .test_orchestrator_fabric import _ToolExecutor
from .test_task_workspace_authorization import COMMAND, USER, setup_task, run
from .test_workspace_commands import NativeFixture


def saved_rows(authority):
    connection = authority._connect()
    try:
        return {row['run_id']: dict(row) for row in connection.execute('SELECT * FROM workspace_command_runs')}
    finally:
        connection.close()


def run_attempts(env):
    return [r for r in env.auth._records(env.owner, 'task')
            if r.event_type == 'task.workspace.effect_reserved' and r.payload['effect'] == 'run']


def fill_history(authority):
    connection = authority._connect()
    try:
        for n in range(commands.MAX_RETAINED_RUNS):
            ident = 'retained-' + str(n)
            request = {'experiment_id': 'copy', 'run_id': ident, **COMMAND, 'actor': 'user'}
            # Failed runs stay, so a full history still reaches the explicit cleanup path.
            result = {'schema_version': 1, 'experiment_id': 'copy', 'run_id': ident,
                      'state': 'failed', 'returncode': 1}
            connection.execute('INSERT INTO workspace_command_runs VALUES(?,?,?,?,NULL)',
                               (ident, 'copy', json.dumps(request).encode(), json.dumps(result).encode()))
    finally:
        connection.close()


def test_full_history_preserves_attempt_and_evidence_then_explicit_cleanup_allows_retry(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    authority = env.fabric.workspace_experiments
    fill_history(authority)
    retained = saved_rows(authority)
    original = env.worker.execute
    failures = []

    def recover(request, **kwargs):
        step = len(env.worker.requests)
        if step not in (3, 4):
            return original(request, **kwargs)
        result = [json.loads(m.content) for m in request.messages if m.role == 'tool'][-1]
        if step == 3:
            assert result['status'] == 'failed' and 'history is full' in json.dumps(result)
            failures.append(result)
            assert not run_attempts(env) and not env.native.calls
            assert saved_rows(authority) == retained
            saved = commands.command_result(authority, env.fabric, 'copy', 'retained-0', principal_id='user')
            commands.remove_command(authority, env.fabric, env.native, 'copy', 'retained-0',
                                    principal_id='user', record_sha256=saved['record_sha256'])
            env.worker.responses.append(('', (ModelToolCall('retry-after-user-cleanup',
                'application_workspaces_run_tests', {'experiment_id': 'copy', 'run_id': 'tests', **COMMAND}),)))
        else:
            assert result['status'] == 'succeeded' and result['result']['result']['returncode'] == 0
            env.worker.responses.append(('Edited pyproject.toml; saved test run: tests.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)

    monkeypatch.setattr(env.worker, 'execute', recover)
    outcome = run(env)
    assert outcome['status'] == 'accepted', outcome
    assert len(failures) == len(run_attempts(env)) == len(env.native.calls) == 1
    final = saved_rows(authority)
    assert len(final) == commands.MAX_RETAINED_RUNS
    assert {k: v for k, v in final.items() if k != 'tests'} == {
        k: v for k, v in retained.items() if k != 'retained-0'}
    assert run(env)['status'] == 'accepted' and len(env.native.calls) == 1
    _clear(env.broker)


def test_grant_revoked_at_run_admission_starts_nothing_and_spends_nothing(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    original = env.auth.admit_workspace_run

    def revoke(invocation, *, previous):
        env.auth.revoke(USER, capsule_id='owner', request_id='task')
        return original(invocation, previous=previous)

    monkeypatch.setattr(env.auth, 'admit_workspace_run', revoke)
    assert run(env)['status'] == 'blocked'
    assert not run_attempts(env) and not env.native.calls
    assert not saved_rows(env.fabric.workspace_experiments)
    _clear(env.broker)


def test_admitted_failed_test_still_spends_attempt_and_keeps_result(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    env.native.returncode = 3
    assert run(env)['status'] == 'blocked'
    assert len(env.native.calls) == len(run_attempts(env)) == 1
    saved = commands.command_result(env.fabric.workspace_experiments, env.fabric, 'copy', 'tests',
                                    principal_id='user')
    assert saved['state'] == 'failed' and saved['returncode'] == 3
    _clear(env.broker)


def test_deferred_run_approvals_still_share_one_durable_attempt_budget(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    original = env.auth.authorize
    checked = []

    def contend(invocation, *, previous=None):
        if invocation.tool_id.endswith('.run_tests') and previous is None and not checked:
            checked.append(True)
            candidates = [replace(invocation, invocation_id=invocation.invocation_id+'-'+str(n)) for n in range(2)]
            approvals = [original(candidate) for candidate in candidates]
            assert not run_attempts(env)

            def admit(n):
                try:
                    return env.auth.admit_workspace_run(candidates[n], previous=approvals[n])
                except MediatedToolPermissionDenied as error:
                    return error

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(admit, range(2)))
            winners = [i for i, value in enumerate(outcomes) if not isinstance(value, Exception)]
            assert len(winners) == 1
            winner = winners[0]
            assert 'attempt limit' in str(outcomes[1-winner])
            rebuilt = TaskWorkspaceAuthorization(env.runtime)
            assert rebuilt.admit_workspace_run(candidates[winner], previous=approvals[winner]) == approvals[winner]
            assert len(run_attempts(env)) == 1
        return original(invocation, previous=previous)

    monkeypatch.setattr(env.auth, 'authorize', contend)
    assert run(env)['status'] == 'blocked'
    assert checked and len(run_attempts(env)) == 1 and not env.native.calls
    assert not saved_rows(env.fabric.workspace_experiments)
    _clear(env.broker)


def test_each_copy_has_its_own_slots_and_copies_execute_concurrently(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    authority = env.fabric.workspace_experiments
    checkpoint = authority.capture_checkpoint(['pyproject.toml'], created_by='user')
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='other-copy', created_by='user')
    create_conversation(env.fabric, creation=dict(capsule_id='other-owner', parent_capsule_id='rocko',
        capsule_kind='sub_orchestrator', origin='delegated', name='Other copy', objective='Offline test',
        isolation_level='logical', project_ids=[], capability_ids=['workspaces.read', 'workspaces.manage'],
        can_create_children=False, max_descendant_depth=0, command_id='create-other',
        model_route_ref='model-route:worker', _initial_grantees=(('user', 'user'),)),
        conversation={'mode': 'fork_experiment', 'source_capsule_id': 'rocko', 'experiment_id': 'other-copy'},
        principal_id='user')
    other_root = tmp_path/'other-native'
    other_root.mkdir()
    other = NativeFixture(other_root)
    monkeypatch.setattr(commands, 'MAX_RETAINED_RUNS', 1)
    scanned, executing = Barrier(2), Barrier(2)
    scan = WorkspaceExperimentAuthority._scan

    def together(self, *args, **kwargs):
        value = scan(self, *args, **kwargs)
        scanned.wait(timeout=10)
        return value

    monkeypatch.setattr(WorkspaceExperimentAuthority, '_scan', together)
    env.native.before_result = other.before_result = lambda: executing.wait(timeout=10)
    admitted = []
    base = ApplicationServiceContext('admission-test', ApplicationPrincipal.internal('user', ('workspaces:manage',)),
        operation_id='fixture-operation', mediated_workload_id='fixture-workload',
        mediated_lease_id='fixture-lease', mediated_fencing_token=1)

    def execute(n):
        context = replace(base, admit_workspace_run=lambda: admitted.append(n))
        try:
            return commands.run_command(authority, env.fabric, [env.native, other][n], context,
                experiment_id=['copy', 'other-copy'][n], run_id='run-'+str(n), **COMMAND)
        except WorkspaceExperimentConflict as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(execute, range(2)))
    completed = [r for r in outcomes if isinstance(r, dict)]
    assert len(completed) == len(admitted) == len(saved_rows(authority)) == 2, outcomes
    assert all(r['state'] == 'completed' and r['returncode'] == 0 for r in completed), outcomes
    assert len(env.native.calls) + len(other.calls) == 2
