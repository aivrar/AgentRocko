"""Unit tests for resource lease contracts and authority lifecycle transitions."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry
from referencing.jsonschema import DRAFT202012
from referencing import Resource

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko import legacy_api as rocko
from agent_rocko.legacy_api import (
    IssuedResourceLease,
    LeaseCleanupAttribution,
    LeaseLifecycleStatus,
    LeaseTransitionInput,
    LeaseTransitionOutcome,
    ResourceLeaseAuthorityState,
    ReservationRecord,
    LEASE_CLEANUP_METHODS,
    LEASE_LIFECYCLE_STATES,
    LEASE_TRANSITION_OBSERVATIONS,
    LEASE_TRANSITION_OUTCOMES,
    RESOURCE_LEASE_SCHEMA_VERSION,
    validate_issued_resource_lease,
    validate_lease_cleanup_attribution,
    validate_lease_lifecycle_status,
    validate_lease_transition_input,
    issue_lease,
    renew_lease,
    revoke_lease,
    expire_lease,
)

import agent_rocko.resource_authority as resource_authority
import agent_rocko.resource_contracts as resource_contracts
import agent_rocko.internal_listener_authority as listener_authority
import agent_rocko.resource_lease_authority as lease_authority
import agent_rocko.resource_lease_contracts as lease_contracts


RESOURCE_LEASE_SCHEMA_PATH = (
    REPO_ROOT / "contracts" / "foundation" / "resource-lease.schema.json"
)
SCHEMA_ROOT = REPO_ROOT / "contracts" / "foundation"


def _load_schema(path: Path) -> dict[str, object]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _schema_uri(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _build_schema_registry() -> Registry:
    resources = (
        (
            _schema_uri(schema_path),
            Resource.from_contents(_load_schema(schema_path), default_specification=DRAFT202012),
        )
        for schema_path in SCHEMA_ROOT.glob("*.schema.json")
    )
    return Registry().with_resources(resources)


_SCHEMA_REGISTRY = _build_schema_registry()


def _schema_with_id(schema: dict[str, object], path: Path) -> dict[str, object]:
    copied = dict(schema)
    copied.setdefault("$id", _schema_uri(path))
    return copied


def _schema_validator(schema: dict[str, object], path: Path) -> Draft202012Validator:
    return Draft202012Validator(_schema_with_id(schema, path), registry=_SCHEMA_REGISTRY)


def _definition_validator(definition_name: str) -> Draft202012Validator:
    schema = _load_schema(RESOURCE_LEASE_SCHEMA_PATH)
    wrapped = {
        "$id": _schema_uri(RESOURCE_LEASE_SCHEMA_PATH),
        "$ref": f"#/$defs/{definition_name}",
        "$defs": schema["$defs"],
    }
    return Draft202012Validator(wrapped, registry=_SCHEMA_REGISTRY)


def _canonical_json(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=False, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def _vector_payload(**overrides: int | str | dict[str, int]) -> dict[str, object]:
    payload: dict[str, object] = {
        "cpu_millicores": 1_250,
        "ram_bytes": 2_000_000,
        "process_slots": 4,
        "io_read_bytes_per_second": 64_000,
        "io_write_bytes_per_second": 32_000,
        "vram_bytes_by_device": {"cuda0": 16_000_000},
        "network_receive_bytes_per_second": 0,
        "network_send_bytes_per_second": 0,
        "provider_slots_by_provider": {},
    }
    payload.update(overrides)
    return payload


def _record_payload(
    *,
    record_id: str,
    request_id: str,
    admission_class: str = "batch",
    reserved: dict[str, object] | None = None,
) -> dict[str, object]:
    payload = {
        "record_id": record_id,
        "request_id": request_id,
        "admission_class": {"name": admission_class},
        "reserved": dict(reserved) if reserved is not None else _vector_payload(),
    }
    return payload


def _transition_input_payload(
    *,
    lease_id: str,
    record_id: str,
    request_id: str,
    observation: str,
    expiry: int,
    extras: dict[str, object] | None = None,
) -> dict[str, object]:
    input_payload: dict[str, object] = {
        "reservation_record_id": record_id,
        "reservation_request_id": request_id,
        "lease_id": lease_id,
    }
    if extras:
        input_payload.update(extras)
    return {
        "observation": observation,
        "input": input_payload,
        "expiry": expiry,
    }


def _lifecycle_status_payload(
    *,
    state: str,
    expiry: int,
    transition_observation: dict[str, object],
    transition_outcome: dict[str, object] | None = None,
    cleanup_attribution: dict[str, object] | None = None,
) -> dict[str, object]:
    payload = {
        "state": state,
        "expiry": expiry,
        "transition_observation": dict(transition_observation),
    }
    if transition_outcome is not None:
        payload["transition_outcome"] = dict(transition_outcome)
    if cleanup_attribution is not None:
        payload["cleanup_attribution"] = dict(cleanup_attribution)
    return payload


def _issued_payload(
    *,
    lease_id: str,
    record: dict[str, object],
    expiry: int,
    transition_observation: dict[str, object],
    transition_outcome: dict[str, object] | None = None,
    cleanup_attribution: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "schema_version": RESOURCE_LEASE_SCHEMA_VERSION,
        "lease_id": lease_id,
        "reservation_record": dict(record),
        "lifecycle_status": _lifecycle_status_payload(
            state="active" if transition_outcome is None and cleanup_attribution is None else "terminal",
            expiry=expiry,
            transition_observation=transition_observation,
            transition_outcome=transition_outcome,
            cleanup_attribution=cleanup_attribution,
        ),
    }


def _record_from_payload(payload: dict[str, object]) -> ReservationRecord:
    return ReservationRecord.from_dict(payload)


def _reference_details(record: ReservationRecord, lease_id: str) -> dict[str, str]:
    reserved = record.reserved
    details: dict[str, str] = {
        "lease_id": lease_id,
        "reservation_record_id": record.record_id,
        "reservation_request_id": record.request_id,
        "reservation_admission_class": record.admission_class.name,
        "reserved_cpu_millicores": str(reserved.cpu_millicores),
        "reserved_ram_bytes": str(reserved.ram_bytes),
        "reserved_process_slots": str(reserved.process_slots),
        "reserved_io_read_bytes_per_second": str(reserved.io_read_bytes_per_second),
        "reserved_io_write_bytes_per_second": str(reserved.io_write_bytes_per_second),
    }
    for device in sorted(reserved.vram_bytes_by_device):
        details[f"reserved_vram.{device}"] = str(reserved.vram_bytes_by_device[device])
    return details


class ResourceLeaseAuthorityTests(unittest.TestCase):
    maxDiff = None

    def test_public_exports_include_resource_lease_and_resource_admission_surface(self):
        lease_exports = (
            "LEASE_CLEANUP_METHODS",
            "LEASE_LIFECYCLE_STATES",
            "LEASE_TRANSITION_OBSERVATIONS",
            "LEASE_TRANSITION_OUTCOMES",
            "RESOURCE_LEASE_SCHEMA_VERSION",
            "IssuedResourceLease",
            "LeaseCleanupAttribution",
            "LeaseLifecycleStatus",
            "LeaseTransitionInput",
            "LeaseTransitionOutcome",
            "validate_issued_resource_lease",
            "validate_lease_cleanup_attribution",
            "validate_lease_lifecycle_status",
            "validate_lease_transition_input",
            "validate_lease_transition_outcome",
            "ResourceLeaseAuthorityState",
            "issue_lease",
            "renew_lease",
            "revoke_lease",
            "expire_lease",
            "lease_authority_from_dict",
            "lease_authority_to_dict",
        )
        listener_authority_exports = (
            "reserve_listener",
            "release_listener",
        )
        admission_exports = (
            "AdmissionClass",
            "AdmissionDecision",
            "ResourceBudget",
            "ResourceVector",
            "ReservationRecord",
            "ReservationRequest",
            "ResourceAuthorityState",
            "validate_admission_class",
            "validate_admission_decision",
            "validate_resource_budget",
            "validate_resource_vector",
            "validate_reservation_record",
            "validate_reservation_request",
            "from_dict",
            "to_dict",
        )

        for name in lease_exports:
            self.assertIn(name, dir(rocko))

        for name in admission_exports:
            self.assertIn(name, dir(rocko))

        for name in listener_authority_exports:
            self.assertIn(name, dir(rocko))

        for name in lease_exports:
            if name == "lease_authority_from_dict":
                self.assertIs(getattr(rocko, name), lease_authority.from_dict)
            elif name == "lease_authority_to_dict":
                self.assertIs(getattr(rocko, name), lease_authority.to_dict)
            elif hasattr(lease_contracts, name):
                self.assertIs(getattr(rocko, name), getattr(lease_contracts, name))
            else:
                self.assertIs(getattr(rocko, name), globals()[name])

        self.assertIs(rocko.AdmissionClass, resource_contracts.AdmissionClass)
        self.assertIs(rocko.AdmissionDecision, resource_contracts.AdmissionDecision)
        self.assertIs(rocko.ResourceVector, resource_contracts.ResourceVector)
        self.assertIs(rocko.validate_admission_class, resource_contracts.validate_admission_class)
        self.assertIs(rocko.validate_admission_decision, resource_contracts.validate_admission_decision)
        self.assertIs(rocko.validate_resource_vector, resource_contracts.validate_resource_vector)
        self.assertIs(rocko.validate_reservation_record, resource_contracts.validate_reservation_record)
        self.assertIs(rocko.validate_reservation_request, resource_contracts.validate_reservation_request)
        self.assertIs(rocko.ResourceAuthorityState, resource_authority.ResourceAuthorityState)
        self.assertIs(rocko.reserve, resource_authority.reserve)
        self.assertIs(rocko.release, resource_authority.release)
        self.assertIs(rocko.resource_reserve, resource_authority.reserve)
        self.assertIs(rocko.resource_release, resource_authority.release)
        self.assertIs(rocko.reserve_listener, listener_authority.reserve)
        self.assertIs(rocko.release_listener, listener_authority.release)
        self.assertIs(rocko.from_dict, resource_authority.from_dict)
        self.assertIs(rocko.to_dict, resource_authority.to_dict)

    def test_resource_lease_schema_invariants_and_union(self):
        schema = _load_schema(RESOURCE_LEASE_SCHEMA_PATH)
        Draft202012Validator.check_schema(_schema_with_id(schema, RESOURCE_LEASE_SCHEMA_PATH))

        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(
            schema["$defs"]["issued_resource_lease"]["required"],
            ["schema_version", "lease_id", "reservation_record", "lifecycle_status"],
        )
        self.assertEqual(
            schema["$defs"]["lease_lifecycle_status"]["required"],
            ["state", "expiry", "transition_observation"],
        )
        self.assertEqual(
            schema["$defs"]["lease_transition_input"]["required"],
            ["observation", "input", "expiry"],
        )
        self.assertEqual(
            schema["$defs"]["lease_transition_outcome"]["required"],
            ["outcome"],
        )
        self.assertEqual(
            schema["$defs"]["lease_cleanup_attribution"]["required"],
            [
                "attributed_to",
                "attribution_id",
                "reason",
                "method",
                "details",
            ],
        )
        self.assertEqual(
            schema["$defs"]["lease_cleanup_attribution"]["properties"]["reason"],
            {"$ref": "#/$defs/lease_cleanup_reason"},
        )
        self.assertEqual(
            schema["$defs"]["lease_cleanup_reason"],
            {"type": "string", "minLength": 1},
        )
        self.assertEqual(
            schema["$defs"]["issued_resource_lease"]["properties"]["schema_version"]["const"],
            RESOURCE_LEASE_SCHEMA_VERSION,
        )
        self.assertFalse(schema["$defs"]["issued_resource_lease"]["additionalProperties"])
        self.assertEqual(schema["$defs"]["issued_resource_lease"]["properties"]["reservation_record"]["$ref"], "resource-admission.schema.json#/$defs/reservation_record")
        self.assertEqual(schema["$defs"]["lease_transition_input"]["properties"]["observation"]["enum"], list(LEASE_TRANSITION_OBSERVATIONS))
        self.assertEqual(schema["$defs"]["lease_cleanup_attribution"]["properties"]["method"]["enum"], list(LEASE_CLEANUP_METHODS))
        self.assertEqual(schema["$defs"]["lease_lifecycle_status"]["properties"]["state"]["enum"], list(LEASE_LIFECYCLE_STATES))
        self.assertEqual(schema["$defs"]["lease_transition_outcome"]["properties"]["outcome"]["enum"], list(LEASE_TRANSITION_OUTCOMES))

    def test_schema_and_runtime_validator_agreement_for_representative_payloads(self):
        issued_validator = _definition_validator("issued_resource_lease")
        transition_input_validator = _definition_validator("lease_transition_input")
        lifecycle_validator = _definition_validator("lease_lifecycle_status")
        cleanup_reason_validator = _definition_validator("lease_cleanup_reason")

        base_record = _record_payload(record_id="record-001", request_id="request-001")
        base_transition = _transition_input_payload(
            lease_id="lease-001",
            record_id="record-001",
            request_id="request-001",
            observation="dependency_ready",
            expiry=300,
        )
        base_issued = _issued_payload(
            lease_id="lease-001",
            record=base_record,
            expiry=300,
            transition_observation=base_transition,
        )

        agreement_cases = (
            ("issued lease valid", base_issued, validate_issued_resource_lease, issued_validator, True),
            (
                "issued lease unknown field",
                {**base_issued, "unexpected": "bad"},
                validate_issued_resource_lease,
                issued_validator,
                False,
            ),
            (
                "issued lease missing reservation record",
                {k: v for k, v in base_issued.items() if k != "reservation_record"},
                validate_issued_resource_lease,
                issued_validator,
                False,
            ),
            (
                "issued lease malformed identity",
                _issued_payload(
                    lease_id="lease-001",
                    record=_record_payload(
                        record_id="",
                        request_id="request-001",
                        reserved=_vector_payload(),
                    ),
                    expiry=300,
                    transition_observation=base_transition,
                ),
                validate_issued_resource_lease,
                issued_validator,
                False,
            ),
            (
                "issued lease bool-as-int schema version",
                {
                    **{k: v for k, v in base_issued.items() if k != "schema_version"},
                    "schema_version": True,
                },
                validate_issued_resource_lease,
                issued_validator,
                False,
            ),
            ("transition input valid", base_transition, validate_lease_transition_input, transition_input_validator, True),
            (
                "transition input invalid observation",
                {**base_transition, "observation": "invalid"},
                validate_lease_transition_input,
                transition_input_validator,
                False,
            ),
            (
                "transition input bool-as-int expiry",
                {**base_transition, "expiry": True},
                validate_lease_transition_input,
                transition_input_validator,
                False,
            ),
            (
                "transition input zero expiry",
                {**base_transition, "expiry": 0},
                validate_lease_transition_input,
                transition_input_validator,
                False,
            ),
            (
                "lifecycle status valid",
                _lifecycle_status_payload(
                    state="active",
                    expiry=300,
                    transition_observation=base_transition,
                ),
                validate_lease_lifecycle_status,
                lifecycle_validator,
                True,
            ),
            (
                "lifecycle status inconsistent active with outcome",
                _lifecycle_status_payload(
                    state="active",
                    expiry=300,
                    transition_observation=base_transition,
                    transition_outcome={"outcome": "completed"},
                ),
                validate_lease_lifecycle_status,
                lifecycle_validator,
                False,
            ),
            (
                "lifecycle status terminal requires cleanup and outcome",
                {
                    "state": "terminal",
                    "expiry": 300,
                    "transition_observation": base_transition,
                },
                validate_lease_lifecycle_status,
                lifecycle_validator,
                False,
            ),
            ("cleanup reason valid", "timer_elapsed", lease_contracts.validate_lease_cleanup_reason, cleanup_reason_validator, True),
            ("cleanup reason empty", "", lease_contracts.validate_lease_cleanup_reason, cleanup_reason_validator, False),
            ("cleanup reason wrong-type", 0, lease_contracts.validate_lease_cleanup_reason, cleanup_reason_validator, False),
        )

        for label, payload, check, schema_validator, expected_valid in agreement_cases:
            with self.subTest(label=label):
                runtime_ok = check(copy.deepcopy(payload)) == ()
                schema_ok = schema_validator.is_valid(payload)
                self.assertEqual(runtime_ok, schema_ok)
                self.assertEqual(runtime_ok, expected_valid)

        with self.subTest(label="unknown transitions return no terminal outcomes for payload"):
            self.assertEqual(
                validate_lease_transition_input({**base_transition, "observation": "invalid"})[0],
                "$.observation: must be one of dependency_ready, release_requested, release_confirmed, expiry_reached, forced_revoke",
            )

    def test_contract_round_trips_are_canonical_and_deterministic(self):
        transition_payload = _transition_input_payload(
            lease_id="lease-roundtrip",
            record_id="record-roundtrip",
            request_id="request-roundtrip",
            observation="dependency_ready",
            expiry=500,
            extras={"trigger": "authority"},
        )
        transition = LeaseTransitionInput.from_dict(transition_payload)
        self.assertEqual(transition.as_dict(), transition_payload)
        transition_json = _canonical_json(transition_payload)
        self.assertEqual(transition.to_json(), transition_json)
        self.assertEqual(LeaseTransitionInput.from_json(transition_json), transition)
        self.assertEqual(LeaseTransitionInput.from_json(transition_json.decode("utf-8")), transition)

        outcome_payload = {"outcome": "completed"}
        outcome = LeaseTransitionOutcome.from_dict(outcome_payload)
        self.assertEqual(outcome.as_dict(), outcome_payload)
        outcome_json = _canonical_json(outcome_payload)
        self.assertEqual(outcome.to_json(), outcome_json)
        self.assertEqual(LeaseTransitionOutcome.from_json(outcome_json), outcome)
        self.assertEqual(LeaseTransitionOutcome.from_json(outcome_json.decode("utf-8")), outcome)

        cleanup_reason = lease_contracts.LeaseCleanupReason.from_dict("timer_elapsed")
        self.assertEqual(cleanup_reason.as_dict(), "timer_elapsed")
        cleanup_reason_json = _canonical_json(cleanup_reason.as_dict())
        self.assertEqual(cleanup_reason.to_json(), cleanup_reason_json)
        self.assertEqual(lease_contracts.LeaseCleanupReason.from_json(cleanup_reason_json), cleanup_reason)
        self.assertEqual(lease_contracts.LeaseCleanupReason.from_json(cleanup_reason_json.decode("utf-8")), cleanup_reason)

        attribution_payload = {
            "attributed_to": "resource-allocator",
            "attribution_id": "manual-001",
            "reason": "manual-allocation",
            "method": "manual",
            "details": {"requested_by": "operator"},
        }
        attribution = LeaseCleanupAttribution.from_dict(attribution_payload)
        self.assertEqual(attribution.as_dict(), attribution_payload)
        attribution_json = _canonical_json(attribution_payload)
        self.assertEqual(attribution.to_json(), attribution_json)
        self.assertEqual(LeaseCleanupAttribution.from_json(attribution_json), attribution)

        lifecycle_payload = _lifecycle_status_payload(
            state="active",
            expiry=500,
            transition_observation=transition_payload,
        )
        lifecycle = LeaseLifecycleStatus.from_dict(lifecycle_payload)
        self.assertEqual(lifecycle.as_dict(), lifecycle_payload)
        lifecycle_json = _canonical_json(lifecycle_payload)
        self.assertEqual(lifecycle.to_json(), lifecycle_json)
        self.assertEqual(LeaseLifecycleStatus.from_json(lifecycle_json), lifecycle)

        record_payload = _record_payload(
            record_id="record-roundtrip",
            request_id="request-roundtrip",
            reserved=_vector_payload(cpu_millicores=500),
        )
        lease_payload = _issued_payload(
            lease_id="lease-roundtrip",
            record=record_payload,
            expiry=500,
            transition_observation=transition_payload,
        )
        lease = IssuedResourceLease.from_dict(lease_payload)
        self.assertEqual(lease.as_dict(), lease_payload)
        lease_json = _canonical_json(lease_payload)
        self.assertEqual(lease.to_json(), lease_json)
        self.assertEqual(IssuedResourceLease.from_json(lease_json), lease)

        state_payload_unsorted = {
            "leases": {
                "lease-zzz": _issued_payload(
                    lease_id="lease-zzz",
                    record=_record_payload(record_id="record-zzz", request_id="request-zzz"),
                    expiry=501,
                    transition_observation=transition_payload,
                ),
                "lease-aaa": _issued_payload(
                    lease_id="lease-aaa",
                    record=_record_payload(record_id="record-aaa", request_id="request-aaa"),
                    expiry=502,
                    transition_observation=transition_payload,
                ),
            }
        }
        state = ResourceLeaseAuthorityState.from_dict(copy.deepcopy(state_payload_unsorted))
        self.assertEqual(state.as_dict(), {
            "leases": {
                "lease-aaa": _issued_payload(
                    lease_id="lease-aaa",
                    record=_record_payload(record_id="record-aaa", request_id="request-aaa"),
                    expiry=502,
                    transition_observation=transition_payload,
                ),
                "lease-zzz": _issued_payload(
                    lease_id="lease-zzz",
                    record=_record_payload(record_id="record-zzz", request_id="request-zzz"),
                    expiry=501,
                    transition_observation=transition_payload,
                ),
            }
        })
        expected_state_json = _canonical_json(
            {
                "leases": {
                    "lease-aaa": _issued_payload(
                        lease_id="lease-aaa",
                        record=_record_payload(record_id="record-aaa", request_id="request-aaa"),
                        expiry=502,
                        transition_observation=transition_payload,
                    ),
                    "lease-zzz": _issued_payload(
                        lease_id="lease-zzz",
                        record=_record_payload(record_id="record-zzz", request_id="request-zzz"),
                        expiry=501,
                        transition_observation=transition_payload,
                    ),
                }
            }
        )
        self.assertEqual(state.to_json(), expected_state_json)
        self.assertEqual(ResourceLeaseAuthorityState.from_json(expected_state_json), state)
        self.assertEqual(
            ResourceLeaseAuthorityState.from_json(expected_state_json.decode("utf-8")),
            state,
        )

    def test_lease_authority_from_dict_and_from_json_require_supported_fields_only(self):
        dict_check_cases = (
            ("", {}, ValueError, "$.leases: is required"),
            ("unknown", {"leases": {}, "unexpected": "field"}, ValueError, "$.unexpected: unexpected field"),
            (
                "missing_and_unknown",
                {"unexpected": "field"},
                ValueError,
                "$.unexpected: unexpected field; $.leases: is required",
            ),
            (
                "mixed_state_keys",
                {1: {}, "leases": {}},
                TypeError,
                "$.resource_lease_authority_state: field names must be strings",
            ),
        )
        json_check_cases = (
            ("", {}, "$.leases: is required"),
            ("unknown", {"leases": {}, "unexpected": "field"}, "$.unexpected: unexpected field"),
            (
                "missing_and_unknown",
                {"unexpected": "field"},
                "$.unexpected: unexpected field; $.leases: is required",
            ),
        )
        loaders = (
            ("resource_lease_authority_state", ResourceLeaseAuthorityState.from_dict),
            ("module_from_dict", lease_authority.from_dict),
            ("module_entry_point_from_dict", lease_authority.lease_authority_from_dict),
        )
        for case_label, payload, expected_error_type, expected_error in dict_check_cases:
            for loader_label, loader in loaders:
                with self.subTest(source=loader_label, case=case_label):
                    with self.assertRaises(expected_error_type) as error:
                        loader(copy.deepcopy(payload))
                    self.assertEqual(str(error.exception), expected_error)

        for case_label, payload, expected_error in json_check_cases:
            for loader_label, loader in (
                ("resource_lease_authority_state", ResourceLeaseAuthorityState.from_json),
                ("module_from_json", lease_authority.from_json),
                ("module_entry_point_from_json", lease_authority.lease_authority_from_json),
            ):
                with self.subTest(source=loader_label, case=case_label):
                    with self.assertRaises(ValueError) as error:
                        loader(_canonical_json(payload))
                    self.assertEqual(str(error.exception), expected_error)

    def test_lifecycle_entry_points_reject_malformed_state_mappings(self):
        issue_record = _record_from_payload(
            _record_payload(record_id="record-900", request_id="request-900")
        )
        issue_input = _transition_input_payload(
            lease_id="lease-900",
            record_id="record-900",
            request_id="request-900",
            observation="dependency_ready",
            expiry=100,
        )
        renew_input = _transition_input_payload(
            lease_id="lease-900",
            record_id="record-900",
            request_id="request-900",
            observation="dependency_ready",
            expiry=200,
        )
        revoke_input = _transition_input_payload(
            lease_id="lease-900",
            record_id="record-900",
            request_id="request-900",
            observation="release_requested",
            expiry=200,
        )
        expire_input = _transition_input_payload(
            lease_id="lease-900",
            record_id="record-900",
            request_id="request-900",
            observation="expiry_reached",
            expiry=300,
        )
        attribution = {
            "attributed_to": "resource-lease-controller",
            "attribution_id": "expiry-mixed-keys-900",
            "reason": "expiry-mixed-keys-900",
            "method": "manual",
            "details": {"reason": "testing"},
        }

        malformed_states = (
            ("missing", {}, ValueError, "$.leases: is required"),
            ("non_mapping", [], TypeError, "$.resource_lease_authority_state: must be an object"),
            (
                "unknown",
                {"leases": {}, "unexpected": "field"},
                ValueError,
                "$.unexpected: unexpected field",
            ),
            (
                "missing_and_unknown",
                {"unexpected": "field"},
                ValueError,
                "$.unexpected: unexpected field; $.leases: is required",
            ),
            (
                "mixed_keys",
                {
                    "leases": {
                        1: _issued_payload(
                            lease_id="lease-mixed-001",
                            record=_record_payload(
                                record_id="record-mixed-001",
                                request_id="request-mixed-001",
                            ),
                            expiry=100,
                            transition_observation=issue_input,
                        ),
                        "lease-900": _issued_payload(
                            lease_id="lease-900",
                            record=_record_payload(
                                record_id="record-900",
                                request_id="request-900",
                            ),
                            expiry=100,
                            transition_observation=issue_input,
                        ),
                    }
                },
                ValueError,
                "$.leases: keys must be non-empty strings",
            ),
            (
                "mixed_state_keys",
                {1: {}, "leases": {}},
                TypeError,
                "$.resource_lease_authority_state: field names must be strings",
            ),
        )

        lifecycle_actions = (
            (
                "issue",
                lambda state: issue_lease(
                    state,
                    issue_record,
                    "lease-900",
                    issue_input,
                ),
            ),
            ("renew", lambda state: renew_lease(state, "lease-900", renew_input)),
            (
                "revoke",
                lambda state: revoke_lease(
                    state,
                    "lease-900",
                    attribution,
                    revoke_input,
                ),
            ),
            (
                "expire",
                lambda state: expire_lease(
                    state,
                    "lease-900",
                    attribution,
                    expire_input,
                ),
            ),
        )

        for state_label, malformed_state, expected_error_type, expected_error in malformed_states:
            for action_label, action in lifecycle_actions:
                with self.subTest(state=state_label, action=action_label):
                    with self.assertRaises(expected_error_type) as error:
                        action(copy.deepcopy(malformed_state))
                    self.assertEqual(str(error.exception), expected_error)

    def test_issue_transitions_are_deterministic_and_reject_duplicates_or_collisions(self):
        base_record_payload = _record_payload(
            record_id="record-001",
            request_id="request-001",
            reserved=_vector_payload(cpu_millicores=1200),
        )
        base_transition_payload = _transition_input_payload(
            lease_id="lease-001",
            record_id="record-001",
            request_id="request-001",
            observation="dependency_ready",
            expiry=600,
        )
        base_state_snapshot = copy.deepcopy(base_record_payload)
        base_transition_snapshot = copy.deepcopy(base_transition_payload)

        first_outcome, first_state = issue_lease(
            {"leases": {}},
            _record_from_payload(copy.deepcopy(base_record_payload)),
            "lease-001",
            copy.deepcopy(base_transition_payload),
        )
        second_outcome, second_state = issue_lease(
            {"leases": {}},
            _record_from_payload(copy.deepcopy(base_record_payload)),
            "lease-001",
            copy.deepcopy(base_transition_payload),
        )

        self.assertEqual(first_outcome, second_outcome)
        self.assertEqual(first_state, second_state)
        self.assertEqual(base_state_snapshot, base_record_payload)
        self.assertEqual(base_transition_snapshot, base_transition_payload)
        self.assertEqual(first_outcome.outcome, "completed")
        lease = first_state.leases["lease-001"]
        self.assertEqual(lease.lifecycle_status.state, "active")
        self.assertIsNone(lease.lifecycle_status.transition_outcome)
        self.assertIsNone(lease.lifecycle_status.cleanup_attribution)

        duplicate_outcome, duplicate_state = issue_lease(
            first_state,
            _record_from_payload(copy.deepcopy(base_record_payload)),
            "lease-001",
            copy.deepcopy(base_transition_payload),
        )
        self.assertEqual(duplicate_outcome.outcome, "cancelled")
        self.assertEqual(duplicate_outcome.reason, "duplicate_lease_id")
        self.assertEqual(duplicate_state, first_state)

        colliding_outcome, colliding_state = issue_lease(
            first_state,
            _record_from_payload(
                _record_payload(
                    record_id="record-001",
                    request_id="request-001",
                    reserved=_vector_payload(cpu_millicores=1200),
                )
            ),
            "lease-002",
            _transition_input_payload(
                lease_id="lease-002",
                record_id="record-001",
                request_id="request-001",
                observation="dependency_ready",
                expiry=600,
            ),
        )
        self.assertEqual(colliding_outcome.outcome, "cancelled")
        self.assertEqual(colliding_outcome.reason, "admission_record_already_leased")
        self.assertEqual(colliding_state, first_state)
        self.assertEqual(len(first_state.leases), 1)
        self.assertIn("lease-001", first_state.leases)

    def test_renew_transitions_are_strict_and_terminal_transitions_are_rejected(self):
        record_payload = _record_payload(
            record_id="record-002",
            request_id="request-002",
            reserved=_vector_payload(cpu_millicores=2000),
        )
        base_issue_input = _transition_input_payload(
            lease_id="lease-002",
            record_id="record-002",
            request_id="request-002",
            observation="dependency_ready",
            expiry=400,
        )
        _, base_state = issue_lease(
            {"leases": {}},
            _record_from_payload(record_payload),
            "lease-002",
            base_issue_input,
        )
        base_state_dict = copy.deepcopy(base_state.as_dict())

        renew_input = _transition_input_payload(
            lease_id="lease-002",
            record_id="record-002",
            request_id="request-002",
            observation="dependency_ready",
            expiry=500,
            extras={"renewal": "strict"},
        )
        renew_snapshot = copy.deepcopy(renew_input)

        first_outcome, first_state = renew_lease(
            base_state,
            "lease-002",
            copy.deepcopy(renew_input),
        )
        second_outcome, second_state = renew_lease(
            ResourceLeaseAuthorityState.from_dict(base_state_dict),
            "lease-002",
            copy.deepcopy(renew_input),
        )

        self.assertEqual(first_outcome, second_outcome)
        self.assertEqual(first_state, second_state)
        self.assertEqual(base_state_dict, base_state.as_dict())
        self.assertEqual(renew_snapshot, renew_input)
        self.assertEqual(first_outcome.outcome, "completed")

        rejected_observation_outcome, _ = renew_lease(
            base_state,
            "lease-002",
            _transition_input_payload(
                lease_id="lease-002",
                record_id="record-002",
                request_id="request-002",
                observation="release_requested",
                expiry=600,
            ),
        )
        self.assertEqual(rejected_observation_outcome.outcome, "cancelled")
        self.assertEqual(
            rejected_observation_outcome.reason,
            "invalid_renew_observation",
        )

        shortened_outcome, shortened_state = renew_lease(
            first_state,
            "lease-002",
            _transition_input_payload(
                lease_id="lease-002",
                record_id="record-002",
                request_id="request-002",
                observation="dependency_ready",
                expiry=400,
            ),
        )
        self.assertEqual(shortened_outcome.outcome, "cancelled")
        self.assertEqual(shortened_outcome.reason, "non_extending_lease_expiry")
        self.assertEqual(shortened_state, first_state)
        self.assertIsNone(shortened_state.leases["lease-002"].lifecycle_status.transition_outcome)

        unknown_outcome, unchanged_state = renew_lease(
            base_state,
            "missing-lease",
            renew_input,
        )
        self.assertEqual(unknown_outcome.outcome, "failed")
        self.assertEqual(unknown_outcome.reason, "unknown_lease_id")
        self.assertEqual(unchanged_state, base_state)

    def test_expiry_and_revoke_transitions_produce_cleanup_once_and_block_terminal_retries(self):
        record_payload = _record_payload(
            record_id="record-003",
            request_id="request-003",
            reserved=_vector_payload(
                cpu_millicores=3_000,
                ram_bytes=4_000_000,
                process_slots=8,
                vram_bytes_by_device={"cuda0": 128},
            ),
        )
        base_state, expiry_record = self._issue_state_for(
            lease_id="lease-003",
            request_id="request-003",
            record_id="record-003",
            transition_expiry=700,
            record_payload=record_payload,
        )
        base_state_dict = copy.deepcopy(base_state.as_dict())
        expiry_attribution = {
            "attributed_to": "resource-lease-controller",
            "attribution_id": "expiry-explicit-003",
            "reason": "period_elapsed",
            "method": "manual",
            "details": {
                "reason": "period_elapsed",
                "actor": "resource-lease-controller",
            },
        }

        early_expire_outcome, early_expire_state = expire_lease(
            base_state,
            "lease-003",
            expiry_attribution,
            _transition_input_payload(
                lease_id="lease-003",
                record_id="record-003",
                request_id="request-003",
                observation="expiry_reached",
                expiry=699,
            ),
        )
        self.assertEqual(early_expire_outcome.outcome, "cancelled")
        self.assertEqual(early_expire_outcome.reason, "lease_not_yet_expired")
        self.assertEqual(early_expire_state, base_state)

        unknown_expire_outcome, unknown_expire_state = expire_lease(
            base_state,
            "lease-missing-003",
            expiry_attribution,
            _transition_input_payload(
                lease_id="lease-missing-003",
                record_id="record-003",
                request_id="request-003",
                observation="expiry_reached",
                expiry=700,
            ),
        )
        self.assertEqual(unknown_expire_outcome.outcome, "failed")
        self.assertEqual(unknown_expire_outcome.reason, "unknown_lease_id")
        self.assertEqual(unknown_expire_state, base_state)

        due_expire_input = _transition_input_payload(
            lease_id="lease-003",
            record_id="record-003",
            request_id="request-003",
            observation="expiry_reached",
            expiry=700,
        )
        due_expire_outcome, due_expire_state = expire_lease(
            base_state,
            "lease-003",
            expiry_attribution,
            due_expire_input,
        )
        self.assertEqual(due_expire_outcome.outcome, "expired")
        self.assertEqual(due_expire_outcome.reason, "expiry_reached")
        terminal = due_expire_state.leases["lease-003"]
        self.assertEqual(terminal.lifecycle_status.state, "terminal")
        self.assertEqual(terminal.lifecycle_status.transition_outcome.outcome, "expired")
        self.assertEqual(terminal.lifecycle_status.transition_outcome.reason, "expiry_reached")
        self.assertEqual(
            terminal.lifecycle_status.cleanup_attribution.reason,
            expiry_attribution["reason"],
        )
        expected_expiry_details = _reference_details(expiry_record, "lease-003")
        expected_expiry_details.update(
            {
                "reason": expiry_attribution["reason"],
                "actor": "resource-lease-controller",
                "attribution_trigger": "expiry_reached",
                "lease_id": "lease-003",
            }
        )
        self.assertEqual(
            terminal.lifecycle_status.cleanup_attribution.as_dict(),
            {
                **expiry_attribution,
                "details": expected_expiry_details,
            },
        )
        self.assertEqual(
            list(terminal.lifecycle_status.cleanup_attribution.details),
            sorted(terminal.lifecycle_status.cleanup_attribution.details),
        )
        self.assertEqual(
            terminal.lifecycle_status.cleanup_attribution.attribution_id,
            "expiry-explicit-003",
        )
        self.assertEqual(base_state_dict, base_state.as_dict())
        self.assertIn("lease-003", due_expire_state.leases)

        repeat_expire_outcome, repeat_expire_state = expire_lease(
            due_expire_state,
            "lease-003",
            expiry_attribution,
            due_expire_input,
        )
        self.assertEqual(repeat_expire_outcome.outcome, "cancelled")
        self.assertEqual(repeat_expire_outcome.reason, "lease_not_active")
        self.assertEqual(repeat_expire_state, due_expire_state)

        revoke_record_payload = _record_payload(
            record_id="record-004",
            request_id="request-004",
            reserved=_vector_payload(cpu_millicores=7_777),
        )
        revoke_state, revoke_record = self._issue_state_for(
            lease_id="lease-004",
            request_id="request-004",
            record_id="record-004",
            transition_expiry=901,
            record_payload=revoke_record_payload,
        )
        revoke_attribution = {
            "attributed_to": "operator",
            "attribution_id": "revoke-004",
            "reason": "manual-revoke-command",
            "method": "manual",
            "details": {
                "requestor": "scheduler",
                "policy": "manual",
            },
        }
        revoke_outcome, revoked_state = revoke_lease(
            revoke_state,
            "lease-004",
            revoke_attribution,
            _transition_input_payload(
                lease_id="lease-004",
                record_id="record-004",
                request_id="request-004",
                observation="release_requested",
                expiry=950,
            ),
        )
        self.assertEqual(revoke_outcome.outcome, "completed")
        revoked = revoked_state.leases["lease-004"]
        self.assertEqual(revoked.lifecycle_status.state, "terminal")
        self.assertEqual(
            revoked.lifecycle_status.cleanup_attribution.method,
            LEASE_CLEANUP_METHODS[0],
        )
        self.assertEqual(
            revoked.lifecycle_status.cleanup_attribution.attributed_to,
            "operator",
        )
        self.assertEqual(revoked.lifecycle_status.cleanup_attribution.attribution_id, "revoke-004")
        self.assertEqual(
            revoked.lifecycle_status.cleanup_attribution.reason,
            revoke_attribution["reason"],
        )

        expected_revoke_details = _reference_details(revoke_record, "lease-004")
        expected_revoke_details.update(
            {
                "reason": revoke_attribution["reason"],
                "requestor": "scheduler",
                "policy": "manual",
                "attribution_trigger": "revoke",
                "lease_id": "lease-004",
            }
        )
        self.assertEqual(
            revoked.lifecycle_status.cleanup_attribution.details,
            expected_revoke_details,
        )
        self.assertEqual(
            revoked.lifecycle_status.cleanup_attribution.details["reason"],
            revoke_attribution["reason"],
        )
        self.assertEqual(
            list(revoked.lifecycle_status.cleanup_attribution.details),
            sorted(revoked.lifecycle_status.cleanup_attribution.details),
        )
        self.assertEqual(len(revoked_state.leases), 1)

        repeat_revoke_outcome, repeat_revoke_state = revoke_lease(
            revoked_state,
            "lease-004",
            {
                "attributed_to": "operator",
                "attribution_id": "revoke-004-repeat",
                "reason": "manual-revoke-command",
                "method": "manual",
                "details": {"requestor": "scheduler", "policy": "manual"},
            },
            _transition_input_payload(
                lease_id="lease-004",
                record_id="record-004",
                request_id="request-004",
                observation="release_requested",
                expiry=951,
            ),
        )
        self.assertEqual(repeat_revoke_outcome.outcome, "cancelled")
        self.assertEqual(repeat_revoke_outcome.reason, "lease_not_active")
        self.assertEqual(repeat_revoke_state, revoked_state)

        terminal_renew_outcome, terminal_renew_state = renew_lease(
            revoked_state,
            "lease-004",
            _transition_input_payload(
                lease_id="lease-004",
                record_id="record-004",
                request_id="request-004",
                observation="dependency_ready",
                expiry=1000,
            ),
        )
        self.assertEqual(terminal_renew_outcome.outcome, "cancelled")
        self.assertEqual(terminal_renew_outcome.reason, "lease_not_active")
        self.assertEqual(terminal_renew_state, revoked_state)

        terminal_expiry_outcome, terminal_expiry_state = expire_lease(
            revoked_state,
            "lease-004",
            revoke_attribution,
            _transition_input_payload(
                lease_id="lease-004",
                record_id="record-004",
                request_id="request-004",
                observation="expiry_reached",
                expiry=1000,
            ),
        )
        self.assertEqual(terminal_expiry_outcome.outcome, "cancelled")
        self.assertEqual(terminal_expiry_outcome.reason, "lease_not_active")
        self.assertEqual(terminal_expiry_state, revoked_state)

    def test_expire_lease_rejects_omitted_attribution_argument(self):
        base_state, _ = self._issue_state_for(
            lease_id="lease-omitted-attribution",
            request_id="request-omitted-attribution",
            record_id="record-omitted-attribution",
            transition_expiry=500,
            record_payload=_record_payload(
                record_id="record-omitted-attribution",
                request_id="request-omitted-attribution",
            ),
        )
        with self.assertRaises(TypeError):
            expire_lease(
                base_state,
                "lease-omitted-attribution",
                _transition_input_payload(
                    lease_id="lease-omitted-attribution",
                    record_id="record-omitted-attribution",
                    request_id="request-omitted-attribution",
                    observation="expiry_reached",
                    expiry=500,
                ),
            )

    def test_expire_lease_preserves_cleanup_reason_and_rejects_invalid_reason_fields(self):
        base_state, base_record = self._issue_state_for(
            lease_id="lease-expire-reason-008",
            request_id="request-expire-reason-008",
            record_id="record-expire-reason-008",
            transition_expiry=850,
            record_payload=_record_payload(
                record_id="record-expire-reason-008",
                request_id="request-expire-reason-008",
            ),
        )
        transition_input = _transition_input_payload(
            lease_id="lease-expire-reason-008",
            record_id="record-expire-reason-008",
            request_id="request-expire-reason-008",
            observation="expiry_reached",
            expiry=850,
        )
        valid_expire_attribution = {
            "attributed_to": "resource-lease-controller",
            "attribution_id": "expiry-reason-008",
            "reason": "timer_elapsed",
            "method": "manual",
            "details": {
                "policy": "periodic-sweeper",
                "reason": "ambient-reason",
            },
        }
        valid_outcome, valid_state = expire_lease(
            base_state,
            "lease-expire-reason-008",
            valid_expire_attribution,
            transition_input,
        )
        self.assertEqual(valid_outcome.outcome, "expired")
        self.assertEqual(valid_outcome.reason, "expiry_reached")
        terminal = valid_state.leases["lease-expire-reason-008"]
        self.assertEqual(
            terminal.lifecycle_status.cleanup_attribution.reason,
            valid_expire_attribution["reason"],
        )
        expected_expired_details = _reference_details(
            base_record,
            "lease-expire-reason-008",
        )
        expected_expired_details.update(
            {
                "reason": valid_expire_attribution["reason"],
                "policy": valid_expire_attribution["details"]["policy"],
                "attribution_trigger": "expiry_reached",
                "lease_id": "lease-expire-reason-008",
            }
        )
        self.assertEqual(
            terminal.lifecycle_status.cleanup_attribution.as_dict(),
            {
                **valid_expire_attribution,
                "details": expected_expired_details,
            },
        )
        self.assertEqual(
            list(terminal.lifecycle_status.cleanup_attribution.details),
            sorted(terminal.lifecycle_status.cleanup_attribution.details),
        )
        self.assertEqual(
            terminal.lifecycle_status.cleanup_attribution.details["reason"],
            valid_expire_attribution["reason"],
        )

        invalid_reason_cases = (
            ("missing", {}),
            ("unknown", {"reason_extra_field": "mystery"}),
            ("empty", {"reason": ""}),
            ("wrong_type", {"reason": 0}),
        )
        for label, reason_override in invalid_reason_cases:
            with self.subTest(reason_case=label):
                attribution = dict(valid_expire_attribution)
                if reason_override:
                    attribution.update(reason_override)
                if label == "missing":
                    attribution.pop("reason")

                expected_attribution_errors = validate_lease_cleanup_attribution(
                    attribution,
                )
                self.assertTrue(expected_attribution_errors)
                with self.assertRaises(ValueError) as attribution_error:
                    expire_lease(
                        base_state,
                        "lease-expire-reason-008",
                        attribution,
                        transition_input,
                    )
                self.assertEqual(
                    str(attribution_error.exception),
                    "; ".join(expected_attribution_errors),
                )

    def test_contract_nested_map_validation_errors_are_preserved_at_lifecycle_boundaries(self):
        base_state, _ = self._issue_state_for(
            lease_id="lease-006",
            request_id="request-006",
            record_id="record-006",
            transition_expiry=600,
            record_payload=_record_payload(
                record_id="record-006",
                request_id="request-006",
            ),
        )

        missing_input = _transition_input_payload(
            lease_id="lease-006",
            record_id="record-006",
            request_id="request-006",
            observation="dependency_ready",
            expiry=600,
        )
        missing_input.pop("input")
        expected_transition_errors = validate_lease_transition_input(missing_input)
        self.assertEqual(expected_transition_errors, ("$.input: is required",))
        with self.assertRaises(ValueError) as transition_error:
            issue_lease(
                base_state,
                _record_from_payload(
                    _record_payload(
                        record_id="record-006",
                        request_id="request-006",
                    ),
                ),
                "lease-006",
                missing_input,
            )
        self.assertEqual(str(transition_error.exception), "; ".join(expected_transition_errors))

        missing_details = {
            "attributed_to": "resource-lease-controller",
            "attribution_id": "expiry-missing-details-006",
            "reason": "expiry-missing-details-006",
            "method": "manual",
        }
        expected_attribution_errors = validate_lease_cleanup_attribution(missing_details)
        self.assertEqual(expected_attribution_errors, ("$.details: is required",))
        with self.assertRaises(ValueError) as attribution_error:
            expire_lease(
                base_state,
                "lease-006",
                missing_details,
                _transition_input_payload(
                    lease_id="lease-006",
                    record_id="record-006",
                    request_id="request-006",
                    observation="expiry_reached",
                    expiry=600,
                ),
            )
        self.assertEqual(str(attribution_error.exception), "; ".join(expected_attribution_errors))

    @staticmethod
    def _issue_state_for(
        lease_id: str,
        request_id: str,
        record_id: str,
        transition_expiry: int,
        record_payload: dict[str, object],
    ) -> tuple[ResourceLeaseAuthorityState, ReservationRecord]:
        issue_input = _transition_input_payload(
            lease_id=lease_id,
            record_id=record_id,
            request_id=request_id,
            observation="dependency_ready",
            expiry=transition_expiry,
        )
        record = _record_from_payload(record_payload)
        outcome, state = issue_lease(
            {"leases": {}},
            record,
            lease_id,
            issue_input,
        )
        if outcome.outcome != "completed":
            raise AssertionError(f"failed setup lease: {outcome}")
        return state, record
