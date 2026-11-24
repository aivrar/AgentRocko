"""Source328a (baby step 5, item j): a test step's lease holds every timeout the start accepts.

Run 6B (2026-11-12): Rocko asked for a test timeout of 1800 seconds, the most the start rules accept. The workflow
was made, the worker's whole job ran (250 s), and only then the test step refused: "This step has 1798 seconds left
on its resource lease. Use a timeout of at most 1738 seconds". The stage's lease was 1800 seconds, the same as the
largest timeout, and a run must end 60 seconds before its lease does. Now the lease is the largest accepted timeout
plus that margin, plus the same margin once more for the step's own start. Nothing accepted before is refused."""
from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import workflow_test_stage as stage
from agent_rocko import workspace_commands as commands
from agent_rocko.start_change import _check
from .test_start_change import ARGS, TEST
from .test_start_change_generate_steps import WITH_GENERATE
from .test_workspace_commands import fixture, run
from .test_workspace_run_box import free, rows_of

MOST = commands.MAX_RUN_SECONDS  # 1800: the most a test alone, or generate and test together, may ask.
MARGIN = commands.RUN_LEASE_MARGIN_SECONDS


def _lease_seconds():
    """The lease a host test stage really asks for."""
    request = stage.resource_request('operation-1', {'workload_id': 'test', 'capsule_id': 'worker'}, 1)
    return request.lease_duration_ns // 10**9


def test_the_lease_is_made_from_the_run_s_own_numbers():
    assert (MOST, MARGIN) == (1800, 60), "the 1800 rule and the margin stand"
    assert _lease_seconds() == stage.stage_lease_seconds() == MOST + 2 * MARGIN


def test_the_start_accepts_what_it_accepted_before():
    _check({**ARGS, 'test_command': {**TEST, 'timeout_seconds': MOST}})

    def both(generate, test):
        return {**WITH_GENERATE, 'test_command': dict(WITH_GENERATE['test_command'], timeout_seconds=test),
                'generate': dict(WITH_GENERATE['generate'], timeout_seconds=generate)}
    _check(both(600, MOST - 600))
    with pytest.raises(ValueError, match='timeouts together must fit in 1800 seconds'):  # The older rule, as before.
        _check(both(600, MOST - 599))


def _leased(tmp_path, monkeypatch, used_seconds):
    """The run-time check itself, on a lease as long as a test stage's of which `used_seconds` are gone."""
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    expires = time.time_ns() + (_lease_seconds() - used_seconds) * 10**9
    native.broker = free(1000, lease_view=lambda lease: SimpleNamespace(
        receipt=SimpleNamespace(expires_at_ns=expires)))
    return fabric, services, replace(context, operation_id='fixture-operation',
                                     mediated_workload_id='fixture-workload', mediated_lease_id='step-lease',
                                     mediated_fencing_token=1)


def test_the_largest_test_timeout_runs_inside_the_stages_lease_after_a_slow_start(tmp_path, monkeypatch):
    fabric, services, leased = _leased(tmp_path, monkeypatch, used_seconds=MARGIN - 5)
    ran = run(services, leased, ident='largest', timeout_seconds=MOST)
    # Before Source328a (review R2): "This step has 1745 seconds left on its resource lease."
    assert ran.ok and ran.result['state'] == 'completed', ran
    assert rows_of(fabric) == ['largest']


def test_a_test_after_a_generate_step_that_used_all_its_time_still_runs(tmp_path, monkeypatch):
    # Generate 600 and test 1200 (together 1800, accepted at the start). The generate step took all its 600
    # seconds after a slow start; the test's 1200 must still fit.
    fabric, services, leased = _leased(tmp_path, monkeypatch, used_seconds=MARGIN - 5 + 600)
    ran = run(services, leased, ident='after-generate', timeout_seconds=MOST - 600)
    assert ran.ok and ran.result['state'] == 'completed', ran


def test_a_run_that_cannot_end_before_its_lease_is_still_refused(tmp_path, monkeypatch):
    # The run-time rule itself is unchanged: with more of the lease gone than the stage leaves room for.
    fabric, services, leased = _leased(tmp_path, monkeypatch, used_seconds=MARGIN + 5)
    refused = run(services, leased, ident='too-late', timeout_seconds=MOST)
    assert refused.status == 409 and 'seconds left on its resource lease' in refused.error_message
    assert rows_of(fabric) == []


# --- A real workflow with a host test stage (real grants, journals, leases and the run's own admission) -------------

def _checked_against_the_real_lease(env, monkeypatch):
    """The run-time check reads the step's lease from the run service's broker. The fixture's run service has none,
    so the check would be passed over: it is given the workflow's real broker. Returns the seconds each run asked."""
    env.native.broker = env.broker
    asked, real = [], commands._require_lease_time

    def check(runner, context, timeout_seconds):
        assert runner.broker is env.broker and context.mediated_lease_id is not None
        asked.append(timeout_seconds)
        return real(runner, context, timeout_seconds)
    monkeypatch.setattr(commands, "_require_lease_time", check)
    return asked



def test_a_workflow_with_a_test_timeout_of_1800_reaches_its_test_step_and_runs_it(tmp_path, monkeypatch):
    from agent_rocko.workflow_test_stage import verified_result
    from .test_task_workspace_authorization import COMMAND, OPTIONS, _clear, setup_task
    from .test_workflow_host_test_stage import host_workflow
    command = {**COMMAND, 'timeout_seconds': MOST}
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'commands': [command]})
    host_workflow(env, monkeypatch, command=command)
    asked = _checked_against_the_real_lease(env, monkeypatch)
    # Before: made, and its test step refused the run ("Use a timeout of at most 1738 seconds").
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    assert asked == [MOST]
    operation_id = env.controller._journal('host-tests').snapshot()['rounds'][0]['operation_id']
    receipt = env.fabric._operation_outputs(operation_id)['edit']
    assert verified_result(env.fabric, receipt)['returncode'] == 0 and receipt['execution_kind'] == 'workspace_test'
    _clear(env.broker)


def test_a_workflow_with_generate_and_test_of_1800_together_runs_both(tmp_path, monkeypatch):
    from .test_generate_step import GEN, GRANT, PAGE, keeping, stage_receipt, with_generate
    from .test_task_workspace_authorization import COMMAND, _clear, setup_task
    from .test_workflow_host_test_stage import _author_edits, host_workflow
    command, generate = {**COMMAND, 'timeout_seconds': MOST - 600}, {**GEN, 'timeout_seconds': 600}
    env = setup_task(tmp_path, monkeypatch, options={**GRANT, 'commands': [command, generate]})
    keeping(env, monkeypatch)
    with_generate(env, monkeypatch, generate={**generate, 'keep_paths': [PAGE]})
    host_workflow(env, monkeypatch, author=True, command=command)
    _author_edits(env, monkeypatch)
    asked = _checked_against_the_real_lease(env, monkeypatch)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    assert asked == [600, MOST - 600]
    assert ['--keep' in argv for _, argv, _ in env.native.calls] == [True, False]  # Generate, then the test.
    assert stage_receipt(env)['execution_kind'] == 'workspace_test'
    _clear(env.broker)
