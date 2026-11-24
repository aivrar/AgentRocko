"""A failed test goes straight to the editing worker with its real output, and no review call is spent on it."""
import hashlib
import json

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow_plan import make_context, select_repairs
from agent_rocko.workflow_test_stage import FAILED_REASON, edit_workers, failure_detail, has_repair_worker, verified_result
from .test_task_workspace_authorization import OPTIONS, _ToolExecutor, _clear, setup_task
from .test_workflow_host_test_stage import COMMAND, host_workflow

LOG = """test_one (test_site.Site.test_one) ... ok
======================================================================
FAIL: test_two (test_longnames.Names.test_two)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "tests/test_longnames.py", line 9, in test_two
AssertionError: 'Short' not found in 'page'
----------------------------------------------------------------------
Ran 2 tests in 0.1s

FAILED (failures=1)
"""


def worker(name, deps=(), **extra):
    return dict(workload_id=name, depends_on=list(deps), role='worker',
                routing_phase='operation.workspace-edit.worker', **extra)


def test_the_finding_names_the_test_and_its_error():
    detail = failure_detail('tests', dict(state='failed', returncode=1, log_tail=LOG))
    assert detail.startswith('Host test tests ended failed, return code 1.')
    assert 'FAIL: test_longnames.Names.test_two' in detail
    assert "AssertionError: 'Short' not found in 'page'" in detail
    assert 'test_one' not in detail


def test_the_finding_uses_the_whole_logs_failure_lines_and_names_each_test_once():
    tail = 'printed page\n' * 900  # A test that prints a lot pushes every failure out of the saved tail.
    lines = ['ERROR: test_a (test_cli.Cli.test_a)', 'ImportError: cannot import name x',
             'FAIL: test_b (test_longnames.Names.test_b)', 'AssertionError: False is not true',
             'FAIL: test_c (test_longnames.Names.test_c)', 'Ran 101 tests in 0.6s', 'FAILED (failures=2, errors=1)']
    detail = failure_detail('suite', dict(state='failed', returncode=1, log_tail=tail, failure_lines=lines))
    assert detail.index('Ran 101 tests') < detail.index('FAILED (failures=2, errors=1)') < detail.index('ImportError')
    assert detail.index('AssertionError') < detail.index('ERROR: test_cli.Cli.test_a')
    assert ('ERROR: test_cli.Cli.test_a' in detail and 'FAIL: test_longnames.Names.test_b' in detail
            and 'FAIL: test_longnames.Names.test_c' in detail and 'printed page' not in detail)


def test_the_same_error_line_is_named_once():
    log = '\n'.join(f'FAIL: test_{i} (test_x.X.test_{i})\nAssertionError: same' for i in range(11))
    detail = failure_detail('suite', dict(state='failed', returncode=1, log_tail=log))
    assert detail.count('AssertionError: same') == 1 and all(f'test_x.X.test_{i}' in detail for i in range(11))


def test_the_sandbox_keeps_the_whole_logs_failure_lines():
    from agent_rocko.self_build_behavioral_qualification import _failure_lines
    output = ('FAIL: test_b (test_longnames.Names.test_b)\nAssertionError: False is not true\n'
              + 'AssertionError: False is not true\n' + 'printed page\n' * 2000 + 'Ran 3 tests in 0.1s\nFAILED (failures=1)\n')
    lines = _failure_lines(output)
    assert lines == ['FAIL: test_b (test_longnames.Names.test_b)', 'AssertionError: False is not true',
                     'Ran 3 tests in 0.1s', 'FAILED (failures=1)']
    assert 'FAIL' not in output[-12000:].split('Ran')[0]
    assert len(_failure_lines('\n'.join(f'FAIL: t{i}' for i in range(100)))) == 64


def test_a_log_with_no_failure_lines_gives_its_end():
    detail = failure_detail('tests', dict(state='failed', returncode=2, log_tail='one\ntwo\nnode exited\n'))
    assert detail.endswith('one | two | node exited')


def test_a_run_with_no_log_gives_its_reason():
    detail = failure_detail('tests', dict(state='failed', reason='Workspace execution timed_out'))
    assert 'Workspace execution timed_out' in detail and 'return code None' in detail


def test_the_finding_always_fits_the_limit():
    log = '\n'.join('FAIL: test_' + 'é' * 200 + str(item) for item in range(40))
    detail = failure_detail('tests', dict(state='failed', returncode=1, log_tail=log))
    assert 0 < len(detail.encode('utf-8')) <= 1024


def test_who_a_failed_test_goes_back_to():
    plan = [worker('a'), worker('b', ['a']), dict(worker('analysis'), routing_phase='operation.analysis.worker'),
            worker('first', ['b'], test_command=COMMAND), worker('second', ['first', 'analysis'], test_command=COMMAND),
            worker('other'), dict(worker('review', ['second']), role='reviewer'), worker('alone', test_command=COMMAND)]
    assert edit_workers('second', plan) == ['a', 'b']
    assert edit_workers('first', plan) == ['a', 'b']
    assert edit_workers('alone', plan) == []


def test_a_trimmed_repair_round_still_finds_the_worker():
    original = [worker('edit'), worker('tests', ['edit'], test_command=COMMAND)]
    trimmed = [worker('tests', test_command=COMMAND)]
    assert has_repair_worker({'workloads': trimmed, 'workflow_context': {'original_workloads': original}}, 'tests')
    assert not has_repair_worker({'workloads': trimmed}, 'tests')


def test_a_host_finding_selects_the_worker_its_test_and_its_review():
    source = worker('edit', capsule_id='c', prompt='Edit.', max_output_tokens=2048)
    test = {**source, 'workload_id': 'tests', 'depends_on': ['edit'], 'test_command': COMMAND}
    review = {**source, 'workload_id': 'review', 'role': 'reviewer', 'routing_phase': 'operation.repository-tool.reviewer',
              'depends_on': ['edit', 'tests']}
    other = {**source, 'workload_id': 'other', 'depends_on': []}
    second = {**review, 'workload_id': 'second', 'depends_on': ['other']}
    finding = dict(workload_id='edit', kind='repairable', detail='Host test tests ended failed.')
    from agent_rocko.orchestrator_fabric import OrchestratorFabric
    plan = list(OrchestratorFabric._normalize_workload_specs([source, test, review, other, second]))
    selected, findings = select_repairs(plan, {}, [finding])
    assert {row['workload_id'] for row in selected} == {'edit', 'tests', 'review'}
    assert findings == [finding]
    assert make_context('w', 1, plan, {}, findings)['blocking_findings'] == [finding]


def test_the_refusal_says_how_to_put_a_worker_on_the_project():
    from types import SimpleNamespace
    from agent_rocko.workflow_workspace_scopes import validate_assignments
    fabric = SimpleNamespace(task_workspace_authority=SimpleNamespace(assignment_context=lambda *a: None))
    config = dict(policy={'file_scopes': {'edit': ['a.py']}}, original_request={},
                  original_workloads=[dict(worker('edit'), capsule_id='c')])
    with pytest.raises(ValueError, match="parent_capsule_id set to the project lead's agent ID, not the project ID"):
        validate_assignments(fabric, config)


def repairing(env, monkeypatch):
    """A worker that makes one edit per round, then says so."""
    def author(request, **kwargs):
        step = len(env.worker.requests)
        if step % 2 == 0:
            previous = (env.root / 'pyproject.toml').read_bytes()
            content = '[tool.test]\nvalue = ' + str(step) + '\n'
            env.worker.responses.append(('', (ModelToolCall('edit-' + str(step), 'application_workspaces_write_file',
                dict(experiment_id='copy', path='pyproject.toml', content=content,
                     expected_sha256=hashlib.sha256(previous).hexdigest())),)))
        else:
            env.worker.responses.append(('Saved.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)
    monkeypatch.setattr(env.worker, 'execute', author)


def prompts(worker):
    return [message.content for request in worker.requests for message in request.messages
            if isinstance(message.content, str)]


def test_a_failed_test_repairs_with_no_review_and_the_worker_sees_the_failure(tmp_path, monkeypatch):
    # Source199: with "Small tasks may skip the reviewer" on, round 0 holds this plan's reviewer back instead
    # (test_a_failed_test_while_the_review_waits_is_repaired_with_the_review). Off, the reviewer is planned into
    # round 0 and stops on the failed dependency, as checked here.
    monkeypatch.setenv('AR_HARNESS_FAST_PATH', '0')
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    host_workflow(env, monkeypatch, author=True)
    repairing(env, monkeypatch)
    env.native.before_result = lambda: setattr(env.native, 'returncode', 1 if len(env.native.calls) == 1 else 0)
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'accepted', result
    assert result['reason'] == 'reviews_accepted'  # G4 (Source159): this plan had a host test stage.
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    assert len(rounds) == 2 and len(env.native.calls) == 2
    first = env.fabric._operation_authority(rounds[0]['operation_id']).snapshot()
    states = {row.workload_id: (row.state, row.failure_reason) for row in first.workloads}
    assert states['tests'] == ('failed', FAILED_REASON)
    review = next(key for key, spec in {s['workload_id']: s for s in rounds[0]['workloads']}.items() if spec['role'] == 'reviewer')
    assert states[review] == ('failed', 'dependency_failed')
    assert not any(row.get('workload_id') == review for row in env.fabric._operation_outputs(rounds[0]['operation_id']).values())
    findings = rounds[1]['context']['blocking_findings']
    assert [row['workload_id'] for row in findings] == ['edit'] and findings[0]['detail'].startswith('Host test tests ended failed')
    assert any('Host test tests ended failed' in text for text in prompts(env.worker))
    assert env.reviewer.requests
    assert verified_result(env.fabric, env.fabric._operation_outputs(rounds[1]['operation_id'])['tests'])['returncode'] == 0
    _clear(env.broker)


def test_a_test_that_keeps_failing_ends_with_no_review(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    host_workflow(env, monkeypatch, author=True)
    repairing(env, monkeypatch)
    env.native.returncode = 1
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and result['reason'] == 'repair_budget_exhausted:failed_test:tests', result
    assert len(env.native.calls) == 2 and not env.reviewer.requests
    _clear(env.broker)


def test_a_restart_after_the_repair_is_prepared_carries_on(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    host_workflow(env, monkeypatch, author=True)
    repairing(env, monkeypatch)
    env.native.before_result = lambda: setattr(env.native, 'returncode', 1 if len(env.native.calls) == 1 else 0)
    original = env.controller._ensure_operation

    def lost(journal, config, entry, cancellation):
        if entry['round_index'] == 1:
            raise RuntimeError('simulated process loss')
        return original(journal, config, entry, cancellation)

    monkeypatch.setattr(env.controller, '_ensure_operation', lost)
    with pytest.raises(RuntimeError, match='simulated process loss'):
        env.controller.run(workflow_id='host-tests', run_id='run-host')
    monkeypatch.setattr(env.controller, '_ensure_operation', original)
    result = env.controller.run(workflow_id='host-tests', run_id='run-again')
    assert result['status'] == 'accepted', result
    assert len(env.controller._journal('host-tests').snapshot()['rounds']) == 2 and len(env.native.calls) == 2
    _clear(env.broker)


def test_a_failed_test_with_nobody_to_repair_it_still_reaches_its_reviewer(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch, verdict='rejected')
    env.native.returncode = 1
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and len(env.reviewer.requests) == 1
    _clear(env.broker)


def test_the_host_still_refuses_an_approval_over_a_failed_test(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    host_workflow(env, monkeypatch)
    env.native.returncode = 1
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and result['reason'] != 'reviews_accepted', result
    _clear(env.broker)
