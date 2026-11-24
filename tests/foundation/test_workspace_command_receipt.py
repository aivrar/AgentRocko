"""Reviewers can verify the exact persisted invocation, including old run records."""
import json

import pytest

from agent_rocko import workspace_commands as commands
from .test_workspace_commands import fixture, run

EXPECTED = {'runtime': 'python', 'arguments': ['-m', 'unittest', 'discover'], 'timeout_seconds': 5}


def test_fresh_saved_and_replayed_invocations_have_the_same_command_and_identity(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    fresh = run(services, context)
    assert fresh.ok
    fresh = fresh.as_dict()['result']
    saved = commands.command_result(fabric.workspace_experiments, fabric, 'project-copy', 'run', principal_id='user')
    replay = run(services, context).as_dict()['result']
    for value in (fresh, saved, replay):
        assert value['command'] == EXPECTED
        assert value['record_sha256'] == fresh['record_sha256']
    assert replay['replayed'] and len(native.calls) == 1


def test_legacy_result_uses_host_request_not_worker_claim_and_does_not_modify_record(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    assert run(services, context).ok
    connection = fabric.workspace_experiments._connect()
    try:
        # Old records did not include a command. Child output may also contain
        # arbitrary fields; neither can override the recorded host invocation.
        for extra in ({}, {'command': {'runtime': 'bash', 'arguments': ['false'], 'timeout_seconds': 30}}):
            result = {'schema_version': 1, 'state': 'completed', 'returncode': 0, **extra}
            connection.execute('UPDATE workspace_command_runs SET result_json=? WHERE run_id=?',
                               (json.dumps(result).encode(), 'run'))
            before = dict(connection.execute('SELECT * FROM workspace_command_runs WHERE run_id=?', ('run',)).fetchone())
            saved = commands.command_result(fabric.workspace_experiments, fabric, 'project-copy', 'run', principal_id='user')
            assert saved['command'] == EXPECTED
            assert saved['record_sha256'] == commands._record_sha(before)
            after = dict(connection.execute('SELECT * FROM workspace_command_runs WHERE run_id=?', ('run',)).fetchone())
            assert after == before
    finally:
        connection.close()
    assert len(native.calls) == 1


@pytest.mark.parametrize('running', [False, True])
def test_unfinished_receipt_exposes_request_without_claiming_it_executed(tmp_path, monkeypatch, running):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)

    def inspect():
        result = commands.command_result(fabric.workspace_experiments, fabric, 'project-copy', 'run', principal_id='user')
        assert result['command'] == EXPECTED
        assert result['state'] == ('running' if running else 'interrupted')
        assert 'returncode' not in result

    if running:
        native.before_result = inspect
        completed = run(services, context)
        assert completed.ok and completed.result['state'] == 'completed'
    else:
        assert run(services, context).ok
        connection = fabric.workspace_experiments._connect()
        try:
            connection.execute('UPDATE workspace_command_runs SET result_json=NULL WHERE run_id=?', ('run',))
        finally:
            connection.close()
        inspect()
    assert len(native.calls) == 1
