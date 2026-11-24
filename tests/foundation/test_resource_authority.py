"""Unit tests for resource contracts and reservation authority."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko import legacy_api as rocko
from agent_rocko.legacy_api import (
    AdmissionClass,
    AdmissionDecision,
    ResourceAuthorityState,
    ResourceBudget,
    ResourceVector,
    ReservationRecord,
    ReservationRequest,
    validate_resource_vector,
    validate_resource_budget,
    validate_reservation_request,
    validate_reservation_record,
    validate_admission_decision,
    reserve,
    release,
    from_dict,
    to_dict,
)


def _vector(
    *,
    cpu_millicores: int = 0,
    ram_bytes: int = 0,
    process_slots: int = 0,
    io_read_bytes_per_second: int = 0,
    io_write_bytes_per_second: int = 0,
    vram_bytes_by_device: dict[str, int] | None = None,
) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=cpu_millicores,
        ram_bytes=ram_bytes,
        process_slots=process_slots,
        io_read_bytes_per_second=io_read_bytes_per_second,
        io_write_bytes_per_second=io_write_bytes_per_second,
        vram_bytes_by_device=dict(vram_bytes_by_device or {}),
    )


def _request(request_id: str, admission_class: str, vector: ResourceVector) -> ReservationRequest:
    return ReservationRequest(
        request_id=request_id,
        admission_class=AdmissionClass(admission_class),
        requested=vector,
    )


def _state(
    *,
    total: ResourceVector,
    interactive_reserve: ResourceVector | None = None,
    recovery_reserve: ResourceVector | None = None,
) -> ResourceAuthorityState:
    return ResourceAuthorityState(
        budget=ResourceBudget(
            total=total,
            interactive_reserve=interactive_reserve or _vector(),
            recovery_reserve=recovery_reserve or _vector(),
        )
    )


def _reason_code(decision: AdmissionDecision) -> dict:
    return {} if decision.reason is None else json.loads(decision.reason)


class ResourceAuthorityTests(unittest.TestCase):
    maxDiff = None

    def test_public_exports_include_resource_contract_types_and_authority_entry_points(self):
        expected = {
            "ResourceVector",
            "ResourceBudget",
            "AdmissionClass",
            "AdmissionDecision",
            "ReservationRequest",
            "ReservationRecord",
            "ResourceAuthorityState",
            "validate_resource_vector",
            "validate_resource_budget",
            "validate_reservation_request",
            "validate_reservation_record",
            "validate_admission_decision",
            "reserve",
            "release",
            "from_dict",
            "to_dict",
        }
        for name in sorted(expected):
            self.assertIn(name, dir(rocko))

    def test_canonical_contract_payload_roundtrips(self):
        vector_payload = {
            "cpu_millicores": 1500,
            "ram_bytes": 2_000_000,
            "process_slots": 4,
            "io_read_bytes_per_second": 64_000,
            "io_write_bytes_per_second": 32_000,
            "vram_bytes_by_device": {
                "cuda0": 16_000_000,
                "cuda1": 8_000_000,
            },
            "network_receive_bytes_per_second": 0,
            "network_send_bytes_per_second": 0,
            "provider_slots_by_provider": {},
        }
        vector = _vector(
            cpu_millicores=1500,
            ram_bytes=2_000_000,
            process_slots=4,
            io_read_bytes_per_second=64_000,
            io_write_bytes_per_second=32_000,
            vram_bytes_by_device={"cuda0": 16_000_000, "cuda1": 8_000_000},
        )
        self.assertEqual(vector.as_dict(), vector_payload)
        expected_vector_json = json.dumps(
            vector_payload,
            sort_keys=False,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        self.assertEqual(vector.to_json(), expected_vector_json)
        self.assertEqual(
            ResourceVector.from_dict(copy.deepcopy(vector_payload)).to_json(),
            expected_vector_json,
        )
        self.assertEqual(
            ResourceVector.from_json(expected_vector_json).as_dict(),
            vector_payload,
        )
        self.assertEqual(validate_resource_vector(copy.deepcopy(vector_payload)), ())

        budget = ResourceBudget(
            total=_vector(cpu_millicores=1500, ram_bytes=2_000_000),
            interactive_reserve=_vector(cpu_millicores=256),
            recovery_reserve=_vector(cpu_millicores=128),
        )
        budget_payload = budget.as_dict()
        budget_json = json.dumps(
            budget_payload, sort_keys=False, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        self.assertEqual(budget.to_json(), budget_json)
        self.assertEqual(ResourceBudget.from_json(budget_json).as_dict(), budget_payload)
        self.assertEqual(validate_resource_budget(budget_payload), ())

        request_payload = {
            "request_id": "request-001",
            "admission_class": {"name": "batch"},
            "requested": vector_payload,
        }
        request = ReservationRequest.from_dict(copy.deepcopy(request_payload))
        expected_request_json = json.dumps(
            request_payload, sort_keys=False, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        self.assertEqual(request.as_dict(), request_payload)
        self.assertEqual(request.to_json(), expected_request_json)
        self.assertEqual(
            ReservationRequest.from_json(expected_request_json).as_dict(),
            request_payload,
        )
        self.assertEqual(validate_reservation_request(copy.deepcopy(request_payload)), ())

        record_payload = {
            "record_id": "record-001",
            "request_id": "request-001",
            "admission_class": {"name": "batch"},
            "reserved": vector_payload,
        }
        record = ReservationRecord.from_dict(copy.deepcopy(record_payload))
        self.assertEqual(record.as_dict(), record_payload)
        self.assertEqual(validate_reservation_record(record_payload), ())

        decision = AdmissionDecision(
            request_id="request-001",
            admission_class=AdmissionClass("batch"),
            admitted=False,
            reason=json.dumps({"code": "rejected"}, sort_keys=True, separators=(",", ":")),
            record=record,
        )
        self.assertEqual(validate_admission_decision(decision.as_dict()), ())

    def test_resource_vector_validation_rejects_unknown_and_invalid_values(self):
        base_payload = {
            "cpu_millicores": 1,
            "ram_bytes": 2,
            "process_slots": 3,
            "io_read_bytes_per_second": 4,
            "io_write_bytes_per_second": 5,
            "vram_bytes_by_device": {"gpu0": 10},
            "network_receive_bytes_per_second": 0,
            "network_send_bytes_per_second": 0,
            "provider_slots_by_provider": {},
        }
        unknown = dict(base_payload)
        unknown["unexpected"] = 1
        self.assertIn("$.unexpected: unexpected field", validate_resource_vector(unknown))

        boolean = dict(base_payload)
        boolean["ram_bytes"] = True
        self.assertIn(
            "$.ram_bytes: must be a non-negative integer",
            validate_resource_vector(boolean),
        )

        floating = dict(base_payload)
        floating["ram_bytes"] = 2.5
        self.assertIn(
            "$.ram_bytes: must be a non-negative integer",
            validate_resource_vector(floating),
        )

        negative = dict(base_payload)
        negative["process_slots"] = -1
        self.assertIn(
            "$.process_slots: must be greater than or equal to 0",
            validate_resource_vector(negative),
        )

        empty_device = dict(base_payload)
        empty_device["vram_bytes_by_device"] = {"": 1}
        self.assertIn(
            "$.vram_bytes_by_device: device identifiers must be non-empty strings",
            validate_resource_vector(empty_device),
        )

    def test_resource_budget_validation_rejects_reserve_violations(self):
        payload = {
            "total": {
                "cpu_millicores": 10,
                "ram_bytes": 100,
                "process_slots": 10,
                "io_read_bytes_per_second": 1000,
                "io_write_bytes_per_second": 1000,
                "vram_bytes_by_device": {"gpu0": 12},
                "network_receive_bytes_per_second": 1000,
                "network_send_bytes_per_second": 1000,
                "provider_slots_by_provider": {"provider-a": 4},
            },
            "interactive_reserve": {
                "cpu_millicores": 6,
                "ram_bytes": 40,
                "process_slots": 4,
                "io_read_bytes_per_second": 500,
                "io_write_bytes_per_second": 300,
                "vram_bytes_by_device": {"gpu0": 7},
                "network_receive_bytes_per_second": 500,
                "network_send_bytes_per_second": 500,
                "provider_slots_by_provider": {"provider-a": 2},
            },
            "recovery_reserve": {
                "cpu_millicores": 5,
                "ram_bytes": 20,
                "process_slots": 3,
                "io_read_bytes_per_second": 600,
                "io_write_bytes_per_second": 300,
                "vram_bytes_by_device": {"gpu0": 7, "gpu1": 1},
                "network_receive_bytes_per_second": 600,
                "network_send_bytes_per_second": 600,
                "provider_slots_by_provider": {"provider-a": 3},
            },
        }
        issues = validate_resource_budget(payload)
        self.assertIn(
            "$.cpu_millicores: interactive_reserve plus recovery_reserve must not exceed total",
            issues,
        )
        self.assertIn(
            "$.vram_bytes_by_device:['gpu0']: interactive_reserve plus recovery_reserve must not exceed total",
            issues,
        )
        self.assertIn(
            "$.recovery_reserve.vram_bytes_by_device: unknown device 'gpu1'",
            issues,
        )

    # ------------------------------------------------------------------
    # MISSING assessment cases
    # ------------------------------------------------------------------

    def test_observed_only_pressure_no_reservations_or_leases(self):
        """Observed-only pressure: caller-supplied observations create headroom/pressure
        even when there are no reservations or leases."""
        from agent_rocko.legacy_api import ResourceLeaseAuthorityState, ResourceObservation, assess

        state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        observed = _vector(cpu_millicores=30, ram_bytes=20)
        observation = ResourceObservation(
            observation_id="obs-1",
            observation_time="2020-01-01T00:00:00Z",
            sequence_number=1,
            caller_provenance="unit-test",
            resources_observed=observed,
        )
        assessment = assess(
            observation,
            state.budget,
            state,
            ResourceLeaseAuthorityState(),
        )
        # No reservations/leases: committed reserved usage is zero; observed is sole contributor.
        self.assertEqual(assessment.committed_reserved_usage, _vector())
        self.assertEqual(assessment.effective_usage, observed)
        self.assertEqual(
            assessment.headroom,
            _vector(cpu_millicores=70, ram_bytes=80),
        )

    def test_inconsistent_linkage_diagnostics(self):
        """Deterministic outcome when reservation/lease cross-state linkage is
        inconsistent (e.g. a lease references a record_id that does not exist)."""
        from agent_rocko.legacy_api import (
            ReservationRecord,
            ResourceLeaseAuthorityState,
            ResourceObservation,
            assess,
            issue_lease,
        )

        state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        # A lease pointing at a nonexistent reservation record.
        orphan_record = ReservationRecord(
            record_id="nonexistent-record",
            request_id="request-nonexistent",
            admission_class=rocko.AdmissionClass("batch"),
            reserved=_vector(),
        )
        _outcome, lease_state = issue_lease(
            ResourceLeaseAuthorityState(),
            orphan_record,
            "lease-orphan",
            {
                "observation": "dependency_ready",
                "input": {
                    "reservation_record_id": orphan_record.record_id,
                    "reservation_request_id": orphan_record.request_id,
                    "lease_id": "lease-orphan",
                },
                "expiry": 1,
            },
        )
        self.assertEqual(_outcome.outcome, "completed")
        pressure = assess(
            ResourceObservation(
                observation_id="obs-1",
                observation_time="2020-01-01T00:00:00Z",
                sequence_number=1,
                caller_provenance="unit-test",
                resources_observed=_vector(),
            ),
            state.budget,
            state,
            lease_state,
        )
        # Diagnostic should flag the inconsistent linkage deterministically.
        diagnostics = pressure.diagnostics["lease_reservation_linkage_diagnostics"]
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["lease_id"], "lease-orphan")
        self.assertEqual(diagnostics[0]["reservation_id"], "nonexistent-record")
        self.assertEqual(diagnostics[0]["code"], "unknown_reservation_linkage")

    def test_zero_ceilings_budgets_and_ceilings(self):
        """Budgets/ceilings with zero values must be handled without error."""
        from agent_rocko.legacy_api import ResourceLeaseAuthorityState, ResourceObservation, assess

        state = _state(
            total=_vector(cpu_millicores=0, ram_bytes=0),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        observed = _vector()
        observation = ResourceObservation(
            observation_id="obs-zero",
            observation_time="2020-01-01T00:00:00Z",
            sequence_number=0,
            caller_provenance="unit-test",
            resources_observed=observed,
        )
        assessment = assess(
            observation,
            state.budget,
            state,
            ResourceLeaseAuthorityState(),
        )
        # Zero ceilings clamp deterministically: no committed usage, no headroom.
        self.assertEqual(assessment.committed_reserved_usage, _vector())
        self.assertEqual(assessment.effective_usage, observed)
        self.assertEqual(assessment.headroom, _vector())

    # ------------------------------------------------------------------
    # PARTIAL cases made explicit
    # ------------------------------------------------------------------

    def test_mapping_isolation_for_observation_assessment_inputs(self):
        """Copy isolation: caller mappings passed to the assessor must not be able to
        mutate stored/returned contract state."""
        from agent_rocko.legacy_api import ResourceLeaseAuthorityState, ResourceObservation, assess

        state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        observed_dict = {"cpu_millicores": 10, "ram_bytes": 5}
        observations = [
            ResourceObservation(
                observation_id="obs-1",
                observation_time="2020-01-01T00:00:00Z",
                sequence_number=1,
                caller_provenance="unit-test",
                resources_observed=_vector(**observed_dict),
            ),
        ]
        assessment = assess(
            observations[0],
            state.budget,
            state,
            ResourceLeaseAuthorityState(),
        )
        # Mutate the original dict after the call.
        observed_dict["cpu_millicores"] = 999
        observed_dict["ram_bytes"] = 888
        # Pressure must reflect the original values, not the mutated ones.
        self.assertEqual(assessment.effective_usage.cpu_millicores, 10)
        self.assertEqual(assessment.effective_usage.ram_bytes, 5)

    def test_explicit_idle_no_pressure_baseline(self):
        """Explicit idle/no-pressure baseline: an empty observation set yields a clean
        idle assessment, not just an implicit base_state artifact."""
        from agent_rocko.legacy_api import ResourceLeaseAuthorityState, ResourceObservation, assess

        state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        observation = ResourceObservation(
            observation_id="obs-idle",
            observation_time="2020-01-01T00:00:00Z",
            sequence_number=1,
            caller_provenance="unit-test",
            resources_observed=_vector(),
        )
        assessment = assess(
            observation,
            state.budget,
            state,
            ResourceLeaseAuthorityState(),
        )
        self.assertEqual(assessment.committed_reserved_usage, _vector())
        self.assertEqual(assessment.effective_usage, _vector())
        self.assertEqual(assessment.headroom, _vector(cpu_millicores=100, ram_bytes=100))

    def test_active_lease_linkage_without_double_counting(self):
        """A reservation consumed by an active lease must not be counted twice in
        pressure: lease-linked reservation pressure should be merged, not summed."""
        from agent_rocko.legacy_api import (
            ResourceLeaseAuthorityState,
            assess,
            issue_lease,
            reserve,
            ResourceObservation,
        )

        state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        # Reserve some budget.
        decision, state_after_reserve = reserve(
            state,
            _request("res-1", "batch", _vector(cpu_millicores=20, ram_bytes=10)),
        )
        self.assertTrue(decision.admitted)
        # Create a lease that links to that reservation.
        issue_outcome, lease_state = issue_lease(
            ResourceLeaseAuthorityState(),
            decision.record,
            "lease-active",
            {
                "observation": "dependency_ready",
                "input": {
                    "reservation_record_id": decision.record.record_id,
                    "reservation_request_id": decision.record.request_id,
                    "lease_id": "lease-active",
                },
                "expiry": 1,
            },
        )
        self.assertEqual(issue_outcome.outcome, "completed")
        pressure = assess(
            ResourceObservation(
                observation_id="obs-1",
                observation_time="2020-01-01T00:00:00Z",
                sequence_number=1,
                caller_provenance="unit-test",
                resources_observed=_vector(),
            ),
            state_after_reserve.budget,
            state_after_reserve,
            lease_state,
        )
        # Reservation pressure should be exactly the reservation amount, not doubled.
        self.assertEqual(pressure.committed_reserved_usage.cpu_millicores, 20)
        self.assertEqual(pressure.committed_reserved_usage.ram_bytes, 10)
        # Available should reflect reservation once.
        self.assertEqual(pressure.headroom.cpu_millicores, 80)
        self.assertEqual(pressure.headroom.ram_bytes, 90)

    def test_terminal_lease_behavior_expired_released_revoked(self):
        """Named terminal-lease handling: expired/released/revoked/terminal leases must
        not keep reservation pressure the way an active lease does."""
        from agent_rocko.legacy_api import (
            ResourceLeaseAuthorityState,
            assess,
            reserve,
            release,
            issue_lease,
            revoke_lease,
            ResourceObservation,
        )

        state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        decision, state_after_reserve = reserve(
            state,
            _request("res-1", "batch", _vector(cpu_millicores=20, ram_bytes=10)),
        )
        self.assertTrue(decision.admitted)

        issue_outcome, lease_state = issue_lease(
            ResourceLeaseAuthorityState(),
            decision.record,
            "lease-active",
            {
                "observation": "dependency_ready",
                "input": {
                    "reservation_record_id": decision.record.record_id,
                    "reservation_request_id": decision.record.request_id,
                    "lease_id": "lease-active",
                },
                "expiry": 1,
            },
        )
        self.assertEqual(issue_outcome.outcome, "completed")
        observations = [
            ResourceObservation(
                observation_id="obs-1",
                observation_time="2020-01-01T00:00:00Z",
                sequence_number=1,
                caller_provenance="unit-test",
                resources_observed=_vector(),
            ),
        ]
        pressure_active = assess(
            observations[0],
            state_after_reserve.budget,
            state_after_reserve,
            lease_state,
        )
        self.assertEqual(pressure_active.committed_reserved_usage.cpu_millicores, 20)
        self.assertEqual(pressure_active.headroom.cpu_millicores, 80)

        revoke_outcome, terminal_lease_state = revoke_lease(
            lease_state,
            "lease-active",
            {
                "attributed_to": "unit-test",
                "attribution_id": "terminal-test",
                "reason": "lease_end",
                "method": "manual",
                "details": {"reason": "terminal"},
            },
            {
                "observation": "release_confirmed",
                "input": {
                    "reservation_record_id": decision.record.record_id,
                    "reservation_request_id": decision.record.request_id,
                    "lease_id": "lease-active",
                },
                "expiry": 1,
            },
        )
        self.assertEqual(revoke_outcome.outcome, "completed")

        blocked_release, unchanged_state = release(
            state_after_reserve, "res-1", lease_state
        )
        self.assertFalse(blocked_release.admitted)
        self.assertEqual(_reason_code(blocked_release)["code"], "active_lease_exists")
        self.assertEqual(unchanged_state, state_after_reserve)

        release_decision, state_after_release = release(
            state_after_reserve, "res-1", terminal_lease_state
        )
        self.assertTrue(release_decision.admitted)

        # Terminal lease (record no longer exists) should not keep reservation pressure.
        pressure_terminal = assess(
            observations[0],
            state_after_release.budget,
            state_after_release,
            terminal_lease_state,
        )
        self.assertEqual(pressure_terminal.committed_reserved_usage.cpu_millicores, 0)
        self.assertEqual(pressure_terminal.headroom.cpu_millicores, 100)
    def test_reserve_scalar_dimension_boundaries(self):
        total = _vector(
            cpu_millicores=12,
            ram_bytes=34,
            process_slots=56,
            io_read_bytes_per_second=78,
            io_write_bytes_per_second=90,
        )
        state = _state(total=total)

        dimensions = {
            "cpu_millicores": total.cpu_millicores,
            "ram_bytes": total.ram_bytes,
            "process_slots": total.process_slots,
            "io_read_bytes_per_second": total.io_read_bytes_per_second,
            "io_write_bytes_per_second": total.io_write_bytes_per_second,
        }
        for field, limit in dimensions.items():
            with self.subTest(field=field):
                exact_request = _vector(**{field: limit})
                ok_decision, ok_state = reserve(
                    state,
                    _request(f"{field}-exact", "batch", exact_request),
                )
                self.assertTrue(ok_decision.admitted)
                self.assertNotIn("reason", ok_decision.as_dict())

                overflow_request = _vector(**{field: limit + 1})
                over_decision, next_state = reserve(
                    state,
                    _request(f"{field}-overflow", "batch", overflow_request),
                )
                self.assertFalse(over_decision.admitted)
                self.assertEqual(next_state, state)

                reasons = _reason_code(over_decision)
                self.assertEqual(reasons.get("code"), "insufficient_resources")
                self.assertIn(f"{field}: requested={limit + 1}, available={limit}", reasons["shortfalls"])

    def test_reserve_vram_boundaries_are_per_device(self):
        total = _vector(
            vram_bytes_by_device={"a100": 64, "h100": 32},
            cpu_millicores=50,
        )
        state = _state(
            total=total,
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )

        exact = _vector(
            cpu_millicores=0,
            vram_bytes_by_device={"a100": 64, "h100": 32},
        )
        exact_decision, _ = reserve(state, _request("vram-exact", "batch", exact))
        self.assertTrue(exact_decision.admitted)

        overflow = _vector(
            cpu_millicores=0,
            vram_bytes_by_device={"a100": 65, "h100": 32},
        )
        overflow_decision, overflow_state = reserve(
            state,
            _request("vram-overflow", "batch", overflow),
        )
        self.assertFalse(overflow_decision.admitted)
        self.assertEqual(overflow_state, state)
        overflow_reasons = _reason_code(overflow_decision)
        self.assertEqual(overflow_reasons["code"], "insufficient_resources")
        self.assertIn("vram['a100']: requested=65, available=64", overflow_reasons["shortfalls"])

        aggregate_fit_named_fail = _vector(
            cpu_millicores=0,
            vram_bytes_by_device={"a100": 63, "h100": 33},
        )
        aggregate_fail_decision, aggregate_fail_state = reserve(
            state,
            _request("vram-aggregate-fit-device-fail", "batch", aggregate_fit_named_fail),
        )
        self.assertFalse(aggregate_fail_decision.admitted)
        self.assertEqual(aggregate_fail_state, state)
        aggregate_reasons = _reason_code(aggregate_fail_decision)
        self.assertEqual(aggregate_reasons["code"], "insufficient_resources")
        self.assertIn(
            "vram['h100']: requested=33, available=32",
            aggregate_reasons["shortfalls"],
        )

    def test_reserve_rejects_unknown_vram_devices(self):
        budget = ResourceBudget(
            total=_vector(vram_bytes_by_device={"a100": 16}),
            interactive_reserve=_vector(),
            recovery_reserve=_vector(),
        )
        state = ResourceAuthorityState(budget=budget)
        bad_request = _request(
            "unknown-device",
            "batch",
            _vector(vram_bytes_by_device={"missing": 1}),
        )
        decision, next_state = reserve(state, bad_request)
        self.assertFalse(decision.admitted)
        self.assertEqual(next_state, state)
        self.assertEqual(_reason_code(decision)["code"], "unknown_vram_device")
        self.assertEqual(_reason_code(decision)["unknown_devices"], ["missing"])

    def test_guaranteed_room_holds_when_batch_is_full(self):
        budget = ResourceBudget(
            total=_vector(cpu_millicores=100, ram_bytes=100, process_slots=100),
            interactive_reserve=_vector(cpu_millicores=4, ram_bytes=4, process_slots=4),
            recovery_reserve=_vector(cpu_millicores=3, ram_bytes=3, process_slots=3),
        )
        state = ResourceAuthorityState(budget=budget)
        batch_full_decision, state_after_batch = reserve(
            state,
            _request(
                "batch-full",
                "batch",
                _vector(cpu_millicores=100 - 4 - 3, ram_bytes=0, process_slots=0),
            ),
        )
        self.assertTrue(batch_full_decision.admitted)

        self.assertEqual(len(state_after_batch.reservations), 1)

        batch_full = state_after_batch
        decision_interactive, state_after_interactive = reserve(
            batch_full,
            _request("interactive-ok", "interactive", _vector(cpu_millicores=4)),
        )
        self.assertTrue(decision_interactive.admitted)

        decision_recovery, state_after_recovery = reserve(
            state_after_interactive,
            _request("recovery-ok", "recovery", _vector(cpu_millicores=3)),
        )
        self.assertTrue(decision_recovery.admitted)

        over_interactive, over_interactive_state = reserve(
            state_after_recovery,
            _request("interactive-over", "interactive", _vector(cpu_millicores=1)),
        )
        self.assertFalse(over_interactive.admitted)
        self.assertEqual(_reason_code(over_interactive)["code"], "insufficient_resources")
        self.assertEqual(over_interactive_state, state_after_recovery)

        over_recovery, over_recovery_state = reserve(
            state_after_recovery,
            _request("recovery-over", "recovery", _vector(cpu_millicores=1)),
        )
        self.assertFalse(over_recovery.admitted)
        self.assertEqual(_reason_code(over_recovery)["code"], "insufficient_resources")
        self.assertEqual(over_recovery_state, state_after_recovery)

        over_batch, over_batch_state = reserve(
            state_after_recovery,
            _request("batch-over", "batch", _vector(cpu_millicores=1)),
        )
        self.assertFalse(over_batch.admitted)
        self.assertEqual(_reason_code(over_batch)["code"], "insufficient_resources")
        self.assertEqual(over_batch_state, state_after_recovery)

    def test_multi_dimension_and_multi_device_reservations_fail_atomically(self):
        base_state = _state(
            total=_vector(
                cpu_millicores=10,
                ram_bytes=10,
                process_slots=10,
                io_read_bytes_per_second=10,
                io_write_bytes_per_second=10,
                vram_bytes_by_device={"gpu0": 1, "gpu1": 1},
            )
        )
        over_request = _request(
            "multi-fail",
            "batch",
            _vector(
                cpu_millicores=12,
                ram_bytes=11,
                process_slots=10,
                io_read_bytes_per_second=11,
                io_write_bytes_per_second=11,
                vram_bytes_by_device={"gpu0": 2, "gpu1": 3},
            ),
        )
        decision, next_state = reserve(base_state, over_request)
        self.assertFalse(decision.admitted)
        self.assertEqual(_reason_code(decision)["code"], "insufficient_resources")
        shortfalls = _reason_code(decision)["shortfalls"]
        self.assertEqual(len(shortfalls), 6)
        self.assertIn(
            "cpu_millicores: requested=12, available=10",
            shortfalls,
        )
        self.assertIn(
            "vram['gpu1']: requested=3, available=1",
            shortfalls,
        )
        self.assertEqual(next_state, base_state)

    def test_reservation_duplicate_ids_and_release_semantics(self):
        base_state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100, process_slots=100),
        )
        request = _request("existing", "batch", _vector(cpu_millicores=1))
        first_decision, state_after_first = reserve(base_state, request)
        self.assertTrue(first_decision.admitted)

        duplicate_decision, state_after_duplicate = reserve(
            state_after_first,
            _request("existing", "batch", _vector(cpu_millicores=2)),
        )
        self.assertFalse(duplicate_decision.admitted)
        self.assertEqual(_reason_code(duplicate_decision)["code"], "duplicate_request_id")
        self.assertEqual(state_after_duplicate, state_after_first)

        release_decision, released_state = release(
            state_after_first, "existing", rocko.ResourceLeaseAuthorityState()
        )
        self.assertTrue(release_decision.admitted)
        self.assertEqual(
            released_state,
            _state(total=_vector(cpu_millicores=100, ram_bytes=100, process_slots=100)),
        )

        unknown_release, unchanged_state = release(
            state_after_first, "missing", rocko.ResourceLeaseAuthorityState()
        )
        self.assertFalse(unknown_release.admitted)
        self.assertEqual(_reason_code(unknown_release)["code"], "unknown_reservation_id")
        self.assertEqual(unchanged_state, state_after_first)

    def test_engine_behaviour_is_deterministic_for_repeated_inputs(self):
        base_state = _state(
            total=_vector(cpu_millicores=100, ram_bytes=100, process_slots=100),
        )
        base_state_dict = to_dict(base_state)
        decision_a, state_a = reserve(
            from_dict(base_state_dict),
            _request("det-a", "batch", _vector(cpu_millicores=1)),
        )
        decision_b, state_b = reserve(
            from_dict(base_state_dict),
            _request("det-b", "batch", _vector(cpu_millicores=1)),
        )
        self.assertTrue(decision_a.admitted)
        self.assertTrue(decision_b.admitted)
        self.assertEqual(decision_a.record.reserved, decision_b.record.reserved)
        self.assertEqual(state_a.budget, state_b.budget)
        self.assertEqual(
            to_dict(state_a)["budget"],
            to_dict(state_b)["budget"],
        )
