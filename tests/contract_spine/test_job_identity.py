"""Unit tests for :mod:`agent_rocko.contract_spine.job`."""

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
    JOB_IDENTITY_SCHEMA_VERSION,
    JobIdentity,
    validate_job_identity,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    JobIdentity as ContractJobIdentity,
    OPERATION_IDENTITY_SCHEMA_VERSION,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "job-identity.schema.json"
VALID = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
    "operation_id": "operation-001",
    "job_id": "job-001",
}


class JobIdentityContractTests(unittest.TestCase):
    def test_schema_and_runtime_validator_agree(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        self.assertTrue(Draft202012Validator(schema).is_valid(VALID))
        self.assertEqual(schema["properties"]["service_id"]["enum"], list(ALLOWED_SERVICE_IDS))
        self.assertEqual(validate_job_identity(VALID), ())

    def test_round_trip_preserves_operation_scope(self):
        identity = JobIdentity(**VALID)
        expected = (
            b'{"schema_version":1,"service_id":"tq","build_id":"build-001",'
            b'"instance_id":"instance-001","session_id":"session-001",'
            b'"operation_id":"operation-001","job_id":"job-001"}'
        )
        self.assertEqual(identity.to_json(), expected)
        self.assertEqual(identity.as_dict(), VALID)
        self.assertEqual(JobIdentity.from_json(expected), identity)
        self.assertEqual(JobIdentity.from_json(expected.decode("utf-8")), identity)

    def test_rejects_missing_unknown_and_malformed_values(self):
        for field in VALID:
            payload = dict(VALID)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(f"$.{field}: is required", validate_job_identity(payload))

        unknown = {**VALID, "extra": "bad"}
        self.assertEqual(validate_job_identity(unknown), ("$.extra: unexpected field",))
        with self.assertRaises(ValueError):
            JobIdentity.from_json(json.dumps(unknown))

        malformed = {**VALID, "operation_id": "", "job_id": ""}
        self.assertIn("$.operation_id: must be a nonempty string", validate_job_identity(malformed))
        self.assertIn("$.job_id: must be a nonempty string", validate_job_identity(malformed))

    def test_public_exports_and_version(self):
        self.assertIs(JobIdentity, ContractJobIdentity)
        self.assertEqual(JOB_IDENTITY_SCHEMA_VERSION, OPERATION_IDENTITY_SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
