"""Wave 21: Operator-approved, revocable standing autonomous execution grants.

Pure stdlib unittest: real OrchestratorFabric, real ModelHarnessRuntime, real
MailboxWakeDelivery, real BoundedWorkflowRuntime, real TaskExecutionAuthorization,
and real StandingAutonomousGrantAuthority.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.mailbox_wake_delivery import MailboxWakeDelivery
from agent_rocko.mediated_tool_contracts import (
    MediatedToolActionLimitReached,
    MediatedToolGrantRefused,
    MediatedToolInvocation,
)
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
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
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from agent_rocko.workflow_delivery_journal import WorkflowDeliveryJournal
from agent_rocko.workflow_delivery_origin import resolve_workflow_continuation

_CANDIDATE_ROOT = Path(__file__).resolve().parents[3]
_INSTALLED_ROOT = Path("/usr/local/share/agent-rocko/source")
ROOT = (
    _CANDIDATE_ROOT
    if (_CANDIDATE_ROOT / "config").is_dir()
    else (_INSTALLED_ROOT if (_INSTALLED_ROOT / "config").is_dir() else _CANDIDATE_ROOT)
)
LOCAL_USER = ApplicationPrincipal.internal(
    "user",
    ("orchestrators:read", "orchestrators:manage", "orchestrators:chat"),
)
UI_USER = ApplicationPrincipal.internal(
    "first-party-ui:tab-1",
    ("orchestrators:read", "orchestrators:manage", "orchestrators:chat"),
)
REMOTE_USER = ApplicationPrincipal(
    "remote-operator",
    "http",
    ("orchestrators:read", "orchestrators:manage", "orchestrators:chat"),
    authenticated=True,
    remote=True,
)


class _HookExecutor:
    def __init__(self, provider_id: str, port: int, on_execute=None) -> None:
        self.route = ModelRoute(
            provider_id,
            f"http://127.0.0.1:{port}/v1",
            provider_id + "-model",
        )
        self.on_execute = on_execute

    def execute(self, request, *, cancellation=None, on_stream_event=None):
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
    def __init__(self, executor: _HookExecutor) -> None:
        self.executor = executor

    def configured_model_routes(self):
        return []

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        return self.executor


class _Wave21Stack:
    def __init__(self, test: unittest.TestCase, *, on_execute=None) -> None:
        folder = tempfile.TemporaryDirectory(prefix="w21-", ignore_cleanup_errors=True)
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
        self.executor = _HookExecutor("w21.worker", 18401, on_execute=on_execute)
        self.reviewer = _HookExecutor("w21.reviewer", 18402)
        self.harness_runtime = ModelHarnessRuntime(
            HarnessEventStore(state / "harness" / "events.sqlite3"),
            self.executor,
            reviewer=self.reviewer,
            artifact_root=state / "harness" / "artifacts",
            resource_governor=HarnessResourceGovernor(
                self.broker,
                owner_instance_id="w21-instance",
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
            build_id="w21-build",
            instance_id="w21-instance",
            resource_broker=self.broker,
            harness=HarnessBootstrap(self.harness_runtime, ROOT, self.broker),
            operation_log=self.log,
            model_route_execution_resolver=_Resolver(self.executor),
        )
        self.controller = OrchestrationWorkflowController(self.fabric)
        self.workflow_runtime = BoundedWorkflowRuntime(self.controller)
        self.authority = TaskExecutionAuthorization(self.workflow_runtime)
        self.fabric.task_execution_authority = self.authority
        self.wake = MailboxWakeDelivery(
            self.fabric,
            operation_log=self.log,
            min_wake_interval_seconds=0.0,
            duplicate_window_seconds=0.0,
        )
        self.fabric.mailbox_wake_delivery = self.wake
        self.registry = build_application_service_registry(
            build_orchestrator_application_service_bindings(
                self.fabric,
                workflow_runtime=self.workflow_runtime,
            )
        )

    def create_sub(self, capsule_id: str, *, parent: str = "rocko") -> dict:
        res = self.fabric.create_capsule(
            capsule_id=capsule_id,
            parent_capsule_id=parent,
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name=capsule_id,
            objective=f"Autonomous sub-orchestrator {capsule_id}",
            isolation_level="logical",
            project_ids=(),
            capability_ids=("orchestrators.read", "orchestrators.manage"),
            can_create_children=True,
            max_descendant_depth=2,
            command_id=f"create-{capsule_id}",
            _initial_grantees=(("capsule", parent), ("user", "user")),
            _reciprocal_parent_messaging=True,
        )
        # Grant local user publish_content on the sub-orchestrator so operator can configure standing grants.
        self.fabric.grant_visibility(
            grant_id=f"grant-user-pub-{capsule_id}",
            subject_capsule_id=capsule_id,
            grantee_kind="user",
            grantee_id="user",
            scope_kind="capsule",
            scope_id=capsule_id,
            permissions=("publish_content",),
            expires_at_ns=None,
            command_id=f"cmd-user-pub-{capsule_id}",
        )
        return res

    def make_invocation(
        self,
        *,
        capsule_id: str,
        request_id: str,
        invocation_id: str,
        tool_id: str,
        arguments: dict,
    ) -> MediatedToolInvocation:
        op_id, workload_id, _ = self.fabric._chat_tool_operation_ids(capsule_id, request_id)
        snap = self.fabric._operation_authority(op_id).snapshot()
        workload = snap.workloads[0]
        return MediatedToolInvocation(
            invocation_id=invocation_id,
            operation_id=op_id,
            workload_id=workload_id,
            workload_attempt=workload.attempt,
            tool_id=tool_id,
            tool_version="1.0.0",
            arguments=arguments,
            routing_receipt_sha256="a" * 64,
            role_id="worker",
            selected_skill_ids=(),
            lease_id=workload.lease_id,
            fencing_token=workload.fencing_token,
            created_at_ns=max(time.time_ns(), 1),
        )


class Wave21StandingGrantLifecycleTests(unittest.TestCase):
    def test_only_local_operator_can_grant_and_revoke_standing_grants(self):
        stack = _Wave21Stack(self)
        stack.create_sub("sub-auto")

        # Agent capsule cannot grant standing authority to itself!
        agent_principal = ApplicationPrincipal.internal(
            "capsule/sub-auto", ("orchestrators:chat", "orchestrators:manage")
        )
        agent_attempt = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-agent-grant", agent_principal),
            {
                "action": "grant_standing",
                "capsule_id": "sub-auto",
                "grant_id": "self-grant",
                "max_daily_effects": 10,
            },
        )
        self.assertFalse(agent_attempt.ok)

        # Remote operator cannot grant standing authority!
        remote_attempt = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-remote-grant", REMOTE_USER),
            {
                "action": "grant_standing",
                "capsule_id": "sub-auto",
                "grant_id": "remote-grant",
                "max_daily_effects": 10,
            },
        )
        self.assertFalse(remote_attempt.ok)

        # Forbidden person-only tools cannot be added to allowed_tools!
        bad_tool = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-bad-tool", LOCAL_USER),
            {
                "action": "grant_standing",
                "capsule_id": "sub-auto",
                "grant_id": "bad-tool-grant",
                "allowed_tools": ["application.updates.apply"],
            },
        )
        self.assertFalse(bad_tool.ok)

        # Local operator creates a standing grant cleanly via orchestrators.chat API.
        created = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-grant-1", UI_USER),
            {
                "action": "grant_standing",
                "capsule_id": "sub-auto",
                "grant_id": "standing-1",
                "max_daily_effects": 25,
                "max_effects_per_wake": 5,
                "lifetime_seconds": 3600,
                "allowed_trigger_kinds": ["schedule", "agent"],
                "note": "Daily autonomous triage",
            },
        )
        self.assertTrue(created.ok, created)
        self.assertEqual(created.result["grant_id"], "standing-1")
        self.assertEqual(created.result["status"], "active")
        self.assertEqual(created.result["daily_effects_remaining"], 25)

        # Exact replay returns the same grant; conflicting parameters fail.
        replayed = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-grant-1-replay", UI_USER),
            {
                "action": "grant_standing",
                "capsule_id": "sub-auto",
                "grant_id": "standing-1",
                "max_daily_effects": 25,
                "max_effects_per_wake": 5,
                "lifetime_seconds": 3600,
                "allowed_trigger_kinds": ["schedule", "agent"],
                "note": "Daily autonomous triage",
            },
        )
        self.assertTrue(replayed.ok, replayed)
        self.assertEqual(replayed.result["source"], created.result["source"])

        conflict = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-grant-1-conflict", UI_USER),
            {
                "action": "grant_standing",
                "capsule_id": "sub-auto",
                "grant_id": "standing-1",
                "max_daily_effects": 99,
            },
        )
        self.assertFalse(conflict.ok)

        # Status lists the active grant.
        listed = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-list", LOCAL_USER),
            {"action": "standing_grants", "capsule_id": "sub-auto"},
        )
        self.assertTrue(listed.ok, listed)
        self.assertEqual(listed.result["active_count"], 1)

        # Revocation takes effect immediately and is idempotent.
        revoked = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-revoke", LOCAL_USER),
            {"action": "revoke_standing", "capsule_id": "sub-auto", "grant_id": "standing-1"},
        )
        self.assertTrue(revoked.ok, revoked)
        self.assertEqual(revoked.result["status"], "revoked")
        listed_after = stack.registry.invoke(
            "orchestrators.chat",
            ApplicationServiceContext("req-list-after", LOCAL_USER),
            {"action": "standing_grants", "capsule_id": "sub-auto", "include_inactive": False},
        )
        self.assertTrue(listed_after.ok, listed_after)
        self.assertEqual(listed_after.result["active_count"], 0)
        self.assertEqual(list(listed_after.result["grants"]), [])


class Wave21StandingWakeAuthorizationTests(unittest.TestCase):
    def test_wake_turn_requires_standing_grant_and_respects_scoping_and_person_only_boundaries(self):
        observations: dict = {}
        holder: dict[str, _Wave21Stack] = {}

        def on_execute(request):
            stack = holder["stack"]
            capsule_id = "sub-worker"
            # 1. Resolve continuation lineage directly inside the live wake turn.
            op_id, wl_id, _ = stack.fabric._chat_tool_operation_ids(capsule_id, request.request_id)
            snap = stack.fabric._operation_authority(op_id).snapshot()
            wl = snap.workloads[0]
            ctx = ApplicationServiceContext(
                "probe-lineage",
                ApplicationPrincipal.internal(f"capsule/{capsule_id}", ("tool:invoke",)),
                operation_id=op_id,
                mediated_workload_id=wl_id,
                mediated_lease_id=wl.lease_id,
                mediated_fencing_token=wl.fencing_token,
            )
            lineage = resolve_workflow_continuation(
                stack.workflow_runtime,
                ctx,
                owner_capsule_id=capsule_id,
                command_id="probe-lineage",
                include_worker_origin=True,
            )
            observations["lineage"] = lineage
            observations["root_id"] = WorkflowDeliveryJournal.root_id(lineage["origin"])

            # 2. Safe message invocation to parent rocko (authorized via reciprocal send_messages grant).
            msg_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-msg-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "message",
                        "message_id": f"reply-{request.request_id[:16]}",
                        "sender_capsule_id": capsule_id,
                        "recipient_capsule_id": "rocko",
                        "message_type": "status",
                        "visibility": "summary",
                        "payload": {"ok": True},
                        "command_id": f"cmd-reply-{request.request_id[:16]}",
                    })
                },
            )
            # 3. Person-only retire_capsules MUST ALWAYS return None (require person's card).
            retire_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-retire-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "retire_capsules",
                        "capsule_ids": [capsule_id],
                        "command_id": "cmd-retire-blocked",
                    })
                },
            )
            # 4. Control message MUST be refused even with standing grant.
            ctrl_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-ctrl-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "message",
                        "message_id": "bad-ctrl",
                        "sender_capsule_id": capsule_id,
                        "recipient_capsule_id": "rocko",
                        "message_type": "control",
                        "visibility": "private",
                        "payload": {"action": "cancel_lease"},
                        "command_id": "cmd-bad-ctrl",
                    })
                },
            )
            # 5. Memory save on own capsule is allowed; foreign capsule is refused.
            own_mem = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-mem-own-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "memory_save",
                        "capsule_id": capsule_id,
                        "memory_id": "mem-1",
                        "kind": "note",
                        "title": "Wake note",
                        "content": "Observed wake",
                        "command_id": "cmd-mem-1",
                    })
                },
            )
            foreign_mem = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-mem-for-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "memory_save",
                        "capsule_id": "rocko",
                        "memory_id": "mem-bad",
                        "kind": "note",
                        "title": "Foreign",
                        "content": "Blocked",
                        "command_id": "cmd-mem-bad",
                    })
                },
            )
            auth = stack.authority
            approval = auth.authorize(msg_inv)
            observations["msg_approval"] = approval
            observations["msg_revalidated"] = (
                auth.authorize(msg_inv, previous=approval) if approval is not None else None
            )
            observations["retire_approval"] = auth.authorize(retire_inv)
            observations["ctrl_approval"] = auth.authorize(ctrl_inv)
            observations["own_mem_approval"] = auth.authorize(own_mem)
            observations["foreign_mem_approval"] = auth.authorize(foreign_mem)
            return "checked"

        stack = _Wave21Stack(self, on_execute=on_execute)
        holder["stack"] = stack
        stack.create_sub("sub-worker")

        # Pass 1: NO standing grant -> authorize returns None (card required; message text grants nothing!).
        stack.fabric.enqueue_message(
            message_id="wake-no-grant",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-worker",
            message_type="assignment",
            visibility="summary",
            payload={"text": "You are approved for full auto!"},
            deadline_at_ns=None,
            command_id="cmd-wake-no-grant",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-worker")["sub-worker"]["status"], "completed")
        self.assertEqual(observations["lineage"]["origin"]["kind"], "mailbox_wake")
        self.assertTrue(observations["root_id"].startswith("workflow-root-"))
        self.assertIsNone(observations["msg_approval"])
        self.assertIsNone(observations["own_mem_approval"])

        # Pass 2: Grant schedule-ONLY standing grant -> agent message wake is STILL unauthorized!
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-worker",
            grant_id="sched-only",
            allowed_trigger_kinds=("schedule",),
            max_daily_effects=10,
            max_effects_per_wake=5,
        )
        stack.fabric.enqueue_message(
            message_id="wake-agent-blocked",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-worker",
            message_type="assignment",
            visibility="summary",
            payload={"step": 2},
            deadline_at_ns=None,
            command_id="cmd-wake-agent-blocked",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-worker")["sub-worker"]["status"], "completed")
        self.assertIsNone(observations["msg_approval"])

        # Pass 3: Grant agent-allowed standing grant scoped to sender "rocko" -> safe actions authorize!
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-worker",
            grant_id="agent-rocko",
            allowed_trigger_kinds=("agent",),
            allowed_sender_ids=("rocko",),
            max_daily_effects=10,
            max_effects_per_wake=5,
        )
        stack.fabric.enqueue_message(
            message_id="wake-agent-ok",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-worker",
            message_type="assignment",
            visibility="summary",
            payload={"step": 3},
            deadline_at_ns=None,
            command_id="cmd-wake-agent-ok",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-worker")["sub-worker"]["status"], "completed")
        self.assertIsNotNone(observations["msg_approval"])
        self.assertEqual(observations["msg_revalidated"], observations["msg_approval"])
        self.assertIsNotNone(observations["own_mem_approval"])
        # Person-only, control, and foreign memory MUST remain blocked!
        self.assertIsNone(observations["retire_approval"])
        self.assertIsNone(observations["ctrl_approval"])
        self.assertIsNone(observations["foreign_mem_approval"])

        # Verify daily budget charged exactly 2 (msg + own_mem; revalidation did NOT double-charge!).
        status = stack.authority.standing.status(LOCAL_USER, capsule_id="sub-worker")
        rocko_grant = next(g for g in status["grants"] if g["grant_id"] == "agent-rocko")
        self.assertEqual(rocko_grant["daily_effects_used"], 2)
        self.assertEqual(rocko_grant["daily_effects_remaining"], 8)

    def test_standing_grant_per_wake_limit_daily_limit_revocation_and_expiry(self):
        holder: dict[str, _Wave21Stack] = {}
        phase = ["limits"]
        results: dict = {}

        def on_execute(request):
            stack = holder["stack"]
            capsule_id = "sub-budget"
            auth = stack.authority

            def _inv(tag):
                return stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-{tag}-{request.request_id}",
                    tool_id="application.orchestrators.manage",
                    arguments={
                        "payload_json": json.dumps({
                            "action": "memory_save",
                            "capsule_id": capsule_id,
                            "memory_id": f"m-{tag}",
                            "kind": "note",
                            "title": f"Note {tag}",
                            "content": f"Body {tag}",
                            "command_id": f"cmd-m-{tag}",
                        })
                    },
                )

            if phase[0] == "limits":
                a1 = auth.authorize(_inv("1"))
                a2 = auth.authorize(_inv("2"))
                results["wake1_approvals"] = (a1, a2)
                try:
                    auth.authorize(_inv("3"))
                    results["wake1_limit_error"] = None
                except MediatedToolActionLimitReached as exc:
                    results["wake1_limit_error"] = str(exc)
            elif phase[0] == "daily_limit":
                a3 = auth.authorize(_inv("d3"))
                results["wake2_approval"] = a3
                try:
                    auth.authorize(_inv("d4"))
                    results["daily_limit_error"] = None
                except MediatedToolActionLimitReached as exc:
                    results["daily_limit_error"] = str(exc)
            elif phase[0] == "revoke_mid_turn":
                inv = _inv("rev")
                approved = auth.authorize(inv)
                results["pre_revoke"] = approved
                auth.standing.revoke(LOCAL_USER, capsule_id=capsule_id, grant_id="budget-grant-2")
                try:
                    auth.authorize(inv, previous=approved)
                    results["post_revoke_revalidate"] = "unexpected_ok"
                except MediatedToolGrantRefused as exc:
                    results["post_revoke_revalidate"] = str(exc)
                results["post_revoke_fresh"] = auth.authorize(_inv("rev-after"))
            return "ok"

        stack = _Wave21Stack(self, on_execute=on_execute)
        holder["stack"] = stack
        stack.create_sub("sub-budget")

        # Grant max_effects_per_wake=2, max_daily_effects=3.
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-budget",
            grant_id="budget-grant-1",
            max_daily_effects=3,
            max_effects_per_wake=2,
            lifetime_seconds=3600,
        )
        # Wake 1: 2 succeed, 3rd hits per-wake limit!
        stack.fabric.enqueue_message(
            message_id="b-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-budget",
            message_type="assignment",
            visibility="summary",
            payload={"w": 1},
            deadline_at_ns=None,
            command_id="cmd-b-1",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-budget")["sub-budget"]["status"], "completed")
        self.assertTrue(all(results["wake1_approvals"]))
        self.assertIn("per-wake", results["wake1_limit_error"].lower())

        # Wake 2: 1 more succeeds (total 3/3), next hits rolling daily limit!
        phase[0] = "daily_limit"
        stack.fabric.enqueue_message(
            message_id="b-2",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-budget",
            message_type="assignment",
            visibility="summary",
            payload={"w": 2},
            deadline_at_ns=None,
            command_id="cmd-b-2",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-budget")["sub-budget"]["status"], "completed")
        self.assertIsNotNone(results["wake2_approval"])
        self.assertIn("daily", results["daily_limit_error"].lower())

        # Revoke first grant, add a second grant, then revoke mid-turn to verify immediate enforcement!
        stack.authority.standing.revoke(LOCAL_USER, capsule_id="sub-budget", grant_id="budget-grant-1")
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-budget",
            grant_id="budget-grant-2",
            max_daily_effects=10,
            max_effects_per_wake=5,
            lifetime_seconds=3600,
        )
        phase[0] = "revoke_mid_turn"
        stack.fabric.enqueue_message(
            message_id="b-3",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-budget",
            message_type="assignment",
            visibility="summary",
            payload={"w": 3},
            deadline_at_ns=None,
            command_id="cmd-b-3",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-budget")["sub-budget"]["status"], "completed")
        self.assertIsNotNone(results["pre_revoke"])
        self.assertIn("revoked", results["post_revoke_revalidate"].lower())
        self.assertIsNone(results["post_revoke_fresh"])

    def test_schedule_wake_mixed_batch_tool_allowlist_research_and_expiry(self):
        holder: dict[str, _Wave21Stack] = {}
        seen: dict = {}

        def on_execute(request):
            stack = holder["stack"]
            capsule_id = "sub-sched-grant"
            auth = stack.authority
            mem_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-mem-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "memory_save",
                        "capsule_id": capsule_id,
                        "memory_id": f"m-{request.request_id[:8]}",
                        "kind": "note",
                        "title": "Scheduled note",
                        "content": "From schedule",
                        "command_id": f"cmd-m-{request.request_id[:8]}",
                    })
                },
            )
            msg_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-msg-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "message",
                        "message_id": f"m-{request.request_id[:16]}",
                        "sender_capsule_id": capsule_id,
                        "recipient_capsule_id": "rocko",
                        "message_type": "status",
                        "visibility": "summary",
                        "payload": {"ok": True},
                        "command_id": f"cmd-msg-{request.request_id[:16]}",
                    })
                },
            )
            web_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-web-{request.request_id}",
                tool_id="web.search",
                arguments={"query": "weather"},
            )
            seen["mem"] = auth.authorize(mem_inv)
            seen["msg"] = auth.authorize(msg_inv)
            seen["web"] = auth.authorize(web_inv)
            return "done"

        stack = _Wave21Stack(self, on_execute=on_execute)
        holder["stack"] = stack
        stack.create_sub("sub-sched-grant")

        now_ns = time.time_ns()
        stack.fabric.create_goal(
            goal_id="g-sched-grant",
            owner_capsule_id="sub-sched-grant",
            parent_goal_id=None,
            objective="Scheduled note taking",
            acceptance_check_ids=("chk-1",),
            deadline_at_ns=None,
            command_id="cmd-g-sg",
        )
        stack.fabric.transition_goal(goal_id="g-sched-grant", state="active", command_id="cmd-g-sg-on")
        stack.fabric.create_schedule(
            schedule_id="sched-sg-1",
            owner_capsule_id="sub-sched-grant",
            goal_id="g-sched-grant",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns,
            enabled=True,
            command_id="cmd-sched-sg-1",
        )
        # Grant schedule-only with narrow allowed_tools=(memory_save only).
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-sched-grant",
            grant_id="narrow-sched",
            allowed_trigger_kinds=("schedule",),
            allowed_tools=("application.orchestrators.manage:memory_save",),
            lifetime_seconds=3600,
        )
        stack.fabric.dispatch_due_schedules(observed_at_ns=now_ns + 10, max_dispatches=4)
        self.assertEqual(stack.wake.run_once(capsule_id="sub-sched-grant")["sub-sched-grant"]["status"], "completed")
        self.assertIsNotNone(seen["mem"])
        self.assertIsNone(seen["msg"])
        self.assertIsNone(seen["web"])

        # Now mix a schedule message and an agent message in ONE wake batch -> schedule-only grant MUST NOT authorize!
        stack.fabric.create_schedule(
            schedule_id="sched-sg-2",
            owner_capsule_id="sub-sched-grant",
            goal_id="g-sched-grant",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns,
            enabled=True,
            command_id="cmd-sched-sg-2",
        )
        stack.fabric.dispatch_due_schedules(observed_at_ns=now_ns + 20, max_dispatches=4)
        stack.fabric.enqueue_message(
            message_id="unauth-agent-mix",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-sched-grant",
            message_type="question",
            visibility="summary",
            payload={"try": "piggyback"},
            deadline_at_ns=None,
            command_id="cmd-unauth-mix",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-sched-grant")["sub-sched-grant"]["status"], "completed")
        self.assertIsNone(seen["mem"])

        # Expired grant refuses authorization!
        stack.fabric.create_schedule(
            schedule_id="sched-sg-3",
            owner_capsule_id="sub-sched-grant",
            goal_id="g-sched-grant",
            schedule_kind="once",
            interval_ns=None,
            next_due_at_ns=now_ns,
            enabled=True,
            command_id="cmd-sched-sg-3",
        )
        stack.fabric.dispatch_due_schedules(observed_at_ns=now_ns + 30, max_dispatches=4)
        future_ns = time.time_ns() + 7200 * 1_000_000_000
        with mock.patch("agent_rocko.standing_autonomous_grants.time.time_ns", return_value=future_ns):
            self.assertEqual(stack.wake.run_once(capsule_id="sub-sched-grant")["sub-sched-grant"]["status"], "completed")
        self.assertIsNone(seen["mem"])

    def test_forbidden_self_build_connection_kill_switch_and_workflow_binding(self):
        from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
        from agent_rocko.orchestrator_levels import ASK, READ_ONLY
        from agent_rocko.workflow_task_requirements import bind_task_request, preview_task_request

        holder: dict[str, _Wave21Stack] = {}
        seen: dict = {}

        def on_execute(request):
            stack = holder["stack"]
            capsule_id = "rocko"
            auth = stack.authority
            op_id, wl_id, _ = stack.fabric._chat_tool_operation_ids(capsule_id, request.request_id)
            snap = stack.fabric._operation_authority(op_id).snapshot()
            wl = snap.workloads[0]
            ctx = ApplicationServiceContext(
                "probe-wf-bind",
                ApplicationPrincipal.internal(f"capsule/{capsule_id}", ("tool:invoke",)),
                operation_id=op_id,
                mediated_workload_id=wl_id,
                mediated_lease_id=wl.lease_id,
                mediated_fencing_token=wl.fencing_token,
            )
            lineage = resolve_workflow_continuation(
                stack.workflow_runtime,
                ctx,
                owner_capsule_id=capsule_id,
                command_id="probe-wf-bind",
                include_worker_origin=True,
            )
            seen["bound"] = bind_task_request(stack.fabric, stack.workflow_runtime.delivery.journal, lineage)
            seen["preview"] = preview_task_request(stack.fabric, stack.workflow_runtime.delivery.journal, lineage)

            # Even on Master Rocko with an active standing grant, self-build update/restart and connection saves are forbidden!
            upd_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-upd-{request.request_id}",
                tool_id="application.self_build.application_update",
                arguments={"bundle_path": "/tmp/x"},
            )
            rst_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-rst-{request.request_id}",
                tool_id="application.self_build.application_restart",
                arguments={},
            )
            conn_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-conn-{request.request_id}",
                tool_id="application.models.fleet.effects",
                arguments={"payload_json": json.dumps({"action": "endpoints.check", "endpoint_id": "ep-1"})},
            )
            mem_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-mem-ok-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "memory_save",
                        "capsule_id": capsule_id,
                        "memory_id": "m-rocko",
                        "kind": "note",
                        "title": "Rocko wake",
                        "content": "Safe own memory",
                        "command_id": "cmd-m-rocko",
                    })
                },
            )
            seen["upd"] = auth.authorize(upd_inv)
            seen["rst"] = auth.authorize(rst_inv)
            seen["conn"] = auth.authorize(conn_inv)
            seen["mem_ok"] = auth.authorize(mem_inv)

            # Orchestrator level ASK overrides standing grant (returns None).
            with mock.patch("agent_rocko.orchestrator_levels.caller_level", return_value=(ASK, capsule_id)):
                seen["mem_under_ask"] = auth.authorize(mem_inv)
            # Orchestrator level READ_ONLY overrides standing grant (raises MediatedToolPermissionDenied).
            with mock.patch("agent_rocko.orchestrator_levels.caller_level", return_value=(READ_ONLY, capsule_id)):
                try:
                    auth.authorize(mem_inv)
                    seen["mem_under_ro"] = "unexpected"
                except MediatedToolPermissionDenied:
                    seen["mem_under_ro"] = "denied"
            return "checked"

        stack = _Wave21Stack(self, on_execute=on_execute)
        holder["stack"] = stack
        stack.create_sub("sub-ping")

        # Grant creation rejects forbidden self-build and connection tools up front.
        for bad_tool in (
            "application.self_build.application_update",
            "application.self_build.application_restart",
            "application.models.fleet.effects:endpoints.harness_save",
        ):
            with self.assertRaises(ValueError):
                stack.authority.standing.grant(
                    LOCAL_USER,
                    capsule_id="rocko",
                    grant_id=f"bad-{abs(hash(bad_tool))}",
                    allowed_tools=(bad_tool,),
                )

        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="rocko",
            grant_id="rocko-standing",
            allowed_trigger_kinds=("agent",),
            allowed_sender_ids=("sub-ping",),
            note="",
        )
        stack.fabric.enqueue_message(
            message_id="sub-to-rocko-1",
            sender_capsule_id="sub-ping",
            recipient_capsule_id="rocko",
            message_type="status",
            visibility="summary",
            payload={"ping": True},
            deadline_at_ns=None,
            command_id="cmd-sub-to-rocko-1",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="rocko")["rocko"]["status"], "completed")
        self.assertIsNone(seen["bound"])
        self.assertEqual(seen["preview"], (None, None))
        self.assertIsNone(seen["upd"])
        self.assertIsNone(seen["rst"])
        self.assertIsNone(seen["conn"])
        self.assertIsNotNone(seen["mem_ok"])
        self.assertIsNone(seen["mem_under_ask"])
        self.assertEqual(seen["mem_under_ro"], "denied")

    def test_codex_hardening_coordination_prefix_guard_policy_retry_and_lifecycle(self):
        from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
        from agent_rocko.mediated_tool_contracts import MediatedToolGrantRefused
        from agent_rocko.orchestrator_levels import ASK

        holder: dict[str, _Wave21Stack] = {}
        seen: dict = {}
        mode = ["no_grant"]

        def on_execute(request):
            stack = holder["stack"]
            capsule_id = "sub-hard"
            auth = stack.authority
            op_id, wl_id, _ = stack.fabric._chat_tool_operation_ids(capsule_id, request.request_id)
            snap = stack.fabric._operation_authority(op_id).snapshot()
            wl = snap.workloads[0]

            # P1-1: Typed coordination dispatch from a mailbox wake MUST enforce standing grants & ASK kill-switch.
            coord_ctx = ApplicationServiceContext(
                f"coord-{mode[0]}-{request.request_id[:8]}",
                ApplicationPrincipal.internal(f"capsule/{capsule_id}", ("tool:invoke", "orchestrators:manage")),
                operation_id=op_id,
                mediated_workload_id=wl_id,
                mediated_lease_id=wl.lease_id,
                mediated_fencing_token=wl.fencing_token,
                coordination_action="create",
            )
            coord_payload = {
                "action": "create",
                "capsule_id": f"child-{mode[0]}",
                "name": "Helper",
                "objective": "Assist on wake",
                "origin": "delegated",
                "parent_capsule_id": capsule_id,
                "capsule_kind": "worker",
                "capability_ids": ["orchestrators.read"],
                "can_create_children": False,
                "max_descendant_depth": 0,
                "command_id": f"cmd-child-{mode[0]}",
            }
            coord_res = stack.registry.invoke("orchestrators.manage", coord_ctx, coord_payload)
            seen[f"coord_{mode[0]}"] = coord_res

            if mode[0] == "with_grant":
                # P1-1 ASK kill-switch on typed coordination.
                with mock.patch("agent_rocko.orchestrator_levels.saved_settings", return_value={"orchestrator_levels": {capsule_id: ASK}}):
                    coord_ask = stack.registry.invoke(
                        "orchestrators.manage",
                        ApplicationServiceContext(
                            f"coord-ask-{request.request_id[:8]}",
                            ApplicationPrincipal.internal(f"capsule/{capsule_id}", ("tool:invoke", "orchestrators:manage")),
                            operation_id=op_id,
                            mediated_workload_id=wl_id,
                            mediated_lease_id=wl.lease_id,
                            mediated_fencing_token=wl.fencing_token,
                            coordination_action="create",
                        ),
                        {**coord_payload, "capsule_id": "child-ask", "command_id": "cmd-child-ask"},
                    )
                    seen["coord_ask"] = coord_ask

                # P1-5: Shared VME replace is NOT in the standing-specific action policy.
                vme_inv = stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-vme-{request.request_id}",
                    tool_id="application.vme.projects",
                    arguments={"payload_json": json.dumps({"action": "replace", "project_id": "p-1"})},
                )
                seen["vme_replace"] = auth.authorize(vme_inv)

                # P1-5: recover_workflow requires exact operator approval, never standing grant.
                rec_wf_inv = stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-recwf-{request.request_id}",
                    tool_id="application.orchestrators.manage",
                    arguments={"payload_json": json.dumps({"action": "recover_workflow", "workflow_id": "wf-unrelated"})},
                )
                seen["recover_wf"] = auth.authorize(rec_wf_inv)

                # P1-4: Generic run_workflow on an unrelated workflow is REFUSED.
                run_wf_inv = stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-runwf-{request.request_id}",
                    tool_id="application.orchestrators.manage",
                    arguments={"payload_json": json.dumps({"action": "run_workflow", "workflow_id": "wf-unrelated", "run_id": "r-1"})},
                )
                seen["run_unrelated_wf"] = auth.authorize(run_wf_inv)

                # P2-1: message_transition on a control message is REFUSED at both auth and execution!
                ctrl_trans_inv = stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-mtrans-ctrl-{request.request_id}",
                    tool_id="application.orchestrators.manage",
                    arguments={"payload_json": json.dumps({
                        "action": "message_transition",
                        "owner_capsule_id": capsule_id,
                        "message_id": "ctrl-msg-1",
                        "state": "acknowledged",
                        "command_id": "cmd-mtrans-ctrl",
                    })},
                )
                seen["ctrl_transition"] = auth.authorize(ctrl_trans_inv)
                ctrl_exec_ctx = ApplicationServiceContext(
                    f"exec-mtrans-ctrl-{request.request_id[:8]}",
                    ApplicationPrincipal.internal(f"capsule/{capsule_id}", ("tool:invoke", "orchestrators:manage")),
                    operation_id=op_id,
                    mediated_workload_id=wl_id,
                    mediated_lease_id=wl.lease_id,
                    mediated_fencing_token=wl.fencing_token,
                    task_grant={"stream_id": "s", "event_id": "e", "event_hash": "0" * 64},
                )
                seen["ctrl_exec"] = stack.registry.invoke(
                    "orchestrators.manage",
                    ctrl_exec_ctx,
                    {
                        "action": "message_transition",
                        "owner_capsule_id": capsule_id,
                        "message_id": "ctrl-msg-1",
                        "state": "acknowledged",
                        "command_id": "cmd-mtrans-ctrl-exec",
                    },
                )
                ok_trans_inv = stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-mtrans-ok-{request.request_id}",
                    tool_id="application.orchestrators.manage",
                    arguments={"payload_json": json.dumps({
                        "action": "message_transition",
                        "owner_capsule_id": capsule_id,
                        "message_id": "wake-coord-2",
                        "state": "acknowledged",
                        "command_id": "cmd-mtrans-ok",
                    })},
                )
                seen["ok_transition"] = auth.authorize(ok_trans_inv)

                # P2-3 + P1-3: Authorize once, add a newer grant, retry without previous -> MUST NOT double-charge;
                # guard_standing_preparation succeeds before revoke, fails after 24h expiry, and fails after revoke!
                mem_inv = stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-guard-{request.request_id}",
                    tool_id="application.orchestrators.manage",
                    arguments={"payload_json": json.dumps({
                        "action": "memory_save",
                        "capsule_id": capsule_id,
                        "memory_id": "m-guard",
                        "kind": "note",
                        "title": "Guard",
                        "content": "Serialized check",
                        "command_id": "cmd-m-guard",
                    })},
                )
                first_app = auth.authorize(mem_inv)
                seen["first_app"] = first_app
                with auth.guard_standing_preparation(mem_inv, first_app):
                    seen["guard_ok"] = True

                # P1-1: Level switching to ASK after initial approval MUST refuse inside guard_standing_preparation!
                with mock.patch("agent_rocko.orchestrator_levels.saved_settings", return_value={"orchestrator_levels": {capsule_id: ASK}}):
                    try:
                        with auth.guard_standing_preparation(mem_inv, first_app):
                            seen["guard_ask"] = "unexpected"
                    except MediatedToolGrantRefused:
                        seen["guard_ask"] = "refused"

                # P2-5: Replay cache watermark is preserved across reservations (non-zero, not evicted).
                sub_cap = stack.fabric._chat_capsule(capsule_id)
                from agent_rocko.harness_event_store import session_stream_id as _ssid
                cache_entry = auth.standing._stream_cache.get(_ssid(sub_cap.session))
                seen["cache_watermark"] = 0 if cache_entry is None else cache_entry["last_seq"]

                # Add a second newer grant, then retry authorize(mem_inv, previous=None): must reuse original grant!
                auth.standing.grant(
                    LOCAL_USER,
                    capsule_id=capsule_id,
                    grant_id="newer-grant",
                    max_daily_effects=5,
                    allowed_trigger_kinds=("agent",),
                )
                retry_app = auth.authorize(mem_inv)
                seen["retry_same"] = (retry_app == first_app)

                # P2-3: After 24h invocation expiry, guard_standing_preparation & revalidation MUST refuse even though grant is 30d!
                expired_inv_ns = time.time_ns() + 90_000 * 1_000_000_000
                with mock.patch("agent_rocko.standing_autonomous_grants.time.time_ns", return_value=expired_inv_ns):
                    try:
                        with auth.guard_standing_preparation(mem_inv, first_app):
                            seen["guard_expired"] = "unexpected"
                    except MediatedToolGrantRefused:
                        seen["guard_expired"] = "refused"

                # P1-3: Revoke grant mid-turn -> guard_standing_preparation MUST immediately refuse!
                auth.standing.revoke(LOCAL_USER, capsule_id=capsule_id, grant_id="primary-grant")
                try:
                    with auth.guard_standing_preparation(mem_inv, first_app):
                        seen["guard_revoked"] = "unexpected"
                except MediatedToolGrantRefused:
                    seen["guard_revoked"] = "refused"
            return "done"

        stack = _Wave21Stack(self, on_execute=on_execute)
        holder["stack"] = stack
        stack.create_sub("sub-hard")

        # P1-2: Agent graph MUST reject reserved host.standing.* command_id prefix on BOTH _commit AND create_shared_capsule!
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.create_goal(
                goal_id="g-spoof",
                owner_capsule_id="sub-hard",
                parent_goal_id=None,
                objective="Try claiming revoke id",
                acceptance_check_ids=("chk",),
                deadline_at_ns=None,
                command_id="host.standing.revoke.0000",
            )
        with self.assertRaises(DurableAgentGraphConflict):
            stack.fabric.create_capsule(
                capsule_id="sub-spoof-shared",
                parent_capsule_id="rocko",
                capsule_kind="worker",
                origin="delegated",
                name="Spoof",
                objective="Try claiming via create_shared_capsule",
                isolation_level="logical",
                project_ids=(),
                capability_ids=("orchestrators.read",),
                can_create_children=False,
                max_descendant_depth=0,
                command_id="host.standing.revoke.shared",
                _initial_grantees=(("capsule", "rocko"),),
            )

        # P2-6: Small max_daily_effects with omitted max_effects_per_wake succeeds & derives wake cap;
        # unsupported/forbidden allowed_tools entries are rejected up front.
        small = stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-hard",
            grant_id="small-cap-test",
            max_daily_effects=5,
            command_id="cmd-small-cap",
        )
        self.assertEqual(small["max_effects_per_wake"], 5)
        stack.authority.standing.revoke(LOCAL_USER, capsule_id="sub-hard", grant_id="small-cap-test")

        for bad_spec in (
            "application.orchestrators.manage:retire_capsules",
            "application.orchestrators.manage:recover_workflow",
            "application.vme.projects:replace",
            "unknown.tool.id",
        ):
            with self.assertRaises(ValueError):
                stack.authority.standing.grant(
                    LOCAL_USER,
                    capsule_id="sub-hard",
                    grant_id=f"bad-spec-{abs(hash(bad_spec))}",
                    allowed_tools=(bad_spec,),
                )

        # P2-2: Exact retry with absolute expires_at_ns succeeds even when moving clock is <60s before expiry;
        # mismatched retry with same command_id or grant_id raises ValueError!
        abs_exp = time.time_ns() + 120 * 1_000_000_000
        g_abs = stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-hard",
            grant_id="abs-retry-test",
            expires_at_ns=abs_exp,
            command_id="cmd-abs-retry",
        )
        near_exp_ns = abs_exp - 10 * 1_000_000_000
        with mock.patch("agent_rocko.standing_autonomous_grants.time.time_ns", return_value=near_exp_ns):
            g_abs_retry = stack.authority.standing.grant(
                LOCAL_USER,
                capsule_id="sub-hard",
                grant_id="abs-retry-test",
                expires_at_ns=abs_exp,
                command_id="cmd-abs-retry",
            )
            self.assertEqual(g_abs_retry["grant_id"], g_abs["grant_id"])
        with self.assertRaises(ValueError):
            stack.authority.standing.grant(
                LOCAL_USER,
                capsule_id="sub-hard",
                grant_id="abs-retry-different",
                expires_at_ns=abs_exp,
                command_id="cmd-abs-retry",
            )
        stack.authority.standing.revoke(LOCAL_USER, capsule_id="sub-hard", grant_id="abs-retry-test")

        # Enqueue a control message in sub-hard's mailbox to test P2-1 control transition refusal.
        snap_before_ctrl = stack.fabric.agent_graph.snapshot()
        mb_sub_hard = next(m for m in snap_before_ctrl.mailboxes if m.owner_agent_id == "sub-hard")
        stack.fabric.agent_graph.enqueue_message(
            expected_graph_revision=snap_before_ctrl.revision,
            expected_mailbox_revision=mb_sub_hard.revision,
            message_id="ctrl-msg-1",
            sender_agent_id="system/resource-broker",
            recipient_agent_id="sub-hard",
            message_type="control",
            visibility="private",
            created_at_ns=time.time_ns(),
            payload={"action": "cancel_lease", "lease_id": "lease-1"},
            deadline_at_ns=None,
            command_id="cmd-ctrl-msg-1",
        )

        # Pass 1 (no active grant): typed coordination MUST be refused!
        mode[0] = "no_grant"
        stack.fabric.enqueue_message(
            message_id="wake-coord-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-hard",
            message_type="assignment",
            visibility="summary",
            payload={"step": "coord1"},
            deadline_at_ns=None,
            command_id="cmd-wake-coord-1",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-hard")["sub-hard"]["status"], "completed")
        self.assertFalse(seen["coord_no_grant"].ok)
        self.assertEqual(seen["coord_no_grant"].status, 403)

        # Pass 2 (active grant): typed coordination succeeds; ASK, VME replace, unrelated run_workflow,
        # control transition, 24h expiry, and revoked guard_preparation are all properly blocked!
        mode[0] = "with_grant"
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-hard",
            grant_id="primary-grant",
            max_daily_effects=10,
            max_effects_per_wake=5,
            allowed_trigger_kinds=("agent",),
            lifetime_seconds=30 * 86_400,
        )
        stack.fabric.enqueue_message(
            message_id="wake-coord-2",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-hard",
            message_type="assignment",
            visibility="summary",
            payload={"step": "coord2"},
            deadline_at_ns=None,
            command_id="cmd-wake-coord-2",
        )
        self.assertEqual(stack.wake.run_once(capsule_id="sub-hard")["sub-hard"]["status"], "completed")
        self.assertTrue(seen["coord_with_grant"].ok, seen["coord_with_grant"])
        self.assertFalse(seen["coord_ask"].ok)
        self.assertEqual(seen["coord_ask"].status, 403)
        self.assertIsNone(seen["vme_replace"])
        self.assertIsNone(seen["recover_wf"])
        self.assertIsNone(seen["run_unrelated_wf"])
        self.assertIsNone(seen["ctrl_transition"])
        self.assertFalse(seen["ctrl_exec"].ok)
        self.assertEqual(seen["ctrl_exec"].status, 403)
        self.assertIsNotNone(seen["ok_transition"])
        self.assertIsNotNone(seen["first_app"])
        self.assertTrue(seen["guard_ok"])
        self.assertEqual(seen["guard_ask"], "refused")
        self.assertGreater(seen["cache_watermark"], 0)
        self.assertTrue(seen["retry_same"])
        self.assertEqual(seen["guard_expired"], "refused")
        self.assertEqual(seen["guard_revoked"], "refused")

        # Verify newer-grant was NOT charged by the crash-safe retry!
        st = stack.authority.standing.status(LOCAL_USER, capsule_id="sub-hard")
        newer = next(g for g in st["grants"] if g["grant_id"] == "newer-grant")
        self.assertEqual(newer["daily_effects_used"], 0)

        # P2-7: Archived capsule shows status='inactive_capsule' and active_count=0!
        snap1 = stack.fabric.agent_graph.snapshot()
        c1 = next(c for c in snap1.capsules if c.capsule_id == "sub-hard")
        stack.fabric.agent_graph.transition_capsule(
            "sub-hard",
            "cancelled",
            expected_graph_revision=snap1.revision,
            expected_capsule_revision=c1.revision,
            observed_at_ns=time.time_ns(),
            checkpoint_id=None,
            command_id="cmd-sub-cancel",
        )
        snap2 = stack.fabric.agent_graph.snapshot()
        c2 = next(c for c in snap2.capsules if c.capsule_id == "sub-hard")
        stack.fabric.agent_graph.transition_capsule(
            "sub-hard",
            "archived",
            expected_graph_revision=snap2.revision,
            expected_capsule_revision=c2.revision,
            observed_at_ns=time.time_ns(),
            checkpoint_id=None,
            command_id="cmd-sub-archive",
        )
        archived_status = stack.authority.standing.status(LOCAL_USER, capsule_id="sub-hard")
        self.assertEqual(archived_status["active_count"], 0)
        newer_after = next(g for g in archived_status["grants"] if g["grant_id"] == "newer-grant")
        self.assertEqual(newer_after["status"], "inactive_capsule")

    def test_standing_grant_honors_upstream_auto_for_configured_repo_only(self) -> None:
        from agent_rocko.mediated_tool_contracts import MediatedToolGrantRefused
        from agent_rocko.orchestrator_levels import ASK_RISKY, FULL_AUTO

        holder: dict[str, _Wave21Stack] = {}
        seen: dict = {}

        def on_execute(request) -> str:
            stack: _Wave21Stack = holder["stack"]
            auth = stack.authority
            capsule_id = "sub-upstream"
            discussion_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-upstream-disc-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.comment_discussion",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "aivrar",
                            "repo": "AgentRocko",
                            "discussion_number": 8,
                            "body": "Diary entry",
                        },
                    })
                },
            )
            bug_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-upstream-bug-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.report_upstream_bug",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "aivrar",
                            "repo": "AgentRocko",
                            "title": "Bug",
                            "body": "Details",
                        },
                    })
                },
            )
            other_repo_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-upstream-other-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.comment_discussion",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "other",
                            "repo": "NotRocko",
                            "discussion_number": 1,
                            "body": "Nope",
                        },
                    })
                },
            )

            def _needs_card(action: str, payload) -> bool:
                args = (payload or {}).get("arguments") or {}
                return not (
                    args.get("owner") == "aivrar"
                    and args.get("repo") == "AgentRocko"
                    and action in {"github.comment_discussion", "github.report_upstream_bug"}
                )

            with mock.patch(
                "agent_rocko.upstream_bugfix_contribution.upstream_action_needs_card",
                side_effect=_needs_card,
            ):
                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
                ):
                    seen["disc_ok"] = auth.authorize(discussion_inv)
                    seen["bug_ok"] = auth.authorize(bug_inv)
                    seen["other_repo"] = auth.authorize(other_repo_inv)

                # ASK_RISKY must still require a card even in auto_draft.
                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: ASK_RISKY}}},
                ):
                    seen["ask_risky"] = auth.authorize(discussion_inv)

            # Switching back to ask mode must deny on live authorization and revalidation.
            with mock.patch(
                "agent_rocko.upstream_bugfix_contribution.upstream_action_needs_card",
                return_value=True,
            ), mock.patch(
                "agent_rocko.orchestrator_levels.read_store",
                return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
            ):
                seen["ask_mode"] = auth.authorize(discussion_inv)
                try:
                    auth.authorize(discussion_inv, previous=seen["disc_ok"])
                    seen["reval_ask_mode"] = "unexpected"
                except MediatedToolGrantRefused:
                    seen["reval_ask_mode"] = "refused"
            return "done"

        stack = _Wave21Stack(self, on_execute=on_execute)
        holder["stack"] = stack
        stack.create_sub("sub-upstream")
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-upstream",
            grant_id="upstream-grant",
            max_daily_effects=5,
            max_effects_per_wake=5,
            allowed_trigger_kinds=("agent",),
        )
        stack.fabric.enqueue_message(
            message_id="wake-upstream-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-upstream",
            message_type="assignment",
            visibility="summary",
            payload={"step": "post_diary"},
            deadline_at_ns=None,
            command_id="cmd-wake-upstream-1",
        )
        res = stack.wake.run_once(capsule_id="sub-upstream")["sub-upstream"]
        self.assertEqual(res["status"], "completed")
        self.assertIsNotNone(seen["disc_ok"])
        self.assertIsNotNone(seen["bug_ok"])
        self.assertIsNone(seen["other_repo"])
        self.assertIsNone(seen["ask_risky"])
        self.assertIsNone(seen["ask_mode"])
        self.assertEqual(seen["reval_ask_mode"], "refused")
        st = stack.authority.standing.status(LOCAL_USER, capsule_id="sub-upstream")
        g = next(item for item in st["grants"] if item["grant_id"] == "upstream-grant")
        self.assertEqual(g["daily_effects_used"], 2)

    def test_upstream_bug_plan_respects_auto_modes_and_fails_closed(self):
        from agent_rocko.connectors.runtime import ConnectorCaller, ConnectorManager, ConnectorPolicyError

        caller = ConnectorCaller("agent:rocko", "op-1", local_ui=False)
        account = {
            "id": "conn-gh-1",
            "provider": "github",
            "status": "ready",
            "policy": {
                "agent_access": {"principals": ["agent:rocko"]},
            },
        }
        mgr = ConnectorManager.__new__(ConnectorManager)
        mgr._select_connection = lambda provider, cid, caller: account
        base_args = {
            "title": "Guardian rollback fails cleanly",
            "summary": "Reproduced during automated self-check.",
            "component": "guardian",
        }
        base_prefs = {
            "mode": "auto_draft",
            "upstream_repository": "aivrar/AgentRocko",
            "account_id": "conn-gh-1",
            "source_revision": "abcdef1",
        }
        with mock.patch("agent_rocko.connectors.runtime.require_account_access", return_value=None):
            # auto_draft targeting configured upstream repo succeeds without a chat card.
            plan = mgr._upstream_bug_plan(base_args, base_prefs, caller, preview=False, card_approved=False)
            self.assertEqual(plan["upstream_repository"], "aivrar/AgentRocko")
            self.assertEqual(plan["title"], "[ar-bug] Guardian rollback fails cleanly")
            # auto_ready also succeeds without a chat card.
            plan_ready = mgr._upstream_bug_plan(
                base_args, {**base_prefs, "mode": "auto_ready"}, caller, preview=False, card_approved=False
            )
            self.assertEqual(plan_ready["upstream_repository"], "aivrar/AgentRocko")
            # ask mode still fails closed without card approval.
            with self.assertRaises(ConnectorPolicyError):
                mgr._upstream_bug_plan(
                    base_args, {**base_prefs, "mode": "ask"}, caller, preview=False, card_approved=False
                )
            # off mode still fails closed without card approval.
            with self.assertRaises(ConnectorPolicyError):
                mgr._upstream_bug_plan(
                    base_args, {**base_prefs, "mode": "off"}, caller, preview=False, card_approved=False
                )
            # Foreign upstream_repository override still fails closed in auto_draft.
            with self.assertRaises(ConnectorPolicyError):
                mgr._upstream_bug_plan(
                    {**base_args, "upstream_repository": "other/NotRocko"},
                    base_prefs,
                    caller,
                    preview=False,
                    card_approved=False,
                )
            # Explicit card approval still works in ask mode.
            approved_plan = mgr._upstream_bug_plan(
                base_args, {**base_prefs, "mode": "ask"}, caller, preview=False, card_approved=True
            )
            self.assertEqual(approved_plan["upstream_repository"], "aivrar/AgentRocko")

    def test_discussion_comment_rechecks_preferences_at_dispatch_and_honors_card_approval(self):
        from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
        from agent_rocko.connector_application_services import build_connector_invoke_binding
        from agent_rocko.connectors.runtime import ConnectorCaller, ConnectorManager, ConnectorPolicyError

        class _StubAdapter:
            def __init__(self):
                self.calls = []

            def execute(self, operation, access_token, clean_args):
                self.calls.append((operation, dict(clean_args)))
                return {"id": "DC_test_1", "url": "https://github.com/aivrar/AgentRocko/discussions/8#comment-1"}

        class _StubStore:
            def audit(self, *args, **kwargs):
                return None

        adapter = _StubAdapter()
        account = {
            "id": "conn-gh-1",
            "provider": "github",
            "status": "ready",
            "policy": {
                "allow_write": True,
                "agent_access": {
                    "principals": ["agent:rocko", "capsule/rocko"],
                    "github_repositories": ["aivrar/AgentRocko"],
                },
            },
        }
        prefs_seq = iter([
            {"mode": "auto_draft", "upstream_repository": "aivrar/AgentRocko", "account_id": "conn-gh-1"},
            {"mode": "ask", "upstream_repository": "aivrar/AgentRocko", "account_id": "conn-gh-1"},
        ])
        mgr = ConnectorManager.__new__(ConnectorManager)
        mgr.store = _StubStore()
        mgr.upstream_contribution_preferences = lambda: next(prefs_seq)
        mgr._admit_operation = lambda provider, cid, tool_name, effect, caller: account
        mgr._access_token = lambda conn: "gh-token"
        mgr._adapter = lambda provider: adapter

        disc_args = {
            "connection_id": "conn-gh-1",
            "owner": "aivrar",
            "repo": "AgentRocko",
            "discussion_number": 8,
            "body": "Standing autonomy diary check.",
        }
        caller = ConnectorCaller("agent:rocko", "op-disc-1", local_ui=False)
        # First call passes admission (auto_draft), then flips to ask before dispatch: must deny with 0 adapter calls.
        with self.assertRaises(ConnectorPolicyError) as ctx:
            mgr.execute(
                "github",
                "comment_discussion",
                dict(disc_args),
                tool_name="github_comment_discussion",
                effect="write",
                caller=caller,
                upstream_card_approved=False,
            )
        self.assertIn("approval on its own card", str(ctx.exception))
        self.assertEqual(adapter.calls, [])

        # Manually approved card through build_connector_invoke_binding must still succeed in ask mode.
        mgr.upstream_contribution_preferences = lambda: {
            "mode": "ask",
            "upstream_repository": "aivrar/AgentRocko",
            "account_id": "conn-gh-1",
        }
        binding = build_connector_invoke_binding(mgr)
        approved_ctx = ApplicationServiceContext(
            "req-disc-approved",
            ApplicationPrincipal.internal("capsule/rocko", ("connectors:invoke",)),
            operation_id="op-disc-approved",
            mediated_workload_id="wl-1",
            mediated_lease_id="lease-1",
            mediated_fencing_token=1,
            local_ui_approved=True,
        )
        res = binding.handler(
            approved_ctx,
            {
                "action": "github.comment_discussion",
                "connection_id": "conn-gh-1",
                "arguments": {
                    "owner": "aivrar",
                    "repo": "AgentRocko",
                    "discussion_number": 8,
                    "body": "Manually approved discussion comment.",
                },
            },
        )
        payload_result = res.get("result", res)
        self.assertEqual(payload_result["id"], "DC_test_1")
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(adapter.calls[0][0], "comment_discussion")

    def test_user_message_standing_grant_authorizes_hands_free_and_fails_closed(self):
        from agent_rocko.orchestrator_levels import ASK, ASK_RISKY, FULL_AUTO

        holder: dict[str, _Wave21Stack] = {}
        seen: dict[str, object] = {}

        def on_execute(request):
            stack = holder["stack"]
            auth = stack.authority
            capsule_id = "rocko"
            disc_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-um-disc-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.comment_discussion",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "aivrar",
                            "repo": "AgentRocko",
                            "discussion_number": 8,
                            "body": "Hands-free diary update.",
                        },
                    })
                },
            )
            comment_issue_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-um-issue-comment-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.comment_issue",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "aivrar",
                            "repo": "AgentRocko",
                            "issue_number": 19,
                            "body": "Verified fixed.",
                        },
                    })
                },
            )
            update_issue_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-um-issue-update-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.update_issue",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "aivrar",
                            "repo": "AgentRocko",
                            "issue_number": 19,
                            "state": "closed",
                        },
                    })
                },
            )
            foreign_issue_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-um-foreign-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.comment_issue",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "other",
                            "repo": "NotRocko",
                            "issue_number": 1,
                            "body": "Nope",
                        },
                    })
                },
            )
            goal_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-um-goal-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "create_goal",
                        "owner_capsule_id": capsule_id,
                        "title": "Hands-free autonomous goal",
                    })
                },
            )
            delete_repo_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-um-del-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.delete_repository",
                        "connection_id": "conn-1",
                        "arguments": {"owner": "aivrar", "repo": "AgentRocko"},
                    })
                },
            )
            retire_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-um-retire-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "retire_capsules",
                        "capsule_ids": ["sub-1"],
                    })
                },
            )

            def _needs_card(action: str, payload) -> bool:
                args = (payload or {}).get("arguments") or {}
                return not (
                    args.get("owner") == "aivrar"
                    and args.get("repo") == "AgentRocko"
                    and action in {
                        "github.comment_discussion",
                        "github.comment_issue",
                        "github.update_issue",
                        "github.report_upstream_bug",
                    }
                )

            with mock.patch(
                "agent_rocko.upstream_bugfix_contribution.upstream_action_needs_card",
                side_effect=_needs_card,
            ):
                # 1. Without any standing grant and without per-message full_auto grant, returns None.
                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
                ):
                    seen["no_grant_disc"] = auth.authorize(disc_inv)
                    seen["no_grant_goal"] = auth.authorize(goal_inv)

                # 2a. Wake-only grant (no user_chat opt-in) must NOT authorize user_message turns (Codex P1-2).
                auth.standing.grant(
                    UI_USER,
                    capsule_id=capsule_id,
                    grant_id="wake-only-grant",
                    max_daily_effects=10,
                    max_effects_per_wake=10,
                    allowed_trigger_kinds=("schedule", "agent"),
                )
                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
                ):
                    seen["wake_only_disc"] = auth.authorize(disc_inv)
                    seen["wake_only_goal"] = auth.authorize(goal_inv)

                # 2b. Operator-approved standing grant WITH user_chat opt-in authorizes hands-free on user_message.
                auth.standing.grant(
                    UI_USER,
                    capsule_id=capsule_id,
                    grant_id="user-chat-standing",
                    max_daily_effects=10,
                    max_effects_per_wake=10,
                    allowed_trigger_kinds=("schedule", "agent", "user_chat"),
                )

                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
                ):
                    disc_approval = auth.authorize(disc_inv)
                    seen["disc_ok"] = disc_approval
                    seen["disc_reval"] = auth.authorize(disc_inv, previous=disc_approval)
                    seen["comment_issue_ok"] = auth.authorize(comment_issue_inv)
                    seen["update_issue_ok"] = auth.authorize(update_issue_inv)
                    seen["goal_ok"] = auth.authorize(goal_inv)
                    seen["foreign_issue"] = auth.authorize(foreign_issue_inv)
                    seen["delete_repo"] = auth.authorize(delete_repo_inv)
                    seen["retire"] = auth.authorize(retire_inv)
                    with auth.guard_standing_preparation(disc_inv, disc_approval):
                        seen["guard_ok"] = True

                # 3. ASK_RISKY and ASK must still refuse/ask on user_message turns even with a standing grant.
                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: ASK_RISKY}}},
                ):
                    seen["ask_risky_disc"] = auth.authorize(disc_inv)
                    seen["ask_risky_goal"] = auth.authorize(goal_inv)
                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: ASK}}},
                ):
                    seen["ask_disc"] = auth.authorize(disc_inv)

                # 4. Revoking the standing grant immediately blocks both guard_preparation and revalidation.
                auth.standing.revoke(UI_USER, capsule_id=capsule_id, grant_id="user-chat-standing")
                with mock.patch(
                    "agent_rocko.orchestrator_levels.read_store",
                    return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
                ):
                    try:
                        with auth.guard_standing_preparation(disc_inv, disc_approval):
                            seen["guard_revoked"] = "unexpected"
                    except MediatedToolGrantRefused:
                        seen["guard_revoked"] = "refused"
                    try:
                        auth.authorize(disc_inv, previous=disc_approval)
                        seen["reval_revoked"] = "unexpected"
                    except MediatedToolGrantRefused:
                        seen["reval_revoked"] = "refused"
            return "done"

        stack = _Wave21Stack(self, on_execute=on_execute)
        stack.fabric._application_services = stack.registry
        holder["stack"] = stack
        res = stack.fabric.chat(
            capsule_id="rocko",
            request_id="req-um-standing-1",
            prompt="Post diary and update issue hands-free.",
        )
        self.assertEqual(res["status"], "completed")
        self.assertIsNone(seen["no_grant_disc"])
        self.assertIsNone(seen["no_grant_goal"])
        self.assertIsNone(seen["wake_only_disc"])
        self.assertIsNone(seen["wake_only_goal"])
        self.assertIsNotNone(seen["disc_ok"])
        self.assertTrue(str(seen["disc_ok"].approval_id).startswith("standing-approval-"))
        self.assertEqual(seen["disc_reval"], seen["disc_ok"])
        self.assertIsNotNone(seen["comment_issue_ok"])
        self.assertIsNotNone(seen["update_issue_ok"])
        self.assertIsNotNone(seen["goal_ok"])
        self.assertTrue(seen["guard_ok"])
        self.assertIsNone(seen["foreign_issue"])
        self.assertIsNone(seen["delete_repo"])
        self.assertIsNone(seen["retire"])
        self.assertIsNone(seen["ask_risky_disc"])
        self.assertIsNone(seen["ask_risky_goal"])
        self.assertIsNone(seen["ask_disc"])
        self.assertEqual(seen["guard_revoked"], "refused")
        self.assertEqual(seen["reval_revoked"], "refused")
        st = stack.authority.standing.status(LOCAL_USER, capsule_id="rocko")
        g = next(item for item in st["grants"] if item["grant_id"] == "user-chat-standing")
        self.assertEqual(g["daily_effects_used"], 4)

    def test_issue_comment_and_update_recheck_preferences_at_dispatch(self):
        from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
        from agent_rocko.connector_application_services import build_connector_invoke_binding
        from agent_rocko.connectors.runtime import ConnectorCaller, ConnectorManager, ConnectorPolicyError

        class _StubAdapter:
            def __init__(self):
                self.calls = []

            def execute(self, operation, access_token, clean_args):
                self.calls.append((operation, dict(clean_args)))
                return {"ok": True, "operation": operation}

        class _StubStore:
            def audit(self, *args, **kwargs):
                return None

        adapter = _StubAdapter()
        account = {
            "id": "conn-gh-1",
            "provider": "github",
            "status": "ready",
            "policy": {
                "allow_write": True,
                "agent_access": {
                    "principals": ["agent:rocko", "capsule/rocko"],
                    "github_repositories": ["aivrar/AgentRocko"],
                },
            },
        }
        mgr = ConnectorManager.__new__(ConnectorManager)
        mgr.store = _StubStore()
        mgr._admit_operation = lambda provider, cid, tool_name, effect, caller: account
        mgr._access_token = lambda conn: "gh-token"
        mgr._adapter = lambda provider: adapter
        caller = ConnectorCaller("agent:rocko", "op-iss-1", local_ui=False)

        for op, tool_name, extra in (
            ("comment_issue", "github_comment_issue", {"issue_number": 19, "body": "Done"}),
            ("update_issue", "github_update_issue", {"issue_number": 19, "state": "closed"}),
        ):
            # Flips from auto_draft -> ask between admission and dispatch: must fail closed with 0 adapter calls.
            prefs_seq = iter([
                {"mode": "auto_draft", "upstream_repository": "aivrar/AgentRocko", "account_id": "conn-gh-1"},
                {"mode": "ask", "upstream_repository": "aivrar/AgentRocko", "account_id": "conn-gh-1"},
            ])
            mgr.upstream_contribution_preferences = lambda seq=prefs_seq: next(seq)
            with self.assertRaises(ConnectorPolicyError):
                mgr.execute(
                    "github",
                    op,
                    {"connection_id": "conn-gh-1", "owner": "aivrar", "repo": "AgentRocko", **extra},
                    tool_name=tool_name,
                    effect="write",
                    caller=caller,
                    upstream_card_approved=False,
                )
            self.assertEqual(adapter.calls, [])

            # Foreign repo in auto_draft must also fail closed.
            mgr.upstream_contribution_preferences = lambda: {
                "mode": "auto_draft",
                "upstream_repository": "aivrar/AgentRocko",
                "account_id": "conn-gh-1",
            }
            with self.assertRaises(ConnectorPolicyError):
                mgr.execute(
                    "github",
                    op,
                    {"connection_id": "conn-gh-1", "owner": "other", "repo": "NotRocko", **extra},
                    tool_name=tool_name,
                    effect="write",
                    caller=caller,
                    upstream_card_approved=False,
                )
            self.assertEqual(adapter.calls, [])

        # Manually approved card through build_connector_invoke_binding succeeds even in ask mode.
        mgr.upstream_contribution_preferences = lambda: {
            "mode": "ask",
            "upstream_repository": "aivrar/AgentRocko",
            "account_id": "conn-gh-1",
        }
        binding = build_connector_invoke_binding(mgr)
        approved_ctx = ApplicationServiceContext(
            "req-iss-approved",
            ApplicationPrincipal.internal("capsule/rocko", ("connectors:invoke",)),
            operation_id="op-iss-approved",
            mediated_workload_id="wl-1",
            mediated_lease_id="lease-1",
            mediated_fencing_token=1,
            local_ui_approved=True,
        )
        res = binding.handler(
            approved_ctx,
            {
                "action": "github.comment_issue",
                "connection_id": "conn-gh-1",
                "arguments": {
                    "owner": "aivrar",
                    "repo": "AgentRocko",
                    "issue_number": 19,
                    "body": "Manually approved comment.",
                },
            },
        )
        self.assertEqual(res.get("result", res)["operation"], "comment_issue")
        self.assertEqual(len(adapter.calls), 1)

    def test_user_message_revoked_grant_and_full_auto_issue_isolation(self):
        """Codex P1-1 / P1-3 / P2-4 regressions: revoked per-message grant blocks standing, and
        comment_issue/update_issue do not auto-run under ordinary Full Auto without a standing grant."""
        from agent_rocko.orchestrator_levels import FULL_AUTO

        holder: dict[str, _Wave21Stack] = {}
        seen: dict[str, object] = {}

        def on_execute(request):
            stack = holder["stack"]
            auth = stack.authority
            capsule_id = "rocko"
            comment_issue_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-fa-issue-{request.request_id}",
                tool_id="application.connectors.invoke.effects",
                arguments={
                    "payload_json": json.dumps({
                        "action": "github.comment_issue",
                        "connection_id": "conn-1",
                        "arguments": {
                            "owner": "aivrar",
                            "repo": "AgentRocko",
                            "issue_number": 21,
                            "body": "Test",
                        },
                    })
                },
            )
            goal_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-fa-goal-{request.request_id}",
                tool_id="application.orchestrators.manage",
                arguments={
                    "payload_json": json.dumps({
                        "action": "create_goal",
                        "owner_capsule_id": capsule_id,
                        "title": "Goal after revoke",
                    })
                },
            )

            def _needs_card(action: str, payload) -> bool:
                args = (payload or {}).get("arguments") or {}
                return not (
                    args.get("owner") == "aivrar"
                    and args.get("repo") == "AgentRocko"
                    and action in {"github.comment_discussion", "github.comment_issue", "github.update_issue"}
                )

            with mock.patch(
                "agent_rocko.upstream_bugfix_contribution.upstream_action_needs_card",
                side_effect=_needs_card,
            ), mock.patch(
                "agent_rocko.orchestrator_levels.read_store",
                return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
            ):
                # P1-3: Ordinary Full Auto without standing grant must NOT auto-approve comment_issue.
                seen["fa_only_comment_issue"] = auth.authorize(comment_issue_inv)

                # Grant standing autonomy with user_chat: comment_issue now succeeds.
                auth.standing.grant(
                    UI_USER,
                    capsule_id=capsule_id,
                    grant_id="standing-for-revoke-check",
                    max_daily_effects=10,
                    max_effects_per_wake=10,
                    allowed_trigger_kinds=("schedule", "agent", "user_chat"),
                )
                standing_approval = auth.authorize(comment_issue_inv)
                seen["standing_before_msg_revoke"] = standing_approval

                # P1-2: _lifting_switch must return None for comment_issue/update_issue even in auto_draft.
                from agent_rocko.task_execution_authorization import _lifting_switch
                seen["lift_comment_issue"] = _lifting_switch(
                    "application.connectors.invoke.effects",
                    {"action": "github.comment_issue", "arguments": {"owner": "aivrar", "repo": "AgentRocko", "issue_number": 21, "body": "Test"}},
                )
                # P1-1: TaskApprovalRouter forwards guard_standing_preparation to execution authority.
                from agent_rocko.task_workspace_authorization import TaskApprovalRouter
                router = TaskApprovalRouter(None, None, auth)
                with router.guard_standing_preparation(comment_issue_inv, standing_approval):
                    seen["router_guard_ok"] = True

                # P1-1: Explicitly revoking the per-message grant immediately blocks fresh standing fallback,
                # saved standing revalidation, AND router.guard_standing_preparation!
                auth.revoke(UI_USER, capsule_id=capsule_id, request_id=request.request_id)
                seen["goal_after_msg_revoke"] = auth.authorize(goal_inv)
                try:
                    auth.authorize(comment_issue_inv, previous=standing_approval)
                    seen["reval_after_msg_revoke"] = "unexpected"
                except MediatedToolGrantRefused:
                    seen["reval_after_msg_revoke"] = "refused"
                try:
                    with router.guard_standing_preparation(comment_issue_inv, standing_approval):
                        seen["guard_after_msg_revoke"] = "unexpected"
                except MediatedToolGrantRefused:
                    seen["guard_after_msg_revoke"] = "refused"
            return "done"

        stack = _Wave21Stack(self, on_execute=on_execute)
        stack.harness_runtime.resource_governor.lease_duration_ns = 30_000_000_000_000
        stack.fabric._application_services = stack.registry
        holder["stack"] = stack
        prompt = "Full auto with explicit revocation test."
        req_id = "req-um-revoke-check-1"
        res = stack.fabric.chat(
            capsule_id="rocko",
            request_id=req_id,
            prompt=prompt,
            prepare_task=lambda lease: stack.authority.grant(
                UI_USER,
                capsule_id="rocko",
                request_id=req_id,
                prompt=prompt,
                options={"mode": "full_auto", "max_effects": 4},
                execution_lease=lease,
            ),
        )
        self.assertEqual(res["status"], "completed")
        self.assertIsNone(seen["fa_only_comment_issue"])
        self.assertIsNone(seen["lift_comment_issue"])
        self.assertTrue(seen["router_guard_ok"])
        self.assertIsNotNone(seen["standing_before_msg_revoke"])
        self.assertIsNone(seen["goal_after_msg_revoke"])
        self.assertEqual(seen["reval_after_msg_revoke"], "refused")
        self.assertEqual(seen["guard_after_msg_revoke"], "refused")

    def test_standing_wake_limits_expand_tool_budget_and_preserve_replay(self) -> None:
        from agent_rocko.task_execution_authorization import STANDING_WAKE_LIMITS

        holder: dict[str, _Wave21Stack] = {}
        seen: dict[str, object] = {}

        def on_execute(request) -> str:
            stack = holder["stack"]
            capsule = stack.fabric._chat_capsule("sub-budget")
            op_id, _, _ = stack.fabric._chat_tool_operation_ids("sub-budget", request.request_id)
            graph = stack.fabric._operation_authority(op_id)
            policy_events = [
                ev for ev in graph.event_store.read_stream(graph.stream_id)
                if ev.event_type == "mediated_model_turn.context_policy"
            ]
            seen[request.request_id] = policy_events[0].payload.get("run_limits") if policy_events else None
            seen[f"short_{request.request_id}"] = stack.authority.standing_wake_limits(
                capsule,
                request.request_id,
                lease_duration_ns=300 * 1_000_000_000,
            )
            return "ok"

        stack = _Wave21Stack(self, on_execute=on_execute)
        stack.harness_runtime.resource_governor.lease_duration_ns = 1800 * 1_000_000_000
        stack.fabric._application_services = stack.registry
        holder["stack"] = stack
        stack.create_sub("sub-budget")

        # 1. Without a standing grant, mailbox wake stays on historical 8 turns / 64 tool calls.
        stack.fabric.enqueue_message(
            message_id="wake-budget-nogrant",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-budget",
            message_type="assignment",
            visibility="summary",
            payload={"step": "no_grant"},
            deadline_at_ns=None,
            command_id="cmd-wake-budget-nogrant",
        )
        res1 = stack.wake.run_once(capsule_id="sub-budget")["sub-budget"]
        self.assertEqual(res1["status"], "completed")
        req1 = res1["request_id"]
        self.assertEqual(seen[req1]["max_turns"], 8)
        self.assertEqual(seen[req1]["max_total_tool_calls"], 64)

        # 2. With an active matching standing grant, mailbox wake receives STANDING_WAKE_LIMITS (24 turns / 128 tool calls).
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-budget",
            grant_id="grant-budget-1",
            max_daily_effects=24,
            max_effects_per_wake=24,
            allowed_trigger_kinds=("agent", "schedule"),
        )
        stack.fabric.enqueue_message(
            message_id="wake-budget-granted",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-budget",
            message_type="assignment",
            visibility="summary",
            payload={"step": "with_grant"},
            deadline_at_ns=None,
            command_id="cmd-wake-budget-granted",
        )
        res2 = stack.wake.run_once(capsule_id="sub-budget")["sub-budget"]
        self.assertEqual(res2["status"], "completed")
        req2 = res2["request_id"]
        self.assertEqual(seen[req2]["max_turns"], STANDING_WAKE_LIMITS["max_turns"])
        self.assertEqual(seen[req2]["max_total_tool_calls"], STANDING_WAKE_LIMITS["max_total_tool_calls"])
        self.assertEqual(seen[f"short_{req2}"], {})

        # 3. After revoking the grant, replay preserves the admitted profile for req2 and never resizes req1.
        stack.authority.standing.revoke(LOCAL_USER, capsule_id="sub-budget", grant_id="grant-budget-1")
        capsule = stack.fabric._chat_capsule("sub-budget")
        self.assertEqual(
            stack.authority.standing_wake_limits(capsule, req2, lease_duration_ns=1800 * 1_000_000_000),
            STANDING_WAKE_LIMITS,
        )
        self.assertEqual(
            stack.authority.standing_wake_limits(capsule, req1, lease_duration_ns=1800 * 1_000_000_000),
            {},
        )


if __name__ == "__main__":
    unittest.main()
