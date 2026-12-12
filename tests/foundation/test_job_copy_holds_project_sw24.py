"""sw24 (the auditor's decisions A to F of 11-18): every job copy's base holds the project as AR's copy holds it now.
A run on a project that came from a git repo found only the person's repo in its copy, without the earlier workflow's
accepted work, and a capture could overwrite that work. Real git, a real person's repo in a listed folder, AR's real
project copy, checkpoint, copies, carry-on and capture. Stand-ins: the CLI job (it edits the copy and makes its patch
with real git, as the diff step does), the task grant, the file tools' authorization (reads and compare-and-swap
writes go straight to AR's project copy) and the route's result."""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner, workspace_file_edits
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict

from .test_cli_job_phase2 import SANDBOX
from .test_workspace_experiments import _authority, _git, _git_project, _listed_folders

EXPERIMENT = "new-project-fix-wc"
FILES = {"app.py": b"print('one')\n", "notes.txt": b"the person's notes\n"}
README = "# Tools\n"


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, *, level, event_type, component, message, details):
        self.rows.append((event_type, dict(details)))

    def of(self, event_type):
        return [details for kind, details in self.rows if kind == event_type]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _files_over(root: Path, monkeypatch):
    """The file tools on AR's project copy, with their real compare-and-swap; only the grant check stands in."""
    def read_file(authority, fabric, experiment_id, path, **_):
        target = root / path
        if not target.is_file():
            return {"exists": False, "sha256": None, "content": ""}
        data = target.read_bytes()
        return {"exists": True, "sha256": _sha(data), "content": data.decode()}

    def write_file(authority, fabric, experiment_id, path, *, principal_id, expected_sha256, content):
        if read_file(authority, fabric, experiment_id, path)["sha256"] != expected_sha256:
            raise WorkspaceExperimentConflict("File changed during edit preparation")
        target = root / path
        if content is None:
            target.unlink()
            return {"sha256": None}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode())
        return {"sha256": _sha(content.encode())}

    monkeypatch.setattr(workspace_file_edits, "read_file", read_file)
    monkeypatch.setattr(workspace_file_edits, "write_file", write_file)


def _job(edits, *, ok=True, during=None):
    """A stand-in CLI job: it runs `during` (another job, say), writes `edits` (path: text, or None to remove) into its
    copy, and leaves what the diff step leaves: the patch and the changed names against the copy's start commit."""
    def job(copy, job_root, seen):
        if during is not None:
            during()
        seen.append({"copy": copy, "record": cli_job_runner.read_job_copy_record(copy),
                     "files": {path.relative_to(copy).as_posix(): path.read_bytes() for path in copy.rglob("*")
                               if path.is_file() and ".git" not in path.relative_to(copy).parts}})
        for path, text in edits.items():
            if text is None:
                (copy / path).unlink()
            else:
                (copy / path).parent.mkdir(parents=True, exist_ok=True)
                (copy / path).write_text(text)
        base = cli_job_runner.read_job_copy_record(copy)["base"]
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        _git(copy, "add", "-A")
        patch = subprocess.run(["git", "-C", str(copy), "diff", "--cached", "--binary", base], capture_output=True,
                               check=True).stdout
        names = subprocess.run(["git", "-C", str(copy), "diff", "--cached", "-z", "--name-status", "--no-renames",
                                base], capture_output=True, check=True).stdout
        (records / "diff.patch").write_bytes(patch)
        (records / "diff.names").write_bytes(names)
        return SimpleNamespace(ok=ok, code=None, stopped_by=None if ok else "gone_quiet", message=None,
                               provider="codex", final_text="done", steps=[], watch={"seconds": 1.0},
                               copy_seconds=0.01, context={}, records=str(records), diff={"patch_bytes": len(patch)})
    return job


def _seam(tmp_path, monkeypatch, authority, root, jobs, editable, deletable=()):
    from agent_rocko.gateway_cli_routes import _CliExecutor
    log = _Log()
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.adapter, cli.row = SimpleNamespace(root=tmp_path / "s", operation_log=log), SimpleNamespace(
        provider_name="codex"), {"id": "codex"}
    cli.run_job = lambda job, *, cancellation=None: job(cli.adapter, cancellation)
    seen, prompts, given = [], [], []

    def run_cli_job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, tmp_files, reviewer=False):
        prompts.append(prompt)
        given.append(dict(tmp_files or {}))  # sw24b: the files the job finds in /tmp.
        return jobs.pop(0)(Path(copy), Path(job_root), seen)

    monkeypatch.setattr(cli_job_runner, "run_cli_job", run_cli_job)
    monkeypatch.setattr(fab, "_job_settings", lambda cli: cli_job_runner.JobSettings())
    monkeypatch.setattr(fab, "_result", lambda cli, request, content, *rest: content)
    _files_over(root, monkeypatch)
    options = {"experiment_id": EXPERIMENT, "editable_paths": list(editable), "deletable_paths": list(deletable)}
    fabric = SimpleNamespace(workspace_experiments=authority, task_workspace_authority=SimpleNamespace(
        assignment_context=lambda capsule_id, original: {"state": "active", "options": options},
        reserve_capture=lambda *args: None))

    def run(step="edit", workflow="wf-1"):
        return fab.run_worker(fabric, executor=cli, capsule_id="w1", spec={"workload_id": step},
                              request=SimpleNamespace(request_id="r"), prompt="Do it.",
                              workspace_task={"options": options},
                              workflow_context={"original_request": {"origin": "stand-in"}, "workflow_id": workflow})
    return SimpleNamespace(run=run, seen=seen, prompts=prompts, given=given, log=log, cli=cli, fabric=fabric,
                           monkeypatch=monkeypatch)


def _git_seam(tmp_path, monkeypatch, jobs, editable=("app.py", "tools/md_report.py", "a.py", "b.py", "README.md"),
              deletable=()):
    authority, repo, root = _git_project(tmp_path, monkeypatch, {**FILES, "a.py": b"a = 1\n", "b.py": b"b = 1\n",
                                                                 "README.md": README.encode()},
                                         experiment=EXPERIMENT)
    return authority, repo, root, _seam(tmp_path, monkeypatch, authority, root, jobs, editable, deletable)


# A: the project as AR holds it, on the repo's history ----------------------------------------------------------------

def test_a_later_workflow_starts_from_the_project_with_the_earlier_work_and_the_repos_history(tmp_path, monkeypatch):
    report = "def report():\n    return 'md'\n"
    jobs = [_job({"tools/md_report.py": report}), _job({"tools/md_report.py": report + "# more\n",
                                                         "app.py": "print('two')\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    person = _git(repo, "rev-parse", "HEAD")
    assert fab._project_source(authority, EXPERIMENT)[1] == "git"  # Copies still come from the person's repo.
    seam.run(workflow="wf-1")
    assert (root / "tools/md_report.py").read_text() == report  # Workflow 1's work is in AR's copy.
    seam.run(workflow="wf-2")
    second = seam.seen[1]
    assert second["files"]["tools/md_report.py"] == report.encode()  # Run B's r2 worker found no such file.
    assert _git(second["copy"], "log", "--format=%s") .splitlines()[-1] == "start"  # The repo's history.
    assert person in _git(second["copy"], "rev-list", "HEAD").split()
    assert (root / "tools/md_report.py").read_text() == report + "# more\n"  # Its patch took cleanly on top.
    assert (root / "app.py").read_text() == "print('two')\n"
    assert _git(repo, "rev-parse", "HEAD") == person and not (repo / "tools").exists()  # The repo is untouched.


def test_a_file_an_earlier_workflow_removed_is_not_in_the_next_copy(tmp_path, monkeypatch):
    jobs = [_job({"README.md": None}), _job({"a.py": "a = 2\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs, deletable=("README.md",))
    seam.run(workflow="wf-1")
    assert not (root / "README.md").exists() and (repo / "README.md").exists()
    seam.run(workflow="wf-2")
    assert "README.md" not in seam.seen[1]["files"]  # The repo still has it; the project does not.
    assert not (root / "README.md").exists() and (root / "a.py").read_text() == "a = 2\n"


def test_the_persons_later_edits_in_project_files_stay_out_of_the_copy(tmp_path, monkeypatch):
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [_job({"a.py": "a = 2\n"})])
    (repo / "app.py").write_text("print('the person, later')\n")  # Found at write-back, never pulled in silently.
    (repo / "later.txt").write_text("outside the project\n")
    seam.run()
    files = seam.seen[0]["files"]
    assert files["app.py"] == FILES["app.py"] and files["later.txt"] == b"outside the project\n"
    assert seam.seen[0]["record"]["laid"] == 1


# B: a repair round after a finished round ----------------------------------------------------------------------------

def test_a_repair_round_gets_a_fresh_copy_holding_the_taken_work_with_a_fresh_copys_tree(tmp_path, monkeypatch):
    direct = {}

    def make_direct():
        direct["copy"] = cli_job_runner.make_job_copy(repo, tmp_path / "direct" / "copy",
                                                     lay=fab._project_lay(authority, EXPERIMENT))

    jobs = [
        _job({"a.py": "a = 9\n", "scratch.txt": "not taken\n"}),
        _job({"a.py": "a = 2\n", "scratch.txt": None}),
        _job({"b.py": "b = 2\n"}, during=make_direct),
    ]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    with pytest.raises(fab.OwnToolsError, match=r"Nothing published\. Files outside the write grant or unsupported: scratch\.txt"):
        seam.run()
    assert (root / "a.py").read_text() == "a = 1\n"
    seam.run()
    seam.run()  # The same workflow and step: a repair round.
    _refused, first, second = seam.seen
    assert first["copy"] != second["copy"]  # Never the kept copy.
    assert second["files"]["a.py"] == b"a = 2\n" and "scratch.txt" not in second["files"]
    tree = cli_job_runner.read_job_copy_record(direct["copy"])["tree"]
    assert second["record"]["tree"] == tree  # The same tree as a fresh copy of the project as it is.
    assert "was taken into the project, so this folder holds it already" in seam.prompts[2]
    assert (root / "a.py").read_text() == "a = 2\n" and (root / "b.py").read_text() == "b = 2\n"


# D: a stopped job's patch onto a base that moved ---------------------------------------------------------------------

@SANDBOX
def test_a_stopped_jobs_patch_goes_onto_a_moved_base_when_git_takes_it(tmp_path, monkeypatch):
    jobs = [_job({"a.py": "a = 2\n"}, ok=False), _job({"b.py": "b = 2\n"}), _job({"app.py": "print('three')\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    with pytest.raises(fab.OwnToolsError):
        seam.run(step="edit")
    seam.run(step="other")  # Another worker's work is taken meanwhile.
    seam.run(step="edit")
    third = seam.seen[2]["files"]
    assert third["a.py"] == b"a = 2\n" and third["b.py"] == b"b = 2\n"  # Its patch, on the project as it is now.
    assert [(row["patch"], row["base_moved"]) for row in seam.log.of("cli_job.patch_carried")] == [("applied", True)]
    assert {key for row in seam.log.of("cli_job.patch_carried") for key in row} == {"run", "patch", "base_moved"}
    assert (root / "a.py").read_text() == "a = 2\n" and (root / "app.py").read_text() == "print('three')\n"


@SANDBOX
def test_a_stopped_jobs_patch_git_will_not_take_on_the_moved_base_starts_from_the_project(tmp_path, monkeypatch):
    jobs = [_job({"a.py": "a = 2\n"}, ok=False), _job({"a.py": "a = 3\n"}), _job({"b.py": "b = 3\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    with pytest.raises(fab.OwnToolsError):
        seam.run(step="edit")
    seam.run(step="other")  # The same line, changed by another worker and taken.
    seam.run(step="edit")
    assert seam.seen[2]["files"]["a.py"] == b"a = 3\n"  # The project as it is, never a forced patch.
    assert "could not be carried into this folder" in seam.prompts[2]
    assert [(row["patch"], row["base_moved"]) for row in seam.log.of("cli_job.patch_carried")] == [("refused", True)]


# F: a capture never overwrites work taken since its copy was made (merge1: it merges, and marks a clash) -------------

def test_two_jobs_from_one_base_on_one_file_the_second_capture_marks_the_clash_and_takes_the_rest(tmp_path,
                                                                                                    monkeypatch):
    holder = {}
    jobs = [_job({"a.py": "a = 'x'\n", "b.py": "b = 'x'\n"}, during=lambda: holder["seam"].run(step="y")),
            _job({"a.py": "a = 'y'\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    holder["seam"] = seam
    with pytest.raises(fab.OwnToolsError) as clashed:
        seam.run(step="x")  # x's copy is made, then y runs and is taken, then x finishes.
    assert seam.seen[0]["record"]["tree"] == seam.seen[1]["record"]["tree"]  # Both started from one project state.
    assert clashed.value.code == fab.CAPTURE_CLASH and "1 clashed with other work there" in str(clashed.value)
    a = (root / "a.py").read_text()
    assert "<<<<<<< AR-merge:project\na = 'y'\n" in a and "a = 'x'\n>>>>>>> AR-merge:x\n" in a  # Both kept, marked.
    assert (root / "b.py").read_text() == "b = 'x'\n"  # The file only x changed is taken.
    assert len(seam.log.of("cli_job.capture.clash")) == 1 and seam.log.of("cli_job.capture_conflict") == []


def test_two_jobs_from_one_base_on_separate_files_are_both_taken(tmp_path, monkeypatch):
    holder = {}
    jobs = [_job({"a.py": "a = 'x'\n"}, during=lambda: holder["seam"].run(step="y")), _job({"b.py": "b = 'y'\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    holder["seam"] = seam
    seam.run(step="x")
    assert seam.seen[0]["record"]["tree"] == seam.seen[1]["record"]["tree"]
    assert (root / "a.py").read_text() == "a = 'x'\n" and (root / "b.py").read_text() == "b = 'y'\n"
    assert seam.log.of("cli_job.capture.clash") == []


def test_a_write_that_lands_during_a_capture_is_read_again_and_merged_never_overwritten(tmp_path, monkeypatch):
    jobs = [_job({"a.py": "a = 'x'\n", "b.py": "b = 'x'\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    reads, landed = workspace_file_edits.read_file, []

    def then_another_write(authority, fabric, experiment_id, path, **rest):
        found = reads(authority, fabric, experiment_id, path, **rest)
        if path == "b.py" and not landed:
            landed.append(path)
            (root / "b.py").write_text("b = 'another'\n")  # Lands after AR read b.py, before its write.
        return found

    monkeypatch.setattr(workspace_file_edits, "read_file", then_another_write)
    with pytest.raises(fab.OwnToolsError) as clashed:
        seam.run()
    assert clashed.value.code == fab.CAPTURE_CLASH
    assert (root / "a.py").read_text() == "a = 'x'\n"  # Taken; a clash undoes nothing.
    b = (root / "b.py").read_text()
    assert "b = 'another'\n" in b and "b = 'x'\n" in b and fab.has_marks(b)  # Read again, merged, both kept.


# E: the reviewer reads what the host's test step reads ---------------------------------------------------------------

def test_a_reviewers_copy_is_ars_copy_with_the_candidate_and_git_diff_shows_the_candidate(tmp_path, monkeypatch):
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, [_job({"a.py": "a = 2\n"})])
    seam.run(workflow="wf-1")  # Earlier work, already in the project.
    (root / "b.py").write_text("b = 'candidate'\n")
    (repo / "app.py").write_text("print('the person, later')\n")
    asked = _review(seam)
    files = asked["files"]
    ar = {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}
    assert {path: files[path] for path in ar} == ar  # Every project file as the host's test step reads it.
    assert files["a.py"] == b"a = 2\n" and files["app.py"] == FILES["app.py"]
    assert asked["diff"].split() == ["a.py", "b.py"]  # The candidate since the checkpoint, shown by git diff.


def _review(seam, review=None):
    """A reviewer on the worker's project; what its (first) job's copy held, and what git showed there."""
    asked = []

    def review_job(copy, job_root, seen):
        asked.append({"files": {path.relative_to(copy).as_posix(): path.read_bytes() for path in copy.rglob("*")
                                if path.is_file() and ".git" not in path.relative_to(copy).parts},
                      "diff": _git(copy, "diff", "--name-only"),
                      "status": {line.split(maxsplit=1)[1] for line in
                                 _git(copy, "status", "--porcelain", "-uall").splitlines()}})
        records = Path(job_root) / "records"
        records.mkdir(parents=True)
        return SimpleNamespace(ok=True, code=None, stopped_by=None, message=None, provider="grok", steps=[],
                               final_text=review or REVIEW, watch={"seconds": 1.0}, copy_seconds=0.01, context={},
                               records=str(records), diff={})

    seam.monkeypatch.setattr(cli_job_runner, "run_cli_job", lambda adapter, *, copy, prompt, job_root, settings,
                             cancellation, on_state, reviewer, tmp_files, job_tools=None: review_job(Path(copy), Path(job_root), []))
    fab.run_reviewer(seam.fabric, executor=seam.cli, capsule_id="r1", workload_id="review1",
                     request=SimpleNamespace(request_id="r"), prompt="Assignment.", worker_experiment_id=EXPERIMENT,
                     plan_sha256="a" * 64, evidence_sha256=["b" * 64], worker_ids=["edit"], test_files={})
    return asked[0]


REVIEW = ('Checked a.py and b.py.\n{"verdict":"approved","summary":"Checked a.py and b.py.","blocking_findings":[],'
          '"suggested_tasks":[]}')


# Not git: as before -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["folder", "blank"])
def test_a_project_not_from_a_git_repo_starts_from_ars_copy_as_before(tmp_path, monkeypatch, kind):
    from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint
    authority = _authority(tmp_path)
    if kind == "folder":
        services, mount = _listed_folders(tmp_path, monkeypatch, ["E:\\work\\plain"])
        folder = mount / "e" / "work" / "plain"
        folder.mkdir(parents=True)
        (folder / "a.py").write_text("a = 1\n")
        resolved, source = services.copy_folder_authority(authority, "E:\\work\\plain")
        snapshot = services.capture_from_folder(source, resolved, ["."], created_by="capsule/rocko")["snapshot_id"]
    else:
        snapshot = authority.create_empty_checkpoint(created_by="capsule/rocko")["snapshot_id"]
    materialize_checkpoint(authority, snapshot, experiment_id=EXPERIMENT, created_by="capsule/rocko")
    root = experiment_root(authority, EXPERIMENT)
    seam = _seam(tmp_path, monkeypatch, authority, root, [_job({"new.py": "n = 1\n"}), _job({"a.py": "a = 2\n"})],
                 ("new.py", "a.py"))
    assert fab._project_source(authority, EXPERIMENT) == (root, "project_copy")
    seam.run(workflow="wf-1")
    seam.run(workflow="wf-2")
    assert seam.seen[1]["files"]["new.py"] == b"n = 1\n"
    assert [view["record"]["laid"] for view in seam.seen] == [0, 0]  # AR's copy is the source: nothing to lay.
    assert (root / "a.py").read_text() == "a = 2\n"
    # E here too: the reviewer's copy holds the candidate, and git diff there shows it against the checkpoint.
    asked = _review(seam, REVIEW.replace("b.py", "new.py"))
    assert asked["files"]["a.py"] == b"a = 2\n" and asked["files"]["new.py"] == b"n = 1\n"
    assert asked["status"] == {"a.py", "new.py"}  # The candidate, against the checkpoint's commit.


# Run E (the auditor, 11-18): the three cases a live run lost work in -----------------------------------------------

@pytest.mark.parametrize("later", ["a dependent step", "a new workflow"])
def test_a_later_step_on_two_earlier_ones_starts_with_both_and_lands_cleanly(tmp_path, monkeypatch, later):
    jobs = [_job({"README.md": README + "- one\n", "a.py": "a = 2\n"}), _job({"b.py": "b = 2\n"}),
            _job({"README.md": README + "- one\n- two\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    seam.run(step="x")
    seam.run(step="y")
    seam.run(step="z", workflow="wf-1" if later == "a dependent step" else "wf-2")
    third = seam.seen[2]["files"]
    assert third["README.md"] == (README + "- one\n").encode() and third["b.py"] == b"b = 2\n"  # Both parts.
    assert (root / "README.md").read_text() == README + "- one\n- two\n" and (root / "a.py").read_text() == "a = 2\n"
    assert seam.log.of("cli_job.capture.clash") == []


def test_a_repair_round_after_another_step_took_the_same_file_loses_nothing_of_it(tmp_path, monkeypatch):
    jobs = [_job({"README.md": README + "- x\n"}), _job({"README.md": README + "- x\n- y\n"}),
            _job({"a.py": "a = 'x fixed'\n"})]
    authority, repo, root, seam = _git_seam(tmp_path, monkeypatch, jobs)
    seam.run(step="x")
    seam.run(step="y")  # Y's entry on top of X's.
    seam.run(step="x")  # X's repair round: before sw24 its kept copy took X's old README again, over Y's entry.
    assert seam.seen[2]["files"]["README.md"] == (README + "- x\n- y\n").encode()
    assert (root / "README.md").read_text() == README + "- x\n- y\n"
    assert (root / "a.py").read_text() == "a = 'x fixed'\n"
