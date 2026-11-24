"""Source223: under an open permission a worker deletes a file in its own file scope; explicit grants are unchanged."""
import hashlib
import json

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import excluded_workspace_task_tools
from . import test_task_workspace_authorization as tasks
from .test_full_auto_repo_copy_edits import full_auto_workflow
from .test_orchestrator_fabric import _ToolExecutor
from .test_orchestration_workflow_runtime import _clear

GONE = 'docs/migrations/README.md'


class Deleter(tasks.Adapter):
    """The worker reads GONE and deletes it; the reviewer checks the change list and the absent file, then approves."""
    def execute(self, request, **kwargs):
        step = len(self.requests)
        document = tasks._payload(request)
        results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
        if results:
            self.seen.append(results[-1])
            assert results[-1]['status'] == 'succeeded', results[-1]
        if self.role == 'worker':
            if step == 0:
                tool, args = 'file', {'experiment_id': 'copy', 'path': GONE}
            elif step == 1:
                tool, args = 'delete_file', {'experiment_id': 'copy', 'path': GONE,
                                             'expected_sha256': results[-1]['result']['result']['sha256']}
            else:
                self.responses.append(('Deleted the file in my scope.', ()))
                return _ToolExecutor.execute(self, request, **kwargs)
        else:
            if step == 0:
                tool, args = 'changes', {'experiment_id': 'copy'}
            elif step == 1:
                assert [row['path'] for row in results[-1]['result']['result']['changes']] == [GONE]
                tool, args = 'file', {'experiment_id': 'copy', 'path': GONE}
            else:
                assert results[-1]['result']['result']['exists'] is False
                self.responses.append((json.dumps({'schema_version': 2, 'plan_sha256': document['plan_sha256'],
                    'verdict': 'approved', 'summary': 'The scoped file is gone; checked the change list and the path.',
                    'evidence_sha256': [d['artifact_sha256'] for d in document['dependencies']],
                    'blocking_findings': [], 'suggested_tasks': []}), ()))
                return _ToolExecutor.execute(self, request, **kwargs)
        self.responses.append(('', (ModelToolCall(self.role + '-' + str(step), 'application_workspaces_' + tool, args),)))
        return _ToolExecutor.execute(self, request, **kwargs)


def test_an_open_permission_deletes_a_file_in_the_workers_own_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, 'Adapter', Deleter)
    env = tasks.setup_task(tmp_path, monkeypatch, granted=False, seed_paths=(GONE,))
    source = (env.fabric.source_root / GONE).read_bytes()
    assert (env.root / GONE).read_bytes() == source  # Seeded into the copy.
    full_auto_workflow(env, monkeypatch, {'workspace_edits'}, {'workspace_edits'}, scopes=(GONE,))
    result = tasks.run(env)
    assert result['status'] == 'accepted', (result.get('reason'), env.worker.seen, env.reviewer.seen)
    assert not (env.root / GONE).exists()  # Gone from AR's copy,
    assert (env.fabric.source_root / GONE).read_bytes() == source  # never from the source.
    assert [row['status'] for row in env.worker.seen] == ['succeeded', 'succeeded']
    _clear(env.broker)


def test_a_file_outside_the_scope_is_still_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, 'Adapter', Deleter)
    env = tasks.setup_task(tmp_path, monkeypatch, granted=False, seed_paths=(GONE,))
    full_auto_workflow(env, monkeypatch, {'workspace_edits'}, {'workspace_edits'}, scopes=('pyproject.toml',))
    result = tasks.run(env)
    assert result['status'] != 'accepted'
    assert (env.root / GONE).exists()  # Not in this worker's scope: kept.
    refused = [row for row in env.worker.seen if row['status'] != 'succeeded']
    assert refused and 'file scope' in json.dumps(refused[0])  # The host refused it and said why.
    _clear(env.broker)


def test_an_explicit_grant_still_needs_its_deletable_paths():
    options = {'experiment_id': 'copy', 'editable_paths': ['a.py'], 'commands': [], 'max_writes': 2, 'max_runs': 0}
    assert 'application.workspaces.delete_file' in excluded_workspace_task_tools(
        {'options': options}, discovery_version=86)
    assert 'application.workspaces.delete_file' not in excluded_workspace_task_tools(
        {'options': {**options, 'deletable_paths': ['a.py']}}, discovery_version=86)
    assert 'application.workspaces.delete_file' not in excluded_workspace_task_tools(
        {'options': {**options, 'editable_paths': []}, 'open': True}, discovery_version=86)
