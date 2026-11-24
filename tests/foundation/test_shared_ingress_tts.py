"""Qualified TTS dry-run invocation through the shared ingress registry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_rocko.legacy_api import (
    CAPABILITY_INVOCATION_SCHEMA_VERSION,
    LISTENER_LEASE_SCHEMA_VERSION,
    ROUTED_TTS_DRY_RUN_MISSING,
    ROUTED_TTS_DRY_RUN_SUCCESS,
    ROUTED_TTS_DRY_RUN_TRANSPORT,
    CapabilityInvocation,
    ListenerLease,
    ReadyEvidence,
    SharedIngressGateway,
    invoke_tts_dry_run_through_ingress,
)


@dataclass
class _Response:
    payload: dict
    status_code: int = 200

    def json(self) -> dict:
        return self.payload


class _Transport:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.posts: list[tuple[str, dict]] = []

    def post(self, url: str, json: dict, **kwargs: object) -> _Response:
        self.posts.append((url, json))
        if self.error is not None:
            raise self.error
        return _Response({"accepted": True, "dry_run": True})


def _lease(instance_id: str, port: int) -> ListenerLease:
    return ListenerLease(
        schema_version=LISTENER_LEASE_SCHEMA_VERSION,
        service_id="tts",
        build_id="tts-build",
        instance_id=instance_id,
        capability_id="synthesize",
        generation=1,
        expiry=1_000,
        endpoint={"host": "127.0.0.1", "port": port},
    )


def _add_backend(
    gateway: SharedIngressGateway,
    *,
    instance_id: str,
    port: int,
    lease_id: str,
    now: int,
) -> tuple[SharedIngressGateway, ListenerLease]:
    lease = _lease(instance_id, port)
    holder = f"supervisor:{instance_id}"
    gateway = gateway.reserve_backend(
        lease_id=lease_id,
        holder_id=holder,
        lease=lease,
        now=now,
    )
    gateway = gateway.commit_backend(
        lease_id=lease_id,
        holder_id=holder,
        evidence=ReadyEvidence(lease_id, lease.generation, now + 1),
        now=now + 1,
    )
    return gateway, lease


def _invocation(instance_id: str, invocation_id: str = "invoke-1") -> CapabilityInvocation:
    return CapabilityInvocation(
        schema_version=CAPABILITY_INVOCATION_SCHEMA_VERSION,
        service_id="tts",
        build_id="tts-build",
        instance_id=instance_id,
        capability_id="synthesize",
        invocation_id=invocation_id,
        payload={"text": "hello"},
    )


def test_shared_ingress_invokes_exact_tts_instance(tmp_path: Path) -> None:
    gateway = SharedIngressGateway.create(
        tmp_path / "tts-ingress.json",
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    gateway, _ = _add_backend(
        gateway,
        instance_id="tts-1",
        port=12001,
        lease_id="lease:tts-1",
        now=10,
    )
    gateway, _ = _add_backend(
        gateway,
        instance_id="tts-2",
        port=12002,
        lease_id="lease:tts-2",
        now=12,
    )
    transport = _Transport()
    outcome = invoke_tts_dry_run_through_ingress(
        gateway, _invocation("tts-2"), now=14, transport=transport
    )

    assert outcome.kind == ROUTED_TTS_DRY_RUN_SUCCESS
    assert outcome.result is not None
    assert outcome.result.instance_id == "tts-2"
    assert outcome.result.invocation_id == "invoke-1"
    assert [url for url, _ in transport.posts] == [
        "http://127.0.0.1:12002/api/tts/synthesize/dryrun"
    ]


def test_restart_blocks_invocation_until_fresh_readiness(tmp_path: Path) -> None:
    checkpoint = tmp_path / "tts-restart.json"
    gateway = SharedIngressGateway.create(
        checkpoint,
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    gateway, lease = _add_backend(
        gateway,
        instance_id="tts-1",
        port=12001,
        lease_id="lease:tts-1",
        now=10,
    )
    recovered = SharedIngressGateway.recover_after_restart(
        checkpoint,
        live_processes=("tts:tts-build:tts-1",),
        live_listeners=(lease,),
        now=20,
    )
    transport = _Transport()
    blocked = invoke_tts_dry_run_through_ingress(
        recovered, _invocation("tts-1"), now=20, transport=transport
    )
    assert blocked.kind == ROUTED_TTS_DRY_RUN_MISSING
    assert transport.posts == []

    recovered = recovered.commit_backend(
        lease_id="lease:tts-1",
        holder_id="supervisor:tts-1",
        evidence=ReadyEvidence("lease:tts-1", 1, 20),
        now=20,
    )
    completed = invoke_tts_dry_run_through_ingress(
        recovered, _invocation("tts-1"), now=20, transport=transport
    )
    assert completed.kind == ROUTED_TTS_DRY_RUN_SUCCESS
    assert len(transport.posts) == 1


def test_transport_failure_remains_typed_through_ingress(tmp_path: Path) -> None:
    gateway = SharedIngressGateway.create(
        tmp_path / "tts-transport.json",
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    gateway, _ = _add_backend(
        gateway,
        instance_id="tts-1",
        port=12001,
        lease_id="lease:tts-1",
        now=10,
    )
    outcome = invoke_tts_dry_run_through_ingress(
        gateway,
        _invocation("tts-1"),
        now=12,
        transport=_Transport(error=ConnectionError("refused")),
    )
    assert outcome.kind == ROUTED_TTS_DRY_RUN_TRANSPORT
    assert outcome.error is not None
    assert outcome.error.code == "transport_failure"
