"""Route TTS cancellation to one exact, currently ready registration."""

from __future__ import annotations

from dataclasses import dataclass

from .adapters.tts import (
    PostTransport,
    TtsCancellationAdapter,
    TtsCancellationError,
    TtsCancellationResult,
)
from .internal_listener_authority import InternalListenerAuthorityState
from .tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_INVALID,
    TTS_ROUTE_MISSING,
    TTS_ROUTE_SUCCESS,
    resolve_tts_route,
)

ROUTED_TTS_CANCEL_SUCCESS = "routed_tts_cancel_success"
ROUTED_TTS_CANCEL_INVALID = "routed_tts_cancel_invalid"
ROUTED_TTS_CANCEL_MISSING = "routed_tts_cancel_missing"
ROUTED_TTS_CANCEL_AMBIGUOUS = "routed_tts_cancel_ambiguous"
ROUTED_TTS_CANCEL_EXPIRED = "routed_tts_cancel_expired"
ROUTED_TTS_CANCEL_TRANSPORT = "routed_tts_cancel_transport"
ROUTED_TTS_CANCEL_RESPONSE = "routed_tts_cancel_response"


@dataclass(frozen=True)
class RoutedTtsCancellationOutcome:
    kind: str
    detail: str
    result: TtsCancellationResult | None = None
    error: TtsCancellationError | None = None


RoutedTtsCancelOutcome = RoutedTtsCancellationOutcome
RoutedTtsCancellationResult = TtsCancellationResult
RoutedTtsCancellationError = TtsCancellationError


def route_tts_cancellation(
    state: InternalListenerAuthorityState,
    build_id: str,
    instance_id: str,
    capability_id: str,
    model: str,
    job_id: str | None = None,
    *,
    now: int,
    transport: PostTransport,
) -> RoutedTtsCancellationOutcome:
    """Resolve exact route authority before constructing the one POST."""
    resolved = resolve_tts_route(
        state,
        build_id=build_id,
        instance_id=instance_id,
        capability_id=capability_id,
        now=now,
    )
    route_kind = {
        TTS_ROUTE_INVALID: ROUTED_TTS_CANCEL_INVALID,
        TTS_ROUTE_MISSING: ROUTED_TTS_CANCEL_MISSING,
        TTS_ROUTE_AMBIGUOUS: ROUTED_TTS_CANCEL_AMBIGUOUS,
        TTS_ROUTE_EXPIRED: ROUTED_TTS_CANCEL_EXPIRED,
    }
    if resolved.kind != TTS_ROUTE_SUCCESS or resolved.registration is None:
        return RoutedTtsCancellationOutcome(
            route_kind.get(resolved.kind, ROUTED_TTS_CANCEL_INVALID), resolved.detail
        )
    endpoint = resolved.registration.endpoint
    outcome = TtsCancellationAdapter(
        f"http://{endpoint.host}:{endpoint.port}", transport
    ).cancel(model, job_id)
    if isinstance(outcome, TtsCancellationResult):
        return RoutedTtsCancellationOutcome(
            ROUTED_TTS_CANCEL_SUCCESS, "TTS cancellation succeeded", result=outcome
        )
    if outcome.code == "invalid_input":
        kind, detail = ROUTED_TTS_CANCEL_INVALID, "TTS cancellation input was rejected"
    elif outcome.code == "transport_failure":
        kind, detail = ROUTED_TTS_CANCEL_TRANSPORT, "TTS cancellation transport failed"
    else:
        kind, detail = ROUTED_TTS_CANCEL_RESPONSE, "TTS cancellation response was rejected"
    return RoutedTtsCancellationOutcome(kind, detail, error=outcome)


route_tts_cancel = route_tts_cancellation

__all__ = [
    "ROUTED_TTS_CANCEL_SUCCESS",
    "ROUTED_TTS_CANCEL_INVALID",
    "ROUTED_TTS_CANCEL_MISSING",
    "ROUTED_TTS_CANCEL_AMBIGUOUS",
    "ROUTED_TTS_CANCEL_EXPIRED",
    "ROUTED_TTS_CANCEL_TRANSPORT",
    "ROUTED_TTS_CANCEL_RESPONSE",
    "RoutedTtsCancellationOutcome",
    "RoutedTtsCancellationResult",
    "RoutedTtsCancellationError",
    "RoutedTtsCancelOutcome",
    "route_tts_cancellation",
    "route_tts_cancel",
]
