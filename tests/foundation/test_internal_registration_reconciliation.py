"""Focused tests for canonical snapshot persistence and deterministic restart
reconciliation of internal listener registrations."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.contract_spine.ingress import ListenerLease
from agent_rocko.internal_listener_authority import (
    InternalListenerAuthorityState,
    ListenerReservation,
    ReadyEvidence,
    commit_listener,
    discover_listeners,
    reserve_listener,
)
from agent_rocko.internal_registration_store import (
    SNAPSHOT_SCHEMA_VERSION,
    RegistrationSnapshot,
    SnapshotRegistration,
    persist_snapshot_atomic,
    quarantine_registrations,
    reconcile_registrations,
    restore_registrations,
    snapshot_from_authority,
    _process_identity,
)

PROCESS_IDENTITY = "tq:build-001:instance-001"


def lease(
    generation: int = 1,
    port: int = 18443,
    expiry: int = 20,
    instance: str = "instance-001",
) -> ListenerLease:
    return ListenerLease(
        1, "tq", "build-001", instance, "capability-001", generation, expiry,
        {"host": "127.0.0.1", "port": port},
    )


def ready_at(state, lease_id: str, now: int) -> dict:
    record = state.reservations[lease_id]
    return {lease_id: record.ready_evidence.observed_at}


class RegistrationSnapshotTests(unittest.TestCase):
    def test_snapshot_round_trip_is_canonical_and_byte_stable(self) -> None:
        snap = RegistrationSnapshot(
            schema_version=SNAPSHOT_SCHEMA_VERSION,
            last_now=7,
            registrations={
                "lease-b": SnapshotRegistration("lease-b", "holder-b", lease(port=18444), "committed", 5),
                "lease-a": SnapshotRegistration("lease-a", "holder-a", lease(), "committed", 4),
            },
        )
        payload = snap.as_dict()
        self.assertEqual(
            [entry["lease_id"] for entry in payload["registrations"]],
            ["lease-a", "lease-b"],
        )
        first = snap.to_bytes()
        reloaded = RegistrationSnapshot.from_bytes(first)
        self.assertEqual(reloaded, snap)
        self.assertEqual(reloaded.to_bytes(), first)

    def test_snapshot_validation_and_schema_guard(self) -> None:
        with self.assertRaisesRegex(ValueError, "expected 1"):
            RegistrationSnapshot(schema_version=2, registrations={}).to_bytes()
            RegistrationSnapshot.from_bytes(
                json.dumps({"schema_version": 2, "last_now": 0, "registrations": []})
            )
        with self.assertRaisesRegex(ValueError, "unexpected field"):
            RegistrationSnapshot.from_bytes(
                json.dumps({"schema_version": 1, "last_now": 0, "registrations": [], "extra": 1})
            )
        with self.assertRaisesRegex(ValueError, "duplicate lease_id"):
            RegistrationSnapshot.from_bytes(
                json.dumps(
                    {
                        "schema_version": 1,
                        "last_now": 0,
                        "registrations": [
                            {"lease_id": "a", "holder_id": "h", "lease": lease().as_dict()},
                            {"lease_id": "a", "holder_id": "h2", "lease": lease().as_dict()},
                        ],
                    }
                )
            )

    def test_atomic_persist_writes_and_reloads(self) -> None:
        snap = RegistrationSnapshot(
            last_now=9,
            registrations={"lease-a": SnapshotRegistration("lease-a", "holder-a", lease(), "committed", 8)},
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "registrations.json"
            written = persist_snapshot_atomic(snap, target)
            self.assertTrue(written.exists())
            self.assertEqual(RegistrationSnapshot.from_bytes(written.read_bytes()), snap)
            self.assertEqual(list(Path(tmp).rglob("*.tmp")), [])

    def test_atomic_persist_temp_lives_beside_target_when_directory_differs(self) -> None:
        # Regression: the temp file must be created in the final snapshot's own
        # directory so ``os.replace`` stays same-filesystem atomic even when the
        # configured store ``directory`` differs from ``target.parent``.
        snap = RegistrationSnapshot(
            last_now=9,
            registrations={"lease-a": SnapshotRegistration("lease-a", "holder-a", lease(), "committed", 8)},
        )
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "store"
            target = Path(tmp) / "nested" / "registrations.json"
            written = persist_snapshot_atomic(snap, target, directory=store_dir)
            self.assertTrue(written.exists())
            self.assertEqual(written, target)
            self.assertEqual(RegistrationSnapshot.from_bytes(written.read_bytes()), snap)
            # No temp file is left behind anywhere in the tree.
            self.assertEqual(list(Path(tmp).rglob("*.tmp")), [])
            # The configured store directory was still created.
            self.assertTrue(store_dir.is_dir())

    def test_authority_to_snapshot_carries_provenance(self) -> None:
        _, state = reserve_listener(
            InternalListenerAuthorityState(), "lease-a", "holder-a", lease(), 1
        )
        _, state = commit_listener(
            state, "lease-a", "holder-a", ReadyEvidence("lease-a", 1, 2), 2
        )
        snap = snapshot_from_authority(state, 2)
        record = snap.registrations["lease-a"]
        self.assertEqual(record.status, "committed")
        self.assertEqual(record.ready_observed_at, 2)


class ReconciliationTests(unittest.TestCase):
    def live(self, *leases: ListenerLease) -> tuple[list[str], list[ListenerLease]]:
        return [PROCESS_IDENTITY], list(leases)

    def test_expired_leases_are_dropped(self) -> None:
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "expired": SnapshotRegistration("expired", "holder-a", lease(expiry=10), "committed", 9),
                "live": SnapshotRegistration("live", "holder-a", lease(expiry=30), "committed", 9),
            },
        )
        processes, listeners = self.live(lease(expiry=30))
        result = reconcile_registrations(snap, processes, listeners, now=10)
        self.assertEqual(result.dropped_expired, ("expired",))
        self.assertEqual(result.restored, ("live",))

    def test_missing_or_mismatched_process_is_quarantined(self) -> None:
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "missing": SnapshotRegistration("missing", "holder-a", lease(expiry=30), "committed", 9),
            },
        )
        result = reconcile_registrations(snap, ["tq:build-001:other-instance"], [lease(expiry=30)], now=10)
        self.assertEqual(result.restored, ())
        self.assertEqual(result.quarantined, ("missing",))

    def test_mismatched_exact_listener_is_quarantined(self) -> None:
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "stale": SnapshotRegistration("stale", "holder-a", lease(generation=3, expiry=30), "committed", 9),
            },
        )
        # Live process matches, but the exact lease generation does not.
        result = reconcile_registrations(snap, [PROCESS_IDENTITY], [lease(generation=4, expiry=30)], now=10)
        self.assertEqual(result.restored, ())
        self.assertEqual(result.quarantined, ("stale",))

    def test_persisted_readiness_is_never_trusted(self) -> None:
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "a": SnapshotRegistration("a", "holder-a", lease(expiry=30), "committed", 9),
            },
        )
        processes, listeners = self.live(lease(expiry=30))
        state, result = restore_registrations(snap, processes, listeners, now=10)
        self.assertEqual(result.restored, ("a",))
        record = state.reservations["a"]
        self.assertEqual(record.status, "reserved")
        self.assertIsNone(record.ready_evidence)
        # Not discoverable until a fresh observation is committed.
        self.assertEqual(discover_listeners(state, 10), ())

    def test_valid_registrations_restore_deterministically(self) -> None:
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "z": SnapshotRegistration("z", "holder-z", lease(port=18445, expiry=30), "committed", 9),
                "a": SnapshotRegistration("a", "holder-a", lease(expiry=30), "committed", 9),
                "m": SnapshotRegistration("m", "holder-m", lease(port=18444, expiry=30), "committed", 9),
            },
        )
        processes, listeners = self.live(
            lease(port=18445, expiry=30), lease(expiry=30), lease(port=18444, expiry=30)
        )
        state, result = restore_registrations(snap, processes, listeners, now=10)
        self.assertEqual(result.restored, ("a", "m", "z"))
        self.assertEqual(list(state.reservations.keys()), ["a", "m", "z"])
        self.assertEqual(state.last_now, 10)

    def test_duplicate_listener_claims_remain_undiscoverable(self) -> None:
        # Two holders claim the same endpoint; both appear live.
        first = lease(expiry=30)
        second = lease(expiry=30)
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "b": SnapshotRegistration("b", "holder-b", second, "committed", 9),
                "a": SnapshotRegistration("a", "holder-a", first, "committed", 9),
            },
        )
        processes, listeners = self.live(first, second)
        state, result = restore_registrations(snap, processes, listeners, now=10)
        # Only the lowest lease_id owner is restored.
        self.assertEqual(result.restored, ("a",))
        self.assertEqual(result.quarantined, ("b",))

    def test_distinct_identities_same_endpoint_restore_lowest_lease_id_owner(self) -> None:
        # Two unexpired live leases with distinct process identities but the same
        # loopback host and port must resolve to exactly one deterministic owner:
        # the lowest lease_id.  The other is quarantined and stays undiscoverable.
        first = lease(expiry=30)  # identity tq:build-001:instance-001
        second = lease(expiry=30, instance="instance-002")  # distinct identity
        self.assertNotEqual(_process_identity(first), _process_identity(second))
        self.assertEqual(first.endpoint, second.endpoint)
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "b": SnapshotRegistration("b", "holder-b", second, "committed", 9),
                "a": SnapshotRegistration("a", "holder-a", first, "committed", 9),
            },
        )
        processes, listeners = self.live(first, second)
        state, result = restore_registrations(snap, processes, listeners, now=10)
        self.assertEqual(result.restored, ("a",))
        self.assertEqual(result.quarantined, ("b",))
        self.assertEqual(list(state.reservations.keys()), ["a"])
        # The quarantined owner is never discoverable even after a fresh commit.
        _, committed = commit_listener(
            state, "b", "holder-b", ReadyEvidence("b", 1, 10), 10
        )
        self.assertFalse(committed.reservations.get("b") is not None)
        self.assertEqual(discover_listeners(state, 10), ())

    def test_quarantine_helper_flags_expired_released_and_duplicates(self) -> None:
        snap = RegistrationSnapshot(
            last_now=10,
            registrations={
                "dup": SnapshotRegistration("dup", "holder-b", lease(expiry=30), "committed", 9),
                "expired": SnapshotRegistration("expired", "holder-a", lease(expiry=10), "committed", 9),
                "released": SnapshotRegistration("released", "holder-a", lease(port=18444, expiry=30), "released", 9),
                "a": SnapshotRegistration("a", "holder-a", lease(expiry=30), "committed", 9),
            },
        )
        result = quarantine_registrations(snap, now=10)
        self.assertEqual(result, ("dup", "expired", "released"))


if __name__ == "__main__":
    unittest.main()
