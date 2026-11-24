"""Tests for reusable inference-team specifications and no-effect planning."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.harness_routing import (
    HarnessRoutingPolicy,
    default_harness_routing_policy,
)
from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog
from agent_rocko.inference_team_specs import (
    InferenceTeamPlanError,
    InferenceTeamSpecCatalog,
    InferenceTeamSpecCatalogError,
    inference_team_spec_catalog_fingerprint,
    load_inference_team_spec_catalog,
    validate_inference_team_spec_catalog,
)
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]


def _team_catalog() -> tuple[dict, InferenceFleetPresetCatalog, dict]:
    components = load_optional_component_catalog()
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=components)
    teams = load_inference_team_spec_catalog(fleet_catalog=fleet.catalog)
    return components, fleet, teams


def _route(route_ref: str, role: str, *, capacity: int = 1) -> dict:
    return {
        "route_ref": route_ref,
        "provider_id": "test-provider",
        "model": f"test-{role}",
        "privacy": "local_only",
        "transport": "TestAdapter",
        "supported_roles": [role],
        "capacity": capacity,
    }


def _zero_vector() -> ResourceVector:
    return ResourceVector(0, 0, 0, 0, 0, {})


def _resource_snapshot(*, cpu_millicores: int = 8000) -> dict:
    total = ResourceVector(cpu_millicores, 32 * 1024**3, 32, 10**9, 10**9, {})
    budget = ResourceBudget(total, _zero_vector(), _zero_vector())
    return {
        "schema_version": 1,
        "broker_id": "test-broker",
        "budget": budget.as_dict(),
        "budget_sha256": "0" * 64,
        "revision": 1,
        "next_fencing_token": 1,
        "active_count": 0,
        "cleanup_required_count": 0,
        "active_process_count": 0,
        "active_activity_count": 0,
        "provider_quota_count": 0,
        "provider_quota_reservation_count": 0,
        "active_by_admission_class": {},
        "active_by_workload_kind": {},
        "active_leases": [],
    }


def _resource_request(cpu_millicores: int = 250) -> dict:
    return ResourceVector(
        cpu_millicores,
        256 * 1024**2,
        1,
        1024,
        1024,
        {},
    ).as_dict()


def test_source_catalog_has_strict_schema_and_cross_catalog_references():
    _components, fleet, teams = _team_catalog()
    schema = json.loads(
        (
            ROOT
            / "contracts"
            / "product"
            / "inference-team-spec-catalog.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(teams)
    assert validate_inference_team_spec_catalog(
        teams, fleet_catalog=fleet.catalog
    ) == teams
    assert len(teams["team_specs"]) == 4
    assert {
        spec["team_spec_id"] for spec in teams["team_specs"]
    } == {
        "general.quality-gated",
        "coding.parallel-review",
        "research.parallel-review",
        "creator.multimodal-review",
    }
    assert inference_team_spec_catalog_fingerprint(
        teams, fleet_catalog=fleet.catalog
    ) == inference_team_spec_catalog_fingerprint(
        copy.deepcopy(teams), fleet_catalog=fleet.catalog
    )


def test_catalog_rejects_unknown_product_capability_and_unreachable_role():
    _components, fleet, teams = _team_catalog()
    unknown = copy.deepcopy(teams)
    unknown["team_specs"][0]["roles"][0]["required_product_capabilities"] = [
        "unknown.capability"
    ]
    with pytest.raises(InferenceTeamSpecCatalogError, match="unknown product capability"):
        validate_inference_team_spec_catalog(unknown, fleet_catalog=fleet.catalog)

    unreachable = copy.deepcopy(teams)
    unreachable["team_specs"][0]["edges"] = [
        edge
        for edge in unreachable["team_specs"][0]["edges"]
        if edge["target_role_id"] != "workers"
    ]
    with pytest.raises(InferenceTeamSpecCatalogError, match="unreachable"):
        validate_inference_team_spec_catalog(unreachable, fleet_catalog=fleet.catalog)


def test_projection_keeps_reusable_specs_separate_from_live_teams(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    catalog = InferenceTeamSpecCatalog(fleet)
    before = authority.observe()
    projected = catalog.project(
        component_state=before,
        model_routes=[_route("model-route:worker", "worker", capacity=4)],
    )

    assert projected["team_spec_count"] == 4
    assert projected["live_logical_teams_included"] is False
    assert projected["configured_model_route_count"] == 1
    assert projected["executes_commands"] is False
    assert projected["mutates_state"] is False
    assert authority.observe() == before
    assert not authority.root.exists()


def test_existing_route_team_plan_is_deterministic_review_ready_and_no_effect(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    catalog = InferenceTeamSpecCatalog(fleet)
    state = authority.observe()
    routes = [
        _route("route:conductor", "orchestrator"),
        _route("route:workers", "worker", capacity=2),
        _route("route:verifier", "verification"),
        _route("route:reviewer", "reviewer"),
    ]
    bindings = [
        {"role_id": "conductor", "route_ref": "route:conductor"},
        {"role_id": "workers", "route_ref": "route:workers"},
        {"role_id": "verifier", "route_ref": "route:verifier"},
        {"role_id": "reviewer", "route_ref": "route:reviewer"},
    ]
    first = catalog.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="Quality Team",
        role_bindings=bindings,
        component_state=state,
        model_routes=routes,
    )
    second = catalog.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="Quality Team",
        role_bindings=bindings,
        component_state=state,
        model_routes=routes,
    )

    assert first == second
    assert first["status"] == "review_ready"
    assert first["plan_algorithm_version"] == "1.1.0"
    assert first["summary"] == {
        "role_groups": 4,
        "seats": 5,
        "existing_route_groups": 4,
        "new_route_groups": 0,
        "blocker_count": 0,
        "approval_count": 0,
    }
    assert first["resource_preview"]["status"] == "not_required_for_existing_routes"
    assert first["completion_authority_role_id"] == "conductor"
    assert first["reviewer_independence_required"] is True
    assert first["apply_available"] is False
    assert first["plan_persisted"] is False
    assert first["reserves_resources"] is False
    assert {
        role["role_id"]: role["harness_routing"]["routing_phase"]
        for role in first["roles"]
    } == {
        "conductor": "operation.creator-orchestration.worker",
        "workers": "operation.creator-orchestration.worker",
        "verifier": "operation.specialist-review.reviewer",
        "reviewer": "operation.specialist-review.reviewer",
    }
    assert all(
        role["harness_routing"]["policy_version"] == default_harness_routing_policy().version
        for role in first["roles"]
    )
    assert authority.observe() == state
    assert not authority.root.exists()


def test_team_plan_binds_the_composed_runtime_policy(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    base = default_harness_routing_policy()
    composed = HarnessRoutingPolicy(
        "agent-rocko.test-composed",
        "2.0.1",
        base.roles,
        base.skills,
        base.phase_routes,
    )
    catalog = InferenceTeamSpecCatalog(fleet, routing_policy=composed)
    plan = catalog.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="Composed Policy Team",
        role_bindings=[
            {"role_id": "conductor", "route_ref": "route:conductor"},
            {"role_id": "workers", "route_ref": "route:workers"},
            {"role_id": "verifier", "route_ref": "route:verifier"},
            {"role_id": "reviewer", "route_ref": "route:reviewer"},
        ],
        component_state=authority.observe(),
        model_routes=[
            _route("route:conductor", "orchestrator"),
            _route("route:workers", "worker", capacity=2),
            _route("route:verifier", "verification"),
            _route("route:reviewer", "reviewer"),
        ],
    )

    assert plan["status"] == "review_ready"
    assert all(
        role["harness_routing"]["policy_id"] == composed.policy_id
        and role["harness_routing"]["policy_sha256"] == composed.policy_sha256
        for role in plan["roles"]
    )


def test_new_route_plan_previews_components_and_h2_without_reserving(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    catalog = InferenceTeamSpecCatalog(fleet)
    state = authority.observe()
    bindings = [
        {
            "role_id": role_id,
            "preset_ref": "local.vllm-throughput@1.0.0",
            "model_ref": f"models/{role_id}.safetensors",
            "resource_request": _resource_request(),
        }
        for role_id in ("conductor", "workers", "verifier", "reviewer")
    ]
    before_snapshot = _resource_snapshot()
    plan = catalog.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="Local Quality Team",
        role_bindings=bindings,
        component_state=state,
        resource_snapshot=before_snapshot,
    )

    assert plan["resource_preview"]["status"] == "admissible"
    assert all(
        item["admitted_in_preview"]
        for item in plan["resource_preview"]["reservations"]
    )
    assert plan["component_plan"]["executes_commands"] is False
    assert plan["component_plan"]["confirmation"]["required"] is True
    assert plan["status"] == "approval_required"
    assert plan["blockers"] == []
    assert plan["approvals_required"] == [
        "optional_component_expensive_work_confirmation"
    ]
    assert plan["starts_models"] is False
    assert plan["reserves_resources"] is False
    assert before_snapshot["active_leases"] == []
    assert authority.observe() == state


def test_plan_reports_capacity_and_resource_conflicts_instead_of_guessing(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    catalog = InferenceTeamSpecCatalog(fleet)
    with pytest.raises(InferenceTeamPlanError, match="unsupported field"):
        catalog.plan(
            team_spec_ref="general.quality-gated@1.0.0",
            team_name="Bad Team",
            role_bindings=[{"role_id": "workers", "voodoo": True}],
            component_state=authority.observe(),
        )

    routes = [
        _route("route:conductor", "orchestrator"),
        _route("route:workers", "worker", capacity=1),
        _route("route:verifier", "verification"),
        _route("route:reviewer", "reviewer"),
    ]
    capacity_plan = catalog.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="Capacity Team",
        role_bindings=[
            {"role_id": "conductor", "route_ref": "route:conductor"},
            {"role_id": "workers", "route_ref": "route:workers"},
            {"role_id": "verifier", "route_ref": "route:verifier"},
            {"role_id": "reviewer", "route_ref": "route:reviewer"},
        ],
        component_state=authority.observe(),
        model_routes=routes,
    )
    assert capacity_plan["status"] == "blocked"
    assert any("capacity_exceeded" in item for item in capacity_plan["blockers"])

    resource_plan = catalog.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="Resource Team",
        role_bindings=[
            {
                "role_id": role_id,
                "preset_ref": "local.vllm-throughput@1.0.0",
                "model_ref": f"models/{role_id}.safetensors",
                "resource_request": _resource_request(700),
            }
            for role_id in ("conductor", "workers", "verifier", "reviewer")
        ],
        component_state=authority.observe(),
        resource_snapshot=_resource_snapshot(cpu_millicores=1000),
    )
    assert resource_plan["resource_preview"]["status"] == "conflict"
    assert any("resource_conflict" in item for item in resource_plan["blockers"])
