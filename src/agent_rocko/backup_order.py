"""Source333a (baby step 5, with the hosted endpoints, paid and free): one backup order for chat backups, workflow
recovery's pool and reviewers alike.

A person picks it on the Saved connections page (harness setting `backup_order`, read live, so a change applies to
the next backup without a restart). Its entries, in order:
- `cli`: the CLI logins; `paid`: hosted routes labelled metered; `unlabelled`: hosted routes with no label;
  `free`: hosted routes labelled free tier or trial; `local`: routes that keep the work on this machine;
- a route's own ref, for that route alone;
- `wait_cli:N`: wait up to N minutes for a CLI login, only when one's back time is known and inside N minutes;
  otherwise it is skipped at once.
A route the order leaves out is never a backup. A paid entry is the person's consent to paid backups; an order with
none never spends. "As today", the code default, is no order at all: chat backup and recovery keep today's exact
paths (its money rule, paid reviewer backups). The user's rule stays everywhere: a free or trial route gets a backup,
never a retry (workflow_failure_recovery, model_failure_steps).

The wait: only for a CLI login's own route held for a rate limit or a used allowance (second review B3). The chosen
login's live cooling mark keeps the wait's latest end and the one call it is for (model_route_cooling.note_wait;
B4: the step's or the chat's own call, named by its agent's session and step), so that call waits on the route's own
line (gateway_cli_routes) with its budget clock held, until the login is back, Stop, the lease or the wait's end.
Every other call on that login behaves as before. A restart keeps it, because the mark is saved. A login already
waited for is not waited for again while its mark lasts, and a step or chat turn waits at most once for a login (N1:
the login that just failed may be the one). One start and one end row per wait, with its true reason, and a skip
with its reason, are kept in AR's operation log (Source332a review F10's rule; B6).
"""
# Placed again 2026-11-14: the first start failed the model-mount check (WSL restart dropped the binds), not this code.
from __future__ import annotations

import contextvars
import json
import os
import re
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager

ORDER_ENV = "AR_HARNESS_BACKUP_ORDER"
SETTING = "backup_order"
AS_TODAY = "as_today"
WAIT_MINUTES = 10
MAX_WAIT_MINUTES = 60
GROUPS = ("cli", "paid", "unlabelled", "free", "local")
PRESETS = {
    "strongest_first": ("cli", f"wait_cli:{WAIT_MINUTES}", "paid", "unlabelled", "free", "local"),
    "free_first": ("cli", "free", "unlabelled", "paid", "local"),
    "no_spending": ("cli", f"wait_cli:{WAIT_MINUTES}", "free", "local"),
}
CHOICES = (AS_TODAY, *PRESETS)
_WAIT = re.compile(r"wait_cli:([0-9]{1,2})\Z")
_REF = re.compile(r"(?:endpoint:|model-route:)[A-Za-z0-9._:/-]{1,240}\Z")
MAX_ENTRIES = 16
WAIT_REASONS = frozenset({"rate_limited", "limit"})  # Second review B3: the only holds a wait is for.
# Second review B4: the call running on this thread, named by its agent's session and its step (None for a chat
# turn). A wait is kept for one such call; every other call on that login behaves as before.
_CALLER = contextvars.ContextVar("backup_order_wait_caller", default=None)
_lock = threading.Lock()
_open = {}  # B6: the waits started and not ended yet, by their call, so each ends once with its true reason.
_waited = OrderedDict()  # N1: a step or chat turn waits once per login (F2); the newest 1024 are kept in memory.


@contextmanager
def calling_for(owner):
    token = _CALLER.set(None if owner is None else list(owner))
    try:
        yield
    finally:
        _CALLER.reset(token)


def waited(*keys):
    """N1: True when one of these steps or chat turns (or the call running now) already waited once."""
    with _lock:
        if any(json.dumps(list(key)) in _waited for key in keys):
            return True
    return False


def parse(value):
    """The entries of a saved value: a preset's name, or a custom order (entries split by commas or spaces). None for
    "as today". Raises ValueError for anything else, so a bad value is never saved."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("The backup order must be a preset name or a list of entries")
    text = value.strip()
    if text in ("", AS_TODAY):
        return None
    if text in PRESETS:
        return PRESETS[text]
    entries = tuple(part for part in re.split(r"[\s,]+", text) if part)
    waits = [entry for entry in entries if _WAIT.match(entry)]
    for entry in entries:
        found = _WAIT.match(entry)
        if not (entry in GROUPS or _REF.match(entry) or (found and 1 <= int(found.group(1)) <= MAX_WAIT_MINUTES)):
            raise ValueError(f"Unknown backup order entry: {entry[:80]}")
    if not entries or len(entries) > MAX_ENTRIES or len(set(entries)) != len(entries) or len(waits) > 1:
        raise ValueError("A backup order lists 1 to 16 different entries, with at most one wait")
    return entries


def saved(fabric=None, facts=None):
    """The order a backup uses now: read live from the saved settings, so a change needs no restart. A start-up
    override still wins, and an unreadable store, or a value that can't be read, falls back to what AR started with.
    None is "as today". Source338a (C): a `facts` dict is filled, for the log only, with the order used, where it came
    from (settings, start_override, start_value) and the settings revision it was read at; the order returned is the
    same either way."""
    started = os.environ.get(ORDER_ENV)
    value = started
    source, revision = "start_value", None
    if fabric is not None:
        try:
            from .harness_settings import STATUS_ENV, HarnessSettingsStore
            status = json.loads(os.environ.get(STATUS_ENV) or "{}")
            if SETTING not in (status.get("overridden") or ()):
                root = fabric.workspace_experiments.database_path.parents[1]
                snapshot = HarnessSettingsStore(root).snapshot()
                value, source, revision = snapshot["settings"].get(SETTING), "settings", snapshot.get("revision")
            else:
                source, revision = "start_override", status.get("revision")
        except Exception:
            value, source, revision = started, "start_value", None
    try:
        entries = parse(value)
    except ValueError:
        entries = None
    if isinstance(facts, dict):
        try:  # Source338a (L2): for the log only; it can't change or fail the order returned.
            facts.update({"backup_order": AS_TODAY if entries is None else list(entries), "order_from": source,
                          **({"settings_revision": revision} if type(revision) is int else {})})
        except Exception:
            try:
                facts["backup_order"] = "unknown"
            except Exception:
                pass
    return entries


def cli_route(row):
    """Second review B1: one of the CLI logins' own routes (the only routes a wait is for)."""
    from .gateway_cli_routes import PREFIX
    return str(row.get("route_ref", "")).startswith(PREFIX)


def group(row):
    """A route's group: local (the work stays on this machine), cli (a real CLI login), or else its label.
    Second review B1: a fixed route (model-route:worker, model-route:reviewer) is a CLI login only when its provider
    is one; else it is grouped by its label, unlabelled when its cost is not known."""
    from .gateway_cli_routes import PROVIDERS
    if row.get("privacy") != "remote_allowed":
        return "local"
    if cli_route(row) or row.get("provider_id") in PROVIDERS.values():
        return "cli"
    return {"free_tier": "free", "trial": "free", "metered": "paid"}.get(row.get("usage_policy"), "unlabelled")


def rank(entries, row):
    """The row's place in the order: its own ref's entry first, else its group's. None when the order leaves it
    out."""
    if row.get("route_ref") in entries:
        return entries.index(row["route_ref"])
    name = group(row)
    return entries.index(name) if name in entries else None


def wait_entry(entries):
    """(place, seconds) of the order's wait entry, or None."""
    for place, entry in enumerate(entries):
        found = _WAIT.match(entry)
        if found:
            return place, int(found.group(1)) * 60
    return None


def _record(outcome, message, provider_id, details):
    try:
        from .model_call_watch import record_step
        record_step("backup_order.wait", message, provider_id, details, outcome)
    except Exception:
        pass


def wait_choice(entries, rows, *, usable, for_what, once=()):
    """The CLI login the wait entry would wait for: a CLI login's own route `usable` accepts, held for a rate limit
    or a used allowance (second review B3) with its back time inside the wait's minutes, soonest back first, not
    waited for already, and not waited for by this step or chat turn before (N1: `once` names it). (row, seconds
    left, the wait's seconds), or None; a skip is logged with its true reason."""
    found = wait_entry(entries)
    if found is None:
        return None
    _end_never_called()  # Third round F4: asked at every backup decision under an order with a wait entry.
    from .model_route_cooling import held_reason, left, wait_limit
    seconds = found[1]
    held = for_limits = in_time = 0
    soon = []
    logins = []  # Source338a (C): which held logins the skip row is about, each with why it was not waited for.
    for row in rows:
        if not cli_route(row):
            continue
        remaining = left(row.get("provider_id"), row.get("model"))
        if remaining <= 0:
            continue
        held += 1
        why = held_reason(row.get("provider_id"), row.get("model"))
        seen = {"provider_id": row.get("provider_id"), "route_ref": row.get("route_ref"), "held_reason": why,
                "back_in_seconds": round(remaining, 1)}
        if len(logins) < 8:
            logins.append(seen)
        if why not in WAIT_REASONS:
            seen["skip"] = "not_a_rate_limit"
            continue
        for_limits += 1
        if remaining > seconds:
            seen["skip"] = "back_after_the_wait"
            continue
        in_time += 1
        if (wait_limit(row.get("provider_id"), row.get("model")) is None
                and not waited(*([*key, row.get("provider_id")] for key in once)) and usable(row)):
            soon.append((remaining, len(soon), row))
        else:
            seen["skip"] = "waited_already_or_not_usable"
    if soon:
        remaining, _, row = min(soon)
        return row, remaining, seconds
    reason = ("no_login_held" if not held else "not_a_rate_limit" if not for_limits
              else "back_after_the_wait" if not in_time else "none_fits_or_waited_already")
    _record("skipped", "The backup order's wait was skipped: no CLI login it may wait for is back in time", None,
            {"for": for_what, "wait_seconds": seconds, "held_logins": held, "reason": reason,
             **({"logins": logins} if logins else {})})
    return None


def not_waited(entries, reason, *, for_what):
    """Source335a X1: a recovery decision under an order with a wait entry that never asked wait_choice, or whose
    choice was not taken, still leaves its one row: a route before the wait entry it can take
    (usable_route_ahead), a rerun or named backup taken first (earlier_choice_taken), or a local-only step."""
    found = wait_entry(entries)
    if found is not None:
        _record("skipped", "The backup order's wait was skipped: " + reason.replace("_", " "), None,
                {"for": for_what, "wait_seconds": found[1], "reason": reason})


def _end_never_called():
    """B6, F4: a wait whose call never came ends 60 s after its end, at the next backup decision or wait."""
    with _lock:
        stale = [wait for wait in _open.values() if wait.until < time.time() - 60]
    for wait in stale:
        wait.end("never_called")


def begin(row, remaining, seconds, *, for_what, owner, once):
    """The wait entry was chosen: keep the wait's end and its one call (`owner`) on the login's mark (a restart keeps
    it) and log the start. The time it waits until, or None when the mark ended first (nothing to wait for)."""
    from .model_route_cooling import note_wait
    provider_id, model = row.get("provider_id"), row.get("model")
    until = time.time() + min(seconds, remaining + 5)
    _end_never_called()
    with _lock:
        _waited[json.dumps([*once, provider_id])] = True  # Third round F2: once per login, whatever its model.
        while len(_waited) > 1024:
            _waited.popitem(last=False)
        replaced = _open.get(json.dumps(list(owner)))
    if replaced is not None:
        replaced.end("replaced")  # B6: a wait that a newer wait for its call replaced still ends.
    if not note_wait(provider_id, model, until, owner=owner):
        _record("skipped", "The backup order's wait was not needed: the CLI login was back first", provider_id,
                {"for": for_what, "route_ref": row.get("route_ref"), "model": model, "reason": "login_back"})
        return None
    with _lock:
        _open[json.dumps(list(owner))] = LoginWait(provider_id, model, until, owner)
    _record("started", "The backup order waits for a CLI login", provider_id,
            {"for": for_what, "route_ref": row.get("route_ref"), "model": model,
             "back_in_seconds": round(remaining, 1), "wait_seconds": seconds, "until": round(until, 3)})
    return until


def ended_by(error):
    """B6: the true reason a wait ended in a failed call before its login was back."""
    from .model_provider import ModelExecutionCancelled, ModelProviderError, ModelRouteBusy
    if isinstance(error, ModelRouteBusy):
        return "lease_too_short"
    if isinstance(error, ModelExecutionCancelled) or getattr(error, "code", None) == "provider_cancelled":
        return "stopped"
    return "failed:" + (error.code if isinstance(error, ModelProviderError) else type(error).__name__)


class LoginWait:
    """A call on a login the wait entry is waiting for: it waits on its route's line until the login is back, and
    leaves as a busy route at the wait's end, so recovery or the chat backup takes the next entry."""

    def __init__(self, provider_id, model, until, owner):
        self.provider_id, self.model, self.until, self.ended, self.reason = provider_id, model, until, False, None
        self.key, self.owner = json.dumps(list(owner)), list(owner)

    def left(self):
        from .model_route_cooling import left
        return max(0.0, min(left(self.provider_id, self.model), self.until - time.time()))

    def end(self, reason):
        with _lock:
            if self.ended:
                return
            self.ended, self.reason = True, reason
            if _open.get(self.key) is self:
                del _open[self.key]
        try:
            from .model_route_cooling import end_wait
            end_wait(self.provider_id, self.model, self.owner)  # Its call no longer waits; the mark keeps the rest.
        except Exception:
            pass
        _record("ended", "The backup order's wait for a CLI login ended", self.provider_id,
                {"model": self.model, "reason": reason})

    def over(self):
        """The wait ended for its login or its time (logged once), or False while it still holds."""
        from .model_route_cooling import held_reason, left
        if left(self.provider_id, self.model) <= 0:
            self.end("login_back")
            return "login_back"
        why = held_reason(self.provider_id, self.model)
        if why is not None and why not in WAIT_REASONS:
            self.end(why)
            return why
        if time.time() >= self.until:
            self.end("wait_over")
            return "wait_over"
        return False

    def ready(self):
        """Third round F1: the call is sent only when its login is back. A wait that ended any other way (its time
        ran out, a newer wait replaced it, it was never called) leaves as a busy route with nothing sent."""
        if not self.ended:
            self.over()
        if not self.ended or self.reason == "login_back":
            return self.ended
        from .model_provider import ModelRouteBusy
        if self.reason == "wait_over":
            raise ModelRouteBusy("The CLI login this backup waited for is not back by the end of its wait. Nothing "
                                 "was sent to the model; the next backup takes the work.")
        raise ModelRouteBusy(f"The backup order's wait for this CLI login ended ({self.reason}) before the login was "
                             "back. Nothing was sent to the model; the next backup takes the work.")


def login_wait(provider_id, model=None):
    """A LoginWait when the backup order's wait is kept for the call running now (B4: its agent's session and step)
    on this login (or its model), else None. A wait whose login came back, or whose time ran out, before its call
    got here ends now, with that reason (B6)."""
    try:
        owner = _CALLER.get()
        if owner is None:
            return None
        key = json.dumps(owner)
        with _lock:
            wait = _open.get(key)
        if wait is None:
            from .model_route_cooling import wait_limit
            until = wait_limit(provider_id, model, owner=owner)  # After a restart the saved mark keeps it.
            if until is None:
                return None
            with _lock:
                wait = _open.setdefault(key, LoginWait(provider_id, model, until, owner))
        if wait.provider_id != provider_id:  # The same login; its route's listed model and its adapter's may differ.
            return None
        return None if wait.over() else wait
    except Exception:
        return None
