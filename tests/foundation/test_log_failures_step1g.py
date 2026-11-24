"""STEP1-G: one counted failure per failed thing on the operation path, by one mark (G-1): a failure's counted row, once
written, marks the error that carries the failure onward; a row further out that logs the same failure passes it on
(log_failure.passed_on_fields). G-2: (a) an own-tools job's end row counts and the supervisor's end row passes it on;
(b) a blocked end and a repeated end of the same round pass on step failures already counted; (c) a model call's
innermost written row counts and the runner's row passes it on. G-4: the log's value conversion never raises on an
object whose str() or repr() raises.

Real paths: AR's real durable workflows (journal, controller, supervisor, broker, recovery) on stand-in routes; in the
"real_child" tests the CLI is a script run as a real child by AR's real job runner in the real sandbox, which kills its
own process with signal 9 (test_died_job_retries_same_route's fixtures). The model-call tests run AR's real mediated
runner in a real workflow; the route's own row is written by the real model_call_watch.record_call. Rows are read from
the operation log file as AR writes it and judged by the readers' own rule (log_failure.failure_of)."""
from __future__ import annotations

import json
import sys

import pytest

from agent_rocko import failure_mark, model_call_watch
from agent_rocko import recursive_operation_supervisor as sup
from agent_rocko.cli_job_fabric import OwnToolsError
from agent_rocko.log_failure import failure_of
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog, activity_detail
from .test_died_job_retries_same_route import _workflow, dying  # noqa: F401  (fixture used by name)
from .test_job_stop_keeps_work import project_area, stand_in  # noqa: F401  (fixtures used by name)
from .test_job_vouched_limit import SANDBOX
from .test_restart_reruns_step import _job_seam
from .test_merge_at_capture_merge1 import job_project  # noqa: F401  (fixture used by name)
from .test_way2_step2_author import owner as owner, authority as authority  # noqa: F401  (fixtures used by name)


def _rows(scenario):
    path = scenario.fabric.operation_log.path
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("{")]


# The rows of the operation path a failed job or model call can write (G-2). Other counted rows a scenario writes
# (its stand-in frame's own failures) are not this failure's and are left out of the count.
OPERATION_PATH = {"cli_job.run.ended", "harness.supervisor.terminal", "workflow.blocked", "model_call.watched",
                  "harness.model_tools.provider.failed", "native_cli.response_error", "native_cli.timeout",
                  "model_call.local_stopped", "cli_job.write_back_refused", "cli_job.run.refused",
                  "harness.supervisor.refused_step.failed", "harness.supervisor.interrupted_step.failed"}


def _counted(rows):
    return [(row["event_type"], failure_of(row)["kind"], failure_of(row)["code"]) for row in rows
            if row["event_type"] in OPERATION_PATH and failure_of(row)]


def _ends(rows):
    """Every supervisor end row: (outcome, passed-on code and kind, or the counted code)."""
    out = []
    for row in rows:
        if row["event_type"] == "harness.supervisor.terminal" and row["outcome"] != "completed":
            details = row["details"]
            out.append((row["outcome"], (details["passed_on_code"], details["passed_on_kind"])
                        if details.get("failure_passed_on") else ("COUNTED", (failure_of(row) or {}).get("code"))))
    return out


@pytest.fixture
def job_log(monkeypatch):
    """The job rows go into the same operation log as the workflow's, as at a real start (serve hands the app's log
    to model_call_watch)."""
    from agent_rocko import log_failure_note

    def use(scenario):
        monkeypatch.setattr(model_call_watch, "_log", scenario.fabric.operation_log)
    sup._COUNTED_STEPS.clear()
    # note_failure writes one row per key a minute; every test's workflow has the same IDs, so each starts fresh.
    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    return use


# --- G-2 (a): the person's own case, through the real job runner and the real supervisor ------------------------------

@SANDBOX
def test_real_child_a_killed_job_counts_once_on_its_end_row_and_the_supervisor_passes_it_on(tmp_path, dying,
                                                                                            monkeypatch, job_log):
    run, _seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies" if n == 1 else "report"),
                     prepare=job_log)
    assert done.result["status"] == "accepted" and done.decisions == [("cli_exit_error", "retry", None)]
    rows = _rows(done.scenario)
    assert _counted(rows) == [("cli_job.run.ended", "process", "cli_exit_error")], _counted(rows)
    ended = next(row for row in rows if row["event_type"] == "cli_job.run.ended" and row["outcome"] == "failed")
    assert failure_of(ended)["facts"]["signal"] == 9
    assert _ends(rows) == [("failed", ("cli_exit_error", "process"))]


@SANDBOX
def test_real_child_two_deaths_and_no_route_left_count_two_and_every_end_of_the_rounds_passes_them_on(
        tmp_path, dying, monkeypatch, job_log):
    """Recovery retries once and then has no route left: the workflow blocks with model_recovery_blocked, a reason of
    the recovery's own, which counts (G-2 b: a block with a reason of its own counts with it)."""
    run, _seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies"), backup=False, prepare=job_log)
    assert done.result["status"] != "accepted"
    rows = _rows(done.scenario)
    assert _counted(rows) == [("cli_job.run.ended", "process", "cli_exit_error")] * 2 + [
        ("workflow.blocked", "unknown", "workflow_blocked")], _counted(rows)
    ends = _ends(rows)
    assert ends and all(end[1] == ("cli_exit_error", "process") for end in ends), ends
    blocked, = [row["details"] for row in rows if row["event_type"] == "workflow.blocked"]
    assert blocked["blocked_reason"] == "model_recovery_blocked" and "failure_passed_on" not in blocked


@SANDBOX
def test_real_child_a_block_whose_only_reason_is_the_counted_job_death_passes_it_on(tmp_path, dying, monkeypatch,
                                                                                    job_log):
    """Recovery answers that this failure is none it can recover (NotRecoverable, one of its own answers; the only
    stand-in here): the workflow blocks on the step's own failure (workload_execution_failed), counted once on the
    job's end row; the supervisor's end and the workflow's blocked row pass it on."""
    from agent_rocko.workflow_failure_recovery import NotRecoverable
    run, _seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)

    def prepare(scenario):
        job_log(scenario)

        def plan(*args, **kwargs):
            raise NotRecoverable("not_recoverable_in_this_test")
        monkeypatch.setattr(scenario.controller.failure_recovery, "plan", plan)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies"), backup=False, prepare=prepare)
    assert done.result["status"] == "blocked" and done.result["reason"] == "workload_execution_failed:wa", (
        done.result["reason"])
    rows = _rows(done.scenario)
    assert _counted(rows) == [("cli_job.run.ended", "process", "cli_exit_error")], _counted(rows)
    assert _ends(rows) and all(end[1] == ("cli_exit_error", "process") for end in _ends(rows)), _ends(rows)
    blocked, = [row["details"] for row in rows if row["event_type"] == "workflow.blocked"]
    assert blocked["blocked_reason"] == "workload_execution_failed"
    assert (blocked["failure_passed_on"], blocked["passed_on_code"], blocked["passed_on_kind"]) == (
        True, "cli_exit_error", "process")


def _not_recoverable(job_log, monkeypatch, *, end_row_fails=False):
    from agent_rocko.operation_debug_log import OperationDebugLogError
    from agent_rocko.workflow_failure_recovery import NotRecoverable

    def prepare(scenario):
        job_log(scenario)
        monkeypatch.setattr(scenario.controller.failure_recovery, "plan",
                            lambda *a, **k: (_ for _ in ()).throw(NotRecoverable("not_recoverable_in_this_test")))
        if end_row_fails:  # The supervisor's end row cannot be written (a real write failure of the log).
            log = scenario.fabric.operation_log
            real = log.emit

            def emit(**row):
                if row.get("event_type") == "harness.supervisor.terminal":
                    raise OperationDebugLogError("the log cannot write")
                return real(**row)
            monkeypatch.setattr(log, "emit", emit)
    return prepare


def _stand_in_death(request, n):
    raise OwnToolsError("cli_exit_error", "a test failure")


def test_a_failure_first_counted_on_the_end_row_is_passed_on_by_the_blocked_row(tmp_path, monkeypatch, job_log):
    """A failure no row further in counted (a stand-in raises the job's error with no end row): the supervisor's end
    row counts it once and keeps its mark; the workflow's blocked row passes it on."""
    done = _workflow(tmp_path, monkeypatch, _stand_in_death, backup=False,
                     prepare=_not_recoverable(job_log, monkeypatch))
    assert done.result["reason"] == "workload_execution_failed:wa"
    rows = _rows(done.scenario)
    assert _counted(rows) == [("harness.supervisor.terminal", "process", "executor_error:cli_exit_error")]
    blocked, = [row["details"] for row in rows if row["event_type"] == "workflow.blocked"]
    assert (blocked["failure_passed_on"], blocked["passed_on_code"]) == (True, "executor_error:cli_exit_error")


def test_unchanged_with_no_row_that_counted_the_failure_the_blocked_row_counts(tmp_path, monkeypatch, job_log):
    """Unchanged behaviour (it passes without STEP1-G). In doubt it counts: the end row could not be written, so
    nothing counted the failure, and the blocked row counts it."""
    done = _workflow(tmp_path, monkeypatch, _stand_in_death, backup=False,
                     prepare=_not_recoverable(job_log, monkeypatch, end_row_fails=True))
    assert done.result["reason"] == "workload_execution_failed:wa"
    assert _counted(_rows(done.scenario)) == [("workflow.blocked", "unknown", "workflow_blocked")]


@SANDBOX
def test_real_child_unchanged_a_job_row_that_could_not_be_written_leaves_the_end_row_counting(
        tmp_path, dying, monkeypatch):
    """Unchanged behaviour (it passes without STEP1-G): a job row that could not be written leaves no mark, and the
    end row counts the failure."""
    class Broken:
        def emit(self, **row):
            raise OSError("the disk is full")
    sup._COUNTED_STEPS.clear()
    run, _seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies" if n == 1 else "report"),
                     prepare=lambda scenario: monkeypatch.setattr(model_call_watch, "_log", Broken()))
    assert done.result["status"] == "accepted"
    rows = _rows(done.scenario)
    assert _counted(rows) == [("harness.supervisor.terminal", "process", "executor_error:cli_exit_error")]


def test_unchanged_a_job_s_failure_raised_with_no_end_row_counts_once_on_the_end_row(tmp_path, monkeypatch, job_log):
    """Behaviour as before STEP1-G (it passes without it): a failure no row further in counted counts on the end row,
    once. The mark's way to the end row is proven by the real-child killed-job test above, which fails without it."""
    def wa(request, n):
        if n == 1:
            raise OwnToolsError("cli_exit_error", "a test failure")
    done = _workflow(tmp_path, monkeypatch, wa, prepare=job_log)
    assert done.result["status"] == "accepted"
    assert _counted(_rows(done.scenario)) == [
        ("harness.supervisor.terminal", "process", "executor_error:cli_exit_error")]


# --- G-2 (c): a model call with no CLI job, through AR's real mediated runner -----------------------------------------

def _route_fails(*, watched: bool, code="provider_server_error", status=503):
    """Step wa's model call fails on its route, every try. `watched`: the route's own row is written first, by the
    real model_call_watch.record_call, as the HTTP and native CLI routes write it at a call's end."""
    def wa(request, n):
        error = ModelProviderError(code, "the provider failed", status_code=status)
        if watched:
            watch = model_call_watch.CallWatch(model_call_watch.HOSTED_LIMITS)
            model_call_watch.record_call(watch, provider_id="model-route:worker", request_id=request.request_id,
                                         error=error)
        raise error
    return wa


@pytest.mark.parametrize("watched", [True, False], ids=["route_row_first", "no_route_row"])
def test_a_failed_model_call_in_a_workflow_counts_once_per_failed_call(tmp_path, monkeypatch, job_log, watched):
    done = _workflow(tmp_path, monkeypatch, _route_fails(watched=watched), own=False, prepare=job_log)
    rows = _rows(done.scenario)
    counted = _counted(rows)
    assert done.tries and len(counted) == len(done.tries), (counted, done.tries)
    if watched:
        assert {event for event, _, _ in counted} == {"model_call.watched"}, counted
        assert all(failure_of(row)["facts"]["http_status"] == 503 for row in rows
                   if row["event_type"] == "model_call.watched")
        assert all(end[1] == ("provider_server_error", "provider") for end in _ends(rows)), _ends(rows)
    else:
        assert {event for event, _, _ in counted} == {"harness.supervisor.terminal"}, counted
    assert all(kind == "provider" and code.endswith("provider_server_error") for _, kind, code in counted), counted


@pytest.mark.parametrize("watched,code", [(True, "provider_server_error"), (False, "provider_server_error"),
                                          (True, "vision_unavailable")],
                         ids=["route_row_first", "no_route_row", "route_row_first_code_the_runner_rewrites"])
def test_the_real_mediated_runner_s_failed_turn_counts_once_and_its_mark_reaches_the_end_row(tmp_path, monkeypatch,
                                                                                             watched, code):
    """Review H3: the runner's capture writes an unlisted code (vision_unavailable) as provider_failed; its row still
    passes on the route row's count, as the error itself carries the marked code."""
    from types import SimpleNamespace
    from . import test_log_failures_step1d as d1
    from .test_mediated_task_budget import _request
    from .test_mediated_tool_execution import _ScriptedProvider
    error = ModelProviderError(code, "the provider failed", status_code=503)

    def scripted(route, responses):
        provider = _ScriptedProvider(route, [error])
        provider.context_tokens = 16384
        if watched:  # The route's own row first, by the real record_call, as a route writes it at the call's end.
            real = provider.execute

            def execute(request, **options):
                model_call_watch.record_call(model_call_watch.CallWatch(model_call_watch.HOSTED_LIMITS),
                                             provider_id=route.provider_id, request_id=request.request_id, error=error)
                return real(request, **options)
            provider.execute = execute
        return provider
    log = d1._Log(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    monkeypatch.setattr(d1, "_scripted", scripted)
    runner = d1._composition(tmp_path, log, []).runner
    with pytest.raises(ModelProviderError) as raised:
        runner.run(_request())
    assert raised.value is error
    counted = _counted(log.rows)
    first = "model_call.watched" if watched else "harness.model_tools.provider.failed"
    assert [(event, found) for event, _, found in counted] == [(first, code)], counted
    kind = counted[0][1]
    failed_turn = log.kind("harness.model_tools.provider.failed")[-1]["details"]
    assert failed_turn.get("failure_passed_on", False) is watched
    if watched:
        assert failed_turn["passed_on_code"] == code
    # The supervisor keeps the mark for the step whose reason names this cause, and its end row passes it on.
    sup._COUNTED_STEPS.clear()
    reason = "executor_error:" + code
    sup._keep_counted(("op-1", 7, "wa", 1, reason), raised.value, "executor")
    step = SimpleNamespace(workload_id="wa", state="failed", attempt=1, failure_reason=reason, updated_at_ns=1)
    snapshot = SimpleNamespace(workloads=(step,), created_at_ns=7)
    end = sup._terminal_failure("failed", None, snapshot, {}, counted=sup._counted_steps("op-1", snapshot))
    assert (end["failure_passed_on"], end["passed_on_code"], end["passed_on_kind"]) == (True, code, kind)
    sup._COUNTED_STEPS.clear()


@pytest.mark.skipif(sys.platform != "linux", reason="Managed child observation requires Linux containment")
def test_real_child_a_native_cli_failure_counts_on_its_own_row_and_the_watched_row_passes_it_on(
        tmp_path, monkeypatch):
    """AR's real native CLI route (the Codex adapter) with a real child that reports a failed turn: the route's own
    row (native_cli.response_error) counts and marks the error; the watched row at the call's end passes it on."""
    from dataclasses import replace
    from agent_rocko import native_cli_provider as native
    from .test_native_cli_provider import _request
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    value = native.CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                        timeout_seconds=5, operation_log=log)
    event = {"type": "turn.failed", "error": {"message": "private-canary"}}
    monkeypatch.setattr(value, "_command", lambda *_: [
        sys.executable, "-c", f"import time; print({json.dumps(event)!r}, flush=True); time.sleep(20)"])
    with pytest.raises(ModelProviderError) as caught:
        value.execute(replace(_request(), stream=True), on_stream_event=lambda _: None)
    rows = [json.loads(line) for line in (tmp_path / "logs" / "operations.jsonl").read_text().splitlines()]
    assert _counted(rows) == [("native_cli.response_error", "provider", "provider_failed")], _counted(rows)
    watched = [row for row in rows if row["event_type"] == "model_call.watched"]
    assert watched and watched[-1]["details"]["failure_passed_on"] is True
    assert failure_mark.mark_of(caught.value) == ("provider_failed", "provider")


@pytest.mark.skipif(sys.platform != "linux", reason="Managed child observation requires Linux containment")
def test_real_child_two_failed_calls_on_the_real_native_adapter_raise_two_objects_and_count_twice(
        tmp_path, monkeypatch):
    """Review H4: a mark speaks only for its own error object; no provider keeps one past its call. Two failed calls
    on one real adapter raise two objects, and each call's own row counts."""
    from dataclasses import replace
    from agent_rocko import native_cli_provider as native
    from .test_native_cli_provider import _request
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    value = native.CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                        timeout_seconds=5, operation_log=log)
    event = {"type": "turn.failed", "error": {"message": "private-canary"}}
    monkeypatch.setattr(value, "_command", lambda *_: [
        sys.executable, "-c", f"import time; print({json.dumps(event)!r}, flush=True); time.sleep(20)"])
    raised = []
    for _ in range(2):
        with pytest.raises(ModelProviderError) as caught:
            value.execute(replace(_request(), stream=True), on_stream_event=lambda _: None)
        raised.append(caught.value)
    assert raised[0] is not raised[1]
    rows = [json.loads(line) for line in (tmp_path / "logs" / "operations.jsonl").read_text().splitlines()]
    assert _counted(rows) == [("native_cli.response_error", "provider", "provider_failed")] * 2, _counted(rows)


@pytest.mark.skipif(sys.platform != "linux", reason="Managed child observation requires Linux containment")
def test_real_child_a_failed_cli_route_call_in_a_workflow_counts_once_and_its_mark_reaches_the_end_rows_by_itself(
        tmp_path, monkeypatch, job_log):
    """Review H14 (ii): AR's real native CLI route (the Codex adapter, a real child that reports a failed turn) as a
    workflow step's model call, the real supervisor and workflow: no table filled and no row written by the test. The
    route's own row counts each failed try once and its mark reaches every end row of the rounds by itself. (A plain
    workflow step's call does not go through the mediated runner; its own row is proven with the runner above.)"""
    from dataclasses import replace
    from agent_rocko import native_cli_provider as native
    from .test_native_cli_provider import _request
    route = []
    event = {"type": "turn.failed", "error": {"message": "private-canary"}}

    def prepare(scenario):
        job_log(scenario)
        value = native.CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                            timeout_seconds=5, operation_log=scenario.fabric.operation_log)
        monkeypatch.setattr(value, "_command", lambda *_: [
            sys.executable, "-c", f"import time; print({json.dumps(event)!r}, flush=True); time.sleep(20)"])
        route.append(value)

    def wa(request, n):
        route[0].execute(replace(_request(), stream=True), on_stream_event=lambda _: None)
    done = _workflow(tmp_path, monkeypatch, wa, own=False, prepare=prepare)
    rows = _rows(done.scenario)
    counted = [row for row in _counted(rows) if row[0] != "workflow.blocked"]
    assert done.tries and counted == [("native_cli.response_error", "provider", "provider_failed")] * len(done.tries), (
        counted, done.tries)
    ends = _ends(rows)
    assert ends and all(end[1][0] != "COUNTED" for end in ends), ends


def test_a_capture_clash_s_error_carries_its_failed_end_row_s_mark(job_project, monkeypatch, tmp_path):
    """Review H7: the clash's failed end row counts it; the step's error carries that row's mark."""
    from agent_rocko import cli_job_fabric as fab
    from .test_job_stop_keeps_work import _fake_job, _seam
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    run, _ = _seam(job_project, monkeypatch.setattr, job=_fake_job(edit="print('two')\n"))
    monkeypatch.setattr(fab, "capture", lambda fabric, **values: {
        "included": [{"path": "app.py", "change": "modified", "how": "marked"}], "outside": [],
        "clashes": [{"path": "app.py", "change": "modified", "marks": True}],
        "counts": {"marked": 1}, "written": []})
    with pytest.raises(OwnToolsError) as caught:
        run()
    rows = [json.loads(line) for line in (tmp_path / "logs" / "operations.jsonl").read_text().splitlines()]
    ended = [row for row in rows if row["event_type"] == "cli_job.run.ended"][-1]
    assert failure_of(ended)["code"] == "capture_clash"
    assert failure_mark.mark_of(caught.value) == ("capture_clash", failure_of(ended)["kind"])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX self-build author frame")
def test_a_refused_self_build_author_s_error_carries_its_refused_row_s_mark(owner, tmp_path, monkeypatch):
    """Review H8: the seal's refusal row counts it; the step's error carries that row's mark."""
    from .test_way2_step2_author import VALUE, _stand_in_job, _step
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    job, _ = _stand_in_job(files={"src/agent_rocko/value.py": VALUE})
    error, _, _, _ = _step(owner, tmp_path, monkeypatch, job=job)
    rows = [json.loads(line) for line in (tmp_path / "logs" / "operations.jsonl").read_text().splitlines()]
    refused = [row for row in rows if row["event_type"] == "cli_job.run.refused"][-1]
    assert failure_of(refused)["code"] == error.code == "self_build_job_refused"
    assert failure_mark.mark_of(error) == ("self_build_job_refused", failure_of(refused)["kind"])


def test_a_refusal_s_row_holds_the_reason_and_the_job_s_end_row_passes_it_on(tmp_path, monkeypatch):
    """Review H9: the refusal before capture is counted on its own row; the job's end row of the same code passes it
    on when that row was written, and counts when it was not; the step's error carries the refusal row's mark."""
    from agent_rocko import cli_job_fabric as fab
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    refused = fab._refused_row("before_capture", (fab.GRANT_GONE, "revoked", "words", 1), workflow_id="wf",
                               workload_id="wa", run_number=1)
    held = failure_of(refused)
    assert held is not None and held["code"] == fab.GRANT_GONE
    run = {"ok": False, "code": fab.GRANT_GONE, "job_root": str(tmp_path / "job-1"), "request_id": "r",
           "workflow": "wf", "operation": "wa"}
    ended = fab._run_row("cli_job.run.ended", "An own-tools CLI job ended", dict(run), "failed", passes_on=refused)
    assert (ended["details"]["failure_passed_on"], ended["details"]["passed_on_code"]) == (True, fab.GRANT_GONE)
    alone = fab._run_row("cli_job.run.ended", "An own-tools CLI job ended", dict(run), "failed", passes_on=None)
    assert failure_of(alone)["code"] == fab.GRANT_GONE
    error = OwnToolsError(fab.GRANT_GONE, "x")
    fab._counted(error, refused)
    assert failure_mark.mark_of(error) == (fab.GRANT_GONE, held["kind"])


def test_a_local_stop_s_readable_row_passes_on_the_watched_row_of_its_call(tmp_path, monkeypatch):
    """Review H10: a local route's call the watch ended: the watched row counts, the stop's readable row passes it
    on; when the watched row could not be written, the stop's row counts."""
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)

    def stop():
        error = ModelProviderError("timeout", "the call went quiet")
        error.watch_reason = "gone_quiet"
        model_call_watch.record_call(model_call_watch.CallWatch(model_call_watch.LOCAL_LIMITS),
                                     provider_id="local:model", request_id="r", error=error, local=True)

    def rows():
        return [json.loads(line) for line in (tmp_path / "logs" / "operations.jsonl").read_text().splitlines()]
    stop()
    assert [event for event, _, _ in _counted(rows())] == ["model_call.watched"], _counted(rows())
    stopped = [row for row in rows() if row["event_type"] == "model_call.local_stopped"]
    assert stopped and stopped[-1]["details"]["failure_passed_on"] is True
    real = log.emit

    def emit(**row):
        if row.get("event_type") == "model_call.watched":
            raise OSError("the log cannot write")
        return real(**row)
    monkeypatch.setattr(log, "emit", emit)
    stop()
    assert [event for event, _, _ in _counted(rows())] == ["model_call.watched", "model_call.local_stopped"]


def test_a_step_the_supervisor_failed_after_a_restart_is_counted_on_its_own_row_and_passed_on_at_the_end():
    """Review H11: the supervisor's own row of a step it failed after a restart (a job the restart ended) counts it
    and keeps its mark for the step, so the end row passes it on."""
    from types import SimpleNamespace
    sup._COUNTED_STEPS.clear()
    step = SimpleNamespace(workload_id="wa", state="failed", attempt=1, updated_at_ns=1,
                           failure_reason="executor_error:provider_server_error")
    snapshot = SimpleNamespace(workloads=(step,), created_at_ns=7)
    row = {"event_type": "harness.supervisor.interrupted_step.failed", "outcome": "failed",
           "details": {"workload_id": "wa", "attempt": 1, "code": "provider_server_error", "lease_status": "released"}}
    held = failure_of(row)
    assert held is not None
    assert "failure_passed_on" not in sup._terminal_failure("failed", None, snapshot, {},
                                                             counted=sup._counted_steps("op", snapshot))
    sup._keep_step_row("op", snapshot, "wa", row)
    end = sup._terminal_failure("failed", None, snapshot, {}, counted=sup._counted_steps("op", snapshot))
    assert (end["failure_passed_on"], end["passed_on_code"]) == (True, held["code"])
    sup._COUNTED_STEPS.clear()


def test_a_blocked_end_with_ready_work_left_unevaluated_counts_the_stall():
    """Review H13: a blocked end passes on the counted failed steps only when they are its whole cause; with ready
    work the last admission left unevaluated it counts."""
    from types import SimpleNamespace
    sup._COUNTED_STEPS.clear()
    marked = OwnToolsError("cli_exit_error", "died")
    failure_mark.written(marked, **ROW)
    step = SimpleNamespace(workload_id="wa", state="failed", attempt=1, updated_at_ns=1,
                           failure_reason="executor_error:cli_exit_error")
    snapshot = SimpleNamespace(workloads=(step,), created_at_ns=7)
    sup._keep_counted(sup._step_key("op", snapshot, step), marked, "executor")
    counted = sup._counted_steps("op", snapshot)
    assert sup._terminal_failure("blocked", None, snapshot, {}, counted=counted)["failure_passed_on"] is True
    stalled = sup._terminal_failure("blocked", None, snapshot, {}, counted=counted, stalled=True)
    assert "failure_passed_on" not in stalled
    assert failure_of({"event_type": "harness.supervisor.terminal", "outcome": "blocked", "details": stalled})
    sup._COUNTED_STEPS.clear()


# --- G-1: the mark itself ---------------------------------------------------------------------------------------------

ROW = {"event_type": "cli_job.run.ended", "outcome": "failed",
       "details": {"failure": {"kind": "process", "code": "cli_exit_error", "facts": {}}}}


def test_a_wrapped_error_keeps_its_mark_and_a_new_error_with_the_same_code_has_none():
    inner = OwnToolsError("cli_exit_error", "died")
    failure_mark.written(inner, **ROW)
    assert failure_mark.mark_of(inner) == ("cli_exit_error", "process")
    try:
        try:
            raise inner
        except OwnToolsError as error:
            raise ModelProviderError("cli_exit_error", "wrapped") from error
    except ModelProviderError as wrapped:
        assert failure_mark.mark_of(wrapped) == ("cli_exit_error", "process")
        outer = failure_mark.passing_on(wrapped, event_type="harness.model_tools.provider.failed", outcome="failed",
                                        details={"error_code": "cli_exit_error"})
        assert outer["failure_passed_on"] is True
        # Review H3: a row writing another code for this same error (its own code is the mark's) passes it on.
        rewritten = failure_mark.passing_on(wrapped, event_type="harness.model_tools.provider.failed",
                                            outcome="failed", details={"error_code": "provider_failed"})
        assert (rewritten["failure_passed_on"], rewritten["passed_on_code"]) == (True, "cli_exit_error")
    try:
        try:
            raise inner
        except OwnToolsError as error:
            raise ModelProviderError("provider_failed", "a failure of its own") from error
    except ModelProviderError as other_wrap:
        other = failure_mark.passing_on(other_wrap, event_type="harness.model_tools.provider.failed",
                                        outcome="failed", details={"error_code": "provider_failed"})
        assert "failure_passed_on" not in other, "a wrap with another code of its own counts"
    assert failure_mark.mark_of(OwnToolsError("cli_exit_error", "another")) is None
    implicit = ModelProviderError("cli_exit_error", "x")
    implicit.__context__ = inner  # Only an explicit wrap (`from`) carries the mark.
    assert failure_mark.mark_of(implicit) is None


def test_the_mark_is_set_only_for_a_counted_row_with_the_error_s_own_code_and_never_raises():
    error = ModelProviderError("provider_failed", "x")
    failure_mark.written(error, **ROW)
    assert failure_mark.mark_of(error) is None, "the row's code is not the error's own"
    unstated = RuntimeError("x")
    failure_mark.written(unstated, event_type="a.thing.failed", outcome="failed", details={})
    assert failure_mark.mark_of(unstated) is None, "no code of AR's own"
    ok = ModelProviderError("cli_exit_error", "x")
    failure_mark.written(ok, event_type="cli_job.run.ended", outcome="completed", details={})
    assert failure_mark.mark_of(ok) is None, "a row that does not count leaves no mark"

    class Frozen(Exception):
        __slots__ = ()

        def __setattr__(self, name, value):
            raise AttributeError(name)
    frozen = Frozen()  # Review H14 (i): one instance, written and then read.
    failure_mark.written(frozen, **ROW)
    assert failure_mark.mark_of(frozen) is None
    failure_mark.carried(frozen, ok)
    assert failure_mark.passing_on(object(), event_type="x.failed", outcome="failed", details={"a": 1}) == {"a": 1}


WATCHED = {"event_type": "model_call.watched", "outcome": "SomeClassError", "details": {"error_code": "SomeClassError"}}
RUNNER = {"event_type": "harness.model_tools.provider.failed", "outcome": "failed",
          "details": {"error_code": "provider_failed"}}


def test_an_error_with_no_code_passes_on_only_a_mark_on_itself():
    """Review H12: the watched row writes a code-less error's class name and marks it; the runner's row
    (provider_failed) passes it on, as the mark is on that very object. Through a wrap a code-less error does not."""
    class SomeClassError(Exception):
        pass
    error = SomeClassError("x")
    failure_mark.written(error, **WATCHED)
    mark = failure_mark.mark_of(error)
    assert mark is not None and mark[0] == "SomeClassError"
    assert failure_mark.passing_on(error, **RUNNER)["failure_passed_on"] is True
    try:
        try:
            raise error
        except SomeClassError as inner:
            raise RuntimeError("another") from inner
    except RuntimeError as wrapped:
        assert "failure_passed_on" not in failure_mark.passing_on(wrapped, **RUNNER)


class _Coded(Exception):
    """A layer's own error with a code of its own (as an application service error)."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def test_a_translation_carries_the_mark_under_its_own_code_and_only_on_itself():
    """Review H15: carried(new, old) lets new's rows pass the failure on under another code; an uncarried wrap with
    another code still counts; nothing is carried from an unmarked error; a further wrap must carry it again; a row
    of the outer code does not overwrite a carried mark."""
    inner = OwnToolsError("cli_exit_error", "died")
    failure_mark.written(inner, **ROW)
    chat_row = {"event_type": "capability.stream.rejected", "outcome": "rejected",
                "details": {"error_code": "orchestrators.chat.conflict"}}

    def wrap(new, old):
        try:
            try:
                raise old
            except Exception as error:
                raise new from error
        except Exception as raised:
            return raised
    translated = wrap(_Coded("orchestrators.chat.conflict"), inner)
    plain = wrap(_Coded("orchestrators.chat.conflict"), inner)
    failure_mark.carried(translated, inner)
    passed = failure_mark.passing_on(translated, **chat_row)
    assert (passed["failure_passed_on"], passed["passed_on_code"]) == (True, "cli_exit_error")
    assert "failure_passed_on" not in failure_mark.passing_on(plain, **chat_row)
    failure_mark.written(translated, **chat_row)
    assert failure_mark.mark_of(translated) == ("cli_exit_error", "process")
    unmarked = _Coded("orchestrators.chat.conflict")
    failure_mark.carried(unmarked, OwnToolsError("cli_exit_error", "never counted"))
    assert failure_mark.mark_of(unmarked) is None
    further = wrap(_Coded("orchestrators.chat.conflict"), translated)
    assert failure_mark.mark_of(further) is None
    assert "failure_passed_on" not in failure_mark.passing_on(further, **chat_row)


def test_the_supervisor_keeps_a_mark_only_for_the_cause_its_step_names():
    sup._COUNTED_STEPS.clear()
    marked = OwnToolsError("cli_exit_error", "died")
    failure_mark.written(marked, **ROW)
    sup._keep_counted(("op", 7, "wa", 1, "executor_error:cli_exit_error"), marked, "executor")
    sup._keep_counted(("op", 7, "wb", 1, "executor_error:task_timeout"), marked, "executor")
    sup._keep_counted(("op", 7, "wc", 1, "executor_error:cli_exit_error"), OwnToolsError("cli_exit_error", "x"),
                      "executor")
    assert sup._COUNTED_STEPS == {("op", 7, "wa", 1, "executor_error:cli_exit_error"): ("cli_exit_error", "process")}
    sup._COUNTED_STEPS.clear()


def test_a_new_failure_with_no_mark_removes_an_old_entry_of_its_key():
    """Review H2: an old entry never speaks for a new failure under the same key (operation, its creation time, step,
    attempt, reason); another creation time of the same operation id is another key."""
    sup._COUNTED_STEPS.clear()
    marked = OwnToolsError("cli_exit_error", "died")
    failure_mark.written(marked, **ROW)
    key = ("op", 7, "wa", 1, "executor_error:cli_exit_error")
    sup._keep_counted(key, marked, "executor")
    sup._keep_counted(("op", 8, "wa", 1, "executor_error:cli_exit_error"), OwnToolsError("cli_exit_error", "x"),
                      "executor")
    assert key in sup._COUNTED_STEPS
    sup._keep_counted(key, OwnToolsError("cli_exit_error", "a new failure"), "executor")
    assert sup._COUNTED_STEPS == {}


def test_a_counting_end_row_keeps_a_mark_for_every_failed_step_it_stands_for():
    """Review H1: two independent failed steps, no row further in: the end row that counts keeps each step's own
    code (kind as the row counted), so the round's repeated end and the blocked row pass both on; it carries how many
    steps failed on their own."""
    from types import SimpleNamespace
    sup._COUNTED_STEPS.clear()
    steps = (SimpleNamespace(workload_id="wa", state="failed", attempt=1, updated_at_ns=1,
                             failure_reason="executor_error:cli_exit_error"),
             SimpleNamespace(workload_id="wb", state="failed", attempt=1, updated_at_ns=2,
                             failure_reason="executor_error:task_timeout"),
             SimpleNamespace(workload_id="wc", state="failed", attempt=1, updated_at_ns=3,
                             failure_reason="dependency_failed"))
    snapshot = SimpleNamespace(workloads=steps, created_at_ns=7)
    assert sup._failed_count(snapshot) == {"failed_workload_count": 2}
    first = sup._terminal_failure("failed", None, snapshot, {}, counted=sup._counted_steps("op", snapshot))
    assert "failure_passed_on" not in first and first["first_failed_workload_id"] == "wa"
    kind = failure_of({"event_type": "harness.supervisor.terminal", "outcome": "failed", "details": first})["kind"]
    sup._keep_end("op", snapshot, "failed", first)
    assert sup._counted_steps("op", snapshot) == {"wa": ("executor_error:cli_exit_error", kind),
                                                 "wb": ("executor_error:task_timeout", kind)}
    again = sup._terminal_failure("failed", None, snapshot, {}, counted=sup._counted_steps("op", snapshot))
    assert (again["failure_passed_on"], again["passed_on_code"]) == (True, "executor_error:cli_exit_error")
    assert sup.counted_end("op", snapshot)["failure_passed_on"] is True
    sup._COUNTED_STEPS.clear()


# --- G-4: the log's value conversion never raises ---------------------------------------------------------------------

class _Unprintable(ValueError):
    def __str__(self):
        raise RuntimeError("no text")

    def __repr__(self):
        raise RuntimeError("no text")


def test_an_unreadable_non_finite_float_is_the_placeholder_alone(tmp_path):
    """Review H5: a non-finite float subclass whose repr raises is "[UNREADABLE <class>]", not wrapped in
    "[NONFINITE ...]"; a readable one keeps its "[NONFINITE ...]" form."""
    class Odd(float):
        def __repr__(self):
            raise RuntimeError("no text")
    log = OperationDebugLog(tmp_path / "logs")
    log.emit(level="INFO", event_type="test.value", component="test", message="A value",
             details={"odd": Odd("nan"), "plain": float("inf")})
    row = json.loads((tmp_path / "logs" / "operations.jsonl").read_text().splitlines()[-1])
    assert row["details"]["odd"] == "[UNREADABLE Odd]"
    assert row["details"]["plain"] == "[NONFINITE inf]"


def test_a_cause_whose_str_raises_is_logged_with_its_class_and_a_placeholder(tmp_path):
    assert json.loads(activity_detail(_Unprintable())) == {"type": "_Unprintable",
                                                           "message": "[UNREADABLE _Unprintable]"}

    class Key:
        def __str__(self):
            raise RuntimeError("no text")

        def __repr__(self):
            raise RuntimeError("no text")
    log = OperationDebugLog(tmp_path / "logs")
    log.emit(level="INFO", event_type="test.row", component="test", message="A row",
             details={"cause": _Unprintable(), "thing": _Unprintable.__new__(_Unprintable).__class__, Key(): 1,
                      "odd": Key()})
    row = json.loads((tmp_path / "logs" / "operations.jsonl").read_text().splitlines()[-1])
    assert row["details"]["cause"] == {"type": "_Unprintable", "message": "[UNREADABLE _Unprintable]"}
    assert row["details"]["[UNREADABLE Key]"] == 1 and row["details"]["odd"] == "[UNREADABLE Key]"


def test_the_log_s_exception_row_takes_such_an_error_with_its_class_and_the_placeholder(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    log.exception(event_type="test.failed", component="test", message="A step failed", error=_Unprintable())
    row = json.loads((tmp_path / "logs" / "operations.jsonl").read_text().splitlines()[-1])
    assert row["details"]["exception"]["type"] == "_Unprintable"
    assert row["details"]["exception"]["message"] == "[UNREADABLE _Unprintable]"


def test_the_chat_s_own_failure_path_completes_with_such_a_cause(tmp_path, monkeypatch):
    from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    worker = _ToolExecutor([("Must not run.", ())])
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, worker)

    def refuse(*_args, **_kwargs):
        raise _Unprintable()
    monkeypatch.setattr("agent_rocko.orchestrator_fabric.compose_mediated_harness_operation", refuse)
    with pytest.raises(ModelHarnessRuntimeError) as failure:
        fabric.chat(capsule_id="rocko", request_id="unprintable-cause", prompt="Check health.")
    assert isinstance(failure.value.__cause__, _Unprintable)
    rows = [json.loads(line) for line in (tmp_path / "logs/operations.jsonl").read_text().splitlines()]
    record = next(row for row in reversed(rows) if row["event_type"] == "orchestrator.chat.failed")
    assert json.loads(record["details"]["failure_detail"]) == {"type": "_Unprintable",
                                                                "message": "[UNREADABLE _Unprintable]"}
