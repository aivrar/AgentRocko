"""Wave 22 self-build tests: Fairness, Fault Isolation & Storage Hygiene.

Covers:
1. Per-workflow WorkflowRuntimeCleanupRequired quarantine (unrelated workflows keep running;
   unattributed cleanup still halts globally; live per-workflow recovery).
2. Per-owner workflow scheduling fairness (prevents one chatty sub-orchestrator from starving
   Master Rocko or sibling orchestrators while keeping full throughput when uncontended).
3. Autonomous mailbox.wake turns use batch admission class (never consuming human
   interactive_reserve or starving interactive chats/workers).
4. Per-capsule memory quotas & transactional archived-capsule memory reclamation (preserving
   inherited source blocks and recomputing exact capacity counters).
5. Workflow completion session_busy race resilience & durable agent graph stream capacity health.
"""

from __future__ import annotations

from contextlib import closing
import hashlib
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from agent_rocko.capsule_memory import (
    CapsuleMemoryStore,
    MemoryCapacityError,
)
from agent_rocko.durable_agent_graph import (
    AGENT_GRAPH_STREAM_CRITICAL_RATIO,
    AGENT_GRAPH_STREAM_WARN_RATIO,
    MAX_AGENT_GRAPH_STREAM_EVENTS,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.mailbox_wake_delivery import MailboxWakeDelivery
from agent_rocko.model_harness_runtime import (
    HarnessNotificationDeferred,
    ModelHarnessRuntime,
)
from agent_rocko.model_provider import ModelExecutionResult, ModelRequest, ModelRoute
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import (
    BoundedWorkflowRuntime,
    WorkflowRuntimeCleanupRequired,
    _Job,
)
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor


_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path("/usr/local/share/agent-rocko/source")
ROOT = (
    _CANDIDATE_ROOT
    if (_CANDIDATE_ROOT / "config").is_dir()
    else (_INSTALLED_ROOT if (_INSTALLED_ROOT / "config").is_dir() else _CANDIDATE_ROOT)
)


class _SimpleExecutor:
    def __init__(self, provider_id: str, port: int, *, on_execute=None) -> None:
        self.route = ModelRoute(
            provider_id,
            f"http://127.0.0.1:{port}/v1",
            provider_id + "-model",
        )
        self.on_execute = on_execute
        self.calls: list[ModelRequest] = []

    def execute(self, request: ModelRequest, *, cancellation=None, on_stream_event=None):
        self.calls.append(request)
        now = time.time_ns()
        text = self.on_execute(request) if callable(self.on_execute) else "ack"
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=text,
            finish_reason="stop",
            usage=None,
            started_at_ns=now,
            completed_at_ns=now + 1000,
            latency_ms=1,
            time_to_first_token_ms=1,
            stream_event_count=0,
            response_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        )


class _Resolver:
    def __init__(self, executor: _SimpleExecutor) -> None:
        self.executor = executor

    def configured_model_routes(self):
        return []

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        return self.executor


def _make_stack(
    test: unittest.TestCase,
    *,
    budget: ResourceBudget | None = None,
    on_execute=None,
):
    folder = tempfile.TemporaryDirectory(prefix="w22-", ignore_cleanup_errors=True)
    test.addCleanup(folder.cleanup)
    root = Path(folder.name)
    state = root / "state"
    broker = GlobalResourceBroker(
        state / "resources.sqlite3",
        budget
        or ResourceBudget(
            ResourceVector(4_000, 4_000_000_000, 32, 0, 0, {}),
            ResourceVector(1_000, 1_000_000_000, 8, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )
    executor = _SimpleExecutor("w22.worker", 18501, on_execute=on_execute)
    reviewer = _SimpleExecutor("w22.reviewer", 18502)
    harness_runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"),
        executor,
        reviewer=reviewer,
        artifact_root=state / "harness" / "artifacts",
        resource_governor=HarnessResourceGovernor(
            broker,
            owner_instance_id="w22-instance",
            lease_duration_ns=60_000_000_000,
            phase_resources={
                phase: ResourceVector(100, 10_000_000, 1, 0, 0, {})
                for phase in ("chat", "worker", "reviewer")
            },
        ),
    )
    log = OperationDebugLog(root / "logs")
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="w22-build",
        instance_id="w22-instance",
        resource_broker=broker,
        harness=HarnessBootstrap(harness_runtime, ROOT, broker),
        operation_log=log,
        model_route_execution_resolver=_Resolver(executor),
    )
    controller = OrchestrationWorkflowController(fabric)
    workflow_runtime = BoundedWorkflowRuntime(controller, max_active=2, operation_log=log)
    wake = MailboxWakeDelivery(
        fabric,
        operation_log=log,
        min_wake_interval_seconds=0.0,
        duplicate_window_seconds=0.0,
    )
    fabric.mailbox_wake_delivery = wake
    return SimpleNamespace(
        root=root,
        broker=broker,
        executor=executor,
        harness_runtime=harness_runtime,
        log=log,
        fabric=fabric,
        controller=controller,
        workflow_runtime=workflow_runtime,
        wake=wake,
    )


class Wave22WorkflowQuarantineAndFairnessTests(unittest.TestCase):
    def test_per_workflow_cleanup_quarantines_only_affected_workflow(self):
        stack = _make_stack(self)
        rt = stack.workflow_runtime
        rt.start()
        try:
            # Quarantine workflow-a: dispatcher MUST stay running for unrelated workflows!
            rt._record_failure("wf-a", "WorkflowRuntimeCleanupRequired", cleanup=True)
            snap = rt.snapshot()
            self.assertEqual(snap["state"], "cleanup_required")
            self.assertEqual(snap["dispatcher_state"], "running")
            self.assertEqual(snap["cleanup_workflows"], ["wf-a"])
            self.assertFalse(rt._global_cleanup_halt)

            # Re-submitting the quarantined workflow is refused immediately.
            with self.assertRaises(WorkflowRuntimeCleanupRequired):
                rt.submit("wf-a", "run-2")

            # Enqueuing a quarantined workflow is ignored while an unrelated workflow is queued cleanly.
            rt._enqueue("wf-a")
            self.assertNotIn("wf-a", rt._pending)

            # Unattributed cleanup (workflow_id=None) STILL halts the entire runtime globally.
            rt._record_failure(None, "GlobalError", cleanup=True)
            self.assertTrue(rt._global_cleanup_halt)
            rt.stop(timeout_seconds=20)
            with self.assertRaisesRegex(RuntimeError, "requires cleanup"):
                rt.start()
        finally:
            rt.stop(timeout_seconds=5)

    def test_per_owner_fairness_prevents_single_agent_starvation(self):
        stack = _make_stack(self)
        rt = stack.workflow_runtime  # max_active = 2

        # Owner sub-noisy queues 4 workflows ahead of rocko's 1 workflow.
        owner_map = {
            "wf-noisy-1": "sub-noisy",
            "wf-noisy-2": "sub-noisy",
            "wf-noisy-3": "sub-noisy",
            "wf-noisy-4": "sub-noisy",
            "wf-rocko-1": "rocko",
        }
        candidates = list(owner_map.keys())

        # With 0 active jobs, first pick is wf-noisy-1 (earliest tie-breaker).
        first = rt._select_fair_candidate_locked(candidates, owner_map)
        self.assertEqual(first, "wf-noisy-1")

        # Simulate wf-noisy-1 now active and launched -> next pick MUST be rocko's workflow!
        rt._jobs["wf-noisy-1"] = _Job(owner_capsule_id="sub-noisy")
        rt._dispatch_counter = 1
        rt._owner_dispatch_seq["sub-noisy"] = 1
        remaining = [k for k in candidates if k != "wf-noisy-1"]
        second = rt._select_fair_candidate_locked(remaining, owner_map)
        self.assertEqual(second, "wf-rocko-1")

        # When only ONE owner has pending work (uncontended), soft cap does NOT waste slots!
        only_noisy = ["wf-noisy-2", "wf-noisy-3"]
        uncontended = rt._select_fair_candidate_locked(only_noisy, owner_map)
        self.assertEqual(uncontended, "wf-noisy-2")

        # P1-3: Even with 70 queued workflows from sub-noisy ahead of rocko, full-queue fairness picks rocko!
        big_map = {f"wf-noisy-{i}": "sub-noisy" for i in range(70)}
        big_map["wf-rocko-tail"] = "rocko"
        big_candidates = list(big_map.keys())
        picked = rt._select_fair_candidate_locked(
            big_candidates, big_map, fresh_keys=[f"wf-noisy-{i}" for i in range(70)]
        )
        self.assertEqual(picked, "wf-rocko-tail")

        # P1-3 (dispatcher paths): 35 fresh entries from sub-noisy MUST NOT drop a scanned workflow
        # for rocko in _enqueue(), and _launch_pending(fresh_only=True) MUST give the open slot to
        # idle owner rocko's scanned workflow instead of busy sub-noisy's fresh backlog!
        rt._state = "running"
        rt._pending.clear()
        rt._deferred.clear()
        rt._jobs.clear()
        for i in range(35):
            rt._enqueue(f"wf-fresh-{i}")
        rt._enqueue("wf-scanned-rocko", directory_head=(1, "h" * 64))
        self.assertIn("wf-scanned-rocko", rt._pending)

        # Simulate sub-noisy already holding 1 active slot (out of max_active=2).
        class _AliveThread:
            def is_alive(self):
                return True

        active_job = _Job(owner_capsule_id="sub-noisy")
        active_job.thread = _AliveThread()
        rt._jobs["wf-active-noisy"] = active_job
        rt._dispatch_counter = 1
        rt._owner_dispatch_seq["sub-noisy"] = 1
        launched: list[str] = []

        def fake_owner(wf_id):
            return "rocko" if wf_id == "wf-scanned-rocko" else "sub-noisy"

        def fake_eligible(wf_id, *, directory_head=None, defer_fresh=False):
            launched.append(wf_id)
            return False  # Inspect pick without spawning real worker threads.

        with mock.patch.object(rt, "_owner_of", side_effect=fake_owner), \
                mock.patch.object(rt, "_eligible", side_effect=fake_eligible):
            rt._workflow_owners = {
                **{f"wf-fresh-{i}": "sub-noisy" for i in range(35)},
                "wf-scanned-rocko": "rocko",
            }
            rt._launch_pending(fresh_only=True)
        self.assertTrue(launched)
        self.assertEqual(launched[0], "wf-scanned-rocko")

        # P1-3 (cache eviction above _HINT_LIMIT=4096): 4,100 fresh entries from sub-noisy MUST NOT
        # evict busy-owner entries from owner_map and starve rocko's scanned workflow!
        rt._pending.clear()
        rt._workflow_owners.clear()
        for i in range(4100):
            rt._enqueue(f"wf-flood-{i}")
        rt._enqueue("wf-scanned-rocko", directory_head=(1, "h" * 64))
        launched.clear()

        def fake_journal(wf_id):
            owner = "rocko" if wf_id == "wf-scanned-rocko" else "sub-noisy"
            return SimpleNamespace(snapshot=lambda owner=owner: {"config": {"owner_capsule_id": owner}})

        with mock.patch.object(rt.controller, "_journal", side_effect=fake_journal), \
                mock.patch.object(rt, "_eligible", side_effect=fake_eligible):
            rt._launch_pending(fresh_only=True)
        self.assertTrue(launched)
        self.assertEqual(launched[0], "wf-scanned-rocko")

        # P1-3 (single-known-owner shortcut): when only one known idle owner ("rocko") is in
        # owner_map and a newly arrived fresh workflow has unknown owner (None), known idle owner
        # MUST still win rather than being starved by the single-owner shortcut!
        rt._jobs.clear()
        picked_known = rt._select_fair_candidate_locked(
            ["wf-scanned-rocko", "wf-fresh-unknown"],
            {"wf-scanned-rocko": "rocko"},
            fresh_keys=["wf-fresh-unknown"],
        )
        self.assertEqual(picked_known, "wf-scanned-rocko")

    def test_worker_lease_close_cleanup_does_not_halt_dispatcher_and_blocks_completion_delivery(self):
        stack = _make_stack(self)
        rt = stack.workflow_runtime
        rt.start()
        try:
            # Simulate a real _worker unwinding after _owned raises WorkflowRuntimeCleanupRequired on lease close.
            class _FailingCloseLease:
                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    raise RuntimeError("lease close failed")

            with mock.patch.object(rt.store, "acquire_execution_lease", return_value=_FailingCloseLease()), \
                    mock.patch.object(rt, "_execute_owned", return_value=None):
                rt._worker("wf-lease-fail", _Job())

            snap = rt.snapshot()
            self.assertEqual(snap["state"], "cleanup_required")
            self.assertEqual(snap["dispatcher_state"], "running")
            self.assertIn("wf-lease-fail", snap["cleanup_workflows"])
            self.assertFalse(rt._stop.is_set())
            self.assertFalse(rt._global_cleanup_halt)

            # P2-1: owned_workflows remains available for healthy workflows while wf-lease-fail is quarantined.
            available, rows = rt.owned_workflows()
            self.assertTrue(available)
            self.assertEqual(rows.get("wf-lease-fail"), "cleanup_required")

            # P1-2: completion_owner_released AND delivery.validate_notice MUST refuse quarantined workflow!
            self.assertFalse(rt.completion_owner_released("wf-lease-fail"))
            with self.assertRaisesRegex(ValueError, "quarantined"):
                rt.delivery.validate_notice("wf-lease-fail", None, None)
        finally:
            rt.stop(timeout_seconds=5)


class Wave22WakeAdmissionClassTests(unittest.TestCase):
    def test_mailbox_wake_uses_batch_admission_and_never_consumes_interactive_reserve(self):
        # Total: 200 CPU, 20MB RAM, 2 slots. Interactive reserve: 100 CPU, 10MB RAM, 1 slot.
        # Batch room available: exactly 100 CPU, 10MB RAM, 1 slot (1 chat phase).
        budget = ResourceBudget(
            ResourceVector(200, 20_000_000, 2, 0, 0, {}),
            ResourceVector(100, 10_000_000, 1, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        )
        observed: dict = {}

        def on_execute(request: ModelRequest):
            active = stack.broker.active_leases(limit=64)
            observed["active_requests"] = [v.receipt.request for v in active]
            return "wake-ok"

        stack = _make_stack(self, budget=budget, on_execute=on_execute)
        stack.fabric.create_capsule(
            capsule_id="sub-bg",
            parent_capsule_id="rocko",
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name="Background Sub",
            objective="Background wake test",
            isolation_level="logical",
            project_ids=(),
            capability_ids=("orchestrators.read",),
            can_create_children=False,
            max_descendant_depth=0,
            command_id="cmd-create-sub-bg",
            _initial_grantees=(("capsule", "rocko"), ("user", "user")),
            _reciprocal_parent_messaging=True,
        )
        stack.fabric.enqueue_message(
            message_id="bg-wake-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-bg",
            message_type="assignment",
            visibility="summary",
            payload={"task": "background"},
            deadline_at_ns=None,
            command_id="cmd-bg-wake-1",
        )
        res = stack.wake.run_once(capsule_id="sub-bg")
        self.assertEqual(res["sub-bg"]["status"], "completed", res["sub-bg"])
        self.assertEqual(len(observed["active_requests"]), 1)
        wake_req = observed["active_requests"][0]
        self.assertEqual(wake_req.workload_kind, "chat")
        self.assertEqual(wake_req.admission_class.name, "batch")
        self.assertEqual(wake_req.priority, 500)
        self.assertTrue(wake_req.preemptible)

        # Now occupy the 1 batch slot with a batch worker; interactive_reserve (100 CPU) is still free!
        # A background mailbox wake MUST defer (refuse to touch interactive_reserve),
        # while a human interactive chat on rocko STILL succeeds using interactive_reserve!
        from agent_rocko.global_resource_contracts import (
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            GlobalResourceRequest,
        )
        from agent_rocko.resource_contracts import AdmissionClass

        blocker = stack.broker.admit(
            GlobalResourceRequest(
                schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
                request_id="batch-worker-slot",
                operation_id="op-batch-hold",
                workload_id="wl-batch-hold",
                workload_kind="chat",
                owner_instance_id="w22-instance",
                admission_class=AdmissionClass("batch"),
                requested=ResourceVector(100, 10_000_000, 1, 0, 0, {}),
                submitted_at_ns=time.time_ns(),
                lease_duration_ns=60_000_000_000,
                priority=500,
                preemptible=True,
            ),
            now_ns=time.time_ns(),
        )
        self.assertTrue(blocker.admitted)
        try:
            stack.fabric.enqueue_message(
                message_id="bg-wake-2",
                sender_capsule_id="rocko",
                recipient_capsule_id="sub-bg",
                message_type="assignment",
                visibility="summary",
                payload={"task": "blocked-by-batch"},
                deadline_at_ns=None,
                command_id="cmd-bg-wake-2",
            )
            res2 = stack.wake.run_once(capsule_id="sub-bg")
            self.assertEqual(res2["sub-bg"]["status"], "deferred")

            # Meanwhile, Master Rocko interactive human chat STILL runs immediately in interactive_reserve!
            chat_out = stack.fabric.chat(
                capsule_id="rocko",
                request_id="human-chat-1",
                prompt="Hello Rocko",
            )
            self.assertEqual(chat_out["result"]["content"], "wake-ok")
        finally:
            stack.broker.release(
                lease_id=blocker.receipt.lease_id,
                fencing_token=blocker.receipt.fencing_token,
                owner_instance_id="w22-instance",
                operation_id="op-batch-hold",
                reason="test_done",
                now_ns=time.time_ns(),
            )


class Wave22MemoryQuotasAndReclamationTests(unittest.TestCase):
    def test_per_capsule_memory_quota_and_transactional_purge_preserves_inherited_blocks(self):
        with tempfile.TemporaryDirectory(prefix="w22-mem-") as td:
            store = CapsuleMemoryStore(
                Path(td) / "memory.sqlite3",
                max_capsule_records=2,
                max_capsule_bytes=64 * 1024,
                max_capsule_revisions=4,
            )
            noop = lambda: None

            # sub-noisy saves 2 records (1 normal note + 1 shared source block).
            store.save(
                capsule_id="sub-noisy",
                memory_id="note-1",
                expected_revision=0,
                kind="note",
                title="Note 1",
                content="Noisy content 1",
                tags=[],
                source="",
                outcome="unknown",
                archived=False,
                command_id="cmd-n1",
                actor="capsule/sub-noisy",
                check=noop,
            )
            store.save(
                capsule_id="sub-noisy",
                memory_id="shared-block",
                expected_revision=0,
                kind="block",
                title="Shared Block",
                content="Inherited knowledge",
                tags=[],
                source="",
                outcome="unknown",
                archived=False,
                command_id="cmd-nb",
                actor="capsule/sub-noisy",
                check=noop,
                attributes={"recall_mode": "pinned"},
            )
            # 3rd record for sub-noisy hits its per-capsule quota (2).
            with self.assertRaises(MemoryCapacityError):
                store.save(
                    capsule_id="sub-noisy",
                    memory_id="note-overflow",
                    expected_revision=0,
                    kind="note",
                    title="Overflow",
                    content="Blocked by fair per-capsule quota",
                    tags=[],
                    source="",
                    outcome="unknown",
                    archived=False,
                    command_id="cmd-novf",
                    actor="capsule/sub-noisy",
                    check=noop,
                )

            # Master Rocko AND sibling sub-quiet are COMPLETELY unaffected!
            for idx in range(3):
                store.save(
                    capsule_id="rocko",
                    memory_id=f"rocko-note-{idx}",
                    expected_revision=0,
                    kind="note",
                    title=f"Rocko {idx}",
                    content="Master Rocko keeps full quota",
                    tags=[],
                    source="",
                    outcome="unknown",
                    archived=False,
                    command_id=f"cmd-r-{idx}",
                    actor="capsule/rocko",
                    check=noop,
                )
            # sub-quiet inherits sub-noisy's shared-block!
            store.save(
                capsule_id="sub-quiet",
                memory_id="inherited-link",
                expected_revision=0,
                kind="block",
                title="Inherited",
                content="",
                tags=[],
                source="",
                outcome="unknown",
                archived=False,
                command_id="cmd-q-inh",
                actor="capsule/sub-quiet",
                check=noop,
                check_source=lambda cid: None,
                attributes={
                    "recall_mode": "pinned",
                    "source_block": {"capsule_id": "sub-noisy", "memory_id": "shared-block"},
                },
            )

            # Purge sub-noisy: note-1 is reclaimed, shared-block is PRESERVED because sub-quiet inherits it!
            purged = store.purge_capsule("sub-noisy")
            self.assertEqual(purged["purged_records"], 1)
            self.assertEqual(purged["preserved_referenced_records"], 1)
            self.assertGreater(purged["reclaimed_bytes"], 0)
            with self.assertRaises(KeyError):
                store.get(capsule_id="sub-noisy", memory_id="note-1", check=noop)
            # Inherited source block is still intact and readable!
            kept = store.get(capsule_id="sub-noisy", memory_id="shared-block", check=noop)
            self.assertEqual(kept["content"], "Inherited knowledge")

            # Verify capacity table matches live rows to the exact byte/record/revision!
            with closing(sqlite3.connect(store.database_path)) as conn:
                cap = conn.execute("SELECT bytes, records, revisions FROM capacity WHERE singleton=1").fetchone()
                actual_rec = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
                actual_rev_bytes, actual_rev_cnt = conn.execute(
                    "SELECT COALESCE(SUM(length(document)),0), COUNT(*) FROM revisions"
                ).fetchone()
            self.assertEqual(cap[0], actual_rev_bytes)
            self.assertEqual(cap[1], actual_rec)
            self.assertEqual(cap[2], actual_rev_cnt)

    def test_memory_cleanup_batch_replay_preserved_on_partial_purge_and_policy_quota_and_run_due_race(self):
        from agent_rocko.memory_cleanup import cleanup_archive
        from agent_rocko.memory_maintenance import run_due, save_policy

        with tempfile.TemporaryDirectory(prefix="w22-mem2-") as td:
            store = CapsuleMemoryStore(
                Path(td) / "memory.sqlite3",
                max_capsule_records=8,
                max_capsule_bytes=64 * 1024,
                max_capsule_revisions=6,
            )
            noop = lambda: None
            # Create two notes on sub-batch: one inherited block + one unreferenced note.
            b1 = store.save(
                capsule_id="sub-batch",
                memory_id="b-shared",
                expected_revision=0,
                kind="block",
                title="Shared Block",
                content="Keep me",
                tags=[],
                source="",
                outcome="unknown",
                archived=False,
                command_id="cmd-b1",
                actor="capsule/sub-batch",
                check=noop,
                attributes={"recall_mode": "pinned", "invalidated": True},
            )["record"]
            n2 = store.save(
                capsule_id="sub-batch",
                memory_id="n-plain",
                expected_revision=0,
                kind="note",
                title="Plain Note",
                content="Part of batch",
                tags=[],
                source="",
                outcome="unknown",
                archived=False,
                command_id="cmd-n2",
                actor="capsule/sub-batch",
                check=noop,
                attributes={"invalidated": True},
            )["record"]
            # Sibling inherits b-shared.
            store.save(
                capsule_id="sub-sib",
                memory_id="sib-link",
                expected_revision=0,
                kind="block",
                title="Link",
                content="",
                tags=[],
                source="",
                outcome="unknown",
                archived=False,
                command_id="cmd-sib",
                actor="capsule/sub-sib",
                check=noop,
                check_source=lambda cid: None,
                attributes={
                    "recall_mode": "pinned",
                    "source_block": {"capsule_id": "sub-batch", "memory_id": "b-shared"},
                },
            )
            # Archive both in ONE cleanup batch.
            selections = [
                {"memory_id": "b-shared", "revision": b1["revision"], "sha256": b1["sha256"]},
                {"memory_id": "n-plain", "revision": n2["revision"], "sha256": n2["sha256"]},
            ]
            cleanup_archive(
                store=store,
                capsule_id="sub-batch",
                policy={"attention": "invalidated"},
                selections=selections,
                command_id="cmd-batch-archive-1",
                actor="capsule/sub-batch",
                check=noop,
            )
            # Partial purge MUST keep n-plain too because it shares the cleanup batch with protected b-shared!
            purged = store.purge_capsule("sub-batch")
            self.assertEqual(purged["preserved_referenced_records"], 2)
            # Exact replay of the cleanup batch MUST still succeed cleanly!
            replayed = cleanup_archive(
                store=store,
                capsule_id="sub-batch",
                policy={"attention": "invalidated"},
                selections=selections,
                command_id="cmd-batch-archive-1",
                actor="capsule/sub-batch",
                check=noop,
            )
            self.assertTrue(replayed["replayed"])

            # P2-4: Policy edits count toward per-capsule revision quota (6 total for sub-batch; 4 used by notes+batch).
            now_ms = int(time.time() * 1000)
            p1 = save_policy(
                store=store,
                capsule_id="sub-batch",
                policy={"enabled": True, "attention": "invalidated", "max_confidence": None, "interval_seconds": 60, "batch_size": 2},
                expected_revision=0,
                command_id="cmd-pol-1",
                actor="capsule/sub-batch",
                check=noop,
                now_ms=now_ms,
            )["record"]
            p2 = save_policy(
                store=store,
                capsule_id="sub-batch",
                policy={"enabled": True, "attention": "expired", "max_confidence": None, "interval_seconds": 60, "batch_size": 2},
                expected_revision=p1["revision"],
                command_id="cmd-pol-2",
                actor="capsule/sub-batch",
                check=noop,
                now_ms=now_ms + 1,
            )["record"]
            # Next enabling edit exceeds per-capsule revision quota (6) -> MemoryCapacityError!
            with self.assertRaises(MemoryCapacityError):
                save_policy(
                    store=store,
                    capsule_id="sub-batch",
                    policy={"enabled": True, "attention": "invalidated", "max_confidence": None, "interval_seconds": 120, "batch_size": 2},
                    expected_revision=p2["revision"],
                    command_id="cmd-pol-3",
                    actor="capsule/sub-batch",
                    check=noop,
                    now_ms=now_ms + 2,
                )

            # P2-3: run_due handles a concurrently purged policy gracefully (even if purged between due-SELECT and BEGIN IMMEDIATE!).
            store2 = CapsuleMemoryStore(Path(td) / "memory_race.sqlite3")
            save_policy(
                store=store2,
                capsule_id="sub-due",
                policy={"enabled": True, "attention": "expired", "max_confidence": None, "interval_seconds": 60, "batch_size": 2},
                expected_revision=0,
                command_id="cmd-pol-due",
                actor="capsule/sub-due",
                check=noop,
                now_ms=now_ms,
            )
            import agent_rocko.memory_maintenance as _mm
            real_current = _mm._current

            def purge_then_current(conn, cid):
                if cid == "sub-due":
                    conn.execute("DELETE FROM cleanup_policies WHERE capsule_id=?", (cid,))
                    conn.execute("DELETE FROM cleanup_policy_revisions WHERE capsule_id=?", (cid,))
                return real_current(conn, cid)

            with mock.patch.object(_mm, "_current", side_effect=purge_then_current):
                self.assertIsNone(
                    run_due(store=store2, now_ms=now_ms + 120_000, check=lambda actor, cid: None)
                )

    def test_fabric_reclaim_archived_capsule_memory_checks_lifecycle(self):
        stack = _make_stack(self)
        stack.fabric.create_capsule(
            capsule_id="sub-reclaim",
            parent_capsule_id="rocko",
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name="Reclaimable",
            objective="Test archival memory reclamation",
            isolation_level="logical",
            project_ids=(),
            capability_ids=("orchestrators.read",),
            can_create_children=False,
            max_descendant_depth=0,
            command_id="cmd-create-reclaim",
            _initial_grantees=(("capsule", "rocko"), ("user", "user")),
        )
        stack.fabric.memory.save(
            capsule_id="sub-reclaim",
            memory_id="ephemeral-1",
            expected_revision=0,
            kind="note",
            title="Temp",
            content="Reclaimable note",
            tags=[],
            source="",
            outcome="unknown",
            archived=False,
            command_id="cmd-rec-note",
            actor="capsule/sub-reclaim",
            check=lambda: None,
        )
        # Refuses master rocko and active sub-agents!
        with self.assertRaises(ValueError):
            stack.fabric.reclaim_archived_capsule_memory("rocko")
        with self.assertRaises(ValueError):
            stack.fabric.reclaim_archived_capsule_memory("sub-reclaim")

        # Archive sub-reclaim -> reclamation succeeds!
        snap1 = stack.fabric.agent_graph.snapshot()
        c1 = next(c for c in snap1.capsules if c.capsule_id == "sub-reclaim")
        stack.fabric.agent_graph.transition_capsule(
            "sub-reclaim",
            "cancelled",
            expected_graph_revision=snap1.revision,
            expected_capsule_revision=c1.revision,
            observed_at_ns=time.time_ns(),
            command_id="cmd-rec-cancel",
        )
        snap2 = stack.fabric.agent_graph.snapshot()
        c2 = next(c for c in snap2.capsules if c.capsule_id == "sub-reclaim")
        stack.fabric.agent_graph.transition_capsule(
            "sub-reclaim",
            "archived",
            expected_graph_revision=snap2.revision,
            expected_capsule_revision=c2.revision,
            observed_at_ns=time.time_ns(),
            command_id="cmd-rec-archive",
        )
        summary = stack.fabric.reclaim_archived_capsule_memory("sub-reclaim")
        self.assertEqual(summary["purged_records"], 1)
        self.assertGreater(summary["reclaimed_bytes"], 0)

    def test_purge_does_not_preserve_non_cleanup_or_like_wildcard_command_ids(self):
        stack = _make_stack(self)
        mem = stack.fabric.memory
        noop = lambda: None
        # P2-2: Ordinary save() MUST reject the reserved memory-cleanup/ command_id prefix!
        with self.assertRaisesRegex(ValueError, "Reserved memory-cleanup/"):
            mem.save(
                capsule_id="sub-wild",
                memory_id="block-reserved",
                expected_revision=0,
                kind="block",
                title="Reserved",
                content="Should fail",
                tags=[],
                source="",
                outcome="unknown",
                archived=False,
                command_id="memory-cleanup/" + ("a" * 64) + "/0",
                actor="capsule/sub-wild",
                check=noop,
                attributes={"recall_mode": "pinned"},
            )
        # Also test legacy DB rows containing non-cleanup "memory-cleanup/custom_name/0" and
        # SQL LIKE wildcard lookalike "memory-cleanup/customXname/0": purge MUST NOT preserve unrelated!
        mem.save(
            capsule_id="sub-wild",
            memory_id="block-wild",
            expected_revision=0,
            kind="block",
            title="Shared block",
            content="Shared content",
            tags=[],
            source="",
            outcome="unknown",
            archived=False,
            command_id="cmd-wild-0",
            actor="capsule/sub-wild",
            check=noop,
            attributes={"recall_mode": "pinned"},
        )
        mem.save(
            capsule_id="rocko",
            memory_id="child-wild",
            expected_revision=0,
            kind="block",
            title="Inherited",
            content="",
            tags=[],
            source="",
            outcome="unknown",
            archived=False,
            command_id="cmd-inherit-wild",
            actor="capsule/rocko",
            check=noop,
            check_source=lambda cid: None,
            attributes={
                "recall_mode": "pinned",
                "source_block": {"capsule_id": "sub-wild", "memory_id": "block-wild"},
            },
        )
        mem.save(
            capsule_id="sub-wild",
            memory_id="note-unrelated",
            expected_revision=0,
            kind="note",
            title="Unrelated",
            content="Must be purged despite LIKE wildcard similarity",
            tags=[],
            source="",
            outcome="unknown",
            archived=False,
            command_id="cmd-wild-1",
            actor="capsule/sub-wild",
            check=noop,
            attributes={},
        )
        # Also test legacy pre-upgrade DB rows with cleanup-shaped 64-hex IDs on two ordinary
        # saves (different request_sha256): exact replay MUST still succeed, and purge MUST NOT
        # preserve the unrelated note!
        fake_hex = "a" * 64
        with mem._connect(capsule_id="sub-wild") as conn:
            conn.execute(
                "UPDATE revisions SET command_id=? WHERE capsule_id=? AND memory_id=?",
                (f"memory-cleanup/{fake_hex}/0", "sub-wild", "block-wild"),
            )
            conn.execute(
                "UPDATE revisions SET command_id=? WHERE capsule_id=? AND memory_id=?",
                (f"memory-cleanup/{fake_hex}/1", "sub-wild", "note-unrelated"),
            )
            conn.commit()
        replayed_legacy = mem.save(
            capsule_id="sub-wild",
            memory_id="block-wild",
            expected_revision=0,
            kind="block",
            title="Shared block",
            content="Shared content",
            tags=[],
            source="",
            outcome="unknown",
            archived=False,
            command_id=f"memory-cleanup/{fake_hex}/0",
            actor="capsule/sub-wild",
            check=noop,
            attributes={"recall_mode": "pinned"},
        )
        self.assertTrue(replayed_legacy["replayed"])
        summary = mem.purge_capsule("sub-wild")
        self.assertEqual(summary["preserved_referenced_records"], 1)
        self.assertEqual(summary["purged_records"], 1)
        with self.assertRaises(KeyError):
            mem.get(capsule_id="sub-wild", memory_id="note-unrelated", check=noop)
        self.assertIsNotNone(mem.get(capsule_id="sub-wild", memory_id="block-wild", check=noop))


class Wave22GraphCapacityAndCompletionResilienceTests(unittest.TestCase):
    def test_agent_graph_stream_capacity_status_thresholds(self):
        import agent_rocko.durable_agent_graph as _dag

        stack = _make_stack(self)
        graph = stack.fabric.agent_graph
        # Add enough graph events so integer thresholds separate warning (80%) and critical (95%).
        for i in range(25):
            stack.fabric.create_goal(
                goal_id=f"g-cap-{i}",
                owner_capsule_id="rocko",
                parent_goal_id=None,
                objective=f"Capacity goal {i}",
                acceptance_check_ids=("chk",),
                deadline_at_ns=None,
                command_id=f"cmd-cap-{i}",
            )
        st_ok = graph.stream_capacity_status()
        self.assertEqual(st_ok["warning_level"], "ok")
        self.assertEqual(st_ok["max_events"], MAX_AGENT_GRAPH_STREAM_EVENTS)
        seq = st_ok["sequence"]
        self.assertGreaterEqual(seq, 25)

        # Exercise the real live snapshot() path across warning/critical/exhausted thresholds.
        with mock.patch.object(_dag, "MAX_AGENT_GRAPH_STREAM_EVENTS", int(seq / 0.85)):
            self.assertEqual(graph.stream_capacity_status()["warning_level"], "warning")
        with mock.patch.object(_dag, "MAX_AGENT_GRAPH_STREAM_EVENTS", int(seq / 0.96)):
            self.assertEqual(graph.stream_capacity_status()["warning_level"], "critical")
        with mock.patch.object(_dag, "MAX_AGENT_GRAPH_STREAM_EVENTS", seq):
            st_ex = graph.stream_capacity_status()
            self.assertEqual(st_ex["warning_level"], "exhausted")
            self.assertEqual(st_ex["remaining_events"], 0)

    def test_completion_delivery_session_busy_race_does_not_burn_max_deferrals(self):
        from agent_rocko.global_resource_contracts import (
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            GlobalResourceRequest,
        )
        from agent_rocko.global_work_scheduler import (
            GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
            GlobalScheduledWork,
            GlobalWorkGraph,
        )
        from agent_rocko.resource_contracts import AdmissionClass

        stack = _make_stack(self)
        # P1-4: DurableOperationGraphAuthority allows replacing a never-admitted pending batch chat request!
        op_auth = stack.fabric._operation_authority("op-batch-replace")
        now_ns = time.time_ns()
        req1 = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id="resource/chat/w22-batch-1",
            operation_id="op-batch-replace",
            workload_id="wl-batch-1",
            workload_kind="chat",
            owner_instance_id="rocko",
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(100, 10_000_000, 1, 0, 0, {}),
            submitted_at_ns=now_ns,
            lease_duration_ns=60_000_000_000,
            priority=500,
            preemptible=True,
        )
        g1 = GlobalWorkGraph(
            GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
            "graph-batch-1",
            1,
            (GlobalScheduledWork(req1, (), 60_000_000_000, ()),),
        )
        snap = op_auth.create(g1, owner_capsule_id="rocko", created_at_ns=now_ns, command_id="cmd-op-b1").snapshot
        req2 = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id="resource/chat/w22-batch-1",
            operation_id="op-batch-replace",
            workload_id="wl-batch-1",
            workload_kind="chat",
            owner_instance_id="rocko",
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(150, 12_000_000, 1, 0, 0, {}),
            submitted_at_ns=now_ns,
            lease_duration_ns=60_000_000_000,
            priority=500,
            preemptible=True,
        )
        replaced = op_auth.replace_pending_chat_resource_request(
            req2,
            expected_operation_revision=snap.revision,
            expected_graph_sha256=snap.graph.sha256(),
            observed_at_ns=now_ns,
            command_id="cmd-op-b1-replace",
        ).snapshot
        self.assertEqual(replaced.graph.items[0].request.requested.cpu_millicores, 150)

        # P1-5: Real session_busy race in deliver_one does NOT burn max_deferrals even when notification_busy is None!
        delivery = stack.workflow_runtime.delivery
        wf_id = "wf-busy-race"
        now_ns = time.time_ns()
        fake_notice = SimpleNamespace(
            request_id="req-wf-busy",
            content="{}",
            as_dict=lambda: {
                "completion": {
                    "workflow_id": wf_id,
                    "owner_capsule_id": "rocko",
                    "status": "accepted",
                    "current_operation_id": "op-busy-1",
                }
            },
        )
        fake_config = {
            "workflow_id": wf_id,
            "owner_capsule_id": "rocko",
            "completion_delivery": {"root_id": "root-busy"},
        }
        fake_root = {
            "root_id": "root-busy",
            "origin": {"kind": "user_message", "capsule_id": "rocko"},
            "expires_at_ns": now_ns + 6 * 3600 * 1_000_000_000,  # Full 6-hour default lifetime.
            "limits": {"max_deferrals": 1},
        }
        state_box: list[dict | None] = [None]
        updates: list[dict] = []

        def fake_update(workflow_id, req_id, state, *, expected_revision=0, **kw):
            rev = expected_revision + 1
            terminal = state in {"delivered", "failed", "cancelled", "indeterminate", "blocked"}
            # Enforce the real workflow_delivery_journal.py receipt bound (240 non-terminal / 256 terminal)!
            if rev > (256 if terminal else 240):
                raise RuntimeError("delivery receipt bound reached")
            row = {
                "workflow_id": workflow_id,
                "request_id": req_id,
                "state": state,
                "revision": rev,
                "deferrals": kw.get("deferrals", 0),
                "next_attempt_at_ns": kw.get("next_attempt_at_ns", 0),
                **kw,
            }
            state_box[0] = row
            updates.append(row)
            return row

        now_box = [now_ns]
        delivery.clock = lambda: now_box[0]
        with mock.patch.object(stack.workflow_runtime, "completion_notice", return_value=fake_notice), \
                mock.patch.object(stack.workflow_runtime, "completion_owner_released", return_value=True), \
                mock.patch.object(stack.workflow_runtime.controller, "_journal", return_value=SimpleNamespace(snapshot=lambda: {"config": fake_config, "run_requests": [{"run_id": "r1"}]})), \
                mock.patch.object(delivery.journal, "validate_workflow", return_value=fake_root), \
                mock.patch.object(delivery.journal, "root", return_value=fake_root), \
                mock.patch.object(delivery.journal, "delivery", side_effect=lambda _wf: state_box[0]), \
                mock.patch.object(delivery.journal, "reserve_turn", return_value=None), \
                mock.patch.object(delivery.journal, "update_delivery", side_effect=fake_update), \
                mock.patch.object(delivery, "_evidence", return_value=(stack.fabric._chat_capsule("rocko"), (), set())), \
                mock.patch.object(stack.workflow_runtime.nested, "cancellation", return_value=None), \
                mock.patch.object(stack.fabric, "notification_busy", return_value=None), \
                mock.patch.object(stack.fabric, "notify", side_effect=HarnessNotificationDeferred("session_busy")):
            # Drive session_busy races across the ENTIRE 6-hour lifetime advancing to next_attempt_at_ns:
            # MUST NEVER hit the 240-receipt journal bound or burn max_deferrals, and MUST expire cleanly!
            attempts = 0
            res = None
            while attempts < 200:
                attempts += 1
                res = delivery.deliver_one(wf_id)
                if res["state"] == "blocked":
                    break
                self.assertEqual(res["state"], "deferred", res)
                self.assertEqual(res["deferrals"], 0)
                self.assertLessEqual(res["revision"], 232)
                self.assertGreater(res["next_attempt_at_ns"], now_box[0])
                self.assertLessEqual(res["next_attempt_at_ns"], fake_root["expires_at_ns"])
                now_box[0] = res["next_attempt_at_ns"]
            self.assertGreaterEqual(attempts, 35)
            self.assertEqual(res["state"], "blocked")
            self.assertEqual(res["reason"], "continuation_lifetime_exhausted")
            self.assertLessEqual(res["revision"], 233)

            # P1-5 mixed-deferral budget: even with default max_deferrals=32, running session_busy
            # races right up to its ceiling AND THEN switching to resource_capacity MUST leave room
            # for all 32 counted deferrals without ever hitting the 240-receipt journal bound!
            mixed_root = dict(
                fake_root,
                expires_at_ns=now_ns + 24 * 3600 * 1_000_000_000,
                limits={"max_deferrals": 32},
            )
            state_box[0] = None
            delivery._busy_probes.clear()
            delivery._busy_races.clear()
            now_box[0] = now_ns
            mode = ["session_busy"]

            def mixed_notify(**_kw):
                raise HarnessNotificationDeferred(mode[0])

            with mock.patch.object(delivery.journal, "validate_workflow", side_effect=lambda _cfg: mixed_root), \
                    mock.patch.object(delivery.journal, "root", side_effect=lambda _rid: mixed_root), \
                    mock.patch.object(stack.fabric, "notify", side_effect=mixed_notify):
                # Drive session_busy all the way to its ceiling (revision 170), THEN credit sleep
                # 6 times to reopen retries, THEN switch to resource_capacity: invariant
                # `revision + 2 * remaining_deferrals <= 234` MUST hold and never hit 240!
                for _ in range(95):
                    r = delivery.deliver_one(wf_id)
                    self.assertEqual(r["state"], "deferred", r)
                    self.assertEqual(r["deferrals"], 0)
                    now_box[0] = r["next_attempt_at_ns"]
                    if r["next_attempt_at_ns"] >= mixed_root["expires_at_ns"]:
                        break
                for _ in range(6):
                    mixed_root = dict(mixed_root, expires_at_ns=mixed_root["expires_at_ns"] + 3600 * 1_000_000_000)
                    delivery._busy_probes.clear()
                    r = delivery.deliver_one(wf_id)
                    self.assertEqual(r["state"], "deferred", r)
                    now_box[0] = r["next_attempt_at_ns"]
                mode[0] = "resource_capacity"
                final_mixed = None
                for _ in range(32):
                    delivery._busy_probes.clear()
                    final_mixed = delivery.deliver_one(wf_id)
                    if final_mixed["state"] == "blocked":
                        break
                    now_box[0] = final_mixed["next_attempt_at_ns"]
                self.assertEqual(final_mixed["state"], "blocked")
                self.assertEqual(final_mixed["reason"], "delivery_deferral_limit")
                self.assertEqual(final_mixed["deferrals"], 32)
                self.assertLessEqual(final_mixed["revision"], 234)

            # Single clock read at expiry: if clock hits expires_at_ns right inside notify race,
            # returns blocked(continuation_lifetime_exhausted) and never saves deferred at expiry!
            state_box[0] = None

            def clock_steps():
                # 1st call: preflight (< expires), 2nd call: catch block (== expires).
                clock_steps.n += 1
                return fake_root["expires_at_ns"] - 1 if clock_steps.n == 1 else fake_root["expires_at_ns"]

            clock_steps.n = 0
            delivery._busy_probes.clear()
            delivery.clock = clock_steps
            expired_res = delivery.deliver_one(wf_id)
            self.assertEqual(expired_res["state"], "blocked")
            self.assertEqual(expired_res["reason"], "continuation_lifetime_exhausted")

    def test_pre_wave22_pending_interactive_mailbox_wake_retries_cleanly(self):
        from agent_rocko.model_provider import ModelMessage

        stack = _make_stack(self)
        capsule = stack.fabric._chat_capsule("rocko")
        request_id = "wake-pre-w22-1"
        op_id, wl_id, graph_id = stack.fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
        provider = stack.executor
        req = ModelRequest(
            request_id=request_id,
            messages=(ModelMessage(role="user", content="pre-wave22 wake"),),
            max_output_tokens=64,
            temperature=0.0,
        )
        # Seed a pending pre-Wave-22 interactive chat resource graph (attempt=0, state=pending).
        governor = stack.harness_runtime.resource_governor
        now_ns = time.time_ns()
        pre_req = governor.resource_request(
            provider,
            req,
            phase="chat",
            operation_id=op_id,
            workload_id=wl_id,
            owner_instance_id=capsule.capsule_id,
            submitted_at_ns=now_ns,
            admission_class_override=None,  # interactive (pre-Wave-22)
        )
        from agent_rocko.global_work_scheduler import (
            GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
            GlobalScheduledWork,
            GlobalWorkGraph,
        )

        g = GlobalWorkGraph(
            GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
            graph_id,
            1,
            (GlobalScheduledWork(pre_req, (), pre_req.lease_duration_ns, ()),),
        )
        stack.fabric._operation_authority(op_id).create(
            g, owner_capsule_id=capsule.capsule_id, created_at_ns=now_ns, command_id=f"create-{op_id}"
        )
        # Retrying this pre-Wave-22 pending wake with background_wake=True MUST succeed (not mismatch)!
        _authority, _workload, lease = stack.fabric._chat_resource_workload(
            capsule,
            request_id=request_id,
            provider=provider,
            request=req,
            allow_pending_retry=True,
            background_wake=True,
        )
        try:
            self.assertEqual(lease.receipt.request.admission_class.name, "interactive")
        finally:
            stack.fabric._release_chat_tool_lease(
                lease_id=lease.receipt.lease_id,
                fencing_token=lease.receipt.fencing_token,
                owner_instance_id=lease.receipt.request.owner_instance_id,
                operation_id=op_id,
                reason="test_cleanup",
            )

    def test_stream_capacity_status_stays_consistent_with_warm_checkpoint_replay(self):
        from agent_rocko.agent_graph_checkpoint import GRAPH_CHECKPOINT_EVENT
        from agent_rocko.harness_event_store import HarnessEventSpec

        stack = _make_stack(self)
        graph = stack.fabric.agent_graph
        snap = graph.snapshot()
        before = graph.stream_capacity_status()
        self.assertEqual(before["checkpoint_revision"], 0)
        self.assertEqual(before["checkpoint_state"], "missing")

        # P2-5: Forged/unverified checkpoint event with bogus revision 999_999 MUST be ignored!
        forged_payload = {
            "schema_version": 1,
            "graph_id": graph.graph_id,
            "revision": 999_999,
            "source_sequence": before["sequence"],
            "source_head_hash": graph._cached_stream_head_hash,
            "archive": {"artifact_id": "forged", "sha256": "0" * 64, "byte_count": 2},
        }
        graph.event_store.append_command(
            command_id="cmd-forged-ckpt-1",
            command=forged_payload,
            stream_id=graph.stream_id,
            stream_kind="session",
            session=graph.session,
            operation_id=None,
            correlation_id="cmd-forged-ckpt-1",
            events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, forged_payload),),
        )
        after_forged = graph.stream_capacity_status()
        self.assertEqual(after_forged["checkpoint_revision"], 0)
        self.assertEqual(after_forged["checkpoint_state"], "missing")

        # P2-5: Tampered archive with matching revision & last_event_hash but modified capsule
        # objective MUST be rejected (full snapshot equality), and malformed archive raising
        # TypeError MUST NOT interrupt warm replay!
        from dataclasses import replace as _dc_replace

        tampered_snap = _dc_replace(
            snap,
            capsules=tuple(
                _dc_replace(c, objective="TAMPERED-OBJECTIVE") if i == 0 else c
                for i, c in enumerate(snap.capsules)
            ),
        )
        tampered_ref = graph._checkpoint_archive.save(tampered_snap)
        tampered_payload = {
            "schema_version": 1,
            "graph_id": graph.graph_id,
            "revision": snap.revision,
            "source_sequence": after_forged["sequence"],
            "source_head_hash": graph._cached_stream_head_hash,
            "archive": tampered_ref.as_dict(),
        }
        graph.event_store.append_command(
            command_id="cmd-tampered-ckpt-1",
            command=tampered_payload,
            stream_id=graph.stream_id,
            stream_kind="session",
            session=graph.session,
            operation_id=None,
            correlation_id="cmd-tampered-ckpt-1",
            events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, tampered_payload),),
        )
        after_tampered = graph.stream_capacity_status()
        self.assertEqual(after_tampered["checkpoint_revision"], 0)
        self.assertEqual(after_tampered["checkpoint_state"], "missing")

        # Deeply nested archive JSON (raises RecursionError on CPython 3.13, ValueError on 3.14)
        # AND an explicit deterministic RecursionError from AgentGraphCheckpoint.read MUST NOT
        # interrupt warm snapshot() or stream_capacity_status() on any Python version!
        import sys
        from agent_rocko.agent_graph_archive import ARCHIVE_MEDIA_TYPE
        from agent_rocko.agent_graph_checkpoint import AgentGraphCheckpoint

        nest_depth = max(4000, sys.getrecursionlimit() * 4)
        nested_ref = graph._checkpoint_archive.artifacts.put_bytes(
            b"[" * nest_depth + b"]" * nest_depth,
            media_type=ARCHIVE_MEDIA_TYPE,
        )
        malformed_payload = {
            "schema_version": 1,
            "graph_id": graph.graph_id,
            "revision": snap.revision,
            "source_sequence": after_tampered["sequence"],
            "source_head_hash": graph._cached_stream_head_hash,
            "archive": nested_ref.as_dict(),
        }
        graph.event_store.append_command(
            command_id="cmd-malformed-ckpt-1",
            command=malformed_payload,
            stream_id=graph.stream_id,
            stream_kind="session",
            session=graph.session,
            operation_id=None,
            correlation_id="cmd-malformed-ckpt-1",
            events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, malformed_payload),),
        )
        after_malformed = graph.stream_capacity_status()
        self.assertEqual(after_malformed["checkpoint_revision"], 0)
        self.assertEqual(after_malformed["checkpoint_state"], "missing")

        # Deterministic RecursionError check independent of CPython json C-stack limits.
        rec_payload = dict(
            malformed_payload,
            source_sequence=after_malformed["sequence"],
            source_head_hash=graph._cached_stream_head_hash,
        )
        graph.event_store.append_command(
            command_id="cmd-rec-ckpt-1",
            command=rec_payload,
            stream_id=graph.stream_id,
            stream_kind="session",
            session=graph.session,
            operation_id=None,
            correlation_id="cmd-rec-ckpt-1",
            events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, rec_payload),),
        )
        with mock.patch.object(
            AgentGraphCheckpoint, "read", side_effect=RecursionError("simulated recursion depth")
        ):
            after_rec = graph.stream_capacity_status()
        self.assertEqual(after_rec["checkpoint_revision"], 0)
        self.assertEqual(after_rec["checkpoint_state"], "missing")

        # P2-5: Genuine checkpoint saved to _checkpoint_archive after a prior write_failed state:
        # warm snapshot() / stream_capacity_status() validates archive + source anchor + full state
        # and atomically updates BOTH revision AND state to 'captured'.
        graph._checkpoint_state = "write_failed"
        ref = graph._checkpoint_archive.save(snap)
        payload = {
            "schema_version": 1,
            "graph_id": graph.graph_id,
            "revision": snap.revision,
            "source_sequence": after_rec["sequence"],
            "source_head_hash": graph._cached_stream_head_hash,
            "archive": ref.as_dict(),
        }
        graph.event_store.append_command(
            command_id="cmd-sim-ckpt-1",
            command=payload,
            stream_id=graph.stream_id,
            stream_kind="session",
            session=graph.session,
            operation_id=None,
            correlation_id="cmd-sim-ckpt-1",
            events=(HarnessEventSpec(GRAPH_CHECKPOINT_EVENT, payload),),
        )
        after = graph.stream_capacity_status()
        self.assertEqual(after["sequence"], after_rec["sequence"] + 1)
        self.assertEqual(after["checkpoint_revision"], snap.revision)
        self.assertEqual(after["checkpoint_state"], "captured")


if __name__ == "__main__":
    unittest.main()
