"""Source323a (the endgame "robust", baby step 5, the bounded pass: fixes A1, A2, A3).

A1. A job on a copied login may refresh its copy. When the copy-back to the real login did not happen (its own step
    failed, or the login's lock was busy), the job's private home is not removed: the refreshed copy is all there is.
    The row stays flagged, and the copy-back is tried again at AR's next start and at the step's own next start;
    then the home goes. Before, the home went whatever the copy-back said, and the refresh was lost.
A2. After a kill, a saved patch is never removed before its replacement is whole. When the new reading of the copy
    fails, the earlier patch stands and is what the next try starts from.
A3. The restart's copy-back never waits for the login's lock: busy is "not done yet".

Every login file here is a stand-in the test wrote. The real-child tests run AR's real job runner with the stand-in
CLI as a real child in the real sandbox, through the whole call."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import cli_job_sandbox
from agent_rocko.cli_job_runner import LOGIN_COPY_RECORD, job_diff, read_job_copy_record
from agent_rocko.cli_job_sandbox import LOGIN_FILES, JobSandbox
from agent_rocko.cli_job_watch import JobLimits
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    POSIX, _fake_job, _fresh_lock_proof, _interrupted_run, _markers, _runs, _seam, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_login_back_after_restart import (  # noqa: F401
    REFRESHED, SIGNED_IN, _key, _left_by_a_dead_job, _login_adapter, _login_dir, _login_route, _look, copied)

CLI_JOBS = ("state", "cli-jobs")


def _names(folder):
    return sorted(path.name for path in Path(folder).iterdir())


def _hold_login(login_dir):
    """Another job on this login, for as long as the test says: the login's exclusive lock, held on a real thread."""
    from agent_rocko.native_cli_retention import cli_login_use
    holding, release = threading.Event(), threading.Event()

    def holder():
        with cli_login_use(str(login_dir), exclusive=True):
            holding.set()
            release.wait(60)
    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    assert holding.wait(5)

    def let_go():
        release.set()
        thread.join(10)
    return let_go


def _broken(*args):
    raise OSError("the disk is full")


# --- A1: a job's own end ---------------------------------------------------------------------------------------------------

@SANDBOX
@pytest.mark.parametrize("later", ["the_step_s_next_start", "ar_s_next_start"])
def test_real_child_a_job_whose_copy_back_failed_keeps_its_home_until_the_copy_is_taken_back(
        stand_in, monkeypatch, copied, later):
    login_dir, real = _login_route(stand_in)
    run, _ = _seam(stand_in.root, monkeypatch.setattr, adapter=_login_adapter(stand_in.fake, login_dir),
                   limits=JobLimits(no_progress_seconds=60.0))
    with monkeypatch.context() as failing:
        failing.setattr(cli_job_sandbox, "login_back", _broken)  # The copy-back of the job's own end raises.
        result = run(prompt="new_steps:1")
    # The job's own diff and records were still made, and the step's result is the job's.
    row, = _runs(stand_in.root)
    job_root, records = Path(row["job_root"]), Path(row["records"])
    assert row["ok"] is True and row["patch_files"] == 1 and b"print('two')" in Path(row["patch"]).read_bytes()
    assert "done after new steps" in result.outcome.final_text
    assert json.loads((records / "job.json").read_text())["login"] == "failed"
    # The refreshed copy is still there, in a home nothing else is left beside; the real stand-in login is as it was.
    assert _names(job_root) == ["home", "records"]
    assert (job_root / "home" / LOGIN_FILES["codex"]).read_text() == REFRESHED and real.read_text() == SIGNED_IN
    assert row["private_folder_left"] is True and len(_markers(stand_in.root)) == 1, "flagged, and findable at a start"
    # A later look takes it back, then removes the home and lets the marker go.
    if later == "ar_s_next_start":
        assert fab.recover_interrupted_jobs(stand_in.root.joinpath(*CLI_JOBS)) == 0
    else:
        fab._record_at_start(Path(row["job_root"]).parent)
    assert real.read_text() == REFRESHED
    after, = _runs(stand_in.root)
    assert _names(job_root) == ["records"] and _markers(stand_in.root) == []
    assert (after["private_folder_left"], after["login"]) == (False, "copied_back")


@SANDBOX
def test_real_child_the_step_s_next_job_starts_on_the_login_the_earlier_job_refreshed(stand_in, monkeypatch, copied):
    """The retry at the step's next start comes before that job copies the login: it never runs on the older one."""
    login_dir, real = _login_route(stand_in)
    seen, real_job = [], cli_job_runner.run_cli_job

    def spy(adapter, **values):
        seen.append(real.read_text())  # The real stand-in login as this job's start finds it.
        return real_job(adapter, **values)
    run, _ = _seam(stand_in.root, monkeypatch.setattr, adapter=_login_adapter(stand_in.fake, login_dir), job=spy,
                   limits=JobLimits(no_progress_seconds=60.0))
    with monkeypatch.context() as failing:
        failing.setattr(cli_job_sandbox, "login_back", _broken)
        run(prompt="report")
    assert real.read_text() == SIGNED_IN
    run(prompt="report")
    assert seen == [SIGNED_IN, REFRESHED]
    first, second = _runs(stand_in.root)
    assert first["private_folder_left"] is False and _names(first["job_root"]) == ["records"]
    assert _names(second["job_root"]) == ["records"] and _markers(stand_in.root) == []


@SANDBOX
def test_real_child_a_job_s_end_that_copies_back_or_has_nothing_to_copy_removes_its_home_as_before(
        stand_in, monkeypatch, copied):
    login_dir, real = _login_route(stand_in)
    run, _ = _seam(stand_in.root, monkeypatch.setattr, adapter=_login_adapter(stand_in.fake, login_dir),
                   limits=JobLimits(no_progress_seconds=60.0))
    run(prompt="report")
    row, = _runs(stand_in.root)
    assert real.read_text() == REFRESHED and _names(row["job_root"]) == ["records"]
    assert "private_folder_left" not in row and _markers(stand_in.root) == []


# --- A1 + A3: AR's restart ---------------------------------------------------------------------------------------------------

def _interrupted_on_a_copied_login(project_area, monkeypatch):
    """An interrupted run (AR's process ended under it) whose job had refreshed its copied stand-in login."""
    area, job_root = _interrupted_run(project_area, monkeypatch)
    login_dir = _login_dir(project_area)
    login_dir.mkdir(parents=True)
    real = login_dir / "auth.json"
    real.write_text(SIGNED_IN)
    copy = job_root / "home" / LOGIN_FILES["codex"]
    copy.parent.mkdir(parents=True)
    copy.write_text(SIGNED_IN)
    os.utime(copy, ns=(0, 0))
    (job_root / "records" / LOGIN_COPY_RECORD).write_text(json.dumps(
        {"provider": "codex", "login_file": str(real), "real_key": _key(real), "copy_key": _key(copy)}))
    copy.write_text(REFRESHED)
    return area, job_root, login_dir, real, copy


@SANDBOX
def test_a_busy_login_at_ar_s_restart_is_not_waited_for_and_the_refreshed_copy_stays_until_it_is_free(
        project_area, monkeypatch, copied):
    area, job_root, login_dir, real, copy = _interrupted_on_a_copied_login(project_area, monkeypatch)
    logged = []
    let_go = _hold_login(login_dir)  # Another job holds this login, as one can for an hour.
    try:
        began = time.monotonic()
        assert fab.recover_interrupted_jobs(
            area.parent.parent, log=lambda event_type, message, details: logged.append((event_type, details))) == 1
        assert time.monotonic() - began < 20, "the restart's recovery went on; it did not wait for the login"
        row, = _runs(project_area)
        # The run is closed and its work is kept, as for any interrupted run.
        assert (row["code"], row["stopped_by"], row["patch_files"]) == ("cli_job_interrupted", "ar_restarted", 2)
        # Its copy-back is not done yet: the home stays (only the home), the row and the log say so.
        assert (row["login"], row["private_folder_left"]) == ("failed", True)
        assert _names(job_root) == ["home", "records"] and copy.read_text() == REFRESHED
        assert real.read_text() == SIGNED_IN and len(_markers(project_area)) == 1
        assert logged == [("cli_job.private_folder_left", {"run": job_root.name, "area": area.name, "login": "failed"})]
        # Still busy at the next look: nothing changes, and nothing waits.
        began = time.monotonic()
        assert fab.recover_interrupted_jobs(area.parent.parent) == 0
        assert time.monotonic() - began < 5 and copy.read_text() == REFRESHED and len(_markers(project_area)) == 1
    finally:
        let_go()
    # The login is free: the next look takes the copy back, removes the home and lets the marker go.
    assert fab.recover_interrupted_jobs(area.parent.parent) == 0
    row, = _runs(project_area)
    assert real.read_text() == REFRESHED and _names(job_root) == ["records"] and _markers(project_area) == []
    assert (row["login"], row["private_folder_left"]) == ("copied_back", False)


@SANDBOX
def test_a_copy_back_that_fails_at_ar_s_restart_keeps_the_home_and_a_final_word_removes_it(
        project_area, monkeypatch, copied):
    area, job_root, login_dir, real, copy = _interrupted_on_a_copied_login(project_area, monkeypatch)
    with monkeypatch.context() as failing:
        failing.setattr(cli_job_runner, "login_back", _broken)
        assert fab.recover_interrupted_jobs(area.parent.parent) == 1
        assert fab.recover_interrupted_jobs(area.parent.parent) == 0, "tried again, failed again"
        row, = _runs(project_area)
        assert (row["login"], row["private_folder_left"]) == ("failed", True) and _names(job_root) == ["home", "records"]
    # Something else refreshed the real stand-in login meanwhile: a final word ("conflict_kept_real"). The real file
    # stays, and now the home goes.
    real.write_text("a stand-in login file, refreshed by something else meanwhile")
    assert fab.recover_interrupted_jobs(area.parent.parent) == 0
    row, = _runs(project_area)
    assert (row["login"], row["private_folder_left"]) == ("conflict_kept_real", False)
    assert _names(job_root) == ["records"] and _markers(project_area) == []
    assert real.read_text() == "a stand-in login file, refreshed by something else meanwhile"


@POSIX
def test_the_words_that_are_final_and_the_one_that_is_not(tmp_path, copied, monkeypatch):
    """Only "failed" keeps the home. Every other word of the copy-back is final and the home goes, as before."""
    cases = [({"refreshed": False}, None, ["unchanged"]),
             ({}, lambda left: left.record.write_text("not json"), ["record_unreadable"]),
             ({}, lambda left: left.copy.unlink(), ["missing"]),
             ({"record": False}, None, []),  # A run with no saved keys: nothing to look at, nothing said.
             ({}, None, ["copied_back"])]
    for case, (how, prepare, words) in enumerate(cases):
        left = _left_by_a_dead_job(tmp_path / str(case), **how)
        if prepare is not None:
            prepare(left)
        for name in ("tmp", "run", "etc"):
            (left.job_root / name).mkdir()
        said = []
        cli_job_runner.recover_interrupted_job(provider="codex", copy=tmp_path, job_root=left.job_root, base=None,
                                               reviewer=True, said_login=said.append, login_roots=left.roots)
        assert said == words and _names(left.job_root) == ["records"], words
    left = _left_by_a_dead_job(tmp_path / "failed")
    for name in ("tmp", "run", "etc"):
        (left.job_root / name).mkdir()
    monkeypatch.setattr(cli_job_runner, "login_back", _broken)
    said = []
    cli_job_runner.recover_interrupted_job(provider="codex", copy=tmp_path, job_root=left.job_root, base=None,
                                           reviewer=True, said_login=said.append, login_roots=left.roots)
    assert said == ["failed"] and _names(left.job_root) == ["home", "records"], "the other private folders went"


# --- A2: the saved patch -------------------------------------------------------------------------------------------------------

def _with_an_earlier_patch(project_area, monkeypatch):
    """An interrupted run whose records already hold a whole patch of its copy (its job's own end made it, and AR's
    process ended before the row got its end). The earlier patch is a real one, made the way AR makes it."""
    area, job_root = _interrupted_run(project_area, monkeypatch)
    row, = _runs(project_area)
    copy, records = Path(row["copy"]), job_root / "records"
    box = JobSandbox(provider="codex", copy=copy, job_root=area / "earlier-capture")
    box.prepare()
    try:
        assert "patch_bytes" in job_diff(box, records, read_job_copy_record(copy)["base"])
    finally:
        box.remove()
        os.rmdir(area / "earlier-capture")
    return area, job_root, copy, (records / "diff.patch").read_bytes(), (records / "diff.names").read_bytes()


@SANDBOX
def test_the_earlier_patch_is_there_for_the_whole_of_the_new_capture_and_then_replaced(project_area, monkeypatch):
    area, job_root, copy, earlier, earlier_names = _with_an_earlier_patch(project_area, monkeypatch)
    (copy / "later.py").write_text("print('written after the earlier capture')\n")
    records, during, real_step = job_root / "records", [], cli_job_runner._watched_step

    def watched(command, **values):
        # While the new reading runs (a real git process in the real sandbox): what the records hold right now.
        during.append(((records / "diff.patch").read_bytes(), (records / "diff.names").read_bytes()))
        result = real_step(command, **values)
        during.append(((records / "diff.patch").read_bytes(), (records / "diff.names").read_bytes()))
        return result
    monkeypatch.setattr(cli_job_runner, "_watched_step", watched)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    assert during == [(earlier, earlier_names)] * 2, "before and after the reading itself, the earlier patch stood"
    row, = _runs(project_area)
    new = (records / "diff.patch").read_bytes()
    assert new != earlier and b"written after the earlier capture" in new and b"half done" in new
    assert (row["patch"], row["patch_bytes"], row["patch_files"]) == (str(records / "diff.patch"), len(new), 3)
    assert b"later.py" in (records / "diff.names").read_bytes()


@SANDBOX
@pytest.mark.parametrize("failure", ["no_start_commit", "the_reading_stalls", "the_recovery_itself_fails"])
def test_when_the_new_capture_fails_the_earlier_patch_stands_and_the_next_try_starts_from_it(
        project_area, monkeypatch, failure):
    area, job_root, copy, earlier, earlier_names = _with_an_earlier_patch(project_area, monkeypatch)
    records = job_root / "records"
    with monkeypatch.context() as failing:
        if failure == "no_start_commit":
            state = fab._read_state(area)
            state["runs"][0]["base"] = None
            fab._write_state(area, state)
        elif failure == "the_reading_stalls":
            def stalls(command, **values):
                raise cli_job_runner.StepStalled(command, 1.0)
            failing.setattr(cli_job_runner, "_watched_step", stalls)
        else:
            failing.setattr(cli_job_runner.JobSandbox, "prepare", _broken)
        assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    row, = _runs(project_area)
    assert (records / "diff.patch").read_bytes() == earlier and (records / "diff.names").read_bytes() == earlier_names
    assert (row["patch"], row["patch_bytes"], row["patch_files"]) == (str(records / "diff.patch"), len(earlier), 2)
    # Source327a (item 8): the line says the patch is older than a reading that failed (before, only the first part).
    kept = fab.stop_said(row)["kept"]
    assert kept.startswith("its changes so far are kept as a patch (2 files changed); that patch is from before "
                           "AR's last reading of its changes, which failed (")
    assert kept.endswith("), so later changes may be missing")
    # The next try on this step starts from that patch.
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    assert seen[0]["app"] == "print('half done')\n" and (seen[0]["copy"] / "new.py").exists()
    assert "The previous session stopped early (AR restarted)" in seen[0]["prompt"]


@SANDBOX
def test_names_an_earlier_capture_left_never_describe_a_newer_patch(project_area, monkeypatch):
    area, job_root, copy, earlier, earlier_names = _with_an_earlier_patch(project_area, monkeypatch)
    (copy / "later.py").write_text("print('later')\n")
    monkeypatch.setattr(cli_job_runner, "MAX_NAMES_BYTES", 0)  # This capture's own names list is not usable.
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    row, = _runs(project_area)
    assert b"later.py" in Path(row["patch"]).read_bytes(), "the new patch took the earlier one's place"
    assert not (job_root / "records" / "diff.names").exists(), "and the earlier names went with it"


@SANDBOX
def test_a_recovery_with_no_earlier_patch_and_a_failed_capture_keeps_nothing_and_says_why(project_area, monkeypatch):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    state = fab._read_state(area)
    state["runs"][0]["base"] = None
    fab._write_state(area, state)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    row, = _runs(project_area)
    assert (row["patch"], row["patch_bytes"], row["patch_files"]) == (None, None, 0)
    assert row["diff_problem"] == "AR's record of the job's copy has no start commit to compare with"


# --- The review's fixes ----------------------------------------------------------------------------------------------------------

@SANDBOX
@pytest.mark.parametrize("copy_back", ["works", "fails_at_the_job_s_end", "fails_until_a_later_look"])
def test_real_child_an_error_of_any_other_kind_after_the_cli_ran_does_not_lose_the_refreshed_login(
        stand_in, monkeypatch, copied, copy_back):
    """F1. The CLI runs as a real child and refreshes its copy; then the call that ran it raises an error that is
    neither of the two kinds the job's end expects. Before, that way out skipped the copy-back and the sandbox's own
    clean-up removed the home with the refreshed copy in it."""
    from agent_rocko import native_cli_provider
    login_dir, real = _login_route(stand_in)
    real_call = native_cli_provider._run_bounded_process

    def then_raises(*args, **values):
        real_call(*args, **values)  # The real child, through its whole run.
        raise RuntimeError("an error of another kind, after the CLI ran")
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", then_raises)
    run, _ = _seam(stand_in.root, monkeypatch.setattr, adapter=_login_adapter(stand_in.fake, login_dir),
                   limits=JobLimits(no_progress_seconds=60.0))
    with monkeypatch.context() as failing:
        if copy_back != "works":
            failing.setattr(cli_job_sandbox, "login_back", _broken)  # The copy-back at the job's own end raises.
        if copy_back == "fails_until_a_later_look":
            failing.setattr(cli_job_runner, "login_back", _broken)  # And the one AR tries right after it.
        with pytest.raises(RuntimeError) as raised:
            run(prompt="new_steps:1")
    assert raised.value.job_ran is True
    row, = _runs(stand_in.root)
    job_root = Path(row["job_root"])
    assert (row["ended"], row["stopped_by"], row["patch_files"]) == (True, "end_failed", 1), "the work is kept too"
    if copy_back == "fails_until_a_later_look":
        assert real.read_text() == SIGNED_IN and _names(job_root) == ["home", "records"]
        assert (job_root / "home" / LOGIN_FILES["codex"]).read_text() == REFRESHED
        assert (row["login"], row["private_folder_left"]) == ("failed", True) and len(_markers(stand_in.root)) == 1
        fab._record_at_start(job_root.parent)
        row, = _runs(stand_in.root)
    assert real.read_text() == REFRESHED, "the refreshed copy went back to the real stand-in login"
    assert _names(job_root) == ["records"] and _markers(stand_in.root) == []
    assert row.get("private_folder_left") in (None, False)


@SANDBOX
def test_real_child_a_kept_home_behind_an_end_that_could_not_be_recorded_is_taken_back_at_the_step_s_next_start(
        stand_in, monkeypatch, copied):
    """F2. The job's end kept the home (its copy-back failed) and then could not write the run's end either. Such a
    row has no end and no marker; the step's own next start closes it. Before, it was closed with no look at the
    folder, so nothing ever tried the copy-back again."""
    login_dir, real = _login_route(stand_in)
    run, _ = _seam(stand_in.root, monkeypatch.setattr, adapter=_login_adapter(stand_in.fake, login_dir),
                   limits=JobLimits(no_progress_seconds=60.0))
    real_write = fab._write_state

    def no_end_written(area, state):
        if any(isinstance(row, dict) and row.get("ended") is True for row in state["runs"]):
            raise OSError(28, "No space left on device")
        return real_write(area, state)
    with monkeypatch.context() as failing:
        failing.setattr(cli_job_sandbox, "login_back", _broken)
        failing.setattr(fab, "_write_state", no_end_written)
        # Source327a (review F4): the job's work was taken, so its result stands (before: OSError out of the step).
        run(prompt="new_steps:1")
    row, = _runs(stand_in.root)
    job_root = Path(row["job_root"])
    assert row["ended"] is False and _markers(stand_in.root) == [], "no end in the record, and no marker"
    assert real.read_text() == SIGNED_IN and _names(job_root) == ["home", "records"]
    assert fab.recover_interrupted_jobs(stand_in.root.joinpath(*CLI_JOBS)) == 0, "AR's start has no marker to find it by"
    fab._record_at_start(job_root.parent)
    row, = _runs(stand_in.root)
    assert (row["ended"], row["stopped_by"], row["patch_files"]) == (True, "end_not_recorded", 1)
    assert real.read_text() == REFRESHED and _names(job_root) == ["records"]
    assert (row["private_folder_left"], row["login"]) == (False, "copied_back")


@SANDBOX
@pytest.mark.parametrize("refused", ["diff.patch", "diff.names"])
def test_a_rename_that_fails_never_copies_over_the_earlier_patch(project_area, monkeypatch, refused):
    """F3. The new patch and names go in by one rename each. Before, a failed rename fell back to a copy over the
    earlier file (shutil.move), and a copy that stops half way cuts the earlier patch."""
    area, job_root, copy, earlier, earlier_names = _with_an_earlier_patch(project_area, monkeypatch)
    (copy / "later.py").write_text("print('later')\n")
    records, real_replace, real_move, moved = job_root / "records", os.replace, cli_job_runner.shutil.move, []

    def refuses(source, target, **values):
        if Path(target) == records / refused:
            raise OSError(5, "Input/output error")
        return real_replace(source, target, **values)

    def move(*args, **values):
        moved.append(args)  # shutil.move copies when its rename fails.
        return real_move(*args, **values)
    monkeypatch.setattr(cli_job_runner.os, "replace", refuses)
    monkeypatch.setattr(cli_job_runner.shutil, "move", move)
    assert fab.recover_interrupted_jobs(area.parent.parent) == 1
    assert moved == [], "nothing that can copy was used"
    row, = _runs(project_area)
    if refused == "diff.patch":
        # This capture failed: the earlier patch and its names stand, untouched, and are what the row has.
        assert (records / "diff.patch").read_bytes() == earlier and (records / "diff.names").read_bytes() == earlier_names
        assert (row["patch"], row["patch_bytes"], row["patch_files"]) == (str(records / "diff.patch"), len(earlier), 2)
    else:
        # The new patch is in, whole. Its names could not be put beside it, so the earlier names do not describe it.
        assert b"later.py" in (records / "diff.patch").read_bytes() and not (records / "diff.names").exists()
        assert row["patch_bytes"] == len((records / "diff.patch").read_bytes())
