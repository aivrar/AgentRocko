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
