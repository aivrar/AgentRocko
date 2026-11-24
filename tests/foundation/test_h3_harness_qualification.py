from __future__ import annotations

from pathlib import Path

from agent_rocko.agent_graph_contracts import (
    AgentCapsule,
    AgentVisibilityGrant,
)
from agent_rocko.context_checkpoint import (
    ContextCheckpointStore,
    build_verified_context_checkpoint,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    session_stream_id,
)
from agent_rocko.historical_archive import (
    HistoricalArchiveIndex,
    HistoricalRecallAuthority,
    default_chat_history_binding,
)
from agent_rocko.operation_graph_contracts import OperationAcceptanceResult
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _session(name: str) -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-h3", "instance-h3", name)


def _budget() -> ResourceBudget:
    return ResourceBudget(
        ResourceVector(1_000, 1_000_000, 8, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
    )


def _capsule(
    capsule_id: str,
    session: SessionIdentity,
    *,
    parent: str | None,
    kind: str,
    depth: int,
    created_at_ns: int,
) -> AgentCapsule:
    return AgentCapsule(
        1,
        "h3-graph",
        capsule_id,
        session,
        kind,
        "system" if parent is None else "delegated",
        parent,
        capsule_id,
        f"Qualify durable H3 behavior for {capsule_id}",
        "active",
        "logical",
        0,
        created_at_ns,
        created_at_ns,
        None,
        ("project-h3",),
        ("repository.inspect", "repository.review"),
        depth > 0,
        depth,
    )


def _request(workload_id: str, owner: str, submitted_at_ns: int):
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=f"request-{workload_id}",
        operation_id="operation-h3",
        workload_id=workload_id,
        workload_kind="model",
        owner_instance_id=owner,
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(200, 200_000, 1, 0, 0, {}),
        submitted_at_ns=submitted_at_ns,
        lease_duration_ns=100_000,
        priority=100,
        preemptible=True,
    )


def _work_graph() -> GlobalWorkGraph:
    return GlobalWorkGraph(
        GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        "h3-work-graph",
        1,
        (
            GlobalScheduledWork(
                _request("inspect", "child-1", 100),
                (),
                10,
                ("inspection-evidence",),
            ),
            GlobalScheduledWork(
                _request("review", "rocko", 101),
                ("inspect",),
                10,
                ("review-evidence",),
            ),
        ),
    )


def _append_context_events(
    store: HarnessEventStore, session: SessionIdentity
):
    events = []
    for index in range(1, 15):
        event_type = (
            "operation.constraint.accepted"
            if index == 7
            else ("chat.user.message" if index % 2 else "chat.assistant.message")
        )
        content = (
            "MIDDLE EXACT CONSTRAINT: no fancy precarious voodoo code."
            if index == 7
            else f"qualification-message-{index}-" + ("x" * 260)
        )
        events.extend(
            store.append_command(
                command_id=f"context-command-{index}",
                command={"index": index},
                stream_id=session_stream_id(session),
                stream_kind="session",
                session=session,
                operation_id=None,
                correlation_id=f"context-correlation-{index}",
                events=(
                    HarnessEventSpec(
                        event_type,
                        {"content": content},
                        occurred_at_ns=1_000 + index,
                    ),
                ),
            )
        )
    return tuple(events)


def _complete_admitted_workload(
    operation: DurableOperationGraphAuthority,
    broker: GlobalResourceBroker,
    snapshot,
    workload_id: str,
    check_id: str,
    *,
    observed_at_ns: int,
):
    workload = next(item for item in snapshot.workloads if item.workload_id == workload_id)
    snapshot = operation.transition_workload(
        workload_id,
        "running",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=workload.attempt,
        observed_at_ns=observed_at_ns,
        command_id=f"{workload_id}-running",
    ).snapshot
    workload = next(item for item in snapshot.workloads if item.workload_id == workload_id)
    broker.release(
        lease_id=workload.lease_id,
        fencing_token=workload.fencing_token,
        owner_instance_id=workload.owner_capsule_id,
        operation_id=snapshot.operation_id,
        now_ns=observed_at_ns + 1,
        reason="qualified_workload_completed",
    )
    snapshot = operation.transition_workload(
        workload_id,
        "verifying",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=workload.attempt,
        observed_at_ns=observed_at_ns + 2,
        command_id=f"{workload_id}-verifying",
    ).snapshot
    snapshot = operation.transition_workload(
        workload_id,
        "reviewing",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=workload.attempt,
        observed_at_ns=observed_at_ns + 3,
        command_id=f"{workload_id}-reviewing",
    ).snapshot
    snapshot = operation.record_acceptance(
        workload_id,
        OperationAcceptanceResult(
            1,
            check_id,
            "passed",
            ("a" if workload_id == "inspect" else "b") * 64,
            observed_at_ns + 4,
        ),
        expected_operation_revision=snapshot.revision,
        command_id=f"{workload_id}-acceptance",
    ).snapshot
    return operation.transition_workload(
        workload_id,
        "completed",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=workload.attempt,
        observed_at_ns=observed_at_ns + 5,
        command_id=f"{workload_id}-completed",
    ).snapshot


def test_h3_restart_compaction_passivation_handoff_and_completion(tmp_path: Path):
    event_path = tmp_path / "events.sqlite3"
    broker_path = tmp_path / "resources.sqlite3"
    artifact_path = tmp_path / "artifacts"
    history_path = tmp_path / "history.sqlite3"
    root_session = _session("root")
    child_session = _session("child")
    operation_session = _session("operation")
    event_store = HarnessEventStore(event_path)
    broker = GlobalResourceBroker(broker_path, _budget())
    artifacts = ImmutableHarnessArtifactStore(artifact_path)
    agents = DurableAgentGraphAuthority(
        event_store,
        session=root_session,
        graph_id="h3-graph",
        resource_broker=broker,
    )
    snapshot = agents.create_capsule(
        _capsule(
            "rocko",
            root_session,
            parent=None,
            kind="master_orchestrator",
            depth=8,
            created_at_ns=1,
        ),
        expected_graph_revision=0,
        command_id="create-rocko",
    ).snapshot
    snapshot = agents.create_capsule(
        _capsule(
            "child-1",
            child_session,
            parent="rocko",
            kind="worker",
            depth=0,
            created_at_ns=2,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="create-child",
    ).snapshot
    snapshot = agents.create_visibility_grant(
        AgentVisibilityGrant(
            1,
            "h3-graph",
            "grant-child-history-to-rocko",
            "child-1",
            "capsule",
            "rocko",
            "capsule",
            "child-1",
            ("discover", "read_content"),
            3,
            None,
            None,
            0,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="grant-history",
    ).snapshot

    operation = DurableOperationGraphAuthority(
        event_store,
        artifacts,
        session=operation_session,
        operation_id="operation-h3",
        resource_broker=broker,
        agent_graph=agents,
    )
    operation_snapshot = operation.create(
        _work_graph(),
        owner_capsule_id="rocko",
        created_at_ns=10,
        attached_client_ids=("client-1",),
        command_id="create-operation",
    ).snapshot
    operation_snapshot = operation.change_attachment(
        "client-1",
        "detach",
        expected_operation_revision=operation_snapshot.revision,
        observed_at_ns=11,
        command_id="detach-client",
    ).snapshot

    context_events = _append_context_events(event_store, child_session)
    exact_constraint = context_events[6]
    checkpoint = build_verified_context_checkpoint(
        context_events,
        checkpoint_id="checkpoint-h3-child",
        capsule_id="child-1",
        operation_id=None,
        parent_checkpoint_id=None,
        created_at_ns=2_000,
        trigger="passivation",
        summary="The child inspected the repository under the exact retained constraints.",
        max_projected_bytes=1_800,
        required_event_ids=(exact_constraint.event_id,),
    )
    assert exact_constraint.event_id in checkpoint.required_event_ids
    assert checkpoint.omitted_event_ids
    checkpoints = ContextCheckpointStore(event_store, artifacts)
    committed = checkpoints.commit(
        checkpoint,
        session=child_session,
        stream_kind="session",
        operation_id=None,
        command_id="commit-child-checkpoint",
    )
    handoff = checkpoints.handoff(
        committed.reference,
        handoff_id="handoff-child-to-rocko",
        mode="handoff",
        source_capsule_id="child-1",
        target_capsule_id="rocko",
        visibility_grant_id="grant-child-history-to-rocko",
        created_at_ns=2_001,
        agent_graph=agents,
    )
    assert handoff.target_capsule_id == "rocko"

    history = HistoricalArchiveIndex(event_store, history_path)
    history.refresh(
        default_chat_history_binding(session_stream_id(child_session), "child-1")
    )
    root_history_authority = HistoricalRecallAuthority(
        "rocko",
        ("child-1", "rocko"),
        (session_stream_id(child_session),),
    )
    assert history.search(
        "precarious voodoo", authority=root_history_authority
    ).hits[0].sequence == exact_constraint.sequence
    assert history.search(
        "precarious voodoo",
        authority=HistoricalRecallAuthority("outsider", ("rocko",), ()),
    ).hits == ()

    operation_snapshot = operation.admit_ready(
        expected_operation_revision=operation_snapshot.revision,
        now_ns=100,
        command_id="admit-inspect",
    ).snapshot
    operation_snapshot = _complete_admitted_workload(
        operation,
        broker,
        operation_snapshot,
        "inspect",
        "inspection-evidence",
        observed_at_ns=110,
    )
    snapshot = agents.transition_capsule(
        "child-1",
        "passivated",
        expected_graph_revision=snapshot.revision,
        expected_capsule_revision=0,
        observed_at_ns=120,
        checkpoint_id=checkpoint.checkpoint_id,
        command_id="passivate-child",
    ).snapshot
    assert next(
        item.status for item in snapshot.capsules if item.capsule_id == "child-1"
    ) == "passivated"

    pre_restart_agent_hash = snapshot.sha256()
    pre_restart_operation_hash = operation_snapshot.sha256()

    restarted_events = HarnessEventStore(event_path)
    restarted_broker = GlobalResourceBroker(broker_path, _budget())
    restarted_artifacts = ImmutableHarnessArtifactStore(artifact_path)
    restarted_agents = DurableAgentGraphAuthority(
        restarted_events,
        session=root_session,
        graph_id="h3-graph",
        resource_broker=restarted_broker,
    )
    restarted_operation = DurableOperationGraphAuthority(
        restarted_events,
        restarted_artifacts,
        session=operation_session,
        operation_id="operation-h3",
        resource_broker=restarted_broker,
        agent_graph=restarted_agents,
    )
    restarted_checkpoints = ContextCheckpointStore(
        restarted_events, restarted_artifacts
    )
    assert restarted_agents.snapshot().sha256() == pre_restart_agent_hash
    assert restarted_operation.snapshot().sha256() == pre_restart_operation_hash
    restored = restarted_checkpoints.restore(committed.reference)
    assert any(
        "no fancy precarious voodoo code" in message.content
        for message in restored.messages
    )
    restarted_history = HistoricalArchiveIndex(restarted_events, history_path)
    assert restarted_history.verify()["ok"]

    snapshot = restarted_agents.snapshot()
    snapshot = restarted_agents.transition_capsule(
        "child-1",
        "active",
        expected_graph_revision=snapshot.revision,
        expected_capsule_revision=1,
        observed_at_ns=130,
        checkpoint_id=checkpoint.checkpoint_id,
        command_id="wake-child",
    ).snapshot
    operation_snapshot = restarted_operation.snapshot()
    operation_snapshot = restarted_operation.steer(
        "post-restart-steering",
        "Resume from verified evidence and retain every acceptance gate.",
        expected_operation_revision=operation_snapshot.revision,
        observed_at_ns=131,
        command_id="steer-after-restart",
    ).snapshot
    operation_snapshot = restarted_operation.change_attachment(
        "client-2",
        "attach",
        expected_operation_revision=operation_snapshot.revision,
        observed_at_ns=132,
        command_id="reattach-client",
    ).snapshot
    operation_snapshot = restarted_operation.admit_ready(
        expected_operation_revision=operation_snapshot.revision,
        now_ns=140,
        command_id="admit-review",
    ).snapshot
    operation_snapshot = _complete_admitted_workload(
        restarted_operation,
        restarted_broker,
        operation_snapshot,
        "review",
        "review-evidence",
        observed_at_ns=150,
    )
    operation_snapshot = restarted_operation.change_status(
        "completed",
        expected_operation_revision=operation_snapshot.revision,
        observed_at_ns=160,
        command_id="complete-operation",
    ).snapshot

    assert operation_snapshot.status == "completed"
    assert operation_snapshot.attached_client_ids == ("client-2",)
    assert all(item.state == "completed" for item in operation_snapshot.workloads)
    assert all(
        item.acceptance_results[0].status == "passed"
        for item in operation_snapshot.workloads
    )
    assert next(
        item.status for item in snapshot.capsules if item.capsule_id == "child-1"
    ) == "active"
    assert restarted_broker.active_leases() == ()
    assert restarted_broker.process_bindings(active_only=True) == ()

