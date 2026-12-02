"""CLI15: OperationLogSinkQueue.close() is idempotent and does not leak unfinished_tasks."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from agent_rocko.observability import (
    CollectorDefinition,
    ObservabilityAuthority,
    OperationLogSinkQueue,
)


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def _audit_row(index: int) -> dict:
    return {
        "event_type": "capability.invoke.completed",
        "request_id": f"cli15-{index}",
        "capability_id": "settings.read",
        "principal_id": "qa",
        "transport": "internal",
        "remote": False,
        "elapsed_ms": 1,
    }


class Cli15LogSinkQueueCloseIdempotentTests(unittest.TestCase):
    def _report_log(self) -> tuple[list, object]:
        events: list[dict] = []
        lock = threading.Lock()

        def report(**kwargs):
            with lock:
                events.append(dict(kwargs))

        return events, report

    def _closed_count(self, events: list) -> int:
        return sum(1 for event in events if event.get("event_type") == "observability.log_sink_closed")

    def _assert_idle_after_close(self, sink_queue: OperationLogSinkQueue, totals: dict) -> None:
        self.assertEqual(sink_queue._queue.unfinished_tasks, 0)
        self.assertEqual(sink_queue._queue.qsize(), 0)
        self.assertTrue(sink_queue.flush(timeout=0.5))
        self.assertEqual(totals["left_at_close"], 0)
        self.assertEqual(totals["queued"], 0)
        self.assertFalse(sink_queue._thread.is_alive())

    def _close_three_times(self, sink_queue: OperationLogSinkQueue, events: list) -> list[dict]:
        totals = []
        for _ in range(3):
            totals.append(sink_queue.close(timeout=5))
            self._assert_idle_after_close(sink_queue, totals[-1])
            self.assertLessEqual(self._closed_count(events), 1)
        self.assertEqual(self._closed_count(events), 1)
        return totals

    def test_repeated_close_on_empty_queue(self) -> None:
        events, report = self._report_log()
        sink_queue = OperationLogSinkQueue(lambda record: None, report=report)
        self._close_three_times(sink_queue, events)

    def test_repeated_close_after_plain_sink_writes(self) -> None:
        events, report = self._report_log()
        rows: list[dict] = []
        sink_queue = OperationLogSinkQueue(lambda record: rows.append(dict(record)), report=report)
        sink_queue({"n": 1})
        sink_queue({"n": 2})
        self.assertTrue(sink_queue.flush(timeout=5))
        self._close_three_times(sink_queue, events)
        self.assertEqual([row["n"] for row in rows], [1, 2])
        self.assertEqual(sink_queue.written, 2)

    def test_repeated_close_after_authority_sink_writes(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        authority = ObservabilityAuthority(Path(tmp.name) / "observability.sqlite3")
        authority.register_collector(
            CollectorDefinition(
                "application-service-audit",
                "1.0.0",
                ("operation",),
                "live",
                60_000_000_000,
                1000,
                "application.audit",
            )
        )
        sink = authority.application_service_audit_sink("application-service-audit")
        events, report = self._report_log()
        sink_queue = OperationLogSinkQueue(sink, report=report)
        sink_queue(_audit_row(1))
        sink_queue(_audit_row(2))
        self.assertTrue(sink_queue.flush(timeout=5))
        self._close_three_times(sink_queue, events)
        self.assertEqual(sink_queue.written, 2)
        self.assertEqual(sink_queue.failed, 0)

    def test_close_wakes_coalesce_wait_then_repeated_close(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        authority = ObservabilityAuthority(Path(tmp.name) / "observability.sqlite3")
        rows: list[dict] = []

        def sink(record):
            rows.append(dict(record))

        sink._observability_authority = authority
        events, report = self._report_log()
        sink_queue = OperationLogSinkQueue(sink, report=report, coalesce_seconds=1.0)
        try:
            sink_queue({"n": 1})
            self.assertTrue(_wait_until(lambda: sink_queue._queue.qsize() == 0))
            time.sleep(0.02)
            started = time.monotonic()
            first = sink_queue.close(timeout=5)
            elapsed = time.monotonic() - started
        except Exception:
            sink_queue.close(timeout=5)
            raise
        self.assertLess(elapsed, 0.5, "close() must wake an active coalesce wait immediately")
        self._assert_idle_after_close(sink_queue, first)
        self.assertEqual(rows, [{"n": 1}])
        self.assertEqual(sink_queue.written, 1)
        second = sink_queue.close(timeout=5)
        third = sink_queue.close(timeout=5)
        self._assert_idle_after_close(sink_queue, second)
        self._assert_idle_after_close(sink_queue, third)
        self.assertEqual(self._closed_count(events), 1)

    def test_close_wakes_idle_wait_then_repeated_close(self) -> None:
        events, report = self._report_log()
        sink_queue = OperationLogSinkQueue(lambda record: None, report=report)
        try:
            time.sleep(0.05)
            started = time.monotonic()
            first = sink_queue.close(timeout=5)
            elapsed = time.monotonic() - started
        except Exception:
            sink_queue.close(timeout=5)
            raise
        self.assertLess(elapsed, 0.5, "close() must wake an idle wait immediately")
        self._assert_idle_after_close(sink_queue, first)
        second = sink_queue.close(timeout=5)
        third = sink_queue.close(timeout=5)
        self._assert_idle_after_close(sink_queue, second)
        self._assert_idle_after_close(sink_queue, third)
        self.assertEqual(self._closed_count(events), 1)

    def test_concurrent_close_while_live(self) -> None:
        events, report = self._report_log()
        rows: list[dict] = []
        sink_queue = OperationLogSinkQueue(lambda record: rows.append(dict(record)), report=report)
        sink_queue({"n": 1})
        parties = 8
        barrier = threading.Barrier(parties)
        totals: list[dict | None] = [None] * parties
        errors: list[BaseException] = []

        def worker(index: int) -> None:
            try:
                barrier.wait(timeout=5)
                totals[index] = sink_queue.close(timeout=5)
            except BaseException as error:
                errors.append(error)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(parties)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(errors, [])
        for thread in threads:
            self.assertFalse(thread.is_alive())
        for item in totals:
            self.assertIsNotNone(item)
            self._assert_idle_after_close(sink_queue, item)
        self.assertEqual(self._closed_count(events), 1)
        self.assertEqual(sink_queue.written, 1)
        self.assertEqual(rows, [{"n": 1}])


if __name__ == "__main__":
    unittest.main()
