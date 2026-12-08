"""CLI12: telemetry rows that arrive close together share one SQLite transaction, shutdown still ends the wait at
once, and each observability connection uses a 64 MiB page cache (upgraded from 16 MiB in Wave 10) without weakening durability."""

from __future__ import annotations

import inspect
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko.observability import (
    CollectorDefinition,
    ObservabilityAuthority,
    OperationLogSinkQueue,
)
from agent_rocko.telemetry_writer import TelemetryWriter

GAP_SECONDS = 0.012  # Well inside the 50 ms default window, like a started/completed pair.
INVALID = (-0.01, -1, 1.01, 2, True, False, float("nan"), float("inf"), float("-inf"), "0.05", None)


def _wait_until(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def _audit_row(index: int) -> dict:
    return {
        "event_type": "capability.invoke.completed",
        "request_id": f"cli12-{index}",
        "capability_id": "settings.read",
        "principal_id": "qa",
        "transport": "internal",
        "remote": False,
        "elapsed_ms": 1,
    }


class Cli12TelemetryCoalesceAndCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "observability.sqlite3"
        self.authority = ObservabilityAuthority(self.db_path)

    def _recording_sink(self) -> tuple[list, object]:
        rows: list = []

        def sink(record):
            rows.append(dict(record))

        sink._observability_authority = self.authority
        return rows, sink

    def _assert_has_coalesce_parameter(self, cls) -> None:
        self.assertIn("coalesce_seconds", inspect.signature(cls.__init__).parameters,
                      f"{cls.__name__} must accept coalesce_seconds")

    def test_telemetry_writer_coalesces_rapid_pair_into_one_write_batch(self) -> None:
        self.authority.register_collector(
            CollectorDefinition("application-service-audit", "1.0.0", ("operation",), "live",
                                60_000_000_000, 1000, "application.audit")
        )
        sink = self.authority.application_service_audit_sink("application-service-audit")
        self.assertIs(getattr(sink, "_observability_authority", None), self.authority)
        with mock.patch.object(self.authority, "write_batch", wraps=self.authority.write_batch) as write_batch:
            writer = TelemetryWriter(report_seconds=3600)
            try:
                emit = writer.wrap(sink)
                emit(_audit_row(1))
                time.sleep(GAP_SECONDS)
                emit(_audit_row(2))
                self.assertTrue(_wait_until(lambda: writer.written + writer.failed >= 2))
            finally:
                writer.stop(timeout=5)
            self.assertEqual(writer.written, 2)
            self.assertEqual(writer.failed, 0)
            self.assertEqual(write_batch.call_count, 1, "two rows 12 ms apart must share one transaction")
        self.assertEqual(len(self.authority.query(limit=20)["events"]), 2)

    def test_operation_log_sink_queue_coalesces_rapid_pair_and_closes_cleanly(self) -> None:
        rows, sink = self._recording_sink()
        with mock.patch.object(self.authority, "write_batch", wraps=self.authority.write_batch) as write_batch:
            sink_queue = OperationLogSinkQueue(sink)
            try:
                sink_queue({"event_type": "capability.invoke.started", "n": 1})
                time.sleep(GAP_SECONDS)
                sink_queue({"event_type": "capability.invoke.completed", "n": 2})
                self.assertTrue(sink_queue.flush(timeout=10))
            finally:
                totals = sink_queue.close(timeout=5)
            self.assertEqual(write_batch.call_count, 1, "two rows 12 ms apart must share one transaction")
        self.assertEqual([row["n"] for row in rows], [1, 2])
        self.assertEqual(sink_queue.written, 2)
        self.assertEqual(sink_queue.failed, 0)
        self.assertEqual(sink_queue.dropped, 0)
        self.assertEqual(totals["left_at_close"], 0)
        self.assertEqual(sink_queue._queue.unfinished_tasks, 0)
        self.assertFalse(sink_queue._thread.is_alive())

    def test_stop_and_close_end_an_active_coalesce_window_at_once(self) -> None:
        self._assert_has_coalesce_parameter(TelemetryWriter)
        self._assert_has_coalesce_parameter(OperationLogSinkQueue)

        rows, sink = self._recording_sink()
        writer = TelemetryWriter(report_seconds=3600, coalesce_seconds=1.0)
        stopped = None
        try:
            writer.wrap(sink)({"n": 1})
            self.assertTrue(_wait_until(lambda: writer.pending() == 0))
            time.sleep(0.02)  # The writer holds the row and waits in its 1 s window.
            started = time.monotonic()
            stopped = writer.stop(timeout=5)
            elapsed = time.monotonic() - started
        finally:
            if stopped is None:  # Stop only once: the measured stop() above already ran on success.
                writer.stop(timeout=5)
        self.assertEqual(stopped, 0)
        self.assertLess(elapsed, 0.5, "stop() must not wait out the coalesce window")
        self.assertEqual(writer.written, 1)
        self.assertEqual(rows, [{"n": 1}])

        rows, sink = self._recording_sink()
        sink_queue = OperationLogSinkQueue(sink, coalesce_seconds=1.0)
        totals = None
        try:
            sink_queue({"n": 2})
            self.assertTrue(_wait_until(lambda: sink_queue._queue.qsize() == 0))
            time.sleep(0.02)  # The worker holds the row and waits in its 1 s window.
            started = time.monotonic()
            totals = sink_queue.close(timeout=5)
            elapsed = time.monotonic() - started
        finally:
            # close() always enqueues a None sentinel, so a second call would leave an unfinished task behind.
            if totals is None:
                sink_queue.close(timeout=5)
        self.assertLess(elapsed, 0.5, "close() must not wait out the coalesce window")
        self.assertFalse(sink_queue._thread.is_alive())
        self.assertEqual(sink_queue.written, 1)
        self.assertEqual(totals["left_at_close"], 0)
        self.assertEqual(sink_queue._queue.unfinished_tasks, 0)
        self.assertEqual(rows, [{"n": 2}])

    def test_invalid_coalesce_seconds_raise_value_error(self) -> None:
        self._assert_has_coalesce_parameter(TelemetryWriter)
        self._assert_has_coalesce_parameter(OperationLogSinkQueue)
        for value in INVALID:
            with self.subTest(cls="TelemetryWriter", value=value):
                with self.assertRaises(ValueError):
                    TelemetryWriter(report_seconds=3600, coalesce_seconds=value)
            with self.subTest(cls="OperationLogSinkQueue", value=value):
                with self.assertRaises(ValueError):
                    OperationLogSinkQueue(lambda record: None, coalesce_seconds=value)
        for value in (0, 0.0, 0.05, 1, 1.0):
            writer = TelemetryWriter(report_seconds=3600, coalesce_seconds=value)
            self.assertEqual(writer.stop(timeout=5), 0)
            sink_queue = OperationLogSinkQueue(lambda record: None, coalesce_seconds=value)
            self.assertEqual(sink_queue.close(timeout=5)["left_at_close"], 0)

    def test_connection_uses_16_mib_cache_and_keeps_durability(self) -> None:
        with self.authority._connection() as connection:
            # Wave 10 upgraded the page cache from 16 MiB (-16384) to 64 MiB (-65536).
            self.assertEqual(connection.execute("PRAGMA cache_size").fetchone()[0], -65536)
            self.assertEqual(str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "persist")
            # SQLite reports synchronous EXTRA as 3 (FULL is 2); durability must stay at EXTRA.
            self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 3)
            self.assertEqual(connection.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
