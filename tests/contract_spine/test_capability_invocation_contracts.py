"""Unit tests for :mod:`agent_rocko.contract_spine.capability_invocation`."""

from __future__ import annotations

import json
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine import (
    CAPABILITY_INVOCATION_SCHEMA_VERSION,
    CapabilityInvocation,
    validate_capability_invocation,
)
from agent_rocko.contract_spine import (
    CAPABILITY_INVOCATION_SCHEMA_VERSION as ContractCapabilityInvocationSchemaVersion,
    CapabilityInvocation as ContractCapabilityInvocation,
    validate_capability_invocation as contract_validate_capability_invocation,
)


SCHEMA_PATH = REPO_ROOT / "contracts" / "spine" / "capability-invocation.schema.json"
VALID_INVOCATION = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-001",
    "instance_id": "instance-001",
    "capability_id": "capability-001",
    "invocation_id": "invocation-001",
    "payload": {"foo": "bar"},
}


class _FirstInvalidKey:
    pass


class _SecondInvalidKey:
    pass


class _CustomString(str):
    pass


class _CustomInteger(int):
    pass


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _schema_rejects(payload: object) -> bool:
    return not Draft202012Validator(_load_schema()).is_valid(payload)


def _as_json(payload: dict) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=False,
        separators=(",", ":"),
    ).encode("utf-8")


class CapabilityInvocationContractTests(unittest.TestCase):
    def test_schema_invariants_and_exports(self) -> None:
        schema = _load_schema()
        Draft202012Validator.check_schema(schema)

        self.assertEqual(
            schema["required"],
            [
                "schema_version",
                "service_id",
                "build_id",
                "instance_id",
                "capability_id",
                "invocation_id",
                "payload",
            ],
        )
        self.assertEqual(
            schema["properties"]["schema_version"],
            {"type": "integer", "const": 1},
        )
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["payload"]["type"], "object")

        self.assertEqual(CAPABILITY_INVOCATION_SCHEMA_VERSION, 1)
        self.assertEqual(
            CAPABILITY_INVOCATION_SCHEMA_VERSION,
            ContractCapabilityInvocationSchemaVersion,
        )
        self.assertIs(CapabilityInvocation, ContractCapabilityInvocation)
        self.assertIs(
            validate_capability_invocation,
            contract_validate_capability_invocation,
        )

    def test_schema_and_runtime_parity(self) -> None:
        for candidate, expected in (
            (1, True),
            (1.0, True),
            (True, False),
            (2, False),
            ("1", False),
            (None, False),
            (float("nan"), False),
            (float("inf"), False),
            (-float("inf"), False),
        ):
            payload = dict(VALID_INVOCATION)
            if candidate is None:
                payload.pop("schema_version")
            else:
                payload["schema_version"] = candidate

            runtime_valid = validate_capability_invocation(payload) == ()
            schema_valid = not _schema_rejects(payload)
            self.assertEqual(runtime_valid, expected)
            self.assertEqual(runtime_valid, schema_valid)

    def test_round_trip_is_deterministic(self) -> None:
        request = CapabilityInvocation(**VALID_INVOCATION)
        expected_json = _as_json(request.as_dict())
        self.assertEqual(request.to_json(), expected_json)
        self.assertEqual(request.as_dict(), VALID_INVOCATION)
        self.assertEqual(CapabilityInvocation.from_json(expected_json), request)
        self.assertEqual(CapabilityInvocation.from_json(expected_json.decode("utf-8")), request)
        self.assertEqual(CapabilityInvocation.from_dict(json.loads(expected_json)), request)

    def test_mutating_source_payload_is_isolated(self) -> None:
        source_payload = {
            "simple": 1,
            "nested": {"count": 1},
            "nested_list": [1, 2],
        }
        request = CapabilityInvocation(
            schema_version=1,
            service_id="tq",
            build_id="build-001",
            instance_id="instance-001",
            capability_id="capability-001",
            invocation_id="invocation-001",
            payload=source_payload,
        )

        source_payload["simple"] = 2
        source_payload["nested"]["count"] = 2
        source_payload["nested_list"].append(3)

        self.assertEqual(request.as_dict()["payload"], {
            "simple": 1,
            "nested": {"count": 1},
            "nested_list": [1, 2],
        })
        self.assertEqual(request.to_json(), _as_json(request.as_dict()))

    def test_mutating_instance_payload_is_rejected(self) -> None:
        request = CapabilityInvocation(
            schema_version=1,
            service_id="tq",
            build_id="build-001",
            instance_id="instance-001",
            capability_id="capability-001",
            invocation_id="invocation-001",
            payload={"nested": {"count": 1}, "nested_list": [1, 2]},
        )

        with self.assertRaises(TypeError):
            request.payload["nested"] = {"count": 2}
        with self.assertRaises(TypeError):
            request.payload["nested"]["count"] = 2
        with self.assertRaises(TypeError):
            request.payload["nested_list"][0] = 2

    def test_payload_accepts_valid_json_native_tree(self) -> None:
        payload = dict(VALID_INVOCATION)
        payload["payload"] = {
            "null_value": None,
            "boolean": True,
            "integer": 5,
            "finite_float": 1.5,
            "text": "ok",
            "nested": {
                "items": [1, "two", {"enabled": False, "none": None}],
            },
        }
        self.assertEqual(validate_capability_invocation(payload), ())
        request = CapabilityInvocation(**payload)
        self.assertEqual(request.payload["nested"]["items"][2]["enabled"], False)

    def test_payload_rejects_unsafe_values_with_deterministic_paths(self) -> None:
        payload = dict(VALID_INVOCATION)
        payload["payload"] = {
            "bad_tuple": (1, 2),
            "bad_set": {3, 4},
            "bad_bytes": b"hello",
            "bad_object": object(),
            "bad_float": float("nan"),
            "bad_keyed": {1: "one", "ok": 2},
            "nested_list": [float("inf"), {"inner_set": {5, 6}}],
        }
        issues = validate_capability_invocation(payload)

        self.assertIn("$.payload.bad_tuple: must be a JSON-native value", issues)
        self.assertIn("$.payload.bad_set: must be a JSON-native value", issues)
        self.assertIn("$.payload.bad_bytes: must be a JSON-native value", issues)
        self.assertIn("$.payload.bad_object: must be a JSON-native value", issues)
        self.assertIn("$.payload.bad_float: must be a finite number", issues)
        self.assertIn("$.payload.bad_keyed[1]: key must be a string", issues)
        self.assertIn("$.payload.nested_list[0]: must be a finite number", issues)
        self.assertIn("$.payload.nested_list[1].inner_set: must be a JSON-native value", issues)

    def test_payload_rejects_cycles_at_first_deterministic_path(self) -> None:
        self_referential_dict: dict[str, object] = {}
        self_referential_dict["self"] = self_referential_dict
        self_referential_list: list[object] = []
        self_referential_list.append(self_referential_list)

        for cyclic, path in (
            (self_referential_dict, "$.payload.self"),
            ({"items": self_referential_list}, "$.payload.items[0]"),
        ):
            payload = {**VALID_INVOCATION, "payload": cyclic}
            self.assertEqual(
                validate_capability_invocation(payload),
                (f"{path}: cyclic reference",),
            )
            with self.assertRaises(ValueError) as raised:
                CapabilityInvocation(**payload)
            self.assertEqual(str(raised.exception), f"{path}: cyclic reference")

    def test_payload_rejects_mutual_cycles_but_allows_shared_acyclic_values(self) -> None:
        recursive_dict: dict[str, object] = {}
        recursive_list: list[object] = [recursive_dict]
        recursive_dict["items"] = recursive_list
        recursive_payload = {**VALID_INVOCATION, "payload": recursive_dict}
        self.assertEqual(
            validate_capability_invocation(recursive_payload),
            ("$.payload.items[0]: cyclic reference",),
        )

        shared = {"value": 1}
        valid_payload = {**VALID_INVOCATION, "payload": {"a": shared, "b": shared}}
        self.assertEqual(validate_capability_invocation(valid_payload), ())
        self.assertEqual(CapabilityInvocation(**valid_payload).as_dict()["payload"], {
            "a": {"value": 1},
            "b": {"value": 1},
        })

    def test_payload_rejects_custom_scalar_subclasses(self) -> None:
        payload = {**VALID_INVOCATION, "payload": {
            "custom_string": _CustomString("text"),
            "custom_integer": _CustomInteger(1),
            _CustomString("custom_key"): "value",
        }}
        issues = validate_capability_invocation(payload)
        self.assertIn("$.payload.custom_string: must be a JSON-native value", issues)
        self.assertIn("$.payload.custom_integer: must be a JSON-native value", issues)
        self.assertIn("$.payload.custom_key: key must be a string", issues)

    def test_custom_mapping_key_diagnostics_are_address_free_and_ordered(self) -> None:
        def make_payload(reverse: bool) -> dict:
            keys = [_FirstInvalidKey(), _SecondInvalidKey()]
            if reverse:
                keys.reverse()
            invalid = {keys[0]: float("nan"), keys[1]: float("inf")}
            payload = dict(VALID_INVOCATION)
            payload["payload"] = invalid
            return payload

        first = validate_capability_invocation(make_payload(False))
        second = validate_capability_invocation(make_payload(True))

        self.assertEqual(first, second)
        first_key = f"<{_FirstInvalidKey.__module__}.{_FirstInvalidKey.__qualname__}>"
        second_key = f"<{_SecondInvalidKey.__module__}.{_SecondInvalidKey.__qualname__}>"
        self.assertEqual(
            first,
            (
                f'$.payload["{first_key}"]: key must be a string',
                f'$.payload["{first_key}"]: must be a finite number',
                f'$.payload["{second_key}"]: key must be a string',
                f'$.payload["{second_key}"]: must be a finite number',
            ),
        )
        self.assertNotIn("0x", " ".join(first))

    def test_mutating_as_dict_result_is_isolated(self) -> None:
        request = CapabilityInvocation(
            schema_version=1,
            service_id="tq",
            build_id="build-001",
            instance_id="instance-001",
            capability_id="capability-001",
            invocation_id="invocation-001",
            payload={"nested": {"count": 1}, "nested_list": [1, 2]},
        )
        mapped = request.as_dict()
        mapped["schema_version"] = 2
        mapped["payload"]["nested"]["count"] = 3
        mapped["payload"]["nested_list"].append(3)

        self.assertEqual(request.payload["nested"]["count"], 1)
        self.assertEqual(request.payload["nested_list"][0], 1)
        self.assertEqual(request.as_dict()["payload"], {
            "nested": {"count": 1},
            "nested_list": [1, 2],
        })
        first = request.as_dict()["payload"]
        second = request.as_dict()["payload"]
        self.assertIsNot(first, second)
        self.assertEqual(first, second)

    def test_nested_round_trip_is_deterministic(self) -> None:
        request = CapabilityInvocation(
            schema_version=1,
            service_id="tq",
            build_id="build-001",
            instance_id="instance-001",
            capability_id="capability-001",
            invocation_id="invocation-001",
            payload={"nested": {"count": 1}, "nested_list": [1, 2]},
        )
        payload_dict = request.as_dict()
        expected_json = _as_json(payload_dict)
        payload_loaded = json.loads(expected_json)

        self.assertEqual(request.to_json(), expected_json)
        self.assertEqual(CapabilityInvocation.from_json(expected_json), request)
        self.assertEqual(CapabilityInvocation.from_json(expected_json.decode("utf-8")), request)
        self.assertEqual(CapabilityInvocation.from_dict(payload_loaded), request)

    def test_model_is_immutable(self) -> None:
        invocation = CapabilityInvocation(**VALID_INVOCATION)
        with self.assertRaises(FrozenInstanceError):
            invocation.invocation_id = "replacement"
        with self.assertRaises(FrozenInstanceError):
            invocation.payload = {"replacement": True}

    def test_recursive_payload_is_frozen(self) -> None:
        request = CapabilityInvocation(
            schema_version=1,
            service_id="tq",
            build_id="build-001",
            instance_id="instance-001",
            capability_id="capability-001",
            invocation_id="invocation-001",
            payload={"nested": {"count": 1}, "nested_list": [1, 2]},
        )

        self.assertIsInstance(request.payload, MappingProxyType)
        self.assertIsInstance(request.payload["nested"], MappingProxyType)
        self.assertIsInstance(request.payload["nested_list"], tuple)

        with self.assertRaises(TypeError):
            request.payload["nested"]["count"] = 2
        with self.assertRaises(TypeError):
            request.payload["nested_list"][0] = 2

    def test_to_json_rejects_non_finite_values_defensively(self) -> None:
        request = object.__new__(CapabilityInvocation)
        object.__setattr__(request, "schema_version", 1)
        object.__setattr__(request, "service_id", "tq")
        object.__setattr__(request, "build_id", "build-001")
        object.__setattr__(request, "instance_id", "instance-001")
        object.__setattr__(request, "capability_id", "capability-001")
        object.__setattr__(request, "invocation_id", "invocation-001")
        object.__setattr__(request, "payload", MappingProxyType({"value": float("nan")}))

        with self.assertRaises(ValueError):
            request.to_json()

    def test_rejects_missing_unknown_and_malformed_identifiers(self) -> None:
        for field in VALID_INVOCATION:
            payload = dict(VALID_INVOCATION)
            payload.pop(field)
            issues = validate_capability_invocation(payload)
            self.assertIn(f"$.{field}: is required", issues)
            self.assertTrue(_schema_rejects(payload))

        unknown = {**VALID_INVOCATION, "unexpected": "bad"}
        self.assertEqual(
            validate_capability_invocation(unknown),
            ("$.unexpected: unexpected field",),
        )

        malformed = dict(VALID_INVOCATION)
        malformed["service_id"] = "invalid"
        malformed["capability_id"] = ""
        malformed["invocation_id"] = ""
        malformed["payload"] = []
        issues = validate_capability_invocation(malformed)
        self.assertIn("$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker", issues)
        self.assertIn("$.capability_id: must be a nonempty string", issues)
        self.assertIn("$.invocation_id: must be a nonempty string", issues)
        self.assertIn("$.payload: must be an object", issues)
        self.assertTrue(_schema_rejects(malformed))
