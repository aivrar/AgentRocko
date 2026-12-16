"""Source273: route limits found, then known.

A route that reports its window (the Claude SDK does, per call) has that window kept here, per installation, keyed
by transport, login directory and the model id AR sends. It is a ceiling, never a budget to fill. The store holds
no user data: deleting it only means the next call reports it again.

The same file keeps learned limits and prompt calibration (`source` "learned"). HTTP windows, stream capability
and calibration use the full endpoint. Tokens-per-minute ceilings and scoped CLI windows retain the origin-based key. The saved connection number
stays the ceiling: a learned window is only ever lower. No call is made to find these facts.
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
MAX_ENTRIES = 64  # Eviction uses the latest observation time for reported limits.
MAX_WINDOW_TOKENS = 2_097_152
DEFAULT_BYTES_PER_TOKEN = 3
RATE_SCALE = 20
MIN_RATE_TICKS = 30
DEFAULT_RATE_TICKS = DEFAULT_BYTES_PER_TOKEN * RATE_SCALE
MAX_RATE_TICKS = 72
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


def valid_bytes_per_token(value):
    return type(value) in (int, float) and MIN_RATE_TICKS / RATE_SCALE <= value <= MAX_RATE_TICKS / RATE_SCALE


def _valid_prompt_calibration(value):
    if not isinstance(value, dict) or type(value.get("observations")) is not int or value["observations"] < 0:
        return False
    # Read pre-quantisation rows for their other learned facts.
    if set(value) == {"minimum", "observations"}:
        return type(value["minimum"]) in (int, float) and 0 < value["minimum"] <= 4
    return (set(value) == {"ticks", "refused", "observations"} and type(value["ticks"]) is int
            and MIN_RATE_TICKS <= value["ticks"] <= (DEFAULT_RATE_TICKS if value["refused"] else MAX_RATE_TICKS)
            and type(value["refused"]) is bool and value["observations"] <= 32)


def _calibration_only(entry):
    return (entry["source"] == "learned" and "prompt_calibration" in entry
            and entry["context_window"] is None and entry["tokens_per_minute"] is None
            and not entry.get("stream_refused"))


def _oldest_limit(entries):
    return min(entries, key=lambda name: (not _calibration_only(entries[name]), entries[name]["observed_at_ns"]))


def _valid_learned(entry):
    # Keep old no_stream rows readable for their windows. Only stream_refused is authoritative.
    fields = {"context_window", "tokens_per_minute", "observed_at_ns", "source"}
    return (isinstance(entry, dict)
            and set(entry) - {"prompt_calibration"} in (fields, fields | {"no_stream"}, fields | {"stream_refused"})
            and ("prompt_calibration" not in entry or _valid_prompt_calibration(entry["prompt_calibration"]))
            and entry["source"] == "learned" and _limit(entry["context_window"])
            and (entry["tokens_per_minute"] is None
                 or (type(entry["tokens_per_minute"]) is int and 1 <= entry["tokens_per_minute"] <= 1_000_000_000))
            and ("no_stream" not in entry or entry["no_stream"] is True)
            and ("stream_refused" not in entry or entry["stream_refused"] is True)
            and ((entry["context_window"], entry["tokens_per_minute"]) != (None, None) or set(entry) != fields)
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


def learned_http_key(provider_id, endpoint, model):
    # Even a pathless endpoint cannot safely inherit a window observed for any path on its origin.
    return json.dumps(["learned_http", provider_id, endpoint, model, None], separators=(",", ":"))


def learned_limits(state_root, key):
    """Source332a: what refusals taught under this key, or None."""
    if state_root is None:
        return None
    entry = _load(_path(state_root)).get(key)
    return None if entry is None or entry["source"] != "learned" else dict(entry)


def _learned_parts(key, key_kind="learned"):
    try:
        kind, provider_id, origin, model, scope = json.loads(key)
    except (ValueError, TypeError):
        return None
    return (provider_id, origin, model, scope) if kind == key_kind else None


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


def forget_learned(state_root, provider_id, endpoint, endpoint_origin, *, calibration_only=False):
    """Clear learned facts for this endpoint and origin, or just the endpoint's calibration."""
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
        models = []
        for key, entry in list(entries.items()):
            if entry["source"] != "learned":
                continue
            parts = _learned_parts(key)
            if (not calibration_only and parts is not None
                    and parts[:2] == (provider_id, endpoint_origin) and parts[3] is None
                    and entry["tokens_per_minute"] is not None):
                models.append(parts[2])
                # A legacy unscoped window may belong to a CLI using its default login.
                if entry["context_window"] is not None or "prompt_calibration" in entry:
                    entries[key] = {**entry, "tokens_per_minute": None}
                else:
                    del entries[key]
                continue
            parts = _learned_parts(key, "learned_http")
            if parts is None or parts[:2] != (provider_id, endpoint):
                continue
            if calibration_only and "prompt_calibration" not in entry:
                continue
            models.append(parts[2])
            if calibration_only and not _calibration_only(entry):
                entries[key] = {name: value for name, value in entry.items() if name != "prompt_calibration"}
            else:
                del entries[key]
        if not models:
            return []
        write_document(path, {"schema_version": 1, "entries": entries})
        with _CACHE_LOCK:
            _CACHE.pop(path, None)
    return models


def replace_learned_windows(state_root, provider_id, endpoint, reported):
    """Replace learned HTTP windows with the model list's reported windows for this endpoint."""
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
            parts = _learned_parts(key, "learned_http") if entry["source"] == "learned" else None
            if (parts is None or parts[:2] != (provider_id, endpoint) or parts[2] not in reported
                    or entry["context_window"] in (None, reported[parts[2]])):
                continue
            entries[key] = {**entry, "context_window": reported[parts[2]], "observed_at_ns": max(time.time_ns(), 1)}
            changed.append(parts[2])
        if changed:
            write_document(path, {"schema_version": 1, "entries": entries})
            with _CACHE_LOCK:
                _CACHE.pop(path, None)
    return changed


def record_learned(state_root, key, *, context_window=None, tokens_per_minute=None, forget_window=False,
                   stream_refused=False, prompt_calibration=None):
    """Source332a: keep what a refusal taught; True when it was written. A window only ever lowers the saved one; a
    ceiling is the provider's named number, so it replaces the saved one. `forget_window` drops a learned window (a
    login's changed report replaces it). Stream refusal persists alongside the window for an HTTP endpoint."""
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
        old = old if old is not None and old["source"] == "learned" else {}
        window = None if forget_window else old.get("context_window")
        if context_window is not None:
            window = context_window if window is None else min(window, context_window)
        ceiling = old.get("tokens_per_minute") if tokens_per_minute is None else tokens_per_minute
        stream_refused = stream_refused or old.get("stream_refused", False)
        calibration = old.get("prompt_calibration")
        calibration_update = prompt_calibration is not None
        if calibration_update:
            if old.get("prompt_calibration", {}).get("refused"):
                prompt_calibration = {**prompt_calibration, "refused": True,
                                      "ticks": min(prompt_calibration["ticks"], DEFAULT_RATE_TICKS)}
            if calibration is not None and all(calibration.get(field) == prompt_calibration[field]
                                              for field in ("ticks", "refused")):
                return False
            calibration = prompt_calibration
        if old and "no_stream" not in old and (
                old["context_window"], old["tokens_per_minute"], old.get("stream_refused", False),
                old.get("prompt_calibration")) == (window, ceiling, stream_refused, calibration):
            return False
        if (window, ceiling) == (None, None) and not stream_refused and calibration is None:
            if not old:
                return False
            del entries[key]
        else:
            stamp = old["observed_at_ns"] if calibration_update and old and not _calibration_only(old) else max(time.time_ns(), 1)
            entry = {"context_window": window, "tokens_per_minute": ceiling, "observed_at_ns": stamp,
                     "source": "learned"}
            if stream_refused:
                entry["stream_refused"] = True
            if calibration is not None:
                entry["prompt_calibration"] = calibration
            if not _valid_learned(entry):
                return False
            if calibration_update and key not in entries and len(entries) >= MAX_ENTRIES:
                older = _oldest_limit(entries)
                if not _calibration_only(entries[older]):
                    return False
                del entries[older]
            entries[key] = entry
        while len(entries) > MAX_ENTRIES:
            del entries[_oldest_limit(entries)]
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
    """Keep the latest report and return True only when the known limits or answering model changed."""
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
        changed = True
        if old is not None and old["source"] == "reported":
            if old["observed_at_ns"] > entry["observed_at_ns"]:
                return False
            changed = any(old[name] != entry[name] for name in ("context_window", "max_output_tokens", "observed_model"))
            if not changed and old["observed_at_ns"] == entry["observed_at_ns"]:
                return False
        entries[key] = entry
        while len(entries) > MAX_ENTRIES:
            del entries[_oldest_limit(entries)]
        write_document(path, {"schema_version": 1, "entries": entries})
        with _CACHE_LOCK:
            _CACHE.pop(path, None)
    return changed
