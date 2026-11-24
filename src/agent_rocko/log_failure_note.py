"""Slice 6: the one shared way a source place writes why its work failed.

A place that handles a failure itself (it carries on without the thing, answers a default, raises another error in its
place, keeps the reason only in another store, or hands it back to its caller) calls note_failure() as one line in its
except block. The row's `failure` block follows log_failure's rules (failure_fields). The place's behaviour stays as it
was: this only writes, never raises and never changes what the block returns.

log_failure stays the pure rules file the log's readers import; this emitter and its log lookup live here. The log is
the one AR hands model_call_watch at serve start (model_call_watch.app_log()), imported lazily, so importing this module
pulls in nothing else; in tests and short-lived tools there is none and nothing is written.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Mapping
from typing import Any

from .log_failure import FACT_NAMES, _code_value, failure_fields

# One row per key (event, code and the IDs it names) a minute; the repeats between are counted on the next.
NOTE_REPEAT_SECONDS = 60.0
NOTE_PLACES_KEPT = 1024
NOTE_FACTS_KEPT = 16
# The flood guard: one (event, code) writes rows for at most this many different IDs a minute; past it, counted.
NOTE_KEYS_PER_CODE = 32
_DEFAULT_WORDS = "A step of AR's work failed"
_places: dict[tuple[str, str, str], list] = {}  # (event, code, IDs' digest) -> [last written at, counted since]
_codes: dict[tuple[str, str], list] = {}  # (event, code) -> [window start, keys written in it, counted past it]
_evicted = [0]  # Counts of entries pushed out of the bounds: written on the next row of any place, as their own field.
_lock = threading.Lock()


def _fact(value):
    """A typed fact: a bool, a whole number, a finite number or a code token. Anything else (text, a path, a list)
    is not written."""
    if value is None or isinstance(value, bool) or type(value) is int:
        return value
    if type(value) is float:
        return value if value == value and abs(value) != float("inf") else None
    return _code_value(value)


def _bound(table: dict, now: float, count_at: int) -> None:
    """Keeps `table` under NOTE_PLACES_KEPT: the expired entries go first, then the oldest; their counts (at index
    `count_at`) are kept for the next row."""
    if len(table) < NOTE_PLACES_KEPT:
        return
    for name in [name for name, kept in table.items() if now - kept[0] >= NOTE_REPEAT_SECONDS]:
        _evicted[0] += table.pop(name)[count_at]
    if len(table) >= NOTE_PLACES_KEPT:
        _evicted[0] += table.pop(min(table, key=lambda name: table[name][0]))[count_at]


def _repeats(key: tuple[str, str, str]) -> tuple[int, int, list] | None:
    """None when the line is counted, not written: the same key (event, code and the IDs it names) wrote less than
    NOTE_REPEAT_SECONDS ago, or its (event, code) already wrote NOTE_KEYS_PER_CODE different keys this minute. Else
    (counted since of this key plus its (event, code)'s counted others, counted ones pushed out of the bounds from
    anywhere, the key's new entry): _unwrite() takes them back when the row could not be written."""
    now = time.monotonic()
    with _lock:
        seen = _places.get(key)
        if seen is not None and now - seen[0] < NOTE_REPEAT_SECONDS:
            seen[1] += 1
            return None
        code_key = key[:2]
        window = _codes.get(code_key)
        if window is None:
            _bound(_codes, now, 2)
            window = _codes[code_key] = [now, 0, 0]
        elif now - window[0] >= NOTE_REPEAT_SECONDS:
            window[0], window[1] = now, 0
        if window[1] >= NOTE_KEYS_PER_CODE:
            window[2] += 1
            return None
        window[1] += 1
        if seen is None:
            _bound(_places, now, 1)
        counted, dropped = (0 if seen is None else seen[1]) + window[2], _evicted[0]
        window[2], _evicted[0] = 0, 0
        entry = _places[key] = [now, 0]
        return counted, dropped, entry


def _unwrite(key: tuple[str, str, str], counted: int, dropped: int, entry: list) -> None:
    """The row was not written: the key's entry comes out (its next line writes) and the counts go back."""
    with _lock:
        if _places.get(key) is entry:
            del _places[key]
        window = _codes.get(key[:2])
        if window is not None:
            window[1] = max(0, window[1] - 1)
            window[2] += counted + entry[1]
        else:
            dropped += counted + entry[1]
        _evicted[0] += dropped


def _correlation_id(value):
    """An ID as a code token: a code token as it is, a whole number as its digits, any other text as "h-" and 16 hex
    of its sha256 (two different IDs stay two keys; the text itself is never written). Anything else: None."""
    if isinstance(value, bool):
        return None
    if type(value) is int:
        return str(value)
    if isinstance(value, str) and value:
        return _code_value(value) or "h-" + hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16]
    return None


def note_failure(event_type: str, words: str, *, component: str, error: BaseException | None = None,
                 code: str | None = None, kind: str | None = None, outcome: str = "failed",
                 correlation: Mapping[str, Any] | None = None, log=None, **facts) -> None:
    """One WARNING row saying why a place's work failed, through the app's operation log (`log`, else
    model_call_watch.app_log(); with none, nothing is written).

    `words` is a fixed sentence the caller writes as a literal: never built from an error, a path, a prompt, a reply or
    any value. The block's code is the place's fixed `code`, else the error's own code attribute, else its class; its
    kind is `kind`, else read from the code or the class; never the error's text. `facts` are typed values only (a
    bool, a number or a code token; anything else is dropped, at most NOTE_FACTS_KEPT); the six failure facts
    (log_failure.FACT_NAMES) go into the block. `correlation` holds IDs: a code token, a whole number (written as its
    digits) or other text (written as "h-" and a hash, never the text). One row per (event, code, the correlation's IDs)
    a minute, at most NOTE_KEYS_PER_CODE different IDs per (event, code); the ones between are counted on the next row
    (repeats_not_written; counts pushed out of the bounds from other places: repeats_dropped_elsewhere). A row the log
    could not write leaves no trace in the guard: the next line writes. Callable as one line in an except block: it never raises an error of its own (the caller's
    error stays the one raised) and never changes what the block returns; a stop that arrives during the write
    (KeyboardInterrupt, SystemExit, a cancel) is not the log's failure and passes through."""
    try:
        if log is None:
            from .model_call_watch import app_log
            log = app_log()
        if log is None:
            return
        block = failure_fields(error, kind=kind, code=code,
                               words=words if isinstance(words, str) and words else _DEFAULT_WORDS,
                               **{name: _fact(facts.pop(name)) for name in FACT_NAMES if name in facts})
        kept_correlation = {name: kept for name, kept in ((name, _correlation_id(value))
                                                          for name, value in (correlation or {}).items())
                            if isinstance(name, str) and kept is not None}
        ids = hashlib.sha256(json.dumps(sorted(kept_correlation.items())).encode()).hexdigest()[:16]
        key = (event_type, block["failure"]["code"], ids)
        found = _repeats(key)
        if found is None:
            return
        repeats, dropped, entry = found
        details = {}
        for name, value in facts.items():
            kept = _fact(value)
            if kept is not None and len(details) < NOTE_FACTS_KEPT:
                details[name] = kept
        if repeats:
            details["repeats_not_written"] = repeats
        if dropped:
            details["repeats_dropped_elsewhere"] = dropped  # Counted lines of other places, pushed out of the bounds.
        details.update(block)
        try:
            log.emit(level="WARNING", event_type=event_type, component=component, message=block["failure"]["words"],
                     correlation=kept_correlation, details=details, outcome=outcome)
        except BaseException:
            _unwrite(key, repeats, dropped, entry)  # Not written: the next line of this key writes, with the counts.
            raise
    except Exception:
        pass  # A stop that arrives during the write (KeyboardInterrupt, SystemExit, a cancel) passes through.


__all__ = ["NOTE_FACTS_KEPT", "NOTE_KEYS_PER_CODE", "NOTE_PLACES_KEPT", "NOTE_REPEAT_SECONDS", "note_failure"]
