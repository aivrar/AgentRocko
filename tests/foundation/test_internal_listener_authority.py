"""Focused tests for pure internal listener authority transitions."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.contract_spine.ingress import ListenerLease
from agent_rocko.internal_listener_authority import (
    InternalListenerAuthorityState,
    ReadyEvidence,
    commit_listener,
    discover_listeners,
    release_listener,
    renew_listener,
    reserve_listener,
)


def lease(generation: int = 1, port: int = 18443, expiry: int = 20) -> ListenerLease:
    return ListenerLease(1, "tq", "build", "instance", "capability", generation, expiry, {"host": "127.0.0.1", "port": port})


class InternalListenerAuthorityTests(unittest.TestCase):
    def reserve(self, state=None, **kwargs):
        return reserve_listener(state or InternalListenerAuthorityState(), "lease-a", "holder-a", kwargs.get("lease", lease()), kwargs.get("now", 1))

    def test_reservation_is_collision_safe_and_idempotent(self):
        outcome, state = self.reserve()
        self.assertTrue(outcome.accepted)
        repeated, same = self.reserve(state)
        self.assertTrue(repeated.accepted)
        self.assertIs(same, state)
        collision, unchanged = reserve_listener(state, "lease-b", "holder-b", lease(2, 18443), 2)
        self.assertFalse(collision.accepted)
        self.assertEqual(collision.reason, "endpoint_already_reserved")
        self.assertIs(unchanged, state)

    def test_only_holder_controls_renew_commit_and_release(self):
        _, state = self.reserve()
        evidence = ReadyEvidence("lease-a", 1, 2)
        for command, args in (
            (renew_listener, ("lease-a", "intruder", 30, 2)),
            (commit_listener, ("lease-a", "intruder", evidence, 2)),
            (release_listener, ("lease-a", "intruder", 2)),
        ):
            outcome, unchanged = command(state, *args)
            self.assertFalse(outcome.accepted)
            self.assertEqual(outcome.reason, "lease_holder_required")
            self.assertIs(unchanged, state)

    def test_commit_requires_matching_fresh_ready_evidence(self):
        _, state = self.reserve()
        for evidence in (ReadyEvidence("lease-a", 1, 1), ReadyEvidence("lease-a", 2, 2), ReadyEvidence("lease-a", 1, 2, False)):
            outcome, unchanged = commit_listener(state, "lease-a", "holder-a", evidence, 2)
            self.assertFalse(outcome.accepted)
            self.assertIs(unchanged, state)
        outcome, state = commit_listener(state, "lease-a", "holder-a", ReadyEvidence("lease-a", 1, 2), 2)
        self.assertTrue(outcome.accepted)
        self.assertEqual(discover_listeners(state, 2), (lease(),))

    def test_unready_expired_and_released_are_not_discoverable(self):
        _, state = self.reserve()
        self.assertEqual(discover_listeners(state, 1), ())
        _, state = commit_listener(state, "lease-a", "holder-a", ReadyEvidence("lease-a", 1, 2), 2)
        self.assertEqual(discover_listeners(state, 20), ())
        _, state = release_listener(state, "lease-a", "holder-a", 20)
        self.assertEqual(discover_listeners(state, 20), ())

    def test_time_generation_and_repeated_commands_are_controlled(self):
        _, state = self.reserve()
        with self.assertRaisesRegex(ValueError, "move backwards"):
            discover_listeners(state, 0)
        rejected, _ = reserve_listener(state, "lease-b", "holder-b", lease(1, 18444), 2)
        self.assertEqual(rejected.reason, "non_monotonic_generation")
        renewed, state = renew_listener(state, "lease-a", "holder-a", 30, 2)
        self.assertTrue(renewed.accepted)
        repeated, same = renew_listener(state, "lease-a", "holder-a", 30, 2)
        self.assertTrue(repeated.accepted)
        self.assertIs(same, state)
        _, state = release_listener(state, "lease-a", "holder-a", 2)
        repeated, same = release_listener(state, "lease-a", "holder-a", 2)
        self.assertTrue(repeated.accepted)
        self.assertIs(same, state)


if __name__ == "__main__":
    unittest.main()
