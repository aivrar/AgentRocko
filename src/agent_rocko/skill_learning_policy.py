"""User-configurable formal skill learning strictness policy and atomic daily cap."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SKILL_LEARNING_POLICY_SCHEMA_VERSION = 1
SKILL_LEARNING_MODES = ("strict_ui", "ask_card", "free_reign")
MAX_DAILY_AUTO_TRIGGER_CAP = 20
_POLICY_FILENAME = "skill-learning-policy.json"
_ALLOWED_SAVE_FIELDS = frozenset({"mode", "auto_trigger_enabled", "daily_cap"})

_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.Lock] = {}


def _policy_lock(root: Path) -> threading.Lock:
    key = str(Path(root).resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _utc_day(now_ns: int | None = None) -> str:
    ts = (time.time_ns() if now_ns is None else int(now_ns)) / 1_000_000_000
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def default_skill_learning_policy() -> dict[str, Any]:
    """Fail-closed defaults: strict UI approval, auto-trigger disabled, cap 3/day."""
    return {
        "schema_version": SKILL_LEARNING_POLICY_SCHEMA_VERSION,
        "mode": "strict_ui",
        "auto_trigger_enabled": False,
        "daily_cap": 3,
        "daily_counter": {"day": "", "count": 0},
        "updated_at_ns": 0,
    }


def _policy_path(root: Path) -> Path:
    return Path(root) / _POLICY_FILENAME


def has_explicit_policy(root: Path) -> bool:
    """Return True when the operator has explicitly persisted a skill-learning policy file."""
    return _policy_path(root).exists()


def _validate_policy_doc(doc: Any) -> dict[str, Any] | None:
    if not isinstance(doc, dict):
        return None
    if doc.get("schema_version") != SKILL_LEARNING_POLICY_SCHEMA_VERSION:
        return None
    mode = doc.get("mode")
    if mode not in SKILL_LEARNING_MODES:
        return None
    auto_enabled = doc.get("auto_trigger_enabled")
    if type(auto_enabled) is not bool:
        return None
    daily_cap = doc.get("daily_cap")
    if type(daily_cap) is not int or not (0 <= daily_cap <= MAX_DAILY_AUTO_TRIGGER_CAP):
        return None
    counter = doc.get("daily_counter")
    if not isinstance(counter, dict):
        return None
    day = counter.get("day")
    count = counter.get("count")
    if not isinstance(day, str) or len(day) > 16 or type(count) is not int or count < 0:
        return None
    updated_at_ns = doc.get("updated_at_ns", 0)
    if type(updated_at_ns) is not int or updated_at_ns < 0:
        return None
    return {
        "schema_version": SKILL_LEARNING_POLICY_SCHEMA_VERSION,
        "mode": mode,
        "auto_trigger_enabled": auto_enabled,
        "daily_cap": daily_cap,
        "daily_counter": {"day": day, "count": count},
        "updated_at_ns": updated_at_ns,
    }


def _write_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".skill-policy-", suffix=".tmp", dir=str(path.parent))
    try:
        try:
            os.write(fd, raw)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_policy(root: Path) -> dict[str, Any]:
    """Load policy from disk; missing or corrupt files fail closed to strict_ui."""
    path = _policy_path(root)
    with _policy_lock(root):
        if not path.exists():
            return default_skill_learning_policy()
        try:
            raw = path.read_bytes()
            if len(raw) > 16 * 1024:
                return default_skill_learning_policy()
            parsed = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return default_skill_learning_policy()
        validated = _validate_policy_doc(parsed)
        return validated if validated is not None else default_skill_learning_policy()


def save_policy(root: Path, **fields: Any) -> dict[str, Any]:
    """Validate and atomically persist user skill-learning strictness settings."""
    unknown = set(fields) - _ALLOWED_SAVE_FIELDS
    if unknown:
        raise ValueError(f"Unknown skill learning policy fields: {', '.join(sorted(unknown))}")
    with _policy_lock(root):
        current = default_skill_learning_policy()
        path = _policy_path(root)
        if path.exists():
            try:
                parsed = json.loads(path.read_bytes().decode("utf-8"))
                validated = _validate_policy_doc(parsed)
                if validated is not None:
                    current = validated
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
        if "mode" in fields:
            mode = fields["mode"]
            if mode not in SKILL_LEARNING_MODES:
                raise ValueError(f"mode must be one of {', '.join(SKILL_LEARNING_MODES)}")
            current["mode"] = mode
        if "auto_trigger_enabled" in fields:
            if type(fields["auto_trigger_enabled"]) is not bool:
                raise ValueError("auto_trigger_enabled must be boolean")
            current["auto_trigger_enabled"] = fields["auto_trigger_enabled"]
        if "daily_cap" in fields:
            cap = fields["daily_cap"]
            if type(cap) is not int or not (0 <= cap <= MAX_DAILY_AUTO_TRIGGER_CAP):
                raise ValueError(f"daily_cap must be an integer between 0 and {MAX_DAILY_AUTO_TRIGGER_CAP}")
            current["daily_cap"] = cap
        current["updated_at_ns"] = max(time.time_ns(), 1)
        _write_atomic(path, current)
        return dict(current)


def try_consume_trigger(root: Path, *, now_ns: int | None = None) -> tuple[bool, dict[str, Any]]:
    """Atomically check and increment today's UTC auto-trigger counter."""
    today = _utc_day(now_ns)
    with _policy_lock(root):
        path = _policy_path(root)
        current = default_skill_learning_policy()
        if path.exists():
            try:
                parsed = json.loads(path.read_bytes().decode("utf-8"))
                validated = _validate_policy_doc(parsed)
                if validated is not None:
                    current = validated
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
        counter = current["daily_counter"]
        count = counter["count"] if counter["day"] == today else 0
        if count >= current["daily_cap"]:
            return False, dict(current)
        current["daily_counter"] = {"day": today, "count": count + 1}
        current["updated_at_ns"] = max(time.time_ns() if now_ns is None else int(now_ns), 1)
        _write_atomic(path, current)
        return True, dict(current)
