"""Management contract discovery preserves the service's authority boundary."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApprovalRequired, MediatedToolExecutionError, MediatedToolPermissionDenied,
)
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.orchestrator_application_services import (
    ORCHESTRATOR_MANAGEMENT_ACTIONS, build_orchestrator_application_service_bindings,
)
from .test_mediated_application_services import _specialist_service
from .test_mediated_discovery_versions import _context
from .test_mediated_tool_execution import _executor, _ScriptedProvider, _turn_runner
from .test_orchestrator_fabric import _fabric
from .test_orchestrator_tool_preflight import approval, environment, invocation


TOOL = "application.orchestrators.management_capabilities"
GENERIC = "application.orchestrators.manage"


def _registry(services, *, discovery=44, principal="capsule/rocko", allowed=None, builtins=False):
    catalog = application_service_tool_catalog(services, principal_id=principal,
        allowed_capability_ids=allowed, discovery_version=discovery)
    if builtins:
        return default_mediated_tool_registry(application_tool_catalog=catalog,
            discovery_version=discovery, include_model_discovery=True)
    registry = MediatedToolRegistry()
    catalog.register_into(registry)
    registry.seal()
    return registry


def _services(fabric):
    return build_application_service_registry(build_orchestrator_application_service_bindings(fabric))


def _child(fabric, *, kind="sub_orchestrator", capabilities=("orchestrators.manage",)):
    fabric.create_capsule(capsule_id="reader", parent_capsule_id="rocko", capsule_kind=kind,
        origin="delegated", name="Reader", objective="Inspect the management contract.",
        isolation_level="logical", project_ids=(), capability_ids=capabilities,
        can_create_children=False, max_descendant_depth=0, command_id="create-reader")


@pytest.mark.parametrize("principal", ["capsule/rocko", "capsule/reader"])
def test_real_management_read_needs_no_approval_changes_no_graph_and_replays_once(tmp_path, monkeypatch, principal):
    fabric = _fabric(tmp_path / "service")
    if principal != "capsule/rocko":
        _child(fabric)
    services, calls = _services(fabric), []
    invoke = services.invoke
    def observed(capability, context, payload):
        calls.append((capability, context.principal.principal_id, context.principal.scopes, dict(payload)))
        return invoke(capability, context, payload)
    monkeypatch.setattr(services, "invoke", observed)
    registry = _registry(services, principal=principal, allowed=("orchestrators.manage",))
    env = environment(tmp_path / "executor")
    executor = _executor(env, registry)
    call = env.invocation("management-contract", tool_id=TOOL, arguments={})
    before = fabric.agent_graph.snapshot()
    events_before = fabric.event_store.read_stream(fabric.agent_graph.stream_id)
    active_before = env.broker.snapshot()["active_activity_count"]
    result = executor.execute(call, env.binding)
    assert dict(result.result["result"]) == {
        # parity-1: candidate Archive and Delete are model actions too (behind the effect tool's approval).
        "actions": ORCHESTRATOR_MANAGEMENT_ACTIONS,
        "master_capsule_id": fabric.master_capsule_id,
        "single_graph_authority": True, "single_resource_broker": True,
    }
    assert result.receipt.decision == "allow" and result.receipt.approval_id is None
    assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == [
        "mediated_tool.prepared", "mediated_tool.succeeded",
    ]
    restarted = _executor(env, _registry(services, principal=principal, allowed=("orchestrators.manage",)))
    replayed = restarted.execute(call, env.binding)
    assert replayed.receipt.replayed and replayed.result == result.result
    assert calls == [("orchestrators.manage", principal, ("orchestrators:manage",), {"action": "capabilities"})]
    assert fabric.agent_graph.snapshot() == before
    assert fabric.event_store.read_stream(fabric.agent_graph.stream_id) == events_before
    assert env.broker.snapshot()["active_activity_count"] == active_before
    if principal != "capsule/rocko":
        # The returned contract includes a global action the child cannot perform.
        assert "reconcile" in result.result["result"]["actions"]
        effect = invocation(env, '{"action":"reconcile","reason":"Must retain authority"}',
                            version="1.3.0", name="child-global-effect")
        with pytest.raises(MediatedToolApprovalRequired):
            restarted.execute(effect, env.binding)
        restarted.approve(effect, env.binding, approval(env, effect))
        with pytest.raises(MediatedToolExecutionError) as caught:
            restarted.execute(effect, env.binding)
        assert "global management action requires the master capsule" in caught.value.failure_detail
        assert fabric.agent_graph.snapshot() == before


@pytest.mark.parametrize("kind,capabilities,status,message", [
    ("worker", ("orchestrators.manage",), "active", "must be an orchestrator capsule"),
    # parity-1: an empty list means a sub-orchestrator never narrowed its tools (it has Rocko's); a narrowed one keeps
    # its list.
    ("sub_orchestrator", ("orchestrators.read",), "active", "lacks orchestrators.manage authority"),
    ("sub_orchestrator", ("orchestrators.manage",), "paused", "is not active"),
    (None, (), "active", "does not exist"),
])
def test_read_only_projection_keeps_live_capsule_management_authority(tmp_path, kind, capabilities, status, message):
    fabric = _fabric(tmp_path / "service")
    if kind is not None:
        _child(fabric, kind=kind, capabilities=capabilities)
        if status != "active":
            fabric.transition_capsule(capsule_id="reader", status=status,
                checkpoint_id=None, command_id="pause-reader")
    registry = _registry(_services(fabric), principal="capsule/reader", allowed=("orchestrators.manage",))
    env = environment(tmp_path / "executor")
    executor = _executor(env, registry)
    call = env.invocation("forbidden-contract", tool_id=TOOL, arguments={})
    before = fabric.agent_graph.snapshot()
    with pytest.raises(MediatedToolExecutionError) as caught:
        executor.execute(call, env.binding)
    assert caught.value.code == "handler_failed" and message in caught.value.failure_detail
    assert caught.value.receipt.approval_id is None
    assert fabric.agent_graph.snapshot() == before
    assert all(event.event_type != "mediated_tool.approval_required"
               for event in executor.events_for_invocation(call.invocation_id))


def test_fixed_empty_request_rejects_capsule_and_action_injection_before_dispatch(tmp_path):
    env, calls = environment(tmp_path), []
    executor = _executor(env, _registry(_specialist_service("orchestrators.manage", calls)))
    for index, arguments in enumerate((
        {"capsule_id": "rocko"}, {"action": "profiles_save"},
        {"payload_json": '{"action":"reconcile"}'},
    )):
        call = env.invocation(f"invalid-{index}", tool_id=TOOL, arguments=arguments)
        with pytest.raises(MediatedToolExecutionError) as caught:
            executor.execute(call, env.binding)
        assert caught.value.code == "invalid_arguments"
        assert caught.value.receipt.prepared_event_hash is None
        assert caught.value.receipt.approval_id is None
        assert [event.event_type for event in executor.events_for_invocation(call.invocation_id)] == [
            "mediated_tool.failed",
        ]
    assert calls == []


def test_catalog_schema_lookup_and_execution_keep_management_role_and_capability_ceiling(tmp_path):
    calls = []
    services = _specialist_service("orchestrators.manage", calls)
    env = environment(tmp_path)
    registry = _registry(services, builtins=True)
    schema = registry.schema(TOOL, env.binding)
    generic = registry.schema(GENERIC, env.binding)
    assert schema["effect"] == "read_only" and schema["approval_required"] is False
    assert schema["required_authorities"] == generic["required_authorities"]
    assert schema["required_skill_ids"] == generic["required_skill_ids"]
    assert "application.service.invoke" in schema["required_authorities"]
    assert schema["argument_schema"] == {
        "type": "object", "additionalProperties": False, "properties": {}, "required": [],
    }
    lookup = registry.resolve("tool.schema", "1.3.0")
    assert lookup.handler(_context(tmp_path, env.binding), {"tool_id": TOOL})["tool"] == schema
    provider = _ScriptedProvider(env.binding.route, [])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    request = ModelRequest("lookup-contract", (ModelMessage("user", "Inspect the management contract."),), max_output_tokens=512)
    definitions, _, _ = runner._turn_catalog(request, request.messages, set(), context_version=13,
                                             schema_lookup_choices=True)
    advertised = next(item for item in definitions if item.name == "tool_schema")
    assert TOOL in advertised.as_dict()["parameters"]["properties"]["tool_id"]["enum"]
    restricted = replace(env.binding, role=replace(env.binding.role,
        authorities=tuple(item for item in env.binding.role.authorities if item != "application.service.invoke")))
    assert not {TOOL, GENERIC}.intersection(item["tool_id"] for item in registry.manifest(restricted)["tools"])
    with pytest.raises(LookupError, match="No tool schema"):
        lookup.handler(_context(tmp_path, restricted), {"tool_id": TOOL})
    restricted_env = replace(env, binding=restricted)
    call = restricted_env.invocation("role-denied", tool_id=TOOL, arguments={})
    with pytest.raises(MediatedToolPermissionDenied, match="authority ceiling"):
        _executor(restricted_env, registry).execute(call, restricted)
    scoped = _registry(services, allowed=(), builtins=True)
    assert TOOL not in {item["tool_id"] for item in scoped.manifest(env.binding)["tools"]}
    with pytest.raises(MediatedToolPermissionDenied):
        scoped.schema(TOOL, env.binding)
    assert calls == [] and provider.requests == []


@pytest.mark.parametrize("discovery", [43, 44])
def test_generic_capabilities_keeps_exact_pending_approval_and_replay(tmp_path, discovery):
    env, calls = environment(tmp_path), []
    if discovery == 43:
        env = replace(env, binding=replace(env.binding, policy_version="2.58.0"))
    services = _specialist_service("orchestrators.manage", calls)
    executor = _executor(env, _registry(services, discovery=discovery))
    call = invocation(env, '{"action":"capabilities"}', version="1.3.0")
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert calls == []
    resumed = _executor(env, _registry(services, discovery=discovery))
    resumed.approve(call, env.binding, approval(env, call))
    result = resumed.execute(call, env.binding)
    assert result.receipt.approval_id is not None
    assert resumed.execute(call, env.binding).receipt.replayed
    assert calls == [{"principal_id": "capsule/rocko", "payload": {"action": "capabilities"}}]


def test_saved_catalogs_stay_exact_and_new_catalog_only_adds_projection_and_pointer():
    expected = {
        # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
        1: "8738d71d2753d231e548d39257403d028096d0f27bcd5d9a8c7ec2ed1490fb2d",
        # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
        40: "90372dc15557c118662b1f462c791e66c6a16128af741e2eef924c763fd3d753",
        # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
        41: "ddc1144a50b575f7d4b6b28142cc3c252380ca2aea6a87100d182807afb8349a",
        # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
        42: "c5bfd8cf616a22ea76791ee68aaa449ec5c2592c58033e77c33933f3edf4fc1b",
        # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
        43: "6fa617cafee7b16bfc692891019e3bf3d05a973ae57e8b690fe1514556595315",
    }
    services = _specialist_service("orchestrators.manage", [])
    for version, digest in expected.items():
        old = _registry(services, discovery=version)
        assert old.catalog_sha256 == digest and TOOL not in old._entries
    old, new = _registry(services, discovery=43), _registry(services)
    assert set(new._entries) - set(old._entries) == {TOOL}
    changed = [key for key in old._entries if old._entries[key].definition.as_dict()
               != new._entries[key].definition.as_dict()]
    assert changed == [GENERIC]
    before, after = old.resolve(GENERIC, "1.3.0").definition, new.resolve(GENERIC, "1.3.0").definition
    assert TOOL in after.description[:256]
    assert {key: value for key, value in before.as_dict().items() if key != "description"} == {
        key: value for key, value in after.as_dict().items() if key != "description"
    }
    assert after.approval_required
    assert new.resolve(GENERIC, "1.3.0").validate_arguments({"payload_json": '{"action":"capabilities"}'})
