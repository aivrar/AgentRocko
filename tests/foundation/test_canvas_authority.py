from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import agent_rocko.canvas_authority as canvas_authority_module
from agent_rocko.canvas_authority import (
    CanvasAuthority,
    CanvasConflict,
    CanvasError,
)
from agent_rocko.product_artifacts import ProductArtifactConflict, ProductArtifactStore


def _node(node_id: str, *, kind: str = "note", reference_id: str | None = None):
    return {
        "schema_version": 1,
        "node_id": node_id,
        "node_kind": kind,
        "reference_id": reference_id,
        "reference_revision": None,
        "label": node_id,
        "annotation": "bounded annotation",
        "x": 1,
        "y": 2,
        "width": 100,
        "height": 80,
        "z_index": 0,
        "provenance_labels": ["agent-rocko"],
        "permission_labels": ["owner"],
    }


def test_canvas_is_durable_cas_checked_idempotent_and_resumable(tmp_path):
    database = tmp_path / "canvas.sqlite3"
    authority = CanvasAuthority(database)
    created = authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        operation_id="operation-1",
        project_id="project-1",
        name="Research canvas",
        command_id="command-create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
        now_ns=1,
    )

    changed = authority.apply(
        "canvas-1",
        expected_revision=created.revision,
        expected_change_token=created.change_token,
        command_id="command-change",
        principal_id="capsule-1",
        upsert_nodes=(_node("node-1"), _node("node-2")),
        upsert_edges=(
            {
                "schema_version": 1,
                "edge_id": "edge-1",
                "source_node_id": "node-1",
                "target_node_id": "node-2",
                "label": "supports",
                "directed": True,
            },
        ),
        upsert_groups=(
            {
                "schema_version": 1,
                "group_id": "group-1",
                "label": "Evidence",
                "node_ids": ["node-2", "node-1"],
                "collapsed": False,
            },
        ),
        viewport={"x": 9, "y": 8, "zoom": 1.5},
        now_ns=2,
    )
    replay = authority.apply(
        "canvas-1",
        expected_revision=created.revision,
        expected_change_token=created.change_token,
        command_id="command-change",
        principal_id="capsule-1",
        upsert_nodes=(_node("node-1"), _node("node-2")),
        upsert_edges=(
            {
                "schema_version": 1,
                "edge_id": "edge-1",
                "source_node_id": "node-1",
                "target_node_id": "node-2",
                "label": "supports",
                "directed": True,
            },
        ),
        upsert_groups=(
            {
                "schema_version": 1,
                "group_id": "group-1",
                "label": "Evidence",
                "node_ids": ["node-2", "node-1"],
                "collapsed": False,
            },
        ),
        viewport={"x": 9, "y": 8, "zoom": 1.5},
        now_ns=999,
    )

    assert changed.revision == 2
    assert replay.replayed is True
    assert replay.change_token == changed.change_token
    snapshot = authority.read("canvas-1", principal_id="capsule-1")
    assert snapshot.operation_id == "operation-1"
    assert snapshot.project_id == "project-1"
    assert tuple(item.node_id for item in snapshot.nodes) == ("node-1", "node-2")
    assert snapshot.groups[0].node_ids == ("node-1", "node-2")
    assert snapshot.viewport.zoom == 1.5

    with pytest.raises(CanvasConflict, match="stale"):
        authority.apply(
            "canvas-1",
            expected_revision=1,
            expected_change_token=created.change_token,
            command_id="stale-command",
            principal_id="capsule-1",
            viewport={"x": 0, "y": 0, "zoom": 1},
        )
    with pytest.raises(PermissionError):
        authority.read("canvas-1", principal_id="another-capsule")

    page = authority.events(
        "canvas-1",
        principal_id="capsule-1",
        after_revision=0,
        expected_generation=authority.generation,
    )
    assert tuple(item.revision for item in page.events) == (1, 2)
    restarted = CanvasAuthority(database)
    assert restarted.generation != authority.generation
    resync = restarted.events(
        "canvas-1",
        principal_id="capsule-1",
        after_revision=2,
        expected_generation=authority.generation,
    )
    assert resync.resync_required is True
    assert resync.events == ()


def test_canvas_lifecycle_directory_and_authorization_hook(tmp_path):
    calls: list[tuple[str, str, str, str, str | None, str | None]] = []

    def authorize(principal, permission, owner, session, operation, project):
        calls.append((principal, permission, owner, session, operation, project))
        return principal == "granted-principal"

    authority = CanvasAuthority(
        tmp_path / "canvas.sqlite3", authorization_hook=authorize
    )
    receipt = authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Canvas",
        command_id="create",
        principal_id="granted-principal",
        canvas_id="canvas-1",
        now_ns=1,
    )
    page = authority.directory_page(
        "capsule-1", principal_id="granted-principal", session_id="session-1"
    )
    assert tuple(item.canvas_id for item in page.summaries) == ("canvas-1",)
    archived = authority.transition_lifecycle(
        "canvas-1",
        lifecycle="archived",
        expected_revision=receipt.revision,
        expected_change_token=receipt.change_token,
        command_id="archive",
        principal_id="granted-principal",
        now_ns=2,
    )
    with pytest.raises(CanvasConflict, match="active"):
        authority.apply(
            "canvas-1",
            expected_revision=archived.revision,
            expected_change_token=archived.change_token,
            command_id="change-archived",
            principal_id="granted-principal",
            upsert_nodes=(_node("node-1"),),
        )
    deleted = authority.transition_lifecycle(
        "canvas-1",
        lifecycle="deleted",
        expected_revision=archived.revision,
        expected_change_token=archived.change_token,
        command_id="delete",
        principal_id="granted-principal",
        confirmation="delete:canvas-1",
        now_ns=3,
    )
    assert deleted.lifecycle == "deleted"
    assert authority.read("canvas-1", principal_id="granted-principal").nodes == ()
    assert calls[0][1] == "publish_content"
    assert {call[1] for call in calls} >= {"read_content", "control_lifecycle"}


def test_canvas_directory_authorizes_every_returned_scope(tmp_path):
    def authorize(_principal, _permission, _owner, session, _operation, _project):
        return session == "session-allowed"

    authority = CanvasAuthority(
        tmp_path / "canvas.sqlite3", authorization_hook=authorize
    )
    authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-allowed",
        name="allowed",
        command_id="create-allowed",
        principal_id="principal",
        canvas_id="canvas-allowed",
        now_ns=1,
    )
    # Insert the second scope through an authority whose policy permits creation,
    # then reopen with the per-session read policy under test.
    permissive = CanvasAuthority(
        authority.database_path, authorization_hook=lambda *_args: True
    )
    permissive.create(
        owner_capsule_id="capsule-1",
        session_id="session-denied",
        name="denied",
        command_id="create-denied",
        principal_id="principal",
        canvas_id="canvas-denied",
        now_ns=2,
    )

    allowed = authority.directory_page(
        "capsule-1",
        principal_id="principal",
        session_id="session-allowed",
    )
    assert tuple(item.canvas_id for item in allowed.summaries) == ("canvas-allowed",)
    with pytest.raises(PermissionError):
        authority.directory_page("capsule-1", principal_id="principal")


def test_canvas_rejects_malformed_existing_v1_schema(tmp_path):
    database = tmp_path / "canvas.sqlite3"
    CanvasAuthority(database)
    with sqlite3.connect(database) as connection:
        connection.execute("DROP INDEX canvases_owner_page")

    with pytest.raises(CanvasError, match="index shape"):
        CanvasAuthority(database)


def test_node_removal_reports_implicit_edge_and_group_changes(tmp_path):
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    created = authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Canvas",
        command_id="create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
        now_ns=1,
    )
    populated = authority.apply(
        "canvas-1",
        expected_revision=created.revision,
        expected_change_token=created.change_token,
        command_id="populate",
        principal_id="capsule-1",
        upsert_nodes=(_node("node-1"), _node("node-2")),
        upsert_edges=(
            {
                "schema_version": 1,
                "edge_id": "edge-1",
                "source_node_id": "node-1",
                "target_node_id": "node-2",
                "label": "edge",
                "directed": False,
            },
        ),
        upsert_groups=(
            {
                "schema_version": 1,
                "group_id": "group-1",
                "label": "group",
                "node_ids": ["node-1", "node-2"],
                "collapsed": False,
            },
        ),
        now_ns=2,
    )
    removed = authority.apply(
        "canvas-1",
        expected_revision=populated.revision,
        expected_change_token=populated.change_token,
        command_id="remove-node",
        principal_id="capsule-1",
        remove_node_ids=("node-1",),
        now_ns=3,
    )

    event = authority.events(
        "canvas-1", principal_id="capsule-1", after_revision=2
    ).events[0]
    assert event.revision == removed.revision
    assert event.changed_node_ids == ("node-1",)
    assert event.changed_edge_ids == ("edge-1",)
    assert event.changed_group_ids == ("group-1",)
    assert event.changes_truncated is False


def test_future_event_cursor_requires_resync_to_current_revision(tmp_path):
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Canvas",
        command_id="create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
        now_ns=1,
    )

    page = authority.events("canvas-1", principal_id="capsule-1", after_revision=999)
    assert page.resync_required is True
    assert page.events == ()
    assert page.current_revision == 1
    assert page.next_after_revision == 1


def test_rename_and_viewport_only_update_does_not_rewrite_nodes(tmp_path):
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    created = authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Before",
        command_id="create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
        now_ns=1,
    )
    populated = authority.apply(
        "canvas-1",
        expected_revision=created.revision,
        expected_change_token=created.change_token,
        command_id="populate",
        principal_id="capsule-1",
        upsert_nodes=(_node("node-1"),),
        now_ns=2,
    )
    with sqlite3.connect(authority.database_path) as connection:
        connection.executescript(
            """
            CREATE TRIGGER reject_canvas_node_delete
            BEFORE DELETE ON canvas_nodes
            BEGIN
                SELECT RAISE(ABORT, 'node rewrite attempted');
            END;
            """
        )

    renamed = authority.apply(
        "canvas-1",
        expected_revision=populated.revision,
        expected_change_token=populated.change_token,
        command_id="rename-and-pan",
        principal_id="capsule-1",
        name="After",
        viewport={"x": 100, "y": 200, "zoom": 2},
        now_ns=3,
    )
    snapshot = authority.read("canvas-1", principal_id="capsule-1")
    assert renamed.revision == 3
    assert snapshot.name == "After"
    assert snapshot.viewport.zoom == 2
    assert tuple(item.node_id for item in snapshot.nodes) == ("node-1",)


def test_deleted_tombstones_and_their_commands_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(
        canvas_authority_module, "MAX_DELETED_CANVAS_TOMBSTONES_PER_OWNER", 2
    )
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    for index in range(5):
        canvas_id = f"canvas-{index}"
        created = authority.create(
            owner_capsule_id="capsule-1",
            session_id="session-1",
            name=canvas_id,
            command_id=f"create-{index}",
            principal_id="capsule-1",
            canvas_id=canvas_id,
            now_ns=index * 2 + 1,
        )
        authority.transition_lifecycle(
            canvas_id,
            lifecycle="deleted",
            expected_revision=created.revision,
            expected_change_token=created.change_token,
            command_id=f"delete-{index}",
            principal_id="capsule-1",
            confirmation=f"delete:{canvas_id}",
            now_ns=index * 2 + 2,
        )

    with sqlite3.connect(authority.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM canvases").fetchone()[0] == 2
        assert (
            connection.execute("SELECT COUNT(*) FROM canvas_commands").fetchone()[0]
            == 4
        )
        assert (
            connection.execute("SELECT COUNT(*) FROM canvas_events").fetchone()[0] == 4
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM canvas_artifact_outbox"
            ).fetchone()[0]
            == 0
        )


def test_startup_drains_more_than_one_artifact_outbox_page(tmp_path):
    database = tmp_path / "canvas.sqlite3"
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    CanvasAuthority(database, artifact_store=artifacts)
    artifact_id = f"sha256:{'0' * 64}"
    with sqlite3.connect(database) as connection:
        connection.executemany(
            "INSERT INTO canvas_artifact_outbox VALUES (?,?,?,?,?,?,?,?)",
            (
                (
                    f"outbox-{index}",
                    f"command-{index}",
                    "remove",
                    "canvas-1",
                    f"node-{index}",
                    f"canvas/reference-{index}",
                    artifact_id,
                    index + 1,
                )
                for index in range(128)
            ),
        )

    CanvasAuthority(database, artifact_store=artifacts)
    with sqlite3.connect(database) as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM canvas_artifact_outbox"
            ).fetchone()[0]
            == 0
        )


def test_exact_retry_finishes_transient_artifact_removal(tmp_path, monkeypatch):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    artifact = artifacts.put_bytes(
        b"transient removal",
        media_type="text/plain",
        producer="canvas-test",
        created_at_ns=1,
    )
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3", artifact_store=artifacts)
    created = authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Canvas",
        command_id="create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
        now_ns=2,
    )
    added = authority.apply(
        "canvas-1",
        expected_revision=created.revision,
        expected_change_token=created.change_token,
        command_id="add-artifact",
        principal_id="capsule-1",
        upsert_nodes=(
            _node("artifact-node", kind="artifact", reference_id=artifact.artifact_id),
        ),
        now_ns=3,
    )
    original_remove = artifacts.remove_reference
    calls = 0

    def transient_remove(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("transient artifact authority failure")
        return original_remove(*args, **kwargs)

    monkeypatch.setattr(artifacts, "remove_reference", transient_remove)
    with pytest.raises(OSError, match="transient"):
        authority.apply(
            "canvas-1",
            expected_revision=added.revision,
            expected_change_token=added.change_token,
            command_id="remove-artifact",
            principal_id="capsule-1",
            remove_node_ids=("artifact-node",),
            now_ns=4,
        )
    assert authority.read("canvas-1", principal_id="capsule-1").revision == 3
    assert len(artifacts.references(artifact.artifact_id)) == 1

    replay = authority.apply(
        "canvas-1",
        expected_revision=added.revision,
        expected_change_token=added.change_token,
        command_id="remove-artifact",
        principal_id="capsule-1",
        remove_node_ids=("artifact-node",),
        now_ns=999,
    )
    assert replay.replayed is True
    assert artifacts.references(artifact.artifact_id) == ()
    with sqlite3.connect(authority.database_path) as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM canvas_artifact_outbox"
            ).fetchone()[0]
            == 0
        )


def test_cross_authority_command_identity_race_commits_exactly_one_canvas(
    tmp_path, monkeypatch
):
    database = tmp_path / "canvas.sqlite3"
    first = CanvasAuthority(database)
    second = CanvasAuthority(database)
    receipts = []
    for authority, canvas_id, command_id in (
        (first, "canvas-1", "create-1"),
        (second, "canvas-2", "create-2"),
    ):
        receipts.append(
            authority.create(
                owner_capsule_id="capsule-1",
                session_id="session-1",
                name=canvas_id,
                command_id=command_id,
                principal_id="capsule-1",
                canvas_id=canvas_id,
            )
        )
    barrier = threading.Barrier(2)
    original_first = first._prepare_artifact_adds
    original_second = second._prepare_artifact_adds

    def first_prepare(**kwargs):
        original_first(**kwargs)
        barrier.wait(timeout=5)

    def second_prepare(**kwargs):
        original_second(**kwargs)
        barrier.wait(timeout=5)

    monkeypatch.setattr(first, "_prepare_artifact_adds", first_prepare)
    monkeypatch.setattr(second, "_prepare_artifact_adds", second_prepare)

    def change(authority, canvas_id, receipt, x):
        return authority.apply(
            canvas_id,
            expected_revision=receipt.revision,
            expected_change_token=receipt.change_token,
            command_id="shared-command",
            principal_id="capsule-1",
            viewport={"x": x, "y": 0, "zoom": 1},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (
            executor.submit(change, first, "canvas-1", receipts[0], 1),
            executor.submit(change, second, "canvas-2", receipts[1], 2),
        )
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result(timeout=10))
            except CanvasConflict as exc:
                outcomes.append(exc)

    assert sum(not isinstance(item, CanvasConflict) for item in outcomes) == 1
    assert sum(isinstance(item, CanvasConflict) for item in outcomes) == 1
    snapshots = (
        first.read("canvas-1", principal_id="capsule-1"),
        first.read("canvas-2", principal_id="capsule-1"),
    )
    assert sorted(item.revision for item in snapshots) == [1, 2]
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT canvas_id,action,status FROM canvas_commands WHERE command_id=?",
            ("shared-command",),
        ).fetchone()
    assert row is not None and row[1:] == ("apply", "committed")
    assert row[0] in {"canvas-1", "canvas-2"}


def test_reconciler_waits_for_inflight_artifact_publication(tmp_path, monkeypatch):
    database = tmp_path / "canvas.sqlite3"
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    artifact = artifacts.put_bytes(
        b"serialized publication",
        media_type="text/plain",
        producer="canvas-test",
    )
    publisher = CanvasAuthority(database, artifact_store=artifacts)
    reconciler = CanvasAuthority(database, artifact_store=artifacts)
    created = publisher.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Canvas",
        command_id="create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
    )
    artifact_added = threading.Event()
    allow_publication = threading.Event()
    reconcile_started = threading.Event()
    original_add = publisher._add_artifact_references

    def blocking_add(*args, **kwargs):
        original_add(*args, **kwargs)
        artifact_added.set()
        assert allow_publication.wait(timeout=5)

    monkeypatch.setattr(publisher, "_add_artifact_references", blocking_add)

    def publish():
        return publisher.apply(
            "canvas-1",
            expected_revision=created.revision,
            expected_change_token=created.change_token,
            command_id="add-artifact",
            principal_id="capsule-1",
            upsert_nodes=(
                _node(
                    "artifact-node", kind="artifact", reference_id=artifact.artifact_id
                ),
            ),
        )

    def reconcile():
        reconcile_started.set()
        return reconciler.reconcile_artifact_outbox()

    with ThreadPoolExecutor(max_workers=2) as executor:
        publish_future = executor.submit(publish)
        assert artifact_added.wait(timeout=5)
        reconcile_future = executor.submit(reconcile)
        assert reconcile_started.wait(timeout=5)
        assert not reconcile_future.done()
        allow_publication.set()
        assert publish_future.result(timeout=10).revision == 2
        recovery = reconcile_future.result(timeout=10)

    assert recovery["remaining"] == 0
    assert len(artifacts.references(artifact.artifact_id)) == 1
    assert (
        publisher.read("canvas-1", principal_id="capsule-1").nodes[0].reference_id
        == artifact.artifact_id
    )


def test_canvas_artifact_reference_outbox_recovers_and_preserves_links(
    tmp_path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    artifact = artifacts.put_bytes(
        b"canvas artifact",
        media_type="text/plain",
        producer="canvas-test",
        created_at_ns=1,
    )
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3", artifact_store=artifacts)
    created = authority.create(
        owner_capsule_id="capsule-1",
        session_id="session-1",
        name="Canvas",
        command_id="create",
        principal_id="capsule-1",
        canvas_id="canvas-1",
        now_ns=2,
    )
    original_publish = authority._publish_candidate

    def fail_publish(*args, **kwargs):
        raise CanvasError("simulated Canvas publication failure")

    monkeypatch.setattr(authority, "_publish_candidate", fail_publish)
    with pytest.raises(CanvasError, match="simulated"):
        authority.apply(
            "canvas-1",
            expected_revision=created.revision,
            expected_change_token=created.change_token,
            command_id="add-artifact",
            principal_id="capsule-1",
            upsert_nodes=(
                _node(
                    "artifact-node", kind="artifact", reference_id=artifact.artifact_id
                ),
            ),
            now_ns=3,
        )
    assert artifacts.references(artifact.artifact_id) == ()

    monkeypatch.setattr(authority, "_publish_candidate", original_publish)
    added = authority.apply(
        "canvas-1",
        expected_revision=created.revision,
        expected_change_token=created.change_token,
        command_id="add-artifact",
        principal_id="capsule-1",
        upsert_nodes=(
            _node("artifact-node", kind="artifact", reference_id=artifact.artifact_id),
        ),
        now_ns=3,
    )
    references = artifacts.references(artifact.artifact_id)
    assert len(references) == 1
    assert references[0].owner_kind == "canvas"
    with pytest.raises(ProductArtifactConflict, match="still referenced"):
        artifacts.delete(
            artifact.artifact_id, confirmation=f"delete:{artifact.artifact_id}"
        )

    changed = authority.apply(
        "canvas-1",
        expected_revision=added.revision,
        expected_change_token=added.change_token,
        command_id="unrelated-change",
        principal_id="capsule-1",
        upsert_nodes=(_node("note-node"),),
        now_ns=4,
    )
    assert artifacts.references(artifact.artifact_id) == references
    authority.apply(
        "canvas-1",
        expected_revision=changed.revision,
        expected_change_token=changed.change_token,
        command_id="remove-artifact",
        principal_id="capsule-1",
        remove_node_ids=("artifact-node",),
        now_ns=5,
    )
    assert artifacts.references(artifact.artifact_id) == ()
    with sqlite3.connect(authority.database_path) as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM canvas_artifact_outbox"
            ).fetchone()[0]
            == 0
        )
