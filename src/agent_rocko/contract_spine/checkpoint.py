"""Versioned value object and validator for checkpoint identities."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .operation import OPERATION_IDENTITY_SCHEMA_VERSION, validate_operation_identity


CHECKPOINT_IDENTITY_SCHEMA_VERSION = OPERATION_IDENTITY_SCHEMA_VERSION
_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "session_id",
    "operation_id",
    "workspace_id",
    "checkpoint_id",
)


@dataclass(frozen=True)
class CheckpointIdentity:
    """A deterministic checkpoint identity scoped to one operation."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    session_id: str
    operation_id: str
    workspace_id: str
    checkpoint_id: str

    def __post_init__(self) -> None:
        issues = validate_checkpoint_identity(self)
        if issues:
            raise ValueError("; ".join(issues))
        if self.schema_version == CHECKPOINT_IDENTITY_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))

    def as_dict(self) -> dict[str, Any]:
        return {field: getattr(self, field) for field in _FIELDS}

    def to_json(self) -> bytes:
        """Return canonical, compact UTF-8 JSON bytes."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "CheckpointIdentity":
        """Reconstruct a checkpoint identity from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_checkpoint_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: checkpoint identity must be a JSON object")
        return cls(**payload)


def validate_checkpoint_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a checkpoint identity."""

    fields, issues = _identity_fields(value, _FIELDS)
    if fields is None:
        return issues

    return (
        issues
        + validate_operation_identity(
            {
                "schema_version": fields["schema_version"],
                "service_id": fields["service_id"],
                "build_id": fields["build_id"],
                "instance_id": fields["instance_id"],
                "session_id": fields["session_id"],
                "operation_id": fields["operation_id"],
            }
        )
        + _validate_workspace_id(fields["workspace_id"])
        + _validate_checkpoint_id(fields["checkpoint_id"])
    )


def _identity_fields(
    value: Any, expected_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, CheckpointIdentity):
        fields: dict[str, Any] = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be a checkpoint identity object",)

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
    return {field: fields[field] for field in expected_fields}, ()


def _validate_workspace_id(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return ("$.workspace_id: must be a nonempty string",)


def _validate_checkpoint_id(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return ("$.checkpoint_id: must be a nonempty string",)


__all__ = [
    "CHECKPOINT_IDENTITY_SCHEMA_VERSION",
    "CheckpointIdentity",
    "validate_checkpoint_identity",
]
