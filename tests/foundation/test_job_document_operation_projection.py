from __future__ import annotations

import pytest

import agent_rocko.job_document_operation_projection as projection_module
from agent_rocko.job_document_operation_projection import (
    JobDocumentOperationProfile,
    JobDocumentOperationSource,
    restore_job_document_operation_sources,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_operation_contracts import (
    PRODUCT_LIFECYCLE_PHASES,
    ProductOperationProjectionDirectory,
)


PROFILE = JobDocumentOperationProfile(
    document_schema="creator.test.operation",
    document_schema_version=1,
    document_id_prefix="test:",
    source_authority="test.application_operation",
)


def _document(operation_id: str, *, state: str = "reserved") -> dict[str, object]:
    return {
        "schema_version": 1,
        "operation_id": operation_id,
        "owner_id": "owner-one",
        "idempotency_key": f"idempotency-{operation_id}",
        "capability_id": "test.execute",
        "action": "execute",
        "state": state,
        "attempt": 1,
        "artifact_ids": [],
        "result": None,
        "failure_code": None,
    }


def _create(
    store: DurableJobDocumentStore,
    operation_id: str,
    *,
    state: str = "reserved",
    document_id: str | None = None,
):
    return store.create(
        document_id or f"test:{operation_id}",
        _document(operation_id, state=state),
        document_schema=PROFILE.document_schema,
        document_schema_version=PROFILE.document_schema_version,
        command_id=f"create-{operation_id}",
        created_at_ns=100,
    )


def test_projects_committed_command_truth_and_bounded_history(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    created = _create(store, "operation-one")
    document = dict(created.document)
    document.update(
        state="completed",
        artifact_ids=["sha256:" + "a" * 64],
        result={"accepted": True},
    )
    store.save(
        created.document_id,
        document,
        expected_revision=created.revision,
        command_id="complete-operation-one",
        changed_at_ns=200,
    )
    source = JobDocumentOperationSource.for_operation(store, PROFILE, "operation-one")

    snapshot = source.snapshot()
    assert snapshot is not None
    assert snapshot.state == "completed"
    assert snapshot.mode == "job"
    assert snapshot.jobs[0].state == "completed"
    assert snapshot.jobs[0].progress_fraction == 1.0
    assert snapshot.jobs[0].output_artifact_ids == ("sha256:" + "a" * 64,)
    assert tuple(step.phase for step in snapshot.lifecycle) == PRODUCT_LIFECYCLE_PHASES
    page = source.events(after_cursor=0, limit=10_000, generation=snapshot.generation)
    assert tuple(event.cursor for event in page.events) == (1, 2)
    assert tuple(event.phase for event in page.events) == ("submit", "complete")
    assert page.next_cursor == 2
    assert page.has_more is False


def test_projects_persisted_bounded_text_idempotency_key_without_id_coercion(
    tmp_path,
):
    store = DurableJobDocumentStore(tmp_path / "legacy-idempotency.sqlite3")
    document = _document("operation-legacy-idempotency")
    accepted_key = "legacy request / café № 1"
    document["idempotency_key"] = accepted_key
    store.create(
        "test:operation-legacy-idempotency",
        document,
        document_schema=PROFILE.document_schema,
        document_schema_version=PROFILE.document_schema_version,
        command_id="create-operation-legacy-idempotency",
        created_at_ns=100,
    )

    snapshot = JobDocumentOperationSource.for_operation(
        store, PROFILE, "operation-legacy-idempotency"
    ).snapshot()

    assert snapshot is not None
    assert snapshot.idempotency_key == accepted_key


@pytest.mark.parametrize(
    "rejected_key",
    ("line\nbreak", "a" * 257, "\u00e9" * 129),
)
def test_projection_rejects_idempotency_key_outside_product_contract(
    tmp_path, rejected_key
):
    store = DurableJobDocumentStore(tmp_path / "invalid-idempotency.sqlite3")
    document = _document("operation-invalid-idempotency")
    document["idempotency_key"] = rejected_key
    store.create(
        "test:operation-invalid-idempotency",
        document,
        document_schema=PROFILE.document_schema,
        document_schema_version=PROFILE.document_schema_version,
        command_id="create-operation-invalid-idempotency",
        created_at_ns=100,
    )

    with pytest.raises(ValueError, match="idempotency_key is invalid"):
        JobDocumentOperationSource.for_operation(
            store, PROFILE, "operation-invalid-idempotency"
        ).snapshot()


def test_generation_mismatch_returns_replacement_without_merging(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    _create(store, "operation-one")
    source = JobDocumentOperationSource.for_operation(store, PROFILE, "operation-one")

    page = source.events(after_cursor=7, limit=10, generation="generation-stale")

    assert page.events == ()
    assert page.after_cursor == 0
    assert page.next_cursor == 0
    assert page.has_more is True
    assert page.replacement_snapshot is not None
    assert page.replacement_snapshot.operation_id == "operation-one"


def test_unreconciled_reservation_is_indeterminate_after_restart(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    _create(store, "operation-one")

    snapshot = JobDocumentOperationSource.for_operation(
        DurableJobDocumentStore(tmp_path / "jobs.sqlite3"), PROFILE, "operation-one"
    ).snapshot()

    assert snapshot is not None
    assert snapshot.state == "indeterminate"
    assert snapshot.phase == "recover"
    assert snapshot.jobs[0].state == "indeterminate"
    assert snapshot.failure is not None
    assert snapshot.failure.truth_state == "indeterminate"
    assert snapshot.failure.retryable is False


@pytest.mark.parametrize("stored_state", ("rejected", "failed"))
def test_cancel_before_effect_is_projected_as_cancelled(tmp_path, stored_state):
    store = DurableJobDocumentStore(tmp_path / f"{stored_state}.sqlite3")
    created = _create(store, "operation-cancel")
    document = dict(created.document)
    document.update(
        state=stored_state,
        failure_code="test.cancelled_before_effect",
    )
    store.save(
        created.document_id,
        document,
        expected_revision=1,
        command_id=f"cancel-{stored_state}",
        changed_at_ns=200,
    )

    snapshot = JobDocumentOperationSource.for_operation(
        store, PROFILE, "operation-cancel"
    ).snapshot()

    assert snapshot is not None
    assert snapshot.state == "cancelled"
    assert snapshot.phase == "cancel"
    assert snapshot.jobs[0].cancellation_truth == "known"


def test_indeterminate_outcome_never_advertises_automatic_retry(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    created = _create(store, "operation-unknown")
    document = dict(created.document)
    document.update(
        state="indeterminate",
        failure_code="test.private_outcome_unknown",
    )
    store.save(
        created.document_id,
        document,
        expected_revision=1,
        command_id="indeterminate-operation-unknown",
        changed_at_ns=200,
    )

    snapshot = JobDocumentOperationSource.for_operation(
        store, PROFILE, "operation-unknown"
    ).snapshot()

    assert snapshot is not None
    assert snapshot.state == "indeterminate"
    assert snapshot.phase == "recover"
    assert snapshot.failure is not None
    assert snapshot.failure.truth_state == "indeterminate"
    assert snapshot.failure.retryable is False
    assert snapshot.final_receipt is None


def test_immediate_profile_labels_command_without_claiming_donor_job(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    immediate = JobDocumentOperationProfile(
        "creator.tts.operation",
        1,
        "tts:",
        "tts.application_operation",
        mode="immediate",
    )
    store.create(
        "tts:operation-one",
        {
            **_document("operation-one", state="completed"),
            "capability_id": "tts.synthesize",
            "donor_job_id": "private-job-one",
        },
        document_schema=immediate.document_schema,
        document_schema_version=1,
        command_id="create-tts-operation-one",
        created_at_ns=100,
    )

    snapshot = JobDocumentOperationSource.for_operation(
        store, immediate, "operation-one"
    ).snapshot()

    assert snapshot is not None
    assert snapshot.mode == "immediate"
    assert snapshot.donor_provenance["donor_job_linked"] is True
    assert "private-job-one" not in str(snapshot.as_dict())


def test_restart_restore_uses_bounded_keyset_pages(monkeypatch, tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    for operation_id in ("operation-c", "operation-a", "operation-b"):
        _create(store, operation_id)
    store.create(
        "other:operation-z",
        _document("operation-z"),
        document_schema="creator.other.operation",
        document_schema_version=1,
        command_id="create-other-operation-z",
        created_at_ns=100,
    )
    monkeypatch.setattr(projection_module, "MAX_JOB_DOCUMENT_ENUMERATION_PAGE", 2)
    directory = ProductOperationProjectionDirectory()
    batches = []
    register_many = directory.register_many

    def recording_register_many(sources):
        batch = tuple(sources)
        batches.append(batch)
        register_many(batch)

    monkeypatch.setattr(directory, "register_many", recording_register_many)

    restored = restore_job_document_operation_sources(directory, store, PROFILE)

    assert restored == ("operation-a", "operation-b", "operation-c")
    assert tuple(len(batch) for batch in batches) == (2, 1)
    assert directory.operation_ids() == restored
    assert directory.snapshot("operation-b").operation_id == "operation-b"


class _NoteLog:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)

    def codes(self):
        return [row["details"]["failure"]["code"] for row in self.rows]


def test_restart_restore_skips_identity_mismatch_and_lists_the_rest(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    _create(store, "operation-a")
    _create(store, "operation-one", document_id="test:another-operation")
    _create(store, "operation-z")
    directory = ProductOperationProjectionDirectory()
    log = _NoteLog()

    restored = restore_job_document_operation_sources(
        directory, store, PROFILE, component="projection_test", operation_log=log
    )

    assert restored == ("operation-a", "operation-z")
    assert directory.operation_ids() == restored
    assert log.codes() == ["job_document.saved_operation_not_listed"]
    assert log.rows[0]["component"] == "projection_test"


def test_restart_restore_leaves_a_cross_source_collision_with_its_owner(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    _create(store, "operation-one")
    _create(store, "operation-two")
    owner = JobDocumentOperationSource.for_operation(store, PROFILE, "operation-one")
    directory = ProductOperationProjectionDirectory((owner,))
    log = _NoteLog()

    restored = restore_job_document_operation_sources(
        directory, store, PROFILE, operation_log=log
    )

    # Only the record really registered by this call is returned; the batch failed as a whole first.
    assert restored == ("operation-two",)
    assert directory.operation_ids() == ("operation-one", "operation-two")
    assert log.codes() == ["job_document.saved_operation_not_listed"]


def test_restart_restore_stops_at_an_unreadable_page(tmp_path, monkeypatch):
    import sqlite3

    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    _create(store, "operation-one")

    def unreadable(**_kwargs):
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(store, "enumerate_current_checked", unreadable)
    log = _NoteLog()

    assert restore_job_document_operation_sources(
        ProductOperationProjectionDirectory(), store, PROFILE, operation_log=log
    ) == ()
    assert log.codes() == ["job_document.saved_operations_unreadable"]


def test_restart_restore_skips_one_damaged_row_and_lists_every_other_page(tmp_path, monkeypatch):
    import sqlite3

    from agent_rocko import log_failure_note

    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    monkeypatch.setattr(projection_module, "MAX_JOB_DOCUMENT_ENUMERATION_PAGE", 2)
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    for operation_id in ("operation-a", "operation-b", "operation-c", "operation-d", "operation-e"):
        _create(store, operation_id)
    with sqlite3.connect(tmp_path / "jobs.sqlite3") as connection:
        connection.execute(
            "UPDATE job_documents SET current_sha256=? WHERE document_id=?", ("0" * 64, "test:operation-b")
        )
    connection.close()
    directory = ProductOperationProjectionDirectory()
    log = _NoteLog()

    restored = restore_job_document_operation_sources(
        directory, store, PROFILE, component="projection_test", operation_log=log
    )

    assert restored == ("operation-a", "operation-c", "operation-d", "operation-e")
    assert directory.operation_ids() == restored
    assert log.codes() == ["job_document.saved_record_damaged"]
    assert log.rows[0]["details"]["collection"] == PROFILE.document_schema
    with pytest.raises(Exception):
        store.load("test:operation-b")


@pytest.mark.parametrize(
    "profile",
    (
        JobDocumentOperationProfile(
            "creator.valid.operation", 1, "valid:", "valid.source"
        ),
        JobDocumentOperationProfile(
            "creator.valid.operation", 1, "valid:", "valid.source", mode="immediate"
        ),
    ),
)
def test_profiles_accept_only_explicit_supported_modes(profile):
    assert profile.mode in {"immediate", "job"}


def test_profile_rejects_unsupported_mode():
    with pytest.raises(ValueError, match="mode"):
        JobDocumentOperationProfile(
            "creator.valid.operation", 1, "valid:", "valid.source", mode="streaming"
        )
