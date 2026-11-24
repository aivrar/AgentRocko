"""Shared reliability primitives for the Video Maker Editor bridge.

This module intentionally depends only on the Python standard library.  It is
imported before :mod:`bridge_core` configures application logging, so it must
not import any bridge module (doing so would create an import cycle).

The public surface covers the contracts that every long-running subsystem
needs: typed configuration, bounded diagnostics and personal-value redaction,
request/project complexity budgets, bounded executors, cancellable subprocess
ownership, standard job state, atomic JSON persistence, resource metrics, and
coordinated shutdown.
"""
from __future__ import annotations

import concurrent.futures
import copy
import ctypes
import gc
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import weakref
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence


# ---------------------------------------------------------------------------
# Typed environment configuration


@dataclass(frozen=True)
class ConfigValue:
    name: str
    kind: str
    value: Any
    source: str
    sensitive: bool = False


_CONFIG_LOCK = threading.RLock()
_CONFIG_VALUES: dict[str, ConfigValue] = {}
_CONFIG_WARNINGS: list[str] = []
_CONFIG_WARNING_KEYS: set[tuple[str, str]] = set()
_SENSITIVE_NAME_RE = re.compile(
    r"(?:^|[_-])(?:api[_-]?key|authorization|cookie|credential|password|secret|session|token)(?:$|[_-])",
    re.IGNORECASE,
)


def _is_sensitive_name(name: str) -> bool:
    return bool(_SENSITIVE_NAME_RE.search(str(name or "")))


def _config_warning(name: str, reason: str) -> None:
    # Do not put the rejected value in the warning.  An environment setting
    # can itself be personal or credential-bearing.
    key = (name, reason)
    with _CONFIG_LOCK:
        if key in _CONFIG_WARNING_KEYS:
            return
        _CONFIG_WARNING_KEYS.add(key)
        _CONFIG_WARNINGS.append(f"{name}: {reason}; using a bounded fallback")


def _record_config(name: str, kind: str, value: Any, source: str, *, sensitive: bool = False) -> Any:
    with _CONFIG_LOCK:
        _CONFIG_VALUES[name] = ConfigValue(
            name=name,
            kind=kind,
            value=value,
            source=source,
            sensitive=sensitive or _is_sensitive_name(name),
        )
    return value


def env_string(
    name: str,
    default: str = "",
    *,
    choices: Iterable[str] | None = None,
    max_length: int = 4096,
    strip: bool = True,
    sensitive: bool = False,
) -> str:
    raw = os.environ.get(name)
    source = "environment" if raw is not None else "default"
    value = default if raw is None else str(raw)
    if strip:
        value = value.strip()
    if "\x00" in value or len(value) > max(0, max_length):
        _config_warning(name, "invalid or overlong string")
        value, source = default, "fallback"
    if choices is not None:
        allowed = {str(item).casefold(): str(item) for item in choices}
        canonical = allowed.get(value.casefold())
        if canonical is None:
            _config_warning(name, "value is outside the allowed set")
            value, source = default, "fallback"
        else:
            value = canonical
    return _record_config(name, "string", value, source, sensitive=sensitive)


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return _record_config(name, "bool", bool(default), "default")
    normalized = str(raw).strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        value = True
    elif normalized in {"0", "false", "no", "off", ""}:
        value = False
    else:
        _config_warning(name, "invalid boolean")
        value = bool(default)
        return _record_config(name, "bool", value, "fallback")
    return _record_config(name, "bool", value, "environment")


def env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    if minimum > maximum:
        raise ValueError(f"invalid bounds for {name}: {minimum}>{maximum}")
    raw = os.environ.get(name)
    source = "environment" if raw is not None else "default"
    try:
        value = int(str(default if raw is None else raw).strip(), 10)
    except (TypeError, ValueError, OverflowError):
        _config_warning(name, "invalid integer")
        value, source = int(default), "fallback"
    bounded = max(int(minimum), min(int(maximum), value))
    if bounded != value:
        _config_warning(name, f"integer is outside [{minimum}, {maximum}]")
        source = "clamped"
    return _record_config(name, "int", bounded, source)


def env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    if minimum > maximum:
        raise ValueError(f"invalid bounds for {name}: {minimum}>{maximum}")
    raw = os.environ.get(name)
    source = "environment" if raw is not None else "default"
    try:
        value = float(str(default if raw is None else raw).strip())
        if not math.isfinite(value):
            raise ValueError("non-finite")
    except (TypeError, ValueError, OverflowError):
        _config_warning(name, "invalid finite number")
        value, source = float(default), "fallback"
    bounded = max(float(minimum), min(float(maximum), value))
    if bounded != value:
        _config_warning(name, f"number is outside [{minimum}, {maximum}]")
        source = "clamped"
    return _record_config(name, "float", bounded, source)


def env_path(name: str, default: str | os.PathLike[str] | Path, *, resolve: bool = True) -> Path:
    default_path = Path(default).expanduser()
    raw = os.environ.get(name)
    source = "environment" if raw is not None and str(raw).strip() else "default"
    candidate = str(raw).strip() if source == "environment" else str(default_path)
    try:
        if "\x00" in candidate or len(candidate) > 32_000:
            raise ValueError("invalid path text")
        value = Path(candidate).expanduser()
        if resolve:
            value = value.resolve()
    except (OSError, RuntimeError, ValueError):
        _config_warning(name, "invalid path")
        value = default_path.resolve() if resolve else default_path
        source = "fallback"
    return _record_config(name, "path", value, source)


def config_warnings() -> list[str]:
    with _CONFIG_LOCK:
        return list(_CONFIG_WARNINGS)


def config_summary(*, include_paths: bool = False) -> dict[str, dict[str, Any]]:
    """Return registered configuration without raw personal values."""
    with _CONFIG_LOCK:
        rows = list(_CONFIG_VALUES.values())
    out: dict[str, dict[str, Any]] = {}
    for item in sorted(rows, key=lambda row: row.name):
        value = item.value
        if item.sensitive:
            safe: Any = "<redacted>" if value not in (None, "") else "<empty>"
        elif isinstance(value, Path):
            safe = str(value) if include_paths else f"<path:{value.name or value.anchor}>"
        else:
            safe = value
        out[item.name] = {"kind": item.kind, "value": safe, "source": item.source}
    return out


# ---------------------------------------------------------------------------
# Personal-value redaction and bounded diagnostics


_REDACTION_LOCK = threading.RLock()
_KNOWN_PERSONAL_VALUES: set[str] = set()
_SENSITIVE_KEY_PARTS = {
    "apikey", "api_key", "authorization", "cookie", "credential", "credentials",
    "password", "passwd", "secret", "session", "sessionid", "token", "access_token",
    "refresh_token", "private_key",
}
_SAFE_USAGE_COUNTER_KEYS = {
    "total_tokens", "input_tokens", "output_tokens", "cached_tokens",
    "reasoning_tokens", "audio_tokens", "text_tokens", "image_tokens",
    "accepted_prediction_tokens", "rejected_prediction_tokens",
}
_SAFE_USAGE_DETAIL_KEYS = {"input_tokens_details", "output_tokens_details"}
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(\b(?:api[_-]?key|authorization|cookie|credential|password|secret|session(?:id)?|token)\b"
    r"\s*[\"']?\s*[:=]\s*[\"']?)([^\s,;\"'}\]]+)",
)
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]+")


def register_personal_value(value: Any) -> None:
    text = str(value or "")
    if len(text) < 4:
        return
    with _REDACTION_LOCK:
        _KNOWN_PERSONAL_VALUES.add(text)


def _seed_environment_personal_values() -> None:
    for name, value in os.environ.items():
        if _is_sensitive_name(name) and value:
            register_personal_value(value)


def _sensitive_key(key: Any) -> bool:
    text = re.sub(r"[^a-z0-9_]+", "", str(key or "").lower())
    return any(part in text for part in _SENSITIVE_KEY_PARTS)


def redact_text(value: Any, *, max_chars: int = 4096) -> str:
    text = str(value or "")
    with _REDACTION_LOCK:
        known = sorted(_KNOWN_PERSONAL_VALUES, key=len, reverse=True)
    for personal in known:
        if personal:
            text = text.replace(personal, "<redacted>")
    text = _BEARER_RE.sub(r"\1<redacted>", text)
    text = _KEY_VALUE_SECRET_RE.sub(r"\1<redacted>", text)
    cap = max(32, int(max_chars))
    if len(text) > cap:
        text = text[:cap] + f"…(+{len(text) - cap} chars)"
    return text


def redact_value(
    value: Any,
    *,
    max_depth: int = 8,
    max_items: int = 128,
    max_string: int = 2048,
    _depth: int = 0,
) -> Any:
    if _depth >= max_depth:
        return "<max-depth>"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        rows = list(value.items())
        for key, item in rows[:max_items]:
            name = str(key)
            lowered = name.lower()
            safe_usage_counter = (
                lowered in _SAFE_USAGE_COUNTER_KEYS
                and isinstance(item, (int, float))
                and not isinstance(item, bool)
            )
            safe_usage_details = lowered in _SAFE_USAGE_DETAIL_KEYS and isinstance(item, Mapping)
            if _sensitive_key(name) and not (safe_usage_counter or safe_usage_details):
                out[name] = "<redacted>"
            else:
                out[name] = redact_value(
                    item,
                    max_depth=max_depth,
                    max_items=max_items,
                    max_string=max_string,
                    _depth=_depth + 1,
                )
        if len(rows) > max_items:
            out["<truncated>"] = f"{len(rows) - max_items} more fields"
        return out
    if isinstance(value, (list, tuple, set, frozenset, deque)):
        rows = list(value)
        out = [
            redact_value(
                item,
                max_depth=max_depth,
                max_items=max_items,
                max_string=max_string,
                _depth=_depth + 1,
            )
            for item in rows[:max_items]
        ]
        if len(rows) > max_items:
            out.append(f"<truncated:{len(rows) - max_items}>")
        return out
    if isinstance(value, Path):
        return redact_text(value, max_chars=max_string)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<bytes:{len(value)}>"
    if isinstance(value, BaseException):
        return redact_text(f"{type(value).__name__}: {value}", max_chars=max_string)
    if isinstance(value, str):
        return redact_text(value, max_chars=max_string)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_text(repr(value), max_chars=max_string)


def bounded_diagnostic(
    value: Any,
    *,
    max_chars: int = 4096,
    max_depth: int = 8,
    max_items: int = 128,
    max_string: int = 2048,
) -> str:
    safe = redact_value(
        value,
        max_depth=max_depth,
        max_items=max_items,
        max_string=max_string,
    )
    try:
        text = json.dumps(safe, ensure_ascii=False, default=str, separators=(",", ":"))
    except Exception:
        text = redact_text(repr(safe), max_chars=max_chars)
    if len(text) > max_chars:
        return text[:max_chars] + f"…(+{len(text) - max_chars} chars)"
    return text


def bounded_payload(
    value: Any,
    *,
    max_bytes: int = 512 * 1024,
    max_depth: int = 16,
    max_items: int = 2_000,
    max_string: int = 32_768,
) -> Any:
    """Return a detached, redacted value with a hard serialized-size ceiling.

    Job results remain structured while they fit the documented budget.  A
    pathological result is replaced with a bounded diagnostic envelope rather
    than allowing one terminal job to retain an arbitrarily large object graph.
    """
    limit = max(1_024, int(max_bytes))
    safe = redact_value(
        value,
        max_depth=max(2, int(max_depth)),
        max_items=max(8, int(max_items)),
        max_string=max(128, int(max_string)),
    )
    try:
        encoded = json.dumps(
            safe,
            ensure_ascii=False,
            default=str,
            separators=(",", ":"),
        ).encode("utf-8")
    except Exception:
        encoded = repr(safe).encode("utf-8", errors="replace")
    if len(encoded) <= limit:
        return safe
    preview_limit = max(256, min(16_384, limit // 2))
    preview = encoded[:preview_limit].decode("utf-8", errors="replace")
    return {
        "truncated": True,
        "serialized_bytes": len(encoded),
        "retained_bytes_limit": limit,
        "preview": preview,
    }


def bounded_exception(exc: BaseException | None = None, *, max_chars: int = 8192) -> str:
    if exc is None:
        text = traceback.format_exc()
    else:
        text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return redact_text(text, max_chars=max_chars)


class RedactingLogFilter(logging.Filter):
    """Redact structured arguments and known personal values before format."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            # Render first, then clear ``args``. Redacting a format string
            # before interpolation can turn ``credential=%s`` into
            # ``credential=<redacted>`` while leaving one argument behind,
            # which makes logging raise TypeError and loses the record.
            if record.args:
                record.msg = redact_text(record.getMessage(), max_chars=16_384)
                record.args = ()
            elif isinstance(record.msg, str):
                record.msg = redact_text(record.msg, max_chars=16_384)
            else:
                record.msg = redact_value(record.msg)
        except Exception:
            # Logging must never break application work.
            record.msg = "<unformattable redacted log record>"
            record.args = ()
            return True
        return True


_seed_environment_personal_values()


# ---------------------------------------------------------------------------
# Request and project complexity contracts


@dataclass(frozen=True)
class BodyPolicy:
    max_bytes: int
    max_depth: int
    max_items: int
    max_list_items: int
    max_string_chars: int
    require_object: bool = True


def _body_policy(size: int, *, items: int = 20_000, list_items: int = 5_000, string: int = 512_000) -> BodyPolicy:
    return BodyPolicy(
        max_bytes=size,
        max_depth=env_int("VME_JSON_MAX_DEPTH", 32, 4, 128),
        max_items=items,
        max_list_items=list_items,
        max_string_chars=string,
    )


def body_policy_for(path: str) -> BodyPolicy:
    route = str(path or "").split("?", 1)[0]
    small = env_int("VME_HTTP_BODY_SMALL_BYTES", 256 * 1024, 4 * 1024, 2 * 1024 * 1024)
    medium = env_int("VME_HTTP_BODY_MEDIUM_BYTES", 2 * 1024 * 1024, small, 16 * 1024 * 1024)
    project = env_int("VME_HTTP_BODY_PROJECT_BYTES", 8 * 1024 * 1024, medium, 64 * 1024 * 1024)
    if route == "/api/log":
        return _body_policy(min(small, 64 * 1024), items=256, list_items=128, string=16_384)
    if route.startswith("/api/ai/credentials"):
        return _body_policy(min(small, 32 * 1024), items=512, list_items=128, string=16_384)
    if route.startswith(("/api/project/", "/api/render")):
        return _body_policy(project, items=250_000, list_items=10_000, string=1_000_000)
    if route.startswith(("/api/ai/", "/api/tts/generate_timeline")):
        return _body_policy(medium, items=50_000, list_items=2_000, string=512_000)
    if route.startswith("/api/tool/video/render"):
        return _body_policy(project, items=250_000, list_items=10_000, string=1_000_000)
    return _body_policy(small)


def validate_json_shape(value: Any, policy: BodyPolicy) -> None:
    if policy.require_object and not isinstance(value, dict):
        raise ValueError("request body must be a JSON object")
    stack: list[tuple[Any, int, str]] = [(value, 1, "body")]
    item_count = 0
    while stack:
        item, depth, location = stack.pop()
        if depth > policy.max_depth:
            raise ValueError(f"JSON nesting exceeds {policy.max_depth} levels at {location}")
        if isinstance(item, dict):
            item_count += len(item)
            if item_count > policy.max_items:
                raise ValueError(f"JSON contains more than {policy.max_items} fields/items")
            for key, child in item.items():
                key_text = str(key)
                if len(key_text) > 512:
                    raise ValueError(f"JSON object key is too long at {location}")
                stack.append((child, depth + 1, f"{location}.{key_text[:64]}"))
        elif isinstance(item, list):
            if len(item) > policy.max_list_items:
                raise ValueError(
                    f"JSON list at {location} has {len(item)} items; limit is {policy.max_list_items}"
                )
            item_count += len(item)
            if item_count > policy.max_items:
                raise ValueError(f"JSON contains more than {policy.max_items} fields/items")
            for index, child in enumerate(item):
                stack.append((child, depth + 1, f"{location}[{index}]"))
        elif isinstance(item, str) and len(item) > policy.max_string_chars:
            raise ValueError(
                f"string at {location} has {len(item)} characters; limit is {policy.max_string_chars}"
            )


@dataclass(frozen=True)
class ProjectComplexityLimits:
    tracks: int
    clips: int
    transitions: int
    effects_per_owner: int
    effects_total: int
    keyframe_groups: int
    keyframe_points: int
    text_per_clip: int
    text_total: int
    tts_items: int
    prompt_chars: int
    filter_graph_chars: int


def project_complexity_limits() -> ProjectComplexityLimits:
    return ProjectComplexityLimits(
        tracks=env_int("VME_PROJECT_MAX_TRACKS", 128, 1, 512),
        clips=env_int("VME_PROJECT_MAX_CLIPS", 5_000, 10, 50_000),
        transitions=env_int("VME_PROJECT_MAX_TRANSITIONS", 5_000, 10, 50_000),
        effects_per_owner=env_int("VME_PROJECT_MAX_EFFECTS_PER_OWNER", 16, 1, 64),
        effects_total=env_int("VME_PROJECT_MAX_EFFECTS_TOTAL", 40_000, 16, 500_000),
        keyframe_groups=env_int("VME_PROJECT_MAX_KEYFRAME_GROUPS", 50_000, 64, 500_000),
        keyframe_points=env_int("VME_PROJECT_MAX_KEYFRAME_POINTS", 250_000, 128, 2_000_000),
        text_per_clip=env_int("VME_PROJECT_MAX_TEXT_CHARS", 100_000, 1_000, 1_000_000),
        text_total=env_int("VME_PROJECT_MAX_TEXT_TOTAL", 2_000_000, 10_000, 20_000_000),
        tts_items=env_int("VME_TTS_BATCH_MAX_ITEMS", 100, 1, 1_000),
        prompt_chars=env_int("VME_AI_PROMPT_MAX_CHARS", 500_000, 4_096, 2_000_000),
        filter_graph_chars=env_int("VME_FILTER_GRAPH_MAX_CHARS", 2_000_000, 32_000, 16_000_000),
    )


def _list_at(value: Any, key: str) -> list[Any]:
    if isinstance(value, dict) and isinstance(value.get(key), list):
        return value[key]
    return []


def _keyframe_counts(value: Any) -> tuple[int, int]:
    groups = 0
    points = 0
    stack = [value]
    visited = 0
    while stack and visited < 500_000:
        item = stack.pop()
        visited += 1
        if not isinstance(item, dict):
            continue
        for key, child in item.items():
            normalized = str(key).replace("_", "").lower()
            if "keyframe" in normalized and isinstance(child, list):
                # Visual keyframes are groups containing a points/keyframes
                # list; volume keyframes are themselves point lists.
                if child and all(isinstance(row, dict) and ("time" in row or "t" in row) for row in child[:4]):
                    groups += 1
                    points += len(child)
                else:
                    groups += len(child)
                    for group in child:
                        if isinstance(group, dict):
                            rows = group.get("points", group.get("keyframes", []))
                            if isinstance(rows, list):
                                points += len(rows)
                continue
            if isinstance(child, dict):
                stack.append(child)
    return groups, points


def validate_project_complexity(raw: Any) -> list[str]:
    limits = project_complexity_limits()
    root = raw if isinstance(raw, dict) else {}
    if isinstance(root.get("project"), dict):
        root = root["project"]
    timeline = root.get("timeline") if isinstance(root.get("timeline"), dict) else root
    timeline = timeline if isinstance(timeline, dict) else {}
    clips = _list_at(timeline, "clips")
    tracks = _list_at(timeline, "tracks")
    transitions = _list_at(timeline, "transitions")
    errors: list[str] = []
    if len(tracks) > limits.tracks:
        errors.append(f"timeline has {len(tracks)} tracks; limit is {limits.tracks}")
    if len(clips) > limits.clips:
        errors.append(f"timeline has {len(clips)} clips; limit is {limits.clips}")
    if len(transitions) > limits.transitions:
        errors.append(f"timeline has {len(transitions)} transitions; limit is {limits.transitions}")

    effects_total = 0
    text_total = 0
    keyframe_groups = 0
    keyframe_points = 0
    for owner_name, owner in [
        *((f"clip[{index}]", item) for index, item in enumerate(clips)),
        *((f"track[{index}]", item) for index, item in enumerate(tracks)),
    ]:
        if not isinstance(owner, dict):
            continue
        for effect_key in ("effects", "style_effects", "track_effects"):
            effects = owner.get(effect_key)
            if not isinstance(effects, list):
                continue
            effects_total += len(effects)
            if len(effects) > limits.effects_per_owner:
                errors.append(
                    f"{owner_name}.{effect_key} has {len(effects)} effects; "
                    f"limit is {limits.effects_per_owner}"
                )
        text = owner.get("text")
        if isinstance(text, str):
            text_total += len(text)
            if len(text) > limits.text_per_clip:
                errors.append(
                    f"{owner_name}.text has {len(text)} characters; limit is {limits.text_per_clip}"
                )
        groups, points = _keyframe_counts(owner)
        keyframe_groups += groups
        keyframe_points += points
        if len(errors) >= 20:
            break
    groups, points = _keyframe_counts(timeline.get("background", {}))
    keyframe_groups += groups
    keyframe_points += points
    if effects_total > limits.effects_total:
        errors.append(f"project has {effects_total} effects; limit is {limits.effects_total}")
    if keyframe_groups > limits.keyframe_groups:
        errors.append(
            f"project has {keyframe_groups} keyframe groups; limit is {limits.keyframe_groups}"
        )
    if keyframe_points > limits.keyframe_points:
        errors.append(f"project has {keyframe_points} keyframe points; limit is {limits.keyframe_points}")
    if text_total > limits.text_total:
        errors.append(f"project has {text_total} text characters; limit is {limits.text_total}")
    # Conservative pre-render estimate.  It intentionally overestimates so
    # rejection happens before normalize/deep-copy/filter preparation.
    estimated_filter_chars = len(clips) * 384 + effects_total * 512 + keyframe_points * 48
    if estimated_filter_chars > limits.filter_graph_chars:
        errors.append(
            f"estimated filter graph is {estimated_filter_chars} characters; "
            f"limit is {limits.filter_graph_chars}"
        )
    return errors[:24]


def validate_route_complexity(path: str, body: Mapping[str, Any]) -> None:
    limits = project_complexity_limits()
    route = str(path or "").split("?", 1)[0]
    if route.startswith(("/api/project/", "/api/render", "/api/tool/video/render")):
        errors = validate_project_complexity(body)
        if errors:
            raise ValueError("; ".join(errors[:4]))
    if route == "/api/tts/generate_timeline_batch":
        for key in ("items", "clip_ids", "clips"):
            rows = body.get(key)
            if isinstance(rows, list) and len(rows) > limits.tts_items:
                raise ValueError(f"{key} has {len(rows)} TTS items; limit is {limits.tts_items}")
    if route.startswith("/api/ai/"):
        prompt_total = 0
        stack: list[Any] = [body]
        while stack and prompt_total <= limits.prompt_chars:
            item = stack.pop()
            if isinstance(item, dict):
                for key, child in item.items():
                    if isinstance(child, str) and str(key).lower() in {
                        "content", "context", "instructions", "message", "prompt", "system",
                    }:
                        prompt_total += len(child)
                    elif isinstance(child, (dict, list)):
                        stack.append(child)
            elif isinstance(item, list):
                stack.extend(item)
        if prompt_total > limits.prompt_chars:
            raise ValueError(
                f"AI prompt/context contains {prompt_total} characters; limit is {limits.prompt_chars}"
            )


# ---------------------------------------------------------------------------
# Bounded execution and cancellation


class AdmissionRejected(RuntimeError):
    def __init__(self, message: str, *, status: int = 429, retry_after: float = 1.0):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason = ""
        self._requested_at: float | None = None

    def cancel(self, reason: str = "canceled") -> bool:
        with self._lock:
            first = not self._event.is_set()
            if first:
                self._reason = redact_text(reason, max_chars=512)
                self._requested_at = time.monotonic()
                self._event.set()
            return first

    def is_set(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    @property
    def age_seconds(self) -> float | None:
        with self._lock:
            requested = self._requested_at
        return None if requested is None else max(0.0, time.monotonic() - requested)


@dataclass(frozen=True)
class CancellationLimits:
    queued_seconds: float
    cooperative_seconds: float
    forced_process_seconds: float
    shutdown_seconds: float


def cancellation_limits() -> CancellationLimits:
    """Shared upper bounds used by queues, cooperative work, and shutdown."""
    return CancellationLimits(
        queued_seconds=env_float("VME_CANCEL_QUEUED_SECONDS", 2.0, 0.05, 30.0),
        cooperative_seconds=env_float("VME_CANCEL_COOPERATIVE_SECONDS", 5.0, 0.1, 60.0),
        forced_process_seconds=env_float("VME_CANCEL_FORCED_SECONDS", 15.0, 0.5, 120.0),
        shutdown_seconds=env_float("VME_SHUTDOWN_SECONDS", 15.0, 1.0, 120.0),
    )


_EXECUTORS_LOCK = threading.RLock()
_EXECUTORS: dict[str, "BoundedExecutor"] = {}


class BoundedExecutor:
    """A named fixed worker pool with a genuinely bounded waiting queue."""

    def __init__(self, name: str, *, max_workers: int, max_queue: int) -> None:
        if max_workers < 1 or max_queue < 0:
            raise ValueError("max_workers must be >=1 and max_queue >=0")
        self.name = str(name)
        self.max_workers = int(max_workers)
        self.max_queue = int(max_queue)
        self._slots = threading.BoundedSemaphore(self.max_workers + self.max_queue)
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix=self.name,
        )
        self._lock = threading.RLock()
        self._closed = False
        self._active = 0
        self._queued = 0
        self._submitted = 0
        self._completed = 0
        self._rejected = 0
        self._high_water_active = 0
        self._high_water_queued = 0
        self._owners: dict[str, int] = {}
        with _EXECUTORS_LOCK:
            if self.name in _EXECUTORS:
                raise ValueError(f"executor already registered: {self.name}")
            _EXECUTORS[self.name] = self

    def submit(
        self,
        fn: Callable[..., Any],
        /,
        *args: Any,
        admission_timeout: float = 0.0,
        owner: str = "anonymous",
        **kwargs: Any,
    ) -> concurrent.futures.Future[Any]:
        timeout = max(0.0, float(admission_timeout or 0.0))
        with self._lock:
            if self._closed:
                self._rejected += 1
                raise AdmissionRejected(f"{self.name} is shutting down", status=503)
        acquired = self._slots.acquire(timeout=timeout)
        if not acquired:
            with self._lock:
                self._rejected += 1
            raise AdmissionRejected(
                f"{self.name} queue is full ({self.max_workers} active / {self.max_queue} queued)",
                status=429,
            )

        lifecycle_lock = threading.Lock()
        started = False
        released = False

        def release_queued_slot(*, canceled: bool = False) -> None:
            nonlocal released
            with lifecycle_lock:
                if released:
                    return
                released = True
            with self._lock:
                if canceled:
                    self._queued = max(0, self._queued - 1)
                self._completed += 1
            self._slots.release()

        def wrapped() -> Any:
            nonlocal started
            with lifecycle_lock:
                started = True
            with self._lock:
                self._queued = max(0, self._queued - 1)
                self._active += 1
                self._high_water_active = max(self._high_water_active, self._active)
                self._owners[owner] = self._owners.get(owner, 0) + 1
            try:
                return fn(*args, **kwargs)
            finally:
                with self._lock:
                    self._active = max(0, self._active - 1)
                    owner_count = self._owners.get(owner, 0) - 1
                    if owner_count > 0:
                        self._owners[owner] = owner_count
                    else:
                        self._owners.pop(owner, None)
                release_queued_slot()

        with self._lock:
            if self._closed:
                self._rejected += 1
                self._slots.release()
                raise AdmissionRejected(f"{self.name} is shutting down", status=503)
            self._queued += 1
            self._high_water_queued = max(self._high_water_queued, self._queued)
            self._submitted += 1
        try:
            future = self._executor.submit(wrapped)
        except Exception:
            with self._lock:
                self._queued = max(0, self._queued - 1)
            self._slots.release()
            raise

        def on_done(done: concurrent.futures.Future[Any]) -> None:
            with lifecycle_lock:
                was_started = started
            if done.cancelled() and not was_started:
                release_queued_slot(canceled=True)

        future.add_done_callback(on_done)
        return future

    def close_admission(self) -> None:
        with self._lock:
            self._closed = True

    def shutdown(self, *, wait: bool = True, cancel_futures: bool = True) -> None:
        self.close_admission()
        self._executor.shutdown(wait=wait, cancel_futures=cancel_futures)
        with _EXECUTORS_LOCK:
            if _EXECUTORS.get(self.name) is self:
                _EXECUTORS.pop(self.name, None)

    def metrics(self) -> dict[str, Any]:
        with self._lock:
            return {
                "name": self.name,
                "max_workers": self.max_workers,
                "max_queue": self.max_queue,
                "active": self._active,
                "queued": self._queued,
                "submitted": self._submitted,
                "completed": self._completed,
                "rejected": self._rejected,
                "high_water_active": self._high_water_active,
                "high_water_queued": self._high_water_queued,
                "accepting": not self._closed,
                "owners": dict(self._owners),
            }


def stop_all_admission() -> None:
    with _EXECUTORS_LOCK:
        executors = list(_EXECUTORS.values())
    for executor in executors:
        executor.close_admission()


# ---------------------------------------------------------------------------
# Standard subprocess ownership


class _TailBuffer:
    def __init__(self, limit: int) -> None:
        self.limit = max(1024, int(limit))
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._lock = threading.Lock()

    def append(self, data: bytes) -> None:
        if not data:
            return
        if len(data) > self.limit:
            data = data[-self.limit:]
        with self._lock:
            self._chunks.append(data)
            self._size += len(data)
            while self._chunks and self._size > self.limit:
                overflow = self._size - self.limit
                head = self._chunks[0]
                if len(head) <= overflow:
                    self._chunks.popleft()
                    self._size -= len(head)
                else:
                    self._chunks[0] = head[overflow:]
                    self._size -= overflow

    def text(self) -> str:
        with self._lock:
            data = b"".join(self._chunks)
        return data.decode("utf-8", errors="replace").strip()


@dataclass(frozen=True)
class ProcessResult:
    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    elapsed_seconds: float
    canceled: bool = False
    timed_out: bool = False
    termination_seconds: float | None = None


_CHILDREN_LOCK = threading.RLock()
_CHILDREN: dict[int, dict[str, Any]] = {}
_CHILDREN_STARTED = 0
_CHILDREN_HIGH_WATER = 0


def _command_list(command: Sequence[str | os.PathLike[str]]) -> list[str]:
    if isinstance(command, (str, bytes, os.PathLike)):
        raise TypeError("command must be a sequence; shell strings are not supported")
    cmd = [str(item) for item in command]
    if not cmd or not cmd[0].strip():
        raise ValueError("command executable is required")
    executable = cmd[0]
    if any(separator in executable for separator in ("/", "\\")) or Path(executable).is_absolute():
        candidate = Path(executable).expanduser()
        if not candidate.is_file():
            raise FileNotFoundError(executable)
        cmd[0] = str(candidate.resolve())
    else:
        found = shutil.which(executable)
        if not found:
            raise FileNotFoundError(executable)
        cmd[0] = str(Path(found).resolve())
    return cmd


def _windows_process_tree(root_pid: int) -> list[int]:
    if os.name != "nt":
        return []
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        return []
    parents: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    descendants: list[int] = []
    stack = list(parents.get(int(root_pid), []))
    seen: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        descendants.append(pid)
        stack.extend(parents.get(pid, []))
    return descendants


def _kill_windows_pid(pid: int) -> None:
    PROCESS_TERMINATE = 0x0001
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if handle:
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def _terminate_owned_process(proc: subprocess.Popen[bytes], grace: float) -> float:
    started = time.monotonic()
    descendants = set(_windows_process_tree(proc.pid))
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.wait(timeout=max(0.05, grace))
    except subprocess.TimeoutExpired:
        try:
            if os.name == "nt":
                descendants.update(_windows_process_tree(proc.pid))
                for pid in reversed(list(descendants)):
                    _kill_windows_pid(pid)
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    finally:
        # Descendants can outlive a parent that exits promptly after terminate.
        if os.name == "nt":
            descendants.update(_windows_process_tree(proc.pid))
            for pid in reversed(list(descendants)):
                _kill_windows_pid(pid)
        try:
            proc.wait(timeout=max(1.0, grace))
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()
    return max(0.0, time.monotonic() - started)


def _is_cancelled(cancel: CancellationToken | threading.Event | None) -> bool:
    return bool(cancel is not None and cancel.is_set())


def _cleanup_owned_paths(paths: Iterable[Path]) -> None:
    for path in paths:
        try:
            resolved = path.resolve()
            # Cleanup paths are caller-declared temporary ownership. Refuse
            # catastrophic roots even if a caller supplies a bad value.
            if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
                continue
            if resolved.is_dir():
                shutil.rmtree(resolved)
            else:
                resolved.unlink(missing_ok=True)
        except (OSError, RuntimeError):
            pass


def run_process(
    command: Sequence[str | os.PathLike[str]],
    *,
    timeout: float | None = 60.0,
    cancel: CancellationToken | threading.Event | None = None,
    input_bytes: bytes | None = None,
    max_output_bytes: int = 1 * 1024 * 1024,
    terminate_grace: float = 2.0,
    owner: str = "bridge",
    line_callback: Callable[[str, str], None] | None = None,
    stdout_chunk_callback: Callable[[bytes], None] | None = None,
    cleanup_paths: Iterable[str | os.PathLike[str]] = (),
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    max_input_bytes: int = 64 * 1024 * 1024,
) -> ProcessResult:
    global _CHILDREN_STARTED, _CHILDREN_HIGH_WATER
    owned_paths = [Path(item) for item in cleanup_paths]
    started = time.monotonic()
    try:
        cmd = _command_list(command)
    except Exception:
        _cleanup_owned_paths(owned_paths)
        raise
    if input_bytes is not None and len(input_bytes) > max(0, int(max_input_bytes)):
        _cleanup_owned_paths(owned_paths)
        raise ValueError(
            f"process stdin is {len(input_bytes)} bytes; limit is {max_input_bytes} bytes"
        )
    if _is_cancelled(cancel):
        _cleanup_owned_paths(owned_paths)
        return ProcessResult(
            command=cmd,
            returncode=-2,
            stdout="",
            stderr="",
            elapsed_seconds=max(0.0, time.monotonic() - started),
            canceled=True,
            termination_seconds=0.0,
        )

    timeout_value = None if timeout is None else max(0.05, float(timeout))
    stdout_tail = _TailBuffer(max_output_bytes)
    stderr_tail = _TailBuffer(max_output_bytes)
    canceled = False
    timed_out = False
    termination_seconds: float | None = None
    creationflags = 0
    popen_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        # The desktop host and optional agent/media helpers must never flash or
        # strand console windows.  Process-group ownership is retained for
        # bounded termination while CREATE_NO_WINDOW keeps children hidden.
        creationflags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        creationflags |= int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        popen_kwargs["start_new_session"] = True
    proc: subprocess.Popen[bytes] | None = None
    readers: list[threading.Thread] = []
    writer: threading.Thread | None = None
    callback_failed = threading.Event()
    callback_error_lock = threading.Lock()
    callback_errors: list[Exception] = []

    def read_pipe(pipe: Any, stream: str, tail: _TailBuffer) -> None:
        try:
            while True:
                if stream == "stdout" and stdout_chunk_callback is not None:
                    chunk = pipe.read(64 * 1024)
                else:
                    chunk = pipe.readline(64 * 1024)
                if not chunk:
                    break
                tail.append(chunk)
                if stream == "stdout" and stdout_chunk_callback is not None:
                    try:
                        stdout_chunk_callback(bytes(chunk))
                    except Exception as exc:
                        with callback_error_lock:
                            if not callback_errors:
                                callback_errors.append(exc)
                        callback_failed.set()
                        break
                if line_callback is not None:
                    try:
                        line_callback(stream, chunk.decode("utf-8", errors="replace").rstrip("\r\n"))
                    except Exception:
                        pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd is not None else None,
            env=dict(env) if env is not None else None,
            creationflags=creationflags,
            **popen_kwargs,
        )
        with _CHILDREN_LOCK:
            _CHILDREN[proc.pid] = {
                "pid": proc.pid,
                "owner": str(owner),
                "started_monotonic": started,
                "command": redact_text(" ".join(cmd), max_chars=512),
                "process": proc,
            }
            _CHILDREN_STARTED += 1
            _CHILDREN_HIGH_WATER = max(_CHILDREN_HIGH_WATER, len(_CHILDREN))

        readers = [
            threading.Thread(
                target=read_pipe,
                args=(proc.stdout, "stdout", stdout_tail),
                name=f"{owner}-stdout",
                daemon=True,
            ),
            threading.Thread(
                target=read_pipe,
                args=(proc.stderr, "stderr", stderr_tail),
                name=f"{owner}-stderr",
                daemon=True,
            ),
        ]
        for reader in readers:
            reader.start()

        if input_bytes is not None and proc.stdin is not None:
            def write_input() -> None:
                try:
                    view = memoryview(input_bytes)
                    for offset in range(0, len(view), 64 * 1024):
                        proc.stdin.write(view[offset:offset + 64 * 1024])
                    proc.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass

            writer = threading.Thread(
                target=write_input,
                name=f"{owner}-stdin",
                daemon=True,
            )
            writer.start()

        while proc.poll() is None:
            if callback_failed.is_set():
                termination_seconds = _terminate_owned_process(proc, terminate_grace)
                break
            if _is_cancelled(cancel):
                canceled = True
                termination_seconds = _terminate_owned_process(proc, terminate_grace)
                break
            if timeout_value is not None and time.monotonic() - started >= timeout_value:
                timed_out = True
                termination_seconds = _terminate_owned_process(proc, terminate_grace)
                break
            time.sleep(0.025)
        proc.wait()
    finally:
        if proc is not None and proc.poll() is None:
            termination_seconds = _terminate_owned_process(proc, terminate_grace)
        if proc is not None and proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if writer is not None:
            writer.join(timeout=max(1.0, terminate_grace + 0.5))
        for reader in readers:
            reader.join(timeout=max(1.0, terminate_grace + 0.5))
        if proc is not None:
            for pipe in (proc.stdout, proc.stderr):
                try:
                    if pipe is not None and not pipe.closed:
                        pipe.close()
                except OSError:
                    pass
            for reader in readers:
                if reader.is_alive():
                    reader.join(timeout=1.0)
            with _CHILDREN_LOCK:
                _CHILDREN.pop(proc.pid, None)
        _cleanup_owned_paths(owned_paths)

    if proc is None:
        # Kept for type checkers; Popen failures are re-raised above.
        raise RuntimeError("process did not start")

    with callback_error_lock:
        callback_error = callback_errors[0] if callback_errors else None
    if callback_error is not None:
        raise callback_error

    returncode = int(proc.returncode if proc.returncode is not None else -1)
    if canceled:
        returncode = -2
    elif timed_out:
        returncode = -1
    return ProcessResult(
        command=cmd,
        returncode=returncode,
        stdout=stdout_tail.text(),
        stderr=stderr_tail.text(),
        elapsed_seconds=max(0.0, time.monotonic() - started),
        canceled=canceled,
        timed_out=timed_out,
        termination_seconds=termination_seconds,
    )


def terminate_all_children(*, grace: float = 1.0) -> dict[str, Any]:
    with _CHILDREN_LOCK:
        rows = list(_CHILDREN.values())
    terminated: list[int] = []
    for row in rows:
        proc = row.get("process")
        if not isinstance(proc, subprocess.Popen) or proc.poll() is not None:
            continue
        _terminate_owned_process(proc, grace)
        terminated.append(int(proc.pid))
    return {"terminated": terminated, "remaining": child_process_metrics()["active"]}


def child_process_metrics() -> dict[str, Any]:
    now = time.monotonic()
    with _CHILDREN_LOCK:
        rows = [
            {
                "pid": int(item["pid"]),
                "owner": item["owner"],
                "age_seconds": round(max(0.0, now - float(item["started_monotonic"])), 3),
                "command": item["command"],
            }
            for item in _CHILDREN.values()
            if item.get("process") is not None and item["process"].poll() is None
        ]
        started = _CHILDREN_STARTED
        high_water = _CHILDREN_HIGH_WATER
    return {
        "active": len(rows),
        "started": started,
        "high_water_active": high_water,
        "children": rows,
    }


# ---------------------------------------------------------------------------
# Atomic JSON/state persistence


_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: weakref.WeakValueDictionary[str, threading.RLock] = weakref.WeakValueDictionary()


def _path_lock(path: Path) -> threading.RLock:
    key = os.path.normcase(str(path.resolve()))
    with _PATH_LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(key, threading.RLock())


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _backup_path(path: Path, index: int) -> Path:
    return path.with_suffix(path.suffix + (".bak" if index == 1 else f".bak.{index}"))


_WINDOWS_REPLACE_RETRY_DELAYS = (0.01, 0.02, 0.04, 0.08, 0.12, 0.16)


def _replace_file(source: Path, target: Path) -> None:
    """Replace a file, tolerating only short-lived Windows sharing locks."""

    for attempt in range(len(_WINDOWS_REPLACE_RETRY_DELAYS) + 1):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            retryable = os.name == "nt" and (
                isinstance(exc, PermissionError)
                or getattr(exc, "winerror", None) in {5, 32, 33}
            )
            if not retryable or attempt >= len(_WINDOWS_REPLACE_RETRY_DELAYS):
                raise
            time.sleep(_WINDOWS_REPLACE_RETRY_DELAYS[attempt])


def atomic_write_json(
    path: str | os.PathLike[str] | Path,
    payload: Any,
    *,
    backup_count: int = 1,
    indent: int | None = 2,
    sort_keys: bool = False,
    fault_hook: Callable[[str, Path], None] | None = None,
    max_bytes: int | None = None,
) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=indent, sort_keys=sort_keys) + "\n").encode("utf-8")
    limit = max_bytes if max_bytes is not None else env_int(
        "VME_ATOMIC_JSON_MAX_BYTES",
        64 * 1024 * 1024,
        1024,
        512 * 1024 * 1024,
    )
    if len(data) > max(1, int(limit)):
        raise ValueError(f"JSON state is {len(data)} bytes; limit is {limit} bytes")
    lock = _path_lock(target)
    with lock:
        fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        temp = Path(temp_name)
        try:
            if fault_hook:
                fault_hook("before_write", temp)
            with os.fdopen(fd, "wb") as handle:
                midpoint = len(data) // 2
                handle.write(data[:midpoint])
                handle.flush()
                if fault_hook:
                    fault_hook("during_write", temp)
                handle.write(data[midpoint:])
                handle.flush()
                os.fsync(handle.fileno())
            if fault_hook:
                fault_hook("before_replace", temp)

            count = max(0, min(10, int(backup_count)))
            if target.exists() and count:
                for index in range(count, 1, -1):
                    older = _backup_path(target, index - 1)
                    newer = _backup_path(target, index)
                    if older.exists():
                        _replace_file(older, newer)
                backup = _backup_path(target, 1)
                backup_fd, backup_temp_name = tempfile.mkstemp(
                    prefix=f".{backup.name}.", suffix=".tmp", dir=str(target.parent)
                )
                backup_temp = Path(backup_temp_name)
                try:
                    with os.fdopen(backup_fd, "wb") as backup_handle, target.open("rb") as source:
                        shutil.copyfileobj(source, backup_handle, length=1024 * 1024)
                        backup_handle.flush()
                        os.fsync(backup_handle.fileno())
                    _replace_file(backup_temp, backup)
                finally:
                    backup_temp.unlink(missing_ok=True)
                if fault_hook:
                    fault_hook("after_backup", temp)
            _replace_file(temp, target)
            if fault_hook:
                fault_hook("after_replace", target)
            _fsync_directory(target.parent)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            temp.unlink(missing_ok=True)
            raise
        finally:
            temp.unlink(missing_ok=True)


def read_json_recover(
    path: str | os.PathLike[str] | Path,
    *,
    backup_count: int = 1,
    validator: Callable[[Any], bool] | None = None,
    max_bytes: int | None = None,
) -> tuple[Any, Path]:
    target = Path(path)
    errors: list[str] = []
    limit = max_bytes if max_bytes is not None else env_int(
        "VME_ATOMIC_JSON_MAX_BYTES",
        64 * 1024 * 1024,
        1024,
        512 * 1024 * 1024,
    )
    candidates = [target, *(_backup_path(target, index) for index in range(1, max(0, backup_count) + 1))]
    with _path_lock(target):
        for candidate in candidates:
            if not candidate.is_file():
                continue
            try:
                size = candidate.stat().st_size
                if size > max(1, int(limit)):
                    raise ValueError(f"state is {size} bytes; limit is {limit} bytes")
                data = json.loads(candidate.read_text(encoding="utf-8-sig"))
                if validator is not None and not validator(data):
                    raise ValueError("state validator rejected payload")
                return data, candidate
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                errors.append(f"{candidate.name}: {type(exc).__name__}")
    detail = "; ".join(errors) if errors else "no primary or backup file exists"
    raise ValueError(f"could not recover JSON state {target.name}: {detail}")


ATOMIC_TEMP_SCAN_MAX_ENTRIES = env_int(
    "VME_ATOMIC_TEMP_SCAN_MAX_ENTRIES", 10_000, 128, 250_000
)


def cleanup_atomic_temps(
    directory: str | os.PathLike[str] | Path, *,
    older_than_seconds: float = 3600.0,
    max_entries: int = ATOMIC_TEMP_SCAN_MAX_ENTRIES,
) -> int:
    root = Path(directory)
    cutoff = time.time() - max(0.0, older_than_seconds)
    removed = 0
    try:
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries, start=1):
                if index > max(1, int(max_entries)):
                    break
                try:
                    if (
                        entry.is_symlink()
                        or not entry.name.startswith(".")
                        or not entry.name.endswith(".tmp")
                        or not entry.is_file(follow_symlinks=False)
                        or entry.stat(follow_symlinks=False).st_mtime > cutoff
                    ):
                        continue
                    Path(entry.path).unlink()
                    removed += 1
                except OSError:
                    continue
    except OSError:
        return 0
    return removed


# ---------------------------------------------------------------------------
# Standard job state contract


class JobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCEL_REQUESTED = "cancel-requested"
    CANCELED = "canceled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed-out"


TERMINAL_JOB_STATES = {
    JobState.CANCELED.value,
    JobState.SUCCEEDED.value,
    JobState.FAILED.value,
    JobState.TIMED_OUT.value,
}
_JOB_STATE_ALIASES = {
    "bootstrapping-pip": JobState.RUNNING.value,
    "bootstrapping_pip": JobState.RUNNING.value,
    "canceling": JobState.CANCEL_REQUESTED.value,
    "cancelling": JobState.CANCEL_REQUESTED.value,
    "cancel_requested": JobState.CANCEL_REQUESTED.value,
    "cancelled": JobState.CANCELED.value,
    "completed": JobState.SUCCEEDED.value,
    "done": JobState.SUCCEEDED.value,
    "error": JobState.FAILED.value,
    "submitting": JobState.QUEUED.value,
    "timeout": JobState.TIMED_OUT.value,
    "timed_out": JobState.TIMED_OUT.value,
}


def canonical_job_state(value: Any) -> str:
    state = str(value or JobState.QUEUED.value).strip().lower()
    state = _JOB_STATE_ALIASES.get(state, state.replace("_", "-"))
    allowed = {item.value for item in JobState}
    return state if state in allowed else JobState.FAILED.value


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def standardize_job_snapshot(job: Mapping[str, Any], *, diagnostic_chars: int = 4096) -> dict[str, Any]:
    public = {str(key): copy.deepcopy(value) for key, value in job.items() if not str(key).startswith("_")}
    state = canonical_job_state(public.get("state", public.get("status")))
    public["state"] = state
    public.setdefault("queued_at", public.get("created_at"))
    public.setdefault("started_at", None)
    public.setdefault("cancel_requested_at", None)
    public.setdefault("finished_at", None)
    public.setdefault("updated_at", public.get("created_at"))
    public["terminal"] = state in TERMINAL_JOB_STATES
    try:
        progress = float(public.get("progress") or 0.0)
        if not math.isfinite(progress):
            raise ValueError("non-finite progress")
    except (TypeError, ValueError, OverflowError):
        progress = 0.0
    public["progress"] = max(0.0, min(100.0, progress))
    if public.get("error"):
        public["error"] = redact_text(public["error"], max_chars=diagnostic_chars)
    if public.get("diagnostics") is not None:
        public["diagnostics"] = bounded_diagnostic(public["diagnostics"], max_chars=diagnostic_chars)
    return redact_value(public, max_depth=16, max_items=2_000, max_string=diagnostic_chars)


_JOB_REGISTRIES_LOCK = threading.RLock()
_JOB_REGISTRIES: dict[str, "JobRegistry"] = {}


class JobRegistry:
    """Thread-safe canonical job state with TTL and terminal cleanup hooks."""

    def __init__(self, name: str, *, retention_ttl: float = 3600.0, max_retained: int = 200) -> None:
        self.name = str(name)
        self.retention_ttl = max(1.0, float(retention_ttl))
        self.max_retained = max(1, int(max_retained))
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._tokens: dict[str, CancellationToken] = {}
        self._cleanup: dict[str, list[Callable[[], None]]] = {}
        self._created = 0
        self._pruned = 0
        self._high_water_retained = 0
        with _JOB_REGISTRIES_LOCK:
            if self.name in _JOB_REGISTRIES:
                raise ValueError(f"job registry already exists: {self.name}")
            _JOB_REGISTRIES[self.name] = self

    def create(
        self,
        *,
        owner: str,
        public: Mapping[str, Any] | None = None,
        private: Mapping[str, Any] | None = None,
        cleanup: Iterable[Callable[[], None]] = (),
        job_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        identifier = str(job_id or uuid.uuid4().hex[:16])
        job = {
            "id": identifier,
            "owner": str(owner),
            "state": JobState.QUEUED.value,
            "progress": 0.0,
            "queued_at": now,
            "started_at": None,
            "cancel_requested_at": None,
            "finished_at": None,
            "updated_at": now,
            "error": None,
            "diagnostics": None,
            "_private": dict(private or {}),
            "_finished_monotonic": None,
            "_cleanup_ran": False,
        }
        for key, value in (public or {}).items():
            if not str(key).startswith("_") and key not in {"id", "state"}:
                job[str(key)] = copy.deepcopy(value)
        with self._lock:
            if identifier in self._jobs:
                raise ValueError(f"job already exists: {identifier}")
            self._jobs[identifier] = job
            self._tokens[identifier] = CancellationToken()
            self._cleanup[identifier] = list(cleanup)
            self._created += 1
            self._high_water_retained = max(self._high_water_retained, len(self._jobs))
            self._prune_locked()
            return standardize_job_snapshot(job)

    def token(self, job_id: str) -> CancellationToken | None:
        with self._lock:
            return self._tokens.get(str(job_id))

    def transition(self, job_id: str, state: JobState | str, **fields: Any) -> dict[str, Any] | None:
        target = canonical_job_state(state.value if isinstance(state, JobState) else state)
        cleanup: list[Callable[[], None]] = []
        with self._lock:
            job = self._jobs.get(str(job_id))
            if not job:
                return None
            current = canonical_job_state(job.get("state"))
            if current in TERMINAL_JOB_STATES and target != current:
                raise ValueError(f"job {job_id} is already terminal ({current})")
            now = utc_now()
            job["state"] = target
            job["updated_at"] = now
            if target == JobState.RUNNING.value:
                job["started_at"] = job.get("started_at") or now
            if target == JobState.CANCEL_REQUESTED.value:
                job["cancel_requested_at"] = job.get("cancel_requested_at") or now
                self._tokens[str(job_id)].cancel(str(fields.get("reason") or "cancel requested"))
            if target in TERMINAL_JOB_STATES:
                job["finished_at"] = job.get("finished_at") or now
                job["_finished_monotonic"] = time.monotonic()
                if not job.get("_cleanup_ran"):
                    job["_cleanup_ran"] = True
                    cleanup = list(self._cleanup.get(str(job_id), []))
            for key, value in fields.items():
                if key.startswith("_"):
                    continue
                if key == "progress":
                    value = max(0.0, min(100.0, float(value or 0.0)))
                elif key in {"error", "diagnostics", "reason"} and value is not None:
                    value = bounded_diagnostic(value, max_chars=4096)
                job[key] = bounded_payload(value)
            snapshot = standardize_job_snapshot(job)
            if target in TERMINAL_JOB_STATES:
                # The public summary remains queryable, but request/context
                # graphs and cancellation/cleanup objects have no terminal
                # purpose and can otherwise dominate a long session's memory.
                job["_private"] = {}
                self._tokens.pop(str(job_id), None)
                self._cleanup.pop(str(job_id), None)
                self._prune_locked()
        for callback in cleanup:
            try:
                callback()
            except Exception:
                pass
        return snapshot

    def request_cancel(self, job_id: str, reason: str = "cancel requested") -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id))
            if not job:
                return None
            state = canonical_job_state(job.get("state"))
        if state == JobState.QUEUED.value:
            token = self.token(job_id)
            if token:
                token.cancel(reason)
            return self.transition(job_id, JobState.CANCELED, error=reason)
        if state == JobState.RUNNING.value:
            return self.transition(job_id, JobState.CANCEL_REQUESTED, reason=reason)
        return self.get(job_id)

    def get(self, job_id: str, *, include_private: bool = False) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id))
            if not job:
                return None
            out = standardize_job_snapshot(job)
            if include_private:
                out["private"] = redact_value(job.get("_private", {}))
            return out

    def list(self, *, limit: int | None = None, offset: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            self._prune_locked()
            rows = list(reversed(list(self._jobs.values())))
            start = max(0, int(offset))
            stop = len(rows) if limit is None else start + max(1, min(int(limit), self.max_retained))
            return [standardize_job_snapshot(job) for job in rows[start:stop]]

    def _prune_locked(self) -> None:
        now = time.monotonic()
        terminal = [
            (identifier, job)
            for identifier, job in self._jobs.items()
            if canonical_job_state(job.get("state")) in TERMINAL_JOB_STATES
        ]
        remove = {
            identifier
            for identifier, job in terminal
            if job.get("_finished_monotonic") is not None
            and now - float(job["_finished_monotonic"]) > self.retention_ttl
        }
        remaining_terminal = [(identifier, job) for identifier, job in terminal if identifier not in remove]
        if len(remaining_terminal) > self.max_retained:
            remove.update(identifier for identifier, _ in remaining_terminal[: -self.max_retained])
        for identifier in remove:
            self._jobs.pop(identifier, None)
            self._tokens.pop(identifier, None)
            self._cleanup.pop(identifier, None)
        self._pruned += len(remove)

    def metrics(self) -> dict[str, Any]:
        with self._lock:
            counts = {state.value: 0 for state in JobState}
            cancellation_ages: list[float] = []
            for identifier, job in self._jobs.items():
                counts[canonical_job_state(job.get("state"))] += 1
                token = self._tokens.get(identifier)
                if token and token.age_seconds is not None:
                    cancellation_ages.append(token.age_seconds)
            return {
                "name": self.name,
                "retained": len(self._jobs),
                "states": counts,
                "oldest_cancellation_age_seconds": round(max(cancellation_ages), 3) if cancellation_ages else None,
                "retention_ttl_seconds": self.retention_ttl,
                "max_retained": self.max_retained,
                "created": self._created,
                "pruned": self._pruned,
                "high_water_retained": self._high_water_retained,
            }

    def close(self) -> None:
        """Cancel live tokens, run outstanding cleanup once, and unregister."""
        callbacks: list[Callable[[], None]] = []
        with self._lock:
            for identifier, token in self._tokens.items():
                token.cancel("job registry closed")
                job = self._jobs.get(identifier)
                if job is not None and not job.get("_cleanup_ran"):
                    job["_cleanup_ran"] = True
                    callbacks.extend(self._cleanup.get(identifier, []))
            self._jobs.clear()
            self._tokens.clear()
            self._cleanup.clear()
        with _JOB_REGISTRIES_LOCK:
            if _JOB_REGISTRIES.get(self.name) is self:
                _JOB_REGISTRIES.pop(self.name, None)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Resource metrics and graceful shutdown


_METRIC_SOURCES_LOCK = threading.RLock()
_METRIC_SOURCES: dict[str, Callable[[], Any]] = {}
_TEMP_PATHS_LOCK = threading.RLock()
_TEMP_PATHS: set[str] = set()
_PROCESS_METRICS_LOCK = threading.RLock()
_PROCESS_BASELINE: dict[str, int] | None = None
_PROCESS_HIGH_WATER: dict[str, int] = {}


def _native_process_metrics() -> dict[str, int]:
    """Small standard-library-only process snapshot for leak/stress tests."""
    rss_bytes = 0
    private_bytes = 0
    handle_count = 0
    memory_metrics_available = 0
    handle_metrics_available = 0
    if os.name == "nt":
        class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.argtypes = []
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.GetProcessHandleCount.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            ]
            kernel32.GetProcessHandleCount.restype = ctypes.c_int
            psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
                ctypes.c_ulong,
            ]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            process = kernel32.GetCurrentProcess()
            counters = PROCESS_MEMORY_COUNTERS_EX()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(
                process, ctypes.byref(counters), counters.cb
            ):
                rss_bytes = int(counters.WorkingSetSize)
                private_bytes = int(counters.PrivateUsage)
                memory_metrics_available = 1
            count = ctypes.c_ulong()
            if kernel32.GetProcessHandleCount(process, ctypes.byref(count)):
                handle_count = int(count.value)
                handle_metrics_available = 1
        except Exception:
            pass
    else:
        try:
            import resource

            rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            rss_bytes = rss if sys.platform == "darwin" else rss * 1024
            private_bytes = rss_bytes
            memory_metrics_available = 1
        except Exception:
            pass
        try:
            handle_count = len(os.listdir("/proc/self/fd"))
            handle_metrics_available = 1
        except OSError:
            pass
    return {
        "threads": int(threading.active_count()),
        "handles": handle_count,
        "rss_bytes": rss_bytes,
        "private_bytes": private_bytes,
        "memory_metrics_available": memory_metrics_available,
        "handle_metrics_available": handle_metrics_available,
        "gc_objects": int(len(gc.get_objects())),
    }


def process_resource_metrics() -> dict[str, Any]:
    global _PROCESS_BASELINE
    current = _native_process_metrics()
    with _PROCESS_METRICS_LOCK:
        if _PROCESS_BASELINE is None:
            _PROCESS_BASELINE = dict(current)
        for key, value in current.items():
            _PROCESS_HIGH_WATER[key] = max(int(value), int(_PROCESS_HIGH_WATER.get(key, value)))
        baseline = dict(_PROCESS_BASELINE)
        high_water = dict(_PROCESS_HIGH_WATER)
    return {
        "current": current,
        "baseline": baseline,
        "high_water": high_water,
        "delta_from_baseline": {
            key: int(current.get(key, 0)) - int(baseline.get(key, 0))
            for key in current
        },
    }


def register_metric_source(name: str, callback: Callable[[], Any]) -> None:
    with _METRIC_SOURCES_LOCK:
        _METRIC_SOURCES[str(name)] = callback


def unregister_metric_source(name: str) -> None:
    with _METRIC_SOURCES_LOCK:
        _METRIC_SOURCES.pop(str(name), None)


def register_temp_path(path: str | os.PathLike[str] | Path) -> None:
    with _TEMP_PATHS_LOCK:
        _TEMP_PATHS.add(str(Path(path)))


def unregister_temp_path(path: str | os.PathLike[str] | Path) -> None:
    with _TEMP_PATHS_LOCK:
        _TEMP_PATHS.discard(str(Path(path)))


def resource_metrics() -> dict[str, Any]:
    with _EXECUTORS_LOCK:
        executors = {name: executor.metrics() for name, executor in _EXECUTORS.items()}
    with _JOB_REGISTRIES_LOCK:
        jobs = {name: registry.metrics() for name, registry in _JOB_REGISTRIES.items()}
    with _TEMP_PATHS_LOCK:
        temp_paths = sorted(_TEMP_PATHS)
    with _METRIC_SOURCES_LOCK:
        sources = list(_METRIC_SOURCES.items())
    custom: dict[str, Any] = {}
    for name, callback in sources:
        try:
            custom[name] = redact_value(callback(), max_depth=12, max_items=2_000, max_string=2048)
        except Exception as exc:
            custom[name] = {"error": redact_text(exc, max_chars=512)}
    return {
        "captured_at": utc_now(),
        "process": process_resource_metrics(),
        "executors": executors,
        "children": child_process_metrics(),
        "jobs": jobs,
        "temp_paths": {"count": len(temp_paths), "paths": temp_paths[:128]},
        "sources": custom,
    }


@dataclass(frozen=True)
class ShutdownCallback:
    name: str
    callback: Callable[[], Any]
    order: int
    timeout: float


class ShutdownRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._callbacks: dict[str, ShutdownCallback] = {}
        self._started = False
        self._result: dict[str, Any] | None = None

    def register(self, name: str, callback: Callable[[], Any], *, order: int = 100, timeout: float = 3.0) -> None:
        with self._lock:
            if self._started:
                raise RuntimeError("shutdown has already started")
            self._callbacks[str(name)] = ShutdownCallback(
                name=str(name), callback=callback, order=int(order), timeout=max(0.05, float(timeout))
            )

    def unregister(self, name: str) -> None:
        with self._lock:
            if not self._started:
                self._callbacks.pop(str(name), None)

    def shutdown(self, reason: str, *, timeout: float = 10.0) -> dict[str, Any]:
        with self._lock:
            if self._result is not None:
                return copy.deepcopy(self._result)
            if self._started:
                return {"reason": redact_text(reason), "in_progress": True}
            self._started = True
            callbacks = sorted(self._callbacks.values(), key=lambda item: (item.order, item.name))
        stop_all_admission()
        deadline = time.monotonic() + max(0.1, float(timeout))
        results: list[dict[str, Any]] = []
        for item in callbacks:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                results.append({"name": item.name, "ok": False, "error": "global shutdown deadline exceeded"})
                continue
            holder: dict[str, Any] = {}

            def invoke(
                callback: Callable[[], Any] = item.callback,
                result_holder: dict[str, Any] = holder,
            ) -> None:
                try:
                    result_holder["result"] = callback()
                    result_holder["ok"] = True
                except Exception as exc:
                    result_holder["ok"] = False
                    result_holder["error"] = redact_text(exc, max_chars=1024)

            thread = threading.Thread(target=invoke, name=f"shutdown-{item.name}", daemon=True)
            started = time.monotonic()
            thread.start()
            thread.join(timeout=min(item.timeout, remaining))
            if thread.is_alive():
                results.append({
                    "name": item.name,
                    "ok": False,
                    "error": f"callback exceeded {min(item.timeout, remaining):.3f}s",
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                })
            else:
                results.append({
                    "name": item.name,
                    "ok": bool(holder.get("ok")),
                    "result": redact_value(holder.get("result")),
                    "error": holder.get("error"),
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                })
        result = {
            "reason": redact_text(reason, max_chars=512),
            "callbacks": results,
            "ok": all(row.get("ok") for row in results),
            "finished_at": utc_now(),
        }
        with self._lock:
            self._result = copy.deepcopy(result)
        return result


SHUTDOWN_REGISTRY = ShutdownRegistry()


def install_redacting_filter(handler: logging.Handler) -> None:
    if not any(isinstance(item, RedactingLogFilter) for item in handler.filters):
        handler.addFilter(RedactingLogFilter())


__all__ = [
    "AdmissionRejected",
    "BodyPolicy",
    "BoundedExecutor",
    "CancellationLimits",
    "CancellationToken",
    "JobRegistry",
    "JobState",
    "ProcessResult",
    "ProjectComplexityLimits",
    "RedactingLogFilter",
    "SHUTDOWN_REGISTRY",
    "TERMINAL_JOB_STATES",
    "atomic_write_json",
    "body_policy_for",
    "cancellation_limits",
    "bounded_diagnostic",
    "bounded_exception",
    "bounded_payload",
    "canonical_job_state",
    "child_process_metrics",
    "cleanup_atomic_temps",
    "config_summary",
    "config_warnings",
    "env_bool",
    "env_float",
    "env_int",
    "env_path",
    "env_string",
    "install_redacting_filter",
    "project_complexity_limits",
    "process_resource_metrics",
    "read_json_recover",
    "redact_text",
    "redact_value",
    "register_metric_source",
    "register_personal_value",
    "register_temp_path",
    "resource_metrics",
    "run_process",
    "standardize_job_snapshot",
    "stop_all_admission",
    "terminate_all_children",
    "unregister_metric_source",
    "unregister_temp_path",
    "utc_now",
    "validate_json_shape",
    "validate_project_complexity",
    "validate_route_complexity",
]
