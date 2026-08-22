"""Pure, protocol-neutral ingress route planner."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from .contract_spine.identity import ALLOWED_SERVICE_IDS
from .contract_spine.ingress import ListenerLease
from .internal_listener_authority import InternalListenerAuthorityState, discover_listeners


INGRESS_ROUTE_SUCCESS = "success"
INGRESS_ROUTE_MISSING = "missing"
INGRESS_ROUTE_INVALID_INPUT = "invalid_input"


@dataclass(frozen=True)
class IngressRouteSuccess:
    """A deterministic selector success with the chosen internal target."""

    status: str
    target: ListenerLease


@dataclass(frozen=True)
class IngressRouteMissing:
    """No committed targets were available for the requested service/capability."""

    status: str
    reason: str


@dataclass(frozen=True)
class IngressRouteInvalidInput:
    """Caller supplied arguments that failed deterministic validation."""

    status: str
    issues: tuple[str, ...]


IngressRouteOutcome = IngressRouteSuccess | IngressRouteMissing | IngressRouteInvalidInput


def _validate_positive_int(value: Any, name: str) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return f"{name}: must be a non-negative integer"
    return None


def _validate_service_id(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return "service_id: must be a non-empty string"
    if value not in ALLOWED_SERVICE_IDS:
        allowed = ", ".join(ALLOWED_SERVICE_IDS)
        return f"service_id: must be one of {allowed}"
    return None


def _validate_opaque_id(value: Any, name: str) -> str | None:
    if not isinstance(value, str) or not value:
        return f"{name}: must be a non-empty string"
    return None


def _validate_non_empty_str(value: Any, name: str) -> str | None:
    if not isinstance(value, str) or not value:
        return f"{name}: must be a non-empty string"
    return None


def _selection_key(seed: str, lease: ListenerLease) -> tuple[str, tuple[Any, ...]]:
    digest = hashlib.sha256(
        (
            f"{seed}|{lease.service_id}|{lease.build_id}|{lease.instance_id}|{lease.capability_id}|"
            f"{lease.endpoint.host}|{lease.endpoint.port}|{lease.generation}|{lease.expiry}"
        ).encode("utf-8")
    ).hexdigest()
    identity = (
        lease.service_id,
        lease.build_id,
        lease.instance_id,
        lease.capability_id,
        lease.endpoint.host,
        lease.endpoint.port,
        lease.generation,
        lease.expiry,
    )
    return digest, identity


def plan_ingress_route(
    state: InternalListenerAuthorityState,
    service_id: str,
    capability_id: str,
    now: int,
    selection_key: str,
) -> IngressRouteOutcome:
    """Return deterministic route outcome for one service/capability pair."""

    if not isinstance(state, InternalListenerAuthorityState):
        return IngressRouteInvalidInput(
            INGRESS_ROUTE_INVALID_INPUT,
            ("state: must be an InternalListenerAuthorityState",),
        )

    issues = tuple(
        issue
        for issue in (
            _validate_service_id(service_id),
            _validate_opaque_id(capability_id, "capability_id"),
            _validate_non_empty_str(selection_key, "selection_key"),
            _validate_positive_int(now, "now"),
        )
        if issue is not None
    )
    if issues:
        return IngressRouteInvalidInput(INGRESS_ROUTE_INVALID_INPUT, issues)

    try:
        candidates = discover_listeners(state, now)
    except (TypeError, ValueError) as error:
        return IngressRouteInvalidInput(
            INGRESS_ROUTE_INVALID_INPUT,
            (str(error),),
        )

    matches = tuple(
        lease
        for lease in candidates
        if lease.service_id == service_id and lease.capability_id == capability_id
    )
    if not matches:
        return IngressRouteMissing(
            INGRESS_ROUTE_MISSING,
            "no committed listeners available",
        )

    selected = min(matches, key=lambda lease: _selection_key(selection_key, lease))
    return IngressRouteSuccess(INGRESS_ROUTE_SUCCESS, selected)


__all__ = [
    "INGRESS_ROUTE_SUCCESS",
    "INGRESS_ROUTE_MISSING",
    "INGRESS_ROUTE_INVALID_INPUT",
    "IngressRouteOutcome",
    "IngressRouteSuccess",
    "IngressRouteMissing",
    "IngressRouteInvalidInput",
    "plan_ingress_route",
]
