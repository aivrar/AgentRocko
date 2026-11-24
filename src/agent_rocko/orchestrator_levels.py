"""perm-levels (the owner, 2026-11-24): a named permission level per orchestrator, kept in the saved harness settings.

Four levels, lowest first. Read only: the orchestrator reads and answers; every call that changes something is
refused in plain words and nothing asks. Ask before actions: every action asks (the per-message mode approval_guided).
Ask only for risky actions: the Full auto action table, with every stop asking (none of the five stop switches nor
"never asks" applies). Full auto: today's Full auto, with the stops the person lets run without asking in Settings.

The level of the orchestrator a call works for decides (a worker follows its nearest orchestrator), whoever started
the work, so a sub-orchestrator may be above or below its master. The message's own grant still gives the bounds: the
action limit, expiry and revocation.

Saved fields: orchestrator_levels {orchestrator id: level}, orchestrator_level_default (an orchestrator with no level
of its own follows it), ask_before_raising_level (a model's change that raises a level needs the person's card). With
none of them saved an installation behaves as before: each message's own mode decides, and delegated work runs under
the message that began it. Read live, so a change applies from the next action.
"""
from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path

from .mediated_tool_contracts import MediatedToolApproval, MediatedToolGrantRefused, MediatedToolPermissionDenied

READ_ONLY, ASK, ASK_RISKY, FULL_AUTO = "read_only", "ask", "ask_risky", "full_auto"
LEVELS = (READ_ONLY, ASK, ASK_RISKY, FULL_AUTO)
AUTOMATIC = frozenset({ASK_RISKY, FULL_AUTO})
LABELS = {READ_ONLY: "Read only", ASK: "Ask before actions", ASK_RISKY: "Ask only for risky actions",
          FULL_AUTO: "Full auto"}
LEVELS_FIELD = "orchestrator_levels"
DEFAULT_FIELD = "orchestrator_level_default"
CONFIRM_FIELD = "ask_before_raising_level"
FIELDS = (LEVELS_FIELD, DEFAULT_FIELD, CONFIRM_FIELD)
MAX_LEVELS = 512
# The bound a message to an orchestrator below the automatic levels carries for the orchestrators it gives work to,
# when the page sent no action limit of its own (the composer's default).
DEFAULT_BOUND = 32
LEVEL_RULE = "host:permission-level-rule"  # Who approved a level change that needed no card.
EVENT = "orchestrator.permission_level.changed"
_ID_CHARACTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-")
_CHAT_KINDS = frozenset({"master_orchestrator", "sub_orchestrator"})
_SETTINGS_TOOL = "application.models.fleet.effects"
_SAVE_ACTION = "endpoints.harness_save"
_last_good = None  # The last saved settings read well in this process.


def _level(value, name):
    if value not in LEVELS:
        raise ValueError(f"{name} must be one of: " + ", ".join(LEVELS))
    return value


def normalize_fields(value):
    """The three saved fields, checked. Only the fields present are returned."""
    result = {}
    if LEVELS_FIELD in value:
        levels = value[LEVELS_FIELD]
        if not isinstance(levels, Mapping) or len(levels) > MAX_LEVELS:
            raise ValueError(f"Orchestrator permission levels must map at most {MAX_LEVELS} orchestrator ids to a level")
        for key in levels:
            if (not isinstance(key, str) or not key or len(key.encode()) > 192
                    or any(character not in _ID_CHARACTERS for character in key)):
                raise ValueError("Orchestrator permission levels are keyed by orchestrator id")
        result[LEVELS_FIELD] = {key: _level(levels[key], "An orchestrator's permission level") for key in sorted(levels)}
    if DEFAULT_FIELD in value:
        result[DEFAULT_FIELD] = _level(value[DEFAULT_FIELD], "The permission level for new orchestrators")
    if CONFIRM_FIELD in value:
        if type(value[CONFIRM_FIELD]) is not bool:
            raise ValueError("Ask me before an agent raises a permission level must be true or false")
        result[CONFIRM_FIELD] = value[CONFIRM_FIELD]
    return result


def _at_most_ask(settings):
    """The levels of these settings, none above Ask before actions (Read only stays Read only)."""
    capped = lambda level: READ_ONLY if level == READ_ONLY else ASK  # noqa: E731
    return {**settings, LEVELS_FIELD: {key: capped(value) for key, value in (settings.get(LEVELS_FIELD) or {}).items()},
            DEFAULT_FIELD: capped(settings.get(DEFAULT_FIELD))}


def read_store(fabric):
    """{"revision", "settings"}: the saved harness settings now, read once from the store under the fabric's state
    root (revision 0 and {} with no store: tests and tools behave as before). Read on each call, never from a cache, so
    a change applies from the next action. An unreadable store gives revision None (no level save is decided on it)
    and the last good settings with no level above Ask before actions, else Ask before actions for all: any process
    may hold a last good read older than a save made elsewhere, so the fallback never widens a level."""
    global _last_good
    try:
        root = getattr(fabric, "state_root", None)
        if root is None or not any((Path(root) / folder / "harness-settings.sqlite3").exists()
                                   for folder in ("settings", "models")):
            return {"revision": 0, "settings": {}}
        from .harness_settings import HarnessSettingsStore
        snapshot = HarnessSettingsStore(root).snapshot()
        value = {"revision": snapshot["revision"], "settings": snapshot["settings"]}
    except Exception as noted:  # noqa: BLE001 - an unreadable store never widens anything
        from .log_failure_note import note_failure
        note_failure("permission_level.settings_unreadable",
                     "Permission levels could not be read; the last good read, capped at Ask before actions, was used.",
                     component="orchestrator_levels", error=noted, code="permission_levels_unreadable")
        return {"revision": None, "settings": _at_most_ask(_last_good if _last_good is not None else {})}
    _last_good = value["settings"]
    return value


def remember_saved(saved):
    """A save in this process committed these settings: they replace the last good read at once."""
    global _last_good
    if isinstance(saved, Mapping) and isinstance(saved.get("settings"), Mapping):
        _last_good = dict(saved["settings"])


def saved_settings(fabric):
    return read_store(fabric)["settings"]


def configured(settings):
    return bool(settings.get(LEVELS_FIELD)) or settings.get(DEFAULT_FIELD) is not None


def level_in(settings, orchestrator_id):
    """The level an orchestrator has in these settings: its own, else the default, else None (as before)."""
    return (settings.get(LEVELS_FIELD) or {}).get(orchestrator_id, settings.get(DEFAULT_FIELD))


def level_of(fabric, orchestrator_id):
    settings = saved_settings(fabric)
    return level_in(settings, orchestrator_id) if configured(settings) else None


def governing(fabric, capsule_id):
    """The orchestrator a capsule works for: itself when it is one, else its nearest orchestrator above it."""
    capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    cursor = capsules.get(capsule_id)
    for _ in range(64):
        if cursor is None:
            break
        if cursor.capsule_kind in _CHAT_KINDS:
            return cursor.capsule_id
        cursor = capsules.get(cursor.parent_capsule_id) if cursor.parent_capsule_id else None
    raise MediatedToolPermissionDenied("The orchestrator this call works for could not be found")


def caller_level(fabric, invocation, settings=None):
    """(level, orchestrator id) for the orchestrator this call works for; (None, None) while no level is saved."""
    settings = saved_settings(fabric) if settings is None else settings
    if not configured(settings) or not getattr(invocation, "operation_id", None):
        return None, None  # No level saved, or not a task's call (those keep their card, as before).
    snapshot = fabric._operation_authority(invocation.operation_id).snapshot()
    workload = next((w for w in snapshot.workloads if w.workload_id == invocation.workload_id), None) if snapshot else None
    if workload is None or workload.attempt != invocation.workload_attempt:
        raise MediatedToolPermissionDenied("This call no longer belongs to a running task")
    orchestrator = governing(fabric, workload.owner_capsule_id)
    return level_in(settings, orchestrator), orchestrator


def _name(orchestrator_id):
    return "Rocko" if orchestrator_id == "rocko" else f"the orchestrator {orchestrator_id}"


def read_only_words(orchestrator_id):
    return (f"{_name(orchestrator_id)[0].upper()}{_name(orchestrator_id)[1:]} is on Read only: it may read and "
            "answer, and nothing that changes something runs, including giving work to other agents. Nothing was "
            "run or asked. Tell the person what you would do; they can raise the level in this chat's permission "
            "level.")


def _read_only_raise_words(orchestrator_id):
    return (f"{_name(orchestrator_id)[0].upper()}{_name(orchestrator_id)[1:]} is on Read only, so it may lower a "
            "permission level but not raise one. Nothing changed. The person can raise it on the page.")


def check(level, orchestrator_id, previous):
    """Read only refuses; a call approved automatically before its orchestrator moved to Ask is refused too."""
    if level == READ_ONLY:
        raise MediatedToolGrantRefused(read_only_words(orchestrator_id))
    if level == ASK and previous is not None:
        raise MediatedToolGrantRefused(f"{_name(orchestrator_id)[0].upper()}{_name(orchestrator_id)[1:]} is now on "
                                       "Ask before actions, so this automatic approval no longer holds. Make the "
                                       "call again; it will ask the person.")


def gate(fabric, invocation, previous):
    """caller_level and check in one: the level (None: as before) of a call that may go on."""
    level, orchestrator = caller_level(fabric, invocation)
    check(level, orchestrator, previous)
    return level


# A change of levels: a raise is a change after which an orchestrator may do more without asking. "Not set" before
# counts as Ask (a message's own mode asked unless it was Full auto); "not set" after counts as Full auto.
def _rank(level, *, after):
    return LEVELS.index(level) if level is not None else LEVELS.index(FULL_AUTO if after else ASK)


def changes(before, after):
    """[(target, from, to)]: each orchestrator with a level of its own in either, then "default" for the others."""
    old, new = before.get(LEVELS_FIELD) or {}, after.get(LEVELS_FIELD) or {}
    rows = [(key, old.get(key), new.get(key)) for key in sorted(set(old) | set(new)) if old.get(key) != new.get(key)]
    if before.get(DEFAULT_FIELD) != after.get(DEFAULT_FIELD):
        rows.append(("default", before.get(DEFAULT_FIELD), after.get(DEFAULT_FIELD)))
    return rows


def raises(before, after):
    old, new = before.get(LEVELS_FIELD) or {}, after.get(LEVELS_FIELD) or {}
    targets = [(old.get(key, before.get(DEFAULT_FIELD)), new.get(key, after.get(DEFAULT_FIELD)))
               for key in set(old) | set(new)]
    targets.append((before.get(DEFAULT_FIELD), after.get(DEFAULT_FIELD)))  # Orchestrators with no level of their own.
    if any(was != now and _rank(now, after=True) > _rank(was, after=False) for was, now in targets):
        return True
    return before.get(CONFIRM_FIELD) is True and after.get(CONFIRM_FIELD) is not True


def needs_confirm(before, after):
    """A model's save that raises a level while the person asked to confirm raises: only their card applies it."""
    return before.get(CONFIRM_FIELD) is True and raises(before, after)


NEEDS_CONFIRM_WORDS = ("Rocko raises a permission level only with your own approval while \"Ask me before an agent "
                       "raises a permission level\" is on: it was asked under Full auto, so nothing changed; ask again "
                       "and approve the card.")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def level_only(before, after):
    """True when a save changes the permission level fields and nothing else."""
    keys = set(before) | set(after)
    if any(_canonical(before.get(key)) != _canonical(after.get(key)) for key in keys - set(FIELDS)):
        return False
    return any(_canonical(before.get(key)) != _canonical(after.get(key)) for key in FIELDS)


def _save_payload(invocation):
    if getattr(invocation, "tool_id", None) != _SETTINGS_TOOL:
        return None
    try:
        arguments = invocation.arguments
        payload = (arguments["payload"] if "payload" in arguments
                   else json.loads(arguments.get("payload_json", "{}")))
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return None
    if not isinstance(payload, Mapping) or payload.get("action") != _SAVE_ACTION:
        return None
    return payload


def level_save(fabric, invocation, current):
    """For a harness settings save that changes only permission levels, at the revision of `current` (one
    read_store, the same the caller's level was taken from): (before, after); else None. The service's revision check
    makes sure the save applies to exactly that before; any other revision is the ordinary path."""
    payload = _save_payload(invocation)
    if payload is None or current["revision"] is None or payload.get("expected_revision") != current["revision"]:
        return None
    try:
        from .harness_settings import normalize_settings
        after = normalize_settings(payload.get("settings"))
    except (TypeError, ValueError, KeyError):
        return None
    before = current["settings"]
    return (before, after) if level_only(before, after) else None


def save_decision(fabric, invocation, level, orchestrator_id, previous, current):
    """A model's save that changes only permission levels: "apply" (no card), "card" (the person's card), or None
    for any other call. Lowering never asks; raising asks only while the confirm switch is on; Read only may only
    lower. Decided before the caller's own level, as the owner chose; `level` and `current` come from one read."""
    if previous is not None:
        return None
    found = level_save(fabric, invocation, current)
    if found is None:
        return None
    before, after = found
    raising = raises(before, after)
    if raising and level == READ_ONLY:
        raise MediatedToolGrantRefused(_read_only_raise_words(orchestrator_id))
    return "card" if raising and before.get(CONFIRM_FIELD) is True else "apply"


def rule_approval(invocation):
    """The approval of a level change that needs no card: bound to this exact call, named by its rule, never a task
    grant (so the settings service applies the person-only rules as it does for the person's card; the save changes
    only the level fields, at the revision checked)."""
    now = max(time.time_ns(), 1)
    return MediatedToolApproval("level-approval-" + invocation.invocation_sha256[:48], invocation.invocation_sha256,
                                LEVEL_RULE, now, now + 3600 * 10**9)


def refusal(fabric, invocation):
    """Read only, before any card or coordination call: the words of the refusal, or None."""
    current = read_store(fabric)
    if not configured(current["settings"]):
        return None
    try:
        level, orchestrator = caller_level(fabric, invocation, current["settings"])
    except MediatedToolPermissionDenied as error:
        return f"The permission level of the orchestrator this call works for could not be checked ({error}). Nothing was run."
    if level != READ_ONLY:
        return None
    found = level_save(fabric, invocation, current)
    if found is not None:
        return _read_only_raise_words(orchestrator) if raises(*found) else None
    return read_only_words(orchestrator)


def policy_for(level, sent):
    """The execution policy a message to an orchestrator at this level is granted, from the one the page sent: the
    mode is the level's; the action limit is the page's (else DEFAULT_BOUND). Below the automatic levels the message
    asks for its own orchestrator's actions and keeps the limit for orchestrators above it that it gives work to."""
    bound = sent["max_effects"] if sent.get("mode") == "full_auto" else DEFAULT_BOUND
    if level in AUTOMATIC:
        extras = {key: sent[key] for key in ("allow_public_research", "browser_origins")
                  if key in sent and sent.get("mode") == "full_auto"}
        if level == ASK_RISKY:
            # Only research the person ticked on this message counts; the research switch never fills it in.
            extras["allow_public_research"] = extras.get("allow_public_research") is True
        return {"mode": "full_auto", "max_effects": bound, **extras}
    return {"mode": "approval_guided", "max_effects": bound}


def level_rows(context, before, saved):
    """One row in the main log per level change a harness settings save made: who asked (the person, or which
    orchestrator), which orchestrator (or "default"), from, to, and whether a confirm card was shown. Plain words for
    the answer, or [] when nothing changed. Never raises (a failure is counted)."""
    try:
        if not isinstance(saved, Mapping) or not isinstance(before, Mapping):
            return []
        old, new = before.get("settings"), saved.get("settings")
        if not isinstance(old, Mapping) or not isinstance(new, Mapping) or saved.get("revision") != (
                before.get("revision") or 0) + 1:
            return []
        rows = changes(old, new)
        if old.get(CONFIRM_FIELD) is not new.get(CONFIRM_FIELD) and (old.get(CONFIRM_FIELD) is True
                                                                     or new.get(CONFIRM_FIELD) is True):
            rows.append(("ask_before_raising_level", "on" if old.get(CONFIRM_FIELD) else "off",
                         "on" if new.get(CONFIRM_FIELD) else "off"))
        if not rows:
            return []
        principal = getattr(getattr(context, "principal", None), "principal_id", "") or ""
        by_model = principal.startswith("capsule/") and getattr(context, "mediated_workload_id", None) is not None
        asked_by = principal.removeprefix("capsule/") if by_model else "person"
        # A model's save shows a card unless the host applied it by the level rule (a save of levels only that does
        # not raise, or raises with the confirm switch off) or a task grant approved it.
        card = (by_model and getattr(context, "task_grant", None) is None
                and (not level_only(old, new) or needs_confirm(old, new)))
        words = []
        from .model_call_watch import app_log
        log = app_log()
        for target, was, now in rows:
            if log is not None:
                log.emit(level="INFO", event_type=EVENT, component="orchestrator.permission_levels",
                         message="An orchestrator's permission level was changed",
                         correlation={name: value for name, value in (
                             ("request_id", getattr(context, "request_id", None)),
                             ("operation_id", getattr(context, "operation_id", None)),
                             ("workload_id", getattr(context, "mediated_workload_id", None)))
                             if isinstance(value, str) and value},
                         details={"asked_by": asked_by, "orchestrator": target, "from": was or "not_set",
                                  "to": now or "not_set", "confirm_card_shown": bool(card),
                                  "revision_after": saved.get("revision")},
                         outcome="completed")
            subject = ("the level for orchestrators without their own" if target == "default"
                       else "Ask me before an agent raises a permission level" if target == "ask_before_raising_level"
                       else _name(target))
            words.append(f"{subject}: {LABELS.get(was, was or 'not set')} -> {LABELS.get(now, now or 'not set')}")
        return words
    except Exception as error:  # noqa: BLE001 - the record never holds up the save
        try:
            from .model_call_watch import app_log
            log = app_log()
            if log is not None:
                log.count_failure(EVENT, error)
        except Exception:  # noqa: BLE001
            pass
        return []


__all__ = ["ASK", "ASK_RISKY", "AUTOMATIC", "CONFIRM_FIELD", "DEFAULT_BOUND", "DEFAULT_FIELD", "EVENT", "FIELDS",
           "FULL_AUTO", "LABELS", "LEVELS", "LEVELS_FIELD", "LEVEL_RULE", "NEEDS_CONFIRM_WORDS", "READ_ONLY",
           "caller_level", "changes", "read_store", "remember_saved", "check", "configured", "gate", "governing", "level_in", "level_of",
           "level_only", "level_rows", "level_save", "needs_confirm", "normalize_fields", "policy_for", "raises",
           "read_only_words", "refusal", "rule_approval", "save_decision", "saved_settings"]
