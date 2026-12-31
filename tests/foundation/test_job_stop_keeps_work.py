"""Source318a (baby step 5, build 2): every stop keeps the work and says why.

A run is in AR's record before its job starts; a run with a start and no end whose AR process is gone is an
interrupted run (its private folder removed, its changes read, "AR restarted"). AR's own diff step follows its own
progress. The job's own stop names are known codes. The lead's completion notice names a moved time limit and each
stopped job with what was kept.

The tests marked SANDBOX run the stand-in CLI of test_job_vouched_limit (the same script, with scenarios added) as a
real child process in the real job sandbox, through AR's worker step (run_worker): its area, record, copies, the job
runner, the diff step. No test opens or reads a login file: the private home's stand-in is a file the stand-in CLI
writes itself.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko.cli_job_runner import JobSettings, StepStalled, _watched_step
from agent_rocko.cli_job_watch import JobLimits
from agent_rocko.model_failure_steps import next_step
from agent_rocko.provider_failure_receipts import capture_provider_failure, restore_provider_failure
from agent_rocko.workflow_failure_recovery import failure_action
from .test_job_vouched_limit import FAKE_CLI, SANDBOX

_RMTREE = shutil.rmtree  # The real one: monkeypatch is undone only after project_area ends.
POSIX = pytest.mark.skipif(os.name != "posix", reason="AR's jobs and their copies run on Linux")
JOB_CODES = ("cli_job_capture_failed", "cli_job_copy_failed", "cli_job_failed", "cli_job_project_changed",
             "cli_sandbox_unavailable", "job_looping", "job_waiting_input")


@pytest.fixture
def project_area():
    """A project with one commit. The path is short: a job's proxy socket, under AR's state folder, must fit Linux's
    107 bytes (run_worker's area adds two 16-character folder names)."""
    root = Path("/var/tmp/a318") / uuid.uuid4().hex[:6]
    project = root / "project"
    project.mkdir(parents=True)
    (project / "app.py").write_text("print('one')\n")
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
    yield root
    _RMTREE(root, ignore_errors=True)


@pytest.fixture(autouse=True)
def _fresh_lock_proof():
    """Whether a file lock excludes in a markers folder is proven once per process; each test proves it again."""
    fab._LOCKS_PROVEN.clear()
    yield
    fab._LOCKS_PROVEN.clear()


# --- AR's own step on a job's copy follows its own progress -----------------------------------------------------------

@pytest.fixture
def quick_watch(monkeypatch):
    """The step watch on a short clock: quiet for 3 s is a stall, sampled every half second."""
    monkeypatch.setattr(cli_job_runner, "STEP_QUIET_SECONDS", 3.0)
    monkeypatch.setattr(cli_job_runner, "_GIT_SAMPLE_SECONDS", 0.5)


def _sh(script, **more):
    return _watched_step(["/bin/sh", "-c", script], env={"PATH": "/usr/bin:/bin"}, **{"far_seconds": 60, **more})


@POSIX
def test_a_step_with_nothing_moving_is_a_stall_and_its_processes_are_gone(quick_watch, tmp_path):
    started = time.monotonic()
    with pytest.raises(StepStalled):
        _sh(f"echo $$ > {tmp_path}/pid; sleep 300.71; true")
    assert 3 <= time.monotonic() - started <= 8
    pid = int((tmp_path / "pid").read_text())
    time.sleep(0.2)
    assert not Path(f"/proc/{pid}").exists(), "the stalled step was killed"
    assert not _job_processes("300.71"), "and so was the process it had started"
    assert "no progress for 3 seconds" in cli_job_runner.step_words(StepStalled("x"))


@POSIX
@pytest.mark.parametrize("script, moving", [
    ("i=0; while [ $i -lt 16 ]; do echo tick; sleep 0.5; i=$((i+1)); done", "its output"),
    ("i=0; while [ $i -lt 16 ]; do echo tick >&2; sleep 0.5; i=$((i+1)); done", "its error output"),
    ("end=$(( $(date +%s) + 8 )); while [ $(date +%s) -lt $end ]; do :; done", "its CPU time"),
    ("i=0; while [ $i -lt 16 ]; do echo x >> \"$GROWS\"; sleep 0.5; i=$((i+1)); done", "a file it writes"),
], ids=["output", "errors", "cpu", "file"])
def test_a_slow_step_that_keeps_moving_is_not_cut(quick_watch, tmp_path, script, moving):
    """Each runs about 8 s, well past the 3 s that count as a stall, and finishes."""
    started = time.monotonic()
    returncode, out, err = _watched_step(["/bin/sh", "-c", script], far_seconds=60,
                                         env={"PATH": "/usr/bin:/bin", "GROWS": str(tmp_path / "patch")})
    assert returncode == 0 and time.monotonic() - started >= 7, moving


@POSIX
def test_a_step_that_moves_and_never_finishes_ends_at_the_far_end(quick_watch):
    with pytest.raises(subprocess.TimeoutExpired) as ended:
        _sh("while :; do echo tick; sleep 0.2; done", far_seconds=4)
    assert "still running after 4 seconds" in cli_job_runner.step_words(ended.value)


@POSIX
def test_after_a_stop_a_step_that_still_moves_gets_a_short_time_not_its_far_end(quick_watch, monkeypatch):
    monkeypatch.setattr(cli_job_runner, "STEP_AFTER_STOP_SECONDS", 3.0)
    loop, stop = "while :; do echo tick; sleep 0.2; done", threading.Event()
    threading.Timer(2.0, stop.set).start()
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as ended:
        _sh(loop, far_seconds=60, cancellation=stop)
    assert 4.5 <= time.monotonic() - started <= 10, "two seconds until the stop, then three more"
    assert cli_job_runner.step_words(ended.value) == "it was still running 3 seconds after the stop and was ended"
    # A step that finishes inside that time is not cut.
    assert _sh("sleep 1; echo done", cancellation=stop)[:2] == (0, b"done\n")
    # Its own far end, when that is nearer, ends it in its own words.
    with pytest.raises(subprocess.TimeoutExpired) as ended:
        _sh(loop, far_seconds=2, cancellation=stop)
    assert cli_job_runner.step_words(ended.value) == "it was still running after 2 seconds and was stopped"


def test_the_diff_step_has_no_fixed_limit_left():
    assert not hasattr(cli_job_runner, "DIFF_SECONDS")
    assert cli_job_runner.STEP_QUIET_SECONDS == cli_job_runner._GIT_QUIET_SECONDS == 60.0
    assert cli_job_runner.STEP_AFTER_STOP_SECONDS == 300.0, "after a Stop: the old limit"


# --- The job's own stop names are known codes --------------------------------------------------------------------------

@pytest.mark.parametrize("code", JOB_CODES)
def test_a_job_s_own_stop_keeps_its_name_in_the_failure_record(code):
    facts = capture_provider_failure(fab.OwnToolsError(code, "private detail"))
    assert facts["code"] == code and facts["category"] == "provider", "no longer renamed provider_failed"
    assert restore_provider_failure(facts).code == code
    # A changed project can't be carried on by any route. A refused sandbox can be one route's own problem (its
    # program folder, login file, hosts list): it keeps its name and moves on, as before this build.
    stops = code == "cli_job_project_changed"
    assert next_step(code) == (None if stops else "fallback")
    assert failure_action(facts) == (None if stops else "fallback"), "the table's stop line is reached"


def test_a_code_nobody_named_is_still_renamed():
    assert capture_provider_failure(fab.OwnToolsError("something_new", "x"))["code"] == "provider_failed"


# --- AR's record of a run ------------------------------------------------------------------------------------------------

def _seam(root, setter, adapter=None, job=None, limits=None):
    """run_worker itself (AR's real area, record, copies and checks) on a stand-in route. `job` stands in for the CLI
    job; None runs AR's real job runner. `setter(object, name, value)` is monkeypatch.setattr in a test."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.row = SimpleNamespace(root=root / "state"), {"id": "codex"}
    cli.adapter = adapter or SimpleNamespace(provider_name="codex")
    cli.run_job = lambda run_job, *, cancellation=None, owner=None, purpose=None, on_wait=None: run_job(cli.adapter, cancellation)
    if job is not None:
        setter(cli_job_runner, "run_cli_job", job)
    setter(fab, "_project_source", lambda authority, experiment_id: (root / "project", "git"))
    setter(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    setter(fab, "_job_settings", lambda cli: JobSettings(limits=limits or JobLimits()))
    # AR's copy-back into the experiment tree and the result object are not under test here.
    setter(fab, "capture", lambda fabric, **values: {"included": [
        {"path": name, "change": "modified"} for _, name in fab._changed_names(values["records"])], "outside": []})
    setter(fab, "_result", lambda cli, request, content, started_ns, outcome, events: SimpleNamespace(
        content=content, outcome=outcome))

    def run(prompt="Do it.", step="edit", **more):
        # Source339a (b): the task's grant, read again before the copy and before the capture, is active.
        fabric = SimpleNamespace(workspace_experiments=None, task_workspace_authority=SimpleNamespace(
            assignment_context=lambda capsule_id, original: {"state": "active", "options": {
                "experiment_id": "exp-1", "editable_paths": ["app.py"]}}))
        return fab.run_worker(fabric, executor=cli, capsule_id="w1",
                              spec={"workload_id": step}, request=SimpleNamespace(request_id="r"), prompt=prompt,
                              workspace_task={"options": {"experiment_id": "exp-1", "editable_paths": ["app.py"]}},
                              workflow_context={"original_request": {"origin": "stand-in"}}, **more)
    return run, cli


def _area(root, step="edit"):
    return root / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-" + step)


def _runs(root, step="edit"):
    return json.loads((_area(root, step) / "state.json").read_text())["runs"]


def _markers(root):
    folder = root / "state" / "cli-jobs" / "running"
    return sorted(folder.iterdir()) if folder.is_dir() else []


def _fake_job(ok=True, code=None, stopped_by=None, diff=None, edit=None, final="handoff: done", seen=None):
    """A stand-in for the CLI job that writes what a real one leaves: the records folder, a patch, the names list."""
    def job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, tmp_files):
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        if seen is not None:
            seen.append({"prompt": prompt, "files": dict(tmp_files), "copy": Path(copy),
                         "app": (Path(copy) / "app.py").read_text(), "job_root": Path(job_root)})
        made = diff
        if made is None:
            made = {"patch_bytes": 0}
            (records / "diff.patch").write_bytes(b"")
            if edit:
                (Path(copy) / "app.py").write_text(edit)
                patch = subprocess.run(["git", "-C", str(copy), "diff"], capture_output=True, check=True).stdout
                (records / "diff.patch").write_bytes(patch)
                (records / "diff.names").write_bytes(b"M\0app.py\0")
                made = {"patch_bytes": len(patch)}
        return SimpleNamespace(ok=ok, code=code, stopped_by=stopped_by, cancel_reason=None, message=None,
                               provider="codex", final_text=final, steps=[{"label": "edit app.py"}],
                               watch={"seconds": 1.0}, copy_seconds=0.01, context={}, records=str(records), diff=made)
    return job


@POSIX
def test_a_run_is_in_ar_s_record_before_its_job_starts_and_ended_after(project_area, monkeypatch):
    during = {}

    def job(adapter, **values):
        during["runs"] = _runs(project_area)
        during["markers"] = _markers(project_area)
        during["held"] = fab._claim(during["markers"][0]) is None
        return _fake_job(edit="print('two')\n")(adapter, **values)
    run, _ = _seam(project_area, monkeypatch.setattr, job=job)
    run()
    row, = during["runs"]
    assert row["ended"] is False and row["ok"] is False and row["role"] == "worker" and row["operation"] == "edit"
    assert Path(row["job_root"]).name.startswith("run-1-") and row["records"] == row["job_root"] + "/records"
    assert len(row["base"]) == 40 and Path(row["copy"]).is_dir() and type(row["started_at_ns"]) is int
    assert [str(path) for path in during["markers"]] == [row["marker"]]
    assert during["held"], "this process holds the run's marker while its job runs"
    done, = _runs(project_area)
    assert done["ended"] is True and done["ok"] is True and done["ended_at_ns"] >= done["started_at_ns"]
    assert done["patch_files"] == 1 and done["patch_bytes"] > 0 and done["diff_problem"] is None
    assert _markers(project_area) == [], "the marker goes when the run ends"


@POSIX
def test_a_job_that_never_ran_to_an_outcome_leaves_no_run_and_a_step_that_could_not_start_is_named(
        project_area, monkeypatch):
    from agent_rocko.cli_job_sandbox import SandboxUnavailable

    def refused(adapter, **values):
        raise SandboxUnavailable("no sandbox here")
    run, _ = _seam(project_area, monkeypatch.setattr, job=refused)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cli_sandbox_unavailable"
    row, = _runs(project_area)
    assert (row["code"], row["not_started"], row["no_job_ran"], row["ended"]) == (
        "cli_sandbox_unavailable", True, True, True)
    assert _markers(project_area) == []
    said = fab.stop_said(row)
    assert said["line"] == ("The worker job on codex for step edit stopped: it could not be contained here, so it "
                            "was not run. Kept: no job ran, so there is nothing to keep.")
    # A wait that was cancelled (not an own-tools failure) leaves nothing at all, as before.
    from agent_rocko.model_provider import ModelExecutionCancelled

    def cancelled(adapter, **values):
        raise ModelExecutionCancelled()
    run, _ = _seam(project_area, monkeypatch.setattr, job=cancelled)
    with pytest.raises(ModelExecutionCancelled):
        run()
    assert len(_runs(project_area)) == 1 and _markers(project_area) == []
    # The step that could not start is never what a next try continues from: the next job is a first job.
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    assert "previous session" not in seen[0]["prompt"].lower() and "ar-handoff.txt" not in seen[0]["files"]


@SANDBOX
def test_the_next_try_is_told_truthfully_what_it_starts_from(project_area, monkeypatch):
    seen = []
    # 1. A stopped job that left a patch: the next try has its work.
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="timeout", stopped_by="no_progress", edit="print('two')\n"))
    with pytest.raises(fab.OwnToolsError):
        run()
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="job_looping", stopped_by="looping", seen=seen,
        diff={"error": "diff_stalled", "detail": "the step that reads the job's changes did not finish: it made no "
                                                 "progress for 60 seconds and was stopped"}))
    with pytest.raises(fab.OwnToolsError):
        run()
    assert seen[-1]["app"] == "print('two')\n", "the stopped job's patch was applied to a fresh copy"
    assert "Earlier work on this change is in the folder already" in seen[-1]["prompt"]
    assert "The previous session stopped early (no_progress)" in seen[-1]["prompt"]
    # 2. A stopped job whose diff step did not finish: the next try starts from scratch and is told so, with why.
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(ok=False, code="timeout", stopped_by="lease_end",
                                                                    seen=seen))
    with pytest.raises(fab.OwnToolsError):
        run()
    prompt = seen[-1]["prompt"]
    assert seen[-1]["app"] == "print('one')\n"
    assert ("The previous session's changes could not be carried into this folder (the step that reads the job's "
            "changes did not finish: it made no progress for 60 seconds and was stopped). This folder is the project "
            "as it is now, with any work AR has taken from other jobs since: start your own work from scratch.") in prompt
    assert "Earlier work on this change is in the folder already" not in prompt
    assert "The previous session stopped early (looping)" in prompt and "ar-handoff.txt" in seen[-1]["files"]
    # 3. A stopped job that had changed nothing: said as it is.
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    assert "The previous session had changed no file, so this folder is the project as it is now." in seen[-1]["prompt"]
    assert "Earlier work on this change" not in seen[-1]["prompt"]
    # 4. sw24 (B): a repair round after a finished job starts from a fresh copy of the project, which holds that work.
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    assert "was taken into the project, so this folder holds it already" in seen[-1]["prompt"]
    assert seen[-1]["copy"] != seen[-2]["copy"]


@POSIX
def test_a_finished_job_whose_changes_cannot_be_read_says_so_in_plain_words(project_area, monkeypatch):
    detail = "the step that reads the job's changes did not finish: it made no progress for 60 seconds and was stopped"
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(diff={"error": "diff_stalled", "detail": detail}))
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cli_job_capture_failed"
    assert str(stopped.value) == ("The job finished, but AR could not take what it changed into the project: "
                                  + detail + " (diff_stalled). Nothing of its work is kept; the next try starts from "
                                    "the project as it is now.")
    row, = _runs(project_area)
    assert (row["ok"], row["code"], row["patch"], row["ended"]) == (False, "cli_job_capture_failed", None, True)
    assert row["diff_problem"] == detail
    assert fab.stop_said(row)["line"] == (
        "The worker job on codex for step edit stopped: it finished, but AR could not take what it changed into "
        "the project. "
        "Kept: nothing was kept: " + detail + ".")


def test_each_stop_is_said_with_its_reason_and_what_was_kept(tmp_path):
    # Source327a (item 8): a patch is called kept only while its file is there, so the rows name a real file.
    (tmp_path / "p").write_bytes(b"0123456789")
    p = str(tmp_path / "p")
    base = {"role": "worker", "provider": "grok", "operation": "edit", "code": "timeout"}
    said = fab.stop_said({**base, "stopped_by": "nothing_new", "patch": p, "patch_bytes": 10, "patch_files": 2})
    assert said["reason"] == "it was busy but did nothing new for a whole watch period"
    assert said["kept"] == "its changes so far are kept as a patch (2 files changed)"
    assert fab.stop_said({**base, "stopped_by": "no_progress", "patch": p, "patch_bytes": 9,
                          "patch_files": 1})["kept"] == "its changes so far are kept as a patch (1 file changed)"
    assert fab.stop_said({**base, "stopped_by": "workflow_deadline", "code": "cancelled", "patch": p,
                          "patch_bytes": 0})["line"] == (
        "The worker job on grok for step edit stopped: the workflow's time limit ended it. "
        "Kept: nothing to keep (it had changed no file).")
    assert fab.stop_said({**base, "code": fab.INTERRUPTED, "stopped_by": fab.AR_RESTARTED, "patch": p,
                          "patch_bytes": 5, "patch_files": 3})["line"] == (
        "The worker job on grok for step edit stopped: AR restarted while it was running. "
        "Kept: its changes so far are kept as a patch (3 files changed).")
    review = fab.stop_said({"role": "reviewer", "provider": "codex", "operation": "review1", "code": "job_looping",
                            "stopped_by": "looping"})
    assert review["line"] == ("The reviewer job on codex for step review1 stopped: it repeated the same step with "
                              "the same result. Kept: nothing to keep (a review changes no file).")
    assert fab.stop_said({**base, "code": "brand_new_code", "stopped_by": None})["reason"] == "brand_new_code"


# --- An interrupted run, with a stand-in job --------------------------------------------------------------------------

def _interrupted_run(project_area, monkeypatch, *, reviewer=False):
    """What AR's record and disk hold when AR's process ended under a job: a row with a start and no end, a marker
    nobody holds, the job's private folders (a stand-in file in its home), and the half-done edit in its copy."""
    from agent_rocko.cli_job_runner import make_job_copy, read_job_copy_record
    cli = SimpleNamespace(owner=SimpleNamespace(root=project_area / "state"))
    area = fab._area(cli, "exp-1", "workload-edit")
    copy = make_job_copy(project_area / "project", area / "copy-1-aaaa")
    (copy / "app.py").write_text("print('half done')\n")
    (copy / "new.py").write_text("print('new')\n")
    job_root = area / "run-1-bbbb"
    for name in ("home/.grok", "tmp", "run", "etc", "records"):
        (job_root / name).mkdir(parents=True)
    (job_root / "home" / ".grok" / "stand-in.json").write_text("a stand-in file, not a login")
    state = fab._read_state(area)
    state["copy"], state["base_tree"] = str(copy), read_job_copy_record(copy).get("tree")
    run = {"run": 1, "provider": "codex", "tools": "own", "role": "reviewer" if reviewer else "worker",
           "source": "git", "copy": str(copy), "job_root": str(job_root), "records": str(job_root / "records"),
           "base": None if reviewer else read_job_copy_record(copy)["base"], "ok": False, "code": None,
           "stopped_by": None, "operation": "edit"}
    claim = fab._begin_run(area, state, run)
    claim.close()  # AR's process is gone: nobody holds the marker.
    return area, job_root


@SANDBOX
def test_an_interrupted_run_is_recovered_at_the_next_start_and_its_work_reaches_the_next_try(
        project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    first, second = _runs(project_area)
    assert (first["ended"], first["ok"], first["code"], first["stopped_by"]) == (
        True, False, "cli_job_interrupted", "ar_restarted")
    assert first["patch_files"] == 2 and b"half done" in Path(first["patch"]).read_bytes()
    # The private folders are gone, whole; the records stay.
    assert sorted(path.name for path in job_root.iterdir()) == ["records"]
    assert _markers(project_area) == []
    # The next try got the work, and the reason in plain words.
    assert seen[0]["app"] == "print('half done')\n" and (seen[0]["copy"] / "new.py").exists()
    assert seen[0]["copy"] != Path(first["copy"]), "a fresh copy plus the patch, never the interrupted job's tree"
    assert "The previous session stopped early (AR restarted)" in seen[0]["prompt"]
    assert b"stopped: AR restarted." in seen[0]["files"]["ar-handoff.txt"]
    assert second["ok"] is True and second["ended"] is True
    assert fab.stop_said(first)["line"] == (
        "The worker job on codex for step edit stopped: AR restarted while it was running. "
        "Kept: its changes so far are kept as a patch (2 files changed).")


@POSIX
def test_a_run_whose_marker_is_held_is_still_running_and_is_left_alone(project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    row = fab._read_state(area)["runs"][0]
    held = fab._claim(Path(row["marker"]))  # Another AR process (here: another holder) is running it.
    try:
        assert fab.recover_interrupted_jobs(area.parent.parent) == 0
        assert fab._recover_interrupted(area, fab._read_state(area)) == 0
        assert (job_root / "home" / ".grok" / "stand-in.json").exists() and _runs(project_area)[0]["ended"] is False
        # A new job on the same step while that one runs: it is a first job, and the running one is not touched.
        seen = []
        run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
        run()
        assert "previous session" not in seen[0]["prompt"].lower() and seen[0]["app"] == "print('one')\n"
        running, new = _runs(project_area)
        assert running["ended"] is False and new["ok"] is True and (job_root / "home").exists()
    finally:
        held.close()


@SANDBOX
def test_the_sweep_recovers_every_area_with_a_marker_and_removes_only_a_marker_no_run_names(project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    running = area.parent.parent / "running"
    (running / "stray.json").write_text(json.dumps({"area": str(area)}))  # AR ended before the row was written.
    (running / "unreadable.json").write_text("")
    (running / ".lock-proof-1-leftover").write_text("")  # Not a marker: never read, never removed.
    # A marker that names an area outside this root (a copy of this one, with its own interrupted run): never
    # recovered from here, and left where it is.
    elsewhere = project_area / "elsewhere" / "a" / "b"
    shutil.copytree(area, elsewhere, symlinks=True)
    (running / "foreign.json").write_text(json.dumps({"area": str(elsewhere)}))
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    # Source327a (item 5): the empty marker nobody holds is removed too (before, it stayed for ever).
    assert sorted(path.name for path in _markers(project_area)) == [".lock-proof-1-leftover", "foreign.json"]
    assert not (job_root / "home").exists()
    assert json.loads((elsewhere / "state.json").read_text())["runs"][0]["ended"] is False
    row, = _runs(project_area)
    assert row["code"] == "cli_job_interrupted" and row["patch_files"] == 2
    assert fab.recover_interrupted_jobs(area.parent.parent) == 0, "once"


@POSIX
def test_an_unreadable_record_leaves_its_marker_and_the_job_s_folder_where_they_are(project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    record = (area / "state.json").read_text()
    (area / "state.json").write_text("{ not json")
    assert fab.recover_interrupted_jobs(area.parent.parent) == 0
    assert len(_markers(project_area)) == 1 and (job_root / "home" / ".grok" / "stand-in.json").exists()
    # With the marker in hand the record is read again; when that fails the marker stays for the next look.
    (area / "state.json").write_text(record)
    state = fab._read_state(area)
    (area / "state.json").write_text("{ not json")
    with pytest.raises(ValueError):
        fab._recover_interrupted(area, state)
    assert len(_markers(project_area)) == 1 and (job_root / "home").exists()
    (area / "state.json").write_text(record)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1 and _markers(project_area) == []


@POSIX
def test_a_marker_s_path_must_still_be_this_file_for_a_recovery_to_take_it(project_area, monkeypatch):
    """A job's end removes its marker and then lets go of it. A look that had opened the marker just before must
    not take the run for an interrupted one."""
    folder = project_area / "state" / "cli-jobs" / "running"
    folder.mkdir(parents=True)
    marker = folder / "a-b-run-1-x.json"
    held, real = fab._claim(marker), fab._flock  # The job, running.

    def ending(handle):
        fab._release(marker, held)  # The job ends exactly now: its marker is removed, then let go.
        return real(handle)
    monkeypatch.setattr(fab, "_flock", ending)
    assert fab._claim(marker, create=False) is None
    monkeypatch.setattr(fab, "_flock", real)
    assert fab._claim(marker, create=False) is None and not marker.exists(), "no marker: no run, and none is made"


def test_a_run_s_record_takes_the_patch_that_is_in_its_records_whichever_diff_step_left_it(tmp_path):
    """Source323a (A2): the patch in the records is always a whole one, so an earlier one stands when a later diff
    step gave none. (Source318a had a recovery count only its own diff: the earlier patch was removed first.)"""
    records = tmp_path / "records"
    records.mkdir()
    run = {"records": str(records)}
    fab._kept(run, {"error": "diff_failed", "detail": "the step failed"})
    assert (run["patch"], run["patch_bytes"], run["diff_problem"]) == (None, None, "the step failed")
    (records / "diff.patch").write_bytes(b"older\n")
    for diff in ({"error": "diff_failed", "detail": "the step failed"}, {}, {"patch_bytes": 6}):
        fab._kept(run, diff)
        assert (run["patch"], run["patch_bytes"], run["diff_problem"]) == (str(records / "diff.patch"), 6, None)


# --- Fix 1: no real lock, no recovery -------------------------------------------------------------------------------------

@POSIX
def test_the_lock_is_proven_real_on_the_folder_that_holds_the_markers(project_area):
    folder = project_area / "state" / "cli-jobs" / "running"
    folder.mkdir(parents=True)
    assert fab._locks_exclude(folder) is True and list(folder.iterdir()) == [], "the proof leaves nothing behind"
    assert fab._LOCKS_PROVEN == {str(folder): True}
    assert fab._locks_exclude(project_area / "absent") is False and str(project_area / "absent") not in fab._LOCKS_PROVEN


@POSIX
def test_where_a_lock_does_not_exclude_nothing_is_recovered_and_the_log_says_so(project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    logged = []

    def log(event_type, message, details):
        logged.append(event_type)
    monkeypatch.setattr(fab, "_flock", lambda handle: True)  # A mount where every handle "gets" the lock.
    assert fab.recover_interrupted_jobs(area.parent.parent, log=log) == 0
    assert fab._recover_interrupted(area, fab._read_state(area), log=log) == 0
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    run()  # The step's own next job starts as a first job; the run that may still be running is not touched.
    assert (job_root / "home" / ".grok" / "stand-in.json").exists() and _runs(project_area)[0]["ended"] is False
    assert logged == ["cli_job.recovery_off"], "said once per process"
    assert len(_markers(project_area)) == 1, "the proof's own file is gone"
    # No file locks at all on this system: the same.
    fab._LOCKS_PROVEN.clear()
    monkeypatch.setattr(fab, "_flock", lambda handle: None)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 0 and (job_root / "home").exists()
    run(step="other")
    assert _runs(project_area, "other")[0]["ended"] is True and _runs(project_area)[0]["ended"] is False


# --- Fix 2: nothing is removed outside the run's own area ---------------------------------------------------------------

@POSIX
@pytest.mark.parametrize("how", ["outside", "another_area", "symlink", "copy_outside", "marker_elsewhere"])
def test_a_record_that_names_a_folder_outside_its_own_area_removes_nothing(project_area, monkeypatch, how):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    victim = project_area / "victim"
    (victim / "home").mkdir(parents=True)
    (victim / "home" / "keep.txt").write_text("keep")
    state = fab._read_state(area)
    row = state["runs"][0]
    if how == "outside":
        row["job_root"] = str(victim)
    elif how == "another_area":
        other = area.parent / "0123456789abcdef" / "run-1-bbbb"
        shutil.copytree(job_root, other)
        row["job_root"], victim = str(other), other
    elif how == "symlink":
        (area / "run-9-link").symlink_to(victim, target_is_directory=True)
        row["job_root"] = str(area / "run-9-link")
    elif how == "copy_outside":
        row["copy"] = str(victim)
    else:
        row["marker"] = str(project_area / "elsewhere" / "m.json")
    fab._write_state(area, state)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    row, = _runs(project_area)
    assert (row["ended"], row["code"], row["patch"]) == (True, "cli_job_interrupted", None)
    assert row["diff_problem"] == ("AR could not read what the interrupted job changed: its record names a folder "
                                   "that is not plainly inside its own area, so nothing was removed")
    assert (victim / "home").is_dir() and (job_root / "home" / ".grok" / "stand-in.json").exists()
    assert not list(area.glob("recover-*")), "no sandbox was made either"


# --- Fix 3: nothing runs on top of a private folder that could not be removed ---------------------------------------------

@SANDBOX
def test_a_private_folder_that_cannot_be_removed_is_recorded_and_the_recovery_runs_in_folders_of_its_own(
        project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    real_rmtree, real_box, roots, logged = shutil.rmtree, cli_job_runner.JobSandbox, [], []

    def stubborn(path, *args, **kwargs):
        if Path(path) != job_root / "home":
            real_rmtree(path, *args, **kwargs)

    def box(**values):
        roots.append(Path(values["job_root"]))
        return real_box(**values)
    monkeypatch.setattr(shutil, "rmtree", stubborn)
    monkeypatch.setattr(cli_job_runner, "JobSandbox", box)
    assert fab.recover_interrupted_jobs(
        area.parent.parent, log=lambda event_type, message, details: logged.append(event_type)) == 1
    monkeypatch.setattr(shutil, "rmtree", real_rmtree)
    row, = _runs(project_area)
    assert row["private_folder_left"] is True and logged == ["cli_job.private_folder_left"]
    assert row["patch_files"] == 2, "the work is still read and kept"
    root, = roots
    assert root.parent == area and root.name.startswith("recover-1-") and root != job_root
    assert not root.exists(), "the recovery's own folders are gone again"
    assert sorted(path.name for path in job_root.iterdir()) == ["home", "records"], "nothing was made on top of it"


# --- Fix 7: a recovery keeps only what its own diff produced --------------------------------------------------------------

@SANDBOX
def test_a_recovery_whose_own_diff_cannot_be_made_leaves_an_earlier_patch_where_it_is(project_area, monkeypatch):
    """Source323a (A2). Before, the earlier patch and names were removed before the new diff ran, and stayed gone
    when it failed. (test_login_copy_and_patch_stay.py has the real earlier patch and the next try.)"""
    area, job_root = _interrupted_run(project_area, monkeypatch)
    (job_root / "records" / "diff.patch").write_bytes(b"a patch an earlier step left\n")
    (job_root / "records" / "diff.names").write_bytes(b"M\0old.py\0")
    state = fab._read_state(area)
    state["runs"][0]["base"] = None  # So this recovery's own diff cannot be made.
    fab._write_state(area, state)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    row, = _runs(project_area)
    assert (row["patch"], row["patch_bytes"], row["patch_files"]) == (str(job_root / "records" / "diff.patch"), 29, 1)
    assert row["diff_problem"] is None
    assert (job_root / "records" / "diff.patch").read_bytes() == b"a patch an earlier step left\n"
    assert (job_root / "records" / "diff.names").read_bytes() == b"M\0old.py\0"


# --- Fix 4: only a job that never ran leaves no run -----------------------------------------------------------------------

@SANDBOX
@pytest.mark.parametrize("kind", [RuntimeError, OSError], ids=["raw_error", "typed_error"])
def test_a_job_that_ran_and_whose_end_failed_in_ar_keeps_its_run_and_its_work(project_area, monkeypatch, kind):
    def job(adapter, *, copy, job_root, **values):
        (Path(copy) / "app.py").write_text("print('two')\n")
        for name in ("home", "tmp", "records"):
            (Path(job_root) / name).mkdir(parents=True)
        error = kind("could not write /var/secret/place/job.json")
        error.job_ran = True  # What run_cli_job puts on an error that leaves it after the CLI was started.
        raise error
    run, _ = _seam(project_area, monkeypatch.setattr, job=job)
    with pytest.raises(RuntimeError if kind is RuntimeError else fab.OwnToolsError):
        run()
    row, = _runs(project_area)
    assert (row["ended"], row["ok"], row["code"], row["stopped_by"], row["patch_files"]) == (
        True, False, "cli_job_failed", "end_failed", 1)
    assert sorted(path.name for path in Path(row["job_root"]).iterdir()) == ["records"] and _markers(project_area) == []
    said = fab.stop_said(row)["line"]
    assert said == ("The worker job on codex for step edit stopped: it ran, but AR could not finish the job's end. "
                    "Kept: its changes so far are kept as a patch (1 file changed).")
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    assert seen[0]["app"] == "print('two')\n", "the work reached the next try"
    assert "The previous session stopped early (AR could not finish the job's end)" in seen[0]["prompt"]


@SANDBOX
def test_real_child_a_failure_in_ar_after_the_cli_ran_keeps_the_run_and_the_work(stand_in, monkeypatch):
    """The real job runner: the CLI runs and edits, then AR's own end of the job raises."""
    def broken(adapter, outcome):
        raise RuntimeError("AR could not note the job")
    run, seen = _real(stand_in, monkeypatch)
    monkeypatch.setattr(cli_job_runner, "_note_job", broken)
    with pytest.raises(RuntimeError) as raised:
        run(prompt="new_steps:2")
    assert raised.value.job_ran is True
    row, = _runs(stand_in.root)
    assert (row["ended"], row["code"], row["stopped_by"], row["patch_files"]) == (
        True, "cli_job_failed", "end_failed", 1)
    assert b"print('two')" in Path(row["patch"]).read_bytes() and _markers(stand_in.root) == []
    assert sorted(path.name for path in Path(row["job_root"]).iterdir()) == ["records"]
    # A job that never ran still leaves no run: an empty hosts list is refused before any CLI is started.
    monkeypatch.setattr(fab, "_job_settings", lambda cli: JobSettings(allowed_hosts=()))
    monkeypatch.setattr(JobSettings, "off_hosts", lambda self, provider: ())
    with pytest.raises(fab.OwnToolsError) as refused:
        run(prompt="report")
    assert refused.value.code == "cli_sandbox_unavailable" and refused.value.job_ran is False
    rows = _runs(stand_in.root)
    assert [(row.get("stopped_by"), row.get("no_job_ran")) for row in rows] == [("end_failed", None), (None, True)]


# --- Fix 5: a job whose end could not be written is not an interrupted one --------------------------------------------------

@POSIX
def test_a_finished_job_whose_end_could_not_be_written_is_never_taken_for_an_interrupted_one(project_area, monkeypatch):
    real_write, writes = fab._write_state, []

    def failing(area, state):
        writes.append(1)
        if len(writes) == 2:  # The run's start is written; its end is not.
            raise OSError(28, "No space left on device")
        return real_write(area, state)
    monkeypatch.setattr(fab, "_write_state", failing)
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(edit="print('two')\n"))
    # Source327a (review F4): the job's work was taken, so its result stands (before: OSError out of the step).
    run()
    monkeypatch.setattr(fab, "_write_state", real_write)
    area = _area(project_area)
    assert _runs(project_area)[0]["ended"] is False and _markers(project_area) == [], "its marker went with its end"
    # No look takes it for an interrupted run: not AR's start, not a workflow's finish.
    assert fab.recover_interrupted_jobs(area.parent.parent) == 0
    assert fab._recover_interrupted(area, fab._read_state(area)) == 0
    assert _runs(project_area)[0]["ended"] is False and _markers(project_area) == []
    # Its own step's next job closes it, with the patch its own diff step left, and says what happened.
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    first, second = _runs(project_area)
    assert (first["ended"], first["code"], first["stopped_by"], first["patch_files"]) == (
        True, "cli_job_failed", "end_not_recorded", 1)
    # sw24 (B): a fresh copy; the work is in the project (this stand-in store lays nothing over the copy).
    assert seen[0]["copy"] != Path(first["copy"]) and second["ok"] is True
    assert "The previous session stopped early (AR could not record how it ended)" in seen[0]["prompt"]
    assert fab.stop_said(first)["line"] == (
        "The worker job on codex for step edit stopped: AR could not record how it ended. "
        "Kept: its changes so far are kept as a patch (1 file changed).")


@POSIX
def test_an_interrupted_review_loses_its_private_folder_and_has_nothing_to_keep(project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch, reviewer=True)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    row, = _runs(project_area)
    assert (row["code"], row["patch"], row["diff_problem"]) == ("cli_job_interrupted", None, None)
    assert sorted(path.name for path in job_root.iterdir()) == ["records"]
    assert fab.stop_said(row)["kept"] == "nothing to keep (a review changes no file)"


@POSIX
def test_an_interrupted_run_whose_copy_is_gone_still_ends_and_says_nothing_was_kept(project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    shutil.rmtree(fab._read_state(area)["runs"][0]["copy"])
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    row, = _runs(project_area)
    assert row["ended"] is True and row["patch"] is None and not (job_root / "home").exists()
    assert row["diff_problem"] == "AR could not read what the interrupted job changed (ValueError)"
    assert str(project_area) not in fab.stop_said(row)["line"], "no path reaches the lead's text"
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    assert "could not be carried into this folder (AR could not read what the interrupted job changed" in seen[0][
        "prompt"] and "start your own work from scratch" in seen[0]["prompt"]  # sw24b (point 8)


@SANDBOX
def test_a_job_s_start_recovers_its_own_step_only_and_never_waits_behind_another_step_s_recovery(
        project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)  # Step "edit".
    real, inside, go = cli_job_runner.recover_interrupted_job, threading.Event(), threading.Event()

    def slow(**values):
        inside.set()
        assert go.wait(60)
        return real(**values)
    monkeypatch.setattr(cli_job_runner, "recover_interrupted_job", slow)
    sweep = threading.Thread(target=fab.recover_interrupted_jobs, args=(area.parent.parent,))
    sweep.start()
    try:
        assert inside.wait(30)
        run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
        started = time.monotonic()
        run(step="other")  # Another step starts while "edit" is still being recovered.
        assert time.monotonic() - started < 20 and not go.is_set()
        assert _runs(project_area, "other")[0]["ok"] is True
        assert _runs(project_area)[0]["ended"] is False and (job_root / "home").exists(), "not its to recover"
    finally:
        go.set()
        sweep.join(60)
    assert _runs(project_area)[0]["code"] == "cli_job_interrupted" and not (job_root / "home").exists()


# --- AR's start (the auditor's approval of point 1) -------------------------------------------------------------------------

@SANDBOX
def test_ar_s_start_recovers_interrupted_runs_on_a_background_thread(project_area, monkeypatch):
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    area, job_root = _interrupted_run(project_area, monkeypatch)
    logged = []
    real, go = cli_job_runner.recover_interrupted_job, threading.Event()

    def slow(**values):
        assert go.wait(60)
        return real(**values)
    monkeypatch.setattr(cli_job_runner, "recover_interrupted_job", slow)
    started = time.monotonic()
    GatewayCliRoutes(project_area / "state", operation_log=SimpleNamespace(emit=lambda **row: logged.append(row)))
    assert time.monotonic() - started < 5 and _runs(project_area)[0]["ended"] is False, "the start did not wait"
    go.set()
    _until(lambda: _runs(project_area)[0]["ended"] is True, 60, "the recovery at AR's start")
    row, = _runs(project_area)
    assert (row["code"], row["patch_files"]) == ("cli_job_interrupted", 2) and not (job_root / "home").exists()
    said = _until(lambda: [row for row in logged if row["event_type"] == "cli_job.recovered_at_start"], 10, "the log")
    assert said[0]["details"] == {"runs": 1} and said[0]["level"] == "INFO"


@POSIX
def test_a_recovery_that_fails_at_ar_s_start_is_swallowed_and_logged_and_no_markers_means_no_thread(
        project_area, monkeypatch):
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    calls, logged = [], []

    def failing(jobs_root, *, log=None):
        calls.append(threading.current_thread().name)
        raise RuntimeError("could not open /var/secret/place")
    monkeypatch.setattr(fab, "recover_interrupted_jobs", failing)
    log = SimpleNamespace(emit=lambda **row: logged.append(row))
    GatewayCliRoutes(project_area / "state", operation_log=log)  # No own-tools job has ever run here.
    (project_area / "state" / "cli-jobs" / "running").mkdir(parents=True)
    GatewayCliRoutes(project_area / "state", operation_log=log)  # The folder is there, with no marker in it.
    time.sleep(0.5)
    assert calls == [] and logged == []
    (project_area / "state" / "cli-jobs" / "running" / "a-b-run-1-x.json").write_text("{}")
    GatewayCliRoutes(project_area / "state", operation_log=log)
    _until(lambda: logged, 10, "the log line")
    assert calls == ["ar-cli-job-recovery"]
    assert (logged[0]["event_type"], logged[0]["details"]) == (
        "cli_job.recovery_failed_at_start", {"error_type": "RuntimeError"})
    assert "/var/secret" not in json.dumps(logged)

    def broken_log(**row):
        raise RuntimeError("the log is closed")
    GatewayCliRoutes(project_area / "state", operation_log=SimpleNamespace(emit=broken_log))
    GatewayCliRoutes(project_area / "state")  # No log at all.
    _until(lambda: len(calls) == 3, 10, "both recoveries to have run and failed quietly")


def _review(root, monkeypatch, job, step="review1"):
    """run_reviewer itself on a stand-in route, with an empty candidate (the candidate is not under test)."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.row, cli.adapter = SimpleNamespace(root=root / "state"), {"id": "codex"}, SimpleNamespace(
        provider_name="codex")
    cli.run_job = lambda run_job, *, cancellation=None, owner=None, purpose=None, on_wait=None: run_job(cli.adapter, cancellation)
    monkeypatch.setattr(cli_job_runner, "run_cli_job", job)
    monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (root / "project", "git"))
    monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    monkeypatch.setattr(fab, "_job_settings", lambda cli: JobSettings())
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: (b"", []))
    return fab.run_reviewer(SimpleNamespace(workspace_experiments=None), executor=cli, capsule_id="r1",
                            workload_id=step, request=SimpleNamespace(request_id="r"), prompt="Review it.",
                            worker_experiment_id="exp-1", plan_sha256="0" * 64, evidence_sha256=[], worker_ids=["edit"],
                            test_files={})


@SANDBOX
def test_a_review_s_run_is_in_the_record_before_its_job_starts_and_another_step_s_run_is_not_its_to_recover(
        project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)  # An interrupted worker run, in another step's area.
    during = {}

    def job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, reviewer, tmp_files, job_tools):
        assert reviewer is True and job_tools is None
        during["rows"] = _runs(project_area, "review1")
        during["markers"] = _markers(project_area)
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        return SimpleNamespace(ok=False, code="job_looping", stopped_by="looping", cancel_reason=None, message=None,
                               provider="codex", final_text="", steps=[], watch={"seconds": 1.0}, copy_seconds=0.01,
                               context={}, records=str(records), diff={"skipped": "reviewer: the copy was read-only"})
    with pytest.raises(fab.OwnToolsError) as stopped:
        _review(project_area, monkeypatch, job)
    assert stopped.value.code == "job_looping"
    row, = during["rows"]
    assert (row["role"], row["ended"], row["operation"], row["base"]) == ("reviewer", False, "review1", None)
    other = _runs(project_area)[0]["marker"]  # The interrupted run of the other step: not this review's.
    assert sorted(str(path) for path in during["markers"]) == sorted([row["marker"], other])
    done, = _runs(project_area, "review1")
    assert (done["ended"], done["code"], done["stopped_by"]) == (True, "job_looping", "looping")
    assert [str(path) for path in _markers(project_area)] == [other]
    assert fab.stop_said(done)["line"] == ("The reviewer job on codex for step review1 stopped: it repeated the same "
                                           "step with the same result. Kept: nothing to keep (a review changes no file).")
    # The other step's interrupted run is not this review's to recover: AR's start or its own step does that.
    assert _runs(project_area)[0]["ended"] is False and (job_root / "home").exists()

    # A review job that never ran to an outcome leaves no run of its own, and the stop is named.
    def refused(adapter, **values):
        raise OSError("no space left on device")
    with pytest.raises(fab.OwnToolsError):
        _review(project_area, monkeypatch, refused)
    rows = _runs(project_area, "review1")
    assert [(row["code"], row.get("no_job_ran")) for row in rows] == [("job_looping", None), ("cli_job_failed", True)]
    assert [str(path) for path in _markers(project_area)] == [other]


@SANDBOX
def test_a_kept_patch_whose_apply_step_stalls_is_a_copy_failure_in_plain_words(project_area, monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="timeout", stopped_by="no_progress", edit="print('two')\n"))
    with pytest.raises(fab.OwnToolsError):
        run()

    def stalled(command, **values):
        raise StepStalled("nothing moved")
    monkeypatch.setattr(cli_job_runner, "_watched_step", stalled)
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cli_job_copy_failed"
    assert ("the first job's patch could not be applied to a fresh copy: it made no progress for 60 seconds and was "
            "stopped") in str(stopped.value)
    assert len(_runs(project_area)) == 2 and _runs(project_area)[1]["no_job_ran"] is True


@SANDBOX
def test_two_steps_starting_together_after_a_restart_never_lose_the_interrupted_work(project_area, monkeypatch):
    """Another thread's sweep is in the middle of recovering the run when the run's own step starts: the step waits
    for it and continues from the interrupted work, instead of taking the run for one that is still running."""
    area, job_root = _interrupted_run(project_area, monkeypatch)
    real, inside, go = cli_job_runner.recover_interrupted_job, threading.Event(), threading.Event()

    def slow(**values):
        inside.set()
        assert go.wait(30)
        return real(**values)
    monkeypatch.setattr(cli_job_runner, "recover_interrupted_job", slow)
    sweep = threading.Thread(target=fab.recover_interrupted_jobs, args=(area.parent.parent,))
    sweep.start()
    try:
        assert inside.wait(30)
        threading.Timer(1.0, go.set).start()
        seen = []
        run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
        run()
    finally:
        go.set()
        sweep.join(30)
    assert seen[0]["app"] == "print('half done')\n" and "AR restarted" in seen[0]["prompt"]
    first, second = _runs(project_area)
    assert (first["code"], first["ended"], second["ok"]) == ("cli_job_interrupted", True, True)
    assert _markers(project_area) == []


# --- The stops of a workflow's steps, for the lead ---------------------------------------------------------------------

@POSIX
def test_the_stops_of_a_workflow_s_steps_are_read_from_ar_s_record_since_it_began(project_area, monkeypatch):
    before = time.time_ns()
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    run()  # A finished job first: it is in the record and is not a stop.
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="timeout", stopped_by="nothing_new", edit="print('two')\n"))
    with pytest.raises(fab.OwnToolsError):
        run()
    assert [row["ok"] for row in _runs(project_area)] == [True, False]
    fabric = SimpleNamespace(workspace_experiments=SimpleNamespace(
        database_path=project_area / "state" / "workspaces" / "experiments.sqlite3"))
    assert fab.jobs_root_of(fabric) == project_area / "state" / "cli-jobs"
    stops, no_end, unread = fab.jobs_seen(fabric, [("edit", "exp-1"), ("absent", "exp-9")], before)
    assert no_end == [] and unread == []
    assert [row["line"] for row in stops] == [
        "The worker job on codex for step edit stopped: it was busy but did nothing new for a whole watch period. "
        "Kept: its changes so far are kept as a patch (1 file changed)."]
    assert stops[0]["code"] == "timeout" and stops[0]["workload_id"] == "edit"
    assert fab.jobs_seen(fabric, [("edit", "exp-1")], time.time_ns()) == ([], [], []), "an earlier workflow's are not ours"
    assert fab.jobs_seen(SimpleNamespace(workspace_experiments=None), [("edit", "exp-1")], before) == ([], [], [])


# --- The stand-in CLI, the same script with scenarios added -------------------------------------------------------------

_READ = 'scenario, _, count = sys.stdin.read().strip().partition(":")'
_EDIT = 'open("app.py", "w").write("print(\'two\')\\n")  # The job\'s work: a real edit in its copy.'
assert _READ in FAKE_CLI and _EDIT in FAKE_CLI
CLI = FAKE_CLI.replace(_READ, (
    'import os, subprocess\n'
    'assignment = sys.stdin.read().split("The assignment and evidence from AR:\\n")[-1]\n'
    'scenario, _, count = assignment.strip().splitlines()[0].partition(":")'
)).replace(_EDIT, (
    'before = open("app.py").read()\n'
    'os.makedirs(os.path.expanduser("~/.codex"), exist_ok=True)  # The private home: a stand-in file, not a login.\n'
    'open(os.path.expanduser("~/.codex/stand-in.json"), "w").write("stand-in")\n'
    'if scenario != "report":\n'
    '    open("app.py", "w").write("print(\'two\')\\n")'
)) + r'''
if scenario == "report":          # Says what app.py held when the job started, and ends.
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "started with: " + before.strip()}})
    sys.exit(0)
if scenario == "loops":           # The same step with the same result, again and again.
    for n in range(60):
        step(0)
        time.sleep(0.3)
    sys.exit(0)
if scenario == "asks":            # A tool process blocked reading a terminal nobody types at.
    import pty
    pid, fd = pty.fork()
    if pid == 0:
        os.read(0, 1)
        os._exit(0)
    os.waitpid(pid, 0)
    sys.exit(0)
if scenario in ("stall_diff", "slow_diff"):  # Leaves a git filter that AR's diff step runs, in the sandbox.
    clean = "sleep 600.318" if scenario == "stall_diff" else (
        "sh -c 'i=0; while [ $i -lt 20 ]; do echo tick >&2; sleep 0.5; i=$((i+1)); done; cat'")
    subprocess.run(["git", "config", "filter.slow.clean", clean], check=True)
    open(".gitattributes", "w").write("app.py filter=slow\n")
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "left a filter"}})
    sys.exit(0)
'''


def _adapter(fake):
    return SimpleNamespace(
        provider_name="codex", login_environment_name=None, process_group_recovery_supported=True,
        reasoning_effort=None, service_tier=None, executable=str(fake), environment={},
        route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli"))


@pytest.fixture
def stand_in(project_area, installed_cli_programs):
    (project_area / "prog" / "bin").mkdir(parents=True)
    fake = project_area / "prog" / "bin" / "fakecli"
    python = cli_job_runner.job_tools_python() if sys.platform == "linux" else sys.executable
    if not python:
        pytest.skip("The stand-in needs system python3 on the sandbox's read-only /usr mount")
    fake.write_text(CLI.format(python=python))
    fake.chmod(0o755)
    return SimpleNamespace(root=project_area, project=project_area / "project", fake=fake,
                           adapter=_adapter(fake))


def _real(stand_in, monkeypatch, **limits):
    """run_worker with AR's real job runner and the stand-in CLI as a real child. Returns run and what each job got."""
    seen, real = [], cli_job_runner.run_cli_job

    def spy(adapter, **values):
        seen.append({"prompt": values["prompt"], "files": dict(values["tmp_files"]), "copy": Path(values["copy"]),
                     "job_root": Path(values["job_root"])})
        return real(adapter, **values)
    run, cli = _seam(stand_in.root, monkeypatch.setattr, adapter=stand_in.adapter, job=spy,
                     limits=JobLimits(no_progress_seconds=60.0, **limits))
    return run, seen


def child_main(root, fake):
    """The AR process of the kill test: the worker step with the real job runner, in a process of its own."""
    def setter(target, name, value):
        setattr(target, name, value)
    run, _ = _seam(Path(root), setter, adapter=_adapter(fake), limits=JobLimits(no_progress_seconds=60.0))
    run(prompt="thinks")


def _until(check, seconds, what):
    ends = time.monotonic() + seconds
    while time.monotonic() < ends:
        found = check()
        if found:
            return found
        time.sleep(0.2)
    raise AssertionError("timed out waiting for " + what)


def _job_processes(fake):
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if str(fake).encode() in (entry / "cmdline").read_bytes():
                    found.append(int(entry.name))
            except OSError:
                pass
    return found


# --- (i) AR's process killed in the middle of a job, then a new start -------------------------------------------------

@SANDBOX
def test_real_child_ar_s_process_is_killed_mid_job_and_the_next_start_recovers_the_run(stand_in, monkeypatch):
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_job_stop_keeps_work import child_main; child_main(sys.argv[1], sys.argv[2])"
            % (str(here.parents[2]), str(Path(fab.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(stand_in.root), str(stand_in.fake)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def working():
            if ar.poll() is not None:
                raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-2000:])
            if not (stand_in.root / "state" / "cli-jobs").is_dir():
                return None
            areas = [path for path in (stand_in.root / "state" / "cli-jobs").glob("*/*") if path.parent.name != "running"]
            if not areas or not (areas[0] / "state.json").exists():
                return None
            rows = json.loads((areas[0] / "state.json").read_text())["runs"]
            if not rows or not (Path(rows[0]["job_root"]) / "home" / ".codex" / "stand-in.json").exists():
                return None
            return rows[0] if (Path(rows[0]["copy"]) / "app.py").read_text() == "print('two')\n" else None
        row = _until(working, 90, "the job to start and make its edit")
        assert row["ended"] is False and _job_processes(stand_in.fake), "the job is running in the sandbox"
        os.kill(ar.pid, signal.SIGKILL)  # AR dies. No clean-up of its own runs.
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    job_root = Path(row["job_root"])
    _until(lambda: not _job_processes(stand_in.fake), 15, "the job to die with its AR process")
    # What the dead AR left: the row with no end, its marker, and the private folder with the stand-in file.
    assert _runs(stand_in.root)[0]["ended"] is False and len(_markers(stand_in.root)) == 1
    assert (job_root / "home" / ".codex" / "stand-in.json").exists()
    assert not (job_root / "records" / "job.json").exists(), "the job never wrote its own end"
    # A new start: the next job on this step.
    run, seen = _real(stand_in, monkeypatch)
    result = run(prompt="report")
    first, second = _runs(stand_in.root)
    assert (first["ended"], first["code"], first["stopped_by"], first["patch_files"]) == (
        True, "cli_job_interrupted", "ar_restarted", 1)
    assert b"print('two')" in Path(first["patch"]).read_bytes()
    assert sorted(path.name for path in job_root.iterdir()) == ["records"], "the private folder is gone, whole"
    assert _markers(stand_in.root) == []
    assert "The previous session stopped early (AR restarted)" in seen[0]["prompt"]
    assert b"stopped: AR restarted." in seen[0]["files"]["ar-handoff.txt"]
    assert "started with: print('two')" in result.content, "the interrupted job's work reached the next try"
    assert second["ok"] is True and seen[0]["copy"] != Path(first["copy"])
    assert fab.stop_said(first)["line"] == (
        "The worker job on codex for step edit stopped: AR restarted while it was running. "
        "Kept: its changes so far are kept as a patch (1 file changed).")


# --- (ii) the diff step: a stall says so, a slow one that moves is not cut ---------------------------------------------

@SANDBOX
def test_real_child_a_diff_step_that_stalls_says_so_and_the_next_try_is_told_it_starts_from_scratch(
        stand_in, monkeypatch):
    monkeypatch.setattr(cli_job_runner, "STEP_QUIET_SECONDS", 6.0)
    run, seen = _real(stand_in, monkeypatch)
    started = time.monotonic()
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="stall_diff")
    assert time.monotonic() - started < 60, "it stopped on its own stall, not on a limit"
    detail = "the step that reads the job's changes did not finish: it made no progress for 6 seconds and was stopped"
    assert stopped.value.code == "cli_job_capture_failed"
    assert str(stopped.value) == ("The job finished, but AR could not take what it changed into the project: "
                                  + detail + " (diff_stalled). Nothing of its work is kept; the next try starts from "
                                    "the project as it is now.")
    row, = _runs(stand_in.root)
    assert (row["ok"], row["code"], row["patch"], row["diff_problem"]) == (False, "cli_job_capture_failed", None, detail)
    job = json.loads((Path(row["records"]) / "job.json").read_text())
    assert job["ok"] is True and job["diff"]["error"] == "diff_stalled", "the job itself had finished"
    # The sandbox runs them in their own session; they go with its process namespace, a moment after its own process.
    _until(lambda: not _job_processes("600.318"), 5, "the stalled step's processes to be gone")
    result = run(prompt="report")
    assert "started with: print('one')" in result.content
    assert ("could not be carried into this folder (" + detail + "). This folder is the project as it is now, with "
            "any work AR has taken from other jobs since: start your own work from scratch.") in seen[1]["prompt"]


@SANDBOX
def test_real_child_a_slow_diff_step_that_keeps_moving_is_not_cut_and_the_work_is_kept(stand_in, monkeypatch):
    monkeypatch.setattr(cli_job_runner, "STEP_QUIET_SECONDS", 4.0)
    run, seen = _real(stand_in, monkeypatch)
    result = run(prompt="slow_diff")
    row, = _runs(stand_in.root)
    job = json.loads((Path(row["records"]) / "job.json").read_text())
    assert row["ok"] is True and row["patch_files"] == 2 and "error" not in job["diff"]
    assert b"print('two')" in Path(row["patch"]).read_bytes()
    assert "left a filter" in result.content and "app.py (modified)" in result.content


@SANDBOX
def test_real_child_a_stop_during_a_slow_diff_step_ends_it_after_the_short_time(stand_in, monkeypatch):
    """The job has finished; its diff step keeps moving (about 10 s here). The Stop arrives as the step starts."""
    monkeypatch.setattr(cli_job_runner, "STEP_QUIET_SECONDS", 4.0)
    monkeypatch.setattr(cli_job_runner, "STEP_AFTER_STOP_SECONDS", 3.0)
    stop, real_step = threading.Event(), cli_job_runner._watched_step

    def step(command, **values):
        if values.get("cancellation") is stop and "git read-tree" in " ".join(map(str, command)):
            stop.set()  # The person presses Stop while AR reads what the job changed.
        return real_step(command, **values)
    monkeypatch.setattr(cli_job_runner, "_watched_step", step)
    run, seen = _real(stand_in, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="slow_diff", cancellation=stop)
    assert stop.is_set() and stopped.value.code == "cli_job_capture_failed"
    assert ("the step that reads the job's changes did not finish: it was still running 3 seconds after the stop and "
            "was ended (diff_timeout)") in str(stopped.value)
    row, = _runs(stand_in.root)
    assert row["patch"] is None and row["ended"] is True


# --- (iii) one job stopped by each of its own names ---------------------------------------------------------------------

@SANDBOX
@pytest.mark.parametrize("scenario, code, word, limits", [
    ("loops", "job_looping", "looping", {}),
    ("asks", "job_waiting_input", "waiting_for_input", {}),
], ids=["looping", "waiting_for_input"])
def test_real_child_a_job_stopped_by_its_own_watch_keeps_its_name_and_its_work(stand_in, monkeypatch, scenario,
                                                                              code, word, limits):
    run, seen = _real(stand_in, monkeypatch, **limits)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt=scenario)
    assert stopped.value.code == code and stopped.value.watch_reason == word
    assert capture_provider_failure(stopped.value)["code"] == code
    row, = _runs(stand_in.root)
    assert (row["code"], row["stopped_by"], row["patch_files"], row["ended"]) == (code, word, 1, True)
    assert b"print('two')" in Path(row["patch"]).read_bytes()
    assert fab.stop_said(row)["kept"] == "its changes so far are kept as a patch (1 file changed)"


# --- (iii) through a real workflow: the recovery record and the lead's notice carry the real reason -----------------

def _recovering_workflow(tmp_path, stand_in, monkeypatch, first, second=None, record_root=None):
    """A real workflow (journal, controller, supervisor, lease broker, recovery planner, completion notice) with a
    second connected route for its worker. Worker `wa`'s first try runs `first` through AR's worker step with the
    stand-in CLI as a real child; its recovery try on the other route runs `second` (None: it answers plainly)."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_workflow_failure_recovery import _own_provider_backup, _policy
    scenario = _own_provider_backup(tmp_path, "unsupported_tool_calls", False)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    run, seen = _real(stand_in, monkeypatch)
    tries = []

    def worker(document):
        name = document["assignment"]["workload_id"]
        if name == "wa":
            tries.append("first")
            first(run)
        return json.dumps({"worker": name, "ok": True})

    def backup(document):
        if document["assignment"]["workload_id"] == "wa":
            tries.append("second")
            if second is not None:
                second(run)
        return json.dumps({"worker": document["assignment"]["workload_id"], "ok": True})
    scenario.worker.reply, scenario.backup.reply = worker, backup
    # Where this workflow's steps keep their job records: the stand-in route's state folder, step "edit".
    root = record_root or stand_in.root
    monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: root / "state" / "cli-jobs")
    monkeypatch.setattr(scenario.controller, "_job_steps", lambda config: [("edit", "exp-1")])
    scenario.controller.create(
        workflow_id=scenario.workflow_id, owner_capsule_id="rocko", workloads=scenario.workloads,
        policy={"max_workers": 2, "failure_recovery": _policy(retry_once=False)}, command_id="create-workflow",
        _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    result = scenario.run()
    journal = scenario.controller._journal(scenario.workflow_id)
    reasons = {row["workload_id"]: row.get("failure_reason") for row in scenario.controller._saved(
        journal.snapshot()["rounds"][0]["operation_id"])["operation"]["workloads"]}
    runtime._complete(journal)
    notice = runtime.completion_notice(scenario.workflow_id)
    assert runtime.completion_notice(scenario.workflow_id) == notice, "the notice reads the same every time"
    return SimpleNamespace(scenario=scenario, result=result, tries=tries, reasons=reasons,
                           notice=json.loads(notice.content), runtime=runtime)


@SANDBOX
@pytest.mark.parametrize("prompt, code, reason, kept", [
    ("loops", "job_looping", "it repeated the same step with the same result",
     "its changes so far are kept as a patch (1 file changed)"),
    ("asks", "job_waiting_input", "it was waiting for input nobody could give",
     "its changes so far are kept as a patch (1 file changed)"),
    ("stall_diff", "cli_job_capture_failed", "it finished, but AR could not take what it changed into the project",
     "nothing was kept: the step that reads the job's changes did not finish: it made no progress for 6 seconds and "
     "was stopped"),
], ids=["looping", "waiting_for_input", "capture_failed"])
def test_real_child_in_a_workflow_a_stopped_job_s_real_reason_is_in_the_recovery_record_and_the_lead_s_notice(
        tmp_path, stand_in, monkeypatch, prompt, code, reason, kept):
    monkeypatch.setattr(cli_job_runner, "STEP_QUIET_SECONDS", 6.0)
    done = _recovering_workflow(tmp_path, stand_in, monkeypatch, lambda run: run(prompt=prompt))
    result = done.result
    assert result["status"] == "accepted", result["reason"]
    assert done.tries == ["first", "second"], "the next connected route took the step over"
    # The step's failure and the recovery record name the job's own stop, not "provider_failed".
    assert done.reasons["wa"] == "executor_error:" + code
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["workload_id"], decision["code"], decision["action"]) == ("wa", code, "fallback")
    # The lead's completion notice names the stop and what was kept.
    report = done.notice["job_report"]
    assert done.notice["completion"]["status"] == "accepted" and report["stop_count"] == 1 and "limit" not in report
    stop, = report["stops"]
    assert (stop["code"], stop["reason"], stop["kept"]) == (code, reason, kept)
    assert stop["line"] == f"The worker job on codex for step edit stopped: {reason}. Kept: {kept}."
    assert done.scenario.controller.job_report(done.scenario.workflow_id) == report
    assert len(done.scenario.controller.delivery_journal._events("jobreport", done.scenario.workflow_id)) == 1


@SANDBOX
def test_real_child_in_a_workflow_a_changed_project_takes_the_kept_work_and_the_step_finishes(
        tmp_path, stand_in, monkeypatch):
    """The first job is stopped with its work kept. Before the next route's try the project changes in another file.
    sw24 (D, replacing 203000 item 5): git takes the kept patch on the changed project, so the next route carries on
    from it and the step finishes."""
    def changed(run):
        project = stand_in.root / "project"
        (project / "other.py").write_text("print('someone else')\n")
        for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "more"]):
            subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
        run(prompt="report")
    done = _recovering_workflow(tmp_path, stand_in, monkeypatch, lambda run: run(prompt="loops"), changed)
    result = done.result
    assert result["status"] == "accepted", result["reason"]
    assert done.tries == ["first", "second"]
    first, second = _runs(stand_in.root)
    assert first["code"] == "job_looping" and second["ok"] is True and second.get("patch_refused") is None
    assert Path(first["patch"]).exists(), "the first job's patch is still there"


@SANDBOX
@pytest.mark.parametrize("every_route", [False, True], ids=["one_route_refused", "every_route_refused"])
def test_in_a_workflow_a_job_one_route_cannot_contain_keeps_its_name_and_moves_to_the_next_route(
        tmp_path, stand_in, monkeypatch, every_route):
    """A real refusal: the state folder is too deep for the job's network socket. The refusal keeps its own name in
    the records (it was renamed provider_failed) and the step moves to the next connected route, as before this
    build: a refusal can be one route's own problem. The workflow stops only when every route refused."""
    deep = stand_in.root / ("d" * 60)

    def refused(run):
        deep_run, _ = _seam(deep, monkeypatch.setattr, adapter=stand_in.adapter,
                            job=cli_job_runner.run_cli_job, limits=JobLimits(no_progress_seconds=60.0))
        monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (stand_in.root / "project", "git"))
        monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
        deep_run(prompt="report")
    done = _recovering_workflow(tmp_path, stand_in, monkeypatch, refused, refused if every_route else None,
                                record_root=deep)
    result = done.result
    assert done.tries == ["first", "second"], "the next connected route was tried"
    assert done.reasons["wa"] == "executor_error:cli_sandbox_unavailable"
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["workload_id"], decision["code"], decision["action"]) == (
        "wa", "cli_sandbox_unavailable", "fallback")
    stops = done.notice["job_report"]["stops"]
    assert stops[0]["line"] == ("The worker job on codex for step edit stopped: it could not be contained here, so it "
                                "was not run. Kept: no job ran, so there is nothing to keep.")
    if every_route:
        assert (result["status"], result["reason"]) == (
            "blocked", "model_recovery_blocked:recovery_candidates_exhausted:wa")
        assert [row["code"] for row in stops] == ["cli_sandbox_unavailable"] * 2 and len(result["rounds"]) == 2
    else:
        assert result["status"] == "accepted" and len(stops) == 1
    assert all(row["no_job_ran"] for row in _runs(deep))


def test_prelaunch_job_io_failure_retains_the_original_reason():
    error = OSError("no space left on device")

    def broken(adapter, cancellation):
        raise error

    cli = SimpleNamespace(run_job=lambda job, *, cancellation: job(None, cancellation))
    with pytest.raises(fab.OwnToolsError, match="no space left on device") as stopped:
        fab._run_job(cli, broken, None)
    assert stopped.value.code == "cli_job_failed" and stopped.value.job_ran is False
    assert stopped.value.__cause__ is error


@POSIX
@pytest.mark.parametrize("break_it, code, words", [
    ("no_project", "cli_job_copy_failed", "AR could not prepare its copy of the project"),
    ("os_error", "cli_job_failed", "the CLI job could not run"),
], ids=["copy_failed", "job_failed"])
def test_a_step_that_stops_before_a_job_runs_keeps_its_name_and_is_said(project_area, monkeypatch, break_it, code,
                                                                       words):
    def broken(adapter, **values):
        raise OSError("no space left on device")
    run, cli = _seam(project_area, monkeypatch.setattr, job=broken if break_it == "os_error" else _fake_job())
    if break_it == "no_project":
        monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (project_area / "absent", "git"))
        monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == code and capture_provider_failure(stopped.value)["code"] == code
    row, = _runs(project_area)
    assert fab.stop_said(row)["line"] == (f"The worker job on codex for step edit stopped: {words}. "
                                          "Kept: no job ran, so there is nothing to keep.")
    assert _markers(project_area) == []


# --- (iv) a moved limit is said -----------------------------------------------------------------------------------------

@SANDBOX
def test_real_child_in_a_workflow_a_moved_limit_is_in_the_lead_s_notice_in_one_plain_line(tmp_path, stand_in):
    """TRIAL20: the person asked for a short limit, the work took longer, and nothing said why."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_job_vouched_limit import _workflow_with_a_real_job
    workflow, seen = _workflow_with_a_real_job(tmp_path, stand_in, "new_steps:36", no_progress_seconds=60.0)
    runtime = BoundedWorkflowRuntime(workflow.controller)
    workflow.controller.create(
        workflow_id=workflow.workflow_id, owner_capsule_id="rocko", workloads=workflow.workloads,
        policy={"max_workers": 2, "deadline_seconds": 30}, command_id="create-workflow",
        _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    result = workflow.run()
    assert result["status"] == "accepted" and seen["outcome"].ok and seen["outcome"].watch["seconds"] > 30
    assert result["limit_moves"] == {"count": 1, "seconds": 3600}, "the page's read says a job moved the limit"
    journal = workflow.controller._journal(workflow.workflow_id)
    runtime._complete(journal)
    notice = runtime.completion_notice(workflow.workflow_id)
    report = json.loads(notice.content)["job_report"]
    limit = report["limit"]
    assert (limit["moves"], limit["added_seconds"], limit["sent_seconds"]) == (1, 3600, 30)
    assert 36 <= limit["took_seconds"] <= 120
    assert limit["line"] == ("A running job that was still getting somewhere moved this workflow's time limit 1 time. "
                             f"The limit sent was 30 seconds; the workflow took {limit['took_seconds']} seconds.")
    assert (report["stop_count"], report["stops"]) == (0, []), "nothing was stopped"
    assert runtime.completion_notice(workflow.workflow_id) == notice
    assert workflow.run()["limit_moves"] == {"count": 1, "seconds": 3600}
    assert len(workflow.controller.delivery_journal._events("jobreport", workflow.workflow_id)) == 1


# --- The report and the notice, without a job -----------------------------------------------------------------------------

def _plain_workflow(tmp_path):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow import _Scenario
    from .test_workflow_completion_delivery import _create
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    return scenario, runtime


@pytest.mark.parametrize("records", [False, True], ids=["no_job_records", "records_with_no_stop"])
def test_a_workflow_with_nothing_to_say_saves_no_report_and_its_notice_keeps_its_bytes(tmp_path, monkeypatch,
                                                                                      records):
    scenario, runtime = _plain_workflow(tmp_path)
    asked = []
    monkeypatch.setattr(fab, "jobs_seen", lambda fabric, steps, since_ns: (asked.append(steps) or [], [], []))
    if records:
        (tmp_path / "jobs").mkdir()
        monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: tmp_path / "jobs")
    result = scenario.run()
    assert len(asked) == (1 if records else 0), "with no job records the stops are not even looked for"
    assert result["status"] == "accepted" and "limit_moves" not in result
    journal = scenario.controller._journal(scenario.workflow_id)
    assert scenario.controller.job_report(scenario.workflow_id) is None
    assert len(scenario.controller.delivery_journal._events("jobreport", scenario.workflow_id)) == 0
    runtime._complete(journal)
    content = json.loads(runtime.completion_notice(scenario.workflow_id).content)
    assert sorted(content) == ["completion", "instruction_authority", "origin", "schema_version", "source"]


def test_the_report_is_saved_once_keeps_the_newest_stops_within_its_bound_and_never_fails_the_finish(
        tmp_path, monkeypatch):
    from agent_rocko import orchestration_workflow as module
    scenario, runtime = _plain_workflow(tmp_path)
    journal = scenario.controller._journal(scenario.workflow_id)
    stops = [{"workload_id": "wa", "role": "worker", "provider": "grok", "code": "timeout", "reason": "r" * 100,
              "kept": "k" * 100, "line": f"stop {n} " + "x" * 300} for n in range(40)]
    (tmp_path / "jobs").mkdir()
    monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: tmp_path / "jobs")
    asked = []
    monkeypatch.setattr(fab, "jobs_seen", lambda fabric, steps, since_ns: (asked.append(steps) or list(stops), [], []))
    result = scenario.run()
    assert result["status"] == "accepted" and len(asked) == 1
    report = scenario.controller.job_report(scenario.workflow_id)
    assert report["stop_count"] == 40 and 1 <= len(report["stops"]) < 16 and report["stops"][-1] == stops[-1]
    assert len(json.dumps(report, ensure_ascii=False).encode()) <= module.MAX_JOB_REPORT_BYTES
    assert report["note"] == module.JOB_REPORT_NOTE and "limit" not in report
    # A second finish (a run interrupted after the save) writes nothing more.
    scenario.controller._save_job_report(journal.snapshot())
    assert len(scenario.controller.delivery_journal._events("jobreport", scenario.workflow_id)) == 1
    assert len(asked) == 1, "the saved record stands: the stops are not read again"
    # The notice carries it; a report the notice can't hold is left out and the lead still hears the result.
    runtime._complete(journal)
    assert json.loads(runtime.completion_notice(scenario.workflow_id).content)["job_report"] == report
    # A report too large for the notice is shortened, oldest stops first, never dropped whole: the count of stops and
    # the moved-limit line always stay.
    big = {"schema_version": 1, "note": "n", "stop_count": 16, "limit": {"line": "moved once"},
           "stops": [{"line": f"stop {n} " + "x" * 2100} for n in range(16)]}
    monkeypatch.setattr(scenario.controller, "job_report", lambda workflow_id: big)
    carried = json.loads(runtime.completion_notice(scenario.workflow_id).content)["job_report"]
    assert carried == {**big, "stops": big["stops"][-4:], "not_shown": module.stops_not_shown(16, 4)}
    assert carried["not_shown"]["count"] == 12 and "only the newest 4 are" in carried["not_shown"]["line"]
    huge = {**big, "stop_count": 1, "stops": [{"line": "x" * 20000}]}
    monkeypatch.setattr(scenario.controller, "job_report", lambda workflow_id: huge)
    carried = json.loads(runtime.completion_notice(scenario.workflow_id).content)["job_report"]
    assert carried == {**huge, "stops": [], "not_shown": module.stops_not_shown(1, 0)}, (
        "the count and the limit line stay")
    assert "none is" in carried["not_shown"]["line"]
    # Beside the largest hand-over the notice can hold, the shortest report still fits.
    from agent_rocko.orchestration_workflow import MAX_HANDOVER_BYTES
    from agent_rocko.workflow_completion_notice import _NOTICE_LIMIT
    shortest = len(json.dumps({**big, "stops": [], "limit": {"line": "x" * 400}}).encode())
    assert MAX_HANDOVER_BYTES + shortest + 2048 < _NOTICE_LIMIT
    # Something that is not a report (no stops to shorten) is left out, and the lead still hears the result.
    monkeypatch.setattr(scenario.controller, "job_report", lambda workflow_id: {"schema_version": 1, "x": "y" * 20000})
    bare = json.loads(runtime.completion_notice(scenario.workflow_id).content)
    assert "job_report" not in bare and bare["completion"]["status"] == "accepted"
    monkeypatch.setattr(scenario.controller, "job_report", lambda workflow_id: {"schema_version": 2})
    assert "job_report" not in json.loads(runtime.completion_notice(scenario.workflow_id).content)

    def unreadable(workflow_id):
        raise RuntimeError("the record is unreadable")
    # Source323a (A5): a report that cannot be read is said in one plain line, not left out in silence.
    monkeypatch.setattr(module, "JOB_REPORT_READ_WAITS", ())
    monkeypatch.setattr(scenario.controller, "job_report", unreadable)
    assert json.loads(runtime.completion_notice(scenario.workflow_id).content)["job_report"] == {
        "schema_version": 1, "unavailable": {"line": module.JOB_REPORT_UNAVAILABLE}}


def test_a_report_that_cannot_be_made_is_noted_and_the_workflow_finishes_the_same(tmp_path, monkeypatch):
    scenario, runtime = _plain_workflow(tmp_path)
    (tmp_path / "jobs").mkdir()
    monkeypatch.setattr(fab, "jobs_root_of", lambda fabric: tmp_path / "jobs")

    def broken(fabric, steps, since_ns):
        raise RuntimeError("the job records are unreadable")
    monkeypatch.setattr(fab, "jobs_seen", broken)
    emitted = []
    emit = scenario.fabric._emit
    monkeypatch.setattr(scenario.fabric, "_emit", lambda **values: emitted.append(values) or emit(**values))
    assert scenario.run()["status"] == "accepted"
    assert [row["event_type"] for row in emitted if "job_report" in row["event_type"]] == [
        "orchestrator.workflow.job_report_not_saved"]
    assert scenario.controller.job_report(scenario.workflow_id) is None


def test_the_steps_of_a_real_workspace_workflow_map_to_its_copy_and_its_record(tmp_path, monkeypatch):
    """The real workspace authority and store: an editing worker and its reviewer map to the worker's copy, the
    record is under the state root the store sits in, and a stop written there reaches the saved report."""
    from .test_task_workspace_authorization import OPTIONS, setup_task
    from .test_workflow_host_test_stage import host_workflow
    monkeypatch.setenv("AR_HARNESS_FAST_PATH", "0")
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, "max_writes": 3, "max_runs": 3})
    host_workflow(env, monkeypatch, author=True)
    snapshot = env.controller._journal("host-tests").snapshot()
    config = snapshot["config"]
    steps = env.controller._job_steps(config)
    reviewer = next(row["workload_id"] for row in config["original_workloads"] if row["role"] == "reviewer")
    assert steps == [("edit", OPTIONS["experiment_id"]), (reviewer, OPTIONS["experiment_id"])]
    # Edit, test, review: the reviewer is found through the test stage too, when that is all it depends on.
    assert [row["workload_id"] for row in config["original_workloads"]] and "tests" in {
        row["workload_id"] for row in config["original_workloads"]}
    through_tests = {**config, "original_workloads": [
        {**row, "depends_on": ["tests"]} if row["role"] == "reviewer" else row for row in config["original_workloads"]]}
    assert env.controller._job_steps(through_tests) == steps
    nothing = {**config, "original_workloads": [
        {**row, "depends_on": []} if row["role"] == "reviewer" else row for row in config["original_workloads"]]}
    assert env.controller._job_steps(nothing) == steps[:1]
    root = fab.jobs_root_of(env.fabric)
    assert root is not None and root.name == "cli-jobs" and root.parent.is_dir()
    assert not root.exists(), "no own-tools job has run here"
    assert env.controller._save_job_report(snapshot) is None and env.controller.job_report("host-tests") is None
    # A stopped run in the editing worker's record, written by the same functions run_worker uses.
    cli = SimpleNamespace(owner=SimpleNamespace(root=root.parent))
    area = fab._area(cli, OPTIONS["experiment_id"], "workload-edit")
    state = fab._read_state(area)
    run = {"run": 1, "provider": "grok", "tools": "own", "role": "worker", "copy": str(area / "copy"),
           "job_root": str(area / "run-1-x"), "records": str(area / "run-1-x" / "records"), "base": None,
           "ok": False, "code": "timeout", "stopped_by": "nothing_new", "patch": None, "operation": "edit"}
    claim = fab._begin_run(area, state, run)
    fab._kept(run, {"error": "diff_stalled", "detail": "the step that reads the job's changes did not finish"})
    fab._end_run(area, state, run, claim)
    # And a stopped review, in the reviewer's own record under the worker's copy, as run_reviewer writes it.
    review_area = fab._area(cli, OPTIONS["experiment_id"], "workload-" + reviewer)
    review_state = fab._read_state(review_area)
    review = {"run": 1, "provider": "codex", "tools": "own", "role": "reviewer", "copy": str(review_area / "review"),
              "job_root": str(review_area / "run-1-x"), "records": str(review_area / "run-1-x" / "records"),
              "base": None, "ok": False, "code": "job_looping", "stopped_by": "looping", "operation": reviewer}
    fab._end_run(review_area, review_state, review, fab._begin_run(review_area, review_state, review))
    fake = {**snapshot, "rounds": [{"created_at_ns": run["started_at_ns"] - 1}]}
    env.controller._save_job_report(fake)
    report = env.controller.job_report("host-tests")
    assert report["stop_count"] == 2 and [row["line"] for row in report["stops"]] == [
        "The worker job on grok for step edit stopped: it was busy but did nothing new for a whole watch period. "
        "Kept: nothing was kept: the step that reads the job's changes did not finish.",
        f"The reviewer job on codex for step {reviewer} stopped: it repeated the same step with the same result. "
        "Kept: nothing to keep (a review changes no file)."]
