"""Typed composition of exact TTS routing and resource admission."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .contract_spine import CapabilityRegistration
from .internal_listener_authority import InternalListenerAuthorityState
from .resource_authority import ResourceAuthorityState, reserve
from .resource_contracts import AdmissionDecision, ReservationRequest
from .tts_route import TTS_ROUTE_SUCCESS, TtsRouteOutcome, resolve_tts_route


@dataclass(frozen=True)
class TtsResourceAdmissionOutcome:
    """Immutable envelope retaining route and (when reached) admission results."""

    route: TtsRouteOutcome
    resource_state: ResourceAuthorityState
    registration: CapabilityRegistration | None = None
    decision: AdmissionDecision | None = None

    @property
    def route_outcome(self) -> TtsRouteOutcome:
        return self.route

    @property
    def admission_decision(self) -> AdmissionDecision | None:
        return self.decision


def admit_tts_reservation(
    listener_authority_state: InternalListenerAuthorityState,
    resource_authority_state: ResourceAuthorityState,
    request: ReservationRequest | Mapping[str, object],
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
) -> TtsResourceAdmissionOutcome:
    """Resolve the exact ready TTS registration, then reserve once if found."""

    if not isinstance(resource_authority_state, ResourceAuthorityState):
        raise TypeError("resource_authority_state must be a ResourceAuthorityState")
    route = resolve_tts_route(
        listener_authority_state,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    if route.kind != TTS_ROUTE_SUCCESS or route.registration is None:
        return TtsResourceAdmissionOutcome(route, resource_authority_state)

    normalized_request = (
        request
        if isinstance(request, ReservationRequest)
        else ReservationRequest.from_dict(request)
    )
    decision, next_resource_state = reserve(resource_authority_state, normalized_request)
    return TtsResourceAdmissionOutcome(
        route,
        next_resource_state,
        registration=route.registration,
        decision=decision,
    )


__all__ = ["TtsResourceAdmissionOutcome", "admit_tts_reservation"]
