"""Source322a (baby step 5, after TRIAL23C): a workflow that is stopped while one of its own-tools jobs is still running
tells the lead what that job kept.

TRIAL23C on the live install: a person pressed the workflow's Cancel 11 seconds into a worker's job. The job ended
0.79 s later with a patch of 2 files kept, and the lead then told the person "There is no patch". The stopped jobs were
looked up in one place only, the workflow's finish. A person's Cancel has no finish (the journal records the cancel
itself), so no look was taken at all. At the workflow's limit or its caller's signal there is a finish, but it comes
as soon as the stop is recorded, and only a job whose row already has its end counted. Now a look is not saved while
a job of the workflow has no end, and the look is taken when the workflow's completion is written, which is only after
its work has let go of its resources. One read of each step's record gives both the stopped runs and those with no end.

The three "real child" tests run the stand-in CLI as a real child process in the real job sandbox, through AR's own
worker step (its area, record, copy, job runner, watch and diff step), inside a step of a real workflow (journal,
controller, supervisor, lease broker, completion notice). The others write rows into AR's own record of a step with
AR's own functions. No test opens or reads a login file.
"""
from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    _fresh_lock_proof, _job_processes, _markers, _real, _runs, _until, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_orchestration_workflow import _payload, _Scenario

KEPT = "its changes so far are kept as a patch (1 file changed)"
NO_END_ONE = ("One own-tools job of this workflow had not recorded its end when this was written. What it kept is in "
              "that job's own record, not in this list. Step: edit.")
NO_END_THREE = ("3 own-tools jobs of this workflow had not recorded their end when this was written. What they kept is "
                "in each job's own record, not in this list. Steps: edit and review.")


def _workflow(tmp_path, root, monkeypatch, job, **policy):
    """A real workflow whose worker `wa` first does `job(cancellation)` with the step's own cancellation signal, once,
    and then answers. Its steps keep their job records under `root`, as steps "edit" and "review" of "exp-1"."""
    workflow = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(workflow.controller)
    plain, began = workflow.worker.execute, threading.Event()

    def execute(request, *, cancellation=None, on_stream_event=None):
        if _payload(request)["assignment"]["workload_id"] == "wa" and not began.is_set():
            began.set()
            job(cancellation)
        return plain(request, cancellation=cancellation, on_stream_event=on_stream_event)
    workflow.worker.execute = execute
    monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: root / "state" / "cli-jobs")
    monkeypatch.setattr(workflow.controller, "_job_steps", lambda config: [("edit", "exp-1"), ("review", "exp-1")])
    workflow.controller.create(
        workflow_id=workflow.workflow_id, owner_capsule_id="rocko", workloads=workflow.workloads,
        policy={"max_workers": 2, **policy}, command_id="create-workflow",
        _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    return SimpleNamespace(workflow=workflow, runtime=runtime, began=began, root=root,
                           journal=workflow.controller._journal(workflow.workflow_id))


def _with_a_real_job(tmp_path, stand_in, monkeypatch, slow_end=0.0, **policy):
    """The worker's job is the stand-in CLI as a real child: it edits a file at once and then only thinks.
    `slow_end`: seconds the job's end takes before its row is written, as reading a large change takes."""
    run, _ = _real(stand_in, monkeypatch)
    if slow_end:
        end_run = fab._end_run

        def slow(*args, **kwargs):
            time.sleep(slow_end)
            return end_run(*args, **kwargs)
        monkeypatch.setattr(fab, "_end_run", slow)
    made = _workflow(tmp_path, stand_in.root, monkeypatch,
                     lambda cancellation: run(prompt="thinks", cancellation=cancellation), **policy)
    made.fake = stand_in.fake
    return made


def _runs_or_none(root):
    try:
        return _runs(root)
    except (OSError, ValueError):
        return None


def _when_the_job_has_worked(made, then):
    """Run `then` on a thread once the job's process is there and has written its edit."""
    def wait():
        assert made.began.wait(120)
        _until(lambda: _job_processes(made.fake) and _runs_or_none(made.root), 120, "the job's process")
        time.sleep(4)  # The stand-in writes its edit at once and then only thinks.
        then()
    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    return thread


def _to_its_completion(made, cancellation=None):
    """Drive the workflow as its coordinator does: a run, then a try at its completion, until the completion is
    written. Nothing here waits for the job: the completion itself must not come before the job's row has its end.
    Returns the workflow as read, the job's row as it was when the completion was written, and the lead's notice."""
    workflow, ends = made.workflow, time.monotonic() + 240
    while True:
        workflow.run(cancellation=cancellation)
        made.runtime._complete(made.journal)
        if made.runtime.completion(workflow.workflow_id) is not None:
            break
        assert time.monotonic() < ends, "the workflow's completion was never written"
        time.sleep(0.1)
    row = _runs(made.root)[0]
    notice = json.loads(made.runtime.completion_notice(workflow.workflow_id).content)
    return workflow.controller.read(workflow.workflow_id), row, notice


def _said_and_kept(made, row, notice, stopped_by, words):
    """The job's side as TRIAL23C had it (stopped, its work kept, nothing left behind), and the one line the lead
    gets for it."""
    assert (row["ended"], row["code"], row["stopped_by"], row["patch_files"]) == (True, "cancelled", stopped_by, 1)
    assert _markers(made.root) == [] and _job_processes(made.fake) == []
    report = notice.get("job_report")
    assert report is not None, "the lead was told nothing about the stopped job"
    assert report["stop_count"] == 1 and "no_end" not in report
    assert report["stops"][0]["line"] == f"The worker job on codex for step edit stopped: {words}. Kept: {KEPT}."
    assert made.workflow.controller.job_report(made.workflow.workflow_id) == report
    assert len(made.workflow.controller.delivery_journal._events("jobreport", made.workflow.workflow_id)) == 1


@SANDBOX
def test_real_child_a_person_s_cancel_while_a_job_runs_reaches_the_lead_with_what_the_job_kept(
        tmp_path, stand_in, monkeypatch):
    """TRIAL23C itself: the workflow's Cancel while the worker's job runs. (Installed code: no look is ever taken.)"""
    made = _with_a_real_job(tmp_path, stand_in, monkeypatch)
    pressed = _when_the_job_has_worked(made, lambda: made.workflow.control("cancel"))
    result, row, notice = _to_its_completion(made)
    pressed.join(10)
    assert (result["status"], result["reason"]) == ("cancelled", "user_cancelled")
    assert notice["completion"]["status"] == "cancelled"
    _said_and_kept(made, row, notice, "user_cancelled", "the person pressed Stop")


@SANDBOX
def test_real_child_the_workflow_s_limit_ending_a_running_job_reaches_the_lead_with_what_the_job_kept(
        tmp_path, stand_in, monkeypatch):
    """The workflow's own time limit ends a job the watch does not vouch for. (Installed code: the finish's look comes
    while the job is still ending. A job that ends at once can win that race, so this one's end is slow.)"""
    real_watch = cli_job_runner.JobWatch

    def unvouched(*args, **kwargs):
        watch = real_watch(*args, **kwargs)
        watch.vouched = lambda: False  # As the limit's own real-child test does: this is about the limit's side.
        return watch
    monkeypatch.setattr(cli_job_runner, "JobWatch", unvouched)
    made = _with_a_real_job(tmp_path, stand_in, monkeypatch, slow_end=3.0, deadline_seconds=30)
    result, row, notice = _to_its_completion(made)
    assert (result["status"], result["reason"]) == ("blocked", "workflow_deadline")
    assert notice["completion"]["status"] == "blocked"
    _said_and_kept(made, row, notice, "workflow_deadline", "the workflow's time limit ended it")


@SANDBOX
def test_real_child_the_caller_s_signal_while_a_job_runs_reaches_the_lead_with_what_the_job_kept(
        tmp_path, stand_in, monkeypatch):
    """And the third: whoever runs the workflow sets its own signal while the job runs."""
    made, caller = _with_a_real_job(tmp_path, stand_in, monkeypatch, slow_end=3.0), threading.Event()
    stopped = _when_the_job_has_worked(made, caller.set)
    result, row, notice = _to_its_completion(made, cancellation=caller)
    stopped.join(10)
    assert (result["status"], result["reason"]) == ("cancelled", "caller_cancelled")
    _said_and_kept(made, row, notice, "caller_cancelled", "its caller was cancelled")


# --- A run that has no end even when the completion is written -------------------------------------------------------

def _area(root, step):
    area = root / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-" + step)
    area.mkdir(parents=True, exist_ok=True)
    return area


def _begin(root, step, name):
    """A run in AR's own record of a step, begun as a job's start begins it: no end, and its marker held here."""
    area = _area(root, step)
    state = fab._read_state(area)
    run = {"job_root": str(area / name), "role": "worker", "provider": "codex", "operation": step}
    return SimpleNamespace(area=area, state=state, run=run, claim=fab._begin_run(area, state, run))


def _end(begun, ok=False):
    """The run's end as a job's end writes it: a stop (the default), or a job that finished."""
    begun.run.update(ok=ok, code=None if ok else "timeout", stopped_by=None, records=str(begun.area / "records"))
    fab._end_run(begun.area, begun.state, begun.run, begun.claim)


def _rows_workflow(tmp_path, monkeypatch, rows):
    """A real workflow that is accepted while AR's record of its steps holds the rows `rows(root)` wrote during it."""
    made = _workflow(tmp_path, tmp_path, monkeypatch, lambda cancellation: rows(tmp_path))
    assert made.workflow.run()["status"] == "accepted"
    return made


def test_a_job_with_no_recorded_end_when_the_completion_is_written_is_said_in_one_line_never_as_nothing_kept(
        tmp_path, monkeypatch):
    held = []
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: held.append(_begin(root, "edit", "run-1")))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    assert controller.job_report(workflow_id) is None, "the finish saves no look while a job has no end"
    made.runtime._complete(made.journal)
    report = controller.job_report(workflow_id)
    assert report["stop_count"] == 0 and report["stops"] == []
    assert report["no_end"] == {"count": 1, "line": NO_END_ONE}, "the count and the one line, no list of jobs"
    said = json.dumps(report).lower()
    assert "nothing" not in said and "no patch" not in said and "still ending" not in said
    notice = json.loads(made.runtime.completion_notice(workflow_id).content)
    assert notice["job_report"] == report
    # The record is written once: the job ending afterwards, and another try at the completion, change nothing.
    _end(held[0])
    controller._save_job_report(made.journal.snapshot(), settled=True)
    made.runtime._complete(made.journal)
    assert len(controller.delivery_journal._events("jobreport", workflow_id)) == 1
    assert json.loads(made.runtime.completion_notice(workflow_id).content) == notice


def test_a_restart_s_report_is_saved_at_the_finish_with_the_stops_and_the_jobs_with_no_end(tmp_path, monkeypatch):
    held = []

    def rows(root):
        _end(_begin(root, "edit", "run-0"))
        held.extend([_begin(root, "edit", "run-1"), _begin(root, "review", "run-2"), _begin(root, "edit", "run-3")])
    made = _rows_workflow(tmp_path, monkeypatch, rows)
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    assert controller.job_report(workflow_id) is None, "one job stopped, but three have no end: the look waits"
    controller._save_job_report(made.journal.snapshot())
    assert controller.job_report(workflow_id) is None, "and it still waits at any finish that is not a restart's"
    restart = {"restarted_at_ms": 1, "steps": [], "line": "AR restarted."}
    controller._save_job_report(made.journal.snapshot(), restart)
    report = controller.job_report(workflow_id)
    assert report["restart"] == restart and report["stop_count"] == 1
    assert report["stops"][0]["line"].startswith("The worker job on codex for step edit stopped: ")
    assert report["no_end"] == {"count": 3, "line": NO_END_THREE}, "every run is counted, a step is named once"
    for begun in held:
        begun.claim.close()


def test_one_read_of_a_step_s_record_puts_a_run_among_the_stops_or_among_those_with_no_end_never_both(
        tmp_path, monkeypatch):
    monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: tmp_path / "state" / "cli-jobs")
    steps, fabric = [("edit", "exp-1"), ("review", "exp-1"), ("absent", "exp-9")], SimpleNamespace()
    earlier = _begin(tmp_path, "edit", "run-0")  # A job of an earlier workflow on the same step, still running.
    since = time.time_ns()
    _end(_begin(tmp_path, "edit", "run-1"))
    _end(_begin(tmp_path, "edit", "run-2"), ok=True)  # A job that finished: in neither list.
    reviewer = _begin(tmp_path, "review", "run-3")
    worker = _begin(tmp_path, "edit", "run-4")
    stops, no_end, unread = fab.jobs_seen(fabric, steps, since)
    assert [said["workload_id"] for said in stops] == ["edit"] and unread == []
    assert no_end == ["review", "edit"], "oldest first; the stopped run and the finished one are not among them"
    assert len(fab.jobs_seen(fabric, steps, 0)[1]) == 3, "from the start of time the earlier workflow's job counts too"
    _end(worker)
    stops, no_end, unread = fab.jobs_seen(fabric, steps, since)
    assert len(stops) == 2 and no_end == ["review"], "the run that ended moved from one list to the other"
    # Both lists come from one read of each step's record.
    reads, read_state = [], fab._read_state
    monkeypatch.setattr(fab, "_read_state", lambda area: reads.append(area.name) or read_state(area))
    fab.jobs_seen(fabric, steps, since)
    assert sorted(reads) == sorted(fab._token("workload-" + step) for step in ("edit", "review"))
    monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: None)
    assert fab.jobs_seen(fabric, steps, 0) == ([], [], [])
    for begun in (earlier, reviewer):
        begun.claim.close()


def test_the_line_for_runs_with_no_end_is_short_and_never_costs_a_stop_its_place(tmp_path, monkeypatch):
    from agent_rocko import orchestration_workflow as module
    stops = [{"workload_id": "wa", "role": "worker", "provider": "grok", "code": "timeout", "reason": "r" * 100,
              "kept": "k" * 100, "line": f"stop {n} " + "x" * 300} for n in range(40)]
    reports = {}
    for name, no_end in (("without", []), ("with", [f"step-{n}-" + "s" * 110 for n in range(30)])):
        (tmp_path / name).mkdir()
        made = _rows_workflow(tmp_path / name, monkeypatch, lambda root: _area(root, "edit"))
        controller = made.workflow.controller
        assert controller.job_report(made.workflow.workflow_id) is None
        with monkeypatch.context() as patch:
            patch.setattr(fab, "jobs_seen", lambda fabric, steps, since_ns: (list(stops), list(no_end), []))
            controller._save_job_report(made.journal.snapshot(), settled=True)
        reports[name] = controller.job_report(made.workflow.workflow_id)
    without, with_no_end = reports["without"], reports["with"]
    assert len(json.dumps(without, ensure_ascii=False).encode()) <= module.MAX_JOB_REPORT_BYTES
    assert 1 <= len(without["stops"]) < 16 and "no_end" not in without
    assert with_no_end["stops"] == without["stops"], "the same stops are kept with 30 runs that have no end"
    assert with_no_end["stop_count"] == 40 and sorted(with_no_end["no_end"]) == ["count", "line"]
    assert with_no_end["no_end"]["count"] == 30 and len(with_no_end["no_end"]["line"]) == 400
    assert with_no_end["no_end"]["line"].startswith(
        "30 own-tools jobs of this workflow had not recorded their end when this was written. What they kept is in "
        "each job's own record, not in this list. Steps: step-0-s")


# --- The look at the completion can never stop the completion --------------------------------------------------------

@pytest.mark.parametrize("log_works", [True, False], ids=["one_log_line", "the_log_fails_too"])
def test_a_look_that_fails_at_the_completion_is_one_log_line_and_the_completion_is_written(
        tmp_path, monkeypatch, log_works):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: None)
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id

    def broken(snapshot, restart=None, *, settled=False):
        raise RuntimeError("the look failed")
    monkeypatch.setattr(controller, "_save_job_report", broken)
    emitted, emit = [], controller.fabric._emit

    def log(**values):
        emitted.append(values)
        if not log_works:
            raise OSError("the log is unavailable")
        return emit(**values)
    monkeypatch.setattr(controller.fabric, "_emit", log)
    made.runtime._complete(made.journal)
    assert made.runtime.completion(workflow_id) is not None, "the completion is written all the same"
    assert [(row["event_type"], row["details"]) for row in emitted] == [
        ("orchestrator.workflow.job_report_not_saved", {"workflow_id": workflow_id, "error_type": "RuntimeError"})]
    assert json.loads(made.runtime.completion_notice(workflow_id).content)["completion"]["status"] == "accepted"
