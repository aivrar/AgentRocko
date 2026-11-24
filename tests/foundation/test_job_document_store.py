from __future__ import annotations

import sqlite3

import pytest

from agent_rocko.job_document_store import (
    MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentIntegrityError,
    JobDocumentMigrationRegistry,
    TransientJobDocumentStore,
)


def test_durable_job_document_cas_history_idempotency_and_restart(tmp_path):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    created = store.create(
        "project-1",
        {"title": "first", "clips": []},
        document_schema="vme.project",
        document_schema_version=1,
        command_id="create-project-1",
        created_at_ns=100,
    )
    replay = store.create(
        "project-1",
        {"clips": [], "title": "first"},
        document_schema="vme.project",
        document_schema_version=1,
        command_id="create-project-1",
        created_at_ns=200,
    )
    assert replay.revision == created.revision == 1
    assert replay.generation == created.generation

    saved = store.save(
        "project-1",
        {"title": "second", "clips": ["clip-1"]},
        expected_revision=1,
        command_id="save-project-1-r2",
        changed_at_ns=200,
    )
    with pytest.raises(JobDocumentConflict) as error:
        store.save(
            "project-1",
            {"title": "stale"},
            expected_revision=1,
            command_id="stale-save",
        )
    assert error.value.current_revision == 2
    assert [item.action for item in store.history("project-1")] == ["create", "save"]
    restarted = DurableJobDocumentStore(path).load("project-1")
    assert restarted == saved
    assert store.load("project-1", revision=1).document["title"] == "first"


def test_job_document_lkg_recovery_migration_and_tombstone(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "documents.sqlite3")
    current = store.create(
        "workflow-1",
        {"name": "good"},
        document_schema="creator.workflow",
        document_schema_version=1,
        command_id="create-workflow",
        created_at_ns=100,
    )
    current = store.mark_last_known_good(
        "workflow-1",
        expected_revision=current.revision,
        command_id="mark-good",
        changed_at_ns=110,
    )
    current = store.save(
        "workflow-1",
        {"name": "bad"},
        expected_revision=current.revision,
        command_id="save-bad",
        changed_at_ns=120,
    )
    current = store.recover(
        "workflow-1",
        expected_revision=current.revision,
        command_id="recover-good",
        changed_at_ns=130,
    )
    assert current.document["name"] == "good"

    migrations = JobDocumentMigrationRegistry()
    migrations.register(
        "creator.workflow",
        1,
        2,
        "add-layout-v2",
        lambda value: {**value, "layout": "timeline"},
    )
    current = store.migrate(
        "workflow-1",
        expected_revision=current.revision,
        target_schema_version=2,
        command_id="migrate-workflow-v2",
        migrations=migrations,
        changed_at_ns=140,
    )
    assert current.document_schema_version == 2
    assert current.document["layout"] == "timeline"

    deleted = store.delete(
        "workflow-1",
        expected_revision=current.revision,
        command_id="delete-workflow",
        confirmation=f"delete:workflow-1:{current.revision}",
        changed_at_ns=150,
    )
    assert deleted.deleted
    with pytest.raises(KeyError, match="deleted"):
        store.load("workflow-1")
    assert store.load("workflow-1", include_deleted=True).deleted


def test_durable_job_document_enumeration_is_ordered_filtered_and_restart_safe(
    tmp_path,
):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    definitions = (
        ("z-last", "vme.project"),
        ("A-first", "creator.workflow"),
        ("a-middle", "vme.project"),
        ("a-removed", "vme.project"),
        ("0-zero", "creator.workflow"),
        ("aa-next", "vme.project"),
    )
    snapshots = {}
    for index, (document_id, document_schema) in enumerate(definitions, 1):
        snapshots[document_id] = store.create(
            document_id,
            {"document_id": document_id},
            document_schema=document_schema,
            document_schema_version=1,
            command_id=f"create-enumerated-{index}",
            created_at_ns=100 + index,
        )
    store.delete(
        "a-removed",
        expected_revision=snapshots["a-removed"].revision,
        command_id="delete-enumerated-removed",
        confirmation="delete:a-removed:1",
        changed_at_ns=200,
    )

    restarted = DurableJobDocumentStore(path)
    observed_ids: list[str] = []
    cursor = None
    while True:
        page = restarted.enumerate_current(
            after_document_id=cursor,
            limit=2,
        )
        assert isinstance(page, tuple)
        if not page:
            break
        page_ids = [snapshot.document_id for snapshot in page]
        assert page_ids == sorted(page_ids)
        if cursor is not None:
            assert all(document_id > cursor for document_id in page_ids)
        observed_ids.extend(page_ids)
        cursor = page_ids[-1]

    expected_live = sorted(
        document_id
        for document_id, _schema_name in definitions
        if document_id != "a-removed"
    )
    assert observed_ids == expected_live
    assert len(observed_ids) == len(set(observed_ids))
    assert [
        snapshot.document_id
        for snapshot in restarted.enumerate_current(
            document_schema="vme.project",
        )
    ] == ["a-middle", "aa-next", "z-last"]
    assert [
        snapshot.document_id
        for snapshot in restarted.enumerate_current(
            after_document_id="a-middle",
            document_schema="vme.project",
            include_deleted=True,
        )
    ] == ["a-removed", "aa-next", "z-last"]


def test_durable_job_document_enumeration_fails_closed_on_corruption(tmp_path):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    for index, document_id in enumerate(("a-valid", "z-corrupt"), 1):
        store.create(
            document_id,
            {"value": document_id},
            document_schema="creator.workflow",
            document_schema_version=1,
            command_id=f"create-corruption-case-{index}",
            created_at_ns=100 + index,
        )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE job_documents SET current_json=? WHERE document_id=?",
            (b'{"value":"tampered"}', "z-corrupt"),
        )

    with pytest.raises(JobDocumentIntegrityError, match="hash mismatch"):
        DurableJobDocumentStore(path).enumerate_current()


@pytest.mark.parametrize(
    ("kwargs", "error_type"),
    (
        ({"after_document_id": ""}, ValueError),
        ({"after_document_id": "bad cursor"}, ValueError),
        ({"after_document_id": "x" * 257}, ValueError),
        ({"document_schema": ""}, ValueError),
        ({"document_schema": "VME.project"}, ValueError),
        ({"document_schema": "x" * 129}, ValueError),
        ({"include_deleted": 1}, TypeError),
        ({"limit": 0}, ValueError),
        ({"limit": True}, ValueError),
        ({"limit": 1.5}, ValueError),
        ({"limit": MAX_JOB_DOCUMENT_ENUMERATION_PAGE + 1}, ValueError),
    ),
)
def test_durable_job_document_enumeration_rejects_invalid_arguments(
    tmp_path,
    kwargs,
    error_type,
):
    store = DurableJobDocumentStore(tmp_path / "documents.sqlite3")
    with pytest.raises(error_type):
        store.enumerate_current(**kwargs)


def test_transient_documents_are_explicitly_non_durable(tmp_path):
    transient = TransientJobDocumentStore(max_documents=2)
    created = transient.create(
        "scratch-1",
        {"prompt": "draft"},
        document_schema="creator.scratch",
        document_schema_version=1,
        created_at_ns=100,
    )
    assert not created.durable
    updated = transient.save(
        "scratch-1",
        {"prompt": "revised"},
        expected_revision=1,
        changed_at_ns=110,
    )
    assert updated.revision == 2
    assert transient.discard("scratch-1")
    with pytest.raises(KeyError):
        transient.load("scratch-1")


def test_recover_rejects_revision_zero_instead_of_restoring_last_known_good(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "documents.sqlite3")
    current = store.create(
        "workflow-1",
        {"name": "first"},
        document_schema="creator.workflow",
        document_schema_version=1,
        command_id="create-workflow",
        created_at_ns=100,
    )
    current = store.save(
        "workflow-1",
        {"name": "second"},
        expected_revision=current.revision,
        command_id="save-second",
        changed_at_ns=110,
    )
    with pytest.raises(ValueError, match="positive"):
        store.recover(
            "workflow-1",
            expected_revision=current.revision,
            command_id="recover-zero",
            revision=0,
            changed_at_ns=120,
        )
    assert store.load("workflow-1").document == {"name": "second"}


def _damage_rows(path, damaged):
    """Damage rows the way the brief's tests need: a wrong stored hash, or stored bytes (with their own matching
    hash) that are not a job document."""
    import hashlib

    with sqlite3.connect(path) as connection:
        # The owner index evaluates the JSON; dropping it lets a test store bytes that are not JSON at all.
        connection.execute("DROP INDEX job_document_owner_created")
        for document_id, kind in damaged.items():
            if kind == "hash":
                connection.execute(
                    "UPDATE job_documents SET current_sha256=? WHERE document_id=?", ("0" * 64, document_id)
                )
            else:
                raw = {"not_json": b"\xff not json", "array": b"[1]", "duplicate": b'{"a":1,"a":2}'}[kind]
                connection.execute(
                    "UPDATE job_documents SET current_json=?, current_sha256=? WHERE document_id=?",
                    (raw, hashlib.sha256(raw).hexdigest(), document_id),
                )
    connection.close()


def test_checked_enumeration_reports_each_damaged_row_by_id_and_keeps_the_rest(tmp_path):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    ids = [f"doc-{index}" for index in range(8)]
    for index, document_id in enumerate(ids, 1):
        store.create(document_id, {"value": document_id}, document_schema="creator.workflow",
                     document_schema_version=1, command_id=f"create-checked-{index}", created_at_ns=100 + index)
    # Pages of three: doc-0..2 | doc-3..5 | doc-6..7. Damage at the start, middle and end of a page and on
    # both sides of a page boundary.
    damaged = {"doc-0": "hash", "doc-1": "array", "doc-2": "not_json", "doc-3": "duplicate", "doc-7": "hash"}
    _damage_rows(path, damaged)

    with pytest.raises(JobDocumentIntegrityError):
        store.enumerate_current(document_schema="creator.workflow", limit=3)

    seen, cursor = [], None
    while True:
        page = store.enumerate_current_checked(after_document_id=cursor, document_schema="creator.workflow", limit=3)
        seen.extend(page)
        if len(page) < 3:
            break
        cursor = page[-1].document_id
    assert [row.document_id for row in seen] == ids
    for row in seen:
        if row.document_id in damaged:
            assert row.snapshot is None and isinstance(row.error, JobDocumentIntegrityError)
            with pytest.raises(JobDocumentIntegrityError):
                store.load(row.document_id)
        else:
            assert row.error is None and row.snapshot == store.load(row.document_id)
            assert row.snapshot.document == {"value": row.document_id}
    # The damaged rows are left exactly as stored: still damaged, never repaired or deleted.
    assert [row.document_id for row in store.enumerate_current_checked(limit=100) if row.snapshot is None] == sorted(damaged)
    with pytest.raises(ValueError):
        store.enumerate_current_checked(limit=0)


def _store_with_damaged_row(tmp_path, *, document=None):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    for document_id in ("good-row", "damaged-row"):
        store.create(document_id, document or {"value": document_id}, document_schema="creator.workflow",
                     document_schema_version=1, command_id=f"create-{document_id}", created_at_ns=100)
    _damage_rows(path, {"damaged-row": "hash"})
    return path, store


def test_discard_damaged_refuses_a_good_row_and_leaves_it_whole(tmp_path):
    _path, store = _store_with_damaged_row(tmp_path)
    before = store.load("good-row")

    with pytest.raises(JobDocumentConflict, match="integrity"):
        store.discard_damaged("creator.workflow", "good-row")

    assert store.load("good-row") == before
    assert not (tmp_path / "damaged").exists()
    with pytest.raises(ValueError):
        store.discard_damaged("creator.other", "damaged-row")  # Another collection's id is refused.


def test_discard_damaged_keeps_evidence_and_leaves_a_normal_tombstone(tmp_path):
    import base64
    import json

    path, store = _store_with_damaged_row(tmp_path)
    with sqlite3.connect(path) as connection:
        stored = bytes(connection.execute(
            "SELECT current_json FROM job_documents WHERE document_id='damaged-row'").fetchone()[0])
    connection.close()
    rows = []
    log = type("Log", (), {"emit": lambda self, **row: rows.append(row)})()

    result = store.discard_damaged("creator.workflow", "damaged-row", operation_log=log)

    assert result["discarded"] is True and result["revision"] == 2
    evidence_path = tmp_path / "damaged" / result["quarantine_file"]
    assert result["quarantine_file"].startswith("creator.workflow-") and evidence_path.is_file()
    evidence = json.loads(evidence_path.read_bytes())
    assert evidence["collection"] == "creator.workflow" and evidence["columns"]["document_id"] == "damaged-row"
    assert evidence["columns"]["current_sha256"] == "0" * 64 and evidence["columns"]["revision"] == 1
    assert base64.b64decode(evidence["current_json"]["base64"]) == stored
    assert evidence["current_json"]["truncated"] is False
    assert [row["details"]["failure"]["code"] for row in rows] == ["job_document.damaged_record_discarded"]
    assert rows[0]["details"]["quarantine_file"] == result["quarantine_file"]

    with pytest.raises(KeyError, match="deleted"):
        store.load("damaged-row")
    tombstone = store.load("damaged-row", include_deleted=True)
    assert tombstone.deleted is True and tombstone.revision == 2 and tombstone.document == {}
    assert store.history("damaged-row")[-1].action == "delete"
    assert [row.document_id for row in store.enumerate_current_checked()] == ["good-row"]
    assert store.load("good-row").document == {"value": "good-row"}
    with pytest.raises(KeyError):
        store.discard_damaged("creator.workflow", "damaged-row")  # A second call: a clean "not found".
    # Same rule as after delete(): the id stays taken.
    with pytest.raises(JobDocumentConflict, match="already exists"):
        store.create("damaged-row", {"value": "again"}, document_schema="creator.workflow",
                     document_schema_version=1, command_id="create-damaged-row-again")


def test_discard_damaged_keeps_only_the_first_part_of_a_large_row(tmp_path, monkeypatch):
    import base64
    import json

    import agent_rocko.job_document_store as store_module

    monkeypatch.setattr(store_module, "MAX_QUARANTINED_DOCUMENT_BYTES", 8)
    _path, store = _store_with_damaged_row(tmp_path, document={"value": "x" * 100})
    result = store.discard_damaged("creator.workflow", "damaged-row")
    evidence = json.loads((tmp_path / "damaged" / result["quarantine_file"]).read_bytes())
    assert evidence["current_json"]["truncated"] is True
    assert evidence["current_json"]["kept_bytes"] == 8 and evidence["current_json"]["stored_bytes"] > 100
    assert base64.b64decode(evidence["current_json"]["base64"]) == b'{"value"'


def _paged(store, *, limit, newest_first=False):
    seen, cursor, pages = [], None, 0
    while True:
        pages += 1
        assert pages < 50, "paging did not end"
        page = store.enumerate_current_checked(after_document_id=cursor, document_schema="creator.workflow",
                                               newest_first=newest_first, limit=limit)
        seen.extend(page)
        if len(page) < limit:
            return seen
        cursor = page[-1].cursor


def test_checked_paging_newest_first_continues_after_a_damaged_last_row(tmp_path):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    ids = [f"doc-{index}" for index in range(7)]
    for index, document_id in enumerate(ids, 1):
        store.create(document_id, {"value": document_id}, document_schema="creator.workflow",
                     document_schema_version=1, command_id=f"create-newest-{index}", created_at_ns=100 + index)
    # Newest first, pages of three: doc-6..4 | doc-3..1 | doc-0. Each page ends on a damaged row.
    _damage_rows(path, {"doc-4": "hash", "doc-1": "not_json"})

    first = store.enumerate_current_checked(document_schema="creator.workflow", newest_first=True, limit=3)
    with pytest.raises(JobDocumentIntegrityError):  # The old way: a verified load of the cursor row.
        store.enumerate_current_checked(after_document_id=first[-1].document_id,
                                        document_schema="creator.workflow", newest_first=True, limit=3)
    with pytest.raises(ValueError, match="other order"):
        store.enumerate_current_checked(after_document_id=first[-1].cursor, document_schema="creator.workflow",
                                        limit=3)
    seen = _paged(store, limit=3, newest_first=True)
    assert [row.document_id for row in seen] == ids[::-1]
    assert [row.document_id for row in seen if row.snapshot is None] == ["doc-4", "doc-1"]


def test_checked_paging_passes_rows_whose_stored_id_is_invalid(tmp_path):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    ids = [f"doc-{index}" for index in range(8)]
    for index, document_id in enumerate(ids, 1):
        store.create(document_id, {"value": document_id}, document_schema="creator.workflow",
                     document_schema_version=1, command_id=f"create-badid-{index}", created_at_ns=100 + index)
    # Stored ids no caller could pass: one ends page one (ascending), one sits inside page two.
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE job_documents SET document_id='doc-2 bad' WHERE document_id='doc-2'")
        connection.execute("UPDATE job_documents SET document_id='doc-4 bad' WHERE document_id='doc-4'")
    connection.close()
    good = [document_id for document_id in ids if document_id not in ("doc-2", "doc-4")]

    first = store.enumerate_current_checked(document_schema="creator.workflow", limit=3)
    assert first[-1].document_id == "doc-2 bad" and first[-1].snapshot is None
    with pytest.raises(ValueError):  # The old way: the stored id itself as the cursor.
        store.enumerate_current_checked(after_document_id=first[-1].document_id,
                                        document_schema="creator.workflow", limit=3)
    for newest_first in (False, True):
        seen = _paged(store, limit=3, newest_first=newest_first)
        returned = [row.document_id for row in seen if row.snapshot is not None]
        assert sorted(returned) == good and len(returned) == len(set(returned))
        assert sorted(row.document_id for row in seen if row.snapshot is None) == ["doc-2 bad", "doc-4 bad"]


@pytest.mark.parametrize("column,value", [
    ("last_known_good_revision", 999),
    ("last_known_good_revision", 0),
    ("last_known_good_revision", "x"),
    ("revision", "x"),
    ("last_known_good_revision", -1),
    ("document_schema_version", "x"),
    ("generation", "not a generation"),
    ("created_at_ns", "x"),
    ("created_at_ns", 2**63 - 1),
    ("updated_at_ns", "x"),
    ("updated_at_ns", 50),
])
def test_discard_damaged_writes_a_valid_tombstone_whatever_a_column_held(tmp_path, column, value):
    path = tmp_path / "documents.sqlite3"
    store = DurableJobDocumentStore(path)
    store.create("damaged-row", {"value": 1}, document_schema="creator.workflow",
                 document_schema_version=1, command_id="create-column", created_at_ns=100)
    with sqlite3.connect(path) as connection:
        connection.execute(f"UPDATE job_documents SET {column}=? WHERE document_id='damaged-row'", (value,))
    connection.close()
    with pytest.raises(JobDocumentIntegrityError):
        store.load("damaged-row")

    result = store.discard_damaged("creator.workflow", "damaged-row")

    tombstone = store.load("damaged-row", include_deleted=True)
    assert tombstone.deleted is True and tombstone.document == {} and tombstone.revision == result["revision"]
    assert tombstone.last_known_good_revision is None or tombstone.last_known_good_revision <= tombstone.revision
    assert store.history("damaged-row")[-1].action == "delete"
    assert (tmp_path / "damaged" / result["quarantine_file"]).is_file()


def test_discard_damaged_syncs_the_evidence_folder_before_the_row_changes(tmp_path, monkeypatch):
    _path, store = _store_with_damaged_row(tmp_path)
    synced = []

    def record(path):
        synced.append(path)
        with pytest.raises(JobDocumentIntegrityError):
            store.load("damaged-row")  # Still the damaged row: the commit comes after.

    monkeypatch.setattr(DurableJobDocumentStore, "_fsync_directory", staticmethod(record))
    store.discard_damaged("creator.workflow", "damaged-row")
    assert synced == [tmp_path, tmp_path / "damaged"]  # The new folder's parent, then the folder.
