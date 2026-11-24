"""Legacy index maintenance is explicit, transactional, bounded and replayable."""
import sqlite3

import pytest

from agent_rocko.observability import OBSERVABILITY_IDENTITY_FIELDS, ObservabilityAuthority
from agent_rocko.observability_maintenance import maintain_identity_indexes
from .test_observability_identity_indexes import _legacy, _raw_state, _assert_indexes


def test_maintenance_preserves_history_collectors_generation_and_cursor_queries(tmp_path):
    authority = _legacy(tmp_path)
    before = _raw_state(authority)
    pages = {field: authority.query(identities={field: 'shared'}, limit=1)
             for field in OBSERVABILITY_IDENTITY_FIELDS}
    result = maintain_identity_indexes(authority.database_path)
    assert len(result['changed_indexes']) == len(OBSERVABILITY_IDENTITY_FIELDS)
    assert not result['already_current'] and result['generation'] == authority.generation()
    assert _raw_state(authority) == before
    _assert_indexes(authority)
    for field, first in pages.items():
        assert authority.query(identities={field: 'shared'}, limit=1) == first
        second = authority.query(identities={field: 'shared'}, after_sequence=first['next_sequence'], limit=1)
        assert second['events'][0]['event_id'] == 'event-1' and not second['has_more']
    assert maintain_identity_indexes(authority.database_path)['already_current']
    assert _raw_state(ObservabilityAuthority(authority.database_path)) == before


@pytest.mark.parametrize('failure', ['create', 'timeout'])
def test_mid_rebuild_failure_rolls_back_all_indexes_and_rows(tmp_path, monkeypatch, failure):
    authority = _legacy(tmp_path)
    before = _raw_state(authority)
    original = sqlite3.connect
    clock = [0]

    def connect(*args, **kwargs):
        connection = original(*args, **kwargs)
        if failure == 'create':
            connection.set_authorizer(lambda action, name, *unused:
                sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_INDEX and
                name == 'observability_events_trace_id' else sqlite3.SQLITE_OK)
        else:
            def trace(sql):
                if sql.startswith('CREATE INDEX observability_events_request_id'):
                    clock[0] = 121
            connection.set_trace_callback(trace)
        return connection

    with monkeypatch.context() as patch:
        patch.setattr('agent_rocko.observability_maintenance.sqlite3.connect', connect)
        patch.setattr('agent_rocko.observability_maintenance.time.monotonic', lambda: clock[0])
        with pytest.raises((sqlite3.DatabaseError, TimeoutError)):
            maintain_identity_indexes(authority.database_path)
    _assert_indexes(authority, partial=False)
    assert _raw_state(authority) == before


def test_unknown_index_definition_is_rejected_without_changes(tmp_path):
    authority = _legacy(tmp_path)
    with authority._connection() as connection:
        connection.execute('DROP INDEX observability_events_trace_id')
        connection.execute('CREATE INDEX observability_events_trace_id ON observability_events(trace_id)')
    before = _raw_state(authority)
    with pytest.raises(ValueError, match='unrecognized telemetry index'):
        maintain_identity_indexes(authority.database_path)
    with authority._connection() as connection:
        assert all(not row[4] for row in connection.execute('PRAGMA index_list(observability_events)'))
    assert _raw_state(authority) == before


def test_maintenance_does_not_create_missing_databases_or_migrate_on_open(tmp_path):
    path = tmp_path / 'missing.sqlite3'
    with pytest.raises(FileNotFoundError):
        maintain_identity_indexes(path)
    assert not path.exists()
    authority = _legacy(tmp_path)
    _assert_indexes(ObservabilityAuthority(authority.database_path), partial=False)


def test_busy_database_is_unchanged_and_lock_wait_is_bounded(tmp_path):
    authority = _legacy(tmp_path)
    before = _raw_state(authority)
    with authority._connection() as reader:
        reader.execute('BEGIN')
        reader.execute('SELECT generation FROM observability_meta').fetchone()
        with pytest.raises(sqlite3.OperationalError, match='locked'):
            maintain_identity_indexes(authority.database_path, timeout_seconds=1)
        reader.execute('ROLLBACK')
    _assert_indexes(authority, partial=False)
    assert _raw_state(authority) == before
