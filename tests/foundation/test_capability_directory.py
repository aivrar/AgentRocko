"""Focused tests for capability-directory projection and exact lookup."""

from __future__ import annotations

import sys
import unittest
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.capability_directory import (
    CAPABILITY_LOOKUP_AMBIGUOUS,
    CAPABILITY_LOOKUP_MISSING,
    CAPABILITY_LOOKUP_SUCCESS,
    CapabilityLookupOutcome,
    lookup_capability,
    project_capability_discovery,
    project_capability_directory,
    serialize_capability_discovery,
)
from agent_rocko.contract_spine.ingress import CapabilityRegistration, ListenerLease
from agent_rocko.internal_listener_authority import (
    InternalListenerAuthorityState,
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
    return ListenerLease(
        1,
        service_id,
        build_id,
        instance_id,
        capability_id,
        generation,
        expiry,
        {"host": "127.0.0.1", "port": port},
    )


def process_identity(record: ListenerLease) -> str:
    return f"{record.service_id}:{record.build_id}:{record.instance_id}"


class CapabilityDirectoryTests(unittest.TestCase):
    def commit(self, state: InternalListenerAuthorityState, lease_id: str, holder_id: str, record: ListenerLease, now: int) -> InternalListenerAuthorityState:
        _, state = reserve_listener(state, lease_id, holder_id, record, now)
        _, state = commit_listener(state, lease_id, holder_id, ReadyEvidence(lease_id, record.generation, now), now)
        return state

    def test_projection_only_contains_committed_unexpired_registrations(self) -> None:
        _, state = reserve_listener(InternalListenerAuthorityState(), "lease-a", "holder-a", lease(expiry=20), 1)
        self.assertEqual(project_capability_directory(state, 2), ())

        state = self.commit(state, "lease-a", "holder-a", lease(expiry=20), 2)
        expected = (
            CapabilityRegistration(
                1,
                "tq",
                "build-001",
                "instance-001",
                "capability-001",
                1,
                20,
                {"host": "127.0.0.1", "port": 18443},
            ),
        )
        self.assertEqual(project_capability_directory(state, 2), expected)

        _, state = release_listener(state, "lease-a", "holder-a", 3)
        self.assertEqual(project_capability_directory(state, 3), ())

        _, state = reserve_listener(state, "lease-b", "holder-b", lease(expiry=2), 4)
        _, state = commit_listener(
            state,
            "lease-b",
            "holder-b",
            ReadyEvidence("lease-b", lease(expiry=2).generation, 4),
            4,
        )
        # Expired exactly at expiry tick.
        self.assertEqual(project_capability_directory(state, 4), ())

    def test_projection_preserves_registration_fields(self) -> None:
        state = InternalListenerAuthorityState()
        state = self.commit(
            state,
            "lease-x",
            "holder-x",
            lease(
                instance_id="instance-xyz",
                capability_id="capability-special",
                generation=11,
                expiry=77,
                port=18455,
            ),
            3,
        )
        projection = project_capability_directory(state, 10)
        self.assertEqual(len(projection), 1)
        self.assertEqual(projection[0].service_id, "tq")
        self.assertEqual(projection[0].build_id, "build-001")
        self.assertEqual(projection[0].instance_id, "instance-xyz")
        self.assertEqual(projection[0].capability_id, "capability-special")
        self.assertEqual(projection[0].generation, 11)
        self.assertEqual(projection[0].expiry, 77)
        self.assertEqual(projection[0].endpoint.as_dict(), {"host": "127.0.0.1", "port": 18455})

    def test_projection_list_is_deterministic(self) -> None:
        _, state = reserve_listener(InternalListenerAuthorityState(), "lease-z", "holder-z", lease(port=18445), 1)
        _, state = commit_listener(state, "lease-z", "holder-z", ReadyEvidence("lease-z", 1, 1), 1)

        _, state = reserve_listener(state, "lease-a", "holder-a", lease(port=18444, generation=2), 2)
        _, state = commit_listener(state, "lease-a", "holder-a", ReadyEvidence("lease-a", 2, 2), 2)

        first = project_capability_directory(state, 2)
        second = project_capability_directory(state, 2)
        self.assertEqual(first, second)
        # Explicit identity check to ensure stable lease-id order.
        self.assertEqual(tuple(item.endpoint.port for item in first), (18444, 18445))

    def test_lookup_exact_reports_missing_and_ambiguous_then_success(self) -> None:
        state = InternalListenerAuthorityState()
        state = self.commit(state, "lease-a", "holder-a", lease(port=18443, generation=1, instance_id="instance-a", capability_id="capability-001"), 1)
        state = self.commit(
            state,
            "lease-b",
            "holder-b",
            lease(port=18444, generation=1, instance_id="instance-b", capability_id="capability-001"),
            2,
        )
        state = self.commit(
            state,
            "lease-c",
            "holder-c",
            lease(port=18445, generation=1, instance_id="instance-c", capability_id="capability-002"),
            3,
        )

        missing = lookup_capability(state, "tq", "build-001", "capability-missing", 4)
        self.assertIsInstance(missing, CapabilityLookupOutcome)
        self.assertEqual(missing.status, CAPABILITY_LOOKUP_MISSING)
        self.assertIsNone(missing.registration)

        ambiguous = lookup_capability(state, "tq", "build-001", "capability-001", 4)
        self.assertEqual(ambiguous.status, CAPABILITY_LOOKUP_AMBIGUOUS)
        self.assertIsNone(ambiguous.registration)

        unique = lookup_capability(state, "tq", "build-001", "capability-002", 4)
        self.assertEqual(unique.status, CAPABILITY_LOOKUP_SUCCESS)
        assert unique.registration is not None
        self.assertEqual(unique.registration.endpoint.port, 18445)

    def test_restart_demoted_listeners_need_recommit_before_becoming_discoverable(self) -> None:
        snapshot = RegistrationSnapshot(
            registrations={
                "lease-a": SnapshotRegistration(
                    lease_id="lease-a",
                    holder_id="holder-a",
                    lease=lease(expiry=30, generation=3),
                    status="committed",
                    ready_observed_at=9,
                )
            },
        )
        live = [lease(expiry=30, generation=3)]
        restored, _ = restore_registrations(snapshot, [process_identity(lease(expiry=30, generation=3))], live, 10)
        self.assertEqual(project_capability_directory(restored, 10), ())

        _, restored = commit_listener(
            restored,
            "lease-a",
            "holder-a",
            ReadyEvidence("lease-a", 3, 10),
            10,
        )
        projected = project_capability_directory(restored, 10)
        self.assertEqual(len(projected), 1)

    def test_public_discovery_aggregates_replicas_without_internal_fields(self) -> None:
        state = InternalListenerAuthorityState()
        state = self.commit(state, "lease-b", "holder-b", lease(instance_id="instance-b", port=18444), 1)
        state = self.commit(state, "lease-a", "holder-a", lease(instance_id="instance-a", port=18443), 2)
        state = self.commit(state, "lease-c", "holder-c", lease(capability_id="other", port=18445), 3)

        discovery = project_capability_discovery(state, 4)
        self.assertEqual(
            discovery.as_dict(),
            {
                "schema_version": 1,
                "capabilities": [
                    {"service_id": "tq", "capability_id": "capability-001", "available": True, "replica_count": 2},
                    {"service_id": "tq", "capability_id": "other", "available": True, "replica_count": 1},
                ],
            },
        )
        encoded = serialize_capability_discovery(state, 4)
        self.assertEqual(encoded, discovery.to_json())
        self.assertEqual(encoded, serialize_capability_discovery(state, 4))
        for forbidden in ("host", "port", "instance_id", "expiry", "generation"):
            self.assertNotIn(forbidden, json.loads(encoded))
            self.assertNotIn(forbidden, encoded.decode("utf-8"))
