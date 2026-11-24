"""Source327a (baby step 5), items 5, 6, 7, 8, 11 and 12: AR's own record of a step's jobs.

5.  A kill during a marker's write left an empty marker nothing ever removed.
6.  The record could be written longer than its own read accepts.
7.  A recovery killed half way left its scratch folder, and each later recovery of that run added another.
8.  A later reading of a job's changes that failed was hidden behind the earlier patch, and a patch file that was
    gone was still called kept.
11. A job that had finished when AR's process ended was recorded as interrupted while running; and a job whose row
    had its end, but whose step result was never saved, left its step running for ever.
12. Files a job made that the project ignores are in no patch, and the stop line said the job "had changed no file".

The "real_child" tests run AR's real worker step and job runner with a stand-in CLI as a real child in the real
sandbox; the two kill tests run a whole AR process over a real workflow and end it with SIGKILL. The private home's
stand-in is a file the stand-in CLI writes itself: no login file is opened or read.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    CLI, POSIX, _area, _fake_job, _fresh_lock_proof, _job_processes, _markers, _real, _runs, _seam, _until,
    project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_restart_reruns_step import (
    WORKFLOW, _create, _failed_record, _job_seam, _open, _own_tools, _rows, _start_again)


def _running(root):
    folder = root / "state" / "cli-jobs" / "running"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# --- Item 5: markers ------------------------------------------------------------------------------------------------------

@POSIX
def test_an_empty_marker_a_kill_left_is_removed_at_the_next_start_when_nobody_holds_it(project_area, monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(edit="print('two')\n"))
    run()  # One finished run, so the jobs folder and its area are real.
    folder = _running(project_area)
    empty = folder / "aaaa-bbbb-run-9-12345678.json"
    empty.write_text("")  # What the old two-step write left when AR was killed between the steps.
    part = folder / "aaaa-bbbb-run-9-12345678.json.0a0b0c0d.part"
    part.write_text('{"area": "/x')  # What a kill during the new write leaves: never a marker's own name.
    young = folder / "aaaa-bbbb-run-8-12345678.json.0e0f0a0b.part"
    young.write_text("")  # Made this moment: it may be a job that is starting right now, before it took its lock.
    old = time.time() - 2 * fab.PART_GRACE_SECONDS
    os.utime(part, (old, old))
    assert fab.recover_interrupted_jobs(folder.parent) == 0
    assert [path.name for path in folder.iterdir()] == [young.name], "a part file this young is left alone"
    os.utime(young, (old, old))
    assert fab.recover_interrupted_jobs(folder.parent) == 0
    # Before Source327a: the empty marker named no area, so no record ever answered for it, and it stayed for ever.
    assert sorted(path.name for path in folder.iterdir()) == []


@POSIX
def test_an_unreadable_marker_somebody_holds_and_a_marker_that_names_an_area_are_left_alone(project_area):
    folder = _running(project_area)
    held = folder / "cccc-dddd-run-1-11111111.json.0a0b0c0d.part"
    names_gone_area = folder / "eeee-ffff-run-1-22222222.json"
    names_gone_area.write_text(json.dumps({"area": str(folder.parent / "eeee" / "ffff")}))
    with open(held, "a+", encoding="utf-8") as handle:
        assert fab._flock(handle) is True  # Somebody holds it, however old it is.
        old = time.time() - 2 * fab.PART_GRACE_SECONDS
        os.utime(held, (old, old))
        assert fab.recover_interrupted_jobs(folder.parent) == 0
        assert sorted(path.name for path in folder.iterdir()) == sorted([held.name, names_gone_area.name])
    assert fab.recover_interrupted_jobs(folder.parent) == 0
    assert [path.name for path in folder.iterdir()] == [names_gone_area.name], "it names an area: as before, it stays"


@POSIX
def test_a_new_marker_is_whole_from_the_moment_it_has_its_name_and_a_taken_name_is_refused(project_area):
    folder = _running(project_area)
    marker = folder / "gggg-hhhh-run-1-33333333.json"
    seen, link = [], os.link

    def looking(source, target):
        seen.append((Path(source).read_text(), os.path.lexists(target)))
        return link(source, target)
    os.link = looking
    try:
        claim = fab._whole_marker(marker, json.dumps({"area": "/some/area"}))
    finally:
        os.link = link
    assert seen == [('{"area": "/some/area"}', False)], "its text was complete before it got its name"
    assert json.loads(marker.read_text()) == {"area": "/some/area"}
    assert [path.name for path in folder.iterdir()] == [marker.name], "no part file is left"
    assert fab._claim(marker, create=False) is None, "this process holds its lock"
    assert fab._whole_marker(marker, json.dumps({"area": "/other"})) is None, "the name is taken"
    assert json.loads(marker.read_text()) == {"area": "/some/area"}
    fab._release(marker, claim)
    assert list(folder.iterdir()) == []


@POSIX
def test_a_run_s_marker_names_its_area_while_its_job_runs(project_area, monkeypatch):
    during = {}

    def job(adapter, **values):
        marker, = _markers(project_area)
        during.update(text=json.loads(marker.read_text()), held=fab._claim(marker, create=False) is None,
                      names=sorted(path.name for path in marker.parent.iterdir()))
        return _fake_job(edit="print('two')\n")(adapter, **values)
    run, _ = _seam(project_area, monkeypatch.setattr, job=job)
    run()
    assert during["text"] == {"area": str(_area(project_area))} and during["held"] and len(during["names"]) == 1
    assert _markers(project_area) == []


# --- Item 6: the record's size ---------------------------------------------------------------------------------------------

def _row(number, **more):
    return {"run": number, "provider": "codex", "tools": "own", "role": "worker", "ok": False, "code": "timeout",
            "stopped_by": "nothing_new", "patch": None, "ended": True, "started_at_ns": number, "ended_at_ns": number,
            "operation": "edit", "handoff": "h" * 20000, "step_labels": ["s" * 200] * 20,
            "context": {"usage": {"input_tokens": 1}}, **more}


@POSIX
def test_fifty_runs_with_long_handoff_notes_write_a_record_the_read_accepts(project_area):
    area = _area(project_area)
    area.mkdir(parents=True)
    state = {"copy": None, "runs": [_row(n) for n in range(1, 61)]}
    fab._write_state(area, state)
    assert (area / "state.json").stat().st_size <= fab.MAX_STATE_BYTES
    # Before Source327a: the write had no bound; this record was about 1.4 MiB and the next read refused it
    # ("not a small regular file"), so the step could start no job at all.
    rows = fab._read_state(area)["runs"]
    assert len(rows) == fab.MAX_RUNS_KEPT and [row["run"] for row in rows] == list(range(11, 61))
    assert rows[-1]["handoff"] == "h" * 20000 and "slimmed" not in rows[-1], "the newest run keeps its note"
    slimmed = [row for row in rows if row.get("slimmed")]
    assert slimmed and slimmed == rows[:len(slimmed)], "the oldest rows gave up their long parts first"
    assert all("handoff" not in row and row["code"] == "timeout" and row["ended"] is True for row in slimmed)


@POSIX
def test_rows_kept_for_a_folder_still_there_never_push_the_record_past_its_read_limit(project_area):
    area = _area(project_area)
    area.mkdir(parents=True)
    left = [_row(n, private_folder_left=True, job_root=str(area / f"run-{n}-x"), marker=f"m{n}") for n in range(1, 201)]
    state = {"copy": None, "runs": left + [_row(n) for n in range(201, 261)]}
    fab._write_state(area, state)
    rows = fab._read_state(area)["runs"]
    kept = [row["run"] for row in rows if row.get("private_folder_left") is True]
    assert kept == list(range(1, 201)), "every row whose folder is still there stays: its removal is tried again"
    assert rows[-1]["run"] == 260 and rows[-1]["handoff"] == "h" * 20000


@POSIX
def test_a_record_that_cannot_be_made_to_fit_is_not_written_and_the_one_on_disk_stays_readable(project_area):
    area = _area(project_area)
    area.mkdir(parents=True)
    fab._write_state(area, {"copy": None, "runs": [_row(1)]})
    before = (area / "state.json").read_bytes()
    with pytest.raises(ValueError):
        fab._write_state(area, {"copy": None, "runs": [_row(1), _row(2, handoff="h" * (2 * fab.MAX_STATE_BYTES))]})
    assert (area / "state.json").read_bytes() == before and len(fab._read_state(area)["runs"]) == 1


@POSIX
def test_a_step_with_a_long_history_still_starts_its_next_job(project_area, monkeypatch):
    area = _area(project_area)
    area.mkdir(parents=True)
    fab._write_state(area, {"copy": None, "runs": [_row(n) for n in range(1, 61)]})
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(edit="print('two')\n"))
    run()
    rows = _runs(project_area)
    assert rows[-1]["ok"] is True and rows[-1]["patch_files"] == 1 and len(rows) == fab.MAX_RUNS_KEPT


def test_the_run_s_row_says_its_readings_were_incomplete():
    """Item 3: the count of the watch's samples that could not read a process goes into the run's own row."""
    row = fab._window_of(SimpleNamespace(watch={"window_s": 600.0, "window_basis": "learned", "unread_samples": 4}))
    assert row == {"window_s": 600.0, "window_basis": "learned", "readings_incomplete": 4,
                   "failure_kind": None, "http_status": None, "attempts": None, "attempt_seconds": None}  # failfact1: no connection failure
    assert "readings_incomplete" not in fab._window_of(SimpleNamespace(watch={"unread_samples": 0}))
    assert "readings_incomplete" not in fab._window_of(SimpleNamespace(watch={}))


# --- Item 7: a recovery's scratch folders -----------------------------------------------------------------------------------

@POSIX
def test_a_recovery_removes_the_scratch_folders_earlier_killed_recoveries_of_that_run_left(project_area, monkeypatch):
    area = _area(project_area)
    (area / "recover-1-aaaaaaaa" / "home").mkdir(parents=True)
    (area / "recover-1-aaaaaaaa" / "home" / "left.txt").write_text("x")
    (area / "recover-1-bbbbbbbb").mkdir()
    (area / "recover-2-cccccccc").mkdir()  # Another run's: not this recovery's to remove.
    (area / "recover-10-dddddddd").mkdir()
    outside = project_area / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    os.symlink(outside, area / "recover-1-link")
    seen = {}

    def recover(**values):
        seen["there"] = sorted(path.name for path in area.iterdir() if path.name.startswith("recover-"))
        return {"base": values["base"], "patch_bytes": 0}
    monkeypatch.setattr(cli_job_runner, "recover_interrupted_job", recover)
    job_root = area / "run-1-eeeeeeee"
    fab._reread(area, {"run": 1, "provider": "codex", "role": "worker", "base": "0" * 40}, job_root, area / "copy-1")
    # Before Source327a: all of them were still there when the new recovery made its own folder beside them.
    assert seen["there"] == ["recover-1-link", "recover-10-dddddddd", "recover-2-cccccccc"]
    assert (outside / "keep.txt").read_text() == "keep", "a link is never followed"


# --- Item 8: what was kept, said truthfully -----------------------------------------------------------------------------------

@POSIX
def test_a_later_reading_that_failed_is_said_beside_the_earlier_patch(project_area, monkeypatch):
    """The job's own end made a patch; then AR's end of the job failed and its fresh reading of the changes failed
    too. The earlier patch stands (Source323a), and now the stop line says it is the earlier one."""
    def job(adapter, **values):
        _fake_job(edit="print('two')\n")(adapter, **values)
        error = RuntimeError("AR's own end of the job failed")
        error.job_ran = True
        raise error
    monkeypatch.setattr(cli_job_runner, "recover_interrupted_job", lambda **values: {
        "base": values["base"], "error": "diff_stalled", "detail": "the step that reads the job's changes did not "
        "finish: no progress for 300 seconds"})
    run, _ = _seam(project_area, monkeypatch.setattr, job=job)
    with pytest.raises(RuntimeError):
        run()
    row, = _runs(project_area)
    assert row["patch_files"] == 1 and row["stopped_by"] == "end_failed"
    said = fab.stop_said({**row, "operation": "edit"})
    # Before Source327a: "... Kept: its changes so far are kept as a patch (1 file changed)." and nothing more.
    assert said["kept"] == ("its changes so far are kept as a patch (1 file changed); that patch is from before AR's "
                            "last reading of its changes, which failed (the step that reads the job's changes did "
                            "not finish: no progress for 300 seconds), so later changes may be missing")
    assert row["patch_older_than_failure"].startswith("the step that reads the job's changes did not finish")


@POSIX
def test_a_reading_that_worked_and_a_run_closed_without_one_say_nothing_of_an_earlier_patch(project_area, monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(ok=False, code="timeout", stopped_by="nothing_new",
                                                                    edit="print('two')\n"))
    with pytest.raises(fab.OwnToolsError):
        run()
    row, = _runs(project_area)
    assert row.get("patch_older_than_failure") is None
    assert fab.stop_said(row)["kept"] == "its changes so far are kept as a patch (1 file changed)"
    closed = dict(row)
    fab._kept(closed, {})  # A run closed at its step's next start: no new reading was made at all.
    assert closed.get("patch_older_than_failure") is None and closed["patch_files"] == 1


@POSIX
def test_a_patch_file_that_is_gone_is_not_called_kept(project_area, monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(ok=False, code="timeout", stopped_by="nothing_new",
                                                                    edit="print('two')\n"))
    with pytest.raises(fab.OwnToolsError):
        run()
    row, = _runs(project_area)
    os.unlink(row["patch"])
    # Before Source327a: still "its changes so far are kept as a patch (1 file changed)".
    assert fab.stop_said(row)["kept"] == "nothing is kept: the patch AR had saved for it is no longer there"
    stops, _, _ = fab.jobs_seen(SimpleNamespace(workspace_experiments=SimpleNamespace(
        database_path=str(project_area / "state" / "x" / "db"))), [("edit", "exp-1")], 0)
    assert stops[0]["line"].endswith("Kept: nothing is kept: the patch AR had saved for it is no longer there.")


# --- Item 12: files the project ignores ----------------------------------------------------------------------------------------

IGNORING = CLI + r'''
if scenario in ("ignored_only", "ignored_and_edit"):
    os.makedirs("build", exist_ok=True)
    open("build/out.o", "w").write("object")
    if scenario == "ignored_only":
        open("app.py", "w").write(before)       # No change to a file the project keeps.
        open("notes.log", "w").write("log")
    sys.exit(3)
'''


@pytest.fixture
def ignoring(stand_in):
    stand_in.fake.write_text(IGNORING.format(python=sys.executable))
    (stand_in.project / ".gitignore").write_text("build/\n*.log\n")
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "ignore"]):
        subprocess.run(["git", "-C", str(stand_in.project), *args], check=True, capture_output=True)
    return stand_in


@SANDBOX
@pytest.mark.parametrize("scenario, files, kept", [
    ("ignored_only", 2, "nothing to keep (it changed no file the project keeps); 2 files it made that the project "
                        "ignores were not kept"),
    ("ignored_and_edit", 1, "its changes so far are kept as a patch (1 file changed); 1 file it made that the "
                            "project ignores was not kept"),
])
def test_real_child_files_the_project_ignores_are_counted_and_said_not_kept(ignoring, monkeypatch, scenario, files,
                                                                              kept):
    run, _ = _real(ignoring, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt=scenario)
    assert stopped.value.code == "cli_exit_error"
    row, = _runs(ignoring.root)
    # Before Source327a, for ignored_only: "nothing to keep (it had changed no file)".
    assert (row.get("ignored_files"), fab.stop_said(row)["kept"]) == (files, kept)
    patch = Path(row["patch"]).read_bytes()
    assert b"out.o" not in patch and b"notes.log" not in patch, "they are counted, not kept"


@SANDBOX
def test_real_child_a_job_that_made_no_ignored_file_reads_as_before(stand_in, monkeypatch):
    stand_in.fake.write_text(IGNORING.replace('if scenario in ("ignored_only", "ignored_and_edit"):',
                                              'if scenario == "plain":\n    sys.exit(3)\nif False:').format(
        python=sys.executable))
    run, _ = _real(stand_in, monkeypatch)
    with pytest.raises(fab.OwnToolsError):
        run(prompt="plain")
    row, = _runs(stand_in.root)
    assert row.get("ignored_files") is None
    assert fab.stop_said(row)["kept"] == "its changes so far are kept as a patch (1 file changed)"


# --- Item 11: a finished job, and an ended job whose step result was not saved ---------------------------------------------------

def child_main(tmp, root, fake, case):
    """The AR process of the kill tests: a real workflow under the runtime's own dispatcher, step wa an own-tools
    job with the stand-in CLI as a real child. It never returns: the test ends it with SIGKILL.
    "end_not_written": the job finishes (its summary is in its records) and AR hangs before it writes the run's end.
    "result_not_saved": the job finishes, the run's end is written, and AR hangs before the step's result is saved."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp, create=True, host_only=True)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)

    def setter(target, name, value):
        setattr(target, name, value)
    run, _ = _job_seam(root, fake, setter)
    scenario.controller._job_steps = lambda config: [("wa", "exp-1")]
    if case == "end_not_written":
        fab._end_run = lambda *values, **more: time.sleep(3600)

    def wa(request):
        run(request, "new_steps:1")
        time.sleep(3600)
    _own_tools(scenario, wa, setter)
    _create(scenario)
    runtime.start()
    runtime.submit(WORKFLOW, "run-one")
    time.sleep(3600)


def _kill_ar(tmp_path, stand_in, case, found):
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_job_record_whole_bounded_and_truthful import child_main; "
            "child_main(*sys.argv[1:])" % (str(here.parents[2]), str(Path(fab.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(stand_in.root), str(stand_in.fake), case],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def check():
            if ar.poll() is not None:
                raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-3000:])
            return found()
        row = _until(check, 120, "the job to have finished")
        time.sleep(0.5)
        os.kill(ar.pid, signal.SIGKILL)
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    _until(lambda: not _job_processes(stand_in.fake), 15, "no job process to be left")
    return row


def _first_row(stand_in, ended):
    state = stand_in.root / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-wa") / "state.json"
    if not state.exists():
        return None
    rows = json.loads(state.read_text())["runs"]
    if not rows or rows[0]["ended"] is not ended or not (Path(rows[0]["records"]) / "job.json").exists():
        return None
    return rows[0]


@SANDBOX
def test_real_child_a_job_that_had_finished_when_ar_was_killed_is_not_recorded_as_interrupted_while_running(
        tmp_path, stand_in, monkeypatch):
    row = _kill_ar(tmp_path, stand_in, "end_not_written", lambda: _first_row(stand_in, False))
    assert row["ended"] is False and len(_markers(stand_in.root)) == 1
    again = _start_again(tmp_path, stand_in, monkeypatch, lambda run, request: run(request, "report"), "job")
    assert again.result["status"] == "accepted", again.result["reason"]
    old, new = _rows(stand_in)
    # Before Source327a: stopped_by "ar_restarted", "AR restarted while it was running": the job had finished.
    assert (old["code"], old["stopped_by"], old["patch_files"]) == ("cli_job_interrupted", "result_not_saved", 1)
    stop, = again.notice["job_report"]["stops"]
    assert stop["line"] == ("The worker job on codex for step wa stopped: it had finished, but AR restarted before "
                            "its step's result was saved. Kept: its changes so far are kept as a patch (1 file "
                            "changed).")
    given, = again.seen
    assert "The previous session stopped early (AR restarted before its result was saved)" in given["prompt"]
    # sw24 (B): its work was taken, so the next job starts from a fresh copy of the project (this seam's stand-in
    # capture keeps nothing in a store, so the copy's content is not what is checked here; the real-git proof is
    # test_job_copy_holds_project_sw24).
    assert new["ok"] is True and given["copy"] != Path(old["copy"])
    assert "was taken into the project, so this folder holds it already" in given["prompt"]
    assert _markers(stand_in.root) == []


@SANDBOX
def test_real_child_a_job_whose_end_was_recorded_and_whose_step_result_was_not_saved_runs_again_by_itself(
        tmp_path, stand_in, monkeypatch):
    row = _kill_ar(tmp_path, stand_in, "result_not_saved", lambda: _first_row(stand_in, True))
    assert row["ended"] is True and row["ok"] is True and _markers(stand_in.root) == []
    again = _start_again(tmp_path, stand_in, monkeypatch, lambda run, request: run(request, "report"), "job")
    result = again.result
    # Before Source327a: ("blocked", "ar_restarted"): the row had its end, so the step stayed running, "unknown".
    assert result["status"] == "accepted", result["reason"]
    assert len(result["rounds"]) == 2 and len(again.calls) == 1 and again.calls[0] != row["request_id"]
    failed = _failed_record(again.scenario, result["rounds"][0]["operation_id"])
    assert failed["error_code"] == "cli_job_interrupted" and failed["recorded_after_restart"] is True
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["workload_id"], decision["code"], decision["action"]) == ("wa", "cli_job_interrupted", "retry")
    old, new = _rows(stand_in)
    assert (old["ok"], old["code"], old["request_id"]) == (True, None, row["request_id"]), "its own end stands"
    given, = again.seen
    # sw24 (B): a fresh copy of the project, which holds the finished job's work (see the note above).
    assert new["ok"] is True and given["copy"] != Path(old["copy"])
    assert "was taken into the project, so this folder holds it already" in given["prompt"]
    assert "job_report" not in again.notice or not again.notice["job_report"].get("stops"), "no job was stopped"
