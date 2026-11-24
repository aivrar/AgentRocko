"""Source342a: four fixes from the real run (Run 15) to the installed log search.

X1: the index never slows AR's start or its work. No pass (no file read, no SQLite file) before AR serves (cli.py says
ready just before the listener serves; a fixed wait when no one says so); while behind, a small share (a CPU-bound
stand-in thread keeps at least about 70 percent of its throughput during a backfill); its caught_up row carries the
backfill's seconds, files and rows; a search meanwhile scans and says so.
X2: one row when a tool's reply is replaced for size (refused or shortened), typed facts only; it never fails or changes
the call.
X3: logs.read through the model's tools fits the tool's limit: the oldest rows (for event_types, the least counted) are
left out and counted, and a records search never ends in tool.response_too_large.
X4: a task's search answered from the index gives its extent (all matching rows, first and last time, rows per event
type), and pages read back by next_until_ns give every row once, ties at a page's edge included.

Real logs on disk, a real index thread, AR's real mediated tool path; stand-ins only for a request context.
"""
from __future__ import annotations

import json
import shutil
import statistics
import threading
import time
import warnings
from pathlib import Path
from types import SimpleNamespace as NS

import sqlite3
import zlib

import pytest

from agent_rocko import log_index as li
from agent_rocko import log_detail, model_call_watch
from agent_rocko import operation_debug_log as odl
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                              ApplicationServiceError, build_application_service_registry)
from agent_rocko.log_application_services import _fit_records, build_log_application_service_binding
from agent_rocko.log_index import LogIndex
from agent_rocko.mediated_application_services import (_bounded_tool_result, _canonical_json,
                                                       application_service_tool_catalog)
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_RESULT_BYTES, MediatedToolContext
from agent_rocko.operation_debug_log import OperationDebugLog

SRC = Path(li.__file__).resolve().parent


class _Context:
    def cancelled(self):
        return False

    def deadline_expired(self):
        return False


def _emit(log, event_type="test.row", message="a row", **values):
    return log.emit(level="INFO", event_type=event_type, component="t", message=message, **values)


def _said(reported, event_type):
    return [details for kind, _, details in reported if kind == event_type]


def _first_catch_up(index, timeout=10):
    """Fix Y3: until its first catch-up, catch_up() answers at once; wait for that one first."""
    deadline = time.monotonic() + timeout
    while not index.status().get("caught_up", True) and time.monotonic() < deadline:
        time.sleep(0.02)
    return index.catch_up(timeout)


def _held_index(root, reported, fallback=60.0):
    index = LogIndex(root, report=lambda kind, message, details: reported.append((kind, message, details)))
    index.hold(fallback)
    index.start()
    return index


# --- X1 (a): nothing before AR serves -----------------------------------------------------------------------------------

def test_x1_no_pass_and_no_sqlite_file_before_ready_then_a_caught_up_row_with_its_facts(tmp_path):
    main = OperationDebugLog(tmp_path / "logs")
    for number in range(30):
        _emit(main, f"row.{number % 3}", correlation={"workflow_id": "wf-1"})
    reported = []
    index = _held_index(main.log_root, reported)
    try:
        time.sleep(0.6)
        assert not index.path.exists() and not index.path.parent.exists(), "no SQLite work before ready"
        assert index._last_pass_ns == 0 and index._backfill_files == 0 and index.status()["ready"] is False
        started = time.monotonic()
        assert index.catch_up(5) is False and time.monotonic() - started < 0.1, "a search does not wait for it"
        assert _said(reported, "log_index.started")[0]["waits_for_ready"] is True
        index.ready()
        assert _first_catch_up(index)
        deadline = time.monotonic() + 5  # The row follows the pass a search waited for.
        while not _said(reported, "log_index.caught_up") and time.monotonic() < deadline:
            time.sleep(0.02)
        caught, = _said(reported, "log_index.caught_up")
        assert caught["ready_by"] == "signal" and caught["files"] == 1 and caught["rows"] == 30
        assert caught["backfill_files_read"] == 1 and caught["backfill_rows_read"] == 30
        assert caught["backfill_seconds"] >= caught["busy_seconds"] >= 0 and caught["rest_factor"] == 3.0
    finally:
        index.stop()


def test_x1_with_no_ready_signal_the_fixed_wait_starts_the_passes(tmp_path):
    main = OperationDebugLog(tmp_path / "logs")
    _emit(main)
    reported = []
    index = _held_index(main.log_root, reported, fallback=0.3)
    try:
        deadline = time.monotonic() + 10
        while not _said(reported, "log_index.caught_up") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _said(reported, "log_index.caught_up")[0]["ready_by"] == "fallback"
    finally:
        index.stop()


def test_x1_a_held_index_stops_at_once(tmp_path):
    index = LogIndex(tmp_path / "logs")
    index.hold(600)
    index.start()
    started = time.monotonic()
    assert index.stop(2.0) and time.monotonic() - started < 1.0


def test_x1_cli_holds_the_index_at_start_and_says_ready_just_before_serving(tmp_path):
    from agent_rocko import cli
    main = OperationDebugLog(tmp_path / "logs")
    _emit(main)
    index = cli._start_log_index(main)
    try:
        time.sleep(0.3)
        assert index is not None and index.status()["ready"] is False and not index.path.exists()
    finally:
        index.stop()
    text = (SRC / "cli.py").read_text(encoding="utf-8")
    serve = text.index("            server.serve_forever()")
    assert text.rindex("log_index.ready()", 0, serve) > text.rindex('print(f"Agent Rocko ingress:', 0, serve)
    assert text.count("log_index.ready()") == 1


def test_x1_a_search_while_the_index_waits_scans_and_says_so(tmp_path):
    main = OperationDebugLog(tmp_path / "logs")
    _emit(main, "a.row", correlation={"workflow_id": "wf-1"})
    reported = []
    index = _held_index(main.log_root, reported)
    try:
        binding = build_log_application_service_binding(main, index=index)
        result = binding.handler(_Context(), {"task_id": "wf-1"})
        assert result["searched"]["index"]["state"] == "waiting" and result["searched"]["source"] == "scan"
        assert [row["event_type"] for row in result["records"]] == ["a.row"]
    finally:
        index.stop()


# --- X1 (b): a small share while behind -----------------------------------------------------------------------------

def _archive_files(root: Path, megabytes: int) -> int:
    """Rotated (.pending) files of realistic rows, written directly: the index reads them as it reads AR's own."""
    root.mkdir(parents=True, exist_ok=True)
    now, rows, number = time.time_ns() - 3600 * 10**9, 0, 0
    pad = "x" * 260
    for part in range(4):
        lines = []
        size = 0
        while size < megabytes * 1024 * 1024 // 4:
            line = json.dumps({"event_id": f"ev-{number}", "occurred_at_ns": now + number, "level": "INFO",
                               "component": "load", "event_type": f"load.row{number % 7}",
                               "message": f"row {number} {pad}", "outcome": "observed",
                               "correlation": {"workflow_id": f"wf-{number % 50}", "job_id": f"job-{number}"},
                               "details": {"n": number}}, separators=(",", ":"))
            lines.append(line)
            size += len(line) + 1
            number += 1
        name = f"operations.20261114T{120000000000 + part:012d}Z.{part:08x}.jsonl.pending"
        (root / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
        rows += len(lines)
    return rows


def _cpu_work():
    """A CPU-bound stand-in for AR's own threads: pure Python, holding the GIL as it runs."""
    total = 0
    for item in range(2000):
        total += item


def _start_like_work(state={}):
    """A stand-in for AR's start: many small SQLite reads, each letting go of the GIL and taking it back."""
    db = state.get(threading.get_ident())
    if db is None:
        import sqlite3
        db = state[threading.get_ident()] = sqlite3.connect(":memory:", check_same_thread=False)
        db.execute("CREATE TABLE t(a INTEGER PRIMARY KEY, b TEXT)")
        db.executemany("INSERT INTO t VALUES(?, ?)", [(number, "x" * 40) for number in range(2000)])
    for number in range(20):
        db.execute("SELECT b FROM t WHERE a = ?", (number * 97 % 2000,)).fetchone()


STAND_INS = {"cpu": _cpu_work, "start_like": _start_like_work}


def _rate(kind: str, seconds: float) -> float:
    """The stand-in's units of work per second over `seconds`, on its own thread."""
    stop, count, work = threading.Event(), [0], STAND_INS[kind]

    def run():
        while not stop.is_set():
            work()
            count[0] += 1
    thread = threading.Thread(target=run, daemon=True)
    started = time.monotonic()
    thread.start()
    time.sleep(seconds)
    stop.set()
    thread.join()
    return count[0] / (time.monotonic() - started)


def _during(root: Path, *, old_way: bool, window: float) -> dict:
    """Each stand-in's rate while a backfill runs (old_way: the 340a pace, 4 MiB chunks, 0.05 s between them), with
    the rows the index read in each window and whether it was still behind at the end."""
    index = LogIndex(root)
    if old_way:
        index._caught_up_said = True  # The ordinary passes' pace, which was the backfill's pace before this fix.
    index.start()
    found = {"index": index}
    try:
        deadline = time.monotonic() + 10
        while index._db is None and time.monotonic() < deadline:
            time.sleep(0.01)
        for kind in STAND_INS:
            before = _indexed(index)
            found[kind] = _rate(kind, window)
            found[kind + "_rows"] = _indexed(index) - before
        found["behind"] = not index._caught_up_said or old_way
        return found
    except BaseException:
        index.stop()
        raise


def _catch_up_seconds(root: Path, *, old_way: bool) -> float:
    index = LogIndex(root)
    if old_way:
        index._caught_up_said = True
    started = time.monotonic()
    index.start()
    try:
        while time.monotonic() - started < 180:
            done = (index._last_pass_ns and not any(index._behind.values())) if old_way else index._caught_up_said
            if done:
                return round(time.monotonic() - started, 2)
            time.sleep(0.05)
        raise AssertionError("the backfill did not finish in 180 s")
    finally:
        index.stop()


def _indexed(index) -> int:
    return index._backfill_rows


def test_x1_a_backfill_leaves_a_cpu_bound_thread_at_least_70_percent_and_a_search_meanwhile_scans(tmp_path):
    root = tmp_path / "logs"
    rows = _archive_files(root, 24)
    alone = {kind: [_rate(kind, 1.5)] for kind in STAND_INS}
    new = _during(root, old_way=False, window=2.0)
    index = new["index"]
    try:
        assert new["behind"], "the windows ended inside the backfill"
        busy, read = index._backfill_busy, index._backfill_rows
        result = build_log_application_service_binding(OperationDebugLog(root), index=index).handler(
            _Context(), {"event_type_prefix": "load.row3", "limit": 5})
        assert result["searched"]["index"]["state"] == "behind" and result["searched"]["source"] == "scan"
        assert result["record_count"] + result.get("held_for_next_page", 0) == 5
    finally:
        index.stop()
    for kind in STAND_INS:
        alone[kind].append(_rate(kind, 1.5))
    shutil.rmtree(root / li.INDEX_FOLDER)  # The 340a pace from the start too.
    old = _during(root, old_way=True, window=2.0)
    old["index"].stop()
    idle = {}
    for pace in ("new", "340a"):  # The whole backfill on an idle AR: what the small share costs in time.
        shutil.rmtree(root / li.INDEX_FOLDER)
        idle[pace] = _catch_up_seconds(root, old_way=pace == "340a")
    share = {kind: new[kind] / statistics.mean(alone[kind]) for kind in STAND_INS}
    old_share = {kind: old[kind] / statistics.mean(alone[kind]) for kind in STAND_INS}
    warnings.warn("Source342a X1 numbers: " + json.dumps({
        "alone_per_s": {kind: [round(value) for value in alone[kind]] for kind in STAND_INS},
        "new_backfill": {kind: f"{new[kind]:.0f}/s = {share[kind]:.0%}, index read {new[kind + '_rows']} rows"
                         for kind in STAND_INS},
        "340a_pace": {kind: f"{old[kind]:.0f}/s = {old_share[kind]:.0%}, index read {old[kind + '_rows']} rows"
                      for kind in STAND_INS},
        "new_backfill_total": f"{read} of {rows} rows, {busy:.2f} s busy, chunk {index._chunk // 1024} KiB",
        "idle_whole_backfill_s": idle}))
    assert share["cpu"] >= 0.70 and share["start_like"] >= 0.70, (share, alone, new)


def test_x1_the_next_chunk_takes_about_a_tenth_of_a_second_and_never_passes_the_line_bound(monkeypatch):
    assert li._next_chunk(256 * 1024, 0.4) == 64 * 1024
    assert li._next_chunk(256 * 1024, 0.001) == 512 * 1024, "at most twice the last"
    assert li._next_chunk(4 * 1024 * 1024, 0.0) == li.CHUNK_BYTES
    monkeypatch.setattr(li, "CHUNK_BYTES", 256)
    assert li._next_chunk(256, 0.0001) == 256


# --- X2: a row when a reply is replaced for size ----------------------------------------------------------------------

@pytest.fixture
def log(tmp_path, monkeypatch):
    main = OperationDebugLog(tmp_path / "applog")
    monkeypatch.setattr(model_call_watch, "_log", main)
    return main


def _replaced(log):
    text = log.path.read_text(encoding="utf-8") if log.path.exists() else ""
    return [row for row in map(json.loads, text.splitlines()) if row["event_type"] == "tool.result_replaced"]


def _big(ok=True):
    return {"request_id": "tool/x", "capability_id": "logs.read", "ok": ok, "status": 200,
            "result": {"items": ["SECRET-CONTENT " * 20] * 400, "id": "made-1"}}


def test_x2_a_refused_reply_writes_one_row_of_typed_facts(log):
    value = _big()
    shown = _bounded_tool_result(value, capability_id="logs.read", action="records", effect="read_only",
                                 correlation={"operation_id": "op-1", "invocation_id": "call-1", "workload_id": "w-1"})
    assert shown["error"]["code"] == "tool.response_too_large"
    row, = _replaced(log)
    assert row["details"] == {"replaced_by": "refused", "reply_bytes": len(_canonical_json(value)),
                              "limit_bytes": MAX_MEDIATED_TOOL_RESULT_BYTES, "capability": "logs.read",
                              "action": "records"}
    assert row["outcome"] == "refused" and row["correlation"]["operation_id"] == "op-1"
    assert row["correlation"]["invocation_id"] == "call-1" and "SECRET" not in json.dumps(row)


def test_x2_a_shortened_reply_writes_one_row_and_an_unsafe_action_name_is_withheld(log):
    shown = _bounded_tool_result(_big(), capability_id="workspaces.manage", action="a path/with spaces",
                                 effect="external_effect")
    assert "result_shortened" in shown
    row, = _replaced(log)
    assert row["details"]["replaced_by"] == "shortened" and row["outcome"] == "shortened"
    assert row["details"]["capability"] == "workspaces.manage" and row["details"]["withheld"] == ["action"]
    assert "with spaces" not in json.dumps(row)


def test_x2_a_reply_that_fits_writes_nothing_and_a_failing_row_never_changes_the_call(log, monkeypatch):
    small = {"ok": True, "result": {"a": 1}}
    assert _bounded_tool_result(small, capability_id="logs.read") is small and _replaced(log) == []
    expected = _bounded_tool_result(_big(), capability_id="logs.read", action="records")

    def broken(*args, **kwargs):
        raise RuntimeError("the log is gone")
    monkeypatch.setattr(model_call_watch, "record_step", broken)
    assert _bounded_tool_result(_big(), capability_id="logs.read", action="records") == expected
    monkeypatch.setattr(log_detail, "safe_name", broken)
    assert _bounded_tool_result(_big(), capability_id="logs.read", action="records") == expected


# --- X3: a reply that fits the model's tool -----------------------------------------------------------------------------

def _big_task(root: Path, rows: int, *, task="wf-big"):
    main = OperationDebugLog(root, max_file_bytes=4 * 1024 * 1024)
    for number in range(rows):
        _emit(main, f"step.kind{number % 9}", f"step {number} of the task " + "w" * 180,
              correlation={"workflow_id": task, "job_id": f"job-{number}"}, details={"n": number})
    return main


def _tool(registry, root):
    mediated = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        registry, principal_id="operator-one", discovery_version=60))
    definition = mediated._entries["application.logs.read"].definition
    tool = mediated.resolve(definition.tool_id, definition.version)
    context = MediatedToolContext(workspace_root=root, operation_id="op-tool", workload_id="work",
                                  invocation_id="call-9", lease_id="lease", fencing_token=1,
                                  started_at_ns=time.time_ns())
    return lambda payload: tool.handler(context, {"payload_json": json.dumps(payload)})


@pytest.mark.parametrize("use_index", [True, False], ids=["index", "scan"])
def test_x3_limit_1000_on_a_large_task_through_the_model_s_tool_returns_rows_that_fit(tmp_path, log, use_index):
    main = _big_task(tmp_path / "logs", 1200)
    index = None
    if use_index:
        index = LogIndex(main.log_root)
        index.start()
        assert _first_catch_up(index, 20)
    try:
        registry = build_application_service_registry((build_log_application_service_binding(main, index=index),))
        call = _tool(registry, tmp_path)
        shown = call({"task_id": "wf-big", "limit": 1000})
        assert shown["ok"] is True, shown
        size = len(_canonical_json(shown))
        result = shown["result"]
        assert size <= MAX_MEDIATED_TOOL_RESULT_BYTES, size
        assert result["record_count"] > 50 and result["omitted_for_size"] > 0 and result["has_more"] is True
        assert result["record_count"] + result["omitted_for_size"] + result.get("held_for_next_page", 0) == 1000
        assert result["fitted_to_tool_bytes"] == MAX_MEDIATED_TOOL_RESULT_BYTES
        numbers = [row["details"]["n"] for row in result["records"]]
        assert numbers == list(range(1200 - len(numbers), 1200)), "the newest rows, none skipped"
        assert result["searched"]["source"] == ("index" if use_index else "scan")
        assert _replaced(log) == [], "fitted by the service: nothing replaced"
        # The same question over the page's transport (no tool limit) still answers all 1000.
        whole = registry.invoke("logs.read", ApplicationServiceContext(
            "page", ApplicationPrincipal.internal("reader", ("logs:read",))), {"task_id": "wf-big", "limit": 1000})
        assert whole.result["record_count"] + whole.result.get("held_for_next_page", 0) == 1000
        assert whole.result["omitted_for_size"] == 0 and "fitted_to_tool_bytes" not in whole.result
    finally:
        if index is not None:
            index.stop()


def test_x3_event_types_through_the_model_s_tool_fit_with_the_least_counted_left_out(tmp_path, log):
    main = OperationDebugLog(tmp_path / "logs", max_file_bytes=4 * 1024 * 1024)
    for number in range(1000):
        for _ in range(1 + (number < 10)):
            _emit(main, f"kind.of.event.with.a.rather.long.name.number.{number:04d}")
    registry = build_application_service_registry((build_log_application_service_binding(main),))
    shown = _tool(registry, tmp_path)({"action": "event_types", "limit": 1000})
    assert shown["ok"] is True and len(_canonical_json(shown)) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    result = shown["result"]
    assert result["omitted_for_size"] > 0 and result["has_more"] is True
    assert result["type_count"] + result["omitted_for_size"] == 1000
    assert all(row["count"] == 2 for row in result["event_types"][:10]), "most counted first, kept"


def test_x3_the_context_field_is_checked():
    principal = ApplicationPrincipal.internal("reader", ("logs:read",))
    for bad in (True, 100, "65536", 1.5):
        with pytest.raises(ValueError):
            ApplicationServiceContext("r", principal, tool_result_bytes=bad)
    assert ApplicationServiceContext("r", principal).tool_result_bytes is None


# --- X4: the extent, and pages that give every row once ----------------------------------------------------------------

class _Clock:
    """Rows in groups of three sharing one nanosecond, so page edges fall on ties."""

    def __init__(self):
        self.base, self.count = time.time_ns() - 3600 * 10**9, 0

    def time_ns(self):
        value = self.base + (self.count // 3) * 1000
        self.count += 1
        return value

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def task(tmp_path, monkeypatch):
    main = OperationDebugLog(tmp_path / "logs", max_file_bytes=256 * 1024)  # Rotations along the way.
    monkeypatch.setattr(odl, "time", _Clock())
    for number in range(350):
        _emit(main, f"step.{('begun', 'tool', 'turn', 'ended', 'note')[number % 5]}",
              correlation={"workflow_id": "wf-page", "job_id": f"job-{number % 7}"}, details={"n": number})
        if number % 50 == 0:
            _emit(main, "other.task", correlation={"workflow_id": "wf-other"})
    monkeypatch.undo()
    index = LogIndex(main.log_root)
    index.start()
    assert _first_catch_up(index, 20)
    yield NS(main=main, index=index)
    index.stop()


def _pages(binding, payload):
    seen, pages, until, held = [], 0, None, 0
    while pages < 60:
        asked = {**payload, **({"until_ns": until} if until is not None else {})}
        result = binding.handler(_Context(), asked)
        pages += 1
        seen += [row["details"]["n"] for row in result["records"]]
        held += result.get("held_for_next_page", 0)
        if not result["has_more"] or not result["records"]:
            return seen, pages, held, result
        until = result["next_until_ns"]
        assert until == result["records"][0]["occurred_at_ns"] - 1
    raise AssertionError("paging did not end")


@pytest.mark.parametrize("use_index", [True, False], ids=["index", "scan"])
def test_x4_pages_read_back_by_next_until_ns_give_every_row_once(task, use_index):
    binding = build_log_application_service_binding(task.main, index=task.index if use_index else None)
    seen, pages, held, last = _pages(binding, {"task_id": "wf-page", "limit": 40})
    assert sorted(seen) == list(range(350)) and len(seen) == len(set(seen)), "every row once"
    assert pages >= 9 and held > 0, "page edges fell on ties and those rows waited for the next page"
    assert last["searched"]["source"] == ("index" if use_index else "scan")


def test_x4_a_task_answered_from_the_index_says_its_extent(task):
    binding = build_log_application_service_binding(task.main, index=task.index)
    result = binding.handler(_Context(), {"task_id": "wf-page", "limit": 10})
    extent = result["searched"]["task_extent"]
    assert extent["matching_rows"] == 350 and sum(extent["by_event_type"].values()) == 350
    assert extent["by_event_type"] == {f"step.{name}": 70 for name in ("begun", "ended", "note", "tool", "turn")}
    assert extent["first_ns"] < extent["last_ns"] and extent["more_event_types"] is False
    assert result["records"][-1]["occurred_at_ns"] == extent["last_ns"]
    assert result["record_count"] + result.get("held_for_next_page", 0) == 10


def test_x4_an_extent_the_budget_could_not_count_is_left_out_with_a_note(task, monkeypatch):
    monkeypatch.setattr(LogIndex, "_extent", staticmethod(lambda *args: None))
    result = build_log_application_service_binding(task.main, index=task.index).handler(
        _Context(), {"task_id": "wf-page", "limit": 10})
    assert "left_out" in result["searched"]["task_extent"]
    assert result["record_count"] + result.get("held_for_next_page", 0) == 10


def test_x4_more_than_40_event_types_are_named_up_to_40(tmp_path, monkeypatch):
    main = OperationDebugLog(tmp_path / "logs")
    for number in range(45):
        _emit(main, f"kind.{number:02d}", correlation={"workflow_id": "wf-many"})
    index = LogIndex(main.log_root)
    index.start()
    try:
        assert _first_catch_up(index)
        extent = build_log_application_service_binding(main, index=index).handler(
            _Context(), {"task_id": "wf-many"})["searched"]["task_extent"]
        assert extent["matching_rows"] == 45 and len(extent["by_event_type"]) == 40
        assert extent["more_event_types"] is True
    finally:
        index.stop()


def test_x4_the_hint_says_where_to_look_and_how_to_read_further_back():
    from agent_rocko import mediated_application_services as mas
    for line in (mas._LOGS_HINT_BEFORE_72, mas._LOGS_HINT_FROM_72):  # tool1 (U1): below discovery 72, and from it.
        assert "searched.task_extent first for the task's outline" in line
        assert "until_ns set to next_until_ns (the oldest row's occurred_at_ns minus 1)" in line
        assert "A page asked with until_ns counts only up to it: take a task's totals from the first page." in line


# --- Fix round 1 (Y1-Y8) ------------------------------------------------------------------------------------------------

def _archive(root: Path, part: int, rows: int, first: int) -> None:
    root.mkdir(parents=True, exist_ok=True)
    now = time.time_ns() - 3600 * 10**9
    lines = [json.dumps({"event_id": f"y-{part}-{number}", "occurred_at_ns": now + first + number, "level": "INFO",
                         "component": "y", "event_type": f"part{part}.row", "message": "a row",
                         "correlation": {"workflow_id": "wf-y"}}) for number in range(rows)]
    name = f"operations.20261114T{120000000000 + part:012d}Z.{part:08x}.jsonl.pending"
    (root / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _types_in(index):
    db = sqlite3.connect(index.path)
    try:
        return {row[0] for row in db.execute("SELECT DISTINCT event_type FROM rows")}
    finally:
        db.close()


def test_y1_complete_files_cost_no_rest_and_a_spent_budget_still_reads_the_first_unread_file(tmp_path, monkeypatch):
    root = tmp_path / "logs"
    for part in range(6):
        _archive(root, part, 20, part * 100)
    index = LogIndex(root)
    index.run_pass()
    assert index._caught_up_said and _types_in(index) == {f"part{part}.row" for part in range(6)}
    rests = []
    monkeypatch.setattr(index, "_breathe", lambda: rests.append(1) or 0.0)
    index._caught_up_said = False  # As during a backfill.
    index.run_pass()
    assert rests == [], "a file found already complete costs no rest"
    _archive(root, 7, 20, 900)
    _archive(root, 8, 20, 1000)
    monkeypatch.setattr(li, "PASS_BUDGET_SECONDS", 0.0)  # The budget is spent before the first file.
    index._caught_up_said = False
    index.run_pass()
    assert "part7.row" in _types_in(index) and "part8.row" not in _types_in(index), (
        "the pass read the first unread file, then the spent budget ended it")
    assert len(rests) == 2, "rests only after real reading: the read file's chunk and its end"
    index.run_pass()
    assert "part8.row" in _types_in(index), "the next pass goes on from there"


def test_y2_one_rest_never_passes_its_ceiling(tmp_path):
    index = LogIndex(tmp_path / "logs")
    waits = []
    index._stop = NS(wait=lambda seconds: waits.append(seconds) or False, is_set=lambda: False)
    index._work_began = time.monotonic() - 10.0  # A ten-second disk stall.
    assert index._breathe() >= 10.0
    assert waits == [li.BACKFILL_MAX_REST_SECONDS] and li.BACKFILL_MAX_REST_SECONDS == 2.0


def test_y3_no_search_waits_for_the_first_backfill(tmp_path):
    root = tmp_path / "logs"
    _archive_files(root, 8)
    index = LogIndex(root)
    index.start()
    try:
        deadline = time.monotonic() + 10
        while index._db is None and time.monotonic() < deadline:
            time.sleep(0.01)
        started = time.monotonic()
        assert index.catch_up() is False and time.monotonic() - started < 0.2
        started = time.monotonic()
        result = build_log_application_service_binding(OperationDebugLog(root), index=index).handler(
            _Context(), {"event_type_prefix": "load.row3", "limit": 3})
        took = time.monotonic() - started
        assert not index.status()["caught_up"], "still the first backfill"
        assert result["searched"]["index"]["state"] == "behind" and result["searched"]["index"]["first_reading"]
        assert result["searched"]["source"] == "scan" and took < li.CATCH_UP_WAIT_SECONDS, took
    finally:
        index.stop()


def test_y4_a_row_too_large_on_its_own_never_empties_or_ends_a_page(tmp_path):
    main = OperationDebugLog(tmp_path / "logs")
    for number in range(3):
        _emit(main, "y4.row", "a row", correlation={"workflow_id": "wf-y4"},
              details={"n": number, "pad": "p" * (5000 if number == 2 else 10)})
    binding = build_log_application_service_binding(main)
    whole = binding.handler(_Context(), {"task_id": "wf-y4", "maximum_bytes": 4096, "limit": 3})
    assert [row.get("row_too_large") for row in whole["records"]] == [None, None, True], "the page went on behind it"
    stub = whole["records"][-1]
    assert set(stub) == {"event_id", "event_type", "occurred_at", "occurred_at_ns", "level", "component",
                         "row_too_large", "row_bytes"} and stub["row_bytes"] > 4096
    page = binding.handler(_Context(), {"task_id": "wf-y4", "maximum_bytes": 4096, "limit": 1})
    assert page["records"][0]["row_too_large"] and page["has_more"] and page["next_until_ns"] == (
        stub["occurred_at_ns"] - 1), "the model can always get past it"


def test_y4_the_tool_fit_answers_a_row_too_large_by_its_typed_fields():
    rows = [{"event_id": f"e{number}", "event_type": "y4.row", "occurred_at_ns": number, "level": "INFO",
             "component": "t", "details": {"pad": "p" * (70000 if number == 3 else 10)}} for number in (1, 2, 3)]
    result = {"records": rows, "record_count": 3, "omitted_for_size": 0, "has_more": False, "searched": {}}
    assert _fit_records(result, MAX_MEDIATED_TOOL_RESULT_BYTES) == 0
    assert [row.get("row_too_large") for row in result["records"]] == [None, None, True]
    assert result["records"][-1]["row_bytes"] > 70000 and "details" not in result["records"][-1]


class _Fixed:
    """A clock the test sets row by row."""

    def __init__(self):
        self.now = 0

    def time_ns(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def tied(tmp_path, monkeypatch):
    main = OperationDebugLog(tmp_path / "logs")
    clock = _Fixed()
    monkeypatch.setattr(odl, "time", clock)
    base = time.time_ns() - 3600 * 10**9
    for number in range(8):
        clock.now = base + min(number, 3) * 1000  # Rows 3 to 7 share one time, the newest.
        _emit(main, "y5.row", correlation={"workflow_id": "wf-y5"}, details={"n": number})
    monkeypatch.undo()
    index = LogIndex(main.log_root)
    index.start()
    assert _first_catch_up(index)
    yield NS(main=main, index=index, tied_ns=base + 3000)
    index.stop()


@pytest.mark.parametrize("use_index", [True, False], ids=["index", "scan"])
def test_y5_a_page_all_of_one_time_says_so_and_names_the_query_that_reads_the_rest(tied, use_index):
    binding = build_log_application_service_binding(tied.main, index=tied.index if use_index else None)
    page = binding.handler(_Context(), {"task_id": "wf-y5", "limit": 2})
    assert {row["occurred_at_ns"] for row in page["records"]} == {tied.tied_ns} and len(page["records"]) == 2
    assert page["same_time_rows_left"] is True and page["next_until_ns"] == tied.tied_ns - 1
    assert f"since_ns={tied.tied_ns} and until_ns={tied.tied_ns}" in page["page_note"]
    exact = binding.handler(_Context(), {"task_id": "wf-y5", "since_ns": tied.tied_ns, "until_ns": tied.tied_ns,
                                         "limit": 10})
    assert sorted(row["details"]["n"] for row in exact["records"]) == [3, 4, 5, 6, 7], "the exact-time query reads them"
    behind = binding.handler(_Context(), {"task_id": "wf-y5", "until_ns": page["next_until_ns"], "limit": 10})
    assert sorted(row["details"]["n"] for row in behind["records"]) == [0, 1, 2], "and the cursor goes on behind them"


@pytest.mark.parametrize("correlation", [
    {f"key{number}": "v" for number in range(9)}, {"request_id": "x" * 513}, {"request_id": "a\nb"},
    {"bad key": "v"}, {"request_id": ["v"]}, {"request_id": True}, {"request_id": ""}],
    ids=["nine-keys", "long-value", "control", "key", "list", "bool", "empty"])
def test_y6_a_correlation_past_its_bound_is_refused_at_the_door(tmp_path, correlation):
    binding = build_log_application_service_binding(OperationDebugLog(tmp_path / "logs"))
    with pytest.raises(ApplicationServiceError, match="correlation must have at most 8 keys"):
        binding.handler(_Context(), {"correlation": correlation})


def test_y6_a_correlation_inside_its_bound_still_searches(tmp_path):
    main = OperationDebugLog(tmp_path / "logs")
    _emit(main, "y6.row", correlation={"request_id": "r-1", "job_id": "j-1"})
    binding = build_log_application_service_binding(main)
    asked = {"request_id": "r-1", "attempt": 2, **{f"key{number}": "v" for number in range(6)}}  # 8 keys, a number.
    assert binding.handler(_Context(), {"correlation": asked})["record_count"] == 0
    assert binding.handler(_Context(), {"correlation": {"request_id": "r-1", "job_id": "j-1"}})["record_count"] == 1


def test_y7_the_extent_has_its_own_short_budget(task, monkeypatch):
    monkeypatch.setattr(li, "EXTENT_BUDGET_SECONDS", 0.0)
    result = build_log_application_service_binding(task.main, index=task.index).handler(
        _Context(), {"task_id": "wf-page", "limit": 10})
    assert "left_out" in result["searched"]["task_extent"] and not result["searched"].get("cut_by_time")
    assert result["record_count"] + result.get("held_for_next_page", 0) == 10


def test_y7_the_rows_and_the_extent_describe_the_same_moment(task, monkeypatch):
    real = LogIndex._extent

    def a_row_lands_first(read, where, args, extent):
        line = json.dumps({"event_id": "late-1", "occurred_at_ns": time.time_ns(), "event_type": "step.late",
                           "correlation": {"workflow_id": "wf-page"}}).encode()
        db = sqlite3.connect(task.index.path, timeout=5)
        try:
            file_id = db.execute("SELECT MIN(file_id) FROM files").fetchone()[0]
            cursor = db.execute("INSERT INTO rows(file_id, store, event_id, occurred_ns, event_type, record) "
                                "VALUES(?, 'main', 'late-1', ?, 'step.late', ?)",
                                (file_id, time.time_ns(), zlib.compress(line)))
            db.execute("INSERT INTO row_ids(row_id, kind, value) VALUES(?, 'workflow_id', 'wf-page')",
                       (cursor.lastrowid,))
            db.commit()
        finally:
            db.close()
        real(read, where, args, extent)
    monkeypatch.setattr(LogIndex, "_extent", staticmethod(a_row_lands_first))
    binding = build_log_application_service_binding(task.main, index=task.index)
    first = binding.handler(_Context(), {"task_id": "wf-page", "limit": 10})
    assert first["searched"]["task_extent"]["matching_rows"] == 350, "the extent saw the rows' moment"
    monkeypatch.setattr(LogIndex, "_extent", staticmethod(real))
    later = binding.handler(_Context(), {"task_id": "wf-page", "limit": 10})
    assert later["searched"]["task_extent"]["matching_rows"] == 351, "the row did land"


def test_y8_the_extent_says_the_span_it_counted(task):
    binding = build_log_application_service_binding(task.main, index=task.index)
    first = binding.handler(_Context(), {"task_id": "wf-page", "limit": 40})
    extent = first["searched"]["task_extent"]
    assert extent["matching_rows"] == 350 and extent["since_ns"] is None and extent["until_ns"] is None
    later = binding.handler(_Context(), {"task_id": "wf-page", "limit": 40, "until_ns": first["next_until_ns"]})
    extent = later["searched"]["task_extent"]
    assert extent["until_ns"] == first["next_until_ns"] and extent["matching_rows"] < 350
    assert "a page asked with until_ns counts only up to it" in extent["note"]


def test_y1b_a_live_file_with_nothing_new_does_not_count_as_read_and_the_reads_store_is_reached(tmp_path,
                                                                                                monkeypatch):
    root = tmp_path / "logs"
    for part in range(3):
        _archive(root, part, 20, part * 100)
    (root / "operations.jsonl").write_text(json.dumps({"event_id": "live-1", "occurred_at_ns": time.time_ns(),
                                                       "event_type": "live.row", "correlation": {}}) + "\n",
                                           encoding="utf-8")
    index = LogIndex(root)
    index.run_pass()
    assert "live.row" in _types_in(index), "main: complete files and a live file read to its end"
    _archive(root / "reads", 5, 20, 500)  # The read log's one unread file.
    monkeypatch.setattr(li, "PASS_BUDGET_SECONDS", 0.0)  # The budget is spent before the first file.
    index._caught_up_said = False
    index.run_pass()
    assert "part5.row" in _types_in(index), "nothing new was read in main, so the spent budget did not end the pass"
    assert not any(index._behind.values())
