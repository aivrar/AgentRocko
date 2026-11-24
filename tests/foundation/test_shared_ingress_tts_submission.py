"""Typed TTS synthesis submission routed through shared ingress."""

from dataclasses import dataclass
from pathlib import Path

from agent_rocko.legacy_api import (
    CAPABILITY_INVOCATION_SCHEMA_VERSION,
    LISTENER_LEASE_SCHEMA_VERSION,
    CapabilityInvocation,
    ListenerLease,
    ReadyEvidence,
    SharedIngressGateway,
    TtsIngressRoutingError,
    submit_tts_synthesis_through_ingress,
)
from agent_rocko.adapters import (
    TtsSynthesisSubmissionError,
    TtsSynthesisSubmissionRequest,
    TtsSynthesisSubmissionResult,
)


@dataclass
class Response:
    payload: object
    status_code: int = 200

    def json(self):
        return self.payload


class Transport:
    def __init__(
        self,
        response=Response(
            {
                "status": "submitted",
                "job_id": "job-42",
                "model": "voice",
                "total_chunks": 1,
                "stem": "hello",
                "output_format": "wav",
                "poll_url": "/api/jobs/job-42",
                "output_url": "/api/jobs/job-42/output",
            },
            202,
        ),
        error: Exception | None = None,
    ):
        self.response = response
        self.error = error
        self.posts = []

    def post(self, url, json, **kwargs):
        self.posts.append((url, json))
        if self.error:
            raise self.error
        return self.response


def _gateway(tmp_path: Path) -> SharedIngressGateway:
    gateway = SharedIngressGateway.create(
        tmp_path / "ingress.json", gateway_id="g", endpoint={"host": "127.0.0.1", "port": 9999}
    )
    for index, (instance_id, port) in enumerate((("one", 12001), ("two", 12002))):
        lease = ListenerLease(
            LISTENER_LEASE_SCHEMA_VERSION, "tts", "build", instance_id,
            "synthesize", 1, 100, {"host": "127.0.0.1", "port": port},
        )
        lease_id = f"lease:{instance_id}"
        now = 10 + index * 2
        gateway = gateway.reserve_backend(lease_id=lease_id, holder_id=instance_id, lease=lease, now=now)
        gateway = gateway.commit_backend(
            lease_id=lease_id, holder_id=instance_id,
            evidence=ReadyEvidence(lease_id, 1, now + 1), now=now + 1,
        )
    return gateway


def _request(instance_id="two"):
    return TtsSynthesisSubmissionRequest(
        "voice",
        CapabilityInvocation(
            CAPABILITY_INVOCATION_SCHEMA_VERSION, "tts", "build", instance_id,
            "synthesize", "invoke-1", {"text": "hello"},
        ),
    )


def _ambiguous_gateway(tmp_path: Path) -> SharedIngressGateway:
    gateway = _gateway(tmp_path)
    lease = ListenerLease(
        LISTENER_LEASE_SCHEMA_VERSION, "tts", "build", "two",
        "synthesize", 2, 100, {"host": "127.0.0.1", "port": 12003},
    )
    gateway = gateway.reserve_backend(
        lease_id="lease:two:duplicate", holder_id="two", lease=lease, now=15
    )
    return gateway.commit_backend(
        lease_id="lease:two:duplicate", holder_id="two",
        evidence=ReadyEvidence("lease:two:duplicate", 2, 16), now=16,
    )


def test_submission_routes_to_only_the_exact_instance(tmp_path):
    transport = Transport()

    outcome = submit_tts_synthesis_through_ingress(
        _gateway(tmp_path), _request(), now=20, transport=transport
    )

    assert isinstance(outcome, TtsSynthesisSubmissionResult)
    assert transport.posts == [
        ("http://127.0.0.1:12002/api/tts/voice/submit", _request().invocation.payload)
    ]


def test_route_failures_are_typed_and_never_post(tmp_path):
    for gateway, request, now, code in (
        (_gateway(tmp_path), _request("missing"), 20, "tts_route_missing"),
        (_gateway(tmp_path), _request(), -1, "tts_route_invalid"),
        (_ambiguous_gateway(tmp_path), _request(), 20, "tts_route_ambiguous"),
        (_gateway(tmp_path), _request("one"), 100, "tts_route_expired"),
        (_gateway(tmp_path), object(), 20, "tts_route_invalid"),
    ):
        transport = Transport()
        outcome = submit_tts_synthesis_through_ingress(
            gateway, request, now=now, transport=transport
        )
        assert isinstance(outcome, TtsIngressRoutingError)
        assert outcome.code == code
        assert transport.posts == []


def test_submission_preserves_typed_adapter_errors(tmp_path):
    for transport, code in (
        (Transport(Response({}, 422)), "http_error"),
        (Transport(Response([], 202)), "malformed_response"),
        (Transport(error=OSError("offline")), "transport_failure"),
    ):
        outcome = submit_tts_synthesis_through_ingress(
            _gateway(tmp_path), _request(), now=20, transport=transport
        )
        assert isinstance(outcome, TtsSynthesisSubmissionError)
        assert outcome.code == code
        assert len(transport.posts) == 1
