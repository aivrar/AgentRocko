"""Unit tests for :mod:`agent_rocko.contract_spine.session`."""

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

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION
from agent_rocko.contract_spine import (
    validate_session_identity as exported_validate_session_identity,
)
from agent_rocko.contract_spine import ALLOWED_SERVICE_IDS
from agent_rocko.contract_spine import SessionIdentity as ContractSessionIdentity
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION as ContractSessionIdentityVersion
from agent_rocko.contract_spine import CAPSULE_IDENTITY_SCHEMA_VERSION
from agent_rocko.contract_spine import validate_session_identity


SESSION_SCHEMA_PATH = (
    REPO_ROOT / "contracts" / "spine" / "session-identity.schema.json"
)
VALID_SESSION_IDENTITY = {
    "schema_version": SESSION_IDENTITY_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "session_id": "session-001",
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
    with SESSION_SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_rejects(value: object) -> bool:
    validator = Draft202012Validator(_load_schema())
    return not validator.is_valid(value)


def _payload_with_schema_version(value: object) -> dict[str, object]:
    payload: dict[str, object] = dict(VALID_SESSION_IDENTITY)
    if value is _MISSING_SCHEMA_VERSION:
        payload.pop("schema_version")
    else:
        payload["schema_version"] = value
    return payload


def _ordered(value: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(set(value)))


class SessionIdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_schema_invariants(self):
        schema = _load_schema()
        self.assertEqual(
            schema["$schema"], "https://json-schema.org/draft/2020-12/schema"
        )
        self.assertEqual(
            schema["required"],
            ["schema_version", "service_id", "build_id", "instance_id", "session_id"],
        )
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["schema_version"]["type"], "integer")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(
            schema["properties"]["service_id"]["enum"],
            list(ALLOWED_SERVICE_IDS),
        )
        self.assertEqual(schema["properties"]["build_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["instance_id"]["minLength"], 1)
        self.assertEqual(schema["properties"]["session_id"]["minLength"], 1)

    def test_session_identity_round_trip(self):
        session = SessionIdentity(**VALID_SESSION_IDENTITY)
        self.assertEqual(asdict(session), VALID_SESSION_IDENTITY)
        self.assertEqual(validate_session_identity(session), ())
        self.assertEqual(exported_validate_session_identity(session), ())
        canonical = json.loads(json.dumps(session.as_dict()))
        self.assertEqual(canonical, VALID_SESSION_IDENTITY)
        self.assertEqual(SessionIdentity(**canonical), session)
        self.assertEqual(ContractSessionIdentity, SessionIdentity)
        self.assertEqual(ContractSessionIdentityVersion, SESSION_IDENTITY_SCHEMA_VERSION)
        self.assertEqual(exported_validate_session_identity, validate_session_identity)

    def test_session_identity_canonical_json_output(self):
        unicode_build_id = "build-" + "\N{SNOWMAN}"
        unicode_session_id = "session-" + "\N{RAISED FIST}"
        session = SessionIdentity(
            schema_version=1.0,
            service_id="tq",
            build_id=unicode_build_id,
            instance_id="instance-001",
            session_id=unicode_session_id,
        )
        expected_bytes = (
            b'{"schema_version":1,"service_id":"tq","build_id":"'
            + unicode_build_id.encode("utf-8")
            + b'","instance_id":"instance-001","session_id":"'
            + unicode_session_id.encode("utf-8")
            + b'"}'
        )
        canonical = session.to_json()
        self.assertEqual(canonical, expected_bytes)
        self.assertFalse(
            _schema_rejects(json.loads(canonical.decode("utf-8")))
        )
        self.assertEqual(
            json.loads(canonical.decode("utf-8")),
            {
                "schema_version": 1,
                "service_id": "tq",
                "build_id": unicode_build_id,
                "instance_id": "instance-001",
                "session_id": unicode_session_id,
            },
        )

    def test_session_identity_from_json_round_trip_from_str_and_bytes(self):
        session = SessionIdentity(**VALID_SESSION_IDENTITY)
        payload = session.to_json()
        for data in (payload.decode("utf-8"), payload):
            restored = SessionIdentity.from_json(data)
            self.assertEqual(restored, session)

    def test_session_identity_from_json_rejects_malformed_json(self):
        for payload in (
            '{"schema_version": 1,}',
            '{"schema_version": 1, "service_id": "tq"',
            b"\xff\xfe",
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    SessionIdentity.from_json(payload)  # type: ignore[arg-type]

    def test_from_json_rejects_invalid_and_extra_fields_with_validation_parity(self):
        invalid = dict(VALID_SESSION_IDENTITY)
        invalid["service_id"] = "invalid"
        invalid_payload = json.dumps(
            invalid,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        invalid_issues = validate_session_identity(invalid)
        with self.assertRaises(ValueError) as err:
            SessionIdentity.from_json(invalid_payload)
        self.assertEqual(str(err.exception), "; ".join(invalid_issues))

        extra = dict(VALID_SESSION_IDENTITY)
        extra["unexpected_field"] = "unexpected"
        extra_payload = json.dumps(
            extra,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        extra_issues = validate_session_identity(extra)
        with self.assertRaises(ValueError) as err:
            SessionIdentity.from_json(extra_payload)
        self.assertEqual(str(err.exception), "; ".join(extra_issues))

    def test_session_identity_public_exports(self):
        self.assertEqual(SESSION_IDENTITY_SCHEMA_VERSION, CAPSULE_IDENTITY_SCHEMA_VERSION)

    def test_schema_and_runtime_validator_agreement(self):
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            payload = _payload_with_schema_version(candidate)
            with self.subTest(label=label):
                runtime_valid = validate_session_identity(payload) == ()
                schema_valid = not _schema_rejects(payload)
                self.assertEqual(runtime_valid, schema_valid)
                self.assertEqual(runtime_valid, expected)

    def test_schema_version_canonicalization_round_trip_for_numeric_inputs(self):
        canonical_payload = dict(VALID_SESSION_IDENTITY)
        canonical_payload["schema_version"] = SESSION_IDENTITY_SCHEMA_VERSION
        for candidate in (1, 1.0):
            payload = dict(VALID_SESSION_IDENTITY)
            payload["schema_version"] = candidate
            session = SessionIdentity(**payload)
            self.assertIsInstance(session.schema_version, int)
            self.assertEqual(session.schema_version, 1)
            self.assertEqual(session.as_dict()["schema_version"], 1)
            self.assertIsInstance(session.as_dict()["schema_version"], int)
            self.assertEqual(json.loads(json.dumps(session.as_dict())), canonical_payload)
            self.assertEqual(validate_session_identity(session.as_dict()), ())

    def test_invalid_versions(self):
        invalid_version = dict(VALID_SESSION_IDENTITY)
        invalid_version["schema_version"] = 2
        self.assertEqual(
            validate_session_identity(invalid_version),
            ("$.schema_version: expected 1, got 2",),
        )
        self.assertTrue(_schema_rejects(invalid_version))

        invalid_type = dict(VALID_SESSION_IDENTITY)
        invalid_type["schema_version"] = "1"
        self.assertEqual(
            validate_session_identity(invalid_type),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_type))

        invalid_bool_true = dict(VALID_SESSION_IDENTITY)
        invalid_bool_true["schema_version"] = True
        self.assertEqual(
            validate_session_identity(invalid_bool_true),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_bool_true))

        invalid_bool_false = dict(VALID_SESSION_IDENTITY)
        invalid_bool_false["schema_version"] = False
        self.assertEqual(
            validate_session_identity(invalid_bool_false),
            ("$.schema_version: must be an integer",),
        )
        self.assertTrue(_schema_rejects(invalid_bool_false))

    def test_identity_constraints(self):
        invalid_service = dict(VALID_SESSION_IDENTITY)
        invalid_service["service_id"] = "invalid"
        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            validate_session_identity(invalid_service),
        )
        self.assertTrue(_schema_rejects(invalid_service))

        malformed_ids = dict(VALID_SESSION_IDENTITY)
        malformed_ids["build_id"] = ""
        malformed_ids["instance_id"] = ""
        malformed_ids["session_id"] = ""
        self.assertIn(
            "$.build_id: must be a nonempty string",
            validate_session_identity(malformed_ids),
        )
        self.assertIn(
            "$.instance_id: must be a nonempty string",
            validate_session_identity(malformed_ids),
        )
        self.assertIn(
            "$.session_id: must be a nonempty string",
            validate_session_identity(malformed_ids),
        )
        self.assertTrue(_schema_rejects(malformed_ids))

    def test_malformed_or_extra_field_rejection_is_deterministic(self):
        malformed = {
            "schema_version": {},
            "service_id": 1,
            "build_id": [],
            "instance_id": {"bad": "id"},
            "session_id": None,
        }
        malformed_issues = validate_session_identity(malformed)
        self.assertEqual(
            malformed_issues,
            (
                "$.schema_version: must be an integer",
                "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
                "$.build_id: must be a nonempty string",
                "$.instance_id: must be a nonempty string",
                "$.session_id: must be a nonempty string",
            ),
        )

        extra_fields = {
            "schema_version": 1,
            "service_id": "tq",
            "build_id": "build-001",
            "instance_id": "instance-001",
            "session_id": "session-001",
            "unexpected_field": "unexpected",
        }
        self.assertEqual(
            validate_session_identity(extra_fields),
            ("$.unexpected_field: unexpected field",),
        )
        self.assertEqual(
            validate_session_identity({1: "bad", **VALID_SESSION_IDENTITY}),
            ("$: identity field names must be strings",),
        )
        self.assertTrue(_schema_rejects(extra_fields))
