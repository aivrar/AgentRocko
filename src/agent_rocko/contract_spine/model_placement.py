"""Versioned value object and validator for model placement identities."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .endpoint import ENDPOINT_IDENTITY_SCHEMA_VERSION, validate_endpoint_identity


MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION = ENDPOINT_IDENTITY_SCHEMA_VERSION


_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "session_id",
    "operation_id",
    "job_id",
    "artifact_id",
    "endpoint_id",
    "model_placement_id",
)


@dataclass(frozen=True)
class ModelPlacementIdentity:
    """A deterministic model placement identity scoped to one endpoint."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    session_id: str
    operation_id: str
    job_id: str
    artifact_id: str
    endpoint_id: str
    model_placement_id: str

    def __post_init__(self) -> None:
        issues = validate_model_placement_identity(self)
        if issues:
            raise ValueError("; ".join(issues))
        if self.schema_version == MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION:
            object.__setattr__(
                self, "schema_version", int(self.schema_version)
            )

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
    def from_json(cls, data: bytes | str) -> ModelPlacementIdentity:
        """Reconstruct a model placement identity from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_model_placement_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: model placement identity must be a JSON object")
        return cls(**payload)


def validate_model_placement_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a model placement identity."""

    fields, issues = _identity_fields(
        value, _FIELDS
    )
    if fields is None:
        return issues

    return (
        issues
        + validate_endpoint_identity(
            {
                "schema_version": fields["schema_version"],
                "service_id": fields["service_id"],
                "build_id": fields["build_id"],
                "instance_id": fields["instance_id"],
                "session_id": fields["session_id"],
                "operation_id": fields["operation_id"],
                "job_id": fields["job_id"],
                "artifact_id": fields["artifact_id"],
                "endpoint_id": fields["endpoint_id"],
            }
        )
        + _validate_model_placement_id(fields["model_placement_id"])
    )


def _identity_fields(
    value: Any, expected_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, ModelPlacementIdentity):
        fields: dict[str, Any] = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be a model placement identity object",)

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


def _validate_model_placement_id(value: Any) -> tuple[str, ...]:
    if (
        isinstance(value, str)
        and bool(value)
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    ):
        return ()
    return ("$.model_placement_id: must be a nonempty string",)


__all__ = [
    "MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION",
    "ModelPlacementIdentity",
    "validate_model_placement_identity",
]
