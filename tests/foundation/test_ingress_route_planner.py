"""Focused tests for deterministic internal ingress route planning."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agent_rocko import legacy_api as agent_rocko
import agent_rocko.contract_spine as contract_spine
from agent_rocko.legacy_api import (
    INGRESS_ROUTE_INVALID_INPUT,
    INGRESS_ROUTE_MISSING,
    INGRESS_ROUTE_SUCCESS,
    InternalListenerAuthorityState,
    IngressRouteMissing,
    IngressRouteSuccess,
    IngressRouteInvalidInput,
    plan_ingress_route,
)
from agent_rocko.capability_directory import project_capability_discovery
from agent_rocko.contract_spine.ingress import ListenerLease
from agent_rocko.ingress_route_planner import (
    INGRESS_ROUTE_INVALID_INPUT as module_missing_input,
    INGRESS_ROUTE_MISSING as module_missing_routes,
    INGRESS_ROUTE_SUCCESS as module_success,
    IngressRouteInvalidInput as ModuleIngressRouteInvalidInput,
    IngressRouteMissing as ModuleIngressRouteMissing,
    IngressRouteSuccess as ModuleIngressRouteSuccess,
    plan_ingress_route as module_plan_ingress_route,
)
from agent_rocko.internal_listener_authority import (
    ReadyEvidence,
    commit_listener,
    release_listener,
    reserve_listener,
)
from agent_rocko.internal_registration_store import (
    RegistrationSnapshot,
    SnapshotRegistration,
    restore_registrations,
)


def lease(
    *,
    service_id: str = "tq",
    build_id: str = "build-001",
    instance_id: str = "instance-001",
    capability_id: str = "capability-001",
    generation: int = 1,
    expiry: int = 30,
    port: int = 18443,
) -> ListenerLease:
    return ListenerLease(1, service_id, build_id, instance_id, capability_id, generation, expiry, {"host": "127.0.0.1", "port": port})


def commit(
    state: InternalListenerAuthorityState,
    lease_id: str,
    holder_id: str,
    record: ListenerLease,
    now: int,
) -> InternalListenerAuthorityState:
    _, state = reserve_listener(state, lease_id, holder_id, record, now)
    _, state = commit_listener(state, lease_id, holder_id, ReadyEvidence(lease_id, record.generation, now), now)
    return state


class IngressRoutePlannerTests(unittest.TestCase):
    def test_success_returns_committed_internal_target(self) -> None:
        state = InternalListenerAuthorityState()
        state = commit(state, "lease-a", "holder-a", lease(port=18443), 1)

        outcome = plan_ingress_route(state, "tq", "capability-001", 2, "stable-key")
        self.assertIsInstance(outcome, IngressRouteSuccess)
        self.assertEqual(outcome.status, INGRESS_ROUTE_SUCCESS)
        self.assertEqual(outcome.target.endpoint.port, 18443)

    def test_missing_routes_are_reported_when_none_match(self) -> None:
        state = InternalListenerAuthorityState()
        state = commit(state, "lease-a", "holder-a", lease(capability_id="capability-001"), 1)

        outcome = plan_ingress_route(state, "tq", "missing-capability", 2, "stable-key")
        self.assertIsInstance(outcome, IngressRouteMissing)
        self.assertEqual(outcome.status, INGRESS_ROUTE_MISSING)
        self.assertEqual(outcome.reason, "no committed listeners available")

    def test_invalid_input_is_explicitly_reported(self) -> None:
        state = InternalListenerAuthorityState()

        invalid_service = plan_ingress_route(state, "invalid", "capability-001", 1, "stable-key")
        self.assertIsInstance(invalid_service, IngressRouteInvalidInput)
        self.assertEqual(invalid_service.status, INGRESS_ROUTE_INVALID_INPUT)
        self.assertTrue(invalid_service.issues[0].startswith("service_id: must be one of"))

        invalid_now = plan_ingress_route(state, "tq", "capability-001", -1, "stable-key")
        self.assertEqual(invalid_now.status, INGRESS_ROUTE_INVALID_INPUT)
        self.assertIn("now: must be a non-negative integer", invalid_now.issues[0])

        backward_now = commit(state, "lease-a", "holder-a", lease(), 10)
        backward = plan_ingress_route(backward_now, "tq", "capability-001", 2, "stable-key")
        self.assertEqual(backward.status, INGRESS_ROUTE_INVALID_INPUT)
        self.assertIn("now: must not move backwards", backward.issues[0])

    def test_expired_released_and_restart_demoted_routes_are_excluded(self) -> None:
        expired = commit(InternalListenerAuthorityState(), "lease-a", "holder-a", lease(expiry=5), 1)
        expired_outcome = plan_ingress_route(expired, "tq", "capability-001", 10, "stable-key")
        self.assertIsInstance(expired_outcome, IngressRouteMissing)

        released = commit(InternalListenerAuthorityState(), "lease-b", "holder-b", lease(expiry=100, port=18444), 1)
        _, released = release_listener(released, "lease-b", "holder-b", 2)
        released_outcome = plan_ingress_route(released, "tq", "capability-001", 2, "stable-key")
        self.assertIsInstance(released_outcome, IngressRouteMissing)

        snapshot = RegistrationSnapshot(
            registrations={
                "lease-c": SnapshotRegistration(
                    lease_id="lease-c",
                    holder_id="holder-c",
                    lease=lease(port=18445),
                    status="committed",
                )
            },
        )
        restored, _ = restore_registrations(
            snapshot,
            ["tq:build-001:instance-001"],
            [lease(port=18445)],
            now=10,
        )
        demoted_outcome = plan_ingress_route(restored, "tq", "capability-001", 10, "stable-key")
        self.assertIsInstance(demoted_outcome, IngressRouteMissing)

    def test_deterministic_selection_is_stable_for_repeated_inputs(self) -> None:
        state = InternalListenerAuthorityState()
        state = commit(state, "lease-a", "holder-a", lease(instance_id="instance-a", generation=1, port=18443), 1)
        state = commit(state, "lease-b", "holder-b", lease(instance_id="instance-b", generation=1, port=18444), 2)

        first = plan_ingress_route(state, "tq", "capability-001", 3, "route-key")
        second = plan_ingress_route(state, "tq", "capability-001", 3, "route-key")
        self.assertIsInstance(first, IngressRouteSuccess)
        self.assertEqual(first, second)

        observed: set[int] = set()
        for index in range(16):
            outcome = plan_ingress_route(state, "tq", "capability-001", 3, f"route-key-{index}")
            self.assertIsInstance(outcome, IngressRouteSuccess)
            observed.add(outcome.target.endpoint.port)
        self.assertTrue(len(observed) >= 1)

    def test_public_discovery_payload_stays_endpoint_free_and_unchanged(self) -> None:
        state = InternalListenerAuthorityState()
        state = commit(state, "lease-a", "holder-a", lease(port=18443), 1)
        state = commit(state, "lease-b", "holder-b", lease(instance_id="instance-b", port=18444), 2)
        state = commit(state, "lease-c", "holder-c", lease(instance_id="instance-c", capability_id="other", port=18445), 3)

        discovery_before = project_capability_discovery(state, 4)
        outcome = plan_ingress_route(state, "tq", "capability-001", 4, "stable-key")
        discovery_after = project_capability_discovery(state, 4)

        self.assertIsInstance(outcome, IngressRouteSuccess)
        self.assertEqual(discovery_before, discovery_after)
        payload = discovery_before.as_dict()
        encoded = json.dumps(payload)
        self.assertEqual(payload["schema_version"], 1)
        self.assertNotIn("host", encoded)
        self.assertNotIn("port", encoded)
        self.assertNotIn("instance_id", encoded)
        self.assertNotIn("build_id", encoded)
        self.assertNotIn("generation", encoded)
        self.assertNotIn("expiry", encoded)

    def test_exports_are_visible_from_top_level_and_spine_packages(self) -> None:
        self.assertIs(agent_rocko.plan_ingress_route, module_plan_ingress_route)
        self.assertIs(agent_rocko.INGRESS_ROUTE_SUCCESS, module_success)
        self.assertIs(agent_rocko.IngressRouteSuccess, ModuleIngressRouteSuccess)
        self.assertIs(agent_rocko.IngressRouteMissing, ModuleIngressRouteMissing)
        self.assertIs(agent_rocko.IngressRouteInvalidInput, ModuleIngressRouteInvalidInput)
        self.assertIs(contract_spine.plan_ingress_route, module_plan_ingress_route)
        self.assertIs(contract_spine.INGRESS_ROUTE_SUCCESS, module_success)
        self.assertIs(contract_spine.IngressRouteSuccess, ModuleIngressRouteSuccess)
        self.assertIs(contract_spine.IngressRouteMissing, ModuleIngressRouteMissing)
        self.assertIs(contract_spine.IngressRouteInvalidInput, ModuleIngressRouteInvalidInput)
        self.assertIs(contract_spine.INGRESS_ROUTE_INVALID_INPUT, module_missing_input)
        self.assertIs(contract_spine.INGRESS_ROUTE_MISSING, module_missing_routes)


if __name__ == "__main__":
    unittest.main()
