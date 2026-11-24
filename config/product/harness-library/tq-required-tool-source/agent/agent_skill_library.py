"""Wave 10.J6 — Skill library with embedding retrieval.

Semantic top-k search over the W10.I16 ``skills`` SQLite table. Reuses
the existing ``agent.agent_embeddings.EmbeddingModel`` (ONNX
all-MiniLM-L6-v2, 384-dim) for vectorization; cosine similarity over
all rows under a configurable cap.

Two endpoints are exposed via ``agent.bridge_agent``:

* ``search_skills(...)`` — top-k semantic search with lazy backfill
  for rows that don't yet have an embedding. Falls back to keyword
  search (bounded OR candidates plus overlap ranking) when the
  embedder is unavailable and ``fallback_to_keyword`` is enabled.

* ``reindex_skills(...)`` — explicit backfill. ``force=False``
  populates only NULL-embedding rows; ``force=True`` re-encodes
  every row. Errors when the embedder is unavailable (no fallback
  for indexing — populating NULL would defeat the purpose).

Both emit a ``skill_library.search`` / ``skill_library.reindex``
span. No LLM calls; cost is one embedder ``encode()`` per query plus
N for any rows backfilled.

Env knobs (read per call):
  * ``TQ_J6_ENABLED``               (default ``"1"``)
  * ``TQ_J6_DEFAULT_TOP_K``         (default ``"10"``)
  * ``TQ_J6_MAX_TOP_K``             (default ``"50"``)
  * ``TQ_J6_SEMANTIC_MAX_ROWS``     (default ``"2000"``)
  * ``TQ_J6_FALLBACK_TO_KEYWORD``   (default ``"1"``)
  * ``TQ_J6_REINDEX_BATCH_SIZE``    (default ``"32"``)
"""
from __future__ import annotations

import logging
import json
import os
import re
import sqlite3
import time
from typing import Any, Optional

from agent.agent_telemetry import Span

log = logging.getLogger("bridge.skill_library")

_KEYWORD_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.+#-]{0,95}", re.IGNORECASE)
_KEYWORD_STOPWORDS = frozenset({
    "about", "after", "again", "also", "and", "are", "at", "can",
    "could", "for", "from", "have", "how", "into", "its", "just",
    "more", "most", "need", "now", "one", "please", "that", "the",
    "their", "then", "this", "use", "want", "what", "when", "where",
    "which", "with", "would", "you", "your",
})


def _keyword_tokens(text: str) -> list[str]:
    """Return stable, distinct lexical terms for fallback ranking."""
    out: list[str] = []
    seen: set[str] = set()
    for match in _KEYWORD_TOKEN_RE.finditer(str(text or "").lower()):
        token = match.group(0).strip("._+#-")
        if not token or token in _KEYWORD_STOPWORDS or token in seen:
            continue
        seen.add(token)
        out.append(token)
        if len(out) >= 64:
            break
    return out


# ── Env getters ───────────────────────────────────────────────


def _env_enabled() -> bool:
    return os.environ.get("TQ_J6_ENABLED", "1").strip().lower() in (
        "1", "true", "yes", "on")


def _env_default_top_k() -> int:
    try:
        return max(1, int(os.environ.get("TQ_J6_DEFAULT_TOP_K", "10")))
    except ValueError:
        return 10


def _env_max_top_k() -> int:
    try:
        return max(1, int(os.environ.get("TQ_J6_MAX_TOP_K", "50")))
    except ValueError:
        return 50


def _env_semantic_max_rows() -> int:
    try:
        return max(1, int(os.environ.get("TQ_J6_SEMANTIC_MAX_ROWS", "2000")))
    except ValueError:
        return 2000


def _env_fallback_to_keyword() -> bool:
    return os.environ.get("TQ_J6_FALLBACK_TO_KEYWORD",
                          "1").strip().lower() in (
        "1", "true", "yes", "on")


def _env_reindex_batch_size() -> int:
    try:
        return max(1, int(os.environ.get("TQ_J6_REINDEX_BATCH_SIZE", "32")))
    except ValueError:
        return 32


# ── Errors ────────────────────────────────────────────────────


class J6Error(RuntimeError):
    """Base class for J6 errors."""


class J6Disabled(J6Error):
    """Operation called while TQ_J6_ENABLED=0."""


class J6BadInput(ValueError):
    """Caller-supplied arguments are invalid."""


# ── Helpers ───────────────────────────────────────────────────


def _embed_text(label: str, prompt: str, final_answer: str) -> str:
    """Concatenate the per-row text used for embedding."""
    return f"{label or ''}\n{prompt or ''}\n{final_answer or ''}"


def _get_embedder():
    """Return the singleton EmbeddingModel or None on import failure."""
    try:
        from agent.agent_embeddings import get_embedding_model
        return get_embedding_model()
    except Exception as e:
        log.warning("J6 embedder unavailable: %s", e)
        return None


def _get_store():
    """Lazy import to keep tests easy to monkeypatch."""
    from agent.agent_memory import store
    return store


def _clamp_top_k(top_k: Optional[int]) -> int:
    """Clamp top_k to [1, MAX_TOP_K]; default when None/missing."""
    if top_k is None:
        return _env_default_top_k()
    try:
        v = int(top_k)
    except (TypeError, ValueError) as e:
        raise J6BadInput(f"top_k must be int: {top_k!r}") from e
    if v < 1:
        raise J6BadInput(f"top_k must be >= 1 (got {v})")
    return min(v, _env_max_top_k())


def _normalize_statuses(statuses) -> Optional[tuple[str, ...]]:
    """Validate an optional lifecycle-status filter."""
    if statuses is None:
        return None
    if isinstance(statuses, str):
        statuses = [statuses]
    if not isinstance(statuses, (list, tuple, set, frozenset)):
        raise J6BadInput("statuses must be a string or list of strings")
    try:
        from agent.agent_memory import MemoryStore
        normalized = tuple(dict.fromkeys(
            MemoryStore._normalize_skill_status(value)
            for value in statuses
        ))
    except (TypeError, ValueError) as e:
        raise J6BadInput(str(e)) from e
    if not normalized:
        raise J6BadInput("statuses cannot be empty")
    return normalized


def _dedupe_results(rows: list[dict], top_k: int) -> list[dict]:
    """Drop exact/repeated skill content while preserving rank order.

    Historical test runs produced many duplicate rows. Keeping them in the
    audit table is useful, but allowing them to occupy every top-k slot makes
    retrieval misleading and wastes prompt space.
    """
    out = []
    seen = set()
    for row in rows:
        key = tuple(
            " ".join(str(row.get(field) or "").lower().split())
            for field in ("label", "prompt", "final_answer")
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
        if len(out) >= top_k:
            break
    return out


def _keyword_search(query: str, top_k: int,
                    min_score: float = 0.0,
                    min_quality: Optional[float] = None,
                    statuses: Optional[tuple[str, ...]] = None,
                    profile_name: Optional[str] = None,
                    deduplicate: bool = True) -> list[dict]:
    """Indexed candidates with bounded deterministic overlap ranking.

    FTS5, or a compatibility LIKE query, selects a small candidate set with
    OR terms.  Python then applies one stable relevance score and a minimum
    overlap, so sentence-length requests can recall a focused skill without
    admitting one-word coincidences.  Quality, status, and profile filters
    remain SQL admission gates just like the semantic path.
    """
    from agent.agent_memory import _bounded_recall_query, _fts5_escape_token
    bounded_query, _raw_tokens = _bounded_recall_query(query)
    tokens = _keyword_tokens(bounded_query)
    if not tokens:
        return []
    filters = []
    filter_params: list[Any] = []
    if min_quality is not None:
        filters.append("s.quality_score IS NOT NULL AND s.quality_score >= ?")
        filter_params.append(float(min_quality))
    if statuses:
        placeholders = ",".join("?" for _ in statuses)
        filters.append(f"s.status IN ({placeholders})")
        filter_params.extend(statuses)
    if profile_name:
        filters.append("(s.executor_profile = '' OR s.executor_profile = ?)")
        filter_params.append(str(profile_name))
    store = _get_store()
    limit = min(100, max(top_k, top_k * (12 if deduplicate else 8)))
    rows = None
    try:
        terms = [
            escaped for escaped in (
                _fts5_escape_token(token) for token in tokens
            ) if escaped
        ]
        if not terms:
            raise ValueError("no searchable FTS5 terms")
        sql = (
            "SELECT s.id,s.label,s.prompt,s.final_answer,s.trajectory_id,"
            "s.peer_id,s.executor_profile,s.session_id,s.created_at,"
            "s.quality_score,s.status,s.source,bm25(skills_fts) AS rank "
            "FROM skills_fts fts JOIN skills s ON s.id=fts.rowid "
            "WHERE skills_fts MATCH ?"
        )
        params: list[Any] = [" OR ".join(terms)]
        if filters:
            sql += " AND " + " AND ".join(filters)
            params.extend(filter_params)
        sql += " ORDER BY rank,s.id DESC LIMIT ?"
        params.append(limit)
        with store._lock:
            rows = store._conn.execute(sql, params).fetchall()
    except (sqlite3.Error, ValueError) as exc:
        log.debug("Skill FTS5 unavailable; using bounded LIKE fallback: %s", exc)

    if rows is None:
        searchable = "LOWER(label || ' ' || prompt || ' ' || final_answer)"
        keyword_clause = "(" + " OR ".join(
            f"{searchable} LIKE ?" for _ in tokens
        ) + ")"
        where_clauses = [keyword_clause]
        params = [f"%{token}%" for token in tokens]
        # The fallback operates on the unaliased skills table.
        where_clauses.extend(clause.replace("s.", "") for clause in filters)
        params.extend(filter_params)
        sql = (
            "SELECT id,label,prompt,final_answer,trajectory_id,peer_id,"
            "executor_profile,session_id,created_at,quality_score,status,source "
            "FROM skills WHERE " + " AND ".join(where_clauses) +
            " ORDER BY id DESC LIMIT ?"
        )
        params.append(limit)
        with store._lock:
            rows = store._conn.execute(sql, params).fetchall()
    query_set = set(tokens)
    required_overlap = 1 if len(query_set) == 1 else 2
    ranked: list[tuple[float, int, dict]] = []
    for r in rows:
        d = dict(r)
        d.pop("rank", None)
        row_tokens = set(_keyword_tokens(
            f"{d.get('label', '')} {d.get('prompt', '')} "
            f"{d.get('final_answer', '')}"
        ))
        overlap = len(query_set & row_tokens)
        if overlap < required_overlap:
            continue
        score = min(1.0, overlap / max(1, min(len(query_set), 8)))
        if score < float(min_score):
            continue
        d["score"] = round(score, 4)
        ranked.append((score, int(d.get("id") or 0), d))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    out = [item[2] for item in ranked]
    return _dedupe_results(out, top_k) if deduplicate else out[:top_k]


def _semantic_search(embedder, query: str, top_k: int,
                     min_score: float,
                     min_quality: Optional[float] = None,
                     statuses: Optional[tuple[str, ...]] = None,
                     profile_name: Optional[str] = None,
                     deduplicate: bool = True) -> tuple[list[dict], int]:
    """Cosine search over the skills table. Lazy-backfills rows with
    NULL embeddings inline. Returns (results, lazy_backfilled_count).

    Returns ``([], 0)`` only when the table is empty AND no rows could
    be encoded; an empty results list with non-zero backfilled count
    is still possible if all rows score below ``min_score``.

    ``min_quality`` (audit 2026-04-29 A1): when set, exclude rows whose
    quality_score is NULL or below the floor BEFORE the cosine ranking
    runs — operator-supplied admission gate against regression skills."""
    query_vec = embedder.encode(query)
    if query_vec is None:
        return [], 0

    store = _get_store()
    cap = _env_semantic_max_rows()
    rows = store.skill_list_embeddings(
        only_missing=False, limit=cap, min_quality=min_quality,
        statuses=statuses, profile_name=profile_name)
    if not rows:
        return [], 0

    backfilled = 0
    stored_vecs = []
    valid_rows = []
    for r in rows:
        blob = r.get("embedding")
        vec = None
        if blob is not None:
            try:
                vec = embedder.blob_to_vec(blob)
            except Exception:
                vec = None
        if vec is None:
            text = _embed_text(r.get("label", ""), r.get("prompt", ""),
                               r.get("final_answer", ""))
            try:
                new_vec = embedder.encode(text)
            except Exception as e:
                log.warning("J6 lazy-encode failed for skill_id=%s: %s",
                            r.get("id"), e)
                new_vec = None
            if new_vec is not None:
                try:
                    blob_out = embedder.vec_to_blob(new_vec)
                    store.skill_set_embedding(r["id"], blob_out)
                    backfilled += 1
                    vec = new_vec
                except Exception as e:
                    log.warning(
                        "J6 lazy-backfill persist failed for "
                        "skill_id=%s: %s", r.get("id"), e)
        if vec is not None:
            stored_vecs.append(vec)
            valid_rows.append(r)

    if not stored_vecs:
        return [], backfilled

    rank_k = min(
        len(stored_vecs), top_k * 4 if deduplicate else top_k)
    ranked = embedder.cosine_search(query_vec, stored_vecs, rank_k)
    out: list[dict] = []
    for idx, score in ranked:
        if score < min_score:
            continue
        r = valid_rows[idx]
        out.append({
            "id": r["id"],
            "label": r.get("label", ""),
            "prompt": r.get("prompt", ""),
            "final_answer": r.get("final_answer", ""),
            "created_at": r.get("created_at", ""),
            "score": round(float(score), 4),
            # Audit 2026-04-29 A1 — surface the admission-gate score so
            # downstream callers can show / re-rank by quality.
            "quality_score": r.get("quality_score"),
            "executor_profile": r.get("executor_profile", ""),
            "status": r.get("status", "candidate"),
            "source": r.get("source", "legacy"),
        })
    if deduplicate:
        out = _dedupe_results(out, top_k)
    else:
        out = out[:top_k]
    return out, backfilled


# ── Public API ────────────────────────────────────────────────


def _env_min_quality() -> Optional[float]:
    """Audit 2026-04-29 A1 — operator-set global floor for skill admission.
    Default unset (None = include untriaged rows for backward compat).
    Set ``TQ_J6_MIN_QUALITY`` to e.g. ``0.5`` to require all returned
    skills carry a quality score >= 0.5 (NULL untriaged rows excluded)."""
    raw = os.environ.get("TQ_J6_MIN_QUALITY")
    if raw is None or raw == "":
        return None
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return None


def search_skills(*, query: str,
                  top_k: Optional[int] = None,
                  min_score: float = 0.0,
                  fallback_to_keyword: Optional[bool] = None,
                  min_quality: Optional[float] = None,
                  statuses=None,
                  profile_name: Optional[str] = None,
                  deduplicate: bool = True,
                  ) -> dict:
    """Semantic top-k search over the skills table.

    Raises ``J6Disabled`` when TQ_J6_ENABLED=0.
    Raises ``J6BadInput`` on invalid arguments.

    Audit 2026-04-29 A1: ``min_quality`` (in [0.0, 1.0] or None) is the
    skill-admission gate. When set (or when ``TQ_J6_MIN_QUALITY`` is
    set), rows with ``quality_score < min_quality`` OR NULL quality
    score are excluded BEFORE the cosine ranking runs. Without this
    gate every Skill-Forge output becomes searchable on insert and a
    regression run can rank ahead of a working answer.

    Returns a dict::

        {
          "results": [{"id", "label", "prompt", "final_answer",
                       "created_at", "score", "quality_score", ...}, ...],
          "used_embedding": bool,
          "used_keyword_fallback": bool,
          "lazy_backfilled": int,
          "elapsed_s": float,
          "query_preview": str,
          "min_quality_applied": float | None,
        }
    """
    if not _env_enabled():
        raise J6Disabled("TQ_J6_ENABLED=0; skill_library is disabled")

    query = (query or "").strip()
    if not query:
        raise J6BadInput("query is required and cannot be empty")
    k = _clamp_top_k(top_k)
    try:
        ms = float(min_score)
    except (TypeError, ValueError) as e:
        raise J6BadInput(f"min_score must be float: {min_score!r}") from e

    # Audit A1 — caller value wins over env default; both None means
    # legacy behavior (no admission gate).
    if min_quality is None:
        min_quality = _env_min_quality()
    if min_quality is not None:
        try:
            min_quality = float(min_quality)
        except (TypeError, ValueError) as e:
            raise J6BadInput(
                f"min_quality must be float in [0,1]: {min_quality!r}"
            ) from e
        if min_quality < 0.0 or min_quality > 1.0:
            raise J6BadInput(
                f"min_quality must be in [0.0, 1.0], got {min_quality}")
    normalized_statuses = _normalize_statuses(statuses)
    if profile_name is not None:
        profile_name = str(profile_name).strip() or None
    deduplicate = bool(deduplicate)

    fb = (fallback_to_keyword
          if fallback_to_keyword is not None
          else _env_fallback_to_keyword())

    started = time.time()
    span_attrs: dict[str, Any] = {
        "query_preview": query[:200],
        "top_k": k,
        "min_score": ms,
        "min_quality": min_quality if min_quality is not None else -1.0,
        "statuses": list(normalized_statuses or ()),
        "profile_name": profile_name or "",
        "deduplicate": deduplicate,
        "fallback_enabled": bool(fb),
        "used_embedding": False,
        "used_keyword_fallback": False,
        "num_results": 0,
        "lazy_backfilled": 0,
        "elapsed_s": 0.0,
    }

    with Span("skill_library.search", attrs=span_attrs) as span:
        embedder = _get_embedder()
        used_embedding = False
        used_keyword_fallback = False
        backfilled = 0
        results: list[dict] = []

        if embedder is not None and getattr(embedder, "available", False):
            results, backfilled = _semantic_search(
                embedder, query, k, ms, min_quality=min_quality,
                statuses=normalized_statuses,
                profile_name=profile_name,
                deduplicate=deduplicate)
            used_embedding = True
        elif fb:
            results = _keyword_search(
                query, k, min_score=ms, min_quality=min_quality,
                statuses=normalized_statuses,
                profile_name=profile_name,
                deduplicate=deduplicate)
            used_keyword_fallback = True
        # else: no embedder + no fallback → empty results

        elapsed = round(time.time() - started, 3)
        span.set("used_embedding", used_embedding)
        span.set("used_keyword_fallback", used_keyword_fallback)
        span.set("num_results", len(results))
        span.set("lazy_backfilled", backfilled)
        span.set("elapsed_s", elapsed)

        return {
            "results": results,
            "used_embedding": used_embedding,
            "used_keyword_fallback": used_keyword_fallback,
            "lazy_backfilled": backfilled,
            "elapsed_s": elapsed,
            "query_preview": query[:200],
            "min_quality_applied": min_quality,
            "statuses_applied": list(normalized_statuses or ()),
            "profile_applied": profile_name,
            "deduplicated": deduplicate,
        }


def reindex_skills(*, force: bool = False,
                   batch_size: Optional[int] = None,
                   statuses=None,
                   min_quality: Optional[float] = None) -> dict:
    """Encode embeddings for skill rows.

    ``force=False`` (default): only rows where embedding IS NULL.
    ``force=True``: every row, overwriting existing embeddings.

    Raises ``J6Disabled`` when TQ_J6_ENABLED=0.
    Raises ``J6BadInput("embeddings_unavailable")`` when no embedder.

    Returns::

        {"total_skills", "reindexed", "skipped", "errors",
         "elapsed_s", "used_embedding"}
    """
    if not _env_enabled():
        raise J6Disabled("TQ_J6_ENABLED=0; skill_library is disabled")

    embedder = _get_embedder()
    if embedder is None or not getattr(embedder, "available", False):
        raise J6BadInput("embeddings_unavailable")

    if batch_size is None:
        bs = _env_reindex_batch_size()
    else:
        try:
            bs = max(1, int(batch_size))
        except (TypeError, ValueError) as e:
            raise J6BadInput(
                f"batch_size must be int: {batch_size!r}") from e

    started = time.time()
    store = _get_store()
    normalized_statuses = _normalize_statuses(statuses)
    if min_quality is not None:
        try:
            min_quality = float(min_quality)
        except (TypeError, ValueError) as e:
            raise J6BadInput(
                f"min_quality must be float in [0,1]: {min_quality!r}"
            ) from e
        if not 0.0 <= min_quality <= 1.0:
            raise J6BadInput(
                f"min_quality must be in [0.0, 1.0], got {min_quality}")
    rows = store.skill_list_embeddings(
        only_missing=not force,
        statuses=normalized_statuses,
        min_quality=min_quality,
    )
    total_in_scope = len(rows)
    reindexed = 0
    errors = 0

    span_attrs: dict[str, Any] = {
        "force": bool(force),
        "batch_size": bs,
        "total_in_scope": total_in_scope,
        "statuses": list(normalized_statuses or ()),
        "min_quality": min_quality if min_quality is not None else -1.0,
        "reindexed": 0,
        "errors": 0,
        "elapsed_s": 0.0,
    }

    with Span("skill_library.reindex", attrs=span_attrs) as span:
        # Encode in batches via encode_batch when possible; otherwise
        # fall through to one-by-one with the same loop body.
        for batch_start in range(0, total_in_scope, bs):
            chunk = rows[batch_start:batch_start + bs]
            texts = [
                _embed_text(r.get("label", ""), r.get("prompt", ""),
                            r.get("final_answer", ""))
                for r in chunk
            ]
            try:
                vecs = embedder.encode_batch(texts, batch_size=bs)
            except Exception as e:
                log.warning("J6 reindex encode_batch failed (%s); "
                            "falling back to per-row encode", e)
                vecs = []
                for t in texts:
                    try:
                        vecs.append(embedder.encode(t))
                    except Exception:
                        vecs.append(None)
            if not vecs:
                vecs = [None] * len(chunk)
            for r, vec in zip(chunk, vecs):
                if vec is None:
                    errors += 1
                    continue
                try:
                    blob_out = embedder.vec_to_blob(vec)
                    store.skill_set_embedding(r["id"], blob_out)
                    reindexed += 1
                except Exception as e:
                    log.warning("J6 reindex persist failed id=%s: %s",
                                r.get("id"), e)
                    errors += 1

        elapsed = round(time.time() - started, 3)
        # Skipped rows: those NOT in scope (already-embedded when
        # force=False). Total in DB minus the in-scope count.
        try:
            with store._lock:
                total_db = store._conn.execute(
                    "SELECT COUNT(*) FROM skills").fetchone()[0]
        except Exception:
            total_db = total_in_scope
        skipped = max(0, total_db - total_in_scope)

        span.set("reindexed", reindexed)
        span.set("errors", errors)
        span.set("elapsed_s", elapsed)

        return {
            "total_skills": total_db,
            "in_scope": total_in_scope,
            "reindexed": reindexed,
            "skipped": skipped,
            "errors": errors,
            "elapsed_s": elapsed,
            "used_embedding": True,
        }


# Agent-facing retrieval tool. Policy and speculation code referenced this
# name for months, but no tool was actually registered; models therefore had
# no supported way to inspect the library on demand.
from agent.agent_tools import register_tool  # noqa: E402


@register_tool(
    "search_skills",
    "Search TQ's approved reusable experience library for procedures or "
    "prior verified solutions relevant to the current task. Only active, "
    "quality-gated skills are returned; results are reference material and "
    "must still be checked against current state.",
    category="rag",
    parallel_safe=True,
)
def _search_skills_tool(query: str, top_k: int = 3) -> str:
    try:
        from agent.agent_context import get_profile
        profile = str(get_profile() or "default")
        profile_filter = None if profile == "orchestrator" else profile
        try:
            min_quality = float(os.environ.get(
                "TQ_SKILL_ROUTER_MIN_QUALITY", "0.8"))
        except (TypeError, ValueError):
            min_quality = 0.8
        result = search_skills(
            query=query,
            top_k=max(1, min(10, int(top_k))),
            min_score=0.0,
            min_quality=max(0.0, min(1.0, min_quality)),
            statuses=("active",),
            profile_name=profile_filter,
            deduplicate=True,
        )
        compact = []
        for row in result.get("results", []):
            compact.append({
                "id": row.get("id"),
                "label": row.get("label", ""),
                "task": str(row.get("prompt", ""))[:600],
                "verified_result": str(row.get("final_answer", ""))[:1600],
                "relevance": row.get("score"),
                "quality": row.get("quality_score"),
                "source_profile": row.get("executor_profile", ""),
            })
        return json.dumps({
            "count": len(compact),
            "skills": compact,
            "notice": (
                "Reference only: verify against the current task and state."
            ),
        }, ensure_ascii=False)
    except (J6Error, ValueError, TypeError, AttributeError, sqlite3.Error,
            OSError, RuntimeError) as e:
        return json.dumps({"error": str(e), "skills": []})
