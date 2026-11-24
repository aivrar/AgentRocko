"""Step 1 (Records) slice 5: the worst writers seen in the live log say why, with slice 2's failure_fields.

(a) A failed CLI job or endpoint call says which it was: real child processes (a Codex stand-in through AR's real job
    runner, sandbox and watch; a Claude stand-in through Rocko's real own-tools turn; a Codex stand-in through the
    native CLI provider's real bounded process), each row read back from a real operation log.
(b) The end of a workflow: the real supervisor's terminal row. (c) A failed chat tool call: the real chat tool server.
(d) A page request with an error status: the real page adapter. (e) The three small rows: their real writers."""
from __future__ import annotations

import functools
import json
import sys
from types import SimpleNamespace as NS

import pytest

from agent_rocko import chat_native_turn, cli_job_fabric as fab, model_call_watch, native_cli_provider as native
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor, SupervisedWorkloadOutcome
from agent_rocko.workspace_experiment_application_services import _why
from .test_chat_own_tools_5a import _Refuses, _composition, _fabric as _chat_fabric, _promote, _server, _turn, \
    WRITE, claude  # noqa: F401
from .test_first_party_ui import _composition as _ui_composition, _open_session, _request as _ui_request, \
    _service_headers
from .test_job_end_table import _limits, ends  # noqa: F401
from .test_job_stop_keeps_work import POSIX, _runs, _seam, project_area  # noqa: F401
from .test_job_vouched_limit import SANDBOX
from .test_native_cli_provider import _request
from .test_recursive_operation_supervisor import _authority, _clock, _passed, _work
from .test_thinkfit1_local_thinking import _local_runner, _step as _thinking_step, limits_root, stand_in  # noqa: F401


def _rows(log, event_type):
    return [row for row in map(json.loads, log.path.read_text(encoding="utf-8").splitlines())
            if row["event_type"] == event_type]


@pytest.fixture
def step_log(tmp_path):
    """The log the job's run rows go to (model_call_watch's, as AR's start sets it)."""
    before = model_call_watch._log
    log = OperationDebugLog(tmp_path / "step-log")
    model_call_watch.use_log(log)
    yield log
    model_call_watch.use_log(before)


def _says(*documents):
    return "says:" + "||".join(json.dumps(document) for document in documents)


# (a) The CLI job's end row ---------------------------------------------------------------------------------------

@POSIX
@SANDBOX
def test_a_real_codex_job_whose_connection_was_refused_says_so_and_who_stopped_it(ends, monkeypatch, step_log):
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError):
        run(prompt=_says(*[{"type": "error", "message": "connect ECONNREFUSED 10.0.0.9:443 at /home/x"}] * 3))
    record, = _runs(ends.root)
    assert record["failure_kind"] == "connection_refused" and record["attempts"] == 3
    row, = _rows(step_log, "cli_job.run.ended")
    assert row["failure"]["kind"] == "network" and row["failure"]["code"] == "provider_unavailable"
    facts = row["failure"]["facts"]
    assert (facts["stopped_by"], facts["limit"], facts["attempts"]) == ("retrying", "retry_run", 3), facts
    assert "ECONNREFUSED" not in json.dumps(row) and "10.0.0.9" not in json.dumps(row) and "/home/x" not in json.dumps(row)


@POSIX
@SANDBOX
def test_a_real_codex_job_whose_process_ended_without_ar_says_not_by_ar(ends, monkeypatch, step_log):
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError):
        run(prompt="exits")
    row, = _rows(step_log, "cli_job.run.ended")
    facts = row["failure"]["facts"]
    assert facts["stopped_by"] == "not_by_ar" and type(facts["returncode"]) is int and facts["returncode"] != 0
    assert "limit" not in facts and row["failure"]["kind"] == "process"


@POSIX
@SANDBOX
def test_a_real_codex_turn_that_failed_with_a_status_keeps_it(ends, monkeypatch, step_log):
    """The failed turn's HTTP status reaches the run's facts and its row (it was dropped at cli_job_watch :755)."""
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError):
        run(prompt=_says({"type": "turn.failed", "error": {"message": "upstream said no", "status": 503}}))
    record, = _runs(ends.root)
    assert (record["failure_kind"], record["http_status"], record["stopped_by"]) == ("http_status", 503,
                                                                                    "provider_failed")
    row, = _rows(step_log, "cli_job.run.ended")
    assert row["failure"]["kind"] == "provider" and row["failure"]["facts"]["http_status"] == 503
    assert row["failure"]["facts"]["stopped_by"] == "provider_failed" and "upstream said" not in json.dumps(row)


@POSIX
@SANDBOX
def test_a_real_codex_turn_whose_model_was_not_found_keeps_its_status_and_stop(ends, monkeypatch, step_log):
    """model_not_found and context_full stop at once (no kind of their own): the status still reaches the facts."""
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt=_says({"type": "turn.failed", "error": {"message": "no such model", "code": "model_not_found",
                                                           "status": 404}}))
    record, = _runs(ends.root)
    assert (record["failure_kind"], record["http_status"], record["stopped_by"]) == ("http_status", 404,
                                                                                    "model_unavailable"), record
    assert stopped.value.failure_facts["http_status"] == 404
    row, = _rows(step_log, "cli_job.run.ended")
    assert row["failure"]["facts"]["http_status"] == 404 and row["failure"]["facts"]["stopped_by"] == "model_unavailable"


LABELLED_CLAUDE =r'''#!{python} -I
import json, sys, time
sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="job", event="model")
for _ in range(3):  # What AR's Claude worker prints for an api_retry with no status and the SDK's label.
    out(type="job", event="retry", kind="other", http_status=None, error="server_error")
time.sleep(60)
'''


@POSIX
@SANDBOX
def test_a_real_claude_turn_whose_connection_failed_three_times_says_the_kind_and_attempts(claude, monkeypatch,
                                                                                            tmp_path):
    """The Rocko chat 11-20 02:22Z shape: "connection failed 3 times" carries the kind, the status when there was
    one, the attempts, and the SDK's own label."""
    (claude.root / "prog" / "bin" / "fakeclaude").write_text(LABELLED_CLAUDE.format(python=sys.executable))
    composition, _, _ = _composition(tmp_path)
    fabric = _chat_fabric(claude)
    with pytest.raises(ModelProviderError):
        _turn(claude, monkeypatch, composition, fabric)
    row, = fabric.operation_log.kind(chat_native_turn.ROW)
    details = row["details"]
    assert (details["failure_kind"], details["http_status"], details["attempts"], details["retry_label"]) == (
        "other", None, 3, "server_error")


# (a) The native CLI's failure row (brain mode), a real child ---------------------------------------------------------

def _codex(tmp_path, body):
    script = tmp_path / "fakecodex"
    script.write_text(f"#!{sys.executable} -I\nimport json, sys, time\nsys.stdin.read()\n" + body)
    script.chmod(0o755)
    log = OperationDebugLog(tmp_path / "logs")
    return native.CodexCliModelAdapter(executable=str(script), workspace_root=tmp_path, scratch_root=tmp_path,
                                       operation_log=log), log


@POSIX
def test_a_real_codex_call_ar_ended_after_its_failed_turn_names_the_stop_and_the_signal(tmp_path):
    """The Codex 11-19 14:29Z shape: AR ended the CLI's process after its turn.failed; the row says AR did."""
    adapter, log = _codex(tmp_path, 'print(json.dumps({"type": "turn.failed", "error": {"message": "odd /home/x"}}),'
                                    ' flush=True)\ntime.sleep(60)\n')
    with pytest.raises(ModelProviderError) as failed:
        adapter.execute(_request())
    assert failed.value.code == "provider_failed"
    row, = _rows(log, "native_cli.response_error")
    assert row["failure"]["code"] == "provider_failed" and row["failure"]["kind"] == "provider"
    assert row["failure"]["facts"]["stopped_by"] == "provider_failed"
    assert row["failure"]["facts"]["returncode"] < 0 and row["failure"]["facts"]["signal"] == -row["failure"]["facts"]["returncode"]
    assert "odd /home/x" not in json.dumps(row)


@POSIX
def test_a_real_codex_call_whose_process_exited_by_itself_says_not_by_ar(tmp_path):
    adapter, log = _codex(tmp_path, "sys.exit(3)\n")
    with pytest.raises(ModelProviderError):
        adapter.execute(_request())
    row = next(row for row in map(json.loads, log.path.read_text(encoding="utf-8").splitlines())
               if isinstance(row.get("details"), dict) and isinstance(row["details"].get("failure"), dict))
    assert row["failure"]["facts"]["stopped_by"] == "not_by_ar" and row["failure"]["facts"]["returncode"] == 3


@POSIX
def test_a_real_codex_call_refused_by_the_network_says_network_and_keeps_no_address(tmp_path):
    adapter, log = _codex(tmp_path, 'print(json.dumps({"type": "turn.failed", "error": {"message": "connect '
                                    'ECONNREFUSED 10.0.0.9:443", "code": "stream_error"}}), flush=True)\n'
                                    'time.sleep(60)\n')
    with pytest.raises(ModelProviderError):
        adapter.execute(_request())
    row, = _rows(log, "native_cli.response_error")
    assert row["failure"]["kind"] == "network" and "10.0.0.9" not in json.dumps(row)


def test_a_broken_failure_row_writer_is_counted_not_silent(tmp_path, monkeypatch):
    log = OperationDebugLog(tmp_path / "logs")
    adapter = native.CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                          operation_log=log)
    from .test_native_cli_provider import _captured
    raw = json.dumps({"type": "turn.failed", "error": {"message": "x"}}).encode()
    monkeypatch.setattr(native, "_run_bounded_process", lambda *args, **kwargs: _captured(raw))

    def broken(*args, **kwargs):
        raise RuntimeError("diagnostics broke")

    monkeypatch.setattr(native, "exit_diagnostics", broken)
    with pytest.raises(ModelProviderError) as failed:
        adapter.execute(_request())
    assert failed.value.code == "provider_failed", "the provider's error stands"
    log.emit(level="INFO", event_type="x.probe", component="test", message="A row")
    report, = _rows(log, "operation_log.write_failures")
    assert report["details"]["failures"] == {"native_cli.response_error:RuntimeError": 1}


# (b) The end of a workflow ----------------------------------------------------------------------------------------

def _raises(_context):
    raise RuntimeError("the step broke at /home/x")


def test_a_failed_workflow_s_end_row_names_the_workflow_and_the_first_failed_step_s_reason(tmp_path):
    authority, broker = _authority(tmp_path, (_work("inspect"), _work("other")))
    log = OperationDebugLog(tmp_path / "logs")
    result = RecursiveOperationSupervisor(
        authority, broker, {"inspect": _raises, "other": lambda _context: _passed("other")},
        debug_log=log, clock_ns=_clock(), workflow_id="wf-slice5").run(run_id="run-failed")
    assert result.status == "failed"
    row, = _rows(log, "harness.supervisor.terminal")
    assert row["correlation"]["workflow_id"] == "wf-slice5"
    assert row["details"]["first_failed_workload_id"] == "inspect"
    assert row["failure"]["code"] == "executor_error:RuntimeError", row["failure"]
    assert "/home/x" not in json.dumps(row)
    started, = _rows(log, "harness.supervisor.started")
    assert started["correlation"]["workflow_id"] == "wf-slice5"


def test_the_first_failure_is_the_real_one_by_time_not_a_dependant_first_by_name(tmp_path):
    """Review round (2): "a-dependant" sorts before "z-root"; it failed only because z-root failed."""
    authority, broker = _authority(tmp_path, (_work("z-root"), _work("a-dependant", ("z-root",))))
    log = OperationDebugLog(tmp_path / "logs")
    result = RecursiveOperationSupervisor(
        authority, broker, {"z-root": _raises, "a-dependant": lambda _context: _passed("a-dependant")},
        debug_log=log, clock_ns=_clock()).run(run_id="run-dependant")
    assert result.status == "failed"
    assert {item.workload_id: item.failure_reason for item in result.snapshot.workloads}["a-dependant"] == \
        "dependency_failed"
    row, = _rows(log, "harness.supervisor.terminal")
    assert row["details"]["first_failed_workload_id"] == "z-root"
    assert row["failure"]["code"] == "executor_error:RuntimeError", row["failure"]


@pytest.mark.parametrize("reason", ["it broke at /home/x/y", "my_secret", "secret_value: details",
                                    "inspection_failed"])
def test_a_reason_that_is_not_one_of_ar_s_own_codes_is_left_out_of_the_end_row(tmp_path, reason):
    """Review round (3): a token's shape alone does not make text public; only AR's own codes are kept."""
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    log = OperationDebugLog(tmp_path / "logs")
    RecursiveOperationSupervisor(
        authority, broker,
        {"inspect": lambda _context: SupervisedWorkloadOutcome("failed", failure_reason=reason)},
        debug_log=log, clock_ns=_clock()).run(run_id="run-text")
    row, = _rows(log, "harness.supervisor.terminal")
    assert row["failure"]["code"] == "unstated", row["failure"]
    assert all(word not in json.dumps(row) for word in ("/home/x", "secret", "inspection_failed"))
    assert "workflow_id" not in row["correlation"]


def test_a_cancel_after_a_hold_is_kind_cancelled_and_nothing_else(tmp_path):
    """Review round (1): a hold seen earlier never becomes a cancelled workflow's reason (the real function on a real
    snapshot)."""
    from agent_rocko.recursive_operation_supervisor import _terminal_failure
    authority, _broker = _authority(tmp_path, (_work("large"), _work("small")))
    snapshot = authority.snapshot()
    holds = {"large": "insufficient_resources: needs more CPU than the budget"}
    assert _terminal_failure("cancelled", None, snapshot, holds)["failure"] == {
        "kind": "cancelled", "code": "unstated", "facts": {}}
    assert _terminal_failure("failed", None, snapshot, holds)["failure"]["code"] == "unstated"
    assert _terminal_failure("blocked", None, snapshot, holds)["failure"]["code"] == "insufficient_resources"
    assert _terminal_failure("blocked", None, snapshot, {"gone": "insufficient_resources: x"})["failure"]["code"] == \
        "unstated", "a hold of a workload no longer waiting is not the reason"


def test_a_blocked_workflow_s_end_row_says_what_held_it(tmp_path):
    """Blocked: the reason, which before went to the journal only, is on the log's end row too."""
    from dataclasses import replace
    from agent_rocko.resource_contracts import ResourceVector
    large = _work("large")
    large = replace(large, request=replace(large.request, requested=ResourceVector(5000, 0, 1, 0, 0, {})))
    authority, broker = _authority(tmp_path, (large, _work("small")))
    log = OperationDebugLog(tmp_path / "logs")
    result = RecursiveOperationSupervisor(
        authority, broker, {"large": lambda _: pytest.fail("oversized work dispatched"),
                            "small": lambda _: _passed("small")},
        debug_log=log, clock_ns=_clock(), workflow_id="wf-held").run(run_id="run-held", max_workers=1)
    assert result.status == "blocked"
    row, = _rows(log, "harness.supervisor.terminal")
    assert row["outcome"] == "blocked" and row["correlation"]["workflow_id"] == "wf-held"
    # The broker's reason is "code: words"; the row keeps the code only.
    assert row["failure"]["code"] == "insufficient_resources", row["failure"]
    assert all(": " not in json.dumps(value) for value in row["failure"].values() if value is not row["failure"]["words"])


def test_a_completed_workflow_s_end_row_has_no_failure(tmp_path):
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    log = OperationDebugLog(tmp_path / "logs")
    RecursiveOperationSupervisor(authority, broker, {"inspect": lambda _context: _passed("inspect")},
                                 debug_log=log, clock_ns=_clock(), workflow_id="wf-ok").run(run_id="run-ok")
    row, = _rows(log, "harness.supervisor.terminal")
    assert "failure" not in row and "first_failed_workload_id" not in row["details"]


# (c) A failed chat tool call ----------------------------------------------------------------------------------------

def test_a_failed_chat_tool_call_says_why_and_ties_to_the_tool_s_own_rows(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    composition, _calls, _ = _composition(tmp_path, authority=_Refuses())
    record = functools.partial(_record_as_the_turn_does, log)
    server = _server(composition, tmp_path, record=record)
    name = _promote(server)
    server.call(name, WRITE)
    row = _rows(log, "chat_tools.call")[-1]
    invocation = server.invocation_id("application.workspaces.manage", WRITE, 1)
    assert row["outcome"] == "failed" and row["correlation"]["invocation_id"] == invocation
    assert row["failure"]["code"] not in ("unstated", None) and "written by a worker" not in json.dumps(row)


def _record_as_the_turn_does(log, kind, row):
    """chat_native_turn's own record callback (its lambda), over a real log."""
    log.emit(level="INFO", event_type=kind, component="orchestrator.chat",
             message="An AR tool call from Rocko's turn on its CLI's own tools.",
             correlation={"capsule_id": "rocko", "request_id": "turn-5a",
                          **({"invocation_id": row["invocation_id"]} if row.get("invocation_id") else {})},
             details=row, outcome=row.get("outcome"), durable=False)


# (d) A page request with an error status ----------------------------------------------------------------------------

def test_a_page_request_that_failed_carries_its_error_code(monkeypatch):
    monkeypatch.setattr("agent_rocko.first_party_ui.HOST_OWNED_STREAMS", frozenset({"system.stream"}))
    audits = []

    def stream_handler(_context, _payload, _emit):
        raise ApplicationServiceError("orchestrators.chat.conflict", "Ended", status=409)

    adapter, _authority, _calls = _ui_composition(stream_handler=stream_handler, audit_sink=audits.append)
    _response, issued, token = _open_session(adapter)
    headers = _service_headers(token, issued["csrf_token"], "stream-ended", mutation=True)
    headers["Accept"] = "text/event-stream"
    adapter.handle_stream(_ui_request("POST", "/api/ui/v1/stream", headers=headers, body=b"{}"), lambda _event: True)
    completed, = [row for row in audits if row["event_type"] == "ui.request.completed"]
    assert completed["outcome"] == "rejected" and completed["error_code"] == "orchestrators.chat.conflict"


# (e) The three small rows -----------------------------------------------------------------------------------------

def test_a_failed_context_phase_says_why(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    runner = NS(debug_log=log, workload=NS(operation_id="op-1", workload_id="w-1", lease_id="l-1"))
    runner._emit = functools.partial(MediatedModelToolTurnRunner._emit, runner)

    def fails():
        raise ModelProviderError("context_budget_exhausted", "Measured prompt leaves no room at /home/x")

    with pytest.raises(ModelProviderError):
        MediatedModelToolTurnRunner._context_call(runner, "run-1", 2, "prompt_budget", fails)
    ended = [row for row in _rows(log, "harness.model_tools.context.phase") if row["outcome"] == "failed"]
    assert len(ended) == 1 and ended[0]["failure"]["kind"] == "resource"
    assert ended[0]["failure"]["code"] == "context_budget_exhausted" and "/home/x" not in json.dumps(ended[0])


def test_thinking_used_reply_that_stops_the_step_says_why(tmp_path, stand_in, limits_root):
    """The real runner on a local stand-in model that spends every reply on thinking and honours no switch: one
    retry with more room, then the step stops; only the stop's row says why."""
    port, _seen = stand_in("run_ignores")
    runner = _local_runner(tmp_path, port)
    log = runner.debug_log = OperationDebugLog(tmp_path / "logs")
    with pytest.raises(ModelProviderError):
        runner.run(_thinking_step("slice5"))
    retrying, failed = _rows(log, "harness.model_tools.thinking_used_reply")
    assert retrying["outcome"] == "retrying" and "failure" not in retrying
    assert failed["outcome"] == "failed"
    assert (failed["failure"]["kind"], failed["failure"]["code"], failed["failure"]["facts"]) == (
        "resource", "thinking_used_reply", {"limit": "reply_tokens"})


@pytest.mark.parametrize("raised, code, outcome", [
    ("refusal", "comfy.plan_invalid", "plan_invalid"),
    ("oserror", "image_mark_unwritten", "refused"),
    ("other", "KeyError", "refused"),
])
def test_the_image_service_s_refusal_and_errors_say_why_on_its_row(step_log, monkeypatch, raised, code, outcome):
    """Review round (11): through the real service handler (image_generate_for) and its real row writer."""
    from agent_rocko import job_tool_server as jobs, workspace_experiment_application_services as wexp
    from agent_rocko import workspace_file_edits
    monkeypatch.setattr(workspace_file_edits, "read_image", lambda *a, **k: {"sha256": "x"})
    monkeypatch.setattr(jobs, "image_request", lambda plan, path: (plan, path, ".png"))
    monkeypatch.setattr(fab, "workspace_image_hooks", lambda *a: (None, None, None, None, lambda: None, None))

    def image(*args, row, **kwargs):
        if raised == "refusal":
            raise jobs.ImageRefused("The plan does not compile at /home/x.", "plan_invalid", "comfy.plan_invalid")
        if raised == "oserror":
            raise PermissionError("cannot write /home/x/mark")
        raise KeyError("the plan's node /home/x")

    monkeypatch.setattr(jobs, "workspace_image", image)
    context = NS(principal=NS(principal_id="capsule/w1"), cancelled=lambda: False, deadline_monotonic_ns=None)
    with pytest.raises(ApplicationServiceError):
        wexp.image_generate_for(None, None, context, {"plan": {}, "path": "p.png", "experiment_id": "exp-1"})
    row, = _rows(step_log, "workspace_tools.image")
    assert row["outcome"] == outcome and row["failure"]["code"] == code, row
    assert "/home/x" not in json.dumps(row)


# Review round ----------------------------------------------------------------------------------------------------

@POSIX
@SANDBOX
def test_a_named_stop_after_retries_carries_only_its_own_facts(ends, monkeypatch, step_log):
    """Review round (4): two 503 retries, then a failed turn with no status: nothing of the retries is its fact."""
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt=_says({"type": "error", "message": "upstream", "status": 503},
                         {"type": "error", "message": "upstream", "status": 503},
                         {"type": "turn.failed", "error": {"message": "it failed"}}))
    record, = _runs(ends.root)
    assert record["stopped_by"] == "provider_failed"
    assert (record.get("failure_kind"), record.get("http_status"), record.get("attempts") or None) == (
        None, None, None), record
    assert not (getattr(stopped.value, "failure_facts", None) or {}).get("http_status")
    row, = _rows(step_log, "cli_job.run.ended")
    assert "http_status" not in row["failure"]["facts"] and "attempts" not in row["failure"]["facts"]


def test_a_named_stop_with_its_own_status_records_one_attempt_of_its_own():
    from agent_rocko.cli_job_watch import JobWatch
    clock = iter(range(1000)).__next__
    watch = JobWatch(limits=_limits(), clock=lambda: float(clock()))
    watch.retry("http_status", 503, code="server_error")
    watch.retry("http_status", 503)
    watch.failure("provider_failed", "model_unavailable", "The provider reported model_not_found", http_status=404)
    watch.stopped_by = "model_unavailable"
    assert (watch.failure_kind, watch.failure_status, watch.attempts, watch.retry_label) == ("http_status", 404, 1,
                                                                                            None)


def test_the_retry_label_is_kept_only_from_the_fixed_set_and_is_never_the_row_s_code():
    """Review round (5)(6): checked where it is read; one set, held equal to the worker's own copy."""
    from agent_rocko import claude_sdk_worker
    from agent_rocko.cli_job_watch import RETRY_LABELS, JobWatch, failure_fields
    from agent_rocko.log_failure import failure_of
    assert claude_sdk_worker._RETRY_ERRORS == RETRY_LABELS
    clock = iter(range(1000)).__next__
    watch = JobWatch(limits=_limits(), clock=lambda: float(clock()))
    watch.retry("other", None, code="sk_live_private_token")
    assert watch.retry_label is None
    watch.retry("other", None, code="server_error")
    assert watch.retry_label == "server_error"
    assert failure_fields({"failure_kind": "other", "retry_label": "made_up_label"}).get("retry_label") is None
    backup = {"event_type": "orchestrator.chat.backup_failure_facts", "outcome": "requested",
              "details": {**failure_fields({"failure_kind": "other", "retry_label": "server_error", "attempts": 3})}}
    assert failure_of(backup) is None, "a label alone does not make a requested backup a failure"
    turn = {"event_type": "orchestrator.chat.own_tools_turn", "outcome": "failed",
            "details": {"code": "provider_unavailable", "stopped_by": "retrying",
                        **failure_fields({"failure_kind": "other", "retry_label": "server_error", "attempts": 3})}}
    assert failure_of(turn)["code"] == "provider_unavailable"


@POSIX
def test_a_real_codex_call_ended_by_a_signal_nobody_recorded_is_not_recorded_not_not_by_ar(tmp_path):
    """Review round (7): the process was killed from outside the call's loop (here it is sent SIGKILL)."""
    adapter, log = _codex(tmp_path, "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n")
    with pytest.raises(ModelProviderError):
        adapter.execute(_request())
    row = next(row for row in map(json.loads, log.path.read_text(encoding="utf-8").splitlines())
               if isinstance(row.get("failure"), dict) and row["event_type"].startswith("native_cli."))
    assert row["failure"]["facts"]["stopped_by"] == "not_recorded" and row["failure"]["facts"]["signal"] == 9, row


@POSIX
def test_a_real_codex_that_prints_its_failed_turn_and_exits_by_itself_was_not_stopped_by_ar(tmp_path):
    """Review round (7), the reverse: the CLI ends its own process right after its failed turn. Which comes first,
    its exit or AR's signal, is real timing; either way the row says the truth about it."""
    adapter, log = _codex(tmp_path, 'print(json.dumps({"type": "turn.failed", "error": {"message": "x"}}), '
                                    'flush=True)\nsys.exit(1)\n')
    with pytest.raises(ModelProviderError) as failed:
        adapter.execute(_request())
    assert failed.value.code == "provider_failed"
    row, = _rows(log, "native_cli.response_error")
    facts = row["failure"]["facts"]
    assert (facts["stopped_by"], facts.get("signal")) in (("not_by_ar", None), ("provider_failed", 15)), facts
    assert (facts["returncode"] == 1) == (facts["stopped_by"] == "not_by_ar"), facts


@pytest.mark.parametrize("stop, watch_reason, cause, limit", [
    ("native_cli_watch_stopped", "gone_quiet", None, "quiet"),
    ("native_cli_watch_stopped", "no_start", None, "first_event"),
    ("native_cli_cancelled", None, "workflow_deadline", "workflow_deadline"),
    ("native_cli_cancelled", None, "user_cancelled", None),
    ("native_cli_provider_failed", None, None, None),
    ("native_cli_timeout", None, None, "call_seconds"),
])
def test_a_limit_is_always_a_limit_s_name(stop, watch_reason, cause, limit):
    """Review round (8): the real _failure_block; a stop that is no limit gets none."""
    error = ModelProviderError("timeout" if stop.endswith("timeout") else "provider_failed", "x")
    error.watch_reason = watch_reason
    process = NS(stop_reason=stop, cancel_cause=cause, returncode=-15)
    facts = native._failure_block(error, process, "A call failed", {})["failure"]["facts"]
    assert facts.get("limit") == limit and facts["stopped_by"] == stop.removeprefix("native_cli_")


@pytest.mark.parametrize("run, stopped_by, signal", [
    ({"returncode": 3}, "not_by_ar", None),
    ({"returncode": -9}, "not_recorded", 9),
    ({"returncode": 137}, "not_recorded", 9),
    ({"returncode": -15, "stopped_by": "looping"}, "looping", 15),
    ({"returncode": -15, "stopped_by": "workflow_deadline"}, "workflow_deadline", 15),
])
def test_a_job_s_end_row_says_not_by_ar_only_for_a_plain_exit(run, stopped_by, signal):
    facts = fab._run_failure({"code": "job_failed", **run})["failure"]["facts"]
    assert facts["stopped_by"] == stopped_by and facts.get("signal") == signal
    assert facts.get("limit") == {"looping": "loop_repeats", "workflow_deadline": "workflow_deadline"}.get(stopped_by)


def test_logging_never_replaces_the_context_phase_s_error(tmp_path, monkeypatch):
    """Review round (10)."""
    from agent_rocko import log_failure

    def broken(*args, **kwargs):
        raise RuntimeError("the failure block broke")

    monkeypatch.setattr(log_failure, "failure_fields", broken)
    runner = NS(debug_log=OperationDebugLog(tmp_path / "logs"),
                workload=NS(operation_id="op-1", workload_id="w-1", lease_id="l-1"))
    runner._emit = functools.partial(MediatedModelToolTurnRunner._emit, runner)

    def fails():
        raise ModelProviderError("context_budget_exhausted", "no room")

    with pytest.raises(ModelProviderError) as raised:
        MediatedModelToolTurnRunner._context_call(runner, "run-1", 2, "prompt_budget", fails)
    assert raised.value.code == "context_budget_exhausted"


def test_the_repeat_guard_keys_a_digest_moves_expired_counts_and_bounds_formatting(tmp_path, monkeypatch):
    """Review round (9): on the real handler and a real log."""
    import logging
    from agent_rocko import operation_debug_log as odl
    now = [1000.0]
    monkeypatch.setattr(odl.time, "monotonic", lambda: now[0])
    log = OperationDebugLog(tmp_path / "logs")
    handler = odl.OperationLogHandler(log)
    formatted = []

    class Counted(dict):
        def __str__(self):
            formatted.append(1)
            return "x"

    def line(message, args=None, lineno=7):
        record = logging.LogRecord("agent_rocko.test", logging.WARNING, __file__, lineno, message, args, None)
        handler.handle(record)

    head = "a" * odl.LOGGING_KEY_CHARS
    line(head + "1")
    line(head + "2")  # The same key: counted, not written.
    assert len(_rows(log, odl.LOGGING_EVENT_TYPE)) == 1
    assert len(handler._places) == 1 and all(len(key[2]) == 32 for key in handler._places)
    now[0] += odl.LOGGING_REPEAT_SECONDS + 1  # The entry expires: its count moves to the place's total.
    line("another message")
    rows = _rows(log, odl.LOGGING_EVENT_TYPE)
    assert rows[-1]["details"]["repeats_not_written"] == 1, rows[-1]
    for number in range(odl.LOGGING_FORMATS_PER_PLACE + 50):
        line("busy %s", (Counted(),), lineno=9)
    # One row; the rest are repeats of it, formatted up to the place's bound and only counted past it.
    assert len(formatted) == odl.LOGGING_FORMATS_PER_PLACE, "past the bound a line is not formatted"
    now[0] += odl.LOGGING_REPEAT_SECONDS + 1
    line("busy again", lineno=9)
    assert _rows(log, odl.LOGGING_EVENT_TYPE)[-1]["details"]["repeats_not_written"] == \
        odl.LOGGING_FORMATS_PER_PLACE + 50 - 1


def test_the_repeat_guard_s_maps_stay_bounded_and_keep_evicted_counts(tmp_path, monkeypatch):
    import logging
    from agent_rocko import operation_debug_log as odl
    monkeypatch.setattr(odl, "LOGGING_PLACES_KEPT", 4)
    log = OperationDebugLog(tmp_path / "logs")
    handler = odl.OperationLogHandler(log)

    def line(message, lineno):
        handler.handle(logging.LogRecord("agent_rocko.test", logging.WARNING, __file__, lineno, message, None, None))

    line("first", 1)
    line("first", 1)  # One count on place 1.
    for lineno in range(2, 12):
        line("other", lineno)
    assert len(handler._places) <= 4 and len(handler._busy_places) <= 4
    total = sum(row["details"].get("repeats_not_written", 0) for row in _rows(log, odl.LOGGING_EVENT_TYPE))
    assert total == 1, "the evicted place's count is written on a later row"


@POSIX
@pytest.mark.parametrize("body, stop", [("raise SystemExit(1)", "native_cli_exited"),
                                        ("import time; time.sleep(60)", "native_cli_provider_failed")])
def test_the_failed_turn_stop_is_ar_s_only_when_ar_s_signal_ended_the_process(body, stop):
    """Review round (7), fixed timing: the real lifecycle close on a real child that already exited by itself, and on
    one still running that AR's signal ends."""
    import os
    import subprocess
    import time
    process = subprocess.Popen([sys.executable, "-I", "-c", body], start_new_session=True)
    if stop == "native_cli_exited":
        while native._observe_owned_child_exit(process) is None:
            time.sleep(0.01)
    lifecycle = native._NativeProcessLifecycle(process, None, started_at_ns=time.time_ns())
    lifecycle.stop_reason = "native_cli_provider_failed"  # As the failed-turn branch sets it.
    lifecycle.__exit__(None, None, None)
    assert lifecycle.stop_reason == stop, (process.returncode, os.name)
