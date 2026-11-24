"""Source257: a worker isn't told to use run_tests it lacks; a repair round that changed nothing ends the loop."""
import hashlib
import json

from agent_rocko import orchestration_workflow
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_task_workspace_authorization import OPTIONS, _ToolExecutor, _clear, setup_task
from .test_workflow_host_test_stage import _fast_env, host_workflow


def assignments(worker):
    return [m.content for r in worker.requests for m in r.messages
            if isinstance(m.content, str) and '{"assignment"' in m.content]


def test_an_editor_with_a_host_test_after_it_is_not_told_to_use_run_tests(tmp_path, monkeypatch):
    env = _fast_env(tmp_path, monkeypatch)
    assert env.controller.run(workflow_id='host-tests', run_id='run-host')['status'] == 'accepted'
    texts = assignments(env.worker)
    assert texts and all('You have no run_tests tool in this assignment' in t and 'For run_tests' not in t
                         for t in texts)
    _clear(env.broker)


def test_a_workflow_saved_at_version_19_keeps_its_exact_wording(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestration_workflow, 'CURRENT_WORKFLOW_CONTEXT_VERSION', 19)
    env = _fast_env(tmp_path, monkeypatch)
    assert env.controller.run(workflow_id='host-tests', run_id='run-host')['status'] == 'accepted'
    texts = assignments(env.worker)
    assert texts and all('For run_tests, copy runtime' in t and 'no run_tests tool' not in t for t in texts)
    _clear(env.broker)


def first_round_only(env, monkeypatch):
    """A worker that edits once, in round 0, and afterwards only says it can't do more."""
    rounds = []

    def author(request, **kwargs):
        prompt = next((m.content for m in request.messages if isinstance(m.content, str)
                       and '{"assignment"' in m.content), '')
        first = '"round_index":0' in prompt
        if first and not rounds:
            rounds.append('edited')
            previous = (env.root / 'pyproject.toml').read_bytes()
            env.worker.responses.append(('', (ModelToolCall('edit-once', 'application_workspaces_write_file',
                dict(experiment_id='copy', path='pyproject.toml', content='[tool.test]\nvalue = 1\n',
                     expected_sha256=hashlib.sha256(previous).hexdigest())),)))
        else:
            env.worker.responses.append(('I cannot change anything else.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)
    monkeypatch.setattr(env.worker, 'execute', author)


def two_repair_rounds(env, monkeypatch):
    real = env.controller.create
    monkeypatch.setattr(env.controller, 'create',
                        lambda **kw: real(**{**kw, 'policy': {**kw['policy'], 'max_repair_rounds': 2}}))


def test_a_repair_that_leaves_the_tested_source_unchanged_ends_as_no_progress(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 3})
    two_repair_rounds(env, monkeypatch)
    host_workflow(env, monkeypatch, author=True)
    first_round_only(env, monkeypatch)
    env.native.returncode = 1
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and result['reason'] == 'no_progress:tests', result
    assert len(env.native.calls) == 2  # Round 0 and the one repair round; no third run on the same source.
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    assert len(rounds) == 2
    _clear(env.broker)


def test_at_version_19_the_same_case_spends_the_round_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestration_workflow, 'CURRENT_WORKFLOW_CONTEXT_VERSION', 19)
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 3})
    two_repair_rounds(env, monkeypatch)
    host_workflow(env, monkeypatch, author=True)
    first_round_only(env, monkeypatch)
    env.native.returncode = 1
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert result['status'] == 'blocked' and result['reason'].startswith('repair_budget_exhausted'), result
    assert len(env.native.calls) == 3
    _clear(env.broker)
