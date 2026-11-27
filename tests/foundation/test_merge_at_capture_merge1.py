"""merge1: a merge step at capture, then a worker fixes any clash, then review of the whole result.

Real git and AR's real project-copy store throughout: real job copies (make_job_copy, with sw24's lay of AR's
project copy, as the worker makes them), AR's saved start of each (save_job_base), `git merge-file` on scratch files, and the store's own compare-and-swap writes. Fakes stand only
where a whole workflow or CLI would run: the round loop's methods are called on a stand-in controller.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import workspace_file_edits as edits
from agent_rocko.cli_job_fabric import OwnToolsError
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from .test_conversation_branches import invoke
from .test_job_stop_keeps_work import _fake_job, _fresh_lock_proof, _runs, _seam  # noqa: F401
from .test_workspace_session_release import _fork_fixture

POSIX = pytest.mark.skipif(os.name != "posix", reason="AR's jobs and their copies run on Linux")
pytestmark = POSIX

GIT = ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false"]
README = "# Proj\n\n## Todo\n- one\n\n## Notes\nnone yet\n\n## End\nbye\n"
EXP, USER = "project-copy", "user"


@pytest.fixture
def store(tmp_path, monkeypatch):
    """AR's real project-copy store, with README.md and a.py as the job copies start from."""
    fabric, registry, context, payload = _fork_fixture(tmp_path / "store")
    invoke(registry, context, payload)
    # These cases exercise the filesystem merge under an already-approved capture.
    fabric.task_workspace_authority = SimpleNamespace(reserve_capture=lambda *args: None)
    capture = fab.capture
    def approved_capture(host, **kwargs):
        return capture(host, **{"original_request": {"origin": "fixture"}, **kwargs})
    monkeypatch.setattr(fab, "capture", approved_capture)
    for path, text in (("README.md", README), ("a.py", "A = 1\n")):
        edits.write_file(fabric.workspace_experiments, fabric, EXP, path, principal_id=USER, expected_sha256=None,
                         content=text)
    return fabric


@pytest.fixture
def job_project(tmp_path):
    """run_worker's project (one commit) and AR's state folder, inside this test's own folder."""
    _repo(tmp_path / "jp" / "project", {"app.py": "print('one')\n"})
    return tmp_path / "jp"


def _repo(root: Path, files: dict) -> Path:
    root.mkdir(parents=True)
    for name, text in files.items():
        (root / name).write_text(text)
    for args in (["init", "-q"], ["add", "-A"], [*GIT, "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    return root


def _copy(store, tmp_path, name, paths, files=None):
    """A job's copy of the project as the store holds it now (sw24's lay, as the worker makes it), with AR's saved
    start (no job has run in it yet)."""
    source = _repo(tmp_path / ("src-" + name), files or {"README.md": README, "a.py": "A = 1\n"})
    copy = cli_job_runner.make_job_copy(source, tmp_path / "jobs" / name,
                                        lay=fab._project_lay(store.workspace_experiments, EXP))
    cli_job_runner.save_job_base(copy, paths)
    return copy


def _job(copy: Path, changes: dict) -> Path:
    """What a finished job leaves: its files changed in its copy, and AR's list of the changed names."""
    records = copy.parent / (copy.name + "-records")
    records.mkdir()
    names = b""
    for path, text in changes.items():
        status = b"D" if text is None else b"M" if (copy / path).exists() else b"A"
        if text is None:
            (copy / path).unlink()
        else:
            (copy / path).write_text(text)
        names += status + b"\0" + path.encode() + b"\0"
    (records / "diff.names").write_bytes(names)
    return records


def _capture(fabric, copy, records, workload, paths=("README.md", "a.py"), deletable=(), open_task=False):
    task = {"options": {"experiment_id": EXP, "editable_paths": list(paths), "deletable_paths": list(deletable)},
            **({"open": True} if open_task else {})}
    return fab.capture(fabric, experiment_id=EXP, principal_id=USER, copy=copy, records=records,
                       workspace_task=task, workload=workload, workflow="wf-1")


def _text(fabric, path):
    value = edits.read_file(fabric.workspace_experiments, fabric, EXP, path, principal_id=USER)
    return value["content"] if value["exists"] else None


def _record(fabric):
    path = fab._clash_record(fabric.workspace_experiments, EXP)
    return json.loads(path.read_text()) if path.exists() else None


# --- The merge at capture -----------------------------------------------------------------------------------------

def test_two_jobs_from_one_start_both_land_and_the_second_is_merged_not_overwritten(store, tmp_path):
    """Run E's case: the second job's copy was made before the first job's work was taken."""
    first, second = _copy(store, tmp_path, "a", ["README.md", "a.py"]), _copy(store, tmp_path, "b", ["README.md"])
    got = _capture(store, first, _job(first, {"README.md": README.replace("- one\n", "- one\n- two\n"),
                                              "a.py": "A = 2\n"}), "edit-a")
    assert got["counts"]["written"] == 2 and got["clashes"] == []
    got = _capture(store, second, _job(second, {"README.md": README.replace("none yet", "both kept")}), "edit-b")
    assert got["included"] == [{"path": "README.md", "change": "modified", "how": "merged"}]
    assert got["counts"]["merged"] == 1 and got["clashes"] == []
    assert _text(store, "README.md") == README.replace("- one\n", "- one\n- two\n").replace("none yet", "both kept")
    assert _text(store, "a.py") == "A = 2\n"
    assert _record(store) is None, "no clash: AR makes no record"


def test_a_clash_is_written_with_ar_s_marks_recorded_and_the_other_files_are_taken(store, tmp_path, monkeypatch):
    """Both sides are kept between AR's own labelled lines; git's user and global config are never read."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[merge]\n\tconflictStyle = diff3\n")  # Would add a base section if read.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "merge.conflictStyle")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "diff3")
    merges, real_run = [], subprocess.run

    def run(argv, *args, **kwargs):
        if list(argv[:2]) == ["git", "merge-file"]:
            merges.append(kwargs.get("env"))
        return real_run(argv, *args, **kwargs)
    monkeypatch.setattr(cli_job_runner.subprocess, "run", run)
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md", "b.txt"])
    _capture(store, first, _job(first, {"README.md": README.replace("- one", "- 1"), "new.txt": "x\n"}), "edit-a",
             paths=("README.md", "new.txt"))
    got = _capture(store, second, _job(second, {"README.md": README.replace("- one", "- uno"), "b.txt": "b\n",
                                                "new.txt": "y\n"}), "edit-b", paths=("README.md", "b.txt", "new.txt"))
    assert {row["path"]: row.get("how") for row in got["included"]} == {
        "README.md": "marked", "b.txt": None, "new.txt": "marked"}
    assert got["clashes"] == [{"path": "README.md", "change": "modified", "marks": True},
                              {"path": "new.txt", "change": "added", "marks": True}]
    assert _text(store, "README.md") == README.replace(
        "- one\n", "<<<<<<< AR-merge:project\n- 1\n=======\n- uno\n>>>>>>> AR-merge:edit-b\n")
    assert "|||||||" not in _text(store, "README.md")
    # This git's merge-file reads no merge config outside a repository, so the env itself is checked: only AR's own
    # values reach it (no HOME, no GIT_CONFIG_* of the person's, nothing else from AR's process).
    assert merges and all(sorted(env) == ["GIT_CEILING_DIRECTORIES", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "HOME",
                                          "LC_ALL", "PATH"] and env["GIT_CONFIG_GLOBAL"] == "/dev/null"
                          and env["HOME"] != str(home) for env in merges)
    assert _text(store, "b.txt") == "b\n", "a clash never holds back the job's other files"
    assert _text(store, "new.txt") == "<<<<<<< AR-merge:project\nx\n=======\ny\n>>>>>>> AR-merge:edit-b\n"
    record = _record(store)
    assert sorted(record["marked"]) == ["README.md", "new.txt"] and record["marked"]["README.md"]["workload"] == "edit-b"
    assert record["steps"] == {'["wf-1","edit-b"]': {"workflow": "wf-1", "marked": ["README.md", "new.txt"],
                                                     "not_written": []}}
    assert fab.step_clashes(store, EXP, "edit-b", "wf-1") == {"marked": ["README.md", "new.txt"], "not_written": []}
    assert fab.step_clashes(store, EXP, "edit-b", "wf-2") == {"marked": [], "not_written": []}
    assert fab.clash_marks_left(store, EXP, principal_id=USER) == ["README.md", "new.txt"]
    assert not list(first.parent.glob("*-records/merge-*")) and not list(second.parent.glob("*-records/merge-*"))


def test_a_later_capture_with_the_marks_resolved_clears_the_record(store, tmp_path):
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md"])
    _capture(store, first, _job(first, {"README.md": README.replace("- one", "- 1")}), "edit-a")
    _capture(store, second, _job(second, {"README.md": README.replace("- one", "- uno")}), "edit-b")
    marked = _text(store, "README.md")
    # The repair round's copy starts from the project as it is now, marks included.
    repair = _copy(store, tmp_path, "b2", ["README.md"], files={"README.md": marked, "a.py": "A = 1\n"})
    still = marked.replace("- 1\n", "- 1 and uno\n")  # Edited near the clash; the marks are still there.
    got = _capture(store, repair, _job(repair, {"README.md": still}), "edit-b")
    # merge1b (fix 5): text written with AR's marks still in it is a clash, so no test or review counts on it.
    assert got["counts"]["marked"] == 1 and got["clashes"] == [{"path": "README.md", "change": "modified",
                                                                "marks": True}]
    assert sorted(_record(store)["marked"]) == ["README.md"], "written with AR's marks still in it: kept"
    assert _record(store)["steps"] == {'["wf-1","edit-b"]': {"workflow": "wf-1", "marked": ["README.md"],
                                                             "not_written": []}}, "replaced by its newest capture"
    again = _copy(store, tmp_path, "b3", ["README.md"], files={"README.md": still, "a.py": "A = 1\n"})
    _capture(store, again, _job(again, {"README.md": README.replace("- one", "- 1 and uno")}), "edit-b")
    assert _record(store) is None and fab.clash_marks_left(store, EXP, principal_id=USER) == []


def test_a_project_file_that_moves_between_read_and_write_is_read_and_merged_again(store, tmp_path, monkeypatch):
    """The compare-and-swap refuses a write over a file that changed since AR read it; AR reads it again and merges
    once more, so the change that landed in between is kept."""
    copy = _copy(store, tmp_path, "b", ["README.md"])
    real, landed = edits.write_file, []

    def write_file(authority, fabric, experiment_id, path, *, expected_sha256, content, **more):
        if not landed:  # Another capture lands first, between AR's read and its write.
            landed.append(real(authority, fabric, experiment_id, path, expected_sha256=expected_sha256,
                               content=README.replace("bye", "ciao"), **more))
        return real(authority, fabric, experiment_id, path, expected_sha256=expected_sha256, content=content, **more)
    monkeypatch.setattr(edits, "write_file", write_file)
    got = _capture(store, copy, _job(copy, {"README.md": README.replace("none yet", "both kept")}), "edit-b")
    assert got["counts"]["merged"] == 1
    assert _text(store, "README.md") == README.replace("bye", "ciao").replace("none yet", "both kept")


def test_a_removal_against_a_change_is_a_clash_that_leaves_the_project_s_file(store, tmp_path):
    first, second = _copy(store, tmp_path, "a", ["a.py"]), _copy(store, tmp_path, "b", ["a.py", "README.md"])
    _capture(store, first, _job(first, {"a.py": "A = 2\n"}), "edit-a")
    got = _capture(store, second, _job(second, {"a.py": None, "README.md": README + "more\n"}), "edit-b",
                   deletable=("a.py",))
    assert got["clashes"] == [{"path": "a.py", "change": "deleted", "marks": False}]
    assert [row["path"] for row in got["included"]] == ["README.md"] and got["counts"]["not_written"] == 1
    assert _text(store, "a.py") == "A = 2\n" and _text(store, "README.md") == README + "more\n"
    assert _record(store) == {"marked": {}, "experiment_id": EXP,
                              "steps": {'["wf-1","edit-b"]': {"workflow": "wf-1", "marked": [],
                                                              "not_written": ["a.py"]}}}
    assert fab.clash_marks_left(store, EXP, principal_id=USER) == [], "nothing marked, so nothing to resolve"
    # And the other way round: the project removed the file, the job changed it.
    edits.write_file(store.workspace_experiments, store, EXP, "a.py", principal_id=USER,
                     expected_sha256=edits.read_file(store.workspace_experiments, store, EXP, "a.py",
                                                     principal_id=USER)["sha256"], content=None)
    third = _copy(store, tmp_path, "c", ["a.py"])
    got = _capture(store, third, _job(third, {"a.py": "A = 3\n"}), "edit-c")
    assert got["counts"]["not_written"] == 1 and _text(store, "a.py") is None


# --- AR's saved start, not the job's .git ---------------------------------------------------------------------------

def test_the_start_is_what_ar_laid_and_a_job_rewriting_its_git_changes_nothing(store, tmp_path):
    copy = _copy(store, tmp_path, "b", ["README.md", "gone.md"], files={"README.md": "the repo's own text\n"})
    record = cli_job_runner.read_job_base(copy)
    assert cli_job_runner.base_bytes(copy, record["files"]["README.md"]) == README.encode()  # AR's, not the repo's.
    assert record["files"]["gone.md"] == {"absent": True} and set(record) == {"files"}  # No git listing.
    first = _copy(store, tmp_path, "a", ["README.md"])
    _capture(store, first, _job(first, {"README.md": README.replace("- one\n", "- one\n- two\n")}), "edit-a")
    # The job wipes and rewrites its copy's history: AR's saved start is what the merge uses.
    shutil.rmtree(copy / ".git")
    for args in (["init", "-q"], ["add", "-A"], [*GIT, "commit", "-qm", "forged"]):
        subprocess.run(["git", "-C", str(copy), *args], check=True, capture_output=True)
    got = _capture(store, copy, _job(copy, {"README.md": README.replace("none yet", "both kept")}), "edit-b")
    assert got["counts"]["merged"] == 1
    assert _text(store, "README.md") == README.replace("- one\n", "- one\n- two\n").replace("none yet", "both kept")


def test_a_saved_start_that_changed_fails_the_capture_and_puts_back_what_it_took(store, tmp_path):
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md", "a.py"])
    _capture(store, first, _job(first, {"README.md": README + "a\n"}), "edit-a")
    entry = cli_job_runner.read_job_base(second)["files"]["README.md"]
    (cli_job_runner.job_base_folder(second) / entry["file"]).write_text("tampered\n")
    with pytest.raises(ValueError, match="AR could not save README.md"):
        _capture(store, second, _job(second, {"a.py": "A = 9\n", "README.md": README + "b\n"}), "edit-b")
    assert _text(store, "a.py") == "A = 1\n" and _text(store, "README.md") == README + "a\n"


def test_a_copy_made_before_merge1_is_taken_as_before_and_counted(store, tmp_path):
    source = _repo(tmp_path / "src", {"README.md": README})
    copy = cli_job_runner.make_job_copy(source, tmp_path / "jobs" / "old")  # No saved start.
    edits.write_file(store.workspace_experiments, store, EXP, "README.md", principal_id=USER,
                     expected_sha256=edits.read_file(store.workspace_experiments, store, EXP, "README.md",
                                                     principal_id=USER)["sha256"], content=README + "other\n")
    got = _capture(store, copy, _job(copy, {"README.md": README + "mine\n"}), "edit-b")
    assert got["counts"]["unmerged"] == 1 and got["included"][0]["how"] == "unmerged"
    assert _text(store, "README.md") == README + "mine\n"
    said = []
    assert fab._merge_row(lambda *row: said.append(row), got, workflow_id="wf-1", workload_id="edit-b") == 0
    assert said[0][0] == "cli_job.capture.base_not_saved" and said[0][2]["unmerged"] == 1
    assert "README" not in json.dumps(said), "rows count; they name no file"


def test_an_open_task_s_file_outside_the_saved_ones_is_known_by_its_listed_id(store, tmp_path):
    first = _copy(store, tmp_path, "a", ["README.md"])
    second = _copy(store, tmp_path, "b", ["README.md"])
    got = _capture(store, first, _job(first, {"a.py": "A = 5\n"}), "edit-a", paths=(), open_task=True)
    assert got["counts"]["written"] == 1, "the project's a.py was still the listed start"
    got = _capture(store, second, _job(second, {"a.py": "A = 6\n"}), "edit-b", paths=(), open_task=True)
    assert got["clashes"] == [{"path": "a.py", "change": "modified", "marks": False}]
    assert _text(store, "a.py") == "A = 5\n"


# --- Known by AR's record, not by text ------------------------------------------------------------------------------

def test_only_ar_s_labelled_lines_in_a_recorded_path_count_as_a_clash(store, tmp_path):
    from agent_rocko.workspace_materialization import _refuse_clash_marks
    assert not fab.has_marks("<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> branch\n")
    assert fab.has_marks("x\r\n<<<<<<< AR-merge:project\r\n")
    first = _copy(store, tmp_path, "a", ["README.md", "a.py"])
    legit = "doc = '''\n<<<<<<< AR-merge:project\n'''\n"  # A file that holds the very words, written cleanly.
    _capture(store, first, _job(first, {"a.py": legit}), "edit-a")
    assert _record(store) is None and fab.clash_marks_left(store, EXP, principal_id=USER) == []
    changes = [{"path": "a.py", "new": legit.encode()}]
    _refuse_clash_marks(store.workspace_experiments, EXP, changes)  # Not in the record: a write-back may go.
    second, third = _copy(store, tmp_path, "b", ["README.md"]), _copy(store, tmp_path, "c", ["README.md"])
    _capture(store, second, _job(second, {"README.md": README.replace("bye", "ciao")}), "edit-b")
    _capture(store, third, _job(third, {"README.md": README.replace("bye", "adios")}), "edit-c")
    marked = [{"path": "README.md", "new": _text(store, "README.md").encode()}, *changes]
    with pytest.raises(WorkspaceExperimentConflict, match="still carry AR's clash marks.*README.md") as caught:
        _refuse_clash_marks(store.workspace_experiments, EXP, marked)
    assert "a.py" not in str(caught.value)


def test_a_record_ar_cannot_read_refuses_the_write_back_and_counts_as_marks_left(store, tmp_path):
    from agent_rocko.workspace_materialization import _refuse_clash_marks
    path = fab._clash_record(store.workspace_experiments, EXP)
    path.parent.mkdir(parents=True)
    path.write_text("not json")
    with pytest.raises(WorkspaceExperimentConflict, match="could not be read"):
        _refuse_clash_marks(store.workspace_experiments, EXP, [])
    assert fab.clash_marks_left(store, EXP, principal_id=USER) == ["(AR's record of clash marks could not be read)"]


# --- The step, recovery and the round loop --------------------------------------------------------------------------

def test_a_clashed_capture_fails_the_step_as_capture_clash_after_the_work_is_in(job_project, monkeypatch):
    run, _ = _seam(job_project, monkeypatch.setattr, job=_fake_job(edit="print('two')\n"))
    monkeypatch.setattr(fab, "capture", lambda fabric, **values: {
        "included": [{"path": "app.py", "change": "modified", "how": "marked"}], "outside": [],
        "clashes": [{"path": "app.py", "change": "modified", "marks": True}],
        "counts": {"marked": 1}, "written": []})
    with pytest.raises(OwnToolsError) as caught:
        run()
    assert caught.value.code == "capture_clash" and caught.value.recorded is True
    assert "app.py" not in str(caught.value), "the step's error counts; the finding names the files"
    row, = _runs(job_project)
    assert row["ok"] is False and row["code"] == "capture_clash" and row["captured"]["clashes"]
    assert (Path(row["records"]) / fab.CAPTURE_RECORD).is_file(), "what merged is in the project"
    start = cli_job_runner.read_job_base(Path(row["copy"]))
    assert cli_job_runner.base_bytes(Path(row["copy"]), start["files"]["app.py"]) == b"print('one')\n"


def test_a_clean_capture_still_finishes_the_step(job_project, monkeypatch):
    run, _ = _seam(job_project, monkeypatch.setattr, job=_fake_job(edit="print('two')\n"))
    result = run()
    assert "Files AR took into the project copy: app.py" in result.content
    row, = _runs(job_project)
    assert row["ok"] is True and row["code"] is None


def test_capture_clash_is_never_tried_on_another_route_and_reads_as_its_own_cause():
    from agent_rocko.model_failure_steps import next_step
    from agent_rocko.provider_failure_receipts import PROVIDER_FAILURE_CODES
    from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
    from agent_rocko.workflow_failure_recovery import NotRecoverable, WorkflowFailureRecovery
    assert next_step("capture_clash") is None and "capture_clash" in PROVIDER_FAILURE_CODES
    cause = RecursiveOperationSupervisor._failure_cause(
        SimpleNamespace(_emit=None), OwnToolsError("capture_clash", "x"), run_id="r", workload_id="w")
    assert cause == "capture_clash"
    spec = {"workload_id": "edit-b", "role": "worker"}
    with pytest.raises(NotRecoverable, match="capture_clash_goes_to_repair"):
        WorkflowFailureRecovery.plan(SimpleNamespace(), {"policy": {"failure_recovery": {}}},
                                     {"context": {"original_workloads": [spec]}, "workloads": [spec]},
                                     {"operation": {"workloads": [{"workload_id": "edit-b", "state": "failed",
                                                                   "failure_reason": "executor_error:capture_clash"}]}},
                                     [])


def _controller(store):
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
    authority = SimpleNamespace(assignment_context=lambda capsule_id, original: {"options": {"experiment_id": EXP}})
    fake = SimpleNamespace(fabric=SimpleNamespace(workspace_experiments=store.workspace_experiments,
                                                  task_workspace_authority=authority))
    return OrchestrationWorkflowController, fake


def _clashed(store, tmp_path):
    first, second = _copy(store, tmp_path, "a", ["README.md", "a.py"]), _copy(store, tmp_path, "b", ["README.md", "a.py"])
    _capture(store, first, _job(first, {"README.md": README.replace("- one", "- 1"), "a.py": "A = 2\n"}), "edit-a")
    _capture(store, second, _job(second, {"README.md": README.replace("- one", "- uno"), "a.py": None}), "edit-b",
             deletable=("a.py",))


def test_the_round_loop_turns_a_clash_into_one_named_repair_finding(store, tmp_path):
    from agent_rocko.orchestration_workflow_plan import _findings
    _clashed(store, tmp_path)
    controller, fake = _controller(store)
    original = [{"workload_id": "edit-a", "role": "worker", "capsule_id": "c-a", "depends_on": []},
                {"workload_id": "edit-b", "role": "worker", "capsule_id": "c-b", "depends_on": []}]
    saved = {"operation": {"workloads": [
        {"workload_id": "edit-a", "state": "completed"},
        {"workload_id": "edit-b", "state": "failed", "failure_reason": "executor_error:capture_clash"}]}}
    finding, = controller._clash_findings(fake, {"workflow_id": "wf-1"}, original, saved)
    assert finding["workload_id"] == "edit-b" and finding["kind"] == "repairable"
    assert "README.md" in finding["detail"] and ">>>>>>> AR-merge:edit-b" in finding["detail"]
    assert "left as the project has them" in finding["detail"] and "a.py" in finding["detail"]
    assert len(finding["detail"].encode()) <= 1024
    assert controller._clash_findings(fake, {"workflow_id": "wf-1"}, original, {"operation": {"workloads": [
        {"workload_id": "edit-b", "state": "failed", "failure_reason": "executor_error:cli_job_failed"}]}}) == []
    _findings([finding], {"edit-a", "edit-b"})  # The same check a host test's finding passes (make_context).


def test_a_long_list_of_files_still_fits_the_finding():
    detail = fab.clash_detail("edit-b", {"marked": [f"pkg/module_{n:03}.py" for n in range(80)],
                                         "not_written": ["gone.py"]})
    assert len(detail.encode()) <= 1024 and "more file" in detail and "pkg/module_000.py" in detail
    assert "could not be read" in fab.clash_detail("edit-b", None)


def test_nothing_with_ar_s_marks_is_accepted_and_the_reason_names_the_files(store, tmp_path, monkeypatch):
    _clashed(store, tmp_path)
    controller, fake = _controller(store)
    finished = []
    config = {"workflow_id": "wf-1", "policy": {}, "original_workloads": [
        {"workload_id": "edit-b", "role": "worker", "capsule_id": "c-b", "depends_on": []},
        {"workload_id": "test", "role": "worker", "capsule_id": "c-b", "depends_on": [], "test_command": {}}]}
    journal = SimpleNamespace(snapshot=lambda: {"config": config, "workflow_id": "wf-1", "revision": 3},
                              finish=lambda status, reason, command_id: finished.append((status, reason)))
    fake.__dict__.update(_save_job_report=lambda *a, **k: None, _extend_root=lambda *a: None, read=lambda wid: wid,
                         _marks_left=lambda config, kept=False: controller._marks_left(fake, config, kept))
    # The file reads go through AR's own fabric and its principal (its permission check); the record and the
    # check of each recorded path are the real ones.
    real = fab.clash_marks_left
    monkeypatch.setattr(fab, "clash_marks_left", lambda fabric, experiment_id, *, principal_id: real(
        store, experiment_id, principal_id=USER))
    controller._finish(fake, journal, "accepted", "reviews_accepted")
    assert finished == [("blocked", "unresolved_clash:README.md")]
    edits.write_file(store.workspace_experiments, store, EXP, "README.md", principal_id=USER,
                     expected_sha256=edits.read_file(store.workspace_experiments, store, EXP, "README.md",
                                                     principal_id=USER)["sha256"], content=README)
    controller._finish(fake, journal, "accepted", "reviews_accepted")
    # merge1b (fix 2b): edit-b's removal of a.py was never taken, and edit-b has had no capture since.
    assert finished[-1] == ("blocked", "change_not_taken:a.py"), "marks gone, but a change not taken"
    again = _copy(store, tmp_path, "b2", ["README.md", "a.py"])
    _capture(store, again, _job(again, {"README.md": _text(store, "README.md") + "fixed\n"}), "edit-b")
    controller._finish(fake, journal, "accepted", "reviews_accepted")
    assert finished[-1] == ("accepted", "reviews_accepted"), "marks gone and edit-b's next capture ended: accepted"


def test_a_copy_that_cannot_be_checked_is_not_accepted(store):
    controller, fake = _controller(store)

    def broken(capsule_id, original):
        raise PermissionError("grant gone")
    fake.fabric.task_workspace_authority = SimpleNamespace(assignment_context=broken)
    config = {"original_workloads": [{"workload_id": "edit", "role": "worker", "capsule_id": "c"}]}
    assert controller._marks_left(fake, config) == ["(the copy of step edit could not be checked)"]


def test_a_blocked_workflow_s_report_names_the_files_that_still_carry_marks(store):
    controller, fake = _controller(store)
    saved = []
    fake.__dict__.update(
        delivery_journal=SimpleNamespace(_append=lambda *row: saved.append(row)),
        job_report=lambda workflow_id: None, _route_gone_line=lambda snapshot, reason: None,
        _job_steps=lambda config: [], _marks_left=lambda config: ["README.md"])
    snapshot = {"config": {"workflow_id": "wf-1", "completion_delivery": {}, "policy": {}}, "rounds": [],
                "status": "running", "created_at_ns": 1}
    controller._save_job_report(fake, snapshot, reason="repair_round_guard")
    (_, _, _, payload, _), = saved
    assert payload["clash_marks"]["count"] == 1 and "README.md" in payload["clash_marks"]["line"]
    saved.clear()
    fake._marks_left = lambda config: []
    controller._save_job_report(fake, snapshot, reason="repair_round_guard")
    assert saved == [], "nothing to say: no report, as before"


# --- The plan rule and the words ------------------------------------------------------------------------------------

def test_the_create_workflow_words_say_shared_files_are_merged_only_from_discovery_125():
    from agent_rocko.mediated_application_services import _typed_request
    words = lambda version: _typed_request("application.orchestrators.create_workflow",  # noqa: E731
                                           discovery_version=version)["schema"]["properties"]["policy"][
        "properties"]["file_scopes"]["description"]
    assert "a file two editors share is allowed: AR merges each job's change into the copy" in words(125)
    assert ("AR merges each job's change into the copy where it can, and a file it cannot merge goes back to that "
            "editor's repair round with its change.") in words(125)  # merge1b (fix 2c)
    assert "cannot overlap" not in words(125)
    for older in (75, 123, 124):
        assert "Concurrent scopes cannot overlap; dependency handoffs can." in words(older)
        assert words(older) == ("Exact copy-relative editable paths per editing workload ID; covers every editing "
                                "worker. Subset of the original workspace grant. Concurrent scopes cannot overlap; "
                                "dependency handoffs can. Reviewers must read the complete current scoped sources "
                                "before approval.")


# --- The rebase onto sw24: the start as laid ------------------------------------------------------------------------

def test_a_copy_that_does_not_hold_what_ar_laid_saves_no_start_and_leaves_no_folder(store, tmp_path):
    source = _repo(tmp_path / "src", {"README.md": README, "a.py": "A = 1\n"})
    copy = cli_job_runner.make_job_copy(source, tmp_path / "jobs" / "b",
                                        lay=fab._project_lay(store.workspace_experiments, EXP))
    record = cli_job_runner.project_record(copy)
    laid = json.loads(record.read_text())
    record.write_text(json.dumps({**laid, "a.py": "0" * 64}))  # AR's record of the lay and the commit disagree.
    with pytest.raises(ValueError, match="did not hold what AR laid there"):
        cli_job_runner.save_job_base(copy, ["README.md", "a.py"])
    assert not cli_job_runner.job_base_folder(copy).exists() and cli_job_runner.read_job_base(copy) is None


def test_a_project_file_the_repos_ignore_rules_match_is_saved_at_the_start_and_merged(store, tmp_path):
    log = "one\ntwo\nthree\nfour\nfive\n"
    edits.write_file(store.workspace_experiments, store, EXP, "notes.log", principal_id=USER, expected_sha256=None,
                     content=log)
    files = {"README.md": README, "a.py": "A = 1\n", ".gitignore": "*.log\n"}
    first = _copy(store, tmp_path, "a", ["notes.log"], files=files)
    second = _copy(store, tmp_path, "b", ["notes.log"], files=files)
    assert cli_job_runner.base_bytes(second, cli_job_runner.read_job_base(second)["files"]["notes.log"]) == log.encode()
    _capture(store, first, _job(first, {"notes.log": log.replace("one", "ONE")}), "edit-a", paths=("notes.log",))
    got = _capture(store, second, _job(second, {"notes.log": log.replace("five", "FIVE")}), "edit-b",
                   paths=("notes.log",))
    assert got["counts"]["merged"] == 1 and not got["clashes"]
    assert _text(store, "notes.log") == log.replace("one", "ONE").replace("five", "FIVE")


def test_a_copy_with_a_lay_but_no_saved_start_is_merged_by_the_start_record_alone(store, tmp_path):
    source = _repo(tmp_path / "src", {"README.md": README, "a.py": "A = 1\n"})
    copy = cli_job_runner.make_job_copy(source, tmp_path / "jobs" / "sw24",  # sw24's copy: laid, no saved bytes.
                                        lay=fab._project_lay(store.workspace_experiments, EXP))
    first = _copy(store, tmp_path, "a", ["a.py"])
    _capture(store, first, _job(first, {"a.py": "A = 2\n"}), "edit-a")
    got = _capture(store, copy, _job(copy, {"a.py": "A = 3\n", "README.md": README + "mine\n"}), "edit-b")
    assert got["counts"]["written"] == 1 and got["clashes"] == [{"path": "a.py", "change": "modified", "marks": False}]
    assert _text(store, "a.py") == "A = 2\n" and _text(store, "README.md") == README + "mine\n"


def test_the_end_row_carries_the_copy_s_lay_time_and_laid_count(store, tmp_path):
    copy = _copy(store, tmp_path, "a", ["README.md"], files={"README.md": "the repo's own text\n", "a.py": "A = 1\n"})
    parts = cli_job_runner.copy_parts(cli_job_runner.read_job_copy_record(copy))
    laid = cli_job_runner.read_job_copy_record(copy)["laid"]
    assert parts["laid"] == laid >= 1 and type(parts["lay_s"]) is float  # README.md was AR's, not the repo's.
    row = fab._copy_parts_of(SimpleNamespace(copy_parts=parts))
    assert row["copy_laid"] == laid and row["copy_lay_s"] == parts["lay_s"]
    assert {"copy_lay_s", "copy_laid"} <= set(fab._RUN_ROW_FIELDS)


# --- The follow-up words (the auditor's decision of 11-17, road line 1) ---------------------------------------------

def test_the_result_card_names_a_same_copy_follow_up_first_and_start_change_as_a_new_project():
    from agent_rocko.task_execution_authorization import _FOLLOW_UP_HOW
    first = _FOLLOW_UP_HOW.index("application.orchestrators.create_workflow under the same project owner")
    assert first < _FOLLOW_UP_HOW.index("start_change makes a NEW project that does not hold this result's changes")
    assert "the same project copy, which holds the accepted work" in _FOLLOW_UP_HOW and "reason" in _FOLLOW_UP_HOW
    assert len(_FOLLOW_UP_HOW) <= 410, "bounded: the compact card that carries it stays far under its limit"


def test_from_125_the_follow_up_words_say_the_same_copy_holds_the_accepted_work_and_124_keeps_its_text():
    from agent_rocko import start_change as sc
    from agent_rocko.mediated_application_services import _typed_request
    from .test_start_change import _registry as start_change_registry
    holds = "the new workflow's jobs start from the project copy, which holds the accepted work"
    source = lambda version: _typed_request("application.orchestrators.create_workflow",  # noqa: E731
                                            discovery_version=version)["schema"]["properties"]["revision_source"]
    assert holds in source(125)["description"] and "keep the accepted source unchanged" not in source(125)[
        "description"]
    assert "keep the accepted source unchanged" in source(124)["description"] and holds not in source(124)[
        "description"]
    decide = lambda version: _typed_request("application.orchestrators.control_workflow",  # noqa: E731
                                            discovery_version=version)["description"]
    assert "create_workflow under the same project owner with reason" in decide(125)
    assert "it (start_change or create_workflow with reason), then give work" in decide(124)
    new = start_change_registry([], discovery=125)._entries[sc.START_CHANGE_TOOL_ID].definition.as_dict()
    old = start_change_registry([], discovery=124)._entries[sc.START_CHANGE_TOOL_ID].definition.as_dict()
    assert (new["version"], old["version"]) == ("1.13.0", "1.12.0")
    assert old["description"] == sc.START_CHANGE_DESCRIPTION_V3, "124 keeps its exact text"
    assert "a follow-up on an accepted result is work on an existing copy" in new["description"]
    assert holds in new["argument_schema"]["properties"]["revision_source"]["description"]
    assert old["argument_schema"]["properties"]["revision_source"]["description"] == sc.START_CHANGE_SCHEMA_V12[
        "properties"]["revision_source"]["description"]


def test_the_workflow_read_tells_the_lead_a_fix_to_accepted_files_is_a_same_copy_workflow():
    import inspect
    from agent_rocko import orchestrator_application_services as oas
    text = " ".join(inspect.getsource(oas).split())
    assert ("(create_workflow under the same project owner with reason, for a fix to the files this job \" "
            "\"accepted: its jobs start from the project copy, which holds them;") in text
    assert "(start_change or create_workflow with reason), then decide it take" not in text


# --- merge1b: the fix round (the auditor's six findings and the one answer) -----------------------------------------

class _Crash(BaseException):
    """AR's process ending at this point (nothing catches it)."""


def _clean(fabric, **values):
    return {"included": [{"path": name, "change": "modified"} for _, name in fab._changed_names(values["records"])],
            "outside": []}


def test_merge1b_fix1_a_clash_run_is_taken_and_its_repair_round_starts_fresh_on_the_taken_route(job_project,
                                                                                               monkeypatch):
    """A real two-job flow through run_worker: the first job's capture clashes, the second is its repair round."""
    seen = []
    run, _ = _seam(job_project, monkeypatch.setattr, job=_fake_job(edit="print('two')\n", seen=seen))
    monkeypatch.setattr(fab, "capture", lambda fabric, **values: {
        "included": [], "outside": [], "clashes": [{"path": "app.py", "change": "modified", "marks": False}],
        "counts": {"not_written": 1}, "written": []})
    monkeypatch.setattr(fab, "step_clashes", lambda fabric, experiment_id, workload, workflow: {
        "marked": [], "not_written": ["app.py"]})
    with pytest.raises(OwnToolsError) as caught:
        run()
    assert caught.value.code == "capture_clash"
    first, = _runs(job_project)
    assert first["work_in_project"] is True and (Path(first["records"]) / fab.CAPTURE_RECORD).is_file()

    def carried(*args, **kwargs):
        raise AssertionError("a clash run's work is in the project: its patch is never carried again")
    monkeypatch.setattr(cli_job_runner, "continue_copy", carried)
    monkeypatch.setattr(fab, "capture", _clean)
    run()
    second = _runs(job_project)[-1]
    assert "patch_refused" not in second and second["ok"] is True
    prompt = seen[1]["prompt"]
    assert seen[1]["app"] == "print('one')\n", "a fresh copy of the project as it is now"
    assert ("The previous session's work was taken into the project, so this folder holds it already, except the "
            "files AR's finding names") in prompt
    assert "could not be carried" not in prompt and "stopped early" not in prompt
    # Fix 2a: the job's change to the file left as the project has it, and only that.
    patch = seen[1]["files"]["ar-previous.patch"]
    assert patch.startswith(b"diff --git a/app.py b/app.py") and b"+print('two')" in patch
    assert "/tmp/ar-previous.patch" in prompt and "carry it into those files" in prompt


def test_merge1b_fix2a_the_kept_change_is_only_the_files_left_as_the_project_has_them(tmp_path):
    def section(name, old, new):
        return (f"diff --git a/{name} b/{name}\nindex 1..2 100644\n--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n"
                f"-{old}\n+{new}\n").encode()
    patch = tmp_path / "diff.patch"
    patch.write_bytes(section("a.py", "A = 1", "A = 2") + section("b/c.txt", "x", "y")
                      + b"diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n--- a/gone.py\n+++ /dev/null\n")
    run = {"patch": str(patch)}
    assert fab._kept_change(run, ["b/c.txt"]) == {"ar-previous.patch": section("b/c.txt", "x", "y")}
    assert fab._kept_change(run, ["gone.py"])["ar-previous.patch"].startswith(b"diff --git a/gone.py")
    assert fab._kept_change(run, ["other.py"]) == {} and fab._kept_change(run, []) == {}
    detail = fab.clash_detail("edit-b", {"marked": [], "not_written": ["a.py"]})
    assert "a.py; this step's change to them is given to its repair session in /tmp/ar-previous.patch" in detail


def test_merge1b_fix2b_a_file_not_taken_holds_acceptance_until_the_steps_next_capture(store, tmp_path, monkeypatch):
    first, second = _copy(store, tmp_path, "a", ["a.py"]), _copy(store, tmp_path, "b", ["a.py", "README.md"])
    _capture(store, first, _job(first, {"a.py": "A = 2\n"}), "edit-a")
    _capture(store, second, _job(second, {"a.py": None, "README.md": README + "more\n"}), "edit-b",
             deletable=("a.py",))
    assert fab.kept_left(store, EXP, "wf-1") == ["a.py"] and fab.kept_left(store, EXP, "wf-2") == []
    controller, fake = _controller(store)
    finished = []
    config = {"workflow_id": "wf-1", "policy": {}, "original_workloads": [
        {"workload_id": "edit-b", "role": "worker", "capsule_id": "c-b", "depends_on": []}]}
    journal = SimpleNamespace(snapshot=lambda: {"config": config, "workflow_id": "wf-1", "revision": 3},
                              finish=lambda status, reason, command_id: finished.append((status, reason)))
    fake.__dict__.update(_save_job_report=lambda *a, **k: None, _extend_root=lambda *a: None, read=lambda wid: wid,
                         _marks_left=lambda config, kept=False: controller._marks_left(fake, config, kept))
    real = fab.clash_marks_left
    monkeypatch.setattr(fab, "clash_marks_left", lambda fabric, experiment_id, *, principal_id: real(
        store, experiment_id, principal_id=USER))
    controller._finish(fake, journal, "accepted", "reviews_accepted")
    assert finished == [("blocked", "change_not_taken:a.py")]
    again = _copy(store, tmp_path, "b2", ["a.py", "README.md"])
    _capture(store, again, _job(again, {"README.md": README + "more\nand more\n"}), "edit-b")
    controller._finish(fake, journal, "accepted", "reviews_accepted")
    assert finished[-1] == ("accepted", "reviews_accepted"), "the step's next capture has ended"


def test_merge1b_fix3_a_path_is_in_ar_s_record_before_text_with_marks_is_written(store, tmp_path, monkeypatch):
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md"])
    _capture(store, first, _job(first, {"README.md": README.replace("- one", "- 1")}), "edit-a")

    def crash(*args, **kwargs):
        raise _Crash()
    monkeypatch.setattr(fab, "note_clashes", crash)
    with pytest.raises(_Crash):
        _capture(store, second, _job(second, {"README.md": README.replace("- one", "- uno")}), "edit-b")
    assert fab.has_marks(_text(store, "README.md")), "the marked text was written before AR ended"
    assert _record(store)["marked"]["README.md"]["workload"] == "edit-b"
    assert fab.clash_marks_left(store, EXP, principal_id=USER) == ["README.md"]


def test_merge1b_fix4_finishing_a_capture_never_merges_twice_into_its_own_marked_file(store, tmp_path):
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md"])
    _capture(store, first, _job(first, {"README.md": README.replace("- one", "- 1")}), "edit-a")
    records = _job(second, {"README.md": README.replace("- one", "- uno")})
    _capture(store, second, records, "edit-b")
    marked = _text(store, "README.md")
    task = {"options": {"experiment_id": EXP, "editable_paths": ["README.md"], "deletable_paths": []}}
    got = fab.capture(store, experiment_id=EXP, principal_id=USER, copy=second, records=records, workspace_task=task,
                      workload="edit-b", workflow="wf-1", finishing=True)
    assert _text(store, "README.md") == marked, "merged once, never again"
    assert got["clashes"] == [{"path": "README.md", "change": "modified", "marks": True}] and got["written"] == []


def test_merge1b_fix4_a_finish_that_clashed_hands_its_round_the_finding(job_project, monkeypatch):
    from .test_job_stop_keeps_work import _area
    seen = []
    run, _ = _seam(job_project, monkeypatch.setattr, job=_fake_job(edit="print('two')\n", seen=seen))
    run()
    state = _area(job_project) / "state.json"
    record = json.loads(state.read_text())
    record["runs"][-1].update(ok=False, work_in_project=True)  # A capture AR's end cut short.
    (Path(record["runs"][-1]["records"]) / fab.CAPTURE_RECORD).unlink()
    state.write_text(json.dumps(record))
    monkeypatch.setattr(fab, "_finish_capture", lambda fabric, run, *args, **kwargs: run.update(
        finish_clashes=1) or True)
    monkeypatch.setattr(fab, "step_clashes", lambda fabric, experiment_id, workload, workflow: {
        "marked": ["app.py"], "not_written": []})
    run()
    prompt = seen[1]["prompt"]
    assert "AR could not merge this step's change with other work" in prompt and "app.py" in prompt
    assert "except the files AR's finding names" in prompt and "stopped early" not in prompt


def test_merge1b_fix5_text_written_with_another_step_s_marks_is_a_clash(store, tmp_path):
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md"])
    third = _copy(store, tmp_path, "c", ["README.md"])  # Its copy, too, was made before either was taken.
    _capture(store, first, _job(first, {"README.md": README.replace("- one", "- 1")}), "edit-a")
    _capture(store, second, _job(second, {"README.md": README.replace("- one", "- uno")}), "edit-b")
    got = _capture(store, third, _job(third, {"README.md": README.replace("bye", "ciao")}), "edit-c")
    assert "ciao" in _text(store, "README.md") and fab.has_marks(_text(store, "README.md")), "a clean merge"
    assert got["counts"]["marked"] == 1 and got["counts"]["merged"] == 0
    assert got["clashes"] == [{"path": "README.md", "change": "modified", "marks": True}]


def test_merge1b_fix5_a_round_with_a_clash_holds_its_tests_and_reviews_until_they_run_again():
    from agent_rocko.orchestration_workflow import held_round, hold_checks
    original = [{"workload_id": "edit-a", "role": "worker", "depends_on": []},
                {"workload_id": "edit-b", "role": "worker", "depends_on": []},
                {"workload_id": "tests", "role": "worker", "depends_on": ["edit-b"], "test_command": {}},
                {"workload_id": "review", "role": "reviewer", "depends_on": ["edit-a", "edit-b"]}]
    every = {"workloads": [{"workload_id": spec["workload_id"]} for spec in original]}
    clash = {"workload_id": "edit-a", "kind": "repairable", "detail": "clash"}
    failed_test = {"workload_id": "edit-b", "kind": "repairable", "detail": "the test failed"}
    held, findings, voided = hold_checks(set(), original, every, [clash], [failed_test, clash])
    assert held == voided == {"tests", "review"} and findings == [clash], "the test's failure does not count"
    repair = {"workloads": [{"workload_id": "edit-a"}, {"workload_id": "review"}]}
    held, findings, voided = hold_checks(held, original, repair, [], [])
    assert held == {"tests"} and findings == [] and voided == set()
    assert held_round(original, held) == [{**original[2], "depends_on": []}]
    held, _, _ = hold_checks(held, original, {"workloads": [{"workload_id": "tests"}]}, [], [])
    assert held == set()
    assert hold_checks(set(), original, every, [], [failed_test]) == (set(), [failed_test], set())


def test_merge1b_fix6_two_workflows_with_a_step_of_one_name_keep_their_own_entries(store, tmp_path):
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md"])
    other = _copy(store, tmp_path, "c", ["README.md"])
    _capture(store, first, _job(first, {"README.md": README.replace("- one", "- 1")}), "edit-a")
    _capture(store, second, _job(second, {"README.md": README.replace("- one", "- uno")}), "edit-b")
    task = {"options": {"experiment_id": EXP, "editable_paths": ["README.md"], "deletable_paths": []}}
    fab.capture(store, experiment_id=EXP, principal_id=USER, copy=other, workspace_task=task, workload="edit-b",
                records=_job(other, {"README.md": README.replace("none yet", "later")}), workflow="wf-2")
    assert sorted(_record(store)["steps"]) == ['["wf-1","edit-b"]', '["wf-2","edit-b"]']
    assert fab.step_clashes(store, EXP, "edit-b", "wf-1") == {"marked": ["README.md"], "not_written": []}
    assert fab.step_clashes(store, EXP, "edit-b", "wf-2") == {"marked": ["README.md"], "not_written": []}


def test_merge1b_an_open_task_merges_by_the_start_s_bytes_ar_s_store_holds(store, tmp_path):
    """The one answer: a project copy's checkpoint keeps each file as artifact sha256:<hash>."""
    import hashlib
    text = "x = 1\ny = 2\nz = 3\n"
    edits.write_file(store.workspace_experiments, store, EXP, "m.py", principal_id=USER, expected_sha256=None,
                     content=text)
    first, second = _copy(store, tmp_path, "a", ["README.md"]), _copy(store, tmp_path, "b", ["README.md"])
    _capture(store, first, _job(first, {"m.py": "x = 10\ny = 2\nz = 3\n"}), "edit-a", paths=(),
             open_task=True)
    records = _job(second, {"m.py": "x = 1\ny = 2\nz = 30\n"})
    got = _capture(store, second, records, "edit-b", paths=(), open_task=True)
    assert got["counts"]["not_written"] == 1, "no bytes of the start anywhere: left as the project has it"
    blob = tmp_path / "m-start.py"
    blob.write_bytes(text.encode())
    digest = hashlib.sha256(text.encode()).hexdigest()
    store.workspace_experiments.artifact_store.put_file(
        blob, media_type="application/octet-stream", producer="agent-rocko.workspace-experiments",
        provenance={"source": "managed-workspace-snapshot"}, metadata={}, cancel_check=None,
        expected_sha256=digest, expected_size_bytes=len(text))
    got = _capture(store, second, records, "edit-b", paths=(), open_task=True)
    assert got["counts"]["merged"] == 1 and got["clashes"] == []
    assert _text(store, "m.py") == "x = 10\ny = 2\nz = 30\n"


# --- merge1b round 2: the held round through the controller's own loop ----------------------------------------------

def _held_walk(tmp_path, monkeypatch, two_reviews=False):
    """A real workflow (grants, journal, host test stage, reviewer) whose round 0 meets a clash on edit-b while edit's
    own host test runs. The clash itself comes from the controller's _clash_findings (a CLI job's capture is not part
    of this stand-in fabric); everything after it is the controller's own walk."""
    import hashlib
    from agent_rocko.harness_event_store import session_stream_id
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_task_workspace_authorization import COMMAND, OPTIONS, _payload, _ToolExecutor, setup_task
    monkeypatch.setenv('AR_HARNESS_FAST_PATH', '0')
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 2, 'max_runs': 2})
    config = env.controller._journal('workspace-task').snapshot()['config']
    event = next(e for e in env.fabric.event_store.read_stream(session_stream_id(env.owner.session))
                 if e.event_type == 'chat.user.message' and e.correlation_id == 'task')
    origin = dict(kind='user_message', stream_id=event.stream_id, event_id=event.event_id,
                  event_hash=event.event_hash, capsule_id='owner')
    base = next(dict(row) for row in config['original_workloads'] if row['role'] == 'worker')
    review = next(dict(row) for row in config['original_workloads'] if row['role'] == 'reviewer')
    workloads = [{**base, 'workload_id': 'edit', 'depends_on': []},
                 {**base, 'workload_id': 'edit-b', 'depends_on': ['edit'], 'prompt': 'Check the value; edit nothing.'},
                 {**base, 'workload_id': 'tests', 'depends_on': ['edit'], 'test_command': COMMAND,
                  'prompt': 'Execute the exact granted test and report its canonical receipt.'},
                 {**review, 'depends_on': ['edit', 'tests', 'edit-b']}]
    if two_reviews:  # No host test: review-a checks edit only, review-b checks edit-b.
        workloads = [*workloads[:2], {**review, 'workload_id': 'review-a', 'depends_on': ['edit']},
                     {**review, 'workload_id': 'review-b', 'depends_on': ['edit-b']}]

    def author(request, **kwargs):
        if not env.worker.requests:  # edit's first turn (edit-b waits on edit); edit-b writes nothing.
            previous = (env.root / 'pyproject.toml').read_bytes()
            env.worker.responses.append(('', (ModelToolCall('edit-' + str(len(env.worker.requests)),
                'application_workspaces_write_file', dict(experiment_id='copy', path='pyproject.toml',
                content='[tool.test]\nvalue = 1\n', expected_sha256=hashlib.sha256(previous).hexdigest())),)))
        else:
            env.worker.responses.append(('Saved.', ()))
        return _ToolExecutor.execute(env.worker, request, **kwargs)

    def approve(request, **kwargs):
        payload = _payload(request)
        if not any(m.role == 'tool' for m in request.messages):  # Approving a scoped edit needs a complete read.
            env.reviewer.responses.append(('', (ModelToolCall('review-read', 'application_workspaces_file',
                dict(experiment_id='copy', path='pyproject.toml')),)))
        else:
            env.reviewer.responses.append((json.dumps(dict(schema_version=2, plan_sha256=payload['plan_sha256'],
                verdict='approved', summary='Independent review.', blocking_findings=[], suggested_tasks=[],
                evidence_sha256=[d['artifact_sha256'] for d in payload['dependencies']])), ()))
        return _ToolExecutor.execute(env.reviewer, request, **kwargs)
    monkeypatch.setattr(env.worker, 'execute', author)
    monkeypatch.setattr(env.reviewer, 'execute', approve)
    env.controller.create(workflow_id='held', owner_capsule_id='owner', workloads=workloads,
                          policy={'max_workers': 1, 'max_repair_rounds': 2, 'file_scopes': {'edit': ['pyproject.toml'],
                                                                                      'edit-b': ['pyproject.toml']}},
                          command_id='create-held', _continuation={'origin': origin})
    clash = dict(workload_id='edit-b', kind='repairable', detail='AR could not merge edit-b with other work.')

    def clash_findings(config, original, saved):
        first = env.controller._journal('held').snapshot()['rounds'][0]['operation_id']
        return [clash] if saved['operation']['operation_id'] == first else []
    monkeypatch.setattr(env.controller, '_clash_findings', clash_findings)
    monkeypatch.setattr(env.controller, '_marks_left', lambda config, kept=False: [])  # The marks are gone.
    return env


def _walk(env):
    rounds = env.controller._journal('held').snapshot()['rounds']
    return [sorted(row['workload_id'] for row in entry['workloads']) for entry in rounds], rounds


def test_merge1b_a_held_host_test_runs_alone_after_the_repair_and_no_review_round_follows(tmp_path, monkeypatch):
    from .test_task_workspace_authorization import _clear
    env = _held_walk(tmp_path, monkeypatch)
    result = env.controller.run(workflow_id='held', run_id='run-held')
    assert result['status'] == 'accepted' and result['reason'] == 'reviews_accepted', (result['reason'], _walk(env)[0])
    walk, rounds = _walk(env)
    assert walk == [['edit', 'edit-b', 'review', 'tests'], ['edit-b', 'review'], ['review', 'tests']], walk
    held = {row['workload_id']: row['depends_on'] for row in rounds[2]['workloads']}
    assert held == {'tests': [], 'review': ['tests']}, "the held test alone; its review runs again on it"
    assert len(rounds) == 3, "no review round after the held one"
    assert len(env.native.calls) == 2, "edit's host test: once on the marked copy, once held"
    assert rounds[1]['context']['blocking_findings'][0]['workload_id'] == 'edit-b'
    _clear(env.broker)


def test_merge1b_a_resume_walks_the_saved_rounds_the_same_way(tmp_path, monkeypatch):
    from .test_task_workspace_authorization import _clear
    env = _held_walk(tmp_path, monkeypatch)
    original = env.controller._ensure_operation

    def lost(journal, config, entry, cancellation):
        if entry['round_index'] == 2:
            raise RuntimeError('simulated process loss')
        return original(journal, config, entry, cancellation)
    monkeypatch.setattr(env.controller, '_ensure_operation', lost)
    with pytest.raises(RuntimeError, match='simulated process loss'):
        env.controller.run(workflow_id='held', run_id='run-held')
    assert _walk(env)[0] == [['edit', 'edit-b', 'review', 'tests'], ['edit-b', 'review'], ['review', 'tests']]
    monkeypatch.setattr(env.controller, '_ensure_operation', original)
    result = env.controller.run(workflow_id='held', run_id='run-again')
    assert result['status'] == 'accepted' and result['reason'] == 'reviews_accepted', result
    assert _walk(env)[0] == [['edit', 'edit-b', 'review', 'tests'], ['edit-b', 'review'], ['review', 'tests']]
    assert len(env.native.calls) == 2
    _clear(env.broker)


def test_merge1b_the_repair_round_s_review_keeps_its_steering_so_no_review_round_follows(tmp_path, monkeypatch):
    """Fix A: review-a (on edit) and review-b (on edit-b) are voided by edit-b's clash; the repair round runs edit-b
    and review-b, the held round review-a. review-b's steering is recorded in the repair round, so it is not stale."""
    from .test_task_workspace_authorization import _clear
    env = _held_walk(tmp_path, monkeypatch, two_reviews=True)
    result = env.controller.run(workflow_id='held', run_id='run-held')
    assert result['status'] == 'accepted', (result['reason'], _walk(env)[0])
    assert _walk(env)[0] == [['edit', 'edit-b', 'review-a', 'review-b'], ['edit-b', 'review-b'], ['review-a']]
    _clear(env.broker)
