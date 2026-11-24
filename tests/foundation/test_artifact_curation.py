from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.artifact_curation import (
    ArtifactCurationBatch,
    ArtifactCurationCommandItem,
    ArtifactCurationDesired,
)
from agent_rocko.product_artifacts import (
    MAX_ARTIFACT_CURATION_REPLAY_RECEIPTS,
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactReference,
    ProductArtifactStore,
)


ROOT = Path(__file__).resolve().parents[2]


def _put(store: ProductArtifactStore, content: bytes):
    return store.put_bytes(
        content,
        media_type="application/octet-stream",
        producer="artifact-curation-test",
    )


def _item(state, desired: ArtifactCurationDesired) -> ArtifactCurationCommandItem:
    return ArtifactCurationCommandItem(
        artifact_id=state.artifact_id,
        expected_revision=state.revision,
        expected_change_token=state.change_token,
        desired=desired,
    )


def _batch(*items: ArtifactCurationCommandItem) -> ArtifactCurationBatch:
    return ArtifactCurationBatch(items)


def _apply(
    store: ProductArtifactStore,
    principal: str,
    state,
    desired: ArtifactCurationDesired,
    command_id: str,
):
    return store.apply_curation_batch(
        principal,
        _batch(_item(state, desired)),
        idempotency_key=command_id,
        changed_at_ns=1_000_000,
    )


def _remove_v4_tables(database) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        for table in (
            "product_artifact_curation_tags",
            "product_artifact_curation_collections",
            "product_artifact_curations",
            "product_artifact_curation_inventory",
            "product_artifact_curation_commands",
        ):
            connection.execute(f"DROP TABLE {table}")


@pytest.mark.parametrize("legacy_version", (1, 2, 3))
def test_exact_legacy_schemas_migrate_atomically_to_v4(tmp_path, legacy_version):
    root = tmp_path / f"artifacts-v{legacy_version}"
    store = ProductArtifactStore(root)
    manifest = _put(store, f"legacy-{legacy_version}".encode())
    _remove_v4_tables(store.database_path)
    with sqlite3.connect(store.database_path) as connection:
        if legacy_version < 3:
            connection.execute("DROP TABLE product_artifact_lineage")
        if legacy_version < 2:
            connection.execute("DROP TABLE product_artifact_inventory")
        connection.execute(f"PRAGMA user_version={legacy_version}")

    migrated = ProductArtifactStore(root)

    assert migrated.require(manifest.artifact_id) == manifest
    assert not migrated.get_curation("caller-one", manifest.artifact_id).present
    with sqlite3.connect(migrated.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4


def test_partial_v3_migration_fails_closed_and_rolls_back(tmp_path):
    root = tmp_path / "partial-v3"
    store = ProductArtifactStore(root)
    _remove_v4_tables(store.database_path)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("CREATE TABLE product_artifact_curations(sentinel TEXT)")
        connection.execute("INSERT INTO product_artifact_curations VALUES ('keep')")
        connection.execute("PRAGMA user_version=3")

    with pytest.raises(sqlite3.OperationalError, match="already exists"):
        ProductArtifactStore(root)

    with sqlite3.connect(store.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute(
            "SELECT sentinel FROM product_artifact_curations"
        ).fetchone()[0] == "keep"
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='product_artifact_curation_tags'"
        ).fetchone() is None


@pytest.mark.parametrize(
    "legacy_version,reference_id,owner_kind,owner_id",
    (
        (1, "curation-pin:legacy", "system", "legacy-owner"),
        (2, "legacy-reference", "system", "curation-owner:legacy"),
        (3, "legacy-reference", "curation", "legacy-owner"),
    ),
)
def test_legacy_reserved_reference_collision_rolls_back_migration(
    tmp_path,
    legacy_version,
    reference_id,
    owner_kind,
    owner_id,
):
    root = tmp_path / f"collision-v{legacy_version}"
    store = ProductArtifactStore(root)
    artifact = _put(store, b"legacy-collision")
    _remove_v4_tables(store.database_path)
    with sqlite3.connect(store.database_path) as connection:
        if legacy_version < 3:
            connection.execute("DROP TABLE product_artifact_lineage")
        if legacy_version < 2:
            connection.execute("DROP TABLE product_artifact_inventory")
        connection.execute(
            "INSERT INTO product_artifact_references "
            "(reference_id,artifact_id,owner_kind,owner_id,purpose,"
            "created_at_ns,retain_until_ns) VALUES (?,?,?,?,?,?,NULL)",
            (
                reference_id,
                artifact.artifact_id,
                owner_kind,
                owner_id,
                "legacy",
                1,
            ),
        )
        connection.execute(f"PRAGMA user_version={legacy_version}")

    with pytest.raises(ProductArtifactError, match="reserved curation namespace"):
        ProductArtifactStore(root)

    with sqlite3.connect(store.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            legacy_version
        )
        assert connection.execute(
            "SELECT reference_id FROM product_artifact_references"
        ).fetchone()[0] == reference_id
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='product_artifact_curations'"
        ).fetchone() is None


def test_corrupt_v4_schema_is_rejected_without_repair(tmp_path):
    root = tmp_path / "corrupt-v4"
    store = ProductArtifactStore(root)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("DROP INDEX product_artifact_curation_page")
        connection.execute(
            "CREATE INDEX product_artifact_curation_page "
            "ON product_artifact_curations(principal_key)"
        )

    with pytest.raises(ProductArtifactError, match="curation index"):
        ProductArtifactStore(root)


def test_full_desired_state_is_atomic_replayable_and_inventory_neutral(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    first = _put(store, b"first")
    second = _put(store, b"second")
    inventory_before = store.enumerate_manifest_page().revision
    first_state = store.get_curation("caller-one", first.artifact_id)
    second_state = store.get_curation("caller-one", second.artifact_id)
    desired = ArtifactCurationDesired(
        tags=(" Favorite ", "favorite", "Review"),
        collections=("Output Set",),
        notes="line one\r\nline two",
        pinned=False,
    )
    command = _batch(
        _item(first_state, desired),
        ArtifactCurationCommandItem(
            artifact_id=second.artifact_id,
            expected_revision=1,
            expected_change_token=second_state.change_token,
            desired=desired,
        ),
    )

    with pytest.raises(ProductArtifactConflict, match="stale"):
        store.apply_curation_batch(
            "caller-one",
            command,
            idempotency_key="batch-stale",
        )
    assert store.get_curation("caller-one", first.artifact_id) == first_state

    receipt = store.apply_curation_batch(
        "caller-one",
        _batch(_item(first_state, desired), _item(second_state, desired)),
        idempotency_key="batch-good",
        changed_at_ns=123,
    )
    replay = store.apply_curation_batch(
        "caller-one",
        _batch(_item(first_state, desired), _item(second_state, desired)),
        idempotency_key="batch-good",
        changed_at_ns=999,
    )

    assert receipt["replayed"] is False
    assert replay["replayed"] is True
    assert receipt["effects"]["curation_rows_changed"] == 2
    assert receipt["effects"]["immutable_manifest_mutated"] is False
    assert receipt["effects"]["artifact_inventory_mutated"] is False
    assert store.enumerate_manifest_page().revision == inventory_before
    observed = store.get_curation("caller-one", first.artifact_id)
    assert observed.desired.tags == ("Favorite", "Review")
    assert observed.desired.notes == "line one\nline two"
    with pytest.raises(ProductArtifactConflict, match="reused"):
        store.apply_curation_batch(
            "caller-one",
            _batch(_item(first_state, ArtifactCurationDesired(notes="different"))),
            idempotency_key="batch-good",
        )


def test_empty_desired_state_clears_values_without_resetting_revision(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = _put(store, b"clear-me")
    state = store.get_curation("caller-one", artifact.artifact_id)
    _apply(
        store,
        "caller-one",
        state,
        ArtifactCurationDesired(tags=("keep",), notes="temporary"),
        "set-curation",
    )
    populated = store.get_curation("caller-one", artifact.artifact_id)

    _apply(
        store,
        "caller-one",
        populated,
        ArtifactCurationDesired(),
        "clear-curation",
    )
    cleared = store.get_curation("caller-one", artifact.artifact_id)

    assert cleared.revision == populated.revision + 1
    assert cleared.present is False
    assert store.enumerate_curation_page("caller-one").entries == ()
    assert store.delete(
        artifact.artifact_id,
        confirmation=f"delete:{artifact.artifact_id}",
    )


def test_pin_is_real_indefinite_opaque_per_artifact_reference(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifacts = (_put(store, b"pin-one"), _put(store, b"pin-two"))
    principal = "private-user-identity"
    internal_principal_key = store._curation_principal_key(principal)
    references = []
    for index, artifact in enumerate(artifacts):
        state = store.get_curation(principal, artifact.artifact_id)
        _apply(
            store,
            principal,
            state,
            ArtifactCurationDesired(pinned=True),
            f"pin-{index}",
        )
        public_references = store.references(artifact.artifact_id)
        assert len(public_references) == 1
        reference = public_references[0]
        assert reference.owner_kind == "curation"
        assert reference.purpose == "pin"
        assert reference.retain_until_ns is None
        assert principal not in reference.reference_id
        assert principal not in reference.owner_id
        assert internal_principal_key not in reference.reference_id
        assert internal_principal_key not in reference.owner_id
        references.append(reference)

    assert references[0].reference_id != references[1].reference_id
    assert references[0].owner_id != references[1].owner_id
    with pytest.raises(ProductArtifactConflict, match="referenced"):
        store.delete(
            artifacts[0].artifact_id,
            confirmation=f"delete:{artifacts[0].artifact_id}",
        )


def test_pin_and_overlay_write_roll_back_together(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = _put(store, b"atomic-pin")
    state = store.get_curation("caller-one", artifact.artifact_id)

    def fail_write(_connection, *, principal_key, state):
        del principal_key, state
        raise RuntimeError("forced overlay failure")

    monkeypatch.setattr(store, "_write_curation_state", fail_write)
    with pytest.raises(RuntimeError, match="forced overlay failure"):
        _apply(
            store,
            "caller-one",
            state,
            ArtifactCurationDesired(pinned=True),
            "atomic-pin",
        )

    assert store.references(artifact.artifact_id) == ()
    assert store.get_curation("caller-one", artifact.artifact_id) == state


def test_generic_reference_surface_rejects_reserved_curation_owner(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = _put(store, b"reserved-owner")
    reference = ProductArtifactReference(
        reference_id="caller-forged-curation",
        artifact_id=artifact.artifact_id,
        owner_kind="curation",
        owner_id="caller-value",
        purpose="pin",
        created_at_ns=1,
        retain_until_ns=None,
    )

    with pytest.raises(ValueError, match="reserved"):
        store.add_reference(reference)


def test_curation_pages_are_principal_scoped_filtered_keyset_and_revision_bound(
    tmp_path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifacts = tuple(_put(store, f"page-{index}".encode()) for index in range(3))
    for index, artifact in enumerate(artifacts):
        state = store.get_curation("caller-one", artifact.artifact_id)
        _apply(
            store,
            "caller-one",
            state,
            ArtifactCurationDesired(
                tags=("shared", f"item-{index}"),
                collections=("Alpha" if index < 2 else "Beta",),
                pinned=index == 0,
            ),
            f"page-{index}",
        )
    other_state = store.get_curation("caller-two", artifacts[0].artifact_id)
    _apply(
        store,
        "caller-two",
        other_state,
        ArtifactCurationDesired(tags=("private",), collections=("Other",)),
        "other-page",
    )

    first = store.enumerate_curation_page(
        "caller-one",
        tag="SHARED",
        limit=1,
    )
    second = store.enumerate_curation_page(
        "caller-one",
        after_artifact_id=first.next_after_artifact_id,
        tag="shared",
        limit=2,
        expected_artifact_inventory_revision=first.artifact_inventory_revision,
        expected_curation_revision=first.curation_revision,
    )
    pinned = store.enumerate_curation_page("caller-one", pinned=True)
    alpha = store.enumerate_curation_page("caller-one", collection="alpha")
    collections = store.enumerate_curation_collection_counts(
        "caller-one",
        limit=1,
    )
    collections_next = store.enumerate_curation_collection_counts(
        "caller-one",
        after_collection=collections.next_after_collection,
        limit=1,
        expected_artifact_inventory_revision=(
            collections.artifact_inventory_revision
        ),
        expected_curation_revision=collections.curation_revision,
    )

    page_ids = tuple(
        entry.manifest.artifact_id for entry in first.entries + second.entries
    )
    assert page_ids == tuple(sorted(artifact.artifact_id for artifact in artifacts))
    assert len(pinned.entries) == 1
    assert len(alpha.entries) == 2
    assert [value.collection for value in collections.collections] == ["Alpha"]
    assert collections.collections[0].count == 2
    assert [value.collection for value in collections_next.collections] == ["Beta"]
    assert store.enumerate_curation_page("caller-two").entries[0].curation.desired.tags == (
        "private",
    )

    current = store.get_curation("caller-one", artifacts[1].artifact_id)
    _apply(
        store,
        "caller-one",
        current,
        ArtifactCurationDesired(notes="changed"),
        "advance-page",
    )
    with pytest.raises(ProductArtifactConflict, match="stale"):
        store.enumerate_curation_page(
            "caller-one",
            expected_artifact_inventory_revision=first.artifact_inventory_revision,
            expected_curation_revision=first.curation_revision,
        )


def test_curation_reads_are_cooperatively_cancellable(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = _put(store, b"cancel")

    with pytest.raises(ProductArtifactCancellationError, match="cancelled"):
        store.get_curation(
            "caller-one",
            artifact.artifact_id,
            cancel_check=lambda: True,
        )
    with pytest.raises(ProductArtifactCancellationError, match="cancelled"):
        store.enumerate_curation_page("caller-one", cancel_check=lambda: True)


def test_compacted_idempotency_identity_cannot_resurrect_after_delete_reimport(
    tmp_path,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    content = b"idempotency-retention"
    artifact = _put(store, content)
    state = store.get_curation("caller-one", artifact.artifact_id)
    no_effect_batch = _batch(_item(state, ArtifactCurationDesired()))
    command_count = MAX_ARTIFACT_CURATION_REPLAY_RECEIPTS + 1

    for index in range(command_count):
        receipt = store.apply_curation_batch(
            "caller-one",
            no_effect_batch,
            idempotency_key=f"retained-command-{index:03d}",
            changed_at_ns=index + 1,
        )
        assert receipt["effects"]["curation_rows_changed"] == 0

    principal_key = store._curation_principal_key("caller-one")
    with sqlite3.connect(store.database_path) as connection:
        rows = connection.execute(
            "SELECT command_id,receipt_json "
            "FROM product_artifact_curation_commands WHERE principal_key=?",
            (principal_key,),
        ).fetchall()
    full_receipts = tuple(
        row
        for row in rows
        if row[1] != b'{"expired":true,"schema_version":1}'
    )
    tombstones = tuple(row for row in rows if row not in full_receipts)
    assert len(rows) == command_count
    assert len(full_receipts) == MAX_ARTIFACT_CURATION_REPLAY_RECEIPTS
    assert len(tombstones) == 1
    assert all(len(row[0]) == 64 for row in rows)
    assert all("retained-command" not in row[0] for row in rows)

    assert store.delete(
        artifact.artifact_id,
        confirmation=f"delete:{artifact.artifact_id}",
    )
    reimported = _put(store, content)
    assert reimported.artifact_id == artifact.artifact_id
    with pytest.raises(ProductArtifactConflict, match="receipt has expired"):
        store.apply_curation_batch(
            "caller-one",
            no_effect_batch,
            idempotency_key="retained-command-000",
        )
    with pytest.raises(ProductArtifactConflict, match="reused"):
        store.apply_curation_batch(
            "caller-one",
            _batch(
                _item(
                    state,
                    ArtifactCurationDesired(notes="different request"),
                )
            ),
            idempotency_key="retained-command-000",
        )
    assert store.get_curation("caller-one", artifact.artifact_id) == state


def test_artifact_curation_public_schema_accepts_runtime_contracts(tmp_path):
    schema = json.loads(
        (ROOT / "contracts/product/artifact-curation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = _put(store, b"schema-contract")
    state = store.get_curation("caller-one", artifact.artifact_id)
    batch = _batch(
        _item(
            state,
            ArtifactCurationDesired(tags=("schema",), notes="contract"),
        )
    )
    preview = store.preview_curation_batch("caller-one", batch)
    receipt = store.apply_curation_batch(
        "caller-one",
        batch,
        idempotency_key="schema-contract",
        changed_at_ns=1,
    )

    validator.validate(state.as_dict())
    validator.validate({"action": "curation_preview", **batch.as_dict()})
    validator.validate(dict(preview))
    validator.validate(dict(receipt))
