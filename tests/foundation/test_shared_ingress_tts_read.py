"""Read-only TTS operations composed through shared ingress."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION,
    ListenerLease,
    ReadyEvidence,
    SharedIngressGateway,
    TtsDevicesError,
    TtsDevicesResult,
    TtsArtifactBytesError,
    TtsArtifactBytesResult,
    TtsArtifactMetadataResult,
    TtsDiscoveryRequest,
    TtsDiscoveryResult,
    TtsIngressRoutingError,
    TtsSchemaError,
    TtsSchemaResult,
    discover_tts_through_ingress,
    get_tts_artifact_metadata_through_ingress,
    get_tts_artifact_bytes_through_ingress,
    get_tts_devices_through_ingress,
    get_tts_schema_through_ingress,
    invoke_tts_dry_run_through_ingress,
)


@dataclass
class _Response:
    payload: object
    status_code: int = 200

    def json(self) -> object:
        return self.payload


@dataclass
class _BytesResponse:
    content: bytes
    headers: dict[str, str]
    status_code: int = 200


class _Transport:
    def __init__(self, responses: dict[str, _Response]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def get(self, url: str, **kwargs: object) -> _Response:
        self.calls.append(url)
        return self.responses[url]


class _FailingTransport:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def get(self, url: str, **kwargs: object) -> _Response:
        self.calls.append(url)
        raise ConnectionError("connection refused")


def _lease(instance_id: str, port: int) -> ListenerLease:
    return ListenerLease(
        schema_version=LISTENER_LEASE_SCHEMA_VERSION,
        service_id="tts",
        build_id="tts-build",
        instance_id=instance_id,
        capability_id="management",
        generation=1,
        expiry=1_000,
        endpoint={"host": "127.0.0.1", "port": port},
    )


def _add_backend(
    gateway: SharedIngressGateway,
    *,
    instance_id: str,
    port: int,
    now: int,
) -> tuple[SharedIngressGateway, ListenerLease]:
    lease = _lease(instance_id, port)
    lease_id = f"lease:{instance_id}"
    holder_id = f"supervisor:{instance_id}"
    gateway = gateway.reserve_backend(
        lease_id=lease_id,
        holder_id=holder_id,
        lease=lease,
        now=now,
    )
    gateway = gateway.commit_backend(
        lease_id=lease_id,
        holder_id=holder_id,
        evidence=ReadyEvidence(lease_id, lease.generation, now + 1),
        now=now + 1,
    )
    return gateway, lease


def _gateway(tmp_path: Path) -> SharedIngressGateway:
    gateway = SharedIngressGateway.create(
        tmp_path / "tts-read.json",
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    gateway, _ = _add_backend(gateway, instance_id="tts-1", port=12001, now=10)
    gateway, _ = _add_backend(gateway, instance_id="tts-2", port=12002, now=12)
    return gateway


def _route_args(gateway: SharedIngressGateway) -> dict[str, object]:
    return {
        "gateway": gateway,
        "build_id": "tts-build",
        "instance_id": "tts-2",
        "capability_id": "management",
        "now": 14,
    }


def test_discovery_uses_exact_instance_and_preserves_query(tmp_path: Path) -> None:
    base = "http://127.0.0.1:12002"
    responses = {
        base + "/health": _Response({"status": "ok"}),
        base + "/api/live": _Response({"ok": True}),
        base + "/api/ready?timeout=5&model=voice+one": _Response({"ready": True}),
        base + "/api/models": _Response({"models": ["voice-one"]}),
        base + "/api/models/status": _Response({"models": ["voice-one"]}),
        base + "/api/capabilities": _Response({"capabilities": ["tts"]}),
    }
    transport = _Transport(responses)
    outcome = discover_tts_through_ingress(
        **_route_args(_gateway(tmp_path)),
        transport=transport,
        request=TtsDiscoveryRequest("voice one", 5),
    )

    assert isinstance(outcome, TtsDiscoveryResult)
    assert outcome.engines == ("voice-one",)
    assert transport.calls == list(responses)
    assert all(call.startswith(base) for call in transport.calls)


def test_devices_and_schema_preserve_native_typed_results(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    base = "http://127.0.0.1:12002"
    device_transport = _Transport(
        {
            base + "/api/devices": _Response(
                {
                    "devices": [
                        {
                            "id": "cuda:0",
                            "name": "RTX",
                            "vram_total_mb": 24_000,
                            "vram_free_mb": 20_000,
                            "workers": [],
                        }
                    ]
                }
            )
        }
    )
    devices = get_tts_devices_through_ingress(
        **_route_args(gateway), transport=device_transport
    )
    assert isinstance(devices, TtsDevicesResult)
    assert devices.devices[0].id == "cuda:0"

    schema_transport = _Transport(
        {base + "/api/schema/tts/voice-one": _Response({"type": "object"})}
    )
    schema = get_tts_schema_through_ingress(
        **_route_args(gateway), transport=schema_transport, model="voice-one"
    )
    assert isinstance(schema, TtsSchemaResult)
    assert schema.model == "voice-one"


def test_artifact_metadata_uses_exact_ready_instance(tmp_path: Path) -> None:
    base = "http://127.0.0.1:12002"
    artifact_id = "job /?%"
    transport = _Transport(
        {
            base + "/api/jobs/job%20%2F%3F%25/output/info": _Response(
                {
                    "job_id": artifact_id,
                    "filename": "speech.wav",
                    "path": "/outputs/speech.wav",
                    "format": "wav",
                    "size_bytes": 400,
                    "artifact": {
                        "path": "/outputs/speech.wav",
                        "ref": f"tts://jobs/{artifact_id}/output",
                        "media_type": "audio",
                        "mime": "audio/wav",
                        "metadata": {"job_id": artifact_id},
                    },
                }
            )
        }
    )

    outcome = get_tts_artifact_metadata_through_ingress(
        **_route_args(_gateway(tmp_path)),
        artifact_id=artifact_id,
        transport=transport,
    )

    assert isinstance(outcome, TtsArtifactMetadataResult)
    assert outcome.artifact_id == artifact_id
    assert transport.calls == [base + "/api/jobs/job%20%2F%3F%25/output/info"]


def test_artifact_bytes_use_exact_ready_instance_and_preserve_metadata(
    tmp_path: Path,
) -> None:
    base = "http://127.0.0.1:12002"
    artifact_id = "job /?%"
    payload = b"\x00RIFF\xff\x10"
    transport = _Transport(
        {
            base + "/api/jobs/job%20%2F%3F%25/output": _BytesResponse(
                payload,
                {"Content-Type": "audio/wav; charset=binary", "Content-Length": "7"},
            )
        }
    )

    outcome = get_tts_artifact_bytes_through_ingress(
        **_route_args(_gateway(tmp_path)),
        artifact_id=artifact_id,
        max_bytes=7,
        transport=transport,
    )

    assert isinstance(outcome, TtsArtifactBytesResult)
    assert outcome.content is payload
    assert outcome.metadata.media_type == "audio/wav"
    assert outcome.metadata.content_length == 7
    assert transport.calls == [base + "/api/jobs/job%20%2F%3F%25/output"]


def test_artifact_bytes_rejected_routes_issue_zero_reads(tmp_path: Path) -> None:
    transport = _Transport({})
    outcome = get_tts_artifact_bytes_through_ingress(
        _gateway(tmp_path),
        build_id="tts-build",
        instance_id="tts-3",
        capability_id="management",
        artifact_id="job-1",
        max_bytes=8,
        now=14,
        transport=transport,
    )
    assert isinstance(outcome, TtsIngressRoutingError)
    assert transport.calls == []


def test_artifact_bytes_preserve_size_and_adapter_errors(tmp_path: Path) -> None:
    base = "http://127.0.0.1:12002"
    oversized = _Transport(
        {
            base + "/api/jobs/job-1/output": _BytesResponse(
                b"12345", {"content-type": "audio/wav", "content-length": "5"}
            )
        }
    )
    outcome = get_tts_artifact_bytes_through_ingress(
        **_route_args(_gateway(tmp_path)),
        artifact_id="job-1",
        max_bytes=4,
        transport=oversized,
    )
    assert isinstance(outcome, TtsArtifactBytesError)
    assert outcome.code == "oversized_response"
    assert outcome.route == "/api/jobs/job-1/output"
    assert not isinstance(outcome, TtsIngressRoutingError)


def test_artifact_metadata_rejected_routes_issue_zero_reads(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    for route_args in (
        {"build_id": "tts-build", "instance_id": "", "capability_id": "management", "now": 14},
        {"build_id": "tts-build", "instance_id": "tts-3", "capability_id": "management", "now": 14},
        {"build_id": "other-build", "instance_id": "tts-2", "capability_id": "management", "now": 14},
        {"build_id": "tts-build", "instance_id": "tts-2", "capability_id": "management", "now": 1_001},
    ):
        transport = _Transport({})
        outcome = get_tts_artifact_metadata_through_ingress(
            gateway,
            **route_args,
            artifact_id="job-1",
            transport=transport,
        )
        assert isinstance(outcome, TtsIngressRoutingError)
        assert transport.calls == []


def test_adapter_response_error_is_not_collapsed_into_routing_error(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    transport = _Transport(
        {"http://127.0.0.1:12002/api/schema/tts": _Response({}, 503)}
    )
    outcome = get_tts_schema_through_ingress(
        **_route_args(gateway), transport=transport
    )
    assert isinstance(outcome, TtsSchemaError)
    assert outcome.code == "http_error"
    assert not isinstance(outcome, TtsIngressRoutingError)


def test_restart_requires_fresh_readiness_before_any_read(tmp_path: Path) -> None:
    checkpoint = tmp_path / "tts-restart-read.json"
    gateway = SharedIngressGateway.create(
        checkpoint,
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    gateway, lease = _add_backend(gateway, instance_id="tts-1", port=12001, now=10)
    recovered = SharedIngressGateway.recover_after_restart(
        checkpoint,
        live_processes=("tts:tts-build:tts-1",),
        live_listeners=(lease,),
        now=20,
    )
    transport = _Transport({})
    outcome = get_tts_devices_through_ingress(
        recovered,
        build_id="tts-build",
        instance_id="tts-1",
        capability_id="management",
        now=20,
        transport=transport,
    )
    assert isinstance(outcome, TtsIngressRoutingError)
    assert outcome.code.endswith("missing")
    assert transport.calls == []


def test_invalid_route_input_issues_zero_reads(tmp_path: Path) -> None:
    transport = _Transport({})
    outcome = get_tts_schema_through_ingress(
        _gateway(tmp_path),
        build_id="tts-build",
        instance_id="",
        capability_id="management",
        now=14,
        transport=transport,
    )
    assert isinstance(outcome, TtsIngressRoutingError)
    assert outcome.code.endswith("invalid")
    assert transport.calls == []


def test_public_dry_run_ingress_invalid_arguments_are_typed(tmp_path: Path) -> None:
    gateway = _gateway(tmp_path)
    outcome = invoke_tts_dry_run_through_ingress(
        gateway, object(), now=14, transport=lambda *args, **kwargs: None
    )
    assert outcome.kind.endswith("invalid")
    outcome = invoke_tts_dry_run_through_ingress(
        object(), object(), now=14, transport=lambda *args, **kwargs: None
    )
    assert outcome.kind.endswith("invalid")


def test_missing_instance_route_issues_zero_reads(tmp_path: Path) -> None:
    transport = _Transport({})
    outcome = get_tts_devices_through_ingress(
        _gateway(tmp_path),
        build_id="tts-build",
        instance_id="tts-3",
        capability_id="management",
        now=14,
        transport=transport,
    )
    assert isinstance(outcome, TtsIngressRoutingError)
    assert outcome.code.endswith("missing")
    assert transport.calls == []


def test_transport_failure_stays_adapter_typed_not_routing_error(tmp_path: Path) -> None:
    transport = _FailingTransport()
    outcome = get_tts_devices_through_ingress(
        **_route_args(_gateway(tmp_path)), transport=transport
    )
    assert isinstance(outcome, TtsDevicesError)
    assert outcome.code == "transport_failure"
    assert not isinstance(outcome, TtsIngressRoutingError)
    assert transport.calls == ["http://127.0.0.1:12002/api/devices"]


def load_tests(
    loader: unittest.TestLoader,
    tests: unittest.TestSuite,
    pattern: str | None,
) -> unittest.TestSuite:
    """Expose the pytest-style artifact-read tests to unittest discovery."""
    suite = unittest.TestSuite()
    for name, test in globals().items():
        if name.startswith("test_") and callable(test):
            def run(test: object = test) -> None:
                with TemporaryDirectory() as directory:
                    test(Path(directory))

            suite.addTest(unittest.FunctionTestCase(run, description=name))
    return suite
