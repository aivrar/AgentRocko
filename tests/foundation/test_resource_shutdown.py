from __future__ import annotations

import sys
import time

import pytest

from agent_rocko.distro_containment import (
    DistroProcessContainment,
    DistroShutdownIncomplete,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.resource_shutdown import GlobalResourceShutdownParticipant


def _vector(cpu: int, processes: int) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=cpu * 1024,
        process_slots=processes,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={},
    )


def _broker(tmp_path) -> GlobalResourceBroker:
    budget = ResourceBudget(
        total=_vector(1000, 10),
        interactive_reserve=_vector(100, 1),
        recovery_reserve=_vector(100, 1),
    )
    return GlobalResourceBroker(tmp_path / "resources.sqlite3", budget)


def _admit(broker: GlobalResourceBroker, request_id: str):
    now = max(time.time_ns(), 1)
    outcome = broker.admit(
        GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=request_id,
            operation_id=f"operation-{request_id}",
            workload_id=f"workload-{request_id}",
            workload_kind="model",
            owner_instance_id="distro-resource-test",
            admission_class=AdmissionClass("batch"),
            requested=_vector(100, 1),
            submitted_at_ns=now,
            lease_duration_ns=60 * 1_000_000_000,
            priority=100,
            preemptible=True,
        ),
        now_ns=now,
    )
    assert outcome.receipt is not None
    return outcome.receipt


def _containment(tmp_path) -> DistroProcessContainment:
    return DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-resource-test",
    )


def test_resource_shutdown_stops_exact_contained_process_then_releases_lease(
    tmp_path,
):
    broker = _broker(tmp_path)
    containment = _containment(tmp_path)
    receipt = _admit(broker, "process")
    process, record = containment.launch(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        component_id="resource-process",
        operation_id=receipt.request.operation_id,
        cwd=tmp_path,
        observed_at_ns=max(time.time_ns(), 1),
    )
    try:
        broker.bind_process(
            receipt,
            pid=record.pid,
            process_start_token=record.process_start_token,
            now_ns=max(time.time_ns(), 1),
        )

        result = GlobalResourceShutdownParticipant(broker, containment).stop()
        assert result["clean"]
        assert process.returncode is not None
        process.wait(timeout=10)
        assert broker.snapshot()["active_count"] == 0
        assert containment.active() == ()
    finally:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        finally:
            process.wait(timeout=10)


def test_resource_shutdown_refuses_to_invent_activity_cleanup(tmp_path):
    broker = _broker(tmp_path)
    containment = _containment(tmp_path)
    receipt = _admit(broker, "activity")
    broker.bind_activity(
        receipt,
        activity_kind="provider_request",
        activity_id="provider-request-1",
        now_ns=max(time.time_ns(), 1),
    )
    participant = GlobalResourceShutdownParticipant(broker, containment)
    with pytest.raises(DistroShutdownIncomplete, match="activity owner"):
        participant.stop()

    broker.confirm_activity_stopped(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        activity_kind="provider_request",
        activity_id="provider-request-1",
        now_ns=max(time.time_ns(), 1),
        reason="fixture_owner_confirmed",
    )
    assert participant.stop()["clean"]


def test_resource_shutdown_recovers_activity_whose_exact_local_owner_exited(tmp_path):
    broker = _broker(tmp_path)
    containment = _containment(tmp_path)
    receipt = _admit(broker, "dead-owner-activity")
    # Have a short-lived child process bind the local-owner activity and exit
    # without releasing it, mimicking a crashed server process during shutdown.
    script = (
        "import json, sys, time\n"
        "from pathlib import Path\n"
        "from agent_rocko.global_resource_broker import GlobalResourceBroker\n"
        "from agent_rocko.global_resource_contracts import GlobalResourceLeaseReceipt\n"
        "from agent_rocko.resource_contracts import ResourceBudget\n"
        "db, budget_json, receipt_json = sys.argv[1:4]\n"
        "broker = GlobalResourceBroker(Path(db), ResourceBudget.from_dict(json.loads(budget_json)))\n"
        "receipt = GlobalResourceLeaseReceipt.from_dict(json.loads(receipt_json))\n"
        "broker.bind_activity(receipt, activity_kind='provider_request', activity_id='provider-request-dead-owner', now_ns=max(time.time_ns(), 1), local_owner=True)\n"
    )
    import json
    import subprocess
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(broker.database_path),
            json.dumps(broker.budget.as_dict()),
            json.dumps(receipt.as_dict()),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert broker.snapshot()["active_activity_count"] == 1

    participant = GlobalResourceShutdownParticipant(broker, containment)
    result = participant.stop()
    assert result["clean"]
    assert broker.snapshot()["active_count"] == 0
    assert broker.snapshot()["active_activity_count"] == 0
