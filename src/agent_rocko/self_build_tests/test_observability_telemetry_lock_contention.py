"""Observability reads and telemetry batches ride out a transient SQLite lock.

A rollback-journal writer holds the EXCLUSIVE lock while it commits, and on slow storage that can
outlast a reader's busy_timeout. ObservabilityAuthority.generation() and collectors() then got
"database is locked" and failed a product-state poll. They now run their read through
ObservabilityAuthority._read_retrying(), which retries only SQLITE_BUSY/SQLITE_LOCKED with a growing
pause (0.05 s doubling up to _READ_BUSY_MAX_DELAY_SECONDS) for at most _READ_BUSY_RETRY_SECONDS; any
other error is raised at once. A read changes nothing, so a retry cannot double-count.

TelemetryWriter._write_round(): when a row of a round meets a transient lock (BEGIN IMMEDIATE refused)
before any row of that round was saved (batch_state committed and uncommitted both 0), the error now
leaves write_batch so the whole round is written again through _run()'s existing BUSY_RETRIES loop,
instead of the row being counted failed. The final attempt, any non-lock row error, and a lock met
after earlier rows were already committed or are pending in the transaction keep the old per-row
handling, so the retry stays bounded and never repeats a partly saved round.

Pure unittest (the self-build harness runs python3 -I -B with unittest); real SQLite files in a
temporary directory; locks are real connections from this process. No network.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import agent_rocko.observability as observability
import agent_rocko.telemetry_writer as telemetry_writer
from agent_rocko.observability import ObservabilityAuthority, ObservabilityEvent
from agent_rocko.telemetry_writer import TelemetryWriter

_REAL_CONNECT = sqlite3.connect


def _locked(message: str = "database is locked", code: int | None = None) -> sqlite3.OperationalError:
    error = sqlite3.OperationalError(message)
    if code is not None:
        error.sqlite_errorcode = code
    return error


def _event(name: str) -> ObservabilityEvent:
    return ObservabilityEvent(
        schema_version=1, event_id=f"lock-{name}", occurred_at_ns=10, observed_at_ns=10,
        domain="metering", event_type="model.usage", source_id="lock-contention-test",
        source_cursor=f"lock-{name}", identities={"request_id": "lock-contention"}, dimensions={},
        measures={}, outcome="completed", confidence="verified",
        redaction_policy="agent-rocko.content-free-observability/1",
    )


def _authority_sink(authority):
    def sink(item):
        authority.append(_event(str(item["n"])))

    sink._observability_authority = authority
    return sink


def _queue_together(writer: TelemetryWriter, emit, count: int) -> None:
    """Queue every row before the writer thread can take one, so they form a single round."""
    with writer._ready:  # A re-entrant lock: emit() takes it again on this thread.
        for index in range(count):
            emit({"n": index})


class _StateStore:
    """A write_batch() whose rows are written by a scripted `row(n, state)`; it counts the rounds."""

    def __init__(self, row):
        self.row = row
        self.rounds = 0
        self.calls: list[tuple[int, int]] = []
        self.state: dict[str, object] = {}

    @contextmanager
    def write_batch(self):
        self.rounds += 1
        self.state = {"in_tx": False, "committed": 0, "uncommitted": 0}
        yield self.state
        self.state["committed"] += self.state["uncommitted"]
        self.state["uncommitted"] = 0
        self.state["in_tx"] = False

    def sink(self):
        def sink(item):
            self.calls.append((self.rounds, item["n"]))
            self.row(item["n"], self.state)

        sink._observability_authority = self
        return sink


class TestObservabilityTelemetryLockContention(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.database = Path(self._temporary.name) / "observability.sqlite3"
        self.authorities: list[ObservabilityAuthority] = []

    def tearDown(self) -> None:
        for authority in self.authorities:
            try:
                authority.close()
            except Exception:  # noqa: BLE001 - cleanup only
                pass
        self._temporary.cleanup()

    def _authority(self) -> ObservabilityAuthority:
        authority = ObservabilityAuthority(self.database)
        self.authorities.append(authority)
        return authority

    def _saved_generation(self) -> str:
        connection = _REAL_CONNECT(self.database)
        try:
            return str(connection.execute("SELECT generation FROM observability_meta").fetchone()[0])
        finally:
            connection.close()

    def _flaky_connections(self, authority, failures: list[sqlite3.OperationalError]) -> list[bool]:
        """Make the authority's next connections refuse with the given errors, then work."""
        original = authority._connection
        opened: list[bool] = []

        @contextmanager
        def flaky():
            opened.append(True)
            if failures:
                raise failures.pop(0)
            with original() as connection:
                yield connection

        authority._connection = flaky
        return opened

    def _impatient_connections(self, authority) -> list[bool]:
        """The store's connection with a 20 ms busy timeout from the start (the product waits 5 s inside
        SQLite, even during its journal-mode pragmas), so a held lock is reported instead of waited out."""
        opened: list[bool] = []

        @contextmanager
        def impatient():
            opened.append(True)
            connection = _REAL_CONNECT(
                authority.database_path, timeout=0.02, isolation_level=None, check_same_thread=False
            )
            try:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA busy_timeout=20")
                connection.execute("PRAGMA trusted_schema=OFF")
                if str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "persist":
                    connection.execute("PRAGMA journal_mode=PERSIST")
                connection.execute("PRAGMA synchronous=EXTRA")
                yield connection
            finally:
                connection.close()

        authority._connection = impatient
        return opened

    @contextmanager
    def _held_lock(self, begin: str, seconds: float):
        blocker = _REAL_CONNECT(self.database, isolation_level=None, check_same_thread=False, timeout=0)
        blocker.execute(begin)
        releaser = threading.Timer(seconds, blocker.rollback)
        releaser.start()
        try:
            yield
        finally:
            releaser.join()
            blocker.close()

    # a) generation() --------------------------------------------------------------------------------

    def test_generation_retries_a_transient_lock_then_caches(self) -> None:
        authority = self._authority()
        expected = self._saved_generation()
        authority._generation_cache = None
        opened = self._flaky_connections(authority, [_locked(), _locked("SQLITE_BUSY", code=5)])
        self.assertEqual(authority.generation(), expected)
        self.assertEqual(len(opened), 3, "two locked reads, then the one that succeeded")
        identity = authority._file_identity()
        if identity is not None and identity[1]:
            self.assertEqual(authority.generation(), expected)
            self.assertEqual(len(opened), 3, "the generation was not cached after the retried read")

    # b) collectors() --------------------------------------------------------------------------------

    def test_collectors_retry_a_transient_lock(self) -> None:
        authority = self._authority()
        definitions = observability.product_observability_collectors()
        authority.register_collectors(definitions)
        expected = {definition.collector_id for definition in definitions}
        opened = self._flaky_connections(authority, [_locked(), _locked("database table is locked", code=6)])
        rows = authority.collectors()
        self.assertEqual({row["collector_id"] for row in rows}, expected)
        self.assertEqual(len(opened), 3)

    # c) a real EXCLUSIVE lock held by another connection --------------------------------------------

    def test_generation_and_collectors_wait_out_a_real_exclusive_lock(self) -> None:
        authority = self._authority()
        authority.register_collectors(observability.product_observability_collectors())
        expected = self._saved_generation()
        authority._generation_cache = None
        opened = self._impatient_connections(authority)
        with self._held_lock("BEGIN EXCLUSIVE", 0.4):
            started = time.monotonic()
            generation = authority.generation()
            waited = time.monotonic() - started
        self.assertEqual(generation, expected)
        self.assertGreaterEqual(waited, 0.3, "the read did not wait for the lock")
        self.assertGreaterEqual(len(opened), 2, "the read was not retried")
        opened.clear()
        with self._held_lock("BEGIN EXCLUSIVE", 0.4):
            started = time.monotonic()
            rows = authority.collectors()
            waited = time.monotonic() - started
        self.assertEqual(len(rows), len(observability.product_observability_collectors()))
        self.assertGreaterEqual(waited, 0.3)
        self.assertGreaterEqual(len(opened), 2)

    # d) _read_retrying() bounds ---------------------------------------------------------------------

    def test_read_retrying_raises_other_errors_at_once(self) -> None:
        for error in (sqlite3.OperationalError("disk I/O error"), ValueError("not sqlite")):
            calls: list[bool] = []

            def read(error=error, calls=calls):
                calls.append(True)
                raise error

            with mock.patch.object(observability.time, "sleep") as slept:
                with self.assertRaises(type(error)) as raised:
                    ObservabilityAuthority._read_retrying(read)
            self.assertIs(raised.exception, error)
            self.assertEqual(len(calls), 1)
            slept.assert_not_called()

    def test_read_retrying_gives_up_after_its_bound(self) -> None:
        self.assertEqual(observability._READ_BUSY_RETRY_SECONDS, 10.0)
        self.assertEqual(observability._READ_BUSY_MAX_DELAY_SECONDS, 0.5)
        calls: list[float] = []

        def read():
            calls.append(time.monotonic())
            raise _locked()

        with mock.patch.object(observability, "_READ_BUSY_RETRY_SECONDS", 0.4):
            started = time.monotonic()
            with self.assertRaises(sqlite3.OperationalError):
                ObservabilityAuthority._read_retrying(read)
            elapsed = time.monotonic() - started
        self.assertGreaterEqual(len(calls), 2, "a transient lock was not retried")
        self.assertLess(elapsed, 0.4 + 0.5, "the retry outlasted its bound")
        # The pause grows: 0.05 s, then 0.1 s, ...
        self.assertGreaterEqual(calls[1] - calls[0], 0.04)

    def test_read_retrying_returns_the_first_successful_read(self) -> None:
        results = [_locked(), "value"]

        def read():
            result = results.pop(0)
            if isinstance(result, BaseException):
                raise result
            return result

        self.assertEqual(ObservabilityAuthority._read_retrying(read), "value")
        self.assertEqual(results, [])

    # e) telemetry writer: BEGIN IMMEDIATE refused on the first row ----------------------------------

    def test_writer_retries_a_round_whose_begin_met_a_lock(self) -> None:
        authority = self._authority()
        original = authority._begin_write
        begins: list[bool] = []

        def flaky_begin(connection):
            begins.append(True)
            if len(begins) == 1:
                raise _locked()
            return original(connection)

        authority._begin_write = flaky_begin
        with mock.patch.object(telemetry_writer, "RETRY_SECONDS", 0.01):
            writer = TelemetryWriter(coalesce_seconds=0.05)
            _queue_together(writer, writer.wrap(_authority_sink(authority)), 5)
            self.assertEqual(writer.stop(timeout=30), 0)
        self.assertEqual((writer.written, writer.failed), (5, 0))
        self.assertEqual(len(begins), 2, "the round was not written again after the lock")
        ids = [event["event_id"] for event in authority.query(limit=100)["events"]]
        self.assertEqual(ids, [f"lock-{index}" for index in range(5)])

    # f) a real lock held by another connection, released before the retries run out ----------------

    def test_writer_commits_every_row_after_a_real_lock_is_released(self) -> None:
        authority = self._authority()
        self._impatient_connections(authority)
        original = authority._begin_write
        refused: list[BaseException] = []

        def counted_begin(connection):
            try:
                return original(connection)
            except sqlite3.OperationalError as error:
                refused.append(error)
                raise

        authority._begin_write = counted_begin
        self.assertGreaterEqual(telemetry_writer.BUSY_RETRIES, 1)
        writer = TelemetryWriter(coalesce_seconds=0.01)
        emit = writer.wrap(_authority_sink(authority))
        with self._held_lock("BEGIN IMMEDIATE", 0.3):
            _queue_together(writer, emit, 6)
            time.sleep(0.1)  # The first attempt meets the lock.
        self.assertEqual(writer.stop(timeout=30), 0)
        self.assertTrue(refused, "BEGIN IMMEDIATE never met the held lock")
        self.assertTrue(all(telemetry_writer.transient_lock_error(error) for error in refused), refused)
        self.assertEqual((writer.written, writer.failed), (6, 0))
        ids = [event["event_id"] for event in authority.query(limit=100)["events"]]
        self.assertEqual(ids, [f"lock-{index}" for index in range(6)])

    # g) what is not retried -------------------------------------------------------------------------

    def test_writer_gives_up_when_the_lock_outlasts_its_retries(self) -> None:
        authority = self._authority()
        begins: list[bool] = []

        def locked_begin(connection):
            begins.append(True)
            raise _locked()

        authority._begin_write = locked_begin
        with mock.patch.object(telemetry_writer, "RETRY_SECONDS", 0.01):
            writer = TelemetryWriter(coalesce_seconds=0.05)
            _queue_together(writer, writer.wrap(_authority_sink(authority)), 3)
            self.assertEqual(writer.stop(timeout=30), 0)
        self.assertEqual((writer.written, writer.failed), (0, 3))
        # One refused BEGIN per retried round, then the final round tries (and fails) each row once.
        self.assertEqual(len(begins), telemetry_writer.BUSY_RETRIES + 3)
        self.assertEqual(authority.query(limit=10)["events"], [])

    def test_writer_does_not_retry_a_round_for_a_non_lock_row_error(self) -> None:
        def row(n, state):
            if n == 0:
                raise ValueError("a malformed row")
            state["in_tx"] = True

        store = _StateStore(row)
        with mock.patch.object(telemetry_writer, "RETRY_SECONDS", 0.01):
            writer = TelemetryWriter(coalesce_seconds=0.05)
            _queue_together(writer, writer.wrap(store.sink()), 3)
            self.assertEqual(writer.stop(timeout=30), 0)
        self.assertEqual(store.rounds, 1)
        self.assertEqual([n for _round, n in store.calls], [0, 1, 2])
        self.assertEqual((writer.written, writer.failed), (2, 1))

    def test_writer_does_not_retry_a_round_with_rows_already_saved_or_pending(self) -> None:
        for earlier in ("uncommitted", "committed"):
            locked_once: list[bool] = []

            def row(n, state, earlier=earlier, locked_once=locked_once):
                if n == 1 and not locked_once:
                    locked_once.append(True)
                    raise _locked()
                # "committed": the earlier row was committed on its own (as a segment rollover does).
                state["in_tx"] = earlier == "uncommitted" or n > 0

            store = _StateStore(row)
            with mock.patch.object(telemetry_writer, "RETRY_SECONDS", 0.01):
                writer = TelemetryWriter(coalesce_seconds=0.05)
                _queue_together(writer, writer.wrap(store.sink()), 3)
                self.assertEqual(writer.stop(timeout=30), 0)
            self.assertEqual(store.rounds, 1, earlier)
            self.assertEqual([n for _round, n in store.calls], [0, 1, 2], earlier)
            self.assertEqual((writer.written, writer.failed), (2, 1), earlier)


if __name__ == "__main__":
    unittest.main()
