"""set1: one INFO row in the main log for a harness settings save that went through, on every route that saves them
(models.fleet's endpoints.harness_save, and the workspace's folder_allow): the revision before and after, and the
names of the top-level settings it changed (AR's own keys; never a value, never a key below them: those can name
folders and endpoints). Kept out of harness_settings.py (a floor file) on purpose: only the record of a save is here.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

EVENT = "harness.settings.saved"
# Why a row names no keys, one fixed word: the settings before could not be read; the receipt is not the very next
# revision (another save may have landed between); the command was already saved and only its receipt came back; the
# settings on either side are not objects.
WHY_NOT_NAMED = ("before_unread", "gap", "replayed", "not_objects")


def _log():
    from .model_call_watch import app_log
    return app_log()


def _count(error: BaseException) -> None:
    """S3 (lf6's house rule): a failure swallowed here is counted in the log's write failures, never silent."""
    try:
        log = _log()
        if log is not None:
            log.count_failure(EVENT, error)
    except Exception:
        pass


def settings_before(store: Any) -> Mapping[str, Any] | None:
    """The saved settings just before a save (revision and settings), or None when they can't be read (counted; the
    save itself is never held up by it)."""
    if store is None:
        return None
    try:
        return store.snapshot()
    except Exception as error:
        _count(error)
        return None


def _canonical(value: Any) -> str:
    """S4: a value by its type and value (1 and 1.0, True and 1 are different)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=lambda item: f"{type(item).__name__}:{item!r}")


def saved_row(correlation: Mapping[str, Any] | None, before: Mapping[str, Any] | None,
              saved: Mapping[str, Any] | None) -> None:
    """The row for one save that went through (`saved`: the store's receipt). The keys are named only when the receipt
    is the very next revision after the one read before the save; otherwise keys_not_named says why. S2's limit: the
    receipt says nothing of a replay, so a second submit of one command that waited on the store's lock while the first
    saved is logged as a save of its own (the lock is inside a floor file). Never raises (a failure is counted)."""
    try:
        log = _log()
        if log is None:
            return
        after = saved.get("revision") if isinstance(saved, Mapping) else None
        prior = before.get("revision") if isinstance(before, Mapping) else None
        details: dict[str, Any] = {"revision_before": prior, "revision_after": after}
        why = None
        if type(prior) is not int:
            why = "before_unread"
        elif type(after) is not int:
            why = "not_objects"
        elif after <= prior:
            why = "replayed"
        elif after != prior + 1:
            why = "gap"
        else:
            old, new = before.get("settings"), saved.get("settings")
            if isinstance(old, Mapping) and isinstance(new, Mapping):
                details["changed"] = sorted(str(key) for key in set(old) | set(new)
                                            if key not in old or key not in new
                                            or _canonical(old[key]) != _canonical(new[key]))
            else:
                why = "not_objects"
        details["keys_named"] = why is None
        if why is not None:
            details["keys_not_named"] = why
        ids = {name: value for name, value in (correlation or {}).items() if isinstance(value, str) and value}
        log.emit(level="INFO", event_type=EVENT, component="harness.settings",
                 message="Harness settings saved; the row names the settings it changed, never their values",
                 correlation=ids, details=details, outcome="completed")
    except Exception as error:
        _count(error)


__all__ = ["EVENT", "WHY_NOT_NAMED", "saved_row", "settings_before"]
