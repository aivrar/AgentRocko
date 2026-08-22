"""Deterministic resource lease lifecycle authority transitions."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .resource_contracts import ReservationRecord
from .resource_lease_contracts import (
    LeaseCleanupAttribution,
    LeaseLifecycleStatus,
    LeaseTransitionInput,
    LeaseTransitionOutcome,
    IssuedResourceLease,
    LEASE_CLEANUP_METHODS,
    RESOURCE_LEASE_SCHEMA_VERSION,
)

_RENEW_ACTIVE_OBSERVATION = "dependency_ready"
_EXPIRY_OBSERVATION = "expiry_reached"
_REVOKE_OBSERVATIONS = (
    "release_requested",
    "release_confirmed",
    "forced_revoke",
)
_ISSUE_OBSERVATION = "dependency_ready"
_LEASE_STATE_FIELDS = ("active", "terminal")
_STATE_FIELDS = ("leases",)


def issue_lease(
    state: "ResourceLeaseAuthorityState | Mapping[str, Any]",
    reservation_record: ReservationRecord | Mapping[str, Any],
    lease_identity: Any,
    transition_input: LeaseTransitionInput | Mapping[str, Any],
) -> tuple[LeaseTransitionOutcome, "ResourceLeaseAuthorityState"]:
    """Issue a new lease only for a known admitted reservation."""

    normalized_state = _coerce_state(state)
    normalized_lease_id = _coerce_lease_id(lease_identity)
    normalized_record = _coerce_reservation_record(reservation_record)
    normalized_transition_input = _coerce_transition_input(transition_input)

    if normalized_transition_input.observation != _ISSUE_OBSERVATION:
        return (
            _outcome(
                "cancelled",
                "issue_requires_dependency_ready_observation",
            ),
            normalized_state,
        )

    if normalized_lease_id in normalized_state.leases:
        return (
            _outcome(
                "cancelled",
                "duplicate_lease_id",
            ),
            normalized_state,
        )

    if _lease_for_reservation(normalized_state, normalized_record.record_id) is not None:
        return (
            _outcome(
                "cancelled",
                "admission_record_already_leased",
            ),
            normalized_state,
        )

    linkage_reasons = _validate_admission_linkage(
        normalized_record,
        normalized_transition_input,
        normalized_lease_id,
    )
    if linkage_reasons is not None:
        return (
            _outcome(
                "cancelled",
                linkage_reasons,
            ),
            normalized_state,
        )

    lease = IssuedResourceLease(
        schema_version=RESOURCE_LEASE_SCHEMA_VERSION,
        lease_id=normalized_lease_id,
        reservation_record=normalized_record,
        lifecycle_status=LeaseLifecycleStatus(
            state="active",
            expiry=normalized_transition_input.expiry,
            transition_observation=normalized_transition_input,
        ),
    )
    next_leases = dict(normalized_state.leases)
    next_leases[normalized_lease_id] = lease
    return _outcome("completed"), ResourceLeaseAuthorityState(leases=next_leases)


def renew_lease(
    state: "ResourceLeaseAuthorityState | Mapping[str, Any]",
    lease_identity: Any,
    transition_input: LeaseTransitionInput | Mapping[str, Any],
) -> tuple[LeaseTransitionOutcome, "ResourceLeaseAuthorityState"]:
    """Extend an active lease only with strictly increasing expiry."""

    normalized_state = _coerce_state(state)
    normalized_lease_id = _coerce_lease_id(lease_identity)
    normalized_transition_input = _coerce_transition_input(transition_input)
    existing = normalized_state.leases.get(normalized_lease_id)
    if existing is None:
        return (
            _outcome(
                "failed",
                "unknown_lease_id",
            ),
            normalized_state,
        )

    if existing.lifecycle_status.state != "active":
        return (
            _outcome(
                "cancelled",
                "lease_not_active",
            ),
            normalized_state,
        )

    if normalized_transition_input.observation != _RENEW_ACTIVE_OBSERVATION:
        return (
            _outcome(
                "cancelled",
                "invalid_renew_observation",
            ),
            normalized_state,
        )

    if normalized_transition_input.expiry <= existing.lifecycle_status.expiry:
        return (
            _outcome(
                "cancelled",
                "non_extending_lease_expiry",
            ),
            normalized_state,
        )

    renewed = IssuedResourceLease(
        schema_version=existing.schema_version,
        lease_id=existing.lease_id,
        reservation_record=existing.reservation_record,
        lifecycle_status=LeaseLifecycleStatus(
            state="active",
            expiry=normalized_transition_input.expiry,
            transition_observation=normalized_transition_input,
        ),
    )
    next_leases = dict(normalized_state.leases)
    next_leases[normalized_lease_id] = renewed
    return _outcome("completed"), ResourceLeaseAuthorityState(leases=next_leases)


def revoke_lease(
    state: "ResourceLeaseAuthorityState | Mapping[str, Any]",
    lease_identity: Any,
    attribution: LeaseCleanupAttribution | Mapping[str, str] | Mapping[str, Any],
    transition_input: LeaseTransitionInput | Mapping[str, Any],
) -> tuple[LeaseTransitionOutcome, "ResourceLeaseAuthorityState"]:
    """Mark an active lease terminal using explicit caller attribution."""

    normalized_state = _coerce_state(state)
    normalized_lease_id = _coerce_lease_id(lease_identity)
    normalized_attribution = _coerce_cleanup_attribution(attribution)
    normalized_transition_input = _coerce_transition_input(transition_input)
    existing = normalized_state.leases.get(normalized_lease_id)
    if existing is None:
        return (
            _outcome(
                "failed",
                "unknown_lease_id",
            ),
            normalized_state,
        )

    if existing.lifecycle_status.state != "active":
        return (
            _outcome(
                "cancelled",
                "lease_not_active",
            ),
            normalized_state,
        )

    if normalized_transition_input.observation not in _REVOKE_OBSERVATIONS:
        return (
            _outcome(
                "cancelled",
                "invalid_revoke_observation",
            ),
            normalized_state,
        )

    attributed = _attribution_with_reference(
        attribution=normalized_attribution,
        lease=existing,
        attribution_trigger="revoke",
    )
    terminal = IssuedResourceLease(
        schema_version=existing.schema_version,
        lease_id=existing.lease_id,
        reservation_record=existing.reservation_record,
        lifecycle_status=LeaseLifecycleStatus(
            state="terminal",
            expiry=existing.lifecycle_status.expiry,
            transition_observation=normalized_transition_input,
            transition_outcome=_outcome("completed"),
            cleanup_attribution=attributed,
        ),
    )
    next_leases = dict(normalized_state.leases)
    next_leases[normalized_lease_id] = terminal
    return _outcome("completed"), ResourceLeaseAuthorityState(leases=next_leases)


def expire_lease(
    state: "ResourceLeaseAuthorityState | Mapping[str, Any]",
    lease_identity: Any,
    attribution: LeaseCleanupAttribution | Mapping[str, str] | Mapping[str, Any],
    transition_input: LeaseTransitionInput | Mapping[str, Any],
) -> tuple[LeaseTransitionOutcome, "ResourceLeaseAuthorityState"]:
    """Expire an active lease only when caller observation proves expiry."""

    normalized_state = _coerce_state(state)
    normalized_lease_id = _coerce_lease_id(lease_identity)
    normalized_attribution = _coerce_cleanup_attribution(attribution)
    normalized_transition_input = _coerce_transition_input(transition_input)
    existing = normalized_state.leases.get(normalized_lease_id)
    if existing is None:
        return (
            _outcome(
                "failed",
                "unknown_lease_id",
            ),
            normalized_state,
        )

    if existing.lifecycle_status.state != "active":
        return (
            _outcome(
                "cancelled",
                "lease_not_active",
            ),
            normalized_state,
        )

    if normalized_transition_input.observation != _EXPIRY_OBSERVATION:
        return (
            _outcome(
                "cancelled",
                "invalid_expiry_observation",
            ),
            normalized_state,
        )

    if normalized_transition_input.expiry < existing.lifecycle_status.expiry:
        return (
            _outcome(
                "cancelled",
                "lease_not_yet_expired",
            ),
            normalized_state,
        )

    attributed = _attribution_with_reference(
        attribution=normalized_attribution,
        lease=existing,
        attribution_trigger=_EXPIRY_OBSERVATION,
    )
    terminal = IssuedResourceLease(
        schema_version=existing.schema_version,
        lease_id=existing.lease_id,
        reservation_record=existing.reservation_record,
        lifecycle_status=LeaseLifecycleStatus(
            state="terminal",
            expiry=existing.lifecycle_status.expiry,
            transition_observation=normalized_transition_input,
            transition_outcome=_outcome("expired", "expiry_reached"),
            cleanup_attribution=attributed,
        ),
    )
    next_leases = dict(normalized_state.leases)
    next_leases[normalized_lease_id] = terminal
    return _outcome("expired", "expiry_reached"), ResourceLeaseAuthorityState(
        leases=next_leases
    )


@dataclass(frozen=True)
class ResourceLeaseAuthorityState:
    """Immutable index of issued leases by identifier."""

    leases: Mapping[str, IssuedResourceLease] = field(default_factory=dict)

    def __post_init__(self) -> None:
        leases = _coerce_leases(self.leases)
        object.__setattr__(self, "leases", MappingProxyType(leases))
        _assert_state_valid(self)

    def as_dict(self) -> dict[str, Any]:
        return to_dict(self)

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceLeaseAuthorityState":
        return from_dict(value)

    @classmethod
    def from_json(cls, data: bytes | str) -> "ResourceLeaseAuthorityState":
        return from_json(data)


def from_dict(value: Mapping[str, Any] | ResourceLeaseAuthorityState) -> "ResourceLeaseAuthorityState":
    if isinstance(value, ResourceLeaseAuthorityState):
        return value
    return lease_authority_from_dict(value)


def lease_authority_from_dict(
    value: Mapping[str, Any] | ResourceLeaseAuthorityState,
) -> "ResourceLeaseAuthorityState":
    if isinstance(value, ResourceLeaseAuthorityState):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("$.resource_lease_authority_state: must be an object")

    fields = _coerce_state_fields(value)
    return ResourceLeaseAuthorityState(
        leases=fields["leases"],
    )


def from_json(data: bytes | str) -> "ResourceLeaseAuthorityState":
    return lease_authority_from_json(data)


def lease_authority_from_json(data: bytes | str) -> "ResourceLeaseAuthorityState":
    decoded = data.decode("utf-8") if isinstance(data, bytes) else data
    payload = json.loads(decoded)
    return lease_authority_from_dict(payload)


def to_dict(state: ResourceLeaseAuthorityState) -> dict[str, Any]:
    normalized_state = _coerce_state(state)
    return {
        "leases": {
            lease_id: lease.as_dict()
            for lease_id, lease in sorted(normalized_state.leases.items())
        },
    }


def _coerce_state(value: Any) -> ResourceLeaseAuthorityState:
    if isinstance(value, ResourceLeaseAuthorityState):
        return value
    if isinstance(value, Mapping):
        return lease_authority_from_dict(value)
    raise TypeError("$.resource_lease_authority_state: must be an object")


def _coerce_lease_id(value: Any) -> str:
    if isinstance(value, str) and value:
        return value

    if hasattr(value, "lease_id"):
        lease_id = getattr(value, "lease_id")
        if isinstance(lease_id, str) and lease_id:
            return lease_id

    if isinstance(value, Mapping):
        lease_id = value.get("lease_id")
        if isinstance(lease_id, str) and lease_id:
            return lease_id

    raise TypeError("$.lease_id: must be a non-empty string")


def _coerce_reservation_record(
    value: ReservationRecord | Mapping[str, Any],
) -> ReservationRecord:
    if isinstance(value, ReservationRecord):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("$.reservation_record: must be an object")
    return ReservationRecord.from_dict(value)


def _coerce_transition_input(
    value: LeaseTransitionInput | Mapping[str, Any],
) -> LeaseTransitionInput:
    if isinstance(value, LeaseTransitionInput):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("$.transition_input: must be an object")

    return LeaseTransitionInput.from_dict(dict(value))


def _coerce_cleanup_attribution(
    value: LeaseCleanupAttribution | Mapping[str, str] | Mapping[str, Any],
) -> LeaseCleanupAttribution:
    if isinstance(value, LeaseCleanupAttribution):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("$.attribution: must be a cleanup attribution")

    return LeaseCleanupAttribution.from_dict(dict(value))


def _coerce_leases(
    leases_value: Mapping[str, IssuedResourceLease | Mapping[str, Any]],
) -> dict[str, IssuedResourceLease]:
    if not isinstance(leases_value, Mapping):
        raise TypeError("$.leases: must be an object")

    normalized: dict[str, IssuedResourceLease] = {}
    used_records: dict[str, str] = {}

    for lease_id, lease_value in sorted(leases_value.items(), key=lambda item: repr(item[0])):
        if not isinstance(lease_id, str) or not lease_id:
            raise ValueError("$.leases: keys must be non-empty strings")

        lease = (
            lease_value
            if isinstance(lease_value, IssuedResourceLease)
            else IssuedResourceLease.from_dict(lease_value)
        )
        if lease_id != lease.lease_id:
            raise ValueError("$.leases: keys must match issued lease identifiers")

        if lease.reservation_record.record_id in used_records:
            raise ValueError("$.leases: reservation record already leased")

        normalized[lease_id] = lease
        used_records[lease.reservation_record.record_id] = lease_id

    return normalized


def _assert_state_valid(state: ResourceLeaseAuthorityState) -> None:
    for lease_id, lease in sorted(state.leases.items()):
        if lease_id != lease.lease_id:
            raise ValueError("$.leases: map keys must match issued lease identifiers")
        if lease.lifecycle_status.state not in _LEASE_STATE_FIELDS:
            raise ValueError(
                f"$.leases[{lease_id}].lifecycle_status.state: must be active or terminal"
            )


def _lease_for_reservation(
    state: ResourceLeaseAuthorityState,
    reservation_record_id: str,
) -> IssuedResourceLease | None:
    for lease in state.leases.values():
        if lease.reservation_record.record_id == reservation_record_id:
            return lease
    return None


def _validate_admission_linkage(
    reservation_record: ReservationRecord,
    transition_input: LeaseTransitionInput,
    lease_id: str,
) -> str | None:
    linked_record = transition_input.input.get("reservation_record_id")
    if linked_record and linked_record != reservation_record.record_id:
        return "admission_record_mismatch"

    linked_request = transition_input.input.get("reservation_request_id")
    if linked_request and linked_request != reservation_record.request_id:
        return "admission_request_mismatch"

    linked_lease = transition_input.input.get("lease_id")
    if linked_lease and linked_lease != lease_id:
        return "lease_id_mismatch"

    return None


def _outcome(outcome: str, reason: str | None = None) -> LeaseTransitionOutcome:
    return LeaseTransitionOutcome(outcome=outcome, reason=reason)


def _attribution_with_reference(
    attribution: LeaseCleanupAttribution,
    lease: IssuedResourceLease,
    *,
    attribution_trigger: str,
) -> LeaseCleanupAttribution:
    details = dict(attribution.details)
    details.update(_reference_details(lease))
    details.update(
        {
            "attribution_trigger": attribution_trigger,
            "lease_id": lease.lease_id,
        },
    )
    details["reason"] = attribution.reason
    details = {key: details[key] for key in sorted(details)}
    return LeaseCleanupAttribution(
        attributed_to=attribution.attributed_to,
        attribution_id=attribution.attribution_id,
        reason=attribution.reason,
        method=attribution.method,
        details=details,
    )


def _reference_details(lease: IssuedResourceLease) -> dict[str, str]:
    reservation = lease.reservation_record
    reserved = reservation.reserved
    details = {
        "lease_id": lease.lease_id,
        "reservation_record_id": reservation.record_id,
        "reservation_request_id": reservation.request_id,
        "reservation_admission_class": reservation.admission_class.name,
        "reserved_cpu_millicores": str(reserved.cpu_millicores),
        "reserved_ram_bytes": str(reserved.ram_bytes),
        "reserved_process_slots": str(reserved.process_slots),
        "reserved_io_read_bytes_per_second": str(
            reserved.io_read_bytes_per_second,
        ),
        "reserved_io_write_bytes_per_second": str(
            reserved.io_write_bytes_per_second,
        ),
    }
    for device in sorted(reserved.vram_bytes_by_device):
        details[f"reserved_vram.{device}"] = str(
            reserved.vram_bytes_by_device[device],
        )
    return details


def _coerce_state_fields(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    if any(not isinstance(field, str) for field in value):
        raise TypeError("$.resource_lease_authority_state: field names must be strings")

    unexpected = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(value.keys())
        if field not in _STATE_FIELDS
    )
    missing = tuple(
        f"$.{field}: is required"
        for field in _STATE_FIELDS
        if field not in value
    )
    if unexpected or missing:
        raise ValueError("; ".join(unexpected + missing))
    return {field: value[field] for field in _STATE_FIELDS}


__all__ = [
    "ResourceLeaseAuthorityState",
    "lease_authority_from_dict",
    "lease_authority_from_json",
    "issue_lease",
    "renew_lease",
    "revoke_lease",
    "expire_lease",
    "from_dict",
    "from_json",
    "to_dict",
]
