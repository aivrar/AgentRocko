"""Deterministic regressions for maintenance-vs-workflow-delivery fencing and eligibility."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from agent_rocko.application_restart import ApplicationRestart
from agent_rocko.application_services import (
    ApplicationMaintenanceClosed as Closed,
    ApplicationServiceRegistry as Reg,
)
from agent_rocko.application_source_update import ApplicationSourceUpdates as U
from agent_rocko.workflow_completion_delivery import WorkflowCompletionDelivery as WCD

WD = ("workflow_delivery", None)


class MaintenanceDeliveryFenceTests(unittest.TestCase):
    def setUp(self):
        self.reg = Reg(audit_sink=lambda e: None)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp, self.wake, self.h = Path(d.name), Mock(), None
        self.dl = NS(maintenance_holder=lambda: self.h, wake=self.wake)

    def closed(self):
        return getattr(self.reg, "_application_maintenance", False)

    def restart(self):
        fab = NS(
            _application_services=self.reg,
            _active_chat_lock=threading.Lock(),
            _active_chat_cancellations={},
            operation_log=NS(emit=lambda **k: None),
        )
        wf = NS(
            controller=NS(fabric=fab),
            delivery=self.dl,
            snapshot=lambda: dict(active_count=0, pending_count=0, cleanup_workflows=0),
        )
        r = ApplicationRestart(
            wf,
            environ={"AGENT_ROCKO_SOURCE_UPDATE_ROOT": str(self.tmp), "AR_DISTRO_INSTANCE_ID": "t1"},
            clock=lambda: 0.0,
        )
        r._find_holder = lambda comfy: (None, {})
        r.request()
        return r

    def test_restart_orders_and_withdrawal(self):
        r = self.restart()
        with self.reg.internal_dispatch():
            self.assertFalse(r.scan_page())
        self.assertFalse((self.tmp / "restart.request").exists())
        self.assertFalse(self.closed())

        self.h = WD
        self.assertFalse(r.scan_page())
        self.assertFalse(self.closed())
        self.assertEqual(r.status()["waiting_for"], "workflow_delivery")

        self.h = None
        self.assertTrue(r.scan_page())
        self.assertTrue((self.tmp / "restart.request").exists())
        self.assertTrue(self.closed())

        entered = []
        with self.assertRaises(Closed):
            with self.reg.internal_dispatch():
                entered.append(1)
        self.assertEqual(entered, [])

        r._release("withdrawn")
        self.assertFalse(self.closed())
        self.wake.assert_called_once()

    def _upd(self):
        rows = []
        u = NS(
            workflow=NS(delivery=self.dl),
            fabric=NS(_application_services=self.reg),
            _holder=None,
        )
        u._row = lambda *a: rows.append(a)
        u._wait = lambda h, e=None: U._wait(u, h, e)
        return u, rows

    def _commit(self, u, atomic=lambda p, b: p.write_bytes(b)):
        return U._commit_pending_guard(u, self.tmp, NS(atomic=atomic), "x\n")

    def test_update_commit_boundary_guard_and_release(self):
        with self.reg.internal_dispatch():
            self.assertFalse(self.reg.begin_application_maintenance())
        u, rows = self._upd()
        self.assertTrue(self.reg.begin_application_maintenance())
        self.h = WD
        self.assertFalse(self._commit(u))
        self.assertFalse((self.tmp / "pending.guard").exists())
        self.assertFalse(self.closed())
        self.assertEqual(rows[0][1], WD)
        self.wake.assert_called_once()

        self.h = None
        self.assertTrue(self.reg.begin_application_maintenance())
        self.assertTrue(self._commit(u))
        self.assertTrue((self.tmp / "pending.guard").exists())
        self.assertTrue(self.closed())
        with self.assertRaises(Closed):
            with self.reg.internal_dispatch():
                pass

    def test_update_write_failure_reopens_admission_and_wakes(self):
        u, _ = self._upd()
        self.reg.begin_application_maintenance()

        def boom(p, b):
            raise OSError("disk full")

        with self.assertRaises(OSError):
            self._commit(u, boom)
        self.assertFalse(self.closed())
        self.wake.assert_called_once()

    def test_nested_waiting_child_then_ready_parent_holds(self):
        st = {"gate": "waiting_parent"}
        cfg = {"workflow_id": "wf-c", "completion_delivery": {"parent": {"workflow_id": "wf-p"}}}
        comp = {"status": "accepted", "round_count": 1, "current_operation_id": None}
        d = object.__new__(WCD)
        d._lock, d._pending, d.clock = threading.Lock(), {"wf-c": None}, lambda: 1000
        d.journal = NS(
            validate_workflow=lambda c: {"origin": {"kind": "chat"}, "expires_at_ns": 10**18},
            delivery=lambda w: None,
        )
        d.runtime = NS(
            controller=NS(_journal=lambda w: NS(snapshot=lambda: {"config": cfg, "run_requests": []})),
            completion_owner_released=lambda w: True,
            completion_notice=lambda w: NS(as_dict=lambda: {"completion": comp}),
            nested=NS(delivery_gate=lambda c: st["gate"]),
        )
        d.fabric = NS(notification_busy=lambda cid: None)
        d._evidence = lambda w, n: (NS(capsule_id="cap-1"), (), set())
        self.assertIsNone(d.maintenance_holder())
        st["gate"] = "ready"
        self.assertEqual(d.maintenance_holder(), WD)

    def test_unused_manual_and_busy_do_not_hold_then_eligible_holds(self):
        st = {"busy": None}
        comps = {
            "wf-m": {"status": "cancelled", "round_count": 0, "current_operation_id": None},
            "wf-b": {"status": "completed", "round_count": 2, "current_operation_id": None},
        }
        d = object.__new__(WCD)
        d._lock, d._pending, d.clock = threading.Lock(), {"wf-m": None}, lambda: 1000
        d.journal = NS(
            validate_workflow=lambda c: {
                "expires_at_ns": 10**18,
                "origin": {"kind": "manual_workflow", "workflow_id": c["workflow_id"]},
            },
            delivery=lambda w: {"state": "deferred", "revision": 2, "next_attempt_at_ns": 999},
        )
        d.runtime = NS(
            controller=NS(
                _journal=lambda w: NS(
                    snapshot=lambda: {"config": {"workflow_id": w, "completion_delivery": {}}, "run_requests": []}
                )
            ),
            completion_owner_released=lambda w: True,
            completion_notice=lambda w: NS(as_dict=lambda: {"completion": comps[w]}),
        )
        d.fabric = NS(notification_busy=lambda cid: st["busy"])
        d._evidence = lambda w, n: (NS(capsule_id="cap-1"), (), set())
        self.assertIsNone(d.maintenance_holder())
        d._pending["wf-b"] = None
        st["busy"] = "session_busy"
        self.assertIsNone(d.maintenance_holder())
        st["busy"] = None
        self.assertEqual(d.maintenance_holder(), WD)

    def test_orphan_and_approval_held_do_not_hold(self):
        def run_case(err=None, saved=None, kinds=()):
            d = object.__new__(WCD)
            d._lock, d._pending, d.clock = threading.Lock(), {"w": None}, lambda: 10

            def jr(w):
                if err:
                    raise err
                return NS(snapshot=lambda: {"config": {"workflow_id": w, "completion_delivery": {}}, "run_requests": []})

            d.runtime = NS(
                controller=NS(_journal=jr),
                completion_owner_released=lambda w: True,
                completion_notice=lambda w: NS(
                    as_dict=lambda: {"completion": {"status": "completed", "round_count": 1, "current_operation_id": None}}
                ),
            )
            d.journal = NS(
                validate_workflow=lambda c: {"origin": {"kind": "chat"}, "expires_at_ns": 10**18},
                delivery=lambda w: saved,
            )
            d.fabric = NS(notification_busy=lambda cid: None)
            d._evidence = lambda w, n: (NS(capsule_id="cap-1"), (), set(kinds))
            return d.maintenance_holder()

        for exc in (KeyError("w"), ValueError("incomplete")):
            self.assertIsNone(run_case(err=exc))
        self.assertIsNone(
            run_case(
                saved={"state": "waiting_approval", "next_attempt_at_ns": 0},
                kinds={"model.execution.started", "model.execution.paused"},
            )
        )
        self.assertIsNone(run_case(saved={"state": "waiting_parent", "next_attempt_at_ns": 99}))
        self.assertEqual(run_case(), WD)


if __name__ == "__main__":
    unittest.main()
