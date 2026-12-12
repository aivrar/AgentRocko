"""Step 1 (Records) slice 2: one standard for a failure in AR's operation log.

The row shapes below copy the field NAMES of real live-log rows (Step 1 look, 2026-11-20); the values are made up.
The CLI job's end row and the logging handler are tested through their real writers (review 6)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest

from agent_rocko import cli, cli_job_fabric, log_failure, model_call_watch, operation_debug_log
from agent_rocko.log_failure import FAILURE_KINDS, code_kind, failure_fields, failure_of
from agent_rocko.operation_debug_log import OperationDebugLog, install_logging_handler, remove_logging_handler

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "contracts/product/operation-debug-event.schema.json").read_text(encoding="utf-8"))


def _row(event_type, outcome, details, level="INFO", message="A row"):
    return {"event_type": event_type, "outcome": outcome, "level": level, "message": message, "details": details}


# (row, expected kind, expected code, expected facts subset, expected words or None for "any")
SHAPES = [
    (_row("native_cli.response_error", None, {"returncode": 0, "provider_reported_only": True, "summaries": [
        {"sdk_reason": "SDK assistant failed", "stream": "stdout", "sdk_state": {
            "api_error_http_status": 401, "assistant_error": "authentication_failed", "terminal_reason": "api_error"}}]},
          level="ERROR"),
     "provider", "authentication_failed", {"http_status": 401, "returncode": 0}, "SDK assistant failed"),
    (_row("native_cli.response_error", None, {"returncode": -15, "summaries": [
        {"stream": "stdout", "unclassified_error_shape": {"error_kind": "absent", "fields": ["type", "message"]}}]},
          level="ERROR", message="Native CLI reported a terminal failure"),
     "process", "unstated", {"returncode": -15, "signal": 15}, "Native CLI reported a terminal failure"),
    (_row("native_cli.timeout", None, {"returncode": -15, "timing": {"execution_elapsed_ms": 200000.0}}, level="ERROR"),
     "clock", "unstated", {"returncode": -15, "signal": 15}, None),
    (_row("model_call.watched", "timeout", {"error_code": "timeout", "stopped_by": "thinking_too_long",
                                           "state": "thinking", "first_event_seconds": None}),
     "clock", "timeout", {"stopped_by": "thinking_too_long"}, None),
    (_row("model_call.watched", "provider_server_error", {"error_code": "provider_server_error", "state": "starting",
                                                          "stopped_by": None}),
     "provider", "provider_server_error", {}, None),
    # Review 1: the watched call's own code is its outcome, at INFO.
    (_row("model_call.watched", "transport_error", {"error_code": "transport_error", "stopped_by": None}),
     "network", "transport_error", {}, None),
    (_row("model_call.watched", "invalid_response", {"error_code": "invalid_response", "stopped_by": None}),
     "provider", "invalid_response", {}, None),
    (_row("model_call.local_stopped", None, {"stopped_by": "gone_quiet", "limit": 30, "limit_unit": "seconds"},
          level="WARNING"),
     "clock", "unstated", {"stopped_by": "gone_quiet"}, None),
    (_row("native_cli.retention_failed", None, {"provider": "grok"}, level="WARNING", message="Retention failed"),
     "unknown", "unstated", {}, "Retention failed"),
    (_row("orchestrator.chat.own_tools_turn", "failed", {"code": "provider_unavailable", "stopped_by": "retrying",
                                                         "ended": "failed", "ok": False}, level="WARNING"),
     "unknown", "provider_unavailable", {"stopped_by": "retrying"}, None),
    (_row("orchestrator.chat.own_tools_turn", "failed", {"code": "provider_unavailable", "stopped_by": "retrying",
                                                         "failure_kind": "dns", "http_status": None, "attempts": 3}),
     "network", "provider_unavailable", {"attempts": 3}, None),
    (_row("orchestrator.chat.own_tools_turn", "failed", {"code": "provider_failed", "stopped_by": "provider_failed",
                                                         "failure_kind": "tls", "http_status": None, "attempts": 1}),
     "network", "provider_failed", {"attempts": 1}, None),
    (_row("orchestrator.chat.failed", "failed", {"error_type": "ModelHarnessRuntimeError", "failure_detail":
        json.dumps({"type": "ValueError", "message": "the job's copy must be a project folder"}, indent=2)},
          level="ERROR"),
     "input", "ModelHarnessRuntimeError", {}, "the job's copy must be a project folder"),
    (_row("inference.fleet.invoke.failed", "failed", {"error_code": "context_budget_exhausted",
                                                     "error_type": "ModelProviderError",
                                                     "error_message": "Request exceeds the route's budget"},
          level="ERROR"),
     "resource", "context_budget_exhausted", {}, "Request exceeds the route's budget"),
    (_row("ui.request.completed", "rejected", {"error_code": None, "status": 404, "method": "GET", "path": "/x"},
          level="WARNING"),
     "input", "unstated", {"http_status": 404}, None),
    (_row("harness.supervisor.terminal", "failed", {"failed_workload_ids": ["w-1"], "operation_status": "failed"}),
     "unknown", "unstated", {}, "A row"),
    (_row("x.step.failed", "failed", {"exception": {"type": "ConnectionRefusedError", "message": "[Errno 111] refused",
                                                    "stack_trace": "Traceback ..."}}, level="ERROR"),
     "network", "ConnectionRefusedError", {}, "[Errno 111] refused"),
    (_row("x.step.failed", "failed", {"exception": {"type": "KeyError", "message": "'name'"}}, level="ERROR"),
     "internal", "KeyError", {}, None),
    (_row("hosted.call", "failed", {"http_status": 503}),
     "provider", "unstated", {"http_status": 503}, None),
    # Review 4: a bare "status" is no HTTP status outside the page's request rows.
    (_row("x.step", "failed", {"status": 500}),
     "unknown", "unstated", {"http_status": None}, None),
    (_row("plain.step", None, {"index": 1}, level="ERROR", message="It broke"),
     "unknown", "unstated", {}, "It broke"),
]


@pytest.mark.parametrize("row, kind, code, facts, words", SHAPES,
                         ids=[f"{s[0]['event_type']}-{n}" for n, s in enumerate(SHAPES)])
def test_the_table_reads_real_row_shapes(row, kind, code, facts, words):
    found = failure_of(row)
    assert found is not None and set(found) == {"kind", "code", "words", "facts"}
    assert (found["kind"], found["code"]) == (kind, code)
    assert {key: found["facts"].get(key) for key in facts} == facts
    assert found["kind"] in FAILURE_KINDS
    if words is not None:
        assert found["words"] == words


@pytest.mark.parametrize("row", [
    _row("model_call.watched", "completed", {"error_code": None, "stopped_by": None}),
    _row("native_cli.cache_usage", None, {"basis": "x"}),
    _row("workflow.review.recorded", "approved", {"verdict": "approve"}),
    _row("orchestrator.chat.paused", "waiting", {"reason": "exact_tool_approval_required"}),
    _row("backup_order.wait", "skipped", {"reason": "no_backup"}, level="WARNING"),
    # Review 2: a person's Stop, a quota-counted cancel, an unanswered or pending card: not failures by the word.
    _row("orchestrator.chat.cancelled", "cancelled", {"capsule_id": "rocko", "request_id": "chat-1"}, level="WARNING"),
    _row("native_cli.cancelled", "canceled", {"counted": True}),
    _row("chat_tools.card", "not_answered", {"tool_id": "x"}),
    _row("chat_tools.card", "left_pending", {"tool_id": "x"}),
    _row("x.worker.stopped", "stopped", {"stopped_by": None}),
])
def test_rows_that_are_not_failures_get_nothing(row):
    assert failure_of(row) is None


def test_a_declared_cancel_is_still_a_failure_of_kind_cancelled():
    found = failure_of(_row("x.step.cancelled", "cancelled", failure_fields(kind="cancelled", code="user_stopped")))
    assert (found["kind"], found["code"]) == ("cancelled", "user_stopped")


@pytest.mark.parametrize("code, kind", [
    ("invalid_response", "provider"), ("unauthorized_tool_call", "permission"), ("quota_exhausted", "provider"),
    ("capacity_exhausted", "resource"), ("auth_failed", "provider"), ("author_missing", "input"),
    ("approval_expired", "clock"), ("unexpired_token", None), ("connection_refused", "network"),
    ("reset_needed", None), ("context_budget_exhausted", "resource"), ("workspace_routing_unauthorized", "permission"),
])
def test_codes_read_as_review_4_says(code, kind):
    assert code_kind(code) == kind


def test_a_caller_declares_a_failure_in_one_line():
    details = failure_fields(TimeoutError("connect timed out"), kind="network", attempts=2, http_status=None)
    found = failure_of(_row("chat.step", "retrying", details))
    assert found == {"kind": "network", "code": "TimeoutError", "words": "connect timed out", "facts": {"attempts": 2}}
    bad = {"failure": {"kind": "provider", "code": "x", "facts": {"http_status": "five hundred", "attempts": -1}}}
    assert failure_of(_row("chat.step", "failed", bad))["facts"] == {}
    assert failure_fields(kind="nonsense", code="rate_limit_exceeded")["failure"]["kind"] == "provider"


def _rows(root):
    return [json.loads(line) for line in (root / "operations.jsonl").read_text(encoding="utf-8").splitlines()]


def test_the_writer_stamps_failures_and_only_failures(tmp_path):
    log = OperationDebugLog(tmp_path)
    failed = log.emit(level="ERROR", event_type="model_call.watched", component="harness.model-call",
                      message="A model call ended", outcome="provider_failed",
                      details={"error_code": "provider_failed", "api_key": "sk-secret-value", "http_status": 502})
    ok = log.emit(level="INFO", event_type="model_call.watched", component="harness.model-call",
                  message="A model call ended", outcome="completed", details={"error_code": None})
    assert failed["failure"] == {"kind": "provider", "code": "provider_failed", "words": "A model call ended",
                                 "facts": {"http_status": 502}}
    assert "failure" not in ok
    written = _rows(tmp_path)
    assert written[0]["failure"] == failed["failure"] and "failure" not in written[1]
    assert "sk-secret-value" not in json.dumps(written)
    for row in written:
        jsonschema.validate(row, SCHEMA)


def test_the_real_cli_job_end_row_is_stamped(tmp_path):
    """Review 6: through cli_job_fabric._run_row, which writes only _RUN_ROW_FIELDS."""
    log = OperationDebugLog(tmp_path)
    model_call_watch.use_log(log)
    try:
        cli_job_fabric._run_row("cli_job.run.ended", "An own-tools CLI job ended",
                                {"run": 1, "provider": "codex", "ok": False, "code": "job_looping",
                                 "stopped_by": "looping", "returncode": -15, "signal": 15,
                                 "job_root": "/var/x/job-1", "workflow": "wf-1"}, "failed")
    finally:
        model_call_watch.use_log(None)
    row = next(row for row in _rows(tmp_path) if row["event_type"] == "cli_job.run.ended")
    assert row["failure"] == {"kind": "clock", "code": "job_looping", "words": "An own-tools CLI job ended",
                              "facts": {"returncode": -15, "signal": 15, "stopped_by": "looping",
                                        "limit": "loop_repeats"}}  # Slice 5 (a): the limit AR stopped it by.
    jsonschema.validate(row, SCHEMA)


def test_a_broken_stamp_never_stops_or_changes_a_write(tmp_path, monkeypatch):
    def broken(row):
        raise RuntimeError("stamp broke")

    monkeypatch.setattr(operation_debug_log, "_failure_of", broken)
    log = OperationDebugLog(tmp_path)
    record = log.emit(level="ERROR", event_type="x.step.failed", component="test", message="It broke",
                      outcome="failed", details={"error_code": "boom"})
    assert "failure" not in record
    written = _rows(tmp_path)
    assert written[0]["event_type"] == "x.step.failed" and "failure" not in written[0]
    report = [row for row in written if row["event_type"] == "operation_log.write_failures"]
    assert report and report[0]["details"]["failures"] == {"operation_log.failure_stamp:RuntimeError": 1}


def test_a_row_that_fitted_keeps_its_details_and_ids_when_the_stamp_would_not_fit(tmp_path, monkeypatch):
    """Review 3: the stamp goes first, before any older shrinking step."""
    monkeypatch.setattr(operation_debug_log, "_failure_of",
                        lambda row: {"kind": "unknown", "code": "unstated", "words": "w" * 300, "facts": {}})
    log = OperationDebugLog(tmp_path, max_record_bytes=4096)
    ids = {"request_id": "req-1", "workflow_id": "wf-1", "operation_id": "op-1"}
    probe = OperationDebugLog(tmp_path / "probe", max_record_bytes=1 << 20)
    monkeypatch.setattr(operation_debug_log, "_failure_of", lambda row: None)
    base = len(json.dumps(probe.emit(level="ERROR", event_type="x.step.failed", component="test", message="It broke",
                                     outcome="failed", correlation=ids, details={"note": ""}),
                          separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8"))
    note = "n" * (4096 - base - 40)  # Just under the cap without the stamp; over it with the stamp.
    monkeypatch.setattr(operation_debug_log, "_failure_of",
                        lambda row: {"kind": "unknown", "code": "unstated", "words": "w" * 300, "facts": {}})
    log.emit(level="ERROR", event_type="x.step.failed", component="test", message="It broke", outcome="failed",
             correlation=ids, details={"note": note})
    written = _rows(tmp_path)[0]
    assert written["details"]["note"] == note and written["truncated"] is False
    assert {key: written["correlation"].get(key) for key in ids} == ids
    assert "failure" not in written


def test_an_oversize_stamp_is_dropped_so_the_row_is_still_written(tmp_path, monkeypatch):
    monkeypatch.setattr(operation_debug_log, "_failure_of",
                        lambda row: {"kind": "unknown", "code": "unstated", "words": "w" * 6000, "facts": {}})
    log = OperationDebugLog(tmp_path, max_record_bytes=2048)
    log.emit(level="ERROR", event_type="x.step.failed", component="test", message="It broke", outcome="failed",
             details={"note": "n" * 3000})
    written = _rows(tmp_path)
    assert written[0]["event_type"] == "x.step.failed" and written[0]["truncated"] is True
    assert "failure" not in written[0]


@pytest.fixture
def ar_logger():
    logger = logging.getLogger(operation_debug_log.LOGGING_ROOT)
    handlers, level = list(logger.handlers), logger.level
    yield logger
    logger.handlers[:] = handlers
    logger.setLevel(level)


class _Composition:
    """What serve reads of its composition up to the first stage after the handler's install."""

    def __init__(self, root):
        self.state_root = root
        self.operation_log = OperationDebugLog(root)
        self.instance_id = "distro-test"

    def shutdown_with_retry(self, participants, *, started_at_ns):
        return SimpleNamespace(as_dict=lambda: {"status": "stopped"})


def test_the_serve_start_installs_the_handler_and_remove_takes_it_off(tmp_path, monkeypatch, ar_logger):
    """Review 5d and 6: the real serve start installs it (during the start, a logging line becomes a row), and serve's
    end takes it off with the logger's level put back; remove_logging_handler() is that end."""
    composition = _Composition(tmp_path)
    monkeypatch.setattr(cli.DistroRuntimeComposition, "from_environment", staticmethod(lambda: composition))
    level_before = ar_logger.level
    during = []

    def stop_here():
        during.append([h.log for h in ar_logger.handlers if isinstance(h, operation_debug_log.OperationLogHandler)])
        logging.getLogger("agent_rocko.speech_worker_resources").info("Speech %s will retry", "database")
        raise RuntimeError("test stops the start here")

    monkeypatch.setattr(cli.AgentRockoVmeProjectStore, "from_environment", staticmethod(stop_here))
    assert cli.main(["serve", "--checkpoint", str(tmp_path / "checkpoint")]) == 1
    assert during == [[composition.operation_log]]
    rows = [row for row in _rows(tmp_path) if row["event_type"] == "python.logging"]
    assert [(row["component"], row["message"]) for row in rows] == [
        ("agent_rocko.speech_worker_resources", "Speech database will retry")]
    jsonschema.validate(rows[0], SCHEMA)
    assert not any(isinstance(h, operation_debug_log.OperationLogHandler) for h in ar_logger.handlers)
    assert ar_logger.level == level_before and remove_logging_handler() is False


def test_an_exception_is_its_class_and_frames_only(tmp_path, ar_logger):
    """Review 5b: no exception text, no traceback text, no folder."""
    log = OperationDebugLog(tmp_path)
    install_logging_handler(log)
    try:
        raise ConnectionResetError("peer reset /home/someone/secret-path 10.0.0.7")
    except ConnectionResetError:
        logging.getLogger("agent_rocko.cli").exception("audit sink failed: %s", "ConnectionResetError")
    row = next(row for row in _rows(tmp_path) if row["event_type"] == "python.logging")
    assert row["level"] == "ERROR" and row["failure"]["kind"] == "network"
    error = row["details"]["exception"]
    assert set(error) == {"type", "frames"} and error["type"] == "ConnectionResetError"
    assert error["frames"] and all("/" not in frame and "\\" not in frame for frame in error["frames"])
    assert error["frames"][-1].startswith("test_log_failure_standard.py:")
    assert "secret-path" not in json.dumps(row) and "10.0.0.7" not in json.dumps(row)


def test_repeats_from_one_place_are_written_once_a_minute(tmp_path, ar_logger):
    """Review 5c."""
    log = OperationDebugLog(tmp_path)
    handler = install_logging_handler(log)
    logger = logging.getLogger("agent_rocko.telemetry_writer")

    def say():
        logger.warning("telemetry write failed")  # One place: one logger, one line.

    for _ in range(5):
        say()
    assert len([row for row in _rows(tmp_path) if row["event_type"] == "python.logging"]) == 1
    for place in handler._places.values():
        place[0] -= operation_debug_log.LOGGING_REPEAT_SECONDS + 1  # A minute has passed.
    for _ in range(2):
        say()
    rows = [row for row in _rows(tmp_path) if row["event_type"] == "python.logging"]
    assert len(rows) == 2 and rows[1]["details"]["repeats_not_written"] == 4


def test_different_messages_from_one_line_are_each_written_and_a_flood_stays_bounded(tmp_path, ar_logger):
    """Slice 5: the key is (logger, line, the formatted message). Three different messages from one line give three
    rows; the same message three times gives one row, and its count is on the place's next row. One line writes at
    most LOGGING_MESSAGES_PER_PLACE different messages a minute; past that they are counted, as before."""
    log = OperationDebugLog(tmp_path)
    handler = install_logging_handler(log)
    logger = logging.getLogger("agent_rocko.model_loop")

    def say(model):
        logger.warning("model %s refused the load", model)  # One place: one logger, one line.

    def written():
        return [row for row in _rows(tmp_path) if row["event_type"] == "python.logging"]

    for model in ("a", "b", "c"):
        say(model)
    assert len(written()) == 3 and {row["message"][:7] for row in written()} == {"model a", "model b", "model c"}
    for _ in range(3):
        say("d")
    assert len(written()) == 4
    for place in handler._places.values():
        place[0] -= operation_debug_log.LOGGING_REPEAT_SECONDS + 1  # A minute has passed for each message.
    say("d")
    assert len(written()) == 5 and written()[-1]["details"]["repeats_not_written"] == 2
    for place in handler._busy_places.values():
        place[0] -= operation_debug_log.LOGGING_REPEAT_SECONDS + 1  # And for the line's own window.
    for n in range(operation_debug_log.LOGGING_MESSAGES_PER_PLACE + 3):
        say(f"flood-{n}")
    assert len(written()) == 5 + operation_debug_log.LOGGING_MESSAGES_PER_PLACE, "the flood from one line is bounded"
    for place in handler._busy_places.values():
        place[0] -= operation_debug_log.LOGGING_REPEAT_SECONDS + 1
    say("e")
    assert written()[-1]["details"]["repeats_not_written"] == 3, "the counted ones are on the place's next row"


def test_the_handler_never_raises_or_loops_and_a_lost_warning_goes_to_last_resort(tmp_path, ar_logger, monkeypatch):
    """Review 5a: when the row can't be written, a WARNING or higher goes to logging.lastResort."""
    seen = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen.append((record.name, record.levelno))

    monkeypatch.setattr(logging, "lastResort", Capture(logging.WARNING))

    class Failing:
        calls = 0

        def emit(self, **row):
            Failing.calls += 1
            logging.getLogger("agent_rocko.telemetry_writer").error("nested line while writing")
            raise OSError("disk full")

    install_logging_handler(Failing())
    logging.getLogger("agent_rocko.inference_model_fleet").error("emission failed")
    logging.getLogger("agent_rocko.route_limits").info("an info line")
    assert Failing.calls == 2
    assert ("agent_rocko.telemetry_writer", logging.ERROR) in seen
    assert ("agent_rocko.inference_model_fleet", logging.ERROR) in seen
    assert all(name != "agent_rocko.route_limits" for name, _ in seen)  # INFO is not sent there.
    log = OperationDebugLog(tmp_path)
    handler = install_logging_handler(log)
    handler.handle(logging.LogRecord("bridge.connectors", logging.WARNING, __file__, 1, "code=%s", ("x",), None))
    assert not (tmp_path / "operations.jsonl").exists() or not _rows(tmp_path)


def test_tail_calls_file_done_for_the_files_read_whole_only(tmp_path):
    """Step 1 slice 3: a read stopped mid-file calls file_done for the whole files only."""
    log = OperationDebugLog(tmp_path / "logs", max_file_bytes=100_000)
    for index in range(700):
        log.emit(level="INFO", event_type="x.step", component="test", message="A row", details={"index": index})
    done, after = [], []

    def stop_check():  # False until one file is done; then the next file's start (False), then its line 128 (True).
        if done:
            after.append(1)
        return len(after) >= 2

    coverage = {}
    log.tail(limit=10, coverage=coverage, stop_check=stop_check, match=lambda row: False,
             file_done=lambda: done.append(1))
    assert done == [1] and coverage["files_read"] == 1 and coverage["cut_by_time"] is True
    every = []
    log.tail(limit=10, coverage=coverage, match=lambda row: False, file_done=lambda: every.append(1))
    assert len(every) == coverage["files_read"] >= 2
    with pytest.raises(TypeError):
        log.tail(limit=1, file_done="no")
