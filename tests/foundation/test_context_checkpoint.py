from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.agent_graph_contracts import AgentCapsule, AgentVisibilityGrant
from agent_rocko.context_checkpoint import (
    CheckpointAwareContextProjector,
    ContextCheckpointIntegrityError,
    ContextCheckpointStore,
    build_verified_context_checkpoint,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    session_stream_id,
)


def _session() -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")


def _append(
    store: HarnessEventStore,
    *,
    index: int,
    event_type: str,
    content: str,
    context_group_id: str | None = None,
):
    payload = {"content": content}
    if context_group_id is not None:
        payload["context_group_id"] = context_group_id
    return store.append_command(
        command_id=f"context-command-{index}",
        command={"index": index},
        stream_id=session_stream_id(_session()),
        stream_kind="session",
        session=_session(),
        operation_id=None,
        correlation_id=f"context-correlation-{index}",
        events=(
            HarnessEventSpec(
                event_type,
                payload,
                occurred_at_ns=1_000_000_000 + index,
            ),
        ),
    )[0]


def _event_corpus(store: HarnessEventStore):
    events = [
        _append(
            store,
            index=1,
            event_type="context.system",
            content="System authority remains exact.",
        )
    ]
    for index in range(2, 14):
        event_type = (
            "operation.constraint.accepted"
            if index == 7
            else ("chat.user.message" if index % 2 else "chat.assistant.message")
        )
        events.append(
            _append(
                store,
                index=index,
                event_type=event_type,
                content=(
                    "MIDDLE EXACT CONSTRAINT: never delete the audit evidence."
                    if index == 7
                    else f"message-{index}-" + ("x" * 260)
                ),
            )
        )
    return tuple(events)


def _capsule(
    graph_id: str,
    capsule_id: str,
    *,
    parent: str | None,
    kind: str,
    depth: int,
    timestamp: int,
):
    return AgentCapsule(
        1,
        graph_id,
        capsule_id,
        SessionIdentity(
            1,
            "agent_rocko",
            "build-1",
            "instance-1",
            f"session-{capsule_id}",
        ),
        kind,
        "system" if parent is None else "delegated",
        parent,
        capsule_id,
        f"Objective for {capsule_id}",
        "active",
        "logical",
        0,
        timestamp,
        timestamp,
        None,
        (),
        (),
        depth > 0,
        depth,
    )


def test_compaction_keeps_adversarial_middle_constraint_and_reports_every_omission(
    tmp_path: Path,
):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    events = _event_corpus(store)
    middle = events[6]
    checkpoint = build_verified_context_checkpoint(
        events,
        checkpoint_id="checkpoint-1",
        capsule_id="rocko",
        operation_id=None,
        parent_checkpoint_id=None,
        created_at_ns=2_000_000_000,
        trigger="high_watermark",
        summary="A bounded narrative summary that is not authoritative.",
        max_projected_bytes=1_600,
    )
    retained = {item.source_event_id: item for item in checkpoint.messages}
    assert middle.event_id in retained
    assert retained[middle.event_id].required
    assert "MIDDLE EXACT CONSTRAINT" in retained[middle.event_id].content
    assert checkpoint.omitted_event_ids
    assert set(checkpoint.omitted_event_ids).isdisjoint(retained)
    assert checkpoint.projected_message_bytes < checkpoint.source_message_bytes
    assert checkpoint.loss_receipt is not None


def test_context_groups_are_retained_or_omitted_as_one_unit(tmp_path: Path):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    system = _append(
        store,
        index=1,
        event_type="context.system",
        content="system",
    )
    call = _append(
        store,
        index=2,
        event_type="chat.assistant.message",
        content="tool call intent " + ("a" * 300),
        context_group_id="tool-pair-1",
    )
    result = _append(
        store,
        index=3,
        event_type="chat.user.message",
        content="tool result " + ("b" * 300),
        context_group_id="tool-pair-1",
    )
    tail = _append(
        store,
        index=4,
        event_type="chat.assistant.message",
        content="recent tail " + ("c" * 300),
    )
    checkpoint = build_verified_context_checkpoint(
        (system, call, result, tail),
        checkpoint_id="checkpoint-group",
        capsule_id="rocko",
        operation_id=None,
        parent_checkpoint_id=None,
        created_at_ns=2_000_000_000,
        trigger="manual",
        summary="",
        max_projected_bytes=1_200,
        required_event_ids=(call.event_id,),
    )
    retained = {item.source_event_id for item in checkpoint.messages}
    assert call.event_id in retained
    assert result.event_id in retained
    assert tail.event_id not in retained or checkpoint.projected_message_bytes <= 1_200


def test_publish_restore_verifies_sources_and_labels_summary_non_authoritative(
    tmp_path: Path,
):
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    artifact_store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    events = _event_corpus(event_store)
    checkpoint = build_verified_context_checkpoint(
        events,
        checkpoint_id="checkpoint-restore",
        capsule_id="rocko",
        operation_id=None,
        parent_checkpoint_id=None,
        created_at_ns=2_000_000_000,
        trigger="recovery",
        summary="Continue from the verified checkpoint.",
        max_projected_bytes=1_600,
    )
    store = ContextCheckpointStore(event_store, artifact_store)
    committed = store.commit(
        checkpoint,
        session=_session(),
        stream_kind="session",
        operation_id=None,
        command_id="commit-checkpoint-restore",
    )
    replay = store.commit(
        checkpoint,
        session=_session(),
        stream_kind="session",
        operation_id=None,
        command_id="commit-checkpoint-restore",
    )
    assert replay.event == committed.event
    reference = committed.reference
    projection = store.restore(reference)
    assert projection.messages[0].role == "system"
    assert "non-authoritative" in projection.messages[0].content
    assert projection.loss_receipt == checkpoint.loss_receipt
    assert projection.source_heads == {
        checkpoint.sources[0].stream_id: checkpoint.sources[0].head_event_hash
    }


def test_restore_detects_tampered_middle_source_even_when_it_was_omitted(
    tmp_path: Path,
):
    database = tmp_path / "events.sqlite3"
    event_store = HarnessEventStore(database)
    artifact_store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    events = _event_corpus(event_store)
    checkpoint = build_verified_context_checkpoint(
        events,
        checkpoint_id="checkpoint-tamper",
        capsule_id="rocko",
        operation_id=None,
        parent_checkpoint_id=None,
        created_at_ns=2_000_000_000,
        trigger="recovery",
        summary="",
        max_projected_bytes=1_200,
    )
    store = ContextCheckpointStore(event_store, artifact_store)
    reference = store.publish(checkpoint)
    omitted_id = checkpoint.omitted_event_ids[0]
    omitted_event = next(item for item in events if item.event_id == omitted_id)
    connection = sqlite3.connect(database)
    connection.execute(
        "UPDATE harness_events SET payload_json=? WHERE stream_id=? AND sequence=?",
        (b'{"content":"tampered"}', omitted_event.stream_id, omitted_event.sequence),
    )
    connection.commit()
    connection.close()
    with pytest.raises(ContextCheckpointIntegrityError, match="source stream"):
        store.restore(reference)


def test_handoff_requires_exact_live_visibility_grant(tmp_path: Path):
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    artifact_store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    events = _event_corpus(event_store)
    checkpoint = build_verified_context_checkpoint(
        events,
        checkpoint_id="checkpoint-handoff",
        capsule_id="rocko",
        operation_id=None,
        parent_checkpoint_id=None,
        created_at_ns=2_000_000_000,
        trigger="handoff",
        summary="Bounded handoff.",
        max_projected_bytes=1_600,
    )
    store = ContextCheckpointStore(event_store, artifact_store)
    reference = store.publish(checkpoint)
    agent_graph = DurableAgentGraphAuthority(
        event_store,
        session=_session(),
        graph_id="agent-graph",
    )
    snapshot = agent_graph.create_capsule(
        _capsule(
            "agent-graph",
            "rocko",
            parent=None,
            kind="master_orchestrator",
            depth=8,
            timestamp=3_000_000_000,
        ),
        expected_graph_revision=0,
        command_id="create-rocko",
    ).snapshot
    snapshot = agent_graph.create_capsule(
        _capsule(
            "agent-graph",
            "target",
            parent="rocko",
            kind="sub_orchestrator",
            depth=7,
            timestamp=3_100_000_000,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="create-target",
    ).snapshot
    with pytest.raises(ContextCheckpointIntegrityError, match="visibility"):
        store.handoff(
            reference,
            handoff_id="handoff-denied",
            mode="handoff",
            source_capsule_id="rocko",
            target_capsule_id="target",
            visibility_grant_id="missing-grant",
            created_at_ns=4_000_000_000,
            agent_graph=agent_graph,
        )
    grant = AgentVisibilityGrant(
        1,
        "agent-graph",
        "grant-rocko-target",
        "rocko",
        "capsule",
        "target",
        "capsule",
        "rocko",
        ("read_content",),
        3_500_000_000,
        None,
        None,
        0,
    )
    agent_graph.create_visibility_grant(
        grant,
        expected_graph_revision=snapshot.revision,
        command_id="grant-handoff",
    )
    packet = store.handoff(
        reference,
        handoff_id="handoff-ok",
        mode="fork",
        source_capsule_id="rocko",
        target_capsule_id="target",
        visibility_grant_id=grant.grant_id,
        created_at_ns=4_000_000_000,
        agent_graph=agent_graph,
    )
    assert packet.mode == "fork"
    assert packet.checkpoint.checkpoint_sha256 == checkpoint.sha256()
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/context-checkpoint.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(checkpoint.as_dict())
    validator.validate(packet.as_dict())


@pytest.mark.parametrize(
    "tail_type,tail_content,expected_content",
    [
        ("chat.assistant.message", "tail after verified checkpoint", "tail after verified checkpoint"),
        ("operation.constraint.accepted", "Keep the approved provider restriction.",
         "Exact user constraint:\nKeep the approved provider restriction."),
    ],
)
def test_checkpoint_aware_projector_uses_verified_base_and_only_new_tail(
    tmp_path: Path, tail_type: str, tail_content: str, expected_content: str,
):
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    artifact_store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    events = _event_corpus(event_store)
    checkpoint = build_verified_context_checkpoint(
        events,
        checkpoint_id="checkpoint-projector",
        capsule_id="rocko",
        operation_id=None,
        parent_checkpoint_id=None,
        created_at_ns=2_000_000_000,
        trigger="high_watermark",
        summary="Verified compacted base.",
        max_projected_bytes=1_600,
    )
    checkpoint_store = ContextCheckpointStore(event_store, artifact_store)
    checkpoint_store.commit(
        checkpoint,
        session=_session(),
        stream_kind="session",
        operation_id=None,
        command_id="commit-projector-checkpoint",
    )
    tail = _append(
        event_store,
        index=20,
        event_type=tail_type,
        content=tail_content,
    )
    all_events = event_store.read_stream(session_stream_id(_session()))
    projection = CheckpointAwareContextProjector(
        checkpoint_store,
        max_bytes=4_096,
    )(all_events)
    assert tail.event_id in projection.selected_event_ids
    assert projection.messages[-1].content == expected_content
    assert any("non-authoritative" in item.content for item in projection.messages)
    assert projection.loss_receipt is not None
