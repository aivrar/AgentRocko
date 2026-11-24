from dataclasses import dataclass
from pathlib import Path

from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION, ListenerLease, ReadyEvidence, SharedIngressGateway,
    TtsCancellationError, TtsCancellationResult, TtsIngressRoutingError,
    cancel_tts_through_ingress,
)


@dataclass
class Response:
    payload: object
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


def gateway(tmp_path: Path) -> SharedIngressGateway:
    root = SharedIngressGateway.create(tmp_path / "ingress.json", gateway_id="g",
                                       endpoint={"host": "127.0.0.1", "port": 9999})
    lease = ListenerLease(LISTENER_LEASE_SCHEMA_VERSION, "tts", "build", "one",
                          "management", 1, 100, {"host": "127.0.0.1", "port": 12001})
    root = root.reserve_backend(lease_id="l", holder_id="h", lease=lease, now=10)
    return root.commit_backend(lease_id="l", holder_id="h",
                               evidence=ReadyEvidence("l", 1, 11), now=11)


def args(root):
    return dict(gateway=root, build_id="build", instance_id="one", capability_id="management", now=20)


def test_shared_ingress_preserves_typed_adapter_result_and_transport(tmp_path):
    transport = Transport(Response({"cancelled": True, "job_id": "job-1"}))
    outcome = cancel_tts_through_ingress(**args(gateway(tmp_path)), model="voice",
                                         job_id="job-1", transport=transport)
    assert isinstance(outcome.result, TtsCancellationResult)
    assert outcome.error is None
    assert transport.posts == [("http://127.0.0.1:12001/api/tts/voice/cancel", {"job_id": "job-1"})]


def test_shared_ingress_preserves_typed_response_error(tmp_path):
    outcome = cancel_tts_through_ingress(**args(gateway(tmp_path)), model="voice",
                                         transport=Transport(Response([], 200)))
    assert isinstance(outcome.error, TtsCancellationError)
    assert outcome.error.code == "malformed_response"


def test_shared_ingress_preserves_typed_transport_error(tmp_path):
    transport = FailingTransport()
    outcome = cancel_tts_through_ingress(**args(gateway(tmp_path)), model="voice",
                                         transport=transport)
    assert outcome.kind == "routed_tts_cancel_transport"
    assert isinstance(outcome.error, TtsCancellationError)
    assert outcome.error.code == "transport_failure"
    assert transport.posts == [("http://127.0.0.1:12001/api/tts/voice/cancel", {})]


def test_shared_ingress_route_failure_is_typed_and_does_not_post(tmp_path):
    transport = Transport()
    values = args(gateway(tmp_path))
    values["instance_id"] = "missing"
    outcome = cancel_tts_through_ingress(**values, model="voice", transport=transport)
    assert outcome.kind.endswith("missing")
    assert transport.posts == []


def test_shared_ingress_rejects_non_gateway_without_launching_or_media(tmp_path):
    transport = Transport()
    outcome = cancel_tts_through_ingress(object(), build_id="build", instance_id="one",
                                         capability_id="management", model="voice", now=20,
                                         transport=transport)
    assert isinstance(outcome, TtsIngressRoutingError)
    assert outcome.code == "tts_route_invalid"
    assert transport.posts == []
