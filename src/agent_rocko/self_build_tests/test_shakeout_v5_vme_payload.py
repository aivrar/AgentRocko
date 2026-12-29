"""Shakeout v5 Bug 4: VME projects/timeline 49152 UTF-8 byte payload limit at discovery 143."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceRegistry,
    load_application_service_catalog,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from agent_rocko.global_work_scheduler import GlobalScheduledWork, GlobalWorkGraph
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore, MAX_HARNESS_EVENT_PAYLOAD_BYTES
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import (
    MediatedApplicationServiceCatalog,
    _all_tool_projections,
    _tool_definition,
)
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import (
    TOOL_DISCOVERY_SCHEMA_VERSIONS,
    MediatedToolApproval,
    MediatedToolApprovalRequired,
    MediatedToolExecutionError,
    MediatedToolInvocation,
    _routing_sha256,
)
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelRoute
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.structured_application_inputs import (
    VME_LARGE_PAYLOAD_BYTES,
    VME_LARGE_PAYLOAD_DISCOVERY,
    structured_payload_limit,
)


REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG_PATH = REPO_ROOT / "config" / "product" / "application-services.json"


def _status(capability_id: str) -> ApplicationCapabilityStatus:
    return ApplicationCapabilityStatus(
        capability_id, "available", "ready", "verified", True, reason="stand-in"
    )


def _exact_byte_payload(action: str, target_utf8_bytes: int, *, fill_char: str = "a") -> dict:
    """Build a valid VME payload whose compact canonical JSON is exact target_utf8_bytes."""
    base = {"action": action, "note": ""}
    overhead = len(json.dumps(base, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    remaining = target_utf8_bytes - overhead
    char_bytes = len(fill_char.encode("utf-8"))
    count = remaining // char_bytes
    pad = remaining - count * char_bytes
    payload = {"action": action, "note": (fill_char * count) + ("x" * pad)}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    assert len(encoded) == target_utf8_bytes, (len(encoded), target_utf8_bytes)
    return payload


def _build_vme_harness(tmp: Path, *, discovery_version: int = 143):
    defs = {d.capability_id: d for d in load_application_service_catalog(CATALOG_PATH)}
    received: list[tuple[str, dict]] = []

    def handler_for(cap_id: str):
        def _handle(_ctx, payload):
            received.append((cap_id, dict(payload)))
            return {"ok": True, "capability_id": cap_id, "action": payload.get("action")}
        return _handle

    caps = ("vme.projects", "vme.timeline", "vme.render")
    app_registry = ApplicationServiceRegistry()
    for cap in caps:
        app_registry.register(defs[cap], handler_for(cap), lambda c=cap: _status(c))
    app_registry.freeze()

    tool_registry = MediatedToolRegistry()
    MediatedApplicationServiceCatalog(
        registry=app_registry,
        principal_id="capsule/creative-studio",
        allowed_capability_ids=tuple(sorted(caps)),
        discovery_version=discovery_version,
    ).register_into(tool_registry)
    tool_registry.seal()

    policy = default_harness_routing_policy()
    if discovery_version == 142:
        policy = replace(policy, version="2.167.0")
    route = ModelRoute("openai", "http://127.0.0.1:8080/v1", "test-model", "local_only")
    binding = policy.bind("chat", route, core_system_prompt="vme test")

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
        operation_id="op-vme-1",
        resource_broker=broker,
    )
    now_ns = time.time_ns()
    work_item = GlobalScheduledWork(
        request=GlobalResourceRequest(
            schema_version=1,
            request_id="req-vme-1",
            operation_id="op-vme-1",
            workload_id="wl-vme-1",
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
    op_graph.create(
        GlobalWorkGraph(1, "graph-vme-1", 1, (work_item,)),
        owner_capsule_id="capsule/creative-studio",
        created_at_ns=now_ns,
        command_id="cmd-create-vme-1",
    )
    admitted = op_graph.admit_ready(
        expected_operation_revision=1,
        now_ns=now_ns,
        command_id="cmd-admit-vme-1",
    )
    workload = admitted.snapshot.workloads[0]
    op_graph.transition_workload(
        workload.workload_id,
        "running",
        expected_operation_revision=admitted.snapshot.revision,
        expected_workload_attempt=workload.attempt,
        observed_at_ns=now_ns + 1,
        command_id="cmd-run-vme-1",
    )
    workspace = tmp / "ws"
    workspace.mkdir(exist_ok=True)
    executor = MediatedToolExecutor(
        tool_registry,
        op_graph,
        broker,
        workspace_root=workspace,
    )

    def make_invocation(invocation_id: str, tool_id: str, payload: dict) -> MediatedToolInvocation:
        schema = tool_registry.schema(tool_id, binding)
        return MediatedToolInvocation(
            invocation_id=invocation_id,
            operation_id="op-vme-1",
            workload_id="wl-vme-1",
            workload_attempt=workload.attempt,
            tool_id=tool_id,
            tool_version=schema["version"],
            arguments={"payload": payload},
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
        received=received,
        now_ns=now_ns,
        make_invocation=make_invocation,
    )


class ShakeoutV5VmePayloadTests(unittest.TestCase):
    def test_discovery_143_and_policy_2_168_0_gating(self):
        self.assertEqual(VME_LARGE_PAYLOAD_DISCOVERY, 143)
        self.assertEqual(VME_LARGE_PAYLOAD_BYTES, 49152)
        self.assertIn(143, TOOL_DISCOVERY_SCHEMA_VERSIONS)
        self.assertGreaterEqual(max(TOOL_DISCOVERY_SCHEMA_VERSIONS), 143)

        policy = default_harness_routing_policy()
        self.assertEqual(policy.policy_id, "agent-rocko.default")
        self.assertEqual(policy.version, "2.170.0")
        route = ModelRoute("openai", "http://127.0.0.1:8080/v1", "test-model", "local_only")
        self.assertEqual(tool_discovery_version_for_binding(policy.bind("chat", route, core_system_prompt="x")), 145)
        v144_policy = replace(policy, version="2.169.0")
        self.assertEqual(tool_discovery_version_for_binding(v144_policy.bind("chat", route, core_system_prompt="x")), 144)
        v143_policy = replace(policy, version="2.168.0")
        self.assertEqual(tool_discovery_version_for_binding(v143_policy.bind("chat", route, core_system_prompt="x")), 143)
        old_policy = replace(policy, version="2.167.0")
        self.assertEqual(tool_discovery_version_for_binding(old_policy.bind("chat", route, core_system_prompt="x")), 142)

    def test_structured_payload_limit_and_schema_description_agreement(self):
        for cap in ("vme.projects", "vme.timeline"):
            for effect in ("external_effect", "read_only"):
                self.assertEqual(structured_payload_limit(cap, effect, discovery_version=143), 49152)
                self.assertEqual(structured_payload_limit(cap, effect, discovery_version=142), 4096)
                self.assertEqual(structured_payload_limit(cap, effect, discovery_version=72), 4096)
                self.assertEqual(structured_payload_limit(cap, effect, discovery_version=0), 4096)

        for other in ("vme.render", "vme.audio", "vme.beats", "vme.production", "comfy.manage"):
            for effect in ("external_effect", "read_only"):
                self.assertEqual(structured_payload_limit(other, effect, discovery_version=143), 4096)
        self.assertEqual(structured_payload_limit("orchestrators.read", "read_only", discovery_version=143), 32768)
        self.assertEqual(structured_payload_limit("self_build.manage", "external_effect", discovery_version=143), 32768)
        self.assertEqual(structured_payload_limit("connectors.invoke", "external_effect", discovery_version=143), 32768)

        defs = {d.capability_id: d for d in load_application_service_catalog(CATALOG_PATH)}
        all_ids = tuple(sorted(defs))
        for cap in ("vme.projects", "vme.timeline"):
            pre_143 = _tool_definition(defs[cap], discovery_version=143)
            self.assertEqual(pre_143.argument_schema["properties"]["payload_json"]["maxLength"], 49152)
            self.assertIn("49152 UTF-8 bytes", pre_143.argument_schema["properties"]["payload_json"]["description"])
            pre_142 = _tool_definition(defs[cap], discovery_version=142)
            self.assertEqual(pre_142.argument_schema["properties"]["payload_json"]["maxLength"], 4096)

            projs_143 = _all_tool_projections(defs[cap], all_ids, "capsule/creative-studio", discovery_version=143)
            self.assertEqual({t.tool_id for t, _, _ in projs_143}, {f"application.{cap}", f"application.{cap}.observe"})
            for tool, _, _ in projs_143:
                payload_desc = tool.argument_schema["properties"]["payload"]["description"]
                self.assertIn("49152 serialized UTF-8 bytes", payload_desc)
                self.assertIn("49152 serialized UTF-8 bytes", tool.description)

    def test_discovery_142_and_other_capabilities_stay_byte_identical(self):
        defs = list(load_application_service_catalog(CATALOG_PATH))
        all_ids = tuple(sorted(d.capability_id for d in defs))
        changed_ids = set()
        for defn in defs:
            p142 = _all_tool_projections(defn, all_ids, "capsule/creative-studio", discovery_version=142)
            p143 = _all_tool_projections(defn, all_ids, "capsule/creative-studio", discovery_version=143)
            map_142 = {tool.tool_id: tool.as_dict() for tool, _, _ in p142}
            map_143 = {tool.tool_id: tool.as_dict() for tool, _, _ in p143}
            self.assertEqual(set(map_142), set(map_143))
            for tool_id in map_142:
                if map_142[tool_id] != map_143[tool_id]:
                    changed_ids.add(tool_id)
        self.assertEqual(
            changed_ids,
            {
                "application.vme.projects",
                "application.vme.projects.observe",
                "application.vme.timeline",
                "application.vme.timeline.observe",
            },
        )

    def test_real_events_save_9000_and_near_limit_49152_vme_payloads(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            h = _build_vme_harness(Path(td), discovery_version=143)

            # 1. ~9,000-byte Showcase v5 scale timeline effect payload -> approval card + approve + execute.
            payload_9k = _exact_byte_payload("apply", 9000)
            inv_9k = h.make_invocation("inv-vme-9k", "application.vme.timeline", payload_9k)
            with self.assertRaises(MediatedToolApprovalRequired):
                h.executor.execute(inv_9k, h.binding)
            h.executor.approve(
                inv_9k,
                h.binding,
                MediatedToolApproval(
                    approval_id="appr-9k",
                    invocation_sha256=inv_9k.invocation_sha256,
                    approved_by="operator",
                    granted_at_ns=h.now_ns,
                    expires_at_ns=h.now_ns + 60_000_000_000,
                ),
            )
            outcome_9k = h.executor.execute(inv_9k, h.binding)
            self.assertEqual(outcome_9k.receipt.status, "succeeded")
            self.assertEqual(outcome_9k.result["result"]["action"], "apply")

            # 2. Exact 49,152-byte UTF-8 payloads (both ASCII and multibyte) save as real events under 64 KiB cap.
            cases = [
                ("inv-proj-49152-ascii", "application.vme.projects", "create", True, "a"),
                ("inv-tl-49152-utf8", "application.vme.timeline", "apply", True, "\u4e2d"),
                ("inv-proj-obs-49152", "application.vme.projects.observe", "production_preview", False, "b"),
                ("inv-tl-obs-49152", "application.vme.timeline.observe", "preview", False, "\u4e2d"),
            ]
            for inv_id, tool_id, action, needs_approval, fill_char in cases:
                with self.subTest(tool_id=tool_id, fill=repr(fill_char)):
                    payload = _exact_byte_payload(action, 49152, fill_char=fill_char)
                    inv = h.make_invocation(inv_id, tool_id, payload)
                    if needs_approval:
                        with self.assertRaises(MediatedToolApprovalRequired):
                            h.executor.execute(inv, h.binding)
                        h.executor.approve(
                            inv,
                            h.binding,
                            MediatedToolApproval(
                                approval_id=f"appr-{inv_id}",
                                invocation_sha256=inv.invocation_sha256,
                                approved_by="operator",
                                granted_at_ns=h.now_ns,
                                expires_at_ns=h.now_ns + 60_000_000_000,
                            ),
                        )
                    outcome = h.executor.execute(inv, h.binding)
                    self.assertEqual(outcome.receipt.status, "succeeded")
                    events = h.executor.events_for_invocation(inv_id)
                    for event in events:
                        encoded_event = json.dumps(
                            event.payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                        ).encode("utf-8")
                        self.assertLessEqual(len(encoded_event), MAX_HARNESS_EVENT_PAYLOAD_BYTES)

    def test_over_limit_ascii_and_multibyte_refused_before_card_or_prepared_event(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            h = _build_vme_harness(Path(td), discovery_version=143)
            # ASCII 49,153 bytes AND multibyte 54,000 bytes (only ~18,000 chars < 49,152 chars!).
            over_ascii = _exact_byte_payload("apply", 49153, fill_char="a")
            over_utf8 = _exact_byte_payload("apply", 54000, fill_char="\u4e2d")
            self.assertLess(len(json.dumps(over_utf8, ensure_ascii=False, separators=(",", ":"))), 49152)

            for name, tool_id, payload in (
                ("ascii-timeline", "application.vme.timeline", over_ascii),
                ("utf8-timeline", "application.vme.timeline", over_utf8),
                ("utf8-projects", "application.vme.projects", _exact_byte_payload("create", 49155, fill_char="\u4e2d")),
                ("utf8-observe", "application.vme.timeline.observe", _exact_byte_payload("preview", 49155, fill_char="\u4e2d")),
            ):
                with self.subTest(case=name):
                    inv = h.make_invocation(f"inv-over-{name}", tool_id, payload)
                    # Direct authority validation refuses before any event at all.
                    with self.assertRaisesRegex(ValueError, "49152 UTF-8 bytes"):
                        h.executor.validate_invocation_authority(inv, h.binding)
                    self.assertEqual(h.executor.events_for_invocation(inv.invocation_id), ())

                    # Direct handler call also enforces the exact same UTF-8 byte limit.
                    entry = h.registry.resolve(inv.tool_id, inv.tool_version)
                    with self.assertRaisesRegex(ValueError, "49152 UTF-8 bytes"):
                        entry.handler(SimpleNamespace(cancellation=None), {"payload": payload})

                    # Executor refuses in clear words without creating an approval card or prepared event.
                    with self.assertRaises(MediatedToolExecutionError) as ctx:
                        h.executor.execute(inv, h.binding)
                    self.assertEqual(ctx.exception.code, "invalid_arguments")
                    self.assertIn("49152 UTF-8 bytes", ctx.exception.failure_detail)
                    event_types = [e.event_type for e in h.executor.events_for_invocation(inv.invocation_id)]
                    self.assertNotIn("mediated_tool.approval_required", event_types)
                    self.assertNotIn("mediated_tool.prepared", event_types)
                    self.assertEqual(h.received, [])

            # Non-VME capability (vme.render) remains capped at 4096 at discovery 143.
            render_5k = _exact_byte_payload("capabilities", 5000)
            inv_render = h.make_invocation("inv-render-5k", "application.vme.render", render_5k)
            with self.assertRaisesRegex(ValueError, "limit is 4096"):
                h.executor.validate_invocation_authority(inv_render, h.binding)

        # Discovery 142 remains capped at 4096 for VME projects/timeline.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            h142 = _build_vme_harness(Path(td), discovery_version=142)
            inv_142 = h142.make_invocation("inv-142-9k", "application.vme.timeline", _exact_byte_payload("apply", 9000))
            with self.assertRaisesRegex(ValueError, "limit is 4096"):
                h142.executor.validate_invocation_authority(inv_142, h142.binding)


if __name__ == "__main__":
    unittest.main()
