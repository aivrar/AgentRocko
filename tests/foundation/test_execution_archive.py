from __future__ import annotations

import json
import sqlite3
from dataclasses import replace

import pytest

from agent_rocko.execution_archive import ExecutionArchiveIndex
from agent_rocko.execution_archive_sources import ExecutionArchiveIntegrityError
from agent_rocko.historical_archive import HistoricalArchiveIndex, HistoricalRecallAuthority
from tests.foundation.test_execution_archive_sources import _output, _run
from tests.foundation.test_mediated_tool_execution import _environment
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_work_scheduler import GlobalScheduledWork, GlobalWorkGraph
from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id


def _authority(*owners):
    return HistoricalRecallAuthority("reader", owners, ())


def _archive(env, tmp_path):
    return ExecutionArchiveIndex(env.event_store, env.artifact_store, tmp_path / "history.sqlite3")


def _refresh(index, count=5):
    for _ in range(count):
        index.refresh()


def test_incremental_restart_keeps_legacy_tables_and_never_indexes_body_text(tmp_path):
    env = _environment(tmp_path)
    calls, _, _ = _run(env)
    legacy = HistoricalArchiveIndex(env.event_store, tmp_path / "history.sqlite3")
    before = legacy.status()
    index = _archive(env, tmp_path)
    _refresh(index)
    page = index.search(authority=_authority("capsule-tool-worker"))
    assert len(page["hits"]) == 2
    assert page["coverage"]["body_indexed"] is False
    assert page["coverage"]["coverage_complete"] is False
    assert legacy.status() == before
    restarted = _archive(env, tmp_path)
    _refresh(restarted)
    assert restarted.search(authority=_authority("capsule-tool-worker")) == page
    with sqlite3.connect(index.database_path) as db:
        dump = "\n".join(db.iterdump())
    assert "secret-archive-sentinel" not in dump
    assert '"value":3' not in dump
    assert len(calls) == 1


def test_exact_filters_and_capsule_permissions_apply_to_search_and_every_recall(tmp_path):
    env = _environment(tmp_path)
    _run(env)
    _output(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    parent = index.search(authority=_authority("capsule-rocko"))
    worker = index.search(authority=_authority("capsule-tool-worker"), filters={"selector": "result", "tool_id": "fixture.operation"})
    assert [r["selector"] for r in parent["hits"]] == ["output"]
    assert len(worker["hits"]) == 1
    assert index.search(authority=_authority("sibling"))["hits"] == []
    hit = worker["hits"][0]
    assert "sentinel" in index.recall(hit["record_id"], authority=lambda: _authority("capsule-tool-worker"))["content"]
    for owners in [(), ("capsule-rocko",), ("sibling",)]:
        with pytest.raises(PermissionError):
            index.recall(hit["record_id"], authority=lambda: _authority(*owners))


def test_grant_revoked_during_recall_does_not_disclose_content(tmp_path):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    hit = index.search(authority=_authority("capsule-tool-worker"), filters={"selector": "result"})["hits"][0]
    calls = []

    def authority():
        calls.append(1)
        return _authority("capsule-tool-worker") if len(calls) <= 2 else _authority()

    with pytest.raises(PermissionError):
        index.recall(hit["record_id"], authority=authority)
    assert len(calls) == 3


def test_cursor_binds_scope_query_generation_and_limit(tmp_path):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    auth = _authority("capsule-tool-worker")
    first = index.search(authority=auth, limit=1)
    second = index.search(authority=auth, limit=1, cursor=first["next_cursor"])
    assert second["next_cursor"] is None
    assert first["hits"][0]["record_id"] != second["hits"][0]["record_id"]
    for kwargs in [{"authority": _authority()}, {"filters": {"selector": "result"}}, {"limit": 2}]:
        with pytest.raises(ValueError, match="cursor"):
            index.search(**{"authority": auth, "limit": 1, "cursor": first["next_cursor"], **kwargs})
    _output(env)
    _refresh(index)
    with pytest.raises(ValueError, match="cursor"):
        index.search(authority=auth, limit=1, cursor=first["next_cursor"])


@pytest.mark.parametrize("field,value", [("capsule_id", "capsule-rocko"), ("selector", "output"),
                                        ("tool_id", "forged.tool")])
def test_forged_index_columns_never_disclose_metadata(tmp_path, field, value):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    with sqlite3.connect(index.database_path) as db:
        db.execute(f"UPDATE execution_archive_records SET {field}=?", (value,))
    with pytest.raises(ExecutionArchiveIntegrityError):
        index.search(authority=_authority("capsule-rocko", "capsule-tool-worker"))


def test_search_never_refreshes_or_replays_entire_stream(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    monkeypatch.setattr(index, "refresh", lambda: pytest.fail("query refreshed"))
    monkeypatch.setattr(env.event_store, "enumerate_streams", lambda **_: pytest.fail("query enumerated streams"))
    monkeypatch.setattr(env.event_store, "read_stream", lambda *a, **k: pytest.fail("whole stream replay"))
    for _ in range(2):
        assert len(index.search(authority=_authority("capsule-tool-worker"))["hits"]) == 2


@pytest.mark.parametrize("filters", [{"query": "secret"}, {"selector": "model_prompt"}, {"status": "invented"},
                                    {"tool_id": "x" * 193}, {"tool_id": 4}])
def test_invalid_filters_are_rejected(tmp_path, filters):
    env = _environment(tmp_path)
    index = _archive(env, tmp_path)
    with pytest.raises(ValueError):
        index.search(authority=_authority(), filters=filters)


def test_refresh_failure_rolls_back_record_and_cursor_together(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    original = env.event_store.read_stream_page
    calls = []

    def read(*args, **kwargs):
        calls.append(1)
        page = original(*args, **kwargs)
        if page.events and page.events[0].event_type == "mediated_tool.succeeded":
            raise RuntimeError("Simulated interruption")
        return page

    monkeypatch.setattr(env.event_store, "read_stream_page", read)
    with pytest.raises(RuntimeError, match="interruption"):
        index.refresh()
    with sqlite3.connect(index.database_path) as db:
        assert db.execute("SELECT COUNT(*) FROM execution_archive_records").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM execution_archive_streams").fetchone()[0] == 0
    monkeypatch.setattr(env.event_store, "read_stream_page", original)
    _refresh(index)
    assert len(index.search(authority=_authority("capsule-tool-worker"))["hits"]) == 2


def test_unverifiable_record_is_not_reported_as_success_or_leaked_in_refresh(tmp_path):
    env = _environment(tmp_path)
    _output(env, bad_plan=True)
    index = _archive(env, tmp_path)
    report = index.refresh()
    assert report["coverage_complete"] is False
    assert "capsule-rocko" not in json.dumps(report)
    assert index.search(authority=_authority("capsule-rocko"))["hits"] == []


def test_many_streams_refresh_and_search_keep_aggregate_artifact_bounds(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    base = env.graph.snapshot().graph.items[0].request
    for number in range(20):
        operation_id = f"archive-many-{number}"
        graph = DurableOperationGraphAuthority(env.event_store, env.artifact_store,
            session=env.graph.session, operation_id=operation_id, resource_broker=env.broker)
        request = replace(base, operation_id=operation_id, request_id=f"archive-request-{number}")
        graph.create(GlobalWorkGraph(1, f"archive-graph-{number}", 1, (GlobalScheduledWork(request),)),
                     owner_capsule_id="capsule-rocko", created_at_ns=env.now_ns,
                     command_id=f"archive-create-{number}")
        # Source fixture commands are unique across streams; no model/tool executes.
        local = replace(env, graph=graph)
        original_append = env.event_store.append_command

        def append(**kwargs):
            kwargs["command_id"] += f"-{number}"
            return original_append(**kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(env.event_store, "append_command", append)
            _output(local)
    index = _archive(env, tmp_path)
    reads, original_read = [], env.artifact_store.read

    def read(artifact):
        reads.append(artifact.size_bytes)
        return original_read(artifact)

    monkeypatch.setattr(env.artifact_store, "read", read)
    for _ in range(40):
        reads.clear()
        index.refresh()
        assert len(reads) <= 4 and sum(reads) <= 8 * 1024 * 1024
    seen, cursor = set(), None
    while True:
        reads.clear()
        page = index.search(authority=_authority("capsule-rocko"), cursor=cursor, limit=32)
        assert len(reads) <= 4 and sum(reads) <= 8 * 1024 * 1024
        for hit in page["hits"]:
            assert hit["record_id"] not in seen
            seen.add(hit["record_id"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == 20


def test_cold_targeted_refresh_reaches_late_evidence_without_reading_other_operations(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    for number in range(40):
        env.event_store.append_command(command_id=f"filler-{number}", command={"index": number},
            stream_id=env.graph.stream_id, stream_kind="operation", session=env.graph.session,
            operation_id=env.graph.operation_id, correlation_id="archive-filler",
            events=(HarnessEventSpec("fixture.note", {"index": number}),))
        other = f"unrelated-{number}"
        env.event_store.append_command(command_id=f"other-{number}", command={"index": number},
            stream_id=operation_stream_id(env.graph.session, other), stream_kind="operation", session=env.graph.session,
            operation_id=other, correlation_id="archive-unrelated",
            events=(HarnessEventSpec("fixture.note", {"index": number}),))
    calls, _, _ = _run(env)
    index = _archive(env, tmp_path)
    observed, original = [], env.event_store.read_stream_page

    def read(stream_id, **kwargs):
        observed.append(stream_id)
        assert stream_id == env.graph.stream_id
        return original(stream_id, **kwargs)

    monkeypatch.setattr(env.event_store, "read_stream_page", read)
    index.refresh(operation_id=env.graph.operation_id)
    assert 40 < len(observed) <= 128
    assert len(index.search(authority=_authority("capsule-tool-worker"))["hits"]) == 2
    assert len(calls) == 1
    with sqlite3.connect(index.database_path) as db:
        assert db.execute("SELECT directory_cursor FROM execution_archive_meta").fetchone()[0] is None
        assert db.execute("SELECT COUNT(*) FROM execution_archive_targets").fetchone()[0] == 0
    for number in range(25):
        index.refresh(operation_id=f"nonexistent-{number}")
    with sqlite3.connect(index.database_path) as db:
        assert db.execute("SELECT COUNT(*) FROM execution_archive_targets").fetchone()[0] == 0


def test_targeted_refresh_paginates_many_sessions_with_one_operation_id(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    request = env.graph.snapshot().graph.items[0].request
    for number in range(18):
        session = replace(env.graph.session, session_id=f"target-session-{number}")
        graph = DurableOperationGraphAuthority(env.event_store, env.artifact_store,
            session=session, operation_id=env.graph.operation_id, resource_broker=env.broker)
        graph.create(GlobalWorkGraph(1, f"target-graph-{number}", 1, (GlobalScheduledWork(request),)),
            owner_capsule_id="capsule-rocko", created_at_ns=env.now_ns, command_id=f"target-create-{number}")
        original = env.event_store.append_command

        def append(**kwargs):
            kwargs["command_id"] += f"-target-{number}"
            return original(**kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(env.event_store, "append_command", append)
            _output(replace(env, graph=graph))
    index = _archive(env, tmp_path)
    for _ in range(40):
        index.refresh(operation_id=env.graph.operation_id)
    seen, cursor = [], None
    while True:
        page = index.search(authority=_authority("capsule-rocko"), cursor=cursor)
        seen.extend(h["record_id"] for h in page["hits"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 18


def test_dropped_records_rewinds_execution_cursors_and_restores_old_evidence(tmp_path):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    args = {"operation_id": "operation-tool-1"}
    index.refresh(**args)
    auth = _authority("capsule-tool-worker")
    before = index.search(authority=auth, filters=args)["hits"]
    assert before
    with sqlite3.connect(index.database_path) as db:
        db.execute("DROP TABLE execution_archive_records")
    index.refresh(**args)
    assert index.search(authority=auth, filters=args)["hits"] == before
