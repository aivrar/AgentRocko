"""Tests for reviewed existing-route inference-team adoption."""

from __future__ import annotations

import hashlib
import itertools
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import agent_rocko.inference_team_adoption as adoption_module
from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog
from agent_rocko.inference_team_adoption import (
    InferenceTeamAdoptionAuthority,
    InferenceTeamAdoptionError,
)
from agent_rocko.inference_team_specs import InferenceTeamSpecCatalog
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.orchestrator_fabric import OrchestratorFabric


ROOT = Path(__file__).resolve().parents[2]


def _route(route_ref: str, roles: list[str], capacity: int) -> dict:
    return {
        "route_ref": route_ref,
        "provider_id": route_ref.replace(":", "."),
        "model": f"{route_ref}-model",
        "privacy": "local_only",
        "transport": "TestAdapter",
        "supported_roles": roles,
        "capacity": capacity,
    }


def _routes() -> list[dict]:
    return [
        _route(
            "model-route:worker",
            ["orchestrator", "worker", "verification"],
            4,
        ),
        _route("model-route:reviewer", ["reviewer"], 1),
    ]


def _plan(tmp_path: Path) -> dict:
    components = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=components.catalog)
    teams = InferenceTeamSpecCatalog(fleet)
    return teams.plan(
        team_spec_ref="general.quality-gated@1.0.0",
        team_name="quality-team",
        role_bindings=[
            {"role_id": "conductor", "route_ref": "model-route:worker"},
            {"role_id": "workers", "route_ref": "model-route:worker"},
            {"role_id": "verifier", "route_ref": "model-route:worker"},
            {"role_id": "reviewer", "route_ref": "model-route:reviewer"},
        ],
        component_state=components.observe(),
        model_routes=_routes(),
    )


def _evidence(*, ready: bool = True) -> dict:
    return {
        "harness.operations": {
            "availability": "available" if ready else "degraded",
            "lifecycle_state": "ready" if ready else "blocked",
            "confidence_grade": "verified",
            "accepts_requests": ready,
        }
    }


def _fabric(tmp_path: Path) -> OrchestratorFabric:
    return OrchestratorFabric(
        state_root=tmp_path / "fabric-state",
        source_root=ROOT,
        build_id="test-build",
        instance_id="test-instance",
        resource_broker=None,
        harness=None,
        operation_log=OperationDebugLog(tmp_path / "logs" / "fabric"),
    )


def _authority(tmp_path: Path, fabric: OrchestratorFabric):
    ticks = itertools.count(100)
    return InferenceTeamAdoptionAuthority(
        tmp_path / "adoptions",
        fabric=fabric,
        operation_log=OperationDebugLog(tmp_path / "logs" / "adoptions"),
        clock_ns=lambda: next(ticks),
    )


def _adoption_id(plan: dict, key: str) -> str:
    digest = hashlib.sha256(
        f"{plan['plan_sha256']}\0{key}".encode("utf-8")
    ).hexdigest()
    return "inference-team-" + digest[:24]


def test_existing_route_apply_status_release_is_idempotent_and_owned_only(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    authority = _authority(tmp_path, fabric)
    plan = _plan(tmp_path)

    applied = authority.apply(
        plan,
        capability_evidence=_evidence(),
        idempotency_key="apply-quality-team",
        principal_id="test-principal",
        operation_id="apply-operation",
        confirmed=True,
    )
    observed = authority.status(
        applied["adoption_id"],
        model_routes=_routes(),
        current_capability_evidence=_evidence(),
    )
    schema = json.loads(
        (ROOT / "contracts/product/inference-team-adoption.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(applied)
    validator.validate(observed)

    assert applied["state"] == "active"
    assert len(applied["capsules"]) == 5
    expected_capsule_ids = {
        "inference-capsule-"
        + hashlib.sha256(
            f"{applied['adoption_id']}\0{role['role_id']}\0{seat}".encode("utf-8")
        ).hexdigest()[:24]
        for role in plan["roles"]
        for seat in range(role["count"])
    }
    assert {item["capsule_id"] for item in applied["capsules"]} == expected_capsule_ids
    assert all("harness_routing" in item for item in applied["capsules"])
    assert observed["request_readiness_state"] == "configured_unverified"
    assert observed["drift"] == []
    assert all(route["owned_by_adoption"] is False for route in observed["routes"])
    assert all(route["endpoint_included"] is False for route in observed["routes"])
    graph = fabric.snapshot()
    assert len(graph["teams"]) == 1
    assert all("harness_routing" not in item for item in graph["capsules"])
    capsule_route_refs = {
        item["capsule_id"]: item["model_route_ref"]
        for item in graph["capsules"]
        if item["capsule_id"] != "rocko"
    }
    assert capsule_route_refs == {
        item["capsule_id"]: item["route_ref"] for item in applied["capsules"]
    }

    replayed = authority.apply(
        plan,
        capability_evidence=_evidence(ready=False),
        idempotency_key="apply-quality-team",
        principal_id="test-principal",
        operation_id="apply-replay",
        confirmed=True,
    )
    assert replayed["replayed"] is True
    assert len(fabric.snapshot()["teams"]) == 1
    assert {
        item["capsule_id"]: item["model_route_ref"]
        for item in fabric.snapshot()["capsules"]
        if item["capsule_id"] != "rocko"
    } == capsule_route_refs

    released = authority.release(
        applied["adoption_id"],
        idempotency_key="release-quality-team",
        operation_id="release-operation",
        confirmed=True,
    )
    replayed_release = authority.release(
        applied["adoption_id"],
        idempotency_key="release-quality-team",
        operation_id="release-replay",
        confirmed=True,
    )
    validator.validate(released)
    validator.validate(replayed_release)

    assert released["state"] == "released"
    assert released["logical_team"]["present"] is False
    assert all(item["state"] == "cancelled" for item in released["capsules"])
    assert replayed_release["replayed"] is True
    assert fabric.snapshot()["teams"] == []
    assert authority.integrity_check() == {
        "schema_version": 1,
        "adoption_count": 1,
        "state_counts": {"released": 1},
        "clean": True,
    }


def test_apply_failure_deletes_team_and_cancels_every_owned_capsule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fabric = _fabric(tmp_path)
    authority = _authority(tmp_path, fabric)
    plan = _plan(tmp_path)

    def fail_team(**_values):
        raise RuntimeError("synthetic team failure")

    monkeypatch.setattr(fabric, "create_team", fail_team)
    with pytest.raises(InferenceTeamAdoptionError, match="adoption failed"):
        authority.apply(
            plan,
            capability_evidence=_evidence(),
            idempotency_key="apply-failing-team",
            principal_id="test-principal",
            operation_id="apply-operation",
            confirmed=True,
        )

    status = authority.status(
        _adoption_id(plan, "apply-failing-team"), model_routes=_routes()
    )
    non_master = [
        item
        for item in fabric.snapshot()["capsules"]
        if item["capsule_id"] != "rocko"
    ]
    assert status["state"] == "apply_failed"
    assert status["rollback_incomplete_owned_ids"] == []
    assert all(item["status"] == "cancelled" for item in non_master)
    assert fabric.snapshot()["teams"] == []


def test_status_reports_route_capability_and_capsule_binding_drift_without_probing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    fabric = _fabric(tmp_path)
    authority = _authority(tmp_path, fabric)
    plan = _plan(tmp_path)
    applied = authority.apply(
        plan,
        capability_evidence=_evidence(),
        idempotency_key="apply-drift-team",
        principal_id="test-principal",
        operation_id="apply-operation",
        confirmed=True,
    )
    routes = _routes()
    routes[0] = {**routes[0], "model": "changed-model"}
    graph = fabric.snapshot()
    drifted_capsule = next(
        item for item in graph["capsules"] if item["capsule_id"] != "rocko"
    )
    drifted_capsule["model_route_ref"] = "model-route:unrelated"
    drifted_capsule_id = drifted_capsule["capsule_id"]
    monkeypatch.setattr(fabric, "snapshot", lambda: graph)

    status = authority.status(
        applied["adoption_id"],
        model_routes=routes,
        current_capability_evidence=_evidence(ready=False),
    )

    assert status["request_readiness_state"] == "drifted"
    assert "route:model-route:worker:definition_changed" in status["drift"]
    assert "capability:harness.operations:not_request_ready" in status["drift"]
    assert (
        f"capsule:{drifted_capsule_id}:model_route_ref" in status["drift"]
    )
    assert status["active_health_probes_performed"] is False
    assert status["mutates_state"] is False


def test_policy_upgrade_reports_routing_drift_but_preserves_owned_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    fabric = _fabric(tmp_path)
    authority = _authority(tmp_path, fabric)
    plan = _plan(tmp_path)
    applied = authority.apply(
        plan,
        capability_evidence=_evidence(),
        idempotency_key="apply-policy-upgrade-team",
        principal_id="test-principal",
        operation_id="apply-operation",
        confirmed=True,
    )
    original_binding = adoption_module.inference_team_harness_binding

    def upgraded_binding(
        role_kind: str, capabilities: list[str], *, routing_policy=None
    ) -> dict:
        binding = original_binding(
            role_kind, capabilities, routing_policy=routing_policy
        )
        return {
            **binding,
            "policy_version": "99.0.0",
            "policy_sha256": "f" * 64,
        }

    monkeypatch.setattr(
        adoption_module, "inference_team_harness_binding", upgraded_binding
    )

    observed = authority.status(applied["adoption_id"], model_routes=_routes())
    assert observed["request_readiness_state"] == "drifted"
    assert all("harness_routing" in row["drift"] for row in observed["capsules"])
    assert all(
        f"capsule:{row['capsule_id']}:harness_routing" in observed["drift"]
        for row in observed["capsules"]
    )

    released = authority.release(
        applied["adoption_id"],
        idempotency_key="release-policy-upgrade-team",
        operation_id="release-operation",
        confirmed=True,
    )
    assert released["state"] == "released"
    assert released["logical_team"]["present"] is False
    assert all(row["state"] == "cancelled" for row in released["capsules"])


def test_apply_rejects_new_route_or_unready_capability_without_graph_effect(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    authority = _authority(tmp_path, fabric)
    plan = _plan(tmp_path)

    with pytest.raises(InferenceTeamAdoptionError, match="not request-ready"):
        authority.apply(
            plan,
            capability_evidence=_evidence(ready=False),
            idempotency_key="apply-unready-team",
            principal_id="test-principal",
            operation_id="apply-operation",
            confirmed=True,
        )

    assert fabric.snapshot()["teams"] == []
    assert len(fabric.snapshot()["capsules"]) == 1
    assert authority.integrity_check()["adoption_count"] == 0
