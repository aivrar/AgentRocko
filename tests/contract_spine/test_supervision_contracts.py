"""Unit tests for :mod:`agent_rocko.contract_spine` supervision contracts."""

from __future__ import annotations

import json
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko import legacy_api as agent_rocko
import agent_rocko.contract_spine as contract_spine

from agent_rocko.legacy_api import (
    LIFECYCLE_COMMAND_SCHEMA_VERSION,
    LIFECYCLE_OPERATIONS,
    LifecycleCommand,
    PROCESS_TARGET_SCHEMA_VERSION,
    ProcessTarget,
    READINESS_OBSERVATION_SCHEMA_VERSION,
    READINESS_STATES,
    ReadinessObservation,
    LEASE_IDENTITY_SCHEMA_VERSION,
    validate_lifecycle_command,
    validate_process_target,
    validate_readiness_observation,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    CAPSULE_IDENTITY_SCHEMA_VERSION,
    CapsuleIdentity,
    ErrorIdentity,
    EventIdentity,
    LeaseIdentity,
    ReceiptIdentity,
    validate_capsule_identity,
    validate_error_identity,
    validate_event_identity,
    validate_lease_identity,
    validate_receipt_identity,
    validate_lifecycle_command as contract_validate_lifecycle_command,
    validate_process_target as contract_validate_process_target,
    validate_readiness_observation as contract_validate_readiness_observation,
)


PROCESS_TARGET_SCHEMA_PATH = (
    REPO_ROOT / "contracts" / "spine" / "process-target.schema.json"
)
LIFECYCLE_COMMAND_SCHEMA_PATH = (
    REPO_ROOT / "contracts" / "spine" / "lifecycle-command.schema.json"
)
READINESS_OBSERVATION_SCHEMA_PATH = (
    REPO_ROOT / "contracts" / "spine" / "readiness-observation.schema.json"
)
SCHEMA_ROOT = REPO_ROOT / "contracts" / "spine"

VALID_CAPSULE_IDENTITY = {
    "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
}
VALID_LEASE_IDENTITY = {
    "schema_version": LEASE_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "lease_id": "lease-001",
}
VALID_ERROR_IDENTITY = {
    "service_id": "tq",
    "error_code": 404,
    "context_id": "ctx-404",
}
VALID_EVENT_IDENTITY = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "job_id": "job-001",
    "event_id": "event-001",
}
VALID_RECEIPT_IDENTITY = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "job_id": "job-001",
    "receipt_id": "receipt-001",
}
VALID_PROCESS_TARGET = {
    "schema_version": PROCESS_TARGET_SCHEMA_VERSION,
    "capsule": VALID_CAPSULE_IDENTITY,
    "pid": 4096,
}
VALID_PROCESS_TARGET_INSTANCE = ProcessTarget(
    schema_version=PROCESS_TARGET_SCHEMA_VERSION,
    capsule=CapsuleIdentity(**VALID_CAPSULE_IDENTITY),
    pid=VALID_PROCESS_TARGET["pid"],
)
VALID_LIFECYCLE_COMMAND = {
    "schema_version": LIFECYCLE_COMMAND_SCHEMA_VERSION,
    "command_id": "command-001",
    "operation": "start",
    "target": VALID_PROCESS_TARGET,
    "lease": VALID_LEASE_IDENTITY,
}
VALID_READINESS_OBSERVATION = {
    "schema_version": READINESS_OBSERVATION_SCHEMA_VERSION,
    "target": VALID_PROCESS_TARGET,
    "state": "ready",
    "lease": VALID_LEASE_IDENTITY,
    "error": VALID_ERROR_IDENTITY,
    "event": VALID_EVENT_IDENTITY,
    "receipt": VALID_RECEIPT_IDENTITY,
}


def _load_schema(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_uri(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _build_schema_registry() -> Registry:
    resources = (
        (
            _schema_uri(schema_path),
            Resource.from_contents(
                _load_schema(schema_path),
                default_specification=DRAFT202012,
            ),
        )
        for schema_path in SCHEMA_ROOT.glob("*.schema.json")
    )
    return Registry().with_resources(resources)


_SCHEMA_REGISTRY = _build_schema_registry()


def _schema_with_id(schema: dict, path: Path) -> dict:
    copied = dict(schema)
    copied.setdefault("$id", _schema_uri(path))
    return copied


def _schema_validator(schema: dict, path: Path) -> Draft202012Validator:
    return Draft202012Validator(_schema_with_id(schema, path), registry=_SCHEMA_REGISTRY)


def _schema_rejects(schema: dict, path: Path, value: object) -> bool:
    return not _schema_validator(schema, path).is_valid(value)


class SupervisionContractTests(unittest.TestCase):
    maxDiff = None

    def test_process_target_schema_invariants_and_nested_ref(self) -> None:
        schema = _load_schema(PROCESS_TARGET_SCHEMA_PATH)
        Draft202012Validator.check_schema(_schema_with_id(schema, PROCESS_TARGET_SCHEMA_PATH))

        self.assertEqual(
            schema["required"],
            ["schema_version", "capsule", "pid"],
        )
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["schema_version"]["type"], "integer")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(schema["properties"]["pid"]["type"], "integer")
        self.assertEqual(schema["properties"]["pid"]["minimum"], 1)
        self.assertEqual(
            schema["properties"]["capsule"]["$ref"],
            "capsule-identity.schema.json",
        )

        self.assertTrue(_schema_validator(schema, PROCESS_TARGET_SCHEMA_PATH).is_valid(VALID_PROCESS_TARGET))
        self.assertEqual(validate_process_target(VALID_PROCESS_TARGET), ())

    def test_process_target_schema_and_validator_parity(self) -> None:
        schema = _load_schema(PROCESS_TARGET_SCHEMA_PATH)
        cases = (
            ("accepted integer", dict(VALID_PROCESS_TARGET), True),
            ("accepted float", {**VALID_PROCESS_TARGET, "schema_version": 1.0}, True),
            ("rejected bool schema_version", {**VALID_PROCESS_TARGET, "schema_version": True}, False),
            ("rejected unsupported version", {**VALID_PROCESS_TARGET, "schema_version": 2}, False),
            (
                "rejected schema_version missing",
                {k: v for k, v in VALID_PROCESS_TARGET.items() if k != "schema_version"},
                False,
            ),
            (
                "rejected missing target",
                {k: v for k, v in VALID_PROCESS_TARGET.items() if k != "capsule"},
                False,
            ),
            (
                "rejected missing pid",
                {k: v for k, v in VALID_PROCESS_TARGET.items() if k != "pid"},
                False,
            ),
            (
                "rejected unknown field",
                {**VALID_PROCESS_TARGET, "unexpected": "bad"},
                False,
            ),
            (
                "rejected empty nested field",
                {
                    "schema_version": 1,
                    "capsule": {
                        "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
                        "service_id": "tq",
                        "build_id": "",
                        "instance_id": "instance-001",
                    },
                    "pid": 1,
                },
                False,
            ),
            (
                "rejected typo in enum-bearing nested identity",
                {
                    "schema_version": 1,
                    "capsule": {
                        "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
                        "service_id": "invalid",
                        "build_id": "build-001",
                        "instance_id": "instance-001",
                    },
                    "pid": 1,
                },
                False,
            ),
        )
        for label, payload, expected in cases:
            with self.subTest(label=label):
                runtime_valid = validate_process_target(payload) == ()
                schema_valid = not _schema_rejects(schema, PROCESS_TARGET_SCHEMA_PATH, payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_process_target_rejects_required_and_specific_validation_errors(self) -> None:
        for field in ("schema_version", "capsule", "pid"):
            payload = dict(VALID_PROCESS_TARGET)
            payload.pop(field)
            self.assertEqual(
                validate_process_target(payload),
                (f"$.{field}: is required",),
            )
            self.assertTrue(
                _schema_rejects(
                    _load_schema(PROCESS_TARGET_SCHEMA_PATH),
                    PROCESS_TARGET_SCHEMA_PATH,
                    payload,
                ),
            )

        unknown = {**VALID_PROCESS_TARGET, "unexpected": "unexpected"}
        self.assertEqual(
            validate_process_target(unknown),
            ("$.unexpected: unexpected field",),
        )

        mistyped = dict(VALID_PROCESS_TARGET, pid="4k96")
        self.assertEqual(
            validate_process_target(mistyped),
            ("$.pid: must be an integer",),
        )

        empty = {
            "schema_version": 1,
            "capsule": {
                "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
                "service_id": "tq",
                "build_id": "",
                "instance_id": "instance-001",
            },
            "pid": 10,
        }
        self.assertEqual(
            validate_process_target(empty),
            ("$.capsule.build_id: must be a nonempty string",),
        )

        unsupported = dict(VALID_PROCESS_TARGET, schema_version=2)
        self.assertEqual(
            validate_process_target(unsupported),
            ("$.schema_version: expected 1, got 2",),
        )

        invalid_enum = {
            "schema_version": 1,
            "capsule": {
                "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
                "service_id": "invalid",
                "build_id": "build-001",
                "instance_id": "instance-001",
            },
            "pid": 10,
        }
        self.assertEqual(
            validate_process_target(invalid_enum),
            (f"$.capsule.service_id: must be one of {', '.join(ALLOWED_SERVICE_IDS)}",),
        )

    def test_process_target_round_trip_and_immutability(self) -> None:
        process_target = ProcessTarget(
            schema_version=1.0,
            capsule=CapsuleIdentity(**VALID_CAPSULE_IDENTITY),
            pid=555,
        )
        expected_payload = {"schema_version": 1, "capsule": VALID_CAPSULE_IDENTITY, "pid": 555}
        expected_json = json.dumps(
            expected_payload,
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")

        self.assertEqual(process_target.as_dict(), expected_payload)
        self.assertIsInstance(process_target.capsule, CapsuleIdentity)
        self.assertEqual(process_target.to_json(), expected_json)
        self.assertEqual(ProcessTarget.from_json(expected_json), process_target)
        self.assertEqual(
            ProcessTarget.from_json(expected_json.decode("utf-8")),
            process_target,
        )
        snapshot = process_target.as_dict()
        snapshot["schema_version"] = 9
        self.assertEqual(process_target.schema_version, 1)
        with self.assertRaises(FrozenInstanceError):
            process_target.pid = 10

    def test_process_target_issue_order_is_deterministic(self) -> None:
        malformed = {
            "schema_version": 2,
            "capsule": {
                "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
                "service_id": "invalid",
                "build_id": "",
                "instance_id": 12,
            },
            "pid": 0,
        }
        issues = validate_process_target(malformed)
        self.assertEqual(
            issues,
            (
                "$.schema_version: expected 1, got 2",
                "$.capsule.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
                "$.capsule.build_id: must be a nonempty string",
                "$.capsule.instance_id: must be a nonempty string",
                "$.pid: must be greater than 0",
            ),
        )
        self.assertEqual(issues, validate_process_target(malformed))

    def test_lifecycle_schema_invariants_and_nested_refs(self) -> None:
        schema = _load_schema(LIFECYCLE_COMMAND_SCHEMA_PATH)
        Draft202012Validator.check_schema(_schema_with_id(schema, LIFECYCLE_COMMAND_SCHEMA_PATH))

        self.assertEqual(
            schema["required"],
            ["schema_version", "command_id", "operation", "target"],
        )
        self.assertEqual(
            schema["properties"]["operation"]["enum"],
            list(LIFECYCLE_OPERATIONS),
        )
        self.assertEqual(
            schema["properties"]["target"]["$ref"],
            "process-target.schema.json",
        )
        self.assertEqual(
            schema["properties"]["lease"]["$ref"],
            "lease-identity.schema.json",
        )
        self.assertTrue(_schema_validator(schema, LIFECYCLE_COMMAND_SCHEMA_PATH).is_valid(VALID_LIFECYCLE_COMMAND))
        self.assertEqual(validate_lifecycle_command(VALID_LIFECYCLE_COMMAND), ())

    def test_lifecycle_schema_and_validator_parity(self) -> None:
        schema = _load_schema(LIFECYCLE_COMMAND_SCHEMA_PATH)
        cases = (
            ("accepted integer", dict(VALID_LIFECYCLE_COMMAND), True),
            ("accepted float version", {**VALID_LIFECYCLE_COMMAND, "schema_version": 1.0}, True),
            (
                "rejected missing required field",
                {k: v for k, v in VALID_LIFECYCLE_COMMAND.items() if k != "operation"},
                False,
            ),
            (
                "rejected unknown field",
                {**VALID_LIFECYCLE_COMMAND, "unexpected": "unexpected"},
                False,
            ),
            (
                "rejected wrong target type",
                {**VALID_LIFECYCLE_COMMAND, "target": "target"},
                False,
            ),
            (
                "rejected unsupported version",
                {**VALID_LIFECYCLE_COMMAND, "schema_version": 3},
                False,
            ),
            (
                "rejected unsupported version type",
                {**VALID_LIFECYCLE_COMMAND, "schema_version": "1"},
                False,
            ),
            (
                "rejected invalid operation",
                {**VALID_LIFECYCLE_COMMAND, "operation": "unsupported"},
                False,
            ),
            (
                "rejected empty command id",
                {**VALID_LIFECYCLE_COMMAND, "command_id": ""},
                False,
            ),
        )
        for label, payload, expected in cases:
            with self.subTest(label=label):
                runtime_valid = validate_lifecycle_command(payload) == ()
                schema_valid = not _schema_rejects(schema, LIFECYCLE_COMMAND_SCHEMA_PATH, payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_lifecycle_rejects_required_and_specific_validation_errors(self) -> None:
        for field in ("schema_version", "command_id", "operation", "target"):
            payload = dict(VALID_LIFECYCLE_COMMAND)
            payload.pop(field)
            self.assertEqual(
                validate_lifecycle_command(payload),
                (f"$.{field}: is required",),
            )

        unknown = {**VALID_LIFECYCLE_COMMAND, "unexpected": "unexpected"}
        self.assertEqual(
            validate_lifecycle_command(unknown),
            ("$.unexpected: unexpected field",),
        )

        mistyped = {**VALID_LIFECYCLE_COMMAND, "command_id": 1234}
        self.assertEqual(
            validate_lifecycle_command(mistyped),
            ("$.command_id: must be a nonempty string",),
        )

        unsupported = {**VALID_LIFECYCLE_COMMAND, "schema_version": 2}
        self.assertEqual(
            validate_lifecycle_command(unsupported),
            ("$.schema_version: expected 1, got 2",),
        )

        invalid_enum = {**VALID_LIFECYCLE_COMMAND, "operation": "unsupported"}
        self.assertEqual(
            validate_lifecycle_command(invalid_enum),
            (
                f"$.operation: must be one of "
                f"{', '.join(LIFECYCLE_OPERATIONS)}",
            ),
        )

    def test_lifecycle_round_trip_and_immutability(self) -> None:
        command = LifecycleCommand(
            schema_version=1.0,
            command_id="cmd-001",
            operation="start",
            target=VALID_PROCESS_TARGET_INSTANCE,
            lease=LeaseIdentity(**VALID_LEASE_IDENTITY),
        )
        expected_payload = {
            "schema_version": LIFECYCLE_COMMAND_SCHEMA_VERSION,
            "command_id": "cmd-001",
            "operation": "start",
            "target": VALID_PROCESS_TARGET,
            "lease": VALID_LEASE_IDENTITY,
        }
        expected_json = json.dumps(
            expected_payload,
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.assertEqual(command.as_dict(), expected_payload)
        self.assertEqual(command.to_json(), expected_json)
        self.assertEqual(LifecycleCommand.from_json(expected_json), command)
        self.assertEqual(
            LifecycleCommand.from_json(expected_json.decode("utf-8")),
            command,
        )
        with self.assertRaises(FrozenInstanceError):
            command.operation = "stop"

    def test_lifecycle_issue_order_is_deterministic(self) -> None:
        malformed = {
            "schema_version": "1",
            "command_id": "",
            "operation": "unsupported",
            "target": {},
            "lease": {
                "schema_version": 2,
                "service_id": "tq",
                "build_id": "build-001",
                "instance_id": "instance-001",
                "session_id": "session-001",
                "lease_id": "lease-001",
            },
        }
        issues = validate_lifecycle_command(malformed)
        self.assertEqual(
            issues,
            (
                "$.schema_version: must be an integer",
                "$.command_id: must be a nonempty string",
                f"$.operation: must be one of {', '.join(LIFECYCLE_OPERATIONS)}",
                "$.target.schema_version: is required",
                "$.target.capsule: is required",
                "$.target.pid: is required",
                "$.lease.schema_version: expected 1, got 2",
            ),
        )
        self.assertEqual(issues, validate_lifecycle_command(malformed))

    def test_readiness_schema_invariants_and_nested_refs(self) -> None:
        schema = _load_schema(READINESS_OBSERVATION_SCHEMA_PATH)
        Draft202012Validator.check_schema(_schema_with_id(schema, READINESS_OBSERVATION_SCHEMA_PATH))

        self.assertEqual(
            schema["required"],
            ["schema_version", "target", "state"],
        )
        self.assertEqual(
            schema["properties"]["state"]["enum"],
            list(READINESS_STATES),
        )
        self.assertEqual(
            schema["properties"]["target"]["$ref"],
            "process-target.schema.json",
        )
        self.assertEqual(
            schema["properties"]["lease"]["$ref"],
            "lease-identity.schema.json",
        )
        self.assertEqual(
            schema["properties"]["error"]["$ref"],
            "error-identity.schema.json",
        )
        self.assertEqual(
            schema["properties"]["event"]["$ref"],
            "event-identity.schema.json",
        )
        self.assertEqual(
            schema["properties"]["receipt"]["$ref"],
            "receipt-identity.schema.json",
        )
        self.assertTrue(_schema_validator(schema, READINESS_OBSERVATION_SCHEMA_PATH).is_valid(VALID_READINESS_OBSERVATION))
        self.assertEqual(validate_readiness_observation(VALID_READINESS_OBSERVATION), ())

    def test_readiness_schema_and_validator_parity(self) -> None:
        schema = _load_schema(READINESS_OBSERVATION_SCHEMA_PATH)
        cases = (
            ("accepted integer", dict(VALID_READINESS_OBSERVATION), True),
            (
                "rejected missing state",
                {k: v for k, v in VALID_READINESS_OBSERVATION.items() if k != "state"},
                False,
            ),
            (
                "rejected missing target",
                {k: v for k, v in VALID_READINESS_OBSERVATION.items() if k != "target"},
                False,
            ),
            (
                "rejected unknown field",
                {**VALID_READINESS_OBSERVATION, "unexpected": "unexpected"},
                False,
            ),
            (
                "rejected unsupported version",
                {**VALID_READINESS_OBSERVATION, "schema_version": 10},
                False,
            ),
            (
                "rejected unsupported version type",
                {**VALID_READINESS_OBSERVATION, "schema_version": "1"},
                False,
            ),
            (
                "rejected empty state",
                {**VALID_READINESS_OBSERVATION, "state": ""},
                False,
            ),
            (
                "rejected unknown state",
                {**VALID_READINESS_OBSERVATION, "state": "unknowns"},
                False,
            ),
            (
                "rejected nested process target typo",
                {
                    "schema_version": 1,
                    "target": {
                        "schema_version": PROCESS_TARGET_SCHEMA_VERSION,
                        "capsule": {
                            "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
                            "service_id": "invalid",
                            "build_id": "build-001",
                            "instance_id": "instance-001",
                        },
                        "pid": 1,
                    },
                    "state": "ready",
                },
                False,
            ),
        )
        for label, payload, expected in cases:
            with self.subTest(label=label):
                runtime_valid = validate_readiness_observation(payload) == ()
                schema_valid = not _schema_rejects(
                    schema,
                    READINESS_OBSERVATION_SCHEMA_PATH,
                    payload,
                )
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_readiness_rejects_required_and_specific_validation_errors(self) -> None:
        for field in ("schema_version", "target", "state"):
            payload = dict(VALID_READINESS_OBSERVATION)
            payload.pop(field)
            self.assertEqual(
                validate_readiness_observation(payload),
                (f"$.{field}: is required",),
            )

        unknown = {**VALID_READINESS_OBSERVATION, "unexpected": "unexpected"}
        self.assertEqual(
            validate_readiness_observation(unknown),
            ("$.unexpected: unexpected field",),
        )

        mistyped = {**VALID_READINESS_OBSERVATION, "state": 5}
        self.assertEqual(
            validate_readiness_observation(mistyped),
            ("$.state: must be one of degraded, not_ready, ready, stopped, starting, unknown",),
        )

        empty = {**VALID_READINESS_OBSERVATION, "state": ""}
        self.assertEqual(
            validate_readiness_observation(empty),
            ("$.state: must be one of degraded, not_ready, ready, stopped, starting, unknown",),
        )

        unsupported = {**VALID_READINESS_OBSERVATION, "schema_version": 2}
        self.assertEqual(
            validate_readiness_observation(unsupported),
            ("$.schema_version: expected 1, got 2",),
        )

        invalid_enum = {**VALID_READINESS_OBSERVATION, "state": "bad"}
        self.assertEqual(
            validate_readiness_observation(invalid_enum),
            ("$.state: must be one of degraded, not_ready, ready, stopped, starting, unknown",),
        )

    def test_readiness_round_trip_and_immutability(self) -> None:
        observation = ReadinessObservation(
            schema_version=1.0,
            target=VALID_PROCESS_TARGET_INSTANCE,
            state="ready",
            lease=LeaseIdentity(**VALID_LEASE_IDENTITY),
            error=ErrorIdentity(**VALID_ERROR_IDENTITY),
            event=EventIdentity(**VALID_EVENT_IDENTITY),
            receipt=ReceiptIdentity(**VALID_RECEIPT_IDENTITY),
        )
        expected_payload = {
            "schema_version": READINESS_OBSERVATION_SCHEMA_VERSION,
            "target": VALID_PROCESS_TARGET,
            "state": "ready",
            "lease": VALID_LEASE_IDENTITY,
            "error": VALID_ERROR_IDENTITY,
            "event": VALID_EVENT_IDENTITY,
            "receipt": VALID_RECEIPT_IDENTITY,
        }
        expected_json = json.dumps(
            expected_payload,
            ensure_ascii=False,
            sort_keys=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.assertEqual(observation.as_dict(), expected_payload)
        self.assertEqual(observation.to_json(), expected_json)
        self.assertEqual(ReadinessObservation.from_json(expected_json), observation)
        self.assertEqual(
            ReadinessObservation.from_json(expected_json.decode("utf-8")),
            observation,
        )
        with self.assertRaises(FrozenInstanceError):
            observation.state = "unknown"

    def test_readiness_issue_order_is_deterministic(self) -> None:
        malformed = {
            "schema_version": 2,
            "target": {},
            "state": "unknowns",
            "lease": {
                "schema_version": 2,
                "service_id": "tq",
                "build_id": "build-001",
                "instance_id": "instance-001",
                "session_id": "session-001",
                "lease_id": "lease-001",
            },
            "error": {"service_id": "invalid", "error_code": 404},
            "event": {
                "schema_version": 1,
                "service_id": "invalid",
                "build_id": "build-001",
                "instance_id": "instance-001",
                "session_id": "session-001",
                "operation_id": "operation-001",
                "job_id": "job-001",
                "event_id": "event-001",
            },
            "receipt": {
                "schema_version": 1,
                "service_id": "invalid",
                "build_id": "build-001",
                "instance_id": "instance-001",
                "session_id": "session-001",
                "operation_id": "operation-001",
                "job_id": "job-001",
                "receipt_id": "receipt-001",
            },
        }
        issues = validate_readiness_observation(malformed)
        self.assertEqual(
            issues,
            (
                "$.schema_version: expected 1, got 2",
                "$.state: must be one of degraded, not_ready, ready, stopped, starting, unknown",
                "$.target.schema_version: is required",
                "$.target.capsule: is required",
                "$.target.pid: is required",
                "$.lease.schema_version: expected 1, got 2",
                "$.error.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
                "$.event.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
                "$.receipt.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            ),
        )
        self.assertEqual(issues, validate_readiness_observation(malformed))

    def test_nested_contracts_use_existing_identities(self) -> None:
        process_schema = _load_schema(PROCESS_TARGET_SCHEMA_PATH)
        lifecycle_schema = _load_schema(LIFECYCLE_COMMAND_SCHEMA_PATH)
        readiness_schema = _load_schema(READINESS_OBSERVATION_SCHEMA_PATH)

        self.assertEqual(
            process_schema["properties"]["capsule"]["$ref"],
            "capsule-identity.schema.json",
        )
        self.assertEqual(
            lifecycle_schema["properties"]["target"]["$ref"],
            "process-target.schema.json",
        )
        self.assertEqual(
            lifecycle_schema["properties"]["lease"]["$ref"],
            "lease-identity.schema.json",
        )
        self.assertEqual(
            readiness_schema["properties"]["target"]["$ref"],
            "process-target.schema.json",
        )
        self.assertEqual(
            readiness_schema["properties"]["lease"]["$ref"],
            "lease-identity.schema.json",
        )
        self.assertEqual(
            readiness_schema["properties"]["error"]["$ref"],
            "error-identity.schema.json",
        )
        self.assertEqual(
            readiness_schema["properties"]["event"]["$ref"],
            "event-identity.schema.json",
        )
        self.assertEqual(
            readiness_schema["properties"]["receipt"]["$ref"],
            "receipt-identity.schema.json",
        )

        malformed_capsule = {
            "schema_version": 1,
            "capsule": {
                "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
                "service_id": "invalid",
                "build_id": "build-001",
                "instance_id": "instance-001",
            },
            "pid": 1,
        }
        self.assertEqual(
            validate_process_target(malformed_capsule),
            (f"$.capsule.service_id: must be one of {', '.join(ALLOWED_SERVICE_IDS)}",),
        )

        malformed_lease = {
            "schema_version": 1,
            "command_id": "command-001",
            "operation": "start",
            "target": VALID_PROCESS_TARGET,
            "lease": {"schema_version": LEASE_IDENTITY_SCHEMA_VERSION, **dict(VALID_LEASE_IDENTITY, lease_id="")},
        }
        self.assertEqual(
            validate_lifecycle_command(malformed_lease),
            ("$.lease.lease_id: must be a nonempty string",),
        )

        malformed_error = dict(VALID_READINESS_OBSERVATION)
        malformed_error["error"] = {"service_id": "invalid", "error_code": 404}
        self.assertEqual(
            validate_readiness_observation(malformed_error),
            ("$.error.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",),
        )

        malformed_event = dict(VALID_READINESS_OBSERVATION)
        malformed_event["event"] = {
            "schema_version": 1,
            "service_id": "invalid",
            "build_id": "build-001",
            "instance_id": "instance-001",
            "session_id": "session-001",
            "operation_id": "operation-001",
            "job_id": "job-001",
            "event_id": "event-001",
        }
        self.assertEqual(
            validate_readiness_observation(malformed_event),
            ("$.event.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",),
        )

        malformed_receipt = dict(VALID_READINESS_OBSERVATION)
        malformed_receipt["receipt"] = {
            "schema_version": 1,
            "service_id": "invalid",
            "build_id": "build-001",
            "instance_id": "instance-001",
            "session_id": "session-001",
            "operation_id": "operation-001",
            "job_id": "job-001",
            "receipt_id": "receipt-001",
        }
        self.assertEqual(
            validate_readiness_observation(malformed_receipt),
            ("$.receipt.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",),
        )

    def test_supervision_exports_available_from_contract_spine_and_root(self) -> None:
        expected_names = (
            "PROCESS_TARGET_SCHEMA_VERSION",
            "LIFECYCLE_COMMAND_SCHEMA_VERSION",
            "READINESS_OBSERVATION_SCHEMA_VERSION",
            "LIFECYCLE_OPERATIONS",
            "READINESS_STATES",
            "ProcessTarget",
            "LifecycleCommand",
            "ReadinessObservation",
            "validate_process_target",
            "validate_lifecycle_command",
            "validate_readiness_observation",
        )
        for name in expected_names:
            self.assertTrue(hasattr(contract_spine, name), name)
            self.assertTrue(hasattr(agent_rocko, name), name)
            self.assertIs(getattr(contract_spine, name), getattr(agent_rocko, name))

        self.assertIs(contract_spine.ProcessTarget, ProcessTarget)
        self.assertIs(contract_spine.LifecycleCommand, LifecycleCommand)
        self.assertIs(contract_spine.ReadinessObservation, ReadinessObservation)
        self.assertIs(contract_spine.validate_process_target, validate_process_target)
        self.assertIs(contract_spine.validate_lifecycle_command, validate_lifecycle_command)
        self.assertIs(contract_spine.validate_readiness_observation, validate_readiness_observation)

        self.assertEqual(
            contract_spine.LIFECYCLE_OPERATIONS,
            LIFECYCLE_OPERATIONS,
        )
        self.assertEqual(
            contract_spine.READINESS_STATES,
            READINESS_STATES,
        )
        self.assertEqual(
            validate_readiness_observation(VALID_READINESS_OBSERVATION),
            contract_validate_readiness_observation(VALID_READINESS_OBSERVATION),
        )
        self.assertEqual(
            validate_lifecycle_command(VALID_LIFECYCLE_COMMAND),
            contract_validate_lifecycle_command(VALID_LIFECYCLE_COMMAND),
        )
        self.assertEqual(
            validate_process_target(VALID_PROCESS_TARGET),
            contract_validate_process_target(VALID_PROCESS_TARGET),
        )

        # Also ensure nested identity objects are using the same exported types.
        self.assertIs(contract_spine.CapsuleIdentity, CapsuleIdentity)
        self.assertIs(contract_spine.validate_capsule_identity, validate_capsule_identity)
        self.assertIs(contract_spine.LeaseIdentity, LeaseIdentity)
        self.assertIs(contract_spine.validate_lease_identity, validate_lease_identity)
        self.assertIs(contract_spine.ErrorIdentity, ErrorIdentity)
        self.assertIs(contract_spine.validate_error_identity, validate_error_identity)
        self.assertIs(contract_spine.EventIdentity, EventIdentity)
        self.assertIs(contract_spine.validate_event_identity, validate_event_identity)
        self.assertIs(contract_spine.ReceiptIdentity, ReceiptIdentity)
        self.assertIs(contract_spine.validate_receipt_identity, validate_receipt_identity)


if __name__ == "__main__":
    unittest.main()
