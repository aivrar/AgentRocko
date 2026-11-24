"""Unit tests for :mod:`agent_rocko.contract_spine.operation`."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import (
    OPERATION_IDENTITY_SCHEMA_VERSION,
    OperationIdentity,
    validate_operation_identity as exported_validate_operation_identity,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    OperationIdentity as ContractOperationIdentity,
    SESSION_IDENTITY_SCHEMA_VERSION,
    validate_operation_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "operation-identity.schema.json"
VALID = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
}
_FIELD_NAMES = (
    "schema_version",
    "service_id",
    "build_id",
    "instance_id",
    "session_id",
    "operation_id",
)


def _load_schema() -> dict:
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_rejects(value: object) -> bool:
    validator = Draft202012Validator(_load_schema())
    return not validator.is_valid(value)


class OperationIdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_schema_and_runtime_validator_agreement(self):
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID))
        self.assertFalse(_schema_rejects(VALID))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(
            schema["required"],
            ["schema_version", "service_id", "build_id", "instance_id", "session_id", "operation_id"],
        )
        self.assertEqual(schema["properties"]["schema_version"]["type"], "integer")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(schema["properties"]["service_id"]["enum"], list(ALLOWED_SERVICE_IDS))
        self.assertEqual(schema["properties"]["build_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["instance_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["session_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["operation_id"]["minLength"], 1)
        self.assertEqual(validate_operation_identity(VALID), ())

    def test_round_trip_and_owner_preservation(self):
        owner = VALID["service_id"]
        identity = OperationIdentity(**VALID)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"operation_id":"operation-001"}'
        )
        self.assertEqual(identity.to_json(), expected)
        self.assertEqual(identity.as_dict(), VALID)
        self.assertEqual(identity.as_dict()["service_id"], owner)
        self.assertEqual(OperationIdentity.from_json(expected.decode("utf-8")), identity)
        self.assertEqual(OperationIdentity.from_json(expected), identity)
        self.assertEqual(exported_validate_operation_identity(identity.as_dict()), ())
        self.assertEqual(exported_validate_operation_identity(identity), ())

    def test_rejects_missing_fields(self):
        for field in _FIELD_NAMES:
            payload = dict(VALID)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(
                    f"$.{field}: is required",
                    validate_operation_identity(payload),
                )

    def test_rejects_malformed_values(self):
        malformed = {
            "schema_version": {},
            "service_id": 1,
            "build_id": [],
            "instance_id": {},
            "session_id": None,
            "operation_id": "",
        }
        malformed_issues = validate_operation_identity(malformed)
        self.assertIn("$.schema_version: must be an integer", malformed_issues)
        self.assertIn("$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker", malformed_issues)
        self.assertIn("$.build_id: must be a nonempty string", malformed_issues)
        self.assertIn("$.instance_id: must be a nonempty string", malformed_issues)
        self.assertIn("$.session_id: must be a nonempty string", malformed_issues)
        self.assertIn("$.operation_id: must be a nonempty string", malformed_issues)
        self.assertTrue(_schema_rejects(malformed))

    def test_rejects_wrong_version_service_and_unknown_fields(self):
        payload = dict(VALID)
        payload["schema_version"] = "1"
        payload["service_id"] = "unknown"
        payload["extra"] = "bad"
        self.assertEqual(
            validate_operation_identity(payload),
            ("$.extra: unexpected field",),
        )
        with self.assertRaises(ValueError):
            OperationIdentity.from_json(json.dumps(payload))

        payload_non_string_key = {1: "bad", **VALID}
        self.assertEqual(
            validate_operation_identity(payload_non_string_key),
            ("$: identity field names must be strings",),
        )

        unknown = dict(VALID)
        unknown["unexpected_field"] = "unexpected"
        self.assertEqual(
            validate_operation_identity(unknown),
            ("$.unexpected_field: unexpected field",),
        )

    def test_public_exports_and_version(self):
        from agent_rocko.contract_spine import OPERATION_IDENTITY_SCHEMA_VERSION as contract_version

        self.assertIs(OperationIdentity, ContractOperationIdentity)
        self.assertEqual(OPERATION_IDENTITY_SCHEMA_VERSION, SESSION_IDENTITY_SCHEMA_VERSION)
        self.assertEqual(OPERATION_IDENTITY_SCHEMA_VERSION, contract_version)
        self.assertEqual(
            exported_validate_operation_identity(VALID),
            validate_operation_identity(VALID),
        )


if __name__ == "__main__":
    unittest.main()
