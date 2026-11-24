from __future__ import annotations

import time
from types import MappingProxyType

import pytest

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext

from .test_mediated_application_services import _chat_binding, _specialist_service


TOOL_IDS = tuple(
    f"application.orchestrators.{action}"
    for action in ("create_workflow", "run_workflow", "control_workflow")
)


def _workloads():
    return [
        {"workload_id": "check", "capsule_id": "scout", "role": "worker",
         "routing_phase": "operation.application-service.worker",
         "prompt": "Read components availability.", "depends_on": [],
         "max_output_tokens": 800},
        {"workload_id": "review", "capsule_id": "reviewer", "role": "reviewer",
         "routing_phase": "operation.repository-analysis.reviewer",
         "prompt": "Review supplied evidence.", "depends_on": ["check"],
         "max_output_tokens": 400},
    ]


def _arguments(action):
    if action == "create_workflow":
        return {"workflow_id": "speech-plan", "workloads": _workloads(),
                "command_id": "create-speech"}
    if action == "run_workflow":
        return {"workflow_id": "speech-plan", "run_id": "run-speech"}
    return {"workflow_id": "speech-plan", "control": "pause",
            "command_id": "pause-speech"}


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@pytest.fixture
def workflow_tools(tmp_path):
    calls = []
    catalog = application_service_tool_catalog(
        _specialist_service("orchestrators.manage", calls), principal_id="capsule/rocko"
    )
    registry = default_mediated_tool_registry(application_tool_catalog=catalog)
    context = MediatedToolContext(
        workspace_root=tmp_path, operation_id="chat-op", workload_id="chat-work",
        invocation_id="call", lease_id="lease", fencing_token=1,
        started_at_ns=time.time_ns(),
    )
    return registry, context, calls


@pytest.mark.parametrize("policy", [None, {}, {
    "max_repair_rounds": 3, "max_workers": 2,
    "deadline_seconds": 90, "task_list_requested": True,
}])
def test_create_preserves_immutable_workloads_policy_and_owner(workflow_tools, policy):
    registry, context, calls = workflow_tools
    tool = registry.resolve(TOOL_IDS[0], "1.0.0")
    arguments = _arguments("create_workflow")
    if policy is not None:
        arguments["policy"] = policy
    validated = tool.definition.validate_arguments(arguments)
    tool.handler(context, _freeze(validated))
    assert calls == [{"principal_id": "capsule/rocko", "payload": {
        **arguments, "action": "create_workflow", "owner_capsule_id": "rocko",
        "policy": {} if policy is None else policy,
    }}]
    assert isinstance(calls[0]["payload"]["workloads"], list)
    assert isinstance(calls[0]["payload"]["workloads"][1]["depends_on"], list)


@pytest.mark.parametrize("action", ["run_workflow", "control_workflow"])
def test_run_and_control_forward_exact_service_arguments(workflow_tools, action):
    registry, context, calls = workflow_tools
    tool = registry.resolve(f"application.orchestrators.{action}", "1.0.0")
    arguments = _arguments(action)
    tool.handler(context, _freeze(tool.definition.validate_arguments(arguments)))
    assert calls == [{"principal_id": "capsule/rocko",
                      "payload": {**arguments, "action": action}}]


@pytest.mark.parametrize("control", ["pause", "resume", "cancel"])
def test_control_values(workflow_tools, control):
    registry, context, calls = workflow_tools
    tool = registry.resolve(TOOL_IDS[2], "1.0.0")
    arguments = {**_arguments("control_workflow"), "control": control}
    tool.handler(context, tool.definition.validate_arguments(arguments))
    assert calls[-1]["payload"] == {**arguments, "action": "control_workflow"}


@pytest.mark.parametrize("tool_id", TOOL_IDS)
def test_owned_workflow_tools_use_coordination_and_reject_extra_fields(workflow_tools, tool_id):
    registry, _, calls = workflow_tools
    tool = registry.resolve(tool_id, "1.0.0")
    assert tool.definition.approval_required is False
    assert tool.definition.effect == "coordination"
    arguments = _arguments(tool_id.rsplit(".", 1)[1])
    for extra in ({"owner_capsule_id": "other"}, {"action": "create"},
                  {"attached_client_ids": []}, {"capability_ids": []}):
        with pytest.raises(ValueError):
            tool.definition.validate_arguments({**arguments, **extra})
    for key in arguments:
        with pytest.raises(ValueError):
            tool.definition.validate_arguments({k: v for k, v in arguments.items() if k != key})
    assert calls == []


_BOUNDED_ID_FIELDS = (
    (TOOL_IDS[0], "workflow_id"),
    (TOOL_IDS[1], "workflow_id"),
    (TOOL_IDS[2], "workflow_id"),
    (TOOL_IDS[1], "run_id"),
    (TOOL_IDS[2], "command_id"),
)


@pytest.mark.parametrize("tool_id,field", _BOUNDED_ID_FIELDS)
@pytest.mark.parametrize("value", ["", "a" * 129, True, 1, None])
def test_id_schema_rejects_invalid_length_or_type(workflow_tools, tool_id, field, value):
    registry, _, _ = workflow_tools
    tool = registry.resolve(tool_id, "1.0.0")
    arguments = _arguments(tool_id.rsplit(".", 1)[1])
    with pytest.raises(ValueError):
        tool.definition.validate_arguments({**arguments, field: value})


@pytest.mark.parametrize("tool_id,field", _BOUNDED_ID_FIELDS)
@pytest.mark.parametrize("value", ["a", "A0_.:-z", "a" * 128])
def test_id_schema_accepts_boundaries(workflow_tools, tool_id, field, value):
    registry, _, _ = workflow_tools
    tool = registry.resolve(tool_id, "1.0.0")
    arguments = _arguments(tool_id.rsplit(".", 1)[1])
    tool.definition.validate_arguments({**arguments, field: value})


@pytest.mark.parametrize("tool_id,field", _BOUNDED_ID_FIELDS)
@pytest.mark.parametrize("value", ["-bad", "has space", "é", "a/b", "a\n"])
def test_id_grammar_is_left_to_service(workflow_tools, tool_id, field, value):
    registry, _, calls = workflow_tools
    tool = registry.resolve(tool_id, "1.0.0")
    arguments = _arguments(tool_id.rsplit(".", 1)[1])
    # The declarative dialect checks length and type, not the service's grammar.
    tool.definition.validate_arguments({**arguments, field: value})
    assert calls == []


def test_create_command_keeps_existing_length_boundary(workflow_tools):
    registry, _, _ = workflow_tools
    tool = registry.resolve(TOOL_IDS[0], "1.0.0")
    arguments = _arguments("create_workflow")
    tool.definition.validate_arguments({**arguments, "command_id": "a" * 192})
    with pytest.raises(ValueError):
        tool.definition.validate_arguments({**arguments, "command_id": "a" * 193})


@pytest.mark.parametrize("policy", [
    {"max_repair_rounds": -1}, {"max_repair_rounds": 5}, {"max_repair_rounds": True},
    {"max_workers": 0}, {"max_workers": 17}, {"max_workers": False},
    {"deadline_seconds": 29}, {"deadline_seconds": 7201}, {"deadline_seconds": True},
    {"deadline_seconds": 30.5}, {"task_list_requested": 1},
    {"task_list_requested": "false"}, {"unknown": 1}, [], None,
])
def test_invalid_policy(workflow_tools, policy):
    registry, _, _ = workflow_tools
    with pytest.raises(ValueError):
        registry.resolve(TOOL_IDS[0], "1.0.0").definition.validate_arguments(
            {**_arguments("create_workflow"), "policy": policy}
        )


@pytest.mark.parametrize("policy", [
    {"max_repair_rounds": 0, "max_workers": 1, "deadline_seconds": 30,
     "task_list_requested": False},
    {"max_repair_rounds": 4, "max_workers": 16, "deadline_seconds": 7200,
     "task_list_requested": True},
])
def test_policy_boundaries(workflow_tools, policy):
    registry, _, _ = workflow_tools
    registry.resolve(TOOL_IDS[0], "1.0.0").definition.validate_arguments(
        {**_arguments("create_workflow"), "policy": policy}
    )


def test_workloads_remain_strict(workflow_tools):
    registry, _, _ = workflow_tools
    tool = registry.resolve(TOOL_IDS[0], "1.0.0")
    rows = _workloads()
    invalid_rows = [[], rows[:1], rows * 33]
    for patch in ({"task_status": "pending"}, {"role": "orchestrator"},
                  {"max_output_tokens": True}, {"max_output_tokens": 0},
                  {"max_output_tokens": 49153}, {"depends_on": "check"}):
        invalid_rows.append([{**rows[0], **patch}, rows[1]])
    for workloads in invalid_rows:
        with pytest.raises(ValueError):
            tool.definition.validate_arguments({**_arguments("create_workflow"), "workloads": workloads})


def test_invalid_control(workflow_tools):
    registry, _, _ = workflow_tools
    for control in ("restart", "", True):
        with pytest.raises(ValueError):
            registry.resolve(TOOL_IDS[2], "1.0.0").definition.validate_arguments(
                {**_arguments("control_workflow"), "control": control}
            )


def test_owner_binding_tracks_calling_capsule(workflow_tools):
    _, context, _ = workflow_tools
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("orchestrators.manage", calls), principal_id="capsule/scout"
    ))
    tool = registry.resolve(TOOL_IDS[0], "1.0.0")
    arguments = _arguments("create_workflow")
    tool.handler(context, tool.definition.validate_arguments(arguments))
    assert calls[-1] == {"principal_id": "capsule/scout", "payload": {
        **arguments, "action": "create_workflow", "owner_capsule_id": "scout", "policy": {},
    }}
    with pytest.raises(ValueError):
        tool.definition.validate_arguments({**arguments, "owner_capsule_id": "rocko"})


@pytest.mark.parametrize("capability_id,allowed", [
    ("orchestrators.manage", ()), ("orchestrators.read", None),
])
def test_workflow_tools_absent_without_manage_capability(capability_id, allowed):
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service(capability_id, []), principal_id="capsule/scout",
        allowed_capability_ids=allowed,
    ))
    exposed = {item["tool_id"] for item in registry.manifest(_chat_binding())["tools"]}
    assert exposed.isdisjoint(TOOL_IDS)


def test_workflow_description_explains_async_completion(workflow_tools):
    registry, _, _ = workflow_tools
    description = registry.resolve(TOOL_IDS[1], "1.0.0").definition.description.lower()
    assert "returns before completion" in description
    assert "queued does not mean done" in description
    assert "same run_id" in description
    assert "actual saved outputs" in description
    assert "canonical completion to their owner" in description
    assert "original task budget" in description
    assert "delivery status is a snapshot" in description
    assert "until its response is saved" in description


def test_coordination_exception_does_not_apply_to_generic_or_external_tools():
    from dataclasses import replace
    services = _specialist_service('orchestrators.manage', [])
    for principal in ('user', 'capsule/rocko'):
        registry = default_mediated_tool_registry(application_tool_catalog=
            application_service_tool_catalog(services, principal_id=principal))
        generic = registry.resolve('application.orchestrators.manage', '1.0.0').definition
        assert generic.approval_required and generic.effect == 'external_effect'
        legacy = registry.resolve('application.orchestrators.create_operation', '1.0.0').definition
        assert legacy.approval_required
        workflow = registry.resolve(TOOL_IDS[0], '1.0.0').definition
        assert workflow.approval_required is (principal == 'user')
        with pytest.raises(ValueError, match='coordination'):
            replace(generic, argument_schema=generic.as_dict()['argument_schema'],
                    effect='coordination', approval_required=False)


@pytest.mark.parametrize("action,field", [
    ("create_workflow", "workflow_id"),
    ("run_workflow", "workflow_id"),
    ("control_workflow", "workflow_id"),
    ("run_workflow", "run_id"),
    ("control_workflow", "command_id"),
])
@pytest.mark.parametrize("invalid_id", ["-bad", "has space", "é", "a/b", "a\n"])
def test_real_service_rejects_id_grammar_before_mutation_or_dispatch(
    tmp_path, workflow_tools, action, field, invalid_id,
):
    from collections import Counter
    from collections.abc import Mapping
    from copy import deepcopy

    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        build_application_service_registry,
    )
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.orchestrator_application_services import (
        build_orchestrator_application_service_bindings,
    )
    from .test_orchestration_workflow import _Scenario

    def plain(value):
        if isinstance(value, Mapping):
            return {key: plain(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        return value

    def ok(response):
        assert response.status == 200, response.error_code
        assert response.error_code is None
        return plain(response.result)

    scenario = _Scenario(tmp_path)
    context = ApplicationServiceContext(
        request_id="workflow-id-regression",
        principal=ApplicationPrincipal.internal(
            "user", ("orchestrators:manage", "orchestrators:read"),
        ),
    )
    # The real dormant runtime validates IDs before checking submission state
    # or mutating control state. No runtime threads or models are started.
    runtime = BoundedWorkflowRuntime(scenario.controller)
    services = build_application_service_registry(
        build_orchestrator_application_service_bindings(
            scenario.fabric, workflow_runtime=runtime,
        )
    )
    create_payload = {
        "action": "create_workflow", "workflow_id": scenario.workflow_id,
        "owner_capsule_id": "rocko", "workloads": deepcopy(scenario.workloads),
        "policy": {"max_workers": 2, "task_list_requested": False},
        "command_id": "id-regression-create",
    }
    ok(services.invoke("orchestrators.manage", context, create_payload))
    read_payload = {"action": "workflow", "workflow_id": scenario.workflow_id}
    list_payload = {"action": "workflows", "capsule_id": "rocko", "limit": 32}
    before_workflow = ok(services.invoke("orchestrators.read", context, read_payload))
    before_listing = ok(services.invoke("orchestrators.read", context, list_payload))
    before_journal = deepcopy(scenario.controller._journal(scenario.workflow_id).snapshot())
    before_runtime = deepcopy(runtime.snapshot())
    before_counts = deepcopy(scenario.counts())
    assert before_counts == Counter()

    if action == "create_workflow":
        payload = {**create_payload, "command_id": "id-regression-invalid-create"}
    elif action == "run_workflow":
        payload = {"action": action, "workflow_id": scenario.workflow_id,
                   "run_id": "id-regression-run"}
    else:
        payload = {"action": action, "workflow_id": scenario.workflow_id,
                   "control": "pause", "command_id": "id-regression-pause"}
    payload[field] = invalid_id

    # Grammar-invalid strings still pass the model-facing length/type schema.
    typed_registry, _, typed_calls = workflow_tools
    typed = typed_registry.resolve(f"application.orchestrators.{action}", "1.0.0")
    typed.definition.validate_arguments({
        key: value for key, value in payload.items()
        if key not in ("action", "owner_capsule_id")
    })
    assert typed_calls == []
    response = services.invoke("orchestrators.manage", context, payload)
    assert response.status == 400, response.error_code
    assert response.error_code is not None
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == before_journal
    assert ok(services.invoke("orchestrators.read", context, read_payload)) == before_workflow
    # Compare the whole page, including counts, to detect accidental creation.
    assert ok(services.invoke("orchestrators.read", context, list_payload)) == before_listing
    assert runtime.snapshot() == before_runtime
    assert scenario.counts() == before_counts == Counter()
