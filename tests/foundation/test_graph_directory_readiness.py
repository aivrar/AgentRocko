"""Qualification of large retained graphs and long chat/archive boundaries."""
import json
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.harness_event_store import session_stream_id
from .test_orchestrator_fabric import _fabric, _capacity_fabric


def _child(fabric, name):
    fabric.create_capsule(
        capsule_id=name, parent_capsule_id="rocko", capsule_kind="sub_orchestrator",
        origin="user", name=name, objective="Private objective " + name,
        isolation_level="logical", project_ids=(), capability_ids=("history.read",),
        can_create_children=False, max_descendant_depth=0, command_id="create-" + name,
    )


def test_large_graph_directory_skips_payload_serialization_and_preserves_restart(tmp_path, monkeypatch):
    fabric = _fabric(tmp_path)
    for index in range(9):
        _child(fabric, f"child-{index}")
    for capsule in fabric.agent_graph.snapshot().capsules:
        for index in range(8):
            fabric._prepare_chat_mailbox(
                capsule=capsule, request_id=f"large-{capsule.capsule_id}-{index}",
                prompt=f"Exact retained message {capsule.capsule_id} {index} " + "x" * 29900,
            )
    full = fabric.snapshot()
    full_bytes = len(json.dumps(full).encode())
    assert full_bytes > 2 * 1024 * 1024
    message_class = type(fabric.agent_graph.snapshot().mailboxes[0].messages[0])
    with monkeypatch.context() as patch:
        def forbidden(_self):
            raise AssertionError("directory must not serialize message bodies")
        patch.setattr(message_class, "as_dict", forbidden)
        directory = fabric.snapshot(view="directory")
    directory_bytes = len(json.dumps(directory).encode())
    assert directory_bytes < full_bytes // 50
    assert directory["capsules"] == full["capsules"]
    assert [item["message_count"] for item in directory["mailboxes"]] == [8] * 10
    restarted = _fabric(tmp_path, build_id="build-two")
    restored = restarted.snapshot(view="directory")
    # Only the checkpoint projection legitimately changes: it is now restored.
    assert {k: v for k, v in restored.items() if k != "checkpoint"} == {
        k: v for k, v in directory.items() if k != "checkpoint"
    }
    assert restored["checkpoint"]["revision"] == directory["checkpoint"]["revision"]
    assert restored["checkpoint"]["restored"] is True
    assert restored["checkpoint"]["state"] == "available"
    assert restarted.capsule("child-3")["mailbox"] == next(
        item for item in full["mailboxes"] if item["owner_agent_id"] == "child-3"
    )
    print(f"GRAPH_BYTES full={full_bytes} directory={directory_bytes}")


@pytest.mark.parametrize("principal", ["first-party-ui:test", "capsule/rocko", "unrelated-user"])
def test_graph_service_enforces_content_authority_and_live_revocation(tmp_path, principal):
    fabric = _fabric(tmp_path)
    _child(fabric, "private-child")
    capsule = next(c for c in fabric.agent_graph.snapshot().capsules if c.capsule_id == "private-child")
    fabric._prepare_chat_mailbox(capsule=capsule, request_id="private-input", prompt="private mailbox secret")
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext("graph-test", ApplicationPrincipal.internal(principal, ("orchestrators:read",)))
    for payload in ({"action": "snapshot"}, {"action": "capsule", "capsule_id": "private-child"}):
        response = registry.invoke("orchestrators.read", context, payload)
        assert response.status == 403
        assert "private mailbox secret" not in str(response)
    response = registry.invoke("orchestrators.read", context, {"action": "snapshot", "view": "directory"})
    assert response.status == 200
    assert {item["capsule_id"] for item in response.result["capsules"]} == (
        set() if principal == "unrelated-user" else {"rocko"}
    )
    assert "Private objective private-child" not in str(response.result)
    assert "private mailbox secret" not in str(response.result)
    kind = "capsule" if principal.startswith("capsule/") else "user"
    grantee = principal.removeprefix("capsule/") if kind == "capsule" else (
        "user" if principal.startswith("first-party-ui:") else principal
    )
    fabric.grant_visibility(
        grant_id="private-share", subject_capsule_id="private-child", grantee_kind=kind,
        grantee_id=grantee, scope_kind="capsule", scope_id="private-child",
        permissions=("read_content",), command_id="grant-private-share", expires_at_ns=None,
    )
    detail = registry.invoke("orchestrators.read", context, {"action": "capsule", "capsule_id": "private-child"})
    assert detail.status == 200 and "private mailbox secret" in str(detail.result)
    permitted = registry.invoke("orchestrators.read", context, {"action": "snapshot", "view": "directory"})
    assert "private-child" in {item["capsule_id"] for item in permitted.result["capsules"]}
    assert "private mailbox secret" not in str(permitted.result)
    fabric.revoke_visibility(grant_id="private-share", command_id="revoke-private-share")
    assert registry.invoke("orchestrators.read", context, {"action": "capsule", "capsule_id": "private-child"}).status == 403
    assert "private-child" not in {
        item["capsule_id"] for item in fabric.snapshot(view="directory", principal_id=principal)["capsules"]
    }


@pytest.mark.parametrize("context_tokens", [16384, 32768])
def test_long_chat_compacts_and_recalls_exact_archive_without_repeating_work(tmp_path, context_tokens):
    fabric, worker = _capacity_fabric(tmp_path)
    worker.context_tokens = context_tokens
    original = "archiveorchid Initial choice: keep the application responsive. " + "old detail " * 220
    prompts = [original] + [f"Turn {index}: " + f"detail-{index} " * 250 for index in range(1, 36)]
    for index, prompt in enumerate(prompts):
        fabric.chat(capsule_id="rocko", request_id=f"long-{index}", prompt=prompt)
    assert len(worker.requests) == 36
    last = worker.requests[-1]
    assert any(prompts[-1] in message.content for message in last.messages)
    encoded_size = len(json.dumps([message.as_dict() for message in last.messages], ensure_ascii=False).encode())
    assert encoded_size < (context_tokens - 2048) * 3
    assert original not in "\n".join(message.content for message in last.messages)
    session = fabric.agent_graph.snapshot().capsules[0].session
    events = fabric.harness.runtime.store.read_stream(session_stream_id(session))
    checkpoints = [event for event in events if "checkpoint" in event.event_type]
    assert len(checkpoints) >= 2
    authority = fabric.history_authority("user")
    fabric.refresh_history(authority=authority, capsule_id="rocko")
    hits = fabric.historical_archive.search("archiveorchid", authority=authority).hits
    assert len(hits) == 1
    recalled = fabric.historical_archive.recall(stream_id=hits[0].stream_id, sequence=hits[0].sequence, authority=authority)
    assert recalled.content == original
    restarted, new_worker = _capacity_fabric(tmp_path)
    replay = restarted.chat(capsule_id="rocko", request_id="long-0", prompt=original)
    assert replay["replayed"] and new_worker.requests == []
    assert restarted.historical_archive.search("archiveorchid", authority=restarted.history_authority("user")).hits == hits
    print(f"LONG_CHAT context_tokens={context_tokens} turns=36 checkpoint_events={len(checkpoints)} final_prompt_bytes={encoded_size}")


def test_schedule_browser_snapshot_preserves_exact_nanoseconds_without_changing_native_contract(tmp_path):
    fabric = _fabric(tmp_path)
    # Keep exact sub-second digits but stay in the future: a fixed epoch value
    # (2026-09-21) expired and made every new goal's deadline precede creation.
    due = (time.time_ns() // 1_000_000_000 + 30 * 86_400) * 1_000_000_000 + 123_456_789
    fabric.create_goal(goal_id="precise-goal", owner_capsule_id="rocko", parent_goal_id=None,
                       objective="Keep exact time", acceptance_check_ids=("time-check",), deadline_at_ns=due + 1,
                       command_id="precise-goal-create")
    fabric.create_schedule(schedule_id="precise-schedule", owner_capsule_id="rocko", goal_id="precise-goal",
                           schedule_kind="interval", interval_ns=60_000_000_001, next_due_at_ns=due,
                           enabled=True, command_id="precise-schedule-create")
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext("graph-exact", ApplicationPrincipal.internal("first-party-ui:test", ("orchestrators:read",)))
    native_before = fabric.snapshot()
    exact = registry.invoke("orchestrators.read", context, {"action": "snapshot", "view": "directory", "time_format": "decimal"})
    assert exact.status == 200
    assert exact.result["schedules"][0]["next_due_at_ns"] == str(due)
    assert exact.result["schedules"][0]["interval_ns"] == "60000000001"
    assert exact.result["goals"][0]["deadline_at_ns"] == str(due + 1)
    default = registry.invoke("orchestrators.read", context, {"action": "snapshot", "view": "directory"})
    assert default.result["schedules"][0]["next_due_at_ns"] == due
    assert fabric.snapshot() == native_before
    invalid = registry.invoke("orchestrators.read", context, {"action": "snapshot", "time_format": "float"})
    assert invalid.status == 400
    mutation = ApplicationServiceContext("schedule-edit", ApplicationPrincipal.internal("user", ("orchestrators:manage",)))
    edited = registry.invoke("orchestrators.manage", mutation, {
        "action": "update_schedule", "schedule_id": "precise-schedule", "interval_ns": "60000000001",
        "next_due_at_ns": str(due + 7), "enabled": False, "command_id": "precise-schedule-edit",
    })
    assert edited.status == 200
    retained = fabric.snapshot()["schedules"][0]
    assert retained["next_due_at_ns"] == due + 7 and retained["interval_ns"] == 60_000_000_001
    assert retained["enabled"] is False


def test_identity_read_skips_mailbox_serialization_and_keeps_content_authority(tmp_path, monkeypatch):
    fabric = _fabric(tmp_path)
    _child(fabric, "private-identity")
    capsule = next(c for c in fabric.agent_graph.snapshot().capsules if c.capsule_id == "private-identity")
    fabric._prepare_chat_mailbox(capsule=capsule, request_id="identity-input", prompt="retained private mailbox")
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext("identity-test", ApplicationPrincipal.internal("first-party-ui:test", ("orchestrators:read",)))
    payload = {"action": "capsule", "capsule_id": "private-identity", "view": "identity"}
    assert registry.invoke("orchestrators.read", context, payload).status == 403
    fabric.grant_visibility(grant_id="identity-share", subject_capsule_id="private-identity",
        grantee_kind="user", grantee_id="user", scope_kind="capsule", scope_id="private-identity",
        permissions=("receive_summary",), command_id="identity-summary", expires_at_ns=None)
    assert registry.invoke("orchestrators.read", context, payload).status == 403
    fabric.grant_visibility(grant_id="identity-content", subject_capsule_id="private-identity",
        grantee_kind="user", grantee_id="user", scope_kind="capsule", scope_id="private-identity",
        permissions=("read_content",), command_id="identity-content", expires_at_ns=None)
    mailbox_type = type(fabric.agent_graph.snapshot().mailboxes[0])
    with monkeypatch.context() as patch:
        def forbidden(_self):
            raise AssertionError("identity reads must not serialize retained mailbox content")
        patch.setattr(mailbox_type, "as_dict", forbidden)
        identity = registry.invoke("orchestrators.read", context, payload)
        assert identity.status == 200
        assert set(identity.result) == {"capsule"}
        assert identity.as_dict()["result"]["capsule"] == capsule.as_dict()
    full = registry.invoke("orchestrators.read", context, {"action": "capsule", "capsule_id": "private-identity"})
    assert full.status == 200 and "retained private mailbox" in str(full.result["mailbox"])
    assert fabric.capsule("private-identity") == full.as_dict()["result"]
    fabric.revoke_visibility(grant_id="identity-content", command_id="identity-revoke")
    assert registry.invoke("orchestrators.read", context, payload).status == 403
    assert registry.invoke("orchestrators.read", context, {**payload, "view": "summary"}).status == 400
