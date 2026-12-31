"""Exact optional inference Python environments, owned by component transactions.

Inputs are ordinary qualified component-pack blobs. Assembly happens at the
final component path, before its transaction publishes installed state. No venv
or package is added to the application's interpreter.
"""
from __future__ import annotations

import contextvars
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import replace
import uuid
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import threading
import stat
import sys
import tarfile
import time
from typing import Any, Mapping

from .bounded_json import loads_bounded_json, read_bounded_json
from .group_launch import base_interpreter
from .component_transaction import ComponentDriverError

ACTIVATION = "isolated_python_runtime"
MAX_TREE_FILES = 131072
MAX_TREE_BYTES = 48 * 1024**3
MAX_MANIFEST_BYTES = 32 * 1024**2
_MODULES = {
    "sglang": "sglang",
    "vllm": "vllm.entrypoints.cli.main",
    "exllamav3": "exllamav3",
    "strata": "numpy",
    "comfyui": "comfy",
    "audio-separator": "audio_separator",
}
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!+_-]{0,95}\Z")
_RUNTIME_IDENTITIES_LOCK = threading.Lock()
_RUNTIME_IDENTITIES_CACHE: dict[tuple[str, str], dict[str, tuple[tuple, str]]] = {}
_RUNTIME_STAT_CACHE_PERSISTED: dict[tuple[str, str], tuple[str, int]] = {}
_MAX_RUNTIME_CACHE_ENTRIES = 16
_STAT_CACHE_MATURITY_NS = 2_000_000_000
_MAX_RUNTIME_STAT_CACHE_BYTES = 64 * 1024 * 1024
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")


def _hash_workers() -> int:
    return min(8, max(2, (os.cpu_count() or 4) // 2))


def _use_stat_identity_cache() -> bool:
    # Windows ctime is creation time, not a mutation counter.
    return os.name == "posix"


def _runtime_stat_cache_path(target: Path, entry_id: Any) -> Path | None:
    if (
        not isinstance(entry_id, str)
        or not entry_id
        or "/" in entry_id
        or "\\" in entry_id
        or entry_id in {".", ".."}
    ):
        return None
    resolved = target.resolve(strict=False)
    if resolved.parent.name != "components" or resolved.name != entry_id:
        return None
    return resolved.parent.parent / ".isolated-runtime-receipts" / (entry_id + ".stat-cache.json")


def delete_runtime_stat_cache(install_root: Path, entry_id: str) -> None:
    """Remove any persisted POSIX stat-identity proof sidecar for an isolated runtime."""
    try:
        target_runtime = str((Path(install_root) / "components" / entry_id / "runtime").resolve(strict=False))
        with _RUNTIME_IDENTITIES_LOCK:
            for key in [k for k in _RUNTIME_STAT_CACHE_PERSISTED if k[0] == target_runtime]:
                _RUNTIME_STAT_CACHE_PERSISTED.pop(key, None)
        directory = Path(install_root) / ".isolated-runtime-receipts"
        if directory.is_symlink() or not directory.is_dir():
            return
        (directory / (entry_id + ".stat-cache.json")).unlink(missing_ok=True)
    except OSError:
        pass


def _delete_runtime_stat_cache_for_target(target: Path, lock: Mapping) -> None:
    try:
        target_runtime = str((target / "runtime").resolve(strict=False))
        with _RUNTIME_IDENTITIES_LOCK:
            for key in [k for k in _RUNTIME_STAT_CACHE_PERSISTED if k[0] == target_runtime]:
                _RUNTIME_STAT_CACHE_PERSISTED.pop(key, None)
    except OSError:
        pass
    cache_path = _runtime_stat_cache_path(target, lock.get("entry_id"))
    if cache_path is None:
        return
    try:
        directory = cache_path.parent
        if directory.is_symlink() or not directory.is_dir():
            return
        cache_path.unlink(missing_ok=True)
    except OSError:
        pass


def _load_runtime_stat_cache(
    target: Path,
    lock: Mapping,
    *,
    lock_sha256: str,
    manifest_sha256: str,
    root: Path,
    expected_manifest_sha256: str | None,
) -> tuple[dict[str, tuple[tuple, str]], dict[str, list[Any]]] | None:
    if not _use_stat_identity_cache():
        return None
    cache_path = _runtime_stat_cache_path(target, lock.get("entry_id"))
    if cache_path is None:
        return None
    receipts_dir = cache_path.parent
    try:
        if (
            receipts_dir.is_symlink()
            or not receipts_dir.is_dir()
            or cache_path.is_symlink()
            or root.is_symlink()
            or not root.is_dir()
        ):
            return None
        if expected_manifest_sha256 is None:
            try:
                proof = read_assembly_proof(receipts_dir.parent, lock)
            except (ComponentDriverError, OSError, TypeError, ValueError):
                return None
            if proof["manifest_sha256"] != manifest_sha256:
                return None
        root_stat = root.lstat()
        cache_stat = cache_path.lstat()
        if not stat.S_ISREG(cache_stat.st_mode) or cache_stat.st_dev != root_stat.st_dev:
            return None
        data = read_bounded_json(cache_path, max_bytes=_MAX_RUNTIME_STAT_CACHE_BYTES)
    except (OSError, TypeError, ValueError):
        return None
    if (
        not isinstance(data, dict)
        or set(data) != {"schema_version", "lock_sha256", "manifest_sha256", "root_ino", "files"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or data["lock_sha256"] != lock_sha256
        or data["manifest_sha256"] != manifest_sha256
        or type(data["root_ino"]) is not int
        or data["root_ino"] != root_stat.st_ino
        or not isinstance(data["files"], dict)
    ):
        return None
    hydrated: dict[str, tuple[tuple, str]] = {}
    normalized_files: dict[str, list[Any]] = {}
    current_dev = root_stat.st_dev
    for rel, row in data["files"].items():
        if (
            not isinstance(rel, str)
            or not rel
            or not isinstance(row, list)
            or len(row) != 6
            or any(type(item) is not int for item in row[:5])
            or row[1] < 0
            or not isinstance(row[5], str)
            or _HEX64.fullmatch(row[5]) is None
        ):
            return None
        key = (current_dev, row[0], row[1], row[2], row[3], row[4])
        hydrated[rel] = (key, row[5])
        normalized_files[rel] = list(row)
    return hydrated, normalized_files


def _save_runtime_stat_cache(
    target: Path,
    lock: Mapping,
    *,
    lock_sha256: str,
    manifest_sha256: str,
    identities: Mapping[str, tuple[tuple, str]],
    hash_started_ns: int,
    previous_files: Mapping[str, Any] | None = None,
) -> tuple[bool, int]:
    if not _use_stat_identity_cache():
        return False, 0
    cache_path = _runtime_stat_cache_path(target, lock.get("entry_id"))
    if cache_path is None:
        return False, 0
    root = target / "runtime"
    receipts_dir = cache_path.parent
    try:
        if root.is_symlink() or not root.is_dir() or receipts_dir.is_symlink():
            return False, 0
        receipts_dir.mkdir(exist_ok=True, mode=0o700)
        if receipts_dir.is_symlink() or not receipts_dir.is_dir():
            return False, 0
        root_stat = root.lstat()
        receipts_stat = receipts_dir.lstat()
        if receipts_stat.st_dev != root_stat.st_dev:
            return False, 0
        cutoff_ns = hash_started_ns - _STAT_CACHE_MATURITY_NS
        files_map: dict[str, list[Any]] = {}
        for rel, (key, digest) in sorted(identities.items()):
            if (
                key[0] == root_stat.st_dev
                and max(key[3], key[4]) < cutoff_ns
            ):
                files_map[rel] = [
                    int(key[1]),
                    int(key[2]),
                    int(key[3]),
                    int(key[4]),
                    int(key[5]),
                    digest,
                ]
        if not files_map:
            cache_path.unlink(missing_ok=True)
            return False, 0
        if previous_files is not None and previous_files == files_map and cache_path.is_file():
            return True, len(files_map)
        payload = (
            json.dumps(
                {
                    "schema_version": 1,
                    "lock_sha256": lock_sha256,
                    "manifest_sha256": manifest_sha256,
                    "root_ino": int(root_stat.st_ino),
                    "files": files_map,
                },
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        if len(payload) > _MAX_RUNTIME_STAT_CACHE_BYTES:
            return False, 0
        from .component_transaction import _fsync_directory
        descriptor, name = tempfile.mkstemp(prefix=".stat-cache-", dir=receipts_dir)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, cache_path)
            _fsync_directory(receipts_dir)
            return True, len(files_map)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError:
        return False, 0


def _relative(value: Any) -> str:
    if (not isinstance(value, str) or not value or len(value) > 512
            or "\\" in value or "\x00" in value):
        raise ComponentDriverError("isolated runtime path is invalid")
    path = PurePosixPath(value)
    if (path.is_absolute() or path.as_posix() != value
            or any(part in {".", ".."} for part in path.parts)):
        raise ComponentDriverError("isolated runtime path must be relative and canonical")
    return value


def validate_spec(value: Any, *, files: list[dict], python: Mapping) -> dict:
    fields = {"engine", "interpreter_archive", "interpreter_path", "installer_path",
              "requirements_path", "wheel_directory", "support_archive", "packages",
              "max_expanded_files", "max_expanded_bytes", "timeout_seconds"}
    if not isinstance(value, dict) or set(value) - {"installer_archive", "post_install"} != fields:
        raise ComponentDriverError("isolated runtime specification fields differ")
    if value["engine"] not in _MODULES:
        raise ComponentDriverError("isolated runtime engine is unsupported")
    if "post_install" in value and (value["post_install"] != "hyperqwen-vllm-patches-v1"
            or value["engine"] != "vllm" or value["support_archive"] is None):
        raise ComponentDriverError("isolated runtime source recipe is unsupported")
    if (set(python) != {"version", "installation_mode", "virtual_environment"}
            or not re.fullmatch(r"3\.(?:12|13|14)\.\d{1,2}", str(python["version"]))
            or python["installation_mode"] != "isolated"
            or python["virtual_environment"] is not False):
        raise ComponentDriverError("isolated runtime needs an exact owned CPython")
    by_path = {item["relative_path"]: item for item in files}
    for field in ("interpreter_archive", "requirements_path"):
        path = _relative(value[field])
        if path not in by_path or not path.startswith("inputs/"):
            raise ComponentDriverError(f"isolated runtime {field} is not a locked input")
    installer = _relative(value["installer_path"])
    if value.get("installer_archive") is None:
        if installer not in by_path or not installer.startswith("inputs/") or not by_path[installer]["executable"]:
            raise ComponentDriverError("isolated runtime installer must be a locked executable")
    elif (_relative(value["installer_archive"]) not in by_path
            or not value["installer_archive"].startswith("inputs/")
            or not installer.startswith("installer/")):
        raise ComponentDriverError("isolated runtime installer archive/path is invalid")
    if value["support_archive"] is not None:
        if _relative(value["support_archive"]) not in by_path:
            raise ComponentDriverError("isolated runtime support archive is not locked")
    interpreter = _relative(value["interpreter_path"])
    if interpreter != "python/bin/python" + ".".join(python["version"].split(".")[:2]):
        raise ComponentDriverError("isolated runtime interpreter path differs from its ABI")
    directory = _relative(value["wheel_directory"])
    if not directory.startswith("inputs/") or not any(
        path.startswith(directory + "/") and path.endswith(".whl") for path in by_path
    ):
        raise ComponentDriverError("isolated runtime needs locked offline wheels")
    packages = value["packages"]
    if (not isinstance(packages, dict) or not 1 <= len(packages) <= 512
            or any(not isinstance(k, str) or _NAME.fullmatch(k) is None
                   or not isinstance(v, str) or _VERSION.fullmatch(v) is None
                   for k, v in packages.items())
            or ({"strata": "numpy", "comfyui": "torch"}.get(value["engine"], value["engine"])) not in packages):
        raise ComponentDriverError("isolated runtime package closure is invalid")
    for field, maximum in (("max_expanded_files", MAX_TREE_FILES),
                           ("max_expanded_bytes", MAX_TREE_BYTES),
                           ("timeout_seconds", 3600)):
        number = value[field]
        if type(number) is not int or not 1 <= number <= maximum:
            raise ComponentDriverError(f"isolated runtime {field} is outside its bound")
    return json.loads(json.dumps(value))


def _stat_identity(metadata):
    # Windows lstat exposes creation time here while fstat may expose change
    # time. File ID, size, write time and mode remain comparable on both APIs.
    return (metadata.st_dev, metadata.st_ino, metadata.st_size,
            metadata.st_mtime_ns, metadata.st_ctime_ns if os.name != "nt" else 0, metadata.st_mode)


def _check_verification(cancellation_requested, deadline):
    if cancellation_requested() or time.monotonic() >= deadline:
        raise ComponentDriverError("isolated runtime verification cancelled or timed out")


def _file_chunks(path, *, max_bytes, cancellation_requested, deadline):
    """Refuse special/oversize files before opening and bound a growing file."""
    from .verification_read_cache import READ_CACHE_CHUNK_BYTES, release_consumed_read_cache, retire_verified_file_cache, expire_retained_file_cache
    _check_verification(cancellation_requested, deadline)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_size > max_bytes:
        raise ComponentDriverError("isolated runtime file is not regular or exceeds its reviewed bound")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if _stat_identity(os.fstat(stream.fileno())) != _stat_identity(before):
            raise ComponentDriverError("isolated runtime file changed before verification")
        retire_cache = retire_verified_file_cache(before.st_size)
        remaining = before.st_size
        retired = 0
        while True:
            _check_verification(cancellation_requested, deadline)
            chunk = stream.read(min(1024 * 1024, remaining + 1))
            if not chunk:
                break
            remaining -= len(chunk)
            if remaining < 0:
                raise ComponentDriverError("isolated runtime file grew during verification")
            yield chunk
            consumed = before.st_size - remaining
            if not retire_cache:
                retire_cache = expire_retained_file_cache(before.st_size)
            if retire_cache and consumed - retired >= READ_CACHE_CHUNK_BYTES:
                release_consumed_read_cache(stream.fileno(), retired, consumed - retired)
                retired = consumed
        consumed = before.st_size - remaining
        if retire_cache and consumed > retired:
            release_consumed_read_cache(stream.fileno(), retired, consumed - retired)
        if (remaining or _stat_identity(os.fstat(stream.fileno())) != _stat_identity(before)
                or _stat_identity(path.lstat()) != _stat_identity(before)):
            raise ComponentDriverError("isolated runtime file changed during verification")


def _digest_file(path: Path, *, max_bytes=MAX_TREE_BYTES,
                 cancellation_requested=lambda: False, deadline=None) -> str:
    deadline = time.monotonic() + 3600 if deadline is None else deadline
    digest = hashlib.sha256()
    for chunk in _file_chunks(path, max_bytes=max_bytes,
                              cancellation_requested=cancellation_requested, deadline=deadline):
        digest.update(chunk)
    return digest.hexdigest()


def tree_manifest(
    root: Path,
    spec: Mapping,
    *,
    cached: Mapping | None = None,
    cancellation_requested=lambda: False,
    deadline=None,
    expected_files: Mapping[str, tuple[int, str, int]] | None = None,
    verified_progress: dict[str, tuple[tuple, str]] | None = None,
    mismatch_detected: threading.Event | None = None,
) -> tuple[dict, dict]:
    """Hash changed regular files; recheck all paths, modes and stat identities.

    Cache entries are process-local, tied to an exact installed root, and never
    trusted across restart/move. A changed ctime also invalidates a same-size edit.
    """
    if root.is_symlink() or not root.is_dir():
        raise ComponentDriverError("isolated runtime directory is unavailable")
    deadline = time.monotonic() + spec["timeout_seconds"] if deadline is None else deadline
    rows, identities, pending, total, entries = [], {}, [], 0, 0
    for directory, names, files in os.walk(root, followlinks=False):
        for name in sorted([*names, *files]):
            _check_verification(cancellation_requested, deadline)
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if relative == "runtime-manifest.json":
                continue
            entries += 1
            if entries > spec["max_expanded_files"]:
                raise ComponentDriverError("isolated runtime expanded tree exceeds its reviewed bounds")
            metadata = path.lstat()
            mode = metadata.st_mode
            if stat.S_ISLNK(mode):
                target = os.readlink(path)
                if os.path.isabs(target) or not path.resolve().is_relative_to(root.resolve()):
                    raise ComponentDriverError("isolated runtime link escapes its owned tree")
                rows.append({"path": relative, "link": target})
            elif stat.S_ISDIR(mode):
                continue
            elif stat.S_ISREG(mode):
                if metadata.st_size > spec["max_expanded_bytes"] - total:
                    raise ComponentDriverError("isolated runtime expanded tree exceeds its reviewed bounds")
                total += metadata.st_size
                key = (metadata.st_dev, metadata.st_ino, metadata.st_size,
                       metadata.st_mtime_ns, metadata.st_ctime_ns, stat.S_IMODE(mode))
                previous = (cached or {}).get(relative) if _use_stat_identity_cache() else None
                if previous and previous[0] == key:
                    identities[relative] = (key, previous[1])
                    rows.append({"path": relative, "bytes": metadata.st_size,
                                 "sha256": previous[1], "mode": stat.S_IMODE(mode)})
                    if verified_progress is not None:
                        if expected_files is None or expected_files.get(relative) == (
                            metadata.st_size,
                            previous[1],
                            stat.S_IMODE(mode),
                        ):
                            verified_progress[relative] = (key, previous[1])
                        elif mismatch_detected is not None:
                            mismatch_detected.set()
                else:
                    pending.append((path, relative, key, metadata.st_size, stat.S_IMODE(mode)))
            else:
                raise ComponentDriverError("isolated runtime contains a special file")
            if len(rows) + len(pending) > spec["max_expanded_files"] or total > spec["max_expanded_bytes"]:
                raise ComponentDriverError("isolated runtime expanded tree exceeds its reviewed bounds")

    if len(pending) > 1:
        # Reading files in (st_dev, st_ino) order improves ext4/HDD locality during cold hashing.
        pending.sort(key=lambda item: (item[2][0], item[2][1]))

    abort = threading.Event()
    progress_lock = threading.Lock()

    def _effective_cancel() -> bool:
        return abort.is_set() or bool(cancellation_requested())

    def _hash_one(item: tuple[Path, str, tuple, int, int]) -> tuple[str, tuple, int, int, str]:
        path, relative, key, size, fmode = item
        try:
            _check_verification(_effective_cancel, deadline)
            digest = _digest_file(path, max_bytes=size, cancellation_requested=_effective_cancel, deadline=deadline)
            after = path.lstat()
            if key != (after.st_dev, after.st_ino, after.st_size,
                       after.st_mtime_ns, after.st_ctime_ns, stat.S_IMODE(after.st_mode)):
                raise ComponentDriverError("isolated runtime changed while verifying")
            if verified_progress is not None:
                if expected_files is None or expected_files.get(relative) == (size, digest, fmode):
                    with progress_lock:
                        verified_progress[relative] = (key, digest)
                elif mismatch_detected is not None:
                    mismatch_detected.set()
            return relative, key, size, fmode, digest
        except BaseException:
            abort.set()
            raise

    if len(pending) >= 4:
        # hashlib.sha256 releases the GIL; inode-ordered bounded parallel reads cut
        # multi-GB cold verification 4x-6x and cancel queued work immediately on abort.
        pool = ThreadPoolExecutor(max_workers=_hash_workers(), thread_name_prefix="ar-rt-hash")
        try:
            futures = [pool.submit(contextvars.copy_context().run, _hash_one, item) for item in pending]
            hashed = [future.result() for future in futures]
        finally:
            abort.set()
            pool.shutdown(wait=True, cancel_futures=True)
    else:
        hashed = [_hash_one(item) for item in pending]
    for relative, key, size, fmode, digest in hashed:
        identities[relative] = (key, digest)
        rows.append({"path": relative, "bytes": size, "sha256": digest, "mode": fmode})
    rows.sort(key=lambda row: row["path"])
    return {"files": rows, "total_bytes": total}, identities


def verify_runtime(target: Path, lock: Mapping, *, cached: Mapping | None = None,
                   expected_manifest_sha256: str | None = None,
                   cancellation_requested=lambda: False) -> tuple[dict, dict]:
    from .component_packs import component_pack_lock_sha256
    root = target / "runtime"
    manifest_path = root / "runtime-manifest.json"
    deadline = time.monotonic() + lock["isolated_runtime"]["timeout_seconds"]
    encoded = b"".join(_file_chunks(manifest_path, max_bytes=MAX_MANIFEST_BYTES,
        cancellation_requested=cancellation_requested, deadline=deadline))
    manifest_sha256 = hashlib.sha256(encoded).hexdigest()
    if expected_manifest_sha256 is not None and manifest_sha256 != expected_manifest_sha256:
        _delete_runtime_stat_cache_for_target(target, lock)
        raise ComponentDriverError("isolated runtime manifest differs from its durable assembly proof")
    manifest = loads_bounded_json(encoded, max_bytes=MAX_MANIFEST_BYTES)
    lock_sha256 = component_pack_lock_sha256(lock)
    if (not isinstance(manifest, dict)
            or set(manifest) != {"schema_version", "lock_sha256", "python", "packages", "tree"}
            or manifest["schema_version"] != 1
            or manifest["lock_sha256"] != lock_sha256
            or manifest["python"] != lock["python"]["version"]
            or manifest["packages"] != lock["isolated_runtime"]["packages"]):
        _delete_runtime_stat_cache_for_target(target, lock)
        raise ComponentDriverError("isolated runtime manifest differs from its qualified inputs")
    stat_cache_enabled = _use_stat_identity_cache()
    use_process_cache = cached is None and stat_cache_enabled
    # Explicit cached={} and in-transaction checks (expected_manifest_sha256=None with a
    # caller cache) never read or write the cross-process sidecar. Post-install callers
    # (cached=None or resolver in-process cache hits bound to expected_manifest_sha256)
    # persist .stat-cache.json once files mature (>= 2s old).
    persist_stat_cache = stat_cache_enabled and (
        cached is None or (bool(cached) and expected_manifest_sha256 is not None)
    )
    cache_key = (
        (str(root.resolve()), lock_sha256)
        if (use_process_cache or persist_stat_cache)
        else None
    )
    effective_cached = cached
    loaded_sidecar_files: dict[str, list[Any]] | None = None
    hash_started_ns = time.time_ns()
    if use_process_cache and cache_key is not None:
        with _RUNTIME_IDENTITIES_LOCK:
            effective_cached = _RUNTIME_IDENTITIES_CACHE.get(cache_key)
        if effective_cached is None:
            loaded = _load_runtime_stat_cache(
                target,
                lock,
                lock_sha256=lock_sha256,
                manifest_sha256=manifest_sha256,
                root=root,
                expected_manifest_sha256=expected_manifest_sha256,
            )
            if loaded is not None:
                effective_cached, loaded_sidecar_files = loaded
    expected_files: dict[str, tuple[int, str, int]] | None = None
    verified_progress: dict[str, tuple[tuple, str]] | None = None
    mismatch_detected: threading.Event | None = None
    if (
        persist_stat_cache
        and isinstance(manifest.get("tree"), dict)
        and isinstance(manifest["tree"].get("files"), list)
    ):
        expected_files = {
            row["path"]: (row["bytes"], row["sha256"], row["mode"])
            for row in manifest["tree"]["files"]
            if isinstance(row, dict)
            and "path" in row
            and "bytes" in row
            and "sha256" in row
            and "mode" in row
        }
        verified_progress = {}
        mismatch_detected = threading.Event()
    try:
        observed, identities = tree_manifest(
            root,
            lock["isolated_runtime"],
            cached=effective_cached,
            cancellation_requested=cancellation_requested,
            deadline=deadline,
            expected_files=expected_files,
            verified_progress=verified_progress,
            mismatch_detected=mismatch_detected,
        )
    except BaseException:
        cancelled_or_timed_out = bool(cancellation_requested() or time.monotonic() >= deadline)
        if not cancelled_or_timed_out or (
            mismatch_detected is not None and mismatch_detected.is_set()
        ):
            if cache_key is not None:
                with _RUNTIME_IDENTITIES_LOCK:
                    _RUNTIME_IDENTITIES_CACHE.pop(cache_key, None)
                    _RUNTIME_STAT_CACHE_PERSISTED.pop(cache_key, None)
            _delete_runtime_stat_cache_for_target(target, lock)
        elif (
            persist_stat_cache
            and verified_progress
            and len(verified_progress) > len(loaded_sidecar_files or {})
        ):
            # Fail-closed resumable checkpoint: persist ONLY mature files that passed
            # full-byte SHA-256 verification against manifest["tree"] with zero observed
            # mismatches, after confirming runtime-manifest.json is still unchanged.
            try:
                if (
                    _digest_file(
                        manifest_path,
                        max_bytes=MAX_MANIFEST_BYTES,
                        cancellation_requested=lambda: False,
                        deadline=time.monotonic() + 30.0,
                    )
                    == manifest_sha256
                ):
                    _save_runtime_stat_cache(
                        target,
                        lock,
                        lock_sha256=lock_sha256,
                        manifest_sha256=manifest_sha256,
                        identities=verified_progress,
                        hash_started_ns=hash_started_ns,
                        previous_files=loaded_sidecar_files,
                    )
            except (ComponentDriverError, OSError):
                pass
        raise
    if observed != manifest["tree"]:
        if cache_key is not None:
            with _RUNTIME_IDENTITIES_LOCK:
                _RUNTIME_IDENTITIES_CACHE.pop(cache_key, None)
                _RUNTIME_STAT_CACHE_PERSISTED.pop(cache_key, None)
        _delete_runtime_stat_cache_for_target(target, lock)
        raise ComponentDriverError("isolated runtime installed files failed integrity verification")
    if _digest_file(manifest_path, max_bytes=MAX_MANIFEST_BYTES,
            cancellation_requested=cancellation_requested, deadline=deadline) != manifest_sha256:
        if cache_key is not None:
            with _RUNTIME_IDENTITIES_LOCK:
                _RUNTIME_IDENTITIES_CACHE.pop(cache_key, None)
                _RUNTIME_STAT_CACHE_PERSISTED.pop(cache_key, None)
        _delete_runtime_stat_cache_for_target(target, lock)
        raise ComponentDriverError("isolated runtime manifest changed during verification")
    if use_process_cache and cache_key is not None:
        with _RUNTIME_IDENTITIES_LOCK:
            if len(_RUNTIME_IDENTITIES_CACHE) >= _MAX_RUNTIME_CACHE_ENTRIES and cache_key not in _RUNTIME_IDENTITIES_CACHE:
                _RUNTIME_IDENTITIES_CACHE.pop(next(iter(_RUNTIME_IDENTITIES_CACHE)))
            _RUNTIME_IDENTITIES_CACHE[cache_key] = identities
    if persist_stat_cache and cache_key is not None:
        cache_path = _runtime_stat_cache_path(target, lock.get("entry_id"))
        with _RUNTIME_IDENTITIES_LOCK:
            already_persisted = (
                _RUNTIME_STAT_CACHE_PERSISTED.get(cache_key)
                == (manifest_sha256, len(identities))
            )
        if not (already_persisted and cache_path is not None and cache_path.is_file()):
            saved, saved_count = _save_runtime_stat_cache(
                target,
                lock,
                lock_sha256=lock_sha256,
                manifest_sha256=manifest_sha256,
                identities=identities,
                hash_started_ns=hash_started_ns,
                previous_files=loaded_sidecar_files,
            )
            with _RUNTIME_IDENTITIES_LOCK:
                if saved and saved_count == len(identities):
                    if (
                        len(_RUNTIME_STAT_CACHE_PERSISTED) >= _MAX_RUNTIME_CACHE_ENTRIES
                        and cache_key not in _RUNTIME_STAT_CACHE_PERSISTED
                    ):
                        _RUNTIME_STAT_CACHE_PERSISTED.pop(
                            next(iter(_RUNTIME_STAT_CACHE_PERSISTED))
                        )
                    _RUNTIME_STAT_CACHE_PERSISTED[cache_key] = (
                        manifest_sha256,
                        saved_count,
                    )
                else:
                    _RUNTIME_STAT_CACHE_PERSISTED.pop(cache_key, None)
    return {"manifest_sha256": manifest_sha256,
            "file_count": len(observed["files"]), "total_bytes": observed["total_bytes"]}, identities


def read_assembly_proof(install_root: Path, lock: Mapping) -> dict:
    from .component_packs import component_pack_lock_sha256
    directory = install_root / ".isolated-runtime-receipts"
    path = directory / (lock["entry_id"] + ".json")
    if directory.is_symlink() or path.is_symlink():
        raise ComponentDriverError("isolated runtime assembly proof is unsafe")
    value = read_bounded_json(path, max_bytes=8192)
    if (not isinstance(value, dict)
            or set(value) != {"schema_version", "component_id", "lock_sha256", "manifest_sha256", "python", "engine"}
            or value["schema_version"] != 1 or value["component_id"] != lock["entry_id"]
            or value["lock_sha256"] != component_pack_lock_sha256(lock)
            or value["python"] != lock["python"]["version"]
            or value["engine"] != lock["isolated_runtime"]["engine"]
            or not isinstance(value["manifest_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", value["manifest_sha256"]) is None):
        raise ComponentDriverError("isolated runtime assembly proof differs from the qualified generation")
    return value


def _publish_assembly_proof(install_root: Path, lock: Mapping, proof: Mapping) -> None:
    from .component_packs import component_pack_lock_sha256
    from .component_transaction import _fsync_directory
    directory = install_root / ".isolated-runtime-receipts"
    if directory.is_symlink():
        raise ComponentDriverError("isolated runtime receipt directory is unsafe")
    directory.mkdir(exist_ok=True, mode=0o700)
    value = dict(schema_version=1, component_id=lock["entry_id"],
        lock_sha256=component_pack_lock_sha256(lock), manifest_sha256=proof["manifest_sha256"],
        python=lock["python"]["version"], engine=lock["isolated_runtime"]["engine"])
    descriptor, name = tempfile.mkstemp(prefix=".proof-", dir=directory)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write((json.dumps(value, sort_keys=True) + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / (lock["entry_id"] + ".json"))
        _fsync_directory(directory)
    finally:
        temporary.unlink(missing_ok=True)


def extract_owned_archive(source: Path, destination: Path, *, max_files: int, max_bytes: int) -> None:
    """Extract locked archives without absolute paths, outside links or devices."""
    destination.mkdir(parents=True, exist_ok=True)
    count, size = 0, 0
    with tarfile.open(source, "r:*") as archive:
        for member in archive:
            count += 1
            size += member.size
            if count > max_files or size > max_bytes:
                raise ComponentDriverError("isolated runtime archive exceeds its expanded bound")
            _relative(member.name.rstrip("/"))
            if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                raise ComponentDriverError("isolated runtime archive contains a special file")
            if member.issym() or member.islnk():
                if os.path.isabs(member.linkname):
                    raise ComponentDriverError("isolated runtime archive contains an absolute link")
            archive.extract(member, destination, filter="data")


def assembly_disk_allowance(spec: Mapping) -> int:
    # One final tree plus one installer extraction/cache tree. Inputs and any
    # previous installed generation are already present and counted separately.
    return 2 * spec["max_expanded_bytes"] + MAX_MANIFEST_BYTES


class RuntimeAssemblyCancellation:
    def __init__(self, check):
        self.check = check

    def is_set(self):
        return bool(self.check())


class ResourceGovernedPythonAssembler:
    """Assembly and probes use the existing contained process/resource runner."""
    def __init__(self, runner, request_factory):
        self.runner = runner
        self.request_factory = request_factory

    def preflight(self, cancellation_requested) -> None:
        """Refuse a new install before expensive work; idle residency is allowed."""
        if cancellation_requested():
            raise ComponentDriverError("isolated runtime installation was cancelled")
        if any(binding.activity_kind == "provider_request"
               for binding in self.runner.broker.activity_bindings(active_only=True)):
            raise ComponentDriverError(
                "isolated runtime installation deferred while model requests are active; "
                "retry the reviewed install after the current model work finishes")

    @contextmanager
    def file_phase(self, receipt, *, phase, timeout_seconds, cancellation_requested):
        """Account for synchronous parent I/O; no sleep, throughput cap or child ownership."""
        from .resource_contracts import ResourceVector
        from .resource_governed_execution import GlobalResourceLeaseGuard
        base = self.request_factory(receipt, timeout_seconds)
        # Every invocation is a separate bounded read/write phase of this exact
        # transaction. It cannot revive the child's immutable execution request.
        request = replace(base, request_id=base.request_id + "/files/" + uuid.uuid4().hex,
            workload_id=base.workload_id + "/" + phase, workload_kind="verification",
            requested=ResourceVector(0, 0, 0, base.requested.io_read_bytes_per_second,
                                     base.requested.io_write_bytes_per_second, {}))
        deadline = time.monotonic() + timeout_seconds
        def cancelled():
            return cancellation_requested() or time.monotonic() >= deadline
        if cancelled():
            raise ComponentDriverError("isolated runtime file phase was cancelled or timed out")
        with GlobalResourceLeaseGuard(self.runner.broker, request) as lease:
            reason = self.runner.broker.effect_headroom(lease, interrupted=cancelled)
            if reason:
                raise ComponentDriverError("isolated runtime file phase unavailable: " + reason)
            if cancelled():
                raise ComponentDriverError("isolated runtime file phase was cancelled or timed out")
            yield cancelled
            if cancelled():
                raise ComponentDriverError("isolated runtime file phase was cancelled or timed out")

    def assert_stopped(self, transaction_id: str, component_id: str) -> None:
        workload = f"python-runtime:{transaction_id}:{component_id}"
        for lease in self.runner.broker.active_leases():
            if lease.receipt.request.workload_id == workload:
                raise ComponentDriverError("isolated runtime assembly needs resource/process recovery before mutation")
        if self.runner.containment is None:
            raise ComponentDriverError("isolated runtime assembly requires process containment")
        if any(record.operation_id == workload for record in self.runner.containment.active()):
            raise ComponentDriverError("isolated runtime assembly process cleanup is incomplete")

    def recover_stopped(self, transaction_id: str, component_id: str) -> None:
        """Under the transaction/component locks, recover only proven-dead work.

        No process is signalled, no successful installation is inferred, and an
        unbound launch or unreadable/live process group retains its reservation.
        """
        from .process_identity import observe_process_identity, process_group_execution_absent
        workload = f"python-runtime:{transaction_id}:{component_id}"
        containment = self.runner.containment
        if containment is None:
            raise ComponentDriverError("isolated runtime recovery requires process containment")
        terminal = []
        now = time.time_ns()
        for record in containment.active():
            if record.operation_id != workload:
                continue
            observation = observe_process_identity(record.pid, observed_at_ns=now)
            reused = (observation.state == "running"
                      and observation.process_start_token != record.process_start_token)
            if (not (observation.state == "absent" or reused)
                    or not ((reused and record.process_group_id == record.pid)
                            or process_group_execution_absent(record.process_group_id))):
                raise ComponentDriverError("isolated runtime assembly process cleanup is incomplete")
            terminal.append((record, "identity_reused" if reused else "exited"))
        for view in self.runner.broker.active_leases():
            request = view.receipt.request
            if request.workload_id != workload:
                continue
            if (request.operation_id != workload or request.workload_kind != "build"
                    or not self.runner.broker.recover_stopped_local_requests(view.receipt, now_ns=now)):
                raise ComponentDriverError("isolated runtime assembly needs resource/process recovery before mutation")
        for record, status in terminal:
            containment.mark_terminal(record, status=status,
                reason="interrupted_assembly_exact_exit_confirmed", observed_at_ns=now)
        self.assert_stopped(transaction_id, component_id)

    def assemble(self, target: Path, lock: Mapping, receipt: Mapping, cancellation_requested) -> Mapping:
        from .component_packs import component_pack_lock_sha256
        spec = lock["isolated_runtime"]
        request = self.request_factory(receipt, spec["timeout_seconds"])
        expected = f"python-runtime:{receipt['transaction_id']}:{receipt['id']}"
        if request.workload_id != expected:
            raise ComponentDriverError("isolated runtime assembly resource owner differs")
        request_path = target / "runtime-request.json"
        request_path.write_text(json.dumps(lock, sort_keys=True), encoding="utf-8")
        native = lock["activation"] == "native_inference_runtime"
        worker = "native_inference_runtime_worker.py" if native else "isolated_python_runtime_worker.py"
        verifier = verify_runtime
        if native:
            from .native_inference_runtime import verify_runtime as verifier
        result = self.runner.run(request,
            [base_interpreter(), "-B", str(Path(__file__).with_name(worker)), str(request_path)],
            cwd=target, timeout_seconds=spec["timeout_seconds"],
            cancellation=RuntimeAssemblyCancellation(cancellation_requested),
            environment_overrides={"CUDA_VISIBLE_DEVICES": "", "PYTHONDONTWRITEBYTECODE": "1",
                                   "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2"})
        if result.status != "completed" or result.returncode != 0:
            raise ComponentDriverError(f"isolated runtime assembly {result.status}; inspect component operation log")
        with self.file_phase(receipt, phase="assembled-verification",
                timeout_seconds=spec["timeout_seconds"], cancellation_requested=cancellation_requested) as cancelled:
            hash_started_ns = time.time_ns()
            if native:
                proof, _ = verifier(target, lock, cancellation_requested=cancelled)
            else:
                proof, identities = verifier(target, lock, cached={}, cancellation_requested=cancelled)
                if _use_stat_identity_cache():
                    _save_runtime_stat_cache(
                        target,
                        lock,
                        lock_sha256=component_pack_lock_sha256(lock),
                        manifest_sha256=proof["manifest_sha256"],
                        identities=identities,
                        hash_started_ns=hash_started_ns,
                    )
        return {**proof, "lock_sha256": component_pack_lock_sha256(lock),
                "process_log_sha256": result.log_sha256, "lease_id": result.receipt.lease_id}


def compose_python_assembler(composition):
    """Use at most two cores; preserve the broker's interactive/recovery reserve."""
    from .global_resource_contracts import AdmissionClass, GlobalResourceRequest
    from .resource_contracts import ResourceVector
    from .resource_governed_native_process import ResourceGovernedNativeProcessRunner
    import time
    if (not sys.platform.startswith("linux") or composition.resource_broker is None
            or getattr(composition, "containment", None) is None):
        return None
    configuration = composition.resource_configuration
    if configuration is None:
        return None
    budget = composition.resource_broker.budget
    free_cpu = budget.total.cpu_millicores - budget.interactive_reserve.cpu_millicores - budget.recovery_reserve.cpu_millicores
    free_ram = budget.total.ram_bytes - budget.interactive_reserve.ram_bytes - budget.recovery_reserve.ram_bytes
    free_slots = budget.total.process_slots - budget.interactive_reserve.process_slots - budget.recovery_reserve.process_slots
    free_read = (budget.total.io_read_bytes_per_second - budget.interactive_reserve.io_read_bytes_per_second
                 - budget.recovery_reserve.io_read_bytes_per_second)
    free_write = (budget.total.io_write_bytes_per_second - budget.interactive_reserve.io_write_bytes_per_second
                  - budget.recovery_reserve.io_write_bytes_per_second)
    if (free_cpu < 1000 or free_ram < 512 * 1024**2 or free_slots < 4
            or min(free_read, free_write) < 2 * 1024**2):
        return None
    # Leave room for the parent phase alongside its child, inside the batch
    # partition. These are conservative accounting shares, not measured BPS.
    requested = ResourceVector(min(free_cpu, 2000), min(free_ram, 2 * 1024**3), min(free_slots, 16),
        min(free_read // 2, 64 * 1024**2), min(free_write // 2, 64 * 1024**2), {})
    def request_factory(receipt, timeout):
        if "transaction_id" in receipt:
            identity = f"python-runtime:{receipt['transaction_id']}:{receipt['id']}"
        else:
            # Manager reads precede the transaction or follow its completion.
            # Attribute them to the validated install request, not a fake journal.
            identity = f"python-install-read:{receipt['operation_id']}:{receipt['id']}"
        return GlobalResourceRequest(1, identity, identity, identity, "build",
            configuration.owner_instance_id, AdmissionClass("batch"), requested,
            time.time_ns(), (timeout + 30) * 10**9, 500, False)
    return ResourceGovernedPythonAssembler(ResourceGovernedNativeProcessRunner(
        composition.resource_broker, composition.log_root / "python-runtime-install",
        containment=composition.containment), request_factory)


def python_pack_driver(*, assembler, cancellation_requested, runtime_api=None, **kwargs):
    """Late import avoids a circular dependency with the pack authority."""
    from .component_packs import SharedBlobPackInstallDriver
    from .native_component_usage import native_component_mutation_guard

    if runtime_api is None:
        runtime_api = sys.modules[__name__]

    class IsolatedPythonPackDriver(SharedBlobPackInstallDriver):
        activation = runtime_api.ACTIVATION

        def _guard(self, receipt):
            return native_component_mutation_guard(self.install_root, receipt["id"],
                transaction_id=receipt["transaction_id"])

        @contextmanager
        def _files(self, receipt, phase):
            if assembler is None:
                raise ComponentDriverError("isolated runtime file verification needs its resource authority")
            current = getattr(self, "_file_cancellation", None)
            if current is not None:
                yield current
                return
            timeout = self._lock(receipt["id"])["isolated_runtime"]["timeout_seconds"]
            # Commit includes one bounded child and one bounded parent check.
            if phase == "commit":
                timeout = 2 * timeout + 30
            with assembler.file_phase(receipt, phase=phase, timeout_seconds=timeout,
                    cancellation_requested=cancellation_requested) as cancelled:
                self._file_cancellation = cancelled
                try:
                    yield cancelled
                finally:
                    self._file_cancellation = None

        def prepare(self, receipt):
            if assembler is None:
                raise ComponentDriverError("isolated runtime assembler is unavailable")
            assembler.preflight(cancellation_requested)
            with self._files(receipt, "prepare"), self._guard(receipt):
                return super().prepare(receipt)

        def verify_prepared(self, receipt):
            with self._files(receipt, "verify_prepared"):
                return super().verify_prepared(receipt)

        def commit(self, receipt):
            with self._files(receipt, "commit"), self._guard(receipt):
                delete_runtime_stat_cache(self.install_root, receipt["id"])
                value = super().commit(receipt)
                lock = self._lock(value["id"])
                target = self._paths(value)[2]
                # The transaction remains unpublished until this returns. The
                # durable step directory fences every fleet start after a crash.
                value["isolated_runtime"] = assembler.assemble(target, lock, value, cancellation_requested)
                return value

        def verify_committed(self, receipt):
            with self._files(receipt, "verify_committed") as cancelled:
                return self._verify_runtime_committed(receipt, cancelled)

        def _verify_runtime_committed(self, receipt, cancelled):
            super().verify_committed(receipt)
            target = self._paths(receipt)[2]
            lock = self._lock(receipt["id"])
            expected = receipt.get("isolated_runtime", {}).get("manifest_sha256")
            # This driver lives for one transaction/recovery attempt. Recheck
            # paths and identities on every pass; hash unchanged Linux files
            # once. Nothing is reused after restart, relocation or a new receipt.
            from .component_packs import component_pack_lock_sha256
            key = (str(target.resolve()), component_pack_lock_sha256(lock), expected)
            previous = getattr(self, "_runtime_verification_cache", None)
            self._runtime_verification_cache = None
            proof, identities = runtime_api.verify_runtime(target, lock,
                cached=previous[1] if previous and previous[0] == key else {},
                cancellation_requested=cancelled)
            if proof["manifest_sha256"] != expected:
                raise ComponentDriverError("isolated runtime receipt identity differs")
            self._runtime_verification_cache = (key, identities)

        def rollback(self, receipt):
            if assembler is None:
                raise ComponentDriverError("isolated runtime recovery needs its process authority")
            with self._guard(receipt):
                delete_runtime_stat_cache(self.install_root, receipt["id"])
                assembler.recover_stopped(receipt["transaction_id"], receipt["id"])
                return super().rollback(receipt)

        def cleanup(self, receipt):
            if assembler is None:
                raise ComponentDriverError("isolated runtime cleanup needs its process authority")
            # Rollback cleanup must still proceed when the original caller has
            # cancelled; it does not do a full runtime verification.
            guard = (self._files(receipt, "cleanup") if receipt.get("status") != "rolled_back"
                     else nullcontext())
            with guard, self._guard(receipt):
                assembler.recover_stopped(receipt["transaction_id"], receipt["id"])
                if receipt.get("status") != "rolled_back":
                    self.verify_committed(receipt)
                    _publish_assembly_proof(self.install_root, self._lock(receipt["id"]), receipt["isolated_runtime"])
                return super().cleanup(receipt)

    return IsolatedPythonPackDriver(**kwargs)
