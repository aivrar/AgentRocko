"""Route a committed capability registration into the TTS dry-run adapter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .adapters import PostTransport, TtsDryRunAdapter, TtsDryRunError, TtsDryRunResult
from .contract_spine import CapabilityInvocation
from .internal_listener_authority import InternalListenerAuthorityState
from .tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_INVALID,
    TTS_ROUTE_MISSING,
    TTS_ROUTE_SUCCESS,
    resolve_tts_route,
)

ROUTED_TTS_DRY_RUN_SUCCESS = "routed_tts_dry_run_success"
ROUTED_TTS_DRY_RUN_INVALID = "routed_tts_dry_run_invalid"
ROUTED_TTS_DRY_RUN_MISSING = "routed_tts_dry_run_missing"
ROUTED_TTS_DRY_RUN_AMBIGUOUS = "routed_tts_dry_run_ambiguous"
ROUTED_TTS_DRY_RUN_EXPIRED = "routed_tts_dry_run_expired"
ROUTED_TTS_DRY_RUN_TRANSPORT = "routed_tts_dry_run_transport"
ROUTED_TTS_DRY_RUN_RESPONSE = "routed_tts_dry_run_response"


@dataclass(frozen=True)
class RoutedTtsDryRunOutcome:
    """Deterministic result of resolving and invoking one TTS capability."""

    kind: str
    detail: str
    result: Optional[TtsDryRunResult] = None
    error: Optional[TtsDryRunError] = None


RoutedTtsDryRunResult = TtsDryRunResult
RoutedTtsDryRunError = TtsDryRunError


def route_tts_dry_run(
    state: InternalListenerAuthorityState,
    service_id: str,
    build_id: str,
    capability_id: str,
    now: int,
    invocation: CapabilityInvocation,
    *,
    transport: PostTransport,
) -> RoutedTtsDryRunOutcome:
    """Resolve one live registration and invoke the existing typed adapter."""
    if not isinstance(invocation, CapabilityInvocation):
        return RoutedTtsDryRunOutcome(
            ROUTED_TTS_DRY_RUN_INVALID,
            "invocation must be a CapabilityInvocation",
        )
    if service_id != "tts":
        return RoutedTtsDryRunOutcome(
            ROUTED_TTS_DRY_RUN_INVALID,
            "service_id must be 'tts'",
        )
    if (
        invocation.service_id != service_id
        or invocation.build_id != build_id
        or invocation.capability_id != capability_id
    ):
        return RoutedTtsDryRunOutcome(
            ROUTED_TTS_DRY_RUN_INVALID,
            "invocation identity does not match requested capability",
        )
    resolved = resolve_tts_route(
        state,
        build_id=build_id,
        instance_id=invocation.instance_id,
        capability_id=capability_id,
        now=now,
    )
    if resolved.kind != TTS_ROUTE_SUCCESS or resolved.registration is None:
        kind = {
            TTS_ROUTE_INVALID: ROUTED_TTS_DRY_RUN_INVALID,
            TTS_ROUTE_MISSING: ROUTED_TTS_DRY_RUN_MISSING,
            TTS_ROUTE_AMBIGUOUS: ROUTED_TTS_DRY_RUN_AMBIGUOUS,
            TTS_ROUTE_EXPIRED: ROUTED_TTS_DRY_RUN_EXPIRED,
        }.get(resolved.kind, ROUTED_TTS_DRY_RUN_INVALID)
        return RoutedTtsDryRunOutcome(kind, resolved.detail)

    registration = resolved.registration
    endpoint = f"http://{registration.endpoint.host}:{registration.endpoint.port}"
    outcome = TtsDryRunAdapter(endpoint, transport).invoke(capability_id, invocation)
    if isinstance(outcome, TtsDryRunResult):
        return RoutedTtsDryRunOutcome(ROUTED_TTS_DRY_RUN_SUCCESS, "TTS dry-run succeeded", result=outcome)
    if outcome.code == "invalid_input":
        kind, detail = ROUTED_TTS_DRY_RUN_INVALID, "TTS dry-run input was rejected"
    elif outcome.code == "transport_failure":
        kind, detail = ROUTED_TTS_DRY_RUN_TRANSPORT, "TTS dry-run transport failed"
    else:
        kind, detail = ROUTED_TTS_DRY_RUN_RESPONSE, "TTS dry-run response was rejected"
    return RoutedTtsDryRunOutcome(
        kind,
        detail,
        error=outcome,
    )


__all__ = [
    "ROUTED_TTS_DRY_RUN_SUCCESS", "ROUTED_TTS_DRY_RUN_INVALID",
    "ROUTED_TTS_DRY_RUN_MISSING",
    "ROUTED_TTS_DRY_RUN_AMBIGUOUS", "ROUTED_TTS_DRY_RUN_EXPIRED",
    "ROUTED_TTS_DRY_RUN_TRANSPORT", "ROUTED_TTS_DRY_RUN_RESPONSE",
    "RoutedTtsDryRunOutcome",
    "RoutedTtsDryRunResult", "RoutedTtsDryRunError", "route_tts_dry_run",
]
