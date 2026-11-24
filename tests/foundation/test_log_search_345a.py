"""Source345a (baby step 6, AR's own logging): a task search at scale answers from the index, and a timeout says where.

Run 16: a task search on an index of 494,343 rows ran out of time in the index and fell back to the scan (6 to 29 s a
page, no task_extent). The span read MIN and MAX in one statement, which walks every row of the store; and a search by
IDs walked the rows by time, testing each against the ID set. Now each end of the span is one lookup, and a search by
IDs is led by its IDs, so its work grows with the IDs' rows, not with the index. SQLite's progress handler (every 2000
steps) counts the work here, so these tests measure work, not time. And a query that runs out of time names its stage
in searched.index and in one log row of typed facts.
"""

from __future__ import annotations

import json
import sys
import time

import pytest

from agent_rocko import log_index as li
from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.log_index import LogIndex
from agent_rocko.operation_debug_log import OperationDebugLog

ROWS = 12000
BASE_NS = time.time_ns() - 3600 * 10**9


class _Context:
    def cancelled(self):
        return False

    def deadline_expired(self):
        return False


def _row(number: int) -> dict:
    """Ten task rows first (the oldest): workflow wf-task, two jobs; then background tasks of 20 rows each."""
    if number < 10:
        correlation = {"workflow_id": "wf-task", "job_id": f"job-task-{number % 2}"}
    else:
        correlation = {"workflow_id": f"wf-{number // 20}", "job_id": f"job-{number // 20}"}
    return {"event_id": f"r{number}", "occurred_at_ns": BASE_NS + number * 1000, "level": "INFO", "component": "c",
            "event_type": f"t.{number % 7}", "message": "a row", "correlation": correlation}


def _built(root, count: int) -> LogIndex:
    root.mkdir(parents=True, exist_ok=True)
    (root / "operations.jsonl").write_text("".join(json.dumps(_row(number)) + "\n" for number in range(count)),
                                           encoding="utf-8")
    index = LogIndex(root)
    index._breathe = lambda: 0.0  # Full pace: the test's own rows.
    index.run_pass()
    while any(index._behind.values()):
        index.run_pass()
    return index


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    return _built(tmp_path_factory.mktemp("big") / "logs", ROWS)


@pytest.fixture
def steps(monkeypatch):
    """Every call of a read's progress handler: one per 2000 SQLite steps of an index query (fix Z2: the interval is
    PROGRESS_STEPS, 100000 in use; these tests count in units of 2000)."""
    counted = []
    real = li._Read._progress
    monkeypatch.setattr(li, "PROGRESS_STEPS", 2000, raising=False)

    def counting(self):
        counted.append(1)
        return real(self)
    monkeypatch.setattr(li._Read, "_progress", counting)
    return counted


def _ids(found):
    return [row["event_id"] for row in found]


def test_the_span_reads_each_end_of_the_time_index_not_every_row(big, steps):
    span = big.span(["main"])["main"]
    assert (span["from_ns"], span["to_ns"]) == (BASE_NS, BASE_NS + (ROWS - 1) * 1000)
    assert len(steps) <= 2, f"{len(steps)} x 2000 steps for two ends of an index of {ROWS} rows"


def test_a_task_search_works_in_proportion_to_its_rows_not_the_index(big, steps):
    found, cut, late = big.expand([(None, "wf-task")])
    assert {value for _, value in found} == {"wf-task", "job-task-0", "job-task-1"} and not late
    del steps[:]
    extent = {}
    rows, more, late = big.search(stores=["main"], since_ns=None, until_ns=None, task_pairs=found, limit=3,
                                  extent=extent)
    assert _ids(rows) == ["r7", "r8", "r9"] and more and not late, "the newest page of the task, oldest first"
    assert extent["matching_rows"] == 10 and (extent["first_ns"], extent["last_ns"]) == (BASE_NS, BASE_NS + 9000)
    assert len(steps) <= 5, f"{len(steps)} x 2000 steps for a task of 10 rows (the oldest) among {ROWS}"
    # Every other filter is still applied, on the task's own rows.
    assert _ids(big.search(stores=["main"], since_ns=None, until_ns=None, task_pairs=found, limit=10,
                           event_type="t.3")[0]) == ["r3"]
    assert _ids(big.search(stores=["main"], since_ns=BASE_NS + 5000, until_ns=BASE_NS + 8000, task_pairs=found,
                           limit=10)[0]) == ["r5", "r6", "r7", "r8"]
    assert _ids(big.search(stores=["reads"], since_ns=None, until_ns=None, task_pairs=found, limit=10)[0]) == []


def test_a_correlation_search_is_led_by_its_first_id_too(big, steps):
    rows, more, late = big.search(stores=["main"], since_ns=None, until_ns=None, limit=3,
                                  correlation={"workflow_id": "wf-task", "job_id": "job-task-1"})
    assert _ids(rows) == ["r5", "r7", "r9"] and more and not late
    assert len(steps) <= 5, f"{len(steps)} x 2000 steps for 10 rows among {ROWS}"


# --- A query that runs out of time names its stage ----------------------------------------------------------------

@pytest.fixture
def small(tmp_path):
    reported = []
    root = tmp_path / "logs"
    root.mkdir()
    (root / "operations.jsonl").write_text("".join(json.dumps(_row(number)) + "\n" for number in range(60)),
                                           encoding="utf-8")
    index = LogIndex(root, report=lambda kind, message, details: reported.append((kind, details)))
    index.start()
    deadline = time.monotonic() + 10
    while not index.status()["caught_up"] and time.monotonic() < deadline:
        time.sleep(0.02)
    yield index, reported
    index.stop()


def _out_of_time_in(monkeypatch, *methods: str) -> None:
    """Only the named LogIndex methods' own reads start out of time."""
    real = LogIndex._reader

    def reader(self, budget=None):
        return real(self, -1.0) if sys._getframe(1).f_code.co_name in methods else real(self, budget)
    monkeypatch.setattr(LogIndex, "_reader", reader)


@pytest.mark.parametrize("method, stage", [("expand", "ties"), ("kinds", "kinds"), ("span", "span"),
                                           ("search", "rows"), (None, "extent")])
def test_a_query_that_runs_out_of_time_names_its_stage_and_logs_one_row_of_typed_facts(small, monkeypatch, method,
                                                                                     stage):
    index, reported = small
    if method is None:
        monkeypatch.setattr(li, "EXTENT_BUDGET_SECONDS", -1.0)
    else:
        _out_of_time_in(monkeypatch, method)
    result = build_log_application_service_binding(OperationDebugLog(index.log_root), index=index).handler(
        _Context(), {"task_id": "wf-task", "limit": 3})
    searched = result["searched"]
    assert searched["index"]["ran_out"] == stage
    timed = [details for kind, details in reported if kind == "log_index.query_timed_out"]
    with_stores = {"stores"} if stage in ("span", "rows") else set()  # idx2: the stores, where the query has them.
    assert len(timed) == 1 and set(timed[0]) == {"stage", "budget", "budget_s", "spent_s"} | with_stores
    assert timed[0]["stage"] == stage and timed[0].get("stores", ["main"]) == ["main"]
    assert timed[0]["budget"] == "default"  # bud1 (U5): no deadline of the read's own: the index's own budget.
    assert "wf-task" not in json.dumps(timed) and "a row" not in json.dumps(timed), "typed facts only"
    if stage in ("span", "rows"):  # Fix Z1: a rows stage out of time with nothing found falls to the scan too.
        assert searched["index"]["state"] == "error" and searched["source"] == "scan"
        assert result["record_count"] == 3 and not searched.get("cut_by_time")
    elif stage == "extent":
        assert searched["source"] == "index" and "left_out" in searched["task_extent"]


def test_a_report_that_fails_never_fails_or_stops_the_search(tmp_path, monkeypatch):
    index = _built(tmp_path / "logs", 60)
    index._report = lambda *args: 1 / 0
    _out_of_time_in(monkeypatch, "search")
    with pytest.raises(li.IndexTimeout, match="rows"):  # Fix Z1: as without the report: the caller scans.
        index.search(stores=["main"], since_ns=None, until_ns=None, limit=3, task_pairs=[(None, "wf-task")])


# --- Fix round 1 (Z1-Z5) -------------------------------------------------------------------------------------------

def test_z1_a_rows_stage_out_of_time_with_rows_in_hand_answers_them(tmp_path, monkeypatch):
    reported = []
    index = _built(tmp_path / "logs", 60)
    index._report = lambda kind, message, details: reported.append(details["stage"])
    calls = []

    def late(self):  # The deadline passes after three rows were read.
        calls.append(1)
        if len(calls) > 4:
            self.timed_out = True
        return self.timed_out
    monkeypatch.setattr(li._Read, "late", late)
    found, more, timed_out = index.search(stores=["main"], since_ns=None, until_ns=None, limit=10,
                                          task_pairs=[(None, "wf-task")])
    assert _ids(found) == ["r7", "r8", "r9"] and timed_out and reported == ["rows"]


def test_z2_the_deadline_is_checked_every_progress_steps(big, steps, monkeypatch):
    def count(interval):
        monkeypatch.setattr(li, "PROGRESS_STEPS", interval)
        del steps[:]
        big.event_types(stores=["main"], since_ns=None, until_ns=None, prefix=None, limit=50)
        return len(steps)
    fine, coarse = count(1000), count(8000)
    assert coarse > 0 and fine >= 4 * coarse, (fine, coarse)


def test_z3_a_withheld_id_is_named_by_its_key_only_when_the_key_is_one_of_ar_s_own(written):
    log_detail.tool_row("harness.model_tools.tool", tool="logs.read", outcome="completed",
                        component="mediated_model_tool_runner",
                        correlation={"run_id": "/a", "workload_id": "/b", "my_private_note": "/c", "x y": "/d", 7: "/e"})
    (_, _, _, details, _), kwargs = written[0]
    assert details["withheld"] == ["correlation.run_id", "correlation.workload_id", "correlation"]
    assert "my_private_note" not in json.dumps(details) and kwargs["correlation"] == {}


class _Watched:
    """A read's connection that calls `after(sql)` once each statement has run its first step."""

    def __init__(self, db, after):
        self.db, self.after = db, after

    def execute(self, sql, *args):
        cursor = self.db.execute(sql, *args)
        self.after(sql)
        return cursor

    def close(self):
        self.db.close()


def _watched(monkeypatch, after):
    real = LogIndex._reader

    def reader(self, budget=None):
        read = real(self, budget)
        read.db = _Watched(read.db, lambda sql: after(read, sql))
        return read
    monkeypatch.setattr(LogIndex, "_reader", reader)


def test_z4_the_span_checks_its_deadline_between_statements(tmp_path, monkeypatch):
    index = _built(tmp_path / "logs", 60)

    def spent(read, sql):
        if sql.startswith("SELECT MIN(occurred_ns)"):
            read.deadline = time.monotonic() - 1  # Out of time between the two ends.
    _watched(monkeypatch, spent)
    with pytest.raises(li.IndexTimeout, match="span"):
        index.span(["main"])


def test_z4_both_ends_of_the_span_describe_one_moment(tmp_path, monkeypatch):
    index = _built(tmp_path / "logs", 60)

    def a_row_lands(read, sql):
        if sql.startswith("SELECT MIN(occurred_ns)"):
            db = __import__("sqlite3").connect(index.path, timeout=5)
            try:
                file_id = db.execute("SELECT MIN(file_id) FROM files").fetchone()[0]
                db.execute("INSERT INTO rows(file_id, store, event_id, occurred_ns, record) VALUES(?, 'main', "
                           "'late-1', ?, x'00')", (file_id, BASE_NS + 10**12))
                db.commit()
            finally:
                db.close()
    _watched(monkeypatch, a_row_lands)
    span = index.span(["main"])["main"]
    assert (span["from_ns"], span["to_ns"]) == (BASE_NS, BASE_NS + 59 * 1000), "the moment the span began"
    monkeypatch.undo()
    assert index.span(["main"])["main"]["to_ns"] == BASE_NS + 10**12, "the row did land"


def test_z5_the_first_stage_to_run_out_stays_named(small, monkeypatch):
    index, reported = small
    _out_of_time_in(monkeypatch, "expand", "span")
    result = build_log_application_service_binding(OperationDebugLog(index.log_root), index=index).handler(
        _Context(), {"task_id": "wf-task", "limit": 3})
    searched = result["searched"]
    assert searched["index"]["state"] == "error" and searched["source"] == "scan", "the span's timeout: the scan"
    assert searched["index"]["ran_out"] == "ties", "the first to run out"
    assert [details["stage"] for kind, details in reported if kind == "log_index.query_timed_out"] == ["ties", "span"]


def test_the_start_logs_a_timed_out_query_as_degraded(tmp_path, monkeypatch):
    from agent_rocko import cli
    monkeypatch.setattr(cli, "_READ_LOGS", {})
    main = OperationDebugLog(tmp_path / "m")
    index = cli._start_log_index(main)
    try:
        index._say("log_index.query_timed_out", "A log search index query ran out of its time budget",
                   {"stage": "rows", "budget_s": 2.0, "spent_s": 2.1})
    finally:
        index.stop()
    rows = [json.loads(line) for line in (tmp_path / "m" / "operations.jsonl").read_text(encoding="utf-8").splitlines()]
    row, = [row for row in rows if row["event_type"] == "log_index.query_timed_out"]
    assert (row["level"], row["outcome"], row["details"]["stage"]) == ("WARNING", "degraded", "rows")


# --- Item 5: AR's own IDs with a "/" are kept whole; a path is withheld and named -------------------------------------

from agent_rocko import log_detail, model_call_watch  # noqa: E402
from agent_rocko import mediated_application_services as mas  # noqa: E402

AR_IDS = {  # Each as AR makes it (src/agent_rocko, the line that makes it).
    "mediated_application_services.py:2679": "tool/model-tool-call-0123456789abcdef0123456789abcdef",
    "resource_governed_execution.py:356": "resource/model/req-1",
    "resource_governed_execution.py:358": "model/req-1",
    "model_harness_runtime.py:4967": "worker/req-1",
    "model_harness_runtime.py:5344": "reviewer/req-1",
    "model_harness_runtime.py:4051": "chat/req-1",
    "model_harness_runtime.py:3297": "session/s-1",
    "isolated_python_runtime.py:349": "worker/req-1/verify",
    "model_harness_runtime.py:1640": "recursive-model/worker/req-1/2",
    "self_build_guardian.py:842": "prom-1/migration/m-1/apply",
    "model_hub.py:891": "model-hub/" + "a" * 64,
    "plain": "workflow-abc",
}
PATHS = {"absolute": "/home/user/notes.txt", "windows": "C:\\Users\\user\\notes.txt", "windows-slash": "C:/Users/u",
         "home": "~/notes.txt", "dot": "./notes.txt", "up": "../notes.txt", "inner-up": "a/../b", "unc": "\\\\srv\\share",
         "empty-part": "a//b", "trailing": "a/b/", "space": "my files/a", "dotted-first": "notes.txt/a"}


@pytest.fixture
def written(monkeypatch):
    rows = []
    monkeypatch.setattr(model_call_watch, "record_step", lambda *args, **kwargs: rows.append((args, kwargs)))
    monkeypatch.setattr(log_detail, "FULL", True)
    return rows


@pytest.mark.parametrize("value", AR_IDS.values(), ids=AR_IDS.keys())
def test_an_id_ar_makes_is_kept_whole(value):
    assert log_detail.task_id(value) == value and log_detail._ids({"request_id": value}) == {"request_id": value}


@pytest.mark.parametrize("value", PATHS.values(), ids=PATHS.keys())
def test_a_path_is_withheld_and_named_never_dropped_unsaid(written, value):
    log_detail.tool_row("harness.model_tools.tool", tool="logs.read", outcome="completed",
                        component="mediated_model_tool_runner",
                        correlation={"workload_id": value, "request_id": "tool/model-tool-call-1"})
    (_, _, _, details, _), kwargs = written[0]
    assert kwargs["correlation"] == {"request_id": "tool/model-tool-call-1"}
    assert details["withheld"] == ["correlation.workload_id"] and value not in json.dumps(written, default=str)


def test_the_341a_rows_carry_a_tool_request_id_whole(written):
    ids = {"run_id": "chat-1", "operation_id": "session/s-1", "workload_id": "worker/req-1", "lease_id": "lease-1",
           "request_id": "tool/model-tool-call-692a"}  # The model loop's own (mediated_model_tools._detail_ids).
    log_detail.turn_row("harness.model_tools.turn", turn=1, component="mediated_model_tool_runner", correlation=ids)
    log_detail.tool_row("harness.model_tools.tool", tool="logs.read", outcome="completed",
                        component="mediated_model_tool_runner", correlation=ids)
    assert [kwargs["correlation"] for _, kwargs in written] == [ids, ids]
    assert all("withheld" not in args[3] for args, _ in written)


def test_the_342a_row_carries_its_ids_whole_and_names_one_withheld(written):
    ids = {"operation_id": "session/s-1", "invocation_id": "model-tool-call-692a", "workload_id": "worker/req-1",
           "request_id": "tool/model-tool-call-692a"}
    mas._say_replaced("refused", "logs.read", "records", 70000, ids)
    mas._say_replaced("refused", "logs.read", "records", 70000, {**ids, "workload_id": "/home/user/notes.txt"})
    (first, first_kw), (second, second_kw) = written
    assert first[0] == "tool.result_replaced" and first_kw["correlation"] == ids and "withheld" not in first[3]
    assert "workload_id" not in second_kw["correlation"] and second[3]["withheld"] == ["correlation.workload_id"]
