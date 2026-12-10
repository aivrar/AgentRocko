"""Verified context compaction, restore, fork, and handoff authority."""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import time
from contextlib import nullcontext
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .bounded_json import loads_bounded_json
from .contract_spine import SessionIdentity
from .durable_agent_graph import DurableAgentGraphAuthority
from .harness_artifacts import ImmutableHarnessArtifact, ImmutableHarnessArtifactStore
from .harness_context import (
    ContextCapacityError, ContextLossReceipt, HarnessContextProjection,
    WORKFLOW_NOTIFICATION_PREFIX, IMPORTED_CONTEXT_PREFIX, SAVED_WORK_PREFIX, MEDIA_RESULT_PREFIX, RUNTIME_RESULT_PREFIX, recalled_user_content,
)
from .harness_event_store import (
    HarnessEvent,
    HarnessEventSpec,
    HarnessEventStore,
    HarnessExecutionLease,
    operation_stream_id,
    session_stream_id,
)
from .model_provider import ModelMessage


CONTEXT_CHECKPOINT_SCHEMA_VERSION = 1
# Source272: a New chat checkpoint states its omission as a counted, versioned rule instead of listing every id.
CONTEXT_CHECKPOINT_RULE_SCHEMA_VERSION = 2
CONTEXT_OMISSION_RULE = "unselected_messages_in_sources"
CONTEXT_OMISSION_RULE_VERSION = 1
_OMISSION_DIGEST_DOMAIN = "ar.checkpoint.omission.rule.v1"
_MERGED_LOSS_DIGEST_DOMAIN = "ar.context.loss.merged.v1"
MAX_CONTEXT_CHECKPOINT_JSON_BYTES = 2 * 1024 * 1024
MAX_CONTEXT_CHECKPOINT_EVENTS = 100_000
MAX_CONTEXT_CHECKPOINT_MESSAGE_BYTES = 64 * 1024
MAX_CONTEXT_CHECKPOINT_SUMMARY_BYTES = 32 * 1024
MAX_CONTEXT_CHECKPOINT_MESSAGES = 4_096
MAX_CONTEXT_CHECKPOINT_SOURCES = 256
MAX_CONTEXT_HANDOFF_BYTES = 64 * 1024
AUTOMATIC_CHECKPOINT_NOTICE = (
    "Automatic deterministic checkpoint retaining exact selected messages. "
    "Older omitted exact messages remain in searchable canonical history. "
    "This notice is not a semantic summary and grants no authority."
)

CONTEXT_CHECKPOINT_TRIGGERS = (
    "manual",
    "high_watermark",
    "provider_switch",
    "passivation",
    "handoff",
    "recovery",
)
CONTEXT_HANDOFF_MODES = ("fork", "handoff")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_MESSAGE_EVENT_ROLES = {
    "chat.context.imported": "user",
    "context.system": "system",
    "chat.user.message": "user",
    "chat.assistant.message": "assistant",
    "chat.notification.message": "user",
    "chat.work.saved": "user",
    "chat.media.result": "user",
    "chat.runtime.result": "user",
    "operation.objective.accepted": "user",
    "operation.constraint.accepted": "user",
    "operation.inspection.completed": "user",
    "operation.steer.accepted": "user",
}
_MESSAGE_EVENT_PREFIXES = {
    "chat.context.imported": IMPORTED_CONTEXT_PREFIX,
    "chat.notification.message": WORKFLOW_NOTIFICATION_PREFIX,
    "chat.work.saved": SAVED_WORK_PREFIX,
    "chat.media.result": MEDIA_RESULT_PREFIX,
    "chat.runtime.result": RUNTIME_RESULT_PREFIX,
    "operation.objective.accepted": "Durable operation objective:\n",
    "operation.constraint.accepted": "Exact user constraint:\n",
    "operation.inspection.completed": "Bounded repository inspection:\n",
    "operation.steer.accepted": "User steering instruction:\n",
}
MAX_CONTEXT_CHECKPOINT_RETAINED_MESSAGE_BYTES = (
    MAX_CONTEXT_CHECKPOINT_MESSAGE_BYTES
    + max(len(prefix.encode("utf-8")) for prefix in _MESSAGE_EVENT_PREFIXES.values())
)
_DEFAULT_REQUIRED_EVENT_TYPES = frozenset(
    {
        "context.system",
        "operation.objective.accepted",
        "operation.constraint.accepted",
        "operation.steer.accepted",
    }
)


class ContextCheckpointError(RuntimeError):
    """Base checkpoint build, persistence, or restore failure."""


class ContextCheckpointIntegrityError(ContextCheckpointError):
    """Raised when checkpoint evidence no longer matches canonical history."""


class ContextMessageCapacityError(ContextCapacityError):
    def __init__(self, required: int, limit: int, *, checkpoint_notice: bool = False, tail_reserve: int = 0) -> None:
        notice = " including the checkpoint notice" if checkpoint_notice else ""
        reserve = f" with {tail_reserve} reserved for the reply and next request" if tail_reserve else ""
        super().__init__(f"Required chat context needs {required} messages{notice}. The limit is {limit} messages{reserve}.")


def check_chat_history_capacity(projection: HarnessContextProjection) -> None:
    from .mediated_model_tools import CHAT_HISTORY_MAX_MESSAGES

    if len(projection.messages) > CHAT_HISTORY_MAX_MESSAGES:
        raise ContextMessageCapacityError(len(projection.messages), CHAT_HISTORY_MAX_MESSAGES)


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _optional_identifier(value: Any, field: str) -> str | None:
    return None if value is None else _identifier(value, field)


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _strict(value: Any, field: str, expected: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [key for key in expected if key not in value]
    unexpected = sorted(key for key in value if key not in expected)
    if missing or unexpected:
        raise ValueError(
            f"{field} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {key: value[key] for key in expected}


def _canonical_json(value: Mapping[str, Any], *, maximum: int) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > maximum:
        raise ValueError("canonical JSON exceeds its byte limit")
    return encoded


def _message_bytes(message: ModelMessage) -> int:
    return len(
        json.dumps(
            message.as_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    )


def _event_message(event: HarnessEvent) -> ModelMessage | None:
    role = _MESSAGE_EVENT_ROLES.get(event.event_type)
    if role is None:
        return None
    content = event.payload.get("content")
    if not isinstance(content, str) or not content:
        raise ContextCheckpointIntegrityError(
            f"{event.event_type} requires nonempty payload.content"
        )
    if event.event_type == "chat.user.message":
        content = recalled_user_content(content, event.payload.get("memory_context"))
    if len(content.encode("utf-8")) > MAX_CONTEXT_CHECKPOINT_MESSAGE_BYTES:
        raise ContextCheckpointError("one context message exceeds its byte limit")
    return ModelMessage(role, _MESSAGE_EVENT_PREFIXES.get(event.event_type, "") + content)


@dataclass(frozen=True)
class ContextSourceReceipt:
    stream_id: str
    first_sequence: int
    last_sequence: int
    event_count: int
    head_event_hash: str

    def __post_init__(self) -> None:
        _identifier(self.stream_id, "stream_id")
        _positive(self.first_sequence, "first_sequence")
        _positive(self.last_sequence, "last_sequence")
        _positive(self.event_count, "event_count")
        if self.last_sequence < self.first_sequence:
            raise ValueError("last_sequence cannot precede first_sequence")
        if self.event_count != self.last_sequence - self.first_sequence + 1:
            raise ValueError("event_count must match the contiguous source range")
        _sha256(self.head_event_hash, "head_event_hash")

    def as_dict(self) -> dict[str, Any]:
        return {
            "stream_id": self.stream_id,
            "first_sequence": self.first_sequence,
            "last_sequence": self.last_sequence,
            "event_count": self.event_count,
            "head_event_hash": self.head_event_hash,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ContextSourceReceipt":
        return cls(**_strict(value, "source_receipt", tuple(cls.__dataclass_fields__)))


@dataclass(frozen=True)
class CheckpointMessage:
    source_event_id: str
    source_event_hash: str
    role: str
    content: str
    required: bool
    context_group_id: str | None

    def __post_init__(self) -> None:
        _identifier(self.source_event_id, "source_event_id")
        _sha256(self.source_event_hash, "source_event_hash")
        if self.role not in ("system", "user", "assistant"):
            raise ValueError("message role is unsupported")
        if not isinstance(self.content, str) or not self.content:
            raise ValueError("message content must be nonempty")
        if len(self.content.encode("utf-8")) > MAX_CONTEXT_CHECKPOINT_RETAINED_MESSAGE_BYTES:
            raise ValueError("message content exceeds its byte limit")
        if not isinstance(self.required, bool):
            raise TypeError("required must be a boolean")
        object.__setattr__(
            self,
            "context_group_id",
            _optional_identifier(self.context_group_id, "context_group_id"),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_event_id": self.source_event_id,
            "source_event_hash": self.source_event_hash,
            "role": self.role,
            "content": self.content,
            "required": self.required,
            "context_group_id": self.context_group_id,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "CheckpointMessage":
        return cls(**_strict(value, "checkpoint_message", tuple(cls.__dataclass_fields__)))

    def model_message(self) -> ModelMessage:
        return ModelMessage(self.role, self.content)


def _omission_rule(value: Any) -> dict[str, Any]:
    """Source272: the frozen meaning of a schema 2 omission. The type set is stored with it, so a later change to
    which events are messages never changes what an old checkpoint said it left out."""
    fields = _strict(value, "omission", ("rule", "rule_version", "message_types", "count"))
    if fields["rule"] != CONTEXT_OMISSION_RULE or fields["rule_version"] != CONTEXT_OMISSION_RULE_VERSION:
        raise ValueError("omission rule is unsupported")
    types = fields["message_types"]
    if (not isinstance(types, (list, tuple)) or not 1 <= len(types) <= 64
            or any(not isinstance(item, str) or _ID.fullmatch(item) is None for item in types)
            or list(types) != sorted(set(types))):
        raise ValueError("omission message_types must be a sorted unique list of event types")
    count = fields["count"]
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("omission count must be a nonnegative integer")
    return {"rule": fields["rule"], "rule_version": fields["rule_version"], "message_types": list(types),
            "count": count}


def omission_digest(omission: Mapping[str, Any], sources, selected_event_ids) -> str:
    """Source272: the labelled digest of a stated omission: its rule, type set and count, the receipts it covers and
    the ids it kept. It is not the hash of an id list and is never compared with one."""
    preimage = {"domain": _OMISSION_DIGEST_DOMAIN, "omission": dict(omission),
                "sources": [item.as_dict() for item in sorted(sources, key=lambda item: item.stream_id)],
                "selected_event_ids": sorted(selected_event_ids)}
    return hashlib.sha256(json.dumps(preimage, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class VerifiedContextCheckpoint:
    schema_version: int
    checkpoint_id: str
    capsule_id: str
    operation_id: str | None
    parent_checkpoint_id: str | None
    created_at_ns: int
    trigger: str
    summary: str
    sources: tuple[ContextSourceReceipt, ...]
    messages: tuple[CheckpointMessage, ...]
    required_event_ids: tuple[str, ...]
    omitted_event_ids: tuple[str, ...]
    omitted_sha256: str
    source_message_bytes: int | None
    projected_message_bytes: int
    omission: Mapping[str, Any] | None = None  # Source272: schema 2 only, in place of the id list.

    def __post_init__(self) -> None:
        if self.schema_version not in (CONTEXT_CHECKPOINT_SCHEMA_VERSION, CONTEXT_CHECKPOINT_RULE_SCHEMA_VERSION):
            raise ValueError("schema_version is unsupported")
        for field in ("checkpoint_id", "capsule_id"):
            _identifier(getattr(self, field), field)
        object.__setattr__(
            self,
            "operation_id",
            _optional_identifier(self.operation_id, "operation_id"),
        )
        object.__setattr__(
            self,
            "parent_checkpoint_id",
            _optional_identifier(self.parent_checkpoint_id, "parent_checkpoint_id"),
        )
        _positive(self.created_at_ns, "created_at_ns")
        if self.trigger not in CONTEXT_CHECKPOINT_TRIGGERS:
            raise ValueError("checkpoint trigger is unsupported")
        if not isinstance(self.summary, str):
            raise TypeError("summary must be text")
        if len(self.summary.encode("utf-8")) > MAX_CONTEXT_CHECKPOINT_SUMMARY_BYTES:
            raise ValueError("summary exceeds its byte limit")
        sources = tuple(
            item
            if isinstance(item, ContextSourceReceipt)
            else ContextSourceReceipt.from_dict(item)
            for item in self.sources
        )
        if not sources or len(sources) > MAX_CONTEXT_CHECKPOINT_SOURCES:
            raise ValueError("sources must contain a bounded nonempty set")
        if len({item.stream_id for item in sources}) != len(sources):
            raise ValueError("source stream IDs must be unique")
        object.__setattr__(
            self, "sources", tuple(sorted(sources, key=lambda item: item.stream_id))
        )
        messages = tuple(
            item if isinstance(item, CheckpointMessage) else CheckpointMessage.from_dict(item)
            for item in self.messages
        )
        if not messages or len(messages) > MAX_CONTEXT_CHECKPOINT_MESSAGES:
            raise ValueError("messages must contain a bounded nonempty set")
        if len({item.source_event_id for item in messages}) != len(messages):
            raise ValueError("checkpoint message event IDs must be unique")
        object.__setattr__(self, "messages", messages)
        required = tuple(sorted(_identifier(item, "required_event_id") for item in self.required_event_ids))
        omitted = tuple(sorted(_identifier(item, "omitted_event_id") for item in self.omitted_event_ids))
        if len(set(required)) != len(required) or len(set(omitted)) != len(omitted):
            raise ValueError("required and omitted event IDs must be unique")
        selected_ids = {item.source_event_id for item in messages}
        if not set(required) <= selected_ids:
            raise ValueError("required events must remain in checkpoint messages")
        if selected_ids & set(omitted):
            raise ValueError("selected and omitted event IDs cannot overlap")
        if {item.source_event_id for item in messages if item.required} != set(required):
            raise ValueError("required message flags must match required_event_ids")
        object.__setattr__(self, "required_event_ids", required)
        object.__setattr__(self, "omitted_event_ids", omitted)
        _sha256(self.omitted_sha256, "omitted_sha256")
        if self.schema_version == CONTEXT_CHECKPOINT_SCHEMA_VERSION:
            if self.omission is not None:
                raise ValueError("schema 1 checkpoints list omitted ids and carry no omission rule")
            observed_omitted_hash = hashlib.sha256(
                json.dumps(omitted, ensure_ascii=False, separators=(",", ":")).encode(
                    "utf-8"
                )
            ).hexdigest()
            if self.omitted_sha256 != observed_omitted_hash:
                raise ValueError("omitted_sha256 does not match omitted_event_ids")
            _positive(self.source_message_bytes, "source_message_bytes")
        else:
            # Source272: the rule covers one whole stream; the receipt's head hash fixes every event in it.
            if omitted:
                raise ValueError("schema 2 checkpoints state omission as a rule, not ids")
            if self.source_message_bytes is not None:
                raise ValueError("schema 2 checkpoints do not measure source message bytes")
            if len(sources) != 1 or sources[0].first_sequence != 1:
                raise ValueError("an omission rule covers one whole stream from its first event")
            omission = _omission_rule(self.omission)
            object.__setattr__(self, "omission", omission)
            if self.omitted_sha256 != omission_digest(omission, sources, selected_ids):
                raise ValueError("omitted_sha256 does not match the omission rule")
        _positive(self.projected_message_bytes, "projected_message_bytes")
        observed_projected = sum(_message_bytes(item.model_message()) for item in messages)
        if observed_projected != self.projected_message_bytes:
            raise ValueError("projected_message_bytes does not match messages")
        if self.source_message_bytes is not None and self.projected_message_bytes > self.source_message_bytes:
            raise ValueError("checkpoint messages must not exceed source messages")

    @property
    def omitted_count(self) -> int:
        """Source272: how many messages this checkpoint left out, listed (schema 1) or stated by its rule (schema 2)."""
        return len(self.omitted_event_ids) if self.omission is None else self.omission["count"]

    @property
    def loss_receipt(self) -> ContextLossReceipt | None:
        if not self.omitted_count:
            return None
        return ContextLossReceipt(
            omitted_event_ids=self.omitted_event_ids,
            omitted_sha256=self.omitted_sha256,
            reason="verified_context_checkpoint",
            omitted_count=self.omitted_count,
            rule_checkpoint_id=None if self.omission is None else self.checkpoint_id,
        )

    def as_dict(self) -> dict[str, Any]:
        value = {
            "schema_version": self.schema_version,
            "checkpoint_id": self.checkpoint_id,
            "capsule_id": self.capsule_id,
            "operation_id": self.operation_id,
            "parent_checkpoint_id": self.parent_checkpoint_id,
            "created_at_ns": self.created_at_ns,
            "trigger": self.trigger,
            "summary": self.summary,
            "sources": [item.as_dict() for item in self.sources],
            "messages": [item.as_dict() for item in self.messages],
            "required_event_ids": list(self.required_event_ids),
            "omitted_event_ids": list(self.omitted_event_ids),
            "omitted_sha256": self.omitted_sha256,
            "source_message_bytes": self.source_message_bytes,
            "projected_message_bytes": self.projected_message_bytes,
        }
        if self.omission is not None:  # Source272: schema 2 states the rule in place of the id list.
            del value["omitted_event_ids"]
            value["omission"] = dict(self.omission)
        return value

    def to_json(self) -> bytes:
        return _canonical_json(
            self.as_dict(), maximum=MAX_CONTEXT_CHECKPOINT_JSON_BYTES
        )

    def sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "VerifiedContextCheckpoint":
        names = tuple(name for name in cls.__dataclass_fields__ if name != "omission")
        if isinstance(value, Mapping) and value.get("schema_version") == CONTEXT_CHECKPOINT_RULE_SCHEMA_VERSION:
            # Source272: schema 2 has the omission rule in place of the id list; schema 1 keeps its exact field set.
            names = tuple("omission" if name == "omitted_event_ids" else name for name in names)
        fields = _strict(value, "context_checkpoint", names)
        return cls(
            schema_version=fields["schema_version"],
            checkpoint_id=fields["checkpoint_id"],
            capsule_id=fields["capsule_id"],
            operation_id=fields["operation_id"],
            parent_checkpoint_id=fields["parent_checkpoint_id"],
            created_at_ns=fields["created_at_ns"],
            trigger=fields["trigger"],
            summary=fields["summary"],
            sources=tuple(ContextSourceReceipt.from_dict(item) for item in fields["sources"]),
            messages=tuple(CheckpointMessage.from_dict(item) for item in fields["messages"]),
            required_event_ids=tuple(fields["required_event_ids"]),
            omitted_event_ids=tuple(fields.get("omitted_event_ids", ())),
            omitted_sha256=fields["omitted_sha256"],
            source_message_bytes=fields["source_message_bytes"],
            projected_message_bytes=fields["projected_message_bytes"],
            omission=fields.get("omission"),
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "VerifiedContextCheckpoint":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_CONTEXT_CHECKPOINT_JSON_BYTES)
        )


@dataclass(frozen=True)
class ContextCheckpointArtifact:
    checkpoint_id: str
    checkpoint_sha256: str
    artifact: ImmutableHarnessArtifact

    def __post_init__(self) -> None:
        _identifier(self.checkpoint_id, "checkpoint_id")
        _sha256(self.checkpoint_sha256, "checkpoint_sha256")
        if not isinstance(self.artifact, ImmutableHarnessArtifact):
            raise TypeError("artifact must be an ImmutableHarnessArtifact")
        if self.artifact.sha256 != self.checkpoint_sha256:
            raise ValueError("checkpoint and artifact SHA-256 differ")

    def as_dict(self) -> dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "checkpoint_sha256": self.checkpoint_sha256,
            "artifact": self.artifact.as_dict(),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ContextCheckpointArtifact":
        fields = _strict(
            value,
            "checkpoint_artifact",
            ("checkpoint_id", "checkpoint_sha256", "artifact"),
        )
        artifact_value = fields["artifact"]
        if not isinstance(artifact_value, Mapping) or set(artifact_value) != {
            "artifact_id",
            "sha256",
            "size_bytes",
            "media_type",
            "relative_path",
        }:
            raise ValueError("checkpoint artifact identity is malformed")
        return cls(
            checkpoint_id=fields["checkpoint_id"],
            checkpoint_sha256=fields["checkpoint_sha256"],
            artifact=ImmutableHarnessArtifact(**dict(artifact_value)),
        )


@dataclass(frozen=True)
class ContextHandoffPacket:
    schema_version: int
    handoff_id: str
    mode: str
    source_capsule_id: str
    target_capsule_id: str
    visibility_grant_id: str
    checkpoint: ContextCheckpointArtifact
    created_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != CONTEXT_CHECKPOINT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in (
            "handoff_id",
            "source_capsule_id",
            "target_capsule_id",
            "visibility_grant_id",
        ):
            _identifier(getattr(self, field), field)
        if self.source_capsule_id == self.target_capsule_id:
            raise ValueError("handoff source and target must differ")
        if self.mode not in CONTEXT_HANDOFF_MODES:
            raise ValueError("handoff mode is unsupported")
        if not isinstance(self.checkpoint, ContextCheckpointArtifact):
            raise TypeError("checkpoint must be a ContextCheckpointArtifact")
        _positive(self.created_at_ns, "created_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "handoff_id": self.handoff_id,
            "mode": self.mode,
            "source_capsule_id": self.source_capsule_id,
            "target_capsule_id": self.target_capsule_id,
            "visibility_grant_id": self.visibility_grant_id,
            "checkpoint": self.checkpoint.as_dict(),
            "created_at_ns": self.created_at_ns,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict(), maximum=MAX_CONTEXT_HANDOFF_BYTES)


@dataclass(frozen=True)
class CommittedContextCheckpoint:
    reference: ContextCheckpointArtifact
    event: HarnessEvent

    def __post_init__(self) -> None:
        if not isinstance(self.reference, ContextCheckpointArtifact):
            raise TypeError("reference must be a ContextCheckpointArtifact")
        if not isinstance(self.event, HarnessEvent):
            raise TypeError("event must be a HarnessEvent")
        if self.event.event_type != "context.checkpoint.committed":
            raise ValueError("event is not a checkpoint commit")
        if self.event.payload.get("checkpoint_sha256") != self.reference.checkpoint_sha256:
            raise ValueError("checkpoint commit hash does not match reference")


NEW_CHAT_EVENT = "chat.new_chat.started"
# Source268: what a New chat checkpoint is built from: the message events and the earlier checkpoint commits (its
# parent). The rest of a session (routing receipts, execution records) is most of its bytes and none of its messages.
# New chat marks only set the floor a retain_recent checkpoint fills above, so a New chat does not read them.
NEW_CHAT_INPUT_EVENT_TYPES = frozenset(_MESSAGE_EVENT_ROLES) | {"context.checkpoint.committed"}
# Source272: what a New chat keeps (the required message types; a group they belong to may add others) with the
# commits that name its parent, and the message types its omission rule counts.
NEW_CHAT_KEPT_EVENT_TYPES = _DEFAULT_REQUIRED_EVENT_TYPES | {"context.checkpoint.committed"}
OMISSION_MESSAGE_TYPES = tuple(sorted(_MESSAGE_EVENT_ROLES))


def newest_checkpoint_commit(events):
    """Source272 (auditor (a)): the commit a context restores from, or None. Within one stream the stream's own order
    decides, never occurred_at_ns, which a caller can supply: a slow commit landing after a newer one must not outrank
    it (the window and recall already take the newest by sequence). Commits from several streams share no sequence,
    so their times decide."""
    commits = [item for item in events if item.event_type == "context.checkpoint.committed"]
    if not commits:
        return None
    if len({item.stream_id for item in commits}) == 1:
        return max(commits, key=lambda item: item.sequence)
    return max(commits, key=lambda item: (item.occurred_at_ns, item.sequence))


def loss_recorded_by(loss: ContextLossReceipt, prior: "VerifiedContextCheckpoint", events) -> bool:
    """Source272: True when every message `loss` omits is one `prior` already recorded as omitted. A part stated by a
    rule belongs to the checkpoint it names. Listed ids are checked against a schema 1 list, or against a schema 2 rule
    by where the event lies: in the rule's receipt range, of a frozen message type, and not kept. Anything that cannot
    be resolved counts as new loss."""
    if loss.rule_checkpoint_id is not None and loss.rule_checkpoint_id != prior.checkpoint_id:
        return False
    listed = set(loss.omitted_event_ids)
    if prior.omission is None:
        return loss.rule_checkpoint_id is None and listed <= set(prior.omitted_event_ids)
    by_id = {item.event_id: item for item in events}
    kept = {item.source_event_id for item in prior.messages}
    types = set(prior.omission["message_types"])
    ranges = {item.stream_id: (item.first_sequence, item.last_sequence) for item in prior.sources}
    for event_id in listed:
        event = by_id.get(event_id)
        span = None if event is None else ranges.get(event.stream_id)
        if (span is None or not span[0] <= event.sequence <= span[1] or event.event_type not in types
                or event_id in kept):
            return False
    return True


def merge_loss_receipts(base: ContextLossReceipt | None, tail: ContextLossReceipt | None, *, source_last=None,
                        tail_events=()) -> ContextLossReceipt | None:
    """Source272: the loss of a restored checkpoint plus its tail. Tail events lie past the checkpoint's receipt
    (source_last, per stream), so the parts are disjoint and their counts add; that is checked, not assumed. Listed-only
    losses keep the exact union list and its hash, as before; a loss with a rule part gets its own labelled digest."""
    if base is not None and tail is not None:
        if source_last is None:
            raise TypeError("merging a base and a tail loss needs the base's source_last")
        by_id = {item.event_id: item for item in tail_events}
        for event_id in tail.omitted_event_ids:
            event = by_id.get(event_id)
            if event is None or event.sequence <= source_last.get(event.stream_id, 0):
                raise ContextCheckpointIntegrityError("a checkpoint tail loss overlaps its base")
    parts = [item for item in (base, tail) if item is not None]
    if not parts:
        return None
    omitted = tuple(sorted({event_id for item in parts for event_id in item.omitted_event_ids}))
    rule = next((item.rule_checkpoint_id for item in parts if item.rule_checkpoint_id is not None), None)
    if rule is None:
        return ContextLossReceipt(
            omitted_event_ids=omitted,
            omitted_sha256=hashlib.sha256(
                json.dumps(omitted, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest(),
            reason="verified_checkpoint_plus_tail")
    preimage = {"domain": _MERGED_LOSS_DIGEST_DOMAIN, "omitted_event_ids": list(omitted),
                "parts": [{"omitted_sha256": item.omitted_sha256, "omitted_count": item.omitted_count,
                           "rule_checkpoint_id": item.rule_checkpoint_id} for item in parts]}
    return ContextLossReceipt(
        omitted_event_ids=omitted,
        omitted_sha256=hashlib.sha256(json.dumps(preimage, ensure_ascii=False, sort_keys=True,
                                                 separators=(",", ":")).encode("utf-8")).hexdigest(),
        reason="verified_checkpoint_plus_tail",
        omitted_count=sum(item.omitted_count for item in parts),
        rule_checkpoint_id=rule)


def _explicit_group_id(value: Any) -> str:
    """Source272 (auditor): "event/<id>" names an event's own implicit group, so an explicit group cannot claim it and
    quietly join a required event's group."""
    group = _identifier(value, "context_group_id")
    if group.startswith("event/"):
        raise ValueError("context_group_id must not use the reserved event/ prefix")
    return group


def build_verified_context_checkpoint(
    events: Iterable[HarnessEvent],
    *,
    checkpoint_id: str,
    capsule_id: str,
    operation_id: str | None,
    parent_checkpoint_id: str | None,
    created_at_ns: int,
    trigger: str,
    summary: str,
    max_projected_bytes: int,
    max_projected_messages: int | None = None,
    required_event_ids: Sequence[str] = (),
    selected_event_ids: Sequence[str] = (),
    source_receipts: Sequence[ContextSourceReceipt] = (),
    retain_recent: bool = True,
    omit_recent_event_ids: Collection[str] = (),
    new_chat=None,
) -> VerifiedContextCheckpoint:
    """Build a smaller exact-message checkpoint with group-safe omissions."""

    if (
        isinstance(max_projected_bytes, bool)
        or not isinstance(max_projected_bytes, int)
        or max_projected_bytes < 1024
    ):
        raise ValueError("max_projected_bytes must be at least 1024")
    if max_projected_messages is not None and (
        type(max_projected_messages) is not int or max_projected_messages < 1
    ):
        raise ValueError("max_projected_messages must be a positive integer")
    ordered = tuple(
        sorted(events, key=lambda item: (item.occurred_at_ns, item.event_id))
    )
    if not ordered or len(ordered) > MAX_CONTEXT_CHECKPOINT_EVENTS:
        raise ValueError("events must contain a bounded nonempty set")
    if any(not isinstance(item, HarnessEvent) for item in ordered):
        raise TypeError("events must contain HarnessEvent values")
    ids = [item.event_id for item in ordered]
    if len(set(ids)) != len(ids):
        raise ValueError("event IDs must be unique")
    explicit_required = {_identifier(item, "required_event_id") for item in required_event_ids}
    unknown_required = sorted(explicit_required - set(ids))
    if unknown_required:
        raise ValueError(f"required events are missing: {unknown_required}")
    explicit_selected = {_identifier(item, "selected_event_id") for item in selected_event_ids}
    if explicit_selected - set(ids):
        raise ValueError("selected events are missing")

    candidates: list[tuple[HarnessEvent, ModelMessage, int, str]] = []
    groups: dict[str, list[int]] = defaultdict(list)
    for event in ordered:
        message = _event_message(event)
        if message is None:
            continue
        group_value = event.payload.get("context_group_id")
        group_id = (
            _explicit_group_id(group_value)
            if group_value is not None
            else f"event/{event.event_id}"
        )
        candidates.append((event, message, _message_bytes(message), group_id))
        groups[group_id].append(len(candidates) - 1)
    if not candidates:
        raise ValueError("events contain no model-facing messages")

    required_ids = {
        event.event_id
        for event, _, _, _ in candidates
        if event.event_type in _DEFAULT_REQUIRED_EVENT_TYPES
        or event.event_id in explicit_required
    }
    required_groups = {
        group_id
        for event, _, _, group_id in candidates
        if event.event_id in required_ids
    }
    required_indexes = {
        index for group_id in required_groups for index in groups[group_id]
    }
    required_ids |= {candidates[index][0].event_id for index in required_indexes}
    if explicit_selected - {event.event_id for event, _, _, _ in candidates}:
        raise ValueError("selected events must contain model-facing messages")
    selected_groups = {
        group_id
        for event, _, _, group_id in candidates
        if event.event_id in explicit_selected
    }
    selected = set(required_indexes)
    selected.update(index for group_id in selected_groups for index in groups[group_id])
    used = sum(candidates[index][2] for index in selected)

    summary_message = None
    summary_bytes = 0
    if summary:
        if len(summary.encode("utf-8")) > MAX_CONTEXT_CHECKPOINT_SUMMARY_BYTES:
            raise ValueError("summary exceeds its byte limit")
        summary_message = ModelMessage(
            "system",
            "Checkpoint narrative (non-authoritative; exact retained messages and "
            "canonical evidence outrank this summary):\n" + summary,
        )
        summary_bytes = _message_bytes(summary_message)
    message_count = len(selected) + int(bool(summary))
    if max_projected_messages is not None and message_count > max_projected_messages:
        raise ContextMessageCapacityError(message_count, max_projected_messages, checkpoint_notice=bool(summary))
    if used + summary_bytes > max_projected_bytes:
        raise ContextCapacityError("required checkpoint context exceeds max_projected_bytes")
    used += summary_bytes

    group_order = sorted(
        groups,
        key=lambda group_id: max(groups[group_id]),
        reverse=True,
    )
    # A new chat closes what came before it. Those messages stay saved; they just never come back as context.
    floor = max((item.payload["through_sequence"] for item in ordered if item.event_type == NEW_CHAT_EVENT), default=0)
    for group_id in group_order if retain_recent else ():
        indexes = groups[group_id]
        if any(index in selected or candidates[index][0].sequence <= floor
               or candidates[index][0].event_id in omit_recent_event_ids for index in indexes):
            continue
        group_bytes = sum(candidates[index][2] for index in indexes)
        if (used + group_bytes <= max_projected_bytes
                and (max_projected_messages is None or message_count + len(indexes) <= max_projected_messages)):
            selected.update(indexes)
            used += group_bytes
            message_count += len(indexes)

    omitted_ids = tuple(
        candidates[index][0].event_id
        for index in range(len(candidates))
        if index not in selected
    )
    omitted_hash = hashlib.sha256(
        json.dumps(
            tuple(sorted(omitted_ids)), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    checkpoint_messages = tuple(
        CheckpointMessage(
            source_event_id=event.event_id,
            source_event_hash=event.event_hash,
            role=message.role,
            content=message.content,
            required=event.event_id in required_ids,
            context_group_id=(None if group_id.startswith("event/") else group_id),
        )
        for index, (event, message, _, group_id) in enumerate(candidates)
        if index in selected
    )
    by_stream: dict[str, list[HarnessEvent]] = defaultdict(list)
    for event in ordered:
        by_stream[event.stream_id].append(event)
    sources = tuple(source_receipts) or tuple(
        ContextSourceReceipt(
            stream_id=stream_id,
            first_sequence=min(item.sequence for item in stream_events),
            last_sequence=max(item.sequence for item in stream_events),
            event_count=len(stream_events),
            head_event_hash=max(stream_events, key=lambda item: item.sequence).event_hash,
        )
        for stream_id, stream_events in by_stream.items()
    )
    source_bytes = sum(item[2] for item in candidates)
    projected_bytes = sum(
        _message_bytes(item.model_message()) for item in checkpoint_messages
    )
    omission = None
    if new_chat is not None:
        # Source272: a New chat over one whole stream keeps only what it must, so everything else in the receipt is
        # omitted and the rule says so with the counted number. Built only from what read_new_chat_input proved:
        # exactly its rows, its one whole-stream receipt and its count, with every message inside that receipt.
        from .context_history_window import NewChatInput
        if not isinstance(new_chat, NewChatInput):
            raise TypeError("new_chat must come from read_new_chat_input")
        if retain_recent or explicit_required or explicit_selected:
            raise ValueError("an omission rule is built only for a New chat, which selects nothing explicitly")
        receipt = new_chat.receipt
        if receipt is None or receipt.first_sequence != 1 or tuple(source_receipts) != (receipt,):
            raise ValueError("an omission rule covers its read's one whole-stream receipt")
        if {item.event_id for item in ordered} != {item.event_id for item in new_chat.rows}:
            raise ValueError("an omission rule is built from exactly its read's rows")
        if any(event.stream_id != receipt.stream_id or not 1 <= event.sequence <= receipt.last_sequence
               for event, _, _, _ in candidates):
            raise ValueError("checkpoint messages must lie inside the receipt")
        if new_chat.count < len(candidates):
            raise ValueError("the counted messages must include every message the build saw")
        omission = {"rule": CONTEXT_OMISSION_RULE, "rule_version": CONTEXT_OMISSION_RULE_VERSION,
                    "message_types": list(OMISSION_MESSAGE_TYPES), "count": new_chat.count - len(selected)}
    elif omitted_ids and projected_bytes >= source_bytes:
        raise ValueError("checkpoint did not reduce model-facing source messages")
    checkpoint = VerifiedContextCheckpoint(
        schema_version=(CONTEXT_CHECKPOINT_SCHEMA_VERSION if omission is None
                        else CONTEXT_CHECKPOINT_RULE_SCHEMA_VERSION),
        checkpoint_id=checkpoint_id,
        capsule_id=capsule_id,
        operation_id=operation_id,
        parent_checkpoint_id=parent_checkpoint_id,
        created_at_ns=created_at_ns,
        trigger=trigger,
        summary=summary,
        sources=sources,
        messages=checkpoint_messages,
        required_event_ids=tuple(required_ids),
        omitted_event_ids=omitted_ids if omission is None else (),
        omitted_sha256=(omitted_hash if omission is None else omission_digest(
            omission, sources, [item.source_event_id for item in checkpoint_messages])),
        source_message_bytes=source_bytes if omission is None else None,
        projected_message_bytes=projected_bytes,
        omission=omission,
    )
    if checkpoint.projected_message_bytes + summary_bytes > max_projected_bytes:
        raise ContextCapacityError("checkpoint projection exceeds max_projected_bytes")
    return checkpoint


class ContextCheckpointStore:
    """Immutable checkpoint artifacts with source-hash verification on restore."""

    def __init__(
        self,
        event_store: HarnessEventStore,
        artifact_store: ImmutableHarnessArtifactStore,
    ) -> None:
        if not isinstance(event_store, HarnessEventStore):
            raise TypeError("event_store must be a HarnessEventStore")
        if not isinstance(artifact_store, ImmutableHarnessArtifactStore):
            raise TypeError("artifact_store must be an ImmutableHarnessArtifactStore")
        self.event_store = event_store
        self.artifact_store = artifact_store
        from .context_history_window import ContextHistoryWindows
        self.history_windows = ContextHistoryWindows(self)

    def read_chat_window(self, stream_id, *, max_bytes=None, head_hash=None):
        if max_bytes is None:
            return self.history_windows.read(stream_id, head_hash=head_hash)
        from .chat_history_budget import DEFAULT_READ_BYTES
        # Leave space for pinned rows within the 8,192-reference verification batch.
        events = min(3072, 2048 * max_bytes // DEFAULT_READ_BYTES)
        return self.history_windows.read(stream_id, max_bytes=max_bytes, max_events=events, head_hash=head_hash)

    def required_chat_bytes(self, events, request_id):
        """Minimum for this turn's input, inherited pins and their indivisible groups."""
        from .chat_history_budget import MIN_HISTORY_BYTES
        from .harness_context import _message, _message_bytes
        latest = next((e for e in reversed(events) if e.event_type == "chat.user.message"), None)
        required_ids = {e.event_id for e in events if e is latest or e.correlation_id == request_id
                        or e.event_type in _DEFAULT_REQUIRED_EVENT_TYPES}
        commit = newest_checkpoint_commit(events)
        if commit is not None:
            ref = ContextCheckpointArtifact.from_dict({k: commit.payload[k] for k in ("checkpoint_id", "checkpoint_sha256", "artifact")})
            required_ids.update(self.load(ref).required_event_ids)
        groups = {group for e in events if e.event_id in required_ids and (group := e.payload.get("context_group_id")) is not None}
        required = (e for e in events if e.event_id in required_ids or e.payload.get("context_group_id") in groups)
        # The existing preparation allowance for checkpoint and omission notices.
        return MIN_HISTORY_BYTES + sum(_message_bytes(message) for e in required if (message := _message(e)) is not None)

    def publish(self, checkpoint: VerifiedContextCheckpoint) -> ContextCheckpointArtifact:
        if not isinstance(checkpoint, VerifiedContextCheckpoint):
            raise TypeError("checkpoint must be a VerifiedContextCheckpoint")
        artifact = self.artifact_store.put_bytes(
            checkpoint.to_json(),
            media_type="application/vnd.agent-rocko.context-checkpoint+json",
        )
        return ContextCheckpointArtifact(
            checkpoint_id=checkpoint.checkpoint_id,
            checkpoint_sha256=checkpoint.sha256(),
            artifact=artifact,
        )

    def commit(
        self,
        checkpoint: VerifiedContextCheckpoint,
        *,
        session: SessionIdentity,
        stream_kind: str,
        operation_id: str | None,
        command_id: str,
        execution_lease: HarnessExecutionLease | None = None,
        timings: dict | None = None,
    ) -> CommittedContextCheckpoint:
        """Publish and durably bind one checkpoint to its canonical stream.

        Source275: a caller's `timings` dict receives publish_ms, lease_ms, append_ms and save_ms."""

        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        if stream_kind == "session":
            if operation_id is not None:
                raise ValueError("session checkpoint cannot carry operation_id")
            stream_id = session_stream_id(session)
        elif stream_kind == "operation":
            if operation_id is None:
                raise ValueError("operation checkpoint requires operation_id")
            if checkpoint.operation_id != operation_id:
                raise ValueError("checkpoint operation_id differs from target stream")
            stream_id = operation_stream_id(session, operation_id)
        else:
            raise ValueError("stream_kind must be session or operation")
        if stream_id not in {item.stream_id for item in checkpoint.sources}:
            raise ValueError("checkpoint target stream is absent from source receipts")
        if execution_lease is not None:
            self.event_store.validate_execution_lease(execution_lease, stream_id)
        started = time.monotonic_ns()
        reference = self.publish(checkpoint)
        published = time.monotonic_ns()
        payload = {
            "schema_version": CONTEXT_CHECKPOINT_SCHEMA_VERSION,
            "checkpoint_id": checkpoint.checkpoint_id,
            "checkpoint_sha256": reference.checkpoint_sha256,
            "capsule_id": checkpoint.capsule_id,
            "operation_id": checkpoint.operation_id,
            "source_heads": {
                item.stream_id: item.head_event_hash for item in checkpoint.sources
            },
            "artifact": reference.artifact.as_dict(),
        }
        with (
            self.event_store.acquire_execution_lease(stream_id)
            if execution_lease is None
            else nullcontext(execution_lease)
        ):
            leased = time.monotonic_ns()
            events = self.event_store.append_command(
                command_id=command_id,
                command={"action": "commit_context_checkpoint", "payload": payload},
                stream_id=stream_id,
                stream_kind=stream_kind,
                session=session,
                operation_id=operation_id,
                correlation_id=command_id,
                events=(
                    HarnessEventSpec(
                        "context.checkpoint.committed",
                        payload,
                        occurred_at_ns=checkpoint.created_at_ns,
                    ),
                ),
            )
        appended = time.monotonic_ns()
        # Source265: this path already writes to the stream, so it keeps the prefix verified so far for a restart.
        self.history_windows.save_verified(stream_id)
        if timings is not None:
            timings.update(publish_ms=(published - started) // 1_000_000, lease_ms=(leased - published) // 1_000_000,
                           append_ms=(appended - leased) // 1_000_000,
                           save_ms=(time.monotonic_ns() - appended) // 1_000_000)
        return CommittedContextCheckpoint(reference=reference, event=events[0])

    def load(self, reference: ContextCheckpointArtifact) -> VerifiedContextCheckpoint:
        if not isinstance(reference, ContextCheckpointArtifact):
            raise TypeError("reference must be a ContextCheckpointArtifact")
        try:
            content = self.artifact_store.read(reference.artifact)
            checkpoint = VerifiedContextCheckpoint.from_json(content)
        except Exception as exc:
            raise ContextCheckpointIntegrityError(
                "checkpoint artifact failed integrity verification"
            ) from exc
        if (
            checkpoint.checkpoint_id != reference.checkpoint_id
            or checkpoint.sha256() != reference.checkpoint_sha256
        ):
            raise ContextCheckpointIntegrityError(
                "checkpoint artifact identity failed verification"
            )
        return checkpoint

    def restore(
        self,
        reference: ContextCheckpointArtifact,
    ) -> HarnessContextProjection:
        checkpoint = self.load(reference)
        from .context_semantic_memory import memory_rows, verify_rows
        try:
            quote_rows = memory_rows(checkpoint.summary) or []
        except ValueError as exc:
            raise ContextCheckpointIntegrityError('Invalid conversation quote memory') from exc
        quote_events = {}
        expected = {
            item.source_event_id: item.source_event_hash for item in checkpoint.messages
        }
        for row in quote_rows:
            if row['event_id'] in expected and expected[row['event_id']] != row['event_hash']:
                raise ContextCheckpointIntegrityError('Conflicting conversation quote provenance')
            expected[row['event_id']] = row['event_hash']
        observed: dict[str, str] = {}
        source_heads: dict[str, str] = {}
        for source in checkpoint.sources:
            found = self.history_windows.verify(source, expected)
            for event_id, event in found.items():
                observed[event_id] = event.event_hash
                quote_events[event_id] = event
            source_heads[source.stream_id] = source.head_event_hash
        if observed != expected:
            raise ContextCheckpointIntegrityError(
                "checkpoint retained-message hashes differ from canonical history"
            )
        try:
            verify_rows(quote_rows, quote_events)
        except ValueError as exc:
            raise ContextCheckpointIntegrityError(str(exc)) from exc
        messages = tuple(item.model_message() for item in checkpoint.messages)
        if checkpoint.summary:
            messages = (
                ModelMessage(
                    "system",
                    "Checkpoint narrative (non-authoritative; exact retained messages "
                    "and canonical evidence outrank this summary):\n"
                    + checkpoint.summary,
                ),
                *messages,
            )
        return HarnessContextProjection(
            messages=messages,
            selected_event_ids=tuple(
                item.source_event_id for item in checkpoint.messages
            ),
            source_heads=source_heads,
            projected_bytes=sum(_message_bytes(item) for item in messages),
            loss_receipt=checkpoint.loss_receipt,
        )

    def handoff(
        self,
        reference: ContextCheckpointArtifact,
        *,
        handoff_id: str,
        mode: str,
        source_capsule_id: str,
        target_capsule_id: str,
        visibility_grant_id: str,
        created_at_ns: int,
        agent_graph: DurableAgentGraphAuthority,
    ) -> ContextHandoffPacket:
        if not isinstance(agent_graph, DurableAgentGraphAuthority):
            raise TypeError("agent_graph must be a DurableAgentGraphAuthority")
        checkpoint = self.load(reference)
        if checkpoint.capsule_id != source_capsule_id:
            raise ContextCheckpointIntegrityError(
                "handoff source does not own checkpoint"
            )
        graph_snapshot = agent_graph.snapshot()
        grant = next(
            (
                item
                for item in graph_snapshot.grants
                if item.grant_id == visibility_grant_id
            ),
            None,
        )
        if (
            grant is None
            or grant.subject_capsule_id != source_capsule_id
            or grant.grantee_kind != "capsule"
            or grant.grantee_id != target_capsule_id
            or grant.scope_kind != "capsule"
            or grant.scope_id != source_capsule_id
            or not grant.allows("read_content", observed_at_ns=created_at_ns)
        ):
            raise ContextCheckpointIntegrityError(
                "handoff visibility grant is absent, expired, revoked, or insufficient"
            )
        return ContextHandoffPacket(
            schema_version=CONTEXT_CHECKPOINT_SCHEMA_VERSION,
            handoff_id=handoff_id,
            mode=mode,
            source_capsule_id=source_capsule_id,
            target_capsule_id=target_capsule_id,
            visibility_grant_id=visibility_grant_id,
            checkpoint=reference,
            created_at_ns=created_at_ns,
        )


class CheckpointAwareContextProjector:
    """Use the latest verified checkpoint plus only its canonical event tail."""

    def __init__(
        self,
        checkpoint_store: ContextCheckpointStore,
        *,
        max_bytes: int,
        summarize=None,
        deferred_summary=None,
    ) -> None:
        if not isinstance(checkpoint_store, ContextCheckpointStore):
            raise TypeError("checkpoint_store must be a ContextCheckpointStore")
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1024:
            raise ValueError("max_bytes must be at least 1024")
        self.checkpoint_store = checkpoint_store
        self.max_bytes = max_bytes
        self.summarize = summarize
        # Source208: when set, the summary runs after the reply and lands as the committed checkpoint's child.
        self.deferred_summary = deferred_summary

    def project_chat(
        self,
        events: Iterable[HarnessEvent],
        *,
        session: SessionIdentity,
        request_id: str,
        execution_lease: HarnessExecutionLease | None = None,
        working_target_bytes: int | None = None,
    ) -> HarnessContextProjection:
        """Checkpoint a fresh chat; a soft history target never lowers hard capacity."""
        if working_target_bytes is not None and (
            type(working_target_bytes) is not int or working_target_bytes < 1024
        ):
            raise ValueError("working_target_bytes must be null or an integer of at least 1024")
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        _identifier(request_id, "request_id")
        from .context_history_window import ChatHistoryWindow
        window = events if isinstance(events, ChatHistoryWindow) else None
        if window is not None:
            self.checkpoint_store.history_windows.validate(window)
        ordered = tuple(events)
        if not ordered or len(ordered) > MAX_CONTEXT_CHECKPOINT_EVENTS:
            raise ValueError("events must contain a bounded nonempty set")
        if any(not isinstance(item, HarnessEvent) for item in ordered):
            raise TypeError("events must contain HarnessEvent values")
        stream_id = session_stream_id(session)
        if any(item.stream_id != stream_id for item in ordered):
            raise ValueError("automatic chat checkpoint requires one session stream")
        latest = next(
            (item for item in reversed(ordered) if item.event_type == "chat.user.message"),
            None,
        )
        if latest is None or latest.correlation_id != request_id:
            raise ValueError("automatic chat checkpoint requires the latest user request")
        attempts = tuple(item for item in ordered if item.correlation_id == request_id)
        if (
            sum(item.event_type == "chat.user.message" for item in attempts) != 1
            or sum(item.event_type == "model.execution.started" for item in attempts) != 1
            or any(
                item.event_type in {
                    "model.execution.completed", "model.execution.failed",
                    "model.execution.cancelled", "model.execution.paused",
                    "model.execution.routing-bound",
                }
                for item in attempts
            )
        ):
            raise ValueError("automatic chat checkpoint requires a newly accepted attempt")

        original = None
        capacity_error = None
        try:
            original = self(ordered)
        except ContextCapacityError as exc:
            capacity_error = exc
        if original is not None and latest.event_id not in original.selected_event_ids:
            raise ContextCheckpointIntegrityError("chat projection omitted the latest request")
        return self._project_automatic_checkpoint(
            ordered, session=session, request_id=request_id,
            retained_events=(latest,), checkpoint_prefix="auto-chat-",
            original=original, capacity_error=capacity_error,
            execution_lease=execution_lease, window=window,
            working_target_bytes=working_target_bytes,
        )

    def project_notification(
        self,
        events: Iterable[HarnessEvent],
        *,
        session: SessionIdentity,
        request_id: str,
        execution_lease: HarnessExecutionLease | None = None,
        working_target_bytes: int | None = None,
    ) -> HarnessContextProjection:
        """Project notification evidence before model-start admission; grant no authority."""
        if not isinstance(session, SessionIdentity):
            raise TypeError("session must be a SessionIdentity")
        _identifier(request_id, "request_id")
        from .context_history_window import ChatHistoryWindow
        window = events if isinstance(events, ChatHistoryWindow) else None
        if window is not None:
            self.checkpoint_store.history_windows.validate(window)
        ordered = tuple(events)
        if not ordered or len(ordered) > MAX_CONTEXT_CHECKPOINT_EVENTS:
            raise ValueError("events must contain a bounded nonempty set")
        if any(not isinstance(item, HarnessEvent) for item in ordered):
            raise TypeError("events must contain HarnessEvent values")
        stream_id = session_stream_id(session)
        if any(item.stream_id != stream_id for item in ordered):
            raise ValueError("automatic notification checkpoint requires one session stream")
        attempts = tuple(item for item in ordered if item.correlation_id == request_id)
        notices = tuple(
            item for item in attempts if item.event_type == "chat.notification.message"
        )
        if len(notices) != 1 or any(
            item.event_type in {
                "chat.user.message", "model.execution.started",
                "model.execution.routing-bound", "model.execution.completed",
                "model.execution.failed", "model.execution.cancelled",
                "model.execution.paused", "chat.notification.cancelled",
            }
            for item in attempts
        ):
            raise ValueError("notification checkpoint requires one pre-admission notification attempt")
        latest = max(
            (item for item in ordered if item.event_type == "chat.user.message"),
            key=lambda item: (item.occurred_at_ns, item.event_id),
            default=None,
        )
        retained_events = (notices[0],) if latest is None else (notices[0], latest)
        original = None
        capacity_error = None
        try:
            original = self(ordered)
        except ContextCapacityError as exc:
            capacity_error = exc
        return self._project_automatic_checkpoint(
            ordered, session=session, request_id=request_id,
            retained_events=retained_events, checkpoint_prefix="auto-notification-",
            original=original, capacity_error=capacity_error,
            execution_lease=execution_lease, window=window,
            working_target_bytes=working_target_bytes,
        )

    def _answered_notice_ids(self, ordered, original, *, stream_id, request_id, window):
        terminal_types = {"chat.assistant.message", "model.execution.completed"}
        answers = {event.correlation_id for event in ordered if event.event_type in terminal_types}
        notices = [event for event in ordered if event.event_type == "chat.notification.message"]
        if original is not None and window is not None:
            # The restored parent can project messages outside the working selection.
            missing = set(original.selected_event_ids) - {event.event_id for event in ordered}
            if missing:
                notices.extend(event for event in self.checkpoint_store.event_store.read_events(stream_id, missing)
                               if event.event_type == "chat.notification.message"
                               and event.sequence <= window.sources[0].last_sequence)
        correlations = {event.correlation_id for event in notices
                        if event.correlation_id != request_id}
        missing_answers = correlations - answers
        if window is not None:
            for correlation_id in sorted(missing_answers):
                evidence = self.checkpoint_store.event_store.read_correlation(stream_id, correlation_id)
                if any(event.event_type in terminal_types and event.sequence <= window.sources[0].last_sequence
                       for event in evidence):
                    answers.add(correlation_id)
        answers.discard(request_id)
        return {event.event_id for event in notices if event.correlation_id in answers}

    def _project_automatic_checkpoint(
        self,
        ordered: tuple[HarnessEvent, ...],
        *,
        session: SessionIdentity,
        request_id: str,
        retained_events: tuple[HarnessEvent, ...],
        checkpoint_prefix: str,
        original: HarnessContextProjection | None,
        capacity_error: ContextCapacityError | None,
        execution_lease: HarnessExecutionLease | None,
        window=None,
        working_target_bytes: int | None = None,
    ) -> HarnessContextProjection:
        from .mediated_model_tools import CHAT_HISTORY_MAX_MESSAGES

        from .chat_history_budget import checkpoint_bytes
        message_limit = CHAT_HISTORY_MAX_MESSAGES
        original_count = 0 if original is None else len(original.messages)
        count_checkpoint = original_count * 4 >= message_limit * 3
        count_overflow = original_count > message_limit
        stream_id = session_stream_id(session)
        stale_notice_ids = self._answered_notice_ids(
            ordered, original, stream_id=stream_id, request_id=request_id, window=window)
        # Recent delivery/recovery evidence keeps exact job/file references.
        # Its existing evidence prefix never turns dispatch into completion.
        # A notification whose turn already finished was reported; pinning it
        # again would re-inject it as an unanswered user message every turn.
        extra = []
        room = min(4096, self.max_bytes // 4)
        for event in reversed(ordered):
            if event.event_type not in {'chat.work.saved', 'chat.runtime.result',
                    'chat.media.result', 'chat.notification.message'}:
                continue
            if event.event_id in stale_notice_ids:
                continue
            message = _event_message(event)
            size = 0 if message is None else _message_bytes(message)
            if size and size <= room:
                extra.append(event)
                room -= size
            if len(extra) == 2:
                break
        retained_ids = tuple(dict.fromkeys(item.event_id for item in (*retained_events, *extra)))
        previous = newest_checkpoint_commit(ordered)
        recovering_missing_input = False
        low_occupancy = False
        if window is not None and window.truncated:
            original = None
            low_occupancy = True
        soft_checkpoint = (
            original is not None and working_target_bytes is not None
            and original.projected_bytes * 4 < self.max_bytes * 3
            and original.projected_bytes >= checkpoint_bytes(self.max_bytes, working_target_bytes)
        )
        byte_checkpoint = (original is None or original.projected_bytes * 4 >= self.max_bytes * 3
                           or soft_checkpoint)
        if original is not None:
            if not set(retained_ids).issubset(original.selected_event_ids):
                # A prior checkpoint or bounded projection may have omitted a deferred notice.
                # Rebuild from canonical history instead of returning incomplete input.
                recovering_missing_input = True
                original = None
                byte_checkpoint = True
            elif not byte_checkpoint and self.summarize is not None and original.loss_receipt is not None:
                # Low occupancy can mean one large message was omitted, not
                # that history fits. Loss a prior checkpoint already recorded,
                # with or without quotes, is not summarized again every turn.
                recorded = False
                if previous is not None:
                    reference = ContextCheckpointArtifact.from_dict({key: previous.payload[key]
                        for key in ('checkpoint_id', 'checkpoint_sha256', 'artifact')})
                    prior = self.checkpoint_store.load(reference)
                    recorded = loss_recorded_by(original.loss_receipt, prior, ordered)
                if not recorded:
                    original = None
                    byte_checkpoint = True
                    low_occupancy = True
        projected_stale = (
            stale_notice_ids.intersection(original.selected_event_ids)
            if previous is not None and original is not None else set()
        )
        if not byte_checkpoint and not count_checkpoint and not projected_stale:
            return original
        if window is not None:
            self.checkpoint_store.history_windows.validate(window)
            canonical = ordered
        else:
            canonical = tuple(self.checkpoint_store.event_store.read_stream(stream_id))
        # Child effects and user revocation do not wait for an owner model call.
        # Their exact bookkeeping may extend this verified snapshot, but cannot
        # replace it or introduce newer chat/authority/context input.
        concurrent_bookkeeping = {
            "task.workspace.effect_reserved", "task.workspace.revoked",
            "task.execution.effect_reserved", "task.execution.revoked",
            "task.isolated_build.candidate_reserved",
        }
        if (canonical[:len(ordered)] != ordered or any(
            event.event_type not in concurrent_bookkeeping
            for event in canonical[len(ordered):]
        )):
            raise ContextCheckpointIntegrityError("chat checkpoint input differs from canonical history")

        parent_id = None
        parent = None
        required_ids = ()
        if previous is not None:
            reference = ContextCheckpointArtifact.from_dict({
                "checkpoint_id": previous.payload["checkpoint_id"],
                "checkpoint_sha256": previous.payload["checkpoint_sha256"],
                "artifact": previous.payload["artifact"],
            })
            parent = self.checkpoint_store.load(reference)
            self.checkpoint_store.restore(reference)
            parent_id = parent.checkpoint_id
            required_ids = parent.required_event_ids

        # A parent may explicitly require a notice or its whole group.
        eviction_required = False
        if projected_stale:
            protected_ids = set(required_ids) | set(retained_ids)
            protected_groups = {
                item.payload["context_group_id"] for item in ordered
                if item.payload.get("context_group_id") is not None
                and (item.event_id in protected_ids or item.event_type in _DEFAULT_REQUIRED_EVENT_TYPES)
            }
            protected_ids.update(item.event_id for item in ordered
                                 if item.payload.get("context_group_id") in protected_groups)
            eviction_required = bool(projected_stale - protected_ids)
            if not byte_checkpoint and not count_checkpoint:
                if not eviction_required:
                    return original
                low_occupancy = True

        capsule_id = session.session_id
        if capsule_id.startswith("capsule-"):
            capsule_id = capsule_id[len("capsule-"):]
        summary = AUTOMATIC_CHECKPOINT_NOTICE
        def scoped(text):
            if window is None or not window.truncated:
                return text
            source = window.sources[0]
            note = (f"Bounded working selection from canonical {source.stream_id}, "
                f"sequences {source.first_sequence} through {source.last_sequence}. "
                "Earlier source events remain archived; parent checkpoint retains its omission receipts.")
            from .context_semantic_memory import PREFIX, memory_payload
            value = memory_payload(text)
            if value is not None:
                value['archive_scope'] = note
                return PREFIX + json.dumps(value, ensure_ascii=False, separators=(',', ':'))
            return text + "\n" + note
        summary = scoped(summary)
        # Leave room for the restored loss notice and subsequent canonical tail.
        # Only an already-valid, below-hard-watermark projection uses this
        # earlier target. Required-input recovery and old hard-pressure paths
        # keep their original budgets. An infeasible soft target falls back to
        # the valid original below; it never discards a pin or refuses the turn.
        candidate_max_bytes = (min(self.max_bytes, working_target_bytes)
            if soft_checkpoint and original is not None else self.max_bytes)
        reserve = max(1024, candidate_max_bytes // 16)
        baseline = self.max_bytes if original is None else original.projected_bytes
        hard_ceiling = candidate_max_bytes - reserve
        ceiling = hard_ceiling
        if byte_checkpoint:
            ceiling = min(ceiling, baseline * 3 // 4)
        budgets = tuple(dict.fromkeys(budget for budget in (max(1024, candidate_max_bytes // 2), ceiling)
                                      if 1024 <= budget <= ceiling))
        message_target = min(message_limit, original_count) * 3 // 4 if count_checkpoint else message_limit
        from .context_semantic_memory import memory_rows, memory_variants
        # Quote memory is preferred at every budget. If a new summary is
        # unavailable or cannot fit, keep the parent's verified quotes; only
        # then use the deterministic notice, as before quote memory existed.
        carried = (parent.summary if parent is not None
                   and memory_rows(parent.summary) is not None else None)
        # Wave 16: a parent that fell back to the plain notice no longer ends quote memory. The nearest verified
        # ancestor's quotes (same chat, after its New chat) are carried, and the summary reads from that ancestor.
        # parent_id stays the immediate parent, so the checkpoint chain is unchanged.
        quote_parent, summary_events = parent, ordered
        if parent is not None and carried is None:
            recovered = self._quote_ancestor(parent, previous, stream_id=stream_id, capsule_id=capsule_id)
            if recovered is not None:
                quote_parent, quote_events = recovered
                carried = quote_parent.summary
                known = {item.event_id for item in ordered}
                summary_events = (*sorted((item for item in quote_events.values() if item.event_id not in known),
                                          key=lambda item: item.sequence), *ordered)
        semantic_summary = None
        summary_attempted = False
        quotes_later = None  # Source208: (events, parent, budget) for the summary after the reply.
        # A count-driven checkpoint can carry verified quotes without asking the model for new ones.
        extract_quotes = self.summarize is not None and byte_checkpoint

        def _candidates_for(budget_list, selection_ids):
            attempts = [(True, budget) for budget in budget_list
                        if extract_quotes or (count_checkpoint and carried)]
            # Wave 16: before the notice drops every quote, the highest-priority quotes that fit, largest budget first.
            attempts += [("trim", budget) for budget in budget_list[::-1]
                         if extract_quotes or (count_checkpoint and carried)]
            # A low-occupancy fallback only records the new loss; keep the most context.
            attempts += [(False, budget) for budget in (budget_list[::-1] if low_occupancy else budget_list)]
            result = [(use_memory, budget, message_target, True, selection_ids)
                      for use_memory, budget in attempts]
            if count_checkpoint and (count_overflow or byte_checkpoint):
                # Keep only the exact selection when it cannot fit under the count watermark.
                result += [(use_memory, budget, message_limit, False, selection_ids)
                           for use_memory, budget in attempts]
            return result

        candidates = _candidates_for(budgets, retained_ids)
        if original is None or eviction_required:
            # Mandatory pre-dispatch compaction: allow up to hard_ceiling (preserving
            # reserve >= 1024) and then drop optional extra pins if needed so a
            # route/system-context shrink cannot wedge a genuinely fittable turn.
            if hard_ceiling > ceiling and hard_ceiling >= 1024:
                candidates += _candidates_for((hard_ceiling,), retained_ids)
            retained_only_ids = tuple(dict.fromkeys(item.event_id for item in retained_events))
            if len(retained_only_ids) < len(retained_ids):
                fallback_budgets = tuple(dict.fromkeys(
                    budget for budget in (*budgets, hard_ceiling)
                    if 1024 <= budget <= hard_ceiling
                ))
                if fallback_budgets:
                    candidates += _candidates_for(fallback_budgets, retained_only_ids)
        count_error = None
        for use_memory, budget, max_messages, retain_recent, candidate_retained_ids in candidates:
            if use_memory == "trim" and not (semantic_summary or carried):
                continue  # Nothing to trim; the plain notice candidates follow.
            identity = hashlib.sha256(json.dumps(
                [session.session_id, request_id, ordered[-1].event_hash, budget],
                ensure_ascii=False, separators=(",", ":"),
            ).encode("utf-8")).hexdigest()
            # Diagnostic namespace only; no authority or replay choice is
            # inferred from this prefix. Existing artifact/stream checks apply.
            checkpoint_id = checkpoint_prefix + (
                "working-" if soft_checkpoint and original is not None else ""
            ) + identity
            try:
                checkpoint = build_verified_context_checkpoint(
                    ordered,
                    checkpoint_id=checkpoint_id,
                    capsule_id=capsule_id,
                    operation_id=None,
                    parent_checkpoint_id=parent_id,
                    created_at_ns=max(item.occurred_at_ns for item in ordered) + 1,
                    trigger="high_watermark",
                    summary=summary,
                    max_projected_bytes=budget,
                    max_projected_messages=max_messages,
                    required_event_ids=required_ids,
                    selected_event_ids=candidate_retained_ids,
                    source_receipts=() if window is None else window.sources,
                    retain_recent=retain_recent,
                    omit_recent_event_ids=stale_notice_ids,
                )
            except ContextMessageCapacityError as exc:
                if max_messages == message_limit:
                    count_error = exc
                continue
            except ContextCapacityError:
                continue
            if not retain_recent and len(checkpoint.messages) + 1 > message_limit - 2:
                # Leave room for the reply and next request even with an unusually large exact selection.
                count_error = ContextMessageCapacityError(
                    len(checkpoint.messages) + 1, message_limit - 2, checkpoint_notice=True, tail_reserve=2)
                continue
            for event in retained_events:
                retained = next(
                    (item for item in checkpoint.messages if item.source_event_id == event.event_id),
                    None,
                )
                expected = _event_message(event)
                if (
                    retained is None
                    or expected is None
                    or retained.source_event_hash != event.event_hash
                    or retained.role != expected.role
                    or retained.content != expected.content
                ):
                    raise ContextCheckpointIntegrityError("checkpoint did not retain the exact requested input")
            # Recovering omitted input need not discard other canonical messages.
            # Canonical, pin, byte, and restore checks still apply to this candidate.
            if (not checkpoint.omitted_count and not recovering_missing_input and not eviction_required
                    and not (window is not None and window.truncated)):
                continue
            if use_memory:
                if extract_quotes and not summary_attempted:
                    summary_attempted = True
                    # None means the summarizer reported a non-cancellation failure.
                    if self.deferred_summary is None:
                        semantic_summary = self.summarize(summary_events, quote_parent,
                                                          min(4096, max(512, ceiling // 3)))
                    else:  # Source208: never in front of the reply; the parent's verified quotes stand meanwhile.
                        quotes_later = (summary_events, quote_parent, min(4096, max(512, ceiling // 3)))
                fitted = None
                for memory in dict.fromkeys(item for item in (semantic_summary, carried) if item):
                    # The full memory was already tried at every budget; a trim pass tries only smaller copies.
                    variants = (itertools.islice(memory_variants(memory), 1, None)
                                if use_memory == "trim" else (memory,))
                    for variant in variants:
                        try:
                            fitted = build_verified_context_checkpoint(
                                ordered, checkpoint_id=checkpoint_id, capsule_id=capsule_id,
                                operation_id=None, parent_checkpoint_id=parent_id,
                                created_at_ns=max(item.occurred_at_ns for item in ordered) + 1,
                                trigger='high_watermark', summary=scoped(variant),
                                max_projected_bytes=budget, max_projected_messages=max_messages,
                                required_event_ids=required_ids, selected_event_ids=candidate_retained_ids,
                                retain_recent=retain_recent,
                                omit_recent_event_ids=stale_notice_ids,
                                source_receipts=() if window is None else window.sources)
                            break
                        except ContextMessageCapacityError:
                            break  # A smaller summary is still one message.
                        except ContextCapacityError:
                            continue
                    if fitted is not None:
                        break
                if fitted is None:
                    continue
                checkpoint = fitted
            projected_bytes = sum(
                _message_bytes(item.model_message()) for item in checkpoint.messages
            )
            if checkpoint.summary:
                projected_bytes += _message_bytes(ModelMessage(
                    "system",
                    "Checkpoint narrative (non-authoritative; exact retained messages and "
                    "canonical evidence outrank this summary):\n" + checkpoint.summary,
                ))
            if projected_bytes > budget:
                continue
            # Publish only an accepted candidate, then verify before committing it.
            reference = self.checkpoint_store.publish(checkpoint)
            preview = self.checkpoint_store.restore(reference)
            if not set(candidate_retained_ids).issubset(preview.selected_event_ids):
                raise ContextCheckpointIntegrityError("restored checkpoint omitted requested input")
            if preview.projected_bytes != projected_bytes:
                raise ContextCheckpointIntegrityError("restored checkpoint byte count differs from candidate")
            if len(preview.messages) > max_messages:
                raise ContextCheckpointIntegrityError("restored checkpoint exceeds the candidate message budget")
            self.checkpoint_store.commit(
                checkpoint,
                session=session,
                stream_kind="session",
                operation_id=None,
                command_id=checkpoint_id,
                execution_lease=execution_lease,
            )
            if window is None:
                restored = self(self.checkpoint_store.event_store.read_stream(stream_id))
            else:
                committed_window = self.checkpoint_store.read_chat_window(stream_id, max_bytes=window.read_bytes)
                self.history_head_hash = committed_window.sources[0].head_event_hash
                restored = self(committed_window)
            if not set(candidate_retained_ids).issubset(restored.selected_event_ids):
                raise ContextCheckpointIntegrityError("committed checkpoint omitted requested input")
            if restored.projected_bytes > self.max_bytes:
                raise ContextCapacityError("committed checkpoint exceeds context budget")
            check_chat_history_capacity(restored)
            if quotes_later is not None:
                committed, attempt_budget, attempt_ceiling = checkpoint, budget, max(ceiling, budget)
                attempt_retained_ids = candidate_retained_ids
                self.deferred_summary.queue(lambda memory: self._commit_quotes(
                    committed, ordered, memory, scoped=scoped, budget=attempt_budget, ceiling=attempt_ceiling,
                    max_messages=max_messages, retain_recent=retain_recent,
                    capsule_id=capsule_id, required_ids=required_ids,
                    retained_ids=attempt_retained_ids, window=window, stale_notice_ids=stale_notice_ids,
                    session=session, execution_lease=execution_lease, checkpoint_prefix=checkpoint_prefix),
                    *quotes_later)
            return restored
        if original is not None and not count_overflow and not eviction_required:
            return original
        if count_error is not None:
            raise count_error
        if capacity_error is not None:
            raise capacity_error
        raise ContextCapacityError("automatic checkpoint cannot fit required chat context")

    def _quote_ancestor(self, parent, parent_commit, *, stream_id, capsule_id):
        """Wave 16: the nearest of up to four earlier checkpoints with verified quotes, and their quoted events.

        The walk follows parent_checkpoint_id through this chat's own commits and stops at a New chat, at another
        capsule, at an empty or unreadable link, and at quotes that no longer match canonical history. Best effort:
        any failure means None, and compaction goes on as before."""
        from .context_history_window import new_chat_floor_mark
        from .context_semantic_memory import memory_rows, verify_rows

        events = self.checkpoint_store.event_store
        try:
            mark = new_chat_floor_mark(events, stream_id)
            floor = mark.payload["through_sequence"] if mark is not None else 0
            commits = {}
            for commit in events.read_stream_events_by_type(stream_id, "context.checkpoint.committed",
                    before_sequence=parent_commit.sequence, newest=True, limit=32):
                commits.setdefault(commit.payload["checkpoint_id"], commit)
            node, seen = parent, {parent.checkpoint_id}
            for _ in range(4):
                last = max((item.last_sequence for item in node.sources if item.stream_id == stream_id), default=0)
                if last <= floor or node.parent_checkpoint_id in (None, *seen):
                    return None
                commit = commits.get(node.parent_checkpoint_id)
                if commit is None:
                    return None
                node = self.checkpoint_store.load(ContextCheckpointArtifact.from_dict({key: commit.payload[key]
                    for key in ("checkpoint_id", "checkpoint_sha256", "artifact")}))
                seen.add(node.checkpoint_id)
                if node.capsule_id != capsule_id or not any(item.stream_id == stream_id for item in node.sources):
                    return None
                rows = memory_rows(node.summary)
                if not rows:
                    continue
                if max((item.last_sequence for item in node.sources if item.stream_id == stream_id),
                       default=0) <= floor:
                    return None
                quoted = {item.event_id: item for item in events.read_events(stream_id,
                          tuple(row["event_id"] for row in rows))}
                if any(item.stream_id != stream_id or item.sequence <= floor for item in quoted.values()):
                    return None
                verify_rows(rows, quoted)
                return node, quoted
        except Exception:
            return None
        return None

    def _commit_quotes(self, committed, ordered, memory, *, scoped, budget, ceiling, max_messages, retain_recent,
                       capsule_id, required_ids, retained_ids, window, stale_notice_ids, session, execution_lease,
                       checkpoint_prefix):
        """Source208: after the reply, the selection `committed` made, now with verified quotes, as its child.
        False when the quotes do not fit; the committed checkpoint then stays the latest, as before.
        Wave 16: when the whole memory does not fit, its highest-priority quotes that do, if they keep more quotes
        than `committed` already has."""
        from .context_semantic_memory import memory_rows, memory_variants
        have = len(memory_rows(committed.summary) or ())
        for index, variant in enumerate(memory_variants(memory)):
            if index and len(memory_rows(variant)) <= have:
                return False  # Smaller copies would keep fewer quotes than the committed checkpoint.
            checkpoint_id = checkpoint_prefix + "quotes-" + hashlib.sha256(json.dumps(
                [committed.checkpoint_id, variant], ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")).hexdigest()
            try:
                checkpoint = build_verified_context_checkpoint(
                    ordered, checkpoint_id=checkpoint_id, capsule_id=capsule_id, operation_id=None,
                    parent_checkpoint_id=committed.checkpoint_id,
                    created_at_ns=max(item.occurred_at_ns for item in ordered) + 1,
                    trigger="high_watermark", summary=scoped(variant), max_projected_bytes=budget,
                    max_projected_messages=max_messages,
                    required_event_ids=required_ids, selected_event_ids=retained_ids,
                    retain_recent=retain_recent,
                    omit_recent_event_ids=stale_notice_ids,
                    source_receipts=() if window is None else window.sources)
            except ContextMessageCapacityError:
                return False
            except ContextCapacityError:
                continue
            projected_bytes = sum(_message_bytes(item.model_message()) for item in checkpoint.messages)
            if checkpoint.summary:
                projected_bytes += _message_bytes(ModelMessage(
                    "system",
                    "Checkpoint narrative (non-authoritative; exact retained messages and "
                    "canonical evidence outrank this summary):\n" + checkpoint.summary,
                ))
            if projected_bytes > ceiling:
                continue
            reference = self.checkpoint_store.publish(checkpoint)
            preview = self.checkpoint_store.restore(reference)
            if not set(retained_ids).issubset(preview.selected_event_ids) or preview.projected_bytes != projected_bytes:
                raise ContextCheckpointIntegrityError("quote checkpoint differs from its verified candidate")
            self.checkpoint_store.commit(checkpoint, session=session, stream_kind="session", operation_id=None,
                                         command_id=checkpoint_id, execution_lease=execution_lease)
            return True
        return False

    def __call__(self, events: Iterable[HarnessEvent]) -> HarnessContextProjection:
        from .harness_context import project_harness_context

        ordered = tuple(
            sorted(events, key=lambda item: (item.occurred_at_ns, item.event_id))
        )
        if any(not isinstance(item, HarnessEvent) for item in ordered):
            raise TypeError("events must contain HarnessEvent values")
        commits = tuple(
            item
            for item in ordered
            if item.event_type == "context.checkpoint.committed"
        )
        if not commits:
            return project_harness_context(ordered, max_bytes=self.max_bytes)
        commit = newest_checkpoint_commit(commits)  # Source272: by sequence within the stream.
        try:
            reference = ContextCheckpointArtifact.from_dict(
                {
                    "checkpoint_id": commit.payload["checkpoint_id"],
                    "checkpoint_sha256": commit.payload["checkpoint_sha256"],
                    "artifact": commit.payload["artifact"],
                }
            )
            checkpoint = self.checkpoint_store.load(reference)
            base = self.checkpoint_store.restore(reference)
        except (KeyError, TypeError, ValueError, ContextCheckpointError) as exc:
            raise ContextCheckpointIntegrityError(
                "latest context checkpoint commit is not restorable"
            ) from exc
        source_last = {
            item.stream_id: item.last_sequence for item in checkpoint.sources
        }
        tail_events = tuple(
            item
            for item in ordered
            if item.event_type != "context.checkpoint.committed"
            and item.sequence > source_last.get(item.stream_id, 0)
        )
        if not tail_events:
            if base.projected_bytes > self.max_bytes:
                raise ContextCapacityError(
                    "restored checkpoint exceeds the configured context budget"
                )
            return base
        remaining = self.max_bytes - base.projected_bytes
        if remaining < 1024:
            raise ContextCapacityError(
                "checkpoint tail requires a new checkpoint before model dispatch"
            )
        tail = project_harness_context(tail_events, max_bytes=remaining)
        combined_bytes = base.projected_bytes + tail.projected_bytes
        if combined_bytes > self.max_bytes:
            raise ContextCapacityError("checkpoint plus tail exceeds context budget")
        loss = merge_loss_receipts(base.loss_receipt, tail.loss_receipt,  # Source272
                                   source_last=source_last, tail_events=tail_events)
        return HarnessContextProjection(
            messages=(*base.messages, *tail.messages),
            selected_event_ids=(
                *base.selected_event_ids,
                *tail.selected_event_ids,
            ),
            source_heads={**base.source_heads, **tail.source_heads},
            projected_bytes=combined_bytes,
            loss_receipt=loss,
        )


__all__ = [
    "CONTEXT_CHECKPOINT_SCHEMA_VERSION",
    "CONTEXT_CHECKPOINT_TRIGGERS",
    "CONTEXT_HANDOFF_MODES",
    "MAX_CONTEXT_CHECKPOINT_EVENTS",
    "MAX_CONTEXT_CHECKPOINT_JSON_BYTES",
    "CheckpointMessage",
    "CheckpointAwareContextProjector",
    "CommittedContextCheckpoint",
    "ContextCheckpointArtifact",
    "ContextCheckpointError",
    "ContextCheckpointIntegrityError",
    "ContextCheckpointStore",
    "ContextHandoffPacket",
    "ContextSourceReceipt",
    "VerifiedContextCheckpoint",
    "build_verified_context_checkpoint",
]
