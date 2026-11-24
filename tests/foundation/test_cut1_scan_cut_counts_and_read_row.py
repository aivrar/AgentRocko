"""cut1 (Step 1, Records): a count from a scan the read's time cut is never a bare number, and a read that was not a
plain complete index answer leaves one row saying what it read.
C1/K1: every store asked ends in one state (whole, older_not_read, none_whole, not_reached, not_searched, with a fixed
word); counts hold what the stores actually READ held: no store gave a file read whole (a store not searched never
counts, nor one with no files): not counted (counted false, no number, the page says so); some did: a lower bound
("at least N: older files were not read", "none found in the files read; ..." for 0). K2: the guardian's cut is a cut
(the 408, or state partial). K3: a deadline passing inside the scan is a time cut, a Stop a Stop. C2: one INFO row,
logs.read.searched, never a failure, always in the reads log and none without one: a read never changes the log it
reads (degraded answers at once, complete scans at most once a minute per kind, K5); a plain complete index answer and
a refused request write nothing (K4); the caller's task scope is on the row, nothing the query searched for (K6).
Real logs on disk (rotated, gzipped), the real tail() and a real index thread; the read's clock jumps past its deadline
at a chosen row or as a log's read begins, as test_log_failures_lf1 does it."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import agent_rocko.log_application_services as las
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.log_application_services import (NONE_FOUND, NONE_WHOLE, NOT_COUNTED_SCAN, OLDER_NOT_READ,
                                                  READ_ROW_EVENT, build_log_application_service_binding)
from agent_rocko.log_failure import failure_of
from agent_rocko.operation_debug_log import OperationDebugLog, task_ids
from .test_log_dashboard_lf1 import _node
from .test_log_failures_lf1 import _Context, _clock, _emit, made  # noqa: F401 (made: the fixture)

UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui/operations-view-model.js"
MINUTE = 60.0  # The page-poll sampler's minute, as cli passes it (PAGE_POLL_SAMPLE_SECONDS).


def _view(answer, action):
    """The page's own view model on the answer: its check, its warnings and the count as it shows it."""
    script = ("const vm = await import(process.argv[1]); const answer = JSON.parse(process.argv[2]);"
              "vm.validateLogsAnswer(answer, process.argv[3]);"
              "console.log(JSON.stringify({warnings: vm.describeSearched(answer).warnings,"
              " words: vm.countWords(answer, answer.failures ? answer.failures.total : null)}));")
    ran = subprocess.run([_node(), "--input-type=module", "--eval", script, UI.as_uri(), json.dumps(answer), action],
                         capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def _rows(log):
    """The read rows in a log, oldest first; none of them is a failure."""
    if log is None:
        return []
    rows = list(log.tail(limit=50, event_type=READ_ROW_EVENT))
    assert all(failure_of(row) is None and row["level"] == "INFO" for row in rows)
    return rows


def _reads(world):
    """The reads log beside the world's main log: where every read row goes."""
    return OperationDebugLog(world.main.log_root.parent / "reads")


def _rotated(made):
    world = made("cut", lambda log: [_emit(log, "job.failed", "failed", component="c", pad="x" * 20)
                                     for _ in range(900)], max_file_bytes=100_000)
    archives = sorted(world.main.log_root.glob("operations.*.jsonl.gz"))
    assert archives, "rotated, gzipped files"
    return world, len(world.main.path.read_text(encoding="utf-8").splitlines())


def _said(files):
    """A store's entry in the row without tail()'s own counters (scan2 adds them; test C checks them real)."""
    return {name: value for name, value in files.items() if name in ("state", "why", "read_whole")}


def _jump_at(monkeypatch, clock, tally_class, at):
    added, real_add = [0], tally_class.add

    def add(self, record):
        added[0] += 1
        if added[0] == at:
            clock[0] = 10**15  # The read's time is gone: tail() sees it at its next look (line 128 or the next file).
        real_add(self, record)
    monkeypatch.setattr(tally_class, "add", add)


def _cut_at_start(monkeypatch, clock, log):
    """The read's time is gone as this log's read begins: none of its files is read whole."""
    real = log.tail

    def tail(*args, **kwargs):
        clock[0] = 10**15
        return real(*args, **kwargs)
    monkeypatch.setattr(log, "tail", tail)


def test_a_scan_cut_before_any_file_is_read_whole_is_not_counted_and_the_page_says_so(made, monkeypatch):
    world = made("one", lambda log: [_emit(log, "job.failed", "failed") for _ in range(900)])
    assert not list(world.main.log_root.glob("operations.*.jsonl.gz")), "one file, longer than tail()'s 128 lines"
    clock, reads = _clock(monkeypatch), _reads(world)
    handler = build_log_application_service_binding(world.main, read_log=reads).handler
    for action, tally_class, counts in (("failures", las._FailureTally, "failures"),
                                        ("event_types", las._TypeTally, "event_types")):
        _jump_at(monkeypatch, clock, tally_class, 1)  # Inside the live file: no file is read whole.
        clock[0] = 0
        result = handler(_Context(deadline_ns=10**12), {"action": action, "allow_partial": True})
        assert result["counted"] is False and result[counts] is None and result["state"] == "partial", action
        assert result["summary"] == NOT_COUNTED_SCAN and result["searched"]["left_out"] == {"main": NONE_WHOLE}
        assert result["searched"]["read"] == {"main": {"state": "none_whole", "why": "time", "files_read": 0}}
        seen = _view(result, action)
        assert seen["warnings"][0].startswith("Not counted: no log file was read whole.") and seen["words"] is None
        row = _rows(reads)[-1]["details"]
        assert (row["case"], row["action"], row["state"], row["cut"], row["source"]) == (
            "degraded", action, "cut", "time", "scan")
        assert set(row["files"]) == {"main"} and _said(row["files"]["main"]) == {
            "state": "none_whole", "why": "time", "read_whole": 0}
        assert row["counted"] is False and row["budget"] == "request" and row["budget_s"] > 0
        assert row["status"] == 200 and "count" not in row
    _jump_at(monkeypatch, clock, las._TypeTally, 1)
    clock[0] = 0
    with pytest.raises(ApplicationServiceError) as refused:  # Without allow_partial: the 408, and its row.
        handler(_Context(deadline_ns=10**12), {"action": "event_types"})
    assert refused.value.status == 408
    row = _rows(reads)[-1]["details"]
    assert (row["state"], row["status"], row["files"]["main"]["read_whole"]) == ("cut", 408, 0)


def test_a_scan_cut_after_one_whole_file_is_a_lower_bound_said_on_the_page(made, monkeypatch):
    world, active = _rotated(made)
    clock = _clock(monkeypatch)
    _jump_at(monkeypatch, clock, las._FailureTally, active + 5)  # Inside the second file: the live file is whole.
    reads = _reads(world)
    result = build_log_application_service_binding(world.main, read_log=reads).handler(
        _Context(deadline_ns=10**12), {"action": "failures", "allow_partial": True})
    assert result["failures"]["total"] == active and result["lower_bound"] is True and result["has_more"] is True
    assert result["searched"]["left_out"] == {"main": OLDER_NOT_READ} and result["state"] == "partial"
    assert result["summary"].startswith(f"At least {active} failures") and OLDER_NOT_READ in result["summary"]
    seen = _view(result, "failures")
    assert seen["words"] == f"at least {active}: older files were not read"
    assert seen["warnings"][0].startswith("At least these counts")
    row = _rows(reads)[-1]["details"]
    assert (row["state"], row["lower_bound"], row["count"]) == ("cut", True, active)
    assert set(row["files"]) == {"main"} and _said(row["files"]["main"]) == {
        "state": "older_not_read", "why": "time", "read_whole": 1}


def test_a_guardian_cut_is_a_cut_not_counted_alone_and_a_lower_bound_beside_the_main_log(made, monkeypatch):
    world = made("guard", lambda log: [_emit(log, "job.failed", "failed") for _ in range(3)], [
        {"observed_at_ns": 10**18 + n, "event_type": "guardian.runtime.exited", "outcome": "failed"}
        for n in range(300)])
    clock = _clock(monkeypatch)

    def guardian_path():
        clock[0] = 10**15  # The time runs out as the guardian's file is read.
        return world.guardian
    reads = _reads(world)
    handler = build_log_application_service_binding(world.main, read_log=reads, guardian_log_of=guardian_path).handler
    clock[0] = 0
    alone = handler(_Context(deadline_ns=10**12), {"action": "failures", "stores": ["guardian"], "allow_partial": True})
    assert alone["counted"] is False and alone["failures"] is None and alone["summary"] == NOT_COUNTED_SCAN
    assert alone["searched"]["left_out"] == {"guardian": NONE_WHOLE} and alone["searched"]["cut_by_time"] is True
    assert alone["state"] == "partial"  # K2: a cut like the main log's.
    assert _view(alone, "failures")["warnings"][0].startswith("Not counted: no log file was read whole.")
    row = _rows(reads)[-1]["details"]
    assert row["files"] == {"guardian": {"state": "none_whole", "why": "time"}} and row["counted"] is False
    assert (row["case"], row["state"], row["cut"]) == ("degraded", "cut", "time")
    clock[0] = 0
    with pytest.raises(ApplicationServiceError) as refused:  # K2: without allow_partial, the 408 as for main.
        handler(_Context(deadline_ns=10**12), {"action": "failures", "stores": ["guardian"]})
    assert refused.value.status == 408 and "guardian: " + NONE_WHOLE in str(refused.value)
    clock[0] = 0
    both = handler(_Context(deadline_ns=10**12), {"action": "failures", "stores": ["main", "guardian"],
                                                   "allow_partial": True})
    assert both["failures"]["total"] == 3 and both["lower_bound"] is True
    assert both["searched"]["left_out"] == {"guardian": NONE_WHOLE}
    assert _view(both, "failures")["words"] == "at least 3: older files were not read"
    row = _rows(reads)[-1]["details"]
    assert row["files"]["guardian"] == {"state": "none_whole", "why": "time"}
    assert _said(row["files"]["main"]) == {"state": "whole", "read_whole": 1}


def test_counts_are_decided_over_the_stores_actually_read(made, monkeypatch, tmp_path):
    """K1: a guardian not searched beside a main cut with nothing whole, and a first store with no files beside it:
    not counted; a store read whole with no failures beside a cut: "none found in the files read", never "at least 0"."""
    world = made("read", lambda log: [_emit(log, "job.failed", "failed") for _ in range(300)])
    clock = _clock(monkeypatch)
    empty = OperationDebugLog(tmp_path / "empty-reads")
    handler = build_log_application_service_binding(world.main, read_log=empty,
                                                    guardian_log_of=lambda: world.guardian).handler
    _cut_at_start(monkeypatch, clock, world.main)
    for payload, other in (({"stores": ["reads", "main"]}, ("reads", None)),  # First: the read rows go to this log.
                           ({"stores": ["main", "guardian"], "task_id": "t-other"}, ("guardian", "not_applicable"))):
        clock[0] = 0
        result = handler(_Context(deadline_ns=10**12), {"action": "failures", "allow_partial": True, **payload})
        assert result["counted"] is False and result["failures"] is None, payload
        assert result["searched"]["read"]["main"]["state"] == "none_whole"
        store, why = other
        assert result["searched"]["read"][store] == ({"state": "not_searched", "why": why} if why
                                                     else {"state": "whole", "files_read": 0}), payload
    reads = OperationDebugLog(tmp_path / "reads")
    _emit(reads, "page.read", "completed")  # One file read whole, no failure in it.
    clock[0] = 0
    lower = build_log_application_service_binding(world.main, read_log=reads).handler(
        _Context(deadline_ns=10**12), {"action": "failures", "stores": ["reads", "main"], "allow_partial": True})
    assert lower["lower_bound"] is True and lower["failures"]["total"] == 0
    assert lower["summary"].startswith(NONE_FOUND[0].upper() + NONE_FOUND[1:]) and "At least 0" not in lower["summary"]
    seen = _view(lower, "failures")
    assert seen["words"] == NONE_FOUND and not any("at least 0" in line.lower() for line in seen["warnings"])


def test_a_deadline_passing_inside_the_scan_is_a_time_cut_and_a_stop_is_a_stop(made, monkeypatch):
    """K3: tail()'s cancel check sees the request's deadline pass: the 408 says the time ran out and the row says
    cut, time; a real Stop there says cancelled, stop."""
    world = made("k3", lambda log: [_emit(log, "job.failed", "failed") for _ in range(300)])
    flags = {"late": False, "stop": False}

    class _Inside(_Context):
        def cancelled(self):
            return flags["stop"]

        def deadline_expired(self):
            return flags["late"]
    real, reads = world.main.tail, _reads(world)
    handler = build_log_application_service_binding(world.main, read_log=reads).handler
    for flag, state, cut, words in (("late", "cut", "time", "ran out of time"), ("stop", "cancelled", "stop",
                                                                              "was cancelled")):
        def tail(*args, flag=flag, **kwargs):
            flags[flag] = True
            return real(*args, **kwargs)
        monkeypatch.setattr(world.main, "tail", tail)
        flags.update(late=False, stop=False)
        with pytest.raises(ApplicationServiceError) as ended:
            handler(_Inside(), {"action": "failures", "allow_partial": True})
        assert ended.value.status == 408 and words in str(ended.value)
        row = _rows(reads)[-1]["details"]
        assert (row["state"], row["cut"], row["status"]) == (state, cut, 408), flag


def test_a_refused_request_writes_no_row(made, monkeypatch):
    """K4: tail()'s own refusal of an event type the service's filter lets through is a refused request: no row."""
    world = made("k4", lambda log: [_emit(log, "job.failed", "failed") for _ in range(3)])
    reads = _reads(world)
    handler = build_log_application_service_binding(world.main, read_log=reads).handler
    with pytest.raises(ApplicationServiceError) as refused:
        handler(_Context(), {"event_type": "Job.Failed"})
    assert refused.value.code == "logs.invalid_request"
    assert _rows(world.main) == [] and _rows(reads) == []


def test_a_plain_index_answer_writes_no_row_and_complete_scans_one_a_minute_to_the_reads_log(made, tmp_path,
                                                                                               monkeypatch):
    world = made("plain", lambda log: [_emit(log, "job.failed", "failed") for _ in range(3)])
    reads = OperationDebugLog(tmp_path / "reads")
    for action in ("failures", "event_types", "records"):
        answered = build_log_application_service_binding(world.main, read_log=reads, index=world.index,
                                                         page_poll_sample_seconds=MINUTE).handler(
            _Context(), {"action": action})
        assert answered["searched"]["source"] == "index" and "left_out" not in answered["searched"]
    assert _rows(world.main) == [] and _rows(reads) == []
    real_tail = type(world.main).tail

    def tail(self, *args, coverage=None, **kwargs):  # tail()'s own facts as scan2 gives them.
        found = real_tail(self, *args, coverage=coverage, **kwargs)
        if coverage is not None and self is world.main:
            coverage.update(files_listed=1, files_skipped_older=0, cut_reason="none", pieces=4, read_ms=7,
                            lock_wait_ms=0, other=9, decode_ms="x")
        return found
    monkeypatch.setattr(type(world.main), "tail", tail)
    clock = _clock(monkeypatch)
    handler = build_log_application_service_binding(world.main, read_log=reads,
                                                    page_poll_sample_seconds=MINUTE).handler
    for _ in range(3):  # K5: one row a minute per kind; the rest counted on the next one.
        scanned = handler(_Context(), {"action": "failures"})
    assert scanned["failures"]["total"] == 3 and "lower_bound" not in scanned
    assert _rows(world.main) == [] and len(_rows(reads)) == 1
    row = _rows(reads)[-1]["details"]
    assert (row["case"], row["state"], row["source"], row["cut"], row["count"], row["budget"]) == (
        "complete_by_scan", "complete", "scan", None, 3, "default")
    main = row["files"]["main"]  # The names faked here, as given; "other" and a non-integer never copied.
    assert set(row["files"]) == {"main"} and _said(main) == {"state": "whole", "read_whole": 1}
    assert (main["files_listed"], main["files_skipped_older"], main["pieces"], main["read_ms"], main["lock_wait_ms"]) == (
        1, 0, 4, 7, 0)
    assert "other" not in main and main.get("decode_ms", 0) != "x"
    assert row["budget_s"] is None and "rows_left_out" not in row
    handler(_Context(), {"action": "event_types"})  # Another kind: its own row.
    assert len(_rows(reads)) == 2
    clock[0] = int(MINUTE * 10**9) + 1
    handler(_Context(), {"action": "failures"})
    assert len(_rows(reads)) == 3 and _rows(reads)[-1]["details"]["rows_left_out"] == 2
    text = json.dumps(_rows(reads))
    assert "job.failed" not in text and str(world.main.log_root) not in text  # No query text, no path.


def test_the_row_carries_the_callers_task_scope_and_nothing_the_query_searched_for(made, monkeypatch):
    """K6: a read made inside a task scope, searching for another task's id: the row's correlation is the caller's
    scope; nothing of the searched id is in it."""
    world = made("k6", lambda log: [_emit(log, "job.failed", "failed") for _ in range(300)])
    clock = _clock(monkeypatch)
    _cut_at_start(monkeypatch, clock, world.main)
    reads = _reads(world)
    handler = build_log_application_service_binding(world.main, read_log=reads).handler
    clock[0] = 0
    with task_ids(workflow_id="wf-caller-1"):
        handler(_Context(deadline_ns=10**12), {"action": "failures", "task_id": "wf-searched-2", "allow_partial": True})
    row = _rows(reads)[-1]
    assert row["correlation"].get("workflow_id") == "wf-caller-1"
    assert "wf-searched-2" not in json.dumps(row)


def _cut_with(monkeypatch, clock, log, at, reason=None):
    """The read's time is gone (clock at `at[0]`) as this log's read begins; `reason`: tail()'s cut_reason (scan2)."""
    real = log.tail

    def tail(*args, coverage=None, **kwargs):
        clock[0] = at[0]
        found = real(*args, coverage=coverage, **kwargs)
        if reason is not None and coverage is not None and coverage.get("cut_by_time"):
            coverage["cut_reason"] = reason
        return found
    monkeypatch.setattr(log, "tail", tail)


def test_degraded_rows_of_one_kind_are_one_a_minute_and_the_rest_counted(made, monkeypatch):
    """A: two cut reads of one kind in a minute leave one row, written at once; the next row of that kind, after the
    minute, counts the one left out."""
    world = made("a", lambda log: [_emit(log, "job.failed", "failed") for _ in range(300)])
    clock, at = _clock(monkeypatch), [10**15]
    _cut_with(monkeypatch, clock, world.main, at)
    reads = _reads(world)
    handler = build_log_application_service_binding(world.main, read_log=reads, page_poll_sample_seconds=MINUTE).handler
    for _ in range(2):
        clock[0] = 0
        handler(_Context(deadline_ns=10**12), {"action": "failures", "allow_partial": True})
    rows = _rows(reads)
    assert len(rows) == 1 and rows[0]["details"]["state"] == "cut" and "rows_left_out" not in rows[0]["details"]
    at[0] = 10**15 + int(MINUTE * 10**9) + 1
    clock[0] = 0
    handler(_Context(deadline_ns=10**12), {"action": "failures", "allow_partial": True})
    rows = _rows(reads)
    assert len(rows) == 2 and rows[-1]["details"]["rows_left_out"] == 1


def test_a_file_that_moved_is_said_as_moved_never_as_time(made, monkeypatch):
    """B: tail()'s cut_reason "moved": the store's words, the summary, the row's cut, the 408 and the page all say it
    (or say it neutrally); none says the time ran out."""
    world = made("b", lambda log: [_emit(log, "job.failed", "failed") for _ in range(300)])
    clock = _clock(monkeypatch)
    _cut_with(monkeypatch, clock, world.main, [10**15], reason="moved")
    reads = _reads(world)
    handler = build_log_application_service_binding(world.main, read_log=reads).handler
    clock[0] = 0
    result = handler(_Context(deadline_ns=10**12), {"action": "failures", "allow_partial": True})
    assert result["counted"] is False and result["summary"] == NOT_COUNTED_SCAN and "time" not in result["summary"]
    assert result["searched"]["left_out"] == {"main": "a file moved while it was read: no file was read whole"}
    assert _rows(reads)[-1]["details"]["cut"] == "moved"
    clock[0] = 0
    with pytest.raises(ApplicationServiceError) as refused:
        handler(_Context(deadline_ns=10**12), {"action": "failures"})
    assert str(refused.value).startswith("Log query was cut short (a file moved while it was read)")
    clock[0] = 0
    records = handler(_Context(deadline_ns=10**12), {"allow_partial": True})
    warnings = _view(records, "records")["warnings"]
    assert any(line.startswith("The search was cut short (a file moved while it was read)") for line in warnings)
    assert not any("ran out of time" in line or "time ran out" in line for line in warnings), warnings


def test_the_row_carries_tails_own_real_coverage(made, tmp_path, monkeypatch):
    """C (with scan2's tail()): nothing of tail()'s count is faked. A complete scan of rotated files: read_whole equals
    files_listed and the five work counters are integers; a scan cut by the read's time: its cut_reason, "time"."""
    world, active = _rotated(made)
    reads = OperationDebugLog(tmp_path / "reads")
    whole = build_log_application_service_binding(world.main, read_log=reads, page_poll_sample_seconds=MINUTE).handler(
        _Context(), {"action": "failures"})
    assert whole["failures"]["total"] > active and "lower_bound" not in whole
    files = _rows(reads)[-1]["details"]["files"]["main"]
    assert files["state"] == "whole" and files["read_whole"] == files["files_listed"] > 1
    assert type(files["files_skipped_older"]) is int
    assert all(type(files[name]) is int for name in las.SCAN_WORK) and files["pieces"] > 0 and files["bytes_read"] > 0
    clock = _clock(monkeypatch)
    _jump_at(monkeypatch, clock, las._FailureTally, active + 5)  # Inside the second file: the real stop check cuts.
    cut = build_log_application_service_binding(world.main, read_log=reads).handler(
        _Context(deadline_ns=10**12), {"action": "failures", "allow_partial": True})
    assert cut["searched"]["stores"]["main"]["cut_reason"] == "time"
    files = _rows(reads)[-1]["details"]["files"]["main"]
    assert (files["state"], files["why"], files["read_whole"]) == ("older_not_read", "time", 1)
    assert files["files_listed"] > 1 and all(type(files[name]) is int for name in las.SCAN_WORK)


def test_a_degraded_read_never_changes_the_main_log_it_reads(made, monkeypatch):
    """The product's own guard (self_build_tests/test_log_recovery): a read never changes the log it reads. A cut read
    with allow_partial, the same cut refused (408), and a read skipping a malformed row with allow_partial: the main
    log's files are byte for byte as they were; the three rows are in the reads log."""
    world = made("same", lambda log: [_emit(log, "job.failed", "failed") for _ in range(300)])
    with open(world.main.path, "ab") as file:
        file.write(b'{"broken": \n')
    files = sorted(world.main.log_root.glob("operations*"))
    before = {path: path.read_bytes() for path in files}
    clock, at, reads = _clock(monkeypatch), [10**15], _reads(world)
    _cut_with(monkeypatch, clock, world.main, at)
    handler = build_log_application_service_binding(world.main, read_log=reads).handler
    clock[0] = 0
    assert handler(_Context(deadline_ns=10**12), {"action": "failures", "allow_partial": True})["state"] == "partial"
    clock[0] = 0
    with pytest.raises(ApplicationServiceError) as refused:
        handler(_Context(deadline_ns=10**12), {"action": "failures"})
    assert refused.value.status == 408
    at[0] = 0  # No cut: the malformed row is skipped.
    clock[0] = 0
    skipped = handler(_Context(deadline_ns=10**12), {"limit": 10, "allow_partial": True})
    assert skipped["state"] == "partial" and skipped["skipped_records"] == 1
    assert sorted(world.main.log_root.glob("operations*")) == files
    assert {path: path.read_bytes() for path in files} == before
    assert [(row["details"]["state"], row["details"]["status"]) for row in _rows(reads)] == [
        ("cut", 200), ("cut", 408), ("partial", 200)]


def test_a_degraded_read_with_no_reads_log_writes_nothing_anywhere(tmp_path, monkeypatch):
    """No reads log bound: a cut read, its 408 and a skipped malformed row leave every file under the AR's folder as
    it was, and no new one."""
    main = OperationDebugLog(tmp_path / "logs")
    for _ in range(300):
        _emit(main, "job.failed", "failed")
    assert main.settle(10)
    with open(main.path, "ab") as file:
        file.write(b'{"broken": \n')

    def everything():
        return {path: path.read_bytes() for path in sorted(tmp_path.rglob("*")) if path.is_file()}
    before = everything()
    clock, at = _clock(monkeypatch), [10**15]
    _cut_with(monkeypatch, clock, main, at)
    handler = build_log_application_service_binding(main).handler
    clock[0] = 0
    assert handler(_Context(deadline_ns=10**12), {"action": "event_types", "allow_partial": True})["state"] == "partial"
    clock[0] = 0
    with pytest.raises(ApplicationServiceError) as refused:
        handler(_Context(deadline_ns=10**12), {"action": "event_types"})
    assert refused.value.status == 408
    at[0] = 0
    clock[0] = 0
    assert handler(_Context(deadline_ns=10**12), {"limit": 10, "allow_partial": True})["skipped_records"] == 1
    assert everything() == before
