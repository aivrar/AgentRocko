"""A test command that can't run goes back to the planner: no worker can change it, and no review is spent on it."""
import pytest

from agent_rocko.workflow_test_stage import NOT_RUNNABLE_REASON
from .test_failed_test_goes_to_repair import repairing
from .test_task_workspace_authorization import OPTIONS, _clear, setup_task
from .test_workflow_host_test_stage import host_workflow


@pytest.mark.parametrize('code', [126, 127])
def test_a_command_that_cant_run_stops_with_no_repair_and_no_review(tmp_path, monkeypatch, code):
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    host_workflow(env, monkeypatch, author=True)
    repairing(env, monkeypatch)
    env.native.returncode = code
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and result['reason'] == 'test_command_not_runnable:tests', result
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    assert len(rounds) == 1 and len(env.native.calls) == 1 and not env.reviewer.requests
    state = next(row for row in env.fabric._operation_authority(rounds[0]['operation_id']).snapshot().workloads
                 if row.workload_id == 'tests')
    assert state.failure_reason == NOT_RUNNABLE_REASON
    _clear(env.broker)


def test_the_same_holds_with_nobody_to_repair(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    env.native.returncode = 127
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and result['reason'].startswith('test_command_not_runnable:'), result
    assert not env.reviewer.requests
    _clear(env.broker)


def test_an_ordinary_failure_still_goes_to_repair(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    host_workflow(env, monkeypatch, author=True)
    repairing(env, monkeypatch)
    env.native.returncode = 1
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['reason'] == 'repair_budget_exhausted:failed_test:tests', result
    _clear(env.broker)


def test_a_passing_command_never_gets_there(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    assert env.controller.run(workflow_id='host-tests', run_id='run-host')['status'] == 'accepted'
    _clear(env.broker)
