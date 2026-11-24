import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
    admit_ready_frontier,
    project_ready_frontier,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker


ROOT = Path(__file__).resolve().parents[2]


def _load(name: str) -> dict:
    return json.loads((ROOT / "contracts/product" / name).read_text(encoding="utf-8"))


def _request(workload_id: str) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"request-{workload_id}",
        "operation-1",
        workload_id,
        "model",
        "instance-1",
        AdmissionClass("batch"),
        ResourceVector(1, 0, 0, 0, 0, {}),
        100,
        100,
        1,
        True,
    )


def _validator() -> Draft202012Validator:
    resource_schema = _load("global-resource-broker.schema.json")
    scheduler_schema = _load("global-work-scheduler.schema.json")
    Draft202012Validator.check_schema(resource_schema)
    Draft202012Validator.check_schema(scheduler_schema)
    registry = Registry().with_resource(
        "contracts/product/global-resource-broker.schema.json",
        Resource.from_contents(resource_schema, default_specification=DRAFT202012),
    )
    return Draft202012Validator(scheduler_schema, registry=registry)


def test_scheduler_runtime_values_match_published_contract(tmp_path: Path):
    graph = GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "graph-1",
        1,
        (
            GlobalScheduledWork(_request("a")),
            GlobalScheduledWork(_request("b"), ("a",)),
        ),
    )
    budget = ResourceBudget(
        ResourceVector(100, 0, 0, 0, 0, {}),
        ResourceVector(10, 0, 0, 0, 0, {}),
        ResourceVector(10, 0, 0, 0, 0, {}),
    )
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", budget)
    frontier = project_ready_frontier(graph, now_ns=100)
    admission = admit_ready_frontier(broker, graph, now_ns=100)
    validator = _validator()
    validator.validate(graph.as_dict())
    validator.validate(frontier.as_dict())
    validator.validate(admission.as_dict())


def test_scheduler_contract_rejects_unknown_fields():
    value = GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "graph-1",
        1,
        (GlobalScheduledWork(_request("a")),),
    ).as_dict()
    value["unknown"] = True
    with pytest.raises(ValidationError):
        _validator().validate(value)
