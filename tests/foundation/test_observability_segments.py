"""Small retained-history fixtures cover rollover, search, bounds and interruption."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading

import pytest

import agent_rocko.observability as module
from agent_rocko.observability import ObservabilityAuthority, ObservabilityConflict, ObservabilityError
from tests.foundation.test_observability import _event
from tests.foundation.test_observability_atomic_audit import _audit


def authority(path, **options):
    return ObservabilityAuthority(path, max_events=2, max_segments=3, **options)


def test_rollover_keeps_global_cursor_identity_search_and_summaries(tmp_path):
    store = authority(tmp_path / 'events.sqlite3')
    generation = store.generation()
    events = [_event(f'e{i}', f'c{i}', observed_at_ns=100+i,
                     identities={'operation_id': f'op-{i % 2}'}) for i in range(5)]
    results = [store.append(event) for event in events]
    assert [row['sequence'] for row in results] == [1, 2, 3, 4, 5]
    assert store.generation() == generation
    first = store.query(limit=3)
    assert first['events'] == results[:3] and first['has_more']
    second = store.query(after_sequence=first['next_sequence'], limit=3)
    assert second['events'] == results[3:] and not second['has_more']
    assert store.query(identities={'operation_id': 'op-0'})['events'] == results[::2]
    assert store.query(since_ns=101, until_ns=103)['events'] == results[1:4]
    assert store.append(events[0]) == results[0]
    assert store.append(events[-1]) == results[-1]
    with pytest.raises(ObservabilityConflict):
        store.append(replace(events[0], outcome='failed'))
    snapshot = store.snapshot(since_ns=1)
    assert snapshot['event_count_total'] == snapshot['events_scanned'] == 5
    assert snapshot['by_domain_and_outcome'] == {'metering': {'completed': 5}}
    assert snapshot['storage']['segment_count'] == 3
    restored = authority(store.database_path)
    assert restored.query()['events'] == results


def test_no_history_copy_and_closed_directory_is_portable(tmp_path):
    source = tmp_path / 'original'
    source.mkdir()
    store = authority(source / 'events.sqlite3')
    for i in range(5):
        store.append(_event(f'e{i}', f'c{i}'))
    with store._connection() as db:
        assert db.execute('SELECT COUNT(*) FROM observability_events').fetchone()[0] == 2
        assert db.execute('PRAGMA user_version').fetchone()[0] == 2
    expected_query = store.query()
    expected_generation = store.generation()
    store.close()
    filter_thread = getattr(store, '_frozen_filter_thread', None)
    if filter_thread is not None:
        filter_thread.join(timeout=5)
    destination = tmp_path / 'moved'
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns('*.idfilter.*.tmp'))
    relocated = authority(destination / 'events.sqlite3')
    assert relocated.query() == expected_query
    assert relocated.generation() == expected_generation


def test_missing_or_unrelated_archive_never_yields_partial_success(tmp_path):
    store = authority(tmp_path / 'events.sqlite3')
    for i in range(3):
        store.append(_event(f'e{i}', f'c{i}'))
    segment = store._segments.path_for(1)
    moved = segment.with_suffix('.saved')
    segment.rename(moved)
    with pytest.raises((ObservabilityError, FileNotFoundError)):
        store.query(after_sequence=1000)
    assert not segment.exists()
    segment.write_bytes(moved.read_bytes())
    with sqlite3.connect(segment) as db:
        db.execute("UPDATE segment_identity SET generation='wrong-generation'")
    with pytest.raises(ObservabilityError, match='identity'):
        store.append(_event('next', 'next'))


def test_aggregate_budget_rolls_back_and_duplicates_remain_readable_at_capacity(tmp_path):
    store = authority(tmp_path / 'events.sqlite3')
    events = [_event(f'e{i}', f'c{i}') for i in range(6)]
    results = [store.append(event) for event in events]
    assert store.storage()['capacity_pressure'] == 'exhausted'
    with pytest.raises(ObservabilityError, match='capacity'):
        store.append(_event('overflow', 'overflow'))
    assert store.append(events[0]) == results[0]
    small = authority(tmp_path / 'small.sqlite3', max_database_bytes=8192)
    with pytest.raises(ObservabilityError, match='storage budget'):
        small.append(_event('overflow', 'overflow'))
    assert small.query()['events'] == []


def test_storage_warning_uses_no_history_count_or_payload_scan(tmp_path):
    store = ObservabilityAuthority(tmp_path / 'events.sqlite3', max_events=5, max_segments=1)
    for i in range(4):
        store.append(_event(f'e{i}', f'c{i}'))
    original = store._connection
    @contextmanager
    def protected():
        with original() as db:
            def authorize(action, _arg1, arg2, *_rest):
                if action == sqlite3.SQLITE_FUNCTION and arg2 == 'count':
                    return sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_READ and arg2 == 'event_json':
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            db.set_authorizer(authorize)
            yield db
    store._connection = protected
    assert store.storage()['capacity_pressure'] == 'warning'


def test_legacy_byte_rollover_does_not_scan_or_copy_history(tmp_path, monkeypatch):
    path = tmp_path / 'events.sqlite3'
    original = ObservabilityAuthority(path)
    prior = original.append(_event('legacy', 'legacy'))
    store = ObservabilityAuthority(path, max_events=2, max_segments=3,
                                   max_segment_bytes=path.stat().st_size - 4096)
    def no_scan(_db):
        raise AssertionError('A file already over the byte target needs no COUNT')
    monkeypatch.setattr(store, '_event_capacity_exhausted', no_scan)
    current = store.append(_event('next', 'next'))
    assert current['sequence'] == 2
    assert store.storage()['segment_count'] == 2
    assert store.query()['events'] == [prior, current]


def test_aggregate_budget_refuses_new_segment_without_partial_registration(tmp_path):
    path = tmp_path / 'events.sqlite3'
    original = authority(path)
    original.append(_event('one', 'one'))
    original.append(_event('two', 'two'))
    store = authority(path, max_database_bytes=path.stat().st_size + 4096)
    with pytest.raises(ObservabilityError, match='storage budget'):
        store.append(_event('three', 'three'))
    assert len(store.query()['events']) == 2
    with store._connection() as db:
        assert db.execute('SELECT COUNT(*) FROM observability_segments').fetchone()[0] == 0
        assert db.execute('PRAGMA user_version').fetchone()[0] == 1


def test_simultaneous_writers_roll_over_once_and_retain_all_records(tmp_path):
    path = tmp_path / 'events.sqlite3'
    stores = [authority(path) for _ in range(6)]
    barrier = threading.Barrier(len(stores))
    def append(index):
        barrier.wait(timeout=5)
        return stores[index].append(_event(f'e{index}', f'c{index}'))['sequence']
    with ThreadPoolExecutor(max_workers=6) as executor:
        assert sorted(executor.map(append, range(6))) == list(range(1, 7))
    assert stores[0].snapshot(since_ns=1)['event_count_total'] == 6


@pytest.mark.parametrize('boundary', ['before_commit', 'after_commit'])
def test_process_exit_recovers_segment_registration_event_and_collector_together(tmp_path, boundary):
    from agent_rocko.observability import CollectorDefinition
    store = authority(tmp_path / 'events.sqlite3')
    store.register_collector(CollectorDefinition('application-audit', '1.0.0', ('operation',),
                             'live', 60_000_000_000, 1000, 'application.audit'))
    sink = store.application_service_audit_sink('application-audit')
    sink(_audit('before-1'))
    sink(_audit('before-2'))
    program = '''
import os,sys
from contextlib import contextmanager
sys.path.insert(0,sys.argv[1])
from agent_rocko.observability import ObservabilityAuthority
store=ObservabilityAuthority(sys.argv[2],max_events=2,max_segments=3)
original=store._connection
attach=store._segments._attach
def spill_segment(db,number):
    schema=attach(db,number)
    db.execute(f'PRAGMA {schema}.cache_size=1')
    db.execute(f'PRAGMA {schema}.cache_spill=1')
    return schema
store._segments._attach=spill_segment
@contextmanager
def interrupted():
    with original() as db:
        db.execute('PRAGMA main.cache_size=1')
        db.execute('PRAGMA main.cache_spill=1')
        def trace(sql):
            if sys.argv[3]=='before_commit' and sql=='COMMIT':
                os._exit(23)
        db.set_trace_callback(trace)
        yield db
store._connection=interrupted
store.application_service_audit_sink('application-audit')({
  'event_type':'capability.invoke.completed','request_id':'crash-event',
  'capability_id':'settings.read','principal_id':'qa','transport':'internal',
  'remote':False,'elapsed_ms':2})
os._exit(23)
'''
    child = subprocess.run([sys.executable, '-I', '-B', '-c', program,
                            str(Path(module.__file__).resolve().parents[1]), str(store.database_path), boundary],
                           capture_output=True, text=True, timeout=20)
    assert child.returncode == 23, child.stderr
    assert store._segments.path_for(1).stat().st_size > 0, 'Fixture must spill pages before exit'
    recovered = authority(store.database_path)
    expected = 2 if boundary == 'before_commit' else 3
    assert len(recovered.query()['events']) == expected
    assert recovered.collectors()[0]['accepted_events'] == expected
    if boundary == 'before_commit':
        recovered.application_service_audit_sink('application-audit')(_audit('retry'))
        assert len(recovered.query()['events']) == 3
        assert recovered.collectors()[0]['accepted_events'] == 3


def test_rollover_refuses_populated_unregistered_file_without_overwriting(tmp_path):
    store = authority(tmp_path / 'events.sqlite3')
    store.append(_event('one', 'one'))
    store.append(_event('two', 'two'))
    segment = store._segments.path_for(1)
    with sqlite3.connect(segment) as db:
        db.execute('CREATE TABLE unrelated(value TEXT)')
        db.execute("INSERT INTO unrelated VALUES ('keep')")
    with pytest.raises(ObservabilityError, match='not empty'):
        store.append(_event('three', 'three'))
    with sqlite3.connect(segment) as db:
        assert db.execute('SELECT value FROM unrelated').fetchone()[0] == 'keep'
    assert len(store.query()['events']) == 2
