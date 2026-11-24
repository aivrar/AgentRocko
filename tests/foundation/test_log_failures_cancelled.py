"""Slice 6 (4): a cancel is not a failure unless its writer declares one.

The rule lives in log_failure alone: a row that looks failed (outcome, level, error code, event word) but declares no
failure block, and whose reason works out to kind "cancelled", is no failure: failure_of() says None, the real writer
stamps no `failure` block on it, so the index neither counts it nor returns it for failed:true. A block the writer
declared (failure_fields) stays a failure whatever its kind; a "rejected" row with any other reason stays one too.
The two row shapes are the ones the live log wrote when a restart cut its own turn (2026-11-20).
"""
from __future__ import annotations

import pytest

from agent_rocko.log_failure import failure_fields, failure_of, is_failure
from agent_rocko.operation_debug_log import OperationDebugLog

STREAM = dict(level="WARNING", event_type="capability.stream.rejected", component="application_services",
              outcome="rejected", details={"error_code": "product_state.cancelled",
                                            "exception": {"type": "ApplicationServiceError", "message": "cancelled"},
                                            "remote": False, "transport": "http"})
UI = dict(level="WARNING", event_type="ui.request.completed", component="first_party_ui", outcome="rejected",
          details={"error_code": "product_state.cancelled", "method": "POST", "path": "/api/x", "poll": True,
                   "request_bytes": 120, "status": 409})


def _row(shape, **details):
    return {**shape, "message": "a row", "details": {**shape["details"], **details}}


@pytest.mark.parametrize("shape", [STREAM, UI], ids=["capability.stream.rejected", "ui.request.completed"])
def test_a_request_cut_by_a_cancel_is_no_failure(shape):
    assert failure_of(_row(shape)) is None and not is_failure(_row(shape))


@pytest.mark.parametrize("shape", [STREAM, UI], ids=["capability.stream.rejected", "ui.request.completed"])
def test_the_real_writer_stamps_no_failure_on_a_cancel(tmp_path, shape):
    log = OperationDebugLog(tmp_path / "logs")
    written = log.emit(level=shape["level"], event_type=shape["event_type"], component=shape["component"],
                       message="a row", outcome=shape["outcome"], details=dict(shape["details"]))
    assert "failure" not in written


def test_a_declared_stop_stays_a_failure_of_kind_cancelled(tmp_path):
    details = failure_fields(kind="cancelled", code="user_stopped", stopped_by="user")
    assert failure_of({"event_type": "workflow.stopped", "outcome": "stopped", "details": details})["kind"] == "cancelled"
    log = OperationDebugLog(tmp_path / "logs")
    written = log.emit(level="INFO", event_type="workflow.stopped", component="w", message="a row", outcome="stopped",
                       details=details)
    assert written["failure"]["kind"] == "cancelled" and written["failure"]["facts"] == {"stopped_by": "user"}


@pytest.mark.parametrize("code", ["product_state.unavailable", "approval.missing", "connection_reset"])
@pytest.mark.parametrize("shape", [STREAM, UI], ids=["capability.stream.rejected", "ui.request.completed"])
def test_a_rejected_row_with_any_other_reason_stays_a_failure(shape, code):
    found = failure_of(_row(shape, error_code=code))
    assert found is not None and found["code"] == code and found["kind"] != "cancelled"


# The live codes that name a cancel that did NOT work: a failure someone needs to see.
FAILED_CANCELS = ["omni.cancel_worker_unavailable", "cancellation_refused", "cancellation_exit_unconfirmed",
                  "unknown_cancel_action", "ui.cancel_response_invalid", "tts_job_cancel_invalid",
                  "routed_tts_cancel_invalid", "owner_refused_cancellation",
                  "orchestrator.chat.cancel_receipt_unavailable", "orchestrator.chat.cancel_cleanup_failed"]


@pytest.mark.parametrize("code", FAILED_CANCELS)
@pytest.mark.parametrize("outcome", ["failed", "rejected"])
def test_a_cancel_that_did_not_work_stays_a_failure(outcome, code):
    row = {"event_type": "x.request.completed", "outcome": outcome, "level": "WARNING",
           "details": {"error_code": code}}
    found = failure_of(row)
    assert is_failure(row) and found["code"] == code and found["kind"] != "cancelled"
    assert failure_fields(code=code)["failure"]["kind"] != "cancelled"


@pytest.mark.parametrize("code", ["product_state.cancelled", "models.endpoints.cancelled", "omni.cancelled_before_effect",
                                  "vme.beats.cancelled_before_decode", "user_cancelled_before_model_start",
                                  "comfy_cancelled_confirmed", "job-canceled"])
def test_a_code_that_says_it_was_cancelled_is_a_cancel(code):
    """The whole word cancelled (or canceled) anywhere in the code, not only as its last word."""
    row = {"event_type": "x.step_failed", "outcome": "failed", "details": {"error_code": code}}
    assert failure_of(row) is None and failure_fields(code=code)["failure"]["kind"] == "cancelled"


@pytest.mark.parametrize("name, cancelled", [("CancelledError", True), ("ModelExecutionCancelled", True),
                                             ("asyncio.CancelledError", True), ("OperationCancelledError", True),
                                             ("CancellationRefused", False), ("CancelFailedError", False)])
def test_only_a_class_ending_in_cancelled_is_a_cancel(name, cancelled):
    row = {"event_type": "x.step_failed", "outcome": "failed", "details": {"exception": {"type": name, "message": "m"}}}
    assert (failure_of(row) is None) is cancelled


def test_a_cancel_said_only_by_the_error_class_is_no_failure_either():
    row = {"event_type": "x.step_failed", "outcome": "failed", "level": "ERROR",
           "details": {"exception": {"type": "CancelledError", "message": "cancelled"}}}
    assert failure_of(row) is None
    row["details"]["exception"]["type"] = "TimeoutError"
    assert failure_of(row)["kind"] == "clock"
