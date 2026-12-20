"""Typed, bounded, checkpointable control-workspace contracts."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .artifact import validate_artifact_identity
from .event import EventIdentity, validate_event_identity
from .json_value import (
    encoded_json_size,
    freeze_json_value,
    thaw_json_value,
    validate_json_value,
)
from .session import SessionIdentity, validate_session_identity


CONTROL_WORKSPACE_SCHEMA_VERSION = 1
CONTROL_VALUE_TYPES = ("artifact_ref", "json", "text")
MAX_CONTROL_ENTRY_BYTES = 65_536
MAX_CONTROL_WORKSPACE_BYTES = 262_144
MAX_CONTROL_WORKSPACE_ENTRIES = 256
_KEY_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_ENTRY_FIELDS = ("schema_version", "key", "value_type", "value", "source_event")
_WORKSPACE_FIELDS = (
    "schema_version",
    "session",
    "workspace_id",
    "revision",
    "entries",
)


def _canonical_integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or int(value) != value:
        return None
    return int(value)


def _exact_fields(
    value: Any, expected: tuple[str, ...], kind: str
) -> tuple[Mapping[str, Any] | None, tuple[str, ...]]:
    if not isinstance(value, Mapping):
        return None, (f"$: must be a {kind} object",)
    if any(not isinstance(name, str) for name in value):
        return None, ("$: field names must be strings",)
    issues = tuple(
        f"$.{name}: unexpected field"
        for name in sorted(value)
        if name not in expected
    ) + tuple(f"$.{name}: is required" for name in expected if name not in value)
    if issues:
        return None, issues
    return value, ()


def _prefixed(issues: Sequence[str], path: str) -> tuple[str, ...]:
    return tuple(
        path + issue[1:] if issue.startswith("$") else f"{path}: {issue}"
        for issue in issues
    )


def _validate_schema_version(value: Any) -> tuple[str, ...]:
    integer = _canonical_integer(value)
    if integer is None:
        return ("$.schema_version: must be an integer",)
    if integer != CONTROL_WORKSPACE_SCHEMA_VERSION:
        return (
            f"$.schema_version: expected {CONTROL_WORKSPACE_SCHEMA_VERSION}, got {value!r}",
        )
    return ()


def validate_control_workspace_key(value: Any, path: str = "$.key") -> tuple[str, ...]:
    if not isinstance(value, str) or not value:
        return (f"{path}: must be a nonempty string",)
    if not _KEY_PATTERN.fullmatch(value):
        return (f"{path}: must match {_KEY_PATTERN.pattern}",)
    return ()


def _coerce_session(value: Any) -> SessionIdentity:
    if isinstance(value, SessionIdentity):
        return value
    issues = validate_session_identity(value)
    if issues:
        raise ValueError("; ".join(_prefixed(issues, "$.session")))
    if not isinstance(value, Mapping):
        raise TypeError("session must be an object")
    return SessionIdentity(**dict(value))


def _coerce_event(value: Any) -> EventIdentity | None:
    if value is None or isinstance(value, EventIdentity):
        return value
    issues = validate_event_identity(value)
    if issues:
        raise ValueError("; ".join(_prefixed(issues, "$.source_event")))
    if not isinstance(value, Mapping):
        raise TypeError("source event must be an object")
    return EventIdentity(**dict(value))


@dataclass(frozen=True)
class ControlWorkspaceEntry:
    """One named value held outside the model prompt."""

    schema_version: int
    key: str
    value_type: str
    value: Any
    source_event: EventIdentity | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_event", _coerce_event(self.source_event))
        issues = validate_control_workspace_entry(
            {
                "schema_version": self.schema_version,
                "key": self.key,
                "value_type": self.value_type,
                "value": self.value,
                "source_event": (
                    None
                    if self.source_event is None
                    else self.source_event.as_dict()
                ),
            }
        )
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "value", freeze_json_value(self.value))

    @property
    def encoded_bytes(self) -> int:
        return encoded_json_size(self.value)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "key": self.key,
            "value_type": self.value_type,
            "value": thaw_json_value(self.value),
            "source_event": (
                None if self.source_event is None else self.source_event.as_dict()
            ),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ControlWorkspaceEntry":
        if isinstance(value, cls):
            return value
        issues = validate_control_workspace_entry(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("control workspace entry must be an object")
        return cls(
            schema_version=value["schema_version"],
            key=value["key"],
            value_type=value["value_type"],
            value=value["value"],
            source_event=_coerce_event(value["source_event"]),
        )


def validate_control_workspace_entry(value: Any) -> tuple[str, ...]:
    if isinstance(value, ControlWorkspaceEntry):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _ENTRY_FIELDS, "control workspace entry")
        if fields is None:
            return issues

    issues = list(_validate_schema_version(fields["schema_version"]))
    issues.extend(validate_control_workspace_key(fields["key"]))
    value_type = fields["value_type"]
    if value_type not in CONTROL_VALUE_TYPES:
        issues.append(
            "$.value_type: must be one of " + ", ".join(CONTROL_VALUE_TYPES)
        )

    entry_value = fields["value"]
    issues.extend(validate_json_value(entry_value, "$.value"))
    if value_type == "text" and not isinstance(entry_value, str):
        issues.append("$.value: must be a string for value_type text")
    if value_type == "artifact_ref":
        issues.extend(_prefixed(validate_artifact_identity(entry_value), "$.value"))
    if not validate_json_value(entry_value):
        if encoded_json_size(entry_value) > MAX_CONTROL_ENTRY_BYTES:
            issues.append(
                f"$.value: encoded size exceeds {MAX_CONTROL_ENTRY_BYTES} bytes; use an artifact reference"
            )

    source_event = fields["source_event"]
    if source_event is not None:
        issues.extend(
            _prefixed(validate_event_identity(source_event), "$.source_event")
        )
    return tuple(issues)


@dataclass(frozen=True)
class ControlWorkspaceSnapshot:
    """Complete deterministic control-workspace checkpoint projection."""

    schema_version: int
    session: SessionIdentity
    workspace_id: str
    revision: int
    entries: tuple[ControlWorkspaceEntry, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "session", _coerce_session(self.session))
        object.__setattr__(
            self,
            "entries",
            tuple(ControlWorkspaceEntry.from_dict(entry) for entry in self.entries),
        )
        issues = validate_control_workspace_snapshot(self)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "revision", int(self.revision))
        canonical = tuple(
            sorted(self.entries, key=lambda entry: entry.key)
        )
        object.__setattr__(self, "entries", canonical)

    @property
    def encoded_bytes(self) -> int:
        return sum(encoded_json_size(entry.as_dict()) for entry in self.entries)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session": self.session.as_dict(),
            "workspace_id": self.workspace_id,
            "revision": self.revision,
            "entries": [entry.as_dict() for entry in self.entries],
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ControlWorkspaceSnapshot":
        if isinstance(value, cls):
            return value
        issues = validate_control_workspace_snapshot(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("control workspace snapshot must be an object")
        return cls(
            schema_version=value["schema_version"],
            session=_coerce_session(value["session"]),
            workspace_id=value["workspace_id"],
            revision=value["revision"],
            entries=tuple(
                ControlWorkspaceEntry.from_dict(item) for item in value["entries"]
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ControlWorkspaceSnapshot":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        return cls.from_dict(json.loads(decoded))


def validate_control_workspace_snapshot(value: Any) -> tuple[str, ...]:
    if isinstance(value, ControlWorkspaceSnapshot):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(
            value, _WORKSPACE_FIELDS, "control workspace snapshot"
        )
        if fields is None:
            return issues

    issues = list(_validate_schema_version(fields["schema_version"]))
    issues.extend(
        _prefixed(validate_session_identity(fields["session"]), "$.session")
    )
    issues.extend(
        validate_control_workspace_key(fields["workspace_id"], "$.workspace_id")
    )
    revision = _canonical_integer(fields["revision"])
    if revision is None:
        issues.append("$.revision: must be an integer")
    elif revision < 0:
        issues.append("$.revision: must be at least 0")

    entries = fields["entries"]
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes, bytearray)):
        issues.append("$.entries: must be an array")
        return tuple(issues)
    if len(entries) > MAX_CONTROL_WORKSPACE_ENTRIES:
        issues.append(
            f"$.entries: must contain at most {MAX_CONTROL_WORKSPACE_ENTRIES} entries"
        )
    keys: dict[str, int] = {}
    total_bytes = 0
    for index, entry in enumerate(entries):
        entry_issues = validate_control_workspace_entry(entry)
        issues.extend(_prefixed(entry_issues, f"$.entries[{index}]"))
        if isinstance(entry, ControlWorkspaceEntry):
            payload = entry.as_dict()
        elif isinstance(entry, Mapping):
            payload = entry
        else:
            continue
        key = payload.get("key")
        if isinstance(key, str):
            if key in keys:
                issues.append(
                    f"$.entries[{index}].key: duplicate key {key!r}; first seen at $.entries[{keys[key]}]"
                )
            else:
                keys[key] = index
        if not entry_issues:
            canonical = (
                entry.as_dict()
                if isinstance(entry, ControlWorkspaceEntry)
                else ControlWorkspaceEntry.from_dict(entry).as_dict()
            )
            total_bytes += encoded_json_size(canonical)
    if total_bytes > MAX_CONTROL_WORKSPACE_BYTES:
        issues.append(
            f"$.entries: encoded size exceeds {MAX_CONTROL_WORKSPACE_BYTES} bytes"
        )
    return tuple(issues)


__all__ = [
    "CONTROL_VALUE_TYPES",
    "CONTROL_WORKSPACE_SCHEMA_VERSION",
    "MAX_CONTROL_ENTRY_BYTES",
    "MAX_CONTROL_WORKSPACE_BYTES",
    "MAX_CONTROL_WORKSPACE_ENTRIES",
    "ControlWorkspaceEntry",
    "ControlWorkspaceSnapshot",
    "validate_control_workspace_entry",
    "validate_control_workspace_key",
    "validate_control_workspace_snapshot",
]
