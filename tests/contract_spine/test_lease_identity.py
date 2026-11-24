"""Unit tests for :mod:`agent_rocko.contract_spine.lease`."""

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
    ALLOWED_SERVICE_IDS,
    LEASE_IDENTITY_SCHEMA_VERSION,
    LeaseIdentity,
    SESSION_IDENTITY_SCHEMA_VERSION,
    validate_lease_identity,
    SessionIdentity,
)
from agent_rocko.contract_spine import (
    LEASE_IDENTITY_SCHEMA_VERSION as ROOT_LEASE_IDENTITY_SCHEMA_VERSION,
    LeaseIdentity as ROOT_LeaseIdentity,
    validate_lease_identity as ROOT_validate_lease_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "lease-identity.schema.json"
VALID_LEASE_IDENTITY = {
    "schema_version": LEASE_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "lease_id": "lease-001",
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
    payload: dict[str, object] = dict(VALID_LEASE_IDENTITY)
    if value is _MISSING_SCHEMA_VERSION:
        payload.pop("schema_version")
    else:
        payload["schema_version"] = value
    return payload


class LeaseIdentityContractTests(unittest.TestCase):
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
                "lease_id",
            ],
        )
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["schema_version"]["type"], "integer")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(schema["properties"]["service_id"]["enum"], list(ALLOWED_SERVICE_IDS))
        self.assertEqual(schema["properties"]["build_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["instance_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["session_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["lease_id"]["minLength"], 1)
        self.assertFalse(schema["additionalProperties"])

    def test_schema_and_runtime_validator_agreement(self) -> None:
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID_LEASE_IDENTITY))
        self.assertEqual(validate_lease_identity(VALID_LEASE_IDENTITY), ())
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = _payload_with_schema_version(candidate)
            with self.subTest(label=label):
                runtime_valid = validate_lease_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_round_trip_preserves_session_scope(self) -> None:
        lease = LeaseIdentity(**VALID_LEASE_IDENTITY)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"lease_id":"lease-001"}'
        )
        self.assertEqual(lease.to_json(), expected)
        self.assertEqual(lease.as_dict(), VALID_LEASE_IDENTITY)
        self.assertEqual(LeaseIdentity.from_json(expected), lease)
        self.assertEqual(LeaseIdentity.from_json(expected.decode("utf-8")), lease)
        self.assertIsNot(LeaseIdentity, SessionIdentity)

    def test_round_trip_with_unicode_payload(self) -> None:
        unicode_lease_id = "lease-" + "\N{SNOWMAN}"
        payload = dict(VALID_LEASE_IDENTITY)
        payload["lease_id"] = unicode_lease_id
        lease = LeaseIdentity(**payload)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001","lease_id":"'
            + unicode_lease_id.encode("utf-8")
            + b'"}'
        )
        self.assertEqual(lease.to_json(), expected)
        reloaded = LeaseIdentity.from_json(expected)
        self.assertEqual(reloaded, lease)
        self.assertFalse(_schema_rejects(json.loads(lease.to_json().decode("utf-8"))))

    def test_schema_version_canonicalization_round_trip_for_numeric_inputs(self) -> None:
        self.assertEqual(validate_lease_identity(VALID_LEASE_IDENTITY), ())
        for candidate in (1, 1.0):
            payload = dict(VALID_LEASE_IDENTITY)
            payload["schema_version"] = candidate
            lease = LeaseIdentity(**payload)
            self.assertIsInstance(lease.schema_version, int)
            self.assertEqual(lease.schema_version, 1)
            self.assertEqual(lease.as_dict()["schema_version"], 1)
            self.assertIsInstance(lease.as_dict()["schema_version"], int)

    def test_rejects_missing_unknown_and_malformed_values(self) -> None:
        for field in VALID_LEASE_IDENTITY:
            payload = dict(VALID_LEASE_IDENTITY)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(f"$.{field}: is required", validate_lease_identity(payload))

        unknown = dict(VALID_LEASE_IDENTITY, unexpected="bad")
        self.assertEqual(validate_lease_identity(unknown), ("$.unexpected: unexpected field",))
        with self.assertRaises(ValueError):
            LeaseIdentity.from_json(json.dumps(unknown))

        malformed = dict(VALID_LEASE_IDENTITY)
        malformed["lease_id"] = ""
        malformed["session_id"] = ""
        issues = validate_lease_identity(malformed)
        self.assertIn("$.session_id: must be a nonempty string", issues)
        self.assertIn("$.lease_id: must be a nonempty string", issues)

    def test_invalid_schema_versions_and_parent_scope(self) -> None:
        invalid = dict(VALID_LEASE_IDENTITY)
        invalid["schema_version"] = 2
        self.assertEqual(
            validate_lease_identity(invalid),
            ("$.schema_version: expected 1, got 2",),
        )
        self.assertTrue(_schema_rejects(invalid))

        invalid_parent = dict(VALID_LEASE_IDENTITY)
        invalid_parent["service_id"] = "invalid"
        invalid_parent["build_id"] = ""
        issues = validate_lease_identity(invalid_parent)
        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            issues,
        )
        self.assertIn("$.build_id: must be a nonempty string", issues)
        self.assertTrue(_schema_rejects(invalid_parent))

    def test_malformed_json_and_non_object_rejection(self) -> None:
        for payload in (
            b'{"schema_version": 1,}',
            b'{"schema_version": 1, "service_id": "tq"',
            b"\xff\xfe",
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    LeaseIdentity.from_json(payload)

        self.assertEqual(
            validate_lease_identity([1, 2, 3]),
            ("$: must be a lease identity object",),
        )
        self.assertEqual(
            validate_lease_identity({1: "bad", **VALID_LEASE_IDENTITY}),
            ("$: identity field names must be strings",),
        )

    def test_immutability(self) -> None:
        lease = LeaseIdentity(**VALID_LEASE_IDENTITY)
        with self.assertRaises(FrozenInstanceError):
            lease.lease_id = "lease-002"

    def test_public_exports(self) -> None:
        import agent_rocko.contract_spine as contract_spine
        import agent_rocko.contract_spine as agent_rocko

        self.assertIs(LeaseIdentity, contract_spine.LeaseIdentity)
        self.assertEqual(LEASE_IDENTITY_SCHEMA_VERSION, contract_spine.LEASE_IDENTITY_SCHEMA_VERSION)
        self.assertEqual(validate_lease_identity, contract_spine.validate_lease_identity)
        self.assertIs(ROOT_LeaseIdentity, LeaseIdentity)
        self.assertIs(ROOT_validate_lease_identity, validate_lease_identity)
        self.assertIs(ROOT_LEASE_IDENTITY_SCHEMA_VERSION, LEASE_IDENTITY_SCHEMA_VERSION)
        self.assertIs(ROOT_LeaseIdentity, contract_spine.LeaseIdentity)
        self.assertIs(ROOT_validate_lease_identity, contract_spine.validate_lease_identity)
        self.assertIs(ROOT_LEASE_IDENTITY_SCHEMA_VERSION, contract_spine.LEASE_IDENTITY_SCHEMA_VERSION)
        self.assertIs(ROOT_LeaseIdentity, agent_rocko.LeaseIdentity)
        self.assertIs(ROOT_validate_lease_identity, agent_rocko.validate_lease_identity)
        self.assertIs(ROOT_LEASE_IDENTITY_SCHEMA_VERSION, agent_rocko.LEASE_IDENTITY_SCHEMA_VERSION)
        self.assertEqual(
            LEASE_IDENTITY_SCHEMA_VERSION,
            SESSION_IDENTITY_SCHEMA_VERSION,
        )
