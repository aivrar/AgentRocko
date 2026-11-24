"""Canonical, collision-safe persistence for internal listener registrations.

A :class:`RegistrationSnapshot` records the exact lease, holder, generation and
status of every reservation as a deterministic, order-stable JSON document so it
can be persisted atomically and restored without ambiguity.

Restart reconciliation is intentionally conservative:

* Expired leases (``lease.expiry <= now``) are dropped.
* Registrations whose exact process (``service_id`` + ``build_id`` +
  ``instance_id``) is missing, or whose exact ``ListenerLease`` is not observed
  live, are quarantined instead of being restored.
* Persisted readiness is never trusted: every restored registration is demoted
  to ``reserved`` with no ready evidence, so the caller must publish a fresh
  observation (``ReadyEvidence`` observed at the current tick) before the
  registration becomes discoverable again.
* Valid, matching registrations are restored in deterministic (``lease_id``)
  order, and duplicate listener claims against the same endpoint remain
  undiscoverable because only the lowest-``lease_id`` owner is restored.

This module deliberately does not read a clock or bind sockets.  Callers supply
the current monotonic tick and the freshly observed live process/listener sets.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .contract_spine.ingress import ListenerLease
from .internal_listener_authority import (
    InternalListenerAuthorityState,
    ListenerReservation,
)

SNAPSHOT_SCHEMA_VERSION = 1


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name}: must be a positive integer")
    return value


def _non_negative_now(value: Any, name: str = "now") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name}: must be a non-negative integer")
    return value


def _non_empty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name}: must be a non-empty string")
    return value


@dataclass(frozen=True)
class SnapshotRegistration:
    """One exact registration record inside a canonical snapshot.

    ``ready_observed_at`` is persisted only as provenance; it is never used to
    restore readiness (see ``reconcile_registrations``).
    """

    lease_id: str
    holder_id: str
    lease: ListenerLease
    status: str = "reserved"
    ready_observed_at: int | None = None

    def __post_init__(self) -> None:
        _non_empty(self.lease_id, "lease_id")
        _non_empty(self.holder_id, "holder_id")
        if not isinstance(self.lease, ListenerLease):
            raise TypeError("lease: must be a ListenerLease")
        if self.status not in ("reserved", "committed", "released"):
            raise ValueError("status: must be reserved, committed, or released")
        if self.ready_observed_at is not None:
            _positive_int(self.ready_observed_at, "ready_observed_at")

    def as_dict(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "lease_id": self.lease_id,
            "holder_id": self.holder_id,
            "status": self.status,
            "lease": self.lease.as_dict(),
        }
        if self.ready_observed_at is not None:
            record["ready_observed_at"] = self.ready_observed_at
        return record

    @classmethod
    def from_dict(cls, value: Any) -> "SnapshotRegistration":
        if isinstance(value, SnapshotRegistration):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("$: snapshot registration must be an object")
        unknown = tuple(sorted(field for field in value if field not in _SNAPSHOT_RECORD_FIELDS))
        if unknown:
            raise ValueError(f"$: unexpected field {unknown[0]!r}")
        required = ("lease_id", "holder_id", "lease")
        missing = tuple(field for field in required if field not in value)
        if missing:
            raise ValueError(f"$: missing required field {missing[0]!r}")
        lease = value["lease"]
        if isinstance(lease, Mapping):
            lease = ListenerLease.from_dict(lease)
        elif not isinstance(lease, ListenerLease):
            raise TypeError("$.lease: must be a listener lease")
        ready_observed_at = value.get("ready_observed_at")
        if ready_observed_at is not None:
            ready_observed_at = _positive_int(ready_observed_at, "ready_observed_at")
        return cls(
            lease_id=_non_empty(value["lease_id"], "lease_id"),
            holder_id=_non_empty(value["holder_id"], "holder_id"),
            lease=lease,
            status=value.get("status", "reserved"),
            ready_observed_at=ready_observed_at,
        )


_SNAPSHOT_RECORD_FIELDS = ("lease_id", "holder_id", "status", "lease", "ready_observed_at")


@dataclass(frozen=True)
class RegistrationSnapshot:
    """Canonical, immutable snapshot of the full registration surface.

    Records are kept sorted by ``lease_id`` so serialization is deterministic
    and byte-stable for identical states.
    """

    schema_version: int = SNAPSHOT_SCHEMA_VERSION
    last_now: int = 0
    registrations: Mapping[str, SnapshotRegistration] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != SNAPSHOT_SCHEMA_VERSION
        ):
            raise ValueError(
                f"schema_version: expected {SNAPSHOT_SCHEMA_VERSION}, got {self.schema_version!r}"
            )
        _non_negative_now(self.last_now, "last_now")
        records: dict[str, SnapshotRegistration] = {}
        for lease_id, record in self.registrations.items():
            _non_empty(lease_id, "registration key")
            if not isinstance(record, SnapshotRegistration):
                raise TypeError("registrations: values must be SnapshotRegistration instances")
            if lease_id != record.lease_id:
                raise ValueError("registration keys must match lease_id")
            records[lease_id] = record
        object.__setattr__(self, "registrations", MappingProxyType(records))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "last_now": self.last_now,
            "registrations": [
                {"lease_id": lease_id, **record.as_dict()}
                for lease_id, record in sorted(self.registrations.items())
            ],
        }

    def to_bytes(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes | str) -> "RegistrationSnapshot":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        if not isinstance(payload, Mapping):
            raise ValueError("$: snapshot must be a JSON object")
        unknown = tuple(sorted(field for field in payload if field not in _SNAPSHOT_FIELDS))
        if unknown:
            raise ValueError(f"$: unexpected field {unknown[0]!r}")
        if "schema_version" not in payload:
            raise ValueError("$.schema_version: is required")
        if (
            isinstance(payload["schema_version"], bool)
            or not isinstance(payload["schema_version"], int)
            or payload["schema_version"] != SNAPSHOT_SCHEMA_VERSION
        ):
            raise ValueError(
                f"$.schema_version: expected {SNAPSHOT_SCHEMA_VERSION}, got {payload['schema_version']!r}"
            )
        last_now = _non_negative_now(payload.get("last_now", 0), "last_now")
        registrations: dict[str, SnapshotRegistration] = {}
        raw_registrations = payload.get("registrations", ())
        if not isinstance(raw_registrations, (list, tuple)):
            raise ValueError("$.registrations: must be an array")
        for entry in raw_registrations:
            record = SnapshotRegistration.from_dict(entry)
            if record.lease_id in registrations:
                raise ValueError(f"$.registrations: duplicate lease_id {record.lease_id!r}")
            registrations[record.lease_id] = record
        return cls(schema_version=SNAPSHOT_SCHEMA_VERSION, last_now=last_now, registrations=registrations)


_SNAPSHOT_FIELDS = ("schema_version", "last_now", "registrations")


def snapshot_from_authority(
    state: InternalListenerAuthorityState,
    now: int,
    persisted_ready_at: Mapping[str, int] | None = None,
) -> RegistrationSnapshot:
    """Build a canonical snapshot from a live authority state.

    ``persisted_ready_at`` is optional provenance mapping ``lease_id`` to the
    tick the last ready observation was persisted at; it is recorded verbatim
    and never used to restore readiness.
    """
    now = _non_negative_now(now, "now")
    ready_at = dict(persisted_ready_at or {})
    records: dict[str, SnapshotRegistration] = {}
    for lease_id, reservation in state.reservations.items():
        if reservation.ready_evidence is not None:
            observed_at = reservation.ready_evidence.observed_at
        else:
            observed_at = ready_at.get(lease_id)
        records[lease_id] = SnapshotRegistration(
            lease_id=lease_id,
            holder_id=reservation.holder_id,
            lease=reservation.lease,
            status=reservation.status,
            ready_observed_at=observed_at,
        )
    return RegistrationSnapshot(schema_version=SNAPSHOT_SCHEMA_VERSION, last_now=now, registrations=records)


def persist_snapshot_atomic(
    snapshot: RegistrationSnapshot,
    path: str | Path,
    directory: str | Path | None = None,
) -> Path:
    """Atomically write a snapshot to ``path`` via a same-directory temp file.

    The temp file is created, written, fsynced and renamed into place so a crash
    never leaves a partially written snapshot at ``path``.
    """
    if not isinstance(snapshot, RegistrationSnapshot):
        raise TypeError("snapshot: must be a RegistrationSnapshot")
    target = Path(path).expanduser()
    parent = Path(directory).expanduser() if directory is not None else target.parent
    parent.mkdir(parents=True, exist_ok=True)
    data = snapshot.to_bytes()
    # The temp file must live beside the final snapshot path so ``os.replace``
    # stays same-filesystem atomic even when the configured store ``directory``
    # differs from ``target.parent``.  Prepare that same-directory parent before
    # creating the temp file so ``tempfile.mkstemp`` never targets a missing dir.
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def _endpoint_key(record: SnapshotRegistration) -> tuple[str, int]:
    """Return the loopback endpoint identity used for duplicate-claim dedup.

    Two leases are considered colliding when they target the same loopback host
    and port, regardless of their distinct process/capability identities.  Only
    the lowest-``lease_id`` owner of a colliding endpoint is restored.
    """
    return (record.lease.endpoint.host, record.lease.endpoint.port)


def quarantine_registrations(snapshot: RegistrationSnapshot, now: int) -> tuple[str, ...]:
    """Return lease_ids that must never be restored regardless of live state.

    This covers expired leases, released records, and duplicate listener claims
    against the same endpoint.  Matching live observations are handled by
    :func:`reconcile_registrations`.
    """
    now = _non_negative_now(now, "now")
    quarantined: list[str] = []
    seen: set[tuple[str, int]] = set()
    for lease_id, record in sorted(snapshot.registrations.items()):
        if record.lease.expiry <= now or record.status == "released":
            quarantined.append(lease_id)
            continue
        key = _endpoint_key(record)
        if key in seen:
            quarantined.append(lease_id)
            continue
        seen.add(key)
    return tuple(quarantined)


@dataclass(frozen=True)
class ReconcileResult:
    """Deterministic outcome of a restart reconciliation."""

    restored: tuple[str, ...] = ()
    quarantined: tuple[str, ...] = ()
    dropped_expired: tuple[str, ...] = ()
    retained_ready_at: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        groups: dict[str, set[str]] = {}
        for name in ("restored", "quarantined", "dropped_expired"):
            values = getattr(self, name)
            if not isinstance(values, tuple) or not all(isinstance(v, str) and v for v in values):
                raise ValueError(f"{name}: must be a tuple of non-empty strings")
            if len(set(values)) != len(values):
                raise ValueError(f"{name}: must not contain duplicate lease ids")
            groups[name] = set(values)
        if (
            groups["restored"] & groups["quarantined"]
            or groups["restored"] & groups["dropped_expired"]
            or groups["quarantined"] & groups["dropped_expired"]
        ):
            raise ValueError("reconciliation outcome groups must be disjoint")
        ready_at = dict(self.retained_ready_at)
        for lease_id, tick in ready_at.items():
            if not isinstance(lease_id, str) or not lease_id:
                raise ValueError("retained_ready_at: keys must be non-empty strings")
            _positive_int(tick, "retained_ready_at value")
        object.__setattr__(self, "retained_ready_at", MappingProxyType(ready_at))


def _process_identity(lease: ListenerLease) -> str:
    return f"{lease.service_id}:{lease.build_id}:{lease.instance_id}"


def reconcile_registrations(
    snapshot: RegistrationSnapshot,
    live_processes: Iterable[str],
    live_listeners: Iterable[ListenerLease | Mapping[str, Any]],
    now: int,
) -> ReconcileResult:
    """Return the deterministic quarantine/restore plan for a restart.

    A registration is restored only when it is unexpired, not released, its exact
    process is observed live, and its exact ``ListenerLease`` is observed live.
    Only the lowest-``lease_id`` owner of a duplicated loopback endpoint is
    restored, even when the colliding leases carry distinct identities.
    """
    now = _non_negative_now(now, "now")
    live_processes = {_non_empty(proc, "live process") for proc in live_processes}

    live_by_identity: set[str] = set()
    live_leases: set[bytes] = set()
    for listener in live_listeners:
        lease = listener if isinstance(listener, ListenerLease) else ListenerLease.from_dict(listener)
        live_by_identity.add(_process_identity(lease))
        live_leases.add(lease.to_json())

    restored: list[str] = []
    quarantined: list[str] = []
    dropped_expired: list[str] = []
    claimed: set[tuple[str, int]] = set()

    for lease_id, record in sorted(snapshot.registrations.items()):
        if record.lease.expiry <= now:
            dropped_expired.append(lease_id)
            continue
        if record.status == "released":
            quarantined.append(lease_id)
            continue
        identity = _process_identity(record.lease)
        lease_bytes = record.lease.to_json()
        if identity not in live_processes or identity not in live_by_identity or lease_bytes not in live_leases:
            quarantined.append(lease_id)
            continue
        endpoint_key = _endpoint_key(record)
        if endpoint_key in claimed:
            quarantined.append(lease_id)
            continue
        claimed.add(endpoint_key)
        restored.append(lease_id)

    return ReconcileResult(
        restored=tuple(restored),
        quarantined=tuple(quarantined),
        dropped_expired=tuple(dropped_expired),
        retained_ready_at={
            lease_id: record.ready_observed_at
            for lease_id, record in sorted(snapshot.registrations.items())
            if record.ready_observed_at is not None and record.lease.expiry > now
        },
    )


def restore_registrations(
    snapshot: RegistrationSnapshot,
    live_processes: Iterable[str],
    live_listeners: Iterable[ListenerLease | Mapping[str, Any]],
    now: int,
) -> tuple[InternalListenerAuthorityState, ReconcileResult]:
    """Deterministically rebuild authority state from a snapshot.

    Every restored registration is demoted to ``reserved`` with no ready
    evidence regardless of its persisted status, so persisted readiness is never
    trusted.  Duplicate listener claims for the same endpoint are dropped (only
    the lowest-``lease_id`` owner is restored), leaving them undiscoverable.
    """
    result = reconcile_registrations(snapshot, live_processes, live_listeners, now)
    records: dict[str, ListenerReservation] = {}
    for lease_id in result.restored:
        record = snapshot.registrations[lease_id]
        records[lease_id] = ListenerReservation(
            lease_id=lease_id,
            holder_id=record.holder_id,
            lease=record.lease,
            status="reserved",
            ready_evidence=None,
        )
    state = InternalListenerAuthorityState(reservations=records, generations={}, last_now=now)
    return state, result


__all__ = [
    "SNAPSHOT_SCHEMA_VERSION",
    "ReconcileResult",
    "RegistrationSnapshot",
    "SnapshotRegistration",
    "persist_snapshot_atomic",
    "quarantine_registrations",
    "reconcile_registrations",
    "restore_registrations",
    "snapshot_from_authority",
]
