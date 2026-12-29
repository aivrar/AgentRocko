"""Wave 15: bounded automatic lessons in capsule memory (two tiers, one anti-bloat budget).

Tier 1 is the agent's own voluntary ``memory_save`` tagged ``AUTO_LESSON_TAG`` (policy 84 permits one per
message). Tier 2 is a host backup that saves one compact lesson only after a struggle that ended well: an accepted
workflow that needed repair rounds, or a chat turn whose tools failed at least twice before one succeeded.

Every auto-lesson is an ordinary episode record: recalled by relevance only, expiring after ``AUTO_LESSON_TTL_MS``
and capped at ``MAX_AUTO_LESSONS_PER_CAPSULE`` active records per capsule. The cap archives (never deletes) and
never touches a note without the tag, a read-only note or a pinned note. Backups are best-effort: they never raise
into workflow acceptance or chat completion.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from .capsule_memory import (
    _ID, CATEGORIES, MAX_CONTENT_BYTES, MAX_REVISIONS, MemoryCapacityError, MemoryConflict, _encoded, _id, _text,
    episode_metadata, memory_attributes,
)

AUTO_LESSON_TAG = "auto-lesson"
MAX_AUTO_LESSONS_PER_CAPSULE = 30
AUTO_LESSON_TTL_MS = 30 * 24 * 60 * 60 * 1000  # 30 days
MIN_WORKFLOW_ROUNDS_FOR_AUTO_LESSON = 2
MIN_TOOL_FAILURES_FOR_AUTO_LESSON = 2
AUTO_LESSON_ACTOR = "system:auto-lesson"
MEMORY_SAVE_TOOL_ID = "application.orchestrators.memory_save"
_MANAGE_TOOL_ID = "application.orchestrators.manage"
# Discovery and result paging are housekeeping, not the work a turn recovered with.
_HOUSEKEEPING_TOOL_IDS = frozenset({"tool.catalog_page", "tool.schema", "tool.discovery",
                                    "context.read_tool_result"})


def _clip(value, maximum):
    """`value` as text of at most `maximum` UTF-8 bytes, cut on a character boundary."""
    text = str(value).replace("\x00", "")
    encoded = text.encode("utf-8")
    if len(encoded) <= maximum:
        return text
    return encoded[:maximum].decode("utf-8", errors="ignore")


def _lesson_tags(tags):
    result = [AUTO_LESSON_TAG]
    for tag in tags or ():
        if isinstance(tag, str):
            tag = _clip(tag.strip(), 64).strip()
            if tag and tag not in result:
                result.append(tag)
    return result[:16]


def _digest(*parts):
    return hashlib.sha256("\0".join(str(part) for part in parts).encode("utf-8")).hexdigest()


def _rows(memory_store, sql, parameters, check, *, capsule_id=None):
    """Read-only rows from the capsule's memory database; none when it was never created."""
    check()
    if capsule_id is None and parameters and isinstance(parameters[0], str):
        capsule_id = parameters[0]
    with memory_store._connect(capsule_id=capsule_id, create=False) as connection:
        if connection is None:
            return []
        return connection.execute(sql, parameters).fetchall()


def _active_auto_lessons(memory_store, capsule_id, check, *, include_pinned=False):
    """Unarchived, writable auto-lessons. Pinned lessons are included only for roll-up."""
    rows = _rows(memory_store, "SELECT memory_id,revision,tags,attributes FROM records "
                 "WHERE capsule_id=? AND archived=0 AND instr(' '||tags||' ',?)>0",
                 (capsule_id, f" {AUTO_LESSON_TAG} "), check)
    lessons = []
    for row in rows:
        if AUTO_LESSON_TAG not in str(row["tags"]).split(" "):
            continue
        try:
            attributes = json.loads(row["attributes"] or "{}")
        except (TypeError, ValueError):
            continue  # Unreadable metadata is never archived automatically.
        if not isinstance(attributes, dict) or attributes.get("read_only") is True:
            continue
        if not include_pinned and attributes.get("recall_mode") == "pinned":
            continue
        expires = attributes.get("valid_to_ms")
        lessons.append({"memory_id": row["memory_id"], "revision": row["revision"],
                        "valid_to_ms": expires if type(expires) is int else None})
    return lessons


def _archive(memory_store, capsule_id, lesson, actor, check):
    command_id = "auto-lesson-archive-" + _digest(capsule_id, lesson["memory_id"], lesson["revision"])[:40]
    try:
        memory_store.archive(capsule_id=capsule_id, memory_id=lesson["memory_id"],
                             expected_revision=lesson["revision"], command_id=command_id, actor=actor, check=check)
    except (MemoryConflict, KeyError):
        return False  # Edited or removed meanwhile: the newer state wins.
    return True


def enforce_auto_lesson_cap(memory_store, *, capsule_id, now_ms, actor, check,
                            max_active=MAX_AUTO_LESSONS_PER_CAPSULE, exclude_memory_id=None) -> int:
    """Archive expired auto-lessons, then the oldest ones, so one more fits under `max_active`.

    `exclude_memory_id` (the record about to be saved) is neither counted nor archived. Oldest means the earliest
    valid_to_ms (no expiry last), then memory_id. Returns how many records were archived.
    """
    if type(max_active) is not int or max_active < 1:
        raise ValueError("max_active must be a positive integer")
    if type(now_ms) is not int or now_ms < 0:
        raise ValueError("now_ms must be a nonnegative integer")
    archived, remaining = 0, []
    for lesson in _active_auto_lessons(memory_store, capsule_id, check):
        if lesson["memory_id"] == exclude_memory_id:
            continue
        expires = lesson["valid_to_ms"]
        if expires is not None and expires <= now_ms:
            if _archive(memory_store, capsule_id, lesson, actor, check):
                archived += 1
                continue
        remaining.append(lesson)
    if len(remaining) >= max_active:
        remaining.sort(key=lambda item: (item["valid_to_ms"] is None, item["valid_to_ms"] or 0, item["memory_id"]))
        for lesson in remaining[:len(remaining) - (max_active - 1)]:
            if _archive(memory_store, capsule_id, lesson, actor, check):
                archived += 1
    return archived


# Wave 19: what a saved revision adds beyond the fields estimated (kind, outcome, revision, archived, schema
# version, timestamp and the keys), with room to spare; and the actor recorded on an archive revision.
_LESSON_DOCUMENT_MARGIN_BYTES = 768


def _retained_headroom(memory_store, capsule_id, check) -> tuple[int, int]:
    """Wave 19 + Wave 22: how many more revisions and bytes the memory store accepts
    (minimum of global caps less cleanup reserve and per-capsule quota headroom)."""
    from .memory_maintenance import STOP_RESERVE_BYTES
    rows = _rows(memory_store, "SELECT revisions, bytes, (SELECT COUNT(*) FROM cleanup_policies WHERE next_due_ms "
                 "IS NOT NULL) AS reserved FROM capacity WHERE singleton=1", (), check, capsule_id=capsule_id)
    if not rows:
        global_revs, global_bytes = MAX_REVISIONS, memory_store.max_retained_bytes
    else:
        reserved = int(rows[0]["reserved"])
        global_revs = MAX_REVISIONS - int(rows[0]["revisions"]) - reserved
        global_bytes = memory_store.max_retained_bytes - int(rows[0]["bytes"]) - reserved * STOP_RESERVE_BYTES

    unlimited = getattr(memory_store, "unlimited_capsule_ids", frozenset())
    if capsule_id not in unlimited and hasattr(memory_store, "max_capsule_revisions") and hasattr(memory_store, "max_capsule_bytes"):
        cap_rows = _rows(
            memory_store,
            "SELECT "
            "(SELECT COUNT(*) FROM revisions WHERE capsule_id=?) + "
            "(SELECT COUNT(*) FROM cleanup_policy_revisions WHERE capsule_id=?) + "
            "(SELECT COUNT(*) FROM cleanup_runs WHERE capsule_id=?) AS rev_count, "
            "(SELECT COALESCE(SUM(length(document)), 0) FROM revisions WHERE capsule_id=?) + "
            "(SELECT COALESCE(SUM(length(document)), 0) FROM cleanup_policy_revisions WHERE capsule_id=?) + "
            "(SELECT COALESCE(SUM(length(document)), 0) FROM cleanup_runs WHERE capsule_id=?) AS total_bytes",
            (capsule_id, capsule_id, capsule_id, capsule_id, capsule_id, capsule_id),
            check,
            capsule_id=capsule_id,
        )
        if cap_rows:
            cap_revs_left = int(memory_store.max_capsule_revisions) - int(cap_rows[0]["rev_count"])
            cap_bytes_left = int(memory_store.max_capsule_bytes) - int(cap_rows[0]["total_bytes"])
            return min(global_revs, cap_revs_left), min(global_bytes, cap_bytes_left)
    return global_revs, global_bytes


def _largest_lesson_bytes(memory_store, capsule_id, lessons, check) -> int:
    """Wave 19: the byte size of the largest current revision among these lessons (an archive copies one)."""
    largest = 0
    for start in range(0, len(lessons), 256):
        chunk = lessons[start:start + 256]
        rows = _rows(memory_store, "SELECT MAX(length(document)) AS size FROM revisions WHERE capsule_id=? AND ("
                     + " OR ".join("(memory_id=? AND revision=?)" for _ in chunk) + ")",
                     (capsule_id, *[value for lesson in chunk for value in (lesson["memory_id"], lesson["revision"])]),
                     check)
        if rows and rows[0]["size"] is not None:
            largest = max(largest, int(rows[0]["size"]))
    return largest


def _session_lesson_ids(memory_store, capsule_id, session_id, check):
    rows = _rows(memory_store,
                 "SELECT r.memory_id FROM records r JOIN revisions v ON v.capsule_id=r.capsule_id "
                 "AND v.memory_id=r.memory_id AND v.revision=r.revision "
                 "WHERE r.capsule_id=? AND r.archived=0 AND ("
                 "json_extract(CAST(v.document AS TEXT),'$.episode.session_id')=? "
                 "OR json_extract(CAST(v.document AS TEXT),'$.source')=?)",
                 (capsule_id, session_id, session_id), check)
    return {row["memory_id"] for row in rows}


def has_session_lesson(memory_store, *, capsule_id, session_id, check) -> bool:
    """Whether `capsule_id` already has an unarchived record for this workflow or turn (episode session or source)."""
    if not isinstance(session_id, str) or not session_id:
        return False
    return bool(_session_lesson_ids(memory_store, capsule_id, session_id, check))


def save_bounded_auto_lesson(memory_store, *, capsule_id, memory_id, title, content, learnings, tags, session_id,
                             category="pattern", score=0.8, now_ms, actor, check, source="auto-lesson-backup",
                             keep_archived=False):
    """Save or refresh one bounded, expiring, relevance-recalled auto-lesson episode.

    Returns the save result, or None when the lesson is already captured under another record for the same
    session, or when `memory_id` belongs to a locked or untagged (person's) note. `keep_archived` (Wave 19): an
    archived record is left archived (None) instead of being refreshed; one archived after it was read makes the
    save a revision conflict (MemoryConflict), so it is never brought back either.
    """
    if category not in CATEGORIES:
        raise ValueError("Unsupported memory category")
    if type(now_ms) is not int or now_ms < 0:
        raise ValueError("now_ms must be a nonnegative integer")
    tags = _lesson_tags(tags)
    title = _clip(title, 256).strip() or "Lesson"
    content = _clip(content, 4096)
    learnings = _clip(learnings, 2048)
    source = _clip(source, 512)
    session_id = session_id if isinstance(session_id, str) and _ID.fullmatch(session_id) else ""
    # Wave 19: the final payload is validated first, and the cap runs only after the save succeeded, so a save that
    # is refused (invalid, a revision conflict or a full store) never costs an existing lesson its place.
    _validate_lesson_payload(capsule_id=capsule_id, memory_id=memory_id, title=title, content=content, tags=tags,
                             source=source, actor=actor, score=score, learnings=learnings, session_id=session_id)
    if session_id and _session_lesson_ids(memory_store, capsule_id, session_id, check) - {memory_id}:
        return None
    try:
        existing = memory_store.get(capsule_id=capsule_id, memory_id=memory_id, check=check)
    except KeyError:
        existing = None
    attributes = {"category": category, "confidence": None, "valid_from_ms": None,
                  "valid_to_ms": now_ms + AUTO_LESSON_TTL_MS, "invalidated": False, "read_only": False,
                  "recall_mode": "relevant"}
    if existing is not None:
        old = existing.get("attributes") or {}
        if old.get("read_only") or AUTO_LESSON_TAG not in existing.get("tags", ()):
            return None
        if keep_archived and existing.get("archived"):
            return None
        if old.get("recall_mode") in ("off", "pinned"):
            attributes["recall_mode"] = old["recall_mode"]  # A person's recall choice outlives the refresh.
        expected_revision = existing["revision"]
    else:
        expected_revision = 0
    if existing is None or existing.get("archived"):
        # Wave 19: one more active lesson at the cap is saved only when the store also has room for the evictions
        # that follow; otherwise it is refused here with nothing written, so a store one revision from full never
        # leaves the capsule over its cap. Both quotas are checked: revisions, and bytes for this save plus the
        # archive revisions (each about the size of the largest lesson it may archive).
        others = [lesson for lesson in _active_auto_lessons(memory_store, capsule_id, check)
                  if lesson["memory_id"] != memory_id]
        over = len(others) - (MAX_AUTO_LESSONS_PER_CAPSULE - 1)
        if over > 0:
            revisions_left, bytes_left = _retained_headroom(memory_store, capsule_id, check)
            payload_bytes = len(_encoded({"capsule_id": capsule_id, "memory_id": memory_id, "title": title,
                                          "content": content, "tags": tags, "source": source, "actor": actor,
                                          "attributes": attributes, "episode": {"score": score, "learnings": learnings,
                                                                                "session_id": session_id}}))
            needed = payload_bytes + _LESSON_DOCUMENT_MARGIN_BYTES + over * (
                _largest_lesson_bytes(memory_store, capsule_id, others, check) + _LESSON_DOCUMENT_MARGIN_BYTES)
            if revisions_left < 1 + over or bytes_left < needed:
                raise MemoryCapacityError("Memory retention is full; no existing note was changed")
    episode = {"score": score, "learnings": learnings, "session_id": session_id}
    command_id = "auto-lesson-save-" + _digest(capsule_id, memory_id, expected_revision, title, content,
                                               learnings, json.dumps(tags), session_id, now_ms)[:40]
    result = memory_store.save(capsule_id=capsule_id, memory_id=memory_id, expected_revision=expected_revision,
                               kind="episode", title=title, content=content, tags=tags, source=source,
                               outcome="succeeded", archived=False, command_id=command_id, actor=actor,
                               check=check, attributes=attributes, episode=episode)
    # Then the cap: the saved record is neither counted nor archived, the rest keep it within the limit.
    enforce_auto_lesson_cap(memory_store, capsule_id=capsule_id, now_ms=now_ms, actor=actor, check=check,
                            exclude_memory_id=memory_id)
    return result


def _validate_lesson_payload(*, capsule_id, memory_id, title, content, tags, source, actor, score, learnings,
                             session_id):
    """Wave 19: the checks memory_store.save applies to this final (clipped) payload, run first; raises ValueError.
    Like save(), whitespace-only title or content is refused (an episode inherits no source block)."""
    _id(capsule_id, "capsule_id")
    _id(memory_id, "memory_id")
    _text(title, "title", 256)
    _text(content, "content", MAX_CONTENT_BYTES)
    _text(source, "source", 512, empty=True)
    _text(actor, "actor", 256)
    if not isinstance(tags, (list, tuple)) or len(tags) > 16:
        raise ValueError("Memory tags must be an array of at most 16 strings")
    for tag in tags:
        _text(tag, "tag", 64)
    memory_attributes({"category": "pattern", "valid_to_ms": 1, "recall_mode": "relevant"})
    episode_metadata({"score": score, "learnings": learnings, "session_id": session_id})


def _rollup_eligible(record, now_ms) -> bool:
    """Wave 19: a lesson that may be copied into Rocko: one normal recall would use (recall mode relevant or pinned,
    not invalidated, already valid and not expired). A suppressed lesson, or one with no recall mode, stays out:
    retiring its agent never makes it recallable in Rocko."""
    attributes = record.get("attributes") or {}
    if not isinstance(attributes, dict) or attributes.get("invalidated") not in (False, None):
        return False
    if attributes.get("recall_mode") not in ("relevant", "pinned"):
        return False
    valid_from = attributes.get("valid_from_ms")
    valid_to = attributes.get("valid_to_ms")
    if valid_from is not None and (type(valid_from) is not int or valid_from > now_ms):
        return False
    if valid_to is not None and (type(valid_to) is not int or valid_to <= now_ms):
        return False
    return True


MAX_ROLLUP_SOURCE_CAPSULES = 512


def rollup_retired_lessons(memory_store, *, source_capsule_ids, target_capsule_id="rocko", now_ms, actor, check) -> int:
    """Wave 18: copy the active, unexpired auto-lessons of retired capsules into `target_capsule_id` before their
    branch is purged. Each copy is an ordinary bounded auto-lesson of the target (30-lesson cap, 30-day TTL from now),
    and a target note that is untagged or read-only is never overwritten. Best-effort: returns how many lessons were
    saved and never raises."""
    try:
        if memory_store is None or type(now_ms) is not int or now_ms < 0:
            return 0
        if not isinstance(target_capsule_id, str) or not _ID.fullmatch(target_capsule_id):
            return 0
        sources = sorted({item for item in source_capsule_ids or ()
                          if isinstance(item, str) and _ID.fullmatch(item) and item != target_capsule_id})
        sources = sources[:MAX_ROLLUP_SOURCE_CAPSULES]
        candidates = []
        for capsule_id in sources:
            for lesson in _active_auto_lessons(memory_store, capsule_id, check, include_pinned=True):
                if lesson["valid_to_ms"] is not None and lesson["valid_to_ms"] <= now_ms:
                    continue
                try:
                    record = memory_store.get(capsule_id=capsule_id, memory_id=lesson["memory_id"], check=check)
                except (KeyError, ValueError, RuntimeError):
                    continue
                if record.get("archived") or record.get("kind") != "episode":
                    continue
                if not _rollup_eligible(record, now_ms):
                    continue
                candidates.append((capsule_id, record))
        # Newest expiry first, so the 30-lesson cap keeps the freshest lessons when there are too many.
        candidates.sort(key=lambda item: (-(((item[1].get("attributes") or {}).get("valid_to_ms")) or 0),
                                          item[0], item[1]["memory_id"]))
        saved, needs_cap_check = 0, False
        for capsule_id, record in candidates[:MAX_AUTO_LESSONS_PER_CAPSULE]:
            episode = record.get("episode") or {}
            category = (record.get("attributes") or {}).get("category")
            score = episode.get("score")
            memory_id = "auto-lesson-rollup-" + _digest(capsule_id, record["memory_id"])[:32]
            title = _clip(record.get("title") or "Lesson", 256).strip() or "Lesson"
            content = _clip(record.get("content") or "", 4096)
            learnings = _clip(episode.get("learnings") or "", 2048)
            tags = _lesson_tags((*[tag for tag in record.get("tags") or () if tag != AUTO_LESSON_TAG], "rolled-up"))
            category = category if category in CATEGORIES else "pattern"
            score = score if type(score) in (int, float) and 0 <= score <= 1 else 0.8
            source = f"auto-lesson-rollup:{capsule_id}"  # Provenance: the retired capsule it came from.
            try:
                # Wave 19: a malformed candidate is skipped before anything can archive a Rocko lesson for it.
                _validate_lesson_payload(capsule_id=target_capsule_id, memory_id=memory_id, title=title,
                                         content=content, tags=tags, source=source, actor=actor, score=score,
                                         learnings=learnings, session_id="")
            except ValueError:
                continue
            try:
                existing = memory_store.get(capsule_id=target_capsule_id, memory_id=memory_id, check=check)
            except (KeyError, ValueError, RuntimeError):
                existing = None
            if existing is not None and (existing.get("archived") or (
                    existing.get("title"), existing.get("content"),
                    (existing.get("episode") or {}).get("learnings")) == (title, content, learnings)):
                # Already rolled up (a replayed retirement): counted, not rewritten. A copy archived since (by a
                # person or the cap) stays archived: a replay never brings it back. Wave 19: an active copy still
                # has the cap enforced (once, after the loop), so a copy whose first eviction failed never leaves
                # the target over its limit.
                needs_cap_check = needs_cap_check or not existing.get("archived")
                saved += 1
                continue
            try:
                # Wave 19: a copy a person archives between the read above and the save stays archived (skipped).
                result = save_bounded_auto_lesson(
                    memory_store, capsule_id=target_capsule_id, memory_id=memory_id,
                    title=title, content=content, learnings=learnings, tags=tags,
                    session_id="", category=category, score=score,
                    now_ms=now_ms, actor=actor, check=check, source=source, keep_archived=True)
            except (MemoryConflict, KeyError, ValueError, RuntimeError):
                continue
            if result is not None:
                saved += 1
        if needs_cap_check:
            try:  # Room for none more (max_active one over the cap): at most the cap stays active, oldest go first.
                enforce_auto_lesson_cap(memory_store, capsule_id=target_capsule_id, now_ms=now_ms, actor=actor,
                                        check=check, max_active=MAX_AUTO_LESSONS_PER_CAPSULE + 1)
            except (MemoryConflict, KeyError, ValueError, RuntimeError):
                pass  # The copies stand; the next save or roll-up enforces the cap again.
        return saved
    except Exception as error:
        _noted("auto_lesson.rollup_failed",
               "Retired capsules' lessons could not be rolled up; retirement is unaffected.", error,
               {"target_capsule_id": str(target_capsule_id)})
        return 0


def auto_lesson_attributes(memory_store, *, capsule_id, memory_id, attributes, check, now_ms=None):
    """Attributes for a voluntary auto-lesson save: the given ones (else the record's, else relevance recall),
    with a 30-day expiry when none is set."""
    if attributes is None:
        try:
            existing = memory_store.get(capsule_id=capsule_id, memory_id=memory_id, check=check)
        except KeyError:
            existing = None
        attributes = {"recall_mode": "relevant"} if existing is None else existing.get("attributes") or {}
    attributes = dict(attributes)
    if attributes.get("valid_to_ms") is None:
        attributes["valid_to_ms"] = (_now_ms() if now_ms is None else now_ms) + AUTO_LESSON_TTL_MS
    return attributes


def _now_ms():
    return time.time_ns() // 1_000_000


def _noted(event_type, words, error, correlation):
    try:
        from .log_failure_note import note_failure
        note_failure(event_type, words, component="auto_lesson_learning", error=error,
                     code="auto_lesson_backup_failed", outcome="degraded", correlation=correlation)
    except Exception:
        pass


def _slug(value, maximum=96):
    slug = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")
    if len(slug) > maximum:
        slug = slug[:maximum].rstrip("-") + "-" + _digest(value)[:8]
    return slug or _digest(value)[:16]


def _workflow_struggles(rounds):
    """Repair findings and failure-recovery decisions the earlier rounds of a workflow ran into."""
    findings, recoveries = [], []
    for entry in rounds:
        if not isinstance(entry, dict):
            continue
        context = entry.get("context")
        if isinstance(context, dict):
            for finding in context.get("blocking_findings") or ():
                if isinstance(finding, dict) and isinstance(finding.get("detail"), str):
                    findings.append((str(finding.get("workload_id", "")), finding["detail"]))
        recovery = entry.get("recovery")
        if isinstance(recovery, dict):
            for decision in recovery.get("decisions") or ():
                if isinstance(decision, dict):
                    recoveries.append((str(decision.get("workload_id", "")), str(decision.get("code", "")),
                                       str(decision.get("action", ""))))
    return findings, recoveries


def record_workflow_backup_lesson(fabric, snapshot, public_projection=None):
    """Backup lesson for an accepted workflow that needed repair or recovery first. Never raises."""
    try:
        if not isinstance(snapshot, dict) or snapshot.get("status") != "accepted":
            return None
        rounds = [entry for entry in snapshot.get("rounds") or () if isinstance(entry, dict)]
        findings, recoveries = _workflow_struggles(rounds)
        if len(rounds) < MIN_WORKFLOW_ROUNDS_FOR_AUTO_LESSON and not findings and not recoveries:
            return None
        memory = getattr(fabric, "memory", None)
        config = snapshot.get("config") if isinstance(snapshot.get("config"), dict) else {}
        owner = config.get("owner_capsule_id")
        workflow_id = snapshot.get("workflow_id") or config.get("workflow_id")
        if memory is None or not isinstance(owner, str) or not _ID.fullmatch(owner) or not isinstance(workflow_id, str):
            return None
        first = rounds[0].get("workloads") if rounds else None
        prompts = [spec["prompt"] for spec in first or () if isinstance(spec, dict) and spec.get("role") == "worker"
                   and isinstance(spec.get("prompt"), str) and spec["prompt"].strip()]
        task = " ".join(" ".join(prompts).split()) or workflow_id
        lines = [f"Workflow {workflow_id} was accepted after {len(rounds)} rounds "
                 f"({max(0, len(rounds) - 1)} repair or recovery rounds).", "Task: " + _clip(task, 1024)]
        if findings:
            lines.append("Review findings that needed repair:")
            lines.extend(f"- {workload}: {' '.join(detail.split())[:300]}" for workload, detail in findings[:8])
        if recoveries:
            lines.append("Failed steps that were recovered:")
            lines.extend(f"- {workload}: {code} -> {action}" for workload, code, action in recoveries[:8])
        status = public_projection.get("status") if isinstance(public_projection, dict) else None
        lines.append(f"Final result: {status or 'accepted'} in round {len(rounds)}.")
        problems = "; ".join(' '.join(detail.split())[:160] for _, detail in findings[:3]) or "; ".join(
            f"{workload} {code}" for workload, code, _ in recoveries[:3])
        learnings = (f"This kind of task needed {len(rounds)} rounds. Check up front what the reviewers flagged"
                     + (f": {problems}" if problems else "") + ". Doing that in the first round saves repairs.")
        saved = save_bounded_auto_lesson(
            memory, capsule_id=owner, memory_id="auto-lesson-wf-" + _slug(workflow_id),
            title="Workflow lesson: " + _clip(task, 200), content="\n".join(lines), learnings=learnings,
            tags=(AUTO_LESSON_TAG, "workflow-lesson"), session_id=workflow_id, category="pattern",
            now_ms=_now_ms(), actor=AUTO_LESSON_ACTOR, check=lambda: None, source="auto-lesson-backup:workflow")
        _maybe_share_workflow_lesson(
            fabric,
            owner=owner,
            workflow_id=workflow_id,
            title="Workflow lesson: " + _clip(task, 160),
            summary=_clip(learnings, 400),
            lesson=_clip("\n".join(lines) + "\n\nKey takeaway: " + learnings, 4096),
        )
        return saved
    except Exception as error:
        _noted("auto_lesson.workflow_backup_failed",
               "An accepted workflow's backup lesson could not be saved; the workflow is unaffected.",
               error, {"workflow_id": str((snapshot or {}).get("workflow_id", "")) if isinstance(snapshot, dict) else ""})
        return None


def _maybe_share_workflow_lesson(fabric, *, owner: str, workflow_id: str, title: str, summary: str, lesson: str) -> None:
    """Mirror an accepted workflow's backup lesson into SharedLessonsStore when user policy allows auto-publish."""
    shared = getattr(fabric, "shared_lessons", None)
    if shared is None:
        return
    try:
        policy = shared.get_policy().get("policy") or {}
        if policy.get("shared_lesson_publish_mode") != "auto":
            return
        shared.publish(
            lesson_id="auto-wf-" + _slug(workflow_id, maximum=72),
            role_id="orchestrator",
            topic="workflow-lessons",
            category="pattern",
            title=title,
            summary=summary,
            lesson=lesson,
            tags=(AUTO_LESSON_TAG, "workflow-lesson", owner),
            source_capsule_id=owner,
            source_orq_id=owner,
            scope="global",
            enforce_policy=True,
            caller_is_user=False,
        )
    except Exception:
        # Best-effort promotion only: quota, policy, or storage issues never affect workflow completion.
        return


def record_turn_recovery_backup_lesson(fabric, *, capsule_id, request_id, failed_tools, succeeded_tools,
                                       saved_memory_in_turn=False):
    """Backup lesson for a chat turn whose tools failed at least twice before one succeeded. Never raises."""
    try:
        if saved_memory_in_turn:
            return None
        failed = [(str(tool), str(code or "failed")) for tool, code in failed_tools]
        succeeded = list(dict.fromkeys(str(tool) for tool in succeeded_tools))
        if len(failed) < MIN_TOOL_FAILURES_FOR_AUTO_LESSON or not succeeded:
            return None
        memory = getattr(fabric, "memory", None)
        if memory is None or not isinstance(capsule_id, str) or not _ID.fullmatch(capsule_id):
            return None
        pairs = sorted(set(failed))
        digest = hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode("utf-8")).hexdigest()
        counts = {pair: failed.count(pair) for pair in pairs}
        tools = sorted({tool for tool, _ in pairs})
        lines = ["In one chat turn these tool calls failed before the work succeeded:"]
        lines.extend(f"- {tool} ({code}) x{counts[(tool, code)]}" for tool, code in pairs[:16])
        lines.append("Then these calls succeeded: " + ", ".join(succeeded[:16]) + ".")
        learnings = (f"{len(failed)} failed calls ({', '.join(sorted({code for _, code in pairs})[:8])}) came before "
                     f"success with {', '.join(succeeded[:4])}. Check arguments, permissions and order first; "
                     "do not repeat a failing call unchanged.")
        return save_bounded_auto_lesson(
            memory, capsule_id=capsule_id, memory_id=f"auto-lesson-turn-{digest[:16]}",
            title="Tool recovery: " + ", ".join(tools), content="\n".join(lines), learnings=learnings,
            tags=(AUTO_LESSON_TAG, "turn-recovery"), session_id=request_id, category="tool_insight",
            now_ms=_now_ms(), actor=AUTO_LESSON_ACTOR, check=lambda: None, source="auto-lesson-backup:turn")
    except Exception as error:
        _noted("auto_lesson.turn_backup_failed",
               "A chat turn's backup lesson could not be saved; the reply is unaffected.",
               error, {"request_id": str(request_id)})
        return None


def record_turn_recovery_from_trace(fabric, *, capsule_id, request_id, trace):
    """Classify one turn's (tool_id, action, status, error_code) trace and save its backup lesson. Never raises."""
    try:
        failed, succeeded, saved_memory = [], [], False
        for tool_id, action, status, error_code in trace or ():
            label = tool_id if not action else f"{tool_id}:{action}"
            if status == "succeeded":
                if tool_id == MEMORY_SAVE_TOOL_ID or (tool_id == _MANAGE_TOOL_ID and action == "memory_save"):
                    saved_memory = True
                if tool_id not in _HOUSEKEEPING_TOOL_IDS:
                    succeeded.append(label)
            else:
                failed.append((label, error_code or status or "failed"))
        if saved_memory or len(failed) < MIN_TOOL_FAILURES_FOR_AUTO_LESSON or not succeeded:
            return None
        return record_turn_recovery_backup_lesson(fabric, capsule_id=capsule_id, request_id=request_id,
                                                  failed_tools=failed, succeeded_tools=succeeded)
    except Exception as error:
        _noted("auto_lesson.turn_backup_failed",
               "A chat turn's backup lesson could not be saved; the reply is unaffected.",
               error, {"request_id": str(request_id)})
        return None


__all__ = [
    "AUTO_LESSON_TAG",
    "AUTO_LESSON_TTL_MS",
    "MAX_AUTO_LESSONS_PER_CAPSULE",
    "MIN_TOOL_FAILURES_FOR_AUTO_LESSON",
    "MIN_WORKFLOW_ROUNDS_FOR_AUTO_LESSON",
    "auto_lesson_attributes",
    "enforce_auto_lesson_cap",
    "has_session_lesson",
    "record_turn_recovery_backup_lesson",
    "record_turn_recovery_from_trace",
    "record_workflow_backup_lesson",
    "rollup_retired_lessons",
    "save_bounded_auto_lesson",
]
