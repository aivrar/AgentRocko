"""storage-engine (owner decision 1, bug F7): ProductArtifactStore.release_finished_generation.

A finished operation's or job's own reference no longer protects its media: the store releases those references and
deletes the item in one transaction. Anything else keeps the item, says why, and changes nothing. delete() still
refuses every referenced item for every other caller. Only generated media (rework 1): a person's upload or import
and an item no operation or job records making are kept; release_imported takes a person's unreferenced upload or
import on an explicit request. A retry finishes a deletion whose blob an interruption left behind."""
import time

import pytest

from agent_rocko.artifact_curation import ArtifactCurationBatch, ArtifactCurationCommandItem, ArtifactCurationDesired
from agent_rocko.product_artifacts import (
    IMPORTED_PRODUCERS,
    ProductArtifactConflict,
    ProductArtifactReference,
    ProductArtifactStore,
)

NOW = time.time_ns()
DAY = 86_400 * 1_000_000_000


def _store(tmp_path):
    return ProductArtifactStore(tmp_path / "artifacts")


def _media(store, content=b"image bytes", media_type="image/png", producer="test", parents=()):
    return store.put_bytes(content, media_type=media_type, producer=producer, parent_artifact_ids=parents)


def _ref(store, artifact, kind="operation", owner="op-1", until=None, name=None):
    store.add_reference(ProductArtifactReference(
        name or f"{kind}:{owner}:{artifact.sha256[:12]}", artifact.artifact_id, kind, owner, "output", NOW - DAY,
        until))


def _release(store, artifact, states):
    return store.release_finished_generation(artifact.artifact_id, owner_states=states,
                                             confirmation=f"release-finished:{artifact.artifact_id}")


def _curate(store, artifact, **desired):
    state = store.get_curation("person", artifact.artifact_id)
    store.apply_curation_batch("person", ArtifactCurationBatch((ArtifactCurationCommandItem(
        artifact_id=artifact.artifact_id, expected_revision=state.revision,
        expected_change_token=state.change_token, desired=ArtifactCurationDesired(**desired)),)),
        idempotency_key="curate-" + artifact.sha256[:8])


def test_a_finished_generation_is_freed_with_its_references_in_one_step(tmp_path):
    store = _store(tmp_path)
    image = _media(store)
    _ref(store, image, "operation", "op-1")
    _ref(store, image, "job", "hosted-1", name="hosted-1-output-0")
    blob = store.root / image.relative_path
    with pytest.raises(ProductArtifactConflict):  # delete() is unchanged for every other caller
        store.delete(image.artifact_id, confirmation=f"delete:{image.artifact_id}")
    result = _release(store, image, {("operation", "op-1"): "ended", ("job", "hosted-1"): "ended"})
    assert result["deleted"] is True and result["released_references"] == 2
    assert result["size_bytes"] == image.size_bytes
    assert store.get(image.artifact_id) is None and not blob.exists()
    assert store.references(image.artifact_id) == ()
    again = _release(store, image, {})
    assert again == {"artifact_id": image.artifact_id, "deleted": False, "reason": "missing", "reasons": ["missing"]}
    assert store.release_imported(image.artifact_id, confirmation=f"release-imported:{image.artifact_id}") == again


def test_an_item_with_no_generation_record_and_a_non_library_item_are_kept(tmp_path):
    store = _store(tmp_path)
    loose = _media(store, b"loose sound", "audio/wav")  # no operation or job made it, as far as the store knows
    kept = _release(store, loose, {})
    assert kept["deleted"] is False and kept["reasons"] == ["no_generation_record"] and store.get(loose.artifact_id)
    pinned_only = _media(store, b"pinned only")
    _ref(store, pinned_only, "project", "project-1")
    assert "no_generation_record" in _release(store, pinned_only, {})["reasons"]
    pack = _media(store, b"pack payload", "application/octet-stream")
    _ref(store, pack)
    kept = _release(store, pack, {("operation", "op-1"): "ended"})
    assert kept["deleted"] is False and kept["reason"] == "not_library_media" and store.get(pack.artifact_id)


@pytest.mark.parametrize("producer", sorted(IMPORTED_PRODUCERS))
def test_a_persons_upload_or_import_is_never_released_as_generation(tmp_path, producer):
    store = _store(tmp_path)
    upload = _media(store, b"my holiday clip", "video/mp4", producer=producer)
    alone = _release(store, upload, {})
    assert alone["deleted"] is False and alone["reasons"] == ["imported", "no_generation_record"]
    _ref(store, upload, "job", "hosted-1", name="hosted-1-input-0")  # a finished job used it as its input
    used = _release(store, upload, {("job", "hosted-1"): "ended"})
    assert used["deleted"] is False and used["reasons"] == ["imported"] and store.get(upload.artifact_id)


def test_release_imported_takes_only_an_unreferenced_uncurated_upload(tmp_path):
    store = _store(tmp_path)
    upload = _media(store, b"upload", producer="agent-rocko.vme.upload")
    with pytest.raises(ValueError):
        store.release_imported(upload.artifact_id, confirmation=f"release-finished:{upload.artifact_id}")
    referenced = _media(store, b"in a project", producer="agent-rocko.vme.upload")
    _ref(store, referenced, "project", "project-1")
    tagged = _media(store, b"tagged upload", producer="agent-rocko.vme.ingress")
    _curate(store, tagged, tags=("mine",))
    parent = _media(store, b"parent upload", producer="agent-rocko.vme.upload")
    _media(store, b"derived", parents=(parent.artifact_id,))
    generated = _media(store, b"generated")

    def release(artifact):
        return store.release_imported(artifact.artifact_id, confirmation=f"release-imported:{artifact.artifact_id}")
    assert release(referenced)["reasons"] == ["referenced"]
    assert release(tagged)["reasons"] == ["curated"]
    assert release(parent)["reasons"] == ["lineage_parent"]
    assert release(generated)["reasons"] == ["not_imported"]
    blob = store.root / upload.relative_path
    result = release(upload)
    assert result["deleted"] is True and result["size_bytes"] == upload.size_bytes
    assert store.get(upload.artifact_id) is None and not blob.exists()
    assert all(store.get(item.artifact_id) for item in (referenced, tagged, parent, generated))


@pytest.mark.parametrize("step", ["finished", "imported"])
def test_a_retry_finishes_a_deletion_that_stopped_before_its_blob_went(tmp_path, monkeypatch, step):
    store = _store(tmp_path)
    if step == "finished":
        item = _media(store)
        _ref(store, item)

        def run():
            return _release(store, item, {("operation", "op-1"): "ended"})
    else:
        item = _media(store, producer="agent-rocko.vme.upload")

        def run():
            return store.release_imported(item.artifact_id, confirmation=f"release-imported:{item.artifact_id}")
    blob = store.root / item.relative_path
    real = store._finish_tombstoned_deletion

    def crash(artifact_id):
        raise KeyboardInterrupt("process ended after the commit")
    monkeypatch.setattr(store, "_finish_tombstoned_deletion", crash)
    with pytest.raises(KeyboardInterrupt):
        run()
    assert store.get(item.artifact_id) is None and blob.exists()  # committed, blob left behind
    monkeypatch.setattr(store, "_finish_tombstoned_deletion", real)
    again = run()
    assert again["reason"] == "finished_earlier_deletion" and again["blob_removed"] is True
    assert again["deleted"] is False and again["size_bytes"] == item.size_bytes and not blob.exists()
    assert run()["reason"] == "missing"  # nothing left to finish


@pytest.mark.parametrize(("kind", "reason"), [("project", "project"), ("canvas", "canvas"),
                                              ("component", "component"), ("system", "system")])
def test_project_canvas_component_and_system_references_keep_the_item(tmp_path, kind, reason):
    store = _store(tmp_path)
    image = _media(store)
    _ref(store, image, "operation", "op-1")
    _ref(store, image, kind, "owner-1")
    result = _release(store, image, {("operation", "op-1"): "ended"})
    assert result["deleted"] is False and result["reason"] == reason
    assert store.get(image.artifact_id) and len(store.references(image.artifact_id)) == 2


def test_a_pinned_item_and_a_curated_item_are_kept(tmp_path):
    store = _store(tmp_path)
    pinned = _media(store, b"pinned")
    _ref(store, pinned)
    _curate(store, pinned, pinned=True)
    tagged = _media(store, b"tagged")
    _ref(store, tagged)
    _curate(store, tagged, tags=("favourite",))
    first = _release(store, pinned, {("operation", "op-1"): "ended"})
    assert first["deleted"] is False and first["reason"] == "pinned" and "curated" in first["reasons"]
    second = _release(store, tagged, {("operation", "op-1"): "ended"})
    assert second["deleted"] is False and second["reasons"] == ["curated"]
    assert store.get(pinned.artifact_id) and store.get(tagged.artifact_id)


def test_a_lineage_parent_is_kept_until_its_child_is_gone(tmp_path):
    store = _store(tmp_path)
    parent = _media(store, b"parent")
    child = _media(store, b"child", parents=(parent.artifact_id,))
    _ref(store, parent)
    _ref(store, child)
    ended = {("operation", "op-1"): "ended"}
    assert _release(store, parent, ended)["reason"] == "lineage_parent"
    assert _release(store, child, ended)["deleted"] is True
    assert _release(store, parent, ended)["deleted"] is True


@pytest.mark.parametrize(("states", "reason"), [({("operation", "op-1"): "active"}, "owner_active"),
                                                ({("operation", "op-1"): "unknown"}, "owner_unknown"),
                                                ({}, "owner_unknown")])
def test_an_unfinished_or_unknown_operation_keeps_its_media(tmp_path, states, reason):
    store = _store(tmp_path)
    video = _media(store, b"video", "video/mp4")
    _ref(store, video)
    result = _release(store, video, states)
    assert result["deleted"] is False and result["reason"] == reason
    assert store.get(video.artifact_id) and len(store.references(video.artifact_id)) == 1


def test_one_unfinished_owner_among_finished_ones_keeps_the_item(tmp_path):
    store = _store(tmp_path)
    image = _media(store)
    _ref(store, image, "operation", "op-1")
    _ref(store, image, "operation", "op-2")
    result = _release(store, image, {("operation", "op-1"): "ended", ("operation", "op-2"): "active"})
    assert result["deleted"] is False and result["reasons"] == ["owner_active"]
    assert len(store.references(image.artifact_id)) == 2  # nothing released when the item stays


def test_a_reference_inside_its_retention_keeps_the_item(tmp_path):
    store = _store(tmp_path)
    image = _media(store)
    _ref(store, image, until=time.time_ns() + DAY)
    assert _release(store, image, {("operation", "op-1"): "ended"})["reason"] == "retained"


def test_the_release_needs_exact_confirmation_and_valid_owner_states(tmp_path):
    store = _store(tmp_path)
    image = _media(store)
    with pytest.raises(ValueError):
        store.release_finished_generation(image.artifact_id, owner_states={},
                                          confirmation=f"delete:{image.artifact_id}")
    for bad in ({("project", "p"): "ended"}, {("operation", "op-1"): "done"}, {"op-1": "ended"}):
        with pytest.raises(ValueError):
            _release(store, image, bad)
    assert store.get(image.artifact_id)


def test_the_generation_scan_reports_what_keeps_each_item(tmp_path):
    store = _store(tmp_path)
    parent = _media(store, b"parent")
    child = _media(store, b"child shot", producer="browser.control", parents=(parent.artifact_id,))
    _ref(store, child, "operation", "op-9", until=None)
    _curate(store, parent, notes="keep this")
    _media(store, b"text", "text/plain")  # not library media: not listed
    upload = _media(store, b"upload", producer="agent-rocko.vme.upload")
    with store.generation_scan() as (_revision, count, total, rows):
        rows = {row["artifact_id"]: row for row in rows}
    assert count == 3 and total == parent.size_bytes + child.size_bytes + upload.size_bytes
    assert rows[upload.artifact_id]["imported"] and not rows[child.artifact_id]["imported"]
    assert rows[parent.artifact_id]["lineage_parent"] and rows[parent.artifact_id]["curated"]
    assert rows[parent.artifact_id]["references"] == ()
    assert rows[child.artifact_id]["category"] == "browser"
    assert rows[child.artifact_id]["references"] == (("operation", "op-9", None),)


def test_the_generation_scan_bounds_the_references_it_lists(tmp_path):
    from agent_rocko.product_artifacts import MAX_GENERATION_SCAN_REFERENCES
    store = _store(tmp_path)
    image = _media(store)
    for index in range(MAX_GENERATION_SCAN_REFERENCES + 1):
        _ref(store, image, owner=f"op-{index}")
    with store.generation_scan(category="image") as (_revision, _count, _total, rows):
        (row,) = list(rows)
    assert row["references"] is None


def test_a_persons_upload_of_bytes_that_already_exist_as_generated_media_is_kept(tmp_path):
    """Rework 2: the upload reuses the generated item's manifest (its producer included); the import mark keeps it."""
    import base64
    import hashlib

    from agent_rocko.product_artifacts import IMPORT_MARK_OWNER
    from agent_rocko.vme_media_upload import VmeMediaUploadStore
    store = _store(tmp_path)
    content = b"\x89PNG\r\n\x1a\nthe same picture"
    generated = _media(store, content)
    _ref(store, generated)
    uploads = VmeMediaUploadStore(tmp_path / "uploads", store, allowed_media_types=frozenset({"image/png"}),
                                  signature_matches=lambda _type, _head: True)
    upload_id = "vme-upload-" + "b" * 32
    uploads.begin("person", upload_id, "image/png", len(content))
    uploads.append("person", upload_id, 0, base64.b64encode(content).decode(), hashlib.sha256(content).hexdigest(),
                   check_active=lambda: None)
    uploads.finish("person", upload_id, check_active=lambda: None)
    assert store.get(generated.artifact_id).producer == "test"  # the existing manifest was reused
    marks = [ref for ref in store.references(generated.artifact_id) if ref.owner_id == IMPORT_MARK_OWNER]
    assert len(marks) == 1 and marks[0].owner_kind == "system"
    kept = _release(store, generated, {("operation", "op-1"): "ended"})
    assert kept["deleted"] is False and kept["reasons"] == ["imported"] and store.get(generated.artifact_id)
    with store.generation_scan() as (_revision, _count, _total, rows):
        assert [row["imported"] for row in rows] == [True]

    def release_imported():
        return store.release_imported(generated.artifact_id,
                                      confirmation=f"release-imported:{generated.artifact_id}")
    assert release_imported()["reasons"] == ["referenced"]  # the job's own reference still holds it
    store.remove_reference(f"operation:op-1:{generated.sha256[:12]}", expected_artifact_id=generated.artifact_id)
    assert release_imported()["deleted"] is True  # the mark is not a hold: it goes with the item
    assert store.references(generated.artifact_id) == ()


def test_the_import_mark_is_idempotent_and_skipped_for_an_import_producer(tmp_path):
    store = _store(tmp_path)
    generated = _media(store)
    first = store.mark_imported(generated.artifact_id, producer="agent-rocko.vme.ingress")
    assert store.mark_imported(generated.artifact_id, producer="agent-rocko.workspace-attachment") == first
    upload = _media(store, b"upload", producer="agent-rocko.vme.upload")
    assert store.mark_imported(upload.artifact_id, producer="agent-rocko.vme.upload") is None
    with pytest.raises(ValueError):
        store.mark_imported(generated.artifact_id, producer="test")


def test_the_library_delete_takes_a_persons_upload_whose_only_reference_is_the_import_mark(tmp_path):
    """Rework 3 (finding 2): the import mark is not a hold for the Library's delete or the Media page's retention."""
    from agent_rocko.product_artifacts import IMPORT_MARK_OWNER, ProductArtifactConflict
    store = _store(tmp_path)
    marked = _media(store, b"a person's upload")
    store.mark_imported(marked.artifact_id, producer="agent-rocko.vme.upload")
    held = _media(store, b"an upload a project still uses")
    store.mark_imported(held.artifact_id, producer="agent-rocko.vme.upload")
    _ref(store, held, "project", "project-1")
    with store.retention_scan() as (_revision, _count, _total, rows):
        assert {row["artifact_id"]: row["referenced"] for row in rows} == {marked.artifact_id: False,
                                                                            held.artifact_id: True}
    assert store.delete(marked.artifact_id, confirmation=f"delete:{marked.artifact_id}") is True
    assert store.get(marked.artifact_id) is None
    assert store.get_reference(f"{IMPORT_MARK_OWNER}:{marked.sha256}") is None  # gone in the same transaction
    with pytest.raises(ProductArtifactConflict):
        store.delete(held.artifact_id, confirmation=f"delete:{held.artifact_id}")
    assert store.get(held.artifact_id) is not None and len(store.references(held.artifact_id)) == 2
