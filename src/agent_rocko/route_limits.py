"""Source273: route limits found, then known.

A route that reports its window (the Claude SDK does, per call) has that window kept here, per installation, keyed
by transport, login directory and the model id AR sends. It is a ceiling, never a budget to fill. The store holds
no user data: deleting it only means the next call reports it again.

Source332a (item 1): the same file keeps what a refusal taught (`source` "learned"), keyed by provider, endpoint
origin, model and login scope (learned_key): a smaller context window, and the tokens-per-minute ceiling a 413 named.
So a learned limit survives a restart. The saved connection number stays the ceiling: a learned window is only ever
lower. No call is made to find either one.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

LIMITS_FILE = ("gateway", "route-limits.json")
LOCK_FILE = ("gateway", "route-limits.lock")
MAX_ENTRIES = 64  # The oldest observation goes first. An unchanged report is never rewritten, so a login whose
                  # report never changes ages and may be dropped; its next call simply reports it again.
MAX_WINDOW_TOKENS = 2_097_152
_CACHE_LOCK = threading.Lock()  # Guards this process's read cache.
_WRITE_LOCK = threading.Lock()  # Orders this process's writers; the file lock orders other processes.
_UNLOCKED_LOGGED = []
_CACHE = {}  # path -> (mtime_ns, entries); one stat per read.


def limits_key(transport, login_home, sent_model):
    """One login (its directory, resolved) and the model id AR sends; never an account id or credential."""
    return json.dumps([str(transport), os.path.realpath(str(login_home)), str(sent_model)], separators=(",", ":"))


def _path(state_root):
    return Path(state_root).joinpath(*LIMITS_FILE)


def _valid(entry):
    return _valid_reported(entry) or _valid_learned(entry)


def _limit(value):
    return value is None or (type(value) is int and 512 <= value <= MAX_WINDOW_TOKENS)


def _valid_learned(entry):
    """Source332a: a window or tokens-per-minute ceiling a refusal taught."""
    return (isinstance(entry, dict) and set(entry) == {"context_window", "tokens_per_minute", "observed_at_ns", "source"}
            and entry["source"] == "learned" and _limit(entry["context_window"])
            and (entry["tokens_per_minute"] is None
                 or (type(entry["tokens_per_minute"]) is int and 1 <= entry["tokens_per_minute"] <= 1_000_000_000))
            and (entry["context_window"], entry["tokens_per_minute"]) != (None, None)
            and type(entry["observed_at_ns"]) is int and entry["observed_at_ns"] > 0)


def _valid_reported(entry):
    return (isinstance(entry, dict) and set(entry) == {"context_window", "max_output_tokens", "observed_model",
                                                       "observed_at_ns", "source"}
            and type(entry["context_window"]) is int and 512 <= entry["context_window"] <= MAX_WINDOW_TOKENS
            and (entry["max_output_tokens"] is None
                 or (type(entry["max_output_tokens"]) is int and 1 <= entry["max_output_tokens"] <= MAX_WINDOW_TOKENS))
            and isinstance(entry["observed_model"], str) and 0 < len(entry["observed_model"]) <= 256
            and type(entry["observed_at_ns"]) is int and entry["observed_at_ns"] > 0 and entry["source"] == "reported")


def _valid_model(entry):
    # A plain model name only. The name is shown in labels that outlive the call, so a garbled or hostile CLI line
    # (spaces, line breaks, markup, a very long string) is neither stored nor read.
    return (isinstance(entry, dict) and set(entry) == {"observed_model", "observed_at_ns"}
            and isinstance(entry["observed_model"], str)
            and re.fullmatch(r"[A-Za-z0-9._:/@-]{1,128}", entry["observed_model"]) is not None
            and type(entry["observed_at_ns"]) is int and entry["observed_at_ns"] > 0)


def _load(path, valid=_valid):
    try:
        mtime = path.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    with _CACHE_LOCK:
        cached = _CACHE.get(path)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        entries = value["entries"] if isinstance(value, dict) and value.get("schema_version") == 1 else {}
    except (OSError, ValueError, KeyError, TypeError):
        entries = {}  # An unreadable store is an empty one; the next report rewrites it.
    entries = {key: entry for key, entry in (entries.items() if isinstance(entries, dict) else ())
               if isinstance(key, str) and valid(entry)}
    with _CACHE_LOCK:
        _CACHE[path] = (mtime, entries)
    return entries


@contextmanager
def _writer(state_root, fcntl):
    """Every writer holds both locks around read-compare-write, so no report is lost to another thread or process."""
    path = Path(state_root).joinpath(*LOCK_FILE)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _WRITE_LOCK:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


def reported_limits(state_root, key):
    """The kept report for this key, or None."""
    if state_root is None:
        return None
    entry = _load(_path(state_root)).get(key)
    return None if entry is None or entry["source"] != "reported" else dict(entry)


def learned_key(provider_id, endpoint_origin, model, scope):
    """Source332a: one route's model on one login scope (None for an HTTP route); never an account id or key."""
    return json.dumps(["learned", provider_id, endpoint_origin, model, scope], separators=(",", ":"), default=str)


def learned_limits(state_root, key):
    """Source332a: what refusals taught under this key, or None."""
    if state_root is None:
        return None
    entry = _load(_path(state_root)).get(key)
    return None if entry is None or entry["source"] != "learned" else dict(entry)


def _learned_parts(key):
    try:
        kind, provider_id, origin, model, scope = json.loads(key)
    except (ValueError, TypeError):
        return None
    return (provider_id, origin, model, scope) if kind == "learned" else None


def learned_ceilings(state_root):
    """Source332a: (provider_id, endpoint origin, model, login scope, tokens per minute) for every saved ceiling."""
    if state_root is None:
        return []
    found = []
    for key, entry in _load(_path(state_root)).items():
        parts = _learned_parts(key) if entry["source"] == "learned" else None
        if parts is not None and entry["tokens_per_minute"] is not None:
            found.append((*parts, entry["tokens_per_minute"]))
    return found


def forget_learned(state_root, provider_id, endpoint_origin):
    """Source332a review F5: drop every learned entry of this endpoint (all models and login scopes). Returns the
    models whose entries were dropped."""
    if state_root is None:
        return []
    try:
        import fcntl
    except ImportError:
        return []
    from .native_cli_runtime import write_document
    path = _path(state_root)
    with _writer(state_root, fcntl):
        entries = dict(_load(path))
        gone = [key for key, entry in entries.items() if entry["source"] == "learned"
                and (_learned_parts(key) or (None, None))[:2] == (provider_id, endpoint_origin)]
        if not gone:
            return []
        models = [_learned_parts(key)[2] for key in gone]
        for key in gone:
            del entries[key]
        write_document(path, {"schema_version": 1, "entries": entries})
        with _CACHE_LOCK:
            _CACHE.pop(path, None)
    return models


def replace_learned_windows(state_root, provider_id, endpoint_origin, reported):
    """Source332a review F5: the windows the provider's model list reports ({model: tokens}) replace the learned
    windows of those models on this endpoint, on every login scope. A ceiling stays. Returns the models changed."""
    if state_root is None or not reported:
        return []
    try:
        import fcntl
    except ImportError:
        return []
    from .native_cli_runtime import write_document
    path = _path(state_root)
    changed = []
    with _writer(state_root, fcntl):
        entries = dict(_load(path))
        for key, entry in list(entries.items()):
            parts = _learned_parts(key) if entry["source"] == "learned" else None
            if (parts is None or parts[:2] != (provider_id, endpoint_origin) or parts[2] not in reported
                    or entry["context_window"] in (None, reported[parts[2]])):
                continue
            entries[key] = {**entry, "context_window": reported[parts[2]], "observed_at_ns": max(time.time_ns(), 1)}
            changed.append(parts[2])
        if changed:
            write_document(path, {"schema_version": 1, "entries": entries})
            with _CACHE_LOCK:
                _CACHE.pop(path, None)
    return changed


def record_learned(state_root, key, *, context_window=None, tokens_per_minute=None, forget_window=False):
    """Source332a: keep what a refusal taught; True when it was written. A window only ever lowers the saved one; a
    ceiling is the provider's named number, so it replaces the saved one. `forget_window` drops a learned window (a
    login's changed report replaces it)."""
    if state_root is None:
        return False
    try:
        import fcntl
    except ImportError:
        return False  # As for reports: nothing is written without a file lock (AR's server runs in its distro).
    from .native_cli_runtime import write_document
    path = _path(state_root)
    with _writer(state_root, fcntl):
        entries = dict(_load(path))
        old = entries.get(key)
        old = old if old is not None and old["source"] == "learned" else None
        window = None if forget_window else (old or {}).get("context_window")
        if context_window is not None:
            window = context_window if window is None else min(window, context_window)
        ceiling = (old or {}).get("tokens_per_minute") if tokens_per_minute is None else tokens_per_minute
        entry = {"context_window": window, "tokens_per_minute": ceiling, "observed_at_ns": max(time.time_ns(), 1),
                 "source": "learned"}
        if old is not None and (old["context_window"], old["tokens_per_minute"]) == (window, ceiling):
            return False
        if (window, ceiling) == (None, None):
            if old is None:
                return False
            del entries[key]
        elif not _valid_learned(entry):
            return False
        else:
            entries[key] = entry
        while len(entries) > MAX_ENTRIES:
            del entries[min(entries, key=lambda name: entries[name]["observed_at_ns"])]
        write_document(path, {"schema_version": 1, "entries": entries})
        with _CACHE_LOCK:
            _CACHE.pop(path, None)
    return True


# Source315a: the model that last answered, per login and model sent (the same key as a reported window). A CLI on
# "account default" is sent no model, and one sent "sonnet" answers as a dated version, so a label could only show the
# route's own value until an answer was in. Grok and Claude name the model in every result. Codex names none, in a
# call or in a job (its result carries only what AR sent), so a Codex route never writes here and shows its own value.
# Kept apart from the windows: a window entry is a ceiling other code reads.
MODELS_FILE = ("gateway", "route-models.json")


def seen_model(state_root, key):
    """The model that last answered under this key, or None."""
    if state_root is None:
        return None
    entry = _load(Path(state_root).joinpath(*MODELS_FILE), _valid_model).get(key)
    return None if entry is None else entry["observed_model"]


def record_model(state_root, key, observed_model, observed_at_ns=None):
    """Keep the model that answered; True when it changed what is known. The same model again writes nothing."""
    if state_root is None:
        return False
    entry = {"observed_model": observed_model, "observed_at_ns": observed_at_ns or max(time.time_ns(), 1)}
    if not _valid_model(entry) or seen_model(state_root, key) == observed_model:
        return False
    try:
        import fcntl
    except ImportError:
        return False  # As for windows: nothing is written without a file lock (AR's server runs in its distro).
    from .native_cli_runtime import write_document
    path = Path(state_root).joinpath(*MODELS_FILE)
    with _writer(state_root, fcntl):
        entries = dict(_load(path, _valid_model))
        old = entries.get(key)
        if old is not None and (old["observed_at_ns"] > entry["observed_at_ns"]
                                or old["observed_model"] == observed_model):
            return False
        entries[key] = entry
        while len(entries) > MAX_ENTRIES:
            del entries[min(entries, key=lambda name: entries[name]["observed_at_ns"])]
        write_document(path, {"schema_version": 1, "entries": entries})
        with _CACHE_LOCK:
            _CACHE.pop(path, None)
    return True


def record_report(state_root, key, *, observed_model, context_window, max_output_tokens, observed_at_ns=None):
    """Keep a report; True when it changed what is known (and was written). An older report never replaces a newer."""
    if state_root is None:
        return False
    entry = {"context_window": context_window, "max_output_tokens": max_output_tokens,
             "observed_model": observed_model, "observed_at_ns": observed_at_ns or max(time.time_ns(), 1),
             "source": "reported"}
    if not _valid_reported(entry):
        return False
    try:
        import fcntl
    except ImportError:
        # AR's server runs in its Linux distro. Without a file lock another process could lose a report, so nothing
        # is written here (reads still work); said once, never silently written unlocked.
        if not _UNLOCKED_LOGGED:
            _UNLOCKED_LOGGED.append(True)
            import logging
            logging.getLogger(__name__).warning("route limits are not recorded without fcntl file locking")
        return False
    from .native_cli_runtime import write_document
    path = _path(state_root)
    with _writer(state_root, fcntl):
        entries = dict(_load(path))
        old = entries.get(key)
        if old is not None and old["source"] == "reported" and (old["observed_at_ns"] > entry["observed_at_ns"] or all(
                old[name] == entry[name] for name in ("context_window", "max_output_tokens", "observed_model"))):
            return False
        entries[key] = entry
        while len(entries) > MAX_ENTRIES:
            del entries[min(entries, key=lambda name: entries[name]["observed_at_ns"])]
        write_document(path, {"schema_version": 1, "entries": entries})
        with _CACHE_LOCK:
            _CACHE.pop(path, None)
    return True
