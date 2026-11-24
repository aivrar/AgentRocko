"""sw24b (the auditor's fix round of ten points on sw24): a capture cut short is finished only when that is sound and
never loops; one capture at a time per project copy; ignored project files, links and folders in the clone, and
dependency folders AR's copy holds are all handled in the job copy's base; a failed copy leaves nothing; the words
say what is true; AR's git reads no system or user configuration. Real git, AR's real project copy, copies,
carry-on and capture, as in test_job_copy_holds_project_sw24; the CLI job is the same stand-in."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner, workspace_file_edits
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict

from .test_cli_job_phase2 import SANDBOX
from .test_job_copy_holds_project_sw24 import EXPERIMENT, FILES, README, _git_seam, _job, _seam
from .test_workspace_experiments import _git, _git_project


def _state(tmp_path) -> tuple[Path, dict]:
    path, = (tmp_path / "s" / "cli-jobs").glob("*/*/state.json")
    return path, json.loads(path.read_text())


def _cut_short(tmp_path, root):
    """The step's newest run as AR's own end leaves it when that came during its capture: a.py was taken, b.py not
    yet, and no capture record (the row closed after the restart says work_in_project)."""
    path, state = _state(tmp_path)
    run = state["runs"][-1]
    assert run["ok"] is True and (root / "a.py").read_text() == "a = 2\n"
    (root / "b.py").write_text("b = 1\n")
    run.update(ok=False, work_in_project=True)
    (Path(run["records"]) / fab.CAPTURE_RECORD).unlink()
    path.write_text(json.dumps(state))
    return run


def _rows(seam, event_type):
    return seam.log.of(event_type)


# 1 to 3: a capture cut short ---------------------------------------------------------------------------------------

@SANDBOX
@pytest.mark.parametrize("case", ["copy_gone", "no_start_record"])
def test_a_cut_capture_that_cannot_be_finished_takes_the_patch_route_and_says_part_is_in(tmp_path, monkeypatch, case):
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [_job({"a.py": "a = 2\n", "b.py": "b = 2\n"}),
                                                                    _job({})])
    seam.run()
    run = _cut_short(tmp_path, root)
    if case == "copy_gone":
        shutil.rmtree(run["copy"])  # 1: before, this run counted as finished and the worker was told "taken".
    else:
        cli_job_runner.project_record(Path(run["copy"])).unlink()  # 2: a run of before sw24.
    seam.run()
    assert (root / "b.py").read_text() == "b = 1\n", "never finished from the kept copy here"
    assert [row["reason"] for row in _rows(seam, "cli_job.capture_not_finished")] == [case]
    # The patch route: git won't take it where a.py was taken already, so a fresh copy, with the whole change given.
    assert [row["patch"] for row in _rows(seam, "cli_job.patch_carried")] == ["refused"]
    prompt, given = seam.prompts[-1], seam.given[-1]
    assert "part of it is in this folder already, and the rest could not be taken" in prompt
    assert "/tmp/ar-previous.patch" in prompt and "was taken into the project" not in prompt
    assert given["ar-previous.patch"] == Path(run["patch"]).read_bytes()
    assert seam.seen[-1]["files"]["a.py"] == b"a = 2\n" and seam.seen[-1]["files"]["b.py"] == b"b = 1\n"


@SANDBOX
def test_a_clash_while_finishing_is_merged_with_marks_recorded_on_the_run_and_never_tried_again(tmp_path,
                                                                                                 monkeypatch):
    # imgfix2 (fix round 6): the second run is given the clash met at the finish, so it changes a file; a run given
    # open findings that changes nothing gets one more run (test_imgfix2_worker_comfy_start), not what this tests.
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [_job({"a.py": "a = 2\n", "b.py": "b = 2\n"}),
                                                                    _job({"a.py": "a = 3\n"}), _job({})])
    seam.run()
    _cut_short(tmp_path, root)
    (root / "b.py").write_text("b = 'another job'\n")  # Taken meanwhile: finishing must not overwrite it.
    seam.run()  # merge1: the finish merges; the clash is marked, never a silent skip and never an overwrite.
    b = (root / "b.py").read_text()
    assert "b = 'another job'\n" in b and "b = 2\n" in b and fab.has_marks(b)
    assert ">>>>>>> AR-merge:edit" in b, "the finish merges under the step's own label"  # merge1 (mutation m31)
    _, state = _state(tmp_path)
    assert state["runs"][0]["finish_clashes"] == 1 and "finish_failed" not in state["runs"][0]
    assert [(row["files"], row["clashed"]) for row in _rows(seam, "cli_job.capture_finished")] == [(2, 1)]
    assert _rows(seam, "cli_job.capture_not_finished") == []
    assert "was taken into the project, so this folder holds it already" in seam.prompts[-1]
    seam.run()  # The next try starts after the new run; the old finish is never tried again.
    assert len(_rows(seam, "cli_job.capture_finished")) == 1 and len(seam.seen) == 3


# 4: one capture at a time per project copy -------------------------------------------------------------------------

def test_two_captures_run_against_each_other_and_the_failing_one_never_undoes_the_others_file(tmp_path, monkeypatch):
    edited, go, done = threading.Event(), threading.Event(), {}

    def b_job(copy, job_root, seen):
        outcome = _job({"a.py": "a = 'same'\n"})(copy, job_root, seen)
        edited.set()
        go.wait(20)  # B's capture starts once A's is under way.
        return outcome

    def start_b():
        def run_b():
            try:
                seam.run(step="b")
                done["b"] = "ok"
            except Exception as error:  # noqa: BLE001 - reported below
                done["b"] = repr(error)
        threading.Thread(target=run_b, daemon=True).start()
        assert edited.wait(20), "B's job made its copy and its edit from the same project state"

    jobs = [_job({"a.py": "a = 'same'\n", "b.py": "b = 'from a'\n"}, during=start_b), b_job]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    real, calls = workspace_file_edits.write_file, []

    def write_file(authority, fabric, experiment_id, path, **values):
        calls.append(path)
        if calls == ["a.py"]:  # A's first write: then B's capture is let go, and A's next write fails.
            written = real(authority, fabric, experiment_id, path, **values)
            go.set()
            time.sleep(1.5)
            return written
        if path == "b.py":  # merge1: both of A's tries at b.py (a refused write is read and merged once more).
            raise WorkspaceExperimentConflict("File changed during edit preparation")
        return real(authority, fabric, experiment_id, path, **values)

    monkeypatch.setattr(workspace_file_edits, "write_file", write_file)
    with pytest.raises(fab.OwnToolsError):
        seam.run(step="a")
    for _ in range(200):
        if "b" in done:
            break
        time.sleep(0.1)
    assert done.get("b") == "ok", done
    # Before: B's capture ran inside A's, counted a.py as already there, and A's undo then took a.py back.
    assert (root / "a.py").read_text() == "a = 'same'\n" and (root / "b.py").read_text() == "b = 1\n"
    lock = Path(fab.jobs_root_of(seam.fabric)) / fab._token(EXPERIMENT) / fab.CAPTURE_LOCK
    assert lock.is_file() and not lock.is_symlink()  # In AR's own area for this project copy.


# 5 and 6: what the base commit holds ------------------------------------------------------------------------------

def test_a_project_file_the_repos_ignore_rules_match_is_in_the_base_and_its_edit_is_taken(tmp_path, monkeypatch):
    authority, repo, root = _git_project(tmp_path, monkeypatch, {**FILES, ".gitignore": b"gen.cfg\n"},
                                         experiment=EXPERIMENT)
    (root / "gen.cfg").write_text("v = 1\n")  # AR's copy holds it (an earlier capture, say).
    seam = _seam(tmp_path, monkeypatch, authority, root, [_job({"gen.cfg": "v = 2\n"})], ("gen.cfg",))
    seam.run()
    assert "gen.cfg" in _git(seam.seen[0]["copy"], "ls-files").split()
    assert (root / "gen.cfg").read_text() == "v = 2\n"  # Before: not in the base, so not in the diff: not taken.


def test_at_a_project_path_ars_file_wins_over_a_link_or_a_folder_in_the_clone(tmp_path, monkeypatch):
    outside = tmp_path / "outside.txt"
    outside.write_text("never written\n")
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [_job({"a.py": "a = 2\n"})])
    os.symlink(outside, repo / "cfg.txt")  # The person's later commits: a link and a folder at AR's file paths.
    (repo / "data").mkdir()
    (repo / "data" / "inner.txt").write_text("the person's\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "later")
    (root / "cfg.txt").write_text("AR's\n")
    (root / "data").write_text("AR's data\n")
    seam.run()  # Before: the whole copy failed ("a link inside the copy is on the way").
    copy = seam.seen[0]["copy"]
    assert not (copy / "cfg.txt").is_symlink() and (copy / "cfg.txt").read_text() == "AR's\n"
    assert (copy / "data").is_file() and (copy / "data").read_text() == "AR's data\n"
    assert outside.read_text() == "never written\n" and (root / "a.py").read_text() == "a = 2\n"


def test_a_file_ars_copy_holds_under_a_dependency_folder_name_is_laid_and_its_edit_is_taken(tmp_path, monkeypatch):
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [_job({"node_modules/pkg.js": "x = 2\n"})],
                                            editable=("node_modules/pkg.js",))
    (root / "node_modules").mkdir()
    (root / "node_modules" / "pkg.js").write_text("x = 1\n")
    seam.run()  # Before: not laid, so the capture took the job's file for a clash and took nothing.
    assert seam.seen[0]["files"]["node_modules/pkg.js"] == b"x = 1\n"
    assert (root / "node_modules" / "pkg.js").read_text() == "x = 2\n"


# 7: a failed copy leaves nothing -----------------------------------------------------------------------------------

@pytest.mark.parametrize("where", ["lay", "after_the_records"])
def test_a_copy_that_fails_leaves_no_folder_and_no_record(tmp_path, monkeypatch, where):
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [])
    if where == "lay":
        monkeypatch.setattr(cli_job_runner, "_lay_project", lambda copy, lay: (_ for _ in ()).throw(
            ValueError("the project's files can't be laid in the job's copy")))
    else:
        monkeypatch.setattr(cli_job_runner, "_ignored_count", lambda copy: (_ for _ in ()).throw(OSError("disk")))
    copy = tmp_path / "jobs" / "copy-1"
    with pytest.raises((ValueError, OSError)):
        cli_job_runner.make_job_copy(repo, copy, lay=fab._project_lay(authority, EXPERIMENT))
    assert not os.path.lexists(copy)
    assert not cli_job_runner.job_copy_record(copy).exists() and not cli_job_runner.project_record(copy).exists()
    assert list((tmp_path / "jobs").iterdir()) == []


# 8 and 9: the words -----------------------------------------------------------------------------------------------

def test_a_lost_round_is_told_the_folder_is_the_project_as_it_is_now(tmp_path, monkeypatch):
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [_job({"a.py": "a = 2\n"}, ok=False),
                                                                    _job({})])
    with pytest.raises(fab.OwnToolsError):
        seam.run()
    path, state = _state(tmp_path)
    state["runs"][0]["patch"] = None  # It left no patch: nothing can be carried.
    path.write_text(json.dumps(state))
    seam.run()
    assert "This folder is the project as it is now, with any work AR has taken from other jobs since" in \
        seam.prompts[-1] and "as it was" not in seam.prompts[-1]


def test_the_lead_is_told_a_clashed_capture_took_what_merged_and_went_to_repair(tmp_path, monkeypatch):
    holder = {}
    jobs = [_job({"a.py": "a = 'x'\n", "b.py": "b = 'x'\n"}, during=lambda: holder["seam"].run(step="y")),
            _job({"a.py": "a = 'y'\n", "b.py": "b = 'y'\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    holder["seam"] = seam
    with pytest.raises(fab.OwnToolsError):
        seam.run(step="x")
    runs = [run for path in (tmp_path / "s" / "cli-jobs").glob("*/*/state.json")
            for run in json.loads(path.read_text())["runs"] if run.get("code") == fab.CAPTURE_CLASH]
    said = fab.stop_said(runs[0])
    assert said["reason"] == ("its work clashed with other work in the same files: AR took what merged and sent the "
                              "step to its repair round")
    assert "could not read what it changed" not in said["line"] and "nothing of it was taken" not in said["line"]


# 10: AR's git reads no system or user configuration --------------------------------------------------------------

def test_ars_git_on_a_job_copy_runs_no_filter_from_the_users_git_configuration(tmp_path, monkeypatch):
    marker = tmp_path / "filter-ran"
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitattributes").write_text("*.txt filter=named\n")
    (repo / "a.txt").write_text("one\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "start")
    (repo / "a.txt").write_text("the person's uncommitted work\n")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(f'[filter "named"]\n\tclean = touch {marker}; cat\n'
                                     f'\tsmudge = touch {marker}; cat\n')
    for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_SYSTEM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "config"))
    copy = cli_job_runner.make_job_copy(repo, tmp_path / "jobs" / "copy-1")
    assert not marker.exists(), "a filter named in the user's git configuration ran as AR"
    assert (copy / "a.txt").read_text() == "the person's uncommitted work\n"
    assert _git(copy, "log", "-1", "--format=%an <%ae>") == "Agent Rocko <agent-rocko@localhost.invalid>"
