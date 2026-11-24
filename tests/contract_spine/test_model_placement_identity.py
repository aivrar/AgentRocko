"""Unit tests for :mod:`agent_rocko.contract_spine.model_placement`."""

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
    ENDPOINT_IDENTITY_SCHEMA_VERSION,
    MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION,
    ModelPlacementIdentity,
    validate_model_placement_identity,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION as ContractModelPlacementIdentitySchemaVersion,
    ModelPlacementIdentity as ContractModelPlacementIdentity,
    validate_model_placement_identity as contract_validate_model_placement_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "model-placement-identity.schema.json"

VALID_MODEL_PLACEMENT_IDENTITY = {
    "schema_version": MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "job_id": "job-001",
    "artifact_id": "artifact-001",
    "endpoint_id": "endpoint-001",
    "model_placement_id": "model-placement-001",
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
    payload: dict[str, object] = dict(VALID_MODEL_PLACEMENT_IDENTITY)
    if value is _MISSING_SCHEMA_VERSION:
        payload.pop("schema_version")
    else:
        payload["schema_version"] = value
    return payload


class ModelPlacementIdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_schema_invariants(self):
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
                "job_id",
                "artifact_id",
                "endpoint_id",
                "model_placement_id",
            ],
        )
        self.assertEqual(
            schema["$schema"], "https://json-schema.org/draft/2020-12/schema"
        )
        self.assertEqual(schema["properties"]["schema_version"]["type"], "integer")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(
            schema["properties"]["service_id"]["enum"], list(ALLOWED_SERVICE_IDS)
        )
        self.assertEqual(schema["properties"]["build_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["instance_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["session_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["operation_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["job_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["artifact_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["endpoint_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["model_placement_id"]["minLength"], 1)
        self.assertFalse(schema["additionalProperties"])

    def test_schema_and_runtime_validator_agreement(self):
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID_MODEL_PLACEMENT_IDENTITY))
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = _payload_with_schema_version(candidate)
            with self.subTest(label=label):
                runtime_valid = validate_model_placement_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_round_trip_and_inherited_scope(self):
        identity = ModelPlacementIdentity(**VALID_MODEL_PLACEMENT_IDENTITY)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"operation_id":"operation-001","job_id":"job-001",'
            b'"artifact_id":"artifact-001","endpoint_id":"endpoint-001",'
            b'"model_placement_id":"model-placement-001"}'
        )
        self.assertEqual(identity.to_json(), expected)
        self.assertEqual(identity.as_dict(), VALID_MODEL_PLACEMENT_IDENTITY)
        self.assertEqual(ModelPlacementIdentity.from_json(expected), identity)
        self.assertEqual(ModelPlacementIdentity.from_json(expected.decode("utf-8")), identity)

    def test_public_exports(self):
        self.assertIs(ModelPlacementIdentity, ContractModelPlacementIdentity)
        self.assertEqual(validate_model_placement_identity, contract_validate_model_placement_identity)
        self.assertEqual(
            MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION,
            ContractModelPlacementIdentitySchemaVersion,
        )
        self.assertEqual(
            MODEL_PLACEMENT_IDENTITY_SCHEMA_VERSION, ENDPOINT_IDENTITY_SCHEMA_VERSION
        )
        self.assertEqual(
            validate_model_placement_identity(VALID_MODEL_PLACEMENT_IDENTITY),
            contract_validate_model_placement_identity(VALID_MODEL_PLACEMENT_IDENTITY),
        )

    def test_schema_version_canonicalization_round_trip_for_numeric_inputs(self):
        for candidate in (1, 1.0):
            payload = dict(VALID_MODEL_PLACEMENT_IDENTITY)
            payload["schema_version"] = candidate
            identity = ModelPlacementIdentity(**payload)
            self.assertIsInstance(identity.schema_version, int)
            self.assertEqual(identity.schema_version, 1)
            self.assertIsInstance(identity.as_dict()["schema_version"], int)
            self.assertEqual(identity.schema_version, identity.as_dict()["schema_version"])

    def test_rejects_missing_unknown_and_malformed_values(self):
        for field in VALID_MODEL_PLACEMENT_IDENTITY:
            payload = dict(VALID_MODEL_PLACEMENT_IDENTITY)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(
                    f"$.{field}: is required", validate_model_placement_identity(payload)
                )

        unknown = {**VALID_MODEL_PLACEMENT_IDENTITY, "unexpected": "bad"}
        self.assertEqual(
            validate_model_placement_identity(unknown),
            ("$.unexpected: unexpected field",),
        )
        with self.assertRaises(ValueError):
            ModelPlacementIdentity.from_json(json.dumps(unknown))

        malformed = dict(VALID_MODEL_PLACEMENT_IDENTITY)
        malformed["operation_id"] = ""
        malformed["endpoint_id"] = 1
        malformed["model_placement_id"] = 123
        issues = validate_model_placement_identity(malformed)
        self.assertIn("$.operation_id: must be a nonempty string", issues)
        self.assertIn("$.endpoint_id: must be a nonempty string", issues)
        self.assertIn("$.model_placement_id: must be a nonempty string", issues)

    def test_rejects_empty_model_placement_id(self):
        invalid_model_placement = dict(VALID_MODEL_PLACEMENT_IDENTITY)
        invalid_model_placement["model_placement_id"] = ""
        self.assertEqual(
            validate_model_placement_identity(invalid_model_placement),
            ("$.model_placement_id: must be a nonempty string",),
        )
        self.assertTrue(_schema_rejects(invalid_model_placement))

    def test_rejects_invalid_parent_endpoint_identifiers(self):
        invalid_parent = dict(VALID_MODEL_PLACEMENT_IDENTITY)
        invalid_parent["service_id"] = "invalid"
        invalid_parent["build_id"] = ""
        issues = validate_model_placement_identity(invalid_parent)
        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            issues,
        )
        self.assertIn("$.build_id: must be a nonempty string", issues)
        self.assertTrue(_schema_rejects(invalid_parent))

    def test_rejects_invalid_schema_version_booleans(self):
        invalid_true = dict(VALID_MODEL_PLACEMENT_IDENTITY)
        invalid_true["schema_version"] = True
        self.assertEqual(
            validate_model_placement_identity(invalid_true),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_true))

        invalid_false = dict(VALID_MODEL_PLACEMENT_IDENTITY)
        invalid_false["schema_version"] = False
        self.assertEqual(
            validate_model_placement_identity(invalid_false),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_false))

    def test_validator_accepts_value_objects(self):
        identity = ModelPlacementIdentity(**VALID_MODEL_PLACEMENT_IDENTITY)
        self.assertEqual(validate_model_placement_identity(identity), ())

    def test_rejects_non_object(self):
        self.assertEqual(
            validate_model_placement_identity([]),
            ("$: must be a model placement identity object",),
        )
        self.assertEqual(
            validate_model_placement_identity(None),
            ("$: must be a model placement identity object",),
        )

    def test_rejects_non_string_field_name(self):
        payload = {1: "bad", **VALID_MODEL_PLACEMENT_IDENTITY}
        self.assertEqual(
            validate_model_placement_identity(payload),
            ("$: identity field names must be strings",),
        )
