import os
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceBrokerConflict,
    GlobalResourceBrokerError,
    GlobalResourceLeaseRejected,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.process_identity import observe_process_identity


def _vector(
    *,
    cpu: int = 0,
    ram: int = 0,
    processes: int = 0,
    read: int = 0,
    write: int = 0,
    vram: dict[str, int] | None = None,
    network_receive: int = 0,
    network_send: int = 0,
    providers: dict[str, int] | None = None,
) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=processes,
        io_read_bytes_per_second=read,
        io_write_bytes_per_second=write,
        vram_bytes_by_device=vram or {},
        network_receive_bytes_per_second=network_receive,
        network_send_bytes_per_second=network_send,
        provider_slots_by_provider=providers or {},
    )


def _budget() -> ResourceBudget:
    return ResourceBudget(
        total=_vector(
            cpu=1_000,
            ram=10_000,
            processes=10,
            read=1_000,
            write=1_000,
            vram={"GPU-stable-a": 2_000, "GPU-stable-b": 1_000},
        ),
        interactive_reserve=_vector(
            cpu=200,
            ram=2_000,
            processes=2,
            read=100,
            write=100,
            vram={"GPU-stable-a": 200, "GPU-stable-b": 0},
        ),
        recovery_reserve=_vector(
            cpu=100,
            ram=1_000,
            processes=1,
            read=100,
            write=100,
            vram={"GPU-stable-a": 100, "GPU-stable-b": 100},
        ),
    )


def _request(
    request_id: str,
    *,
    resources: ResourceVector | None = None,
    admission_class: str = "batch",
    operation_id: str = "operation-1",
    workload_id: str | None = None,
    workload_kind: str = "model",
    owner: str = "instance-1",
    submitted_at_ns: int = 100,
    duration_ns: int = 100,
    priority: int = 100,
    preemptible: bool = True,
    exclusive_workspace_ids: tuple[str, ...] = (),
) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=request_id,
        operation_id=operation_id,
        workload_id=workload_id or f"workload-{request_id}",
        workload_kind=workload_kind,
        owner_instance_id=owner,
        admission_class=AdmissionClass(admission_class),
        requested=resources or _vector(cpu=100, ram=100, processes=1),
        submitted_at_ns=submitted_at_ns,
        lease_duration_ns=duration_ns,
        priority=priority,
        preemptible=preemptible,
        exclusive_workspace_ids=exclusive_workspace_ids,
    )


def _broker(tmp_path: Path, *, debug: bool = False) -> GlobalResourceBroker:
    log = OperationDebugLog(tmp_path / "logs") if debug else None
    return GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget(), debug_log=log)


def test_exclusive_workspace_is_reserved_atomically_until_release(tmp_path: Path):
    first_broker = _broker(tmp_path)
    second_broker = _broker(tmp_path)
    first = first_broker.admit(
        _request(
            "workspace-first",
            exclusive_workspace_ids=("workspace/repository-a",),
        ),
        now_ns=100,
    )
    assert first.receipt is not None

    blocked = second_broker.admit(
        _request(
            "workspace-second",
            operation_id="operation-2",
            exclusive_workspace_ids=("workspace/repository-a",),
        ),
        now_ns=100,
    )
    assert not blocked.admitted
    assert blocked.reason == "exclusive_workspace_conflict:workspace/repository-a"

    first_broker.release(
        lease_id=first.receipt.lease_id,
        fencing_token=first.receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        now_ns=110,
        reason="workspace_complete",
    )
    assert second_broker.admit(
        _request(
            "workspace-third",
            operation_id="operation-3",
            submitted_at_ns=110,
            exclusive_workspace_ids=("workspace/repository-a",),
        ),
        now_ns=110,
    ).admitted


def _current_process_identity() -> tuple[int, str]:
    observation = observe_process_identity(os.getpid(), observed_at_ns=time.time_ns())
    assert observation.process_start_token is not None
    return os.getpid(), observation.process_start_token


def test_request_and_receipt_roundtrip_are_strict_and_hash_bound(tmp_path: Path):
    request = _request(
        "request-1",
        resources=_vector(
            cpu=123,
            ram=456,
            processes=1,
            read=7,
            write=8,
            vram={"GPU-stable-a": 9},
        ),
    )
    assert GlobalResourceRequest.from_json(request.to_json()) == request
    malformed = request.as_dict()
    malformed["surprise"] = True
    with pytest.raises(ValueError, match="unexpected=surprise"):
        GlobalResourceRequest.from_dict(malformed)

    broker = _broker(tmp_path)
    outcome = broker.admit(request, now_ns=100)
    assert outcome.admitted and outcome.receipt is not None
    restored = type(outcome.receipt).from_json(outcome.receipt.to_json())
    assert restored == outcome.receipt
    changed = restored.as_dict()
    changed["request_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="does not match"):
        type(restored).from_dict(changed)


def test_request_rejects_zero_resources_and_unknown_workload_kind():
    with pytest.raises(ValueError, match="positive quantity"):
        _request("request-zero", resources=_vector())
    with pytest.raises(ValueError, match="workload_kind"):
        _request("request-kind", workload_kind="mystery")


def test_broker_binds_exact_budget_and_identity_across_restart(tmp_path: Path):
    database = tmp_path / "resource.sqlite3"
    first = GlobalResourceBroker(database, _budget(), broker_id="broker-a")
    assert first.snapshot()["revision"] == 0
    GlobalResourceBroker(database, _budget(), broker_id="broker-a")
    with pytest.raises(GlobalResourceBrokerConflict, match="differs"):
        GlobalResourceBroker(database, _budget(), broker_id="broker-b")
    changed_budget = ResourceBudget(
        total=_vector(cpu=2_000),
        interactive_reserve=_vector(cpu=100),
        recovery_reserve=_vector(cpu=100),
    )
    with pytest.raises(GlobalResourceBrokerConflict, match="differs"):
        GlobalResourceBroker(database, changed_budget, broker_id="broker-a")


def test_admission_is_exactly_attributed_logged_and_integrity_checked(tmp_path: Path):
    broker = _broker(tmp_path, debug=True)
    request = _request(
        "request-1",
        operation_id="operation-abc",
        workload_kind="review",
        resources=_vector(cpu=100, ram=200, processes=1, read=5, write=6),
    )
    outcome = broker.admit(request, now_ns=100)
    assert outcome.admitted and not outcome.replayed
    receipt = outcome.receipt
    assert receipt is not None
    assert receipt.request.operation_id == "operation-abc"
    assert receipt.request.workload_kind == "review"
    assert receipt.fencing_token == 1
    assert receipt.expires_at_ns == 200

    snapshot = broker.snapshot()
    assert snapshot["active_count"] == 1
    assert snapshot["active_by_admission_class"] == {"batch": 1}
    assert snapshot["active_by_workload_kind"] == {"review": 1}
    assert snapshot["active_leases"][0]["receipt"] == receipt.as_dict()
    event = broker.events()[0]
    assert event["event_type"] == "admitted"
    assert event["payload"]["receipt"] == receipt.as_dict()
    assert broker.integrity_check() == {
        "sqlite": "ok",
        "broker_id": "agent-rocko.global-resource-broker/1",
        "revision": 1,
        "workload_count": 1,
        "active_count": 1,
        "cleanup_required_count": 0,
        "process_binding_count": 0,
        "active_process_count": 0,
        "activity_binding_count": 0,
        "active_activity_count": 0,
        "provider_quota_reservation_count": 0,
        "provider_quota_event_count": 0,
        "event_count": 1,
        "budget_sha256": snapshot["budget_sha256"],
    }
    records = OperationDebugLog(tmp_path / "logs").tail(limit=10)
    assert records[-1]["event_type"] == "resources.global.admitted"
    assert records[-1]["correlation"]["request_id"] == "request-1"
    assert (
        records[-1]["details"]["payload"]["receipt"]["request"]["operation_id"]
        == "operation-abc"
    )


def test_admit_replays_exact_active_request_and_rejects_changed_identity(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    request = _request("request-1")
    first = broker.admit(request, now_ns=100)
    replay = broker.admit(request, now_ns=101)
    assert first.receipt == replay.receipt
    assert replay.admitted and replay.replayed
    assert len(broker.events()) == 1

    changed = _request("request-1", resources=_vector(cpu=101))
    with pytest.raises(GlobalResourceBrokerConflict, match="different immutable"):
        broker.admit(changed, now_ns=101)
    assert broker.snapshot()["active_count"] == 1


def test_all_dimensions_reserve_atomically_and_stable_gpu_ids_are_required(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    too_large = _request(
        "too-large",
        resources=_vector(
            cpu=701,
            ram=7_001,
            processes=8,
            read=801,
            write=801,
            vram={"GPU-stable-a": 1_701},
        ),
    )
    outcome = broker.admit(too_large, now_ns=100)
    assert not outcome.admitted
    assert outcome.reason.startswith("insufficient_resources:")
    assert 'requested=' in outcome.reason and 'available=' in outcome.reason
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["revision"] == 0

    unknown_gpu = _request(
        "unknown-gpu",
        resources=_vector(cpu=1, vram={"cuda:0": 1}),
    )
    outcome = broker.admit(unknown_gpu, now_ns=100)
    assert not outcome.admitted
    assert outcome.reason == "unknown_vram_device"
    assert broker.snapshot()["active_count"] == 0


def test_network_and_provider_slots_are_reserved_atomically(tmp_path: Path):
    budget = ResourceBudget(
        total=_vector(
            cpu=1_000,
            network_receive=1_000,
            network_send=800,
            providers={"openai": 2, "xai": 1},
        ),
        interactive_reserve=_vector(
            cpu=100,
            network_receive=100,
            network_send=100,
            providers={"openai": 1, "xai": 0},
        ),
        recovery_reserve=_vector(
            cpu=100,
            network_receive=100,
            network_send=100,
            providers={"openai": 0, "xai": 0},
        ),
    )
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", budget)
    first = broker.admit(
        _request(
            "network-first",
            resources=_vector(
                cpu=100,
                network_receive=500,
                network_send=400,
                providers={"openai": 1},
            ),
            duration_ns=1_000,
        ),
        now_ns=100,
    )
    assert first.admitted and first.receipt is not None
    assert not broker.admit(
        _request(
            "network-blocked",
            resources=_vector(network_receive=301),
            duration_ns=1_000,
        ),
        now_ns=100,
    ).admitted
    assert not broker.admit(
        _request(
            "provider-blocked",
            resources=_vector(providers={"openai": 1}),
            duration_ns=1_000,
        ),
        now_ns=100,
    ).admitted
    unknown_provider = broker.admit(
        _request(
            "provider-unknown",
            resources=_vector(providers={"unknown": 1}),
            duration_ns=1_000,
        ),
        now_ns=100,
    )
    assert not unknown_provider.admitted
    assert unknown_provider.reason == "unknown_provider_slot"

    broker.release(
        lease_id=first.receipt.lease_id,
        fencing_token=first.receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        now_ns=110,
        reason="completed",
    )
    assert broker.admit(
        _request(
            "provider-after-release",
            resources=_vector(providers={"openai": 1}),
            duration_ns=1_000,
        ),
        now_ns=110,
    ).admitted


def test_protected_batch_interactive_and_recovery_partitions(tmp_path: Path):
    broker = _broker(tmp_path)
    batch = broker.admit(
        _request("batch-full", resources=_vector(cpu=700)),
        now_ns=100,
    )
    assert batch.admitted
    assert not broker.admit(
        _request("batch-over", resources=_vector(cpu=1)), now_ns=100
    ).admitted
    assert broker.admit(
        _request(
            "interactive",
            admission_class="interactive",
            resources=_vector(cpu=200),
            workload_kind="chat",
            preemptible=False,
        ),
        now_ns=100,
    ).admitted
    assert broker.admit(
        _request(
            "recovery",
            admission_class="recovery",
            resources=_vector(cpu=100),
            workload_kind="system",
            preemptible=False,
        ),
        now_ns=100,
    ).admitted
    assert broker.snapshot()["active_count"] == 3


def test_cross_instance_concurrent_admission_never_overcommits(tmp_path: Path):
    database = tmp_path / "resource.sqlite3"
    first = GlobalResourceBroker(database, _budget())
    second = GlobalResourceBroker(database, _budget())
    requests = (
        _request("request-a", resources=_vector(cpu=500)),
        _request("request-b", resources=_vector(cpu=500)),
    )

    def admit(index: int):
        return (first if index == 0 else second).admit(requests[index], now_ns=100)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = tuple(pool.map(admit, (0, 1)))
    assert sum(outcome.admitted for outcome in outcomes) == 1
    assert {outcome.reason.split(':', 1)[0] for outcome in outcomes if not outcome.admitted} == {
        "insufficient_resources"
    }
    assert first.snapshot()["active_count"] == 1
    assert first.integrity_check()["event_count"] == 1


def test_snapshot_is_one_consistent_read_during_concurrent_admission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    database = tmp_path / "resource.sqlite3"
    reader = GlobalResourceBroker(database, _budget())
    writer = GlobalResourceBroker(database, _budget())
    reader_has_revision = threading.Event()
    reader_saw_transaction = threading.Event()
    writer_mutated = threading.Event()
    writer_committing = threading.Event()
    writer_committed = threading.Event()
    reader_connect = reader._connect
    writer_connect = writer._connect

    class ReaderConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters=()):
            normalized = " ".join(sql.split())
            if (
                "FROM global_resource_workloads" in normalized
                and "status IN ('active','cleanup_required')" in normalized
            ):
                if self._connection.in_transaction:
                    reader_saw_transaction.set()
                else:
                    assert writer_committed.wait(timeout=5)
            cursor = self._connection.execute(sql, parameters)
            if normalized == "SELECT * FROM global_resource_meta WHERE singleton=1":
                reader_has_revision.set()
                assert writer_mutated.wait(timeout=5)
                assert writer_committing.wait(timeout=5)
            return cursor

        def __getattr__(self, name: str):
            return getattr(self._connection, name)

    class WriterConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters=()):
            normalized = " ".join(sql.split())
            if normalized == "COMMIT":
                writer_committing.set()
            cursor = self._connection.execute(sql, parameters)
            if normalized.startswith("UPDATE global_resource_meta SET revision="):
                writer_mutated.set()
            elif normalized == "COMMIT":
                writer_committed.set()
            return cursor

        def __getattr__(self, name: str):
            return getattr(self._connection, name)

    monkeypatch.setattr(reader, "_connect", lambda: ReaderConnection(reader_connect()))
    monkeypatch.setattr(writer, "_connect", lambda: WriterConnection(writer_connect()))

    def admit_after_snapshot_starts():
        assert reader_has_revision.wait(timeout=5)
        return writer.admit(_request("concurrent-snapshot"), now_ns=100)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(admit_after_snapshot_starts)
        snapshot = reader.snapshot()
        admission = future.result(timeout=5)

    assert reader_saw_transaction.is_set()
    assert admission.admitted
    assert snapshot["revision"] == 0
    assert snapshot["next_fencing_token"] == 1
    assert snapshot["active_count"] == 0
    assert snapshot["active_process_count"] == 0
    assert snapshot["active_activity_count"] == 0
    assert snapshot["provider_quota_reservation_count"] == 0
    assert snapshot["active_leases"] == []
    assert reader.snapshot()["revision"] == 1
    assert reader.snapshot()["active_count"] == 1


def test_active_lease_page_is_atomic_bounded_and_keyset_pageable(tmp_path: Path):
    broker = _broker(tmp_path)
    for index in range(3):
        outcome = broker.admit(_request(f"paged-{index}"), now_ns=100 + index)
        assert outcome.admitted

    first = broker.active_lease_page(limit=2)
    second = broker.active_lease_page(
        after_lease_id=first["next_lease_id"],
        limit=2,
    )

    first_ids = tuple(row["receipt"]["lease_id"] for row in first["active_leases"])
    second_ids = tuple(row["receipt"]["lease_id"] for row in second["active_leases"])
    assert first_ids == tuple(sorted(first_ids))
    assert first_ids + second_ids == tuple(sorted(first_ids + second_ids))
    assert len(set(first_ids + second_ids)) == 3
    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["revision"] == second["revision"] == 3
    assert first["active_count"] == second["active_count"] == 3
    assert first["cleanup_required_count"] == 0
    assert first["requested_limit"] == 2


def test_snapshot_rolls_back_read_transaction_when_a_query_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    broker = _broker(tmp_path)
    original_connect = broker._connect
    statements: list[str] = []

    class RecordingConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters=()):
            statements.append(" ".join(sql.split()))
            return self._connection.execute(sql, parameters)

        def __getattr__(self, name: str):
            return getattr(self._connection, name)

    def fail_active_rows(_connection: sqlite3.Connection):
        raise RuntimeError("forced snapshot query failure")

    monkeypatch.setattr(
        broker,
        "_connect",
        lambda: RecordingConnection(original_connect()),
    )
    monkeypatch.setattr(broker, "_active_rows", fail_active_rows)

    with pytest.raises(RuntimeError, match="forced snapshot query failure"):
        broker.snapshot()

    assert statements[0] == "BEGIN"
    assert statements[-1] == "ROLLBACK"
    assert _broker(tmp_path).snapshot()["revision"] == 0


def test_renew_requires_exact_owner_and_fence_and_strictly_extends(tmp_path: Path):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request("request-1"), now_ns=100).receipt
    assert receipt is not None
    with pytest.raises(GlobalResourceLeaseRejected, match="stale fencing"):
        broker.renew(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token + 1,
            owner_instance_id="instance-1",
            now_ns=110,
            lease_duration_ns=100,
        )
    with pytest.raises(GlobalResourceLeaseRejected, match="does not own"):
        broker.renew(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="instance-2",
            now_ns=110,
            lease_duration_ns=100,
        )
    with pytest.raises(GlobalResourceLeaseRejected, match="strictly extend"):
        broker.renew(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="instance-1",
            now_ns=101,
            lease_duration_ns=1,
        )
    renewed = broker.renew(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id="instance-1",
        now_ns=150,
        lease_duration_ns=100,
    )
    assert renewed.expires_at_ns == 250
    assert renewed.broker_revision == 2
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "renewed",
    ]


def test_release_is_fenced_attributed_idempotent_and_returns_capacity(tmp_path: Path):
    broker = _broker(tmp_path)
    receipt = broker.admit(
        _request("request-1", resources=_vector(cpu=700)), now_ns=100
    ).receipt
    assert receipt is not None
    with pytest.raises(GlobalResourceLeaseRejected, match="operation_id"):
        broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="instance-1",
            operation_id="operation-wrong",
            now_ns=110,
            reason="completed",
        )
    view = broker.release(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        now_ns=110,
        reason="completed",
    )
    assert view.status == "released"
    assert view.terminal_at_ns == 110
    assert view.terminal_reason == "completed"
    assert broker.snapshot()["active_count"] == 0
    assert (
        broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="instance-1",
            operation_id="operation-1",
            now_ns=111,
            reason="completed",
        )
        == view
    )
    replacement = broker.admit(
        _request("request-2", resources=_vector(cpu=700)), now_ns=111
    )
    assert replacement.admitted
    replay_terminal = broker.admit(
        _request("request-1", resources=_vector(cpu=700)), now_ns=111
    )
    assert not replay_terminal.admitted
    assert replay_terminal.reason == "request_id_is_terminal"


def test_forced_release_is_explicitly_revoked(tmp_path: Path):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request("request-1"), now_ns=100).receipt
    assert receipt is not None
    view = broker.release(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        now_ns=110,
        reason="policy_preemption",
        forced=True,
    )
    assert view.status == "revoked"
    assert broker.events()[-1]["event_type"] == "revoked"


def test_expiry_recovery_survives_restart_and_admission_reclaims_capacity(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    expired_receipt = broker.admit(
        _request("request-old", resources=_vector(cpu=700)), now_ns=100
    ).receipt
    assert expired_receipt is not None
    restarted = GlobalResourceBroker(broker.database_path, _budget())
    recovered = restarted.recover_expired(now_ns=200)
    assert len(recovered) == 1
    assert recovered[0].status == "expired"
    assert recovered[0].receipt.lease_id == expired_receipt.lease_id
    assert restarted.recover_expired(now_ns=201) == ()
    assert restarted.admit(
        _request("request-new", resources=_vector(cpu=700), submitted_at_ns=200),
        now_ns=200,
    ).admitted
    assert [event["event_type"] for event in restarted.events()] == [
        "admitted",
        "expired",
        "admitted",
    ]


def test_renew_after_expiry_fails_and_preserves_expiry_transition(tmp_path: Path):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request("request-1"), now_ns=100).receipt
    assert receipt is not None
    with pytest.raises(GlobalResourceLeaseRejected, match="not active"):
        broker.renew(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="instance-1",
            now_ns=200,
            lease_duration_ns=100,
        )
    assert broker.lease_view(receipt.lease_id).status == "expired"
    assert broker.events()[-1]["event_type"] == "expired"


def test_event_hash_corruption_is_detected(tmp_path: Path):
    broker = _broker(tmp_path)
    broker.admit(_request("request-1"), now_ns=100)
    connection = sqlite3.connect(broker.database_path)
    try:
        connection.execute(
            "UPDATE global_resource_events SET payload_json=? WHERE sequence=1",
            (b"{}",),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(GlobalResourceBrokerError, match="hash mismatch"):
        broker.events()
    with pytest.raises(GlobalResourceBrokerError, match="hash mismatch"):
        broker.integrity_check()


def test_process_binding_blocks_release_until_exact_cleanup_is_confirmed(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    pid, start_token = _current_process_identity()
    receipt = broker.admit(
        _request("request-process", duration_ns=1_000), now_ns=100
    ).receipt
    assert receipt is not None
    binding = broker.bind_process(
        receipt,
        pid=pid,
        process_start_token=start_token,
        now_ns=110,
    )
    assert binding.status == "active"
    assert (
        broker.bind_process(
            receipt,
            pid=pid,
            process_start_token=start_token,
            now_ns=111,
        )
        == binding
    )
    assert broker.process_bindings(active_only=True) == (binding,)
    with pytest.raises(GlobalResourceLeaseRejected, match="active processes"):
        broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="instance-1",
            operation_id="operation-1",
            now_ns=120,
            reason="completed",
        )
    stopped, active_view = broker.confirm_process_stopped(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        pid=pid,
        process_start_token=start_token,
        now_ns=120,
        reason="process_exited",
    )
    assert stopped.status == "stopped"
    assert stopped.stopped_at_ns == 120
    assert active_view.status == "active"
    released = broker.release(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        now_ns=130,
        reason="completed",
    )
    assert released.status == "released"
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "process_bound",
        "process_stopped",
        "released",
    ]
    integrity = broker.integrity_check()
    assert integrity["process_binding_count"] == 1
    assert integrity["active_process_count"] == 0


def test_expired_lease_keeps_capacity_until_owned_process_cleanup(tmp_path: Path):
    broker = _broker(tmp_path)
    pid, start_token = _current_process_identity()
    receipt = broker.admit(
        _request("request-old", resources=_vector(cpu=700)), now_ns=100
    ).receipt
    assert receipt is not None
    broker.bind_process(
        receipt,
        pid=pid,
        process_start_token=start_token,
        now_ns=110,
    )
    recovered = broker.recover_expired(now_ns=200)
    assert len(recovered) == 1
    assert recovered[0].status == "cleanup_required"
    snapshot = broker.snapshot()
    assert snapshot["active_count"] == 1
    assert snapshot["cleanup_required_count"] == 1
    assert snapshot["active_process_count"] == 1
    blocked = broker.admit(
        _request(
            "request-new",
            resources=_vector(cpu=700),
            submitted_at_ns=200,
        ),
        now_ns=200,
    )
    assert not blocked.admitted

    reconciliation = broker.reconcile_process_observation(((pid, start_token),))
    assert reconciliation["cleanup_required"][0].lease_id == receipt.lease_id
    assert reconciliation["missing_process"] == ()
    missing = broker.reconcile_process_observation(())
    assert missing["cleanup_required"] == ()
    assert missing["missing_process"][0].lease_id == receipt.lease_id

    stopped, expired = broker.confirm_process_stopped(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        pid=pid,
        process_start_token=start_token,
        now_ns=210,
        reason="watchdog_observed_absent",
    )
    assert stopped.status == "stopped"
    assert expired.status == "expired"
    assert broker.snapshot()["active_count"] == 0
    assert broker.admit(
        _request(
            "request-new",
            resources=_vector(cpu=700),
            submitted_at_ns=200,
        ),
        now_ns=210,
    ).admitted
    assert [event["event_type"] for event in broker.events()][-4:] == [
        "cleanup_required",
        "process_stopped",
        "expired",
        "admitted",
    ]


def test_process_identity_and_receipt_binding_fail_closed(tmp_path: Path):
    broker = _broker(tmp_path)
    pid, start_token = _current_process_identity()
    first = broker.admit(
        _request("request-first", duration_ns=1_000), now_ns=100
    ).receipt
    second = broker.admit(
        _request(
            "request-second",
            resources=_vector(cpu=100),
            operation_id="operation-2",
            owner="instance-2",
            duration_ns=1_000,
        ),
        now_ns=100,
    ).receipt
    assert first is not None and second is not None
    broker.bind_process(first, pid=pid, process_start_token=start_token, now_ns=110)
    with pytest.raises(GlobalResourceBrokerConflict, match="another lease"):
        broker.bind_process(
            second,
            pid=pid,
            process_start_token=start_token,
            now_ns=110,
        )
    with pytest.raises(GlobalResourceLeaseRejected, match="unknown process"):
        broker.confirm_process_stopped(
            lease_id=first.lease_id,
            fencing_token=first.fencing_token,
            owner_instance_id="instance-1",
            operation_id="operation-1",
            pid=pid,
            process_start_token="start-reused",
            now_ns=120,
            reason="wrong_identity",
        )


def test_binding_after_expiry_preserves_expiry_and_never_binds_process(tmp_path: Path):
    broker = _broker(tmp_path)
    pid, start_token = _current_process_identity()
    receipt = broker.admit(_request("request-1"), now_ns=100).receipt
    assert receipt is not None
    with pytest.raises(GlobalResourceLeaseRejected, match="not active"):
        broker.bind_process(
            receipt,
            pid=pid,
            process_start_token=start_token,
            now_ns=200,
        )
    assert broker.lease_view(receipt.lease_id).status == "expired"
    assert broker.process_bindings() == ()
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "expired",
    ]


def test_external_activity_holds_expired_capacity_until_terminal_confirmation(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    receipt = broker.admit(
        _request("request-activity", duration_ns=100),
        now_ns=100,
    ).receipt
    assert receipt is not None
    binding = broker.bind_activity(
        receipt,
        activity_kind="tts_job",
        activity_id="tts-job-activity-1",
        now_ns=110,
    )
    assert binding.status == "active"
    assert broker.activity_bindings(active_only=True) == (binding,)
    with pytest.raises(GlobalResourceLeaseRejected, match="active activities"):
        broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="instance-1",
            operation_id="operation-1",
            now_ns=120,
            reason="completed",
        )

    recovered = broker.recover_expired(now_ns=200)
    assert recovered[0].status == "cleanup_required"
    assert broker.snapshot()["active_activity_count"] == 1
    stopped, expired = broker.confirm_activity_stopped(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        activity_kind="tts_job",
        activity_id="tts-job-activity-1",
        now_ns=210,
        reason="tts_job_completed",
    )
    assert stopped.status == "stopped"
    assert expired.status == "expired"
    assert broker.snapshot()["active_count"] == 0
    assert broker.integrity_check()["activity_binding_count"] == 1
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "activity_bound",
        "cleanup_required",
        "activity_stopped",
        "expired",
    ]


def test_local_reconciliation_retains_live_exact_process_and_recovers_exit(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        now_ns = time.time_ns()
        receipt = broker.admit(
            _request("request-local", duration_ns=10_000_000_000),
            now_ns=now_ns,
        ).receipt
        assert receipt is not None
        child = observe_process_identity(process.pid, observed_at_ns=time.time_ns())
        assert child.process_start_token is not None
        broker.bind_process(
            receipt,
            pid=process.pid,
            process_start_token=child.process_start_token,
            now_ns=time.time_ns(),
        )

        live = broker.reconcile_local_processes(now_ns=time.time_ns())
        assert live["missing_process"] == ()
        assert live["indeterminate_process"] == ()

        process.terminate()
        process.wait(timeout=5)
        missing = broker.reconcile_local_processes(now_ns=time.time_ns())
        assert missing["missing_process"][0].pid == process.pid
        stopped = broker.recover_missing_local_processes(now_ns=time.time_ns())
        assert stopped[0].status == "stopped"
        assert broker.process_bindings(active_only=True) == ()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
            process.wait(timeout=5)


@pytest.mark.parametrize("failing_pragma", ["PRAGMA journal_mode=DELETE", "PRAGMA synchronous=FULL"])
def test_failed_connection_setup_closes_real_sqlite_handle(tmp_path, monkeypatch, failing_pragma):
    broker = _broker(tmp_path)
    real_connect = sqlite3.connect
    opened = []
    failure = sqlite3.OperationalError("simulated busy during connection setup")

    class FailingConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql == failing_pragma:
                raise failure
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        connection = real_connect(*args, **kwargs, factory=FailingConnection)
        opened.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    try:
        with pytest.raises(sqlite3.OperationalError) as raised:
            broker.lease_view("missing-lease")
        assert raised.value is failure
        assert len(opened) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            opened[0].execute("SELECT 1")
    finally:
        for connection in opened:
            connection.close()
