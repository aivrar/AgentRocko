"""Source340a (baby step 6, build 2): the log search index.

What each test holds: the index reads both logs (main and reads) from real log files that real OperationDebugLog
objects wrote, follows a rotated file by its identity (live -> .pending -> .gz is one file, read once), drops the rows
of a file the log removed, is rebuilt when it is unreadable or of another schema, never takes the log's process lock,
counts its failures and reports them at most once a minute, and ties task IDs (rows with two IDs, ids.linked rows).
A log's sink for the index only sets a flag. Passes run on the test's thread (run_pass) unless a test starts the
thread.
"""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
import sys
import threading
import time

import pytest

from agent_rocko import log_index as li
from agent_rocko.log_index import LogIndex, row_ids_and_links, store_files
from agent_rocko.operation_debug_log import OperationDebugLog, link_ids, task_ids

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="flock semantics")


def _emit(log, event_type="test.row", message="a row", **values):
    return log.emit(level=values.pop("level", "INFO"), event_type=event_type, component=values.pop("component", "t"),
                    message=message, **values)


def _first_catch_up(index, timeout=10):
    """Source342a (fix Y3): until its first catch-up, catch_up() answers at once; wait for that one first."""
    deadline = time.monotonic() + timeout
    while not index.status().get("caught_up") and time.monotonic() < deadline:
        time.sleep(0.02)
    return index.catch_up(timeout)


def _rows(index):
    db = sqlite3.connect(index.path)
    try:
        return [row[0] for row in db.execute("SELECT event_type FROM rows ORDER BY occurred_ns")]
    finally:
        db.close()


@pytest.fixture
def logs(tmp_path):
    main = OperationDebugLog(tmp_path / "logs", max_file_bytes=4000, max_record_bytes=1500)
    reads = OperationDebugLog(tmp_path / "logs" / "reads")
    return main, reads


def test_both_logs_are_indexed_and_searchable(logs):
    main, reads = logs
    _emit(main, "cli_job.run_started", correlation={"workflow_id": "wf-1"})
    _emit(reads, "ui.request.completed", message="read done")
    index = LogIndex(main.log_root)
    index.run_pass()
    found, more, late = index.search(stores=["main", "reads"], since_ns=None, until_ns=None, limit=10)
    assert [row["event_type"] for row in found] == ["cli_job.run_started", "ui.request.completed"]
    assert not more and not late
    only_main, _, _ = index.search(stores=["main"], since_ns=None, until_ns=None, limit=10)
    assert [row["event_type"] for row in only_main] == ["cli_job.run_started"]
    assert found[0] == json.loads((main.log_root / "operations.jsonl").read_text(encoding="utf-8").splitlines()[0])


def test_a_rotated_file_is_followed_by_its_identity_and_read_once(logs):
    main, _ = logs
    index = LogIndex(main.log_root)
    _emit(main, "early.row", details={"pad": "x" * 600})
    index.run_pass()  # The live file, read up to its last whole line.
    for number in range(12):  # Rotates (4000-byte files): the live file becomes .pending, then .gz.
        _emit(main, "later.row", details={"pad": "x" * 600, "n": number})
    assert main.settle(10)
    assert list(main.log_root.glob("operations.*.jsonl.gz"))
    index.run_pass()
    names = _rows(index)
    assert names.count("early.row") == 1, "the renamed file was not read a second time"
    assert names.count("later.row") == 12
    db = sqlite3.connect(index.path)
    try:
        identities = [row[0] for row in db.execute("SELECT identity FROM files")]
    finally:
        db.close()
    assert len(identities) == len(set(identities)) == len(store_files(main.log_root))


def test_a_file_the_log_removed_takes_its_rows_with_it(logs):
    main, _ = logs
    for number in range(12):
        _emit(main, "row", details={"pad": "x" * 600, "n": number})
    assert main.settle(10)
    index = LogIndex(main.log_root)
    index.run_pass()
    before = len(_rows(index))
    oldest = sorted(main.log_root.glob("operations.*.jsonl.gz"))[0]
    with gzip.open(oldest, "rt", encoding="utf-8") as stream:
        removed = sum(1 for line in stream if line.strip())
    oldest.unlink()
    index.run_pass()
    assert len(_rows(index)) == before - removed


@pytest.mark.parametrize("damage", ["garbage", "other_schema"])
def test_an_unreadable_or_old_index_is_deleted_and_built_again_with_a_row(logs, damage):
    main, _ = logs
    _emit(main, "kept.row")
    said = []
    index = LogIndex(main.log_root, report=lambda event_type, message, details: said.append(event_type))
    index.path.parent.mkdir(parents=True)
    if damage == "garbage":
        index.path.write_bytes(b"not a database at all" * 100)
    else:
        db = sqlite3.connect(index.path)
        db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO meta VALUES('schema', 'older')")
        db.commit()
        db.close()
    index.run_pass()
    assert "log_index.rebuilt" in said
    assert _rows(index) == ["kept.row"], "nothing is lost: the logs hold every row"


@POSIX
def test_a_pass_never_takes_the_log_s_process_lock(logs):
    """The log's writer holds operations.lock (flock) while it rotates; the index reads anyway, and finishes."""
    import fcntl
    main, _ = logs
    _emit(main, "row")
    descriptor = os.open(main.lock_path, os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        done = threading.Event()
        index = LogIndex(main.log_root)
        worker = threading.Thread(target=lambda: (index.run_pass(), done.set()), daemon=True)
        worker.start()
        assert done.wait(10), "the pass waited on the log's lock"
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
    assert _rows(index) == ["row"]


def test_the_log_s_sink_only_wakes_the_index_and_a_write_never_touches_it(logs):
    main, _ = logs
    index = LogIndex(main.log_root)
    main.add_record_sink(index.wake)
    _emit(main, "row")
    assert index._wake.is_set() and not index.path.exists(), "no index work on the writer's thread"


def test_failures_are_counted_and_reported_at_most_once_a_minute(logs, monkeypatch):
    main, _ = logs
    _emit(main, "row")
    said = []
    index = LogIndex(main.log_root, report=lambda event_type, message, details: said.append((event_type, details)))

    def broken(*_args, **_kwargs):
        raise OSError("disk trouble")
    monkeypatch.setattr(index, "_index_file", broken)
    for _ in range(3):
        index.run_pass()
        index._report_failures()
    reports = [details for event_type, details in said if event_type == "log_index.failures"]
    assert len(reports) == 1 and reports[0]["total"] == 1 and reports[0]["failures"] == {"file:OSError": 1}
    index._failures_reported_at -= li.REPORT_SECONDS + 1  # A minute later.
    index._report_failures()
    reports = [details for event_type, details in said if event_type == "log_index.failures"]
    assert len(reports) == 2 and reports[1]["total"] == 2


def test_a_failing_report_or_index_never_reaches_a_log_write(logs):
    main, _ = logs
    index = LogIndex(main.log_root, report=lambda *_: (_ for _ in ()).throw(RuntimeError("no")))
    main.add_record_sink(index.wake)
    index._failures["pass:OSError"] = 1
    index._report_failures()  # The report raises inside; nothing escapes.
    assert _emit(main, "row")["event_type"] == "row"


def test_task_ids_are_tied_by_rows_with_two_ids_and_by_link_rows(logs):
    main, _ = logs
    with task_ids(operation_id="op-chat", invocation_id="call-1"):
        _emit(main, "tool.called")
    link_ids(main, link="workflow_started_by_tool_call", component="t", ids={"operation_id": "op-chat"},
             parent={"invocation_id": "call-1"}, child={"workflow_id": "wf-1", "run_id": "run-1"})
    _emit(main, "round.started", correlation={"workflow_id": "wf-1", "operation_id": "op-round-0"})
    with task_ids(operation_id="op-round-0", job_id="job-7"):
        _emit(main, "cli_job.run_started")
    _emit(main, "unrelated", correlation={"workflow_id": "wf-other"})
    index = LogIndex(main.log_root)
    index.run_pass()
    found, cut, late = index.expand([(None, "call-1")])
    values = {value for _, value in found}
    assert {"op-chat", "wf-1", "run-1", "op-round-0", "job-7"} <= values and "wf-other" not in values
    assert not cut and not late
    assert ("workflow_id", "wf-1") in found and ("job_id", "job-7") in found, "each tie keeps its kind"
    rows, _, _ = index.search(stores=["main"], since_ns=None, until_ns=None, task_pairs=found, limit=50)
    assert {row["event_type"] for row in rows} == {"tool.called", "ids.linked", "round.started",
                                                    "cli_job.run_started"}
    assert index.kinds(["wf-1"]) == {"wf-1": ["workflow_id"]}


def test_qualifiers_and_shared_kinds_are_never_followed():
    ids, links = row_ids_and_links({"correlation": {"workflow_id": "wf", "workload_id": "edit", "attempt": 1,
                                                    "session_id": "s", "capsule_id": "c"}})
    assert ids == [("workflow_id", "wf")] and links == []


def test_rows_older_than_the_history_days_leave_the_index(logs, monkeypatch):
    main, _ = logs
    _emit(main, "old.row")
    time.sleep(0.01)
    _emit(main, "new.row")
    monkeypatch.setenv("AR_LOG_HISTORY_DAYS", "1")
    rows = [json.loads(line) for line in main.path.read_text(encoding="utf-8").splitlines()]
    between = rows[0]["occurred_at_ns"] + (rows[1]["occurred_at_ns"] - rows[0]["occurred_at_ns"]) // 2
    now = between + 86400 * 10**9  # One day after a moment between the two rows.
    said = []
    index = LogIndex(main.log_root, report=lambda event_type, message, details: said.append(event_type),
                     clock=lambda: now)
    index.run_pass()
    assert _rows(index) == ["new.row"]


def test_a_search_waits_for_a_pass_that_started_after_it_asked(logs):
    main, _ = logs
    index = LogIndex(main.log_root)
    main.add_record_sink(index.wake)
    index.start()
    try:
        _emit(main, "first.row")
        assert _first_catch_up(index, 5)
        _emit(main, "just.written")
        assert index.catch_up(5)
        assert "just.written" in _rows(index) and index.status()["complete"]
    finally:
        index.stop()


def test_the_index_lives_beside_the_logs_and_the_log_never_lists_it(logs):
    main, _ = logs
    index = LogIndex(main.log_root)
    _emit(main, "row")
    index.run_pass()
    assert index.path == main.log_root / "index" / "log-index.sqlite3"
    assert all(path.parent == main.log_root for path in main._archives())


# --- Fix round (R4-R9) --------------------------------------------------------------------------------------------------

def test_a_file_that_can_t_be_read_leaves_the_store_behind_and_nothing_is_forgotten(logs, monkeypatch):
    main, _ = logs
    for number in range(12):
        _emit(main, "row", details={"pad": "x" * 600, "n": number})
    assert main.settle(10)
    index = LogIndex(main.log_root)
    index.run_pass()
    before = len(_rows(index))
    real = index._index_file

    def one_fails(db, store, path, identity):
        if path.name.endswith(".gz"):
            raise zlib_error("bad gzip")
        return real(db, store, path, identity)
    zlib_error = __import__("zlib").error
    monkeypatch.setattr(index, "_index_file", one_fails)
    sorted(main.log_root.glob("operations.*.jsonl.gz"))[0].unlink()  # Gone, but this pass can't be sure of it.
    index.run_pass()
    assert index._behind["main"] >= 1 and len(_rows(index)) == before, "nothing forgotten in a pass with errors"
    monkeypatch.setattr(index, "_index_file", real)
    index.run_pass()
    assert index._behind["main"] == 0 and len(_rows(index)) < before


def test_a_line_longer_than_a_chunk_is_skipped_to_its_newline_and_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(li, "CHUNK_BYTES", 256)
    root = tmp_path / "logs"
    root.mkdir()
    good = [json.dumps({"event_id": f"e{n}", "occurred_at_ns": time.time_ns() + n, "event_type": f"row.{n}",
                        "correlation": {}}) for n in range(3)]
    (root / "operations.jsonl").write_text(good[0] + "\n" + "x" * 1000 + "\n" + good[1] + "\n" + good[2] + "\n",
                                           encoding="utf-8")
    index = LogIndex(root)
    index.run_pass()
    assert _rows(index) == ["row.0", "row.1", "row.2"] and index._behind["main"] == 0
    assert index._failures.get("oversize_line:ValueError") == 1


def test_a_first_line_that_can_t_be_read_counts_as_behind(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    (root / "operations.jsonl").write_bytes(b"no newline yet and longer than nothing")
    index = LogIndex(root)
    index.run_pass()
    assert index._behind["main"] == 1 and not index.status()["complete"]


def test_an_asked_pass_starts_at_once(logs):
    main, _ = logs
    index = LogIndex(main.log_root)
    main.add_record_sink(index.wake)
    index.start()
    try:
        assert _first_catch_up(index, 5)
        for number in range(3):
            _emit(main, "row." + str(number))  # A wake: the 1 s gap applies to it, not to a search.
            started = time.monotonic()
            assert index.catch_up(5)
            assert time.monotonic() - started < li.MIN_PASS_GAP_SECONDS, "a search did not wait for the gap"
        assert _rows(index)[-1] == "row.2"
    finally:
        index.stop()


def test_correlation_ids_are_searched_in_sql_and_other_keys_after(logs):
    main, _ = logs
    _emit(main, "a", correlation={"workflow_id": "wf-1", "attempt": 1})
    _emit(main, "b", correlation={"workflow_id": "wf-1", "attempt": 2})
    _emit(main, "c", correlation={"workflow_id": "wf-2", "attempt": 1})
    index = LogIndex(main.log_root)
    index.run_pass()
    names = lambda found: [row["event_type"] for row in found[0]]  # noqa: E731
    assert names(index.search(stores=["main"], since_ns=None, until_ns=None, limit=9,
                              correlation={"workflow_id": "wf-1"})) == ["a", "b"]
    assert names(index.search(stores=["main"], since_ns=None, until_ns=None, limit=9,
                              correlation={"workflow_id": "wf-1", "attempt": 2})) == ["b"]
    where, _ = LogIndex._where(["main"], None, None, None, None, None, None, None, None, None, [("workflow_id", "w")])
    assert "row_ids" in where


def test_every_index_query_stops_at_its_time_budget_and_says_so(logs, monkeypatch):
    main, _ = logs
    for number in range(50):
        _emit(main, "row", correlation={"workflow_id": "wf-" + str(number)})
    index = LogIndex(main.log_root)
    index.run_pass()
    monkeypatch.setattr(li, "QUERY_BUDGET_SECONDS", -1.0)  # Already out of time.
    with pytest.raises(li.IndexTimeout):  # Fix Z1 (Source345a): out of time with nothing found, the caller scans.
        index.search(stores=["main"], since_ns=None, until_ns=None, limit=100)
    with pytest.raises(li.IndexTimeout):
        index.event_types(stores=["main"], since_ns=None, until_ns=None, prefix=None, limit=10)
    _, cut, late = index.expand([(None, "wf-1")])
    assert cut and late


def test_the_cap_counts_pages_in_use_and_trims_oldest_by_time_with_a_floor(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    now = time.time_ns()
    # Written out of time order: the oldest by time is the last line, so insertion order is not the trim order.
    lines = [{"event_id": "e" + str(n), "occurred_at_ns": now - (100 - n) * 10**6, "event_type": "row." + str(n),
              "correlation": {}, "message": "m" * 2000} for n in range(1, 600)]
    lines.append({"event_id": "e0", "occurred_at_ns": now - 10**9, "event_type": "row.oldest", "correlation": {},
                  "message": "m"})
    (root / "operations.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    index = LogIndex(root)
    index.run_pass()
    db = index._connect()
    used = LogIndex._used_bytes(db)
    index.cap_bytes = used * 3 // 4
    index.run_pass()
    assert LogIndex._used_bytes(db) <= index.cap_bytes
    left = _rows(index)
    assert "row.oldest" not in left and "row.1" not in left and left[-1] == "row.599", "the oldest by time went first"
    assert len(left) > 200, "trimming stopped near the cap, not at an empty index"
    floor = LogIndex._floors(db)["main"]
    kept_times = [row[0] for row in db.execute("SELECT occurred_ns FROM rows")]
    assert min(kept_times) >= floor > now - 10**9
    span = index.span(["main"])["main"]
    assert span["floor_ns"] == floor and span["logs_from_ns"] == now - 10**9
    # lf7 (item 4): a cap no removal of rows can reach keeps the rows (what is over is not rows) and is counted
    # once; it ran on to an empty index before.
    index.cap_bytes = 0
    index.run_pass()
    index.run_pass()
    assert _rows(index) and index._failures == {"cap:_CapNotRows": 1}


def test_ties_keep_their_kinds_and_a_tie_in_use_does_not_age_out(logs, monkeypatch):
    main, _ = logs
    _emit(main, "first", correlation={"workflow_id": "x", "operation_id": "op-a"})
    _emit(main, "other", correlation={"request_id": "x", "operation_id": "op-b"})  # The same value, another kind.
    index = LogIndex(main.log_root)
    index.run_pass()
    found, _, _ = index.expand([("operation_id", "op-a")])
    assert ("workflow_id", "x") in found and ("operation_id", "op-b") not in found
    asked, _, _ = index.expand([(None, "x")])  # The asked ID has no kind: any kind.
    assert {("operation_id", "op-a"), ("operation_id", "op-b")} <= set(asked)
    db = index._connect()
    seen = dict(((a, b), when) for a, b, when in db.execute("SELECT a, b, seen_ns FROM task_links"))
    _emit(main, "again", correlation={"workflow_id": "x", "operation_id": "op-a"})
    index.run_pass()
    refreshed = dict(((a, b), when) for a, b, when in db.execute("SELECT a, b, seen_ns FROM task_links"))
    assert refreshed[("x", "op-a")] > seen[("x", "op-a")], "seen again: its time moved on"
    assert refreshed[("op-b", "x")] == seen[("op-b", "x")]


def test_backfill_yields_at_pass_deadline_and_releases_transaction_during_breathe(tmp_path, monkeypatch):
    import agent_rocko.log_index as li

    main = OperationDebugLog(tmp_path / "biglogs", max_file_bytes=1024 * 1024, max_record_bytes=4096)
    for i in range(120):
        _emit(main, "test.backfill.row", message=f"row-{i:04d} " + ("x" * 200))

    monkeypatch.setattr(li, "BACKFILL_CHUNK_START", 2048)
    monkeypatch.setattr(li, "BACKFILL_CHUNK_MIN", 2048)
    monkeypatch.setattr(li, "PASS_BUDGET_SECONDS", 0.001)

    in_tx_during_wait: list[bool] = []
    index = LogIndex(main.log_root)
    real_wait = index._stop.wait

    def spy_wait(timeout=None):
        if index._db is not None:
            in_tx_during_wait.append(bool(index._db.in_transaction))
        return real_wait(0.0)

    monkeypatch.setattr(index._stop, "wait", spy_wait)
    index.run_pass(force_retain=False)
    # First pass must yield early instead of reading the entire file past PASS_BUDGET_SECONDS.
    assert index._behind.get("main", 0) > 0
    assert index._caught_up_said is False
    # Resting in _breathe must never hold an open SQLite write transaction.
    assert in_tx_during_wait and all(flag is False for flag in in_tx_during_wait)

    # Subsequent passes complete the remaining chunks cleanly with zero lost rows.
    monkeypatch.setattr(li, "PASS_BUDGET_SECONDS", 5.0)
    index.run_pass(force_retain=False)
    assert not any(index._behind.values())
    assert index._caught_up_said is True
    assert len(_rows(index)) == 120
