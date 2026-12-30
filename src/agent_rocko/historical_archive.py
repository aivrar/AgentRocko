"""Permission-filtered historical recall projected from canonical harness events."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from .bounded_json import loads_bounded_json
from .harness_artifacts import ImmutableHarnessArtifact, ImmutableHarnessArtifactStore
from .history_index_recovery import open_history_index
from .history_pages import HISTORY_PAGE_BYTES, RECALL_DEFAULT_BYTES, RECALL_MAX_BYTES, encoded_size, recall_slice
from .harness_event_store import HarnessBranchPurgedError, HarnessEvent, HarnessEventStore, session_stream_id


HISTORICAL_ARCHIVE_SCHEMA_VERSION = 1
# Wave 19: streams whose canonical history was purged with a retired branch. Written in the transaction that drops
# their rows; refresh never binds one of them again (an index made before Wave 19 gains the table on open).
_PURGED_STREAMS_SCHEMA = ("CREATE TABLE IF NOT EXISTS historical_purged_streams ("
                          "stream_id TEXT PRIMARY KEY, purged_at_ms INTEGER NOT NULL)")
# What status() verified in each unchanged branch file, so a restart doesn't open hundreds of them again. Optional:
# without the table (or with an unwritable index) every file is simply read. A row goes with its stream's row.
_BOUNDARIES_SCHEMA = ("CREATE TABLE IF NOT EXISTS historical_verified_boundaries ("
                      "stream_id TEXT PRIMARY KEY REFERENCES historical_streams(stream_id) ON DELETE CASCADE, "
                      "boundary_json TEXT NOT NULL)")
MAX_HISTORICAL_BINDING_PATHS = 128
MAX_HISTORICAL_PATH_DEPTH = 8
MAX_HISTORICAL_CONTENT_BYTES = 1_048_576
MAX_HISTORICAL_EXCERPT_BYTES = 2_048
MAX_HISTORICAL_QUERY_BYTES = 4_096
MAX_HISTORICAL_QUERY_RESULTS = 200
MAX_HISTORICAL_REFRESH_EVENTS = 100_000
HISTORICAL_EVENT_PAGE_SIZE = 1_000

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_EVENT_TYPE = re.compile(r"\A[a-z][a-z0-9]*(?:[._-][a-z0-9]+){0,31}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class HistoricalArchiveError(RuntimeError):
    """Base historical archive failure."""


class HistoricalArchiveBusyError(HistoricalArchiveError):
    """Raised when a cold history index status check is warming up or interrupted."""


class HistoricalArchiveIntegrityError(HistoricalArchiveError):
    """Raised when the projection disagrees with canonical event history."""


class HistoricalArchiveStaleCursor(HistoricalArchiveError):
    """Raised when a cursor belongs to an older archive generation or query."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _event_type(value: Any) -> str:
    if not isinstance(value, str) or _EVENT_TYPE.fullmatch(value) is None:
        raise ValueError("event_type must be a normalized bounded identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds {maximum}")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _strict(value: Any, field: str, expected: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [name for name in expected if name not in value]
    unexpected = sorted(key for key in value if key not in expected)
    if missing or unexpected:
        raise ValueError(
            f"{field} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {name: value[name] for name in expected}


def _identifiers(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > 10_000:
        raise ValueError(f"{field} exceeds its item limit")
    if len(result) != len(set(result)):
        raise ValueError(f"{field} must contain unique values")
    return result


MAX_HISTORICAL_STREAM_SCOPE = 10_000
_SCOPE_CHUNK = 500


def _stream_scope(value: Any) -> tuple[str, ...]:
    """Validate a caller-readable stream scope, keeping first-seen order."""

    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Collection):
        raise TypeError("stream_ids must be a collection of stream identifiers")
    result = tuple(dict.fromkeys(_identifier(item, "stream_id") for item in value))
    if len(result) > MAX_HISTORICAL_STREAM_SCOPE:
        raise ValueError("stream_ids exceeds its item limit")
    return result


def _scope_chunks(scope: tuple[str, ...]) -> Iterable[tuple[str, tuple[str, ...]]]:
    """Yield SQL placeholder lists and arguments in SQLite-safe chunks."""

    for start in range(0, len(scope), _SCOPE_CHUNK):
        chunk = scope[start:start + _SCOPE_CHUNK]
        yield ",".join("?" * len(chunk)), chunk


def _scoped_bindings(connection: sqlite3.Connection, scope: tuple[str, ...]) -> list[Any]:
    rows: list[Any] = []
    for marks, chunk in _scope_chunks(scope):
        rows.extend(
            connection.execute(
                f"SELECT * FROM historical_streams WHERE stream_id IN ({marks})", chunk
            ).fetchall()
        )
    return sorted(rows, key=lambda row: row["stream_id"])


def _scoped_counts(connection: sqlite3.Connection, scope: tuple[str, ...]) -> tuple[int, int]:
    documents = 0
    fts_documents = 0
    for marks, chunk in _scope_chunks(scope):
        documents += int(
            connection.execute(
                f"SELECT count(*) FROM historical_documents WHERE stream_id IN ({marks})", chunk
            ).fetchone()[0]
        )
        fts_documents += int(
            connection.execute(
                "SELECT count(*) FROM historical_fts WHERE document_key IN "
                f"(SELECT document_key FROM historical_documents WHERE stream_id IN ({marks}))",
                chunk,
            ).fetchone()[0]
        )
    return documents, fts_documents


def _bounded_content(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("historical content must be nonempty text")
    if len(value.encode("utf-8")) > MAX_HISTORICAL_CONTENT_BYTES:
        raise ValueError("historical content exceeds its byte limit")
    return value


def _bounded_excerpt(value: str) -> str:
    data = value[:MAX_HISTORICAL_EXCERPT_BYTES].encode("utf-8")
    return data[:MAX_HISTORICAL_EXCERPT_BYTES].decode("utf-8", "ignore")


def _query_terms(query: str) -> tuple[str, ...]:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be nonempty text")
    if len(query.encode("utf-8")) > MAX_HISTORICAL_QUERY_BYTES:
        raise ValueError("query exceeds its byte limit")
    terms: list[str] = []
    current: list[str] = []
    for character in query:
        if character.isalnum() or character in "_./:-":
            current.append(character)
        elif current:
            terms.append("".join(current))
            current = []
    if current:
        terms.append("".join(current))
    normalized = tuple(term for term in terms if any(item.isalnum() for item in term))
    if not normalized:
        raise ValueError("query contains no searchable terms")
    return normalized[:32]


def _fts_query(terms: Sequence[str], *, match_any: bool = False) -> str:
    # Wave 16: match_any joins the same quoted literals with OR; bm25 still ranks rows matching more terms first.
    return (" OR " if match_any else " AND ").join('"' + term.replace('"', '""') + '"' for term in terms)


def _cursor_encode(generation: int, query_sha256: str, offset: int, epoch: str | None) -> str:
    payload = {"generation": generation, "query_sha256": query_sha256, "offset": offset}
    if epoch is not None:
        payload["epoch"] = epoch
    encoded = _canonical_json(payload)
    envelope = {"payload": payload, "sha256": hashlib.sha256(encoded).hexdigest()}
    return base64.urlsafe_b64encode(_canonical_json(envelope)).decode("ascii").rstrip("=")


def _cursor_decode(cursor: str, query_sha256: str) -> tuple[int, int, str | None]:
    if not isinstance(cursor, str) or not 0 < len(cursor) <= 4096:
        raise ValueError("cursor must be nonempty text")
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        envelope = loads_bounded_json(raw, max_bytes=4_096)
        fields = _strict(envelope, "cursor", ("payload", "sha256"))
        keys = ("generation", "query_sha256", "offset")
        if "epoch" in fields["payload"]:
            keys += ("epoch",)
            _sha256(fields["payload"]["epoch"], "cursor.epoch")
        payload = _strict(
            fields["payload"],
            "cursor.payload",
            keys,
        )
        if hashlib.sha256(_canonical_json(payload)).hexdigest() != fields["sha256"]:
            raise ValueError("cursor hash mismatch")
    except Exception as exc:
        raise ValueError("cursor is malformed") from exc
    if payload["query_sha256"] != query_sha256:
        raise HistoricalArchiveStaleCursor(
            "cursor belongs to another archive generation or query"
        )
    offset = _nonnegative(payload["offset"], "cursor.offset")
    if offset > 2**63 - 1:
        raise ValueError("cursor offset exceeds the archive bound")
    return _nonnegative(payload["generation"], "cursor.generation"), offset, payload.get("epoch")


@dataclass(frozen=True)
class HistoricalContentPath:
    event_type: str
    path: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_type", _event_type(self.event_type))
        if not isinstance(self.path, tuple):
            raise TypeError("path must be a tuple")
        if not self.path or len(self.path) > MAX_HISTORICAL_PATH_DEPTH:
            raise ValueError("path depth is outside its bound")
        for item in self.path:
            _identifier(item, "path component")

    def as_dict(self) -> dict[str, Any]:
        return {"event_type": self.event_type, "path": list(self.path)}

    @classmethod
    def from_dict(cls, value: Any) -> "HistoricalContentPath":
        fields = _strict(value, "content_path", ("event_type", "path"))
        path = fields["path"]
        if isinstance(path, (str, bytes, bytearray)) or not isinstance(path, Sequence):
            raise TypeError("content_path.path must be an array")
        return cls(fields["event_type"], tuple(path))


@dataclass(frozen=True)
class HistoricalStreamBinding:
    schema_version: int
    stream_id: str
    capsule_id: str
    content_paths: tuple[HistoricalContentPath, ...]

    def __post_init__(self) -> None:
        if self.schema_version != HISTORICAL_ARCHIVE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.stream_id, "stream_id")
        _identifier(self.capsule_id, "capsule_id")
        if not isinstance(self.content_paths, tuple) or not self.content_paths:
            raise ValueError("content_paths must be a nonempty tuple")
        if len(self.content_paths) > MAX_HISTORICAL_BINDING_PATHS:
            raise ValueError("content_paths exceeds its item limit")
        if any(not isinstance(item, HistoricalContentPath) for item in self.content_paths):
            raise TypeError("content_paths must contain HistoricalContentPath values")
        normalized = tuple(
            sorted(self.content_paths, key=lambda item: (item.event_type, item.path))
        )
        if len({(item.event_type, item.path) for item in normalized}) != len(normalized):
            raise ValueError("content_paths must be unique")
        object.__setattr__(self, "content_paths", normalized)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "stream_id": self.stream_id,
            "capsule_id": self.capsule_id,
            "content_paths": [item.as_dict() for item in self.content_paths],
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "HistoricalStreamBinding":
        fields = _strict(value, "stream_binding", tuple(cls.__dataclass_fields__))
        paths = fields["content_paths"]
        if isinstance(paths, (str, bytes, bytearray)) or not isinstance(paths, Sequence):
            raise TypeError("content_paths must be an array")
        return cls(
            fields["schema_version"],
            fields["stream_id"],
            fields["capsule_id"],
            tuple(HistoricalContentPath.from_dict(item) for item in paths),
        )


def default_chat_history_binding(
    stream_id: str, capsule_id: str
) -> HistoricalStreamBinding:
    return HistoricalStreamBinding(
        HISTORICAL_ARCHIVE_SCHEMA_VERSION,
        stream_id,
        capsule_id,
        tuple(
            HistoricalContentPath(event_type, ("content",))
            for event_type in (
                "context.system",
                "chat.user.message",
                "chat.notification.message",
                "chat.context.imported",
                "chat.assistant.message",
                "operation.objective.accepted",
                "operation.constraint.accepted",
                "operation.inspection.completed",
                "operation.steer.accepted",
            )
        ),
    )


@dataclass(frozen=True)
class HistoricalRecallAuthority:
    caller_id: str
    readable_capsule_ids: tuple[str, ...]
    readable_stream_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.caller_id, "caller_id")
        object.__setattr__(
            self,
            "readable_capsule_ids",
            _identifiers(self.readable_capsule_ids, "readable_capsule_id"),
        )
        object.__setattr__(
            self,
            "readable_stream_ids",
            _identifiers(self.readable_stream_ids, "readable_stream_id"),
        )

    def permits(self, *, capsule_id: str, stream_id: str) -> bool:
        return (
            capsule_id in self.readable_capsule_ids
            and stream_id in self.readable_stream_ids
        )

    def chat_bindings(self, agent_graph):
        for capsule in agent_graph.snapshot().capsules:
            stream = session_stream_id(capsule.session)
            if self.permits(capsule_id=capsule.capsule_id, stream_id=stream):
                yield default_chat_history_binding(stream, capsule.capsule_id)

    def recheck(self, current):
        if (current.caller_id != self.caller_id
                or not set(self.readable_capsule_ids).issubset(current.readable_capsule_ids)
                or not set(self.readable_stream_ids).issubset(current.readable_stream_ids)):
            raise PermissionError("Conversation history permissions changed during the read")


@dataclass(frozen=True)
class HistoricalArchiveRefreshResult:
    generation: int
    stream_id: str
    capsule_id: str
    indexed_events: int
    indexed_documents: int
    indexed_sequence: int
    stream_sequence: int
    has_more: bool
    binding_sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "stream_id": self.stream_id,
            "capsule_id": self.capsule_id,
            "indexed_events": self.indexed_events,
            "indexed_documents": self.indexed_documents,
            "indexed_sequence": self.indexed_sequence,
            "stream_sequence": self.stream_sequence,
            "has_more": self.has_more,
            "binding_sha256": self.binding_sha256,
        }


@dataclass(frozen=True)
class HistoricalRecallHit:
    capsule_id: str
    stream_id: str
    sequence: int
    event_type: str
    occurred_at_ns: int
    event_hash: str
    payload_sha256: str
    content_sha256: str
    receipt_sha256: str
    score_microunits: int
    excerpt: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "capsule_id": self.capsule_id,
            "stream_id": self.stream_id,
            "sequence": self.sequence,
            "event_type": self.event_type,
            "occurred_at_ns": self.occurred_at_ns,
            "event_hash": self.event_hash,
            "payload_sha256": self.payload_sha256,
            "content_sha256": self.content_sha256,
            "receipt_sha256": self.receipt_sha256,
            "score_microunits": self.score_microunits,
            "excerpt": self.excerpt,
        }


@dataclass(frozen=True)
class HistoricalRecallPage:
    generation: int
    query_sha256: str
    hits: tuple[HistoricalRecallHit, ...]
    next_cursor: str | None
    truncated: bool
    behind_capsule: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "query_sha256": self.query_sha256,
            "hits": [item.as_dict() for item in self.hits],
            "next_cursor": self.next_cursor,
            "truncated": self.truncated,
            **({"index_behind": True, "next_read": {"action": "refresh", "capsule_id": self.behind_capsule},
                "guidance": "Index catch-up is incomplete. Refresh the indicated capsule or repeat the first search page."}
               if self.behind_capsule is not None else {}),
        }


@dataclass(frozen=True)
class HistoricalRecallDocument:
    capsule_id: str
    stream_id: str
    sequence: int
    event_type: str
    event_hash: str
    payload_sha256: str
    content: str
    content_sha256: str
    receipt_sha256: str
    page: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "capsule_id": self.capsule_id,
            "stream_id": self.stream_id,
            "sequence": self.sequence,
            "event_type": self.event_type,
            "event_hash": self.event_hash,
            "payload_sha256": self.payload_sha256,
            **(self.page or {}),
            "content": self.content,
            "content_sha256": self.content_sha256,
            "receipt_sha256": self.receipt_sha256,
        }


def _extract_content(event: HarnessEvent, binding: HistoricalStreamBinding) -> str | None:
    values: list[str] = []
    for rule in binding.content_paths:
        if rule.event_type != event.event_type:
            continue
        value: Any = event.payload
        for component in rule.path:
            if not isinstance(value, Mapping) or component not in value:
                value = None
                break
            value = value[component]
        if isinstance(value, str) and value:
            values.append(value)
        elif (
            isinstance(value, Sequence)
            and not isinstance(value, (str, bytes, bytearray))
            and all(isinstance(item, str) and item for item in value)
        ):
            values.extend(value)
        elif value is not None:
            raise HistoricalArchiveIntegrityError(
                "configured historical content path is not text or an array of text"
            )
    if not values:
        return None
    return _bounded_content("\n".join(values))


def _receipt(
    *,
    binding_sha256: str,
    event: HarnessEvent,
    content_sha256: str,
) -> str:
    material = {
        "schema_version": HISTORICAL_ARCHIVE_SCHEMA_VERSION,
        "binding_sha256": binding_sha256,
        "stream_id": event.stream_id,
        "sequence": event.sequence,
        "event_hash": event.event_hash,
        "payload_sha256": event.payload_sha256,
        "content_sha256": content_sha256,
    }
    return hashlib.sha256(_canonical_json(material)).hexdigest()


class _Boundary(NamedTuple):
    indexed_hash: str | None
    stream_sequence: int
    stream_head_hash: str | None


# A file changed this recently may change again within one tick of its clock, so its state is not relied on yet.
_SETTLED_FILE_NS = 2_000_000_000
_MAX_VERIFIED_BOUNDARIES = 10_000
_BOUNDARY_FLUSH_BATCH = 64
_COLD_STATUS_WAIT_SECONDS = 0.25


class HistoricalArchiveIndex:
    """Rebuildable SQLite/FTS projection; canonical events remain authoritative."""

    def __init__(
        self,
        event_store: HarnessEventStore,
        database_path: str | Path,
        *,
        busy_timeout_ms: int = 5_000,
        artifacts: ImmutableHarnessArtifactStore | None = None,
        on_recovery=None,
    ) -> None:
        if not isinstance(event_store, HarnessEventStore):
            raise TypeError("event_store must be a HarnessEventStore")
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or busy_timeout_ms < 1
            or busy_timeout_ms > 60_000
        ):
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.on_recovery = on_recovery
        self.artifacts = artifacts
        self.event_store = event_store
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.busy_timeout_ms = busy_timeout_ms
        # stream id -> (branch file state, indexed sequence, head facts) status() already verified; see _boundary.
        self._boundary_lock = threading.RLock()
        self._cold_status_lock = threading.Lock()
        self._verified_boundaries: dict[str, tuple[Any, int, _Boundary]] = {}
        self._boundaries_loaded = False
        self._unsaved_boundaries: set[str] = set()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
        finally:
            connection.close()
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def _connect(self) -> sqlite3.Connection:
        return open_history_index(self.database_path, self._open_checked, self.on_recovery)

    def _open_checked(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1_000,
            isolation_level=None,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=FULL")
            if not self._has_tables(connection):
                self._initialize(connection)
            self._check_version(connection)
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                  "AND name='historical_purged_streams'").fetchone() is None:
                connection.execute(_PURGED_STREAMS_SCHEMA)
        except BaseException:
            connection.close()
            raise
        return connection

    @staticmethod
    def _has_tables(connection):
        return connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN "
            "('historical_metadata','historical_streams','historical_documents','historical_fts')"
        ).fetchone()[0] == 4

    def _initialize(self, connection: sqlite3.Connection) -> None:
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)
        connection.execute("BEGIN IMMEDIATE")
        try:
            if self._has_tables(connection):
                connection.commit()
                return
            schema = """
                CREATE TABLE IF NOT EXISTS historical_metadata (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    schema_version INTEGER NOT NULL,
                    generation INTEGER NOT NULL CHECK(generation>=0)
                );
                INSERT OR IGNORE INTO historical_metadata(singleton,schema_version,generation) VALUES (1,1,0);
                CREATE TABLE IF NOT EXISTS historical_streams (
                    stream_id TEXT PRIMARY KEY,
                    capsule_id TEXT NOT NULL,
                    binding_json BLOB NOT NULL,
                    binding_sha256 TEXT NOT NULL,
                    indexed_sequence INTEGER NOT NULL CHECK(indexed_sequence>=0),
                    indexed_head_hash TEXT,
                    stream_sequence INTEGER NOT NULL CHECK(stream_sequence>=0),
                    stream_head_hash TEXT,
                    updated_at_ns INTEGER NOT NULL CHECK(updated_at_ns>0)
                );
                CREATE TABLE IF NOT EXISTS historical_documents (
                    document_key TEXT PRIMARY KEY,
                    capsule_id TEXT NOT NULL,
                    stream_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL CHECK(sequence>0),
                    event_type TEXT NOT NULL,
                    occurred_at_ns INTEGER NOT NULL CHECK(occurred_at_ns>0),
                    event_hash TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    receipt_sha256 TEXT NOT NULL,
                    UNIQUE(stream_id,sequence),
                    FOREIGN KEY(stream_id) REFERENCES historical_streams(stream_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS historical_documents_scope
                    ON historical_documents(capsule_id,stream_id,occurred_at_ns);
                CREATE VIRTUAL TABLE IF NOT EXISTS historical_fts USING fts5(
                    document_key UNINDEXED,
                    content,
                    tokenize='unicode61'
                );
                """
            for statement in schema.split(";"):
                if statement.strip():
                    connection.execute(statement)
            self._check_version(connection)
            # A rebuilt projection can reach the same numeric generation with different rows.
            if "cursor_epoch" not in (row["name"] for row in connection.execute("PRAGMA table_info(historical_metadata)")):
                connection.execute("ALTER TABLE historical_metadata ADD COLUMN cursor_epoch TEXT")
            connection.execute("UPDATE historical_metadata SET cursor_epoch=lower(hex(randomblob(32))) WHERE singleton=1")
            # If only one table was lost, surviving stream cursors no longer prove coverage.
            connection.execute("DELETE FROM historical_fts")
            connection.execute("DELETE FROM historical_documents")
            connection.execute("DELETE FROM historical_streams")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _check_version(connection):
        row = connection.execute("SELECT schema_version FROM historical_metadata WHERE singleton=1").fetchone()
        if row is None or row["schema_version"] != HISTORICAL_ARCHIVE_SCHEMA_VERSION:
            raise HistoricalArchiveIntegrityError("historical archive schema version mismatch")

    @staticmethod
    def _generation(connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT generation FROM historical_metadata WHERE singleton=1"
        ).fetchone()
        if row is None:
            raise HistoricalArchiveIntegrityError("archive metadata is missing")
        return int(row["generation"])

    @staticmethod
    def _delete_stream_documents(
        connection: sqlite3.Connection, stream_id: str
    ) -> None:
        # Wave 19: document_key is UNINDEXED in the FTS table, so each per-key delete was a full scan; one statement
        # scans it once per stream.
        connection.execute(
            "DELETE FROM historical_fts WHERE document_key IN "
            "(SELECT document_key FROM historical_documents WHERE stream_id=?)",
            (stream_id,),
        )
        connection.execute(
            "DELETE FROM historical_documents WHERE stream_id=?", (stream_id,)
        )

    def refresh(
        self,
        binding: HistoricalStreamBinding,
        *,
        max_events: int = MAX_HISTORICAL_REFRESH_EVENTS,
    ) -> HistoricalArchiveRefreshResult:
        if not isinstance(binding, HistoricalStreamBinding):
            raise TypeError("binding must be a HistoricalStreamBinding")
        _positive(max_events, "max_events", maximum=MAX_HISTORICAL_REFRESH_EVENTS)
        binding_json = _canonical_json(binding.as_dict())
        binding_sha256 = binding.sha256()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            purged = getattr(self.event_store, "is_stream_purged", None)
            if connection.execute("SELECT 1 FROM historical_purged_streams WHERE stream_id=?",
                                  (binding.stream_id,)).fetchone() is not None or (
                    callable(purged) and purged(binding.stream_id)):
                # Wave 19: a purged stream is never bound again, not even as an empty row.
                generation = self._generation(connection)
                connection.commit()
                return HistoricalArchiveRefreshResult(
                    generation, binding.stream_id, binding.capsule_id, 0, 0, 0, 0, False, binding_sha256)
            stored = connection.execute(
                "SELECT * FROM historical_streams WHERE stream_id=?",
                (binding.stream_id,),
            ).fetchone()
            changed = False
            if stored is None:
                indexed_sequence = 0
                indexed_head_hash = None
            elif (
                stored["binding_sha256"] != binding_sha256
                or stored["capsule_id"] != binding.capsule_id
            ):
                self._delete_stream_documents(connection, binding.stream_id)
                indexed_sequence = 0
                indexed_head_hash = None
                changed = True
            else:
                observed_binding = HistoricalStreamBinding.from_dict(
                    loads_bounded_json(bytes(stored["binding_json"]), max_bytes=65_536)
                )
                if observed_binding.sha256() != stored["binding_sha256"]:
                    raise HistoricalArchiveIntegrityError("stored binding hash mismatch")
                indexed_sequence = int(stored["indexed_sequence"])
                indexed_head_hash = stored["indexed_head_hash"]
                # A refresh of an unchanged stream is a verified read. In DELETE
                # journal mode even a timestamp-only upsert forces disk syncs;
                # doing that for every old conversation made each UI search slow.
                if (int(stored["stream_sequence"]) == indexed_sequence
                        and stored["stream_head_hash"] == indexed_head_hash):
                    tail = self.event_store.read_stream_page(
                        binding.stream_id, after_sequence=indexed_sequence, limit=1,
                    )
                    if (not tail.events and tail.stream_sequence == indexed_sequence
                            and tail.stream_head_hash == indexed_head_hash):
                        generation = self._generation(connection)
                        connection.commit()
                        return HistoricalArchiveRefreshResult(
                            generation, binding.stream_id, binding.capsule_id,
                            0, 0, indexed_sequence, indexed_sequence, False, binding_sha256,
                        )

            connection.execute(
                "INSERT INTO historical_streams "
                "(stream_id,capsule_id,binding_json,binding_sha256,indexed_sequence,"
                "indexed_head_hash,stream_sequence,stream_head_hash,updated_at_ns) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(stream_id) DO UPDATE SET "
                "capsule_id=excluded.capsule_id,binding_json=excluded.binding_json,"
                "binding_sha256=excluded.binding_sha256,"
                "indexed_sequence=excluded.indexed_sequence,"
                "indexed_head_hash=excluded.indexed_head_hash,"
                "stream_sequence=excluded.stream_sequence,"
                "stream_head_hash=excluded.stream_head_hash,"
                "updated_at_ns=excluded.updated_at_ns",
                (
                    binding.stream_id,
                    binding.capsule_id,
                    binding_json,
                    binding_sha256,
                    indexed_sequence,
                    indexed_head_hash,
                    indexed_sequence,
                    indexed_head_hash,
                    time.time_ns(),
                ),
            )

            indexed_events = 0
            indexed_documents = 0
            stream_sequence = indexed_sequence
            stream_head_hash = indexed_head_hash
            while indexed_events < max_events:
                page = self.event_store.read_stream_page(
                    binding.stream_id,
                    after_sequence=indexed_sequence,
                    limit=min(
                        HISTORICAL_EVENT_PAGE_SIZE,
                        max_events - indexed_events,
                    ),
                )
                stream_sequence = page.stream_sequence
                stream_head_hash = page.stream_head_hash
                if page.events and page.events[0].previous_event_hash != indexed_head_hash:
                    raise HistoricalArchiveIntegrityError(
                        "archive cursor does not match canonical event chain"
                    )
                for event in page.events:
                    content = _extract_content(event, binding)
                    if content is not None:
                        content_sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
                        receipt_sha256 = _receipt(
                            binding_sha256=binding_sha256,
                            event=event,
                            content_sha256=content_sha256,
                        )
                        document_key = f"{event.stream_id}/{event.sequence}"
                        connection.execute(
                            "INSERT INTO historical_documents "
                            "(document_key,capsule_id,stream_id,sequence,event_type,"
                            "occurred_at_ns,event_hash,payload_sha256,content,"
                            "content_sha256,receipt_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                document_key,
                                binding.capsule_id,
                                event.stream_id,
                                event.sequence,
                                event.event_type,
                                event.occurred_at_ns,
                                event.event_hash,
                                event.payload_sha256,
                                content,
                                content_sha256,
                                receipt_sha256,
                            ),
                        )
                        connection.execute(
                            "INSERT INTO historical_fts(document_key,content) VALUES (?,?)",
                            (document_key, content),
                        )
                        indexed_documents += 1
                    indexed_sequence = event.sequence
                    indexed_head_hash = event.event_hash
                    indexed_events += 1
                if not page.events or not page.has_more or indexed_events >= max_events:
                    break
            if indexed_sequence == stream_sequence and indexed_head_hash != stream_head_hash:
                raise HistoricalArchiveIntegrityError(
                    "archive tail does not match canonical stream head"
                )
            changed = changed or indexed_events > 0 or stored is None
            connection.execute(
                "INSERT INTO historical_streams "
                "(stream_id,capsule_id,binding_json,binding_sha256,indexed_sequence,"
                "indexed_head_hash,stream_sequence,stream_head_hash,updated_at_ns) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(stream_id) DO UPDATE SET "
                "capsule_id=excluded.capsule_id,binding_json=excluded.binding_json,"
                "binding_sha256=excluded.binding_sha256,"
                "indexed_sequence=excluded.indexed_sequence,"
                "indexed_head_hash=excluded.indexed_head_hash,"
                "stream_sequence=excluded.stream_sequence,"
                "stream_head_hash=excluded.stream_head_hash,"
                "updated_at_ns=excluded.updated_at_ns",
                (
                    binding.stream_id,
                    binding.capsule_id,
                    binding_json,
                    binding_sha256,
                    indexed_sequence,
                    indexed_head_hash,
                    stream_sequence,
                    stream_head_hash,
                    time.time_ns(),
                ),
            )
            if changed:
                connection.execute(
                    "UPDATE historical_metadata SET generation=generation+1 WHERE singleton=1"
                )
            generation = self._generation(connection)
            connection.commit()
            return HistoricalArchiveRefreshResult(
                generation,
                binding.stream_id,
                binding.capsule_id,
                indexed_events,
                indexed_documents,
                indexed_sequence,
                stream_sequence,
                indexed_sequence < stream_sequence,
                binding_sha256,
            )
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _catch_up(self, connection, authority, bindings):
        remaining = MAX_HISTORICAL_REFRESH_EVENTS
        for binding in bindings:
            if not authority.permits(capsule_id=binding.capsule_id, stream_id=binding.stream_id):
                raise PermissionError("Conversation history is not readable")
            # Wave 19: one routed head lookup (its own file only), not a directory walk that opens every branch file.
            try:
                head = self.event_store.read_stream_head(binding.stream_id)
            except HarnessBranchPurgedError:  # HarnessStreamPurgedError included: a purged stream has no history.
                continue
            if head is None:
                continue
            row = connection.execute(
                "SELECT binding_sha256, indexed_sequence, indexed_head_hash FROM historical_streams WHERE stream_id=?",
                (binding.stream_id,),
            ).fetchone()
            if row is not None and tuple(row) == (binding.sha256(), head[0], head[1]):
                continue
            if remaining == 0:
                return binding.capsule_id
            result = self.refresh(binding, max_events=remaining)
            remaining -= result.indexed_events
            if result.has_more:
                return binding.capsule_id
        return None

    def search(
        self,
        query: str,
        *,
        authority: HistoricalRecallAuthority,
        limit: int = 50,
        cursor: str | None = None,
        event_types: Sequence[str] = (),
        before_sequence: int | None = None,
        excluded_event_hashes: Sequence[str] = (),
        after_sequence: int | None = None,
        bindings=(),
        match_any: bool = False,
    ) -> HistoricalRecallPage:
        if not isinstance(authority, HistoricalRecallAuthority):
            raise TypeError("authority must be a HistoricalRecallAuthority")
        if type(match_any) is not bool:
            raise TypeError("match_any must be a boolean")
        _positive(limit, "limit", maximum=MAX_HISTORICAL_QUERY_RESULTS)
        if isinstance(event_types, (str, bytes, bytearray)) or not isinstance(
            event_types, Sequence
        ):
            raise TypeError("event_types must be an array")
        normalized_event_types = tuple(sorted(_event_type(item) for item in event_types))
        if len(normalized_event_types) != len(set(normalized_event_types)):
            raise ValueError("event_types must be unique")
        if before_sequence is not None:
            _positive(before_sequence, "before_sequence", maximum=2**63 - 1)
        if after_sequence is not None:
            _positive(after_sequence, "after_sequence", maximum=2**63 - 1)
        if (isinstance(excluded_event_hashes, (str, bytes))
                or not isinstance(excluded_event_hashes, Sequence) or len(excluded_event_hashes) > 8192):
            raise ValueError("excluded_event_hashes must be a bounded array")
        excluded = tuple(sorted({_sha256(item, "excluded_event_hash") for item in excluded_event_hashes}))
        terms = _query_terms(query)
        material = {
            "query": query,
            "capsule_ids": list(authority.readable_capsule_ids),
            "stream_ids": list(authority.readable_stream_ids),
            "event_types": list(normalized_event_types),
        }
        # Preserve every existing caller's query/cursor identity byte for byte.
        if before_sequence is not None:
            material["before_sequence"] = before_sequence
        if excluded:
            material["excluded_event_hashes"] = list(excluded)
        if after_sequence is not None:
            material["after_sequence"] = after_sequence
        if match_any:
            material["match_any"] = True  # Wave 16: only an any-word search binds its cursor to this flag.
        query_sha256 = hashlib.sha256(_canonical_json(material)).hexdigest()
        cursor_generation, offset, cursor_epoch = (None, 0, None) if cursor is None else _cursor_decode(cursor, query_sha256)
        connection = self._connect()
        try:
            behind = self._catch_up(connection, authority, bindings) if cursor is None else None
            connection.execute("BEGIN")  # The cursor and its rows must share a generation.
            metadata = connection.execute("SELECT * FROM historical_metadata WHERE singleton=1").fetchone()
            generation = metadata["generation"]
            epoch = metadata["cursor_epoch"] if "cursor_epoch" in metadata.keys() else None
            if cursor is not None and (cursor_generation != generation or cursor_epoch != epoch):
                raise HistoricalArchiveStaleCursor("The archive generation changed. Restart the search without a cursor.")
            if not authority.readable_capsule_ids or not authority.readable_stream_ids:
                return HistoricalRecallPage(generation, query_sha256, (), None, False)
            capsule_placeholders = ",".join("?" for _ in authority.readable_capsule_ids)
            stream_placeholders = ",".join("?" for _ in authority.readable_stream_ids)
            conditions = [
                "historical_fts MATCH ?",
                f"d.capsule_id IN ({capsule_placeholders})",
                f"d.stream_id IN ({stream_placeholders})",
            ]
            arguments: list[Any] = [
                _fts_query(terms, match_any=match_any),
                *authority.readable_capsule_ids,
                *authority.readable_stream_ids,
            ]
            if normalized_event_types:
                placeholders = ",".join("?" for _ in normalized_event_types)
                conditions.append(f"d.event_type IN ({placeholders})")
                arguments.extend(normalized_event_types)
            if before_sequence is not None:
                conditions.append("d.sequence < ?")
                arguments.append(before_sequence)
            if after_sequence is not None:
                conditions.append("d.sequence > ?")
                arguments.append(after_sequence)
            if excluded:
                conditions.append("d.event_hash NOT IN (" + ",".join("?" for _ in excluded) + ")")
                arguments.extend(excluded)
            arguments.extend((limit + 1, offset))
            rows = connection.execute(
                "SELECT d.*,bm25(historical_fts) AS score FROM historical_fts "
                "JOIN historical_documents d USING(document_key) WHERE "
                + " AND ".join(conditions)
                + " ORDER BY score,d.occurred_at_ns,d.stream_id,d.sequence LIMIT ? OFFSET ?",
                tuple(arguments),
            )
            hits = []
            used = 0
            truncated = False
            for row in rows:
                hit = HistoricalRecallHit(
                    capsule_id=row["capsule_id"],
                    stream_id=row["stream_id"],
                    sequence=int(row["sequence"]),
                    event_type=row["event_type"],
                    occurred_at_ns=int(row["occurred_at_ns"]),
                    event_hash=_sha256(row["event_hash"], "event_hash"),
                    payload_sha256=_sha256(
                        row["payload_sha256"], "payload_sha256"
                    ),
                    content_sha256=_sha256(
                        row["content_sha256"], "content_sha256"
                    ),
                    receipt_sha256=_sha256(
                        row["receipt_sha256"], "receipt_sha256"
                    ),
                    score_microunits=int(round(float(row["score"]) * 1_000_000)),
                    excerpt=_bounded_excerpt(row["content"]),
                )
                size = encoded_size(hit.as_dict()) + 1
                if len(hits) == limit or used + size > HISTORY_PAGE_BYTES:
                    truncated = True
                    break
                hits.append(hit)
                used += size
            next_cursor = (
                _cursor_encode(generation, query_sha256, offset + len(hits), epoch)
                if truncated and behind is None
                else None
            )
            return HistoricalRecallPage(
                generation, query_sha256, tuple(hits), next_cursor, truncated or behind is not None, behind
            )
        finally:
            connection.close()

    def _read_full_reply(self, event):
        ref = ImmutableHarnessArtifact(**event.payload["full_reply_artifact"])
        digest = _sha256(ref.sha256, "full reply hash")
        if (ref.artifact_id != f"sha256:{digest}" or ref.relative_path != f"blobs/sha256/{digest[:2]}/{digest}"
                or ref.media_type != "text/vnd.agent-rocko.large-chat; charset=utf-8"):
            raise ValueError("invalid full reply reference")
        if self.artifacts is None:
            raise FileNotFoundError
        data = self.artifacts.read(ref)  # Verifies size and digest before any byte is disclosed.
        data.decode("utf-8")
        return data, digest

    def recall(
        self,
        *,
        stream_id: str,
        sequence: int,
        authority: HistoricalRecallAuthority,
        offset: int | None = 0,
        limit: int | None = None,
        binding: HistoricalStreamBinding | None = None,
        source: str | None = None,
        fallback_bindings: Iterable[HistoricalStreamBinding] = (),
    ) -> HistoricalRecallDocument:
        """Read a byte page. offset=None with no limit selects the legacy, verified event document."""
        stream_id = _identifier(stream_id, "stream_id")
        _positive(sequence, "sequence")
        if offset is not None:
            _nonnegative(offset, "offset")
        if limit is not None and not (type(limit) is int and 4 <= limit <= RECALL_MAX_BYTES):
            raise ValueError(f"recall limit must be between 4 and {RECALL_MAX_BYTES}")
        if source not in (None, "event"):
            raise ValueError("Use source=event to continue reading the fitted text")
        fitted_only = source == "event"
        if not isinstance(authority, HistoricalRecallAuthority):
            raise TypeError("authority must be a HistoricalRecallAuthority")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT d.*,s.binding_json,s.binding_sha256 FROM historical_documents d "
                "JOIN historical_streams s USING(stream_id) "
                "WHERE d.stream_id=? AND d.sequence=?",
                (stream_id, sequence),
            ).fetchone()
            if row is None and binding is None:
                binding = next((item for item in fallback_bindings if item.stream_id == stream_id), None)
            if binding is not None and (binding.stream_id != stream_id or not authority.permits(
                capsule_id=binding.capsule_id, stream_id=stream_id
            )):
                raise PermissionError(stream_id)
            if row is None:
                if binding is None:
                    raise KeyError(f"{stream_id}/{sequence}")
            else:
                if not authority.permits(capsule_id=row["capsule_id"], stream_id=stream_id):
                    raise PermissionError(stream_id)
                stored = HistoricalStreamBinding.from_dict(
                    loads_bounded_json(bytes(row["binding_json"]), max_bytes=65_536)
                )
                if stored.sha256() != row["binding_sha256"] or (binding is not None and binding != stored):
                    raise HistoricalArchiveIntegrityError("stored binding hash mismatch")
                binding = stored
            page = self.event_store.read_stream_page(
                stream_id, after_sequence=sequence - 1, limit=1
            )
            if len(page.events) != 1 or page.events[0].sequence != sequence:
                if row is None:
                    raise KeyError(f"{stream_id}/{sequence}")
                raise HistoricalArchiveIntegrityError("canonical recall event is missing")
            event = page.events[0]
            if row is None and event.event_type in {"chat.work.saved", "chat.media.result", "chat.runtime.result"}:
                # These transcript attachments have exact locators but are not indexed for search.
                binding = HistoricalStreamBinding(binding.schema_version, stream_id, binding.capsule_id,
                    (HistoricalContentPath(event.event_type, ("content",)),))
            content = _extract_content(event, binding)
            if content is None:
                if row is None:
                    raise KeyError(f"{stream_id}/{sequence}")
                raise HistoricalArchiveIntegrityError(
                    "canonical recall event no longer produces content"
                )
            content_sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
            receipt_sha256 = _receipt(
                binding_sha256=binding.sha256(),
                event=event,
                content_sha256=content_sha256,
            )
            expected = {
                "event_hash": event.event_hash,
                "payload_sha256": event.payload_sha256,
                "content": content,
                "content_sha256": content_sha256,
                "receipt_sha256": receipt_sha256,
            }
            if row is not None and any(row[name] != value for name, value in expected.items()):
                raise HistoricalArchiveIntegrityError(
                    "historical document does not match canonical event"
                )
            page_info = None
            if offset is not None or limit is not None:
                data = content.encode("utf-8")
                source = "event"
                source_sha256 = content_sha256
                error = None
                if not fitted_only and event.event_type == "chat.assistant.message" and "full_reply_artifact" in event.payload:
                    try:
                        data, source_sha256 = self._read_full_reply(event)
                        source = "full_reply_artifact"
                    except FileNotFoundError:
                        error = "Full reply artifact is missing. Serving fitted event text."
                    except (ValueError, TypeError, OSError, sqlite3.Error):
                        error = "Full reply artifact failed integrity verification. Serving fitted event text."
                offset = 0 if offset is None else offset
                if error and offset:
                    raise ValueError("The full copy is no longer available. Read the fitted event text from offset 0.")
                content, following = recall_slice(data, offset, RECALL_DEFAULT_BYTES if limit is None else limit)
                page_info = {"offset": offset, "next_offset": following, "complete": following is None,
                             "total_bytes": len(data), "source": source, "source_sha256": source_sha256,
                             **({"artifact_error": error} if error else {})}
                if following is not None and (error or fitted_only):
                    page_info["next_read"] = {"action": "recall", "stream_id": stream_id, "sequence": sequence,
                                              "source": "event", "offset": following}
            return HistoricalRecallDocument(
                binding.capsule_id,
                stream_id,
                sequence,
                event.event_type,
                event.event_hash,
                event.payload_sha256,
                content,
                content_sha256,
                receipt_sha256,
                page_info,
            )
        finally:
            connection.close()

    def verify(self, *, stream_ids: Collection[str] | None = None) -> dict[str, Any]:
        """Fully rescan bound streams and compare them with the projection.

        ``stream_ids`` limits the rescan and every count to those streams.
        """

        scope = None if stream_ids is None else _stream_scope(stream_ids)
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            if scope == ():
                return {"ok": True, "generation": self._generation(connection),
                        "streams": 0, "documents": 0}
            bindings = (
                connection.execute(
                    "SELECT * FROM historical_streams ORDER BY stream_id"
                ).fetchall()
                if scope is None else _scoped_bindings(connection, scope)
            )
            expected_documents = 0
            for stored in bindings:
                binding = HistoricalStreamBinding.from_dict(
                    loads_bounded_json(
                        bytes(stored["binding_json"]), max_bytes=65_536
                    )
                )
                if binding.sha256() != stored["binding_sha256"]:
                    raise HistoricalArchiveIntegrityError("stored binding hash mismatch")
                observed: list[tuple[Any, ...]] = []
                after_sequence = 0
                last_hash = None
                stream_sequence = 0
                stream_head_hash = None
                while True:
                    page = self.event_store.read_stream_page(
                        binding.stream_id,
                        after_sequence=after_sequence,
                        limit=HISTORICAL_EVENT_PAGE_SIZE,
                    )
                    stream_sequence = page.stream_sequence
                    stream_head_hash = page.stream_head_hash
                    for event in page.events:
                        content = _extract_content(event, binding)
                        if content is not None:
                            content_sha256 = hashlib.sha256(
                                content.encode("utf-8")
                            ).hexdigest()
                            observed.append(
                                (
                                    event.sequence,
                                    event.event_type,
                                    event.occurred_at_ns,
                                    event.event_hash,
                                    event.payload_sha256,
                                    content,
                                    content_sha256,
                                    _receipt(
                                        binding_sha256=binding.sha256(),
                                        event=event,
                                        content_sha256=content_sha256,
                                    ),
                                )
                            )
                        after_sequence = event.sequence
                        last_hash = event.event_hash
                    if not page.has_more:
                        break
                projected = [
                    tuple(row)
                    for row in connection.execute(
                        "SELECT sequence,event_type,occurred_at_ns,event_hash,"
                        "payload_sha256,content,content_sha256,receipt_sha256 "
                        "FROM historical_documents WHERE stream_id=? ORDER BY sequence",
                        (binding.stream_id,),
                    )
                ]
                if observed != projected:
                    raise HistoricalArchiveIntegrityError(
                        "historical documents differ from canonical events"
                    )
                if (
                    int(stored["indexed_sequence"]) != stream_sequence
                    or stored["indexed_head_hash"] != last_hash
                    or int(stored["stream_sequence"]) != stream_sequence
                    or stored["stream_head_hash"] != stream_head_hash
                ):
                    raise HistoricalArchiveIntegrityError(
                        "historical stream cursor differs from canonical head"
                    )
                expected_documents += len(observed)
            if scope is None:
                fts_count = int(
                    connection.execute("SELECT count(*) FROM historical_fts").fetchone()[0]
                )
            else:
                document_count, fts_count = _scoped_counts(connection, scope)
                if document_count != expected_documents:
                    raise HistoricalArchiveIntegrityError(
                        "historical document count differs from canonical events"
                    )
            if fts_count != expected_documents:
                raise HistoricalArchiveIntegrityError(
                    "historical full-text index count mismatch"
                )
            return {
                "ok": True,
                "generation": self._generation(connection),
                "streams": len(bindings),
                "documents": expected_documents,
            }
        finally:
            connection.close()

    MAX_PURGE_STREAMS = 4_096

    def purge_streams(self, stream_ids: Collection[str]) -> int:
        """Wave 18: drop the indexed rows of streams whose canonical history was purged (a retired branch), in one
        transaction. Only these streams are touched; returns how many stream records were removed. Wave 19: each
        stream is tombstoned in the same transaction, so no later refresh binds it again."""
        if isinstance(stream_ids, (str, bytes)):
            raise TypeError("stream_ids must be a collection of stream ids")
        streams = sorted({_identifier(item, "stream_id") for item in stream_ids})
        if len(streams) > self.MAX_PURGE_STREAMS:
            raise ValueError("too many streams to purge at once")
        if not streams:
            return 0
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            removed = 0
            purged_at_ms = time.time_ns() // 1_000_000
            for stream_id in streams:
                self._delete_stream_documents(connection, stream_id)
                removed += connection.execute(
                    "DELETE FROM historical_streams WHERE stream_id=?", (stream_id,)).rowcount
                connection.execute("INSERT OR IGNORE INTO historical_purged_streams VALUES (?, ?)",
                                   (stream_id, purged_at_ms))
            if removed:
                connection.execute("UPDATE historical_metadata SET generation=generation+1 WHERE singleton=1")
            connection.commit()
            with self._boundary_lock:
                for stream_id in streams:
                    self._verified_boundaries.pop(stream_id, None)
                    self._unsaved_boundaries.discard(stream_id)
            return removed
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def earliest_event_time_ns(self) -> int | None:
        connection = self._connect()
        try:
            return connection.execute(
                "SELECT MIN(occurred_at_ns) FROM historical_documents "
                "WHERE typeof(occurred_at_ns)='integer' AND occurred_at_ns>0"
            ).fetchone()[0]
        finally:
            connection.close()

    def status(
        self, *, stream_id: str | None = None,
        stream_ids: Collection[str] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Verify indexed boundaries and report ordinary indexing lag separately.

        ``stream_id`` or ``stream_ids`` limits every read and count to those streams.
        """
        if stream_id is not None and stream_ids is not None:
            raise ValueError("Use stream_id or stream_ids, not both")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        if stream_id is not None:
            stream_id = _identifier(stream_id, "stream_id")
        scope = None if stream_ids is None else _stream_scope(stream_ids)
        if cancel_check is not None and cancel_check():
            raise HistoricalArchiveBusyError(
                "History index status check was cancelled or expired"
            )
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            generation = self._generation(connection)
            if scope == ():
                return {"ok": True, "generation": generation,
                        "streams": 0, "documents": 0}
            self._load_boundaries(connection)
            bound_stream_count = int(
                connection.execute("SELECT count(*) FROM historical_streams").fetchone()[0]
            )
            raw_bindings = (
                _scoped_bindings(connection, scope) if scope is not None
                else connection.execute(
                    "SELECT * FROM historical_streams"
                    + (" WHERE stream_id=?" if stream_id is not None else "")
                    + " ORDER BY stream_id",
                    (stream_id,) if stream_id is not None else (),
                ).fetchall()
            )
            # Full-index scope avoids _scoped_counts()'s unindexed FTS IN(...) scan.
            if (scope is None and stream_id is None) or len(raw_bindings) == bound_stream_count:
                documents, fts_documents = self._stream_counts(connection, None)
            elif scope is not None:
                documents, fts_documents = _scoped_counts(connection, scope)
            else:
                documents, fts_documents = self._stream_counts(connection, stream_id)
            bindings = [dict(row) for row in raw_bindings]
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

        parsed: list[tuple[dict[str, Any], HistoricalStreamBinding, int]] = []
        for stored in bindings:
            binding = HistoricalStreamBinding.from_dict(
                loads_bounded_json(
                    bytes(stored["binding_json"]), max_bytes=65_536
                )
            )
            if binding.sha256() != stored["binding_sha256"]:
                raise HistoricalArchiveIntegrityError(
                    "stored binding hash mismatch"
                )
            parsed.append((stored, binding, int(stored["indexed_sequence"])))

        branches = self.event_store.stream_branches(
            [binding.stream_id for _, binding, _ in parsed]
        )

        warm_hits: list[tuple[dict[str, Any], HistoricalStreamBinding, int, _Boundary]] = []
        core_items: list[tuple[dict[str, Any], HistoricalStreamBinding, int]] = []
        cold_misses: list[tuple[dict[str, Any], HistoricalStreamBinding, int, str]] = []
        for stored, binding, indexed_sequence in parsed:
            if cancel_check is not None and cancel_check():
                raise HistoricalArchiveBusyError(
                    "History index status check was cancelled or expired"
                )
            branch_id = branches.get(binding.stream_id)
            if branch_id is None:
                core_items.append((stored, binding, indexed_sequence))
                continue
            before = self._branch_state(branch_id)
            known = None
            if before is not None:
                with self._boundary_lock:
                    known = self._verified_boundaries.get(binding.stream_id)
            if (
                before is not None
                and known is not None
                and known[:2] == (before, indexed_sequence)
                and not self.event_store.is_stream_purged(binding.stream_id)
            ):
                warm_hits.append((stored, binding, indexed_sequence, known[2]))
            else:
                cold_misses.append((stored, binding, indexed_sequence, branch_id))

        def _validate_boundary(
            stored: Mapping[str, Any],
            binding: HistoricalStreamBinding,
            indexed_sequence: int,
            page: _Boundary,
        ) -> int:
            indexed_hash = page.indexed_hash
            if (
                page.stream_sequence < indexed_sequence
                or indexed_hash != stored["indexed_head_hash"]
                or int(stored["stream_sequence"]) < indexed_sequence
                or int(stored["stream_sequence"]) > page.stream_sequence
                or (
                    int(stored["stream_sequence"]) == page.stream_sequence
                    and stored["stream_head_hash"] != page.stream_head_hash
                )
            ):
                with self._boundary_lock:
                    self._verified_boundaries.pop(binding.stream_id, None)
                    self._unsaved_boundaries.discard(binding.stream_id)
                raise HistoricalArchiveIntegrityError(
                    "historical stream cursor differs from canonical head"
                )
            return page.stream_sequence - indexed_sequence

        pending_events = 0
        for stored, binding, indexed_sequence, page in warm_hits:
            pending_events += _validate_boundary(stored, binding, indexed_sequence, page)

        if core_items:
            with self.event_store.read_snapshot():
                for stored, binding, indexed_sequence in core_items:
                    if cancel_check is not None and cancel_check():
                        raise HistoricalArchiveBusyError(
                            "History index status check was cancelled or expired"
                        )
                    page = self._boundary(binding.stream_id, indexed_sequence, None)
                    pending_events += _validate_boundary(
                        stored, binding, indexed_sequence, page
                    )

        if cold_misses:
            acquired = self._cold_status_lock.acquire(blocking=False)
            if not acquired:
                deadline = time.monotonic() + _COLD_STATUS_WAIT_SECONDS
                while not acquired and time.monotonic() < deadline:
                    if cancel_check is not None and cancel_check():
                        raise HistoricalArchiveBusyError(
                            "History index status check was cancelled or expired"
                        )
                    acquired = self._cold_status_lock.acquire(timeout=0.025)
                if not acquired:
                    raise HistoricalArchiveBusyError(
                        "History index status check is warming up; retry shortly"
                    )
            try:
                processed = 0
                for stored, binding, indexed_sequence, branch_id in cold_misses:
                    if cancel_check is not None and cancel_check():
                        self._save_boundaries()
                        raise HistoricalArchiveBusyError(
                            "History index status check was cancelled or expired"
                        )
                    page = self._boundary(binding.stream_id, indexed_sequence, branch_id)
                    pending_events += _validate_boundary(
                        stored, binding, indexed_sequence, page
                    )
                    processed += 1
                    if processed % _BOUNDARY_FLUSH_BATCH == 0:
                        self._save_boundaries()
            finally:
                try:
                    self._save_boundaries()
                finally:
                    self._cold_status_lock.release()

        if fts_documents != documents:
            raise HistoricalArchiveIntegrityError(
                "historical full-text index count mismatch"
            )
        # Flush any previously unsaved boundaries (e.g. deferred by an earlier writer lock).
        self._save_boundaries()
        return {
            "ok": True,
            "generation": generation,
            "streams": len(bindings),
            "documents": documents,
            **({"stale": True, "pending_events": pending_events} if pending_events else {}),
        }

    def _load_boundaries(self, connection: sqlite3.Connection) -> None:
        with self._boundary_lock:
            if self._boundaries_loaded:
                return
            try:
                rows = connection.execute(
                    "SELECT stream_id, boundary_json FROM historical_verified_boundaries LIMIT ?",
                    (_MAX_VERIFIED_BOUNDARIES,)).fetchall()
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc).lower():
                    self._boundaries_loaded = True
                return  # Nothing saved yet or temporarily unreadable.
            for row in rows:
                try:
                    state, indexed_sequence, facts = json.loads(row["boundary_json"])
                    state = tuple(None if item is None else tuple(item) for item in state)
                    self._verified_boundaries.setdefault(row["stream_id"], (state, indexed_sequence, _Boundary(*facts)))
                except (ValueError, TypeError):
                    continue  # An unreadable row only means that file is read again.
            self._boundaries_loaded = True

    def _save_boundaries(self, connection: sqlite3.Connection | None = None) -> None:
        """Best effort, outside any read transaction; also when stopped early, so the next call goes on."""
        with self._boundary_lock:
            if not self._unsaved_boundaries:
                return
            unsaved = set(self._unsaved_boundaries)
            self._unsaved_boundaries.clear()
            values = [
                (json.dumps(known), stream_id)
                for stream_id in unsaved
                if (known := self._verified_boundaries.get(stream_id)) is not None
            ]
        if not values:
            return
        owns_connection = connection is None
        conn = self._connect() if owns_connection else connection
        try:
            if conn.in_transaction:
                conn.rollback()
            conn.execute("PRAGMA busy_timeout=250")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_BOUNDARIES_SCHEMA)
            # Only for streams still indexed: one purged meanwhile gets no row.
            conn.executemany(
                "INSERT OR REPLACE INTO historical_verified_boundaries(stream_id, boundary_json) "
                "SELECT stream_id, ? FROM historical_streams WHERE stream_id=?", values)
            conn.commit()
        except sqlite3.Error:
            with self._boundary_lock:
                self._unsaved_boundaries |= unsaved
            if conn.in_transaction:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
        finally:
            if owns_connection:
                conn.close()

    def _boundary(self, stream_id: str, indexed_sequence: int, branch_id: str | None) -> _Boundary:
        """The canonical event hash at `indexed_sequence` and the stream's head, from one verified read.

        A stream in its own branch file is read again only after that file changed: opening
        hundreds of unchanged branch databases made every status call slow.
        """
        before = None if branch_id is None else self._branch_state(branch_id)
        if before is not None:
            with self._boundary_lock:
                known = self._verified_boundaries.get(stream_id)
            if (known is not None and known[:2] == (before, indexed_sequence)
                    and not self.event_store.is_stream_purged(stream_id)):
                return known[2]
        page = self.event_store.read_stream_page(
            stream_id, after_sequence=max(0, indexed_sequence - 1), limit=1,
        )
        boundary = _Boundary(
            page.events[0].event_hash if indexed_sequence and page.events else None,
            page.stream_sequence, page.stream_head_hash,
        )
        # Unchanged across the read, and old enough that a later write must move its time.
        if (before is not None and before == self._branch_state(branch_id)
                and time.time_ns() - max(item[2] for item in before if item) > _SETTLED_FILE_NS):
            with self._boundary_lock:
                if len(self._verified_boundaries) >= _MAX_VERIFIED_BOUNDARIES:
                    self._verified_boundaries.clear()
                self._verified_boundaries[stream_id] = (before, indexed_sequence, boundary)
                self._unsaved_boundaries.add(stream_id)
        else:
            with self._boundary_lock:
                self._verified_boundaries.pop(stream_id, None)
                self._unsaved_boundaries.discard(stream_id)
        return boundary

    def _branch_state(self, branch_id: str) -> tuple[tuple[int, ...] | None, ...] | None:
        """Identity, size and times of a branch database and its WAL; None when the database can't be looked at."""
        state: list[tuple[int, ...] | None] = []
        try:
            path = os.fspath(self.event_store.branch_database_path(branch_id))
            for suffix in ("", "-wal"):
                try:
                    found = os.stat(path + suffix)
                except FileNotFoundError:
                    if not suffix:
                        return None
                    state.append(None)
                else:
                    # An empty WAL holds nothing: opening or closing a reader creates and removes one.
                    state.append((found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns)
                                 if found.st_size or not suffix else None)
        except OSError:
            return None
        return tuple(state)

    @staticmethod
    def _stream_counts(connection: sqlite3.Connection, stream_id: str | None) -> tuple[int, int]:
        """Count documents and full-text rows for all streams or one stream."""

        documents = int(
            connection.execute(
                "SELECT count(*) FROM historical_documents"
                + (" WHERE stream_id=?" if stream_id is not None else ""),
                (stream_id,) if stream_id is not None else (),
            ).fetchone()[0]
        )
        if stream_id is None:
            fts_documents = int(
                connection.execute(
                    "SELECT count(*) FROM historical_fts_content"
                ).fetchone()[0]
            )
        else:
            fts_documents = int(
                connection.execute(
                    "SELECT count(*) FROM historical_fts"
                    " WHERE document_key IN (SELECT document_key FROM historical_documents WHERE stream_id=?)",
                    (stream_id,),
                ).fetchone()[0]
            )
        return documents, fts_documents


__all__ = [
    "HISTORICAL_ARCHIVE_SCHEMA_VERSION",
    "HISTORICAL_EVENT_PAGE_SIZE",
    "MAX_HISTORICAL_BINDING_PATHS",
    "MAX_HISTORICAL_CONTENT_BYTES",
    "MAX_HISTORICAL_EXCERPT_BYTES",
    "MAX_HISTORICAL_PATH_DEPTH",
    "MAX_HISTORICAL_QUERY_BYTES",
    "MAX_HISTORICAL_QUERY_RESULTS",
    "MAX_HISTORICAL_REFRESH_EVENTS",
    "HistoricalArchiveBusyError",
    "HistoricalArchiveError",
    "HistoricalArchiveIndex",
    "HistoricalArchiveIntegrityError",
    "HistoricalArchiveRefreshResult",
    "HistoricalArchiveStaleCursor",
    "HistoricalContentPath",
    "HistoricalRecallAuthority",
    "HistoricalRecallDocument",
    "HistoricalRecallHit",
    "HistoricalRecallPage",
    "HistoricalStreamBinding",
    "default_chat_history_binding",
]
