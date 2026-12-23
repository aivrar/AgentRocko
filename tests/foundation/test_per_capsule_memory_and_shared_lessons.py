"""Step A tests: per-capsule memory/auto-lesson DB isolation + navigable Shared Lessons Library."""
from __future__ import annotations

from pathlib import Path
import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore
from agent_rocko.auto_lesson_learning import AUTO_LESSON_TAG, enforce_auto_lesson_cap
from agent_rocko.memory_maintenance import read_policy, save_policy
from agent_rocko.shared_lessons import DEFAULT_LESSON_POLICY, SharedLessonsStore


def _noop():
    return None


def test_per_capsule_memory_db_isolation_lazy_read_clone_transfer_and_delete(tmp_path: Path):
    legacy = tmp_path / "memory.sqlite3"
    cap_dir = tmp_path / "memory_capsules"
    store = CapsuleMemoryStore(legacy, per_capsule_dir=cap_dir)

    # Read-only lookup on unwritten capsule creates ZERO empty DB files.
    empty = store.search(capsule_id="worker-a", check=_noop)
    assert empty["hits"] == []
    assert store.recall(capsule_id="worker-a", prompt="hello", observed_at_ms=1000, check=_noop) is None
    assert read_policy(store=store, capsule_id="worker-a", check=_noop)["revision"] == 0
    assert store.list_capsule_dbs() == []

    # Writing to two capsules creates two completely separate SQLite files.
    store.save(
        capsule_id="worker-a", memory_id="lesson-1", expected_revision=0, kind="episode",
        title="SQLite WAL tip", content="Use per-capsule DBs for zero lock contention",
        tags=[AUTO_LESSON_TAG, "sqlite"], source="test", outcome="succeeded", archived=False,
        command_id="cmd-a1", actor="capsule/worker-a", check=_noop,
        attributes={"category": "tip", "recall_mode": "relevant"},
        episode={"score": 0.9, "learnings": "Per-capsule DBs avoid WAL contention", "session_id": "s1"},
    )
    store.save(
        capsule_id="worker-b", memory_id="note-1", expected_revision=0, kind="block",
        title="Shared block", content="Reusable architectural block",
        tags=["arch"], source="test", outcome="unknown", archived=False,
        command_id="cmd-b1", actor="capsule/worker-b", check=_noop,
        attributes={"category": "fact", "recall_mode": "pinned"},
    )
    assert store.capsule_db_path("worker-a").exists()
    assert store.capsule_db_path("worker-b").exists()
    assert store.capsule_db_path("worker-a") != store.capsule_db_path("worker-b")
    assert len(store.list_capsule_dbs()) == 2

    # Cross-capsule source_block inheritance works across separate DB files!
    store.save(
        capsule_id="worker-a", memory_id="inherited-b", expected_revision=0, kind="block",
        title="Inherited from B", content="", tags=["arch"], source="test", outcome="unknown",
        archived=False, command_id="cmd-a2", actor="capsule/worker-a", check=_noop,
        attributes={"recall_mode": "pinned", "source_block": {"capsule_id": "worker-b", "memory_id": "note-1"}},
        check_source=lambda cid: None,
    )
    recalled = store.recall(
        capsule_id="worker-a", prompt="SQLite", observed_at_ms=5000, check=_noop,
        check_source=lambda cid: None,
    )
    assert recalled is not None and "Reusable architectural block" in recalled and "SQLite WAL tip" in recalled

    # Purging worker-b while worker-a inherits its block preserves the referenced block.
    res_b = store.purge_capsule("worker-b")
    assert res_b["deleted_capsule_db"] is False
    assert res_b["preserved_referenced_records"] == 1

    # Clone worker-a into worker-a-clone carries its memories into a brand-new DB.
    cloned = store.clone_capsule_db("worker-a", "worker-a-clone", check=_noop, check_source=lambda cid: None)
    assert cloned["cloned_records"] == 2
    assert store.capsule_db_path("worker-a-clone").exists()
    assert store.get(capsule_id="worker-a-clone", memory_id="lesson-1", check=_noop)["title"] == "SQLite WAL tip"

    # Transfer worker-a-clone DB to a promoted folder.
    promoted_dir = tmp_path / "promoted"
    tr = store.transfer_capsule_db("worker-a-clone", promoted_dir, move=True)
    assert tr["transferred"] is True and tr["moved"] is True
    assert not store.capsule_db_path("worker-a-clone").exists()
    assert (promoted_dir / store.capsule_db_path("worker-a-clone").name).exists()

    # Purging worker-a (nothing inherits from it) unlinks its standalone SQLite DB completely!
    res_a = store.purge_capsule("worker-a")
    assert res_a["deleted_capsule_db"] is True
    assert not store.capsule_db_path("worker-a").exists()

    # Cleanup policy save/read works cleanly per capsule.
    save_policy(
        store=store, capsule_id="worker-b",
        policy={"enabled": True, "attention": "invalidated", "max_confidence": None, "interval_seconds": 600, "batch_size": 2},
        expected_revision=0, command_id="pol-b1", actor="user", check=_noop, now_ms=1000,
    )
    assert read_policy(store=store, capsule_id="worker-b", check=_noop)["revision"] == 1
    assert enforce_auto_lesson_cap(store, capsule_id="worker-b", now_ms=2000, actor="system:auto-lesson", check=_noop) == 0


def test_per_capsule_memory_migrates_legacy_shared_db_losslessly(tmp_path: Path):
    legacy = tmp_path / "memory.sqlite3"
    # Pre-populate legacy shared DB (without per_capsule_dir).
    old_store = CapsuleMemoryStore(legacy)
    old_store.save(
        capsule_id="rocko", memory_id="runbook", expected_revision=0, kind="note",
        title="Pinned Runbook", content="Important runbook instructions",
        tags=["runbook"], source="user", outcome="unknown", archived=False,
        command_id="legacy-1", actor="user", check=_noop,
        attributes={"category": "fact", "recall_mode": "pinned"},
    )

    # Enable per-capsule sharding: reads see legacy record immediately, first write migrates cleanly!
    sharded = CapsuleMemoryStore(legacy, per_capsule_dir=tmp_path / "memory_capsules")
    assert not sharded.capsule_db_path("rocko").exists()
    assert sharded.get(capsule_id="rocko", memory_id="runbook", check=_noop)["title"] == "Pinned Runbook"

    sharded.save(
        capsule_id="rocko", memory_id="new-note", expected_revision=0, kind="note",
        title="After Migration", content="Stored in rocko standalone DB",
        tags=["v2"], source="user", outcome="unknown", archived=False,
        command_id="sharded-1", actor="user", check=_noop,
    )
    assert sharded.capsule_db_path("rocko").exists()
    assert sharded.get(capsule_id="rocko", memory_id="runbook", check=_noop)["title"] == "Pinned Runbook"
    assert sharded.get(capsule_id="rocko", memory_id="new-note", check=_noop)["title"] == "After Migration"


def test_shared_lessons_library_filtering_sorting_facets_and_user_policy(tmp_path: Path):
    lib = SharedLessonsStore(tmp_path / "shared-lessons.sqlite3")
    assert lib.get_policy()["policy"] == DEFAULT_LESSON_POLICY

    # Default publish mode is 'ask' -> non-user agent publish blocked until user allows 'auto'.
    with pytest.raises(PermissionError, match="requires user approval"):
        lib.publish(
            role_id="reviewer.independent", topic="sql-locks", category="warning",
            title="Check busy timeouts", summary="Always bound lock waits",
            lesson="Check cancellation inside lock retry loops", tags=["sqlite", "locks"],
            source_capsule_id="rev-1", source_orq_id="rocko",
        )

    # User switches policy to allow proactive auto-publishing and isolates private-orq.
    pol = lib.save_policy(
        {
            "personal_auto_lesson_mode": "auto",
            "shared_lesson_publish_mode": "auto",
            "shared_lesson_read_mode": "all",
            "isolated_orq_ids": ["private-game-orq"],
            "max_shared_lessons_per_day": 50,
            "proactive_agent_trigger": True,
        },
        actor="user",
        expected_revision=0,
    )
    assert pol["revision"] == 1

    l1 = lib.publish(
        role_id="reviewer.independent", topic="sql-locks", category="warning",
        title="Bound SQLite lock retry loops", summary="Prevent lock hangs during cancel",
        lesson="Use short busy_timeout slices and call check() on every retry",
        tags=["sqlite", "locks"], source_capsule_id="rev-1", source_orq_id="rocko",
    )
    l2 = lib.publish(
        role_id="worker.application-service", topic="ui-validation", category="tip",
        title="Validate optional host fields", summary="Allow runtime distro fields",
        lesson="Ensure UI view models accept linux_distro and state_filesystem_free_bytes",
        tags=["ui", "validation"], source_capsule_id="wrk-1", source_orq_id="rocko",
    )
    # Isolated orq lesson stays strictly scoped to 'orq'!
    l3 = lib.publish(
        role_id="worker.application-service", topic="secret-game", category="pattern",
        title="Private level loader", summary="Internal game asset rule",
        lesson="Keep level JSON under game/levels",
        tags=["game"], source_capsule_id="game-w1", source_orq_id="private-game-orq",
        scope="global",
    )
    assert l3["scope"] == "orq"

    # Upvote l2 so usefulness sorting ranks it above l1.
    lib.mark_helpful(l2["lesson_id"])
    lib.mark_helpful(l2["lesson_id"])
    lib.mark_helpful(l1["lesson_id"])

    # Global browse sorted by usefulness sees l2 then l1 (and hides private-game-orq from rocko!).
    glob = lib.search(role_id="all", order="usefulness", caller_orq_id="rocko")
    assert [x["lesson_id"] for x in glob["lessons"]] == [l2["lesson_id"], l1["lesson_id"]]

    # Private orq sees its own private lesson too!
    priv = lib.search(role_id="all", order="recent", caller_orq_id="private-game-orq")
    assert l3["lesson_id"] in [x["lesson_id"] for x in priv["lessons"]]

    # Role-specific filter + Porter stemming FTS5 search ('locking' matches 'locks').
    rev_hits = lib.search(query="locking", role_id="reviewer.independent", order="relevance", caller_orq_id="rocko")
    assert [x["lesson_id"] for x in rev_hits["lessons"]] == [l1["lesson_id"]]

    # Facets return navigable counts for roles, topics, categories, tags.
    facets = lib.facets()
    assert facets["total"] == 3
    assert any(r["value"] == "reviewer.independent" and r["count"] == 1 for r in facets["roles"])
    assert any(t["value"] == "sqlite" for t in facets["tags"])


def test_workflow_backup_lesson_auto_mirrors_to_shared_lessons_only_when_auto(tmp_path: Path):
    from types import SimpleNamespace
    from agent_rocko.auto_lesson_learning import record_workflow_backup_lesson

    mem = CapsuleMemoryStore(tmp_path / "memory.sqlite3", per_capsule_dir=tmp_path / "capsules")
    shared = SharedLessonsStore(tmp_path / "shared-lessons.sqlite3")
    fabric = SimpleNamespace(memory=mem, shared_lessons=shared)

    snap = {
        "workflow_id": "wf-mirror-test-1",
        "status": "accepted",
        "config": {"owner_capsule_id": "sub-orq-core-eng", "workflow_id": "wf-mirror-test-1"},
        "rounds": [
            {"workloads": [{"role": "worker", "prompt": "Build optional MIDI pack"}]},
            {"workloads": [{"role": "worker", "prompt": "Fix manifest"}]},
        ],
    }

    # 1. Under default 'ask' policy, workflow auto-lesson stays in capsule memory only.
    record_workflow_backup_lesson(fabric, snap, {"status": "accepted"})
    assert shared.facets()["total"] == 0

    # 2. Under 'auto' policy, workflow auto-lesson mirrors cleanly into shared_lessons!
    shared.save_policy(
        {**DEFAULT_LESSON_POLICY, "shared_lesson_publish_mode": "auto"},
        actor="user",
        expected_revision=0,
    )
    snap2 = {**snap, "workflow_id": "wf-mirror-test-2", "config": {"owner_capsule_id": "sub-orq-core-eng", "workflow_id": "wf-mirror-test-2"}}
    record_workflow_backup_lesson(fabric, snap2, {"status": "accepted"})
    found = shared.search(query="MIDI", role_id="all", caller_orq_id="rocko")
    assert found["total"] == 1
    assert found["lessons"][0]["lesson_id"] == "auto-wf-wf-mirror-test-2"
