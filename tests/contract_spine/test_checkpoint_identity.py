"""Unit tests for :mod:`agent_rocko.contract_spine.checkpoint`."""

from __future__ import annotations

import json
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from jsonschema import Draft202012Validator


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import (
    CHECKPOINT_IDENTITY_SCHEMA_VERSION,
    OPERATION_IDENTITY_SCHEMA_VERSION,
    CheckpointIdentity,
    validate_checkpoint_identity,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    CHECKPOINT_IDENTITY_SCHEMA_VERSION as ContractCheckpointIdentitySchemaVersion,
    CheckpointIdentity as ContractCheckpointIdentity,
    OPERATION_IDENTITY_SCHEMA_VERSION as ContractOperationIdentitySchemaVersion,
    validate_checkpoint_identity as contract_validate_checkpoint_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "checkpoint-identity.schema.json"
VALID_CHECKPOINT_IDENTITY = {
    "schema_version": CHECKPOINT_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "workspace_id": "workspace-001",
    "checkpoint_id": "checkpoint-001",
}
_MISSING_SCHEMA_VERSION = object()

SCHEMA_VERSION_CASES = (
    ("accepted integer 1", 1, True),
    ("accepted float 1.0", 1.0, True),
    ("rejected True", True, False),
    ("rejected False", False, False),
    ("rejected string", "1", False),
    ("rejected null", None, False),
    ("rejected non-integral number", 1.5, False),
    ("rejected -1", -1, False),
    ("rejected 2", 2, False),
    ("rejected list", [1], False),
    ("rejected dict", {"value": 1}, False),
    ("rejected missing", _MISSING_SCHEMA_VERSION, False),
)


def _load_schema() -> dict:
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_rejects(value: object) -> bool:
    validator = Draft202012Validator(_load_schema())
    return not validator.is_valid(value)


def _payload_with_schema_version(value: object) -> dict[str, object]:
    payload: dict[str, object] = dict(VALID_CHECKPOINT_IDENTITY)
    if value is _MISSING_SCHEMA_VERSION:
        payload.pop("schema_version")
    else:
        payload["schema_version"] = value
    return payload


class CheckpointIdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_schema_invariants(self) -> None:
        schema = _load_schema()
        self.assertEqual(
            schema["required"],
            [
                "schema_version",
                "service_id",
                "build_id",
                "instance_id",
                "session_id",
                "operation_id",
                "workspace_id",
                "checkpoint_id",
            ],
        )
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["schema_version"]["type"], "integer")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(schema["properties"]["service_id"]["enum"], list(ALLOWED_SERVICE_IDS))
        self.assertEqual(schema["properties"]["build_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["instance_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["session_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["operation_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["workspace_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["checkpoint_id"]["minLength"], 1)
        self.assertFalse(schema["additionalProperties"])

    def test_schema_and_runtime_validator_agreement(self) -> None:
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID_CHECKPOINT_IDENTITY))
        self.assertEqual(validate_checkpoint_identity(VALID_CHECKPOINT_IDENTITY), ())
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = _payload_with_schema_version(candidate)
            with self.subTest(label=label):
                runtime_valid = validate_checkpoint_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_round_trip_and_parent_scope(self) -> None:
        checkpoint = CheckpointIdentity(**VALID_CHECKPOINT_IDENTITY)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"operation_id":"operation-001","workspace_id":"workspace-001",'
            b'"checkpoint_id":"checkpoint-001"}'
        )
        self.assertEqual(checkpoint.to_json(), expected)
        snapshot = checkpoint.as_dict()
        self.assertEqual(snapshot, VALID_CHECKPOINT_IDENTITY)
        self.assertEqual(checkpoint.as_dict()["service_id"], "tq")
        self.assertEqual(CheckpointIdentity.from_json(expected), checkpoint)
        self.assertEqual(CheckpointIdentity.from_json(expected.decode("utf-8")), checkpoint)

    def test_schema_version_canonicalization_round_trip_for_numeric_inputs(self) -> None:
        for candidate in (1, 1.0):
            payload = dict(VALID_CHECKPOINT_IDENTITY)
            payload["schema_version"] = candidate
            checkpoint = CheckpointIdentity(**payload)
            self.assertIsInstance(checkpoint.schema_version, int)
            self.assertEqual(checkpoint.schema_version, 1)
            self.assertEqual(checkpoint.as_dict()["schema_version"], 1)
            self.assertIsInstance(checkpoint.as_dict()["schema_version"], int)

    def test_public_exports(self) -> None:
        self.assertIs(CheckpointIdentity, ContractCheckpointIdentity)
        self.assertEqual(validate_checkpoint_identity, contract_validate_checkpoint_identity)
        self.assertEqual(
            CHECKPOINT_IDENTITY_SCHEMA_VERSION,
            ContractCheckpointIdentitySchemaVersion,
        )
        self.assertEqual(
            CHECKPOINT_IDENTITY_SCHEMA_VERSION,
            ContractOperationIdentitySchemaVersion,
        )
        self.assertEqual(
            validate_checkpoint_identity(VALID_CHECKPOINT_IDENTITY),
            contract_validate_checkpoint_identity(VALID_CHECKPOINT_IDENTITY),
        )
        self.assertEqual(CHECKPOINT_IDENTITY_SCHEMA_VERSION, OPERATION_IDENTITY_SCHEMA_VERSION)

    def test_rejects_missing_unknown_and_malformed_values(self) -> None:
        for field in VALID_CHECKPOINT_IDENTITY:
            payload = dict(VALID_CHECKPOINT_IDENTITY)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(f"$.{field}: is required", validate_checkpoint_identity(payload))

        unknown = {**VALID_CHECKPOINT_IDENTITY, "unexpected": "bad"}
        self.assertEqual(
            validate_checkpoint_identity(unknown),
            ("$.unexpected: unexpected field",),
        )
        with self.assertRaises(ValueError):
            CheckpointIdentity.from_json(json.dumps(unknown))

        malformed = dict(VALID_CHECKPOINT_IDENTITY)
        malformed["operation_id"] = ""
        malformed["workspace_id"] = ""
        malformed["checkpoint_id"] = ""
        issues = validate_checkpoint_identity(malformed)
        self.assertIn("$.operation_id: must be a nonempty string", issues)
        self.assertIn("$.workspace_id: must be a nonempty string", issues)
        self.assertIn("$.checkpoint_id: must be a nonempty string", issues)

    def test_rejects_invalid_parent_operation_identifiers(self) -> None:
        invalid_parent = dict(VALID_CHECKPOINT_IDENTITY)
        invalid_parent["service_id"] = "invalid"
        invalid_parent["build_id"] = ""
        issues = validate_checkpoint_identity(invalid_parent)
        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            issues,
        )
        self.assertIn("$.build_id: must be a nonempty string", issues)
        self.assertTrue(_schema_rejects(invalid_parent))

    def test_rejects_invalid_schema_version_booleans(self) -> None:
        invalid_true = dict(VALID_CHECKPOINT_IDENTITY)
        invalid_true["schema_version"] = True
        self.assertEqual(
            validate_checkpoint_identity(invalid_true),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_true))

        invalid_false = dict(VALID_CHECKPOINT_IDENTITY)
        invalid_false["schema_version"] = False
        self.assertEqual(
            validate_checkpoint_identity(invalid_false),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_false))

    def test_rejects_non_object_and_field_name_types(self) -> None:
        self.assertEqual(
            validate_checkpoint_identity([]),
            ("$: must be a checkpoint identity object",),
        )
        self.assertEqual(
            validate_checkpoint_identity(1),
            ("$: must be a checkpoint identity object",),
        )
        self.assertEqual(
            validate_checkpoint_identity({1: "bad", **VALID_CHECKPOINT_IDENTITY}),
            ("$: identity field names must be strings",),
        )

    def test_immutability(self) -> None:
        checkpoint = CheckpointIdentity(**VALID_CHECKPOINT_IDENTITY)
        with self.assertRaises(FrozenInstanceError):
            checkpoint.checkpoint_id = "changed"


if __name__ == "__main__":
    unittest.main()
