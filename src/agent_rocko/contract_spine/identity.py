"""Minimal, value-only identity contract for Agent Rocko services."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


AGENT_ROCKO_SERVICE_ID = "agent_rocko"
DONOR_SERVICE_IDS = ("tq", "omni", "tts", "video_maker")
ALLOWED_SERVICE_IDS = (AGENT_ROCKO_SERVICE_ID, *DONOR_SERVICE_IDS)


@dataclass(frozen=True)
class ServiceIdentity:
    """The stable identity of one supported service."""

    service_id: str

    def __post_init__(self) -> None:
        _raise_for_issues(validate_service_identity(self))


@dataclass(frozen=True)
class BuildIdentity:
    """A caller-supplied build identity for one supported service."""

    service_id: str
    build_id: str

    def __post_init__(self) -> None:
        _raise_for_issues(validate_build_identity(self))


@dataclass(frozen=True)
class InstanceIdentity:
    """A caller-supplied instance identity for one build."""

    service_id: str
    build_id: str
    instance_id: str

    def __post_init__(self) -> None:
        _raise_for_issues(validate_instance_identity(self))


def validate_service_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a service identity."""

    fields, issues = _identity_fields(value, ("service_id",))
    if fields is None:
        return issues
    return issues + _validate_service_id(fields["service_id"])


def validate_build_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for a build identity."""

    fields, issues = _identity_fields(value, ("service_id", "build_id"))
    if fields is None:
        return issues
    return (
        issues
        + _validate_service_id(fields["service_id"])
        + _validate_opaque_id(fields["build_id"], "build_id")
    )


def validate_instance_identity(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for an instance identity."""

    fields, issues = _identity_fields(
        value, ("service_id", "build_id", "instance_id")
    )
    if fields is None:
        return issues

    issues += _validate_service_id(fields["service_id"])
    issues += _validate_opaque_id(fields["build_id"], "build_id")
    issues += _validate_opaque_id(fields["instance_id"], "instance_id")
    return issues


def _identity_fields(
    value: Any, expected_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, ServiceIdentity):
        fields: dict[str, Any] = {"service_id": value.service_id}
    elif isinstance(value, BuildIdentity):
        fields = {"service_id": value.service_id, "build_id": value.build_id}
    elif isinstance(value, InstanceIdentity):
        fields = {
            "service_id": value.service_id,
            "build_id": value.build_id,
            "instance_id": value.instance_id,
        }
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, ("$: must be an identity object",)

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


def _validate_service_id(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and value in ALLOWED_SERVICE_IDS:
        return ()
    allowed = ", ".join(ALLOWED_SERVICE_IDS)
    return (f"$.service_id: must be one of {allowed}",)


def _validate_opaque_id(value: Any, field: str) -> tuple[str, ...]:
    if _is_nonempty_string(value):
        return ()
    return (f"$.{field}: must be a nonempty string",)


def _is_nonempty_string(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    )


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


__all__ = [
    "AGENT_ROCKO_SERVICE_ID",
    "ALLOWED_SERVICE_IDS",
    "DONOR_SERVICE_IDS",
    "BuildIdentity",
    "InstanceIdentity",
    "ServiceIdentity",
    "validate_build_identity",
    "validate_instance_identity",
    "validate_service_identity",
]
