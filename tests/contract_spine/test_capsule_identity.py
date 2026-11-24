"""Unit tests for :mod:`agent_rocko.contract_spine.capsule`."""

from __future__ import annotations

import json
import sys
import unittest
from dataclasses import asdict
from pathlib import Path

from jsonschema import Draft202012Validator


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import CAPSULE_IDENTITY_SCHEMA_VERSION
from agent_rocko.contract_spine import CapsuleIdentity
from agent_rocko.contract_spine import validate_capsule_identity


CAPSULE_SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "capsule-identity.schema.json"
VALID_CAPSULE_IDENTITY = {
    "schema_version": CAPSULE_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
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
    ("rejected NaN", float("nan"), False),
    ("rejected inf", float("inf"), False),
    ("rejected -1", -1, False),
    ("rejected 2", 2, False),
    ("rejected list", [1], False),
    ("rejected dict", {"value": 1}, False),
    ("rejected missing", _MISSING_SCHEMA_VERSION, False),
)


def _load_schema() -> dict:
    with CAPSULE_SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_rejects(value: object) -> bool:
    validator = Draft202012Validator(_load_schema())
    return not validator.is_valid(value)


def _payload_with_schema_version(value: object) -> dict[str, object]:
    payload: dict[str, object] = dict(VALID_CAPSULE_IDENTITY)
    if value is _MISSING_SCHEMA_VERSION:
        payload.pop("schema_version")
    else:
        payload["schema_version"] = value
    return payload


def _ordered(value: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(set(value)))


class CapsuleIdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_capsule_identity_round_trip(self):
        capsule = CapsuleIdentity(**VALID_CAPSULE_IDENTITY)
        self.assertEqual(asdict(capsule), VALID_CAPSULE_IDENTITY)
        self.assertEqual(validate_capsule_identity(capsule), ())

    def test_schema_and_runtime_validator_agreement(self):
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = _payload_with_schema_version(candidate)
            with self.subTest(label=label):
                runtime_valid = validate_capsule_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_schema_version_canonicalization_round_trip_for_numeric_inputs(self):
        canonical_payload = dict(VALID_CAPSULE_IDENTITY)
        canonical_payload["schema_version"] = CAPSULE_IDENTITY_SCHEMA_VERSION
        for candidate in (1, 1.0):
            payload = dict(VALID_CAPSULE_IDENTITY)
            payload["schema_version"] = candidate
            capsule = CapsuleIdentity(**payload)
            self.assertIsInstance(capsule.schema_version, int)
            self.assertEqual(capsule.schema_version, 1)
            self.assertEqual(capsule.as_dict()["schema_version"], 1)
            self.assertIsInstance(capsule.as_dict()["schema_version"], int)
            self.assertEqual(json.loads(json.dumps(capsule.as_dict())), canonical_payload)
            self.assertEqual(validate_capsule_identity(capsule.as_dict()), ())

    def test_version_handling(self):
        invalid_version = dict(VALID_CAPSULE_IDENTITY)
        invalid_version["schema_version"] = 2
        self.assertEqual(
            validate_capsule_identity(invalid_version),
            ("$.schema_version: expected 1, got 2",),
        )
        self.assertTrue(_schema_rejects(invalid_version))

        invalid_type = dict(VALID_CAPSULE_IDENTITY)
        invalid_type["schema_version"] = "1"
        self.assertEqual(
            validate_capsule_identity(invalid_type),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_type))

        # Boolean rejection: bool is subclass of int in Python, must be explicitly rejected
        invalid_bool_true = dict(VALID_CAPSULE_IDENTITY)
        invalid_bool_true["schema_version"] = True
        self.assertEqual(
            validate_capsule_identity(invalid_bool_true),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_bool_true))

        invalid_bool_false = dict(VALID_CAPSULE_IDENTITY)
        invalid_bool_false["schema_version"] = False
        self.assertEqual(
            validate_capsule_identity(invalid_bool_false),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_bool_false))

        missing_version = dict(VALID_CAPSULE_IDENTITY)
        del missing_version["schema_version"]
        self.assertIn("$.schema_version: is required", validate_capsule_identity(missing_version))
        self.assertTrue(_schema_rejects(missing_version))

    def test_identity_constraints(self):
        invalid_service = dict(VALID_CAPSULE_IDENTITY)
        invalid_service["service_id"] = "invalid"
        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            validate_capsule_identity(invalid_service),
        )
        self.assertTrue(_schema_rejects(invalid_service))

        malformed_ids = dict(VALID_CAPSULE_IDENTITY)
        malformed_ids["build_id"] = ""
        malformed_ids["instance_id"] = ""
        self.assertIn(
            "$.build_id: must be a nonempty string",
            validate_capsule_identity(malformed_ids),
        )
        self.assertIn("$.instance_id: must be a nonempty string", validate_capsule_identity(malformed_ids))
        self.assertTrue(_schema_rejects(malformed_ids))

    def test_malformed_or_extra_field_rejection_is_deterministic(self):
        malformed = {
            "schema_version": {},
            "service_id": 1,
            "build_id": [],
            "instance_id": {"bad": "id"},
        }
        malformed_issues = _ordered(validate_capsule_identity(malformed))
        self.assertEqual(
            malformed_issues,
            (
                "$.build_id: must be a nonempty string",
                "$.instance_id: must be a nonempty string",
                "$.schema_version: must be an integer",
                "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            ),
        )
        self.assertTrue(_schema_rejects(malformed))

        extra_fields = {
            "schema_version": 1,
            "service_id": "tq",
            "build_id": "build-001",
            "instance_id": "instance-001",
            "extra_field": "unexpected",
        }
        self.assertEqual(
            validate_capsule_identity(extra_fields),
            ("$.extra_field: unexpected field",),
        )
        self.assertTrue(_schema_rejects(extra_fields))
