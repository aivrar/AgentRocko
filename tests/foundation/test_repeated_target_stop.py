"""Source231: a third workflow on the same files is refused after two blocked there, whatever their reasons."""
import pytest

from agent_rocko.model_provider import ModelProviderError
from .test_orchestration_workflow_runtime import _clear
from .test_task_workspace_authorization import OPTIONS, setup_task


def _scoped(env, name, paths):
    original = env.controller._journal('workspace-task').snapshot()['config']
    return env.controller.create(workflow_id=name, owner_capsule_id='owner', workloads=original['original_workloads'],
        policy={'max_workers': 1, 'max_repair_rounds': 0, 'failure_recovery': None, 'file_scopes': {'edit': paths}},
        command_id='create-' + name, _continuation={'origin': original['original_request']['origin']})


def test_two_blocks_on_the_same_files_for_different_reasons_stop_a_third(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'editable_paths': ['pyproject.toml', 'other.txt']})
    try:
        env.worker.write_path = 'other.txt'  # Writes outside its scope: blocked.
        _scoped(env, 'repair-1', ['pyproject.toml'])
        first = env.controller.run(workflow_id='repair-1', run_id='run-repair-1')
        def fail(request, **kwargs):
            raise ModelProviderError('task_timeout', 'the task ran out of time')
        monkeypatch.setattr(env.worker, 'execute', fail)  # A different block: the worker's task times out.
        _scoped(env, 'repair-2', ['pyproject.toml'])
        second = env.controller.run(workflow_id='repair-2', run_id='run-repair-2')
        assert first['status'] == second['status'] == 'blocked'
        assert first['reason'].split(':')[0] != second['reason'].split(':')[0], (first['reason'], second['reason'])
        with pytest.raises(ValueError, match=r'repeated_target: the last 2 workflows .* on pyproject.toml were blocked') as refused:
            _scoped(env, 'repair-3', ['pyproject.toml'])
        # Source243: typed, so the host can say it itself.
        assert refused.value.files == ('pyproject.toml',) and len(refused.value.reasons) == 2
        with pytest.raises(KeyError):
            env.controller.read('repair-3')
        _scoped(env, 'elsewhere', ['other.txt'])  # Other files are not a repeat.
    finally:
        _clear(env.broker)


def _snapshot(status, reason, paths):
    return {"status": status, "reason": reason, "config": {"policy": {"file_scopes": {"edit": paths}}}}


def test_model_trouble_on_the_same_files_neither_counts_nor_resets():
    """Auditor 130419 finding 2: route trouble that may clear on scoped workflows must not trip the cap."""
    from types import SimpleNamespace
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController, RepeatedTargetRefused
    config = {"policy": {"file_scopes": {"edit": ["a.py"]}}}

    def check(snapshots):
        fake = SimpleNamespace(_finished_in_request=lambda continuation: iter(snapshots))
        OrchestrationWorkflowController._refuse_repeated_target(fake, {}, config)
    trouble = _snapshot("blocked", "model_recovery_blocked: the route is cooling", ["a.py"])
    check([trouble, _snapshot("blocked", "fast_path_test_unproven: x", ["a.py"]), trouble])  # One counted block.
    with pytest.raises(RepeatedTargetRefused):
        check([trouble, _snapshot("blocked", "a: x", ["a.py"]), trouble, _snapshot("blocked", "b: y", ["a.py"])])
    check([_snapshot("accepted", None, ["a.py"]), _snapshot("blocked", "a: x", ["a.py"]),
           _snapshot("blocked", "b: y", ["a.py"])])  # The newest on these files was accepted: progress.


def test_the_cap_counts_each_file_on_its_own():
    """Source246 (auditor S4): blocks on different files don't add up, and an acceptance clears only its own files."""
    from types import SimpleNamespace
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController, RepeatedTargetRefused
    config = {"policy": {"file_scopes": {"edit": ["a.py", "b.py"]}}}

    def check(snapshots):
        fake = SimpleNamespace(_finished_in_request=lambda continuation: iter(snapshots))
        OrchestrationWorkflowController._refuse_repeated_target(fake, {}, config)
    check([_snapshot("blocked", "x: 1", ["a.py"]), _snapshot("blocked", "y: 2", ["b.py"])])  # Neither twice.
    with pytest.raises(RepeatedTargetRefused) as refused:
        check([_snapshot("blocked", "x: 1", ["a.py"]), _snapshot("blocked", "z: 3", ["b.py"]),
               _snapshot("blocked", "y: 2", ["a.py", "c.py"])])
    assert refused.value.files == ("a.py",) and refused.value.reasons == ("x", "y")  # Only the file blocked twice.
    with pytest.raises(RepeatedTargetRefused) as refused:  # Accepted on a.py: b.py still counts.
        check([_snapshot("accepted", None, ["a.py"]), _snapshot("blocked", "x: 1", ["a.py", "b.py"]),
               _snapshot("blocked", "y: 2", ["a.py", "b.py"])])
    assert refused.value.files == ("b.py",)
    check([_snapshot("blocked", "x: 1", ["a.py"]), _snapshot("accepted", None, ["a.py"]),
           _snapshot("blocked", "y: 2", ["a.py"])])  # A block before the acceptance doesn't count.
