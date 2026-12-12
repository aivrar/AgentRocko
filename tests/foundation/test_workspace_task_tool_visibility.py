"""Canonical task allowances constrain discovery as well as effect execution."""
from dataclasses import replace
import json

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import WORKSPACE_EFFECT_TOOLS
from . import test_task_workspace_authorization as tasks
from .test_orchestrator_fabric import _ToolExecutor


def manifest(env, *, version=None, role='worker'):
    capsule = env.fabric._retained_capsule(role)
    provider = env.worker if role == 'worker' else env.reviewer
    phase = 'operation.workspace-edit.worker' if role == 'worker' else 'operation.repository-tool.reviewer'
    binding = env.fabric._recursive_routing_binding(capsule, phase, role, provider=provider,
        review_contract='orchestration.v2' if role == 'reviewer' else None)
    binding = replace(binding, policy_version=version or binding.policy_version)
    config = env.controller._journal('workspace-task').snapshot()['config']
    grant = env.auth.assignment_context(capsule.capsule_id, config['original_request'])
    registry, value = env.fabric._recursive_tool_manifest(capsule, binding, workspace_task=grant)
    return registry, binding, {tool['tool_id'] for tool in value['tools']}


@pytest.mark.parametrize('mode', ['write_only', 'test_only', 'both'])
def test_discovery_and_schema_match_canonical_zero_allowances(tmp_path, monkeypatch, mode):
    options = {**tasks.OPTIONS}
    if mode == 'write_only':
        options.update(commands=[], max_runs=0)
    elif mode == 'test_only':
        options.update(editable_paths=[], max_writes=0)
    env = tasks.setup_task(tmp_path, monkeypatch, options=options, test_worker=mode == 'test_only')
    registry, binding, visible = manifest(env)
    # delete_file needs deletable_paths in the grant (workspace_task_tools.py:105); image_generate requires a
    # worker_images-marked route (orchestrator_fabric.py:7490). Neither is enabled on this fixture.
    editing = WORKSPACE_EFFECT_TOOLS - {'application.workspaces.delete_file', 'application.workspaces.image_generate'}
    expected = (editing - {'application.workspaces.run_tests'} if mode == 'write_only'
        else {'application.workspaces.run_tests'} if mode == 'test_only' else editing)
    assert visible.intersection(WORKSPACE_EFFECT_TOOLS) == expected
    for tool_id in WORKSPACE_EFFECT_TOOLS - expected:
        with pytest.raises(MediatedToolPermissionDenied):
            registry.model_schema(tool_id, binding)
    for tool_id in expected:
        assert registry.model_schema(tool_id, binding)['tool_id'] == tool_id
    assert env.auth._records(env.owner, 'task')[1:] == ()
    assert not env.native.calls
    _, _, reviewer_tools = manifest(env, role='reviewer')
    assert not reviewer_tools.intersection(WORKSPACE_EFFECT_TOOLS)
    # Catalogs saved before this change retain their original disclosure.
    _, _, old = manifest(env, version='2.73.0')
    # delete_file arrived at discovery 86; imgtool1: image_generate at 128.
    assert old.intersection(WORKSPACE_EFFECT_TOOLS) == editing


def test_write_only_normal_workflow_finishes_without_offering_or_running_tests(tmp_path, monkeypatch):
    class NoTestsAdapter(tasks.Adapter):
        def execute(self, request, **kwargs):
            step = len(self.requests)
            if self.role == 'worker' and step < 2:
                assert 'application_workspaces_run_tests' not in {tool.name for tool in request.tools}
                return super().execute(request, **kwargs)
            if self.role == 'worker':
                self.responses.append(('Saved the approved file; no tests were authorized or run.', ()))
            elif step == 0:
                self.responses.append(('', (ModelToolCall('review-read', 'application_workspaces_file',
                    {'experiment_id':'copy', 'path':'pyproject.toml'}),)))
            else:
                document = tasks._payload(request)
                assert json.loads(next(message.content for message in reversed(request.messages) if message.role == 'tool'))['result']['result']['content'] == tasks.CONTENT
                self.responses.append((json.dumps(dict(schema_version=2, plan_sha256=document['plan_sha256'],
                    verdict='approved', summary='Read actual allowed file; no test authority claimed.',
                    evidence_sha256=[row['artifact_sha256'] for row in document['dependencies']],
                    blocking_findings=[], suggested_tasks=[])), ()))
            return _ToolExecutor.execute(self, request, **kwargs)
    monkeypatch.setattr(tasks, 'Adapter', NoTestsAdapter)
    env = tasks.setup_task(tmp_path, monkeypatch, options={**tasks.OPTIONS, 'commands':[], 'max_runs':0})
    preview = env.controller._validate_initial_context(env.controller._journal('workspace-task').snapshot()['config'], preview=True)
    worker_preview = next(row for row in preview if row['workload_id'] == 'edit')
    assert worker_preview['tool_access']['canonical_workspace_task_attached']
    _, _, visible = manifest(env)
    assert worker_preview['tool_access']['mediated_tool_count'] == len(visible - {'tool.catalog_page','tool.schema'})
    result = tasks.run(env)
    assert result['status'] == 'accepted', result
    assert not env.native.calls
    assert (env.root / 'pyproject.toml').read_text() == tasks.CONTENT
    assert [row.payload['effect'] for row in env.auth._records(env.owner, 'task')[1:]] == ['write']
    assert tasks.run(env)['status'] == 'accepted' and len(env.worker.requests) == 3
