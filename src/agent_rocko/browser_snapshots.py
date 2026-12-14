"""Saved, owner-scoped browser observations; never restore a live page or refs."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from urllib.parse import urlsplit, urlunsplit

from .product_artifacts import ProductArtifactReference

MAX_SNAPSHOT_BYTES = 256 * 1024


def _owner(principal: str) -> str:
    return hashlib.sha256(principal.encode("utf-8")).hexdigest()


def _url(value):
    try:
        parts = urlsplit(str(value or ""))
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"} or parts.username or parts.password:
        return ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


class BrowserSnapshotStore:
    def __init__(self, artifacts):
        self.artifacts = artifacts

    def save(self, principal: str, snapshot: Mapping, label: str):
        if not isinstance(label, str) or len(label) > 96:
            raise ValueError("Snapshot label must be at most 96 characters")
        nodes = []
        for raw in snapshot["nodes"]:
            # A historical copy cannot acquire a current-page interaction ref.
            # Input values and URL queries are not required for layout/history.
            node = {key: raw[key] for key in ("role", "name", "kind", "checked", "disabled", "level") if key in raw}
            if "href" in raw:
                node["href"] = _url(raw["href"])
            nodes.append(node)
        value = {"schema_version": 1, "owner": _owner(principal), "label": label.strip(),
                 "url": _url(snapshot["url"]), "title": snapshot["title"], "nodes": nodes,
                 "viewport": snapshot["viewport"], "truncated": snapshot["truncated"],
                 "historical": True, "interactive": False, "untrusted_page_content": True}
        content = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(content) > MAX_SNAPSHOT_BYTES:
            raise ValueError("Snapshot exceeds the saved observation size limit")
        manifest = self.artifacts.put_bytes(content, media_type="application/json", producer="browser.snapshot",
            provenance={"capability_id": "browser.control"}, metadata={"owner": value["owner"], "label": value["label"]})
        self.artifacts.ensure_reference(ProductArtifactReference(
            reference_id="browser-snapshot:" + manifest.artifact_id[7:], artifact_id=manifest.artifact_id,
            owner_kind="system", owner_id="browser-snapshots:" + value["owner"], purpose="saved-snapshot",
            created_at_ns=manifest.created_at_ns, retain_until_ns=None))
        return {"schema_version": 1, "artifact": manifest.as_dict(), "filename": "browser-snapshot.json",
                "snapshot": value, "content_exposed_as_path": False, "refs_invalidated": True}

    def load(self, principal: str, artifact_id: str):
        unavailable = ("No saved browser snapshot is available for this ID and owner. "
            "Saved harness tool results use history.read refresh_execution, search_execution "
            "and recall_execution, not snapshot.load.")
        try:
            manifest = self.artifacts.require(artifact_id)
        except KeyError as error:
            raise ValueError(unavailable) from error
        if manifest.producer != "browser.snapshot" or manifest.metadata.get("owner") != _owner(principal):
            raise ValueError(unavailable)
        if manifest.size_bytes > MAX_SNAPSHOT_BYTES:
            raise ValueError("Saved snapshot exceeds its size limit")
        manifest = self.artifacts.verify(artifact_id)
        value = json.loads(b"".join(self.artifacts.iter_verified_range(manifest)))
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or value.get("owner") != _owner(principal) or value.get("interactive") is not False):
            raise ValueError("Saved snapshot schema is unsupported")
        return {"schema_version": 1, "artifact_id": artifact_id, "snapshot": value, "live_page_changed": False}

    def list(self, principal: str, after_artifact_id=None):
        page = self.artifacts.enumerate_manifest_page(after_artifact_id=after_artifact_id, limit=100)
        return {"schema_version": 1, "snapshots": [{"artifact_id": item.artifact_id, "label": item.metadata.get("label") or "Saved page",
                               "created_at_ns": item.created_at_ns}
                              for item in page.manifests if item.producer == "browser.snapshot"
                              and item.metadata.get("owner") == _owner(principal)],
                "next_cursor": page.manifests[-1].artifact_id if len(page.manifests) == 100 else None}
