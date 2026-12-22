"""Verify per-workflow SQLite branch DB isolation for core-owned (rocko) workflows."""
from __future__ import annotations

from contextlib import closing
import sqlite3
from pathlib import Path

from agent_rocko.harness_event_store import operation_stream_id
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.workflow_delivery_journal import WorkflowDeliveryJournal
from .test_orchestration_workflow import _Scenario


def _rows(db_path: Path, stream_id: str) -> int:
    with closing(sqlite3.connect(db_path)) as db:
        return int(
            db.execute("SELECT count(*) FROM harness_events WHERE stream_id=?", (stream_id,)).fetchone()[0]
        )


def test_rocko_owned_workflows_isolate_all_streams_into_separate_branch_dbs_and_purge_cleanly(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    fabric = scenario.fabric
    store = fabric.event_store
    controller = scenario.controller
    delivery = WorkflowDeliveryJournal(store, controller.session)
    controller.delivery_journal = delivery

    # Run two distinct rocko-owned workflows end-to-end on the same fabric.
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
    assert path_a.is_file()
    assert path_b.is_file()
    assert path_a != path_b

    # Workflow journal, round operation stream, and every worker/reviewer borrowed-role stream
    # live in that workflow's isolated branch DB with ZERO rows in core events.sqlite3.
    capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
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
            worker_stream = operation_stream_id(capsules[spec["capsule_id"]].session, op_id)
            assert store.stream_branch(worker_stream) == branch_id
            assert _rows(store.database_path, worker_stream) == 0
            assert _rows(branch_path, worker_stream) >= 1

        delivery.update_delivery(wf_id, f"req-{wf_id}", "pending", deferrals=0)
        d_stream = delivery._stream("delivery", wf_id)[1]
        assert store.stream_branch(d_stream) == branch_id
        assert _rows(store.database_path, d_stream) == 0
        assert _rows(branch_path, d_stream) >= 1

    # Purging workflow A removes its entire SQLite file cleanly without touching workflow B or core.
    purged = store.purge_branch(ba)
    assert purged["db_removed"] is True
    assert not path_a.exists()
    assert path_b.is_file()
    assert OrchestrationWorkflowController(fabric).read("wf-iso-b")["status"] == "accepted"
