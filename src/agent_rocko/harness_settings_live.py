"""Saved harness settings read where they are used, so a save applies without a restart.

The owner (2026-11-24): "No need to restart AR whenever anything at all is updated in the app". Settings reach the
server as environment values exported at start (harness_settings.startup_environment); a reader here gets the value
the saved settings hold now instead, by one rule (cli_route_spread._live uses its first part too):
- a start-up override wins: a field the saved-settings status lists as overridden, or, for a reader that names its
  environment key, a key set at launch that the saved settings did not export (not in the status's applied_keys);
- a field in LOOSENS_AT_RESTART (loosened, it skips a review or widens what AR may use) takes a saved change that tightens it
  at once, and keeps the value AR started with against one that loosens it, until the next start;
- else the saved value applies, in the exact text the start-up export would give the reader (None: not saved, the
  reader's own default);
- a process that did not start from the saved settings (no status with applied_keys, or no state root given by the
  server through use_root: tests, tools, child processes) reads its environment, as before.
A store read that fails keeps the last snapshot read well; only before any good read do the start values apply. The
failure is noted once each time reading goes from working to failing.

Cost: one snapshot of the store per process, kept at most CACHE_SECONDS. A save in this process
(HarnessSettingsStore.save calls changed()) drops it at once, and a read that began before the save reads again, so
every read after a save returns sees it; a save by another process is seen within CACHE_SECONDS. on_change listeners
run after each save in this process, for the few values that live in a long-lived object or file (log rules, the
page-poll rows, the log detail level); a listener that fails leaves its fields in not_applied() with a reason.

RESTART_FIELDS names the fields a saved change still waits for a restart for, and why; restart_fields() says which
of them a save changed. Everything else applies without one.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

CACHE_SECONDS = 5.0
READ_ATTEMPTS = 3  # A read that a save overtook is read again, at most this many times in all.
_STATUS_ENV = "AR_SAVED_HARNESS_SETTINGS"  # harness_settings.STATUS_ENV (that module imports this one's importers).
# Parts the start-up export turns into a primary or a CLI role. They never apply live, and leaving them out lets
# startup_environment run without the endpoint routes they refer to.
_START_ONLY_PARTS = ("primary_route_ref", "primary_local_setup", "lm_studio")

_BUILT_AT_START = "the model it sets is built when AR starts"
_READ_ONCE = "read once at start, so a running task cannot turn it on"
RESTART_FIELDS = {
    "provider_limits": "the resource broker's provider slots are set when AR starts",
    "background_slots": "the resource broker's provider slots are set when AR starts",
    "cli": _BUILT_AT_START,
    "primary_route_ref": _BUILT_AT_START,
    "primary_local_setup": _BUILT_AT_START,
    "lm_studio": "the LM Studio connection is made when AR starts",
    "model_timeout_seconds": _BUILT_AT_START + ", with its resource lease",
    # A recursive model call's durable identity (model_harness_runtime._recursive_model_request) hashes the
    # temperature its request was built with; a value changed mid-process would refuse that call's replay.
    "model_temperature": "the chat runtime takes it when AR starts",
    "safety_self_install": _READ_ONCE,
    "full_auto_skip_stops": _READ_ONCE,
    "full_auto_never_asks": _READ_ONCE,
    "full_auto_copy_in": _READ_ONCE,
    "cli_prewarm": "it acts only when AR starts",
    "routing_update_recent_days": "only the background routing pass after a start uses it",
    "payload_folder": "the payload home is set up when AR starts",
    "payload_address": "the payload home is set up when AR starts",
}
OLD_ENGINE_COPIES = "old_engine_copies"  # Raising it applies at once; lowering it below the start value waits.
# What an unsaved field means to its reader (switches and numbers alike): saving that value is no change.
_UNSAVED_MEANS = {"safety_self_install": False, "full_auto_copy_in": True, "cli_prewarm": True,
                  "full_auto_skip_stops": [], "provider_limits": {}, "cli": {},
                  "background_slots": 1,  # harness_settings: AR_HARNESS_BACKGROUND_SLOTS unset reads "1"
                  "model_timeout_seconds": 120,  # harness_bootstrap: AR_HARNESS_MODEL_TIMEOUT_SECONDS default
                  "model_temperature": 0.2,  # harness_bootstrap: AR_HARNESS_MODEL_TEMPERATURE default
                  "routing_update_recent_days": 7}  # orchestrator_fabric._ROUTING_UPDATE_RECENT_DAYS_DEFAULT


def _on(text):  # A switch exported only when off ("0").
    return text != "0"


def _whole(default, high):
    def number(text):
        text = (text or "").strip()
        return int(text) if text.isdigit() and int(text) <= high else default
    return number


def _held(text):
    return frozenset((text or "").split())


# Fields whose loosening lets AR do more without a person: it skips a review, keeps fewer logins out, or spends on
# paid routes. The chat output limit is not one: a longer reply is the person's own cost choice, live both ways.
# field -> (environment key, how the reader reads the exported text, loosens(started, saved), reason).
LOOSENS_AT_RESTART = {
    "fast_path": ("AR_HARNESS_FAST_PATH", _on, lambda started, saved: saved and not started,
                  "turning it on lets a small workflow run without a reviewer; that waits for a restart"),
    "paid_reviewer_backups": ("AR_HARNESS_PAID_REVIEWER_BACKUPS", _on, lambda started, saved: saved and not started,
                              "turning it on lets a reviewer spend on paid routes; that waits for a restart"),
    "host_review_files_over": ("AR_HARNESS_HOST_REVIEW_FILES_OVER", _whole(3, 64),
                               lambda started, saved: saved > started,
                               "raising it lets more changes run without a host-added reviewer; that waits for a "
                               "restart"),
    "backup_held_providers": ("AR_HARNESS_BACKUP_HELD_PROVIDERS", _held,
                              lambda started, saved: not saved >= started,
                              "letting a held login back up chats again waits for a restart"),
}

_lock = threading.Lock()
_root = None
_generation = 0
_cached = None  # (generation, expires at (monotonic), (snapshot, exported) or None before any good read)
_last_good = None  # The last (snapshot, exported) read well from _root: kept while the store cannot be read.
_failing = False  # Reading the store fails now: noted once on the change from working to failing.
_status_seen = (None, {})  # (the status text, its parse)
_listeners = []  # (listener, fields it applies)
_not_applied = {}  # field -> why a save of it has not reached its long-lived holder yet
_noted = set()  # Status texts already noted as unreadable: one note each, not one per read.


class NotApplied(Exception):
    """Raised by an on_change listener: its fields did not apply; the message is the short reason the save says."""


def use_root(state_root):
    """The server's state root: from now on this process reads the saved settings live. None stops it (tests)."""
    global _root, _cached, _last_good, _failing
    with _lock:
        _root = None if state_root is None else Path(os.path.abspath(os.fspath(state_root)))
        _cached = None
        _last_good = None
        _failing = False
        _not_applied.clear()


def on_change(listener, fields=()):
    """Call `listener()` after each save in this process while settings are read live. If it raises, `fields` are
    reported by not_applied() (the reason: a NotApplied's message, else the error's type) until it next succeeds."""
    with _lock:
        _listeners.append((listener, tuple(fields)))


def not_applied():
    """{field: reason} for saved fields whose follower failed after the last save: they apply at the next start."""
    with _lock:
        return dict(_not_applied)


def changed():
    """A save in this process committed: the next read takes the store again, and the listeners run. Never raises."""
    global _generation, _cached
    with _lock:
        _generation += 1
        _cached = None
        listeners = list(_listeners)
    try:
        if not reading_live():
            return
    except Exception:  # noqa: BLE001 - an unreadable status: the start values apply, nothing to refresh
        return
    for listener, fields in listeners:
        try:
            listener()
        except Exception as error:  # noqa: BLE001 - a listener never fails a save; the save's answer says it
            reason = str(error)[:200] if isinstance(error, NotApplied) else (
                "could not be applied now (" + type(error).__name__ + ")")
            with _lock:
                _not_applied.update({field: reason for field in fields})
            _note(error, "listener")
        else:
            with _lock:
                for field in fields:
                    _not_applied.pop(field, None)


def _status(environ):
    global _status_seen
    raw = environ.get(_STATUS_ENV)
    seen = _status_seen
    if raw == seen[0]:
        return seen[1]
    value = json.loads(raw or "{}")
    if not isinstance(value, dict):
        raise ValueError("The saved-settings status is not an object")
    _status_seen = (raw, value)
    return value


def start_override(field, env_key=None, environ=None):
    """True when the value AR started with wins over the saved one: the status lists `field` as overridden, or
    `env_key` was set at launch and the saved settings did not export it. Raises when the status cannot be read."""
    environ = os.environ if environ is None else environ
    status = _status(environ)
    if field in (status.get("overridden") or ()):
        return True
    applied = status.get("applied_keys")
    return env_key is not None and isinstance(applied, list) and env_key in environ and env_key not in applied


def reading_live():
    """True in a process that started from the saved settings and was given its state root."""
    return _root is not None and isinstance(_status(os.environ).get("applied_keys"), list)


def _exported(settings):
    from .harness_settings import STATUS_ENV, startup_environment
    plain = {key: value for key, value in settings.items() if key not in _START_ONLY_PARTS}
    plain["cli"] = {}
    exported = startup_environment({"revision": 0, "sha256": "", "settings": plain}, {})
    exported.pop(STATUS_ENV, None)
    return exported


def _read(root):
    from .harness_settings import HarnessSettingsStore
    snapshot = HarnessSettingsStore(root).snapshot()
    return snapshot, _exported(snapshot["settings"])


def _live():
    """(snapshot, exported) of the saved settings now (or the last good read while the store cannot be read), or
    None when the start values apply."""
    global _cached, _last_good, _failing
    if not reading_live():
        return None
    cached = _cached
    now = time.monotonic()
    if cached is not None and cached[0] == _generation and now < cached[1]:
        return cached[2]
    root = _root
    for _ in range(READ_ATTEMPTS):
        generation = _generation
        try:
            value = _read(root)
        except Exception as error:  # noqa: BLE001 - an unreadable store: the last good read, else the start values
            with _lock:
                first = not _failing
                _failing = True
                value = _last_good if _root == root else None
                if generation == _generation:
                    _cached = (generation, now + CACHE_SECONDS, value)
            if first:
                _note(error, "store")
            return value
        with _lock:
            if _root == root:
                _last_good = value
                _failing = False
            if generation == _generation:  # No save meanwhile: this read is current.
                _cached = (generation, now + CACHE_SECONDS, value)
                return value
    return value  # Saves kept overtaking: the newest read, which began after an earlier save had returned.


def _loosens(field, started_text, saved_text):
    _key, read, loosens, _reason = LOOSENS_AT_RESTART[field]
    return bool(loosens(read(started_text), read(saved_text)))


def saved_env(env_key, field):
    """(text, True): the text the start-up export would give `env_key` from the saved settings now (None: not
    saved). (None, False): the value AR started with applies (a start-up override, a saved loosening of a
    LOOSENS_AT_RESTART field, not reading live, or no good read of the store yet, or an unreadable status)."""
    try:
        if start_override(field, env_key):
            return None, False
        live = _live()
    except Exception as error:  # noqa: BLE001 - an unreadable status: the start value
        raw = os.environ.get(_STATUS_ENV)
        if raw not in _noted:
            _noted.add(raw)
            _note(error, "status")
        return None, False
    if live is None:
        return None, False
    text = live[1].get(env_key)
    if field in LOOSENS_AT_RESTART and _loosens(field, os.environ.get(env_key), text):
        return None, False
    return text, True


def live_env(env_key, field):
    """The text `env_key` holds for its reader now: the saved value (saved_env) or, when the start value applies,
    the environment's own."""
    text, live = saved_env(env_key, field)
    return text if live else os.environ.get(env_key)


def _started_engine_copies(environ):
    from .harness_settings import OLD_ENGINE_COPIES_ENV, OLD_ENGINE_COPIES_RANGE
    text = environ.get(OLD_ENGINE_COPIES_ENV, "")
    low, high = OLD_ENGINE_COPIES_RANGE
    return int(text) if text.isdigit() and low <= int(text) <= high else 0


def _meaning(settings, field):
    value = settings.get(field)
    return _UNSAVED_MEANS.get(field) if value is None else value


def restart_fields(before, after, running=None, environ=None):
    """The restart-only fields whose saved value `after` differs from what the running app uses, by name. One rule
    for switches and numbers: the running app's value (from `running`, the settings it started with, else `before`)
    against what `after` means, an unsaved field meaning its default, so saving the value in effect is no change.
    old_engine_copies waits only when saved below the value AR started with; a LOOSENS_AT_RESTART field only when
    `after` loosens it."""
    environ = os.environ if environ is None else environ
    using = before if running is None else running
    fields = [field for field in sorted(RESTART_FIELDS) if _meaning(using, field) != _meaning(after, field)]
    if ((using.get(OLD_ENGINE_COPIES) or 0) != (after.get(OLD_ENGINE_COPIES) or 0)
            and (after.get(OLD_ENGINE_COPIES) or 0) < _started_engine_copies(environ)):
        fields.append(OLD_ENGINE_COPIES)
    try:
        started, saved = _exported(using), _exported(after)
    except Exception:  # noqa: BLE001 - settings the export refuses: nothing more to compare
        return sorted(fields)
    fields += [field for field, (key, *_rest) in LOOSENS_AT_RESTART.items()
               if _loosens(field, started.get(key), saved.get(key))]
    return sorted(fields)


def _note(error, part):
    try:
        from .log_failure_note import note_failure
        note_failure("harness_settings_live." + part + "_unreadable",
                     "Saved settings could not be read live; the last good read (else the values AR started with) "
                     "applies until they can.",
                     component="harness_settings_live", error=error, code="settings_live_unreadable")
    except Exception:  # noqa: BLE001 - a note never changes a reader
        pass


__all__ = ["CACHE_SECONDS", "LOOSENS_AT_RESTART", "NotApplied", "RESTART_FIELDS", "changed", "live_env",
           "not_applied", "on_change", "reading_live", "restart_fields", "saved_env", "start_override", "use_root"]
