"""Capacity remains exact under concurrency, sparse sequences, replay and rollback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import sqlite3
import threading

import pytest

from agent_rocko.observability import ObservabilityAuthority, ObservabilityError
from tests.foundation.test_observability import _event


def test_below_capacity_does_not_scan_event_count(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'events.sqlite3', max_events=3)
    original = authority._connection

    @contextmanager
    def guarded_connection():
        with original() as db:
            def authorize(action, _arg1, arg2, *_rest):
                if action == sqlite3.SQLITE_FUNCTION and arg2 == 'count':
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            db.set_authorizer(authorize)
            yield db

    authority._connection = guarded_connection
    for index in range(3):
        authority.append(_event(f'e{index}', f'c{index}'))
    authority._connection = original
    with pytest.raises(ObservabilityError, match='capacity'):
        authority.append(_event('overflow', 'overflow'))


def test_sparse_sequence_falls_back_to_exact_count_and_replay_stays_idempotent(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'events.sqlite3', max_events=2)
    first = _event('first', 'first')
    authority.append(first)
    with authority._connection() as db:
        db.execute('UPDATE observability_events SET sequence=100 WHERE sequence=1')
    second = _event('second', 'second')
    result = authority.append(second)
    assert result['sequence'] == 101
    assert authority.append(second) == result
    with pytest.raises(ObservabilityError, match='capacity'):
        authority.append(_event('overflow', 'overflow'))
    with authority._connection() as db:
        db.execute('DELETE FROM observability_events WHERE sequence=100')
    assert authority.append(_event('replacement', 'replacement'))['sequence'] == 102
    assert authority.snapshot()['event_count_total'] == 2


def test_nonpositive_sequences_fail_closed(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'events.sqlite3', max_events=5)
    authority.append(_event('first', 'first'))
    with authority._connection() as db:
        db.execute('UPDATE observability_events SET sequence=0 WHERE sequence=1')
    with pytest.raises(ObservabilityError, match='sequence is invalid'):
        authority.append(_event('second', 'second'))


def test_separate_authorities_cannot_overrun_capacity(tmp_path):
    path = tmp_path / 'events.sqlite3'
    authorities = [ObservabilityAuthority(path, max_events=3) for _ in range(6)]
    barrier = threading.Barrier(len(authorities))
    def append(index):
        barrier.wait(timeout=5)
        try:
            return authorities[index].append(_event(f'e{index}', f'c{index}'))['sequence']
        except ObservabilityError as error:
            assert 'capacity' in str(error)
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(append, range(6)))
    assert sorted(value for value in outcomes if value is not None) == [1, 2, 3]
    assert authorities[0].snapshot()['event_count_total'] == 3


def test_failed_insert_rolls_back_without_consuming_capacity(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'events.sqlite3', max_events=1)
    with authority._connection() as db:
        db.execute("CREATE TRIGGER reject_insert BEFORE INSERT ON observability_events BEGIN SELECT RAISE(ABORT, 'fixture'); END")
    with pytest.raises(sqlite3.IntegrityError, match='fixture'):
        authority.append(_event('first', 'first'))
    with authority._connection() as db:
        db.execute('DROP TRIGGER reject_insert')
    assert authority.append(_event('second', 'second'))['sequence'] == 1
