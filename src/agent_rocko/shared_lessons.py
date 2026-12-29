"""Navigable, filterable, sortable Shared Lessons Library & user-configurable lesson learning options.

Each capsule keeps its own personal memory/auto-lesson DB (per-capsule isolation).
When an agent learns something broadly useful for peer roles across orchestrators,
it can publish a structured lesson here (governed by the user's permission policy
and per-orq isolation settings) and any permitted role can search, filter, sort,
and rate shared lessons either by role or globally.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat
import time
from typing import Any

from .capsule_memory import CATEGORIES, _encoded, _id, _integer, _text

LESSON_MODES = ("auto", "ask", "off")
READ_MODES = ("all", "role_only", "off")
SCOPES = ("global", "role", "orq")
SORT_ORDERS = ("relevance", "recent", "usefulness", "title")
MAX_SHARED_LESSONS = 4096
MAX_LESSON_BYTES = 16 * 1024
MAX_SUMMARY_BYTES = 1024
MAX_TAGS = 16
_TOPIC_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/ -]{0,95}\Z")

DEFAULT_LESSON_POLICY: dict[str, Any] = {
    "schema_version": 1,
    "personal_auto_lesson_mode": "auto",
    "shared_lesson_publish_mode": "ask",
    "shared_lesson_read_mode": "all",
    "isolated_orq_ids": [],
    "max_shared_lessons_per_day": 25,
    "proactive_agent_trigger": True,
}


def validate_lesson_policy(value: Any) -> dict[str, Any]:
    """Validate and normalize user-configurable personal & shared lesson learning options."""
    if not isinstance(value, dict):
        raise ValueError("Lesson learning policy must be a JSON object")
    allowed = set(DEFAULT_LESSON_POLICY)
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"Unsupported lesson policy fields: {', '.join(sorted(unknown))}")
    merged = {**DEFAULT_LESSON_POLICY, **value}
    if merged["schema_version"] != 1 or type(merged["schema_version"]) is not int:
        raise ValueError("Lesson policy schema_version must be 1")
    if merged["personal_auto_lesson_mode"] not in LESSON_MODES:
        raise ValueError("personal_auto_lesson_mode must be auto, ask, or off")
    if merged["shared_lesson_publish_mode"] not in LESSON_MODES:
        raise ValueError("shared_lesson_publish_mode must be auto, ask, or off")
    if merged["shared_lesson_read_mode"] not in READ_MODES:
        raise ValueError("shared_lesson_read_mode must be all, role_only, or off")
    if type(merged["proactive_agent_trigger"]) is not bool:
        raise ValueError("proactive_agent_trigger must be boolean")
    _integer(merged["max_shared_lessons_per_day"], "max_shared_lessons_per_day", 1, 500)
    raw_iso = merged["isolated_orq_ids"]
    if not isinstance(raw_iso, (list, tuple)) or len(raw_iso) > 128:
        raise ValueError("isolated_orq_ids must be a list of at most 128 capsule IDs")
    merged["isolated_orq_ids"] = sorted({_id(cid, "isolated_orq_id") for cid in raw_iso})
    return merged


def _topic(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("topic must be a string")
    cleaned = value.strip()
    if not cleaned or not _TOPIC_RE.fullmatch(cleaned):
        raise ValueError("topic must be 1-96 bounded printable characters")
    return cleaned


def _tags(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or len(value) > MAX_TAGS:
        raise ValueError(f"tags must be a list of at most {MAX_TAGS} strings")
    return sorted({_text(t.strip(), "tag", 64) for t in value if isinstance(t, str) and t.strip()})


def _regular_or_absent(path: Path, *, directory: bool = False) -> None:
    if not path.exists() and not path.is_symlink():
        return
    meta = path.lstat()
    if (
        stat.S_ISLNK(meta.st_mode)
        or (getattr(meta, "st_file_attributes", 0) & 0x400)
        or not (stat.S_ISDIR(meta.st_mode) if directory else stat.S_ISREG(meta.st_mode))
    ):
        raise ValueError("Shared lessons storage must use real directories and regular files")


def _fts_query(query: str) -> str:
    terms = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    if not terms or len(terms) > 16 or any(len(t) > 64 for t in terms):
        raise ValueError("Search query needs 1-16 bounded words")
    return " OR ".join('"' + t + '"' for t in terms)


class SharedLessonsStore:
    """FTS5-indexed, filterable, sortable shared lessons library with user-configurable policy."""

    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)

    @contextmanager
    def _connect(self, *, create: bool = True):
        path = self.database_path
        if not create and not path.exists():
            yield None
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        _regular_or_absent(path.parent, directory=True)
        for cand in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm"), Path(str(path) + "-journal")):
            _regular_or_absent(cand)
        conn = sqlite3.connect(path, timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            if ver == 0:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
                        conn.execute(
                            """CREATE TABLE shared_lessons (
                                lesson_id TEXT PRIMARY KEY,
                                role_id TEXT NOT NULL,
                                topic TEXT NOT NULL,
                                category TEXT NOT NULL,
                                title TEXT NOT NULL,
                                summary TEXT NOT NULL,
                                lesson TEXT NOT NULL,
                                tags_json TEXT NOT NULL,
                                source_capsule_id TEXT NOT NULL,
                                source_orq_id TEXT NOT NULL,
                                scope TEXT NOT NULL DEFAULT 'global',
                                helpful_count INTEGER NOT NULL DEFAULT 0,
                                recall_count INTEGER NOT NULL DEFAULT 0,
                                archived INTEGER NOT NULL DEFAULT 0,
                                created_at_ms INTEGER NOT NULL,
                                updated_at_ms INTEGER NOT NULL,
                                sha256 TEXT NOT NULL
                            )"""
                        )
                        conn.execute(
                            "CREATE INDEX idx_shared_lessons_role ON shared_lessons(archived, role_id, updated_at_ms DESC)"
                        )
                        conn.execute(
                            "CREATE INDEX idx_shared_lessons_topic ON shared_lessons(archived, topic, updated_at_ms DESC)"
                        )
                        conn.execute(
                            "CREATE INDEX idx_shared_lessons_usefulness ON shared_lessons(archived, helpful_count DESC, recall_count DESC, updated_at_ms DESC)"
                        )
                        conn.execute(
                            """CREATE VIRTUAL TABLE shared_lessons_fts USING fts5(
                                title, topic, summary, lesson, tags, role_id,
                                tokenize='porter unicode61'
                            )"""
                        )
                        conn.execute(
                            """CREATE TABLE lesson_policy (
                                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                                revision INTEGER NOT NULL,
                                policy_json TEXT NOT NULL,
                                updated_at_ms INTEGER NOT NULL,
                                actor TEXT NOT NULL
                            )"""
                        )
                        conn.execute("PRAGMA user_version=1")
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
            yield conn
        finally:
            conn.close()

    def get_policy(self) -> dict[str, Any]:
        with self._connect(create=False) as conn:
            if conn is None:
                return {"revision": 0, "policy": dict(DEFAULT_LESSON_POLICY), "updated_at_ms": None, "actor": None}
            row = conn.execute("SELECT revision, policy_json, updated_at_ms, actor FROM lesson_policy WHERE singleton=1").fetchone()
            if row is None:
                return {"revision": 0, "policy": dict(DEFAULT_LESSON_POLICY), "updated_at_ms": None, "actor": None}
            return {
                "revision": int(row["revision"]),
                "policy": validate_lesson_policy(json.loads(row["policy_json"])),
                "updated_at_ms": int(row["updated_at_ms"]),
                "actor": str(row["actor"]),
            }

    def save_policy(self, policy: dict[str, Any], *, actor: str, expected_revision: int | None = None) -> dict[str, Any]:
        normalized = validate_lesson_policy(policy)
        actor = _text(actor, "actor", 256)
        now_ms = time.time_ns() // 1_000_000
        with self._connect(create=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT revision FROM lesson_policy WHERE singleton=1").fetchone()
                cur_rev = int(row["revision"]) if row is not None else 0
                if expected_revision is not None and expected_revision != cur_rev:
                    raise ValueError(f"Lesson policy revision mismatch (expected {expected_revision}, current {cur_rev})")
                next_rev = cur_rev + 1
                conn.execute(
                    """INSERT INTO lesson_policy(singleton, revision, policy_json, updated_at_ms, actor)
                       VALUES(1, ?, ?, ?, ?)
                       ON CONFLICT(singleton) DO UPDATE SET
                         revision=excluded.revision,
                         policy_json=excluded.policy_json,
                         updated_at_ms=excluded.updated_at_ms,
                         actor=excluded.actor""",
                    (next_rev, _encoded(normalized).decode("utf-8"), now_ms, actor),
                )
                conn.commit()
                return {"revision": next_rev, "policy": normalized, "updated_at_ms": now_ms, "actor": actor}
            except BaseException:
                conn.rollback()
                raise

    def publish(
        self,
        *,
        lesson_id: str | None = None,
        role_id: str,
        topic: str,
        category: str = "pattern",
        title: str,
        summary: str,
        lesson: str,
        tags: list[str] | tuple[str, ...] = (),
        source_capsule_id: str,
        source_orq_id: str = "rocko",
        scope: str = "global",
        archived: bool = False,
        enforce_policy: bool = True,
        caller_is_user: bool = False,
    ) -> dict[str, Any]:
        role_id = _id(role_id, "role_id")
        topic = _topic(topic)
        if category not in CATEGORIES:
            raise ValueError(f"category must be one of {', '.join(CATEGORIES)}")
        title = _text(title, "title", 256)
        summary = _text(summary, "summary", MAX_SUMMARY_BYTES)
        lesson = _text(lesson, "lesson", MAX_LESSON_BYTES)
        clean_tags = _tags(tags)
        source_capsule_id = _id(source_capsule_id, "source_capsule_id")
        source_orq_id = _id(source_orq_id, "source_orq_id")
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
        if type(archived) is not bool:
            raise ValueError("archived must be boolean")

        now_ms = time.time_ns() // 1_000_000
        explicit_lesson_id = _id(lesson_id, "lesson_id") if lesson_id is not None else None

        with self._connect(create=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                pol_row = conn.execute(
                    "SELECT policy_json FROM lesson_policy WHERE singleton=1"
                ).fetchone()
                pol = (
                    validate_lesson_policy(json.loads(pol_row["policy_json"]))
                    if pol_row is not None
                    else dict(DEFAULT_LESSON_POLICY)
                )
                if enforce_policy and not caller_is_user:
                    if pol["shared_lesson_publish_mode"] == "off":
                        raise PermissionError("Shared lesson publishing is disabled by user policy")
                    if pol["shared_lesson_publish_mode"] == "ask":
                        raise PermissionError("Shared lesson publishing requires user approval under current policy")
                    if source_orq_id in pol["isolated_orq_ids"] and scope != "orq":
                        scope = "orq"
                    day_ago = now_ms - 86_400_000
                    recent_cnt = conn.execute(
                        "SELECT COUNT(*) FROM shared_lessons WHERE created_at_ms >= ?",
                        (day_ago,),
                    ).fetchone()[0]
                    if recent_cnt >= pol["max_shared_lessons_per_day"]:
                        raise PermissionError("Daily shared lesson publish limit reached")

                if explicit_lesson_id is None:
                    key_material = (
                        f"{source_orq_id}\0{role_id}\0{topic}\0{title.strip().casefold()}"
                        if scope == "orq"
                        else f"{role_id}\0{topic}\0{title.strip().casefold()}"
                    )
                    digest = hashlib.sha256(key_material.encode("utf-8")).hexdigest()[:20]
                    resolved_lesson_id = f"slesson-{digest}"
                else:
                    resolved_lesson_id = explicit_lesson_id

                payload = {
                    "lesson_id": resolved_lesson_id,
                    "role_id": role_id,
                    "topic": topic,
                    "category": category,
                    "title": title,
                    "summary": summary,
                    "lesson": lesson,
                    "tags": clean_tags,
                    "source_capsule_id": source_capsule_id,
                    "source_orq_id": source_orq_id,
                    "scope": scope,
                    "archived": archived,
                }
                sha = hashlib.sha256(_encoded(payload)).hexdigest()

                existing = conn.execute(
                    "SELECT rowid, created_at_ms, helpful_count, recall_count, source_orq_id, source_capsule_id "
                    "FROM shared_lessons WHERE lesson_id=?",
                    (resolved_lesson_id,),
                ).fetchone()
                if existing is None:
                    total = conn.execute("SELECT COUNT(*) FROM shared_lessons").fetchone()[0]
                    if total >= MAX_SHARED_LESSONS:
                        raise ValueError("Shared lessons library is full; archive or prune older lessons first")
                    created_at_ms = now_ms
                    helpful_count = 0
                    recall_count = 0
                else:
                    if not caller_is_user:
                        if existing["source_orq_id"] != source_orq_id:
                            raise PermissionError(
                                "Cannot overwrite a shared lesson owned by another orchestrator"
                            )
                        if existing["source_capsule_id"] != source_capsule_id:
                            raise PermissionError(
                                "Cannot overwrite a shared lesson owned by another capsule or user"
                            )
                    created_at_ms = int(existing["created_at_ms"])
                    helpful_count = int(existing["helpful_count"])
                    recall_count = int(existing["recall_count"])

                conn.execute(
                    """INSERT INTO shared_lessons(
                           lesson_id, role_id, topic, category, title, summary, lesson, tags_json,
                           source_capsule_id, source_orq_id, scope, helpful_count, recall_count,
                           archived, created_at_ms, updated_at_ms, sha256
                       ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(lesson_id) DO UPDATE SET
                           role_id=excluded.role_id,
                           topic=excluded.topic,
                           category=excluded.category,
                           title=excluded.title,
                           summary=excluded.summary,
                           lesson=excluded.lesson,
                           tags_json=excluded.tags_json,
                           source_capsule_id=excluded.source_capsule_id,
                           source_orq_id=excluded.source_orq_id,
                           scope=excluded.scope,
                           archived=excluded.archived,
                           updated_at_ms=excluded.updated_at_ms,
                           sha256=excluded.sha256""",
                    (
                        resolved_lesson_id, role_id, topic, category, title, summary, lesson,
                        json.dumps(clean_tags, ensure_ascii=False),
                        source_capsule_id, source_orq_id, scope,
                        helpful_count, recall_count, int(archived),
                        created_at_ms, now_ms, sha,
                    ),
                )
                rowid = conn.execute(
                    "SELECT rowid FROM shared_lessons WHERE lesson_id=?", (resolved_lesson_id,)
                ).fetchone()[0]
                conn.execute("DELETE FROM shared_lessons_fts WHERE rowid=?", (rowid,))
                conn.execute(
                    "INSERT INTO shared_lessons_fts(rowid, title, topic, summary, lesson, tags, role_id) VALUES(?,?,?,?,?,?,?)",
                    (rowid, title, topic, summary, lesson, " ".join(clean_tags), role_id),
                )
                conn.commit()
                return {
                    **payload,
                    "helpful_count": helpful_count,
                    "recall_count": recall_count,
                    "created_at_ms": created_at_ms,
                    "updated_at_ms": now_ms,
                    "sha256": sha,
                    "instruction_authority": False,
                }
            except BaseException:
                conn.rollback()
                raise

    def search(
        self,
        *,
        query: str = "",
        role_id: str = "",
        topic: str = "",
        category: str = "",
        tag: str = "",
        source_orq_id: str = "",
        scope: str = "",
        min_helpful: int = 0,
        include_archived: bool = False,
        order: str = "usefulness",
        limit: int = 20,
        offset: int = 0,
        caller_role_id: str | None = None,
        caller_orq_id: str | None = None,
        enforce_read_policy: bool = False,
    ) -> dict[str, Any]:
        _text(query, "query", 512, empty=True)
        if role_id and role_id != "all":
            _id(role_id, "role_id")
        if topic:
            topic = _topic(topic)
        if category and category not in CATEGORIES:
            raise ValueError("Unsupported category")
        if tag:
            tag = _text(tag.strip(), "tag", 64)
        if source_orq_id:
            _id(source_orq_id, "source_orq_id")
        if scope and scope not in SCOPES:
            raise ValueError("Unsupported scope")
        _integer(min_helpful, "min_helpful", 0, 1_000_000)
        if order not in SORT_ORDERS:
            raise ValueError(f"order must be one of {', '.join(SORT_ORDERS)}")
        _integer(limit, "limit", 1, 100)
        _integer(offset, "offset", 0, MAX_SHARED_LESSONS)

        if enforce_read_policy:
            pol = self.get_policy()["policy"]
            if pol["shared_lesson_read_mode"] == "off":
                return {"schema_version": 1, "lessons": [], "total": 0, "has_more": False, "instruction_authority": False}
            if pol["shared_lesson_read_mode"] == "role_only":
                if not isinstance(caller_role_id, str) or not caller_role_id.strip():
                    return {"schema_version": 1, "lessons": [], "total": 0, "has_more": False, "instruction_authority": False}
                role_id = caller_role_id.strip()

        with self._connect(create=False) as conn:
            if conn is None:
                return {"schema_version": 1, "lessons": [], "total": 0, "has_more": False, "instruction_authority": False}
            fts_q = _fts_query(query) if query.strip() else None
            joins = " JOIN shared_lessons_fts ON shared_lessons_fts.rowid = l.rowid" if fts_q else ""
            where = ["1=1"]
            params: list[Any] = []
            if not include_archived:
                where.append("l.archived = 0")
            if fts_q:
                where.append("shared_lessons_fts MATCH ?")
                params.append(fts_q)
            if role_id and role_id != "all":
                where.append("l.role_id = ?")
                params.append(role_id)
            if topic:
                where.append("l.topic = ?")
                params.append(topic)
            if category:
                where.append("l.category = ?")
                params.append(category)
            if tag:
                where.append("EXISTS (SELECT 1 FROM json_each(l.tags_json) WHERE value = ?)")
                params.append(tag)
            if source_orq_id:
                where.append("l.source_orq_id = ?")
                params.append(source_orq_id)
            if scope:
                where.append("l.scope = ?")
                params.append(scope)
            if caller_orq_id is not None:
                # Private 'orq'-scoped lessons are visible only inside their owning orq.
                where.append("(l.scope != 'orq' OR l.source_orq_id = ?)")
                params.append(caller_orq_id)
            if min_helpful > 0:
                where.append("l.helpful_count >= ?")
                params.append(min_helpful)

            where_sql = " AND ".join(where)
            total = int(conn.execute(f"SELECT COUNT(*) FROM shared_lessons l{joins} WHERE {where_sql}", params).fetchone()[0])

            if order == "relevance" and fts_q:
                order_sql = "bm25(shared_lessons_fts, 4.0, 3.0, 2.0, 1.0, 2.5, 2.0), l.helpful_count DESC, l.updated_at_ms DESC"
            elif order == "recent":
                order_sql = "l.updated_at_ms DESC, l.lesson_id ASC"
            elif order == "title":
                order_sql = "l.title COLLATE NOCASE ASC, l.lesson_id ASC"
            else:
                order_sql = "l.helpful_count DESC, l.recall_count DESC, l.updated_at_ms DESC, l.lesson_id ASC"

            rows = conn.execute(
                f"SELECT l.* FROM shared_lessons l{joins} WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            lessons = [self._row_to_dict(r) for r in rows]
            return {
                "schema_version": 1,
                "lessons": lessons,
                "total": total,
                "has_more": (offset + len(lessons)) < total,
                "order": order,
                "instruction_authority": False,
            }

    def facets(self, *, include_archived: bool = False) -> dict[str, Any]:
        """Return navigable filter facets (roles, topics, categories, tags) with counts."""
        with self._connect(create=False) as conn:
            if conn is None:
                return {"roles": [], "topics": [], "categories": [], "tags": [], "total": 0}
            arch_clause = "" if include_archived else "WHERE archived = 0"
            total = int(conn.execute(f"SELECT COUNT(*) FROM shared_lessons {arch_clause}").fetchone()[0])
            roles = [{"value": r[0], "count": int(r[1])} for r in conn.execute(
                f"SELECT role_id, COUNT(*) FROM shared_lessons {arch_clause} GROUP BY role_id ORDER BY COUNT(*) DESC, role_id ASC"
            ).fetchall()]
            topics = [{"value": r[0], "count": int(r[1])} for r in conn.execute(
                f"SELECT topic, COUNT(*) FROM shared_lessons {arch_clause} GROUP BY topic ORDER BY COUNT(*) DESC, topic ASC LIMIT 50"
            ).fetchall()]
            categories = [{"value": r[0], "count": int(r[1])} for r in conn.execute(
                f"SELECT category, COUNT(*) FROM shared_lessons {arch_clause} GROUP BY category ORDER BY COUNT(*) DESC, category ASC"
            ).fetchall()]
            tags = [{"value": r[0], "count": int(r[1])} for r in conn.execute(
                f"SELECT je.value, COUNT(*) FROM shared_lessons l, json_each(l.tags_json) je {arch_clause} GROUP BY je.value ORDER BY COUNT(*) DESC, je.value ASC LIMIT 50"
            ).fetchall()]
            return {"roles": roles, "topics": topics, "categories": categories, "tags": tags, "total": total}

    def mark_helpful(self, lesson_id: str, *, delta: int = 1) -> dict[str, Any]:
        lesson_id = _id(lesson_id, "lesson_id")
        if delta not in (1, -1):
            raise ValueError("delta must be 1 or -1")
        with self._connect(create=False) as conn:
            if conn is None:
                raise KeyError(lesson_id)
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    "UPDATE shared_lessons SET helpful_count = MAX(0, helpful_count + ?) WHERE lesson_id = ?",
                    (delta, lesson_id),
                )
                if cur.rowcount == 0:
                    raise KeyError(lesson_id)
                row = conn.execute("SELECT * FROM shared_lessons WHERE lesson_id = ?", (lesson_id,)).fetchone()
                conn.commit()
                return self._row_to_dict(row)
            except BaseException:
                conn.rollback()
                raise

    def record_recall(self, lesson_id: str) -> None:
        lesson_id = _id(lesson_id, "lesson_id")
        with self._connect(create=False) as conn:
            if conn is None:
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("UPDATE shared_lessons SET recall_count = recall_count + 1 WHERE lesson_id = ?", (lesson_id,))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def delete(self, lesson_id: str) -> bool:
        lesson_id = _id(lesson_id, "lesson_id")
        with self._connect(create=False) as conn:
            if conn is None:
                return False
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT rowid FROM shared_lessons WHERE lesson_id=?", (lesson_id,)).fetchone()
                if row is None:
                    conn.commit()
                    return False
                conn.execute("DELETE FROM shared_lessons_fts WHERE rowid=?", (row["rowid"],))
                conn.execute("DELETE FROM shared_lessons WHERE lesson_id=?", (lesson_id,))
                conn.commit()
                return True
            except BaseException:
                conn.rollback()
                raise

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "lesson_id": row["lesson_id"],
            "role_id": row["role_id"],
            "topic": row["topic"],
            "category": row["category"],
            "title": row["title"],
            "summary": row["summary"],
            "lesson": row["lesson"],
            "tags": json.loads(row["tags_json"]),
            "source_capsule_id": row["source_capsule_id"],
            "source_orq_id": row["source_orq_id"],
            "scope": row["scope"],
            "helpful_count": int(row["helpful_count"]),
            "recall_count": int(row["recall_count"]),
            "archived": bool(row["archived"]),
            "created_at_ms": int(row["created_at_ms"]),
            "updated_at_ms": int(row["updated_at_ms"]),
            "sha256": row["sha256"],
            "instruction_authority": False,
        }
