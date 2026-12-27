"""Shakeout v5 Bug 1: application.comfy.manage explicit dry_run=true read path."""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceRegistry,
    load_application_service_catalog,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_model_bindings import ComfyModelBindings
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from agent_rocko.global_work_scheduler import GlobalScheduledWork, GlobalWorkGraph
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import MediatedApplicationServiceCatalog
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import (
    MEDIATED_TOOL_SCHEMA_VERSION,
    MediatedToolApproval,
    MediatedToolApprovalRequired,
    MediatedToolExecutionError,
    MediatedToolIndeterminate,
    MediatedToolInvocation,
    MediatedToolPermissionDenied,
    _routing_sha256,
)
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelRoute
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector


REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG_PATH = REPO_ROOT / "config" / "product" / "application-services.json"


def _service_status(capability_id: str) -> ApplicationCapabilityStatus:
    return ApplicationCapabilityStatus(
        capability_id, "available", "ready", "verified", True, reason="stand-in"
    )


def _build_harness(
    tmp: Path,
    *,
    discovery_version: int = 143,
    manage_handler=None,
    workflows_handler=None,
    task_approval_authority=None,
):
    defs = {
        defn.capability_id: defn
        for defn in load_application_service_catalog(CATALOG_PATH)
    }
    calls: list[dict] = []

    def default_manage(_ctx, payload):
        calls.append(dict(payload))
        return {"status": "planned", "action": payload.get("action"), "dry_run": payload.get("dry_run")}

    def default_workflows(_ctx, payload):
        calls.append({"workflows": dict(payload)})
        return {"status": "ok"}

    app_registry = ApplicationServiceRegistry()
    app_registry.register(
        defs["comfy.manage"],
        manage_handler or default_manage,
        lambda: _service_status("comfy.manage"),
    )
    app_registry.register(
        defs["comfy.workflows"],
        workflows_handler or default_workflows,
        lambda: _service_status("comfy.workflows"),
    )
    app_registry.freeze()

    tool_registry = MediatedToolRegistry()
    MediatedApplicationServiceCatalog(
        registry=app_registry,
        principal_id="capsule/creative-studio",
        allowed_capability_ids=("comfy.manage", "comfy.workflows"),
        discovery_version=discovery_version,
    ).register_into(tool_registry)
    tool_registry.seal()

    policy = default_harness_routing_policy()
    route = ModelRoute("openai", "http://127.0.0.1:8080/v1", "test-model", "local_only")
    binding = policy.bind("chat", route, core_system_prompt="test prompt")
    if discovery_version == 143:
        from dataclasses import replace as _replace
        assert tool_discovery_version_for_binding(_replace(binding, policy_version="2.168.0")) == 143

    event_store = HarnessEventStore(tmp / "events.sqlite3")
    artifact_store = ImmutableHarnessArtifactStore(tmp / "artifacts")
    budget = ResourceBudget(
        total=ResourceVector(4000, 8 * 1024**3, 8, 1024**3, 1024**3, {}),
        interactive_reserve=ResourceVector(500, 512 * 1024**2, 1, 1024**2, 1024**2, {}),
        recovery_reserve=ResourceVector(500, 512 * 1024**2, 1, 1024**2, 1024**2, {}),
    )
    broker = GlobalResourceBroker(tmp / "broker.sqlite3", budget)
    session = SessionIdentity(1, "agent_rocko", "test-build", "inst-1", "sess-1")
    op_graph = DurableOperationGraphAuthority(
        event_store,
        artifact_store,
        session=session,
        operation_id="op-comfy-1",
        resource_broker=broker,
    )
    now_ns = time.time_ns()
    work_item = GlobalScheduledWork(
        request=GlobalResourceRequest(
            schema_version=1,
            request_id="req-1",
            operation_id="op-comfy-1",
            workload_id="wl-1",
            workload_kind="chat",
            owner_instance_id="capsule/creative-studio",
            admission_class=AdmissionClass("interactive"),
            requested=ResourceVector(500, 256 * 1024**2, 1, 0, 0, {}),
            submitted_at_ns=now_ns,
            lease_duration_ns=600_000_000_000,
            priority=1,
            preemptible=False,
        )
    )
    graph = GlobalWorkGraph(1, "graph-1", 1, (work_item,))
    op_graph.create(
        graph,
        owner_capsule_id="capsule/creative-studio",
        created_at_ns=now_ns,
        command_id="cmd-create-1",
    )
    admitted = op_graph.admit_ready(
        expected_operation_revision=1,
        now_ns=now_ns,
        command_id="cmd-admit-1",
    )
    workload = admitted.snapshot.workloads[0]
    op_graph.transition_workload(
        workload.workload_id,
        "running",
        expected_operation_revision=admitted.snapshot.revision,
        expected_workload_attempt=workload.attempt,
        observed_at_ns=now_ns + 1,
        command_id="cmd-run-1",
    )
    workspace = tmp / "ws"
    workspace.mkdir(exist_ok=True)
    executor = MediatedToolExecutor(
        tool_registry,
        op_graph,
        broker,
        workspace_root=workspace,
        task_approval_authority=task_approval_authority,
    )

    def make_invocation(invocation_id: str, tool_id: str, arguments: dict) -> MediatedToolInvocation:
        schema = tool_registry.schema(tool_id, binding)
        return MediatedToolInvocation(
            invocation_id=invocation_id,
            operation_id="op-comfy-1",
            workload_id="wl-1",
            workload_attempt=workload.attempt,
            tool_id=tool_id,
            tool_version=schema["version"],
            arguments=arguments,
            routing_receipt_sha256=_routing_sha256(binding),
            role_id=binding.role.role_id,
            selected_skill_ids=tuple(sorted(s.skill_id for s in binding.selected_skills)),
            lease_id=workload.lease_id,
            fencing_token=workload.fencing_token,
            created_at_ns=now_ns + 1_000,
        )

    return SimpleNamespace(
        executor=executor,
        registry=tool_registry,
        binding=binding,
        op_graph=op_graph,
        calls=calls,
        now_ns=now_ns,
        make_invocation=make_invocation,
    )


class _TrackingReadOnlyAuthority:
    """Fails closed if authorize() or effect guards are touched; enforces read_only level."""

    def __init__(self, *, read_only_level: bool = True):
        self.authorize_calls = 0
        self.level_refusal_calls = 0
        self.guard_calls = 0
        self._read_only_level = read_only_level

    def authorize(self, invocation, previous=None):
        self.authorize_calls += 1
        return None

    def level_refusal(self, invocation):
        self.level_refusal_calls += 1
        return "Read only permission level refuses effects" if self._read_only_level else None

    def guard_effect_preparation(self):
        self.guard_calls += 1
        raise AssertionError("dry-run read path must not enter effect preparation guard")


class ShakeoutV5ComfyDryRunTests(unittest.TestCase):
    def test_start_and_model_bind_dry_run_true_take_read_path_without_card_or_grant(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            authority = _TrackingReadOnlyAuthority(read_only_level=True)
            h = _build_harness(Path(td), discovery_version=143, task_approval_authority=authority)

            # Definition itself stays approval_required=True.
            schema = h.registry.schema("application.comfy.manage", h.binding)
            self.assertIs(schema["approval_required"], True)

            for idx, payload in enumerate(
                (
                    {
                        "action": "start",
                        "configuration": {"instance_id": "c1", "port": 8188, "vram_mode": "cpu"},
                        "dry_run": True,
                    },
                    {
                        "action": "model_bind",
                        "category": "vae",
                        "source": {"kind": "huggingface_file", "filename": "vae.safetensors"},
                        "dry_run": True,
                    },
                ),
                start=1,
            ):
                inv = h.make_invocation(f"inv-dry-{idx}", "application.comfy.manage", {"payload": payload})
                outcome = h.executor.execute(inv, h.binding)
                self.assertEqual(outcome.receipt.decision, "allow")
                self.assertIsNone(outcome.receipt.approval_id)
                self.assertFalse(outcome.receipt.replayed)
                self.assertEqual(outcome.result["result"]["status"], "planned")

                events = h.executor.events_for_invocation(inv.invocation_id)
                event_types = [e.event_type for e in events]
                self.assertEqual(event_types, ["mediated_tool.prepared", "mediated_tool.succeeded"])
                self.assertEqual(events[0].payload["decision"], "allow")
                self.assertIsNone(events[0].payload["approval_id"])

                # Replay returns saved receipt without re-running handler.
                count_before = len(h.calls)
                replayed = h.executor.execute(inv, h.binding)
                self.assertTrue(replayed.receipt.replayed)
                self.assertEqual(replayed.receipt.decision, "allow")
                self.assertIsNone(replayed.receipt.approval_id)
                self.assertEqual(len(h.calls), count_before)

            self.assertEqual(authority.authorize_calls, 0)
            self.assertEqual(authority.level_refusal_calls, 0)
            self.assertEqual(authority.guard_calls, 0)

    def test_legacy_payload_json_dry_run_true_takes_read_path(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            authority = _TrackingReadOnlyAuthority(read_only_level=True)
            h = _build_harness(Path(td), discovery_version=71, task_approval_authority=authority)
            raw = json.dumps({"action": "start", "configuration": {"instance_id": "c1", "port": 8188}, "dry_run": True})
            inv = h.make_invocation("inv-legacy-dry", "application.comfy.manage", {"payload_json": raw})
            outcome = h.executor.execute(inv, h.binding)
            self.assertEqual(outcome.receipt.decision, "allow")
            self.assertIsNone(outcome.receipt.approval_id)
            self.assertEqual(authority.authorize_calls, 0)

    def test_approve_refuses_comfy_dry_run_true(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            h = _build_harness(Path(td), discovery_version=143)
            for idx, action in enumerate(("start", "model_bind"), start=1):
                inv = h.make_invocation(
                    f"inv-refuse-approve-{idx}",
                    "application.comfy.manage",
                    {"payload": {"action": action, "dry_run": True}},
                )
                approval = MediatedToolApproval(
                    approval_id=f"appr-{idx}",
                    invocation_sha256=inv.invocation_sha256,
                    approved_by="operator",
                    granted_at_ns=h.now_ns,
                    expires_at_ns=h.now_ns + 60_000_000_000,
                )
                with self.assertRaisesRegex(MediatedToolPermissionDenied, "does not accept approval"):
                    h.executor.approve(inv, h.binding, approval)

    def test_omitted_false_non_boolean_unparsable_and_other_actions_still_ask(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            h = _build_harness(Path(td), discovery_version=143)
            still_asking = [
                ("omitted-start", "application.comfy.manage", {"payload": {"action": "start", "configuration": {"instance_id": "c1", "port": 8188}}}),
                ("omitted-bind", "application.comfy.manage", {"payload": {"action": "model_bind", "category": "vae", "source": {}}}),
                ("false-start", "application.comfy.manage", {"payload": {"action": "start", "dry_run": False}}),
                ("false-bind", "application.comfy.manage", {"payload": {"action": "model_bind", "dry_run": False}}),
                ("int-1-start", "application.comfy.manage", {"payload": {"action": "start", "dry_run": 1}}),
                ("str-true-start", "application.comfy.manage", {"payload": {"action": "start", "dry_run": "true"}}),
                ("none-bind", "application.comfy.manage", {"payload": {"action": "model_bind", "dry_run": None}}),
                ("list-bind", "application.comfy.manage", {"payload": {"action": "model_bind", "dry_run": [True]}}),
                ("stop-with-dry-run", "application.comfy.manage", {"payload": {"action": "stop", "instance_id": "c1", "dry_run": True}}),
                ("unbind-with-dry-run", "application.comfy.manage", {"payload": {"action": "model_unbind", "binding_id": "a" * 64, "dry_run": True}}),
                ("other-tool-start", "application.comfy.workflows", {"payload": {"action": "submit", "dry_run": True}}),
            ]
            for name, tool_id, arguments in still_asking:
                with self.subTest(case=name):
                    inv = h.make_invocation(f"inv-ask-{name}", tool_id, arguments)
                    with self.assertRaises(MediatedToolApprovalRequired):
                        h.executor.execute(inv, h.binding)
                    types = [e.event_type for e in h.executor.events_for_invocation(inv.invocation_id)]
                    self.assertEqual(types, ["mediated_tool.approval_required"])

        # Legacy unparsable / non-finite payload_json must never take the dry-run read path.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            h71 = _build_harness(Path(td), discovery_version=71)
            for idx, bad_raw in enumerate(
                ('{"action":"start","dry_run":true', '{"action":"start","dry_run":true,"x":NaN}'),
                start=1,
            ):
                inv = h71.make_invocation(f"inv-bad-{idx}", "application.comfy.manage", {"payload_json": bad_raw})
                with self.assertRaises(MediatedToolApprovalRequired):
                    h71.executor.execute(inv, h71.binding)

    def test_prepared_and_indeterminate_records_stay_consistent(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            h = _build_harness(Path(td), discovery_version=143)
            # Case 1: New dry_run=true prepared without approval, interrupted before terminal.
            inv = h.make_invocation(
                "inv-interrupted-dry",
                "application.comfy.manage",
                {"payload": {"action": "start", "dry_run": True}},
            )
            defn = h.registry.resolve(inv.tool_id, inv.tool_version).definition
            h.executor._append(
                inv,
                suffix="prepared",
                event_type="mediated_tool.prepared",
                payload={
                    "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                    "invocation": inv.as_dict(),
                    "invocation_sha256": inv.invocation_sha256,
                    "definition_sha256": defn.definition_sha256,
                    "catalog_sha256": h.registry.catalog_sha256,
                    "routing_receipt_sha256": inv.routing_receipt_sha256,
                    "decision": "allow",
                    "approval_id": None,
                },
            )
            with self.assertRaises(MediatedToolIndeterminate):
                h.executor.execute(inv, h.binding)
            receipt = h.executor.terminal_receipt(inv.invocation_id)
            self.assertIsNotNone(receipt)
            self.assertEqual(receipt.status, "indeterminate")
            self.assertEqual(receipt.decision, "allow")
            self.assertIsNone(receipt.approval_id)

            # Case 2: Legacy pre-fix dry_run=true approved + prepared, interrupted before terminal.
            legacy_inv = h.make_invocation(
                "inv-legacy-interrupted",
                "application.comfy.manage",
                {"payload": {"action": "start", "dry_run": True}},
            )
            legacy_approval = MediatedToolApproval(
                approval_id="legacy-appr-1",
                invocation_sha256=legacy_inv.invocation_sha256,
                approved_by="operator",
                granted_at_ns=h.now_ns,
                expires_at_ns=h.now_ns + 60_000_000_000,
            )
            h.executor._append(
                legacy_inv,
                suffix="approved",
                event_type="mediated_tool.approved",
                payload={
                    "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                    "invocation_sha256": legacy_inv.invocation_sha256,
                    "definition_sha256": defn.definition_sha256,
                    "catalog_sha256": h.registry.catalog_sha256,
                    "routing_receipt_sha256": legacy_inv.routing_receipt_sha256,
                    "approval": legacy_approval.as_dict(),
                },
            )
            h.executor._append(
                legacy_inv,
                suffix="prepared",
                event_type="mediated_tool.prepared",
                payload={
                    "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                    "invocation": legacy_inv.as_dict(),
                    "invocation_sha256": legacy_inv.invocation_sha256,
                    "definition_sha256": defn.definition_sha256,
                    "catalog_sha256": h.registry.catalog_sha256,
                    "routing_receipt_sha256": legacy_inv.routing_receipt_sha256,
                    "decision": "require_approval",
                    "approval_id": "legacy-appr-1",
                },
            )
            with self.assertRaises(MediatedToolIndeterminate):
                h.executor.execute(legacy_inv, h.binding)
            legacy_receipt = h.executor.terminal_receipt(legacy_inv.invocation_id)
            self.assertIsNotNone(legacy_receipt)
            self.assertEqual(legacy_receipt.status, "indeterminate")
            self.assertEqual(legacy_receipt.decision, "require_approval")
            self.assertEqual(legacy_receipt.approval_id, "legacy-appr-1")

            # Case 3: Inconsistent prepared event (require_approval with approval_id=None) fails closed.
            bad_inv = h.make_invocation(
                "inv-bad-prepared",
                "application.comfy.manage",
                {"payload": {"action": "start", "dry_run": True}},
            )
            h.executor._append(
                bad_inv,
                suffix="prepared",
                event_type="mediated_tool.prepared",
                payload={
                    "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                    "invocation": bad_inv.as_dict(),
                    "invocation_sha256": bad_inv.invocation_sha256,
                    "definition_sha256": defn.definition_sha256,
                    "catalog_sha256": h.registry.catalog_sha256,
                    "routing_receipt_sha256": bad_inv.routing_receipt_sha256,
                    "decision": "require_approval",
                    "approval_id": None,
                },
            )
            with self.assertRaisesRegex(MediatedToolIndeterminate, "approval does not match decision"):
                h.executor.execute(bad_inv, h.binding)

    def test_real_comfy_service_and_model_bindings_dry_run_mutate_nothing(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            hub_root = root / "hub"
            hub_root.mkdir()
            weight_file = hub_root / "test-vae.safetensors"
            weight_file.write_bytes(b"weights")
            digest = hashlib.sha256(b"weights").hexdigest()

            class _FakeHub:
                model_root = hub_root

                def resolve_downloaded_file(self, source, *, verify=True, check_active=lambda: None):
                    assert verify is False, "dry_run must not force full-file hash verification"
                    return weight_file

            state_root = root / "comfy-state"
            bindings = ComfyModelBindings(state_root, _FakeHub())

            source = {
                "kind": "huggingface_file",
                "repository_id": "org/model",
                "revision": "a" * 40,
                "filename": "test-vae.safetensors",
                "sha256": digest,
            }
            bind_result = bindings.bind("vae", source, dry_run=True)
            self.assertEqual(bind_result["status"], "planned")
            self.assertFalse(bind_result["verified"])
            self.assertFalse(state_root.exists(), "model_bind dry_run must not create state directories or links")

            # Real comfy_application_services manage() start dry_run=True on CPU mutates nothing.
            runtime_obj = ComfyWorkflowRuntime.__new__(ComfyWorkflowRuntime)
            svc_bindings = build_comfy_application_service_bindings(
                runtime_obj,
                model_bindings=bindings,
            )
            manage_fn = next(b.handler for b in svc_bindings if b.capability_id == "comfy.manage")
            ctx = SimpleNamespace(
                deadline_expired=lambda **_: False,
                cancelled=lambda: False,
                request_id="req-dry",
            )
            start_result = manage_fn(
                ctx,
                {
                    "action": "start",
                    "configuration": {"instance_id": "c-cpu", "port": 18388, "vram_mode": "cpu"},
                    "dry_run": True,
                },
            )
            self.assertEqual(start_result["status"], "planned")
            self.assertFalse(start_result["starts_process"])
            self.assertFalse(start_result["loads_weights"])

            svc_bind_result = manage_fn(
                ctx,
                {"action": "model_bind", "category": "vae", "source": source, "dry_run": True},
            )
            self.assertEqual(svc_bind_result["status"], "planned")
            self.assertFalse(state_root.exists())


if __name__ == "__main__":
    unittest.main()
