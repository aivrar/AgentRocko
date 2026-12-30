"""Wave 4: app program modes, CLI route identity, and the observability and history status reads."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace

import pytest

from agent_rocko import historical_archive as archive_module
from agent_rocko import model_route_cooling as cooling
from agent_rocko import observability as observability_module
from agent_rocko import rocko_apps_host
from agent_rocko.gateway_cli_routes import PREFIX, PROVIDERS, _login_notes, default_routes
from agent_rocko.harness_event_store import HarnessEventStore, session_stream_id
from agent_rocko.historical_archive import (
    HistoricalArchiveIndex,
    HistoricalArchiveIntegrityError,
    default_chat_history_binding,
)
from agent_rocko.inference_team_specs import normalize_inference_model_routes
from agent_rocko.model_route_switching import selection_status
from agent_rocko.observability import ObservabilityAuthority

from .test_account_model_pool import account  # noqa: F401 (fixture)
from .test_historical_archive import _append, _session
from .test_model_route_switching import setup
from .test_observability import _event


# -- app file modes ---------------------------------------------------------------------------------------------------

def _app_tree(root: Path) -> dict[str, Path]:
    files = {name: root / name for name in (
        "main.py", "bin/run", "venv/bin/python", ".venv/bin/python", "vendor/openscad/bin/openscad",
        "tools/start.sh", "tools/notes.txt", "src/data/table.csv", "data/venv/bin/python", "data/plain.txt")}
    for path in files.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    return files


def test_permission_pass_keeps_programs_runnable_and_leaves_app_data_alone(tmp_path, monkeypatch):
    root = tmp_path / "app"
    files = _app_tree(root)
    # Windows has no execute bit, so the walk is given POSIX modes.
    modes = {files["tools/start.sh"]: 0o6777, files["tools/notes.txt"]: 0o666}
    real_lstat, changed = os.lstat, {}

    def lstat(path):
        found = real_lstat(path)
        if Path(path) in modes:
            return SimpleNamespace(st_mode=stat.S_IFREG | modes[Path(path)])
        return found

    monkeypatch.setattr(rocko_apps_host.os, "lstat", lstat)
    monkeypatch.setattr(rocko_apps_host.os, "chmod", lambda path, mode: changed.__setitem__(Path(path), mode))
    rocko_apps_host._normalize_tree_permissions(root, _force_posix=True)
    for name in ("bin/run", "venv/bin/python", ".venv/bin/python", "vendor/openscad/bin/openscad", "tools/start.sh"):
        assert changed[files[name]] == 0o755, name
    for name in ("main.py", "tools/notes.txt", "src/data/table.csv"):
        assert changed[files[name]] == 0o644, name
    assert not [path for path in changed if path == root / "data" or root / "data" in path.parents]
    assert not [mode for mode in changed.values() if mode & 0o7022]


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_permission_pass_on_real_modes(tmp_path):
    root = tmp_path / "app"
    files = _app_tree(root)
    files["tools/start.sh"].chmod(0o6777)
    files["data/venv/bin/python"].chmod(0o700)
    files["data/plain.txt"].chmod(0o600)
    rocko_apps_host._normalize_tree_permissions(root)
    mode = {name: stat.S_IMODE(path.stat().st_mode) for name, path in files.items()}
    assert mode["tools/start.sh"] == mode["venv/bin/python"] == 0o755 and mode["main.py"] == 0o644
    assert (mode["data/venv/bin/python"], mode["data/plain.txt"]) == (0o700, 0o600)


# -- CLI routes -------------------------------------------------------------------------------------------------------

def test_retained_reviewer_model_without_a_reviewer_account_still_lists(account):  # noqa: F811
    pool = account.gateway
    pool._login_key = lambda row: (row["transport"], row["profile"])  # A separate sign-in for the reviewer.
    pool.snapshot()
    row = dict(next(r for r in default_routes() if r["transport"] == account.transport),
               id="old-reviewer", profile="reviewer", model="retired-model")
    ref = PREFIX + row["id"]
    pool._retained[ref] = (row, "retired-model")
    pool._save_retained()
    pool.selection_refs = lambda: {"reviewing": ref}
    status = {r["route_ref"]: r for r in pool.route_statuses()}[ref]
    assert account.transport + "/reviewer" not in pool._accounts  # The state that raised KeyError.
    assert status["account"] == account.transport + "/reviewer"
    assert status["shared_sign_in"].startswith("These models share one ")


def test_ended_capsules_do_not_keep_retired_models_in_the_pool(account):  # noqa: F811
    pool = account.gateway
    ref = pool.configured_model_routes()[-1]["route_ref"]
    capsule = SimpleNamespace(capsule_id="helper", model_route_ref=ref, status="active")
    fabric = SimpleNamespace(agent_graph=SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=[capsule])))
    pool.bind_conversations(fabric)
    pool.sync_selections()
    account.publish([account.names[0]])
    for status in ("active", "waiting", "paused", "passivated"):
        capsule.status = status
        assert ref in {r["route_ref"] for r in pool.route_statuses()}, status
    for status in ("completed", "failed", "cancelled", "archived"):
        capsule.status = status
        assert pool.selection_refs() == {}, status
    assert ref not in {r["route_ref"] for r in pool.route_statuses()}


def test_exact_models_are_labels_and_configured_rows_keep_their_strict_contract(account):  # noqa: F811
    pool = account.gateway
    rows = pool.configured_model_routes()
    assert [r["model"] for r in rows] == account.names
    assert len(normalize_inference_model_routes(rows)) == len(rows)  # Refuses any field it does not know.
    prefix = "claude-" if account.transport == "claude_agent_sdk" else ""
    display = pool.model_route_display_metadata()
    exact = [prefix + name for name in account.names]
    assert [display[r["route_ref"]]["resolved_model"] for r in rows] == exact
    status = {r["route_ref"]: r["resolved_model"] for r in pool.route_statuses()}
    assert [status[r["route_ref"]] for r in rows] == exact


def test_selection_view_shows_the_exact_model(tmp_path, account):  # noqa: F811
    fabric = setup(tmp_path / "chat")[0]
    fabric.model_route_execution_resolver = account.gateway
    prefix = "claude-" if account.transport == "claude_agent_sdk" else ""
    routes = selection_status(fabric, "rocko")["routes"]
    assert {r["model"]: r["resolved_model"] for r in routes} == {name: prefix + name for name in account.names}


def test_one_model_limit_shows_only_on_its_own_route(account, monkeypatch):  # noqa: F811
    if account.transport != "claude_agent_sdk":
        pytest.skip("Only Claude reports a limit on one model")
    seen = []
    monkeypatch.setattr(cooling, "held_note", lambda provider, model=None, origin=None:
                        seen.append(model) or ("held" if model == "claude-opus" else None))
    held = {r["model"]: r.get("held_note") for r in account.gateway.route_statuses()}
    assert {model for model, note in held.items() if note} == {"opus"}
    assert "claude-sonnet" in seen


def test_a_mark_under_the_short_name_is_still_shown(monkeypatch):
    monkeypatch.setattr(cooling, "held_note", lambda provider, model=None, origin=None:
                        "held" if model == "sonnet" else None)
    provider = PROVIDERS["claude_agent_sdk"]
    assert _login_notes(provider, "claude-sonnet-5-6", "sonnet")["held_note"] == "held"
    assert "held_note" not in _login_notes(provider, "claude-opus-5-6", "opus")


# -- observability snapshot -------------------------------------------------------------------------------------------

def _store(tmp_path, count, *, times=None, max_events=3):
    store = ObservabilityAuthority(tmp_path / "events.sqlite3", max_events=max_events, max_segments=4)
    for i in range(count):
        store.append(_event(f"e{i}", f"c{i}", observed_at_ns=(times or range(100, 100 + count))[i], measures={
            "depth": {"value": i, "unit": "count", "status": "known", "semantics": "gauge"}}))
    return store


def _traced_snapshot(store, monkeypatch, **options):
    statements, original = [], store._connection

    def connection():
        manager = original()

        class Traced:
            def __enter__(self):
                db = manager.__enter__()
                db.set_trace_callback(statements.append)
                return db

            def __exit__(self, *error):
                return manager.__exit__(*error)
        return Traced()

    with monkeypatch.context() as patch:
        patch.setattr(store, "_connection", connection)
        return store.snapshot(**options), statements


def test_snapshot_does_not_read_segments_older_than_its_window(tmp_path, monkeypatch):
    store = _store(tmp_path, 8)  # main: 100-102, obs1: 103-105, obs2: 106-107
    snapshot, statements = _traced_snapshot(store, monkeypatch, since_ns=106)
    reads = [sql for sql in statements if "GROUP BY" in sql or "SELECT * FROM" in sql and "observability_events" in sql]
    assert len(reads) == 2 and all("obs2." in sql for sql in reads)
    assert snapshot["event_count_total"] == 8 and snapshot["events_scanned"] == 2
    assert snapshot["by_domain_and_outcome"] == {"metering": {"completed": 2}}
    empty, statements = _traced_snapshot(store, monkeypatch, since_ns=10_000)
    assert empty["event_count_total"] == 8 and empty["events_scanned"] == 0 and empty["by_domain_and_outcome"] == {}
    assert not [sql for sql in statements if "GROUP BY" in sql]


def test_snapshot_keeps_the_newest_sequences_when_events_arrive_late(tmp_path, monkeypatch):
    # Sequence order and time order differ; the summary has always taken the newest sequences.
    store = _store(tmp_path, 6, times=[900, 500, 800, 100, 700, 600], max_events=100)
    monkeypatch.setattr(observability_module, "MAX_OBSERVABILITY_SUMMARY_SCAN", 3)
    snapshot = store.snapshot(since_ns=500)
    assert snapshot["summary_truncated"] and snapshot["events_scanned"] == 3
    assert snapshot["by_domain_and_outcome"] == {"metering": {"completed": 5}}
    assert snapshot["latest_gauges"]["depth"]["sequence"] == 6


def test_snapshot_queries_use_the_time_index(tmp_path, monkeypatch):
    store = _store(tmp_path, 5)
    _, statements = _traced_snapshot(store, monkeypatch, since_ns=1)
    reads = [sql for sql in statements if "occurred_at_ns" in sql and sql.lstrip().startswith("SELECT")]
    assert reads
    with store._connection() as db:
        db.execute("BEGIN")
        store._segments.attach_existing(db)
        for sql in reads:
            plan = " | ".join(row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql))
            assert "INDEX observability_events_time" in plan, (sql, plan)
            if "GROUP BY" in sql and "obs1." in sql:
                assert "COVERING INDEX observability_events_time_domain_outcome" in plan


def _index_names(path):
    db = sqlite3.connect(path)
    try:
        return {row[1] for row in db.execute("PRAGMA index_list(observability_events)")}
    finally:
        db.close()


def test_summary_index_is_on_segments_and_never_on_the_coordinator(tmp_path, monkeypatch):
    store = _store(tmp_path, 4)
    name = "observability_events_time_domain_outcome"
    segment = store._segments.path_for(1)
    assert name in _index_names(segment)
    # Earlier builds refuse an unknown index on the coordinator's event table.
    assert name not in _index_names(store.database_path)
    store.close()
    db = sqlite3.connect(segment)
    db.execute(f"DROP INDEX {name}")
    db.commit()
    db.close()
    before = store.snapshot(since_ns=1)
    monkeypatch.setattr(observability_module, "_SUMMARY_INDEX_MAX_SEGMENT_BYTES", 1)
    reopened = ObservabilityAuthority(store.database_path, max_events=3, max_segments=4)
    reopened.append(_event("e4", "c4", observed_at_ns=104))
    assert name not in _index_names(segment)  # Too large to index inside an append.
    reopened.close()
    monkeypatch.undo()
    reopened = ObservabilityAuthority(store.database_path, max_events=3, max_segments=4)
    reopened.append(_event("e5", "c5", observed_at_ns=105))
    assert name in _index_names(segment)
    assert reopened.snapshot(since_ns=1)["event_count_total"] == before["event_count_total"] + 2


def test_an_unwritable_segment_goes_without_the_summary_index(tmp_path):
    store = _store(tmp_path, 4)

    class ReadOnly:
        in_transaction = True

        def execute(self, sql, *args):
            if sql.startswith("CREATE INDEX"):
                raise sqlite3.OperationalError("attempt to write a readonly database")
            return SimpleNamespace(fetchone=lambda: (1,))

    db = ReadOnly()
    store._ensure_summary_index(db, "obs1")
    db.in_transaction = False  # SQLite rolled the caller's transaction back: that must not pass silently.
    with pytest.raises(sqlite3.OperationalError):
        store._ensure_summary_index(db, "obs1")


# -- history status ---------------------------------------------------------------------------------------------------

@pytest.fixture
def branched(tmp_path, monkeypatch):
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    archive = HistoricalArchiveIndex(store, tmp_path / "history.sqlite3")
    sessions = [_session(f"agent-{i}") for i in range(4)]
    for i, session in enumerate(sessions):
        if i:  # The first stream stays in the core file.
            store.bind_stream_branch(session_stream_id(session), f"branch-{i}")
        _append(store, session, 1, f"message {i}")
        archive.refresh(default_chat_history_binding(session_stream_id(session), session.session_id))
    monkeypatch.setattr(archive_module, "_SETTLED_FILE_NS", -1)
    reads, original = [], store.read_stream_page

    def read(stream_id, **options):
        reads.append(stream_id)
        return original(stream_id, **options)

    monkeypatch.setattr(store, "read_stream_page", read)
    return SimpleNamespace(store=store, archive=archive, sessions=sessions, reads=reads,
                           streams=[session_stream_id(s) for s in sessions])


def test_history_status_reads_an_unchanged_branch_file_once(branched):
    b = branched
    first = b.archive.status()
    assert first["ok"] and first["streams"] == first["documents"] == 4
    assert sorted(b.reads) == sorted(b.streams)
    b.reads.clear()
    assert b.archive.status() == first
    assert b.reads == [b.streams[0]]  # Only the shared core file is asked again.
    b.reads.clear()
    _append(b.store, b.sessions[2], 2, "new message")
    changed = b.archive.status()
    assert changed["pending_events"] == 1 and changed["stale"] is True
    assert sorted(b.reads) == sorted([b.streams[0], b.streams[2]])


def test_history_status_after_a_restart_opens_no_unchanged_branch(branched, monkeypatch):
    b = branched
    first = b.archive.status()
    _append(b.store, b.sessions[1], 2, "while closed")
    b.store.close()
    store = HarnessEventStore(b.store.database_path)
    opened, original = [], store._open_branch
    monkeypatch.setattr(store, "_open_branch", lambda branch: opened.append(branch) or original(branch))
    archive = HistoricalArchiveIndex(store, b.archive.database_path)
    assert archive.status() == {**first, "stale": True, "pending_events": 1}
    assert set(opened) == {"branch-1"}
    archive.purge_streams([b.streams[2]])
    with sqlite3.connect(archive.database_path) as db:
        saved = {row[0] for row in db.execute("SELECT stream_id FROM historical_verified_boundaries")}
    assert saved == {b.streams[1], b.streams[3]}


def test_history_status_works_while_its_results_cannot_be_saved(branched):
    b = branched
    writer = sqlite3.connect(b.archive.database_path, isolation_level=None)
    try:
        writer.execute("BEGIN IMMEDIATE")
        first = b.archive.status()
        assert first["ok"] and len(b.archive._unsaved_boundaries) == 3
        writer.execute("ROLLBACK")
    finally:
        writer.close()
    assert b.archive.status() == first and not b.archive._unsaved_boundaries


def test_history_status_does_not_rely_on_a_file_changed_just_now(branched, monkeypatch):
    monkeypatch.setattr(archive_module, "_SETTLED_FILE_NS", 3_600_000_000_000)
    branched.archive.status()
    branched.reads.clear()
    branched.archive.status()
    assert sorted(branched.reads) == sorted(branched.streams)


@pytest.mark.parametrize("column", ["indexed_head_hash", "stream_head_hash"])
def test_history_status_still_rejects_a_changed_index_after_a_good_read(branched, column):
    branched.archive.status()
    with sqlite3.connect(branched.archive.database_path) as db:
        db.execute(f"UPDATE historical_streams SET {column}=? WHERE stream_id=?", ("0" * 64, branched.streams[3]))
    with pytest.raises(HistoricalArchiveIntegrityError):
        branched.archive.status()


def test_history_status_asks_the_store_again_about_a_purged_stream(branched):
    branched.archive.status()
    branched.reads.clear()
    branched.store.purge_branch("branch-1")
    with pytest.raises(Exception):
        branched.archive.status(stream_id=branched.streams[1])
    assert branched.reads == [branched.streams[1]]
