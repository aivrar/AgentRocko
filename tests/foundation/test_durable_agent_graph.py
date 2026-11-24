from __future__ import annotations

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

import agent_rocko.durable_agent_graph as agent_graph_module
from agent_rocko.agent_graph_contracts import (
    AGENT_GRAPH_SCHEMA_VERSION,
    AgentCapsule,
    AgentGoal,
    AgentSchedule,
    AgentTeam,
    AgentVisibilityGrant,
)
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import (
    DurableAgentGraphAuthority,
    DurableAgentGraphConflict,
    DurableAgentGraphIntegrityError,
    SYSTEM_RESOURCE_BROKER_AGENT_ID,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]


def _session(name: str) -> SessionIdentity:
    return SessionIdentity(1, "agent_rocko", "build-1", "instance-1", name)


def _capsule(
    capsule_id: str,
    *,
    parent: str | None,
    kind: str,
    depth: int,
    created_at_ns: int,
    model_route_ref: str | None = None,
) -> AgentCapsule:
    return AgentCapsule(
        schema_version=AGENT_GRAPH_SCHEMA_VERSION,
        graph_id="graph-1",
        capsule_id=capsule_id,
        session=_session(f"session-{capsule_id}"),
        capsule_kind=kind,
        origin="system" if parent is None else "delegated",
        parent_capsule_id=parent,
        name=capsule_id,
        objective=f"Objective for {capsule_id}",
        status="active",
        isolation_level="logical",
        revision=0,
        created_at_ns=created_at_ns,
        updated_at_ns=created_at_ns,
        checkpoint_id=None,
        project_ids=("project-1",),
        capability_ids=("repository.inspect",),
        can_create_children=depth > 0,
        max_descendant_depth=depth,
        model_route_ref=model_route_ref,
    )


def _authority(tmp_path: Path, broker: GlobalResourceBroker | None = None):
    return DurableAgentGraphAuthority(
        HarnessEventStore(tmp_path / "harness.sqlite3"),
        session=_session("root-session"),
        graph_id="graph-1",
        resource_broker=broker,
    )


def _root_and_child(authority: DurableAgentGraphAuthority):
    first = authority.create_capsule(
        _capsule(
            "rocko",
            parent=None,
            kind="master_orchestrator",
            depth=8,
            created_at_ns=1_000_000_000,
        ),
        expected_graph_revision=0,
        command_id="create-rocko",
    )
    return authority.create_capsule(
        _capsule(
            "child-1",
            parent="rocko",
            kind="sub_orchestrator",
            depth=7,
            created_at_ns=2_000_000_000,
        ),
        expected_graph_revision=first.snapshot.revision,
        command_id="create-child",
    )


def _budget() -> ResourceBudget:
    return ResourceBudget(
        ResourceVector(1_000, 1_000_000, 10, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
        ResourceVector(100, 100_000, 1, 0, 0, {}),
    )


def _request(
    *, request_id: str, workload_id: str, owner: str, priority: int
) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=request_id,
        operation_id="operation-1",
        workload_id=workload_id,
        workload_kind="model",
        owner_instance_id=owner,
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(600, 600_000, 1, 0, 0, {}),
        submitted_at_ns=10_000_000_000,
        lease_duration_ns=10_000_000_000,
        priority=priority,
        preemptible=True,
    )


def test_capsule_graph_is_event_backed_idempotent_and_restartable(tmp_path: Path):
    authority = _authority(tmp_path)
    result = _root_and_child(authority)
    assert result.snapshot.revision == 2
    assert [item.capsule_id for item in result.snapshot.capsules] == [
        "child-1",
        "rocko",
    ]
    assert [item.owner_agent_id for item in result.snapshot.mailboxes] == [
        "child-1",
        "rocko",
    ]

    replay = authority.create_capsule(
        _capsule(
            "child-1",
            parent="rocko",
            kind="sub_orchestrator",
            depth=7,
            created_at_ns=2_000_000_000,
        ),
        expected_graph_revision=1,
        command_id="create-child",
    )
    assert replay.snapshot.sha256() == result.snapshot.sha256()

    reconstructed = _authority(tmp_path).snapshot()
    assert reconstructed == result.snapshot
    assert reconstructed.last_event_hash is not None

    with pytest.raises(DurableAgentGraphConflict, match="revision"):
        authority.create_capsule(
            _capsule(
                "child-2",
                parent="rocko",
                kind="worker",
                depth=0,
                created_at_ns=3_000_000_000,
            ),
            expected_graph_revision=1,
            command_id="stale-child",
        )


def test_snapshot_cache_replays_once_then_applies_only_new_agent_events(
    monkeypatch, tmp_path: Path
):
    writer = _authority(tmp_path)
    expected = _root_and_child(writer).snapshot
    monkeypatch.setattr(agent_graph_module, "AGENT_GRAPH_EVENT_PAGE_SIZE", 1)
    reader = _authority(tmp_path)
    reads = []
    read_stream_page = reader.event_store.read_stream_page

    def recording_read_stream_page(stream_id, *, after_sequence=0, limit=1_000):
        reads.append((after_sequence, limit))
        return read_stream_page(
            stream_id, after_sequence=after_sequence, limit=limit
        )

    monkeypatch.setattr(
        reader.event_store, "read_stream_page", recording_read_stream_page
    )

    assert reader.snapshot() == expected
    assert reads == [(0, 1), (1, 1)]
    reads.clear()
    assert reader.snapshot() == expected
    assert reads == [(2, 1)]

    updated = writer.create_capsule(
        _capsule(
            "worker-2",
            parent="rocko",
            kind="worker",
            depth=0,
            created_at_ns=3_000_000_000,
        ),
        expected_graph_revision=expected.revision,
        command_id="create-worker-2",
    ).snapshot
    reads.clear()
    assert reader.snapshot() == updated
    assert reads == [(2, 1)]


def test_cache_tracks_external_non_agent_events_and_next_commit_stays_correct(
    monkeypatch, tmp_path: Path
):
    writer = _authority(tmp_path)
    root = writer.create_capsule(
        _capsule(
            "rocko",
            parent=None,
            kind="master_orchestrator",
            depth=8,
            created_at_ns=1_000_000_000,
        ),
        expected_graph_revision=0,
        command_id="external-create-rocko",
    ).snapshot
    reader = _authority(tmp_path)
    assert reader.snapshot() == root
    reads = []
    read_stream_page = reader.event_store.read_stream_page

    def recording_read_stream_page(stream_id, *, after_sequence=0, limit=1_000):
        reads.append(after_sequence)
        return read_stream_page(
            stream_id, after_sequence=after_sequence, limit=limit
        )

    monkeypatch.setattr(
        reader.event_store, "read_stream_page", recording_read_stream_page
    )
    with writer.event_store.acquire_execution_lease(writer.stream_id):
        writer.event_store.append_command(
            command_id="external-diagnostic-command",
            command={"kind": "external_diagnostic"},
            stream_id=writer.stream_id,
            stream_kind="session",
            session=writer.session,
            operation_id=None,
            correlation_id="external-diagnostic-correlation",
            events=(
                HarnessEventSpec(
                    "diagnostic.recorded", {"kind": "external_diagnostic"}
                ),
            ),
        )

    assert reader.snapshot() == root
    assert reads == [1]
    assert reader._cached_stream_sequence == 2

    child = writer.create_capsule(
        _capsule(
            "child-after-external",
            parent="rocko",
            kind="worker",
            depth=0,
            created_at_ns=2_000_000_000,
        ),
        expected_graph_revision=root.revision,
        command_id="create-child-after-external",
    ).snapshot
    reads.clear()
    assert reader.snapshot() == child
    assert reads == [2]


def test_concurrent_snapshot_reads_share_one_full_replay(monkeypatch, tmp_path: Path):
    expected = _root_and_child(_authority(tmp_path)).snapshot
    monkeypatch.setattr(agent_graph_module, "AGENT_GRAPH_EVENT_PAGE_SIZE", 1)
    reader = _authority(tmp_path)
    reads = []
    reads_lock = threading.Lock()
    read_stream_page = reader.event_store.read_stream_page

    def recording_read_stream_page(stream_id, *, after_sequence=0, limit=1_000):
        with reads_lock:
            reads.append(after_sequence)
        return read_stream_page(
            stream_id, after_sequence=after_sequence, limit=limit
        )

    monkeypatch.setattr(
        reader.event_store, "read_stream_page", recording_read_stream_page
    )
    start = threading.Barrier(4)

    def read_snapshot():
        start.wait()
        return reader.snapshot()

    with ThreadPoolExecutor(max_workers=4) as executor:
        snapshots = tuple(executor.submit(read_snapshot) for _ in range(4))
        observed = tuple(future.result() for future in snapshots)

    assert observed == (expected,) * 4
    assert sorted(reads) == [0, 1, 2, 2, 2]


def test_cached_and_restarted_snapshots_fail_closed_on_anchor_corruption(tmp_path: Path):
    expected = _root_and_child(_authority(tmp_path)).snapshot
    reader = _authority(tmp_path)
    assert reader.snapshot() == expected
    database = tmp_path / "harness.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE harness_events SET event_hash=? "
            "WHERE stream_id=? AND sequence=?",
            ("0" * 64, reader.stream_id, 2),
        )

    with pytest.raises(DurableAgentGraphIntegrityError):
        reader.snapshot()
    with pytest.raises(DurableAgentGraphIntegrityError):
        _authority(tmp_path).snapshot()


def test_child_authority_narrows_and_private_message_fails_closed(tmp_path: Path):
    authority = _authority(tmp_path)
    snapshot = _root_and_child(authority).snapshot
    with pytest.raises(DurableAgentGraphConflict, match="narrower"):
        authority.create_capsule(
            _capsule(
                "grandchild",
                parent="child-1",
                kind="worker",
                depth=7,
                created_at_ns=3_000_000_000,
            ),
            expected_graph_revision=snapshot.revision,
            command_id="broad-child",
        )

    mailbox = next(
        item for item in snapshot.mailboxes if item.owner_agent_id == "child-1"
    )
    with pytest.raises(DurableAgentGraphConflict, match="message authority"):
        authority.enqueue_message(
            expected_graph_revision=snapshot.revision,
            expected_mailbox_revision=mailbox.revision,
            message_id="message-denied",
            sender_agent_id="rocko",
            recipient_agent_id="child-1",
            message_type="status",
            visibility="private",
            created_at_ns=3_000_000_000,
            deadline_at_ns=None,
            payload={"status": "hello"},
            command_id="message-denied-command",
        )


def test_explicit_visibility_grant_allows_message_and_revocation_stops_it(
    tmp_path: Path,
):
    authority = _authority(tmp_path)
    snapshot = _root_and_child(authority).snapshot
    grant = AgentVisibilityGrant(
        schema_version=1,
        graph_id="graph-1",
        grant_id="grant-child-to-rocko",
        subject_capsule_id="child-1",
        grantee_kind="capsule",
        grantee_id="rocko",
        scope_kind="capsule",
        scope_id="child-1",
        permissions=("discover", "send_messages"),
        created_at_ns=3_000_000_000,
        expires_at_ns=None,
        revoked_at_ns=None,
        revision=0,
    )
    snapshot = authority.create_visibility_grant(
        grant,
        expected_graph_revision=snapshot.revision,
        command_id="grant-create",
    ).snapshot
    mailbox = next(
        item for item in snapshot.mailboxes if item.owner_agent_id == "child-1"
    )
    snapshot = authority.enqueue_message(
        expected_graph_revision=snapshot.revision,
        expected_mailbox_revision=mailbox.revision,
        message_id="message-1",
        sender_agent_id="rocko",
        recipient_agent_id="child-1",
        message_type="status",
        visibility="summary",
        created_at_ns=4_000_000_000,
        deadline_at_ns=8_000_000_000,
        payload={"status": "bounded update"},
        command_id="message-1-command",
    ).snapshot
    mailbox = next(
        item for item in snapshot.mailboxes if item.owner_agent_id == "child-1"
    )
    assert mailbox.messages[0].payload == {"status": "bounded update"}

    snapshot = authority.revoke_visibility_grant(
        grant.grant_id,
        expected_graph_revision=snapshot.revision,
        expected_grant_revision=0,
        revoked_at_ns=5_000_000_000,
        command_id="grant-revoke",
    ).snapshot
    mailbox = next(
        item for item in snapshot.mailboxes if item.owner_agent_id == "child-1"
    )
    with pytest.raises(DurableAgentGraphConflict, match="message authority"):
        authority.enqueue_message(
            expected_graph_revision=snapshot.revision,
            expected_mailbox_revision=mailbox.revision,
            message_id="message-2",
            sender_agent_id="rocko",
            recipient_agent_id="child-1",
            message_type="status",
            visibility="summary",
            created_at_ns=6_000_000_000,
            deadline_at_ns=None,
            payload={"status": "must fail"},
            command_id="message-2-command",
        )


def test_team_goal_and_schedule_survive_restart(tmp_path: Path):
    authority = _authority(tmp_path)
    snapshot = _root_and_child(authority).snapshot
    snapshot = authority.create_team(
        AgentTeam(
            1,
            "graph-1",
            "team-1",
            "Repository team",
            "rocko",
            ("rocko", "child-1"),
            ("project-1",),
            0,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="team-create",
    ).snapshot
    snapshot = authority.create_goal(
        AgentGoal(
            1,
            "graph-1",
            "goal-1",
            "child-1",
            None,
            "Complete the bounded repository objective",
            "planned",
            ("check-tests", "check-review"),
            3_000_000_000,
            50_000_000_000,
            0,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="goal-create",
    ).snapshot
    snapshot = authority.transition_goal(
        "goal-1",
        "active",
        expected_graph_revision=snapshot.revision,
        expected_goal_revision=0,
        command_id="goal-active",
    ).snapshot
    snapshot = authority.create_schedule(
        AgentSchedule(
            1,
            "graph-1",
            "schedule-1",
            "child-1",
            "goal-1",
            "interval",
            5_000_000_000,
            10_000_000_000,
            True,
            0,
        ),
        expected_graph_revision=snapshot.revision,
        command_id="schedule-create",
    ).snapshot
    snapshot = authority.advance_schedule(
        "schedule-1",
        expected_graph_revision=snapshot.revision,
        expected_schedule_revision=0,
        observed_at_ns=21_000_000_000,
        command_id="schedule-advance",
    ).snapshot
    schedule = snapshot.schedules[0]
    assert schedule.next_due_at_ns == 25_000_000_000
    team = replace(snapshot.teams[0], name="Updated repository team", revision=1)
    snapshot = authority.update_team(
        team,
        expected_graph_revision=snapshot.revision,
        expected_team_revision=0,
        command_id="team-update",
    ).snapshot
    goal = replace(
        snapshot.goals[0],
        objective="Complete and independently verify the repository objective",
        deadline_at_ns=60_000_000_000,
        revision=2,
    )
    snapshot = authority.update_goal(
        goal,
        expected_graph_revision=snapshot.revision,
        expected_goal_revision=1,
        command_id="goal-update",
    ).snapshot
    schedule = replace(
        snapshot.schedules[0],
        interval_ns=10_000_000_000,
        enabled=False,
        revision=2,
    )
    snapshot = authority.update_schedule(
        schedule,
        expected_graph_revision=snapshot.revision,
        expected_schedule_revision=1,
        command_id="schedule-disable",
    ).snapshot
    assert snapshot.teams[0].name == "Updated repository team"
    assert snapshot.goals[0].deadline_at_ns == 60_000_000_000
    assert not snapshot.schedules[0].enabled
    assert _authority(tmp_path).snapshot().sha256() == snapshot.sha256()


def test_passivation_requires_checkpoint_and_no_active_resource_lease(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    snapshot = _root_and_child(authority).snapshot
    request = _request(
        request_id="lease-request",
        workload_id="lease-workload",
        owner="child-1",
        priority=10,
    )
    outcome = broker.admit(request, now_ns=request.submitted_at_ns)
    assert outcome.receipt is not None
    with pytest.raises(DurableAgentGraphConflict, match="active global"):
        authority.transition_capsule(
            "child-1",
            "passivated",
            expected_graph_revision=snapshot.revision,
            expected_capsule_revision=0,
            observed_at_ns=12_000_000_000,
            checkpoint_id="checkpoint-1",
            command_id="passivate-blocked",
        )
    broker.release(
        lease_id=outcome.receipt.lease_id,
        fencing_token=outcome.receipt.fencing_token,
        owner_instance_id="child-1",
        operation_id="operation-1",
        now_ns=13_000_000_000,
        reason="completed",
    )
    snapshot = authority.transition_capsule(
        "child-1",
        "passivated",
        expected_graph_revision=snapshot.revision,
        expected_capsule_revision=0,
        observed_at_ns=14_000_000_000,
        checkpoint_id="checkpoint-1",
        command_id="passivate-ok",
    ).snapshot
    child = next(item for item in snapshot.capsules if item.capsule_id == "child-1")
    assert child.status == "passivated"
    snapshot = authority.transition_capsule(
        "child-1",
        "active",
        expected_graph_revision=snapshot.revision,
        expected_capsule_revision=1,
        observed_at_ns=15_000_000_000,
        checkpoint_id="checkpoint-1",
        command_id="wake-child",
    ).snapshot
    assert next(
        item.status for item in snapshot.capsules if item.capsule_id == "child-1"
    ) == "active"


def test_h2_preemption_cancellation_is_durable_exact_and_idempotent(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    _root_and_child(authority)
    request = _request(
        request_id="low-request",
        workload_id="low-workload",
        owner="child-1",
        priority=10,
    )
    admitted = broker.admit(request, now_ns=request.submitted_at_ns)
    assert admitted.receipt is not None
    lease = broker.lease_view(admitted.receipt.lease_id)
    assert authority.enqueue_preemption_cancellation(
        lease,
        observed_at_ns=11_000_000_000,
    )
    assert authority.enqueue_preemption_cancellation(
        lease,
        observed_at_ns=11_000_000_000,
    )
    snapshot = _authority(tmp_path, broker).snapshot()
    mailbox = next(
        item for item in snapshot.mailboxes if item.owner_agent_id == "child-1"
    )
    assert len(mailbox.messages) == 1
    message = mailbox.messages[0]
    assert message.sender_agent_id == SYSTEM_RESOURCE_BROKER_AGENT_ID
    assert message.payload == {
        "action": "cancel_lease",
        "fencing_token": admitted.receipt.fencing_token,
        "lease_id": admitted.receipt.lease_id,
        "operation_id": "operation-1",
        "workload_id": "low-workload",
    }


def test_agent_graph_snapshot_matches_strict_published_schema(tmp_path: Path):
    authority = _authority(tmp_path)
    snapshot = _root_and_child(authority).snapshot
    schema_path = ROOT / "contracts/product/agent-graph.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    resources = {}
    for path in (
        ROOT / "contracts/spine/session-identity.schema.json",
        ROOT / "contracts/spine/agent-mailbox-message.schema.json",
        ROOT / "contracts/spine/agent-mailbox-snapshot.schema.json",
    ):
        value = json.loads(path.read_text(encoding="utf-8"))
        resources[value["$id"]] = Resource.from_contents(
            value, default_specification=DRAFT202012
        )
        resources[path.name] = Resource.from_contents(
            value, default_specification=DRAFT202012
        )
        resources[f"../spine/{path.name}"] = Resource.from_contents(
            value, default_specification=DRAFT202012
        )
    validator = Draft202012Validator(
        schema,
        registry=Registry().with_resources(resources.items()),
    )
    validator.validate(snapshot.as_dict())
    assert snapshot.from_json(snapshot.to_json()) == snapshot

    malformed = snapshot.as_dict()
    malformed["unknown"] = True
    assert list(validator.iter_errors(malformed))


def test_capsule_model_route_ref_round_trips_and_legacy_snapshot_is_readable(
    tmp_path: Path,
):
    authority = _authority(tmp_path)
    snapshot = _root_and_child(authority).snapshot
    bound = replace(
        next(item for item in snapshot.capsules if item.capsule_id == "child-1"),
        model_route_ref="model-route:worker",
    )

    assert AgentCapsule.from_dict(bound.as_dict()) == bound
    legacy = bound.as_dict()
    del legacy["model_route_ref"]
    assert AgentCapsule.from_dict(legacy).model_route_ref is None

    schema = json.loads(
        (ROOT / "contracts/product/agent-graph.schema.json").read_text(
            encoding="utf-8"
        )
    )
    capsule_schema = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": "#/$defs/capsule",
    }
    session_schema = json.loads(
        (ROOT / "contracts/spine/session-identity.schema.json").read_text(
            encoding="utf-8"
        )
    )
    session_resource = Resource.from_contents(
        session_schema,
        default_specification=DRAFT202012,
    )
    registry = Registry().with_resources(
        (
            (session_schema["$id"], session_resource),
            ("session-identity.schema.json", session_resource),
            ("../spine/session-identity.schema.json", session_resource),
        )
    )
    validator = Draft202012Validator(capsule_schema, registry=registry)
    validator.validate(bound.as_dict())
    validator.validate(legacy)


def test_h2_preemption_conflict_reads_the_mailbox_after_the_failed_write(tmp_path: Path, monkeypatch):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    authority = _authority(tmp_path, broker)
    _root_and_child(authority)
    request = _request(
        request_id="late-request",
        workload_id="late-workload",
        owner="child-1",
        priority=10,
    )
    admitted = broker.admit(request, now_ns=request.submitted_at_ns)
    assert admitted.receipt is not None
    lease = broker.lease_view(admitted.receipt.lease_id)
    original = authority.enqueue_message

    def lands_then_conflicts(**kwargs):
        original(**kwargs)
        raise DurableAgentGraphConflict("graph revision changed")

    monkeypatch.setattr(authority, "enqueue_message", lands_then_conflicts)
    assert authority.enqueue_preemption_cancellation(lease, observed_at_ns=11_000_000_000)
