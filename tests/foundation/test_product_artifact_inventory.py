from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager

import pytest

from agent_rocko.product_artifacts import (
    PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION,
    ProductArtifactError,
    ProductArtifactReference,
    ProductArtifactStore,
)


def _put(store: ProductArtifactStore, content: bytes):
    return store.put_bytes(
        content,
        media_type="application/octet-stream",
        producer="artifact-inventory-test",
    )


def _database_revision(store: ProductArtifactStore) -> int:
    with sqlite3.connect(store.database_path) as connection:
        return int(
            connection.execute(
                "SELECT revision FROM product_artifact_inventory WHERE singleton=1"
            ).fetchone()[0]
        )


def _drop_v4_curation_tables(connection: sqlite3.Connection) -> None:
    for table in (
        "product_artifact_curation_tags",
        "product_artifact_curation_collections",
        "product_artifact_curations",
        "product_artifact_curation_inventory",
        "product_artifact_curation_commands",
    ):
        connection.execute(f"DROP TABLE {table}")


def test_new_store_has_durable_empty_inventory_page(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)

    page = store.enumerate_manifest_page()

    assert page.revision == 1
    assert page.manifests == ()
    assert store.enumerate_manifests() == page.manifests
    with sqlite3.connect(store.database_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION
        )

    restarted = ProductArtifactStore(root)
    assert restarted.enumerate_manifest_page() == page


def test_version_1_migration_preserves_manifests_and_seeds_one_baseline(tmp_path):
    root = tmp_path / "artifacts"
    original = ProductArtifactStore(root)
    manifest = _put(original, b"version-one-artifact")
    with sqlite3.connect(original.database_path) as connection:
        _drop_v4_curation_tables(connection)
        connection.execute("DROP TABLE product_artifact_lineage")
        connection.execute("DROP TABLE product_artifact_inventory")
        connection.execute("PRAGMA user_version=1")

    migrated = ProductArtifactStore(root)
    page = migrated.enumerate_manifest_page()

    assert page.revision == 1
    assert page.manifests == (manifest,)
    assert migrated.require(manifest.artifact_id) == manifest
    with sqlite3.connect(migrated.database_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION
        )


def test_future_schema_marker_is_rejected_without_database_mutation(tmp_path):
    root = tmp_path / "artifacts"
    root.mkdir()
    database = root / "artifact-manifests.sqlite3"
    future = PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION + 1
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE future_sentinel(value TEXT NOT NULL)")
        connection.execute("INSERT INTO future_sentinel VALUES ('preserve-me')")
        connection.execute(f"PRAGMA user_version={future}")

    with pytest.raises(ProductArtifactError, match="schema is unsupported"):
        ProductArtifactStore(root)

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == future
        assert (
            connection.execute("SELECT value FROM future_sentinel").fetchone()[0]
            == "preserve-me"
        )
        assert (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='product_artifact_inventory'"
            ).fetchone()
            is None
        )


def test_inventory_revision_changes_only_with_current_manifest_set(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    assert _database_revision(store) == 1

    manifest = _put(store, b"revision-artifact")
    assert _database_revision(store) == 2

    assert _put(store, b"revision-artifact") == manifest
    assert _database_revision(store) == 2

    reference = ProductArtifactReference(
        reference_id="inventory-test-reference",
        artifact_id=manifest.artifact_id,
        owner_kind="system",
        owner_id="artifact-inventory-test",
        purpose="test",
        created_at_ns=manifest.created_at_ns,
        retain_until_ns=None,
    )
    store.add_reference(reference)
    assert _database_revision(store) == 2
    assert store.remove_reference(
        reference.reference_id,
        expected_artifact_id=manifest.artifact_id,
    )
    assert _database_revision(store) == 2

    assert store.delete(
        manifest.artifact_id,
        confirmation=f"delete:{manifest.artifact_id}",
    )
    assert _database_revision(store) == 3

    assert store.delete(
        manifest.artifact_id,
        confirmation=f"delete:{manifest.artifact_id}",
    )
    assert _database_revision(store) == 3

    reimported = _put(store, b"revision-artifact")
    assert reimported.artifact_id == manifest.artifact_id
    assert _database_revision(store) == 4
    assert ProductArtifactStore(root).enumerate_manifest_page().revision == 4


def test_failed_manifest_transaction_does_not_advance_inventory(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    with store._connection() as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_inventory_advance
            BEFORE UPDATE OF revision ON product_artifact_inventory
            BEGIN
                SELECT RAISE(ABORT, 'forced inventory failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced inventory failure"):
        _put(store, b"must-roll-back")

    assert _database_revision(store) == 1
    assert store.enumerate_manifests() == ()
    assert not tuple(path for path in store.blob_root.rglob("*") if path.is_file())


def test_page_revision_and_rows_share_one_concurrent_read_snapshot(
    tmp_path,
    monkeypatch,
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    manifest = _put(store, b"atomic-page")
    before_revision = _database_revision(store)
    start_writer = threading.Event()
    writer_mutated = threading.Event()
    writer_errors: list[BaseException] = []

    def mutate_inventory() -> None:
        start_writer.wait(timeout=5)
        try:
            connection = sqlite3.connect(
                store.database_path,
                timeout=5,
                isolation_level=None,
            )
            try:
                connection.execute("PRAGMA busy_timeout=5000")
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "DELETE FROM product_artifacts WHERE artifact_id=?",
                    (manifest.artifact_id,),
                )
                connection.execute(
                    "UPDATE product_artifact_inventory SET revision=revision+1 "
                    "WHERE singleton=1"
                )
                writer_mutated.set()
                connection.execute("COMMIT")
            finally:
                connection.close()
        except BaseException as exc:  # pragma: no cover - asserted below
            writer_errors.append(exc)
            writer_mutated.set()

    writer = threading.Thread(target=mutate_inventory, daemon=True)
    writer.start()
    original_connection = store._connection
    triggered = False

    class _HookedConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, statement, parameters=()):
            nonlocal triggered
            cursor = self._connection.execute(statement, parameters)
            if not triggered and statement.startswith("SELECT revision"):
                triggered = True
                start_writer.set()
                assert writer_mutated.wait(timeout=5)
            return cursor

        def __getattr__(self, name):
            return getattr(self._connection, name)

    @contextmanager
    def hooked_connection():
        with original_connection() as connection:
            yield _HookedConnection(connection)

    monkeypatch.setattr(store, "_connection", hooked_connection)
    page = store.enumerate_manifest_page()
    writer.join(timeout=5)

    assert not writer.is_alive()
    assert writer_errors == []
    assert page.revision == before_revision
    assert page.manifests == (manifest,)
    after = store.enumerate_manifest_page()
    assert after.revision == before_revision + 1
    assert after.manifests == ()
