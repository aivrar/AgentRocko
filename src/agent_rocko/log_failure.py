"""One standard for a failure in AR's operation log (Step 1, Records, slice 2).

`failure_of(row)` reads one log row (as the log writes it, already sanitised) and returns None, or the row's failure
as {kind, code, words, facts}. Every field is lifted from the row itself: no text is made up, nothing outside the row is
read, and the row is never changed. The log's writer stamps the result on the row as its top-level `failure` block, so
the page and Rocko's log query read one shape for every failure.

- kind: one of FAILURE_KINDS.
- code: the row's own fixed reason code (CODE_KEYS, in order), else the error class, else "unstated".
- words: the caller's declared words, the first usable value from WORDS_KEYS, the message from the selected error block
  (or failure_detail when there is no usable block), the first usable value from FALLBACK_WORDS_KEYS, or the row's
  message, in that order. If none is usable, the value is None.
- facts: typed values only, when the row has them: http_status, returncode, signal, limit, stopped_by, attempts.

A row is a failure when its outcome is in FAILURE_OUTCOMES, its level is in FAILURE_LEVELS, its top-level details
carry a non-empty error code (ERROR_CODE_KEYS: writers that put the code in the outcome or log at INFO), the last word
of its event type is a failure word (FAILURE_EVENT_WORDS; "stopped" only when the row also names a stop reason), or its
caller declared one with failure_fields(). A cancel, an unanswered card or a card left pending is not a failure by the
word alone (a person's Stop, a call counted for quota); a row that declares a failure still is one. Slice 6: nor is
a row whose kind (below) comes out "cancelled" unless its writer declared the failure (failure_fields): a "rejected"
request cut by a restart is a cancel, not a failure.
The kind, first match wins: the caller's declared kind; a connection-failure kind the row carries (FAILURE_KIND_KINDS);
the code (EXACT_CODE_KINDS, then CODE_KINDS); the error class, then the class inside an error block (CLASS_KINDS,
CLASS_PATTERN_KINDS); the stop reason (as a code); the event type
(EVENT_KINDS); the facts (an HTTP 429 or 5xx is the provider, a signal or a non-zero exit is the process); the outcome
(OUTCOME_KINDS); else "unknown". Everything is a table; nothing is special to one caller or one model.

This module is pure: no I/O and no import of AR's other modules. It runs on every failure row the log writes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

FAILURE_KINDS = ("network", "provider", "clock", "process", "input", "permission", "resource", "internal",
                 "cancelled", "unknown")

# The outcome words the log really uses for a failure (Step 1 look of the live log, 2026-11-20), each with the kind it
# means when nothing more specific is on the row (None: the outcome alone does not say). Review 2: cancelled, canceled,
# not_answered and left_pending are not failures by the word alone.
OUTCOME_KINDS = {
    "failed": None, "error": None, "rejected": None, "refused": None, "blocked": None, "denied": "permission",
    "timeout": "clock", "timed_out": "clock", "cut_short": "clock",
    "plan_invalid": "input", "invalid": "input", "needs_full_auto": "permission",
    "context_budget_exhausted": "resource", "provider_server_error": "provider", "provider_failed": "provider",
    "provider_account_unavailable": "provider", "provider_rate_limited": "provider",
    "provider_unavailable": None, "not_started": None,
}
FAILURE_OUTCOMES = frozenset(OUTCOME_KINDS)
FAILURE_LEVELS = frozenset({"ERROR", "CRITICAL"})

# Review 1: the last word of an event type (split on "." and "_") that makes the row a failure; "stopped" only with a
# stop reason on the row. And the top-level detail keys whose non-empty code makes the row a failure.
FAILURE_EVENT_WORDS = frozenset({"failed", "failure", "error", "timeout", "refused", "rejected"})
STOP_EVENT_WORDS = frozenset({"stopped"})
ERROR_CODE_KEYS = ("error_code", "failure_code")
# Event types whose name says the kind. A key ending in "." is a prefix; the longest matching key wins.
EVENT_KINDS = {
    "native_cli.timeout": "clock",
    "ui.request.": "input",
}

# Keys a writer puts its fixed reason code under, in the order they are trusted (searched top level first, then
# nested dicts and lists, a few levels deep).
CODE_KEYS = ("error_code", "failure_code", "stop_code", "code", "reason", "why", "cleanup_failure_code",
             "primary_failure_code", "assistant_error", "terminal_reason")
# Keys that hold an error class name.
CLASS_KEYS = ("error_type", "exception_type", "cause_type", "error_class")
# Keys holding an error block {"type", "message"} (the log's own exception() and its error sanitising).
ERROR_BLOCK_KEYS = ("exception", "primary_failure")
# Keys whose value is a JSON text of {"type", "message"} (activity_detail of an error).
DETAIL_JSON_KEYS = ("failure_detail",)
# Keys that hold the row's own plain words for the failure.
WORDS_KEYS = ("error_message", "exception_message", "failure_message", "sdk_reason", "detail")
# Keys whose diagnostics are used when the ordinary words and error message are absent.
FALLBACK_WORDS_KEYS = ("worker_error_tail",)
# Keys of a connection-failure kind (cli_job_watch's closed set), and what each means here.
FAILURE_KIND_KEYS = ("failure_kind",)
FAILURE_KIND_KINDS = {
    "no_response": "network", "connection_reset": "network", "connection_refused": "network",
    "connection_timeout": "network", "dns": "network", "tls": "network",
    "timeout": "clock", "http_status": "provider", "auth": "provider", "usage_limit": "provider",
    "rate_limit": "provider", "cli_exit": "process", "other": None,
}
HTTP_STATUS_KEYS = ("http_status", "api_error_http_status", "status_code", "upstream_status")
# Review 4: a bare "status" is an HTTP status only at the top level of these events (a key ending in "." is a prefix).
STATUS_IS_HTTP_EVENTS = ("ui.request.",)
RETURNCODE_KEYS = ("returncode", "return_code", "exit_code", "exit_status")
SIGNAL_KEYS = ("signal", "signal_number")
LIMIT_KEYS = ("limit", "which_limit", "limit_name")
STOPPED_BY_KEYS = ("stopped_by",)
ATTEMPTS_KEYS = ("attempts",)
FACT_NAMES = ("http_status", "returncode", "signal", "limit", "stopped_by", "attempts")

# Codes whose words do not say the kind on their own (None) or say it exactly; checked before CODE_KINDS.
EXACT_CODE_KINDS = {
    "provider_unavailable": None,  # The CLI's connection retries ran out: which failure it was is in failure_kind.
    "provider_failed": "provider",
    "invalid_response": "provider",  # Review 4: the model's answer was wrong, not AR's input.
    "unstated": None,
    # STEP1-C (C2): a person's decision on an approval card (declined, not answered, superseded by a new message) is no
    # failure; the same set as mediated_tool_contracts.APPROVAL_LAPSE_CODES. A card that could not be asked, or a
    # decline that failed, has another code and stays a failure.
    "approval_declined": "cancelled", "approval_not_answered": "cancelled", "approval_superseded": "cancelled",
    # Local UI session/auth rejections (HTTP 401/403): auth/session permission, never a "clock" timeout.
    "ui.session_expired": "permission", "ui.session_required": "permission", "ui.csrf_required": "permission",
    "session_expired": "permission",
}


def _whole(*words: str) -> str:
    """A pattern for whole words of a code, where "_", ".", ":" and "-" separate words."""
    return r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])"


# A code's kind, by pattern (first match wins; the exact codes come first). Codes are the writers' own fixed words.
# Review 4: permission before provider; whole words for auth and expired; "exhausted" alone is no resource word; the
# network words name the connection. Slice 6: "cancelled" only when the code says the thing WAS cancelled (the whole
# word cancelled or canceled); a code that only names a cancel (cancellation_refused, cancel_cleanup_failed,
# unknown_cancel_action) is a cancel that did not work and is classified by its other words, else "unknown".
CODE_KINDS = (
    (re.compile(_whole("cancelled", "canceled")), "cancelled"),
    # CLI51: a workflow stop the caller asked for again with nothing new (orchestrators.manage no_progress_followup,
    # repeated_target) is the caller's input, not a clock; checked before "no_progress" (a real job watchdog) below.
    (re.compile(_whole("no_progress_followup", "repeated_target")), "input"),
    # Session expiry (e.g. ui.session_expired, HTTP 401) is an auth/session rejection, not a clock timeout; checked
    # before the generic "expired" clock pattern below while keeping approval_expired / real timeouts as "clock".
    (re.compile(_whole("session_expired")), "permission"),
    (re.compile(r"timeout|timed_out|deadline|too_long|no_progress|nothing_new|quiet|ceiling|looping|stall|"
                + _whole("expired", "time_up")), "clock"),
    (re.compile(r"context_budget|context_full|context_length|no_room|memory|vram|oom|disk_full|no_space|capacity|"
                r"saturat|admission|lease_unavailable|busy|too_large|candidate_limit_reached"), "resource"),
    (re.compile(r"permission|denied|forbidden|not_allowed|needs_card|needs_full_auto|approval|revoked|unauthorized|"
                r"outside_policy|not_permitted"), "permission"),
    (re.compile(r"rate_limit|quota|usage_limit|account|signed_out|billing|server_error|overloaded|"
                r"model_not_found|model_unavailable|provider|api_error|upstream|"
                + _whole("auth", "authentication")), "provider"),
    (re.compile(r"transport|connection_refused|connection_reset|connection_timeout|network|dns|name_resolution|tls|"
                r"ssl|unreachable|no_response|never_connected|socket"), "network"),
    (re.compile(r"exit|signal|killed|crash|died|process|spawn|not_started"), "process"),
    (re.compile(r"invalid|malformed|schema|parse|missing|not_found|unknown_|bad_|unsupported|too_many|empty|"
                r"conflict|mismatch"), "input"),
)
# An error class's kind: exact names, then patterns.
CLASS_KINDS = {
    "TimeoutError": "clock", "ConnectionError": "network", "ConnectionResetError": "network",
    "ConnectionRefusedError": "network", "ConnectionAbortedError": "network", "BrokenPipeError": "network",
    "SSLError": "network", "gaierror": "network", "URLError": "network", "HTTPException": "network",
    "PermissionError": "permission", "MemoryError": "resource", "ValueError": "input", "TypeError": "internal",
    "KeyError": "internal", "JSONDecodeError": "input", "FileNotFoundError": "internal", "CancelledError": "cancelled",
    "KeyboardInterrupt": "cancelled", "ChildProcessError": "process", "CalledProcessError": "process",
    "RuntimeError": "internal", "AssertionError": "internal", "AttributeError": "internal",
    "NotImplementedError": "internal",
}
CLASS_PATTERN_KINDS = (  # Slice 6: only a class whose name ends in Cancelled or CancelledError is a cancel.
    (re.compile(r"(?:Cancelled|CancelledError)$"), "cancelled"),
    (re.compile(r"Timeout|Deadline"), "clock"),
    (re.compile(r"Permission|Denied|Approval"), "permission"),
    (re.compile(r"Connection|Transport|Network"), "network"),
    (re.compile(r"Budget|Admission|Capacity|Lease"), "resource"),
)

# STEP1-D (D1): a row that only passes on a failure the layer below has already written (the same call, its row in hand)
# says so with this marker; it keeps that row's code and kind as plain details (passed_on_fields) and is not counted.
PASSED_ON_KEY = "failure_passed_on"
# STEP1-D (D5): the words a fact is shown with, the same as the page's (operations-view-model.js factsText).
FACT_WORDS = {"http_status": "HTTP status", "returncode": "exit code", "signal": "signal", "limit": "limit",
              "stopped_by": "stopped by", "attempts": "attempts"}
LINE_SEPARATOR = " · "
# STEP1-D (F5): the page's words for counts that may be short (work-operations-workspaces.js, the failures view).
NOT_COMPLETE_WORDS = "Not complete: the search was cut short, so the true counts may be higher."

MAX_CODE_CHARS = 128
MAX_WORDS_CHARS = 400
MAX_DETAIL_JSON_CHARS = 16384
_SEARCH_DEPTH = 3
_SEARCH_ITEMS = 32
_WANTED = frozenset(CODE_KEYS + CLASS_KEYS + ERROR_BLOCK_KEYS + DETAIL_JSON_KEYS + WORDS_KEYS + FALLBACK_WORDS_KEYS
                    + FAILURE_KIND_KEYS + HTTP_STATUS_KEYS + RETURNCODE_KEYS + SIGNAL_KEYS + LIMIT_KEYS
                    + STOPPED_BY_KEYS + ATTEMPTS_KEYS)
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:\-]{0,127}")
_CLASS = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,127}")
_SIGNAL_NAME = re.compile(r"SIG[A-Z0-9]{2,10}")


def _index(details) -> dict:
    """{key: [values]} for the wanted keys, top level first, then nested dicts/lists (breadth first, bounded)."""
    found: dict = {}
    level = [details]
    for _ in range(_SEARCH_DEPTH + 1):
        nested = []
        for item in level:
            if isinstance(item, Mapping):
                for count, (key, value) in enumerate(item.items()):
                    if count >= _SEARCH_ITEMS:
                        break
                    if key in _WANTED:
                        found.setdefault(key, []).append(value)
                    if isinstance(value, (Mapping, list)):
                        nested.append(value)
            elif isinstance(item, list):
                nested.extend(value for value in item[:_SEARCH_ITEMS] if isinstance(value, (Mapping, list)))
        if not nested:
            break
        level = nested
    return found


def _first(index, keys, accept):
    """The first value under one of `keys` (in key order, nearest first) that `accept` keeps."""
    for key in keys:
        for value in index.get(key, ()):
            kept = accept(value)
            if kept is not None:
                return kept
    return None


def _code_value(value):
    if isinstance(value, str):
        value = value.strip()
        if _CODE.fullmatch(value) and value.lower() not in ("none", "null"):
            return value[:MAX_CODE_CHARS]
    return None


def _class_value(value):
    return value if isinstance(value, str) and _CLASS.fullmatch(value) else None


def _words_value(value):
    if isinstance(value, str) and value.strip() and value.strip() != "[REDACTED]":
        text = " ".join(value.split())
        return text if len(text) <= MAX_WORDS_CHARS else text[:MAX_WORDS_CHARS] + "..."
    return None


def _int_value(low, high):
    return lambda value: value if type(value) is int and low <= value <= high else None


def _signal_value(value):
    if type(value) is int and 0 < value < 128:
        return value
    return value if isinstance(value, str) and _SIGNAL_NAME.fullmatch(value) else None


_FACT_CHECKS = {"http_status": _int_value(100, 599), "returncode": _int_value(-255, 255), "signal": _signal_value,
                "limit": _code_value, "stopped_by": _code_value, "attempts": _int_value(0, 1_000_000)}


def _error_block(index) -> dict:
    """The first {"type", "message"} error the row holds: an error block, else a failure_detail JSON text."""
    for key in ERROR_BLOCK_KEYS:
        for value in index.get(key, ()):
            if isinstance(value, Mapping) and (_class_value(value.get("type")) or _words_value(value.get("message"))):
                return {"type": value.get("type"), "message": value.get("message")}
    for key in DETAIL_JSON_KEYS:
        for value in index.get(key, ()):
            if isinstance(value, str) and value.lstrip().startswith("{") and len(value) <= MAX_DETAIL_JSON_CHARS:
                try:
                    parsed = json.loads(value)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    return {"type": parsed.get("type"), "message": parsed.get("message")}
    return {}


def _declared(details) -> dict:
    """A failure block the caller passed (failure_fields), or {}."""
    block = details.get("failure") if isinstance(details, Mapping) else None
    if isinstance(block, Mapping) and block.get("kind") in FAILURE_KINDS:
        return dict(block)
    return {}


def _event_word(event_type) -> str | None:
    """The last word of an event type: "native_cli.retention_failed" -> "failed"."""
    if not isinstance(event_type, str) or not event_type:
        return None
    return re.split(r"[._]", event_type)[-1].lower()


def is_failure(row) -> bool:
    """True when failure_of(row) finds a failure (a cancel the writer did not declare is none)."""
    return failure_of(row) is not None


def _looks_failed(row) -> bool:
    """The row's outcome, level, error code, event word or a declared block says failure (before the cancel rule)."""
    if not isinstance(row, Mapping):
        return False
    details = row.get("details") if isinstance(row.get("details"), Mapping) else {}
    word = _event_word(row.get("event_type"))
    return (row.get("outcome") in FAILURE_OUTCOMES or str(row.get("level") or "").upper() in FAILURE_LEVELS
            or any(_code_value(details.get(key)) is not None for key in ERROR_CODE_KEYS)
            or word in FAILURE_EVENT_WORDS
            or (word in STOP_EVENT_WORDS and _code_value(details.get("stopped_by")) is not None)
            or bool(_declared(details)))


def _event_kind(event_type):
    if not isinstance(event_type, str):
        return None
    for key in sorted(EVENT_KINDS, key=len, reverse=True):
        if event_type == key or (key.endswith(".") and event_type.startswith(key)):
            return EVENT_KINDS[key]
    return None


def code_kind(code):
    """The kind a fixed reason code says, or None."""
    if not isinstance(code, str):
        return None
    lowered = code.lower()
    if lowered in EXACT_CODE_KINDS:
        return EXACT_CODE_KINDS[lowered]
    for pattern, kind in CODE_KINDS:
        if pattern.search(lowered):
            return kind
    return None


def class_kind(name):
    """The kind an error class name says, or None."""
    if not isinstance(name, str):
        return None
    short = name.rsplit(".", 1)[-1]
    if short in CLASS_KINDS:
        return CLASS_KINDS[short]
    for pattern, kind in CLASS_PATTERN_KINDS:
        if pattern.search(short):
            return kind
    return None


def failure_of(row) -> dict | None:
    """None, or the row's failure as {kind, code, words, facts} (see the module text)."""
    if not _looks_failed(row):
        return None
    details = row.get("details") if isinstance(row.get("details"), Mapping) else {}
    if details.get(PASSED_ON_KEY) is True:
        return None  # STEP1-D (D1): counted once, on the row of the layer below that holds the reason.
    declared = _declared(details)
    index = _index(details)
    error = _error_block(index)

    facts = {}
    status = _first(index, HTTP_STATUS_KEYS, _int_value(100, 599))
    event_type = row.get("event_type") if isinstance(row.get("event_type"), str) else ""
    if status is None and any(event_type.startswith(prefix) for prefix in STATUS_IS_HTTP_EVENTS):
        status = _int_value(100, 599)(details.get("status"))
    returncode = _first(index, RETURNCODE_KEYS, _int_value(-255, 255))
    signal = _first(index, SIGNAL_KEYS, _signal_value)
    for name, value in (("http_status", status), ("returncode", returncode), ("signal", signal),
                        ("limit", _first(index, LIMIT_KEYS, _code_value)),
                        ("stopped_by", _first(index, STOPPED_BY_KEYS, _code_value)),
                        ("attempts", _first(index, ATTEMPTS_KEYS, _int_value(0, 1_000_000)))):
        if value is not None:
            facts[name] = value
    if isinstance(declared.get("facts"), Mapping):
        for name in FACT_NAMES:
            value = _FACT_CHECKS[name](declared["facts"].get(name))
            if value is not None:
                facts[name] = value
    if "signal" not in facts and isinstance(facts.get("returncode"), int) and facts["returncode"] < 0:
        facts["signal"] = -facts["returncode"]
    status, returncode, signal = facts.get("http_status"), facts.get("returncode"), facts.get("signal")

    code = _code_value(declared.get("code")) or _first(index, CODE_KEYS, _code_value)
    if code == "unstated":
        code = None
    error_class = (_class_value(declared.get("error_class")) or _first(index, CLASS_KEYS, _class_value)
                   or _class_value(error.get("type")))
    words = (_words_value(declared.get("words")) or _first(index, WORDS_KEYS, _words_value)
             or _words_value(error.get("message")) or _first(index, FALLBACK_WORDS_KEYS, _words_value)
             or _words_value(row.get("message")))
    failure_kind = _first(index, FAILURE_KIND_KEYS, lambda value: value if value in FAILURE_KIND_KINDS else None)

    kind = declared.get("kind") if declared.get("kind") not in (None, "unknown") else None
    kind = (kind or FAILURE_KIND_KINDS.get(failure_kind) or code_kind(code) or class_kind(error_class)
            or class_kind(_class_value(error.get("type"))) or code_kind(facts.get("stopped_by")))
    if kind is None and event_type.startswith("ui.request.") and status in (401, 403):
        kind = "permission"
    kind = kind or _event_kind(row.get("event_type"))
    if kind is None:
        if status is not None and (status == 429 or status >= 500):
            kind = "provider"
        elif status in (401, 403):
            kind = "permission"
        elif signal is not None or (returncode is not None and returncode != 0):
            kind = "process"
    kind = kind or OUTCOME_KINDS.get(row.get("outcome")) or "unknown"
    if kind == "cancelled" and not declared:
        return None  # Slice 6: a cancel is not a failure unless its writer declares one.
    return {"kind": kind, "code": code or error_class or "unstated", "words": words, "facts": facts}


def failure_fields(error: BaseException | None = None, *, kind: str | None = None, code: str | None = None,
                   words: str | None = None, http_status: int | None = None, returncode: int | None = None,
                   signal: int | str | None = None, limit: str | None = None, stopped_by: str | None = None,
                   attempts: int | None = None) -> dict:
    """The details a caller adds to a failure row, in one line: `details={..., **failure_fields(error, kind=...)}`.
    Returns {"failure": {...}}: the kind (one of FAILURE_KINDS, else read from the code or the error class), the code
    (else the error's own `code` attribute, else its class), the words (else the error's text; the log's writer
    sanitises it with the rest of the details) and the facts given. It never raises."""
    try:
        error_class = type(error).__name__ if error is not None else None
        code = code if isinstance(code, str) and code else None
        if code is None and error is not None and isinstance(getattr(error, "code", None), str):
            code = error.code
        if words is None and error is not None:
            words = str(error)
        if kind not in FAILURE_KINDS:
            kind = code_kind(code) or class_kind(error_class) or "unknown"
        facts = {name: value for name, value in zip(FACT_NAMES, (http_status, returncode, signal, limit, stopped_by,
                                                                 attempts)) if value is not None}
        block = {"kind": kind, "code": code or error_class or "unstated", "facts": facts}
        if error_class is not None:
            block["error_class"] = error_class
        if isinstance(words, str) and words.strip():
            block["words"] = words[:MAX_WORDS_CHARS]
        return {"failure": block}
    except Exception:
        return {"failure": {"kind": "unknown", "code": "unstated", "facts": {}}}


def passed_on_fields(code: str | None, kind: str | None = None) -> dict:
    """STEP1-D (D1): the details of a row that passes on a failure the layer below has ALREADY written (the same call,
    its receipt in hand): the marker and that row's code and kind as plain details, so the row reads true in the
    records view and is not counted again. Only for a writer that KNOWS the inner row was written; else it counts."""
    code = code if isinstance(code, str) and code else None
    if kind not in FAILURE_KINDS:
        kind = code_kind(code) or "unknown"
    return {PASSED_ON_KEY: True, "passed_on_code": code or "unstated", "passed_on_kind": kind}


def failure_line(failure) -> str | None:
    """STEP1-D (D5): one ready plain line for a failure {kind, code, words, facts}: the kind, the code, the words and
    the facts as the page words them, joined with a middle dot. None when there is nothing to say; it never raises."""
    try:
        if not isinstance(failure, Mapping):
            return None
        facts = failure.get("facts") if isinstance(failure.get("facts"), Mapping) else {}
        fact_text = ", ".join(f"{FACT_WORDS[name]} {facts[name]}" for name in FACT_NAMES if facts.get(name) is not None)
        parts = [str(failure.get(key)).strip() for key in ("kind", "code", "words")
                 if isinstance(failure.get(key), str) and failure.get(key).strip()]
        if fact_text:
            parts.append(fact_text)
        return LINE_SEPARATOR.join(parts)[:MAX_WORDS_CHARS + 200] if parts else None
    except Exception:
        return None


def failure_summary(counts, cut: bool = False) -> str | None:
    """STEP1-D (D5): the failures' counts by kind in one plain sentence ("13 failures: input 9, unknown 4."), from a
    counts block {total, by_kind: [[kind, n], ...] or {kind: n}}; with `cut` (F5) it adds the page's own words that the
    counts may be higher (NOT_COMPLETE_WORDS). None when it can't be read; it never raises."""
    try:
        total = counts.get("total") if isinstance(counts, Mapping) else None
        if type(total) is not int or total < 0:
            return None
        by_kind = counts.get("by_kind")
        pairs = list(by_kind.items()) if isinstance(by_kind, Mapping) else [
            (item[0], item[1]) for item in by_kind or () if isinstance(item, (list, tuple)) and len(item) == 2]
        if isinstance(by_kind, list) and by_kind and isinstance(by_kind[0], Mapping):
            pairs = [(item.get("name", item.get("kind")), item.get("count")) for item in by_kind]
        named = ", ".join(f"{kind} {n}" for kind, n in pairs if isinstance(kind, str) and type(n) is int)
        noun = "failure" if total == 1 else "failures"
        return f"{total} {noun}" + (f": {named}." if named else ".") + (" " + NOT_COMPLETE_WORDS if cut else "")
    except Exception:
        return None
