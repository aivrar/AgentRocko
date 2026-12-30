"""Editable capsule notes with atomic revisions, bounded search and no prompt injection.

Conversation history remains in its existing authority. This store contains user
and agent-authored knowledge, shared notes and episode outcomes as ordinary data.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
from typing import Callable
import uuid
from .retained_data_compatibility import MEMORY_DATABASE_READ_VERSIONS, MEMORY_DOCUMENT_READ_VERSIONS

KINDS = ("note", "knowledge", "shared", "episode", "block")
OUTCOMES = ("unknown", "succeeded", "failed", "mixed")
CATEGORIES = ("fact", "preference", "pattern", "warning", "tip", "tool_insight")
RECALL_MODES = ("off", "pinned", "relevant")
MAX_RECALL_BYTES = 4096
MAX_RECALL_RECORDS = 8
ATTRIBUTE_DEFAULTS = {"category": "fact", "confidence": None, "valid_from_ms": None,
                      "valid_to_ms": None, "invalidated": False, "read_only": False}
MAX_CONTENT_BYTES = 16 * 1024
MAX_RETAINED_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 4096
MAX_REVISIONS = 32768
# Wave 22: fair per-capsule memory quotas prevent one runaway sub-agent from
# exhausting the shared memory store for Master Rocko or sibling agents.
MAX_CAPSULE_RECORDS = 512
MAX_CAPSULE_BYTES = 4 * 1024 * 1024
MAX_CAPSULE_REVISIONS = 4096
DEFAULT_UNLIMITED_CAPSULE_IDS = frozenset({"rocko"})
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
_REVISION_COLUMNS = ("capsule_id,memory_id,revision,command_id,request_sha256,sha256,"
                     "CASE WHEN length(document)<=24576 THEN document END AS document")


class MemoryConflict(RuntimeError):
    """The expected revision or idempotency key conflicts with retained state."""


class MemoryCapacityError(RuntimeError):
    """The bounded memory store cannot admit another revision."""


class MemoryRevisionSizeError(ValueError):
    """The serialized memory revision exceeds the per-revision byte limit."""


def _text(value, name, maximum, *, empty=False):
    if (not isinstance(value, str) or (not empty and not value.strip())
            or "\x00" in value or len(value.encode("utf-8")) > maximum):
        raise ValueError(f"{name} must be bounded UTF-8 text")
    return value


def _id(value, name):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{name} must be a bounded identifier")
    return value


def _integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} is outside its integer bound")
    return value


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def memory_attributes(value):
    if not isinstance(value, dict) or set(value) - (ATTRIBUTE_DEFAULTS.keys() | {"recall_mode", "source_block"}):
        raise ValueError("Memory attributes contain unsupported fields")
    result = {**ATTRIBUTE_DEFAULTS, **value}
    if "source_block" in result:
        source = result["source_block"]
        if not isinstance(source, dict) or set(source) != {"capsule_id", "memory_id"}:
            raise ValueError("Source block must name exactly one agent and memory ID")
        result["source_block"] = {key: _id(source[key], key) for key in ("capsule_id", "memory_id")}
        result.setdefault("recall_mode", "off")
        if result["recall_mode"] not in ("off", "pinned"):
            raise ValueError("Inherited blocks support Off or Always include")
    if "recall_mode" in result and result["recall_mode"] not in RECALL_MODES:
        raise ValueError("Unsupported memory recall mode")
    if result["category"] not in CATEGORIES:
        raise ValueError("Unsupported memory category")
    confidence = result["confidence"]
    if confidence is not None and (type(confidence) not in (int, float)
            or not math.isfinite(confidence) or not 0 <= confidence <= 1):
        raise ValueError("Confidence must be a number from 0 to 1, or null when unknown")
    for field in ("valid_from_ms", "valid_to_ms"):
        if result[field] is not None:
            _integer(result[field], field, 0, 253402300799999)
    if (result["valid_from_ms"] is not None and result["valid_to_ms"] is not None
            and result["valid_from_ms"] >= result["valid_to_ms"]):
        raise ValueError("Valid until must be later than valid from")
    if any(type(result[field]) is not bool for field in ("invalidated", "read_only")):
        raise ValueError("Memory invalidated/read_only flags must be boolean")
    return result


def episode_metadata(value):
    """Author-supplied evaluation, distinct from knowledge confidence."""
    if not isinstance(value, dict) or set(value) - {"score", "learnings", "session_id"}:
        raise ValueError("Unsupported episode metadata")
    result = {"score": None, "learnings": "", "session_id": "", **value}
    score = result["score"]
    if score is not None and (type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1):
        raise ValueError("Episode score must be from 0 to 1, or null for unknown")
    _text(result["learnings"], "learnings", 4096, empty=True)
    _text(result["session_id"], "session_id", 192, empty=True)
    if result["session_id"]:
        _id(result["session_id"], "session_id")
    return result


def _regular(path, *, directory=False):
    metadata = path.lstat()
    if (stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400
            or not (stat.S_ISDIR(metadata.st_mode) if directory else stat.S_ISREG(metadata.st_mode))):
        raise ValueError("Memory state must use real directories and regular files")


class CapsuleMemoryStore:
    """One SQLite transaction owns content, search index, revision and command receipt.

    Construction performs no I/O. Connections and cursors are request-owned; there
    is no background worker, embedding model or startup scan. Opted-in recall
    runs only when the harness accepts a new chat turn.
    """

    def __init__(
        self,
        database_path: str | Path,
        *,
        per_capsule_dir: str | Path | None = None,
        max_retained_bytes=MAX_RETAINED_BYTES,
        max_capsule_bytes=MAX_CAPSULE_BYTES,
        max_capsule_records=MAX_CAPSULE_RECORDS,
        max_capsule_revisions=MAX_CAPSULE_REVISIONS,
        unlimited_capsule_ids=DEFAULT_UNLIMITED_CAPSULE_IDS,
    ):
        self.database_path = Path(database_path)
        self.per_capsule_dir = Path(per_capsule_dir) if per_capsule_dir is not None else None
        self.max_retained_bytes = _integer(max_retained_bytes, "max_retained_bytes", 1, MAX_RETAINED_BYTES)
        self.max_capsule_bytes = _integer(max_capsule_bytes, "max_capsule_bytes", 1, MAX_RETAINED_BYTES)
        self.max_capsule_records = _integer(max_capsule_records, "max_capsule_records", 1, MAX_RECORDS)
        self.max_capsule_revisions = _integer(max_capsule_revisions, "max_capsule_revisions", 1, MAX_REVISIONS)
        self.unlimited_capsule_ids = frozenset(unlimited_capsule_ids)
        self._transfer_lock = threading.RLock()

    def capsule_db_path(self, capsule_id: str) -> Path:
        """Return the standalone SQLite DB path for one capsule (or shared DB when sharding is off)."""
        capsule_id = _id(capsule_id, "capsule_id")
        if self.per_capsule_dir is None:
            return self.database_path
        digest = hashlib.sha256(capsule_id.encode("utf-8")).hexdigest()[:32]
        return self.per_capsule_dir / f"{digest}.sqlite3"

    def list_capsule_dbs(self) -> list[dict[str, object]]:
        """List all standalone per-capsule memory DB files and their byte sizes."""
        if self.per_capsule_dir is None or not self.per_capsule_dir.exists():
            return []
        result = []
        for candidate in sorted(self.per_capsule_dir.glob("*.sqlite3")):
            if candidate.is_file() and not candidate.is_symlink():
                result.append({"path": str(candidate), "name": candidate.name, "size_bytes": candidate.stat().st_size})
        return result

    def _capsule_has_db(self, capsule_id: str) -> bool:
        if self.per_capsule_dir is not None:
            if self.capsule_db_path(capsule_id).exists():
                return True
        return self.database_path.exists()

    def _migrate_legacy_capsule_if_needed(self, capsule_id: str, target_path: Path, *, check: Callable[[], None] | None) -> None:
        """One-time lossless copy of pre-sharding legacy memory.sqlite3 rows into capsule's own standalone DB."""
        if target_path.exists() or not self.database_path.exists():
            return
        with self._connect_path(self.database_path, check=check) as legacy:
            has_any = legacy.execute("SELECT 1 FROM records WHERE capsule_id=? LIMIT 1", (capsule_id,)).fetchone()
            has_pol = legacy.execute("SELECT 1 FROM cleanup_policies WHERE capsule_id=? LIMIT 1", (capsule_id,)).fetchone()
            if has_any is None and has_pol is None:
                return
            records = legacy.execute(
                "SELECT capsule_id,memory_id,revision,kind,title,content,tags,archived,attributes FROM records WHERE capsule_id=?",
                (capsule_id,),
            ).fetchall()
            revisions = legacy.execute(
                "SELECT capsule_id,memory_id,revision,command_id,request_sha256,document,sha256 FROM revisions WHERE capsule_id=?",
                (capsule_id,),
            ).fetchall()
            pol_revs = legacy.execute(
                "SELECT capsule_id,revision,command_id,request_sha256,document,sha256 FROM cleanup_policy_revisions WHERE capsule_id=?",
                (capsule_id,),
            ).fetchall()
            pols = legacy.execute(
                "SELECT capsule_id,revision,next_due_ms,last_run,last_run_sha256 FROM cleanup_policies WHERE capsule_id=?",
                (capsule_id,),
            ).fetchall()
            runs = legacy.execute(
                "SELECT capsule_id,policy_revision,due_ms,document,sha256 FROM cleanup_runs WHERE capsule_id=?",
                (capsule_id,),
            ).fetchall()
        with self._connect_path(target_path, check=check) as dest:
            dest.execute("BEGIN IMMEDIATE")
            try:
                existing_rows = (
                    dest.execute("SELECT COUNT(*) FROM revisions").fetchone()[0]
                    + dest.execute("SELECT COUNT(*) FROM cleanup_policy_revisions").fetchone()[0]
                    + dest.execute("SELECT COUNT(*) FROM cleanup_runs").fetchone()[0]
                )
                if existing_rows > 0:
                    dest.commit()
                    return
                total_bytes = 0
                rev_docs: dict[tuple[str, str, int], bytes] = {}
                for row in revisions:
                    dest.execute("INSERT OR IGNORE INTO revisions VALUES(?,?,?,?,?,?,?)", tuple(row))
                    total_bytes += len(row["document"])
                    rev_docs[(row["capsule_id"], row["memory_id"], int(row["revision"]))] = bytes(row["document"])
                for row in records:
                    dest.execute(
                        "INSERT OR IGNORE INTO records(capsule_id,memory_id,revision,kind,title,content,tags,archived,attributes) VALUES(?,?,?,?,?,?,?,?,?)",
                        tuple(row),
                    )
                    rid = dest.execute("SELECT rowid FROM records WHERE capsule_id=? AND memory_id=?", (row["capsule_id"], row["memory_id"])).fetchone()[0]
                    indexed_content = row["content"]
                    if row["kind"] == "episode":
                        raw_doc = rev_docs.get((row["capsule_id"], row["memory_id"], int(row["revision"])))
                        if raw_doc:
                            try:
                                parsed_doc = json.loads(raw_doc)
                            except (ValueError, UnicodeDecodeError):
                                parsed_doc = None
                            if isinstance(parsed_doc, dict) and isinstance(parsed_doc.get("episode"), dict):
                                learnings = parsed_doc["episode"].get("learnings")
                                if isinstance(learnings, str) and learnings:
                                    indexed_content = indexed_content + "\n" + learnings
                    dest.execute("INSERT INTO memory_search(rowid,title,content,tags) VALUES(?,?,?,?)", (rid, row["title"], indexed_content, row["tags"]))
                for row in pol_revs:
                    dest.execute("INSERT OR IGNORE INTO cleanup_policy_revisions VALUES(?,?,?,?,?,?)", tuple(row))
                    total_bytes += len(row["document"])
                for row in pols:
                    dest.execute("INSERT OR IGNORE INTO cleanup_policies VALUES(?,?,?,?,?)", tuple(row))
                for row in runs:
                    dest.execute("INSERT OR IGNORE INTO cleanup_runs(capsule_id,policy_revision,due_ms,document,sha256) VALUES(?,?,?,?,?)", tuple(row))
                    total_bytes += len(row["document"])
                rec_cnt = dest.execute("SELECT COUNT(*) FROM records").fetchone()[0]
                rev_cnt = (
                    dest.execute("SELECT COUNT(*) FROM revisions").fetchone()[0]
                    + dest.execute("SELECT COUNT(*) FROM cleanup_policy_revisions").fetchone()[0]
                    + dest.execute("SELECT COUNT(*) FROM cleanup_runs").fetchone()[0]
                )
                dest.execute("UPDATE capacity SET bytes=?,records=?,revisions=? WHERE singleton=1", (total_bytes, rec_cnt, rev_cnt))
                dest.commit()
            except BaseException:
                dest.rollback()
                raise

    def _resolve_db_path(self, capsule_id: str | None, *, create: bool, check: Callable[[], None] | None) -> Path | None:
        if self.per_capsule_dir is None or capsule_id is None:
            if not create and not self.database_path.exists():
                return None
            return self.database_path
        cap_path = self.capsule_db_path(capsule_id)
        if cap_path.exists():
            return cap_path
        if not create:
            return self.database_path if self.database_path.exists() else None
        self._migrate_legacy_capsule_if_needed(capsule_id, cap_path, check=check)
        return cap_path

    @staticmethod
    def _exec_checked(connection: sqlite3.Connection, sql: str, check: Callable[[], None] | None):
        """Execute a SQLite statement with short lock-wait slices so check() interrupts promptly on busy/locked."""
        if check is None:
            return connection.execute(sql)
        deadline = time.monotonic() + 15.0
        while True:
            check()
            try:
                return connection.execute(sql)
            except sqlite3.OperationalError as error:
                message = str(error).lower()
                if ("locked" not in message and "busy" not in message) or time.monotonic() >= deadline:
                    raise

    @contextmanager
    def _connect(self, *, check: Callable[[], None] | None = None, capsule_id: str | None = None, create: bool = True):
        path = self._resolve_db_path(capsule_id, create=create, check=check)
        if path is None:
            yield None
            return
        with self._connect_path(path, check=check) as connection:
            yield connection

    @contextmanager
    def _connect_path(self, path: Path, *, check: Callable[[], None] | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        _regular(path.parent, directory=True)
        for candidate in (path, Path(str(path) + "-journal")):
            if candidate.exists() or candidate.is_symlink():
                _regular(candidate)
        connection = sqlite3.connect(path, timeout=0.1 if check is not None else 15.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout=100" if check is not None else "PRAGMA busy_timeout=15000")
            self._exec_checked(connection, "PRAGMA synchronous=FULL", check)
            if str(self._exec_checked(connection, "PRAGMA journal_mode", check).fetchone()[0]).lower() != "persist":
                self._exec_checked(connection, "PRAGMA journal_mode=PERSIST", check)
            self._exec_checked(connection, "PRAGMA journal_size_limit=1048576", check)
            if self._exec_checked(connection, "PRAGMA page_size", check).fetchone()[0] != 4096:
                raise ValueError("Unsupported memory database page size")
            self._exec_checked(connection, "PRAGMA max_page_count=16384", check)
            version = self._exec_checked(connection, "PRAGMA user_version", check).fetchone()[0]
            if version != 0 and version not in MEMORY_DATABASE_READ_VERSIONS:
                raise ValueError("Unsupported memory database version")
            if version == 0:
                self._exec_checked(connection, "BEGIN IMMEDIATE", check)
                try:
                    # Recheck after acquiring the writer lock, including concurrent first use.
                    if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
                        if connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                            raise ValueError("Unrecognized memory database")
                        connection.execute("""CREATE TABLE records (
                            capsule_id TEXT NOT NULL, memory_id TEXT NOT NULL,
                            revision INTEGER NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
                            content TEXT NOT NULL, tags TEXT NOT NULL, archived INTEGER NOT NULL,
                            attributes TEXT NOT NULL DEFAULT '{}',
                            UNIQUE(capsule_id,memory_id))""")
                        connection.execute("""CREATE TABLE revisions (
                            capsule_id TEXT NOT NULL, memory_id TEXT NOT NULL, revision INTEGER NOT NULL,
                            command_id TEXT NOT NULL UNIQUE, request_sha256 TEXT NOT NULL,
                            document BLOB NOT NULL CHECK(length(document)<=24576), sha256 TEXT NOT NULL,
                            PRIMARY KEY(capsule_id,memory_id,revision))""")
                        connection.execute("CREATE TABLE capacity (singleton INTEGER PRIMARY KEY CHECK(singleton=1), bytes INTEGER NOT NULL, records INTEGER NOT NULL, revisions INTEGER NOT NULL)")
                        connection.execute("INSERT INTO capacity VALUES(1,0,0,0)")
                        connection.execute("CREATE VIRTUAL TABLE memory_search USING fts5(title,content,tags,tokenize='unicode61')")
                        connection.execute("PRAGMA user_version=2")
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
            if version == 1:
                self._exec_checked(connection, "BEGIN IMMEDIATE", check)
                try:
                    if connection.execute("PRAGMA user_version").fetchone()[0] == 1:
                        connection.execute("ALTER TABLE records ADD COLUMN attributes TEXT NOT NULL DEFAULT '{}'")
                        connection.execute("PRAGMA user_version=2")
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
            from .memory_maintenance import migrate
            migrate(connection, begin_immediate=(
                (lambda conn: self._begin_immediate(conn, check)) if check is not None else None
            ))
            yield connection
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                raise MemoryCapacityError("Memory storage is full; retained notes remain readable") from error
            raise
        finally:
            connection.close()

    @staticmethod
    def _document(row):
        if row is None:
            raise KeyError("Memory record was not found")
        payload = row["document"]
        if not isinstance(payload, bytes) or len(payload) > 24576 or _digest(payload) != row["sha256"]:
            raise RuntimeError("Memory revision failed integrity verification")
        try:
            value = json.loads(payload.decode("utf-8"))
            fields = {"capsule_id", "memory_id", "revision", "schema_version", "kind",
                      "title", "content", "tags", "source", "outcome", "archived", "actor", "updated_at"}
            if isinstance(value, dict) and value.get("schema_version") in (2, 3, 4, 5):
                fields.add("attributes")
            if isinstance(value, dict) and value.get("schema_version") == 5:
                fields.add("episode")
            if (not isinstance(value, dict) or _encoded(value) != payload
                    or set(value) != fields
                    or value["capsule_id"] != row["capsule_id"] or value["memory_id"] != row["memory_id"]
                    or value["revision"] != row["revision"] or type(value["schema_version"]) is not int
                    or value["schema_version"] not in MEMORY_DOCUMENT_READ_VERSIONS or value["kind"] not in KINDS
                    or value["outcome"] not in OUTCOMES or type(value["archived"]) is not bool):
                raise ValueError("Invalid memory identity or schema")
            if value["schema_version"] == 5:
                if value["kind"] != "episode" or episode_metadata(value["episode"]) != value["episode"]:
                    raise ValueError("Episode metadata requires an episode record")
            if value["schema_version"] in (2, 3, 4, 5):
                if memory_attributes(value["attributes"]) != value["attributes"]:
                    raise ValueError("Incomplete memory attributes")
                if value["schema_version"] != 5 and ("recall_mode" in value["attributes"]) != (value["schema_version"] >= 3):
                    raise ValueError("Memory recall metadata requires schema3")
                if ("source_block" in value["attributes"]) != (value["schema_version"] == 4):
                    raise ValueError("Source block metadata requires schema4")
                if "source_block" in value["attributes"] and value["kind"] != "block":
                    raise ValueError("Only blocks can inherit another block")
            elif value["kind"] == "block":
                raise ValueError("Memory blocks require schema2")
            _id(value["capsule_id"], "capsule_id"), _id(value["memory_id"], "memory_id")
            _integer(value["revision"], "revision", 1, MAX_REVISIONS)
            for key, bound in (("title", 256), ("content", MAX_CONTENT_BYTES), ("source", 512), ("actor", 256), ("updated_at", 64)):
                _text(value[key], key, bound, empty=key == "source" or (key == "content" and value["schema_version"] == 4))
            if not isinstance(value["tags"], list) or len(value["tags"]) > 16:
                raise ValueError("Invalid memory tags")
            if value["tags"] != sorted(set(_text(tag, "tag", 64) for tag in value["tags"])):
                raise ValueError("Invalid memory tags")
        except (ValueError, TypeError, KeyError) as error:
            raise RuntimeError("Memory revision failed content verification") from error
        return {**value, "sha256": row["sha256"], "instruction_authority": False}

    @staticmethod
    def _begin_immediate(connection: sqlite3.Connection, check: Callable[[], None]) -> None:
        """Acquire the SQLite writer lock in short slices so cancellation/deadlines interrupt lock waits promptly."""
        deadline = time.monotonic() + 15.0
        connection.execute("PRAGMA busy_timeout=100")
        try:
            while True:
                check()
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    return
                except sqlite3.OperationalError as error:
                    message = str(error).lower()
                    if ("locked" not in message and "busy" not in message) or time.monotonic() >= deadline:
                        raise
        finally:
            connection.execute("PRAGMA busy_timeout=15000")

    def save(self, *, capsule_id, memory_id, expected_revision, kind, title, content,
             tags, source, outcome, archived, command_id, actor, check: Callable[[], None],
             attributes=None, can_unlock=False, check_source=None, episode=None,
             _skip_existing_lesson_session=False):
        capsule_id, memory_id = _id(capsule_id, "capsule_id"), _id(memory_id, "memory_id")
        command_id = _id(command_id, "command_id")
        actor = _text(actor, "actor", 256)
        expected_revision = _integer(expected_revision, "expected_revision", 0, MAX_REVISIONS)
        if kind not in KINDS or outcome not in OUTCOMES or type(archived) is not bool:
            raise ValueError("Invalid memory kind, outcome or archive state")
        if not isinstance(tags, (list, tuple)) or len(tags) > 16:
            raise ValueError("Memory tags must be an array of at most 16 strings")
        tags = sorted(set(_text(tag, "tag", 64) for tag in tags))
        source_provided = source is not None
        validated_source = _text(source, "source", 512, empty=True) if source_provided else ""
        data = {"capsule_id": capsule_id, "memory_id": memory_id, "kind": kind,
                "title": _text(title, "title", 256),
                "content": _text(content, "content", MAX_CONTENT_BYTES, empty=True),
                "tags": tags, "source": validated_source,
                "outcome": outcome, "archived": archived}
        if attributes is not None:
            data["attributes"] = memory_attributes(attributes)
        if episode is not None:
            if kind != "episode":
                raise ValueError("Episode metadata requires kind=episode")
            data["episode"] = episode_metadata(episode)
        if type(can_unlock) is not bool:
            raise ValueError("Invalid memory unlock authority")
        hash_data = {**data, "expected_revision": expected_revision, "actor": actor}
        if not source_provided:
            hash_data["source"] = None
        request_hash = _digest(_encoded(hash_data))
        check()
        with self._connect(check=check, capsule_id=capsule_id, create=True) as connection:
            self._begin_immediate(connection, check)
            try:
                old_command = connection.execute(f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE command_id=?", (command_id,)).fetchone()
                if old_command is not None:
                    if old_command["request_sha256"] != request_hash:
                        raise MemoryConflict("Memory command ID was reused with different content")
                    result = self._document(old_command)
                    check()
                    connection.commit()
                    return {"record": result, "replayed": True}
                if command_id.startswith("memory-cleanup/"):
                    raise ValueError("Reserved memory-cleanup/ command_id prefix is only valid for cleanup batches")
                if _skip_existing_lesson_session and data.get("episode", {}).get("session_id"):
                    session_id = data["episode"]["session_id"]
                    if self._session_lesson_ids(connection, capsule_id, session_id) - {memory_id}:
                        check()
                        connection.rollback()
                        return None
                current = connection.execute("SELECT rowid,revision FROM records WHERE capsule_id=? AND memory_id=?", (capsule_id, memory_id)).fetchone()
                if (current["revision"] if current else 0) != expected_revision:
                    raise MemoryConflict("This note changed; reload it before saving your edits")
                current_document = None
                if current is not None:
                    row = connection.execute(f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE capsule_id=? AND memory_id=? AND revision=?",
                        (capsule_id, memory_id, current["revision"])).fetchone()
                    current_document = self._document(row)
                if not source_provided:
                    data["source"] = (current_document or {}).get("source", "")
                old_attributes = (current_document or {}).get("attributes", ATTRIBUTE_DEFAULTS)
                next_attributes = data.get("attributes", old_attributes)
                if old_attributes["read_only"] and (not can_unlock or next_attributes["read_only"]):
                    raise PermissionError("This memory is locked; an operator must unlock it before editing")
                # Old clients preserve new metadata. No retained revision/hash
                # or earlier command is rewritten during schema migration.
                if attributes is not None or kind == "block" or (current_document or {}).get("schema_version") in (2, 3, 4, 5):
                    data["attributes"] = dict(next_attributes)
                if kind == "episode" and episode is None and "episode" in (current_document or {}):
                    data["episode"] = dict(current_document["episode"])
                if "episode" in data:
                    data.setdefault("attributes", dict(next_attributes))
                source_block = next_attributes.get("source_block")
                if source_block is not None:
                    if kind != "block" or source_block == {"capsule_id": capsule_id, "memory_id": memory_id}:
                        raise ValueError("A block must inherit a different named block")
                    if source_block != old_attributes.get("source_block"):
                        if check_source is None:
                            raise PermissionError("Source block needs explicit read authority")
                        check_source(source_block["capsule_id"])
                        source = self._current_record_for_capsule(
                            source_block["capsule_id"], source_block["memory_id"], fallback_connection=connection
                        )
                        if source["kind"] != "block" or "source_block" in source.get("attributes", {}):
                            raise ValueError("Choose a direct block; inherited-block chains are not supported")
                elif not content.strip():
                    raise ValueError("Content is required unless this block inherits a source")
                version = 5 if "episode" in data else 4 if source_block is not None else 3 if "recall_mode" in data.get("attributes", {}) else 2 if "attributes" in data else 1
                document = {**data, "schema_version": version, "revision": expected_revision + 1,
                            "actor": actor, "updated_at": datetime.now(timezone.utc).isoformat()}
                content_hash = self._append_revision(connection, document, command_id, request_hash, is_new=current is None)
                check()
                if source_block is not None and source_block != old_attributes.get("source_block"):
                    check_source(source_block["capsule_id"])
                connection.commit()
                return {"record": {**document, "sha256": content_hash, "instruction_authority": False}, "replayed": False}
            except BaseException:
                connection.rollback()
                raise


    def check_capsule_quota(
        self,
        connection,
        capsule_id: str,
        additional_bytes: int,
        *,
        is_new_record: bool = False,
    ) -> None:
        """Wave 22: enforce fair per-capsule record, byte, and revision quotas across notes and policy history."""
        if capsule_id in self.unlimited_capsule_ids:
            return
        rev_count, rev_bytes = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(document)), 0) FROM revisions WHERE capsule_id=?",
            (capsule_id,),
        ).fetchone()
        pol_count, pol_bytes = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(document)), 0) FROM cleanup_policy_revisions WHERE capsule_id=?",
            (capsule_id,),
        ).fetchone()
        run_count, run_bytes = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(document)), 0) FROM cleanup_runs WHERE capsule_id=?",
            (capsule_id,),
        ).fetchone()
        if is_new_record:
            cap_rec_count = connection.execute(
                "SELECT COUNT(*) FROM records WHERE capsule_id=?",
                (capsule_id,),
            ).fetchone()[0]
            if cap_rec_count >= self.max_capsule_records:
                raise MemoryCapacityError(
                    "This agent's memory record quota is full; archive or prune older notes before saving new ones"
                )
        total_bytes = int(rev_bytes) + int(pol_bytes) + int(run_bytes)
        total_revisions = int(rev_count) + int(pol_count) + int(run_count)
        if (
            total_bytes + additional_bytes > self.max_capsule_bytes
            or total_revisions + 1 > self.max_capsule_revisions
        ):
            raise MemoryCapacityError(
                "This agent's memory byte or revision quota is full; no existing note was changed"
            )

    def _append_revision(self, connection, document, command_id, request_hash, *, is_new):
        """Persist one validated revision inside the caller-owned transaction."""
        capsule_id, memory_id = document["capsule_id"], document["memory_id"]
        kind, title, content, tags = (document[key] for key in ("kind", "title", "content", "tags"))
        archived = document["archived"]
        encoded = _encoded(document)
        if len(encoded) > 24576:
            raise MemoryRevisionSizeError("Memory revision exceeds its byte limit")
        capacity = connection.execute("SELECT * FROM capacity WHERE singleton=1").fetchone()
        from .memory_maintenance import check_capacity
        check_capacity(connection, self, len(encoded))
        if is_new and capacity["records"] >= MAX_RECORDS:
            raise MemoryCapacityError("Memory retention is full; no existing note was changed")
        self.check_capsule_quota(connection, capsule_id, len(encoded), is_new_record=is_new)
        content_hash = _digest(encoded)
        connection.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?,?)", (capsule_id, memory_id,
            document["revision"], command_id, request_hash, encoded, content_hash))
        connection.execute("""INSERT INTO records(capsule_id,memory_id,revision,kind,title,content,tags,archived,attributes)
            VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(capsule_id,memory_id) DO UPDATE SET
            revision=excluded.revision,kind=excluded.kind,title=excluded.title,
            content=excluded.content,tags=excluded.tags,archived=excluded.archived,attributes=excluded.attributes""",
            (capsule_id, memory_id, document["revision"], kind, title, content, " ".join(tags), int(archived),
             _encoded(document.get("attributes", {})).decode("utf-8")))
        rowid = connection.execute("SELECT rowid FROM records WHERE capsule_id=? AND memory_id=?", (capsule_id, memory_id)).fetchone()[0]
        connection.execute("DELETE FROM memory_search WHERE rowid=?", (rowid,))
        indexed_content = content + ("\n" + document["episode"]["learnings"] if "episode" in document else "")
        connection.execute("INSERT INTO memory_search(rowid,title,content,tags) VALUES(?,?,?,?)", (rowid, title, indexed_content, " ".join(tags)))
        connection.execute("UPDATE capacity SET bytes=bytes+?,records=records+?,revisions=revisions+1 WHERE singleton=1", (len(encoded), int(is_new)))
        return content_hash

    def _current_record_for_capsule(self, source_capsule_id: str, source_memory_id: str, *, fallback_connection=None):
        """Read a direct source block across either the same DB or another capsule's standalone DB."""
        if self.per_capsule_dir is None:
            return self._current_record(fallback_connection, capsule_id=source_capsule_id, memory_id=source_memory_id)
        with self._connect(capsule_id=source_capsule_id, create=False) as conn:
            if conn is None:
                raise KeyError("Source block was not found")
            return self._current_record(conn, capsule_id=source_capsule_id, memory_id=source_memory_id)

    def _protected_source_block_ids(self, capsule_id: str) -> set[str]:
        """Collect memory_ids owned by capsule_id still inherited as source_block by any other live DB."""
        protected: set[str] = set()
        paths: list[Path] = []
        if self.database_path.exists():
            paths.append(self.database_path)
        if self.per_capsule_dir is not None and self.per_capsule_dir.exists():
            own = self.capsule_db_path(capsule_id)
            for cand in sorted(self.per_capsule_dir.glob("*.sqlite3")):
                if cand != own and cand.is_file() and not cand.is_symlink():
                    paths.append(cand)
        for db_path in paths:
            with self._connect_path(db_path) as conn:
                for row in conn.execute(
                    "SELECT attributes FROM records WHERE capsule_id<>? AND kind='block'",
                    (capsule_id,),
                ).fetchall():
                    try:
                        attrs = json.loads(row["attributes"] or "{}")
                    except (TypeError, ValueError):
                        continue
                    src = attrs.get("source_block") if isinstance(attrs, dict) else None
                    if (
                        isinstance(src, dict)
                        and src.get("capsule_id") == capsule_id
                        and isinstance(src.get("memory_id"), str)
                    ):
                        protected.add(src["memory_id"])
        return protected

    def purge_capsule(self, capsule_id: str) -> dict[str, int]:
        """Wave 22 + Per-Capsule DB: atomically reclaim all unreferenced memory for one capsule.

        When per-capsule memory DBs are enabled and no other live capsule inherits a
        ``source_block`` from this capsule, its standalone SQLite DB file (and sidecars)
        is completely unlinked from disk.
        """
        capsule_id = _id(capsule_id, "capsule_id")
        protected_external = self._protected_source_block_ids(capsule_id)
        total_result = {
            "purged_records": 0,
            "purged_revisions": 0,
            "preserved_referenced_records": 0,
            "reclaimed_bytes": 0,
            "deleted_capsule_db": False,
        }
        if self.per_capsule_dir is not None:
            cap_path = self.capsule_db_path(capsule_id)
            if cap_path.exists():
                if not protected_external:
                    with self._connect_path(cap_path) as conn:
                        rec_cnt = int(conn.execute("SELECT COUNT(*) FROM records WHERE capsule_id=?", (capsule_id,)).fetchone()[0])
                        rev_cnt = int(conn.execute("SELECT COUNT(*) FROM revisions WHERE capsule_id=?", (capsule_id,)).fetchone()[0])
                        cap_bytes = int(conn.execute("SELECT bytes FROM capacity WHERE singleton=1").fetchone()[0])
                    file_bytes = cap_path.stat().st_size
                    for suffix in ("", "-journal", "-wal", "-shm"):
                        target = Path(str(cap_path) + suffix)
                        try:
                            target.unlink()
                        except FileNotFoundError:
                            pass
                    total_result["purged_records"] += rec_cnt
                    total_result["purged_revisions"] += rev_cnt
                    total_result["reclaimed_bytes"] += max(cap_bytes, file_bytes)
                    total_result["deleted_capsule_db"] = True
                else:
                    sub = self._purge_in_db(cap_path, capsule_id, extra_protected=protected_external)
                    for k in ("purged_records", "purged_revisions", "preserved_referenced_records", "reclaimed_bytes"):
                        total_result[k] += sub[k]
        if self.database_path.exists():
            sub = self._purge_in_db(self.database_path, capsule_id, extra_protected=protected_external)
            for k in ("purged_records", "purged_revisions", "preserved_referenced_records", "reclaimed_bytes"):
                total_result[k] += sub[k]
        return total_result

    def clone_capsule_db(
        self,
        source_capsule_id: str,
        target_capsule_id: str,
        *,
        actor: str = "system:clone",
        include_archived: bool = False,
        check: Callable[[], None] = lambda: None,
        check_source: Callable[[str], None] | None = None,
    ) -> dict[str, int]:
        """Copy all retained memories/auto-lessons from source_capsule_id into target_capsule_id's own DB."""
        source_capsule_id = _id(source_capsule_id, "source_capsule_id")
        target_capsule_id = _id(target_capsule_id, "target_capsule_id")
        if source_capsule_id == target_capsule_id:
            raise ValueError("source_capsule_id and target_capsule_id must differ")
        if not self._capsule_has_db(source_capsule_id):
            return {"cloned_records": 0}
        with self._connect(capsule_id=source_capsule_id, create=False) as conn:
            if conn is None:
                return {"cloned_records": 0}
            where = "WHERE capsule_id=?" if include_archived else "WHERE capsule_id=? AND archived=0"
            rows = conn.execute(f"SELECT memory_id, revision FROM records {where} ORDER BY memory_id", (source_capsule_id,)).fetchall()
            docs = []
            for row in rows:
                rev_row = conn.execute(
                    f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE capsule_id=? AND memory_id=? AND revision=?",
                    (source_capsule_id, row["memory_id"], row["revision"]),
                ).fetchone()
                docs.append(self._document(rev_row))
        cloned = 0
        for doc in docs:
            attrs = dict(doc.get("attributes") or {})
            if attrs.get("source_block") == {"capsule_id": target_capsule_id, "memory_id": doc["memory_id"]}:
                attrs.pop("source_block", None)
            cmd_id = "clone-" + hashlib.sha256(
                f"{source_capsule_id}\0{target_capsule_id}\0{doc['memory_id']}\0{doc['revision']}".encode("utf-8")
            ).hexdigest()[:40]
            self.save(
                capsule_id=target_capsule_id,
                memory_id=doc["memory_id"],
                expected_revision=0,
                kind=doc["kind"],
                title=doc["title"],
                content=doc["content"],
                tags=doc["tags"],
                source=doc.get("source", ""),
                outcome=doc["outcome"],
                archived=doc["archived"],
                command_id=cmd_id,
                actor=actor,
                check=check,
                check_source=check_source,
                attributes=attrs if "attributes" in doc else None,
                episode=doc.get("episode"),
            )
            cloned += 1
        return {"cloned_records": cloned}

    def transfer_capsule_db(self, capsule_id: str, destination_dir: str | Path, *, move: bool = False) -> dict[str, object]:
        """Copy or move one capsule's standalone SQLite DB to destination_dir using SQLite backup API under lock."""
        capsule_id = _id(capsule_id, "capsule_id")
        if self.per_capsule_dir is None:
            raise ValueError("Per-capsule memory DB sharding is not enabled")
        dest_dir = Path(destination_dir)
        if dest_dir.is_symlink():
            raise ValueError("Destination directory cannot be a symlink")
        dest_dir.mkdir(parents=True, exist_ok=True)
        with self._transfer_lock:
            src = self.capsule_db_path(capsule_id)
            if not src.exists():
                self._migrate_legacy_capsule_if_needed(capsule_id, src, check=None)
            if not src.exists():
                return {"transferred": False, "path": None}
            dest = dest_dir / src.name
            if dest.is_symlink():
                raise ValueError("Destination database path cannot be a symlink")
            tmp_dest = dest_dir / f".{src.name}.{uuid.uuid4().hex[:12]}.tmp"
            try:
                with self._connect_path(src, check=None) as src_conn:
                    with closing(sqlite3.connect(str(tmp_dest), timeout=30.0)) as dest_conn:
                        src_conn.backup(dest_conn)
                        check_row = dest_conn.execute("PRAGMA quick_check").fetchone()
                        if not check_row or str(check_row[0]).lower() != "ok":
                            raise RuntimeError("Backed up capsule memory DB failed quick_check")
                with tmp_dest.open("r+b") as fh:
                    os.fsync(fh.fileno())
                os.replace(tmp_dest, dest)
            except BaseException:
                for suffix in ("", "-journal", "-wal", "-shm"):
                    try:
                        Path(str(tmp_dest) + suffix).unlink()
                    except FileNotFoundError:
                        pass
                raise
            if move:
                for suffix in ("", "-journal", "-wal", "-shm"):
                    p = Path(str(src) + suffix)
                    try:
                        p.unlink()
                    except FileNotFoundError:
                        pass
            return {"transferred": True, "path": str(dest), "moved": move, "size_bytes": dest.stat().st_size}

    def _purge_in_db(self, db_path: Path, capsule_id: str, *, extra_protected: set[str] | None = None) -> dict[str, int]:
        if not db_path.exists():
            return {
                "purged_records": 0,
                "purged_revisions": 0,
                "preserved_referenced_records": 0,
                "reclaimed_bytes": 0,
            }
        with self._connect_path(db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                before_bytes = int(
                    connection.execute("SELECT bytes FROM capacity WHERE singleton=1").fetchone()[0]
                )
                protected_ids: set[str] = set(extra_protected or ())
                for row in connection.execute(
                    "SELECT attributes FROM records WHERE capsule_id<>? AND kind='block'",
                    (capsule_id,),
                ).fetchall():
                    try:
                        attrs = json.loads(row["attributes"] or "{}")
                    except (TypeError, ValueError):
                        continue
                    src = attrs.get("source_block") if isinstance(attrs, dict) else None
                    if (
                        isinstance(src, dict)
                        and src.get("capsule_id") == capsule_id
                        and isinstance(src.get("memory_id"), str)
                    ):
                        protected_ids.add(src["memory_id"])

                # Wave 22: preserve sibling records sharing any genuine cleanup-batch command
                # prefix ("memory-cleanup/<64-hex>/<index>") with a protected record so exact
                # cleanup batch replay stays intact, without LIKE wildcards or non-cleanup matches.
                if protected_ids:
                    _hex = frozenset("0123456789abcdef")

                    def _cleanup_batch_prefix(cmd: str) -> str | None:
                        parts = cmd.split("/")
                        if (
                            len(parts) == 3
                            and parts[0] == "memory-cleanup"
                            and len(parts[1]) == 64
                            and all(ch in _hex for ch in parts[1])
                            and parts[2].isdigit()
                        ):
                            return f"memory-cleanup/{parts[1]}/"
                        return None

                    seen_batches: set[tuple[str, str]] = set()
                    while True:
                        added = False
                        for mem_id in tuple(protected_ids):
                            for r in connection.execute(
                                "SELECT command_id, request_sha256, revision FROM revisions "
                                "WHERE capsule_id=? AND memory_id=? AND revision>=2 "
                                "AND command_id >= 'memory-cleanup/' AND command_id < 'memory-cleanup0'",
                                (capsule_id, mem_id),
                            ).fetchall():
                                prefix = _cleanup_batch_prefix(str(r["command_id"]))
                                req_hash = str(r["request_sha256"])
                                if prefix is None or (prefix, req_hash) in seen_batches:
                                    continue
                                seen_batches.add((prefix, req_hash))
                                prefix_end = prefix[:-1] + "0"
                                for sib in connection.execute(
                                    "SELECT memory_id, command_id FROM revisions "
                                    "WHERE capsule_id=? AND revision>=2 AND request_sha256=? "
                                    "AND command_id >= ? AND command_id < ?",
                                    (capsule_id, req_hash, prefix, prefix_end),
                                ).fetchall():
                                    if _cleanup_batch_prefix(str(sib["command_id"])) != prefix:
                                        continue
                                    sib_id = sib["memory_id"]
                                    if sib_id not in protected_ids:
                                        protected_ids.add(sib_id)
                                        added = True
                        if not added:
                            break

                owned_rows = connection.execute(
                    "SELECT rowid, memory_id FROM records WHERE capsule_id=?",
                    (capsule_id,),
                ).fetchall()
                purge_rowids = [
                    int(r["rowid"]) for r in owned_rows if r["memory_id"] not in protected_ids
                ]
                purge_mem_ids = [
                    r["memory_id"] for r in owned_rows if r["memory_id"] not in protected_ids
                ]
                preserved_count = len(owned_rows) - len(purge_mem_ids)

                purged_revisions = 0
                for rowid in purge_rowids:
                    connection.execute("DELETE FROM memory_search WHERE rowid=?", (rowid,))
                for mem_id in purge_mem_ids:
                    connection.execute(
                        "DELETE FROM records WHERE capsule_id=? AND memory_id=?",
                        (capsule_id, mem_id),
                    )
                    cur = connection.execute(
                        "DELETE FROM revisions WHERE capsule_id=? AND memory_id=?",
                        (capsule_id, mem_id),
                    )
                    purged_revisions += max(0, cur.rowcount)

                if not protected_ids:
                    connection.execute("DELETE FROM cleanup_policies WHERE capsule_id=?", (capsule_id,))
                    connection.execute(
                        "DELETE FROM cleanup_policy_revisions WHERE capsule_id=?", (capsule_id,)
                    )
                    connection.execute("DELETE FROM cleanup_runs WHERE capsule_id=?", (capsule_id,))

                rev_bytes, rev_count = connection.execute(
                    "SELECT COALESCE(SUM(length(document)), 0), COUNT(*) FROM revisions"
                ).fetchone()
                pol_bytes, pol_count = connection.execute(
                    "SELECT COALESCE(SUM(length(document)), 0), COUNT(*) FROM cleanup_policy_revisions"
                ).fetchone()
                run_bytes, run_count = connection.execute(
                    "SELECT COALESCE(SUM(length(document)), 0), COUNT(*) FROM cleanup_runs"
                ).fetchone()
                rec_count = connection.execute("SELECT COUNT(*) FROM records").fetchone()[0]
                after_bytes = int(rev_bytes) + int(pol_bytes) + int(run_bytes)
                after_revisions = int(rev_count) + int(pol_count) + int(run_count)
                connection.execute(
                    "UPDATE capacity SET bytes=?, records=?, revisions=? WHERE singleton=1",
                    (after_bytes, int(rec_count), after_revisions),
                )
                connection.commit()
                return {
                    "purged_records": len(purge_mem_ids),
                    "purged_revisions": purged_revisions,
                    "preserved_referenced_records": preserved_count,
                    "reclaimed_bytes": max(0, before_bytes - after_bytes),
                }
            except BaseException:
                connection.rollback()
                raise

    @staticmethod
    def _session_lesson_ids(connection, capsule_id, session_id):
        return {row["memory_id"] for row in connection.execute(
            "SELECT r.memory_id FROM records r JOIN revisions v ON v.capsule_id=r.capsule_id "
            "AND v.memory_id=r.memory_id AND v.revision=r.revision "
            "WHERE r.capsule_id=? AND r.archived=0 AND ("
            "json_extract(CAST(v.document AS TEXT),'$.episode.session_id')=? "
            "OR json_extract(CAST(v.document AS TEXT),'$.source')=?)",
            (capsule_id, session_id, session_id),
        )}

    def get(self, *, capsule_id, memory_id, revision=None, check):
        _id(capsule_id, "capsule_id"), _id(memory_id, "memory_id")
        if revision is not None:
            _integer(revision, "revision", 1, MAX_REVISIONS)
        check()
        with self._connect(capsule_id=capsule_id, create=False) as connection:
            if connection is None:
                raise KeyError("Memory record was not found")
            sql = f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE capsule_id=? AND memory_id=?"
            parameters = [capsule_id, memory_id]
            if revision is not None:
                sql += " AND revision=?"
                parameters.append(revision)
            row = connection.execute(sql + " ORDER BY revision DESC LIMIT 1", parameters).fetchone()
            result = self._document(row)
            check()
            return result

    def archive(self, *, capsule_id, memory_id, expected_revision, command_id, actor, check):
        """Archive exactly the inspected revision through the ordinary save transaction.

        Reading that immutable revision also reconstructs the identical save on an
        uncertain retry, even if someone has since restored or edited the note.
        The save still owns permission, lock, quota and concurrent-edit checks.
        """
        _integer(expected_revision, "expected_revision", 1, MAX_REVISIONS)
        original = self.get(capsule_id=capsule_id, memory_id=memory_id,
                            revision=expected_revision, check=check)
        fields = {key: original[key] for key in
                  ("capsule_id", "memory_id", "kind", "title", "content", "tags", "source", "outcome")}
        return self.save(**fields, expected_revision=expected_revision, archived=True,
                         command_id=command_id, actor=actor, check=check,
                         attributes=original.get("attributes"), episode=original.get("episode"))

    @classmethod
    def _current_record(cls, connection, *, capsule_id, memory_id):
        row = connection.execute("""SELECT revision,kind,archived,
            CASE WHEN length(CAST(title AS BLOB))<=256 THEN title END AS title,
            CASE WHEN length(CAST(content AS BLOB))<=16384 THEN content END AS content,
            CASE WHEN length(CAST(tags AS BLOB))<=1040 THEN tags END AS tags,
            CASE WHEN length(CAST(attributes AS BLOB))<=1024 THEN attributes END AS attributes
            FROM records WHERE capsule_id=? AND memory_id=?""",
                                 (capsule_id, memory_id)).fetchone()
        if row is None:
            raise KeyError("Source block was not found")
        saved = connection.execute(f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE capsule_id=? AND memory_id=? AND revision=?",
                                   (capsule_id, memory_id, row["revision"])).fetchone()
        record = cls._document(saved)
        if (any(record[key] != row[key] for key in ("kind", "title", "content", "archived"))
                or " ".join(record["tags"]) != row["tags"]
                or _encoded(record.get("attributes", {})).decode("utf-8") != row["attributes"]):
            raise RuntimeError("Source block projection differs from its revision")
        return record

    def recall(self, *, capsule_id, prompt, observed_at_ms, check, check_source=None):
        """Capture opted-in valid memory in one bounded read transaction.

        Pinned blocks precede keyword-ranked records. References identify immutable
        revisions; excerpts and omissions are explicit. No model/embedding work.
        """
        _id(capsule_id, "capsule_id")
        _text(prompt, "prompt", 256 * 1024)
        _integer(observed_at_ms, "observed_at_ms", 0, 253402300799999)
        check()
        if not self._capsule_has_db(capsule_id):
            return None
        # The prompt is already bounded. Limit both FTS input and candidate count.
        words = list(dict.fromkeys(re.findall(r"[^\W_]{2,64}", prompt[:2048], flags=re.UNICODE)))[:16]
        base = ("SELECT r.memory_id,r.revision,r.kind,r.archived,"
                "CASE WHEN length(CAST(r.title AS BLOB))<=256 THEN r.title END AS title,"
                "CASE WHEN length(CAST(r.content AS BLOB))<=16384 THEN r.content END AS content,"
                "CASE WHEN length(CAST(r.tags AS BLOB))<=1040 THEN r.tags END AS tags,"
                "CASE WHEN length(CAST(r.attributes AS BLOB))<=1024 THEN r.attributes END AS attributes "
                "FROM records r")
        where = (" WHERE r.capsule_id=? AND r.archived=0"
                 " AND COALESCE(json_extract(r.attributes,'$.invalidated'),0)=0"
                 " AND (json_extract(r.attributes,'$.valid_from_ms') IS NULL OR json_extract(r.attributes,'$.valid_from_ms')<=?)"
                 " AND (json_extract(r.attributes,'$.valid_to_ms') IS NULL OR json_extract(r.attributes,'$.valid_to_ms')>?)"
                 " AND json_extract(r.attributes,'$.recall_mode')=?")
        result = {"schema_version": 1, "capsule_id": capsule_id, "observed_at_ms": observed_at_ms,
                  "instruction_authority": False, "selection": "pinned_then_keyword_relevance",
                  "records": [], "omitted": False, "max_bytes": MAX_RECALL_BYTES}
        with self._connect(capsule_id=capsule_id, create=False) as connection:
            if connection is None:
                return None
            connection.execute("BEGIN")
            source_scopes = set()
            rows = list(connection.execute(base + where + " ORDER BY r.memory_id LIMIT ?",
                (capsule_id, observed_at_ms, observed_at_ms, "pinned", MAX_RECALL_RECORDS + 1)))
            if words and len(rows) <= MAX_RECALL_RECORDS:
                rows.extend(connection.execute(base + " JOIN memory_search ON memory_search.rowid=r.rowid" + where
                    + " AND memory_search MATCH ? ORDER BY bm25(memory_search,4.0,1.0,2.0),r.memory_id LIMIT ?",
                    (capsule_id, observed_at_ms, observed_at_ms, "relevant",
                     " OR ".join('"' + word + '"' for word in words), MAX_RECALL_RECORDS + 1 - len(rows))))
            result["omitted"] = len(rows) > MAX_RECALL_RECORDS
            for row in rows[:MAX_RECALL_RECORDS]:
                saved = connection.execute(f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE capsule_id=? AND memory_id=? AND revision=?",
                    (capsule_id, row["memory_id"], row["revision"])).fetchone()
                record = self._document(saved)
                if (any(record[key] != row[key] for key in ("kind", "title", "content", "archived"))
                        or " ".join(record["tags"]) != row["tags"]
                        or _encoded(record.get("attributes", {})).decode("utf-8") != row["attributes"]):
                    raise RuntimeError("Memory recall projection differs from its revision")
                recalled_content = record["content"]
                if "episode" in record:
                    meta = record["episode"]
                    recalled_content = (f"Outcome: {record['outcome']}; quality score: {meta['score']}; session: {meta['session_id']}\n"
                                        f"Learnings: {meta['learnings']}\nTask: {recalled_content}")
                content = recalled_content.encode("utf-8")
                item = {key: record[key] for key in ("memory_id", "revision", "sha256", "title", "kind", "attributes")}
                source_block = record.get("attributes", {}).get("source_block")
                if source_block is not None and not record["content"].strip():
                    result["schema_version"] = 2
                    reason = None
                    try:
                        if check_source is None:
                            raise PermissionError("Source read is unavailable")
                        check_source(source_block["capsule_id"])
                        source = self._current_record_for_capsule(
                            source_block["capsule_id"], source_block["memory_id"], fallback_connection=connection
                        )
                        attrs = source.get("attributes", {})
                        if source["kind"] != "block" or "source_block" in attrs:
                            reason = "not_a_direct_block"
                        elif (source["archived"] or attrs.get("invalidated", False)
                              or (attrs.get("valid_from_ms") is not None and attrs["valid_from_ms"] > observed_at_ms)
                              or (attrs.get("valid_to_ms") is not None and attrs["valid_to_ms"] <= observed_at_ms)):
                            reason = "inactive"
                        else:
                            content = source["content"].encode("utf-8")
                            item["inherited_from"] = {key: source[key] for key in ("capsule_id", "memory_id", "revision", "sha256")}
                            source_scopes.add(source_block["capsule_id"])
                    except PermissionError:
                        reason = "access_denied"
                    except KeyError:
                        reason = "not_found"
                    if reason:
                        unavailable = result.setdefault("unavailable", [])
                        unavailable.append({"memory_id": record["memory_id"], "reason": reason})
                        if len(_encoded(result)) > MAX_RECALL_BYTES:
                            unavailable.pop()
                            result["omitted"] = True
                            break
                        continue
                item.update(excerpt=content[:1024].decode("utf-8", errors="ignore"), truncated=len(content) > 1024)
                result["records"].append(item)
                if len(_encoded(result)) > MAX_RECALL_BYTES:
                    result["records"].pop()
                    result["omitted"] = True
                    break
            check()
            for source_scope in sorted(source_scopes):
                check_source(source_scope)
            connection.commit()
        return _encoded(result).decode("utf-8") if rows else None

    def search(self, *, capsule_id, query="", kind="", after_id="", limit=20, archived=False, check,
               valid_at_ms=None, min_confidence=None, category="", order="id",
               attention="", attention_at_ms=None, max_confidence=None):
        _id(capsule_id, "capsule_id")
        _text(query, "query", 512, empty=True)
        if kind and kind not in KINDS:
            raise ValueError("Unsupported memory kind")
        if after_id:
            _id(after_id, "after_id")
        _integer(limit, "limit", 1, 50)
        if type(archived) is not bool:
            raise ValueError("archived must be boolean")
        if valid_at_ms is not None:
            _integer(valid_at_ms, "valid_at_ms", 0, 253402300799999)
        if min_confidence is not None:
            memory_attributes({"confidence": min_confidence})
        if attention not in ("", "expired", "invalidated", "low_confidence"):
            raise ValueError("Unsupported memory review filter")
        if attention_at_ms is not None:
            _integer(attention_at_ms, "attention_at_ms", 0, 253402300799999)
        if (attention == "expired") != (attention_at_ms is not None):
            raise ValueError("Expired review needs an exact attention_at_ms; omit it for other filters")
        if max_confidence is not None:
            memory_attributes({"confidence": max_confidence})
        if (attention == "low_confidence") != (max_confidence is not None):
            raise ValueError("Low-confidence review needs max_confidence; omit it for other filters")
        if attention and valid_at_ms is not None:
            raise ValueError("Review filters cannot be combined with valid-at filtering")
        if category and category not in CATEGORIES:
            raise ValueError("Unsupported memory category")
        if order not in ("id", "relevance", "recent") or (order != "id" and after_id):
            raise ValueError("Relevance/recent return one bounded page; use ID order for cursor pagination")
        terms = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
        if query and (not terms or len(terms) > 16 or any(len(term) > 64 for term in terms)):
            raise ValueError("Search needs 1–16 bounded words")
        check()
        with self._connect(capsule_id=capsule_id, create=False) as connection:
            if connection is None:
                return {
                    "schema_version": 1, "capsule_id": capsule_id, "hits": [],
                    "next_after_id": None,
                    **({"truncated": False} if order != "id" else {}),
                    "instruction_authority": False,
                    "search_mode": "keyword_relevance" if order == "relevance" else "matching_words",
                    "capacity": {"bytes": 0, "records": 0, "revisions": 0,
                                 "reserved_bytes": 0, "reserved_revisions": 0,
                                 "max_bytes": self.max_retained_bytes,
                                 "max_records": MAX_RECORDS, "max_revisions": MAX_REVISIONS,
                                 "automatic_deletion": False},
                }
            # Keep the FTS hits, immutable revisions and capacity on one snapshot.
            connection.execute("BEGIN")
            joins = " JOIN memory_search ON memory_search.rowid=r.rowid" if terms else ""
            if order == "recent":
                joins += " JOIN revisions latest ON latest.capsule_id=r.capsule_id AND latest.memory_id=r.memory_id AND latest.revision=r.revision"
            sql = ("SELECT r.memory_id,r.revision,r.kind,r.archived,"
                   "CASE WHEN length(CAST(r.title AS BLOB))<=256 THEN r.title END AS title,"
                   "CASE WHEN length(CAST(r.content AS BLOB))<=16384 THEN r.content END AS content,"
                   "CASE WHEN length(CAST(r.tags AS BLOB))<=1040 THEN r.tags END AS tags,"
                   "CASE WHEN length(CAST(r.attributes AS BLOB))<=1024 THEN r.attributes END AS attributes "
                   "FROM records r" + joins + " WHERE r.capsule_id=? AND r.archived=? AND r.memory_id>?")
            parameters = [capsule_id, int(archived), after_id]
            if terms:
                sql += " AND memory_search MATCH ?"
                parameters.append((" OR " if order == "relevance" else " AND ").join('"' + term + '"' for term in terms))
            if kind:
                sql += " AND r.kind=?"
                parameters.append(kind)
            if category:
                sql += " AND COALESCE(json_extract(r.attributes,'$.category'),'fact')=?"
                parameters.append(category)
            if attention == "expired":
                sql += " AND json_extract(r.attributes,'$.valid_to_ms')<=?"
                parameters.append(attention_at_ms)
            elif attention == "invalidated":
                sql += " AND json_extract(r.attributes,'$.invalidated')=1"
            elif attention == "low_confidence":
                sql += " AND json_extract(r.attributes,'$.confidence')<=?"
                parameters.append(max_confidence)
            if min_confidence is not None:
                sql += " AND json_extract(r.attributes,'$.confidence')>=?"
                parameters.append(min_confidence)
            if valid_at_ms is not None:
                sql += (" AND COALESCE(json_extract(r.attributes,'$.invalidated'),0)=0"
                        " AND (json_extract(r.attributes,'$.valid_from_ms') IS NULL OR json_extract(r.attributes,'$.valid_from_ms')<=?)"
                        " AND (json_extract(r.attributes,'$.valid_to_ms') IS NULL OR json_extract(r.attributes,'$.valid_to_ms')>?)")
                parameters.extend((valid_at_ms, valid_at_ms))
            ordering = "bm25(memory_search,4.0,1.0,2.0),r.memory_id" if order == "relevance" and terms else "r.memory_id"
            if order == "recent":
                # Immutable append order is deterministic even if the wall clock moves backwards.
                ordering = "latest.rowid DESC,r.memory_id"
            rows = connection.execute(sql + " ORDER BY " + ordering + " LIMIT ?", (*parameters, limit + 1)).fetchall()
            hits = []
            for row in rows[:limit]:
                saved = connection.execute(f"SELECT {_REVISION_COLUMNS} FROM revisions WHERE capsule_id=? AND memory_id=? AND revision=?", (capsule_id, row["memory_id"], row["revision"])).fetchone()
                record = self._document(saved)
                if any(record[key] != row[key] for key in ("kind", "title", "content", "archived")) or " ".join(record["tags"]) != row["tags"]:
                    raise RuntimeError("Memory search projection differs from its revision")
                if _encoded(record.get("attributes", {})).decode("utf-8") != row["attributes"]:
                    raise RuntimeError("Memory search attributes differ from their revision")
                hits.append({key: value for key, value in record.items() if key != "content"} | {"excerpt": record["content"][:256]})
                if "episode" in record:
                    hits[-1]["episode"] = {**record["episode"], "learnings": record["episode"]["learnings"][:256]}
                    hits[-1]["episode_truncated"] = len(record["episode"]["learnings"]) > 256
            capacity = dict(connection.execute("SELECT bytes,records,revisions FROM capacity WHERE singleton=1").fetchone())
            from .memory_maintenance import stop_reserve
            capacity.update(stop_reserve(connection))
            check()
            return {"schema_version": 1, "capsule_id": capsule_id, "hits": hits,
                    "next_after_id": rows[limit-1]["memory_id"] if len(rows) > limit and order == "id" else None,
                    **({"truncated": len(rows) > limit} if order != "id" else {}),
                    "instruction_authority": False, "search_mode": "keyword_relevance" if order == "relevance" else "matching_words",
                    "capacity": {**capacity, "max_bytes": self.max_retained_bytes,
                                 "max_records": MAX_RECORDS, "max_revisions": MAX_REVISIONS,
                                 "automatic_deletion": False}}
