"""Owned CAS import staging and explicit recovery of abandoned temporary files.

The manifest transaction serializes only staging creation and maintenance.
Independent imports retain separate OS locks while streaming, so cleanup can
prove that an owner exited without age guesses or a process-ID heuristic.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from .harness_event_store import _try_lock_descriptor, _unlock_descriptor

MAX_STAGING_ENTRIES = 1024
MAX_STAGING_IMPORTS = 256
MAX_CLEANUP_FILES = 128
_OWNER = re.compile(r"^\.import-[a-z0-9_]{8,32}\.owner$")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _identity(metadata):
    # Nanosecond timestamps and inodes must survive JSON/JavaScript roundtrips.
    return [str(v) for v in (metadata.st_dev, metadata.st_ino, metadata.st_size,
                             metadata.st_mtime_ns, metadata.st_ctime_ns)]


def _regular(path):
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
        raise ValueError("Import staging entry is not a regular file")
    return metadata


@contextmanager
def _guard(store):
    root = store.temporary_root
    metadata = root.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
        raise ValueError("Import staging root is not a real directory")
    with store._connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield root
            connection.execute("COMMIT")
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")


def _entries(root):
    with os.scandir(root) as scan:
        entries = []
        for entry in scan:
            if len(entries) >= MAX_STAGING_ENTRIES:
                raise ValueError("Import staging is over its inspection limit; offline review is required")
            entries.append(entry.name)
    return sorted(entries)


class ImportStaging:
    """One import's output and ownership lock, held through blob publication."""

    def __init__(self, store, expected_bytes, *, category='other'):
        self.store = store
        self.owner_fd = None
        self.output = None
        self.owner = self.path = None
        with ExitStack() as rollback:
            with _guard(store) as root:
                if sum(bool(_OWNER.fullmatch(name)) for name in _entries(root)) >= MAX_STAGING_IMPORTS:
                    raise ValueError("Import staging is full; inspect interrupted imports before retrying")
                from .artifact_budget import check_import_budget
                check_import_budget(store, expected_bytes, category)
                descriptor, name = tempfile.mkstemp(prefix=".import-", suffix=".owner", dir=root)
                self.owner_fd = descriptor
                self.owner = Path(name)
                self.path = self.owner.with_suffix(".tmp")
                rollback.callback(self.owner.unlink, missing_ok=True)
                rollback.callback(os.close, descriptor)
                with os.fdopen(descriptor, "wb", closefd=False) as record:
                    # Byte zero is reserved for Windows' mandatory owner lock.
                    # Immutable JSON starts at byte one and remains readable by
                    # concurrent budget admission while the lock is held.
                    record.write(b'\0' + _json({"schema_version": 2, "temporary": self.path.name,
                                        "reserved_bytes": expected_bytes, "category": category}))
                os.fsync(descriptor)
                if not _try_lock_descriptor(descriptor):
                    raise RuntimeError("Could not own this import's staging lock")
                output_fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                                    getattr(os, "O_NOFOLLOW", 0), 0o600)
                rollback.callback(self.path.unlink, missing_ok=True)
                try:
                    self.output = os.fdopen(output_fd, "wb")
                except BaseException:
                    os.close(output_fd)
                    raise
                rollback.callback(self.output.close)
            # Keep rollback live until the short creation guard commits.
            rollback.pop_all()

    def close(self):
        if self.owner_fd is None:
            return
        try:
            if self.output is not None:
                self.output.close()
            # Keep creation/cleanup serialized across the Windows close/unlink
            # interval. Other imports never share this random ownership name.
            with _guard(self.store):
                self.retire_under_guard()
        finally:
            if self.owner_fd is not None:
                os.close(self.owner_fd)
                self.owner_fd = None

    def retire_under_guard(self):
        """Retire closed output while holding the manifest write transaction."""
        self.path.unlink(missing_ok=True)
        os.close(self.owner_fd)
        self.owner_fd = None
        self.owner.unlink(missing_ok=True)


@contextmanager
def _locked_owner(root, name):
    if not isinstance(name, str) or _OWNER.fullmatch(name) is None:
        raise ValueError("Invalid import ownership name")
    owner = root / name
    before = _regular(owner)
    descriptor = os.open(owner, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    locked = False
    try:
        observed = os.fstat(descriptor)
        if not stat.S_ISREG(observed.st_mode) or (observed.st_dev, observed.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError("Import ownership entry changed while opening")
        # The shared lock helper fills empty files on Windows. Recovery previews
        # must remain read-only, including an owner truncated by a crash.
        if os.name == 'nt' and observed.st_size == 0:
            import msvcrt
            try:
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                locked = True
            except OSError:
                locked = False
        else:
            locked = _try_lock_descriptor(descriptor)
        if not locked:
            yield None
            return
        # A locked canonical owner name proves the writer has exited. Derive
        # its companion from that name, never from possibly truncated JSON.
        path = owner.with_suffix(".tmp")
        try:
            metadata = _regular(path)
        except FileNotFoundError:
            metadata = None  # A crash after publication can leave only its owner.
        if _identity(_regular(owner)) != _identity(before):
            raise ValueError("Import ownership record changed while reading")
        row = {"owner": name, "owner_identity": _identity(before),
               "temporary_identity": None if metadata is None else _identity(metadata),
               "size_bytes": 0 if metadata is None else metadata.st_size}
        yield row
    finally:
        try:
            if locked:
                _unlock_descriptor(descriptor)
        finally:
            os.close(descriptor)


def _inspect(root, cancel_check):
    from .product_artifacts import ProductArtifactCancellationError
    candidates = []
    protected = unknown = 0
    entries = _entries(root)
    owners = {name for name in entries if _OWNER.fullmatch(name)}
    paired = {str(Path(name).with_suffix(".tmp")) for name in owners}
    for name in entries:
        if cancel_check and cancel_check():
            raise ProductArtifactCancellationError("Import inspection was cancelled")
        if name in paired:
            continue
        if name not in owners:
            if name.startswith(('.import-', '.artifact-')):
                unknown += 1  # CAS legacy/untracked files stay protected.
            continue  # Other producers own their own temporary files.
        try:
            with _locked_owner(root, name) as row:
                if row is None:
                    protected += 1
                elif len(candidates) < MAX_CLEANUP_FILES:
                    candidates.append(row)
                else:
                    unknown += 1
        except (ValueError, OSError):
            unknown += 1
    return {"schema_version": 1, "candidates": candidates,
            "review_sha256": hashlib.sha256(_json(candidates)).hexdigest(),
            "reclaimable_bytes": sum(row["size_bytes"] for row in candidates),
            "active_imports": protected, "unreviewed_entries": unknown,
            "mutates": False, "automatic_deletion": False}


def staging_preview(store, *, cancel_check=None):
    with _guard(store) as root:
        result = _inspect(root, cancel_check)
    result["candidate_count"] = len(result.pop("candidates"))
    return result


def staging_apply(store, review_sha256, *, cancel_check=None):
    from .product_artifacts import ProductArtifactCancellationError, ProductArtifactConflict
    if not isinstance(review_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", review_sha256) is None:
        raise ValueError("Exact interrupted-import review is required")
    deleted = 0
    freed = 0
    with _guard(store) as root, ExitStack() as locks:
        review = _inspect(root, cancel_check)
        if review["review_sha256"] != review_sha256:
            raise ProductArtifactConflict("Import review changed; inspect again")
        selected = review["candidates"]
        if not selected:
            raise ValueError("There are no interrupted imports to clear")
        for expected in selected:
            if cancel_check and cancel_check():
                raise ProductArtifactCancellationError("Import cleanup was cancelled")
            try:
                current = locks.enter_context(_locked_owner(root, expected["owner"]))
            except (ValueError, OSError) as exc:
                raise ProductArtifactConflict("Import review changed; inspect again") from exc
            if current != expected:
                raise ProductArtifactConflict("Import is active or changed; inspect again")
        # All selected owners remain locked until their data files are removed.
        # Never touch CAS blobs/manifests or untracked legacy files.
        if cancel_check and cancel_check():
            raise ProductArtifactCancellationError("Import cleanup was cancelled")
        for row in selected:
            temporary = (root / row["owner"]).with_suffix(".tmp")
            if row["temporary_identity"] is not None:
                if _identity(_regular(temporary)) != row["temporary_identity"]:
                    raise ProductArtifactConflict("Import temporary file changed; inspect again")
                temporary.unlink()
                deleted += 1
                freed += row["size_bytes"]
        locks.close()
        for row in selected:
            owner = root / row["owner"]
            if _identity(_regular(owner)) != row["owner_identity"]:
                raise ProductArtifactConflict("Import ownership changed; inspect again")
            owner.unlink()
    return {"schema_version": 1, "review_sha256": review_sha256,
            "deleted_count": deleted, "freed_bytes": freed,
            "owners_removed": len(selected), "mutates": True}
