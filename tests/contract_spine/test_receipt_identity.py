"""Unit tests for :mod:`agent_rocko.contract_spine.receipt`."""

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
    RECEIPT_IDENTITY_SCHEMA_VERSION,
    ReceiptIdentity,
    validate_receipt_identity,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    JOB_IDENTITY_SCHEMA_VERSION,
    ReceiptIdentity as ContractReceiptIdentity,
    validate_receipt_identity as exported_validate_receipt_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "receipt-identity.schema.json"
VALID_RECEIPT_IDENTITY = {
    "schema_version": RECEIPT_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "job_id": "job-001",
    "receipt_id": "receipt-001",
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


class ReceiptIdentityContractTests(unittest.TestCase):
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
                "receipt_id",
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
        self.assertEqual(schema["properties"]["receipt_id"]["minLength"], 1)
        self.assertFalse(schema["additionalProperties"])

    def test_schema_and_runtime_validator_agreement(self):
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID_RECEIPT_IDENTITY))
        self.assertEqual(validate_receipt_identity(VALID_RECEIPT_IDENTITY), ())
        self.assertEqual(RECEIPT_IDENTITY_SCHEMA_VERSION, JOB_IDENTITY_SCHEMA_VERSION)

        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = dict(VALID_RECEIPT_IDENTITY)
            if candidate is _MISSING_SCHEMA_VERSION:
                payload.pop("schema_version")
            else:
                payload["schema_version"] = candidate
            with self.subTest(label=label):
                runtime_valid = validate_receipt_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_round_trip_preserves_job_scope(self):
        receipt = ReceiptIdentity(**VALID_RECEIPT_IDENTITY)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"operation_id":"operation-001","job_id":"job-001",'
            b'"receipt_id":"receipt-001"}'
        )
        self.assertEqual(receipt.to_json(), expected)
        self.assertEqual(receipt.as_dict(), VALID_RECEIPT_IDENTITY)
        self.assertEqual(receipt.as_dict()["schema_version"], 1)
        self.assertIsInstance(receipt.as_dict()["schema_version"], int)
        self.assertEqual(ReceiptIdentity.from_json(expected), receipt)
        self.assertEqual(ReceiptIdentity.from_json(expected.decode("utf-8")), receipt)

        for candidate in (1, 1.0):
            payload = dict(VALID_RECEIPT_IDENTITY)
            payload["schema_version"] = candidate
            constructed = ReceiptIdentity(**payload)
            self.assertIsInstance(constructed.schema_version, int)
            self.assertEqual(constructed.schema_version, 1)
            serialized = constructed.to_json()
            self.assertEqual(ReceiptIdentity.from_json(serialized), constructed)

    def test_rejects_missing_unknown_and_malformed_values(self):
        for field in VALID_RECEIPT_IDENTITY:
            payload = dict(VALID_RECEIPT_IDENTITY)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(f"$.{field}: is required", validate_receipt_identity(payload))

        unknown = {**VALID_RECEIPT_IDENTITY, "unexpected": "bad"}
        self.assertEqual(
            validate_receipt_identity(unknown),
            ("$.unexpected: unexpected field",),
        )
        with self.assertRaises(ValueError):
            ReceiptIdentity.from_json(json.dumps(unknown))

        malformed = dict(VALID_RECEIPT_IDENTITY)
        malformed["receipt_id"] = ""
        malformed["operation_id"] = ""
        malformed["job_id"] = ""
        issues = validate_receipt_identity(malformed)
        self.assertIn("$.operation_id: must be a nonempty string", issues)
        self.assertIn("$.job_id: must be a nonempty string", issues)
        self.assertIn("$.receipt_id: must be a nonempty string", issues)

    def test_invalid_schema_versions(self):
        invalid = dict(VALID_RECEIPT_IDENTITY)
        invalid["schema_version"] = 2
        self.assertEqual(
            validate_receipt_identity(invalid),
            ("$.schema_version: expected 1, got 2",),
        )
        self.assertTrue(_schema_rejects(invalid))

        invalid_type = dict(VALID_RECEIPT_IDENTITY)
        invalid_type["schema_version"] = "1"
        self.assertEqual(
            validate_receipt_identity(invalid_type),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_type))

    def test_public_exports(self):
        self.assertIs(ReceiptIdentity, ContractReceiptIdentity)
        self.assertEqual(validate_receipt_identity, exported_validate_receipt_identity)
        self.assertEqual(
            RECEIPT_IDENTITY_SCHEMA_VERSION, JOB_IDENTITY_SCHEMA_VERSION
        )


if __name__ == "__main__":
    unittest.main()
