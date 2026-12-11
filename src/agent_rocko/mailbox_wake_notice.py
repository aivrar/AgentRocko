"""Typed mailbox-wake notification evidence; content never carries execution authority."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import InitVar, dataclass, field, replace
from typing import Any

from .contract_spine.json_value import thaw_json_value
from .contract_spine.retained_agent import AGENT_MESSAGE_TYPES, AGENT_VISIBILITY_SCOPES
from .harness_event_store import HarnessEvent


WAKE_ORIGIN = "mailbox.wake"
WAKE_SOURCE_EVENT = "agent_graph.mailbox_message_enqueued"
WAKE_SENDER_KINDS = frozenset({"schedule", "agent"})
MAX_WAKE_MESSAGES = 16
# Keep the entire wake notice <= 24 KiB so even JSON-string escaping inside
# chat.notification.message stays well below both the 64 KiB event-store limit
# and the 48 KiB browser conversation-client limit.
MAX_WAKE_BATCH_BYTES = 24 * 1024
MAX_WAKE_NOTICE_BYTES = 24 * 1024
MAX_WAKE_PAYLOAD_PREVIEW_BYTES = 2048
DEFAULT_MAX_MESSAGE_HOPS = 6
MAX_ALLOWED_MESSAGE_HOPS = 32

_WAKE_ID_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,159}\Z")
_CAPSULE_ID_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_SHA256_PATTERN = re.compile(r"\A[0-9a-f]{64}\Z")
_WAKE_FIELDS = frozenset({
    "schema_version",
    "wake_id",
    "owner_capsule_id",
    "hop_count",
    "max_hops",
    "message_ids",
    "messages",
})
_MESSAGE_ENTRY_FIELDS = frozenset({
    "message_id",
    "sequence",
    "sender_agent_id",
    "sender_kind",
    "message_type",
    "visibility",
    "created_at_ms",
    "deadline_at_ms",
    "payload_sha256",
    "payload",
    "payload_truncated",
    "artifact_refs",
})


def canonical(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def payload_sha256(payload: Any) -> str:
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


def artifact_refs_sha256(artifact_refs: Sequence[Any]) -> str:
    normalized = [
        item.as_dict() if hasattr(item, "as_dict") else item
        for item in artifact_refs
    ]
    return hashlib.sha256(canonical(normalized).encode("utf-8")).hexdigest()


def build_wake_entry(
    message: Any,
    *,
    sender_kind: str,
    max_payload_bytes: int = MAX_WAKE_PAYLOAD_PREVIEW_BYTES,
    max_artifact_refs: int | None = None,
) -> dict[str, Any]:
    """Project one retained mailbox message into a bounded wake-notice entry."""
    if sender_kind not in WAKE_SENDER_KINDS:
        raise ValueError("Unsupported wake sender kind")
    if isinstance(max_payload_bytes, bool) or not isinstance(max_payload_bytes, int) or max_payload_bytes < 64:
        raise ValueError("max_payload_bytes must be an integer >= 64")
    if max_artifact_refs is not None and (
        isinstance(max_artifact_refs, bool) or not isinstance(max_artifact_refs, int) or max_artifact_refs < 0
    ):
        raise ValueError("max_artifact_refs must be a nonnegative integer or null")
    raw_payload = thaw_json_value(message.payload)
    encoded = canonical(raw_payload)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    if len(encoded.encode("utf-8")) <= max_payload_bytes:
        projected_payload: Any = raw_payload
        truncated = False
    else:
        # Shrink the raw excerpt until the JSON-encoded wrapper itself fits max_payload_bytes.
        raw_bytes = encoded.encode("utf-8")
        budget = max(0, max_payload_bytes - 40)
        while budget > 0:
            excerpt = raw_bytes[:budget].decode("utf-8", errors="ignore")
            candidate = {"excerpt": excerpt, "truncated": True}
            if len(canonical(candidate).encode("utf-8")) <= max_payload_bytes:
                projected_payload = candidate
                break
            budget = max(0, budget - max(16, (len(canonical(candidate).encode("utf-8")) - max_payload_bytes)))
        else:
            projected_payload = {"excerpt": "", "truncated": True}
        truncated = True
    refs = [item.as_dict() for item in message.artifact_refs]
    if max_artifact_refs is not None:
        refs = refs[:max_artifact_refs]
    return {
        "message_id": message.message_id,
        "sequence": int(message.sequence),
        "sender_agent_id": message.sender_agent_id,
        "sender_kind": sender_kind,
        "message_type": message.message_type,
        "visibility": message.visibility,
        "created_at_ms": int(message.created_at_ms),
        "deadline_at_ms": None if message.deadline_at_ms is None else int(message.deadline_at_ms),
        "payload_sha256": digest,
        "payload": projected_payload,
        "payload_truncated": truncated,
        "artifact_refs": refs,
    }


def compute_wake_id(owner_capsule_id: str, messages: Sequence[Mapping[str, Any]]) -> str:
    if not messages:
        raise ValueError("Mailbox wake requires at least one message")
    pairs = [[item["message_id"], int(item["sequence"])] for item in messages]
    return "wake-" + hashlib.sha256(
        canonical([owner_capsule_id, pairs]).encode("utf-8")
    ).hexdigest()[:40]


def validate_wake(value: Any) -> dict[str, Any]:
    if type(value) is not dict or set(value) != _WAKE_FIELDS:
        raise ValueError("Invalid mailbox wake fields")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Invalid mailbox wake schema_version")
    wake_id = value["wake_id"]
    if type(wake_id) is not str or not _WAKE_ID_PATTERN.fullmatch(wake_id):
        raise ValueError("Invalid mailbox wake_id")
    owner = value["owner_capsule_id"]
    if type(owner) is not str or not _CAPSULE_ID_PATTERN.fullmatch(owner):
        raise ValueError("Invalid mailbox wake owner_capsule_id")
    hop_count = value["hop_count"]
    max_hops = value["max_hops"]
    if (
        type(hop_count) is not int
        or type(max_hops) is not int
        or not 1 <= max_hops <= MAX_ALLOWED_MESSAGE_HOPS
        or not 0 <= hop_count <= max_hops
    ):
        raise ValueError("Invalid mailbox wake hop bounds")
    message_ids = value["message_ids"]
    messages = value["messages"]
    if (
        type(message_ids) is not list
        or type(messages) is not list
        or not 1 <= len(message_ids) <= MAX_WAKE_MESSAGES
        or len(messages) != len(message_ids)
    ):
        raise ValueError("Invalid mailbox wake message list")
    seen_ids: set[str] = set()
    last_sequence = 0
    for expected_id, entry in zip(message_ids, messages):
        if type(expected_id) is not str or not _CAPSULE_ID_PATTERN.fullmatch(expected_id):
            raise ValueError("Invalid mailbox wake message_id")
        if expected_id in seen_ids:
            raise ValueError("Duplicate mailbox wake message_id")
        seen_ids.add(expected_id)
        if type(entry) is not dict or set(entry) != _MESSAGE_ENTRY_FIELDS:
            raise ValueError("Invalid mailbox wake message entry")
        if entry["message_id"] != expected_id:
            raise ValueError("Mailbox wake message_id mismatch")
        sequence = entry["sequence"]
        if type(sequence) is not int or sequence <= last_sequence:
            raise ValueError("Mailbox wake message sequences must be strictly increasing")
        last_sequence = sequence
        sender = entry["sender_agent_id"]
        if type(sender) is not str or not _CAPSULE_ID_PATTERN.fullmatch(sender):
            raise ValueError("Invalid mailbox wake sender_agent_id")
        if entry["sender_kind"] not in WAKE_SENDER_KINDS:
            raise ValueError("Invalid mailbox wake sender_kind")
        message_type = entry["message_type"]
        if message_type not in AGENT_MESSAGE_TYPES or message_type == "control":
            raise ValueError("Invalid mailbox wake message_type")
        if entry["visibility"] not in AGENT_VISIBILITY_SCOPES:
            raise ValueError("Invalid mailbox wake visibility")
        created_at_ms = entry["created_at_ms"]
        deadline_at_ms = entry["deadline_at_ms"]
        if type(created_at_ms) is not int or created_at_ms < 0:
            raise ValueError("Invalid mailbox wake created_at_ms")
        if deadline_at_ms is not None and (type(deadline_at_ms) is not int or deadline_at_ms <= created_at_ms):
            raise ValueError("Invalid mailbox wake deadline_at_ms")
        digest = entry["payload_sha256"]
        if type(digest) is not str or not _SHA256_PATTERN.fullmatch(digest):
            raise ValueError("Invalid mailbox wake payload_sha256")
        if type(entry["payload_truncated"]) is not bool:
            raise ValueError("Invalid mailbox wake payload_truncated")
        if type(entry["artifact_refs"]) is not list or any(type(ref) is not dict for ref in entry["artifact_refs"]):
            raise ValueError("Invalid mailbox wake artifact_refs")
    if len(canonical(value).encode("utf-8")) > MAX_WAKE_NOTICE_BYTES:
        raise ValueError("Mailbox wake notice exceeds its byte bound")
    return value


@dataclass(frozen=True, kw_only=True)
class MailboxWakeNotice:
    """Canonical host-validated wake notice for coalesced schedule/agent mailbox messages."""

    source_event: InitVar[HarnessEvent]
    wake: InitVar[Mapping[str, Any]]
    content: str = field(init=False)
    request_id: str = field(init=False)

    def __post_init__(self, source_event: HarnessEvent, wake: Mapping[str, Any]) -> None:
        if not isinstance(source_event, HarnessEvent):
            raise TypeError("Mailbox wake requires a canonical HarnessEvent")
        event = replace(source_event)
        if event.event_type != WAKE_SOURCE_EVENT or event.stream_kind != "session":
            raise ValueError("Not a canonical mailbox enqueue event")
        validated = validate_wake(thaw_json_value(wake))
        if event.payload.get("recipient_agent_id") != validated["owner_capsule_id"]:
            raise ValueError("Mailbox wake source event recipient mismatch")
        if event.payload.get("message_id") not in validated["message_ids"]:
            raise ValueError("Mailbox wake source event message is not in wake batch")
        content = canonical({
            "schema_version": 1,
            "origin": WAKE_ORIGIN,
            "instruction_authority": False,
            "source": {
                "stream_id": event.stream_id,
                "event_id": event.event_id,
                "event_hash": event.event_hash,
            },
            "wake": validated,
        })
        if len(content.encode("utf-8")) > MAX_WAKE_NOTICE_BYTES + 1024:
            raise ValueError("Mailbox wake notice content exceeds its byte bound")
        object.__setattr__(self, "content", content)
        object.__setattr__(
            self,
            "request_id",
            "mailbox-wake-"
            + hashlib.sha256(
                canonical([
                    validated["owner_capsule_id"],
                    validated["wake_id"],
                    event.stream_id,
                    event.event_id,
                    event.event_hash,
                ]).encode("utf-8")
            ).hexdigest()[:48],
        )

    def as_dict(self) -> dict[str, Any]:
        return json.loads(self.content)


__all__ = [
    "DEFAULT_MAX_MESSAGE_HOPS",
    "MAX_ALLOWED_MESSAGE_HOPS",
    "MAX_WAKE_BATCH_BYTES",
    "MAX_WAKE_MESSAGES",
    "MAX_WAKE_NOTICE_BYTES",
    "MAX_WAKE_PAYLOAD_PREVIEW_BYTES",
    "WAKE_ORIGIN",
    "WAKE_SENDER_KINDS",
    "WAKE_SOURCE_EVENT",
    "MailboxWakeNotice",
    "artifact_refs_sha256",
    "build_wake_entry",
    "canonical",
    "compute_wake_id",
    "payload_sha256",
    "validate_wake",
]
