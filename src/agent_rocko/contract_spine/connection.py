"""Versioned client/runtime connection contracts.

The connection spine is transport-neutral.  A native UI, CLI, local socket,
or remote API may frame these values differently while preserving the same
snapshot and event semantics.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .json_value import freeze_json_value, thaw_json_value, validate_json_value
from .session import SessionIdentity, validate_session_identity


CONNECTION_SCHEMA_VERSION = 1
_CURSOR_FIELDS = ("schema_version", "generation", "sequence")
_SNAPSHOT_FIELDS = ("schema_version", "session", "cursor", "state")
_EVENT_FIELDS = (
    "schema_version",
    "session",
    "cursor",
    "event_type",
    "changes",
    "removed_keys",
)


def _canonical_integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or int(value) != value:
        return None
    return int(value)


def _exact_fields(
    value: Any,
    expected: tuple[str, ...],
    kind: str,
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
    return tuple(path + issue[1:] if issue.startswith("$") else f"{path}: {issue}" for issue in issues)


def _validate_schema_version(value: Any) -> tuple[str, ...]:
    integer = _canonical_integer(value)
    if integer is None:
        return ("$.schema_version: must be an integer",)
    if integer != CONNECTION_SCHEMA_VERSION:
        return (
            f"$.schema_version: expected {CONNECTION_SCHEMA_VERSION}, got {value!r}",
        )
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


@dataclass(frozen=True)
class ConnectionCursor:
    """Monotonic position within one runtime generation."""

    schema_version: int
    generation: int
    sequence: int

    def __post_init__(self) -> None:
        issues = validate_connection_cursor(self)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "generation", int(self.generation))
        object.__setattr__(self, "sequence", int(self.sequence))

    def as_dict(self) -> dict[str, int]:
        return {field: getattr(self, field) for field in _CURSOR_FIELDS}

    @classmethod
    def from_dict(cls, value: Any) -> "ConnectionCursor":
        if isinstance(value, cls):
            return value
        issues = validate_connection_cursor(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("connection cursor must be an object")
        return cls(**{field: value[field] for field in _CURSOR_FIELDS})


def validate_connection_cursor(value: Any) -> tuple[str, ...]:
    if isinstance(value, ConnectionCursor):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _CURSOR_FIELDS, "connection cursor")
        if fields is None:
            return issues
    issues = list(_validate_schema_version(fields["schema_version"]))
    generation = _canonical_integer(fields["generation"])
    sequence = _canonical_integer(fields["sequence"])
    if generation is None:
        issues.append("$.generation: must be an integer")
    elif generation < 1:
        issues.append("$.generation: must be at least 1")
    if sequence is None:
        issues.append("$.sequence: must be an integer")
    elif sequence < 0:
        issues.append("$.sequence: must be at least 0")
    return tuple(issues)


@dataclass(frozen=True)
class ConnectionSnapshot:
    """Authoritative complete client projection at one cursor."""

    schema_version: int
    session: SessionIdentity
    cursor: ConnectionCursor
    state: Mapping[str, Any]

    def __post_init__(self) -> None:
        issues = validate_connection_snapshot(self)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "session", _coerce_session(self.session))
        object.__setattr__(self, "cursor", ConnectionCursor.from_dict(self.cursor))
        object.__setattr__(self, "state", freeze_json_value(self.state))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session": self.session.as_dict(),
            "cursor": self.cursor.as_dict(),
            "state": thaw_json_value(self.state),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ConnectionSnapshot":
        if isinstance(value, cls):
            return value
        issues = validate_connection_snapshot(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("connection snapshot must be an object")
        return cls(
            schema_version=value["schema_version"],
            session=_coerce_session(value["session"]),
            cursor=ConnectionCursor.from_dict(value["cursor"]),
            state=value["state"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ConnectionSnapshot":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        return cls.from_dict(json.loads(decoded))


def validate_connection_snapshot(value: Any) -> tuple[str, ...]:
    if isinstance(value, ConnectionSnapshot):
        fields: Mapping[str, Any] = {
            "schema_version": value.schema_version,
            "session": value.session,
            "cursor": value.cursor,
            "state": value.state,
        }
    else:
        fields, issues = _exact_fields(value, _SNAPSHOT_FIELDS, "connection snapshot")
        if fields is None:
            return issues
    issues = list(_validate_schema_version(fields["schema_version"]))
    issues.extend(_prefixed(validate_session_identity(fields["session"]), "$.session"))
    issues.extend(_prefixed(validate_connection_cursor(fields["cursor"]), "$.cursor"))
    if not isinstance(fields["state"], Mapping):
        issues.append("$.state: must be an object")
    else:
        issues.extend(validate_json_value(fields["state"], "$.state"))
    return tuple(issues)


@dataclass(frozen=True)
class ConnectionEvent:
    """One ordered top-level projection delta."""

    schema_version: int
    session: SessionIdentity
    cursor: ConnectionCursor
    event_type: str
    changes: Mapping[str, Any]
    removed_keys: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        issues = validate_connection_event(self)
        if issues:
            raise ValueError("; ".join(issues))
        object.__setattr__(self, "schema_version", int(self.schema_version))
        object.__setattr__(self, "session", _coerce_session(self.session))
        object.__setattr__(self, "cursor", ConnectionCursor.from_dict(self.cursor))
        object.__setattr__(self, "changes", freeze_json_value(self.changes))
        object.__setattr__(self, "removed_keys", tuple(self.removed_keys))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session": self.session.as_dict(),
            "cursor": self.cursor.as_dict(),
            "event_type": self.event_type,
            "changes": thaw_json_value(self.changes),
            "removed_keys": list(self.removed_keys),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ConnectionEvent":
        if isinstance(value, cls):
            return value
        issues = validate_connection_event(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("connection event must be an object")
        return cls(
            schema_version=value["schema_version"],
            session=_coerce_session(value["session"]),
            cursor=ConnectionCursor.from_dict(value["cursor"]),
            event_type=value["event_type"],
            changes=value["changes"],
            removed_keys=tuple(value["removed_keys"]),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ConnectionEvent":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        return cls.from_dict(json.loads(decoded))


def validate_connection_event(value: Any) -> tuple[str, ...]:
    if isinstance(value, ConnectionEvent):
        fields: Mapping[str, Any] = {
            "schema_version": value.schema_version,
            "session": value.session,
            "cursor": value.cursor,
            "event_type": value.event_type,
            "changes": value.changes,
            "removed_keys": value.removed_keys,
        }
    else:
        fields, issues = _exact_fields(value, _EVENT_FIELDS, "connection event")
        if fields is None:
            return issues
    issues = list(_validate_schema_version(fields["schema_version"]))
    issues.extend(_prefixed(validate_session_identity(fields["session"]), "$.session"))
    issues.extend(_prefixed(validate_connection_cursor(fields["cursor"]), "$.cursor"))
    event_type = fields["event_type"]
    if not isinstance(event_type, str) or not event_type.strip():
        issues.append("$.event_type: must be a nonempty string")
    changes = fields["changes"]
    if not isinstance(changes, Mapping):
        issues.append("$.changes: must be an object")
        change_keys: set[str] = set()
    else:
        issues.extend(validate_json_value(changes, "$.changes"))
        change_keys = {key for key in changes if isinstance(key, str)}
    removed = fields["removed_keys"]
    removed_keys: list[str] = []
    if not isinstance(removed, Sequence) or isinstance(removed, (str, bytes, bytearray)):
        issues.append("$.removed_keys: must be an array")
    else:
        for index, key in enumerate(removed):
            if not isinstance(key, str) or not key:
                issues.append(f"$.removed_keys[{index}]: must be a nonempty string")
            elif key in removed_keys:
                issues.append(f"$.removed_keys[{index}]: duplicate key {key!r}")
            else:
                removed_keys.append(key)
        for key in sorted(change_keys.intersection(removed_keys)):
            issues.append(f"$.removed_keys: key {key!r} cannot also be changed")
    return tuple(issues)


__all__ = [
    "CONNECTION_SCHEMA_VERSION",
    "ConnectionCursor",
    "ConnectionEvent",
    "ConnectionSnapshot",
    "validate_connection_cursor",
    "validate_connection_event",
    "validate_connection_snapshot",
]
