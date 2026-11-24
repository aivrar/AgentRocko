"""Localized model edits preserve exact bytes under the existing task grant."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.mediated_tool_contracts import MediatedToolError
from . import test_task_workspace_authorization as tasks
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_orchestrator_fabric import _ToolExecutor


class ReplacementAdapter(tasks.Adapter):
    target_copy = 'copy'

    def execute(self, request, **kwargs):
        if self.role == 'worker' and len(self.requests) == 1:
            import json
            results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
            current = results[-1]['result']['result']
            args = {'experiment_id': self.target_copy, 'path': self.write_path,
                    'expected_sha256': current['sha256'], 'find': 'value = 0\r\n',
                    'replacement': 'value = 39\r\n'}
            self.responses.append(('', (ModelToolCall('replace-call', 'application_workspaces_replace_text', args),)))
            return _ToolExecutor.execute(self, request, **kwargs)
        return super().execute(request, **kwargs)


def setup(tmp_path, monkeypatch, *, granted=True, adapter=ReplacementAdapter):
    before = '# caf\u00e9\r\n[tool.workspace_test]\r\nvalue = 0\r\n# untouched LF\n'
    after = before.replace('value = 0\r\n', 'value = 39\r\n')
    monkeypatch.setattr(tasks, 'Adapter', adapter)
    monkeypatch.setattr(tasks, 'CONTENT', after)
    env = tasks.setup_task(tmp_path, monkeypatch, granted=granted)
    (env.root / 'pyproject.toml').write_bytes(before.encode())
    return env, before, after


def test_exact_replacement_uses_one_shared_write_and_preserves_mixed_endings(tmp_path, monkeypatch):
    env, before, after = setup(tmp_path, monkeypatch)
    product_before = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    result = tasks.run(env)
    assert result['status'] == 'accepted', result
    assert (env.root / 'pyproject.toml').read_bytes() == after.encode()
    assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == product_before
    reservations = [row.payload['effect'] for row in env.auth._records(env.owner, 'task')
                    if row.event_type == 'task.workspace.effect_reserved']
    assert reservations == ['write', 'run']
    assert len(env.native.calls) == 1
    assert tasks.run(env)['status'] == 'accepted'
    assert (env.root / 'pyproject.toml').read_bytes() != before.encode()
    assert len(env.auth._records(env.owner, 'task')) == 3


@pytest.mark.parametrize('mode', ['no_grant', 'wrong_path', 'wrong_copy'])
def test_replacement_cannot_widen_copy_path_or_permission(tmp_path, monkeypatch, mode):
    env, before, _ = setup(tmp_path, monkeypatch, granted=mode != 'no_grant')
    if mode == 'no_grant':  # Source191: with no grant the workflow itself is refused, before any model or file.
        with pytest.raises(ValueError, match='no active workspace permission'):
            env.prepare()
        assert not env.worker.requests
    if mode == 'wrong_path':
        (env.root / 'ungranted.py').write_bytes(before.encode())
        env.worker.write_path = 'ungranted.py'
    if mode == 'wrong_copy':
        env.worker.target_copy = 'other-copy'
    if mode != 'no_grant':
        result = tasks.run(env)
        assert result['status'] == 'blocked', result
    assert (env.root / 'pyproject.toml').read_bytes() == before.encode()
    assert not env.native.calls


def test_new_tool_is_effectful_worker_only_and_old_discovery_has_no_definition():
    service = _specialist_service('workspaces.manage', [])
    for version in range(32, 53):
        registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            service, principal_id='capsule/worker', discovery_version=version), discovery_version=version)
        with pytest.raises(MediatedToolError):
            registry.resolve('application.workspaces.replace_text', '1.0.0')
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        service, principal_id='capsule/worker', discovery_version=53), discovery_version=53)
    tool = registry.resolve('application.workspaces.replace_text', '1.0.0').definition
    assert tool.effect == 'external_effect' and tool.approval_required
    assert 'workspace.task.effect' in tool.required_authorities
    assert set(tool.argument_schema['required']) == {'experiment_id', 'path', 'expected_sha256', 'find', 'replacement'}
    assert tool_discovery_version_for_binding(replace(_chat_binding(), policy_version='2.71.0')) == 53
    assert tool_discovery_version_for_binding(replace(_chat_binding(), policy_version='2.70.0')) == 52


def test_replacement_and_whole_write_share_one_attempt_limit(tmp_path, monkeypatch):
    class ReplacementThenWrite(ReplacementAdapter):
        def execute(self, request, **kwargs):
            if self.role == 'worker' and len(self.requests) == 2:
                import json
                results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
                current = results[-1]['result']['result']
                args = {'experiment_id': 'copy', 'path': self.write_path,
                        'expected_sha256': current['sha256'], 'content': 'unpermitted second write'}
                self.responses.append(('', (ModelToolCall('second-write', 'application_workspaces_write_file', args),)))
                return _ToolExecutor.execute(self, request, **kwargs)
            return super().execute(request, **kwargs)

    env, _, after = setup(tmp_path, monkeypatch, adapter=ReplacementThenWrite)
    result = tasks.run(env)
    assert result['status'] == 'blocked', result
    assert (env.root / 'pyproject.toml').read_bytes() == after.encode()
    reservations = [row.payload['effect'] for row in env.auth._records(env.owner, 'task')
                    if row.event_type == 'task.workspace.effect_reserved']
    assert reservations == ['write']
    assert not env.native.calls
