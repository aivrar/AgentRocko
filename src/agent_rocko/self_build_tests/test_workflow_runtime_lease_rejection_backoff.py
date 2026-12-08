"""Wave 8: a scanned workflow whose job ends on a lease rejection backs off at its directory head.

Before, a scanned workflow whose run was refused its resource lease was launched again on every 5 s scan pass: the
launch cleared its retry entry, so each rejection started over at attempt 1. Now the job remembers the head it was
launched at and whether its own thread ended on GlobalResourceLeaseRejected; its exit records a growing delay at that
head (60 s, 300 s, 900 s, an hour). Any other exit, an ineligible check, fresh work or a moved head checks at once.
A stop request ends the dispatcher's scan without reading or recording anything more."""

import collections
import threading
import time
import unittest
from types import SimpleNamespace

from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from agent_rocko.orchestration_workflow_runtime import _SCAN_RETRY_SECONDS, BoundedWorkflowRuntime
from agent_rocko.workflow_completion_delivery import WorkflowScanStopped

WF = "workflow-lease"
HEAD = (7, "head-7")


class _NoStore:
    def __getattr__(self, name):
        raise AssertionError(f"the store was used after stop: {name}")


def _runtime(*, rejected=True, eligible=True):
    """A runtime with only the parts the launch, the exit and the scan use; no store, controller or threads."""
    runtime = BoundedWorkflowRuntime.__new__(BoundedWorkflowRuntime)
    runtime.max_active = 4
    runtime.operation_log = None
    runtime._lock = threading.Lock()
    runtime._stop = threading.Event()
    runtime._wake = threading.Event()
    runtime._held = False
    runtime._jobs, runtime._pending, runtime._deferred = {}, {}, {}
    runtime._hint_lock = threading.Lock()
    runtime._directory_memo, runtime._settled, runtime._scan_retry = {}, {}, {}
    runtime._failures = collections.deque(maxlen=16)
    runtime._cleanup_required, runtime._cleanup_workflows = False, set()
    runtime._state = "running"
    runtime.store = _NoStore()
    runtime.controller = SimpleNamespace(session=None)
    runtime.settled = []
    runtime._settle_exited = runtime.settled.append
    runtime.eligible = eligible
    runtime._eligible = lambda workflow_id, **_: runtime.eligible
    runtime.rejected = rejected
    runtime.go = threading.Semaphore(0)  # A job runs only once the test has seen it launched.

    def worker(workflow_id, job):
        runtime.go.acquire(timeout=5)
        if runtime.rejected:
            runtime._failure(workflow_id, GlobalResourceLeaseRejected("lease rejected"))

    runtime._worker = worker
    return runtime


class LeaseRejectionBackoffTest(unittest.TestCase):
    def launch_and_exit(self, runtime, workflow_id=WF, head=HEAD):
        with runtime._lock:
            runtime._pending[workflow_id] = head
        runtime._launch_pending()
        job = runtime._jobs[workflow_id]
        self.assertEqual(job.directory_head, head)
        runtime.go.release()
        job.thread.join(5)
        self.assertFalse(job.thread.is_alive())
        runtime._launch_pending()  # Reaps the exited job: _job_exited, then _settle_exited.
        self.assertNotIn(workflow_id, runtime._jobs)
        return job

    def expire(self, runtime, workflow_id=WF):
        """The delay has passed (the entry and its attempt count stay); the scan may enqueue it again."""
        with runtime._hint_lock:
            head, attempts, _ = runtime._scan_retry[workflow_id]
            runtime._scan_retry[workflow_id] = (head, attempts, 0.0)
        self.assertFalse(runtime._scan_retry_waiting(workflow_id, head))
        self.assertIn(workflow_id, runtime._scan_retry)

    def assert_waiting(self, runtime, attempts, delay, head=HEAD):
        entry = runtime._scan_retry[WF]
        self.assertEqual(entry[:2], (head, attempts))
        left = entry[2] - time.monotonic()
        self.assertTrue(delay - 5 < left <= delay, left)
        self.assertTrue(runtime._scan_retry_waiting(WF, head))

    def test_repeated_rejections_at_one_head_grow_the_delay(self):
        runtime = _runtime()
        for attempts in (1, 2, 3):
            job = self.launch_and_exit(runtime)
            self.assertTrue(job.lease_rejected)
            self.assert_waiting(runtime, attempts, _SCAN_RETRY_SECONDS[attempts - 1])
            self.expire(runtime)
        self.assertEqual(runtime.settled, [WF, WF, WF])
        self.assertEqual(list(runtime._failures), ["GlobalResourceLeaseRejected"] * 3)

    def test_rejection_reported_from_another_thread_does_not_mark_the_job(self):
        runtime = _runtime(rejected=False)
        with runtime._lock:
            runtime._pending[WF] = HEAD
        runtime._launch_pending()
        job = runtime._jobs[WF]
        runtime._failure(WF, GlobalResourceLeaseRejected("not the job's own thread"))
        runtime.go.release()
        job.thread.join(5)
        runtime._launch_pending()
        self.assertFalse(job.lease_rejected)
        self.assertNotIn(WF, runtime._scan_retry)

    def test_exit_without_rejection_clears_the_retry(self):
        runtime = _runtime()
        self.launch_and_exit(runtime)
        self.expire(runtime)
        runtime.rejected = False
        job = self.launch_and_exit(runtime)
        self.assertFalse(job.lease_rejected)
        self.assertNotIn(WF, runtime._scan_retry)
        self.assertFalse(runtime._scan_retry_waiting(WF, HEAD))

    def test_ineligible_check_clears_the_retry(self):
        runtime = _runtime()
        self.launch_and_exit(runtime)
        self.expire(runtime)
        runtime.eligible = False
        with runtime._lock:
            runtime._pending[WF] = HEAD
        runtime._launch_pending()
        self.assertNotIn(WF, runtime._jobs)
        self.assertNotIn(WF, runtime._scan_retry)
        self.assertFalse(runtime._scan_retry_waiting(WF, HEAD))

    def test_fresh_work_clears_the_retry_and_is_never_backed_off(self):
        runtime = _runtime()
        self.launch_and_exit(runtime)
        self.assertTrue(runtime._scan_retry_waiting(WF, HEAD))
        runtime._enqueue(WF)
        self.assertNotIn(WF, runtime._scan_retry)
        self.assertFalse(runtime._scan_retry_waiting(WF, HEAD))
        self.assertEqual(runtime._pending, {WF: None})
        runtime._launch_pending()
        job = runtime._jobs[WF]
        self.assertIsNone(job.directory_head)
        runtime.go.release()
        job.thread.join(5)
        runtime._launch_pending()
        self.assertTrue(job.lease_rejected)
        self.assertNotIn(WF, runtime._scan_retry)  # Fresh work (no head) clears instead of backing off.

    def test_moved_head_checks_at_once_and_starts_over(self):
        runtime = _runtime()
        self.launch_and_exit(runtime)
        self.expire(runtime)
        self.launch_and_exit(runtime)
        self.assert_waiting(runtime, 2, _SCAN_RETRY_SECONDS[1])
        moved = (8, "head-8")
        self.assertFalse(runtime._scan_retry_waiting(WF, moved))
        self.assertNotIn(WF, runtime._scan_retry)
        self.launch_and_exit(runtime, head=moved)
        self.assert_waiting(runtime, 1, _SCAN_RETRY_SECONDS[0], head=moved)

    def test_failed_check_still_reports_attempts_and_delay(self):
        runtime = _runtime()
        recorded = []
        runtime._record_failure = lambda workflow_id, error_type, **details: recorded.append(details)
        for attempts in (1, 2):
            runtime._scan_check_failed(WF, HEAD, ValueError("unreadable"))
            diagnostic = recorded[-1]["scan_diagnostic"]
            self.assertEqual((diagnostic["retry_attempt"], diagnostic["retry_in_seconds"]),
                             (attempts, _SCAN_RETRY_SECONDS[attempts - 1]))
            self.assert_waiting(runtime, attempts, _SCAN_RETRY_SECONDS[attempts - 1])


class StopEndsTheScanTest(unittest.TestCase):
    def test_directory_item_stops_before_reading(self):
        runtime = _runtime()
        runtime._stop.set()
        descriptor = SimpleNamespace(sequence=1, head_hash="h", stream_id="s", operation_id="o")
        with self.assertRaises(WorkflowScanStopped):
            runtime._directory_item(descriptor, use_hint=True, _state_out={}, _stop=runtime._stop)

    def test_directory_page_stops_before_enumerating(self):
        runtime = _runtime()
        runtime._stop.set()
        page = runtime._directory_page(None, 32, "workflow.run_requested", _scan_hints=True)
        self.assertEqual(page["items"], [])
        self.assertEqual(page["failures"], [])
        self.assertTrue(page["incomplete"])
        self.assertFalse(page["has_more"])

    def dispatcher(self, page_of):
        runtime = _runtime()
        calls = collections.defaultdict(list)
        runtime._credit_sleep = lambda: calls["credit"].append(1)
        runtime._launch_pending = lambda fresh_only=False: calls["launch"].append(fresh_only)
        runtime._dispatch_delay = lambda seconds: 0.01
        runtime._directory_page = lambda *args, **kwargs: page_of(runtime, calls)
        runtime._record_failure = lambda *args, **kwargs: calls["failure"].append(args)
        runtime._enqueue = lambda *args, **kwargs: calls["enqueue"].append(args)
        runtime._halt = lambda **kwargs: calls["halt"].append(kwargs)
        runtime._first_pass_line = lambda first: calls["first"].append(first)
        thread = threading.Thread(target=runtime._dispatch, daemon=True)
        return runtime, calls, thread

    def test_dispatch_with_stop_set_reads_nothing(self):
        runtime, calls, thread = self.dispatcher(lambda runtime, calls: self.fail("page read after stop"))
        runtime._stop.set()
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(calls["launch"], [])
        self.assertEqual(calls["failure"], [])

    def test_dispatch_stops_between_page_rows(self):
        def page_of(runtime, calls):
            calls["pages"].append(1)
            runtime._stop.set()  # The stop comes while the page is read.
            return {"items": [{"workflow_id": WF, "has_run_request": True, "status": "running"}],
                    "next_cursor": None, "has_more": False, "failed_count": 2, "incomplete": True,
                    "failures": ["ValueError", "KeyError"], "failure_details": [None, None],
                    "_head_hints": {WF: HEAD}, "_state_hints": {}}

        runtime, calls, thread = self.dispatcher(page_of)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(calls["pages"], [1])
        self.assertEqual(calls["failure"], [])  # No failure row recorded after the stop.
        self.assertEqual(calls["enqueue"], [])
        self.assertEqual(calls["halt"], [])


if __name__ == "__main__":
    unittest.main()
