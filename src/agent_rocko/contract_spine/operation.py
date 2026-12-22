"""Versioned value object and validator for operation identities."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .session import SESSION_IDENTITY_SCHEMA_VERSION, validate_session_identity


OPERATION_IDENTITY_SCHEMA_VERSION = SESSION_IDENTITY_SCHEMA_VERSION
_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "session_id",
    "operation_id",
)


@dataclass(frozen=True)
class OperationIdentity:
    """A deterministic operation identity scoped to one session."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    session_id: str
    operation_id: str

    def __post_init__(self) -> None:
        issues = validate_operation_identity(self)
        _raise_for_issues(issues)
        if self.schema_version == OPERATION_IDENTITY_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
            "operation_id": self.operation_id,
        }

    def to_json(self) -> bytes:
        """Return canonical, compact UTF-8 JSON bytes."""

        payload = {
            "schema_version": int(self.schema_version),
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
            "operation_id": self.operation_id,
        }
        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> OperationIdentity:
        """Reconstruct an operation identity from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_operation_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: operation identity must be a JSON object")
        return cls(**payload)


def validate_operation_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for an operation identity."""

    fields, issues = _identity_fields(value, _FIELDS)
    if fields is None:
        return issues

    return (
        issues
        + validate_session_identity(
            {
                "schema_version": fields["schema_version"],
                "service_id": fields["service_id"],
                "build_id": fields["build_id"],
                "instance_id": fields["instance_id"],
                "session_id": fields["session_id"],
            }
        )
        + _validate_opaque_id(fields["operation_id"], "operation_id")
    )


def _identity_fields(
    value: Any, expected_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, OperationIdentity):
        fields: dict[str, Any] = {
            "schema_version": value.schema_version,
            "service_id": value.service_id,
            "build_id": value.build_id,
            "instance_id": value.instance_id,
            "session_id": value.session_id,
            "operation_id": value.operation_id,
        }
    elif isinstance(value, Mapping):
        fields = dict(value)
    else:
        return None, ("$: must be an operation identity object",)

    if any(not isinstance(name, str) for name in fields):
        return None, ("$: identity field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in expected_fields
    ) + tuple(
        f"$.{field}: is required" for field in expected_fields if field not in fields
    )
    if issues:
        return None, issues
    return fields, ()


def _validate_opaque_id(value: Any, field: str) -> tuple[str, ...]:
    if (
        isinstance(value, str)
        and bool(value)
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    ):
        return ()
    return (f"$.{field}: must be a nonempty string",)


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


__all__ = [
    "OPERATION_IDENTITY_SCHEMA_VERSION",
    "OperationIdentity",
    "validate_operation_identity",
]
