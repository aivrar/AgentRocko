"""carry1: a job copy of a project whose own git does not trust its folder's exec bit (core.filemode false, as git sets it
on a Windows drive under /mnt, where every file reads as 777) takes each tracked file's mode from the project's index,
so the base commit holds no mode change that isn't the person's; and the project's file is opened once (B). Real git,
real copies. The distro disk stands in for the mount here: its files are set to 777 and the repo's core.filemode to
false, which is what a /mnt repo shows git and AR (the real /mnt run is in PLACING-carry1.txt)."""
from __future__ import annotations

import os
import stat
import threading
from pathlib import Path

import pytest

from agent_rocko import cli_job_runner as r
from agent_rocko.cli_job_runner import _git, make_job_copy

pytestmark = pytest.mark.skipif(os.name != "posix", reason="job copies are made on Linux")


@pytest.fixture(autouse=True)
def _fixed_dates(monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2026-11-18T12:00:00+00:00")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-11-18T12:00:00+00:00")


def run(cwd, *args):
    return _git(Path(cwd), *args).decode()


def repo(tmp_path, *, filemode: bool) -> Path:
    root = tmp_path / "project"
    root.mkdir(parents=True)
    run(root, "init", "-q", "-b", "main")
    run(root, "config", "core.filemode", "true" if filemode else "false")
    (root / "a.txt").write_text("one\n")
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_text("two\n")
    (root / "tool.sh").write_text("#!/bin/sh\necho hi\n")
    run(root, "add", "-A")
    run(root, "update-index", "--chmod=+x", "tool.sh")
    run(root, "commit", "-q", "-m", "first")
    return root


def all_777(root: Path) -> None:
    for folder, names, files in os.walk(root):
        names[:] = [name for name in names if name != ".git"]
        for name in files:
            path = Path(folder) / name
            if not path.is_symlink():
                os.chmod(path, 0o777)


def modes(copy: Path) -> dict:
    found = {}
    for line in run(copy, "ls-tree", "-r", "HEAD").splitlines():
        meta, _, name = line.partition("\t")
        found[name] = meta.split()[0]
    return found


def base_changes(copy: Path) -> str:
    """What the copy's base commit changed against the project's commit: empty when nothing was carried."""
    return run(copy, "diff", "--raw", "HEAD~1", "HEAD") if run(copy, "log", "-1", "--format=%s").startswith(
        "AR job base") else ""


def test_a_repo_that_does_not_trust_its_exec_bit_gets_no_mode_change_in_the_base(tmp_path):
    root = repo(tmp_path, filemode=False)
    all_777(root)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    assert base_changes(copy) == "", "no 'uncommitted work' commit of mode changes"
    assert modes(copy) == {"a.txt": "100644", "sub/b.txt": "100644", "tool.sh": "100755"}
    assert stat.S_IMODE(os.stat(copy / "a.txt").st_mode) & 0o111 == 0
    assert os.stat(copy / "tool.sh").st_mode & 0o100


def test_a_staged_chmod_an_untracked_file_and_a_content_change_carry_as_git_would(tmp_path):
    root = repo(tmp_path, filemode=False)
    run(root, "update-index", "--chmod=+x", "a.txt")  # The person's staged chmod.
    (root / "sub" / "b.txt").write_text("two, changed\n")  # A real content change, not staged.
    (root / "new.sh").write_text("#!/bin/sh\n")  # Untracked, and 777 below like every file on the mount.
    all_777(root)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    assert modes(copy) == {"a.txt": "100755", "new.sh": "100644", "sub/b.txt": "100644", "tool.sh": "100755"}
    assert (copy / "sub" / "b.txt").read_text() == "two, changed\n"
    changed = {line.split("\t")[-1]: line.split()[:2] for line in base_changes(copy).splitlines()}
    assert set(changed) == {"a.txt", "new.sh", "sub/b.txt"}
    assert changed["a.txt"] == [":100644", "100755"] and changed["sub/b.txt"] == [":100644", "100644"]


def test_a_repo_that_trusts_its_exec_bit_carries_modes_as_today(tmp_path):
    root = repo(tmp_path, filemode=True)
    os.chmod(root / "a.txt", 0o755)  # An unstaged chmod: today's lstat carries it.
    os.chmod(root / "tool.sh", 0o644)
    (root / "run.sh").write_text("#!/bin/sh\n")
    os.chmod(root / "run.sh", 0o755)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    assert modes(copy) == {"a.txt": "100755", "run.sh": "100755", "sub/b.txt": "100644", "tool.sh": "100644"}
    assert r._index_exec_bits(root) is None


def test_the_setting_is_read_from_the_repo_s_own_file_only(tmp_path):
    root = repo(tmp_path, filemode=True)
    included = tmp_path / "included.cfg"
    included.write_text("[core]\n\tfilemode = false\n")
    with open(root / ".git" / "config", "a", encoding="utf-8") as config:
        config.write(f"[include]\n\tpath = {included}\n")
    assert r._index_exec_bits(root) is None, "an include is never opened"
    run(root, "config", "--unset", "core.filemode")
    assert r._index_exec_bits(root) is None, "not set: git's default, trusted"
    run(root, "config", "core.filemode", "false")
    assert r._index_exec_bits(root) == {"a.txt": False, "sub/b.txt": False, "tool.sh": True}


def test_a_link_stays_a_link_and_a_fifo_is_never_opened_for_long(tmp_path):
    root = repo(tmp_path, filemode=False)
    os.symlink("a.txt", root / "link")
    run(root, "add", "link")
    run(root, "commit", "-q", "-m", "a link")
    os.unlink(root / "sub" / "b.txt")
    os.mkfifo(root / "sub" / "b.txt")  # A FIFO where a tracked file was.
    all_777(root)
    done = []
    worker = threading.Thread(target=lambda: done.append(make_job_copy(root, tmp_path / "c" / "copy")), daemon=True)
    worker.start()
    worker.join(60)
    assert done, "the copy never waits on a FIFO"
    copy = done[0]
    assert os.readlink(copy / "link") == "a.txt"
    assert (copy / "sub" / "b.txt").read_text() == "two\n", "a FIFO keeps the committed file, as today"


def test_a_file_replaced_by_a_link_between_the_list_and_the_open_is_carried_as_a_link(tmp_path, monkeypatch):
    root = repo(tmp_path, filemode=False)
    all_777(root)
    real = r._open_project_file

    def swapped(source):
        if source.name == "a.txt":
            os.unlink(source)
            os.symlink("sub/b.txt", source)
        return real(source)
    monkeypatch.setattr(r, "_open_project_file", swapped)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    assert os.readlink(copy / "a.txt") == "sub/b.txt", "never followed: the link itself is carried, as today"


def test_the_bytes_carried_are_the_project_s_bytes(tmp_path):
    root = repo(tmp_path, filemode=False)
    big = bytes(range(256)) * 9000  # Over one read's size.
    (root / "big.bin").write_bytes(big)
    (root / "a.txt").write_bytes(b"one\r\n")  # Same file, other bytes and size.
    (root / "sub" / "b.txt").write_bytes(b"tw0\n")  # Same size, other bytes.
    all_777(root)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    for name in ("big.bin", "a.txt", "sub/b.txt", "tool.sh"):
        assert (copy / name).read_bytes() == (root / name).read_bytes(), name


def test_a_path_under_a_folder_that_is_a_link_in_the_copy_opens_nothing(tmp_path, monkeypatch):
    """Fix 1: the copy path is checked first; a refused path opens nothing in the project."""
    root = repo(tmp_path, filemode=False)
    run(root, "rm", "-rq", "sub")
    os.symlink("elsewhere", root / "sub")
    run(root, "add", "sub")
    run(root, "commit", "-q", "-m", "sub is a link")  # The clone holds sub as a link.
    os.unlink(root / "sub")
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_text("staged under a real folder\n")
    run(root, "rm", "--cached", "-q", "sub")
    run(root, "add", "sub/b.txt")
    all_777(root)
    opened = []
    real = r._open_project_file
    monkeypatch.setattr(r, "_open_project_file", lambda source: (opened.append(source.name), real(source))[1])
    make_job_copy(root, tmp_path / "c" / "copy")
    assert "b.txt" not in opened and "a.txt" in opened


def test_only_the_exec_bit_follows_the_index(tmp_path):
    """Fix 2: an untracked 0600 file stays 0600; a changed 777 drive file keeps its other bits (666, or 777 when the
    index marks it executable)."""
    root = repo(tmp_path, filemode=False)
    (root / "a.txt").write_text("one, changed\n")
    (root / "tool.sh").write_text("#!/bin/sh\necho changed\n")
    all_777(root)
    (root / "private.txt").write_text("mine\n")
    os.chmod(root / "private.txt", 0o600)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    assert stat.S_IMODE(os.stat(copy / "private.txt").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(copy / "a.txt").st_mode) == 0o666
    assert stat.S_IMODE(os.stat(copy / "tool.sh").st_mode) == 0o777
    assert modes(copy)["private.txt"] == "100644" and modes(copy)["tool.sh"] == "100755"


def test_a_written_file_takes_its_metadata_from_the_file_that_was_read(tmp_path, monkeypatch):
    """Fix 3: a path swapped for a link after the open lends neither its mode nor its times."""
    root = repo(tmp_path, filemode=True)
    (root / "a.txt").write_text("one, changed\n")
    os.chmod(root / "a.txt", 0o640)
    os.utime(root / "a.txt", ns=(1_000_000_000, 2_000_000_000))
    other = tmp_path / "other.txt"
    other.write_text("not this\n")
    os.chmod(other, 0o755)
    real = r._open_project_file

    def swapped(source):
        found = real(source)
        if source.name == "a.txt":
            os.unlink(source)
            os.symlink(other, source)
        return found
    monkeypatch.setattr(r, "_open_project_file", swapped)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    written = os.lstat(copy / "a.txt")
    assert (copy / "a.txt").read_text() == "one, changed\n"
    assert stat.S_IMODE(written.st_mode) == 0o640 and written.st_mtime_ns == 2_000_000_000


def test_an_executable_file_the_owner_cannot_read_stays_executable(tmp_path):
    """Fix round 2: the index's exec bit always sets the owner's exec bit, whatever the read bits."""
    assert r._with_exec(0o200, True) == 0o300 and r._with_exec(0o644, True) == 0o755 and r._with_exec(0o777, False) == 0o666
    root = repo(tmp_path, filemode=False)
    (root / "tool.sh").write_text("#!/bin/sh\necho changed\n")
    all_777(root)
    if os.geteuid() != 0:
        pytest.skip("the real-file row reads a 0200 file through root's rights, as AR does")
    os.chmod(root / "tool.sh", 0o200)
    copy = make_job_copy(root, tmp_path / "c" / "copy")
    assert stat.S_IMODE(os.stat(copy / "tool.sh").st_mode) == 0o300 and modes(copy)["tool.sh"] == "100755"
