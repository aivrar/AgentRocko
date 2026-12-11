"""Behavior at the durable memory transaction and visibility boundaries."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryConflict, MemoryCapacityError
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry


def save(store, **overrides):
    return store.save(**{ "capsule_id": "rocko", "memory_id": "fact", "expected_revision": 0,
        "kind": "knowledge", "title": "Project decisions", "content": "Portable café repository",
        "tags": ["project"], "source": "manual", "outcome": "unknown", "archived": False,
        "command_id": "first", "actor": "user", "check": lambda: None, **overrides})


def search(store, **overrides):
    return store.search(**{"capsule_id": "rocko", "check": lambda: None, **overrides})


def test_revision_search_archive_and_exact_retry_survive_reopen(tmp_path):
    path = tmp_path / "lazy" / "memory.sqlite3"
    store = CapsuleMemoryStore(path)
    assert not path.parent.exists()
    original = save(store)["record"]
    save(store, expected_revision=1, command_id="edit", content="Portable changed café", tags=["project", "project"])
    reopened = CapsuleMemoryStore(path)
    assert save(reopened) == {"record": original, "replayed": True}
    assert reopened.get(capsule_id="rocko", memory_id="fact", revision=1, check=lambda: None) == original
    assert search(reopened, query="CAFÉ changed")["hits"][0]["revision"] == 2
    assert search(reopened, query='café" OR "nonexistent')["hits"] == []
    save(reopened, expected_revision=2, command_id="archive", archived=True)
    assert search(reopened)["hits"] == []
    assert search(reopened, query="café", archived=True)["hits"][0]["archived"] is True
    assert search(reopened, capsule_id="sibling", query="café")["hits"] == []
    save(reopened, expected_revision=3, command_id="restore")
    assert search(reopened)["hits"][0]["revision"] == 4
    with pytest.raises(MemoryConflict, match="different content"):
        save(reopened, content="different")


def test_concurrent_first_use_and_competing_edits_have_one_winner(tmp_path):
    path = tmp_path / "memory.sqlite3"
    barrier = threading.Barrier(2)
    def write(index):
        barrier.wait()
        try:
            return save(CapsuleMemoryStore(path), command_id=f"writer-{index}")["record"]["revision"]
        except MemoryConflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, range(2)))
    assert sorted(map(str, results)) == ["1", "conflict"]
    assert search(CapsuleMemoryStore(path))["capacity"]["revisions"] == 1


def test_cancelled_or_revoked_save_rolls_back_content_index_and_receipt(tmp_path):
    store = CapsuleMemoryStore(tmp_path / "memory.sqlite3")
    save(store)
    checks = []
    def revoked():
        checks.append(1)
        if len(checks) == 2:
            raise PermissionError("grant revoked before commit")
    with pytest.raises(PermissionError):
        save(store, expected_revision=1, command_id="second", content="rejected value", check=revoked)
    assert search(store, query="rejected")["hits"] == []
    assert search(store)["capacity"]["revisions"] == 1
    assert save(store, expected_revision=1, command_id="second")["record"]["revision"] == 2


def test_capacity_rejects_new_content_and_retains_read_and_replay(tmp_path):
    path = tmp_path / "memory.sqlite3"
    normal = CapsuleMemoryStore(path)
    original = save(normal)
    full = CapsuleMemoryStore(path, max_retained_bytes=search(normal)["capacity"]["bytes"])
    with pytest.raises(MemoryCapacityError):
        save(full, expected_revision=1, command_id="second")
    assert save(full)["record"] == original["record"]
    assert search(full)["capacity"]["revisions"] == 1


@pytest.mark.parametrize("overrides", [
    {"expected_revision": True}, {"content": "😀" * 4097}, {"tags": "wrong"},
    {"archived": 1}, {"memory_id": "../escape"}, {"kind": "system_prompt"},
])
def test_invalid_writes_do_not_create_database(tmp_path, overrides):
    store = CapsuleMemoryStore(tmp_path / "memory.sqlite3")
    with pytest.raises(ValueError):
        save(store, **overrides)
    assert not store.database_path.exists()


def test_page_boundaries_and_corrupt_content_fail_closed(tmp_path):
    store = CapsuleMemoryStore(tmp_path / "memory.sqlite3")
    for number in range(3):
        save(store, memory_id=f"note-{number}", command_id=f"save-{number}")
    page = search(store, limit=2)
    assert [hit["memory_id"] for hit in page["hits"]] == ["note-0", "note-1"]
    assert [hit["memory_id"] for hit in search(store, after_id=page["next_after_id"])["hits"]] == ["note-2"]
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("UPDATE revisions SET document=? WHERE memory_id='note-0'", (b"{}",))
    with pytest.raises(RuntimeError, match="integrity"):
        store.get(capsule_id="rocko", memory_id="note-0", check=lambda: None)
    with pytest.raises(RuntimeError, match="integrity"):
        search(store)


def context(principal="user", **kwargs):
    return ApplicationServiceContext(request_id="memory-test", principal=ApplicationPrincipal.internal(
        principal, ("history:read", "orchestrators:manage")), **kwargs)


def test_service_owner_permissions_read_write_and_cancellation(tmp_path):
    scenario = _Scenario(tmp_path)
    registry = _registry(scenario)
    read = {"action": "memory_search", "capsule_id": "rocko"}
    write = {"action": "memory_save", "capsule_id": "rocko", "memory_id": "fact",
        "expected_revision": 0, "title": "Shared fact", "content": "Data only", "command_id": "save"}
    denied = registry.invoke("history.read", context("capsule/unowned"), read)
    assert denied.status == 403
    assert not scenario.fabric.memory.database_path.exists()
    assert registry.invoke("orchestrators.manage", context("capsule/unowned"), write).status == 403
    saved = registry.invoke("orchestrators.manage", context(), write)
    assert saved.status == 200, saved.error_code
    assert saved.result["record"]["instruction_authority"] is False
    assert registry.invoke("history.read", context("capsule/rocko"), read).status == 200
    assert registry.invoke("history.read", context(), {**read, "limit": "2"}).status == 200
    assert registry.invoke("history.read", context(), {**read, "action": "memory_get", "memory_id": "fact", "revision": "1"}).status == 200
    event = threading.Event(); event.set()
    cancelled = registry.invoke("orchestrators.manage", context(cancel_event=event), {**write, "command_id": "cancelled"})
    assert cancelled.status == 409 and cancelled.error_code == "capability.cancelled"
    assert search(scenario.fabric.memory)["capacity"]["revisions"] == 1

    scenario.fabric.grant_visibility(grant_id="memory-read", subject_capsule_id="rocko",
        grantee_kind="user", grantee_id="collaborator", scope_kind="capsule", scope_id="rocko",
        permissions=("read_content",), expires_at_ns=None, command_id="memory-read-grant")
    shared_write = {**write, "expected_revision": 1, "kind": "shared", "command_id": "share"}
    assert registry.invoke("history.read", context("collaborator"), read).status == 200
    assert registry.invoke("orchestrators.manage", context("collaborator"), shared_write).status == 403
    scenario.fabric.grant_visibility(grant_id="memory-publish", subject_capsule_id="rocko",
        grantee_kind="user", grantee_id="collaborator", scope_kind="capsule", scope_id="rocko",
        permissions=("publish_content",), expires_at_ns=None, command_id="memory-publish-grant")
    assert registry.invoke("orchestrators.manage", context("collaborator"), shared_write).status == 200
    scenario.fabric.revoke_visibility(grant_id="memory-read", command_id="memory-revoke")
    assert registry.invoke("history.read", context("collaborator"), read).status == 403
    assert registry.invoke("orchestrators.manage", context("collaborator"), {
        **shared_write, "expected_revision": 2, "command_id": "revoked"}).status == 403


def test_typed_memory_tools_keep_read_and_effect_authority_separate():
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("history.read", calls), principal_id="capsule/rocko"))
    for action in ("memory_search", "memory_get"):
        tool = registry.resolve(f"application.history.{action}", "1.0.0")
        assert tool.definition.effect == "read_only" and tool.definition.approval_required is False
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("orchestrators.manage", calls), principal_id="capsule/rocko"))
    tool = registry.resolve("application.orchestrators.memory_save", "1.0.0")
    assert tool.definition.effect == "external_effect" and tool.definition.approval_required is True


def test_memory_save_preserves_source_when_omitted_and_clears_when_explicitly_empty(tmp_path):
    from agent_rocko.mediated_application_services import typed_application_payload
    from agent_rocko.mediated_orchestrator_tools import ORCHESTRATOR_TYPED_REQUESTS

    scenario = _Scenario(tmp_path)
    registry = _registry(scenario)
    spec = ORCHESTRATOR_TYPED_REQUESTS["application.orchestrators.memory_save"]

    create_payload = typed_application_payload(
        spec,
        {
            "capsule_id": "rocko",
            "memory_id": "diary-note",
            "expected_revision": 0,
            "title": "Diary",
            "content": "Rev 1",
            "source": "https://github.com/aivrar/AgentRocko/discussions/8",
            "command_id": "cmd-r1",
        },
        capability_id="orchestrators.manage",
    )
    r1 = registry.invoke("orchestrators.manage", context(), create_payload)
    assert r1.status == 200
    assert r1.result["record"]["source"] == "https://github.com/aivrar/AgentRocko/discussions/8"

    # Revising without `source` must preserve the prior source metadata.
    update_omitted = typed_application_payload(
        spec,
        {
            "capsule_id": "rocko",
            "memory_id": "diary-note",
            "expected_revision": 1,
            "title": "Diary",
            "content": "Rev 2",
            "command_id": "cmd-r2",
        },
        capability_id="orchestrators.manage",
    )
    assert "source" not in update_omitted
    r2 = registry.invoke("orchestrators.manage", context(), update_omitted)
    assert r2.status == 200
    assert r2.result["record"]["source"] == "https://github.com/aivrar/AgentRocko/discussions/8"
    # Idempotent replay of omitted source succeeds without conflict.
    r2_replay = registry.invoke("orchestrators.manage", context(), update_omitted)
    assert r2_replay.status == 200 and r2_replay.result["replayed"] is True

    # Explicit empty string still clears source intentionally.
    update_cleared = typed_application_payload(
        spec,
        {
            "capsule_id": "rocko",
            "memory_id": "diary-note",
            "expected_revision": 2,
            "title": "Diary",
            "content": "Rev 3",
            "source": "",
            "command_id": "cmd-r3",
        },
        capability_id="orchestrators.manage",
    )
    r3 = registry.invoke("orchestrators.manage", context(), update_cleared)
    assert r3.status == 200
    assert r3.result["record"]["source"] == ""
