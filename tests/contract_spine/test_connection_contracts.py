"""Schema and runtime tests for transport-neutral connection values."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.contract_spine import (
    CONNECTION_SCHEMA_VERSION,
    ConnectionCursor,
    ConnectionEvent,
    ConnectionSnapshot,
    validate_connection_cursor,
    validate_connection_event,
    validate_connection_snapshot,
)
from agent_rocko.contract_spine import SessionIdentity


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "contracts" / "spine"
SESSION = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-1",
    "instance_id": "instance-1",
    "session_id": "session-1",
}
CURSOR = {"schema_version": 1, "generation": 2, "sequence": 7}
SNAPSHOT = {
    "schema_version": 1,
    "session": SESSION,
    "cursor": CURSOR,
    "state": {"status": "running", "tools": ["read", "search"]},
}
EVENT = {
    "schema_version": 1,
    "session": SESSION,
    "cursor": {"schema_version": 1, "generation": 2, "sequence": 8},
    "event_type": "assistant.started",
    "changes": {"status": "thinking"},
    "removed_keys": ["stale_preview"],
}


@pytest.mark.parametrize(
    ("filename", "payload", "validator"),
    [
        ("connection-cursor.schema.json", CURSOR, validate_connection_cursor),
        ("connection-snapshot.schema.json", SNAPSHOT, validate_connection_snapshot),
        ("connection-event.schema.json", EVENT, validate_connection_event),
    ],
)
def test_schema_and_runtime_accept_canonical_values(filename, payload, validator):
    schema = json.loads((SCHEMA_ROOT / filename).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    assert Draft202012Validator(schema).is_valid(payload)
    assert validator(payload) == ()


def test_cursor_canonicalizes_integral_numbers_and_rejects_bool():
    cursor = ConnectionCursor(schema_version=1.0, generation=2.0, sequence=7.0)
    assert cursor.as_dict() == CURSOR
    assert all(isinstance(value, int) for value in cursor.as_dict().values())
    assert "$.generation: must be an integer" in validate_connection_cursor(
        {**CURSOR, "generation": True}
    )


def test_snapshot_round_trip_detaches_mutable_input():
    source = json.loads(json.dumps(SNAPSHOT))
    snapshot = ConnectionSnapshot.from_dict(source)
    source["state"]["tools"].append("mutated")

    assert snapshot.session.as_dict() == SessionIdentity(**SESSION).as_dict()
    assert snapshot.as_dict() == SNAPSHOT
    assert ConnectionSnapshot.from_json(snapshot.to_json()) == snapshot
    with pytest.raises(TypeError):
        snapshot.state["status"] = "changed"


def test_event_round_trip_detaches_mutable_input():
    source = json.loads(json.dumps(EVENT))
    event = ConnectionEvent.from_dict(source)
    source["changes"]["status"] = "mutated"
    source["removed_keys"].append("another")

    assert event.as_dict() == EVENT
    assert ConnectionEvent.from_json(event.to_json()) == event


@pytest.mark.parametrize(
    ("validator", "payload", "expected"),
    [
        (
            validate_connection_cursor,
            {**CURSOR, "extra": 1},
            "$.extra: unexpected field",
        ),
        (validate_connection_snapshot, {**SNAPSHOT, "state": []}, "$.state: must be an object"),
        (validate_connection_event, {**EVENT, "event_type": ""}, "$.event_type: must be a nonempty string"),
        (
            validate_connection_event,
            {**EVENT, "removed_keys": ["status"]},
            "$.removed_keys: key 'status' cannot also be changed",
        ),
    ],
)
def test_contracts_reject_malformed_values(validator, payload, expected):
    assert expected in validator(payload)


def test_contract_rejects_non_json_and_cyclic_state():
    assert "$.state.bad: value must be JSON-compatible" in validate_connection_snapshot(
        {**SNAPSHOT, "state": {"bad": object()}}
    )
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    assert "$.state.self: cyclic values are not allowed" in validate_connection_snapshot(
        {**SNAPSHOT, "state": cyclic}
    )


def test_public_contract_version_is_explicit():
    assert CONNECTION_SCHEMA_VERSION == 1
