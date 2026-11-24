"""Long small-context edit runs retain the exact granted test executor."""
import json

from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor


def test_ten_tool_turns_keep_granted_test_with_bounded_context_and_archival(tmp_path, monkeypatch):
    original_adapter, original_controller = tasks.Adapter, tasks.OrchestrationWorkflowController

    class Adapter(original_adapter):
        def __init__(self, role):
            super().__init__(role)
            self.context_tokens = 16384 if role == 'worker' else 65536
            self.pages = []

        def execute(self, request, **kwargs):
            step = len(self.requests)
            if self.role != 'worker':
                assert 'application_workspaces_run_tests' not in {t.name for t in request.tools}
                return super().execute(request, **kwargs)
            names = {t.name for t in request.tools}
            self.pages.append(names)
            if step < 10:
                assert {'application_workspaces_file', 'application_workspaces_replace_text',
                        'application_workspaces_run_tests'} <= names
            assert request.max_output_tokens <= 8192
            assert estimate_http_context_tokens(encode_http_model_request(self.route, request),
                                                request.max_output_tokens) <= self.context_tokens
            if step == 1:
                saved = json.loads(next(m.content for m in reversed(request.messages)
                                        if m.role == 'tool'))['result']['result']
                tool = 'replace_text'
                args = {'experiment_id': 'copy', 'path': 'pyproject.toml',
                        'expected_sha256': saved['sha256'], 'find': saved['content'],
                        'replacement': tasks.CONTENT}
            elif step == 9:
                tool, args = 'run_tests', {'experiment_id': 'copy', 'run_id': 'tests', **tasks.COMMAND}
            elif step == 10:
                saved = json.loads(next(m.content for m in reversed(request.messages)
                                        if m.role == 'tool'))['result']['result']
                assert saved['returncode'] == 0
                self.responses.append(('Saved the file and passed exact test run tests.', ()))
                return _ToolExecutor.execute(self, request, **kwargs)
            else:
                tool, args = 'file', {'experiment_id': 'copy', 'path': 'pyproject.toml'}
            self.responses.append(('', (ModelToolCall('step-' + str(step),
                'application_workspaces_' + tool, args),)))
            return _ToolExecutor.execute(self, request, **kwargs)

    class Controller(original_controller):
        def create(self, **kwargs):
            kwargs['workloads'] = [{**r, 'max_output_tokens': 8192 if r['role'] == 'worker' else 2048}
                                   for r in kwargs['workloads']]
            return super().create(**kwargs)

    monkeypatch.setattr(tasks, 'Adapter', Adapter)
    monkeypatch.setattr(tasks, 'OrchestrationWorkflowController', Controller)
    # A real file result large enough that eight repeated reads cannot all stay
    # in a 16K window with the 8K caller ceiling. No synthetic context receipts.
    monkeypatch.setattr(tasks, 'CONTENT', tasks.CONTENT + '# ' + 'bounded source evidence ' * 256 + '\n')
    env = tasks.setup_task(tmp_path, monkeypatch)
    original = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    result = tasks.run(env)
    assert result['status'] == 'accepted', result
    assert len(env.worker.requests) == 11 and len(env.native.calls) == 1
    assert [r.payload['effect'] for r in env.auth._records(env.owner, 'task')[1:]] == ['write', 'run']
    assert (env.root / 'pyproject.toml').read_text() == tasks.CONTENT
    assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == original
    # Exact older reads leave the live request; the test tool remains available.
    assert sum(m.role == 'tool' for m in env.worker.requests[9].messages) < 9
    tasks._clear(env.broker)
