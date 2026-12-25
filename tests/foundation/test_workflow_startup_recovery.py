"""Startup recovery after a shutdown or a power cut.

A new dispatcher first releases the coordinator leases a dead process left, then reads the newest workflows, and only
then walks the historical scan (after a short grace when older workflows remain). stop() leaves no lease behind.
Offline: the store, broker, journal and controller are stand-ins; the runtime's own code runs."""

import collections
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from agent_rocko import orchestration_workflow_runtime as module
from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime


def _stream(operation_id):
    return "stream-" + operation_id


def _suffix(number):
    return module._digest(_stream(f"operation-{number:04d}"))[:32]


class _Lease:
    def __init__(self, held, name):
        self.held, self.name = held, name
        held.add(name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.held.discard(self.name)
        return False


class _Store:
    """Workflows 0..count-1; a higher number is newer."""

    def __init__(self, count):
        self.count, self.held, self.creation_reads = count, set(), []

    def descriptor(self, number):
        operation_id = f"operation-{number:04d}"
        return SimpleNamespace(stream_id=_stream(operation_id), operation_id=operation_id,
                               sequence=1, head_hash=f"head-{number}")

    def enumerate_workflow_creations(self, *, session, before=None, limit=32):
        self.creation_reads.append(before)
        top = self.count if before is None else before[0]
        return tuple((self.descriptor(n), n) for n in range(top - 1, max(-1, top - 1 - limit), -1))

    def enumerate_streams(self, *, at_or_after_stream_id, limit, **_):
        numbers = [n for n in range(self.count) if self.descriptor(n).stream_id >= at_or_after_stream_id]
        return tuple(self.descriptor(n) for n in numbers[:limit])

    def acquire_execution_lease(self, name):
        if name in self.held:
            raise HarnessExecutionLeaseUnavailable("held")
        return _Lease(self.held, name)


class _Broker:
    def __init__(self):
        self.views, self.released = {}, []

    def add(self, request, status="active"):
        lease_id = f"lease-{len(self.views)}"
        receipt = SimpleNamespace(lease_id=lease_id, fencing_token=len(self.views) + 1, request=request)
        self.views[lease_id] = SimpleNamespace(status=status, receipt=receipt)
        return receipt

    def orphan(self, number, *, status="active", owner=None, workload_id="workflow-coordinator"):
        return self.add(SimpleNamespace(
            request_id=f"request-{number}", operation_id=f"operation-{number:04d}", workload_id=workload_id,
            owner_instance_id=owner or "workflow-coordinator-" + _suffix(number), workload_kind="system",
            requested=module._RESOURCES, provider_token_budget_by_provider={},
            provider_cost_microunits_budget_by_provider={}, exclusive_workspace_ids=()), status)

    def active_leases(self, limit):
        return [view for view in self.views.values() if view.status != "released"]

    def release(self, *, lease_id, reason="guard", **_):
        self.released.append((lease_id, reason))
        self.views[lease_id].status = "released"
        return self.views[lease_id]

    def lease_view(self, lease_id):
        return self.views[lease_id]


def _runtime(count=0):
    runtime = BoundedWorkflowRuntime.__new__(BoundedWorkflowRuntime)
    runtime.max_active, runtime.operation_log, runtime._held = 2, None, False
    runtime._lock, runtime._hint_lock = threading.Lock(), threading.Lock()
    runtime._stop, runtime._wake, runtime._serving = threading.Event(), threading.Event(), threading.Event()
    runtime._jobs, runtime._pending, runtime._deferred = {}, {}, {}
    runtime._directory_memo, runtime._settled, runtime._scan_retry = {}, {}, {}
    runtime._failures = collections.deque(maxlen=16)
    runtime._cleanup_required, runtime._cleanup_workflows, runtime._global_cleanup_halt = False, set(), False
    runtime._state, runtime._last_pass_ns, runtime._startup_recovery = "running", None, True
    runtime.store, runtime.broker = _Store(count), _Broker()

    def journal(workflow_id):
        number = int(workflow_id.rsplit("-", 1)[1])
        operation_id = f"operation-{number:04d}"
        return SimpleNamespace(
            stream_id=_stream(operation_id), operation_id=operation_id,
            execution_lease=lambda: _Lease(runtime.store.held, "driver-" + operation_id),
            snapshot=lambda: {"config": {}, "run_requests": [{"run_id": "r"}], "status": "running",
                              "desired_control": "running"})

    runtime.controller = SimpleNamespace(session=None, _journal=journal)
    runtime._directory_item = lambda descriptor, **_: {
        "workflow_id": "workflow-" + descriptor.operation_id.rsplit("-", 1)[1],
        "has_run_request": True, "status": "running", "desired_control": "running"}
    return runtime


class _Dispatch(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(module, "operation_stream_id", lambda session, operation_id: _stream(operation_id))
        patch.start()
        self.addCleanup(patch.stop)

    def dispatch(self, runtime, *, pages=1, has_more=False):
        """Run the real dispatcher until `pages` historical pages were read; returns what happened, in order."""
        log, done = [], threading.Event()

        def historical(*args, **kwargs):
            log.append(("historical", time.monotonic()))
            if sum(row[0] == "historical" for row in log) >= pages:
                done.set()
                runtime._stop.set()
            return {"items": [], "next_cursor": "c" if has_more else None, "has_more": has_more,
                    "failures": [], "failure_details": []}

        runtime._directory_page = historical
        runtime._launch_pending = lambda fresh_only=False: None
        runtime._enqueue = lambda workflow_id, **_: log.append(("queued", workflow_id))
        thread = threading.Thread(target=runtime._dispatch, daemon=True)
        started = time.monotonic()
        thread.start()
        try:
            self.assertTrue(done.wait(5), "the historical scan never ran")
        finally:
            runtime._stop.set()
            runtime._wake.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(list(runtime._failures), [])
        return started, log


class NewestFirstTest(_Dispatch):
    def test_newest_workflows_are_queued_before_any_historical_page(self):
        _, log = self.dispatch(_runtime(3))
        self.assertEqual([row[1] for row in log if row[0] == "queued"],
                         ["workflow-0002", "workflow-0001", "workflow-0000"])
        self.assertEqual([row[0] for row in log], ["queued"] * 3 + ["historical"])

    def test_small_store_has_no_grace(self):
        with mock.patch.object(module, "_STARTUP_GRACE_SECONDS", 60):
            self.dispatch(_runtime(3))  # Fails after 5 s if the historical scan waited.

    def test_cold_boot_scan_is_bounded_and_paced(self):
        runtime = _runtime(1000)
        with mock.patch.object(module, "_STARTUP_GRACE_SECONDS", 0.4), \
                mock.patch.object(module, "_BACKLOG_PAGE_SECONDS", 0.4):
            started, log = self.dispatch(runtime, pages=3, has_more=True)
        self.assertEqual(len(runtime.store.creation_reads), module._NEWEST_SCAN_PAGES)
        queued = [row[1] for row in log if row[0] == "queued"]
        self.assertEqual(len(queued), 32 * module._NEWEST_SCAN_PAGES)
        self.assertEqual(queued[0], "workflow-0999")
        times = [row[1] for row in log if row[0] == "historical"]
        self.assertGreaterEqual(times[0] - started, 0.35)
        # Two scans take turns; each one's next page waits the backlog pause.
        self.assertGreaterEqual(times[2] - times[0], 0.35)


class DeadOwnerTest(_Dispatch):
    def test_dead_owner_lease_is_released_and_its_old_workflow_queued_first(self):
        runtime = _runtime(1000)
        receipt = runtime.broker.orphan(3)
        with mock.patch.object(module, "_STARTUP_GRACE_SECONDS", 0):
            _, log = self.dispatch(runtime)
        self.assertEqual(runtime.broker.released, [(receipt.lease_id, "runtime_coordinator_recovery")])
        self.assertEqual(log[0], ("queued", "workflow-0003"))
        self.assertEqual(runtime.store.held, set())

    def test_live_foreign_and_unresolved_leases_are_left_alone(self):
        runtime = _runtime(10)
        runtime.broker.orphan(1)
        runtime.store.held.add("workflow-job-" + _suffix(1))  # Another process still runs it.
        runtime.broker.orphan(2, owner="workflow-coordinator-someone-else")
        runtime.broker.orphan(3, workload_id="worker-1")
        runtime.broker.orphan(4, status="cleanup_required")
        runtime._release_orphaned_coordinators()
        self.assertEqual(runtime.broker.released, [])
        self.assertEqual(runtime._pending, {})
        self.assertFalse(runtime._cleanup_required)


class _Guard:
    """Stands in for GlobalResourceLeaseGuard: acquires from the fake broker, releases on exit."""

    def __init__(self, broker, request):
        self.broker, self.request = broker, request

    def __enter__(self):
        self.receipt = self.broker.add(self.request)
        return self.receipt

    def __exit__(self, *exc):
        self.broker.release(lease_id=self.receipt.lease_id)
        return False


class CleanStopTest(_Dispatch):
    def test_stop_releases_the_coordinator_lease_and_job_ownership(self):
        runtime = _runtime(1)
        driving = threading.Event()

        def drive(workflow_id, journal, job):
            driving.set()
            job.wake.wait(5)

        runtime._drive = drive
        runtime._read = lambda workflow_id: {"status": "running", "resource_status": "clear"}
        runtime._cleanup_pending = lambda workflow_id, state: False
        runtime._complete = lambda journal: None
        runtime._eligible = lambda workflow_id, **_: True
        runtime._settle_exited = lambda workflow_id: None
        runtime.nested = SimpleNamespace(expired=lambda config: False)
        runtime.delivery = SimpleNamespace(
            request_stop=lambda: None, stop=lambda timeout: {"thread_count": 0},
            snapshot=lambda: {"thread_count": 0})
        runtime._dispatcher, runtime._recovering = None, False
        with mock.patch.object(module, "GlobalResourceLeaseGuard", _Guard):
            runtime._pending["workflow-0000"] = None
            runtime._launch_pending()
            self.assertTrue(driving.wait(5), list(runtime._failures))
            self.assertEqual(len(runtime.broker.active_leases(10)), 1)
            result = runtime.stop(timeout_seconds=5)
        self.assertTrue(result["clean"], result)
        self.assertEqual(result["thread_count"], 0)
        self.assertEqual(runtime.broker.active_leases(10), [])
        self.assertEqual(runtime.store.held, set())
        self.assertEqual(runtime._jobs, {})
        self.assertEqual(list(runtime._failures), [])


if __name__ == "__main__":
    unittest.main()
