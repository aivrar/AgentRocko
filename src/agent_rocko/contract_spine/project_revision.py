"""Versioned value object and validator for project revision identities."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .operation import OPERATION_IDENTITY_SCHEMA_VERSION, validate_operation_identity


PROJECT_REVISION_IDENTITY_SCHEMA_VERSION = OPERATION_IDENTITY_SCHEMA_VERSION
_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "session_id",
    "operation_id",
    "project_id",
    "revision_id",
)
_IDENTIFIER_WITHOUT_NEWLINE_PATTERN = re.compile(r"\A(?:\S(?:[^\r\n\u2028\u2029]*\S)?)\Z")


@dataclass(frozen=True)
class ProjectRevisionIdentity:
    """A deterministic project revision identity scoped to one operation."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    session_id: str
    operation_id: str
    project_id: str
    revision_id: str

    def __post_init__(self) -> None:
        issues = validate_project_revision_identity(self)
        if issues:
            raise ValueError("; ".join(issues))
        if self.schema_version == PROJECT_REVISION_IDENTITY_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "session_id": self.session_id,
            "operation_id": self.operation_id,
            "project_id": self.project_id,
            "revision_id": self.revision_id,
        }

    def to_json(self) -> bytes:
        """Return canonical, compact UTF-8 JSON bytes."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> ProjectRevisionIdentity:
        """Reconstruct a project revision identity from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_project_revision_identity(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: project revision identity must be a JSON object")
        return cls(**payload)


def validate_project_revision_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a project revision identity."""

    if isinstance(value, ProjectRevisionIdentity):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = dict(value)
    else:
        return ("$: must be a project revision identity object",)

    if any(not isinstance(name, str) for name in fields):
        return ("$: identity field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in _FIELDS
    ) + tuple(
        f"$.{field}: is required" for field in _FIELDS if field not in fields
    )
    if issues:
        return issues

    return (
        validate_operation_identity(
            {
                "schema_version": fields["schema_version"],
                "service_id": fields["service_id"],
                "build_id": fields["build_id"],
                "instance_id": fields["instance_id"],
                "session_id": fields["session_id"],
                "operation_id": fields["operation_id"],
            }
        )
        + _validate_id_no_outer_whitespace(fields["build_id"], "build_id")
        + _validate_id_no_outer_whitespace(fields["instance_id"], "instance_id")
        + _validate_id_no_outer_whitespace(fields["session_id"], "session_id")
        + _validate_id_no_outer_whitespace(fields["operation_id"], "operation_id")
        + _validate_id_no_outer_whitespace(fields["project_id"], "project_id")
        + _validate_id_no_outer_whitespace(fields["revision_id"], "revision_id")
    )


def _validate_id_no_outer_whitespace(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, str) and value:
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            return (f"$.{field}: must be a valid UTF-8 string",)
        if value == value.strip():
            if _IDENTIFIER_WITHOUT_NEWLINE_PATTERN.fullmatch(value):
                return ()
            return (f"$.{field}: must not contain newline characters",)
        return (f"$.{field}: must not have surrounding whitespace",)
    return (f"$.{field}: must be a nonempty string",)


__all__ = [
    "PROJECT_REVISION_IDENTITY_SCHEMA_VERSION",
    "ProjectRevisionIdentity",
    "validate_project_revision_identity",
]
