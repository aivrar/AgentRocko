"""Pure, collision-safe authority for internal listener leases.

This module deliberately does not bind sockets or read a clock.  Callers supply
the current monotonic tick and receive a new immutable state for every accepted
transition.  A lease becomes discoverable only after matching ready evidence is
committed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from .contract_spine.ingress import ListenerLease


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name}: must be a positive integer")
    return value


def _non_empty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name}: must be a non-empty string")
    return value


def _lease(value: ListenerLease | Mapping[str, Any]) -> ListenerLease:
    if isinstance(value, ListenerLease):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("lease: must be a listener lease object")
    return ListenerLease.from_dict(value)


def _identity(lease: ListenerLease) -> tuple[str, str, str]:
    return (lease.service_id, lease.instance_id, lease.capability_id)


@dataclass(frozen=True)
class ReadyEvidence:
    """Readiness observed for one exact lease generation at one monotonic tick."""

    lease_id: str
    generation: int
    observed_at: int
    ready: bool = True

    def __post_init__(self) -> None:
        _non_empty(self.lease_id, "lease_id")
        _positive_int(self.generation, "generation")
        _positive_int(self.observed_at, "observed_at")
        if not isinstance(self.ready, bool):
            raise TypeError("ready: must be a boolean")


@dataclass(frozen=True)
class ListenerReservation:
    """An immutable reservation record owned by exactly one holder."""

    lease_id: str
    holder_id: str
    lease: ListenerLease
    status: str = "reserved"
    ready_evidence: ReadyEvidence | None = None

    def __post_init__(self) -> None:
        _non_empty(self.lease_id, "lease_id")
        _non_empty(self.holder_id, "holder_id")
        if self.status not in ("reserved", "committed", "released"):
            raise ValueError("status: must be reserved, committed, or released")
        if not isinstance(self.lease, ListenerLease):
            raise TypeError("lease: must be a ListenerLease")
        if self.status == "committed" and self.ready_evidence is None:
            raise ValueError("committed reservation requires ready evidence")
        if self.ready_evidence is not None:
            if self.ready_evidence.lease_id != self.lease_id:
                raise ValueError("ready evidence lease_id must match reservation")
            if self.ready_evidence.generation != self.lease.generation:
                raise ValueError("ready evidence generation must match lease")


@dataclass(frozen=True)
class ListenerAuthorityOutcome:
    """Deterministic result for a state transition."""

    accepted: bool
    reason: str = ""
    reservation: ListenerReservation | None = None


@dataclass(frozen=True)
class InternalListenerAuthorityState:
    """Immutable listener authority state; ``last_now`` prevents clock rollback."""

    reservations: Mapping[str, ListenerReservation] = field(default_factory=dict)
    generations: Mapping[tuple[str, str, str], int] = field(default_factory=dict)
    last_now: int = 0

    def __post_init__(self) -> None:
        if isinstance(self.last_now, bool) or not isinstance(self.last_now, int) or self.last_now < 0:
            raise ValueError("last_now: must be a non-negative integer")
        reservations: dict[str, ListenerReservation] = {}
        for lease_id, record in self.reservations.items():
            _non_empty(lease_id, "reservation key")
            if not isinstance(record, ListenerReservation):
                raise TypeError("reservations: values must be ListenerReservation instances")
            if lease_id != record.lease_id:
                raise ValueError("reservation keys must match lease_id")
            reservations[lease_id] = record
        generations: dict[tuple[str, str, str], int] = {}
        for key, generation in self.generations.items():
            if not (isinstance(key, tuple) and len(key) == 3 and all(isinstance(part, str) and part for part in key)):
                raise ValueError("generation keys must be listener identities")
            generations[key] = _positive_int(generation, "generation")
        for record in reservations.values():
            key = _identity(record.lease)
            generations[key] = max(generations.get(key, 0), record.lease.generation)
        object.__setattr__(self, "reservations", MappingProxyType(reservations))
        object.__setattr__(self, "generations", MappingProxyType(generations))


ListenerAuthorityState = InternalListenerAuthorityState


def _now(state: InternalListenerAuthorityState, now: int) -> int:
    if isinstance(now, bool) or not isinstance(now, int) or now < 0:
        raise ValueError("now: must be a non-negative integer")
    if now < state.last_now:
        raise ValueError("now: must not move backwards")
    return now


def _active(record: ListenerReservation, now: int) -> bool:
    return record.status != "released" and now < record.lease.expiry


def _outcome(accepted: bool, reason: str, record: ListenerReservation | None, state: InternalListenerAuthorityState) -> tuple[ListenerAuthorityOutcome, InternalListenerAuthorityState]:
    return ListenerAuthorityOutcome(accepted, reason, record), state


def reserve_listener(
    state: InternalListenerAuthorityState,
    lease_id: str,
    holder_id: str,
    lease: ListenerLease | Mapping[str, Any],
    now: int,
) -> tuple[ListenerAuthorityOutcome, InternalListenerAuthorityState]:
    """Reserve a loopback port before launch, rejecting every live port collision."""

    now = _now(state, now)
    lease_id, holder_id, lease = _non_empty(lease_id, "lease_id"), _non_empty(holder_id, "holder_id"), _lease(lease)
    existing = state.reservations.get(lease_id)
    if existing is not None:
        if existing.holder_id == holder_id and existing.lease == lease:
            if not _active(existing, now):
                return _outcome(
                    False,
                    "lease_already_expired" if existing.status != "released" else "lease_not_active",
                    existing,
                    state,
                )
            return _outcome(True, "idempotent", existing, state)
        return _outcome(False, "lease_id_already_reserved", existing, state)
    if lease.expiry <= now:
        return _outcome(False, "lease_already_expired", None, state)
    key = _identity(lease)
    if lease.generation <= state.generations.get(key, 0):
        return _outcome(False, "non_monotonic_generation", None, state)
    # A conservative port-wide check avoids alias collisions such as localhost
    # versus 127.0.0.1; actual socket binding is deliberately outside this layer.
    for record in state.reservations.values():
        if _active(record, now) and record.lease.endpoint.port == lease.endpoint.port:
            return _outcome(False, "endpoint_already_reserved", record, state)
    record = ListenerReservation(lease_id=lease_id, holder_id=holder_id, lease=lease)
    records, generations = dict(state.reservations), dict(state.generations)
    records[lease_id], generations[key] = record, lease.generation
    next_state = InternalListenerAuthorityState(records, generations, now)
    return _outcome(True, "reserved", record, next_state)


def renew_listener(
    state: InternalListenerAuthorityState, lease_id: str, holder_id: str, expiry: int, now: int
) -> tuple[ListenerAuthorityOutcome, InternalListenerAuthorityState]:
    """Extend an unexpired reservation; only its holder can do so."""

    now, lease_id, holder_id, expiry = _now(state, now), _non_empty(lease_id, "lease_id"), _non_empty(holder_id, "holder_id"), _positive_int(expiry, "expiry")
    record = state.reservations.get(lease_id)
    if record is None:
        return _outcome(False, "unknown_lease", None, state)
    if record.holder_id != holder_id:
        return _outcome(False, "lease_holder_required", record, state)
    if not _active(record, now):
        return _outcome(False, "lease_not_active", record, state)
    if expiry == record.lease.expiry:
        return _outcome(True, "idempotent", record, state)
    if expiry <= record.lease.expiry:
        return _outcome(False, "non_extending_expiry", record, state)
    renewed = replace(record, lease=replace(record.lease, expiry=expiry))
    records = dict(state.reservations)
    records[lease_id] = renewed
    next_state = InternalListenerAuthorityState(records, dict(state.generations), now)
    return _outcome(True, "renewed", renewed, next_state)


def commit_listener(
    state: InternalListenerAuthorityState, lease_id: str, holder_id: str, evidence: ReadyEvidence, now: int
) -> tuple[ListenerAuthorityOutcome, InternalListenerAuthorityState]:
    """Publish a reservation only after current, matching ready evidence."""

    now, lease_id, holder_id = _now(state, now), _non_empty(lease_id, "lease_id"), _non_empty(holder_id, "holder_id")
    if not isinstance(evidence, ReadyEvidence):
        raise TypeError("evidence: must be ReadyEvidence")
    record = state.reservations.get(lease_id)
    if record is None:
        return _outcome(False, "unknown_lease", None, state)
    if record.holder_id != holder_id:
        return _outcome(False, "lease_holder_required", record, state)
    if not _active(record, now):
        return _outcome(False, "lease_not_active", record, state)
    if record.status == "committed" and record.ready_evidence == evidence:
        return _outcome(True, "idempotent", record, state)
    if record.status != "reserved":
        return _outcome(False, "lease_not_reservable", record, state)
    if not evidence.ready or evidence.lease_id != lease_id or evidence.generation != record.lease.generation:
        return _outcome(False, "ready_evidence_does_not_match_lease", record, state)
    if evidence.observed_at != now:
        return _outcome(False, "ready_evidence_not_fresh", record, state)
    committed = replace(record, status="committed", ready_evidence=evidence)
    records = dict(state.reservations)
    records[lease_id] = committed
    next_state = InternalListenerAuthorityState(records, dict(state.generations), now)
    return _outcome(True, "committed", committed, next_state)


def release_listener(
    state: InternalListenerAuthorityState, lease_id: str, holder_id: str, now: int
) -> tuple[ListenerAuthorityOutcome, InternalListenerAuthorityState]:
    """Release a reservation; the holder check also applies to repeated release."""

    now, lease_id, holder_id = _now(state, now), _non_empty(lease_id, "lease_id"), _non_empty(holder_id, "holder_id")
    record = state.reservations.get(lease_id)
    if record is None:
        return _outcome(False, "unknown_lease", None, state)
    if record.holder_id != holder_id:
        return _outcome(False, "lease_holder_required", record, state)
    if record.status == "released":
        return _outcome(True, "idempotent", record, state)
    released = replace(record, status="released")
    records = dict(state.reservations)
    records[lease_id] = released
    next_state = InternalListenerAuthorityState(records, dict(state.generations), now)
    return _outcome(True, "released", released, next_state)


def discover_listeners(state: InternalListenerAuthorityState, now: int) -> tuple[ListenerLease, ...]:
    """Return only committed, unexpired registrations in deterministic order."""

    now = _now(state, now)
    return tuple(
        record.lease
        for _, record in sorted(state.reservations.items())
        if record.status == "committed" and _active(record, now)
    )


# Short aliases keep command-oriented callers readable without duplicating logic.
reserve = reserve_listener
renew = renew_listener
commit = commit_listener
release = release_listener
discover = discover_listeners


__all__ = [
    "ReadyEvidence", "ListenerReservation", "ListenerAuthorityOutcome",
    "InternalListenerAuthorityState", "ListenerAuthorityState",
    "reserve_listener", "renew_listener", "commit_listener", "release_listener",
    "discover_listeners", "reserve", "renew", "commit", "release", "discover",
]
