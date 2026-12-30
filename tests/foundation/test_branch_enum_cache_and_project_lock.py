"""Regression proofs for P0 concurrency hotfixes:
1. Stat-validated per-branch enumeration cache avoids reopening unchanged branch SQLite files on every scan.
2. new_project checkpoint materialization runs outside agent_graph._mutation_lease() so concurrent capsule
   creation never collides with HTTP 409 HarnessExecutionLeaseUnavailable.
"""
from __future__ import annotations

import threading
import time

from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id
from .test_chat_new_project import create, project_fixture
from .test_orchestration_workflow import _Scenario


def test_branch_enumeration_cache_skips_unchanged_branches_and_invalidates_on_write_or_purge(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    fabric = scenario.fabric
    store = fabric.event_store
    controller = scenario.controller

    controller.create(
        workflow_id="wf-cache-a",
        owner_capsule_id="rocko",
        workloads=scenario.workloads,
        policy={"max_workers": 2, "max_repair_rounds": 1},
        command_id="cmd-wf-cache-a",
    )
    controller.create(
        workflow_id="wf-cache-b",
        owner_capsule_id="rocko",
        workloads=scenario.workloads,
        policy={"max_workers": 2, "max_repair_rounds": 1},
        command_id="cmd-wf-cache-b",
    )
    assert controller.run(workflow_id="wf-cache-a", run_id="run-a")["status"] == "accepted"
    assert controller.run(workflow_id="wf-cache-b", run_id="run-b")["status"] == "accepted"

    # Prime the branch store dictionary and count branch SQLite scans across repeated calls.
    stores = store._all_stores()
    branch_stores = stores[1:]
    assert len(branch_stores) >= 2

    calls = {"streams": 0, "creations": 0}
    for bstore in branch_stores:
        orig_s = bstore._enumerate_streams_here
        orig_c = bstore._enumerate_workflow_creations_here

        def wrap_s(fn=orig_s):
            def inner(**kw):
                calls["streams"] += 1
                return fn(**kw)
            return inner

        def wrap_c(fn=orig_c):
            def inner(**kw):
                calls["creations"] += 1
                return fn(**kw)
            return inner

        monkeypatch.setattr(bstore, "_enumerate_streams_here", wrap_s())
        monkeypatch.setattr(bstore, "_enumerate_workflow_creations_here", wrap_c())

    # First call populates cache once per branch store.
    first_creations = store.enumerate_workflow_creations(session=controller.session, limit=16)
    first_streams = store.enumerate_streams(
        stream_kind="operation", session=controller.session, required_event_type="workflow.created", limit=16,
    )
    assert len(first_creations) >= 2
    assert len(first_streams) >= 2
    after_prime_creations = calls["creations"]
    after_prime_streams = calls["streams"]
    assert after_prime_creations == len(branch_stores)
    assert after_prime_streams == len(branch_stores)

    # Repeated scans across unchanged branches hit cache with ZERO branch SQLite queries.
    for _ in range(5):
        again_c = store.enumerate_workflow_creations(session=controller.session, limit=16)
        again_s = store.enumerate_streams(
            stream_kind="operation", session=controller.session, required_event_type="workflow.created", limit=16,
        )
        assert [d.stream_id for d, _ in again_c] == [d.stream_id for d, _ in first_creations]
        assert [d.stream_id for d in again_s] == [d.stream_id for d in first_streams]
    assert calls["creations"] == after_prime_creations
    assert calls["streams"] == after_prime_streams

    # Appending to ONE branch invalidates ONLY that branch's cache cleanly.
    ja = controller._journal("wf-cache-a")
    ba = store.stream_branch(ja.stream_id)
    assert ba is not None
    extra_stream = operation_stream_id(controller.session, "op-cache-invalidation")
    store.bind_stream_branch(extra_stream, ba)
    store.append_command(
        command_id="cmd-extra-created",
        command={"x": 1},
        stream_id=extra_stream,
        stream_kind="operation",
        session=controller.session,
        operation_id="op-cache-invalidation",
        correlation_id="cmd-extra-created",
        events=(HarnessEventSpec("workflow.created", {"stub": True}),),
    )
    after_append = store.enumerate_streams(
        stream_kind="operation", session=controller.session, required_event_type="workflow.created", limit=16,
    )
    assert extra_stream in {d.stream_id for d in after_append}
    assert calls["streams"] == after_prime_streams + 1

    # Purging branch A removes its entries immediately without stale cached rows.
    store.purge_branch(ba)
    after_purge = store.enumerate_workflow_creations(session=controller.session, limit=16)
    assert ja.stream_id not in {d.stream_id for d, _ in after_purge}


def test_new_project_materialization_does_not_hold_global_agent_graph_lease(tmp_path, monkeypatch):
    fixture = project_fixture(tmp_path, monkeypatch, automatic=True)
    fabric, context, creation, config, origin = fixture
    checkpoint = fabric.workspace_experiments.capture_checkpoint(["pyproject.toml"], created_by="capsule/rocko")
    config["seed_checkpoint_id"] = checkpoint["snapshot_id"]

    entered = threading.Event()
    release = threading.Event()
    from agent_rocko import workspace_materialization

    real_materialize = workspace_materialization.materialize_checkpoint

    def slow_materialize(*args, **kwargs):
        entered.set()
        assert release.wait(timeout=5.0)
        return real_materialize(*args, **kwargs)

    monkeypatch.setattr(workspace_materialization, "materialize_checkpoint", slow_materialize)

    outcome = {}

    def run_create():
        try:
            outcome["result"] = create(fixture)
        except BaseException as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run_create)
    worker.start()
    try:
        assert entered.wait(timeout=5.0), "materialize_checkpoint was not reached"
        # While slow disk materialization is running, global agent_graph._mutation_lease() MUST be free!
        t0 = time.monotonic()
        with fabric.agent_graph._mutation_lease():
            acquired_ms = (time.monotonic() - t0) * 1000.0
        assert acquired_ms < 500.0, f"graph mutation lease was blocked during materialization ({acquired_ms:.1f}ms)"
    finally:
        release.set()
        worker.join(timeout=10.0)

    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"]["conversation"]["seed_checkpoint_id"] == checkpoint["snapshot_id"]


def test_read_command_range_with_stream_id_skips_unrelated_branches(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    store = scenario.fabric.event_store
    controller = scenario.controller

    controller.create(
        workflow_id="wf-cmd-a",
        owner_capsule_id="rocko",
        workloads=scenario.workloads,
        policy={"max_workers": 2, "max_repair_rounds": 1},
        command_id="cmd-wf-cmd-a",
    )
    controller.create(
        workflow_id="wf-cmd-b",
        owner_capsule_id="rocko",
        workloads=scenario.workloads,
        policy={"max_workers": 2, "max_repair_rounds": 1},
        command_id="cmd-wf-cmd-b",
    )
    ja = controller._journal("wf-cmd-a")
    jb = controller._journal("wf-cmd-b")
    ba = store.stream_branch(ja.stream_id)
    bb = store.stream_branch(jb.stream_id)
    assert ba is not None and bb is not None and ba != bb

    bstore_a = store._store_for_stream(ja.stream_id, create=False)
    bstore_b = store._store_for_stream(jb.stream_id, create=False)
    assert bstore_a is not None and bstore_b is not None and bstore_a is not bstore_b

    # Append a known command directly onto stream A (branch A) and verify scoped lookup hits ONLY branch A.
    store.append_command(
        command_id="tool-delivery:scoped-hash-a",
        command={"x": 1},
        stream_id=ja.stream_id,
        stream_kind="operation",
        session=controller.session,
        operation_id=ja.operation_id,
        correlation_id="tool-delivery:scoped-hash-a",
        events=(HarnessEventSpec("workflow.note", {"ok": True}),),
    )

    counts = {"a": 0, "b": 0}
    orig_a = bstore_a._read_command_range_here
    orig_b = bstore_b._read_command_range_here

    def counted_a(cmd_id):
        counts["a"] += 1
        return orig_a(cmd_id)

    def counted_b(cmd_id):
        counts["b"] += 1
        return orig_b(cmd_id)

    monkeypatch.setattr(bstore_a, "_read_command_range_here", counted_a)
    monkeypatch.setattr(bstore_b, "_read_command_range_here", counted_b)

    # Scoped lookup for a command in branch A must NOT open branch B.
    found = store.read_command_range("tool-delivery:scoped-hash-a", stream_id=ja.stream_id)
    assert found is not None and found[0] == ja.stream_id
    assert counts["a"] == 1
    assert counts["b"] == 0

    # Scoped miss for a non-existent command on stream A must STILL never touch branch B.
    missing = store.read_command_range("tool-delivery:nonexistent-hash", stream_id=ja.stream_id)
    assert missing is None
    assert counts["a"] == 2
    assert counts["b"] == 0

    # Purging branch A causes scoped lookup on stream A to return None cleanly (no crash, no branch B scan).
    store.purge_branch(ba)
    assert store.read_command_range("tool-delivery:scoped-hash-a", stream_id=ja.stream_id) is None
    assert counts["b"] == 0
