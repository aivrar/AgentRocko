"""Focused exact-instance cancellation coverage for the TTS lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_rocko import legacy_api as agent_rocko
from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION,
    ListenerLease,
    ReadyEvidence,
    SharedIngressGateway,
)
from agent_rocko.shared_ingress_tts import TtsIngressRoutingError
from agent_rocko.tts_cancel_router import (
    ROUTED_TTS_CANCEL_RESPONSE,
    ROUTED_TTS_CANCEL_SUCCESS,
    ROUTED_TTS_CANCEL_TRANSPORT,
)
from agent_rocko.tts_job_lifecycle import (
    TTS_JOB_CANCEL_RESPONSE,
    TTS_JOB_CANCEL_SUCCESS,
    TTS_JOB_CANCEL_TRANSPORT,
    TtsJobLifecycleHandle,
    cancel_tts_job,
)
from agent_rocko.tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_INVALID,
    TTS_ROUTE_MISSING,
    TTS_ROUTE_SUCCESS,
    resolve_tts_route,
)


@dataclass
class RouteOutcome:
    kind: str
    registration: object | None = None
    detail: str = "route result"


@dataclass
class CancellationOutcome:
    kind: str
    detail: str = "cancellation result"


def _handle(registration: object = None) -> TtsJobLifecycleHandle:
    return TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="instance-1",
        capability_id="tts",
        model="raw/model name",
        job_id="raw/job id?",
        registration=registration or {"endpoint": "pinned"},
    )


def _gateway(tmp_path: Path) -> SharedIngressGateway:
    gateway = SharedIngressGateway.create(
        tmp_path / "ingress.json",
        gateway_id="gateway",
        endpoint={"host": "127.0.0.1", "port": 9999},
    )
    lease = ListenerLease(
        LISTENER_LEASE_SCHEMA_VERSION,
        "tts",
        "build-1",
        "instance-1",
        "tts",
        1,
        100,
        {"host": "127.0.0.1", "port": 12001},
    )
    gateway = gateway.reserve_backend(
        lease_id="lease", holder_id="holder", lease=lease, now=10
    )
    return gateway.commit_backend(
        lease_id="lease",
        holder_id="holder",
        evidence=ReadyEvidence("lease", 1, 11),
        now=11,
    )


class Transport:
    def __init__(self, payload: object = None) -> None:
        self.payload = {"cancelled": True, "job_id": "raw/job id?"} if payload is None else payload
        self.posts: list[tuple[str, object]] = []

    def post(self, url: str, json: object, **kwargs: object) -> "Response":
        self.posts.append((url, json))
        return Response(self.payload)


@dataclass
class Response:
    payload: object
    status_code: int = 200

    def json(self) -> object:
        return self.payload


def test_cancel_reuses_pinned_registration_and_forwards_raw_exact_job(tmp_path: Path) -> None:
    handle = _handle()
    gateway = _gateway(tmp_path)
    calls: list[dict[str, Any]] = []

    def route(state: object, **kwargs: Any) -> RouteOutcome:
        calls.append({"kind": "route", **kwargs})
        return RouteOutcome(TTS_ROUTE_SUCCESS, {"endpoint": "pinned"})

    def cancellation(received_gateway: object, **kwargs: Any) -> CancellationOutcome:
        assert received_gateway is gateway
        calls.append({"kind": "cancellation", **kwargs})
        return CancellationOutcome(ROUTED_TTS_CANCEL_SUCCESS)

    outcome = cancel_tts_job(
        handle, gateway, now=20, transport=Transport(), cancellation=cancellation, route=route
    )

    assert outcome.status == TTS_JOB_CANCEL_SUCCESS
    assert outcome.result is not None
    assert len(calls) == 2
    assert calls[0]["now"] == 20
    assert calls[1]["model"] == "raw/model name"
    assert calls[1]["job_id"] == "raw/job id?"


def test_cancel_isolates_siblings_by_handle_identity(tmp_path: Path) -> None:
    first, second = _handle({"endpoint": "one"}), _handle({"endpoint": "two"})
    gateway = _gateway(tmp_path)
    received: list[dict[str, Any]] = []

    def route(state: object, **kwargs: Any) -> RouteOutcome:
        return RouteOutcome(TTS_ROUTE_SUCCESS, {"endpoint": "one"})

    def cancellation(received_gateway: object, **kwargs: Any) -> CancellationOutcome:
        received.append(kwargs)
        return CancellationOutcome(ROUTED_TTS_CANCEL_SUCCESS)

    transport = Transport()
    cancel_tts_job(
        first, gateway, now=20, transport=transport,
        cancellation=cancellation, route=route,
    )
    assert received == [{
        "build_id": first.build_id, "instance_id": first.instance_id,
        "capability_id": first.capability_id, "model": first.model,
        "job_id": first.job_id, "now": 20, "transport": transport,
    }]
    assert second.registration == {"endpoint": "two"}


def test_route_and_registration_failures_never_call_cancellation(tmp_path: Path) -> None:
    handle = _handle()
    gateway = _gateway(tmp_path)
    for route_kind in (TTS_ROUTE_MISSING, TTS_ROUTE_AMBIGUOUS, TTS_ROUTE_EXPIRED, TTS_ROUTE_INVALID):
        calls: list[dict[str, Any]] = []
        outcome = cancel_tts_job(
            handle, gateway, now=20, transport=Transport(),
            cancellation=lambda received_gateway, **kwargs: calls.append(kwargs),
            route=lambda state, **kwargs: RouteOutcome(route_kind),
        )
        assert outcome.status == route_kind
        assert isinstance(outcome.error, TtsIngressRoutingError)
        assert calls == []

    calls = []
    outcome = cancel_tts_job(
        handle, gateway, now=20, transport=Transport(),
        cancellation=lambda received_gateway, **kwargs: calls.append(kwargs),
        route=lambda state, **kwargs: RouteOutcome(TTS_ROUTE_SUCCESS, {"endpoint": "replacement"}),
    )
    assert outcome.status == TTS_ROUTE_MISSING
    assert calls == []


def test_typed_transport_and_response_failures_are_one_call_and_preserved(tmp_path: Path) -> None:
    handle = _handle()
    gateway = _gateway(tmp_path)
    for kind, expected in (
        (ROUTED_TTS_CANCEL_TRANSPORT, TTS_JOB_CANCEL_TRANSPORT),
        (ROUTED_TTS_CANCEL_RESPONSE, TTS_JOB_CANCEL_RESPONSE),
    ):
        calls: list[dict[str, Any]] = []
        failure = CancellationOutcome(kind)
        outcome = cancel_tts_job(
            handle, gateway, now=20, transport=Transport(),
            cancellation=lambda received_gateway, **kwargs: (calls.append(kwargs), failure)[1],
            route=lambda state, **kwargs: RouteOutcome(TTS_ROUTE_SUCCESS, {"endpoint": "pinned"}),
        )
        assert outcome.status == expected
        assert outcome.error is failure
        assert len(calls) == 1


def test_default_composition_resolves_then_cancels_exact_raw_job_once(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    registration = resolve_tts_route(
        gateway.authority,
        build_id="build-1",
        instance_id="instance-1",
        capability_id="tts",
        now=20,
    ).registration
    assert registration is not None
    handle = TtsJobLifecycleHandle(
        build_id="build-1",
        instance_id="instance-1",
        capability_id="tts",
        model="voice",
        job_id="raw/job id?",
        registration=registration,
    )
    transport = Transport()

    outcome = cancel_tts_job(handle, gateway, now=20, transport=transport)

    assert outcome.status == TTS_JOB_CANCEL_SUCCESS
    assert transport.posts == [
        ("http://127.0.0.1:12001/api/tts/voice/cancel", {"job_id": "raw/job id?"})
    ]


def test_package_exports_the_single_lifecycle_cancellation_entry_point() -> None:
    assert agent_rocko.cancel_tts_job is cancel_tts_job
    assert agent_rocko.TtsJobCancellationOutcome.__module__ == "agent_rocko.tts_job_lifecycle"
