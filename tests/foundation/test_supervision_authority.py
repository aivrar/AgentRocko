"""Tests for supervision authority state and transitions."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import TestCase

# Bootstrap path to import agent_rocko from repository root.
REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import (
    CAPSULE_IDENTITY_SCHEMA_VERSION,
    CapsuleIdentity,
    ErrorIdentity,
    EventIdentity,
    LeaseIdentity,
    LifecycleCommand,
    ProcessTarget,
    ReadinessObservation,
    ReceiptIdentity,
)
from agent_rocko.contract_spine import (
    LIFECYCLE_COMMAND_SCHEMA_VERSION,
    PROCESS_TARGET_SCHEMA_VERSION,
    READINESS_OBSERVATION_SCHEMA_VERSION,
)
import agent_rocko.supervision_authority as supervision_authority
from agent_rocko.supervision_authority import (
    SupervisionAuthorityState,
    apply_lifecycle_command,
    from_dict,
    observe_readiness,
    recover_authority_state,
    reconcile_authority_state,
    to_dict,
)

TARGET_ID = "worker-alpha"
SERVICE_ID = "tq"
BUILD_ID = "build-2026"
INSTANCE_ID = "instance-2026"
SESSION_ID = "session-2026"
LEASE_ID = "lease-2026"
JOB_ID = "job-2026"
OPERATION_ID = "operation-2026"
RECEIPT_ID = "receipt-2026"
ERROR_CODE = 404
CONTEXT_ID = "ctx-2026"


def _capsule(instance_suffix: str) -> CapsuleIdentity:
    return CapsuleIdentity(
        schema_version=CAPSULE_IDENTITY_SCHEMA_VERSION,
        service_id=SERVICE_ID,
        build_id=BUILD_ID,
        instance_id=f"{INSTANCE_ID}-{instance_suffix}",
    )


def _target() -> ProcessTarget:
    return ProcessTarget(
        schema_version=PROCESS_TARGET_SCHEMA_VERSION,
        capsule=_capsule(TARGET_ID),
        pid=123,
    )


def _target_key(target: ProcessTarget) -> str:
    return json.dumps(target.as_dict(), sort_keys=True, separators=(",", ":"))


def _lease() -> LeaseIdentity:
    return LeaseIdentity(
        schema_version=1,
        service_id=SERVICE_ID,
        build_id=BUILD_ID,
        instance_id=INSTANCE_ID,
        session_id=SESSION_ID,
        lease_id=LEASE_ID,
    )


def _event() -> EventIdentity:
    return EventIdentity(
        schema_version=1,
        service_id=SERVICE_ID,
        build_id=BUILD_ID,
        instance_id=INSTANCE_ID,
        session_id=SESSION_ID,
        operation_id=OPERATION_ID,
        job_id=JOB_ID,
        event_id="event-2026",
    )


def _receipt() -> ReceiptIdentity:
    return ReceiptIdentity(
        schema_version=1,
        service_id=SERVICE_ID,
        build_id=BUILD_ID,
        instance_id=INSTANCE_ID,
        session_id=SESSION_ID,
        operation_id=OPERATION_ID,
        job_id=JOB_ID,
        receipt_id=RECEIPT_ID,
    )


def _error() -> ErrorIdentity:
    return ErrorIdentity(
        service_id=SERVICE_ID,
        error_code=ERROR_CODE,
        context_id=CONTEXT_ID,
    )


def _lifecycle_command(operation: str, target: ProcessTarget) -> LifecycleCommand:
    return LifecycleCommand(
        schema_version=LIFECYCLE_COMMAND_SCHEMA_VERSION,
        command_id=f"{operation}-{TARGET_ID}",
        operation=operation,
        target=target,
        lease=_lease(),
    )


def _readiness_observation(state: str, target: ProcessTarget) -> ReadinessObservation:
    return ReadinessObservation(
        schema_version=READINESS_OBSERVATION_SCHEMA_VERSION,
        target=target,
        state=state,
        lease=_lease(),
        error=_error(),
        event=_event(),
        receipt=_receipt(),
    )


class TestSupervisionAuthorityContractBackedInputs(TestCase):
    def test_apply_lifecycle_command_accepts_real_contracts(self):
        target = _target()
        command = _lifecycle_command("start", target)

        result = apply_lifecycle_command(SupervisionAuthorityState(), command)

        self.assertTrue(result["ok"])
        state = from_dict(result["state"])
        self.assertIn("starting", state.targets.values())
        self.assertIn("starting", state.readiness_map.values())

    def test_observe_readiness_accepts_real_contracts(self):
        target = _target()
        lifecycle = _lifecycle_command("start", target)
        lifecycle_result = apply_lifecycle_command(SupervisionAuthorityState(), lifecycle)
        self.assertTrue(lifecycle_result["ok"])
        running_state = from_dict(lifecycle_result["state"])

        starting = _readiness_observation("starting", target)
        ready = _readiness_observation("ready", target)

        starting_result = observe_readiness(running_state, starting)
        self.assertTrue(starting_result["ok"])

        ready_state = from_dict(starting_result["state"])
        ready_result = observe_readiness(ready_state, ready)

        self.assertTrue(ready_result["ok"])
        final_state = from_dict(ready_result["state"])
        self.assertEqual("ready", final_state.readiness_map[next(iter(final_state.readiness_map))])


class TestSupervisionAuthorityLifecycleOperationAndReadinessState(TestCase):
    def test_state_roundtrip_preserves_lifecycle_and_readiness_maps(self):
        target_a = _target()
        target_b = ProcessTarget(
            schema_version=PROCESS_TARGET_SCHEMA_VERSION,
            capsule=_capsule("worker-beta"),
            pid=456,
        )
        target_a_key = _target_key(target_a)
        target_b_key = _target_key(target_b)
        initial = SupervisionAuthorityState(
            targets={target_a_key: "starting", target_b_key: "ready"},
            readiness_map={target_a_key: "starting", target_b_key: "degraded"},
            schema_version=LIFECYCLE_COMMAND_SCHEMA_VERSION,
        )
        payload = to_dict(initial)
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        restored = from_dict(json.loads(canonical))

        self.assertEqual("starting", restored.targets[target_a_key])
        self.assertEqual("degraded", restored.readiness_map[target_b_key])
        self.assertEqual(payload, to_dict(restored))

    def test_public_state_api_is_canonical_json_roundtrip(self):
        payload = {"schema_version": 1, "targets": {}, "readiness_map": {}}
        state = from_dict(payload)
        as_json = json.dumps(to_dict(state), sort_keys=True, separators=(",", ":"))
        self.assertEqual(payload, json.loads(as_json))
        self.assertEqual(state, from_dict(json.loads(as_json)))

    def test_state_and_serialized_projections_are_immutable(self):
        key = _target_key(_target())
        source_targets = {key: "starting"}
        source_readiness = {key: "starting"}
        state = SupervisionAuthorityState(source_targets, source_readiness)

        source_targets[key] = "ready"
        source_readiness[key] = "ready"
        self.assertEqual(state.targets[key], "starting")
        self.assertEqual(state.readiness_map[key], "starting")
        with self.assertRaises(TypeError):
            state.targets[key] = "ready"
        with self.assertRaises(TypeError):
            state.readiness_map[key] = "ready"
        with self.assertRaises((AttributeError, TypeError)):
            state.schema_version = 2

        projected = state.to_dict()
        projected["targets"][key] = "ready"
        projected["readiness_map"][key] = "ready"
        self.assertEqual(state.targets[key], "starting")
        self.assertEqual(state.readiness_map[key], "starting")

    def test_public_reconstruction_rejects_missing_unknown_and_invalid_state(self):
        key = _target_key(_target())
        valid = {
            "schema_version": LIFECYCLE_COMMAND_SCHEMA_VERSION,
            "targets": {key: "starting"},
            "readiness_map": {key: "starting"},
        }
        invalid_payloads = (
            {"targets": {}, "readiness_map": {}},
            {**valid, "unexpected": True},
            {**valid, "schema_version": 2},
            {**valid, "targets": {"worker-a": "starting"}, "readiness_map": {"worker-a": "starting"}},
            {**valid, "targets": {key: "invalid"}},
            {**valid, "readiness_map": {}},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                from_dict(payload)


class TestSupervisionAuthorityTransitionRejections(TestCase):
    def test_rejections_are_deterministic_structured_dicts(self):
        target = _target()
        command = LifecycleCommand(
            schema_version=LIFECYCLE_COMMAND_SCHEMA_VERSION,
            command_id="stop-conflict",
            operation="stop",
            target=_target(),
            lease=_lease(),
        )
        command_observation = _readiness_observation("ready", target)

        lifecycle_result = apply_lifecycle_command(SupervisionAuthorityState(), command)
        readiness_result = observe_readiness(SupervisionAuthorityState(), command_observation)

        for result in (lifecycle_result, readiness_result):
            self.assertEqual({"ok": False, "issues": [{"category": result["issues"][0]["category"], "message": result["issues"][0]["message"]}],}, {
                "ok": result["ok"],
                "issues": [{"category": i["category"], "message": i["message"]} for i in result["issues"]],
            },)
            self.assertIn("state", result)
            self.assertEqual(SupervisionAuthorityState(), from_dict(result["state"]))


class TestSupervisionAuthorityIdentityReuse(TestCase):
    def test_reuse_lease_receipt_event_error_identities_in_contracts(self):
        target = _target()
        lease = _lease()
        event = _event()
        receipt = _receipt()
        error = _error()

        command = _lifecycle_command("start", target)
        command_payload = command.as_dict()
        reconstructed_command = LifecycleCommand.from_dict(command_payload)

        readiness = _readiness_observation("ready", target)
        readiness_payload = readiness.as_dict()
        reconstructed_readiness = ReadinessObservation.from_dict(readiness_payload)

        self.assertEqual(lease, reconstructed_command.lease)
        self.assertEqual(lease, reconstructed_readiness.lease)
        self.assertEqual(event, reconstructed_readiness.event)
        self.assertEqual(receipt, reconstructed_readiness.receipt)
        self.assertEqual(error, reconstructed_readiness.error)


class TestSupervisionAuthorityPublicExports(TestCase):
    def test_public_exports_are_present(self):
        for name in (
            "SupervisionAuthorityState",
            "apply_lifecycle_command",
            "observe_readiness",
            "to_dict",
            "from_dict",
            "LIFECYCLE_STATES",
            "READINESS_OBSERVATION_VALUES",
        ):
            self.assertIn(name, supervision_authority.__all__)
            self.assertTrue(hasattr(supervision_authority, name))


class TestSupervisionAuthorityRecovery(TestCase):
    def _persisted_ready(self, target):
        key = json.dumps(target.as_dict(), sort_keys=True, separators=(",", ":"))
        return SupervisionAuthorityState(
            targets={key: "ready"}, readiness_map={key: "ready"}
        ).to_dict()

    def assert_fully_demoted(self, result):
        self.assertTrue(result["ok"])
        self.assertEqual(["degraded"], list(result["state"]["targets"].values()))
        self.assertEqual(["unknown"], list(result["state"]["readiness_map"].values()))

    def test_matching_evidence_recovers_exact_state(self):
        target = _target()
        evidence = _readiness_observation("ready", target).as_dict()
        result = recover_authority_state(self._persisted_ready(target), [evidence])
        self.assertTrue(result["ok"])
        self.assertEqual("ready", next(iter(result["state"]["targets"].values())))
        self.assertEqual("ready", next(iter(result["state"]["readiness_map"].values())))

    def test_timed_wrapper_recovers_exact_state(self):
        target = _target()
        evidence = {
            "observation": _readiness_observation("ready", target).as_dict(),
            "observed_at": 10,
            "max_age": 5,
        }
        result = recover_authority_state(self._persisted_ready(target), [evidence], now=14)
        self.assertTrue(result["ok"])
        self.assertEqual(self._persisted_ready(target), result["state"])

    def test_pid_mismatch_is_not_fuzzy_matched(self):
        target = _target()
        other = ProcessTarget(
            schema_version=target.schema_version, capsule=target.capsule, pid=124
        )
        result = recover_authority_state(
            self._persisted_ready(target), [_readiness_observation("ready", other).as_dict()]
        )
        self.assert_fully_demoted(result)

    def test_mixed_matching_and_unknown_evidence_fails_closed(self):
        target_a = _target()
        target_b = ProcessTarget(
            schema_version=PROCESS_TARGET_SCHEMA_VERSION,
            capsule=_capsule("worker-beta"),
            pid=456,
        )
        target_c = ProcessTarget(
            schema_version=PROCESS_TARGET_SCHEMA_VERSION,
            capsule=_capsule("worker-gamma"),
            pid=789,
        )
        target_a_key = json.dumps(target_a.as_dict(), sort_keys=True, separators=(",", ":"))
        target_b_key = json.dumps(target_b.as_dict(), sort_keys=True, separators=(",", ":"))
        persisted = SupervisionAuthorityState(
            targets={target_a_key: "ready", target_b_key: "ready"},
            readiness_map={target_a_key: "ready", target_b_key: "ready"},
        ).to_dict()

        result = recover_authority_state(
            persisted,
            [
                _readiness_observation("ready", target_a).as_dict(),
                _readiness_observation("ready", target_c).as_dict(),
            ],
        )

        self.assertTrue(result["ok"])
        self.assertEqual(
            {target_a_key: "degraded", target_b_key: "degraded"},
            result["state"]["targets"],
        )
        self.assertEqual(
            {target_a_key: "unknown", target_b_key: "unknown"},
            result["state"]["readiness_map"],
        )

    def test_absent_and_expired_evidence_fail_closed(self):
        target = _target()
        persisted = self._persisted_ready(target)
        absent = recover_authority_state(persisted, [])
        self.assert_fully_demoted(absent)
        expired = {"observation": _readiness_observation("ready", target).as_dict(), "expires_at": 10}
        result = recover_authority_state(persisted, [expired], now=10)
        self.assert_fully_demoted(result)

    def test_malformed_persisted_input_is_rejected(self):
        result = recover_authority_state({"targets": []}, [])
        self.assertFalse(result["ok"])
        self.assertEqual("recovery_rejected", result["issues"][0]["category"])

    def test_malformed_evidence_fails_closed_for_each_persisted_target(self):
        target = _target()
        result = recover_authority_state(self._persisted_ready(target), [{"observation": {}}])
        self.assert_fully_demoted(result)

    def test_evidence_must_justify_persisted_lifecycle_and_readiness(self):
        target = _target()
        key = json.dumps(target.as_dict(), sort_keys=True, separators=(",", ":"))
        evidence = [_readiness_observation("ready", target).as_dict()]
        for lifecycle, readiness in (("degraded", "ready"), ("ready", "degraded")):
            with self.subTest(lifecycle=lifecycle, readiness=readiness):
                persisted = SupervisionAuthorityState(
                    targets={key: lifecycle}, readiness_map={key: readiness}
                ).to_dict()
                self.assert_fully_demoted(recover_authority_state(persisted, evidence))

    def test_mixed_matching_and_contradictory_evidence_is_atomic(self):
        target_a = _target()
        target_b = ProcessTarget(
            schema_version=PROCESS_TARGET_SCHEMA_VERSION,
            capsule=_capsule("worker-beta"),
            pid=456,
        )
        target_a_key = json.dumps(target_a.as_dict(), sort_keys=True, separators=(",", ":"))
        target_b_key = json.dumps(target_b.as_dict(), sort_keys=True, separators=(",", ":"))
        persisted = SupervisionAuthorityState(
            targets={target_a_key: "ready", target_b_key: "ready"},
            readiness_map={target_a_key: "ready", target_b_key: "degraded"},
        ).to_dict()

        result = recover_authority_state(
            persisted,
            [
                _readiness_observation("ready", target_a).as_dict(),
                _readiness_observation("ready", target_b).as_dict(),
            ],
        )

        self.assertTrue(result["ok"])
        self.assertEqual(
            {target_a_key: "degraded", target_b_key: "degraded"},
            result["state"]["targets"],
        )
        self.assertEqual(
            {target_a_key: "unknown", target_b_key: "unknown"},
            result["state"]["readiness_map"],
        )

    def test_recovery_serialization_is_stable_and_alias_matches(self):
        target = _target()
        persisted = self._persisted_ready(target)
        evidence = [_readiness_observation("ready", target).as_dict()]
        first = recover_authority_state(persisted, evidence)
        canonical = json.dumps(first, sort_keys=True, separators=(",", ":"))
        second = reconcile_authority_state(json.loads(json.dumps(persisted)), evidence)
        self.assertEqual(canonical, json.dumps(second, sort_keys=True, separators=(",", ":")))

    def test_stale_evidence_uses_envelope_clock_when_now_is_omitted(self):
        target = _target()
        timed = {
            "observation": _readiness_observation("ready", target).as_dict(),
            "observed_at": 10,
            "max_age": 5,
        }
        result = recover_authority_state(
            self._persisted_ready(target), {"observations": [timed], "now": 15}
        )
        self.assert_fully_demoted(result)

    def test_max_age_and_non_finite_time_values_fail_closed(self):
        target = _target()
        persisted = self._persisted_ready(target)
        observation = _readiness_observation("ready", target).as_dict()
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                result = recover_authority_state(
                    persisted, [{"observation": observation, "observed_at": 1, "max_age": value}], now=2
                )
                self.assert_fully_demoted(result)
                rejected_now = recover_authority_state(persisted, [observation], now=value)
                self.assertFalse(rejected_now["ok"])
