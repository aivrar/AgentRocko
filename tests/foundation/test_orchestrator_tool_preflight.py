"""Generic orchestrator input is rejected before exact approval or effects."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, READ_TOOL_ID
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApproval, MediatedToolApprovalRequired, MediatedToolExecutionError,
    MediatedToolPermissionDenied,
)
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_application_services import _specialist_service, _status
from .test_mediated_tool_execution import _environment, _executor, _fixture_registry, _turn_runner, _ScriptedProvider
from .test_mediated_context_rollover import _request


TOOL = "application.orchestrators.manage"


def registry_for(version, calls, *, services=None):
    services = _specialist_service("orchestrators.manage", calls) if services is None else services
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko", discovery_version=version)
    return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)


def environment(tmp_path):
    env = _environment(tmp_path)
    return replace(env, binding=default_harness_routing_policy().bind(
        "chat", env.binding.route, core_system_prompt="Core"))


def invocation(env, payload, *, version="1.1.0", name="input-check"):
    return env.invocation(name, tool_id=TOOL, tool_version=version, arguments={"payload_json": payload})


def approval(env, call):
    return MediatedToolApproval("exact-input-approval", call.invocation_sha256, "owner-test",
                               env.now_ns, env.now_ns + 10**12)


@pytest.mark.parametrize("payload", [
    '{"action":"create_workflow"}}', '{"action":',
    '{"action":"create","value":NaN}', '{"action":"create","value":Infinity}',
    '{"action":"create","value":1e999}', '[]', 'null', '"create"', '{}',
    '{"action":[]}', '{"action":true}', '{"action":""}',
    json.dumps({"action": "x" * 33}), json.dumps({"action": "\u00e9" * 17}),
    '[' * 1200 + '0' + ']' * 1200,
])
@pytest.mark.parametrize("discovery", [41, 42])
def test_bad_generic_input_rejects_authority_approval_and_execution_without_effects(tmp_path, payload, discovery):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(discovery, calls))
    call = invocation(env, payload, version="1.1.0" if discovery == 41 else "1.2.0")
    for validate in (lambda: executor.validate_invocation_authority(call, env.binding),
                     lambda: executor.approve(call, env.binding, approval(env, call))):
        with pytest.raises(ValueError, match="tool.schema"):
            validate()
        assert executor.events_for_invocation(call.invocation_id) == ()
    hashes = []
    for replayed in (False, True):
        with pytest.raises(MediatedToolExecutionError) as failure:
            executor.execute(call, env.binding)
        error, receipt = failure.value, failure.value.receipt
        assert error.code == "invalid_arguments"
        assert "Nothing was approved or executed" in error.failure_detail
        message = json.loads(error.failure_detail)["message"]
        assert '"tool_id":"application.orchestrators.create"' in message
        assert '"tool_id":"application.orchestrators.create_workflow"' in message
        assert receipt.replayed is replayed and receipt.decision == "deny"
        assert receipt.approval_id is None and receipt.prepared_event_hash is None
        assert receipt.result_artifact is None
        hashes.append(receipt.terminal_event_hash)
    assert hashes[0] == hashes[1]
    assert [e.event_type for e in executor.events_for_invocation(call.invocation_id)] == ["mediated_tool.failed"]
    assert calls == []


@pytest.mark.parametrize("payload", [
    {"action":"routing_rebind", "capsule_id":"child", "persisted_policy_sha256":"a"*64},
    {"action":"routing_rebind", "capsule_id":"child", "expected_previous_policy_sha256":"a"*64},
    {"action":"routing_rebind", "expected_previous_policy_sha256":"a"*64, "command_id":"update"},
    {"action":"routing_rebind", "capsule_id":"child", "expected_previous_policy_sha256":"a"*64,
     "command_id":"update", "unexpected":True},
])
def test_malformed_rebind_never_requests_or_accepts_approval(tmp_path, payload):
    env, calls = environment(tmp_path), []
    registry = registry_for(83, calls)
    entry = next(value for value in registry._entries.values() if value.definition.tool_id == TOOL)
    fields = entry.definition.as_dict()["argument_schema"]["properties"]
    arguments = {"payload":payload} if "payload" in fields else {"payload_json":json.dumps(payload)}
    call = env.invocation("bad-rebind", tool_id=TOOL, tool_version=entry.definition.version, arguments=arguments)
    executor = _executor(env, registry)
    for validate in (lambda: executor.validate_invocation_authority(call, env.binding),
                     lambda: executor.approve(call, env.binding, approval(env, call))):
        with pytest.raises(ValueError, match="update_session_instructions"):
            validate()
        assert executor.events_for_invocation(call.invocation_id) == ()
    with pytest.raises(MediatedToolExecutionError) as failure:
        executor.execute(call, env.binding)
    assert failure.value.code == "invalid_arguments"
    assert failure.value.receipt.approval_id is None
    assert [row.event_type for row in executor.events_for_invocation(call.invocation_id)] == ["mediated_tool.failed"]
    assert calls == []


@pytest.mark.parametrize("observed", [None, "1"])
def test_well_formed_generic_rebind_keeps_exact_approval_boundary(tmp_path, observed):
    env, calls = environment(tmp_path), []
    registry = registry_for(83, calls)
    entry = next(value for value in registry._entries.values() if value.definition.tool_id == TOOL)
    payload = {"action":"routing_rebind", "capsule_id":"child", "expected_previous_policy_sha256":"a"*64,
               "command_id":"update"}
    if observed is not None: payload["observed_at_ns"] = observed
    fields = entry.definition.as_dict()["argument_schema"]["properties"]
    arguments = {"payload":payload} if "payload" in fields else {"payload_json":json.dumps(payload)}
    call = env.invocation("valid-rebind", tool_id=TOOL, tool_version=entry.definition.version, arguments=arguments)
    executor = _executor(env, registry)
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert calls == []


def test_service_byte_limit_is_checked_without_status_probe_or_dispatch(tmp_path):
    calls, probes = [], []
    services = ApplicationServiceRegistry()
    services.declare(ApplicationServiceDefinition("orchestrators.manage", "Bounded fixture", request_max_bytes=32))
    services.bind("orchestrators.manage", lambda _c, p: calls.append(p),
                  lambda: (probes.append(True), _status("orchestrators.manage"))[1])
    services.freeze()
    registry = registry_for(41, calls, services=services)
    env = environment(tmp_path)
    before = len(probes)
    with pytest.raises(MediatedToolExecutionError) as failure:
        _executor(env, registry).execute(invocation(env, json.dumps({"action": "create", "data": "x" * 32})), env.binding)
    assert failure.value.code == "invalid_arguments"
    assert "contract limit" in failure.value.failure_detail
    assert len(probes) == before and calls == []


@pytest.mark.parametrize("discovery,version", [(40, "1.0.0"), (41, "1.1.0"), (42, "1.2.0")])
def test_valid_input_still_needs_exact_approval_and_replays_once(tmp_path, discovery, version):
    env, calls = environment(tmp_path), []
    registry = registry_for(discovery, calls)
    executor = _executor(env, registry)
    payload = {"action": "create", "capsule_id": "worker-one", "parent_capsule_id": "rocko",
               "capsule_kind": "worker", "origin": "delegated", "name": "Worker",
               "objective": "Bounded input check", "command_id": "create-worker-one"}
    call = invocation(env, json.dumps(payload), version=version)
    assert executor.validate_invocation_authority(call, env.binding).approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    assert calls == []
    exact = approval(env, call)
    with pytest.raises(MediatedToolPermissionDenied, match="another invocation"):
        executor.approve(call, env.binding, replace(exact, invocation_sha256="0" * 64))
    executor.approve(call, env.binding, exact)
    outcome = executor.execute(call, env.binding)
    reconstructed = _executor(env, registry_for(discovery, calls))
    replayed = reconstructed.execute(call, env.binding)
    assert outcome.receipt.approval_id == exact.approval_id
    assert replayed.receipt.replayed and replayed.result == outcome.result
    assert calls == [{"principal_id": "capsule/rocko", "payload": payload}]


@pytest.mark.parametrize("version,expected", [
    # Pin refreshed after Wave 17/LRN4 shared workflow-tool text updates (matching test_workflow_recovery_preview.py).
    (1, "2bdc4bcb87c68e247a272480fe604fefadec50bb0afb4d310dd401e599cfd531"),
    # Pin refreshed after Wave 17/LRN4 shared workflow-tool text updates (matching test_workflow_recovery_preview.py).
    (40, "73d08059a5035d7167c66f62cd28e05e5b72e7203bd7c7027bb670c061ce2e3f"),
])
def test_saved_catalog_bytes_and_missing_validator_remain_exact(version, expected):
    registry = registry_for(version, [])
    assert registry.catalog_sha256 == expected
    entry = registry.resolve(TOOL, "1.0.0")
    assert entry.argument_validator is None
    assert entry.validate_arguments({"payload_json": "{}"}) == {"payload_json": "{}"}


def test_old_pending_approval_retains_postapproval_failure_on_reconstruction(tmp_path):
    env, calls = environment(tmp_path), []
    call = invocation(env, '{"action":', version="1.0.0")
    executor = _executor(env, registry_for(40, calls))
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    executor = _executor(env, registry_for(40, calls))
    executor.approve(call, env.binding, approval(env, call))
    for replayed in (False, True):
        with pytest.raises(MediatedToolExecutionError) as failure:
            executor.execute(call, env.binding)
        assert failure.value.code == "handler_failed"
        assert failure.value.receipt.replayed is replayed
    assert [e.event_type for e in executor.events_for_invocation(call.invocation_id)] == [
        "mediated_tool.approval_required", "mediated_tool.approved", "mediated_tool.prepared", "mediated_tool.failed"]
    assert calls == []


def test_new_catalog_changes_only_generic_orchestrator_definition_and_validation():
    old, new = registry_for(40, []), registry_for(41, [])
    # Exact definitions are independent of policy enrollment or model schema paging.
    differences = []
    for name, old_entry in old._entries.items():
        new_entry = new._entries[name]
        if old_entry.definition.as_dict() != new_entry.definition.as_dict():
            differences.append(name)
        assert (new_entry.argument_validator is not None) is (name == TOOL)
    assert differences == [TOOL]
    assert old._entries[TOOL].definition.implementation_sha256 != new._entries[TOOL].definition.implementation_sha256


def test_bounded_context_reader_preserves_registered_validator(tmp_path):
    env = _environment(tmp_path)
    original = _fixture_registry(lambda _c, _a: {}).resolve("fixture.operation", "1.0.0")
    definition = replace(original.definition, tool_id=READ_TOOL_ID,
                         argument_schema=original.definition.as_dict()["argument_schema"])
    def reject(_arguments):
        raise ValueError("preserved validator")
    registry = MediatedToolRegistry()
    registry.register(definition, original.handler, argument_validator=reject)
    registry.seal()
    runner = SimpleNamespace(_context_read_definitions={13: definition})
    wrapped = MediatedModelToolTurnRunner._bounded_context_reader(
        runner, _executor(env, registry), {}, context_version=13)
    entry = wrapped.registry.resolve(READ_TOOL_ID, "1.0.0")
    assert entry.argument_validator is reject
    with pytest.raises(ValueError, match="preserved validator"):
        entry.validate_arguments({"value": 1})


@pytest.mark.parametrize("action", [" ", "\u0000", "x" * 32, "\u00e9" * 16])
def test_action_boundary_matches_existing_service_text_contract(action):
    entry = registry_for(41, []).resolve(TOOL, "1.1.0")
    arguments = {"payload_json": json.dumps({"action": action})}
    assert entry.validate_arguments(arguments) == arguments


@pytest.mark.parametrize("discovery", [41, 42])
def test_rejected_input_survives_interruption_and_returns_repair_feedback(tmp_path, discovery):
    env, calls = environment(tmp_path), []
    entry = registry_for(discovery, calls).resolve(TOOL, "1.1.0" if discovery == 41 else "1.2.0")
    registry = MediatedToolRegistry()
    registry.register(entry.definition, entry.handler, argument_validator=entry.argument_validator)
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, [
        ("", (ModelToolCall("bad-json", "application_orchestrators_manage", {"payload_json": "{}"}),)),
        ("The request was rejected before approval; no workflow started.", ()),
    ])
    runner, executor = _turn_runner(env, provider, registry)
    context_messages = runner._context_messages
    def interrupt(base, messages, sha, turn, promoted, **kwargs):
        if turn == 2:
            raise RuntimeError("interrupted after rejection")
        return context_messages(base, messages, sha, turn, promoted, **kwargs)
    runner._context_messages = interrupt
    request = _request("generic-input-recovery")
    with pytest.raises(RuntimeError, match="interrupted after rejection"):
        runner.run(request)
    runner, executor = _turn_runner(env, provider, registry)
    result = runner.run(request)
    assert result.tool_call_count == 1 and len(result.tool_receipts) == 1
    receipt = result.tool_receipts[0]
    assert receipt.replayed and receipt.error_code == "invalid_arguments" and receipt.decision == "deny"
    assert receipt.approval_id is None and receipt.prepared_event_hash is None
    assert calls == [] and len(provider.requests) == 2
    feedback = json.loads(next(m.content for m in provider.requests[1].messages if m.role == "tool"))
    assert feedback["receipt"]["error_code"] == "invalid_arguments"
    assert "tool.schema" in feedback["failure"] and "Nothing was approved or executed" in feedback["failure"]
    assert runner.run(request).replayed and len(provider.requests) == 2
