"""Source319a (the user's decision B): a copied login a job refreshed is copied back before an interrupted run's
private folder is removed.

General, not by name: any CLI whose login is copied into the job's folder (LOGIN_LIVE false). At the job's start the
two stat keys taken when the copy was made are saved in the run's own records. At recovery, under the exclusive login
lock a job takes, the copy goes back only when it is a regular file whose key differs from the saved one and the real
file's key still equals its saved one. Metadata decides; bytes are copied, never read into AR.

The job owned everything under its private home, so the copy-back is not steerable by it (the auditor's second review):
the copy is reached by a walk that follows no link, decided on and copied from the one open file, and only a plain
file of one name and a small size goes back. The saved path must sit inside this installation's own CLI homes.

Every "login" here is a stand-in file a test writes itself. The stand-in route is the one the other job tests use
(its CLI name is "codex"); these tests mark that name as a copied login for themselves, which is the general rule under
test. No test opens or reads a real login file.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import cli_job_sandbox
from agent_rocko.cli_job_runner import (LOGIN_COPY_RECORD, installation_login_roots, login_back_after_restart,
                                        recover_interrupted_job)
from agent_rocko.cli_job_sandbox import (LOGIN_FILES, LOGIN_LIVE, MAX_LOGIN_BYTES, JobSandbox, login_back,
                                         login_temporary, login_verdict)
from agent_rocko.cli_job_watch import JobLimits
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    CLI, POSIX, _adapter, _fresh_lock_proof, _interrupted_run, _job_processes, _markers, _runs, _seam, _until,
    project_area, stand_in)
from .test_job_vouched_limit import SANDBOX

SIGNED_IN = "a stand-in login file, as it was when the job started"
REFRESHED = "a stand-in login file, refreshed by the job (longer than before)"
MEANWHILE = "a stand-in login file, refreshed by something else meanwhile"
FOREIGN = "a stand-in for another CLI's login file, in another folder"
INSIDE = LOGIN_FILES["codex"]


def _login_dir(root):
    """Where a stand-in real login stands in these tests: inside the stand-in installation's own CLI homes."""
    return root / "state" / "harness" / "native-cli" / "worker" / "home" / ".codex"


@pytest.fixture
def copied(monkeypatch):
    """The stand-in route's login is a copied one, for this test."""
    monkeypatch.setitem(LOGIN_LIVE, "codex", False)


def _key(path):
    info = os.stat(path, follow_symlinks=False)
    return [info.st_ino, info.st_size, info.st_mtime_ns]


def _left_by_a_dead_job(root, *, refreshed=True, record=True):
    """What a job on a copied login leaves when AR's process ends under it: the real stand-in login in its own
    folder, the job's copy in the job's private home (rewritten by the job, or not), and the saved keys."""
    login_dir = _login_dir(root)
    login_dir.mkdir(parents=True)
    real = login_dir / "auth.json"
    real.write_text(SIGNED_IN)
    job_root = root / "state" / "run-1"
    copy = job_root / "home" / LOGIN_FILES["codex"]
    copy.parent.mkdir(parents=True)
    (job_root / "records").mkdir()
    copy.write_text(SIGNED_IN)
    os.utime(copy, ns=(0, 0))  # As JobSandbox.prepare leaves a fresh copy.
    saved = {"provider": "codex", "login_file": str(real), "real_key": _key(real), "copy_key": _key(copy)}
    if record:
        (job_root / "records" / LOGIN_COPY_RECORD).write_text(json.dumps(saved))
    if refreshed:
        copy.write_text(REFRESHED)
    return SimpleNamespace(real=real, copy=copy, job_root=job_root, login_dir=login_dir, saved=saved,
                           record=job_root / "records" / LOGIN_COPY_RECORD, home=job_root / "home",
                           roots=installation_login_roots(root / "state"),
                           keys=(saved["real_key"], saved["copy_key"]))


def _look(left, provider="codex"):
    """AR's look at a dead job's copied login, as its recovery makes it."""
    return login_back_after_restart(provider, left.job_root, left.roots)


def _nothing_else_beside(left, *more):
    return sorted(path.name for path in left.login_dir.iterdir()) == sorted(["auth.json", *more])


# --- The one routine -------------------------------------------------------------------------------------------------------

@POSIX
def test_the_verdict_is_from_metadata_alone_and_only_a_refreshed_copy_beside_an_untouched_real_file_goes_back(
        tmp_path):
    left = _left_by_a_dead_job(tmp_path, refreshed=False)
    at = left.real, left.home, INSIDE, *left.keys
    assert login_verdict(*at) == "unchanged"
    assert login_back(*at) == "unchanged" and left.real.read_text() == SIGNED_IN
    left.copy.write_text(REFRESHED)
    assert login_verdict(*at) == "refreshed" and left.real.read_text() == SIGNED_IN
    left.real.write_text(MEANWHILE)
    assert login_verdict(*at) == "conflict_kept_real"
    assert login_back(*at) == "conflict_kept_real" and left.real.read_text() == MEANWHILE
    # No copy at all.
    left.copy.unlink()
    assert login_verdict(*at) == "missing" and login_back(*at) == "missing" and left.real.read_text() == MEANWHILE


def _steer(left, how, tmp_path):
    """What a job could leave in place of its copy to steer the copy-back. Each is a refreshed-looking file."""
    elsewhere = tmp_path / "another-cli" / ".codex"
    elsewhere.mkdir(parents=True)
    (elsewhere / "auth.json").write_text(FOREIGN)
    if how == "a_linked_parent":
        # The job replaced its login folder with a link to a folder that holds a regular file of the same name.
        left.copy.unlink()
        left.copy.parent.rmdir()
        left.copy.parent.symlink_to(elsewhere, target_is_directory=True)
    elif how == "a_link":
        left.copy.unlink()
        left.copy.symlink_to(elsewhere / "auth.json")
    elif how == "a_hard_link":
        left.copy.unlink()
        os.link(elsewhere / "auth.json", left.copy)
    elif how == "a_fifo":
        left.copy.unlink()
        os.mkfifo(left.copy)
    elif how == "oversized":
        with open(left.copy, "wb") as handle:
            handle.truncate(MAX_LOGIN_BYTES + 1)
    elif how == "a_folder_in_its_place":
        left.copy.unlink()
        left.copy.mkdir()
    else:
        raise AssertionError(how)
    return elsewhere / "auth.json"


STEERED = ["a_linked_parent", "a_link", "a_hard_link", "a_fifo", "oversized", "a_folder_in_its_place"]


@POSIX
@pytest.mark.parametrize("how", STEERED)
def test_a_copy_the_job_could_steer_copies_nothing_at_either_end(tmp_path, copied, how):
    """The one routine, as a job's own end calls it (finish_login) and as recovery calls it."""
    left = _left_by_a_dead_job(tmp_path)
    foreign = _steer(left, how, tmp_path)
    at = left.real, left.home, INSIDE, *left.keys
    assert login_verdict(*at) == "not_plain"
    assert login_back(*at) == "not_plain"
    assert _look(left) == "not_plain"
    assert left.real.read_text() == SIGNED_IN and _nothing_else_beside(left), "the real login is as it was"
    assert foreign.read_text() == FOREIGN
    assert MAX_LOGIN_BYTES == 1 << 20, "the stated bound"


@POSIX
def test_a_job_s_own_end_does_not_follow_a_login_folder_the_job_turned_into_a_link(tmp_path, copied):
    project = tmp_path / "project"
    project.mkdir()
    login_dir = _login_dir(tmp_path)
    login_dir.mkdir(parents=True)
    real = login_dir / "auth.json"
    real.write_text(SIGNED_IN)
    box = JobSandbox(provider="codex", copy=project, job_root=tmp_path / "job", login_file=real,
                     login_variable="CODEX_HOME")
    if not box.available():
        pytest.skip("the job sandbox is not available here")
    box.prepare()
    copy = box.home / INSIDE
    elsewhere = tmp_path / "another-cli" / ".codex"
    elsewhere.mkdir(parents=True)
    (elsewhere / "auth.json").write_text(FOREIGN)
    copy.unlink()
    copy.parent.rmdir()
    copy.parent.symlink_to(elsewhere, target_is_directory=True)
    assert box.finish_login() == "not_plain" and real.read_text() == SIGNED_IN
    assert sorted(path.name for path in login_dir.iterdir()) == ["auth.json"]


@POSIX
def test_the_decision_and_the_bytes_come_from_the_one_open_file_never_from_the_path_again(tmp_path, copied,
                                                                                         monkeypatch):
    """The copy is swapped for another file after it was opened and decided on: what was opened goes back."""
    left = _left_by_a_dead_job(tmp_path)
    real_verdict = cli_job_sandbox._verdict

    def swapped_after(login_file, source, *keys):
        answer = real_verdict(login_file, source, *keys)
        left.copy.unlink()
        left.copy.write_text(FOREIGN)  # Another file under the same name.
        return answer
    monkeypatch.setattr(cli_job_sandbox, "_verdict", swapped_after)
    assert login_back(left.real, left.home, INSIDE, *left.keys) == "copied_back"
    assert left.real.read_text() == REFRESHED


@POSIX
def test_the_temporary_is_made_new_and_private_and_a_failed_copy_leaves_none(tmp_path, copied, monkeypatch):
    left = _left_by_a_dead_job(tmp_path)
    seen, real_sendfile = [], os.sendfile

    def watched(out, source, offset, count):
        temporary = login_temporary(left.real)
        seen.append((oct(os.stat(temporary).st_mode & 0o777), os.stat(temporary).st_size))
        return real_sendfile(out, source, offset, count)
    monkeypatch.setattr(os, "sendfile", watched)
    assert _look(left) == "copied_back" and seen[0] == ("0o600", 0), "private before its first byte"
    assert left.real.read_text() == REFRESHED and oct(left.real.stat().st_mode & 0o777) == "0o600"
    assert _nothing_else_beside(left, ".ar-login.lock")
    # A copy that fails part way: nothing is left beside the real login, which is as it was.
    left = _left_by_a_dead_job(tmp_path / "second")

    def fails(out, source, offset, count):
        os.write(out, b"half")
        raise OSError("the disk is full")
    monkeypatch.setattr(os, "sendfile", fails)
    with pytest.raises(OSError, match="the disk is full"):
        login_back(left.real, left.home, INSIDE, *left.keys)
    assert left.real.read_text() == SIGNED_IN and _nothing_else_beside(left)
    assert _look(left) == "failed" and left.real.read_text() == SIGNED_IN
    assert _nothing_else_beside(left, ".ar-login.lock")
    # A copy that comes up short (the file shrank under it) is a failure too, never half a login.
    monkeypatch.setattr(os, "sendfile", lambda out, source, offset, count: 0)
    with pytest.raises(OSError, match="changed while it was copied"):
        login_back(left.real, left.home, INSIDE, *left.keys)
    assert left.real.read_text() == SIGNED_IN and _nothing_else_beside(left, ".ar-login.lock")


@POSIX
@pytest.mark.parametrize("kind", ["a_file", "a_link"])
def test_a_temporary_that_appears_meanwhile_is_never_written_into_or_through(tmp_path, copied, monkeypatch, kind):
    """Something stands under the temporary's name when the copy-back comes to make it, after the left-over was
    looked for. The temporary is made new or not at all: nothing is copied."""
    left = _left_by_a_dead_job(tmp_path)
    other = tmp_path / "other.txt"
    other.write_text("not a login")
    real = cli_job_sandbox._opened_verdict

    def appears(*args):
        answer = real(*args)
        if kind == "a_file":
            login_temporary(left.real).write_text("x")
        else:
            login_temporary(left.real).symlink_to(other)
        return answer
    monkeypatch.setattr(cli_job_sandbox, "_opened_verdict", appears)
    with pytest.raises(OSError):
        login_back(left.real, left.home, INSIDE, *left.keys)
    assert left.real.read_text() == SIGNED_IN and other.read_text() == "not a login"
    assert _nothing_else_beside(left)


@POSIX
@pytest.mark.parametrize("refreshed", [True, False], ids=["with_a_refreshed_copy", "with_nothing_to_copy"])
@pytest.mark.parametrize("kind", ["a_file", "a_link"])
def test_a_temporary_an_earlier_crash_left_is_removed_at_the_next_look_before_anything_else(
        tmp_path, copied, refreshed, kind):
    left = _left_by_a_dead_job(tmp_path, refreshed=refreshed)
    stale = login_temporary(left.real)
    assert stale.name == "auth.json.ar-job"
    other = tmp_path / "other.txt"
    other.write_text("not a login")
    if kind == "a_file":
        stale.write_text("half a stand-in login, left by a crash")
    else:
        stale.symlink_to(other)
    assert _look(left) == ("copied_back" if refreshed else "unchanged")
    assert not os.path.lexists(stale), "the left-over is gone"
    assert left.real.read_text() == (REFRESHED if refreshed else SIGNED_IN)
    assert other.read_text() == "not a login", "a link is removed, never written through"
    assert (left.login_dir / ".ar-login.lock").exists(), "removed under the login's lock"
    assert _nothing_else_beside(left, ".ar-login.lock")


@POSIX
def test_a_job_s_own_end_uses_the_same_routine_and_says_the_same_words(tmp_path, copied):
    project = tmp_path / "project"
    project.mkdir()
    login_dir = _login_dir(tmp_path)
    login_dir.mkdir(parents=True)
    real = login_dir / "auth.json"
    real.write_text(SIGNED_IN)
    box = JobSandbox(provider="codex", copy=project, job_root=tmp_path / "job", login_file=real,
                     login_variable="CODEX_HOME")
    if not box.available():
        pytest.skip("the job sandbox is not available here")
    box.prepare()
    saved = box.login_copy_record()
    copy = box.home / LOGIN_FILES["codex"]
    assert saved == {"provider": "codex", "login_file": str(real), "real_key": _key(real), "copy_key": _key(copy)}
    assert saved["copy_key"][2] == 0, "the copy's time is one no write can carry"
    assert box.finish_login() == "unchanged"
    copy.write_text(REFRESHED)
    (login_dir / "auth.json.ar-job").write_text("left by a crash")  # A job's own end removes a left-over too.
    assert box.finish_login() == "copied_back" and real.read_text() == REFRESHED
    assert not (login_dir / "auth.json.ar-job").exists()
    # A live login, or none, has nothing to save.
    live = JobSandbox(provider="codex", copy=project, job_root=tmp_path / "job2")
    assert live.login_copy_record() is None and live.finish_login() == "none"


# --- At recovery -------------------------------------------------------------------------------------------------------------

@POSIX
def test_a_refreshed_copy_goes_back_under_the_login_s_lock_and_says_copied_back(tmp_path, copied):
    left = _left_by_a_dead_job(tmp_path)
    assert _look(left) == "copied_back"
    assert left.real.read_text() == REFRESHED and oct(left.real.stat().st_mode & 0o777) == "0o600"
    assert (left.login_dir / ".ar-login.lock").exists(), "the lock a job takes"
    assert left.copy.exists(), "this step copies; the folder's removal is the caller's next step"
    assert _look(left) == "conflict_kept_real", "a second look copies nothing"


@POSIX
@pytest.mark.parametrize("shared", [True, False], ids=["a_call_on_the_login", "another_job_on_the_login"])
def test_the_copy_back_never_waits_for_a_busy_login_and_says_failed_until_it_is_free(tmp_path, copied, shared):
    """Source323a (A3): it runs under its area's lock at AR's start, and a job can hold a login for an hour. Busy
    is "failed" at once (not done yet); nothing is copied, and the next look tries again."""
    from agent_rocko.native_cli_retention import cli_login_use
    left = _left_by_a_dead_job(tmp_path)
    holding, release = threading.Event(), threading.Event()

    def holder():
        with cli_login_use(str(left.login_dir), exclusive=not shared):
            holding.set()
            release.wait(30)
    thread = threading.Thread(target=holder)
    thread.start()
    assert holding.wait(5)
    began = time.monotonic()
    try:
        assert _look(left) == "failed"
        assert time.monotonic() - began < 0.5, "it did not wait for the holder"
        assert left.real.read_text() == SIGNED_IN and left.copy.read_text() == REFRESHED
        assert _nothing_else_beside(left, ".ar-login.lock"), "no temporary was made"
    finally:
        release.set()
        thread.join()
    assert _look(left) == "copied_back" and left.real.read_text() == REFRESHED


@POSIX
def test_in_every_other_case_nothing_is_copied_and_no_lock_is_taken(tmp_path, copied):
    # The job did not refresh its copy.
    left = _left_by_a_dead_job(tmp_path / "a", refreshed=False)
    assert _look(left) == "unchanged"
    # Something else refreshed the real login meanwhile: it stays.
    left = _left_by_a_dead_job(tmp_path / "b")
    left.real.write_text(MEANWHILE)
    assert _look(left) == "conflict_kept_real"
    assert left.real.read_text() == MEANWHILE
    # The copy is not a plain file.
    left = _left_by_a_dead_job(tmp_path / "c")
    left.copy.unlink()
    left.copy.symlink_to(left.real)
    assert _look(left) == "not_plain" and left.real.read_text() == SIGNED_IN
    # The real file is gone.
    left = _left_by_a_dead_job(tmp_path / "d")
    left.real.unlink()
    assert _look(left) == "missing" and not left.real.exists()
    # The copy is gone.
    left = _left_by_a_dead_job(tmp_path / "e")
    left.copy.unlink()
    assert _look(left) == "missing" and left.real.read_text() == SIGNED_IN
    for name in "abcde":
        assert not (_login_dir(tmp_path / name) / ".ar-login.lock").exists(), name


@POSIX
def test_a_run_with_no_saved_keys_and_a_live_login_are_not_looked_at(tmp_path, copied, monkeypatch):
    left = _left_by_a_dead_job(tmp_path / "a", record=False)  # A run started before this build.
    assert _look(left) is None and left.real.read_text() == SIGNED_IN
    left = _left_by_a_dead_job(tmp_path / "b")
    monkeypatch.setitem(LOGIN_LIVE, "codex", True)  # A live login is bound, never copied.
    assert _look(left) is None and left.real.read_text() == SIGNED_IN
    assert _look(left, "no-such-cli") is None


@POSIX
@pytest.mark.parametrize("break_it", ["not_json", "another_cli", "another_file_name", "relative_path", "short_key",
                                      "text_in_a_key", "a_link", "too_big", "no_keys", "outside_this_installation",
                                      "a_dot_dot_path"])
def test_a_saved_record_that_is_not_exactly_what_ar_writes_copies_nothing(tmp_path, copied, break_it):
    left = _left_by_a_dead_job(tmp_path)
    saved = dict(left.saved)
    if break_it == "not_json":
        left.record.write_text("{not json")
    elif break_it == "a_link":
        (tmp_path / "elsewhere.json").write_text(json.dumps(saved))
        left.record.unlink()
        left.record.symlink_to(tmp_path / "elsewhere.json")
    elif break_it == "too_big":
        left.record.write_text(json.dumps({**saved, "padding": "x" * 5000}))
    else:
        if break_it == "another_cli":
            saved["provider"] = "grok"
        elif break_it == "another_file_name":
            other = left.login_dir / "config.toml"  # A real file with the right keys, but not the login's own name.
            other.write_text(SIGNED_IN)
            saved.update(login_file=str(other), real_key=_key(other))
        elif break_it == "relative_path":
            saved["login_file"] = "auth.json"
        elif break_it == "short_key":
            saved["copy_key"] = saved["copy_key"][:2]
        elif break_it == "text_in_a_key":
            saved["real_key"] = [str(part) for part in saved["real_key"]]
        elif break_it == "no_keys":
            del saved["real_key"]
        elif break_it == "outside_this_installation":
            # A regular file of the login's own name, with the right keys, in a folder that is not one of this
            # installation's CLI homes (the second review's fix 2).
            outside = tmp_path / "another-place" / ".codex"
            outside.mkdir(parents=True)
            (outside / "auth.json").write_text(SIGNED_IN)
            saved.update(login_file=str(outside / "auth.json"), real_key=_key(outside / "auth.json"))
        elif break_it == "a_dot_dot_path":
            saved["login_file"] = str(left.login_dir / ".." / ".codex" / "auth.json")
        left.record.write_text(json.dumps(saved))
    assert _look(left) == "record_unreadable"
    assert left.real.read_text() == SIGNED_IN and not (left.login_dir / ".ar-login.lock").exists()
    assert sorted(path.name for path in left.login_dir.iterdir()) == sorted(
        ["auth.json"] + (["config.toml"] if break_it == "another_file_name" else []))


@POSIX
def test_a_copy_back_that_fails_says_so_and_never_raises(tmp_path, copied, monkeypatch):
    left = _left_by_a_dead_job(tmp_path)

    def broken(*args):
        raise OSError("the disk is full")
    monkeypatch.setattr(cli_job_runner, "login_back", broken)
    assert _look(left) == "failed" and left.real.read_text() == SIGNED_IN


@POSIX
def test_the_saved_path_must_sit_inside_this_installation_s_own_cli_homes(tmp_path, copied, monkeypatch):
    """Derived from the installation: its state root's CLI homes, and a root one of this AR process's own
    AR_HARNESS_<PROFILE>_CLI_ROOT variables names. Never from the record."""
    state = tmp_path / "state"
    monkeypatch.delenv("AR_HARNESS_WORKER_CLI_ROOT", raising=False)
    assert installation_login_roots(state) == (state / "harness" / "native-cli",)
    left = _left_by_a_dead_job(tmp_path)
    assert login_back_after_restart("codex", left.job_root) == "record_unreadable", "no roots given: nothing is taken"
    assert login_back_after_restart("codex", left.job_root, (tmp_path / "state" / "harness",)) == "copied_back"
    # A login the person keeps elsewhere, named by the installation's own variable.
    elsewhere = _left_by_a_dead_job(tmp_path / "second")
    other_root = tmp_path / "kept-elsewhere"
    moved = other_root / "home" / ".codex"
    moved.mkdir(parents=True)
    (moved / "auth.json").write_text(SIGNED_IN)
    saved = {**elsewhere.saved, "login_file": str(moved / "auth.json"), "real_key": _key(moved / "auth.json")}
    elsewhere.record.write_text(json.dumps(saved))
    assert login_back_after_restart("codex", elsewhere.job_root, installation_login_roots(state)) == "record_unreadable"
    monkeypatch.setenv("AR_HARNESS_WORKER_CLI_ROOT", str(other_root))
    assert other_root in installation_login_roots(state)
    assert login_back_after_restart("codex", elsewhere.job_root, installation_login_roots(state)) == "copied_back"
    assert (moved / "auth.json").read_text() == REFRESHED and elsewhere.real.read_text() == SIGNED_IN
    monkeypatch.setenv("AR_HARNESS_WORKER_CLI_ROOT", "not/absolute")
    assert installation_login_roots(state) == (state / "harness" / "native-cli",)


@SANDBOX
@pytest.mark.parametrize("reviewer", [False, True], ids=["worker", "reviewer"])
def test_the_copy_back_comes_before_the_private_folder_is_removed_and_its_word_is_handed_on(
        project_area, monkeypatch, copied, reviewer):
    from agent_rocko.cli_job_runner import make_job_copy, read_job_copy_record
    left = _left_by_a_dead_job(project_area)
    copy = make_job_copy(project_area / "project", project_area / "state" / "copy-1")
    seen, said, real = [], [], cli_job_runner.login_back_after_restart

    def looked(provider, job_root, login_roots=()):
        seen.append((left.copy.exists(), (Path(job_root) / "home").is_dir()))
        return real(provider, job_root, login_roots)
    monkeypatch.setattr(cli_job_runner, "login_back_after_restart", looked)
    base = None if reviewer else read_job_copy_record(copy)["base"]
    diff = recover_interrupted_job(provider="codex", copy=copy, job_root=left.job_root, base=base,
                                   reviewer=reviewer, work_root=project_area / "state" / "recover-1",
                                   said_login=said.append, login_roots=left.roots)
    assert seen == [(True, True)], "the copy was still there when the login was looked at"
    assert said == ["copied_back"] and left.real.read_text() == REFRESHED
    assert sorted(path.name for path in left.job_root.iterdir()) == ["records"], "then the folder went, whole"
    assert ("skipped" in diff) is reviewer
    # Nothing to say: nothing is said.
    quiet = _left_by_a_dead_job(project_area / "second", record=False)
    recover_interrupted_job(provider="codex", copy=copy, job_root=quiet.job_root, base=None, reviewer=True,
                            said_login=said.append)
    assert said == ["copied_back"] and not (quiet.job_root / "home").exists()


@SANDBOX
def test_ar_s_record_of_the_interrupted_run_says_what_became_of_its_login(project_area, monkeypatch, copied):
    """Through AR's own recovery of an interrupted run (the sweep at AR's start): the row gets the word."""
    area, job_root = _interrupted_run(project_area, monkeypatch)
    login_dir = _login_dir(project_area)  # Inside this stand-in installation's CLI homes, where AR's sweep looks.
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
    assert fab.recover_interrupted_jobs(project_area / "state" / "cli-jobs") == 1
    row, = _runs(project_area)
    assert (row["code"], row["stopped_by"], row["login"], row["patch_files"]) == (
        "cli_job_interrupted", "ar_restarted", "copied_back", 2)
    assert real.read_text() == REFRESHED and sorted(path.name for path in job_root.iterdir()) == ["records"]


@SANDBOX
def test_an_interrupted_run_with_no_saved_keys_is_recovered_as_before_and_its_row_says_nothing_of_a_login(
        project_area, monkeypatch, copied):
    area, job_root = _interrupted_run(project_area, monkeypatch)
    assert fab.recover_interrupted_jobs(project_area / "state" / "cli-jobs") == 1
    row, = _runs(project_area)
    assert row["code"] == "cli_job_interrupted" and "login" not in row
    assert sorted(path.name for path in job_root.iterdir()) == ["records"]


# --- Real child: a job on a copied login, and AR's process killed under it ------------------------------------------------

_STAND_IN = 'open(os.path.expanduser("~/.codex/stand-in.json"), "w").write("stand-in")\n'
assert _STAND_IN in CLI
# The stand-in CLI "refreshes" its login the way a CLI with a rotating token does: it rewrites the file in its home.
LOGIN_CLI = CLI.replace(_STAND_IN, _STAND_IN + (
    'login = os.path.expanduser("~/.codex/auth.json")\n'
    'if os.path.exists(login):\n'
    '    open(login, "w").write(%r)\n' % REFRESHED))


def _login_route(stand_in):
    """The stand-in route with a login of its own: a stand-in file in a folder the test made."""
    stand_in.fake.write_text(LOGIN_CLI.format(python=sys.executable))
    login_dir = _login_dir(stand_in.root)
    login_dir.mkdir(parents=True, exist_ok=True)
    real = login_dir / "auth.json"
    if not real.exists():
        real.write_text(SIGNED_IN)
    return login_dir, real


def _login_adapter(fake, login_dir):
    adapter = _adapter(fake)
    adapter.login_environment_name = "CODEX_HOME"
    adapter.environment = {"CODEX_HOME": str(login_dir)}
    return adapter


def child_main(root, fake, login_dir):
    """The AR process of the kill tests: the worker step with the real job runner, on a copied login."""
    LOGIN_LIVE["codex"] = False  # In this process only.

    def setter(target, name, value):
        setattr(target, name, value)
    run, _ = _seam(Path(root), setter, adapter=_login_adapter(fake, login_dir),
                   limits=JobLimits(no_progress_seconds=60.0))
    run(prompt="thinks")


@SANDBOX
def test_real_child_a_job_s_own_end_copies_its_refreshed_login_back_and_leaves_the_saved_keys(
        stand_in, monkeypatch, copied):
    login_dir, real = _login_route(stand_in)
    before = _key(real)
    run, _ = _seam(stand_in.root, monkeypatch.setattr, adapter=_login_adapter(stand_in.fake, login_dir),
                   limits=JobLimits(no_progress_seconds=60.0))
    run(prompt="report")
    row, = _runs(stand_in.root)
    saved = json.loads((Path(row["records"]) / LOGIN_COPY_RECORD).read_text())
    assert saved["provider"] == "codex" and saved["login_file"] == str(real) and saved["real_key"] == before
    assert set(saved) == {"provider", "login_file", "real_key", "copy_key"}, "metadata only"
    assert json.loads((Path(row["records"]) / "job.json").read_text())["login"] == "copied_back"
    assert real.read_text() == REFRESHED and not (Path(row["job_root"]) / "home").exists()


def _kill_mid_job(stand_in, login_dir):
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_login_back_after_restart import child_main; child_main(*sys.argv[1:])"
            % (str(here.parents[2]), str(Path(fab.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(stand_in.root), str(stand_in.fake), str(login_dir)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def working():
            if ar.poll() is not None:
                raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-3000:])
            try:
                row, = _runs(stand_in.root)
            except (OSError, ValueError):
                return None
            copy = Path(row["job_root"]) / "home" / LOGIN_FILES["codex"]
            record = Path(row["job_root"]) / "records" / LOGIN_COPY_RECORD
            if not copy.exists() or not record.exists():
                return None
            # By metadata, as AR tells it: the job has rewritten its copy.
            return row if _key(copy) != json.loads(record.read_text())["copy_key"] and (
                Path(row["copy"]) / "app.py").read_text() == "print('two')\n" else None
        row = _until(working, 90, "the job to refresh its copied login and make its edit")
        os.kill(ar.pid, signal.SIGKILL)  # AR dies. No clean-up of its own runs.
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    _until(lambda: not _job_processes(stand_in.fake), 15, "the job to die with its AR process")
    return row


@SANDBOX
@pytest.mark.parametrize("meanwhile", [False, True], ids=["copied_back", "real_file_changed_meanwhile"])
def test_real_child_ar_killed_under_a_job_that_refreshed_its_copied_login(stand_in, monkeypatch, copied, meanwhile):
    login_dir, real = _login_route(stand_in)
    row = _kill_mid_job(stand_in, login_dir)
    job_root = Path(row["job_root"])
    # What the dead AR left: the real stand-in login as it was, the refreshed copy in the private folder, the keys.
    assert real.read_text() == SIGNED_IN and (job_root / "home" / LOGIN_FILES["codex"]).exists()
    assert _runs(stand_in.root)[0]["ended"] is False and len(_markers(stand_in.root)) == 1
    if meanwhile:
        real.write_text(MEANWHILE)  # Something else refreshed the real login before AR's next start.
    # AR's next start: the sweep recovers the run.
    assert fab.recover_interrupted_jobs(stand_in.root / "state" / "cli-jobs") == 1
    done, = _runs(stand_in.root)
    assert (done["code"], done["stopped_by"], done["patch_files"]) == ("cli_job_interrupted", "ar_restarted", 1)
    assert done["login"] == ("conflict_kept_real" if meanwhile else "copied_back")
    assert real.read_text() == (MEANWHILE if meanwhile else REFRESHED)
    assert sorted(path.name for path in job_root.iterdir()) == ["records"], "the private folder is gone, whole"
    assert _markers(stand_in.root) == [] and not (login_dir / "auth.json.ar-job").exists()
