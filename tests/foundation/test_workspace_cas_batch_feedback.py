"""Reject conflicting CAS groups before effects, retaining exact old-run behavior."""
import hashlib
import json

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, POLICY_EVENT
from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError, MediatedToolPermissionDenied
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.model_tool_contracts import ModelToolCall
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor

BEFORE = '[tool.workspace_test]\r\nvalue = 0\r\n# label=old\n'
AFTER = BEFORE.replace('value = 0', 'value = 39').replace('label=old', 'label=new')


class BatchAdapter(tasks.Adapter):
    legacy = False

    def execute(self, request, **kwargs):
        if self.role != 'worker':
            return super().execute(request, **kwargs)
        step = len(self.requests)
        results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
        if step == 0:
            calls = (ModelToolCall('read', 'application_workspaces_file',
                                  {'experiment_id': 'copy', 'path': 'pyproject.toml'}),)
        elif step == 1:
            current = results[-1]['result']['result']
            assert current['content'] == BEFORE
            base = {'experiment_id': 'copy', 'path': 'pyproject.toml',
                    'expected_sha256': current['sha256']}
            calls = (
                ModelToolCall('replace', 'application_workspaces_replace_text',
                              {**base, 'find': 'value = 0', 'replacement': 'value = 39'}),
                ModelToolCall('write', 'application_workspaces_write_file', {**base, 'content': AFTER}),
                ModelToolCall('append', 'application_workspaces_append_text', {**base, 'content': '# extra\n'}),
            )
        elif step == 2:
            assert not self.legacy  # Legacy fails at its third write attempt.
            assert (self.env.root / 'pyproject.toml').read_bytes() == BEFORE.encode()
            assert len(self.env.auth._records(self.env.owner, 'task')) == 1  # Grant only.
            assert len(results[-3:]) == 3
            for result in results[-3:]:
                assert result['status'] == 'failed' and result['receipt']['error_code'] == 'invalid_arguments'
                assert 'Conflicting edit batch' in result['failure']
            for executor, invocation, binding, error in getattr(self.env, 'rejections', []):
                events = executor._events(invocation.invocation_id)
                with pytest.raises(MediatedToolExecutionError) as replay:
                    self.env.original_reject(executor, invocation, binding, error)
                assert replay.value.receipt.replayed and replay.value.receipt.approval_id is None
                assert executor._events(invocation.invocation_id) == events
            calls = (ModelToolCall('combined', 'application_workspaces_replace_text',
                {'experiment_id': 'copy', 'path': 'pyproject.toml',
                 'expected_sha256': hashlib.sha256(BEFORE.encode()).hexdigest(),
                 'find': BEFORE, 'replacement': AFTER}),)
        elif step == 3:
            assert results[-1]['status'] == 'succeeded'
            calls = (ModelToolCall('test', 'application_workspaces_run_tests',
                                  {'experiment_id': 'copy', 'run_id': 'tests', **tasks.COMMAND}),)
        else:
            assert step == 4 and results[-1]['result']['result']['returncode'] == 0
            self.responses.append((json.dumps({'path': 'pyproject.toml',
                'sha256': hashlib.sha256(AFTER.encode()).hexdigest(), 'run_id': 'tests'}), ()))
            return _ToolExecutor.execute(self, request, **kwargs)
        self.responses.append(('', calls))
        return _ToolExecutor.execute(self, request, **kwargs)


@pytest.mark.parametrize('legacy', [False, True])
def test_conflicting_group_uses_no_attempts_and_corrected_request_keeps_original_grant(
        tmp_path, monkeypatch, legacy):
    monkeypatch.setattr(tasks, 'Adapter', BatchAdapter)
    monkeypatch.setattr(tasks, 'CONTENT', AFTER)
    if legacy:
        append = MediatedModelToolTurnRunner._append

        def old_marker(self, *args, **kwargs):
            if kwargs['event_type'] == POLICY_EVENT:
                kwargs['payload'] = {k: v for k, v in kwargs['payload'].items()
                                     if k != 'same_target_cas_batch_feedback'}
            return append(self, *args, **kwargs)

        monkeypatch.setattr(MediatedModelToolTurnRunner, '_append', old_marker)
    env = tasks.setup_task(tmp_path, monkeypatch,
                           options={**tasks.OPTIONS, 'max_writes': 2})
    env.worker.env, env.worker.legacy = env, legacy
    (env.root / 'pyproject.toml').write_bytes(BEFORE.encode())
    source = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    rejects = []
    original = MediatedToolExecutor._reject_input
    env.rejections, env.original_reject = rejects, original

    def capture(self, invocation, binding, error, **kwargs):
        rejects.append((self, invocation, binding, error))
        return original(self, invocation, binding, error, **kwargs)

    monkeypatch.setattr(MediatedToolExecutor, '_reject_input', capture)
    result = tasks.run(env)
    assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == source
    if legacy:
        assert result['status'] == 'blocked'
        assert (env.root / 'pyproject.toml').read_bytes() == BEFORE.replace('value = 0', 'value = 39').encode()
        assert [row.payload['effect'] for row in env.auth._records(env.owner, 'task')
                if row.event_type == 'task.workspace.effect_reserved'] == ['write', 'write']
        assert not rejects and not env.native.calls and not env.reviewer.requests
        return
    assert result['status'] == 'accepted', json.dumps(result)
    assert len(rejects) == 3
    assert (env.root / 'pyproject.toml').read_bytes() == AFTER.encode()
    assert [row.payload['effect'] for row in env.auth._records(env.owner, 'task')
            if row.event_type == 'task.workspace.effect_reserved'] == ['write', 'run']
    assert len(env.native.calls) == 1
    assert tasks.run(env)['status'] == 'accepted'
    assert len(env.native.calls) == 1 and len(rejects) == 3
    # Completed workloads cannot authorize another invocation, even a rejected one.
    for executor, invocation, binding, error in rejects:
        events = executor._events(invocation.invocation_id)
        with pytest.raises(MediatedToolPermissionDenied, match='not active'):
            original(executor, invocation, binding, error)
        assert executor._events(invocation.invocation_id) == events
    assert len(env.auth._records(env.owner, 'task')) == 3


def test_independent_targets_and_sequential_hashes_are_not_conflicts(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, 'Adapter', BatchAdapter)
    env = tasks.setup_task(tmp_path, monkeypatch)
    # Construct the normal worker runner by intercepting the real composition.
    captured = []
    detect = MediatedModelToolTurnRunner._conflicting_cas_batch_calls

    def inspect(self, calls, bindings):
        if any(binding.tool_id == 'application.workspaces.replace_text' for binding in bindings.values()):
            base = {'experiment_id': 'copy', 'path': 'pyproject.toml', 'expected_sha256': 'a' * 64,
                    'find': 'old', 'replacement': 'new'}
            name = next(name for name, binding in bindings.items()
                        if binding.tool_id == 'application.workspaces.replace_text')
            independent = tuple(ModelToolCall(str(i), name, {**base, **change}) for i, change in enumerate([
                {}, {'path': 'other.py'}, {'experiment_id': 'other-copy'}, {'expected_sha256': 'b' * 64}]))
            assert detect(self, independent, bindings) == set()
            invalid = ModelToolCall('invalid', name, {**base, 'find': ''})
            assert detect(self, (independent[0], invalid), bindings) == set()
            captured.append(True)
        return detect(self, calls, bindings)

    monkeypatch.setattr(MediatedModelToolTurnRunner, '_conflicting_cas_batch_calls', inspect)
    # Use the real routed definitions and permission boundary throughout.
    env.worker.env = env
    (env.root / 'pyproject.toml').write_bytes(BEFORE.encode())
    monkeypatch.setattr(tasks, 'CONTENT', AFTER)
    assert tasks.run(env)['status'] == 'accepted'
    assert captured
