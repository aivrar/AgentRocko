"""Concurrent reads settle brief copy contention without weakening mutation locks."""
from concurrent.futures import ThreadPoolExecutor
import threading
from unittest.mock import patch

import pytest

from agent_rocko import workspace_commands as commands
from agent_rocko import workspace_file_edits as edits
from agent_rocko.workspace_file_listing import list_files
from agent_rocko.workspace_experiments import WorkspaceExperimentCancellationError, WorkspaceExperimentConflict
from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
from .test_workspace_file_edits import fixture, read, write


@pytest.mark.parametrize('operation', ['file', 'list', 'changes'])
def test_read_waits_for_brief_copy_lease_then_returns_exact_unchanged_data(tmp_path, monkeypatch, operation):
    fabric, authority = fixture(tmp_path)
    before = read(fabric, authority, 'pyproject.toml')
    attempted = threading.Event()
    acquire = fabric.event_store.acquire_execution_lease

    def observed(key):
        try:
            return acquire(key)
        except HarnessExecutionLeaseUnavailable:
            attempted.set()
            raise

    def inspect():
        if operation == 'file':
            return read(fabric, authority, 'pyproject.toml')
        if operation == 'list':
            return list_files(authority, fabric, 'project-copy', principal_id='user')
        return commands.compare_changes(authority, fabric, 'project-copy', principal_id='user')

    with ThreadPoolExecutor(max_workers=1) as pool:
        with commands._execution(fabric, 'project-copy'):
            monkeypatch.setattr(fabric.event_store, 'acquire_execution_lease', observed)
            pending = pool.submit(inspect)
            assert attempted.wait(5), 'Second reader must actually encounter the held copy lease'
        result = pending.result(timeout=5)
    if operation == 'file':
        assert result == before
    elif operation == 'list':
        assert result['files'] == [{'path': 'pyproject.toml', 'size_bytes': before['size_bytes']}]
    else:
        assert result['changes'] == []
    assert read(fabric, authority, 'pyproject.toml') == before


def test_busy_read_expires_without_reading_and_writes_still_refuse_immediately(tmp_path, monkeypatch):
    fabric, authority = fixture(tmp_path)
    before = read(fabric, authority, 'pyproject.toml')
    monkeypatch.setattr(commands, 'MAX_READ_LEASE_WAIT_SECONDS', 0.03)
    with commands._execution(fabric, 'project-copy'):
        with patch.object(edits, '_read') as inspect:
            with pytest.raises(WorkspaceExperimentConflict, match='active'):
                read(fabric, authority, 'pyproject.toml')
            inspect.assert_not_called()
        with patch.object(commands.time, 'sleep', side_effect=AssertionError('Writes must not wait')):
            with pytest.raises(WorkspaceExperimentConflict, match='active'):
                write(fabric, authority, 'pyproject.toml', before['sha256'], 'unpermitted change')
    assert read(fabric, authority, 'pyproject.toml') == before


def test_cancelled_read_stops_waiting_without_entering_file_body(tmp_path, monkeypatch):
    fabric, authority = fixture(tmp_path)
    cancelled = threading.Event()
    monkeypatch.setattr(commands.time, 'sleep', lambda seconds: cancelled.set())
    with commands._execution(fabric, 'project-copy'):
        with patch.object(edits, '_read') as inspect:
            with pytest.raises(WorkspaceExperimentCancellationError):
                edits.read_file(authority, fabric, 'project-copy', 'pyproject.toml',
                                principal_id='user', cancel_check=cancelled.is_set)
            inspect.assert_not_called()
    assert read(fabric, authority, 'pyproject.toml')['exists']


def test_exception_inside_acquired_read_is_never_replayed_and_releases_lease(tmp_path):
    fabric, authority = fixture(tmp_path)
    with patch.object(edits, '_read', side_effect=HarnessExecutionLeaseUnavailable('body failed')) as inspect:
        with pytest.raises(WorkspaceExperimentConflict):
            read(fabric, authority, 'pyproject.toml')
        assert inspect.call_count == 1
    assert read(fabric, authority, 'pyproject.toml')['exists']


@pytest.mark.parametrize('operation', ['append', 'replace'])
def test_cancelled_edit_pre_read_stops_before_read_or_write(tmp_path, monkeypatch, operation):
    fabric, authority = fixture(tmp_path)
    before = read(fabric, authority, 'pyproject.toml')
    cancelled = threading.Event()
    monkeypatch.setattr(commands.time, 'sleep', lambda seconds: cancelled.set())
    kwargs = dict(principal_id='user', expected_sha256=before['sha256'],
                  cancel_check=cancelled.is_set)
    action = edits.append_text if operation == 'append' else edits.replace_text
    kwargs.update({'content': 'addition'} if operation == 'append' else
                  {'find': '[', 'replacement': '('})
    with commands._execution(fabric, 'project-copy'):
        with patch.object(edits, '_read') as inspect, patch.object(edits, 'write_file') as mutate:
            with pytest.raises(WorkspaceExperimentCancellationError):
                action(authority, fabric, 'project-copy', 'pyproject.toml', **kwargs)
            assert cancelled.is_set(), 'Cancellation must occur during actual lease contention'
            inspect.assert_not_called()
            mutate.assert_not_called()
    assert read(fabric, authority, 'pyproject.toml') == before
