"""Versioned value object and validator for job identities."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .operation import OPERATION_IDENTITY_SCHEMA_VERSION, validate_operation_identity


JOB_IDENTITY_SCHEMA_VERSION = OPERATION_IDENTITY_SCHEMA_VERSION
_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "session_id",
    "operation_id",
    "job_id",
)


@dataclass(frozen=True)
class JobIdentity:
    """A deterministic job identity scoped to one operation."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    session_id: str
    operation_id: str
    job_id: str

    def __post_init__(self) -> None:
        issues = validate_job_identity(self)
        if issues:
            raise ValueError("; ".join(issues))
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
    def from_json(cls, data: bytes | str) -> JobIdentity:
        """Reconstruct a job identity from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_job_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: job identity must be a JSON object")
        return cls(**payload)


def validate_job_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a job identity."""

    if isinstance(value, JobIdentity):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = dict(value)
    else:
        return ("$: must be a job identity object",)

    if any(not isinstance(name, str) for name in fields):
        return ("$: identity field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in _FIELDS
    ) + tuple(f"$.{field}: is required" for field in _FIELDS if field not in fields)
    if issues:
        return issues

    operation = {field: fields[field] for field in _FIELDS[:-1]}
    return validate_operation_identity(operation) + _validate_job_id(fields["job_id"])


def _validate_job_id(value: Any) -> tuple[str, ...]:
    if not isinstance(value, str) or not value:
        return ("$.job_id: must be a nonempty string",)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return ("$.job_id: must be valid UTF-8 text",)
    return ()


__all__ = [
    "JOB_IDENTITY_SCHEMA_VERSION",
    "JobIdentity",
    "validate_job_identity",
]
