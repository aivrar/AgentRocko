"""Reviewers can verify test evidence even when the worker omits the run ID."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_model_tools import mediated_model_turn_limit
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import WORKSPACE_EFFECT_TOOLS
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor


@pytest.mark.parametrize('returncode', [0, 7])
def test_reviewer_discovers_saved_tests_without_worker_run_id(tmp_path, monkeypatch, returncode):
    class Adapter(tasks.Adapter):
        def execute(self, request, **kwargs):
            step = len(self.requests)
            if self.role == 'worker':
                if step < 3:
                    return super().execute(request, **kwargs)
                self.responses.append(('The requested file was updated.', ()))
            else:
                names = {tool.name for tool in request.tools}
                assert not {t.replace('.', '_') for t in WORKSPACE_EFFECT_TOOLS}.intersection(names)
                results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
                if step == 0:
                    assert 'application_workspaces_test_runs' in names
                    tool, args = 'test_runs', {'experiment_id': 'copy'}
                elif step == 1:
                    history = results[-1]['result']['result']
                    assert history['experiment_id'] == 'copy' and len(history['runs']) == 1
                    self.saved_run = history['runs'][0]['run_id']
                    tool, args = 'test_result', {'experiment_id': 'copy', 'run_id': self.saved_run}
                elif step == 2:
                    self.test_result = results[-1]['result']['result']
                    assert self.test_result['returncode'] == returncode
                    tool, args = 'changes', {'experiment_id': 'copy'}
                elif step == 3:
                    changed = results[-1]['result']['result']
                    assert [row['path'] for row in changed['changes']] == ['pyproject.toml']
                    # Source222: the host's source-review rule needs the whole current file before an approval.
                    tool, args = 'file', {'experiment_id': 'copy', 'path': 'pyproject.toml'}
                else:
                    assert results[-1]['result']['result']['content'] == tasks.CONTENT
                    document = tasks._payload(request)
                    verdict = 'approved' if returncode == 0 else 'rejected'
                    self.responses.append((json.dumps(dict(schema_version=2, plan_sha256=document['plan_sha256'],
                        verdict=verdict, summary='Read the saved test evidence independently.',
                        evidence_sha256=[row['artifact_sha256'] for row in document['dependencies']],
                        blocking_findings=[] if returncode == 0 else ['The saved test failed.'], suggested_tasks=[])), ()))
                    return _ToolExecutor.execute(self, request, **kwargs)
                self.responses.append(('', (ModelToolCall('review-'+str(step), 'application_workspaces_'+tool, args),)))
            return _ToolExecutor.execute(self, request, **kwargs)

    monkeypatch.setattr(tasks, 'Adapter', Adapter)
    env = tasks.setup_task(tmp_path, monkeypatch)
    env.native.returncode = returncode
    before = (env.fabric.source_root/'pyproject.toml').read_bytes()
    result = tasks.run(env)
    assert result['status'] == ('accepted' if returncode == 0 else 'blocked'), result
    assert len(env.reviewer.requests) == 5
    assert env.reviewer.saved_run == 'tests'
    assert len(env.native.calls) == 1 and len(env.auth._records(env.owner, 'task')) == 3
    assert (env.fabric.source_root/'pyproject.toml').read_bytes() == before
    if returncode == 0:
        assert tasks.run(env)['status'] == 'accepted'
        assert len(env.native.calls) == 1 and len(env.reviewer.requests) == 5
    tasks._clear(env.broker)


def test_workspace_repair_margin_preserves_saved_and_other_role_limits():
    for minor in range(86):
        binding = SimpleNamespace(policy_id='agent-rocko.default', policy_version=f'2.{minor}.0',
            phase='operation.workspace-edit.worker')
        assert mediated_model_turn_limit(binding) == (12 if minor >= 84 else 8)
        binding.phase = 'operation.repository-tool.reviewer'
        assert mediated_model_turn_limit(binding) == 8
        binding.phase = 'operation.workspace-edit.worker'
        binding.policy_id = 'custom.policy'
        assert mediated_model_turn_limit(binding) == 8
