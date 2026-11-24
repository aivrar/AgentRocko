from __future__ import annotations

import json
import sqlite3
import threading

import pytest

from agent_rocko.product_artifacts import (
    PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION,
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactIntegrityError,
    ProductArtifactStore,
)


def _put(
    store: ProductArtifactStore,
    content: bytes,
    *,
    parent_artifact_ids: tuple[str, ...] = (),
):
    return store.put_bytes(
        content,
        media_type="application/octet-stream",
        producer="artifact-lineage-test",
        parent_artifact_ids=parent_artifact_ids,
    )


def _revision(store: ProductArtifactStore) -> int:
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


def _edges(store: ProductArtifactStore) -> tuple[tuple[str, str], ...]:
    with sqlite3.connect(store.database_path) as connection:
        return tuple(
            connection.execute(
                "SELECT parent_artifact_id,child_artifact_id "
                "FROM product_artifact_lineage "
                "ORDER BY parent_artifact_id,child_artifact_id"
            ).fetchall()
        )


def test_version_2_migration_backfills_index_without_changing_inventory(tmp_path):
    root = tmp_path / "artifacts"
    original = ProductArtifactStore(root)
    parent = _put(original, b"parent")
    middle = _put(
        original,
        b"middle",
        parent_artifact_ids=(parent.artifact_id,),
    )
    child = _put(
        original,
        b"child",
        parent_artifact_ids=(middle.artifact_id,),
    )
    before_revision = _revision(original)
    with sqlite3.connect(original.database_path) as connection:
        _drop_v4_curation_tables(connection)
        connection.execute("DROP TABLE product_artifact_lineage")
        connection.execute("PRAGMA user_version=2")

    migrated = ProductArtifactStore(root)

    assert _revision(migrated) == before_revision
    assert _edges(migrated) == tuple(
        sorted(
            (
                (parent.artifact_id, middle.artifact_id),
                (middle.artifact_id, child.artifact_id),
            )
        )
    )
    assert migrated.related(middle.artifact_id) == tuple(
        sorted((parent, child), key=lambda manifest: manifest.artifact_id)
    )
    with pytest.raises(ProductArtifactConflict, match="lineage"):
        migrated.delete(
            parent.artifact_id,
            confirmation=f"delete:{parent.artifact_id}",
        )
    with sqlite3.connect(migrated.database_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION
        )


def test_version_1_migration_backfills_lineage_and_seeds_one_baseline(tmp_path):
    root = tmp_path / "artifacts"
    original = ProductArtifactStore(root)
    parent = _put(original, b"version-one-parent")
    child = _put(
        original,
        b"version-one-child",
        parent_artifact_ids=(parent.artifact_id,),
    )
    with sqlite3.connect(original.database_path) as connection:
        _drop_v4_curation_tables(connection)
        connection.execute("DROP TABLE product_artifact_lineage")
        connection.execute("DROP TABLE product_artifact_inventory")
        connection.execute("PRAGMA user_version=1")

    migrated = ProductArtifactStore(root)

    assert _revision(migrated) == 1
    assert _edges(migrated) == ((parent.artifact_id, child.artifact_id),)
    assert migrated.related(child.artifact_id) == (parent,)


def test_failed_migration_rolls_back_schema_version_and_lineage_table(tmp_path):
    root = tmp_path / "artifacts"
    original = ProductArtifactStore(root)
    manifest = _put(original, b"missing-parent-migration-manifest")
    before_revision = _revision(original)
    manifest_value = manifest.as_dict()
    manifest_value["parent_artifact_ids"] = [f"sha256:{'0' * 64}"]
    manifest_json = json.dumps(
        manifest_value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    with sqlite3.connect(original.database_path) as connection:
        _drop_v4_curation_tables(connection)
        connection.execute("DROP TABLE product_artifact_lineage")
        connection.execute(
            "UPDATE product_artifacts SET manifest_json=? WHERE artifact_id=?",
            (manifest_json, manifest.artifact_id),
        )
        connection.execute("PRAGMA user_version=2")

    with pytest.raises(ProductArtifactIntegrityError, match="lineage"):
        ProductArtifactStore(root)

    with sqlite3.connect(original.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert (
            connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='product_artifact_lineage'"
            ).fetchone()
            is None
        )
        assert (
            connection.execute(
                "SELECT revision FROM product_artifact_inventory WHERE singleton=1"
            ).fetchone()[0]
            == before_revision
        )


def test_concurrent_version_2_migration_is_idempotent(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    original = ProductArtifactStore(root, busy_timeout_ms=10_000)
    parent = _put(original, b"migration-race-parent")
    child = _put(
        original,
        b"migration-race-child",
        parent_artifact_ids=(parent.artifact_id,),
    )
    with sqlite3.connect(original.database_path) as connection:
        _drop_v4_curation_tables(connection)
        connection.execute("DROP TABLE product_artifact_lineage")
        connection.execute("PRAGMA user_version=2")

    enter_migration = threading.Barrier(3)
    original_migrate = ProductArtifactStore._migrate_v2

    def synchronized_migrate(cls, connection):
        enter_migration.wait(timeout=5)
        return original_migrate(connection)

    monkeypatch.setattr(
        ProductArtifactStore,
        "_migrate_v2",
        classmethod(synchronized_migrate),
    )
    opened: list[ProductArtifactStore] = []
    errors: list[BaseException] = []

    def open_store() -> None:
        try:
            opened.append(ProductArtifactStore(root, busy_timeout_ms=10_000))
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    threads = tuple(threading.Thread(target=open_store, daemon=True) for _ in range(2))
    for thread in threads:
        thread.start()
    enter_migration.wait(timeout=5)
    for thread in threads:
        thread.join(timeout=10)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert len(opened) == 2
    assert _edges(opened[0]) == ((parent.artifact_id, child.artifact_id),)
    assert opened[1].related(parent.artifact_id) == (child,)


def test_concurrent_empty_store_creation_is_idempotent(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    enter_creation = threading.Barrier(3)
    original_create = ProductArtifactStore._create_schema

    def synchronized_create(cls, connection):
        enter_creation.wait(timeout=5)
        return original_create(connection)

    monkeypatch.setattr(
        ProductArtifactStore,
        "_create_schema",
        classmethod(synchronized_create),
    )
    opened: list[ProductArtifactStore] = []
    errors: list[BaseException] = []

    def open_store() -> None:
        try:
            opened.append(ProductArtifactStore(root, busy_timeout_ms=10_000))
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    threads = tuple(threading.Thread(target=open_store, daemon=True) for _ in range(2))
    for thread in threads:
        thread.start()
    enter_creation.wait(timeout=5)
    for thread in threads:
        thread.join(timeout=10)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert len(opened) == 2
    assert opened[0].enumerate_manifests() == ()
    assert opened[1].enumerate_manifests() == ()


def test_lineage_insert_failure_rolls_back_manifest_blob_and_revision(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    parent = _put(store, b"rollback-parent")
    before_revision = _revision(store)
    with store._connection() as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_product_artifact_lineage_insert
            BEFORE INSERT ON product_artifact_lineage
            BEGIN
                SELECT RAISE(ABORT, 'forced lineage insert failure');
            END
            """
        )

    with pytest.raises(ProductArtifactIntegrityError, match="could not be indexed"):
        _put(
            store,
            b"rollback-child",
            parent_artifact_ids=(parent.artifact_id,),
        )

    assert _revision(store) == before_revision
    assert store.enumerate_manifests() == (parent,)
    assert _edges(store) == ()
    assert tuple(
        path.relative_to(store.blob_root).as_posix()
        for path in store.blob_root.rglob("*")
        if path.is_file()
    ) == (parent.relative_path.removeprefix("blobs/sha256/"),)


def test_lineage_delete_failure_rolls_back_manifest_tombstone_and_revision(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    parent = _put(store, b"delete-rollback-parent")
    child = _put(
        store,
        b"delete-rollback-child",
        parent_artifact_ids=(parent.artifact_id,),
    )
    before_revision = _revision(store)
    with store._connection() as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_product_artifact_lineage_delete
            BEFORE DELETE ON product_artifact_lineage
            BEGIN
                SELECT RAISE(ABORT, 'forced lineage delete failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced lineage delete failure"):
        store.delete(
            child.artifact_id,
            confirmation=f"delete:{child.artifact_id}",
        )

    assert _revision(store) == before_revision
    assert store.require(child.artifact_id) == child
    assert store.related(parent.artifact_id) == (child,)
    assert (store.root / child.relative_path).is_file()
    with sqlite3.connect(store.database_path) as connection:
        assert (
            connection.execute(
                "SELECT 1 FROM product_artifact_deletions WHERE artifact_id=?",
                (child.artifact_id,),
            ).fetchone()
            is None
        )


def test_reimport_reconciles_exact_lineage_without_inventory_change(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    parent = _put(store, b"reimport-parent")
    unrelated_parent = _put(store, b"reimport-unrelated-parent")
    child = _put(
        store,
        b"reimport-child",
        parent_artifact_ids=(parent.artifact_id,),
    )
    before_revision = _revision(store)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute(
            "DELETE FROM product_artifact_lineage WHERE child_artifact_id=?",
            (child.artifact_id,),
        )
        connection.execute(
            "INSERT INTO product_artifact_lineage "
            "(parent_artifact_id,child_artifact_id) VALUES (?,?)",
            (unrelated_parent.artifact_id, child.artifact_id),
        )

    reimported = _put(
        store,
        b"reimport-child",
        parent_artifact_ids=(parent.artifact_id,),
    )

    assert reimported == child
    assert _revision(store) == before_revision
    assert _edges(store) == ((parent.artifact_id, child.artifact_id),)


def test_related_and_delete_decode_only_the_targeted_manifests(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    for index in range(30):
        _put(store, f"unrelated-{index}".encode())
    parent = _put(store, b"indexed-parent")
    child = _put(
        store,
        b"indexed-child",
        parent_artifact_ids=(parent.artifact_id,),
    )
    original_decode = ProductArtifactStore._decode_manifest_blob
    decode_count = 0

    def counted_decode(value):
        nonlocal decode_count
        decode_count += 1
        return original_decode(value)

    monkeypatch.setattr(
        ProductArtifactStore,
        "_decode_manifest_blob",
        staticmethod(counted_decode),
    )

    assert store.related(parent.artifact_id, limit=1) == (child,)
    assert decode_count == 2

    decode_count = 0
    with pytest.raises(ProductArtifactConflict, match="lineage"):
        store.delete(
            parent.artifact_id,
            confirmation=f"delete:{parent.artifact_id}",
        )
    assert decode_count == 1

    decode_count = 0
    assert store.delete(
        child.artifact_id,
        confirmation=f"delete:{child.artifact_id}",
    )
    assert decode_count == 2


def test_lineage_queries_have_parent_and_child_covering_indexes(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    parent = _put(store, b"query-plan-parent")
    with store._connection() as connection:
        parent_plan = " ".join(
            str(row["detail"])
            for row in connection.execute(
                "EXPLAIN QUERY PLAN SELECT 1 FROM product_artifact_lineage "
                "WHERE parent_artifact_id=? LIMIT 1",
                (parent.artifact_id,),
            ).fetchall()
        )
        child_plan = " ".join(
            str(row["detail"])
            for row in connection.execute(
                "EXPLAIN QUERY PLAN SELECT parent_artifact_id "
                "FROM product_artifact_lineage WHERE child_artifact_id=?",
                (parent.artifact_id,),
            ).fetchall()
        )

    assert "USING PRIMARY KEY" in parent_plan
    assert "product_artifact_lineage_child" in child_plan


def test_related_limit_applies_to_direct_relatives_not_the_global_inventory(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    target = _put(store, b"bounded-related-target")
    relatives = tuple(
        _put(
            store,
            f"bounded-relative-{index}".encode(),
            parent_artifact_ids=(target.artifact_id,),
        )
        for index in range(3)
    )
    for index in range(20):
        _put(store, f"bounded-unrelated-{index}".encode())

    with pytest.raises(ProductArtifactError, match="requested bound"):
        store.related(target.artifact_id, limit=2)
    assert store.related(target.artifact_id, limit=3) == tuple(
        sorted(relatives, key=lambda manifest: manifest.artifact_id)
    )


def test_current_schema_rejects_a_partial_reverse_lineage_index(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("DROP INDEX product_artifact_lineage_child")
        connection.execute(
            "CREATE INDEX product_artifact_lineage_child "
            "ON product_artifact_lineage(child_artifact_id,parent_artifact_id) "
            "WHERE child_artifact_id <> ''"
        )

    with pytest.raises(ProductArtifactError, match="lineage schema is invalid"):
        ProductArtifactStore(root)


def test_concurrent_parent_delete_and_child_publish_never_leave_dangling_lineage(
    tmp_path,
):
    root = tmp_path / "artifacts"
    publisher = ProductArtifactStore(root, busy_timeout_ms=10_000)
    deleter = ProductArtifactStore(root, busy_timeout_ms=10_000)
    parent = _put(publisher, b"concurrent-parent")
    start = threading.Barrier(3)
    published = []
    deleted = []
    publish_errors: list[BaseException] = []
    delete_errors: list[BaseException] = []

    def publish_child() -> None:
        start.wait(timeout=5)
        try:
            published.append(
                _put(
                    publisher,
                    b"concurrent-child",
                    parent_artifact_ids=(parent.artifact_id,),
                )
            )
        except BaseException as exc:  # pragma: no cover - asserted below
            publish_errors.append(exc)

    def delete_parent() -> None:
        start.wait(timeout=5)
        try:
            deleted.append(
                deleter.delete(
                    parent.artifact_id,
                    confirmation=f"delete:{parent.artifact_id}",
                )
            )
        except BaseException as exc:  # pragma: no cover - asserted below
            delete_errors.append(exc)

    publisher_thread = threading.Thread(target=publish_child, daemon=True)
    deleter_thread = threading.Thread(target=delete_parent, daemon=True)
    publisher_thread.start()
    deleter_thread.start()
    start.wait(timeout=5)
    publisher_thread.join(timeout=10)
    deleter_thread.join(timeout=10)

    assert not publisher_thread.is_alive()
    assert not deleter_thread.is_alive()
    assert (len(published), len(deleted)) in {(1, 0), (0, 1)}
    if published:
        assert len(delete_errors) == 1
        assert isinstance(delete_errors[0], ProductArtifactConflict)
        assert publish_errors == []
        assert publisher.require(parent.artifact_id) == parent
        assert _edges(publisher) == ((parent.artifact_id, published[0].artifact_id),)
    else:
        assert delete_errors == []
        assert len(publish_errors) == 1
        assert isinstance(publish_errors[0], ProductArtifactConflict)
        assert publisher.get(parent.artifact_id) is None
        assert _edges(publisher) == ()
