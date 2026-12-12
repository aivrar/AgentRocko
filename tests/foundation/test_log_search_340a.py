"""Source340a (baby step 6, build 2): searching AR's logs through logs.read.

What each test holds: every filter gives the same answer from the index and from the scan; a task ID of any kind finds
its whole task; event_types lists what is there; every answer says what was searched (stores searched and not,
time covered, index or scan, cut by the limit), so zero rows is told apart from "not searched"; a missing or behind
index falls back to the scan; other stores are read by the task's keys with typed fields only; and no protected
field (a prompt, a key, a message from the event store) is reachable through any search path. Real logs on disk, a
real index thread, a real event store and a real SQLite artifact table; stand-ins only for the request context.
"""
from __future__ import annotations

import json
import sqlite3
import time
from types import SimpleNamespace as NS

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.log_application_services import (ON_DEMAND_FIELDS, _journal_operation,
                                                  build_log_application_service_binding)
from agent_rocko.log_index import LogIndex
from agent_rocko.operation_debug_log import OperationDebugLog, link_ids, task_ids

SECRET = "the secret words of a prompt"


class _Context:
    def cancelled(self):
        return False

    def deadline_expired(self):
        return False


def _first_catch_up(index, timeout=10):
    """Source342a (fix Y3): until its first catch-up, catch_up() answers at once; wait for that one first."""
    deadline = time.monotonic() + timeout
    while not index.status().get("caught_up") and time.monotonic() < deadline:
        time.sleep(0.02)
    return index.catch_up(timeout)


def _emit(log, event_type, message="a row", **values):
    return log.emit(level=values.pop("level", "INFO"), event_type=event_type, component=values.pop("component", "t"),
                    message=message, **values)


@pytest.fixture
def world(tmp_path):
    main = OperationDebugLog(tmp_path / "logs")
    reads = OperationDebugLog(tmp_path / "logs" / "reads")
    with task_ids(operation_id="op-chat", invocation_id="call-1"):
        _emit(main, "tool.called", "start the change", component="harness.start-change")
    link_ids(main, link="workflow_started_by_tool_call", component="harness.start-change",
             ids={"operation_id": "op-chat"}, parent={"invocation_id": "call-1"}, child={"workflow_id": "wf-1"})
    with task_ids(workflow_id="wf-1", operation_id="op-round-0", job_id="job-7"):
        _emit(main, "cli_job.run_started", "a job started", component="harness.cli-job")
        _emit(main, "cli_job.run_ended", "a job failed with code 2", component="harness.cli-job", level="ERROR",
              outcome="failed", details={"prompt": SECRET, "api_key": "sk-abcdefghijklmnopqrstuvwx"})
    _emit(main, "model_call.ended", "another task", correlation={"workflow_id": "wf-other"})
    _emit(reads, "ui.request.completed", "a page read", component="ui.first_party_session")
    index = LogIndex(main.log_root)
    main.add_record_sink(index.wake)
    reads.add_record_sink(index.wake)
    index.start()
    assert _first_catch_up(index)
    yield NS(main=main, reads=reads, index=index, root=tmp_path)
    index.stop()


def _read(world, payload, *, index=True, **stores):
    binding = build_log_application_service_binding(world.main, read_log=world.reads,
                                                    index=world.index if index else None, **stores)
    return binding.handler(_Context(), payload)


def _types(result):
    return [row["event_type"] for row in result["records"]]


@pytest.mark.parametrize("payload,expected", [
    ({"task_id": "call-1"}, ["tool.called", "ids.linked", "cli_job.run_started", "cli_job.run_ended"]),
    ({"task_id": "job-7"}, ["tool.called", "ids.linked", "cli_job.run_started", "cli_job.run_ended"]),
    ({"contains": "JOB FAILED"}, ["cli_job.run_ended"]),
    ({"level": "error"}, ["cli_job.run_ended"]),
    ({"component": "harness.cli-job"}, ["cli_job.run_started", "cli_job.run_ended"]),
    ({"outcome": "failed"}, ["cli_job.run_ended"]),
    ({"event_type_prefix": "cli_job."}, ["cli_job.run_started", "cli_job.run_ended"]),
    ({"event_type": "model_call.ended"}, ["model_call.ended"]),
    ({"stores": ["reads"]}, ["ui.request.completed"]),
], ids=["task_from_a_tool_call", "task_from_a_job", "contains", "level", "component", "outcome", "prefix",
        "exact_type", "read_log"])
@pytest.mark.parametrize("use_index", [True, False], ids=["index", "scan"])
def test_each_filter_gives_the_same_rows_from_the_index_and_the_scan(world, payload, expected, use_index):
    if not use_index and "task_id" in payload:
        pytest.skip("without an index a task ID is searched alone (its own test)")
    result = _read(world, payload, index=use_index)
    assert _types(result) == expected
    assert result["searched"]["source"] == ("index" if use_index else "scan")


def test_a_time_span_is_kept_and_said(world):
    rows = [json.loads(line) for line in world.main.path.read_text(encoding="utf-8").splitlines()]
    since, until = rows[2]["occurred_at_ns"], rows[3]["occurred_at_ns"]
    for use_index in (True, False):
        result = _read(world, {"since_ns": since, "until_ns": until}, index=use_index)
        assert _types(result) == ["cli_job.run_started", "cli_job.run_ended"]
        covered = result["searched"]["stores"]["main"]
        assert covered["searched"] is True and covered["covered_from_ns"] is not None


def test_zero_rows_is_told_apart_from_not_searched(world):
    result = _read(world, {"event_type": "ui.request.completed"})
    assert result["records"] == []
    assert result["searched"]["stores"]["main"]["searched"] is True
    assert result["searched"]["not_searched"] == {"reads": "not asked (add it to stores)"}
    plain = build_log_application_service_binding(world.main).handler(_Context(), {"stores": ["main", "reads"]})
    assert plain["searched"]["not_searched"]["reads"] == "this AR has no such log"
    assert plain["searched"]["index"]["state"] == "off" and plain["searched"]["source"] == "scan"


def test_rows_cut_by_the_limit_are_said(world):
    for use_index in (True, False):
        result = _read(world, {"limit": 2}, index=use_index)
        assert len(result["records"]) == 2 and result["searched"]["cut_by_limit"] is True and result["has_more"]


def test_event_types_lists_what_is_there_with_counts(world):
    for use_index in (True, False):
        result = _read(world, {"action": "event_types", "event_type_prefix": "cli_job."}, index=use_index)
        assert [(row["event_type"], row["count"]) for row in result["event_types"]] == [
            ("cli_job.run_ended", 1), ("cli_job.run_started", 1)]
        assert result["searched"]["source"] == ("index" if use_index else "scan")


def test_a_behind_or_missing_index_falls_back_to_the_scan_and_says_so(world, monkeypatch):
    import threading
    entered, gate, real = threading.Event(), threading.Event(), world.index.run_pass

    def held(*args, **kwargs):  # idx2 (R7): the pass thread waits here, so no running pass can overtake what is set below.
        entered.set()
        gate.wait(30)
        return real(*args, **kwargs)
    monkeypatch.setattr(world.index, "run_pass", held)
    world.index.wake()
    try:
        assert entered.wait(10)
        monkeypatch.setattr(world.index, "catch_up", lambda timeout=2.0: False)
        world.index._behind = {"main": 1}  # idx2: rows left unread at the last pass (a recent pass alone serves).
        result = _read(world, {"event_type_prefix": "cli_job."})
    finally:
        gate.set()
    assert result["searched"]["index"]["state"] == "behind" and result["searched"]["source"] == "scan"
    assert result["searched"]["index"]["reason"] == "unread_at_last_pass"
    assert _types(result) == ["cli_job.run_started", "cli_job.run_ended"]
    world.index.stop()
    result = _read(world, {"event_type_prefix": "cli_job."})
    assert result["searched"]["index"]["state"] == "not_running" and result["searched"]["source"] == "scan"


def test_without_an_index_a_task_id_is_searched_alone_and_said(world):
    result = _read(world, {"task_id": "job-7"}, index=False)
    assert _types(result) == ["cli_job.run_started", "cli_job.run_ended"]
    assert result["searched"]["task_ids"]["searched_for"] == 1
    assert "alone" in result["searched"]["task_ids"]["via"]


def test_a_delivery_root_ties_sibling_workflows(world):
    _emit(world.main, "round.started", "the sibling's round", correlation={"workflow_id": "wf-2"})
    assert world.index.catch_up(10)
    asked = []

    def ties(workflow_id):
        asked.append(workflow_id)
        return [("workflow_id", "wf-2")] if workflow_id == "wf-1" else []
    result = _read(world, {"task_id": "call-1"}, delivery_ties=ties)
    assert "round.started" in _types(result) and "wf-1" in asked


def test_include_needs_a_task_id(world):
    with pytest.raises(ApplicationServiceError, match="task_id"):
        _read(world, {"include": ["cli_jobs"]})


# --- Other stores, by the task's keys, typed fields only ----------------------------------------------------------------

@pytest.fixture
def stores(tmp_path):
    from agent_rocko.contract_spine import SessionIdentity
    from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, operation_stream_id
    session = SessionIdentity(1, "agent_rocko", "build-1", "instance-1", "session-1")
    store = HarnessEventStore(tmp_path / "harness.sqlite3")
    operation = _journal_operation("wf-1")
    store.append_command(command_id="c1", command={"kind": "test"}, stream_id=operation_stream_id(session, operation),
                         stream_kind="operation", session=session, operation_id=operation, correlation_id="c1",
                         events=(HarnessEventSpec("workflow.step.failed", {
                             "workload_id": "edit", "code": "cli_job_failed", "returncode": 2, "seconds": 1.5,
                             "message": SECRET, "prompt": SECRET, "status": "has spaces so it is withheld"}),))
    jobs = tmp_path / "state" / "cli-jobs"
    area = jobs / "a" / "b"
    area.mkdir(parents=True)
    (area / "state.json").write_text(json.dumps({"copy": None, "runs": [
        {"run": 1, "provider": "codex", "ok": False, "code": "cli_job_failed", "workflow": "wf-1",
         "handoff": SECRET, "patch": "/private/path"},
        {"run": 2, "provider": "claude", "ok": True, "workflow": "wf-other"}]}), encoding="utf-8")
    database = tmp_path / "artifact-manifests.sqlite3"
    db = sqlite3.connect(database)
    db.execute("CREATE TABLE product_artifact_references(reference_id TEXT, artifact_id TEXT, owner_kind TEXT, "
               "owner_id TEXT, purpose TEXT, created_at_ns INTEGER, retain_until_ns INTEGER)")
    db.execute("INSERT INTO product_artifact_references VALUES('r1', 'sha256:" + "a" * 64 + "', 'job', 'job-7', "
               "'output', 5, NULL)")
    db.commit()
    db.close()
    return {"event_store_of": lambda: store, "jobs_root_of": lambda: jobs, "artifacts_database_of": lambda: database}


def test_other_stores_give_the_task_s_typed_fields_only(world, stores):
    result = _read(world, {"task_id": "job-7", "include": ["event_store", "cli_jobs", "artifacts"]}, **stores)
    other = result["other_stores"]
    event, = other["event_store"]["rows"]
    assert event["event_type"] == "workflow.step.failed" and event["code"] == "cli_job_failed"
    assert event["returncode"] == 2 and "status" not in event and other["event_store"]["fields_withheld"] >= 3
    run, = other["cli_jobs"]["rows"]
    assert run["run"] == 1 and run["code"] == "cli_job_failed" and "handoff" not in run and "patch" not in run
    reference, = other["artifacts"]["rows"]
    assert reference["owner_id"] == "job-7" and set(reference) <= set(ON_DEMAND_FIELDS["artifacts"]["reference"])


def test_a_store_that_can_t_be_read_never_hides_the_rest(world, stores):
    stores["event_store_of"] = lambda: (_ for _ in ()).throw(RuntimeError("down"))
    result = _read(world, {"task_id": "job-7", "include": ["event_store", "cli_jobs"]}, **stores)
    assert result["other_stores"]["event_store"] == {"searched": False, "reason": "could not be read: RuntimeError"}
    assert result["other_stores"]["cli_jobs"]["rows"] and result["records"]


def test_no_protected_field_is_reachable_through_any_search_path(world, stores):
    """The rows (sanitized when written), from the index and from the scan, each action, and every other store."""
    payloads = [{"task_id": "job-7", "include": ["event_store", "cli_jobs", "artifacts"]},
                {"contains": "failed"}, {"action": "event_types"}, {"stores": ["main", "reads"], "limit": 1000}]
    for use_index in (True, False):
        for payload in payloads:
            text = json.dumps(_read(world, payload, index=use_index, **stores))
            assert SECRET not in text and "sk-abcdefghijklmnopqrstuvwx" not in text, payload
    db = sqlite3.connect(world.index.path)
    try:
        assert not [row for row in db.execute("SELECT message_folded FROM rows")
                    if SECRET.casefold() in (row[0] or "")]
    finally:
        db.close()


def test_the_allowlists_are_written_in_one_place_and_name_no_content_field():
    from agent_rocko.operation_debug_log import _PROTECTED_CONTENT_KEYS, is_sensitive_log_key
    for store, groups in ON_DEMAND_FIELDS.items():
        for group, fields in groups.items():
            for field in fields:
                assert field not in _PROTECTED_CONTENT_KEYS and not is_sensitive_log_key(field), (store, field)
                assert field not in {"message", "prompt", "content", "payload", "handoff", "text"}, (store, field)


def test_the_model_is_told_the_parameters_the_row_fields_and_the_list_action():
    from agent_rocko import mediated_application_services as mas
    for hint in (mas._LOGS_HINT_BEFORE_72, mas._LOGS_HINT_FROM_72):  # tool1 (U1): below discovery 72, and from it.
        for word in ("task_id", "since_ns", "until_ns", "contains", "level", "component", "outcome",
                     "event_type_prefix", "event_types", "stores", "include", "correlation", "details", "searched",
                     "cut_by_limit", "cut_by_time"):
            assert word in hint, word


# --- Fix round (R8, R10-R13) --------------------------------------------------------------------------------------------

@pytest.fixture
def many(tmp_path):
    """Rows for the parity questions: non-ASCII words, two stores, several rotated files, IDs of several kinds."""
    main = OperationDebugLog(tmp_path / "logs", max_file_bytes=3000, max_record_bytes=1500)
    reads = OperationDebugLog(tmp_path / "logs" / "reads")
    words = ["Die Straße ist lang", "STRASSE gesperrt", "ein ﬁle (ligature)", "plain words", "İstanbul call",
             "a job FAILED", "nothing here"]
    for number in range(40):
        with task_ids(workflow_id="wf-" + str(number % 3), job_id="job-" + str(number % 5)):
            _emit(main, ("cli_job." if number % 2 else "model_call.") + str(number % 4), words[number % len(words)],
                  level=("ERROR" if number % 7 == 0 else "INFO"), component="c" + str(number % 3),
                  outcome=("failed" if number % 6 == 0 else "completed"), details={"pad": "x" * 200})
        if number % 4 == 0:
            _emit(reads, "ui.request.completed", words[number % len(words)], component="ui")
    assert main.settle(10)
    assert list(main.log_root.glob("operations.*.jsonl.gz")), "several rotated files"
    index = LogIndex(main.log_root)
    index.start()
    assert _first_catch_up(index)
    yield NS(main=main, reads=reads, index=index)
    index.stop()


PARITY = [
    {}, {"limit": 7}, {"contains": "strasse"}, {"contains": "STRASSE", "limit": 2}, {"contains": "file"},
    {"contains": "İSTANBUL"}, {"contains": "İstanbul"}, {"level": "ERROR"}, {"component": "c1"},
    {"outcome": "failed"}, {"event_type_prefix": "cli_job."}, {"event_type": "model_call.2"},
    {"correlation": {"workflow_id": "wf-1"}}, {"correlation": {"workflow_id": "wf-1", "job_id": "job-2"}},
    {"stores": ["main", "reads"], "contains": "strasse"}, {"stores": ["reads"]},
    {"contains": "job", "level": "INFO", "limit": 3},
]


@pytest.mark.parametrize("payload", PARITY, ids=[json.dumps(item, ensure_ascii=True) for item in PARITY])
def test_the_index_and_the_scan_give_identical_rows_in_identical_order(many, payload):
    """R10: each filter, non-ASCII words (full casefolding: Straße = STRASSE, the ﬁ ligature, dotted İ) and limits that
    cut; the same questions to the index and to the scan."""
    binding = lambda index: build_log_application_service_binding(  # noqa: E731
        many.main, read_log=many.reads, index=index)
    from_index = binding(many.index).handler(_Context(), dict(payload))
    from_scan = binding(None).handler(_Context(), dict(payload))
    assert from_index["searched"]["source"] == "index" and from_scan["searched"]["source"] == "scan"
    assert [row["event_id"] for row in from_index["records"]] == [row["event_id"] for row in from_scan["records"]]
    assert from_index["records"], "the question finds something"
    assert from_index["has_more"] == from_scan["has_more"]


def test_a_rotated_file_s_last_line_without_a_newline_is_read_as_tail_reads_it(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    line = lambda n: json.dumps({"schema_version": "1.0.0", "event_id": "e" + str(n),  # noqa: E731
                                 "occurred_at_ns": time.time_ns() + n, "event_type": "row." + str(n), "level": "INFO",
                                 "component": "t", "message": "m", "correlation": {}, "details": {}})
    (root / "operations.20260101T000000000000Z.0000abcd.jsonl.pending").write_text(
        line(1) + "\n" + line(2), encoding="utf-8")  # No newline after the last line.
    log = OperationDebugLog(root)
    index = LogIndex(root)
    index.run_pass()
    scanned = [row["event_id"] for row in log.tail(limit=10)]
    indexed = [row["event_id"] for row in index.search(stores=["main"], since_ns=None, until_ns=None, limit=10)[0]]
    assert scanned == indexed == ["e1", "e2"]


def test_an_index_error_after_the_readiness_check_is_answered_by_the_scan_in_the_same_call(world, monkeypatch):
    def broken(**_kwargs):
        raise sqlite3.OperationalError("database disk image is malformed")
    monkeypatch.setattr(world.index, "search", broken)
    result = _read(world, {"event_type_prefix": "cli_job."})
    assert result["searched"]["source"] == "scan" and result["searched"]["index"]["state"] == "error"
    assert _types(result) == ["cli_job.run_started", "cli_job.run_ended"]


def test_an_index_question_out_of_time_says_cut_by_time_with_what_it_has(world, monkeypatch):
    from agent_rocko import log_index
    monkeypatch.setattr(log_index, "QUERY_BUDGET_SECONDS", -1.0)
    monkeypatch.setattr(world.index, "span", lambda stores, budget=None: {store: {"from_ns": None, "to_ns": None, "floor_ns": 0,
                                                                     "logs_from_ns": None} for store in stores})
    result = _read(world, {})  # Fix Z1 (Source345a): out of time with nothing found, the scan answers.
    assert result["searched"]["source"] == "scan" and result["searched"]["index"]["ran_out"] == "rows"
    assert result["searched"]["index"]["state"] == "error" and not result["searched"].get("cut_by_time")
    listed = _read(world, {"action": "event_types"})  # Out of time in the index: the scan answers.
    assert listed["searched"]["source"] == "scan" and listed["searched"]["index"]["state"] == "error"


class _LateContext(_Context):
    """The request's deadline has come (its own check is a stand-in that says not yet, so the scan's stop is what
    is tested)."""

    def __init__(self):
        self.deadline_monotonic_ns = time.monotonic_ns()


def test_a_scan_out_of_time_answers_with_what_it_read_or_keeps_the_408_with_the_facts(many):
    binding = build_log_application_service_binding(many.main, read_log=many.reads)
    result = binding.handler(_LateContext(), {"allow_partial": True})
    assert result["searched"]["cut_by_time"] is True and result["state"] == "partial" and result["has_more"]
    with pytest.raises(ApplicationServiceError) as error:
        binding.handler(_LateContext(), {})
    assert error.value.status == 408 and "ran out of time" in error.value.message
    assert "files read whole" in error.value.message and "allow_partial" in error.value.message


def test_an_on_demand_value_the_credential_scrub_would_change_is_withheld_and_counted(world, stores):
    jobs = stores["jobs_root_of"]()
    state = jobs / "a" / "b" / "state.json"
    data = json.loads(state.read_text(encoding="utf-8"))
    data["runs"][0]["code"] = "token=abcdef0123456789"
    data["runs"][0]["provider"] = "api_key=zzzz"
    state.write_text(json.dumps(data), encoding="utf-8")
    result = _read(world, {"task_id": "job-7", "include": ["cli_jobs"]}, **stores)
    run, = result["other_stores"]["cli_jobs"]["rows"]
    assert "code" not in run and "provider" not in run
    assert result["other_stores"]["cli_jobs"]["credential_like_withheld"] == 2
    assert "abcdef0123456789" not in json.dumps(result) and "zzzz" not in json.dumps(result)


def test_a_question_below_the_index_floor_is_answered_by_the_scan(world, monkeypatch):
    rows = [json.loads(line) for line in world.main.path.read_text(encoding="utf-8").splitlines()]
    first = rows[0]["occurred_at_ns"]
    floor = rows[2]["occurred_at_ns"]
    real_span = world.index.span

    def span(stores, budget=None):  # As after the cap trimmed the two oldest rows: the floor, and the logs reach
        return {store: {**value, "floor_ns": floor if store == "main" else 0}  # further back.
                for store, value in real_span(stores, budget).items()}
    monkeypatch.setattr(world.index, "span", span)
    below = _read(world, {"since_ns": first})
    assert below["searched"]["source"] == "scan" and below["searched"]["index"]["state"] == "below_floor"
    assert _types(below)[0] == "tool.called"
    above = _read(world, {"since_ns": floor})
    assert above["searched"]["source"] == "index"
    unbounded = _read(world, {})
    assert unbounded["searched"]["source"] == "index"
    assert "were not searched" in unbounded["searched"]["stores"]["main"]["note"]
    assert unbounded["searched"]["stores"]["main"]["floor_ns"] == floor
