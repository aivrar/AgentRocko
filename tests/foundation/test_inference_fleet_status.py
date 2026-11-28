"""Tests for the bounded aggregate fleet status projection."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.global_scheduler_waiting_projection import (
    GLOBAL_SCHEDULER_WAITING_PROJECTION_ID,
    GlobalSchedulerWaitingSnapshot,
)
from agent_rocko.inference_fleet_presets import InferenceFleetPresetCatalog
from agent_rocko.inference_fleet_status import (
    InferenceFleetStatusError,
    InferenceFleetStatusProjection,
)
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.product_operation_contracts import ProductSchedulerSourceSnapshot


def _vector(*, cpu: int = 0, ram: int = 0, processes: int = 0) -> ResourceVector:
    return ResourceVector(cpu, ram, processes, 0, 0, {})


def _budget() -> ResourceBudget:
    return ResourceBudget(
        total=_vector(cpu=4000, ram=16 * 1024**3, processes=32),
        interactive_reserve=_vector(cpu=500, ram=1024**3, processes=2),
        recovery_reserve=_vector(cpu=500, ram=1024**3, processes=2),
    )


def _route() -> dict:
    return {
        "route_ref": "model-route:worker",
        "provider_id": "local-test",
        "model": "test-model",
        "privacy": "local_only",
        "transport": "TestAdapter",
        "supported_roles": ["worker", "orchestrator"],
        "capacity": 2,
    }


def _worker(operation_id: str) -> SimpleNamespace:
    definition = SimpleNamespace(
        worker_id="inference-test-worker",
        component_id="inference-test-component",
        capability_id="models.inference",
        warm_policy="on_demand",
        supports_load=True,
        supports_unload=True,
        supports_cancel=True,
    )
    return SimpleNamespace(
        definition=definition,
        generation=2,
        lease_id="listener-lease-test",
        operation_id=operation_id,
        state="loaded",
        ready_observed_at_ns=100,
        heartbeat_at_ns=110,
        updated_at_ns=120,
        cleanup_verified=False,
        failure_code=None,
    )


def _scheduler_waiting_snapshot() -> dict:
    source = ProductSchedulerSourceSnapshot(
        schema_version=1,
        operation_id="operation-scheduler",
        source_generation="generation-scheduler",
        source_revision=2,
        source_event_cursor=2,
        graph_id="graph-scheduler",
        graph_revision=1,
        operation_state="active",
        scheduler_eligible=True,
        observed_at_ns=200,
        ready_but_unadmitted_count=1,
        dependency_waiting_count=2,
        not_yet_eligible_count=0,
        failed_dependency_count=0,
    )
    return GlobalSchedulerWaitingSnapshot(
        schema_version=1,
        projection_id=GLOBAL_SCHEDULER_WAITING_PROJECTION_ID,
        observed_at_ns=200,
        directory_generation="operation-directory:test-fleet",
        directory_revision=3,
        after_operation_id=None,
        next_operation_id="operation-scheduler",
        requested_limit=100,
        examined_operation_count=1,
        durable_scheduler_source_count=1,
        active_scheduler_source_count=1,
        pending_workload_count=3,
        ready_but_unadmitted_count=1,
        dependency_waiting_count=2,
        not_yet_eligible_count=0,
        failed_dependency_count=0,
        source_coordinates=(source,),
        has_more=False,
        coverage_complete=True,
        broker_queue_available=False,
        broker_queue_history_available=False,
        admission_history_included=False,
        performs_admission=False,
        mutates_state=False,
    ).as_dict()


def test_status_without_optional_runtime_is_bounded_truth_not_false_readiness(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)
    before = authority.observe()
    result = status.project(
        component_state=before,
        model_routes=[],
        private_workers=[],
        resource_snapshot=None,
    )

    # Availability must not depend on installed runtimes; catalog contents have
    # their own tests and can grow without changing this status contract.
    assert result["engine_presets"]["preset_count"] > 0
    assert result["configured_model_route_count"] == 0
    assert result["private_worker_count_in_page"] == 0
    assert result["resources"]["authority_available"] is False
    assert result["request_readiness_state"] == "no_request_ready_capacity_observed"
    assert result["active_health_probes_performed"] is False
    assert result["executes_commands"] is False
    assert result["mutates_state"] is False
    assert authority.observe() == before
    assert not authority.root.exists()


def test_status_joins_worker_to_exact_operation_lease_without_exposing_endpoint(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget())
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="fleet-status-request",
        operation_id="fleet-status-operation",
        workload_id="fleet-status-workload",
        workload_kind="model",
        owner_instance_id="test-instance",
        admission_class=AdmissionClass("batch"),
        requested=_vector(cpu=250, ram=512 * 1024**2, processes=1),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )
    admitted = broker.admit(request, now_ns=100)
    assert admitted.admitted and admitted.receipt is not None
    before_resources = broker.snapshot()
    component_state = authority.observe()

    first = status.project(
        component_state=component_state,
        model_routes=[_route()],
        private_workers=[_worker("fleet-status-operation")],
        private_worker_revision=3,
        resource_snapshot=before_resources,
    )
    second = status.project(
        component_state=component_state,
        model_routes=[_route()],
        private_workers=[_worker("fleet-status-operation")],
        private_worker_revision=3,
        resource_snapshot=before_resources,
    )

    assert first == second
    assert first["request_readiness_state"] == "partially_ready"
    assert first["configured_model_routes"][0]["health_state"] == "not_observed"
    assert first["configured_model_routes"][0]["endpoint_included"] is False
    worker = first["private_workers"][0]
    assert worker["request_ready"] is True
    assert worker["private_endpoint_included"] is False
    assert worker["process_identity_included"] is False
    assert worker["matching_operation_resource_lease_ids"] == [
        admitted.receipt.lease_id
    ]
    assert first["resources"]["active_count"] == 1
    assert first["resources"]["reservation_pressure"]["state"] == "nominal"
    assert first["resources"]["queue_pressure_state"] == (
        "unavailable_scheduler_projection"
    )
    assert first["resources"]["queue_owner"] == "global_scheduler"
    assert first["resources"]["broker_is_queue"] is False
    assert broker.snapshot() == before_resources
    assert authority.observe() == component_state


def test_status_rejects_unbounded_worker_pages(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)
    with pytest.raises(InferenceFleetStatusError, match="exceeds its bound"):
        status.project(
            component_state=authority.observe(),
            model_routes=[],
            private_workers=[_worker(f"operation-{index}") for index in range(101)],
        )


def test_status_rejects_coerced_private_worker_truth(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)
    worker = _worker("operation")
    worker.definition.supports_load = 1

    with pytest.raises(InferenceFleetStatusError, match="supports_load"):
        status.project(
            component_state=authority.observe(),
            model_routes=[],
            private_workers=[worker],
        )


def test_status_pressure_and_worker_matching_include_leases_beyond_response_page(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget())
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="fleet-status-request",
        operation_id="fleet-status-operation",
        workload_id="fleet-status-workload",
        workload_kind="model",
        owner_instance_id="test-instance",
        admission_class=AdmissionClass("batch"),
        requested=_vector(cpu=250, ram=1, processes=1),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )
    admitted = broker.admit(request, now_ns=100)
    assert admitted.admitted
    snapshot = broker.snapshot()
    template = snapshot["active_leases"][0]
    leases = []
    for index in range(101):
        lease = deepcopy(template)
        lease["receipt"]["lease_id"] = f"lease-{index:03d}"
        lease["receipt"]["request"]["operation_id"] = (
            f"fleet-status-operation-{index:03d}"
        )
        lease["receipt"]["request"]["workload_id"] = (
            f"fleet-status-workload-{index:03d}"
        )
        leases.append(lease)
    snapshot["active_leases"] = leases
    snapshot["active_count"] = len(leases)

    result = status.project(
        component_state=authority.observe(),
        model_routes=[],
        private_workers=[_worker("fleet-status-operation-100")],
        resource_snapshot=snapshot,
    )

    assert len(result["resources"]["active_leases"]) == 100
    assert all(lease["owner_instance_id"] == "test-instance" for lease in result["resources"]["active_leases"])
    assert result["resources"]["active_leases_have_more"] is True
    assert result["resources"]["reserved_resources"]["cpu_millicores"] == 25_250
    assert result["resources"]["reservation_pressure"]["state"] == "over_budget"
    assert result["private_workers"][0]["matching_operation_resource_lease_ids"] == [
        "lease-100"
    ]


def test_status_joins_endpoint_free_dynamic_route_occupancy_without_queue_guessing(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)

    result = status.project(
        component_state=authority.observe(),
        model_routes=[_route()],
        model_route_statuses=[
            {
                "route_ref": "model-route:worker",
                "state": "ready",
                "published": True,
                "active_health": None,
                "worker_generation": 7,
                "capacity": 2,
                "active_invocation_count": 1,
                "available_capacity": 1,
                "queued_invocation_count": 0,
                "queueing_enabled": False,
                "capacity_state": "available",
            }
        ],
    )

    route = result["configured_model_routes"][0]
    assert route["route_lifecycle_state"] == "ready"
    assert route["route_published"] is True
    assert route["worker_generation"] == 7
    assert route["active_invocation_count"] == 1
    assert route["available_capacity"] == 1
    assert route["queued_invocation_count"] == 0
    assert route["queueing_enabled"] is False
    assert route["occupancy_ratio_millionths"] == 500_000
    assert route["request_readiness_state"] == ("capacity_available_health_unobserved")
    assert route["queue_pressure_state"] == "capacity_available"
    assert route["endpoint_included"] is False
    assert (
        "configured_route_live_occupancy_for_uninstrumented_routes"
        not in (result["known_incomplete_dimensions"])
    )
    assert (
        "global_scheduler_durable_frontier_coverage"
        in result["known_incomplete_dimensions"]
    )
    assert "global_resource_broker_live_queue_pressure" not in (
        result["known_incomplete_dimensions"]
    )
    assert result["executes_commands"] is False
    assert result["mutates_state"] is False


@pytest.mark.parametrize("status_kind", ["endpoint_pool", "lmstudio_owned", "lmstudio_external", "portable_cli"])
def test_external_owned_status_cannot_claim_private_worker_identity(tmp_path, status_kind):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    status = InferenceFleetStatusProjection(
        InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog))
    row = {"route_ref": "model-route:worker", "status_kind": status_kind,
           "state": "ready", "published": True, "active_health": None,
           "capacity": 2, "active_invocation_count": 0, "available_capacity": 2,
           "queued_invocation_count": 0, "queueing_enabled": False,
           "capacity_state": "available", "worker_generation": 1}
    with pytest.raises(InferenceFleetStatusError, match="private worker generation"):
        status.project(component_state=authority.observe(), model_routes=[_route()],
                       model_route_statuses=[row])


def test_lmstudio_status_exposes_permit_occupancy_without_health_or_h2_guessing(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    projection = InferenceFleetStatusProjection(
        InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog))
    route = {**_route(), "route_ref": "model-route:lmstudio/ar-lms-test",
             "provider_id": "lmstudio", "capacity": 1}
    row = {"route_ref": route["route_ref"], "status_kind": "lmstudio_owned",
           "state": "ready", "published": True, "active_health": None,
           "capacity": 1, "active_invocation_count": 1, "available_capacity": 0,
           "queued_invocation_count": 0, "queueing_enabled": False,
           "capacity_state": "saturated", "worker_generation": None}
    result = projection.project(component_state=authority.observe(), model_routes=[route],
                                model_route_statuses=[row])
    observed = result["configured_model_routes"][0]
    assert observed["route_status_kind"] == "lmstudio_owned"
    assert observed["active_invocation_count"] == 1
    assert observed["available_capacity"] == 0
    assert observed["health_state"] == "not_observed"
    assert observed["worker_generation"] is None
    assert observed["request_readiness_state"] == "saturated"
    assert observed["queue_pressure_state"] == "saturated_rejecting"
    assert result["executes_commands"] is False
    assert result["mutates_state"] is False


def test_a_full_route_with_a_line_reports_queueing_not_rejecting(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    projection = InferenceFleetStatusProjection(
        InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog))
    route = {**_route(), "route_ref": "model-route:lmstudio/ar-lms-test",
             "provider_id": "lmstudio", "capacity": 1}
    row = {"route_ref": route["route_ref"], "status_kind": "lmstudio_owned",
           "state": "ready", "published": True, "active_health": None,
           "capacity": 1, "active_invocation_count": 1, "available_capacity": 0,
           "queued_invocation_count": 2, "queueing_enabled": True,
           "capacity_state": "saturated", "worker_generation": None}
    observed = projection.project(component_state=authority.observe(), model_routes=[route],
                                  model_route_statuses=[row])["configured_model_routes"][0]
    assert observed["request_readiness_state"] == "saturated"
    assert observed["queue_pressure_state"] == "saturated_queueing"


def test_status_joins_bounded_scheduler_truth_without_claiming_a_broker_queue(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)

    result = status.project(
        component_state=authority.observe(),
        model_routes=[],
        scheduler_waiting_snapshot=_scheduler_waiting_snapshot(),
    )

    scheduler = result["global_scheduler_waiting"]
    assert scheduler["authority_available"] is True
    assert scheduler["ready_but_unadmitted_count"] == 1
    assert scheduler["dependency_waiting_count"] == 2
    assert scheduler["coverage_complete"] is True
    assert scheduler["broker_queue_available"] is False
    assert scheduler["broker_queue_history_available"] is False
    assert scheduler["admission_history_included"] is False
    assert scheduler["performs_admission"] is False
    assert (
        "global_scheduler_durable_frontier_coverage"
        not in result["known_incomplete_dimensions"]
    )
    assert "global_resource_broker_live_queue_pressure" not in (
        result["known_incomplete_dimensions"]
    )
    assert result["mutates_state"] is False

    malformed = _scheduler_waiting_snapshot()
    malformed["broker_queue_available"] = True
    with pytest.raises(InferenceFleetStatusError, match="scheduler waiting"):
        status.project(
            component_state=authority.observe(),
            model_routes=[],
            scheduler_waiting_snapshot=malformed,
        )


def test_status_keeps_frontier_gap_for_a_valid_incomplete_page(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)
    incomplete = _scheduler_waiting_snapshot()
    incomplete["after_operation_id"] = "operation-before-page"
    incomplete["coverage_complete"] = False

    result = status.project(
        component_state=authority.observe(),
        model_routes=[],
        scheduler_waiting_snapshot=incomplete,
    )

    assert result["global_scheduler_waiting"]["authority_available"] is True
    assert (
        "global_scheduler_durable_frontier_coverage"
        in result["known_incomplete_dimensions"]
    )
    assert "global_resource_broker_live_queue_pressure" not in (
        result["known_incomplete_dimensions"]
    )


def test_status_rejects_contradictory_or_duplicate_dynamic_route_occupancy(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = InferenceFleetPresetCatalog(optional_component_catalog=authority.catalog)
    status = InferenceFleetStatusProjection(fleet)
    route_status = {
        "route_ref": "model-route:worker",
        "state": "ready",
        "published": True,
        "active_health": None,
        "worker_generation": 7,
        "capacity": 2,
        "active_invocation_count": 2,
        "available_capacity": 1,
        "queued_invocation_count": 0,
        "queueing_enabled": False,
        "capacity_state": "available",
    }

    with pytest.raises(InferenceFleetStatusError, match="occupancy"):
        status.project(
            component_state=authority.observe(),
            model_routes=[_route()],
            model_route_statuses=[route_status],
        )

    underreported = {
        **route_status,
        "active_invocation_count": 0,
        "available_capacity": 1,
    }
    with pytest.raises(InferenceFleetStatusError, match="every capacity slot"):
        status.project(
            component_state=authority.observe(),
            model_routes=[_route()],
            model_route_statuses=[underreported],
        )

    valid = {**route_status, "available_capacity": 0, "capacity_state": "saturated"}
    with pytest.raises(InferenceFleetStatusError, match="duplicate"):
        status.project(
            component_state=authority.observe(),
            model_routes=[_route()],
            model_route_statuses=[valid, valid],
        )
