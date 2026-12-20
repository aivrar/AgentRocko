"""Deterministic resource admission authority transitions."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from .resource_contracts import (
    AdmissionClass,
    AdmissionDecision,
    ReservationRecord,
    ReservationRequest,
    ResourceBudget,
    ResourceObservation,
    ResourcePressureAssessment,
    ResourceVector,
    validate_resource_observation,
    validate_resource_pressure_assessment,
)
from .resource_lease_authority import ResourceLeaseAuthorityState

_BATCH_CLASS = "batch"
_INTERACTIVE_CLASS = "interactive"
_RECOVERY_CLASS = "recovery"
_STATE_CLASS = AdmissionClass("state")
_SUPPORTED_ADMISSION_CLASSES = (_BATCH_CLASS, _INTERACTIVE_CLASS, _RECOVERY_CLASS)
_RESOURCE_SCALAR_FIELDS = (
    "cpu_millicores",
    "ram_bytes",
    "process_slots",
    "io_read_bytes_per_second",
    "io_write_bytes_per_second",
    "network_receive_bytes_per_second",
    "network_send_bytes_per_second",
)


@dataclass(frozen=True)
class ResourceAuthorityState:
    """Pure immutable resource authority state.

    The state tracks the validated resource budget and all active reservation
    records by record identifier.
    """

    budget: ResourceBudget
    reservations: Mapping[str, ReservationRecord] = field(default_factory=dict)

    def __post_init__(self) -> None:
        budget = self._coerce_budget(self.budget)
        reservations = self._coerce_reservations(self.reservations)
        object.__setattr__(self, "budget", budget)
        object.__setattr__(self, "reservations", MappingProxyType(reservations))
        _assert_state_valid(self)

    def as_dict(self) -> dict[str, Any]:
        """Serialize state to a JSON-compatible mapping."""
        return to_dict(self)

    def to_json(self) -> bytes:
        """Return canonical JSON for the state."""
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceAuthorityState":
        """Construct a state from a validated mapping."""

        return from_dict(value)

    @staticmethod
    def _coerce_budget(value: Any) -> ResourceBudget:
        if isinstance(value, ResourceBudget):
            return value
        if isinstance(value, Mapping):
            return ResourceBudget.from_dict(value)
        raise TypeError("$.budget: must be a resource budget")

    @staticmethod
    def _coerce_reservations(
        raw_reservations: Mapping[str, ReservationRecord | Mapping[str, Any]],
    ) -> dict[str, ReservationRecord]:
        reservations: dict[str, ReservationRecord] = {}
        if not isinstance(raw_reservations, Mapping):
            raise TypeError("$.reservations: must be an object")

        for reservation_id, record in sorted(raw_reservations.items()):
            if not isinstance(reservation_id, str) or not reservation_id:
                raise ValueError("$.reservations: all reservation identifiers must be non-empty strings")

            resolved = (
                record
                if isinstance(record, ReservationRecord)
                else ReservationRecord.from_dict(record)
            )
            if resolved.admission_class.name not in _SUPPORTED_ADMISSION_CLASSES:
                raise ValueError("$.reservations: unsupported admission class")
            if resolved.record_id != reservation_id:
                raise ValueError("$.reservations: record_id must match map key")
            reservations[reservation_id] = resolved

        return reservations


def reserve(
    state: ResourceAuthorityState,
    request: ReservationRequest | Mapping[str, Any],
) -> tuple[AdmissionDecision, ResourceAuthorityState]:
    """Evaluate and, if possible, apply a new reservation atomically."""

    normalized_state = _coerce_state(state)
    normalized_request = (
        request
        if isinstance(request, ReservationRequest)
        else ReservationRequest.from_dict(request)
    )

    existing_record = normalized_state.reservations.get(normalized_request.request_id)
    if existing_record is None:
        existing_record = next(
            (
                record
                for record in normalized_state.reservations.values()
                if record.request_id == normalized_request.request_id
            ),
            None,
        )
    if existing_record is not None:
        return (
            _reject(
                normalized_request.request_id,
                normalized_request.admission_class,
                "duplicate_request_id",
                reservation_id=existing_record.record_id,
            ),
            normalized_state,
        )

    request_class = normalized_request.admission_class.name
    if request_class not in _SUPPORTED_ADMISSION_CLASSES:
        return (
            _reject(
                normalized_request.request_id,
                normalized_request.admission_class,
                "unsupported_admission_class",
                admission_class=request_class,
                supported_classes=list(_SUPPORTED_ADMISSION_CLASSES),
            ),
            normalized_state,
        )

    unknown_devices = _unknown_vram_devices(
        normalized_request.requested,
        normalized_state.budget.total,
    )
    if unknown_devices:
        return (
            _reject(
                normalized_request.request_id,
                normalized_request.admission_class,
                "unknown_vram_device",
                admission_class=request_class,
                unknown_devices=list(unknown_devices),
            ),
            normalized_state,
        )
    unknown_providers = _unknown_provider_slots(
        normalized_request.requested,
        normalized_state.budget.total,
    )
    if unknown_providers:
        return (
            _reject(
                normalized_request.request_id,
                normalized_request.admission_class,
                "unknown_provider_slot",
                admission_class=request_class,
                unknown_providers=list(unknown_providers),
            ),
            normalized_state,
        )

    partition_available = replace(
        _class_available(normalized_state, request_class),
        provider_slots_by_provider=_provider_availability(normalized_state, request_class),
    )
    shortfalls = _resource_shortfalls(
        normalized_request.requested,
        partition_available,
    )
    if shortfalls:
        return (
            _reject(
                normalized_request.request_id,
                normalized_request.admission_class,
                "insufficient_resources",
                admission_class=request_class,
                shortfalls=sorted(shortfalls),
            ),
            normalized_state,
        )

    record = ReservationRecord(
        record_id=normalized_request.request_id,
        request_id=normalized_request.request_id,
        admission_class=normalized_request.admission_class,
        reserved=normalized_request.requested,
    )
    next_reservations = dict(normalized_state.reservations)
    next_reservations[normalized_request.request_id] = record
    next_state = ResourceAuthorityState(normalized_state.budget, next_reservations)
    return (
        AdmissionDecision(
            request_id=normalized_request.request_id,
            admission_class=normalized_request.admission_class,
            admitted=True,
            record=record,
        ),
        next_state,
    )


def release(
    state: ResourceAuthorityState,
    reservation_id: str,
    lease_authority_state: ResourceLeaseAuthorityState | Mapping[str, Any],
) -> tuple[AdmissionDecision, ResourceAuthorityState]:
    """Release a reservation only after its linked lease is terminal."""

    normalized_state = _coerce_state(state)
    normalized_lease_state = _coerce_lease_authority_state(lease_authority_state)
    reservation_id = _coerce_reservation_id(reservation_id)
    if reservation_id not in normalized_state.reservations:
        return (
            _reject(
                reservation_id,
                _STATE_CLASS,
                "unknown_reservation_id",
                reservation_id=reservation_id,
            ),
            normalized_state,
        )

    record = normalized_state.reservations[reservation_id]
    active_lease_ids = sorted(
        lease_id
        for lease_id, lease in normalized_lease_state.leases.items()
        if lease.lifecycle_status.state == "active"
        and lease.reservation_record.record_id == record.record_id
    )
    if active_lease_ids:
        return (
            _reject(
                reservation_id,
                record.admission_class,
                "active_lease_exists",
                reservation_id=reservation_id,
                active_lease_ids=active_lease_ids,
            ),
            normalized_state,
        )

    next_reservations = dict(normalized_state.reservations)
    next_reservations.pop(reservation_id, None)
    next_state = ResourceAuthorityState(normalized_state.budget, next_reservations)
    return (
        AdmissionDecision(
            request_id=reservation_id,
            admission_class=record.admission_class,
            admitted=True,
            record=record,
        ),
        next_state,
    )


def assess(
    observation: ResourceObservation | Mapping[str, Any],
    budget: ResourceBudget | Mapping[str, Any],
    authority_state: ResourceAuthorityState | Mapping[str, Any],
    lease_authority_state: ResourceLeaseAuthorityState | Mapping[str, Any],
) -> ResourcePressureAssessment:
    """Return a deterministic, side-effect-free resource pressure assessment.

    Every input is supplied by the caller.  This function does not read a
    clock, probe the system, or apply any authority transition.

    ``effective_usage`` is the component-wise maximum of observed and
    committed usage, rather than their sum: an observation can already include
    a reservation's running workload.  This is the explicit overcommit rule.
    Headroom is then ``max(0, ceiling - effective_usage)`` per scalar resource
    and per VRAM device, while ``over_budget_dimensions`` preserves the
    unclamped overcommit signal.  Budgeted VRAM devices absent from both
    observation and reservations are emitted with zero usage and their full
    headroom.  An unbudgeted observed device is treated as a zero-ceiling
    device, so it has zero headroom and is reported as over budget; an absent
    device has no entry.  A zero ceiling follows the same rule and is at
    capacity even when usage is zero.

    Host resource headrooms retain their existing hard-partition calculations.
    Provider headrooms share unreserved capacity while jointly protecting every
    other class's unused provider floor.  Shared provider headrooms are not
    additive; global headroom remains authoritative.  Observations have no
    class attribution and only cap provider projections by global headroom.
    """

    normalized_observation = _coerce_observation(observation)
    normalized_budget = _coerce_budget(budget)
    normalized_authority_state = _coerce_state(authority_state)
    normalized_lease_authority_state = _coerce_lease_authority_state(
        lease_authority_state
    )
    if normalized_authority_state.budget != normalized_budget:
        raise ValueError("$.budget: must match $.authority_state.budget")

    # Reservations are the ledger of committed capacity.  A lease is a
    # lifecycle view of a reservation, not another allocation.  Reconcile it
    # by record id for diagnostics only so stale or externally supplied lease
    # snapshots cannot cause an assessment to silently double count capacity.
    linkage = _reconcile_lease_records(
        normalized_authority_state, normalized_lease_authority_state
    )
    committed = _sum_resources(
        [record.reserved for record in normalized_authority_state.reservations.values()]
    )
    effective = _with_vram_devices(
        _maximum_resources(normalized_observation.resources_observed, committed),
        normalized_budget.total,
    )
    over_budget = _resource_excesses(effective, normalized_budget.total)
    headroom = _saturating_subtract_resources(normalized_budget.total, effective)
    batch_ceiling = _partition_limit(normalized_authority_state, _BATCH_CLASS)
    batch_usable_headroom = _saturating_subtract_resources(batch_ceiling, effective)
    interactive_usable_headroom = _saturating_subtract_resources(
        normalized_budget.interactive_reserve,
        _sum_reserved_for_class(normalized_authority_state, _INTERACTIVE_CLASS),
    )
    recovery_usable_headroom = _saturating_subtract_resources(
        normalized_budget.recovery_reserve,
        _sum_reserved_for_class(normalized_authority_state, _RECOVERY_CLASS),
    )
    batch_usable_headroom = replace(
        batch_usable_headroom,
        provider_slots_by_provider=_provider_availability(
            normalized_authority_state, _BATCH_CLASS, effective
        ),
    )
    interactive_usable_headroom = replace(
        interactive_usable_headroom,
        provider_slots_by_provider=_provider_availability(
            normalized_authority_state, _INTERACTIVE_CLASS, effective
        ),
    )
    recovery_usable_headroom = replace(
        recovery_usable_headroom,
        provider_slots_by_provider=_provider_availability(
            normalized_authority_state, _RECOVERY_CLASS, effective
        ),
    )
    active_lease_count = sum(
        lease.lifecycle_status.state == "active"
        for lease in normalized_lease_authority_state.leases.values()
    )
    terminal_lease_count = len(normalized_lease_authority_state.leases) - active_lease_count

    return ResourcePressureAssessment(
        assessment_id=f"assessment:{normalized_observation.observation_id}",
        observation_id=normalized_observation.observation_id,
        per_dimension_usage={
            "observed": normalized_observation.resources_observed,
            "committed_reserved": committed,
            "effective": effective,
            "headroom": headroom,
            "batch_usable_headroom": batch_usable_headroom,
            "interactive_reserve": normalized_budget.interactive_reserve,
            "interactive_usable_headroom": interactive_usable_headroom,
            "recovery_reserve": normalized_budget.recovery_reserve,
            "recovery_usable_headroom": recovery_usable_headroom,
        },
        committed_reserved_usage=committed,
        effective_usage=effective,
        budget_ceiling=normalized_budget.total,
        headroom=headroom,
        pressure_state=(
            "over_budget"
            if over_budget
            else "at_capacity"
            if _has_zero_headroom(headroom)
            else "within_budget"
        ),
        diagnostics={
            "active_lease_count": active_lease_count,
            "terminal_lease_count": terminal_lease_count,
            "reservation_count": len(normalized_authority_state.reservations),
            "over_budget_dimensions": tuple(sorted(over_budget)),
            "linked_active_lease_ids": linkage["linked_active"],
            "linked_terminal_lease_ids": linkage["linked_terminal"],
            "unknown_lease_reservation_ids": linkage["unknown_reservations"],
            "mismatched_lease_reservation_ids": linkage["mismatched_reservations"],
            "duplicate_lease_reservation_ids": linkage["duplicate_reservations"],
            "lease_reservation_linkage_diagnostics": linkage["diagnostics"],
        },
        per_device_vram=dict(effective.vram_bytes_by_device),
    )


def _coerce_state(value: Any) -> ResourceAuthorityState:
    if isinstance(value, ResourceAuthorityState):
        return value
    if isinstance(value, Mapping):
        return from_dict(value)
    raise TypeError("$.state: must be a ResourceAuthorityState")


def _coerce_budget(value: Any) -> ResourceBudget:
    if isinstance(value, ResourceBudget):
        return value
    if isinstance(value, Mapping):
        return ResourceBudget.from_dict(value)
    raise TypeError("$.budget: must be a ResourceBudget")


def _coerce_observation(value: Any) -> ResourceObservation:
    if isinstance(value, ResourceObservation):
        return value
    if isinstance(value, Mapping):
        return ResourceObservation.from_dict(value)
    raise TypeError("$.observation: must be a ResourceObservation")


def _coerce_lease_authority_state(value: Any) -> ResourceLeaseAuthorityState:
    if isinstance(value, ResourceLeaseAuthorityState):
        return value
    if isinstance(value, Mapping):
        return ResourceLeaseAuthorityState.from_dict(value)
    raise TypeError("$.lease_authority_state: must be a ResourceLeaseAuthorityState")


def _coerce_reservation_id(value: Any) -> str:
    if isinstance(value, str) and value:
        return value
    raise TypeError("$.reservation_id: must be a non-empty string")


def _sum_resources(vectors: list[ResourceVector]) -> ResourceVector:
    if not vectors:
        return ResourceVector(
            cpu_millicores=0,
            ram_bytes=0,
            process_slots=0,
            io_read_bytes_per_second=0,
            io_write_bytes_per_second=0,
            vram_bytes_by_device={},
            network_receive_bytes_per_second=0,
            network_send_bytes_per_second=0,
            provider_slots_by_provider={},
        )

    cpu = 0
    ram = 0
    slots = 0
    read = 0
    write = 0
    network_receive = 0
    network_send = 0
    vram_devices: set[str] = set()
    providers: set[str] = set()
    for vector in vectors:
        cpu += vector.cpu_millicores
        ram += vector.ram_bytes
        slots += vector.process_slots
        read += vector.io_read_bytes_per_second
        write += vector.io_write_bytes_per_second
        network_receive += vector.network_receive_bytes_per_second
        network_send += vector.network_send_bytes_per_second
        vram_devices.update(vector.vram_bytes_by_device.keys())
        providers.update(vector.provider_slots_by_provider.keys())

    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=slots,
        io_read_bytes_per_second=read,
        io_write_bytes_per_second=write,
        vram_bytes_by_device={
            device: sum(
                vector.vram_bytes_by_device.get(device, 0) for vector in vectors
            )
            for device in sorted(vram_devices)
        },
        network_receive_bytes_per_second=network_receive,
        network_send_bytes_per_second=network_send,
        provider_slots_by_provider={
            provider: sum(
                vector.provider_slots_by_provider.get(provider, 0)
                for vector in vectors
            )
            for provider in sorted(providers)
        },
    )


def _maximum_resources(left: ResourceVector, right: ResourceVector) -> ResourceVector:
    """Return the per-dimension maximum without modifying either input."""

    devices = set(left.vram_bytes_by_device) | set(right.vram_bytes_by_device)
    providers = set(left.provider_slots_by_provider) | set(
        right.provider_slots_by_provider
    )
    return ResourceVector(
        cpu_millicores=max(left.cpu_millicores, right.cpu_millicores),
        ram_bytes=max(left.ram_bytes, right.ram_bytes),
        process_slots=max(left.process_slots, right.process_slots),
        io_read_bytes_per_second=max(
            left.io_read_bytes_per_second, right.io_read_bytes_per_second
        ),
        io_write_bytes_per_second=max(
            left.io_write_bytes_per_second, right.io_write_bytes_per_second
        ),
        vram_bytes_by_device={
            device: max(
                left.vram_bytes_by_device.get(device, 0),
                right.vram_bytes_by_device.get(device, 0),
            )
            for device in sorted(devices)
        },
        network_receive_bytes_per_second=max(
            left.network_receive_bytes_per_second,
            right.network_receive_bytes_per_second,
        ),
        network_send_bytes_per_second=max(
            left.network_send_bytes_per_second,
            right.network_send_bytes_per_second,
        ),
        provider_slots_by_provider={
            provider: max(
                left.provider_slots_by_provider.get(provider, 0),
                right.provider_slots_by_provider.get(provider, 0),
            )
            for provider in sorted(providers)
        },
    )


def _with_vram_devices(vector: ResourceVector, reference: ResourceVector) -> ResourceVector:
    """Include zero-usage entries for every budgeted VRAM device."""

    devices = set(vector.vram_bytes_by_device) | set(reference.vram_bytes_by_device)
    providers = set(vector.provider_slots_by_provider) | set(
        reference.provider_slots_by_provider
    )
    return ResourceVector(
        cpu_millicores=vector.cpu_millicores,
        ram_bytes=vector.ram_bytes,
        process_slots=vector.process_slots,
        io_read_bytes_per_second=vector.io_read_bytes_per_second,
        io_write_bytes_per_second=vector.io_write_bytes_per_second,
        vram_bytes_by_device={
            device: vector.vram_bytes_by_device.get(device, 0)
            for device in sorted(devices)
        },
        network_receive_bytes_per_second=vector.network_receive_bytes_per_second,
        network_send_bytes_per_second=vector.network_send_bytes_per_second,
        provider_slots_by_provider={
            provider: vector.provider_slots_by_provider.get(provider, 0)
            for provider in sorted(providers)
        },
    )


def _saturating_subtract_resources(
    ceiling: ResourceVector, usage: ResourceVector
) -> ResourceVector:
    """Return non-negative available capacity for an assessment result."""

    devices = set(ceiling.vram_bytes_by_device) | set(usage.vram_bytes_by_device)
    providers = set(ceiling.provider_slots_by_provider) | set(
        usage.provider_slots_by_provider
    )
    return ResourceVector(
        cpu_millicores=max(0, ceiling.cpu_millicores - usage.cpu_millicores),
        ram_bytes=max(0, ceiling.ram_bytes - usage.ram_bytes),
        process_slots=max(0, ceiling.process_slots - usage.process_slots),
        io_read_bytes_per_second=max(
            0, ceiling.io_read_bytes_per_second - usage.io_read_bytes_per_second
        ),
        io_write_bytes_per_second=max(
            0, ceiling.io_write_bytes_per_second - usage.io_write_bytes_per_second
        ),
        vram_bytes_by_device={
            device: max(
                0,
                ceiling.vram_bytes_by_device.get(device, 0)
                - usage.vram_bytes_by_device.get(device, 0),
            )
            for device in sorted(devices)
        },
        network_receive_bytes_per_second=max(
            0,
            ceiling.network_receive_bytes_per_second
            - usage.network_receive_bytes_per_second,
        ),
        network_send_bytes_per_second=max(
            0,
            ceiling.network_send_bytes_per_second
            - usage.network_send_bytes_per_second,
        ),
        provider_slots_by_provider={
            provider: max(
                0,
                ceiling.provider_slots_by_provider.get(provider, 0)
                - usage.provider_slots_by_provider.get(provider, 0),
            )
            for provider in sorted(providers)
        },
    )


def _resource_excesses(usage: ResourceVector, ceiling: ResourceVector) -> tuple[str, ...]:
    excesses = [
        field
        for field in _RESOURCE_SCALAR_FIELDS
        if getattr(usage, field) > getattr(ceiling, field)
    ]
    excesses.extend(
        f"vram_bytes_by_device[{device!r}]"
        for device in sorted(set(usage.vram_bytes_by_device) | set(ceiling.vram_bytes_by_device))
        if usage.vram_bytes_by_device.get(device, 0)
        > ceiling.vram_bytes_by_device.get(device, 0)
    )
    excesses.extend(
        f"provider_slots_by_provider[{provider!r}]"
        for provider in sorted(
            set(usage.provider_slots_by_provider)
            | set(ceiling.provider_slots_by_provider)
        )
        if usage.provider_slots_by_provider.get(provider, 0)
        > ceiling.provider_slots_by_provider.get(provider, 0)
    )
    return tuple(excesses)


def _has_zero_headroom(headroom: ResourceVector) -> bool:
    return (
        any(getattr(headroom, field) == 0 for field in _RESOURCE_SCALAR_FIELDS)
        or any(amount == 0 for amount in headroom.vram_bytes_by_device.values())
        or any(amount == 0 for amount in headroom.provider_slots_by_provider.values())
    )


def _reconcile_lease_records(
    authority_state: ResourceAuthorityState,
    lease_authority_state: ResourceLeaseAuthorityState,
) -> dict[str, Any]:
    """Return stable linkage diagnostics without changing allocation totals."""

    linked_active: list[str] = []
    linked_terminal: list[str] = []
    unknown_reservations: list[str] = []
    mismatched_reservations: list[str] = []
    linked_by_reservation: dict[str, list[tuple[str, str]]] = {}
    diagnostics: list[dict[str, str]] = []
    for lease_id, lease in sorted(lease_authority_state.leases.items()):
        reservation_id = lease.reservation_record.record_id
        record = authority_state.reservations.get(reservation_id)
        if record is None:
            unknown_reservations.append(reservation_id)
            diagnostics.append(
                {
                    "code": "unknown_reservation_linkage",
                    "lease_id": lease_id,
                    "reservation_id": reservation_id,
                }
            )
        elif record != lease.reservation_record:
            mismatched_reservations.append(reservation_id)
            diagnostics.append(
                {
                    "code": "mismatched_reservation_linkage",
                    "lease_id": lease_id,
                    "reservation_id": reservation_id,
                }
            )
        else:
            linked_by_reservation.setdefault(reservation_id, []).append(
                (lease_id, lease.lifecycle_status.state)
            )

    duplicate_reservations: list[str] = []
    for reservation_id, linked_leases in sorted(linked_by_reservation.items()):
        if len(linked_leases) > 1:
            duplicate_reservations.append(reservation_id)
            diagnostics.extend(
                {
                    "code": "duplicate_reservation_lease_linkage",
                    "lease_id": lease_id,
                    "reservation_id": reservation_id,
                }
                for lease_id, _ in linked_leases
            )
            continue
        lease_id, lifecycle_state = linked_leases[0]
        if lifecycle_state == "active":
            linked_active.append(lease_id)
        else:
            linked_terminal.append(lease_id)

    return {
        "linked_active": tuple(sorted(linked_active)),
        "linked_terminal": tuple(sorted(linked_terminal)),
        "unknown_reservations": tuple(sorted(unknown_reservations)),
        "mismatched_reservations": tuple(sorted(mismatched_reservations)),
        "duplicate_reservations": tuple(sorted(duplicate_reservations)),
        "diagnostics": tuple(
            sorted(
                diagnostics,
                key=lambda diagnostic: (
                    diagnostic["reservation_id"],
                    diagnostic["lease_id"],
                    diagnostic["code"],
                ),
            )
        ),
    }


def _subtract_resources(
    base: ResourceVector,
    debit: ResourceVector,
) -> ResourceVector:
    cpu = base.cpu_millicores - debit.cpu_millicores
    ram = base.ram_bytes - debit.ram_bytes
    slots = base.process_slots - debit.process_slots
    read = base.io_read_bytes_per_second - debit.io_read_bytes_per_second
    write = base.io_write_bytes_per_second - debit.io_write_bytes_per_second
    network_receive = (
        base.network_receive_bytes_per_second
        - debit.network_receive_bytes_per_second
    )
    network_send = (
        base.network_send_bytes_per_second - debit.network_send_bytes_per_second
    )
    if any(
        value < 0
        for value in (
            cpu,
            ram,
            slots,
            read,
            write,
            network_receive,
            network_send,
        )
    ):
        raise ValueError("resource ledger underflow")

    vram_devices = set(base.vram_bytes_by_device.keys()) | set(
        debit.vram_bytes_by_device.keys()
    )
    vram_by_device: dict[str, int] = {}
    for device in sorted(vram_devices):
        available = base.vram_bytes_by_device.get(device, 0)
        reserved = debit.vram_bytes_by_device.get(device, 0)
        remaining = available - reserved
        if remaining < 0:
            raise ValueError("resource ledger underflow")
        vram_by_device[device] = remaining

    providers = set(base.provider_slots_by_provider) | set(
        debit.provider_slots_by_provider
    )
    provider_slots: dict[str, int] = {}
    for provider in sorted(providers):
        remaining = base.provider_slots_by_provider.get(provider, 0) - (
            debit.provider_slots_by_provider.get(provider, 0)
        )
        if remaining < 0:
            raise ValueError("resource ledger underflow")
        provider_slots[provider] = remaining

    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=slots,
        io_read_bytes_per_second=read,
        io_write_bytes_per_second=write,
        vram_bytes_by_device=vram_by_device,
        network_receive_bytes_per_second=network_receive,
        network_send_bytes_per_second=network_send,
        provider_slots_by_provider=provider_slots,
    )


def _provider_floor(
    state: ResourceAuthorityState,
    admission_class: str,
    provider: str,
) -> int:
    if admission_class == _INTERACTIVE_CLASS:
        return state.budget.interactive_reserve.provider_slots_by_provider.get(provider, 0)
    if admission_class == _RECOVERY_CLASS:
        return state.budget.recovery_reserve.provider_slots_by_provider.get(provider, 0)
    return 0


def _provider_availability(
    state: ResourceAuthorityState,
    admission_class: str,
    effective: ResourceVector | None = None,
) -> dict[str, int]:
    """Return shared provider availability with jointly protected floors."""

    used_by_class = {
        class_name: _sum_reserved_for_class(state, class_name).provider_slots_by_provider
        for class_name in _SUPPORTED_ADMISSION_CLASSES
    }
    available: dict[str, int] = {}
    for provider in sorted(state.budget.total.provider_slots_by_provider):
        total = state.budget.total.provider_slots_by_provider[provider]
        all_used = sum(used.get(provider, 0) for used in used_by_class.values())
        other_unused_floors = sum(
            max(0, _provider_floor(state, class_name, provider) - used.get(provider, 0))
            for class_name, used in used_by_class.items()
            if class_name != admission_class
        )
        # Provider-only policy:
        # max(0, total - all_class_used
        #     - SUM(max(other_class_floor - other_class_used, 0))).
        # Floors are interactive_reserve.providers, recovery_reserve.providers,
        # and zero for batch.  Protect all other unused floors jointly;
        # min(class_ceiling - own_used, total - all_used) alone is unsound.
        remaining = max(0, total - all_used - other_unused_floors)
        if effective is not None:
            # Observations have no class attribution: cap global headroom only.
            # Shared class provider headrooms are not additive.
            remaining = min(
                remaining,
                max(0, total - effective.provider_slots_by_provider.get(provider, 0)),
            )
        available[provider] = remaining
    return available


def _partition_limit(
    state: ResourceAuthorityState,
    admission_class: str,
) -> ResourceVector:
    if admission_class == _BATCH_CLASS:
        limit = _subtract_resources(
            _subtract_resources(
                state.budget.total,
                state.budget.interactive_reserve,
            ),
            state.budget.recovery_reserve,
        )
    elif admission_class == _INTERACTIVE_CLASS:
        limit = state.budget.interactive_reserve
    else:
        limit = state.budget.recovery_reserve
    # Keep every host dimension's original hard partition.  Provider ceilings
    # are batch=T-I-R, interactive=T-R, recovery=T-I; admission additionally
    # protects the other classes' unused floors through _provider_availability.
    return replace(
        limit,
        provider_slots_by_provider={
            provider: state.budget.total.provider_slots_by_provider[provider]
            - sum(
                _provider_floor(state, class_name, provider)
                for class_name in _SUPPORTED_ADMISSION_CLASSES
                if class_name != admission_class
            )
            for provider in sorted(state.budget.total.provider_slots_by_provider)
        },
    )


def _class_ceiling(state: ResourceAuthorityState, admission_class: str) -> ResourceVector:
    """The most one class may ever hold. Only interactive work reaches past its own partition."""
    limit = _partition_limit(state, admission_class)
    if admission_class != _INTERACTIVE_CLASS:
        return limit
    room = _subtract_resources(state.budget.total, state.budget.recovery_reserve)
    return replace(room, vram_bytes_by_device=limit.vram_bytes_by_device,
                   provider_slots_by_provider=limit.provider_slots_by_provider)


def _class_available(state: ResourceAuthorityState, admission_class: str) -> ResourceVector:
    """What a class may still reserve: the provider rule, on host dimensions. VRAM and recovery stay partitioned.

    available = total - everything held - the other classes' unused floors. For batch this equals its old
    T - I - R - batch used while chats stay inside their floor, and it shrinks only when they go past it.
    """
    used = _sum_reserved_for_class(state, admission_class)
    partitioned = _saturating_subtract_resources(_partition_limit(state, admission_class), used)
    if admission_class == _RECOVERY_CLASS:
        return partitioned
    held = {name: _sum_reserved_for_class(state, name) for name in _SUPPORTED_ADMISSION_CLASSES}
    room = _saturating_subtract_resources(state.budget.total, _sum_resources(list(held.values())))
    for name, floor in ((_INTERACTIVE_CLASS, state.budget.interactive_reserve), (_RECOVERY_CLASS, state.budget.recovery_reserve)):
        if name != admission_class:
            room = _saturating_subtract_resources(room, _saturating_subtract_resources(floor, held[name]))
    return replace(room, vram_bytes_by_device=partitioned.vram_bytes_by_device,
                   provider_slots_by_provider=partitioned.provider_slots_by_provider)


def _sum_reserved_for_class(
    state: ResourceAuthorityState,
    admission_class: str,
) -> ResourceVector:
    return _sum_resources(
        [
            reservation.reserved
            for key, reservation in sorted(state.reservations.items())
            if reservation.admission_class.name == admission_class
        ]
    )


def _unknown_vram_devices(
    requested: ResourceVector,
    reference: ResourceVector,
) -> tuple[str, ...]:
    return tuple(
        device
        for device in sorted(requested.vram_bytes_by_device)
        if device not in reference.vram_bytes_by_device
    )


def _unknown_provider_slots(
    requested: ResourceVector,
    reference: ResourceVector,
) -> tuple[str, ...]:
    return tuple(
        provider
        for provider in sorted(requested.provider_slots_by_provider)
        if provider not in reference.provider_slots_by_provider
    )


def _resource_shortfalls(
    requested: ResourceVector,
    available: ResourceVector,
) -> tuple[str, ...]:
    deficits: list[str] = []
    for field_name in _RESOURCE_SCALAR_FIELDS:
        requested_value = getattr(requested, field_name)
        available_value = getattr(available, field_name)
        if requested_value > available_value:
            deficits.append(
                f"{field_name}: requested={requested_value}, available={available_value}"
            )

    for device in sorted(requested.vram_bytes_by_device):
        requested_value = requested.vram_bytes_by_device[device]
        available_value = available.vram_bytes_by_device.get(device, 0)
        if requested_value > available_value:
            deficits.append(
                f"vram[{device!r}]: requested={requested_value}, available={available_value}"
            )

    for provider in sorted(requested.provider_slots_by_provider):
        requested_value = requested.provider_slots_by_provider[provider]
        available_value = available.provider_slots_by_provider.get(provider, 0)
        if requested_value > available_value:
            deficits.append(
                f"provider[{provider!r}]: requested={requested_value}, "
                f"available={available_value}"
            )

    return tuple(deficits)


def _reject(
    request_id: str,
    admission_class_value: AdmissionClass,
    reason_code: str,
    **details: Any,
) -> AdmissionDecision:
    return AdmissionDecision(
        request_id=request_id,
        admission_class=admission_class_value,
        admitted=False,
        reason=json.dumps(
            {"code": reason_code, **details},
            sort_keys=True,
            separators=(",", ":"),
        ),
    )


def _assert_state_valid(state: ResourceAuthorityState) -> None:
    used_by_class = {
        class_name: _sum_reserved_for_class(state, class_name)
        for class_name in _SUPPORTED_ADMISSION_CLASSES
    }
    for class_name, used in used_by_class.items():
        partition_limit = _class_ceiling(state, class_name)
        if _resource_shortfalls(used, partition_limit):
            raise ValueError(
                f"reservation state exceeds {class_name} partition: {used!r} > {partition_limit!r}"
            )

    committed = _sum_resources(list(used_by_class.values()))
    if _resource_shortfalls(committed, state.budget.total):
        raise ValueError("reservation state exceeds total budget")

    # Host restore invariant, the provider one below on scalars: B + max(I used, I) + max(R used, R) <= T.
    protected = _sum_resources([
        used_by_class[_BATCH_CLASS],
        _maximum_resources(used_by_class[_INTERACTIVE_CLASS], state.budget.interactive_reserve),
        _maximum_resources(used_by_class[_RECOVERY_CLASS], state.budget.recovery_reserve),
    ])
    if any(getattr(protected, field) > getattr(state.budget.total, field) for field in _RESOURCE_SCALAR_FIELDS):
        raise ValueError("reservation state exceeds protected host capacity")

    # Provider restore invariant: SUM(max(class_used, class_floor)) <= total.
    # Global and per-class ceilings alone do not jointly protect unused floors.
    for provider in sorted(state.budget.total.provider_slots_by_provider):
        protected_usage = sum(
            max(
                used.provider_slots_by_provider.get(provider, 0),
                _provider_floor(state, class_name, provider),
            )
            for class_name, used in used_by_class.items()
        )
        if protected_usage > state.budget.total.provider_slots_by_provider[provider]:
            raise ValueError(
                f"reservation state exceeds protected provider capacity: {provider!r}"
            )


def from_dict(value: Mapping[str, Any] | ResourceAuthorityState) -> ResourceAuthorityState:
    """Reconstruct a state value from a primitive mapping."""

    if isinstance(value, ResourceAuthorityState):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("$.resource_authority_state: must be an object")

    return ResourceAuthorityState(
        budget=value["budget"]
        if isinstance(value.get("budget"), ResourceBudget)
        else ResourceBudget.from_dict(value["budget"]),
        reservations=value.get("reservations", {}),
    )


def to_dict(state: ResourceAuthorityState) -> dict[str, Any]:
    """Serialize an authority state deterministically."""

    return {
        "budget": state.budget.as_dict(),
        "reservations": {
            reservation_id: reservation.as_dict()
            for reservation_id, reservation in sorted(state.reservations.items())
        },
    }


__all__ = [
    "ResourceAuthorityState",
    "ResourceObservation",
    "ResourcePressureAssessment",
    "reserve",
    "release",
    "assess",
    "from_dict",
    "to_dict",
    "validate_resource_observation",
    "validate_resource_pressure_assessment",
]
