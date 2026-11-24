"""Verify a native component's complete source set against its accepted receipt.

Paths are relative to the supplied source root; build-machine paths in receipts
are descriptive only. This check does not imply native-host self-build support.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re


class SourceCoherenceError(ValueError):
    pass


def verify_native_source(source_root: Path, receipt: dict) -> dict:
    rows = receipt.get("source_files")
    if receipt.get("schema_version") != 1 or receipt.get("tests_passed") is not True:
        raise SourceCoherenceError("Native source receipt is not qualified")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise SourceCoherenceError("Native source receipt inventory is invalid")
    expected = {}
    for row in rows:
        relative = row.get("path") if isinstance(row, dict) else None
        digest = row.get("sha256") if isinstance(row, dict) else None
        if (not isinstance(relative, str) or not relative
                or PurePosixPath(relative).is_absolute()
                or any(part in {".", "..", ""} for part in relative.split("/"))
                or "\\" in relative or ":" in relative
                or relative in expected
                or not isinstance(digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
            raise SourceCoherenceError("Native source receipt contains an invalid entry")
        expected[relative] = digest
    root = source_root / "native/windows_host"
    if not root.is_dir() or root.is_symlink() or root.parent.is_symlink():
        raise SourceCoherenceError("Native source directory is missing or unsafe")
    actual = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise SourceCoherenceError("Native source contains a symlink")
        # Interpreter output is not source and is never shipped in a bundle.
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if path.is_file():
            with path.open("rb") as stream:
                actual[path.relative_to(root).as_posix()] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
            if len(actual) > 10000:
                raise SourceCoherenceError("Native source inventory exceeds its bound")
    missing = sorted(expected.keys() - actual.keys())
    added = sorted(actual.keys() - expected.keys())
    changed = sorted(key for key in expected.keys() & actual.keys()
                     if expected[key] != actual[key])
    if missing or added or changed:
        raise SourceCoherenceError(
            f"Native source differs from accepted receipt: missing={missing}, "
            f"added={added}, changed={changed}"
        )
    return {"native_source_files": len(actual), "source_coherent": True,
            "native_host_self_build_supported": False}


def verify_release_source(source_root: Path, artifact_manifest: Path) -> dict:
    receipt_path = source_root / "config/product/native-host-build-receipt.json"
    raw = receipt_path.read_bytes()
    envelope = json.loads(artifact_manifest.read_text(encoding="utf-8-sig"))
    if hashlib.sha256(raw).hexdigest() != envelope.get("native_host_build_receipt_sha256"):
        raise SourceCoherenceError("Native receipt does not match the release envelope")
    receipt = json.loads(raw)
    host = [row for row in receipt.get("files", [])
            if row.get("path") == "Release/AgentRockoRuntime.exe"]
    if len(host) != 1 or host[0].get("sha256") != envelope.get("windows_runtime_host_sha256"):
        raise SourceCoherenceError("Native binary identity does not match the release envelope")
    return {**verify_native_source(source_root, receipt),
            "native_receipt_sha256": hashlib.sha256(raw).hexdigest(),
            "native_binary_sha256": host[0]["sha256"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--artifact-manifest", type=Path, required=True)
    arguments = parser.parse_args()
    print(json.dumps(verify_release_source(arguments.source_root, arguments.artifact_manifest)))
