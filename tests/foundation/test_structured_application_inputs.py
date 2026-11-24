"""Object inputs preserve service authority while removing double encoding."""

import json
import time

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
)
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext, _canonical_json


def _entry(capability="components.read", *, discovery=72, effect=False):
    calls = []
    services = ApplicationServiceRegistry()
    services.declare(
        ApplicationServiceDefinition(
            capability,
            "Read or manage an exact fixture request.",
            required_scopes=("fixture:read",),
        )
    )

    def handle(context, payload):
        calls.append(
            (
                context.principal.principal_id,
                context.principal.scopes,
                json.loads(_canonical_json(payload, name="request")),
                context.deadline_monotonic_ns,
            )
        )
        return {"received": json.loads(_canonical_json(payload, name="request"))}

    services.bind(
        capability,
        handle,
        lambda: ApplicationCapabilityStatus(
            capability,
            "available",
            "ready",
            "verified",
            True,
            observed_at_unix_ns=time.time_ns(),
        ),
    )
    services.freeze()
    registry = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            services, principal_id="capsule/worker", discovery_version=discovery
        )
    )
    tool_id = "application." + capability + (".effects" if effect else "")
    entry = next(
        row for row in registry._entries.values() if row.definition.tool_id == tool_id
    )
    return entry, calls


def test_structured_request_reaches_same_service_with_exact_values_and_scopes(tmp_path):
    entry, calls = _entry()
    request = {
        "action": "status",
        "text": 'quoted "text"\nUnicode: 雪',
        "path": "nested/file.py",
        "values": [None, True, 0, 1.25, {"code": "print('hello')\n"}],
    }
    arguments = entry.validate_arguments({"payload": request, "deadline_seconds": 10})
    context = MediatedToolContext(
        workspace_root=tmp_path,
        operation_id="op",
        workload_id="work",
        invocation_id="call",
        lease_id="lease",
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )
    entry.handler(context, arguments)
    assert calls[0][:3] == ("capsule/worker", ("fixture:read",), request)
    assert calls[0][3] is not None and "deadline_seconds" not in calls[0][2]
    assert entry.definition.approval_required is False


@pytest.mark.parametrize(
    "arguments",
    [
        {"payload": "{}"},
        {"payload_json": "{}"},
        {"payload": {}, "payload_json": "{}"},
        {"payload": {}, "extra": 1},
        {"payload": {}, "deadline_seconds": True},
        {"payload": {"text": "x" * 4096}},
        {"payload": {"value": float("nan")}},
    ],
)
def test_ambiguous_invalid_or_oversize_inputs_are_rejected_before_service(arguments):
    entry, calls = _entry()
    with pytest.raises((TypeError, ValueError)):
        entry.validate_arguments(arguments)
    assert not calls


def test_object_input_has_depth_and_item_limits():
    entry, calls = _entry()
    nested = {}
    for _ in range(34):
        nested = {"next": nested}
    for value in (nested, {"items": [0] * 8200}):
        with pytest.raises(ValueError):
            entry.validate_arguments({"payload": value})
    assert not calls


def test_an_oversize_request_states_its_size_and_the_limit():
    # Source205: the caller can size its next request from the refusal alone.
    entry, calls = _entry()
    payload = {"text": "x" * 5000}
    size = len(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    with pytest.raises(ValueError) as refused:
        entry.validate_arguments({"payload": payload})
    assert f"{size} serialized characters" in str(refused.value)
    assert "limit is 4096" in str(refused.value)
    assert not calls


@pytest.mark.parametrize(
    "capability,effect,payload",
    [
        ("browser.control", True, {"action": "interact", "wrong": True}),
        ("media.finish", False, {"action": "not-an-allowed-action"}),
        ("orchestrators.manage", False, {"action": "not-an-allowed-action"}),
    ],
)
def test_existing_pure_validators_receive_normalized_request_and_preserve_refusal(
    capability, effect, payload
):
    entry, calls = _entry(capability, effect=effect)
    with pytest.raises(ValueError):
        entry.validate_arguments({"payload": payload})
    assert not calls


def test_old_discovery_keeps_its_string_schema_version_and_argument_behavior():
    old, calls = _entry(discovery=71)
    assert old.definition.version == "1.0.0"
    assert "payload_json" in old.definition.argument_schema["properties"]
    assert "payload" not in old.definition.argument_schema["properties"]
    assert (
        old.validate_arguments({"payload_json": '{"action":"status"}'})["payload_json"]
        == '{"action":"status"}'
    )
    with pytest.raises(ValueError):
        old.validate_arguments({"payload": {}})
    new, _ = _entry()
    assert new.definition.version == "1.0.1"
    assert new.definition.definition_sha256 != old.definition.definition_sha256
    assert not calls


def test_structured_effect_keeps_exact_approval_and_durable_replay(tmp_path):
    from dataclasses import replace
    from agent_rocko.mediated_tool_contracts import (
        MediatedToolApprovalRequired,
        MediatedToolPermissionDenied,
        MediatedToolExecutionError,
    )
    from .test_orchestrator_tool_preflight import environment, registry_for, approval
    from .test_mediated_tool_execution import _executor

    env, calls = environment(tmp_path), []
    registry = registry_for(72, calls)
    entry = registry._entries["application.orchestrators.manage"]
    payload = {
        "action": "create",
        "capsule_id": "worker-one",
        "parent_capsule_id": "rocko",
        "capsule_kind": "worker",
        "origin": "delegated",
        "name": "Worker",
        "objective": 'Read "quotes" and newlines\nexactly',
        "command_id": "create-worker-one",
    }
    call = env.invocation(
        "structured-approved",
        tool_id=entry.definition.tool_id,
        tool_version=entry.definition.version,
        arguments={"payload": payload},
    )
    executor = _executor(env, registry)
    assert executor.validate_invocation_authority(call, env.binding).approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert not calls
    exact = approval(env, call)
    changed = replace(
        call,
        invocation_id="changed",
        arguments={"payload": {**payload, "name": "Changed"}},
    )
    with pytest.raises(MediatedToolPermissionDenied, match="another invocation"):
        executor.approve(changed, env.binding, exact)
    executor.approve(call, env.binding, exact)
    first = executor.execute(call, env.binding)
    replay = _executor(env, registry_for(72, calls)).execute(call, env.binding)
    assert replay.receipt.replayed and replay.result == first.result
    assert calls == [{"principal_id": "capsule/rocko", "payload": payload}]
    invalid = replace(
        call,
        invocation_id="mixed",
        arguments={"payload": payload, "payload_json": "{}"},
    )
    with pytest.raises(MediatedToolExecutionError) as error:
        executor.execute(invalid, env.binding)
    assert error.value.receipt.prepared_event_hash is None
    assert error.value.receipt.approval_id is None and len(calls) == 1


def test_structured_read_projection_cannot_dispatch_an_effect(tmp_path):
    entry, calls = _entry("models.fleet")
    context = MediatedToolContext(
        workspace_root=tmp_path,
        operation_id="op",
        workload_id="work",
        invocation_id="read",
        lease_id="lease",
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )
    with pytest.raises(ValueError, match="not permitted"):
        entry.handler(
            context, entry.validate_arguments({"payload": {"action": "load"}})
        )
    assert not calls
