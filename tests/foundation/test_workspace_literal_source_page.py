"""Find a bounded exact source span without bypassing copy access or old catalogs."""
import hashlib
import time

import pytest

from agent_rocko import workspace_file_edits as edits
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_task_workspace_authorization import setup_task
from .test_workspace_file_edits import fixture, write


def test_literal_reader_keeps_exact_source_lines_and_continues_after_page(tmp_path):
    fabric, authority = fixture(tmp_path)
    body = 'header\r\nneedle café\r\ninside\fline\nend\rneedle café again\nlast'
    write(fabric, authority, 'source.txt', None, body)
    first = edits.read_file(authority, fabric, 'project-copy', 'source.txt',
        principal_id='user', start_line=1, line_count=2, find_text='needle café')
    assert first['content'] == 'needle café\r\ninside\fline\n'
    assert first['start_line'] == 2 and first['total_lines'] == 6
    assert first['sha256'] == hashlib.sha256(body.encode()).hexdigest()
    assert first['search']['matched_line'] == 2 and first['search']['next_start_line'] == 4
    assert not first['full_content']
    second = edits.read_file(authority, fabric, 'project-copy', 'source.txt',
        principal_id='user', start_line=first['search']['next_start_line'], line_count=2, find_text='needle café')
    assert second['content'] == 'needle café again\nlast' and second['start_line'] == 5
    assert second['sha256'] == first['sha256'] and second['search']['next_start_line'] is None


def test_search_miss_is_not_a_complete_file_read_or_missing_file(tmp_path):
    fabric, authority = fixture(tmp_path)
    body = 'needle\nNeedle\n'
    write(fabric, authority, 'source.txt', None, body)
    result = edits.read_file(authority, fabric, 'project-copy', 'source.txt',
        principal_id='user', start_line=2, line_count=200, find_text='needle')
    assert result['exists'] and result['content'] == '' and not result['full_content']
    assert result['sha256'] == hashlib.sha256(body.encode()).hexdigest()
    assert result['search']['found'] is False and result['search']['matched_line'] is None
    assert result['search']['next_start_line'] is None
    absent = edits.read_file(authority, fabric, 'project-copy', 'absent.txt',
        principal_id='user', start_line=1, line_count=20, find_text='needle')
    assert not absent['exists'] and absent['sha256'] is None and not absent['full_content']


def test_interior_literal_page_preserves_file_identity_and_existing_size_cap(tmp_path):
    fabric, authority = fixture(tmp_path)
    body = ('unrelated data ' * 15 + '\n') * 900 + 'function reset() {\r\n  preserved();\r\n}\r\n'
    write(fabric, authority, 'large.js', None, body)
    result = edits.read_file(authority, fabric, 'project-copy', 'large.js',
        principal_id='user', start_line=1, line_count=3, find_text='function reset(')
    assert result['content'] == 'function reset() {\r\n  preserved();\r\n}\r\n'
    assert result['start_line'] == 901 and result['total_lines'] == 903
    assert len(result['content'].encode()) < 100 and result['size_bytes'] > 200_000
    assert result['sha256'] == hashlib.sha256(body.encode()).hexdigest()
    long_line = 'needle' + 'x' * (32 * 1024) + '\n'
    write(fabric, authority, 'long.txt', None, long_line)
    with pytest.raises(ValueError, match='32 KiB'):
        edits.read_file(authority, fabric, 'project-copy', 'long.txt', principal_id='user',
            start_line=1, line_count=1, find_text='needle')


@pytest.mark.parametrize('query', ['', 'a\nb', 'a\rb', 'a\0b', 'é' * 513, True, 123])
def test_reader_refuses_unbounded_multiline_or_nontext_search(tmp_path, query):
    fabric, authority = fixture(tmp_path)
    original = (fabric.source_root / 'pyproject.toml').read_bytes()
    with pytest.raises(ValueError, match='find_text'):
        edits.read_file(authority, fabric, 'project-copy', 'pyproject.toml', principal_id='user',
            start_line=1, line_count=1, find_text=query)
    assert (fabric.source_root / 'pyproject.toml').read_bytes() == original


@pytest.mark.parametrize('role', ['worker', 'reviewer'])
def test_typed_lookup_reaches_the_same_scoped_reader_and_preserves_old_versions(tmp_path, monkeypatch, role):
    env = setup_task(tmp_path, monkeypatch)
    body = 'before\r\n123: interior fact\r\nafter\n'
    (env.root / 'source.txt').write_bytes(body.encode())
    registry = env.fabric._recursive_tool_registry(env.fabric._retained_capsule(role), discovery_version=57)
    entry = registry.resolve('application.workspaces.file', '1.1.0')
    args = entry.definition.validate_arguments(dict(experiment_id='copy', path='source.txt',
        find_text='123', line_count=1))
    context = MediatedToolContext(env.root, 'read-operation', 'read-workload', 'read-call',
        'read-lease', 1, time.time_ns())
    reply = entry.handler(context, args)
    assert reply['ok'] and reply['result']['content'] == '123: interior fact\r\n'
    assert reply['result']['sha256'] == hashlib.sha256(body.encode()).hexdigest()
    assert not entry.definition.approval_required and entry.definition.effect == 'read_only'
    old = env.fabric._recursive_tool_registry(env.fabric._retained_capsule(role), discovery_version=56)
    old_entry = old.resolve('application.workspaces.file', '1.0.0')
    with pytest.raises(ValueError):
        old_entry.definition.validate_arguments(dict(experiment_id='copy', path='source.txt', find_text='123'))
    assert (env.root / 'source.txt').read_bytes() == body.encode() and not env.native.calls
    outsider = env.fabric._recursive_tool_registry(env.fabric._retained_capsule('rocko'), discovery_version=57)
    denied = outsider.resolve('application.workspaces.file', '1.1.0')
    with pytest.raises(ApplicationServiceError):
        denied.handler(context, args)
    with pytest.raises(ApplicationServiceError):
        entry.handler(context, dict(args, path='../source.txt'))


def test_generic_search_does_not_convert_numeric_text_or_accept_null(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    (env.root / 'source.txt').write_bytes(b'123\n')
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    ctx = ApplicationServiceContext('search', ApplicationPrincipal.internal('capsule/worker', ('workspaces:read',)))
    payload = dict(action='experiment_file', experiment_id='copy', path='source.txt',
        find_text='123', start_line='1', line_count='1')
    result = env.services.invoke('workspaces.read', ctx, payload)
    assert result.ok and result.result['content'] == '123\n' and result.result['full_content']
    for change in ({'find_text': None}, {'line_count': True}):
        denied = env.services.invoke('workspaces.read', ctx, dict(payload, **change))
        assert not denied.ok and denied.status == 400
    denied = env.services.invoke('workspaces.read', ctx,
        {key: value for key, value in payload.items() if key != 'line_count'})
    assert not denied.ok and denied.status == 400 and 'both start_line and line_count' in denied.error_message and 'find_text' in denied.error_message
