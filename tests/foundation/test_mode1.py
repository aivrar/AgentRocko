"""mode1: AR's own snapshot of a folder whose git does not trust the folder's exec bit (core.filemode false, as git
sets it on a Windows drive under /mnt, where every file reads as 777) takes each file's exec bit from that repo's
index. Then the restored copy, a job copy laid from it, the person's patch and the write-back branch hold 100644 for an
ordinary file and 100755 only where the index says so. Real git throughout. The distro disk stands in for the mount:
the files are set to 777 and the repo's core.filemode to false, which is what a /mnt repo shows git and AR."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from agent_rocko import workspace_experiments as we
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority

pytestmark = pytest.mark.skipif(os.name != "posix" or not shutil.which("git", path="/usr/bin:/bin"),
                                reason="the distro's git is needed")
FOLDER = "E:\\work\\repo"
EXPERIMENT = "new-project-mode1"


def git(cwd, *arguments):
    done = subprocess.run(["git", "-c", "user.name=Person", "-c", "user.email=person@example.invalid",
                           "-c", "init.defaultBranch=main", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
                           *arguments], cwd=cwd, capture_output=True, check=True, timeout=60)
    return done.stdout.decode("utf-8").strip()


def all_777(root: Path) -> None:
    for folder, names, files in os.walk(root):
        names[:] = [name for name in names if name != ".git"]
        for name in files:
            os.chmod(Path(folder) / name, 0o777)


def project(tmp_path, monkeypatch, *, filemode: bool):
    """A repo in a folder the person listed, captured whole and restored as AR's copy."""
    from agent_rocko import workspace_materialization as materialization
    from agent_rocko import workspace_experiment_application_services as services
    from agent_rocko.harness_settings import HarnessSettingsStore, defaults
    from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint
    monkeypatch.setattr(materialization, "_person_git_settings", lambda folder: ())
    mount = (tmp_path / "mnt")
    mount.mkdir()
    mount = mount.resolve()
    monkeypatch.setattr(services, "_WINDOWS_MOUNT", mount)
    HarnessSettingsStore(tmp_path).save({**defaults(), "copy_from_folders": [FOLDER]}, expected_revision=0,
                                        command_id="folders", actor_id="user")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    authority = WorkspaceExperimentAuthority(tmp_path / "state" / "workspace-experiments.sqlite3",
                                             workspace_root=workspace,
                                             artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
                                             clock_ns=lambda: 100)
    repo = mount / "e" / "work" / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    git(repo, "config", "core.filemode", "true" if filemode else "false")
    (repo / "a.txt").write_bytes(b"one\n")
    (repo / "tool.sh").write_bytes(b"echo one\n")
    git(repo, "add", "-A")
    git(repo, "update-index", "--chmod=+x", "tool.sh")
    git(repo, "commit", "-q", "-m", "start")
    if filemode:
        os.chmod(repo / "a.txt", 0o755)  # An unstaged chmod: a trusted folder's own bit wins over the index's.
        os.chmod(repo / "tool.sh", 0o755)
    else:
        all_777(repo)
    resolved, source = services.copy_folder_authority(authority, FOLDER)
    captured = services.capture_from_folder(source, resolved, ["."], created_by="capsule/rocko")
    materialize_checkpoint(authority, captured["snapshot_id"], experiment_id=EXPERIMENT, created_by="capsule/rocko")
    return authority, repo, captured, experiment_root(authority, EXPERIMENT)


def runs(path: Path) -> bool:
    return bool(os.stat(path).st_mode & 0o111)


def tree_modes(repo: Path, commit: str) -> dict:
    found = {}
    for line in git(repo, "ls-tree", "-r", commit).splitlines():
        meta, _, name = line.partition("\t")
        found[name] = meta.split()[0]
    return found


def job_copy_base(tmp_path, authority, repo, copy, captured) -> dict:
    """A job copy made with the lay (AR's copy over the clone), as the worker's and reviewer's copies are."""
    from agent_rocko.cli_job_runner import ProjectLay, make_job_copy
    lay = ProjectLay(root=copy, known=frozenset(row["path"] for row in captured["files"]), held={})
    made = make_job_copy(repo, tmp_path / "jobs" / "copy", lay=lay)
    return tree_modes(made, "HEAD")


def write_back_modes(authority, repo) -> dict:
    from agent_rocko.workspace_materialization import write_back, write_back_prepare
    plan = write_back_prepare(authority, EXPERIMENT, capsule_id="owner")
    done = write_back(authority, EXPERIMENT, **{key: value for key, value in plan["next"].items() if key != "action"})
    return {row["path"]: row["mode"] for row in plan["files"]}, tree_modes(repo, done["commit"])


def test_a_repo_that_does_not_trust_its_exec_bit_holds_the_index_s_bit_all_the_way(tmp_path, monkeypatch):
    from agent_rocko.workspace_materialization import project_patch
    authority, repo, captured, copy = project(tmp_path, monkeypatch, filemode=False)
    assert {row["path"]: row["mode"] for row in captured["files"]} == {"a.txt": 0o666, "tool.sh": 0o777}
    assert not runs(copy / "a.txt") and runs(copy / "tool.sh"), "the restored copy"
    assert job_copy_base(tmp_path, authority, repo, copy, captured) == {"a.txt": "100644", "tool.sh": "100755"}
    (copy / "a.txt").write_bytes(b"two\n")
    (copy / "tool.sh").write_bytes(b"echo two\n")
    (copy / "new.txt").write_bytes(b"new\n")
    result = project_patch(authority, EXPERIMENT)
    patch = _patch_text(authority, result)
    assert "new file mode 100644" in patch and "100755" not in patch, "an ordinary file is never 100755"
    planned, committed = write_back_modes(authority, repo)
    assert planned == {"a.txt": "100644", "new.txt": "100644", "tool.sh": "100755"}
    assert committed == {"a.txt": "100644", "new.txt": "100644", "tool.sh": "100755"}


def _patch_text(authority, result) -> str:
    from agent_rocko.workspace_materialization import PATCH_FILE, _root, _token
    return (_root(authority) / _token(EXPERIMENT) / PATCH_FILE).read_text(encoding="utf-8")


def test_a_repo_that_trusts_its_exec_bit_records_the_folder_s_modes_as_today(tmp_path, monkeypatch):
    authority, repo, captured, copy = project(tmp_path, monkeypatch, filemode=True)
    assert {row["path"]: row["mode"] for row in captured["files"]} == {
        "a.txt": stat.S_IMODE(os.stat(repo / "a.txt").st_mode), "tool.sh": stat.S_IMODE(os.stat(repo / "tool.sh").st_mode)}
    assert captured["files"][0]["mode"] == 0o755, "the folder's bit, not the index's (644)"
    assert job_copy_base(tmp_path, authority, repo, copy, captured) == {"a.txt": "100755", "tool.sh": "100755"}
    (copy / "a.txt").write_bytes(b"two\n")
    planned, committed = write_back_modes(authority, repo)
    assert planned == {"a.txt": "100755"} and committed == {"a.txt": "100755", "tool.sh": "100755"}


def test_the_index_is_read_from_the_folder_s_own_repo_only(tmp_path):
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / "sub" / "tool.sh").write_bytes(b"x\n")
    (repo / "sub" / "a.txt").write_bytes(b"y\n")
    git(repo, "add", "-A")
    git(repo, "update-index", "--chmod=+x", "sub/tool.sh")
    git(repo, "config", "core.filemode", "true")
    included = tmp_path / "included.cfg"
    included.write_text("[core]\n\tfilemode = false\n")
    with open(repo / ".git" / "config", "a", encoding="utf-8") as config:
        config.write(f"[include]\n\tpath = {included}\n")
    assert we._index_exec_bits(repo) is None, "an include is never opened"
    git(repo, "config", "--unset", "core.filemode")
    assert we._index_exec_bits(repo) is None, "not set: git's default, trusted"
    assert we._index_exec_bits(tmp_path) is None, "not a repo"
    git(repo, "config", "core.filemode", "false")
    assert we._index_exec_bits(repo / "sub") == {"tool.sh": True, "a.txt": False}, "paths relative to the folder"
    (repo / "sub" / "new.sh").write_bytes(b"z\n")
    os.chmod(repo / "sub" / "new.sh", 0o777)
    info = os.stat(repo / "sub" / "new.sh")
    assert we._recorded_mode(info, "new.sh", we._index_exec_bits(repo / "sub")) == 0o666, "untracked: not executable"
    os.chmod(repo / "sub" / "new.sh", 0o640)
    info = os.stat(repo / "sub" / "new.sh")
    assert we._recorded_mode(info, "new.sh", {"new.sh": True}) == 0o750, "only the exec bits change"


def test_an_executable_file_the_owner_cannot_read_is_recorded_executable(tmp_path):
    """Fix round 1, 1: the index's exec bit always sets the owner's exec bit, whatever the read bits."""
    path = tmp_path / "tool.sh"
    path.write_bytes(b"x\n")
    os.chmod(path, 0o200)
    info = os.stat(path)
    assert we._recorded_mode(info, "tool.sh", {"tool.sh": True}) == 0o300
    assert we._recorded_mode(info, "tool.sh", {"tool.sh": False}) == 0o200


def test_no_git_runs_where_no_repository_can_be(tmp_path, monkeypatch):
    """Fix round 1, 2: no .git in the folder or above it, so no child process at all."""
    started = []
    monkeypatch.setattr(we.subprocess, "Popen", lambda *a, **k: started.append(a) or (_ for _ in ()).throw(OSError))
    folder = tmp_path / "plain"
    folder.mkdir()
    if not we._no_repository_above(folder):
        pytest.skip("a .git exists above the test's folder")
    assert we._index_exec_bits(folder) is None and started == []


def test_a_cancel_ends_the_git_read_at_once(tmp_path, monkeypatch):
    """Fix round 1, 2: the scan's own cancel ends a slow git read and raises the scan's cancellation."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "core.filemode", "false")
    slow = tmp_path / "slow-git"
    slow.write_text("#!/bin/sh\nexec sleep 30\n")
    os.chmod(slow, 0o755)
    monkeypatch.setattr(we.shutil, "which", lambda name, path=None: str(slow))
    import time
    asked = []

    def cancel():
        asked.append(time.monotonic())
        return len(asked) > 3
    started = time.monotonic()
    with pytest.raises(we.WorkspaceExperimentCancellationError):
        we._index_exec_bits(repo, cancel)
    assert time.monotonic() - started < 5, "not the 30 s git limit"


def test_a_snapshot_cancelled_while_git_reads_stops_at_once(tmp_path, monkeypatch):
    """Fix round 1, 2: the snapshot hands its cancel to the git read."""
    import time
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "core.filemode", "false")
    (repo / "a.txt").write_bytes(b"one\n")
    slow = tmp_path / "slow-git"
    slow.write_text("#!/bin/sh\nexec sleep 30\n")
    os.chmod(slow, 0o755)
    authority = WorkspaceExperimentAuthority(tmp_path / "state" / "workspace-experiments.sqlite3", workspace_root=repo,
                                             artifact_store=ProductArtifactStore(tmp_path / "artifacts"))
    monkeypatch.setattr(we.shutil, "which", lambda name, path=None: str(slow))
    calls = []
    started = time.monotonic()
    with pytest.raises(we.WorkspaceExperimentCancellationError):
        authority.capture_checkpoint(["."], created_by="capsule/rocko",
                                     cancel_check=lambda: calls.append(1) or len(calls) > 2)
    assert time.monotonic() - started < 5, "not the 30 s git limit"
