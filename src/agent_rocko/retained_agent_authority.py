"""Pure lifecycle and mailbox authority for retained agents."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .contract_spine.artifact import ArtifactIdentity
from .contract_spine.retained_agent import (
    AGENT_MESSAGE_STATES,
    MAX_AGENT_MAILBOX_BYTES,
    MAX_AGENT_MAILBOX_MESSAGES,
    RETAINED_AGENT_SCHEMA_VERSION,
    AgentMailboxMessage,
    AgentMailboxSnapshot,
    RetainedAgentHandle,
)
from .contract_spine.session import SessionIdentity


RETAINED_AGENT_APPLIED = "applied"
RETAINED_AGENT_BACKPRESSURE = "backpressure"
RETAINED_AGENT_DUPLICATE = "duplicate"
RETAINED_AGENT_MISSING = "missing"
RETAINED_AGENT_REJECTED = "rejected"
RETAINED_AGENT_STALE = "stale"

_AGENT_TRANSITIONS = {
    "admitted": frozenset(("running", "waiting", "failed", "cancelled")),
    "running": frozenset(("waiting", "completed", "failed", "cancelled")),
    "waiting": frozenset(("running", "completed", "failed", "cancelled")),
    "completed": frozenset(("released",)),
    "failed": frozenset(("released",)),
    "cancelled": frozenset(("released",)),
    "released": frozenset(),
}
_MESSAGE_TRANSITIONS = {
    "queued": frozenset(("delivered", "rejected", "expired", "cancelled")),
    "delivered": frozenset(("acknowledged", "rejected", "expired", "cancelled")),
    "acknowledged": frozenset(),
    "rejected": frozenset(),
    "expired": frozenset(),
    "cancelled": frozenset(),
}
_TERMINAL_MESSAGE_STATES = frozenset(
    ("acknowledged", "rejected", "expired", "cancelled")
)


@dataclass(frozen=True)
class RetainedAgentUpdate:
    status: str
    handle: RetainedAgentHandle
    reason: str


@dataclass(frozen=True)
class AgentMailboxUpdate:
    status: str
    snapshot: AgentMailboxSnapshot
    reason: str
    message: AgentMailboxMessage | None = None


@dataclass(frozen=True)
class AgentMailboxSelection:
    messages: tuple[AgentMailboxMessage, ...]
    omitted_message_ids: tuple[str, ...]
    encoded_bytes: int


def _revision(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _time(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def admit_retained_agent(
    *,
    session: SessionIdentity | Mapping[str, Any],
    agent_id: str,
    parent_agent_id: str | None,
    role: str,
    visibility: str,
    created_at_ms: int,
    deadline_at_ms: int,
    resource_lease_ids: Sequence[str] = (),
) -> RetainedAgentHandle:
    """Return the durable handle immediately after successful admission."""

    return RetainedAgentHandle(
        schema_version=RETAINED_AGENT_SCHEMA_VERSION,
        session=session,
        agent_id=agent_id,
        parent_agent_id=parent_agent_id,
        role=role,
        status="admitted",
        visibility=visibility,
        revision=0,
        created_at_ms=created_at_ms,
        deadline_at_ms=deadline_at_ms,
        resource_lease_ids=tuple(resource_lease_ids),
        checkpoint_id=None,
    )


def transition_retained_agent(
    current: RetainedAgentHandle | Mapping[str, Any],
    status: str,
    *,
    expected_revision: int,
    observed_at_ms: int,
    checkpoint_id: str | None = None,
) -> RetainedAgentUpdate:
    """Apply one revision-checked lifecycle observation."""

    handle = RetainedAgentHandle.from_dict(current)
    revision = _revision(expected_revision)
    if revision is None:
        return RetainedAgentUpdate(
            RETAINED_AGENT_REJECTED,
            handle,
            "expected_revision_must_be_nonnegative",
        )
    if revision != handle.revision:
        return RetainedAgentUpdate(RETAINED_AGENT_STALE, handle, "revision_mismatch")
    try:
        observed = _time(observed_at_ms, "observed_at_ms")
    except ValueError as exc:
        return RetainedAgentUpdate(RETAINED_AGENT_REJECTED, handle, str(exc))
    if status == handle.status and checkpoint_id == handle.checkpoint_id:
        return RetainedAgentUpdate(RETAINED_AGENT_DUPLICATE, handle, "state_unchanged")
    if status not in _AGENT_TRANSITIONS:
        return RetainedAgentUpdate(RETAINED_AGENT_REJECTED, handle, "unknown_status")
    checkpoint_refresh = (
        status == handle.status
        and checkpoint_id is not None
        and handle.status != "released"
    )
    if not checkpoint_refresh and status not in _AGENT_TRANSITIONS[handle.status]:
        return RetainedAgentUpdate(
            RETAINED_AGENT_REJECTED, handle, "illegal_status_transition"
        )
    if observed > handle.deadline_at_ms and status not in (
        "failed",
        "cancelled",
        "released",
    ):
        return RetainedAgentUpdate(RETAINED_AGENT_REJECTED, handle, "deadline_elapsed")
    try:
        updated = RetainedAgentHandle(
            **{
                **handle.as_dict(),
                "status": status,
                "revision": handle.revision + 1,
                "checkpoint_id": (
                    checkpoint_id
                    if checkpoint_id is not None
                    else handle.checkpoint_id
                ),
            }
        )
    except ValueError as exc:
        return RetainedAgentUpdate(RETAINED_AGENT_REJECTED, handle, str(exc))
    return RetainedAgentUpdate(RETAINED_AGENT_APPLIED, updated, "state_transitioned")


def create_agent_mailbox(
    session: SessionIdentity | Mapping[str, Any], owner_agent_id: str
) -> AgentMailboxSnapshot:
    return AgentMailboxSnapshot(
        schema_version=RETAINED_AGENT_SCHEMA_VERSION,
        session=session,
        owner_agent_id=owner_agent_id,
        revision=0,
        next_sequence=1,
        messages=(),
    )


def enqueue_agent_message(
    current: AgentMailboxSnapshot | Mapping[str, Any],
    *,
    expected_revision: int,
    message_id: str,
    sender_agent_id: str,
    recipient_agent_id: str,
    message_type: str,
    visibility: str,
    created_at_ms: int,
    deadline_at_ms: int | None,
    payload: Any,
    artifact_refs: Sequence[ArtifactIdentity | Mapping[str, Any]] = (),
) -> AgentMailboxUpdate:
    """Queue one message or return explicit bounded backpressure."""

    snapshot = AgentMailboxSnapshot.from_dict(current)
    revision = _revision(expected_revision)
    if revision is None:
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED,
            snapshot,
            "expected_revision_must_be_nonnegative",
        )
    if revision != snapshot.revision:
        return AgentMailboxUpdate(RETAINED_AGENT_STALE, snapshot, "revision_mismatch")
    if recipient_agent_id != snapshot.owner_agent_id:
        return AgentMailboxUpdate(RETAINED_AGENT_REJECTED, snapshot, "wrong_recipient")
    existing = next(
        (item for item in snapshot.messages if item.message_id == message_id), None
    )
    if existing is not None:
        return AgentMailboxUpdate(
            RETAINED_AGENT_DUPLICATE, snapshot, "message_id_exists", existing
        )
    if len(snapshot.messages) >= MAX_AGENT_MAILBOX_MESSAGES:
        return AgentMailboxUpdate(
            RETAINED_AGENT_BACKPRESSURE, snapshot, "mailbox_message_limit"
        )
    try:
        message = AgentMailboxMessage(
            schema_version=RETAINED_AGENT_SCHEMA_VERSION,
            message_id=message_id,
            sender_agent_id=sender_agent_id,
            recipient_agent_id=recipient_agent_id,
            message_type=message_type,
            visibility=visibility,
            state="queued",
            sequence=snapshot.next_sequence,
            created_at_ms=created_at_ms,
            deadline_at_ms=deadline_at_ms,
            payload=payload,
            artifact_refs=tuple(artifact_refs),
        )
    except (TypeError, ValueError) as exc:
        return AgentMailboxUpdate(RETAINED_AGENT_REJECTED, snapshot, str(exc))
    if snapshot.encoded_bytes + message.encoded_bytes > MAX_AGENT_MAILBOX_BYTES:
        return AgentMailboxUpdate(
            RETAINED_AGENT_BACKPRESSURE, snapshot, "mailbox_byte_limit"
        )
    updated = AgentMailboxSnapshot(
        schema_version=snapshot.schema_version,
        session=snapshot.session,
        owner_agent_id=snapshot.owner_agent_id,
        revision=snapshot.revision + 1,
        next_sequence=snapshot.next_sequence + 1,
        messages=(*snapshot.messages, message),
    )
    return AgentMailboxUpdate(RETAINED_AGENT_APPLIED, updated, "message_queued", message)


def transition_agent_message(
    current: AgentMailboxSnapshot | Mapping[str, Any],
    message_id: str,
    state: str,
    *,
    expected_revision: int,
    observed_at_ms: int,
) -> AgentMailboxUpdate:
    """Deliver, acknowledge, reject, expire, or cancel one queued message."""

    snapshot = AgentMailboxSnapshot.from_dict(current)
    revision = _revision(expected_revision)
    if revision is None:
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED,
            snapshot,
            "expected_revision_must_be_nonnegative",
        )
    if revision != snapshot.revision:
        return AgentMailboxUpdate(RETAINED_AGENT_STALE, snapshot, "revision_mismatch")
    try:
        observed = _time(observed_at_ms, "observed_at_ms")
    except ValueError as exc:
        return AgentMailboxUpdate(RETAINED_AGENT_REJECTED, snapshot, str(exc))
    if state not in AGENT_MESSAGE_STATES:
        return AgentMailboxUpdate(RETAINED_AGENT_REJECTED, snapshot, "unknown_state")
    index = next(
        (
            position
            for position, item in enumerate(snapshot.messages)
            if item.message_id == message_id
        ),
        None,
    )
    if index is None:
        return AgentMailboxUpdate(RETAINED_AGENT_MISSING, snapshot, "message_not_found")
    message = snapshot.messages[index]
    if state == message.state:
        return AgentMailboxUpdate(
            RETAINED_AGENT_DUPLICATE, snapshot, "state_unchanged", message
        )
    if state not in _MESSAGE_TRANSITIONS[message.state]:
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED, snapshot, "illegal_state_transition", message
        )
    if state == "expired" and (
        message.deadline_at_ms is None or observed < message.deadline_at_ms
    ):
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED, snapshot, "deadline_not_elapsed", message
        )
    if (
        message.deadline_at_ms is not None
        and observed >= message.deadline_at_ms
        and state in ("delivered", "acknowledged")
    ):
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED, snapshot, "message_deadline_elapsed", message
        )
    try:
        replacement = AgentMailboxMessage(**{**message.as_dict(), "state": state})
    except (TypeError, ValueError) as exc:
        return AgentMailboxUpdate(
            RETAINED_AGENT_BACKPRESSURE, snapshot, str(exc), message
        )
    messages = list(snapshot.messages)
    messages[index] = replacement
    try:
        updated = AgentMailboxSnapshot(
            schema_version=snapshot.schema_version,
            session=snapshot.session,
            owner_agent_id=snapshot.owner_agent_id,
            revision=snapshot.revision + 1,
            next_sequence=snapshot.next_sequence,
            messages=tuple(messages),
        )
    except ValueError as exc:
        return AgentMailboxUpdate(
            RETAINED_AGENT_BACKPRESSURE, snapshot, str(exc), message
        )
    return AgentMailboxUpdate(
        RETAINED_AGENT_APPLIED, updated, "message_state_transitioned", replacement
    )


def release_terminal_messages(
    current: AgentMailboxSnapshot | Mapping[str, Any],
    *,
    expected_revision: int,
    through_sequence: int,
) -> AgentMailboxUpdate:
    """Remove only terminal queue entries after durable journal publication."""

    snapshot = AgentMailboxSnapshot.from_dict(current)
    revision = _revision(expected_revision)
    if revision is None:
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED,
            snapshot,
            "expected_revision_must_be_nonnegative",
        )
    if revision != snapshot.revision:
        return AgentMailboxUpdate(RETAINED_AGENT_STALE, snapshot, "revision_mismatch")
    if (
        isinstance(through_sequence, bool)
        or not isinstance(through_sequence, int)
        or through_sequence < 1
    ):
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED, snapshot, "through_sequence_must_be_positive"
        )
    blocked = tuple(
        item
        for item in snapshot.messages
        if item.sequence <= through_sequence
        and item.state not in _TERMINAL_MESSAGE_STATES
    )
    if blocked:
        return AgentMailboxUpdate(
            RETAINED_AGENT_REJECTED, snapshot, "nonterminal_message_in_range"
        )
    retained = tuple(
        item for item in snapshot.messages if item.sequence > through_sequence
    )
    if retained == snapshot.messages:
        return AgentMailboxUpdate(
            RETAINED_AGENT_DUPLICATE, snapshot, "no_terminal_messages_in_range"
        )
    updated = AgentMailboxSnapshot(
        schema_version=snapshot.schema_version,
        session=snapshot.session,
        owner_agent_id=snapshot.owner_agent_id,
        revision=snapshot.revision + 1,
        next_sequence=snapshot.next_sequence,
        messages=retained,
    )
    return AgentMailboxUpdate(
        RETAINED_AGENT_APPLIED, updated, "terminal_messages_released"
    )


def select_agent_messages(
    current: AgentMailboxSnapshot | Mapping[str, Any],
    *,
    states: Sequence[str] | None = None,
    max_bytes: int = 32_768,
) -> AgentMailboxSelection:
    """Return a deterministic bounded mailbox projection for one consumer."""

    snapshot = AgentMailboxSnapshot.from_dict(current)
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    if states is None:
        accepted = frozenset(AGENT_MESSAGE_STATES)
    else:
        if isinstance(states, (str, bytes, bytearray)):
            raise ValueError("states must be an array of message states")
        unknown = tuple(state for state in states if state not in AGENT_MESSAGE_STATES)
        if unknown:
            raise ValueError(f"unknown message state: {unknown[0]}")
        accepted = frozenset(states)
    selected: list[AgentMailboxMessage] = []
    omitted: list[str] = []
    used = 0
    for message in snapshot.messages:
        if message.state not in accepted:
            continue
        if used + message.encoded_bytes > max_bytes:
            omitted.append(message.message_id)
            continue
        selected.append(message)
        used += message.encoded_bytes
    return AgentMailboxSelection(tuple(selected), tuple(omitted), used)


__all__ = [
    "RETAINED_AGENT_APPLIED",
    "RETAINED_AGENT_BACKPRESSURE",
    "RETAINED_AGENT_DUPLICATE",
    "RETAINED_AGENT_MISSING",
    "RETAINED_AGENT_REJECTED",
    "RETAINED_AGENT_STALE",
    "AgentMailboxSelection",
    "AgentMailboxUpdate",
    "RetainedAgentUpdate",
    "admit_retained_agent",
    "create_agent_mailbox",
    "enqueue_agent_message",
    "release_terminal_messages",
    "select_agent_messages",
    "transition_agent_message",
    "transition_retained_agent",
]
