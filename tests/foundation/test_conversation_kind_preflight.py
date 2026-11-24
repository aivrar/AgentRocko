"""Impossible child conversation inputs fail before effects and remain safe to recover."""
from dataclasses import replace
import json

import pytest

from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
from .test_capsule_creation_admission import coordinated, ORIGIN
from .test_conversation_branches import setup, request
from .test_management_capabilities_projection import _registry
from .test_mediated_application_services import _specialist_service
from .test_mediated_tool_execution import _executor
from .test_orchestrator_tool_preflight import approval, environment
from .test_workflow_settled_read_recovery import _safe_failure


CREATE = "application.orchestrators.create"
MANAGE = "application.orchestrators.manage"


def _call(env, payload, *, generic, name="create-check"):
    if generic:
        return env.invocation(name, tool_id=MANAGE, tool_version="1.3.0",
                              arguments={"payload_json": json.dumps(payload)})
    # These fields are fixed by the typed projection, not model arguments.
    arguments = {key: value for key, value in payload.items()
                 if key not in {"action", "parent_capsule_id", "origin", "isolation_level"}}
    return env.invocation(name, tool_id=CREATE, arguments=arguments)


@pytest.mark.parametrize("generic", [False, True], ids=["typed", "generic"])
@pytest.mark.parametrize("kind", ["worker", "reviewer"])
def test_invalid_kind_rejects_before_effects_recovers_and_corrects_without_spending_slot(tmp_path, monkeypatch, generic, kind):
    fabric, model, services, _ = setup(tmp_path / "service")
    _, journal = coordinated(fabric, monkeypatch)
    env = environment(tmp_path / "executor")
    registry = _registry(services, discovery=45, allowed=("orchestrators.manage",))
    executor = _executor(env, registry)
    payload = {**request("sterile", child="child"), "capsule_kind": kind, "capability_ids": []}
    call = _call(env, payload, generic=generic)
    before = fabric.agent_graph.snapshot()
    for validate in (lambda: executor.validate_invocation_authority(call, env.binding),
                     lambda: executor.approve(call, env.binding, approval(env, call))):
        with pytest.raises(ValueError, match="Omit conversation entirely"):
            validate()
        assert executor.events_for_invocation(call.invocation_id) == ()
    hashes = []
    for replayed in (False, True):
        with pytest.raises(MediatedToolExecutionError) as caught:
            executor.execute(call, env.binding)
        error, receipt = caught.value, caught.value.receipt
        assert error.code == "invalid_arguments" and receipt.decision == "deny"
        assert "Omit conversation entirely" in error.failure_detail
        assert receipt.prepared_event_hash is None and receipt.approval_id is None
        assert receipt.result_artifact is None and receipt.replayed is replayed
        hashes.append(receipt.terminal_event_hash)
    assert hashes[0] == hashes[1]
    assert fabric.agent_graph.snapshot() == before
    assert not journal._events("root", journal.root_id(ORIGIN))
    events = list(env.event_store.read_stream(env.graph.stream_id))
    assert [event.event_type for event in events if event.event_type.startswith("mediated_tool.")] == [
        "mediated_tool.failed",
    ]
    assert _safe_failure(monkeypatch, env, registry, call, events) == ("retry", "transport_error")
    # The same creation identity/command can be corrected; nothing was reserved.
    corrected = {key: value for key, value in payload.items() if key != "conversation"}
    fixed = _call(env, corrected, generic=generic, name="corrected-create")
    if generic:
        with pytest.raises(MediatedToolApprovalRequired):
            executor.execute(fixed, env.binding)
        executor.approve(fixed, env.binding, approval(env, fixed))
    result = executor.execute(fixed, env.binding)
    assert result.result["result"]["capsule"]["capsule_id"] == "child"
    assert executor.execute(fixed, env.binding).receipt.replayed
    # Generic creation retains explicit effect approval and does not consume a coordination slot.
    if generic:
        assert not journal._events("root", journal.root_id(ORIGIN))
    else:
        assert set(journal.root(journal.root_id(ORIGIN))["capsules"]) == {"child"}
    assert model.requests == []


@pytest.mark.parametrize("generic", [False, True], ids=["typed", "generic"])
def test_valid_sterile_sub_orchestrator_creation_still_uses_existing_service(tmp_path, monkeypatch, generic):
    fabric, model, services, _ = setup(tmp_path / "service")
    _, journal = coordinated(fabric, monkeypatch)
    env = environment(tmp_path / "executor")
    executor = _executor(env, _registry(services, discovery=45, allowed=("orchestrators.manage",)))
    call = _call(env, {**request("sterile"), "capability_ids": []}, generic=generic)
    if generic:
        with pytest.raises(MediatedToolApprovalRequired):
            executor.execute(call, env.binding)
        executor.approve(call, env.binding, approval(env, call))
    result = executor.execute(call, env.binding)
    assert result.result["result"]["capsule"]["capsule_kind"] == "sub_orchestrator"
    assert result.result["result"]["conversation"]["mode"] == "sterile"
    assert result.result["result"]["conversation"]["automatic_memory"] is False
    assert executor.execute(call, env.binding).receipt.replayed
    if not generic:
        assert set(journal.root(journal.root_id(ORIGIN))["capsules"]) == {"branch"}
    assert model.requests == []


def test_omitted_conversation_and_permitted_generic_null_defaults_remain_valid(tmp_path):
    fabric, model, services, _ = setup(tmp_path / "service")
    env = environment(tmp_path / "executor")
    executor = _executor(env, _registry(services, discovery=45, allowed=("orchestrators.manage",)))
    payload = {key: value for key, value in request("sterile", child="plain").items() if key != "conversation"}
    payload.update(capsule_kind="worker", can_create_children=None, model_route_ref=None, share_with_creator=None)
    call = _call(env, payload, generic=True)
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    executor.approve(call, env.binding, approval(env, call))
    assert executor.execute(call, env.binding).result["result"]["capsule"]["capsule_kind"] == "worker"
    assert model.requests == []
    # A present null conversation is not omission. The wrong-kind combination
    # rejects before approval, while sub-orchestrator options keep service validation.
    entry = executor.registry.resolve(MANAGE, "1.3.0")
    with pytest.raises(ValueError, match="Omit conversation entirely"):
        entry.validate_arguments({"payload_json": json.dumps({**payload, "conversation": None})})
    sub = {**payload, "capsule_kind": "sub_orchestrator", "conversation": None}
    assert entry.validate_arguments({"payload_json": json.dumps(sub)})


def test_saved_typed_failure_keeps_prepared_receipt_and_cannot_claim_safe_recovery(tmp_path, monkeypatch):
    fabric, model, services, _ = setup(tmp_path / "service")
    _, journal = coordinated(fabric, monkeypatch)
    env = environment(tmp_path / "executor")
    env = replace(env, binding=replace(env.binding, policy_version="2.59.0"))
    registry = _registry(services, discovery=44, allowed=("orchestrators.manage",))
    executor = _executor(env, registry)
    call = _call(env, {**request("sterile"), "capsule_kind": "worker", "capability_ids": []}, generic=False)
    before = fabric.agent_graph.snapshot()
    for replayed in (False, True):
        with pytest.raises(MediatedToolExecutionError) as caught:
            executor.execute(call, env.binding)
        assert caught.value.code == "handler_failed"
        assert caught.value.receipt.prepared_event_hash is not None
        assert caught.value.receipt.replayed is replayed
    assert fabric.agent_graph.snapshot() == before
    assert not journal._events("root", journal.root_id(ORIGIN))
    events = list(env.event_store.read_stream(env.graph.stream_id))
    with pytest.raises(ValueError, match="prior_tool_effect_prevents_replay"):
        _safe_failure(monkeypatch, env, registry, call, events)
    assert model.requests == []


def test_versioned_guard_fingerprints_and_help_do_not_mutate_retained_schemas(monkeypatch):
    import agent_rocko.conversation_branches as branches

    services = _specialist_service("orchestrators.manage", [])
    before = {v: _registry(services, discovery=v).catalog_sha256 for v in (27, 28, 29, 43, 44)}
    original_schema = json.dumps(branches.CONVERSATION_CREATE_SCHEMA, sort_keys=True)
    original_v27 = json.dumps(branches.CONVERSATION_CREATE_SCHEMA_V27, sort_keys=True)
    old, new = _registry(services, discovery=44), _registry(services, discovery=45)
    assert [key for key in old._entries if old._entries[key].definition.as_dict()
            != new._entries[key].definition.as_dict()] == [MANAGE, CREATE]
    request45 = _typed_request(CREATE, "capsule/rocko", discovery_version=45)
    assert request45["description"].startswith("Omit conversation entirely")
    assert "Omit conversation entirely" in request45["schema"]["properties"]["capsule_kind"]["description"]
    assert "Omit conversation entirely" in request45["schema"]["properties"]["conversation"]["description"]
    assert json.dumps(branches.CONVERSATION_CREATE_SCHEMA, sort_keys=True) == original_schema
    assert json.dumps(branches.CONVERSATION_CREATE_SCHEMA_V27, sort_keys=True) == original_v27
    assert {v: _registry(services, discovery=v).catalog_sha256 for v in before} == before
    monkeypatch.setattr(branches, "CONVERSATION_KIND_ERROR", branches.CONVERSATION_KIND_ERROR + " (revised)")
    changed = _registry(services, discovery=45)
    for tool, version in ((MANAGE, "1.3.0"), (CREATE, "1.0.0")):
        assert changed.resolve(tool, version).definition.implementation_sha256 != new.resolve(tool, version).definition.implementation_sha256
    assert _registry(services, discovery=44).catalog_sha256 == before[44]
