import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.resource_concurrency_tuning import (
    AdaptiveResourceConcurrencyController,
    RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION,
    ResourceConcurrencyRecommendation,
    ResourceConcurrencyTrial,
    build_resource_concurrency_trial,
    select_resource_concurrency,
)


def _trial(
    concurrency: int,
    phase: str,
    *,
    verified: int = 10,
    failures: int = 0,
    elapsed_ms: float = 1_000,
    p95_ms: float = 50,
) -> ResourceConcurrencyTrial:
    attempted = verified + failures
    return ResourceConcurrencyTrial(
        schema_version=RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION,
        trial_id=f"mixed-{phase}-{concurrency}",
        workload_class="mixed-harness",
        phase=phase,
        concurrency=concurrency,
        attempted_count=attempted,
        verified_count=verified,
        failure_count=failures,
        elapsed_ms=elapsed_ms,
        latency_p50_ms=min(25, p95_ms),
        latency_p95_ms=p95_ms,
        latency_p99_ms=p95_ms,
        verified_per_second=verified / (elapsed_ms / 1_000),
        resource_observation=None,
    )


def test_selector_uses_worst_cold_warm_throughput_without_weakening_quality():
    trials = (
        _trial(1, "cold", verified=10),
        _trial(1, "warm", verified=12),
        _trial(2, "cold", verified=18),
        _trial(2, "warm", verified=20),
        _trial(4, "cold", verified=30, p95_ms=150),
        _trial(4, "warm", verified=35),
        _trial(8, "cold", verified=39, failures=1),
        _trial(8, "warm", verified=40),
    )

    recommendation = select_resource_concurrency(
        trials,
        maximum_p95_latency_ms=100,
    )

    assert recommendation.selected_concurrency == 2
    assert recommendation.eligible_concurrency == (1, 2)
    assert recommendation.rejected == {
        4: "p95_latency_above_gate",
        8: "verified_rate_below_gate",
    }
    restored = ResourceConcurrencyRecommendation.from_json(
        recommendation.to_json()
    )
    assert restored == recommendation
    assert len(recommendation.trial_sha256) == len(trials)

    root = Path(__file__).resolve().parents[2] / "contracts"
    schema = json.loads(
        (root / "product" / "resource-concurrency-tuning.schema.json").read_text()
    )
    observation_schema = json.loads(
        (root / "foundation" / "resource-observation.schema.json").read_text()
    )
    registry = Registry().with_resource(
        "contracts/foundation/resource-observation.schema.json",
        Resource.from_contents(
            observation_schema,
            default_specification=DRAFT202012,
        ),
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, registry=registry)
    validator.validate(trials[0].as_dict())
    validator.validate(recommendation.as_dict())


def test_selector_rejects_missing_phase_and_never_extrapolates():
    trials = (
        _trial(1, "cold"),
        _trial(1, "warm"),
        _trial(2, "warm", verified=100),
    )

    recommendation = select_resource_concurrency(
        trials,
        maximum_p95_latency_ms=100,
    )

    assert recommendation.selected_concurrency == 1
    assert recommendation.rejected == {2: "missing_cold_or_warm_trial"}


def test_trial_roundtrip_and_metric_consistency_are_strict():
    trial = _trial(2, "cold")
    assert ResourceConcurrencyTrial.from_json(trial.to_json()) == trial

    payload = trial.as_dict()
    payload["verified_per_second"] = 999
    with pytest.raises(ValueError, match="inconsistent"):
        ResourceConcurrencyTrial.from_dict(payload)


def test_trial_builder_computes_exact_nearest_rank_percentiles():
    trial = build_resource_concurrency_trial(
        trial_id="measured-cold-2",
        workload_class="mixed-harness",
        phase="cold",
        concurrency=2,
        latencies_ms=(1, 2, 3, 4, 5),
        verified_count=5,
        elapsed_ms=10,
    )

    assert trial.latency_p50_ms == 3
    assert trial.latency_p95_ms == 5
    assert trial.latency_p99_ms == 5
    assert trial.verified_per_second == 500


def test_selector_fails_closed_when_no_evidence_meets_quality_gate():
    with pytest.raises(ValueError, match="no concurrency"):
        select_resource_concurrency(
            (
                _trial(1, "cold", verified=9, failures=1),
                _trial(1, "warm"),
            ),
            maximum_p95_latency_ms=100,
        )


def test_adaptive_controller_only_lowers_a_qualified_concurrency():
    recommendation = ResourceConcurrencyRecommendation(
        schema_version=RESOURCE_CONCURRENCY_TUNING_SCHEMA_VERSION,
        workload_class="mixed-harness",
        selected_concurrency=8,
        minimum_verified_rate_ppm=1_000_000,
        maximum_p95_latency_ms=100,
        eligible_concurrency=(1, 2, 4, 8),
        rejected={},
        trial_sha256=("a" * 64,),
    )
    controller = AdaptiveResourceConcurrencyController(recommendation)

    assert controller.admission_limit(
        active_workload_count=0,
        pressure_state="within_budget",
    ) == 8
    assert controller.admission_limit(
        active_workload_count=1,
        pressure_state="at_capacity",
    ) == 3
    assert controller.admission_limit(
        active_workload_count=0,
        pressure_state="within_budget",
        recent_throughput_ratio_ppm=700_000,
    ) == 4
    assert controller.admission_limit(
        active_workload_count=1,
        pressure_state="over_budget",
    ) == 0
