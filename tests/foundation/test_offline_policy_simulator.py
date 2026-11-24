from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.offline_policy_simulator import (
    OfflinePlannerPolicy,
    OfflinePlannerSimulator,
    OfflinePlanningCase,
    OfflinePlanningFixture,
    OfflinePlanningTask,
)


def _case(case_id: str = "case-1") -> OfflinePlanningCase:
    return OfflinePlanningCase(
        1,
        case_id,
        1,
        1024,
        1000,
        (
            OfflinePlanningTask("optional-index", 300, 128, False, ()),
            OfflinePlanningTask("prepare", 100, 128, False, ()),
            OfflinePlanningTask("deliver", 200, 128, True, ("prepare",)),
        ),
    )


def test_required_critical_path_is_deterministic_and_avoids_optional_work():
    case = _case()
    fifo = OfflinePlannerPolicy.from_content("planner-fifo", b'{"strategy":"fifo"}')
    critical = OfflinePlannerPolicy.from_content(
        "planner-critical", b'{"strategy":"required_critical_path"}'
    )

    fifo_result = OfflinePlannerSimulator.simulate(case, fifo)
    critical_result = OfflinePlannerSimulator.simulate(case, critical)

    assert fifo_result.accepted is True
    assert critical_result.accepted is True
    assert fifo_result.elapsed_us == 600
    assert critical_result.elapsed_us == 300
    assert critical_result.work_us == 300
    assert critical_result.completed_task_ids == ("deliver", "prepare")
    assert OfflinePlannerSimulator.simulate(case, critical) == critical_result


def test_budget_failures_are_explicit_and_do_not_use_wall_time():
    time_limited = OfflinePlanningCase(
        **{**_case().__dict__, "case_id": "time-limited", "time_budget_us": 250}
    )
    result = OfflinePlannerSimulator.simulate(
        time_limited, OfflinePlannerPolicy("planner-critical", "required_critical_path")
    )
    assert result.accepted is False
    assert result.reason == "time_budget_exhausted"
    assert result.elapsed_us == 250

    memory_limited = OfflinePlanningCase(
        **{**_case().__dict__, "case_id": "memory-limited", "memory_budget_bytes": 64}
    )
    result = OfflinePlannerSimulator.simulate(
        memory_limited, OfflinePlannerPolicy("planner-critical", "required_critical_path")
    )
    assert result.accepted is False
    assert result.reason == "resource_deadlock"


def test_fixture_and_policy_inputs_are_strict_and_schema_valid():
    fixture = OfflinePlanningFixture(1, "fixture-1", "held_out", (_case(),))
    content = json.dumps(fixture.as_dict(), sort_keys=True, separators=(",", ":")).encode()
    assert OfflinePlanningFixture.from_content(content) == fixture
    assert len(fixture.sha256()) == 64

    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/offline-planner-fixture.schema.json"
        ).read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(fixture.as_dict())

    with pytest.raises(ValueError, match="only strategy"):
        OfflinePlannerPolicy.from_content(
            "planner", b'{"strategy":"fifo","code":"import os"}'
        )
    with pytest.raises(ValueError, match="cycle"):
        OfflinePlanningCase(
            1,
            "cycle",
            1,
            1024,
            1000,
            (
                OfflinePlanningTask("a", 1, 1, True, ("b",)),
                OfflinePlanningTask("b", 1, 1, False, ("a",)),
            ),
        )


def test_simulation_projects_content_free_policy_case_evidence():
    result = OfflinePlannerSimulator.evaluate_case(
        gate_id="gate-1",
        evaluator_id="independent-evaluator",
        case=_case(),
        policy=OfflinePlannerPolicy("planner-critical", "required_critical_path"),
        observed_at_ns=1,
    )
    assert result.accepted is True
    assert result.quality_micros == 1_000_000
    assert result.elapsed_us == 300
    assert result.provider_cost_microunits == 0
    assert len(result.evidence_sha256) == 2
