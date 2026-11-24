"""Source339a (item a): every row a workflow's steps leave carries the workflow, and a run recovery closes gets its end row.

Before, a reviewer's own-tools job wrote its start and end rows with no workflow ID (Run 14: a filter on the workflow
missed them), the rows of a step's attempt carried the workflow only where their own code named it, and a run that
recovery closed because its AR process ended under it kept its start row and never got an end row. Now:
- every step attempt (any role) runs inside operation_debug_log.task_ids(workflow_id, operation_id, workload_id,
  attempt), so every row written on its thread carries those;
- a reviewer's run record names its workflow, so its job rows carry it even outside such a block;
- a run recovery closes gets a cli_job.run.ended row written in an empty context, so it carries the closed run's own
  IDs only and never those of a step that happens to be running around it.

What is real and what is a stand-in:
- A: run_reviewer itself (AR's real area, record, copy, job runner, real sandbox). The CLI is test_job_stop_keeps_work's
  stand-in script, run as a real child. No real-child reviewer stand-in answers with a judgment AR accepts (the
  reviewer's copy is read-only, so every scenario but "report" crashes there, and "report" says no judgment), so this
  review is the one test_job_end_table's review test runs: the job ends well, its answer cannot be read, and AR runs
  the one fresh retry. Both jobs leave a start and an end row; the rows, not the verdict, are under test.
  The candidate (empty) and the project's place are the only other stand-ins, as in that test.
- B: the killed-job workflow of test_killed_job_reads_as_killed (a real durable workflow with steps wa, wb, ra, rb;
  wa is an own-tools job whose stand-in CLI is a real child that kills itself with signal 9 and then reports; the
  reviewers' and wb's calls are the scenario's plain model replies). That seam hands run_worker `workflow_context={}`,
  so the worker's own run record names no workflow: its job rows carry it through the step attempt's block, which is
  the part of the change this test is about. (Nothing here depends on that: with a seam that does name the workflow,
  the same rows carry it.)
- C: AR's real recovery over a run record and folders made by test_job_stop_keeps_work's _interrupted_run (what AR's
  process ending under a worker's job leaves). The recovery reads the job's changes in the real sandbox when there is
  one; the row does not depend on that.
No test opens or reads a login file: the stand-in CLI writes its own stand-in file in the job's private home.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import model_call_watch
from agent_rocko.cli_job_runner import JobSettings
from agent_rocko.cli_job_watch import JobLimits
from agent_rocko.operation_debug_log import current_task_ids, task_ids
from .test_died_job_retries_same_route import _workflow, dying  # noqa: F401  (the fixture is used by name)
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    POSIX, _fresh_lock_proof, _interrupted_run, _runs, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_killed_job_reads_as_killed import _of, app_log  # noqa: F401  (app_log is used by name)
from .test_restart_reruns_step import WORKFLOW, _job_seam

STEPS = ("wa", "wb", "ra", "rb")
OUTER = {"workflow_id": "outer", "operation_id": "outer-op", "lease_id": "outer-lease", "attempt": 7}


def _all(root):
    """Every row of the app log, in the order written."""
    path = root / "operations.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _ids(row):
    """The row's correlation without its empty values."""
    return {key: value for key, value in row["correlation"].items() if value is not None}


# --- A: a reviewer's job rows carry the workflow from the run's own record -------------------------------------------------

@SANDBOX
def test_real_child_a_reviewer_s_job_rows_carry_its_workflow_with_no_task_block_around_them(stand_in, monkeypatch,
                                                                                            app_log):
    from agent_rocko.gateway_cli_routes import _CliExecutor
    call = "recursive/the-reviewer-s-call"
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.row, cli.adapter = SimpleNamespace(root=stand_in.root / "state"), {"id": "codex"}, stand_in.adapter
    cli.run_job = lambda run_job, *, cancellation=None: run_job(cli.adapter, cancellation)
    monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (stand_in.project, "git"))
    monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    monkeypatch.setattr(fab, "_job_settings", lambda cli: JobSettings(limits=JobLimits(no_progress_seconds=60.0)))
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: (b"", []))
    assert current_task_ids() == {}, "no step attempt's block is around this call"
    # (d) The step's own times, as orchestrator_fabric gives them for a reviewer's attempt.
    token = fab.STEP_TIMES.set({"started": time.monotonic(), "assignment_s": 0.25, "saved_outputs_s": 0.5})
    with pytest.raises(fab.OwnToolsError) as stopped:  # "report" gives no judgment: two reviews, then the stop.
        fab.run_reviewer(SimpleNamespace(workspace_experiments=None), executor=cli, capsule_id="r1",
                         workload_id="review1", request=SimpleNamespace(request_id=call), prompt="report",
                         worker_experiment_id="exp-1", plan_sha256="0" * 64, evidence_sha256=[], worker_ids=["edit"],
                         test_files={}, workflow_id=WORKFLOW)
    fab.STEP_TIMES.reset(token)
    assert stopped.value.code == "review_contract_invalid"

    # The rows that name the workflow are exactly the reviewer's two jobs' starts and ends, from the run's own record,
    # and (Source344a row C) after each end the one row saying AR's check refused that run's judgment.
    mine = [row for row in _all(app_log) if row["correlation"].get("workflow_id") == WORKFLOW]
    assert [row["event_type"] for row in mine] == ["cli_job.run.started", "cli_job.run.ended", "cli_job.review.refused"] * 2
    assert [(row["details"]["attempt"], row["details"]["run"], row["details"]["rule"]) for row in mine
            if row["event_type"] == "cli_job.review.refused"] == [(1, 1, "no_judgment"), (2, 2, "no_judgment")]
    jobs = [row for row in mine if row["event_type"] != "cli_job.review.refused"]
    assert [(row["event_type"], row["details"]["run"], row["details"]["role"]) for row in jobs] == [
        ("cli_job.run.started", 1, "reviewer"), ("cli_job.run.ended", 1, "reviewer"),
        ("cli_job.run.started", 2, "reviewer"), ("cli_job.run.ended", 2, "reviewer")]
    assert all(row["correlation"].get("request_id") == call and row["correlation"].get("workload_id") == "review1"
               for row in mine), "the model call and the step, as for any run's rows"
    assert not [row for row in mine for key in ("operation_id", "lease_id", "attempt")
                if row["correlation"].get(key) is not None], "nothing came from a step attempt's block"

    # (d) The seconds before each job on its start row; the copy's parts on its end row. Numbers only.
    for row in jobs:
        details = row["details"]
        if row["event_type"] == "cli_job.run.started":
            assert {key for key in details if key.endswith("_s")} == {
                "step_to_job_s", "assignment_s", "saved_outputs_s", "candidate_s", "write_candidate_s",
                "check_candidate_s"}, details
            assert details["assignment_s"] == 0.25 and details["saved_outputs_s"] == 0.5
            assert details["step_to_job_s"] >= details["candidate_s"] + details["check_candidate_s"]
        else:
            parts = {key: details[key] for key in ("copy_clone_s", "copy_list_s", "copy_carry_s", "copy_commit_s",
                                                   "copy_ignored_s")}
            assert all(type(value) is float and value >= 0 for value in parts.values()), parts
            assert sum(parts[key] for key in parts if key != "copy_ignored_s") <= details["copy_seconds"] + 0.01  # Each part rounded on its own.

    # AR's own record of the reviewer's runs names the workflow, as a worker's runs do.
    runs = [run for run in _runs(stand_in.root, "review1") if "job_root" in run]
    assert [(run["role"], run["workflow"]) for run in runs] == [("reviewer", WORKFLOW)] * 2


# --- B: in a real workflow, every row of every step carries the workflow ---------------------------------------------------

@SANDBOX
def test_real_child_in_a_workflow_every_row_of_every_step_carries_the_workflow(tmp_path, dying, monkeypatch, app_log):
    run, _ = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies" if n == 1 else "report"))
    result = done.result
    assert result["status"] == "accepted" and len(done.tries) == 2, (result["status"], result["reason"])

    # Every row of AR's log that names one of the four steps names the workflow too, whatever the step's role.
    of_steps = [row for row in _all(app_log) if row["correlation"].get("workload_id") in STEPS]
    assert {row["correlation"]["workload_id"] for row in of_steps} == set(STEPS), "rows of all four steps are there"
    without = sorted({(row["event_type"], row["correlation"]["workload_id"]) for row in of_steps
                      if row["correlation"].get("workflow_id") != WORKFLOW})
    assert without == [], "rows of a step that do not name its workflow"

    # Each step's attempt is tied to its call by an ids.linked row: the workers' and the reviewers' too.
    links = [row for row in _of(app_log, "ids.linked") if row["details"]["link"] == "step_attempt"]
    for step in STEPS:
        tied = [row for row in links if row["correlation"].get("workload_id") == step]
        assert tied, step
        assert [row["correlation"].get("workflow_id") for row in tied] == [WORKFLOW] * len(tied), step
    for reviewer in ("ra", "rb"):
        assert any(row["correlation"].get("workload_id") == reviewer for row in links), reviewer

    # (d) Each of the worker's job starts says how long after its step attempt began it came (orchestrator_fabric's
    # own clock), and a worker has no reviewer's parts.
    started = [row for row in _of(app_log, "cli_job.run.started") if row["correlation"].get("workload_id") == "wa"]
    assert len(started) == 2 and all(type(row["details"]["step_to_job_s"]) is float for row in started)
    assert not [row for row in started if "candidate_s" in row["details"] or "assignment_s" in row["details"]]

    # A filter on the workflow finds both of the worker's job ends, the killed one and the one that reported.
    ended = [row for row in _of(app_log, "cli_job.run.ended") if row["correlation"].get("workflow_id") == WORKFLOW]
    assert [(row["correlation"]["workload_id"], row["correlation"]["request_id"], row["outcome"])
            for row in ended] == [("wa", done.tries[0], "failed"), ("wa", done.tries[1], "completed")]


# --- C: a run recovery closes gets its end row, with its own IDs only -------------------------------------------------------

def _run_of_a_workflow(project_area, monkeypatch):
    """An interrupted worker run (a start, no end, nobody holding its marker), with the model call and the workflow its
    own record names. Both are the run's own: no step is running around it."""
    area, job_root = _interrupted_run(project_area, monkeypatch)
    state = fab._read_state(area)
    state["runs"][0].update(request_id="recursive/the-run-s-own-call", workflow="the-run-s-own-workflow")
    fab._write_state(area, state)
    return area, state["runs"][0]


def _only_its_own_ids(app_log, closed, *, code, stopped_by):
    """The one end row of the closed run: failed, with the run's own words, and with its own IDs and none of the
    surrounding block's (OUTER)."""
    row, = _of(app_log, "cli_job.run.ended")
    assert row["outcome"] == "failed" and row["details"]["role"] == "worker"
    assert row["details"]["code"] == closed["code"] == code
    assert row["details"]["stopped_by"] == closed["stopped_by"] == stopped_by
    assert row["details"]["closed_by_recovery"] is True and closed["closed_by_recovery"] is True
    assert _ids(row) == {"request_id": "recursive/the-run-s-own-call", "workflow_id": "the-run-s-own-workflow",
                         "workload_id": "edit"}
    assert "outer" not in json.dumps(row), "no value of the surrounding block"


def _outer_block_is_live(app_log):
    """Inside OUTER, an ordinary row does carry it: so a closed run's row that lacks it lacks it for a reason."""
    model_call_watch.record_step("test.control", "A control row written inside the outer block", None, {}, "ok",
                                 durable=False)
    control, = _of(app_log, "test.control")
    assert {key: control["correlation"].get(key) for key in OUTER} == OUTER


@POSIX
def test_a_run_closed_by_ar_s_start_gets_an_end_row_with_its_own_ids_only(project_area, monkeypatch, app_log):
    area, _ = _run_of_a_workflow(project_area, monkeypatch)
    with task_ids(**OUTER):  # Another task's block is around the recovery.
        _outer_block_is_live(app_log)
        assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    closed, = _runs(project_area)
    assert closed["ended"] is True
    _only_its_own_ids(app_log, closed, code=fab.INTERRUPTED, stopped_by=fab.AR_RESTARTED)


@POSIX
def test_a_run_closed_at_its_own_step_s_start_gets_no_second_end_row(project_area, monkeypatch, app_log):
    """The other way a run is closed: its job had ended and only AR's record of that could not be written, so it has
    no marker and no end in the record. Its end row was written then (_end_run writes it before the record), so the
    step's next start, which closes it, writes none: one end row per run."""
    area, run = _run_of_a_workflow(project_area, monkeypatch)
    Path(run["marker"]).unlink()
    with task_ids(**OUTER):
        _outer_block_is_live(app_log)
        fab._recover_interrupted(area, fab._read_state(area), own_start=True)
    closed, = _runs(project_area)
    assert closed["ended"] is True and closed["stopped_by"] == fab.END_UNRECORDED
    assert _of(app_log, "cli_job.run.ended") == []


# --- F1: recovery's end row comes before its record, and says recovery closed the run ----------------------------------

class _ProcessEnded(BaseException):
    """AR's process ending at this point: nothing after it runs (not an error any code would catch)."""


@POSIX
def test_ar_ending_between_recovery_s_end_row_and_its_record_leaves_a_second_row_never_none(project_area, monkeypatch,
                                                                                            app_log):
    area, _ = _run_of_a_workflow(project_area, monkeypatch)
    real_write = fab._write_state

    def ends_here(at, state):
        if any(run.get("closed_by_recovery") for run in state["runs"]):
            raise _ProcessEnded()
        return real_write(at, state)
    monkeypatch.setattr(fab, "_write_state", ends_here)
    with pytest.raises(_ProcessEnded):
        fab.recover_interrupted_jobs(area.parent.parent)
    first, = _of(app_log, "cli_job.run.ended")
    assert first["details"]["closed_by_recovery"] is True, "the end row was written before the record"
    left, = _runs(project_area)
    assert left["ended"] is False, "the record was not written: the run still has no end there"
    monkeypatch.setattr(fab, "_write_state", real_write)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1  # AR's next start closes it again.
    rows = _of(app_log, "cli_job.run.ended")
    assert len(rows) == 2 and all(row["details"]["closed_by_recovery"] is True for row in rows)
    closed, = _runs(project_area)
    assert closed["ended"] is True and closed["closed_by_recovery"] is True


@POSIX
def test_ar_ending_between_the_job_s_own_end_row_and_its_record_gives_two_rows_told_apart(project_area, monkeypatch,
                                                                                          app_log):
    """_end_run writes the job's end row, then AR ends before its record: start-up recovery closes the run again. The
    reader tells the two rows apart: only recovery's says it closed the run."""
    area, run = _run_of_a_workflow(project_area, monkeypatch)
    fab._run_row("cli_job.run.ended", "An own-tools CLI job ended", {**run, "ok": False, "code": "timeout"}, "failed")
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    own, recovered = _of(app_log, "cli_job.run.ended")
    assert "closed_by_recovery" not in own["details"] and recovered["details"]["closed_by_recovery"] is True


# --- (d): timing never fails a job ------------------------------------------------------------------------------------------

def test_times_that_are_not_numbers_are_left_out_and_never_fail_the_row():
    token = fab.STEP_TIMES.set({"started": "not a clock", "assignment_s": None, "saved_outputs_s": -1.0})
    try:
        assert fab._times_before_job(candidate_s=0.5, write_candidate_s="x") == {"candidate_s": 0.5}
    finally:
        fab.STEP_TIMES.reset(token)
    assert fab._times_before_job() == {}, "outside a step attempt: no step time at all"
    assert fab._copy_parts_of(object()) == {} and fab._copy_parts_of(SimpleNamespace(copy_parts={"x_s": "1"})) == {}


def test_a_copy_record_of_before_this_build_has_no_parts():
    from agent_rocko.cli_job_runner import copy_parts
    assert copy_parts({"base": "0" * 40, "seconds": 1.0}) == {}
    assert copy_parts({"parts": {"clone_s": 1.5, "list_s": True, "carry_s": -2, "other_s": 3}}) == {"clone_s": 1.5}

