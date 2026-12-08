"""Slow append diagnostics identify storage stages without changing durability."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import sqlite3

import pytest

from agent_rocko.observability import (
    APPLICATION_AUDIT_COLLECTOR_ID,
    ObservabilityAuthority,
    register_product_observability_collectors,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from tests.foundation.test_observability import _event
from tests.foundation.test_observability_atomic_audit import _audit


def authority_with_clock(tmp_path, monkeypatch, delayed_statement):
    log = OperationDebugLog(tmp_path / 'logs')
    authority = ObservabilityAuthority(tmp_path / 'telemetry.sqlite3', operation_log=log)
    register_product_observability_collectors(
        authority, host_resources_available=False, global_broker_available=False,
    )
    log.add_record_sink(authority.operation_log_event_sink())
    now = [0]
    monkeypatch.setattr('agent_rocko.observability.time.monotonic_ns', lambda: now[0])
    original = authority._connection

    @contextmanager
    def traced():
        with original() as connection:
            def trace(statement):
                if delayed_statement and statement.startswith(delayed_statement):
                    now[0] += 300_000_000
            connection.set_trace_callback(trace)
            yield connection

    authority._connection = traced
    return authority, log, now


@pytest.mark.parametrize(('statement', 'stage'), [
    ('BEGIN IMMEDIATE', 'transaction'),
    ('INSERT INTO main.observability_events', 'insert'),
    ('UPDATE observability_collectors', 'collector_update'),
    ('COMMIT', 'commit'),
])
def test_slow_stage_is_reported_without_recursive_collection(tmp_path, monkeypatch, statement, stage):
    authority, log, _ = authority_with_clock(tmp_path, monkeypatch, statement)
    authority.application_service_audit_sink(APPLICATION_AUDIT_COLLECTOR_ID)(_audit())
    records = [json.loads(line) for line in log.path.read_text(encoding='utf-8').splitlines()]
    assert len(records) == 1
    record = records[0]
    assert record['event_type'] == 'observability.append.slow'
    assert record['outcome'] == 'observed'
    assert record['details']['completed'] is True
    assert record['details']['stages_ms'][stage] == record['duration_ms'] == 300
    assert record['correlation'] == {'request_id': 'request-1'}
    assert 'principal_id' not in record['details']
    # The diagnostic must not itself become another incident or telemetry event.
    assert len(authority.query()['events']) == 1
    assert next(c for c in authority.collectors() if c['collector_id'] == APPLICATION_AUDIT_COLLECTOR_ID)['accepted_events'] == 1


def test_active_segment_duplicate_is_timed_on_the_insert_conflict_path(tmp_path, monkeypatch):
    # W10: no pre-insert lookup runs on the active segment; its UNIQUE indexes reject a
    # stored identity and only then is the row read back, timed as duplicate_lookup.
    authority, log, _ = authority_with_clock(
        tmp_path, monkeypatch, 'SELECT * FROM main.observability_events WHERE event_id=')
    event = _event('w10-dup', 'w10-dup-c')
    stored = authority.append(event)
    assert not log.path.exists()  # The happy path ran no identity lookup at all.
    authority._recent_identities.clear()
    assert authority.append(event) == stored  # Exact replay, found via IntegrityError.
    records = [json.loads(line) for line in log.path.read_text(encoding='utf-8').splitlines()]
    assert len(records) == 1
    stages = records[0]['details']['stages_ms']
    assert records[0]['details']['completed'] is True
    # duplicate_lookup is entered before and after the INSERT; both spans are summed.
    assert stages['duplicate_lookup'] == records[0]['duration_ms'] == 300
    assert [row['event_id'] for row in authority.query()['events']] == ['w10-dup']


def test_fast_append_creates_no_diagnostic(tmp_path, monkeypatch):
    authority, log, _ = authority_with_clock(tmp_path, monkeypatch, None)
    authority.application_service_audit_sink(APPLICATION_AUDIT_COLLECTOR_ID)(_audit())
    assert not log.path.exists()
    assert len(authority.query()['events']) == 1


def test_lock_wait_is_measured_and_diagnostic_runs_after_release(tmp_path, monkeypatch):
    authority, log, now = authority_with_clock(tmp_path, monkeypatch, None)
    lock = authority._lock

    @contextmanager
    def delayed_lock():
        with lock:
            now[0] += 300_000_000
            yield

    authority._lock = delayed_lock()
    records = []

    def emit(**record):
        def acquire_elsewhere():
            acquired = lock.acquire(timeout=1)
            if acquired:
                lock.release()
            return acquired
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(acquire_elsewhere).result(timeout=2)
        with sqlite3.connect(authority.database_path, timeout=0) as connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.rollback()
        records.append(record)

    monkeypatch.setattr(log, 'emit', emit)
    authority.application_service_audit_sink(APPLICATION_AUDIT_COLLECTOR_ID)(_audit())
    assert len(records) == 1
    assert records[0]['details']['stages_ms']['lock'] == 300
    assert records[0]['durable'] is False


@pytest.mark.parametrize('storage_failure', [False, True])
def test_broken_diagnostic_preserves_commit_or_original_storage_failure(tmp_path, monkeypatch, storage_failure):
    authority, log, _ = authority_with_clock(tmp_path, monkeypatch, 'INSERT INTO observability_events')
    if storage_failure:
        with authority._connection() as connection:
            connection.execute("CREATE TRIGGER reject_event BEFORE INSERT ON observability_events "
                               "BEGIN SELECT RAISE(ABORT,'original-storage-error'); END")

    def fail(**_kwargs):
        raise RuntimeError('secondary-diagnostic-error')

    monkeypatch.setattr(log, 'emit', fail)
    sink = authority.application_service_audit_sink(APPLICATION_AUDIT_COLLECTOR_ID)
    if storage_failure:
        with pytest.raises(sqlite3.IntegrityError, match='original-storage-error'):
            sink(_audit())
    else:
        sink(_audit())
    assert len(authority.query()['events']) == (0 if storage_failure else 1)
