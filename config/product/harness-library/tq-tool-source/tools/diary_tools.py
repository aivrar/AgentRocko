"""Diary tools: per-profile persistent notes (Phase 6.7).

Different from core_blocks (identity/shape of the profile) and knowledge
(global facts). A diary is a chronological log — "I noticed X on PR#42",
"this user prefers terse answers" — scoped to the active profile so
specialist profiles (code-reviewer, security-auditor) keep independent
logs from the default chat profile.
"""
import json
import logging
import sqlite3

from agent.agent_tools import register_tool
from agent.agent_context import get_profile

log = logging.getLogger("bridge.tools.diary")


def _get_store():
    from agent.agent_memory import store
    if store is None:
        raise RuntimeError("Memory store not initialized")
    return store


@register_tool(
    "diary_write",
    "Append an entry to the active profile's private diary. Use for "
    "observations, recurring patterns, or anything worth remembering "
    "across sessions but not globally relevant. Each profile has its "
    "own diary — your entry is visible only when this same profile is "
    "active later.",
    category="memory",
    parallel_safe=False,
)
def diary_write(content: str) -> str:
    if not content or not content.strip():
        return "ERROR: diary_write needs non-empty content"
    try:
        entry_id = _get_store().diary_write(content.strip(),
                                             profile_name=get_profile())
        return f"Diary entry #{entry_id} saved for profile '{get_profile()}'."
    except (sqlite3.Error, OSError, AttributeError) as e:
        log.error("diary_write failed: %s", e)
        return f"ERROR: diary_write failed: {e}"


@register_tool(
    "diary_read",
    "Read the most recent entries from the active profile's diary. "
    "Pass last_n to control how many entries to return (default 10).",
    category="memory",
)
def diary_read(last_n: int = 10) -> str:
    try:
        entries = _get_store().diary_read(last_n=int(last_n),
                                            profile_name=get_profile())
        if not entries:
            return f"No diary entries for profile '{get_profile()}' yet."
        return json.dumps(entries, indent=2)
    except (sqlite3.Error, OSError, AttributeError, ValueError, TypeError) as e:
        log.error("diary_read failed: %s", e)
        return f"ERROR: diary_read failed: {e}"
