"""Unit tests for ingress listener lease and capability registration contracts."""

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

from agent_rocko.contract_spine.ingress import (
    CAPABILITY_REGISTRATION_SCHEMA_VERSION,
    CAPABILITY_DISCOVERY_SCHEMA_VERSION,
    CapabilityAvailability,
    CapabilityDiscovery,
    LISTENER_LEASE_SCHEMA_VERSION,
    CapabilityRegistration,
    InternalListenerLease,
    ListenerLease,
    validate_capability_registration,
    validate_capability_discovery,
    validate_internal_listener_lease,
    validate_listener_lease,
)


LISTENER_SCHEMA_PATH = (
    REPO_ROOT / "contracts" / "spine" / "internal-listener-lease.schema.json"
)
CAPABILITY_SCHEMA_PATH = (
    REPO_ROOT / "contracts" / "spine" / "capability-registration.schema.json"
)
DISCOVERY_SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "capability-discovery.schema.json"

VALID_ENDPOINT = {"host": "127.0.0.1", "port": 18443}
BASE_VALUE = {
    "schema_version": LISTENER_LEASE_SCHEMA_VERSION,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "capability_id": "capability-001",
    "generation": 7,
    "expiry": 1700000000,
    "endpoint": dict(VALID_ENDPOINT),
}

SCHEMA_VERSION_CASES = (
    ("accepted integer", 1, True),
    ("accepted float", 1.0, True),
    ("rejected bool", True, False),
    ("rejected bad", 2, False),
    ("rejected missing", None, False),
)


def _load_schema(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_rejects(schema_path: Path, value: object) -> bool:
    validator = Draft202012Validator(_load_schema(schema_path))
    return not validator.is_valid(value)


def _as_bytes(payload: dict) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=False,
        separators=(",", ":"),
    ).encode("utf-8")


class IngressRegistrationContractTests(unittest.TestCase):
    maxDiff = None

    def _payload(self, schema_version: object) -> dict:
        payload = dict(BASE_VALUE)
        if schema_version is None:
            payload.pop("schema_version")
        else:
            payload["schema_version"] = schema_version
        return payload

    def test_aliases_and_schema_constants(self) -> None:
        self.assertIs(validate_listener_lease, validate_internal_listener_lease)
        self.assertIs(ListenerLease, InternalListenerLease)
        self.assertEqual(LISTENER_LEASE_SCHEMA_VERSION, CAPABILITY_REGISTRATION_SCHEMA_VERSION)
        self.assertEqual(LISTENER_LEASE_SCHEMA_VERSION, 1)

    def test_listener_schema_invariants(self) -> None:
        schema = _load_schema(LISTENER_SCHEMA_PATH)
        self.assertEqual(
            schema["required"],
            [
                "schema_version",
                "service_id",
                "build_id",
                "instance_id",
                "capability_id",
                "generation",
                "expiry",
                "endpoint",
            ],
        )
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["schema_version"]["type"], "integer")
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(schema["properties"]["endpoint"]["required"], ["host", "port"])
        self.assertEqual(
            schema["properties"]["endpoint"]["properties"]["host"]["enum"],
            ["127.0.0.1", "localhost", "::1"],
        )

    def test_capability_schema_invariants(self) -> None:
        schema = _load_schema(CAPABILITY_SCHEMA_PATH)
        self.assertEqual(
            schema["required"],
            [
                "schema_version",
                "service_id",
                "build_id",
                "instance_id",
                "capability_id",
                "generation",
                "expiry",
                "endpoint",
            ],
        )
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["endpoint"]["required"], ["host", "port"])
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)

    def test_discovery_schema_and_contract_are_canonical(self) -> None:
        schema = _load_schema(DISCOVERY_SCHEMA_PATH)
        discovery = CapabilityDiscovery(
            CAPABILITY_DISCOVERY_SCHEMA_VERSION,
            (CapabilityAvailability("tq", "capability-001", True, 2),),
        )
        self.assertTrue(Draft202012Validator(schema).is_valid(discovery.as_dict()))
        self.assertEqual(validate_capability_discovery(discovery.as_dict()), ())
        self.assertEqual(
            discovery.to_json(),
            b'{"schema_version":1,"capabilities":[{"service_id":"tq","capability_id":"capability-001","available":true,"replica_count":2}]}'
        )

    def test_schema_and_runtime_validator_parity_for_listener(self) -> None:
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            with self.subTest(label=label):
                payload = self._payload(candidate)
                if candidate is None:
                    runtime_valid = validate_internal_listener_lease(payload) == ()
                    schema_valid = not _schema_rejects(LISTENER_SCHEMA_PATH, payload)
                    self.assertEqual(runtime_valid, schema_valid)
                    self.assertFalse(runtime_valid)
                else:
                    runtime_valid = validate_internal_listener_lease(payload) == ()
                    schema_valid = not _schema_rejects(LISTENER_SCHEMA_PATH, payload)
                    self.assertEqual(runtime_valid, schema_valid)
                    self.assertEqual(runtime_valid, expected)

    def test_schema_and_runtime_validator_parity_for_capability_registration(self) -> None:
        for label, candidate, expected in SCHEMA_VERSION_CASES:
            with self.subTest(label=label):
                payload = self._payload(candidate)
                if candidate is None:
                    runtime_valid = validate_capability_registration(payload) == ()
                    schema_valid = not _schema_rejects(CAPABILITY_SCHEMA_PATH, payload)
                    self.assertEqual(runtime_valid, schema_valid)
                    self.assertFalse(runtime_valid)
                else:
                    runtime_valid = validate_capability_registration(payload) == ()
                    schema_valid = not _schema_rejects(CAPABILITY_SCHEMA_PATH, payload)
                    self.assertEqual(runtime_valid, schema_valid)
                    self.assertEqual(runtime_valid, expected)

    def test_listener_round_trip_is_canonical(self) -> None:
        lease = ListenerLease(**BASE_VALUE)
        expected_json = _as_bytes(lease.as_dict())
        self.assertEqual(lease.to_json(), expected_json)
        self.assertEqual(ListenerLease.from_json(expected_json), lease)
        self.assertEqual(ListenerLease.from_json(expected_json.decode("utf-8")), lease)

    def test_capability_round_trip_is_canonical(self) -> None:
        record = CapabilityRegistration(**BASE_VALUE)
        expected_json = _as_bytes(record.as_dict())
        self.assertEqual(record.to_json(), expected_json)
        self.assertEqual(CapabilityRegistration.from_json(expected_json), record)

    def test_listener_stable_identity_fields(self) -> None:
        lease = ListenerLease(
            schema_version=1,
            service_id="omni",
            build_id="build-001",
            instance_id="instance-001",
            capability_id="capability-001",
            generation=1,
            expiry=1000,
            endpoint=VALID_ENDPOINT,
        )
        self.assertEqual(
            lease.as_dict(),
            {
                "schema_version": 1,
                "service_id": "omni",
                "build_id": "build-001",
                "instance_id": "instance-001",
                "capability_id": "capability-001",
                "generation": 1,
                "expiry": 1000,
                "endpoint": VALID_ENDPOINT,
            },
        )
        self.assertIsInstance(lease.endpoint.host, str)

    def test_capability_schema_fields_stable(self) -> None:
        record = CapabilityRegistration(
            schema_version=1,
            service_id="video_maker",
            build_id="build-xyz",
            instance_id="instance-007",
            capability_id="audio-transcoder",
            generation=11,
            expiry=2000000000,
            endpoint=VALID_ENDPOINT,
        )
        self.assertEqual(
            (record.service_id, record.build_id, record.instance_id, record.capability_id),
            ("video_maker", "build-xyz", "instance-007", "audio-transcoder"),
        )

    def test_generation_and_expiry_float_inputs_are_normalized(self) -> None:
        lease = ListenerLease(
            schema_version=1.0,
            service_id="tq",
            build_id="build-001",
            instance_id="instance-001",
            capability_id="capability-001",
            generation=3.0,
            expiry=4.0,
            endpoint=VALID_ENDPOINT,
        )
        self.assertIsInstance(lease.schema_version, int)
        self.assertIsInstance(lease.generation, int)
        self.assertIsInstance(lease.expiry, int)

    def test_loopback_tcp_endpoint_validation(self) -> None:
        invalid_host = dict(BASE_VALUE, endpoint={"host": "192.168.1.5", "port": 18443})
        issues = validate_internal_listener_lease(invalid_host)
        self.assertIn(
            "$.endpoint.host: must be one of 127.0.0.1, localhost, ::1",
            issues,
        )
        self.assertTrue(_schema_rejects(LISTENER_SCHEMA_PATH, invalid_host))

        invalid_port = dict(
            BASE_VALUE,
            endpoint={"host": "127.0.0.1", "port": 70000},
        )
        issues = validate_internal_listener_lease(invalid_port)
        self.assertIn("$.endpoint.port: must be less than or equal to 65535", issues)

        missing_port = dict(
            BASE_VALUE,
            endpoint={"host": "127.0.0.1"},
        )
        issues = validate_internal_listener_lease(missing_port)
        self.assertIn("$.endpoint.port: is required", issues)

    def test_unknown_and_malformed_fields(self) -> None:
        for field in BASE_VALUE:
            payload = dict(BASE_VALUE)
            payload.pop(field)
            with self.subTest(field=field):
                self.assertIn(f"$.{field}: is required", validate_internal_listener_lease(payload))

        unknown = dict(BASE_VALUE, unexpected="bad")
        self.assertEqual(validate_internal_listener_lease(unknown), ("$.unexpected: unexpected field",))
        self.assertEqual(validate_capability_registration(unknown), ("$.unexpected: unexpected field",))
        malformed = {1: "bad", **BASE_VALUE}
        self.assertEqual(validate_internal_listener_lease(malformed), ("$: object field names must be strings",))
        self.assertEqual(validate_capability_registration(malformed), ("$: object field names must be strings",))

    def test_validator_rejects_malformed_payloads(self) -> None:
        self.assertEqual(
            validate_internal_listener_lease([]),
            ("$: must be a internal listener lease object",),
        )
        self.assertEqual(
            validate_capability_registration([]),
            ("$: must be a capability registration object",),
        )

    def test_schema_rejects_unknown_or_malformed_payloads(self) -> None:
        self.assertTrue(_schema_rejects(LISTENER_SCHEMA_PATH, []))
        self.assertTrue(_schema_rejects(CAPABILITY_SCHEMA_PATH, []))
        malformed = dict(BASE_VALUE, schema_version="1")
        self.assertTrue(_schema_rejects(LISTENER_SCHEMA_PATH, malformed))
        self.assertTrue(_schema_rejects(CAPABILITY_SCHEMA_PATH, malformed))
        self.assertTrue(_schema_rejects(LISTENER_SCHEMA_PATH, {"schema_version": 1, **{k: v for k, v in BASE_VALUE.items() if k not in ("schema_version","service_id")}, "service_id": 1}))
        self.assertTrue(_schema_rejects(CAPABILITY_SCHEMA_PATH, {"schema_version": 1, **{k: v for k, v in BASE_VALUE.items() if k not in ("schema_version","service_id")}, "service_id": 1}))
