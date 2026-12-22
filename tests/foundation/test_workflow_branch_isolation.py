"""Verify 1-DB-per-capsule + per-workflow SQLite branch DB isolation, independent retirement purge, and cloning."""
from __future__ import annotations

from contextlib import closing
import sqlite3
from pathlib import Path

from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id, session_stream_id
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.workflow_delivery_journal import WorkflowDeliveryJournal
from .test_orchestration_workflow import _Scenario


def _rows(db_path: Path, stream_id: str) -> int:
    with closing(sqlite3.connect(db_path)) as db:
        return int(
            db.execute("SELECT count(*) FROM harness_events WHERE stream_id=?", (stream_id,)).fetchone()[0]
        )


def test_rocko_owned_workflows_and_every_worker_isolate_into_separate_branch_dbs(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    fabric = scenario.fabric
    store = fabric.event_store
    controller = scenario.controller
    delivery = WorkflowDeliveryJournal(store, controller.session)
    controller.delivery_journal = delivery

    controller.create(
        workflow_id="wf-iso-a",
        owner_capsule_id="rocko",
        workloads=scenario.workloads,
        policy={"max_workers": 2, "max_repair_rounds": 1},
        command_id="cmd-wf-iso-a",
    )
    controller.create(
        workflow_id="wf-iso-b",
        owner_capsule_id="rocko",
        workloads=scenario.workloads,
        policy={"max_workers": 2, "max_repair_rounds": 1},
        command_id="cmd-wf-iso-b",
    )

    out_a = controller.run(workflow_id="wf-iso-a", run_id="run-a")
    out_b = controller.run(workflow_id="wf-iso-b", run_id="run-b")
    assert out_a["status"] == "accepted", out_a
    assert out_b["status"] == "accepted", out_b

    ja = controller._journal("wf-iso-a")
    jb = controller._journal("wf-iso-b")
    ba = store.stream_branch(ja.stream_id)
    bb = store.stream_branch(jb.stream_id)
    assert ba is not None and ba.startswith("wf-")
    assert bb is not None and bb.startswith("wf-")
    assert ba != bb

    path_a = store.branch_database_path(ba)
    path_b = store.branch_database_path(bb)
    assert path_a.is_file() and path_b.is_file() and path_a != path_b

    # Every workflow has its own DB AND every worker/reviewer capsule has its own DB;
    # ZERO workflow or worker events land in core events.sqlite3.
    capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    worker_paths = set()
    for wf_id, journal, branch_id, branch_path, outcome in (
        ("wf-iso-a", ja, ba, path_a, out_a),
        ("wf-iso-b", jb, bb, path_b, out_b),
    ):
        assert _rows(store.database_path, journal.stream_id) == 0
        assert _rows(branch_path, journal.stream_id) >= 1

        op_id = outcome["rounds"][0]["operation_id"]
        op_stream = operation_stream_id(controller.session, op_id)
        assert store.stream_branch(op_stream) == branch_id
        assert _rows(store.database_path, op_stream) == 0
        assert _rows(branch_path, op_stream) >= 1

        for spec in scenario.workloads:
            cap_id = spec["capsule_id"]
            worker_stream = operation_stream_id(capsules[cap_id].session, op_id)
            worker_branch = store.stream_branch(worker_stream)
            assert worker_branch == cap_id
            worker_path = store.branch_database_path(worker_branch)
            assert worker_path.is_file()
            worker_paths.add(worker_path)
            assert _rows(store.database_path, worker_stream) == 0
            assert _rows(worker_path, worker_stream) >= 1

        delivery.update_delivery(wf_id, f"req-{wf_id}", "pending", deferrals=0)
        d_stream = delivery._stream("delivery", wf_id)[1]
        assert store.stream_branch(d_stream) == branch_id
        assert _rows(store.database_path, d_stream) == 0
        assert _rows(branch_path, d_stream) >= 1

    # 4 distinct worker/reviewer DB files, all distinct from the 2 workflow DB files.
    assert len(worker_paths) == len(scenario.workloads)
    assert path_a not in worker_paths and path_b not in worker_paths

    # Purging workflow A removes only workflow A's file, leaving workflow B and all worker DBs intact.
    purged = store.purge_branch(ba)
    assert purged["db_removed"] is True
    assert not path_a.exists()
    assert path_b.is_file()
    assert all(p.is_file() for p in worker_paths)
    assert OrchestrationWorkflowController(fabric).read("wf-iso-b")["status"] == "accepted"


def test_every_orchestrator_subsub_and_worker_owns_deletable_and_cloneable_db(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved", create_capsules=False)
    fabric = scenario.fabric
    store = fabric.event_store

    def make(cid, parent, kind, *, depth=0):
        return fabric.create_capsule(
            capsule_id=cid, parent_capsule_id=parent, capsule_kind=kind, origin="delegated",
            name=cid, objective="Per-capsule DB test.", isolation_level="logical", project_ids=(),
            capability_ids=("orchestrators.manage", "orchestrators.read") if kind == "sub_orchestrator" else (),
            can_create_children=depth > 0, max_descendant_depth=depth, command_id="create-" + cid,
        )

    make("sub-orq", "rocko", "sub_orchestrator", depth=2)
    make("sub-sub-orq", "sub-orq", "sub_orchestrator", depth=1)
    make("sub-sub-w1", "sub-sub-orq", "worker")
    make("sub-sub-w2", "sub-sub-orq", "worker")
    make("direct-w1", "rocko", "worker")
    make("direct-w1-clone", "rocko", "worker")

    caps = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    paths = {}
    for cid in ("sub-orq", "sub-sub-orq", "sub-sub-w1", "sub-sub-w2", "direct-w1"):
        sess = caps[cid].session
        stream = session_stream_id(sess)
        store.append_command(
            command_id=f"msg-{cid}", command={"text": cid}, stream_id=stream, stream_kind="session",
            session=sess, operation_id=None, correlation_id=f"msg-{cid}",
            events=(HarnessEventSpec("chat.user.message", {"content": f"hello {cid}"}),),
        )
        assert store.stream_branch(stream) == cid
        p = store.branch_database_path(cid)
        assert p.is_file()
        assert _rows(store.database_path, stream) == 0
        assert _rows(p, stream) == 1
        paths[cid] = p

    # All 5 actors have 5 completely distinct DB files.
    assert len(set(paths.values())) == 5

    # Cloning a worker's DB copies its history cleanly into the clone's own DB with valid hashes.
    clone_res = fabric.clone_capsule_database("direct-w1", "direct-w1-clone")
    assert clone_res["copied"] is True and clone_res["events_copied"] == 1
    clone_stream = session_stream_id(caps["direct-w1-clone"].session)
    clone_path = store.branch_database_path("direct-w1-clone")
    assert clone_path.is_file() and clone_path != paths["direct-w1"]
    assert store.verify_stream(clone_stream)[0] == 1
    assert store.read_stream(clone_stream)[0].payload["content"] == "hello direct-w1"

    # Exact SQLite online backup copy of a branch DB works independently too.
    snap = store.copy_branch_database("sub-sub-orq", "sub-sub-orq-backup")
    assert snap["copied"] is True and snap["events_copied"] == 1
    assert Path(snap["target_path"]).is_file()

    # Retiring ONE worker under sub-sub-orq deletes ONLY that worker's DB file.
    r1 = fabric.retire_capsules(
        principal_id="system", capsule_ids=["sub-sub-w1"], include_descendants=True, command_id="ret-w1"
    )
    assert r1["purged_branches"] == ["sub-sub-w1"]
    assert not paths["sub-sub-w1"].exists()
    assert paths["sub-sub-w2"].is_file() and paths["sub-sub-orq"].is_file() and paths["sub-orq"].is_file()

    # Retiring ONE direct worker under Master Rocko deletes ONLY its DB file; its clone stays intact.
    r2 = fabric.retire_capsules(
        principal_id="system", capsule_ids=["direct-w1"], include_descendants=True, command_id="ret-dw1"
    )
    assert r2["purged_branches"] == ["direct-w1"]
    assert not paths["direct-w1"].exists()
    assert clone_path.is_file()
    assert store.read_stream(clone_stream)[0].payload["content"] == "hello direct-w1"


def test_readonly_branch_reads_never_create_empty_branch_db_files(tmp_path):
    """Read-only lookups on a capsule whose isolated branch DB has never been written must not create files."""
    scenario = _Scenario(tmp_path, mode="approved", create_capsules=False)
    fabric = scenario.fabric
    store = fabric.event_store
    fabric.create_capsule(
        capsule_id="fresh-ro-worker", parent_capsule_id="rocko", capsule_kind="worker", origin="delegated",
        name="fresh-ro-worker", objective="Read-only lazy branch test.", isolation_level="logical", project_ids=(),
        capability_ids=(), can_create_children=False, max_descendant_depth=0, command_id="create-fresh-ro-worker",
    )
    fresh = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}["fresh-ro-worker"]
    stream = session_stream_id(fresh.session)
    branch_path = store.branch_database_path("fresh-ro-worker")
    assert not branch_path.exists()

    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and not p.name.endswith("-shm")}
    assert store.read_stream_head(stream) is None
    assert store.read_stream(stream) == ()
    assert store.read_stream_page(stream).events == ()
    assert store.read_stream_events_by_type(stream, "chat.user.message") == ()
    assert store.read_stream_events_of_types(
        stream, ("chat.user.message",), after_sequence=0, before_sequence=10
    ) == ()
    assert store.count_stream_events_of_types(stream, ("chat.user.message",), through_sequence=0) == 0
    assert store.read_correlation(stream, "corr-none") == ()
    assert store.read_correlations(stream, ("corr-none",)) == {"corr-none": ()}
    assert store.read_events(stream, ("evt-none",)) == ()
    assert store.read_event(stream, "evt-none") is None
    assert store.stream_history_revision(stream) is None
    assert store.verified_prefix(stream, store.context_history_revision()) is None
    assert store.newest_event_times((stream,), ("chat.user.message",)) == {}
    fp = store.session_routing_fingerprint(fresh.session, include_operations=True)
    assert fp[1] == 0 and fp[2] is None and isinstance(fp[3], str)
    assert not branch_path.exists()
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and not p.name.endswith("-shm")}
    assert after == before
