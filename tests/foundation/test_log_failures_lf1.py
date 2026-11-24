"""lf1 (Step 1, Records, slice 3): the log readers answer "what failed and why" in one ask and never answer wrong.

What each test holds, every one on the index and on the scan (the same answer from both): `failed` finds every failure
whatever its outcome word or level, old rows (no stamped block) and stamped rows alike; failure_kind and failure_code
narrow them; `contains` reads a failure's code and words; event_types applies every filter it is given (never echoes
one it ignored); the failures action counts by kind, code, event type and component with the newest failure rows,
over last_minutes too, guardian rows included; and what can't be answered is refused by name. Real logs on disk, a
real index thread, rows stamped by the real writer; the expected failures come from log_failure itself.
The review round: no count from a read that was not accepted (a file or the guardian log cut by time), one cut of the
groups after the guardian's rows are added, counts below the index's floor said, allow_partial on every action, a
stamped block rebuilt from its permitted fields and kept on a too-large row, last_minutes ending now, gzipped archives
and rows of one time in several files answered alike.
"""
from __future__ import annotations

import json
import time
import types
from types import SimpleNamespace as NS

import pytest

import agent_rocko.log_application_services as las
import agent_rocko.operation_debug_log as odl
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.log_failure import FAILURE_KINDS, failure_line, failure_of
from agent_rocko.log_index import FAILURE_GROUPS, LogIndex, row_failure
from agent_rocko.operation_debug_log import OperationDebugLog, task_ids

STAMPED = {"kind": "network", "code": "connection_reset", "words": "the connection was reset", "facts": {}}


class _Context:
    def __init__(self, deadline_ns=None, tool_result_bytes=None):
        if deadline_ns is not None:
            self.deadline_monotonic_ns = deadline_ns
        if tool_result_bytes is not None:
            self.tool_result_bytes = tool_result_bytes

    def cancelled(self):
        return False

    def deadline_expired(self):
        return False


def _emit(log, event_type, outcome, level="INFO", component="t", **details):
    return log.emit(level=level, event_type=event_type, component=component, message="a row", outcome=outcome,
                    details=details)


def _raw(log, base, **fields):
    """A row as another writer left it (a stamped block, an older time), appended to the live file."""
    row = {**base, "event_id": "log-" + fields.pop("tag").ljust(32, "0"), "details": {}, **fields}
    if "failure" not in fields:  # A stamp on the row it was copied from is not this row's.
        row.pop("failure", None)
    with open(log.path, "a", encoding="utf-8") as file:
        file.write(json.dumps(row) + "\n")


def _start(main):
    index = LogIndex(main.log_root)
    main.add_record_sink(index.wake)
    index.start()
    deadline = time.monotonic() + 10
    while not index.status().get("caught_up") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert index.catch_up(10)
    return index


def _guardian_file(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path):
    main = OperationDebugLog(tmp_path / "logs")
    _emit(main, "model_call.ended", "succeeded", component="model")
    _emit(main, "tool.refused", "rejected", "WARNING", "tools", error_code="approval.missing")
    _emit(main, "cli_job.run_ended", "completed", "ERROR", "cli",
          exception={"type": "TimeoutError", "message": "the call ran past its limit"})
    _emit(main, "endpoint.checked", "refused", component="endpoints", reason="http_429", http_status=429,
          error_message="rate limited by the provider")
    _emit(main, "chat.turn", "cancelled", component="chat")
    _emit(main, "resource.pressure", "degraded", "WARNING", "resources")
    with task_ids(workflow_id="wf-9"):
        base = _emit(main, "workflow.step_failed", "failed", "ERROR", "harness", failure_code="review.blocked")
    _raw(main, base, tag="aa", event_type="native_cli.response_error", outcome=None, level="INFO", component="cli",
         correlation={}, failure=STAMPED, occurred_at_ns=time.time_ns())
    _raw(main, base, tag="bb", event_type="comfy.job_ended", outcome="failed", component="comfy", correlation={},
         details={"error_code": "comfy.oom"}, occurred_at_ns=time.time_ns() - 2 * 3600 * 10**9)
    now = time.time_ns()
    guardian = _guardian_file(tmp_path / "guardian" / "operations.jsonl", [
        {"observed_at_ns": now - 2 * 10**9, "event_type": "guardian.runtime.started", "outcome": "started"},
        {"observed_at_ns": now - 10**9, "event_type": "guardian.runtime.exited", "outcome": "failed",
         "details": {"exit_code": 3}}])
    index = _start(main)
    yield NS(main=main, index=index, guardian=guardian)
    index.stop()


@pytest.fixture
def made(tmp_path):
    """Another small world: `fill(log)` writes its rows; the guardian's rows as given."""
    started = []

    def make(name, fill, guardian_rows=(), **log_options):
        main = OperationDebugLog(tmp_path / name / "logs", **log_options)
        fill(main)
        assert main.settle(10)
        guardian = _guardian_file(tmp_path / name / "guardian" / "operations.jsonl", guardian_rows)
        started.append(_start(main))
        return NS(main=main, index=started[-1], guardian=guardian)
    yield make
    for index in started:
        index.stop()


def _read(world, payload, *, index=True, context=None):
    return build_log_application_service_binding(world.main, index=world.index if index else None,
                                                 guardian_log_of=lambda: world.guardian).handler(
        context or _Context(), payload)


def _both(world, payload, context=None):
    """The index's answer and the scan's, with what each searched taken out (it says index or scan)."""
    fast, slow = _read(world, payload, context=context), _read(world, payload, index=False, context=context)
    assert fast["searched"]["source"] == "index" and slow["searched"]["source"] == "scan", fast["searched"]
    asked = [dict(result["searched"]["asked"]) for result in (fast, slow)]
    if "last_minutes" in asked[0]:  # Two calls a moment apart: each call's own now, minus the minutes.
        for key in ("since_ns", "until_ns"):
            assert 0 <= asked[1].pop(key) - asked[0].pop(key) < 60 * 10**9
    assert asked[0] == asked[1]
    for result in (fast, slow):
        result.pop("searched")
    assert fast == slow
    return fast


def _keys(result):
    return sorted((row["event_type"], row["occurred_at_ns"]) for row in result["records"])


def _all(world):
    return _read(world, {"limit": 1000})["records"]


def _failures_of(world):
    return [row for row in _all(world) if row_failure(row)]


def test_failed_true_finds_every_failure_whatever_its_word_with_its_block_on_both_paths(world):
    rows = _all(world)
    expected = sorted((row["event_type"], row["occurred_at_ns"]) for row in rows if row_failure(row))
    assert len(expected) >= 5  # rejected, ERROR+completed, refused, failed, stamped (no outcome), old: as the rules say.
    found = _both(world, {"failed": True, "limit": 1000})
    assert _keys(found) == expected
    assert all(row["failure"]["kind"] in FAILURE_KINDS and row["failure"]["code"] for row in found["records"])
    others = _both(world, {"failed": False, "limit": 1000})
    assert {row["event_type"] for row in others["records"]} == {row["event_type"] for row in rows
                                                               if not row_failure(row)}
    assert {"model_call.ended", "resource.pressure"} <= {row["event_type"] for row in others["records"]}
    assert all("failure" not in row for row in others["records"])
    stamped, = [row for row in found["records"] if row["event_type"] == "native_cli.response_error"]
    # The writer's block wins over a derived one; STEP1-D (D5) adds its ready line, made from that block.
    assert stamped["failure"] == {**STAMPED, "line": failure_line(STAMPED)}


def test_the_real_writers_stamp_is_what_the_reader_answers(world):
    """Rows stamped by the real writer: the stamp is failure_of's answer for the row, and the reader answers it."""
    rows = [json.loads(line) for line in world.main.path.read_text(encoding="utf-8").splitlines()]
    raw = {"log-" + tag.ljust(32, "0") for tag in ("aa", "bb")}
    written = [row for row in rows if row["event_id"] not in raw]
    assert sum("failure" in row for row in written) >= 4
    for row in written:
        derived = failure_of({key: value for key, value in row.items() if key != "failure"})
        assert row.get("failure") == derived, row["event_type"]
        assert row_failure(row) == derived


def test_failure_kind_code_and_words_narrow_the_same_rows_on_both_paths(world):
    rows = _failures_of(world)
    for kind in sorted({row_failure(row)["kind"] for row in rows}):
        assert _keys(_both(world, {"failure_kind": kind, "limit": 1000})) == sorted(
            (row["event_type"], row["occurred_at_ns"]) for row in rows if row_failure(row)["kind"] == kind)
    assert [row["event_type"] for row in _both(world, {"failure_kind": "network"})["records"]] == [
        "native_cli.response_error"]
    assert [row["event_type"] for row in _both(world, {"failure_code": "approval.missing"})["records"]] == [
        "tool.refused"]
    # contains reads the failure's words and code, not only the message ("a row" on every row here).
    assert [row["event_type"] for row in _both(world, {"contains": "Rate Limited"})["records"]] == ["endpoint.checked"]
    assert [row["event_type"] for row in _both(world, {"contains": "connection_reset"})["records"]] == [
        "native_cli.response_error"]


def test_event_types_applies_every_filter_it_is_given_on_both_paths(world):
    def counted(payload):
        return {row["event_type"]: row["count"] for row in _both(world, {"action": "event_types", **payload})[
            "event_types"]}
    assert counted({"outcome": "rejected"}) == {"tool.refused": 1}
    assert counted({"level": "WARNING"}) == {"tool.refused": 1, "resource.pressure": 1}
    assert counted({"component": "chat"}) == {"chat.turn": 1}
    assert counted({"contains": "rate limited"}) == {"endpoint.checked": 1}
    assert counted({"task_id": "wf-9"}) == {"workflow.step_failed": 1}
    assert counted({"event_type": "chat.turn"}) == {"chat.turn": 1}
    assert sum(counted({"failed": True}).values()) == len(_failures_of(world))
    # The guardian's rows meet the same filters (it is scanned on both paths).
    guardian = _both(world, {"action": "event_types", "stores": ["main", "guardian"], "outcome": "started"})
    assert {row["event_type"]: row["count"] for row in guardian["event_types"]} == {"guardian.runtime.started": 1}


def test_the_failures_action_counts_and_shows_the_newest_with_reasons_on_both_paths(world):
    failures = len(_failures_of(world))
    result = _both(world, {"action": "failures"})
    counts = result["failures"]
    assert counts["total"] == failures
    for name in ("by_kind", "by_code", "by_event_type", "by_component"):
        assert sum(counts[name].values()) == failures and counts["more_" + name] is False
    assert counts["by_component"]["cli"] == 2 and counts["by_code"]["approval.missing"] == 1
    assert set(counts["by_kind"]) <= set(FAILURE_KINDS)
    assert len(result["records"]) == failures and all(row["failure"] for row in result["records"])
    assert result["records"][0]["event_type"] == "comfy.job_ended"  # Oldest first; the old row is the oldest.
    hour = _both(world, {"action": "failures", "last_minutes": 60})
    assert hour["failures"]["total"] == failures - 1 and "comfy.job_ended" not in hour["failures"]["by_event_type"]
    newest = _both(world, {"action": "failures", "limit": 2})
    assert newest["failures"]["total"] == failures and len(newest["records"]) == 2 and newest["has_more"] is True
    assert _read(world, {"action": "failures", "limit": 2})["searched"]["cut_by_limit"] is True
    with_guardian = _both(world, {"action": "failures", "stores": ["main", "guardian"]})
    assert with_guardian["failures"]["total"] == failures + 1
    assert with_guardian["failures"]["by_component"]["guardian"] == 1
    exited, = [row for row in with_guardian["records"] if row["event_type"] == "guardian.runtime.exited"]
    assert exited["failure"]["facts"].get("returncode") == 3


def _clock(monkeypatch):
    clock = [0]
    monkeypatch.setattr(las, "time", types.SimpleNamespace(monotonic_ns=lambda: clock[0], time_ns=time.time_ns))
    return clock


def test_a_log_file_cut_by_time_is_left_out_of_the_counts(made, monkeypatch):
    """Fix 1: the time runs out inside the second file read (a gzipped archive): its rows already counted are
    dropped with it, as tail() drops them; only the file read whole counts. Failures and event types alike."""
    world = made("cut", lambda log: [_emit(log, "job.failed", "failed", component="c", pad="x" * 20)
                                     for _ in range(900)], max_file_bytes=100_000)
    archives = sorted(world.main.log_root.glob("operations.*.jsonl.gz"))
    assert archives, "rotated, gzipped files"
    active = len(world.main.path.read_text(encoding="utf-8").splitlines())
    clock = _clock(monkeypatch)
    for action, tally_class in (("failures", las._FailureTally), ("event_types", las._TypeTally)):
        added, real_add = [0], tally_class.add

        def add(self, record, real_add=real_add, added=added):
            added[0] += 1
            if added[0] == active + 5:  # Inside the next file: tail() looks at the clock again at its line 128.
                clock[0] = 10**15
            real_add(self, record)
        monkeypatch.setattr(tally_class, "add", add)
        clock[0] = 0
        result = _read(world, {"action": action, "allow_partial": True}, index=False,
                       context=_Context(deadline_ns=10**12))
        counted = (result["failures"]["total"] if action == "failures"
                   else sum(row["count"] for row in result["event_types"]))
        assert added[0] > active + 5 and counted == active, (action, counted, active)
        assert result["searched"]["cut_by_time"] is True and result["state"] == "partial"


def test_a_guardian_read_cut_by_time_is_not_counted_on_either_path(made, monkeypatch):
    """Fix 1: the guardian's rows counted before its read was cut are not in the total, the groups or the rows."""
    now = time.time_ns()
    world = made("guard", lambda log: [_emit(log, "job.failed", "failed") for _ in range(3)], [
        {"observed_at_ns": now - n, "event_type": "guardian.runtime.exited", "outcome": "failed"}
        for n in range(300, 0, -1)])
    clock = _clock(monkeypatch)
    world.guardian, path = None, world.guardian

    def guardian_path():
        clock[0] = 10**15  # The time runs out as the guardian's file is read (after the main log's answer).
        return path
    for use_index in (True, False):
        clock[0] = 0
        result = build_log_application_service_binding(
            world.main, index=world.index if use_index else None, guardian_log_of=guardian_path).handler(
            _Context(deadline_ns=10**12), {"action": "failures", "stores": ["main", "guardian"], "allow_partial": True})
        assert result["failures"]["total"] == 3 and "guardian" not in result["failures"]["by_component"]
        assert result["lower_bound"] is True  # cut1 (K2): a guardian cut is a cut: the main log's counts, at least.
        assert all(row["component"] != "guardian" for row in result["records"])
        assert result["searched"]["not_searched"]["guardian"].startswith("the request's time ran out")


def test_the_groups_are_cut_once_after_the_guardian_rows_and_fit_the_tool(made):
    """Fix 2: 45 codes in the main log, the last ranked 45th; three guardian rows carry it too: it is counted 4 and
    leads, on both paths. Fix 7: a small tool limit leaves the least counted names out and fits."""
    def fill(log):
        for number in range(45):
            for _ in range(2 if number < 40 else 1):
                _emit(log, "job.failed", "failed", error_code=f"c{number:02d}")
    now = time.time_ns()
    world = made("groups", fill, [{"observed_at_ns": now - n, "event_type": "guardian.runtime.exited",
                                   "outcome": "failed", "details": {"error_code": "c44"}} for n in (3, 2, 1)])
    result = _both(world, {"action": "failures", "stores": ["main", "guardian"], "limit": 5})
    by_code = result["failures"]["by_code"]
    assert list(by_code)[0] == "c44" and by_code["c44"] == 4
    assert len(by_code) == FAILURE_GROUPS and result["failures"]["more_by_code"] is True
    small = _read(world, {"action": "failures", "stores": ["main", "guardian"]}, context=_Context(tool_result_bytes=3000))
    assert las._size(small) <= 3000 - las.TOOL_ENVELOPE_BYTES and small["failures"]["more_by_code"] is True
    assert small["failures"]["total"] == 88 and small["failures"]["by_code"]["c44"] == 4


def test_counts_below_the_index_floor_say_so(world, monkeypatch):
    """Fix 3: with no since_ns, counts from an index whose floor is above the oldest log rows name it."""
    rows = [json.loads(line) for line in world.main.path.read_text(encoding="utf-8").splitlines()]
    floor = sorted(row["occurred_at_ns"] for row in rows)[2]
    real_span = world.index.span
    monkeypatch.setattr(world.index, "span", lambda stores, budget=None: {
        store: {**value, "floor_ns": floor if store == "main" else 0}
        for store, value in real_span(stores, budget).items()})
    for action in ("failures", "event_types"):
        result = _read(world, {"action": action})
        assert result["searched"]["source"] == "index"
        assert "were not searched" in result["searched"]["stores"]["main"]["note"]


def test_allow_partial_gives_state_on_every_action(world):
    """Fix 4: failures and event_types answer state and skipped_records as records does."""
    for action in ("failures", "event_types"):
        result = _both(world, {"action": action, "allow_partial": True})
        assert result["state"] == "available" and result["skipped_records"] == 0
    with open(world.main.path, "a", encoding="utf-8") as file:
        file.write("not json\n")
    for action in ("failures", "event_types"):
        result = _read(world, {"action": action, "allow_partial": True}, index=False)
        assert result["state"] == "partial" and result["skipped_records"] == 1


def test_a_stamped_block_is_rebuilt_kept_on_a_stub_and_last_minutes_ends_now(made):
    """Fix 5: only the permitted fields of a stamp, bounded; no stamp on a row that is no failure; a row too large for
    the tool keeps its reason. Fix 6: last_minutes ends now: a row stamped an hour ahead is not in the last hour."""
    def fill(log):
        base = _emit(log, "model_call.ended", "succeeded")
        _raw(log, base, tag="cc", event_type="native_cli.response_error", outcome=None, failure={
            "kind": "network", "code": "conn.reset", "words": "w" * 1000, "extra": "not passed on",
            "facts": {"http_status": 503, "returncode": "x", "secret": "s"}})
        _raw(log, base, tag="dd", event_type="x.done", failure={"kind": "weather", "code": "x", "words": "no"})
        _raw(log, base, tag="ee", event_type="job.failed", outcome="failed", occurred_at_ns=time.time_ns() + 3600 * 10**9)
        _emit(log, "job.failed", "failed", component="big", pad="p" * 6000)
    world = made("stamp", fill)
    every = {row["event_type"]: row for row in _both(world, {"limit": 100})["records"]}
    block = {"kind": "network", "code": "conn.reset", "words": "w" * 400 + "...", "facts": {"http_status": 503}}
    assert every["native_cli.response_error"]["failure"] == {**block, "line": failure_line(block)}  # STEP1-D (D5)
    assert "failure" not in every["x.done"] and "failure" not in every["model_call.ended"]
    fitted = _read(world, {"failed": True}, context=_Context(tool_result_bytes=4096))
    stub, = [row for row in fitted["records"] if row.get("row_too_large")]
    assert stub["failure"]["kind"] and stub["failure"]["code"]
    hour = _both(world, {"action": "failures", "last_minutes": 60})
    assert hour["failures"]["total"] == 2  # The stamped one and the big one; the row an hour ahead is not in it.
    assert "until_ns" in _read(world, {"last_minutes": 60})["searched"]["asked"]


def test_gzipped_archives_and_rows_of_one_time_answer_alike(made, monkeypatch):
    """Rows of one time in the active file and in gzipped archives: the same rows in the same order on both paths."""
    when = time.time_ns() - 10**9
    monkeypatch.setattr(odl, "time", types.SimpleNamespace(
        **{**{name: getattr(time, name) for name in dir(time) if not name.startswith("_")}, "time_ns": lambda: when}))
    world = made("same", lambda log: [_emit(log, "job.failed", "failed", component=f"c{number % 3}",
                                            error_code=f"e{number % 5}", pad="x" * 20) for number in range(500)],
                 max_file_bytes=40_000, max_record_bytes=4_000)
    assert world.main.settle(10) and list(world.main.log_root.glob("operations.*.jsonl.gz"))
    for payload in ({"action": "failures", "limit": 7}, {"failed": True, "limit": 7}, {"action": "event_types"}):
        _both(world, payload)


@pytest.mark.parametrize("payload, words", [
    ({"action": "failures", "failed": False}, "failures only"),
    ({"last_minutes": 5, "since_ns": 1}, "not both"),
    ({"action": "event_types", "task_id": "wf-9", "include": ["artifacts"]}, "action records only"),
    ({"failure_kind": "weather"}, "failure_kind must be one of"),
    ({"failed": "yes"}, "failed must be true or false"),
    ({"last_minutes": 0}, "last_minutes must be between"),
])
def test_what_cant_be_answered_is_refused_by_name(world, payload, words):
    with pytest.raises(ApplicationServiceError) as caught:
        _read(world, payload)
    assert words in str(caught.value)
