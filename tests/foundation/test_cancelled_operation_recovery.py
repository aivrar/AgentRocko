"""Cancelled-child recovery against the real graph and resource broker."""
from dataclasses import fields
from types import SimpleNamespace
import threading

import pytest

from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from tests.foundation.test_recursive_operation_supervisor import _authority, _work, _clock, _passed


def _cancel(authority, now):
    snapshot = authority.snapshot()
    return authority.change_status(
        "cancelled",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=now(),
        command_id="cancel-operation",
    ).snapshot


def _setup(tmp_path, names=("a",)):
    authority, broker = _authority(tmp_path, tuple(_work(name) for name in names))
    now = _clock()
    snapshot = authority.snapshot()
    snapshot = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=now(),
        command_id="admit-recovery-fixture",
        max_admissions=len(names),
    ).snapshot
    assert all(state.state == "admitted" for state in snapshot.workloads)
    snapshot = _cancel(authority, now)
    calls = []

    def execute(context):
        calls.append(context.workload.request.workload_id)
        raise AssertionError("Recovery must not execute work")

    supervisor = RecursiveOperationSupervisor(
        authority, broker, {name: execute for name in names}, clock_ns=now
    )
    return authority, broker, supervisor, snapshot, calls, now


def _release(broker, state, now, *, forced=False):
    receipt = broker.lease_view(state.lease_id).receipt
    return broker.release(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        now_ns=now(),
        reason="recovery_test_cleanup_confirmed",
        forced=forced,
    )


@pytest.mark.parametrize("terminal", ["released", "expired", "revoked"])
def test_terminal_exact_lease_reconciles_once(tmp_path, terminal):
    authority, broker, supervisor, snapshot, calls, now = _setup(tmp_path)
    state = snapshot.workloads[0]
    if terminal == "expired":
        receipt = broker.lease_view(state.lease_id).receipt
        broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
        supervisor.clock_ns = _clock(receipt.expires_at_ns + 2)
    else:
        _release(broker, state, now, forced=terminal == "revoked")
    assert broker.lease_view(state.lease_id).status == terminal
    result = supervisor.run(run_id="recover-first")
    assert result.status == "cancelled"
    assert result.snapshot.status == "cancelled"
    assert result.snapshot.workloads[0].state == "cancelled"
    assert result.snapshot.revision == snapshot.revision + 1
    assert result.executed_workload_ids == ()
    assert result.indeterminate_workload_ids == ()
    repeated = supervisor.run(run_id="recover-repeat")
    assert repeated.status == "cancelled"
    assert repeated.snapshot.revision == result.snapshot.revision
    assert repeated.executed_workload_ids == ()
    assert calls == []


def test_recovery_log_records_one_reconciliation_and_terminal_per_run(tmp_path):
    authority, broker, supervisor, snapshot, calls, now = _setup(tmp_path)
    state = snapshot.workloads[0]
    _release(broker, state, now)
    debug_log = OperationDebugLog(tmp_path / "logs")
    supervisor.debug_log = debug_log

    first = supervisor.run(run_id="logged-recovery-first")
    second = supervisor.run(run_id="logged-recovery-repeat")
    assert first.status == second.status == "cancelled"
    assert first.snapshot.revision == snapshot.revision + 1
    assert second.snapshot == first.snapshot
    assert first.executed_workload_ids == second.executed_workload_ids == ()
    assert calls == []

    records = debug_log.tail(limit=20)
    reconciled = [entry for entry in records
                  if entry["event_type"] == "harness.supervisor.cancellation.reconciled"]
    assert len(reconciled) == 1
    entry = reconciled[0]
    assert entry["outcome"] == "cancelled"
    assert entry["correlation"]["operation_id"] == snapshot.operation_id
    assert entry["correlation"]["run_id"] == "logged-recovery-first"
    for key, expected in {
        "workload_id": state.workload_id,
        "lease_id": state.lease_id,
        "fencing_token": "[REDACTED]",
        "lease_status": "released",
        "operation_revision": first.snapshot.revision,
    }.items():
        assert entry["details"][key] == expected
    terminal = [entry for entry in records
                if entry["event_type"] == "harness.supervisor.terminal"]
    assert len(terminal) == 2
    for run_id in ("logged-recovery-first", "logged-recovery-repeat"):
        per_run = [entry for entry in terminal if entry["correlation"]["run_id"] == run_id]
        assert len(per_run) == 1
        assert per_run[0]["correlation"]["operation_id"] == snapshot.operation_id
        assert per_run[0]["outcome"] == "cancelled"
        assert per_run[0]["details"]["operation_status"] == "cancelled"


def test_active_lease_is_not_stop_evidence(tmp_path):
    authority, broker, supervisor, snapshot, calls, _ = _setup(tmp_path)
    result = supervisor.run(run_id="active-lease")
    assert result.status == "indeterminate"
    assert result.snapshot.status == "cancelled"
    assert result.snapshot.revision == snapshot.revision
    assert result.indeterminate_workload_ids == ("a",)
    assert result.cleanup_error_workload_ids == ()
    assert broker.lease_view(snapshot.workloads[0].lease_id).status == "active"
    assert calls == []


def test_multiple_children_settle_only_with_terminal_leases(tmp_path):
    authority, broker, supervisor, snapshot, calls, now = _setup(tmp_path, ("a", "b"))
    states = {state.workload_id: state for state in snapshot.workloads}
    _release(broker, states["a"], now)
    first = supervisor.run(run_id="partial-recovery")
    assert first.status == "indeterminate"
    assert first.indeterminate_workload_ids == ("b",)
    assert {state.workload_id: state.state for state in first.snapshot.workloads} == {
        "a": "cancelled", "b": "cancel_requested"
    }
    _release(broker, states["b"], now)
    second = supervisor.run(run_id="remaining-recovery")
    assert second.status == "cancelled"
    assert second.snapshot.revision == first.snapshot.revision + 1
    assert second.indeterminate_workload_ids == ()
    assert calls == []


@pytest.mark.parametrize("field,value", [
    ("lease_id", None),
    ("fencing_token", None),
    ("lease_id", "missing-lease"),
    ("fencing_token", 999999),
    ("owner_capsule_id", "different-owner"),
    ("workload_id", "different-workload"),
    ("operation_id", "different-operation"),
])
def test_missing_or_mismatched_identity_is_attributed(tmp_path, monkeypatch, field, value):
    authority, broker, supervisor, snapshot, calls, now = _setup(tmp_path)
    state = snapshot.workloads[0]
    _release(broker, state, now)
    stored_view = broker.lease_view(state.lease_id)

    def project(record, **changes):
        values = {item.name: getattr(record, item.name) for item in fields(record)}
        values.update(changes)
        return SimpleNamespace(**values)

    # Inject malformed read projections directly at the reconciliation boundary.
    # Keep them out of typed result construction and all durable writes.
    if field == "operation_id":
        damaged = project(snapshot, operation_id=value)
    else:
        damaged = project(snapshot, workloads=(project(state, **{field: value}),))

    def unexpected_transition(*args, **kwargs):
        pytest.fail("Invalid lease identity reached a durable transition")

    monkeypatch.setattr(supervisor, "_transition", unexpected_transition)
    errors = set()
    result = supervisor._reconcile_cancel_requested(
        damaged,
        live_ids=set(),
        cleanup_errors=errors,
        run_id="identity-failure",
        pass_number=1,
    )
    assert result is damaged
    assert errors == {damaged.workloads[0].workload_id}
    assert authority.snapshot() == snapshot
    assert broker.lease_view(state.lease_id) == stored_view
    assert calls == []


@pytest.mark.parametrize("field,value", [
    ("lease_id", "different-lease"),
    ("fencing_token", 999999),
    ("operation_id", "different-operation"),
    ("workload_id", "different-workload"),
    ("owner_instance_id", "different-owner"),
])
def test_mismatched_receipt_read_reports_cleanup_failed(tmp_path, monkeypatch, field, value):
    authority, broker, supervisor, snapshot, calls, now = _setup(tmp_path)
    state = snapshot.workloads[0]
    _release(broker, state, now)
    lease_view = broker.lease_view
    stored_view = lease_view(state.lease_id)

    def project(record, **changes):
        values = {item.name: getattr(record, item.name) for item in fields(record)}
        values.update(changes)
        return SimpleNamespace(**values)

    receipt = stored_view.receipt
    if field in ("lease_id", "fencing_token"):
        damaged_receipt = project(receipt, **{field: value})
    else:
        damaged_receipt = project(
            receipt, request=project(receipt.request, **{field: value})
        )
    damaged_view = project(stored_view, receipt=damaged_receipt)

    def read_view(lease_id):
        return damaged_view if lease_id == state.lease_id else lease_view(lease_id)

    monkeypatch.setattr(broker, "lease_view", read_view)
    result = supervisor.run(run_id="receipt-identity-failure")
    assert result.status == "cleanup_failed"
    assert result.cleanup_error_workload_ids == (state.workload_id,)
    assert result.snapshot == snapshot
    assert result.executed_workload_ids == ()
    assert authority.snapshot() == snapshot
    assert lease_view(state.lease_id) == stored_view
    assert calls == []


def test_bound_activity_requires_confirmed_stop_before_reconciliation(tmp_path):
    authority, broker, supervisor, snapshot, calls, now = _setup(tmp_path)
    state = snapshot.workloads[0]
    receipt = broker.lease_view(state.lease_id).receipt
    binding = broker.bind_activity(
        receipt,
        activity_kind="provider_request",
        activity_id="recovery-test-provider",
        now_ns=now(),
    )
    broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
    assert broker.lease_view(state.lease_id).status == "cleanup_required"
    later = _clock(receipt.expires_at_ns + 2)
    supervisor.clock_ns = later

    first = supervisor.run(run_id="activity-cleanup-pending")
    assert first.status == "indeterminate"
    assert first.snapshot == snapshot
    assert first.snapshot.workloads[0].state == "cancel_requested"
    assert first.indeterminate_workload_ids == (state.workload_id,)
    assert first.cleanup_error_workload_ids == ()
    assert first.executed_workload_ids == ()
    assert broker.lease_view(state.lease_id).status == "cleanup_required"
    assert calls == []

    stopped, view = broker.confirm_activity_stopped(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        activity_kind=binding.activity_kind,
        activity_id=binding.activity_id,
        now_ns=later(),
        reason="recovery_test_activity_stopped",
    )
    assert stopped.status == "stopped"
    assert stopped.lease_id == receipt.lease_id
    assert stopped.fencing_token == receipt.fencing_token
    assert stopped.activity_id == binding.activity_id
    assert view.status == "expired"

    second = supervisor.run(run_id="activity-cleanup-confirmed")
    assert second.status == "cancelled"
    assert second.snapshot.status == "cancelled"
    assert second.snapshot.workloads[0].state == "cancelled"
    assert second.snapshot.revision == snapshot.revision + 1
    assert second.indeterminate_workload_ids == ()
    assert second.cleanup_error_workload_ids == ()
    assert second.executed_workload_ids == ()
    assert broker.lease_view(state.lease_id).status == "expired"
    assert calls == []


def test_invocation_owned_workload_is_skipped(tmp_path):
    authority, broker, supervisor, snapshot, calls, now = _setup(tmp_path)
    _release(broker, snapshot.workloads[0], now)
    errors = set()
    unchanged = supervisor._reconcile_cancel_requested(
        snapshot,
        live_ids={"a"},
        cleanup_errors=errors,
        run_id="owned-workload",
        pass_number=1,
    )
    assert unchanged.revision == snapshot.revision
    assert authority.snapshot().workloads[0].state == "cancel_requested"
    assert errors == set()
    assert calls == []


def test_in_flight_cancellation_joins_and_settles(tmp_path, monkeypatch):
    authority, broker = _authority(tmp_path, (_work("a"), _work("b")))
    now = _clock()
    started = {name: threading.Event() for name in ("a", "b")}
    release = {name: threading.Event() for name in ("a", "b")}
    exited = {name: threading.Event() for name in ("a", "b")}
    saw_live_cancelled_child = threading.Event()
    done = threading.Event()
    outcomes = []
    errors = []

    def execute(context):
        name = context.workload.request.workload_id
        started[name].set()
        try:
            assert release[name].wait(10), "Test did not release worker"
            return _passed(name)
        finally:
            exited[name].set()

    supervisor = RecursiveOperationSupervisor(
        authority, broker, {"a": execute, "b": execute}, clock_ns=now
    )
    debug_log = OperationDebugLog(tmp_path / "logs")
    supervisor.debug_log = debug_log
    reconcile = supervisor._reconcile_cancel_requested

    def observe(snapshot, **kwargs):
        updated = reconcile(snapshot, **kwargs)
        if snapshot.status == "cancelled" and "b" in kwargs["live_ids"]:
            assert next(s for s in updated.workloads if s.workload_id == "b").state == "cancel_requested"
            saw_live_cancelled_child.set()
        return updated

    monkeypatch.setattr(supervisor, "_reconcile_cancel_requested", observe)

    def run():
        try:
            outcomes.append(supervisor.run(run_id="in-flight-cancel", max_workers=2))
        except BaseException as exc:
            errors.append(exc)
        finally:
            done.set()

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert started["a"].wait(5)
        assert started["b"].wait(5)
        _cancel(authority, now)
        release["a"].set()
        assert saw_live_cancelled_child.wait(5)
        # run() polls every 0.1 s and, once it sees the recorded stop while the owner is unfinished, hands its caller
        # "draining" at once (recursive_operation_supervisor.py:880-895), so `done` proves nothing about the join.
        # The owner's own end does: it keeps H1/H2 until the live child has really unwound.
        assert not supervisor.wait_for_drain(timeout=0)
        assert not exited["b"].is_set()
        release["b"].set()
        assert supervisor.wait_for_drain(timeout=5)
        assert done.wait(5)
    finally:
        release["a"].set()
        release["b"].set()
        thread.join(15)
    assert not thread.is_alive()
    assert errors == []
    assert exited["a"].is_set() and exited["b"].is_set()
    # The caller's answer is the settled one or "draining", depending on whether the owner finished within one poll.
    assert outcomes[0].status in {"cancelled", "draining"}
    # What the owner itself ended with is its own end row (the returned result is "draining" when the poll won).
    terminal = [row for row in debug_log.tail(limit=100)
                if row["event_type"] == "harness.supervisor.terminal"
                and row["correlation"]["run_id"] == "in-flight-cancel"]
    assert len(terminal) == 1
    assert terminal[0]["outcome"] == "cancelled"
    assert terminal[0]["details"]["operation_status"] == "cancelled"
    assert list(terminal[0]["details"]["executed_workload_ids"]) == ["a", "b"]
    assert list(terminal[0]["details"]["indeterminate_workload_ids"]) == []
    assert list(terminal[0]["details"]["cleanup_error_workload_ids"]) == []
    final = authority.snapshot()
    assert final.status == "cancelled"
    for state in final.workloads:
        assert state.state == "cancelled"
        assert broker.lease_view(state.lease_id).status == "released"
