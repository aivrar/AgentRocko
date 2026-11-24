"""Pure tests for the bounded whole-product scheduler waiting read plane."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_scheduler_waiting_projection import (
    GlobalSchedulerWaitingProjection,
    GlobalSchedulerWaitingProjectionError,
    GlobalSchedulerWaitingSnapshot,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.product_operation_contracts import (
    DurableGraphProjectionSource,
    ProductOperationProjectionDirectory,
    ProductSchedulerSourceSnapshot,
)
from agent_rocko.resource_contracts import ResourceVector


class _NonSchedulerSource:
    def __init__(self, operation_id: str) -> None:
        self.operation_id = operation_id

    def snapshot(self):
        return None

    def events(self, *, after_cursor: int, limit: int, generation: str | None):
        raise AssertionError("scheduler projection must not read source events")


class _MismatchedSchedulerSource(_NonSchedulerSource):
    def scheduler_waiting_snapshot(self, *, observed_at_ns: int):
        return ProductSchedulerSourceSnapshot(
            schema_version=1,
            operation_id="operation-other",
            source_generation="generation-other",
            source_revision=1,
            source_event_cursor=1,
            graph_id="graph-other",
            graph_revision=1,
            operation_state="active",
            scheduler_eligible=True,
            observed_at_ns=observed_at_ns,
            ready_but_unadmitted_count=0,
            dependency_waiting_count=0,
            not_yet_eligible_count=0,
            failed_dependency_count=0,
        )


def _request(
    operation_id: str,
    workload_id: str,
    *,
    submitted_at_ns: int = 100,
) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=f"request-{operation_id}-{workload_id}",
        operation_id=operation_id,
        workload_id=workload_id,
        workload_kind="model",
        owner_instance_id="capsule-rocko",
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(100, 1_000, 1, 0, 0, {}),
        submitted_at_ns=submitted_at_ns,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )


def _authority(
    tmp_path: Path,
    operation_id: str,
    *,
    mixed_waiting: bool,
) -> DurableOperationGraphAuthority:
    session = SessionIdentity(
        1,
        "agent_rocko",
        "build-scheduler",
        "instance-scheduler",
        f"session-{operation_id}",
    )
    if mixed_waiting:
        items = (
            GlobalScheduledWork(_request(operation_id, "ready"), (), 1, ()),
            GlobalScheduledWork(
                _request(operation_id, "dependency"), ("ready",), 1, ()
            ),
            GlobalScheduledWork(
                _request(operation_id, "future", submitted_at_ns=1_000), (), 1, ()
            ),
            GlobalScheduledWork(_request(operation_id, "failed-root"), (), 1, ()),
            GlobalScheduledWork(
                _request(operation_id, "failed-child"), ("failed-root",), 1, ()
            ),
        )
    else:
        items = (GlobalScheduledWork(_request(operation_id, "ready"), (), 1, ()),)
    authority = DurableOperationGraphAuthority(
        HarnessEventStore(tmp_path / f"{operation_id}.sqlite3"),
        ImmutableHarnessArtifactStore(tmp_path / f"{operation_id}-artifacts"),
        session=session,
        operation_id=operation_id,
    )
    result = authority.create(
        GlobalWorkGraph(
            schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
            graph_id=f"graph-{operation_id}",
            revision=1,
            items=items,
        ),
        owner_capsule_id="capsule-rocko",
        created_at_ns=100,
        command_id=f"create-{operation_id}",
    )
    if mixed_waiting:
        authority.transition_workload(
            "failed-root",
            "failed",
            expected_operation_revision=result.snapshot.revision,
            expected_workload_attempt=0,
            observed_at_ns=150,
            command_id=f"fail-{operation_id}",
            failure_reason="test_failure",
        )
    return authority


def test_projection_splits_exact_frontier_without_admission_or_content(tmp_path: Path):
    active = _authority(tmp_path, "operation-active", mixed_waiting=True)
    paused = _authority(tmp_path, "operation-paused", mixed_waiting=False)
    paused_snapshot = paused.snapshot()
    assert paused_snapshot is not None
    paused.change_status(
        "paused",
        expected_operation_revision=paused_snapshot.revision,
        observed_at_ns=160,
        command_id="pause-operation",
    )
    directory = ProductOperationProjectionDirectory(
        (
            DurableGraphProjectionSource(active),
            _NonSchedulerSource("operation-generic"),
            DurableGraphProjectionSource(paused),
        ),
        generation="operation-directory:test-scheduler",
    )

    result = GlobalSchedulerWaitingProjection(directory).project(observed_at_ns=200)
    document = result.as_dict()

    assert result.examined_operation_count == 3
    assert result.durable_scheduler_source_count == 2
    assert result.active_scheduler_source_count == 1
    assert result.pending_workload_count == 4
    assert result.ready_but_unadmitted_count == 1
    assert result.dependency_waiting_count == 1
    assert result.not_yet_eligible_count == 1
    assert result.failed_dependency_count == 1
    assert result.coverage_complete is True
    assert result.has_more is False
    assert result.broker_queue_available is False
    assert result.broker_queue_history_available is False
    assert result.admission_history_included is False
    assert result.performs_admission is False
    assert result.mutates_state is False
    assert active.resource_broker is None
    assert active.snapshot().revision == 2
    assert paused.snapshot().revision == 2
    assert "prompt" not in repr(document).casefold()
    assert "path" not in repr(document).casefold()
    assert GlobalSchedulerWaitingSnapshot.from_dict(document) == result


def test_projection_is_bounded_and_reports_a_reusable_directory_cursor():
    directory = ProductOperationProjectionDirectory(
        tuple(_NonSchedulerSource(f"operation-{index:03d}") for index in range(4)),
        generation="operation-directory:test-page",
    )
    projection = GlobalSchedulerWaitingProjection(directory)

    first = projection.project(observed_at_ns=200, limit=2)
    second = projection.project(
        observed_at_ns=201,
        after_operation_id=first.next_operation_id,
        limit=2,
    )

    assert first.next_operation_id == "operation-001"
    assert first.has_more is True
    assert first.coverage_complete is False
    assert second.after_operation_id == "operation-001"
    assert second.next_operation_id == "operation-003"
    assert second.has_more is False
    assert second.coverage_complete is False
    assert first.directory_generation == second.directory_generation
    assert first.directory_revision == second.directory_revision


def test_snapshot_rejects_global_coverage_on_a_cursored_slice():
    directory = ProductOperationProjectionDirectory(
        (_NonSchedulerSource("operation-001"),)
    )
    result = GlobalSchedulerWaitingProjection(directory).project(
        observed_at_ns=200,
        after_operation_id="operation-000",
    )

    assert result.has_more is False
    assert result.coverage_complete is False
    document = result.as_dict()
    document["coverage_complete"] = True
    with pytest.raises(ValueError, match="global coverage truth differs"):
        GlobalSchedulerWaitingSnapshot.from_dict(document)

    missing_generation = result.as_dict()
    missing_generation["directory_generation"] = None
    with pytest.raises(ValueError, match="directory_generation is required"):
        GlobalSchedulerWaitingSnapshot.from_dict(missing_generation)


def test_projection_fails_closed_if_directory_revision_changes(monkeypatch, tmp_path):
    authority = _authority(tmp_path, "operation-stable", mixed_waiting=False)
    directory = ProductOperationProjectionDirectory(
        (DurableGraphProjectionSource(authority),),
        generation="operation-directory:test-drift",
    )
    original = directory.scheduler_waiting_snapshot
    mutated = False

    def mutate_after_read(operation_id: str, *, observed_at_ns: int):
        nonlocal mutated
        result = original(operation_id, observed_at_ns=observed_at_ns)
        if not mutated:
            mutated = True
            directory.register(_NonSchedulerSource("operation-new"))
        return result

    monkeypatch.setattr(directory, "scheduler_waiting_snapshot", mutate_after_read)

    with pytest.raises(
        GlobalSchedulerWaitingProjectionError,
        match="directory changed",
    ):
        GlobalSchedulerWaitingProjection(directory).project(observed_at_ns=200)


def test_directory_rejects_a_scheduler_source_identity_mismatch():
    directory = ProductOperationProjectionDirectory(
        (_MismatchedSchedulerSource("operation-expected"),)
    )

    with pytest.raises(RuntimeError, match="operation identity differs"):
        directory.scheduler_waiting_snapshot(
            "operation-expected",
            observed_at_ns=200,
        )
