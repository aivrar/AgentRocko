"""Private-worker reads must not lock themselves or leak failed connections."""
import sqlite3
import threading

import pytest

from .test_private_worker_lifecycle import _authority
from .test_private_worker_lifecycle import _definition
from agent_rocko.private_worker_lifecycle import PrivateWorkerHeartbeat


def test_read_connection_survives_own_reserved_writer_without_weakening_durability(tmp_path):
    _, authority = _authority(tmp_path)
    authority.busy_timeout_ms = 25
    with authority._connection() as writer:
        assert writer.execute('PRAGMA synchronous').fetchone()[0] == 2
        writer.execute('BEGIN IMMEDIATE')
        try:
            assert authority.get('missing-worker') is None
            with authority._connection() as reader:
                assert reader.execute('PRAGMA synchronous').fetchone()[0] == 2
        finally:
            writer.execute('ROLLBACK')


def test_early_connection_setup_error_closes_the_actual_sqlite_handle(tmp_path, monkeypatch):
    _, authority = _authority(tmp_path)
    connect = sqlite3.connect
    opened = []

    def denied(*args, **kwargs):
        connection = connect(*args, **kwargs)
        opened.append(connection)
        connection.set_authorizer(lambda action, first, *_: sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_PRAGMA and first == 'trusted_schema' else sqlite3.SQLITE_OK)
        return connection

    monkeypatch.setattr(sqlite3, 'connect', denied)
    try:
        with pytest.raises(sqlite3.DatabaseError, match='not authorized'):
            authority.get('missing-worker')
        assert len(opened) == 1
        with pytest.raises(sqlite3.ProgrammingError, match='closed'):
            opened[0].execute('SELECT 1')
    finally:
        for connection in opened:
            connection.close()


def test_connection_restores_full_if_sqlite_starts_with_a_weaker_default(tmp_path, monkeypatch):
    _, authority = _authority(tmp_path)
    connect = sqlite3.connect

    def weaker(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.execute('PRAGMA synchronous=OFF')
        return connection

    monkeypatch.setattr(sqlite3, 'connect', weaker)
    with authority._connection() as connection:
        assert connection.execute('PRAGMA synchronous').fetchone()[0] == 2


@pytest.mark.parametrize('point', ['read', 'degrade', 'os_degrade'])
def test_storage_error_does_not_kill_heartbeat_or_renew_unverified_resources(tmp_path, monkeypatch, point):
    _, authority = _authority(tmp_path)
    worker = authority.reserve(_definition('isolated-worker', 18510), holder_id='test',
        operation_id='test', command_id='reserve', observed_at_ns=1, check_port=False)
    retry_seen = threading.Event()
    reads = []
    marks = []
    callbacks = []

    def get(_):
        reads.append(True)
        if len(reads) > 1:
            retry_seen.set()
            return None
        if point == 'read':
            raise sqlite3.OperationalError('database is locked')
        return worker

    def degrade(*args):
        marks.append(True)
        if point == 'os_degrade':
            raise OSError('degradation storage unavailable')
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(authority, 'get', get)
    heartbeat = PrivateWorkerHeartbeat(authority, worker_id=worker.worker_id, generation=worker.generation,
        readiness_probe=lambda: True, heartbeat_callback=lambda: callbacks.append(True),
        interval_seconds=.1, failure_threshold=1)
    monkeypatch.setattr(heartbeat, '_exact_process_is_live', lambda _: False)
    monkeypatch.setattr(heartbeat, '_mark_degraded', degrade)
    heartbeat.start()
    try:
        assert retry_seen.wait(2), 'The heartbeat must reach a new read after the storage error'
        assert not callbacks, 'Storage failure cannot authorize renewal or cleanup'
        assert len(marks) == (0 if point == 'read' else 2)
    finally:
        heartbeat.stop()
