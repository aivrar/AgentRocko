from dataclasses import dataclass
from pathlib import Path

from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION, ListenerLease, ListenerReservation, ReadyEvidence,
    InternalListenerAuthorityState, SharedIngressGateway, ROUTED_TTS_CANCEL_AMBIGUOUS,
    ROUTED_TTS_CANCEL_EXPIRED, ROUTED_TTS_CANCEL_INVALID, ROUTED_TTS_CANCEL_MISSING,
    ROUTED_TTS_CANCEL_SUCCESS, route_tts_cancellation,
)
from agent_rocko.contract_spine.ingress import InternalListenerEndpoint


@dataclass
class Response:
    payload: dict
    status_code: int = 200

    def json(self):
        return self.payload


class Transport:
    def __init__(self, response=None):
        self.response = response or Response({"cancelled": True})
        self.posts = []

    def post(self, url, json, **kwargs):
        self.posts.append((url, json))
        return self.response


class FailingTransport(Transport):
    def post(self, url, json, **kwargs):
        self.posts.append((url, json))
        raise OSError("offline")


def lease(instance, port, expiry=100):
    return ListenerLease(LISTENER_LEASE_SCHEMA_VERSION, "tts", "build", instance,
                         "management", 1, expiry, InternalListenerEndpoint("127.0.0.1", port))


def state(*leases):
    return InternalListenerAuthorityState(reservations={
        f"lease-{item.instance_id}-{item.endpoint.port}": ListenerReservation(
            f"lease-{item.instance_id}-{item.endpoint.port}", "holder", item,
            "committed", ReadyEvidence(f"lease-{item.instance_id}-{item.endpoint.port}", item.generation, 10),
        ) for item in leases
    })


def call(authority, transport, **kwargs):
    values = dict(build_id="build", instance_id="one", capability_id="management",
                  model="voice", now=20)
    values.update(kwargs)
    return route_tts_cancellation(authority, transport=transport, **values)


def test_success_selects_exact_instance_among_siblings_and_posts_once():
    transport = Transport()
    outcome = call(state(lease("one", 12001), lease("two", 12002)), transport)
    assert outcome.kind == ROUTED_TTS_CANCEL_SUCCESS
    assert outcome.result.route == "/api/tts/voice/cancel"
    assert transport.posts == [("http://127.0.0.1:12001/api/tts/voice/cancel", {})]


def test_invalid_identity_and_request_issue_zero_posts():
    for kwargs in ({"build_id": ""}, {"instance_id": ""}, {"capability_id": ""},
                   {"model": "voice/x"}, {"job_id": 0}):
        transport = Transport()
        outcome = call(state(lease("one", 12001)), transport, **kwargs)
        assert outcome.kind == ROUTED_TTS_CANCEL_INVALID
        assert transport.posts == []


def test_missing_ambiguous_and_expired_routes_issue_zero_posts():
    cases = [
        (state(), ROUTED_TTS_CANCEL_MISSING, {}),
        (state(lease("one", 12001), lease("one", 12002)), ROUTED_TTS_CANCEL_AMBIGUOUS, {}),
        (state(lease("one", 12001, expiry=10)), ROUTED_TTS_CANCEL_EXPIRED, {"now": 20}),
    ]
    for authority, expected, kwargs in cases:
        transport = Transport()
        assert call(authority, transport, **kwargs).kind == expected
        assert transport.posts == []


def test_expired_sibling_does_not_misclassify_requested_missing_route():
    transport = Transport()
    outcome = call(state(lease("other", 12001, expiry=10)), transport, instance_id="one")
    assert outcome.kind == ROUTED_TTS_CANCEL_MISSING
    assert transport.posts == []


def test_restored_listener_is_not_routable_until_fresh_readiness(tmp_path: Path):
    checkpoint = tmp_path / "cancel-restart.json"
    gateway = SharedIngressGateway.create(
        checkpoint, gateway_id="g", endpoint={"host": "127.0.0.1", "port": 9999}
    )
    original = lease("one", 12001)
    gateway = gateway.reserve_backend(lease_id="l", holder_id="h", lease=original, now=10)
    gateway = gateway.commit_backend(
        lease_id="l", holder_id="h", evidence=ReadyEvidence("l", 1, 11), now=11
    )
    restored = SharedIngressGateway.recover_after_restart(
        checkpoint, live_processes=("tts:build:one",), live_listeners=(original,), now=20
    )
    transport = Transport()
    outcome = call(restored.authority, transport, now=20)
    assert outcome.kind == ROUTED_TTS_CANCEL_MISSING
    assert transport.posts == []


def test_response_failure_is_distinct_after_one_post():
    transport = Transport(Response({}, 503))
    outcome = call(state(lease("one", 12001)), transport)
    assert outcome.kind.endswith("response")
    assert len(transport.posts) == 1


def test_transport_failure_is_distinct_after_one_post():
    transport = FailingTransport()
    outcome = call(state(lease("one", 12001)), transport)
    assert outcome.kind == "routed_tts_cancel_transport"
    assert outcome.error.code == "transport_failure"
    assert transport.posts == [("http://127.0.0.1:12001/api/tts/voice/cancel", {})]
