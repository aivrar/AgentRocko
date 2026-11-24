"""A granted edit/test task must keep its execution tool on small tool pages."""
from dataclasses import replace
import json

import pytest

from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import workspace_task_tool_prerequisites
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor
from .test_workspace_task_tool_visibility import manifest


@pytest.mark.parametrize('context_tokens', [16384, 65536])
def test_granted_test_is_offered_before_and_after_edit_without_lookup(tmp_path, monkeypatch, context_tokens):
    original_adapter = tasks.Adapter
    original_controller = tasks.OrchestrationWorkflowController

    class Adapter(original_adapter):
        def __init__(self, role):
            super().__init__(role)
            self.context_tokens = context_tokens
            self.pages = []

        def execute(self, request, **kwargs):
            names = {tool.name for tool in request.tools}
            self.pages.append(sorted(names))
            if self.role == 'worker':
                assert {'application_workspaces_file', 'application_workspaces_replace_text',
                        'application_workspaces_run_tests'} <= names
                assert estimate_http_context_tokens(encode_http_model_request(self.route, request),
                                                    request.max_output_tokens) <= context_tokens
            else:
                assert 'application_workspaces_run_tests' not in names
            if self.role == 'worker' and len(self.requests) == 1:
                saved = json.loads(next(m.content for m in reversed(request.messages) if m.role == 'tool'))['result']['result']
                self.responses.append(('', (ModelToolCall('worker-edit', 'application_workspaces_replace_text',
                    {'experiment_id': 'copy', 'path': 'pyproject.toml', 'expected_sha256': saved['sha256'],
                     'find': saved['content'], 'replacement': tasks.CONTENT}),)))
                return _ToolExecutor.execute(self, request, **kwargs)
            return super().execute(request, **kwargs)

    class Controller(original_controller):
        def create(self, **kwargs):
            kwargs['workloads'] = [{**row, 'max_output_tokens': 8192 if row['role'] == 'worker' else 2048}
                                   for row in kwargs['workloads']]
            return super().create(**kwargs)

    monkeypatch.setattr(tasks, 'Adapter', Adapter)
    monkeypatch.setattr(tasks, 'OrchestrationWorkflowController', Controller)
    env = tasks.setup_task(tmp_path, monkeypatch)
    original = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    result = tasks.run(env)
    assert result['status'] == 'accepted', json.dumps({'result': result, 'pages': env.worker.pages})
    assert len(env.native.calls) == 1
    assert len(env.worker.requests) == 4 and len(env.reviewer.requests) == 4
    assert [r.payload['effect'] for r in env.auth._records(env.owner, 'task')[1:]] == ['write', 'run']
    assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == original
    assert tasks.run(env)['status'] == 'accepted'
    assert len(env.native.calls) == 1 and len(env.worker.requests) == 4
    tasks._clear(env.broker)


@pytest.mark.parametrize('mode', ['write_only', 'test_only', 'both'])
def test_required_schemas_follow_actual_grant_and_leave_saved_policy_unchanged(tmp_path, monkeypatch, mode):
    options = {**tasks.OPTIONS}
    if mode == 'write_only':
        options.update(commands=[], max_runs=0)
    elif mode == 'test_only':
        options.update(editable_paths=[], max_writes=0)
    if mode == 'test_only':
        # Source191: a tests-only grant cannot back an editing worker; it is refused at creation, in plain words.
        with pytest.raises(ValueError, match='allows no file edits'):
            tasks.setup_task(tmp_path, monkeypatch, options=options)
        return
    env = tasks.setup_task(tmp_path, monkeypatch, options=options)
    _, binding, visible = manifest(env, version='2.86.0')
    version = tool_discovery_version_for_binding(binding)
    assert version == 65
    config = env.controller._journal('workspace-task').snapshot()['config']
    task = env.auth.assignment_context('worker', config['original_request'])
    required = workspace_task_tool_prerequisites(task, discovery_version=version, visible_tool_ids=visible)
    assert 'application.workspaces.run_tests' in required if mode != 'write_only' else 'application.workspaces.run_tests' not in required
    assert 'application.workspaces.replace_text' in required if mode != 'test_only' else 'application.workspaces.replace_text' not in required
    old = workspace_task_tool_prerequisites(task, discovery_version=tool_discovery_version_for_binding(
        replace(binding, policy_version='2.85.0')), visible_tool_ids=visible)
    assert old == (() if mode == 'test_only' else ('application.workspaces.file', 'application.workspaces.replace_text'))
    _, _, reviewer = manifest(env, version='2.86.0', role='reviewer')
    assert workspace_task_tool_prerequisites(task, discovery_version=version, visible_tool_ids=reviewer) == ()
    assert not env.native.calls and len(env.auth._records(env.owner, 'task')) == 1
