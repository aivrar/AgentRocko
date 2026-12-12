"""Product-readable binding over the single durable operation debug log.

The operation log remains the sole writer and rotation authority.  This module
only provides bounded, authenticated application-service reads and streams of
records that were already sanitized before they reached durable storage.

Source340a (baby step 6, build 2): logs.read searches. Filters (time span, words in the message, level, component,
outcome, event type or its prefix, a task ID of any kind followed through its ties), the read log as well as the main
log, an action that lists the event types present with their counts, and other stores read on demand by a task's
keys (never copied anywhere). It answers from the search index when that has read every log file, and otherwise by
today's scan of the files. Every answer says what was searched: the stores, the time really covered, index or scan,
and whether rows were cut by the limit, so "0 rows" is never confused with "not searched".

lf1 (Step 1, Records, slice 3): every action applies every filter it is given, or refuses it by name; nothing asked is
ignored. `failed` finds failures (log_failure: the row's stamped block, else derived from the row, so old rows and
guardian rows answer too), whatever their outcome word; `failure_kind` and `failure_code` narrow them; `contains` also
reads a failure's code and words. The `failures` action counts the failures by kind, code, event type and component and
gives the newest of them with their failure blocks. `last_minutes` gives the span without nanoseconds.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import math
import os
import re
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .cli_job_fabric import _RUN_ROW_FIELDS, MAX_STATE_BYTES
from .log_detail import safe_name, task_id as _detail_id, word
from .log_failure import FAILURE_KINDS, NOT_COMPLETE_WORDS, failure_line, failure_summary
from .model_cancellation import cancellation_deadline_unix_ns
from .log_index import (CATCH_UP_WAIT_SECONDS, FAILURE_COUNTS, FAILURE_GROUPS, NO_VALUE, QUERY_BUDGET_SECONDS,
                        Budget, IndexTimeout, failure_text, fold, row_failure,
                        row_ids_and_links)
from .operation_debug_log import (
    _PROTECTED_CONTENT_KEYS,
    MAX_LOG_QUERY_RECORDS,
    OperationDebugLog,
    OperationDebugLogReadError,
    _replace_inline_credentials,
    is_sensitive_log_key,
)


DEFAULT_LOG_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_LOG_RESPONSE_BYTES = 12 * 1024 * 1024

# --- Source340a: what a search may name ------------------------------------------------------------------------------
LOG_STORES = ("main", "reads")  # AR's own log files; the search index covers both.
OTHER_STORES = ("event_store", "cli_jobs", "artifacts")  # Read on demand by a task's keys, never indexed.
# Source347a (baby step 7): the Windows guardian's own log (guardian-state/operations.jsonl, written by the guardian
# program). Searched only when a search names it; read-only: AR never writes, rotates, trims or indexes it.
GUARDIAN_STORE = "guardian"
STORE_NAMES = (*LOG_STORES, GUARDIAN_STORE)
GUARDIAN_MAX_BYTES = 16 * 1024 * 1024  # The newest part of the file read; older rows are said to be left out.
GUARDIAN_MAX_LINE_BYTES = 64 * 1024  # A longer line is skipped and counted (the log's own row bound).
ACTIONS = ("capabilities", "records", "event_types", "failures")  # lf1: failures
MAX_LAST_MINUTES = 366 * 24 * 60  # lf1: last_minutes, at most a year (the history days bound what is there).
DEFAULT_FAILURE_ROWS = 20  # lf1: the failures action's newest rows when no limit is given.
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
MAX_CONTAINS_CHARS = 256
MAX_OTHER_ROWS = 200  # Per other store, per search.
MAX_WORKFLOWS_FOLLOWED = 8  # Workflows whose delivery root and event-store journal a search follows.
MAX_OPERATIONS_READ = 32
MAX_CLI_JOB_AREAS = 1024
SCAN_TIME_MARGIN_NS = 500_000_000  # A scan stops this long before the request's deadline, to answer with what it has.
# Source342a (X3): room kept for the host's own fields around a reply (request ID, capability, ok, status).
TOOL_ENVELOPE_BYTES = 1024
MAX_CORRELATION_KEYS = 8  # Fix Y6: a correlation filter's keys, each value one ID (the task_id rule) or a whole number.
_STUB_FIELDS = ("event_id", "event_type", "occurred_at", "occurred_at_ns", "level", "component",
                "failure")  # lf1 (fix 5): a row too large keeps its reason (the block is bounded).
_FILTER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,191}$")
# A value another store may give a search: a number, a boolean, or a short identifier with no spaces (or a short list
# of those). Free text of any kind (a message, a prompt, a reply, a path with spaces) can't pass, whatever its key.
_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+=-]{0,255}$")

# The one list of what each other store gives a search. Nothing outside it is read into a result.
ON_DEMAND_FIELDS: Mapping[str, Mapping[str, tuple[str, ...]]] = {
    # harness_event_store: the event's own typed fields, and these payload keys only (never the payload as a whole).
    "event_store": {
        "event": ("event_type", "occurred_at_ns", "stream_id", "stream_kind", "sequence", "operation_id"),
        "payload": ("workflow_id", "workload_id", "attempt", "round_index", "code", "error_code", "failure_code",
                    "process_exit", "returncode", "exit_code", "signal", "duration_ms", "elapsed_ms", "seconds",
                    "outcome", "status", "state"),
    },
    # cli-jobs run rows: the fields a run's own log row carries (cli_job_fabric._RUN_ROW_FIELDS), and its workflow.
    "cli_jobs": {"run": (*_RUN_ROW_FIELDS, "workflow")},
    # Product artifact references by owner: which artifact, whose, why, when. Never the artifact's content.
    "artifacts": {"reference": ("artifact_id", "owner_kind", "owner_id", "purpose", "created_at_ns")},
}


def _integer(
    value: Any,
    field: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if value is None:
        value = default
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ApplicationServiceError(
                "logs.invalid_request", f"{field} must be an integer"
            ) from exc
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "logs.invalid_request",
            f"{field} must be between {minimum} and {maximum}",
        )
    return value


def _bounded_records(
    records: tuple[dict[str, Any], ...], *, maximum_bytes: int
) -> tuple[tuple[dict[str, Any], ...], int]:
    """Retain the newest whole records that fit the response byte budget. Source342a: from the newest back without
    a gap, so the page is every matching row newer than its oldest (a row that does not fit ends the page). Fix Y4:
    a row too large for the page on its own is answered by its typed fields (_stub), and the page goes on."""

    selected_reversed: list[dict[str, Any]] = []
    used_bytes = 2  # JSON array brackets.
    for record in reversed(records):
        encoded_size = _size(record)
        if 2 + encoded_size > maximum_bytes:
            record = _stub(record, encoded_size)
            encoded_size = _size(record)
        delimiter_size = 1 if selected_reversed else 0
        if used_bytes + delimiter_size + encoded_size > maximum_bytes:
            break
        selected_reversed.append(record)
        used_bytes += delimiter_size + encoded_size
    selected_reversed.reverse()
    return tuple(selected_reversed), len(records) - len(selected_reversed)


def _size(value: Any) -> int:
    """A value's bytes as compact, sorted UTF-8 JSON: the measure the host's tool bound uses."""
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8"))


def _stub(record: Mapping[str, Any], size: int) -> dict[str, Any]:
    """Fix Y4: a row too large to show on its own: its typed fields only (each text at most 200 characters), with
    row_too_large and its size."""
    stub = {key: (record[key][:200] if isinstance(record[key], str) else record[key])
            for key in _STUB_FIELDS if key in record}
    stub.update(row_too_large=True, row_bytes=size)
    return stub


def _one_id(value: Any) -> bool:
    """One task ID: text of 1 to 512 characters with no control character."""
    return (isinstance(value, str) and 0 < len(value) <= 512
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def _bounded_correlation(correlation: Mapping[str, Any]) -> bool:
    """Fix Y6: at most MAX_CORRELATION_KEYS keys, each a name (the filters' rule), each value one ID or a whole
    number."""
    return len(correlation) <= MAX_CORRELATION_KEYS and all(
        isinstance(key, str) and _FILTER.fullmatch(key) is not None
        and (type(value) is int or _one_id(value)) for key, value in correlation.items())


def _fit_records(result: dict[str, Any], limit: int) -> int:
    """Source342a (X3): the oldest rows left out until the whole reply, with the host's own fields, fits `limit`.
    Returns how many were left out (counted in omitted_for_size; has_more is then true)."""
    budget = limit - TOOL_ENVELOPE_BYTES
    records = list(result["records"])
    sizes = [_size(record) for record in records]
    total = _size({**result, "records": []}) + sum(sizes) + max(0, len(sizes) - 1)
    if total > budget and result.get("other_stores"):  # The rows come first; other stores are asked again alone.
        result["other_stores"] = {"left_out": "too large for the model's tool result with these rows: ask again "
                                              "with include naming one store, or with a smaller limit"}
    base = _size({**result, "records": []})
    for position, record in enumerate(records):  # Fix Y4: a row that alone does not fit: its typed fields.
        if base + 2 + sizes[position] > budget:
            records[position] = _stub(record, sizes[position])
            sizes[position] = _size(records[position])
    total = base + sum(sizes) + max(0, len(sizes) - 1)
    dropped = 0
    while total > budget and dropped < len(records):
        total -= sizes[dropped] + (1 if len(records) - dropped > 1 else 0)
        dropped += 1
    result["records"] = records[dropped:]
    result["record_count"] = len(result["records"])
    if dropped:
        result["omitted_for_size"] += dropped
        result["has_more"] = True
        result["fitted_to_tool_bytes"] = limit
    return dropped


def _fit_failure_counts(result: dict[str, Any], limit: int) -> None:
    """lf1 (fix 7): the least counted names of the longest count lists left out (each list's more_ flag set) until the
    reply without its rows fits `limit`; the rows are then fitted by _fit_records."""
    budget = limit - TOOL_ENVELOPE_BYTES
    counts = result["failures"]
    while _size({**result, "records": []}) > budget:
        name = max((name for name, _ in FAILURE_COUNTS), key=lambda name: len(counts[name]))
        if not counts[name]:
            break
        counts[name] = dict(list(counts[name].items())[:-1])
        counts["more_" + name] = True
        result["fitted_to_tool_bytes"] = limit


def _fit_event_types(result: dict[str, Any], limit: int) -> None:
    """Source342a (X3): the least counted event types left out until the reply fits `limit` (the list is most
    counted first)."""
    budget = limit - TOOL_ENVELOPE_BYTES
    rows = result["event_types"]
    sizes = [_size(row) for row in rows]
    total = _size({**result, "event_types": [], "omitted_for_size": 0}) + sum(sizes) + max(0, len(sizes) - 1)
    kept = len(rows)
    while total > budget and kept:
        kept -= 1
        total -= sizes[kept] + (1 if kept else 0)
    result["omitted_for_size"] = len(rows) - kept
    if kept < len(rows):
        result["event_types"] = rows[:kept]
        result["type_count"] = kept
        result["has_more"] = True
        result["fitted_to_tool_bytes"] = limit


def _next_page(result: dict[str, Any], next_ns: int | None, known: bool) -> None:
    """Source342a (X4): when older rows remain, next_until_ns (the oldest row's occurred_at_ns minus 1) reads further
    back with no row twice and none missed. `next_ns`: the newest row left out (None: none was, when `known`). Rows
    sharing the oldest row's time with a row left out, or with one that may have been (not `known`), wait for the next
    page whole (held_for_next_page), unless that would empty this one."""
    records = result["records"]
    if not result["has_more"] or not records:
        return
    oldest = records[0].get("occurred_at_ns")
    if type(oldest) is not int:
        return
    if next_ns == oldest or not known:
        held = sum(1 for record in records if record.get("occurred_at_ns") == oldest)
        if held < len(records):
            result["records"] = records = records[held:]
            result["record_count"] = len(records)
            result["held_for_next_page"] = held
            oldest = records[0]["occurred_at_ns"]
        else:  # Fix Y5: the cursor goes on behind them; the rows at that time are read by their exact time.
            result["same_time_rows_left"] = True
            result["page_note"] = (f"more rows share this page's oldest time ({oldest}) than the page holds: read "
                                   f"them with since_ns={oldest} and until_ns={oldest} (a larger limit if needed); "
                                   "next_until_ns reads on behind them")
    result["next_until_ns"] = oldest - 1
    # Slice 4 review (8): the same cursor as exact decimal text; a JSON number above 2**53 loses its last digits.
    result["next_until_ns_text"] = str(oldest - 1)


# --- Source340a: the search's parts ----------------------------------------------------------------------------------

def _invalid(message: str) -> ApplicationServiceError:
    return ApplicationServiceError("logs.invalid_request", message)


def _text_filter(payload: Mapping[str, Any], field: str) -> str | None:
    value = payload.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or _FILTER.fullmatch(value) is None:
        raise _invalid(f"{field} must be a name of letters, digits and . _ : / @ + - (at most 192)")
    return value


def _names(payload: Mapping[str, Any], field: str, allowed: tuple[str, ...], default: tuple[str, ...]) -> tuple:
    value = payload.get(field)
    if value is None:
        return default
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",") if part.strip()]
    if (not isinstance(value, (list, tuple)) or not value or len(value) > len(allowed)
            or any(item not in allowed for item in value)):
        raise _invalid(f"{field} must be a list of: " + ", ".join(allowed))
    return tuple(dict.fromkeys(value))


def _time(payload: Mapping[str, Any], field: str) -> int | None:
    if payload.get(field) is None:
        return None
    return _integer(payload.get(field), field, default=0, minimum=0, maximum=2**63 - 1)


def _failure_filters(filters: Mapping[str, Any]) -> dict[str, Any]:
    """lf1: the failure filters of a search, as the index takes them."""
    return {key: filters.get(key) for key in ("failed", "failure_kind", "failure_code")}


def _with_failure(record: dict[str, Any]) -> dict[str, Any]:
    """lf1: a row as answered: a failure row carries its failure block (the stamped one, else derived), so the reason
    is in one place on every row, old or new."""
    failure = row_failure(record)
    if failure is None:  # Fix 5: a stamped block on a row that is no failure is not passed on.
        return record if "failure" not in record else {key: value for key, value in record.items() if key != "failure"}
    try:  # STEP1-D (D5): the standard's one plain line, made here at answer time (never stored); a fault leaves it out.
        line = failure_line(failure)
        if line:
            failure = {**failure, "line": line}
    except Exception:
        pass
    if record.get("failure") == failure:
        return record
    return {**record, "failure": failure}


def _group_name(value: Any) -> str:
    return value[:200] if isinstance(value, str) else NO_VALUE  # As the index keeps a field (_text) and names it.


GUARDIAN_RANK = -(2**62)  # lf1: among rows of one time the guardian's come first, on both paths alike.


class _FailureTally:
    """lf1: the failures action counted from rows (the scan, the guardian log): the same counts the index gives. Fix 1:
    a part (one log file, the guardian log) is counted on its own and merged only once it was read whole. Fix 2: the
    groups are kept whole and cut once, in result(). Rows of one time keep the index's order: by part (a newer file
    after an older one), then as read."""

    def __init__(self, keep: int) -> None:
        self.keep = keep
        self.total, self.first, self.last, self.read = 0, None, None, 0
        self.groups: dict[str, dict[str, int]] = {name: {} for name, _ in FAILURE_COUNTS}
        self.more: dict[str, bool] = {}
        self.newest: list[tuple[int, int, int, dict[str, Any]]] = []  # (time, part rank, order read, row)

    def _keep(self, entry: tuple[int, int, int, dict[str, Any]]) -> None:
        if len(self.newest) < self.keep:
            heapq.heappush(self.newest, entry)
        elif self.keep and entry[:3] > self.newest[0][:3]:
            heapq.heapreplace(self.newest, entry)

    def _span(self, first: int | None, last: int | None) -> None:
        for value in (first, last):
            if value is not None:
                self.first = value if self.first is None else min(self.first, value)
                self.last = value if self.last is None else max(self.last, value)

    def add(self, record: dict[str, Any]) -> None:
        failure = row_failure(record) or {}
        occurred = record.get("occurred_at_ns") or 0
        self.total += 1
        self._span(occurred, occurred)
        values = {"by_kind": failure.get("kind"), "by_code": failure.get("code"),
                  "by_event_type": record.get("event_type"), "by_component": record.get("component")}
        for name, value in values.items():
            key = _group_name(value)
            self.groups[name][key] = self.groups[name].get(key, 0) + 1
        self.read += 1
        self._keep((occurred, 0, self.read, record))

    def merge(self, part: "_FailureTally", rank: int) -> None:
        """Fix 1: a part read whole, added in; `rank` orders its rows among rows of the same time."""
        self.total += part.total
        self._span(part.first, part.last)
        for name, groups in part.groups.items():
            mine = self.groups[name]
            for key, count in groups.items():
                mine[key] = mine.get(key, 0) + count
        for occurred, _, read, record in part.newest:
            self._keep((occurred, rank, read, record))

    def absorb(self, counts: Mapping[str, Any], rows: list[dict[str, Any]]) -> None:
        """The index's answer, before the guardian's rows are added to it."""
        self.total, self.first, self.last = counts["total"], counts["first_ns"], counts["last_ns"]
        self.groups = {name: dict(counts[name]) for name, _ in FAILURE_COUNTS}
        self.more = {name: counts["more_" + name] for name, _ in FAILURE_COUNTS}
        for record in rows:
            self.read += 1
            self._keep((record.get("occurred_at_ns") or 0, 0, self.read, record))

    def result(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        counts: dict[str, Any] = {"total": self.total, "first_ns": self.first, "last_ns": self.last}
        for name, _ in FAILURE_COUNTS:
            ordered = sorted(self.groups[name].items(), key=lambda item: (-item[1], item[0]))
            counts[name] = dict(ordered[:FAILURE_GROUPS])
            counts["more_" + name] = self.more.get(name, False) or len(ordered) > FAILURE_GROUPS
        rows = [entry[3] for entry in sorted(self.newest, key=lambda entry: entry[:3])][-self.keep:] if self.keep \
            else []
        return counts, rows


class _TypeTally:
    """lf1: event types counted from rows, {name: [count, first, last]}; parts merged as _FailureTally's are."""

    def __init__(self) -> None:
        self.counts: dict[str, list[int]] = {}

    def add(self, record: dict[str, Any]) -> None:
        name, occurred = str(record.get("event_type")), record.get("occurred_at_ns") or 0
        entry = self.counts.setdefault(name, [0, occurred, occurred])
        entry[0] += 1
        entry[1], entry[2] = min(entry[1], occurred), max(entry[2], occurred)

    def merge(self, part: "_TypeTally", _rank: int) -> None:
        for name, (count, first, last) in part.counts.items():
            entry = self.counts.setdefault(name, [0, first, last])
            entry[0] += count
            entry[1], entry[2] = min(entry[1], first), max(entry[2], last)


def _scan_match(filters: Mapping[str, Any], pairs) -> Callable[[dict[str, Any]], bool]:
    """The scan's row test: the same filters the index applies, read from the row itself (the same task-ID pairs, the
    same folded text). `pairs`: (kind, value) task IDs; a kind of None matches the value under any kind."""
    since, until = filters["since_ns"], filters["until_ns"]
    contains = filters["contains"].casefold() if filters["contains"] else None
    failed, kind, code = filters.get("failed"), filters.get("failure_kind"), filters.get("failure_code")
    reads_failure = failed is not None or kind is not None or code is not None or contains is not None
    any_kind = None if pairs is None else {value for kind, value in pairs if kind is None}
    typed = None if pairs is None else {(kind, value) for kind, value in pairs if kind is not None}

    def match(record: dict[str, Any]) -> bool:
        occurred = record.get("occurred_at_ns")
        if since is not None and (type(occurred) is not int or occurred < since):
            return False
        if until is not None and (type(occurred) is not int or occurred > until):
            return False
        for field in ("level", "component", "outcome"):
            if filters[field] is not None and record.get(field) != filters[field]:
                return False
        prefix = filters["event_type_prefix"]
        if prefix and not str(record.get("event_type") or "").startswith(prefix):
            return False
        failure = row_failure(record) if reads_failure else None  # lf1: the index's own answer for the row.
        if failed is not None and bool(failure) is not failed:
            return False
        if kind is not None and (failure is None or failure.get("kind") != kind):
            return False
        if code is not None and (failure is None or failure.get("code") != code):
            return False
        if contains is not None:
            message = record.get("message")
            if not (isinstance(message, str) and contains in fold(message)) and contains not in (
                    failure_text(failure) or ""):
                return False
        if pairs is None:
            return True
        return any(value in any_kind or (kind, value) in typed for kind, value in row_ids_and_links(record)[0])

    return match


def _credential_like(value: Any) -> bool:
    """R13: the log's own credential scrub (operation_debug_log._replace_inline_credentials) would change it."""
    return isinstance(value, str) and _replace_inline_credentials(value)[1]


def _allowed(source: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[dict[str, Any], int, int]:
    """Only the named fields, and only values that are numbers, booleans or short identifiers, none of which the
    log's credential scrub would change. (row, withheld, of those withheld: credential-like)."""
    row, withheld, credentials = {}, 0, 0
    for field in fields:
        if field not in source:
            continue
        value = source[field]
        items = value if isinstance(value, (list, tuple)) else (value,)
        if any(_credential_like(item) for item in items):
            withheld += 1
            credentials += 1
        elif _plain(value):
            row[field] = value
        elif isinstance(value, (list, tuple)) and len(value) <= 32 and all(_plain(item) for item in value):
            row[field] = list(value)
        else:
            withheld += 1
    return row, withheld, credentials


def _plain(value: Any) -> bool:
    if value is None or isinstance(value, bool) or type(value) is int:
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, str) and _VALUE.fullmatch(value) is not None


def _journal_operation(workflow_id: str) -> str:
    """A workflow's journal operation in the event store (orchestration_workflow_journal.WorkflowJournal)."""
    return "workflow-" + hashlib.sha256(workflow_id.encode("utf-8")).hexdigest()[:32]


_CUT = object()  # bud1 (U2): an index count that ran out of the read's own time (said; nothing scanned).
NOT_COUNTED = ("Not counted: the search ran out of time in the search index before it counted, and the log files were "
               "not scanned instead.")  # bud1 (F1): a cut count is never a number.
# cut1 (C1): a scan the time cut counts only the files it read whole, and says per store what was left out (fixed words).
NOT_COUNTED_SCAN = "Not counted: the search was cut short before it read any log file whole."  # Each store says why.
OLDER_NOT_READ = "older files were not read"
NONE_WHOLE = "no file was read whole before the time ran out"
NOT_REACHED = "not read: the time ran out before this store was reached"
NOT_COUNTED_UNSEARCHED = "Not counted: no log asked could be searched (each says why under not_searched)."
NONE_FOUND = "none found in the files read; older files were not read"  # cut1 (K1): a lower bound of 0.
# early1 (S1): a carried index still reading the rows written since its last pass before AR stopped: what it holds now.
STILL_READING = "the newest rows are still being read"
EARLY_WHY = ("the index holds every row up to its last pass before AR stopped and is reading the newest now: this "
             "answer is what it holds (high_water_ns: rows written after it may not be in yet)")
READ_ROW_EVENT = "logs.read.searched"  # cut1 (C2): one row for a read that was not a plain complete index answer.
SCAN_WORK = ("pieces", "bytes_read", "lock_wait_ms", "read_ms", "decode_ms")  # cut1 (C2): tail()'s own work, by name.
SCAN_FACTS = ("files_listed", "files_skipped_older")  # cut1 (K9): what tail() meant to read and skipped (scan2).
# cut1 (K1): the one state each store asked ends in, and its fixed reason word: a cut's (tail()'s cut_reason, scan2)
# or why a store was not searched.
READ_STATES = ("whole", "older_not_read", "none_whole", "not_reached", "not_searched")
CUT_REASONS = ("time", "moved", "lock")
NOT_SEARCHED_WHY = ("no_such_log", "not_applicable", "error")
_CUT_WORDS = {"time": "the read's time ran out", "moved": "a file moved while it was read",
              "lock": "the wait for the log's lock ran out"}


def _read_deadline(context: Any) -> tuple[int | None, str | None]:
    """bud1 (F2, F3a): the read's deadline on time.monotonic_ns and which bound it is: the EARLIER of the request's
    deadline and the end of the run the call is made under, as its cancel signal says it (deadline_unix_ns: the
    task budget with its held time and any extension so far, and the enclosing workflow's end), read on the signal's
    own wall clock as of this read; (None, None) with neither."""
    found = []
    request = getattr(context, "deadline_monotonic_ns", None)
    if isinstance(request, int) and not isinstance(request, bool):
        found.append((request, "request"))
    signal = getattr(context, "cancel_signal", None)
    try:
        end = cancellation_deadline_unix_ns(signal)
        clock = getattr(signal, "clock_ns", None)
        now = clock() if callable(clock) else time.time_ns()
    except Exception:  # A signal that can't say its end leaves the request's deadline (or none).
        end = None
    if isinstance(end, int) and isinstance(now, int) and not isinstance(now, bool):
        found.append((time.monotonic_ns() + end - now, "task_budget"))
    return min(found) if found else (None, None)


def _scan_work(entry: dict[str, Any], coverage: Mapping[str, Any]) -> None:
    """cut1 (C2, K9): what a store's scan read and where it spent its time, as tail() counted it: only the SCAN_FACTS
    and SCAN_WORK names it holds, as integers, and its cut_reason; nothing else is copied from it."""
    entry.update({name: coverage[name] for name in SCAN_FACTS if type(coverage.get(name)) is int})
    work = {name: coverage[name] for name in SCAN_WORK if type(coverage.get(name)) is int}
    if work:
        entry["work"] = work
    if coverage.get("cut_by_time"):
        entry["cut_reason"] = _cut_reason(coverage)


def _cut_reason(coverage: Mapping[str, Any]) -> str:
    """tail()'s reason for a cut (scan2: time, moved, lock); before scan2 the time was its only cause."""
    reason = coverage.get("cut_reason")
    return reason if reason in CUT_REASONS else "time"


def _left_out_words(state: str, why: str | None) -> str | None:
    """cut1 (C1, K8): the page's words for a store not read whole, true to the cut's reason."""
    if state == "older_not_read":
        return OLDER_NOT_READ if why == "time" else f"{_CUT_WORDS[why]}: older files were not read"
    if state == "none_whole":
        return NONE_WHOLE if why == "time" else f"{_CUT_WORDS[why]}: no file was read whole"
    if state == "not_reached":
        return NOT_REACHED if why == "time" else f"not read: {_CUT_WORDS[why]} before this store was reached"
    if state == "newest_not_read":  # early1 (S1): from the index as it stands.
        return STILL_READING
    return None


def _said_read(searched: dict[str, Any], store: str, state: str, why: str | None = None,
               files_read: int | None = None) -> None:
    """cut1 (K1): a store's one state, in searched.read; a store not read whole is also in left_out, in words."""
    entry: dict[str, Any] = {"state": state}
    if why is not None:
        entry["why"] = why
    if files_read is not None:
        entry["files_read"] = files_read
    searched.setdefault("read", {})[store] = entry
    words = _left_out_words(state, why)
    if words:
        searched.setdefault("left_out", {})[store] = words


def _store_read(searched: dict[str, Any], store: str, coverage: Mapping[str, Any]) -> str | None:
    """cut1 (K1): a scanned log store's state from tail()'s coverage; the cut's reason, or None when read whole."""
    if coverage.get("cut_by_time"):
        reason = _cut_reason(coverage)
        _said_read(searched, store, "older_not_read" if coverage["files_read"] else "none_whole", reason,
                   coverage["files_read"])
        return reason
    _said_read(searched, store, "whole", files_read=coverage["files_read"])
    return None


def _deadline_under_way(searched: dict[str, Any], store: str, whole: int, was_cut: bool) -> None:
    """tool1 (A): the request's deadline passed while this store was read (check_cancelled's 408, which marks
    cut_by_time as it raises): the store is cut by time, with the files it read whole. A Stop or a failure (no mark
    made during this read) is left as it was."""
    if was_cut or searched.get("cut_by_time") is not True:
        return
    _said_read(searched, store, "older_not_read" if whole else "none_whole", "time",
               whole if store != GUARDIAN_STORE else None)


def _first_cut(searched: Mapping[str, Any]) -> str | None:
    """cut1 (B): the reason of the first store a cut left (time, moved, lock), or None: the words above the stores'
    own lines say that reason, never "time" for a moved file or a lock wait."""
    for entry in (searched.get("read") or {}).values():
        if entry["state"] in ("older_not_read", "none_whole", "not_reached"):
            return entry.get("why") or "time"
    return None


def _contributed(entry: Mapping[str, Any]) -> bool:
    """cut1 (K1): a store that gave the counts at least one file read whole (the index answers whole)."""
    return (entry["state"] in ("older_not_read", "newest_not_read")  # early1: the index's rows, as it stands.
            or (entry["state"] == "whole" and entry.get("files_read", 1) > 0))


def _spent(budget) -> bool:
    """bud1 (F6): an index statement ran out of the read's own time: nothing more is read, of any store."""
    return budget is not None and budget.ran_out is not None


def _stop_if_cancelled(budget) -> None:
    """bud1 (F3b): an index statement stopped by the read's cancel check ends the read as cancelled."""
    if budget is not None and budget.was_cancelled:
        raise ApplicationServiceError("logs.cancelled", "Log query was cancelled", status=408)


def _index_said(searched: dict[str, Any], state: dict[str, Any]) -> None:
    """Fix Z5: searched.index set or replaced; a stage that ran out of time earlier in this call stays named (the
    first to run out wins)."""
    earlier = (searched.get("index") or {}).get("ran_out")
    searched["index"] = state
    if earlier is not None:
        state["ran_out"] = earlier


def _read_event_store(store, ids: list[str], kinds: Mapping[str, list[str]], budget: int) -> dict[str, Any]:
    fields = ON_DEMAND_FIELDS["event_store"]
    workflows = [value for value in ids if "workflow_id" in kinds.get(value, ("workflow_id",))][:MAX_WORKFLOWS_FOLLOWED]
    operations = [_journal_operation(value) for value in workflows if len(value.encode("utf-8")) <= 128]
    operations += [value for value in ids if "operation_id" in kinds.get(value, ("operation_id",))]
    operations = list(dict.fromkeys(operations))[:MAX_OPERATIONS_READ]
    rows, withheld, credentials, cut = [], 0, 0, False
    for operation in operations:
        try:
            streams = store.enumerate_streams(operation_id=operation, limit=16)
        except (TypeError, ValueError):
            continue  # Not an operation ID the store accepts: nothing of it is there.
        for stream in streams:
            after = 0
            while len(rows) < budget:
                page = store.read_stream_page(stream.stream_id, after_sequence=after,
                                              limit=max(1, min(200, budget - len(rows))))
                for event in page.events:
                    row, dropped, secret = _allowed({name: getattr(event, name) for name in fields["event"]},
                                                    fields["event"])
                    payload = event.payload if isinstance(event.payload, Mapping) else {}
                    extra, more, more_secret = _allowed(payload, fields["payload"])
                    withheld += dropped + more + sum(1 for key in payload if key not in fields["payload"])
                    credentials += secret + more_secret
                    rows.append({**row, **{key: value for key, value in extra.items() if key not in row}})
                if not page.has_more:
                    break
                after = page.next_sequence
            else:
                cut = True
    rows.sort(key=lambda row: (row.get("occurred_at_ns") or 0, row.get("sequence") or 0))
    return {"searched": True, "operations": len(operations), "rows": rows[:budget], "cut_by_limit": cut,
            "fields_withheld": withheld, "credential_like_withheld": credentials}


def _read_cli_jobs(root: Path, workflows: set[str], budget: int) -> dict[str, Any]:
    """Run rows of the workflows named, from each job area's state.json (two named levels under cli-jobs, never a
    deeper walk; at most MAX_CLI_JOB_AREAS areas)."""
    fields = ON_DEMAND_FIELDS["cli_jobs"]["run"]
    rows, withheld, credentials, areas, cut = [], 0, 0, 0, False
    for experiment in sorted(os.scandir(root), key=lambda entry: entry.name) if root.is_dir() else ():
        if not experiment.is_dir(follow_symlinks=False):
            continue
        for area in sorted(os.scandir(experiment.path), key=lambda entry: entry.name):
            if not area.is_dir(follow_symlinks=False):
                continue
            areas += 1
            if areas > MAX_CLI_JOB_AREAS:
                return {"searched": True, "rows": rows, "cut_by_limit": True, "areas_read": areas - 1,
                        "fields_withheld": withheld, "credential_like_withheld": credentials}
            path = Path(area.path) / "state.json"
            try:
                info = os.lstat(path)
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_STATE_BYTES:
                    continue
                state = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for run in state.get("runs", []) if isinstance(state, dict) else []:
                if not isinstance(run, dict) or run.get("workflow") not in workflows:
                    continue
                if len(rows) == budget:
                    cut = True
                    break
                row, dropped, secret = _allowed(run, fields)
                withheld += dropped
                credentials += secret
                rows.append(row)
    return {"searched": True, "rows": rows, "cut_by_limit": cut, "areas_read": areas, "fields_withheld": withheld,
            "credential_like_withheld": credentials}


def _read_artifacts(database: Path, owners: list[str], budget: int) -> dict[str, Any]:
    """References whose owner is one of these IDs, read-only (the store's own writer is never waited on)."""
    fields = ON_DEMAND_FIELDS["artifacts"]["reference"]
    if not owners or not database.is_file():
        return {"searched": database.is_file(), "rows": [], "cut_by_limit": False,
                **({} if database.is_file() else {"reason": "no artifact store"})}
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True, timeout=0.5)
    try:
        connection.execute("PRAGMA query_only=ON")
        found = connection.execute(
            f"SELECT {', '.join(fields)} FROM product_artifact_references WHERE owner_id IN "
            f"({','.join('?' * len(owners))}) ORDER BY created_at_ns LIMIT ?", (*owners, budget + 1)).fetchall()
    finally:
        connection.close()
    rows, withheld, credentials = [], 0, 0
    for values in found[:budget]:
        row, dropped, secret = _allowed(dict(zip(fields, values)), fields)
        withheld += dropped
        credentials += secret
        rows.append(row)
    return {"searched": True, "rows": rows, "cut_by_limit": len(found) > budget, "fields_withheld": withheld,
            "credential_like_withheld": credentials}


def guardian_log_path() -> Path | None:
    """Source347a: the guardian's log, guardian-state/operations.jsonl: the folder above the source-update root
    (AGENT_ROCKO_SOURCE_UPDATE_ROOT, guardian-state/application-source); None when that is not set."""
    root = os.environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT")
    return Path(root).parent / "operations.jsonl" if root else None


def _guardian_value(value: Any, check: Callable[[Any], str | None]) -> Any:
    """A guardian value kept whole, or None: a number or boolean, or text that passes log_detail's rule `check` in
    full and that the log's credential scrub would not change."""
    if isinstance(value, bool) or type(value) is int:
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and check(value) is not None and not _credential_like(value):
        return value
    return None


def _guardian_row(raw: Any) -> dict[str, Any] | None:
    """Source347a: one guardian line as the row the model reads (occurred_at_ns from observed_at_ns, component
    guardian, event_type, outcome, details), or None for a row of another shape. A value is kept whole only when
    log_detail's rules pass it (event_type a name, outcome a word, a details value one ID, name or number) under a key
    the log's own sanitizer would not redact (a credential's or a content's key); the rest is never copied:
    details.withheld names it. schema_version and guardian_id are the file's own (component guardian
    stands for them)."""
    if not isinstance(raw, dict) or type(raw.get("observed_at_ns")) is not int or raw["observed_at_ns"] < 0:
        return None
    occurred = raw["observed_at_ns"]
    try:  # Fix G2: a time no date can hold is a row of another shape, never the end of the read.
        occurred_at = datetime.fromtimestamp(occurred / 1_000_000_000, tz=timezone.utc).isoformat()
    except (OverflowError, ValueError, OSError):
        return None
    row: dict[str, Any] = {"occurred_at": occurred_at.replace("+00:00", "Z"), "occurred_at_ns": occurred,
                           "component": GUARDIAN_STORE}
    withheld: list[str] = []
    for field, check in (("event_type", safe_name), ("outcome", word)):
        if raw.get(field) is not None:
            kept = _guardian_value(raw[field], check)
            if isinstance(kept, str):
                row[field] = kept
            else:
                withheld.append(field)
    details: dict[str, Any] = {}
    given = raw.get("details")
    for key, value in (given.items() if isinstance(given, dict) else ()):
        kept = None if value is None else _guardian_value(value, _detail_id)
        if kept is not None and safe_name(key) is not None and not (
                is_sensitive_log_key(key) or key.lower() in _PROTECTED_CONTENT_KEYS):
            details[key] = kept
        elif value is not None:
            withheld.append("details." + key if safe_name(key) is not None else "details")
    if given is not None and not isinstance(given, dict):
        withheld.append("details")
    withheld += [key if safe_name(key) is not None else "a field" for key in raw
                 if key not in ("observed_at_ns", "event_type", "outcome", "details", "schema_version", "guardian_id")]
    if withheld:
        details["withheld"] = list(dict.fromkeys(withheld))
    row["details"] = details
    return row


def _read_guardian(path: Path, match: Callable[[dict[str, Any]], bool], keep: int, check_cancelled,
                   stop_check, tally: Callable[[dict[str, Any]], None] | None = None) -> tuple[list, dict[str, Any]]:
    """Source347a: the guardian's rows that `match`, the newest `keep` by time (equal times: the last written),
    oldest first, and what was read. Read-only and bounded: the newest GUARDIAN_MAX_BYTES of the file, lines of at
    most GUARDIAN_MAX_LINE_BYTES, newest first while the request's time lasts. A half-written last line, an oversized
    line and a row of another shape are counted, never fatal. `tally`: count each matching row, keep none."""
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return [], {"searched": False, "reason": "the guardian log file is not there"}
    if not stat.S_ISREG(info.st_mode):
        return [], {"searched": False, "reason": "the guardian log is not a plain file"}
    start = max(0, info.st_size - GUARDIAN_MAX_BYTES)
    with open(path, "rb") as source:
        source.seek(start)
        lines = source.read(GUARDIAN_MAX_BYTES).split(b"\n")
    report: dict[str, Any] = {"searched": True, "covered_from_ns": None, "covered_to_ns": None, "rows_read": 0}
    if lines[-1].strip():
        report["partial_last_line"] = True  # Being written: read on a later search.
    lines.pop()
    if start and lines:
        lines.pop(0)  # It may begin inside a line.
        report["older_rows_not_read"] = True
        report["note"] = f"only the newest {GUARDIAN_MAX_BYTES // 2**20} MiB of the guardian log were read"
    newest: list[tuple[int, int, dict[str, Any]]] = []
    matches = too_long = other_shape = 0
    for number in range(len(lines) - 1, -1, -1):
        if number % 128 == 0:
            if stop_check is not None and stop_check():  # scan3: the stop first, so a cut is a cut, never a 408.
                report["cut_by_time"] = True
                report["note"] = "the request's time ran out: older guardian rows were not read"
                break
            check_cancelled()
        line = lines[number]
        if len(line) > GUARDIAN_MAX_LINE_BYTES:
            too_long += 1
            continue
        if not line.strip():
            continue
        try:
            row = _guardian_row(json.loads(line))
        except (ValueError, RecursionError):
            row = None
        if row is None:
            other_shape += 1
            continue
        report["rows_read"] += 1
        occurred = row["occurred_at_ns"]
        report["covered_from_ns"] = occurred if report["covered_from_ns"] is None else min(occurred,
                                                                                            report["covered_from_ns"])
        report["covered_to_ns"] = occurred if report["covered_to_ns"] is None else max(occurred,
                                                                                        report["covered_to_ns"])
        if not match(row):
            continue
        matches += 1
        if tally is not None:
            tally(row)
        elif len(newest) < keep:
            heapq.heappush(newest, (occurred, number, row))
        elif (occurred, number) > newest[0][:2]:
            heapq.heapreplace(newest, (occurred, number, row))
    if too_long:
        report["lines_too_long"] = too_long
    if other_shape:
        report["rows_of_another_shape"] = other_shape
    report["cut_by_limit"] = tally is None and matches > keep
    return [entry[2] for entry in sorted(newest, key=lambda entry: entry[:2])], report


def build_log_application_service_binding(
    operation_log: OperationDebugLog,
    *,
    read_log: OperationDebugLog | None = None,
    index: Any = None,
    event_store_of: Callable[[], Any] | None = None,
    jobs_root_of: Callable[[], Path | None] | None = None,
    artifacts_database_of: Callable[[], Path | None] | None = None,
    delivery_ties: Callable[[str], list[str]] | None = None,
    guardian_log_of: Callable[[], Path | None] = guardian_log_path,
    page_poll_sample_seconds: float | None = None,
) -> ApplicationServiceBinding:
    """Expose one bounded query/stream surface over AR's durable log. Source340a: the read log, the search index and
    the other stores are optional; without them a search scans the main log as before and says what it could not
    search. Source347a: `guardian_log_of` gives the guardian's log file (None: this AR has no Windows guardian)."""

    if not isinstance(operation_log, OperationDebugLog):
        raise TypeError("operation_log must be an OperationDebugLog")
    logs = {"main": operation_log, "reads": read_log}
    quiet_lock, quiet_last, quiet_skipped = threading.Lock(), {}, {}  # cut1 (K5): complete scans' rows, per kind.

    def _read(context: ApplicationServiceContext, payload: Mapping[str, Any], note: dict[str, Any]) -> Mapping[str, Any]:
        accepted = {
            "limit",
            "event_type",
            "correlation",
            "maximum_bytes",
            "allow_partial",
            "include_archives",
            # Source340a
            "action", "since_ns", "until_ns", "contains", "level", "component", "outcome", "event_type_prefix",
            "task_id", "stores", "include",
            # lf1
            "failed", "failure_kind", "failure_code", "last_minutes",
        }
        if set(payload) - accepted:
            # tool1 (T2): the fields it takes, so a second try can be right. The stray names stay out: this message
            # reaches a log row as it is (harness.tool.failed's exception_message), and a name is the caller's text.
            raise ApplicationServiceError(
                "logs.invalid_request",
                "Log query contains unsupported fields. It takes only: " + ", ".join(sorted(accepted)),
            )
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError(
                "logs.cancelled", "Log query was cancelled", status=408
            )
        allow_partial = payload.get("allow_partial", False)
        if not isinstance(allow_partial, bool):
            raise ApplicationServiceError(
                "logs.invalid_request", "allow_partial must be a boolean"
            )
        event_type = payload.get("event_type")
        if event_type is not None and not isinstance(event_type, str):
            raise ApplicationServiceError(
                "logs.invalid_request", "event_type must be text"
            )
        correlation = payload.get("correlation")
        if correlation is not None and not isinstance(correlation, Mapping):
            raise ApplicationServiceError(
                "logs.invalid_request", "correlation must be an object"
            )
        if correlation is not None and not _bounded_correlation(correlation):  # Fix Y6
            raise _invalid(f"correlation must have at most {MAX_CORRELATION_KEYS} keys, each a name of letters, "
                           "digits and . _ : / @ + - and each value one ID of 1 to 512 characters or a whole number")
        limit = _integer(
            payload.get("limit"),
            "limit",
            default=DEFAULT_FAILURE_ROWS if payload.get("action") == "failures" else 100,
            minimum=1,
            maximum=MAX_LOG_QUERY_RECORDS,
        )
        maximum_bytes = _integer(
            payload.get("maximum_bytes"),
            "maximum_bytes",
            default=DEFAULT_LOG_RESPONSE_BYTES,
            minimum=1024,
            maximum=MAX_LOG_RESPONSE_BYTES,
        )
        skipped_records = 0

        def skip_invalid_json(*_args: Any, **_kwargs: Any) -> None:
            nonlocal skipped_records
            skipped_records += 1

        include_archives = payload.get("include_archives", True)
        if not isinstance(include_archives, bool):
            raise ApplicationServiceError("logs.invalid_request", "include_archives must be a boolean")
        def check_cancelled() -> None:
            if context.cancelled():
                raise ApplicationServiceError("logs.cancelled", "Log query was cancelled", status=408)
            if context.deadline_expired():  # cut1 (K3): the request's deadline passed inside a read: a time cut.
                if note.get("searched") is not None:
                    note["searched"]["cut_by_time"] = True
                raise ApplicationServiceError("logs.cancelled", "Log query ran out of time: the request's deadline "
                                              "passed while the logs were read", status=408)
        partial_options = {"on_invalid_json": skip_invalid_json} if allow_partial else {}
        # Source340a: the search's own fields.
        action = payload.get("action", "records")
        if action not in ACTIONS:
            raise _invalid("action must be one of: " + ", ".join(ACTIONS))
        if action == "capabilities":
            extra = set(payload) - {"action"}
            if extra:
                raise _invalid(f"capabilities does not accept extra fields: {', '.join(sorted(extra))}")
            return {
                "schema_version": 1,
                "actions": list(ACTIONS),
                "stores": list(STORE_NAMES),
                "other_stores": list(OTHER_STORES),
                "levels": list(LEVELS),
                "failure_kinds": list(FAILURE_KINDS),
                "read_only": True,
            }
        level = payload.get("level")
        if level is not None and (not isinstance(level, str) or level.upper() not in LEVELS):
            raise _invalid("level must be one of: " + ", ".join(LEVELS))
        contains = payload.get("contains")
        if contains is not None and (not isinstance(contains, str) or not contains.strip()
                                     or len(contains) > MAX_CONTAINS_CHARS):
            raise _invalid(f"contains must be text of 1 to {MAX_CONTAINS_CHARS} characters")
        task_id = payload.get("task_id")
        if task_id is not None and not _one_id(task_id):
            raise _invalid("task_id must be one ID of 1 to 512 characters")
        # lf1: the failure filters and the span in minutes.
        failed = payload.get("failed")
        if failed is not None and not isinstance(failed, bool):
            raise _invalid("failed must be true or false")
        if action == "failures" and failed is False:
            raise _invalid("the failures action reads failures only: leave failed out")
        failure_kind = payload.get("failure_kind")
        if failure_kind is not None and failure_kind not in FAILURE_KINDS:
            raise _invalid("failure_kind must be one of: " + ", ".join(FAILURE_KINDS))
        since_ns, until_ns = _time(payload, "since_ns"), _time(payload, "until_ns")
        last_minutes = payload.get("last_minutes")
        if last_minutes is not None:
            if since_ns is not None:
                raise _invalid("give since_ns or last_minutes, not both")
            last_minutes = _integer(last_minutes, "last_minutes", default=1, minimum=1, maximum=MAX_LAST_MINUTES)
            now_ns = time.time_ns()  # Fix 6: one clock read: from the minutes ago until now (or until_ns if given).
            since_ns = max(0, now_ns - last_minutes * 60 * 10**9)
            until_ns = now_ns if until_ns is None else until_ns
        filters = {"since_ns": since_ns, "until_ns": until_ns,
                   "level": level.upper() if level else None, "component": _text_filter(payload, "component"),
                   "outcome": _text_filter(payload, "outcome"), "contains": contains,
                   "event_type_prefix": _text_filter(payload, "event_type_prefix"),
                   "failed": True if action == "failures" else failed, "failure_kind": failure_kind,
                   "failure_code": _text_filter(payload, "failure_code")}
        if event_type is not None:
            _text_filter(payload, "event_type")
        stores = _names(payload, "stores", STORE_NAMES, ("main",))
        asked_stores = list(stores)  # cut1 (K1): every store asked ends in one state, a missing log's included.
        include = _names(payload, "include", OTHER_STORES, ())
        if include and task_id is None:
            raise _invalid("include reads other stores by a task's keys: give task_id too")
        if include and action != "records":  # lf1: never asked and left out.
            raise _invalid("include adds other stores to the rows of action records only")
        searched: dict[str, Any] = {"action": action, "asked": {
            key: value for key, value in {**filters, "event_type": event_type, "task_id": task_id,
                                          "correlation": dict(correlation) if correlation else None,
                                          "last_minutes": last_minutes}.items()
            if value is not None}, "stores": {}, "not_searched": {}}
        # Slice 4 review (3): the span searched as exact decimal text, so a page can keep the start it read with.
        exact = {name: str(value) for name, value in (("since_ns", since_ns), ("until_ns", until_ns)) if value is not None}
        if exact:
            searched["span_exact"] = exact
        for store in LOG_STORES:
            if store not in stores:
                searched["not_searched"][store] = "not asked (add it to stores)"
            elif logs[store] is None:
                searched["not_searched"][store] = "this AR has no such log"
        guardian = GUARDIAN_STORE in stores  # Source347a: scanned beside the others, never indexed.
        stores = tuple(store for store in stores if store != GUARDIAN_STORE and logs[store] is not None)
        note.update(action=action, searched=searched, asked=asked_stores)

        # A task ID of any kind, followed through task_links (kind by kind) and the delivery roots.
        # R12: a scan stops a little before the request's deadline and answers with what it read whole. bud1 (U1,
        # U4): the index's queries get the same time (the deadline less that margin), each only what is left of it.
        # The deadline is the request's; for a call that gave none, the deadline of the run's task budget it is made
        # under (its cancel signal), as of this read; with neither, none: the index's own QUERY_BUDGET_SECONDS and the
        # scan as before (budget "default").
        deadline_ns, bound = _read_deadline(context)
        if deadline_ns is not None:
            margin = min(SCAN_TIME_MARGIN_NS, max(0, deadline_ns - time.monotonic_ns()) // 4)
            stop_check = lambda: time.monotonic_ns() >= deadline_ns - margin  # noqa: E731
            # scan3: the seconds left until stop_check says stop; tail() stops before a step longer than that.
            time_left = lambda: (deadline_ns - margin - time.monotonic_ns()) / 1e9  # noqa: E731
            asked_stop = getattr(context, "cancelled", None)  # F3b: Stop or the run's end stops an index statement.
            budget = Budget(deadline_ns - margin, bound, clock=time.monotonic_ns,
                            cancelled=asked_stop if callable(asked_stop) else None)
        else:
            stop_check, time_left, budget = None, None, None
        note.update(budget=bound if budget is not None else "default",  # cut1 (C2): the time this read was given.
                    budget_s=round(budget.seconds(), 3) if budget is not None else None)
        pairs, ids, kinds = None, None, {}
        if task_id is not None:
            pairs, ids, kinds, searched["task_ids"] = _expand(task_id, budget)
            _stop_if_cancelled(budget)
        guardian_only = guardian and not stores  # Fix G4: a search not naming guardian is answered as before.
        if _spent(budget):  # bud1 (F6): the ties' query ran out of the read's own time: nothing more is read.
            searched["index"], usable = {}, False
        else:
            # early1 (S1): `usable` is the view this read's index queries use: the index, a carried index as it stands
            # (EarlyRead), or False (the scan).
            usable = _index_ready(searched, stores, budget) if include_archives and not guardian_only else False
        if not include_archives:
            searched["index"] = {"state": "not_used", "why": "include_archives=false reads the active file only"}
        elif guardian_only:
            searched["index"] = {"state": "not_used", "why": "only the guardian log was asked; it is never indexed"}
        if searched.get("task_ids", {}).get("ran_out"):  # Source345a: the ties' own index query ran out of time.
            searched["index"].setdefault("ran_out", searched["task_ids"]["ran_out"])
        try:
            if action == "event_types":
                result = _event_types(stores, filters, pairs, event_type, correlation, limit, usable,
                                      include_archives, check_cancelled, searched, partial_options, stop_check,
                                      budget, time_left=time_left)
                if guardian and result.get("counted") is not False:
                    _guardian_event_types(result, filters, event_type, limit, correlation, task_id, check_cancelled,
                                          searched, stop_check)
            elif action == "failures":  # lf1
                tally = _failures(stores, filters, pairs, event_type, correlation, limit, usable, include_archives,
                                  check_cancelled, searched, partial_options, stop_check, guardian, budget,
                                  time_left=time_left)
                if tally is None:  # bud1 (F1): not counted: no number, said (failures null, counted false).
                    result = {"schema_version": 1, "failures": None, "counted": False, "records": [],
                              "requested_limit": limit}
                else:
                    if guardian:  # Fix 1: the guardian's own tally, merged only when its read was accepted.
                        part = _FailureTally(limit)
                        _guardian_part(filters, event_type, correlation, task_id, check_cancelled, searched,
                                       stop_check, 0, part.add)
                        if GUARDIAN_STORE in searched["stores"]:
                            tally.merge(part, GUARDIAN_RANK)
                    counts, rows = tally.result()
                    searched["cut_by_limit"] = counts["total"] > len(rows)  # Fix 8
                    result = {"schema_version": 1, "failures": counts,
                              "records": [_with_failure(row) for row in rows], "requested_limit": limit}
            else:
                result = None
                queried, probe = None, limit + 1  # Source342a: one row past the page, to know the next row's time.
                if _spent(budget):
                    queried = ()  # bud1 (F6): the ties' query ran out of the read's own time.
                elif usable is not False:
                    try:
                        queried = _index_search(stores, filters, pairs, event_type, correlation, probe, searched,
                                                budget, view=usable)
                        _stop_if_cancelled(budget)
                    except (sqlite3.Error, IndexTimeout) as error:  # R11: the scan answers in this same call.
                        if isinstance(error, IndexTimeout) and budget is not None:  # bud1 (U2): a cut, no scan.
                            _stop_if_cancelled(budget)
                            queried = ()
                        else:
                            _index_said(searched, {"state": "error", "why": type(error).__name__
                                                   + " while reading the index; the files were scanned instead"})
                            if isinstance(error, IndexTimeout):  # Source345a: the query that ran out of time.
                                searched["index"].setdefault("ran_out", error.stage)
                if queried is None:
                    probe = min(limit + 1, MAX_LOG_QUERY_RECORDS)  # The scan's own cap at the largest limit.
                    queried = _scan(stores, filters, pairs, event_type, correlation, probe, include_archives,
                                    check_cancelled, searched, partial_options, stop_check, time_left=time_left)
                if guardian and not _spent(budget):  # Source347a: the newest rows of both, by time.
                    rows = _guardian_records(filters, event_type, limit + 1, correlation, task_id, check_cancelled,
                                             searched, stop_check)
                    if rows:
                        queried = tuple(sorted((*queried, *rows), key=lambda record: (
                            record.get("occurred_at_ns") or 0))[-(limit + 1):])
                next_ns, next_known = None, not searched.get("cut_by_time") and not _spent(budget)
                if len(queried) > limit:
                    searched["cut_by_limit"] = True
                    next_ns = queried[-limit - 1].get("occurred_at_ns")
                    queried = queried[-limit:]
                if probe == limit:  # Source347a: also when guardian rows made the page longer than the scan's.
                    next_known = False  # Whether a row was left out at this page's edge is not known.
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "logs.invalid_request", "Log query input is invalid"
            ) from exc
        except OperationDebugLogReadError as exc:
            detail = ""
            matched = re.fullmatch(r"invalid operation log record: ([A-Za-z0-9._-]+:[0-9]+)", str(exc))
            if matched is not None:
                cause = type(exc.__cause__).__name__ if exc.__cause__ is not None else ""
                suffix = f", {cause}" if cause else ""
                detail = (
                    f" ({matched.group(1)}{suffix}). Retry with allow_partial: true to skip damaged rows, "
                    "or narrow the time window with last_minutes or include_archives: false"
                )
            raise ApplicationServiceError(
                "logs.integrity_failed",
                "The durable operation log could not be read safely" + detail,
                status=500,
            ) from exc
        finally:
            if usable is not False and usable is not index:  # early1: the EarlyRead's read connection, never the index.
                usable.close()
        _stop_if_cancelled(budget)
        if _spent(budget):  # bud1 (F6, F7): the read's own time ran out in the index: said once, for every action.
            _index_cut(stores, searched, budget, counted=action != "records", guardian=guardian)
        read = _close_read(note, searched)
        if result is not None and result.get("counted") is not False:
            # cut1 (C1, K1): counts hold what the stores actually READ held. A store cut or not reached and no store
            # gave a file read whole, or no store asked could be searched: not counted (no number); a cut beside a
            # store that gave files read whole: the numbers are a lower bound, each store's part left out said.
            cut_seen = any(entry["state"] in ("older_not_read", "none_whole", "not_reached") for entry in read.values())
            if (cut_seen and not any(_contributed(entry) for entry in read.values())) or (read and all(
                    entry["state"] == "not_searched" for entry in read.values())):
                result = ({"schema_version": 1, "failures": None, "counted": False, "records": [],
                           "requested_limit": limit} if action == "failures" else
                          {"schema_version": 1, "event_types": None, "type_count": None, "counted": False,
                           "requested_limit": limit, "redaction": "event type names and counts only"})
            elif cut_seen or any(entry["state"] == "newest_not_read" for entry in read.values()):
                result.update(lower_bound=True, has_more=True)  # early1 (S1): what a carried index holds, at least.
        said = searched.get("index")
        if isinstance(said, dict) and "ran_out" in said:  # bud1 (U5): which budget applied, a fixed word.
            facts = (budget.said if budget is not None else None) or {}
            said.setdefault("budget", facts.get("budget", "default"))
            said.setdefault("budget_s", facts.get("budget_s", QUERY_BUDGET_SECONDS))
        # bud1 (U3, F4): a cut is a 408 without allow_partial whatever answered, for a read with its own time; the
        # default budget's index cut keeps its rows as before.
        if searched.get("cut_by_time") and not allow_partial and (budget is not None
                                                                   or searched.get("source") == "scan"):
            # R12: without allow_partial the 408 stays; the facts go in its message (the error has no details).
            raise ApplicationServiceError("logs.cancelled", _out_of_time(searched), status=408)
        fit = getattr(context, "tool_result_bytes", None)  # Source342a (X3): the calling tool's own limit.

        def _partial(result: dict[str, Any]) -> None:  # lf1 (fix 4): every action, as the contract says.
            if allow_partial:
                partial = (skipped_records or searched.get("cut_by_time") or searched.get("left_out")  # cut1 (C1)
                           or result.get("counted") is False)
                result.update(state="partial" if partial else "available", skipped_records=skipped_records)
        if result is not None and result.get("counted") is False:  # bud1 (F1): no number: said, in words too.
            result.update(record_count=0, omitted_for_size=0, has_more=True, searched=searched,
                          summary=NOT_COUNTED if (searched.get("index") or {}).get("state") == "cut"
                          else NOT_COUNTED_SCAN if searched.get("left_out") else NOT_COUNTED_UNSEARCHED)
            _partial(result)
            return result
        if result is not None and action == "failures":  # lf1: the counts, and the newest failures that fit.
            records, omitted_for_size = _bounded_records(tuple(result["records"]), maximum_bytes=maximum_bytes)
            result.update(records=list(records), record_count=len(records), omitted_for_size=omitted_for_size,
                          searched=searched)
            result["has_more"] = (result["failures"]["total"] > len(records) or bool(searched.get("cut_by_time"))
                                  or result.get("lower_bound") is True)
            _partial(result)
            # STEP1-D (D5, F5): the counts by kind in one plain sentence, saying so when they may be short (the
            # page's own test: a partial answer or a search cut by time).
            summary = failure_summary(result["failures"], cut=result.get("state") == "partial"
                                      or searched.get("cut_by_time") is True or result.get("lower_bound") is True)
            early = any(entry["state"] == "newest_not_read" for entry in read.values())
            if summary and result.get("lower_bound") is True and early and not searched.get("cut_by_time"):
                # early1 (S1): never a bare number, never "at least 0": what the carried index holds so far.
                head, _, kinds = failure_summary(result["failures"]).partition(": ")
                summary = ("None found so far: " + STILL_READING + "." if result["failures"]["total"] == 0
                           else f"At least {head.rstrip('.')}: {STILL_READING}." + (f" So far: {kinds}" if kinds else ""))
            elif summary and result.get("lower_bound") is True:  # cut1 (C1, K1): never a bare number, never "at least 0".
                found = (NONE_FOUND[0].upper() + NONE_FOUND[1:] + "." if result["failures"]["total"] == 0
                         else "At least " + summary.removesuffix(NOT_COMPLETE_WORDS).rstrip())
                summary = (found + " Left out: " + "; ".join(f"{store}: {why}" for store, why in sorted(
                    searched["left_out"].items())) + ". " + NOT_COMPLETE_WORDS)
            age = (searched.get("index") or {}).get("pass_age_s")
            if summary and type(age) is int and searched.get("source") == "index":
                # idx2 (R4): served from a pass that began N s ago: the last N s may not be counted (fixed words).
                summary += f" As of the search index's last pass, {age} s ago: failures since then may not be counted."
            if summary:
                result["summary"] = summary
            if fit is not None:
                _fit_failure_counts(result, fit)  # Fix 7
                _fit_records(result, fit)
            oldest = result["records"][0].get("occurred_at_ns") if result["records"] else None
            if result["has_more"] and type(oldest) is int:
                # Slice 4 review (8): older failures are read with action records, failed true and until_ns this exact
                # text: the oldest failure shown, kept in (rows of its time may be split), so read rows repeat once.
                result["next_until_ns_text"] = str(oldest)
            return result
        if result is not None:
            result["searched"] = searched
            _partial(result)
            if fit is not None:
                _fit_event_types(result, fit)
            return result
        queried = tuple(_with_failure(record) for record in queried)  # lf1: the reason in one place.
        records, omitted_for_size = _bounded_records(
            queried, maximum_bytes=maximum_bytes
        )
        result = {
            "schema_version": 1,
            "records": list(records),
            "record_count": len(records),
            "requested_limit": limit,
            "omitted_for_size": omitted_for_size,
            "has_more": omitted_for_size > 0 or len(queried) == limit or bool(searched.get("cut_by_time")),
            "redaction": "sanitized_before_durable_write",
            "searched": searched,
        }
        if include and _spent(budget):  # bud1 (F6): no other store is read either.
            result["other_stores"] = {"not_read": "the read's own time ran out in the search index first"}
        elif include:
            result["other_stores"] = _other_stores(include, sorted(ids or {task_id}), kinds)
        _partial(result)
        if fit is not None:
            _fit_records(result, fit)
        shown = len(result["records"])
        left_out = len(queried) - shown  # The page is the newest rows back without a gap.
        if left_out > 0:
            next_ns, next_known = queried[left_out - 1].get("occurred_at_ns"), True
        _next_page(result, next_ns, next_known)
        return result

    def _guardian_part(filters, event_type, correlation, task_id, check_cancelled, searched, stop_check, keep, tally):
        """Source347a: the guardian's rows for this search, and its entry in searched (stores when read, not_searched
        when not). Never fails the search: whatever goes wrong is said there and the other stores answer."""
        if task_id is not None or correlation:
            searched["not_searched"][GUARDIAN_STORE] = ("guardian rows carry no task IDs or correlation: search it by "
                                                        "time (since_ns, until_ns) and event type")
            _said_read(searched, GUARDIAN_STORE, "not_searched", "not_applicable")  # cut1 (K1)
            return []
        if stop_check is not None and stop_check():  # cut1 (C1): the time is gone: its 16 MiB are not read at all.
            searched["not_searched"][GUARDIAN_STORE] = ("the request's time ran out before the guardian log was read: "
                                                        "ask again (a narrower since_ns/until_ns reads less)")
            searched["cut_by_time"] = True  # cut1 (K2): a cut like the main log's.
            _said_read(searched, GUARDIAN_STORE, "not_reached", "time")
            return []
        was_cut = searched.get("cut_by_time") is True
        try:
            path = guardian_log_of()
            if path is None:
                searched["not_searched"][GUARDIAN_STORE] = "this AR has no Windows guardian log"
                _said_read(searched, GUARDIAN_STORE, "not_searched", "no_such_log")  # cut1 (K1)
                return []
            match = _scan_match(filters, None)
            rows, report = _read_guardian(Path(path), lambda row: (event_type is None or row.get("event_type")
                                                                    == event_type) and match(row),
                                          keep, check_cancelled, stop_check, tally)
        except ApplicationServiceError:
            _deadline_under_way(searched, GUARDIAN_STORE, 0, was_cut)  # tool1 (A)
            raise  # The request itself was cancelled.
        except Exception as error:
            searched["not_searched"][GUARDIAN_STORE] = "could not be read: " + type(error).__name__
            _said_read(searched, GUARDIAN_STORE, "not_searched", "error")  # cut1 (K1)
            return []
        if report.get("cut_by_time"):  # Fix G1: rows of a part-read file would move the cursor past unread rows.
            searched["not_searched"][GUARDIAN_STORE] = ("the request's time ran out before the guardian log was read: "
                                                        "ask again (a narrower since_ns/until_ns reads less)")
            searched["cut_by_time"] = True  # cut1 (K2): a cut like the main log's: the 408, or state partial.
            _said_read(searched, GUARDIAN_STORE, "none_whole", "time")
            return []
        if report["searched"]:
            searched["stores"][GUARDIAN_STORE] = report
            _said_read(searched, GUARDIAN_STORE, "whole", files_read=1)  # cut1 (K1)
        else:
            searched["not_searched"][GUARDIAN_STORE] = report["reason"]
            _said_read(searched, GUARDIAN_STORE, "not_searched", "no_such_log")  # cut1 (K1)
        return rows

    def _guardian_records(filters, event_type, keep, correlation, task_id, check_cancelled, searched, stop_check):
        rows = _guardian_part(filters, event_type, correlation, task_id, check_cancelled, searched, stop_check, keep,
                              None)
        if searched["stores"].get(GUARDIAN_STORE, {}).get("cut_by_limit"):
            searched["cut_by_limit"] = True
        return rows

    def _guardian_event_types(result, filters, event_type, limit, correlation, task_id, check_cancelled, searched,
                              stop_check):
        """Source347a: the guardian's event types counted into the list, one row per name (fix G3: a name main
        also has is added up, first and last time across both)."""
        counts: dict[str, list[int]] = {}

        def tally(row: dict[str, Any]) -> None:
            name = row.get("event_type") or "(event type withheld)"
            entry = counts.setdefault(name, [0, row["occurred_at_ns"], row["occurred_at_ns"]])
            entry[0] += 1
            entry[1], entry[2] = min(entry[1], row["occurred_at_ns"]), max(entry[2], row["occurred_at_ns"])
        # lf1: every filter, as for the other stores (the level filter matches no guardian row: they have none).
        _guardian_part(filters, event_type, correlation, task_id, check_cancelled, searched, stop_check, 0, tally)
        if not counts or GUARDIAN_STORE not in searched["stores"]:  # Fix G1: no counts from a part-read file.
            return
        merged = {row["event_type"]: dict(row) for row in result["event_types"]}
        for name, (count, first, last) in counts.items():  # Fix G3: one row per name.
            row = merged.setdefault(name, {"event_type": name, "count": 0, "first_ns": first, "last_ns": last})
            row.update(count=row["count"] + count, first_ns=min(row["first_ns"], first),
                       last_ns=max(row["last_ns"], last))
        rows = sorted(merged.values(), key=lambda row: (-row["count"], row["event_type"]))
        result["has_more"] = result["has_more"] or len(rows) > limit
        searched["cut_by_limit"] = searched.get("cut_by_limit") or len(rows) > limit
        result["event_types"] = rows[:limit]
        result["type_count"] = len(result["event_types"])

    def _out_of_time(searched: dict[str, Any]) -> str:
        said = searched.get("index") or {}
        if searched.get("source") == "index" and said.get("state") == "cut":  # bud1 (U2)
            return (f"Log query ran out of time in the search index (its {said.get('budget')} time, "
                    f"{said.get('budget_s')} s; the {said['ran_out']} query); the log files were not scanned. Ask "
                    "again with allow_partial=true for what was found, or with a later since_ns.")[:1024]
        parts = []
        for store, seen in searched.get("stores", {}).items():
            parts.append(f"{store}: {seen.get('files_read', 0)} files read whole, rows from "
                         f"{seen.get('covered_from_ns')} to {seen.get('covered_to_ns')}")
        parts += [f"{store}: {why}" for store, why in sorted((searched.get("left_out") or {}).items())
                  if store not in searched.get("stores", {})]  # cut1 (K2): a store not read whole, the guardian's too.
        reason = _first_cut(searched) or "time"  # cut1 (B): the first cut store's reason.
        return (("Log query ran out of time" if reason == "time" else f"Log query was cut short ({_CUT_WORDS[reason]})")
                + " before every file was read (" + "; ".join(parts) + "). Ask again with "
                "allow_partial=true for the rows found, or with a later since_ns.")[:1024]

    def _index_ready(searched: dict[str, Any], stores=(), budget=None) -> Any:
        if index is None:
            searched["index"] = {"state": "off", "why": "this AR runs no log search index"}
            return False
        try:
            # Rows written just before the search: one pass asked for now, waited for 2 s at most.
            wait = CATCH_UP_WAIT_SECONDS if budget is None else min(CATCH_UP_WAIT_SECONDS, budget.seconds())
            caught = index.catch_up(wait) if index.status()["running"] else False  # bud1 (F5): within the read's time.
            status = index.status()
            if status["running"] and status.get("ready") is False:  # Source342a (X1): no index file yet either.
                searched["index"] = {"state": "waiting", "why": "the index starts reading once AR serves"}
                return False
            if not os.path.exists(index.path):
                searched["index"] = {"state": "missing", "why": "the index file is not there yet"}
                return False
        except Exception as error:  # The index must never fail a search: the scan answers instead.
            searched["index"] = {"state": "unreadable", "why": type(error).__name__}
            return False
        if not status["running"]:
            searched["index"] = {"state": "not_running", "why": "the index thread is not running"}
            return False
        # idx2 (I2): a not-usable answer says why (reason), and gives the behind counts only when some are left, with
        # the age of the pass that counted them; never a last pass's 0/0 beside "not read".
        behind = status.get("behind") or {}
        counted = {"behind": behind, "pass_age_s": status.get("pass_age_s")} if any(behind.values()) else {}
        if status.get("caught_up") is False and status.get("carried") is True:
            # early1 (S1): a carried index answers at once from what it holds (counting rows of files still on disk
            # only), said as a lower bound; a new, rebuilt or unknown one (carried False or None) scans, as below.
            try:
                early = index.early(stores, budget)
            except (sqlite3.Error, IndexTimeout) as error:
                searched["index"] = {"state": "behind", "reason": "carried", "why": EARLY_WHY}
                if isinstance(error, IndexTimeout) and budget is not None:  # S3: bud1's cut, no scan.
                    _stop_if_cancelled(budget)
                    budget.ran_out = budget.ran_out or error.stage  # Spent: every action then says the cut (_spent).
                    return False
                searched["index"] = {"state": "error", "why": type(error).__name__
                                     + " while reading the index; the files were scanned instead"}
                return False
            if early is not None:
                facts = early.facts
                searched["index"] = {"state": "behind", "reason": "carried", "why": EARLY_WHY,
                                     "high_water_ns": dict(facts.get("high_water_ns") or {}),
                                     "files_left_out": dict(facts.get("files_left_out") or {})}
                if type(facts.get("listing_ms")) is int:  # row1 (R2): the listing's time, as early() measured it.
                    searched["index"]["listing_ms"] = facts["listing_ms"]
                return early
        if status.get("caught_up") is False:  # Fix Y3: the first reading of the old files; no search waits for it.
            searched["index"] = {"state": "behind", "reason": "first_reading", **counted, "first_reading": True,
                                 "why": "the index is still reading the old log files for the first time since AR "
                                        "started; the files were scanned"}
            return False
        if status["complete"]:  # idx2 (I1): a missed wait is not "behind": the last pass is recent and read all.
            searched["index"] = {"state": "complete"}
            if not caught:  # The answer is as of that pass: rows written since are not in it.
                searched["index"]["pass_age_s"] = status.get("pass_age_s")
            return index
        if counted:
            searched["index"] = {"state": "behind", "reason": "unread_at_last_pass", **counted,
                                 "why": "the index's last pass left rows unread; the files were scanned"}
        else:
            searched["index"] = {"state": "behind", "reason": "pass_stale", "pass_age_s": status.get("pass_age_s"),
                                 "why": f"the index's last pass ended {status.get('pass_age_s')} s ago and no new "
                                        "pass finished within the search's wait; the files were scanned"}
        return False

    def _below_floor(spans, filters) -> list[str]:
        """R8: stores where the question reaches below the index's floor while the log files reach further back."""
        since = filters["since_ns"]
        return [store for store, span in spans.items()
                if since is not None and since < span["floor_ns"]
                and span["logs_from_ns"] is not None and span["logs_from_ns"] < span["floor_ns"]]

    def _index_cut(stores, searched, budget, *, counted: bool, guardian: bool) -> None:
        """bud1 (U2, F1, F6, F7): an index statement ran out of this read's own time (the request's, or the run's): a
        cut, said once (state "cut", cut_by_time, the statement, which budget and the seconds that statement had);
        a count is not counted; no store's files are read, the guardian's included, each said."""
        searched["source"] = "index"
        searched["cut_by_time"] = True
        said = {key: value for key, value in (searched.get("index") or {}).items() if key != "pass_age_s"}
        facts = budget.said or {}
        said.update(state="cut", ran_out=budget.ran_out, budget=facts.get("budget", budget.word),
                    budget_s=facts.get("budget_s"),
                    why=f"the index's {budget.ran_out} query ran out of this read's time ({budget.word}): the answer "
                        "is cut; no log file was scanned instead")
        if counted:
            said["not_counted"] = True
        searched["index"] = said
        for store in stores:
            searched["stores"].setdefault(store, {"searched": False, "why": "the read's time ran out in the index first"})
            if store not in searched.get("read", {}):
                _said_read(searched, store, "not_reached", "time")  # cut1 (K1)
        if guardian and GUARDIAN_STORE not in searched["stores"]:
            searched["not_searched"][GUARDIAN_STORE] = "the read's time ran out in the search index first"
            if GUARDIAN_STORE not in searched.get("read", {}):
                _said_read(searched, GUARDIAN_STORE, "not_reached", "time")  # cut1 (K1)

    def _close_read(note: dict[str, Any], searched: dict[str, Any]) -> dict[str, Any]:
        """cut1 (K1): every store asked ends in exactly one state: a log this AR does not have is not searched
        (no_such_log); a log the index answered whole is whole; any other store left unsaid by a path that failed is
        not searched (error), or, after a cut (tool1 A: the deadline's 408 inside a read), not reached for the cut's
        reason."""
        read = searched.setdefault("read", {})
        said = searched.get("index") or {}
        answered = searched.get("source") == "index" and said.get("state") != "cut"
        for store in note.get("asked", ()):
            if store in read:
                continue
            if store != GUARDIAN_STORE and logs.get(store) is None:
                _said_read(searched, store, "not_searched", "no_such_log")
            elif store != GUARDIAN_STORE and answered and said.get("reason") == "carried":
                _said_read(searched, store, "newest_not_read", "index_catching_up")  # early1 (S1)
            elif store != GUARDIAN_STORE and answered:
                _said_read(searched, store, "whole")
            elif searched.get("cut_by_time") is True:
                _said_read(searched, store, "not_reached", _first_cut(searched) or "time")
            else:
                _said_read(searched, store, "not_searched", "error")
        return read

    def _index_search(stores, filters, pairs, event_type, correlation, limit, searched, budget=None, view=None):
        """The index's answer, or None when the scan must answer (the question reaches below a store's floor).
        early1: `view` is the index, or a carried index as it stands (EarlyRead)."""
        view = view if view is not None else index
        spans = view.span(stores, budget)
        early = getattr(view, "facts", None) is not None  # early1: a carried index as it stands.
        below = _below_floor(spans, filters)
        early_below = below if early else []  # early1 (S2): answered from the index all the same, the
        below = [] if early else below  # floor said (after the span is set); no scan.
        if below:
            _index_said(searched, {"state": "below_floor", "stores": below,
                                   "why": "the index left out rows older than since_ns (history days or disk cap); "
                                          "the files were scanned"})
            return None
        extent: dict[str, Any] | None = {} if pairs is not None else None
        queried, more, timed_out = view.search(
            stores=stores, since_ns=filters["since_ns"], until_ns=filters["until_ns"], level=filters["level"],
            component=filters["component"], outcome=filters["outcome"], event_type=event_type,
            event_type_prefix=filters["event_type_prefix"], contains=filters["contains"],
            task_pairs=pairs, correlation=correlation, limit=limit, extent=extent, failure=_failure_filters(filters),
            budget=budget)
        _index_span(stores, filters, searched, spans)
        _early_floor_said(spans, early_below, searched)  # early1 (S2)
        if extent and "ran_out" not in extent:  # Source342a (X4): the whole task's outline, whatever the limit cut.
            # Fix Y8: the span it counted. A page asked with until_ns counts only the rows up to it.
            searched["task_extent"] = {**extent, "since_ns": filters["since_ns"], "until_ns": filters["until_ns"],
                                       "note": "every row matching this search in the index, in the stores and the "
                                               "span asked (since_ns to until_ns; a page asked with until_ns counts "
                                               "only up to it); event types most rows first"}
        elif extent is not None:
            searched["task_extent"] = {"left_out": "the query's time ran out, or a correlation key is tested on the "
                                                   "rows themselves, before the task's rows were counted"}
        searched["cut_by_limit"] = more
        if timed_out:
            searched["cut_by_time"] = True
            searched["index"].setdefault("ran_out", "rows")  # Source345a
        elif extent and "ran_out" in extent:
            searched["index"].setdefault("ran_out", "extent")
        if len(queried) < limit and not early:
            _floor_notes(spans, filters, searched)
        return tuple(queried)

    def _early_floor_said(spans, below, searched) -> None:
        """early1 (S2): a store whose floor is above since_ns, answered early: its rows below the floor are not in."""
        for store in below:
            searched["stores"][store]["floor_note"] = (
                f"rows older than {spans[store]['floor_ns']} (the index's floor) are not in this answer: the index is "
                "still reading the newest rows; ask again once it has, with since_ns, to scan the files for them")

    def _floor_notes(spans, filters, searched) -> None:
        """With no since_ns, a store whose files reach below the index's floor is said to be searched above it."""
        if filters["since_ns"] is not None:
            return
        for store, span in spans.items():
            if span["floor_ns"] and span["logs_from_ns"] is not None and span["logs_from_ns"] < span["floor_ns"]:
                searched["stores"][store]["note"] = (
                    f"rows older than {span['floor_ns']} (the index's floor: history days or disk cap) were not "
                    "searched; ask with since_ns to scan the files for them")

    def _index_span(stores, filters, searched, spans) -> None:
        searched["source"] = "index"
        for store in stores:
            span = spans[store]
            low, high = span["from_ns"], span["to_ns"]
            if filters["since_ns"] is not None and low is not None:
                low = max(low, filters["since_ns"])
            if filters["until_ns"] is not None and high is not None:
                high = min(high, filters["until_ns"])
            searched["stores"][store] = {"searched": True, "covered_from_ns": low, "covered_to_ns": high,
                                         "floor_ns": span["floor_ns"],
                                         "note": "the index holds the history days within its disk cap"}
            if searched.get("index", {}).get("reason") == "carried":  # early1 (S1)
                searched["index"].setdefault("floor_ns", {})[store] = span["floor_ns"]

    def _scan(stores, filters, pairs, event_type, correlation, limit, include_archives, check_cancelled, searched,
              partial_options, stop_check, time_left=None):
        searched["source"] = "scan"
        match = _scan_match(filters, pairs)
        found, cut, late = [], False, None
        for store in stores:
            coverage: dict[str, Any] = {}
            if late:
                searched["stores"][store] = {"searched": False, "why": "the request's time ran out first"
                                             if late == "time" else f"{_CUT_WORDS[late]} first"}
                _said_read(searched, store, "not_reached", late)  # cut1 (K1)
                continue
            whole, was_cut = [0], searched.get("cut_by_time") is True
            try:
                found += logs[store].tail(limit=limit, event_type=event_type, correlation=correlation,
                                          include_archives=include_archives, cancel_check=check_cancelled,
                                          match=match, since_ns=filters["since_ns"], coverage=coverage,
                                          stop_check=stop_check, time_left=time_left,  # scan3
                                          newest_by_time=True,  # Source346a: pages go by time.
                                          file_done=lambda: whole.__setitem__(0, whole[0] + 1), **partial_options)
            except ApplicationServiceError:
                _deadline_under_way(searched, store, whole[0], was_cut)  # tool1 (A)
                raise
            cut = cut or coverage["cut_by_limit"]
            searched["stores"][store] = {"searched": True, "covered_from_ns": coverage["oldest_ns"],
                                         "covered_to_ns": coverage["newest_ns"], "files_read": coverage["files_read"],
                                         "files_skipped_by_time": coverage["files_skipped_by_time"]}
            _scan_work(searched["stores"][store], coverage)
            if coverage["cut_by_limit"]:
                searched["stores"][store]["note"] = "the limit was reached: older rows were not read"
            late = late or _store_read(searched, store, coverage)  # cut1 (K1, K8)
            if coverage["cut_by_time"]:
                searched["stores"][store]["note"] = ("the request's time ran out: older files were not read"
                                                     if late == "time" else f"{_CUT_WORDS[late]}: older files were not read")
        found.sort(key=lambda record: (record.get("occurred_at_ns") or 0))
        searched["cut_by_limit"] = cut or len(found) > limit
        if late:
            searched["cut_by_time"] = True
        return tuple(found[-limit:])

    def _index_counts(stores, filters, searched, ask, budget=None, view=None):
        """lf1: a count from the index (event types, failures), or None when the files must be scanned (said). bud1:
        _CUT when it ran out of the read's own time (said; nothing is scanned). early1: `view` as _index_search's."""
        view = view if view is not None else index
        try:
            spans = view.span(stores, budget)
            early = getattr(view, "facts", None) is not None  # early1: a carried index as it stands.
            below = _below_floor(spans, filters)
            early_below = below if early else []  # early1 (S2): answered from the index all the same, the
            below = [] if early else below  # floor said (after the span is set); no scan.
            if below:
                _index_said(searched, {"state": "below_floor", "stores": below,
                                       "why": "the index left out rows older than since_ns; the files were scanned"})
                return None
            answer = ask()
            _index_span(stores, filters, searched, spans)
            _early_floor_said(spans, early_below, searched)  # early1 (S2)
            if not early:
                _floor_notes(spans, filters, searched)  # Fix 3: counts say it too.
            return answer
        except ValueError:  # lf1: a correlation key only the rows show: never counted without it.
            _index_said(searched, {"state": "not_used", "why": "a correlation key the index does not hold is tested "
                                                              "on the rows themselves; the files were scanned"})
        except (sqlite3.Error, IndexTimeout) as error:  # R6/R11: the scan answers in this same call.
            if isinstance(error, IndexTimeout) and budget is not None:  # bud1 (U2): a cut, no scan.
                _stop_if_cancelled(budget)
                return _CUT
            _index_said(searched, {"state": "error", "why": type(error).__name__
                                   + " while reading the index; the files were scanned instead"})
            if isinstance(error, IndexTimeout):  # Source345a: the index query that ran out of time.
                searched["index"].setdefault("ran_out", error.stage)
        return None

    def _count_scan(stores, filters, pairs, event_type, correlation, include_archives, check_cancelled, searched,
                    partial_options, stop_check, total, make_part, time_left=None):
        """lf1: every matching row of the span counted, none kept; the same filters as a search. Fix 1: each file is
        counted into its own part (make_part()), merged into `total` only when tail() accepts the file whole
        (file_done): a file the time cut is left out of the counts as tail() leaves it out of its rows."""
        searched["source"] = "scan"
        match = _scan_match(filters, pairs)
        part, merged = [make_part()], [0]

        def tally(record: dict[str, Any]) -> bool:
            if match(record):
                part[0].add(record)
            return False  # Counted, never kept: every file in the span is read.

        def file_done() -> None:
            total.merge(part[0], -merged[0])  # Newer files are read first: a lower rank for each older one.
            merged[0] += 1
            part[0] = make_part()
        for position, store in enumerate(stores):
            coverage: dict[str, Any] = {}
            part[0] = make_part()
            began, was_cut = merged[0], searched.get("cut_by_time") is True
            try:
                logs[store].tail(limit=1, event_type=event_type, correlation=correlation,
                                 include_archives=include_archives, cancel_check=check_cancelled, match=tally,
                                 since_ns=filters["since_ns"], coverage=coverage, stop_check=stop_check,
                                 time_left=time_left, file_done=file_done, **partial_options)  # scan3
            except ApplicationServiceError:
                _deadline_under_way(searched, store, merged[0] - began, was_cut)  # tool1 (A)
                raise
            searched["stores"][store] = {"searched": True, "covered_from_ns": coverage["oldest_ns"],
                                         "covered_to_ns": coverage["newest_ns"],
                                         "files_read": coverage["files_read"]}
            _scan_work(searched["stores"][store], coverage)
            reason = _store_read(searched, store, coverage)  # cut1 (K1, K8): the counts hold the files read whole.
            if reason is not None:
                searched["cut_by_time"] = True
                searched["stores"][store]["note"] = ("the request's time ran out: older files were not counted"
                                                     if reason == "time"
                                                     else f"{_CUT_WORDS[reason]}: older files were not counted")
                for later in stores[position + 1:]:
                    searched["not_searched"][later] = ("the request's time ran out before this store was read"
                                                       if reason == "time"
                                                       else f"{_CUT_WORDS[reason]} before this store was read")
                    _said_read(searched, later, "not_reached", reason)
                break

    def _event_types(stores, filters, pairs, event_type, correlation, limit, usable, include_archives,
                     check_cancelled, searched, partial_options, stop_check, budget=None, time_left=None):
        """Event types with counts. lf1: every filter a search takes, on the index and on the scan alike."""
        found = _CUT if _spent(budget) else None
        if usable is not False and found is None:
            found = _index_counts(stores, filters, searched, lambda: usable.event_types(
                stores=stores, since_ns=filters["since_ns"], until_ns=filters["until_ns"],
                prefix=filters["event_type_prefix"], limit=limit, level=filters["level"],
                component=filters["component"], outcome=filters["outcome"], event_type=event_type,
                contains=filters["contains"], task_pairs=pairs, correlation=correlation,
                failure=_failure_filters(filters), budget=budget), budget, view=usable)
        if found is _CUT:  # bud1 (F1): not counted: no number and no list, said.
            return {"schema_version": 1, "event_types": None, "type_count": None, "counted": False,
                    "requested_limit": limit, "redaction": "event type names and counts only"}
        if found is not None:
            rows, more = found
        else:
            counted = _TypeTally()
            _count_scan(stores, filters, pairs, event_type, correlation, include_archives, check_cancelled, searched,
                        partial_options, stop_check, counted, _TypeTally, time_left=time_left)
            ordered = sorted(counted.counts.items(), key=lambda item: (-item[1][0], item[0]))
            rows = [{"event_type": name, "count": count, "first_ns": first, "last_ns": last}
                    for name, (count, first, last) in ordered[:limit]]
            more = len(ordered) > limit
        searched["cut_by_limit"] = more
        return {"schema_version": 1, "event_types": rows, "type_count": len(rows), "requested_limit": limit,
                "has_more": more or bool(searched.get("cut_by_time")),
                "redaction": "event type names and counts only"}

    def _failures(stores, filters, pairs, event_type, correlation, limit, usable, include_archives, check_cancelled,
                  searched, partial_options, stop_check, guardian, budget=None, time_left=None) -> _FailureTally | None:
        """lf1: the failures action's counts and newest rows, from the index or by one scan of the span. Fix 2: with
        the guardian's rows to add, the index's groups come whole and are cut once, after the merge."""
        tally = _FailureTally(limit)
        found = _CUT if _spent(budget) else None
        if usable is not False and found is None:
            found = _index_counts(stores, filters, searched, lambda: usable.failures(
                stores=stores, since_ns=filters["since_ns"], until_ns=filters["until_ns"], limit=limit,
                level=filters["level"], component=filters["component"], outcome=filters["outcome"],
                event_type=event_type, prefix=filters["event_type_prefix"], contains=filters["contains"],
                task_pairs=pairs, correlation=correlation, failure=_failure_filters(filters),
                groups=None if guardian else FAILURE_GROUPS, budget=budget), budget, view=usable)
        if found is _CUT:
            return None  # bud1 (F1): not counted (no number), said by the caller.
        if found is not None:
            tally.absorb(*found)
        else:
            _count_scan(stores, filters, pairs, event_type, correlation, include_archives, check_cancelled, searched,
                        partial_options, stop_check, tally, lambda: _FailureTally(limit), time_left=time_left)
        return tally

    def _expand(task_id: str, budget=None):
        """(pairs, values, kinds, report). The asked ID has no kind: it matches its value under any kind (R9)."""
        report: dict[str, Any] = {"asked": task_id}
        asked = [(None, task_id)]
        if index is None or not os.path.exists(getattr(index, "path", "")):
            report.update(searched_for=1, via="the ID alone (no search index to follow its ties)")
            return asked, {task_id}, {}, report
        found, cut, late, kinds = asked, False, False, {}
        try:
            found, cut, late = index.expand(asked, budget)
            if late and budget is not None:  # bud1 (F6): the read's own time ran out: the ties found are kept.
                raise IndexTimeout("ties")
            kinds = _kinds(found, budget)
            workflows = [value for value in kinds if "workflow_id" in kinds[value]][:MAX_WORKFLOWS_FOLLOWED]
            tied = []
            for workflow in workflows if delivery_ties is not None else ():
                try:
                    tied += [(kind, value) for kind, value in delivery_ties(workflow)
                             if isinstance(kind, str) and isinstance(value, str) and value]
                except Exception:  # A delivery root that can't be read leaves the ties the logs hold.
                    report["delivery_roots_unread"] = report.get("delivery_roots_unread", 0) + 1
            fresh = [pair for pair in dict.fromkeys(tied) if pair not in found and pair[1] != task_id]
            if fresh and not late:
                found, more, late = index.expand(found + fresh, budget)
                cut = cut or more
                if late and budget is not None:
                    raise IndexTimeout("ties")
                kinds = _kinds(found, budget)
        except Exception as error:  # Never a failed search for want of ties: the ID alone is searched, and said so.
            if budget is None or not isinstance(error, IndexTimeout):
                report.update(searched_for=1, via="the ID alone (its ties could not be read: "
                              + type(error).__name__ + ")")
                if isinstance(error, IndexTimeout):  # Source345a
                    report["ran_out"] = error.stage
                return asked, {task_id}, {}, report
            late = True  # bud1 (F6): out of the read's own time: the ties found so far are kept and said.
        values = set(value for _, value in found)
        report.update(searched_for=len(values), cut=cut, via="task_links and delivery roots",
                      workflows=len([value for value in values if "workflow_id" in kinds.get(value, ())]))
        if late:
            report["cut_by_time"] = True
            report["ran_out"] = (budget.ran_out if _spent(budget) else None) or "ties"  # Source345a
        return found, values, kinds, report

    def _kinds(pairs, budget=None) -> dict[str, list[str]]:
        """The kinds of each value: its own kind in a tie, and for the asked ID, the kinds its rows carry."""
        kinds: dict[str, set[str]] = {}
        for kind, value in pairs:
            if kind is not None:
                kinds.setdefault(value, set()).add(kind)
        unkinded = [value for kind, value in pairs if kind is None]
        for value, seen in index.kinds(unkinded, budget).items():
            kinds.setdefault(value, set()).update(seen)
        return {value: sorted(seen) for value, seen in kinds.items()}

    def _other_stores(include, ids: list[str], kinds) -> dict[str, Any]:
        result: dict[str, Any] = {}
        workflows = {value for value in ids if "workflow_id" in kinds.get(value, ("workflow_id",))}
        for name in include:
            try:
                if name == "event_store":
                    store = event_store_of() if event_store_of is not None else None
                    result[name] = (_read_event_store(store, ids, kinds, MAX_OTHER_ROWS) if store is not None
                                    else {"searched": False, "reason": "no event store in this AR"})
                elif name == "cli_jobs":
                    root = jobs_root_of() if jobs_root_of is not None else None
                    result[name] = (_read_cli_jobs(Path(root), workflows, MAX_OTHER_ROWS) if root is not None
                                    else {"searched": False, "reason": "no CLI job record in this AR"})
                else:
                    database = artifacts_database_of() if artifacts_database_of is not None else None
                    result[name] = (_read_artifacts(Path(database), ids, MAX_OTHER_ROWS) if database is not None
                                    else {"searched": False, "reason": "no artifact store in this AR"})
            except Exception as error:  # One store that can't be read never hides the others or the log rows.
                result[name] = {"searched": False, "reason": "could not be read: " + type(error).__name__}
        return result

    def _read_row(note: dict[str, Any], taken_ns: int, result: Any, error: BaseException | None) -> None:
        """cut1 (C2): one INFO row for a read that was not a plain complete index answer (a scan for any reason, a
        cut, a partial answer, an index time-out, a 408): what it asked, where it read, how far, in what time and what
        it answered. AR's own words and integers only: no query text, ID, path or file name. A plain complete index
        answer writes nothing (the page asks often). Every row goes to the reads log, the log of rows about reads, and
        none when this AR has no reads log: a read never changes the log it reads (self_build_tests/test_log_recovery
        guards it). Its case says which: degraded (a cut, a partial answer, a 408, an index time-out, a fallback after
        an index error) or complete_by_scan (nothing lost; kept only under the sampler's minute). Written here, never
        through the page-poll sampler, so a poll's cut is kept; never a failure block. A read refused before anything
        was read writes nothing. Never raises: a failure is counted."""
        searched = note.get("searched")
        if searched is None or getattr(error, "code", None) == "logs.invalid_request":
            return  # cut1 (K4): a refused request (tail()'s own refusal of an event_type included) writes no row.
        said = searched.get("index") if isinstance(searched.get("index"), Mapping) else {}
        left_out = searched.get("left_out") or {}
        answer = result if isinstance(result, Mapping) else {}
        cut = bool(searched.get("cut_by_time"))
        degraded = (error is not None or cut or bool(left_out) or "ran_out" in said or said.get("state") == "error"
                    or answer.get("state") == "partial" or answer.get("counted") is False)
        if not degraded and searched.get("source") == "index":
            return
        target = logs["reads"]
        if target is None:
            return
        if not degraded and page_poll_sample_seconds is None:
            return  # cut1 (K5): a complete scan's row is kept only under the sampler's minute.
        try:
            read = _close_read(note, searched)
            files: dict[str, dict[str, Any]] = {}
            for store in note["asked"]:
                entry, seen = read[store], searched.get("stores", {}).get(store)
                files[store] = {"state": entry["state"], **({"why": entry["why"]} if "why" in entry else {})}
                if type(entry.get("files_read")) is int:
                    files[store]["read_whole"] = entry["files_read"]
                if isinstance(seen, Mapping):  # tail()'s own facts (scan2): SCAN_FACTS and SCAN_WORK names only.
                    files[store].update({name: seen[name] for name in SCAN_FACTS if type(seen.get(name)) is int})
                    if isinstance(seen.get("work"), Mapping):
                        files[store].update({name: value for name, value in seen["work"].items()
                                             if name in SCAN_WORK and type(value) is int})
            code = getattr(error, "code", None)
            stopped = code == "logs.cancelled" and not cut
            # row1 (R1): stores left out only because a carried index is still reading its newest rows: no cut.
            early_only = (said.get("reason") == "carried" and not cut and error is None
                          and all(read.get(store, {}).get("state") == "newest_not_read" for store in left_out))
            details: dict[str, Any] = {
                "case": "degraded" if degraded else "complete_by_scan",
                "action": note["action"], "stores": list(note["asked"]), "source": searched.get("source") or "unset",
                "state": ("cancelled" if stopped else "cut" if cut else "error" if error is not None
                          else "partial" if left_out or answer.get("state") == "partial" else "complete"),
                "status": getattr(error, "status", 500) if error is not None else 200, "files": files,
                "cut": (None if early_only else "stop" if stopped else "index_time" if said.get("state") == "cut"
                        else (_first_cut(searched) or "time") if cut or left_out  # cut1 (B): the true reason.
                        else "index_time" if "ran_out" in said else None),
                "budget": note.get("budget"), "budget_s": note.get("budget_s"), "taken_s": round(taken_ns / 1e9, 3)}
            if isinstance(said.get("state"), str):
                details["index"] = said["state"]
            if said.get("reason") == "carried":  # early1 (S4): answered from a carried index as it stands.
                details["carried"] = True
                for name in ("high_water_ns", "files_left_out"):  # row1 (R2): per store, integers only.
                    if isinstance(said.get(name), Mapping):
                        details[name] = {store: value for store, value in said[name].items() if type(value) is int}
                if type(said.get("listing_ms")) is int:
                    details["listing_ms"] = said["listing_ms"]
            if isinstance(said.get("ran_out"), str):
                details["index_ran_out"] = said["ran_out"]
            if answer.get("counted") is False:
                details["counted"] = False
            else:
                count = ((answer.get("failures") or {}).get("total") if note["action"] == "failures"
                         else answer.get("type_count") if note["action"] == "event_types" else answer.get("record_count"))
                if type(count) is int:
                    details["count"] = count
                if answer.get("lower_bound") is True:
                    details["lower_bound"] = True
        except Exception as failure:  # lf6: counted, never raised: the answer is not failed by its own record.
            target.count_failure(READ_ROW_EVENT, failure)
            return
        if page_poll_sample_seconds is not None:
            # cut1 (K5, A): at most one row of a kind a minute (the page-poll sampler's minute), degraded rows too:
            # the first of a kind is written at once, repeats in the minute are counted on the next row of that kind.
            key = (details["case"], note["action"], tuple(note["asked"]), details["state"], details["cut"])
            now = time.monotonic_ns()
            with quiet_lock:
                last = quiet_last.get(key)
                if last is not None and now - last < page_poll_sample_seconds * 1e9:
                    quiet_skipped[key] = quiet_skipped.get(key, 0) + 1
                    return
                quiet_last[key] = now
                left = quiet_skipped.pop(key, 0)
            if left:
                details["rows_left_out"] = left
        try:
            target.emit(level="INFO", event_type=READ_ROW_EVENT, component="logs.read",
                        message="A log read that was not a plain complete index answer: what it read, how far and in "
                                "what time", details=details, outcome="completed")
        except Exception:
            pass  # cut1 (K7): emit counted its own failed write; the answer is not failed by its own record.

    def read(context: ApplicationServiceContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        """The read, and its row (cut1, C2) when it was not a plain complete index answer."""
        note: dict[str, Any] = {}
        began = time.monotonic_ns()
        try:
            result = _read(context, payload, note)
        except Exception as error:  # cut1 (K10): any failure after reading began leaves its row (no message in it).
            _read_row(note, time.monotonic_ns() - began, None, error)
            raise
        _read_row(note, time.monotonic_ns() - began, result, None)
        return result

    def stream(
        context: ApplicationServiceContext,
        payload: Mapping[str, Any],
        emit: Any,
    ) -> Mapping[str, Any]:
        result = read(context, payload)
        if "failures" in result:  # lf1: counts and their newest rows are one answer.
            emit(ApplicationServiceStreamEvent(1, "logs.failures", result))
            return {"delivered_records": 0, "selected_records": result["record_count"], "has_more": result["has_more"],
                    "omitted_for_size": result["omitted_for_size"], "searched": result["searched"]}
        if "records" not in result:  # Source340a: an event-type list is one answer, not a stream of rows.
            emit(ApplicationServiceStreamEvent(1, "logs.event_types", result))
            return {"delivered_records": 0, "selected_records": 0, "has_more": result["has_more"],
                    "omitted_for_size": 0, "searched": result["searched"]}
        delivered = 0
        for sequence, record in enumerate(result["records"], 1):
            if context.cancelled() or context.deadline_expired():
                break
            if not emit(
                ApplicationServiceStreamEvent(sequence, "logs.record", record)
            ):
                break
            delivered = sequence
        final = {
            "delivered_records": delivered,
            "selected_records": result["record_count"],
            "has_more": result["has_more"],
            "omitted_for_size": result["omitted_for_size"],
            "searched": result["searched"],
        }
        if "state" in result:
            final.update(
                state=result["state"],
                skipped_records=result["skipped_records"],
            )
        return final

    return ApplicationServiceBinding(
        "logs.read",
        read,
        lambda: ApplicationCapabilityStatus(
            "logs.read",
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Bounded records from the sanitized durable operation log are available"
            ),
        ),
        stream,
    )


__all__ = [
    "ACTIONS",
    "DEFAULT_LOG_RESPONSE_BYTES",
    "LOG_STORES",
    "MAX_LOG_RESPONSE_BYTES",
    "ON_DEMAND_FIELDS",
    "GUARDIAN_STORE",
    "OTHER_STORES",
    "STORE_NAMES",
    "build_log_application_service_binding",
    "guardian_log_path",
]
