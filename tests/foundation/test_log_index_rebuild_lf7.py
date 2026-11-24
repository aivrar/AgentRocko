"""lf7: the index rebuild after a format change. An index of another format (here one an lf1.1 build left: its schema
string and failure rules' hash differ) is rebuilt as planned: said as a rebuild with the old and new format, counted as
no failure, starts where the old index stood (its floors; the files it had read whole below them are not read
again) and reaches caught_up with both stores read. With the logs three times the cap the trim ends just under it. An unreadable index is still a failure: its row says the class and a fixed code, never the
message. Real log files and a real index (no AR file); rows like live's: tasks, failures, both stores, some past the
history days."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from agent_rocko import log_index as li
from agent_rocko.log_index import LogIndex

OLD_FORMAT = "lf1.1:0123456789ab"


class Said:
    def __init__(self):
        self.rows = []

    def __call__(self, event_type, message, details):
        self.rows.append((event_type, message, details))

    def of(self, event_type):
        return [details for kind, _, details in self.rows if kind == event_type]


def _lines(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def _live_like(root, now_ns, count, history_ns, start=0):
    """Rows like live's in both stores: a task's rows, a failed call now and then, every tenth one past the history."""
    main, reads = [], []
    for n in range(start, start + count):
        occurred = now_ns - history_ns - 10**9 if n % 10 == 0 else now_ns - (count - n) * 10**6
        main.append({"event_id": f"m{n}", "occurred_at_ns": occurred, "level": "INFO" if n % 7 else "WARNING",
                     "component": "cli-job", "event_type": "cli_job.step_failed" if n % 7 == 0 else "cli_job.step",
                     "outcome": "failed" if n % 7 == 0 else "observed", "message": "step " + "x" * 300,
                     "correlation": {"workflow_id": f"wf-{n % 5}", "operation_id": f"op-{n}"},
                     "details": {"error_code": "route_timeout"} if n % 7 == 0 else {}})
        reads.append({"event_id": f"r{n}", "occurred_at_ns": now_ns - (count - n) * 10**6, "level": "INFO",
                      "component": "ui", "event_type": "ui.request.completed", "outcome": "observed",
                      "message": "read done", "correlation": {"request_id": f"rq-{n}"}})
    _lines(root / "operations.jsonl", main)
    _lines(root / "reads" / "operations.jsonl", reads)


def _stores(index):
    db = sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)
    try:
        return dict(db.execute("SELECT store, COUNT(*) FROM rows GROUP BY store").fetchall())
    finally:
        db.close()


def _old_index(index):
    """An index as an older build left it: the same tables, rows in them, another format string."""
    index.run_pass()
    index.stop()
    index._close()
    db = sqlite3.connect(index.path)
    db.execute("UPDATE meta SET value=? WHERE key='schema'", (OLD_FORMAT,))
    db.commit()
    db.close()


def _until_caught_up(index, said, passes=50):
    for _ in range(passes):
        index.run_pass()
        if said.of("log_index.caught_up"):
            return True
    return False


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "logs"
    folder.mkdir()
    return folder


def test_a_format_change_is_a_rebuild_not_a_failure_and_reaches_caught_up(root, monkeypatch):
    now = time.time_ns()
    first = LogIndex(root)
    _live_like(root, now, 200, first.history_ns)
    first.run_pass()
    old_floor = LogIndex._floors(first._connect())["main"]  # Its rows past the history days raised it.
    _old_index(first)
    said = Said()
    index = LogIndex(root, report=said)
    assert _until_caught_up(index, said)
    rebuilt = said.of("log_index.rebuilt")
    starts = rebuilt[0]["starts_ns"]
    assert rebuilt == [{"reason": "format_changed", "format_was": OLD_FORMAT, "format_now": li.INDEX_SCHEMA,
                        "standing": "carried", "starts_ns": starts, "files_not_read_again": 0,
                        "ties_carried": rebuilt[0]["ties_carried"]}]
    assert list(starts) == ["main"] and starts["main"] >= old_floor, "main from its floor or the history days; reads had none"
    assert index._failures == {}, "a planned rebuild is not a failure"
    monkeypatch.setattr(li, "REPORT_SECONDS", 0.0)
    index._report_failures()
    assert said.of("log_index.failures") == []
    assert _stores(index) == {"main": 180, "reads": 200}, "both stores read; rows past the history left out"
    assert index._floors(index._connect())["main"] == starts["main"]


def test_logs_three_times_the_cap_end_just_under_it_with_the_newest_rows(root):
    now = time.time_ns()
    said = Said()
    index = LogIndex(root, report=said)
    _live_like(root, now, 2000, index.history_ns)
    index.run_pass()
    used = LogIndex._used_bytes(index._connect())
    index.stop()
    index._close()
    index.path.unlink()
    said = Said()
    index = LogIndex(root, report=said)
    index.cap_bytes = used // 3  # The logs hold about three times what the index may keep, as live's do.
    assert _until_caught_up(index, said)
    assert index._trimmed["over_cap"] == 0 and not said.of("log_index.trimmed"), "bf3 (R1): no trim before caught_up"
    for _ in range(50):  # bf3 (R1): the trim runs in the passes after caught_up.
        index.run_pass()
        if index._trim is None and LogIndex._used_bytes(index._connect()) <= index.cap_bytes:
            break
    db = index._connect()
    left = LogIndex._used_bytes(db)
    assert index.cap_bytes // 2 < left <= index.cap_bytes, "under the cap, and not run on toward empty"
    kept = dict(db.execute("SELECT store, COUNT(*) FROM rows GROUP BY store").fetchall())
    assert kept.get("main") and kept.get("reads")
    newest = db.execute("SELECT max(occurred_ns) FROM rows WHERE store='main'").fetchone()[0]
    assert newest == now - 10**6, "the newest rows stay; the oldest went"
    assert sum(details["over_cap"] for details in said.of("log_index.trimmed")) + index._trimmed["over_cap"] > 0


@pytest.mark.parametrize("damage, error, code", [
    ("garbage", "DatabaseError", "SQLITE_NOTADB"),
    ("no_schema_row", "ValueError", "schema_missing"),
])
def test_an_unreadable_index_is_a_failure_whose_row_says_class_and_code(root, damage, error, code):
    now = time.time_ns()
    said = Said()
    index = LogIndex(root, report=said)
    _live_like(root, now, 20, index.history_ns)
    index.path.parent.mkdir(parents=True)
    if damage == "garbage":
        index.path.write_bytes(b"not a database at all " * 100)
    else:
        db = sqlite3.connect(index.path)
        db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.commit()
        db.close()
    assert _until_caught_up(index, said)
    rebuilt = said.of("log_index.rebuilt")
    assert rebuilt == [{"reason": "unreadable", "error": error, "code": code}]
    assert "not a database" not in repr(said.rows) and "no schema" not in repr(said.rows), "never the message"
    assert index._failures == {"rebuild:" + error: 1}
    assert _stores(index) == {"main": 18, "reads": 20}


def _rotated_logs(root, rows):
    """Real logs that rotate: many archives in each store, every row written now."""
    from agent_rocko.operation_debug_log import OperationDebugLog
    logs = [OperationDebugLog(root, max_file_bytes=20000, max_record_bytes=4000, retained_archives=64),
            OperationDebugLog(root / "reads", max_file_bytes=20000, max_record_bytes=4000, retained_archives=64)]
    for n in range(rows):
        for log, kind in zip(logs, ("cli_job.step", "ui.request.completed")):
            log.emit(level="INFO", event_type=kind, component="t", message="row " + str(n) + " " + "x" * 500,
                     correlation={"workflow_id": "wf-" + str(n % 5), "operation_id": "op-" + str(n)})
    return logs


def _ids_from(index, floors):
    db = sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)
    try:
        return {(store, event_id) for store, event_id, occurred in db.execute(
            "SELECT store, event_id, occurred_ns FROM rows") if occurred >= floors[store]}
    finally:
        db.close()


def test_a_format_change_rebuild_starts_at_the_old_floors_and_reaches_caught_up(root):
    _rotated_logs(root, 300)
    old = LogIndex(root)
    old.run_pass()
    old.cap_bytes = LogIndex._used_bytes(old._connect()) // 3  # The logs hold three times the cap, as live's do.
    for _ in range(3):
        old.run_pass()
    db = old._connect()
    floors = LogIndex._floors(db)
    assert set(floors) == {"main", "reads"}
    span_before = old.span(["main", "reads"])
    old_rows = [(store, event_id, occurred) for store, event_id, occurred in sqlite3.connect(
        f"file:{old.path.as_posix()}?mode=ro", uri=True).execute("SELECT store, event_id, occurred_ns FROM rows")]
    below = sum(1 for store, name in db.execute("SELECT store, name FROM files WHERE complete=1")
                if (li.archive_stamp_ns(Path(name)) or floors[store]) < floors[store])
    ties_before = db.execute("SELECT COUNT(*) FROM task_links").fetchone()[0]
    # The first row's tie: its row left with the cap, its file is not read again; the tie stays (live :724).
    assert db.execute("SELECT COUNT(*) FROM rows WHERE event_id IN (SELECT event_id FROM rows WHERE "
                      "message_folded LIKE 'row 0 %')").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM task_links WHERE a='op-0' OR b='op-0'").fetchone()[0] == 1
    all_files = db.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    assert 0 < below < all_files
    cap = old.cap_bytes
    _old_index(old)

    said = Said()
    index = LogIndex(root, report=said)
    index.cap_bytes = cap
    assert _until_caught_up(index, said)
    assert said.of("log_index.rebuilt") == [{"reason": "format_changed", "format_was": OLD_FORMAT,
                                              "format_now": li.INDEX_SCHEMA, "standing": "carried",
                                              "starts_ns": floors, "files_not_read_again": below,
                                              "ties_carried": ties_before}]
    caught = said.of("log_index.caught_up")[0]
    assert caught["rows"] == caught["backfill_rows_read"], "caught_up counts what this build read"
    expanded, _, _ = index.expand([(None, "op-0")])
    assert ("workflow_id", "wf-0") in expanded, "a tie whose row is in a file not read again still expands"
    assert caught["backfill_files_read"] == all_files - below, "the files wholly below the floors were not read"
    assert index._failures == {}
    span = index.span(["main", "reads"])
    now_floors = {store: span[store]["floor_ns"] for store in ("main", "reads")}
    for store in ("main", "reads"):  # What logs.read decides from (floor, how far back the logs reach).
        assert now_floors[store] >= span_before[store]["floor_ns"], "never below where the old index stood"
        assert span[store]["logs_from_ns"] == span_before[store]["logs_from_ns"]
    promised = {(store, event_id) for store, event_id, occurred in old_rows if occurred >= now_floors[store]}
    assert promised and promised <= _ids_from(index, now_floors), \
        "every row at or above the new floors that the old index had is in the index again"


def test_an_old_floor_older_than_the_history_days_starts_at_the_history_days(root):
    now = [time.time_ns()]
    first = LogIndex(root)
    _live_like(root, now[0], 20, first.history_ns)
    first.run_pass()
    first._connect().execute("INSERT OR REPLACE INTO meta(key, value) VALUES('floor:main', '1')")  # Long ago.
    _old_index(first)
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: now[0])
    assert _until_caught_up(index, said)
    assert said.of("log_index.rebuilt")[0]["starts_ns"] == {"main": now[0] - index.history_ns}
    assert _stores(index) == {"main": 18, "reads": 20}


def _made_old(root, change=None, schema=OLD_FORMAT):
    """An old index over real logs, changed by `change(db)` as a damaged or odd older build might have left it."""
    now = time.time_ns()
    first = LogIndex(root)
    _live_like(root, now, 40, first.history_ns)
    _old_index(first)  # Its last pass, then closed.
    db = sqlite3.connect(first.path, isolation_level=None)
    if change is not None:
        change(db)
    db.execute("UPDATE meta SET value=? WHERE key='schema'", (schema,))
    db.close()
    return now


def _files_without(column):
    def change(db):
        db.execute("DROP TABLE files")
        db.execute("CREATE TABLE files(file_id INTEGER PRIMARY KEY, store TEXT, identity TEXT, name TEXT, "
                   "offset INTEGER, complete INTEGER, rows INTEGER" + ("" if column == "oldest_ns" else
                                                                      ", oldest_ns INTEGER") + ")")
        if column == "identity_value":
            db.execute("INSERT INTO files(store, identity, name, offset, complete, rows, oldest_ns) "
                       "VALUES('main', NULL, 'operations.jsonl', 0, 1, 0, 1)")
    return change


@pytest.mark.parametrize("damage, error", [("oldest_ns", "OperationalError"), ("identity_value", "_BadStanding")])
def test_a_standing_that_cannot_be_read_is_a_plain_rebuild_that_says_so(root, damage, error):
    _made_old(root, _files_without(damage))
    said = Said()
    index = LogIndex(root, report=said)
    assert _until_caught_up(index, said)
    assert said.of("log_index.rebuilt") == [{"reason": "format_changed", "format_was": OLD_FORMAT,
                                              "format_now": li.INDEX_SCHEMA, "standing": "unread", "error": error,
                                              "starts_ns": {}, "files_not_read_again": 0, "ties_carried": 0}]
    assert index._failures == {"standing:_BadStanding": 1}
    assert _stores(index) == {"main": 36, "reads": 40}


def test_a_carry_that_fails_after_the_new_schema_is_a_plain_rebuild_that_says_so(root, monkeypatch):
    _made_old(root)
    said = Said()
    index = LogIndex(root, report=said)

    def broken(*args):
        raise RuntimeError("a carry that broke")
    monkeypatch.setattr(index, "_start_where_it_stood", broken)
    assert _until_caught_up(index, said)
    assert said.of("log_index.rebuilt") == [{"reason": "format_changed", "format_was": OLD_FORMAT,
                                              "format_now": li.INDEX_SCHEMA, "standing": "carry_failed",
                                              "error": "RuntimeError", "starts_ns": {}, "files_not_read_again": 0,
                                              "ties_carried": 0}]
    assert "a carry that broke" not in repr(said.rows)
    assert index._failures == {"standing:RuntimeError": 1}
    assert _stores(index) == {"main": 36, "reads": 40}


def test_an_old_floor_later_than_the_clock_is_ignored(root):
    now = [time.time_ns()]
    _made_old(root, lambda db: db.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES('floor:reads', ?)", (str(now[0] + 10**15),)))
    said = Said()
    index = LogIndex(root, report=said, clock=lambda: now[0])
    assert _until_caught_up(index, said)
    starts = said.of("log_index.rebuilt")[0]["starts_ns"]
    assert "reads" not in starts, "a floor in the future is no standing: reads starts from the history days"
    assert _stores(index)["reads"] == 40


@pytest.mark.parametrize("found, said_as", [(OLD_FORMAT, OLD_FORMAT), ("340a.2", "other"),
                                            ("sk-live-0123456789abcdef", "other"), ("lf1.1:NOTHEX", "other")])
def test_format_was_is_said_only_in_the_format_id_s_shape(root, found, said_as):
    _made_old(root, schema=found)
    said = Said()
    index = LogIndex(root, report=said)
    index.run_pass()
    assert said.of("log_index.rebuilt")[0]["format_was"] == said_as


def test_ties_alone_over_the_cap_keep_the_rows_and_say_it_once(root):
    now = time.time_ns()
    said = Said()
    index = LogIndex(root, report=said)
    _live_like(root, now, 2000, index.history_ns)
    index.run_pass()
    db = index._connect()
    rows_used = LogIndex._used_bytes(db)
    db.execute("BEGIN")
    db.executemany("INSERT INTO task_links(a, a_kind, b, b_kind, seen_ns) VALUES(?,?,?,?,?)",
                   [("w" + str(n) + "x" * 200, "workflow_id", "o" + str(n) + "y" * 200, "operation_id", now)
                    for n in range(20000)])
    db.execute("COMMIT")
    used = LogIndex._used_bytes(db)
    index.cap_bytes = (used - rows_used) // 2  # The ties alone are twice the cap: no removal of rows can reach it.
    index.run_pass()
    left = db.execute("SELECT COUNT(*) FROM rows").fetchone()[0]
    assert left > 0, "the rows stay"
    for _ in range(3):
        index.run_pass()
    assert db.execute("SELECT COUNT(*) FROM rows").fetchone()[0] == left, "later passes remove no more rows"
    assert index._failures == {"cap:_CapNotRows": 1}, "said once in the report period, not per pass"


def test_an_idle_index_at_its_cap_whose_only_new_rows_are_its_own_trimmed_rows_goes_quiet(root, monkeypatch):
    """Item 7: each trimmed row is written to the log (as cli.py's report does) and read back by the next pass. One pass
    stands for one report period. The trim frees whole pages, the small row fits in what it freed: no row feeds another."""
    import uuid
    written = []

    def report(event_type, message, details):
        row = {"event_id": uuid.uuid4().hex, "occurred_at_ns": time.time_ns(), "level": "INFO",
               "component": "operation-log.index", "event_type": event_type, "outcome": "observed",
               "message": message, "correlation": {}, "details": details}
        with (root / "operations.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")
        written.append(event_type)

    index = LogIndex(root, report=report)
    _live_like(root, time.time_ns(), 2000, index.history_ns)
    index.run_pass()
    index._caught_up_said = True
    index.cap_bytes = LogIndex._used_bytes(index._connect()) - 4096  # One page over: a first trim, a first row.
    monkeypatch.setattr(li, "REPORT_SECONDS", 0.0)
    per_window = []
    for _ in range(4):
        before = written.count("log_index.trimmed")
        for _ in range(50):
            index.run_pass()
            index._report_trimmed()
        per_window.append(written.count("log_index.trimmed") - before)
    assert per_window[0] >= 1 and per_window[1:] == [0, 0, 0], per_window
