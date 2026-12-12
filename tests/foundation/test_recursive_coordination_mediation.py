"""Exercise real catalog, tool execution, nested return and outer model receipts."""

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import threading
import time

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
from agent_rocko.harness_event_store import operation_stream_id, session_stream_id
from agent_rocko.harness_routing import (
    HarnessPhaseRoute, HarnessRoleProfile, HarnessRoutingPolicy, HarnessSkill,
    default_harness_routing_policy,
)
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import OWNER_COORDINATION_TOOL_IDS
# Source216: the coordination a recursive catalog offers; start_change stays the chat owner's own.
from agent_rocko.mediated_tool_contracts import RECURSIVE_COORDINATION_TOOL_IDS as COORDINATION_TOOL_IDS
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from agent_rocko.model_provider import ModelToolCall

from .test_mediated_application_services import _specialist_service, _chat_binding
from .test_nested_workflow import _NestedScenario
from .test_notification_mediated_admission import _Host
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


PHASE = "operation.orchestration.worker"
LEGACY_POLICY_SHA = "a5d3f67f82feef68ef3f188d9ca0b974881b136a7b0215b7c16e5f5fa06f0089"


def _legacy_policy():
    # Captured from retained source02, independently verified against the original
    # policy hash. Renaming today's policy cannot reconstruct historical profiles.
    data = json.loads((Path(__file__).parents[1] / 'fixtures/harness-routing-policy-2.3.json').read_text())
    legacy = HarnessRoutingPolicy(
        policy_id=data['policy_id'], version=data['version'],
        roles=tuple(HarnessRoleProfile(**{
            **row, 'authorities':tuple(row['authorities']),
            'allowed_skills':tuple(row['allowed_skills']),
        }) for row in data['roles']),
        skills=tuple(HarnessSkill(**{
            **row, 'allowed_roles':tuple(row['allowed_roles']),
            'required_authorities':tuple(row['required_authorities']),
            'incompatible_skills':tuple(row['incompatible_skills']),
        }) for row in data['skills']),
        phase_routes=tuple(HarnessPhaseRoute(**{
            **row, 'skill_ids':tuple(row['skill_ids']),
        }) for row in data['phase_routes']),
    )
    assert legacy.policy_sha256 == LEGACY_POLICY_SHA
    return legacy


def test_current_projection_has_only_documented_legacy_deltas():
    services = _specialist_service("orchestrators.manage", [])
    legacy = default_mediated_tool_registry(application_tool_catalog=
        application_service_tool_catalog(services, principal_id="capsule/rocko"))
    # The old checksum was not a Canvas change: this fixture has no Canvas tool.
    # Retained installed217 definitions reproduce its exact original fingerprint.
    # Current code added approved memory saving and changed workflow create and run help.
    # Pin those differences explicitly; this does not migrate old in-flight runs.
    historical = json.loads((Path(__file__).parents[1] /
        "fixtures/legacy-coordination-catalog-v1.json").read_text())
    encoded = json.dumps(historical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == "be0e32f393c89ce231614c3d926e64f17f4f8155307deaead9b9542c68c858e3"
    old = {row["tool_id"]: row for row in historical}
    actual = {name: entry.definition.as_dict() for name, entry in legacy._entries.items()}
    assert set(actual) == set(old) | {"application.orchestrators.memory_save"}
    for name, original in old.items():
        changed = {key for key in set(original) | set(actual[name]) if original.get(key) != actual[name].get(key)}
        assert changed == ({"description", "implementation_sha256"}
                           if name in {"application.orchestrators.create_workflow",
                                       "application.orchestrators.run_workflow"} else set())
    memory = actual["application.orchestrators.memory_save"]
    assert memory["effect"] == "external_effect" and memory["approval_required"] is True
    assert memory["required_authorities"] == ["application.service.invoke", "application.service.read", "tool.invoke"]
    assert legacy.catalog_sha256 == "2bdc4bcb87c68e247a272480fe604fefadec50bb0afb4d310dd401e599cfd531"
    assert legacy.resolve("application.orchestrators.create", "1.0.0").definition.definition_sha256 == (
        "b907cd96e9fd7efef1846355a0a38263bccb4bda2a6df16ca3fd50d889d7f987")
    current = default_harness_routing_policy()
    # Versioned lead guidance changed after the legacy fixture was captured.
    # Later creative work added exactly these read-only observations. Pin the
    # delta explicitly instead of overlooking future permission changes.
    prior_role = _legacy_policy().role_map["orchestrator.primary"]
    current_role = current.role_map["orchestrator.primary"]
    assert set(current_role.authorities) - set(prior_role.authorities) == {
        "media.read", "omni.observe", "tts.observe"}
    assert set(current_role.allowed_skills) - set(prior_role.allowed_skills) == {
        "engineering.upstream-bugfix-pr", "omni-comfy.observe", "tts.observe", "vme-media.observe"}
    assert replace(current_role, version=prior_role.version,
                   instructions=prior_role.instructions,
                   authorities=tuple(a for a in current_role.authorities if a in prior_role.authorities),
                   allowed_skills=tuple(s for s in current_role.allowed_skills if s in prior_role.allowed_skills)) == prior_role
    recursive = default_mediated_tool_registry(application_tool_catalog=
        application_service_tool_catalog(services, principal_id="capsule/director",
                                        recursive_coordination=True))
    binding = current.bind(PHASE, _chat_binding().route, core_system_prompt="Core")
    assert "application.service.invoke" not in binding.role.authorities
    visible = recursive.manifest(binding)["tools"]
    assert {t["tool_id"] for t in visible if t["effect"] == "coordination"} == COORDINATION_TOOL_IDS
    assert not OWNER_COORDINATION_TOOL_IDS & {t["tool_id"] for t in visible}  # Source216: owner-only.
    assert not any(t["approval_required"] for t in visible)
    for name in COORDINATION_TOOL_IDS:
        definition = recursive.resolve(name, "1.1.0").definition
        assert definition.required_authorities == (
            "application.service.read", "orchestration.coordinate", "tool.invoke")
        with pytest.raises(ValueError, match="coordination"):
            replace(definition, version="1.0.0", argument_schema=definition.as_dict()["argument_schema"])
        with pytest.raises(ValueError, match="coordination"):
            replace(definition, tool_id="application.orchestrators.manage",
                    argument_schema=definition.as_dict()["argument_schema"])
    for phase in ("operation.application-service.worker", "operation.repository-analysis.reviewer"):
        observer = current.bind(phase, binding.route, core_system_prompt="Core")
        assert not any(t["effect"] == "coordination" for t in recursive.manifest(observer)["tools"])
    assert COORDINATION_TOOL_IDS.issubset({t["tool_id"] for t in legacy.manifest(_chat_binding())["tools"]})


class _MediatedNested(_NestedScenario):
    def __init__(self, tmp_path, **kwargs):
        self.steps = 0
        self.catalog_page = None
        super().__init__(tmp_path, **kwargs)

    @staticmethod
    def _spec(name, capsule, role, dependencies=None):
        value = _NestedScenario._spec(name, capsule, role, dependencies)
        if name == "parent":
            value["routing_phase"] = PHASE
        return value

    def _capsule(self, *args, **kwargs):
        # The real fabric catalog must exist before the parent plan preflight.
        if not self.fabric._application_services:
            self.fabric.reconcile_capabilities(self.registry, refresh_source=False)
        return super()._capsule(*args, **kwargs)

    def _worker(self, request, **kwargs):
        document = _payload(request)
        if document["assignment"]["workload_id"] != "parent":
            return super()._worker(request, **kwargs)
        self.inputs.append(request)
        if self.steps == 6:
            self.calls["continuation"] += 1
            assert self.runtime.completion("child-workflow")["status"] == "accepted"
            assert self.runtime.workflow_owner_released("parent-workflow")
            assert self.controller.read("parent-workflow")["outputs"] == {}
            return self._result(request, "NESTED-42", kwargs)
        step = self.steps
        if step == 0:
            self.calls["parent"] += 1
            name, arguments = "tool_catalog_page", {"query": "orchestrators", "limit": 64}
        elif step in (1, 2):
            if step == 1:
                self.catalog_page = json.loads(next(m.content for m in request.messages if m.role == "tool"))
            kind = "worker" if step == 1 else "reviewer"
            name = "application_orchestrators_create"
            arguments = {"capsule_id": "nested-" + kind, "capsule_kind": kind,
                         "name": kind, "objective": "Bounded exact nested evidence",
                         "capability_ids": [], "model_route_ref": "model-route:" + kind,
                         "command_id": "dynamic-create-" + kind}
        elif step == 3:
            name = "application_orchestrators_create_workflow"
            arguments = {"workflow_id": "child-workflow", "command_id": "dynamic-create-child",
                "workloads": [self._spec("child", "nested-worker", "worker"),
                              self._spec("child-review", "nested-reviewer", "reviewer", ["child"])],
                "policy": {"max_workers": 1, "max_repair_rounds": 0, "task_list_requested": False}}
        elif step == 4:
            name, arguments = "application_orchestrators_run_workflow", {
                "workflow_id": "child-workflow", "run_id": "dynamic-run-child"}
        else:
            self.steps += 1
            return self._result(request, "Child launched; result is pending.", kwargs)
        self.steps += 1
        calls = [ModelToolCall("step-" + str(step), name, arguments)]
        if step == 0:
            # Discover the three schemas together, within the real turn budget.
            # The catalog page contains summaries, not permission to call them.
            calls.extend(ModelToolCall("discover-" + action, "tool_schema",
                {"tool_id": "application.orchestrators." + action})
                for action in ("create", "create_workflow", "run_workflow"))
        executor = _ToolExecutor((("Bounded coordination step", (
            *calls,)),))
        executor.route = self.worker.route
        return executor.execute(request, **kwargs)


def _artifact(fabric, reference):
    return json.loads(fabric.artifact_store.read(ImmutableHarnessArtifact(**dict(reference))))


def test_real_mediator_creates_team_waits_and_preserves_inner_outer_receipts(tmp_path):
    gate = threading.Event()
    scenario = _MediatedNested(tmp_path, child_gate=gate)
    try:
        scenario.start()
        assert scenario.child_started.wait(15), scenario.controller.read("parent-workflow")
        parent = scenario.controller.read("parent-workflow")
        assert parent["status"] == "waiting_children" and parent["outputs"] == {}
        assert scenario.calls["parent-review"] == scenario.calls["continuation"] == 0
        operation_id = parent["current_operation_id"]
        authority = scenario.fabric._operation_authority(operation_id)
        state = next(w for w in authority.snapshot().workloads if w.workload_id == "parent")
        assert scenario.broker.lease_view(state.lease_id).status == "released"
        assert scenario.runtime.workflow_owner_released("parent-workflow")
        catalog_text = json.dumps(scenario.catalog_page)
        for name in COORDINATION_TOOL_IDS:
            assert name in catalog_text
        assert "application.orchestrators.manage" not in catalog_text
        assert not any(name in catalog_text for name in OWNER_COORDINATION_TOOL_IDS)  # Source216: owner-only.
        assert "application.orchestrators.update_session_instructions" not in catalog_text
        events = scenario.fabric.event_store.read_stream(authority.stream_id)
        prepared = [e.payload["invocation"] for e in events if e.event_type == "mediated_tool.prepared"]
        assert [i["tool_id"] for i in prepared if i["tool_id"] != "tool.schema"] == ["tool.catalog_page",
            "application.orchestrators.create", "application.orchestrators.create",
            "application.orchestrators.create_workflow", "application.orchestrators.run_workflow"]
        advertised = {tool["tool_id"]: tool["version"]
                      for tool in scenario.catalog_page["result"]["tools"]}
        assert COORDINATION_TOOL_IDS.issubset(advertised)
        assert all(i["tool_version"] == advertised[i["tool_id"]]
                   for i in prepared if i["tool_id"] in COORDINATION_TOOL_IDS)
        completed, = [e for e in events if e.event_type == "mediated_model_turn.completed"]
        inner = _artifact(scenario.fabric, completed.payload["outcome_artifact"])
        capsule = scenario.fabric._chat_capsule("nested-parent")
        outer_events = scenario.fabric.event_store.read_stream(operation_stream_id(capsule.session, operation_id))
        outer, = [e.payload["result"] for e in outer_events if e.event_type == "recursive.model.completed"]
        assert outer["request_id"].startswith("recursive/")
        assert inner["final_result"]["request_id"].startswith("model-turn-")
        assert outer == {**inner["final_result"], "request_id": outer["request_id"]}
        artifact_before = hashlib.sha256(json.dumps(inner, sort_keys=True).encode()).hexdigest()
        gate.set()
        assert scenario.done()["state"] == "delivered", scenario.controller.read("parent-workflow")
        assert scenario.controller.read("parent-workflow")["outputs"]["parent"]["nested_return"]
        assert scenario.controller.read("parent-workflow")["task_list"] is None
        assert scenario.calls["parent"] == scenario.calls["continuation"] == scenario.calls["parent-review"] == 1
        assert len(scenario.main.requests) == 1
        assert hashlib.sha256(json.dumps(_artifact(scenario.fabric, completed.payload["outcome_artifact"]),
                                         sort_keys=True).encode()).hexdigest() == artifact_before
        before = scenario.calls.copy()
        assert scenario.controller.run(workflow_id="parent-workflow", run_id="read-terminal")["status"] == "accepted"
        assert scenario.calls == before
    finally:
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_new_phase_denies_capsules_without_exact_coordination_grant(tmp_path):
    scenario = _MediatedNested(tmp_path)
    capsule = scenario.fabric._chat_capsule("nested-parent")
    before = scenario.broker.snapshot()["next_fencing_token"]
    for change in (
        {"capsule_kind": "worker"}, {"can_create_children": False, "max_descendant_depth": 0},
        {"capability_ids": ("orchestrators.read",)},
    ):
        narrowed = replace(capsule, **change)
        with pytest.raises(PermissionError, match="authorized sub-orchestrator"):
            scenario.fabric._recursive_routing_binding(narrowed, PHASE, "worker", provider=scenario.worker)
    assert scenario.steps == 0 and scenario.broker.snapshot()["next_fencing_token"] == before


def test_pinned_legacy_master_requires_explicit_rebind_before_ordinary_notification(tmp_path, monkeypatch):
    # Source214 triage: idle agents now move to a routing update by themselves, on a notification too. This test is
    # about the explicit path, so it uses the saved setting that keeps the press, as the preflight tests do.
    monkeypatch.setenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", "1")
    worker = _ToolExecutor((("Legacy answer", ()), ("Completed workflow received", ())))
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    runtime = fabric.harness.runtime
    current = runtime.routing_policy
    runtime.routing_policy = _legacy_policy()
    fabric.chat(capsule_id="rocko", request_id="legacy-chat", prompt="Keep this exact history.")
    capsule = fabric._chat_capsule("rocko")
    before = runtime.store.read_stream(session_stream_id(capsule.session))
    catalog_before = fabric._chat_application_catalog(capsule)
    runtime.routing_policy = current
    host = _Host(fabric, worker)
    arguments = {"capsule_id": "rocko", "notice": host.notice, "validate_notice": host.validate}
    with pytest.raises(ModelHarnessRuntimeError, match="routing policy"):
        fabric.notify(**arguments)
    assert len(worker.requests) == 1
    assert fabric.capsule_routing_policy_status(capsule_id="rocko")["rebind_allowed"]
    fabric.rebind_capsule_routing_policy(capsule_id="rocko",
        expected_previous_policy_sha256=LEGACY_POLICY_SHA,
        command_id="explicit-upgrade", observed_at_ns=time.time_ns())
    assert runtime.store.read_stream(session_stream_id(capsule.session))[:len(before)] == before
    assert fabric._chat_application_catalog(capsule) == catalog_before
    result = fabric.notify(**arguments)
    assert result["status"] == "completed" and result["result"]["content"] == "Completed workflow received"
    assert result["result"]["request_id"] == host.notice.request_id
    replay = fabric.notify(**arguments)
    assert replay["replayed"] and replay["result"] == result["result"]
    assert len(worker.requests) == 2
    _clear(broker)


def test_outer_translation_does_not_accept_a_substituted_inner_provider_identity(tmp_path):
    worker = _ToolExecutor((("Read exact health", (ModelToolCall(
        "health", "application_system_health", {"payload": {}}),)),
        ("This answer has a substituted identity", ())))
    execute = worker.execute

    def substituted(request, **kwargs):
        result = execute(request, **kwargs)
        return result if result.tool_calls else replace(result, request_id="unrelated-request")

    worker.execute = substituted
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    workloads = []
    for role in ("worker", "reviewer"):
        fabric.create_capsule(capsule_id=role, parent_capsule_id="rocko", capsule_kind=role,
            origin="delegated", name=role, objective="Bounded identity rejection test",
            isolation_level="logical", project_ids=(),
            capability_ids=("system.health",) if role == "worker" else (),
            can_create_children=False, max_descendant_depth=0, command_id="create-" + role)
        workloads.append({"workload_id": role, "capsule_id": role, "role": role,
            "routing_phase": "operation.application-service.worker" if role == "worker"
                             else "operation.repository-analysis.reviewer",
            "prompt": "Read exact health" if role == "worker" else "Review exact evidence",
            "depends_on": [] if role == "worker" else ["worker"], "max_output_tokens": 256})
    fabric.create_operation(operation_id="substituted", owner_capsule_id="rocko",
        workloads=workloads, attached_client_ids=(), command_id="create-substituted")
    result = fabric.run_operation(operation_id="substituted", run_id="run-substituted", max_workers=1)
    assert result["supervisor_status"] == "failed" and result["outputs"] == {}
    assert len(worker.requests) == 2 and len(calls) == 1
    assert fabric.harness.runtime.reviewer.requests == []
    events = fabric.event_store.read_stream(fabric._operation_authority("substituted").stream_id)
    assert not any(e.event_type == "mediated_model_turn.completed" for e in events)
    replay = fabric.run_operation(operation_id="substituted", run_id="read-substituted", max_workers=1)
    assert replay["supervisor_status"] == "failed"
    assert len(worker.requests) == 2 and len(calls) == 1
    _clear(broker)
