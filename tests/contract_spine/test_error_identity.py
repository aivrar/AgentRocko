"""Unit tests for :mod:`agent_rocko.contract_spine.error`."""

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
    ERROR_IDENTITY_SCHEMA_VERSION,
    ErrorIdentity,
    validate_error_identity as exported_validate_error_identity,
)
from agent_rocko.contract_spine import (
    ALLOWED_SERVICE_IDS,
    ERROR_IDENTITY_SCHEMA_VERSION as ContractErrorIdentitySchemaVersion,
    ErrorIdentity as ContractErrorIdentity,
    validate_error_identity as contract_validate_error_identity,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "error-identity.schema.json"
VALID_ERROR_IDENTITY = {
    "service_id": "tq",
    "error_code": 404,
    "context_id": "ctx-404",
}
VALID_ERROR_IDENTITY_NO_CONTEXT = {
    "service_id": "tq",
    "error_code": 404,
}
_MISSING_ERROR_CODE = object()

SCHEMA_CASES = (
    ("accepted integer 1", 1, True),
    ("accepted float 1.0", 1.0, True),
    ("rejected True", True, False),
    ("rejected False", False, False),
    ("rejected string", "1", False),
    ("rejected null", None, False),
    ("rejected non-integral number", 1.5, False),
    ("rejected -1", -1, False),
    ("rejected NaN", float("nan"), False),
    ("rejected inf", float("inf"), False),
    ("rejected missing", _MISSING_ERROR_CODE, False),
)


def _load_schema() -> dict:
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_rejects(value: object) -> bool:
    validator = Draft202012Validator(_load_schema())
    return not validator.is_valid(value)


def _payload_with_error_code(value: object) -> dict[str, object]:
    payload: dict[str, object] = dict(VALID_ERROR_IDENTITY)
    if value is _MISSING_ERROR_CODE:
        payload.pop("error_code")
    else:
        payload["error_code"] = value
    return payload


class ErrorIdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_schema_invariants(self) -> None:
        schema = _load_schema()
        self.assertEqual(schema["required"], ["service_id", "error_code"])
        self.assertEqual(
            schema["$schema"], "https://json-schema.org/draft/2020-12/schema"
        )
        self.assertEqual(schema["properties"]["service_id"]["type"], "string")
        self.assertEqual(
            schema["properties"]["service_id"]["enum"], list(ALLOWED_SERVICE_IDS)
        )
        self.assertEqual(schema["properties"]["error_code"]["type"], "integer")
        self.assertEqual(schema["properties"]["error_code"]["minimum"], 0)
        self.assertEqual(schema["properties"]["context_id"]["type"], ["string", "null"])
        self.assertEqual(schema["properties"]["context_id"]["minLength"], 1)
        self.assertFalse(schema["additionalProperties"])

    def test_schema_and_runtime_validator_agreement(self) -> None:
        for label, candidate, expected in SCHEMA_CASES:
            payload = _payload_with_error_code(candidate)
            with self.subTest(label=label):
                runtime_valid = exported_validate_error_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_context_id_null_parity(self) -> None:
        payload = dict(VALID_ERROR_IDENTITY_NO_CONTEXT)
        payload["context_id"] = None
        runtime_valid = exported_validate_error_identity(payload) == ()
        schema_valid = not _schema_rejects(payload)
        self.assertEqual(runtime_valid, schema_valid)
        self.assertTrue(runtime_valid)

    def test_round_trip_and_canonicalization(self) -> None:
        identity = ErrorIdentity(**VALID_ERROR_IDENTITY)
        expected_payload = {
            "service_id": "tq",
            "error_code": 404,
            "context_id": "ctx-404",
        }
        expected_json = (
            b'{"service_id":"tq","error_code":404,"context_id":"ctx-404"}'
        )
        self.assertEqual(identity.as_dict(), expected_payload)
        self.assertEqual(identity.to_dict(), expected_payload)
        self.assertEqual(identity.to_json(), expected_json)
        self.assertEqual(ErrorIdentity.from_json(expected_json), identity)
        self.assertEqual(ErrorIdentity.from_json(expected_json.decode("utf-8")), identity)
        self.assertEqual(ErrorIdentity.from_dict(identity.to_dict()), identity)
        self.assertEqual(identity.id, "tq:404:ctx-404")

        without_context = ErrorIdentity(**VALID_ERROR_IDENTITY_NO_CONTEXT)
        expected_payload_no_context = {"service_id": "tq", "error_code": 404}
        expected_json_no_context = b'{"service_id":"tq","error_code":404}'
        self.assertEqual(without_context.as_dict(), expected_payload_no_context)
        self.assertEqual(without_context.to_json(), expected_json_no_context)
        self.assertEqual(without_context.id, "tq:404")

        explicit_null_context = dict(VALID_ERROR_IDENTITY_NO_CONTEXT)
        explicit_null_context["context_id"] = None
        identity_with_null_context = ErrorIdentity.from_dict(explicit_null_context)
        self.assertEqual(identity_with_null_context, without_context)
        self.assertEqual(identity_with_null_context.to_json(), expected_json_no_context)

    def test_normalizes_integral_float_error_code(self) -> None:
        payload: dict[str, object] = dict(VALID_ERROR_IDENTITY_NO_CONTEXT)
        payload["error_code"] = 404.0
        identity = ErrorIdentity.from_dict(payload)
        self.assertIsInstance(identity.error_code, int)
        self.assertEqual(identity.error_code, 404)
        self.assertIsInstance(identity.as_dict()["error_code"], int)
        self.assertIsInstance(identity.to_json(), bytes)

        serialized = identity.to_json().decode("utf-8")
        restored = ErrorIdentity.from_json(serialized)
        self.assertEqual(restored.error_code, 404)
        self.assertIsInstance(restored.error_code, int)
        self.assertEqual(restored.as_dict()["error_code"], 404)

    def test_deterministic_id_stability(self) -> None:
        identity_a = ErrorIdentity("tq", 1, "ctx")
        identity_b = ErrorIdentity("tq", 1, "ctx")
        identity_c = ErrorIdentity("tq", 1)
        identity_d = ErrorIdentity("omni", 1, "ctx")

        self.assertEqual(identity_a, identity_b)
        self.assertEqual(identity_a.id, identity_b.id)
        self.assertEqual(identity_c.id, "tq:1")
        self.assertEqual(identity_d.id, "omni:1:ctx")
        self.assertNotEqual(identity_a.id, identity_c.id)
        self.assertNotEqual(identity_a.id, identity_d.id)

    def test_rejects_malformed_inputs_and_extras(self) -> None:
        missing_service = dict(VALID_ERROR_IDENTITY_NO_CONTEXT)
        missing_service.pop("service_id")
        self.assertIn(
            "$.service_id: is required",
            exported_validate_error_identity(missing_service),
        )

        missing_error_code = dict(VALID_ERROR_IDENTITY)
        missing_error_code.pop("error_code")
        self.assertIn(
            "$.error_code: is required",
            exported_validate_error_identity(missing_error_code),
        )

        unexpected = dict(VALID_ERROR_IDENTITY, unexpected_field="bad")
        self.assertEqual(
            exported_validate_error_identity(unexpected),
            ("$.unexpected_field: unexpected field",),
        )

        invalid_parent = dict(VALID_ERROR_IDENTITY)
        invalid_parent["service_id"] = "invalid"
        invalid_parent["error_code"] = -1
        issues = exported_validate_error_identity(invalid_parent)
        self.assertIn("$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker", issues)
        self.assertIn("$.error_code: must be greater than or equal to 0", issues)

        invalid_context = dict(VALID_ERROR_IDENTITY)
        invalid_context["context_id"] = ""
        self.assertIn(
            "$.context_id: must be a nonempty string",
            exported_validate_error_identity(invalid_context),
        )
        valid_null_context = dict(VALID_ERROR_IDENTITY)
        valid_null_context["context_id"] = None
        self.assertEqual(exported_validate_error_identity(valid_null_context), ())

        self.assertIn(
            "$: must be an error identity object",
            exported_validate_error_identity([]),
        )
        self.assertIn(
            "$: identity field names must be strings",
            exported_validate_error_identity({1: "bad", **VALID_ERROR_IDENTITY}),
        )

    def test_rejects_bool_in_integer_positions(self) -> None:
        payload_true = dict(VALID_ERROR_IDENTITY_NO_CONTEXT)
        payload_true["error_code"] = True
        with self.subTest(payload=payload_true):
            self.assertEqual(
                exported_validate_error_identity(payload_true),
                ("$.error_code: must be an integer",),
            )
            with self.assertRaises(ValueError):
                ErrorIdentity.from_dict(payload_true)

        payload_false = dict(VALID_ERROR_IDENTITY_NO_CONTEXT)
        payload_false["error_code"] = False
        with self.subTest(payload=payload_false):
            self.assertEqual(
                exported_validate_error_identity(payload_false),
                ("$.error_code: must be an integer",),
            )
            with self.assertRaises(ValueError):
                ErrorIdentity.from_dict(payload_false)

    def test_public_exports(self) -> None:
        self.assertIs(ErrorIdentity, ContractErrorIdentity)
        self.assertEqual(exported_validate_error_identity, contract_validate_error_identity)
        self.assertEqual(ERROR_IDENTITY_SCHEMA_VERSION, ContractErrorIdentitySchemaVersion)

    def test_from_json_preserves_exact_large_decimal_and_rejects_fractional_and_surrogates(self) -> None:
        exact = ErrorIdentity.from_json(
            '{"service_id":"tq","error_code":9007199254740993.0,"context_id":"ctx"}'
        )
        self.assertEqual(exact.error_code, 9007199254740993)
        for bad_json in (
            '{"service_id":"tq","error_code":1.0000000000000001}',
            '{"service_id":"tq","error_code":NaN}',
            '{"service_id":"tq","error_code":Infinity}',
            '{"service_id":"tq","error_code":1,"context_id":"bad\\ud800id"}',
        ):
            with self.subTest(bad_json=bad_json):
                with self.assertRaises(ValueError):
                    ErrorIdentity.from_json(bad_json)
