"""Source323a (the endgame "robust", baby step 5, the bounded pass: fix A5, the Python side).

The person must be able to see what a stopped job kept, and a missing report must say so:
- the read that serves the workflow's page carries its job report, so the page shows each stopped job's line
  (before, only the lead's notice had it, and the page said "Cancelled by you" and no more); no other read of a
  workflow pays for it;
- a step whose job record cannot be read is named in the report (before, it was left out without a word);
- when the last look fails, one plain line is saved in the report's place (before: one log line, and silence);
- when the saved report cannot be read, the notice and the view carry that line (before: silence).

The page side is in tests/ui/job-report-lines.test.mjs."""
from __future__ import annotations

import json

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import orchestration_workflow as module
from agent_rocko.orchestration_workflow import JOB_REPORT_NOTE, JOB_REPORT_UNAVAILABLE
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    _fresh_lock_proof, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_stop_report_after_jobs_end import (_area, _begin, _end, _rows_workflow, _to_its_completion,
                                              _when_the_job_has_worked, _with_a_real_job)

UNAVAILABLE = {"schema_version": 1, "unavailable": {"line": JOB_REPORT_UNAVAILABLE}}
SAVED_UNAVAILABLE = {"schema_version": 1, "note": JOB_REPORT_NOTE, "stop_count": 0, "stops": [],
                     "unavailable": {"line": JOB_REPORT_UNAVAILABLE}}
UNREAD_ONE = ("AR could not read the job record of step review, so this report is not complete: a stopped job of "
              "that step, and what it kept, is not in this list.")


def test_the_line_is_plain_words():
    assert JOB_REPORT_UNAVAILABLE == (
        "AR's job report for this workflow is not available: AR could not save or read it. Whether a job of it was "
        "stopped, and what was kept, is in each job's own record, not here.")


def _unreadable(root, step):
    (_area(root, step) / "state.json").write_text("this is not AR's record")


def _log(made, monkeypatch):
    emitted, emit = [], made.workflow.fabric._emit
    monkeypatch.setattr(made.workflow.fabric, "_emit", lambda **values: emitted.append(values) or emit(**values))
    return lambda: [row["event_type"] for row in emitted if "job_report" in row["event_type"]]


# --- A step whose record cannot be read ----------------------------------------------------------------------------------

def test_a_step_whose_record_cannot_be_read_is_named_and_the_other_steps_are_still_read(tmp_path, monkeypatch):
    monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: tmp_path / "state" / "cli-jobs")
    _end(_begin(tmp_path, "edit", "run-1"))
    _unreadable(tmp_path, "review")
    stops, no_end, unread = fab.jobs_seen(None, [("review", "exp-1"), ("edit", "exp-1"), ("absent", "exp-9")], 0)
    assert [said["workload_id"] for said in stops] == ["edit"] and no_end == [] and unread == ["review"]


def test_the_report_names_a_step_it_could_not_read_and_the_notice_and_the_view_carry_it(tmp_path, monkeypatch):
    def rows(root):
        _end(_begin(root, "edit", "run-1"))
        _unreadable(root, "review")
    made = _rows_workflow(tmp_path, monkeypatch, rows)
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    made.runtime._complete(made.journal)
    report = controller.job_report(workflow_id)
    assert report["stop_count"] == 1 and report["unread"] == {"count": 1, "line": UNREAD_ONE}
    assert json.loads(made.runtime.completion_notice(workflow_id).content)["job_report"] == report
    assert controller.page_view(controller.read(workflow_id))["job_report"] == report


def test_a_report_with_nothing_but_an_unread_step_is_still_saved(tmp_path, monkeypatch):
    def rows(root):
        _unreadable(root, "review")
        _unreadable(root, "edit")
    made = _rows_workflow(tmp_path, monkeypatch, rows)
    report = made.workflow.controller.job_report(made.workflow.workflow_id)
    assert (report["stop_count"], report["stops"], report["unread"]["count"]) == (0, [], 2)
    assert report["unread"]["line"] == (
        "AR could not read the job record of steps edit and review, so this report is not complete: a stopped job of "
        "those steps, and what it kept, is not in this list.")


# --- The look or the save fails --------------------------------------------------------------------------------------------

def _failing(message="the job records cannot be looked at"):
    def broken(*args, **kwargs):
        raise RuntimeError(message)
    return broken


def test_when_the_last_look_fails_one_plain_line_is_saved_in_the_report_s_place(tmp_path, monkeypatch):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _end(_begin(root, "edit", "run-1")))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    assert controller.job_report(workflow_id) is not None, "this workflow's own finish saved its report"
    # Another workflow, whose every look fails.
    (tmp_path / "second").mkdir()
    with monkeypatch.context() as failing:
        failing.setattr(fab, "jobs_seen", _failing())
        made = _rows_workflow(tmp_path / "second", failing, lambda root: _end(_begin(root, "edit", "run-1")))
        controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
        said = _log(made, failing)
        assert controller.job_report(workflow_id) is None, "an earlier look that fails saves nothing: a later one comes"
        made.runtime._complete(made.journal)
        assert said() == ["orchestrator.workflow.job_report_not_saved"], "and the log still has its line"
    assert controller.job_report(workflow_id) == SAVED_UNAVAILABLE
    assert json.loads(made.runtime.completion_notice(workflow_id).content)["job_report"] == SAVED_UNAVAILABLE
    assert controller.page_view(controller.read(workflow_id))["job_report"] == SAVED_UNAVAILABLE
    assert made.runtime.completion(workflow_id) is not None, "the workflow's result is unchanged"


def test_an_earlier_look_that_fails_does_not_put_the_line_where_the_last_look_gives_the_real_report(tmp_path,
                                                                                                   monkeypatch):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _area(root, "edit"))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    _end(_begin(tmp_path, "edit", "run-1"))  # A job of it that was stopped.
    with monkeypatch.context() as failing:
        failing.setattr(fab, "jobs_seen", _failing())
        controller._save_job_report(made.journal.snapshot())
    assert controller.job_report(workflow_id) is None
    made.runtime._complete(made.journal)
    report = controller.job_report(workflow_id)
    assert report["stop_count"] == 1 and "unavailable" not in report


def test_when_nothing_at_all_can_be_saved_the_workflow_still_completes_and_the_log_says_so(tmp_path, monkeypatch):
    """The limit of this fix: the line is a saved record like the report. Where the record itself cannot be written,
    the notice has neither; the log has its line and the workflow's result is unchanged."""
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _area(root, "edit"))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    _end(_begin(tmp_path, "edit", "run-1"))
    append = controller.delivery_journal._append

    def refuses(kind, *args, **kwargs):
        if kind == "jobreport":
            raise OSError("the disk is full")
        return append(kind, *args, **kwargs)
    monkeypatch.setattr(controller.delivery_journal, "_append", refuses)
    said = _log(made, monkeypatch)
    made.runtime._complete(made.journal)
    assert made.runtime.completion(workflow_id) is not None and said() == ["orchestrator.workflow.job_report_not_saved"]
    assert "job_report" not in json.loads(made.runtime.completion_notice(workflow_id).content)


# --- The saved report cannot be read ---------------------------------------------------------------------------------------

def test_a_report_that_cannot_be_read_is_tried_again_and_then_said_in_the_notice(tmp_path, monkeypatch):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _end(_begin(root, "edit", "run-1")))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    made.runtime._complete(made.journal)
    good = made.runtime.completion_notice(workflow_id)
    report = controller.job_report(workflow_id)
    assert json.loads(good.content)["job_report"] == report
    monkeypatch.setattr(module, "JOB_REPORT_READ_WAITS", (0.01, 0.02, 0.03))
    tries, read = [], controller.job_report

    def busy_then_fine(workflow):
        tries.append(workflow)
        if len(tries) < 3:
            raise RuntimeError("the record is busy")
        return read(workflow)
    monkeypatch.setattr(controller, "job_report", busy_then_fine)
    assert made.runtime.completion_notice(workflow_id) == good and len(tries) == 3, "busy for a moment: the same notice"
    del tries[:]
    monkeypatch.setattr(controller, "job_report", lambda workflow: tries.append(workflow) or _failing()())
    notice = made.runtime.completion_notice(workflow_id)
    assert len(tries) == 4, "the first read and three more"
    said = json.loads(notice.content)
    assert said["job_report"] == UNAVAILABLE and said["completion"] == json.loads(good.content)["completion"]
    assert notice.request_id == good.request_id, "the same notice of the same completion"


def test_the_page_s_view_reads_the_report_once_without_waiting_and_only_when_the_workflow_has_finished(tmp_path,
                                                                                                    monkeypatch):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _end(_begin(root, "edit", "run-1")))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    tries = []
    monkeypatch.setattr(controller, "job_report", lambda workflow: tries.append(workflow) or _failing()())
    public = controller.read(workflow_id)
    assert controller.page_view(public)["job_report"] == UNAVAILABLE and len(tries) == 1
    # A workflow that has not finished is not asked for a report at all, and its view is given back as it is.
    running = {**public, "status": "ready"}
    assert controller.page_view(running) is running and len(tries) == 1


def test_no_read_of_a_workflow_but_its_page_s_own_pays_for_the_report(tmp_path, monkeypatch):
    """The review's F5. A finished workflow with a saved report: its plain read (what the runtime's waits, a start
    scan, a repeat series and nested children use), the workflows list and the completion never read the report."""
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _end(_begin(root, "edit", "run-1")))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    made.runtime._complete(made.journal)
    report = controller.job_report(workflow_id)
    assert report["stop_count"] == 1
    reads, read = [], controller.job_report
    monkeypatch.setattr(controller, "job_report", lambda workflow: reads.append(workflow) or read(workflow))
    public = controller.read(workflow_id)
    assert "job_report" not in public and public["status"] == "accepted"
    assert "job_report" not in controller._projection(made.journal.snapshot())
    listed = made.runtime.newest_page(limit=8)
    assert [row["workflow_id"] for row in listed["items"]] == [workflow_id]
    assert made.runtime.completion(workflow_id) is not None
    assert reads == [], "none of them read the job report"
    assert controller.page_view(public) == {**public, "job_report": report} and reads == [workflow_id]


def test_the_read_that_serves_the_workflow_s_page_is_the_one_that_carries_the_report(tmp_path, monkeypatch):
    """The real application service: action "workflow" (what the page's readWorkflow calls) carries the report,
    read once; action "workflows" (the list) does not read it."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_runtime import _clear
    from .test_orchestration_workflow_services import READ, _invoke, _ok, _plain, _registry
    scenario = _Scenario(tmp_path, mode="approved")
    registry = _registry(scenario, BoundedWorkflowRuntime(scenario.controller))
    scenario.create()
    assert scenario.run()["status"] == "accepted"
    report = {"schema_version": 1, "note": JOB_REPORT_NOTE, "stop_count": 1, "stops": [
        {"line": "The worker job on codex for step wa stopped: the person pressed Stop. Kept: no changes."}]}
    reads = []
    monkeypatch.setattr(scenario.controller, "job_report", lambda workflow: reads.append(workflow) or report)
    shown = _plain(_ok(_invoke(registry, READ, {"action": "workflow", "workflow_id": scenario.workflow_id})))
    assert shown["workflow"]["job_report"] == report and reads == [scenario.workflow_id]
    listed = _plain(_ok(_invoke(registry, READ, {"action": "workflows", "capsule_id": "rocko"})))
    assert [row["workflow_id"] for row in listed["workflows"]] == [scenario.workflow_id]
    assert not any("job_report" in row for row in listed["workflows"]) and reads == [scenario.workflow_id]
    _clear(scenario.broker)


def test_a_finished_workflow_with_no_report_shows_none(tmp_path, monkeypatch):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _area(root, "edit"))
    made.runtime._complete(made.journal)
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    assert controller.job_report(workflow_id) is None
    assert "job_report" not in controller.page_view(controller.read(workflow_id))
    assert "job_report" not in json.loads(made.runtime.completion_notice(workflow_id).content)


# --- Real child: the page's line is the notice's line ----------------------------------------------------------------------

@SANDBOX
def test_real_child_a_job_stopped_by_the_person_s_cancel_is_in_the_workflow_s_own_view_as_in_the_notice(
        tmp_path, stand_in, monkeypatch):
    made = _with_a_real_job(tmp_path, stand_in, monkeypatch)
    pressed = _when_the_job_has_worked(made, lambda: made.workflow.control("cancel"))
    result, row, notice = _to_its_completion(made)
    pressed.join(10)
    assert (result["status"], result["reason"]) == ("cancelled", "user_cancelled")
    assert "job_report" not in result, "the plain read does not carry it"
    result = made.workflow.controller.page_view(result)
    line, = [stop["line"] for stop in result["job_report"]["stops"]]
    assert line == ("The worker job on codex for step edit stopped: the person pressed Stop. Kept: its changes so far "
                    "are kept as a patch (1 file changed).")
    assert result["job_report"] == notice["job_report"]
