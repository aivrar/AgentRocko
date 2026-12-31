"""Crash-safe canonical event authority for Agent Rocko harness work."""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import random
import re
from contextlib import closing
import sqlite3
import stat
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

try:
    import resource
except ImportError:  # Windows has no per-process file limit to fit.
    resource = None

from .bounded_json import loads_bounded_json
from .contract_spine import SessionIdentity, validate_session_identity


HARNESS_EVENT_SCHEMA_VERSION = "1.0.0"
HARNESS_STORE_SCHEMA_VERSION = 1
MAX_HARNESS_EVENT_PAYLOAD_BYTES = 64 * 1024
# A policy binding contains the complete bounded catalog plus its receipt envelope.
# Ordinary chat/tool events retain the smaller ingress bound.
MAX_HARNESS_ROUTING_POLICY_PAYLOAD_BYTES = 129 * 1024
MAX_HARNESS_COMMAND_BYTES = 256 * 1024
MAX_HARNESS_EVENTS_PER_COMMAND = 32
MAX_HARNESS_CORRELATION_EVENTS = 10_000
MAX_HARNESS_REPLAY_EVENTS = 10_000
MAX_HARNESS_STREAM_DIRECTORY_PAGE = 100
MAX_HARNESS_STALE_LOCK_CLEANUP = 10_000
DEFAULT_HARNESS_STALE_LOCK_SECONDS = 24 * 60 * 60
MINIMUM_SQLITE_VERSION = (3, 37, 0)

_OPAQUE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
# Wave 18: one branch database file name component under <harness>/branches/ (no separators, NUL or "..").
_BRANCH_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
BRANCH_DIRECTORY_NAME = "branches"
_BRANCH_FILE_SUFFIXES = ("", "-wal", "-shm", "-journal")
# Wave 19: new branch files live in their own subdirectory, branches/v2/<sha256(branch_id)[:32]>.sqlite3 (relative
# name "v2/<hex>.sqlite3"). Every earlier file sits directly in branches/ and no raw branch id holds a separator, so no
# new name can ever equal an old one. harness_branch_files maps each branch to its file and is the authority for which
# file a branch owns.
BRANCH_FILE_DIRECTORY_NAME = "v2"
# Wave 19: core-only routing tables. The generation moves on every bind and purge, so every store instance on this file
# reloads its routes. A harness_branch_purges row is either retire_capsules' authorized disposal intent (status
# 'authorized': not a tombstone yet, the only thing maintenance resumes a disposal from) or a disposal manifest (status
# 'purging'): a tombstone, so the branch is never bound or opened again, and every stream it held is tombstoned in
# harness_purged_streams, so no late write recreates one in the core file. harness_branch_owners maps each top-level
# owner capsule to its branch id exactly; harness_core_streams holds new streams claimed for core-owned work.
_BRANCH_ROUTING_SCHEMA = """
    CREATE TABLE IF NOT EXISTS harness_stream_branches (
        stream_id TEXT PRIMARY KEY,
        branch_id TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS harness_stream_branches_branch_idx
        ON harness_stream_branches(branch_id);
    CREATE TABLE IF NOT EXISTS harness_branch_meta (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL
    );
    INSERT OR IGNORE INTO harness_branch_meta VALUES(1, 0);
    CREATE TABLE IF NOT EXISTS harness_branch_purges (
        branch_id TEXT PRIMARY KEY,
        streams_json TEXT NOT NULL,
        db_removed INTEGER NOT NULL DEFAULT 0,
        indexes_cleaned INTEGER NOT NULL DEFAULT 0,
        complete INTEGER NOT NULL DEFAULT 0,
        updated_at_ns INTEGER NOT NULL,
        filename TEXT,
        operations_json TEXT NOT NULL DEFAULT '[]',
        attempts INTEGER NOT NULL DEFAULT 0,
        next_retry_at_ms INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'purging',
        command_id TEXT,
        capsules_json TEXT NOT NULL DEFAULT '[]'
    );
    CREATE TABLE IF NOT EXISTS harness_purged_streams (
        stream_id TEXT PRIMARY KEY,
        branch_id TEXT NOT NULL,
        purged_at_ms INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS harness_branch_files (
        branch_id TEXT PRIMARY KEY,
        filename TEXT NOT NULL UNIQUE,
        created_at_ms INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS harness_branch_owners (
        owner_capsule_id TEXT PRIMARY KEY,
        branch_id TEXT NOT NULL UNIQUE,
        created_at_ms INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS harness_core_streams (
        stream_id TEXT PRIMARY KEY,
        claimed_at_ms INTEGER NOT NULL
    );
"""
_BRANCH_ROUTING_TABLE_NAMES = ("harness_stream_branches", "harness_branch_meta", "harness_branch_purges",
                               "harness_purged_streams", "harness_branch_files", "harness_branch_owners",
                               "harness_core_streams")
# Columns harness_branch_purges gained after its first (Wave 19 draft) shape; added in place when missing.
_BRANCH_PURGE_COLUMNS = (("filename", "TEXT"), ("operations_json", "TEXT NOT NULL DEFAULT '[]'"),
                         ("attempts", "INTEGER NOT NULL DEFAULT 0"), ("next_retry_at_ms", "INTEGER NOT NULL DEFAULT 0"),
                         ("status", "TEXT NOT NULL DEFAULT 'purging'"), ("command_id", "TEXT"),
                         ("capsules_json", "TEXT NOT NULL DEFAULT '[]'"))
# A disposal manifest (a tombstone), as opposed to an authorized intent that has not started yet.
_PURGE_TOMBSTONE = "status<>'authorized'"
# A failed disposal is retried after 30 s, doubling per failure up to 30 min, so stuck branches never starve others.
_PURGE_RETRY_BASE_MS = 30_000
_PURGE_RETRY_MAX_MS = 30 * 60 * 1000
# Routing and identity tables are not history: they never enter the history schema digest.
_ROUTING_TABLES = (*_BRANCH_ROUTING_TABLE_NAMES, "harness_branch_identity")
# Wave 19: branch files disposed of in this process; no store instance opens a connection to one again.
_DISPOSED_BRANCH_FILES: set[str] = set()
_EVENT_TYPE = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_HASH = re.compile(r"\A[0-9a-f]{64}\Z")
_STREAM_KINDS = frozenset({"session", "operation"})
_CORRELATION_BATCH = 200  # read_correlations: correlation ids per IN (...) query.
_CORRELATION_FETCH_ROWS = 512  # read_correlations: rows per fetch, so an over-bound correlation stops early.


class HarnessEventStoreError(RuntimeError):
    """Base error for the canonical harness event authority."""


class HarnessEventStoreIntegrityError(HarnessEventStoreError):
    """Raised when durable event state fails a hash or continuity check."""


class HarnessBranchPurgedError(HarnessEventStoreError):
    """Wave 19: the branch was purged; its tombstone refuses every bind and open."""


class HarnessStreamPurgedError(HarnessBranchPurgedError, ValueError):
    """Wave 19: the stream belonged to a purged branch; its tombstone refuses every bind and append, core included."""


class HarnessStreamOwnershipError(HarnessEventStoreError):
    """Wave 19: the stream already belongs to other work (another branch, or core-owned work)."""


class _StreamRoutedElsewhere(HarnessEventStoreError):
    """Wave 19: inside a core append, the stream turned out bound to a branch (by another store instance)."""


class HarnessCommandConflictError(HarnessEventStoreError):
    """Raised when one command identity is reused with different input."""


class HarnessStreamReadCancelled(HarnessEventStoreError):
    """A cooperative ``read_stream`` cancellation fired before the read finished."""


class HarnessExecutionLeaseUnavailable(HarnessEventStoreError):
    """Raised when another process or thread owns a stream executor."""


def _try_lock_descriptor(descriptor: int) -> bool:
    """Try once; only actual lock contention is an unavailable lease."""

    if os.name == "nt":
        import msvcrt

        if os.fstat(descriptor).st_size == 0:
            os.write(descriptor, b"\0")
        os.lseek(descriptor, 0, os.SEEK_SET)
        busy_errno = errno.EACCES
    else:
        import fcntl

        busy_errno = errno.EWOULDBLOCK
    try:
        if os.name == "nt":
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno == busy_errno:
            return False
        # Broken descriptors, storage and lock allocation errors must remain visible.
        raise
    return True


def _unlock_descriptor(descriptor: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_UN)


def _holder_record() -> bytes:
    """Who holds a stream lease, so a refusal can name it: pid, thread and start (Source128). Never prompt text."""
    return json.dumps({"pid": os.getpid(), "thread": threading.current_thread().name[:64],
                       "since": time.strftime("%H:%M:%S", time.gmtime())}, separators=(",", ":")).encode()


def _holder_note(descriptor: int) -> str:
    """The holder a lock file names, read past its locked first byte; empty when it can't be read."""
    try:
        os.lseek(descriptor, 1, os.SEEK_SET)
        holder = json.loads(os.read(descriptor, 512))
        return (f" (held by pid {int(holder['pid'])}, thread {str(holder['thread'])[:64]}, "
                f"since {str(holder['since'])[:8]} UTC)")
    except Exception:
        return ""


class HarnessExecutionLease:
    """One OS-released exclusive stream execution lease."""

    def __init__(self, stream_id: str, path: Path, descriptor: int) -> None:
        self.stream_id = stream_id
        self.path = path
        self.lease_id = f"lease-{uuid.uuid4().hex}"
        self._descriptor: int | None = descriptor

    def close(self) -> None:
        descriptor = self._descriptor
        if descriptor is None:
            return
        self._descriptor = None
        try:
            _unlock_descriptor(descriptor)
        finally:
            os.close(descriptor)

    def __enter__(self) -> "HarnessExecutionLease":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be finite JSON") from exc


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _opaque_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _OPAQUE_ID.fullmatch(value):
        raise ValueError(f"{name} must be a bounded opaque identifier")
    return value


def _branch_id(value: Any) -> str:
    """Wave 18: a branch id that is one safe file name component under ``branches/``."""
    if not isinstance(value, str) or not _BRANCH_ID.fullmatch(value) or ".." in value:
        raise ValueError("branch_id must be a bounded file-name-safe identifier")
    return value


def safe_branch_id(value: str) -> str:
    """Wave 18: the branch id for an owner identifier: itself when it is already a safe file name component, else a
    stable digest of it. Wave 19: unchanged, so every persisted route keeps its logical branch id; file names live in
    their own namespace (branch_file_name), and HarnessEventStore.owner_branch_id records each owner's id exactly."""
    if isinstance(value, str) and _BRANCH_ID.fullmatch(value) and ".." not in value:
        return value
    if not isinstance(value, str) or not value:
        raise ValueError("branch owner must be a nonempty identifier")
    return "b-" + _sha256(value.encode("utf-8"))[:40]


def branch_file_name(branch_id: str) -> str:
    """Wave 19: the name, relative to branches/, of a new branch file: v2/<first 32 lowercase hex of
    sha256(branch_id)>.sqlite3. Derived from the whole exact id, so ids differing only in case get different files on
    case-insensitive storage; in its own subdirectory, so it never equals a file of an earlier version (all of them
    sit directly in branches/, and no raw branch id such as b-<hex> or h-<hex> holds a separator)."""
    return BRANCH_FILE_DIRECTORY_NAME + "/" + _sha256(_branch_id(branch_id).encode("utf-8"))[:32] + ".sqlite3"


def _legacy_branch_file_names(branch_id: str) -> tuple[str, str, str]:
    """Wave 19: the names earlier versions gave a branch's file: the raw id (Wave 18), b-<sha256[:32]> and
    h-<sha256[:32]> (Wave 19 drafts). None is ever created again; an existing one is used only once its ownership is
    proven (it records this branch, or a Wave 18 raw-id file holds only streams routed to this branch)."""
    digest = _sha256(branch_id.encode("utf-8"))[:32]
    return f"{branch_id}.sqlite3", f"b-{digest}.sqlite3", f"h-{digest}.sqlite3"


def _is_branch_revision(revision) -> bool:
    """Wave 19: a stream revision of a branch stream: (core revision..., "branch", branch revision...)."""
    return isinstance(revision, (tuple, list)) and len(revision) > 4 and revision[4] == "branch"


def _existing_file_uri(path: Path) -> str:
    """Wave 19: an SQLite URI that opens an existing file only (mode=rw never creates it again after an unlink)."""
    return path.as_uri() + "?mode=rw"


def _read_branch_file(path: Path, timeout_s: float) -> tuple[str | None, dict[str, str | None], bool]:
    """Wave 19: the branch id an existing branch file records (None when it records none), its streams (stream id to
    operation id, None for a session stream) and whether it has any schema at all. Any read failure is an integrity
    error: the file is neither opened nor deleted on a guess."""
    try:
        with closing(sqlite3.connect(_existing_file_uri(path), uri=True, timeout=timeout_s,
                                     isolation_level=None)) as connection:
            tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            identity = None
            if "harness_branch_identity" in tables:
                row = connection.execute("SELECT branch_id FROM harness_branch_identity WHERE singleton=1").fetchone()
                identity = None if row is None else str(row[0])
            streams = {} if "harness_streams" not in tables else {
                str(row[0]): (None if row[1] is None else str(row[1]))
                for row in connection.execute("SELECT stream_id, operation_id FROM harness_streams")}
    except sqlite3.Error as error:
        raise HarnessEventStoreIntegrityError("branch database identity can't be read") from error
    return identity, streams, bool(tables)


def _branch_guard_file(database_path: Path) -> Path | None:
    """Wave 19: the lock file guarding one branch database file's lifetime, keyed by its name under branches/
    (case-folded where the platform folds case): <harness>/harness-execution-locks/branch-<digest>.lock. Every
    connection to the file holds it shared until it closes; a disposal holds it exclusively. None outside branches/."""
    for parent in database_path.parents:
        if parent.name == BRANCH_DIRECTORY_NAME:
            key = os.path.normcase(database_path.relative_to(parent).as_posix())
            return parent.parent / "harness-execution-locks" / (
                "branch-" + _sha256(key.encode("utf-8"))[:40] + ".lock")
    return None


_GUARD_SLOTS = 512  # Windows: byte slots a shared guard holder picks one of; the exclusive holder locks them all.


class _BranchGuard:
    """Wave 19: one held shared or exclusive branch guard (see _branch_guard_file). POSIX uses flock. msvcrt has no
    shared locks, so on Windows a shared holder locks one of _GUARD_SLOTS bytes at random and the exclusive holder all
    of them, which no shared holder can overlap."""

    def __init__(self, descriptor: int, offset: int, length: int) -> None:
        self._descriptor: int | None = descriptor
        self._offset, self._length = offset, length

    def release(self) -> None:
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(descriptor, self._offset, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, self._length)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    def __del__(self) -> None:
        try:
            self.release()
        except Exception:
            pass


def _acquire_branch_guard(path: Path, *, exclusive: bool, timeout_s: float) -> _BranchGuard:
    """Wave 19: take one branch guard, waiting up to `timeout_s` while a conflicting holder has it."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise HarnessEventStoreError("branch guard must be a regular file")
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise HarnessEventStoreError("branch guard must be a regular file")
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    offset, length = (1, _GUARD_SLOTS) if exclusive else (1 + random.randrange(_GUARD_SLOTS), 1)
                    os.lseek(descriptor, offset, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, length)
                    return _BranchGuard(descriptor, offset, length)
                import fcntl

                fcntl.flock(descriptor, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                return _BranchGuard(descriptor, 0, 0)
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK,
                                       getattr(errno, "EDEADLOCK", errno.EDEADLK)):
                    raise
            if time.monotonic() >= deadline:
                raise HarnessEventStoreError("branch database is in use" if exclusive
                                             else "branch database is being disposed of")
            time.sleep(0.005)
    except BaseException:
        os.close(descriptor)
        raise


class _GuardedConnection(sqlite3.Connection):
    """Wave 19: a branch database connection that holds its file's shared guard until it is closed, so no disposal
    can unlink the file beneath a live connection (or be refused by one)."""

    _branch_guard: _BranchGuard | None = None

    def close(self) -> None:
        try:
            super().close()
        finally:
            guard, self._branch_guard = self._branch_guard, None
            if guard is not None:
                guard.release()


def _event_type(value: Any) -> str:
    if not isinstance(value, str) or not _EVENT_TYPE.fullmatch(value):
        raise ValueError("event_type must be a lowercase dotted identifier")
    return value


def _positive_ns(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _session(value: SessionIdentity | Mapping[str, Any]) -> SessionIdentity:
    if isinstance(value, SessionIdentity):
        return value
    issues = validate_session_identity(value)
    if issues:
        raise ValueError("; ".join(issues))
    if not isinstance(value, Mapping):
        raise TypeError("session must be a SessionIdentity or mapping")
    return SessionIdentity(**dict(value))


def _operation_id(value: Any, stream_kind: str) -> str | None:
    if stream_kind == "session":
        if value is not None:
            raise ValueError("session streams cannot carry operation_id")
        return None
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 256:
        raise ValueError("operation streams require a bounded operation_id")
    return value


def _payload_limit(event_type: str) -> int:
    return (MAX_HARNESS_ROUTING_POLICY_PAYLOAD_BYTES
            if event_type == "routing.policy.bound" else MAX_HARNESS_EVENT_PAYLOAD_BYTES)


def _payload(value: Any, event_type: str) -> tuple[dict[str, Any], bytes, str]:
    if not isinstance(value, Mapping):
        raise TypeError("event payload must be an object")
    normalized = dict(value)
    encoded = _canonical_json(normalized)
    if len(encoded) > _payload_limit(event_type):
        raise ValueError("event payload exceeds the harness event limit")
    return normalized, encoded, _sha256(encoded)


@dataclass(frozen=True)
class HarnessEventSpec:
    """One not-yet-sequenced event accepted by ``append_command``."""

    event_type: str
    payload: Mapping[str, Any]
    event_id: str | None = None
    occurred_at_ns: int | None = None
    causation_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_type", _event_type(self.event_type))
        normalized, _, _ = _payload(self.payload, self.event_type)
        object.__setattr__(self, "payload", normalized)
        if self.event_id is not None:
            object.__setattr__(self, "event_id", _opaque_id(self.event_id, "event_id"))
        if self.occurred_at_ns is not None:
            object.__setattr__(
                self,
                "occurred_at_ns",
                _positive_ns(self.occurred_at_ns, "occurred_at_ns"),
            )
        if self.causation_id is not None:
            object.__setattr__(
                self,
                "causation_id",
                _opaque_id(self.causation_id, "causation_id"),
            )


@dataclass(frozen=True)
class HarnessEvent:
    """One immutable, hash-linked event reconstructed from SQLite."""

    schema_version: str
    event_id: str
    stream_id: str
    stream_kind: str
    sequence: int
    event_type: str
    occurred_at_ns: int
    session: SessionIdentity
    operation_id: str | None
    causation_id: str | None
    correlation_id: str
    payload: Mapping[str, Any]
    payload_sha256: str
    previous_event_hash: str | None
    event_hash: str

    def __post_init__(self) -> None:
        if self.schema_version != HARNESS_EVENT_SCHEMA_VERSION:
            raise ValueError("unsupported harness event schema_version")
        object.__setattr__(self, "event_id", _opaque_id(self.event_id, "event_id"))
        object.__setattr__(self, "stream_id", _opaque_id(self.stream_id, "stream_id"))
        if self.stream_kind not in _STREAM_KINDS:
            raise ValueError("unsupported stream_kind")
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int) or self.sequence < 1:
            raise ValueError("sequence must be a positive integer")
        object.__setattr__(self, "event_type", _event_type(self.event_type))
        object.__setattr__(self, "occurred_at_ns", _positive_ns(self.occurred_at_ns, "occurred_at_ns"))
        object.__setattr__(self, "session", _session(self.session))
        object.__setattr__(self, "operation_id", _operation_id(self.operation_id, self.stream_kind))
        if self.causation_id is not None:
            object.__setattr__(self, "causation_id", _opaque_id(self.causation_id, "causation_id"))
        object.__setattr__(self, "correlation_id", _opaque_id(self.correlation_id, "correlation_id"))
        normalized_payload, _, observed_payload_hash = _payload(self.payload, self.event_type)
        object.__setattr__(self, "payload", normalized_payload)
        if not isinstance(self.payload_sha256, str) or not _HASH.fullmatch(self.payload_sha256):
            raise ValueError("payload_sha256 must be lowercase SHA-256")
        if self.payload_sha256 != observed_payload_hash:
            raise HarnessEventStoreIntegrityError("event payload hash mismatch")
        if self.previous_event_hash is not None and (
            not isinstance(self.previous_event_hash, str)
            or not _HASH.fullmatch(self.previous_event_hash)
        ):
            raise ValueError("previous_event_hash must be lowercase SHA-256 or null")
        if not isinstance(self.event_hash, str) or not _HASH.fullmatch(self.event_hash):
            raise ValueError("event_hash must be lowercase SHA-256")
        if self.event_hash != _event_hash(self._hash_material()):
            raise HarnessEventStoreIntegrityError("event hash mismatch")

    def _hash_material(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "stream_id": self.stream_id,
            "stream_kind": self.stream_kind,
            "sequence": self.sequence,
            "event_type": self.event_type,
            "occurred_at_ns": self.occurred_at_ns,
            "session": self.session.as_dict(),
            "operation_id": self.operation_id,
            "causation_id": self.causation_id,
            "correlation_id": self.correlation_id,
            "payload": dict(self.payload),
            "payload_sha256": self.payload_sha256,
            "previous_event_hash": self.previous_event_hash,
        }

    def as_dict(self) -> dict[str, Any]:
        return {**self._hash_material(), "event_hash": self.event_hash}


@dataclass(frozen=True)
class HarnessEventPage:
    """One bounded, continuity-verified page from a canonical event stream."""

    stream_id: str
    after_sequence: int
    events: tuple[HarnessEvent, ...]
    next_sequence: int
    has_more: bool
    stream_sequence: int
    stream_head_hash: str | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "stream_id", _opaque_id(self.stream_id, "stream_id"))
        for field in ("after_sequence", "next_sequence", "stream_sequence"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{field} must be a nonnegative integer")
        if not isinstance(self.events, tuple):
            raise TypeError("events must be a tuple")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be a boolean")
        if self.next_sequence < self.after_sequence:
            raise ValueError("next_sequence cannot precede after_sequence")
        if self.next_sequence > self.stream_sequence:
            raise ValueError("next_sequence cannot exceed stream_sequence")
        expected_next = (
            self.after_sequence if not self.events else self.events[-1].sequence
        )
        if self.next_sequence != expected_next:
            raise ValueError("next_sequence does not match the page tail")
        if self.has_more != (self.next_sequence < self.stream_sequence):
            raise ValueError("has_more does not match stream position")
        if self.stream_head_hash is not None and (
            not isinstance(self.stream_head_hash, str)
            or not _HASH.fullmatch(self.stream_head_hash)
        ):
            raise ValueError("stream_head_hash must be lowercase SHA-256 or null")


@dataclass(frozen=True)
class HarnessStreamDescriptor:
    """One bounded restart-discovery record for a durable harness stream."""

    stream_id: str
    stream_kind: str
    session: SessionIdentity
    operation_id: str | None
    sequence: int
    head_hash: str | None
    created_at_ns: int

    def __post_init__(self) -> None:
        stream_id = _opaque_id(self.stream_id, "stream_id")
        if self.stream_kind not in _STREAM_KINDS:
            raise ValueError("unsupported stream_kind")
        session = _session(self.session)
        operation_id = _operation_id(self.operation_id, self.stream_kind)
        expected_stream_id = (
            session_stream_id(session)
            if self.stream_kind == "session"
            else operation_stream_id(session, operation_id or "")
        )
        if stream_id != expected_stream_id:
            raise HarnessEventStoreIntegrityError(
                "stored harness stream identity does not match its session"
            )
        if (
            isinstance(self.sequence, bool)
            or not isinstance(self.sequence, int)
            or self.sequence < 0
        ):
            raise ValueError("stream sequence must be nonnegative")
        if self.head_hash is not None and (
            not isinstance(self.head_hash, str) or _HASH.fullmatch(self.head_hash) is None
        ):
            raise ValueError("stream head_hash must be lowercase SHA-256 or null")
        if (self.sequence == 0) != (self.head_hash is None):
            raise HarnessEventStoreIntegrityError(
                "stored harness stream head does not match its sequence"
            )
        _positive_ns(self.created_at_ns, "created_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "stream_id": self.stream_id,
            "stream_kind": self.stream_kind,
            "session": self.session.as_dict(),
            "operation_id": self.operation_id,
            "sequence": self.sequence,
            "head_hash": self.head_hash,
            "created_at_ns": self.created_at_ns,
        }


def _event_hash(value: Mapping[str, Any]) -> str:
    return _sha256(_canonical_json(value))


def session_stream_id(session: SessionIdentity | Mapping[str, Any]) -> str:
    normalized = _session(session)
    return "session/" + _sha256(normalized.to_json())[:32]


def operation_stream_id(
    session: SessionIdentity | Mapping[str, Any], operation_id: str
) -> str:
    normalized = _session(session)
    if not isinstance(operation_id, str) or not operation_id:
        raise ValueError("operation_id must be nonempty")
    digest = _sha256(normalized.to_json() + b"\0" + operation_id.encode("utf-8"))
    return "operation/" + digest[:32]


def is_sqlite_busy(error: BaseException) -> bool:
    """Recognize SQLite contention by its native code, never diagnostic text."""
    code = getattr(error, "sqlite_errorcode", None)
    return (isinstance(error, sqlite3.OperationalError) and type(code) is int
            and code & 0xff == sqlite3.SQLITE_BUSY)


WAL_SIZE_LIMIT_BYTES = 64 * 1024 ** 2  # After a checkpoint. A long reader can hold it larger until it ends.
WAL_CHECKPOINT_PAGES = 1000  # SQLite's default.
# Wave 11: a cold walk of a long stream on a 400+ MiB events.sqlite3 thrashed SQLite's default 2 MiB page cache.
_SQLITE_CACHE_SIZE_KIB = -65536  # Negative: KiB, so 64 MiB per connection (allocated only as pages are read).
_SQLITE_POSIX_MMAP_SIZE_BYTES = 536_870_912  # 512 MiB read mapping; POSIX only (Windows keeps plain reads).
_HISTORY_SCHEMA_DIGEST_MASK = (1 << 63) - 1


def _wal_checkpoint_pages() -> int:
    """Checkpoint inside this process's file limit, because a WAL past it fails its commit as a
    disk I/O error. The self-build box allows 1 MiB a file. Half leaves room for one large commit."""
    if resource is None:
        return WAL_CHECKPOINT_PAGES
    limit = resource.getrlimit(resource.RLIMIT_FSIZE)[0]
    if limit == resource.RLIM_INFINITY:
        return WAL_CHECKPOINT_PAGES
    return max(16, min(WAL_CHECKPOINT_PAGES, limit // (2 * 4096)))


def _history_schema_digest(connection) -> int:
    """Wave 11: a positive 63-bit digest of every table and trigger definition (indexes excluded), so additive
    indexes keep history proofs while any table or trigger change invalidates them."""
    rows = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE type IN ('table', 'trigger') "
        "AND name NOT LIKE 'sqlite_%' AND tbl_name NOT IN ("
        + ",".join(f"'{name}'" for name in _ROUTING_TABLES) + ") "
        "ORDER BY type, name").fetchall()
    canonical = json.dumps([(row[0], row[1], row[2], row[3]) for row in rows],
                           separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    digest = hashlib.blake2b(canonical, digest_size=8).digest()
    return (int.from_bytes(digest, "big") & _HISTORY_SCHEMA_DIGEST_MASK) or 1


class _SnapshotConnection:
    """Source295: a thread's pinned read transaction lent to the store's read methods. Their own transaction
    statements and close leave the outer snapshot open; anything that would write is refused."""

    in_transaction = False

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, *args):
        word = " ".join(sql.split()).upper()
        if word in {"BEGIN", "BEGIN DEFERRED", "COMMIT", "END", "ROLLBACK"}:
            return None
        if word.startswith(("BEGIN", "INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER")):
            raise HarnessEventStoreError("a write can't run inside a read snapshot")
        return self._connection.execute(sql, *args)

    def executescript(self, *_args):
        raise HarnessEventStoreError("a write can't run inside a read snapshot")

    executemany = executescript

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        return None

    def __getattr__(self, name):
        return getattr(self._connection, name)


class HarnessEventStore:
    """SQLite-backed event authority with atomic idempotent command appends."""

    # A lock wait that runs out kills a chat turn, and every writer here is short. Eight chats starting at once ran out 5 s.
    def __init__(self, database_path: str | Path, *, busy_timeout_ms: int = 30_000, _is_branch: bool = False,
                 _create: bool = True, _branch_identity: str | None = None, _adopt_branch: bool = False) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        if isinstance(busy_timeout_ms, bool) or not isinstance(busy_timeout_ms, int):
            raise TypeError("busy_timeout_ms must be an integer")
        if busy_timeout_ms < 1 or busy_timeout_ms > 60_000:
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.busy_timeout_ms = busy_timeout_ms
        self._pinned = threading.local()  # Source295: this thread's read snapshot, while read_snapshot() holds one.
        # How often a command already saved is appended again, by command kind. Read by an idle probe only.
        self.replayed_commands: dict[str, int] = {}
        self._replayed_lock = threading.Lock()
        # Wave 18: a core store routes bound streams to per-branch child stores (branches/<branch_id>.sqlite3), each
        # an ordinary store with its own file, write lock and WAL. A branch store itself never routes.
        self._is_branch = bool(_is_branch)
        self._branch_lock = threading.RLock()
        self._branch_routes: dict[str, str] = {}
        self._branch_stores: dict[str, HarnessEventStore] = {}
        # Wave 19: routes follow the core generation row; purged branches are tombstones; resolved branch file paths.
        self._routing_enabled = False
        self._routes_generation: int | None = None
        self._pending_generation: int | None = None
        self._purged_branches: set[str] = set()
        self._purged_streams: set[str] = set()
        self._branch_paths: dict[str, Path] = {}
        self._owner_branches: dict[str, str] = {}  # Wave 19: registered owner capsule -> branch id (never changes).
        self._holder_lock = threading.Lock()
        self._wal_holder = None
        # Wave 19: a branch store may create its file only while its core store opens it for the first time; every
        # later connection opens the existing file only, and none at all once the branch was disposed of.
        self._may_create = bool(_create) or not self._is_branch
        self._disposed = False
        # Wave 19: a branch file's lifetime guard (held shared by every connection to it), and the branch id a new
        # branch file records in the same transaction that creates its schema.
        self._guard_file = _branch_guard_file(self.database_path) if self._is_branch else None
        self._new_identity = None if _branch_identity is None or not self._is_branch else _branch_id(_branch_identity)
        # Wave 19: a branch store's core store (weak) and branch id, set once its core opened and verified it: every
        # later connection checks the core's disposal tombstone under its guard, and joins the core's lazy snapshot.
        self._core_ref: Callable[[], HarnessEventStore | None] | None = None
        self._core_branch_id: str | None = None
        self._schema_guard: tuple[int, int, bool, int | None] | None = None  # (st_ino, schema_version, ok, digest)
        # Stat-validated per-branch enumeration cache: skips reopening unchanged branch SQLite files on every page scan.
        self._enum_cache_lock = threading.Lock()
        self._enum_cache_stamp: tuple[int, int, int, int, int, int, int] | None = None
        self._enum_cache: dict[Any, Any] = {}
        self._local_write_seq = 0
        self._prepare_path()
        self._initialize(adopt=_adopt_branch)
        if self._is_branch:
            self._may_create = False
        else:
            self._initialize_branch_routes()
            # Held and never used. The last connection to close would checkpoint and delete the WAL each time.
            # Wave 19: core stores only; a branch store holds no idle connection, so nothing keeps a disposed
            # branch file open.
            self._wal_holder = self._new_connection(check_same_thread=False)
        if (self.database_path.parent / "harness-execution-locks").exists():
            # OW34: cap synchronous startup lock cleanup so thousands of accumulated
            # lock files on slow storage never stall cold boot; idle passes drain the rest.
            self.cleanup_stale_execution_locks(max_seconds=0.5)
        if os.name != "nt" and stat.S_IMODE(self.database_path.stat().st_mode) != 0o600:
            os.chmod(self.database_path, 0o600)

    # Wave 18: per-branch partitions -------------------------------------------------------------------------------

    def close(self) -> None:
        """Release the held WAL connection of this store and of every open branch store. Reads reopen on demand."""
        with self._branch_lock:
            stores = tuple(self._branch_stores.values())
            self._branch_stores.clear()
        for store in stores:
            store.close()
        with self._holder_lock:
            holder, self._wal_holder = self._wal_holder, None
        if holder is not None:
            holder.close()

    def _initialize_branch_routes(self) -> None:
        """Create the core routing tables once (a read-only check otherwise) and load every route into memory."""
        connection = self._connect()
        try:
            present = {str(row[0]) for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ("
                + ",".join(f"'{name}'" for name in _BRANCH_ROUTING_TABLE_NAMES) + ")")}
            columns = set() if "harness_branch_purges" not in present else {
                str(row[1]) for row in connection.execute("PRAGMA table_info(harness_branch_purges)")}
            missing = [(name, kind) for name, kind in _BRANCH_PURGE_COLUMNS
                       if "harness_branch_purges" in present and name not in columns]
            if len(present) < len(_BRANCH_ROUTING_TABLE_NAMES) or missing:
                try:
                    connection.executescript(
                        "BEGIN IMMEDIATE;" + _BRANCH_ROUTING_SCHEMA
                        + "".join(f"ALTER TABLE harness_branch_purges ADD COLUMN {name} {kind};"
                                  for name, kind in missing) + "COMMIT;")
                except sqlite3.OperationalError:
                    # A read-only store keeps every stream in this file; nothing new can be routed.
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    if "harness_stream_branches" not in present:
                        return
        finally:
            connection.close()
        self._routing_enabled = True
        self._sync_branch_routes(force=True)

    def _load_branch_routes(self) -> tuple[int | None, dict[str, str], set[str], set[str]]:
        """Wave 19: the routing generation, every route, every purged branch and every purged stream, read in one
        fresh snapshot (never a caller's pinned one, which could be older than a route another instance just bound)."""
        connection = self._new_connection()
        try:
            connection.execute("BEGIN")
            try:
                row = connection.execute("SELECT generation FROM harness_branch_meta WHERE singleton=1").fetchone()
                generation = None if row is None else int(row[0])
            except sqlite3.OperationalError:
                generation = None
            routes = {
                str(row[0]): str(row[1])
                for row in connection.execute("SELECT stream_id, branch_id FROM harness_stream_branches")
                if isinstance(row[0], str) and isinstance(row[1], str) and _BRANCH_ID.fullmatch(row[1])
                and ".." not in row[1]
            }
            purged = self._purged_branch_ids_on(connection)
            try:
                purged_streams = {str(row[0]) for row in connection.execute(
                    "SELECT stream_id FROM harness_purged_streams")}
            except sqlite3.OperationalError:
                purged_streams = set()
            return generation, routes, purged, purged_streams
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()

    @staticmethod
    def _purged_branch_ids_on(connection) -> set[str]:
        try:
            rows = connection.execute(f"SELECT branch_id FROM harness_branch_purges WHERE {_PURGE_TOMBSTONE}")
        except sqlite3.OperationalError as error:
            if "no such table" in str(error):
                return set()
            if "no such column" not in str(error):
                raise
            # On older read-only stores without status, every row is a manifest.
            rows = connection.execute("SELECT branch_id FROM harness_branch_purges")
        return {str(row[0]) for row in rows}

    def _route_generation(self) -> int | None:
        """Wave 19: the core routing generation (one row on the held connection), or None when it can't be read."""
        try:
            with self._holder_lock:
                holder = self._wal_holder
                if holder is not None:
                    rows = holder.execute("SELECT generation FROM harness_branch_meta WHERE singleton=1").fetchall()
                else:
                    with closing(self._new_connection()) as connection:
                        rows = connection.execute(
                            "SELECT generation FROM harness_branch_meta WHERE singleton=1").fetchall()
        except (sqlite3.Error, HarnessEventStoreError):
            return None
        return int(rows[0][0]) if rows else None

    def _sync_branch_routes(self, *, force: bool = False) -> None:
        """Wave 19: reload the routes when another store instance (or process) bound or purged a branch since the
        last load, so no instance appends a routed stream to the core file or opens a purged branch. One indexed row
        is read per call; the routes reload only when its generation moved."""
        if self._is_branch or not self._routing_enabled:
            return
        if not force:
            generation = self._route_generation()
            if generation is None or generation == self._routes_generation:
                return
        evicted: list[HarnessEventStore] = []
        with self._branch_lock:
            generation, routes, purged, purged_streams = self._load_branch_routes()
            self._branch_routes = routes
            self._purged_branches = purged
            self._purged_streams = purged_streams
            self._routes_generation = generation
            live = set(routes.values())
            for branch_id in [key for key in self._branch_stores if key in purged or key not in live]:
                store = self._branch_stores.pop(branch_id)
                store._disposed = store._disposed or branch_id in purged
                evicted.append(store)
                self._branch_paths.pop(branch_id, None)
            for branch_id in [key for key in self._branch_paths if key in purged or key not in live]:
                self._branch_paths.pop(branch_id, None)
        for store in evicted:
            store._invalidate_enum_cache()
            store.close()

    def _bump_route_generation(self, connection) -> None:
        """Inside the caller's write transaction: move the routing generation, and keep this instance's cache current
        when nothing else moved it since this instance last loaded."""
        connection.execute("UPDATE harness_branch_meta SET generation=generation+1 WHERE singleton=1")
        row = connection.execute("SELECT generation FROM harness_branch_meta WHERE singleton=1").fetchone()
        new = None if row is None else int(row[0])
        if new is not None and self._routes_generation is not None and new == self._routes_generation + 1:
            self._pending_generation = new
        else:
            self._pending_generation = None

    def _settle_route_generation(self) -> None:
        """After the caller's commit: adopt the generation its own change produced (see _bump_route_generation)."""
        pending, self._pending_generation = self._pending_generation, None
        if pending is not None and self._routes_generation == pending - 1:
            self._routes_generation = pending

    def _branch_root(self) -> Path:
        return self.database_path.parent / BRANCH_DIRECTORY_NAME

    def branch_database_path(self, branch_id: str) -> Path:
        """Wave 19: the database file of one branch. harness_branch_files is the authority; a branch with no row there
        uses a file an earlier version created for it when its ownership is proven (_legacy_branch_file), else the new
        branches/v2/<sha256(branch_id)[:32]>.sqlite3 (lowercase hex, so ids differing only in case never share one)."""
        branch_id = _branch_id(branch_id)
        cached = self._branch_paths.get(branch_id)
        if cached is not None:
            return cached
        filename = self._mapped_branch_file(branch_id)
        if filename is not None:
            path = self._branch_root() / filename
            with self._branch_lock:
                self._branch_paths[branch_id] = path
            return path
        legacy = self._legacy_branch_file(branch_id)
        if legacy is not None:
            path = self._branch_root() / legacy
            with self._branch_lock:
                self._branch_paths[branch_id] = path
            return path
        return self._branch_root() / branch_file_name(branch_id)

    def _branch_path(self, branch_id: str) -> Path:
        return self.branch_database_path(branch_id)

    def _mapped_branch_files(self, branch_id: str | None = None) -> dict[str, str]:
        """Wave 19: branch id to file name as harness_branch_files records them (one branch, or all), read fresh. A
        recorded name outside the names a branch may own is an integrity error."""
        sql = (
            "SELECT branch_id, filename FROM harness_branch_files"
            + ("" if branch_id is None else " WHERE branch_id=?")
        )
        params = () if branch_id is None else (branch_id,)
        try:
            rows = None
            with self._holder_lock:
                holder = self._wal_holder
                if holder is not None:
                    rows = holder.execute(sql, params).fetchall()
            if rows is None:
                with closing(self._new_connection()) as connection:
                    rows = connection.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return {}
        return self._validated_branch_files(rows)

    @staticmethod
    def _validated_branch_files(rows) -> dict[str, str]:
        mapped = {}
        for row in rows:
            owner, filename = str(row[0]), str(row[1])
            if filename != branch_file_name(owner) and filename not in _legacy_branch_file_names(owner):
                raise HarnessEventStoreIntegrityError("recorded branch database file name is invalid")
            mapped[owner] = filename
        return mapped

    def _operation_graph_branch_files(self, connection) -> tuple[int, dict[str, str]] | None:
        """Take the mapped inventory on the same snapshot as the core history proof.

        As in _all_stores, only routes can identify an unmapped legacy file. A
        stray file is neither a reason to attach it nor to rescan other stores.
        """
        if self._is_branch or not self._routing_enabled:
            return 0, {}
        row = connection.execute("SELECT generation FROM harness_branch_meta WHERE singleton=1").fetchone()
        if row is None:
            return None
        generation = int(row[0])
        if generation != self._routes_generation:
            self._sync_branch_routes()
        with self._branch_lock:
            if generation != self._routes_generation:
                return None
            candidates = {bid for sid, bid in self._branch_routes.items() if not sid.startswith("session/")}
        candidates.difference_update(self._purged_branch_ids_on(connection))
        mapped = self._validated_branch_files(connection.execute(
            "SELECT branch_id, filename FROM harness_branch_files"))
        files = {bid: mapped[bid] for bid in candidates.intersection(mapped)}
        unmapped = candidates.difference(mapped)
        if unmapped:
            try:
                names = set(os.listdir(self._branch_root()))
            except FileNotFoundError:
                names = set()
            for bid in unmapped:
                if names.intersection(_legacy_branch_file_names(bid)):
                    filename = self._legacy_branch_file(bid)
                    if filename is None:
                        return None
                    files[bid] = filename
        return generation, files

    def _mapped_branch_file(self, branch_id: str) -> str | None:
        return self._mapped_branch_files(branch_id).get(branch_id)

    def _branch_file_missing(self, branch_id: str) -> bool:
        """Wave 19: whether a branch has no database file on disk under its recorded name, or (none recorded) under
        any name an earlier version or this one would give it."""
        mapped = self._mapped_branch_file(branch_id)
        names = (mapped,) if mapped is not None else (*_legacy_branch_file_names(branch_id), branch_file_name(branch_id))
        root = self._branch_root()
        return not any(os.path.lexists(root / name) for name in names)

    def _routed_streams(self, branch_id: str) -> set[str]:
        """Wave 19: the streams routed to one branch, read fresh."""
        with closing(self._new_connection()) as connection:
            return {str(row[0]) for row in connection.execute(
                "SELECT stream_id FROM harness_stream_branches WHERE branch_id=?", (branch_id,))}

    def _legacy_branch_file(self, branch_id: str) -> str | None:
        """Wave 19: a file an earlier version created for this branch, used only when its ownership is proven: it
        records this branch, or (a Wave 18 file named after the raw id, which records none) it holds at least one
        stream and only streams routed to this branch here. An empty file recording no owner is never claimed. The
        directory entry must match exactly, case included."""
        root = self._branch_root()
        try:
            names = set(os.listdir(root))
        except OSError:
            return None
        routed = None
        for filename in _legacy_branch_file_names(branch_id):
            path = root / filename
            if filename not in names or not stat.S_ISREG(path.lstat().st_mode):
                continue
            identity, streams, _schema = _read_branch_file(path, self.busy_timeout_ms / 1000)
            if identity is not None:
                if identity == branch_id:
                    return filename
                continue
            if filename != f"{branch_id}.sqlite3":
                continue
            routed = self._routed_streams(branch_id) if routed is None else routed
            if streams and set(streams) <= routed:
                return filename
        return None

    def _record_branch_file(self, branch_id: str, filename: str) -> None:
        """Wave 19: record which file a branch owns, refusing a purged branch (checked in the same transaction) and a
        file another branch already owns."""
        connection = self._new_connection()
        purged = False
        try:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute(f"SELECT 1 FROM harness_branch_purges WHERE branch_id=? AND {_PURGE_TOMBSTONE}",
                                  (branch_id,)).fetchone() is not None:
                purged = True
            else:
                row = connection.execute("SELECT filename FROM harness_branch_files WHERE branch_id=?",
                                         (branch_id,)).fetchone()
                if row is None:
                    connection.execute("INSERT INTO harness_branch_files VALUES (?, ?, ?)",
                                       (branch_id, filename, time.time_ns() // 1_000_000))
                elif row[0] != filename:
                    raise HarnessEventStoreIntegrityError("branch already owns another database file")
            connection.execute("COMMIT")
        except sqlite3.IntegrityError as error:
            raise HarnessEventStoreIntegrityError("branch database file belongs to another branch") from error
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()
        if purged:
            self._purged_branches.add(branch_id)
            raise HarnessBranchPurgedError("branch was purged and can't be reopened")

    def _purge_recorded(self, branch_id: str) -> bool:
        """Wave 19: whether the core file holds a disposal manifest (tombstone) for this branch, read fresh. An
        authorized intent that has not started is not one."""
        sql = f"SELECT 1 FROM harness_branch_purges WHERE branch_id=? AND {_PURGE_TOMBSTONE}"
        try:
            with self._holder_lock:
                holder = self._wal_holder
                if holder is not None:
                    return holder.execute(sql, (branch_id,)).fetchone() is not None
            with closing(self._new_connection()) as connection:
                return connection.execute(sql, (branch_id,)).fetchone() is not None
        except sqlite3.OperationalError:
            return False

    @contextmanager
    def _branch_io_lock(self, branch_id: str) -> Iterator[None]:
        """Wave 19: exclusive across threads and processes (an execution lease file) for opening or creating one
        branch file and for disposing of it, so no open can race the disposal. Never waited for while the in-memory
        routing lock is held."""
        deadline = time.monotonic() + self.busy_timeout_ms / 1000
        while True:
            try:
                lease = self.acquire_execution_lease("harness-branch-io/" + branch_id)
                break
            except HarnessExecutionLeaseUnavailable:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)
        with lease:
            yield

    @contextmanager
    def _branch_file_guard(self, path: Path, *, exclusive: bool) -> Iterator[None]:
        """Wave 19: hold one branch file's lifetime guard (see _branch_guard_file); exclusive waits until no
        connection to the file is open, in any thread or process, and admits none until it is released."""
        guard_file = _branch_guard_file(path)
        if guard_file is None:
            yield
            return
        guard = _acquire_branch_guard(guard_file, exclusive=exclusive, timeout_s=self.busy_timeout_ms / 1000)
        try:
            yield
        finally:
            guard.release()

    def _open_branch(self, branch_id: str) -> "HarnessEventStore":
        store = self._branch_stores.get(branch_id)
        if store is not None:
            return store
        if branch_id in self._purged_branches:
            raise HarnessBranchPurgedError("branch was purged and can't be reopened")
        # Wave 19: the cross-process branch lock is waited for without the in-memory routing lock held; while it is
        # held no other open (in this instance or any other) and no disposal of this branch can run.
        with self._branch_io_lock(branch_id):
            store = self._branch_stores.get(branch_id)
            if store is not None:
                return store
            # Its tombstone is read again under the lock.
            if self._purge_recorded(branch_id):
                with self._branch_lock:
                    self._purged_branches.add(branch_id)
                raise HarnessBranchPurgedError("branch was purged and can't be reopened")
            path, store = self._attach_branch_file(branch_id)
            with self._branch_lock:
                self._branch_paths[branch_id] = path
                self._branch_stores[branch_id] = store
            return store

    def _attach_branch_file(self, branch_id: str) -> tuple[Path, "HarnessEventStore"]:
        """Wave 19 (under the branch lock): the branch's store, on its recorded file, a proven file of an earlier
        version (adopted), or a new branches/v2/ file created exclusively. An unrecorded file already at the new name
        is used only when it records this branch; every existing file must record this branch (a proven Wave 18 file
        is given the record), so no file with no or another owner is ever claimed."""
        root = self._branch_root()
        filename = self._mapped_branch_file(branch_id)
        adopt = False
        if filename is None:
            legacy = self._legacy_branch_file(branch_id)
            if legacy is not None:
                filename, adopt = legacy, True
            else:
                filename = branch_file_name(branch_id)
                if any(os.path.lexists(str(root / filename) + suffix) for suffix in _BRANCH_FILE_SUFFIXES):
                    identity = (_read_branch_file(root / filename, self.busy_timeout_ms / 1000)[0]
                                if os.path.lexists(root / filename) else None)
                    if identity != branch_id:
                        raise HarnessEventStoreIntegrityError("an unrecorded branch database file is in the way")
                    adopt = True  # Ours (it records this branch): recorded below, after it is verified again.
                else:
                    self._record_branch_file(branch_id, filename)  # Before the file exists.
        path = root / filename
        if os.fspath(path) in _DISPOSED_BRANCH_FILES:
            raise HarnessBranchPurgedError("branch was purged and can't be reopened")
        created = False
        if not os.path.lexists(path):
            if adopt:
                raise HarnessEventStoreIntegrityError("the proven branch database file disappeared")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not stat.S_ISDIR(path.parent.lstat().st_mode):
                raise HarnessEventStoreError("branch database directory must be a real directory")
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600))
            created = True
        try:
            # An empty new file takes its schema and its branch id in one transaction (_initialize).
            store = HarnessEventStore(path, busy_timeout_ms=self.busy_timeout_ms, _is_branch=True, _create=False,
                                      _branch_identity=branch_id, _adopt_branch=adopt)
        except BaseException:
            if created:
                self._discard_new_branch_file(path)
            raise
        try:
            if adopt:
                self._record_branch_file(branch_id, filename)  # After its identity is recorded inside.
        except BaseException:
            store.close()
            if created:
                self._discard_new_branch_file(path)
            raise
        store._core_ref, store._core_branch_id = weakref.ref(self), branch_id
        return path, store

    @staticmethod
    def _discard_new_branch_file(path: Path) -> None:
        for suffix in _BRANCH_FILE_SUFFIXES:
            try:
                Path(str(path) + suffix).unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _verify_branch_identity(connection, branch_id: str, *, adopt: bool = False) -> None:
        """Wave 19 (branch store): the file must record this branch. A new file records it from its schema transaction
        on, so a file recording none is accepted only when its Wave 18 ownership was proven (`adopt`; the record is
        written now). Any other, missing or unreadable identity is an integrity error, and the file is never claimed."""
        try:
            try:
                row = connection.execute("SELECT branch_id FROM harness_branch_identity WHERE singleton=1").fetchone()
            except sqlite3.OperationalError as error:
                if "no such table" not in str(error):
                    raise
                row = None
            if row is None and adopt:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS harness_branch_identity ("
                    "singleton INTEGER PRIMARY KEY CHECK(singleton=1), branch_id TEXT NOT NULL)")
                connection.execute("INSERT OR IGNORE INTO harness_branch_identity VALUES(1, ?)", (branch_id,))
                row = connection.execute("SELECT branch_id FROM harness_branch_identity WHERE singleton=1").fetchone()
                connection.execute("COMMIT")
        except sqlite3.Error as error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            if is_sqlite_busy(error) or code in (
                sqlite3.SQLITE_LOCKED,
                sqlite3.SQLITE_CORRUPT,
                sqlite3.SQLITE_NOTADB,
            ):
                raise
            raise HarnessEventStoreIntegrityError("branch database identity can't be read") from error
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        if row is None:
            raise HarnessEventStoreIntegrityError("branch database records no owner")
        if row[0] != branch_id:
            raise HarnessEventStoreIntegrityError("branch database belongs to another branch")

    def bind_stream_branch(self, stream_id: str, branch_id: str) -> None:
        """Route a not-yet-written stream to its branch database. A stream already in this core file stays here.
        Wave 19: a purged branch (its tombstone stays) is refused, by every instance, and so is a stream already bound
        to another branch or claimed for core-owned work (HarnessStreamOwnershipError)."""
        if self._is_branch:
            raise HarnessEventStoreError("only the core event store routes streams to branches")
        stream_id = _opaque_id(stream_id, "stream_id")
        branch_id = _branch_id(branch_id)
        if not self._routing_enabled:
            raise HarnessEventStoreError("this event store can't route streams to branches")
        with self._branch_lock:
            self._sync_branch_routes()
            if branch_id in self._purged_branches:
                raise HarnessBranchPurgedError("branch was purged and can't be reopened")
            if stream_id in self._purged_streams:
                raise HarnessStreamPurgedError("stream belonged to a purged branch")
            current = self._branch_routes.get(stream_id)
            if current is not None:
                if current != branch_id:
                    raise HarnessStreamOwnershipError("stream is already bound to another branch")
                return
            connection = self._connect()
            purged = purged_stream = core_owned = False
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT branch_id FROM harness_stream_branches WHERE stream_id=?", (stream_id,)).fetchone()
                if connection.execute(
                        f"SELECT 1 FROM harness_branch_purges WHERE branch_id=? AND {_PURGE_TOMBSTONE}",
                        (branch_id,)).fetchone() is not None:
                    purged = True
                elif connection.execute(
                        "SELECT 1 FROM harness_purged_streams WHERE stream_id=?", (stream_id,)).fetchone() is not None:
                    purged_stream = True
                elif row is not None:
                    current = str(row[0])
                elif connection.execute(
                        "SELECT 1 FROM harness_core_streams WHERE stream_id=?", (stream_id,)).fetchone() is not None:
                    core_owned = True
                elif connection.execute(
                        "SELECT 1 FROM harness_streams WHERE stream_id=?", (stream_id,)).fetchone() is not None:
                    connection.execute("COMMIT")
                    return  # A legacy stream keeps its history in the core file.
                else:
                    connection.execute(
                        "INSERT INTO harness_stream_branches (stream_id, branch_id) VALUES (?, ?)",
                        (stream_id, branch_id))
                    self._bump_route_generation(connection)
                    current = branch_id
                connection.execute("COMMIT")
            except BaseException:
                self._pending_generation = None
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
            if purged:
                self._purged_branches.add(branch_id)
                raise HarnessBranchPurgedError("branch was purged and can't be reopened")
            if purged_stream:
                self._purged_streams.add(stream_id)
                raise HarnessStreamPurgedError("stream belonged to a purged branch")
            if core_owned:
                raise HarnessStreamOwnershipError("stream belongs to core-owned work")
            self._branch_routes[stream_id] = current
            self._settle_route_generation()
            if current != branch_id:
                raise HarnessStreamOwnershipError("stream is already bound to another branch")

    def check_stream_route(self, stream_id: str, branch_id: str | None) -> None:
        """Wave 19: the read-only twin of bind_stream_branch (a branch id) and claim_core_stream (None): raises what
        that call would refuse (a purged branch or stream, another owner's route, a core claim) and records nothing."""
        if self._is_branch or not self._routing_enabled:
            return
        stream_id = _opaque_id(stream_id, "stream_id")
        branch_id = None if branch_id is None else _branch_id(branch_id)
        connection = self._new_connection()
        try:
            if branch_id is not None and connection.execute(
                    f"SELECT 1 FROM harness_branch_purges WHERE branch_id=? AND {_PURGE_TOMBSTONE}",
                    (branch_id,)).fetchone() is not None:
                raise HarnessBranchPurgedError("branch was purged and can't be reopened")
            if connection.execute("SELECT 1 FROM harness_purged_streams WHERE stream_id=?",
                                  (stream_id,)).fetchone() is not None:
                raise HarnessStreamPurgedError("stream belonged to a purged branch")
            row = connection.execute("SELECT branch_id FROM harness_stream_branches WHERE stream_id=?",
                                     (stream_id,)).fetchone()
            if row is not None and str(row[0]) != branch_id:
                raise HarnessStreamOwnershipError("stream is already bound to another branch")
            if row is None and branch_id is not None and connection.execute(
                    "SELECT 1 FROM harness_core_streams WHERE stream_id=?", (stream_id,)).fetchone() is not None:
                raise HarnessStreamOwnershipError("stream belongs to core-owned work")
        finally:
            connection.close()

    def claim_core_stream(self, stream_id: str) -> None:
        """Wave 19: claim a new stream of core-owned (Rocko's) work for the core file before its first event, in the
        same routing write transaction every bind takes: a stream already bound to a branch is refused
        (HarnessStreamOwnershipError) and a tombstoned one too (HarnessStreamPurgedError), and while it is claimed no
        branch can bind it (from its first event on it lives in this file, where a bind leaves it). So Rocko's
        canonical record never lands in another owner's purge scope."""
        if self._is_branch:
            raise HarnessEventStoreError("only the core event store claims streams")
        stream_id = _opaque_id(stream_id, "stream_id")
        if not self._routing_enabled:
            return  # Nothing can be routed away from this file.
        connection = self._new_connection()
        error: HarnessEventStoreError | None = None
        try:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM harness_stream_branches WHERE stream_id=?",
                                  (stream_id,)).fetchone() is not None:
                error = HarnessStreamOwnershipError("stream is already bound to another branch")
            elif connection.execute("SELECT 1 FROM harness_purged_streams WHERE stream_id=?",
                                    (stream_id,)).fetchone() is not None:
                error = HarnessStreamPurgedError("stream belonged to a purged branch")
            else:
                connection.execute("INSERT OR IGNORE INTO harness_core_streams VALUES (?, ?)",
                                   (stream_id, time.time_ns() // 1_000_000))
            connection.execute("COMMIT")
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()
        if error is not None:
            raise error

    def owner_branch_id(self, owner_capsule_id: str, *, register: bool = False, may_adopt: bool | None = None) -> str:
        """Wave 19: the logical branch id of one top-level branch owner capsule, recorded exactly in
        harness_branch_owners when it is first registered: safe_branch_id(owner), so two owners never share one branch.
        A literal owner id another owner already holds is refused as ambiguous. Unregistered (register=False), the id
        registration would record is answered without recording it.

        Upgrade: the derived id may already be in use by a live Wave 18 branch (routes, a file record, a disposal row,
        or a raw-id file on disk) that recorded no owner. `may_adopt` says whether that use can only be this owner's
        own branch (default: only for a literal owner id, whose Wave 18 branch had that very id). When it can't, or
        another owner holds the id, the owner gets b2-<sha256("owner-v2:" + owner)[:32]> (salted until unused in all
        those places), so a new owner never takes over, and its retirement never deletes, another owner's branch."""
        if not isinstance(owner_capsule_id, str) or not owner_capsule_id:
            raise ValueError("branch owner must be a nonempty identifier")
        cached = self._owner_branches.get(owner_capsule_id)
        if cached is not None:
            return cached
        candidate = safe_branch_id(owner_capsule_id)
        if self._is_branch or not self._routing_enabled:
            return candidate
        literal = candidate == owner_capsule_id
        adopt = literal if may_adopt is None else bool(may_adopt)
        connection = self._new_connection()
        try:
            if register:
                connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT branch_id FROM harness_branch_owners WHERE owner_capsule_id=?",
                                     (owner_capsule_id,)).fetchone()
            if row is None:
                holder = connection.execute("SELECT owner_capsule_id FROM harness_branch_owners WHERE branch_id=?",
                                            (candidate,)).fetchone()
                if holder is not None and literal:
                    raise HarnessEventStoreIntegrityError("branch id is ambiguous: another owner already holds it")
                branch_id = candidate
                if holder is not None or (not adopt and self._branch_id_in_use(connection, candidate)):
                    branch_id = self._unused_owner_branch_id(connection, owner_capsule_id)
                if not register:
                    return branch_id
                connection.execute("INSERT INTO harness_branch_owners VALUES (?, ?, ?)",
                                   (owner_capsule_id, branch_id, time.time_ns() // 1_000_000))
            else:
                branch_id = str(row[0])
            if connection.in_transaction:
                connection.execute("COMMIT")
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()
        self._owner_branches[owner_capsule_id] = branch_id
        return branch_id

    def _branch_id_in_use(self, connection, branch_id: str) -> bool:
        """Wave 19 (on the caller's core connection): whether a branch id is already used: held by an owner, routed,
        given a file, authorized for or past disposal, or named by a Wave 18 raw-id file under branches/."""
        if connection.execute(
                "SELECT 1 FROM harness_branch_owners WHERE branch_id=?1 UNION ALL "
                "SELECT 1 FROM harness_stream_branches WHERE branch_id=?1 UNION ALL "
                "SELECT 1 FROM harness_branch_files WHERE branch_id=?1 UNION ALL "
                "SELECT 1 FROM harness_branch_purges WHERE branch_id=?1 LIMIT 1", (branch_id,)).fetchone() is not None:
            return True
        return os.path.lexists(self._branch_root() / _legacy_branch_file_names(branch_id)[0])

    def _unused_owner_branch_id(self, connection, owner_capsule_id: str) -> str:
        """Wave 19: a b2- branch id for an owner whose derived id is taken, unused everywhere _branch_id_in_use looks."""
        for salt in range(64):
            material = "owner-v2:" + owner_capsule_id if not salt else f"owner-v2:{salt}:{owner_capsule_id}"
            branch_id = "b2-" + _sha256(material.encode("utf-8"))[:32]
            if not self._branch_id_in_use(connection, branch_id):
                return branch_id
        raise HarnessEventStoreIntegrityError("no unused branch id is left for this owner")

    def stream_branch(self, stream_id: str) -> str | None:
        """The branch a stream is routed to, or None when it lives in the core file."""
        if self._is_branch or not isinstance(stream_id, str):
            return None
        self._sync_branch_routes()
        return self._branch_routes.get(stream_id)

    def stream_branches(self, stream_ids) -> dict[str, str]:
        """Wave 19: the branch each routed stream of `stream_ids` is bound to (routes synced once); others are left out."""
        if self._is_branch:
            return {}
        self._sync_branch_routes()
        routes = self._branch_routes
        result = {stream_id: routes[stream_id] for stream_id in stream_ids if stream_id in routes}
        if result:
            missing = {branch_id for branch_id in result.values() if branch_id not in self._branch_paths}
            if missing:
                mapped = self._mapped_branch_files()
                if mapped:
                    root = self._branch_root()
                    with self._branch_lock:
                        for branch_id, filename in mapped.items():
                            if branch_id not in self._purged_branches:
                                self._branch_paths.setdefault(branch_id, root / filename)
        return result

    def _routes_present(self) -> bool:
        """Wave 19: whether any stream is routed (after catching up with other instances); False for a branch."""
        if self._is_branch:
            return False
        self._sync_branch_routes()
        return bool(self._branch_routes)

    def _store_for_stream(
        self, stream_id: Any, *, sync: bool = True, create: bool = True
    ) -> "HarnessEventStore | None":
        """The store holding this stream. `sync=False` only right after the caller synced (a batch of streams).
        When `create=False`, a stream routed to an unopened, non-purged branch with no database file on disk yet
        returns None instead of creating an empty branch file during a read-only call."""
        if self._is_branch or not isinstance(stream_id, str):
            return self
        if sync:
            self._sync_branch_routes()
        branch_id = self._branch_routes.get(stream_id)
        if branch_id is None:
            return self
        if (
            not create
            and branch_id not in self._branch_stores
            and branch_id not in self._purged_branches
            and self._branch_file_missing(branch_id)
        ):
            return None
        return self._open_branch(branch_id)

    def is_stream_purged(self, stream_id: str) -> bool:
        """Wave 19: whether a stream belonged to a purged branch (its tombstone refuses every bind and append)."""
        if self._is_branch or not isinstance(stream_id, str):
            return False
        self._sync_branch_routes()
        return stream_id in self._purged_streams

    def _store_for_append(self, stream_id: Any, stream_kind: Any, session: Any) -> "HarnessEventStore":
        """A new operation stream of a branch-routed session joins that session's branch before its first event.
        Wave 19: a purged stream, or a new operation stream of a purged session, is refused (never written to core)."""
        store = self._store_for_stream(stream_id)
        if store is not self:
            return store
        if stream_id in self._purged_streams:
            raise HarnessStreamPurgedError("stream belonged to a purged branch")
        if stream_kind != "operation":
            return store
        try:
            session_stream = session_stream_id(session)
        except (TypeError, ValueError):
            return self  # The append itself reports the invalid session.
        if session_stream in self._purged_streams:
            raise HarnessStreamPurgedError("session belonged to a purged branch")
        branch_id = self._branch_routes.get(session_stream)
        if branch_id is None:
            return self
        try:
            self.bind_stream_branch(stream_id, branch_id)
        except ValueError:
            return self  # The append itself reports the invalid stream id.
        return self._store_for_stream(stream_id)

    def _all_stores(
        self, *, only_branch: str | None = None, exclude_only_prefix: str | None = None
    ) -> tuple["HarnessEventStore", ...]:
        if self._is_branch:
            return (self,)
        self._sync_branch_routes()
        if not self._branch_routes and not self._branch_stores:
            return (self,)
        with self._branch_lock:
            branch_ids = sorted((set(self._branch_routes.values()) | set(self._branch_stores))
                                - self._purged_branches)
            if only_branch is not None:
                branch_ids = [only_branch] if only_branch in branch_ids else []
            elif exclude_only_prefix is not None:
                routed_by_branch: dict[str, list[str]] = {}
                for sid, bid in self._branch_routes.items():
                    routed_by_branch.setdefault(bid, []).append(sid)
                branch_ids = [
                    bid for bid in branch_ids
                    if not (
                        routed_by_branch.get(bid)
                        and all(s.startswith(exclude_only_prefix) for s in routed_by_branch[bid])
                    )
                ]
        corrupt = getattr(self, "_corrupt_branches", None)
        if corrupt:
            branch_ids = [bid for bid in branch_ids if bid not in corrupt]
        stores: list[HarnessEventStore] = [self]
        unopened = [branch_id for branch_id in branch_ids if branch_id not in self._branch_stores]
        mapped = self._mapped_branch_files() if unopened else {}
        root = self._branch_root()
        try:
            names = set(os.listdir(root)) if any(key not in mapped for key in unopened) else set()
        except OSError:
            names = set()
        for branch_id in branch_ids:
            if branch_id not in self._branch_stores and not (
                    os.path.lexists(root / mapped[branch_id]) if branch_id in mapped
                    else any(name in names for name in _legacy_branch_file_names(branch_id))):
                continue  # Bound but not written yet.
            try:
                stores.append(self._open_branch(branch_id))
            except HarnessBranchPurgedError:
                continue  # Purged meanwhile: nothing of it is listed.
            except sqlite3.DatabaseError:
                # Isolate one corrupted branch database so healthy branches and
                # the global workflow dispatcher keep running.
                corrupt = getattr(self, "_corrupt_branches", None)
                if corrupt is None:
                    corrupt = set()
                    self._corrupt_branches = corrupt
                corrupt.add(branch_id)
                continue
        return tuple(stores)

    def _routed_revision(self, store: "HarnessEventStore", revision):
        """A revision key for data kept inside a branch file: the caller's core revision plus the branch's own, so a
        rewrite of branch history invalidates it too. None when the branch has no valid revision guard. Wave 19: a
        key that already is a stream revision (stream_history_revision of a branch stream) is kept as it is."""
        if store is self:
            return revision
        if _is_branch_revision(revision):
            return tuple(revision)
        branch_revision = store.context_history_revision()
        if branch_revision is None or revision is None:
            return None
        return (*tuple(revision), "branch", *tuple(branch_revision))

    def stream_history_revision(self, stream_id: str):
        """Wave 19: the history revision guarding one stream's proofs. A core stream has the core revision; a branch
        stream has the core revision folded with its branch file's own, so a change in either invalidates it. None
        when a guard is missing or the stream was purged: nothing may then be reused, and no proof is saved. The
        tombstone is checked before the stream's branch is resolved (a half-purged branch still has its routes)."""
        stream_id = _opaque_id(stream_id, "stream_id")
        if self.is_stream_purged(stream_id):
            return None
        store = self._store_for_stream(stream_id, sync=False, create=False)
        if store is None:
            return None
        core = self.context_history_revision()
        if store is self:
            return core
        return self._routed_revision(store, core)

    def purge_branch(self, branch_id: str) -> dict[str, Any]:
        """Delete one branch's database file (and WAL/SHM/journal) and forget its routes. Irreversible.

        Wave 19: resumable and tombstoned. Under the branch lock (no open, creation or other disposal of the branch)
        and the file's exclusive guard (no live connection to it, in any thread or process): 1) the operations the
        file owns are read, then one transaction commits the disposal manifest (the branch's streams, the exact file
        name and those operations; an authorized intent becomes it) and tombstones every routed stream: from then on
        neither the branch nor any of its streams can be bound, opened or appended to again, the core file included.
        2) The cached branch store is disposed of. 3) The files are unlinked by the recorded name, after checking the
        file belongs to this branch, and db_removed is set. 4) Only then are the route rows deleted. A failure at any
        stage records a later retry time (backoff), and a retry resumes from the manifest. complete_branch_purge()
        marks it complete once the caller's cleanup is done; the row stays as the tombstone."""
        if self._is_branch:
            raise HarnessEventStoreError("only the core event store purges branches")
        branch_id = _branch_id(branch_id)
        if not self._routing_enabled:
            raise HarnessEventStoreError("this event store can't purge branches")
        try:
            return self._purge_branch(branch_id)
        except BaseException:
            try:
                self.defer_branch_purge(branch_id)
            except Exception:
                pass  # The original failure is what the caller needs to see.
            raise

    def _purge_branch(self, branch_id: str) -> dict[str, Any]:
        self._sync_branch_routes()
        with self._branch_io_lock(branch_id):
            status = self.branch_purge_status(branch_id)
            started = status is not None and status["status"] != "authorized"
            filename = None if status is None else status["filename"]
            if filename is None:
                filename = self._mapped_branch_file(branch_id) or self._legacy_branch_file(branch_id)
            path = None if filename is None else self._branch_root() / filename
            with nullcontext() if path is None else self._branch_file_guard(path, exclusive=True):
                operations: list[str] = []
                if not started and path is not None and path.exists():
                    # Read under both locks: no writer can add an operation to the file after this scan.
                    routed = self._routed_streams(branch_id)
                    _identity, streams, _schema = _read_branch_file(path, self.busy_timeout_ms / 1000)
                    operations = sorted({operation for stream, operation in streams.items()
                                         if operation is not None and stream in routed})
                (purged_streams, operations, filename, bound, db_removed, indexes_cleaned,
                 complete) = self._commit_branch_manifest(branch_id, filename, operations)
                with self._branch_lock:
                    self._purged_branches.add(branch_id)  # Routes stay until step 4; the tombstones refuse them.
                    self._purged_streams.update(purged_streams)
                    store = self._branch_stores.pop(branch_id, None)
                    self._branch_paths.pop(branch_id, None)
                if store is not None:
                    store._disposed = True
                    store._invalidate_enum_cache()
                    store.close()
                if not db_removed:
                    self._unlink_branch_files(branch_id, filename, set(purged_streams))
                    self._mark_branch_purge(branch_id, "db_removed")
                    db_removed = True
        if bound:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("DELETE FROM harness_stream_branches WHERE branch_id=?", (branch_id,))
                self._bump_route_generation(connection)
                connection.execute("COMMIT")
            except BaseException:
                self._pending_generation = None
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
            with self._branch_lock:
                for stream_id in [key for key, value in self._branch_routes.items() if value == branch_id]:
                    self._branch_routes.pop(stream_id, None)
            self._settle_route_generation()
        return {"branch_id": branch_id, "purged_streams": purged_streams, "purged_operations": list(operations),
                "filename": filename, "db_removed": db_removed, "indexes_cleaned": indexes_cleaned,
                "complete": complete}

    def _commit_branch_manifest(self, branch_id: str, filename: str | None, operations: list[str]):
        """Wave 19 (purge_branch step 1): commit the disposal manifest and tombstone the branch's routed streams in
        one transaction. An authorized intent (or no row) becomes a fresh manifest; an existing manifest keeps its
        recorded file name and operations and gains any stream bound since."""
        now_ns = time.time_ns()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            bound = [str(row[0]) for row in connection.execute(
                "SELECT stream_id FROM harness_stream_branches WHERE branch_id=? ORDER BY stream_id", (branch_id,))]
            manifest = connection.execute(
                "SELECT streams_json, db_removed, indexes_cleaned, complete, filename, operations_json, status "
                "FROM harness_branch_purges WHERE branch_id=?", (branch_id,)).fetchone()
            mapped = connection.execute("SELECT filename FROM harness_branch_files WHERE branch_id=?",
                                        (branch_id,)).fetchone()
            if mapped is not None:
                filename = str(mapped[0])
            if manifest is None or manifest[6] == "authorized":
                purged_streams = bound
                db_removed = indexes_cleaned = complete = False
                values = (json.dumps(purged_streams, separators=(",", ":")), now_ns, filename,
                          json.dumps(operations, separators=(",", ":")), branch_id)
                if manifest is None:
                    connection.execute(
                        "INSERT INTO harness_branch_purges (streams_json, db_removed, indexes_cleaned, complete, "
                        "updated_at_ns, filename, operations_json, status, branch_id) "
                        "VALUES (?, 0, 0, 0, ?, ?, ?, 'purging', ?)", values)
                else:
                    connection.execute(
                        "UPDATE harness_branch_purges SET streams_json=?, updated_at_ns=?, filename=?, "
                        "operations_json=?, status='purging' WHERE branch_id=?", values)
                changed = True
            else:
                saved = json.loads(manifest[0])
                saved_operations = json.loads(manifest[5] or "[]")
                if (not isinstance(saved, list) or not all(isinstance(item, str) for item in saved)
                        or not isinstance(saved_operations, list)
                        or not all(isinstance(item, str) for item in saved_operations)):
                    raise HarnessEventStoreIntegrityError("branch disposal manifest is unreadable")
                operations = saved_operations
                purged_streams = sorted(set(saved) | set(bound))
                changed = purged_streams != sorted(saved)
                if manifest[4] is not None:
                    filename = str(manifest[4])
                if changed or manifest[4] is None:
                    connection.execute(
                        "UPDATE harness_branch_purges SET streams_json=?, filename=?, updated_at_ns=? "
                        "WHERE branch_id=?",
                        (json.dumps(purged_streams, separators=(",", ":")), filename, now_ns, branch_id))
                db_removed, indexes_cleaned, complete = bool(manifest[1]), bool(manifest[2]), bool(manifest[3])
            connection.execute(
                "INSERT OR IGNORE INTO harness_purged_streams (stream_id, branch_id, purged_at_ms) "
                "SELECT stream_id, branch_id, ? FROM harness_stream_branches WHERE branch_id=?",
                (now_ns // 1_000_000, branch_id))
            if changed:
                self._bump_route_generation(connection)
            connection.execute("COMMIT")
        except BaseException:
            self._pending_generation = None
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        self._settle_route_generation()
        return purged_streams, operations, filename, bound, db_removed, indexes_cleaned, complete

    def copy_branch_database(
        self,
        source_branch_id: str,
        target_branch_id: str,
    ) -> dict[str, Any]:
        """Create an independent SQLite online-backup copy of a branch database under a new branch id."""
        if self._is_branch:
            raise HarnessEventStoreError("only the core event store copies branch databases")
        if not self._routing_enabled:
            raise HarnessEventStoreError("this event store can't route streams to branches")
        source_branch_id = _branch_id(source_branch_id)
        target_branch_id = _branch_id(target_branch_id)
        if source_branch_id == target_branch_id:
            raise ValueError("source and target branch ids must differ")
        self._sync_branch_routes()
        if source_branch_id in self._purged_branches:
            raise HarnessBranchPurgedError("source branch was purged")
        if target_branch_id in self._purged_branches:
            raise HarnessBranchPurgedError("target branch was purged and can't be reopened")
        first, second = sorted((source_branch_id, target_branch_id))
        with self._branch_io_lock(first), self._branch_io_lock(second):
            if self._purge_recorded(source_branch_id):
                raise HarnessBranchPurgedError("source branch was purged")
            if self._purge_recorded(target_branch_id):
                raise HarnessBranchPurgedError("target branch was purged and can't be reopened")
            source_file = self._mapped_branch_file(source_branch_id) or self._legacy_branch_file(source_branch_id)
            if source_file is None:
                return {"copied": False, "source_branch_id": source_branch_id,
                        "target_branch_id": target_branch_id, "reason": "source_unmaterialized"}
            root = self._branch_root()
            source_path = root / source_file
            if not source_path.is_file():
                return {"copied": False, "source_branch_id": source_branch_id,
                        "target_branch_id": target_branch_id, "reason": "source_unmaterialized"}
            if self._mapped_branch_file(target_branch_id) is not None:
                raise HarnessEventStoreError("target branch database already exists")
            target_filename = branch_file_name(target_branch_id)
            target_path = root / target_filename
            if any(os.path.lexists(str(target_path) + suffix) for suffix in _BRANCH_FILE_SUFFIXES):
                raise HarnessEventStoreIntegrityError("target branch database file is already in the way")
            target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.close(os.open(target_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600))
            try:
                source_store = self._open_branch(source_branch_id)
                src_conn = source_store._connect()
                try:
                    dst_conn = sqlite3.connect(
                        f"{target_path.as_uri()}?mode=rw",
                        uri=True,
                        timeout=self.busy_timeout_ms / 1000,
                        isolation_level=None,
                    )
                    try:
                        src_conn.backup(dst_conn)
                        dst_conn.execute("BEGIN IMMEDIATE")
                        dst_conn.execute(
                            "CREATE TABLE IF NOT EXISTS harness_branch_identity ("
                            "singleton INTEGER PRIMARY KEY CHECK(singleton=1), branch_id TEXT NOT NULL)"
                        )
                        dst_conn.execute(
                            "INSERT OR REPLACE INTO harness_branch_identity VALUES (1, ?)",
                            (target_branch_id,),
                        )
                        events_copied = int(
                            dst_conn.execute("SELECT COUNT(*) FROM harness_events").fetchone()[0]
                        )
                        dst_conn.execute("COMMIT")
                    finally:
                        dst_conn.close()
                finally:
                    src_conn.close()
                self._record_branch_file(target_branch_id, target_filename)
            except BaseException:
                self._discard_new_branch_file(target_path)
                raise
            return {
                "copied": True,
                "source_branch_id": source_branch_id,
                "target_branch_id": target_branch_id,
                "target_path": str(target_path),
                "events_copied": events_copied,
            }

    def _unlink_branch_files(self, branch_id: str, filename: str | None, routed: set[str]) -> None:
        """Wave 19 (the caller holds the branch lock and the file's exclusive guard): unlink a purged branch's file
        and sidecars by their recorded name, after checking the file records this branch (or, a Wave 18 raw-id file
        recording none, holds at least one stream and only its streams; or, its own new file, has no schema at all).
        The path is marked disposed first, so no store in this process opens a connection to it again."""
        if filename is None:
            return  # No file was ever created for this branch.
        if filename != branch_file_name(branch_id) and filename not in _legacy_branch_file_names(branch_id):
            raise HarnessEventStoreIntegrityError("recorded branch database file name is invalid")
        root = self._branch_root()
        directories = [root] + ([root / BRANCH_FILE_DIRECTORY_NAME] if "/" in filename else [])
        for directory in directories:
            try:
                mode = directory.lstat().st_mode
            except FileNotFoundError:
                return
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                raise HarnessEventStoreError("branch database root must be a real directory")
        paths = [root / (filename + suffix) for suffix in _BRANCH_FILE_SUFFIXES]
        for item in paths:
            try:
                mode = item.lstat().st_mode
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise HarnessEventStoreError("branch database files must be regular files")
        if paths[0].exists():
            identity, streams, schema = _read_branch_file(paths[0], self.busy_timeout_ms / 1000)
            if identity is not None:
                owned = identity == branch_id
            elif filename == branch_file_name(branch_id):
                owned = not schema  # Created and never initialized: it holds nothing.
            else:
                owned = filename == f"{branch_id}.sqlite3" and bool(streams) and set(streams) <= routed
            if not owned:
                raise HarnessEventStoreIntegrityError("branch database belongs to another branch")
        _DISPOSED_BRANCH_FILES.add(os.fspath(paths[0]))
        for item in paths:
            item.unlink(missing_ok=True)

    def _mark_branch_purge(self, branch_id: str, *columns: str) -> None:
        assignments = ", ".join(f"{column}=1" for column in columns)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(f"UPDATE harness_branch_purges SET {assignments}, updated_at_ns=? WHERE branch_id=?",
                               (time.time_ns(), branch_id))
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def defer_branch_purge(self, branch_id: str, *, now_ms: int | None = None) -> None:
        """Wave 19: record one failed disposal attempt: one more attempt, and no retry before an exponential backoff
        (30 s doubling per failure, at most 30 min), so a stuck branch never starves later disposals."""
        branch_id = _branch_id(branch_id)
        now_ms = time.time_ns() // 1_000_000 if now_ms is None else int(now_ms)
        connection = self._new_connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT attempts FROM harness_branch_purges WHERE branch_id=?",
                                     (branch_id,)).fetchone()
            if row is not None:
                attempts = int(row[0]) + 1
                delay = min(_PURGE_RETRY_BASE_MS * 2 ** min(attempts - 1, 6), _PURGE_RETRY_MAX_MS)
                connection.execute(
                    "UPDATE harness_branch_purges SET attempts=?, next_retry_at_ms=?, updated_at_ns=? "
                    "WHERE branch_id=?", (attempts, now_ms + delay, time.time_ns(), branch_id))
            connection.execute("COMMIT")
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()

    def complete_branch_purge(self, branch_id: str) -> bool:
        """Wave 19: mark a purged branch's disposal complete after the caller cleaned its index rows and workspaces.
        Only when its file and every sidecar are gone and no route row is left (checked under the branch lock and in
        the same transaction); the manifest row stays as the tombstone. False when not done yet (or never purged)."""
        if self._is_branch:
            raise HarnessEventStoreError("only the core event store purges branches")
        branch_id = _branch_id(branch_id)
        status = self.branch_purge_status(branch_id)
        if status is None or not status["db_removed"]:
            return False
        filename = status["filename"]
        if status["complete"]:
            self._remove_branch_guard(filename)
            return True
        with self._branch_io_lock(branch_id):
            if filename is not None and any(os.path.lexists(str(self._branch_root() / filename) + suffix)
                                            for suffix in _BRANCH_FILE_SUFFIXES):
                return False
            connection = self._new_connection()
            try:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("SELECT 1 FROM harness_stream_branches WHERE branch_id=? LIMIT 1",
                                      (branch_id,)).fetchone() is not None:
                    return False
                connection.execute(
                    "UPDATE harness_branch_purges SET indexes_cleaned=1, complete=1, updated_at_ns=? "
                    "WHERE branch_id=? AND db_removed=1", (time.time_ns(), branch_id))
                connection.execute("DELETE FROM harness_branch_files WHERE branch_id=?", (branch_id,))
                connection.execute("COMMIT")
            finally:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                connection.close()
        self._remove_branch_guard(filename)
        return True

    def _remove_branch_guard(self, filename: str | None) -> None:
        """Wave 19: unlink a completed disposal's branch-<digest>.lock (no guard held), so retired branches leave no
        lock file behind. Its file and every sidecar are gone and its tombstone refuses every open, so nothing needs
        the guard again; a file still held open elsewhere (Windows) simply stays."""
        guard_file = None if filename is None else _branch_guard_file(self._branch_root() / filename)
        if guard_file is None:
            return
        try:
            guard_file.unlink()
        except OSError:
            pass

    def branch_purge_status(self, branch_id: str) -> dict[str, Any] | None:
        """Wave 19: one branch's disposal row (an authorized intent, status 'authorized', or a manifest, status
        'purging'), or None when its disposal was never authorized or started."""
        branch_id = _branch_id(branch_id)
        try:
            with closing(self._new_connection()) as connection:
                row = connection.execute(
                    "SELECT streams_json, db_removed, indexes_cleaned, complete, updated_at_ns, filename, "
                    "operations_json, attempts, next_retry_at_ms, status, command_id, capsules_json "
                    "FROM harness_branch_purges WHERE branch_id=?", (branch_id,)).fetchone()
        except sqlite3.OperationalError:
            return None
        if row is None:
            return None
        return {"branch_id": branch_id, "purged_streams": list(json.loads(row[0])), "db_removed": bool(row[1]),
                "indexes_cleaned": bool(row[2]), "complete": bool(row[3]), "updated_at_ns": int(row[4]),
                "filename": None if row[5] is None else str(row[5]),
                "purged_operations": list(json.loads(row[6] or "[]")), "attempts": int(row[7]),
                "next_retry_at_ms": int(row[8]), "status": str(row[9]),
                "command_id": None if row[10] is None else str(row[10]),
                "capsule_ids": list(json.loads(row[11] or "[]"))}

    def authorize_branch_disposal(self, branch_id: str, *, command_id: str, capsule_ids: Sequence[str]) -> bool:
        """Wave 19: persist retire_capsules' authorized disposal intent for one branch before its first lifecycle
        write: the retirement command, the exact capsules it retires and the branch's validated file name (when it
        has one yet). It is not a tombstone; purge_branch turns it into the manifest, and maintenance resumes a
        disposal only from such rows, never from archived lifecycle states alone. An existing row is kept (an exact
        replay, or an earlier authorization). True when this call recorded it."""
        if self._is_branch:
            raise HarnessEventStoreError("only the core event store records branch disposals")
        branch_id = _branch_id(branch_id)
        command_id = _opaque_id(command_id, "command_id")
        capsules = sorted({_opaque_id(item, "capsule_id") for item in capsule_ids})
        if not self._routing_enabled:
            return False  # Nothing is ever routed to a branch from a store that can't route.
        filename = self._mapped_branch_file(branch_id) or self._legacy_branch_file(branch_id)
        connection = self._new_connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            inserted = connection.execute(
                "INSERT OR IGNORE INTO harness_branch_purges (branch_id, streams_json, updated_at_ns, filename, "
                "status, command_id, capsules_json) VALUES (?, '[]', ?, ?, 'authorized', ?, ?)",
                (branch_id, time.time_ns(), filename, command_id,
                 json.dumps(capsules, separators=(",", ":")))).rowcount == 1
            connection.execute("COMMIT")
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()
        return inserted

    def revoke_branch_disposal(self, branch_id: str, *, command_id: str) -> bool:
        """Wave 19: withdraw this command's authorized disposal intent while its disposal has not started (the
        retirement failed before archiving anything). A manifest, or another command's intent, is never removed."""
        if self._is_branch or not self._routing_enabled:
            return False
        connection = self._new_connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            removed = connection.execute(
                "DELETE FROM harness_branch_purges WHERE branch_id=? AND status='authorized' AND command_id=?",
                (_branch_id(branch_id), command_id)).rowcount == 1
            connection.execute("COMMIT")
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()
        return removed

    def incomplete_branch_purges(self, *, now_ms: int | None = None, limit: int = 16) -> list[str]:
        """Wave 19: branches whose disposal was authorized or started, is not complete and is due for a retry
        (next_retry_at_ms has passed), soonest due first, for a resume pass. A failing branch moves back, so it never
        starves the others."""
        if self._is_branch or not self._routing_enabled:
            return []
        now_ms = time.time_ns() // 1_000_000 if now_ms is None else int(now_ms)
        try:
            with closing(self._new_connection()) as connection:
                return [str(row[0]) for row in connection.execute(
                    "SELECT branch_id FROM harness_branch_purges WHERE complete=0 AND next_retry_at_ms<=? "
                    "ORDER BY next_retry_at_ms, updated_at_ns, branch_id LIMIT ?",
                    (now_ms, max(1, min(int(limit), 256))))]
        except sqlite3.OperationalError:
            return []

    def _execution_lock_root(self) -> Path:
        lock_root = self.database_path.parent / "harness-execution-locks"
        lock_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not stat.S_ISDIR(lock_root.lstat().st_mode):
            raise HarnessEventStoreError("execution lock root must be a real directory")
        if os.name != "nt":
            os.chmod(lock_root, 0o700)
        return lock_root

    @contextmanager
    def _execution_lock_guard(self) -> Iterator[Path]:
        """Serialize lock-file creation and deletion to avoid inode races."""

        lock_root = self._execution_lock_root()
        guard_path = lock_root / ".guard"
        if guard_path.exists() or guard_path.is_symlink():
            mode = guard_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise HarnessEventStoreError("execution lock guard must be a regular file")
        descriptor = os.open(guard_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise HarnessEventStoreError("execution lock guard must be a regular file")
            deadline = time.monotonic() + self.busy_timeout_ms / 1000
            while not _try_lock_descriptor(descriptor):
                if time.monotonic() >= deadline:
                    raise HarnessEventStoreError("execution lock guard is busy")
                time.sleep(0.01)
            try:
                yield lock_root
            finally:
                _unlock_descriptor(descriptor)
        finally:
            os.close(descriptor)

    def validate_execution_lease(
        self, lease: HarnessExecutionLease, stream_id: str,
    ) -> HarnessExecutionLease:
        """Validate a borrowed live lease without taking ownership of its lifetime."""
        if not isinstance(lease, HarnessExecutionLease):
            raise TypeError("execution_lease must be a HarnessExecutionLease")
        if lease.stream_id != stream_id:
            raise ValueError("execution lease belongs to a different stream")
        descriptor = lease._descriptor
        if descriptor is None:
            raise ValueError("execution lease is closed")
        with self._execution_lock_guard() as lock_root:
            expected_path = lock_root / (_sha256(stream_id.encode("utf-8")) + ".lock")
            if lease.path != expected_path:
                raise ValueError("execution lease belongs to a different event store")
            try:
                opened = os.fstat(descriptor)
                expected = os.stat(expected_path, follow_symlinks=False)
            except OSError as exc:
                raise ValueError("execution lease descriptor is not live") from exc
            if (opened.st_dev, opened.st_ino) != (expected.st_dev, expected.st_ino):
                raise ValueError("execution lease descriptor differs from its lock file")
        return lease

    def acquire_execution_lease(self, stream_id: str) -> HarnessExecutionLease:
        """Acquire one nonblocking cross-process executor lease for a stream."""

        normalized_stream_id = _opaque_id(stream_id, "stream_id")
        digest = _sha256(normalized_stream_id.encode("utf-8"))
        with self._execution_lock_guard() as lock_root:
            path = lock_root / f"{digest}.lock"
            if path.exists() or path.is_symlink():
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                    raise HarnessEventStoreError("execution lock must be a regular file")
            descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise HarnessEventStoreError("execution lock must be a regular file")
                if not _try_lock_descriptor(descriptor):
                    holder = _holder_note(descriptor)
                    error = HarnessExecutionLeaseUnavailable(
                        "harness stream already has an active executor" + holder
                    )
                    error.holder = holder
                    raise error
                # Refresh the age marker only after this process owns the lease, and name the holder after it.
                holder = _holder_record()
                os.lseek(descriptor, 0, os.SEEK_SET)
                os.write(descriptor, b"\0" + holder)
                os.ftruncate(descriptor, 1 + len(holder))
            except BaseException:
                os.close(descriptor)
                raise
        return HarnessExecutionLease(normalized_stream_id, path, descriptor)

    def probe_execution_leases(self, stream_ids) -> str | None:
        """Source266: the first of these streams that has a live executor, or None. Takes no lease and writes nothing.

        A stream without a lock file has had no holder since cleanup: acquiring creates the file, and cleanup unlinks
        only files it could lock itself, under this guard. An existing file is try-locked and released. The guard is
        taken once for the whole batch, not once per stream; callers keep batches short."""
        names = [(item, _sha256(_opaque_id(item, "stream_id").encode("utf-8"))) for item in stream_ids]
        with self._execution_lock_guard() as lock_root:
            for stream_id, digest in names:
                path = lock_root / f"{digest}.lock"
                try:
                    mode = path.lstat().st_mode
                except FileNotFoundError:
                    continue
                if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                    raise HarnessEventStoreError("execution lock must be a regular file")
                descriptor = os.open(path, os.O_RDWR)
                try:
                    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                        raise HarnessEventStoreError("execution lock must be a regular file")
                    if not _try_lock_descriptor(descriptor):
                        return stream_id
                    _unlock_descriptor(descriptor)
                finally:
                    os.close(descriptor)
        return None

    def cleanup_stale_execution_locks(
        self,
        *,
        stale_after_seconds: int = DEFAULT_HARNESS_STALE_LOCK_SECONDS,
        limit: int = MAX_HARNESS_STALE_LOCK_CLEANUP,
        max_seconds: float | None = None,
    ) -> int:
        """Remove old, currently-unlocked stream lock files in one safe batch."""

        if (
            isinstance(stale_after_seconds, bool)
            or not isinstance(stale_after_seconds, int)
            or stale_after_seconds < 0
            or stale_after_seconds > 10 * 365 * 24 * 60 * 60
        ):
            raise ValueError("stale_after_seconds is outside its allowed range")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HARNESS_STALE_LOCK_CLEANUP
        ):
            raise ValueError("lock cleanup limit is outside its allowed range")
        if max_seconds is not None and (
            isinstance(max_seconds, bool)
            or not isinstance(max_seconds, (int, float))
            or not math.isfinite(max_seconds)
            or max_seconds <= 0
        ):
            raise ValueError("max_seconds must be a positive finite number")
        cutoff_ns = time.time_ns() - stale_after_seconds * 1_000_000_000
        deadline = None if max_seconds is None else time.monotonic() + float(max_seconds)
        removed = 0
        with self._execution_lock_guard() as lock_root:
            examined = 0
            max_examine = min(max(limit * 8, 1024), 16384)
            with os.scandir(lock_root) as entries:
                for entry in entries:
                    if removed >= limit:
                        break
                    if deadline is not None and examined > 0 and time.monotonic() >= deadline:
                        break
                    if deadline is None and examined >= max_examine:
                        break
                    examined += 1
                    name = entry.name
                    if not name.endswith(".lock") or not _HASH.fullmatch(name[:-5]):
                        continue
                    try:
                        entry_stat = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    mode = entry_stat.st_mode
                    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                        raise HarnessEventStoreError("execution lock must be a regular file")
                    if entry_stat.st_mtime_ns > cutoff_ns:
                        continue
                    path = Path(entry.path)
                    try:
                        descriptor = os.open(path, os.O_RDWR)
                    except FileNotFoundError:
                        continue
                    try:
                        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                            raise HarnessEventStoreError(
                                "execution lock must be a regular file"
                            )
                        if not _try_lock_descriptor(descriptor):
                            continue
                        # Windows cannot unlink an open locked file.  The directory
                        # guard prevents a conforming acquirer from reopening this
                        # path between release and removal.
                        _unlock_descriptor(descriptor)
                        os.close(descriptor)
                        descriptor = -1
                        path.unlink()
                        removed += 1
                    finally:
                        if descriptor >= 0:
                            os.close(descriptor)
        return removed

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not stat.S_ISDIR(self.database_path.parent.lstat().st_mode):
            raise HarnessEventStoreError("event database parent must be a real directory")
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)
        if self.database_path.exists() or self.database_path.is_symlink():
            if not stat.S_ISREG(self.database_path.lstat().st_mode):
                raise HarnessEventStoreError("event database must be a regular file")

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Source295: run a group of reads on this thread inside one SQLite read transaction. WAL keeps the snapshot
        from its first read to its end, so an append by another connection can't land between the reads. The store's
        read methods borrow it (their own BEGIN, COMMIT and close leave it open); a write inside is refused. Nested
        calls share the outer snapshot. Wave 18: every open branch store pins its own snapshot alongside. Wave 19: a
        branch store pins lazily: one that a read inside the block actually touches opens and pins its own snapshot on
        first use (on this thread), held until the outermost block exits; an untouched branch opens no connection and
        takes no guard, so a damaged, busy or disposing branch file never affects reads of the core or of others."""
        if self._is_branch or getattr(self._pinned, "frame", None) is not None:
            with self._read_snapshot_here():
                yield
            return
        frame: list[tuple[HarnessEventStore, sqlite3.Connection]] = []
        self._pinned.frame = frame
        try:
            with self._read_snapshot_here():
                yield
        finally:
            self._pinned.frame = None
            for store, connection in reversed(frame):
                store._pinned.connection = None
                try:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                finally:
                    connection.close()

    @contextmanager
    def _read_snapshot_here(self) -> Iterator[None]:
        if getattr(self._pinned, "connection", None) is not None:
            yield
            return
        connection = self._connect()
        if isinstance(connection, _SnapshotConnection):
            yield  # Wave 19: pinned just now by its core's snapshot, which owns and releases it.
            return
        try:
            connection.execute("BEGIN")
            self._pinned.connection = _SnapshotConnection(connection)
            yield
        finally:
            self._pinned.connection = None
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()

    def has_paused_chat_on(self, route) -> bool:
        """A pause survives server restarts. Its terminal receipt releases the old primary."""
        for index, store in enumerate(self._all_stores()):
            if index == 0:
                if store._has_paused_chat_on_here(route):
                    return True
                continue
            try:
                if store._has_paused_chat_on_here(route):
                    return True
            except HarnessBranchPurgedError:
                continue
        return False

    def _has_paused_chat_on_here(self, route) -> bool:
        with closing(self._connect()) as db:
            return db.execute("""
                SELECT 1 FROM harness_streams AS s
                JOIN harness_events AS pause ON pause.stream_id=s.stream_id
                WHERE s.stream_kind='session' AND pause.event_type='model.execution.paused'
                AND NOT EXISTS (SELECT 1 FROM harness_events AS last
                    WHERE last.stream_id=pause.stream_id AND last.correlation_id=pause.correlation_id
                    AND last.sequence>pause.sequence AND last.event_type IN
                    ('model.execution.completed','model.execution.failed','model.execution.cancelled'))
                AND EXISTS (SELECT 1 FROM harness_events AS start
                    WHERE start.stream_id=pause.stream_id AND start.correlation_id=pause.correlation_id
                    AND start.event_type='model.execution.started'
                    AND json_extract(CAST(start.payload_json AS TEXT),'$.provider_id')=?
                    AND json_extract(CAST(start.payload_json AS TEXT),'$.requested_model')=?
                    AND json_extract(CAST(start.payload_json AS TEXT),'$.endpoint_origin')=?)
                LIMIT 1""", (route.provider_id, route.model, route.endpoint_origin)).fetchone() is not None

    def _connect(self) -> sqlite3.Connection:
        pinned = getattr(getattr(self, "_pinned", None), "connection", None)
        if pinned is not None:
            return pinned
        core = None if getattr(self, "_core_ref", None) is None else self._core_ref()
        frame = None if core is None else getattr(core._pinned, "frame", None)
        if frame is None:
            return self._new_connection()
        # Wave 19: first use of this branch inside its core's read_snapshot() on this thread: pin it until that ends.
        connection = self._new_connection()
        try:
            connection.execute("BEGIN")
        except BaseException:
            connection.close()
            raise
        frame.append((self, connection))
        self._pinned.connection = _SnapshotConnection(connection)
        return self._pinned.connection

    def _core_tombstoned(self, stream_ids: Sequence[str] = ()) -> bool:
        """Wave 19 (branch store, its guard held): whether its core file records this branch's disposal manifest, or a
        tombstone for any of these streams, read fresh on the core's held connection. purge_branch commits both
        while it holds the branch file's exclusive guard, so a writer that gets the guard after a purge (in any
        process, even one whose unlink failed and left the file) sees them and stops before touching the file."""
        core = None if self._core_ref is None else self._core_ref()
        if core is None or self._core_branch_id is None or not core._routing_enabled:
            return False
        return core._tombstone_recorded(self._core_branch_id, stream_ids)

    def _tombstone_recorded(self, branch_id: str, stream_ids: Sequence[str] = ()) -> bool:
        """Wave 19 (core store): one indexed read of the disposal manifest and stream tombstones, on the held WAL
        connection (each statement sees the latest commit), or a fresh connection when none is held."""
        sql = f"SELECT 1 FROM harness_branch_purges WHERE branch_id=? AND {_PURGE_TOMBSTONE}"
        if stream_ids:
            sql += (" UNION ALL SELECT 1 FROM harness_purged_streams WHERE stream_id IN ("
                    + ",".join("?" * len(stream_ids)) + ")")
        parameters = (branch_id, *stream_ids)
        try:
            with self._holder_lock:
                holder = self._wal_holder
                if holder is not None:
                    return bool(holder.execute(sql + " LIMIT 1", parameters).fetchall())
            with closing(self._new_connection()) as connection:
                return bool(connection.execute(sql + " LIMIT 1", parameters).fetchall())
        except sqlite3.OperationalError as error:
            if "no such" in str(error):
                return False  # A store without the routing tables never routed anything to a branch.
            raise

    def _new_connection(self, *, check_same_thread: bool = True) -> sqlite3.Connection:
        if sqlite3.sqlite_version_info < MINIMUM_SQLITE_VERSION:
            raise HarnessEventStoreError(
                "SQLite 3.37 or newer is required for the harness event store"
            )
        target, uri, guard = self.database_path, False, None
        if getattr(self, "_is_branch", False):
            # Wave 19: every connection holds the file's shared lifetime guard until it closes, so no disposal unlinks
            # the file beneath it; never a connection to a disposed branch file (checked under the guard), and never
            # one that could create it again. A completed disposal is refused before the guard, so a stale open never
            # recreates its cleaned-up lock file (checked again under the guard).
            if self._disposed or os.fspath(self.database_path) in _DISPOSED_BRANCH_FILES or self._core_tombstoned():
                self._disposed = True
                raise HarnessBranchPurgedError("branch database was disposed of")
            if self._guard_file is not None:
                guard = _acquire_branch_guard(self._guard_file, exclusive=False, timeout_s=self.busy_timeout_ms / 1000)
            try:
                disposed = (self._disposed or os.fspath(self.database_path) in _DISPOSED_BRANCH_FILES
                            or self._core_tombstoned())
            except BaseException:
                if guard is not None:
                    guard.release()
                raise
            if disposed:
                self._disposed = True
                if guard is not None:
                    guard.release()
                # A purge that completed between the pre-check and the guard: drop the lock file this open recreated.
                if self._guard_file is not None and not self.database_path.exists():
                    try:
                        self._guard_file.unlink()
                    except OSError:
                        pass
                raise HarnessBranchPurgedError("branch database was disposed of")
            if not self._may_create:
                target, uri = _existing_file_uri(self.database_path), True
        try:
            connection = sqlite3.connect(
                target,
                timeout=self.busy_timeout_ms / 1000,
                isolation_level=None,
                check_same_thread=check_same_thread,
                uri=uri,
                factory=sqlite3.Connection if guard is None else _GuardedConnection,
            )
        except BaseException:
            if guard is not None:
                guard.release()
            raise
        if guard is not None:
            connection._branch_guard = guard
        try:
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            # Reads never block a commit in WAL. FULL keeps the durability this authority always had.
            # Check journal_mode before writing so routine reads/writes avoid an exclusive lock.
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "wal":
                mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise HarnessEventStoreError("harness database must use WAL journal mode")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute(f"PRAGMA journal_size_limit={WAL_SIZE_LIMIT_BYTES}")
            connection.execute(f"PRAGMA wal_autocheckpoint={_wal_checkpoint_pages()}")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute(f"PRAGMA cache_size={_SQLITE_CACHE_SIZE_KIB}")
            if os.name != "nt":
                connection.execute(f"PRAGMA mmap_size={_SQLITE_POSIX_MMAP_SIZE_BYTES}")
        except BaseException:
            # Ownership reaches the caller only after every setup step succeeds.
            connection.close()
            raise
        return connection

    # Wave 10 (boot): harness_streams_descriptor_cover holds every harness_streams column, so descriptor reads by
    # stream_id never touch a table page. Listed here, an existing schema-v1 database lacking it takes the normal
    # IF NOT EXISTS initialization once (a one-time scan of harness_streams); user_version stays. SQLite's own
    # schema_version still moves, which context_history_revision() ignores for indexes since Wave 11.
    _REQUIRED_SCHEMA_OBJECTS = frozenset({
        ("table", "harness_streams"),
        ("table", "harness_events"),
        ("table", "harness_commands"),
        ("table", "harness_routing_scan"),
        ("table", "harness_verified_prefix"),
        ("table", "harness_history_revision"),
        ("table", "harness_store_identity"),
        ("index", "harness_events_correlation"),
        ("index", "harness_events_stream_type_sequence"),
        ("index", "harness_events_operation_graph_created"),
        ("index", "harness_workflow_creation_time"),
        ("index", "harness_streams_session_kind_stream"),
        ("index", "harness_streams_session_stream"),
        ("index", "harness_streams_operation_stream"),
        ("index", "harness_streams_descriptor_cover"),
        ("trigger", "harness_history_event_update"),
        ("trigger", "harness_history_event_delete"),
        ("trigger", "harness_history_identity_update"),
        ("trigger", "harness_history_stream_delete"),
    })

    def _initialize(self, *, adopt: bool = False) -> None:
        self._has_workflow_dispatch_index = False
        self._has_stream_seq_hash_index = False
        connection = self._connect()
        try:
            user_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if user_version not in (0, HARNESS_STORE_SCHEMA_VERSION):
                raise HarnessEventStoreError("unsupported harness database schema")
            if user_version == HARNESS_STORE_SCHEMA_VERSION:
                existing = {
                    (row[0], row[1])
                    for row in connection.execute(
                        "SELECT type, name FROM sqlite_master "
                        "WHERE type IN ('table', 'index', 'trigger')"
                    ).fetchall()
                }
                self._has_workflow_dispatch_index = (
                    ("index", "harness_events_workflow_dispatch") in existing
                )
                self._has_stream_seq_hash_index = (
                    ("index", "harness_events_stream_seq_hash") in existing
                )
                if self._REQUIRED_SCHEMA_OBJECTS.issubset(existing) and (
                    connection.execute(
                        "SELECT 1 FROM harness_history_revision WHERE singleton=1"
                    ).fetchone()
                    is not None
                ) and (
                    connection.execute(
                        "SELECT 1 FROM harness_store_identity WHERE singleton=1"
                    ).fetchone()
                    is not None
                ):
                    # Keep the lifetime guard through the ownership check. A second
                    # connection here would tear down and reopen the branch WAL.
                    if self._new_identity is not None:
                        self._verify_branch_identity(connection, self._new_identity, adopt=adopt)
                    return
            create_dispatch_idx = (
                user_version == 0
                or self._has_workflow_dispatch_index
                or connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='harness_events'"
                ).fetchone() is None
                or connection.execute(
                    "SELECT COUNT(*) FROM (SELECT 1 FROM harness_events LIMIT 10000)"
                ).fetchone()[0] < 10000
            )
            # Wave 19: a new branch file records its branch id in the transaction that creates its schema, so no file
            # with a schema and no owner is ever left behind by a crash. (_branch_id admits no quote character.)
            identity_sql = "" if self._new_identity is None else (
                "CREATE TABLE IF NOT EXISTS harness_branch_identity ("
                "singleton INTEGER PRIMARY KEY CHECK(singleton=1), branch_id TEXT NOT NULL);"
                f"INSERT OR IGNORE INTO harness_branch_identity VALUES(1, '{self._new_identity}');")
            dispatch_idx_sql = (
                """
                CREATE INDEX IF NOT EXISTS harness_events_workflow_dispatch
                    ON harness_events(event_type, stream_id)
                    WHERE event_type IN ('workflow.run_requested', 'workflow.control');
                CREATE INDEX IF NOT EXISTS harness_events_stream_seq_hash
                    ON harness_events(stream_id, sequence, event_hash);
                """
                if create_dispatch_idx
                else ""
            )
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS harness_streams (
                    stream_id TEXT PRIMARY KEY,
                    stream_kind TEXT NOT NULL CHECK (stream_kind IN ('session','operation')),
                    session_json BLOB NOT NULL,
                    operation_id TEXT,
                    sequence INTEGER NOT NULL DEFAULT 0 CHECK (sequence >= 0),
                    head_hash TEXT,
                    created_at_ns INTEGER NOT NULL,
                    CHECK ((stream_kind='session' AND operation_id IS NULL) OR
                           (stream_kind='operation' AND operation_id IS NOT NULL))
                );
                CREATE TABLE IF NOT EXISTS harness_events (
                    stream_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL CHECK (sequence >= 1),
                    event_id TEXT NOT NULL UNIQUE,
                    schema_version TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at_ns INTEGER NOT NULL,
                    causation_id TEXT,
                    correlation_id TEXT NOT NULL,
                    payload_json BLOB NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    previous_event_hash TEXT,
                    event_hash TEXT NOT NULL UNIQUE,
                    PRIMARY KEY (stream_id, sequence),
                    FOREIGN KEY (stream_id) REFERENCES harness_streams(stream_id)
                );
                CREATE TABLE IF NOT EXISTS harness_commands (
                    command_id TEXT PRIMARY KEY,
                    stream_id TEXT NOT NULL,
                    command_sha256 TEXT NOT NULL,
                    first_sequence INTEGER NOT NULL,
                    last_sequence INTEGER NOT NULL,
                    completed_at_ns INTEGER NOT NULL,
                    FOREIGN KEY (stream_id) REFERENCES harness_streams(stream_id)
                );
                CREATE TABLE IF NOT EXISTS harness_routing_scan (
                    stream_id TEXT PRIMARY KEY,
                    sequence INTEGER NOT NULL CHECK (sequence >= 0),
                    head_hash TEXT,
                    head_at_ns INTEGER NOT NULL,
                    revision TEXT NOT NULL,
                    blockers_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS harness_verified_prefix (
                    stream_id TEXT PRIMARY KEY,
                    last_sequence INTEGER NOT NULL CHECK (last_sequence >= 1),
                    head_hash TEXT NOT NULL,
                    revision TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS harness_events_correlation
                    ON harness_events(stream_id, correlation_id, sequence);
                CREATE INDEX IF NOT EXISTS harness_events_stream_type_sequence
                    ON harness_events(stream_id, event_type, sequence);
                CREATE INDEX IF NOT EXISTS harness_events_operation_graph_created
                    ON harness_events(stream_id)
                    WHERE event_type='operation_graph.created';
                """
                + dispatch_idx_sql
                + """
                CREATE INDEX IF NOT EXISTS harness_workflow_creation_time
                    ON harness_events(occurred_at_ns DESC, stream_id DESC)
                    WHERE event_type='workflow.created' AND sequence=1;
                CREATE INDEX IF NOT EXISTS harness_streams_session_kind_stream
                    ON harness_streams(session_json, stream_kind, stream_id);
                CREATE INDEX IF NOT EXISTS harness_streams_session_stream
                    ON harness_streams(session_json, stream_id);
                CREATE INDEX IF NOT EXISTS harness_streams_operation_stream
                    ON harness_streams(operation_id, stream_id);
                CREATE INDEX IF NOT EXISTS harness_streams_descriptor_cover
                    ON harness_streams(stream_id, stream_kind, operation_id, session_json, sequence, head_hash,
                                       created_at_ns);
                CREATE TABLE IF NOT EXISTS harness_history_revision (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO harness_history_revision VALUES(1,0);
                CREATE TABLE IF NOT EXISTS harness_store_identity (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), store_id TEXT NOT NULL
                );
                INSERT OR IGNORE INTO harness_store_identity VALUES(1, lower(hex(randomblob(16))));
                CREATE TRIGGER IF NOT EXISTS harness_history_event_update
                    AFTER UPDATE ON harness_events BEGIN
                    UPDATE harness_history_revision SET revision=revision+1 WHERE singleton=1; END;
                CREATE TRIGGER IF NOT EXISTS harness_history_event_delete
                    AFTER DELETE ON harness_events BEGIN
                    UPDATE harness_history_revision SET revision=revision+1 WHERE singleton=1; END;
                CREATE TRIGGER IF NOT EXISTS harness_history_identity_update
                    AFTER UPDATE OF stream_kind,session_json,operation_id,created_at_ns ON harness_streams BEGIN
                    UPDATE harness_history_revision SET revision=revision+1 WHERE singleton=1; END;
                CREATE TRIGGER IF NOT EXISTS harness_history_stream_delete
                    AFTER DELETE ON harness_streams BEGIN
                    UPDATE harness_history_revision SET revision=revision+1 WHERE singleton=1; END;
                """
                + identity_sql
                + """
                PRAGMA user_version=1;
                COMMIT;
                """
            )
            user_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if user_version != HARNESS_STORE_SCHEMA_VERSION:
                raise HarnessEventStoreError("unsupported harness database schema")
            if create_dispatch_idx:
                self._has_workflow_dispatch_index = True
                self._has_stream_seq_hash_index = True
            if self._new_identity is not None:
                self._verify_branch_identity(connection, self._new_identity, adopt=adopt)
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def ensure_workflow_dispatch_index(self) -> bool:
        """Create the optional workflow-dispatch partial index off the startup critical path."""
        if self._has_workflow_dispatch_index:
            return False
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS harness_events_workflow_dispatch "
                "ON harness_events(event_type, stream_id) "
                "WHERE event_type IN ('workflow.run_requested', 'workflow.control')"
            )
            connection.execute("COMMIT")
            self._has_workflow_dispatch_index = True
            return True
        except sqlite3.OperationalError:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            return False
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def ensure_stream_seq_hash_index(self) -> bool:
        """Create the covering (stream_id, sequence, event_hash) index off the startup critical path."""
        if self._has_stream_seq_hash_index:
            return False
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS harness_events_stream_seq_hash "
                "ON harness_events(stream_id, sequence, event_hash)"
            )
            connection.execute("COMMIT")
            self._has_stream_seq_hash_index = True
            return True
        except sqlite3.OperationalError:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            return False
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _count_replay(self, command_id: str) -> None:
        kind = re.sub(r"[0-9a-f]{8,}.*$", "", command_id)[:48] or "other"
        with self._replayed_lock:
            if kind in self.replayed_commands or len(self.replayed_commands) < 64:
                self.replayed_commands[kind] = self.replayed_commands.get(kind, 0) + 1

    def append_command(
        self,
        *,
        command_id: str,
        command: Mapping[str, Any],
        stream_id: str,
        stream_kind: str,
        session: SessionIdentity | Mapping[str, Any],
        operation_id: str | None,
        correlation_id: str,
        events: Sequence[HarnessEventSpec | Mapping[str, Any]] | Callable,
        companion: Mapping[str, Any] | None = None,
    ) -> tuple[HarnessEvent, ...]:
        arguments = dict(command_id=command_id, command=command, stream_id=stream_id, stream_kind=stream_kind,
                         session=session, operation_id=operation_id, correlation_id=correlation_id, events=events,
                         companion=companion)
        try:
            return self._append_routed(**arguments)
        except _StreamRoutedElsewhere:
            # Wave 19: another store instance bound the stream to a branch after this one routed it here. The core
            # append saw the binding inside its own write transaction and wrote nothing; route again from fresh state.
            self._sync_branch_routes(force=True)
            return self._append_routed(**arguments)

    def _append_routed(
        self, *, command_id, command, stream_id, stream_kind, session, operation_id, correlation_id, events, companion,
    ) -> tuple[HarnessEvent, ...]:
        if self._routes_present():
            target = self._store_for_append(stream_id, stream_kind, session)
            partner = None if not isinstance(companion, Mapping) else self._store_for_append(
                companion.get("stream_id"), companion.get("stream_kind"), companion.get("session"))
            if target is not self or (partner is not None and partner is not self):
                arguments = dict(command_id=command_id, command=command, stream_id=stream_id,
                                 stream_kind=stream_kind, session=session, operation_id=operation_id,
                                 correlation_id=correlation_id, events=events)
                if partner is None or partner is target:
                    return target._append_here(**arguments, companion=companion)
                # Wave 18: two files share no transaction. The main command commits first, then its companion; each
                # is idempotent by command_id, so a retry after a crash between them completes the pair.
                result = target._append_here(**arguments)
                partner._append_here(**dict(companion))
                return result
        return self._append_here(
            command_id=command_id, command=command, stream_id=stream_id, stream_kind=stream_kind, session=session,
            operation_id=operation_id, correlation_id=correlation_id, events=events, companion=companion)

    def _append_here(
        self,
        *,
        command_id: str,
        command: Mapping[str, Any],
        stream_id: str,
        stream_kind: str,
        session: SessionIdentity | Mapping[str, Any],
        operation_id: str | None,
        correlation_id: str,
        events: Sequence[HarnessEventSpec | Mapping[str, Any]] | Callable,
        companion: Mapping[str, Any] | None = None,
    ) -> tuple[HarnessEvent, ...]:
        connection = self._connect()
        try:
            if self._is_branch and self._core_tombstoned(self._append_streams(stream_id, stream_kind, session,
                                                                              companion)):
                raise HarnessStreamPurgedError("stream belonged to a purged branch")
            connection.execute("BEGIN IMMEDIATE")
            result, replayed = self._append_in_transaction(
                connection, command_id=command_id, command=command, stream_id=stream_id,
                stream_kind=stream_kind, session=session, operation_id=operation_id,
                correlation_id=correlation_id, events=events,
            )
            if companion is not None and not replayed:
                self._append_in_transaction(connection, **companion)
            connection.execute("COMMIT")
            if not replayed:
                self._invalidate_enum_cache()
            else:
                self._count_replay(command_id)
            return result
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _append_streams(stream_id, stream_kind, session, companion) -> tuple[str, ...]:
        """Wave 19: the streams whose tombstones refuse a branch append: its stream (and companion's), and for an
        operation stream its session's. Invalid values are left to the append's own validation."""
        streams: list[str] = []
        for target, kind, owner in ((stream_id, stream_kind, session),
                                    *(() if not isinstance(companion, Mapping) else (
                                        (companion.get("stream_id"), companion.get("stream_kind"),
                                         companion.get("session")),))):
            if isinstance(target, str):
                streams.append(target)
            if kind == "operation":
                try:
                    streams.append(session_stream_id(owner))
                except (TypeError, ValueError):
                    pass
        return tuple(dict.fromkeys(streams))

    def _append_in_transaction(
        self, connection, *, command_id, command, stream_id, stream_kind, session,
        operation_id, correlation_id, events,
    ):
        command_id = _opaque_id(command_id, "command_id")
        stream_id = _opaque_id(stream_id, "stream_id")
        correlation_id = _opaque_id(correlation_id, "correlation_id")
        if stream_kind not in _STREAM_KINDS:
            raise ValueError("unsupported stream_kind")
        normalized_session = _session(session)
        normalized_operation_id = _operation_id(operation_id, stream_kind)
        if not isinstance(command, Mapping):
            raise TypeError("command must be an object")
        command_bytes = _canonical_json(dict(command))
        if len(command_bytes) > MAX_HARNESS_COMMAND_BYTES:
            raise ValueError("command exceeds the harness command limit")
        command_hash = _sha256(command_bytes)
        if self._routing_enabled and not self._is_branch:
            # Wave 19: binds and purges take this same write lock, so a stream bound to a branch by any instance is
            # seen here, and so is the tombstone of a purged stream or (for an operation stream) its purged session.
            if connection.execute("SELECT 1 FROM harness_stream_branches WHERE stream_id=?",
                                  (stream_id,)).fetchone() is not None:
                raise _StreamRoutedElsewhere("stream is bound to a branch database")
            tombstoned = (stream_id,) if stream_kind != "operation" else (
                stream_id, session_stream_id(normalized_session))
            if connection.execute(
                    f"SELECT 1 FROM harness_purged_streams WHERE stream_id IN ({','.join('?' * len(tombstoned))})",
                    tombstoned).fetchone() is not None:
                raise HarnessStreamPurgedError("stream belonged to a purged branch")
        existing = connection.execute(
            "SELECT * FROM harness_commands WHERE command_id=?", (command_id,)
        ).fetchone()
        if existing is not None:
            if existing["stream_id"] != stream_id or existing["command_sha256"] != command_hash:
                raise HarnessCommandConflictError(
                    "command_id was already used with different input"
                )
            result = self._read_range(
                connection,
                stream_id,
                existing["first_sequence"],
                existing["last_sequence"],
            )
            if any(event.correlation_id != correlation_id for event in result):
                raise HarnessCommandConflictError(
                    "command_id was already used with a different correlation"
                )
            return result, True

        if callable(events):
            events = events(connection)
        if isinstance(events, (str, bytes, bytearray)) or not isinstance(events, Sequence):
            raise TypeError("events must be a sequence")
        if not events or len(events) > MAX_HARNESS_EVENTS_PER_COMMAND:
            raise ValueError("events must contain between 1 and 32 entries")
        specs = tuple(
            item if isinstance(item, HarnessEventSpec) else HarnessEventSpec(**dict(item))
            for item in events
        )

        session_json = normalized_session.to_json()
        stream = connection.execute(
            "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
        ).fetchone()
        now_ns = time.time_ns()
        if stream is None:
            if self._routing_enabled and not self._is_branch:
                # Wave 19: a core claim only guards a stream until its first event; from then on it lives here.
                connection.execute("DELETE FROM harness_core_streams WHERE stream_id=?", (stream_id,))
            connection.execute(
                "INSERT INTO harness_streams "
                "(stream_id,stream_kind,session_json,operation_id,sequence,head_hash,created_at_ns) "
                "VALUES (?,?,?,?,0,NULL,?)",
                (
                    stream_id,
                    stream_kind,
                    session_json,
                    normalized_operation_id,
                    now_ns,
                ),
            )
            sequence = 0
            previous_hash = None
            previous_event_id = None
        else:
            if (
                stream["stream_kind"] != stream_kind
                or bytes(stream["session_json"]) != session_json
                or stream["operation_id"] != normalized_operation_id
            ):
                raise HarnessEventStoreIntegrityError(
                    "stream identity does not match its durable authority"
                )
            sequence = int(stream["sequence"])
            previous_hash = stream["head_hash"]
            head = connection.execute(
                "SELECT event_id FROM harness_events WHERE stream_id=? AND sequence=?",
                (stream_id, sequence),
            ).fetchone()
            if sequence and head is None:
                raise HarnessEventStoreIntegrityError(
                    "stream head references a missing event"
                )
            previous_event_id = None if head is None else head["event_id"]

        accepted: list[HarnessEvent] = []
        for spec in specs:
            sequence += 1
            payload, payload_json, payload_hash = _payload(spec.payload, spec.event_type)
            event_id = spec.event_id or f"event-{uuid.uuid4().hex}"
            occurred_at_ns = spec.occurred_at_ns or time.time_ns()
            material = {
                "schema_version": HARNESS_EVENT_SCHEMA_VERSION,
                "event_id": event_id,
                "stream_id": stream_id,
                "stream_kind": stream_kind,
                "sequence": sequence,
                "event_type": spec.event_type,
                "occurred_at_ns": occurred_at_ns,
                "session": normalized_session.as_dict(),
                "operation_id": normalized_operation_id,
                "causation_id": spec.causation_id or previous_event_id,
                "correlation_id": correlation_id,
                "payload": payload,
                "payload_sha256": payload_hash,
                "previous_event_hash": previous_hash,
            }
            event = HarnessEvent(**material, event_hash=_event_hash(material))
            connection.execute(
                "INSERT INTO harness_events "
                "(stream_id,sequence,event_id,schema_version,event_type,occurred_at_ns,"
                "causation_id,correlation_id,payload_json,payload_sha256,"
                "previous_event_hash,event_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    stream_id,
                    sequence,
                    event.event_id,
                    event.schema_version,
                    event.event_type,
                    event.occurred_at_ns,
                    event.causation_id,
                    event.correlation_id,
                    payload_json,
                    event.payload_sha256,
                    event.previous_event_hash,
                    event.event_hash,
                ),
            )
            accepted.append(event)
            previous_hash = event.event_hash
            previous_event_id = event.event_id

        connection.execute(
            "UPDATE harness_streams SET sequence=?,head_hash=? WHERE stream_id=?",
            (sequence, previous_hash, stream_id),
        )
        first_sequence = accepted[0].sequence
        connection.execute(
            "INSERT INTO harness_commands "
            "(command_id,stream_id,command_sha256,first_sequence,last_sequence,completed_at_ns) "
            "VALUES (?,?,?,?,?,?)",
            (
                command_id,
                stream_id,
                command_hash,
                first_sequence,
                sequence,
                time.time_ns(),
            ),
        )
        return tuple(accepted), False

    def _operation_graph_creation_fingerprint(self) -> tuple[int, int]:
        """Use only the partial creation index, on the caller's pinned snapshot."""
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT count(*), coalesce(max(rowid), 0) "
                "FROM harness_events INDEXED BY harness_events_operation_graph_created "
                "WHERE event_type='operation_graph.created'"
            ).fetchone()
            return row[0], row[1]

    def _operation_graph_appends(
        self, previous_max: int, expected_count: int, expected_max: int,
    ) -> list[HarnessStreamDescriptor] | None:
        """Resolve only appended creation rows after the caller verified both history tokens.

        An ambiguous suffix (including an unexpected stream kind) requires a full
        descriptor scan. Repeated creations still count towards the row proof.
        """
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT e.rowid AS creation_rowid, s.* "
                "FROM harness_events e INDEXED BY harness_events_operation_graph_created "
                "CROSS JOIN harness_streams s INDEXED BY harness_streams_descriptor_cover "
                "ON s.stream_id=e.stream_id "
                "WHERE e.event_type='operation_graph.created' AND e.rowid>? "
                "AND s.stream_kind='operation' ORDER BY e.stream_id COLLATE BINARY LIMIT ?",
                (previous_max, expected_count + 1),
            ).fetchall()
        if len(rows) != expected_count or max(row["creation_rowid"] for row in rows) != expected_max:
            return None
        return [self._stream_from_row(row) for row in rows]

    def _read_branch_operation_graphs_readonly(
        self,
        branch_id: str,
        path: Path,
        previous_signature: list[Any] | None = None,
    ) -> tuple[str, list[Any] | None, list[HarnessStreamDescriptor] | None, list[Any] | None]:
        """Fast read-only scan of an unopened branch DB under its shared lifetime guard.

        Avoids attaching read-write WAL holders and execution-lock churn for
        hundreds of dormant branches during cold startup cache construction.
        Returns ``(status, signature, descriptors, stamp)`` where ``status`` is:
        - ``"hit"``: signature matched ``previous_signature``
        - ``"ok"``: verified read-only descriptors returned
        - ``"purged"``: branch tombstone recorded
        - ``"fallback"``: caller should fall back to ``_open_branch``
        """
        if (
            branch_id in self._purged_branches
            or os.fspath(path) in _DISPOSED_BRANCH_FILES
            or self._purge_recorded(branch_id)
        ):
            with self._branch_lock:
                self._purged_branches.add(branch_id)
            return ("purged", None, None, None)

        # Avoid creating hundreds of brand-new lock files inside harness-execution-locks/
        # during cold discovery (which contends on the directory write lock when stale lock
        # files exist). If a guard file already exists, acquire it shared without O_CREAT;
        # if it does not exist, no exclusive disposal holds it, and post-scan generation +
        # file-signature verification still rejects any concurrent purge or write.
        guard: _BranchGuard | None = None
        guard_file = _branch_guard_file(path)
        if guard_file is not None:
            try:
                gfd = os.open(guard_file, os.O_RDWR)
            except FileNotFoundError:
                gfd = -1
            if gfd >= 0:
                try:
                    if not stat.S_ISREG(os.fstat(gfd).st_mode):
                        raise HarnessEventStoreError("branch guard must be a regular file")
                    if os.name == "nt":
                        import msvcrt
                        offset = 1 + random.randrange(_GUARD_SLOTS)
                        os.lseek(gfd, offset, os.SEEK_SET)
                        msvcrt.locking(gfd, msvcrt.LK_NBLCK, 1)
                        guard = _BranchGuard(gfd, offset, 1)
                    else:
                        import fcntl
                        fcntl.flock(gfd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        guard = _BranchGuard(gfd, 0, 0)
                except OSError as error:
                    os.close(gfd)
                    if error.errno in (
                        errno.EACCES,
                        errno.EAGAIN,
                        errno.EWOULDBLOCK,
                        getattr(errno, "EDEADLOCK", errno.EDEADLK),
                    ):
                        return ("fallback", None, None, None)
                    raise
                except BaseException:
                    os.close(gfd)
                    raise

        try:
            if self._purge_recorded(branch_id):
                with self._branch_lock:
                    self._purged_branches.add(branch_id)
                return ("purged", None, None, None)
            try:
                st = path.lstat()
            except FileNotFoundError:
                return ("fallback", None, None, None)
            if not stat.S_ISREG(st.st_mode):
                raise HarnessEventStoreIntegrityError("branch database and WAL must be regular files")
            before_db_sig = [st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]
            wal_path = Path(str(path) + "-wal")
            try:
                wal_st = wal_path.lstat()
            except FileNotFoundError:
                before_wal_sig: list[int] | None = None
            else:
                if not stat.S_ISREG(wal_st.st_mode):
                    raise HarnessEventStoreIntegrityError("branch database and WAL must be regular files")
                before_wal_sig = [wal_st.st_ino, wal_st.st_size, wal_st.st_mtime_ns, wal_st.st_ctime_ns]

            def _final_stamp() -> list[Any]:
                try:
                    post_st = path.lstat()
                except FileNotFoundError:
                    return [branch_id, before_db_sig, before_wal_sig]
                if not stat.S_ISREG(post_st.st_mode):
                    raise HarnessEventStoreIntegrityError("branch database and WAL must be regular files")
                post_db_sig = [post_st.st_ino, post_st.st_size, post_st.st_mtime_ns, post_st.st_ctime_ns]
                try:
                    post_wal_st = wal_path.lstat()
                except FileNotFoundError:
                    post_wal_sig: list[int] | None = None
                else:
                    if not stat.S_ISREG(post_wal_st.st_mode):
                        raise HarnessEventStoreIntegrityError("branch database and WAL must be regular files")
                    post_wal_sig = [post_wal_st.st_ino, post_wal_st.st_size, post_wal_st.st_mtime_ns, post_wal_st.st_ctime_ns]
                # A read-only WAL open may materialize an empty 0-byte -wal file without
                # modifying any database bytes; accept that exact transition, while any
                # real write to DB or WAL preserves the pre-scan stamp so the caller's
                # stability check detects the concurrent change.
                if post_db_sig == before_db_sig and (
                    post_wal_sig == before_wal_sig
                    or (before_wal_sig is None and post_wal_sig is not None and post_wal_sig[1] == 0)
                ):
                    return [branch_id, post_db_sig, post_wal_sig]
                return [branch_id, before_db_sig, before_wal_sig]

            uri = path.as_uri() + "?mode=ro"
            try:
                db = sqlite3.connect(
                    uri,
                    uri=True,
                    timeout=min(self.busy_timeout_ms / 1000.0, 2.0),
                    isolation_level=None,
                )
            except sqlite3.OperationalError as exc:
                code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                if code in (sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY):
                    return ("fallback", None, None, None)
                raise
            db.row_factory = sqlite3.Row
            status = "fallback"
            signature: list[Any] | None = None
            descriptors: list[HarnessStreamDescriptor] | None = None
            try:
                db.execute("BEGIN")
                user_version = int(db.execute("PRAGMA user_version").fetchone()[0])
                if user_version != HARNESS_STORE_SCHEMA_VERSION:
                    return ("fallback", None, None, None)
                try:
                    id_row = db.execute(
                        "SELECT branch_id FROM harness_branch_identity WHERE singleton=1"
                    ).fetchone()
                except sqlite3.OperationalError as exc:
                    if "no such table" in str(exc):
                        return ("fallback", None, None, None)
                    raise
                if id_row is None:
                    return ("fallback", None, None, None)
                if id_row[0] != branch_id:
                    raise HarnessEventStoreIntegrityError("branch database belongs to another branch")

                token: tuple[str, int, int, int] | None = None
                if self._history_guards_intact(db):
                    schema = _history_schema_digest(db)
                    rev = db.execute(
                        "SELECT revision FROM harness_history_revision WHERE singleton=1"
                    ).fetchone()
                    try:
                        sid = db.execute(
                            "SELECT store_id FROM harness_store_identity WHERE singleton=1"
                        ).fetchone()
                    except sqlite3.OperationalError:
                        sid = None
                    if (
                        rev is not None
                        and sid is not None
                        and isinstance(sid[0], str)
                        and sid[0]
                    ):
                        token = (sid[0], st.st_ino, schema, rev[0])

                try:
                    fp = db.execute(
                        "SELECT count(*), coalesce(max(rowid), 0) "
                        "FROM harness_events INDEXED BY harness_events_operation_graph_created "
                        "WHERE event_type='operation_graph.created'"
                    ).fetchone()
                except sqlite3.OperationalError as exc:
                    if "no such index" in str(exc) or "no such table" in str(exc):
                        return ("fallback", None, None, None)
                    raise

                signature = None if token is None else [*token, int(fp[0]), int(fp[1])]
                if (
                    signature is not None
                    and previous_signature is not None
                    and signature == previous_signature
                ):
                    status = "hit"
                elif int(fp[0]) == 0:
                    status = "ok"
                    descriptors = []
                else:
                    try:
                        rows = db.execute(
                            "SELECT s.stream_id, s.stream_kind, s.session_json, s.operation_id, "
                            "s.sequence, s.head_hash, s.created_at_ns "
                            "FROM harness_events e INDEXED BY harness_events_operation_graph_created "
                            "CROSS JOIN harness_streams s INDEXED BY harness_streams_descriptor_cover "
                            "ON s.stream_id = e.stream_id "
                            "WHERE e.event_type='operation_graph.created' AND s.stream_kind='operation' "
                            "GROUP BY e.stream_id COLLATE BINARY "
                            "ORDER BY e.stream_id COLLATE BINARY ASC"
                        ).fetchall()
                    except sqlite3.OperationalError as exc:
                        if "no such index" in str(exc) or "no such table" in str(exc):
                            return ("fallback", None, None, None)
                        raise
                    status = "ok"
                    descriptors = [self._stream_from_row(row) for row in rows]
            except sqlite3.OperationalError as exc:
                code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                msg = str(exc).lower()
                if (
                    code in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN)
                    or "readonly" in msg
                    or "unable to open" in msg
                ):
                    return ("fallback", None, None, None)
                raise
            finally:
                if db.in_transaction:
                    try:
                        db.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                db.close()
            return (status, signature, descriptors, _final_stamp())
        finally:
            if guard is not None:
                guard.release()

    def context_history_revision(self):
        """Rebuildable invalidation token for verified append-only source prefixes.

        Updates/deletes made through other SQLite clients also fire the triggers.
        A missing guard disables reuse; database replacement/schema changes also
        invalidate proofs. Ordinary appends still require verified suffix reads.

        Wave 11: the schema element is a digest of the tables and triggers only, not PRAGMA schema_version, which
        SQLite bumps on every DDL. An additive CREATE/DROP INDEX once wiped every verified prefix, routing scan,
        agent-graph checkpoint proof and terminal summary at once; a table or trigger change still invalidates them.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            return self._history_revision_on(connection)
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def _history_revision_on(self, connection):
        """context_history_revision() read on the caller's connection, inside the caller's transaction (Wave 19: a
        proof write checks it under its own write lock)."""
        identity = self.database_path.stat()
        # Wave 19: the trigger check and the schema digest change only with DDL, which moves PRAGMA schema_version;
        # they are cached per file (inode) and schema version, so a warm revision read is two indexed selects.
        version = int(connection.execute("PRAGMA schema_version").fetchone()[0])
        cached = self._schema_guard
        if cached is not None and cached[:2] == (identity.st_ino, version):
            guarded, schema = cached[2], cached[3]
        else:
            guarded, schema = self._history_guards_intact(connection), None
            if guarded:
                schema = _history_schema_digest(connection)
            self._schema_guard = (identity.st_ino, version, guarded, schema)
        if not guarded:
            return None
        revision = connection.execute(
            "SELECT revision FROM harness_history_revision WHERE singleton=1").fetchone()
        try:
            store_identity = connection.execute(
                "SELECT store_id FROM harness_store_identity WHERE singleton=1").fetchone()
        except sqlite3.OperationalError:
            return None
        if (
            revision is None
            or store_identity is None
            or not isinstance(store_identity[0], str)
            or not store_identity[0]
        ):
            return None
        # Use durable store_id + st_ino instead of volatile st_dev so verified
        # prefixes survive WSL2 VHD remounts while still invalidating on file replacement.
        return (store_identity[0], identity.st_ino, schema, revision[0])

    @staticmethod
    def _history_guards_intact(connection) -> bool:
        """Whether all four history revision triggers exist exactly as this store creates them."""
        guards = dict(connection.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' "
            "AND name IN ('harness_history_event_update','harness_history_event_delete',"
            "'harness_history_identity_update','harness_history_stream_delete')"))
        expected = {
            'harness_history_event_update': 'AFTER UPDATE ON harness_events',
            'harness_history_event_delete': 'AFTER DELETE ON harness_events',
            'harness_history_identity_update': 'AFTER UPDATE OF stream_kind,session_json,operation_id,created_at_ns ON harness_streams',
            'harness_history_stream_delete': 'AFTER DELETE ON harness_streams',
        }
        for name, action in expected.items():
            sql = ('CREATE TRIGGER ' + name + ' ' + action + ' BEGIN '
                'UPDATE harness_history_revision SET revision=revision+1 WHERE singleton=1; END')
            actual = guards.get(name, '').replace('IF NOT EXISTS ', '')
            if ' '.join(actual.split()) != sql:
                return False
        return True

    def read_stream(
        self,
        stream_id: str,
        *,
        limit: int | None = None,
        cancellation: threading.Event | None = None,
    ) -> tuple[HarnessEvent, ...]:
        """Read and verify one complete stream through bounded database pages.

        ``limit`` remains an explicit fail-closed caller bound.  Omitting it
        performs complete lifetime replay with each SQLite fetch capped at the
        canonical replay page size, so a healthy stream never becomes
        unreadable merely because it crossed 10,000 events.

        ``cancellation``, when given and set, stops the read cooperatively
        (before SQL, inside SQLite via a progress handler, between fetch pages
        and during decoding) with ``HarnessStreamReadCancelled``.
        """

        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.read_stream(stream_id, limit=limit, cancellation=cancellation)
        stream_id = _opaque_id(stream_id, "stream_id")
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                raise ValueError("limit must be a positive integer or null")
            if limit > MAX_HARNESS_REPLAY_EVENTS:
                raise ValueError("limit exceeds the harness replay bound")

        def check_cancelled() -> None:
            if cancellation is not None and cancellation.is_set():
                raise HarnessStreamReadCancelled("stream read cancelled")

        if store is None:
            check_cancelled()
            return ()

        check_cancelled()
        connection = self._connect()
        try:
            if cancellation is not None:
                connection.set_progress_handler(
                    lambda: 1 if cancellation.is_set() else 0, 1000
                )
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
            ).fetchone()
            if stream is None:
                connection.execute("COMMIT")
                return ()
            if limit is None:
                cursor = connection.execute(
                    "SELECT * FROM harness_events WHERE stream_id=? ORDER BY sequence",
                    (stream_id,),
                )
                rows: list[sqlite3.Row] = []
                while True:
                    page = cursor.fetchmany(MAX_HARNESS_REPLAY_EVENTS)
                    if not page:
                        break
                    rows.extend(page)
                    check_cancelled()
            else:
                rows = connection.execute(
                    "SELECT * FROM harness_events WHERE stream_id=? "
                    "ORDER BY sequence LIMIT ?",
                    (stream_id, limit + 1),
                ).fetchall()
                if len(rows) > limit:
                    raise HarnessEventStoreError(
                        "stream exceeds the requested replay bound"
                    )
            # All rows and the head belong to the same captured SQLite snapshot.
            # Release its read lock before CPU-heavy JSON/hash verification so
            # a long history read does not prevent another owner committing.
            connection.execute("COMMIT")
            events = self._events_from_rows(stream, rows, cancellation=cancellation)
            check_cancelled()
            previous_hash: str | None = None
            for expected_sequence, event in enumerate(events, 1):
                if event.sequence != expected_sequence:
                    raise HarnessEventStoreIntegrityError("event sequence gap")
                if event.previous_event_hash != previous_hash:
                    raise HarnessEventStoreIntegrityError(
                        "event hash-chain discontinuity"
                    )
                previous_hash = event.event_hash
            if (
                int(stream["sequence"]) != len(events)
                or stream["head_hash"] != previous_hash
            ):
                raise HarnessEventStoreIntegrityError(
                    "stream head does not match event chain"
                )
            return events
        except BaseException as exc:
            if cancellation is not None:
                # Clear first so the rollback itself cannot be interrupted.
                connection.set_progress_handler(None, 0)
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            if (
                cancellation is not None
                and isinstance(exc, sqlite3.OperationalError)
                and "interrupted" in str(exc).lower()
                and cancellation.is_set()
            ):
                raise HarnessStreamReadCancelled("stream read cancelled") from exc
            raise
        finally:
            if cancellation is not None:
                connection.set_progress_handler(None, 0)
            connection.close()

    @staticmethod
    def _stream_from_row(row: sqlite3.Row) -> HarnessStreamDescriptor:
        try:
            session_payload = loads_bounded_json(
                bytes(row["session_json"]), max_bytes=16 * 1024
            )
            return HarnessStreamDescriptor(
                stream_id=row["stream_id"],
                stream_kind=row["stream_kind"],
                session=SessionIdentity(**session_payload),
                operation_id=row["operation_id"],
                sequence=int(row["sequence"]),
                head_hash=row["head_hash"],
                created_at_ns=int(row["created_at_ns"]),
            )
        except (KeyError, TypeError, ValueError, UnicodeError) as exc:
            if isinstance(exc, HarnessEventStoreIntegrityError):
                raise
            raise HarnessEventStoreIntegrityError(
                "stored harness stream descriptor is invalid"
            ) from exc

    def _enum_file_stamp(self) -> tuple[int, int, int, int, int, int, int] | None:
        """Lightweight stat stamp for branch SQLite + WAL so unchanged branches skip SQLite open/flock/pragma."""
        if self._disposed or os.fspath(self.database_path) in _DISPOSED_BRANCH_FILES:
            return None
        try:
            st = os.stat(self.database_path)
        except OSError:
            return None
        try:
            wst = os.stat(f"{self.database_path}-wal")
            wal_mtime_ns, wal_size = wst.st_mtime_ns, wst.st_size
        except OSError:
            wal_mtime_ns, wal_size = 0, 0
        return (st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, wal_mtime_ns, wal_size, self._local_write_seq)

    def _invalidate_enum_cache(self) -> None:
        with self._enum_cache_lock:
            self._local_write_seq += 1
            self._enum_cache_stamp = None
            self._enum_cache.clear()

    def _enumerate_streams_branch_cached(
        self,
        *,
        after_stream_id: str | None = None,
        at_or_after_stream_id: str | None = None,
        stream_kind: str | None = None,
        operation_id: str | None = None,
        session: SessionIdentity | Mapping[str, Any] | None = None,
        required_event_type: str | None = None,
        required_event_types: tuple[str, ...] | None = None,
        limit: int = MAX_HARNESS_STREAM_DIRECTORY_PAGE,
    ) -> tuple[HarnessStreamDescriptor, ...]:
        if operation_id is not None:
            return self._enumerate_streams_here(
                after_stream_id=after_stream_id, at_or_after_stream_id=at_or_after_stream_id,
                stream_kind=stream_kind, operation_id=operation_id, session=session,
                required_event_type=required_event_type, required_event_types=required_event_types, limit=limit,
            )
        # Validate cursors/bounds identically to _enumerate_streams_here before consulting the cache.
        cursor = None if after_stream_id is None else _opaque_id(after_stream_id, "after_stream_id")
        if at_or_after_stream_id is not None:
            if cursor is not None:
                raise ValueError("stream cursors are mutually exclusive")
            cursor = _opaque_id(at_or_after_stream_id, "at_or_after_stream_id")
        if stream_kind is not None and stream_kind not in _STREAM_KINDS:
            raise ValueError("unsupported stream_kind")
        session_json = None if session is None else _session(session).to_json()
        event_type = None if required_event_type is None else _event_type(required_event_type)
        if required_event_types is not None:
            if event_type is not None:
                raise ValueError("event-type filters are mutually exclusive")
            if not isinstance(required_event_types, tuple) or not 1 <= len(required_event_types) <= 8:
                raise ValueError("required_event_types must contain between 1 and 8 event types")
            required_event_types = tuple(_event_type(value) for value in required_event_types)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_HARNESS_STREAM_DIRECTORY_PAGE:
            raise ValueError("stream enumeration limit is invalid")

        stamp = self._enum_file_stamp()
        cache_key = ("s", stream_kind, session_json, event_type, required_event_types)
        if stamp is not None:
            with self._enum_cache_lock:
                if self._enum_cache_stamp == stamp and cache_key in self._enum_cache:
                    cached = self._enum_cache[cache_key]
                    if cursor is None:
                        return cached[:limit]
                    if at_or_after_stream_id is not None:
                        return tuple(d for d in cached if d.stream_id >= cursor)[:limit]
                    return tuple(d for d in cached if d.stream_id > cursor)[:limit]

        full_page = self._enumerate_streams_here(
            after_stream_id=None, at_or_after_stream_id=None, stream_kind=stream_kind,
            operation_id=None, session=session, required_event_type=required_event_type,
            required_event_types=required_event_types, limit=MAX_HARNESS_STREAM_DIRECTORY_PAGE,
        )
        if len(full_page) < MAX_HARNESS_STREAM_DIRECTORY_PAGE:
            stamp_after = self._enum_file_stamp()
            if stamp is not None and stamp_after == stamp:
                with self._enum_cache_lock:
                    if self._enum_cache_stamp != stamp:
                        self._enum_cache.clear()
                        self._enum_cache_stamp = stamp
                    self._enum_cache[cache_key] = full_page
            if cursor is None:
                return full_page[:limit]
            if at_or_after_stream_id is not None:
                return tuple(d for d in full_page if d.stream_id >= cursor)[:limit]
            return tuple(d for d in full_page if d.stream_id > cursor)[:limit]
        return self._enumerate_streams_here(
            after_stream_id=after_stream_id, at_or_after_stream_id=at_or_after_stream_id,
            stream_kind=stream_kind, operation_id=None, session=session,
            required_event_type=required_event_type, required_event_types=required_event_types, limit=limit,
        )

    def enumerate_streams(
        self,
        *,
        core_only: bool = False,
        after_stream_id: str | None = None,
        at_or_after_stream_id: str | None = None,
        stream_kind: str | None = None,
        operation_id: str | None = None,
        session: SessionIdentity | Mapping[str, Any] | None = None,
        required_event_type: str | None = None,
        required_event_types: tuple[str, ...] | None = None,
        limit: int = MAX_HARNESS_STREAM_DIRECTORY_PAGE,
    ) -> tuple[HarnessStreamDescriptor, ...]:
        """Return one deterministic keyset page of restartable stream records.

        Wave 18: with branch files, each file gives its own page for the same cursor and the pages merge in
        stream_id order; the first ``limit`` of the merge is the page over all files."""
        arguments = dict(after_stream_id=after_stream_id, at_or_after_stream_id=at_or_after_stream_id,
                         stream_kind=stream_kind, operation_id=operation_id, session=session,
                         required_event_type=required_event_type, required_event_types=required_event_types,
                         limit=limit)
        if core_only:
            return self._enumerate_streams_here(**arguments)
        stores = self._all_stores(
            exclude_only_prefix="session/" if stream_kind == "operation" else None
        )
        if len(stores) == 1:
            return self._enumerate_streams_here(**arguments)
        merged: dict[str, HarnessStreamDescriptor] = {}
        for index, store in enumerate(stores):
            if index == 0:
                page = self._enumerate_streams_here(**arguments)
            else:
                try:
                    if isinstance(store, HarnessEventStore):
                        page = store._enumerate_streams_branch_cached(**arguments)
                    else:
                        page = store._enumerate_streams_here(**arguments)
                except HarnessBranchPurgedError:
                    continue
            for descriptor in page:
                merged.setdefault(descriptor.stream_id, descriptor)
        return tuple(merged[key] for key in sorted(merged))[:limit]

    def _enumerate_streams_here(
        self,
        *,
        after_stream_id: str | None = None,
        at_or_after_stream_id: str | None = None,
        stream_kind: str | None = None,
        operation_id: str | None = None,
        session: SessionIdentity | Mapping[str, Any] | None = None,
        required_event_type: str | None = None,
        required_event_types: tuple[str, ...] | None = None,
        limit: int = MAX_HARNESS_STREAM_DIRECTORY_PAGE,
    ) -> tuple[HarnessStreamDescriptor, ...]:

        cursor = (
            None
            if after_stream_id is None
            else _opaque_id(after_stream_id, "after_stream_id")
        )
        if at_or_after_stream_id is not None:
            if cursor is not None:
                raise ValueError("stream cursors are mutually exclusive")
            cursor = _opaque_id(at_or_after_stream_id, "at_or_after_stream_id")
        if stream_kind is not None and stream_kind not in _STREAM_KINDS:
            raise ValueError("unsupported stream_kind")
        if operation_id is not None:
            operation_id = _opaque_id(operation_id, "operation_id")
            if stream_kind == "session":
                raise ValueError("operation_id cannot select a session stream")
        session_json = None if session is None else _session(session).to_json()
        event_type = (
            None if required_event_type is None else _event_type(required_event_type)
        )
        if required_event_types is not None:
            if event_type is not None:
                raise ValueError("event-type filters are mutually exclusive")
            if not isinstance(required_event_types, tuple) or not 1 <= len(required_event_types) <= 8:
                raise ValueError("required_event_types must contain between 1 and 8 event types")
            required_event_types = tuple(_event_type(value) for value in required_event_types)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HARNESS_STREAM_DIRECTORY_PAGE
        ):
            raise ValueError("stream enumeration limit is invalid")
        clauses: list[str] = []
        parameters: list[str | int | bytes] = []
        if cursor is not None:
            clauses.append("s.stream_id COLLATE BINARY >= ?" if at_or_after_stream_id is not None
                           else "s.stream_id COLLATE BINARY > ?")
            parameters.append(cursor)
        if stream_kind is not None:
            clauses.append("s.stream_kind = ?")
            parameters.append(stream_kind)
        if operation_id is not None:
            clauses.append("s.operation_id = ?")
            parameters.append(operation_id)
        if session_json is not None:
            clauses.append("s.session_json = ?")
            parameters.append(session_json)
        if event_type is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM harness_events e "
                "WHERE e.stream_id=s.stream_id AND e.event_type=?)"
            )
            parameters.append(event_type)
        if required_event_types is not None:
            clauses.append("EXISTS (SELECT 1 FROM harness_events e WHERE e.stream_id=s.stream_id "
                           "AND e.event_type IN (" + ",".join("?" for _ in required_event_types) + "))")
            parameters.extend(required_event_types)
        where = "" if not clauses else " WHERE " + " AND ".join(clauses)
        parameters.append(limit)
        connection = self._connect()
        try:
            if (
                event_type == "operation_graph.created"
                and required_event_types is None
                and operation_id is None
                and session_json is None
            ):
                # OW34: drive operation-graph restart discovery from the partial
                # index instead of scanning every harness stream and doing a
                # correlated probe into harness_events per stream.
                fast_params: list[str | int | bytes] = []
                cursor_clause = ""
                if cursor is not None:
                    cursor_clause = (
                        " AND e.stream_id COLLATE BINARY >= ?"
                        if at_or_after_stream_id is not None
                        else " AND e.stream_id COLLATE BINARY > ?"
                    )
                    fast_params.append(cursor)
                kind_clause = ""
                if stream_kind is not None:
                    kind_clause = " AND s.stream_kind = ?"
                    fast_params.append(stream_kind)
                fast_params.append(limit)
                # A flat join grouped in index order streams pages straight off
                # the partial index; the former DISTINCT subquery made SQLite
                # sort every remaining graph stream for each page (temp B-tree).
                # Wave 10 (boot): each descriptor comes from the covering index,
                # never from a harness_streams table page. Without it, a cold
                # restart paid one random table read per graph stream (19.8 s).
                rows = connection.execute(
                    "SELECT s.stream_id, s.stream_kind, s.session_json, s.operation_id, "
                    "s.sequence, s.head_hash, s.created_at_ns "
                    "FROM harness_events e INDEXED BY harness_events_operation_graph_created "
                    "CROSS JOIN harness_streams s INDEXED BY harness_streams_descriptor_cover "
                    "ON s.stream_id = e.stream_id "
                    "WHERE e.event_type='operation_graph.created'"
                    + cursor_clause
                    + kind_clause
                    + " GROUP BY e.stream_id COLLATE BINARY"
                    " ORDER BY e.stream_id COLLATE BINARY ASC LIMIT ?",
                    fast_params,
                ).fetchall()
            elif (
                self._has_workflow_dispatch_index
                and event_type in ("workflow.run_requested", "workflow.control")
                and required_event_types is None
                and operation_id is None
            ):
                fast_params = [event_type]
                cursor_clause = ""
                if cursor is not None:
                    cursor_clause = (
                        " AND e.stream_id COLLATE BINARY >= ?"
                        if at_or_after_stream_id is not None
                        else " AND e.stream_id COLLATE BINARY > ?"
                    )
                    fast_params.append(cursor)
                stream_clauses: list[str] = []
                if stream_kind is not None:
                    stream_clauses.append("s.stream_kind = ?")
                    fast_params.append(stream_kind)
                if session_json is not None:
                    stream_clauses.append("s.session_json = ?")
                    fast_params.append(session_json)
                stream_where = "" if not stream_clauses else " WHERE " + " AND ".join(stream_clauses)
                fast_params.append(limit)
                rows = connection.execute(
                    "SELECT s.* FROM ("
                    "SELECT DISTINCT e.stream_id "
                    "FROM harness_events e INDEXED BY harness_events_workflow_dispatch "
                    "WHERE e.event_type IN ('workflow.run_requested', 'workflow.control') "
                    "AND e.event_type=?"
                    + cursor_clause
                    + " ORDER BY e.stream_id COLLATE BINARY ASC"
                    ") m CROSS JOIN harness_streams s ON s.stream_id = m.stream_id"
                    + stream_where
                    + " ORDER BY m.stream_id COLLATE BINARY ASC LIMIT ?",
                    fast_params,
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT s.* FROM harness_streams s"
                    + where
                    + " ORDER BY s.stream_id COLLATE BINARY ASC LIMIT ?",
                    parameters,
                ).fetchall()
        finally:
            connection.close()
        return tuple(self._stream_from_row(row) for row in rows)

    def _enumerate_workflow_creations_branch_cached(
        self, *, session: SessionIdentity, before: tuple[int, str] | None = None,
        limit: int = 32,
    ) -> tuple[tuple[HarnessStreamDescriptor, int], ...]:
        session_json = _session(session).to_json()
        if type(limit) is not int or not 1 <= limit <= MAX_HARNESS_STREAM_DIRECTORY_PAGE:
            raise ValueError("workflow creation page limit is invalid")
        before_key: tuple[int, str] | None = None
        if before is not None:
            if not isinstance(before, tuple) or len(before) != 2:
                raise ValueError("workflow creation cursor is invalid")
            stamp_ns = _positive_ns(before[0], "creation cursor time")
            if stamp_ns > 9223372036854775807:
                raise ValueError("workflow creation cursor time exceeds SQLite bound")
            before_key = (stamp_ns, _opaque_id(before[1], "creation cursor stream"))

        stamp = self._enum_file_stamp()
        cache_key = ("wfc", session_json)
        if stamp is not None:
            with self._enum_cache_lock:
                if self._enum_cache_stamp == stamp and cache_key in self._enum_cache:
                    cached = self._enum_cache[cache_key]
                    if before_key is None:
                        return cached[:limit]
                    return tuple(item for item in cached if (item[1], item[0].stream_id) < before_key)[:limit]

        full_page = self._enumerate_workflow_creations_here(
            session=session, before=None, limit=MAX_HARNESS_STREAM_DIRECTORY_PAGE,
        )
        if len(full_page) < MAX_HARNESS_STREAM_DIRECTORY_PAGE:
            stamp_after = self._enum_file_stamp()
            if stamp is not None and stamp_after == stamp:
                with self._enum_cache_lock:
                    if self._enum_cache_stamp != stamp:
                        self._enum_cache.clear()
                        self._enum_cache_stamp = stamp
                    self._enum_cache[cache_key] = full_page
            if before_key is None:
                return full_page[:limit]
            return tuple(item for item in full_page if (item[1], item[0].stream_id) < before_key)[:limit]
        return self._enumerate_workflow_creations_here(session=session, before=before, limit=limit)

    def enumerate_workflow_creations(
        self, *, session: SessionIdentity, before: tuple[int, str] | None = None,
        limit: int = 32, only_branch: str | None = None,
    ) -> tuple[tuple[HarnessStreamDescriptor, int], ...]:
        """Newest workflow creations, using the durable event-time keyset index.

        These are discovery records. Callers must verify each creation event and
        its artifact before exposing workflow identity or content.
        """
        stores = self._all_stores(only_branch=only_branch, exclude_only_prefix="session/")
        if len(stores) > 1:
            merged: dict[str, tuple[HarnessStreamDescriptor, int]] = {}
            for index, store in enumerate(stores):
                if index == 0:
                    page = self._enumerate_workflow_creations_here(session=session, before=before, limit=limit)
                else:
                    try:
                        if isinstance(store, HarnessEventStore):
                            page = store._enumerate_workflow_creations_branch_cached(session=session, before=before, limit=limit)
                        else:
                            page = store._enumerate_workflow_creations_here(session=session, before=before, limit=limit)
                    except HarnessBranchPurgedError:
                        continue
                for descriptor, created_at_ns in page:
                    merged.setdefault(descriptor.stream_id, (descriptor, created_at_ns))
            ordered = sorted(merged.values(), key=lambda item: (item[1], item[0].stream_id), reverse=True)
            return tuple(ordered[:limit])
        return self._enumerate_workflow_creations_here(session=session, before=before, limit=limit)

    def _enumerate_workflow_creations_here(
        self, *, session: SessionIdentity, before: tuple[int, str] | None = None,
        limit: int = 32,
    ) -> tuple[tuple[HarnessStreamDescriptor, int], ...]:
        session_json = _session(session).to_json()
        if type(limit) is not int or not 1 <= limit <= MAX_HARNESS_STREAM_DIRECTORY_PAGE:
            raise ValueError("workflow creation page limit is invalid")
        parameters: list[Any] = [session_json]
        keyset = ""
        if before is not None:
            if not isinstance(before, tuple) or len(before) != 2:
                raise ValueError("workflow creation cursor is invalid")
            stamp = _positive_ns(before[0], "creation cursor time")
            if stamp > 9223372036854775807:
                raise ValueError("workflow creation cursor time exceeds SQLite bound")
            stream_id = _opaque_id(before[1], "creation cursor stream")
            keyset = " AND (e.occurred_at_ns,e.stream_id) < (?,?)"
            parameters.extend((stamp, stream_id))
        parameters.append(limit)
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT s.*,e.occurred_at_ns AS workflow_created_at_ns "
                # Preserve the ordered index as the outer loop. A regular join
                # can scan every session stream and sort them before LIMIT.
                "FROM harness_events e INDEXED BY harness_workflow_creation_time "
                "CROSS JOIN harness_streams s ON s.stream_id=e.stream_id "
                "WHERE e.event_type='workflow.created' AND e.sequence=1 "
                "AND s.session_json=? AND s.stream_kind='operation'" + keyset +
                " ORDER BY e.occurred_at_ns DESC,e.stream_id DESC LIMIT ?",
                parameters,
            ).fetchall()
        finally:
            connection.close()
        return tuple((self._stream_from_row(row), int(row["workflow_created_at_ns"]))
                     for row in rows)

    def read_stream_page(
        self,
        stream_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 1_000,
    ) -> HarnessEventPage:
        """Read one verified page without imposing a lifetime 10k-event ceiling."""

        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.read_stream_page(stream_id, after_sequence=after_sequence, limit=limit)
        stream_id = _opaque_id(stream_id, "stream_id")
        if (
            isinstance(after_sequence, bool)
            or not isinstance(after_sequence, int)
            or after_sequence < 0
        ):
            raise ValueError("after_sequence must be a nonnegative integer")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        if limit > MAX_HARNESS_REPLAY_EVENTS:
            raise ValueError("limit exceeds the harness replay bound")
        if store is None:
            if after_sequence:
                raise ValueError("after_sequence exceeds the missing stream")
            return HarnessEventPage(
                stream_id=stream_id,
                after_sequence=0,
                events=(),
                next_sequence=0,
                has_more=False,
                stream_sequence=0,
                stream_head_hash=None,
            )
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
            ).fetchone()
            tail = connection.execute(
                "SELECT sequence, event_hash FROM harness_events WHERE stream_id=? "
                "ORDER BY sequence DESC LIMIT 1", (stream_id,),
            ).fetchone()
            stored_head = (0, None) if tail is None else (tail["sequence"], tail["event_hash"])
            described_head = (0, None) if stream is None else (stream["sequence"], stream["head_hash"])
            if stored_head != described_head:
                raise HarnessEventStoreIntegrityError("stream descriptor does not match its last event")
            if stream is None:
                if after_sequence:
                    raise ValueError("after_sequence exceeds the missing stream")
                page = HarnessEventPage(
                    stream_id=stream_id,
                    after_sequence=0,
                    events=(),
                    next_sequence=0,
                    has_more=False,
                    stream_sequence=0,
                    stream_head_hash=None,
                )
                connection.execute("COMMIT")
                return page
            stream_sequence = int(stream["sequence"])
            if after_sequence > stream_sequence:
                raise ValueError("after_sequence exceeds the stream sequence")
            previous_hash: str | None
            if after_sequence == 0:
                previous_hash = None
            else:
                previous = connection.execute(
                    "SELECT event_hash FROM harness_events "
                    "WHERE stream_id=? AND sequence=?",
                    (stream_id, after_sequence),
                ).fetchone()
                if previous is None:
                    raise HarnessEventStoreIntegrityError(
                        "page cursor references a missing event"
                    )
                previous_hash = previous["event_hash"]
            rows = connection.execute(
                "SELECT * FROM harness_events WHERE stream_id=? AND sequence>? "
                "ORDER BY sequence LIMIT ?",
                (stream_id, after_sequence, limit),
            ).fetchall()
            # Verify the captured rows against the captured anchor/head after
            # releasing the read transaction; concurrent appends cannot alter them.
            connection.execute("COMMIT")
            events = self._events_from_rows(stream, rows)
            for expected_sequence, event in enumerate(events, after_sequence + 1):
                if event.sequence != expected_sequence:
                    raise HarnessEventStoreIntegrityError("event page sequence gap")
                if event.previous_event_hash != previous_hash:
                    raise HarnessEventStoreIntegrityError(
                        "event page hash-chain discontinuity"
                    )
                previous_hash = event.event_hash
            next_sequence = after_sequence if not events else events[-1].sequence
            if next_sequence == stream_sequence and previous_hash != stream["head_hash"]:
                raise HarnessEventStoreIntegrityError(
                    "event page tail does not match stream head"
                )
            page = HarnessEventPage(
                stream_id=stream_id,
                after_sequence=after_sequence,
                events=events,
                next_sequence=next_sequence,
                has_more=next_sequence < stream_sequence,
                stream_sequence=stream_sequence,
                stream_head_hash=stream["head_hash"],
            )
            return page
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_correlation(
        self,
        stream_id: str,
        correlation_id: str,
        *,
        limit: int = MAX_HARNESS_CORRELATION_EVENTS,
    ) -> tuple[HarnessEvent, ...]:
        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.read_correlation(stream_id, correlation_id, limit=limit)
        stream_id = _opaque_id(stream_id, "stream_id")
        correlation_id = _opaque_id(correlation_id, "correlation_id")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HARNESS_CORRELATION_EVENTS
        ):
            raise ValueError(
                "correlation limit must be between 1 and "
                f"{MAX_HARNESS_CORRELATION_EVENTS}"
            )
        if store is None:
            return ()
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
            ).fetchone()
            if stream is None:
                connection.execute("COMMIT")
                return ()
            rows = connection.execute(
                "SELECT * FROM harness_events WHERE stream_id=? AND correlation_id=? "
                "ORDER BY sequence LIMIT ?",
                (stream_id, correlation_id, limit + 1),
            ).fetchall()
            if len(rows) > limit:
                raise HarnessEventStoreIntegrityError(
                    "correlation event count exceeds its read bound"
                )
            return self._decode_selected_snapshot(connection, stream, rows)
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_stream_head(self, stream_id: str) -> tuple[int, str | None] | None:
        """Wave 10 (boot): the stream's recorded (sequence, head_hash), or None for an unknown stream. One lookup in
        the stream directory's covering index: no event row is read. Borrows an active read_snapshot().
        Wave 19: a stream routed to an unopened branch with no database file yet is unknown; no file is created."""
        store = self._store_for_stream(stream_id, create=False)
        if store is None:
            _opaque_id(stream_id, "stream_id")
            return None
        if store is not self:
            return store.read_stream_head(stream_id)
        stream_id = _opaque_id(stream_id, "stream_id")
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT sequence, head_hash FROM harness_streams INDEXED BY harness_streams_descriptor_cover "
                "WHERE stream_id=?",
                (stream_id,),
            ).fetchone()
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        if row is None:
            return None
        return int(row["sequence"]), row["head_hash"]

    def read_correlations(
        self,
        stream_id: str,
        correlation_ids: Sequence[str],
        *,
        limit_per_correlation: int = MAX_HARNESS_CORRELATION_EVENTS,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, tuple[HarnessEvent, ...]]:
        """Wave 10 (boot): read_correlation() for many correlation ids of one stream in one read transaction.

        Returns {correlation_id: events} for every distinct id asked (in the order asked), each tuple in ascending
        sequence order and () for an id with no events, exactly as read_correlation() would return per id. Rows are
        fetched through harness_events_correlation in chunks of 200 ids, and every selected row gets the same
        hash-chain, predecessor and stream-head verification as read_correlation(). A correlation holding more than
        limit_per_correlation events fails closed. cancel_check, when given, is asked before each chunk and before
        decoding; True raises HarnessStreamReadCancelled. Borrows an active read_snapshot()."""
        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.read_correlations(stream_id, correlation_ids, limit_per_correlation=limit_per_correlation,
                                           cancel_check=cancel_check)
        stream_id = _opaque_id(stream_id, "stream_id")
        if isinstance(correlation_ids, (str, bytes)):
            raise TypeError("correlation_ids must be a sequence of correlation ids, not one string")
        if (
            isinstance(limit_per_correlation, bool)
            or not isinstance(limit_per_correlation, int)
            or not 1 <= limit_per_correlation <= MAX_HARNESS_CORRELATION_EVENTS
        ):
            raise ValueError(
                "correlation limit must be between 1 and "
                f"{MAX_HARNESS_CORRELATION_EVENTS}"
            )
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or None")
        unique_ids = tuple(dict.fromkeys(_opaque_id(value, "correlation_id") for value in correlation_ids))

        def check_cancelled() -> None:
            if cancel_check is not None and cancel_check():
                raise HarnessStreamReadCancelled("correlation read cancelled")

        check_cancelled()
        if not unique_ids:
            return {}
        if store is None:
            return {value: () for value in unique_ids}
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams INDEXED BY harness_streams_descriptor_cover WHERE stream_id=?",
                (stream_id,),
            ).fetchone()
            if stream is None:
                connection.execute("COMMIT")
                return {value: () for value in unique_ids}
            rows: list[sqlite3.Row] = []
            counts: dict[str, int] = {}
            for offset in range(0, len(unique_ids), _CORRELATION_BATCH):
                check_cancelled()
                chunk = unique_ids[offset:offset + _CORRELATION_BATCH]
                # No ORDER BY: sorting by sequence would let SQLite walk the whole stream by primary key instead of
                # seeking each id in harness_events_correlation. Rows are sorted below.
                cursor = connection.execute(
                    "SELECT * FROM harness_events INDEXED BY harness_events_correlation "
                    "WHERE stream_id=? AND correlation_id IN (" + ",".join("?" for _ in chunk) + ")",
                    (stream_id, *chunk),
                )
                while True:
                    fetched = cursor.fetchmany(_CORRELATION_FETCH_ROWS)
                    if not fetched:
                        break
                    for row in fetched:
                        correlation_id = row["correlation_id"]
                        counts[correlation_id] = counts.get(correlation_id, 0) + 1
                        if counts[correlation_id] > limit_per_correlation:
                            raise HarnessEventStoreIntegrityError(
                                "correlation event count exceeds its read bound"
                            )
                    rows.extend(fetched)
            rows.sort(key=lambda row: int(row["sequence"]))
            check_cancelled()
            events = self._decode_selected_snapshot(connection, stream, rows)
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        grouped: dict[str, list[HarnessEvent]] = {value: [] for value in unique_ids}
        for event in events:
            grouped[event.correlation_id].append(event)
        return {value: tuple(found) for value, found in grouped.items()}

    def read_command_range(
        self, command_id: str, *, stream_id: str | None = None
    ) -> tuple[str, int, int] | None:
        """Source331a (baby step 5): the stream and the first and last sequence that one recorded command wrote, or
        None when no command has this id. An event does not carry the command that wrote it; this says which events one
        command wrote. Only reads: a deferred read transaction, rolled back. It writes nothing and takes no write lock.
        Wave 18: the core file is asked first, then each branch file. When ``stream_id`` is known, only the single
        store owning that stream (plus core fallback) is checked instead of scanning every branch database."""
        if stream_id is not None:
            command_id = _opaque_id(command_id, "command_id")
            stream_id = _opaque_id(stream_id, "stream_id")
            store = self._store_for_stream(stream_id, create=False)
            if store is not None and store is not self:
                try:
                    found = store._read_command_range_here(command_id)
                except HarnessBranchPurgedError:
                    found = None
                if found is not None:
                    return found
            return self._read_command_range_here(command_id)
        stores = self._all_stores()
        if len(stores) > 1:
            for index, store in enumerate(stores):
                if index == 0:
                    found = store._read_command_range_here(command_id)
                else:
                    try:
                        found = store._read_command_range_here(command_id)
                    except HarnessBranchPurgedError:
                        continue
                if found is not None:
                    return found
            return None
        return self._read_command_range_here(command_id)

    def _read_command_range_here(self, command_id: str) -> tuple[str, int, int] | None:
        command_id = _opaque_id(command_id, "command_id")
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT stream_id, first_sequence, last_sequence FROM harness_commands WHERE command_id=?",
                (command_id,),
            ).fetchone()
            return None if row is None else (row["stream_id"], row["first_sequence"], row["last_sequence"])
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def read_events(self, stream_id: str, event_ids) -> tuple[HarnessEvent, ...]:
        """Resolve bounded checkpoint references in one verified SQLite snapshot."""
        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.read_events(stream_id, event_ids)
        stream_id = _opaque_id(stream_id, "stream_id")
        if isinstance(event_ids, (str, bytes)):
            raise TypeError("event_ids must be a bounded sequence")
        unique = {}
        for index, item in enumerate(event_ids):
            unique[_opaque_id(item, "event_id")] = None
            if index >= 8192:
                raise ValueError("event reference batch exceeds its bound")
        identities = tuple(unique)
        if not identities or store is None:
            return ()
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute("SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)).fetchone()
            if stream is None:
                return ()
            rows = []
            for offset in range(0, len(identities), 256):
                chunk = identities[offset:offset + 256]
                placeholders = ','.join('?' for _ in chunk)
                rows.extend(connection.execute(
                    "SELECT * FROM harness_events WHERE stream_id=? AND event_id IN (" + placeholders + ")",
                    (stream_id, *chunk)).fetchall())
            events = self._decode_selected_snapshot(connection, stream, rows)
            return tuple(sorted(events, key=lambda event: event.sequence))
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def read_event(self, stream_id: str, event_id: str) -> HarnessEvent | None:
        """Resolve an exact event through its unique index in one verified snapshot."""
        event_id = _opaque_id(event_id, "event_id")
        return self._read_exact_event(stream_id, event_id, by_hash=False)

    def read_event_by_hash(self, stream_id: str, event_hash: str) -> HarnessEvent | None:
        """Resolve a receipt's exact hash within its owning stream, without scanning."""
        if not isinstance(event_hash, str) or _HASH.fullmatch(event_hash) is None:
            raise ValueError("event_hash must be a lowercase SHA-256 digest")
        return self._read_exact_event(stream_id, event_hash, by_hash=True)

    def _read_exact_event(self, stream_id, identity, *, by_hash):
        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store._read_exact_event(stream_id, identity, by_hash=by_hash)
        stream_id = _opaque_id(stream_id, "stream_id")
        if store is None:
            return None
        query = ("SELECT * FROM harness_events WHERE event_hash=? AND stream_id=?" if by_hash else
                 "SELECT * FROM harness_events WHERE event_id=? AND stream_id=?")
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
            ).fetchone()
            row = connection.execute(
                query, (identity, stream_id),
            ).fetchone()
            event = None
            if row is not None:
                if stream is None:
                    raise HarnessEventStoreIntegrityError("event has no owning stream")
                event = self._decode_selected_snapshot(connection, stream, (row,))[0]
            else:
                connection.execute("COMMIT")
            return event
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_stream_events_by_type(
        self,
        stream_id: str,
        event_type: str,
        *,
        before_sequence: int | None = None,
        after_sequence: int | None = None,
        limit: int = 100,
        newest: bool = False,
    ) -> tuple[HarnessEvent, ...]:
        """Read one bounded sparse event page and verify every selected chain link.

        This is intentionally narrower than arbitrary SQL projection.  Transcript
        callers use it to locate canonical user-message boundaries, then resolve
        each complete correlation through :meth:`read_correlation`.
        """

        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.read_stream_events_by_type(stream_id, event_type, before_sequence=before_sequence,
                                                    after_sequence=after_sequence, limit=limit, newest=newest)
        stream_id = _opaque_id(stream_id, "stream_id")
        event_type = _event_type(event_type)
        if before_sequence is not None and after_sequence is not None:
            raise ValueError("before_sequence and after_sequence are mutually exclusive")
        for name, value in (
            ("before_sequence", before_sequence),
            ("after_sequence", after_sequence),
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ValueError(f"{name} must be a nonnegative integer or null")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1_000:
            raise ValueError("event-type page limit must be between 1 and 1000")
        if not isinstance(newest, bool):
            raise TypeError("newest must be a boolean")
        if store is None:
            if before_sequence not in {None, 0} or after_sequence not in {None, 0}:
                raise ValueError("sequence cursor exceeds the missing stream")
            return ()

        conditions = ["stream_id=?", "event_type=?"]
        parameters: list[str | int] = [stream_id, event_type]
        if before_sequence is not None:
            conditions.append("sequence<?")
            parameters.append(before_sequence)
        if after_sequence is not None:
            conditions.append("sequence>?")
            parameters.append(after_sequence)
        parameters.append(limit)
        direction = "DESC" if newest else "ASC"
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
            ).fetchone()
            if stream is None:
                if before_sequence not in {None, 0} or after_sequence not in {None, 0}:
                    raise ValueError("sequence cursor exceeds the missing stream")
                connection.execute("COMMIT")
                return ()
            stream_sequence = int(stream["sequence"])
            if before_sequence is not None and before_sequence > stream_sequence + 1:
                raise ValueError("before_sequence exceeds the stream sequence")
            if after_sequence is not None and after_sequence > stream_sequence:
                raise ValueError("after_sequence exceeds the stream sequence")
            rows = connection.execute(
                "SELECT * FROM harness_events WHERE "
                + " AND ".join(conditions)
                + f" ORDER BY sequence {direction} LIMIT ?",
                tuple(parameters),
            ).fetchall()
            if newest:
                rows.reverse()
            return self._decode_selected_snapshot(connection, stream, rows)
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_stream_events_of_types(
        self, stream_id: str, event_types, *, after_sequence: int, before_sequence: int, limit: int = 1_000,
    ) -> tuple[HarnessEvent, ...]:
        """Source266: one ascending page of the events of several types after after_sequence and before
        before_sequence, each selected chain link verified as read_stream_events_by_type does (which takes one type
        and pages newest-first). Source272: one equality range per type on the (stream_id, event_type, sequence)
        index, merged by sequence. One IN list over the types took the primary-key range instead (no ANALYZE
        statistics) and fetched every row in it, 45 s cold on a long chat."""
        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.read_stream_events_of_types(stream_id, event_types, after_sequence=after_sequence,
                                                     before_sequence=before_sequence, limit=limit)
        stream_id = _opaque_id(stream_id, "stream_id")
        types = sorted({_event_type(item) for item in event_types})
        if not 1 <= len(types) <= 64:
            raise ValueError("event types must be between 1 and 64")
        for name, value in (("after_sequence", after_sequence), ("before_sequence", before_sequence)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1_000:
            raise ValueError("event-type page limit must be between 1 and 1000")
        if store is None:
            return ()
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
            ).fetchone()
            if stream is None:
                connection.execute("COMMIT")
                return ()
            if before_sequence > int(stream["sequence"]) + 1:
                raise ValueError("before_sequence exceeds the stream sequence")
            # Source266 (cx14): the head row bounds this read, and the history revision does not cover it; an event
            # past the head means the head was set back, and rows past it (blockers, receipts) would be silently lost.
            if connection.execute("SELECT EXISTS(SELECT 1 FROM harness_events WHERE stream_id=? AND sequence>?)",
                                  (stream_id, int(stream["sequence"]))).fetchone()[0]:
                raise HarnessEventStoreIntegrityError("events exist past the stream head")
            upper = before_sequence
            sequences: list[int] = []
            for event_type in types:
                if upper <= after_sequence + 1:
                    break
                fetched = connection.execute(
                    "SELECT sequence FROM harness_events "
                    "WHERE stream_id=? AND event_type=? AND sequence>? AND sequence<? "
                    "ORDER BY sequence LIMIT ?",
                    (stream_id, event_type, after_sequence, upper, limit),
                ).fetchall()
                if not fetched:
                    continue
                sequences.extend(int(row[0]) for row in fetched)
                if len(sequences) >= limit:
                    sequences.sort()
                    del sequences[limit:]
                    upper = sequences[-1]
            sequences.sort()
            rows: list[sqlite3.Row] = []
            for offset in range(0, len(sequences), 256):
                chunk = sequences[offset:offset + 256]
                placeholders = ",".join("?" for _ in chunk)
                rows.extend(
                    connection.execute(
                        "SELECT * FROM harness_events WHERE stream_id=? AND sequence IN ("
                        + placeholders
                        + ") ORDER BY sequence",
                        (stream_id, *chunk),
                    ).fetchall()
                )
            return self._decode_selected_snapshot(connection, stream, rows)
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def count_stream_events_of_types(self, stream_id: str, event_types, *, through_sequence: int) -> int:
        """Source272: how many events of these types lie at or before through_sequence, counted one type at a time on
        the (stream_id, event_type, sequence) index (a covering search; it reads no event rows). Like
        read_stream_events_of_types it refuses rows past the stream head."""
        store = self._store_for_stream(stream_id, create=False)
        if store is not None and store is not self:
            return store.count_stream_events_of_types(stream_id, event_types, through_sequence=through_sequence)
        stream_id = _opaque_id(stream_id, "stream_id")
        types = sorted({_event_type(item) for item in event_types})
        if not 1 <= len(types) <= 64:
            raise ValueError("event types must be between 1 and 64")
        if isinstance(through_sequence, bool) or not isinstance(through_sequence, int) or through_sequence < 0:
            raise ValueError("through_sequence must be a nonnegative integer")
        if store is None:
            return 0
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            stream = connection.execute(
                "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
            ).fetchone()
            if stream is None:
                connection.execute("COMMIT")
                return 0
            if through_sequence > int(stream["sequence"]):
                raise ValueError("through_sequence exceeds the stream sequence")
            if connection.execute("SELECT EXISTS(SELECT 1 FROM harness_events WHERE stream_id=? AND sequence>?)",
                                  (stream_id, int(stream["sequence"]))).fetchone()[0]:
                raise HarnessEventStoreIntegrityError("events exist past the stream head")
            total = 0
            for event_type in types:
                total += connection.execute(
                    "SELECT COUNT(*) FROM harness_events WHERE stream_id=? AND event_type=? AND sequence<=?",
                    (stream_id, event_type, through_sequence),
                ).fetchone()[0]
            connection.execute("COMMIT")
            return total
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def session_routing_fingerprint(
        self,
        session: SessionIdentity | Mapping[str, Any],
        *,
        include_operations: bool = False,
    ) -> tuple[Any, int, str | None, str | None]:
        """Return (history_revision, session_sequence, session_head_hash, operations_digest).

        Read-only snapshot used to validate an in-memory routing-status cache entry and
        coalesce concurrent status checks with zero staleness. Runs in one WAL read
        snapshot so revision, session head, and operation heads come from one connection
        and one consistent point in time.
        """
        normalized_session = _session(session)
        stream_id = session_stream_id(normalized_session)
        store = self._store_for_stream(stream_id, create=False)
        if store is None:
            revision = self.context_history_revision()
            ops_digest = hashlib.sha256(b"count=0\n").hexdigest() if include_operations else None
            return (revision, 0, None, ops_digest)
        if store is not self:
            # Wave 18: heads and operations come from the branch file; the revision stays the core one every other
            # caller compares against (branch-kept proofs fold the branch revision in themselves).
            revision = self.context_history_revision()
            _, sequence, head_hash, ops_digest = store.session_routing_fingerprint(
                normalized_session, include_operations=include_operations)
            return (revision, sequence, head_hash, ops_digest)
        session_json = normalized_session.to_json() if include_operations else None
        with self._read_snapshot_here():  # Only this file is read here; open branch files need no pin.
            revision = self.context_history_revision()
            connection = self._connect()
            stream = connection.execute(
                "SELECT sequence, head_hash FROM harness_streams WHERE stream_id=?",
                (stream_id,),
            ).fetchone()
            tail = connection.execute(
                "SELECT sequence, event_hash FROM harness_events WHERE stream_id=? "
                "ORDER BY sequence DESC LIMIT 1",
                (stream_id,),
            ).fetchone()
            stored_head = (0, None) if tail is None else (int(tail["sequence"]), tail["event_hash"])
            described_head = (
                (0, None)
                if stream is None
                else (int(stream["sequence"]), stream["head_hash"])
            )
            if stored_head != described_head:
                raise HarnessEventStoreIntegrityError(
                    "stream descriptor does not match its last event"
                )
            ops_digest: str | None = None
            if include_operations:
                hasher = hashlib.sha256()
                op_rows = connection.execute(
                    "SELECT s.stream_id, s.sequence, s.head_hash, "
                    "(SELECT e.sequence FROM harness_events e "
                    " WHERE e.stream_id = s.stream_id ORDER BY e.sequence DESC LIMIT 1) AS tail_sequence, "
                    "(SELECT e.event_hash FROM harness_events e "
                    " WHERE e.stream_id = s.stream_id ORDER BY e.sequence DESC LIMIT 1) AS tail_hash "
                    "FROM harness_streams s "
                    "WHERE s.session_json=? AND s.stream_kind='operation' "
                    "ORDER BY s.stream_id COLLATE BINARY ASC",
                    (session_json,),
                ).fetchall()
                hasher.update(f"count={len(op_rows)}\n".encode("ascii"))
                for row in op_rows:
                    described_op = (int(row["sequence"]), row["head_hash"])
                    stored_op = (
                        (0, None)
                        if row["tail_sequence"] is None
                        else (int(row["tail_sequence"]), row["tail_hash"])
                    )
                    if stored_op != described_op:
                        raise HarnessEventStoreIntegrityError(
                            "operation stream descriptor does not match its last event"
                        )
                    hasher.update(
                        f"{row['stream_id']}:{described_op[0]}:{described_op[1] or ''}\n".encode("utf-8")
                    )
                ops_digest = hasher.hexdigest()
        return (revision, described_head[0], described_head[1], ops_digest)

    def routing_scan_records(self, stream_ids, revision) -> dict[str, tuple]:
        """Source261: saved routing blockers per operation stream, for this exact history revision only.

        {stream_id: ((sequence, head_hash), head_at_ns, blockers)}. A row whose blockers don't parse is left out, and
        so is every row when the table can't be read: the caller then reads those streams, as before 261.
        """
        streams = sorted({_opaque_id(item, "stream_id") for item in stream_ids})
        if self._routes_present():
            groups: dict[int, tuple[HarnessEventStore, list[str]]] = {}
            for item in streams:
                try:
                    store = self._store_for_stream(item, sync=False, create=False)
                except HarnessBranchPurgedError:
                    continue
                if store is None:
                    continue
                groups.setdefault(id(store), (store, []))[1].append(item)
            if not groups:
                return {}
            if len(groups) > 1 or next(iter(groups.values()))[0] is not self:
                found: dict[str, tuple] = {}
                for store, members in groups.values():
                    if store is self:
                        routed = self._routed_revision(store, revision)
                        if routed is not None:
                            found.update(store.routing_scan_records(members, routed))
                        continue
                    try:
                        routed = self._routed_revision(store, revision)
                        if routed is not None:
                            found.update(store.routing_scan_records(members, routed))
                    except HarnessBranchPurgedError:
                        continue
                return found
        token = json.dumps(list(revision), separators=(",", ":"))
        found: dict[str, tuple] = {}
        connection = self._connect()
        try:
            for start in range(0, len(streams), 400):
                chunk = streams[start:start + 400]
                try:
                    rows = connection.execute(
                        "SELECT stream_id, sequence, head_hash, head_at_ns, blockers_json FROM harness_routing_scan "
                        f"WHERE revision=? AND stream_id IN ({', '.join('?' for _ in chunk)})",
                        (token, *chunk)).fetchall()
                except sqlite3.OperationalError:
                    return {}
                for stream_id, sequence, head_hash, head_at_ns, blockers_json in rows:
                    try:
                        blockers = json.loads(blockers_json)
                    except ValueError:
                        continue
                    if (not isinstance(blockers, list) or not all(isinstance(item, dict) for item in blockers)
                            or type(sequence) is not int or type(head_at_ns) is not int):
                        continue
                    found[stream_id] = ((sequence, head_hash), head_at_ns, tuple(blockers))
        finally:
            connection.close()
        return found

    def save_routing_scan_records(self, rows, revision) -> bool:
        """Source261: save verified heads' blockers in one transaction; rows of older revisions go. False if the
        table can't be written (the next scan reads those streams again)."""
        if self._routes_present():
            rows = list(rows)
            groups: dict[int, tuple[HarnessEventStore, list]] = {}
            for row in rows:
                store = self._store_for_stream(row[0], sync=False)
                groups.setdefault(id(store), (store, []))[1].append(row)
            if len(groups) > 1 or (groups and next(iter(groups.values()))[0] is not self):
                saved = True
                for store, members in groups.values():
                    routed = self._routed_revision(store, revision)
                    saved = (routed is not None and store.save_routing_scan_records(members, routed)) and saved
                return saved
        token = json.dumps(list(revision), separators=(",", ":"))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM harness_routing_scan WHERE revision<>?", (token,))
            connection.executemany(
                "INSERT OR REPLACE INTO harness_routing_scan "
                "(stream_id, sequence, head_hash, head_at_ns, revision, blockers_json) VALUES (?, ?, ?, ?, ?, ?)",
                [(_opaque_id(stream_id, "stream_id"), head[0], head[1], head_at_ns, token,
                  json.dumps(list(blockers), sort_keys=True, separators=(",", ":")))
                 for stream_id, head, head_at_ns, blockers in rows])
            connection.execute("COMMIT")
            return True
        except sqlite3.OperationalError:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            return False
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()

    def verified_prefix(self, stream_id, revision):
        """Source261: (last_sequence, head_hash) of this stream's whole-stream prefix verified at this exact history
        revision, or None (none saved, another revision, or the table can't be read: the caller verifies in full).
        Wave 19: a purged stream has none (checked before its branch is resolved)."""
        if self.is_stream_purged(stream_id):
            return None
        store = self._store_for_stream(stream_id, sync=False, create=False)
        if store is None:
            return None
        if store is not self:
            routed = self._routed_revision(store, revision)
            return None if routed is None else store.verified_prefix(stream_id, routed)
        token = json.dumps(list(revision), separators=(",", ":"))
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT last_sequence, head_hash FROM harness_verified_prefix WHERE stream_id=? AND revision=?",
                (_opaque_id(stream_id, "stream_id"), token)).fetchone()
        except sqlite3.OperationalError:
            return None
        finally:
            connection.close()
        if row is None or type(row[0]) is not int or row[0] < 1 or not isinstance(row[1], str):
            return None
        return row[0], row[1]

    def save_verified_prefix(self, stream_id, last_sequence, head_hash, revision, *, _expected_here=None,
                             _owner_check=None) -> bool:
        """Source261: keep one verified whole-stream prefix per stream; rows of older revisions go.

        Wave 19: `revision` is the one captured before the prefix was verified (a core revision, or a branch stream's
        stream_history_revision). It is never re-sampled: the owning file's current revision must still equal it,
        checked inside the write transaction, or nothing is written (False). A branch stream needs its own branch
        revision (a core-only one is refused), and a purged stream takes no proof at all: its tombstone is checked
        before its branch is resolved, and again (with its route) inside the branch's write transaction, whose
        connection holds the file's guard, so no disposal can commit the tombstone between that check and the proof.
        A disposal that wins any of those races (even while the branch connection is being acquired) is a clean False."""
        if revision is None:
            return False
        if self.is_stream_purged(stream_id):
            return False
        try:
            store = self._store_for_stream(stream_id, sync=False)
        except HarnessBranchPurgedError:
            return False
        if store is not self:
            if not _is_branch_revision(revision):
                return False  # A core-only revision says nothing about the branch file the prefix was read from.
            core, branch = tuple(revision[:4]), tuple(revision[5:])
            if self.context_history_revision() != core:
                return False
            branch_id = self._branch_routes.get(stream_id)
            return store.save_verified_prefix(stream_id, last_sequence, head_hash, tuple(revision),
                                              _expected_here=branch,
                                              _owner_check=lambda: self._stream_routed_to(stream_id, branch_id))
        if not self._is_branch and stream_id in self._purged_streams:
            return False
        token = json.dumps(list(revision), separators=(",", ":"))
        expected = tuple(revision) if _expected_here is None else tuple(_expected_here)
        try:
            connection = self._connect()
        except HarnessBranchPurgedError:
            return False  # Disposed of while the connection was acquired (HarnessStreamPurgedError included).
        except HarnessEventStoreError:
            if self._is_branch:
                return False  # The branch guard timed out behind a disposal (or open) holding it: no proof, cleanly.
            raise
        try:
            connection.execute("BEGIN IMMEDIATE")
            if _owner_check is not None and not _owner_check():
                return False  # Purged, or routed elsewhere, since the branch was resolved.
            if self._history_revision_on(connection) != expected:
                return False  # History changed after the prefix was verified: no stale proof is stamped.
            connection.execute("DELETE FROM harness_verified_prefix WHERE revision<>?", (token,))
            connection.execute("INSERT OR REPLACE INTO harness_verified_prefix VALUES (?, ?, ?, ?)",
                               (_opaque_id(stream_id, "stream_id"), int(last_sequence), str(head_hash), token))
            connection.execute("COMMIT")
            return True
        except sqlite3.OperationalError:
            return False
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()

    def _stream_routed_to(self, stream_id: str, branch_id: str | None) -> bool:
        """Wave 19: whether the core file (read fresh) still routes this stream to this branch and holds no tombstone
        for it."""
        if branch_id is None:
            return False
        with closing(self._new_connection()) as connection:
            row = connection.execute("SELECT branch_id FROM harness_stream_branches WHERE stream_id=?",
                                     (stream_id,)).fetchone()
            if row is None or str(row[0]) != branch_id:
                return False
            return connection.execute("SELECT 1 FROM harness_purged_streams WHERE stream_id=?",
                                      (stream_id,)).fetchone() is None

    def newest_event_times(self, stream_ids, event_types) -> dict[str, int]:
        """Source220 (auditor 024839 F2): when each stream last recorded one of these event types.

        One connection, one statement per 400 streams, and one index seek per stream and type (the newest by
        sequence, as read_stream_events_by_type(newest=True) picks it). It verifies no chain link, so it is a
        scheduling hint only: nothing may grant, refuse or write from it. Streams with none are omitted.
        """
        streams = sorted({_opaque_id(item, "stream_id") for item in stream_ids})
        kinds = tuple(dict.fromkeys(_event_type(item) for item in event_types))
        if not kinds:
            raise ValueError("event_types must name at least one event type")
        if self._routes_present():
            groups: dict[int, tuple[HarnessEventStore, list[str]]] = {}
            for item in streams:
                try:
                    store = self._store_for_stream(item, sync=False, create=False)
                except HarnessBranchPurgedError:
                    continue
                if store is None:
                    continue
                groups.setdefault(id(store), (store, []))[1].append(item)
            if not groups:
                return {}
            if len(groups) > 1 or next(iter(groups.values()))[0] is not self:
                merged: dict[str, int] = {}
                for store, members in groups.values():
                    if store is self:
                        merged.update(store.newest_event_times(members, kinds))
                        continue
                    try:
                        merged.update(store.newest_event_times(members, kinds))
                    except HarnessBranchPurgedError:
                        continue
                return merged
        picks = ", ".join("(SELECT occurred_at_ns FROM harness_events WHERE stream_id=wanted.stream_id "
                          "AND event_type=? ORDER BY sequence DESC LIMIT 1)" for _ in kinds)
        newest: dict[str, int] = {}
        connection = self._connect()
        try:
            for start in range(0, len(streams), 400):
                chunk = streams[start:start + 400]
                rows = connection.execute(
                    f"WITH wanted(stream_id) AS (VALUES {', '.join('(?)' for _ in chunk)}) "
                    f"SELECT stream_id, {picks} FROM wanted", (*chunk, *kinds)).fetchall()
                for row in rows:
                    times = [value for value in tuple(row)[1:] if value is not None]
                    if times:
                        newest[row[0]] = max(times)
        finally:
            connection.close()
        return newest

    def _decode_selected_snapshot(
        self,
        connection: sqlite3.Connection,
        stream: sqlite3.Row,
        rows: Sequence[sqlite3.Row],
    ) -> tuple[HarnessEvent, ...]:
        """Capture chain anchors before releasing the read lock, then verify.

        Rows, predecessor hashes and stream head come from one SQLite snapshot.
        Appends after COMMIT cannot change that captured authority. Expensive
        payload decoding and hashing therefore need not block another writer.
        """
        sequences = sorted({int(row['sequence']) - 1 for row in rows if int(row['sequence']) > 1})
        predecessors = {}
        for offset in range(0, len(sequences), 256):
            chunk = sequences[offset:offset + 256]
            placeholders = ','.join('?' for _ in chunk)
            predecessors.update((int(row['sequence']), row['event_hash']) for row in connection.execute(
                'SELECT sequence,event_hash FROM harness_events WHERE stream_id=? AND sequence IN ('
                + placeholders + ')', (stream['stream_id'], *chunk)).fetchall())
        connection.execute('COMMIT')
        events = self._events_from_rows(stream, rows)

        stream_sequence = int(stream["sequence"])
        for event in events:
            if event.sequence == 1:
                previous_hash = None
            else:
                if event.sequence - 1 not in predecessors:
                    raise HarnessEventStoreIntegrityError(
                        "selected event predecessor is missing"
                    )
                previous_hash = predecessors[event.sequence - 1]
            if event.previous_event_hash != previous_hash:
                raise HarnessEventStoreIntegrityError(
                    "selected event hash-chain discontinuity"
                )
            if (
                event.sequence == stream_sequence
                and event.event_hash != stream["head_hash"]
            ):
                raise HarnessEventStoreIntegrityError(
                    "selected event differs from the stream head"
                )
        return events

    def verify_stream(self, stream_id: str) -> tuple[int, str | None]:
        events = self.read_stream(stream_id)
        return len(events), None if not events else events[-1].event_hash

    def _read_range(
        self, connection: sqlite3.Connection, stream_id: str, first: int, last: int
    ) -> tuple[HarnessEvent, ...]:
        stream = connection.execute(
            "SELECT * FROM harness_streams WHERE stream_id=?", (stream_id,)
        ).fetchone()
        if stream is None:
            raise HarnessEventStoreIntegrityError("command references a missing stream")
        rows = connection.execute(
            "SELECT * FROM harness_events WHERE stream_id=? AND sequence BETWEEN ? AND ? "
            "ORDER BY sequence",
            (stream_id, first, last),
        ).fetchall()
        if len(rows) != last - first + 1:
            raise HarnessEventStoreIntegrityError("command event range is incomplete")
        return self._events_from_rows(stream, rows)

    def _events_from_rows(
        self, stream: sqlite3.Row, rows: Sequence[sqlite3.Row], *,
        cancellation: threading.Event | None = None,
    ) -> tuple[HarnessEvent, ...]:
        # The captured stream descriptor is identical for every row in this read.
        # Share its immutable identity only within this snapshot, never across reads.
        if not rows:
            return ()
        try:
            session = SessionIdentity(**loads_bounded_json(
                bytes(stream["session_json"]), max_bytes=16 * 1024
            ))
        except (TypeError, ValueError, UnicodeError) as exc:
            raise HarnessEventStoreIntegrityError("stored harness session is invalid") from exc
        if cancellation is None:
            return tuple(self._event_from_row(stream, row, session) for row in rows)
        events: list[HarnessEvent] = []
        for row in rows:
            if cancellation.is_set():
                raise HarnessStreamReadCancelled("stream read cancelled")
            events.append(self._event_from_row(stream, row, session))
        return tuple(events)

    @staticmethod
    def _event_from_row(
        stream: sqlite3.Row, row: sqlite3.Row, session: SessionIdentity | None = None
    ) -> HarnessEvent:
        try:
            payload = loads_bounded_json(
                bytes(row["payload_json"]), max_bytes=_payload_limit(row["event_type"])
            )
            if session is None:
                session = SessionIdentity(**loads_bounded_json(
                    bytes(stream["session_json"]), max_bytes=16 * 1024
                ))
            return HarnessEvent(
                schema_version=row["schema_version"],
                event_id=row["event_id"],
                stream_id=row["stream_id"],
                stream_kind=stream["stream_kind"],
                sequence=int(row["sequence"]),
                event_type=row["event_type"],
                occurred_at_ns=int(row["occurred_at_ns"]),
                session=session,
                operation_id=stream["operation_id"],
                causation_id=row["causation_id"],
                correlation_id=row["correlation_id"],
                payload=payload,
                payload_sha256=row["payload_sha256"],
                previous_event_hash=row["previous_event_hash"],
                event_hash=row["event_hash"],
            )
        except (TypeError, ValueError, UnicodeError) as exc:
            if isinstance(exc, HarnessEventStoreIntegrityError):
                raise
            raise HarnessEventStoreIntegrityError("stored harness event is invalid") from exc


__all__ = [
    "HARNESS_EVENT_SCHEMA_VERSION",
    "HARNESS_STORE_SCHEMA_VERSION",
    "MAX_HARNESS_COMMAND_BYTES",
    "MAX_HARNESS_CORRELATION_EVENTS",
    "MAX_HARNESS_EVENT_PAYLOAD_BYTES",
    "MAX_HARNESS_EVENTS_PER_COMMAND",
    "MAX_HARNESS_REPLAY_EVENTS",
    "MAX_HARNESS_STREAM_DIRECTORY_PAGE",
    "HarnessCommandConflictError",
    "HarnessEvent",
    "HarnessEventPage",
    "HarnessEventSpec",
    "HarnessEventStore",
    "HarnessEventStoreError",
    "HarnessEventStoreIntegrityError",
    "HarnessStreamDescriptor",
    "HarnessStreamReadCancelled",
    "HarnessExecutionLease",
    "HarnessExecutionLeaseUnavailable",
    "operation_stream_id",
    "safe_branch_id",
    "branch_file_name",
    "HarnessBranchPurgedError",
    "HarnessStreamPurgedError",
    "HarnessStreamOwnershipError",
    "session_stream_id",
]
