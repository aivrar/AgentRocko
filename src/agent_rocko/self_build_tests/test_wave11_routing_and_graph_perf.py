"""Wave 11 lane A: routing status and agent-graph cold walks.

1. context_history_revision() digests tables and triggers, not PRAGMA schema_version: an additive CREATE/DROP INDEX
   keeps the token (and every verified prefix saved at it); a table or trigger change moves it, and a dropped guard
   trigger still disables it. The token stays (str, int, int, int).
2. HarnessEventStore._connect() sets a 64 MiB page cache, and a 512 MiB mmap on POSIX.
3. ContextHistoryWindows.verify() reads its pages inside one read_snapshot(), keeps the 256-event yield step, writes
   nothing in the foreground, checks the live history revision outside the snapshot, and inside
   background_prefix_checkpointing() (entered by OrchestratorFabric._idle_routing_rebind_pass) saves its verified
   prefix during a long cold walk and when it yields, counted once in prefixes_saved.
4. DurableAgentGraphAuthority.snapshot() replays a multi-page cold walk inside one read_snapshot() with the same
   snapshot, and checks the live revision outside it.

Pure standard-library unittest; temporary files go under the TEMP/TMPDIR the runner sets.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import agent_rocko.durable_agent_graph as graph_module
import agent_rocko.harness_event_store as store_module
from agent_rocko.agent_graph_contracts import AGENT_GRAPH_SCHEMA_VERSION, AgentCapsule
from agent_rocko.context_checkpoint import ContextCheckpointIntegrityError, ContextSourceReceipt
from agent_rocko.context_history_window import ContextHistoryWindows, HistoryCheckUnfinished
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id
from agent_rocko.orchestrator_fabric import OrchestratorFabric

LONG_EVENTS = 1_100  # Five verify pages: 4 x 256 + 76.


def _session(name: str) -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-wave11", "instance-wave11", name)


def _fill(store: HarnessEventStore, session: SessionIdentity, count: int, prefix: str) -> str:
    stream = session_stream_id(session)
    for batch in range(0, count, 32):  # The store takes at most 32 events per command.
        store.append_command(
            command_id=f"{prefix}-{batch}", command={"batch": batch}, stream_id=stream, stream_kind="session",
            session=session, operation_id=None, correlation_id=f"{prefix}-history",
            events=tuple(HarnessEventSpec("fixture.recorded", {"n": batch + index})
                         for index in range(min(32, count - batch))))
    return stream


def _close(store: HarnessEventStore) -> None:
    store._wal_holder.close()  # The store holds one idle connection for its lifetime.


_LONG: dict[str, object] = {}


def setUpModule() -> None:
    """One store and one 1,100-event session stream, shared by the verify and idle-pass tests (each clears the
    saved prefixes and starts from fresh windows)."""
    _LONG["tmp"] = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    store = HarnessEventStore(Path(_LONG["tmp"].name) / "events.sqlite3")
    session = _session("wave11-long")
    _LONG.update(store=store, session=session, stream=_fill(store, session, LONG_EVENTS, "long"))


def tearDownModule() -> None:
    _close(_LONG["store"])
    _LONG["tmp"].cleanup()


def _source(store: HarnessEventStore, stream: str) -> ContextSourceReceipt:
    first = store.read_stream_page(stream, limit=1)
    return ContextSourceReceipt(stream, 1, first.stream_sequence, first.stream_sequence, first.stream_head_hash)


def _windows(store: HarnessEventStore) -> ContextHistoryWindows:
    return ContextHistoryWindows(types.SimpleNamespace(event_store=store))


def _prefix_rows(store: HarnessEventStore) -> list[tuple]:
    with closing(sqlite3.connect(store.database_path)) as connection:
        return connection.execute("SELECT stream_id, last_sequence FROM harness_verified_prefix").fetchall()


def _clear_prefix_rows(store: HarnessEventStore) -> None:
    connection = sqlite3.connect(store.database_path)
    try:
        connection.execute("DELETE FROM harness_verified_prefix")
        connection.commit()
    finally:
        connection.close()


def _touch_history(store: HarnessEventStore, stream: str) -> None:
    """An UPDATE by another SQLite connection that changes no data but fires the history trigger."""
    connection = sqlite3.connect(store.database_path, timeout=10)
    try:
        connection.execute("UPDATE harness_events SET payload_json=payload_json WHERE stream_id=? AND sequence=1",
                           (stream,))
        connection.commit()
    finally:
        connection.close()


class _Probe:
    """Counts the store's real SQLite opens (a borrowed snapshot connection is not one) and read_snapshot() entries,
    and runs an optional hook after each page read."""

    def __init__(self, store: HarnessEventStore) -> None:
        self.store, self.opened, self.snapshots, self.pages = store, 0, 0, 0
        self.after_page = None
        real_connect, real_snapshot, real_page = store._connect, store.read_snapshot, store.read_stream_page

        def connect():
            if getattr(store._pinned, "connection", None) is None:
                self.opened += 1
            return real_connect()

        def snapshot():
            self.snapshots += 1
            return real_snapshot()

        def page(*args, **kwargs):
            result = real_page(*args, **kwargs)
            if kwargs.get("limit", 1000) > 1:
                self.pages += 1
                if self.after_page is not None:
                    self.after_page(self.pages)
            return result

        self._patches = [mock.patch.object(store, "_connect", connect),
                         mock.patch.object(store, "read_snapshot", snapshot),
                         mock.patch.object(store, "read_stream_page", page)]

    def __enter__(self):
        for patch in self._patches:
            patch.start()
        return self

    def __exit__(self, *exc):
        for patch in reversed(self._patches):
            patch.stop()
        return False


class _SaveLog:
    """Records save_verified_prefix() calls and whether a read snapshot was open on the thread at the time."""

    def __init__(self, store: HarnessEventStore) -> None:
        self.calls: list[tuple[str, int, bool]] = []
        real = store.save_verified_prefix

        def save(stream_id, last_sequence, head_hash, revision):
            self.calls.append((stream_id, last_sequence, getattr(store._pinned, "connection", None) is not None))
            return real(stream_id, last_sequence, head_hash, revision)

        self.patch = mock.patch.object(store, "save_verified_prefix", save)

    def __enter__(self):
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()
        return False


class HistoryRevisionSchemaDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = HarnessEventStore(Path(self._tmp.name) / "events.sqlite3")
        self.stream = _fill(self.store, _session("wave11-digest"), 3, "digest")

    def tearDown(self) -> None:
        _close(self.store)
        self._tmp.cleanup()

    def _ddl(self, sql: str) -> None:
        connection = sqlite3.connect(self.store.database_path)
        try:
            connection.execute(sql)
            connection.commit()
        finally:
            connection.close()

    def _schema_version(self) -> int:
        with closing(sqlite3.connect(self.store.database_path)) as connection:
            return connection.execute("PRAGMA schema_version").fetchone()[0]

    def test_token_shape_and_additive_indexes_keep_it_and_its_prefix(self) -> None:
        token = self.store.context_history_revision()
        self.assertEqual(len(token), 4)
        self.assertIsInstance(token[0], str)
        self.assertTrue(all(type(item) is int for item in token[1:]))
        self.assertTrue(1 <= token[2] < (1 << 63))
        head = self.store.read_stream_page(self.stream, limit=1)
        self.assertTrue(self.store.save_verified_prefix(self.stream, head.stream_sequence, head.stream_head_hash, token))
        before = self._schema_version()
        self._ddl("CREATE INDEX wave11_additive ON harness_events(occurred_at_ns)")
        self.assertGreater(self._schema_version(), before)  # SQLite's own counter moved; the token must not.
        self.assertEqual(self.store.context_history_revision(), token)
        self.assertEqual(self.store.verified_prefix(self.stream, token), (head.stream_sequence, head.stream_head_hash))
        self._ddl("DROP INDEX wave11_additive")
        self.assertEqual(self.store.context_history_revision(), token)
        reopened = HarnessEventStore(self.store.database_path)
        self.assertEqual(reopened.context_history_revision(), token)
        _close(reopened)

    def test_table_and_trigger_changes_move_the_token_and_a_dropped_guard_disables_it(self) -> None:
        previous = self.store.context_history_revision()
        for sql in ("ALTER TABLE harness_events ADD COLUMN wave11_extra INTEGER",
                    "CREATE TABLE wave11_side (id INTEGER PRIMARY KEY)",
                    "CREATE TRIGGER wave11_extra_trigger AFTER INSERT ON wave11_side BEGIN SELECT 1; END",
                    "DROP TRIGGER wave11_extra_trigger",
                    "DROP TABLE wave11_side"):
            self._ddl(sql)
            current = self.store.context_history_revision()
            self.assertIsNotNone(current, sql)
            self.assertNotEqual(current[2], previous[2], sql)
            self.assertEqual((current[0], current[1], current[3]), (previous[0], previous[1], previous[3]), sql)
            previous = current
        self._ddl("DROP TRIGGER harness_history_event_update")
        self.assertIsNone(self.store.context_history_revision())


class ConnectPragmaTests(unittest.TestCase):
    def test_page_cache_and_posix_mmap(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = HarnessEventStore(Path(tmp) / "events.sqlite3")
            connection = store._connect()
            try:
                self.assertEqual(connection.execute("PRAGMA cache_size").fetchone()[0], -65536)
                if os.name != "nt":
                    self.assertEqual(connection.execute("PRAGMA mmap_size").fetchone()[0], 536_870_912)
                self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
                self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL
                self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(connection.execute("PRAGMA trusted_schema").fetchone()[0], 0)
            finally:
                connection.close()

            class _Posix:
                name = "posix"

                def __getattr__(self, item):
                    return getattr(os, item)

            # A recording connection sees every setup statement, as a POSIX host and as this one.
            real_connect = sqlite3.connect
            statements: list[str] = []

            def recording(*args, **kwargs):
                db = real_connect(*args, **kwargs)
                db.set_trace_callback(statements.append)
                return db

            with mock.patch.object(store_module, "os", _Posix()), \
                    mock.patch.object(store_module.sqlite3, "connect", recording):
                store._connect().close()
            self.assertIn("PRAGMA cache_size=-65536", statements)
            self.assertIn("PRAGMA mmap_size=536870912", statements)
            statements.clear()
            if os.name == "nt":
                with mock.patch.object(store_module.sqlite3, "connect", recording):
                    store._connect().close()
                self.assertIn("PRAGMA cache_size=-65536", statements)
                self.assertFalse(any(item.startswith("PRAGMA mmap_size") for item in statements))
            _close(store)


class VerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.store, cls.session, cls.stream = _LONG["store"], _LONG["session"], _LONG["stream"]

    def setUp(self) -> None:
        _clear_prefix_rows(self.store)
        self.windows = _windows(self.store)

    def test_a_cold_walk_reads_its_pages_in_one_snapshot_and_writes_nothing(self) -> None:
        source = _source(self.store, self.stream)
        with _Probe(self.store) as probe, _SaveLog(self.store) as saves:
            self.windows.verify(source)
        self.assertEqual(probe.pages, 5)
        self.assertEqual(probe.snapshots, 1)
        self.assertLessEqual(probe.opened, 3)  # Revision before, the snapshot, revision after: never one per page.
        self.assertEqual(self.windows.prefixes[(self.stream, 1)].last_sequence, LONG_EVENTS)
        self.assertEqual(saves.calls, [])
        self.assertEqual(_prefix_rows(self.store), [])

    def test_an_immediate_stop_keeps_exactly_one_page(self) -> None:
        with self.assertRaises(HistoryCheckUnfinished) as stopped:
            self.windows.verify(_source(self.store, self.stream), should_yield=lambda: True)
        self.assertEqual(stopped.exception.verified, 256)
        self.assertEqual(stopped.exception.total, LONG_EVENTS)
        self.assertEqual(self.windows.prefixes[(self.stream, 1)].last_sequence, 256)
        self.assertEqual(_prefix_rows(self.store), [])

    def test_a_change_committed_during_the_walk_is_seen_outside_the_snapshot(self) -> None:
        source = _source(self.store, self.stream)
        with _Probe(self.store) as probe:
            probe.after_page = lambda n: _touch_history(self.store, self.stream) if n == 1 else None
            with self.assertRaisesRegex(ContextCheckpointIntegrityError, "changed during verification"):
                self.windows.verify(source)
        self.assertEqual(dict(self.windows.prefixes), {})
        windows = _windows(self.store)
        with _Probe(self.store) as probe:
            probe.after_page = lambda n: _touch_history(self.store, self.stream) if n == 1 else None
            with self.assertRaises(HistoryCheckUnfinished):
                windows.verify(source, should_yield=lambda: probe.pages >= 2)
        self.assertNotIn((self.stream, 1), windows.prefixes)  # The live revision moved: nothing proved is kept.

    def test_background_walk_saves_periodically_outside_the_snapshot(self) -> None:
        with _SaveLog(self.store) as saves:
            with self.windows.background_prefix_checkpointing(every_events=512) as scope:
                self.windows.verify(_source(self.store, self.stream))
                self.assertEqual(scope.uncounted_periodic_streams, {self.stream})
                self.assertFalse(self.windows.save_verified(self.stream))  # 76 tail events: below the save step.
                self.assertEqual(scope.uncounted_periodic_streams, {self.stream})
        self.assertEqual([(stream, last) for stream, last, _ in saves.calls], [(self.stream, 512), (self.stream, 1024)])
        self.assertFalse(any(inside for _, _, inside in saves.calls))
        self.assertEqual(_prefix_rows(self.store), [(self.stream, 1024)])
        # A restart starts from the saved prefix: only the 76-event tail is read.
        restarted = _windows(self.store)
        with _Probe(self.store) as probe:
            restarted.verify(_source(self.store, self.stream))
        self.assertEqual(probe.pages, 1)

    def test_background_walk_saves_when_it_yields_and_the_scope_is_per_thread(self) -> None:
        other: list[object] = []
        with self.windows.background_prefix_checkpointing(every_events=4096) as scope:
            thread = threading.Thread(target=lambda: other.append(getattr(self.windows._background, "scope", None)))
            thread.start()
            thread.join()
            with _Probe(self.store) as probe, self.assertRaises(HistoryCheckUnfinished) as stopped:
                self.windows.verify(_source(self.store, self.stream), should_yield=lambda: probe.pages >= 2)
            self.assertEqual(stopped.exception.verified, 512)
            self.assertEqual(scope.uncounted_periodic_streams, {self.stream})
            with self.windows.background_prefix_checkpointing() as inner:
                self.assertIsNot(inner, scope)
            self.assertIs(self.windows._background.scope, scope)
        self.assertEqual(other, [None])
        self.assertIsNone(getattr(self.windows._background, "scope", None))
        self.assertEqual(_prefix_rows(self.store), [(self.stream, 512)])


class IdleRoutingPassTests(unittest.TestCase):
    """OrchestratorFabric._idle_routing_rebind_pass over the real chat-lifecycle pass, with a stand-in fabric."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.store, cls.session, cls.stream = _LONG["store"], _LONG["session"], _LONG["stream"]

    def _fabric(self, windows, waited_on=lambda _cid: False):
        capsule = types.SimpleNamespace(capsule_id="rocko", capsule_kind="master_orchestrator", status="active",
                                        session=self.session)
        events: list[dict] = []
        return types.SimpleNamespace(
            harness=types.SimpleNamespace(runtime=types.SimpleNamespace(
                context_checkpoint_store=types.SimpleNamespace(history_windows=windows))),
            agent_graph=types.SimpleNamespace(snapshot=lambda: types.SimpleNamespace(capsules=(capsule,)),
                                              save_verified_prefix=lambda: False),
            event_store=types.SimpleNamespace(cleanup_stale_execution_locks=lambda **_kw: 0),
            _wait_while_work_runs=lambda: 0,
            _last_messages_at_ns=lambda chats: {item.capsule_id: time.time_ns() for item in chats},
            _rebind_routing_when_idle=lambda _capsule, background=True: False,
            _routing_waited_on=waited_on,
            _work_running=lambda: False,
            _emit=lambda **kwargs: events.append(kwargs),
        )

    def test_a_cold_pass_saves_during_the_walk_and_counts_each_stream_once(self) -> None:
        _clear_prefix_rows(self.store)
        windows = _windows(self.store)
        fabric = self._fabric(windows)
        with mock.patch.dict(os.environ, {"AR_HARNESS_ROUTING_UPDATE_RECENT_DAYS": "7"}), \
                _SaveLog(self.store) as saves:
            result = OrchestratorFabric._idle_routing_rebind_pass(fabric)
            again = OrchestratorFabric._idle_routing_rebind_pass(fabric)
        self.assertEqual((result["examined"], result["failed"], result["yielded"]), (1, 0, 0))
        self.assertEqual(result["prefixes_saved"], 1)  # Saved at 1024 in the walk; the 76-event tail saves nothing.
        self.assertEqual(again["prefixes_saved"], 0)
        self.assertEqual([last for _, last, _ in saves.calls], [1024])
        self.assertIsNone(getattr(windows._background, "scope", None))
        self.assertEqual(_prefix_rows(self.store), [(self.stream, 1024)])

    def test_a_yielded_pass_keeps_and_counts_its_progress(self) -> None:
        _clear_prefix_rows(self.store)
        windows = _windows(self.store)
        pages = []
        real_page = self.store.read_stream_page

        def page(*args, **kwargs):
            if kwargs.get("limit", 1000) > 1:
                pages.append(1)
            return real_page(*args, **kwargs)

        fabric = self._fabric(windows, waited_on=lambda _cid: len(pages) >= 3)
        with mock.patch.dict(os.environ, {"AR_HARNESS_ROUTING_UPDATE_RECENT_DAYS": "7"}), \
                mock.patch.object(self.store, "read_stream_page", page):
            result = OrchestratorFabric._idle_routing_rebind_pass(fabric)
        self.assertEqual((result["yielded"], result["prefixes_saved"], result["failed"]), (1, 1, 0))
        self.assertEqual(_prefix_rows(self.store), [(self.stream, 768)])


def _root_capsule(graph_id: str, session: SessionIdentity) -> AgentCapsule:
    return AgentCapsule(
        schema_version=AGENT_GRAPH_SCHEMA_VERSION, graph_id=graph_id, capsule_id="root-1", session=session,
        capsule_kind="master_orchestrator", origin="system", parent_capsule_id=None, name="root-1",
        objective="Wave 11 test root", status="active", isolation_level="logical", revision=0,
        created_at_ns=1_000_000_000, updated_at_ns=1_000_000_000, checkpoint_id=None,
        project_ids=("project-1",), capability_ids=("repository.inspect",), can_create_children=True,
        max_descendant_depth=8, model_route_ref=None)


class AgentGraphSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.store = HarnessEventStore(Path(cls._tmp.name) / "events.sqlite3")
        cls.session = _session("wave11-graph")
        writer = DurableAgentGraphAuthority(cls.store, session=cls.session, graph_id="graph-wave11")
        writer.create_capsule(_root_capsule("graph-wave11", cls.session), expected_graph_revision=0,
                              command_id="create-root")
        _fill(cls.store, cls.session, 60, "graph")
        cls.expected = writer.snapshot()

    @classmethod
    def tearDownClass(cls) -> None:
        _close(cls.store)
        cls._tmp.cleanup()

    def _reader(self) -> DurableAgentGraphAuthority:
        return DurableAgentGraphAuthority(self.store, session=self.session, graph_id="graph-wave11")

    def test_a_cold_replay_reads_every_page_in_one_snapshot(self) -> None:
        reader = self._reader()
        with mock.patch.object(graph_module, "AGENT_GRAPH_EVENT_PAGE_SIZE", 8), _Probe(self.store) as probe:
            snapshot = reader.snapshot()
        self.assertEqual(snapshot, self.expected)
        self.assertEqual(len(snapshot.capsules), 1)
        self.assertGreaterEqual(probe.pages, 7)
        self.assertEqual(probe.snapshots, 1)
        self.assertLessEqual(probe.opened, 3)  # Revision before, the snapshot, revision after.
        self.assertEqual(reader._verified_from_seq1_revision, self.store.context_history_revision())

    def test_a_change_committed_during_the_replay_is_seen_outside_the_snapshot(self) -> None:
        reader = self._reader()
        stream = session_stream_id(self.session)
        with mock.patch.object(graph_module, "AGENT_GRAPH_EVENT_PAGE_SIZE", 8), _Probe(self.store) as probe:
            probe.after_page = lambda n: _touch_history(self.store, stream) if n == 1 else None
            snapshot = reader.snapshot()
        self.assertEqual(snapshot, self.expected)
        self.assertIsNone(reader._verified_from_seq1_revision)  # The live revision moved: no seq-1 proof kept.


if __name__ == "__main__":
    unittest.main()
