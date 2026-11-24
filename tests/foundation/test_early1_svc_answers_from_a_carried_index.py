"""early1-svc (Step 1, Records): before caught_up, a CARRIED index answers a read at once from what it holds (the main
coder's LogIndex.early(): only rows of files still on disk), said as a lower bound: searched.index behind / carried with
high_water_ns per store, counts lower_bound true ("At least N: the newest rows are still being read"; "None found so
far: ..."), records as indexed with each store's left_out; no allow_partial needed and no cut. Below a floor it is
answered all the same, the floor said (S2); an index statement out of the read's time is bud1's cut, no scan (S3); the
read's row (reads log) says index behind, carried (S4). A new index (not carried) scans as today. Real files, the real
index held (no pass runs) as test_early1_index does it."""
from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_early1_index import _caught_up_once, _held, _index, _three_files
from .test_cut1_scan_cut_counts_and_read_row import _rows, _view
from .test_log_failures_lf1 import _Context

STILL = "the newest rows are still being read"


def _serving(index):
    """AR serves (ready() called) and the index's first pass of this start is under way: it does not end until the
    test does, so nothing new is read and caught_up is not said while the reads run."""
    gate = threading.Event()
    index.run_pass = lambda *args, **kwargs: gate.wait(60)
    index.ready()
    return gate


@pytest.fixture
def carried(tmp_path):
    """A log of 300 rows in three files whose index said caught_up on an earlier start; on this start AR serves and
    the index's first pass is under way."""
    root = tmp_path / "logs"
    _three_files(root, time.time_ns())
    _caught_up_once(root)
    index = _held(root)
    gate = _serving(index)
    yield root, index
    gate.set()
    index.stop()


def test_a_carried_index_answers_at_once_as_a_lower_bound_never_a_cut(carried, tmp_path):
    root, index = carried
    opened, real_early = [], index.early
    index.early = lambda stores, budget=None: opened.append(real_early(stores, budget)) or opened[-1]
    reads = OperationDebugLog(tmp_path / "reads")
    handler = build_log_application_service_binding(OperationDebugLog(root), read_log=reads, index=index).handler
    types = handler(_Context(), {"action": "event_types"})  # No allow_partial: an early answer is not a cut.
    searched = types["searched"]
    assert searched["source"] == "index" and "cut_by_time" not in searched
    assert (searched["index"]["state"], searched["index"]["reason"]) == ("behind", "carried")
    assert type(searched["index"]["high_water_ns"]["main"]) is int and searched["index"]["files_left_out"] == {"main": 0}
    assert set(searched["index"]["floor_ns"]) == {"main"}, "the floor per store, beside high_water_ns"
    assert types["lower_bound"] is True and types["event_types"][0]["count"] == 300
    assert searched["read"]["main"] == {"state": "newest_not_read", "why": "index_catching_up"}
    assert searched["left_out"] == {"main": STILL}
    seen = _view(types, "event_types")
    assert seen["warnings"][0].startswith("At least these counts: the search index is still reading the newest rows")
    failures = handler(_Context(), {"action": "failures", "allow_partial": True})  # 60 of the 300 rows failed.
    assert failures["failures"]["total"] == 60 and failures["lower_bound"] is True and failures["state"] == "partial"
    assert failures["summary"] == f"At least 60 failures: {STILL}. So far: unknown 60."
    assert _view(failures, "failures")["words"] == f"at least 60: {STILL}"
    none = handler(_Context(), {"action": "failures", "allow_partial": True, "component": "no-such-component"})
    assert none["failures"]["total"] == 0 and none["lower_bound"] is True  # Never "at least 0".
    assert none["summary"] == f"None found so far: {STILL}."
    assert _view(none, "failures")["words"] == f"none found so far: {STILL}"
    records = handler(_Context(), {"limit": 10})
    assert records["record_count"] == 10 and records["searched"]["left_out"] == {"main": STILL}
    assert records["next_until_ns"] == records["records"][0]["occurred_at_ns"] - 1
    row = _rows(reads)[-1]["details"]  # S4: the read's row: index, behind, carried; in the reads log.
    assert (row["case"], row["source"], row["index"], row["carried"], row["state"]) == (
        "degraded", "index", "behind", True, "partial")
    assert len(opened) == 4, "early() once per read"
    for view in opened:  # Each read closed its EarlyRead's connection (main coder, V1).
        with pytest.raises(RuntimeError):
            view.span(["main"])


def test_a_file_gone_from_disk_is_not_counted_and_the_floor_is_said_not_scanned(carried):
    root, index = carried
    (root / "operations.20261121T000000000000Z.00000002.jsonl.pending").unlink()  # Its 100 rows are gone.
    db = sqlite3.connect(index.path)
    floor = db.execute("SELECT MAX(occurred_ns) FROM rows").fetchone()[0] - 50 * 10**6
    db.execute("INSERT INTO meta(key, value) VALUES('floor:main', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (str(floor),))
    db.commit()
    db.close()
    handler = build_log_application_service_binding(OperationDebugLog(root), index=index).handler
    types = handler(_Context(), {"action": "event_types", "since_ns": 0})  # S2: below the floor, answered early.
    assert types["searched"]["source"] == "index" and types["searched"]["index"]["reason"] == "carried"
    assert types["event_types"][0]["count"] == 200 and types["lower_bound"] is True  # Never the gone file's rows.
    assert types["searched"]["index"]["files_left_out"] == {"main": 1}
    assert types["searched"]["stores"]["main"]["floor_note"].startswith(f"rows older than {floor} (the index's floor)")


def test_an_index_statement_out_of_the_reads_time_is_a_cut_never_a_scan(carried):
    root, index = carried
    handler = build_log_application_service_binding(OperationDebugLog(root), index=index).handler
    late = handler(_Context(deadline_ns=time.monotonic_ns() + 1), {"action": "event_types", "allow_partial": True})
    assert late["counted"] is False and late["searched"]["source"] == "index"  # S3: no file was scanned.
    assert late["searched"]["index"]["state"] == "cut" and late["searched"]["cut_by_time"] is True


def test_an_index_never_caught_up_before_is_not_carried_and_scans_as_today(tmp_path):
    root = tmp_path / "logs"
    _three_files(root, time.time_ns())
    index = _index(root)
    index.hold(fallback_seconds=600)
    index.start()
    index._connect()
    gate = _serving(index)
    try:
        assert index.status()["carried"] is False
        types = build_log_application_service_binding(OperationDebugLog(root), index=index).handler(
            _Context(), {"action": "event_types"})
        assert types["searched"]["source"] == "scan" and types["searched"]["index"]["reason"] == "first_reading"
        assert types["event_types"][0]["count"] == 300 and "lower_bound" not in types
    finally:
        gate.set()
        index.stop()
