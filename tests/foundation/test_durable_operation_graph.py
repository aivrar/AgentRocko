from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

import agent_rocko.durable_operation_graph as operation_graph_module
from agent_rocko.agent_graph_contracts import AgentCapsule
from agent_rocko.agent_operation_control_router import deliver_operation_control_message
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.durable_operation_graph import (
    DurableOperationGraphAuthority,
    DurableOperationGraphConflict,
)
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
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore
from agent_rocko.operation_graph_contracts import DurableWorkloadState, OperationAcceptanceResult
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def _session() -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")


def _budget() -> ResourceBudget:
    return ResourceBudget(
        ResourceVector(1_000, 1_000_000, 8, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
    )


def _request(workload_id: str, owner: str, *, submitted_at_ns: int = 100):
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=f"request-{workload_id}",
        operation_id="operation-1",
        workload_id=workload_id,
        workload_kind="model",
        owner_instance_id=owner,
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(200, 200_000, 1, 0, 0, {}),
        submitted_at_ns=submitted_at_ns,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )


def _graph() -> GlobalWorkGraph:
    return GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id="work-graph-1",
        revision=1,
        items=(
            GlobalScheduledWork(
                _request("inspect", "child-1"),
                (),
                10,
                ("inspection-hash",),
            ),
            GlobalScheduledWork(
                _request("review", "rocko"),
                ("inspect",),
                5,
                ("independent-review",),
            ),
        ),
    )


def _authority(tmp_path: Path, broker: GlobalResourceBroker | None = None):
    return DurableOperationGraphAuthority(
        HarnessEventStore(tmp_path / "events.sqlite3"),
        ImmutableHarnessArtifactStore(tmp_path / "artifacts"),
        session=_session(),
        operation_id="operation-1",
        resource_broker=broker,
    )


def _created(authority: DurableOperationGraphAuthority):
    return authority.create(
        _graph(),
        owner_capsule_id="rocko",
        created_at_ns=100,
        attached_client_ids=("client-1",),
        command_id="create-operation",
    ).snapshot


def _running_for_wait(tmp_path):
    broker = GlobalResourceBroker(tmp_path / "wait-broker.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    snapshot = _created(authority)
    snapshot = authority.admit_ready(
        expected_operation_revision=snapshot.revision, now_ns=101, command_id="admit-wait",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect", "running", expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1, observed_at_ns=102, command_id="running-wait",
    ).snapshot
    return authority, snapshot


def _append_prepared_wait(authority, corruption=None):
    payload = {"operation_id": "operation-1", "workload_id": "inspect", "attempt": 1, "capsule_id": "child-1"}
    fields = {"wrong_attempt": ("attempt", 2), "boolean_attempt": ("attempt", True),
              "wrong_owner": ("capsule_id", "rocko"), "wrong_workload": ("workload_id", "review"),
              "wrong_operation": ("operation_id", "other-operation")}
    if corruption in fields:
        key, value = fields[corruption]
        payload[key] = value
    stream_id = authority.stream_id + "-other" if corruption == "foreign_stream" else authority.stream_id
    return authority.event_store.append_command(
        command_id="prepare-wait", command=payload, stream_id=stream_id,
        stream_kind="operation", session=authority.session, operation_id=authority.operation_id,
        correlation_id="review" if corruption == "wrong_correlation" else "inspect",
        events=(HarnessEventSpec(
            "unrelated.event" if corruption == "wrong_type" else "orchestrator.workload.child_wait_prepared",
            payload,
        ),),
    )[0]


@pytest.mark.parametrize("corruption", [
    "missing", "wrong_type", "wrong_attempt", "boolean_attempt", "wrong_owner",
    "wrong_workload", "wrong_operation", "wrong_correlation", "foreign_stream",
])
@pytest.mark.parametrize("raw_replay", [False, True])
def test_wait_requires_exact_prepared_event_on_commit_and_replay(tmp_path, corruption, raw_replay):
    authority, snapshot = _running_for_wait(tmp_path)
    evidence = "a" * 64 if corruption == "missing" else _append_prepared_wait(authority, corruption).event_hash
    arguments = dict(
        expected_operation_revision=snapshot.revision, expected_workload_attempt=1,
        observed_at_ns=103, command_id="enter-wait", suspension_evidence_sha256=evidence,
    )
    if raw_replay:
        payload = {"schema_version": 1, "operation_id": authority.operation_id,
                   "workload_id": "inspect", "state": "waiting_children", "failure_reason": None,
                   **{key: value for key, value in arguments.items() if key != "command_id"}}
        authority.event_store.append_command(
            command_id="raw-enter-wait", command=payload, stream_id=authority.stream_id,
            stream_kind="operation", session=authority.session, operation_id=authority.operation_id,
            correlation_id="raw-enter-wait",
            events=(HarnessEventSpec("operation_graph.workload_transitioned", payload),),
        )
        reconstructed = _authority(tmp_path, authority.resource_broker)
        with pytest.raises(DurableOperationGraphConflict, match="prepared suspension evidence"):
            reconstructed.snapshot()
    else:
        with pytest.raises(DurableOperationGraphConflict, match="prepared suspension evidence"):
            authority.transition_workload("inspect", "waiting_children", **arguments)
        assert authority.snapshot().workloads[0].state == "running"


def test_wait_contract_round_trips_without_changing_old_snapshot_shape(tmp_path):
    authority, snapshot = _running_for_wait(tmp_path)
    previous = snapshot.workloads[0].as_dict()
    assert "suspension_evidence_sha256" not in previous
    assert DurableWorkloadState.from_dict(previous).as_dict() == previous
    event = _append_prepared_wait(authority)
    waiting = authority.transition_workload(
        "inspect", "waiting_children", expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1, observed_at_ns=103, command_id="enter-wait",
        suspension_evidence_sha256=event.event_hash,
    ).snapshot.workloads[0]
    assert DurableWorkloadState.from_dict(waiting.as_dict()) == waiting
    assert _authority(tmp_path, authority.resource_broker).snapshot().workloads[0] == waiting
    root = Path(__file__).resolve().parents[2]
    schema = json.loads((root / "contracts/product/durable-operation-graph.schema.json").read_text())
    validator = Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/workload"})
    validator.validate(waiting.as_dict())
    missing = {key: value for key, value in waiting.as_dict().items() if key != "suspension_evidence_sha256"}
    assert list(validator.iter_errors(missing))
    with pytest.raises(ValueError, match="suspension evidence"):
        DurableWorkloadState.from_dict(missing)
    with pytest.raises(DurableOperationGraphConflict, match="only when entering wait"):
        authority.transition_workload(
            "inspect", "verifying", expected_operation_revision=authority.snapshot().revision,
            expected_workload_attempt=1, observed_at_ns=104, command_id="replace-wait-evidence",
            suspension_evidence_sha256="b" * 64,
        )


def _transition_to_review(
    authority: DurableOperationGraphAuthority,
    snapshot,
    workload_id: str,
    *,
    start_ns: int,
):
    snapshot = authority.transition_workload(
        workload_id,
        "running",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=start_ns,
        command_id=f"{workload_id}-running",
    ).snapshot
    snapshot = authority.transition_workload(
        workload_id,
        "verifying",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=start_ns + 1,
        command_id=f"{workload_id}-verifying",
    ).snapshot
    return authority.transition_workload(
        workload_id,
        "reviewing",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=start_ns + 2,
        command_id=f"{workload_id}-reviewing",
    ).snapshot


def test_operation_graph_admits_only_ready_work_and_survives_restart(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    snapshot = _created(authority)
    frontier = authority.ready_frontier(now_ns=100)
    assert [item.request.workload_id for item in frontier.ready] == ["inspect"]
    assert frontier.waiting_workload_ids == ("review",)

    admitted = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=100,
        command_id="admit-inspect",
    )
    assert [item.request.workload_id for item in admitted.admission.admitted] == [
        "inspect"
    ]
    snapshot = admitted.snapshot
    inspect = next(item for item in snapshot.workloads if item.workload_id == "inspect")
    assert inspect.state == "admitted"
    assert inspect.attempt == 1
    assert _authority(tmp_path, broker).snapshot() == snapshot


def test_acceptance_is_mandatory_before_workload_and_operation_completion(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    snapshot = _created(authority)
    snapshot = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=100,
        command_id="admit-inspect",
    ).snapshot
    snapshot = _transition_to_review(authority, snapshot, "inspect", start_ns=101)
    with pytest.raises(DurableOperationGraphConflict, match="acceptance"):
        authority.transition_workload(
            "inspect",
            "completed",
            expected_operation_revision=snapshot.revision,
            expected_workload_attempt=1,
            observed_at_ns=104,
            command_id="inspect-complete-too-early",
        )
    result = OperationAcceptanceResult(
        1,
        "inspection-hash",
        "passed",
        "a" * 64,
        104,
    )
    snapshot = authority.record_acceptance(
        "inspect",
        result,
        expected_operation_revision=snapshot.revision,
        command_id="inspect-acceptance",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect",
        "completed",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=105,
        command_id="inspect-complete",
    ).snapshot
    with pytest.raises(DurableOperationGraphConflict, match="every workload"):
        authority.change_status(
            "completed",
            expected_operation_revision=snapshot.revision,
            observed_at_ns=106,
            command_id="operation-complete-too-early",
        )
    frontier = authority.ready_frontier(now_ns=106)
    assert [item.request.workload_id for item in frontier.ready] == ["review"]


def test_detach_steer_checkpoint_and_reattach_are_durable(tmp_path: Path):
    authority = _authority(tmp_path)
    snapshot = _created(authority)
    snapshot = authority.change_attachment(
        "client-1",
        "detach",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=101,
        command_id="detach-client",
    ).snapshot
    assert snapshot.attached_client_ids == ()
    snapshot = authority.steer(
        "steer-1",
        "Preserve the exact acceptance checks and prefer the smaller patch.",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=102,
        command_id="steer-operation",
    ).snapshot
    snapshot = authority.bind_checkpoint(
        "checkpoint-operation-1",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=103,
        command_id="bind-checkpoint",
    ).snapshot
    snapshot = authority.change_attachment(
        "client-2",
        "attach",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=104,
        command_id="attach-client-2",
    ).snapshot

    reconstructed = _authority(tmp_path).snapshot()
    assert reconstructed == snapshot
    assert reconstructed.attached_client_ids == ("client-2",)
    assert reconstructed.checkpoint_id == "checkpoint-operation-1"
    assert reconstructed.steering[0].instruction_sha256


def test_snapshot_cache_replays_once_then_reads_only_from_verified_head(
    monkeypatch, tmp_path: Path
):
    authority = _authority(tmp_path)
    snapshot = _created(authority)
    snapshot = authority.change_attachment(
        "client-1",
        "detach",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=101,
        command_id="cache-detach-client",
    ).snapshot
    snapshot = authority.steer(
        "cache-steer",
        "Keep the projection cache simple and explicit.",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=102,
        command_id="cache-steer-operation",
    ).snapshot
    snapshot = authority.bind_checkpoint(
        "checkpoint-cache-one",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=103,
        command_id="cache-bind-checkpoint-one",
    ).snapshot

    monkeypatch.setattr(operation_graph_module, "DURABLE_OPERATION_EVENT_PAGE_SIZE", 2)
    restarted = _authority(tmp_path)
    reads = []
    read_stream_page = restarted.event_store.read_stream_page

    def recording_read_stream_page(stream_id, *, after_sequence=0, limit=1_000):
        reads.append((after_sequence, limit))
        return read_stream_page(
            stream_id, after_sequence=after_sequence, limit=limit
        )

    monkeypatch.setattr(
        restarted.event_store, "read_stream_page", recording_read_stream_page
    )

    assert restarted.snapshot() == snapshot
    assert reads == [(0, 2), (2, 2)]
    reads.clear()
    assert restarted.snapshot() == snapshot
    assert reads == [(4, 2)]

    writer = _authority(tmp_path)
    writer_snapshot = writer.snapshot()
    assert writer_snapshot is not None
    updated = writer.bind_checkpoint(
        "checkpoint-cache-two",
        expected_operation_revision=writer_snapshot.revision,
        observed_at_ns=104,
        command_id="cache-bind-checkpoint-two",
    ).snapshot

    reads.clear()
    assert restarted.snapshot() == updated
    assert reads == [(4, 2)]


def test_pause_blocks_admission_and_resume_reuses_same_graph(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    snapshot = _created(authority)
    snapshot = authority.change_status(
        "paused",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=101,
        command_id="pause-operation",
    ).snapshot
    with pytest.raises(DurableOperationGraphConflict, match="active"):
        authority.admit_ready(
            expected_operation_revision=snapshot.revision,
            now_ns=102,
            command_id="admit-paused",
        )
    snapshot = authority.change_status(
        "active",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=103,
        command_id="resume-operation",
    ).snapshot
    result = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=104,
        command_id="admit-resumed",
    )
    assert len(result.admission.admitted) == 1


def test_failed_dependency_is_durably_propagated(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    snapshot = _created(authority)
    snapshot = authority.admit_ready(
        expected_operation_revision=snapshot.revision,
        now_ns=100,
        command_id="admit-inspect",
    ).snapshot
    snapshot = authority.transition_workload(
        "inspect",
        "failed",
        expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1,
        observed_at_ns=101,
        failure_reason="inspection_failed",
        command_id="fail-inspect",
    ).snapshot
    result = authority.propagate_dependency_failures(
        expected_operation_revision=snapshot.revision,
        observed_at_ns=102,
        command_id="propagate-failure",
    )
    assert result is not None
    review = next(
        item for item in result.snapshot.workloads if item.workload_id == "review"
    )
    assert review.state == "failed"
    assert review.failure_reason == "dependency_failed"


def test_create_and_state_commands_are_idempotent_but_conflicts_fail_closed(
    tmp_path: Path,
):
    authority = _authority(tmp_path)
    snapshot = _created(authority)
    replay = _created(authority)
    assert replay.sha256() == snapshot.sha256()
    changed = authority.steer(
        "steer-1",
        "Keep the operation bounded.",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=101,
        command_id="steer-once",
    ).snapshot
    replay_changed = authority.steer(
        "steer-1",
        "Keep the operation bounded.",
        expected_operation_revision=snapshot.revision,
        observed_at_ns=101,
        command_id="steer-once",
    ).snapshot
    assert replay_changed.sha256() == changed.sha256()
    with pytest.raises(DurableOperationGraphConflict, match="revision"):
        authority.steer(
            "steer-2",
            "This uses a stale graph revision.",
            expected_operation_revision=snapshot.revision,
            observed_at_ns=102,
            command_id="steer-stale",
        )


def test_h2_preemption_message_reaches_exact_operation_owner_and_is_acknowledged(
    tmp_path: Path,
):
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    agent_graph = DurableAgentGraphAuthority(
        event_store,
        session=_session(),
        graph_id="agent-graph-1",
        resource_broker=broker,
    )
    root = AgentCapsule(
        1,
        "agent-graph-1",
        "rocko",
        _session(),
        "master_orchestrator",
        "system",
        None,
        "Rocko",
        "Own the operation",
        "active",
        "logical",
        0,
        1_000_000_000,
        1_000_000_000,
        None,
        (),
        (),
        True,
        8,
    )
    snapshot = agent_graph.create_capsule(
        root,
        expected_graph_revision=0,
        command_id="create-root-capsule",
    ).snapshot
    child = AgentCapsule(
        1,
        "agent-graph-1",
        "child-1",
        SessionIdentity(
            1,
            "agent_rocko",
            "build-1",
            "instance-1",
            "child-session",
        ),
        "sub_orchestrator",
        "delegated",
        "rocko",
        "Child",
        "Execute inspection",
        "active",
        "logical",
        0,
        1_100_000_000,
        1_100_000_000,
        None,
        (),
        (),
        True,
        7,
    )
    agent_graph.create_capsule(
        child,
        expected_graph_revision=snapshot.revision,
        command_id="create-child-capsule",
    )
    request = GlobalResourceRequest(
        schema_version=1,
        request_id="request-owned",
        operation_id="operation-1",
        workload_id="owned-workload",
        workload_kind="model",
        owner_instance_id="child-1",
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(200, 200_000, 1, 0, 0, {}),
        submitted_at_ns=2_000_000_000,
        lease_duration_ns=10_000_000_000,
        priority=10,
        preemptible=True,
    )
    graph = GlobalWorkGraph(
        1,
        "owned-work-graph",
        1,
        (GlobalScheduledWork(request, (), 10, ("check-owned",)),),
    )
    operation = DurableOperationGraphAuthority(
        event_store,
        ImmutableHarnessArtifactStore(tmp_path / "artifacts"),
        session=_session(),
        operation_id="operation-1",
        resource_broker=broker,
        agent_graph=agent_graph,
    )
    operation_snapshot = operation.create(
        graph,
        owner_capsule_id="rocko",
        created_at_ns=1_500_000_000,
        command_id="create-owned-operation",
    ).snapshot
    admitted = operation.admit_ready(
        expected_operation_revision=operation_snapshot.revision,
        now_ns=2_000_000_000,
        command_id="admit-owned-workload",
    )
    lease = broker.lease_view(admitted.admission.admitted[0].lease_id)
    assert agent_graph.enqueue_preemption_cancellation(
        lease,
        observed_at_ns=3_000_000_000,
    )
    message_id = f"preempt/{lease.receipt.lease_id}/{lease.receipt.fencing_token}"
    delivered = deliver_operation_control_message(
        agent_graph,
        operation,
        owner_capsule_id="child-1",
        message_id=message_id,
        observed_at_ns=4_000_000_000,
    )
    assert delivered.status == "acknowledged"
    assert next(
        item.state
        for item in operation.snapshot().workloads
        if item.workload_id == "owned-workload"
    ) == "cancel_requested"
    mailbox = next(
        item
        for item in agent_graph.snapshot().mailboxes
        if item.owner_agent_id == "child-1"
    )
    assert mailbox.messages[0].state == "acknowledged"
    replay = deliver_operation_control_message(
        agent_graph,
        operation,
        owner_capsule_id="child-1",
        message_id=message_id,
        observed_at_ns=5_000_000_000,
    )
    assert replay.status == "acknowledged"


def test_durable_operation_snapshot_matches_strict_published_schema(tmp_path: Path):
    snapshot = _created(_authority(tmp_path))
    root = Path(__file__).resolve().parents[2]
    schema_path = root / "contracts/product/durable-operation-graph.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    resources = {}
    for path in (
        root / "contracts/product/global-resource-broker.schema.json",
        root / "contracts/product/global-work-scheduler.schema.json",
    ):
        value = json.loads(path.read_text(encoding="utf-8"))
        resource = Resource.from_contents(value, default_specification=DRAFT202012)
        resources[value["$id"]] = resource
        resources[path.name] = resource
    validator = Draft202012Validator(
        schema,
        registry=Registry().with_resources(resources.items()),
    )
    validator.validate(snapshot.as_dict())
    assert snapshot.from_json(snapshot.to_json()) == snapshot
    malformed = snapshot.as_dict()
    malformed["unknown"] = True
    assert list(validator.iter_errors(malformed))
