"""New stores omit NULL index entries; startup preserves existing indexes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import sqlite3

import pytest

from agent_rocko.observability import (
    OBSERVABILITY_IDENTITY_FIELDS, CollectorDefinition, ObservabilityAuthority, ObservabilityError,
)
from .test_observability import _event


def _legacy(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'legacy.sqlite3')
    authority.register_collector(CollectorDefinition('test-collector', '1.0.0', ('metering',),
        'live', 60_000_000_000, 1000, 'test.observations'))
    for index in range(2):
        authority.append(_event(f'event-{index}', f'cursor-{index}',
                                identities={field:'shared' for field in OBSERVABILITY_IDENTITY_FIELDS}))
    authority.append(_event('sparse', 'sparse'))
    with authority._connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        for field in OBSERVABILITY_IDENTITY_FIELDS:
            name = 'observability_events_' + field
            connection.execute(f'DROP INDEX {name}')
            connection.execute(f'CREATE INDEX {name} ON observability_events({field},sequence)')
        connection.execute('PRAGMA user_version=1')
        connection.execute('COMMIT')
    return authority


def _raw_state(authority):
    with authority._connection() as connection:
        return {table:[tuple(row) for row in connection.execute(f'SELECT * FROM {table}')]
                for table in ('observability_meta', 'observability_events', 'observability_collectors')}


def _assert_indexes(authority, *, partial=True):
    with authority._connection() as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 1
        indexes = {row[1]:bool(row[4]) for row in connection.execute('PRAGMA index_list(observability_events)')}
        for field in OBSERVABILITY_IDENTITY_FIELDS:
            name = 'observability_events_' + field
            assert indexes[name] is partial
            plan = connection.execute(f'EXPLAIN QUERY PLAN SELECT sequence FROM observability_events WHERE {field}=? AND sequence>? ORDER BY sequence LIMIT ?', ('shared',0,1)).fetchall()
            assert any(name in row[3] for row in plan)
        assert connection.execute('PRAGMA quick_check').fetchone()[0] == 'ok'


def test_new_store_omits_nulls_from_every_identity_index(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'new.sqlite3')
    _assert_indexes(authority)
    # Older builds use these same names and must retain partial indexes.
    with authority._connection() as connection:
        for field in OBSERVABILITY_IDENTITY_FIELDS:
            connection.execute(f'CREATE INDEX IF NOT EXISTS observability_events_{field} ON observability_events({field},sequence)')
    _assert_indexes(authority)


def test_legacy_reopen_preserves_indexes_content_generation_and_pagination(tmp_path):
    old = _legacy(tmp_path)
    raw = _raw_state(old)
    before = {field:old.query(identities={field:'shared'},limit=1) for field in OBSERVABILITY_IDENTITY_FIELDS}
    restored = ObservabilityAuthority(old.database_path)
    assert _raw_state(restored) == raw
    _assert_indexes(restored, partial=False)
    for field in OBSERVABILITY_IDENTITY_FIELDS:
        first = restored.query(identities={field:'shared'},limit=1)
        assert first == before[field] and first['has_more']
        second = restored.query(identities={field:'shared'},after_sequence=first['next_sequence'],limit=1)
        assert not second['has_more'] and second['events'][0]['event_id'] == 'event-1'
    saved = restored.append(_event('after', 'after'))
    assert saved['sequence'] == 4
    assert len(restored.query()['events']) == 4
    reopened = ObservabilityAuthority(old.database_path)
    _assert_indexes(reopened, partial=False)
    assert _raw_state(reopened) == _raw_state(restored)


def test_index_creation_failure_rolls_back_schema_and_all_content(tmp_path, monkeypatch):
    database = tmp_path / 'failed-create.sqlite3'
    original = ObservabilityAuthority._connection

    @contextmanager
    def rejecting(authority):
        with original(authority) as connection:
            connection.set_authorizer(lambda action,name,*unused:
                sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_INDEX and name == 'observability_events_trace_id'
                else sqlite3.SQLITE_OK)
            yield connection

    with monkeypatch.context() as patch:
        patch.setattr(ObservabilityAuthority, '_connection', rejecting)
        with pytest.raises(sqlite3.DatabaseError, match='not authorized'):
            ObservabilityAuthority(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 0
        assert connection.execute('SELECT name FROM sqlite_master').fetchall() == []
    _assert_indexes(ObservabilityAuthority(database))


def test_concurrent_openers_never_rebuild_legacy_indexes(tmp_path, monkeypatch):
    old = _legacy(tmp_path)
    raw = _raw_state(old)
    original = sqlite3.connect
    drops = []

    def traced(*args, **kwargs):
        connection = original(*args, **kwargs)
        connection.set_trace_callback(lambda sql: drops.append(sql) if sql.startswith('DROP INDEX') else None)
        return connection

    monkeypatch.setattr(sqlite3, 'connect', traced)
    with ThreadPoolExecutor(max_workers=2) as pool:
        restored = list(pool.map(lambda _: ObservabilityAuthority(old.database_path), range(2)))
    assert not drops
    for authority in restored:
        assert _raw_state(authority) == raw
        _assert_indexes(authority, partial=False)


def test_unknown_schema_is_rejected_without_changing_saved_state(tmp_path):
    authority = _legacy(tmp_path)
    raw = _raw_state(authority)
    with authority._connection() as connection:
        connection.execute('PRAGMA user_version=99')
    with pytest.raises(ObservabilityError, match='schema is unsupported'):
        ObservabilityAuthority(authority.database_path)
    assert _raw_state(authority) == raw
    with authority._connection() as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 99
