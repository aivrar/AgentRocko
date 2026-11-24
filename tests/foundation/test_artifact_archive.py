"""Media archive export bundles and retention cleanup (Omni outputs zip/prune, adapted)."""
import io
import json
import time
import zipfile

import pytest

from agent_rocko.product_application_services import build_core_product_application_services
from agent_rocko.product_artifacts import ProductArtifactCancellationError, ProductArtifactReference, ProductArtifactStore
from agent_rocko.artifact_archive import export_media_bundle

from .test_product_application_services import _context

DAY_NS = 86_400 * 1_000_000_000


def test_category_budget_and_browser_references_are_independent(tmp_path):
    store = ProductArtifactStore(tmp_path/'artifacts')
    image = store.put_bytes(b'image', media_type='image/png', producer='test')
    screen = store.put_bytes(b'screenshot', media_type='image/png', producer='browser.control')
    sound = store.put_bytes(b'sound', media_type='audio/wav', producer='test')
    archive = store.put_bytes(b'zip', media_type='application/zip', producer='artifacts.export_bundle')
    now = time.time_ns()
    store.add_reference(ProductArtifactReference('vision-active', screen.artifact_id, 'operation', 'vision', 'screenshot', now, None))
    call = _registry(store)
    overview = call({'action':'storage_categories'})
    assert overview.ok, overview.error_message
    categories = {row['id']: row for row in overview.result['categories']}
    assert sum(row['count'] for row in categories.values()) == 4
    assert categories['browser']['protected_bytes'] == screen.size_bytes
    assert categories['image']['reclaimable_bytes'] == image.size_bytes
    assert categories['exports']['reclaimable_bytes'] == archive.size_bytes
    screen_plan = call({'action':'retention_preview','category':'browser','max_total_gb':0}).result
    assert screen_plan['media_count'] == 1 and not screen_plan['candidates'] and not screen_plan['within_budget_after']
    image_plan = call({'action':'retention_preview','category':'image','max_total_gb':0}).result
    assert [row['artifact_id'] for row in image_plan['candidates']] == [image.artifact_id]
    assert image_plan['media_total_bytes'] == image.size_bytes
    removed = call({'action':'retention_apply','artifact_ids':[row['artifact_id'] for row in image_plan['candidates']]})
    assert removed.result['deleted_count'] == 1
    assert store.get(screen.artifact_id) and store.get(sound.artifact_id) and store.get(archive.artifact_id)
    assert call({'action':'retention_preview','category':"browser' OR 1=1",'max_total_gb':0}).status == 400


def _registry(store):
    registry = build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store)
    return lambda payload: registry.invoke("artifacts.manage", _context("archive-test", "artifacts:manage"), payload)


def test_export_bundle_is_a_verified_zip_artifact_with_provenance(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    image = store.put_bytes(b"\x89PNG fixture image", media_type="image/png", producer="test")
    sound = store.put_bytes(b"RIFF fixture sound", media_type="audio/wav", producer="test")
    notes = store.put_bytes(b"subtitle text\n" * 20, media_type="text/plain", producer="test")
    call = _registry(store)
    result = call({"action": "export_bundle", "artifact_ids": [image.artifact_id, sound.artifact_id, notes.artifact_id],
                   "name": "My export/../evil"})
    assert result.ok, result.error_message
    bundle = result.result["artifact"]
    assert bundle["media_type"] == "application/zip" and result.result["file_name"] == "My export..evil.zip"
    assert not bundle["parent_artifact_ids"], "exporting must not retain members through lineage"
    content = b"".join(store.iter_range(bundle["artifact_id"]))
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = archive.namelist()
        assert names[:3] == [f"0001-{image.sha256[:16]}.png", f"0002-{sound.sha256[:16]}.wav",
                             f"0003-{notes.sha256[:16]}.txt"]
        assert archive.read(names[0]) == b"\x89PNG fixture image"
        assert archive.getinfo(names[0]).compress_type == zipfile.ZIP_STORED
        assert archive.getinfo(names[2]).compress_type == zipfile.ZIP_DEFLATED
        listing = json.loads(archive.read("agent-rocko-export.json"))
    assert [item["artifact_id"] for item in listing["members"]] == [image.artifact_id, sound.artifact_id, notes.artifact_id]
    assert listing["member_bytes"] == image.size_bytes + sound.size_bytes + notes.size_bytes
    too_large = call({"action": "export_bundle", "artifact_ids": [image.artifact_id], "max_total_bytes": 4})
    assert too_large.status == 413 and too_large.error_code == "artifacts.bundle_too_large"
    assert call({"action": "export_bundle", "artifact_ids": [image.artifact_id, image.artifact_id]}).status == 400
    assert call({"action": "export_bundle", "artifact_ids": ["sha256:" + "0" * 64]}).status == 404
    assert call({"action": "export_bundle", "artifact_ids": [image.artifact_id], "path": "/tmp"}).status == 400
    assert not list((tmp_path / "artifacts" / "temporary").glob(".export-*")), "temporary archives are removed"


def test_retention_previews_then_deletes_only_unreferenced_library_media(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    now = time.time_ns()
    old = store.put_bytes(b"old image" * 10, media_type="image/png", producer="test", metadata={"title":"Lighthouse storyboard"}, created_at_ns=now - 90 * DAY_NS)
    pinned = store.put_bytes(b"old pinned", media_type="video/mp4", producer="test", created_at_ns=now - 80 * DAY_NS)
    parent = store.put_bytes(b"old parent", media_type="audio/wav", producer="test", created_at_ns=now - 70 * DAY_NS)
    store.put_bytes(b"derived child", media_type="audio/wav", producer="test", parent_artifact_ids=(parent.artifact_id,),
                    created_at_ns=now - 60 * DAY_NS)
    recent = store.put_bytes(b"recent image", media_type="image/png", producer="test", created_at_ns=now - DAY_NS)
    data = store.put_bytes(b"old data", media_type="application/json", producer="test", created_at_ns=now - 99 * DAY_NS)
    store.add_reference(ProductArtifactReference("project-keep", pinned.artifact_id, "project", "p1", "timeline",
                                                 now, None))
    call = _registry(store)
    preview = call({"action": "retention_preview", "older_than_days": 30})
    assert preview.ok, preview.error_message
    plan = preview.result
    assert plan["mutates"] is False and plan["media_count"] == 5
    assert [item["artifact_id"] for item in plan["candidates"]][:1] == [old.artifact_id]
    assert plan["candidates"][0]["display_name"] == "Lighthouse storyboard"
    chosen = {item["artifact_id"] for item in plan["candidates"]}
    assert pinned.artifact_id not in chosen and parent.artifact_id not in chosen
    assert recent.artifact_id not in chosen and data.artifact_id not in chosen
    assert plan["kept"] == {"referenced": 1, "lineage_parent": 1}
    # A budget smaller than everything removes oldest unreferenced media first.
    budget = call({"action": "retention_preview", "max_total_gb": 0}).result
    assert [item["reason"] for item in budget["candidates"]] == ["max_total"] * len(budget["candidates"])
    assert recent.artifact_id in {item["artifact_id"] for item in budget["candidates"]}
    assert budget["within_budget_after"] is False, "referenced media still count toward the total"
    # A reference added after the preview wins: that artifact is retained.
    store.add_reference(ProductArtifactReference("late-keep", old.artifact_id, "project", "p2", "timeline", now, None))
    applied = call({"action": "retention_apply", "artifact_ids": sorted(chosen)})
    assert applied.ok, applied.error_message
    reasons = {item["artifact_id"]: item["reason"] for item in applied.result["results"]}
    assert reasons[old.artifact_id] == "retained"
    assert store.get(old.artifact_id) is not None
    deleted = [artifact for artifact, reason in reasons.items() if reason == "deleted"]
    assert all(store.get(artifact) is None for artifact in deleted)
    again = call({"action": "retention_apply", "artifact_ids": [data.artifact_id]})
    assert again.result["results"][0]["reason"] == "not_library_media" and store.get(data.artifact_id) is not None
    assert call({"action": "retention_preview"}).status == 400
    assert call({"action": "retention_preview", "older_than_days": -1}).status == 400


def test_retention_includes_old_export_bundles(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    image = store.put_bytes(b"image for export", media_type="image/png", producer="test")
    store.add_reference(ProductArtifactReference("keep-image", image.artifact_id, "project", "p1", "timeline",
                                                 time.time_ns(), None))
    call = _registry(store)
    bundle = call({"action": "export_bundle", "artifact_ids": [image.artifact_id]}).result["artifact"]
    plan = call({"action": "retention_preview", "max_total_gb": 0}).result
    assert [item["artifact_id"] for item in plan["candidates"]] == [bundle["artifact_id"]]
    applied = call({"action": "retention_apply", "artifact_ids": [bundle["artifact_id"]]}).result
    assert applied["deleted_count"] == 1 and store.get(bundle["artifact_id"]) is None
    assert store.get(image.artifact_id) is not None


def test_retention_rejects_invalid_batch_before_effects_and_counts_past_limit(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    first = store.put_bytes(b"first", media_type="image/png", producer="test", created_at_ns=1)
    store.put_bytes(b"second", media_type="image/png", producer="test", created_at_ns=2)
    kept = store.put_bytes(b"kept", media_type="image/png", producer="test", created_at_ns=3)
    store.add_reference(ProductArtifactReference("keep", kept.artifact_id, "project", "p", "timeline", 4, None))
    call = _registry(store)
    rejected = call({"action": "retention_apply", "artifact_ids": [first.artifact_id, "invalid-id"]})
    assert rejected.status == 400 and store.get(first.artifact_id) is not None
    plan = call({"action": "retention_preview", "max_total_gb": 0, "limit": 1}).result
    assert plan["truncated"] and not plan["within_budget_after"]
    assert plan["kept"] == {"referenced": 1, "lineage_parent": 0}
    assert plan["media_count"] == 3 and len(plan["candidates"]) == 1
    assert plan["total_after_bytes"] == plan["media_total_bytes"] - first.size_bytes


def test_export_clamps_zip_dates_and_keeps_original_content(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    old = store.put_bytes(b"old", media_type="text/plain", producer="test", created_at_ns=1)
    future = store.put_bytes(b"future", media_type="text/plain", producer="test", created_at_ns=9_000_000_000_000_000_000)
    result = export_media_bundle(store, [old.artifact_id, future.artifact_id])
    with zipfile.ZipFile(io.BytesIO(b"".join(store.iter_range(result["artifact"]["artifact_id"])))) as archive:
        assert [entry.date_time[0] for entry in archive.infolist()[:2]] == [1980, 2107]
        assert [archive.read(entry) for entry in archive.infolist()[:2]] == [b"old", b"future"]


def test_cancellation_interrupts_archive_crc_validation_and_removes_temporary_file(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    member = store.put_bytes(b"x" * (3 * 1024 * 1024), media_type="text/plain", producer="test")
    reads = []
    original = zipfile.ZipExtFile.read

    def read(stream, size=-1):
        reads.append(size)
        return original(stream, size)

    monkeypatch.setattr(zipfile.ZipExtFile, "read", read)
    with pytest.raises(ProductArtifactCancellationError):
        export_media_bundle(store, [member.artifact_id], cancel_check=lambda: bool(reads))
    assert reads == [1024 * 1024], "CRC validation must stop before reading the rest of the member"
    assert not list(store.temporary_root.glob(".export-*"))
    assert len(store.enumerate_manifests()) == 1
