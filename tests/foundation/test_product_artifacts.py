from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agent_rocko.product_artifacts import (
    ARTIFACT_TRANSFER_CHUNK_BYTES,
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactIntegrityError,
    ProductArtifactReference,
    ProductArtifactStore,
)


def _put(store: ProductArtifactStore, content: bytes, **kwargs):
    return store.put_bytes(
        content,
        media_type=kwargs.pop("media_type", "application/octet-stream"),
        producer=kwargs.pop("producer", "agent-rocko-test"),
        **kwargs,
    )


def test_product_artifact_range_integrity_and_restart(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root, max_artifact_bytes=1024 * 1024)
    content = bytes(range(256)) * 32
    manifest = _put(store, content, metadata={"kind": "fixture"})

    assert (
        b"".join(store.iter_range(manifest.artifact_id, start=10, end_exclusive=40))
        == content[10:40]
    )
    assert ProductArtifactStore(root).require(manifest.artifact_id) == manifest

    target = root / manifest.relative_path
    target.write_bytes(b"tampered")
    with pytest.raises(ProductArtifactIntegrityError, match="size mismatch"):
        store.verify(manifest.artifact_id)


def test_internal_verified_path_resolves_only_the_exact_cas_blob(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    manifest = _put(store, b"GGUF-test-model")

    resolved_manifest, path = store.resolve_verified_path(manifest.artifact_id)

    assert resolved_manifest == manifest
    assert path == (root / manifest.relative_path).resolve()
    assert path.read_bytes() == b"GGUF-test-model"


def test_manifest_directory_is_bounded_keyset_and_restart_safe(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    manifests = tuple(_put(store, f"artifact-{index}".encode()) for index in range(5))
    expected_ids = tuple(sorted(item.artifact_id for item in manifests))

    first = store.enumerate_manifests(limit=2)
    second = store.enumerate_manifests(after_artifact_id=first[-1].artifact_id, limit=2)
    third = ProductArtifactStore(root).enumerate_manifests(
        after_artifact_id=second[-1].artifact_id, limit=2
    )

    assert tuple(item.artifact_id for item in first + second + third) == expected_ids
    assert len({item.artifact_id for item in first + second + third}) == 5


@pytest.mark.parametrize(
    "kwargs",
    (
        {"after_artifact_id": "not-an-artifact"},
        {"limit": 0},
        {"limit": 101},
        {"limit": True},
    ),
)
def test_manifest_directory_rejects_invalid_arguments(tmp_path, kwargs):
    store = ProductArtifactStore(tmp_path / "artifacts")

    with pytest.raises(ValueError):
        store.enumerate_manifests(**kwargs)


def test_manifest_directory_fails_closed_on_corrupt_index_row(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    manifest = _put(store, b"indexed-artifact")
    with store._connection() as connection:
        connection.execute(
            "UPDATE product_artifacts SET size_bytes=size_bytes+1 WHERE artifact_id=?",
            (manifest.artifact_id,),
        )

    with pytest.raises(ProductArtifactIntegrityError, match="disagree"):
        store.enumerate_manifests()


def test_verified_range_does_not_hash_a_large_artifact_twice(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    content = bytes(range(256)) * 32
    manifest = _put(store, content)
    original_hash = store._hash_file
    hash_calls = 0

    def counted_hash(path):
        nonlocal hash_calls
        hash_calls += 1
        return original_hash(path)

    monkeypatch.setattr(store, "_hash_file", counted_hash)
    verified = store.verify(manifest.artifact_id)
    delivered = b"".join(
        store.iter_verified_range(verified, start=10, end_exclusive=40)
    )

    assert delivered == content[10:40]
    assert hash_calls == 1


def test_repeated_ranges_reuse_only_an_unchanged_full_verification(
    tmp_path, monkeypatch
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    content = bytes(range(256)) * 32
    manifest = _put(store, content)
    target = store.root / manifest.relative_path
    original_hash = store._hash_file
    hash_calls = 0

    def counted_hash(path):
        nonlocal hash_calls
        hash_calls += 1
        return original_hash(path)

    monkeypatch.setattr(store, "_hash_file", counted_hash)
    assert b"".join(
        store.iter_range(manifest.artifact_id, start=0, end_exclusive=32)
    ) == content[:32]
    assert b"".join(
        store.iter_range(manifest.artifact_id, start=32, end_exclusive=64)
    ) == content[32:64]
    assert hash_calls == 1

    changed = bytearray(content)
    changed[-1] ^= 1
    target.write_bytes(changed)
    with pytest.raises(ProductArtifactIntegrityError, match="hash mismatch"):
        store.verify(manifest.artifact_id)
    assert hash_calls == 2


def test_full_artifact_verification_is_cooperatively_cancellable(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    manifest = _put(store, b"x" * (ARTIFACT_TRANSFER_CHUNK_BYTES * 2))
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks == 2

    with pytest.raises(ProductArtifactCancellationError, match="cancelled"):
        store.verify(manifest.artifact_id, cancel_check=cancelled)

    assert checks == 2


@pytest.mark.parametrize("cancel_at_check", (3, 7))
def test_byte_import_is_cooperatively_cancellable_without_cas_residue(
    tmp_path, cancel_at_check
):
    store = ProductArtifactStore(tmp_path / "artifacts")
    content = b"x" * (ARTIFACT_TRANSFER_CHUNK_BYTES * 2)
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks == cancel_at_check

    with pytest.raises(ProductArtifactCancellationError, match="cancelled"):
        _put(store, content, cancel_check=cancelled)

    assert store.enumerate_manifests() == ()
    assert not tuple(path for path in store.blob_root.rglob("*") if path.is_file())
    assert not tuple(store.temporary_root.iterdir())


def test_failed_imports_do_not_leave_unindexed_cas_blobs(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    missing_parent = f"sha256:{'0' * 64}"

    with pytest.raises(ProductArtifactConflict, match="parent artifact is missing"):
        _put(store, b"missing-parent", parent_artifact_ids=(missing_parent,))

    assert not tuple(path for path in store.blob_root.rglob("*") if path.is_file())
    assert not tuple(store.temporary_root.iterdir())


def test_database_insert_failure_rolls_back_only_the_new_unindexed_blob(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    with store._connection() as connection:
        connection.executescript(
            """
            CREATE TRIGGER reject_product_artifact_insert
            BEFORE INSERT ON product_artifacts
            BEGIN
                SELECT RAISE(ABORT, 'forced artifact insert failure');
            END;
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced artifact insert failure"):
        _put(store, b"database-failure")

    assert not tuple(path for path in store.blob_root.rglob("*") if path.is_file())
    assert not tuple(store.temporary_root.iterdir())


def test_failed_import_rollback_retains_a_blob_referenced_by_a_committed_row(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    content = b"committed-content"
    manifest = _put(store, content, media_type="text/plain")
    target = store.root / manifest.relative_path
    target.unlink()

    with pytest.raises(ProductArtifactConflict, match="different immutable metadata"):
        _put(store, content, media_type="application/octet-stream")

    assert target.read_bytes() == content
    assert store.require(manifest.artifact_id) == manifest


def test_product_artifact_lineage_metadata_is_immutable_and_reference_aware(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    parent = _put(store, b"source", media_type="text/plain")
    child = _put(
        store,
        b"derived",
        media_type="text/plain",
        parent_artifact_ids=(parent.artifact_id,),
        provenance={"tool": "test-renderer", "version": "1"},
        operation_id="operation-1",
        job_id="job-1",
    )
    assert [item.artifact_id for item in store.related(parent.artifact_id)] == [
        child.artifact_id
    ]

    with pytest.raises(ProductArtifactConflict, match="different immutable metadata"):
        _put(store, b"derived", media_type="video/mp4")

    now = time.time_ns()
    reference = ProductArtifactReference(
        reference_id="reference-job-output",
        artifact_id=child.artifact_id,
        owner_kind="job",
        owner_id="job-1",
        purpose="output",
        created_at_ns=now,
        retain_until_ns=now + 100,
    )
    ensured, created = store.ensure_reference(reference)
    assert ensured == reference
    assert created is True
    ensured, created = store.ensure_reference(reference)
    assert ensured == reference
    assert created is False
    with pytest.raises(ProductArtifactConflict, match="retention"):
        store.remove_reference(
            reference.reference_id,
            expected_artifact_id=child.artifact_id,
            now_ns=now + 50,
        )
    assert store.remove_reference(
        reference.reference_id,
        expected_artifact_id=child.artifact_id,
        now_ns=now + 101,
    )

    with pytest.raises(ProductArtifactConflict, match="lineage"):
        store.delete(
            parent.artifact_id,
            confirmation=f"delete:{parent.artifact_id}",
        )
    assert store.delete(
        child.artifact_id,
        confirmation=f"delete:{child.artifact_id}",
    )
    assert store.delete(
        child.artifact_id,
        confirmation=f"delete:{child.artifact_id}",
    )
    assert store.delete(
        parent.artifact_id,
        confirmation=f"delete:{parent.artifact_id}",
    )


def test_artifact_reference_lookup_uses_artifact_first_covering_index(tmp_path):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    with sqlite3.connect(store.database_path) as connection:
        plan = " ".join(
            str(row[3])
            for row in connection.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM product_artifact_references "
                "WHERE artifact_id=? ORDER BY created_at_ns,reference_id LIMIT ?",
                ("sha256:" + "0" * 64, 1001),
            ).fetchall()
        )
        connection.execute("DROP INDEX product_artifact_reference_artifact")
    assert "product_artifact_reference_artifact" in plan

    ProductArtifactStore(root)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("DROP INDEX product_artifact_reference_artifact")
        connection.execute(
            "CREATE INDEX product_artifact_reference_artifact "
            "ON product_artifact_references(owner_id)"
        )
    with pytest.raises(ProductArtifactError, match="reference index"):
        ProductArtifactStore(root)


def test_product_artifact_streams_a_real_file_and_requires_exact_delete(tmp_path):
    source = tmp_path / "media.bin"
    source.write_bytes(b"large-media" * 1000)
    store = ProductArtifactStore(tmp_path / "store")
    manifest = store.put_file(
        source,
        media_type="application/octet-stream",
        producer="creator-worker",
    )
    assert manifest.size_bytes == source.stat().st_size
    with pytest.raises(ValueError, match="exact confirmation"):
        store.delete(manifest.artifact_id, confirmation="yes")


def test_put_file_accepts_matching_expected_content_identity(tmp_path):
    content = b"verified-content-identity"
    source = tmp_path / "verified.bin"
    source.write_bytes(content)
    expected_sha256 = hashlib.sha256(content).hexdigest()
    store = ProductArtifactStore(tmp_path / "store")

    manifest = store.put_file(
        source,
        media_type="application/octet-stream",
        producer="creator-worker",
        expected_sha256=expected_sha256,
        expected_size_bytes=len(content),
    )

    assert manifest.sha256 == expected_sha256
    assert manifest.size_bytes == len(content)
    assert store.verify(manifest.artifact_id) == manifest


@pytest.mark.parametrize(
    ("expectation", "error"),
    (
        ({"expected_sha256": "0" * 64}, "expected_sha256"),
        ({"expected_size_bytes": 1}, "expected_size_bytes"),
    ),
)
def test_put_file_rejects_mismatched_expected_identity_without_residue(
    tmp_path, expectation, error
):
    source = tmp_path / "mismatch.bin"
    source.write_bytes(b"content-that-must-not-be-installed")
    store = ProductArtifactStore(tmp_path / "store")

    with pytest.raises(ProductArtifactConflict, match=error):
        store.put_file(
            source,
            media_type="application/octet-stream",
            producer="creator-worker",
            **expectation,
        )

    assert store.enumerate_manifests() == ()
    assert not tuple(path for path in store.blob_root.rglob("*") if path.is_file())
    assert not tuple(store.temporary_root.iterdir())


def test_ensure_file_reports_the_single_created_row_under_concurrency(tmp_path):
    content = b"concurrent-content-identity" * 4096
    source = tmp_path / "concurrent.bin"
    source.write_bytes(content)
    expected_sha256 = hashlib.sha256(content).hexdigest()
    store = ProductArtifactStore(tmp_path / "store")
    worker_count = 4
    ready = threading.Barrier(worker_count)

    def ensure(_index):
        ready.wait(timeout=5)
        return store.ensure_file(
            source,
            media_type="application/octet-stream",
            producer="creator-worker",
            created_at_ns=100,
            expected_sha256=expected_sha256,
            expected_size_bytes=len(content),
        )

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        outcomes = tuple(executor.map(ensure, range(worker_count)))

    assert sum(created for _manifest, created in outcomes) == 1
    manifests = tuple(manifest for manifest, _created in outcomes)
    assert all(manifest == manifests[0] for manifest in manifests)
    assert store.enumerate_manifests() == (manifests[0],)
    assert (
        store.put_file(
            source,
            media_type="application/octet-stream",
            producer="creator-worker",
            created_at_ns=100,
            expected_sha256=expected_sha256,
            expected_size_bytes=len(content),
        )
        == manifests[0]
    )
    assert not tuple(store.temporary_root.iterdir())


def test_tombstone_retry_finishes_blob_cleanup_after_unlink_failure(
    tmp_path,
    monkeypatch,
):
    root = tmp_path / "artifacts"
    store = ProductArtifactStore(root)
    manifest = _put(store, b"windows-active-transfer")
    target = root / manifest.relative_path
    original_unlink = Path.unlink
    failed_once = False

    def fail_target_once(path, *args, **kwargs):
        nonlocal failed_once
        if path == target and not failed_once:
            failed_once = True
            raise PermissionError("artifact is held by an active transfer")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_target_once)

    with pytest.raises(PermissionError, match="active transfer"):
        store.delete(
            manifest.artifact_id,
            confirmation=f"delete:{manifest.artifact_id}",
        )

    assert store.get(manifest.artifact_id) is None
    assert target.is_file()

    restarted = ProductArtifactStore(root)
    assert restarted.delete(
        manifest.artifact_id,
        confirmation=f"delete:{manifest.artifact_id}",
    )
    assert not target.exists()
    assert restarted.delete(
        manifest.artifact_id,
        confirmation=f"delete:{manifest.artifact_id}",
    )
