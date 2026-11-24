"""row1 (Step 1, Records): the read row of an early answer (a carried index still reading its newest rows, early1)
says no time cut (cut None: it was not cut) and carries the early facts: high_water_ns and files_left_out per store and
listing_ms, integers only. A real cut of the read's own time on the same index still says it (index_time). Real
files, the real index, AR serving with its first pass under way (test_early1_svc's fixture)."""
from __future__ import annotations

import time

from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_cut1_scan_cut_counts_and_read_row import _rows
from .test_early1_svc_answers_from_a_carried_index import carried  # noqa: F401 (the fixture)
from .test_log_failures_lf1 import _Context


def test_row1_an_early_answers_row_says_no_time_cut_and_its_facts_and_a_real_cut_still_says_time(carried, tmp_path):  # noqa: F811
    root, index = carried
    reads = OperationDebugLog(tmp_path / "reads")
    handler = build_log_application_service_binding(OperationDebugLog(root), read_log=reads, index=index).handler
    answer = handler(_Context(), {"action": "event_types"})
    assert answer["searched"].get("cut_by_time") is None and type(answer["searched"]["index"]["listing_ms"]) is int
    row = _rows(reads)[-1]["details"]
    assert (row["cut"], row["carried"], row["source"], row["index"], row["state"]) == (
        None, True, "index", "behind", "partial"), row
    assert set(row["high_water_ns"]) == {"main"} and type(row["high_water_ns"]["main"]) is int
    assert row["files_left_out"] == {"main": 0} and type(row["listing_ms"]) is int and row["listing_ms"] >= 0
    assert row["listing_ms"] == answer["searched"]["index"]["listing_ms"]
    late = handler(_Context(deadline_ns=time.monotonic_ns() + 1), {"action": "event_types", "allow_partial": True})
    assert late["searched"]["cut_by_time"] is True
    row = _rows(reads)[-1]["details"]
    assert (row["cut"], row["state"]) == ("index_time", "cut"), row  # A real cut of the read's time says it.
