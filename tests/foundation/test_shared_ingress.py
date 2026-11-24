"""Integration checks for the stable shared-ingress composition."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_rocko.legacy_api import (
    INGRESS_ROUTE_MISSING,
    INGRESS_ROUTE_SUCCESS,
    LISTENER_LEASE_SCHEMA_VERSION,
    ListenerLease,
    ReadyEvidence,
    ReconcileResult,
    SharedIngressCheckpoint,
    SharedIngressGateway,
)
from agent_rocko.bounded_json import BoundedJsonError


ROOT = Path(__file__).resolve().parents[2]
def _lease(
    *,
    instance_id: str = "tts-1",
    port: int = 12001,
    generation: int = 1,
    expiry: int = 1_000,
) -> ListenerLease:
    return ListenerLease(
        schema_version=LISTENER_LEASE_SCHEMA_VERSION,
        service_id="tts",
        build_id="tts-build",
        instance_id=instance_id,
        capability_id="synthesize",
        generation=generation,
        expiry=expiry,
        endpoint={"host": "127.0.0.1", "port": port},
    )


def _committed_gateway(
    checkpoint: Path,
    *,
    lease: ListenerLease | None = None,
) -> tuple[SharedIngressGateway, ListenerLease]:
    backend = _lease() if lease is None else lease
    gateway = SharedIngressGateway.create(
        checkpoint,
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    gateway = gateway.reserve_backend(
        lease_id="lease:tts-1",
        holder_id="supervisor:tts-1",
        lease=backend,
        now=10,
    )
    gateway = gateway.commit_backend(
        lease_id="lease:tts-1",
        holder_id="supervisor:tts-1",
        evidence=ReadyEvidence("lease:tts-1", backend.generation, 11),
        now=11,
    )
    return gateway, backend


def test_stable_ingress_discovers_and_routes_committed_backend(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "ingress.json"
    gateway, backend = _committed_gateway(checkpoint)

    discovery = gateway.discovery(now=12).as_dict()
    assert discovery == {
        "schema_version": 1,
        "capabilities": [
            {
                "service_id": "tts",
                "capability_id": "synthesize",
                "available": True,
                "replica_count": 1,
            }
        ],
    }
    route = gateway.route(
        service_id="tts",
        capability_id="synthesize",
        now=12,
        selection_key="session-1",
    )
    assert route.status == INGRESS_ROUTE_SUCCESS
    assert route.target == backend
    persisted = SharedIngressCheckpoint.from_bytes(checkpoint.read_bytes())
    assert persisted.revision == 2
    assert persisted.schema_version == 2
    assert set(persisted.as_dict()["authority"]) == {
        "last_now", "reservations", "generations"
    }


def test_restart_demotes_readiness_until_fresh_evidence(tmp_path: Path) -> None:
    checkpoint = tmp_path / "restart.json"
    gateway, backend = _committed_gateway(checkpoint)
    assert gateway.discovery(now=12).capabilities

    recovered = SharedIngressGateway.recover_after_restart(
        checkpoint,
        live_processes=("tts:tts-build:tts-1",),
        live_listeners=(backend,),
        now=20,
    )
    assert recovered.discovery(now=20).capabilities == ()
    assert recovered.last_reconcile is not None
    assert recovered.last_reconcile.restored == ("lease:tts-1",)
    route = recovered.route(
        service_id="tts",
        capability_id="synthesize",
        now=20,
        selection_key="session-1",
    )
    assert route.status == INGRESS_ROUTE_MISSING

    recovered = recovered.commit_backend(
        lease_id="lease:tts-1",
        holder_id="supervisor:tts-1",
        evidence=ReadyEvidence("lease:tts-1", backend.generation, 20),
        now=20,
    )
    assert recovered.discovery(now=20).capabilities[0].available


def test_missing_live_backend_is_quarantined_on_restart(tmp_path: Path) -> None:
    checkpoint = tmp_path / "quarantine.json"
    _committed_gateway(checkpoint)
    recovered = SharedIngressGateway.recover_after_restart(
        checkpoint,
        live_processes=(),
        live_listeners=(),
        now=20,
    )
    assert recovered.authority.reservations == {}
    assert recovered.last_reconcile is not None
    assert recovered.last_reconcile.quarantined == ("lease:tts-1",)
    persisted = SharedIngressCheckpoint.from_bytes(checkpoint.read_bytes())
    assert persisted.last_reconcile is not None
    assert persisted.last_reconcile.quarantined == ("lease:tts-1",)


def test_backend_cannot_claim_stable_gateway_port_and_checkpoint_is_unchanged(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "collision.json"
    gateway = SharedIngressGateway.create(
        checkpoint,
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    before = checkpoint.read_bytes()
    with pytest.raises(ValueError, match="collides with stable ingress"):
        gateway.reserve_backend(
            lease_id="lease:collision",
            holder_id="supervisor:collision",
            lease=_lease(port=10443),
            now=10,
        )
    assert checkpoint.read_bytes() == before


def test_expired_backend_disappears_without_stale_route(tmp_path: Path) -> None:
    checkpoint = tmp_path / "expired.json"
    gateway, _ = _committed_gateway(checkpoint, lease=_lease(expiry=30))
    assert gateway.discovery(now=29).capabilities
    assert gateway.discovery(now=30).capabilities == ()
    assert gateway.route(
        service_id="tts",
        capability_id="synthesize",
        now=30,
        selection_key="session-1",
    ).status == INGRESS_ROUTE_MISSING


def test_corrupt_gateway_checkpoint_is_rejected(tmp_path: Path) -> None:
    checkpoint = tmp_path / "corrupt.json"
    gateway = SharedIngressGateway.create(
        checkpoint,
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    payload = gateway.checkpoint().as_dict()
    payload["unexpected"] = True
    checkpoint.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected field"):
        SharedIngressGateway.recover_after_restart(
            checkpoint,
            live_processes=(),
            live_listeners=(),
            now=1,
        )


def test_gateway_checkpoint_rejects_duplicate_keys(tmp_path: Path) -> None:
    checkpoint = tmp_path / "duplicate.json"
    gateway = SharedIngressGateway.create(
        checkpoint,
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    encoded = gateway.checkpoint().to_bytes().decode("utf-8")

    with pytest.raises(BoundedJsonError, match="duplicate JSON object key"):
        SharedIngressCheckpoint.from_bytes(
            '{"gateway_id":"duplicate",' + encoded[1:]
        )


def test_gateway_restart_rejects_oversized_checkpoint(tmp_path: Path) -> None:
    checkpoint = tmp_path / "oversized.json"
    checkpoint.write_bytes(b"{" + (b" " * 1_048_576))

    with pytest.raises(BoundedJsonError, match="exceeds max_bytes"):
        SharedIngressGateway.recover_after_restart(
            checkpoint,
            live_processes=(),
            live_listeners=(),
            now=1,
        )


def test_checkpoint_rejects_boolean_registry_schema_version(tmp_path: Path) -> None:
    checkpoint = tmp_path / "boolean-schema.json"
    gateway = SharedIngressGateway.create(
        checkpoint,
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    payload = gateway.checkpoint().as_dict()
    payload["authority"]["generations"] = [{
        "service_id": "tts",
        "instance_id": "tts-1",
        "capability_id": "synthesize",
        "generation": True,
    }]
    checkpoint.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    with pytest.raises(ValueError, match="generation"):
        SharedIngressGateway.recover_after_restart(
            checkpoint,
            live_processes=(),
            live_listeners=(),
            now=1,
        )


def test_checkpoint_rejects_scalar_reconciliation_arrays(tmp_path: Path) -> None:
    gateway = SharedIngressGateway.create(
        tmp_path / "scalar-reconcile.json",
        gateway_id="rocko:local",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    payload = gateway.checkpoint().as_dict()
    payload["last_reconcile"] = {
        "restored": "lease:wrong-shape",
        "quarantined": [],
        "dropped_expired": [],
        "retained_ready_at": {},
    }
    with pytest.raises(ValueError, match="restored must be an array"):
        SharedIngressCheckpoint.from_dict(payload)


def test_reconciliation_outcomes_cannot_overlap() -> None:
    with pytest.raises(ValueError, match="must be disjoint"):
        ReconcileResult(
            restored=("lease:one",),
            quarantined=("lease:one",),
        )


def test_v1_checkpoint_reads_but_restart_writes_v2(tmp_path: Path) -> None:
    checkpoint = tmp_path / "legacy.json"
    gateway, backend = _committed_gateway(checkpoint)
    v1 = gateway.checkpoint()
    legacy = {
        "schema_version": 1,
        "gateway_id": v1.gateway_id,
        "endpoint": v1.endpoint.as_dict(),
        "revision": v1.revision,
        "registry": v1.registry.as_dict(),
        "last_reconcile": None,
    }
    checkpoint.write_text(json.dumps(legacy, separators=(",", ":")), encoding="utf-8")

    recovered = SharedIngressGateway.recover_after_restart(
        checkpoint,
        live_processes=("tts:tts-build:tts-1",),
        live_listeners=(backend,),
        now=20,
    )
    assert recovered.discovery(now=20).capabilities == ()
    assert SharedIngressCheckpoint.from_bytes(checkpoint.read_bytes()).schema_version == 2


def test_v1_checkpoint_reencodes_only_as_v2(tmp_path: Path) -> None:
    checkpoint = tmp_path / "legacy-reencode.json"
    gateway, _ = _committed_gateway(checkpoint)
    current = gateway.checkpoint()
    legacy = SharedIngressCheckpoint.from_dict(
        {
            "schema_version": 1,
            "gateway_id": current.gateway_id,
            "endpoint": current.endpoint.as_dict(),
            "revision": current.revision,
            "registry": current.registry.as_dict(),
            "last_reconcile": None,
        }
    )

    reencoded = SharedIngressCheckpoint.from_bytes(legacy.to_bytes())
    assert reencoded.schema_version == 2
    assert reencoded.generation_floors == {
        ("tts", "tts-1", "synthesize"): 1,
    }


def test_restart_retains_generation_floor_after_expired_or_released_record(
    tmp_path: Path,
) -> None:
    checkpoint = tmp_path / "floors.json"
    gateway, backend = _committed_gateway(checkpoint, lease=_lease(generation=4, expiry=30))
    gateway = gateway.release_backend(
        lease_id="lease:tts-1", holder_id="supervisor:tts-1", now=12
    )
    recovered = SharedIngressGateway.recover_after_restart(
        checkpoint, live_processes=(), live_listeners=(), now=31
    )
    assert recovered.authority.reservations == {}
    with pytest.raises(ValueError, match="non_monotonic_generation"):
        recovered.reserve_backend(
            lease_id="lease:stale", holder_id="supervisor:new", lease=_lease(generation=4, expiry=60), now=31
        )
    advanced = recovered.reserve_backend(
        lease_id="lease:new", holder_id="supervisor:new", lease=_lease(generation=5, expiry=60), now=31
    )
    assert advanced.authority.reservations["lease:new"].lease.generation == 5


@pytest.mark.parametrize("persisted_floor", [None, 3])
def test_v2_checkpoint_rejects_missing_or_lower_generation_floor_atomically(
    tmp_path: Path,
    persisted_floor: int | None,
) -> None:
    checkpoint = tmp_path / "invalid-floor.json"
    gateway, backend = _committed_gateway(
        checkpoint,
        lease=_lease(generation=4, expiry=30),
    )
    payload = gateway.checkpoint().as_dict()
    if persisted_floor is None:
        payload["authority"]["generations"] = []
    else:
        payload["authority"]["generations"][0]["generation"] = persisted_floor
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    checkpoint.write_bytes(encoded)

    with pytest.raises(ValueError, match="generation floor"):
        SharedIngressGateway.recover_after_restart(
            checkpoint,
            live_processes=("tts:tts-build:tts-1",),
            live_listeners=(backend,),
            now=20,
        )

    assert checkpoint.read_bytes() == encoded


@pytest.mark.parametrize("payload", [b"", b"{", b'{"schema_version":99}'])
def test_invalid_checkpoint_fails_closed_without_recovery_state(
    tmp_path: Path, payload: bytes
) -> None:
    checkpoint = tmp_path / "invalid.json"
    checkpoint.write_bytes(payload)
    with pytest.raises((ValueError, BoundedJsonError)):
        SharedIngressGateway.recover_after_restart(
            checkpoint, live_processes=(), live_listeners=(), now=1
        )
    assert checkpoint.read_bytes() == payload


def test_empty_checkpoint_recovers_no_routes(tmp_path: Path) -> None:
    checkpoint = tmp_path / "empty.json"
    gateway = SharedIngressGateway.create(
        checkpoint, gateway_id="rocko:local", endpoint={"host": "127.0.0.1", "port": 10443}
    )
    recovered = SharedIngressGateway.recover_after_restart(
        checkpoint, live_processes=(), live_listeners=(), now=1
    )
    assert gateway.authority.reservations == recovered.authority.reservations == {}
    assert recovered.discovery(now=1).capabilities == ()
