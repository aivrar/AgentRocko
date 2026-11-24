"""Versioned CAS job documents with durable and transient stores kept separate."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import loads_bounded_json


JOB_DOCUMENT_SCHEMA_VERSION = 1
JOB_DOCUMENT_STORE_SCHEMA_VERSION = 1
MAX_JOB_DOCUMENT_BYTES = 8 * 1024 * 1024
MAX_JOB_DOCUMENT_HISTORY_PAGE = 1000
MAX_JOB_DOCUMENT_ENUMERATION_PAGE = 100
MAX_TRANSIENT_JOB_DOCUMENTS = 1024

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_SCHEMA = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class JobDocumentError(RuntimeError):
    """Base error for product job-document persistence."""


class JobDocumentConflict(JobDocumentError):
    """Raised for stale revisions or idempotency identity reuse."""

    def __init__(self, message: str, *, current_revision: int | None = None) -> None:
        super().__init__(message)
        self.current_revision = current_revision


class JobDocumentIntegrityError(JobDocumentError):
    """Raised when stored state fails validation or hashing."""


def _id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _schema(value: Any) -> str:
    if not isinstance(value, str) or _SCHEMA.fullmatch(value) is None:
        raise ValueError("schema_name must be a lowercase dotted identifier")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _canonical_json(value: Any, *, max_bytes: int = MAX_JOB_DOCUMENT_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("document must contain finite JSON") from exc
    if not encoded or len(encoded) > max_bytes:
        raise ValueError("document is empty or exceeds its byte limit")
    return encoded


def _document(value: Mapping[str, Any]) -> tuple[Mapping[str, Any], bytes, str]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise TypeError("document must be a JSON object with string keys")
    encoded = _canonical_json(dict(value))
    normalized = loads_bounded_json(encoded, max_bytes=MAX_JOB_DOCUMENT_BYTES)
    return MappingProxyType(normalized), encoded, hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class JobDocumentSnapshot:
    schema_version: int
    document_id: str
    document_schema: str
    document_schema_version: int
    revision: int
    generation: str
    change_token: str
    document: Mapping[str, Any]
    durable: bool
    deleted: bool
    last_known_good_revision: int | None
    created_at_ns: int
    updated_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != JOB_DOCUMENT_SCHEMA_VERSION:
            raise ValueError("job-document schema_version is unsupported")
        _id(self.document_id, "document_id")
        _schema(self.document_schema)
        _positive(self.document_schema_version, "document_schema_version")
        _positive(self.revision, "revision")
        _id(self.generation, "generation")
        if not isinstance(self.change_token, str) or _SHA256.fullmatch(self.change_token) is None:
            raise ValueError("change_token must be lowercase SHA-256")
        normalized, encoded, observed_hash = _document(self.document)
        if observed_hash != self.change_token:
            raise JobDocumentIntegrityError("document change token mismatch")
        object.__setattr__(self, "document", normalized)
        if not isinstance(self.durable, bool) or not isinstance(self.deleted, bool):
            raise TypeError("durable and deleted must be boolean")
        if self.last_known_good_revision is not None:
            _positive(self.last_known_good_revision, "last_known_good_revision")
            if self.last_known_good_revision > self.revision:
                raise ValueError("last-known-good revision cannot exceed current revision")
        _positive(self.created_at_ns, "created_at_ns")
        _positive(self.updated_at_ns, "updated_at_ns")
        if self.updated_at_ns < self.created_at_ns:
            raise ValueError("updated_at_ns cannot precede created_at_ns")
        _ = encoded

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "document_id": self.document_id,
            "document_schema": self.document_schema,
            "document_schema_version": self.document_schema_version,
            "revision": self.revision,
            "generation": self.generation,
            "change_token": self.change_token,
            "document": json.loads(_canonical_json(dict(self.document))),
            "durable": self.durable,
            "deleted": self.deleted,
            "last_known_good_revision": self.last_known_good_revision,
            "created_at_ns": self.created_at_ns,
            "updated_at_ns": self.updated_at_ns,
        }


@dataclass(frozen=True)
class JobDocumentChange:
    document_id: str
    revision: int
    command_id: str
    action: str
    document_schema_version: int
    change_token: str
    changed_at_ns: int
    migration_id: str | None

    def __post_init__(self) -> None:
        _id(self.document_id, "document_id")
        _positive(self.revision, "revision")
        _id(self.command_id, "command_id")
        if self.action not in {"create", "save", "migrate", "recover", "mark_lkg", "delete"}:
            raise ValueError("job-document action is unsupported")
        _positive(self.document_schema_version, "document_schema_version")
        if not isinstance(self.change_token, str) or _SHA256.fullmatch(self.change_token) is None:
            raise ValueError("change_token must be lowercase SHA-256")
        _positive(self.changed_at_ns, "changed_at_ns")
        if self.migration_id is not None:
            _id(self.migration_id, "migration_id")

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "revision": self.revision,
            "command_id": self.command_id,
            "action": self.action,
            "document_schema_version": self.document_schema_version,
            "change_token": self.change_token,
            "changed_at_ns": self.changed_at_ns,
            "migration_id": self.migration_id,
        }


MigrationHandler = Callable[[Mapping[str, Any]], Mapping[str, Any]]


class JobDocumentMigrationRegistry:
    """Explicit one-version-at-a-time migration registry."""

    def __init__(self) -> None:
        self._handlers: dict[tuple[str, int], tuple[int, str, MigrationHandler]] = {}

    def register(
        self,
        document_schema: str,
        from_version: int,
        to_version: int,
        migration_id: str,
        handler: MigrationHandler,
    ) -> None:
        schema = _schema(document_schema)
        _positive(from_version, "from_version")
        _positive(to_version, "to_version")
        if to_version != from_version + 1:
            raise ValueError("migrations must advance exactly one schema version")
        _id(migration_id, "migration_id")
        if not callable(handler):
            raise TypeError("migration handler must be callable")
        key = (schema, from_version)
        if key in self._handlers:
            raise ValueError("migration step is already registered")
        self._handlers[key] = (to_version, migration_id, handler)

    def path(
        self, document_schema: str, from_version: int, to_version: int
    ) -> tuple[tuple[int, str, MigrationHandler], ...]:
        schema = _schema(document_schema)
        if to_version <= from_version:
            raise ValueError("migration target must be newer")
        steps: list[tuple[int, str, MigrationHandler]] = []
        current = from_version
        while current < to_version:
            step = self._handlers.get((schema, current))
            if step is None:
                raise KeyError(f"migration path is missing at schema version {current}")
            steps.append(step)
            current = step[0]
        if current != to_version:
            raise ValueError("migration path overshot target version")
        return tuple(steps)


class DurableJobDocumentStore:
    """SQLite owner for durable mutable job/project documents and their history."""

    def __init__(self, database_path: str | Path, *, busy_timeout_ms: int = 5_000) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or not 1 <= busy_timeout_ms <= 60_000
        ):
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.busy_timeout_ms = busy_timeout_ms
        self._prepare_path()
        self._initialize()

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise JobDocumentError("job-document parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise JobDocumentError("job-document database must be a regular file")
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA synchronous=FULL")
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            mode = str(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]).lower()
            if mode != "delete":
                raise JobDocumentError("job-document database must use DELETE journal mode")
            user_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if user_version not in (0, JOB_DOCUMENT_STORE_SCHEMA_VERSION):
                raise JobDocumentError(
                    "job-document database schema is unsupported"
                )
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS job_documents (
                    document_id TEXT PRIMARY KEY,
                    document_schema TEXT NOT NULL,
                    document_schema_version INTEGER NOT NULL CHECK (document_schema_version > 0),
                    revision INTEGER NOT NULL CHECK (revision > 0),
                    generation TEXT NOT NULL,
                    current_json BLOB NOT NULL,
                    current_sha256 TEXT NOT NULL,
                    deleted INTEGER NOT NULL CHECK (deleted IN (0,1)),
                    last_known_good_revision INTEGER,
                    created_at_ns INTEGER NOT NULL CHECK (created_at_ns > 0),
                    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns > 0)
                );
                CREATE TABLE IF NOT EXISTS job_document_changes (
                    document_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision > 0),
                    command_id TEXT NOT NULL UNIQUE,
                    command_sha256 TEXT NOT NULL,
                    action TEXT NOT NULL,
                    document_schema_version INTEGER NOT NULL CHECK (document_schema_version > 0),
                    snapshot_json BLOB NOT NULL,
                    snapshot_sha256 TEXT NOT NULL,
                    changed_at_ns INTEGER NOT NULL CHECK (changed_at_ns > 0),
                    migration_id TEXT,
                    deleted INTEGER NOT NULL CHECK (deleted IN (0,1)),
                    last_known_good_revision INTEGER,
                    PRIMARY KEY (document_id, revision),
                    FOREIGN KEY (document_id) REFERENCES job_documents(document_id)
                );
                CREATE INDEX IF NOT EXISTS job_document_owner_created
                    ON job_documents(document_schema,
                        json_extract(CAST(current_json AS TEXT), '$.owner_id'),
                        created_at_ns DESC, document_id DESC);
                CREATE INDEX IF NOT EXISTS job_document_changes_time
                    ON job_document_changes(document_id, changed_at_ns, revision);
                PRAGMA user_version=1;
                COMMIT;
                """
            )
            if connection.execute("PRAGMA user_version").fetchone()[0] != JOB_DOCUMENT_STORE_SCHEMA_VERSION:
                raise JobDocumentError("job-document database schema is unsupported")
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @staticmethod
    def _command_hash(value: Mapping[str, Any]) -> str:
        return hashlib.sha256(_canonical_json(dict(value))).hexdigest()

    def _snapshot_from_row(self, row: sqlite3.Row) -> JobDocumentSnapshot:
        try:
            raw = bytes(row["current_json"])
            document = loads_bounded_json(raw, max_bytes=MAX_JOB_DOCUMENT_BYTES)
            observed = hashlib.sha256(raw).hexdigest()
            if observed != row["current_sha256"]:
                raise JobDocumentIntegrityError("stored document hash mismatch")
            return JobDocumentSnapshot(
                schema_version=JOB_DOCUMENT_SCHEMA_VERSION,
                document_id=row["document_id"],
                document_schema=row["document_schema"],
                document_schema_version=int(row["document_schema_version"]),
                revision=int(row["revision"]),
                generation=row["generation"],
                change_token=row["current_sha256"],
                document=document,
                durable=True,
                deleted=bool(row["deleted"]),
                last_known_good_revision=(
                    None
                    if row["last_known_good_revision"] is None
                    else int(row["last_known_good_revision"])
                ),
                created_at_ns=int(row["created_at_ns"]),
                updated_at_ns=int(row["updated_at_ns"]),
            )
        except (TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
            if isinstance(exc, JobDocumentIntegrityError):
                raise
            raise JobDocumentIntegrityError("stored job document is invalid") from exc

    def _existing_command(
        self,
        connection: sqlite3.Connection,
        command_id: str,
        command_hash: str,
    ) -> JobDocumentSnapshot | None:
        row = connection.execute(
            "SELECT document_id,revision,command_sha256 FROM job_document_changes "
            "WHERE command_id=?",
            (command_id,),
        ).fetchone()
        if row is None:
            return None
        if row["command_sha256"] != command_hash:
            raise JobDocumentConflict("command_id was reused with different input")
        document = connection.execute(
            "SELECT * FROM job_documents WHERE document_id=?", (row["document_id"],)
        ).fetchone()
        if document is None:
            raise JobDocumentIntegrityError("command references a missing document")
        current = self._snapshot_from_row(document)
        if current.revision == int(row["revision"]):
            return current
        change = connection.execute(
            "SELECT * FROM job_document_changes WHERE document_id=? AND revision=?",
            (row["document_id"], row["revision"]),
        ).fetchone()
        if change is None:
            raise JobDocumentIntegrityError("command revision is missing")
        return self._historical_snapshot(document, change)

    def _historical_snapshot(
        self, document_row: sqlite3.Row, change_row: sqlite3.Row
    ) -> JobDocumentSnapshot:
        raw = bytes(change_row["snapshot_json"])
        if hashlib.sha256(raw).hexdigest() != change_row["snapshot_sha256"]:
            raise JobDocumentIntegrityError("historical document hash mismatch")
        value = loads_bounded_json(raw, max_bytes=MAX_JOB_DOCUMENT_BYTES)
        return JobDocumentSnapshot(
            schema_version=JOB_DOCUMENT_SCHEMA_VERSION,
            document_id=document_row["document_id"],
            document_schema=document_row["document_schema"],
            document_schema_version=int(change_row["document_schema_version"]),
            revision=int(change_row["revision"]),
            generation=document_row["generation"],
            change_token=change_row["snapshot_sha256"],
            document=value,
            durable=True,
            deleted=bool(change_row["deleted"]),
            last_known_good_revision=(
                None
                if change_row["last_known_good_revision"] is None
                else int(change_row["last_known_good_revision"])
            ),
            created_at_ns=int(document_row["created_at_ns"]),
            updated_at_ns=int(change_row["changed_at_ns"]),
        )

    def create(
        self,
        document_id: str,
        document: Mapping[str, Any],
        *,
        document_schema: str,
        document_schema_version: int,
        command_id: str,
        created_at_ns: int | None = None,
        before_commit: Callable[[], None] | None = None,
    ) -> JobDocumentSnapshot:
        normalized_id = _id(document_id, "document_id")
        normalized_schema = _schema(document_schema)
        _positive(document_schema_version, "document_schema_version")
        normalized_command = _id(command_id, "command_id")
        value, raw, digest = _document(document)
        observed_at = time.time_ns() if created_at_ns is None else _positive(created_at_ns, "created_at_ns")
        generation = "gen-" + uuid.uuid4().hex
        command = {
            "action": "create",
            "document_id": normalized_id,
            "document_schema": normalized_schema,
            "document_schema_version": document_schema_version,
            "document_sha256": digest,
        }
        command_hash = self._command_hash(command)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                replay = self._existing_command(connection, normalized_command, command_hash)
                if replay is not None:
                    connection.execute("COMMIT")
                    return replay
                if connection.execute(
                    "SELECT 1 FROM job_documents WHERE document_id=?", (normalized_id,)
                ).fetchone() is not None:
                    raise JobDocumentConflict("document_id already exists")
                connection.execute(
                    "INSERT INTO job_documents "
                    "(document_id,document_schema,document_schema_version,revision,generation,"
                    "current_json,current_sha256,deleted,last_known_good_revision,created_at_ns,updated_at_ns) "
                    "VALUES (?,?,?,?,?,?,?,0,1,?,?)",
                    (
                        normalized_id,
                        normalized_schema,
                        document_schema_version,
                        1,
                        generation,
                        raw,
                        digest,
                        observed_at,
                        observed_at,
                    ),
                )
                self._insert_change(
                    connection,
                    document_id=normalized_id,
                    revision=1,
                    command_id=normalized_command,
                    command_hash=command_hash,
                    action="create",
                    document_schema_version=document_schema_version,
                    raw=raw,
                    digest=digest,
                    changed_at_ns=observed_at,
                    migration_id=None,
                    deleted=False,
                    last_known_good_revision=1,
                )
                row = connection.execute(
                    "SELECT * FROM job_documents WHERE document_id=?", (normalized_id,)
                ).fetchone()
                if row is None:
                    raise JobDocumentIntegrityError(
                        "created job document row is missing"
                    )
                if before_commit is not None:
                    before_commit()
                connection.execute("COMMIT")
                _ = value
                return self._snapshot_from_row(row)
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _insert_change(
        connection: sqlite3.Connection,
        *,
        document_id: str,
        revision: int,
        command_id: str,
        command_hash: str,
        action: str,
        document_schema_version: int,
        raw: bytes,
        digest: str,
        changed_at_ns: int,
        migration_id: str | None,
        deleted: bool,
        last_known_good_revision: int | None,
    ) -> None:
        connection.execute(
            "INSERT INTO job_document_changes "
            "(document_id,revision,command_id,command_sha256,action,document_schema_version,"
            "snapshot_json,snapshot_sha256,changed_at_ns,migration_id,deleted,"
            "last_known_good_revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                document_id,
                revision,
                command_id,
                command_hash,
                action,
                document_schema_version,
                raw,
                digest,
                changed_at_ns,
                migration_id,
                int(deleted),
                last_known_good_revision,
            ),
        )

    def load(
        self,
        document_id: str,
        *,
        revision: int | None = None,
        include_deleted: bool = False,
    ) -> JobDocumentSnapshot:
        normalized = _id(document_id, "document_id")
        if revision is not None:
            _positive(revision, "revision")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM job_documents WHERE document_id=?", (normalized,)
            ).fetchone()
            if row is None:
                raise KeyError("job document is missing")
            if revision is None:
                snapshot = self._snapshot_from_row(row)
            else:
                change = connection.execute(
                    "SELECT * FROM job_document_changes WHERE document_id=? AND revision=?",
                    (normalized, revision),
                ).fetchone()
                if change is None:
                    raise KeyError("job document revision is missing")
                snapshot = self._historical_snapshot(row, change)
        if snapshot.deleted and not include_deleted:
            raise KeyError("job document is deleted")
        return snapshot

    def enumerate_current(
        self,
        *,
        after_document_id: str | None = None,
        document_schema: str | None = None,
        owner_id: str | None = None,
        include_deleted: bool = False,
        newest_first: bool = False,
        limit: int = MAX_JOB_DOCUMENT_ENUMERATION_PAGE,
    ) -> tuple[JobDocumentSnapshot, ...]:
        """Return a bounded keyset page of current durable snapshots."""

        normalized_cursor = (
            None
            if after_document_id is None
            else _id(after_document_id, "after_document_id")
        )
        normalized_schema = (
            None if document_schema is None else _schema(document_schema)
        )
        if owner_id is not None and (
            not isinstance(owner_id, str) or not owner_id
            or len(owner_id.encode("utf-8")) > 192
        ):
            raise ValueError("owner_id must be bounded nonempty text")
        if not isinstance(include_deleted, bool):
            raise TypeError("include_deleted must be boolean")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_JOB_DOCUMENT_ENUMERATION_PAGE
        ):
            raise ValueError("enumeration limit is invalid")

        if type(newest_first) is not bool:
            raise TypeError("newest_first must be boolean")
        clauses: list[str] = []
        parameters: list[str | int] = []
        if normalized_cursor is not None:
            if newest_first:
                cursor = self.load(normalized_cursor, include_deleted=True)
                if ((normalized_schema is not None and cursor.document_schema != normalized_schema)
                        or (owner_id is not None and cursor.document.get("owner_id") != owner_id)):
                    raise ValueError("enumeration cursor is outside this owner and schema")
                clauses.append("(created_at_ns < ? OR (created_at_ns = ? AND document_id COLLATE BINARY < ?))")
                parameters.extend((cursor.created_at_ns, cursor.created_at_ns, normalized_cursor))
            else:
                clauses.append("document_id COLLATE BINARY > ?")
                parameters.append(normalized_cursor)
        if normalized_schema is not None:
            clauses.append("document_schema COLLATE BINARY = ?")
            parameters.append(normalized_schema)
        if owner_id is not None:
            clauses.append("json_extract(CAST(current_json AS TEXT), '$.owner_id') COLLATE BINARY = ?")
            parameters.append(owner_id)
        if not include_deleted:
            clauses.append("deleted=0")
        where = "" if not clauses else " WHERE " + " AND ".join(clauses)
        parameters.append(limit)

        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM job_documents"
                + where
                + (" ORDER BY created_at_ns DESC, document_id COLLATE BINARY DESC LIMIT ?"
                   if newest_first else " ORDER BY document_id COLLATE BINARY ASC LIMIT ?"),
                parameters,
            ).fetchall()
        return tuple(self._snapshot_from_row(row) for row in rows)

    def save(
        self,
        document_id: str,
        document: Mapping[str, Any],
        *,
        expected_revision: int,
        command_id: str,
        changed_at_ns: int | None = None,
        before_commit: Callable[[], None] | None = None,
    ) -> JobDocumentSnapshot:
        return self._write(
            document_id,
            document,
            expected_revision=expected_revision,
            command_id=command_id,
            action="save",
            changed_at_ns=changed_at_ns,
            before_commit=before_commit,
        )

    def _write(
        self,
        document_id: str,
        document: Mapping[str, Any],
        *,
        expected_revision: int,
        command_id: str,
        action: str,
        changed_at_ns: int | None,
        document_schema_version: int | None = None,
        migration_id: str | None = None,
        last_known_good_revision: int | None = None,
        deleted: bool = False,
        before_commit: Callable[[], None] | None = None,
    ) -> JobDocumentSnapshot:
        normalized_id = _id(document_id, "document_id")
        _positive(expected_revision, "expected_revision")
        normalized_command = _id(command_id, "command_id")
        value, raw, digest = _document(document)
        observed_at = time.time_ns() if changed_at_ns is None else _positive(changed_at_ns, "changed_at_ns")
        command = {
            "action": action,
            "document_id": normalized_id,
            "expected_revision": expected_revision,
            "document_sha256": digest,
            "document_schema_version": document_schema_version,
            "migration_id": migration_id,
            "last_known_good_revision": last_known_good_revision,
            "deleted": deleted,
        }
        command_hash = self._command_hash(command)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                replay = self._existing_command(connection, normalized_command, command_hash)
                if replay is not None:
                    connection.execute("COMMIT")
                    return replay
                row = connection.execute(
                    "SELECT * FROM job_documents WHERE document_id=?", (normalized_id,)
                ).fetchone()
                if row is None:
                    raise KeyError("job document is missing")
                current = self._snapshot_from_row(row)
                if current.deleted:
                    raise JobDocumentConflict(
                        "job document is deleted", current_revision=current.revision
                    )
                if current.revision != expected_revision:
                    raise JobDocumentConflict(
                        "job document revision mismatch",
                        current_revision=current.revision,
                    )
                next_revision = current.revision + 1
                next_schema_version = (
                    current.document_schema_version
                    if document_schema_version is None
                    else _positive(document_schema_version, "document_schema_version")
                )
                lkg = (
                    current.last_known_good_revision
                    if last_known_good_revision is None
                    else last_known_good_revision
                )
                if lkg is not None and not 1 <= lkg <= next_revision:
                    raise ValueError("last-known-good revision is invalid")
                connection.execute(
                    "UPDATE job_documents SET document_schema_version=?,revision=?,current_json=?,"
                    "current_sha256=?,deleted=?,last_known_good_revision=?,updated_at_ns=? "
                    "WHERE document_id=?",
                    (
                        next_schema_version,
                        next_revision,
                        raw,
                        digest,
                        int(deleted),
                        lkg,
                        observed_at,
                        normalized_id,
                    ),
                )
                self._insert_change(
                    connection,
                    document_id=normalized_id,
                    revision=next_revision,
                    command_id=normalized_command,
                    command_hash=command_hash,
                    action=action,
                    document_schema_version=next_schema_version,
                    raw=raw,
                    digest=digest,
                    changed_at_ns=observed_at,
                    migration_id=migration_id,
                    deleted=deleted,
                    last_known_good_revision=lkg,
                )
                accepted_row = connection.execute(
                    "SELECT * FROM job_documents WHERE document_id=?", (normalized_id,)
                ).fetchone()
                if accepted_row is None:
                    raise JobDocumentIntegrityError(
                        "accepted job document row is missing"
                    )
                if before_commit is not None:
                    before_commit()
                connection.execute("COMMIT")
                _ = value
                return self._snapshot_from_row(accepted_row)
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def mark_last_known_good(
        self,
        document_id: str,
        *,
        expected_revision: int,
        command_id: str,
        changed_at_ns: int | None = None,
    ) -> JobDocumentSnapshot:
        current = self.load(document_id)
        if current.revision != expected_revision:
            raise JobDocumentConflict(
                "job document revision mismatch", current_revision=current.revision
            )
        return self._write(
            document_id,
            current.document,
            expected_revision=expected_revision,
            command_id=command_id,
            action="mark_lkg",
            changed_at_ns=changed_at_ns,
            last_known_good_revision=expected_revision,
        )

    def recover(
        self,
        document_id: str,
        *,
        expected_revision: int,
        command_id: str,
        revision: int | None = None,
        changed_at_ns: int | None = None,
    ) -> JobDocumentSnapshot:
        current = self.load(document_id)
        if current.revision != expected_revision:
            raise JobDocumentConflict(
                "job document revision mismatch", current_revision=current.revision
            )
        target_revision = (
            current.last_known_good_revision if revision is None else revision
        )
        if target_revision is None:
            raise JobDocumentConflict("job document has no last-known-good revision")
        target = self.load(document_id, revision=target_revision, include_deleted=False)
        return self._write(
            document_id,
            target.document,
            expected_revision=expected_revision,
            command_id=command_id,
            action="recover",
            changed_at_ns=changed_at_ns,
            document_schema_version=target.document_schema_version,
            last_known_good_revision=target_revision,
        )

    def migrate(
        self,
        document_id: str,
        *,
        expected_revision: int,
        target_schema_version: int,
        command_id: str,
        migrations: JobDocumentMigrationRegistry,
        changed_at_ns: int | None = None,
    ) -> JobDocumentSnapshot:
        if not isinstance(migrations, JobDocumentMigrationRegistry):
            raise TypeError("migrations must be a JobDocumentMigrationRegistry")
        current = self.load(document_id)
        if current.revision != expected_revision:
            raise JobDocumentConflict(
                "job document revision mismatch", current_revision=current.revision
            )
        value: Mapping[str, Any] = current.document
        migration_ids: list[str] = []
        for _version, migration_id, handler in migrations.path(
            current.document_schema,
            current.document_schema_version,
            target_schema_version,
        ):
            result = handler(value)
            value, _raw, _digest = _document(result)
            migration_ids.append(migration_id)
        composite_id = "migration-" + hashlib.sha256(
            "\0".join(migration_ids).encode("utf-8")
        ).hexdigest()[:24]
        return self._write(
            document_id,
            value,
            expected_revision=expected_revision,
            command_id=command_id,
            action="migrate",
            changed_at_ns=changed_at_ns,
            document_schema_version=target_schema_version,
            migration_id=composite_id,
        )

    def delete(
        self,
        document_id: str,
        *,
        expected_revision: int,
        command_id: str,
        confirmation: str,
        changed_at_ns: int | None = None,
    ) -> JobDocumentSnapshot:
        normalized = _id(document_id, "document_id")
        if confirmation != f"delete:{normalized}:{expected_revision}":
            raise ValueError("job-document deletion requires exact revision confirmation")
        current = self.load(normalized)
        return self._write(
            normalized,
            current.document,
            expected_revision=expected_revision,
            command_id=command_id,
            action="delete",
            changed_at_ns=changed_at_ns,
            deleted=True,
        )

    def history(
        self,
        document_id: str,
        *,
        after_revision: int = 0,
        limit: int = 100,
    ) -> tuple[JobDocumentChange, ...]:
        normalized = _id(document_id, "document_id")
        _nonnegative(after_revision, "after_revision")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_JOB_DOCUMENT_HISTORY_PAGE:
            raise ValueError("history limit is invalid")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT document_id,revision,command_id,action,document_schema_version,"
                "snapshot_sha256,changed_at_ns,migration_id FROM job_document_changes "
                "WHERE document_id=? AND revision>? ORDER BY revision LIMIT ?",
                (normalized, after_revision, limit),
            ).fetchall()
        return tuple(
            JobDocumentChange(
                document_id=row["document_id"],
                revision=int(row["revision"]),
                command_id=row["command_id"],
                action=row["action"],
                document_schema_version=int(row["document_schema_version"]),
                change_token=row["snapshot_sha256"],
                changed_at_ns=int(row["changed_at_ns"]),
                migration_id=row["migration_id"],
            )
            for row in rows
        )


class TransientJobDocumentStore:
    """Explicit process-local scratch documents; never mistaken for durable state."""

    def __init__(self, *, max_documents: int = MAX_TRANSIENT_JOB_DOCUMENTS) -> None:
        if isinstance(max_documents, bool) or not isinstance(max_documents, int) or not 1 <= max_documents <= MAX_TRANSIENT_JOB_DOCUMENTS:
            raise ValueError("max_documents is invalid")
        self.max_documents = max_documents
        self._documents: dict[str, JobDocumentSnapshot] = {}
        self._lock = threading.RLock()

    def create(
        self,
        document_id: str,
        document: Mapping[str, Any],
        *,
        document_schema: str,
        document_schema_version: int,
        created_at_ns: int | None = None,
    ) -> JobDocumentSnapshot:
        normalized = _id(document_id, "document_id")
        schema = _schema(document_schema)
        _positive(document_schema_version, "document_schema_version")
        value, _raw, digest = _document(document)
        observed = time.time_ns() if created_at_ns is None else _positive(created_at_ns, "created_at_ns")
        with self._lock:
            if normalized in self._documents:
                raise JobDocumentConflict("transient document already exists")
            if len(self._documents) >= self.max_documents:
                raise JobDocumentError("transient document store is full")
            snapshot = JobDocumentSnapshot(
                schema_version=JOB_DOCUMENT_SCHEMA_VERSION,
                document_id=normalized,
                document_schema=schema,
                document_schema_version=document_schema_version,
                revision=1,
                generation="transient-" + uuid.uuid4().hex,
                change_token=digest,
                document=value,
                durable=False,
                deleted=False,
                last_known_good_revision=None,
                created_at_ns=observed,
                updated_at_ns=observed,
            )
            self._documents[normalized] = snapshot
            return snapshot

    def load(self, document_id: str) -> JobDocumentSnapshot:
        with self._lock:
            try:
                return self._documents[_id(document_id, "document_id")]
            except KeyError:
                raise KeyError("transient document is missing") from None

    def save(
        self,
        document_id: str,
        document: Mapping[str, Any],
        *,
        expected_revision: int,
        changed_at_ns: int | None = None,
    ) -> JobDocumentSnapshot:
        value, _raw, digest = _document(document)
        observed = time.time_ns() if changed_at_ns is None else _positive(changed_at_ns, "changed_at_ns")
        with self._lock:
            current = self.load(document_id)
            if current.revision != expected_revision:
                raise JobDocumentConflict(
                    "transient document revision mismatch",
                    current_revision=current.revision,
                )
            accepted = JobDocumentSnapshot(
                **{
                    **current.as_dict(),
                    "revision": current.revision + 1,
                    "change_token": digest,
                    "document": value,
                    "updated_at_ns": observed,
                }
            )
            self._documents[current.document_id] = accepted
            return accepted

    def discard(self, document_id: str) -> bool:
        with self._lock:
            return self._documents.pop(_id(document_id, "document_id"), None) is not None


__all__ = [
    "JOB_DOCUMENT_SCHEMA_VERSION",
    "JOB_DOCUMENT_STORE_SCHEMA_VERSION",
    "MAX_JOB_DOCUMENT_BYTES",
    "MAX_JOB_DOCUMENT_ENUMERATION_PAGE",
    "MAX_JOB_DOCUMENT_HISTORY_PAGE",
    "MAX_TRANSIENT_JOB_DOCUMENTS",
    "DurableJobDocumentStore",
    "JobDocumentChange",
    "JobDocumentConflict",
    "JobDocumentError",
    "JobDocumentIntegrityError",
    "JobDocumentMigrationRegistry",
    "JobDocumentSnapshot",
    "MigrationHandler",
    "TransientJobDocumentStore",
]
