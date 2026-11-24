from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.harness_event_store import _wal_checkpoint_pages
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.harness_event_store import (
    HarnessCommandConflictError,
    HarnessEventSpec,
    HarnessEventStore,
    HarnessEventStoreError,
    HarnessEventStoreIntegrityError,
    HarnessExecutionLeaseUnavailable,
    HarnessStreamDescriptor,
    MAX_HARNESS_REPLAY_EVENTS,
    operation_stream_id,
    session_stream_id,
)


def _session() -> SessionIdentity:
    return SessionIdentity(
        schema_version=SESSION_IDENTITY_SCHEMA_VERSION,
        service_id="agent_rocko",
        build_id="build-h1",
        instance_id="instance-h1",
        session_id="session-h1",
    )


def test_complete_routing_catalog_survives_restart_without_widening_ordinary_events(tmp_path):
    from agent_rocko.harness_event_store import (
        MAX_HARNESS_EVENT_PAYLOAD_BYTES, MAX_HARNESS_ROUTING_POLICY_PAYLOAD_BYTES,
    )
    from agent_rocko.harness_routing import default_harness_routing_policy

    policy = default_harness_routing_policy()
    payload = {"policy_sha256": policy.policy_sha256, "policy": policy.as_dict()}
    session = _session()
    path = tmp_path / "events.sqlite3"
    store = HarnessEventStore(path)
    written = store.append_command(
        command_id="bind-policy", command={"policy_sha256": policy.policy_sha256},
        stream_id=session_stream_id(session), stream_kind="session", session=session,
        operation_id=None, correlation_id="policy", events=(HarnessEventSpec("routing.policy.bound", payload),),
    )
    reopened = HarnessEventStore(path)
    assert reopened.read_stream(session_stream_id(session)) == written
    assert reopened.read_stream_page(session_stream_id(session)).events == written
    assert reopened.read_stream_events_by_type(
        session_stream_id(session), "routing.policy.bound", limit=1, newest=True,
    ) == written
    with pytest.raises(ValueError, match="payload exceeds"):
        HarnessEventSpec("chat.turn.recorded", {"content": "x" * MAX_HARNESS_EVENT_PAYLOAD_BYTES})
    with pytest.raises(ValueError, match="payload exceeds"):
        HarnessEventSpec("routing.policy.bound", {"policy": "x" * MAX_HARNESS_ROUTING_POLICY_PAYLOAD_BYTES})


@pytest.mark.parametrize('paged', [False, True])
def test_verified_history_releases_database_before_slow_payload_decoding(tmp_path, monkeypatch, paged):
    store = HarnessEventStore(tmp_path / 'history.sqlite3')
    session = _session()
    stream_id = session_stream_id(session)
    def append(index):
        return store.append_command(
            command_id=f'concurrent-{index}', command={'index': index}, stream_id=stream_id,
            stream_kind='session', session=session, operation_id=None, correlation_id='history',
            events=(HarnessEventSpec('chat.turn.recorded', {'index': index}),),
        )
    before = append(1)[0]
    decoding, release = threading.Event(), threading.Event()
    decode = store._event_from_row
    reader_thread = None
    def slow_decode(*args):
        if threading.get_ident() == reader_thread:
            decoding.set()
            assert release.wait(5), 'test reader was not released'
        return decode(*args)
    monkeypatch.setattr(store, '_event_from_row', slow_decode)
    def read():
        nonlocal reader_thread
        reader_thread = threading.get_ident()
        return store.read_stream_page(stream_id) if paged else store.read_stream(stream_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        reader = pool.submit(read)
        try:
            assert decoding.wait(3)
            writer = pool.submit(append, 2)
            assert writer.result(timeout=2)[0].sequence == 2
        finally:
            release.set()
        captured = reader.result(timeout=3)
    events = captured.events if paged else captured
    assert events == (before,)
    if paged:
        assert captured.stream_sequence == 1 and captured.stream_head_hash == before.event_hash
        assert not captured.has_more
    assert len(store.read_stream(stream_id)) == 2


class _SnapshotCursor:
    def __init__(self, cursor, captured: threading.Event, release: threading.Event):
        self._cursor = cursor
        self._captured = captured
        self._release = release

    def fetchone(self):
        row = self._cursor.fetchone()
        self._cursor.fetchone()
        self._captured.set()
        if not self._release.wait(timeout=5):
            raise TimeoutError("test did not release the paused snapshot reader")
        return row

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _SnapshotConnection:
    def __init__(
        self,
        connection,
        captured: threading.Event,
        release: threading.Event,
    ):
        self._connection = connection
        self._captured = captured
        self._release = release
        self._paused = False

    def execute(self, sql, parameters=()):
        cursor = self._connection.execute(sql, parameters)
        normalized = " ".join(sql.split())
        if (
            not self._paused
            and normalized == "SELECT * FROM harness_streams WHERE stream_id=?"
        ):
            self._paused = True
            return _SnapshotCursor(cursor, self._captured, self._release)
        return cursor

    def __getattr__(self, name):
        return getattr(self._connection, name)


class _SnapshotReadStore(HarnessEventStore):
    def __init__(
        self,
        database_path,
        *,
        captured: threading.Event,
        release: threading.Event,
    ):
        self._snapshot_captured = captured
        self._snapshot_release = release
        super().__init__(database_path)

    def _connect(self):
        return _SnapshotConnection(
            super()._connect(),
            self._snapshot_captured,
            self._snapshot_release,
        )


class _CommitSignalConnection:
    def __init__(self, connection, committing: threading.Event):
        self._connection = connection
        self._committing = committing

    def execute(self, sql, parameters=()):
        if sql.strip().upper() == "COMMIT":
            self._committing.set()
        return self._connection.execute(sql, parameters)

    def __getattr__(self, name):
        return getattr(self._connection, name)


class _CommitSignalStore(HarnessEventStore):
    def __init__(self, database_path, *, committing: threading.Event):
        self._commit_signal = committing
        super().__init__(database_path)

    def _connect(self):
        return _CommitSignalConnection(super()._connect(), self._commit_signal)


def test_atomic_append_hash_chain_idempotency_and_restart(tmp_path):
    database = tmp_path / "harness.sqlite3"
    store = HarnessEventStore(database)
    session = _session()
    stream_id = session_stream_id(session)
    command = {"action": "accept_chat", "request_id": "request-1"}
    specs = (
        HarnessEventSpec("chat.session.started", {"status": "active"}),
        HarnessEventSpec("chat.user.message", {"content": "hello"}),
    )

    first = store.append_command(
        command_id="command-request-1",
        command=command,
        stream_id=stream_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="request-1",
        events=specs,
    )
    duplicate = HarnessEventStore(database).append_command(
        command_id="command-request-1",
        command=command,
        stream_id=stream_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="request-1",
        events=specs,
    )

    assert duplicate == first
    assert [event.sequence for event in first] == [1, 2]
    assert first[0].previous_event_hash is None
    assert first[1].previous_event_hash == first[0].event_hash
    assert first[0].causation_id is None
    assert first[1].causation_id == first[0].event_id
    assert store.verify_stream(stream_id) == (2, first[1].event_hash)
    assert store.read_stream(stream_id) == first


def test_a_replayed_command_is_counted_by_kind(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    session = _session()
    arguments = dict(command={"action": "accept_chat"}, stream_id=session_stream_id(session), stream_kind="session",
                     session=session, operation_id=None, correlation_id="request-1",
                     events=(HarnessEventSpec("chat.user.message", {"content": "hello"}),))
    store.append_command(command_id="production-stage-" + "ab" * 16, **arguments)
    assert store.replayed_commands == {}
    store.append_command(command_id="production-stage-" + "ab" * 16, **arguments)
    store.append_command(command_id="production-stage-" + "ab" * 16, **arguments)
    assert store.replayed_commands == {"production-stage-": 2}


def test_command_identity_conflict_and_stream_identity_mismatch_fail_closed(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    session = _session()
    stream_id = session_stream_id(session)
    arguments = dict(
        command_id="same-command",
        stream_id=stream_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="request-1",
        events=(HarnessEventSpec("chat.session.started", {"status": "active"}),),
    )
    store.append_command(command={"value": 1}, **arguments)

    with pytest.raises(HarnessCommandConflictError):
        store.append_command(command={"value": 2}, **arguments)

    with pytest.raises(HarnessCommandConflictError, match="correlation"):
        store.append_command(
            command={"value": 1},
            **{**arguments, "correlation_id": "request-2"},
        )

    different_session = SessionIdentity(
        **{**session.as_dict(), "session_id": "different-session"}
    )
    with pytest.raises(HarnessEventStoreIntegrityError):
        store.append_command(
            command_id="different-command",
            command={"value": 3},
            stream_id=stream_id,
            stream_kind="session",
            session=different_session,
            operation_id=None,
            correlation_id="request-2",
            events=(HarnessEventSpec("chat.session.started", {"status": "active"}),),
        )


def test_concurrent_commands_remain_contiguous(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    session = _session()
    stream_id = session_stream_id(session)

    def append(index: int):
        return store.append_command(
            command_id=f"command-{index}",
            command={"index": index},
            stream_id=stream_id,
            stream_kind="session",
            session=session,
            operation_id=None,
            correlation_id=f"request-{index}",
            events=(HarnessEventSpec("chat.turn.recorded", {"index": index}),),
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        tuple(executor.map(append, range(24)))

    events = store.read_stream(stream_id)
    assert [event.sequence for event in events] == list(range(1, 25))
    assert {event.payload["index"] for event in events} == set(range(24))
    assert store.verify_stream(stream_id)[0] == 24


def test_tampering_is_detected_and_delete_journal_is_mandatory(tmp_path):
    database = tmp_path / "harness.sqlite3"
    store = HarnessEventStore(database)
    session = _session()
    stream_id = operation_stream_id(session, "operation-1")
    store.append_command(
        command_id="operation-command",
        command={"action": "start"},
        stream_id=stream_id,
        stream_kind="operation",
        session=session,
        operation_id="operation-1",
        correlation_id="operation-request",
        events=(HarnessEventSpec("operation.started", {"status": "running"}),),
    )

    connection = sqlite3.connect(database)
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    connection.execute(
        "UPDATE harness_events SET payload_json=? WHERE stream_id=? AND sequence=1",
        (b'{"status":"completed"}', stream_id),
    )
    connection.commit()
    connection.close()

    with pytest.raises(HarnessEventStoreIntegrityError, match="payload hash"):
        store.read_stream(stream_id)


def test_a_long_read_does_not_hold_a_commit(tmp_path):
    store = HarnessEventStore(tmp_path / "events.sqlite3", busy_timeout_ms=200)
    session = _session()
    stream_id = session_stream_id(session)
    store.append_command(
        command_id="first", command={"n": 1}, stream_id=stream_id, stream_kind="session", session=session,
        operation_id=None, correlation_id="first", events=(HarnessEventSpec("chat.user.message", {"content": "a"}),),
    )
    reader = sqlite3.connect(tmp_path / "events.sqlite3")
    reader.execute("BEGIN")
    assert reader.execute("SELECT count(*) FROM harness_events").fetchone()[0] == 1
    store.append_command(
        command_id="second", command={"n": 2}, stream_id=stream_id, stream_kind="session", session=session,
        operation_id=None, correlation_id="second", events=(HarnessEventSpec("chat.user.message", {"content": "b"}),),
    )
    assert reader.execute("SELECT count(*) FROM harness_events").fetchone()[0] == 1  # Its own snapshot.
    reader.rollback()
    assert reader.execute("SELECT count(*) FROM harness_events").fetchone()[0] == 2
    reader.close()


def test_a_chat_is_not_killed_by_a_short_pile_up_of_writers(tmp_path):
    assert HarnessEventStore(tmp_path / "events.sqlite3").busy_timeout_ms == 30_000


def test_the_store_keeps_the_wal_between_operations(tmp_path):
    database = tmp_path / "events.sqlite3"
    store = HarnessEventStore(database)
    session = _session()
    store.append_command(
        command_id="first", command={"n": 1}, stream_id=session_stream_id(session), stream_kind="session", session=session,
        operation_id=None, correlation_id="first", events=(HarnessEventSpec("chat.user.message", {"content": "a"}),),
    )
    assert database.with_name("events.sqlite3-wal").exists()


def test_the_wal_stays_inside_the_process_file_limit(tmp_path):
    # In a child, because the limit also binds pytest's own files. The self-build box sets 1 MiB.
    script = '''
import resource, sys
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id
resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
session = SessionIdentity(schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id="agent_rocko", build_id="build-h1",
    instance_id="instance-h1", session_id="session-h1")
store = HarnessEventStore(sys.argv[1] + "/events.sqlite3")
for index in range(60):
    store.append_command(command_id=f"c{index}", command={"n": index}, stream_id=session_stream_id(session), stream_kind="session",
        session=session, operation_id=None, correlation_id=f"c{index}",
        events=(HarnessEventSpec("chat.user.message", {"content": "x" * 8000}),))
print("ok")
'''
    done = subprocess.run([sys.executable, "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-800:]


def test_a_process_with_no_file_limit_keeps_sqlite_default_checkpoint():
    assert _wal_checkpoint_pages() == 1000


def test_replay_bound_and_symlink_database_are_rejected(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    session = _session()
    stream_id = session_stream_id(session)
    store.append_command(
        command_id="command-1",
        command={"value": 1},
        stream_id=stream_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="request-1",
        events=(HarnessEventSpec("chat.session.started", {"status": "active"}),),
    )
    store.append_command(
        command_id="command-2",
        command={"value": 2},
        stream_id=stream_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="request-2",
        events=(HarnessEventSpec("chat.turn.recorded", {"value": 2}),),
    )
    with pytest.raises(HarnessEventStoreError, match="replay bound"):
        store.read_stream(stream_id, limit=1)

    target = tmp_path / "target.sqlite3"
    target.touch()
    link = tmp_path / "linked.sqlite3"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlinks are unavailable")
    with pytest.raises(HarnessEventStoreError, match="regular file"):
        HarnessEventStore(link)


def test_a_refused_lease_names_its_holder(tmp_path):
    import os
    database = tmp_path / "harness.sqlite3"
    stream_id = session_stream_id(_session())
    with HarnessEventStore(database).acquire_execution_lease(stream_id):
        with pytest.raises(HarnessExecutionLeaseUnavailable,
                           match=rf"held by pid {os.getpid()}, thread MainThread, since \d\d:\d\d:\d\d UTC"):
            HarnessEventStore(database).acquire_execution_lease(stream_id)


def test_execution_lease_is_exclusive_across_store_instances_and_released(tmp_path):
    database = tmp_path / "harness.sqlite3"
    first_store = HarnessEventStore(database)
    second_store = HarnessEventStore(database)
    stream_id = session_stream_id(_session())

    first = first_store.acquire_execution_lease(stream_id)
    with pytest.raises(HarnessExecutionLeaseUnavailable):
        second_store.acquire_execution_lease(stream_id)
    first.close()

    with second_store.acquire_execution_lease(stream_id) as second:
        assert second.stream_id == stream_id
        second.close()


def test_complete_replay_remains_readable_beyond_one_page(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    session = _session()
    stream_id = session_stream_id(session)
    event_count = MAX_HARNESS_REPLAY_EVENTS + 17
    written = 0
    command_index = 0
    while written < event_count:
        batch_size = min(32, event_count - written)
        store.append_command(
            command_id=f"long-stream-command-{command_index}",
            command={"first_index": written, "batch_size": batch_size},
            stream_id=stream_id,
            stream_kind="session",
            session=session,
            operation_id=None,
            correlation_id=f"long-stream-request-{command_index}",
            events=tuple(
                HarnessEventSpec("chat.turn.recorded", {"index": written + offset})
                for offset in range(batch_size)
            ),
        )
        written += batch_size
        command_index += 1

    replay = store.read_stream(stream_id)
    assert len(replay) == event_count
    assert replay[0].sequence == 1
    assert replay[-1].sequence == event_count
    assert store.verify_stream(stream_id) == (event_count, replay[-1].event_hash)
    with pytest.raises(HarnessEventStoreError, match="requested replay bound"):
        store.read_stream(stream_id, limit=MAX_HARNESS_REPLAY_EVENTS)


def test_stale_execution_lock_cleanup_never_unlinks_an_active_lease(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    stream_id = session_stream_id(_session())
    lease = store.acquire_execution_lease(stream_id)
    os.utime(lease.path, ns=(1, 1))
    try:
        assert store.cleanup_stale_execution_locks(stale_after_seconds=0) == 0
        assert lease.path.is_file()
    finally:
        lease.close()
    assert store.cleanup_stale_execution_locks(stale_after_seconds=0) == 1
    assert not lease.path.exists()


def test_stream_pages_preserve_cursor_continuity_and_head_verification(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    session = _session()
    stream_id = session_stream_id(session)
    for index in range(7):
        store.append_command(
            command_id=f"paged-command-{index}",
            command={"index": index},
            stream_id=stream_id,
            stream_kind="session",
            session=session,
            operation_id=None,
            correlation_id=f"paged-request-{index}",
            events=(HarnessEventSpec("chat.turn.recorded", {"index": index}),),
        )

    cursor = 0
    observed = []
    while True:
        page = store.read_stream_page(
            stream_id,
            after_sequence=cursor,
            limit=3,
        )
        observed.extend(page.events)
        if not page.has_more:
            break
        assert page.next_sequence > cursor
        cursor = page.next_sequence

    assert [event.sequence for event in observed] == list(range(1, 8))
    assert page.next_sequence == page.stream_sequence == 7
    assert page.stream_head_hash == observed[-1].event_hash
    with pytest.raises(ValueError, match="exceeds"):
        store.read_stream_page(stream_id, after_sequence=8)


def test_correlation_reads_fail_closed_at_the_explicit_row_bound(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    session = _session()
    stream_id = session_stream_id(session)
    for index in range(3):
        store.append_command(
            command_id=f"correlation-command-{index}",
            command={"index": index},
            stream_id=stream_id,
            stream_kind="session",
            session=session,
            operation_id=None,
            correlation_id="bounded-correlation",
            events=(HarnessEventSpec("chat.turn.recorded", {"index": index}),),
        )

    with pytest.raises(HarnessEventStoreIntegrityError, match="read bound"):
        store.read_correlation(stream_id, "bounded-correlation", limit=2)
    assert len(
        store.read_correlation(stream_id, "bounded-correlation", limit=3)
    ) == 3


@pytest.mark.parametrize(
    "read_kind",
    ("stream_page", "correlation", "event_type"),
)
def test_multi_statement_reads_hold_one_snapshot_during_concurrent_append(
    tmp_path,
    read_kind,
):
    database = tmp_path / f"{read_kind}.sqlite3"
    session = _session()
    stream_id = session_stream_id(session)
    initial_store = HarnessEventStore(database)
    initial_store.append_command(
        command_id="snapshot-command-1",
        command={"index": 1},
        stream_id=stream_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="snapshot-request",
        events=(HarnessEventSpec("chat.user.message", {"index": 1}),),
    )

    snapshot_captured = threading.Event()
    release_reader = threading.Event()
    writer_committing = threading.Event()
    reader = _SnapshotReadStore(
        database,
        captured=snapshot_captured,
        release=release_reader,
    )
    writer = _CommitSignalStore(database, committing=writer_committing)

    def read_snapshot():
        if read_kind == "stream_page":
            return reader.read_stream_page(stream_id, limit=10)
        if read_kind == "correlation":
            return reader.read_correlation(stream_id, "snapshot-request")
        return reader.read_stream_events_by_type(
            stream_id,
            "chat.user.message",
            limit=10,
        )

    def append_concurrently():
        return writer.append_command(
            command_id="snapshot-command-2",
            command={"index": 2},
            stream_id=stream_id,
            stream_kind="session",
            session=session,
            operation_id=None,
            correlation_id="snapshot-request",
            events=(HarnessEventSpec("chat.user.message", {"index": 2}),),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        read_future = executor.submit(read_snapshot)
        try:
            assert snapshot_captured.wait(timeout=5)
            write_future = executor.submit(append_concurrently)
            assert writer_committing.wait(timeout=5)
        finally:
            release_reader.set()
        observed = read_future.result(timeout=5)
        appended = write_future.result(timeout=5)

    events = observed.events if read_kind == "stream_page" else observed
    assert [event.sequence for event in events] == [1]
    if read_kind == "stream_page":
        assert observed.stream_sequence == 1
        assert observed.stream_head_hash == events[-1].event_hash
    assert [event.sequence for event in appended] == [2]
    assert [event.sequence for event in initial_store.read_stream(stream_id)] == [1, 2]


def test_missing_stream_has_one_empty_verified_page(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    page = store.read_stream_page(session_stream_id(_session()))
    assert page.events == ()
    assert page.next_sequence == page.stream_sequence == 0
    assert not page.has_more


@pytest.mark.parametrize('legacy_type_index', [False, True])
def test_stream_directory_is_bounded_keyset_filtered_and_restart_safe(tmp_path, legacy_type_index):
    database = tmp_path / "harness.sqlite3"
    store = HarnessEventStore(database)
    session = _session()
    expected_graph_streams = []
    for operation_id, event_type in (
        ("operation-z", "operation_graph.created"),
        ("operation-a", "operation.started"),
        ("operation-m", "operation_graph.created"),
    ):
        stream_id = operation_stream_id(session, operation_id)
        store.append_command(
            command_id=f"create-{operation_id}",
            command={"operation_id": operation_id},
            stream_id=stream_id,
            stream_kind="operation",
            session=session,
            operation_id=operation_id,
            correlation_id=f"correlation-{operation_id}",
            events=(HarnessEventSpec(event_type, {"operation_id": operation_id}),),
        )
        if event_type == "operation_graph.created":
            expected_graph_streams.append(stream_id)
    session_id = session_stream_id(session)
    store.append_command(
        command_id="create-session",
        command={"session": True},
        stream_id=session_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="session-correlation",
        events=(HarnessEventSpec("chat.session.started", {"active": True}),),
    )

    before_events = {row.stream_id: store.read_stream(row.stream_id)
                     for row in store.enumerate_streams()}
    if legacy_type_index:
        # Existing schema-v1 databases predate the optional lookup index.
        with sqlite3.connect(database) as db:
            db.execute('DROP INDEX harness_events_stream_type_sequence')
    restarted = HarnessEventStore(database)
    assert {stream: restarted.read_stream(stream) for stream in before_events} == before_events
    first = restarted.enumerate_streams(stream_kind="operation", limit=2)
    second = restarted.enumerate_streams(
        stream_kind="operation", after_stream_id=first[-1].stream_id, limit=2
    )
    graph = restarted.enumerate_streams(
        stream_kind="operation", required_event_type="operation_graph.created"
    )

    all_operations = first + second
    assert tuple(item.stream_id for item in all_operations) == tuple(
        sorted(item.stream_id for item in all_operations)
    )
    assert {item.operation_id for item in all_operations} == {
        "operation-a",
        "operation-m",
        "operation-z",
    }
    assert tuple(item.stream_id for item in graph) == tuple(
        sorted(expected_graph_streams)
    )
    assert all(isinstance(item, HarnessStreamDescriptor) for item in graph)
    assert all(item.sequence == 1 and item.head_hash for item in graph)
    assert session_id not in {item.stream_id for item in all_operations}

    exact = restarted.enumerate_streams(operation_id="operation-m", stream_kind="operation", limit=1)
    assert len(exact) == 1 and exact[0].operation_id == "operation-m"
    assert restarted.enumerate_streams(operation_id="missing", limit=1) == ()
    assert restarted.enumerate_streams(operation_id="operation-m", after_stream_id=exact[0].stream_id) == ()
    with sqlite3.connect(database) as db:
        plan = db.execute("EXPLAIN QUERY PLAN SELECT * FROM harness_streams WHERE operation_id=? ORDER BY stream_id LIMIT 16", ("operation-m",)).fetchall()
    assert any("SEARCH" in row[3] and "harness_streams_operation_stream" in row[3] for row in plan)
    with sqlite3.connect(database) as db:
        typed_plan = db.execute(
            'EXPLAIN QUERY PLAN SELECT s.* FROM harness_streams s WHERE s.stream_kind=? '
            'AND EXISTS (SELECT 1 FROM harness_events e WHERE e.stream_id=s.stream_id '
            'AND e.event_type=?) ORDER BY s.stream_id COLLATE BINARY LIMIT 16',
            ('operation', 'operation_graph.created'),
        ).fetchall()
    assert any('COVERING INDEX harness_events_stream_type_sequence' in row[3]
               and 'stream_id=? AND event_type=?' in row[3] for row in typed_plan)


@pytest.mark.parametrize(
    "kwargs",
    (
        {"after_stream_id": ""},
        {"stream_kind": "unknown"},
        {"operation_id": ""},
        {"operation_id": True},
        {"operation_id": "operation-m", "stream_kind": "session"},
        {"required_event_type": "UPPERCASE"},
        {"limit": 0},
        {"limit": 101},
        {"limit": True},
    ),
)
def test_stream_directory_rejects_invalid_arguments(tmp_path, kwargs):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")

    with pytest.raises(ValueError):
        store.enumerate_streams(**kwargs)


def test_stream_directory_filters_one_exact_session(tmp_path):
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    first = _session()
    second = SessionIdentity(
        **{**first.as_dict(), "session_id": "session-other"}
    )
    for index, session in enumerate((first, second), start=1):
        operation_id = f"operation-{index}"
        store.append_command(
            command_id=f"create-session-operation-{index}",
            command={"operation_id": operation_id},
            stream_id=operation_stream_id(session, operation_id),
            stream_kind="operation",
            session=session,
            operation_id=operation_id,
            correlation_id=f"correlation-session-operation-{index}",
            events=(
                HarnessEventSpec(
                    "operation.started", {"operation_id": operation_id}
                ),
            ),
        )

    observed = store.enumerate_streams(
        stream_kind="operation", session=first
    )
    assert [item.operation_id for item in observed] == ["operation-1"]
    assert all(item.session == first for item in observed)


def test_stream_directory_fails_closed_on_identity_corruption(tmp_path):
    database = tmp_path / "harness.sqlite3"
    store = HarnessEventStore(database)
    session = _session()
    stream_id = operation_stream_id(session, "operation-one")
    store.append_command(
        command_id="create-operation-one",
        command={"operation_id": "operation-one"},
        stream_id=stream_id,
        stream_kind="operation",
        session=session,
        operation_id="operation-one",
        correlation_id="correlation-operation-one",
        events=(
            HarnessEventSpec(
                "operation_graph.created", {"operation_id": "operation-one"}
            ),
        ),
    )
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE harness_streams SET operation_id=? WHERE stream_id=?",
            ("operation-corrupt", stream_id),
        )

    with pytest.raises(HarnessEventStoreIntegrityError, match="identity"):
        store.enumerate_streams()


@pytest.mark.parametrize('backend,busy_errno', [('posix', 'EWOULDBLOCK'), ('nt', 'EACCES')])
@pytest.mark.parametrize('problem', ['busy', 'io', 'no_locks', 'bad_fd'])
def test_execution_lock_distinguishes_contention_from_system_errors(monkeypatch, backend, busy_errno, problem):
    import errno
    import sys
    from types import SimpleNamespace
    import agent_rocko.harness_event_store as store

    code = {'busy': getattr(errno, busy_errno), 'io': errno.EIO, 'no_locks': errno.ENOLCK, 'bad_fd': errno.EBADF}[problem]
    fault = OSError(code, 'injected exact lock failure')
    def locked(*args):
        raise fault
    monkeypatch.setattr(store, 'os', SimpleNamespace(name=backend,
        fstat=lambda descriptor: SimpleNamespace(st_size=1), lseek=lambda *args: None, SEEK_SET=0))
    monkeypatch.setitem(sys.modules, 'msvcrt' if backend == 'nt' else 'fcntl',
        SimpleNamespace(locking=locked, LK_NBLCK=2, flock=locked, LOCK_EX=2, LOCK_NB=4))
    if problem == 'busy':
        assert store._try_lock_descriptor(123) is False
    else:
        with pytest.raises(OSError) as observed:
            store._try_lock_descriptor(123)
        assert observed.value is fault
