"""Discovery handlers must close over the task's actual executable catalog."""
import json
import time

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import WORKSPACE_EFFECT_TOOLS
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor
from .test_workspace_task_tool_visibility import manifest


@pytest.mark.parametrize('mode', ['write_only', 'test_only'])
def test_discovery_handlers_share_the_filtered_catalog(tmp_path, monkeypatch, mode):
    options = dict(tasks.OPTIONS)
    if mode == 'write_only':
        options.update(commands=[], max_runs=0)
        hidden = {'application.workspaces.run_tests'}
    else:
        options.update(editable_paths=[], max_writes=0)
        hidden = WORKSPACE_EFFECT_TOOLS - {'application.workspaces.run_tests'}
    env = tasks.setup_task(tmp_path, monkeypatch, options=options, test_worker=mode == 'test_only')
    registry, binding, visible = manifest(env)
    context = MediatedToolContext(workspace_root=tmp_path, operation_id='op', workload_id='edit',
        invocation_id='lookup', lease_id='lease', fencing_token=1,
        started_at_ns=time.time_ns(), routing_binding=binding)
    for tool_id in hidden:
        with pytest.raises(LookupError, match='No tool schema is available'):
            registry._entries['tool.schema'].handler(context, {'tool_id': tool_id})
    page = registry._entries['tool.catalog_page'].handler(context, {'query': 'workspaces', 'limit': 16})
    assert page['catalog_sha256'] == registry.catalog_sha256
    assert not hidden.intersection(row['tool_id'] for row in page['tools'])
    allowed = next(iter(visible.intersection(WORKSPACE_EFFECT_TOOLS)))
    schema = registry._entries['tool.schema'].handler(context, {'tool_id': allowed})
    assert schema['catalog_sha256'] == registry.catalog_sha256
    assert schema['tool']['tool_id'] == allowed
    assert len(env.auth._records(env.owner, 'task')) == 1
    assert not env.native.calls


def test_worker_continues_after_lookup_of_ungranted_test_tool(tmp_path, monkeypatch):
    class Adapter(tasks.Adapter):
        def execute(self, request, **kwargs):
            step = len(self.requests)
            if self.role == 'worker':
                assert 'application_workspaces_run_tests' not in {tool.name for tool in request.tools}
                if step == 0:
                    calls = (ModelToolCall('lookup', 'tool_schema',
                        {'tool_id': 'application.workspaces.run_tests'}),)
                elif step == 1:
                    result = json.loads(next(m.content for m in reversed(request.messages) if m.role == 'tool'))
                    assert result['status'] != 'succeeded'
                    assert 'No tool schema is available' in json.dumps(result)
                    calls = (ModelToolCall('read', 'application_workspaces_file',
                        {'experiment_id': 'copy', 'path': 'pyproject.toml'}),)
                elif step == 2:
                    result = json.loads(next(m.content for m in reversed(request.messages) if m.role == 'tool'))
                    calls = (ModelToolCall('write', 'application_workspaces_write_file',
                        {'experiment_id': 'copy', 'path': 'pyproject.toml',
                         'expected_sha256': result['result']['result']['sha256'], 'content': tasks.CONTENT}),)
                else:
                    assert step == 3
                    self.responses.append(('Saved the authorized file; no tests were authorized or run.', ()))
                    return _ToolExecutor.execute(self, request, **kwargs)
                self.responses.append(('', calls))
            elif step == 0:
                self.responses.append(('', (ModelToolCall('review-read', 'application_workspaces_file',
                    {'experiment_id': 'copy', 'path': 'pyproject.toml'}),)))
            else:
                result = json.loads(next(m.content for m in reversed(request.messages) if m.role == 'tool'))
                assert result['result']['result']['content'] == tasks.CONTENT
                document = tasks._payload(request)
                self.responses.append((json.dumps(dict(schema_version=2, plan_sha256=document['plan_sha256'],
                    verdict='approved', summary='Read exact saved edit; no tests claimed.',
                    evidence_sha256=[row['artifact_sha256'] for row in document['dependencies']],
                    blocking_findings=[], suggested_tasks=[])), ()))
            return _ToolExecutor.execute(self, request, **kwargs)

    monkeypatch.setattr(tasks, 'Adapter', Adapter)
    env = tasks.setup_task(tmp_path, monkeypatch, options={**tasks.OPTIONS, 'commands': [], 'max_runs': 0})
    result = tasks.run(env)
    assert result['status'] == 'accepted', result
    assert len(env.worker.requests) == 4
    assert (env.root / 'pyproject.toml').read_text() == tasks.CONTENT
    assert not env.native.calls
    assert [row.payload['effect'] for row in env.auth._records(env.owner, 'task')[1:]] == ['write']
    tasks._clear(env.broker)
