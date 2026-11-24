"""Source327a (baby step 5), items 9 and 10.

9.  A job fault that is the machine's own (a full disk, a read-only or failing filesystem, no file handles or memory
    left) had a code that moves a step to the next route, so it failed on every backup route in turn. Proven by
    the system's own error number, at the job's copy and at the capture (what every route shares), it now has a
    code of its own, which stops the step at once. A job that could not run keeps the route's code (review F2).
10. A job report lists the newest stopped jobs. For the ones it does not list there were only two numbers; now a
    line says so in plain words, also after the lead's notice had to shorten the list.

Real workflows and AR's real recovery with stand-in routes; AR's real worker step with a stand-in job. No CLI, no
model call, no login.
"""
from __future__ import annotations

import errno
import json

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko.model_failure_steps import next_step
from agent_rocko.orchestration_workflow import MAX_JOB_REPORT_BYTES
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    POSIX, _fake_job, _fresh_lock_proof, _runs, _seam, project_area)
from .test_restart_reruns_step import WORKFLOW, _create, _open, _own_tools
from .test_stop_report_after_jobs_end import _begin, _end, _rows_workflow

FULL = OSError(errno.ENOSPC, "No space left on device")
HOST = "cli_job_host_failed"


def _raised_from(cause, error):
    try:
        raise error from cause
    except type(error) as made:
        return made


# --- Item 9 ---------------------------------------------------------------------------------------------------------------

def test_only_the_system_s_own_error_number_proves_a_fault_is_the_machine_s():
    proven = [FULL, OSError(errno.EROFS, "Read-only file system"), OSError(errno.EIO, "Input/output error"),
              OSError(errno.EMFILE, "Too many open files"), OSError(errno.EDQUOT, "Disk quota exceeded"),
              _raised_from(FULL, ValueError("AR could not save app.py")),
              _raised_from(_raised_from(FULL, RuntimeError("git failed")), ValueError("no copy"))]
    not_proven = [OSError(errno.ENOENT, "No such file"), OSError(errno.EACCES, "Permission denied"), OSError("plain"),
                  ValueError("AR could not save app.py"), RuntimeError("git failed"), None,
                  _raised_from(ValueError("x"), RuntimeError("y"))]
    assert all(fab._host_fault(error) for error in proven)
    assert not any(fab._host_fault(error) for error in not_proven)
    assert next_step(HOST) is None, "the step stops"
    assert [next_step(code) for code in ("cli_job_copy_failed", "cli_job_capture_failed", "cli_job_failed")] == [
        "fallback"] * 3, "without that proof a job fault can be one route's own: it moves on, as before"


@POSIX
@pytest.mark.parametrize("cause, code", [(FULL, HOST), (RuntimeError("git could not read the project"),
                                                        "cli_job_copy_failed")], ids=["disk_full", "not_proven"])
def test_a_copy_the_machine_could_not_make_stops_the_step_and_says_why(project_area, monkeypatch, cause, code):
    def no_copy(project, copy, **more):
        raise cause
    monkeypatch.setattr(cli_job_runner, "make_job_copy", no_copy)
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    # Before Source327a, with the disk full: "cli_job_copy_failed", and the next route was tried, and the next.
    assert stopped.value.code == code
    row, = _runs(project_area)
    assert (row["code"], row["not_started"], row["no_job_ran"]) == (code, True, True)
    if code == HOST:
        assert fab.stop_said(row)["line"] == (
            "The worker job on codex for step edit stopped: AR's own machine could not do its part (a full disk or "
            "a like fault), so no other route was tried. Kept: no job ran, so there is nothing to keep.")
        assert "No space left on device" in str(stopped.value)


@POSIX
@pytest.mark.parametrize("proven", [True, False], ids=["disk_full", "not_proven"])
def test_a_capture_the_machine_could_not_make_stops_the_step_and_the_patch_is_still_kept(project_area, monkeypatch,
                                                                                         proven):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(edit="print('two')\n"))

    def capture(fabric, **values):
        refused = ValueError("AR could not save app.py: OSError")
        raise refused from (FULL if proven else None)
    monkeypatch.setattr(fab, "capture", capture)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    code = HOST if proven else "cli_job_capture_failed"
    row, = _runs(project_area)
    assert (stopped.value.code, row["code"], row["ok"], row["patch_files"]) == (code, code, False, 1)
    assert fab.stop_said(row)["kept"] == "its changes so far are kept as a patch (1 file changed)"


@POSIX
def test_a_job_that_could_not_run_never_has_the_machine_s_code(project_area, monkeypatch):
    """Review F2: where the job itself could not run, what failed can be one route's own (its program folder, its
    login, its sandbox), so even the system's own error number proves nothing about the machine there."""
    def no_handles(adapter, **values):
        raise OSError(errno.EMFILE, "Too many open files")
    run, _ = _seam(project_area, monkeypatch.setattr, job=no_handles)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cli_job_failed"

    def missing(adapter, **values):
        raise OSError(errno.ENOENT, "No such file or directory")
    run, _ = _seam(project_area, monkeypatch.setattr, job=missing)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cli_job_failed", "not proven: as before"


def _workflow_with_a_backup(tmp_path, monkeypatch, cause):
    """A real workflow whose step wa is an own-tools job, with a second route connected. The job's copy fails with
    `cause`, typed by AR's own step (_prepare) as the job path types it."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp_path, create=True, host_only=False, backup=True)
    BoundedWorkflowRuntime(scenario.controller)

    failed = []

    def wa(request):
        def copy():
            raise cause
        if not failed:  # The first job's copy fails; a job on another route would find the machine as it then is.
            failed.append(1)
            fab._prepare(copy)
    calls = _own_tools(scenario, wa, monkeypatch.setattr)
    _create(scenario)
    return scenario, scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run"), calls


def test_a_full_disk_does_not_send_the_step_through_the_backup_routes(tmp_path, monkeypatch):
    scenario, result, calls = _workflow_with_a_backup(tmp_path, monkeypatch, FULL)
    # Before Source327a: the copy's failure moved the step to the backup route (and on, with more routes).
    assert (result["status"], result["reason"]) == ("blocked", "workload_execution_failed:wa")
    assert len(result["rounds"]) == 1 and len(calls) == 1 and scenario.backup.requests == []


def test_a_copy_failure_that_is_not_proven_the_machine_s_still_moves_on(tmp_path, monkeypatch):
    scenario, result, calls = _workflow_with_a_backup(tmp_path, monkeypatch, RuntimeError("git failed"))
    assert result["status"] == "accepted", result["reason"]
    assert len(scenario.backup.requests) == 1, "the backup route took the step"


# --- Item 10 --------------------------------------------------------------------------------------------------------------

def _stopped(root, count):
    for number in range(1, count + 1):
        _end(_begin(root, "edit", f"run-{number}"))


def test_the_report_says_in_plain_words_how_many_stopped_jobs_it_does_not_list(tmp_path, monkeypatch):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _stopped(root, 21))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    made.runtime._complete(made.journal)
    report = controller.job_report(workflow_id)
    listed = len(report["stops"])
    assert report["stop_count"] == 21 and 1 <= listed <= fab.MAX_STOPS_SAID
    # Before Source327a: only stop_count and the shorter list said so.
    assert report["not_shown"] == {"count": 21 - listed, "line": (
        f"{21 - listed} earlier stopped jobs of this workflow are not listed here (only the newest {listed} are). "
        "The reason for each, and what it kept, is in AR's own record of that job.")}
    assert len(json.dumps(report, ensure_ascii=False).encode("utf-8")) <= MAX_JOB_REPORT_BYTES + 400
    notice = json.loads(made.runtime.completion_notice(workflow_id).content)["job_report"]
    assert notice["not_shown"]["count"] == notice["stop_count"] - len(notice["stops"]) > 0, "also in the lead's notice"
    assert str(notice["not_shown"]["count"]) in notice["not_shown"]["line"]


def test_a_report_that_lists_every_stop_has_no_such_line(tmp_path, monkeypatch):
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _stopped(root, 2))
    made.runtime._complete(made.journal)
    report = made.workflow.controller.job_report(made.workflow.workflow_id)
    assert report["stop_count"] == 2 and len(report["stops"]) == 2 and "not_shown" not in report


def test_the_line_s_words():
    from agent_rocko.orchestration_workflow import stops_not_shown
    assert stops_not_shown(3, 3) is None and stops_not_shown(0, 0) is None
    assert stops_not_shown(4, 3)["line"].startswith(
        "1 earlier stopped job of this workflow is not listed here (only the newest 3 are).")
    assert stops_not_shown(3, 1)["line"].startswith(
        "2 earlier stopped jobs of this workflow are not listed here (only the newest 1 is).")
    assert stops_not_shown(5, 0) == {"count": 5, "line": (
        "5 earlier stopped jobs of this workflow are not listed here (none is). The reason for each, and what it "
        "kept, is in AR's own record of that job.")}
