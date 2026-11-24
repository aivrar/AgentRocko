"""Exact-instance TTS route resolution over listener authority state."""

from __future__ import annotations

from dataclasses import dataclass

from .capability_directory import (
    CAPABILITY_LOOKUP_AMBIGUOUS,
    CAPABILITY_LOOKUP_MISSING,
    CAPABILITY_LOOKUP_SUCCESS,
    lookup_capability_instance,
)
from .contract_spine import CapabilityRegistration
from .internal_listener_authority import InternalListenerAuthorityState


TTS_ROUTE_SUCCESS = "tts_route_success"
TTS_ROUTE_INVALID = "tts_route_invalid"
TTS_ROUTE_MISSING = "tts_route_missing"
TTS_ROUTE_AMBIGUOUS = "tts_route_ambiguous"
TTS_ROUTE_EXPIRED = "tts_route_expired"


@dataclass(frozen=True)
class TtsRouteOutcome:
    """Typed result of resolving one exact TTS backend capability."""

    kind: str
    detail: str
    registration: CapabilityRegistration | None = None


def _has_expired_match(
    state: InternalListenerAuthorityState,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
) -> bool:
    return any(
        record.status == "committed"
        and record.lease.service_id == "tts"
        and record.lease.build_id == build_id
        and record.lease.instance_id == instance_id
        and record.lease.capability_id == capability_id
        and record.lease.expiry <= now
        for record in state.reservations.values()
    )


def resolve_tts_route(
    state: InternalListenerAuthorityState,
    *,
    build_id: str,
    instance_id: str,
    capability_id: str,
    now: int,
) -> TtsRouteOutcome:
    """Resolve one committed, unexpired TTS registration by exact identity."""

    if not isinstance(state, InternalListenerAuthorityState):
        return TtsRouteOutcome(
            TTS_ROUTE_INVALID,
            "state must be an InternalListenerAuthorityState",
        )
    if type(now) is not int or now < 0:
        return TtsRouteOutcome(TTS_ROUTE_INVALID, "now must be a non-negative integer")
    if any(
        not isinstance(value, str) or not value
        for value in (build_id, instance_id, capability_id)
    ):
        return TtsRouteOutcome(
            TTS_ROUTE_INVALID,
            "build, instance, and capability identifiers must be non-empty strings",
        )

    try:
        lookup = lookup_capability_instance(
            state,
            "tts",
            build_id,
            instance_id,
            capability_id,
            now,
        )
    except (TypeError, ValueError) as error:
        return TtsRouteOutcome(TTS_ROUTE_INVALID, str(error))

    if lookup.status == CAPABILITY_LOOKUP_MISSING:
        kind = (
            TTS_ROUTE_EXPIRED
            if _has_expired_match(
                state, build_id, instance_id, capability_id, now
            )
            else TTS_ROUTE_MISSING
        )
        return TtsRouteOutcome(kind, "no live exact-instance TTS capability")
    if lookup.status == CAPABILITY_LOOKUP_AMBIGUOUS:
        return TtsRouteOutcome(
            TTS_ROUTE_AMBIGUOUS,
            "multiple exact-instance TTS capabilities matched",
        )
    if lookup.status != CAPABILITY_LOOKUP_SUCCESS or lookup.registration is None:
        return TtsRouteOutcome(TTS_ROUTE_MISSING, "TTS capability lookup failed")
    return TtsRouteOutcome(
        TTS_ROUTE_SUCCESS,
        "exact-instance TTS capability resolved",
        lookup.registration,
    )


__all__ = [
    "TTS_ROUTE_AMBIGUOUS",
    "TTS_ROUTE_EXPIRED",
    "TTS_ROUTE_INVALID",
    "TTS_ROUTE_MISSING",
    "TTS_ROUTE_SUCCESS",
    "TtsRouteOutcome",
    "resolve_tts_route",
]
