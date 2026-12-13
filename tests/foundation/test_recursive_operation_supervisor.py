from __future__ import annotations

import hashlib
import threading
from dataclasses import replace
from itertools import count
from pathlib import Path

import pytest

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, HarnessExecutionLeaseUnavailable
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.operation_graph_contracts import OperationAcceptanceResult
from agent_rocko.recursive_operation_supervisor import (
    RecursiveOperationSupervisor,
    SupervisedAcceptanceEvidence,
    SupervisedWorkloadContext,
    SupervisedWorkloadOutcome,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _session() -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")


def _clock(start: int = 1_000_000_000):
    values = count(start)
    lock = threading.Lock()

    def now() -> int:
        with lock:
            return next(values)

    return now


def _budget() -> ResourceBudget:
    return ResourceBudget(
        ResourceVector(1_000, 1_000_000, 8, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
    )


def _work(
    workload_id: str,
    dependencies: tuple[str, ...] = (),
    *,
    owner: str = "rocko",
) -> GlobalScheduledWork:
    return GlobalScheduledWork(
        GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"request-{workload_id}",
            operation_id="operation-1",
            workload_id=workload_id,
            workload_kind="model",
            owner_instance_id=owner,
            admission_class=AdmissionClass("batch"),
            requested=ResourceVector(200, 200_000, 1, 0, 0, {}),
            submitted_at_ns=100,
            lease_duration_ns=10_000_000_000,
            priority=100,
            preemptible=True,
        ),
        dependencies,
        10,
        (f"check-{workload_id}",),
    )


def _authority(tmp_path: Path, items: tuple[GlobalScheduledWork, ...]):
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    authority = DurableOperationGraphAuthority(
        HarnessEventStore(tmp_path / "events.sqlite3"),
        ImmutableHarnessArtifactStore(tmp_path / "artifacts"),
        session=_session(),
        operation_id="operation-1",
        resource_broker=broker,
    )
    graph = GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "work-graph-1",
        1,
        items,
    )
    authority.create(
        graph,
        owner_capsule_id="rocko",
        created_at_ns=100,
        command_id="create-operation",
    )
    return authority, broker


def _passed(workload_id: str) -> SupervisedWorkloadOutcome:
    return SupervisedWorkloadOutcome(
        "succeeded",
        (
            SupervisedAcceptanceEvidence(
                f"check-{workload_id}",
                "passed",
                hashlib.sha256(workload_id.encode()).hexdigest(),
            ),
        ),
    )


def _prepared_wait(authority, context, **overrides):
    workload_id = context.workload.request.workload_id
    payload = {
        "operation_id": context.operation_id,
        "workload_id": workload_id,
        "attempt": context.attempt,
        "capsule_id": context.workload.request.owner_instance_id,
        **overrides,
    }
    event = authority.event_store.append_command(
        command_id=f"prepare-wait-{workload_id}",
        command=payload,
        stream_id=authority.stream_id,
        stream_kind="operation",
        session=authority.session,
        operation_id=authority.operation_id,
        correlation_id=workload_id,
        events=(HarnessEventSpec("orchestrator.workload.child_wait_prepared", payload),),
    )[0]
    return SupervisedWorkloadOutcome("waiting_children", suspension_evidence_sha256=event.event_hash)


@pytest.mark.parametrize("same_run_id", [False, True])
def test_wait_releases_original_lease_then_resumes_without_executor_or_readmission(tmp_path, same_run_id):
    authority, broker = _authority(tmp_path, (_work("parent"), _work("review", ("parent",))))
    calls = []

    def parent(context):
        calls.append("parent")
        outcome = _prepared_wait(authority, context)
        # Preparation alone cannot release the executing workload's capacity.
        assert broker.lease_view(context.receipt.lease_id).status == "active"
        return outcome

    def review(context):
        calls.append("review")
        return _passed("review")

    executors = {"parent": parent, "review": review}
    first = RecursiveOperationSupervisor(authority, broker, executors, clock_ns=_clock()).run(run_id="wait")
    assert first.status == "waiting_children"
    parent_state = next(item for item in first.snapshot.workloads if item.workload_id == "parent")
    assert parent_state.state == "waiting_children"
    assert parent_state.acceptance_results == ()
    assert parent_state.suspension_evidence_sha256 is not None
    assert broker.lease_view(parent_state.lease_id).status == "released"
    assert broker.snapshot()["active_count"] == 0
    assert authority.ready_frontier(now_ns=2_000_000_000).ready == ()

    reconstructed = DurableOperationGraphAuthority(
        authority.event_store, authority.artifact_store, session=authority.session,
        operation_id=authority.operation_id, resource_broker=broker,
    )
    resolutions = []

    def resolver(state):
        resolutions.append(state.suspension_evidence_sha256)
        assert state.lease_id == parent_state.lease_id
        assert broker.lease_view(state.lease_id).status == "released"
        return None if len(resolutions) == 1 else _passed("parent")

    supervisor = RecursiveOperationSupervisor(
        reconstructed, broker, executors, waiting_resolver=resolver, clock_ns=_clock(2_000_000_000),
    )
    assert supervisor.run(run_id="wait" if same_run_id else "still-waiting").status == "waiting_children"
    assert calls == ["parent"]
    resumed = supervisor.run(run_id="wait" if same_run_id else "child-completed")
    assert resumed.status == "completed"
    assert calls == ["parent", "review"]
    completed = next(item for item in resumed.snapshot.workloads if item.workload_id == "parent")
    assert completed.lease_id == parent_state.lease_id
    assert completed.attempt == 1
    assert completed.suspension_evidence_sha256 == parent_state.suspension_evidence_sha256
    assert broker.snapshot()["active_count"] == 0


def test_wait_does_not_block_unrelated_work_with_one_executor_slot(tmp_path):
    authority, broker = _authority(tmp_path, (_work("parent"), _work("sibling")))
    calls = []

    def execute(context):
        name = context.workload.request.workload_id
        calls.append(name)
        return _prepared_wait(authority, context) if name == "parent" else _passed(name)

    result = RecursiveOperationSupervisor(
        authority, broker, {"parent": execute, "sibling": execute}, clock_ns=_clock(),
    ).run(run_id="wait-with-sibling", max_workers=1)
    assert result.status == "waiting_children"
    assert calls == ["parent", "sibling"]
    assert broker.snapshot()["active_count"] == 0


def test_wait_is_reported_after_final_pass_joins_executor(tmp_path):
    authority, broker = _authority(tmp_path, (_work("parent"),))
    result = RecursiveOperationSupervisor(
        authority, broker, {"parent": lambda context: _prepared_wait(authority, context)},
        clock_ns=_clock(),
    ).run(run_id="one-pass-wait", max_passes=1)
    assert result.status == "waiting_children"
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("completed", [False, True])
def test_pause_during_wait_resolution_stops_before_next_resolver_or_reviewer(tmp_path, completed):
    authority, broker = _authority(tmp_path, (
        _work("parent-a"), _work("parent-b"), _work("review", ("parent-a", "parent-b")),
    ))
    calls = []

    def execute(context):
        name = context.workload.request.workload_id
        calls.append(name)
        return _prepared_wait(authority, context) if name.startswith("parent") else _passed(name)

    executors = {name: execute for name in ("parent-a", "parent-b", "review")}
    assert RecursiveOperationSupervisor(authority, broker, executors, clock_ns=_clock()).run(run_id="prepare").status == "waiting_children"
    resolved = []

    def resolver(state):
        resolved.append(state.workload_id)
        authority.change_status(
            "paused", expected_operation_revision=authority.snapshot().revision,
            observed_at_ns=2_000_000_000, command_id="pause-during-resolution",
        )
        return _passed(state.workload_id) if completed else None

    supervisor = RecursiveOperationSupervisor(
        authority, broker, executors, waiting_resolver=resolver, clock_ns=_clock(2_000_000_001),
    )
    result = supervisor.run(run_id="pause-wait")
    assert result.status in {"paused", "draining"}
    assert supervisor.wait_for_drain(timeout=3)
    settled = authority.snapshot()
    assert settled.status == "paused"
    assert resolved == ["parent-a"]
    assert sorted(calls) == ["parent-a", "parent-b"]
    assert settled.workloads[0].state == ("completed" if completed else "waiting_children")
    assert settled.workloads[1].state == "waiting_children"
    assert broker.snapshot()["active_count"] == 0


def test_supervisor_ownership_blocks_same_operation_during_prepared_executor_unwind(tmp_path):
    authority, broker = _authority(tmp_path, (_work("parent"),))
    prepared = threading.Event()
    unwind = threading.Event()
    results, errors, recovered = [], [], []

    def execute(context):
        outcome = _prepared_wait(authority, context)
        prepared.set()
        assert unwind.wait(5)
        return outcome

    def first_run():
        try:
            results.append(RecursiveOperationSupervisor(
                authority, broker, {"parent": execute}, clock_ns=_clock(),
            ).run(run_id="first-owner"))
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=first_run, name="test-supervisor-owner")
    thread.start()
    try:
        assert prepared.wait(5)
        second = RecursiveOperationSupervisor(
            authority, broker, {"parent": execute}, clock_ns=_clock(2_000_000_000),
            suspension_resolver=lambda state: recovered.append(state),
        ).run(run_id="concurrent-owner")
        assert second.status == "busy"
        assert second.indeterminate_workload_ids == ()
        assert second.executed_workload_ids == ()
        assert recovered == []
        assert broker.lease_view(second.snapshot.workloads[0].lease_id).status == "active"

        # A distinct child operation shares the event store/broker yet owns a
        # different supervisor H1 lease and remains runnable.
        child = DurableOperationGraphAuthority(
            authority.event_store, authority.artifact_store, session=authority.session,
            operation_id="operation-child", resource_broker=broker,
        )
        work = _work("child")
        child.create(
            GlobalWorkGraph(1, "child-graph", 1, (replace(work, request=replace(work.request, operation_id="operation-child")),)),
            owner_capsule_id="rocko", created_at_ns=100, command_id="create-child-operation",
        )
        assert RecursiveOperationSupervisor(
            child, broker, {"child": lambda _context: _passed("child")}, clock_ns=_clock(2_000_000_000),
        ).run(run_id="independent-child").status == "completed"
    finally:
        unwind.set()
        thread.join(5)
    assert not thread.is_alive()
    assert errors == []
    assert results[0].status == "waiting_children"
    # The H1 lease is released on durable wait, so the next owner can enter.
    assert RecursiveOperationSupervisor(
        authority, broker, {"parent": execute}, clock_ns=_clock(3_000_000_000),
    ).run(run_id="next-owner").status == "waiting_children"
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("proof", ["valid", "none", "invalid", "exception"])
def test_orphan_running_recovers_only_exact_prepared_wait_under_supervisor_ownership(tmp_path, proof):
    authority, broker = _authority(tmp_path, (_work("parent"),))
    admitted = authority.admit_ready(
        expected_operation_revision=authority.snapshot().revision, now_ns=1_000_000_000,
        command_id="admit-before-interruption",
    )
    receipt = admitted.admission.admitted[0]
    authority.transition_workload(
        "parent", "running", expected_operation_revision=admitted.snapshot.revision,
        expected_workload_attempt=1, observed_at_ns=1_000_000_001,
        command_id="running-before-interruption",
    )
    context = SupervisedWorkloadContext(authority.operation_id, _work("parent"), 1, receipt, ())
    outcome = _prepared_wait(authority, context)
    called, resolved = [], []

    def recover(state):
        execution_id = "recursive-supervisor-" + hashlib.sha256(authority.stream_id.encode()).hexdigest()
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            authority.event_store.acquire_execution_lease(execution_id)
        assert state.state == "running"
        if proof == "exception":
            raise ValueError("prepared artifact proof failed")
        return outcome.suspension_evidence_sha256 if proof == "valid" else "a" * 64 if proof == "invalid" else None

    def resolver(state):
        resolved.append(True)
        assert broker.lease_view(state.lease_id).status == "released"
        return _passed("parent")

    result = RecursiveOperationSupervisor(
        authority, broker, {"parent": lambda _context: called.append(True)},
        clock_ns=_clock(2_000_000_000), suspension_resolver=recover, waiting_resolver=resolver,
    ).run(run_id="recover-prepared-interruption")
    assert called == []
    if proof == "valid":
        assert result.status == "completed"
        assert result.snapshot.workloads[0].suspension_evidence_sha256 == outcome.suspension_evidence_sha256
        assert resolved == [True]
        assert broker.snapshot()["active_count"] == 0
    else:
        assert result.status == ("indeterminate" if proof == "none" else "cleanup_failed")
        assert result.snapshot.workloads[0].state == "running"
        assert broker.lease_view(receipt.lease_id).status == "active"
        assert resolved == []


def test_reconstructed_wait_finishes_post_commit_lease_release_before_resolution(tmp_path, monkeypatch):
    authority, broker = _authority(tmp_path, (_work("parent"),))
    calls = []

    def execute(context):
        calls.append(True)
        return _prepared_wait(authority, context)

    initial = RecursiveOperationSupervisor(authority, broker, {"parent": execute}, clock_ns=_clock())
    def crash_after_commit(*_args):
        raise RuntimeError("simulated post-suspension release interruption")
    monkeypatch.setattr(initial, "_settle_waiting_lease", crash_after_commit)
    assert initial.run(run_id="release-interrupted").status == "cleanup_failed"
    state = authority.snapshot().workloads[0]
    assert state.state == "waiting_children"
    assert broker.lease_view(state.lease_id).status == "active"

    def resolver(waiting):
        assert broker.lease_view(waiting.lease_id).status == "released"
        return _passed("parent")

    restarted = RecursiveOperationSupervisor(
        authority, broker, {"parent": execute}, waiting_resolver=resolver, clock_ns=_clock(2_000_000_000),
    ).run(run_id="reconcile-release")
    assert restarted.status == "completed"
    assert calls == [True]
    assert restarted.snapshot.workloads[0].lease_id == state.lease_id
    assert broker.snapshot()["active_count"] == 0


def test_wait_cleanup_failure_prevents_resolution_until_exact_activity_stops(tmp_path):
    authority, broker = _authority(tmp_path, (_work("parent"),))
    receipt_holder = []
    resolved = []

    def execute(context):
        receipt_holder.append(context.receipt)
        broker.bind_activity(context.receipt, activity_kind="remote_job", activity_id="still-owned", now_ns=1_000_000_002)
        return _prepared_wait(authority, context)

    def resolver(_state):
        resolved.append(True)
        return _passed("parent")

    supervisor = RecursiveOperationSupervisor(
        authority, broker, {"parent": execute}, waiting_resolver=resolver, clock_ns=_clock(),
    )
    assert supervisor.run(run_id="cleanup-fails").status == "cleanup_failed"
    assert authority.snapshot().workloads[0].state == "waiting_children"
    assert supervisor.run(run_id="cleanup-still-fails").status == "cleanup_failed"
    assert resolved == []
    receipt = receipt_holder[0]
    broker.confirm_activity_stopped(
        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id, operation_id=receipt.request.operation_id,
        activity_kind="remote_job", activity_id="still-owned", now_ns=1_000_000_100,
        reason="owned_remote_job_completed",
    )
    assert supervisor.run(run_id="cleanup-reconciled").status == "completed"
    assert len(receipt_holder) == len(resolved) == 1
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("resolution", ["exception", "invalid", "repeat_wait", "missing_acceptance"])
def test_wait_resolver_failure_never_replays_provider(tmp_path, resolution):
    authority, broker = _authority(tmp_path, (_work("parent"),))
    calls = []

    def execute(context):
        calls.append(True)
        return _prepared_wait(authority, context)

    first = RecursiveOperationSupervisor(authority, broker, {"parent": execute}, clock_ns=_clock()).run(run_id="prepare")

    def resolver(state):
        if resolution == "exception":
            raise RuntimeError("resolver failure")
        if resolution == "invalid":
            return object()
        if resolution == "repeat_wait":
            return SupervisedWorkloadOutcome("waiting_children", suspension_evidence_sha256=state.suspension_evidence_sha256)
        return SupervisedWorkloadOutcome("succeeded")

    result = RecursiveOperationSupervisor(
        authority, broker, {"parent": execute}, waiting_resolver=resolver, clock_ns=_clock(2_000_000_000),
    ).run(run_id="resolve-fails")
    assert result.status == "failed"
    assert result.snapshot.workloads[0].suspension_evidence_sha256 == first.snapshot.workloads[0].suspension_evidence_sha256
    assert calls == [True]
    assert broker.snapshot()["active_count"] == 0


def test_cancel_wait_is_terminal_without_reexecuting_or_resolving(tmp_path):
    authority, broker = _authority(tmp_path, (_work("parent"),))
    calls = []

    def execute(context):
        calls.append(True)
        return _prepared_wait(authority, context)

    supervisor = RecursiveOperationSupervisor(authority, broker, {"parent": execute}, clock_ns=_clock())
    first = supervisor.run(run_id="prepare")
    cancelled = authority.change_status(
        "cancelled", expected_operation_revision=first.snapshot.revision,
        observed_at_ns=2_000_000_000, command_id="cancel-wait",
    ).snapshot
    assert cancelled.workloads[0].state == "cancelled"
    assert cancelled.workloads[0].suspension_evidence_sha256 == first.snapshot.workloads[0].suspension_evidence_sha256
    assert supervisor.run(run_id="cancelled-wait").status == "cancelled"
    assert calls == [True]
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("fields", [
    {}, {"suspension_evidence_sha256": "invalid"},
    {"suspension_evidence_sha256": "a" * 64, "failure_reason": "not-terminal"},
    {"suspension_evidence_sha256": "a" * 64, "acceptance_evidence": _passed("parent").acceptance_evidence},
])
def test_wait_outcome_requires_only_suspension_evidence(fields):
    with pytest.raises(ValueError):
        SupervisedWorkloadOutcome("waiting_children", **fields)


def test_supervisor_runs_independent_frontier_concurrently_then_dependency(
    tmp_path: Path,
):
    authority, broker = _authority(
        tmp_path,
        (_work("inspect-a"), _work("inspect-b"), _work("review", ("inspect-a", "inspect-b"))),
    )
    barrier = threading.Barrier(2)
    events: list[str] = []
    event_lock = threading.Lock()

    def independent(context):
        with event_lock:
            events.append(f"start:{context.workload.request.workload_id}")
        barrier.wait(timeout=5)
        return _passed(context.workload.request.workload_id)

    def review(context):
        with event_lock:
            events.append("start:review")
        return _passed("review")

    result = RecursiveOperationSupervisor(
        authority,
        broker,
        {"inspect-a": independent, "inspect-b": independent, "review": review},
        clock_ns=_clock(),
    ).run(run_id="run-complete", max_workers=2)

    assert result.status == "completed"
    assert result.snapshot.status == "completed"
    assert result.executed_workload_ids == ("inspect-a", "inspect-b", "review")
    assert events[-1] == "start:review"
    assert set(events[:2]) == {"start:inspect-a", "start:inspect-b"}
    assert broker.snapshot()["active_count"] == 0


def test_supervisor_propagates_failure_without_dispatching_dependency(tmp_path: Path):
    authority, broker = _authority(
        tmp_path,
        (_work("inspect"), _work("review", ("inspect",))),
    )
    review_called = False

    def fail(_context):
        return SupervisedWorkloadOutcome("failed", failure_reason="inspection_failed")

    def review(_context):
        nonlocal review_called
        review_called = True
        return _passed("review")

    result = RecursiveOperationSupervisor(
        authority,
        broker,
        {"inspect": fail, "review": review},
        clock_ns=_clock(),
    ).run(run_id="run-failed")

    assert result.status == "failed"
    assert result.failed_workload_ids == ("inspect", "review")
    assert not review_called
    assert broker.snapshot()["active_count"] == 0


def test_supervisor_never_replays_a_reconstructed_running_effect(tmp_path: Path):
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    snapshot = authority.snapshot()
    admitted = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=200,
        command_id="admit-inspect",
    ).snapshot
    authority.transition_workload(
        "inspect",
        "running",
        expected_operation_revision=admitted.revision,
        expected_workload_attempt=1,
        observed_at_ns=201,
        command_id="running-before-crash",
    )
    called = False

    def executor(_context):
        nonlocal called
        called = True
        return _passed("inspect")

    result = RecursiveOperationSupervisor(
        authority,
        broker,
        {"inspect": executor},
        clock_ns=_clock(),
    ).run(run_id="run-after-crash")

    assert result.status == "indeterminate"
    assert result.indeterminate_workload_ids == ("inspect",)
    assert not called
    assert broker.snapshot()["active_count"] == 1


def test_supervisor_resumes_complete_persisted_review_without_repeating_effect(
    tmp_path: Path,
):
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    snapshot = authority.snapshot()
    snapshot = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=200,
        command_id="admit-inspect",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect",
        "running",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=201,
        command_id="inspect-running",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect",
        "verifying",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=202,
        command_id="inspect-verifying",
    ).snapshot
    snapshot = authority.record_acceptance(
        "inspect",
        OperationAcceptanceResult(
            1,
            "check-inspect",
            "passed",
            hashlib.sha256(b"inspect").hexdigest(),
            203,
        ),
        expected_operation_revision=snapshot.revision,
        command_id="inspect-accepted",
    ).snapshot
    authority.transition_workload(
        "inspect",
        "reviewing",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=204,
        command_id="inspect-reviewing",
    )
    called = False

    def executor(_context):
        nonlocal called
        called = True
        return _passed("inspect")

    result = RecursiveOperationSupervisor(
        authority,
        broker,
        {"inspect": executor},
        clock_ns=_clock(),
    ).run(run_id="run-resume-review")

    assert result.status == "completed"
    assert not called
    assert broker.snapshot()["active_count"] == 0


def test_supervisor_releases_terminal_lease_left_by_post_commit_crash(tmp_path: Path):
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    snapshot = authority.snapshot()
    snapshot = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=200,
        command_id="admit-before-terminal-crash",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect",
        "running",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=201,
        command_id="running-before-terminal-crash",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect",
        "verifying",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=202,
        command_id="verifying-before-terminal-crash",
    ).snapshot
    snapshot = authority.record_acceptance(
        "inspect",
        OperationAcceptanceResult(
            1,
            "check-inspect",
            "passed",
            hashlib.sha256(b"terminal").hexdigest(),
            203,
        ),
        expected_operation_revision=snapshot.revision,
        command_id="accept-before-terminal-crash",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect",
        "reviewing",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=204,
        command_id="review-before-terminal-crash",
    ).snapshot
    authority.transition_workload(
        "inspect",
        "completed",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=205,
        command_id="complete-before-terminal-crash",
    )
    assert broker.snapshot()["active_count"] == 1
    called = False

    def executor(_context):
        nonlocal called
        called = True
        return _passed("inspect")

    result = RecursiveOperationSupervisor(
        authority,
        broker,
        {"inspect": executor},
        clock_ns=_clock(),
    ).run(run_id="run-after-terminal-crash")
    assert result.status == "completed"
    assert not called
    assert broker.snapshot()["active_count"] == 0


def test_supervisor_stops_at_explicit_pass_bound_and_can_continue(tmp_path: Path):
    authority, broker = _authority(
        tmp_path,
        (_work("first"), _work("second", ("first",))),
    )
    executors = {
        "first": lambda _context: _passed("first"),
        "second": lambda _context: _passed("second"),
    }
    first = RecursiveOperationSupervisor(
        authority,
        broker,
        executors,
        clock_ns=_clock(),
    ).run(run_id="run-bounded", max_passes=1)
    assert first.status == "pass_limit"
    assert broker.snapshot()["active_count"] == 0

    continued = RecursiveOperationSupervisor(
        authority,
        broker,
        executors,
        clock_ns=_clock(2_000_000_000),
    ).run(run_id="run-continued")
    assert continued.status == "completed"


def test_supervisor_requires_an_exact_executor_map_before_admission(tmp_path: Path):
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    supervisor = RecursiveOperationSupervisor(
        authority,
        broker,
        {},
        clock_ns=_clock(),
    )
    with pytest.raises(ValueError, match="exactly match"):
        supervisor.run(run_id="run-missing-executor")
    assert authority.snapshot().workloads[0].state == "pending"
    assert broker.snapshot()["active_count"] == 0


def test_supervisor_emits_tell_all_start_and_terminal_records(tmp_path: Path):
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    debug_log = OperationDebugLog(tmp_path / "logs")
    result = RecursiveOperationSupervisor(
        authority,
        broker,
        {"inspect": lambda _context: _passed("inspect")},
        debug_log=debug_log,
        clock_ns=_clock(),
    ).run(run_id="run-logged")
    records = debug_log.tail(limit=20)
    assert result.status == "completed"
    assert [item["event_type"] for item in records] == [
        "harness.supervisor.started",
        "harness.supervisor.terminal",
    ]
    assert records[-1]["details"]["operation_status"] == "completed"


def test_dependent_starts_while_unrelated_slow_work_remains_in_flight(tmp_path):
    authority, broker = _authority(tmp_path, (_work("fast"), _work("slow"), _work("dependent", ("fast",))))
    slow_started = threading.Event()
    dependent_started = threading.Event()

    def fast(_context):
        assert slow_started.wait(5)
        return _passed("fast")

    def slow(_context):
        slow_started.set()
        assert dependent_started.wait(5), "unrelated slow work held up the dependency"
        return _passed("slow")

    def dependent(_context):
        assert next(item for item in authority.snapshot().workloads if item.workload_id == "fast").state == "completed"
        dependent_started.set()
        return _passed("dependent")

    result = RecursiveOperationSupervisor(authority, broker,
        {"fast": fast, "slow": slow, "dependent": dependent}, clock_ns=_clock()
    ).run(run_id="pipeline", max_workers=2)
    assert result.status == "completed"
    assert broker.snapshot()["active_count"] == 0


def test_a_workload_that_waited_for_a_worker_says_how_long_on_its_first_call(tmp_path):
    import time
    from agent_rocko.model_call_watch import CLI_LIMITS, CallWatch
    authority, broker = _authority(tmp_path, (_work("first"), _work("second")))
    base = time.monotonic_ns()
    seen = {}

    def run(name):
        def call(_context):
            time.sleep(0.4)
            seen[name] = [CallWatch(CLI_LIMITS).summary().get("queue_seconds") for _ in range(2)]
            return _passed(name)
        return call

    result = RecursiveOperationSupervisor(authority, broker, {"first": run("first"), "second": run("second")},
        clock_ns=lambda: 1_000_000_000 + time.monotonic_ns() - base).run(run_id="queued", max_workers=1)
    assert result.status == "completed"
    assert seen["first"][0] < 0.2 and 0.35 <= seen["second"][0] < 5, seen
    assert seen["first"][1] is None and seen["second"][1] is None, "Only a workload's first call carries its wait."
    assert CallWatch(CLI_LIMITS).summary().get("queue_seconds") is None  # Outside a workload: nothing.


def test_backpressure_is_reported_without_crashing_or_stranding_small_work(tmp_path):
    from dataclasses import replace
    large = _work("large")
    large = replace(large, request=replace(large.request, requested=ResourceVector(5000, 0, 1, 0, 0, {})))
    authority, broker = _authority(tmp_path, (large, _work("small")))
    result = RecursiveOperationSupervisor(authority, broker,
        {"large": lambda _: pytest.fail("oversized work dispatched"), "small": lambda _: _passed("small")},
        clock_ns=_clock()
    ).run(run_id="backfill", max_workers=1)
    assert result.status == "blocked"
    assert result.executed_workload_ids == ("small",)
    assert result.backpressured_workload_ids == ("large",)
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("stop_kind,workload_kind", [
    ("signal", "model"), ("deadline", "model"), ("graph_cancel", "model"),
    ("pause", "model"), ("deadline", "review"), ("signal_contended", "model"),
])
def test_stop_returns_while_noncooperative_worker_remains_owned(tmp_path, stop_kind, workload_kind, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    item = _work("worker")
    item = replace(item, request=replace(item.request, workload_kind=workload_kind))
    authority, broker = _authority(tmp_path, (item,))
    started, release = threading.Event(), threading.Event()
    signal = threading.Event()
    calls = []

    def execute(context):
        calls.append(context.workload.request.workload_id)
        started.set()
        assert release.wait(8), "test must release its deliberately stuck worker"
        return _passed("worker")

    supervisor = RecursiveOperationSupervisor(authority, broker, {"worker": execute})
    contended = []
    if stop_kind == "signal_contended":
        from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
        change_status = authority.change_status

        def concurrent_control(*args, **kwargs):
            if not contended:
                contended.append(True)
                raise HarnessExecutionLeaseUnavailable("another control owns the mutation lease")
            return change_status(*args, **kwargs)

        monkeypatch.setattr(authority, "change_status", concurrent_control)
    try:
        with ThreadPoolExecutor(max_workers=1) as caller:
            pending = caller.submit(supervisor.run, run_id="owned-stop", cancellation=signal)
            assert started.wait(3)
            if stop_kind in {"signal", "signal_contended"}:
                signal.set()
            elif stop_kind == "deadline":
                signal.deadline_unix_ns = time.time_ns() - 1
            else:
                authority.change_status(
                    "paused" if stop_kind == "pause" else "cancelled",
                    expected_operation_revision=authority.snapshot().revision,
                    observed_at_ns=time.time_ns(), command_id="external-stop")
            try:
                result = pending.result(timeout=2)
                assert result.status == "draining"
                assert result.indeterminate_workload_ids == ("worker",)
                assert broker.snapshot()["active_count"] == 1
                assert broker.snapshot()["active_activity_count"] == 1
                if stop_kind == "deadline":
                    receipt = broker.lease_view(result.snapshot.workloads[0].lease_id).receipt
                    broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
                    assert broker.lease_view(receipt.lease_id).status == "cleanup_required"
                    assert broker.snapshot()["active_count"] == 1
                assert RecursiveOperationSupervisor(
                    authority, broker, {"worker": execute}, clock_ns=_clock(3_000_000_000),
                ).run(run_id="competing-run").status == "busy"
                assert calls == ["worker"]
            finally:
                release.set()
    finally:
        release.set()
    # An explicit bounded drain handle observes completion, without polling or
    # releasing authority before the ignored cancellation actually unwinds.
    assert supervisor.wait_for_drain(timeout=3)
    expected = "paused" if stop_kind == "pause" else "cancelled"
    assert authority.snapshot().status == expected
    assert broker.snapshot()["active_count"] == 0
    assert calls == ["worker"]
    if stop_kind == "signal_contended":
        assert contended == [True]


def test_owner_thread_start_failure_releases_execution_lock_without_dispatch(tmp_path, monkeypatch):
    authority, broker = _authority(tmp_path, (_work("worker"),))
    calls = []

    def execute(context):
        calls.append(context.workload.request.workload_id)
        return _passed("worker")

    supervisor = RecursiveOperationSupervisor(authority, broker, {"worker": execute}, clock_ns=_clock())
    start = threading.Thread.start

    def refuse_owner(thread):
        if thread.name == "ar-supervisor-owner":
            raise RuntimeError("injected owner thread launch failure")
        return start(thread)

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", refuse_owner)
        with pytest.raises(RuntimeError, match="owner thread launch failure"):
            supervisor.run(run_id="refused-owner")
    assert supervisor.wait_for_drain(timeout=0)
    assert calls == []
    assert broker.snapshot()["active_count"] == 0
    assert supervisor.run(run_id="new-owner").status == "completed"
    assert calls == ["worker"]
    assert broker.snapshot()["active_count"] == 0


def test_serialize_same_owner_capsules_avoids_session_lease_collisions_while_running_distinct_capsules_concurrently(
    tmp_path: Path,
):
    """Issue #22: sibling workloads sharing one worker capsule serialize cleanly while distinct capsules still run in parallel."""
    authority, broker = _authority(
        tmp_path,
        (
            _work("investigate1", owner="grok-worker-1"),
            _work("investigate2", owner="grok-worker-1"),
            _work("investigate3", owner="grok-worker-1"),
            _work("lead-other", owner="sub-orq-other"),
            _work("review", ("investigate1", "investigate2", "investigate3", "lead-other"), owner="reviewer-1"),
        ),
    )
    active_by_owner: dict[str, int] = {}
    max_by_owner: dict[str, int] = {}
    lock = threading.Lock()
    parallel_barrier = threading.Barrier(2)
    first_shared_seen = False

    def run_shared(context):
        nonlocal first_shared_seen
        owner = context.workload.request.owner_instance_id
        with lock:
            active_by_owner[owner] = active_by_owner.get(owner, 0) + 1
            max_by_owner[owner] = max(max_by_owner.get(owner, 0), active_by_owner[owner])
            wait_parallel = not first_shared_seen
            first_shared_seen = True
        try:
            if wait_parallel:
                parallel_barrier.wait(timeout=5)
            else:
                import time
                time.sleep(0.02)
            return _passed(context.workload.request.workload_id)
        finally:
            with lock:
                active_by_owner[owner] -= 1

    def run_other(context):
        parallel_barrier.wait(timeout=5)
        return _passed(context.workload.request.workload_id)

    def run_review(context):
        return _passed(context.workload.request.workload_id)

    result = RecursiveOperationSupervisor(
        authority,
        broker,
        {
            "investigate1": run_shared,
            "investigate2": run_shared,
            "investigate3": run_shared,
            "lead-other": run_other,
            "review": run_review,
        },
        clock_ns=_clock(),
        serialize_same_owner_capsules=True,
    ).run(run_id="issue-22-serialize-owners", max_workers=4, max_admissions_per_pass=4)

    assert result.status == "completed"
    assert max_by_owner["grok-worker-1"] == 1
    assert set(result.executed_workload_ids) == {
        "investigate1",
        "investigate2",
        "investigate3",
        "lead-other",
        "review",
    }
    assert broker.snapshot()["active_count"] == 0


def test_failure_cause_classifies_execution_lease_unavailable_as_active_executor_conflict(tmp_path: Path):
    """Issue #22: HarnessExecutionLeaseUnavailable must not be misclassified as session_policy_mismatch."""
    from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
    from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError

    authority, broker = _authority(tmp_path, (_work("investigate2"),))
    emitted: list[dict] = []

    def fail(_context):
        inner = HarnessExecutionLeaseUnavailable("harness stream already has an active executor")
        err = ModelHarnessRuntimeError("unable to ensure session policy")
        raise err from inner

    supervisor = RecursiveOperationSupervisor(authority, broker, {"investigate2": fail}, clock_ns=_clock())
    orig_emit = supervisor._emit

    def capture_emit(**kwargs):
        emitted.append(kwargs)
        return orig_emit(**kwargs)

    supervisor._emit = capture_emit
    result = supervisor.run(run_id="issue-22-cause-class")
    assert result.status == "failed"
    runtime_rows = [row for row in emitted if row.get("event_type") == "harness.supervisor.workload.runtime_error"]
    assert len(runtime_rows) == 1
    assert runtime_rows[0]["details"]["runtime_cause"] == "active_executor_conflict"
    assert runtime_rows[0]["details"]["cause_type"] == "HarnessExecutionLeaseUnavailable"
