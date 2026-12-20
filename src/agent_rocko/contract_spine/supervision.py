"""Versioned deterministic supervision contracts.

This module defines immutable values for process targeting and lifecycle/readiness
telemetry that avoid fuzzy matching and perform deterministic validation plus
serialization/reconstruction.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .capsule import CapsuleIdentity, validate_capsule_identity
from .error import ErrorIdentity, validate_error_identity
from .event import EventIdentity, validate_event_identity
from .lease import LeaseIdentity, validate_lease_identity
from .receipt import ReceiptIdentity, validate_receipt_identity


PROCESS_TARGET_SCHEMA_VERSION = 1
LIFECYCLE_COMMAND_SCHEMA_VERSION = 1
READINESS_OBSERVATION_SCHEMA_VERSION = 1


_MISSING = object()


_PROCESS_TARGET_FIELDS = ("schema_version", "capsule", "pid")
_LIFECYCLE_COMMAND_FIELDS = (
    "schema_version",
    "command_id",
    "operation",
    "target",
    "lease",
)
_READINESS_OBSERVATION_FIELDS = (
    "schema_version",
    "target",
    "state",
    "lease",
    "error",
    "event",
    "receipt",
)

_PROCESS_TARGET_REQUIRED_FIELDS = _PROCESS_TARGET_FIELDS
_LIFECYCLE_COMMAND_REQUIRED_FIELDS = (
    "schema_version",
    "command_id",
    "operation",
    "target",
)
_READINESS_OBSERVATION_REQUIRED_FIELDS = (
    "schema_version",
    "target",
    "state",
)

LIFECYCLE_OPERATIONS = ("drain", "restart", "start", "stop")
READINESS_STATES = ("degraded", "not_ready", "ready", "stopped", "starting", "unknown")


def _schema_version_errors(value: Any, expected: int) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ("$.schema_version: must be an integer",)

    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ("$.schema_version: must be an integer",)
        normalized = int(value)
    else:
        normalized = value

    if normalized != expected:
        return (f"$.schema_version: expected {expected}, got {value!r}",)
    return ()


def _fields_from_value(
    value: Any, expected: tuple[str, ...], required: tuple[str, ...], message: str
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, Mapping):
        source = value
    elif hasattr(value, "as_dict") and callable(value.as_dict):
        source = value.as_dict()
    else:
        return None, (message,)

    if any(not isinstance(name, str) for name in source):
        return None, ("$: object field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(source)
        if field not in expected
    ) + tuple(
        f"$.{field}: is required"
        for field in required
        if field not in source
    )
    if issues:
        return None, issues

    return (
        {field: source.get(field, _MISSING) for field in expected},
        (),
    )


def _prefix_issues(prefix: str, issues: tuple[str, ...]) -> tuple[str, ...]:
    if not issues:
        return ()

    normalized = prefix[:-1] if prefix.endswith(".") else prefix
    return tuple(
        f"{prefix}{issue[2:]}"
        if issue.startswith("$.")
        else f"{normalized}{issue[1:]}"
        if issue.startswith("$:")
        else f"{prefix}{issue}"
        for issue in issues
    )


def _validate_choice(
    value: Any, field: str, choices: tuple[str, ...]
) -> tuple[str, ...]:
    if not isinstance(value, str) or value not in choices:
        return (f"$.{field}: must be one of {', '.join(choices)}",)
    return ()


def _validate_nonempty_string(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return (f"$.{field}: must be a nonempty string",)


def _validate_pid(value: Any) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ("$.pid: must be an integer",)
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ("$.pid: must be an integer",)
        normalized = int(value)
    else:
        normalized = value
    if normalized < 1:
        return ("$.pid: must be greater than 0",)
    return ()


def _validate_capsule(value: Any) -> tuple[str, ...]:
    return _prefix_issues("$.capsule.", validate_capsule_identity(value))


def _validate_lease(value: Any) -> tuple[str, ...]:
    return _prefix_issues("$.lease.", validate_lease_identity(value))


def _validate_error(value: Any) -> tuple[str, ...]:
    return _prefix_issues("$.error.", validate_error_identity(value))


def _validate_event(value: Any) -> tuple[str, ...]:
    return _prefix_issues("$.event.", validate_event_identity(value))


def _validate_receipt(value: Any) -> tuple[str, ...]:
    return _prefix_issues("$.receipt.", validate_receipt_identity(value))


@dataclass(frozen=True)
class ProcessTarget:
    """Deterministic process target anchored on exact capsule identity."""

    schema_version: int
    capsule: CapsuleIdentity
    pid: int

    def __post_init__(self) -> None:
        issues = validate_process_target(self)
        if issues:
            raise ValueError("; ".join(issues))

        if self.schema_version == PROCESS_TARGET_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))
        if isinstance(self.pid, float):
            object.__setattr__(self, "pid", int(self.pid))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capsule": self.capsule.as_dict(),
            "pid": self.pid,
        }

    def to_json(self) -> bytes:
        """Return canonical compact UTF-8 JSON bytes."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ProcessTarget":
        issues = validate_process_target(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, ProcessTarget):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: process target must be an object")

        payload = dict(value)
        return cls(
            schema_version=payload["schema_version"],
            capsule=(
                payload["capsule"]
                if isinstance(payload["capsule"], CapsuleIdentity)
                else CapsuleIdentity.from_dict(payload["capsule"])
            ),
            pid=payload["pid"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ProcessTarget":
        payload = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        issues = validate_process_target(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: process target must be a JSON object")
        return cls.from_dict(payload)


def validate_process_target(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a process target."""

    fields, issues = _fields_from_value(
        value,
        _PROCESS_TARGET_FIELDS,
        _PROCESS_TARGET_REQUIRED_FIELDS,
        "$: must be a process target object",
    )
    if fields is None:
        return issues

    return (
        _schema_version_errors(fields["schema_version"], PROCESS_TARGET_SCHEMA_VERSION)
        + _validate_capsule(fields["capsule"])
        + _validate_pid(fields["pid"])
    )


@dataclass(frozen=True)
class LifecycleCommand:
    """Deterministic command intent against one exact process target."""

    schema_version: int
    command_id: str
    operation: str
    target: ProcessTarget
    lease: LeaseIdentity | None = None

    def __post_init__(self) -> None:
        issues = validate_lifecycle_command(self)
        if issues:
            raise ValueError("; ".join(issues))

        if self.schema_version == LIFECYCLE_COMMAND_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "operation": self.operation,
            "target": self.target.as_dict(),
        }
        if self.lease is not None:
            payload["lease"] = self.lease.as_dict()
        return payload

    def to_json(self) -> bytes:
        """Return canonical compact UTF-8 JSON bytes."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "LifecycleCommand":
        issues = validate_lifecycle_command(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, LifecycleCommand):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: lifecycle command must be an object")

        payload = dict(value)
        return cls(
            schema_version=payload["schema_version"],
            command_id=payload["command_id"],
            operation=payload["operation"],
            target=ProcessTarget.from_dict(payload["target"]),
            lease=(
                None
                if "lease" not in payload
                else None
                if payload["lease"] is None
                else (
                    payload["lease"]
                    if isinstance(payload["lease"], LeaseIdentity)
                    else LeaseIdentity(**payload["lease"])
                )
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "LifecycleCommand":
        payload = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        issues = validate_lifecycle_command(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: lifecycle command must be a JSON object")
        return cls.from_dict(payload)


def validate_lifecycle_command(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a lifecycle command."""

    fields, issues = _fields_from_value(
        value,
        _LIFECYCLE_COMMAND_FIELDS,
        _LIFECYCLE_COMMAND_REQUIRED_FIELDS,
        "$: must be a lifecycle command object",
    )
    if fields is None:
        return issues

    return (
        _schema_version_errors(fields["schema_version"], LIFECYCLE_COMMAND_SCHEMA_VERSION)
        + _validate_nonempty_string(fields["command_id"], "command_id")
        + _validate_choice(fields["operation"], "operation", LIFECYCLE_OPERATIONS)
        + _prefix_issues("$.target.", validate_process_target(fields["target"]))
        + (_validate_lease(fields["lease"]) if fields["lease"] is not _MISSING else ())
    )


@dataclass(frozen=True)
class ReadinessObservation:
    """Deterministic readiness evidence for one exact process target."""

    schema_version: int
    target: ProcessTarget
    state: str
    lease: LeaseIdentity | None = None
    error: ErrorIdentity | None = None
    event: EventIdentity | None = None
    receipt: ReceiptIdentity | None = None

    def __post_init__(self) -> None:
        issues = validate_readiness_observation(self)
        if issues:
            raise ValueError("; ".join(issues))

        if self.schema_version == READINESS_OBSERVATION_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "target": self.target.as_dict(),
            "state": self.state,
        }
        if self.lease is not None:
            payload["lease"] = self.lease.as_dict()
        if self.error is not None:
            payload["error"] = self.error.to_dict()
        if self.event is not None:
            payload["event"] = self.event.as_dict()
        if self.receipt is not None:
            payload["receipt"] = self.receipt.as_dict()
        return payload

    def to_json(self) -> bytes:
        """Return canonical compact UTF-8 JSON bytes."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ReadinessObservation":
        issues = validate_readiness_observation(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, ReadinessObservation):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: readiness observation must be an object")

        payload = dict(value)
        return cls(
            schema_version=payload["schema_version"],
            target=ProcessTarget.from_dict(payload["target"]),
            state=payload["state"],
            lease=(
                None
                if "lease" not in payload
                else None
                if payload["lease"] is None
                else (
                    payload["lease"]
                    if isinstance(payload["lease"], LeaseIdentity)
                    else LeaseIdentity(**payload["lease"])
                )
            ),
            error=(
                None
                if "error" not in payload
                else None
                if payload["error"] is None
                else ErrorIdentity.from_dict(payload["error"])
            ),
            event=(
                None
                if "event" not in payload
                else None
                if payload["event"] is None
                else (
                    payload["event"]
                    if isinstance(payload["event"], EventIdentity)
                    else EventIdentity(**payload["event"])
                )
            ),
            receipt=(
                None
                if "receipt" not in payload
                else None
                if payload["receipt"] is None
                else (
                    payload["receipt"]
                    if isinstance(payload["receipt"], ReceiptIdentity)
                    else ReceiptIdentity(**payload["receipt"])
                )
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ReadinessObservation":
        payload = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        issues = validate_readiness_observation(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: readiness observation must be a JSON object")
        return cls.from_dict(payload)


def validate_readiness_observation(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a readiness observation."""

    fields, issues = _fields_from_value(
        value,
        _READINESS_OBSERVATION_FIELDS,
        _READINESS_OBSERVATION_REQUIRED_FIELDS,
        "$: must be a readiness observation object",
    )
    if fields is None:
        return issues

    return (
        _schema_version_errors(fields["schema_version"], READINESS_OBSERVATION_SCHEMA_VERSION)
        + _validate_choice(fields["state"], "state", READINESS_STATES)
        + _prefix_issues("$.target.", validate_process_target(fields["target"]))
        + (_validate_lease(fields["lease"]) if fields["lease"] is not _MISSING else ())
        + (_validate_error(fields["error"]) if fields["error"] is not _MISSING else ())
        + (_validate_event(fields["event"]) if fields["event"] is not _MISSING else ())
        + (_validate_receipt(fields["receipt"]) if fields["receipt"] is not _MISSING else ())
    )


__all__ = [
    "LIFECYCLE_COMMAND_SCHEMA_VERSION",
    "LIFECYCLE_OPERATIONS",
    "LifecycleCommand",
    "PROCESS_TARGET_SCHEMA_VERSION",
    "ProcessTarget",
    "READINESS_OBSERVATION_SCHEMA_VERSION",
    "READINESS_STATES",
    "ReadinessObservation",
    "validate_lifecycle_command",
    "validate_process_target",
    "validate_readiness_observation",
]
