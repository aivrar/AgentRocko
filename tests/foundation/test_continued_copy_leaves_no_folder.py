"""Source328a (baby step 5, item l): a continued copy removes the folder it worked in.

A step's next job starts from a fresh copy with the kept patch applied by git in a sandbox of its own. That sandbox's
folder (prepare-<n>-...) was emptied and left: one more empty folder in the step's area for every continued copy
(12 on the user's install since 2026-11-10)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agent_rocko import cli_job_runner
from .test_cli_job_phase2 import _git, area  # noqa: F401  (the fixture is used by name)
from .test_died_job_retries_same_route import (  # noqa: F401
    _workflow, dying, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_restart_reruns_step import _job_seam, _rows


def _prepare_folders(folder):
    return sorted(name for name in os.listdir(folder) if name.startswith("prepare"))


@SANDBOX
def test_real_child_the_job_after_a_killed_one_leaves_no_prepare_folder(tmp_path, dying, monkeypatch):
    run, seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies" if n == 1 else "report"))
    assert done.result["status"] == "accepted" and len(seen) == 2, done.result["reason"]
    died, again = _rows(dying)
    step_area = Path(again["job_root"]).parent
    assert (seen[1]["copy"] / "app.py").read_text() == "print('two')\n", "the second job started from the kept patch"
    # Before Source328a: one empty prepare-2-<random> folder.
    assert _prepare_folders(step_area) == [], sorted(os.listdir(step_area))


def _first_patch(area):
    project = area / "project"
    first = cli_job_runner.make_job_copy(project, area / "jobs" / "copy-1")
    (first / "app.py").write_text("print('first job')\n")
    patch = area / "first.patch"
    _git("add", "-A", cwd=first)
    patch.write_bytes(subprocess.run(["git", "-C", str(first), "diff", "--cached", "--binary"],
                                     capture_output=True, check=True).stdout)
    return project, patch


@SANDBOX
def test_no_folder_is_left_when_the_patch_is_refused_or_the_step_fails_or_is_cancelled(area, monkeypatch):
    project, patch = _first_patch(area)
    jobs = area / "jobs"
    bad = area / "bad.patch"
    bad.write_text("not a patch\n")
    with pytest.raises(cli_job_runner.PatchRefused):
        cli_job_runner.continue_copy(project, jobs / "copy-2", patch=bad, provider="codex",
                                     job_root=jobs / "prepare-2")
    assert _prepare_folders(jobs) == []
    # The sandbox cannot be made at all.
    with monkeypatch.context() as broken:
        def no_sandbox(self):
            self.job_root.mkdir(parents=True)
            raise cli_job_runner.SandboxUnavailable("a test failure")
        broken.setattr(cli_job_runner.JobSandbox, "prepare", no_sandbox)
        with pytest.raises(cli_job_runner.SandboxUnavailable):
            cli_job_runner.continue_copy(project, jobs / "copy-3", patch=patch, provider="codex",
                                         job_root=jobs / "prepare-3")
    assert _prepare_folders(jobs) == []
    # The step that applies the patch stalls.
    with monkeypatch.context() as stalled:
        def stalls(command, **values):
            raise cli_job_runner.StepStalled(command, 1.0)
        stalled.setattr(cli_job_runner, "_watched_step", stalls)
        with pytest.raises(RuntimeError, match="could not be applied"):
            cli_job_runner.continue_copy(project, jobs / "copy-4", patch=patch, provider="codex",
                                         job_root=jobs / "prepare-4")
    assert _prepare_folders(jobs) == []
    # And when it works.
    made = cli_job_runner.continue_copy(project, jobs / "copy-5", patch=patch, provider="codex",
                                        job_root=jobs / "prepare-5")
    assert (made / "app.py").read_text() == "print('first job')\n" and _prepare_folders(jobs) == []


@SANDBOX
def test_a_folder_that_still_holds_something_is_not_removed(area, monkeypatch):
    # Only an empty folder goes: whatever is still in it stays where it is.
    project, patch = _first_patch(area)
    jobs = area / "jobs"
    real = cli_job_runner.JobSandbox.remove

    def remove(self):
        real(self)
        (self.job_root / "left-by-something").write_text("x")
    monkeypatch.setattr(cli_job_runner.JobSandbox, "remove", remove)
    cli_job_runner.continue_copy(project, jobs / "copy-2", patch=patch, provider="codex", job_root=jobs / "prepare-2")
    assert os.listdir(jobs / "prepare-2") == ["left-by-something"]
