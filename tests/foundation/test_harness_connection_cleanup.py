"""Failed SQLite setup must release its connection before propagating the cause."""
from functools import partial
from pathlib import Path
import sqlite3

import pytest

from agent_rocko.execution_archive import ExecutionArchiveIndex
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore, HarnessEventStoreError
from agent_rocko.historical_archive import HistoricalArchiveIndex
from agent_rocko.observability import ObservabilityAuthority


def _archive_opener(store_type, tmp_path):
    events = HarnessEventStore(tmp_path / 'events.sqlite3')
    if store_type is HistoricalArchiveIndex:
        return partial(store_type, events)
    return partial(store_type, events, ImmutableHarnessArtifactStore(tmp_path / 'artifacts'))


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
    (ExecutionArchiveIndex, 'BEGIN IMMEDIATE'),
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

    path = tmp_path / 'private.sqlite3'
    if store_type in (HistoricalArchiveIndex, ExecutionArchiveIndex):
        open_archive = _archive_opener(store_type, tmp_path)
    else:
        store = object.__new__(store_type)
        store.database_path = path
        store.busy_timeout_ms = 5000
    connection = sqlite3.connect(path, factory=Connection)
    monkeypatch.setattr(sqlite3, 'connect', lambda *args, **kwargs: connection)
    try:
        with pytest.raises(failure_type) as caught:
            if store_type in (HistoricalArchiveIndex, ExecutionArchiveIndex):
                open_archive(path)
            elif store_type is ObservabilityAuthority:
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


@pytest.mark.parametrize('store_type', [HistoricalArchiveIndex, ExecutionArchiveIndex])
def test_failed_quarantine_closes_every_connection_and_preserves_cause(tmp_path, monkeypatch, store_type):
    open_archive = _archive_opener(store_type, tmp_path)
    path = tmp_path / 'damaged.sqlite3'
    path.write_bytes(b'damaged history database')
    failure = PermissionError('cannot rename damaged index')
    connections = []
    connect = sqlite3.connect

    def track(*args, **kwargs):
        db = connect(*args, **kwargs)
        connections.append(db)
        return db

    def refuse_rename(source, target):
        assert source == path
        raise failure

    monkeypatch.setattr(sqlite3, 'connect', track)
    monkeypatch.setattr(Path, 'rename', refuse_rename)
    try:
        with pytest.raises(PermissionError) as caught:
            open_archive(path)
        assert caught.value is failure
        assert caught.value.__context__.sqlite_errorcode == sqlite3.SQLITE_NOTADB
        assert path.read_bytes() == b'damaged history database'
        assert connections
        for db in connections:
            with pytest.raises(sqlite3.ProgrammingError, match='closed database'):
                db.execute('SELECT 1')
    finally:
        for db in connections:
            db.close()
