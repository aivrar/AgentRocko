"""Write an exact managed-content component pack from pinned Hugging Face files.

Usage::

    python packaging/linux/prepare_hf_component_pack.py SPEC.json [--date YYYY-MM-DD]

SPEC fields: ``entry_id``, ``version``, ``ref``, ``gpu_execution_required`` and
``sources`` -- a list of ``{repo, revision, dest, files, license_id, spdx,
license_file}``. ``files`` are repository paths; ``license_file`` (usually the
model card) is recorded with role ``license`` and its digest becomes the
licence notice digest.

Large (LFS) files take their SHA-256 and size from Hub metadata at the pinned
revision; small files are downloaded and hashed. No weights are downloaded:
acquisition re-verifies every byte at install time. Outputs, relative to the
repository root:

* ``config/product/component-packs/<entry_id>.json``
* ``config/product/component-pack-assets/<entry_id>.cdx.json``
* ``docs/qualification/<date>-<entry_id>-content.json``

This helper uses only Python's standard library.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
_HUB = "https://huggingface.co"
_MAX_SMALL_FILE = 64 * 1024 * 1024


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "agent-rocko-pack-prep"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def _tree(repo: str, revision: str, folder: str) -> dict[str, dict]:
    quoted = urllib.parse.quote(folder) if folder else ""
    url = f"{_HUB}/api/models/{repo}/tree/{revision}/{quoted}".rstrip("/")
    rows = json.loads(_get(url))
    return {row["path"]: row for row in rows if row.get("type") == "file"}


def _file_record(repo: str, revision: str, path: str, trees: dict[str, dict]) -> tuple[str, int]:
    folder = str(PurePosixPath(path).parent)
    folder = "" if folder == "." else folder
    if folder not in trees:
        trees[folder] = _tree(repo, revision, folder)
    row = trees[folder].get(path)
    if row is None:
        raise SystemExit(f"{repo}@{revision} has no file {path}")
    lfs = row.get("lfs")
    if lfs:
        return lfs["oid"], int(lfs["size"])
    if int(row["size"]) > _MAX_SMALL_FILE:
        raise SystemExit(f"{path} is large but has no LFS digest")
    data = _get(f"{_HUB}/{repo}/resolve/{revision}/{urllib.parse.quote(path)}")
    # The published Git blob SHA-1 proves the downloaded bytes are the pinned ones.
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    if row.get("oid") and row["oid"] != blob:
        raise SystemExit(f"{path} does not match its published Git blob")
    return hashlib.sha256(data).hexdigest(), len(data)


def build(spec: dict, date: str) -> dict[str, Path]:
    entry_id, version = spec["entry_id"], spec["version"]
    files, licenses, sources = [], [], []
    for source in spec["sources"]:
        repo, revision, dest = source["repo"], source["revision"], source["dest"]
        if len(revision) != 40:
            raise SystemExit(f"{repo} must be pinned to a full commit")
        trees: dict[str, dict] = {}
        wanted = list(dict.fromkeys([source["license_file"], *source["files"]]))
        total = 0
        notice = None
        for path in wanted:
            sha256, size = _file_record(repo, revision, path, trees)
            total += size
            role = "license" if path == source["license_file"] else "content"
            if role == "content" and PurePosixPath(path).suffix in {
                    ".safetensors", ".pt", ".pth", ".bin", ".bark", ".gguf", ".ckpt", ".npy"}:
                role = "model"
            if role == "license":
                notice = sha256
            files.append({
                "relative_path": f"{dest}/{path}",
                "sha256": sha256,
                "size_bytes": size,
                "media_type": "application/octet-stream",
                "role": role,
                "license_id": source["license_id"],
                "source_uri": f"{_HUB}/{repo}/resolve/{revision}/{path}",
                "executable": False,
            })
        licenses.append({"id": source["license_id"], "spdx_expression": source["spdx"],
                         "acceptance_required": True, "notice_sha256": notice})
        sources.append({"repo": repo, "revision": revision, "revision_pinned_by": "catalog",
                        "dest": dest, "gated": bool(source.get("gated", False)),
                        "license": source["spdx"].lower(), "file_count": len(wanted), "bytes": total})

    spdx_by_license = {item["id"]: item["spdx_expression"] for item in licenses}
    bom = {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "metadata": {"component": {"type": "machine-learning-model", "name": entry_id,
                                   "version": version, "bom-ref": f"{entry_id}@{version}"}},
        "components": [{
            "type": "file", "name": item["relative_path"], "bom-ref": item["relative_path"],
            "hashes": [{"alg": "SHA-256", "content": item["sha256"]}],
            "licenses": [{"expression": spdx_by_license[item["license_id"]]}],
            "externalReferences": [{"type": "distribution", "url": item["source_uri"]}],
        } for item in files],
    }
    bom_bytes = (json.dumps(bom, indent=2) + "\n").encode("utf-8")
    bom_sha = hashlib.sha256(bom_bytes).hexdigest()

    evidence = {
        "schema_version": 1,
        "component_id": entry_id,
        "scope": "exact_pinned_content_only",
        "sources": sources,
        "file_count": len(files),
        "content_bytes": sum(item["size_bytes"] for item in files),
        "verification": ("LFS SHA-256 from Hub metadata at the pinned commit; small files "
                         "downloaded and matched to the published Git blob SHA-1 before "
                         "SHA-256 recording"),
        "limits": [
            "No weights were downloaded for this record; acquisition re-verifies every byte.",
            "No model load, inference, GPU admission or perceptual quality is claimed.",
        ],
    }
    evidence_bytes = (json.dumps(evidence, indent=1) + "\n").encode("utf-8")

    files.append({
        "relative_path": "sbom/cyclonedx.json", "sha256": bom_sha, "size_bytes": len(bom_bytes),
        "media_type": "application/json", "role": "sbom", "license_id": licenses[0]["id"],
        "source_uri": f"ar-bundled://product/config/product/component-pack-assets/{entry_id}.cdx.json",
        "executable": False,
    })
    pack = {
        "schema_version": 1, "entry_id": entry_id, "entry_category": "component",
        "version": version, "ref": spec["ref"], "activation": "managed_content_view",
        "python": {"version": "3.14.7", "installation_mode": "direct", "virtual_environment": False},
        "files": files, "licenses": licenses,
        "sbom": {"format": "cyclonedx-json", "file": "sbom/cyclonedx.json", "sha256": bom_sha},
        "qualification_evidence_sha256": hashlib.sha256(evidence_bytes).hexdigest(),
        "gpu_execution_required": bool(spec.get("gpu_execution_required", False)),
    }
    outputs = {
        "pack": ROOT / "config/product/component-packs" / f"{entry_id}.json",
        "sbom": ROOT / "config/product/component-pack-assets" / f"{entry_id}.cdx.json",
        "evidence": ROOT / "docs/qualification" / f"{date}-{entry_id}-content.json",
    }
    outputs["pack"].write_text(json.dumps(pack, indent=1) + "\n", encoding="utf-8")
    outputs["sbom"].write_bytes(bom_bytes)
    outputs["evidence"].write_bytes(evidence_bytes)
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec", type=Path)
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    args = parser.parse_args()
    outputs = build(json.loads(args.spec.read_text(encoding="utf-8")), args.date)
    for name, path in outputs.items():
        print(f"{name}: {path.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    main()
