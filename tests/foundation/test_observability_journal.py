"""Audit journal reuse preserves ownership, atomicity and portable closed copies."""
from pathlib import Path
import shutil
import subprocess
import sys

import agent_rocko.observability as observability
from agent_rocko.observability import (
    MAX_OBSERVABILITY_RETAINED_JOURNAL_BYTES,
    ObservabilityAuthority,
)
from tests.foundation.test_observability_atomic_audit import _authority, _audit


def test_each_short_lived_connection_uses_bounded_persistent_rollback_journal(tmp_path):
    authority = _authority(tmp_path)
    for index in range(2):
        with authority._connection() as db:
            assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'persist'
            assert db.execute('PRAGMA synchronous').fetchone()[0] == 3
            assert db.execute('PRAGMA journal_size_limit').fetchone()[0] == MAX_OBSERVABILITY_RETAINED_JOURNAL_BYTES
            assert not db.in_transaction
        authority.application_service_audit_sink('application-audit')(_audit(f'request-{index}'))
    journal = Path(str(authority.database_path) + '-journal')
    assert 0 < journal.stat().st_size <= MAX_OBSERVABILITY_RETAINED_JOURNAL_BYTES
    with journal.open('rb') as stream:
        assert stream.read(28) == bytes(28)
    assert not Path(str(authority.database_path) + '-wal').exists()
    assert not Path(str(authority.database_path) + '-shm').exists()


def test_closed_committed_database_copy_preserves_event_and_collector(tmp_path):
    authority = _authority(tmp_path)
    authority.application_service_audit_sink('application-audit')(_audit())
    expected_events = authority.query()['events']
    expected_collectors = authority.collectors()
    target = tmp_path / 'restored' / 'telemetry.sqlite3'
    target.parent.mkdir()
    # All authority connections have closed. No live file is copied here.
    shutil.copyfile(authority.database_path, target)
    restored = ObservabilityAuthority(target)
    assert restored.query()['events'] == expected_events
    assert restored.collectors() == expected_collectors
    assert restored.generation() == authority.generation()
    with restored._connection() as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


def test_abrupt_exit_after_commit_preserves_both_event_and_accounting(tmp_path):
    authority = _authority(tmp_path)
    program = '''
import os,sys
sys.path.insert(0,sys.argv[1])
from agent_rocko.observability import ObservabilityAuthority
authority=ObservabilityAuthority(sys.argv[2])
authority.application_service_audit_sink('application-audit')({
    'event_type':'capability.invoke.completed','request_id':'committed-crash',
    'capability_id':'settings.read','principal_id':'qa','transport':'internal',
    'remote':False,'elapsed_ms':2})
os._exit(23)
'''
    child = subprocess.run([sys.executable, '-I', '-B', '-c', program,
        str(Path(observability.__file__).resolve().parents[1]), str(authority.database_path)],
        capture_output=True, text=True, timeout=20)
    assert child.returncode == 23, child.stderr
    recovered = ObservabilityAuthority(authority.database_path)
    assert len(recovered.query()['events']) == 1
    assert recovered.collectors()[0]['accepted_events'] == 1
