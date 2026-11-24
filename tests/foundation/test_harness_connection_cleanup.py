"""Failed SQLite setup must release its connection before propagating the cause."""
import sqlite3

import pytest

from agent_rocko.harness_event_store import HarnessEventStore, HarnessEventStoreError
from agent_rocko.historical_archive import HistoricalArchiveIndex
from agent_rocko.observability import ObservabilityAuthority


@pytest.mark.parametrize(('store_type', 'statement'), [
    (ObservabilityAuthority, 'PRAGMA busy_timeout=5000'),
    (ObservabilityAuthority, 'PRAGMA trusted_schema=OFF'),
    (ObservabilityAuthority, 'PRAGMA synchronous=EXTRA'),
    (HarnessEventStore, 'PRAGMA busy_timeout=5000'),
    (HarnessEventStore, 'PRAGMA journal_mode=WAL'),
    (HarnessEventStore, 'PRAGMA journal_size_limit=67108864'),
    (HarnessEventStore, 'PRAGMA synchronous=FULL'),
    (HarnessEventStore, 'PRAGMA foreign_keys=ON'),
    (HarnessEventStore, 'PRAGMA trusted_schema=OFF'),
    (HistoricalArchiveIndex, 'PRAGMA busy_timeout=5000'),
    (HistoricalArchiveIndex, 'PRAGMA foreign_keys=ON'),
])
@pytest.mark.parametrize('failure_type', [sqlite3.OperationalError, KeyboardInterrupt])
def test_setup_failure_closes_connection_and_preserves_cause(tmp_path, monkeypatch, store_type, statement, failure_type):
    failure = failure_type('injected-setup-failure')
    closed = []

    class Connection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql == statement:
                raise failure
            return super().execute(sql, *args, **kwargs)

        def close(self):
            closed.append(True)
            return super().close()

    connection = sqlite3.connect(tmp_path / 'private.sqlite3', factory=Connection)
    store = object.__new__(store_type)
    store.database_path = tmp_path / 'private.sqlite3'
    store.busy_timeout_ms = 5000
    monkeypatch.setattr(sqlite3, 'connect', lambda *args, **kwargs: connection)
    try:
        with pytest.raises(failure_type) as caught:
            if store_type is ObservabilityAuthority:
                with store._connection():
                    pytest.fail('Setup failure must not yield a connection')
            else:
                store._connect()
        assert caught.value is failure
        assert closed == [True]
        with pytest.raises(sqlite3.ProgrammingError, match='closed database'):
            connection.execute('SELECT 1')
    finally:
        # Keep the regression itself clean when checking the unfixed implementation.
        sqlite3.Connection.close(connection)


def test_event_store_rejected_journal_mode_closes_once(monkeypatch):
    closed = []

    class Connection(sqlite3.Connection):
        def close(self):
            closed.append(True)
            return super().close()

    # SQLite's real in-memory database cannot switch to the required WAL mode.
    connection = sqlite3.connect(':memory:', factory=Connection)
    store = object.__new__(HarnessEventStore)
    store.database_path = ':memory:'
    store.busy_timeout_ms = 5000
    monkeypatch.setattr(sqlite3, 'connect', lambda *args, **kwargs: connection)
    try:
        with pytest.raises(HarnessEventStoreError, match='WAL journal mode'):
            store._connect()
        assert closed == [True]
        with pytest.raises(sqlite3.ProgrammingError, match='closed database'):
            connection.execute('SELECT 1')
    finally:
        sqlite3.Connection.close(connection)
