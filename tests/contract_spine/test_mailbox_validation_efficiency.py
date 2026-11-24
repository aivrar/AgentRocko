"""Mailbox validation reuses canonical sizes without trusting typed inputs."""

import json
from dataclasses import fields

import pytest

from agent_rocko.contract_spine import retained_agent as contracts


SESSION = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-1",
    "instance_id": "instance-1",
    "session_id": "session-1",
}


def message(index=1, **changes):
    return {
        "schema_version": 1,
        "message_id": f"message-{index}",
        "sender_agent_id": "orchestrator-1",
        "recipient_agent_id": "worker-1",
        "message_type": "assignment",
        "visibility": "summary",
        "state": "queued",
        "sequence": index,
        "created_at_ms": 1000,
        "deadline_at_ms": 2000,
        "payload": {"text": "é雪😀", "nested": [1.0, True, None]},
        "artifact_refs": [],
        **changes,
    }


def mailbox(messages, **changes):
    return {
        "schema_version": 1,
        "session": dict(SESSION),
        "owner_agent_id": "worker-1",
        "revision": 1,
        "next_sequence": len(messages) + 1,
        "messages": messages,
        **changes,
    }


def canonical_size(value):
    return len(json.dumps(
        value, ensure_ascii=False, allow_nan=False,
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8"))


class MessageSubclass(contracts.AgentMailboxMessage):
    pass


class SnapshotSubclass(contracts.AgentMailboxSnapshot):
    pass


@pytest.mark.parametrize("kind", ["raw", "typed", "subclass"])
def test_one_canonical_message_encoding_per_snapshot_validation(monkeypatch, kind):
    raw = mailbox([message(1), message(2)])
    if kind == "raw":
        value = raw
    else:
        cls = SnapshotSubclass if kind == "subclass" else contracts.AgentMailboxSnapshot
        value = cls.from_dict(raw)
    original_dumps = contracts.json.dumps
    encoded_ids = []

    def counted_dumps(value, *args, **kwargs):
        if isinstance(value, dict) and "message_id" in value and "payload" in value:
            encoded_ids.append(value["message_id"])
        return original_dumps(value, *args, **kwargs)

    # Count the actual canonical serializations, after fixture construction.
    monkeypatch.setattr(contracts.json, "dumps", counted_dumps)
    assert contracts.validate_agent_mailbox_snapshot(value) == ()
    assert encoded_ids == ["message-1", "message-2"]
    encoded_ids.clear()
    assert contracts.validate_agent_mailbox_snapshot(value) == ()
    assert encoded_ids == ["message-1", "message-2"]


@pytest.mark.parametrize("typed", [False, True])
def test_unicode_and_numeric_normalization_preserve_exact_byte_limits(monkeypatch, typed):
    raw = message(schema_version=1.0, sequence=1.0, created_at_ms=1000.0,
                  deadline_at_ms=2000.0)
    value = contracts.AgentMailboxMessage.from_dict(raw) if typed else raw
    wire = value.as_dict() if typed else raw
    size = canonical_size(wire)
    if typed:
        assert type(value.sequence) is int
        assert value.payload["nested"][0] == 1.0
        assert value.encoded_bytes == size
        assert size < canonical_size(raw)
    queue = mailbox([value])
    monkeypatch.setattr(contracts, "MAX_AGENT_MESSAGE_BYTES", size)
    monkeypatch.setattr(contracts, "MAX_AGENT_MAILBOX_BYTES", size)
    assert contracts.validate_agent_mailbox_message(value) == ()
    assert contracts.validate_agent_mailbox_snapshot(queue) == ()
    monkeypatch.setattr(contracts, "MAX_AGENT_MAILBOX_BYTES", size - 1)
    assert contracts.validate_agent_mailbox_snapshot(queue) == (
        f"$.messages: encoded size exceeds {size - 1} bytes",
    )
    monkeypatch.setattr(contracts, "MAX_AGENT_MESSAGE_BYTES", size - 1)
    expected = (f"$: encoded size exceeds {size - 1} bytes; publish large data as an artifact reference",)
    assert contracts.validate_agent_mailbox_message(value) == expected
    assert contracts.validate_agent_mailbox_snapshot(queue) == (
        "$.messages[0]" + expected[0][1:],
    )


def test_queue_issue_text_and_order():
    wrong = message(recipient_agent_id="other")
    assert contracts.validate_agent_mailbox_snapshot(
        mailbox([wrong, wrong], next_sequence=1)
    ) == (
        "$.messages[0].recipient_agent_id: must match mailbox owner",
        "$.messages[1].message_id: duplicate message id",
        "$.messages[1].sequence: duplicate sequence",
        "$.messages[1].recipient_agent_id: must match mailbox owner",
        "$.next_sequence: must be greater than every message sequence",
    )
    assert contracts.validate_agent_mailbox_message({}) == tuple(
        f"$.{name}: is required" for name in message()
    )
    assert contracts.validate_agent_mailbox_message(None) == (
        "$: must be a agent mailbox message object",
    )


@pytest.mark.parametrize("invalid_kind", ["object", "nonfinite", "cycle"])
@pytest.mark.parametrize("kind", ["raw", "typed", "subclass"])
def test_nested_payloads_are_revalidated_after_corruption(invalid_kind, kind):
    if invalid_kind == "object":
        invalid = {"nested": [object()]}
    elif invalid_kind == "nonfinite":
        invalid = {"nested": [float("nan")]}
    else:
        invalid = {"nested": []}
        invalid["nested"].append(invalid)
    expected = contracts.validate_agent_mailbox_message(message(payload=invalid))
    assert expected
    if kind == "raw":
        value = message(payload=invalid)
        queue = mailbox([value])
    else:
        message_cls = MessageSubclass if kind == "subclass" else contracts.AgentMailboxMessage
        snapshot_cls = SnapshotSubclass if kind == "subclass" else contracts.AgentMailboxSnapshot
        value = message_cls.from_dict(message())
        queue = snapshot_cls.from_dict(mailbox([value]))
        # Frozen dataclasses are not a validation trust boundary.
        object.__setattr__(value, "payload", invalid)
        if invalid_kind == "cycle":
            # Typed as_dict thaws the dict but retains the injected ordinary list.
            expected = ("$.payload.nested[0].nested: cyclic values are not allowed",)
    assert contracts.validate_agent_mailbox_message(value) == expected
    assert contracts.validate_agent_mailbox_snapshot(queue) == tuple(
        "$.messages[0]" + issue[1:] for issue in expected
    )


@pytest.mark.parametrize("cls", [contracts.AgentMailboxMessage, MessageSubclass])
def test_corrupted_typed_message_fields_are_not_trusted(cls):
    value = cls.from_dict(message())
    queue = contracts.AgentMailboxSnapshot.from_dict(mailbox([value]))
    object.__setattr__(value, "sequence", 0)
    assert contracts.validate_agent_mailbox_message(value) == (
        "$.sequence: must be a positive integer",
    )
    assert contracts.validate_agent_mailbox_snapshot(queue) == (
        "$.messages[0].sequence: must be a positive integer",
    )


def test_real_queue_count_and_aggregate_byte_limits():
    count = contracts.MAX_AGENT_MAILBOX_MESSAGES + 1
    assert contracts.validate_agent_mailbox_snapshot(
        mailbox([message(index) for index in range(1, count + 1)])
    ) == (f"$.messages: must contain at most {count - 1} messages",)
    messages = [message(index, payload="x" * 32000) for index in range(1, 10)]
    assert all(contracts.validate_agent_mailbox_message(item) == () for item in messages)
    assert contracts.validate_agent_mailbox_snapshot(mailbox(messages)) == (
        f"$.messages: encoded size exceeds {contracts.MAX_AGENT_MAILBOX_BYTES} bytes",
    )


def test_immutable_payload_and_wire_fields_remain_unchanged():
    raw = message()
    value = contracts.AgentMailboxMessage.from_dict(raw)
    before = value.as_dict()
    raw["payload"]["nested"].append("changed")
    assert value.as_dict() == before
    with pytest.raises(TypeError):
        value.payload["text"] = "changed"
    assert set(field.name for field in fields(value)) == set(before)
    queue = contracts.AgentMailboxSnapshot.from_dict(mailbox([value]))
    wire = queue.to_json()
    assert contracts.validate_agent_mailbox_snapshot(queue) == ()
    assert queue.to_json() == wire
    assert contracts.AgentMailboxSnapshot.from_json(wire) == queue
    assert set(field.name for field in fields(queue)) == set(queue.as_dict())
