"""Focused contract tests for routed TTS dry-runs."""

from dataclasses import dataclass

from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION,
    ROUTED_TTS_DRY_RUN_INVALID,
    ROUTED_TTS_DRY_RUN_RESPONSE,
    ListenerLease,
    ListenerReservation,
    ReadyEvidence,
    RoutedTtsDryRunOutcome,
    RoutedTtsDryRunResult,
    route_tts_dry_run,
)
from agent_rocko.contract_spine.capability_invocation import CapabilityInvocation
from agent_rocko.adapters import TtsDryRunError, TtsDryRunResult
from agent_rocko.capability_directory import (
    CAPABILITY_LOOKUP_AMBIGUOUS,
    CAPABILITY_LOOKUP_MISSING,
    CAPABILITY_LOOKUP_SUCCESS,
)
from agent_rocko.contract_spine import CapabilityRegistration
from agent_rocko.contract_spine.ingress import InternalListenerEndpoint
from agent_rocko.internal_listener_authority import InternalListenerAuthorityState
from agent_rocko.tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_MISSING,
    TTS_ROUTE_SUCCESS,
    TtsRouteOutcome,
)


@dataclass
class _Response:
    payload: dict
    status_code: int = 200

    def json(self):
        return self.payload


class _Transport:
    def __init__(self, response=None, error=None):
        self.response = response or _Response({"accepted": True})
        self.error = error
        self.posts = []

    def post(self, url, json, **kwargs):
        self.posts.append((url, json))
        if self.error:
            raise self.error
        return self.response


def _registration(expiry=20):
    return CapabilityRegistration(
        1, "tts", "build-1", "instance-1", "voice", 1, expiry,
        InternalListenerEndpoint("127.0.0.1", 18443),
    )


def _invocation():
    return CapabilityInvocation(1, "tts", "build-1", "instance-1", "voice", "inv-1", {"text": "hello"})


def _route(monkeypatch, status, registration=None, transport=None):
    route_kind = {
        CAPABILITY_LOOKUP_SUCCESS: TTS_ROUTE_SUCCESS,
        CAPABILITY_LOOKUP_MISSING: TTS_ROUTE_MISSING,
        CAPABILITY_LOOKUP_AMBIGUOUS: TTS_ROUTE_AMBIGUOUS,
    }[status]
    monkeypatch.setattr(
        "agent_rocko.tts_dry_run_router.resolve_tts_route",
        lambda *args, **kwargs: TtsRouteOutcome(route_kind, status, registration),
    )
    return route_tts_dry_run(
        InternalListenerAuthorityState(), "tts", "build-1", "voice", 10,
        _invocation(), transport=transport or _Transport(),
    )


def test_success_converts_invocation_and_returns_typed_result(monkeypatch):
    transport = _Transport()
    routed = _route(monkeypatch, CAPABILITY_LOOKUP_SUCCESS, _registration(), transport)
    assert isinstance(routed, RoutedTtsDryRunOutcome)
    assert isinstance(routed.result, TtsDryRunResult)
    assert isinstance(routed.result, RoutedTtsDryRunResult)
    assert routed.error is None
    assert len(transport.posts) == 1
    assert transport.posts[0][1] == _invocation().as_dict()


def test_missing_issues_zero_posts(monkeypatch):
    transport = _Transport()
    routed = _route(monkeypatch, CAPABILITY_LOOKUP_MISSING, transport=transport)
    assert routed.kind.endswith("missing")
    assert routed.result is None and routed.error is None
    assert transport.posts == []


def test_ambiguous_issues_zero_posts(monkeypatch):
    transport = _Transport()
    routed = _route(monkeypatch, CAPABILITY_LOOKUP_AMBIGUOUS, transport=transport)
    assert routed.kind.endswith("ambiguous")
    assert transport.posts == []


def test_expired_is_distinct_and_issues_zero_posts(monkeypatch):
    state = InternalListenerAuthorityState()
    transport = _Transport()
    monkeypatch.setattr(
        "agent_rocko.tts_dry_run_router.resolve_tts_route",
        lambda *args, **kwargs: TtsRouteOutcome(TTS_ROUTE_EXPIRED, "expired"),
    )
    routed = route_tts_dry_run(state, "tts", "build-1", "voice", 10, _invocation(), transport=transport)
    assert routed.kind.endswith("expired")
    assert transport.posts == []


def test_unexpected_route_outcome_is_typed_invalid_not_missing(monkeypatch):
    transport = _Transport()
    monkeypatch.setattr(
        "agent_rocko.tts_dry_run_router.resolve_tts_route",
        lambda *args, **kwargs: TtsRouteOutcome("resolver_failure", "resolver failed"),
    )
    routed = route_tts_dry_run(
        InternalListenerAuthorityState(), "tts", "build-1", "voice", 10,
        _invocation(), transport=transport,
    )
    assert routed.kind == ROUTED_TTS_DRY_RUN_INVALID
    assert not routed.kind.endswith("missing")
    assert transport.posts == []


def test_expired_status_is_scoped_to_the_requested_instance(monkeypatch):
    expired = ListenerLease(
        LISTENER_LEASE_SCHEMA_VERSION,
        "tts",
        "build-1",
        "other-instance",
        "voice",
        1,
        10,
        InternalListenerEndpoint("127.0.0.1", 18443),
    )
    state = InternalListenerAuthorityState(
        reservations={
            "lease-other": ListenerReservation(
                "lease-other",
                "holder-other",
                expired,
                "committed",
                ReadyEvidence("lease-other", 1, 9),
            )
        }
    )
    transport = _Transport()
    routed = route_tts_dry_run(
        state,
        "tts",
        "build-1",
        "voice",
        10,
        _invocation(),
        transport=transport,
    )
    assert routed.kind.endswith("missing")
    assert transport.posts == []


def test_transport_failure_is_typed(monkeypatch):
    routed = _route(
        monkeypatch, CAPABILITY_LOOKUP_SUCCESS, _registration(),
        _Transport(error=RuntimeError("connection refused")),
    )
    assert routed.kind.endswith("transport")
    assert isinstance(routed.error, TtsDryRunError)
    assert routed.result is None


def test_http_failure_is_distinct_from_transport_failure(monkeypatch):
    routed = _route(
        monkeypatch,
        CAPABILITY_LOOKUP_SUCCESS,
        _registration(),
        _Transport(response=_Response({"error": "busy"}, status_code=503)),
    )
    assert routed.kind == ROUTED_TTS_DRY_RUN_RESPONSE
    assert isinstance(routed.error, TtsDryRunError)
    assert routed.error.code == "http_error"


def test_invalid_invocation_is_typed_and_issues_zero_posts():
    transport = _Transport()
    routed = route_tts_dry_run(
        InternalListenerAuthorityState(),
        "tts",
        "build-1",
        "voice",
        10,
        object(),
        transport=transport,
    )
    assert routed.kind == ROUTED_TTS_DRY_RUN_INVALID
    assert transport.posts == []


def test_mismatched_invocation_identity_is_typed_and_issues_zero_posts():
    transport = _Transport()
    routed = route_tts_dry_run(
        InternalListenerAuthorityState(),
        "tts",
        "other-build",
        "voice",
        10,
        _invocation(),
        transport=transport,
    )
    assert routed.kind == ROUTED_TTS_DRY_RUN_INVALID
    assert transport.posts == []


def test_router_symbols_exported_from_package():
    from agent_rocko import legacy_api as agent_rocko

    assert agent_rocko.route_tts_dry_run is route_tts_dry_run
    assert agent_rocko.RoutedTtsDryRunResult is TtsDryRunResult
