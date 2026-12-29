"""Scoped Full Auto creative workflow delegation and fail-closed security invariants."""
from __future__ import annotations

from dataclasses import replace
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceContext,
    ApplicationServiceRegistry,
    load_application_service_catalog,
)
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import (
    default_mediated_tool_registry,
    tool_discovery_version_for_binding,
)
from agent_rocko.mediated_tool_contracts import MediatedToolGrantRefused
from agent_rocko.model_provider import ModelRoute
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from agent_rocko.workflow_creative_effects import (
    CREATIVE_EFFECT_ALLOWED_CAPABILITY_IDS,
    CREATIVE_EFFECT_CAPABILITY_IDS,
    CREATIVE_EFFECT_PHASE,
    CREATIVE_EFFECT_ROLE_ID,
    CREATIVE_EFFECT_SKILL_ID,
    CREATIVE_EFFECT_TOOL_IDS,
    FORBIDDEN_CREATIVE_WORKER_AUTHORITIES,
    permitted_creative_actions,
)
from . import test_orchestration_workflow as workflows
from . import test_task_execution_authorization as permissions
from .test_workflow_task_requirements import create_from_user


def _route() -> ModelRoute:
    return ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model")


def _service_registry(
    capability_ids: tuple[str, ...], calls: list[tuple[str, dict]]
) -> ApplicationServiceRegistry:
    catalog = {item.capability_id: item for item in load_application_service_catalog()}
    registry = ApplicationServiceRegistry()
    for capability_id in capability_ids:
        definition = catalog[capability_id]
        registry.declare(definition)

        def make_handler(cap_id: str):
            def handler(context: ApplicationServiceContext, payload):
                calls.append((cap_id, dict(payload)))
                return {"ok": True, "capability_id": cap_id, "action": payload.get("action")}

            return handler

        def make_status(cap_id: str):
            def status():
                return ApplicationCapabilityStatus(
                    cap_id,
                    "available",
                    "ready",
                    "verified",
                    True,
                    observed_at_unix_ns=time.time_ns(),
                )

            return status

        registry.bind(capability_id, make_handler(capability_id), make_status(capability_id))
    registry.freeze()
    return registry


def _setup_creative_scenario(
    tmp_path,
    *,
    worker_capabilities: tuple[str, ...] = (
        "tts.synthesize",
        "tts.manage",
        "apps.read",
        "apps.actions",
        "comfy.manage",
        "vme.audio",
    ),
    service_capabilities: tuple[str, ...] | None = None,
    use_stage_kind: bool = False,
    omit_phase_with_stage_kind: bool = False,
):
    calls: list[tuple[str, dict]] = []
    services = _service_registry(
        service_capabilities or worker_capabilities,
        calls,
    )
    scenario = workflows._Scenario(tmp_path, mode="approved")
    scenario.fabric.prepare_self_index(services)
    scenario.fabric.create_capsule(
        capsule_id="creative-worker",
        parent_capsule_id="rocko",
        capsule_kind="worker",
        origin="delegated",
        name="Creative Worker",
        objective="Execute bounded creative workflow effects.",
        isolation_level="logical",
        capability_ids=worker_capabilities,
        project_ids=(),
        can_create_children=False,
        max_descendant_depth=0,
        command_id="create-creative-worker",
        model_route_ref="model-route:worker",
    )
    worker_spec: dict = {
        "workload_id": "wa",
        "capsule_id": "creative-worker",
        "role": "worker",
        "prompt": "Run the requested bounded creative task and return exact receipts.",
        "depends_on": [],
        "max_output_tokens": 512,
    }
    if use_stage_kind:
        worker_spec["stage_kind"] = "creative_effect"
        if not omit_phase_with_stage_kind:
            worker_spec["routing_phase"] = CREATIVE_EFFECT_PHASE
    else:
        worker_spec["routing_phase"] = CREATIVE_EFFECT_PHASE

    reviewer_spec = next(
        dict(row) for row in scenario.workloads if row["workload_id"] == "ra"
    )
    reviewer_spec["depends_on"] = ["wa"]
    scenario.workloads = [reviewer_spec, worker_spec]
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = TaskExecutionAuthorization(runtime)
    scenario.fabric.task_execution_authority = authority
    return scenario, runtime, authority, calls


def test_default_policy_version_and_creative_effect_role_boundaries():
    policy = default_harness_routing_policy()
    assert policy.version == "2.170.0"

    chat = policy.bind("chat", _route(), core_system_prompt="Immutable core")
    assert tool_discovery_version_for_binding(chat) == 145
    assert tool_discovery_version_for_binding(replace(chat, policy_version="2.169.0")) == 144

    # Default recursive roles remain strictly observe-only.
    recursive_role = policy.role_map["orchestrator.recursive"]
    assert "application.service.invoke" not in recursive_role.authorities
    assert "creative.effect" not in recursive_role.authorities

    app_worker_role = policy.role_map["worker.application-service"]
    assert "application.service.invoke" not in app_worker_role.authorities
    assert "creative.effect" not in app_worker_role.authorities

    for observer_role_id in (
        "worker.tts-observer",
        "worker.omni-comfy-observer",
        "worker.vme-media-observer",
        "worker.creator-orchestrator",
    ):
        observer_role = policy.role_map[observer_role_id]
        assert "application.service.invoke" not in observer_role.authorities
        assert "creative.effect" not in observer_role.authorities

    # Explicit opt-in creative-effect role & phase exist with bounded authorities.
    assert CREATIVE_EFFECT_ROLE_ID in policy.role_map
    assert CREATIVE_EFFECT_PHASE in policy.phase_map
    assert CREATIVE_EFFECT_SKILL_ID in policy.skill_map

    creative_binding = policy.bind(
        CREATIVE_EFFECT_PHASE, _route(), core_system_prompt="Immutable core"
    )
    assert creative_binding.role.role_id == CREATIVE_EFFECT_ROLE_ID
    authorities = set(creative_binding.role.authorities)
    assert {
        "application.service.invoke",
        "application.service.read",
        "creative.effect",
        "media.read",
        "omni.observe",
        "tool.invoke",
        "tts.observe",
    } <= authorities

    # Strictly excluded non-creative / escalation authorities.
    assert FORBIDDEN_CREATIVE_WORKER_AUTHORITIES.isdisjoint(authorities)
    assert "workspace.task.effect" not in authorities
    assert "repository.read" not in authorities
    assert "repository.candidate.write" not in authorities
    assert "repository.candidate.execute" not in authorities
    assert "publication.execute" not in authorities
    assert "orchestration.coordinate" not in authorities
    assert "worker.delegate" not in authorities


def test_default_recursive_roles_reject_external_creative_effects():
    calls: list[tuple[str, dict]] = []
    services = _service_registry(
        ("tts.synthesize", "tts.manage", "apps.read", "apps.actions", "omni.generate", "vme.audio"),
        calls,
    )
    policy = default_harness_routing_policy()
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule/worker-default",
        discovery_version=145,
    )
    registry = default_mediated_tool_registry(
        application_tool_catalog=catalog,
        discovery_version=145,
    )

    for phase in ("operation.orchestration.worker", "operation.application-service.worker"):
        binding = policy.bind(phase, _route(), core_system_prompt="Immutable core")
        manifest = registry.manifest(binding)
        visible_ids = {row["tool_id"] for row in manifest["tools"]}
        # Zero creative effect tools exposed to default observe-only recursive roles.
        assert CREATIVE_EFFECT_TOOL_IDS.isdisjoint(visible_ids), (phase, visible_ids)
        assert all(row["approval_required"] is False for row in manifest["tools"])
        for effect_tool in ("application.tts.synthesize", "application.apps.actions", "application.omni.generate"):
            with pytest.raises(Exception, match="not visible"):
                registry.schema(effect_tool, binding)


def test_creative_effect_manifest_strips_non_creative_capabilities(tmp_path):
    scenario, _runtime, _authority, _calls = _setup_creative_scenario(
        tmp_path,
        worker_capabilities=(
            "tts.synthesize",
            "apps.read",
            "apps.actions",
            "workspaces.manage",
            "self_build.manage",
            "publications.manage",
            "orchestrators.manage",
            "components.manage",
            "storage.manage",
        ),
        service_capabilities=(
            "tts.synthesize",
            "apps.read",
            "apps.actions",
            "workspaces.manage",
            "self_build.manage",
            "publications.manage",
            "orchestrators.manage",
            "components.manage",
            "storage.manage",
        ),
    )
    capsule = scenario.fabric._retained_capsule("creative-worker")
    binding = scenario.fabric._recursive_routing_binding(
        capsule, CREATIVE_EFFECT_PHASE, "worker", provider=scenario.worker
    )
    _registry, manifest = scenario.fabric._recursive_tool_manifest(capsule, binding)
    visible_ids = {row["tool_id"] for row in manifest["tools"]}

    # Allowed creative/app tools are present.
    assert "application.tts.synthesize" in visible_ids
    assert "application.apps.actions" in visible_ids
    assert "application.apps.read" in visible_ids

    # Non-creative capabilities are strictly stripped even if on the capsule.
    for forbidden in (
        "application.workspaces.manage",
        "application.self_build.manage",
        "application.self_build.manage.effects",
        "application.publications.manage",
        "application.orchestrators.manage",
        "application.components.manage",
        "application.storage.manage",
        "application.storage.manage.effects",
    ):
        assert forbidden not in visible_ids

    # A capsule with zero creative capabilities fails closed on operation.creative-effect.worker.
    scenario.fabric.create_capsule(
        capsule_id="non-creative-worker",
        parent_capsule_id="rocko",
        capsule_kind="worker",
        origin="delegated",
        name="Non-Creative Worker",
        objective="Workspace only.",
        isolation_level="logical",
        capability_ids=("workspaces.manage",),
        project_ids=(),
        can_create_children=False,
        max_descendant_depth=0,
        command_id="create-non-creative-worker",
    )
    non_creative = scenario.fabric._retained_capsule("non-creative-worker")
    with pytest.raises(PermissionError, match="creative"):
        scenario.fabric._recursive_routing_binding(
            non_creative, CREATIVE_EFFECT_PHASE, "worker", provider=scenario.worker
        )
    permissions._clear(scenario.broker)


def test_stage_kind_validation_rules(tmp_path):
    scenario, _runtime, _authority, _calls = _setup_creative_scenario(tmp_path)
    reviewer_spec = next(
        dict(row) for row in scenario.workloads if row["workload_id"] == "ra"
    )

    # Reject unknown stage_kind.
    with pytest.raises(ValueError, match="stage_kind"):
        scenario.fabric._normalize_workload_specs(
            [
                {
                    "workload_id": "wa",
                    "capsule_id": "creative-worker",
                    "role": "worker",
                    "routing_phase": CREATIVE_EFFECT_PHASE,
                    "stage_kind": "unrestricted",
                    "prompt": "Nope.",
                    "depends_on": [],
                    "max_output_tokens": 256,
                },
                reviewer_spec,
            ]
        )

    # Reject stage_kind="creative_effect" paired with a conflicting routing_phase.
    with pytest.raises(ValueError, match="routing_phase"):
        scenario.fabric._normalize_workload_specs(
            [
                {
                    "workload_id": "wa",
                    "capsule_id": "creative-worker",
                    "role": "worker",
                    "routing_phase": "operation.application-service.worker",
                    "stage_kind": "creative_effect",
                    "prompt": "Nope.",
                    "depends_on": [],
                    "max_output_tokens": 256,
                },
                reviewer_spec,
            ]
        )

    # Reject stage_kind="creative_effect" on a reviewer.
    with pytest.raises(ValueError, match="role 'worker'"):
        scenario.fabric._normalize_workload_specs(
            [
                {
                    "workload_id": "wa",
                    "capsule_id": "creative-worker",
                    "role": "worker",
                    "routing_phase": "operation.reasoning.worker",
                    "prompt": "Reason.",
                    "depends_on": [],
                    "max_output_tokens": 256,
                },
                {
                    **reviewer_spec,
                    "routing_phase": CREATIVE_EFFECT_PHASE,
                    "stage_kind": "creative_effect",
                },
            ]
        )

    # stage_kind="creative_effect" with omitted routing_phase normalizes cleanly.
    normalized = scenario.fabric._normalize_workload_specs(
        [
            {
                "workload_id": "wa",
                "capsule_id": "creative-worker",
                "role": "worker",
                "stage_kind": "creative_effect",
                "prompt": "Generate audio.",
                "depends_on": [],
                "max_output_tokens": 256,
            },
            reviewer_spec,
        ]
    )
    wa = next(row for row in normalized if row["workload_id"] == "wa")
    assert wa["routing_phase"] == CREATIVE_EFFECT_PHASE
    assert wa["stage_kind"] == "creative_effect"
    permissions._clear(scenario.broker)


@pytest.mark.parametrize("grant_mode", ["none", "approval_guided", "no_continuation"])
def test_creative_effect_workflow_fails_closed_without_active_full_auto_grant(
    tmp_path, grant_mode
):
    scenario, runtime, authority, calls = _setup_creative_scenario(
        tmp_path, use_stage_kind=True, omit_phase_with_stage_kind=True
    )
    if grant_mode == "approval_guided":
        authority.grant(
            permissions.USER,
            capsule_id="rocko",
            request_id="requirements-user",
            prompt=permissions.PROMPT,
            options={"mode": "approval_guided", "max_effects": 0},
        )
    if grant_mode == "no_continuation":
        with pytest.raises(PermissionError, match="Full Auto"):
            scenario.controller.create(
                workflow_id=scenario.workflow_id,
                owner_capsule_id="rocko",
                workloads=scenario.workloads,
                policy={"max_workers": 2},
                command_id="no-grant-create",
            )
    else:
        with pytest.raises(PermissionError, match="Full Auto"):
            create_from_user(scenario, runtime, permissions.PROMPT)

    # Standalone non-workflow create_operation also fails closed.
    with pytest.raises(PermissionError, match="Full Auto"):
        scenario.fabric.create_operation(
            operation_id="standalone-creative-op",
            owner_capsule_id="rocko",
            workloads=scenario.workloads,
            attached_client_ids=(),
            command_id="standalone-creative-cmd",
        )

    assert not scenario.worker.requests
    assert not calls
    permissions._clear(scenario.broker)


def test_creative_effect_workflow_executes_and_shares_parent_max_effects_counter(
    tmp_path,
):
    scenario, runtime, authority, calls = _setup_creative_scenario(
        tmp_path, use_stage_kind=True, omit_phase_with_stage_kind=True
    )
    authority.grant(
        permissions.USER,
        capsule_id="rocko",
        request_id="requirements-user",
        prompt=permissions.PROMPT,
        options={"mode": "full_auto", "max_effects": 2},
    )
    create_from_user(scenario, runtime, permissions.PROMPT)
    saved_workloads = scenario.controller._journal(scenario.workflow_id).snapshot()["config"]["original_workloads"]
    wa_saved = next(row for row in saved_workloads if row["workload_id"] == "wa")
    assert wa_saved["routing_phase"] == CREATIVE_EFFECT_PHASE
    assert wa_saved["stage_kind"] == "creative_effect"
    scenario.workloads = saved_workloads

    original = scenario.worker.execute
    turn = 0
    tool_results: list[dict] = []

    def execute(request, **kwargs):
        nonlocal turn
        turn += 1
        if turn == 1:
            # First promote schemas for tts.synthesize and apps.actions via tool.schema.
            result = original(request, **kwargs)
            return replace(
                result,
                content="",
                tool_calls=(
                    ModelToolCall("schema-tts", "tool_schema", {"tool_id": "application.tts.synthesize"}),
                    ModelToolCall("schema-apps", "tool_schema", {"tool_id": "application.apps.actions"}),
                ),
                finish_reason="tool_calls",
            )
        if turn == 2:
            # Invoke 1st creative effect (tts.synthesize submit) + 2nd creative effect (apps.actions invoke).
            result = original(request, **kwargs)
            return replace(
                result,
                content="",
                tool_calls=(
                    ModelToolCall(
                        "call-tts-1",
                        "application_tts_synthesize",
                        {"payload": {"action": "submit", "text": "Hello from creative worker"}},
                    ),
                    ModelToolCall(
                        "call-apps-2",
                        "application_apps_actions",
                        {"payload": {"action": "invoke", "app_id": "rocko-motion-studio", "tool": "render"}},
                    ),
                ),
                finish_reason="tool_calls",
            )
        if turn == 3:
            # 3rd effect must be refused because parent's shared max_effects=2 is now exhausted!
            for message in request.messages:
                if message.role == "tool":
                    tool_results.append(json.loads(message.content))
            result = original(request, **kwargs)
            return replace(
                result,
                content="",
                tool_calls=(
                    ModelToolCall(
                        "call-tts-3-over-limit",
                        "application_tts_synthesize",
                        {"payload": {"action": "submit", "text": "Should exceed max_effects"}},
                    ),
                ),
                finish_reason="tool_calls",
            )
        # Capture the limit-reached rejection and finish cleanly.
        for message in request.messages:
            if message.role == "tool":
                tool_results.append(json.loads(message.content))
        return original(request, **kwargs)

    scenario.worker.execute = execute
    result = scenario.run()
    assert result["status"] == "accepted", (result.get("reason"), result)

    # Exactly 2 service calls succeeded; the 3rd over-limit call never touched the service!
    assert len(calls) == 2
    assert calls[0] == ("tts.synthesize", {"action": "submit", "text": "Hello from creative worker"})
    assert calls[1] == ("apps.actions", {"action": "invoke", "app_id": "rocko-motion-studio", "tool": "render"})

    # The parent user's exact Full Auto grant counter reflects the 2 shared effects.
    grant_status = authority.status(permissions.USER, capsule_id="rocko")["grants"][0]
    assert grant_status["max_effects"] == 2
    assert grant_status["effects_used"] == 2
    assert grant_status["state"] == "exhausted"

    # The 3rd call returned an explicit action-limit rejection to the worker.
    assert any(
        "Automatic action limit reached" in json.dumps(item)
        for item in tool_results
    )

    # Creating a follow-up creative workflow on the same exhausted grant now fails closed!
    config = scenario.controller._journal(scenario.workflow_id).snapshot()["config"]
    root = runtime.delivery.journal.validate_workflow(config)
    with pytest.raises(PermissionError, match="max_effects|no automatic actions remaining"):
        scenario.controller.create(
            workflow_id="creative-followup-exhausted",
            owner_capsule_id="rocko",
            workloads=scenario.workloads,
            policy={"max_workers": 2},
            command_id="creative-followup-create",
            _continuation={"root_id": root["root_id"]},
        )
    permissions._clear(scenario.broker)


@pytest.mark.parametrize("failure_kind", ["revoked", "expired"])
def test_creative_effect_workflow_fails_closed_after_revocation_or_expiry(
    tmp_path, monkeypatch, failure_kind
):
    scenario, runtime, authority, calls = _setup_creative_scenario(tmp_path)
    authority.grant(
        permissions.USER,
        capsule_id="rocko",
        request_id="requirements-user",
        prompt=permissions.PROMPT,
        options={"mode": "full_auto", "max_effects": 3},
    )
    create_from_user(scenario, runtime, permissions.PROMPT)

    if failure_kind == "revoked":
        authority.revoke(
            permissions.USER, capsule_id="rocko", request_id="requirements-user"
        )
    else:
        grant_row = authority.status(permissions.USER, capsule_id="rocko")["grants"][0]
        expired_ns = grant_row["expires_at_ms"] * 1_000_000 + 10_000_000
        monkeypatch.setattr(
            "agent_rocko.workflow_creative_effects.time",
            SimpleNamespace(time_ns=lambda: expired_ns),
        )

    result = scenario.run()
    assert result["status"] == "blocked", result
    assert not scenario.worker.requests
    assert not calls
    permissions._clear(scenario.broker)


def test_creative_effect_worker_blocks_install_delete_and_runtime_stop_even_with_never_asks(
    tmp_path, monkeypatch
):
    # Even if Full Auto never_asks is set in Settings, worker.creative-effect MUST still block
    # install, remove/delete, and runtime-wide stop/unload actions!
    monkeypatch.setattr(
        "agent_rocko.task_execution_authorization.FULL_AUTO_SWITCHES_AT_START",
        frozenset({"never_asks", "runtime_stops"}),
    )
    scenario, runtime, authority, calls = _setup_creative_scenario(tmp_path)
    authority.grant(
        permissions.USER,
        capsule_id="rocko",
        request_id="requirements-user",
        prompt=permissions.PROMPT,
        options={"mode": "full_auto", "max_effects": 5},
    )
    create_from_user(scenario, runtime, permissions.PROMPT)

    original = scenario.worker.execute
    turn = 0
    tool_outputs: list[str] = []

    def execute(request, **kwargs):
        nonlocal turn
        turn += 1
        if turn == 1:
            result = original(request, **kwargs)
            return replace(
                result,
                content="",
                tool_calls=(
                    ModelToolCall("s1", "tool_schema", {"tool_id": "application.apps.actions"}),
                    ModelToolCall("s2", "tool_schema", {"tool_id": "application.tts.manage"}),
                    ModelToolCall("s3", "tool_schema", {"tool_id": "application.comfy.manage"}),
                ),
                finish_reason="tool_calls",
            )
        if turn == 2:
            result = original(request, **kwargs)
            return replace(
                result,
                content="",
                tool_calls=(
                    ModelToolCall(
                        "bad-install",
                        "application_apps_actions",
                        {"payload": {"action": "install", "app_id": "x"}},
                    ),
                    ModelToolCall(
                        "bad-remove",
                        "application_apps_actions",
                        {"payload": {"action": "remove", "app_id": "x"}},
                    ),
                    ModelToolCall(
                        "bad-unload",
                        "application_tts_manage",
                        {"payload": {"action": "unload", "worker_id": "w1"}},
                    ),
                    ModelToolCall(
                        "bad-stop",
                        "application_comfy_manage",
                        {"payload": {"action": "stop", "instance_id": "i1"}},
                    ),
                ),
                finish_reason="tool_calls",
            )
        for message in request.messages:
            if message.role == "tool":
                tool_outputs.append(message.content)
        return original(request, **kwargs)

    scenario.worker.execute = execute
    result = scenario.run()
    assert result["status"] == "accepted", (result.get("reason"), result)

    # NONE of the install/remove/unload/stop actions reached any service handler!
    assert calls == []
    assert authority.status(permissions.USER, capsule_id="rocko")["grants"][0]["effects_used"] == 0
    assert any("outside bounded creative-effect worker scope" in body for body in tool_outputs)
    permissions._clear(scenario.broker)


def test_creative_effect_worker_inherits_exact_parent_policy_version():
    # Policy 85 predates Rocko Apps (added in 86); policy 86 predates start_job/promote_artifact (added in 87).
    assert permitted_creative_actions("application.apps.actions", 85) == frozenset()
    assert permitted_creative_actions("application.apps.actions", 86) == frozenset(
        {"invoke", "preflight", "install_preview"}
    )
    assert {"invoke", "preflight", "install_preview", "start_job", "cancel_job", "promote_artifact"} <= (
        permitted_creative_actions("application.apps.actions", 87)
    )
    # Disallowed actions are never permitted under any policy version.
    for version in (1, 86, 87):
        assert "stop" not in permitted_creative_actions("application.comfy.manage", version)
        assert "unload" not in permitted_creative_actions("application.tts.manage", version)
        assert "install" not in permitted_creative_actions("application.apps.actions", version)
        assert "remove" not in permitted_creative_actions("application.apps.actions", version)
        assert permitted_creative_actions("application.workspaces.manage", version) == frozenset()
        assert permitted_creative_actions("application.self_build.manage.effects", version) == frozenset()
        assert permitted_creative_actions("application.orchestrators.manage", version) == frozenset()
