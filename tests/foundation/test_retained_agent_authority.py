"""Tests for retained-agent lifecycle and typed mailbox authority."""

from __future__ import annotations

import pytest

from agent_rocko.contract_spine import MAX_AGENT_MAILBOX_MESSAGES, AgentMailboxMessage
from agent_rocko.retained_agent_authority import (
    RETAINED_AGENT_APPLIED,
    RETAINED_AGENT_BACKPRESSURE,
    RETAINED_AGENT_DUPLICATE,
    RETAINED_AGENT_MISSING,
    RETAINED_AGENT_REJECTED,
    RETAINED_AGENT_STALE,
    admit_retained_agent,
    create_agent_mailbox,
    enqueue_agent_message,
    release_terminal_messages,
    select_agent_messages,
    transition_agent_message,
    transition_retained_agent,
)


SESSION = {
    "schema_version": 1,
    "service_id": "tq",
    "build_id": "build-1",
    "instance_id": "instance-1",
    "session_id": "session-1",
}


def _admit():
    return admit_retained_agent(
        session=SESSION,
        agent_id="worker-1",
        parent_agent_id="orchestrator-1",
        role="worker",
        visibility="summary",
        created_at_ms=1_000,
        deadline_at_ms=5_000,
        resource_lease_ids=("lease-1",),
    )


def _enqueue(mailbox, message_id="message-1", *, created=1_000, deadline=2_000):
    return enqueue_agent_message(
        mailbox,
        expected_revision=mailbox.revision,
        message_id=message_id,
        sender_agent_id="orchestrator-1",
        recipient_agent_id="worker-1",
        message_type="assignment",
        visibility="summary",
        created_at_ms=created,
        deadline_at_ms=deadline,
        payload={"objective": "inspect one file"},
    )


def test_admission_returns_durable_handle_immediately():
    handle = _admit()
    assert handle.status == "admitted"
    assert handle.revision == 0
    assert handle.agent_id == "worker-1"
    assert handle.resource_lease_ids == ("lease-1",)


def test_agent_lifecycle_is_revision_checked_and_checkpointable():
    handle = _admit()
    running = transition_retained_agent(
        handle, "running", expected_revision=0, observed_at_ms=1_100
    )
    completed = transition_retained_agent(
        running.handle,
        "completed",
        expected_revision=1,
        observed_at_ms=1_500,
        checkpoint_id="checkpoint-1",
    )
    released = transition_retained_agent(
        completed.handle, "released", expected_revision=2, observed_at_ms=1_600
    )
    assert running.status == RETAINED_AGENT_APPLIED
    assert completed.handle.checkpoint_id == "checkpoint-1"
    assert released.handle.status == "released"
    assert released.handle.revision == 3


def test_agent_lifecycle_rejects_stale_illegal_and_late_progress():
    handle = _admit()
    stale = transition_retained_agent(
        handle, "running", expected_revision=1, observed_at_ms=1_100
    )
    illegal = transition_retained_agent(
        handle, "completed", expected_revision=0, observed_at_ms=1_100
    )
    late = transition_retained_agent(
        handle, "running", expected_revision=0, observed_at_ms=5_001
    )
    cancelled = transition_retained_agent(
        handle, "cancelled", expected_revision=0, observed_at_ms=5_001
    )
    assert stale.status == RETAINED_AGENT_STALE
    assert illegal.status == RETAINED_AGENT_REJECTED
    assert late.reason == "deadline_elapsed"
    assert cancelled.status == RETAINED_AGENT_APPLIED


def test_duplicate_agent_observation_is_a_noop():
    handle = _admit()
    duplicate = transition_retained_agent(
        handle, "admitted", expected_revision=0, observed_at_ms=1_100
    )
    assert duplicate.status == RETAINED_AGENT_DUPLICATE
    assert duplicate.handle is handle


def test_active_agent_can_publish_a_new_checkpoint_without_changing_state():
    handle = _admit()
    update = transition_retained_agent(
        handle,
        "admitted",
        expected_revision=0,
        observed_at_ms=1_100,
        checkpoint_id="checkpoint-1",
    )
    assert update.status == RETAINED_AGENT_APPLIED
    assert update.handle.status == "admitted"
    assert update.handle.checkpoint_id == "checkpoint-1"
    assert update.handle.revision == 1


def test_mailbox_enqueue_assigns_order_and_detects_duplicates():
    mailbox = create_agent_mailbox(SESSION, "worker-1")
    first = _enqueue(mailbox)
    second = _enqueue(first.snapshot, "message-2")
    duplicate = enqueue_agent_message(
        second.snapshot,
        expected_revision=2,
        message_id="message-1",
        sender_agent_id="orchestrator-1",
        recipient_agent_id="worker-1",
        message_type="assignment",
        visibility="summary",
        created_at_ms=1_000,
        deadline_at_ms=2_000,
        payload={},
    )
    assert first.status == RETAINED_AGENT_APPLIED
    assert [item.sequence for item in second.snapshot.messages] == [1, 2]
    assert second.snapshot.next_sequence == 3
    assert duplicate.status == RETAINED_AGENT_DUPLICATE


def test_mailbox_enqueue_rejects_stale_wrong_recipient_and_bad_payload():
    mailbox = create_agent_mailbox(SESSION, "worker-1")
    stale = enqueue_agent_message(
        mailbox,
        expected_revision=1,
        message_id="m1",
        sender_agent_id="orchestrator-1",
        recipient_agent_id="worker-1",
        message_type="assignment",
        visibility="summary",
        created_at_ms=1_000,
        deadline_at_ms=None,
        payload={},
    )
    wrong = enqueue_agent_message(
        mailbox,
        expected_revision=0,
        message_id="m1",
        sender_agent_id="orchestrator-1",
        recipient_agent_id="other",
        message_type="assignment",
        visibility="summary",
        created_at_ms=1_000,
        deadline_at_ms=None,
        payload={},
    )
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    bad = enqueue_agent_message(
        mailbox,
        expected_revision=0,
        message_id="m1",
        sender_agent_id="orchestrator-1",
        recipient_agent_id="worker-1",
        message_type="assignment",
        visibility="summary",
        created_at_ms=1_000,
        deadline_at_ms=None,
        payload=cyclic,
    )
    assert stale.status == RETAINED_AGENT_STALE
    assert wrong.status == RETAINED_AGENT_REJECTED
    assert bad.status == RETAINED_AGENT_REJECTED


def test_message_delivery_acknowledgement_and_expiration_are_explicit():
    queued = _enqueue(create_agent_mailbox(SESSION, "worker-1"))
    delivered = transition_agent_message(
        queued.snapshot,
        "message-1",
        "delivered",
        expected_revision=1,
        observed_at_ms=1_100,
    )
    acknowledged = transition_agent_message(
        delivered.snapshot,
        "message-1",
        "acknowledged",
        expected_revision=2,
        observed_at_ms=1_200,
    )
    assert delivered.status == RETAINED_AGENT_APPLIED
    assert acknowledged.message is not None
    assert acknowledged.message.state == "acknowledged"

    queued_again = _enqueue(
        acknowledged.snapshot, "message-2", created=2_000, deadline=3_000
    )
    early = transition_agent_message(
        queued_again.snapshot,
        "message-2",
        "expired",
        expected_revision=4,
        observed_at_ms=2_999,
    )
    expired = transition_agent_message(
        queued_again.snapshot,
        "message-2",
        "expired",
        expected_revision=4,
        observed_at_ms=3_000,
    )
    assert early.reason == "deadline_not_elapsed"
    assert expired.status == RETAINED_AGENT_APPLIED


def test_message_transition_reports_missing_and_illegal_states():
    queued = _enqueue(create_agent_mailbox(SESSION, "worker-1"))
    missing = transition_agent_message(
        queued.snapshot,
        "unknown",
        "delivered",
        expected_revision=1,
        observed_at_ms=1_100,
    )
    illegal = transition_agent_message(
        queued.snapshot,
        "message-1",
        "acknowledged",
        expected_revision=1,
        observed_at_ms=1_100,
    )
    assert missing.status == RETAINED_AGENT_MISSING
    assert illegal.status == RETAINED_AGENT_REJECTED


def test_terminal_release_cannot_remove_live_messages():
    queued = _enqueue(create_agent_mailbox(SESSION, "worker-1"))
    blocked = release_terminal_messages(
        queued.snapshot, expected_revision=1, through_sequence=1
    )
    cancelled = transition_agent_message(
        queued.snapshot,
        "message-1",
        "cancelled",
        expected_revision=1,
        observed_at_ms=1_100,
    )
    released = release_terminal_messages(
        cancelled.snapshot, expected_revision=2, through_sequence=1
    )
    assert blocked.reason == "nonterminal_message_in_range"
    assert released.status == RETAINED_AGENT_APPLIED
    assert released.snapshot.messages == ()
    assert released.snapshot.next_sequence == 2


def test_mailbox_count_limit_returns_backpressure_without_mutation():
    mailbox = create_agent_mailbox(SESSION, "worker-1")
    messages = tuple(
        AgentMailboxMessage(
            schema_version=1,
            message_id=f"m-{index}",
            sender_agent_id="orchestrator-1",
            recipient_agent_id="worker-1",
            message_type="status",
            visibility="summary",
            state="queued",
            sequence=index + 1,
            created_at_ms=1_000,
            deadline_at_ms=None,
            payload={},
        )
        for index in range(MAX_AGENT_MAILBOX_MESSAGES)
    )
    full = type(mailbox)(
        schema_version=1,
        session=mailbox.session,
        owner_agent_id="worker-1",
        revision=0,
        next_sequence=MAX_AGENT_MAILBOX_MESSAGES + 1,
        messages=messages,
    )
    update = _enqueue(full, "overflow")
    assert update.status == RETAINED_AGENT_BACKPRESSURE
    assert update.snapshot is full


def test_bounded_selection_filters_states_and_reports_omissions():
    mailbox = create_agent_mailbox(SESSION, "worker-1")
    first = _enqueue(mailbox, "m1")
    second = _enqueue(first.snapshot, "m2")
    delivered = transition_agent_message(
        second.snapshot,
        "m1",
        "delivered",
        expected_revision=2,
        observed_at_ms=1_100,
    )
    first_size = delivered.snapshot.messages[0].encoded_bytes
    selection = select_agent_messages(
        delivered.snapshot, states=("delivered", "queued"), max_bytes=first_size
    )
    assert [item.message_id for item in selection.messages] == ["m1"]
    assert selection.omitted_message_ids == ("m2",)


@pytest.mark.parametrize("max_bytes", [0, -1, True, 1.5])
def test_selection_rejects_invalid_bounds(max_bytes):
    mailbox = create_agent_mailbox(SESSION, "worker-1")
    with pytest.raises(ValueError, match="positive integer"):
        select_agent_messages(mailbox, max_bytes=max_bytes)


def test_serialized_mailbox_state_is_accepted_after_recovery():
    mailbox = create_agent_mailbox(SESSION, "worker-1")
    queued = _enqueue(mailbox)
    delivered = transition_agent_message(
        queued.snapshot.as_dict(),
        "message-1",
        "delivered",
        expected_revision=1,
        observed_at_ms=1_100,
    )
    assert delivered.status == RETAINED_AGENT_APPLIED
