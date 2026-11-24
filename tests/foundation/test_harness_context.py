from __future__ import annotations

import pytest

from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.harness_context import project_harness_context
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id


def _session():
    return SessionIdentity(
        schema_version=SESSION_IDENTITY_SCHEMA_VERSION,
        service_id="agent_rocko",
        build_id="build-h1",
        instance_id="instance-h1",
        session_id="session-context",
    )


def _events(tmp_path, count=8):
    session = _session()
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    stream_id = session_stream_id(session)
    specs = [HarnessEventSpec("context.system", {"content": "System policy."})]
    for index in range(count):
        specs.append(
            HarnessEventSpec(
                "chat.user.message" if index % 2 == 0 else "chat.assistant.message",
                {"content": f"message-{index}-" + "x" * 180},
            )
        )
    return store.append_command(
        command_id="context-command",
        command={"count": count},
        stream_id=stream_id,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="context-request",
        events=tuple(specs),
    )


def test_full_projection_is_deterministic_and_lossless(tmp_path):
    events = _events(tmp_path, count=4)
    first = project_harness_context(events, max_bytes=64 * 1024)
    second = project_harness_context(reversed(events), max_bytes=64 * 1024)

    assert first == second
    assert first.loss_receipt is None
    assert [message.role for message in first.messages] == [
        "system",
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert first.source_heads[events[-1].stream_id] == events[-1].event_hash


def test_bounded_projection_keeps_system_and_user_events_and_receipts_every_loss(tmp_path):
    events = _events(tmp_path, count=8)
    projection = project_harness_context(events, max_bytes=1400)

    assert projection.loss_receipt is not None
    assert projection.loss_receipt.omitted_event_ids
    assert projection.messages[0].role == "system"
    assert "Loss receipt SHA-256" in projection.messages[0].content
    selected = set(projection.selected_event_ids)
    for event in events:
        if event.event_type in {"context.system", "chat.user.message"}:
            assert event.event_id in selected
    assert set(projection.loss_receipt.omitted_event_ids).isdisjoint(selected)
    assert projection.projected_bytes <= 1400


def test_pinned_semantic_context_is_never_silently_dropped(tmp_path):
    events = _events(tmp_path, count=8)
    try:
        project_harness_context(events, max_bytes=1024)
    except ValueError as exc:
        assert "pinned context" in str(exc)
    else:
        raise AssertionError("projection silently dropped pinned semantic context")


@pytest.mark.parametrize("budget", [1024, 64 * 1024])
def test_accepted_operation_constraint_survives_direct_projection(tmp_path, budget):
    session = _session()
    store = HarnessEventStore(tmp_path / "constraint-events.sqlite3")
    constraint = "Use only the approved remote providers; do not load a local agent model."
    events = store.append_command(
        command_id="constraint-projection",
        command={"budget": budget},
        stream_id=session_stream_id(session),
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="constraint-check",
        events=(
            HarnessEventSpec("context.system", {"content": "Preserve accepted user constraints."}),
            HarnessEventSpec("operation.constraint.accepted", {"content": constraint}),
            HarnessEventSpec("chat.assistant.message", {"content": "Earlier output " * 200}),
        ),
    )
    projection = project_harness_context(events, max_bytes=budget)
    assert events[1].event_id in projection.selected_event_ids
    assert any(message.role == "user" and constraint in message.content for message in projection.messages)
    if projection.loss_receipt is not None:
        assert events[1].event_id not in projection.loss_receipt.omitted_event_ids
