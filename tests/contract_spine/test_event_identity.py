"""Unit tests for :mod:`agent_rocko.contract_spine.event`."""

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
    EVENT_IDENTITY_SCHEMA_VERSION,
    EventIdentity,
    validate_event_identity,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    EVENT_IDENTITY_SCHEMA_VERSION as ContractEventIdentitySchemaVersion,
    EventIdentity as ContractEventIdentity,
    JOB_IDENTITY_SCHEMA_VERSION,
    validate_event_identity as contract_validate_event_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "event-identity.schema.json"
VALID_EVENT_IDENTITY = {
    "schema_version": EVENT_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "job_id": "job-001",
    "event_id": "event-001",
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


class EventIdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_schema_and_runtime_validator_agreement(self):
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID_EVENT_IDENTITY))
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
                "event_id",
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
        self.assertEqual(schema["properties"]["event_id"]["minLength"], 1)
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(validate_event_identity(VALID_EVENT_IDENTITY), ())

    def test_schema_version_inheritance_and_canonicalization(self):
        self.assertEqual(
            EVENT_IDENTITY_SCHEMA_VERSION, JOB_IDENTITY_SCHEMA_VERSION
        )
        for candidate in (1, 1.0):
            payload = dict(VALID_EVENT_IDENTITY)
            payload["schema_version"] = candidate
            event = EventIdentity(**payload)
            self.assertIsInstance(event.schema_version, int)
            self.assertEqual(event.schema_version, 1)
            self.assertIsInstance(event.as_dict()["schema_version"], int)
            self.assertEqual(event.as_dict()["schema_version"], 1)

        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = dict(VALID_EVENT_IDENTITY)
            payload["schema_version"] = candidate
            with self.subTest(label=label):
                runtime_valid = validate_event_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_round_trip_preserves_job_scope(self):
        event = EventIdentity(**VALID_EVENT_IDENTITY)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"operation_id":"operation-001","job_id":"job-001",'
            b'"event_id":"event-001"}'
        )
        self.assertEqual(event.to_json(), expected)
        self.assertEqual(event.as_dict(), VALID_EVENT_IDENTITY)
        self.assertEqual(EventIdentity.from_json(expected), event)
        self.assertEqual(EventIdentity.from_json(expected.decode("utf-8")), event)

    def test_rejects_missing_unknown_and_malformed_values(self):
        for field in VALID_EVENT_IDENTITY:
            payload = dict(VALID_EVENT_IDENTITY)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(
                    f"$.{field}: is required",
                    validate_event_identity(payload),
                )

        unknown = {**VALID_EVENT_IDENTITY, "unexpected": "bad"}
        self.assertEqual(
            validate_event_identity(unknown),
            ("$.unexpected: unexpected field",),
        )
        with self.assertRaises(ValueError):
            EventIdentity.from_json(json.dumps(unknown))

        malformed = dict(VALID_EVENT_IDENTITY)
        malformed["event_id"] = ""
        malformed["operation_id"] = ""
        malformed["job_id"] = ""
        issues = validate_event_identity(malformed)
        self.assertIn("$.operation_id: must be a nonempty string", issues)
        self.assertIn("$.job_id: must be a nonempty string", issues)
        self.assertIn("$.event_id: must be a nonempty string", issues)

        malformed_parent = dict(VALID_EVENT_IDENTITY)
        malformed_parent["service_id"] = "invalid"
        malformed_parent["build_id"] = ""
        issues = validate_event_identity(malformed_parent)
        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker", issues
        )
        self.assertIn("$.build_id: must be a nonempty string", issues)

    def test_public_exports(self):
        self.assertIs(EventIdentity, ContractEventIdentity)
        self.assertEqual(validate_event_identity, contract_validate_event_identity)
        self.assertEqual(
            validate_event_identity(VALID_EVENT_IDENTITY),
            contract_validate_event_identity(VALID_EVENT_IDENTITY),
        )
        self.assertEqual(
            EVENT_IDENTITY_SCHEMA_VERSION, ContractEventIdentitySchemaVersion
        )


if __name__ == "__main__":
    unittest.main()
