"""Which logins can't take a call right now, and until when. It survives a restart.

`cooling` waits out a rate limit or repeated failures. `out` means the login has run out or lost its sign-in: it stays
out until a known reset or for a wait, then the next call tries it, so it comes back alone. A person's fix clears it
sooner, and so does any call that started after the mark and worked.
Expired marks are dropped when the saved file is read, so a stale mark never keeps a login out.
The module also remembers learned token-per-minute ceilings in memory; Source332a: model_request_context saves them
with the endpoint and model, and `ceiling` reads that after a restart.

Source332a (items 3 and 4): a wait takes the provider's own reset time when one is known (Claude's resets_at; a 429's
Retry-After or x-ratelimit-reset). With none known, the wait grows each time the same mark comes back after its wait
ended with no call working in between: a rate limit from 30 s doubling up to an hour, an out mark from an hour doubling
up to a day (the numbers are settings: ROUTE_WAIT_SETTINGS). So a mark that ended keeps its count (`strikes`), holding
nothing, until a call that started after it works or a person's fix clears it. More out reasons: `limit` (a login used
its allowance: out until the provider's reset), `balance` (account_facts read a zero balance) and `not_available`
(the provider says the account cannot make calls).

Source332a review:
- F2: a 429 on a hosted endpoint holds that route's model (provider, endpoint origin, model), not the provider. Account
  marks (401, 402, 403, a balance, Claude's account limits) stay on the login. A Claude limit on one model family
  holds the refused route's model until its reset. Every look (`left`, `held_note`, `out_note`, `overlay`) reads the
  login's mark and the asked model's mark together.
- F7, F8: every change starts from the saved file (read again when another process changed it) and is written by
  reading the file under a file lock and making this process's unsaved changes again over what was read (_replay),
  so two processes never lose or bring back each other's marks, and a call that worked never clears a mark newer than
  the one it compared. A look reads the file again when another process changed it.
  W19.5 (Shard 4 M1): the change is made under this process's lock alone; the file lock (up to LOCK_SECONDS), the read
  and the write follow under _io_lock with that lock let go, so a route pick or status read never waits on the disk.
  W19.5 review P1-1: what is kept unsaved is the change itself (its inputs), not the row it made, and each change's
  rule (a stronger live hold stays, a strike counts once, a clear takes only marks made before it) is decided again
  against the rows read under the file lock, so a short wait decided on a stale copy never erases a longer `out`
  hold another process saved meanwhile.
- F10: each mark set and each mark cleared is a durable row in AR's operation log (model_call_watch).

This steers route choice. A chat or worker already pinned to a route still makes its call. The endpoint pool keeps its
own cooldown per route.
"""
import contextvars
import json
import math
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .log_failure_note import note_failure
from .model_failure_steps import STOP

DEFAULT_SECONDS = 300  # Two failures in a row: a flat wait.
OUT_SECONDS = 3600
RATE_FIRST_SECONDS = 30  # Source332a review F3: a 429 with no reset starts at the pool's own 30 s.
RATE_CAP_SECONDS = 3600
OUT_CAP_SECONDS = 86400
MAX_RESET_SECONDS = 7 * 86400  # A provider's reset is used up to its longest named window, 7 days.
# Source332a review (the user: "anything that can be a user specified option for dynamic adaption is welcomed"): the
# waits are harness settings. field -> (environment name, default, lowest, highest). Read at each use from the saved
# settings (harness_settings_live), so a save applies without a restart. harness_settings validates and exports them.
ROUTE_WAIT_SETTINGS = {
    "balance_recheck_seconds": ("AR_HARNESS_BALANCE_RECHECK_SECONDS", 600, 60, 86400),
    "rate_wait_first_seconds": ("AR_HARNESS_RATE_WAIT_FIRST_SECONDS", RATE_FIRST_SECONDS, 1, 3600),
    "rate_wait_cap_seconds": ("AR_HARNESS_RATE_WAIT_CAP_SECONDS", RATE_CAP_SECONDS, 30, 86400),
    "out_wait_first_seconds": ("AR_HARNESS_OUT_WAIT_FIRST_SECONDS", OUT_SECONDS, 60, 86400),
    "out_wait_cap_seconds": ("AR_HARNESS_OUT_WAIT_CAP_SECONDS", OUT_CAP_SECONDS, 600, 7 * 86400),
    "reset_cap_days": ("AR_HARNESS_RESET_CAP_DAYS", MAX_RESET_SECONDS // 86400, 1, 31),
    # Source337a: a route is left once a step's time lost on it passes this share of its time working (0: never).
    "unreliable_lost_percent": ("AR_HARNESS_UNRELIABLE_LOST_PERCENT", 100, 0, 10000),
}
_MAX_STRIKES = 32
REPEAT_WINDOW_SECONDS = 300
# None of these says anything about the login. Source332a: a 429 is counted (note_call cools for it, before this).
_NOT_THE_LOGIN = STOP | {"capacity_exhausted", "cli_start_busy", "context_budget_exhausted", "model_configuration_changed",
                         "model_unloaded", "output_budget_exhausted", "provider_rate_limited", "request_too_large",
                         "task_timeout"}
_OUT_STATUS = frozenset({401, 402, 403})
COOLING_FIELDS = ("cooldown_state", "cooldown_reason", "cooldown_until", "cooldown_seconds",
                  "cooldown_scope", "cooldown_note", "held_note")
ROUTE_COOLDOWN_NOTE = "The provider's reset when it named one, otherwise the first wait after a rate limit setting."
_NOTES = {
    "rate_limited": "The provider reported a rate limit. Use another route, or this one when the wait ends.",
    "repeated_failures": "Calls on this login failed twice in a row. Use another route, or this one when the wait ends.",
    "account": "This login has run out or lost its sign-in. Use another route. It is tried again when the wait ends.",
    "limit": "This login has used its allowance. Use another route. It is tried again at the provider's reset.",
    "balance": "This account's balance is at zero. Use another route. The balance is checked again when the wait ends.",
    "not_available": "The provider says this account cannot make calls. Use another route. It is checked again when "
                     "the wait ends.",
    "unreliable": "A step lost more time failing and waiting on this route than it worked. Use another route, or this "
                  "one when the wait ends.",
}
# The words a held mark is shown with, before its local day and time.
_HELD_WORDS = {"rate_limited": "rate limited until", "repeated_failures": "resting after two failed calls until",
               "account": "out until", "limit": "out (allowance used) until", "balance": "out (balance at zero) until",
               "not_available": "out (the provider says this account cannot make calls) until",
               "unreliable": "left after failing more than working until"}
_OUT_REASONS = frozenset({"account", "limit", "balance", "not_available"})
_WAIT_REASONS = frozenset({"rate_limited", "limit"})
_lock = threading.RLock()
_io_lock = threading.Lock()  # W19.5: one writer at a time; taken before the file lock, never while _lock is held.
_rows = {}  # key -> mark. A login's key is its provider_id; a model's key is _model_key(...) (F2).
_ceilings = {}  # (provider_id, endpoint origin, model, login scope) -> tokens per minute (F5).
_last_failure = {}
# Source338a (C): what the last failure on each login was (when, code, status, its call's task IDs), so a mark for
# repeated failures can name both failures it counted in its log row. Never saved. The code also distinguishes an unconfirmed
# Antigravity signed-out strike from a transient call failure.
_last_failure_facts = {}
_COUNTED = contextvars.ContextVar("route_mark_counted_failures", default=None)
_path = None
_seen = None  # The saved file's (inode, time, size) when it was last read or written here.
# Second review S1, S2: the file lock waits this long at most; a change it couldn't save (the lock timed out, or the
# write failed) is kept here and made again over every later read of the file until a write works. W19.5 review P1-1:
# each entry is the change itself, a function making it on a rows dict from the inputs it was asked with, in order.
LOCK_SECONDS = 2.0
_unsaved = []
_held_notes = []  # (kind, error) met under _lock by _read and _file_lock: written by _write_held_notes after it.


def setting(name):
    """One of ROUTE_WAIT_SETTINGS: the saved value now (a start-up override still wins), else its default."""
    from .harness_settings_live import live_env
    env, default, low, high = ROUTE_WAIT_SETTINGS[name]
    try:
        value = int(live_env(env, name))
    except (TypeError, ValueError):
        return default
    return value if low <= value <= high else default


def _model_key(provider_id, origin, model):
    return json.dumps(["model", provider_id, origin or "", model], separators=(",", ":"))


def _parts(key):
    """(provider_id, origin, model) for a model's mark; None for a login's."""
    if not key.startswith("["):
        return None
    try:
        kind, provider_id, origin, model = json.loads(key)
    except (ValueError, TypeError):
        return None
    if kind != "model" or not all(isinstance(item, str) for item in (provider_id, origin, model)) or not model:
        return None
    return provider_id, origin, model


def _of(key, provider_id):
    parts = _parts(key)
    return key == provider_id or (parts is not None and parts[0] == provider_id)


def _matches(key, provider_id, model, origin):
    """The login's own mark, and the mark of the asked model (any origin when none is asked, or saved)."""
    if key == provider_id:
        return True
    parts = _parts(key)
    return (parts is not None and model is not None and parts[0] == provider_id and parts[2] == model
            and (origin is None or not parts[1] or parts[1] == origin))


def _usable(key, row):
    return (isinstance(key, str) and (not key.startswith("[") or _parts(key) is not None)
            and isinstance(row, dict) and row.get("state") in {"cooling", "out"} and row.get("reason") in _NOTES
            and type(row.get("until")) in (int, float) and type(row.get("seen_at")) in (int, float)
            and type(row.get("strikes", 1)) is int and row.get("strikes", 1) >= 1
            and type(row.get("wait_until", 0.0)) in (int, float) and type(row.get("wait_for", [])) is list)


def _kept(row, now):
    """A mark still holding, or one that ended but keeps its count for the next wait."""
    return row["until"] > now or "strikes" in row


def _stamp():
    try:
        found = _path.stat()
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns, found.st_size


def _read():
    if _path is None:
        return {}
    try:
        saved = json.loads(_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as noted:
        if not isinstance(noted, FileNotFoundError):  # No file yet is the normal first start, not a failure.
            _held_notes.append(("marks", noted))  # Written by _write_held_notes, once the lock is let go.
        return {}
    now = time.time()
    return ({key: row for key, row in saved.items() if _usable(key, row) and _kept(row, now)}
            if isinstance(saved, dict) else {})


def _write_held_notes():
    """The failures _read and _file_lock met while a lock was held, written now. Call it only with _lock let go."""
    while _held_notes:
        try:
            kind, error = _held_notes.pop(0)
        except IndexError:  # Another thread wrote the last one first.
            return
        if kind == "marks":
            note_failure("model_route_cooling.marks_read_failed",
                         "The saved route cooling marks could not be read; logins that were out or cooling may be "
                         "chosen again.",
                         component="model_route_cooling", error=error, code="marks_unreadable")
        else:
            note_failure("model_route_cooling.lock_unavailable",
                         "The cooling marks' lock file could not be opened; this process's own lock was used, "
                         "so another process may overwrite its marks.",
                         component="model_route_cooling", error=error, code="cooling_lock_unavailable")


def use_path(path):
    """Handed over once at start. Unset in tests and short-lived tools, which then keep memory only."""
    global _path, _seen
    _path = Path(path)
    with _lock:
        _seen = _stamp()
        rows = _read()
        _rows.clear()
        _last_failure.clear()
        _last_failure_facts.clear()
        _unsaved.clear()
        _rows.update(rows)
    _write_held_notes()  # With the lock let go.


def _refresh():
    """A look sees what another process saved: the file is read again when it changed (F7)."""
    if _path is None:
        return
    try:
        with _lock:
            _reload_if_changed()
    finally:
        _write_held_notes()  # With the lock let go.


def _reload_if_changed():
    """With _lock held: read the saved file again when another process changed it, this process's unsaved changes
    put back over it."""
    global _seen
    stamp = _stamp()
    if stamp == _seen:
        return
    _seen = stamp
    rows = _replay(_read())
    _rows.clear()
    _rows.update(rows)


def _replay(rows):
    """S2, W19.5 review P1-1: this process's changes not saved yet, made again in order over rows just read. Each
    change decides by its own rule against these rows, so a stronger or newer mark another process saved is kept by
    the rule that would have kept it had the change been made after it."""
    for change in list(_unsaved):
        change(rows)
    return rows


@contextmanager
def _file_lock():
    """Yields True when this process holds the file lock. S1: it waits LOCK_SECONDS at most, then yields False, so
    a hung holder never stalls a call or a route pick for longer."""
    try:
        import fcntl
    except ImportError:  # AR's server runs in its Linux distro; elsewhere this process's lock only.
        yield True
        return
    try:
        _path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(_path.with_name(_path.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as noted:
        _held_notes.append(("lock", noted))  # Written by _write_held_notes, once the lock is let go.
        yield True
        return
    try:
        deadline = time.monotonic() + LOCK_SECONDS
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(0.02)
        try:
            yield True
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _write(text):
    """Saving can't fail a call. True when the file was written. Called under the file lock."""
    try:
        _path.parent.mkdir(parents=True, exist_ok=True)
        temporary = _path.with_name(f"{_path.name}.{os.getpid()}.tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, _path)
        return True
    except OSError:
        return False


def _save():
    """Write this process's marks as they are (tests and tools)."""
    global _seen
    if _path is None:
        return
    with _io_lock, _file_lock() as locked:
        with _lock:
            if locked and _write(json.dumps(_rows, sort_keys=True)):
                _seen = _stamp()
                _unsaved.clear()
    _write_held_notes()  # With the lock let go.


def _flush():
    """W19.5 (Shard 4 M1): write the changes not saved yet. Under _io_lock and the file lock (never under _lock), the
    file is read, this process's unsaved changes are put over it (a newer row another process saved stays: S2) and it
    is written; _lock is taken only to merge in memory and to settle what was written. None when saved (or nothing
    was left to save), else the problem: "lock_timeout" or "write_failed"."""
    global _seen
    with _io_lock:
        with _lock:
            if not _unsaved:
                return None  # An earlier writer saved these changes with its own.
        with _file_lock() as locked:
            if not locked:
                return "lock_timeout"
            stamp, rows = _stamp(), _read()
            with _lock:
                # W19.5 review P1-1: every unsaved change decided again against the rows read under the file lock.
                written = list(_unsaved)
                rows = _replay(rows)
                _seen = stamp
                _rows.clear()
                _rows.update(rows)
                text = json.dumps(_rows, sort_keys=True)
            saved = _write(text)
            with _lock:
                if saved:
                    _seen = _stamp()
                    done = {id(change) for change in written}  # A change made while writing stays for its flush.
                    _unsaved[:] = [change for change in _unsaved if id(change) not in done]
    return None if saved else "write_failed"


def _not_saved(reason):
    try:
        from .model_call_watch import record_step
        record_step("model_route.not_saved", "A route mark was kept in memory only; it is saved at the next write",
                    None, {"reason": reason, "unsaved": len(_unsaved)}, reason)
    except Exception:
        pass


def _change(change):
    """One change to the record (F7, F8). `change(rows)` makes it on a rows dict from the inputs it was asked with and
    returns what its caller reports. Under _lock it is made in memory on what every process saved (the file is read
    again when another process changed it) and, when it changed anything, kept as not saved; _flush then writes it
    with _lock let go. W19.5 review P1-1: _flush reads the file under the file lock and makes every unsaved change
    again over those rows, so the hold, strike and clear rules decide against the latest saved marks. S1, S2: when the
    file lock times out, or the write fails, the change stays in memory, kept as not saved, and is written with the
    next change that can."""
    problem = None
    try:
        with _lock:
            if _path is None:
                return change(_rows)
            _reload_if_changed()
            before = {key: dict(row) for key, row in _rows.items()}
            result = change(_rows)
            changed = before != _rows
            if changed:
                _unsaved.append(change)
            pending = bool(_unsaved)  # This change, or one an earlier timeout or failed write left.
        problem = _flush() if pending else None
        if problem == "lock_timeout" and not changed:
            problem = None  # As before: a change that changed nothing reports no timeout for older changes.
    finally:
        _write_held_notes()  # With the lock let go: nothing here writes a log row under it.
    if problem is not None:
        _not_saved(problem)
    return result


def _record(provider_id, row):
    try:
        from .model_call_watch import record_route_state
        record_route_state(provider_id, row, _COUNTED.get())
    except Exception:
        pass


def _mark(provider_id, state, reason, seconds=None, *, grow=None, until=None, model=None, origin=None):
    """The wait ends at `until` (a provider's reset), else after `seconds`, else after a wait that grows: `grow` =
    (first wait, cap). Its count goes up only when the same mark comes back after its last wait ended, so failures of
    calls running side by side count once. A weaker mark on a stronger live one changes nothing."""
    key = provider_id if model is None else _model_key(provider_id, origin, model)
    source = "provider_reset" if until is not None else "set_wait" if seconds is not None else "growing_wait"
    now = time.time()
    restart_after = setting("rate_wait_cap_seconds") if reason == "unreliable" else None

    def change(rows):
        # W19.5 review P1-1: a pure rule on `rows`, made again over the latest saved rows when it is written.
        held = rows.get(key)
        live = held is not None and held["until"] > now
        prior = held.get("strikes") if held is not None and held["reason"] == reason else None
        if prior is not None and reason == "unreliable" and now - held["until"] > restart_after:
            prior = None  # Source337a R5: its last wait ended longer ago than the cap, so the count starts again.
        strikes = 1 if prior is None else min(_MAX_STRIKES, prior + (0 if live else 1))
        ends = until
        if ends is None:
            wait = seconds
            if wait is None:
                first, cap = grow
                wait = min(cap, first * 2 ** (strikes - 1))  # Second review S5: never past the cap.
            ends = now + wait
        # Source337a: a live "unreliable" mark is kept like an out mark against a cooling one, which can only lengthen it.
        keep_out = live and (held["state"] == "out" or (held["reason"] == "unreliable" and state != "out"))
        if keep_out and (state != held["state"] or reason != held["reason"]) and ends <= held["until"]:
            return None  # A live out mark already holds longer: nothing changes, nothing is recorded.
        # W19.5 review3 P1-1: a delayed mutation older than an already-live hold must never backdate seen_at or
        # replace the newer row's reason/strikes/facts; preserve the newer row and merge only an allowed deadline
        # extension (unless a stronger "out" hold is upgrading a non-"out" cooling mark).
        held_seen_at = held["seen_at"] if live else 0.0
        if live and held_seen_at > now and not (state == "out" and held["state"] != "out"):
            if ends <= held["until"]:
                return None
            row = dict(held)
            row["until"] = ends
            rows[key] = row
            return dict(row)
        row = dict(
            state=held["state"] if keep_out else state,
            reason=held["reason"] if keep_out else reason,
            until=max(ends, held["until"] if live else 0.0),
            seen_at=max(now, held_seen_at),
        )
        if keep_out:
            if "strikes" in held:
                row["strikes"] = held["strikes"]
        elif grow is not None:
            row["strikes"] = strikes
        elif prior is not None:
            row["strikes"] = prior
        if live and type(held.get("wait_until")) in (int, float):  # Source333a: a renewed mark keeps its wait.
            row["wait_until"] = held["wait_until"]
            if type(held.get("wait_for")) is list and row["reason"] in _WAIT_REASONS:  # Second review B4: and the one call it is for.
                row["wait_for"] = list(held["wait_for"])
        rows[key] = row
        return dict(row)

    row = _change(change)
    if row is None:
        return
    _record(provider_id, {"state": row["state"], "reason": row["reason"], "until": round(row["until"], 3),
                          "until_from": source, "wait_number": row.get("strikes"),
                          "scope": "login" if model is None else "model",
                          **({} if model is None else {"model": model, "origin": origin or None})})


def learn_ceiling(provider_id, tokens, *, origin=None, model=None, scope=None):
    """A refusal named the most tokens this route's model takes per minute, so a bigger request can never pass. In
    memory, by its whole key (F5); model_request_context also saves it with the endpoint and model."""
    with _lock:
        _ceilings[(provider_id, origin, model, scope)] = tokens


def forget_ceilings(provider_id, origin=None):
    """F5: a person's save or connection check of this endpoint forgets what refusals taught there."""
    with _lock:
        for key in [key for key in _ceilings if key[0] == provider_id and (origin is None or key[1] in (None, origin))]:
            del _ceilings[key]


def ceiling(provider_id, model=None, origin=None, scope=None):
    """The learned tokens-per-minute ceiling of this route's model, by its whole key (F5): the exact key first, else
    one learned for this provider and model where the asker doesn't know the origin or scope. After a restart, the
    saved one. Never the lowest of the provider's other models."""
    with _lock:
        held = _ceilings.get((provider_id, origin, model, scope))
        if held is None and model is not None:
            held = next((tokens for (provider, saved_origin, saved_model, saved_scope), tokens in _ceilings.items()
                         if provider == provider_id and saved_model == model
                         and (origin is None or saved_origin == origin) and (scope is None or saved_scope == scope)),
                        None)
    if held is not None or model is None:
        return held
    from .model_request_context import saved_ceiling
    return saved_ceiling(provider_id, model, origin=origin, scope=scope)


def _reset_time(reset_at):
    """A provider's reset time (Unix seconds) as a mark's end, at most the reset cap away. F6: a plain number above
    1e12 is milliseconds; a past or unreadable reset is none known (None: the growing wait)."""
    if type(reset_at) not in (int, float) or reset_at != reset_at:
        return None
    if reset_at > 1e12:
        reset_at = reset_at / 1000.0
    now = time.time()
    if not now < reset_at < float("inf"):
        return None
    return min(float(reset_at), now + setting("reset_cap_days") * 86400)


def cool(provider_id, seconds=None, reason="rate_limited", reset_at=None, *, model=None, origin=None):
    """A rate limit waits for the provider's reset when it is known, else a wait that grows on each repeat (F3: from
    30 s up to an hour). `seconds` sets the wait as given; a mark for repeated failures waits DEFAULT_SECONDS. With
    `model`, the mark holds that route's model only (F2)."""
    until = _reset_time(reset_at)
    if until is not None:
        _mark(provider_id, "cooling", reason, until=until, model=model, origin=origin)
    elif seconds is not None or reason not in ("rate_limited", "unreliable"):
        _mark(provider_id, "cooling", reason, DEFAULT_SECONDS if seconds is None else seconds, model=model,
              origin=origin)
    else:  # Source337a: an unreliable route's wait starts at the flat wait and doubles the same way.
        first = setting("rate_wait_first_seconds") if reason == "rate_limited" else DEFAULT_SECONDS
        _mark(provider_id, "cooling", reason, grow=(first, setting("rate_wait_cap_seconds")), model=model, origin=origin)


def unreliable(lost, worked, failed):
    """Source337a: whether a step leaves its route. After a repeat failure, the seconds the step lost there (failed
    calls and waits out of the route's own cooldown) pass `unreliable_lost_percent` of the seconds its calls worked.
    0: never."""
    percent = setting("unreliable_lost_percent")
    return percent > 0 and failed >= 2 and lost * 100 > percent * worked


def mark_out(provider_id, seconds=None, reset_at=None, reason="account", *, model=None, origin=None):
    """Out until the provider's reset when it is known, else a wait that grows on each repeat (from an hour up to a
    day). `seconds` sets the wait as given."""
    until = _reset_time(reset_at)
    if until is not None:
        _mark(provider_id, "out", reason, until=until, model=model, origin=origin)
    elif seconds is not None:
        _mark(provider_id, "out", reason, seconds, model=model, origin=origin)
    else:
        _mark(provider_id, "out", reason, grow=(setting("out_wait_first_seconds"), setting("out_wait_cap_seconds")),
              model=model, origin=origin)


# Claude's limits on one model family. F2: the cooling record now holds a model on its own, so a refusal for one holds
# the refused route's model until its reset; the login's other models stay free.
_ONE_MODEL_LIMITS = frozenset({"seven_day_opus", "seven_day_sonnet"})


def note_limit_refusal(provider_id, limit=None, *, model=None):
    """A login refused a call or job for its own limit; `limit` holds the facts of the REJECTED event (F1). Out until
    the reset that event named (Claude's resets_at). A one-model limit holds `model` only, when it is known. With no
    reset known, a rate limit's growing wait."""
    limit = limit if isinstance(limit, dict) else {}
    one_model = limit.get("rate_limit_type") in _ONE_MODEL_LIMITS and isinstance(model, str) and model
    target = {"model": model} if one_model else {}
    if _reset_time(limit.get("resets_at")) is not None:
        mark_out(provider_id, reset_at=limit["resets_at"], reason="limit", **target)
    else:
        cool(provider_id, **target)


def _clear(provider_id, by, gone):
    """F10: a mark cleared, and by what (person, call_worked, network_down)."""
    if gone:
        _record(provider_id, {"state": "clear", "by": by, "cleared": [
            {"reason": reason, "scope": "login" if _parts(key) is None else "model",
             **({} if _parts(key) is None else {"model": _parts(key)[2]})} for key, reason in gone]})


def clear(provider_id, *, by="person", model=None, origin=None):
    """A person fixed this login (every mark of it goes, its models' too), or a call made since the mark worked, so it
    needn't wait out the mark. With `model`, the login's own mark and that model's. W19.5 review P1-1: only marks made
    by the time of the clear go, so a mark another process saved after it stays when the clear is written."""
    now = time.time()
    with _lock:
        _last_failure.pop(provider_id, None)
        _last_failure_facts.pop(provider_id, None)

    def change(rows):
        gone = [(key, rows[key]["reason"]) for key in list(rows)
                if (_of(key, provider_id) if model is None else _matches(key, provider_id, model, origin))
                and rows[key]["seen_at"] <= now]
        for key, _ in gone:
            del rows[key]
        return gone

    _clear(provider_id, by, _change(change))


def forgive_since(provider_id, since):
    """Source253: failures while the host's network was down say nothing about this login. Drop the repeat count and
    a repeated-failures mark made since then; a rate-limit or account mark stays."""
    now = time.time()
    with _lock:
        _last_failure.pop(provider_id, None)
        _last_failure_facts.pop(provider_id, None)

    def change(rows):
        row = rows.get(provider_id)
        drop = row is not None and row["reason"] == "repeated_failures" and since <= row["seen_at"] <= now
        if drop:
            del rows[provider_id]
        return drop

    if _change(change):
        _clear(provider_id, "network_down", [(provider_id, "repeated_failures")])


def _clear_since(provider_id, started_at, model, origin):
    """F8: compare and clear under one lock. Only a mark made before the call began goes. Source337a: never an
    "unreliable" one; a route that fails every few calls would wipe it each time it worked. Its wait or a person ends it."""
    def change(rows):
        gone = [(key, row["reason"]) for key, row in list(rows.items())
                if _matches(key, provider_id, model, origin) and started_at > row["seen_at"]
                and row["reason"] != "unreliable"]
        for key, _ in gone:
            del rows[key]
        return gone

    _clear(provider_id, "call_worked", _change(change))


def note_call(provider_id, error, *, started_at=None, model=None, origin=None):
    """After every call on every route. It can't fail a call. `model` and `origin` name the route's model; a hosted
    endpoint gives both, and its 429 then holds that model only (F2). A CLI gives no origin: its limits are the
    login's."""
    try:
        if error is None:
            with _lock:
                _last_failure.pop(provider_id, None)
                _last_failure_facts.pop(provider_id, None)
            if started_at is None:
                return
            _refresh()
            with _lock:
                # A call that began before the mark can finish after it and prove nothing.
                stale = any(_matches(key, provider_id, model, origin) and started_at > row["seen_at"]
                            for key, row in _rows.items())
            if stale:
                _clear_since(provider_id, started_at, model, origin)
            return
        if getattr(error, "limit_noted", False) is True:
            return  # Second review S3: the adapter marked this refusal already (a one-model limit holds its model).
        code, status = getattr(error, "code", None), getattr(error, "status_code", None)
        reset_at = getattr(error, "reset_at", None)
        if status == 429 and code != "provider_account_unavailable":
            # Source332a (item 3): the provider's rate limit, saved, until its own reset when the reply gave one.
            per_model = isinstance(model, str) and bool(model) and isinstance(origin, str) and bool(origin)
            with _counting([_failure_facts(time.time(), code or "rate_limited", status)]):
                cool(provider_id, reset_at=reset_at, **({"model": model, "origin": origin} if per_model else {}))
            return
        if code is None or code in _NOT_THE_LOGIN:
            return
        now = time.time()
        facts = _failure_facts(now, code, status)
        if code == "provider_account_unavailable" or status in _OUT_STATUS:
            with _counting([facts]):
                mark_out(provider_id, reset_at=reset_at)
            return
        with _lock:
            last = _last_failure.pop(provider_id, None)
            before = _last_failure_facts.pop(provider_id, None)
            repeated = last is not None and now - last <= REPEAT_WINDOW_SECONDS
            if not repeated:
                _last_failure[provider_id] = now
                _last_failure_facts[provider_id] = facts
        if repeated:
            with _counting([row for row in (before, facts) if row]):
                cool(provider_id, reason="repeated_failures")
    except Exception as noted:
        note_failure("model_route_cooling.call_note_failed",
                     "A call's result could not be noted against its login; the login's mark may be unchanged.",
                     component="model_route_cooling", error=noted, code="call_note_failed",
                     correlation={"provider_id": provider_id})


def _failure_facts(now, code, status):
    """Source338a (C): one failure as a mark's log row names it. Typed fields only. Never raises."""
    try:
        from .operation_debug_log import current_task_ids
        ids = current_task_ids()
    except Exception:
        ids = {}
    return {"at": round(now, 3), "code": str(code)[:64], **({"status": status} if type(status) is int else {}), **ids}


@contextmanager
def _counting(rows):
    token = _COUNTED.set(rows)
    try:
        yield
    finally:
        _COUNTED.reset(token)


# Source327a (item 13): what a job's watch stops for by itself. None of them says anything about the login.
_JOB_OWN_STOPS = frozenset({"nothing_new", "long_command", "learned_quiet", "no_progress", "job_ceiling", "lease_end",
                            "looping", "waiting_for_input", "approval_requested", "disallowed_tool"})


# Source327a (review F3): the watch's stops for a model that could not be reached. They say something about a login
# only while the host's own network is up.
_JOB_CONNECTION_STOPS = frozenset({"never_connected", "connection_gone", "retrying"})


def note_job(provider_id, outcome, *, started_at=None, network_up=None, model=None):
    """Source327a (item 13): after every own-tools job that ran, what a call's end tells this record (note_call),
    told for the job. `outcome` is the job's own (cli_job_runner.JobOutcome): ok, code, stopped_by, cancel_reason,
    refused_limit. `model` is the route's model (a one-model limit holds it, F2).
    - ended ok: as a call that worked (a mark set before the job began is cleared).
    - provider_rate_limited: out until the reset of the rejected limit event, else a growing wait (F1).
    - a stop of the job's own watch for what the job did (_JOB_OWN_STOPS) or a cancel: nothing.
    - (review F3) a stop for a model that could not be reached (_JOB_CONNECTION_STOPS): counted only when
      `network_up()` answers True. Down, not known, or nobody to ask: nothing.
    - two unconfirmed Antigravity signed-out strikes within the repeat window mark the login out.
    - a model access refusal or unavailable model: no login strike.
    - every other code: as note_call takes that code from a call.
    A job that never ran has no outcome and never gets here. It can't fail a job."""
    try:
        if getattr(outcome, "ok", None) is True:
            note_call(provider_id, None, started_at=started_at, model=model)
            return
        code = getattr(outcome, "code", None)
        if (not isinstance(code, str) or getattr(outcome, "cancel_reason", None) is not None
                or getattr(outcome, "stopped_by", None) in _JOB_OWN_STOPS):
            return
        if code == "provider_failed" and getattr(outcome, "stopped_by", None) in (
                "model_access_refused", "model_unavailable"):
            return
        if code == "provider_rate_limited":
            with _counting([_failure_facts(time.time(), code, None)]):
                note_limit_refusal(provider_id, getattr(outcome, "refused_limit", None), model=model)
            return
        if getattr(outcome, "stopped_by", None) in _JOB_CONNECTION_STOPS and (
                not callable(network_up) or network_up() is not True):
            return
        if provider_id == "google.antigravity-cli" and code == "provider_account_unavailable":
            http_status = getattr(outcome, "http_status", None)
            status_code = http_status if type(http_status) is int else None
            if getattr(outcome, "stopped_by", None) == "signed_out" and status_code not in _OUT_STATUS:
                now = time.time()
                facts = _failure_facts(now, code, status_code)
                with _lock:
                    last = _last_failure.pop(provider_id, None)
                    before = _last_failure_facts.pop(provider_id, None)
                    prior_signed_out = isinstance(before, dict) and before.get("code") == code
                    repeated = prior_signed_out and last is not None and now - last <= REPEAT_WINDOW_SECONDS
                    if not repeated:
                        _last_failure[provider_id] = now
                        _last_failure_facts[provider_id] = facts
                if repeated:
                    with _counting([row for row in (before, facts) if row]):
                        mark_out(provider_id)
                return
            job_status = status_code if status_code in _OUT_STATUS else None
            note_call(provider_id, _JobEnd(code, status_code=job_status), started_at=started_at)
            return
        note_call(provider_id, _JobEnd(code), started_at=started_at)
    except Exception as noted:
        note_failure("model_route_cooling.job_note_failed",
                     "A job's end could not be noted against its login; the login's mark may be unchanged.",
                     component="model_route_cooling", error=noted, code="job_note_failed",
                     correlation={"provider_id": provider_id})


class _JobEnd:
    """A job's end code in the shape note_call reads an error in."""
    status_code = None

    def __init__(self, code, status_code=None):
        self.code = code
        self.status_code = status_code


def _held_detail(provider_id, model=None, origin=None):
    """Seconds left, reason, scope, Unix deadline and state of the longest applicable live mark."""
    _refresh()
    now = time.time()
    found = None
    with _lock:
        for key in [key for key in _rows if _matches(key, provider_id, model, origin)]:
            row = _rows[key]
            remaining = row["until"] - now
            if remaining <= 0:
                if "strikes" not in row:  # An ended mark with a count holds nothing but keeps the count.
                    del _rows[key]
                continue
            if found is None or remaining > found[0]:
                found = (remaining, row["reason"], "this_login" if _parts(key) is None else "this_model",
                         row["until"], row["state"])
    return found


def _held(provider_id, model=None, origin=None):
    held = _held_detail(provider_id, model, origin)
    return None if held is None else held[:3]


def note_wait(provider_id, model, until, origin=None, *, owner):
    """Source333a: the backup order's wait entry waits for this login (or its model) until `until` at most. Kept on
    each live mark that holds it, in the saved record, so a call on it waits and a restart keeps the wait. Second
    review B4: with the one call it is for (`owner`). How many marks keep it (0: the login was back first)."""
    now = time.time()

    def change(rows):
        keys = [key for key in rows if _matches(key, provider_id, model, origin) and rows[key]["until"] > now]
        if not keys or any(rows[key]["reason"] not in _WAIT_REASONS for key in keys):
            return 0
        for key in keys:
            rows[key]["wait_until"], rows[key]["wait_for"] = float(until), list(owner)
        return len(keys)

    return _change(change)


def end_wait(provider_id, model, owner, origin=None):
    """Second review B6: the wait for this call ended; no call waits on these marks again (their wait end stays, so the
    login is not waited for again while they last)."""
    def change(rows):
        for key in [key for key in rows if _matches(key, provider_id, model, origin)
                    and rows[key].get("wait_for") == list(owner)]:
            del rows[key]["wait_for"]

    _change(change)


def wait_limit(provider_id, model=None, origin=None, owner=None):
    """Source333a: the latest end of a backup wait kept on a live mark of this login or its model, or None. Second
    review B4: with `owner`, only a wait kept for that call."""
    _refresh()
    now = time.time()
    with _lock:
        live = [row for key, row in _rows.items()
                if _matches(key, provider_id, model, origin) and row["until"] > now]
        if owner is not None and any(row["reason"] not in _WAIT_REASONS for row in live):
            return None
        found = [row["wait_until"] for row in live if "wait_until" in row
                 and (owner is None or row.get("wait_for") == list(owner))]
    return max(found) if found else None


def local_time(moment, now=None):
    """"14:05" for a time today, "Thu 09:00" for a later day. Source335a X3: on the person's clock."""
    from .person_clock import local_time as on_the_person_s_clock
    return on_the_person_s_clock(moment, now)


def out_note(provider_id, model=None, origin=None):
    """While a login (or this route's model) is marked out, what to tell the person, with the local time it is tried
    again. Else None."""
    held = _held(provider_id, model, origin)
    if held is None or held[1] not in _OUT_REASONS:
        return None
    until = local_time(time.time() + held[0])
    return (f"{model or provider_id} ({provider_id}) is out until {until}: this call was not sent, "
            "so another route takes it")


def held_note(provider_id, model=None, origin=None):
    """While a login (or this route's model) is held, its plain words with the local day and time it is tried
    again. Else None."""
    held = _held_detail(provider_id, model, origin)
    return None if held is None else f"{_HELD_WORDS[held[1]]} {local_time(held[3])}"


def held_reason(provider_id, model=None, origin=None):
    """The reason of the longest live mark on this login or model, or None."""
    held = _held(provider_id, model, origin)
    return None if held is None else held[1]


def only_unreliable(provider_id, model=None, origin=None):
    """Source337a S1: the live marks on this login or model are the "unreliable" hold and nothing else."""
    _refresh()
    now = time.time()
    with _lock:
        return {row["reason"] for key, row in _rows.items()
                if row["until"] > now and _matches(key, provider_id, model, origin)} == {"unreliable"}


def left(provider_id, model=None, origin=None):
    held = _held(provider_id, model, origin)
    return 0.0 if held is None else held[0]


def cooling_telemetry(row):
    """Public hold facts. cooldown_until is Unix epoch seconds. Never copy arbitrary status text."""
    seconds = row.get("cooldown_seconds")
    if type(seconds) not in (int, float) or not 0 < seconds < math.inf:
        return {}
    result = {"cooldown_seconds": seconds}
    scope, state, reason = (row.get(key) for key in ("cooldown_scope", "cooldown_state", "cooldown_reason"))
    if scope in ("this_login", "this_model", "this_route"):
        result["cooldown_scope"] = scope
    if state in ("cooling", "out"):
        result["cooldown_state"] = state
    if isinstance(reason, str) and reason in _NOTES:
        result.update(cooldown_reason=reason, cooldown_note=_NOTES[reason])
    elif scope == "this_route":
        result["cooldown_note"] = ROUTE_COOLDOWN_NOTE
    until = row.get("cooldown_until")
    if type(until) in (int, float) and 0 < until < math.inf:
        try:
            clock = local_time(until)
        except (OverflowError, OSError, ValueError):
            return result
        result["cooldown_until"] = until
        if "cooldown_reason" in result:
            result["held_note"] = f"{_HELD_WORDS[reason]} {clock}"
    return result


def overlay(rows, configured, host=None):
    """Show a held login, or a held model, on its routes, in the fields the endpoint pool already uses. `host`
    gives an endpoint route's host by its ref (second review Q1: a model hold is kept per host)."""
    _refresh()
    now = time.time()
    with _lock:
        if not any(row["until"] > now for row in _rows.values()):  # An ended count holds nothing.
            return rows
    routes = {row['route_ref']: (row.get('provider_id'), row.get('model')) for row in configured()}
    shown = []
    for row in rows:
        provider_id, model = routes.get(row['route_ref'], (None, None))
        route_host = None if host is None else host(row['route_ref'])
        if provider_id is None:
            held = None
        else:
            candidates = []
            for candidate in (row.get('wire_model'), row.get('resolved_model'), model):
                if candidate is not None and candidate not in candidates:
                    candidates.append(candidate)
            if not candidates:
                candidates = [None]
            held = None
            for candidate in candidates:
                found = _held_detail(provider_id, candidate, route_host)  # Q1: on its own host.
                if found is not None and (held is None or found[3] > held[3]):
                    held = found
        shown.append({**row, 'available_capacity': 0, 'capacity_state': 'saturated',
                      **cooling_telemetry({'cooldown_seconds': max(0.001, round(held[0], 3)),
                                           'cooldown_scope': held[2], 'cooldown_reason': held[1],
                                           'cooldown_until': held[3], 'cooldown_state': held[4]})}
                     if held else row)
    return shown
