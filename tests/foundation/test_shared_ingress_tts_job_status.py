"""Shared-ingress coverage for exact-instance TTS job-status routing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import agent_rocko.shared_ingress_tts as shared_ingress_tts
from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION,
    ListenerLease,
    ReadyEvidence,
    SharedIngressGateway,
    TtsIngressRoutingError,
    TtsJobStatusResult,
    get_tts_job_status_through_ingress,
)


@dataclass
class _Response:
    payload: object
    status_code: int = 200

    def json(self) -> object:
        return self.payload


class _Transport:
    def __init__(self, responses: dict[str, _Response]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def get(self, url: str, **kwargs: object) -> _Response:
        self.calls.append(url)
        return self.responses[url]


def _add_backend(gateway: SharedIngressGateway, instance_id: str, port: int, now: int) -> SharedIngressGateway:
    lease = ListenerLease(
        schema_version=LISTENER_LEASE_SCHEMA_VERSION,
        service_id="tts",
        build_id="tts-build",
        instance_id=instance_id,
        capability_id="management",
        generation=1,
        expiry=1_000,
        endpoint={"host": "127.0.0.1", "port": port},
    )
    gateway = gateway.reserve_backend(
        lease_id=f"lease:{instance_id}", holder_id=f"supervisor:{instance_id}", lease=lease, now=now
    )
    return gateway.commit_backend(
        lease_id=f"lease:{instance_id}",
        holder_id=f"supervisor:{instance_id}",
        evidence=ReadyEvidence(f"lease:{instance_id}", lease.generation, now + 1),
        now=now + 1,
    )


def _gateway(tmp_path: Path) -> SharedIngressGateway:
    gateway = SharedIngressGateway.create(
        tmp_path / "tts-status.json", gateway_id="rocko:local", endpoint={"host": "127.0.0.1", "port": 10443}
    )
    gateway = _add_backend(gateway, "tts-1", 12001, 10)
    return _add_backend(gateway, "tts-2", 12002, 12)


def test_job_status_selects_exact_tts_registration(tmp_path: Path) -> None:
    base = "http://127.0.0.1:12002"
    transport = _Transport({base + "/api/jobs/job-1": _Response({"state": "running"})})

    outcome = get_tts_job_status_through_ingress(
        _gateway(tmp_path),
        build_id="tts-build",
        instance_id="tts-2",
        capability_id="management",
        job_id="job-1",
        now=14,
        transport=transport,
    )

    assert isinstance(outcome, TtsJobStatusResult)
    assert transport.calls == [base + "/api/jobs/job-1"]


def test_job_status_rejects_unroutable_selection_without_get(tmp_path: Path) -> None:
    transport = _Transport({})
    outcome = get_tts_job_status_through_ingress(
        _gateway(tmp_path),
        build_id="tts-build",
        instance_id="missing",
        capability_id="management",
        job_id="job-1",
        now=14,
        transport=transport,
    )

    assert isinstance(outcome, TtsIngressRoutingError)
    assert transport.calls == []


def test_job_status_outcome_is_exported_by_its_defining_module() -> None:
    assert "TtsIngressJobStatusOutcome" in shared_ingress_tts.__all__
