"""Wave 20: Wake-on-Message, Wake-on-Schedule & Reliable Bidirectional Inter-Agent Messaging.

Pure stdlib unittest: real OrchestratorFabric, real ModelHarnessRuntime, real
HarnessEventStore, real GlobalResourceBroker, real MailboxWakeDelivery.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.contract_spine.artifact import ArtifactIdentity
from agent_rocko.contract_spine.retained_agent import MAX_AGENT_MAILBOX_MESSAGES
from agent_rocko.durable_agent_graph import (
    DurableAgentGraphConflict,
    GRAPH_REVISION_MISMATCH,
    SCHEDULE_SENDER_PREFIX,
    schedule_sender_agent_id,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.mailbox_wake_delivery import (
    MailboxWakeDelivery,
    MailboxWakeShutdownParticipant,
)
from agent_rocko.mailbox_wake_notice import (
    MailboxWakeNotice,
    WAKE_ORIGIN,
    validate_wake,
)
from agent_rocko.model_harness_runtime import (
    HarnessNotificationDeferred,
    ModelHarnessRuntime,
)
from agent_rocko.model_provider import ModelExecutionResult, ModelRoute
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import (
    build_orchestrator_application_service_bindings,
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
USER_PRINCIPAL = ApplicationPrincipal.internal(
    "user",
    ("orchestrators:read", "orchestrators:manage", "orchestrators:chat"),
)


class _RecordingExecutor:
    def __init__(self, provider_id: str, port: int, on_execute=None) -> None:
        self.route = ModelRoute(
            provider_id,
            f"http://127.0.0.1:{port}/v1",
            provider_id + "-model",
        )
        self.on_execute = on_execute
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        with self._lock:
            self.calls.append({
                "request_id": request.request_id,
                "messages": list(request.messages),
            })
        output = f"Handled {request.request_id}"
        if callable(self.on_execute):
            custom = self.on_execute(request)
            if isinstance(custom, str):
                output = custom
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=output,
            finish_reason="stop",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=None,
            stream_event_count=0,
            response_sha256=hashlib.sha256(output.encode("utf-8")).hexdigest(),
        )


class _Resolver:
    def __init__(self, executor: _RecordingExecutor) -> None:
        self.executor = executor

    def configured_model_routes(self):
        return []

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        return self.executor


class _Wave20Stack:
    """Real OrchestratorFabric + ModelHarnessRuntime + MailboxWakeDelivery harness."""

    def __init__(self, test: unittest.TestCase, *, on_execute=None, **wake_kwargs) -> None:
        folder = tempfile.TemporaryDirectory(prefix="w20-", ignore_cleanup_errors=True)
        test.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        state = self.root / "state"
        self.broker = GlobalResourceBroker(
            state / "resources.sqlite3",
            ResourceBudget(
                ResourceVector(4_000, 4_000_000_000, 32, 0, 0, {}),
                ResourceVector(1_000, 1_000_000_000, 8, 0, 0, {}),
                ResourceVector(0, 0, 0, 0, 0, {}),
            ),
        )
        self.executor = _RecordingExecutor("w20.worker", 18301, on_execute=on_execute)
        self.reviewer = _RecordingExecutor("w20.reviewer", 18302)
        self.harness_runtime = ModelHarnessRuntime(
            HarnessEventStore(state / "harness" / "events.sqlite3"),
            self.executor,
            reviewer=self.reviewer,
            artifact_root=state / "harness" / "artifacts",
            resource_governor=HarnessResourceGovernor(
                self.broker,
                owner_instance_id="w20-instance",
                lease_duration_ns=60_000_000_000,
                phase_resources={
                    phase: ResourceVector(100, 10_000_000, 1, 0, 0, {})
                    for phase in ("chat", "worker", "reviewer")
                },
            ),
        )
        self.log = OperationDebugLog(self.root / "logs")
        self.fabric = OrchestratorFabric(
            state_root=state,
            source_root=ROOT,
            build_id="w20-build",
            instance_id="w20-instance",
            resource_broker=self.broker,
            harness=HarnessBootstrap(self.harness_runtime, ROOT, self.broker),
            operation_log=self.log,
            model_route_execution_resolver=_Resolver(self.executor),
        )
        self.wake = MailboxWakeDelivery(
            self.fabric,
            operation_log=self.log,
            min_wake_interval_seconds=wake_kwargs.pop("min_wake_interval_seconds", 0.0),
            duplicate_window_seconds=wake_kwargs.pop("duplicate_window_seconds", 60.0),
            **wake_kwargs,
        )
        self.fabric.mailbox_wake_delivery = self.wake
        test.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        try:
            self.wake.stop(timeout_seconds=3.0)
        except Exception:
            pass

    def registry(self):
        controller = OrchestrationWorkflowController(self.fabric)
        workflow_runtime = BoundedWorkflowRuntime(controller)
        return build_application_service_registry(
            build_orchestrator_application_service_bindings(
                self.fabric,
                workflow_runtime=workflow_runtime,
            )
        )

    def create_sub(
        self,
        capsule_id: str,
        *,
        parent: str = "rocko",
        can_create_children: bool = True,
        max_depth: int = 2,
        capabilities: tuple[str, ...] = ("orchestrators.read", "orchestrators.manage"),
        reciprocal: bool = True,
    ) -> dict:
        return self.fabric.create_capsule(
            capsule_id=capsule_id,
            parent_capsule_id=parent,
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name=capsule_id,
            objective=f"Autonomous sub-orchestrator {capsule_id}",
            isolation_level="logical",
            project_ids=(),
            capability_ids=capabilities,
            can_create_children=can_create_children,
            max_descendant_depth=max_depth,
            command_id=f"create-{capsule_id}",
            _initial_grantees=(("capsule", parent), ("user", "user")),
            _reciprocal_parent_messaging=reciprocal,
        )


class Wave20ScheduleProvenanceTests(unittest.TestCase):
    def test_schedule_dispatch_uses_schedule_sender_and_wakes_owner(self):
        stack = _Wave20Stack(self)
        stack.create_sub("sub-sched")
        now_ns = time.time_ns()
        stack.fabric.create_goal(
            goal_id="goal-sched",
            owner_capsule_id="sub-sched",
            parent_goal_id=None,
            objective="Run periodic health check",
            acceptance_check_ids=("check-health",),
            deadline_at_ns=None,
            command_id="cmd-goal-sched",
        )
        stack.fabric.transition_goal(
            goal_id="goal-sched",
            state="active",
            command_id="cmd-goal-sched-active",
        )
        stack.fabric.create_schedule(
            schedule_id="sched-health-1",
            owner_capsule_id="sub-sched",
            goal_id="goal-sched",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns,
            enabled=True,
            command_id="cmd-sched-1",
        )

        dispatched = stack.fabric.dispatch_due_schedules(
            observed_at_ns=now_ns + 1000,
            max_dispatches=4,
        )
        self.assertEqual([r["status"] for r in dispatched["receipts"]], ["succeeded"])

        mailbox = stack.fabric.capsule("sub-sched")["mailbox"]
        self.assertEqual(len(mailbox["messages"]), 1)
        msg = mailbox["messages"][0]
        self.assertEqual(msg["sender_agent_id"], schedule_sender_agent_id("sched-health-1"))
        self.assertTrue(msg["sender_agent_id"].startswith(SCHEDULE_SENDER_PREFIX))
        self.assertNotEqual(msg["sender_agent_id"], "user")

        outcomes = stack.wake.run_once(capsule_id="sub-sched")
        self.assertEqual(outcomes["sub-sched"]["status"], "completed")
        self.assertEqual(outcomes["sub-sched"]["acknowledged_count"], 1)

        # Auto-acknowledged and visible in transcript with canonical mailbox.wake provenance.
        after_box = stack.fabric.capsule("sub-sched")["mailbox"]
        self.assertEqual(after_box["messages"][0]["state"], "acknowledged")
        transcript = stack.fabric.transcript(capsule_id="sub-sched")
        self.assertEqual(len(transcript["turns"]), 1)
        turn = transcript["turns"][0]
        self.assertEqual(turn["status"], "completed")
        self.assertIsNone(turn["user"])
        self.assertEqual(turn["notification"]["message_ids"], [msg["message_id"]])
        content = json.loads(turn["notification"]["content"])
        self.assertEqual(content["origin"], WAKE_ORIGIN)
        self.assertIs(content["instruction_authority"], False)
        validate_wake(content["wake"])
        self.assertEqual(content["wake"]["messages"][0]["sender_kind"], "schedule")

    def test_schedule_sender_spoofing_rejected_in_fabric_and_graph(self):
        stack = _Wave20Stack(self)
        stack.create_sub("sub-a")
        stack.create_sub("sub-b")
        now_ns = time.time_ns()
        stack.fabric.create_goal(
            goal_id="goal-a",
            owner_capsule_id="sub-a",
            parent_goal_id=None,
            objective="Only for sub-a",
            acceptance_check_ids=("check-a",),
            deadline_at_ns=None,
            command_id="cmd-goal-a",
        )
        stack.fabric.transition_goal(goal_id="goal-a", state="active", command_id="cmd-goal-a-on")
        stack.fabric.create_schedule(
            schedule_id="sched-a",
            owner_capsule_id="sub-a",
            goal_id="goal-a",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns + 10_000_000_000,
            enabled=True,
            command_id="cmd-sched-a",
        )

        # Direct enqueue_message cannot forge schedule sender identity.
        with self.assertRaises(PermissionError):
            stack.fabric.enqueue_message(
                message_id="forged-1",
                sender_capsule_id=schedule_sender_agent_id("sched-a"),
                recipient_capsule_id="sub-a",
                message_type="assignment",
                visibility="private",
                payload={"schedule_id": "sched-a"},
                deadline_at_ns=None,
                command_id="cmd-forged-1",
            )

        # Direct graph commit rejects wrong owner, unknown schedule, and non-assignment type.
        snap = stack.fabric.agent_graph.snapshot()
        box_b = next(m for m in snap.mailboxes if m.owner_agent_id == "sub-b")
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.agent_graph.enqueue_message(
                expected_graph_revision=snap.revision,
                expected_mailbox_revision=box_b.revision,
                message_id="forged-owner",
                sender_agent_id=schedule_sender_agent_id("sched-a"),
                recipient_agent_id="sub-b",
                message_type="assignment",
                visibility="private",
                created_at_ns=now_ns,
                deadline_at_ns=None,
                payload={"schedule_id": "sched-a"},
                command_id="cmd-forged-owner",
            )
        box_a = next(m for m in snap.mailboxes if m.owner_agent_id == "sub-a")
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.agent_graph.enqueue_message(
                expected_graph_revision=snap.revision,
                expected_mailbox_revision=box_a.revision,
                message_id="forged-type",
                sender_agent_id=schedule_sender_agent_id("sched-a"),
                recipient_agent_id="sub-a",
                message_type="control",
                visibility="private",
                created_at_ns=now_ns,
                deadline_at_ns=None,
                payload={"schedule_id": "sched-a"},
                command_id="cmd-forged-type",
            )
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.agent_graph.enqueue_message(
                expected_graph_revision=snap.revision,
                expected_mailbox_revision=box_a.revision,
                message_id="forged-missing",
                sender_agent_id=schedule_sender_agent_id("does-not-exist"),
                recipient_agent_id="sub-a",
                message_type="assignment",
                visibility="private",
                created_at_ns=now_ns,
                deadline_at_ns=None,
                payload={"schedule_id": "does-not-exist"},
                command_id="cmd-forged-missing",
            )

    def test_long_schedule_id_hashes_within_id_bounds_and_disjoint_from_short(self):
        long_id = "sched-" + ("x" * 120)
        long_sender = schedule_sender_agent_id(long_id)
        short_sender = schedule_sender_agent_id("sched-short")
        self.assertLessEqual(len(long_sender), 128)
        self.assertTrue(long_sender.startswith("schedule:h:"))
        self.assertTrue(short_sender.startswith("schedule:id:"))
        self.assertEqual(long_sender, schedule_sender_agent_id(long_id))
        # A short ID that mimics the hash suffix still maps into the disjoint id: namespace.
        mimic = "h:" + long_sender.removeprefix("schedule:h:")
        self.assertNotEqual(schedule_sender_agent_id(mimic), long_sender)

    def test_direct_graph_schedule_enqueue_requires_prepared_dispatch_and_reconciles_indeterminate(self):
        stack = _Wave20Stack(self)
        stack.create_sub("sub-prov")
        now_ns = time.time_ns()
        stack.fabric.create_goal(
            goal_id="goal-prov",
            owner_capsule_id="sub-prov",
            parent_goal_id=None,
            objective="Verify prepared dispatch proof",
            acceptance_check_ids=("check-prov",),
            deadline_at_ns=None,
            command_id="cmd-goal-prov",
        )
        stack.fabric.transition_goal(goal_id="goal-prov", state="active", command_id="cmd-goal-prov-on")
        stack.fabric.create_schedule(
            schedule_id="sched-prov",
            owner_capsule_id="sub-prov",
            goal_id="goal-prov",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns + 60_000_000_000,
            enabled=False,
            command_id="cmd-sched-prov",
        )
        # Even for the real owner, direct graph enqueue without a prepared dispatch is rejected!
        snap = stack.fabric.agent_graph.snapshot()
        box = next(m for m in snap.mailboxes if m.owner_agent_id == "sub-prov")
        fake_dispatch = "dispatch-never-prepared"
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.agent_graph.enqueue_message(
                expected_graph_revision=snap.revision,
                expected_mailbox_revision=box.revision,
                message_id="schedule-" + hashlib.sha256(fake_dispatch.encode("utf-8")).hexdigest()[:40],
                sender_agent_id=schedule_sender_agent_id("sched-prov"),
                recipient_agent_id="sub-prov",
                message_type="assignment",
                visibility="private",
                created_at_ns=now_ns,
                deadline_at_ns=None,
                payload={"schedule_id": "sched-prov", "dispatch_id": fake_dispatch},
                command_id="schedule-message-" + hashlib.sha256(fake_dispatch.encode("utf-8")).hexdigest(),
            )

        # Simulate crash after schedule_dispatch.prepared + mailbox enqueue committed, before terminal receipt:
        stack.fabric.update_schedule(
            schedule_id="sched-prov",
            interval_ns=None,
            next_due_at_ns=now_ns,
            enabled=True,
            command_id="cmd-sched-prov-enable",
        )
        # First intercept _append_terminal to simulate a crash right after enqueue succeeded.
        def crash_on_terminal(self_disp, prepared_ev, *, status, evidence, failure_code):
            raise RuntimeError("simulated crash before schedule receipt")

        from agent_rocko.durable_schedule_dispatcher import DurableScheduleDispatcher

        with mock.patch.object(DurableScheduleDispatcher, "_append_terminal", crash_on_terminal):
            with self.assertRaises(RuntimeError):
                stack.fabric.dispatch_due_schedules(observed_at_ns=now_ns + 10, max_dispatches=2)

        # Fresh dispatcher reconciles the prepared occurrence as succeeded (NOT indeterminate!).
        stack.fabric._schedule_dispatcher = None
        recovered = stack.fabric.dispatch_due_schedules(observed_at_ns=now_ns + 20, max_dispatches=2)
        self.assertEqual([r["status"] for r in recovered["receipts"]], ["succeeded"])
        self.assertEqual(recovered["recovered_indeterminate_count"], 0)


class Wave20BidirectionalMessagingAndGrantsTests(unittest.TestCase):
    def test_default_shared_creation_grants_reciprocal_child_to_parent_messaging_only(self):
        stack = _Wave20Stack(self)
        registry = stack.registry()
        create_payload = {
            "action": "create",
            "capsule_id": "specialist-1",
            "parent_capsule_id": "rocko",
            "capsule_kind": "sub_orchestrator",
            "origin": "delegated",
            "name": "Specialist 1",
            "objective": "Handle narrow specialist tasks",
            "capability_ids": ["orchestrators.read", "orchestrators.manage"],
            "project_ids": [],
            "can_create_children": False,
            "max_descendant_depth": 0,
            "share_with_creator": True,
            "command_id": "create-specialist-1",
        }
        res = registry.invoke(
            "orchestrators.manage",
            ApplicationServiceContext("req-create-spec", USER_PRINCIPAL),
            create_payload,
        )
        self.assertTrue(res.ok, res)

        # Parent -> Child works, and Child -> Parent works out of the box!
        stack.fabric.require_capsule_permission(
            principal_id="capsule/rocko",
            capsule_id="specialist-1",
            permission="send_messages",
        )
        stack.fabric.require_capsule_permission(
            principal_id="capsule/specialist-1",
            capsule_id="rocko",
            permission="send_messages",
        )
        # Reciprocal grant gives ONLY send_messages on parent (never read_content or publish_content!).
        with self.assertRaises(PermissionError):
            stack.fabric.require_capsule_permission(
                principal_id="capsule/specialist-1",
                capsule_id="rocko",
                permission="read_content",
            )
        with self.assertRaises(PermissionError):
            stack.fabric.require_capsule_permission(
                principal_id="capsule/specialist-1",
                capsule_id="rocko",
                permission="publish_content",
            )

        # Specialist (can_create_children=False) sends a message up to Master Rocko via API.
        specialist_principal = ApplicationPrincipal.internal(
            "capsule/specialist-1",
            ("orchestrators:manage", "orchestrators:read"),
        )
        send_res = registry.invoke(
            "orchestrators.manage",
            ApplicationServiceContext("req-spec-reply", specialist_principal),
            {
                "action": "message",
                "message_id": "spec-to-master-1",
                "sender_capsule_id": "specialist-1",
                "recipient_capsule_id": "rocko",
                "message_type": "completion",
                "visibility": "summary",
                "payload": {"summary": "Specialist report ready"},
                "command_id": "cmd-spec-reply-1",
            },
        )
        self.assertTrue(send_res.ok, send_res)

        # Master wakes on specialist's message and auto-acknowledges it.
        outcomes = stack.wake.run_once(capsule_id="rocko")
        self.assertEqual(outcomes["rocko"]["status"], "completed")
        self.assertEqual(outcomes["rocko"]["message_ids"], ["spec-to-master-1"])

        # Specialist still cannot create children.
        with self.assertRaises(PermissionError):
            stack.fabric.create_capsule(
                capsule_id="illegal-grandchild",
                parent_capsule_id="specialist-1",
                capsule_kind="worker",
                origin="delegated",
                name="Illegal",
                objective="Blocked",
                isolation_level="logical",
                project_ids=(),
                capability_ids=(),
                can_create_children=False,
                max_descendant_depth=0,
                command_id="cmd-illegal",
            )

    def test_opt_in_peer_grant_enables_bidirectional_peer_messaging_and_revocation(self):
        stack = _Wave20Stack(self)
        stack.create_sub("peer-a")
        stack.create_sub("peer-b")
        registry = stack.registry()
        peer_a_principal = ApplicationPrincipal.internal(
            "capsule/peer-a",
            ("orchestrators:manage", "orchestrators:read"),
        )

        # Without a peer grant, peer-a cannot message peer-b.
        denied = registry.invoke(
            "orchestrators.manage",
            ApplicationServiceContext("req-peer-denied", peer_a_principal),
            {
                "action": "message",
                "message_id": "peer-msg-0",
                "sender_capsule_id": "peer-a",
                "recipient_capsule_id": "peer-b",
                "message_type": "question",
                "visibility": "summary",
                "payload": {"q": "Can we coordinate?"},
                "command_id": "cmd-peer-0",
            },
        )
        self.assertFalse(denied.ok)

        # Common ancestor (rocko) grants peer-a -> peer-b send_messages.
        grant = stack.fabric.grant_visibility(
            grant_id="grant-peer-a-to-b",
            subject_capsule_id="peer-b",
            grantee_kind="capsule",
            grantee_id="peer-a",
            scope_kind="capsule",
            scope_id="peer-b",
            permissions=("send_messages",),
            expires_at_ns=None,
            command_id="cmd-grant-peer-ab",
        )
        self.assertEqual(grant["grant_id"], "grant-peer-a-to-b")

        sent = registry.invoke(
            "orchestrators.manage",
            ApplicationServiceContext("req-peer-ok", peer_a_principal),
            {
                "action": "message",
                "message_id": "peer-msg-1",
                "sender_capsule_id": "peer-a",
                "recipient_capsule_id": "peer-b",
                "message_type": "question",
                "visibility": "summary",
                "payload": {"q": "Status update?"},
                "command_id": "cmd-peer-1",
            },
        )
        self.assertTrue(sent.ok, sent)
        outcomes = stack.wake.run_once(capsule_id="peer-b")
        self.assertEqual(outcomes["peer-b"]["status"], "completed")
        self.assertEqual(outcomes["peer-b"]["message_ids"], ["peer-msg-1"])

        # Revoking the peer grant immediately blocks further peer messages.
        stack.fabric.revoke_visibility(
            grant_id="grant-peer-a-to-b",
            command_id="cmd-revoke-peer-ab",
        )
        blocked_after = registry.invoke(
            "orchestrators.manage",
            ApplicationServiceContext("req-peer-revoked", peer_a_principal),
            {
                "action": "message",
                "message_id": "peer-msg-2",
                "sender_capsule_id": "peer-a",
                "recipient_capsule_id": "peer-b",
                "message_type": "question",
                "visibility": "summary",
                "payload": {"q": "Still allowed?"},
                "command_id": "cmd-peer-2",
            },
        )
        self.assertFalse(blocked_after.ok)


class Wave20CoalescingRecoveryAndP03Tests(unittest.TestCase):
    def test_coalesces_multiple_unread_messages_and_recovers_after_restart(self):
        stack = _Wave20Stack(self)
        stack.create_sub("sub-coalesce")

        # Enqueue 3 distinct messages while wake service is stopped (simulating offline/restart).
        for idx in range(3):
            stack.fabric.enqueue_message(
                message_id=f"batch-msg-{idx}",
                sender_capsule_id="rocko",
                recipient_capsule_id="sub-coalesce",
                message_type="assignment",
                visibility="summary",
                payload={"task": f"item-{idx}"},
                deadline_at_ns=None,
                command_id=f"cmd-batch-{idx}",
            )

        # Fresh MailboxWakeDelivery simulates a restarted process discovering persisted unread mail.
        restarted_wake = MailboxWakeDelivery(
            stack.fabric,
            operation_log=stack.log,
            min_wake_interval_seconds=0.0,
        )
        stack.fabric.mailbox_wake_delivery = restarted_wake
        outcomes = restarted_wake.run_once()
        self.assertIn("sub-coalesce", outcomes)
        self.assertEqual(outcomes["sub-coalesce"]["status"], "completed")
        self.assertEqual(outcomes["sub-coalesce"]["acknowledged_count"], 3)
        self.assertEqual(len(stack.executor.calls), 1)  # All 3 coalesced into ONE wake turn!

        # Every message is now acknowledged.
        box = stack.fabric.capsule("sub-coalesce")["mailbox"]
        self.assertTrue(all(m["state"] == "acknowledged" for m in box["messages"]))

    def test_p03_head_of_mailbox_deadlock_prevented_and_chat_unblocked(self):
        stack = _Wave20Stack(self, duplicate_window_seconds=0.0)
        stack.create_sub("sub-p03")

        # Fill mailbox right up to MAX_AGENT_MAILBOX_MESSAGES with agent messages and wake-consume them.
        for batch in range(8):
            for i in range(16):
                idx = batch * 16 + i
                stack.fabric.enqueue_message(
                    message_id=f"fill-{idx}",
                    sender_capsule_id="rocko",
                    recipient_capsule_id="sub-p03",
                    message_type="status",
                    visibility="summary",
                    payload={"seq": idx},
                    deadline_at_ns=None,
                    command_id=f"cmd-fill-{idx}",
                )
            res = stack.wake.run_once(capsule_id="sub-p03")
            self.assertEqual(res["sub-p03"]["status"], "completed")

        # Enqueuing message #129 succeeds cleanly (auto-reclaims terminal prefix instead of deadlocking!).
        extra = stack.fabric.enqueue_message(
            message_id="fill-129",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-p03",
            message_type="status",
            visibility="summary",
            payload={"seq": 129},
            deadline_at_ns=None,
            command_id="cmd-fill-129",
        )
        self.assertEqual(extra["message_id"], "fill-129")
        res = stack.wake.run_once(capsule_id="sub-p03")
        self.assertEqual(res["sub-p03"]["status"], "completed")

        # Human chat succeeds cleanly on the same capsule!
        chat_reply = stack.fabric.chat(
            capsule_id="sub-p03",
            request_id="human-chat-after-129",
            prompt="Confirm mailbox is healthy.",
        )
        self.assertEqual(chat_reply["status"], "completed")
        self.assertLess(
            len(stack.fabric.capsule("sub-p03")["mailbox"]["messages"]),
            MAX_AGENT_MAILBOX_MESSAGES,
        )

    def test_expired_unread_messages_transition_to_expired_without_waking_model(self):
        now_ns = time.time_ns()
        clock_value = [now_ns]
        stack = _Wave20Stack(self, clock_ns=lambda: clock_value[0])
        stack.create_sub("sub-exp")
        stack.fabric.enqueue_message(
            message_id="expiring-msg",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-exp",
            message_type="assignment",
            visibility="summary",
            payload={"note": "short deadline"},
            deadline_at_ns=now_ns + 5_000_000_000,
            command_id="cmd-expiring",
        )
        # Advance clock past deadline.
        clock_value[0] = now_ns + 10_000_000_000
        outcomes = stack.wake.run_once(capsule_id="sub-exp")
        self.assertEqual(outcomes["sub-exp"]["status"], "idle")
        self.assertEqual(outcomes["sub-exp"]["expired_count"], 1)
        self.assertEqual(len(stack.executor.calls), 0)
        box = stack.fabric.capsule("sub-exp")["mailbox"]
        self.assertEqual(box["messages"][0]["state"], "expired")


class Wave20RetryAndIdempotencyTests(unittest.TestCase):
    def test_enqueue_and_transition_retry_on_revision_conflict_and_replay_idempotently(self):
        stack = _Wave20Stack(self)
        stack.create_sub("sub-retry")

        real_enqueue = stack.fabric.agent_graph.enqueue_message
        attempts = [0]

        def flaky_enqueue(*args, **kwargs):
            attempts[0] += 1
            if attempts[0] == 1:
                raise DurableAgentGraphConflict(GRAPH_REVISION_MISMATCH)
            if attempts[0] == 2:
                raise DurableAgentGraphConflict("mailbox enqueue rejected: revision_mismatch")
            return real_enqueue(*args, **kwargs)

        with mock.patch.object(stack.fabric.agent_graph, "enqueue_message", side_effect=flaky_enqueue):
            first = stack.fabric.enqueue_message(
                message_id="retry-msg-1",
                sender_capsule_id="rocko",
                recipient_capsule_id="sub-retry",
                message_type="status",
                visibility="summary",
                payload={"attempt": "retry-test"},
                deadline_at_ns=None,
                command_id="cmd-retry-1",
            )
        self.assertEqual(attempts[0], 3)
        self.assertEqual(first["message_id"], "retry-msg-1")

        # Advance graph revision with an unrelated goal, then replay the exact same command_id.
        stack.fabric.create_goal(
            goal_id="unrelated-goal",
            owner_capsule_id="sub-retry",
            parent_goal_id=None,
            objective="Move graph revision",
            acceptance_check_ids=("check-rev",),
            deadline_at_ns=None,
            command_id="cmd-unrelated-goal",
        )
        replayed = stack.fabric.enqueue_message(
            message_id="retry-msg-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-retry",
            message_type="status",
            visibility="summary",
            payload={"attempt": "retry-test"},
            deadline_at_ns=None,
            command_id="cmd-retry-1",
        )
        self.assertEqual(replayed["message_id"], "retry-msg-1")

        # Mutated payload with same command_id still fails!
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.enqueue_message(
                message_id="retry-msg-1",
                sender_capsule_id="rocko",
                recipient_capsule_id="sub-retry",
                message_type="status",
                visibility="summary",
                payload={"attempt": "tampered"},
                deadline_at_ns=None,
                command_id="cmd-retry-1",
            )

        # Retryable & idempotent transition_message.
        real_transition = stack.fabric.agent_graph.transition_message
        t_attempts = [0]

        def flaky_transition(*args, **kwargs):
            t_attempts[0] += 1
            if t_attempts[0] == 1:
                raise DurableAgentGraphConflict(GRAPH_REVISION_MISMATCH)
            return real_transition(*args, **kwargs)

        with mock.patch.object(stack.fabric.agent_graph, "transition_message", side_effect=flaky_transition):
            delivered = stack.fabric.transition_message(
                owner_capsule_id="sub-retry",
                message_id="retry-msg-1",
                state="delivered",
                command_id="cmd-trans-1",
            )
        self.assertEqual(t_attempts[0], 2)
        self.assertEqual(delivered["state"], "delivered")
        replayed_trans = stack.fabric.transition_message(
            owner_capsule_id="sub-retry",
            message_id="retry-msg-1",
            state="delivered",
            command_id="cmd-trans-1",
        )
        self.assertEqual(replayed_trans["state"], "delivered")

    def test_exact_enqueue_replay_never_discloses_later_sender_reusing_message_id(self):
        stack = _Wave20Stack(self)
        stack.create_sub("sender-a")
        stack.create_sub("sender-c")
        stack.create_sub("target-b")
        for sender in ("sender-a", "sender-c"):
            stack.fabric.grant_visibility(
                grant_id=f"grant-{sender}-to-b",
                subject_capsule_id="target-b",
                grantee_kind="capsule",
                grantee_id=sender,
                scope_kind="capsule",
                scope_id="target-b",
                permissions=("send_messages",),
                expires_at_ns=None,
                command_id=f"cmd-grant-{sender}-b",
            )
        # Sender A sends message_id="shared-id" to B; B consumes and reclaims it.
        sent_a = stack.fabric.enqueue_message(
            message_id="shared-id",
            sender_capsule_id="sender-a",
            recipient_capsule_id="target-b",
            message_type="status",
            visibility="private",
            payload={"secret": "from-A"},
            deadline_at_ns=None,
            command_id="cmd-from-a",
        )
        self.assertEqual(sent_a["sequence"], 1)
        self.assertEqual(stack.wake.run_once(capsule_id="target-b")["target-b"]["status"], "completed")
        self.assertTrue(
            stack.fabric._reclaim_terminal_mailbox_prefix(
                owner_capsule_id="target-b", token_seed="reclaim-a"
            )
        )
        # Sender C now reuses message_id="shared-id" with its own private payload!
        sent_c = stack.fabric.enqueue_message(
            message_id="shared-id",
            sender_capsule_id="sender-c",
            recipient_capsule_id="target-b",
            message_type="status",
            visibility="private",
            payload={"secret": "PRIVATE-FROM-C"},
            deadline_at_ns=None,
            command_id="cmd-from-c",
        )
        self.assertEqual(sent_c["sequence"], 2)

        # Sender A replays its original command_id: MUST return A's original message (seq 1), NEVER C's!
        replayed_a = stack.fabric.enqueue_message(
            message_id="shared-id",
            sender_capsule_id="sender-a",
            recipient_capsule_id="target-b",
            message_type="status",
            visibility="private",
            payload={"secret": "from-A"},
            deadline_at_ns=None,
            command_id="cmd-from-a",
        )
        self.assertEqual(replayed_a["sender_agent_id"], "sender-a")
        self.assertEqual(replayed_a["payload"], {"secret": "from-A"})
        self.assertEqual(replayed_a["sequence"], 1)
        self.assertEqual(replayed_a["state"], "acknowledged")

        # Replaying a transition command with a different expected_message_sequence MUST fail!
        stack.fabric.transition_message(
            owner_capsule_id="target-b",
            message_id="shared-id",
            state="delivered",
            command_id="cmd-seq-bound-del",
            expected_message_sequence=2,
        )
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.transition_message(
                owner_capsule_id="target-b",
                message_id="shared-id",
                state="delivered",
                command_id="cmd-seq-bound-del",
                expected_message_sequence=99,
            )

        # And B's wake delivery still delivers and acknowledges C's replacement (seq 2) cleanly!
        wake_c = stack.wake.run_once(capsule_id="target-b")["target-b"]
        self.assertEqual(wake_c["status"], "completed")
        self.assertEqual(wake_c["acknowledged_count"], 1)
        box = stack.fabric.capsule("target-b")["mailbox"]
        self.assertEqual(box["messages"][0]["sequence"], 2)
        self.assertEqual(box["messages"][0]["state"], "acknowledged")


class Wave20HardeningAndSecurityTests(unittest.TestCase):
    def test_partial_ack_crash_recovery_never_reruns_already_completed_messages(self):
        stack = _Wave20Stack(self, duplicate_window_seconds=0.0)
        stack.create_sub("sub-partial")
        for mid in ("m-a", "m-b"):
            stack.fabric.enqueue_message(
                message_id=mid,
                sender_capsule_id="rocko",
                recipient_capsule_id="sub-partial",
                message_type="assignment",
                visibility="summary",
                payload={"item": mid},
                deadline_at_ns=None,
                command_id=f"cmd-{mid}",
            )
        # Simulate crash after m-a was acked but before m-b was acked.
        real_settle = stack.wake._settle_batch_members

        def partial_settle(owner, members, **kwargs):
            return real_settle(owner, members[:1], **kwargs)

        with mock.patch.object(stack.wake, "_settle_batch_members", side_effect=partial_settle):
            res = stack.wake.run_once(capsule_id="sub-partial")["sub-partial"]
            self.assertEqual(res["status"], "completed")
        self.assertEqual(len(stack.executor.calls), 1)

        # Now m-c arrives before recovery runs on a fresh MailboxWakeDelivery instance!
        stack.fabric.enqueue_message(
            message_id="m-c",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-partial",
            message_type="assignment",
            visibility="summary",
            payload={"item": "m-c"},
            deadline_at_ns=None,
            command_id="cmd-m-c",
        )
        restarted = MailboxWakeDelivery(
            stack.fabric,
            operation_log=stack.log,
            min_wake_interval_seconds=0.0,
            duplicate_window_seconds=0.0,
        )
        stack.fabric.mailbox_wake_delivery = restarted

        # Pass 1 reconciles completed batch [m-a, m-b] -> acks m-b with ZERO new model calls!
        rec = restarted.run_once(capsule_id="sub-partial")["sub-partial"]
        self.assertTrue(rec.get("recovered"))
        self.assertEqual(rec["acknowledged_count"], 1)
        self.assertEqual(len(stack.executor.calls), 1)

        # Pass 2 runs ONLY fresh message m-c!
        next_run = restarted.run_once(capsule_id="sub-partial")["sub-partial"]
        self.assertEqual(next_run["status"], "completed")
        self.assertEqual(next_run["message_ids"], ["m-c"])
        self.assertEqual(len(stack.executor.calls), 2)

    def test_16_large_messages_size_strictly_within_notice_bound_without_aborting(self):
        stack = _Wave20Stack(self, duplicate_window_seconds=0.0)
        stack.create_sub("sub-large")
        for i in range(16):
            stack.fabric.enqueue_message(
                message_id=f"large-{i}",
                sender_capsule_id="rocko",
                recipient_capsule_id="sub-large",
                message_type="assignment",
                visibility="summary",
                payload={"idx": i, "body": ("A" * 1950) + f"-{i}"},
                deadline_at_ns=None,
                command_id=f"cmd-large-{i}",
            )
        # Drain across bounded wake passes; every single message must complete and ack without aborting!
        total_acked = 0
        for _ in range(16):
            out = stack.wake.run_once(capsule_id="sub-large")
            if out["sub-large"]["status"] == "idle":
                break
            self.assertEqual(out["sub-large"]["status"], "completed")
            total_acked += out["sub-large"]["acknowledged_count"]
        self.assertEqual(total_acked, 16)

    def test_system_context_excludes_agent_payload_and_validator_rejects_tampered_notice(self):
        stack = _Wave20Stack(self)
        stack.create_sub("sub-sec")
        sentinel = "UNTRUSTED-AGENT-PAYLOAD-SENTINEL-991"
        stack.fabric.enqueue_message(
            message_id="sec-msg-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-sec",
            message_type="question",
            visibility="summary",
            payload={"text": sentinel},
            deadline_at_ns=None,
            command_id="cmd-sec-1",
        )
        res = stack.wake.run_once(capsule_id="sub-sec")["sub-sec"]
        self.assertEqual(res["status"], "completed")
        # Inspect recorded model request: system message MUST NOT contain sentinel; data message DOES!
        messages = stack.executor.calls[0]["messages"]
        system_texts = [
            m["content"] if isinstance(m, dict) else m.content
            for m in messages
            if (m["role"] if isinstance(m, dict) else m.role) == "system"
        ]
        non_system_texts = [
            m["content"] if isinstance(m, dict) else m.content
            for m in messages
            if (m["role"] if isinstance(m, dict) else m.role) != "system"
        ]
        self.assertFalse(any(sentinel in text for text in system_texts))
        self.assertTrue(any(sentinel in text for text in non_system_texts))

        # Tampered notice keeping real identifiers & anchor event MUST be rejected by validate_notice!
        stack.fabric.enqueue_message(
            message_id="sec-msg-2",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-sec",
            message_type="question",
            visibility="summary",
            payload={"text": "authentic"},
            deadline_at_ns=None,
            command_id="cmd-sec-2",
        )
        snap = stack.fabric.agent_graph.snapshot()
        box = next(m for m in snap.mailboxes if m.owner_agent_id == "sub-sec")
        msg2 = next(m for m in box.messages if m.message_id == "sec-msg-2")
        ev2 = stack.wake._find_enqueue_event("sub-sec", msg2.message_id, int(msg2.sequence))
        tampered_entry = {
            "message_id": msg2.message_id,
            "sequence": int(msg2.sequence),
            "sender_agent_id": msg2.sender_agent_id,
            "sender_kind": "agent",
            "message_type": msg2.message_type,
            "visibility": msg2.visibility,
            "created_at_ms": int(msg2.created_at_ms),
            "deadline_at_ms": None,
            "payload_sha256": hashlib.sha256(b'{"text":"forged"}').hexdigest(),
            "payload": {"text": "forged"},
            "payload_truncated": False,
            "artifact_refs": [],
        }
        tampered_wake = {
            "schema_version": 1,
            "wake_id": "wake-" + ("a" * 40),
            "owner_capsule_id": "sub-sec",
            "hop_count": 0,
            "max_hops": stack.wake.max_hops,
            "message_ids": [msg2.message_id],
            "messages": [tampered_entry],
        }
        forged_notice = MailboxWakeNotice(source_event=ev2, wake=tampered_wake)
        capsule = stack.fabric._chat_capsule("sub-sec")
        with self.assertRaises(ValueError):
            stack.wake.validate_notice(capsule.session, forged_notice)

    def test_durable_hop_depth_survives_restart_and_artifact_refs_prevent_false_dedupe(self):
        stack = _Wave20Stack(self, max_hops=2, duplicate_window_seconds=60.0)
        stack.create_sub("hop-a")
        stack.create_sub("hop-b")
        stack.fabric.grant_visibility(
            grant_id="grant-hop-ab",
            subject_capsule_id="hop-b",
            grantee_kind="capsule",
            grantee_id="hop-a",
            scope_kind="capsule",
            scope_id="hop-b",
            permissions=("send_messages",),
            expires_at_ns=None,
            command_id="cmd-grant-hop-ab",
        )
        # Simulate hop-a sending to hop-b while inside hop 1 wake turn.
        stack.fabric._set_active_wake_hop("hop-a", 1)
        try:
            stack.fabric.enqueue_message(
                message_id="hop-durable-1",
                sender_capsule_id="hop-a",
                recipient_capsule_id="hop-b",
                message_type="question",
                visibility="summary",
                payload={"step": 2},
                deadline_at_ns=None,
                command_id="cmd-hop-durable-1",
            )
        finally:
            stack.fabric._clear_active_wake_hop("hop-a")

        # Fresh MailboxWakeDelivery after restart MUST read durable hop_count=2 from canonical enqueue event!
        restarted = MailboxWakeDelivery(stack.fabric, operation_log=stack.log, max_hops=2, min_wake_interval_seconds=0.0)
        stack.fabric.mailbox_wake_delivery = restarted
        out = restarted.run_once(capsule_id="hop-b")["hop-b"]
        self.assertEqual(out["status"], "completed")
        turn = stack.fabric.transcript(capsule_id="hop-b")["turns"][0]
        self.assertEqual(turn["notification"]["hop_count"], 2)

        # Identical payload with DIFFERENT artifact_refs must NOT be deduplicated!
        snap = stack.fabric.agent_graph.snapshot()
        box = next(m for m in snap.mailboxes if m.owner_agent_id == "hop-a")
        art1 = ArtifactIdentity(1, "agent_rocko", "build-1", "inst-1", "sess-1", "op-1", "job-1", "artifact-1")
        art2 = ArtifactIdentity(1, "agent_rocko", "build-1", "inst-1", "sess-1", "op-1", "job-1", "artifact-2")
        r1 = stack.fabric.agent_graph.enqueue_message(
            expected_graph_revision=snap.revision,
            expected_mailbox_revision=box.revision,
            message_id="art-msg-1",
            sender_agent_id="rocko",
            recipient_agent_id="hop-a",
            message_type="artifact",
            visibility="summary",
            created_at_ns=time.time_ns(),
            deadline_at_ns=None,
            payload={"kind": "build"},
            artifact_refs=(art1.as_dict(),),
            command_id="cmd-art-1",
        )
        box2 = next(m for m in r1.snapshot.mailboxes if m.owner_agent_id == "hop-a")
        stack.fabric.agent_graph.enqueue_message(
            expected_graph_revision=r1.snapshot.revision,
            expected_mailbox_revision=box2.revision,
            message_id="art-msg-2",
            sender_agent_id="rocko",
            recipient_agent_id="hop-a",
            message_type="artifact",
            visibility="summary",
            created_at_ns=time.time_ns(),
            deadline_at_ns=None,
            payload={"kind": "build"},
            artifact_refs=(art2.as_dict(),),
            command_id="cmd-art-2",
        )
        art_out = restarted.run_once(capsule_id="hop-a")["hop-a"]
        self.assertEqual(art_out["status"], "completed")
        self.assertEqual(art_out["message_ids"], ["art-msg-1", "art-msg-2"])

    def test_pre_wave20_shared_creation_replay_succeeds_without_reciprocal_conflict(self):
        stack = _Wave20Stack(self)
        # Create a shared child WITHOUT reciprocal grant (simulating a pre-Wave-20 persisted command).
        first = stack.fabric.create_capsule(
            capsule_id="legacy-shared",
            parent_capsule_id="rocko",
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name="Legacy Shared",
            objective="Pre-Wave-20 shared child",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=False,
            max_descendant_depth=0,
            command_id="cmd-legacy-shared",
            _initial_grantees=(("capsule", "rocko"), ("user", "user")),
            _reciprocal_parent_messaging=False,
        )
        # Replaying the exact command_id with Wave 20's _reciprocal_parent_messaging=True must succeed cleanly!
        replayed = stack.fabric.create_capsule(
            capsule_id="legacy-shared",
            parent_capsule_id="rocko",
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name="Legacy Shared",
            objective="Pre-Wave-20 shared child",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=False,
            max_descendant_depth=0,
            command_id="cmd-legacy-shared",
            _initial_grantees=(("capsule", "rocko"), ("user", "user")),
            _reciprocal_parent_messaging=True,
        )
        self.assertEqual(replayed["capsule"]["capsule_id"], first["capsule"]["capsule_id"])

    def test_failed_wake_gets_durable_disposition_so_subsequent_mail_progresses(self):
        fail_first = [True]

        def maybe_fail(request):
            if fail_first[0]:
                fail_first[0] = False
                raise RuntimeError("transient provider crash")
            return "recovered on second message"

        stack = _Wave20Stack(self, on_execute=maybe_fail, failure_backoff_seconds=0.01, duplicate_window_seconds=0.0)
        stack.create_sub("sub-fail")
        stack.fabric.enqueue_message(
            message_id="fail-msg-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-fail",
            message_type="assignment",
            visibility="summary",
            payload={"step": 1},
            deadline_at_ns=None,
            command_id="cmd-fail-1",
        )
        failed = stack.wake.run_once(capsule_id="sub-fail")["sub-fail"]
        self.assertEqual(failed["status"], "failed")
        box = stack.fabric.capsule("sub-fail")["mailbox"]
        self.assertEqual(box["messages"][0]["state"], "rejected")

        # Subsequent fresh message progresses cleanly instead of being blocked forever by the failed wake!
        stack.fabric.enqueue_message(
            message_id="ok-msg-2",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-fail",
            message_type="assignment",
            visibility="summary",
            payload={"step": 2},
            deadline_at_ns=None,
            command_id="cmd-ok-2",
        )
        ok = stack.wake.run_once(capsule_id="sub-fail")["sub-fail"]
        self.assertEqual(ok["status"], "completed")
        self.assertEqual(ok["message_ids"], ["ok-msg-2"])


class Wave20LoopBounceAndLifecycleTests(unittest.TestCase):
    def test_hop_limit_stops_autonomous_ping_pong_loop(self):
        bounce_errors: list[Exception] = []
        bounce_count = [0]
        holder: dict[str, _Wave20Stack] = {}

        def on_execute(request):
            stack = holder["stack"]
            # Determine which capsule is executing from the wake notice content.
            text = "\n".join(
                m["content"] if isinstance(m, dict) else m.content
                for m in request.messages
                if isinstance(m["content"] if isinstance(m, dict) else m.content, str)
            )
            sender = "ping-a" if '"owner_capsule_id":"ping-a"' in text else "ping-b"
            recipient = "ping-b" if sender == "ping-a" else "ping-a"
            bounce_count[0] += 1
            try:
                stack.fabric.enqueue_message(
                    message_id=f"ping-{bounce_count[0]}",
                    sender_capsule_id=sender,
                    recipient_capsule_id=recipient,
                    message_type="question",
                    visibility="summary",
                    payload={"bounce": bounce_count[0]},
                    deadline_at_ns=None,
                    command_id=f"cmd-ping-{bounce_count[0]}",
                )
            except PermissionError as exc:
                bounce_errors.append(exc)
            return f"Bounce {bounce_count[0]}"

        stack = _Wave20Stack(self, on_execute=on_execute, max_hops=3, duplicate_window_seconds=0.0)
        holder["stack"] = stack
        stack.create_sub("ping-a")
        stack.create_sub("ping-b")
        # Grant mutual peer messaging.
        stack.fabric.grant_visibility(
            grant_id="grant-a-to-b",
            subject_capsule_id="ping-b",
            grantee_kind="capsule",
            grantee_id="ping-a",
            scope_kind="capsule",
            scope_id="ping-b",
            permissions=("send_messages",),
            expires_at_ns=None,
            command_id="cmd-grant-ab",
        )
        stack.fabric.grant_visibility(
            grant_id="grant-b-to-a",
            subject_capsule_id="ping-a",
            grantee_kind="capsule",
            grantee_id="ping-b",
            scope_kind="capsule",
            scope_id="ping-a",
            permissions=("send_messages",),
            expires_at_ns=None,
            command_id="cmd-grant-ba",
        )
        # Seed initial message (hop 0) to ping-a.
        stack.fabric.enqueue_message(
            message_id="seed-0",
            sender_capsule_id="rocko",
            recipient_capsule_id="ping-a",
            message_type="assignment",
            visibility="summary",
            payload={"start": True},
            deadline_at_ns=None,
            command_id="cmd-seed-0",
        )
        # Step through wake passes until idle; loop must terminate at max_hops=3!
        for _ in range(10):
            outcomes = stack.wake.run_once()
            if not outcomes:
                break
        self.assertEqual(len(bounce_errors), 1)
        self.assertIn("hop limit", str(bounce_errors[0]).lower())
        self.assertEqual(bounce_count[0], 4)  # hops 0->1, 1->2, 2->3, then hop 3->4 blocked!
        self.assertEqual(stack.wake.run_once(), {})

    def test_duplicate_suppression_and_rate_limit(self):
        mono = [100.0]
        now_ns = [time.time_ns()]
        stack = _Wave20Stack(
            self,
            monotonic=lambda: mono[0],
            clock_ns=lambda: now_ns[0],
            min_wake_interval_seconds=10.0,
            max_wakes_per_window=2,
            wake_window_seconds=3600.0,
            duplicate_window_seconds=60.0,
        )
        stack.create_sub("sub-guard")

        # Two identical messages in the same batch: first executes, second is deduped in-batch!
        stack.fabric.enqueue_message(
            message_id="dup-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-guard",
            message_type="status",
            visibility="summary",
            payload={"same": "payload"},
            deadline_at_ns=None,
            command_id="cmd-dup-1",
        )
        stack.fabric.enqueue_message(
            message_id="dup-1b",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-guard",
            message_type="status",
            visibility="summary",
            payload={"same": "payload"},
            deadline_at_ns=None,
            command_id="cmd-dup-1b",
        )
        first_res = stack.wake.run_once(capsule_id="sub-guard")["sub-guard"]
        self.assertEqual(first_res["status"], "completed")
        self.assertEqual(first_res["message_ids"], ["dup-1"])
        self.assertEqual(len(stack.executor.calls), 1)
        self.assertEqual(stack.wake.snapshot().duplicates_suppressed, 1)

        # Identical payload within 60s is suppressed and auto-acknowledged (no second model call!).
        mono[0] += 15.0
        now_ns[0] += 15_000_000_000
        stack.fabric.enqueue_message(
            message_id="dup-2",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-guard",
            message_type="status",
            visibility="summary",
            payload={"same": "payload"},
            deadline_at_ns=None,
            command_id="cmd-dup-2",
        )
        res = stack.wake.run_once(capsule_id="sub-guard")["sub-guard"]
        self.assertEqual(res["status"], "idle")
        self.assertEqual(res["duplicate_count"], 1)
        self.assertEqual(len(stack.executor.calls), 1)

        # Second distinct wake succeeds, then third within window hits rate limit.
        stack.fabric.enqueue_message(
            message_id="rl-2",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-guard",
            message_type="status",
            visibility="summary",
            payload={"distinct": 2},
            deadline_at_ns=None,
            command_id="cmd-rl-2",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-guard")["sub-guard"]["status"], "completed")
        mono[0] += 20.0
        now_ns[0] += 20_000_000_000
        stack.fabric.enqueue_message(
            message_id="rl-3",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-guard",
            message_type="status",
            visibility="summary",
            payload={"distinct": 3},
            deadline_at_ns=None,
            command_id="cmd-rl-3",
        )
        limited = stack.wake.run_once(capsule_id="sub-guard")["sub-guard"]
        self.assertEqual(limited["status"], "rate_limited")
        self.assertEqual(stack.wake.snapshot().rate_limited_count, 1)

        # Durable rate history survives MailboxWakeDelivery restart!
        restarted = MailboxWakeDelivery(
            stack.fabric,
            operation_log=stack.log,
            monotonic=lambda: mono[0],
            clock_ns=lambda: now_ns[0],
            min_wake_interval_seconds=10.0,
            max_wakes_per_window=2,
            wake_window_seconds=3600.0,
        )
        stack.fabric.mailbox_wake_delivery = restarted
        limited_after_restart = restarted.run_once(capsule_id="sub-guard")["sub-guard"]
        self.assertEqual(limited_after_restart["status"], "rate_limited")

    def test_busy_deferral_and_retirement_fencing_and_async_shutdown(self):
        stack = _Wave20Stack(self, scan_interval_seconds=0.05, busy_retry_seconds=0.05, max_parallel=2)
        stack.create_sub("sub-busy")
        stack.create_sub("sub-retire")

        # Busy deferral leaves message unacknowledged so retry succeeds once free.
        stack.fabric.enqueue_message(
            message_id="busy-msg",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-busy",
            message_type="assignment",
            visibility="summary",
            payload={"work": "wait-turn"},
            deadline_at_ns=None,
            command_id="cmd-busy-msg",
        )
        with mock.patch.object(
            stack.fabric, "notify", side_effect=HarnessNotificationDeferred("session_busy")
        ):
            deferred = stack.wake.run_once(capsule_id="sub-busy")["sub-busy"]
        self.assertEqual(deferred["status"], "deferred")
        self.assertEqual(stack.fabric.capsule("sub-busy")["mailbox"]["messages"][0]["state"], "delivered")

        # Retiring capsule is skipped cleanly by wake admission.
        stack.fabric.enqueue_message(
            message_id="retire-msg",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-retire",
            message_type="assignment",
            visibility="summary",
            payload={"work": "skip-me"},
            deadline_at_ns=None,
            command_id="cmd-retire-msg",
        )
        with stack.fabric._active_chat_lock:
            stack.fabric._retiring_capsules.add("sub-retire")
        try:
            skipped = stack.wake.deliver_capsule("sub-retire")
            self.assertEqual(skipped["status"], "skipped")
        finally:
            with stack.fabric._active_chat_lock:
                stack.fabric._retiring_capsules.discard("sub-retire")

        # Background start/hold/serving delivers asynchronously and shuts down cleanly.
        stack.wake.hold(fallback_seconds=30.0)
        stack.wake.start()
        self.assertEqual(stack.wake.snapshot().state, "running")
        stack.wake.serving()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if (
                stack.fabric.capsule("sub-busy")["mailbox"]["messages"][0]["state"] == "acknowledged"
                and stack.fabric.capsule("sub-retire")["mailbox"]["messages"][0]["state"] == "acknowledged"
            ):
                break
            time.sleep(0.05)
        self.assertEqual(stack.fabric.capsule("sub-busy")["mailbox"]["messages"][0]["state"], "acknowledged")
        self.assertEqual(stack.fabric.capsule("sub-retire")["mailbox"]["messages"][0]["state"], "acknowledged")

        participant = MailboxWakeShutdownParticipant(stack.wake)
        participant.shutdown(timeout_seconds=3.0)
        snap = stack.wake.snapshot()
        self.assertEqual(snap.state, "stopped")
        self.assertFalse(snap.thread_alive)
        self.assertEqual(snap.active_capsules, ())

    def test_interrupted_h2_finalization_after_chat_complete_recovers_and_unblocks_next_mail(self):
        stack = _Wave20Stack(
            self,
            min_wake_interval_seconds=0.0,
            busy_retry_seconds=0.01,
            failure_backoff_seconds=0.01,
        )
        stack.create_sub("sub-recover")
        stack.fabric.enqueue_message(
            message_id="recover-m1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-recover",
            message_type="assignment",
            visibility="summary",
            payload={"work": "first-task"},
            deadline_at_ns=None,
            command_id="cmd-recover-m1",
        )
        real_finish = stack.fabric._finish_chat_resource_operation
        interrupted = {"done": False, "op_id": None, "lease_id": None}

        def crash_mid_finalization(authority, *, workload_id, lease_id, fencing_token, succeeded, failure_reason=None):
            if not interrupted["done"]:
                interrupted["done"] = True
                interrupted["op_id"] = authority.operation_id
                interrupted["lease_id"] = lease_id
                # Simulate a crash after partial transition ("verifying") before "completed" / H2 lease release.
                snap = authority.snapshot()
                workload = next(item for item in snap.workloads if item.workload_id == workload_id)
                authority.transition_workload(
                    workload_id,
                    "verifying",
                    expected_operation_revision=snap.revision,
                    expected_workload_attempt=workload.attempt,
                    observed_at_ns=max(time.time_ns(), snap.updated_at_ns + 1),
                    command_id=f"chat-tools-verifying-{workload_id}",
                )
                raise RuntimeError("simulated process crash before H2 finalization completed")
            return real_finish(
                authority,
                workload_id=workload_id,
                lease_id=lease_id,
                fencing_token=fencing_token,
                succeeded=succeeded,
                failure_reason=failure_reason,
            )

        with mock.patch.object(stack.fabric, "_finish_chat_resource_operation", side_effect=crash_mid_finalization):
            first = stack.wake.run_once(capsule_id="sub-recover")["sub-recover"]
        self.assertEqual(first["status"], "failed")
        self.assertTrue(interrupted["done"])
        calls_after_first = len(stack.executor.calls)
        self.assertEqual(calls_after_first, 1)
        # Confirm pre-recovery state: op still active in verifying, H2 lease still active, mail still delivered.
        pre_snap = stack.fabric._operation_authority(interrupted["op_id"]).snapshot()
        self.assertEqual(pre_snap.status, "active")
        self.assertEqual(pre_snap.workloads[0].state, "verifying")
        self.assertEqual(stack.broker.lease_view(interrupted["lease_id"]).status, "active")
        self.assertEqual(stack.fabric.capsule("sub-recover")["mailbox"]["messages"][0]["state"], "delivered")

        # Enqueue a second message while the first wake's finalization was interrupted.
        stack.fabric.enqueue_message(
            message_id="recover-m2",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-recover",
            message_type="assignment",
            visibility="summary",
            payload={"work": "second-task"},
            deadline_at_ns=None,
            command_id="cmd-recover-m2",
        )
        # Pass 1: recovers the interrupted H2 finalization and acknowledges m1 with zero replayed model calls.
        time.sleep(0.02)
        pass1 = stack.wake.run_once(capsule_id="sub-recover")["sub-recover"]
        self.assertEqual(pass1["status"], "completed")
        self.assertTrue(pass1.get("recovered"))
        self.assertEqual(pass1["acknowledged_count"], 1)
        self.assertEqual(len(stack.executor.calls), calls_after_first)
        post_snap = stack.fabric._operation_authority(interrupted["op_id"]).snapshot()
        self.assertEqual(post_snap.status, "completed")
        self.assertEqual(post_snap.workloads[0].state, "completed")
        self.assertEqual(stack.broker.lease_view(interrupted["lease_id"]).status, "released")

        # Pass 2: delivers and acknowledges m2 normally.
        pass2 = stack.wake.run_once(capsule_id="sub-recover")["sub-recover"]
        self.assertEqual(pass2["status"], "completed")
        self.assertEqual(len(stack.executor.calls), calls_after_first + 1)
        states = {m["message_id"]: m["state"] for m in stack.fabric.capsule("sub-recover")["mailbox"]["messages"]}
        self.assertEqual(states["recover-m1"], "acknowledged")
        self.assertEqual(states["recover-m2"], "acknowledged")


if __name__ == "__main__":
    unittest.main()
