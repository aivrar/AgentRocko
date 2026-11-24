from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceLeaseRejected,
)
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.remote_node_authority import (
    REMOTE_NODE_PROTOCOL_VERSION,
    REMOTE_NODE_SCHEMA_VERSION,
    RemoteCompletionReceipt,
    RemoteNodeAdapter,
    RemoteNodeAttestation,
    RemoteNodeAuthority,
    RemoteNodeTrustPolicy,
    RemoteNodeUnavailable,
    RemoteWorkRequest,
    remote_provider_id,
)
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]
NODE_ID = "render-node-1"
PROVIDER_ID = remote_provider_id(NODE_ID)
IDENTITY_SHA = hashlib.sha256(b"node-public-identity").hexdigest()
PEER_SHA = hashlib.sha256(b"mutual-tls-peer-certificate").hexdigest()
KEY = b"test-only-remote-node-proof-key"


class _Authenticator:
    @staticmethod
    def proof(statement: bytes) -> bytes:
        return hmac.digest(KEY, statement, "sha256")

    def verify_attestation(self, **values) -> bool:
        return (
            values["expected_identity_sha256"] == IDENTITY_SHA
            and values["expected_transport_peer_sha256"] == PEER_SHA
            and hmac.compare_digest(values["proof"], self.proof(values["statement"]))
        )

    def verify_completion(self, **values) -> bool:
        return self.verify_attestation(**values)


def _vector(
    *,
    cpu: int = 0,
    ram: int = 0,
    processes: int = 0,
    receive: int = 0,
    send: int = 0,
    providers: dict[str, int] | None = None,
) -> ResourceVector:
    return ResourceVector(
        cpu,
        ram,
        processes,
        0,
        0,
        {},
        receive,
        send,
        providers or {},
    )


def _budget() -> ResourceBudget:
    return ResourceBudget(
        _vector(
            cpu=1000,
            ram=1_000_000,
            processes=4,
            receive=1_000_000,
            send=1_000_000,
            providers={PROVIDER_ID: 2},
        ),
        _vector(providers={PROVIDER_ID: 0}),
        _vector(providers={PROVIDER_ID: 0}),
    )


def _policy(*, maximum: int = 1) -> RemoteNodeTrustPolicy:
    return RemoteNodeTrustPolicy(
        REMOTE_NODE_SCHEMA_VERSION,
        NODE_ID,
        IDENTITY_SHA,
        PEER_SHA,
        ("repository.analyze", "render.ffmpeg"),
        ("worker", "reviewer"),
        ("project.source",),
        _vector(cpu=8000, ram=64_000_000_000, processes=4),
        maximum,
        1_000,
        "local-operator",
        10,
    )


def _attestation(
    *, sequence: int = 1, health: str = "ready", expires: int = 500
) -> RemoteNodeAttestation:
    return RemoteNodeAttestation(
        REMOTE_NODE_SCHEMA_VERSION,
        REMOTE_NODE_PROTOCOL_VERSION,
        NODE_ID,
        sequence,
        "remote-build-1",
        IDENTITY_SHA,
        PEER_SHA,
        ("repository.analyze", "render.ffmpeg"),
        ("worker", "reviewer"),
        _vector(cpu=4000, ram=32_000_000_000, processes=2),
        health,
        f"nonce-{sequence}",
        100,
        expires,
    )


def _authority(tmp_path: Path, *, maximum: int = 1):
    authority = RemoteNodeAuthority(tmp_path / "remote.sqlite3")
    policy = _policy(maximum=maximum)
    authority.pair(policy)
    authenticator = _Authenticator()
    attestation = _attestation()
    authority.attest(
        attestation,
        proof=authenticator.proof(attestation.to_json()),
        authenticator=authenticator,
        now_ns=100,
    )
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget())
    return authority, broker, authenticator


def _remote_request(
    request_id: str = "remote-request-1",
    *,
    workload_id: str = "remote-workload-1",
) -> RemoteWorkRequest:
    return RemoteWorkRequest(
        REMOTE_NODE_SCHEMA_VERSION,
        request_id,
        NODE_ID,
        "operation-1",
        workload_id,
        "repository.analyze",
        "worker",
        "project.source",
        hashlib.sha256(b"content-free input binding").hexdigest(),
        100,
        400,
    )


def _global_request(
    request_id: str = "global-remote-1",
    *,
    workload_id: str = "remote-workload-1",
) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id,
        "operation-1",
        workload_id,
        "tool",
        "instance-1",
        AdmissionClass("batch"),
        _vector(
            cpu=10,
            ram=1024,
            processes=1,
            receive=1000,
            send=1000,
            providers={PROVIDER_ID: 1},
        ),
        100,
        1_000,
        100,
        True,
    )


def _completion(lease, status: str = "succeeded") -> RemoteCompletionReceipt:
    return RemoteCompletionReceipt(
        REMOTE_NODE_SCHEMA_VERSION,
        lease.assignment.assignment_id,
        NODE_ID,
        lease.assignment.fencing_token,
        lease.assignment.attestation_sequence,
        status,
        hashlib.sha256(b"remote output").hexdigest() if status == "succeeded" else None,
        hashlib.sha256(b"remote evidence").hexdigest(),
        110,
        120,
    )


def test_remote_node_pair_attest_h2_reserve_complete_restart_and_replay(tmp_path: Path):
    authority, broker, authenticator = _authority(tmp_path)
    adapter = RemoteNodeAdapter(authority, broker)
    lease = adapter.admit(_remote_request(), _global_request(), now_ns=100)
    assert lease.assignment.status == "active"
    assert broker.snapshot()["active_count"] == 1
    assert broker.activity_bindings()[0].status == "active"
    status = authority.status(NODE_ID, now_ns=100)
    assert status["available_assignment_slots"] == 0

    replay = adapter.admit(_remote_request(), _global_request(), now_ns=101)
    assert replay.assignment == lease.assignment
    assert replay.replayed
    completion = _completion(lease)
    completed = adapter.complete(
        lease,
        completion,
        proof=authenticator.proof(completion.to_json()),
        authenticator=authenticator,
        now_ns=120,
    )
    assert completed.status == "completed"
    assert completed.terminal_reason == "succeeded"
    assert broker.snapshot()["active_count"] == 0
    assert broker.activity_bindings()[0].status == "stopped"

    restarted = RemoteNodeAuthority(tmp_path / "remote.sqlite3")
    assert restarted.assignment(lease.assignment.assignment_id) == completed
    replayed, replay_flag = restarted.complete(
        completion,
        proof=authenticator.proof(completion.to_json()),
        authenticator=authenticator,
        now_ns=130,
    )
    assert replayed == completed
    assert replay_flag


def test_remote_node_rejects_bad_proof_overclaim_stale_health_scope_and_slot(
    tmp_path: Path,
):
    authority = RemoteNodeAuthority(tmp_path / "remote.sqlite3")
    authority.pair(_policy())
    authenticator = _Authenticator()
    with pytest.raises(PermissionError, match="proof"):
        authority.attest(_attestation(), proof=b"bad", authenticator=authenticator, now_ns=100)
    overclaim = RemoteNodeAttestation(
        **{
            **_attestation().as_dict(),
            "capacity": _vector(cpu=9000, ram=32_000_000_000, processes=2),
        }
    )
    with pytest.raises(PermissionError, match="capacity"):
        authority.attest(
            overclaim,
            proof=authenticator.proof(overclaim.to_json()),
            authenticator=authenticator,
            now_ns=100,
        )
    degraded = _attestation(health="degraded")
    authority.attest(
        degraded,
        proof=authenticator.proof(degraded.to_json()),
        authenticator=authenticator,
        now_ns=100,
    )
    degraded_status = authority.status(NODE_ID, now_ns=100)
    assert degraded_status["admission_eligible"] is False
    assert degraded_status["available_assignment_slots"] == 0
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget())
    with pytest.raises(RemoteNodeUnavailable, match="not ready"):
        RemoteNodeAdapter(authority, broker).admit(
            _remote_request(), _global_request(), now_ns=100
        )
    assert broker.snapshot()["active_count"] == 0

    ready = _attestation(sequence=2, expires=150)
    authority.attest(
        ready,
        proof=authenticator.proof(ready.to_json()),
        authenticator=authenticator,
        now_ns=100,
    )
    with pytest.raises(RemoteNodeUnavailable, match="stale"):
        RemoteNodeAdapter(authority, broker).admit(
            _remote_request("stale"),
            _global_request("stale-global"),
            now_ns=151,
        )
    stale_status = authority.status(NODE_ID, now_ns=151)
    assert stale_status["admission_eligible"] is False
    assert stale_status["available_assignment_slots"] == 0
    denied = RemoteWorkRequest(
        **{**_remote_request("secret").as_dict(), "data_class": "private.secret"}
    )
    with pytest.raises(RemoteNodeUnavailable, match="data class"):
        RemoteNodeAdapter(authority, broker).admit(
            denied,
            _global_request("secret-global"),
            now_ns=100,
        )


def test_remote_transport_loss_keeps_h2_owned_until_signed_termination(tmp_path: Path):
    authority, broker, authenticator = _authority(tmp_path)
    adapter = RemoteNodeAdapter(authority, broker)
    lease = adapter.admit(_remote_request(), _global_request(), now_ns=100)
    cleanup = authority.cleanup_required(
        lease.assignment.assignment_id,
        fencing_token=lease.assignment.fencing_token,
        now_ns=110,
        reason="transport_lost",
    )
    assert cleanup.status == "cleanup_required"
    with pytest.raises(GlobalResourceLeaseRejected, match="active activities"):
        broker.release(
            lease_id=lease.global_receipt.lease_id,
            fencing_token=lease.global_receipt.fencing_token,
            owner_instance_id="instance-1",
            operation_id="operation-1",
            now_ns=111,
            reason="unsafe_release",
        )
    cancellation = _completion(lease, "cancelled")
    completed = adapter.complete(
        lease,
        cancellation,
        proof=authenticator.proof(cancellation.to_json()),
        authenticator=authenticator,
        now_ns=120,
    )
    assert completed.terminal_reason == "cancelled"
    assert broker.snapshot()["active_count"] == 0


def test_remote_revocation_and_database_tamper_fail_closed(tmp_path: Path):
    authority, broker, _ = _authority(tmp_path)
    authority.revoke(
        NODE_ID,
        operator_id="local-operator",
        now_ns=110,
        reason="operator revoked trust",
    )
    revoked_status = authority.status(NODE_ID, now_ns=110)
    assert revoked_status["admission_eligible"] is False
    assert revoked_status["available_assignment_slots"] == 0
    with pytest.raises(RemoteNodeUnavailable, match="revoked"):
        RemoteNodeAdapter(authority, broker).admit(
            _remote_request(), _global_request(), now_ns=110
        )
    with closing(sqlite3.connect(authority.database_path)) as connection:
        connection.execute(
            "UPDATE remote_nodes SET policy_json=? WHERE node_id=?", (b"{}", NODE_ID)
        )
        connection.commit()
    with pytest.raises(Exception, match="policy hash mismatch"):
        authority.status(NODE_ID, now_ns=120)


def test_remote_node_records_match_published_schema(tmp_path: Path):
    authority, broker, authenticator = _authority(tmp_path)
    lease = RemoteNodeAdapter(authority, broker).admit(
        _remote_request(), _global_request(), now_ns=100
    )
    completion = _completion(lease)
    schema = json.loads(
        (ROOT / "contracts/product/remote-node.schema.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    for value in (
        _policy().as_dict(),
        _attestation().as_dict(),
        lease.assignment.request.as_dict(),
        lease.assignment.as_dict(),
        completion.as_dict(),
    ):
        validator.validate(value)
    RemoteNodeAdapter(authority, broker).complete(
        lease,
        completion,
        proof=authenticator.proof(completion.to_json()),
        authenticator=authenticator,
        now_ns=120,
    )
