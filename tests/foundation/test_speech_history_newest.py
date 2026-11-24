"""Chronological Speech pages retain stable ownership and the legacy cursor."""
from .test_tts_operation_history import context, save, setup


def test_newest_history_uses_creation_time_and_stable_ties(tmp_path, monkeypatch):
    registry, authority = setup(tmp_path)
    clock = [1_000_000_000]
    monkeypatch.setattr("agent_rocko.job_document_store.time.time_ns", lambda: clock[0])
    save(authority, "z-old")
    clock[0] = 2_000_000_000
    save(authority, "a-new")
    save(authority, "y-new")
    clock[0] = 3_000_000_000
    save(authority, "foreign", "capsule/other")
    registry, authority = setup(tmp_path)
    first = registry.invoke("tts.synthesize", context(), {"action": "history", "order": "newest", "limit": 2}).result
    assert [row["operation_id"] for row in first["operations"]] == ["y-new", "a-new"]
    assert first["has_more"] and first["next_cursor"] == "a-new"
    current = authority.store.load("tts:a-new")
    authority.store.delete(current.document_id, expected_revision=current.revision,
        command_id="delete-page-cursor", confirmation=f"delete:{current.document_id}:{current.revision}")
    clock[0] = 4_000_000_000
    save(authority, "later")
    second = registry.invoke("tts.synthesize", context(), {"action": "history", "order": "newest", "limit": 2,
        "after_operation_id": first["next_cursor"]}).result
    assert [row["operation_id"] for row in second["operations"]] == ["z-old"]
    assert not second["has_more"]
    assert [row["operation_id"] for row in registry.invoke("tts.synthesize", context(),
        {"action": "history"}).result["operations"]] == ["later", "y-new", "z-old"]
    for payload in ({"action": "history", "order": "wrong"}, {"action": "history", "order": ["newest"]},
                    {"action": "history", "order": "newest", "after_operation_id": "foreign"}):
        assert not registry.invoke("tts.synthesize", context(), payload).ok
