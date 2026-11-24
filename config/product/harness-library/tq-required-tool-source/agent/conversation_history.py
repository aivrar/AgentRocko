"""Scalable append-only conversation history and session lineage storage.

This store is intentionally separate from ``agent_memory.db``.  The existing
``sessions`` table remains authoritative until an explicit, verified migration
switches callers to this module.  Keeping the new store additive lets TQ prove
search, pagination, lineage, and recovery behavior without risking an existing
operator transcript.

Large binary/tool artifacts do not belong in this database.  Callers persist
them through the artifact store and include content-addressed references in an
event's ``artifact_refs`` value.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


LATEST_SCHEMA_VERSION = 4
MINIMUM_SQLITE_VERSION = (3, 37, 0)
DEFAULT_BUSY_TIMEOUT_MS = 5_000
MAX_PAGE_SIZE = 500
MAX_SEARCH_RESULTS = 200
MAX_CONTENT_BYTES = 4 * 1024 * 1024
MAX_METADATA_BYTES = 1 * 1024 * 1024
_ID_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,160}$")
_KIND_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PRIVATE_KEY_TEXT_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
_TOKEN_TEXT_RE = re.compile(r"\b(?:sk|ghp|github_pat|xox[abprs])[-_][A-Za-z0-9_-]{12,}")
_SECRET_ASSIGNMENT_TEXT_RE = re.compile(
    r"(?i)(\b(?:authorization|api[_-]?key|access[_-]?token|password|secret)"
    r"\s*[:=]\s*[\"']?)(?!<redacted>|env:|credential:)([A-Za-z0-9_./+:-]{16,})"
)
_CHECKPOINT_PROVIDERS = {"git_snapshot_v1", "directory_snapshot_v1"}
_CHECKPOINT_STATES = {"ready", "invalidated"}
_LEASE_PURPOSES = {"experiment_write", "promotion_apply"}
_LEASE_STATES = {"active", "released", "expired"}
_SESSION_MODES = {
    "continue",
    "fresh",
    "sterile",
    "fork_conversation",
    "fork_experiment",
    "resume_summary",
}


class ConversationHistoryError(RuntimeError):
    """Base error for checked conversation-history operations."""


class ConversationHistoryConflict(ConversationHistoryError):
    """The requested append or branch conflicts with durable state."""


class ConversationHistoryValidation(ConversationHistoryError):
    """A caller supplied an invalid or unbounded value."""


@dataclass(frozen=True, slots=True)
class ConversationEvent:
    event_id: str
    session_id: str
    sequence: int
    event_kind: str
    role: str
    content_text: str
    content_sha256: str
    content_bytes: int
    parent_event_id: str
    agent_id: str
    operation_id: str
    model_id: str
    route_id: str
    profile_name: str
    workspace_checkpoint_id: str
    artifact_refs: tuple[str, ...]
    metadata: Mapping[str, Any]
    occurred_at_us: int


@dataclass(frozen=True, slots=True)
class SessionRecord:
    session_id: str
    parent_session_id: str
    fork_event_id: str
    mode: str
    title: str
    status: str
    workspace_id: str
    workspace_checkpoint_id: str
    branch_id: str
    created_at_us: int
    updated_at_us: int
    last_sequence: int
    event_count: int
    message_count: int
    stored_bytes: int
    preview: str
    metadata: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class WorkspaceCheckpointRecord:
    checkpoint_id: str
    workspace_id: str
    repository_root: str
    provider_kind: str
    base_revision: str
    tree_sha256: str
    manifest_artifact_ref: str
    content_artifact_ref: str
    dirty_tracked_sha256: str
    untracked_manifest_sha256: str
    workspace_index_generation: int
    state: str
    created_session_id: str
    created_event_id: str
    created_at_us: int
    invalidated_at_us: int
    invalidation_reason: str
    metadata: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class WorkspaceLeaseRecord:
    lease_id: str
    workspace_id: str
    workspace_root: str
    holder_session_id: str
    holder_agent_id: str
    purpose: str
    state: str
    acquired_at_us: int
    heartbeat_at_us: int
    expires_at_us: int
    released_at_us: int
    release_reason: str
    metadata: Mapping[str, Any]


_MIGRATION_1 = """
CREATE TABLE history_sessions (
    session_id TEXT PRIMARY KEY,
    parent_session_id TEXT,
    fork_event_id TEXT,
    mode TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'idle',
    workspace_id TEXT NOT NULL DEFAULT '',
    workspace_checkpoint_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    last_sequence INTEGER NOT NULL DEFAULT 0,
    event_count INTEGER NOT NULL DEFAULT 0,
    message_count INTEGER NOT NULL DEFAULT 0,
    stored_bytes INTEGER NOT NULL DEFAULT 0,
    preview TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (parent_session_id) REFERENCES history_sessions(session_id)
);
CREATE INDEX idx_history_sessions_updated
    ON history_sessions(updated_at_us DESC, session_id DESC);
CREATE INDEX idx_history_sessions_parent
    ON history_sessions(parent_session_id, created_at_us, session_id);
CREATE INDEX idx_history_sessions_workspace
    ON history_sessions(workspace_id, updated_at_us DESC, session_id DESC);

CREATE TABLE history_events (
    rowid INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    event_kind TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    content_text TEXT NOT NULL DEFAULT '',
    content_sha256 TEXT NOT NULL,
    content_bytes INTEGER NOT NULL,
    parent_event_id TEXT NOT NULL DEFAULT '',
    agent_id TEXT NOT NULL DEFAULT '',
    operation_id TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT '',
    route_id TEXT NOT NULL DEFAULT '',
    profile_name TEXT NOT NULL DEFAULT '',
    workspace_checkpoint_id TEXT NOT NULL DEFAULT '',
    artifact_refs_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    occurred_at_us INTEGER NOT NULL,
    UNIQUE (session_id, sequence),
    FOREIGN KEY (session_id) REFERENCES history_sessions(session_id)
);
CREATE INDEX idx_history_events_session_time
    ON history_events(session_id, occurred_at_us, sequence);
CREATE INDEX idx_history_events_parent
    ON history_events(parent_event_id);
CREATE INDEX idx_history_events_operation
    ON history_events(operation_id, occurred_at_us, event_id);
CREATE INDEX idx_history_events_kind_time
    ON history_events(event_kind, occurred_at_us, event_id);
CREATE INDEX idx_history_events_workspace_checkpoint
    ON history_events(workspace_checkpoint_id, occurred_at_us, event_id);

CREATE VIRTUAL TABLE history_events_fts USING fts5(
    content_text,
    event_id UNINDEXED,
    session_id UNINDEXED,
    role UNINDEXED,
    event_kind UNINDEXED,
    content='history_events',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);
"""


_MIGRATION_2 = """
CREATE TABLE workspace_checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    repository_root TEXT NOT NULL,
    provider_kind TEXT NOT NULL,
    base_revision TEXT NOT NULL DEFAULT '',
    tree_sha256 TEXT NOT NULL,
    manifest_artifact_ref TEXT NOT NULL,
    content_artifact_ref TEXT NOT NULL,
    dirty_tracked_sha256 TEXT NOT NULL,
    untracked_manifest_sha256 TEXT NOT NULL,
    workspace_index_generation INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    created_session_id TEXT,
    created_event_id TEXT,
    created_at_us INTEGER NOT NULL,
    invalidated_at_us INTEGER NOT NULL DEFAULT 0,
    invalidation_reason TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (created_session_id) REFERENCES history_sessions(session_id),
    FOREIGN KEY (created_event_id) REFERENCES history_events(event_id)
);
CREATE INDEX idx_workspace_checkpoints_workspace
    ON workspace_checkpoints(workspace_id, created_at_us DESC, checkpoint_id DESC);
CREATE INDEX idx_workspace_checkpoints_created_session
    ON workspace_checkpoints(created_session_id, created_at_us DESC, checkpoint_id DESC);
CREATE INDEX idx_workspace_checkpoints_tree
    ON workspace_checkpoints(tree_sha256, checkpoint_id);
"""


_MIGRATION_3 = """
CREATE TABLE workspace_leases (
    lease_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    workspace_root TEXT NOT NULL,
    holder_session_id TEXT NOT NULL,
    holder_agent_id TEXT NOT NULL DEFAULT '',
    purpose TEXT NOT NULL,
    state TEXT NOT NULL,
    acquired_at_us INTEGER NOT NULL,
    heartbeat_at_us INTEGER NOT NULL,
    expires_at_us INTEGER NOT NULL,
    released_at_us INTEGER NOT NULL DEFAULT 0,
    release_reason TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (holder_session_id) REFERENCES history_sessions(session_id)
);
CREATE UNIQUE INDEX idx_workspace_leases_active_workspace
    ON workspace_leases(workspace_id) WHERE state='active';
CREATE UNIQUE INDEX idx_workspace_leases_active_root
    ON workspace_leases(workspace_root) WHERE state='active';
CREATE INDEX idx_workspace_leases_holder
    ON workspace_leases(holder_session_id, acquired_at_us DESC, lease_id DESC);
CREATE INDEX idx_workspace_leases_expiry
    ON workspace_leases(state, expires_at_us, lease_id);
"""


_MIGRATION_4 = """
CREATE TABLE memory_semantic_collections (
    collection_id TEXT PRIMARY KEY,
    embedding_model_id TEXT NOT NULL,
    embedding_model_version TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    distance_metric TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at_us INTEGER NOT NULL,
    retired_at_us INTEGER NOT NULL DEFAULT 0,
    retirement_reason TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX idx_memory_semantic_collection_model
    ON memory_semantic_collections(
        embedding_model_id, embedding_model_version, dimensions, distance_metric
    ) WHERE status='active';

CREATE TABLE memory_records (
    rowid INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT NOT NULL UNIQUE,
    claim_kind TEXT NOT NULL,
    content_text TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    content_bytes INTEGER NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    confidence_ppm INTEGER NOT NULL,
    trust_state TEXT NOT NULL,
    author_model_id TEXT NOT NULL DEFAULT '',
    author_agent_id TEXT NOT NULL DEFAULT '',
    reviewer_authority TEXT NOT NULL DEFAULT '',
    source_session_id TEXT,
    evidence_event_ids_json TEXT NOT NULL,
    evidence_artifact_refs_json TEXT NOT NULL DEFAULT '[]',
    source_refs_json TEXT NOT NULL DEFAULT '[]',
    semantic_collection_id TEXT,
    supersedes_memory_id TEXT,
    superseded_by_memory_id TEXT,
    privacy_classification TEXT NOT NULL,
    retrieval_classification TEXT NOT NULL,
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    reviewed_at_us INTEGER NOT NULL DEFAULT 0,
    review_reason TEXT NOT NULL DEFAULT '',
    expires_at_us INTEGER NOT NULL DEFAULT 0,
    invalidated_at_us INTEGER NOT NULL DEFAULT 0,
    invalidation_reason TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (source_session_id) REFERENCES history_sessions(session_id),
    FOREIGN KEY (semantic_collection_id) REFERENCES memory_semantic_collections(collection_id),
    FOREIGN KEY (supersedes_memory_id) REFERENCES memory_records(memory_id),
    FOREIGN KEY (superseded_by_memory_id) REFERENCES memory_records(memory_id)
);
CREATE INDEX idx_memory_records_scope_status
    ON memory_records(scope_type, scope_id, branch_id, status, updated_at_us DESC, memory_id DESC);
CREATE INDEX idx_memory_records_status_expiry
    ON memory_records(status, expires_at_us, memory_id);
CREATE INDEX idx_memory_records_content
    ON memory_records(content_sha256, scope_type, scope_id, branch_id, status);
CREATE INDEX idx_memory_records_source_session
    ON memory_records(source_session_id, created_at_us DESC, memory_id DESC);

CREATE VIRTUAL TABLE memory_records_fts USING fts5(
    content_text,
    memory_id UNINDEXED,
    claim_kind UNINDEXED,
    scope_type UNINDEXED,
    scope_id UNINDEXED,
    content='memory_records',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE memory_relations (
    source_memory_id TEXT NOT NULL,
    target_memory_id TEXT NOT NULL,
    relation_kind TEXT NOT NULL,
    created_at_us INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    evidence_event_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (source_memory_id, target_memory_id, relation_kind),
    FOREIGN KEY (source_memory_id) REFERENCES memory_records(memory_id),
    FOREIGN KEY (target_memory_id) REFERENCES memory_records(memory_id),
    FOREIGN KEY (evidence_event_id) REFERENCES history_events(event_id)
);
CREATE INDEX idx_memory_relations_target
    ON memory_relations(target_memory_id, relation_kind, source_memory_id);
"""


def _now_us() -> int:
    return time.time_ns() // 1_000


def _checked_text(value: object, field: str, *, maximum: int = 160) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ConversationHistoryValidation(f"{field} must be text")
    if len(value) > maximum or "\x00" in value:
        raise ConversationHistoryValidation(f"{field} exceeds its text boundary")
    return value


def _checked_id(value: object, field: str, *, optional: bool = False) -> str:
    text = _checked_text(value, field)
    if not text and optional:
        return ""
    if not _ID_RE.fullmatch(text):
        raise ConversationHistoryValidation(f"{field} is not a valid durable identifier")
    return text


def _checked_sha256(value: object, field: str) -> str:
    text = _checked_text(value, field, maximum=64)
    if _SHA256_RE.fullmatch(text) is None:
        raise ConversationHistoryValidation(f"{field} must be lowercase SHA-256 hex")
    return text


def _checked_repository_root(value: object) -> str:
    root = _checked_text(value, "repository_root", maximum=8_192).strip()
    if not root:
        raise ConversationHistoryValidation("repository_root must not be empty")
    return root


def _checked_generation(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConversationHistoryValidation(
            "workspace_index_generation must be an integer >= 0"
        )
    if value > 2**63 - 1:
        raise ConversationHistoryValidation("workspace_index_generation is too large")
    return value


def _checked_lease_ttl(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 86_400:
        raise ConversationHistoryValidation(
            "workspace lease ttl_seconds must be between 1 and 86400"
        )
    return value


def _expire_workspace_leases(connection: sqlite3.Connection, now_us: int) -> int:
    cursor = connection.execute(
        "UPDATE workspace_leases SET state='expired',released_at_us=?,"
        "release_reason='lease expired' WHERE state='active' AND expires_at_us<=?",
        (now_us, now_us),
    )
    return int(cursor.rowcount)


def _canonical_json(value: object, field: str) -> str:
    try:
        text = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ConversationHistoryValidation(f"{field} is not JSON-safe") from exc
    if len(text.encode("utf-8")) > MAX_METADATA_BYTES:
        raise ConversationHistoryValidation(f"{field} exceeds {MAX_METADATA_BYTES} bytes")
    return text


def _decode_json(text: str, field: str, expected: type) -> Any:
    try:
        value = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ConversationHistoryError(f"stored {field} is invalid JSON") from exc
    if not isinstance(value, expected):
        raise ConversationHistoryError(f"stored {field} has the wrong JSON shape")
    return value


def _bounded_limit(value: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConversationHistoryValidation("limit must be a positive integer")
    return min(value, maximum)


def _fts_query(text: str) -> str:
    """Build a literal AND query instead of accepting raw FTS operators."""

    if not isinstance(text, str) or not text.strip():
        raise ConversationHistoryValidation("search query must not be empty")
    if len(text) > 4_096:
        raise ConversationHistoryValidation("search query exceeds 4096 characters")
    tokens = []
    for raw in re.findall(r'"[^"]+"|\S+', text.strip())[:32]:
        token = raw[1:-1] if len(raw) > 1 and raw[0] == raw[-1] == '"' else raw
        if any(character.isalnum() for character in token):
            tokens.append('"' + token.replace('"', '""') + '"')
    if not tokens:
        raise ConversationHistoryValidation("search query has no searchable text")
    return " AND ".join(tokens)


def canonical_source_event_id(source_kind: str, session_id: str, sequence: int) -> str:
    """Return the stable event identity for one row in a canonical transcript.

    Live additive mirroring and restartable backfill use this same identity so
    either path can run first without duplicating a user-visible message.
    """

    source_kind = _checked_id(source_kind, "source_kind")
    session_id = _checked_id(session_id, "session_id")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
        raise ConversationHistoryValidation("canonical sequence must be an integer >= 0")
    return hashlib.sha256(
        f"{source_kind}\0{session_id}\0{sequence}".encode("utf-8")
    ).hexdigest()


def redact_history_text(
    value: object, *, maximum_chars: int = 512 * 1024
) -> tuple[str, bool]:
    """Redact common credentials and bound one durable searchable text value."""

    if isinstance(maximum_chars, bool) or not isinstance(maximum_chars, int):
        raise ConversationHistoryValidation("history text bound must be an integer")
    if not 1 <= maximum_chars <= MAX_CONTENT_BYTES:
        raise ConversationHistoryValidation("history text bound is outside storage limits")
    text = str(value or "").replace("\x00", "")
    safe = _PRIVATE_KEY_TEXT_RE.sub("<redacted-private-key>", text)
    safe = _TOKEN_TEXT_RE.sub("<redacted-token>", safe)
    safe = _SECRET_ASSIGNMENT_TEXT_RE.sub(r"\1<redacted>", safe)
    changed = safe != text
    if len(safe) > maximum_chars:
        dropped = len(safe) - maximum_chars
        safe = safe[:maximum_chars] + (
            f"\n...[durable history truncated: {dropped} characters omitted]"
        )
        changed = True
    return safe, changed


def _events_by_ids(
    connection: sqlite3.Connection, event_ids: Sequence[str]
) -> list[ConversationEvent]:
    placeholders = ",".join("?" for _ in event_ids)
    rows = connection.execute(
        f"SELECT * FROM history_events WHERE event_id IN ({placeholders})", event_ids
    ).fetchall()
    by_id = {str(row["event_id"]): _event_from_row(row) for row in rows}
    return [by_id[event_id] for event_id in event_ids if event_id in by_id]


class ConversationHistoryStore:
    """Versioned SQLite history store with one writer and bounded readers."""

    def __init__(
        self,
        path: str | Path,
        *,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    ) -> None:
        if sqlite3.sqlite_version_info < MINIMUM_SQLITE_VERSION:
            observed = ".".join(str(part) for part in sqlite3.sqlite_version_info)
            raise ConversationHistoryError(
                f"SQLite >=3.37 is required; observed {observed}"
            )
        if isinstance(busy_timeout_ms, bool) or not isinstance(busy_timeout_ms, int):
            raise ConversationHistoryValidation("busy_timeout_ms must be an integer")
        if not 1 <= busy_timeout_ms <= 30_000:
            raise ConversationHistoryValidation("busy_timeout_ms must be in [1, 30000]")
        self.path = Path(path).expanduser().resolve()
        self.busy_timeout_ms = busy_timeout_ms
        if not self.path.parent.is_dir():
            raise ConversationHistoryValidation(
                f"database parent does not exist: {self.path.parent}"
            )
        if self.path.exists() and not self.path.is_file():
            raise ConversationHistoryValidation(f"database path is not a file: {self.path}")
        self._initialize()

    def _connection(self, *, read_only: bool = False) -> sqlite3.Connection:
        connection: sqlite3.Connection | None = None
        try:
            if read_only:
                connection = sqlite3.connect(
                    f"{self.path.as_uri()}?mode=ro",
                    uri=True,
                    timeout=self.busy_timeout_ms / 1_000,
                    isolation_level=None,
                    check_same_thread=False,
                )
            else:
                connection = sqlite3.connect(
                    str(self.path),
                    timeout=self.busy_timeout_ms / 1_000,
                    isolation_level=None,
                    check_same_thread=False,
                )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            connection.execute("PRAGMA trusted_schema=OFF")
            if read_only:
                connection.execute("PRAGMA query_only=ON")
            else:
                mode = str(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0])
                if mode.lower() != "wal":
                    raise ConversationHistoryError(
                        f"conversation history requires WAL; observed {mode}"
                    )
                # History is operator data. FULL keeps committed turns durable
                # across the power-loss conditions this portable app must
                # tolerate; bounded transactions retain acceptable latency.
                connection.execute("PRAGMA synchronous=FULL")
                connection.execute("PRAGMA wal_autocheckpoint=500")
            return connection
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise ConversationHistoryError(f"cannot open conversation history: {exc}") from exc
        except BaseException:
            if connection is not None:
                connection.close()
            raise

    def _initialize(self) -> None:
        connection = self._connection()
        try:
            observed = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if observed > LATEST_SCHEMA_VERSION:
                raise ConversationHistoryError(
                    f"history schema {observed} is newer than supported "
                    f"{LATEST_SCHEMA_VERSION}"
                )
            if observed == 0:
                connection.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + _MIGRATION_1
                    + _MIGRATION_2
                    + _MIGRATION_3
                    + _MIGRATION_4
                    + f"\nPRAGMA user_version={LATEST_SCHEMA_VERSION};\nCOMMIT;"
                )
            elif observed == 1:
                connection.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + _MIGRATION_2
                    + _MIGRATION_3
                    + _MIGRATION_4
                    + f"\nPRAGMA user_version={LATEST_SCHEMA_VERSION};\nCOMMIT;"
                )
            elif observed == 2:
                connection.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + _MIGRATION_3
                    + _MIGRATION_4
                    + f"\nPRAGMA user_version={LATEST_SCHEMA_VERSION};\nCOMMIT;"
                )
            elif observed == 3:
                connection.executescript(
                    "BEGIN IMMEDIATE;\n"
                    + _MIGRATION_4
                    + f"\nPRAGMA user_version={LATEST_SCHEMA_VERSION};\nCOMMIT;"
                )
            elif observed != LATEST_SCHEMA_VERSION:
                raise ConversationHistoryError(
                    f"no migration path from schema {observed}"
                )
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def create_session(
        self,
        session_id: str,
        *,
        mode: str = "continue",
        title: str = "",
        parent_session_id: str = "",
        fork_event_id: str = "",
        workspace_id: str = "",
        workspace_checkpoint_id: str = "",
        branch_id: str = "",
        status: str = "idle",
        metadata: Mapping[str, Any] | None = None,
        created_at_us: int | None = None,
    ) -> SessionRecord:
        session_id = _checked_id(session_id, "session_id")
        parent_session_id = _checked_id(
            parent_session_id, "parent_session_id", optional=True
        )
        fork_event_id = _checked_id(fork_event_id, "fork_event_id", optional=True)
        mode = _checked_text(mode, "mode", maximum=32)
        if mode not in _SESSION_MODES:
            raise ConversationHistoryValidation(f"unsupported session mode: {mode}")
        if bool(parent_session_id) != bool(fork_event_id):
            raise ConversationHistoryValidation(
                "parent_session_id and fork_event_id must be supplied together"
            )
        lineage_modes = {"fork_conversation", "fork_experiment", "resume_summary"}
        if mode in lineage_modes and not parent_session_id:
            raise ConversationHistoryValidation(
                f"{mode} requires an explicit parent session and fork event"
            )
        if mode not in lineage_modes and parent_session_id:
            raise ConversationHistoryValidation(
                f"{mode} cannot inherit a historical fork event"
            )
        title = _checked_text(title, "title", maximum=500)
        status = _checked_text(status, "status", maximum=32) or "idle"
        workspace_id = _checked_id(workspace_id, "workspace_id", optional=True)
        workspace_checkpoint_id = _checked_id(
            workspace_checkpoint_id, "workspace_checkpoint_id", optional=True
        )
        branch_id = _checked_id(branch_id, "branch_id", optional=True)
        metadata_json = _canonical_json(dict(metadata or {}), "session metadata")
        timestamp = _checked_timestamp(created_at_us)
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if parent_session_id:
                parent = connection.execute(
                    "SELECT 1 FROM history_sessions WHERE session_id=?",
                    (parent_session_id,),
                ).fetchone()
                fork = connection.execute(
                    "SELECT session_id FROM history_events WHERE event_id=?",
                    (fork_event_id,),
                ).fetchone()
                if not parent or not fork or fork["session_id"] != parent_session_id:
                    raise ConversationHistoryConflict(
                        "fork event does not belong to the requested parent session"
                    )
            connection.execute(
                "INSERT INTO history_sessions ("
                "session_id,parent_session_id,fork_event_id,mode,title,status,"
                "workspace_id,workspace_checkpoint_id,branch_id,created_at_us,"
                "updated_at_us,metadata_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    parent_session_id or None,
                    fork_event_id or None,
                    mode,
                    title,
                    status,
                    workspace_id,
                    workspace_checkpoint_id,
                    branch_id,
                    timestamp,
                    timestamp,
                    metadata_json,
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as exc:
            if connection.in_transaction:
                connection.rollback()
            raise ConversationHistoryConflict(f"session creation conflict: {exc}") from exc
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_session(session_id)

    def append_events(
        self,
        session_id: str,
        events: Sequence[Mapping[str, Any]],
    ) -> list[ConversationEvent]:
        session_id = _checked_id(session_id, "session_id")
        if not events:
            return []
        if len(events) > MAX_PAGE_SIZE:
            raise ConversationHistoryValidation(
                f"one append may contain at most {MAX_PAGE_SIZE} events"
            )
        prepared = [_prepare_event(event) for event in events]
        connection = self._connection()
        inserted: list[ConversationEvent] = []
        try:
            connection.execute("BEGIN IMMEDIATE")
            session = connection.execute(
                "SELECT last_sequence,event_count,message_count,stored_bytes "
                "FROM history_sessions WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if not session:
                raise ConversationHistoryConflict(f"unknown session: {session_id}")
            sequence = int(session["last_sequence"])
            message_delta = 0
            byte_delta = 0
            preview = ""
            for event in prepared:
                sequence += 1
                event_id = event["event_id"] or uuid.uuid4().hex
                if event["parent_event_id"]:
                    parent = connection.execute(
                        "SELECT 1 FROM history_events WHERE event_id=?",
                        (event["parent_event_id"],),
                    ).fetchone()
                    if not parent:
                        raise ConversationHistoryConflict(
                            "parent_event_id does not identify a durable event"
                        )
                try:
                    cursor = connection.execute(
                        "INSERT INTO history_events ("
                        "event_id,session_id,sequence,event_kind,role,content_text,"
                        "content_sha256,content_bytes,parent_event_id,agent_id,"
                        "operation_id,model_id,route_id,profile_name,"
                        "workspace_checkpoint_id,artifact_refs_json,metadata_json,"
                        "occurred_at_us) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            event_id,
                            session_id,
                            sequence,
                            event["event_kind"],
                            event["role"],
                            event["content_text"],
                            event["content_sha256"],
                            event["content_bytes"],
                            event["parent_event_id"],
                            event["agent_id"],
                            event["operation_id"],
                            event["model_id"],
                            event["route_id"],
                            event["profile_name"],
                            event["workspace_checkpoint_id"],
                            event["artifact_refs_json"],
                            event["metadata_json"],
                            event["occurred_at_us"],
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ConversationHistoryConflict(
                        f"event append conflict: {exc}"
                    ) from exc
                rowid = int(cursor.lastrowid)
                connection.execute(
                    "INSERT INTO history_events_fts "
                    "(rowid,content_text,event_id,session_id,role,event_kind) "
                    "VALUES (?,?,?,?,?,?)",
                    (
                        rowid,
                        event["content_text"],
                        event_id,
                        session_id,
                        event["role"],
                        event["event_kind"],
                    ),
                )
                if event["event_kind"] == "message":
                    message_delta += 1
                byte_delta += event["content_bytes"]
                if event["content_text"]:
                    preview = event["content_text"].replace("\n", " ")[:300]
                inserted.append(
                    ConversationEvent(
                        event_id=event_id,
                        session_id=session_id,
                        sequence=sequence,
                        event_kind=event["event_kind"],
                        role=event["role"],
                        content_text=event["content_text"],
                        content_sha256=event["content_sha256"],
                        content_bytes=event["content_bytes"],
                        parent_event_id=event["parent_event_id"],
                        agent_id=event["agent_id"],
                        operation_id=event["operation_id"],
                        model_id=event["model_id"],
                        route_id=event["route_id"],
                        profile_name=event["profile_name"],
                        workspace_checkpoint_id=event["workspace_checkpoint_id"],
                        artifact_refs=tuple(event["artifact_refs"]),
                        metadata=event["metadata"],
                        occurred_at_us=event["occurred_at_us"],
                    )
                )
            connection.execute(
                "UPDATE history_sessions SET last_sequence=?,event_count=event_count+?,"
                "message_count=message_count+?,stored_bytes=stored_bytes+?,"
                "preview=CASE WHEN ?='' THEN preview ELSE ? END,"
                "updated_at_us=MAX(updated_at_us,?) "
                "WHERE session_id=?",
                (
                    sequence,
                    len(inserted),
                    message_delta,
                    byte_delta,
                    preview,
                    preview,
                    max(event.occurred_at_us for event in inserted),
                    session_id,
                ),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return inserted

    def bind_session_scope(
        self,
        session_id: str,
        *,
        workspace_id: str = "",
        branch_id: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> SessionRecord:
        """Fill durable scope fields without allowing an identity rewrite."""

        session_id = _checked_id(session_id, "session_id")
        workspace_id = _checked_id(workspace_id, "workspace_id", optional=True)
        branch_id = _checked_id(branch_id, "branch_id", optional=True)
        patch = dict(metadata or {})
        _canonical_json(patch, "session metadata")
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT workspace_id,branch_id,metadata_json FROM history_sessions "
                "WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if not row:
                raise ConversationHistoryConflict(f"unknown session: {session_id}")
            current_workspace = str(row["workspace_id"] or "")
            current_branch = str(row["branch_id"] or "")
            if workspace_id and current_workspace and workspace_id != current_workspace:
                raise ConversationHistoryConflict("session workspace identity is immutable")
            if branch_id and current_branch and branch_id != current_branch:
                raise ConversationHistoryConflict("session branch identity is immutable")
            current_metadata = _decode_json(
                row["metadata_json"], "session metadata", dict
            )
            for key, value in patch.items():
                if key in current_metadata and current_metadata[key] != value:
                    raise ConversationHistoryConflict(
                        f"session metadata identity is immutable: {key}"
                    )
            current_metadata.update(patch)
            connection.execute(
                "UPDATE history_sessions SET workspace_id=?,branch_id=?,metadata_json=? "
                "WHERE session_id=?",
                (
                    current_workspace or workspace_id,
                    current_branch or branch_id,
                    _canonical_json(current_metadata, "session metadata"),
                    session_id,
                ),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_session(session_id)

    def create_workspace_checkpoint(
        self,
        checkpoint_id: str,
        *,
        workspace_id: str,
        repository_root: str,
        provider_kind: str,
        tree_sha256: str,
        manifest_artifact_ref: str,
        content_artifact_ref: str,
        dirty_tracked_sha256: str,
        untracked_manifest_sha256: str,
        base_revision: str = "",
        workspace_index_generation: int = 0,
        created_session_id: str = "",
        created_event_id: str = "",
        metadata: Mapping[str, Any] | None = None,
        created_at_us: int | None = None,
    ) -> WorkspaceCheckpointRecord:
        """Persist one already-materialized, content-addressed checkpoint.

        Capture code must write and verify both artifact references before
        calling this method. A manifest-only record cannot be marked ready.
        """

        checkpoint_id = _checked_id(checkpoint_id, "checkpoint_id")
        workspace_id = _checked_id(workspace_id, "workspace_id")
        repository_root = _checked_repository_root(repository_root)
        provider_kind = _checked_text(provider_kind, "provider_kind", maximum=64)
        if provider_kind not in _CHECKPOINT_PROVIDERS:
            raise ConversationHistoryValidation("unsupported workspace checkpoint provider")
        base_revision = _checked_text(base_revision, "base_revision", maximum=160)
        tree_sha256 = _checked_sha256(tree_sha256, "tree_sha256")
        manifest_artifact_ref = _checked_sha256(
            manifest_artifact_ref, "manifest_artifact_ref"
        )
        content_artifact_ref = _checked_sha256(
            content_artifact_ref, "content_artifact_ref"
        )
        dirty_tracked_sha256 = _checked_sha256(
            dirty_tracked_sha256, "dirty_tracked_sha256"
        )
        untracked_manifest_sha256 = _checked_sha256(
            untracked_manifest_sha256, "untracked_manifest_sha256"
        )
        workspace_index_generation = _checked_generation(workspace_index_generation)
        created_session_id = _checked_id(
            created_session_id, "created_session_id", optional=True
        )
        created_event_id = _checked_id(
            created_event_id, "created_event_id", optional=True
        )
        if created_event_id and not created_session_id:
            raise ConversationHistoryValidation(
                "created_event_id requires created_session_id"
            )
        metadata_json = _canonical_json(dict(metadata or {}), "checkpoint metadata")
        timestamp = _checked_timestamp(created_at_us)
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if created_session_id:
                session = connection.execute(
                    "SELECT 1 FROM history_sessions WHERE session_id=?",
                    (created_session_id,),
                ).fetchone()
                if not session:
                    raise ConversationHistoryConflict(
                        "checkpoint creator session does not exist"
                    )
            if created_event_id:
                event = connection.execute(
                    "SELECT session_id FROM history_events WHERE event_id=?",
                    (created_event_id,),
                ).fetchone()
                if not event or event["session_id"] != created_session_id:
                    raise ConversationHistoryConflict(
                        "checkpoint creator event does not belong to its session"
                    )
            connection.execute(
                "INSERT INTO workspace_checkpoints ("
                "checkpoint_id,workspace_id,repository_root,provider_kind,"
                "base_revision,tree_sha256,manifest_artifact_ref,content_artifact_ref,"
                "dirty_tracked_sha256,untracked_manifest_sha256,"
                "workspace_index_generation,state,created_session_id,created_event_id,"
                "created_at_us,metadata_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    checkpoint_id,
                    workspace_id,
                    repository_root,
                    provider_kind,
                    base_revision,
                    tree_sha256,
                    manifest_artifact_ref,
                    content_artifact_ref,
                    dirty_tracked_sha256,
                    untracked_manifest_sha256,
                    workspace_index_generation,
                    "ready",
                    created_session_id or None,
                    created_event_id or None,
                    timestamp,
                    metadata_json,
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as exc:
            if connection.in_transaction:
                connection.rollback()
            raise ConversationHistoryConflict(
                f"workspace checkpoint creation conflict: {exc}"
            ) from exc
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_workspace_checkpoint(checkpoint_id)

    def get_workspace_checkpoint(self, checkpoint_id: str) -> WorkspaceCheckpointRecord:
        checkpoint_id = _checked_id(checkpoint_id, "checkpoint_id")
        connection = self._connection(read_only=True)
        try:
            row = connection.execute(
                "SELECT * FROM workspace_checkpoints WHERE checkpoint_id=?",
                (checkpoint_id,),
            ).fetchone()
        finally:
            connection.close()
        if not row:
            raise ConversationHistoryConflict(f"unknown workspace checkpoint: {checkpoint_id}")
        return _checkpoint_from_row(row)

    def list_workspace_checkpoints(
        self,
        *,
        workspace_id: str = "",
        created_session_id: str = "",
        state: str = "",
        limit: int = 100,
        before_created_at_us: int | None = None,
        before_checkpoint_id: str = "",
    ) -> list[WorkspaceCheckpointRecord]:
        limit = _bounded_limit(limit, MAX_PAGE_SIZE)
        clauses: list[str] = []
        params: list[Any] = []
        if workspace_id:
            clauses.append("workspace_id=?")
            params.append(_checked_id(workspace_id, "workspace_id"))
        if created_session_id:
            clauses.append("created_session_id=?")
            params.append(_checked_id(created_session_id, "created_session_id"))
        if state:
            state = _checked_text(state, "checkpoint state", maximum=32)
            if state not in _CHECKPOINT_STATES:
                raise ConversationHistoryValidation("unsupported workspace checkpoint state")
            clauses.append("state=?")
            params.append(state)
        if before_created_at_us is not None:
            timestamp = _checked_timestamp(before_created_at_us)
            cursor_id = _checked_id(before_checkpoint_id, "before_checkpoint_id")
            clauses.append(
                "(created_at_us < ? OR (created_at_us = ? AND checkpoint_id < ?))"
            )
            params.extend([timestamp, timestamp, cursor_id])
        elif before_checkpoint_id:
            raise ConversationHistoryValidation(
                "before_checkpoint_id requires before_created_at_us"
            )
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        connection = self._connection(read_only=True)
        try:
            rows = connection.execute(
                "SELECT * FROM workspace_checkpoints"
                + where
                + " ORDER BY created_at_us DESC,checkpoint_id DESC LIMIT ?",
                params,
            ).fetchall()
        finally:
            connection.close()
        return [_checkpoint_from_row(row) for row in rows]

    def invalidate_workspace_checkpoint(
        self,
        checkpoint_id: str,
        *,
        reason: str,
        invalidated_at_us: int | None = None,
    ) -> WorkspaceCheckpointRecord:
        checkpoint_id = _checked_id(checkpoint_id, "checkpoint_id")
        reason = _checked_text(reason, "invalidation reason", maximum=1_000).strip()
        if not reason:
            raise ConversationHistoryValidation("invalidation reason must not be empty")
        timestamp = _checked_timestamp(invalidated_at_us)
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE workspace_checkpoints SET state='invalidated',"
                "invalidated_at_us=?,invalidation_reason=? "
                "WHERE checkpoint_id=? AND state='ready'",
                (timestamp, reason, checkpoint_id),
            )
            if cursor.rowcount != 1:
                row = connection.execute(
                    "SELECT state FROM workspace_checkpoints WHERE checkpoint_id=?",
                    (checkpoint_id,),
                ).fetchone()
                if not row:
                    raise ConversationHistoryConflict(
                        f"unknown workspace checkpoint: {checkpoint_id}"
                    )
                raise ConversationHistoryConflict(
                    f"workspace checkpoint is already {row['state']}"
                )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_workspace_checkpoint(checkpoint_id)

    def acquire_workspace_lease(
        self,
        lease_id: str,
        *,
        workspace_id: str,
        workspace_root: str,
        holder_session_id: str,
        purpose: str,
        ttl_seconds: int,
        holder_agent_id: str = "",
        metadata: Mapping[str, Any] | None = None,
        acquired_at_us: int | None = None,
    ) -> WorkspaceLeaseRecord:
        lease_id = _checked_id(lease_id, "lease_id")
        workspace_id = _checked_id(workspace_id, "workspace_id")
        workspace_root = _checked_repository_root(workspace_root)
        holder_session_id = _checked_id(holder_session_id, "holder_session_id")
        holder_agent_id = _checked_id(
            holder_agent_id, "holder_agent_id", optional=True
        )
        purpose = _checked_text(purpose, "lease purpose", maximum=64)
        if purpose not in _LEASE_PURPOSES:
            raise ConversationHistoryValidation("unsupported workspace lease purpose")
        ttl_seconds = _checked_lease_ttl(ttl_seconds)
        acquired = _checked_timestamp(acquired_at_us)
        expires = acquired + ttl_seconds * 1_000_000
        if expires > 2**63 - 1:
            raise ConversationHistoryValidation("workspace lease expiry is too large")
        metadata_json = _canonical_json(dict(metadata or {}), "workspace lease metadata")

        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            _expire_workspace_leases(connection, acquired)
            holder = connection.execute(
                "SELECT 1 FROM history_sessions WHERE session_id=?",
                (holder_session_id,),
            ).fetchone()
            if not holder:
                raise ConversationHistoryConflict("workspace lease holder session does not exist")
            conflict = connection.execute(
                "SELECT lease_id,workspace_id,workspace_root FROM workspace_leases "
                "WHERE state='active' AND (workspace_id=? OR workspace_root=?) LIMIT 1",
                (workspace_id, workspace_root),
            ).fetchone()
            if conflict:
                raise ConversationHistoryConflict(
                    "workspace is already leased by " + str(conflict["lease_id"])
                )
            connection.execute(
                "INSERT INTO workspace_leases ("
                "lease_id,workspace_id,workspace_root,holder_session_id,holder_agent_id,"
                "purpose,state,acquired_at_us,heartbeat_at_us,expires_at_us,metadata_json"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    lease_id,
                    workspace_id,
                    workspace_root,
                    holder_session_id,
                    holder_agent_id,
                    purpose,
                    "active",
                    acquired,
                    acquired,
                    expires,
                    metadata_json,
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as exc:
            if connection.in_transaction:
                connection.rollback()
            raise ConversationHistoryConflict(
                f"workspace lease acquisition conflict: {exc}"
            ) from exc
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_workspace_lease(lease_id)

    def get_workspace_lease(self, lease_id: str) -> WorkspaceLeaseRecord:
        lease_id = _checked_id(lease_id, "lease_id")
        connection = self._connection(read_only=True)
        try:
            row = connection.execute(
                "SELECT * FROM workspace_leases WHERE lease_id=?", (lease_id,)
            ).fetchone()
        finally:
            connection.close()
        if not row:
            raise ConversationHistoryConflict(f"unknown workspace lease: {lease_id}")
        return _lease_from_row(row)

    def list_workspace_leases(
        self,
        *,
        workspace_id: str = "",
        holder_session_id: str = "",
        state: str = "",
        limit: int = 100,
        before_acquired_at_us: int | None = None,
        before_lease_id: str = "",
    ) -> list[WorkspaceLeaseRecord]:
        limit = _bounded_limit(limit, MAX_PAGE_SIZE)
        clauses: list[str] = []
        params: list[Any] = []
        if workspace_id:
            clauses.append("workspace_id=?")
            params.append(_checked_id(workspace_id, "workspace_id"))
        if holder_session_id:
            clauses.append("holder_session_id=?")
            params.append(_checked_id(holder_session_id, "holder_session_id"))
        if state:
            state = _checked_text(state, "workspace lease state", maximum=32)
            if state not in _LEASE_STATES:
                raise ConversationHistoryValidation("unsupported workspace lease state")
            clauses.append("state=?")
            params.append(state)
        if before_acquired_at_us is not None:
            timestamp = _checked_timestamp(before_acquired_at_us)
            cursor_id = _checked_id(before_lease_id, "before_lease_id")
            clauses.append(
                "(acquired_at_us < ? OR (acquired_at_us = ? AND lease_id < ?))"
            )
            params.extend([timestamp, timestamp, cursor_id])
        elif before_lease_id:
            raise ConversationHistoryValidation(
                "before_lease_id requires before_acquired_at_us"
            )
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        connection = self._connection(read_only=True)
        try:
            rows = connection.execute(
                "SELECT * FROM workspace_leases"
                + where
                + " ORDER BY acquired_at_us DESC,lease_id DESC LIMIT ?",
                params,
            ).fetchall()
        finally:
            connection.close()
        return [_lease_from_row(row) for row in rows]

    def renew_workspace_lease(
        self,
        lease_id: str,
        *,
        holder_session_id: str,
        ttl_seconds: int,
        renewed_at_us: int | None = None,
    ) -> WorkspaceLeaseRecord:
        lease_id = _checked_id(lease_id, "lease_id")
        holder_session_id = _checked_id(holder_session_id, "holder_session_id")
        ttl_seconds = _checked_lease_ttl(ttl_seconds)
        renewed = _checked_timestamp(renewed_at_us)
        expires = renewed + ttl_seconds * 1_000_000
        if expires > 2**63 - 1:
            raise ConversationHistoryValidation("workspace lease expiry is too large")
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            _expire_workspace_leases(connection, renewed)
            cursor = connection.execute(
                "UPDATE workspace_leases SET heartbeat_at_us=?,expires_at_us=? "
                "WHERE lease_id=? AND holder_session_id=? AND state='active'",
                (renewed, expires, lease_id, holder_session_id),
            )
            if cursor.rowcount != 1:
                raise ConversationHistoryConflict(
                    "workspace lease is unavailable or owned by another session"
                )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_workspace_lease(lease_id)

    def release_workspace_lease(
        self,
        lease_id: str,
        *,
        holder_session_id: str,
        reason: str,
        released_at_us: int | None = None,
    ) -> WorkspaceLeaseRecord:
        lease_id = _checked_id(lease_id, "lease_id")
        holder_session_id = _checked_id(holder_session_id, "holder_session_id")
        reason = _checked_text(reason, "workspace lease release reason", maximum=1_000).strip()
        if not reason:
            raise ConversationHistoryValidation(
                "workspace lease release reason must not be empty"
            )
        released = _checked_timestamp(released_at_us)
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            _expire_workspace_leases(connection, released)
            cursor = connection.execute(
                "UPDATE workspace_leases SET state='released',released_at_us=?,"
                "release_reason=? WHERE lease_id=? AND holder_session_id=? "
                "AND state='active'",
                (released, reason, lease_id, holder_session_id),
            )
            if cursor.rowcount != 1:
                raise ConversationHistoryConflict(
                    "workspace lease is unavailable or owned by another session"
                )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_workspace_lease(lease_id)

    def reap_expired_workspace_leases(self, *, now_us: int | None = None) -> int:
        now = _checked_timestamp(now_us)
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            count = _expire_workspace_leases(connection, now)
            connection.commit()
            return count
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def get_session(self, session_id: str) -> SessionRecord:
        session_id = _checked_id(session_id, "session_id")
        connection = self._connection(read_only=True)
        try:
            row = connection.execute(
                "SELECT * FROM history_sessions WHERE session_id=?", (session_id,)
            ).fetchone()
        finally:
            connection.close()
        if not row:
            raise ConversationHistoryConflict(f"unknown session: {session_id}")
        return _session_from_row(row)

    def get_event(self, event_id: str) -> ConversationEvent:
        event_id = _checked_id(event_id, "event_id")
        connection = self._connection(read_only=True)
        try:
            row = connection.execute(
                "SELECT * FROM history_events WHERE event_id=?", (event_id,)
            ).fetchone()
        finally:
            connection.close()
        if not row:
            raise ConversationHistoryConflict(f"unknown event: {event_id}")
        return _event_from_row(row)

    def get_events_by_ids(self, event_ids: Sequence[str]) -> list[ConversationEvent]:
        """Return known events in caller order for at most one bounded page."""

        if not isinstance(event_ids, (list, tuple)) or not event_ids:
            return []
        if len(event_ids) > MAX_PAGE_SIZE:
            raise ConversationHistoryValidation(
                f"event_ids may contain at most {MAX_PAGE_SIZE} entries"
            )
        checked = [_checked_id(value, "event_id") for value in event_ids]
        connection = self._connection(read_only=True)
        try:
            return _events_by_ids(connection, checked)
        finally:
            connection.close()

    def session_exists(self, session_id: str) -> bool:
        session_id = _checked_id(session_id, "session_id")
        connection = self._connection(read_only=True)
        try:
            return connection.execute(
                "SELECT 1 FROM history_sessions WHERE session_id=?", (session_id,)
            ).fetchone() is not None
        finally:
            connection.close()

    def list_sessions(
        self,
        *,
        limit: int = 100,
        before_updated_at_us: int | None = None,
        before_session_id: str = "",
        workspace_id: str = "",
    ) -> list[SessionRecord]:
        limit = _bounded_limit(limit, MAX_PAGE_SIZE)
        clauses: list[str] = []
        params: list[Any] = []
        if before_updated_at_us is not None:
            timestamp = _checked_timestamp(before_updated_at_us)
            cursor_id = _checked_id(before_session_id, "before_session_id")
            clauses.append("(updated_at_us < ? OR (updated_at_us = ? AND session_id < ?))")
            params.extend([timestamp, timestamp, cursor_id])
        elif before_session_id:
            raise ConversationHistoryValidation(
                "before_session_id requires before_updated_at_us"
            )
        if workspace_id:
            clauses.append("workspace_id=?")
            params.append(_checked_id(workspace_id, "workspace_id"))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        connection = self._connection(read_only=True)
        try:
            rows = connection.execute(
                "SELECT * FROM history_sessions"
                + where
                + " ORDER BY updated_at_us DESC,session_id DESC LIMIT ?",
                params,
            ).fetchall()
        finally:
            connection.close()
        return [_session_from_row(row) for row in rows]

    def get_events(
        self,
        session_id: str,
        *,
        limit: int = 100,
        before_sequence: int | None = None,
        after_sequence: int | None = None,
        event_kinds: Iterable[str] = (),
    ) -> list[ConversationEvent]:
        session_id = _checked_id(session_id, "session_id")
        limit = _bounded_limit(limit, MAX_PAGE_SIZE)
        if before_sequence is not None and after_sequence is not None:
            raise ConversationHistoryValidation(
                "before_sequence and after_sequence are mutually exclusive"
            )
        params: list[Any] = [session_id]
        where = "session_id=?"
        kinds = [_checked_kind(value) for value in event_kinds]
        if kinds:
            where += " AND event_kind IN (" + ",".join("?" for _ in kinds) + ")"
            params.extend(kinds)
        if before_sequence is not None:
            if (
                isinstance(before_sequence, bool)
                or not isinstance(before_sequence, int)
                or before_sequence < 1
            ):
                raise ConversationHistoryValidation(
                    "before_sequence must be a positive integer"
                )
            where += " AND sequence < ?"
            params.append(before_sequence)
        if after_sequence is not None:
            if (
                isinstance(after_sequence, bool)
                or not isinstance(after_sequence, int)
                or after_sequence < 0
            ):
                raise ConversationHistoryValidation(
                    "after_sequence must be an integer >= 0"
                )
            where += " AND sequence > ?"
            params.append(after_sequence)
        params.append(limit)
        connection = self._connection(read_only=True)
        try:
            if after_sequence is not None:
                rows = connection.execute(
                    "SELECT * FROM history_events WHERE "
                    + where
                    + " ORDER BY sequence ASC LIMIT ?",
                    params,
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM history_events WHERE "
                    + where
                    + " ORDER BY sequence DESC LIMIT ?",
                    params,
                ).fetchall()
        finally:
            connection.close()
        if after_sequence is None:
            rows = list(reversed(rows))
        return [_event_from_row(row) for row in rows]

    def children(
        self,
        session_id: str,
        *,
        limit: int = 100,
        after_created_at_us: int | None = None,
        after_session_id: str = "",
    ) -> list[SessionRecord]:
        session_id = _checked_id(session_id, "session_id")
        self.get_session(session_id)
        limit = _bounded_limit(limit, MAX_PAGE_SIZE)
        clauses = ["parent_session_id=?"]
        params: list[Any] = [session_id]
        if after_created_at_us is not None:
            timestamp = _checked_timestamp(after_created_at_us)
            cursor_id = _checked_id(after_session_id, "after_session_id")
            clauses.append(
                "(created_at_us > ? OR (created_at_us = ? AND session_id > ?))"
            )
            params.extend([timestamp, timestamp, cursor_id])
        elif after_session_id:
            raise ConversationHistoryValidation(
                "after_session_id requires after_created_at_us"
            )
        params.append(limit)
        connection = self._connection(read_only=True)
        try:
            rows = connection.execute(
                "SELECT * FROM history_sessions WHERE "
                + " AND ".join(clauses)
                + " ORDER BY created_at_us,session_id LIMIT ?",
                params,
            ).fetchall()
        finally:
            connection.close()
        return [_session_from_row(row) for row in rows]

    def event_window(
        self,
        event_id: str,
        *,
        before: int = 20,
        after: int = 20,
    ) -> list[ConversationEvent]:
        event_id = _checked_id(event_id, "event_id")
        before = _bounded_limit(before + 1, MAX_PAGE_SIZE) - 1
        after = _bounded_limit(after + 1, MAX_PAGE_SIZE) - 1
        connection = self._connection(read_only=True)
        try:
            target = connection.execute(
                "SELECT session_id,sequence FROM history_events WHERE event_id=?",
                (event_id,),
            ).fetchone()
            if not target:
                raise ConversationHistoryConflict(f"unknown event: {event_id}")
            rows = connection.execute(
                "SELECT * FROM history_events WHERE session_id=? AND sequence BETWEEN ? AND ? "
                "ORDER BY sequence",
                (
                    target["session_id"],
                    max(1, int(target["sequence"]) - before),
                    int(target["sequence"]) + after,
                ),
            ).fetchall()
        finally:
            connection.close()
        return [_event_from_row(row) for row in rows]

    def search_events(
        self,
        query: str,
        *,
        limit: int = 50,
        session_id: str = "",
        event_kinds: Iterable[str] = (),
        roles: Iterable[str] = (),
        occurred_from_us: int | None = None,
        occurred_to_us: int | None = None,
    ) -> list[dict[str, Any]]:
        limit = _bounded_limit(limit, MAX_SEARCH_RESULTS)
        clauses = ["history_events_fts MATCH ?"]
        params: list[Any] = [_fts_query(query)]
        if session_id:
            clauses.append("e.session_id=?")
            params.append(_checked_id(session_id, "session_id"))
        kinds = [_checked_kind(value) for value in event_kinds]
        if kinds:
            clauses.append("e.event_kind IN (" + ",".join("?" for _ in kinds) + ")")
            params.extend(kinds)
        checked_roles = [_checked_text(value, "role", maximum=64) for value in roles]
        if checked_roles:
            clauses.append("e.role IN (" + ",".join("?" for _ in checked_roles) + ")")
            params.extend(checked_roles)
        if occurred_from_us is not None:
            clauses.append("e.occurred_at_us>=?")
            params.append(_checked_timestamp(occurred_from_us))
        if occurred_to_us is not None:
            clauses.append("e.occurred_at_us<=?")
            params.append(_checked_timestamp(occurred_to_us))
        params.append(limit)
        connection = self._connection(read_only=True)
        try:
            rows = connection.execute(
                "SELECT e.*,bm25(history_events_fts) AS rank,"
                "snippet(history_events_fts,0,'[',']',' … ',24) AS snippet "
                "FROM history_events_fts JOIN history_events e "
                "ON e.rowid=history_events_fts.rowid WHERE "
                + " AND ".join(clauses)
                + " ORDER BY rank,e.occurred_at_us DESC,e.event_id LIMIT ?",
                params,
            ).fetchall()
        except sqlite3.Error as exc:
            raise ConversationHistoryError(f"history search failed: {exc}") from exc
        finally:
            connection.close()
        results = []
        for row in rows:
            result = asdict(_event_from_row(row))
            result["rank"] = float(row["rank"])
            result["snippet"] = str(row["snippet"] or "")
            results.append(result)
        return results

    def lineage(self, session_id: str) -> list[SessionRecord]:
        """Return the root-to-current ancestor chain for one session."""

        session_id = _checked_id(session_id, "session_id")
        connection = self._connection(read_only=True)
        try:
            rows = connection.execute(
                "WITH RECURSIVE ancestors AS ("
                "SELECT *,0 AS depth FROM history_sessions WHERE session_id=? "
                "UNION ALL "
                "SELECT p.*,a.depth+1 FROM history_sessions p JOIN ancestors a "
                "ON a.parent_session_id=p.session_id WHERE a.depth<128"
                ") SELECT * FROM ancestors ORDER BY depth DESC",
                (session_id,),
            ).fetchall()
        finally:
            connection.close()
        if not rows:
            raise ConversationHistoryConflict(f"unknown session: {session_id}")
        if len(rows) == 129 and rows[0]["parent_session_id"]:
            raise ConversationHistoryConflict("session lineage exceeds 128 ancestors")
        return [_session_from_row(row) for row in rows]

    def health(self) -> dict[str, Any]:
        """Return a constant-time read-only database readiness snapshot."""

        connection = self._connection(read_only=True)
        try:
            schema_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            journal_mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0])
            connection.execute("SELECT 1").fetchone()
        except sqlite3.Error as exc:
            raise ConversationHistoryError(f"history health check failed: {exc}") from exc
        finally:
            connection.close()
        return {
            "ok": schema_version == LATEST_SCHEMA_VERSION and journal_mode.lower() == "wal",
            "schema_version": schema_version,
            "journal_mode": journal_mode.lower(),
        }

    def verify(self) -> dict[str, Any]:
        connection = self._connection()
        try:
            quick = [str(row[0]) for row in connection.execute("PRAGMA quick_check")]
            foreign = [tuple(row) for row in connection.execute("PRAGMA foreign_key_check")]
            connection.execute(
                "INSERT INTO history_events_fts(history_events_fts) VALUES('integrity-check')"
            )
            connection.execute(
                "INSERT INTO memory_records_fts(memory_records_fts) VALUES('integrity-check')"
            )
            events = int(connection.execute("SELECT COUNT(*) FROM history_events").fetchone()[0])
            sessions = int(
                connection.execute("SELECT COUNT(*) FROM history_sessions").fetchone()[0]
            )
            checkpoints = int(
                connection.execute("SELECT COUNT(*) FROM workspace_checkpoints").fetchone()[0]
            )
            leases = int(
                connection.execute("SELECT COUNT(*) FROM workspace_leases").fetchone()[0]
            )
            memories = int(
                connection.execute("SELECT COUNT(*) FROM memory_records").fetchone()[0]
            )
            memory_relations = int(
                connection.execute("SELECT COUNT(*) FROM memory_relations").fetchone()[0]
            )
            projected = int(
                connection.execute(
                    "SELECT COALESCE(SUM(event_count),0) FROM history_sessions"
                ).fetchone()[0]
            )
            projection_error = connection.execute(
                "SELECT s.session_id FROM history_sessions s LEFT JOIN ("
                "SELECT session_id,COUNT(*) AS event_count,"
                "SUM(CASE WHEN event_kind='message' THEN 1 ELSE 0 END) AS message_count,"
                "COALESCE(SUM(content_bytes),0) AS stored_bytes,"
                "COALESCE(MAX(sequence),0) AS last_sequence "
                "FROM history_events GROUP BY session_id) e ON e.session_id=s.session_id "
                "WHERE s.event_count<>COALESCE(e.event_count,0) "
                "OR s.message_count<>COALESCE(e.message_count,0) "
                "OR s.stored_bytes<>COALESCE(e.stored_bytes,0) "
                "OR s.last_sequence<>COALESCE(e.last_sequence,0) LIMIT 1"
            ).fetchone()
        except sqlite3.Error as exc:
            raise ConversationHistoryError(f"history verification failed: {exc}") from exc
        finally:
            connection.close()
        ok = (
            quick == ["ok"]
            and not foreign
            and events == projected
            and projection_error is None
        )
        return {
            "ok": ok,
            "quick_check": quick,
            "foreign_key_errors": foreign,
            "sessions": sessions,
            "workspace_checkpoints": checkpoints,
            "workspace_leases": leases,
            "memories": memories,
            "memory_relations": memory_relations,
            "events": events,
            "projected_events": projected,
            "projection_error_session": (
                str(projection_error["session_id"]) if projection_error else ""
            ),
            "schema_version": LATEST_SCHEMA_VERSION,
        }

    def optimize(self) -> dict[str, Any]:
        connection = self._connection()
        try:
            connection.execute(
                "INSERT INTO history_events_fts(history_events_fts) VALUES('optimize')"
            )
            connection.execute(
                "INSERT INTO memory_records_fts(memory_records_fts) VALUES('optimize')"
            )
            connection.execute("PRAGMA optimize")
            checkpoint = tuple(connection.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone())
        except sqlite3.Error as exc:
            raise ConversationHistoryError(f"history optimize failed: {exc}") from exc
        finally:
            connection.close()
        return {"ok": True, "wal_checkpoint": checkpoint}


class AsyncConversationHistoryStore:
    """Non-blocking facade over bounded synchronous SQLite operations.

    ``asyncio.to_thread`` is deliberate: it preserves the standard-library
    SQLite dependency and uses a separate checked connection per operation.
    A future measured adapter change does not alter the durable schema.
    """

    def __init__(self, store: ConversationHistoryStore) -> None:
        self.store = store

    async def create_session(self, *args: Any, **kwargs: Any) -> SessionRecord:
        return await asyncio.to_thread(self.store.create_session, *args, **kwargs)

    async def append_events(self, *args: Any, **kwargs: Any) -> list[ConversationEvent]:
        return await asyncio.to_thread(self.store.append_events, *args, **kwargs)

    async def get_session(self, *args: Any, **kwargs: Any) -> SessionRecord:
        return await asyncio.to_thread(self.store.get_session, *args, **kwargs)

    async def bind_session_scope(self, *args: Any, **kwargs: Any) -> SessionRecord:
        return await asyncio.to_thread(
            self.store.bind_session_scope, *args, **kwargs
        )

    async def get_event(self, *args: Any, **kwargs: Any) -> ConversationEvent:
        return await asyncio.to_thread(self.store.get_event, *args, **kwargs)

    async def create_workspace_checkpoint(
        self, *args: Any, **kwargs: Any
    ) -> WorkspaceCheckpointRecord:
        return await asyncio.to_thread(
            self.store.create_workspace_checkpoint, *args, **kwargs
        )

    async def get_workspace_checkpoint(
        self, *args: Any, **kwargs: Any
    ) -> WorkspaceCheckpointRecord:
        return await asyncio.to_thread(
            self.store.get_workspace_checkpoint, *args, **kwargs
        )

    async def list_workspace_checkpoints(
        self, *args: Any, **kwargs: Any
    ) -> list[WorkspaceCheckpointRecord]:
        return await asyncio.to_thread(
            self.store.list_workspace_checkpoints, *args, **kwargs
        )

    async def invalidate_workspace_checkpoint(
        self, *args: Any, **kwargs: Any
    ) -> WorkspaceCheckpointRecord:
        return await asyncio.to_thread(
            self.store.invalidate_workspace_checkpoint, *args, **kwargs
        )

    async def acquire_workspace_lease(
        self, *args: Any, **kwargs: Any
    ) -> WorkspaceLeaseRecord:
        return await asyncio.to_thread(
            self.store.acquire_workspace_lease, *args, **kwargs
        )

    async def get_workspace_lease(
        self, *args: Any, **kwargs: Any
    ) -> WorkspaceLeaseRecord:
        return await asyncio.to_thread(self.store.get_workspace_lease, *args, **kwargs)

    async def list_workspace_leases(
        self, *args: Any, **kwargs: Any
    ) -> list[WorkspaceLeaseRecord]:
        return await asyncio.to_thread(self.store.list_workspace_leases, *args, **kwargs)

    async def renew_workspace_lease(
        self, *args: Any, **kwargs: Any
    ) -> WorkspaceLeaseRecord:
        return await asyncio.to_thread(
            self.store.renew_workspace_lease, *args, **kwargs
        )

    async def release_workspace_lease(
        self, *args: Any, **kwargs: Any
    ) -> WorkspaceLeaseRecord:
        return await asyncio.to_thread(
            self.store.release_workspace_lease, *args, **kwargs
        )

    async def reap_expired_workspace_leases(
        self, *args: Any, **kwargs: Any
    ) -> int:
        return await asyncio.to_thread(
            self.store.reap_expired_workspace_leases, *args, **kwargs
        )

    async def get_events(self, *args: Any, **kwargs: Any) -> list[ConversationEvent]:
        return await asyncio.to_thread(self.store.get_events, *args, **kwargs)

    async def list_sessions(self, *args: Any, **kwargs: Any) -> list[SessionRecord]:
        return await asyncio.to_thread(self.store.list_sessions, *args, **kwargs)

    async def children(self, *args: Any, **kwargs: Any) -> list[SessionRecord]:
        return await asyncio.to_thread(self.store.children, *args, **kwargs)

    async def search_events(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.store.search_events, *args, **kwargs)

    async def event_window(self, *args: Any, **kwargs: Any) -> list[ConversationEvent]:
        return await asyncio.to_thread(self.store.event_window, *args, **kwargs)

    async def lineage(self, *args: Any, **kwargs: Any) -> list[SessionRecord]:
        return await asyncio.to_thread(self.store.lineage, *args, **kwargs)

    async def health(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self.store.health, *args, **kwargs)

    async def verify(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self.store.verify, *args, **kwargs)

    async def optimize(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self.store.optimize, *args, **kwargs)


def collect_conversation_history_artifact_refs(
    path: str | Path,
) -> set[str]:
    """Read all durable artifact references without creating or migrating a DB.

    Artifact GC uses this read-only path. Missing databases and older schemas
    legitimately contribute no references. Required checkpoint references are
    strict SHA-256 keys; generic event/memory references that are not artifact
    store keys are ignored. Malformed JSON or an unreadable existing database
    fails closed so GC can skip orphan deletion.
    """

    database = Path(path)
    if not database.exists():
        return set()
    try:
        connection = sqlite3.connect(
            f"file:{database.resolve().as_posix()}?mode=ro",
            uri=True,
            timeout=DEFAULT_BUSY_TIMEOUT_MS / 1_000,
        )
        try:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                    "('workspace_checkpoints','history_events','memory_records')"
                )
            }
            refs: set[str] = set()
            if "workspace_checkpoints" in tables:
                cursor = connection.execute(
                    "SELECT manifest_artifact_ref,content_artifact_ref "
                    "FROM workspace_checkpoints"
                )
                while True:
                    rows = cursor.fetchmany(500)
                    if not rows:
                        break
                    for row in rows:
                        for value in row:
                            text = str(value or "")
                            if _SHA256_RE.fullmatch(text) is None:
                                raise ConversationHistoryError(
                                    "workspace checkpoint contains an invalid artifact reference"
                                )
                            refs.add(text)
            for table, column, label in (
                ("history_events", "artifact_refs_json", "history event artifact refs"),
                (
                    "memory_records",
                    "evidence_artifact_refs_json",
                    "memory evidence artifact refs",
                ),
            ):
                if table not in tables:
                    continue
                cursor = connection.execute(f"SELECT {column} FROM {table}")
                while True:
                    rows = cursor.fetchmany(500)
                    if not rows:
                        break
                    for row in rows:
                        values = _decode_json(row[0], label, list)
                        for value in values:
                            text = str(value or "")
                            if _SHA256_RE.fullmatch(text):
                                refs.add(text)
            return refs
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise ConversationHistoryError(
            f"cannot scan conversation-history artifact references: {exc}"
        ) from exc


def collect_workspace_checkpoint_artifact_refs(path: str | Path) -> set[str]:
    """Compatibility alias for the complete conversation-history reference scan."""

    return collect_conversation_history_artifact_refs(path)


def _checked_timestamp(value: int | None) -> int:
    if value is None:
        return _now_us()
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConversationHistoryValidation("timestamp must be an integer >= 0")
    if value > 2**63 - 1:
        raise ConversationHistoryValidation("timestamp exceeds SQLite integer storage")
    return value


def _checked_kind(value: object) -> str:
    kind = _checked_text(value, "event_kind", maximum=64)
    if not _KIND_RE.fullmatch(kind):
        raise ConversationHistoryValidation("event_kind has an invalid shape")
    return kind


def _prepare_event(event: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        raise ConversationHistoryValidation("each event must be an object")
    event_kind = _checked_kind(event.get("event_kind"))
    role = _checked_text(event.get("role", ""), "role", maximum=64)
    content = event.get("content_text", "")
    if not isinstance(content, str):
        raise ConversationHistoryValidation("content_text must be text")
    try:
        content_bytes = content.encode("utf-8")
    except UnicodeError as exc:
        raise ConversationHistoryValidation("content_text contains invalid Unicode") from exc
    if len(content_bytes) > MAX_CONTENT_BYTES:
        raise ConversationHistoryValidation(
            "content_text exceeds the inline boundary; store it as an artifact"
        )
    event_id = _checked_id(event.get("event_id", ""), "event_id", optional=True)
    parent_event_id = _checked_id(
        event.get("parent_event_id", ""), "parent_event_id", optional=True
    )
    agent_id = _checked_id(event.get("agent_id", ""), "agent_id", optional=True)
    operation_id = _checked_id(
        event.get("operation_id", ""), "operation_id", optional=True
    )
    model_id = _checked_text(event.get("model_id", ""), "model_id", maximum=200)
    route_id = _checked_text(event.get("route_id", ""), "route_id", maximum=200)
    profile_name = _checked_text(
        event.get("profile_name", ""), "profile_name", maximum=200
    )
    workspace_checkpoint_id = _checked_id(
        event.get("workspace_checkpoint_id", ""),
        "workspace_checkpoint_id",
        optional=True,
    )
    artifact_refs_value = event.get("artifact_refs", [])
    if not isinstance(artifact_refs_value, (list, tuple)) or len(artifact_refs_value) > 256:
        raise ConversationHistoryValidation("artifact_refs must be a bounded list")
    artifact_refs = [
        _checked_id(value, "artifact reference") for value in artifact_refs_value
    ]
    metadata = event.get("metadata", {})
    if not isinstance(metadata, Mapping):
        raise ConversationHistoryValidation("event metadata must be an object")
    metadata = dict(metadata)
    return {
        "event_id": event_id,
        "event_kind": event_kind,
        "role": role,
        "content_text": content,
        "content_sha256": hashlib.sha256(content_bytes).hexdigest(),
        "content_bytes": len(content_bytes),
        "parent_event_id": parent_event_id,
        "agent_id": agent_id,
        "operation_id": operation_id,
        "model_id": model_id,
        "route_id": route_id,
        "profile_name": profile_name,
        "workspace_checkpoint_id": workspace_checkpoint_id,
        "artifact_refs": artifact_refs,
        "artifact_refs_json": _canonical_json(artifact_refs, "artifact_refs"),
        "metadata": metadata,
        "metadata_json": _canonical_json(metadata, "event metadata"),
        "occurred_at_us": _checked_timestamp(event.get("occurred_at_us")),
    }


def _session_from_row(row: sqlite3.Row) -> SessionRecord:
    return SessionRecord(
        session_id=str(row["session_id"]),
        parent_session_id=str(row["parent_session_id"] or ""),
        fork_event_id=str(row["fork_event_id"] or ""),
        mode=str(row["mode"]),
        title=str(row["title"]),
        status=str(row["status"]),
        workspace_id=str(row["workspace_id"]),
        workspace_checkpoint_id=str(row["workspace_checkpoint_id"]),
        branch_id=str(row["branch_id"]),
        created_at_us=int(row["created_at_us"]),
        updated_at_us=int(row["updated_at_us"]),
        last_sequence=int(row["last_sequence"]),
        event_count=int(row["event_count"]),
        message_count=int(row["message_count"]),
        stored_bytes=int(row["stored_bytes"]),
        preview=str(row["preview"]),
        metadata=_decode_json(row["metadata_json"], "session metadata", dict),
    )


def _event_from_row(row: sqlite3.Row) -> ConversationEvent:
    content = str(row["content_text"])
    encoded = content.encode("utf-8")
    expected_sha = hashlib.sha256(encoded).hexdigest()
    if expected_sha != row["content_sha256"] or len(encoded) != row["content_bytes"]:
        raise ConversationHistoryError("stored event content identity mismatch")
    refs = _decode_json(row["artifact_refs_json"], "artifact refs", list)
    metadata = _decode_json(row["metadata_json"], "event metadata", dict)
    return ConversationEvent(
        event_id=str(row["event_id"]),
        session_id=str(row["session_id"]),
        sequence=int(row["sequence"]),
        event_kind=str(row["event_kind"]),
        role=str(row["role"]),
        content_text=content,
        content_sha256=str(row["content_sha256"]),
        content_bytes=int(row["content_bytes"]),
        parent_event_id=str(row["parent_event_id"]),
        agent_id=str(row["agent_id"]),
        operation_id=str(row["operation_id"]),
        model_id=str(row["model_id"]),
        route_id=str(row["route_id"]),
        profile_name=str(row["profile_name"]),
        workspace_checkpoint_id=str(row["workspace_checkpoint_id"]),
        artifact_refs=tuple(str(value) for value in refs),
        metadata=metadata,
        occurred_at_us=int(row["occurred_at_us"]),
    )


def _checkpoint_from_row(row: sqlite3.Row) -> WorkspaceCheckpointRecord:
    return WorkspaceCheckpointRecord(
        checkpoint_id=str(row["checkpoint_id"]),
        workspace_id=str(row["workspace_id"]),
        repository_root=str(row["repository_root"]),
        provider_kind=str(row["provider_kind"]),
        base_revision=str(row["base_revision"]),
        tree_sha256=str(row["tree_sha256"]),
        manifest_artifact_ref=str(row["manifest_artifact_ref"]),
        content_artifact_ref=str(row["content_artifact_ref"]),
        dirty_tracked_sha256=str(row["dirty_tracked_sha256"]),
        untracked_manifest_sha256=str(row["untracked_manifest_sha256"]),
        workspace_index_generation=int(row["workspace_index_generation"]),
        state=str(row["state"]),
        created_session_id=str(row["created_session_id"] or ""),
        created_event_id=str(row["created_event_id"] or ""),
        created_at_us=int(row["created_at_us"]),
        invalidated_at_us=int(row["invalidated_at_us"]),
        invalidation_reason=str(row["invalidation_reason"]),
        metadata=_decode_json(row["metadata_json"], "checkpoint metadata", dict),
    )


def _lease_from_row(row: sqlite3.Row) -> WorkspaceLeaseRecord:
    state = str(row["state"])
    if state not in _LEASE_STATES:
        raise ConversationHistoryError("stored workspace lease has an invalid state")
    purpose = str(row["purpose"])
    if purpose not in _LEASE_PURPOSES:
        raise ConversationHistoryError("stored workspace lease has an invalid purpose")
    return WorkspaceLeaseRecord(
        lease_id=str(row["lease_id"]),
        workspace_id=str(row["workspace_id"]),
        workspace_root=str(row["workspace_root"]),
        holder_session_id=str(row["holder_session_id"]),
        holder_agent_id=str(row["holder_agent_id"]),
        purpose=purpose,
        state=state,
        acquired_at_us=int(row["acquired_at_us"]),
        heartbeat_at_us=int(row["heartbeat_at_us"]),
        expires_at_us=int(row["expires_at_us"]),
        released_at_us=int(row["released_at_us"]),
        release_reason=str(row["release_reason"]),
        metadata=_decode_json(row["metadata_json"], "workspace lease metadata", dict),
    )
