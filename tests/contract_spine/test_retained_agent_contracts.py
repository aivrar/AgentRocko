"""Contract tests for retained-agent handles and typed mailboxes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.contract_spine import (
    MAX_AGENT_MAILBOX_BYTES,
    MAX_AGENT_MESSAGE_BYTES,
    AgentMailboxMessage,
    AgentMailboxSnapshot,
    RetainedAgentHandle,
    validate_agent_mailbox_message,
    validate_agent_mailbox_snapshot,
    validate_retained_agent_handle,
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
ARTIFACT = {
    **SESSION,
    "operation_id": "operation-1",
    "job_id": "job-1",
    "artifact_id": "artifact-1",
}
HANDLE = {
    "schema_version": 1,
    "session": SESSION,
    "agent_id": "worker-1",
    "parent_agent_id": "orchestrator-1",
    "role": "worker",
    "status": "admitted",
    "visibility": "summary",
    "revision": 0,
    "created_at_ms": 1_000,
    "deadline_at_ms": 2_000,
    "resource_lease_ids": ["lease-1"],
    "checkpoint_id": None,
}
MESSAGE = {
    "schema_version": 1,
    "message_id": "message-1",
    "sender_agent_id": "orchestrator-1",
    "recipient_agent_id": "worker-1",
    "message_type": "assignment",
    "visibility": "summary",
    "state": "queued",
    "sequence": 1,
    "created_at_ms": 1_000,
    "deadline_at_ms": 2_000,
    "payload": {"objective": "inspect one file"},
    "artifact_refs": [ARTIFACT],
}
MAILBOX = {
    "schema_version": 1,
    "session": SESSION,
    "owner_agent_id": "worker-1",
    "revision": 1,
    "next_sequence": 2,
    "messages": [MESSAGE],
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
            "retained-agent-handle.schema.json",
            HANDLE,
            validate_retained_agent_handle,
        ),
        (
            "agent-mailbox-message.schema.json",
            MESSAGE,
            validate_agent_mailbox_message,
        ),
        (
            "agent-mailbox-snapshot.schema.json",
            MAILBOX,
            validate_agent_mailbox_snapshot,
        ),
    ],
)
def test_schema_and_runtime_accept_canonical_values(
    filename, payload, runtime_validator
):
    schema = _load_schema(filename)
    Draft202012Validator.check_schema(schema)
    assert Draft202012Validator(
        schema, registry=_schema_registry()
    ).is_valid(payload)
    assert runtime_validator(payload) == ()


def test_handle_direct_constructor_and_round_trip_coerce_session_mapping():
    handle = RetainedAgentHandle(**HANDLE)
    assert handle.session.as_dict() == SESSION
    assert RetainedAgentHandle.from_json(handle.to_json()) == handle


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"parent_agent_id": "worker-1"}, "cannot equal agent_id"),
        ({"role": "manager"}, "unsupported retained-agent role"),
        ({"deadline_at_ms": 1_000}, "must be greater"),
        ({"resource_lease_ids": ["lease-1", "lease-1"]}, "duplicate lease id"),
        ({"revision": True}, "nonnegative integer"),
    ],
)
def test_handle_rejects_invalid_authority_fields(changes, expected):
    assert expected in "; ".join(
        validate_retained_agent_handle({**HANDLE, **changes})
    )


def test_message_round_trip_detaches_payload_and_artifact_references():
    mutable = json.loads(json.dumps(MESSAGE))
    message = AgentMailboxMessage.from_dict(mutable)
    mutable["payload"]["objective"] = "mutated"
    mutable["artifact_refs"][0]["artifact_id"] = "mutated"

    assert message.as_dict() == MESSAGE
    with pytest.raises(TypeError):
        message.payload["objective"] = "changed"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"message_type": "chat"}, "unsupported message type"),
        ({"state": "lost"}, "unsupported message state"),
        ({"sequence": 0}, "positive integer"),
        ({"deadline_at_ms": 999}, "must be greater"),
        ({"artifact_refs": [ARTIFACT, ARTIFACT]}, "duplicate artifact reference"),
    ],
)
def test_message_rejects_invalid_fields(changes, expected):
    assert expected in "; ".join(
        validate_agent_mailbox_message({**MESSAGE, **changes})
    )


def test_message_rejects_cyclic_and_oversized_payloads_by_utf8_bytes():
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    assert "cyclic values" in "; ".join(
        validate_agent_mailbox_message({**MESSAGE, "payload": cyclic})
    )
    oversized = "é" * MAX_AGENT_MESSAGE_BYTES
    assert f"exceeds {MAX_AGENT_MESSAGE_BYTES} bytes" in "; ".join(
        validate_agent_mailbox_message({**MESSAGE, "payload": oversized})
    )


def test_artifact_deduplication_uses_full_scoped_identity():
    other_job = {**ARTIFACT, "job_id": "job-2"}
    assert validate_agent_mailbox_message(
        {**MESSAGE, "artifact_refs": [ARTIFACT, other_job]}
    ) == ()


def test_mailbox_sorts_messages_and_round_trips():
    later = {
        **MESSAGE,
        "message_id": "message-2",
        "sequence": 2,
        "artifact_refs": [],
    }
    mailbox = AgentMailboxSnapshot.from_dict(
        {**MAILBOX, "revision": 2, "next_sequence": 3, "messages": [later, MESSAGE]}
    )
    assert [item.sequence for item in mailbox.messages] == [1, 2]
    assert AgentMailboxSnapshot.from_json(mailbox.to_json()) == mailbox


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        (
            {"messages": [{**MESSAGE, "recipient_agent_id": "other"}]},
            "must match mailbox owner",
        ),
        ({"messages": [MESSAGE, MESSAGE]}, "duplicate message id"),
        ({"messages": [MESSAGE, {**MESSAGE, "message_id": "m2"}]}, "duplicate sequence"),
        ({"next_sequence": 1}, "greater than every message sequence"),
    ],
)
def test_mailbox_rejects_incoherent_queue_state(changes, expected):
    assert expected in "; ".join(
        validate_agent_mailbox_snapshot({**MAILBOX, **changes})
    )


def test_total_mailbox_payload_is_bounded():
    messages = [
        {
            **MESSAGE,
            "message_id": f"m-{index}",
            "sequence": index + 1,
            "payload": "x" * 32_000,
            "artifact_refs": [],
        }
        for index in range(9)
    ]
    issues = validate_agent_mailbox_snapshot(
        {**MAILBOX, "next_sequence": 10, "messages": messages}
    )
    assert f"exceeds {MAX_AGENT_MAILBOX_BYTES} bytes" in "; ".join(issues)
