"""Memory tools: core blocks, shared memory, archival storage.
Gives the agent persistent memory that survives restarts."""
import json
import logging
import uuid

from agent.agent_tools import register_tool
from agent.agent_context import (
    get_profile, get_memory_scope, get_session_id,
    get_sleep_time_writer_role,
)

log = logging.getLogger("bridge.tools.memory")


def _get_store():
    """Lazy import to avoid circular deps at import time."""
    try:
        from agent.agent_memory import store
        if store is None:
            raise RuntimeError("Memory store not initialized")
        return store
    except ImportError as e:
        raise RuntimeError(f"Memory system unavailable: {e}")


# ── Core Block Tools ───────────────────────────────────────────

@register_tool(
    "memory_block_read",
    "Read a core memory block by label (e.g. 'persona', 'project', 'user_preferences'). "
    "These blocks are part of your identity and persist across conversations.",
    category="memory",
)
def memory_block_read(label: str) -> str:
    if not label or not label.strip():
        return "ERROR: label is required and must be non-empty"
    block = _get_store().block_read(
        label.strip(), profile_name=get_memory_scope())
    if not block:
        return f"No memory block named '{label}'. Use memory_block_list to see available blocks."
    return json.dumps(block, indent=2)


@register_tool(
    "memory_block_write",
    "Write or update a core memory block. These persist across conversations and are "
    "compiled into your system prompt. Use 'persona' for identity, 'project' for current "
    "task context, 'user_preferences' for user style/settings. You can also create new blocks. "
    "Wave 9.J8: optional description (metadata) and read_only (lock flag). "
    "Pass force_unlock=true to override a locked block.",
    category="memory",
    parallel_safe=False,
)
def memory_block_write(label: str, content: str,
                       description: str = None,
                       read_only: bool = None,
                       force_unlock: bool = False) -> str:
    if not label or not label.strip():
        return "ERROR: label is required and must be non-empty"
    if not content:
        return "ERROR: content is required and must be non-empty"
    result = _get_store().block_write(
        label.strip(), content, profile_name=get_memory_scope(),
        description=description, read_only=read_only,
        force_unlock=bool(force_unlock),
        # Wave 9.J7 — propagate the keeper role (if any) from the
        # contextvar that ``_peer_main`` set. Empty string for primary
        # agents bypasses the whitelist check entirely.
        writer_role=get_sleep_time_writer_role(),
    )
    # Wave 9.J7 — sleep-time keeper whitelist rejection.
    if isinstance(result, dict) and result.get("rejected") and \
            result.get("reason") == "label_not_in_sleep_time_whitelist":
        return (f"ERROR: sleep_time_keeper cannot write to label "
                f"'{label}' — not in TQ_SLEEP_TIME_WRITABLE_LABELS "
                f"(allowed: {result.get('allowed')})")
    # Wave 9.J8: lock rejection — store returns ok=False + locked=True.
    if isinstance(result, dict) and result.get("locked"):
        return (f"ERROR: block '{label}' is read-only; pass "
                f"force_unlock=true to override (block_id={result.get('block_id')})")
    msg = f"Block '{label}' updated ({len(content)} chars)"
    if result.get("truncated"):
        msg += f" — truncated to {result['char_limit']} char limit"
    if result.get("block_id"):
        msg += f" [block_id={result['block_id'][:8]}...]"
    return msg


@register_tool(
    "memory_block_list",
    "List all core memory blocks with their labels, content length, character limits, "
    "block_id, description, and read_only status.",
    category="memory",
)
def memory_block_list() -> str:
    blocks = _get_store().block_list(profile_name=get_memory_scope())
    if not blocks:
        return "No memory blocks exist."
    lines = []
    for b in blocks:
        # Wave 9.J8: surface new metadata fields when present.
        extras = []
        if b.get("block_id"):
            extras.append(f"id={b['block_id'][:8]}...")
        if b.get("read_only"):
            extras.append("read_only")
        if b.get("description"):
            extras.append(f"desc={b['description'][:40]!r}")
        extras_str = f" [{', '.join(extras)}]" if extras else ""
        lines.append(
            f"  {b['label']}: {b['content_len']}/{b['char_limit']} chars "
            f"(updated {b['updated_at']}){extras_str}"
        )
    return f"{len(blocks)} block(s):\n" + "\n".join(lines)


@register_tool(
    "memory_block_get_by_id",
    "Wave 9.J8: Read a memory block by its stable UUID (block_id). "
    "Cross-profile: returns the block regardless of which profile owns it.",
    category="memory",
)
def memory_block_get_by_id(block_id: str) -> str:
    if not block_id or not block_id.strip():
        return "ERROR: block_id is required and must be non-empty"
    block = _get_store().block_get_by_id(block_id.strip())
    if not block:
        return f"No memory block with block_id='{block_id}'"
    return json.dumps(block, indent=2)


# ── Shared Memory Tools ───────────────────────────────────────

@register_tool(
    "memory_shared_write",
    "Write a key-value pair to shared memory. Other agents can read this. "
    "Use for coordination: task status, findings, handoff notes between agents.",
    category="memory",
    parallel_safe=False,
)
def memory_shared_write(key: str, value: str, agent: str = "") -> str:
    """Phase 7.8: ``agent`` default is now empty-string; we fill it from
    the per-request profile context. Previously the hardcoded
    ``"default"`` meant every agent wrote as if it were the same
    unnamed actor, so concurrent workflows stomped each other's
    shared-memory entries."""
    if not agent or not agent.strip():
        agent = get_profile() or "default"
    _get_store().shared_write(agent, key, value)
    return f"Shared memory '{key}' written by agent '{agent}'"


@register_tool(
    "memory_shared_read",
    "Read a value from shared memory by key.",
    category="memory",
)
def memory_shared_read(key: str) -> str:
    entry = _get_store().shared_read(key)
    if not entry:
        return f"No shared memory entry for key '{key}'"
    return json.dumps(entry, indent=2)


@register_tool(
    "memory_shared_summary",
    "Get a markdown summary of all shared memory entries. "
    "Shows what all agents have written to the shared workspace.",
    category="memory",
)
def memory_shared_summary() -> str:
    summary = _get_store().shared_summary()
    return summary if summary else "Shared memory is empty."


# ── Archival Memory Tools ──────────────────────────────────────

@register_tool(
    "memory_archival_save",
    "Save information to long-term archival memory with keyword tags. "
    "Use for facts, research findings, learned preferences, or anything worth "
    "remembering across sessions. Tags are comma-separated keywords for search.",
    category="memory",
    parallel_safe=False,
)
def memory_archival_save(content: str, tags: str = "") -> str:
    """Phase 9.10: the archival table now carries a dedicated
    ``profile_name`` column. The profile is passed directly to
    ``archival_save`` instead of being encoded as a ``profile:<name>``
    tag prefix (the Phase 7 interim). Legacy rows were backfilled to
    the column at DB open, so existing data continues to scope
    correctly under the same profile boundaries.
    """
    if not content or not content.strip():
        return "ERROR: content is required and must be non-empty"
    profile = get_memory_scope()
    entry_id = _get_store().archival_save(content, tags, profile_name=profile)
    return f"Saved to archival memory (id={entry_id}, tags='{tags}', profile={profile})"


@register_tool(
    "memory_archival_search",
    "Search archival memory. Uses semantic search (meaning-based) when available, "
    "falls back to keyword matching. Returns matching entries ranked by relevance.",
    category="memory",
)
def memory_archival_search(query: str, top_k: int = 5) -> str:
    # Phase 9.10: scope archival search to the active profile via the new
    # column. The Agent publishes its declared memory scope separately from
    # its profile identity so profiles can intentionally share a namespace.
    profile = get_memory_scope()
    results = _get_store().archival_search(query, top_k, profile_name=profile)
    if not results:
        return f"No archival entries matching '{query}'"
    lines = []
    for r in results:
        preview = r["content"][:200].replace("\n", " ")
        tags = f" [{r['tags']}]" if r["tags"] else ""
        score = f" (score={r['score']})" if "score" in r else ""
        lines.append(f"  #{r['id']}{tags}{score} ({r['created_at']}): {preview}")
    return f"{len(results)} result(s) for '{query}':\n" + "\n".join(lines)


# ── Episodic Memory Tools ─────────────────────────────────────

@register_tool(
    "memory_episode_save",
    "Record a task episode: what was done, outcome (success/failure/partial), "
    "score (0-1), and learnings. Use this after completing a task to build experience.",
    category="memory",
    parallel_safe=False,
)
def memory_episode_save(task: str, outcome: str = "success",
                        score: float = 0.5, learnings: str = "") -> str:
    if not task or not task.strip():
        return "ERROR: task description is required and must be non-empty"
    try:
        score = float(score)
    except (TypeError, ValueError):
        score = 0.5
    if score < 0.0:
        score = 0.0
    elif score > 1.0:
        score = 1.0
    # Use actual session_id from context when available, fall back to random.
    sid = get_session_id() or str(uuid.uuid4())[:8]
    entry_id = _get_store().episode_save(
        session_id=sid, task_desc=task, outcome=outcome,
        score=score, learnings=learnings, profile_name=get_memory_scope(),
    )
    return f"Episode recorded (id={entry_id}, outcome={outcome}, score={score})"


@register_tool(
    "memory_episode_search",
    "Search past task episodes by keywords. Find similar tasks you've done before "
    "to learn from past experience.",
    category="memory",
)
def memory_episode_search(query: str, top_k: int = 5) -> str:
    results = _get_store().episode_search(
        query, top_k, profile_name=get_memory_scope())
    if not results:
        return f"No past episodes matching '{query}'"
    lines = []
    for r in results:
        # Phase 7.8: unified score format (.3f) with knowledge_search so
        # the agent can reason across both without re-parsing different
        # numeric shapes.
        if r["score"] is not None:
            try:
                score_str = f" score={float(r['score']):.3f}"
            except (TypeError, ValueError):
                score_str = f" score={r['score']}"
        else:
            score_str = ""
        lines.append(f"  #{r['id']} [{r['outcome']}{score_str}] {r['task_desc'][:100]}")
        if r["learnings"]:
            lines.append(f"    -> {r['learnings'][:150]}")
    return f"{len(results)} episode(s) matching '{query}':\n" + "\n".join(lines)


# ── Knowledge Base Tools ─────────────────────────────────────

@register_tool(
    "knowledge_add",
    "Add an insight, pattern, warning, or tip to the shared knowledge base. "
    "Other agents will benefit from this knowledge in future tasks. "
    "Categories: fact, preference, pattern, warning, tip, tool_insight.",
    category="memory",
    parallel_safe=False,
)
def knowledge_add(content: str, category: str = "fact",
                  confidence: float = 0.5) -> str:
    if not content or not content.strip():
        return "ERROR: content is required and must be non-empty"
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = 0.5
    if confidence < 0.0:
        confidence = 0.0
    elif confidence > 1.0:
        confidence = 1.0
    entry_id = _get_store().knowledge_add(content, category=category,
                                          confidence=confidence,
                                          profile_name=get_memory_scope())
    return f"Knowledge added (id={entry_id}, category={category}, confidence={confidence})"


@register_tool(
    "knowledge_search",
    "Search the shared knowledge base for relevant insights, patterns, and tips. "
    "Uses semantic search (meaning-based) to find the most relevant knowledge.",
    category="memory",
)
def knowledge_search(query: str, top_k: int = 5, category: str = "") -> str:
    cat = category if category else None
    results = _get_store().knowledge_search(query, top_k, category=cat,
                                            profile_name=get_memory_scope())
    if not results:
        return f"No knowledge matching '{query}'"
    lines = []
    for r in results:
        score_str = f" score={r['score']:.3f}" if "score" in r else ""
        lines.append(f"  #{r['id']} [{r['category']}] conf={r['confidence']:.2f}"
                     f"{score_str}: {r['content'][:200]}")
    return f"{len(results)} knowledge entry(ies):\n" + "\n".join(lines)


@register_tool(
    "knowledge_list",
    "List recent knowledge base entries. Optionally filter by category "
    "(fact, preference, pattern, warning, tip, tool_insight).",
    category="memory",
)
def knowledge_list(category: str = "", limit: int = 20) -> str:
    cat = category if category else None
    entries = _get_store().knowledge_list(category=cat, limit=limit,
                                          profile_name=get_memory_scope())
    if not entries:
        return "Knowledge base is empty."
    lines = []
    for e in entries:
        lines.append(f"  #{e['id']} [{e['category']}] conf={e['confidence']:.2f} "
                     f"uses={e['use_count']}: {e['content'][:150]}")
    return f"{len(entries)} entry(ies):\n" + "\n".join(lines)
