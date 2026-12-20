"""Pinned, on-demand native inference payloads in the existing pack transaction.

Only declared regular archive members are installed. No package manager, build
command, model download or service registration runs during assembly.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import time
from typing import Mapping
import zipfile

from .bounded_json import read_bounded_json
from .component_transaction import ComponentDriverError
from .isolated_python_runtime import (
    MAX_MANIFEST_BYTES,
    _digest_file,
    _relative,
    tree_manifest,
    read_assembly_proof as read_assembly_proof,
    _publish_assembly_proof as _publish_assembly_proof,
)

ACTIVATION = "native_inference_runtime"
ENGINES = frozenset({"tqllm", "magnitude", "maya"})


def validate_spec(value, *, files, python):
    fields = {
        "engine",
        "archives",
        "copies",
        "probe",
        "max_expanded_bytes",
        "max_expanded_files",
        "timeout_seconds",
    }
    if (
        not isinstance(value, dict)
        or set(value) != fields
        or value["engine"] not in ENGINES
    ):
        raise ComponentDriverError("native inference runtime specification differs")
    if python != {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment": False,
    }:
        raise ComponentDriverError(
            "native inference launcher requires the AR interpreter"
        )
    locked = {row["relative_path"]: row for row in files}
    destinations: dict[str, int] = {}
    for field, maximum in (
        ("max_expanded_bytes", 8 * 1024**3),
        ("max_expanded_files", 4096),
        ("timeout_seconds", 3600),
    ):
        number = value[field]
        if type(number) is not int or not 1 <= number <= maximum:
            raise ComponentDriverError("native inference runtime bounds differ")
    archives, copies = value["archives"], value["copies"]
    if not isinstance(archives, list) or not 1 <= len(archives) <= 32:
        raise ComponentDriverError("native inference archives must be bounded")
    if not isinstance(copies, list) or len(copies) > 32:
        raise ComponentDriverError("native inference copies must be bounded")
    total = 0
    for archive in archives:
        if (
            not isinstance(archive, dict)
            or set(archive) != {"file", "format", "members"}
            or _relative(archive["file"]) not in locked
            or archive["format"] not in {"tar.gz", "zip"}
            or not isinstance(archive["members"], list)
            or not archive["members"]
        ):
            raise ComponentDriverError("native inference archive declaration differs")
        sources = set()
        for member in archive["members"]:
            if not isinstance(member, dict) or set(member) != {
                "source",
                "path",
                "sha256",
                "bytes",
                "mode",
            }:
                raise ComponentDriverError("native inference archive member differs")
            source, path = _relative(member["source"]), _relative(member["path"])
            if (
                source in sources
                or path in destinations
                or path == "runtime-manifest.json"
            ):
                raise ComponentDriverError("native inference member repeats a path")
            sources.add(source)
            destinations[path] = member["mode"]
            digest, size = member["sha256"], member["bytes"]
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)
                or type(size) is not int
                or size <= 0
                or member["mode"] not in {0o400, 0o500}
            ):
                raise ComponentDriverError("native inference member identity differs")
            total += size
    for copy in copies:
        if (
            not isinstance(copy, dict)
            or set(copy) != {"file", "path", "mode"}
            or _relative(copy["file"]) not in locked
            or copy["mode"] not in {0o400, 0o500}
        ):
            raise ComponentDriverError("native inference copy declaration differs")
        path = _relative(copy["path"])
        if path in destinations or path == "runtime-manifest.json":
            raise ComponentDriverError("native inference copy repeats a path")
        destinations[path] = copy["mode"]
        total += locked[copy["file"]]["size_bytes"]
    entries = set(destinations) | {"runtime-manifest.json"}
    for path in destinations:
        entries.update(
            parent.as_posix()
            for parent in Path(path).parents
            if parent.as_posix() != "."
        )
    if (
        total > value["max_expanded_bytes"]
        or len(entries) > value["max_expanded_files"]
    ):
        raise ComponentDriverError("native inference expanded bounds are insufficient")
    probe = value["probe"]
    if (
        not isinstance(probe, dict)
        or set(probe) != {"path", "arguments", "contains", "returncodes"}
        or destinations.get(_relative(probe["path"])) != 0o500
        or not isinstance(probe["arguments"], list)
        or len(probe["arguments"]) > 8
        or any(not isinstance(arg, str) or len(arg) > 128 for arg in probe["arguments"])
        or not isinstance(probe["contains"], str)
        or not 1 <= len(probe["contains"]) <= 128
        or not isinstance(probe["returncodes"], list)
        or not probe["returncodes"]
        or any(
            type(code) is not int or code not in {0, 1, 2}
            for code in probe["returncodes"]
        )
    ):
        raise ComponentDriverError("native inference probe differs")
    return value


def _copy_member(stream, destination, expected):
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    remaining = expected["bytes"]
    with destination.open("xb") as output:
        while True:
            chunk = stream.read(min(1024 * 1024, remaining + 1))
            if not chunk:
                break
            remaining -= len(chunk)
            if remaining < 0:
                raise ComponentDriverError(
                    "native inference member exceeds its declared size"
                )
            digest.update(chunk)
            output.write(chunk)
    if remaining or digest.hexdigest() != expected["sha256"]:
        raise ComponentDriverError(
            "native inference member failed integrity verification"
        )
    destination.chmod(expected["mode"])


def assemble(target: Path, lock: Mapping):
    from .component_packs import component_pack_lock_sha256

    spec = validate_spec(
        lock["isolated_runtime"], files=lock["files"], python=lock["python"]
    )
    root = target / "runtime"
    if root.is_symlink():
        raise ComponentDriverError("native inference runtime root is unsafe")
    if root.exists():
        # Recovery may only reuse a fully verified assembly of this exact lock.
        return verify_runtime(target, lock)[0]
    root.mkdir(mode=0o700)
    for entry in spec["archives"]:
        source = target / entry["file"]
        if entry["format"] == "zip":
            with zipfile.ZipFile(source) as archive:
                for member in entry["members"]:
                    matches = [
                        info
                        for info in archive.infolist()
                        if info.filename == member["source"]
                    ]
                    if (
                        len(matches) != 1
                        or matches[0].is_dir()
                        or (matches[0].external_attr >> 16) & 0o170000 == 0o120000
                        or matches[0].file_size != member["bytes"]
                    ):
                        raise ComponentDriverError(
                            "native inference ZIP member differs"
                        )
                    with archive.open(matches[0]) as stream:
                        _copy_member(stream, root / member["path"], member)
        else:
            wanted = {member["source"]: member for member in entry["members"]}
            seen = set()
            with tarfile.open(source, "r|gz") as archive:
                for info in archive:
                    if info.name not in wanted:
                        continue
                    expected = wanted[info.name]
                    if (
                        info.name in seen
                        or not info.isfile()
                        or info.size != expected["bytes"]
                    ):
                        raise ComponentDriverError(
                            "native inference TAR member differs"
                        )
                    seen.add(info.name)
                    with archive.extractfile(info) as stream:
                        _copy_member(stream, root / expected["path"], expected)
            if seen != set(wanted):
                raise ComponentDriverError("native inference TAR member is missing")
    by_path = {row["relative_path"]: row for row in lock["files"]}
    for entry in spec["copies"]:
        row = by_path[entry["file"]]
        with (target / entry["file"]).open("rb") as stream:
            _copy_member(
                stream,
                root / entry["path"],
                {
                    "bytes": row["size_bytes"],
                    "sha256": row["sha256"],
                    "mode": entry["mode"],
                },
            )
    probe = spec["probe"]
    environment = {
        **os.environ,
        "CUDA_VISIBLE_DEVICES": "",
        "LD_LIBRARY_PATH": str(root / "lib") + ":" + str(root / "runtime"),
    }
    result = subprocess.run(
        [str(root / probe["path"]), *probe["arguments"]],
        cwd=root,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=min(30, spec["timeout_seconds"]),
        check=False,
    )
    if (
        result.returncode not in probe["returncodes"]
        or probe["contains"].encode() not in result.stdout
    ):
        detail = result.stdout[-2048:].decode("utf-8", errors="replace")
        raise ComponentDriverError(
            f"native inference installed executable probe failed (exit {result.returncode}): {detail}"
        )
    tree, _ = tree_manifest(root, spec)
    manifest = {
        "schema_version": 1,
        "lock_sha256": component_pack_lock_sha256(lock),
        "tree": tree,
    }
    (root / "runtime-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8"
    )
    return verify_runtime(target, lock)[0]


def verify_runtime(
    target: Path,
    lock: Mapping,
    *,
    cached=None,
    expected_manifest_sha256=None,
    cancellation_requested=lambda: False,
):
    from .component_packs import component_pack_lock_sha256

    root = target / "runtime"
    path = root / "runtime-manifest.json"
    spec = lock["isolated_runtime"]
    deadline = time.monotonic() + spec["timeout_seconds"]
    digest = _digest_file(
        path,
        max_bytes=MAX_MANIFEST_BYTES,
        cancellation_requested=cancellation_requested,
        deadline=deadline,
    )
    if expected_manifest_sha256 is not None and digest != expected_manifest_sha256:
        raise ComponentDriverError(
            "native inference manifest differs from its assembly proof"
        )
    manifest = read_bounded_json(path, max_bytes=MAX_MANIFEST_BYTES)
    if (
        not isinstance(manifest, dict)
        or set(manifest) != {"schema_version", "lock_sha256", "tree"}
        or manifest["schema_version"] != 1
        or manifest["lock_sha256"] != component_pack_lock_sha256(lock)
    ):
        raise ComponentDriverError(
            "native inference manifest differs from its locked inputs"
        )
    tree, identities = tree_manifest(
        root,
        spec,
        cached=cached,
        cancellation_requested=cancellation_requested,
        deadline=deadline,
    )
    expected = {
        member["path"]: member
        for archive in spec["archives"]
        for member in archive["members"]
    }
    locked = {row["relative_path"]: row for row in lock["files"]}
    for entry in spec["copies"]:
        row = locked[entry["file"]]
        expected[entry["path"]] = {
            "bytes": row["size_bytes"],
            "sha256": row["sha256"],
            "mode": entry["mode"],
        }
    observed = {row["path"]: row for row in tree["files"]}
    if set(observed) != set(expected) or any(
        row.get("bytes") != expected[path]["bytes"]
        or row.get("sha256") != expected[path]["sha256"]
        or (os.name == "posix" and row.get("mode") != expected[path]["mode"])
        for path, row in observed.items()
    ):
        raise ComponentDriverError(
            "native inference installed members differ from the exact lock"
        )
    if tree != manifest["tree"] or digest != _digest_file(
        path,
        max_bytes=MAX_MANIFEST_BYTES,
        cancellation_requested=cancellation_requested,
        deadline=deadline,
    ):
        raise ComponentDriverError(
            "native inference runtime changed during verification"
        )
    return {
        "manifest_sha256": digest,
        "file_count": len(tree["files"]),
        "total_bytes": tree["total_bytes"],
    }, identities
