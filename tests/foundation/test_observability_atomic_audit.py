"""Durable audit events and collector accounting form one atomic update."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from agent_rocko.observability import CollectorDefinition, ObservabilityAuthority, ObservabilityError
import agent_rocko.observability as observability


def _authority(tmp_path, *, register=True, max_events=100):
    authority = ObservabilityAuthority(tmp_path/'telemetry.sqlite3',max_events=max_events)
    if register:
        authority.register_collector(CollectorDefinition(
            'application-audit','1.0.0',('operation',),'live',60_000_000_000,1000,'application.audit'))
    return authority


def _audit(request='request-1'):
    return {'event_type':'capability.invoke.completed','request_id':request,
            'capability_id':'settings.read','principal_id':'qa','transport':'internal',
            'remote':False,'elapsed_ms':2}


def test_audit_and_collector_commit_together(tmp_path):
    authority = _authority(tmp_path)
    statements = []
    original = authority._connection
    @contextmanager
    def traced():
        with original() as connection:
            connection.set_trace_callback(statements.append)
            yield connection
    authority._connection = traced
    authority.application_service_audit_sink('application-audit')(_audit())
    assert statements.count('COMMIT') == 1
    assert statements.count('BEGIN IMMEDIATE') == 1
    restored = ObservabilityAuthority(authority.database_path)
    assert len(restored.query()['events']) == 1
    collector = restored.collectors()[0]
    assert collector['accepted_events'] == 1 and collector['state'] == 'healthy'
    assert collector['last_success_ns'] == restored.query()['events'][0]['observed_at_ns']


def test_collector_update_failure_rolls_back_event_and_reports_rejection(tmp_path):
    authority = _authority(tmp_path)
    with authority._connection() as db:
        db.execute("CREATE TRIGGER fail_health BEFORE UPDATE ON observability_collectors "
                   "WHEN NEW.state='healthy' BEGIN SELECT RAISE(ABORT,'health-write-failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match='health-write-failed'):
        authority.application_service_audit_sink('application-audit')(_audit())
    with authority._connection() as db:  # The injected fault goes: a reopen refuses foreign triggers (276f688).
        db.execute("DROP TRIGGER fail_health")
    restored = ObservabilityAuthority(authority.database_path)
    assert restored.query()['events'] == []
    collector = restored.collectors()[0]
    assert collector['accepted_events'] == 0 and collector['rejected_events'] == 1
    assert collector['state'] == 'failed'


def test_unregistered_collector_cannot_leave_an_orphan_audit(tmp_path):
    authority = _authority(tmp_path,register=False)
    with pytest.raises(KeyError,match='collector is not registered'):
        authority.application_service_audit_sink('application-audit')(_audit())
    assert authority.query()['events'] == []


def test_failure_reporting_never_replaces_original_storage_error(tmp_path):
    authority = _authority(tmp_path)
    with authority._connection() as db:
        db.execute("CREATE TRIGGER fail_event BEFORE INSERT ON observability_events "
                   "BEGIN SELECT RAISE(ABORT,'event-write-failed'); END")
        db.execute("CREATE TRIGGER fail_health BEFORE UPDATE ON observability_collectors "
                   "BEGIN SELECT RAISE(ABORT,'secondary-health-failure'); END")
    with pytest.raises(sqlite3.IntegrityError,match='event-write-failed') as caught:
        authority.application_service_audit_sink('application-audit')(_audit())
    assert 'secondary-health-failure' not in str(caught.value)
    assert authority.query()['events'] == []


def test_separate_collectors_share_capacity_without_partial_acceptance(tmp_path):
    first = _authority(tmp_path,max_events=3)
    authorities = [ObservabilityAuthority(first.database_path,max_events=3) for _ in range(6)]
    def write(index):
        try:
            authorities[index].application_service_audit_sink('application-audit')(_audit(f'concurrent-{index}'))
            return True
        except ObservabilityError as error:
            assert 'capacity' in str(error)
            return False
    with ThreadPoolExecutor(max_workers=6) as pool:
        accepted = sum(pool.map(write,range(6)))
    for authority in authorities:
        authority.flush_capacity_refusals(force=True)
    assert accepted == len(first.query()['events']) == 3
    collector = first.collectors()[0]
    assert collector['accepted_events'] == 3 and collector['rejected_events'] == 3


def test_exact_audit_replay_does_not_increment_collector(tmp_path):
    # Each sink delivery carries its own cursor nonce, so an exact replay is the same event appended again.
    authority = _authority(tmp_path)
    appended, append = [], authority._append
    def keep(event, **kwargs):
        appended.append((event, kwargs))
        return append(event, **kwargs)
    authority._append = keep
    authority.application_service_audit_sink('application-audit')(_audit())
    event, kwargs = appended[0]
    assert kwargs == {'record_collection': True}
    append(event, **kwargs)
    assert len(authority.query()['events']) == 1
    assert authority.collectors()[0]['accepted_events'] == 1


def test_process_exit_between_event_and_collector_recovers_neither_half(tmp_path):
    authority = _authority(tmp_path)
    program = '''
import os, sys
from contextlib import contextmanager
sys.path.insert(0, sys.argv[1])
from agent_rocko.observability import ObservabilityAuthority
authority = ObservabilityAuthority(sys.argv[2])
original = authority._connection
def before_update(sql):
    if sql.startswith("UPDATE observability_collectors") and "'healthy'" in sql:
        os._exit(23)
@contextmanager
def interrupted():
    with original() as db:
        db.set_trace_callback(before_update)
        yield db
authority._connection = interrupted
authority.application_service_audit_sink('application-audit')({
    'event_type':'capability.invoke.completed','request_id':'crash-audit',
    'capability_id':'settings.read','principal_id':'qa','transport':'internal',
    'remote':False,'elapsed_ms':2})
raise AssertionError('Did not reach controlled process-exit boundary')
'''
    child = subprocess.run([sys.executable,'-I','-B','-c',program,
                            str(Path(observability.__file__).resolve().parents[1]),
                            str(authority.database_path)],capture_output=True,text=True,timeout=20)
    assert child.returncode == 23, child.stderr
    recovered = ObservabilityAuthority(authority.database_path)
    assert recovered.query()['events'] == []
    assert recovered.collectors()[0]['accepted_events'] == 0
