"""perm-levels (the owner, 2026-11-24): a named permission level per orchestrator, kept in the saved harness settings.

Four levels, lowest first. Read only: the orchestrator reads and answers; every call that changes something is
refused in plain words and nothing asks. Ask before actions: every action asks (the per-message mode approval_guided).
Ask only for risky actions: the Full auto action table, with every stop asking (none of the five stop switches nor
"never asks" applies). Full auto: today's Full auto, with the stops the person lets run without asking in Settings.

The level of the orchestrator a call works for decides (a worker follows its nearest orchestrator), whoever started
the work, so a sub-orchestrator may be above or below its master. The message's own grant still gives the bounds: the
action limit, expiry and revocation.

Saved fields: orchestrator_levels {orchestrator id: level}, orchestrator_level_default (an orchestrator with no level
of its own follows it), ask_before_raising_level (confirm model raises and loosening Full auto stops). With
none of them saved an installation behaves as before: each message's own mode decides, and delegated work runs under
the message that began it. Read live, so a change applies from the next action.
"""
from __future__ import annotations

import json
import time
from collections.abc import Mapping
from contextlib import nullcontext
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
SKIP_STOPS = "full_auto_skip_stops"
NEVER_ASKS = "full_auto_never_asks"
FIELDS = (LEVELS_FIELD, DEFAULT_FIELD, CONFIRM_FIELD, SKIP_STOPS, NEVER_ASKS)
CONFIRM_OFF_WORDS = "Only you can turn off approval for permission raises. Turn it off on the Models page."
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
    root (revision 0 and harness defaults before the first save). Read on each call, never from a cache, so
    a change applies from the next action. An unreadable store gives revision None (no level save is decided on it)
    and the last good settings with no level above Ask before actions, else Ask before actions for all: any process
    may hold a last good read older than a save made elsewhere, so the fallback never widens a level."""
    global _last_good
    try:
        root = getattr(fabric, "state_root", None)
        if root is None:
            return {"revision": None, "settings": {}}
        if not any((Path(root) / folder / "harness-settings.sqlite3").exists() for folder in ("settings", "models")):
            from .harness_settings import defaults
            return {"revision": 0, "settings": defaults()}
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


def caller_orchestrator(fabric, invocation):
    """Resolve the governing orchestrator capsule ID for a task invocation, even before any level is saved."""
    if not getattr(invocation, "operation_id", None):
        return None
    snapshot = fabric._operation_authority(invocation.operation_id).snapshot()
    workload = next((w for w in snapshot.workloads if w.workload_id == invocation.workload_id), None) if snapshot else None
    if workload is None or workload.attempt != invocation.workload_attempt:
        raise MediatedToolPermissionDenied("This call no longer belongs to a running task")
    return governing(fabric, workload.owner_capsule_id)


def caller_level(fabric, invocation, settings=None):
    """(level, orchestrator id) for the orchestrator this call works for; (None, None) while no level is saved."""
    settings = saved_settings(fabric) if settings is None else settings
    if not configured(settings) or not getattr(invocation, "operation_id", None):
        return None, None  # No level saved, or not a task's call (those keep their card, as before).
    orchestrator = caller_orchestrator(fabric, invocation)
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
            "permission level or tighten Full auto settings. Only the person can loosen them on the page.")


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


def _switch_changes(before, after):
    """Each stop is stored by its exception: adding it to skip_stops loosens that stop."""
    from .harness_settings import UNLOCK_WORD
    old, new = set(before.get(SKIP_STOPS, ())), set(after.get(SKIP_STOPS, ()))
    rows = [(f"{SKIP_STOPS}.{stop}", "ask" if stop in new else "run_without_asking",
             "run_without_asking" if stop in new else "ask") for stop in sorted(old ^ new)]
    was, now = before.get(NEVER_ASKS) == UNLOCK_WORD, after.get(NEVER_ASKS) == UNLOCK_WORD
    if was != now:
        rows.append((NEVER_ASKS, "on" if was else "off", "on" if now else "off"))
    return rows


def turns_confirm_off(before, after):
    return before.get(CONFIRM_FIELD) is True and after.get(CONFIRM_FIELD) is not True


def loosens_stops(before, after):
    return (bool(set(after.get(SKIP_STOPS, ())) - set(before.get(SKIP_STOPS, ())))
            or (NEVER_ASKS in after and NEVER_ASKS not in before))


def raises(before, after):
    old, new = before.get(LEVELS_FIELD) or {}, after.get(LEVELS_FIELD) or {}
    targets = [(old.get(key, before.get(DEFAULT_FIELD)), new.get(key, after.get(DEFAULT_FIELD)))
               for key in set(old) | set(new)]
    targets.append((before.get(DEFAULT_FIELD), after.get(DEFAULT_FIELD)))  # Orchestrators with no level of their own.
    if any(was != now and _rank(now, after=True) > _rank(was, after=False) for was, now in targets):
        return True
    return turns_confirm_off(before, after) or loosens_stops(before, after)


def needs_confirm(before, after):
    """A model's save that raises a level while the person asked to confirm raises: only their card applies it."""
    return before.get(CONFIRM_FIELD) is True and raises(before, after)


NEEDS_CONFIRM_WORDS = ("Rocko raises a permission level only with your own approval while \"Ask me before an agent "
                       "raises a permission level\" is on: it was asked under Full auto, so nothing changed; ask again "
                       "and approve the card.")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def level_only(before, after):
    """Only level fields and Full auto stop choices may use the permission rule."""
    changed = {key for key in before.keys() | after.keys() if key not in before or key not in after
               or _canonical(before[key]) != _canonical(after[key])}
    return bool(changed) and changed.issubset(FIELDS)


_SAVE_REQUIRED_KEYS = frozenset({"action", "settings", "expected_revision", "command_id"})
_SAVE_ALLOWED_KEYS = _SAVE_REQUIRED_KEYS | frozenset({"permission_blend", "expected_plan_hash"})


def _save_payload(invocation):
    if getattr(invocation, "tool_id", None) != _SETTINGS_TOOL:
        return None
    try:
        arguments = invocation.arguments
        if "payload" in arguments:
            from .structured_application_inputs import legacy_arguments
            arguments = legacy_arguments(arguments, limit=4096)
        payload = json.loads(arguments.get("payload_json", "{}"))
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return None
    if (not isinstance(payload, Mapping) or payload.get("action") != _SAVE_ACTION
            or not (_SAVE_REQUIRED_KEYS <= set(payload) <= _SAVE_ALLOWED_KEYS)):
        return None
    return payload


def _effective_after_settings(current_settings, payload):
    """Resolve effective settings after applying optional permission_blend + settings overrides."""
    from .harness_settings import normalize_settings
    raw_settings = payload.get("settings")
    if "permission_blend" in payload:
        from .permission_blend_plan import apply_permission_blend
        blended = apply_permission_blend(current_settings, payload["permission_blend"])
        if isinstance(raw_settings, Mapping):
            blended.update(raw_settings)
        elif raw_settings is not None:
            raise ValueError("settings must be a mapping")
        raw_settings = blended
    return normalize_settings(raw_settings)


def level_save(fabric, invocation, current):
    """For a harness save of only permission levels, confirmation or stop choices, at the revision of `current` (one
    read_store, the same the caller's level was taken from): (before, after); else None. The service's revision check
    makes sure the save applies to exactly that before; any other revision is the ordinary path."""
    payload = _save_payload(invocation)
    if (payload is None or type(payload.get("expected_revision")) is not int
            or payload["expected_revision"] != current["revision"]):
        return None
    try:
        after = _effective_after_settings(current["settings"], payload)
    except (TypeError, ValueError, KeyError):
        return None
    before = current["settings"]
    return (before, after) if level_only(before, after) else None


def in_subtree(fabric, orchestrator_id, target_capsule_id):
    """True when target_capsule_id is orchestrator_id itself or a descendant inside its subtree."""
    if orchestrator_id == "rocko" or target_capsule_id == orchestrator_id:
        return True
    try:
        capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    except Exception:
        return False
    cursor = capsules.get(target_capsule_id)
    seen = set()
    for _ in range(64):
        if cursor is None or cursor.capsule_id in seen:
            return False
        if cursor.capsule_id == orchestrator_id:
            return True
        seen.add(cursor.capsule_id)
        cursor = capsules.get(cursor.parent_capsule_id) if cursor.parent_capsule_id else None
    return False


def check_sub_orchestrator_scope(fabric, orchestrator_id, before, after):
    """A sub-orchestrator may change permission levels only for itself and orchestrators inside its own subtree,
    never for the master orchestrator (rocko), ancestors, sibling branches, or global permission/stop settings."""
    if not orchestrator_id or orchestrator_id == "rocko":
        return
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        return
    old_levels = before.get(LEVELS_FIELD) or {}
    new_levels = after.get(LEVELS_FIELD) or {}
    for key in sorted(set(old_levels) | set(new_levels)):
        if old_levels.get(key) != new_levels.get(key) and not in_subtree(fabric, orchestrator_id, key):
            raise MediatedToolGrantRefused(
                f"Sub-orchestrator {orchestrator_id} cannot change permission levels for {_name(key)} outside its own branch."
            )
    if before.get(DEFAULT_FIELD) != after.get(DEFAULT_FIELD):
        raise MediatedToolGrantRefused(
            f"Sub-orchestrator {orchestrator_id} cannot change the global default permission level."
        )
    if before.get(CONFIRM_FIELD) != after.get(CONFIRM_FIELD):
        raise MediatedToolGrantRefused(
            f"Sub-orchestrator {orchestrator_id} cannot change global permission confirmation settings."
        )
    if (_canonical(sorted(set(before.get(SKIP_STOPS, ())))) != _canonical(sorted(set(after.get(SKIP_STOPS, ()))))
            or before.get(NEVER_ASKS) != after.get(NEVER_ASKS)):
        raise MediatedToolGrantRefused(
            f"Sub-orchestrator {orchestrator_id} cannot change global Full auto stop settings."
        )


def check_harness_save_scope(fabric, invocation, orchestrator_id, current):
    """Enforce sub-orchestrator subtree bounds on any endpoints.harness_save (level-only or mixed)."""
    payload = _save_payload(invocation)
    if payload is None:
        return
    if orchestrator_id is None:
        orchestrator_id = caller_orchestrator(fabric, invocation)
    if not orchestrator_id or orchestrator_id == "rocko":
        return
    try:
        after = _effective_after_settings(current["settings"], payload)
    except (TypeError, ValueError, KeyError):
        if "permission_blend" in payload or "expected_plan_hash" in payload:
            raise MediatedToolGrantRefused(
                f"Sub-orchestrator {orchestrator_id} cannot apply an invalid permission_blend save."
            ) from None
        return
    check_sub_orchestrator_scope(fabric, orchestrator_id, current["settings"], after)


def save_decision(fabric, invocation, level, orchestrator_id, previous, current):
    """Classify a scoped save as lower, raise or card using the caller's level and one settings revision."""
    if previous is not None and getattr(previous, "task_grant", None) is not None:
        return None
    found = level_save(fabric, invocation, current)
    if found is None:
        return None
    before, after = found
    check_sub_orchestrator_scope(fabric, orchestrator_id, before, after)
    if turns_confirm_off(before, after):
        raise MediatedToolGrantRefused(CONFIRM_OFF_WORDS)
    raising = raises(before, after)
    if raising and level == READ_ONLY:
        raise MediatedToolGrantRefused(_read_only_raise_words(orchestrator_id))
    payload = _save_payload(invocation)
    if payload is not None and ("permission_blend" in payload or "expected_plan_hash" in payload):
        return "card"
    if raising:
        return "card" if before.get(CONFIRM_FIELD) is True else "raise"
    return "lower"


def rule_approval(invocation):
    """Bind the host rule to this exact revisioned save. An ordinary task grant cannot authorize it."""
    now = max(time.time_ns(), 1)
    return MediatedToolApproval("level-approval-" + invocation.invocation_sha256[:48], invocation.invocation_sha256,
                                LEVEL_RULE, now, now + 3600 * 10**9)


def guard_effect_preparation(fabric):
    root = getattr(fabric, "state_root", None)
    if root is None:
        return nullcontext()
    from .harness_settings import HarnessSettingsStore
    return HarnessSettingsStore(root).guard_effect_preparation()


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
        try:
            check_sub_orchestrator_scope(fabric, orchestrator, *found)
        except MediatedToolGrantRefused as error:
            return str(error)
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
    """One row per level or Full auto switch changed: requester, target, from, to and card status. Plain words for
    the answer, or [] when nothing changed. Never raises (a failure is counted)."""
    try:
        if not isinstance(saved, Mapping) or not isinstance(before, Mapping):
            return []
        old, new = before.get("settings"), saved.get("settings")
        if not isinstance(old, Mapping) or not isinstance(new, Mapping) or saved.get("revision") != (
                before.get("revision") or 0) + 1:
            return []
        rows = [("orchestrator", *row) for row in changes(old, new)]
        if old.get(CONFIRM_FIELD) is not new.get(CONFIRM_FIELD) and (old.get(CONFIRM_FIELD) is True
                                                                     or new.get(CONFIRM_FIELD) is True):
            rows.append(("orchestrator", CONFIRM_FIELD, "on" if old.get(CONFIRM_FIELD) else "off",
                         "on" if new.get(CONFIRM_FIELD) else "off"))
        rows.extend(("setting", *row) for row in _switch_changes(old, new))
        if not rows:
            return []
        principal = getattr(getattr(context, "principal", None), "principal_id", "") or ""
        by_model = principal.startswith("capsule/") and getattr(context, "mediated_workload_id", None) is not None
        asked_by = principal.removeprefix("capsule/") if by_model else "person"
        card = by_model and context.task_grant is None and context.permission_save_approver != LEVEL_RULE
        words = []
        from .model_call_watch import app_log
        log = app_log()
        for kind, target, was, now in rows:
            if log is not None:
                log.emit(level="INFO", event_type=EVENT, component="orchestrator.permission_levels",
                         message=("A Full auto setting was changed" if kind == "setting"
                                  else "An orchestrator's permission level was changed"),
                         correlation={name: value for name, value in (
                             ("request_id", getattr(context, "request_id", None)),
                             ("operation_id", getattr(context, "operation_id", None)),
                             ("workload_id", getattr(context, "mediated_workload_id", None)))
                             if isinstance(value, str) and value},
                         details={"asked_by": asked_by, kind: target, "from": was or "not_set",
                                  "to": now or "not_set", "confirm_card_shown": bool(card),
                                  "revision_after": saved.get("revision")},
                         outcome="completed")
            if kind == "setting":
                words.append(f"{target}: {was.replace('_', ' ')} -> {now.replace('_', ' ')}")
                continue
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
           "caller_level", "changes", "check_harness_save_scope", "check_sub_orchestrator_scope", "in_subtree", "read_store", "remember_saved", "check", "configured", "gate", "governing", "level_in", "level_of",
           "level_only", "level_rows", "level_save", "needs_confirm", "normalize_fields", "policy_for", "raises",
           "read_only_words", "refusal", "rule_approval", "save_decision", "saved_settings"]
