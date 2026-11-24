"""Local-first stable ingress facade over the listener and route authorities."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .capability_directory import project_capability_discovery
from .contract_spine.ingress import (
    CapabilityDiscovery,
    InternalListenerEndpoint,
    ListenerLease,
)
from .ingress_route_planner import IngressRouteOutcome, plan_ingress_route
from .internal_listener_authority import (
    InternalListenerAuthorityState,
    ReadyEvidence,
    commit_listener,
    release_listener,
    renew_listener,
    reserve_listener,
)
from .internal_registration_store import (
    ReconcileResult,
    RegistrationSnapshot,
    restore_registrations,
    snapshot_from_authority,
)


SHARED_INGRESS_SCHEMA_VERSION = 2
_LEGACY_SHARED_INGRESS_SCHEMA_VERSION = 1
MAX_SHARED_INGRESS_REGISTRATIONS = 1_024
MAX_SHARED_INGRESS_REGISTRY_BYTES = 1_048_576
_GATEWAY_ID_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_V1_CHECKPOINT_FIELDS = (
    "schema_version",
    "gateway_id",
    "endpoint",
    "revision",
    "registry",
    "last_reconcile",
)
_V2_CHECKPOINT_FIELDS = (
    "schema_version",
    "gateway_id",
    "endpoint",
    "revision",
    "authority",
    "last_reconcile",
)


def _generation_floors(value: Any) -> dict[tuple[str, str, str], int]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("authority.generations must be an array")
    floors: dict[tuple[str, str, str], int] = {}
    for entry in value:
        if not isinstance(entry, Mapping) or set(entry) != {
            "service_id", "instance_id", "capability_id", "generation"
        }:
            raise ValueError("authority.generations entries have unsupported fields")
        key = (entry["service_id"], entry["instance_id"], entry["capability_id"])
        if not all(isinstance(part, str) and part for part in key):
            raise ValueError("authority generation identities must be nonempty strings")
        generation = entry["generation"]
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
            raise ValueError("authority generation must be a positive integer")
        if key in floors:
            raise ValueError("authority.generations contains duplicate identities")
        floors[key] = generation
    return floors


def _authority_dict(
    registry: RegistrationSnapshot,
    generations: Mapping[tuple[str, str, str], int],
) -> dict[str, Any]:
    return {
        "last_now": registry.last_now,
        "reservations": list(registry.as_dict()["registrations"]),
        "generations": [
            {
                "service_id": service_id,
            "instance_id": instance_id,
            "capability_id": capability_id,
                "generation": generation,
            }
            for (service_id, instance_id, capability_id), generation in sorted(generations.items())
        ],
    }


def _authority_from_dict(value: Any) -> tuple[RegistrationSnapshot, dict[tuple[str, str, str], int]]:
    if not isinstance(value, Mapping) or set(value) != {
        "last_now", "reservations", "generations"
    }:
        raise ValueError("authority has unsupported or missing fields")
    registry = RegistrationSnapshot.from_bytes(
        json.dumps(
            {
                "schema_version": 1,
                "last_now": value["last_now"],
                "registrations": value["reservations"],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    floors = _generation_floors(value["generations"])
    # A complete authority checkpoint cannot advertise a floor lower than an
    # extant reservation's generation.
    for record in registry.registrations.values():
        key = (record.lease.service_id, record.lease.instance_id, record.lease.capability_id)
        floor = floors.get(key)
        if floor is None or floor < record.lease.generation:
            raise ValueError(
                "authority generation floor must be at least the retained "
                "reservation generation"
            )
    return registry, floors


def _nonempty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a nonempty string")
    return value


def _gateway_id(value: Any) -> str:
    normalized = _nonempty(value, "gateway_id")
    if not _GATEWAY_ID_PATTERN.fullmatch(normalized):
        raise ValueError(f"gateway_id must match {_GATEWAY_ID_PATTERN.pattern}")
    return normalized


def _revision(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("revision must be a nonnegative integer")
    return value


def _endpoint(
    value: InternalListenerEndpoint | Mapping[str, Any],
) -> InternalListenerEndpoint:
    if isinstance(value, InternalListenerEndpoint):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("endpoint must be a loopback endpoint")
    if set(value) != {"host", "port"}:
        raise ValueError("endpoint must contain exactly host and port")
    return InternalListenerEndpoint(host=value.get("host"), port=value.get("port"))


def _reconcile_dict(value: ReconcileResult | None) -> dict[str, Any] | None:
    if value is None:
        return None
    return {
        "restored": list(value.restored),
        "quarantined": list(value.quarantined),
        "dropped_expired": list(value.dropped_expired),
        "retained_ready_at": dict(value.retained_ready_at),
    }


def _reconcile(value: Any) -> ReconcileResult | None:
    if value is None or isinstance(value, ReconcileResult):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("last_reconcile must be an object or null")
    expected = {
        "restored",
        "quarantined",
        "dropped_expired",
        "retained_ready_at",
    }
    if set(value) != expected:
        raise ValueError("last_reconcile has unsupported or missing fields")
    sequence_fields = ("restored", "quarantined", "dropped_expired")
    for field in sequence_fields:
        if not isinstance(value[field], (list, tuple)):
            raise ValueError(f"last_reconcile.{field} must be an array")
    if not isinstance(value["retained_ready_at"], Mapping):
        raise ValueError("last_reconcile.retained_ready_at must be an object")
    return ReconcileResult(
        restored=tuple(value["restored"]),
        quarantined=tuple(value["quarantined"]),
        dropped_expired=tuple(value["dropped_expired"]),
        retained_ready_at=value["retained_ready_at"],
    )


@dataclass(frozen=True)
class SharedIngressCheckpoint:
    """Canonical persisted gateway configuration and backend registry."""

    schema_version: int
    gateway_id: str
    endpoint: InternalListenerEndpoint
    revision: int
    registry: RegistrationSnapshot
    last_reconcile: ReconcileResult | None = None
    generation_floors: Mapping[tuple[str, str, str], int] | None = None

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version not in {
                _LEGACY_SHARED_INGRESS_SCHEMA_VERSION,
                SHARED_INGRESS_SCHEMA_VERSION,
            }
        ):
            raise ValueError(
                "schema_version must be a supported shared-ingress version"
            )
        object.__setattr__(self, "gateway_id", _gateway_id(self.gateway_id))
        object.__setattr__(self, "endpoint", _endpoint(self.endpoint))
        object.__setattr__(self, "revision", _revision(self.revision))
        if not isinstance(self.registry, RegistrationSnapshot):
            raise TypeError("registry must be a RegistrationSnapshot")
        if len(self.registry.registrations) > MAX_SHARED_INGRESS_REGISTRATIONS:
            raise ValueError("registry exceeds the shared-ingress registration limit")
        if len(self.registry.to_bytes()) > MAX_SHARED_INGRESS_REGISTRY_BYTES:
            raise ValueError("registry exceeds the shared-ingress byte limit")
        object.__setattr__(self, "last_reconcile", _reconcile(self.last_reconcile))
        floors = dict(self.generation_floors or {})
        for record in self.registry.registrations.values():
            key = (record.lease.service_id, record.lease.instance_id, record.lease.capability_id)
            floors[key] = max(floors.get(key, 0), record.lease.generation)
        # Re-use the strict authority codec validation for the normalised map.
        object.__setattr__(self, "generation_floors", _generation_floors(_authority_dict(self.registry, floors)["generations"]))
        for record in self.registry.registrations.values():
            if record.lease.endpoint.port == self.endpoint.port:
                raise ValueError("backend registration collides with stable ingress port")

    def as_dict(self) -> dict[str, Any]:
        if self.schema_version == _LEGACY_SHARED_INGRESS_SCHEMA_VERSION:
            return {
                "schema_version": self.schema_version,
                "gateway_id": self.gateway_id,
                "endpoint": self.endpoint.as_dict(),
                "revision": self.revision,
                "registry": self.registry.as_dict(),
                "last_reconcile": _reconcile_dict(self.last_reconcile),
            }
        return {
            "schema_version": self.schema_version,
            "gateway_id": self.gateway_id,
            "endpoint": self.endpoint.as_dict(),
            "revision": self.revision,
            "authority": _authority_dict(self.registry, self.generation_floors),
            "last_reconcile": _reconcile_dict(self.last_reconcile),
        }

    def to_bytes(self) -> bytes:
        # Version 1 remains a read-only compatibility format.  A parsed legacy
        # checkpoint can be retained in memory, but any subsequent write must
        # establish the complete v2 authority envelope (including the
        # generation floors reconstructed in ``__post_init__``).
        payload = self.as_dict()
        if self.schema_version == _LEGACY_SHARED_INGRESS_SCHEMA_VERSION:
            payload = {
                "schema_version": SHARED_INGRESS_SCHEMA_VERSION,
                "gateway_id": self.gateway_id,
                "endpoint": self.endpoint.as_dict(),
                "revision": self.revision,
                "authority": _authority_dict(self.registry, self.generation_floors),
                "last_reconcile": _reconcile_dict(self.last_reconcile),
            }
        return json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "SharedIngressCheckpoint":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("shared ingress checkpoint must be an object")
        version = value.get("schema_version")
        fields = _V1_CHECKPOINT_FIELDS if version == _LEGACY_SHARED_INGRESS_SCHEMA_VERSION else _V2_CHECKPOINT_FIELDS
        unknown = tuple(sorted(key for key in value if key not in fields))
        missing = tuple(key for key in fields if key not in value)
        if unknown or missing:
            issues = [f"unexpected field {key!r}" for key in unknown]
            issues.extend(f"missing field {key!r}" for key in missing)
            raise ValueError("; ".join(issues))
        if version == _LEGACY_SHARED_INGRESS_SCHEMA_VERSION:
            registry = value["registry"]
            normalized_registry = registry if isinstance(registry, RegistrationSnapshot) else RegistrationSnapshot.from_bytes(json.dumps(registry, ensure_ascii=False, separators=(",", ":")))
            floors = None
        elif version == SHARED_INGRESS_SCHEMA_VERSION:
            normalized_registry, floors = _authority_from_dict(value["authority"])
        else:
            raise ValueError("unsupported shared-ingress checkpoint schema_version")
        return cls(
            schema_version=value["schema_version"],
            gateway_id=value["gateway_id"],
            endpoint=_endpoint(value["endpoint"]),
            revision=value["revision"],
            registry=normalized_registry,
            last_reconcile=_reconcile(value["last_reconcile"]),
            generation_floors=floors,
        )

    @classmethod
    def from_bytes(cls, value: bytes | str) -> "SharedIngressCheckpoint":
        return cls.from_dict(
            loads_bounded_json(
                value,
                max_bytes=MAX_SHARED_INGRESS_REGISTRY_BYTES,
            )
        )


def _fsync_directory(directory: Path) -> None:
    if sys.platform == "win32":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class SharedIngressGateway:
    """One stable local address backed by independently managed listeners."""

    checkpoint_path: Path
    gateway_id: str
    endpoint: InternalListenerEndpoint
    authority: InternalListenerAuthorityState
    revision: int = 0
    last_reconcile: ReconcileResult | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "checkpoint_path", Path(self.checkpoint_path))
        object.__setattr__(self, "gateway_id", _gateway_id(self.gateway_id))
        object.__setattr__(self, "endpoint", _endpoint(self.endpoint))
        object.__setattr__(self, "revision", _revision(self.revision))
        if not isinstance(self.authority, InternalListenerAuthorityState):
            raise TypeError("authority must be an InternalListenerAuthorityState")
        if len(self.authority.reservations) > MAX_SHARED_INGRESS_REGISTRATIONS:
            raise ValueError("authority exceeds the shared-ingress registration limit")
        object.__setattr__(self, "last_reconcile", _reconcile(self.last_reconcile))
        for reservation in self.authority.reservations.values():
            if reservation.lease.endpoint.port == self.endpoint.port:
                raise ValueError("backend listener collides with stable ingress port")

    @classmethod
    def create(
        cls,
        checkpoint_path: str | Path,
        *,
        gateway_id: str,
        endpoint: InternalListenerEndpoint | Mapping[str, Any],
    ) -> "SharedIngressGateway":
        gateway = cls(
            Path(checkpoint_path),
            gateway_id,
            _endpoint(endpoint),
            InternalListenerAuthorityState(),
        )
        gateway._persist()
        return gateway

    @classmethod
    def recover_after_restart(
        cls,
        checkpoint_path: str | Path,
        *,
        live_processes: Iterable[str],
        live_listeners: Iterable[ListenerLease | Mapping[str, Any]],
        now: int,
    ) -> "SharedIngressGateway":
        target = Path(checkpoint_path)
        try:
            checkpoint = SharedIngressCheckpoint.from_bytes(
                read_bounded_bytes(
                    target,
                    max_bytes=MAX_SHARED_INGRESS_REGISTRY_BYTES,
                )
            )
        except OSError as exc:
            raise ValueError(f"checkpoint cannot be read: {target}") from exc
        authority, result = restore_registrations(
            checkpoint.registry, live_processes, live_listeners, now
        )
        authority = InternalListenerAuthorityState(
            reservations=authority.reservations,
            generations=checkpoint.generation_floors,
            last_now=max(now, checkpoint.registry.last_now),
        )
        gateway = cls(
            target,
            checkpoint.gateway_id,
            checkpoint.endpoint,
            authority,
            checkpoint.revision + 1,
            result,
        )
        gateway._persist()
        return gateway

    def _replace(
        self,
        authority: InternalListenerAuthorityState,
        *,
        last_reconcile: ReconcileResult | None | object = ...,
    ) -> "SharedIngressGateway":
        gateway = type(self)(
            self.checkpoint_path,
            self.gateway_id,
            self.endpoint,
            authority,
            self.revision + 1,
            self.last_reconcile if last_reconcile is ... else last_reconcile,
        )
        gateway._persist()
        return gateway

    def reserve_backend(
        self,
        *,
        lease_id: str,
        holder_id: str,
        lease: ListenerLease | Mapping[str, Any],
        now: int,
    ) -> "SharedIngressGateway":
        normalized = (
            lease if isinstance(lease, ListenerLease) else ListenerLease.from_dict(lease)
        )
        if normalized.endpoint.port == self.endpoint.port:
            raise ValueError("backend listener collides with stable ingress port")
        outcome, authority = reserve_listener(
            self.authority, lease_id, holder_id, normalized, now
        )
        if not outcome.accepted:
            raise ValueError(f"listener reservation rejected: {outcome.reason}")
        if authority is self.authority:
            return self
        return self._replace(authority)

    def renew_backend(
        self,
        *,
        lease_id: str,
        holder_id: str,
        expiry: int,
        now: int,
    ) -> "SharedIngressGateway":
        outcome, authority = renew_listener(
            self.authority, lease_id, holder_id, expiry, now
        )
        if not outcome.accepted:
            raise ValueError(f"listener renewal rejected: {outcome.reason}")
        if authority is self.authority:
            return self
        return self._replace(authority)

    def commit_backend(
        self,
        *,
        lease_id: str,
        holder_id: str,
        evidence: ReadyEvidence,
        now: int,
    ) -> "SharedIngressGateway":
        outcome, authority = commit_listener(
            self.authority, lease_id, holder_id, evidence, now
        )
        if not outcome.accepted:
            raise ValueError(f"listener commit rejected: {outcome.reason}")
        if authority is self.authority:
            return self
        return self._replace(authority)

    def release_backend(
        self, *, lease_id: str, holder_id: str, now: int
    ) -> "SharedIngressGateway":
        outcome, authority = release_listener(
            self.authority, lease_id, holder_id, now
        )
        if not outcome.accepted:
            raise ValueError(f"listener release rejected: {outcome.reason}")
        if authority is self.authority:
            return self
        return self._replace(authority)

    def discovery(self, *, now: int) -> CapabilityDiscovery:
        return project_capability_discovery(self.authority, now)

    def route(
        self,
        *,
        service_id: str,
        capability_id: str,
        now: int,
        selection_key: str,
    ) -> IngressRouteOutcome:
        return plan_ingress_route(
            self.authority, service_id, capability_id, now, selection_key
        )

    def checkpoint(self) -> SharedIngressCheckpoint:
        registry = snapshot_from_authority(
            self.authority, self.authority.last_now
        )
        return SharedIngressCheckpoint(
            schema_version=SHARED_INGRESS_SCHEMA_VERSION,
            gateway_id=self.gateway_id,
            endpoint=self.endpoint,
            revision=self.revision,
            registry=registry,
            last_reconcile=self.last_reconcile,
            generation_floors=self.authority.generations,
        )

    def _persist(self) -> None:
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        encoded = self.checkpoint().to_bytes()
        with NamedTemporaryFile(
            mode="wb",
            dir=self.checkpoint_path.parent,
            prefix=f".{self.checkpoint_path.name}.",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.replace(temporary, self.checkpoint_path)
            _fsync_directory(self.checkpoint_path.parent)
        finally:
            if temporary.exists():
                temporary.unlink()


__all__ = [
    "MAX_SHARED_INGRESS_REGISTRATIONS",
    "MAX_SHARED_INGRESS_REGISTRY_BYTES",
    "SHARED_INGRESS_SCHEMA_VERSION",
    "SharedIngressCheckpoint",
    "SharedIngressGateway",
]
