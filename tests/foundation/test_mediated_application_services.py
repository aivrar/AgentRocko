from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from types import MappingProxyType

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceDefinition,
    ApplicationServiceError,
    ApplicationServiceRegistry,
)
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import (
    UPSTREAM_READ_ACTIONS,
    application_service_tool_catalog,
    specialist_read_projection_inventory,
)
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext, _canonical_json
from agent_rocko.model_provider import ModelRoute


def test_fleet_release_rejects_malformed_envelopes_before_any_handler(tmp_path):
    calls = []
    services = _specialist_service('models.fleet', calls)
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko')
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    tool = registry.resolve('application.models.fleet.effects', '1.0.0')
    good = {'action':'route_release', 'instance_id':'owned-test', 'confirmed':True}
    # Same public validator used by the executor before approval. It must be pure.
    for payload in (good, {**good, 'idempotency_key':'caller-key'}):
        tool.validate_arguments({'payload_json':json.dumps(payload)})
    malformed = [
        {key:value for key,value in good.items() if key != 'instance_id'},
        {key:value for key,value in good.items() if key != 'confirmed'},
        {**good, 'confirmed':'true'}, {**good, 'idempotency_key':None},
        {**good, 'idempotency_key':True}, {**good, 'unexpected':1},
        {**good, 'confirmed':False}, {**good, 'instance_id':'bad\nidentity'},
        {**good, 'idempotency_key':'bad\nkey'},
    ]
    for payload in malformed:
        with pytest.raises(ValueError, match='No release was approved or executed'):
            tool.validate_arguments({'payload_json':json.dumps(payload)})
    assert calls == []


def test_self_build_large_payload_definition_matches_public_contract():
    from jsonschema import Draft202012Validator

    services = _specialist_service("self_build.manage", [])
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko",
    ))
    contract = json.loads((Path(__file__).resolve().parents[2] /
        "contracts/product/mediated-tool-definition.schema.json").read_text())
    validator = Draft202012Validator(contract)
    for tool_id in ("application.self_build.manage", "application.self_build.manage.effects"):
        validator.validate(registry.resolve(tool_id, "1.0.0").definition.as_dict())


@pytest.mark.parametrize("media_type,raw,encoding", [
    ("text/plain; charset=utf-8", b"Worker found 20 blocked engines.", "utf-8"),
    ("application/json", b'{"verdict":"approved"}', "utf-8"),
    ("application/octet-stream", b"binary data", "base64"),
    ("text/plain", b"\xff", "base64"),
])
def test_model_artifact_read_decodes_text_without_changing_service_receipt(tmp_path, media_type, raw, encoding):
    artifact_id = "sha256:" + "a" * 64
    original = {"artifact_id": artifact_id, "media_type": media_type,
                "content_encoding": "base64", "content": base64.b64encode(raw).decode("ascii")}
    calls = []
    services = ApplicationServiceRegistry()
    services.declare(ApplicationServiceDefinition("artifacts.content", "Read immutable bytes.", required_scopes=("artifacts:read",)))
    def read(context, payload):
        calls.append((context.principal.principal_id, dict(payload)))
        return original
    services.bind("artifacts.content", read, lambda: _status("artifacts.content"))
    services.freeze()
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko"
    ))
    tool = registry.resolve("application.artifacts.content", "1.0.0")
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="read-op", workload_id="read-work",
        invocation_id="call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    result = tool.handler(context, {"payload_json": json.dumps({"artifact_id": artifact_id})})["result"]
    assert tool.definition.approval_required is False
    assert result["content_encoding"] == encoding
    assert result["content"] == (raw.decode("utf-8") if encoding == "utf-8" else original["content"])
    assert original["content_encoding"] == "base64"
    assert calls == [("capsule/rocko", {"artifact_id": artifact_id})]


def test_typed_delegation_tools_use_existing_service_and_capsule_authority(tmp_path):
    calls = []
    services = _specialist_service("orchestrators.manage", calls)
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko")
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    assert catalog.summary()["approval_required_tool_count"] == 4
    assert registry.resolve("application.orchestrators.memory_save", "1.0.0").definition.approval_required
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="chat-op", workload_id="chat-work",
        invocation_id="call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    create = registry.resolve("application.orchestrators.create", "1.0.0")
    arguments = {
        "capsule_id": "scout", "capsule_kind": "sub_orchestrator",
        "name": "Scout", "objective": "Inspect available speech libraries.",
        "capability_ids": [], "command_id": "create-scout",
    }
    assert create.definition.approval_required is False
    assert create.definition.effect == "coordination"
    for invalid in (
        {**arguments, "capsule_kind": "orchestrator"}, {**arguments, "initial_state": {}},
        {**arguments, "capability_ids": ["application.service.read", "tool.invoke"]},
        {**arguments, "parent_capsule_id": "someone-else"},
    ):
        with pytest.raises(ValueError):
            create.definition.validate_arguments(invalid)
    create.handler(context, MappingProxyType(create.definition.validate_arguments(arguments)))
    assert create.definition.argument_schema["properties"]["capability_ids"]["items"]["enum"] == ("orchestrators.manage",)
    assert calls[-1]["principal_id"] == "capsule/rocko"
    assert calls[-1]["payload"] == {
        **arguments, "action": "create", "origin": "delegated", "isolation_level": "logical", "parent_capsule_id": "rocko",
        "project_ids": [], "can_create_children": False, "max_descendant_depth": 0,
    }
    child = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/scout", allowed_capability_ids=()
    ))
    assert not any(item["tool_id"].startswith("application.orchestrators.") for item in child.manifest(_chat_binding())["tools"])


def test_typed_task_list_and_run_preserve_nested_workloads_and_action(tmp_path):
    calls = []
    services = _specialist_service("orchestrators.manage", calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko"
    ))
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="chat-op", workload_id="chat-work",
        invocation_id="call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    workloads = [
        {"workload_id": "check", "capsule_id": "scout", "role": "worker",
         "routing_phase": "operation.application-service.worker", "prompt": "Read components availability.",
         "depends_on": [], "max_output_tokens": 800},
        {"workload_id": "review", "capsule_id": "reviewer", "role": "reviewer",
         "routing_phase": "operation.repository-analysis.reviewer", "prompt": "Review supplied evidence.",
         "depends_on": ["check"], "max_output_tokens": 400},
    ]
    plan = registry.resolve("application.orchestrators.create_operation", "1.0.0")
    args = {"operation_id": "speech-plan", "workloads": workloads, "command_id": "create-plan"}
    plan.definition.validate_arguments(args)
    # Runtime invocation arguments are immutable, including their nested rows.
    plan.handler(context, MappingProxyType({**args, "workloads": tuple(MappingProxyType(row) for row in workloads)}))
    assert calls[-1]["payload"] == {**args, "action": "create_operation", "attached_client_ids": [], "owner_capsule_id": "rocko"}
    with pytest.raises(ValueError):
        plan.definition.validate_arguments({**args, "owner_capsule_id": "scout"})
    assert plan.definition.approval_required is True
    with pytest.raises(ValueError):
        plan.definition.validate_arguments({**args, "workloads": [{**workloads[0], "task_status": "pending"}, workloads[1]]})
    run = registry.resolve("application.orchestrators.run_operation", "1.0.0")
    run_args = {"operation_id": "speech-plan", "run_id": "run-speech-plan", "max_workers": 2}
    run.handler(context, run.definition.validate_arguments(run_args))
    assert calls[-1]["payload"] == {**run_args, "action": "run_operation"}
    assert run.definition.approval_required is True
    with pytest.raises(ValueError):
        run.definition.validate_arguments({**run_args, "max_workers": 17})


@pytest.mark.parametrize("tool_id,action,effect", [
    ("review_installation", "pack_review", False),
    ("download_files", "pack_acquire", True),
    ("install_package", "pack_install", True),
    ("verify_package", "pack_verify", False),
])
def test_typed_package_tools_preserve_exact_review_and_license_pairs(tmp_path, tool_id, action, effect):
    calls = []
    services = _specialist_service("components.manage", calls)
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko")
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    tool = registry.resolve(f"application.components.{tool_id}", "1.0.0")
    assert tool.definition.approval_required is effect
    assert catalog.summary()["read_only_tool_count"] == 2
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="chat-op", workload_id="chat-work",
        invocation_id="call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    if effect:
        args = {
            "review_reference": {"component_ids": ["vme.audio.soundfont"], "review_sha256": "a" * 64,
                                 "confirm_expensive": False, "repair_components": []},
            "license_acceptances": [{"license_id": "fluidr3mono-mit", "sha256": "b" * 64}],
            "confirmed": True, "operation_id": "package-smoke",
        }
        with pytest.raises((TypeError, ValueError)):
            tool.definition.validate_arguments({**args, "license_acceptances": "b" * 64})
        with pytest.raises(ValueError, match="repeat"):
            tool.handler(context, {**args, "license_acceptances": args["license_acceptances"] * 2})
        assert calls == []
    else:
        args = {"component_id": "vme.audio.soundfont"} if action == "pack_verify" else {"component_ids": ["vme.audio.soundfont"]}
    tool.handler(context, tool.definition.validate_arguments(args))
    assert len(calls) == 1
    assert calls[0]["principal_id"] == "capsule/rocko"
    actual = calls[0]["payload"]
    assert actual["action"] == action
    if effect:
        assert actual["review_reference"] == args["review_reference"]
        assert actual["accepted_license_sha256"] == {"fluidr3mono-mit": "b" * 64}
        assert "license_acceptances" not in actual
    if action == "pack_review":
        assert actual["confirm_expensive"] is False and actual["repair_components"] == []


def _status(capability_id: str) -> ApplicationCapabilityStatus:
    return ApplicationCapabilityStatus(
        capability_id,
        "available",
        "ready",
        "verified",
        True,
        observed_at_unix_ns=time.time_ns(),
    )


def _services(calls: list[dict]) -> object:
    definitions = (
        ApplicationServiceDefinition(
            "fixture.read",
            "Read one exact fixture value.",
            required_scopes=("fixture:read",),
        ),
        ApplicationServiceDefinition(
            "fixture.write",
            "Apply one exact fixture value.",
            required_scopes=("fixture:write",),
        ),
        ApplicationServiceDefinition(
            "harness.chat",
            "Recursive chat fixture.",
            required_scopes=("harness:chat",),
        ),
    )

    def handler(context, payload):
        calls.append(
            {
                "principal_id": context.principal.principal_id,
                "scopes": context.principal.scopes,
                "payload": dict(payload),
            }
        )
        return {"echo": dict(payload)}

    bindings = tuple(
        ApplicationServiceBinding(
            definition.capability_id,
            handler,
            lambda capability_id=definition.capability_id: _status(capability_id),
        )
        for definition in definitions
    )
    registry = ApplicationServiceRegistry()
    for definition in definitions:
        registry.declare(definition)
    for binding in bindings:
        registry.bind(
            binding.capability_id,
            binding.handler,
            binding.status_provider,
            binding.stream_handler,
        )
    registry.freeze()
    return registry


def _chat_binding():
    return default_harness_routing_policy().bind(
        "chat",
        ModelRoute(
            "worker.test",
            "http://127.0.0.1:18001/v1",
            "test-model",
        ),
        core_system_prompt="Agent Rocko test",
    )


def test_unified_services_are_capsule_scoped_and_recursive_chat_is_excluded():
    services = _services([])
    master = application_service_tool_catalog(services, principal_id="capsule-rocko")
    assert master.summary()["capability_ids"] == ["fixture.read", "fixture.write"]

    child = application_service_tool_catalog(
        services,
        principal_id="capsule-child",
        allowed_capability_ids=("fixture.read",),
    )
    registry = default_mediated_tool_registry(application_tool_catalog=child)
    tools = registry.manifest(_chat_binding())["tools"]
    application_tools = [
        item for item in tools if item["tool_id"].startswith("application.")
    ]
    assert [item["tool_id"] for item in application_tools] == [
        "application.fixture.read"
    ]
    assert application_tools[0]["effect"] == "external_effect"
    assert application_tools[0]["approval_required"] is True


def test_discovery_snapshot_preserves_scope_but_execution_checks_live_status(tmp_path):
    available = True
    probes = []
    executions = []
    services = ApplicationServiceRegistry()
    for capability_id in ("fixture.read", "fixture.write", "harness.chat", "fixture.blocked"):
        services.declare(ApplicationServiceDefinition(capability_id, "Snapshot fixture."))

        def status(capability_id=capability_id):
            probes.append(capability_id)
            ready = available and capability_id != "fixture.blocked"
            return ApplicationCapabilityStatus(
                capability_id, "available" if ready else "unavailable",
                "ready" if ready else "stopped", "verified", ready,
            )

        services.bind(capability_id, lambda _context, payload: executions.append(payload), status)
    services.freeze()
    snapshot = services.catalog()
    catalog = application_service_tool_catalog(
        services, principal_id="capsule/worker",
        allowed_capability_ids=("fixture.read", "fixture.blocked", "harness.chat"),
        catalog_snapshot=snapshot,
    )
    available = False
    assert catalog.summary()["capability_ids"] == ["fixture.read"]
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    assert len(probes) == 4  # Summary and tool construction reused one observation.
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="op", workload_id="work", invocation_id="call",
        lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    with pytest.raises(ApplicationServiceError) as failure:
        registry.resolve("application.fixture.read", "1.0.0").handler(context, {"payload_json": "{}"})
    assert failure.value.code == "capability.unavailable"
    assert executions == []
    assert len(probes) == 5
    assert application_service_tool_catalog(
        services, principal_id="capsule/worker",
    ).summary()["capability_ids"] == []  # No snapshot survives into a new request.


def test_explicit_read_only_contract_invokes_same_application_registry(tmp_path: Path):
    calls: list[dict] = []
    services = _services(calls)
    # The test-only fixture identifier is intentionally not in AR's explicit
    # read-only allowlist, so verify the real read-only system-health contract
    # independently through definition metadata in the production catalog tests.
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule-rocko",
        allowed_capability_ids=("fixture.write",),
    )
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    entry = registry.resolve("application.fixture.write", "1.0.0")
    assert entry.definition.approval_required is True
    result = entry.handler(
        MediatedToolContext(
            workspace_root=tmp_path,
            operation_id="operation-one",
            workload_id="workload-one",
            invocation_id="invocation-one",
            lease_id="lease-one",
            fencing_token=1,
            started_at_ns=time.time_ns(),
        ),
        {"payload_json": json.dumps({"value": 7})},
    )
    assert result["ok"] is True
    assert result["result"] == {"echo": {"value": 7}}
    assert calls == [
        {
            "principal_id": "capsule-rocko",
            "scopes": ("fixture:write",),
            "payload": {"value": 7},
        }
    ]


def test_service_rejection_is_a_tool_failure_with_the_real_error(tmp_path):
    services = ApplicationServiceRegistry()
    services.declare(ApplicationServiceDefinition("fixture.read", "Reject a malformed request."))

    def reject(_context, _payload):
        raise ApplicationServiceError("fixture.invalid_request", "Use action search", status=400)

    services.bind("fixture.read", reject, lambda: _status("fixture.read"))
    services.freeze()
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko"
    ))
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="op", workload_id="work", invocation_id="call",
        lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    with pytest.raises(ApplicationServiceError, match="Use action search") as caught:
        registry.resolve("application.fixture.read", "1.0.0").handler(context, {"payload_json": "{}"})
    assert caught.value.code == "fixture.invalid_request"


def test_production_read_only_and_effectful_classification_is_fail_closed():
    from agent_rocko.application_services import load_application_service_catalog
    from agent_rocko.mediated_application_services import (
        READ_ONLY_APPLICATION_SERVICE_CAPABILITIES,
        _tool_definition,
    )

    definitions = {
        item.capability_id: item for item in load_application_service_catalog()
    }
    health = _tool_definition(definitions["system.health"])
    implementation = _tool_definition(definitions["implementation.read"])
    orchestrator_plan = _tool_definition(definitions["orchestrators.plan"])
    fleet = _tool_definition(definitions["models.fleet"])
    shutdown = _tool_definition(definitions["system.shutdown"])
    assert health.effect == "read_only"
    assert health.approval_required is False
    assert implementation.effect == "read_only"
    assert implementation.approval_required is False
    assert "verify_donor_sources" in implementation.description
    assert orchestrator_plan.effect == "read_only"
    assert fleet.effect == "read_only"
    assert orchestrator_plan.approval_required is False
    assert shutdown.effect == "external_effect"
    assert shutdown.approval_required is True
    assert READ_ONLY_APPLICATION_SERVICE_CAPABILITIES <= set(definitions)


@pytest.mark.parametrize("version", [46, 68, 82])
@pytest.mark.parametrize("recursive", [False, True])
def test_current_full_role_catalog_keeps_descriptions_within_contract(version, recursive):
    from agent_rocko.application_services import load_application_service_catalog
    from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_TEXT_CHARS
    services = ApplicationServiceRegistry()
    for definition in load_application_service_catalog():
        services.declare(definition)
        services.bind(definition.capability_id, lambda context, payload: {},
                      lambda capability=definition.capability_id: _status(capability))
    services.freeze()
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko",
        recursive_coordination=recursive, discovery_version=version)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)
    assert registry._entries
    assert all(len(entry.definition.description) <= MAX_MEDIATED_TOOL_TEXT_CHARS
               for entry in registry._entries.values())


def test_mixed_fleet_actions_split_read_from_exact_approval_effects(tmp_path: Path):
    calls: list[dict] = []
    definition = ApplicationServiceDefinition(
        "models.fleet",
        "Inspect and manage exact local inference fleet generations.",
        required_scopes=("models:manage",),
    )

    def handler(context, payload):
        calls.append(
            {
                "principal_id": context.principal.principal_id,
                "payload": dict(payload),
            }
        )
        return {"action": payload.get("action", "presets")}

    services = ApplicationServiceRegistry()
    services.declare(definition)
    services.bind(
        definition.capability_id,
        handler,
        lambda: _status(definition.capability_id),
    )
    services.freeze()
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule-rocko",
    )
    assert catalog.summary()["service_capability_count"] == 1
    assert catalog.summary()["tool_count"] == 3
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    read_tool = registry.resolve("application.models.fleet", "1.0.0")
    effect_tool = registry.resolve("application.models.fleet.effects", "1.0.0")
    assert read_tool.definition.approval_required is False
    assert read_tool.definition.effect == "read_only"
    assert effect_tool.definition.approval_required is True
    assert effect_tool.definition.effect == "external_effect"
    context = MediatedToolContext(
        workspace_root=tmp_path,
        operation_id="operation-fleet",
        workload_id="workload-fleet",
        invocation_id="invocation-fleet",
        lease_id="lease-fleet",
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )

    observed = read_tool.handler(
        context,
        {"payload_json": json.dumps({"action": "status"})},
    )
    assert observed["result"] == {"action": "status"}
    with pytest.raises(ValueError, match="not permitted"):
        read_tool.handler(
            context,
            {"payload_json": json.dumps({"action": "load"})},
        )
    with pytest.raises(ValueError, match="not permitted"):
        effect_tool.handler(
            context,
            {"payload_json": json.dumps({"action": "status"})},
        )
    for action in ("load_preset_save", "load_preset_delete"):
        with pytest.raises(ValueError, match="not permitted"):
            read_tool.handler(context, {"payload_json": json.dumps({"action": action})})
    with pytest.raises(ValueError, match="not permitted"):
        effect_tool.handler(context, {"payload_json": json.dumps({"action": "load_presets"})})
    applied = effect_tool.handler(
        context,
        {"payload_json": json.dumps({"action": "team_release"})},
    )
    assert applied["result"] == {"action": "team_release"}
    assert calls == [
        {"principal_id": "capsule-rocko", "payload": {"action": "status"}},
        {
            "principal_id": "capsule-rocko",
            "payload": {"action": "team_release"},
        },
    ]
    assert "endpoints.update" in effect_tool.definition.description
    assert "expected_revision" in effect_tool.definition.description
    assert "credential_ref" in effect_tool.definition.description
    assert '"context_tokens":8192' not in effect_tool.definition.description
    assert "advertised_context_tokens" in effect_tool.definition.description
    assert "official provider documentation" in effect_tool.definition.description
    observed = read_tool.handler(context, {"payload_json": '{"action":"endpoints.status"}'})
    assert observed["result"] == {"action": "endpoints.status"}
    for action in ("endpoints.save", "endpoints.update", "endpoints.remove"):
        with pytest.raises(ValueError, match="not permitted"):
            read_tool.handler(context, {"payload_json": json.dumps({"action": action})})
        applied = effect_tool.handler(context, {"payload_json": json.dumps({"action": action})})
        assert applied["result"] == {"action": action}


def test_self_build_observations_do_not_require_effect_approval(tmp_path: Path):
    calls = []
    services = _specialist_service("self_build.manage", calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko",
    ))
    read = registry.resolve("application.self_build.manage", "1.0.0")
    effect = registry.resolve("application.self_build.manage.effects", "1.0.0")
    assert not read.definition.approval_required and read.definition.effect == "read_only"
    assert effect.definition.approval_required and effect.definition.effect == "external_effect"
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="self-read", workload_id="self-work",
        invocation_id="self-call", lease_id="self-lease", fencing_token=1,
        started_at_ns=time.time_ns(),
    )
    reads = ("status", "capabilities", "candidate", "promotion_readiness")
    effects = ("assess", "propose", "prepare", "qualify", "review", "promotion_handoff")
    for action in reads:
        read.handler(context, {"payload_json":json.dumps({"action":action})})
        with pytest.raises(ValueError, match="not permitted"):
            effect.handler(context, {"payload_json":json.dumps({"action":action})})
    for action in (*effects, "unknown"):
        with pytest.raises(ValueError, match="not permitted"):
            read.handler(context, {"payload_json":json.dumps({"action":action})})
    for action in effects:
        effect.handler(context, {"payload_json":json.dumps({"action":action})})
    assert len(calls) == len(reads) + len(effects)


def test_browser_specialist_sees_only_owner_scoped_observation(tmp_path: Path):
    calls: list[dict] = []
    definition = ApplicationServiceDefinition(
        "browser.control",
        "Control exact owner-scoped browser sessions.",
        required_scopes=("browser:control",),
    )

    def handler(context, payload):
        calls.append(
            {
                "principal_id": context.principal.principal_id,
                "scopes": context.principal.scopes,
                "payload": dict(payload),
            }
        )
        return {"action": payload.get("action", "status")}

    services = ApplicationServiceRegistry()
    services.declare(definition)
    services.bind(
        definition.capability_id,
        handler,
        lambda: _status(definition.capability_id),
    )
    services.freeze()
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule/browser-one",
        allowed_capability_ids=("browser.control",),
    )
    assert catalog.summary() == {
        "tool_count": 3,
        "service_capability_count": 1,
        "read_only_tool_count": 2,
        "approval_required_tool_count": 1,
        "excluded_recursive_chat_capability_ids": [
            "harness.chat",
            "orchestrators.chat",
        ],
        "capability_ids": ["browser.control"],
    }

    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    policy = default_harness_routing_policy()
    route = ModelRoute(
        "worker.test",
        "http://127.0.0.1:18001/v1",
        "test-model",
    )
    browser_binding = policy.bind(
        "operation.browser-control.worker",
        route,
        core_system_prompt="Agent Rocko test",
    )
    visible = [
        item
        for item in registry.manifest(browser_binding)["tools"]
        if item["tool_id"].startswith("application.")
    ]
    assert [item["tool_id"] for item in visible] == [
        "application.browser.control.observe"
    ]
    assert visible[0]["category"] == "application.service"
    assert visible[0]["effect"] == "read_only"
    assert visible[0]["approval_required"] is False
    specialist_schema = registry.schema(
        "application.browser.control.observe",
        browser_binding,
    )
    assert specialist_schema["required_authorities"] == [
        "browser.control",
        "tool.invoke",
    ]
    assert specialist_schema["required_skill_ids"] == ["browser.control"]
    assert "application.contracts.read" not in specialist_schema["description"]
    assert "session.list" in specialist_schema["description"]
    assert "status" in specialist_schema["description"]
    assert "navigate" not in specialist_schema["description"]
    master_application_tools = [
        item["tool_id"]
        for item in registry.manifest(_chat_binding())["tools"]
        if item["tool_id"].startswith("application.")
    ]
    assert master_application_tools == [
        "application.browser.control",
        "application.browser.control.effects",
    ]

    context = MediatedToolContext(
        workspace_root=tmp_path,
        operation_id="operation-browser",
        workload_id="workload-browser",
        invocation_id="invocation-browser",
        lease_id="lease-browser",
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )
    specialist = registry.resolve("application.browser.control.observe", "1.0.0")
    assert specialist.handler(
        context,
        {"payload_json": json.dumps({"action": "session.list"})},
    )["result"] == {"action": "session.list"}
    assert specialist.handler(
        context,
        {"payload_json": json.dumps({})},
    )["result"] == {"action": "status"}
    with pytest.raises(ValueError, match="not permitted"):
        specialist.handler(
            context,
            {"payload_json": json.dumps({"action": "navigate"})},
        )

    generic_read = registry.resolve("application.browser.control", "1.0.0")
    generic_effect = registry.resolve("application.browser.control.effects", "1.0.0")
    assert generic_read.definition.approval_required is False
    assert generic_effect.definition.approval_required is True
    with pytest.raises(ValueError, match="not permitted"):
        generic_read.handler(
            context,
            {"payload_json": json.dumps({"action": "session.open"})},
        )
    with pytest.raises(ValueError, match="not permitted"):
        generic_effect.handler(
            context,
            {"payload_json": json.dumps({"action": "status"})},
        )
    assert calls == [
        {
            "principal_id": "capsule/browser-one",
            "scopes": ("browser:control",),
            "payload": {"action": "session.list"},
        },
        {
            "principal_id": "capsule/browser-one",
            "scopes": ("browser:control",),
            "payload": {},
        },
    ]


def _specialist_service(capability_id: str, calls: list[dict], *, result=None):
    definition = ApplicationServiceDefinition(
        capability_id,
        f"Test {capability_id} specialist projection.",
        required_scopes=("fixture:read",),
    )

    def handler(context, payload):
        payload = json.loads(_canonical_json(payload, name="fixture payload"))
        calls.append(
            {
                "principal_id": context.principal.principal_id,
                "payload": dict(payload),
            }
        )
        return {"payload": dict(payload)} if result is None else result

    registry = ApplicationServiceRegistry()
    registry.declare(definition)
    registry.bind(capability_id, handler, lambda: _status(capability_id))
    registry.freeze()
    return registry


@pytest.mark.parametrize(
    ("capability_id", "phase", "expected_tool_id"),
    (
        (
            "harness.operations",
            "operation.repository-specialist.worker",
            "application.harness.operations.repository-observe",
        ),
        (
            "harness.operations",
            "operation.specialist-review.reviewer",
            "application.harness.operations.review-observe",
        ),
        (
            "history.read",
            "operation.context-history.worker",
            "application.history.read.context-observe",
        ),
        (
            "browser.control",
            "operation.browser-control.worker",
            "application.browser.control.observe",
        ),
        (
            "connectors.invoke",
            "operation.connector-observation.worker",
            "application.connectors.invoke.observe",
        ),
        (
            "connectors.invoke",
            "operation.connector.github.worker",
            "application.connectors.invoke.observe",
        ),
        (
            "tts.synthesize",
            "operation.tts-observation.worker",
            "application.tts.synthesize.plan",
        ),
        (
            "omni.generate",
            "operation.omni-comfy-observation.worker",
            "application.omni.generate.observe",
        ),
        (
            "vme.render",
            "operation.vme-media-observation.worker",
            "application.vme.render.observe",
        ),
        (
            "harness.operations",
            "operation.creator-orchestration.worker",
            "application.harness.operations.creator-observe",
        ),
    ),
)
def test_specialist_phases_see_only_their_exact_read_projection(
    capability_id: str,
    phase: str,
    expected_tool_id: str,
):
    services = _specialist_service(capability_id, [])
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule-specialist",
        allowed_capability_ids=(capability_id,),
    )
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    binding = default_harness_routing_policy().bind(
        phase,
        ModelRoute(
            "worker.test",
            "http://127.0.0.1:18001/v1",
            "test-model",
        ),
        core_system_prompt="Agent Rocko test",
    )
    visible = [
        item
        for item in registry.manifest(binding)["tools"]
        if item["tool_id"].startswith("application.")
    ]

    assert [item["tool_id"] for item in visible] == [expected_tool_id]
    assert visible[0]["effect"] == "read_only"
    assert visible[0]["approval_required"] is False


def test_specialist_projection_inventory_excludes_effects_and_unsafe_dry_runs():
    from agent_rocko.application_services import load_application_service_catalog
    from agent_rocko.mediated_application_services import (
        READ_ONLY_APPLICATION_SERVICE_CAPABILITIES,
    )

    inventory = specialist_read_projection_inventory()
    assert len(inventory) == 37
    assert len({item["tool_id"] for item in inventory}) == len(inventory)
    assert all(item["effect"] == "read_only" for item in inventory)
    assert all(item["approval_required"] is False for item in inventory)
    ledger = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "config/product/harness-library/recursive-phase-dispositions.json"
        ).read_text(encoding="utf-8")
    )
    assert ledger["read_plane"]["specialist_projection_inventory"][
        "projection_count"
    ] == len(inventory)
    known_capabilities = {
        item.capability_id for item in load_application_service_catalog()
    }
    assert {item["capability_id"] for item in inventory} <= known_capabilities
    assert {
        item["capability_id"]
        for item in inventory
        if item["allowed_actions"] is None
    } <= READ_ONLY_APPLICATION_SERVICE_CAPABILITIES
    by_tool = {item["tool_id"]: item for item in inventory}

    assert by_tool["application.tts.synthesize.plan"]["allowed_actions"] == [
        "dry_run", "history"
    ]
    assert "status" not in by_tool["application.tts.synthesize.plan"][
        "allowed_actions"
    ]
    assert "start" not in by_tool["application.comfy.manage.observe"][
        "allowed_actions"
    ]
    comfy_reads = by_tool["application.comfy.manage.observe"]["allowed_actions"]
    assert "model_assets" in comfy_reads
    assert not {"model_bind", "model_unbind"}.intersection(comfy_reads)
    assert "schema" in by_tool["application.omni.manage.observe"][
        "allowed_actions"
    ]
    assert "status" not in by_tool["application.comfy.workflows.observe"][
        "allowed_actions"
    ]
    assert "submit" not in by_tool["application.vme.render.observe"][
        "allowed_actions"
    ]
    assert not any(item["capability_id"] == "vme.transcription" for item in inventory)
    assert not any(item["capability_id"] == "web.research" for item in inventory)


def test_tts_static_plan_filter_rejects_status_and_generation(tmp_path: Path):
    calls: list[dict] = []
    services = _specialist_service("tts.synthesize", calls)
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule-tts",
        allowed_capability_ids=("tts.synthesize",),
    )
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    tool = registry.resolve("application.tts.synthesize.plan", "1.0.0")
    context = MediatedToolContext(
        workspace_root=tmp_path,
        operation_id="operation-tts",
        workload_id="workload-tts",
        invocation_id="invocation-tts",
        lease_id="lease-tts",
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )

    assert tool.handler(
        context,
        {"payload_json": json.dumps({"action": "dry_run"})},
    )["result"]["payload"] == {"action": "dry_run"}
    for action in ("status", "generate", "cancel"):
        with pytest.raises(ValueError, match="not permitted"):
            tool.handler(
                context,
                {"payload_json": json.dumps({"action": action})},
            )
    assert calls == [
        {"principal_id": "capsule-tts", "payload": {"action": "dry_run"}}
    ]


def test_actionless_specialist_read_projection_preserves_payload(tmp_path: Path):
    calls: list[dict] = []
    services = _specialist_service("logs.read", calls)
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule-review",
        allowed_capability_ids=("logs.read",),
    )
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    tool = registry.resolve("application.logs.read.review-observe", "1.0.0")
    result = tool.handler(
        MediatedToolContext(
            workspace_root=tmp_path,
            operation_id="operation-review",
            workload_id="workload-review",
            invocation_id="invocation-review",
            lease_id="lease-review",
            fencing_token=1,
            started_at_ns=time.time_ns(),
        ),
        {"payload_json": json.dumps({"limit": 1})},
    )

    assert result["result"]["payload"] == {"limit": 1}
    assert tool.definition.approval_required is False


def test_connector_specialist_reads_accounts_but_never_reaches_provider_writes(tmp_path):
    from agent_rocko.connector_application_services import (
        CONNECTOR_EFFECT_ACTIONS,
        CONNECTOR_READ_ACTIONS,
    )

    calls: list[dict] = []
    services = _specialist_service("connectors.invoke", calls)
    catalog = application_service_tool_catalog(
        services,
        principal_id="capsule/connector-one",
        allowed_capability_ids=("connectors.invoke",),
    )
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    policy = default_harness_routing_policy()
    route = ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model")
    for phase in (
        "operation.connector-observation.worker",
        "operation.connector.github.worker",
    ):
        binding = policy.bind(phase, route, core_system_prompt="Agent Rocko test")
        assert binding.role.role_id == "worker.connector-observer"
        assert "application.service.invoke" not in binding.role.authorities
        visible = [
            item
            for item in registry.manifest(binding)["tools"]
            if item["tool_id"].startswith("application.")
        ]
        assert [item["tool_id"] for item in visible] == [
            "application.connectors.invoke.observe"
        ]
        assert visible[0]["effect"] == "read_only"
        assert visible[0]["approval_required"] is False

    by_tool = {item["tool_id"]: item for item in specialist_read_projection_inventory()}
    projected = set(by_tool["application.connectors.invoke.observe"]["allowed_actions"])
    assert projected == set(CONNECTOR_READ_ACTIONS - UPSTREAM_READ_ACTIONS - {"github.search_repositories"})
    assert projected.isdisjoint(CONNECTOR_EFFECT_ACTIONS)

    context = MediatedToolContext(
        workspace_root=tmp_path,
        operation_id="operation-connector",
        workload_id="workload-connector",
        invocation_id="invocation-connector",
        lease_id="lease-connector",
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )
    specialist = registry.resolve("application.connectors.invoke.observe", "1.0.0")
    # An omitted action is validated as the default "accounts" read and forwarded
    # unchanged; the connector handler applies the same default.
    assert specialist.handler(context, {"payload_json": json.dumps({})})["result"] == {"payload": {}}
    assert specialist.handler(
        context, {"payload_json": json.dumps({"action": "github.list_pull_requests"})}
    )["result"] == {"payload": {"action": "github.list_pull_requests"}}
    for effect in ("gmail.send_draft", "github.merge_pull_request", "x.create_post"):
        with pytest.raises(ValueError, match="not permitted"):
            specialist.handler(context, {"payload_json": json.dumps({"action": effect})})
    assert [call["payload"] for call in calls] == [{}, {"action": "github.list_pull_requests"}]


@pytest.mark.parametrize("payload,reason", [
    ('{"action":"preview","private":"never-echo-this"}}', "Extra data"),
    ('{"action": }', "Expecting value"),
    ('{"action":', "Expecting value"),
])
@pytest.mark.parametrize("capability", ["fixture.read", "fixture.write"])
def test_malformed_application_payload_reports_location_without_dispatch(tmp_path, payload, reason, capability):
    calls = []
    services = _services(calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko",
    ))
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="invalid-json", workload_id="invalid-json",
        invocation_id="refused", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    with pytest.raises(json.JSONDecodeError) as decoder:
        json.loads(payload)
    with pytest.raises(ValueError) as caught:
        registry.resolve("application." + capability, "1.0.0").handler(context, {"payload_json": payload})
    error = str(caught.value)
    assert reason in error
    assert f"line {decoder.value.lineno}, column {decoder.value.colno}" in error
    assert f"character {decoder.value.pos}" in error
    assert "never-echo-this" not in error and payload not in error
    assert calls == []


@pytest.mark.parametrize("payload,message", [
    ('[]', "one JSON object"),
    ('{"value":NaN}', "Out of range float"),
    ('{"value":Infinity}', "Out of range float"),
])
def test_application_payload_diagnostic_keeps_object_and_finite_checks(tmp_path, payload, message):
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _services(calls), principal_id="capsule/rocko",
    ))
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="invalid-json", workload_id="invalid-json",
        invocation_id="refused", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
    )
    with pytest.raises(ValueError, match=message):
        registry.resolve("application.fixture.write", "1.0.0").handler(context, {"payload_json": payload})
    assert calls == []



@pytest.mark.parametrize("recursive", [False, True])
def test_instruction_update_projection_is_new_scoped_and_still_requires_exact_approval(tmp_path, recursive):
    calls = []
    services = _specialist_service("orchestrators.manage", calls)
    def registry(version):
        catalog = application_service_tool_catalog(services, principal_id="capsule/coordinator",
            recursive_coordination=recursive, discovery_version=version)
        return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)
    key = "application.orchestrators.update_session_instructions"
    assert key not in registry(78)._entries
    tool = registry(79).resolve(key, "1.0.0")
    assert tool.definition.effect == "external_effect" and tool.definition.approval_required
    if recursive:
        assert set(tool.definition.required_authorities) == {
            "application.service.read", "orchestration.coordinate", "tool.invoke"}
        assert "application.service.effect" not in tool.definition.required_authorities
    args = {"capsule_id":"child", "expected_previous_policy_sha256":"a"*64,
            "observed_at_ns":"1792500000000000001", "command_id":"same-exact-update"}
    from jsonschema import Draft202012Validator
    validator = Draft202012Validator(tool.definition.as_dict()["argument_schema"])
    validator.validate(args)
    assert list(validator.iter_errors({**args, "observed_at_ns":1792500000000000001}))
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="update-op", workload_id="update",
        invocation_id="update-call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns())
    tool.handler(context, args)
    assert calls == [{"principal_id":"capsule/coordinator", "payload":{**args, "action":"routing_rebind"}}]



def test_current_instruction_update_stays_in_chat_management_not_durable_recursion():
    calls = []
    services = _specialist_service("orchestrators.manage",calls)
    catalog = application_service_tool_catalog(services,principal_id="capsule/director",
        recursive_coordination=True,discovery_version=80)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=80)
    key = "application.orchestrators.update_session_instructions"
    tool = registry.resolve(key,"1.1.0")
    assert tool.definition.approval_required and tool.definition.effect == "external_effect"
    policy = default_harness_routing_policy()
    route = ModelRoute("fixture","https://example.test/v1","worker","remote_allowed")
    recursive = policy.bind("operation.orchestration.worker",route,core_system_prompt="core")
    primary = policy.bind("chat",route,core_system_prompt="core")
    assert key not in {t["tool_id"] for t in registry.manifest(recursive)["tools"]}
    assert key in {t["tool_id"] for t in registry.manifest(primary)["tools"]}
    assert not calls


@pytest.mark.parametrize('discovery', [1, 88])
def test_workspace_action_alias_refused_before_approval_or_service(discovery):
    from agent_rocko.workspace_experiment_application_services import WORKSPACE_MANAGE_ACTIONS
    calls = []
    services = _specialist_service('workspaces.manage', calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko', discovery_version=discovery), discovery_version=discovery)
    tool = registry.resolve('application.workspaces.manage', '1.0.1' if discovery >= 72 else '1.0.0')
    def envelope(payload):
        return {'payload':payload} if discovery >= 72 else {'payload_json':json.dumps(payload)}
    for bad in ['create_file', 'run_tests', 'invented', None, {}, ['experiment_file_write']]:
        with pytest.raises(ValueError, match='Nothing was approved or executed') as exc:
            tool.validate_arguments(envelope({'action':bad}))
        if bad == 'create_file':
            assert 'application.workspaces.create_file' in str(exc.value)
    for action in WORKSPACE_MANAGE_ACTIONS:
        tool.validate_arguments(envelope({'action':action}))
    assert calls == []
    assert tool.definition.approval_required is True
    # Rejection semantics must be represented in the durable approval fingerprint.
    from agent_rocko.mediated_application_services import _WORKSPACE_MANAGE_VALIDATION
    assert _WORKSPACE_MANAGE_VALIDATION['actions'] == sorted(WORKSPACE_MANAGE_ACTIONS)
