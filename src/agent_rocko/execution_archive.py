"""Bounded, rebuildable execution metadata projection beside conversation history."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .execution_archive_sources import (
    EXECUTION_EVENT_TYPES,
    EXECUTION_SOURCE_VERSION,
    UNARCHIVED_RESULT_NOTICE,
    ExecutionArchiveBudgetExhausted,
    ExecutionArchiveIntegrityError,
    ExecutionSourceReader,
    canonical_bytes,
    digest,
)
from .harness_artifacts import ImmutableHarnessArtifactStore
from .harness_event_store import HarnessEventStore
from .history_index_recovery import open_history_index
from .historical_archive import HistoricalRecallAuthority


_POLICY = "execution-metadata-only-v1"
_FILTERS = frozenset({"operation_id", "workload_id", "tool_id", "selector", "status"})
_SELECTORS = ("arguments", "result", "receipt", "output")
# Wave 19: capsules whose records were purged with their retired branch; refresh never publishes them again.
_TOMBSTONE_SCHEMA = """
                CREATE TABLE IF NOT EXISTS execution_archive_purged_capsules (
                    capsule_id TEXT PRIMARY KEY
                )"""
_FTS_SCHEMA = """
                CREATE VIRTUAL TABLE IF NOT EXISTS execution_archive_fts USING fts5(
                    record_id UNINDEXED, capsule_id UNINDEXED, text, tokenize='porter unicode61'
                )"""
_FTS_MAX_TEXT_BYTES = 64 * 1024


def _safe_fts_query(query: str) -> str:
    import re
    terms = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    if not terms or len(terms) > 16 or any(len(t) > 64 for t in terms):
        raise ValueError("Execution FTS query needs 1-16 bounded words")
    return " OR ".join('"' + t + '"' for t in terms)


def _fts_index_text(record: dict[str, Any], body_bytes: bytes | None) -> str:
    parts = [
        str(record.get("tool_id") or ""),
        str(record.get("selector") or ""),
        str(record.get("status") or ""),
        str(record.get("workload_id") or ""),
    ]
    if body_bytes:
        try:
            decoded = body_bytes[:_FTS_MAX_TEXT_BYTES].decode("utf-8", errors="ignore")
        except Exception:
            decoded = ""
        if decoded:
            try:
                from .chat_secret_guard import detect_unvaulted_secret
                if detect_unvaulted_secret(decoded):
                    decoded = ""
            except Exception:
                pass
            if decoded:
                parts.append(decoded)
    return "\n".join(p for p in parts if p)[:_FTS_MAX_TEXT_BYTES]


class ExecutionArchiveIndex:
    """No background scans, persisted body text, model calls, or canonical mutations.

    Search checks selected canonical ownership again. Recall uses fresh grants
    and verifies every selected event, graph, preparation and blob on every page.
    Directory rotation discovers both new streams and appends to older streams.
    """

    def __init__(self, events: HarnessEventStore, artifacts: ImmutableHarnessArtifactStore,
                 database_path: str | Path, *, on_recovery=None) -> None:
        import threading
        self.on_recovery = on_recovery
        self.events = events
        self.artifacts = artifacts
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.fts_database_path = self.database_path.with_suffix(".fts.sqlite3")
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        # Lazily probed on first FTS operation so __init__ makes only one sqlite3.connect call.
        self._fts_available = True
        self._refresh_lock = threading.Lock()
        self._open().close()

        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @contextmanager
    def _connect_fts(self, *, create: bool = True) -> Iterator[sqlite3.Connection | None]:
        if not self._fts_available:
            yield None
            return
        if not create and not self.fts_database_path.exists():
            yield None
            return
        db = sqlite3.connect(self.fts_database_path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=5000")
            if create:
                try:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute(_FTS_SCHEMA)
                except sqlite3.OperationalError:
                    self._fts_available = False
                    yield None
                    return
                if os.name != "nt" and self.fts_database_path.exists():
                    os.chmod(self.fts_database_path, 0o600)
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _initialize(db):
        schema = """
                CREATE TABLE IF NOT EXISTS execution_archive_meta (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version TEXT NOT NULL, generation INTEGER NOT NULL,
                    directory_cursor TEXT
                );
                CREATE TABLE IF NOT EXISTS execution_archive_streams (
                    stream_id TEXT PRIMARY KEY, sequence INTEGER NOT NULL,
                    head_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_archive_targets (
                    operation_id TEXT PRIMARY KEY, after_stream_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_archive_records (
                    record_id TEXT PRIMARY KEY, capsule_id TEXT NOT NULL,
                    stream_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                    operation_id TEXT NOT NULL, workload_id TEXT NOT NULL,
                    tool_id TEXT, selector TEXT NOT NULL, status TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    UNIQUE(stream_id, sequence)
                );
                CREATE INDEX IF NOT EXISTS execution_archive_owner_page
                    ON execution_archive_records(capsule_id, record_id);
                CREATE INDEX IF NOT EXISTS execution_archive_operation_page
                    ON execution_archive_records(capsule_id, operation_id, record_id);
                CREATE TABLE IF NOT EXISTS execution_archive_deferred (
                    stream_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                    operation_id TEXT NOT NULL, event_hash TEXT NOT NULL,
                    PRIMARY KEY(stream_id, sequence)
                );
                CREATE INDEX IF NOT EXISTS execution_archive_deferred_operation
                    ON execution_archive_deferred(operation_id, stream_id, sequence);
                CREATE TABLE IF NOT EXISTS execution_archive_retry_cursors (
                    scope TEXT PRIMARY KEY, stream_id TEXT NOT NULL, sequence INTEGER NOT NULL
                );
            """ + _TOMBSTONE_SCHEMA
        for statement in schema.split(";"):
            if statement.strip():
                db.execute(statement)
        # The saved sequence and directory cursors certify the records table as a whole.
        for table in ("execution_archive_streams", "execution_archive_targets", "execution_archive_records",
                      "execution_archive_deferred", "execution_archive_retry_cursors"):
            db.execute(f"DELETE FROM {table}")
        db.execute("UPDATE execution_archive_meta SET directory_cursor=NULL, generation=generation+1")
        db.execute("INSERT OR IGNORE INTO execution_archive_meta VALUES(1, '1.0.0', 0, NULL)")

    @staticmethod
    def _has_tables(db):
        return db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN "
                          "('execution_archive_meta','execution_archive_streams','execution_archive_targets',"
                          "'execution_archive_records','execution_archive_deferred','execution_archive_retry_cursors')"
                          ).fetchone()[0] == 6

    def _open_checked(self):
        db = sqlite3.connect(self.database_path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            if not self._has_tables(db):
                if os.name != "nt":
                    os.chmod(self.database_path, 0o600)
                db.execute("BEGIN IMMEDIATE")
                if not self._has_tables(db):
                    self._initialize(db)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='execution_archive_purged_capsules'").fetchone() is None:
                # Wave 19: an index made before the purge tombstones gains their table once.
                db.execute(_TOMBSTONE_SCHEMA)
            if db.execute("SELECT version FROM execution_archive_meta WHERE singleton=1").fetchone()[0] != EXECUTION_SOURCE_VERSION:
                raise ExecutionArchiveIntegrityError("Execution archive version is unsupported")
            db.commit()
            return db
        except BaseException:
            db.close()
            raise

    def _open(self):
        return open_history_index(self.database_path, self._open_checked, self.on_recovery)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = self._open()
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def status() -> dict[str, Any]:
        # Do not leak global stream/record counts to a caller with partial grants.
        return {
            "schema_version": EXECUTION_SOURCE_VERSION, "policy": _POLICY,
            "selectors": list(_SELECTORS), "body_indexed": False,
            "body_search": "bounded_literal_case_insensitive",
            "discovery": "bounded_incremental", "coverage_complete": False,
            "excluded": ["model_observations", "context_manifests", "operation_plans",
                         "sources_without_verified_ownership"],
            "refresh_limits": {"streams": 16, "events": 128, "event_bytes": 4194304,
                               "artifacts": 4, "artifact_bytes": 8388608},
        }

    def refresh(self, *, operation_id: str | None = None) -> dict[str, Any]:
        """Advance one aggregate-bounded pass atomically with its saved cursors.

        An unverifiable record is deferred without blocking later records in its
        stream. Deferred records rotate through the remaining shared read budget;
        only a fresh successful verification can publish their metadata.
        """
        result, _, _ = self._refresh_pass(operation_id=operation_id)
        return result

    def _refresh_pass(self, *, operation_id: str | None = None) -> tuple[dict[str, Any], bool, bool]:
        reader = ExecutionSourceReader(self.events, self.artifacts)
        if operation_id is not None:
            self._filters({"operation_id": operation_id})
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if operation_id is None:
                cursor = db.execute("SELECT directory_cursor FROM execution_archive_meta WHERE singleton=1").fetchone()[0]
            else:
                saved_target = db.execute("SELECT after_stream_id FROM execution_archive_targets WHERE operation_id=?", (operation_id,)).fetchone()
                cursor = None if saved_target is None else saved_target[0]
            streams = self.events.enumerate_streams(after_stream_id=cursor, stream_kind="operation",
                                                   operation_id=operation_id, limit=16)
            last_stream = cursor
            changed = False
            for stream in streams:
                last_stream = stream.stream_id
                saved = db.execute("SELECT * FROM execution_archive_streams WHERE stream_id=?", (stream.stream_id,)).fetchone()
                sequence = 0 if saved is None else saved["sequence"]
                try:
                    if saved is not None:
                        if reader.event(stream.stream_id, sequence).event_hash != saved["head_hash"]:
                            raise ExecutionArchiveIntegrityError("Execution archive cursor changed")
                    # A selected operation spends the SAME aggregate budget on its
                    # own records, without cycling through unrelated operations.
                    per_stream = 8 if operation_id is None else 128
                    for number in range(sequence + 1, min(sequence + per_stream, stream.sequence) + 1):
                        event = reader.event(stream.stream_id, number)
                        if event.event_type in EXECUTION_EVENT_TYPES:
                            try:
                                resolved = reader.resolve(stream.stream_id, number)
                                record = resolved.metadata
                            except ExecutionArchiveIntegrityError:
                                db.execute("INSERT OR IGNORE INTO execution_archive_deferred VALUES(?,?,?,?)",
                                           (stream.stream_id, number, event.operation_id, event.event_hash))
                            else:
                                changed = self._save_record(db, record) or changed
                        db.execute("""INSERT INTO execution_archive_streams VALUES(?,?,?)
                            ON CONFLICT(stream_id) DO UPDATE SET sequence=excluded.sequence,
                            head_hash=excluded.head_hash""", (stream.stream_id, number, event.event_hash))
                except ExecutionArchiveBudgetExhausted:
                    break
                except ExecutionArchiveIntegrityError:
                    # No raw identifiers/error bodies in a cross-owner refresh response.
                    continue
            changed = self._retry_deferred(db, reader, operation_id) or changed
            # Reset only after reaching the actual end, not after a budget stop.
            reached_end = len(streams) < 16 and (not streams or last_stream == streams[-1].stream_id)
            if operation_id is None:
                db.execute("UPDATE execution_archive_meta SET directory_cursor=? WHERE singleton=1",
                           (None if reached_end else last_stream,))
            elif reached_end:
                db.execute("DELETE FROM execution_archive_targets WHERE operation_id=?", (operation_id,))
            elif streams:
                # Only real, incomplete canonical directory pages retain a cursor;
                # arbitrary missing IDs cannot grow this derived table.
                db.execute("INSERT INTO execution_archive_targets VALUES(?,?) ON CONFLICT(operation_id) "
                           "DO UPDATE SET after_stream_id=excluded.after_stream_id", (operation_id, last_stream))
            db.execute("UPDATE execution_archive_meta SET generation=generation+? WHERE singleton=1", (int(changed),))
        return {**self.status(), "refresh": "bounded_pass_finished"}, changed, reached_end

    def _backfill_fts_locked(self, *, max_records: int = 64) -> int:
        if not self._fts_available:
            return 0
        if type(max_records) is not int or not 1 <= max_records <= 256:
            raise ValueError("max_records must be between 1 and 256")
        with self._connect_fts(create=True) as fts_db:
            if fts_db is None:
                return 0
            existing_ids = {
                row[0] for row in fts_db.execute("SELECT record_id FROM execution_archive_fts").fetchall()
            }
        with self._connect() as db:
            candidates = db.execute(
                "SELECT record_id, capsule_id, stream_id, sequence, tool_id, selector, status, workload_id "
                "FROM execution_archive_records ORDER BY record_id"
            ).fetchall()
        missing = [row for row in candidates if row["record_id"] not in existing_ids][:max_records]
        if not missing:
            return 0
        # Resolve artifacts (up to 8 MiB disk I/O) and run secret scrubbing outside BEGIN IMMEDIATE.
        reader = ExecutionSourceReader(self.events, self.artifacts)
        prepared_rows: list[tuple[str, str, str]] = []
        for row in missing:
            body_bytes = None
            try:
                resolved = reader.resolve(row["stream_id"], row["sequence"])
                body_bytes = reader.content(resolved)
            except (ExecutionArchiveBudgetExhausted, ExecutionArchiveIntegrityError):
                body_bytes = None
            text = _fts_index_text(dict(row), body_bytes)
            prepared_rows.append((row["record_id"], row["capsule_id"], text))
        with self._connect_fts(create=True) as fts_db:
            if fts_db is None:
                return 0
            fts_db.execute("BEGIN IMMEDIATE")
            for record_id, capsule_id, text in prepared_rows:
                fts_db.execute("DELETE FROM execution_archive_fts WHERE record_id=?", (record_id,))
                fts_db.execute(
                    "INSERT INTO execution_archive_fts(record_id, capsule_id, text) VALUES(?, ?, ?)",
                    (record_id, capsule_id, text),
                )
        return len(prepared_rows)

    def backfill_fts(self, *, max_records: int = 64) -> int:
        """Incrementally index execution_archive_records rows into the sibling FTS5 sidecar DB."""
        if not self._fts_available:
            return 0
        if type(max_records) is not int or not 1 <= max_records <= 256:
            raise ValueError("max_records must be between 1 and 256")
        with self._refresh_lock:
            return self._backfill_fts_locked(max_records=max_records)

    def ensure_fresh(self, *, max_passes: int = 4, operation_id: str | None = None) -> dict[str, Any]:
        """Bounded non-blocking incremental refresh + FTS backfill to eliminate index_behind lag."""
        if type(max_passes) is not int or not 1 <= max_passes <= 8:
            raise ValueError("max_passes must be between 1 and 8")
        if not self._refresh_lock.acquire(blocking=False):
            return {"passes": 0, "caught_up": False, "busy": True, "fts_backfilled": 0}
        try:
            passes = 0
            caught_up = False
            for _ in range(max_passes):
                passes += 1
                _, changed, caught_up = self._refresh_pass(operation_id=operation_id)
                if caught_up and not changed:
                    break
            backfilled = self._backfill_fts_locked(max_records=64)
            return {"passes": passes, "caught_up": caught_up, "busy": False, "fts_backfilled": backfilled}
        finally:
            self._refresh_lock.release()

    def mine_tool_patterns(
        self,
        *,
        authority: HistoricalRecallAuthority,
        window_limit: int = 200,
        min_support: int = 3,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Extract recurring multi-step tool sequences from owner-verified execution archive metadata."""
        from .execution_archive_mining import mine_tool_patterns as _mine
        if type(window_limit) is not int or not 1 <= window_limit <= 500:
            raise ValueError("window_limit must be between 1 and 500")
        if status is not None and status not in {"succeeded", "failed"}:
            raise ValueError("status must be succeeded or failed")
        owners = tuple(sorted(authority.readable_capsule_ids))
        if not owners:
            return {"schema_version": 1, "patterns": [], "records_scanned": 0, "instruction_authority": False}
        owner_slots = ",".join("?" for _ in owners)
        clauses = [f"capsule_id IN ({owner_slots})", "tool_id IS NOT NULL"]
        params: list[Any] = [*owners]
        if status is not None:
            clauses.append("status=?")
            params.append(status)
        else:
            clauses.append("status!=?")
            params.append("prepared")
        params.append(window_limit)
        with self._connect() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT record_id, capsule_id, stream_id, sequence, operation_id, workload_id, tool_id, status "
                    "FROM execution_archive_records WHERE " + " AND ".join(clauses)
                    + " ORDER BY record_id DESC LIMIT ?",
                    params,
                ).fetchall()
            ]
        patterns = _mine(rows, min_support=min_support)
        return {
            "schema_version": 1,
            "patterns": patterns,
            "records_scanned": len(rows),
            "min_support": min_support,
            "instruction_authority": False,
        }

    MAX_PURGE_IDS = 4_096

    def purge_capsules(self, capsule_ids, *, stream_ids=(), operation_ids=()) -> int:
        """Wave 18: drop the metadata records of retired capsules, plus the cursors and deferred rows of streams whose
        canonical history was purged, in one transaction. Nothing else is touched; returns the records removed.

        Wave 19: each capsule gets a tombstone so no later refresh publishes a record of it again. `operation_ids`
        names the operations the purged branch owned outright (their canonical streams were in its file); only those
        lose their deferred rows, refresh targets and retry cursors. Ownership is never inferred from what
        happens to be indexed, so a surviving operation keeps its cursors."""
        if any(isinstance(value, (str, bytes)) for value in (capsule_ids, stream_ids, operation_ids)):
            raise TypeError("capsule_ids, stream_ids and operation_ids must be collections of identifiers")
        capsules = sorted(set(capsule_ids))
        streams = sorted(set(stream_ids))
        operations = sorted(set(operation_ids))
        if max(len(capsules), len(streams), len(operations)) > self.MAX_PURGE_IDS:
            raise ValueError("too many identifiers to purge at once")
        for value in (*capsules, *streams, *operations):
            if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 256:
                raise ValueError("purge identifiers must be bounded strings")
        if not capsules and not streams and not operations:
            return 0
        removed_record_ids: list[str] = []
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            removed = 0
            for capsule_id in capsules:
                db.execute("INSERT OR IGNORE INTO execution_archive_purged_capsules VALUES(?)", (capsule_id,))
                removed_record_ids.extend(
                    r[0] for r in db.execute(
                        "SELECT record_id FROM execution_archive_records WHERE capsule_id=?", (capsule_id,)
                    ).fetchall()
                )
                removed += db.execute("DELETE FROM execution_archive_records WHERE capsule_id=?",
                                      (capsule_id,)).rowcount
            for stream_id in streams:
                removed_record_ids.extend(
                    r[0] for r in db.execute(
                        "SELECT record_id FROM execution_archive_records WHERE stream_id=?", (stream_id,)
                    ).fetchall()
                )
                removed += db.execute("DELETE FROM execution_archive_records WHERE stream_id=?",
                                      (stream_id,)).rowcount
                db.execute("DELETE FROM execution_archive_streams WHERE stream_id=?", (stream_id,))
                db.execute("DELETE FROM execution_archive_deferred WHERE stream_id=?", (stream_id,))
                db.execute("DELETE FROM execution_archive_retry_cursors WHERE stream_id=?", (stream_id,))
            for operation_id in operations:
                # Its records went with its stream above (an owned operation's stream is in the purged file).
                db.execute("DELETE FROM execution_archive_deferred WHERE operation_id=?", (operation_id,))
                db.execute("DELETE FROM execution_archive_targets WHERE operation_id=?", (operation_id,))
                db.execute("DELETE FROM execution_archive_retry_cursors WHERE scope=?", (operation_id,))
            db.execute("UPDATE execution_archive_meta SET generation=generation+1 WHERE singleton=1")
        if capsules or removed_record_ids:
            with self._connect_fts(create=False) as fts_db:
                if fts_db is not None:
                    fts_db.execute("BEGIN IMMEDIATE")
                    for capsule_id in capsules:
                        fts_db.execute("DELETE FROM execution_archive_fts WHERE capsule_id=?", (capsule_id,))
                    for rid in removed_record_ids:
                        fts_db.execute("DELETE FROM execution_archive_fts WHERE record_id=?", (rid,))
        return removed

    @staticmethod
    def _save_record(db, record):
        if db.execute("SELECT 1 FROM execution_archive_purged_capsules WHERE capsule_id=?",
                      (record["capsule_id"],)).fetchone() is not None:
            return False  # Wave 19: a purged capsule's records never come back.
        encoded = canonical_bytes(record).decode("utf-8")
        existing = db.execute("SELECT metadata_json FROM execution_archive_records WHERE record_id=?",
                              (record["record_id"],)).fetchone()
        if existing is not None:
            if existing[0] != encoded:
                raise ExecutionArchiveIntegrityError("Execution record identity changed")
            return False
        db.execute("INSERT INTO execution_archive_records VALUES(?,?,?,?,?,?,?,?,?,?)", (
            record["record_id"], record["capsule_id"], record["stream_id"], record["sequence"],
            record["operation_id"], record["workload_id"], record["tool_id"], record["selector"],
            record["status"], encoded))
        return True

    def drain_deferred(self, *, max_records: int = 8, operation_id: str | None = None) -> int:
        """Wave 16: retry at most max_records deferred rows in one bounded pass; the count now published.

        The same rotating page, shared read budget and fresh verification as refresh. A row that still fails
        verification stays deferred for a later pass. Nothing is written when no row is deferred."""
        if type(max_records) is not int or not 1 <= max_records <= 64:
            raise ValueError("max_records must be between 1 and 64")
        if operation_id is not None:
            self._filters({"operation_id": operation_id})
        query, params = "SELECT 1 FROM execution_archive_deferred", ()
        if operation_id is not None:
            query, params = query + " WHERE operation_id=?", (operation_id,)
        with self._connect() as db:
            if db.execute(query + " LIMIT 1", params).fetchone() is None:
                return 0
        reader = ExecutionSourceReader(self.events, self.artifacts)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed, published = self._retry_deferred_page(db, reader, operation_id, max_records)
            db.execute("UPDATE execution_archive_meta SET generation=generation+? WHERE singleton=1", (int(changed),))
        return published

    def _retry_deferred(self, db, reader, operation_id):
        return self._retry_deferred_page(db, reader, operation_id, 4)[0]

    def _retry_deferred_page(self, db, reader, operation_id, limit):
        # A small rotating retry page runs AFTER new records, using the same
        # reader/budget. A permanently unsupported record cannot starve discovery.
        scope = operation_id or ""
        cursor = db.execute("SELECT stream_id,sequence FROM execution_archive_retry_cursors WHERE scope=?",
                            (scope,)).fetchone()
        after = ("", 0) if cursor is None else tuple(cursor)
        query = "SELECT * FROM execution_archive_deferred WHERE (stream_id,sequence)>(?,?)"
        params = [*after]
        if operation_id is not None:
            query += " AND operation_id=?"
            params.append(operation_id)
        rows = db.execute(query + " ORDER BY stream_id,sequence LIMIT ?", (*params, limit)).fetchall()
        changed = False
        completed = 0
        published = 0
        for row in rows:
            try:
                event = reader.event(row["stream_id"], row["sequence"])
                if event.event_hash != row["event_hash"] or event.operation_id != row["operation_id"]:
                    raise ExecutionArchiveIntegrityError("Deferred source identity changed")
                record = reader.resolve(row["stream_id"], row["sequence"]).metadata
                saved = self._save_record(db, record)
                changed = saved or changed
            except ExecutionArchiveBudgetExhausted:
                break
            except ExecutionArchiveIntegrityError:
                pass
            else:
                db.execute("DELETE FROM execution_archive_deferred WHERE stream_id=? AND sequence=?",
                           (row["stream_id"], row["sequence"]))
                if saved:
                    published += 1
            after = (row["stream_id"], row["sequence"])
            completed += 1
        if completed == len(rows) and len(rows) < limit:
            db.execute("DELETE FROM execution_archive_retry_cursors WHERE scope=?", (scope,))
        elif completed:
            db.execute("INSERT INTO execution_archive_retry_cursors VALUES(?,?,?) ON CONFLICT(scope) "
                       "DO UPDATE SET stream_id=excluded.stream_id,sequence=excluded.sequence", (scope, *after))
        return changed, published

    @staticmethod
    def _filters(filters: dict[str, Any] | None) -> dict[str, str]:
        value = {} if filters is None else filters
        if not isinstance(value, dict) or not set(value).issubset(_FILTERS):
            raise ValueError("Execution search filters are unsupported")
        for key, item in value.items():
            if not isinstance(item, str) or not 1 <= len(item.encode("utf-8")) <= 192:
                raise ValueError("Execution filter must be bounded nonempty text")
            if key == "selector" and item not in _SELECTORS:
                raise ValueError("Execution selector is unsupported")
            if key == "status" and item not in {"prepared", "succeeded", "failed", "indeterminate", "recorded"}:
                raise ValueError("Execution status is unsupported")
        return dict(value)

    def search(self, *, authority: HistoricalRecallAuthority, filters: dict[str, Any] | None = None,
               cursor: str | None = None, limit: int = 16, query: str | None = None,
               mode: str = "literal") -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError("Execution search limit must be between 1 and 32")
        if mode not in ("literal", "fts"):
            raise ValueError("Execution search mode must be literal or fts")
        filters = self._filters(filters)
        if query is not None and (not isinstance(query, str) or not query.strip()
                                  or len(query.encode("utf-8")) > 4096):
            raise ValueError("Execution content query must contain 1-4096 UTF-8 bytes")
        if mode == "fts" and query is not None and self._fts_available:
            return self._search_fts(
                authority=authority, filters=filters, cursor=cursor, limit=limit, query=query
            )
        needle = None if query is None else query.casefold()
        owners = tuple(sorted(authority.readable_capsule_ids))
        reader = ExecutionSourceReader(self.events, self.artifacts)
        with self._connect() as db:
            db.execute("BEGIN")
            generation = db.execute("SELECT generation FROM execution_archive_meta WHERE singleton=1").fetchone()[0]
            scope = [_POLICY, generation, authority.caller_id, owners, filters, limit]
            # Preserve metadata-only cursors; content cursors also bind the exact query.
            binding = digest(scope if query is None else [*scope, "content-query-v1", query])
            after = ""
            if cursor is not None:
                try:
                    if not isinstance(cursor, str) or len(cursor) > 1024:
                        raise ValueError()
                    value = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
                    if set(value) != {"binding", "after"} or value["binding"] != binding:
                        raise ValueError()
                    after = value["after"]
                    if not isinstance(after, str) or len(after) != 64 or any(c not in "0123456789abcdef" for c in after):
                        raise ValueError()
                except (ValueError, TypeError):
                    raise ValueError("Execution cursor expired; start a new search") from None
            owner_slots = ",".join("?" for _ in owners) if owners else "NULL"
            clauses = ["record_id > ?", f"capsule_id IN ({owner_slots})"]
            params: list[Any] = [after, *owners]
            for key in sorted(filters):
                clauses.append(f"{key}=?")  # Key comes from the closed field allowlist.
                params.append(filters[key])
            params.append(limit + 1)
            rows = db.execute("SELECT * FROM execution_archive_records WHERE " + " AND ".join(clauses)
                              + " ORDER BY record_id LIMIT ?", params).fetchall()
            hits = []
            scanned = 0
            more = len(rows) > limit
            for row in rows[:limit]:
                try:
                    record = reader.resolve(row["stream_id"], row["sequence"])
                    self._verify_projection(row, record.metadata)
                    if record.metadata["capsule_id"] not in owners:
                        raise PermissionError("Execution record is not readable")
                    matches = True
                    if needle is not None:
                        # Verify ownership before reading a body. Artifact reads share
                        # the existing aggregate budget, including provenance joins.
                        content = reader.content(record)
                        if content is None:
                            raise ExecutionArchiveIntegrityError("Execution content is missing")
                        try:
                            matches = needle in content.decode("utf-8").casefold()
                        except UnicodeDecodeError:
                            raise ExecutionArchiveIntegrityError("Execution content is not valid UTF-8") from None
                except ExecutionArchiveBudgetExhausted:
                    more = True
                    break
                if matches:
                    hits.append(record.metadata)
                after = record.metadata["record_id"]
                scanned += 1
            if more and not scanned:
                raise ExecutionArchiveIntegrityError("Execution record exceeds the bounded verification budget")
            next_cursor = base64.urlsafe_b64encode(canonical_bytes({"binding": binding, "after": after})).decode("ascii") if more else None
        return {"schema_version": EXECUTION_SOURCE_VERSION, "hits": hits, "next_cursor": next_cursor,
                "records_checked": scanned,
                "coverage": self.status()}

    def _search_fts(
        self,
        *,
        authority: HistoricalRecallAuthority,
        filters: dict[str, str],
        limit: int,
        query: str,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """BM25-ranked FTS5 candidate search over sibling FTS DB with canonical ownership verification."""
        fts_expr = _safe_fts_query(query)
        owners = tuple(sorted(authority.readable_capsule_ids))
        # Backfill only on the initial uncursored search and only if no concurrent refresh holds _refresh_lock.
        if cursor is None and owners and self._refresh_lock.acquire(blocking=False):
            try:
                self._backfill_fts_locked(max_records=64)
            finally:
                self._refresh_lock.release()

        with self._connect() as db:
            db.execute("BEGIN")
            generation = db.execute(
                "SELECT generation FROM execution_archive_meta WHERE singleton=1"
            ).fetchone()[0]

        fts_count = 0
        with self._connect_fts(create=False) as fts_db:
            if fts_db is not None:
                fts_count = int(
                    fts_db.execute("SELECT count(*) FROM execution_archive_fts").fetchone()[0]
                )

        scope = [_POLICY, "fts-query-v1", generation, fts_count, authority.caller_id, owners, filters, limit, query]
        binding = digest(scope)
        offset = 0
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or len(cursor) > 1024:
                    raise ValueError()
                decoded = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
                if set(decoded) != {"binding", "offset"} or decoded["binding"] != binding:
                    raise ValueError()
                offset = decoded["offset"]
                if type(offset) is not int or not 0 <= offset <= 1_000_000:
                    raise ValueError()
            except (ValueError, TypeError):
                raise ValueError("Execution cursor expired; start a new search") from None

        if not owners:
            return {
                "schema_version": EXECUTION_SOURCE_VERSION,
                "hits": [],
                "next_cursor": None,
                "records_checked": 0,
                "search_mode": "fts5_bm25_verified",
                "coverage": self.status(),
            }

        window = max(limit * 4, 64)
        ranked_ids: list[str] = []
        has_more_in_fts = False
        with self._connect_fts(create=False) as fts_db:
            if fts_db is not None:
                owner_slots = ",".join("?" for _ in owners)
                ranked_rows = fts_db.execute(
                    f"SELECT record_id FROM execution_archive_fts "
                    f"WHERE text MATCH ? AND capsule_id IN ({owner_slots}) "
                    f"ORDER BY bm25(execution_archive_fts), record_id LIMIT ? OFFSET ?",
                    (fts_expr, *owners, window + 1, offset),
                ).fetchall()
                has_more_in_fts = len(ranked_rows) > window
                ranked_ids = [r[0] for r in ranked_rows[:window]]
        if not ranked_ids:
            return {
                "schema_version": EXECUTION_SOURCE_VERSION,
                "hits": [],
                "next_cursor": None,
                "records_checked": 0,
                "search_mode": "fts5_bm25_verified",
                "coverage": self.status(),
            }
        reader = ExecutionSourceReader(self.events, self.artifacts)
        with self._connect() as db:
            db.execute("BEGIN")
            owner_slots = ",".join("?" for _ in owners)
            id_slots = ",".join("?" for _ in ranked_ids)
            clauses = [f"record_id IN ({id_slots})", f"capsule_id IN ({owner_slots})"]
            params: list[Any] = [*ranked_ids, *owners]
            for key in sorted(filters):
                clauses.append(f"{key}=?")
                params.append(filters[key])
            rows_by_id = {
                row["record_id"]: row
                for row in db.execute(
                    "SELECT * FROM execution_archive_records WHERE " + " AND ".join(clauses),
                    params,
                ).fetchall()
            }
            hits = []
            scanned = 0
            consumed = 0
            budget_stopped = False
            for idx_pos, rid in enumerate(ranked_ids):
                row = rows_by_id.get(rid)
                if row is None:
                    consumed = idx_pos + 1
                    continue
                if len(hits) >= limit:
                    break
                try:
                    record = reader.resolve(row["stream_id"], row["sequence"])
                    self._verify_projection(row, record.metadata)
                    if record.metadata["capsule_id"] not in owners:
                        raise PermissionError("Execution record is not readable")
                except ExecutionArchiveBudgetExhausted:
                    budget_stopped = True
                    break
                hits.append(record.metadata)
                scanned += 1
                consumed = idx_pos + 1
            more = budget_stopped or has_more_in_fts or any(
                rid in rows_by_id for rid in ranked_ids[consumed:]
            )
            if more and not scanned and budget_stopped:
                raise ExecutionArchiveIntegrityError(
                    "Execution record exceeds the bounded verification budget"
                )
            next_cursor = (
                base64.urlsafe_b64encode(
                    canonical_bytes({"binding": binding, "offset": offset + consumed})
                ).decode("ascii")
                if more and consumed > 0
                else None
            )
        return {
            "schema_version": EXECUTION_SOURCE_VERSION,
            "hits": hits,
            "next_cursor": next_cursor,
            "records_checked": scanned,
            "search_mode": "fts5_bm25_verified",
            "coverage": self.status(),
        }

    @staticmethod
    def _verify_projection(row: sqlite3.Row, metadata: dict[str, Any]) -> None:
        if any(row[key] != metadata[key] for key in (
            "record_id", "capsule_id", "stream_id", "sequence", "operation_id",
            "workload_id", "tool_id", "selector", "status",
        )):
            raise ExecutionArchiveIntegrityError("Execution projection differs from canonical evidence")
        indexed = row["metadata_json"]
        if indexed == canonical_bytes(metadata).decode("utf-8"):
            return
        if metadata["selector"] == "result" and metadata["representation"] == "canonical_json":
            # A delivery can be recorded after refresh indexed the terminal's notice.
            pending = dict(metadata, content_sha256=digest(UNARCHIVED_RESULT_NOTICE),
                           size_bytes=len(canonical_bytes(UNARCHIVED_RESULT_NOTICE)))
            del pending["receipt_sha256"]
            pending["receipt_sha256"] = digest(pending)
            if indexed == canonical_bytes(pending).decode("utf-8"):
                return
        raise ExecutionArchiveIntegrityError("Execution projection differs from canonical evidence")

    def recall(self, record_id: str, *, authority: Callable[[], HistoricalRecallAuthority],
               offset: int = 0, limit: int = 4096,
               stream_id: str | None = None, sequence: int | None = None) -> dict[str, Any]:
        if not isinstance(record_id, str) or len(record_id) != 64 or any(c not in "0123456789abcdef" for c in record_id):
            raise ValueError("Execution record ID is invalid")
        if (stream_id is None) != (sequence is None):
            raise ValueError("Execution coordinates require both stream_id and sequence")
        if stream_id is not None:
            if (not isinstance(stream_id, str) or not 1 <= len(stream_id) <= 192
                    or type(sequence) is not int or not 1 <= sequence <= 2**63 - 1):
                raise ValueError("Execution coordinates are invalid")
            current = authority()
            if not current.readable_capsule_ids:
                raise PermissionError("Execution record is not readable")
            reader = ExecutionSourceReader(self.events, self.artifacts)
            try:
                record = reader.resolve(stream_id, sequence)
            except (ExecutionArchiveIntegrityError, ExecutionArchiveBudgetExhausted):
                # A locator is not authority; unavailable and private sources
                # must not reveal different details before ownership is known.
                raise PermissionError("Execution record is not readable") from None
            if (record.metadata["record_id"] != record_id
                    or record.metadata["capsule_id"] not in current.readable_capsule_ids):
                raise PermissionError("Execution record is not readable")
        else:
            with self._connect() as db:
                row = db.execute("SELECT * FROM execution_archive_records WHERE record_id=?", (record_id,)).fetchone()
            # Unknown and inaccessible IDs share one response; IDs are not capabilities.
            current = authority()
            if row is None or row["capsule_id"] not in current.readable_capsule_ids:
                raise PermissionError("Execution record is not readable")
            reader = ExecutionSourceReader(self.events, self.artifacts)
            record = reader.resolve(row["stream_id"], row["sequence"])
            self._verify_projection(row, record.metadata)
        page = reader.recall(record, readable_capsule_ids=authority().readable_capsule_ids,
                             offset=offset, limit=limit)
        # A grant may expire/revoke during disk verification. Check again before disclosure.
        if record.metadata["capsule_id"] not in authority().readable_capsule_ids:
            raise PermissionError("Execution record is not readable")
        return page
