"""Versioned value object and validator for artifact identities."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .job import JOB_IDENTITY_SCHEMA_VERSION, validate_job_identity


ARTIFACT_IDENTITY_SCHEMA_VERSION = JOB_IDENTITY_SCHEMA_VERSION
_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "session_id",
    "operation_id",
    "job_id",
    "artifact_id",
)


@dataclass(frozen=True)
class ArtifactIdentity:
    """A deterministic artifact identity scoped to one job."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    session_id: str
    operation_id: str
    job_id: str
    artifact_id: str

    def __post_init__(self) -> None:
        issues = validate_artifact_identity(self)
        if issues:
            raise ValueError("; ".join(issues))
        if self.schema_version == ARTIFACT_IDENTITY_SCHEMA_VERSION:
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
    def from_json(cls, data: bytes | str) -> ArtifactIdentity:
        """Reconstruct an artifact identity from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_artifact_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: artifact identity must be a JSON object")
        return cls(**payload)


def validate_artifact_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for an artifact identity."""

    if isinstance(value, ArtifactIdentity):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = dict(value)
    else:
        return ("$: must be an artifact identity object",)

    if any(not isinstance(name, str) for name in fields):
        return ("$: identity field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in _FIELDS
    ) + tuple(f"$.{field}: is required" for field in _FIELDS if field not in fields)
    if issues:
        return issues

    return validate_job_identity(
        {
            "schema_version": fields["schema_version"],
            "service_id": fields["service_id"],
            "build_id": fields["build_id"],
            "instance_id": fields["instance_id"],
            "session_id": fields["session_id"],
            "operation_id": fields["operation_id"],
            "job_id": fields["job_id"],
        }
    ) + _validate_artifact_id(fields["artifact_id"])


def _validate_artifact_id(value: Any) -> tuple[str, ...]:
    if (
        isinstance(value, str)
        and bool(value)
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    ):
        return ()
    return ("$.artifact_id: must be a nonempty string",)


__all__ = [
    "ARTIFACT_IDENTITY_SCHEMA_VERSION",
    "ArtifactIdentity",
    "validate_artifact_identity",
]
