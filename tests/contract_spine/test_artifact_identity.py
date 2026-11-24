"""Unit tests for :mod:`agent_rocko.contract_spine.artifact`."""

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

from agent_rocko.contract_spine import ARTIFACT_IDENTITY_SCHEMA_VERSION
from agent_rocko.contract_spine import ArtifactIdentity
from agent_rocko.contract_spine import validate_artifact_identity
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    ArtifactIdentity as ContractArtifactIdentity,
    JOB_IDENTITY_SCHEMA_VERSION,
    validate_artifact_identity as exported_validate_artifact_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "artifact-identity.schema.json"
VALID_ARTIFACT_IDENTITY = {
    "schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "job_id": "job-001",
    "artifact_id": "artifact-001",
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
    payload: dict[str, object] = dict(VALID_ARTIFACT_IDENTITY)
    if value is _MISSING_SCHEMA_VERSION:
        payload.pop("schema_version")
    else:
        payload["schema_version"] = value
    return payload


class ArtifactIdentityContractTests(unittest.TestCase):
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
        self.assertEqual(schema["properties"]["job_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["artifact_id"]["minLength"], 1)
        self.assertFalse(schema["additionalProperties"])

    def test_schema_and_runtime_validator_agree(self):
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID_ARTIFACT_IDENTITY))
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = _payload_with_schema_version(candidate)
            with self.subTest(label=label):
                runtime_valid = validate_artifact_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_round_trip_preserves_job_scope(self):
        identity = ArtifactIdentity(**VALID_ARTIFACT_IDENTITY)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"operation_id":"operation-001","job_id":"job-001",'
            b'"artifact_id":"artifact-001"}'
        )
        self.assertEqual(identity.to_json(), expected)
        self.assertEqual(identity.as_dict(), VALID_ARTIFACT_IDENTITY)
        self.assertEqual(ArtifactIdentity.from_json(expected), identity)
        self.assertEqual(ArtifactIdentity.from_json(expected.decode("utf-8")), identity)
        self.assertIs(ArtifactIdentity, ContractArtifactIdentity)
        self.assertEqual(ARTIFACT_IDENTITY_SCHEMA_VERSION, JOB_IDENTITY_SCHEMA_VERSION)
        self.assertEqual(validate_artifact_identity, exported_validate_artifact_identity)

    def test_rejects_missing_unknown_and_malformed_values(self):
        for field in VALID_ARTIFACT_IDENTITY:
            payload = dict(VALID_ARTIFACT_IDENTITY)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(f"$.{field}: is required", validate_artifact_identity(payload))

        unknown = {**VALID_ARTIFACT_IDENTITY, "unexpected": "bad"}
        self.assertEqual(validate_artifact_identity(unknown), ("$.unexpected: unexpected field",))
        with self.assertRaises(ValueError):
            ArtifactIdentity.from_json(json.dumps(unknown))

        malformed = dict(VALID_ARTIFACT_IDENTITY)
        malformed["operation_id"] = ""
        malformed["artifact_id"] = 1
        issues = validate_artifact_identity(malformed)
        self.assertIn("$.operation_id: must be a nonempty string", issues)
        self.assertIn("$.artifact_id: must be a nonempty string", issues)
        with self.assertRaises(ValueError):
            ArtifactIdentity.from_json(json.dumps(malformed))

    def test_invalid_schema_versions(self):
        invalid = dict(VALID_ARTIFACT_IDENTITY)
        invalid["schema_version"] = 2
        self.assertEqual(
            validate_artifact_identity(invalid),
            ("$.schema_version: expected 1, got 2",),
        )
        self.assertTrue(_schema_rejects(invalid))

        invalid_type = dict(VALID_ARTIFACT_IDENTITY)
        invalid_type["schema_version"] = "1"
        self.assertEqual(
            validate_artifact_identity(invalid_type),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_type))

    def test_invalid_inherited_identity_fields(self):
        invalid = dict(VALID_ARTIFACT_IDENTITY)
        invalid["build_id"] = ""
        invalid["service_id"] = "unknown"
        issues = validate_artifact_identity(invalid)
        self.assertIn("$.build_id: must be a nonempty string", issues)
        self.assertIn("$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker", issues)
        self.assertTrue(_schema_rejects(invalid))
