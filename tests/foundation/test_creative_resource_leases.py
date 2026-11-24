from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

import pytest

from agent_rocko.creative_resource_leases import (
    CreativeResourceAdmissionRejected,
    CreativeResourceLeaseAuthority,
    CreativeResourceLeaseError,
    creative_activity_id,
    creative_resource_request,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _vector(cpu: int, *, processes: int = 0) -> ResourceVector:
    return ResourceVector(cpu, 0, processes, 0, 0, {})


def _broker(tmp_path: Path) -> GlobalResourceBroker:
    return GlobalResourceBroker(
        tmp_path / "global.sqlite3",
        ResourceBudget(
            _vector(4_000, processes=16),
            _vector(100),
            _vector(100),
        ),
    )


def _request(
    authority: CreativeResourceLeaseAuthority,
    operation_id: str,
    capability_id: str,
    now_ns: int,
):
    return creative_resource_request(
        capability_id=capability_id,
        operation_id=operation_id,
        workload_kind="tts" if capability_id == "tts.synthesize" else "omni",
        owner_instance_id=authority.owner_instance_id,
        requested=_vector(200),
        submitted_at_ns=now_ns,
    )


def _admit(
    authority: CreativeResourceLeaseAuthority,
    operation_id: str,
    capability_id: str,
    now_ns: int,
):
    activity_kind = (
        "tts_job" if capability_id == "tts.synthesize" else "comfy_workflow"
    )
    return authority.admit(
        _request(authority, operation_id, capability_id, now_ns),
        capability_id=capability_id,
        activity_kind=activity_kind,
        activity_id=creative_activity_id(capability_id, operation_id),
        now_ns=now_ns,
    )


def test_activity_lease_is_durable_idempotent_and_released_exactly(tmp_path: Path):
    broker = _broker(tmp_path)
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    now = max(time.time_ns(), 1)
    admitted = _admit(authority, "comfy-operation-1", "comfy.workflows", now)
    replay = authority.admit(
        admitted.request,
        capability_id="comfy.workflows",
        activity_kind="comfy_workflow",
        activity_id=admitted.activity_id,
        now_ns=now + 1,
    )

    assert replay.receipt == admitted.receipt
    assert broker.lease_view(admitted.receipt.lease_id).status == "active"
    assert len(broker.activity_bindings(active_only=True)) == 1
    assert broker.process_bindings(active_only=True) == ()
    public = authority.public_summary("comfy-operation-1")
    assert "fencing_token" not in public
    assert public["status"] == "active"

    released = authority.release(
        "comfy-operation-1", now_ns=now + 2, reason="comfy_completed_confirmed"
    )
    repeated = authority.release(
        "comfy-operation-1", now_ns=now + 3, reason="comfy_completed_confirmed"
    )
    assert repeated == released
    assert broker.lease_view(admitted.receipt.lease_id).status == "released"
    assert broker.activity_bindings(active_only=True) == ()


def test_tts_reusable_pid_is_observed_without_false_process_ownership(tmp_path: Path):
    broker = _broker(tmp_path)
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    now = max(time.time_ns(), 1)
    _admit(authority, "tts-operation-1", "tts.synthesize", now)
    authority.attach_external_job("tts-operation-1", "private-job-1", now_ns=now + 1)
    identity = observe_process_identity(os.getpid(), observed_at_ns=now + 2)
    assert identity.exact_identity is not None
    pid, token = identity.exact_identity
    active = {
        "worker_id": "kokoro-1",
        "pid": pid,
        "process_start_token": token,
        "first_assigned_at_ns": now + 3,
        "last_assigned_at_ns": now + 3,
        "released_at_ns": None,
        "assignment_count": 1,
        "status": "active",
    }
    assert authority.record_worker_bindings(
        "tts-operation-1", [active], now_ns=now + 4
    ) == 1
    assert broker.process_bindings(active_only=True) == ()

    released = {
        **active,
        "released_at_ns": now + 5,
        "status": "released",
    }
    authority.observe_external_status(
        "tts-operation-1",
        "completed",
        now_ns=now + 6,
        worker_bindings=[released],
    )
    assert authority.worker_binding_count("tts-operation-1") == 1
    assert authority.public_summary("tts-operation-1")["status"] == "released"
    # The reusable worker remains alive; only its exact assignment ended.
    assert observe_process_identity(pid, observed_at_ns=now + 7).exact_identity == (
        pid,
        token,
    )


def test_worker_observation_ignores_stale_polls_but_reactivation_fails_closed(tmp_path: Path):
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        _broker(tmp_path),
        owner_instance_id="ar-instance",
    )
    now = max(time.time_ns(), 1)
    _admit(authority, "tts-operation-regression", "tts.synthesize", now)
    pid = os.getpid()
    token = observe_process_identity(pid, observed_at_ns=now + 1).process_start_token
    binding = {
        "worker_id": "f5-1",
        "pid": pid,
        "process_start_token": token,
        "first_assigned_at_ns": now + 2,
        "last_assigned_at_ns": now + 4,
        "released_at_ns": now + 5,
        "assignment_count": 2,
        "status": "released",
    }
    authority.record_worker_bindings(
        "tts-operation-regression", [binding], now_ns=now + 6
    )
    with pytest.raises(CreativeResourceLeaseError, match="regressed"):
        authority.record_worker_bindings("tts-operation-regression",
            [{**binding, "released_at_ns": None, "status": "active"}], now_ns=now + 7)
    authority.record_worker_bindings("tts-operation-regression",
        [{**binding, "released_at_ns": None, "status": "active",
          "assignment_count": 3, "last_assigned_at_ns": now + 8}], now_ns=now + 9)
    authority.record_worker_bindings(
            "tts-operation-regression",
            [
                {
                    **binding,
                    "last_assigned_at_ns": now + 3,
                    "assignment_count": 1,
                }
            ],
            now_ns=now + 7,
        )
    # A stale binding must not prevent a current terminal status releasing the
    # operation's activity lease. The worker's own residency remains separate.
    authority.observe_external_status('tts-operation-regression', 'completed',
        now_ns=now + 10, worker_bindings=[binding])
    assert authority.public_summary('tts-operation-regression')['status'] == 'released'


def test_shutdown_releases_all_logical_activities_after_workers_stop(tmp_path: Path):
    broker = _broker(tmp_path)
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    now = max(time.time_ns(), 1)
    _admit(authority, "tts-shutdown", "tts.synthesize", now)
    _admit(authority, "comfy-shutdown", "comfy.workflows", now + 1)

    receipt = authority.shutdown()
    assert receipt["clean"] is True
    assert receipt["released_count"] == 2
    assert authority.active_records() == ()
    assert broker.activity_bindings(active_only=True) == ()


def test_shutdown_closes_prepared_record_after_known_admission_rejection(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(
        tmp_path / "global.sqlite3",
        ResourceBudget(_vector(100), _vector(10), _vector(10)),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    now = max(time.time_ns(), 1)

    with pytest.raises(CreativeResourceAdmissionRejected):
        _admit(authority, "tts-rejected", "tts.synthesize", now)

    assert authority.get("tts-rejected").status == "prepared"
    receipt = authority.shutdown()
    assert receipt["clean"] is True
    assert receipt["released_count"] == 1
    assert authority.get("tts-rejected").status == "released"


def test_prepared_receipt_replays_idempotent_binding_after_activation_crash(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    database = tmp_path / "creative.sqlite3"
    authority = CreativeResourceLeaseAuthority(
        database,
        broker,
        owner_instance_id="ar-instance",
    )
    now = max(time.time_ns(), 1)
    admitted = _admit(authority, "comfy-activation-crash", "comfy.workflows", now)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE creative_resource_operations SET status='prepared' "
            "WHERE operation_id=?",
            (admitted.operation_id,),
        )

    restarted = CreativeResourceLeaseAuthority(
        database,
        broker,
        owner_instance_id="ar-instance",
    )
    recovered = restarted.admit(
        admitted.request,
        capability_id=admitted.capability_id,
        activity_kind=admitted.activity_kind,
        activity_id=admitted.activity_id,
        now_ns=now + 1,
    )

    assert recovered.status == "active"
    assert recovered.receipt == admitted.receipt
    assert len(broker.activity_bindings(active_only=True)) == 1
    restarted.release(
        recovered.operation_id,
        now_ns=now + 2,
        reason="recovered_activity_completed",
    )
    assert broker.activity_bindings(active_only=True) == ()


def test_release_recovers_broker_receipt_missing_from_prepared_local_record(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    database = tmp_path / "creative.sqlite3"
    authority = CreativeResourceLeaseAuthority(
        database,
        broker,
        owner_instance_id="ar-instance",
    )
    now = max(time.time_ns(), 1)
    admitted = _admit(authority, "tts-receipt-crash", "tts.synthesize", now)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE creative_resource_operations "
            "SET status='prepared',receipt_json=NULL WHERE operation_id=?",
            (admitted.operation_id,),
        )

    restarted = CreativeResourceLeaseAuthority(
        database,
        broker,
        owner_instance_id="ar-instance",
    )
    released = restarted.release(
        admitted.operation_id,
        now_ns=now + 1,
        reason="receipt_crash_reconciled",
    )

    assert released.status == "released"
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.lease_view(admitted.receipt.lease_id).status == "released"
