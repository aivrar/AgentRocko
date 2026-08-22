"""Versioned value object and validator for session identities."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .capsule import (
    CAPSULE_IDENTITY_SCHEMA_VERSION,
    validate_capsule_identity,
)


SESSION_IDENTITY_SCHEMA_VERSION = CAPSULE_IDENTITY_SCHEMA_VERSION


@dataclass(frozen=True)
class SessionIdentity:
    """A deterministic session identity for one service build instance.

    Provides canonical JSON serialization with:
    - Fixed field order: schema_version, service_id, build_id, instance_id, session_id
    - Deterministic JSON formatting (no whitespace variations)
    - Explicit UTF-8 encoding (ensure_ascii=False)
    - Normalized schema_version to int 1
    """

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    session_id: str

    def __post_init__(self) -> None:
        issues = validate_session_identity(self)
        _raise_for_issues(issues)
        if self.schema_version == SESSION_IDENTITY_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", SESSION_IDENTITY_SCHEMA_VERSION)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
        }

    def to_json(self) -> bytes:
        """Return canonical JSON bytes with fixed field order and UTF-8 encoding.

        The serialized form uses:
        - ensure_ascii=False for explicit UTF-8 behavior
        - separators=(',', ':') for compact deterministic output
        - Field order preserved as defined in the schema
        - schema_version normalized to integer 1

        Returns:
            UTF-8 encoded JSON bytes representing this SessionIdentity.
        """
        payload = {
            "schema_version": int(self.schema_version),
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
        }
        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> SessionIdentity:
        """Reconstruct a SessionIdentity from canonical JSON bytes or string.

        Args:
            data: UTF-8 JSON bytes or string containing a valid SessionIdentity.

        Returns:
            A new SessionIdentity instance reconstructed from the JSON.

        Raises:
            ValueError: If the JSON is malformed or contains invalid/extra fields.
        """
        if isinstance(data, bytes):
            decoded = data.decode("utf-8")
        else:
            decoded = data
        payload = json.loads(decoded)
        issues = validate_session_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: session identity must be a JSON object")
        return cls(**payload)


def validate_session_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a session identity."""

    fields, issues = _identity_fields(
        value,
        ("schema_version", "service_id", "build_id", "instance_id", "session_id"),
    )
    if fields is None:
        return issues

    return (
        issues
        + validate_capsule_identity(
            {
                "schema_version": fields["schema_version"],
                "service_id": fields["service_id"],
                "build_id": fields["build_id"],
                "instance_id": fields["instance_id"],
            }
        )
        + _validate_opaque_id(fields["session_id"], "session_id")
    )


def _identity_fields(
    value: Any, expected_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, SessionIdentity):
        fields: dict[str, Any] = {
            "schema_version": value.schema_version,
            "service_id": value.service_id,
            "build_id": value.build_id,
            "instance_id": value.instance_id,
            "session_id": value.session_id,
        }
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be a session identity object",)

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


def _validate_opaque_id(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return (f"$.{field}: must be a nonempty string",)


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


__all__ = [
    "SESSION_IDENTITY_SCHEMA_VERSION",
    "SessionIdentity",
    "validate_session_identity",
]
