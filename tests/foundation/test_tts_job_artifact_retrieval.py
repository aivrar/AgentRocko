"""Deterministic exact-instance and caller-bound TTS artifact checks."""

from dataclasses import dataclass

import pytest

from agent_rocko.legacy_api import (
    CAPABILITY_REGISTRATION_SCHEMA_VERSION,
    LISTENER_LEASE_SCHEMA_VERSION,
    CapabilityRegistration,
    ListenerLease,
    ReadyEvidence,
    TTS_JOB_ARTIFACT_AMBIGUOUS,
    TTS_JOB_ARTIFACT_EXPIRED,
    TTS_JOB_ARTIFACT_INVALID,
    TTS_JOB_ARTIFACT_MISSING,
    TTS_JOB_ARTIFACT_RESPONSE,
    TTS_JOB_ARTIFACT_SUCCESS,
    TTS_JOB_ARTIFACT_TRANSPORT,
    TtsArtifactBytesError,
    TtsArtifactBytesResult,
    TtsArtifactContent,
    TtsIngressRoutingError,
    TtsJobArtifactOutcome,
    TtsJobLifecycleHandle,
    get_tts_job_artifact,
)
from agent_rocko.shared_ingress import SharedIngressGateway
from agent_rocko.tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_MISSING,
)


@dataclass
class Transport:
    calls: int = 0

    def get(self, url, **kwargs):
        self.calls += 1
        raise AssertionError(f"unexpected binary transport call: {url}")


def _gateway(tmp_path):
    return SharedIngressGateway.create(
        tmp_path / "ingress.json", gateway_id="g",
        endpoint={"host": "127.0.0.1", "port": 9},
    )


def _handle(registration=None):
    return TtsJobLifecycleHandle(
        "b", "i", "c", "model", "job", registration or {"endpoint": "exact"}
    )


def _call(tmp_path, transport, boundary, **kwargs):
    return get_tts_job_artifact(
        _handle(), _gateway(tmp_path), artifact_id="artifact", max_bytes=4,
        now=10, transport=transport, artifact_bytes=boundary, **kwargs,
    )


def _success(transport):
    transport.calls += 1
    return TtsArtifactBytesResult(
        "artifact", b"RIFF", TtsArtifactContent("audio/wav", 4)
    )


def test_success_preserves_exact_bytes_metadata_and_one_transport_call(tmp_path):
    transport = Transport()
    result = _call(tmp_path, transport, lambda *a, **k: _success(transport))
    assert isinstance(result, TtsJobArtifactOutcome)
    assert result.status == TTS_JOB_ARTIFACT_SUCCESS
    assert result.result.content == b"RIFF"
    assert result.result.metadata.media_type == "audio/wav"
    assert transport.calls == 1


@pytest.mark.parametrize(
    ("route_code", "expected"),
    [
        (TTS_ROUTE_MISSING, TTS_JOB_ARTIFACT_MISSING),
        (TTS_ROUTE_AMBIGUOUS, TTS_JOB_ARTIFACT_AMBIGUOUS),
        (TTS_ROUTE_EXPIRED, TTS_JOB_ARTIFACT_EXPIRED),
    ],
)
def test_shared_ingress_routing_and_readiness_failures_are_zero_call(
    tmp_path, route_code, expected
):
    transport = Transport()
    result = _call(
        tmp_path, transport,
        lambda *a, **k: TtsIngressRoutingError(route_code, "not routable"),
    )
    assert result.status == expected
    assert transport.calls == 0


def test_shared_ingress_registration_mismatch_is_missing_and_zero_call(tmp_path):
    transport = Transport()
    result = _call(
        tmp_path, transport,
        lambda *a, **k: TtsIngressRoutingError(TTS_ROUTE_MISSING, "pinned registration replaced"),
    )
    assert result.status == TTS_JOB_ARTIFACT_MISSING
    assert transport.calls == 0


def test_replaced_pinned_registration_is_rejected_before_production_transport(tmp_path):
    gateway = _gateway(tmp_path).reserve_backend(
        lease_id="lease:tts-1",
        holder_id="supervisor:tts-1",
        lease=ListenerLease(
            LISTENER_LEASE_SCHEMA_VERSION, "tts", "b", "i", "c", 1, 1000,
            {"host": "127.0.0.1", "port": 12001},
        ),
        now=10,
    ).commit_backend(
        lease_id="lease:tts-1",
        holder_id="supervisor:tts-1",
        evidence=ReadyEvidence("lease:tts-1", 1, 11),
        now=11,
    )
    replaced = CapabilityRegistration(
        CAPABILITY_REGISTRATION_SCHEMA_VERSION, "tts", "b", "i", "c", 2,
        1000, {"host": "127.0.0.1", "port": 12002},
    )
    transport = Transport()
    result = get_tts_job_artifact(
        TtsJobLifecycleHandle("b", "i", "c", "model", "job", replaced),
        gateway,
        artifact_id="artifact",
        max_bytes=4,
        now=12,
        transport=transport,
    )
    assert result.status == TTS_JOB_ARTIFACT_MISSING
    assert transport.calls == 0


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (TtsArtifactBytesError("http_error", "missing", "/artifact", 404), TTS_JOB_ARTIFACT_MISSING),
        (TtsArtifactBytesError("transport_failure", "offline", "/artifact"), TTS_JOB_ARTIFACT_TRANSPORT),
        (object(), TTS_JOB_ARTIFACT_RESPONSE),
    ],
)
def test_downstream_missing_transport_and_invalid_response_call_once(
    tmp_path, outcome, expected
):
    transport = Transport()

    def boundary(*args, **kwargs):
        transport.calls += 1
        return outcome

    result = _call(tmp_path, transport, boundary)
    assert result.status == expected
    assert transport.calls == 1


@pytest.mark.parametrize("artifact_id,max_bytes", [("", 4), ("artifact", 0), ("artifact", True)])
def test_invalid_caller_bounds_are_rejected_before_ingress(tmp_path, artifact_id, max_bytes):
    transport = Transport()
    result = get_tts_job_artifact(
        _handle(), _gateway(tmp_path), artifact_id=artifact_id, max_bytes=max_bytes,
        now=10, transport=transport,
        artifact_bytes=lambda *a, **k: (_ for _ in ()).throw(AssertionError()),
    )
    assert result.status == TTS_JOB_ARTIFACT_INVALID
    assert transport.calls == 0


def test_lifecycle_forwards_pinned_registration_for_exact_instance_isolation(tmp_path):
    """The byte boundary must receive the handle's pinned registration so its
    single resolution re-resolves the exact instance and rejects replacements."""
    transport = Transport()
    handle = _handle({"endpoint": "exact"})
    seen = {}

    def boundary(*args, **kwargs):
        seen.update(kwargs)
        return _success(transport)

    result = get_tts_job_artifact(
        handle, _gateway(tmp_path), artifact_id="artifact", max_bytes=4,
        now=10, transport=transport, artifact_bytes=boundary,
    )
    assert result.status == TTS_JOB_ARTIFACT_SUCCESS
    assert seen.get("expected_registration") == handle.registration
    assert transport.calls == 1
