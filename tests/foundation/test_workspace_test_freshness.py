"""Historical tests cannot stand in for tests of newly repaired source."""
import json

import pytest

from agent_rocko import workspace_commands as commands
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority
from agent_rocko.workspace_file_edits import read_file, write_file
from .test_workspace_commands import fixture, run


def changes(services, context):
    result = services.invoke('workspaces.read', context, {
        'action': 'experiment_changes', 'experiment_id': 'project-copy'})
    assert result.ok, result
    return result.as_dict()['result']['test_evidence']


def test_repaired_source_requires_fresh_receipt_without_reexecuting_old_id(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    authority = fabric.workspace_experiments
    admitted = []
    context = ApplicationServiceContext('run', context.principal,
                                        operation_id='test-operation', mediated_workload_id='checks',
                                        mediated_lease_id='test-lease', mediated_fencing_token=1,
                                        admit_workspace_run=lambda: admitted.append(True))
    old = run(services, context).as_dict()['result']
    current = changes(services, context)
    assert current['source_sha256'] == old['source_sha256']
    assert current['matching_runs'][0]['record_sha256'] == old['record_sha256']
    # A file digest is never comparable to the whole-copy manifest digest.
    file = read_file(authority, fabric, 'project-copy', 'pyproject.toml', principal_id='user')
    assert file['sha256'] != old['source_sha256']
    identity = old['source_evidence']
    assert identity['source_sha256_kind'] == 'workspace_file_manifest'
    assert 'not a single file' in identity['source_sha256_meaning']
    check = identity['current_source_check']
    checked = services.invoke(check['capability_id'], context, check['request'])
    assert checked.ok
    assert checked.result['test_evidence']['matching_runs'][0]['run_id'] == old['run_id']
    assert len(native.calls) == len(admitted) == 1
    assert old['source_evidence']['current_source_checked'] is False
    assert old['source_evidence']['scope'] == 'new_run_attempt'
    assert old['source_evidence']['source_observation'] == 'before_execution_admission'
    assert old['source_evidence']['post_execution_scan'] is False
    before = read_file(authority, fabric, 'project-copy', 'pyproject.toml', principal_id='user')
    write_file(authority, fabric, 'project-copy', 'pyproject.toml', principal_id='user',
               expected_sha256=before['sha256'], content=before['content'] + '\n# repair\n')
    repaired = changes(services, context)
    assert repaired['source_sha256'] != old['source_sha256']
    assert repaired['matching_run_count'] == 0 and repaired['matching_runs'] == []
    replay = run(services, context).result
    historical = commands.command_result(authority, fabric, 'project-copy', 'run', principal_id='user')
    assert replay['replayed'] and len(native.calls) == len(admitted) == 1
    for result in (replay, historical):
        assert result['record_sha256'] == old['record_sha256']
        assert result['source_sha256'] == old['source_sha256']
        assert result['source_evidence']['current_source_checked'] is False
        assert result['source_evidence']['scope'] == 'recorded_execution_only'
        assert result['source_evidence']['source_sha256_kind'] == 'workspace_file_manifest'
        assert result['source_evidence']['current_source_check'] == check
    fresh = run(services, context, ident='repair-check').result
    after = changes(services, context)
    assert fresh['source_sha256'] == repaired['source_sha256'] == after['source_sha256']
    assert [r['run_id'] for r in after['matching_runs']] == ['repair-check']
    assert len(native.calls) == len(admitted) == 2


def test_evidence_reuses_scan_is_bounded_and_keeps_failed_results(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    native.returncode = 1
    failed = run(services, context).result
    authority = fabric.workspace_experiments
    connection = authority._connect()
    try:
        original = connection.execute('SELECT * FROM workspace_command_runs WHERE run_id=?', ('run',)).fetchone()
        for i in range(10):
            request = json.loads(original['request_json'])
            request['run_id'] = 'saved-' + str(i)
            result = json.loads(original['result_json'])
            result['run_id'] = request['run_id']
            connection.execute('INSERT INTO workspace_command_runs VALUES(?,?,?,?,?)',
                               (request['run_id'], 'project-copy', json.dumps(request).encode(), json.dumps(result).encode(), None))
        # A same-digest record from a different copy must never be returned.
        connection.execute('INSERT INTO workspace_command_runs VALUES(?,?,?,?,?)',
                           ('other-copy-run', 'other-copy', original['request_json'], original['result_json'], None))
    finally:
        connection.close()
    scan = WorkspaceExperimentAuthority._scan
    scans = []
    def counted(self, *args, **kwargs):
        scans.append(True)
        return scan(self, *args, **kwargs)
    monkeypatch.setattr(WorkspaceExperimentAuthority, '_scan', counted)
    evidence = changes(services, context)
    assert len(scans) == 1 and len(native.calls) == 1
    assert evidence['source_sha256'] == failed['source_sha256']
    assert evidence['retained_run_count'] == evidence['matching_run_count'] == 11
    assert len(evidence['matching_runs']) == evidence['limit'] == 8
    assert evidence['matching_runs'][0]['run_id'] == 'saved-9'
    assert all(r['state'] == 'failed' and r['returncode'] == 1 for r in evidence['matching_runs'])
    denied = services.invoke('workspaces.read', ApplicationServiceContext('other',
        ApplicationPrincipal.internal('stranger', ('workspaces:read',))), {
            'action': 'experiment_changes', 'experiment_id': 'project-copy'})
    assert denied.status == 403 and len(scans) == 1


def test_legacy_unfinished_and_modified_source_receipts_do_not_match(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    first = run(services, context).as_dict()['result']
    connection = fabric.workspace_experiments._connect()
    try:
        for result in (None, {'state': 'completed', 'returncode': 0},
                       {**first, 'source_modified': True}):
            connection.execute('UPDATE workspace_command_runs SET result_json=? WHERE run_id=?',
                               (None if result is None else json.dumps(result).encode(), 'run'))
            evidence = changes(services, context)
            assert evidence['retained_run_count'] == 1
            assert evidence['matching_run_count'] == 0
    finally:
        connection.close()


def test_cancelled_changes_do_not_read_test_history(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(commands, '_current_test_evidence',
                        lambda *args: pytest.fail('Cancelled scan must not reach receipt lookup'))
    with pytest.raises(commands.WorkspaceExperimentCancellationError):
        commands.compare_changes(fabric.workspace_experiments, fabric, 'project-copy',
                                 principal_id='user', cancel_check=lambda: True)
