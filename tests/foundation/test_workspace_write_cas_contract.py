"""Existing-file CAS is validated before spending an approved write attempt."""
import pytest

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolError
from agent_rocko.model_tool_contracts import ModelToolCall
from . import test_task_workspace_authorization as tasks
from .test_mediated_application_services import _specialist_service
from .test_orchestrator_fabric import _ToolExecutor


class MissingHashAdapter(tasks.Adapter):
    def execute(self, request, **kwargs):
        if self.role == 'worker' and len(self.requests) == 1:
            args = {'experiment_id': 'copy', 'path': self.write_path, 'content': tasks.CONTENT}
            self.responses.append(('', (ModelToolCall('missing-hash', 'application_workspaces_write_file', args),)))
            return _ToolExecutor.execute(self, request, **kwargs)
        return super().execute(request, **kwargs)


class CreationAdapter(tasks.Adapter):
    def execute(self, request, **kwargs):
        if self.role == 'worker' and len(self.requests) == 1:
            args = {'experiment_id': 'copy', 'path': self.write_path, 'content': tasks.CONTENT}
            self.responses.append(('', (ModelToolCall('create-file', 'application_workspaces_create_file', args),)))
            return _ToolExecutor.execute(self, request, **kwargs)
        return super().execute(request, **kwargs)


def test_missing_existing_file_hash_is_refused_before_write_reservation(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, 'Adapter', MissingHashAdapter)
    env = tasks.setup_task(tmp_path, monkeypatch)
    before = (env.root / 'pyproject.toml').read_bytes()
    assert tasks.run(env)['status'] == 'blocked'
    assert (env.root / 'pyproject.toml').read_bytes() == before
    assert len(env.auth._records(env.owner, 'task')) == 1
    assert not env.native.calls


def test_explicit_creation_uses_the_same_allowlist_and_one_write(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, 'Adapter', CreationAdapter)
    env = tasks.setup_task(tmp_path, monkeypatch,
                           options={**tasks.OPTIONS, 'editable_paths': ['created.py']})
    env.worker.write_path = env.reviewer.write_path = 'created.py'
    original = (env.root / 'pyproject.toml').read_bytes()
    result = tasks.run(env)
    assert result['status'] == 'accepted', result
    assert (env.root / 'created.py').read_bytes() == tasks.CONTENT.encode()
    assert (env.root / 'pyproject.toml').read_bytes() == original
    assert [row.payload['effect'] for row in env.auth._records(env.owner, 'task')[1:]] == ['write', 'run']


def test_creation_cannot_replace_an_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, 'Adapter', CreationAdapter)
    env = tasks.setup_task(tmp_path, monkeypatch)
    before = (env.root / 'pyproject.toml').read_bytes()
    assert tasks.run(env)['status'] == 'blocked'
    assert (env.root / 'pyproject.toml').read_bytes() == before
    assert not env.native.calls


def test_old_writer_and_new_creation_contracts_stay_separate():
    service = _specialist_service('workspaces.manage', [])
    def registry(version):
        return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            service, principal_id='capsule/worker', discovery_version=version), discovery_version=version)
    old = registry(53)
    assert 'expected_sha256' not in old.resolve('application.workspaces.write_file', '1.0.0').definition.argument_schema['required']
    with pytest.raises(MediatedToolError):
        old.resolve('application.workspaces.create_file', '1.0.0')
    new = registry(54)
    writer = new.resolve('application.workspaces.write_file', '2.0.0').definition
    assert 'expected_sha256' in writer.argument_schema['required']
    creator = new.resolve('application.workspaces.create_file', '1.0.0').definition
    assert creator.effect == 'external_effect' and creator.approval_required
    assert 'workspace.task.effect' in creator.required_authorities
    assert set(creator.argument_schema['required']) == {'experiment_id', 'path', 'content'}
