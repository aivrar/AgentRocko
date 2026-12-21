"""Dependency-ready resource lease contracts.

This module defines immutable value objects for issued resource leases that are
paired with admission records and transition metadata. It intentionally performs
strict structural validation without reaching into runtime state.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .resource_contracts import ReservationRecord, validate_reservation_record


RESOURCE_LEASE_SCHEMA_VERSION = 1
LEASE_LIFECYCLE_STATES = ("active", "terminal")
LEASE_TRANSITION_OBSERVATIONS = (
    "dependency_ready",
    "release_requested",
    "release_confirmed",
    "expiry_reached",
    "forced_revoke",
)
LEASE_TRANSITION_OUTCOMES = (
    "completed",
    "cancelled",
    "expired",
    "failed",
)
LEASE_CLEANUP_METHODS = (
    "manual",
    "automatic",
    "policy_reclaim",
    "watchdog_reconciler",
)


class LeaseCleanupReason(str):
    """Typed caller-supplied reason for cleanup attribution."""

    @classmethod
    def from_dict(cls, value: Any) -> "LeaseCleanupReason":
        issues = validate_lease_cleanup_reason(value, "$.reason")
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, LeaseCleanupReason):
            return value
        if not isinstance(value, str):
            raise TypeError("$.reason: must be a non-empty string")
        return cls(value)

    @classmethod
    def from_json(cls, data: bytes | str) -> "LeaseCleanupReason":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        return cls.from_dict(payload)

    def as_dict(self) -> str:
        return str(self)

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

_ISSUED_RESOURCE_LEASE_FIELDS = (
    "schema_version",
    "lease_id",
    "reservation_record",
    "lifecycle_status",
)
_LEASE_LIFECYCLE_STATUS_REQUIRED = (
    "state",
    "expiry",
    "transition_observation",
)
_LEASE_LIFECYCLE_STATUS_FIELDS = (
    "state",
    "expiry",
    "transition_observation",
    "transition_outcome",
    "cleanup_attribution",
)
_LEASE_TRANSITION_INPUT_FIELDS = (
    "observation",
    "input",
    "expiry",
)
_LEASE_TRANSITION_OUTCOME_FIELDS = (
    "outcome",
    "reason",
)
_LEASE_CLEANUP_ATTRIBUTION_FIELDS = (
    "attributed_to",
    "attribution_id",
    "reason",
    "method",
    "details",
)


@dataclass(frozen=True)
class LeaseTransitionInput:
    """Caller-supplied transition observation payload."""

    observation: str
    input: Mapping[str, str]
    expiry: int

    def __post_init__(self) -> None:
        issues = validate_lease_transition_input(self)
        _raise_for_issues(issues)
        object.__setattr__(self, "input", MappingProxyType(dict(self.input)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "observation": self.observation,
            "input": dict(self.input),
            "expiry": self.expiry,
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "LeaseTransitionInput":
        issues = validate_lease_transition_input(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, LeaseTransitionInput):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: lease transition input must be an object")
        return cls(
            observation=value["observation"],
            input=dict(value["input"]),
            expiry=value["expiry"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "LeaseTransitionInput":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_lease_transition_input(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: lease transition input must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class LeaseTransitionOutcome:
    """Typed transition outcome for a lease lifecycle transition."""

    outcome: str
    reason: str | None = None

    def __post_init__(self) -> None:
        issues = validate_lease_transition_outcome(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "outcome": self.outcome,
        }
        if self.reason is not None:
            payload["reason"] = self.reason
        return payload

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "LeaseTransitionOutcome":
        issues = validate_lease_transition_outcome(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, LeaseTransitionOutcome):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: lease transition outcome must be an object")
        return cls(
            outcome=value["outcome"],
            reason=value.get("reason"),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "LeaseTransitionOutcome":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_lease_transition_outcome(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: lease transition outcome must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class LeaseCleanupAttribution:
    """Structured reason and actor information for cleanup operations."""

    attributed_to: str
    attribution_id: str
    reason: LeaseCleanupReason
    method: str
    details: Mapping[str, str]

    def __post_init__(self) -> None:
        issues = validate_lease_cleanup_attribution(self)
        _raise_for_issues(issues)
        object.__setattr__(self, "reason", LeaseCleanupReason.from_dict(self.reason))
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "attributed_to": self.attributed_to,
            "attribution_id": self.attribution_id,
            "reason": self.reason,
            "method": self.method,
            "details": dict(self.details),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "LeaseCleanupAttribution":
        issues = validate_lease_cleanup_attribution(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, LeaseCleanupAttribution):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: lease cleanup attribution must be an object")
        return cls(
            attributed_to=value["attributed_to"],
            attribution_id=value["attribution_id"],
            reason=LeaseCleanupReason.from_dict(value["reason"]),
            method=value["method"],
            details=dict(value["details"]),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "LeaseCleanupAttribution":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_lease_cleanup_attribution(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: lease cleanup attribution must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class LeaseLifecycleStatus:
    """Active/terminal lifecycle status and associated transition metadata."""

    state: str
    expiry: int
    transition_observation: LeaseTransitionInput
    transition_outcome: LeaseTransitionOutcome | None = None
    cleanup_attribution: LeaseCleanupAttribution | None = None

    def __post_init__(self) -> None:
        issues = validate_lease_lifecycle_status(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "state": self.state,
            "expiry": self.expiry,
            "transition_observation": self.transition_observation.as_dict(),
        }
        if self.transition_outcome is not None:
            payload["transition_outcome"] = self.transition_outcome.as_dict()
        if self.cleanup_attribution is not None:
            payload["cleanup_attribution"] = self.cleanup_attribution.as_dict()
        return payload

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "LeaseLifecycleStatus":
        issues = validate_lease_lifecycle_status(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, LeaseLifecycleStatus):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: lease lifecycle status must be an object")

        return cls(
            state=value["state"],
            expiry=value["expiry"],
            transition_observation=LeaseTransitionInput.from_dict(
                value["transition_observation"]
            ),
            transition_outcome=(
                None
                if value.get("transition_outcome") is None
                else LeaseTransitionOutcome.from_dict(value["transition_outcome"])
            ),
            cleanup_attribution=(
                None
                if value.get("cleanup_attribution") is None
                else LeaseCleanupAttribution.from_dict(value["cleanup_attribution"])
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "LeaseLifecycleStatus":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_lease_lifecycle_status(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: lease lifecycle status must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class IssuedResourceLease:
    """Issued lease anchored to an admitted reservation record."""

    schema_version: int
    lease_id: str
    reservation_record: ReservationRecord
    lifecycle_status: LeaseLifecycleStatus

    def __post_init__(self) -> None:
        issues = validate_issued_resource_lease(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "lease_id": self.lease_id,
            "reservation_record": self.reservation_record.as_dict(),
            "lifecycle_status": self.lifecycle_status.as_dict(),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "IssuedResourceLease":
        issues = validate_issued_resource_lease(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, IssuedResourceLease):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: issued resource lease must be an object")

        return cls(
            schema_version=value["schema_version"],
            lease_id=value["lease_id"],
            reservation_record=ReservationRecord.from_dict(
                value["reservation_record"]
            ),
            lifecycle_status=LeaseLifecycleStatus.from_dict(
                value["lifecycle_status"]
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "IssuedResourceLease":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_issued_resource_lease(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: issued resource lease must be an object")
        return cls.from_dict(payload)


def validate_issued_resource_lease(value: Any) -> tuple[str, ...]:
    """Validate an issued resource lease payload."""

    fields, issues = _extract_fields(
        value,
        "issued resource lease",
        _ISSUED_RESOURCE_LEASE_FIELDS,
        _ISSUED_RESOURCE_LEASE_FIELDS,
    )
    if fields is None:
        return issues

    return (
        issues
        + _validate_schema_version(fields["schema_version"], "$.schema_version")
        + _validate_non_empty_string(fields["lease_id"], "$.lease_id")
        + _prefix_issues(
            "$.reservation_record.",
            validate_reservation_record(fields["reservation_record"]),
        )
        + _prefix_issues(
            "$.lifecycle_status.",
            validate_lease_lifecycle_status(fields["lifecycle_status"]),
        )
    )


def validate_lease_lifecycle_status(value: Any) -> tuple[str, ...]:
    """Validate lifecycle status with active/terminal consistency checks."""

    fields, issues = _extract_fields(
        value,
        "lease lifecycle status",
        _LEASE_LIFECYCLE_STATUS_FIELDS,
        _LEASE_LIFECYCLE_STATUS_REQUIRED,
    )
    if fields is None:
        return issues

    issues = issues + _validate_choice(fields["state"], "$.state", LEASE_LIFECYCLE_STATES)
    issues = issues + _validate_positive_integer(fields["expiry"], "$.expiry")
    issues = issues + _prefix_issues(
        "$.transition_observation.",
        validate_lease_transition_input(fields["transition_observation"]),
    )

    if fields["transition_outcome"] is not None:
        issues = issues + _prefix_issues(
            "$.transition_outcome.",
            validate_lease_transition_outcome(fields["transition_outcome"]),
        )

    if fields["cleanup_attribution"] is not None:
        issues = issues + _prefix_issues(
            "$.cleanup_attribution.",
            validate_lease_cleanup_attribution(fields["cleanup_attribution"]),
        )

    if fields["state"] == "active":
        has_transition_outcome = (
            "transition_outcome" in value
            if isinstance(value, Mapping)
            else fields["transition_outcome"] is not None
        )
        has_cleanup_attribution = (
            "cleanup_attribution" in value
            if isinstance(value, Mapping)
            else fields["cleanup_attribution"] is not None
        )
        if has_transition_outcome:
            issues = issues + (
                "$.transition_outcome: must be absent for active lifecycle status",
            )
        if has_cleanup_attribution:
            issues = issues + (
                "$.cleanup_attribution: must be absent for active lifecycle status",
            )

    if fields["state"] == "terminal":
        if fields["transition_outcome"] is None:
            issues = issues + (
                "$.transition_outcome: is required when state is terminal",
            )
        if fields["cleanup_attribution"] is None:
            issues = issues + (
                "$.cleanup_attribution: is required when state is terminal",
            )

    return issues


def validate_lease_transition_input(value: Any) -> tuple[str, ...]:
    fields, issues = _extract_fields(
        value,
        "lease transition input",
        _LEASE_TRANSITION_INPUT_FIELDS,
        _LEASE_TRANSITION_INPUT_FIELDS,
    )
    if fields is None:
        return issues

    return (
        issues
        + _validate_choice(
            fields["observation"], "$.observation", LEASE_TRANSITION_OBSERVATIONS
        )
        + _validate_string_map(fields["input"], "$.input")
        + _validate_positive_integer(fields["expiry"], "$.expiry")
    )


def validate_lease_transition_outcome(value: Any) -> tuple[str, ...]:
    fields, issues = _extract_fields(
        value,
        "lease transition outcome",
        _LEASE_TRANSITION_OUTCOME_FIELDS,
        ("outcome",),
    )
    if fields is None:
        return issues

    issues = issues + _validate_choice(
        fields["outcome"], "$.outcome", LEASE_TRANSITION_OUTCOMES
    )

    has_reason = (
        "reason" in value
        if isinstance(value, Mapping)
        else fields["reason"] is not None
    )
    if has_reason and (
        not isinstance(fields["reason"], str) or not fields["reason"]
    ):
        issues = issues + ("$.reason: must be a non-empty string",)

    if fields["outcome"] in ("cancelled", "expired", "failed"):
        if fields["reason"] is None:
            issues = issues + ("$.reason: is required when outcome is non-successful",)

    return issues


def validate_lease_cleanup_attribution(value: Any) -> tuple[str, ...]:
    fields, issues = _extract_fields(
        value,
        "lease cleanup attribution",
        _LEASE_CLEANUP_ATTRIBUTION_FIELDS,
        _LEASE_CLEANUP_ATTRIBUTION_FIELDS,
    )
    if fields is None:
        return issues

    return (
        issues
        + _validate_non_empty_string(fields["attributed_to"], "$.attributed_to")
        + _validate_non_empty_string(fields["attribution_id"], "$.attribution_id")
        + validate_lease_cleanup_reason(fields["reason"], "$.reason")
        + _validate_choice(fields["method"], "$.method", LEASE_CLEANUP_METHODS)
        + _validate_string_map(
            fields["details"],
            "$.details",
            min_items=1,
        )
    )


def validate_lease_cleanup_reason(
    value: Any,
    field: str = "$.reason",
) -> tuple[str, ...]:
    return _validate_non_empty_string(value, field)


def _extract_fields(
    value: Any, message: str, expected: tuple[str, ...], required: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, LeaseTransitionInput | LeaseTransitionOutcome | LeaseCleanupAttribution | LeaseLifecycleStatus | IssuedResourceLease):
        source = value.as_dict()
    elif isinstance(value, Mapping):
        source = value
    else:
        return None, (f"$: must be a {message}",)

    if any(not isinstance(name, str) for name in source):
        return None, ("$: object field names must be strings",)

    unexpected = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(source)
        if field not in expected
    )
    missing = tuple(
        f"$.{field}: is required"
        for field in required
        if field not in source
    )

    if unexpected or missing:
        return None, unexpected + missing

    return {field: source.get(field) for field in expected}, ()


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


def _validate_schema_version(value: Any, field: str) -> tuple[str, ...]:
    if value is True or value is False or not isinstance(value, int):
        return (f"{field}: must be integer {RESOURCE_LEASE_SCHEMA_VERSION}",)
    if value != RESOURCE_LEASE_SCHEMA_VERSION:
        return (f"{field}: expected {RESOURCE_LEASE_SCHEMA_VERSION}, got {value!r}",)
    return ()


def _validate_choice(value: Any, field: str, choices: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(value, str) and value in choices:
        return ()
    joined = ", ".join(choices)
    return (f"{field}: must be one of {joined}",)


def _validate_non_empty_string(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, str) and value:
        return ()
    return (f"{field}: must be a non-empty string",)


def _validate_positive_integer(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, int):
        return (f"{field}: must be a positive integer",)
    if value < 1:
        return (f"{field}: must be greater than 0",)
    return ()


def _validate_string_map(
    value: Any,
    field: str,
    *,
    min_items: int = 1,
) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return (f"{field}: must be an object",)

    if len(value) < min_items:
        return (f"{field}: must contain at least {min_items} item(s)",)

    issues: list[str] = []
    for key in sorted(value, key=lambda item: repr(item)):
        map_value = value[key]
        if not isinstance(key, str) or not key:
            issues.append(f"{field}: keys must be non-empty strings")
            continue
        if not isinstance(map_value, str) or not map_value:
            issues.append(f"{field}[{key!r}]: must be a non-empty string")

    return tuple(issues)


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


__all__ = [
    "RESOURCE_LEASE_SCHEMA_VERSION",
    "LEASE_LIFECYCLE_STATES",
    "LEASE_TRANSITION_OBSERVATIONS",
    "LEASE_TRANSITION_OUTCOMES",
    "LEASE_CLEANUP_METHODS",
    "LeaseTransitionInput",
    "LeaseTransitionOutcome",
    "LeaseCleanupReason",
    "LeaseCleanupAttribution",
    "LeaseLifecycleStatus",
    "IssuedResourceLease",
    "validate_issued_resource_lease",
    "validate_lease_lifecycle_status",
    "validate_lease_transition_input",
    "validate_lease_transition_outcome",
    "validate_lease_cleanup_reason",
    "validate_lease_cleanup_attribution",
]
