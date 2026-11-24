from pathlib import Path

import pytest

from agent_rocko.resource_concurrency_tuning import (
    AdaptiveResourceConcurrencyController,
    RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION,
    ResourceConcurrencyRecommendation,
)
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalFrontierAdmission,
    GlobalReadyFrontier,
    GlobalScheduledWork,
    GlobalWorkGraph,
    admit_ready_frontier,
    project_ready_frontier,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker


def _vector(cpu: int = 1) -> ResourceVector:
    return ResourceVector(cpu, 0, 0, 0, 0, {})


def _budget(cpu: int = 100) -> ResourceBudget:
    return ResourceBudget(
        _vector(cpu),
        _vector(10),
        _vector(10),
    )


def _work(
    workload_id: str,
    *,
    operation_id: str = "operation-1",
    dependencies: tuple[str, ...] = (),
    admission_class: str = "batch",
    priority: int = 100,
    submitted_at_ns: int = 100,
    cpu: int = 1,
    estimated_duration_ns: int = 1,
    acceptance_check_ids: tuple[str, ...] = (),
) -> GlobalScheduledWork:
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"request-{workload_id}",
        operation_id,
        workload_id,
        "model",
        "instance-1",
        AdmissionClass(admission_class),
        _vector(cpu),
        submitted_at_ns,
        100,
        priority,
        True,
    )
    return GlobalScheduledWork(
        request,
        dependencies,
        estimated_duration_ns,
        acceptance_check_ids,
    )


def _graph(*items: GlobalScheduledWork) -> GlobalWorkGraph:
    return GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "graph-1",
        1,
        tuple(items),
    )


def test_graph_roundtrip_rejects_unknown_dependencies_and_cycles():
    graph = _graph(_work("a"), _work("b", dependencies=("a",)))
    assert GlobalWorkGraph.from_json(graph.to_json()) == graph
    with pytest.raises(ValueError, match="unknown dependencies"):
        _graph(_work("a", dependencies=("missing",)))
    with pytest.raises(ValueError, match="dependency cycle"):
        _graph(
            _work("a", dependencies=("b",)),
            _work("b", dependencies=("a",)),
        )


def test_frontier_projects_ready_waiting_future_and_failed_dependencies():
    graph = _graph(
        _work("a"),
        _work("b", dependencies=("a",)),
        _work("c", dependencies=("a",)),
        _work("future", submitted_at_ns=200),
    )
    initial = project_ready_frontier(graph, now_ns=100)
    assert [item.request.workload_id for item in initial.ready] == ["a"]
    assert initial.waiting_workload_ids == ("b", "c", "future")
    assert initial.failed_dependency_workload_ids == ()

    after_a = project_ready_frontier(
        graph,
        completed_workload_ids=("a",),
        now_ns=100,
    )
    assert [item.request.workload_id for item in after_a.ready] == ["b", "c"]
    assert after_a.waiting_workload_ids == ("future",)

    failed = project_ready_frontier(
        graph,
        failed_workload_ids=("a",),
        now_ns=200,
    )
    assert [item.request.workload_id for item in failed.ready] == ["future"]
    assert failed.failed_dependency_workload_ids == ("b", "c")


def test_frontier_rejects_unknown_or_overlapping_external_state():
    graph = _graph(_work("a"))
    with pytest.raises(ValueError, match="must not overlap"):
        project_ready_frontier(
            graph,
            completed_workload_ids=("a",),
            active_workload_ids=("a",),
            now_ns=100,
        )
    with pytest.raises(ValueError, match="unknown graph"):
        project_ready_frontier(graph, completed_workload_ids=("x",), now_ns=100)


def test_ready_order_protects_classes_and_round_robins_operations():
    graph = _graph(
        _work("a1", operation_id="operation-a", priority=100),
        _work("a2", operation_id="operation-a", priority=90),
        _work("b1", operation_id="operation-b", priority=80),
        _work(
            "interactive",
            operation_id="operation-c",
            admission_class="interactive",
            priority=1,
        ),
        _work(
            "recovery",
            operation_id="operation-d",
            admission_class="recovery",
            priority=0,
        ),
    )
    frontier = project_ready_frontier(graph, now_ns=100)
    assert [item.request.workload_id for item in frontier.ready] == [
        "recovery",
        "interactive",
        "a1",
        "b1",
        "a2",
    ]


def test_ready_order_prefers_the_longer_critical_path_at_equal_user_priority():
    graph = _graph(
        _work(
            "long-root",
            operation_id="operation-long",
            acceptance_check_ids=("check-long-root",),
        ),
        _work(
            "long-tail",
            operation_id="operation-long",
            dependencies=("long-root",),
            estimated_duration_ns=1_000,
            acceptance_check_ids=("check-long-tail",),
        ),
        _work(
            "short-root",
            operation_id="operation-short",
            estimated_duration_ns=100,
            acceptance_check_ids=("check-short-root",),
        ),
        _work(
            "short-tail",
            operation_id="operation-short",
            dependencies=("short-root",),
            acceptance_check_ids=("check-short-tail",),
        ),
    )

    frontier = project_ready_frontier(graph, now_ns=100)
    assert [item.request.workload_id for item in frontier.ready] == [
        "long-root",
        "short-root",
    ]
    assert GlobalWorkGraph.from_json(graph.to_json()) == graph


def test_admission_pass_returns_concurrent_frontier_and_explicit_backpressure(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    graph = _graph(
        _work("a", operation_id="operation-a", cpu=50),
        _work("b", operation_id="operation-b", cpu=50),
        _work("c", operation_id="operation-c", cpu=50),
        _work("after-a", dependencies=("a",), cpu=1),
    )
    result = admit_ready_frontier(broker, graph, now_ns=100)
    assert [receipt.request.workload_id for receipt in result.admitted] == ["a"]
    assert [(name, reason.split(":")[0]) for name, reason in result.backpressured] == [
        ("b", "insufficient_resources"),
        ("c", "insufficient_resources"),
    ]
    assert result.waiting_workload_ids == ("after-a",)
    assert result.unevaluated_ready_workload_ids == ()


def test_admission_pass_is_bounded_and_leaves_excess_ready_work_unevaluated(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    graph = _graph(
        _work("a", operation_id="operation-a"),
        _work("b", operation_id="operation-b"),
        _work("c", operation_id="operation-c"),
    )
    result = admit_ready_frontier(broker, graph, now_ns=100, max_admissions=2)
    assert [receipt.request.workload_id for receipt in result.admitted] == ["a", "b"]
    assert result.unevaluated_ready_workload_ids == ("c",)
    assert broker.snapshot()["active_count"] == 2


def test_admission_pass_applies_qualified_adaptive_concurrency_limit(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    graph = _graph(
        _work("a", operation_id="operation-a"),
        _work("b", operation_id="operation-b"),
        _work("c", operation_id="operation-c"),
    )
    recommendation = ResourceConcurrencyRecommendation(
        RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION,
        "mixed-harness",
        2,
        1_000_000,
        100,
        (1, 2),
        {},
        ("a" * 64,),
    )
    result = admit_ready_frontier(
        broker,
        graph,
        now_ns=100,
        admission_controller=AdaptiveResourceConcurrencyController(
            recommendation
        ),
    )

    assert [receipt.request.workload_id for receipt in result.admitted] == [
        "a",
        "b",
    ]
    assert result.unevaluated_ready_workload_ids == ("c",)


def test_frontier_and_admission_roundtrip_strictly():
    graph = _graph(_work("a"), _work("b", dependencies=("a",)))
    frontier = project_ready_frontier(graph, now_ns=100)
    assert GlobalReadyFrontier.from_json(frontier.to_json()) == frontier
    malformed = frontier.as_dict()
    malformed["waiting_workload_ids"] = "b"
    with pytest.raises(TypeError, match="must be an array"):
        GlobalReadyFrontier.from_dict(malformed)


def test_frontier_admission_roundtrip(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    graph = _graph(_work("a"), _work("b", dependencies=("a",)))
    result = admit_ready_frontier(broker, graph, now_ns=100)
    assert GlobalFrontierAdmission.from_json(result.to_json()) == result


def test_rejected_request_does_not_spend_a_successful_admission_slot(tmp_path):
    broker = GlobalResourceBroker(tmp_path / "backfill.sqlite3", _budget())
    admission = admit_ready_frontier(
        broker, _graph(_work("a-large", cpu=500), _work("b-small", cpu=5), _work("c-later", cpu=5)),
        now_ns=100, max_admissions=1,
    )
    assert [receipt.request.workload_id for receipt in admission.admitted] == ["b-small"]
    assert [workload for workload, _ in admission.backpressured] == ["a-large"]
    assert admission.unevaluated_ready_workload_ids == ("c-later",)
    assert broker.snapshot()["active_count"] == 1
