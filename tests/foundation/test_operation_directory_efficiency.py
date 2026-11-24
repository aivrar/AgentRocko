"""Operation discovery skips foreign replay while keeping owned summaries authoritative."""

from dataclasses import replace
import threading

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority, DurableOperationGraphError
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStoreIntegrityError
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

from .test_durable_operation_graph import _graph
from .test_orchestrator_fabric import _capacity_fabric


def _fixture(tmp_path):
    fabric, _ = _capacity_fabric(tmp_path)
    session = next(item.session for item in fabric.agent_graph.snapshot().capsules if item.capsule_id == "rocko")

    def authority(operation_id):
        return DurableOperationGraphAuthority(fabric.event_store, fabric.artifact_store,
                                             session=session, operation_id=operation_id)

    def append(graph, kind, payload, key):
        return fabric.event_store.append_command(
            command_id=key, command={"kind": kind, "payload": payload}, stream_id=graph.stream_id,
            stream_kind="operation", session=session, operation_id=graph.operation_id,
            correlation_id=key, events=(HarnessEventSpec(kind, payload),))

    def create(operation_id, owner="rocko", time_ns=100):
        graph = _graph()
        graph = replace(graph, graph_id="graph-" + operation_id,
                        items=tuple(replace(item, request=replace(item.request, operation_id=operation_id))
                                    for item in graph.items))
        result = authority(operation_id)
        result.create(graph, owner_capsule_id=owner, created_at_ns=time_ns,
                      attached_client_ids=(), command_id="create-" + operation_id)
        append(result, "orchestrator.operation.plan_bound", {"operation_id": operation_id}, "plan-" + operation_id)
        return result

    return fabric, authority, append, create


def test_foreign_histories_are_not_replayed_and_master_resolution_is_constant(tmp_path, monkeypatch):
    fabric, _authority, append, create = _fixture(tmp_path)
    mine = create("mine")
    newer = create("mine-newer", time_ns=200)
    foreign = [create("foreign-" + str(index), "other-owner") for index in range(3)]
    mine.change_status("paused", expected_operation_revision=1, observed_at_ns=300, command_id="pause-mine")
    # Foreign history can be large or have an invalid later state; omitting it
    # asserts only immutable ownership, never that its complete graph is valid.
    for graph in foreign:
        append(graph, "operation_graph.status_changed", {"not": "a valid transition"}, "bad-later-" + graph.operation_id)
    replayed, snapshots = [], []
    original_read = fabric.event_store.read_stream_page
    original_snapshot = fabric.agent_graph.snapshot

    def read(stream_id, **kwargs):
        if stream_id.startswith("operation/"):
            replayed.append(stream_id)
        return original_read(stream_id, **kwargs)

    def snapshot():
        snapshots.append(True)
        return original_snapshot()

    monkeypatch.setattr(fabric.event_store, "read_stream_page", read)
    monkeypatch.setattr(fabric.agent_graph, "snapshot", snapshot)
    result = fabric.list_capsule_operations(capsule_id="rocko", principal_id="user")
    assert result["scanned_count"] == 5
    assert result["operations"] == [
        {"operation_id": "mine-newer", "status": "active", "created_at_ns": 200, "workload_count": 2},
        {"operation_id": "mine", "status": "paused", "created_at_ns": 100, "workload_count": 2},
    ]
    assert sorted(replayed) == sorted((mine.stream_id, newer.stream_id))
    assert len(snapshots) == 3  # Initial permission, one master resolution, final permission.


def test_permission_revocation_during_replay_discards_summaries(tmp_path, monkeypatch):
    fabric, _authority, _append, create = _fixture(tmp_path)
    mine = create("mine")
    granted = {"value": True}
    monkeypatch.setattr(fabric, "capsule_permission_allowed", lambda **kwargs: granted["value"])
    original = fabric.event_store.read_stream_page

    def read(stream_id, **kwargs):
        result = original(stream_id, **kwargs)
        if stream_id == mine.stream_id:
            granted["value"] = False
        return result

    monkeypatch.setattr(fabric.event_store, "read_stream_page", read)
    with pytest.raises(PermissionError):
        fabric.list_capsule_operations(capsule_id="rocko", principal_id="user")


@pytest.mark.parametrize("damage", ["missing", "duplicate", "operation", "schema", "owner", "revision"])
def test_invalid_foreign_creation_is_not_silently_filtered(tmp_path, damage):
    fabric, authority, append, create = _fixture(tmp_path)
    template = create("template", "other-owner")
    payload = dict(fabric.event_store.read_stream_events_by_type(
        template.stream_id, "operation_graph.created", limit=1)[0].payload)
    broken = authority("broken")
    payload["operation_id"] = "broken"
    if damage == "operation":
        payload["operation_id"] = "different"
    if damage == "schema":
        payload["schema_version"] = 99
    if damage == "owner":
        payload["owner_capsule_id"] = "invalid owner"
    if damage == "revision":
        payload["expected_operation_revision"] = 2
    if damage != "missing":
        append(broken, "operation_graph.created", payload, "broken-create")
    if damage == "duplicate":
        append(broken, "operation_graph.created", payload, "broken-create-twice")
    append(broken, "orchestrator.operation.plan_bound", {"operation_id": "broken"}, "broken-plan")
    with pytest.raises(DurableOperationGraphError):
        fabric.list_capsule_operations(capsule_id="rocko", principal_id="user")


def test_foreign_owner_is_taken_from_verified_event_not_unchecked_payload(tmp_path):
    fabric, _authority, _append, create = _fixture(tmp_path)
    graph = create("tampered", "other-owner")
    with fabric.event_store._connect() as connection:
        connection.execute("UPDATE harness_events SET payload_json=? WHERE stream_id=? AND event_type=?",
                           (b'{"owner_capsule_id":"hidden"}', graph.stream_id, "operation_graph.created"))
    with pytest.raises(HarnessEventStoreIntegrityError):
        fabric.list_capsule_operations(capsule_id="rocko", principal_id="user")


def test_owned_bad_state_still_fails_full_reconstruction(tmp_path):
    fabric, _authority, append, create = _fixture(tmp_path)
    graph = create("mine")
    append(graph, "operation_graph.status_changed", {"not": "valid"}, "bad-own-state")
    with pytest.raises(DurableOperationGraphError):
        fabric.list_capsule_operations(capsule_id="rocko", principal_id="user")


def test_request_cancelled_between_rows_stops_read_and_returns_no_partial_page(tmp_path, monkeypatch):
    fabric, _authority, _append, create = _fixture(tmp_path)
    create("one")
    create("two")
    cancel = threading.Event()
    original = fabric.event_store.read_stream_events_by_type
    reads = []

    def read(stream_id, event_type, **kwargs):
        result = original(stream_id, event_type, **kwargs)
        if event_type == "operation_graph.created":
            reads.append(stream_id)
            cancel.set()
        return result

    monkeypatch.setattr(fabric.event_store, "read_stream_events_by_type", read)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext("cancel-directory", ApplicationPrincipal.internal("user", ("orchestrators:read",)),
                                        cancel_event=cancel)
    result = registry.invoke("orchestrators.read", context, {"action": "operations", "capsule_id": "rocko"})
    assert result.status == 408 and result.result is None
    assert len(reads) == 1
