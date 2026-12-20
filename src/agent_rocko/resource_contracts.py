"""Pure typed contracts for resource admission and reservation payloads."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


_RESOURCE_VECTOR_FIELDS = (
    "cpu_millicores",
    "ram_bytes",
    "process_slots",
    "io_read_bytes_per_second",
    "io_write_bytes_per_second",
    "vram_bytes_by_device",
    "network_receive_bytes_per_second",
    "network_send_bytes_per_second",
    "provider_slots_by_provider",
)
_RESOURCE_SCALAR_FIELDS = (
    "cpu_millicores",
    "ram_bytes",
    "process_slots",
    "io_read_bytes_per_second",
    "io_write_bytes_per_second",
    "network_receive_bytes_per_second",
    "network_send_bytes_per_second",
)
_RESOURCE_BUDGET_FIELDS = (
    "total",
    "interactive_reserve",
    "recovery_reserve",
)
_ADMISSION_CLASS_FIELDS = ("name",)
_RESERVATION_REQUEST_FIELDS = ("request_id", "admission_class", "requested")
_RESERVATION_RECORD_FIELDS = (
    "record_id",
    "request_id",
    "admission_class",
    "reserved",
)
_ADMISSION_DECISION_FIELDS = (
    "request_id",
    "admission_class",
    "admitted",
)
_ADMISSION_DECISION_FIELDS_WITH_OPTIONAL = (
    "request_id",
    "admission_class",
    "admitted",
    "reason",
    "record",
)
_OBSERVATION_FIELDS = (
    "observation_id",
    "observation_time",
    "sequence_number",
    "caller_provenance",
    "resources_observed",
)
_PRESSURE_ASSESSMENT_FIELDS = (
    "assessment_id",
    "observation_id",
    "per_dimension_usage",
    "committed_reserved_usage",
    "effective_usage",
    "budget_ceiling",
    "headroom",
    "pressure_state",
    "diagnostics",
    "per_device_vram",
)


@dataclass(frozen=True)
class ResourceVector:
    """Deterministic resource quantities for one workload request."""

    cpu_millicores: int
    ram_bytes: int
    process_slots: int
    io_read_bytes_per_second: int
    io_write_bytes_per_second: int
    vram_bytes_by_device: dict[str, int]
    network_receive_bytes_per_second: int = 0
    network_send_bytes_per_second: int = 0
    provider_slots_by_provider: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        issues = validate_resource_vector(self)
        _raise_for_issues(issues)
        object.__setattr__(
            self,
            "vram_bytes_by_device",
            MappingProxyType(dict(self.vram_bytes_by_device)),
        )
        object.__setattr__(
            self,
            "provider_slots_by_provider",
            MappingProxyType(dict(self.provider_slots_by_provider)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "cpu_millicores": self.cpu_millicores,
            "ram_bytes": self.ram_bytes,
            "process_slots": self.process_slots,
            "io_read_bytes_per_second": self.io_read_bytes_per_second,
            "io_write_bytes_per_second": self.io_write_bytes_per_second,
            "vram_bytes_by_device": dict(self.vram_bytes_by_device),
            "network_receive_bytes_per_second": self.network_receive_bytes_per_second,
            "network_send_bytes_per_second": self.network_send_bytes_per_second,
            "provider_slots_by_provider": dict(self.provider_slots_by_provider),
        }

    def to_json(self) -> bytes:
        """Return canonical JSON bytes for the resource vector."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceVector":
        """Build a ResourceVector from a validated mapping."""

        issues = validate_resource_vector(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.resource_vector: must be an object")
        return cls(
            cpu_millicores=value["cpu_millicores"],
            ram_bytes=value["ram_bytes"],
            process_slots=value["process_slots"],
            io_read_bytes_per_second=value["io_read_bytes_per_second"],
            io_write_bytes_per_second=value["io_write_bytes_per_second"],
            vram_bytes_by_device=dict(value["vram_bytes_by_device"]),
            network_receive_bytes_per_second=value[
                "network_receive_bytes_per_second"
            ],
            network_send_bytes_per_second=value["network_send_bytes_per_second"],
            provider_slots_by_provider=dict(value["provider_slots_by_provider"]),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ResourceVector":
        """Reconstruct a ResourceVector from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_resource_vector(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.resource_vector: must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class ResourceBudget:
    """Resource totals plus policy reserve buckets."""

    total: ResourceVector
    interactive_reserve: ResourceVector
    recovery_reserve: ResourceVector

    def __post_init__(self) -> None:
        issues = validate_resource_budget(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total.as_dict(),
            "interactive_reserve": self.interactive_reserve.as_dict(),
            "recovery_reserve": self.recovery_reserve.as_dict(),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceBudget":
        issues = validate_resource_budget(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.resource_budget: must be an object")
        return cls(
            total=(
                value["total"]
                if isinstance(value["total"], ResourceVector)
                else ResourceVector.from_dict(value["total"])
            ),
            interactive_reserve=(
                value["interactive_reserve"]
                if isinstance(value["interactive_reserve"], ResourceVector)
                else ResourceVector.from_dict(value["interactive_reserve"])
            ),
            recovery_reserve=(
                value["recovery_reserve"]
                if isinstance(value["recovery_reserve"], ResourceVector)
                else ResourceVector.from_dict(value["recovery_reserve"])
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ResourceBudget":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_resource_budget(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.resource_budget: must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class AdmissionClass:
    """Named admission class used by resource scheduling."""

    name: str

    def __post_init__(self) -> None:
        issues = validate_admission_class(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name}

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "AdmissionClass":
        issues = validate_admission_class(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.admission_class: must be an object")
        return cls(name=value["name"])

    @classmethod
    def from_json(cls, data: bytes | str) -> "AdmissionClass":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_admission_class(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.admission_class: must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class ReservationRequest:
    """A request for admission to reserve concrete resources."""

    request_id: str
    admission_class: AdmissionClass
    requested: ResourceVector

    def __post_init__(self) -> None:
        issues = validate_reservation_request(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "admission_class": self.admission_class.as_dict(),
            "requested": self.requested.as_dict(),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ReservationRequest":
        issues = validate_reservation_request(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.reservation_request: must be an object")
        return cls(
            request_id=value["request_id"],
            admission_class=(
                value["admission_class"]
                if isinstance(value["admission_class"], AdmissionClass)
                else AdmissionClass.from_dict(value["admission_class"])
            ),
            requested=(
                value["requested"]
                if isinstance(value["requested"], ResourceVector)
                else ResourceVector.from_dict(value["requested"])
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ReservationRequest":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_reservation_request(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.reservation_request: must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class ReservationRecord:
    """A persisted reservation entry tied to a request."""

    record_id: str
    request_id: str
    admission_class: AdmissionClass
    reserved: ResourceVector

    def __post_init__(self) -> None:
        issues = validate_reservation_record(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "request_id": self.request_id,
            "admission_class": self.admission_class.as_dict(),
            "reserved": self.reserved.as_dict(),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ReservationRecord":
        issues = validate_reservation_record(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.reservation_record: must be an object")
        return cls(
            record_id=value["record_id"],
            request_id=value["request_id"],
            admission_class=(
                value["admission_class"]
                if isinstance(value["admission_class"], AdmissionClass)
                else AdmissionClass.from_dict(value["admission_class"])
            ),
            reserved=(
                value["reserved"]
                if isinstance(value["reserved"], ResourceVector)
                else ResourceVector.from_dict(value["reserved"])
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ReservationRecord":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_reservation_record(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.reservation_record: must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class AdmissionDecision:
    """Final admission decision payload."""

    request_id: str
    admission_class: AdmissionClass
    admitted: bool
    reason: str | None = None
    record: ReservationRecord | None = None

    def __post_init__(self) -> None:
        issues = validate_admission_decision(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "request_id": self.request_id,
            "admission_class": self.admission_class.as_dict(),
            "admitted": self.admitted,
        }
        if self.reason is not None:
            payload["reason"] = self.reason
        if self.record is not None:
            payload["record"] = self.record.as_dict()
        return payload

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "AdmissionDecision":
        issues = validate_admission_decision(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.admission_decision: must be an object")
        return cls(
            request_id=value["request_id"],
            admission_class=(
                value["admission_class"]
                if isinstance(value["admission_class"], AdmissionClass)
                else AdmissionClass.from_dict(value["admission_class"])
            ),
            admitted=value["admitted"],
            reason=value.get("reason"),
            record=(
                None
                if value.get("record") is None
                else (
                    value["record"]
                    if isinstance(value["record"], ReservationRecord)
                    else ReservationRecord.from_dict(value["record"])
                )
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "AdmissionDecision":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_admission_decision(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.admission_decision: must be an object")
        return cls.from_dict(payload)


def validate_resource_vector(value: Any) -> tuple[str, ...]:
    """Validate all resource vector fields."""

    fields, issues = _extract_fields(
        value, "resource vector", _RESOURCE_VECTOR_FIELDS, _RESOURCE_VECTOR_FIELDS
    )
    if fields is None:
        return issues

    issues = issues + (
        _validate_non_negative_integer(fields["cpu_millicores"], "$.cpu_millicores")
        + _validate_non_negative_integer(fields["ram_bytes"], "$.ram_bytes")
        + _validate_non_negative_integer(
            fields["process_slots"], "$.process_slots"
        )
        + _validate_non_negative_integer(
            fields["io_read_bytes_per_second"],
            "$.io_read_bytes_per_second",
        )
        + _validate_non_negative_integer(
            fields["io_write_bytes_per_second"],
            "$.io_write_bytes_per_second",
        )
        + _validate_vram_bytes_by_device(
            fields["vram_bytes_by_device"], "$.vram_bytes_by_device"
        )
        + _validate_non_negative_integer(
            fields["network_receive_bytes_per_second"],
            "$.network_receive_bytes_per_second",
        )
        + _validate_non_negative_integer(
            fields["network_send_bytes_per_second"],
            "$.network_send_bytes_per_second",
        )
        + _validate_provider_slots(
            fields["provider_slots_by_provider"],
            "$.provider_slots_by_provider",
        )
    )
    return issues


def validate_resource_budget(value: Any) -> tuple[str, ...]:
    """Validate resource budget consistency."""

    fields, issues = _extract_fields(
        value, "resource budget", _RESOURCE_BUDGET_FIELDS, _RESOURCE_BUDGET_FIELDS
    )
    if fields is None:
        return issues

    total_value = fields["total"]
    interactive_value = fields["interactive_reserve"]
    recovery_value = fields["recovery_reserve"]

    total_issues = _prefix_issues("$.total.", validate_resource_vector(total_value))
    interactive_issues = _prefix_issues(
        "$.interactive_reserve.", validate_resource_vector(interactive_value)
    )
    recovery_issues = _prefix_issues(
        "$.recovery_reserve.", validate_resource_vector(recovery_value)
    )
    issues = issues + total_issues + interactive_issues + recovery_issues

    if total_issues or interactive_issues or recovery_issues:
        return issues

    total = total_value.as_dict() if isinstance(total_value, ResourceVector) else total_value
    interactive = (
        interactive_value.as_dict()
        if isinstance(interactive_value, ResourceVector)
        else interactive_value
    )
    recovery = (
        recovery_value.as_dict()
        if isinstance(recovery_value, ResourceVector)
        else recovery_value
    )
    issues = issues + _validate_budget_reserve_limits(total, interactive, recovery)
    return issues


def validate_admission_class(value: Any) -> tuple[str, ...]:
    """Validate an admission class object."""

    fields, issues = _extract_fields(
        value,
        "admission class",
        _ADMISSION_CLASS_FIELDS,
        _ADMISSION_CLASS_FIELDS,
    )
    if fields is None:
        return issues
    return issues + _validate_non_empty_string(fields["name"], "$.name")


def validate_reservation_request(value: Any) -> tuple[str, ...]:
    """Validate reservation request payload."""

    fields, issues = _extract_fields(
        value,
        "reservation request",
        _RESERVATION_REQUEST_FIELDS,
        _RESERVATION_REQUEST_FIELDS,
    )
    if fields is None:
        return issues

    issues = issues + _validate_non_empty_string(
        fields["request_id"],
        "$.request_id",
    )
    issues = issues + _prefix_issues(
        "$.admission_class.", validate_admission_class(fields["admission_class"])
    )
    issues = issues + _prefix_issues(
        "$.requested.", validate_resource_vector(fields["requested"])
    )
    return issues


def validate_reservation_record(value: Any) -> tuple[str, ...]:
    """Validate reservation record payload."""

    fields, issues = _extract_fields(
        value,
        "reservation record",
        _RESERVATION_RECORD_FIELDS,
        _RESERVATION_RECORD_FIELDS,
    )
    if fields is None:
        return issues

    issues = issues + _validate_non_empty_string(
        fields["record_id"], "$.record_id"
    )
    issues = issues + _validate_non_empty_string(
        fields["request_id"], "$.request_id"
    )
    issues = issues + _prefix_issues(
        "$.admission_class.", validate_admission_class(fields["admission_class"])
    )
    issues = issues + _prefix_issues(
        "$.reserved.", validate_resource_vector(fields["reserved"])
    )
    return issues


def validate_admission_decision(value: Any) -> tuple[str, ...]:
    """Validate admission decision payload."""

    fields, issues = _extract_fields(
        value,
        "admission decision",
        _ADMISSION_DECISION_FIELDS_WITH_OPTIONAL,
        _ADMISSION_DECISION_FIELDS,
    )
    if fields is None:
        return issues

    issues = issues + _validate_non_empty_string(fields["request_id"], "$.request_id")
    issues = issues + _prefix_issues(
        "$.admission_class.", validate_admission_class(fields["admission_class"])
    )
    if isinstance(fields["admitted"], bool):
        pass
    else:
        issues = issues + ("$.admitted: must be a boolean",)

    if fields["reason"] is not None:
        if not (isinstance(fields["reason"], str) and bool(fields["reason"])):
            issues = issues + ("$.reason: must be a non-empty string",)

    if "record" in fields and fields["record"] is not None:
        issues = issues + _prefix_issues(
            "$.record.",
            validate_reservation_record(fields["record"]),
        )

    return issues


@dataclass(frozen=True)
class ResourceObservation:
    """Immutable caller-supplied observation of resource usage."""

    observation_id: str
    observation_time: str
    sequence_number: int
    caller_provenance: str
    resources_observed: ResourceVector

    def __post_init__(self) -> None:
        issues = validate_resource_observation(self)
        _raise_for_issues(issues)

    def as_dict(self) -> dict[str, Any]:
        return {
            "observation_id": self.observation_id,
            "observation_time": self.observation_time,
            "sequence_number": self.sequence_number,
            "caller_provenance": self.caller_provenance,
            "resources_observed": self.resources_observed.as_dict(),
        }

    def to_json(self) -> bytes:
        """Return canonical JSON bytes for the resource observation."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceObservation":
        """Build a ResourceObservation from a validated mapping."""

        issues = validate_resource_observation(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.resource_observation: must be an object")
        return cls(
            observation_id=value["observation_id"],
            observation_time=value["observation_time"],
            sequence_number=value["sequence_number"],
            caller_provenance=value["caller_provenance"],
            resources_observed=(
                value["resources_observed"]
                if isinstance(value["resources_observed"], ResourceVector)
                else ResourceVector.from_dict(value["resources_observed"])
            ),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ResourceObservation":
        """Reconstruct a ResourceObservation from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_resource_observation(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.resource_observation: must be an object")
        return cls.from_dict(payload)


@dataclass(frozen=True)
class ResourcePressureAssessment:
    """Deterministic pressure and headroom assessment result."""

    assessment_id: str
    observation_id: str
    per_dimension_usage: dict[str, ResourceVector]
    committed_reserved_usage: ResourceVector
    effective_usage: ResourceVector
    budget_ceiling: ResourceVector
    headroom: ResourceVector
    pressure_state: str
    diagnostics: dict[str, Any]
    per_device_vram: dict[str, int]

    def __post_init__(self) -> None:
        issues = validate_resource_pressure_assessment(self)
        _raise_for_issues(issues)
        object.__setattr__(
            self,
            "per_dimension_usage",
            MappingProxyType({k: v for k, v in self.per_dimension_usage.items()}),
        )
        object.__setattr__(
            self,
            "diagnostics",
            MappingProxyType(dict(self.diagnostics)),
        )
        object.__setattr__(
            self,
            "per_device_vram",
            MappingProxyType(dict(self.per_device_vram)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "assessment_id": self.assessment_id,
            "observation_id": self.observation_id,
            "per_dimension_usage": {k: v.as_dict() for k, v in self.per_dimension_usage.items()},
            "committed_reserved_usage": self.committed_reserved_usage.as_dict(),
            "effective_usage": self.effective_usage.as_dict(),
            "budget_ceiling": self.budget_ceiling.as_dict(),
            "headroom": self.headroom.as_dict(),
            "pressure_state": self.pressure_state,
            "diagnostics": dict(self.diagnostics),
            "per_device_vram": dict(self.per_device_vram),
        }

    def to_json(self) -> bytes:
        """Return canonical JSON bytes for the resource pressure assessment."""

        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ResourcePressureAssessment":
        """Build a ResourcePressureAssessment from a validated mapping."""

        issues = validate_resource_pressure_assessment(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("$.resource_pressure_assessment: must be an object")
        return cls(
            assessment_id=value["assessment_id"],
            observation_id=value["observation_id"],
            per_dimension_usage={
                k: (v if isinstance(v, ResourceVector) else ResourceVector.from_dict(v))
                for k, v in value["per_dimension_usage"].items()
            },
            committed_reserved_usage=(
                value["committed_reserved_usage"]
                if isinstance(value["committed_reserved_usage"], ResourceVector)
                else ResourceVector.from_dict(value["committed_reserved_usage"])
            ),
            effective_usage=(
                value["effective_usage"]
                if isinstance(value["effective_usage"], ResourceVector)
                else ResourceVector.from_dict(value["effective_usage"])
            ),
            budget_ceiling=(
                value["budget_ceiling"]
                if isinstance(value["budget_ceiling"], ResourceVector)
                else ResourceVector.from_dict(value["budget_ceiling"])
            ),
            headroom=(
                value["headroom"]
                if isinstance(value["headroom"], ResourceVector)
                else ResourceVector.from_dict(value["headroom"])
            ),
            pressure_state=value["pressure_state"],
            diagnostics=dict(value["diagnostics"]),
            per_device_vram=dict(value["per_device_vram"]),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ResourcePressureAssessment":
        """Reconstruct a ResourcePressureAssessment from JSON bytes or text."""

        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        payload = json.loads(decoded)
        issues = validate_resource_pressure_assessment(payload)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(payload, Mapping):
            raise ValueError("$.resource_pressure_assessment: must be an object")
        return cls.from_dict(payload)


def validate_resource_observation(value: Any) -> tuple[str, ...]:
    """Validate a resource observation object."""

    fields, issues = _extract_fields(
        value,
        "resource observation",
        _OBSERVATION_FIELDS,
        _OBSERVATION_FIELDS,
    )
    if fields is None:
        return issues

    issues = issues + _validate_non_empty_string(fields["observation_id"], "$.observation_id")
    issues = issues + _validate_non_empty_string(fields["observation_time"], "$.observation_time")
    issues = issues + _validate_non_negative_integer(fields["sequence_number"], "$.sequence_number")
    issues = issues + _validate_non_empty_string(fields["caller_provenance"], "$.caller_provenance")
    issues = issues + _prefix_issues(
        "$.resources_observed.", validate_resource_vector(fields["resources_observed"])
    )
    return issues


def validate_resource_pressure_assessment(value: Any) -> tuple[str, ...]:
    """Validate a resource pressure assessment object."""

    fields, issues = _extract_fields(
        value,
        "resource pressure assessment",
        _PRESSURE_ASSESSMENT_FIELDS,
        _PRESSURE_ASSESSMENT_FIELDS,
    )
    if fields is None:
        return issues

    issues = issues + _validate_non_empty_string(fields["assessment_id"], "$.assessment_id")
    issues = issues + _validate_non_empty_string(fields["observation_id"], "$.observation_id")

    # Validate per_dimension_usage is a non-empty mapping of dimension names to ResourceVectors
    per_dim = fields["per_dimension_usage"]
    if not isinstance(per_dim, Mapping):
        issues = issues + ("$.per_dimension_usage: must be an object",)
    else:
        for dim in sorted(per_dim):
            if not isinstance(dim, str) or not dim:
                issues = issues + ("$.per_dimension_usage: dimension names must be non-empty strings",)
                break
            dim_value = per_dim[dim]
            issues = issues + _prefix_issues(
                f"$.per_dimension_usage[{dim!r}].", validate_resource_vector(dim_value)
            )

    issues = issues + _prefix_issues(
        "$.committed_reserved_usage.", validate_resource_vector(fields["committed_reserved_usage"])
    )
    issues = issues + _prefix_issues(
        "$.effective_usage.", validate_resource_vector(fields["effective_usage"])
    )
    issues = issues + _prefix_issues(
        "$.budget_ceiling.", validate_resource_vector(fields["budget_ceiling"])
    )
    issues = issues + _prefix_issues(
        "$.headroom.", validate_resource_vector(fields["headroom"])
    )

    # Validate pressure_state is a non-empty string
    if not (isinstance(fields["pressure_state"], str) and fields["pressure_state"]):
        issues = issues + ("$.pressure_state: must be a non-empty string",)

    # Validate diagnostics is a mapping
    diagnostics = fields["diagnostics"]
    if not isinstance(diagnostics, Mapping):
        issues = issues + ("$.diagnostics: must be an object",)

    # Validate per_device_vram is a mapping of device names to non-negative integers
    vram = fields["per_device_vram"]
    if not isinstance(vram, Mapping):
        issues = issues + ("$.per_device_vram: must be an object",)
    else:
        for device in sorted(vram):
            amount = vram[device]
            if not isinstance(device, str) or not device:
                issues = issues + ("$.per_device_vram: device identifiers must be non-empty strings",)
                break
            if isinstance(amount, bool) or not isinstance(amount, int):
                issues = issues + (f"$.per_device_vram[{device!r}]: must be a non-negative integer",)
            elif amount < 0:
                issues = issues + (f"$.per_device_vram[{device!r}]: must be >= 0",)

    return issues

def _extract_fields(
    value: Any, message: str, expected_fields: tuple[str, ...], required_fields: tuple[str, ...]
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    if isinstance(value, ResourceVector):
        fields: dict[str, Any] = value.as_dict()
    elif isinstance(value, ResourceBudget):
        fields = value.as_dict()
    elif isinstance(value, AdmissionClass):
        fields = value.as_dict()
    elif isinstance(value, ReservationRequest):
        fields = value.as_dict()
    elif isinstance(value, ReservationRecord):
        fields = value.as_dict()
    elif isinstance(value, AdmissionDecision):
        fields = value.as_dict()
    elif isinstance(value, ResourceObservation):
        fields = value.as_dict()
    elif isinstance(value, ResourcePressureAssessment):
        fields = value.as_dict()
    elif isinstance(value, Mapping):
        fields = value
    else:
        return None, (f"$: must be a {message}",)

    if any(not isinstance(name, str) for name in fields):
        return None, ("$: object field names must be strings",)

    unexpected = tuple(
        f"$.{field}: unexpected field"
        for field in sorted(fields)
        if field not in expected_fields
    )
    missing = tuple(
        f"$.{field}: is required"
        for field in required_fields
        if field not in fields
    )
    if unexpected or missing:
        return None, unexpected + missing

    extracted: dict[str, Any] = {field: fields.get(field) for field in expected_fields}
    return extracted, ()


def _validate_non_negative_integer(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, bool) or not isinstance(value, int):
        return (f"{field}: must be a non-negative integer",)
    if value < 0:
        return (f"{field}: must be greater than or equal to 0",)
    return ()


def _validate_non_empty_string(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, str) and value:
        return ()
    return (f"{field}: must be a non-empty string",)


def _validate_vram_bytes_by_device(
    value: Any, field: str
) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return (f"{field}: must be an object",)

    issues: list[str] = []
    for device in sorted(value, key=lambda name: name if isinstance(name, str) else ""):
        if not isinstance(device, str) or not device:
            issues.append(f"{field}: device identifiers must be non-empty strings")
            continue
        amount = value[device]
        if isinstance(amount, bool) or not isinstance(amount, int):
            issues.append(
                f"{field}[{device!r}]: must be a non-negative integer"
            )
        elif amount < 0:
            issues.append(
                f"{field}[{device!r}]: must be greater than or equal to 0"
            )

    return tuple(issues)


def _validate_provider_slots(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return (f"{field}: must be an object",)
    issues: list[str] = []
    for provider in sorted(value, key=lambda name: name if isinstance(name, str) else ""):
        if not isinstance(provider, str) or not provider or len(provider) > 128:
            issues.append(
                f"{field}: provider identifiers must be 1..128 characters"
            )
            continue
        amount = value[provider]
        if isinstance(amount, bool) or not isinstance(amount, int):
            issues.append(f"{field}[{provider!r}]: must be a non-negative integer")
        elif amount < 0:
            issues.append(
                f"{field}[{provider!r}]: must be greater than or equal to 0"
            )
    return tuple(issues)


def _validate_budget_reserve_limits(
    total: dict[str, Any],
    interactive: dict[str, Any],
    recovery: dict[str, Any],
) -> tuple[str, ...]:
    issues: list[str] = []

    for dimension in _RESOURCE_SCALAR_FIELDS:
        if (
            interactive[dimension] + recovery[dimension]
            > total[dimension]
        ):
            issues.append(
                f"$.{dimension}: interactive_reserve plus recovery_reserve must not exceed total"
            )

    total_vram: dict[str, int] = total["vram_bytes_by_device"]
    interactive_vram: dict[str, int] = interactive["vram_bytes_by_device"]
    recovery_vram: dict[str, int] = recovery["vram_bytes_by_device"]

    for device in sorted(interactive_vram):
        if device not in total_vram:
            issues.append(
                f"$.interactive_reserve.vram_bytes_by_device: unknown device {device!r}"
            )
    for device in sorted(recovery_vram):
        if device not in total_vram:
            issues.append(
                f"$.recovery_reserve.vram_bytes_by_device: unknown device {device!r}"
            )

    total_providers: dict[str, int] = total["provider_slots_by_provider"]
    interactive_providers: dict[str, int] = interactive[
        "provider_slots_by_provider"
    ]
    recovery_providers: dict[str, int] = recovery["provider_slots_by_provider"]
    for provider in sorted(interactive_providers):
        if provider not in total_providers:
            issues.append(
                "$.interactive_reserve.provider_slots_by_provider: "
                f"unknown provider {provider!r}"
            )
    for provider in sorted(recovery_providers):
        if provider not in total_providers:
            issues.append(
                "$.recovery_reserve.provider_slots_by_provider: "
                f"unknown provider {provider!r}"
            )
    for provider in sorted(total_providers):
        if (
            interactive_providers.get(provider, 0)
            + recovery_providers.get(provider, 0)
            > total_providers[provider]
        ):
            issues.append(
                f"$.provider_slots_by_provider[{provider!r}]: interactive_reserve "
                "plus recovery_reserve must not exceed total"
            )

    for device in sorted(total_vram):
        interactive_amount = interactive_vram.get(device, 0)
        recovery_amount = recovery_vram.get(device, 0)
        if interactive_amount + recovery_amount > total_vram[device]:
            issues.append(
                "$.vram_bytes_by_device:"
                f"[{device!r}]: interactive_reserve plus recovery_reserve must not exceed total"
            )

    return tuple(issues)


def _prefix_issues(prefix: str, issues: tuple[str, ...]) -> tuple[str, ...]:
    if not issues:
        return ()
    normalized = prefix[:-1] if prefix.endswith(".") else prefix
    return tuple(
        f"{normalized}{issue[1:]}"
        if issue.startswith("$.")
        else f"{normalized}{issue}"
        for issue in issues
    )


def _raise_for_issues(issues: tuple[str, ...]) -> None:
    if issues:
        raise ValueError("; ".join(issues))


__all__ = [
    "ResourceVector",
    "ResourceBudget",
    "AdmissionClass",
    "ReservationRequest",
    "ReservationRecord",
    "AdmissionDecision",
    "ResourceObservation",
    "ResourcePressureAssessment",
    "validate_resource_vector",
    "validate_resource_budget",
    "validate_admission_class",
    "validate_reservation_request",
    "validate_reservation_record",
    "validate_admission_decision",
    "validate_resource_observation",
    "validate_resource_pressure_assessment",
]
