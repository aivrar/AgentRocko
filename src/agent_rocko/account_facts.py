"""Source332a (items 2 and 5): what AR knows about each hosted account and CLI login, saved across a restart.

- A balance, where the provider offers a check (DeepSeek's /user/balance today), with the time it was read. Before a
  call on that connection it is read again when the saved one is older than the recheck time (a harness setting, 10
  minutes by default; at most one try per recheck time), and after any 402. It goes through AR's own credential path:
  the HTTP adapter's own key, given to endpoint_account_balance, as the connection check does. A zero balance, or the
  provider saying the account cannot make calls, marks the provider out (model_route_cooling, reason "balance" or
  "not_available") until a check shows funds, and a call is refused before anything is sent.
  Review F4: only a reading made in this check or within the recheck time steers. A re-read that fails makes the
  balance unknown (the reading is kept, with the time the check failed), and the call goes.
- Claude's rate-limit facts (status, rate_limit_type, resets_at, utilization, overage_status), per provider and limit
  kind, as the SDK reports them on its own rate-limit events. Kept until their reset passes.
Both are shown to the person and to Rocko (note()). Nothing saved here is a credential: no key, header, account id or
response text. Saving can't fail a call. Unset in tests and short-lived tools (use_path), which keep memory only.
Review F7: a save merges with the file by newest time under a file lock, so two processes keep each other's facts;
a look reads the file again when another process changed it. W19.5 (Shard 4 M1): a change is made in memory under
_lock; the file lock (up to LOCK_SECONDS), the read and the write follow under _io_lock with _lock let go, so a look
never waits on the disk. W19.5 (Shard 4 M2): a reading that did not refuse is re-read in the background when it is
due; the call waits at most REVALIDATE_WAIT_SECONDS for it instead of the whole check.
Review F10: a balance read (its value, or that it failed), a refusal before sending, and a change in Claude's limit
status or kind are durable rows in AR's operation log (model_call_watch.record_step).
B1 (2026-11-16): pace() reads a login's own pace for the "let AR decide" choice of cli_route_spread.
"""
import contextvars
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

RECHECK_SECONDS = 600  # The default; model_route_cooling.setting("balance_recheck_seconds") is what is used.
CHECK_SECONDS = 3.0
REVALIDATE_WAIT_SECONDS = 0.25  # W19.5: how long a call on an older, non-refusing reading waits for its re-read.
_LIMIT_STATUS = frozenset({"allowed", "allowed_warning", "rejected"})
# Each limit kind: its words, and its window in minutes when the kind itself names one. One table, so a kind can't
# be named and lack its window (B1 fix 6). Source334a: primary/secondary are Codex's and Grok's, which send minutes.
_LIMIT_KINDS = {"five_hour": ("5-hour limit", 300), "seven_day": ("weekly limit", 10080),
                "seven_day_opus": ("weekly Opus limit", 10080), "seven_day_sonnet": ("weekly Sonnet limit", 10080),
                "overage": ("extra-usage limit", None), "primary": ("usage limit", None),
                "secondary": ("second usage limit", None)}
_LIMIT_WORDS = {kind: words for kind, (words, _) in _LIMIT_KINDS.items()}
_lock = threading.RLock()
_io_lock = threading.Lock()  # W19.5: one writer at a time; taken before the file lock, never while _lock is held.
_balances = {}  # provider_id -> {"observed_at": s, "is_available": bool, "balances": [...], "failed_at"?: s}
_limits = {}  # provider_id -> {limit kind: {"status", "resets_at", "utilization", "overage_status", "seen_at"}}
_tried = {}  # provider_id -> monotonic time of the last balance check (memory)
_checking = {}  # provider_id -> a lock, so calls side by side make one check
_path = None
_seen = None
# Second review S1, S2: the file lock waits this long at most. Facts it couldn't save (the lock timed out, or the
# write failed) are kept here and merged over every later read of the file until a write works.
LOCK_SECONDS = 2.0
_unsaved = ({}, {})  # (provider_id -> balance row, (provider_id, limit kind) -> limit row)


def recheck_seconds():
    from .model_route_cooling import setting
    return setting("balance_recheck_seconds")


def _clean_balance_row(row):
    if (not isinstance(row, dict) or type(row.get("observed_at")) not in (int, float)
            or type(row.get("is_available")) is not bool or not isinstance(row.get("balances"), list)
            or not 1 <= len(row["balances"]) <= 4
            or ("failed_at" in row and type(row["failed_at"]) not in (int, float))):
        return None
    for item in row["balances"]:
        if (not isinstance(item, dict) or set(item) != {"currency", "total"}
                or not re.fullmatch("[A-Z]{3}", str(item["currency"]))
                or not re.fullmatch(r"-?\d{1,12}(?:\.\d{1,12})?", str(item["total"]))):
            return None
    clean = {"observed_at": float(row["observed_at"]), "is_available": row["is_available"],
             "balances": [dict(item) for item in row["balances"]]}
    if "failed_at" in row and row["failed_at"] > row["observed_at"]:
        clean["failed_at"] = float(row["failed_at"])
    return clean


def clean_limit(value):
    """Claude's rate-limit facts in their typed form, or None. Read from the worker's output, so nothing else passes."""
    if not isinstance(value, dict):
        return None
    status = value.get("status")
    if not isinstance(status, str) or status not in _LIMIT_STATUS:
        return None
    facts = {"status": status}
    rate_limit_type = value.get("rate_limit_type")
    if isinstance(rate_limit_type, str) and rate_limit_type in _LIMIT_WORDS:
        facts["rate_limit_type"] = rate_limit_type
    overage_status = value.get("overage_status")
    if isinstance(overage_status, str) and overage_status in _LIMIT_STATUS:
        facts["overage_status"] = overage_status
    resets = value.get("resets_at")
    if type(resets) in (int, float) and resets > 1e12:
        resets = resets / 1000  # Milliseconds, if a later CLI sends them so.
    if type(resets) in (int, float) and 1e9 < resets < 1e10:
        facts["resets_at"] = int(resets)
    used = value.get("utilization")
    if type(used) in (int, float) and 0 <= used <= 1.5:
        facts["utilization"] = round(float(used), 4)
    minutes = value.get("window_minutes")
    if type(minutes) is int and 0 < minutes <= 527040:  # Source334a: a window up to a year.
        facts["window_minutes"] = minutes
    return facts


def refusing(facts):
    """Review F1: these facts refuse work: rejected, with no extra usage carrying the work on."""
    return (isinstance(facts, dict) and facts.get("status") == "rejected"
            and facts.get("overage_status") not in ("allowed", "allowed_warning"))


def _clean_limit_row(row):
    facts = clean_limit(row)
    if facts is None or type(row.get("seen_at")) not in (int, float):
        return None
    return {**facts, "seen_at": float(row["seen_at"])}


def _stamp():
    try:
        found = _path.stat()
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns, found.st_size


def _read():
    if _path is None:
        return {}, {}
    try:
        saved = json.loads(_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(saved, dict):
        return {}, {}
    balances, limits = {}, {}
    for provider_id, row in (saved.get("balances") or {}).items() if isinstance(saved.get("balances"), dict) else ():
        clean = _clean_balance_row(row)
        if isinstance(provider_id, str) and clean is not None:
            balances[provider_id] = clean
    for provider_id, kinds in (saved.get("limits") or {}).items() if isinstance(saved.get("limits"), dict) else ():
        if isinstance(provider_id, str) and isinstance(kinds, dict):
            rows = {kind: _clean_limit_row(row) for kind, row in kinds.items() if kind in (*_LIMIT_WORDS, "any")}
            rows = {kind: row for kind, row in rows.items() if row is not None}
            if rows:
                limits[provider_id] = rows
    return balances, limits


def _take(balances, limits):
    _balances.clear()
    _limits.clear()
    _balances.update(balances)
    _limits.update(limits)


def use_path(path):
    """Handed over once at start."""
    global _path, _seen
    _path = Path(path)
    with _lock:
        _seen = _stamp()
        _unsaved[0].clear()
        _unsaved[1].clear()
        _take(*_read())
        _tried.clear()


def _refresh():
    """F7: a look sees what another process saved."""
    global _seen
    if _path is None:
        return
    with _lock:
        stamp = _stamp()
        if stamp != _seen:
            _seen = stamp
            _take(*_merge_unsaved(*_read()))


@contextmanager
def _file_lock():
    """Yields True when this process holds the file lock; S1: after LOCK_SECONDS, False."""
    try:
        import fcntl
    except ImportError:
        yield True
        return
    try:
        _path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(_path.with_name(_path.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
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


def _merge_unsaved(balances, limits):
    """S2: facts not saved yet, merged over what was read by newest time, as a save merges."""
    for provider_id, row in _unsaved[0].items():
        if provider_id not in balances or _newest(row) >= _newest(balances[provider_id]):
            balances[provider_id] = row
    for (provider_id, kind), row in _unsaved[1].items():
        kinds = limits.setdefault(provider_id, {})
        if kind not in kinds or row["seen_at"] >= kinds[kind]["seen_at"]:
            kinds[kind] = row
    return balances, limits


def _newest(row):
    return max(row.get("observed_at", 0.0), row.get("failed_at", 0.0))


def _stage(balance_rows=(), limit_rows=()):
    """With _lock held, beside the change in memory: the change, kept as not saved until a write saves it (S2)."""
    for provider_id, row in balance_rows:
        _unsaved[0][provider_id] = row
    for provider_id, kind, row in limit_rows:
        _unsaved[1][(provider_id, kind)] = row


def _save():
    """F7: merge the staged changes with the file by newest time, under a file lock, then keep the merged facts here.
    W19.5 (Shard 4 M1): call it with _lock let go. The file lock, read and write run under _io_lock; _lock is taken
    only to merge in memory and to settle what was written, so a look never waits on the disk."""
    global _seen
    if _path is None:
        return
    with _io_lock:
        with _lock:
            if not (_unsaved[0] or _unsaved[1]):
                return  # An earlier writer saved these changes with its own.
        problem = "lock_timeout"
        with _file_lock() as locked:
            if locked:
                read = _read()
                with _lock:
                    balances, limits = _merge_unsaved(*read)
                    written = (dict(_unsaved[0]), dict(_unsaved[1]))
                    text = json.dumps({"balances": balances, "limits": limits}, sort_keys=True)
                try:
                    _path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = _path.with_name(f"{_path.name}.{os.getpid()}.tmp")
                    temporary.write_text(text, encoding="utf-8")
                    os.replace(temporary, _path)
                    with _lock:
                        _seen = _stamp()
                        for table, staged in zip(_unsaved, written):
                            for key, row in staged.items():
                                if table.get(key) is row:  # A change staged while writing waits for its own save.
                                    del table[key]
                        _take(*_merge_unsaved(balances, limits))
                    problem = None
                except OSError:
                    problem = "write_failed"
        with _lock:
            unsaved = len(_unsaved[0]) + len(_unsaved[1])
    if problem is not None:  # S1, S2: kept here (the caller's memory has it) and saved by the next write.
        _record("account.not_saved", "Account facts were kept in memory only; they are saved at the next write",
                None, {"reason": problem, "unsaved": unsaved}, problem)


def _record(event_type, message, provider_id, details, outcome):
    try:
        from .model_call_watch import record_step
        record_step(event_type, message, provider_id, details, outcome)
    except Exception:
        pass


# Balances --------------------------------------------------------------------------------------------------------

def note_balance(provider_id, reading, *, _on_published=None):
    """Keep a reading from endpoint_account_balance.observe_account_balance; None (no reading) changes nothing."""
    try:
        if not isinstance(reading, dict) or type(reading.get("observed_at_ns")) is not int:
            return
        row = _clean_balance_row({"observed_at": reading["observed_at_ns"] / 1e9,
                                  "is_available": reading.get("is_available"),
                                  "balances": [{"currency": item.get("currency"), "total": item.get("total_balance")}
                                               for item in reading.get("balance_infos") or ()
                                               if isinstance(item, dict)]})
        if row is None:
            return
        with _lock:
            held = _balances.get(provider_id)
            if held is None or _newest(row) >= _newest(held):
                _balances[provider_id] = row
                _stage([(provider_id, row)])
        if _on_published is not None:
            _on_published()
        _save()
        _record("account.balance_read", "A balance was read", provider_id,
                {"is_available": row["is_available"], "balances": row["balances"]}, "read")
    except Exception:
        pass


def _note_failed_check(provider_id, why=None, *, _on_published=None):
    """F4: a re-read that failed makes the balance unknown: the last reading stays, with the time the check failed.
    Source335a X2: the row says why (a kind from endpoint_account_balance, never a value)."""
    now = time.time()
    with _lock:
        held = _balances.get(provider_id)
        if held is not None:
            row = {**held, "failed_at": now}
            _balances[provider_id] = row
            _stage([(provider_id, row)])
    if _on_published is not None:
        _on_published()
    if held is not None:
        _save()
    _record("account.balance_read", "A balance check failed; the balance is unknown", provider_id,
            {"is_available": None, "balances": None, "why": why}, "failed")


def balance(provider_id):
    _refresh()
    with _lock:
        row = _balances.get(provider_id)
        return None if row is None else {**row, "balances": [dict(item) for item in row["balances"]]}


def at_zero(row):
    return row is not None and all(float(item["total"]) <= 0 for item in row["balances"])


def refused_by(row):
    """F4: why this reading refuses calls: "balance" (at zero), "not_available" (the provider says the account cannot
    make calls, with funds left), or None."""
    if row is None:
        return None
    if at_zero(row):
        return "balance"
    return "not_available" if not row["is_available"] else None


def _steers(row, now=None):
    """F4: only a reading made within the recheck time steers, and not one a later check failed to confirm."""
    now = time.time() if now is None else now
    return row is not None and "failed_at" not in row and now - row["observed_at"] < recheck_seconds()


class _Scope:
    def __init__(self, seconds):
        self.deadline = time.monotonic() + seconds

    def is_set(self):
        return time.monotonic() >= self.deadline

    def remaining(self):
        return max(0.0, self.deadline - time.monotonic())


def _base(endpoint):
    base = str(endpoint or "").rstrip("/")
    for suffix in ("/chat/completions", "/models"):
        if base.endswith(suffix):
            base = base[:-len(suffix)].rstrip("/")
    return base


def _read_now(adapter, *, _on_published=None):
    """Read the balance now with the adapter's own key and keep the reading, or that the read failed (F4)."""
    from .endpoint_account_balance import read_account_balance
    route = adapter.route
    reading, why = read_account_balance(_Scope(CHECK_SECONDS), provider_id=route.provider_id,
                                        endpoint=_base(route.endpoint), secret=getattr(adapter, "_api_key", None))
    if reading is None:
        _note_failed_check(route.provider_id, why, _on_published=_on_published)
        return False
    note_balance(route.provider_id, reading, _on_published=_on_published)
    return True


def _claim_recheck(provider_id, held):
    """W19.5: whether a re-read of `held` is due (no reading, a failed re-read, or older than the recheck time) and
    was not tried within the recheck time; claims the try under _lock, so calls side by side start one.
    Returns (claimed, previous_tried) so a failed background thread launch can release the claim."""
    recheck = recheck_seconds()
    due = held is None or "failed_at" in held or time.time() - held["observed_at"] >= recheck
    now = time.monotonic()
    with _lock:
        tried = _tried.get(provider_id)
        if not due or (tried is not None and now - tried < recheck):
            return False, tried
        _tried[provider_id] = now
        return True, tried


def _release_recheck_claim(provider_id, previous_tried):
    with _lock:
        if previous_tried is None:
            _tried.pop(provider_id, None)
        else:
            _tried[provider_id] = previous_tried


def _revalidate(adapter, gate, done):
    """W19.5 (Shard 4 M2): one background re-read; skipped when another check already runs (it saves what it reads).
    Bounded by the check's own CHECK_SECONDS. Never raises.
    W19.5 review P2-3: signal `done` as soon as the reading is published in memory (before disk persistence)."""
    try:
        if gate.acquire(blocking=False):
            try:
                _read_now(adapter, _on_published=done.set)
            finally:
                gate.release()
    except Exception:
        pass
    finally:
        done.set()


def _check(adapter, *, force):
    """Read the balance now with the adapter's own key when it is due (or forced). Returns the saved row when it
    steers (F4), else None: no reading, an old one, or one whose re-read failed.
    W19.5 (Shard 4 M2): stale-while-revalidate. A reading that did not refuse is re-read in a background thread when
    it is due, and the call waits for that at most REVALIDATE_WAIT_SECONDS (an older reading never steers, F4, so a
    slow check lets the call go). Only no reading, a refusing one, or a forced check (after a 402) waits for the whole
    check here."""
    route = adapter.route
    provider_id = route.provider_id
    with _lock:
        gate = _checking.setdefault(provider_id, threading.Lock())
    if not force:
        held = balance(provider_id)
        if held is not None and refused_by(held) is None:
            claimed, previous_tried = _claim_recheck(provider_id, held)
            if claimed:
                done = threading.Event()
                try:
                    threading.Thread(target=contextvars.copy_context().run, args=(_revalidate, adapter, gate, done),
                                     name="ar-balance-recheck", daemon=True).start()
                except BaseException:
                    _release_recheck_claim(provider_id, previous_tried)
                    raise
                done.wait(REVALIDATE_WAIT_SECONDS)
                # W19.5 review P2-3: always re-read current in-memory balance after either wait outcome so a
                # refusal already published in memory is never ignored while disk persistence is still running.
                held = balance(provider_id)
            return held if _steers(held) else None
    if not gate.acquire(timeout=CHECK_SECONDS + 1):
        held = balance(provider_id)  # Another call is checking; it saves what it reads.
        return held if _steers(held) else None
    try:
        held = balance(provider_id)
        if not force and not _claim_recheck(provider_id, held)[0]:
            return held if _steers(held) else None
        if force:
            with _lock:
                _tried[provider_id] = time.monotonic()
        if not _read_now(adapter):
            return None
        held = balance(provider_id)
        return held if _steers(held) else None
    finally:
        gate.release()


def _checked(route):
    from .model_provider import _official_deepseek
    return _official_deepseek(route)


def _hold(provider_id, reason, row):
    """Out for the recheck time, then read again. A provider already held out for this reason is not marked again,
    so a pinned route's repeated refusals write one record."""
    from .model_route_cooling import held_reason, mark_out
    if held_reason(provider_id) == reason:
        return
    mark_out(provider_id, seconds=recheck_seconds(), reason=reason)
    _record("account.refused_before_sending", "A call was refused before anything was sent", provider_id,
            {"reason": reason, "read_at": round(row["observed_at"], 3), "balances": row["balances"]}, reason)


def _words(provider_id, reason, row):
    from .model_route_cooling import local_time
    funds = ", ".join(f"{item['total']} {item['currency']}" for item in row["balances"])
    read = local_time(row["observed_at"])
    if reason == "not_available":
        return (f"The provider says this {provider_id} account cannot make calls (balance {funds}, read at {read}), "
                "so this call was not sent; another route takes it, and the account is checked again later")
    return (f"The {provider_id} balance was at zero when read at {read}, so this call was not sent; another route "
            "takes it, and the balance is read again later")


def check_before_call(adapter):
    """Before a call on a connection whose provider offers a balance check. A reading that steers and refuses (zero,
    or not available): marked out for the recheck time (then checked again) and refused here, before anything is
    sent. A check that fails says nothing; the call goes."""
    try:
        if not _checked(adapter.route) or not getattr(adapter, "_api_key", None):
            return
        row = _check(adapter, force=False)
        reason = refused_by(row)
    except Exception:
        return
    if reason is not None:
        provider_id = adapter.route.provider_id
        _hold(provider_id, reason, row)
        from .model_provider import ModelProviderError
        raise ModelProviderError("provider_account_unavailable", _words(provider_id, reason, row))


def after_402(adapter):
    """After a 402 on such a connection: read the balance now. True when the reading refuses calls (then marked out
    for the recheck time, so the caller skips the 402's own out mark)."""
    try:
        if not _checked(adapter.route) or not getattr(adapter, "_api_key", None):
            return False
        row = _check(adapter, force=True)
        reason = refused_by(row)
        if reason is not None:
            _hold(adapter.route.provider_id, reason, row)
            return True
    except Exception:
        pass
    return False


# Claude's limit facts --------------------------------------------------------------------------------------------

def note_limit(provider_id, facts):
    """Keep Claude's last rate-limit facts for this provider, per limit kind. Never fails a call. F10: a change of
    status or a new limit kind is recorded."""
    try:
        facts = clean_limit(facts)
        if facts is None or not isinstance(provider_id, str):
            return
        kind = facts.get("rate_limit_type", "any")
        row = {**facts, "seen_at": time.time()}
        _refresh()
        with _lock:
            old = (_limits.get(provider_id) or {}).get(kind)
            _limits.setdefault(provider_id, {})[kind] = row
            _stage(limit_rows=[(provider_id, kind, row)])
        _save()
        if old is None or old.get("status") != facts["status"] or old.get("overage_status") != facts.get(
                "overage_status"):
            _record("account.limit_facts", "The login's limit status changed", provider_id,
                    {key: facts.get(key) for key in ("status", "rate_limit_type", "resets_at", "utilization",
                                                     "overage_status", "window_minutes")}, facts["status"])
    except Exception:
        pass


def _percent(used):
    return f"{used * 100:.0f}%"


def notes(provider_id, now=None):
    """Plain words for what is known: Claude's limits whose reset is still ahead, and a saved balance."""
    from .model_route_cooling import local_time
    _refresh()
    now = time.time() if now is None else now
    found = []
    with _lock:
        kinds = dict(_limits.get(provider_id) or {})
        row = _balances.get(provider_id)
    for kind, facts in sorted(kinds.items()):
        resets = facts.get("resets_at")
        if resets is not None and resets <= now:
            continue
        name = _LIMIT_WORDS.get(kind, "usage limit")
        when = "" if resets is None else f", resets {local_time(resets, now)}"
        if facts["status"] == "rejected":
            extra = "; extra usage carries on" if not refusing(facts) else ""
            found.append(f"{name} reached{when}{extra}")
        elif "utilization" in facts:
            found.append(f"{_percent(facts['utilization'])} of the {name} used{when}")
        elif facts["status"] == "allowed_warning":
            found.append(f"near the {name}{when}")
    if row is not None:
        funds = ", ".join(f"{item['total']} {item['currency']}" for item in row["balances"])
        checked = f"checked {local_time(row['observed_at'], now)}"
        if "failed_at" in row:
            found.append(f"balance unknown (a check failed at {local_time(row['failed_at'], now)}; "
                         f"last read {funds}, {checked})")
        elif refused_by(row) == "balance":
            found.append(f"balance at zero ({checked})")
        elif refused_by(row) == "not_available":
            found.append(f"the provider says this account cannot make calls (balance {funds}, {checked})")
        else:
            found.append(f"balance {funds} ({checked})")
    return found


def near_limit(provider_id, now=None):
    """Review F11: Claude reported allowed_warning for a limit whose reset is still ahead. Second review S4: the
    reset must be known; a warning with none never passes a login over."""
    _refresh()
    now = time.time() if now is None else now
    with _lock:
        kinds = list((_limits.get(provider_id) or {}).values())
    return any(facts["status"] == "allowed_warning" and facts.get("resets_at") is not None
               and facts["resets_at"] > now for facts in kinds)


def pace(provider_id, now=None):
    """B1 (the user, 2026-11-16: "let AR decide"): the login's own pace, with no fixed number. Each limit whose reset
    is still ahead and whose facts were seen within the recheck time counts (older facts are still shown by notes(),
    never used here). With share used u, window w and reset r, the share of the window passed is e = 1 - (r - now)/w;
    at this pace the limit runs out before its reset when u > e. A limit already used up runs out. A limit with no
    pace known counts only when the CLI itself warned.
    Returns "runs_out" (some limit runs out first), "warned" (none does; one with no pace known was warned about),
    "lasts" (every limit with a pace lasts to its reset) or None (nothing fresh is known)."""
    _refresh()
    now = time.time() if now is None else now
    fresh = recheck_seconds()
    with _lock:
        kinds = list((_limits.get(provider_id) or {}).items())
    found = set()
    for kind, facts in kinds:
        resets = facts.get("resets_at")
        if resets is None or resets <= now or now - facts["seen_at"] >= fresh:
            continue
        minutes = facts.get("window_minutes") or _LIMIT_KINDS.get(kind, (None, None))[1]
        if facts["status"] == "rejected":
            found.add("runs_out")
        elif "utilization" in facts and minutes:
            passed = min(max(1 - (resets - now) / (minutes * 60), 0.0), 1.0)
            found.add("runs_out" if facts["utilization"] > passed else "lasts")
        elif facts["status"] == "allowed_warning":
            found.add("warned")
    return next((word for word in ("runs_out", "warned", "lasts") if word in found), None)


def note(provider_id):
    """notes() as one line, or None."""
    try:
        found = notes(provider_id)
    except Exception:
        return None
    return "; ".join(found) or None
