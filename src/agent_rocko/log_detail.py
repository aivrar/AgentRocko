"""Source341a (baby step 6, last package): the log detail level. "full", the default, adds one row to AR's operation
log per tool use and per model turn of a CLI job or a model's tool loop, so AR and an auditor can follow a task from
the log alone; "normal" writes none of these rows. The person sets it in Settings (log_detail); it is exported at
start as AR_LOG_DETAIL and read here, and a save in this process sets it again (harness_settings_live), so a change
applies without a restart and no row reads a setting.

A row carries typed facts only: a tool's name, a typed outcome, an exit code, durations, sizes, counts and IDs. Never
a step label, command, path, tool input or result, model text, stderr or a file name the CLI made: those stay in the
job's records. A name, ID or word is kept whole or not at all (fix S1): only a value that already matches its pattern
in full is written; anything else is withheld, and the row says which fields were (a tool's name: tool "unknown" and
name_withheld true; any other field: its name in `withheld`; Source345a: a correlation ID, as correlation.<key>). Rows are never durable (no caller waits for a disk
sync) and go through model_call_watch.record_step. A row can never fail, block beyond the log's own write, or change
the thing it describes: every function here swallows every error and returns None."""
from __future__ import annotations

import os
import re

from .operation_debug_log import TASK_ID_KINDS, TASK_ID_QUALIFIERS

LEVELS = ("normal", "full")
DEFAULT_LEVEL = "full"  # The user: "the more details the better".
NAME_CHARACTERS = 64
WORD_CHARACTERS = 48
ID_CHARACTERS = 512  # AR's own task IDs in a row's correlation: the log's own task-ID length.
_NAME = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_MODEL = re.compile(r"[A-Za-z0-9._:/@-]{1,64}")
_WORD = re.compile(r"[A-Za-z0-9_.-]{1,48}")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,512}")
# Source345a: AR's own IDs may be parts joined by "/" (tool/model-tool-call-..., resource/model/req-1,
# worker/req-1/verify): a first part that is a plain word (letters, digits, "_" and "-": no dot, no colon), then parts
# of ID characters, none empty, "." or "..". An absolute, home, dot, Windows or UNC path never matches; a relative path
# whose first folder is a plain word does (src/agent_rocko/cli.py), since its shape is an AR ID's.
_PARTS_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}(?:/(?!\.\.?(?:/|$))[A-Za-z0-9._:-]+)+")


def level_from_environment() -> str:
    value = os.environ.get("AR_LOG_DETAIL", "").strip().lower()
    return value if value in LEVELS else DEFAULT_LEVEL


LEVEL = level_from_environment()  # The start value; a saved change replaces it (_saved_level, below).
FULL = LEVEL == "full"


def _saved_level() -> None:
    """After a save in this process: LEVEL and FULL follow the saved level (a start-up override still wins)."""
    global LEVEL, FULL
    from .harness_settings_live import live_env
    value = (live_env("AR_LOG_DETAIL", "log_detail") or "").strip().lower()
    LEVEL = value if value in LEVELS else DEFAULT_LEVEL
    FULL = LEVEL == "full"


def _follow_saves() -> None:
    from .harness_settings_live import on_change
    on_change(_saved_level, ("log_detail",))


_follow_saves()


def _whole(value, pattern, longest: int) -> str | None:
    """The value itself when it is a string that matches the pattern in full, else None. The length is checked
    first, so a long value costs no pattern work."""
    if type(value) is not str or not 1 <= len(value) <= longest:
        return None
    return value if pattern.fullmatch(value) else None


def safe_name(value) -> str | None:
    """A tool's name or an ID, whole: ^[A-Za-z0-9._:-]{1,64}$."""
    return _whole(value, _NAME, NAME_CHARACTERS)


def model_name(value) -> str | None:
    """A model's name, whole: ^[A-Za-z0-9._:/@-]{1,64}$ ("vendor/model" kept)."""
    return _whole(value, _MODEL, NAME_CHARACTERS)


def word(value) -> str | None:
    """A typed word (status, finish reason, outcome, error code), whole: ^[A-Za-z0-9_.-]{1,48}$."""
    return _whole(value, _WORD, WORD_CHARACTERS)


def json_bytes(value) -> int | None:
    """The size of a value as compact JSON (UTF-8), its size only; None when it cannot be measured."""
    try:
        import json
        from collections.abc import Mapping

        def plain(item):  # A read-only mapping (the model's call arguments) is measured as the JSON object it is.
            if isinstance(item, Mapping):
                return dict(item)
            if isinstance(item, (set, frozenset)):
                return sorted(item, key=str)
            return str(item)
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                              default=plain).encode("utf-8", "surrogatepass"))
    except Exception:
        return None


def _number(value):
    """An int or float (not bool) as it is, anything else None."""
    return value if type(value) in (int, float) else None


def _ms(value):
    return None if _number(value) is None else round(float(value), 3)


def task_id(value) -> str | None:
    """Source345a: one of AR's task IDs, whole: ^[A-Za-z0-9._:-]{1,512}$, or parts joined by "/" (_PARTS_ID)."""
    return _whole(value, _ID, ID_CHARACTERS) or _whole(value, _PARTS_ID, ID_CHARACTERS)


_OWN_KEYS = frozenset(TASK_ID_KINDS + TASK_ID_QUALIFIERS)


def _ids(correlation, details: dict | None = None) -> dict:
    """A row's correlation, each ID kept whole or left out. Source345a: an ID left out is named in the details'
    `withheld` when details are given: as correlation.<key> when the key is one of AR's own correlation keys
    (TASK_ID_KINDS and TASK_ID_QUALIFIERS), else as plain correlation (fix Z3: a key is caller text too)."""
    kept, withheld = {}, []
    for key, value in (correlation or {}).items():
        if value is None:
            continue
        if type(key) is str and task_id(value) is not None:
            kept[key] = value
        else:
            withheld.append("correlation." + key if key in _OWN_KEYS else "correlation")
    if withheld and details is not None:
        details["withheld"] = [*details.get("withheld", ()), *dict.fromkeys(withheld)]
    return kept


def _texts(details: dict, given: dict) -> dict:
    """Each given name/word field kept whole or withheld; `withheld` names the fields that were given and not
    kept."""
    withheld = []
    for field, (value, check) in given.items():
        if value is None:
            continue
        kept = check(value)
        if kept is None:
            withheld.append(field)
        else:
            details[field] = kept
    if withheld:
        details["withheld"] = withheld
    return details


def _write(event_type: str, message: str, details: dict, outcome: str, correlation, component: str,
           provider_id) -> None:
    from .model_call_watch import record_step
    ids = _ids(correlation, details)  # Source345a: first, so an ID left out is named in the row.
    record_step(event_type, message, safe_name(provider_id),
                {key: value for key, value in details.items() if value is not None}, outcome,
                correlation=ids, component=component, durable=False)


def tool_row(event_type: str, *, tool, outcome, component: str, index=None, duration_ms=None, exit_code=None,
             status=None, is_error=None, error_code=None, turn=None, argument_bytes=None, result_bytes=None,
             replayed=None, mcp_tool=None, job_root=None, tool_call_id=None, correlation=None,
             provider_id=None, name_withheld=None, passed_on=None, passed_on_kind=None) -> None:
    """One tool use (cli_job.tool or harness.model_tools.tool), at full only. `name_withheld`: the caller already
    withheld the name it was given (a job's started tool). `passed_on` (STEP1-D, D1): the inner row's code when AR's
    tool server already wrote that call's row: the row then carries log_failure.passed_on_fields and is not counted."""
    if not FULL:
        return
    try:
        name = safe_name(tool)
        withheld = name_withheld is True or (name is None and tool is not None)
        details = {"tool": name or "unknown", "name_withheld": True if withheld else None,
                   "index": _number(index), "turn": _number(turn), "duration_ms": _ms(duration_ms),
                   "exit_code": exit_code if type(exit_code) is int else None,
                   "is_error": is_error if type(is_error) is bool else None,
                   "argument_bytes": _number(argument_bytes), "result_bytes": _number(result_bytes),
                   "replayed": replayed if type(replayed) is bool else None}
        _texts(details, {"mcp_tool": (mcp_tool, safe_name), "status": (status, word),
                         "error_code": (error_code, word), "job_root": (job_root, safe_name),
                         "tool_call_id": (tool_call_id, safe_name)})
        if passed_on is not None and word(passed_on) is not None:
            from .log_failure import passed_on_fields
            details.update(passed_on_fields(word(passed_on), word(passed_on_kind)))  # F10: the counted row's kind
        _write(event_type, "A tool use (log detail: full)", details, word(outcome) or "observed", correlation,
               component, provider_id)
    except Exception:
        pass


TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
              "cached_input_tokens", "reasoning_output_tokens", "prompt_tokens", "completion_tokens",
              "total_tokens", "cached_prompt_tokens", "reasoning_tokens")


def tokens(usage) -> dict:
    """The token counts of a usage report: the known keys only, non-negative whole numbers only."""
    if not isinstance(usage, dict):
        return {}
    return {key: usage[key] for key in TOKEN_KEYS if type(usage.get(key)) is int and usage[key] >= 0}


def turn_row(event_type: str, *, turn, component: str, usage=None, latency_ms=None, stream_ms=None,
             first_token_ms=None, finish_reason=None, model=None, tool_call_count=None, request_bytes=None,
             response_bytes=None, stream_event_count=None, nested=None, job_root=None, outcome="completed",
             correlation=None, provider_id=None) -> None:
    """One model turn (cli_job.turn or harness.model_tools.turn), at full only. `latency_ms`: a model call's own
    latency (the model loop); `stream_ms`: a response's time from its first stream event to its last (a Claude job)."""
    if not FULL:
        return
    try:
        details = {"turn": _number(turn), **tokens(usage), "latency_ms": _ms(latency_ms), "stream_ms": _ms(stream_ms),
                   "first_output_ms": _ms(first_token_ms), "tool_call_count": _number(tool_call_count),
                   "request_bytes": _number(request_bytes), "response_bytes": _number(response_bytes),
                   "stream_event_count": _number(stream_event_count),
                   "nested": nested if type(nested) is bool else None}
        _texts(details, {"finish_reason": (finish_reason, word), "model": (model, model_name),
                         "job_root": (job_root, safe_name)})
        _write(event_type, "A model turn (log detail: full)", details, word(outcome) or "completed", correlation,
               component, provider_id)
    except Exception:
        pass
