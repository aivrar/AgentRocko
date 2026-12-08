"""Wave 11 Lane C: cancelled product-state polls keep verified work; broker SQLite fast path.

A cold UI poll cancelled part-way through a page persists every terminal
summary it already verified, so the next poll resumes instead of starting over.
The flush runs after the pinned read session closes, never writes for a
read-only store, and never masks the cancellation or any real error. The global
resource broker's connections use a larger page cache, plus memory-mapped
reads on POSIX.
"""

from __future__ import annotations

import gc
import json
import os
import sqlite3
import tempfile
import types
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest import mock

from agent_rocko import global_resource_broker as broker_module
from agent_rocko import product_state as product_state_module
from agent_rocko.product_state import ProductStateCollectionCancelled
from agent_rocko.self_build_tests.test_wave10_cold_ui_perf import (
    ALL_OPERATIONS,
    TERMINAL,
    _cancel_on_call,
    _section_dicts,
    _seed,
    _World,
)

# Cancellation checks: one at page start, then one per operation in the pinned
# loop (op-a, op-b, op-c, op-d). Cancelling on check 4 stops before op-c, after
# both terminal operations were verified.
_BEFORE_ANY_OPERATION = 2
_AFTER_OP_A = 3
_AFTER_BOTH_TERMINAL = 4


class _Boom(RuntimeError):
    """A real (non-cancellation) error raised mid-page."""


def _raise_on_call(number: int):
    calls = []

    def cancellation_requested() -> bool:
        calls.append(None)
        if len(calls) >= number:
            raise _Boom("mid-page failure")
        return False

    return cancellation_requested


class PartialFlushOnCancelTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(gc.collect)  # Windows: release dropped sqlite3 connections first.
        self.root = Path(directory.name)
        _seed(self.root)
        self.cache_path = self.root / "events.terminal-operation-summaries.json"
        self.addCleanup(product_state_module._terminal_cache_files.clear)
        self._new_process()

    def _new_process(self) -> None:
        product_state_module._terminal_cache_files.clear()

    def _entries(self) -> set[str]:
        return set(json.loads(self.cache_path.read_text(encoding="utf-8"))["entries"])

    def test_cancel_mid_page_persists_verified_terminal_summaries(self) -> None:
        baseline = _section_dicts(_World(self.root, read_only=True).read())
        self.assertFalse(self.cache_path.exists())
        self._new_process()
        with self.assertRaises(ProductStateCollectionCancelled):
            _World(self.root).read(cancellation_requested=_cancel_on_call(_AFTER_BOTH_TERMINAL))
        self.assertEqual(self._entries(), set(TERMINAL))
        # The next cold poll serves both terminal operations from the cache.
        self._new_process()
        world = _World(self.root)
        self.assertEqual(_section_dicts(world.read()), baseline)
        for operation_id in TERMINAL:
            self.assertEqual(world.full_replays(operation_id), 0)
            self.assertEqual(world.artifact_reads.get(operation_id, 0), 0)
        for operation_id in set(ALL_OPERATIONS) - set(TERMINAL):
            self.assertGreaterEqual(world.full_replays(operation_id), 1)

    def test_successive_cancelled_polls_make_progress(self) -> None:
        with self.assertRaises(ProductStateCollectionCancelled):
            _World(self.root).read(cancellation_requested=_cancel_on_call(_AFTER_OP_A))
        self.assertEqual(self._entries(), {"op-a-cancelled"})
        self._new_process()
        world = _World(self.root)
        with self.assertRaises(ProductStateCollectionCancelled):
            world.read(cancellation_requested=_cancel_on_call(_AFTER_BOTH_TERMINAL))
        self.assertEqual(world.full_replays("op-a-cancelled"), 0)
        self.assertEqual(self._entries(), set(TERMINAL))

    def test_cancel_before_any_verification_writes_nothing(self) -> None:
        with self.assertRaises(ProductStateCollectionCancelled):
            _World(self.root).read(cancellation_requested=_cancel_on_call(_BEFORE_ANY_OPERATION))
        self.assertFalse(self.cache_path.exists())

    def test_read_only_store_never_writes_on_cancel(self) -> None:
        with self.assertRaises(ProductStateCollectionCancelled):
            _World(self.root, read_only=True).read(
                cancellation_requested=_cancel_on_call(_AFTER_BOTH_TERMINAL))
        self.assertFalse(self.cache_path.exists())

    def test_flush_runs_after_the_pinned_session_closes(self) -> None:
        events: list[str] = []
        world = _World(self.root)
        real_session = world.directory.read_session

        @contextmanager
        def recording_session(operation_ids):
            events.append("enter")
            try:
                with real_session(operation_ids) as pinned:
                    yield pinned
            finally:
                events.append("exit")

        world.directory.read_session = recording_session
        real_flush = product_state_module._TerminalSummaryPass.flush

        def recording_flush(self) -> None:
            events.append("flush")
            real_flush(self)

        with mock.patch.object(product_state_module._TerminalSummaryPass, "flush", recording_flush):
            with self.assertRaises(ProductStateCollectionCancelled):
                world.read(cancellation_requested=_cancel_on_call(_AFTER_BOTH_TERMINAL))
        self.assertEqual(events, ["enter", "exit", "flush"])
        self.assertEqual(self._entries(), set(TERMINAL))

    def test_flush_failure_never_masks_the_outcome(self) -> None:
        flush_calls = 0

        def failing_flush(self) -> None:
            nonlocal flush_calls
            flush_calls += 1
            raise OSError("cache disk gone")

        with mock.patch.object(product_state_module._TerminalSummaryPass, "flush", failing_flush):
            with self.subTest(outcome="cancelled"):
                with self.assertRaises(ProductStateCollectionCancelled):
                    _World(self.root).read(cancellation_requested=_cancel_on_call(_AFTER_OP_A))
            with self.subTest(outcome="real error"):
                with self.assertRaises(_Boom):
                    _World(self.root).read(cancellation_requested=_raise_on_call(_AFTER_OP_A))
            with self.subTest(outcome="normal read"):
                section = _World(self.root).read()
                self.assertEqual(section.health.state, "available")
                self.assertEqual(len(section.operations), len(ALL_OPERATIONS))
        self.assertEqual(flush_calls, 3)
        self.assertFalse(self.cache_path.exists())

    def test_unpinned_cancel_mid_page_persists_verified_terminal_summaries(self) -> None:
        world = _World(self.root)

        @contextmanager
        def unpinned_session(_operation_ids):
            yield False

        world.directory.read_session = unpinned_session
        with self.assertRaises(ProductStateCollectionCancelled):
            world.read(cancellation_requested=_cancel_on_call(_AFTER_OP_A))
        self.assertEqual(self._entries(), {"op-a-cancelled"})
        self._new_process()
        cold = _World(self.root)
        cold.read()
        self.assertEqual(cold.full_replays("op-a-cancelled"), 0)
        self.assertEqual(cold.artifact_reads.get("op-a-cancelled", 0), 0)
        self.assertEqual(self._entries(), set(TERMINAL))

    def test_real_error_still_persists_verified_summaries(self) -> None:
        with self.assertRaises(_Boom):
            _World(self.root).read(cancellation_requested=_raise_on_call(_AFTER_BOTH_TERMINAL))
        self.assertEqual(self._entries(), set(TERMINAL))


class BrokerSqliteFastPathTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(gc.collect)
        self.path = Path(directory.name) / "global.sqlite3"

    def _connect(self) -> sqlite3.Connection:
        host = types.SimpleNamespace(database_path=self.path, busy_timeout_ms=250)
        return broker_module.GlobalResourceBroker._connect(host)

    def test_constants(self) -> None:
        self.assertEqual(broker_module._BROKER_SQLITE_CACHE_SIZE_KIB, -16 * 1024)
        self.assertEqual(broker_module._BROKER_SQLITE_MMAP_BYTES, 128 * 1024 * 1024)

    def test_connect_sets_cache_size_and_posix_mmap(self) -> None:
        with closing(self._connect()) as connection:
            self.assertEqual(
                connection.execute("PRAGMA cache_size").fetchone()[0],
                broker_module._BROKER_SQLITE_CACHE_SIZE_KIB,
            )
            self.assertEqual(
                str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "delete")
            self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(connection.execute("PRAGMA trusted_schema").fetchone()[0], 0)
            mmap = connection.execute("PRAGMA mmap_size").fetchone()[0]
        with closing(sqlite3.connect(self.path)) as plain:
            default_mmap = plain.execute("PRAGMA mmap_size").fetchone()[0]
        if os.name == "nt":
            self.assertEqual(mmap, default_mmap)
        else:
            self.assertEqual(mmap, broker_module._BROKER_SQLITE_MMAP_BYTES)

    def test_mmap_is_skipped_on_windows_and_requested_on_posix(self) -> None:
        for name in ("nt", "posix"):
            with self.subTest(os_name=name):
                statements: list[str] = []
                real_connect = sqlite3.connect

                def recording_connect(*args, **kwargs):
                    connection = real_connect(*args, **kwargs)
                    connection.set_trace_callback(statements.append)
                    return connection

                # Swap only the broker's view of os; the real os module stays untouched.
                with mock.patch.object(broker_module, "os", types.SimpleNamespace(name=name)), \
                        mock.patch.object(broker_module.sqlite3, "connect", recording_connect):
                    connection = self._connect()
                connection.close()
                self.assertIn(
                    f"PRAGMA cache_size={broker_module._BROKER_SQLITE_CACHE_SIZE_KIB}", statements)
                requested = f"PRAGMA mmap_size={broker_module._BROKER_SQLITE_MMAP_BYTES}" in statements
                self.assertEqual(requested, name == "posix")


if __name__ == "__main__":
    unittest.main()
