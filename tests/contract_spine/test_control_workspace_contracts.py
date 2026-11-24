"""Contract tests for bounded, checkpointable control workspaces."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.contract_spine import (
    CONTROL_WORKSPACE_SCHEMA_VERSION,
    MAX_CONTROL_ENTRY_BYTES,
    MAX_CONTROL_WORKSPACE_BYTES,
    ControlWorkspaceEntry,
    ControlWorkspaceSnapshot,
    validate_control_workspace_entry,
    validate_control_workspace_snapshot,
)


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "contracts" / "spine"
SESSION = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-1",
    "instance_id": "instance-1",
    "session_id": "session-1",
}
EVENT = {
    **SESSION,
    "operation_id": "operation-1",
    "job_id": "job-1",
    "event_id": "event-1",
}
ARTIFACT = {
    **SESSION,
    "operation_id": "operation-1",
    "job_id": "job-1",
    "artifact_id": "artifact-1",
}
ENTRY = {
    "schema_version": 1,
    "key": "plan.current",
    "value_type": "json",
    "value": {"tasks": ["inspect", "test"]},
    "source_event": EVENT,
}
SNAPSHOT = {
    "schema_version": 1,
    "session": SESSION,
    "workspace_id": "control/main",
    "revision": 3,
    "entries": [ENTRY],
}


def _load_schema(name: str) -> dict:
    return json.loads((SCHEMA_ROOT / name).read_text(encoding="utf-8"))


def _schema_registry() -> Registry:
    return Registry().with_resources(
        (
            path.relative_to(ROOT).as_posix(),
            Resource.from_contents(
                _load_schema(path.name), default_specification=DRAFT202012
            ),
        )
        for path in SCHEMA_ROOT.glob("*.schema.json")
    )


@pytest.mark.parametrize(
    ("filename", "payload", "runtime_validator"),
    [
        (
            "control-workspace-entry.schema.json",
            ENTRY,
            validate_control_workspace_entry,
        ),
        (
            "control-workspace-snapshot.schema.json",
            SNAPSHOT,
            validate_control_workspace_snapshot,
        ),
    ],
)
def test_schema_and_runtime_accept_canonical_values(
    filename, payload, runtime_validator
):
    schema = _load_schema(filename)
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, registry=_schema_registry())
    assert validator.is_valid(payload)
    assert runtime_validator(payload) == ()


def test_entry_and_snapshot_round_trip_detach_mutable_inputs():
    mutable = json.loads(json.dumps(SNAPSHOT))
    snapshot = ControlWorkspaceSnapshot.from_dict(mutable)
    mutable["entries"][0]["value"]["tasks"].append("mutated")

    assert snapshot.as_dict() == SNAPSHOT
    assert ControlWorkspaceSnapshot.from_json(snapshot.to_json()) == snapshot
    with pytest.raises(TypeError):
        snapshot.entries[0].value["tasks"] = ()


def test_direct_constructors_coerce_identity_mappings_before_validation():
    entry = ControlWorkspaceEntry(**ENTRY)
    snapshot = ControlWorkspaceSnapshot(
        schema_version=1,
        session=SESSION,
        workspace_id="control/main",
        revision=0,
        entries=(ENTRY,),
    )

    assert entry.source_event is not None
    assert entry.source_event.as_dict() == EVENT
    assert snapshot.session.as_dict() == SESSION
    assert snapshot.entries == (entry,)


def test_snapshot_canonicalizes_entry_order_and_rejects_duplicates():
    second = {**ENTRY, "key": "a.first", "source_event": None}
    snapshot = ControlWorkspaceSnapshot.from_dict(
        {**SNAPSHOT, "entries": [ENTRY, second]}
    )
    assert [entry.key for entry in snapshot.entries] == ["a.first", "plan.current"]

    issues = validate_control_workspace_snapshot(
        {**SNAPSHOT, "entries": [ENTRY, ENTRY]}
    )
    assert "duplicate key 'plan.current'" in "; ".join(issues)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({**ENTRY, "key": "bad key"}, "$.key: must match"),
        ({**ENTRY, "value_type": "text"}, "must be a string"),
        ({**ENTRY, "value_type": "artifact_ref"}, "$.value.artifact_id: is required"),
        ({**ENTRY, "value": {"bad": float("inf")}}, "number must be finite"),
        ({**ENTRY, "extra": True}, "$.extra: unexpected field"),
    ],
)
def test_entry_rejects_malformed_values(payload, expected):
    assert expected in "; ".join(validate_control_workspace_entry(payload))


def test_artifact_reference_is_validated_and_supported():
    payload = {**ENTRY, "value_type": "artifact_ref", "value": ARTIFACT}
    assert validate_control_workspace_entry(payload) == ()
    assert ControlWorkspaceEntry.from_dict(payload).as_dict() == payload


def test_cyclic_and_oversized_values_are_rejected_by_utf8_bytes():
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    assert "cyclic values" in "; ".join(
        validate_control_workspace_entry({**ENTRY, "value": cyclic})
    )

    oversized = "é" * MAX_CONTROL_ENTRY_BYTES
    issues = validate_control_workspace_entry({**ENTRY, "value": oversized})
    assert f"exceeds {MAX_CONTROL_ENTRY_BYTES} bytes" in "; ".join(issues)


def test_total_workspace_payload_is_bounded():
    entries = [
        {**ENTRY, "key": f"chunk.{index}", "value": "x" * 60_000}
        for index in range(5)
    ]
    issues = validate_control_workspace_snapshot({**SNAPSHOT, "entries": entries})
    assert f"exceeds {MAX_CONTROL_WORKSPACE_BYTES} bytes" in "; ".join(issues)


def test_schema_version_is_public_and_canonical():
    assert CONTROL_WORKSPACE_SCHEMA_VERSION == 1
    snapshot = ControlWorkspaceSnapshot.from_dict(
        {**SNAPSHOT, "schema_version": 1.0, "revision": 3.0}
    )
    assert snapshot.schema_version == 1
    assert snapshot.revision == 3
