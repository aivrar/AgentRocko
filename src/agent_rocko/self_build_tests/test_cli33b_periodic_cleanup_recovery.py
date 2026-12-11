"""CLI33b: periodic and restart recovery of cleanup holds whose exact bound processes are proven gone."""

import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import memory_maintenance
from agent_rocko.application_restart import ApplicationRestart
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector

OWNER = "cli33b-instance"
SECOND = 1_000_000_000


def _vector(cpu, processes):
    return ResourceVector(cpu, cpu * 1024, processes, 0, 0, {})


class _Dispatcher:
    handlers = {}

    def dispatch_due(self, *, now_ns, max_dispatches):
        return SimpleNamespace(receipts=(), missing_handler_schedule_ids=(), remaining_due_schedule_ids=(),
                               recovered_indeterminate_count=0)


class CleanupRecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.broker = GlobalResourceBroker(
            Path(tmp.name) / "resources.sqlite3",
            ResourceBudget(_vector(100_000, 1_000), _vector(1_000, 10), _vector(1_000, 10)))
        self.base_ns = time.time_ns() - 60 * SECOND

    # Fixtures ---------------------------------------------------------------------------------------------------

    def _process(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])

        def stop():
            if process.poll() is None:
                process.kill()
            process.wait()

        self.addCleanup(stop)
        return process

    def _admit(self, name, *, at_ns, duration_ns):
        request = GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION, f"resource/{name}", f"operation/{name}", f"workload/{name}", "build",
            OWNER, AdmissionClass("batch"), _vector(1, 1), at_ns, duration_ns, 500, True)
        outcome = self.broker.admit(request, now_ns=at_ns)
        self.assertTrue(outcome.admitted)
        return outcome.receipt

    def _bind(self, receipt, process, *, now_ns):
        token = observe_process_identity(process.pid, observed_at_ns=now_ns).process_start_token
        return self.broker.bind_process(receipt, pid=process.pid, process_start_token=token, now_ns=now_ns,
                                        process_group_id=None)

    def _cleanup_hold(self, *, dead):
        """One lease expired while its exact process stays bound: cleanup_required. `dead` reaps the process."""
        receipt = self._admit("held", at_ns=self.base_ns, duration_ns=SECOND)
        process = self._process()
        binding = self._bind(receipt, process, now_ns=self.base_ns + 1)
        if dead:
            process.kill()
            process.wait()
        self.broker.recover_expired(now_ns=self.base_ns + 2 * SECOND)
        self.assertEqual(self.broker.snapshot()["cleanup_required_count"], 1)
        return binding

    def _binding_status(self, binding):
        for item in self.broker.process_bindings(active_only=False):
            if (item.lease_id, item.pid, item.process_start_token) == (
                    binding.lease_id, binding.pid, binding.process_start_token):
                return item.status
        return None

    def _fabric(self):
        fabric = OrchestratorFabric.__new__(OrchestratorFabric)
        fabric.resource_broker = self.broker
        fabric.operation_log = None
        fabric.instance_id = OWNER
        fabric.memory = None
        fabric.agent_graph = SimpleNamespace(
            snapshot=lambda: SimpleNamespace(schedules=(), capsules=(), graph_id="graph", revision=0))
        fabric._schedule_dispatch_lock = threading.Lock()
        fabric._schedule_dispatcher = _Dispatcher()
        fabric._branch_disposal_lock = threading.Lock()
        fabric._disposing_branches = set()
        fabric._branch_purge_thread = None
        fabric._branch_purge_resume_after = float("inf")
        fabric._emit = lambda **_: None
        return fabric

    def _dispatch(self, fabric):
        with mock.patch.object(memory_maintenance, "run_due", return_value={}):
            return fabric.dispatch_due_schedules(observed_at_ns=time.time_ns(), max_dispatches=1)

    def _restart(self):
        fabric = SimpleNamespace(resource_broker=self.broker, operation_log=None,
                                 _active_chat_lock=threading.Lock(), _active_chat_cancellations={})
        workflow = SimpleNamespace(
            controller=SimpleNamespace(fabric=fabric),
            snapshot=lambda: {"active_count": 0, "pending_count": 0, "cleanup_workflows": 0})
        return ApplicationRestart(workflow, environ={})

    # Periodic fabric passes ---------------------------------------------------------------------------------------

    def test_dispatch_due_schedules_recovers_dead_process_hold(self):
        binding = self._cleanup_hold(dead=True)
        self._dispatch(self._fabric())
        self.assertEqual(self._binding_status(binding), "stopped")
        snapshot = self.broker.snapshot()
        self.assertEqual(snapshot["cleanup_required_count"], 0)
        self.assertEqual(snapshot["active_count"], 0)

    def test_reconcile_recovers_dead_process_hold(self):
        binding = self._cleanup_hold(dead=True)
        report = self._fabric().reconcile(reason="cli33b")
        self.assertEqual(report["active_lease_count"], 0)
        self.assertEqual(self._binding_status(binding), "stopped")
        self.assertEqual(self.broker.snapshot()["cleanup_required_count"], 0)

    def test_alive_process_hold_stays_fail_closed(self):
        binding = self._cleanup_hold(dead=False)
        fabric = self._fabric()
        self._dispatch(fabric)
        fabric.reconcile(reason="cli33b")
        self.assertEqual(self._binding_status(binding), "active")
        self.assertEqual(self.broker.snapshot()["cleanup_required_count"], 1)

    def test_recovery_error_is_noted_and_hold_kept(self):
        binding = self._cleanup_hold(dead=True)
        fabric = self._fabric()
        with mock.patch.object(self.broker, "recover_missing_local_processes",
                               side_effect=RuntimeError("broker unavailable")), \
                mock.patch("agent_rocko.orchestrator_fabric.note_failure", create=True) as noted:
            self._dispatch(fabric)
        self.assertEqual(self._binding_status(binding), "active")
        self.assertEqual(self.broker.snapshot()["cleanup_required_count"], 1)
        self.assertEqual(noted.call_count, 1)
        args, kwargs = noted.call_args
        self.assertEqual(args[0], "orchestrator.resource_cleanup.recovery_failed")
        self.assertEqual(kwargs["code"], "resource_cleanup_recovery_failed")
        self.assertEqual(kwargs["component"], "orchestrator_fabric")
        self.assertIsInstance(kwargs["error"], RuntimeError)

    def test_healthy_broker_skips_process_recovery(self):
        self._admit("healthy", at_ns=time.time_ns(), duration_ns=60 * SECOND)
        with mock.patch.object(self.broker, "recover_missing_local_processes") as recover:
            self._dispatch(self._fabric())
            self._fabric().reconcile(reason="cli33b")
        recover.assert_not_called()
        self.assertEqual(self.broker.snapshot()["active_count"], 1)

    # Restart holder ------------------------------------------------------------------------------------------------

    def test_find_holder_recovers_dead_process_hold(self):
        binding = self._cleanup_hold(dead=True)
        self.assertEqual(self._restart()._find_holder(comfy=False), (None, {}))
        self.assertEqual(self._binding_status(binding), "stopped")

    def test_find_holder_mixed_leases_fall_through_to_resource_held(self):
        self._cleanup_hold(dead=True)
        self._admit("running", at_ns=time.time_ns(), duration_ns=60 * SECOND)
        self.assertEqual(self._restart()._find_holder(comfy=False), (("resource_held", "build"), {}))

    def test_find_holder_alive_process_keeps_resource_cleanup(self):
        binding = self._cleanup_hold(dead=False)
        self.assertEqual(self._restart()._find_holder(comfy=False), (("resource_cleanup", "build"), {}))
        self.assertEqual(self._binding_status(binding), "active")

    def test_find_holder_recovery_error_keeps_resource_cleanup(self):
        self._cleanup_hold(dead=True)
        restart = self._restart()
        with mock.patch.object(self.broker, "recover_missing_local_processes",
                               side_effect=RuntimeError("broker unavailable")), \
                mock.patch("agent_rocko.application_restart.note_failure", create=True) as noted:
            self.assertEqual(restart._find_holder(comfy=False), (("resource_cleanup", "build"), {}))
        self.assertEqual(noted.call_count, 1)
        self.assertEqual(noted.call_args[0][0], "application.restart.resource_cleanup.recovery_failed")
        self.assertEqual(noted.call_args[1]["code"], "resource_cleanup_recovery_failed")

    def test_find_holder_refresh_error_keeps_resource_cleanup(self):
        self._cleanup_hold(dead=True)
        restart = self._restart()
        real_snapshot = self.broker.snapshot
        calls = []

        def snapshot():
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError("snapshot unavailable")
            return real_snapshot()

        with mock.patch.object(self.broker, "snapshot", side_effect=snapshot), \
                mock.patch("agent_rocko.application_restart.note_failure", create=True) as noted:
            self.assertEqual(restart._find_holder(comfy=False), (("resource_cleanup", "build"), {}))
        self.assertEqual(len(calls), 2)
        self.assertEqual(noted.call_count, 1)
        self.assertEqual(noted.call_args[0][0], "application.restart.resource_cleanup.recovery_failed")

    # Broker TOCTOU -------------------------------------------------------------------------------------------------

    def test_process_bound_between_snapshots_is_never_missing_or_stopped(self):
        held = self._cleanup_hold(dead=True)
        bind_ns = time.time_ns()
        recover_ns = bind_ns + 1000
        receipt = self._admit("late", at_ns=bind_ns - SECOND, duration_ns=60 * SECOND)
        target = [self._process()]
        real_observation = self.broker.reconcile_process_observation
        late = []

        def bind_then_observe(observed):
            # Runs after Snapshot 1 (process_bindings) and before Snapshot 2 (the classifying query).
            if not late:
                late.append(self._bind(receipt, target[0], now_ns=bind_ns))
            return real_observation(observed)

        with mock.patch.object(self.broker, "reconcile_process_observation", side_effect=bind_then_observe):
            classified = self.broker.reconcile_local_processes(now_ns=recover_ns)
        self.assertEqual(len(late), 1)
        missing = {(item.lease_id, item.pid) for item in classified["missing_process"]}
        self.assertNotIn((late[0].lease_id, late[0].pid), missing)
        self.assertIn((held.lease_id, held.pid), missing)

        late.clear()
        target[0] = self._process()  # A second live process, bound while the stopping pass runs.
        with mock.patch.object(self.broker, "reconcile_process_observation", side_effect=bind_then_observe):
            stopped = self.broker.recover_missing_local_processes(now_ns=recover_ns)
        self.assertEqual(len(late), 1)
        self.assertNotIn((late[0].lease_id, late[0].pid), {(item.lease_id, item.pid) for item in stopped})
        self.assertEqual(self._binding_status(late[0]), "active")
        self.assertEqual(self._binding_status(held), "stopped")
        self.assertIsNone(target[0].poll())
