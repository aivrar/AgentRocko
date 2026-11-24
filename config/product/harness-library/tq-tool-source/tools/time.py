"""Time tool — current date/time with timezone.

The agent has no built-in notion of "now" — it only knows its training-time
snapshot. Without this tool, ``"what's today's date?"`` either hallucinates
or forces a fragile ``shell_exec date`` round-trip. This one-shot returns a
human-readable block plus ISO 8601 with timezone offset for machine use.
"""
from __future__ import annotations

import logging
from datetime import datetime

from agent.agent_tools import register_tool

log = logging.getLogger("bridge.tools.time")


@register_tool(
    "now",
    "Get the current local date and time. Returns a human-readable block "
    "(date, time, weekday) plus an ISO 8601 timestamp with timezone offset. "
    "Use this whenever the agent needs the current time, day, or date — "
    "do not guess from training data.",
    category="system",
)
def now() -> str:
    """Return the current local time in several useful forms."""
    t = datetime.now().astimezone()
    weekday = t.strftime("%A")
    month = t.strftime("%B")
    tz_name = t.tzname() or ""
    iso = t.isoformat(timespec="seconds")
    date_human = f"{weekday}, {month} {t.day}, {t.year}"
    time_human = t.strftime("%H:%M:%S")
    if tz_name:
        time_human = f"{time_human} {tz_name}"
    return f"ISO:  {iso}\nDate: {date_human}\nTime: {time_human}"
