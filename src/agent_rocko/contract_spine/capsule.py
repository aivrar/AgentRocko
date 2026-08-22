"""Versioned value object and validator for capsule identities."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .identity import validate_instance_identity


CAPSULE_IDENTITY_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class CapsuleIdentity:
    """A deterministic capsule identity for one service build instance."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str

    def __post_init__(self) -> None:
        issues = validate_capsule_identity(self)
        _raise_for_issues(issues)
        if self.schema_version == CAPSULE_IDENTITY_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", CAPSULE_IDENTITY_SCHEMA_VERSION)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "CapsuleIdentity":
        if isinstance(data, CapsuleIdentity):
            return data
        if not isinstance(data, Mapping):
            raise TypeError("data must be a mapping")

        issues = validate_capsule_identity(data)
        if issues:
            raise ValueError("; ".join(issues))

        payload = dict(data)
        return cls(
            schema_version=payload["schema_version"],
            service_id=payload["service_id"],
            build_id=payload["build_id"],
            instance_id=payload["instance_id"],
        )


def validate_capsule_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a capsule identity."""

    fields, issues = _identity_fields(
        value,
        ("schema_version", "service_id", "build_id", "instance_id"),
    )
    if fields is None:
        return issues

    return (
        issues
        + _validate_schema_version(fields["schema_version"])
        + validate_instance_identity(
            {
                "service_id": fields["service_id"],
                "build_id": fields["build_id"],
                "instance_id": fields["instance_id"],
            }
        )
    )


def _identity_fields(
    value: Any, expected_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, CapsuleIdentity):
        fields: dict[str, Any] = {
            "schema_version": value.schema_version,
            "service_id": value.service_id,
            "build_id": value.build_id,
            "instance_id": value.instance_id,
        }
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be a capsule identity object",)

    if any(not isinstance(field, str) for field in fields):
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
    return {field: fields[field] for field in expected_fields}, ()


def _validate_schema_version(value: Any) -> tuple[str, ...]:
    """Validate schema_version is integer 1, explicitly rejecting booleans.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ("$.schema_version: must be an integer",)

    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ("$.schema_version: must be an integer",)
        value = int(value)

    if value != CAPSULE_IDENTITY_SCHEMA_VERSION:
        return (
            f"$.schema_version: expected {CAPSULE_IDENTITY_SCHEMA_VERSION}, got {value!r}",
        )
    return ()


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


__all__ = [
    "CAPSULE_IDENTITY_SCHEMA_VERSION",
    "CapsuleIdentity",
    "validate_capsule_identity",
]
