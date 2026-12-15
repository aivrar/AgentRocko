"""Media library export bundles and retention cleanup over AR artifacts.

Adapted from the Omni donor's output archive (``server/routers/outputs.py``:
``/api/outputs/zip`` and ``/api/outputs/prune``). Omni zips and prunes files in
its outputs folder; AR's outputs are immutable content-addressed artifacts, so:

* an export bundle is itself a new ``application/zip`` artifact (downloaded
  through the ordinary artifact content route) built from verified member
  bytes, with a provenance list inside the archive;
* retention never scans the filesystem. It considers only library media
  (image/audio/video) and export bundles, and never selects anything the store would refuse to
  delete: referenced artifacts (including curation pins) and lineage parents.
  Preview and apply are separate; apply deletes exactly the previewed IDs and
  each deletion re-checks references atomically.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactStore,
    _artifact_id,
)

MAX_EXPORT_BUNDLE_MEMBERS = 1000
DEFAULT_EXPORT_BUNDLE_BYTES = 500 * 1024 * 1024
MAX_EXPORT_BUNDLE_BYTES = 10 * 1024 ** 3
MAX_RETENTION_ITEMS = 1000
EXPORT_BUNDLE_MANIFEST_NAME = "agent-rocko-export.json"
_EXTENSIONS = {
    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3", "audio/flac": "flac", "audio/ogg": "ogg",
    "audio/mp4": "m4a", "video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov",
    "application/json": "json", "text/plain": "txt", "application/x-subrip": "srt",
}
_MEDIA_FAMILIES = ("image/", "audio/", "video/")


class ArtifactBundleTooLarge(ValueError):
    """The selected media exceed the requested bundle size limit."""


def _check(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise ProductArtifactCancellationError("archive action was cancelled")


def _identities(values: Any, maximum: int, field: str) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= maximum:
        raise ValueError(f"{field} must list 1 to {maximum} artifacts")
    if any(not isinstance(value, str) for value in values) or len(set(values)) != len(values):
        raise ValueError(f"{field} must be distinct artifact IDs")
    return tuple(_artifact_id(value) for value in values)


def _bundle_name(name: Any, now_ns: int) -> str:
    if name is None:
        return f"agent-rocko-export-{now_ns // 1_000_000_000}.zip"
    if not isinstance(name, str):
        raise ValueError("bundle name must be text")
    cleaned = "".join(ch for ch in name.strip() if ch.isascii() and ch.isprintable() and ch not in '/\\"<>:|?*')
    cleaned = cleaned[:120].strip(" .") or "agent-rocko-export"
    return cleaned if cleaned.lower().endswith(".zip") else cleaned + ".zip"


def export_media_bundle(
    store: ProductArtifactStore,
    artifact_ids: Sequence[str],
    *,
    name: str | None = None,
    max_total_bytes: int = DEFAULT_EXPORT_BUNDLE_BYTES,
    now_ns: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Write one verified ZIP of the listed artifacts as a new artifact."""
    identities = _identities(artifact_ids, MAX_EXPORT_BUNDLE_MEMBERS, "artifact_ids")
    if isinstance(max_total_bytes, bool) or not isinstance(max_total_bytes, int) or not 1 <= max_total_bytes <= MAX_EXPORT_BUNDLE_BYTES:
        raise ValueError("max_total_bytes is out of range")
    created = time.time_ns() if now_ns is None else now_ns
    bundle_name = _bundle_name(name, created)
    manifests = []
    for identity in identities:
        _check(cancel_check)
        manifests.append(store.require(identity))
    total = sum(manifest.size_bytes for manifest in manifests)
    if total > max_total_bytes:
        raise ArtifactBundleTooLarge(f"Selected media totals {total} bytes, above the {max_total_bytes}-byte bundle limit")
    members = []
    descriptor, temporary = tempfile.mkstemp(prefix=".export-", suffix=".zip", dir=store.temporary_root)
    os.close(descriptor)
    path = Path(temporary)
    try:
        with zipfile.ZipFile(path, mode="w", allowZip64=True) as archive:
            for index, manifest in enumerate(manifests, start=1):
                _check(cancel_check)
                verified = store.verify(manifest.artifact_id, cancel_check=cancel_check)
                extension = _EXTENSIONS.get(verified.media_type.lower())
                member_name = f"{index:04d}-{verified.sha256[:16]}" + (f".{extension}" if extension else "")
                timestamp = time.gmtime(verified.created_at_ns // 1_000_000_000)[:6]
                # The artifact schema permits dates outside ZIP's 1980-2107 range.
                timestamp = max((1980, 1, 1, 0, 0, 0), min(timestamp, (2107, 12, 31, 23, 59, 58)))
                info = zipfile.ZipInfo(member_name, date_time=timestamp)
                # Media is already compressed; store it. Deflate small text/data.
                info.compress_type = (zipfile.ZIP_STORED if verified.media_type.lower().startswith(_MEDIA_FAMILIES)
                                      else zipfile.ZIP_DEFLATED)
                info.file_size = verified.size_bytes
                with archive.open(info, "w") as output:
                    for chunk in store.iter_verified_range(verified, cancel_check=cancel_check):
                        output.write(chunk)
                members.append({"name": member_name, "artifact_id": verified.artifact_id, "sha256": verified.sha256,
                                "media_type": verified.media_type, "size_bytes": verified.size_bytes})
            listing = {"schema_version": 1, "exported_at_ns": created, "member_count": len(members),
                       "member_bytes": total, "members": members}
            archive.writestr(EXPORT_BUNDLE_MANIFEST_NAME, json.dumps(listing, indent=2, sort_keys=True) + "\n",
                             compress_type=zipfile.ZIP_DEFLATED)
        _check(cancel_check)
        # Reading each member to EOF validates its CRC. Unlike testzip(), bounded
        # reads let cancellation interrupt validation of a multi-gigabyte export.
        with zipfile.ZipFile(path, mode="r") as archive:
            for member in archive.infolist():
                with archive.open(member) as stream:
                    while True:
                        _check(cancel_check)
                        if not stream.read(1024 * 1024):
                            break
        members_sha256 = hashlib.sha256(json.dumps(
            [item["artifact_id"] for item in members], separators=(",", ":")).encode()).hexdigest()
        bundle = store.put_file(
            path, media_type="application/zip", producer="artifacts.export_bundle",
            provenance={"export_bundle": {"member_count": len(members), "member_bytes": total,
                                          "member_ids_sha256": members_sha256}},
            metadata={"display_name": bundle_name, "export_member_count": len(members)},
            cancel_check=cancel_check,
        )
    finally:
        path.unlink(missing_ok=True)
    return {"artifact": bundle.as_dict(), "file_name": bundle_name, "member_count": len(members),
            "member_bytes": total, "members": members}


def retention_plan(
    store: ProductArtifactStore,
    *,
    older_than_days: float | None = None,
    max_total_gb: float | None = None,
    category: str = "all",
    now_ns: int | None = None,
    limit: int = MAX_RETENTION_ITEMS,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Preview which unreferenced library media the donor prune rules would remove."""
    for value, field in ((older_than_days, "older_than_days"), (max_total_gb, "max_total_gb")):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not 0 <= value <= 36_500 * (1 if field == "older_than_days" else 100)):
            raise ValueError(f"{field} is out of range")
    if older_than_days is None and max_total_gb is None:
        raise ValueError("Provide older_than_days, max_total_gb or both")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RETENTION_ITEMS:
        raise ValueError("limit is out of range")
    current = time.time_ns() if now_ns is None else now_ns
    cutoff = None if older_than_days is None else current - int(older_than_days * 86_400 * 1_000_000_000)
    budget = None if max_total_gb is None else int(max_total_gb * 1024 ** 3)
    candidates, kept = [], {"referenced": 0, "lineage_parent": 0}
    truncated = False
    with store.retention_scan(category=category, cancel_check=cancel_check, include_names=True) as (revision, media_count, media_total, rows):
        running_total = media_total
        for index, row in enumerate(rows):
            if index % 256 == 0:
                _check(cancel_check)
            if row["referenced"] or row["lineage_parent"]:
                kept["referenced" if row["referenced"] else "lineage_parent"] += 1
                continue
            reason = None
            if cutoff is not None and row["created_at_ns"] < cutoff:
                reason = "older_than"
            elif budget is not None and running_total > budget:
                reason = "max_total"
            if reason is None:
                continue
            if len(candidates) == limit:
                truncated = True
                continue  # Count all protected items without retaining all rows.
            candidates.append({**{key: row[key] for key in ("artifact_id", "size_bytes", "created_at_ns", "media_type", "display_name")},
                               "reason": reason})
            running_total -= row["size_bytes"]
    return {"schema_version": 1, "artifact_inventory_revision": revision,
            "criteria": {"older_than_days": older_than_days, "max_total_gb": max_total_gb, **({'category': category} if category != 'all' else {})},
            "media_count": media_count, "media_total_bytes": media_total,
            "candidates": candidates, "candidate_bytes": sum(item["size_bytes"] for item in candidates),
            "total_after_bytes": running_total, "kept": kept, "truncated": truncated,
            "within_budget_after": budget is None or running_total <= budget, "mutates": False}


def storage_categories(store: ProductArtifactStore, *, cancel_check=None) -> dict:
    """One database snapshot; never recursively walk the portable app or profiles."""
    labels = {'image': 'Images', 'audio': 'Audio and Speech', 'video': 'Video', 'browser': 'Browser screenshots', 'exports': 'Export bundles'}
    categories = {key: {'id': key, 'title': title, 'count': 0, 'bytes': 0, 'protected_bytes': 0, 'reclaimable_bytes': 0} for key, title in labels.items()}
    with store.retention_scan(cancel_check=cancel_check) as (revision, count, total, rows):
        for index, row in enumerate(rows):
            if index % 256 == 0:
                _check(cancel_check)
            category = categories[row['category']]
            category['count'] += 1
            category['bytes'] += row['size_bytes']
            category['protected_bytes' if row['referenced'] or row['lineage_parent'] else 'reclaimable_bytes'] += row['size_bytes']
    return {'schema_version': 1, 'artifact_inventory_revision': revision, 'media_count': count, 'media_total_bytes': total,
            'categories': list(categories.values()), 'mutates': False, 'scan_complete': True,
            'budget_kind': 'explicit_cleanup_target', 'automatic_deletion': False}


def apply_retention(
    store: ProductArtifactStore,
    artifact_ids: Sequence[str],
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Delete exactly the previewed media; each deletion re-checks references."""
    identities = _identities(artifact_ids, MAX_RETENTION_ITEMS, "artifact_ids")
    results = []
    for identity in identities:
        _check(cancel_check)
        manifest = store.get(identity)
        if manifest is None:
            results.append({"artifact_id": identity, "deleted": False, "reason": "missing"})
            continue
        if not (manifest.media_type.lower().startswith(_MEDIA_FAMILIES) or manifest.producer == "artifacts.export_bundle"):
            results.append({"artifact_id": identity, "deleted": False, "reason": "not_library_media"})
            continue
        try:
            store.delete(identity, confirmation=f"delete:{identity}")
        except ProductArtifactConflict:
            # Referenced or retained by lineage since the preview; keep it.
            results.append({"artifact_id": identity, "deleted": False, "reason": "retained"})
            continue
        except KeyError:
            results.append({"artifact_id": identity, "deleted": False, "reason": "missing"})
            continue
        results.append({"artifact_id": identity, "deleted": True, "reason": "deleted",
                        "size_bytes": manifest.size_bytes})
    return {"schema_version": 1, "results": results,
            "deleted_count": sum(item["deleted"] for item in results),
            "freed_bytes": sum(item.get("size_bytes", 0) for item in results if item["deleted"])}


__all__ = [
    "ArtifactBundleTooLarge", "DEFAULT_EXPORT_BUNDLE_BYTES", "EXPORT_BUNDLE_MANIFEST_NAME", "MAX_EXPORT_BUNDLE_BYTES",
    "MAX_EXPORT_BUNDLE_MEMBERS", "MAX_RETENTION_ITEMS", "apply_retention", "export_media_bundle", "retention_plan",
]
