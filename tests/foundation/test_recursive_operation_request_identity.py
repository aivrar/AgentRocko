"""Reused workload names must remain safe across durable operations."""

from .test_model_harness_runtime import _runtime, _session

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor


def _governed_runtime(tmp_path):
    runtime, _, _ = _runtime(tmp_path, ["first evidence", "second evidence"])
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "broker.sqlite3",
        ResourceBudget(ResourceVector(2000, 2_000_000_000, 16, 0, 0, {}), zero, zero),
    )
    runtime.resource_governor = HarnessResourceGovernor(
        broker,
        owner_instance_id="test",
        phase_resources={
            phase: ResourceVector(100, 10_000_000, 1, 0, 0, {})
            for phase in ("chat", "worker", "reviewer")
        },
        lease_duration_ns=60_000_000_000,
        clock_ns=lambda: 1004,
    )
    return runtime, broker


def _arguments(operation, workload="audit", attempt=1):
    return dict(
        operation_id=operation,
        workload_id=workload,
        attempt=attempt,
        role="worker",
        routing_phase="operation.repository-analysis.worker",
        prompt="Inspect evidence.",
        max_output_tokens=64,
    )


def _request(runtime, operation, workload="audit", attempt=1):
    return runtime.recursive_resource_request(
        **_arguments(operation, workload, attempt),
        owner_capsule_id="worker-one",
        submitted_at_ns=1000,
    )


def test_reused_workload_executes_and_replays_in_each_operation(tmp_path):
    runtime, broker = _governed_runtime(tmp_path)
    identities = []
    for operation, expected in [("one", "first evidence"), ("two", "second evidence")]:
        request = _request(runtime, operation)
        assert request.request_id == _request(runtime, operation).request_id
        identities.append(request.request_id)
        receipt = broker.admit(request, now_ns=1001).receipt
        assert receipt is not None
        arguments = {**_arguments(operation), "receipt": receipt}
        result = runtime.execute_borrowed_role(_session(), **arguments)
        assert result.result.content == expected
        replay = runtime.execute_borrowed_role(_session(), **arguments)
        assert replay.replayed and replay.result.content == expected
        broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id="worker-one",
            operation_id=operation,
            now_ns=1005,
            reason="test complete",
        )
    assert len(set(identities)) == 2
    assert len(runtime.worker.requests) == 2
    assert not broker.active_leases()


def test_segment_boundaries_long_ids_and_attempts_remain_distinct(tmp_path):
    runtime, _ = _governed_runtime(tmp_path)
    requests = [
        _request(runtime, "a/b", "c"),
        _request(runtime, "a", "b/c"),
        _request(runtime, "x" * 192, "y" * 192),
        _request(runtime, "a/b", "c", 2),
    ]
    assert len({request.request_id for request in requests}) == 4
    assert all(len(request.request_id) < 160 for request in requests)
