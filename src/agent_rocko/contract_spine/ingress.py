"""Versioned ingress contracts for listener leases and capability registrations."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .identity import ALLOWED_SERVICE_IDS


LISTENER_LEASE_SCHEMA_VERSION = 1
CAPABILITY_REGISTRATION_SCHEMA_VERSION = 1
CAPABILITY_DISCOVERY_SCHEMA_VERSION = 1
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
_LISTENER_LEASE_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "capability_id",
    "generation",
    "expiry",
    "endpoint",
)


_GENERIC_REQUIRED_FIELDS = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "capability_id",
    "generation",
    "expiry",
    "endpoint",
)

_CAPABILITY_DISCOVERY_FIELDS = ("schema_version", "capabilities")
_CAPABILITY_AVAILABILITY_FIELDS = (
    "service_id",
    "capability_id",
    "available",
    "replica_count",
)


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


def _extract_fields(
    value: Any,
    message: str,
    expected_fields: tuple[str, ...],
    required_fields: tuple[str, ...],
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, Mapping):
        source = value
    elif hasattr(value, "as_dict") and callable(value.as_dict):
        source = value.as_dict()
    else:
        return None, (f"$: must be a {message}",)

    if any(not isinstance(name, str) for name in source):
        return None, ("$: object field names must be strings",)

    issues = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(source)
        if field not in expected_fields
    ) + tuple(
        f"$.{field}: is required"
        for field in required_fields
        if field not in source
    )
    if issues:
        return None, issues

    return {field: source[field] for field in expected_fields}, ()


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


def _validate_schema_version(value: Any, expected: int) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ("$.schema_version: must be an integer",)

    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ("$.schema_version: must be an integer",)
        value = int(value)

    if value != expected:
        return (f"$.schema_version: expected {expected}, got {value!r}",)
    return ()


def _validate_opaque_id(value: Any, path: str) -> tuple[str, ...]:
    if isinstance(value, str) and bool(value):
        return ()
    return (f"{path}: must be a non-empty string",)


def _validate_service_id(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and value in ALLOWED_SERVICE_IDS:
        return ()
    allowed = ", ".join(ALLOWED_SERVICE_IDS)
    return (f"$.service_id: must be one of {allowed}",)


def _validate_positive_integer(value: Any, path: str) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return (f"{path}: must be a positive integer",)
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return (f"{path}: must be a positive integer",)
        value = int(value)
    if value < 1:
        return (f"{path}: must be greater than 0",)
    return ()


def _validate_boolean(value: Any, path: str) -> tuple[str, ...]:
    if isinstance(value, bool):
        return ()
    return (f"{path}: must be a boolean",)


def _coerce_loopback_endpoint(value: Any) -> InternalListenerEndpoint | None:
    if isinstance(value, InternalListenerEndpoint):
        return value
    if isinstance(value, Mapping):
        issues = validate_listener_endpoint(value)
        if issues:
            return None
        return InternalListenerEndpoint(host=value["host"], port=value["port"])
    return None


@dataclass(frozen=True)
class InternalListenerEndpoint:
    """A strict loopback TCP endpoint for ingress contracts."""

    host: str
    port: int

    def __post_init__(self) -> None:
        _raise_for_issues(self._validate())

    def _validate(self) -> tuple[str, ...]:
        return (
            _validate_loopback_host(self.host)
            + _validate_endpoint_port(self.port)
        )

    def as_dict(self) -> dict[str, Any]:
        return {"host": self.host, "port": self.port}

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "InternalListenerEndpoint":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        if isinstance(payload, Mapping):
            issues = validate_listener_endpoint(payload)
        else:
            issues = ("$: endpoint must be an object",)
        if issues:
            raise ValueError("; ".join(issues))
        return cls(host=payload["host"], port=payload["port"])


@dataclass(frozen=True)
class ListenerLease:
    """A deterministic internal listener lease contract."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    capability_id: str
    generation: int
    expiry: int
    endpoint: InternalListenerEndpoint | Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.schema_version == LISTENER_LEASE_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))
        if self.generation is not None and self.expiration_is_float_like(self.generation):
            object.__setattr__(self, "generation", int(self.generation))
        if self.expiry is not None and self.expiration_is_float_like(self.expiry):
            object.__setattr__(self, "expiry", int(self.expiry))

        coerced = _coerce_loopback_endpoint(self.endpoint)
        if coerced is None:
            raise TypeError("$.endpoint: must be a loopback endpoint")
        object.__setattr__(self, "endpoint", coerced)
        issues = validate_internal_listener_lease(self)
        if issues:
            raise ValueError("; ".join(issues))

    @staticmethod
    def expiration_is_float_like(value: Any) -> bool:
        return isinstance(value, float) and math.isfinite(value) and value.is_integer()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "capability_id": self.capability_id,
            "generation": self.generation,
            "expiry": self.expiry,
            "endpoint": self.endpoint.as_dict(),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ListenerLease":
        issues = validate_internal_listener_lease(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, ListenerLease):
            return value
        if isinstance(value, Mapping):
            return cls(
                schema_version=value["schema_version"],
                service_id=value["service_id"],
                build_id=value["build_id"],
                instance_id=value["instance_id"],
                capability_id=value["capability_id"],
                generation=value["generation"],
                expiry=value["expiry"],
                endpoint=value["endpoint"],
            )
        raise TypeError("$: listener lease must be an object")

    @classmethod
    def from_json(cls, data: bytes | str) -> "ListenerLease":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_internal_listener_lease(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: listener lease must be a JSON object")
        return cls.from_dict(payload)


def validate_listener_endpoint(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for ingress loopback endpoints."""

    fields, issues = _extract_fields(
        value,
        "listener endpoint object",
        ("host", "port"),
        ("host", "port"),
    )
    if fields is None:
        return issues
    return (
        issues
        + _validate_loopback_host(fields["host"])
        + _validate_endpoint_port(fields["port"])
    )


def validate_internal_listener_lease(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for internal listener leases."""

    fields, issues = _extract_fields(
        value,
        "internal listener lease object",
        _LISTENER_LEASE_FIELDS,
        _LISTENER_LEASE_FIELDS,
    )
    if fields is None:
        return issues

    endpoint_issues = validate_listener_endpoint(fields["endpoint"])
    return (
        issues
        + _validate_schema_version(
            fields["schema_version"],
            LISTENER_LEASE_SCHEMA_VERSION,
        )
        + _validate_service_id(fields["service_id"])
        + _validate_opaque_id(fields["build_id"], "$.build_id")
        + _validate_opaque_id(fields["instance_id"], "$.instance_id")
        + _validate_opaque_id(fields["capability_id"], "$.capability_id")
        + _validate_positive_integer(fields["generation"], "$.generation")
        + _validate_positive_integer(fields["expiry"], "$.expiry")
        + _prefix_issues("$.endpoint.", endpoint_issues)
    )


InternalListenerLease = ListenerLease


def _validate_listener_registration_fields(
    value: Any,
    expected_fields: tuple[str, ...],
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    return _extract_fields(
        value,
        "capability registration object",
        expected_fields,
        expected_fields,
    )


@dataclass(frozen=True)
class CapabilityRegistration:
    """Versioned capability-registration payload."""

    schema_version: int
    service_id: str
    build_id: str
    instance_id: str
    capability_id: str
    generation: int
    expiry: int
    endpoint: InternalListenerEndpoint | Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.schema_version == CAPABILITY_REGISTRATION_SCHEMA_VERSION:
            object.__setattr__(self, "schema_version", int(self.schema_version))
        if self.generation is not None and ListenerLease.expiration_is_float_like(self.generation):
            object.__setattr__(self, "generation", int(self.generation))
        if self.expiry is not None and ListenerLease.expiration_is_float_like(self.expiry):
            object.__setattr__(self, "expiry", int(self.expiry))

        coerced = _coerce_loopback_endpoint(self.endpoint)
        if coerced is None:
            raise TypeError("$.endpoint: must be a loopback endpoint")
        object.__setattr__(self, "endpoint", coerced)
        issues = validate_capability_registration(self)
        if issues:
            raise ValueError("; ".join(issues))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "service_id": self.service_id,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "capability_id": self.capability_id,
            "generation": self.generation,
            "expiry": self.expiry,
            "endpoint": self.endpoint.as_dict(),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "CapabilityRegistration":
        issues = validate_capability_registration(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, CapabilityRegistration):
            return value
        if isinstance(value, Mapping):
            return cls(
                schema_version=value["schema_version"],
                service_id=value["service_id"],
                build_id=value["build_id"],
                instance_id=value["instance_id"],
                capability_id=value["capability_id"],
                generation=value["generation"],
                expiry=value["expiry"],
                endpoint=value["endpoint"],
            )
        raise TypeError("$: capability registration must be an object")

    @classmethod
    def from_json(cls, data: bytes | str) -> "CapabilityRegistration":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_capability_registration(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$: capability registration must be a JSON object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class CapabilityAvailability:
    """Public availability summary for one service/capability identity."""

    service_id: str
    capability_id: str
    available: bool
    replica_count: int

    def __post_init__(self) -> None:
        _raise_for_issues(validate_capability_availability(self))

    def as_dict(self) -> dict[str, Any]:
        return {
            "service_id": self.service_id,
            "capability_id": self.capability_id,
            "available": self.available,
            "replica_count": self.replica_count,
        }


@dataclass(frozen=True)
class CapabilityDiscovery:
    """Versioned, endpoint-free public capability discovery document."""

    schema_version: int
    capabilities: tuple[CapabilityAvailability, ...]

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, float) and self.schema_version.is_integer():
            object.__setattr__(self, "schema_version", int(self.schema_version))
        normalized = tuple(
            item if isinstance(item, CapabilityAvailability) else CapabilityAvailability(**item)
            for item in self.capabilities
        )
        object.__setattr__(self, "capabilities", normalized)
        _raise_for_issues(validate_capability_discovery(self))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capabilities": [item.as_dict() for item in self.capabilities],
        }

    def to_json(self) -> bytes:
        return json.dumps(self.as_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "CapabilityDiscovery":
        issues = validate_capability_discovery(value)
        if issues:
            raise ValueError("; ".join(issues))
        if isinstance(value, CapabilityDiscovery):
            return value
        return cls(value["schema_version"], tuple(value["capabilities"]))

    @classmethod
    def from_json(cls, data: bytes | str) -> "CapabilityDiscovery":
        return cls.from_dict(json.loads(data.decode("utf-8") if isinstance(data, bytes) else data))


def validate_capability_registration(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for capability registrations."""

    fields, issues = _validate_listener_registration_fields(
        value,
        _GENERIC_REQUIRED_FIELDS,
    )
    if fields is None:
        return issues

    endpoint_issues = validate_listener_endpoint(fields["endpoint"])
    return (
        issues
        + _validate_schema_version(
            fields["schema_version"],
            CAPABILITY_REGISTRATION_SCHEMA_VERSION,
        )
        + _validate_service_id(fields["service_id"])
        + _validate_opaque_id(fields["build_id"], "$.build_id")
        + _validate_opaque_id(fields["instance_id"], "$.instance_id")
        + _validate_opaque_id(fields["capability_id"], "$.capability_id")
        + _validate_positive_integer(fields["generation"], "$.generation")
        + _validate_positive_integer(fields["expiry"], "$.expiry")
        + _prefix_issues("$.endpoint.", endpoint_issues)
    )


def validate_capability_availability(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for public capability entries."""

    fields, issues = _extract_fields(
        value,
        "capability availability object",
        _CAPABILITY_AVAILABILITY_FIELDS,
        _CAPABILITY_AVAILABILITY_FIELDS,
    )
    if fields is None:
        return issues
    available_issues = _validate_boolean(fields["available"], "$.available")
    replica_issues = _validate_positive_integer(fields["replica_count"], "$.replica_count")
    cross_issues: tuple[str, ...] = ()
    if not available_issues and not replica_issues:
        count = int(fields["replica_count"])
        if not fields["available"] and count != 0:
            cross_issues = ("$.replica_count: must be 0 when unavailable",)
        elif fields["available"] and count <= 0:
            cross_issues = ("$.replica_count: must be greater than 0 when available",)
    return (
        issues
        + _validate_service_id(fields["service_id"])
        + _validate_opaque_id(fields["capability_id"], "$.capability_id")
        + available_issues
        + replica_issues
        + cross_issues
    )


def validate_capability_discovery(value: Any) -> tuple[str, ...]:
    """Return deterministic validation messages for discovery documents."""

    fields, issues = _extract_fields(
        value,
        "capability discovery object",
        _CAPABILITY_DISCOVERY_FIELDS,
        _CAPABILITY_DISCOVERY_FIELDS,
    )
    if fields is None:
        return issues
    capabilities = fields["capabilities"]
    if not isinstance(capabilities, (list, tuple)):
        return issues + ("$.capabilities: must be an array",)
    entry_issues = tuple(
        issue
        for index, entry in enumerate(capabilities)
        for issue in _prefix_issues(f"$.capabilities[{index}].", validate_capability_availability(entry))
    )
    identities = [
        (entry.get("service_id"), entry.get("capability_id"))
        for entry in capabilities
        if isinstance(entry, Mapping)
    ]
    ordering_issue = ()
    if not entry_issues and identities != sorted(identities):
        ordering_issue = ("$.capabilities: must be ordered by service_id and capability_id",)
    if not entry_issues and len(set(identities)) != len(identities):
        ordering_issue += ("$.capabilities: entries must have unique service_id and capability_id",)
    return issues + _validate_schema_version(fields["schema_version"], CAPABILITY_DISCOVERY_SCHEMA_VERSION) + entry_issues + ordering_issue


validate_listener_lease = validate_internal_listener_lease


def _validate_loopback_host(value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and value in LOOPBACK_HOSTS:
        return ()
    return ("$.host: must be one of 127.0.0.1, localhost, ::1",)


def _validate_endpoint_port(value: Any) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ("$.port: must be an integer",)
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return ("$.port: must be an integer",)
        value = int(value)
    if value < 1:
        return ("$.port: must be greater than 0",)
    if value > 65535:
        return ("$.port: must be less than or equal to 65535",)
    return ()


__all__ = [
    "CAPABILITY_REGISTRATION_SCHEMA_VERSION",
    "CAPABILITY_DISCOVERY_SCHEMA_VERSION",
    "CapabilityAvailability",
    "CapabilityDiscovery",
    "CapabilityRegistration",
    "LISTENER_LEASE_SCHEMA_VERSION",
    "ListenerLease",
    "InternalListenerLease",
    "validate_capability_registration",
    "validate_capability_availability",
    "validate_capability_discovery",
    "validate_internal_listener_lease",
    "validate_listener_lease",
    "validate_listener_endpoint",
]
