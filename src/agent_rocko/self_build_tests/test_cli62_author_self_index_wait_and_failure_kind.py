"""CLI62: a self-build author step waits (bounded) for the self-index monitor's startup refresh instead of refusing at
once, stops waiting as soon as the refresh ends, fails or the monitor stops, and raises the model cancellation (never
a refusal) when cancelled. log_failure classifies candidate_limit_reached as a resource failure."""

import inspect
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from agent_rocko import cli_job_fabric
from agent_rocko.log_failure import failure_of
from agent_rocko.model_provider import ModelExecutionCancelled

STALE = "the code index is behind the installed source"
PROBLEM_TARGET = "agent_rocko.self_build_workspace.self_build_index_problem"


class FakeMonitor:
    def __init__(self, *, building=False, pending=False, failure=None, stopping=False):
        self.building, self.pending, self.failure = building, pending, failure
        self.stopping = threading.Event()
        if stopping:
            self.stopping.set()


class FakeIndex:
    """Stands in for the index problem: a function of whether the index is current; `on_read` runs inside a read,
    before it returns, to model state that changes while the read is in flight."""

    def __init__(self, current=False, on_read=None):
        self.current, self.on_read, self.reads = current, on_read, 0

    def __call__(self, graph):
        self.reads += 1
        answer = None if self.current else STALE
        if self.on_read is not None:
            self.on_read(self.reads)
        return answer


def _fabric(monitor):
    return SimpleNamespace(implementation_graph=object(), self_index=monitor, self_build=SimpleNamespace())


class AuthorSelfIndexWaitTest(unittest.TestCase):
    def _helper(self):
        helper = getattr(cli_job_fabric, "_wait_for_author_self_index", None)
        self.assertIsNotNone(helper, "cli_job_fabric._wait_for_author_self_index is missing")
        return helper

    def _run(self, helper, monitor, index, **kwargs):
        with mock.patch.object(cli_job_fabric, "_AUTHOR_SELF_INDEX_WAIT_SECONDS", 2.0, create=True), \
                mock.patch.object(cli_job_fabric, "_AUTHOR_SELF_INDEX_POLL_SECONDS", 0.01, create=True), \
                mock.patch(PROBLEM_TARGET, index):
            started = time.monotonic()
            try:
                return helper(_fabric(monitor), **kwargs), time.monotonic() - started
            finally:
                self.elapsed = time.monotonic() - started

    def test_current_index_returns_none_at_once(self):
        helper = self._helper()
        index = FakeIndex(current=True)
        result, elapsed = self._run(helper, FakeMonitor(building=True), index)
        self.assertIsNone(result)
        self.assertEqual(index.reads, 1)
        self.assertLess(elapsed, 0.5)

    def test_a_building_or_pending_then_current_returns_none(self):
        helper = self._helper()
        for flag in ("building", "pending"):
            with self.subTest(flag=flag):
                monitor = FakeMonitor(**{flag: True})
                index = FakeIndex()

                def finish(read, monitor=monitor, index=index, flag=flag):
                    if read == 3:  # The refresh finishes after a few polls.
                        index.current = True
                        setattr(monitor, flag, False)

                index.on_read = finish
                events = []
                result, elapsed = self._run(helper, monitor, index, on_stream_event=events.append,
                                            provider="claude")
                self.assertIsNone(result)
                self.assertEqual(index.reads, 4)
                self.assertLess(elapsed, 1.5)
                self.assertEqual(len(events), 1)

    def test_b_not_catching_up_returns_reason_without_waiting(self):
        helper = self._helper()
        cases = {
            "idle": FakeMonitor(),
            "failed": FakeMonitor(building=True, failure="refresh failed"),
            "stopping": FakeMonitor(pending=True, stopping=True),
            "no_monitor": None,
        }
        for name, monitor in cases.items():
            with self.subTest(case=name):
                index = FakeIndex()
                events = []
                result, elapsed = self._run(helper, monitor, index, on_stream_event=events.append)
                self.assertEqual(result, STALE)
                self.assertEqual(index.reads, 1)
                self.assertEqual(events, [])
                self.assertLess(elapsed, 0.5)

    def test_c_refresh_ends_or_fails_without_clearing_breaks_promptly(self):
        helper = self._helper()

        def ended(monitor):
            monitor.building = False

        def failed(monitor):
            monitor.failure = "refresh failed"

        def stopped(monitor):
            monitor.stopping.set()

        for name, change in (("ended", ended), ("failed", failed), ("stopped", stopped)):
            with self.subTest(case=name):
                monitor = FakeMonitor(building=True)
                index = FakeIndex()
                timer = threading.Timer(0.05, change, args=(monitor,))
                timer.start()
                try:
                    result, elapsed = self._run(helper, monitor, index)
                finally:
                    timer.cancel()
                self.assertEqual(result, STALE)
                self.assertLess(elapsed, 1.0)  # Well before the 2.0s timeout.

    def test_wait_is_bounded_by_the_timeout(self):
        helper = self._helper()
        with mock.patch.object(cli_job_fabric, "_AUTHOR_SELF_INDEX_WAIT_SECONDS", 0.1, create=True), \
                mock.patch.object(cli_job_fabric, "_AUTHOR_SELF_INDEX_POLL_SECONDS", 0.01, create=True), \
                mock.patch(PROBLEM_TARGET, FakeIndex()):
            started = time.monotonic()
            result = helper(_fabric(FakeMonitor(building=True)))
            elapsed = time.monotonic() - started
        self.assertEqual(result, STALE)
        self.assertGreaterEqual(elapsed, 0.09)
        self.assertLess(elapsed, 1.0)

    def test_d_cancellation_during_wait_raises_cancelled(self):
        helper = self._helper()
        monitor = FakeMonitor(building=True)
        cancellation = threading.Event()
        timer = threading.Timer(0.05, cancellation.set)
        timer.start()
        try:
            with self.assertRaises(ModelExecutionCancelled):
                self._run(helper, monitor, FakeIndex(), cancellation=cancellation)
        finally:
            timer.cancel()
        self.assertLess(self.elapsed, 1.0)

    def test_stale_initial_read_overlapping_completion_waits_for_current_graph(self):
        """The refresh publishes a current index and clears its flags while the first graph read is in flight:
        the stale answer of that read must not become a refusal."""
        helper = self._helper()
        monitor = FakeMonitor(building=True, pending=True)
        index = FakeIndex()

        def publish(read, monitor=monitor, index=index):
            if read == 1:
                index.current = True
                monitor.building = monitor.pending = False

        index.on_read = publish
        result, elapsed = self._run(helper, monitor, index)
        self.assertIsNone(result)
        self.assertEqual(index.reads, 2)
        self.assertLess(elapsed, 1.0)

    def test_stale_poll_read_overlapping_completion_waits_for_current_graph(self):
        helper = self._helper()
        monitor = FakeMonitor(building=True)
        index = FakeIndex()

        def publish(read, monitor=monitor, index=index):
            if read == 2:
                index.current = True
                monitor.building = False

        index.on_read = publish
        result, elapsed = self._run(helper, monitor, index)
        self.assertIsNone(result)
        self.assertEqual(index.reads, 3)
        self.assertLess(elapsed, 1.0)

    def test_cancellation_during_the_poll_that_ends_the_wait_raises_cancelled(self):
        helper = self._helper()

        def ends(monitor):
            monitor.building = False

        def fails(monitor):
            monitor.failure = "refresh failed"

        for name, change in (("ends", ends), ("fails", fails)):
            with self.subTest(case=name):
                monitor = FakeMonitor(building=True)
                cancellation = threading.Event()
                index = FakeIndex()

                def during_poll(read, monitor=monitor, cancellation=cancellation, change=change):
                    if read == 2:
                        change(monitor)
                        cancellation.set()

                index.on_read = during_poll
                with self.assertRaises(ModelExecutionCancelled):
                    self._run(helper, monitor, index, cancellation=cancellation)
                self.assertEqual(index.reads, 2)
                self.assertLess(self.elapsed, 1.0)

    def test_author_step_uses_the_wait(self):
        self._helper()
        source = inspect.getsource(cli_job_fabric.run_self_build_author)
        self.assertIn("_wait_for_author_self_index(", source)
        self.assertIn("_author_refused(self_build_refresh_guidance(reason))", source)


class CandidateLimitFailureKindTest(unittest.TestCase):
    @staticmethod
    def _kind(code):
        failure = failure_of({"event_type": "self_build.step.failed", "level": "ERROR", "outcome": "failed",
                              "details": {"error_code": code}})
        return None if failure is None else failure["kind"]

    def test_e_candidate_limit_reached_is_resource(self):
        for code in ("candidate_limit_reached", "executor_error:candidate_limit_reached"):
            with self.subTest(code=code):
                self.assertEqual(self._kind(code), "resource")

    def test_e_existing_classifications_unchanged(self):
        for code, kind in (("no_progress_followup", "input"), ("no_progress", "clock"),
                           ("context_budget_exhausted", "resource"), ("cli62_custom_unlisted_word", "unknown")):
            with self.subTest(code=code):
                self.assertEqual(self._kind(code), kind)


def test_cli62_author_self_index_wait_and_failure_kind():
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite([loader.loadTestsFromTestCase(AuthorSelfIndexWaitTest),
                                loader.loadTestsFromTestCase(CandidateLimitFailureKindTest)])
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors


if __name__ == "__main__":
    unittest.main()
