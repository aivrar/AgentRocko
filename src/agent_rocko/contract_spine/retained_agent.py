"""Durable retained-agent handle and bounded mailbox contracts."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from .artifact import ArtifactIdentity, validate_artifact_identity
from .json_value import (
    encoded_json_size,
    freeze_json_value,
    thaw_json_value,
    validate_json_value,
)
from .session import SessionIdentity, validate_session_identity


RETAINED_AGENT_SCHEMA_VERSION = 1
RETAINED_AGENT_ROLES = ("orchestrator", "reviewer", "verifier", "worker")
RETAINED_AGENT_STATES = (
    "admitted",
    "running",
    "waiting",
    "completed",
    "failed",
    "cancelled",
    "released",
)
AGENT_VISIBILITY_SCOPES = (
    "private",
    "resource_metadata",
    "summary",
    "read",
    "collaborative",
    "delegated_control",
)
AGENT_MESSAGE_TYPES = (
    "assignment",
    "status",
    "question",
    "artifact",
    "evidence",
    "blocker",
    "proposal",
    "completion",
    "control",
)
AGENT_MESSAGE_STATES = (
    "queued",
    "delivered",
    "acknowledged",
    "rejected",
    "expired",
    "cancelled",
)
MAX_AGENT_MESSAGE_BYTES = 32_768
MAX_AGENT_MAILBOX_BYTES = 262_144
MAX_AGENT_MAILBOX_MESSAGES = 128

_ID_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_HANDLE_FIELDS = (
    "schema_version",
    "session",
    "agent_id",
    "parent_agent_id",
    "role",
    "status",
    "visibility",
    "revision",
    "created_at_ms",
    "deadline_at_ms",
    "resource_lease_ids",
    "checkpoint_id",
)
_MESSAGE_FIELDS = (
    "schema_version",
    "message_id",
    "sender_agent_id",
    "recipient_agent_id",
    "message_type",
    "visibility",
    "state",
    "sequence",
    "created_at_ms",
    "deadline_at_ms",
    "payload",
    "artifact_refs",
)
_MAILBOX_FIELDS = (
    "schema_version",
    "session",
    "owner_agent_id",
    "revision",
    "next_sequence",
    "messages",
)


def _integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or int(value) != value:
        return None
    return int(value)


def _exact_fields(
    value: Any, expected: tuple[str, ...], kind: str
) -> tuple[Mapping[str, Any] | None, tuple[str, ...]]:
    if not isinstance(value, Mapping):
        return None, (f"$: must be a {kind} object",)
    if any(not isinstance(name, str) for name in value):
        return None, ("$: field names must be strings",)
    issues = tuple(
        f"$.{name}: unexpected field"
        for name in sorted(value)
        if name not in expected
    ) + tuple(f"$.{name}: is required" for name in expected if name not in value)
    return (None, issues) if issues else (value, ())


def _prefix(issues: Sequence[str], path: str) -> tuple[str, ...]:
    return tuple(
        path + issue[1:] if issue.startswith("$") else f"{path}: {issue}"
        for issue in issues
    )


def _schema_issues(value: Any) -> tuple[str, ...]:
    integer = _integer(value)
    if integer is None:
        return ("$.schema_version: must be an integer",)
    if integer != RETAINED_AGENT_SCHEMA_VERSION:
        return (
            f"$.schema_version: expected {RETAINED_AGENT_SCHEMA_VERSION}, got {value!r}",
        )
    return ()


def _id_issues(value: Any, path: str) -> tuple[str, ...]:
    if not isinstance(value, str) or not value:
        return (f"{path}: must be a nonempty string",)
    if not _ID_PATTERN.fullmatch(value):
        return (f"{path}: must match {_ID_PATTERN.pattern}",)
    return ()


def _coerce_session(value: Any) -> SessionIdentity:
    if isinstance(value, SessionIdentity):
        return value
    issues = validate_session_identity(value)
    if issues:
        raise ValueError("; ".join(_prefix(issues, "$.session")))
    if not isinstance(value, Mapping):
        raise TypeError("session must be an object")
    return SessionIdentity(**dict(value))


def _coerce_artifact(value: Any) -> ArtifactIdentity:
    if isinstance(value, ArtifactIdentity):
        return value
    issues = validate_artifact_identity(value)
    if issues:
        raise ValueError("; ".join(issues))
    if not isinstance(value, Mapping):
        raise TypeError("artifact must be an object")
    return ArtifactIdentity(**dict(value))


@dataclass(frozen=True)
class RetainedAgentHandle:
    """Checkpointable identity and lifecycle projection for one retained agent."""

    schema_version: int
    session: SessionIdentity
    agent_id: str
    parent_agent_id: str | None
    role: str
    status: str
    visibility: str
    revision: int
    created_at_ms: int
    deadline_at_ms: int
    resource_lease_ids: tuple[str, ...] = ()
    checkpoint_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "session", _coerce_session(self.session))
        object.__setattr__(self, "resource_lease_ids", tuple(self.resource_lease_ids))
        issues = validate_retained_agent_handle(self)
        if issues:
            raise ValueError("; ".join(issues))
        for field in ("schema_version", "revision", "created_at_ms", "deadline_at_ms"):
            object.__setattr__(self, field, int(getattr(self, field)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session": self.session.as_dict(),
            "agent_id": self.agent_id,
            "parent_agent_id": self.parent_agent_id,
            "role": self.role,
            "status": self.status,
            "visibility": self.visibility,
            "revision": self.revision,
            "created_at_ms": self.created_at_ms,
            "deadline_at_ms": self.deadline_at_ms,
            "resource_lease_ids": list(self.resource_lease_ids),
            "checkpoint_id": self.checkpoint_id,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "RetainedAgentHandle":
        if isinstance(value, cls):
            return value
        issues = validate_retained_agent_handle(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("retained agent handle must be an object")
        return cls(
            **{
                **dict(value),
                "session": _coerce_session(value["session"]),
                "resource_lease_ids": tuple(value["resource_lease_ids"]),
            }
        )

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "RetainedAgentHandle":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        return cls.from_dict(json.loads(decoded))


def validate_retained_agent_handle(value: Any) -> tuple[str, ...]:
    if isinstance(value, RetainedAgentHandle):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _HANDLE_FIELDS, "retained agent handle")
        if fields is None:
            return issues
    issues = list(_schema_issues(fields["schema_version"]))
    issues.extend(_prefix(validate_session_identity(fields["session"]), "$.session"))
    issues.extend(_id_issues(fields["agent_id"], "$.agent_id"))
    parent = fields["parent_agent_id"]
    if parent is not None:
        issues.extend(_id_issues(parent, "$.parent_agent_id"))
        if parent == fields["agent_id"]:
            issues.append("$.parent_agent_id: cannot equal agent_id")
    if fields["role"] not in RETAINED_AGENT_ROLES:
        issues.append("$.role: unsupported retained-agent role")
    if fields["status"] not in RETAINED_AGENT_STATES:
        issues.append("$.status: unsupported retained-agent state")
    if fields["visibility"] not in AGENT_VISIBILITY_SCOPES:
        issues.append("$.visibility: unsupported visibility scope")
    revision = _integer(fields["revision"])
    created = _integer(fields["created_at_ms"])
    deadline = _integer(fields["deadline_at_ms"])
    if revision is None or revision < 0:
        issues.append("$.revision: must be a nonnegative integer")
    if created is None or created < 0:
        issues.append("$.created_at_ms: must be a nonnegative integer")
    if deadline is None or deadline < 0:
        issues.append("$.deadline_at_ms: must be a nonnegative integer")
    elif created is not None and deadline <= created:
        issues.append("$.deadline_at_ms: must be greater than created_at_ms")
    lease_ids = fields["resource_lease_ids"]
    if not isinstance(lease_ids, Sequence) or isinstance(
        lease_ids, (str, bytes, bytearray)
    ):
        issues.append("$.resource_lease_ids: must be an array")
    else:
        seen: set[str] = set()
        for index, lease_id in enumerate(lease_ids):
            issues.extend(_id_issues(lease_id, f"$.resource_lease_ids[{index}]"))
            if isinstance(lease_id, str) and lease_id in seen:
                issues.append(f"$.resource_lease_ids[{index}]: duplicate lease id")
            elif isinstance(lease_id, str):
                seen.add(lease_id)
    checkpoint_id = fields["checkpoint_id"]
    if checkpoint_id is not None:
        issues.extend(_id_issues(checkpoint_id, "$.checkpoint_id"))
    return tuple(issues)


@dataclass(frozen=True)
class AgentMailboxMessage:
    """One ordered, typed, provenance-bearing inter-agent message."""

    schema_version: int
    message_id: str
    sender_agent_id: str
    recipient_agent_id: str
    message_type: str
    visibility: str
    state: str
    sequence: int
    created_at_ms: int
    deadline_at_ms: int | None
    payload: Any
    artifact_refs: tuple[ArtifactIdentity, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "artifact_refs",
            tuple(_coerce_artifact(item) for item in self.artifact_refs),
        )
        issues = validate_agent_mailbox_message(
            {
                "schema_version": self.schema_version,
                "message_id": self.message_id,
                "sender_agent_id": self.sender_agent_id,
                "recipient_agent_id": self.recipient_agent_id,
                "message_type": self.message_type,
                "visibility": self.visibility,
                "state": self.state,
                "sequence": self.sequence,
                "created_at_ms": self.created_at_ms,
                "deadline_at_ms": self.deadline_at_ms,
                "payload": self.payload,
                "artifact_refs": [item.as_dict() for item in self.artifact_refs],
            }
        )
        if issues:
            raise ValueError("; ".join(issues))
        for field in ("schema_version", "sequence", "created_at_ms"):
            object.__setattr__(self, field, int(getattr(self, field)))
        if self.deadline_at_ms is not None:
            object.__setattr__(self, "deadline_at_ms", int(self.deadline_at_ms))
        object.__setattr__(self, "payload", freeze_json_value(self.payload))

    @cached_property
    def encoded_bytes(self) -> int:
        # This detached, frozen message never changes. Keep one size on this
        # instance; replacements and deserialized messages compute their own.
        return encoded_json_size(self.as_dict())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "message_id": self.message_id,
            "sender_agent_id": self.sender_agent_id,
            "recipient_agent_id": self.recipient_agent_id,
            "message_type": self.message_type,
            "visibility": self.visibility,
            "state": self.state,
            "sequence": self.sequence,
            "created_at_ms": self.created_at_ms,
            "deadline_at_ms": self.deadline_at_ms,
            "payload": thaw_json_value(self.payload),
            "artifact_refs": [item.as_dict() for item in self.artifact_refs],
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentMailboxMessage":
        if isinstance(value, cls):
            return value
        issues = validate_agent_mailbox_message(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("agent mailbox message must be an object")
        return cls(
            **{
                **dict(value),
                "artifact_refs": tuple(
                    _coerce_artifact(item) for item in value["artifact_refs"]
                ),
            }
        )


def validate_agent_mailbox_message(value: Any) -> tuple[str, ...]:
    issues, _ = _validate_agent_mailbox_message_with_size(value)
    return issues


def _validate_agent_mailbox_message_with_size(
    value: Any,
) -> tuple[tuple[str, ...], int | None]:
    if isinstance(value, AgentMailboxMessage):
        fields: Mapping[str, Any] = value.as_dict()
    else:
        fields, issues = _exact_fields(value, _MESSAGE_FIELDS, "agent mailbox message")
        if fields is None:
            return issues, None
    issues = list(_schema_issues(fields["schema_version"]))
    for name in ("message_id", "sender_agent_id", "recipient_agent_id"):
        issues.extend(_id_issues(fields[name], f"$.{name}"))
    if fields["message_type"] not in AGENT_MESSAGE_TYPES:
        issues.append("$.message_type: unsupported message type")
    if fields["visibility"] not in AGENT_VISIBILITY_SCOPES:
        issues.append("$.visibility: unsupported visibility scope")
    if fields["state"] not in AGENT_MESSAGE_STATES:
        issues.append("$.state: unsupported message state")
    sequence = _integer(fields["sequence"])
    created = _integer(fields["created_at_ms"])
    deadline = fields["deadline_at_ms"]
    if sequence is None or sequence < 1:
        issues.append("$.sequence: must be a positive integer")
    if created is None or created < 0:
        issues.append("$.created_at_ms: must be a nonnegative integer")
    if deadline is not None:
        deadline_integer = _integer(deadline)
        if deadline_integer is None or deadline_integer < 0:
            issues.append("$.deadline_at_ms: must be a nonnegative integer or null")
        elif created is not None and deadline_integer <= created:
            issues.append("$.deadline_at_ms: must be greater than created_at_ms")
    payload_issues = validate_json_value(fields["payload"], "$.payload")
    issues.extend(payload_issues)
    refs = fields["artifact_refs"]
    if not isinstance(refs, Sequence) or isinstance(refs, (str, bytes, bytearray)):
        issues.append("$.artifact_refs: must be an array")
    else:
        seen: set[bytes] = set()
        for index, artifact in enumerate(refs):
            artifact_issues = validate_artifact_identity(artifact)
            issues.extend(_prefix(artifact_issues, f"$.artifact_refs[{index}]"))
            if isinstance(artifact, ArtifactIdentity):
                artifact_payload: Any = artifact.as_dict()
            elif isinstance(artifact, Mapping):
                artifact_payload = artifact
            else:
                artifact_payload = None
            identity_key = (
                json.dumps(
                    artifact_payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
                if artifact_payload is not None and not artifact_issues
                else None
            )
            if identity_key is not None and identity_key in seen:
                issues.append(f"$.artifact_refs[{index}]: duplicate artifact reference")
            elif identity_key is not None:
                seen.add(identity_key)
    canonical_size = None
    if not issues:
        try:
            size = encoded_json_size(fields)
            canonical_size = size
        except ValueError as exc:
            issues.append(f"$: message payload cannot be canonically JSON-encoded: {exc}")
        else:
            if size > MAX_AGENT_MESSAGE_BYTES:
                issues.append(
                    f"$: encoded size exceeds {MAX_AGENT_MESSAGE_BYTES} bytes; publish large data as an artifact reference"
                )
    return tuple(issues), canonical_size


@dataclass(frozen=True)
class AgentMailboxSnapshot:
    """Complete bounded mailbox queue for one retained agent."""

    schema_version: int
    session: SessionIdentity
    owner_agent_id: str
    revision: int
    next_sequence: int
    messages: tuple[AgentMailboxMessage, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "session", _coerce_session(self.session))
        object.__setattr__(
            self,
            "messages",
            tuple(AgentMailboxMessage.from_dict(item) for item in self.messages),
        )
        # Each message above has passed its constructor and owns a detached,
        # frozen payload. Check queue relationships and bounds here without
        # re-encoding every unchanged payload on every message transition.
        # The public validator still fully checks messages from any caller.
        issues = _validate_agent_mailbox_snapshot(self, validated_messages=True)
        if issues:
            raise ValueError("; ".join(issues))
        for field in ("schema_version", "revision", "next_sequence"):
            object.__setattr__(self, field, int(getattr(self, field)))
        object.__setattr__(
            self, "messages", tuple(sorted(self.messages, key=lambda item: item.sequence))
        )

    @cached_property
    def encoded_bytes(self) -> int:
        return sum(message.encoded_bytes for message in self.messages)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session": self.session.as_dict(),
            "owner_agent_id": self.owner_agent_id,
            "revision": self.revision,
            "next_sequence": self.next_sequence,
            "messages": [message.as_dict() for message in self.messages],
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentMailboxSnapshot":
        if isinstance(value, cls):
            return value
        issues = validate_agent_mailbox_snapshot(value)
        if issues:
            raise ValueError("; ".join(issues))
        if not isinstance(value, Mapping):
            raise TypeError("agent mailbox snapshot must be an object")
        return cls(
            schema_version=value["schema_version"],
            session=_coerce_session(value["session"]),
            owner_agent_id=value["owner_agent_id"],
            revision=value["revision"],
            next_sequence=value["next_sequence"],
            messages=tuple(
                AgentMailboxMessage.from_dict(item) for item in value["messages"]
            ),
        )

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes | str) -> "AgentMailboxSnapshot":
        decoded = data.decode("utf-8") if isinstance(data, bytes) else data
        return cls.from_dict(json.loads(decoded))


def validate_agent_mailbox_snapshot(value: Any) -> tuple[str, ...]:
    return _validate_agent_mailbox_snapshot(value, validated_messages=False)


def _validate_agent_mailbox_snapshot(
    value: Any, *, validated_messages: bool,
) -> tuple[str, ...]:
    if isinstance(value, AgentMailboxSnapshot):
        fields: Mapping[str, Any] = {
            name: getattr(value, name) for name in _MAILBOX_FIELDS
        }
    else:
        fields, issues = _exact_fields(value, _MAILBOX_FIELDS, "agent mailbox snapshot")
        if fields is None:
            return issues
    issues = list(_schema_issues(fields["schema_version"]))
    issues.extend(_prefix(validate_session_identity(fields["session"]), "$.session"))
    issues.extend(_id_issues(fields["owner_agent_id"], "$.owner_agent_id"))
    revision = _integer(fields["revision"])
    next_sequence = _integer(fields["next_sequence"])
    if revision is None or revision < 0:
        issues.append("$.revision: must be a nonnegative integer")
    if next_sequence is None or next_sequence < 1:
        issues.append("$.next_sequence: must be a positive integer")
    messages = fields["messages"]
    if not isinstance(messages, Sequence) or isinstance(
        messages, (str, bytes, bytearray)
    ):
        issues.append("$.messages: must be an array")
        return tuple(issues)
    if len(messages) > MAX_AGENT_MAILBOX_MESSAGES:
        issues.append(
            f"$.messages: must contain at most {MAX_AGENT_MAILBOX_MESSAGES} messages"
        )
    ids: set[str] = set()
    sequences: set[int] = set()
    total_bytes = 0
    highest_sequence = 0
    for index, message in enumerate(messages):
        if validated_messages and isinstance(message, AgentMailboxMessage):
            message_issues, canonical_size = (), message.encoded_bytes
        else:
            message_issues, canonical_size = _validate_agent_mailbox_message_with_size(message)
        issues.extend(_prefix(message_issues, f"$.messages[{index}]"))
        if isinstance(message, AgentMailboxMessage):
            payload = {
                "message_id": message.message_id,
                "sequence": message.sequence,
                "recipient_agent_id": message.recipient_agent_id,
            }
        elif isinstance(message, Mapping):
            payload = message
        else:
            continue
        message_id = payload.get("message_id")
        if isinstance(message_id, str):
            if message_id in ids:
                issues.append(f"$.messages[{index}].message_id: duplicate message id")
            ids.add(message_id)
        sequence = _integer(payload.get("sequence"))
        if sequence is not None:
            if sequence in sequences:
                issues.append(f"$.messages[{index}].sequence: duplicate sequence")
            sequences.add(sequence)
            highest_sequence = max(highest_sequence, sequence)
        if payload.get("recipient_agent_id") != fields["owner_agent_id"]:
            issues.append(f"$.messages[{index}].recipient_agent_id: must match mailbox owner")
        if not message_issues:
            # Public validation computes its own size. Construction can reuse
            # the size of an already validated immutable message.
            total_bytes += (
                canonical_size
                if canonical_size is not None
                else encoded_json_size(
                    message.as_dict() if isinstance(message, AgentMailboxMessage) else payload
                )
            )
    if next_sequence is not None and next_sequence <= highest_sequence:
        issues.append("$.next_sequence: must be greater than every message sequence")
    if total_bytes > MAX_AGENT_MAILBOX_BYTES:
        issues.append(
            f"$.messages: encoded size exceeds {MAX_AGENT_MAILBOX_BYTES} bytes"
        )
    return tuple(issues)


__all__ = [
    "AGENT_MESSAGE_STATES",
    "AGENT_MESSAGE_TYPES",
    "AGENT_VISIBILITY_SCOPES",
    "MAX_AGENT_MAILBOX_BYTES",
    "MAX_AGENT_MAILBOX_MESSAGES",
    "MAX_AGENT_MESSAGE_BYTES",
    "RETAINED_AGENT_ROLES",
    "RETAINED_AGENT_SCHEMA_VERSION",
    "RETAINED_AGENT_STATES",
    "AgentMailboxMessage",
    "AgentMailboxSnapshot",
    "RetainedAgentHandle",
    "validate_agent_mailbox_message",
    "validate_agent_mailbox_snapshot",
    "validate_retained_agent_handle",
]
