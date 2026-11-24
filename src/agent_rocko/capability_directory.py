"""Projection and resolution of committed listener leases into capability registrations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .contract_spine import (
    CAPABILITY_DISCOVERY_SCHEMA_VERSION,
    CAPABILITY_REGISTRATION_SCHEMA_VERSION,
    CapabilityAvailability,
    CapabilityDiscovery,
    CapabilityRegistration,
)
from .internal_listener_authority import InternalListenerAuthorityState, discover_listeners


CAPABILITY_LOOKUP_SUCCESS = "success"
CAPABILITY_LOOKUP_MISSING = "missing"
CAPABILITY_LOOKUP_AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class CapabilityLookupOutcome:
    """Deterministic lookup outcome and matching registration."""

    status: str
    registration: CapabilityRegistration | None = None


def _as_registration(lease: Any) -> CapabilityRegistration:
    return CapabilityRegistration(
        CAPABILITY_REGISTRATION_SCHEMA_VERSION,
        lease.service_id,
        lease.build_id,
        lease.instance_id,
        lease.capability_id,
        lease.generation,
        lease.expiry,
        lease.endpoint,
    )


def project_capability_directory(
    state: InternalListenerAuthorityState,
    now: int,
) -> tuple[CapabilityRegistration, ...]:
    """Project committed listener leases from authority state to registrations.

    The listener authority remains the only source of truth.  This function does
    not persist or memoize records; it performs a pure projection.
    """

    return tuple(_as_registration(lease) for lease in discover_listeners(state, now))


def list_capabilities(
    state: InternalListenerAuthorityState,
    now: int,
) -> tuple[CapabilityRegistration, ...]:
    """Alias kept for read-friendly callers."""

    return project_capability_directory(state, now)


def project_capability_discovery(
    state: InternalListenerAuthorityState,
    now: int,
) -> CapabilityDiscovery:
    """Produce the canonical endpoint-free public discovery snapshot.

    Individual registrations deliberately stay inside the authority boundary.
    Equivalent replicas are represented by one service/capability entry.
    """

    counts: dict[tuple[str, str], int] = {}
    for registration in project_capability_directory(state, now):
        identity = (registration.service_id, registration.capability_id)
        counts[identity] = counts.get(identity, 0) + 1
    return CapabilityDiscovery(
        CAPABILITY_DISCOVERY_SCHEMA_VERSION,
        tuple(
            CapabilityAvailability(service_id, capability_id, True, replica_count)
            for (service_id, capability_id), replica_count in sorted(counts.items())
        ),
    )


def serialize_capability_discovery(
    state: InternalListenerAuthorityState,
    now: int,
) -> bytes:
    """Serialize a canonical public discovery snapshot."""

    return project_capability_discovery(state, now).to_json()


def lookup_capability(
    state: InternalListenerAuthorityState,
    service_id: str,
    build_id: str,
    capability_id: str,
    now: int,
) -> CapabilityLookupOutcome:
    """Return a deterministic lookup outcome for an exact capability identity."""

    matches = tuple(
        registration
        for registration in project_capability_directory(state, now)
        if (
            registration.service_id == service_id
            and registration.build_id == build_id
            and registration.capability_id == capability_id
        )
    )

    if not matches:
        return CapabilityLookupOutcome(CAPABILITY_LOOKUP_MISSING)
    if len(matches) > 1:
        return CapabilityLookupOutcome(CAPABILITY_LOOKUP_AMBIGUOUS)
    return CapabilityLookupOutcome(CAPABILITY_LOOKUP_SUCCESS, matches[0])


def lookup_capability_instance(
    state: InternalListenerAuthorityState,
    service_id: str,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
) -> CapabilityLookupOutcome:
    """Resolve one capability bound to an exact service instance."""

    matches = tuple(
        registration
        for registration in project_capability_directory(state, now)
        if (
            registration.service_id == service_id
            and registration.build_id == build_id
            and registration.instance_id == instance_id
            and registration.capability_id == capability_id
        )
    )
    if not matches:
        return CapabilityLookupOutcome(CAPABILITY_LOOKUP_MISSING)
    if len(matches) > 1:
        return CapabilityLookupOutcome(CAPABILITY_LOOKUP_AMBIGUOUS)
    return CapabilityLookupOutcome(CAPABILITY_LOOKUP_SUCCESS, matches[0])


def resolve_capability(
    state: InternalListenerAuthorityState,
    service_id: str,
    build_id: str,
    capability_id: str,
    now: int,
) -> CapabilityLookupOutcome:
    """Alias for callers that use the older "resolve" terminology."""

    return lookup_capability(state, service_id, build_id, capability_id, now)


def lookup_capability_map(state: InternalListenerAuthorityState, now: int) -> Mapping[str, tuple[CapabilityRegistration, ...]]:
    """Return registrations grouped by ``service_id:build_id:capability_id`."""

    buckets: dict[str, list[CapabilityRegistration]] = {}
    for registration in project_capability_directory(state, now):
        key = f"{registration.service_id}:{registration.build_id}:{registration.capability_id}"
        buckets.setdefault(key, []).append(registration)
    return {key: tuple(values) for key, values in sorted(buckets.items())}


__all__ = [
    "CAPABILITY_LOOKUP_SUCCESS",
    "CAPABILITY_LOOKUP_MISSING",
    "CAPABILITY_LOOKUP_AMBIGUOUS",
    "CapabilityLookupOutcome",
    "project_capability_directory",
    "project_capability_discovery",
    "serialize_capability_discovery",
    "list_capabilities",
    "lookup_capability",
    "lookup_capability_instance",
    "lookup_capability_map",
    "resolve_capability",
]
