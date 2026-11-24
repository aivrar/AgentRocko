"""Truthful whole-product readiness over the frozen application registry.

Listener liveness and capability completeness are different facts.  This
module projects both without invoking ``system.health`` (or any other service
handler), so it is safe for the health handler itself to use after registry
composition has frozen.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .application_services import ApplicationServiceRegistry


APPLICATION_READINESS_SCHEMA_VERSION = 1
MAX_READINESS_SUBSYSTEMS = 128


def _bounded_text(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text or null")
    value = value.strip()
    if len(value.encode("utf-8")) > 256:
        raise ValueError(f"{field} exceeds its byte limit")
    return value


def _subsystems(value: Mapping[str, str] | None) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError("subsystems must be a mapping or null")
    if len(value) > MAX_READINESS_SUBSYSTEMS:
        raise ValueError("subsystems exceeds its item limit")
    result: dict[str, str] = {}
    for raw_name, raw_state in value.items():
        name = _bounded_text(raw_name, "subsystem name")
        state = _bounded_text(raw_state, "subsystem state")
        if name is None or state is None:
            raise ValueError("subsystem names and states cannot be null")
        if name in result:
            raise ValueError("subsystem names must be unique")
        result[name] = state
    return {name: result[name] for name in sorted(result)}


def project_application_readiness(
    registry: ApplicationServiceRegistry,
    *,
    listener_ready: bool,
    service_id: str,
    build_id: str | None = None,
    instance_id: str | None = None,
    subsystems: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Project listener liveness and exact capability-state counts.

    Only registry status providers are observed through ``catalog``.  No
    application-service handler is invoked, which prevents recursive health
    calls.  An absent optional runtime remains ``not_installed`` in the
    capability counts while a live core listener remains ready.
    """

    if not isinstance(registry, ApplicationServiceRegistry):
        raise TypeError("registry must be an ApplicationServiceRegistry")
    if not registry.frozen:
        raise RuntimeError("readiness requires a frozen application-service registry")
    if not isinstance(listener_ready, bool):
        raise TypeError("listener_ready must be boolean")
    normalized_service_id = _bounded_text(service_id, "service_id")
    if normalized_service_id is None:
        raise ValueError("service_id cannot be null")
    normalized_build_id = _bounded_text(build_id, "build_id")
    normalized_instance_id = _bounded_text(instance_id, "instance_id")

    catalog = registry.catalog(include_unavailable=True)
    entries = catalog.get("capabilities")
    if not isinstance(entries, list):
        raise RuntimeError("application-service catalog returned invalid capabilities")

    availability_counts = {
        "available": 0,
        "degraded": 0,
        "unavailable": 0,
    }
    request_accepting_count = 0
    degraded_request_accepting_count = 0
    degraded_non_request_accepting_count = 0
    not_installed_count = 0

    for entry in entries:
        if not isinstance(entry, Mapping):
            raise RuntimeError("application-service catalog entry is invalid")
        status = entry.get("status")
        if not isinstance(status, Mapping):
            raise RuntimeError("application-service status is invalid")
        availability = status.get("availability")
        if availability not in availability_counts:
            raise RuntimeError("application-service availability is invalid")
        accepts_requests = status.get("accepts_requests")
        if not isinstance(accepts_requests, bool):
            raise RuntimeError("application-service request state is invalid")
        availability_counts[availability] += 1
        if accepts_requests:
            request_accepting_count += 1
        if availability == "degraded":
            if accepts_requests:
                degraded_request_accepting_count += 1
            else:
                degraded_non_request_accepting_count += 1
        if status.get("lifecycle_state") == "not_installed":
            not_installed_count += 1

    total_count = len(entries)
    unavailable_count = availability_counts["unavailable"]
    degraded_count = availability_counts["degraded"]
    non_request_accepting_count = total_count - request_accepting_count
    complete = (
        total_count > 0
        and unavailable_count == 0
        and degraded_count == 0
        and request_accepting_count == total_count
    )
    return {
        "schema_version": APPLICATION_READINESS_SCHEMA_VERSION,
        "status": "ready" if listener_ready else "not_ready",
        "service_id": normalized_service_id,
        "build_id": normalized_build_id,
        "instance_id": normalized_instance_id,
        "core_listener": {
            "state": "ready" if listener_ready else "not_ready",
            "accepts_requests": listener_ready,
        },
        "capability_completeness": {
            "state": "complete" if complete else "partial",
            "complete": complete,
            "total_count": total_count,
            "available_count": availability_counts["available"],
            "degraded_count": degraded_count,
            "unavailable_count": unavailable_count,
            "request_accepting_count": request_accepting_count,
            "non_request_accepting_count": non_request_accepting_count,
            "degraded_request_accepting_count": (degraded_request_accepting_count),
            "degraded_non_request_accepting_count": (
                degraded_non_request_accepting_count
            ),
            "not_installed_count": not_installed_count,
        },
        "subsystems": _subsystems(subsystems),
    }


__all__ = [
    "APPLICATION_READINESS_SCHEMA_VERSION",
    "MAX_READINESS_SUBSYSTEMS",
    "project_application_readiness",
]
