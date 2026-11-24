"""bud1: an index query's time is the read's own: the EARLIER of the request's deadline and the end of the run the call
is made under (as its cancel signal says it: held time and the enclosing workflow counted), less the scan's margin;
with neither, QUERY_BUDGET_SECONDS and the scan exactly as before. An index statement that runs out of the read's own
time is a cut, said once (the 408, or partial with allow_partial): no further index statement and no scan of any
store, the guardian's included; a count is never a number then. A Stop of the read stops its index statement. A
not-usable index still scans.

Real logs, the real index and its own pass thread, the real service binding, a real _TaskBudget, a real
ApplicationServiceContext where the cancel signal matters. The index's rows statement is slow by its own work on
every row of a real SQLite file (never a patched clock): about SLOW_ROWS x 18 ms, past QUERY_BUDGET_SECONDS. No
assertion on wall time: what answered, what was read, the words and the row."""
from __future__ import annotations

import json
import subprocess
import threading
import time
import types
from pathlib import Path

import pytest

from agent_rocko import mediated_model_tools
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.log_application_services import NOT_COUNTED, build_log_application_service_binding
from agent_rocko.log_index import QUERY_BUDGET_SECONDS, LogIndex
from agent_rocko.mediated_model_tools import _TaskBudget
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_idx2_index_reads_say_why import SLOW_ROW
from .test_log_dashboard_lf1 import _node
from .test_log_search_340a import _Context, _emit, _first_catch_up

SLOW_ROWS = 300  # About 5 s of SQLite's own work: past QUERY_BUDGET_SECONDS, well inside the long deadlines here.
LONG_S = 60  # A deadline the slow statement finishes well inside.
SHORT_S = 4  # A deadline the slow statement outlasts, its query's own time still past the default 2 s.
PAYLOAD = {"event_type": "cli_job.run_ended", "limit": 5}
UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui/operations-view-model.js"


class _Deadline(_Context):
    """A request deadline `seconds` from now (negative: already past; the context's own check is a stand-in that says
    not yet, so the index's handling of it is what is tested)."""

    def __init__(self, seconds):
        self.deadline_monotonic_ns = time.monotonic_ns() + int(seconds * 1e9)


def _task_budget(total_s, *, held_s=0.0, began_s=0.0, monkeypatch=None):
    """A run's real task budget of `total_s`, attached `began_s` ago, with `held_s` of route waits held off it (its own
    clock held, as hold_clock does): the run has total_s + held_s - began_s left."""
    wall, mono = time.time_ns(), time.monotonic_ns()
    began = int(began_s * 1e9)
    budget = _TaskBudget(None, time.time_ns, deadline_ns=wall - began + int(total_s * 1e9),
                         observed_wall_ns=wall - began, attached_wall_ns=wall - began,
                         attached_monotonic_ns=mono - began)
    if held_s:
        clock = [mono]
        monkeypatch.setattr(mediated_model_tools, "time", types.SimpleNamespace(
            monotonic_ns=lambda: clock[0], time_ns=time.time_ns, monotonic=time.monotonic))
        resume = budget.hold_clock()
        clock[0] += int(held_s * 1e9)
        resume()
        monkeypatch.setattr(mediated_model_tools, "time", time)
    return budget


def _context(*, signal=None, event=None, seconds=None):
    return ApplicationServiceContext(
        "bud1-read", ApplicationPrincipal.internal("bud1", ()), cancel_signal=signal, cancel_event=event,
        deadline_monotonic_ns=None if seconds is None else time.monotonic_ns() + int(seconds * 1e9))


@pytest.fixture
def slow(tmp_path, monkeypatch):
    main = OperationDebugLog(tmp_path / "logs")
    reads = OperationDebugLog(tmp_path / "logs" / "reads")
    for _ in range(SLOW_ROWS):
        _emit(main, "cli_job.run_ended", "a job failed", level="ERROR", outcome="failed")
    reported = []
    index = LogIndex(main.log_root, report=lambda kind, message, details: reported.append((kind, details)))
    index.start()
    assert _first_catch_up(index, 60)
    real = LogIndex._where

    def slow_where(*args):  # The rows statement made slow by its own work on every row it looks at.
        where, values = real(*args)
        return f"({SLOW_ROW} OR ({where}))", values
    monkeypatch.setattr(LogIndex, "_where", staticmethod(slow_where))
    scanned, guardian_read = [], []
    tail = OperationDebugLog.tail

    def counted(self, **values):
        scanned.append(self.log_root)
        return tail(self, **values)
    monkeypatch.setattr(OperationDebugLog, "tail", counted)

    def guardian_log_of():
        guardian_read.append(True)
        return None
    binding = build_log_application_service_binding(main, read_log=reads, index=index,
                                                    guardian_log_of=guardian_log_of)
    timed = lambda: [details for kind, details in reported if kind == "log_index.query_timed_out"]  # noqa: E731
    try:
        yield types.SimpleNamespace(binding=binding, index=index, scanned=scanned, guardian=guardian_read,
                                    timed=timed, real_where=real)
    finally:
        index.stop()


@pytest.mark.parametrize("context", [lambda mp: _Deadline(LONG_S), lambda mp: _context(signal=_task_budget(LONG_S)),
                                     lambda mp: _context(signal=_task_budget(300, held_s=200, began_s=310,
                                                                             monkeypatch=mp))],
                         ids=["request_deadline", "task_budget", "task_budget_with_held_time"])
def test_an_index_query_longer_than_the_default_budget_but_inside_the_reads_time_answers_from_the_index(
        slow, context, monkeypatch):
    """F2: a 300 s budget attached 310 s ago, 200 s of that held for route waits: the run has 190 s left and the read
    has its time (its raw monotonic deadline, stored less the held time, says it ended 10 s ago)."""
    result = slow.binding.handler(context(monkeypatch), PAYLOAD)
    said = result["searched"]
    assert said["source"] == "index" and "ran_out" not in said["index"] and not said.get("cut_by_time"), said
    assert result["record_count"] == 5 and slow.scanned == [] and slow.timed() == []


@pytest.mark.parametrize("context,word", [(lambda: _Deadline(SHORT_S), "request"),
                                          (lambda: _context(signal=_task_budget(SHORT_S)), "task_budget"),
                                          (lambda: _context(signal=_task_budget(SHORT_S), seconds=LONG_S),
                                           "task_budget")],
                         ids=["request_deadline", "task_budget", "task_budget_earlier_than_the_request"])
def test_an_index_query_that_outlasts_the_reads_time_is_a_cut_said_and_no_scan_starts(slow, context, word):
    with pytest.raises(ApplicationServiceError) as refused:  # Without allow_partial: the 408.
        slow.binding.handler(context(), PAYLOAD)
    assert refused.value.status == 408 and "search index" in refused.value.message
    result = slow.binding.handler(context(), {**PAYLOAD, "allow_partial": True})
    said = result["searched"]
    assert result["state"] == "partial" and said["cut_by_time"] is True and said["source"] == "index", said
    assert said["index"]["state"] == "cut" and said["index"]["ran_out"] == "rows" and said["index"]["budget"] == word
    assert "no log file was scanned" in said["index"]["why"]
    assert QUERY_BUDGET_SECONDS < said["index"]["budget_s"] < SHORT_S  # The read's own time, not the default.
    assert slow.scanned == [] and [row["budget"] for row in slow.timed()] == [word, word]  # One row per read.


def _view(answer, action):
    """The page's own view model on the answer: it passes the check and says, in words, that nothing was counted."""
    script = ("const vm = await import(process.argv[1]); const answer = JSON.parse(process.argv[2]);"
              "vm.validateLogsAnswer(answer, process.argv[3]);"
              "console.log(JSON.stringify(vm.describeSearched(answer).warnings));")
    ran = subprocess.run([_node(), "--input-type=module", "--eval", script, UI.as_uri(), json.dumps(answer), action],
                         capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


@pytest.mark.parametrize("action", ["failures", "event_types"])
def test_a_count_cut_by_the_reads_time_is_never_a_number_and_the_page_says_not_counted(slow, action):
    """F1: no total, no groups, no list: counted false, partial, said; and the page's view model says it in words."""
    result = slow.binding.handler(_Deadline(SHORT_S), {"action": action, "allow_partial": True,
                                                       "stores": ["main", "guardian"]})
    assert result["counted"] is False and result["state"] == "partial" and result["has_more"] is True
    assert result["failures" if action == "failures" else "event_types"] is None
    assert result["searched"]["index"]["not_counted"] is True and result["searched"]["index"]["state"] == "cut"
    if action == "failures":
        assert result["summary"] == NOT_COUNTED and result["records"] == []
    assert slow.scanned == [] and slow.guardian == []  # F6: no store read after the cut, the guardian's included.
    assert result["searched"]["not_searched"]["guardian"].startswith("the read's time ran out")
    warnings = _view(result, action)
    assert warnings[0].startswith("Not counted: the search ran out of time (the index's")


def test_a_read_with_no_time_of_its_own_behaves_as_before_the_default_budget_then_the_scan(slow):
    """F4: nothing found in the fixed 2 s: the scan answers, as before bud1."""
    result = slow.binding.handler(_Context(), PAYLOAD)
    said = result["searched"]
    assert said["source"] == "scan" and said["index"]["ran_out"] == "rows", said
    assert said["index"]["budget"] == "default" and said["index"]["budget_s"] == QUERY_BUDGET_SECONDS
    assert result["record_count"] == 5 and slow.scanned


def test_a_read_with_no_time_of_its_own_that_found_rows_keeps_them_without_a_408(slow, monkeypatch):
    """F4: rows found, then the fixed 2 s ran out: answered with them and cut_by_time, no 408 (as before bud1). Each
    row is slow here while the filter stays the index's own, so rows come out one by one, newest first."""
    real = slow.real_where

    def slow_each_row(*args):
        where, values = real(*args)
        return f"({where}) AND NOT ({SLOW_ROW})", values
    monkeypatch.setattr(LogIndex, "_where", staticmethod(slow_each_row))
    result = slow.binding.handler(_Context(), {"limit": 1000})
    said = result["searched"]
    assert said["source"] == "index" and said["cut_by_time"] is True and said["index"]["ran_out"] == "rows", said
    assert 0 < result["record_count"] < SLOW_ROWS and slow.scanned == []


def test_a_read_whose_time_is_already_gone_reads_nothing_more_after_the_ties(slow):
    """F6: the ties' query is the first to run out: one row, naming it; nothing else is read of the index or the
    files; the ties found (the ID itself) are said."""
    result = slow.binding.handler(_Deadline(-1), {"task_id": "wf-none", "allow_partial": True})
    said = result["searched"]
    assert said["task_ids"]["cut_by_time"] is True and said["task_ids"]["ran_out"] == "ties"
    assert said["task_ids"]["searched_for"] == 1
    assert said["index"]["state"] == "cut" and said["index"]["ran_out"] == "ties" and said["cut_by_time"] is True
    assert result["records"] == [] and slow.scanned == []
    assert [row["stage"] for row in slow.timed()] == ["ties"]


def test_a_stop_during_an_index_statement_ends_the_read_as_cancelled_not_as_a_time_cut(slow):
    """F3b: the read's own Stop (its cancel signal set a moment after the slow statement began) interrupts it."""
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    with pytest.raises(ApplicationServiceError) as refused:
        slow.binding.handler(_context(event=stop, seconds=LONG_S), {**PAYLOAD, "allow_partial": True})
    assert refused.value.status == 408 and refused.value.message == "Log query was cancelled"
    assert slow.scanned == [] and slow.timed() == []  # Not a time-out, and nothing scanned instead.


def test_a_not_usable_index_still_scans_within_the_reads_time(slow):
    slow.index.stop()  # Not running: the index can't answer.
    result = slow.binding.handler(_Deadline(LONG_S), PAYLOAD)
    assert result["searched"]["source"] == "scan" and result["searched"]["index"]["state"] == "not_running"
    assert result["record_count"] == 5 and slow.scanned
