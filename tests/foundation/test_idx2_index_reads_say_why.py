"""idx2: a log read says truthfully whether the index answered and why not.

I1: a read whose catch-up wait runs out while the index's last finished pass is recent and read everything is served
from the index, saying the age of that pass. I2: a read that is not served says why (first reading, a stale pass) and
gives behind counts only when some are left. I3b: an index query inside one long SQLite step stops at its budget
(a timer interrupts its own connection), and the read answers as it already does for a rows-stage timeout.

Real logs on disk, the real index and its own pass thread, the real service binding. The pass thread is held at the
start of its next pass (as a slow disk holds it), so the 2 s wait and the 15 s staleness are real waits; the slow
statement is slow by its own work on a real SQLite file, never by a patched clock."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.log_index import CATCH_UP_WAIT_SECONDS, PASS_SECONDS, QUERY_BUDGET_SECONDS, LogIndex, _Read
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_log_search_340a import _Context, _emit, _first_catch_up, _read, world  # noqa: F401

SLOW_ROW = "length(hex(randomblob(4000000))) < 0"  # About 18 ms of SQLite's own work per row, a handful of steps.
SLOW_ROWS = 400  # About 7 s in all: far past the 2 s budget, and never PROGRESS_STEPS steps.


def _hold_passes(index, monkeypatch):
    """The index's own thread, held at the start of its next pass: a search's catch-up wait runs out for real."""
    gate = threading.Event()
    real = index.run_pass

    def held(*args, **kwargs):
        gate.wait(60)
        return real(*args, **kwargs)
    monkeypatch.setattr(index, "run_pass", held)
    return gate


def test_a_read_whose_wait_runs_out_after_a_recent_full_pass_is_served_from_the_index_with_its_age(world, monkeypatch):
    assert world.index.catch_up(10)
    gate = _hold_passes(world.index, monkeypatch)
    try:
        began = time.monotonic()
        served = _read(world, {"action": "failures"})
        waited = time.monotonic() - began
        scanned = _read(world, {"action": "failures"}, index=False)
    finally:
        gate.set()
    index = served["searched"]["index"]
    assert served["searched"]["source"] == "index" and index["state"] == "complete", index
    assert waited >= CATCH_UP_WAIT_SECONDS  # The wait really ran out.
    assert isinstance(index["pass_age_s"], int) and index["pass_age_s"] >= int(CATCH_UP_WAIT_SECONDS), index
    assert served["failures"] == scanned["failures"] and served["failures"]["total"] == 1
    assert served["summary"].endswith(f"As of the search index's last pass, {index['pass_age_s']} s ago: failures "
                                      "since then may not be counted.")  # R4
    assert [row["event_id"] for row in served["records"]] == [row["event_id"] for row in scanned["records"]]
    assert world.index.catch_up(10)
    fresh = _read(world, {"action": "failures"})  # A pass that finishes inside the wait: no age said.
    assert fresh["searched"]["index"] == {"state": "complete"}, fresh["searched"]["index"]


def test_a_read_after_a_stale_pass_is_not_served_and_says_why_without_stale_counts(world, monkeypatch):
    assert world.index.catch_up(10)
    gate = _hold_passes(world.index, monkeypatch)
    bound = 3 * PASS_SECONDS  # The staleness bound the index already has.
    try:
        deadline = time.monotonic() + 3 * bound
        while world.index.status()["complete"] and time.monotonic() < deadline:  # Older than the bound.
            time.sleep(0.2)
        result = _read(world, {"action": "failures"})
    finally:
        gate.set()
    index = result["searched"]["index"]
    assert result["searched"]["source"] == "scan" and index["state"] == "behind", index
    assert index["reason"] == "pass_stale" and index["pass_age_s"] > bound, index
    assert "behind" not in index and f"ended {index['pass_age_s']} s ago" in index["why"], index
    assert result["failures"]["total"] == 1


def test_a_first_reading_says_so_and_gives_no_counts_it_does_not_have(tmp_path, monkeypatch):
    main = OperationDebugLog(tmp_path / "logs")
    reads = OperationDebugLog(tmp_path / "logs" / "reads")
    _emit(main, "cli_job.run_ended", "a job failed", level="ERROR", outcome="failed")
    index = LogIndex(main.log_root)
    gate = threading.Event()
    real = index._index_store

    def held(*args):  # The first pass, held inside (its index file open): a first reading.
        gate.wait(60)
        return real(*args)
    monkeypatch.setattr(index, "_index_store", held)
    index.start()
    try:
        deadline = time.monotonic() + 10
        while not index.path.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        result = build_log_application_service_binding(main, read_log=reads, index=index).handler(
            _Context(), {"action": "failures"})
    finally:
        gate.set()
        index.stop()
    said = result["searched"]["index"]
    assert result["searched"]["source"] == "scan" and said["state"] == "behind", said
    assert said["reason"] == "first_reading" and said["first_reading"] is True and "behind" not in said, said
    assert result["failures"]["total"] == 1


def _slow_file(tmp_path):
    path = tmp_path / "slow.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE t(x)")
    db.executemany("INSERT INTO t VALUES (?)", [(n,) for n in range(SLOW_ROWS)])
    db.commit()
    db.close()
    return path


def test_an_index_query_inside_one_long_step_stops_at_its_budget(tmp_path):
    read = _Read(_slow_file(tmp_path), QUERY_BUDGET_SECONDS)
    began = time.monotonic()
    try:
        with pytest.raises(sqlite3.OperationalError, match="interrupted"):
            read.db.execute(f"SELECT COUNT(*) FROM t WHERE {SLOW_ROW}").fetchone()
    finally:
        read.close()
    took = time.monotonic() - began
    assert read.timed_out and took < QUERY_BUDGET_SECONDS + 1.0, took


def test_a_closed_read_s_timer_touches_nothing_after(tmp_path):
    path = _slow_file(tmp_path)
    first = _Read(path, 0.2)
    first.close()  # Before its deadline.
    second = _Read(path, QUERY_BUDGET_SECONDS)
    try:
        time.sleep(0.5)  # Past the first read's deadline.
        assert second.db.execute("SELECT COUNT(*) FROM t").fetchone() == (SLOW_ROWS,)
    finally:
        second.close()
    assert not first.timed_out and not second.timed_out


def test_a_records_read_whose_index_rows_query_is_one_long_step_ends_at_the_budget_and_the_scan_answers(
        tmp_path, monkeypatch):
    main = OperationDebugLog(tmp_path / "logs")
    reads = OperationDebugLog(tmp_path / "logs" / "reads")
    for _ in range(SLOW_ROWS):
        _emit(main, "cli_job.run_ended", "a job failed", level="ERROR", outcome="failed")
    said = []
    index = LogIndex(main.log_root, report=lambda event_type, message, details: said.append((event_type, details)))
    main.add_record_sink(index.wake)
    index.start()
    try:
        assert _first_catch_up(index, 60)
        real = LogIndex._where

        def slow_where(*args):  # The search's own statement made slow by its own work on every row.
            where, values = real(*args)
            return f"({where}) AND {SLOW_ROW}", values
        monkeypatch.setattr(LogIndex, "_where", staticmethod(slow_where))
        result = build_log_application_service_binding(main, read_log=reads, index=index).handler(
            _Context(), {"event_type": "cli_job.run_ended", "limit": 5})
    finally:
        index.stop()
    searched = result["searched"]
    assert searched["source"] == "scan" and searched["index"]["state"] == "error", searched["index"]
    assert searched["index"]["ran_out"] == "rows" and len(result["records"]) == 5
    [ran_out] = [details for event_type, details in said if event_type == "log_index.query_timed_out"]
    assert ran_out["stage"] == "rows" and ran_out["budget_s"] == QUERY_BUDGET_SECONDS and ran_out["stores"] == ["main"]
    assert ran_out["spent_s"] < QUERY_BUDGET_SECONDS + 1.0, ran_out


def test_an_index_built_again_after_it_caught_up_is_not_served_until_a_pass_reads_every_file(world, monkeypatch):
    """R1: a pass fails, the next open finds the index file unreadable and builds it again: no read is served from
    the new, nearly empty index until a pass has read every file again."""
    assert world.index.catch_up(10)
    gate, calls, real = threading.Event(), [], world.index._index_store

    def store(*args):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.DatabaseError("file is not a database")  # This pass fails: the index closes its file.
        gate.wait(60)  # The pass after the rebuild, held before it reads anything.
        return real(*args)
    monkeypatch.setattr(world.index, "_index_store", store)
    world.index.wake()
    try:
        deadline = time.monotonic() + 30
        wal = Path(str(world.index.path) + "-wal")
        while (not calls or world.index._db is not None or wal.exists()) and time.monotonic() < deadline:
            time.sleep(0.02)  # The failed pass closed the index file (its last close folds the journal in).
        assert calls and world.index._db is None and not wal.exists()
        with open(world.index.path, "r+b") as raw:  # Unreadable from its first byte, with no journal to read instead.
            raw.write(b"not a database" * 64)
        for journal in ("-wal", "-shm"):
            Path(str(world.index.path) + journal).unlink(missing_ok=True)
        world.index.wake()
        while len(calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(calls) >= 2, "the index was not opened again"
        result = _read(world, {"action": "failures"})
    finally:
        gate.set()
    said = result["searched"]["index"]
    assert result["searched"]["source"] == "scan" and said["state"] == "behind", said
    assert said["reason"] == "first_reading" and result["failures"]["total"] == 1
