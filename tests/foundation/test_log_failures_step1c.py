"""STEP1-C: the four logging gaps the slice 7 paper check found. Real rows through the real writers (the mediated tool
executor, the CLI job's run row, the model call watch) and the real reader (log_failure.is_failure / failure_of): each
non-failure (a declined card, a person's Stop, AR's restart) next to its failure twin (a service's own refusal, a job a
limit stopped, a provider's HTTP status)."""
from __future__ import annotations

import pytest

from agent_rocko import cli_job_fabric, log_failure, model_call_watch
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.log_failure import failure_of, is_failure
from agent_rocko.mediated_tool_contracts import (
    APPROVAL_LAPSE_CODES,
    MediatedToolApprovalRequired,
    MediatedToolExecutionError,
)
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog

from .test_mediated_tool_execution import _environment, _executor, _fixture_registry


def _rows(log, event_type):
    return [row for row in log.tail(limit=200) if row["event_type"] == event_type]


# C1 --------------------------------------------------------------------------------------------------------------

def _failed_row(tmp_path, error, cancellation=None):
    def handler(_context, _arguments):
        raise error

    environment = _environment(tmp_path / "env")
    log = OperationDebugLog(tmp_path / "logs")
    executor = _executor(environment, _fixture_registry(handler), debug_log=log)
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(environment.invocation("tool-call-1", tool_id="fixture.operation", arguments={"value": 1}),
                         environment.binding, cancellation=cancellation)
    row, = _rows(log, "harness.tool.failed")
    return row


class _Signal:
    """A cancellation signal the handler's call carries; set only after the handler starts (so the call runs)."""
    def __init__(self, reason):
        self.reason, self.armed = reason, False

    def is_set(self):
        return self.armed


def test_a_service_refusal_inside_a_handler_says_the_service_code_and_status(tmp_path):
    secret = "event_type must be text /home/someone/private"
    row = _failed_row(tmp_path, ApplicationServiceError("logs.invalid_request", secret, status=400))
    found = failure_of(row)
    assert is_failure(row) and found["code"] == "logs.invalid_request" and found["kind"] == "input"
    assert found["facts"]["http_status"] == 400
    assert row["details"]["error_code"] == "handler_failed", "the receipt's own code is unchanged"
    assert secret not in str(row["details"]["failure"]), "never the exception's message in the block"


def test_a_handler_that_raises_without_a_service_code_stays_handler_failed(tmp_path):
    row = _failed_row(tmp_path, RuntimeError("boom"))
    assert "failure" not in row["details"] or row["details"]["failure"]["code"] == "handler_failed"
    assert is_failure(row) and failure_of(row)["code"] == "handler_failed"


@pytest.mark.parametrize("reason, said", [("user_cancelled", "user_cancelled"), (None, None)])
def test_a_service_that_says_the_call_was_cancelled_reads_as_that_cancel(tmp_path, reason, said):
    """Fix round item 3: kind cancelled, the service's own code and status, and who stopped it when the call's own
    cancellation signal is set (it is armed only once the handler runs); it stays counted (a declared block)."""
    signal = _Signal(reason) if reason else None

    def handler(_context, _arguments):
        if signal is not None:
            signal.armed = True
        raise ApplicationServiceError("product_state.cancelled", "cancelled", status=409)

    environment = _environment(tmp_path / "env")
    log = OperationDebugLog(tmp_path / "logs")
    executor = _executor(environment, _fixture_registry(handler), debug_log=log)
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(environment.invocation("tool-call-1", tool_id="fixture.operation", arguments={"value": 1}),
                         environment.binding, cancellation=signal)
    row, = _rows(log, "harness.tool.failed")
    found = failure_of(row)
    assert found["kind"] == "cancelled" and found["code"] == "product_state.cancelled"
    assert found["facts"]["http_status"] == 409 and found["facts"].get("stopped_by") == said


@pytest.mark.parametrize("status, kind", [(500, "internal"), (503, "internal"), (429, "resource")])
def test_a_service_status_without_a_kind_word_reads_by_its_status(tmp_path, status, kind):
    row = _failed_row(tmp_path, ApplicationServiceError("models.endpoint_x", "could not", status=status))
    found = failure_of(row)
    assert found["kind"] == kind and found["facts"]["http_status"] == status and found["code"] == "models.endpoint_x"


def test_a_raise_while_reading_the_service_facts_still_gives_the_row_and_the_error(tmp_path, monkeypatch):
    """Fix round item 1: anything raising inside the block's computing gives {}: the row is still written and the
    MediatedToolExecutionError still raised (the receipt is already saved by then). (A raising `code` property is
    read first by service_failure_detail, mediated_failure_progress.py:19, before this row: unchanged here.)"""
    def broken(*_args, **_kwargs):
        raise RuntimeError("block could not be built")

    monkeypatch.setattr(log_failure, "failure_fields", broken)
    row = _failed_row(tmp_path, ApplicationServiceError("logs.invalid_request", "x", status=400))
    assert row["details"]["error_code"] == "handler_failed" and "failure" not in row["details"]


# C2 --------------------------------------------------------------------------------------------------------------

def test_the_rules_hold_the_same_lapse_codes_as_the_contracts():
    lapse = {code for code, kind in log_failure.EXACT_CODE_KINDS.items() if code.startswith("approval_")}
    assert lapse == set(APPROVAL_LAPSE_CODES)
    assert all(log_failure.code_kind(code) == "cancelled" for code in APPROVAL_LAPSE_CODES)


@pytest.mark.parametrize("reason", ["declined", "not_answered", "superseded"])
def test_a_persons_decision_on_a_card_is_no_failure(tmp_path, reason):
    environment = _environment(tmp_path / "env")
    log = OperationDebugLog(tmp_path / "logs")
    executor = _executor(environment, _fixture_registry(lambda _c, a: a, effect="workspace_write"), debug_log=log)
    invocation = environment.invocation("tool-call-card", tool_id="fixture.operation", arguments={"value": 2})
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, environment.binding)
    receipt = executor.decline(invocation, environment.binding, reason)
    assert receipt.error_code == "approval_" + reason
    row, = _rows(log, "harness.tool.rejected")
    assert row["outcome"] == "rejected" and "failure" not in row["details"], "the row declares no failure"
    assert not is_failure(row) and "failure" not in row


def test_a_refused_tool_input_is_still_a_failure(tmp_path):
    environment = _environment(tmp_path / "env")
    log = OperationDebugLog(tmp_path / "logs")
    executor = _executor(environment, _fixture_registry(lambda _c, a: a), debug_log=log)
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(environment.invocation("tool-call-bad", tool_id="fixture.operation", arguments={"value": 99}),
                         environment.binding)
    row, = _rows(log, "harness.tool.rejected")
    assert is_failure(row) and failure_of(row)["code"] == "invalid_arguments"


# C3 --------------------------------------------------------------------------------------------------------------

@pytest.fixture
def app_log(tmp_path, monkeypatch):
    log = OperationDebugLog(tmp_path / "app-log")
    monkeypatch.setattr(model_call_watch, "_log", log)
    return log


def _run(**fields):
    return {"run": 1, "provider": "codex", "role": "worker", "attempt": 1, "ok": False, "code": "cli_job_failed",
            "stopped_by": None, "returncode": None, "job_root": "/tmp/run-1-abcdef12", **fields}


@pytest.mark.parametrize("fields", [
    {"code": "cancelled", "stopped_by": "user_cancelled"},  # The person's Stop.
    {"code": "cancelled", "stopped_by": "cancelled"},  # Any other cancel request (a workflow's cancel).
    {"code": "cancelled", "stopped_by": "host_stopping"},  # AR shutting down.
    {"code": "cancelled", "stopped_by": "caller_cancelled"},  # A workflow job when AR shuts down (STOP-PATHS.md row 5).
], ids=["person_stop", "chat_stop_plain_cancel", "host_stopping", "caller_cancelled"])
def test_a_job_the_person_or_ar_ended_is_no_failure(app_log, fields):
    cli_job_fabric._run_row("cli_job.run.ended", "An own-tools CLI job ended", _run(**fields), "failed")
    row, = _rows(app_log, "cli_job.run.ended")
    assert row["outcome"] == "cancelled" and "failure" not in row["details"] and "failure" not in row
    assert row["details"]["stopped_by"] == fields["stopped_by"], "who stopped it stays on the row"
    assert not is_failure(row)


@pytest.mark.parametrize("fields, limit", [
    ({"stopped_by": "long_command"}, "command_seconds"),
    ({"stopped_by": "workflow_deadline", "code": "cancelled"}, "workflow_deadline"),
    ({"returncode": -9}, None),  # A signal nobody recorded.
    ({"returncode": 2}, None),  # A plain bad exit.
], ids=["limit", "deadline", "not_recorded", "bad_exit"])
def test_a_job_a_limit_or_a_bad_end_stopped_stays_a_failure(app_log, fields, limit):
    cli_job_fabric._run_row("cli_job.run.ended", "An own-tools CLI job ended", _run(**fields), "failed")
    row, = _rows(app_log, "cli_job.run.ended")
    found = failure_of(row)
    assert row["outcome"] == "failed" and is_failure(row) and row["details"]["failure"]
    assert found["facts"].get("limit") == limit
    if "returncode" in fields:
        assert found["facts"]["stopped_by"] == ("not_recorded" if fields["returncode"] < 0 else "not_by_ar")


def test_a_run_found_without_an_end_at_the_next_start_stays_a_failure(app_log):
    """Fix round item 5: the recovery's own end row (_closed_row) for a run AR's restart left: a crash or a kill leaves
    the same mark, so it stays a declared failure with outcome failed."""
    run = _run(code=cli_job_fabric.INTERRUPTED, stopped_by=cli_job_fabric.AR_RESTARTED, closed_by_recovery=True)
    cli_job_fabric._closed_row(run)
    row, = _rows(app_log, "cli_job.run.ended")
    assert row["outcome"] == "failed" and row["details"]["failure"]["facts"]["stopped_by"] == "ar_restarted"
    assert is_failure(row)


# C4 --------------------------------------------------------------------------------------------------------------

def _watched(app_log, error):
    watch = model_call_watch.CallWatch(model_call_watch.HOSTED_LIMITS)
    model_call_watch.record_call(watch, provider_id="deepseek", request_id="r1", error=error, model="m")
    row, = _rows(app_log, "model_call.watched")
    return row


@pytest.mark.parametrize("status", [400, 404, 503])
def test_a_provider_refusal_says_its_http_status(app_log, status):
    row = _watched(app_log, ModelProviderError("upstream_status", "refused", status_code=status))
    found = failure_of(row)
    assert is_failure(row) and found["kind"] == "provider" and found["facts"]["http_status"] == status
    assert row["details"]["http_status"] == status


def test_a_call_without_a_status_writes_none_and_a_good_call_is_no_failure(app_log):
    row = _watched(app_log, ModelProviderError("transport_error", "reset"))
    assert "http_status" not in row["details"] and is_failure(row)
    app_log_rows = len(_rows(app_log, "model_call.watched"))
    watch = model_call_watch.CallWatch(model_call_watch.HOSTED_LIMITS)
    model_call_watch.record_call(watch, provider_id="deepseek", request_id="r2", error=None, model="m")
    good = _rows(app_log, "model_call.watched")[app_log_rows]
    assert not is_failure(good) and "http_status" not in good["details"]


def test_a_raising_status_code_still_writes_the_watched_row(app_log):
    """Fix round item 7: the status is read in its own guarded read; the row is written without it."""
    class Odd(ModelProviderError):
        @property
        def status_code(self):
            raise RuntimeError("no status")

        @status_code.setter
        def status_code(self, _value):
            pass

    row = _watched(app_log, Odd("upstream_status", "refused"))
    assert "http_status" not in row["details"] and row["details"]["error_code"] == "upstream_status"
    assert is_failure(row) and failure_of(row)["kind"] == "provider"
