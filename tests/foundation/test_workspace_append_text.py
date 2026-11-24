"""Appending preserves exact existing bytes across the real grant and service."""
from dataclasses import replace
import hashlib
import json

import pytest

from agent_rocko import workspace_file_edits as edits
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolError
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from . import test_task_workspace_authorization as tasks
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_orchestrator_fabric import _ToolExecutor
from .test_workspace_file_edits import fixture, read, write


def test_append_preserves_mixed_newlines_unicode_and_immutable_baseline(tmp_path):
    fabric, authority = fixture(tmp_path)
    old = read(fabric, authority, 'pyproject.toml')
    prefix = '\ufeff# caf\u00e9\r\n[tool.test]\r\nvalue = 0\n# no final newline'
    current = write(fabric, authority, old['path'], old['sha256'], prefix)
    original = (fabric.source_root / old['path']).read_bytes()
    suffix = '\r\n# added \u03bb\n'
    result = edits.append_text(authority, fabric, 'project-copy', old['path'],
        principal_id='user', expected_sha256=current['sha256'], content=suffix)
    assert read(fabric, authority, old['path'])['content'].encode() == (prefix + suffix).encode()
    assert result['sha256'] == hashlib.sha256((prefix + suffix).encode()).hexdigest()
    assert (fabric.source_root / old['path']).read_bytes() == original
    # An uncertain repeated append must not duplicate the suffix.
    with pytest.raises(WorkspaceExperimentConflict, match='changed'):
        edits.append_text(authority, fabric, 'project-copy', old['path'],
            principal_id='user', expected_sha256=current['sha256'], content=suffix)
    assert read(fabric, authority, old['path'])['content'] == prefix + suffix


def test_append_refuses_absence_invalid_hash_cancel_and_file_size_limit(tmp_path):
    fabric, authority = fixture(tmp_path)
    current = read(fabric, authority, 'pyproject.toml')
    def append(path=current['path'], sha=current['sha256'], content='\n# suffix\n', **kwargs):
        return edits.append_text(authority, fabric, 'project-copy', path,
            principal_id='user', expected_sha256=sha, content=content, **kwargs)
    with pytest.raises(WorkspaceExperimentConflict, match='does not exist'):
        append(path='absent.py')
    for sha in (None, '', 'x' * 64):
        with pytest.raises(ValueError):
            append(sha=sha)
    for content in ('', '\u03bb' * 16385):
        with pytest.raises(ValueError):
            append(content=content)
    from agent_rocko.workspace_experiments import WorkspaceExperimentCancellationError
    with pytest.raises(WorkspaceExperimentCancellationError):
        append(cancel_check=lambda: True)
    assert read(fabric, authority, current['path']) == current
    large = write(fabric, authority, current['path'], current['sha256'], 'x' * edits.MAX_EDIT_BYTES)
    with pytest.raises(ValueError):
        append(sha=large['sha256'], content='x')
    assert read(fabric, authority, current['path'])['sha256'] == large['sha256']
    assert not read(fabric, authority, 'absent.py')['exists']


PREFIX = '# caf\u00e9\r\n[tool.workspace_test]\r\nvalue = 0\n'
SUFFIX = '# appended \u03bb\r\n'


class AppendAdapter(tasks.Adapter):
    target_copy = 'copy'
    def execute(self, request, **kwargs):
        if self.role == 'worker' and len(self.requests) == 1:
            results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
            current = results[-1]['result']['result']
            args = {'experiment_id': self.target_copy, 'path': self.write_path,
                    'expected_sha256': current['sha256'], 'content': SUFFIX}
            self.responses.append(('', (ModelToolCall('append-call', 'application_workspaces_append_text', args),)))
            return _ToolExecutor.execute(self, request, **kwargs)
        return super().execute(request, **kwargs)


def setup(tmp_path, monkeypatch, *, granted=True, adapter=AppendAdapter):
    monkeypatch.setattr(tasks, 'Adapter', adapter)
    monkeypatch.setattr(tasks, 'CONTENT', PREFIX + SUFFIX)
    env = tasks.setup_task(tmp_path, monkeypatch, granted=granted)
    (env.root / 'pyproject.toml').write_bytes(PREFIX.encode())
    return env


def test_append_uses_same_finite_grant_and_saved_workflow_replay(tmp_path, monkeypatch):
    env = setup(tmp_path, monkeypatch)
    source = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    result = tasks.run(env)
    assert result['status'] == 'accepted', result
    assert (env.root / 'pyproject.toml').read_bytes() == (PREFIX + SUFFIX).encode()
    assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == source
    assert [row.payload['effect'] for row in env.auth._records(env.owner, 'task')[1:]] == ['write', 'run']
    assert tasks.run(env)['status'] == 'accepted'
    assert (env.root / 'pyproject.toml').read_bytes() == (PREFIX + SUFFIX).encode()
    assert len(env.native.calls) == 1


@pytest.mark.parametrize('mode', ['no_grant', 'wrong_path', 'wrong_copy'])
def test_append_cannot_expand_permission(tmp_path, monkeypatch, mode):
    env = setup(tmp_path, monkeypatch, granted=mode != 'no_grant')
    if mode == 'no_grant':  # Source191: with no grant the workflow itself is refused, before any model or file.
        with pytest.raises(ValueError, match='no active workspace permission'):
            env.prepare()
        assert not env.worker.requests
    if mode == 'wrong_path':
        (env.root / 'ungranted.py').write_bytes(PREFIX.encode())
        env.worker.write_path = 'ungranted.py'
    if mode == 'wrong_copy':
        env.worker.target_copy = 'other-copy'
    if mode != 'no_grant':
        assert tasks.run(env)['status'] == 'blocked'
    assert (env.root / 'pyproject.toml').read_bytes() == PREFIX.encode()
    assert not env.native.calls


def test_append_and_whole_write_share_attempt_limit(tmp_path, monkeypatch):
    class SecondWrite(AppendAdapter):
        def execute(self, request, **kwargs):
            if self.role == 'worker' and len(self.requests) == 2:
                results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
                current = results[-1]['result']['result']
                args = {'experiment_id': 'copy', 'path': self.write_path,
                        'expected_sha256': current['sha256'], 'content': 'unapproved second write'}
                self.responses.append(('', (ModelToolCall('second-write', 'application_workspaces_write_file', args),)))
                return _ToolExecutor.execute(self, request, **kwargs)
            return super().execute(request, **kwargs)
    env = setup(tmp_path, monkeypatch, adapter=SecondWrite)
    assert tasks.run(env)['status'] == 'blocked'
    assert (env.root / 'pyproject.toml').read_bytes() == (PREFIX + SUFFIX).encode()
    assert [r.payload['effect'] for r in env.auth._records(env.owner, 'task')[1:]] == ['write']
    assert not env.native.calls


def test_append_is_effectful_and_absent_from_every_saved_catalog():
    service = _specialist_service('workspaces.manage', [])
    def registry(version):
        return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            service, principal_id='capsule/worker', discovery_version=version), discovery_version=version)
    for version in range(1, 55):
        with pytest.raises(MediatedToolError):
            registry(version).resolve('application.workspaces.append_text', '1.0.0')
    tool = registry(55).resolve('application.workspaces.append_text', '1.0.0').definition
    assert tool.effect == 'external_effect' and tool.approval_required
    assert 'workspace.task.effect' in tool.required_authorities
    assert 'expected_sha256' in tool.argument_schema['required']
    assert tool_discovery_version_for_binding(replace(_chat_binding(), policy_version='2.73.0')) == 55
    assert tool_discovery_version_for_binding(replace(_chat_binding(), policy_version='2.72.0')) == 54
